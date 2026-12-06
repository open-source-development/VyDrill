#!/usr/bin/env python3
"""Generate a WiX v4 source file and build a VyDrill MSI installer.

The generator produces WiX v4 XML (the WiX v3 dialect is auto-converted by
``wix convert`` but the v4 dialect is what WiX v7 expects natively).

Usage:
    python wix_msi.py --staging <bundle-dir> --out <file.msi> --arch amd64|i386
                      [--version 1.0.0] [--icon <icon.ico>] [--wix <path-to-wix>]

``--wix`` may point at a native ``wix`` executable or, on Linux, at the
Windows ``wix.exe`` that is run through Wine.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

# WiX platform identifiers.
ARCH_PLATFORM = {
    "amd64": "x64",
    "i386": "x86",
}

# Stable UpgradeCode: identifies the product family across versions so that a
# newer MSI upgrades an older installation instead of installing side by side.
UPGRADE_CODE = "7f8e9d3a-2b4c-4d5e-8f9a-1b2c3d4e5f6a"

MANUFACTURER = "VyDrill Team"
PRODUCT_NAME = "VyDrill"
PRODUCT_DESCRIPTION = "VyDrill - From Stream to Storage"


def _safe_id(prefix: str, rel_path: str) -> str:
    """Turn a relative path into a stable, legal WiX identifier."""
    suffix = rel_path.replace("/", "_").replace("\\", "_")
    suffix = suffix.replace(".", "_").replace("-", "_").replace(" ", "_")
    suffix = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in suffix)
    if len(suffix) > 55:
        digest = hashlib.md5(rel_path.encode("utf-8")).hexdigest()[:12]
        suffix = suffix[:42] + "_" + digest
    return f"{prefix}{suffix}"


def _collect_tree(staging: Path):
    """Return (directories, files) for the staged bundle.

    ``directories`` maps a POSIX relative directory path to its WiX Id.
    ``files`` is a list of (relative path, absolute path).
    """
    directories: dict[str, str] = {}
    for d in sorted(staging.rglob("*"), key=lambda p: (len(p.parts), p.as_posix())):
        if d.is_dir():
            rel = d.relative_to(staging).as_posix()
            directories[rel] = _safe_id("dir_", rel)

    files: list[tuple[str, Path]] = []
    for f in sorted(staging.rglob("*"), key=lambda p: p.as_posix()):
        if f.is_file() and f.name != "icon.ico":
            files.append((f.relative_to(staging).as_posix(), f))

    return directories, files


def _render_directories(staging: Path, directories: dict[str, str]) -> list[str]:
    """Render the nested <Directory> tree under ProgramFilesFolder.

    WiX v4 expects ``Directory/@Name`` to be the path of the directory
    relative to its parent.  The root (``INSTALLFOLDER``) sits directly in
    ``ProgramFilesFolder`` and is called ``VyDrill``.
    """
    children: dict[str, list[str]] = {}
    for rel in directories:
        parent = "/".join(rel.split("/")[:-1])
        children.setdefault(parent, []).append(rel)

    lines: list[str] = []

    def render(rel: str, indent: str) -> None:
        dir_id = directories[rel]
        # The Name is the final path segment; nested directories inherit
        # their parent's location.
        name = rel.split("/")[-1]
        lines.append(f'{indent}<Directory Id="{dir_id}" Name="{name}">')
        for child in sorted(children.get(rel, [])):
            render(child, indent + "  ")
        lines.append(f"{indent}</Directory>")

    # INSTALLFOLDER is the root of the installed application.
    lines.append(f'      <Directory Id="INSTALLFOLDER" Name="{PRODUCT_NAME}">')
    for child in sorted(children.get("", [])):
        render(child, "        ")
    lines.append("      </Directory>")
    return lines


def generate_wxs(staging: Path, icon: Path, arch: str, version: str, path_style: str = "posix") -> str:
    """Return the WiX v4 source for a staged bundle."""
    platform = ARCH_PLATFORM[arch]
    directories, files = _collect_tree(staging)

    def src(path: Path) -> str:
        """Render a source path in the style the WiX host expects."""
        if path_style == "windows":
            return "Z:" + str(path.resolve()).replace("/", "\\")
        return path.as_posix()

    # Files grouped by the directory that owns them.
    by_directory: dict[str, list[tuple[str, Path]]] = {}
    for rel, abs_path in files:
        parent = "/".join(rel.split("/")[:-1]) or "."
        by_directory.setdefault(parent, []).append((rel, abs_path))

    components: list[str] = []
    for rel_dir in sorted(by_directory):
        dir_id = "INSTALLFOLDER" if rel_dir == "." else directories[rel_dir]
        for rel, abs_path in by_directory[rel_dir]:
            comp_id = _safe_id("Cmp_", rel)
            file_id = _safe_id("Fil_", rel)
            components.append(
                f'      <Component Id="{comp_id}" Directory="{dir_id}" Guid="{uuid.uuid4()}">\n'
                f'        <File Id="{file_id}" Source="{src(abs_path)}" Name="{abs_path.name}" KeyPath="yes" />\n'
                f"      </Component>"
            )

    dir_tree = "\n".join(_render_directories(staging, directories))

    # The icon is installed alongside the executable so the shortcuts can
    # reference it.  It is excluded from the generic file walk above to avoid
    # installing the same file twice.
    components.append(
        f'      <Component Id="Cmp_IconFile" Directory="INSTALLFOLDER" Guid="{uuid.uuid4()}">\n'
        f'        <File Id="Fil_IconFile" Source="{src(icon)}" Name="icon.ico" KeyPath="yes" />\n'
        f"      </Component>"
    )

    return f"""<?xml version="1.0" encoding="utf-8"?>
<Wix xmlns="http://wixtoolset.org/schemas/v4/wxs">
  <Package Name="{PRODUCT_NAME}"
           Language="1033"
           Version="{version}"
           Manufacturer="{MANUFACTURER}"
           UpgradeCode="{UPGRADE_CODE}"
           Compressed="no">
    <SummaryInformation Description="{PRODUCT_DESCRIPTION}" Manufacturer="{MANUFACTURER}" />

    <MajorUpgrade DowngradeErrorMessage="A newer version of {PRODUCT_NAME} is already installed." />
    <MediaTemplate EmbedCab="yes" />

    <Icon Id="VyDrillIcon" SourceFile="{src(icon)}" />

    <Property Id="ARPPRODUCTICON" Value="VyDrillIcon" />
    <Property Id="ARPNOREPAIR" Value="1" />
    <Property Id="ARPNOMODIFY" Value="1" />
    <Property Id="ARPNOREMOVE" Value="1" />

    <Feature Id="MainApplication" Title="{PRODUCT_NAME}" Description="{PRODUCT_DESCRIPTION}" Level="1" AllowAbsent="no">
      <ComponentGroupRef Id="ApplicationFiles" />
      <ComponentRef Id="DesktopShortcut" />
      <ComponentRef Id="StartMenuShortcut" />
    </Feature>
  </Package>

  <Fragment>
    <StandardDirectory Id="ProgramFilesFolder">
{dir_tree}
    </StandardDirectory>
    <StandardDirectory Id="ProgramMenuFolder">
      <Directory Id="StartMenuProgramFolder" Name="{PRODUCT_NAME}" />
    </StandardDirectory>
    <StandardDirectory Id="DesktopFolder" />
  </Fragment>

  <Fragment>
    <ComponentGroup Id="ApplicationFiles" Directory="INSTALLFOLDER">
{chr(10).join(components)}
    </ComponentGroup>

    <Component Id="DesktopShortcut" Directory="DesktopFolder" Guid="{uuid.uuid4()}">
      <Shortcut Id="VyDrillDesktopShortcut"
                Name="{PRODUCT_NAME}"
                Description="{PRODUCT_DESCRIPTION}"
                Target="[INSTALLFOLDER]vydrill.exe"
                WorkingDirectory="INSTALLFOLDER"
                Icon="VyDrillIcon" />
      <RemoveFolder Id="DesktopFolder" On="uninstall" />
      <RegistryValue Root="HKCU" Key="Software\\{PRODUCT_NAME}" Name="DesktopShortcut" Type="integer" Value="1" KeyPath="yes" />
    </Component>

    <Component Id="StartMenuShortcut" Directory="StartMenuProgramFolder" Guid="{uuid.uuid4()}">
      <Shortcut Id="VyDrillStartMenuShortcut"
                Name="{PRODUCT_NAME}"
                Description="{PRODUCT_DESCRIPTION}"
                Target="[INSTALLFOLDER]vydrill.exe"
                WorkingDirectory="INSTALLFOLDER"
                Icon="VyDrillIcon" />
      <RemoveFolder Id="StartMenuProgramFolder" On="uninstall" />
      <RegistryValue Root="HKCU" Key="Software\\{PRODUCT_NAME}" Name="StartMenuShortcut" Type="integer" Value="1" KeyPath="yes" />
    </Component>
  </Fragment>
</Wix>
"""


def run_wix(wix: str, wxs: Path, out: Path) -> None:
    """Invoke the WiX CLI to compile the MSI.

    On Linux the Windows build of WiX is executed through Wine because the
    linker needs the native ``msi.dll`` (the Windows Installer API).
    """
    if wix.lower().endswith(".exe"):
        wine_prefix = os.environ.get("WINEPREFIX", "/tmp/vydrill-build/wine-py312")
        wine_arch = os.environ.get("WINEARCH", "win64")
        env = dict(os.environ)
        env["WINEPREFIX"] = wine_prefix
        env["WINEARCH"] = wine_arch
        env.setdefault("WINEDEBUG", "-all")
        command = [
            "wine",
            str(wix),
            "build",
            _wine_path(wxs),
            "-o",
            _wine_path(out),
        ]
    else:
        command = [wix, "build", str(wxs), "-o", str(out)]

    subprocess.run(command, check=True, env=env if wix.lower().endswith(".exe") else None)


def _wine_path(path: Path) -> str:
    """Translate a POSIX path into a path Wine/Windows understands."""
    return "Z:" + str(Path(path).resolve()).replace("/", "\\")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a VyDrill MSI installer")
    parser.add_argument("--staging", required=True, help="Staged PyInstaller bundle")
    parser.add_argument("--out", required=True, help="Output .msi path")
    parser.add_argument("--arch", required=True, choices=sorted(ARCH_PLATFORM))
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--icon", help="Path to icon.ico")
    parser.add_argument("--wix", default="wix", help="WiX CLI executable (or wix.exe under Wine)")
    parser.add_argument("--path-style", default="posix", choices=["posix", "windows"],
                        help="Source path style in the generated .wxs (posix or windows for Wine)")
    args = parser.parse_args()

    staging = Path(args.staging).resolve()
    if not staging.is_dir():
        sys.exit(f"[ERROR] Staging directory not found: {staging}")

    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    icon = Path(args.icon).resolve() if args.icon else staging / "icon.ico"
    if not icon.is_file():
        sys.exit(f"[ERROR] Icon not found: {icon}")

    wxs = out.with_suffix(".wxs")
    wxs.write_text(generate_wxs(staging, icon, args.arch, args.version, args.path_style), encoding="utf-8")
    print(f"[OK] Wrote WiX source: {wxs}")

    run_wix(args.wix, wxs, out)
    print(f"[OK] Built MSI: {out} ({out.stat().st_size / 1024 / 1024:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

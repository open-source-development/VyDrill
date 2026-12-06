#!/usr/bin/env python3
"""Generate a WiX v3 (wixl-compatible) XML descriptor and build a VyDrill MSI.

``wixl`` (from the msitools project) builds Windows Installer packages
natively on Linux, without needing Windows, WiX, or Wine.  This keeps the
Windows installer build fully self-hosted from Linux.

Notes on wixl quirks handled here:

* ``Component`` elements may not carry a ``Directory`` attribute; the parent
  ``ComponentGroup`` supplies it instead.
* ``Shortcut`` elements *must* carry an explicit ``Directory`` attribute.
* ``StandardDirectory`` is not supported, so ``DesktopFolder`` /
  ``ProgramMenuFolder`` are declared as ordinary directories.
* ``Icon`` must live inside ``Product`` (not inside a ``Fragment``).
* Multiple ``ComponentGroup`` elements with different ``Directory`` attributes
  are required to preserve the directory tree.
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import uuid
from pathlib import Path

# --- Stable identifiers -----------------------------------------------------
UPGRADE_CODE = "7f8e9d3a-2b4c-4d5e-8f9a-1b2c3d4e5f6a"
# Base product code.  The real Product Code is derived per architecture (see
# _product_code) because Windows Installer identifies a package by its Product
# Code: reusing one code for both the 32- and 64-bit builds would make the
# second package look like an already-installed copy of the first.
PRODUCT_CODE = "3b7f4d2a-8c1e-4f6a-9b2c-5d7e8f9a0b1c"
MANUFACTURER = "VyDrill Team"
PRODUCT_NAME = "VyDrill"
PRODUCT_DESCRIPTION = "VyDrill - From Stream to Storage"

# Namespace for deterministic component GUIDs (stable across rebuilds so
# upgrades replace files instead of installing side-by-side).
GUID_NAMESPACE = uuid.UUID("1b9f6ac0-0d4e-5b21-9a6c-8f2e1d3c4b5a")


def _product_code(arch: str) -> str:
    """Architecture-specific, deterministic Windows Installer Product Code."""
    return str(uuid.uuid5(GUID_NAMESPACE, f"product:{arch}"))


def _safe_id(prefix: str, rel_path: str) -> str:
    """Build a unique, MSI-legal identifier from a relative path."""
    suffix = rel_path.replace("/", "_").replace("\\", "_")
    suffix = suffix.replace(".", "_").replace("-", "_").replace(" ", "_")
    suffix = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in suffix)
    if len(suffix) > 55:
        digest = hashlib.md5(rel_path.encode("utf-8")).hexdigest()[:12]
        suffix = suffix[:42] + "_" + digest
    return f"{prefix}{suffix}"


def _component_guid(rel_path: str) -> str:
    """Deterministic GUID for a component so upgrades stay in-place."""
    return "{" + str(uuid.uuid5(GUID_NAMESPACE, rel_path)).upper() + "}"


def _collect_tree(staging: Path):
    """Return (directories, files) for the staged bundle."""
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


def generate_wxs(staging: Path, icon: Path, arch: str, version: str) -> str:
    directories, files = _collect_tree(staging)
    product_code = _product_code(arch)

    # 64-bit packages install into the 64-bit Program Files folder; 32-bit
    # packages use the (x86) Program Files folder on 64-bit Windows.
    program_files_dir = "ProgramFiles64Folder" if arch == "amd64" else "ProgramFilesFolder"

    # Group files by their parent directory
    by_directory: dict[str, list[tuple[str, Path]]] = {}
    for rel, abs_path in files:
        parent = "/".join(rel.split("/")[:-1]) or "."
        by_directory.setdefault(parent, []).append((rel, abs_path))

    # --- Build one ComponentGroup per directory -----------------------------
    # wixl has no per-component Directory attribute, so each directory needs
    # its own ComponentGroup to preserve the staged folder layout.
    component_groups: dict[str, list[str]] = {}
    component_group_refs: list[str] = []
    group_dirs: dict[str, str] = {}

    for rel_dir in sorted(by_directory):
        if rel_dir == ".":
            dir_id = "INSTALLFOLDER"
        else:
            dir_id = directories[rel_dir]

        group_id = _safe_id("CGrp_", rel_dir)
        component_group_refs.append(f'      <ComponentGroupRef Id="{group_id}" />')
        group_dirs[group_id] = dir_id

        components: list[str] = []
        for rel, abs_path in by_directory[rel_dir]:
            comp_id = _safe_id("Cmp_", rel)
            file_id = _safe_id("Fil_", rel)
            components.append(
                f'      <Component Id="{comp_id}" Guid="{_component_guid(rel)}">\n'
                f'        <File Id="{file_id}" Source="{abs_path.as_posix()}"'
                f' Name="{abs_path.name}" KeyPath="yes" />\n'
                f"      </Component>"
            )

        # Add icon to root directory
        if rel_dir == ".":
            components.append(
                f'      <Component Id="Cmp_IconFile" Guid="{_component_guid("icon.ico")}">\n'
                f'        <File Id="Fil_IconFile" Source="{icon.as_posix()}"'
                f' Name="icon.ico" KeyPath="yes" />\n'
                f"      </Component>"
            )

        component_groups[group_id] = components

    # --- Shortcut components (in root ComponentGroup) ----------------------
    # They live in the root ComponentGroup (wixl has no per-component
    # Directory attribute), but each Shortcut names its own target directory.
    root_group_id = _safe_id("CGrp_", ".")
    desktop_shortcut = (
        f'      <Component Id="Cmp_DesktopShortcut"'
        f' Guid="{_component_guid("__desktop_shortcut__")}">\n'
        f'        <Shortcut Id="DesktopShortcut" Name="{PRODUCT_NAME}"\n'
        f'                  Description="{PRODUCT_DESCRIPTION}"\n'
        f'                  Target="[INSTALLFOLDER]vydrill.exe"\n'
        f'                  WorkingDirectory="INSTALLFOLDER"\n'
        f'                  Directory="DesktopVyDrillFolder"\n'
        f'                  Icon="AppIcon" />\n'
        f'        <RemoveFolder Id="DesktopVyDrillFolder" On="uninstall" />\n'
        f'        <RegistryValue Root="HKCU" Key="Software\\{PRODUCT_NAME}"'
        f' Name="desktop_shortcut" Type="integer" Value="1" KeyPath="yes" />\n'
        f"      </Component>"
    )
    startmenu_shortcut = (
        f'      <Component Id="Cmp_StartMenuShortcut"'
        f' Guid="{_component_guid("__startmenu_shortcut__")}">\n'
        f'        <Shortcut Id="StartMenuShortcut" Name="{PRODUCT_NAME}"\n'
        f'                  Description="{PRODUCT_DESCRIPTION}"\n'
        f'                  Target="[INSTALLFOLDER]vydrill.exe"\n'
        f'                  WorkingDirectory="INSTALLFOLDER"\n'
        f'                  Directory="StartMenuVyDrillFolder"\n'
        f'                  Icon="AppIcon" />\n'
        f'        <RemoveFolder Id="StartMenuVyDrillFolder" On="uninstall" />\n'
        f'        <RegistryValue Root="HKCU" Key="Software\\{PRODUCT_NAME}"'
        f' Name="startmenu_shortcut" Type="integer" Value="1" KeyPath="yes" />\n'
        f"      </Component>"
    )

    # --- Directory tree -----------------------------------------------------
    children: dict[str, list[str]] = {}
    for rel in directories:
        parent = "/".join(rel.split("/")[:-1])
        children.setdefault(parent, []).append(rel)

    dir_lines: list[str] = []

    def render(rel: str, indent: str) -> None:
        dir_id = directories[rel]
        name = rel.split("/")[-1]
        dir_lines.append(f'{indent}<Directory Id="{dir_id}" Name="{name}">')
        for child in sorted(children.get(rel, [])):
            render(child, indent + "  ")
        dir_lines.append(f"{indent}</Directory>")

    dir_lines.append('  <Directory Id="TARGETDIR" Name="SourceDir">')
    dir_lines.append(f'    <Directory Id="{program_files_dir}">')
    dir_lines.append(f'      <Directory Id="INSTALLFOLDER" Name="{PRODUCT_NAME}">')
    for child in sorted(children.get("", [])):
        render(child, "        ")
    dir_lines.append("      </Directory>")
    dir_lines.append("    </Directory>")
    # Shortcut destinations (wixl has no StandardDirectory support).
    dir_lines.append('    <Directory Id="DesktopFolder" Name="DesktopFolder">')
    dir_lines.append(
        f'      <Directory Id="DesktopVyDrillFolder" Name="{PRODUCT_NAME}" />'
    )
    dir_lines.append("    </Directory>")
    dir_lines.append('    <Directory Id="ProgramMenuFolder" Name="ProgramMenuFolder">')
    dir_lines.append(
        f'      <Directory Id="StartMenuVyDrillFolder" Name="{PRODUCT_NAME}" />'
    )
    dir_lines.append("    </Directory>")
    dir_lines.append("  </Directory>")

    # Merge the shortcut components into the root ComponentGroup.
    component_groups[root_group_id].append(desktop_shortcut)
    component_groups[root_group_id].append(startmenu_shortcut)

    group_xml_blocks = [
        f'    <ComponentGroup Id="{gid}" Directory="{group_dirs[gid]}">\n'
        f"{chr(10).join(comps)}\n"
        f"    </ComponentGroup>"
        for gid, comps in component_groups.items()
    ]

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Wix xmlns="http://schemas.microsoft.com/wix/2006/wi">
  <Product Name="{PRODUCT_NAME}"
           Id="{product_code}"
           Language="1033"
           Version="{version}"
           Manufacturer="{MANUFACTURER}"
           UpgradeCode="{UPGRADE_CODE}">
    <Package InstallerVersion="200" Compressed="yes" />
    <Media Id="1" Cabinet="vydrill.cab" EmbedCab="yes" />

    {''.join(dir_lines)}

    <Feature Id="MainApplication" Title="{PRODUCT_NAME}"
             Description="{PRODUCT_DESCRIPTION}" Level="1">
{chr(10).join(component_group_refs)}
    </Feature>

    <Upgrade Id="{UPGRADE_CODE}">
      <UpgradeVersion Minimum="0.0.0" Maximum="{version}"
                      OnlyDetect="no" Property="UPGRADEFOUND" />
    </Upgrade>

    <Icon Id="AppIcon" SourceFile="{icon.as_posix()}" />
    <Property Id="ARPPRODUCTICON" Value="AppIcon" />
    <Property Id="ARPNOREPAIR" Value="1" />
    <Property Id="ARPNOMODIFY" Value="1" />
    <Property Id="ARPNOREMOVE" Value="1" />
  </Product>

  <Fragment>
{chr(10).join(group_xml_blocks)}
  </Fragment>
</Wix>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a VyDrill MSI installer with wixl")
    parser.add_argument("--staging", required=True, help="Staged PyInstaller bundle")
    parser.add_argument("--out", required=True, help="Output .msi path")
    parser.add_argument("--arch", default="amd64", choices=["amd64", "i386"])
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--icon", help="Path to icon.ico")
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
    wxs.write_text(generate_wxs(staging, icon, args.arch, args.version), encoding="utf-8")
    print(f"[OK] Wrote WiX source: {wxs}")

    # The MSI template architecture controls which Program Files folder the
    # package installs into (Program Files vs Program Files (x86)).
    wix_arch = "intel64" if args.arch == "amd64" else "x86"
    subprocess.run(
        ["wixl", "-a", wix_arch, "-o", str(out), str(wxs)], check=True
    )

    # wixl does not write the "Template Summary" summary property, which is
    # what Windows Installer uses to decide whether the package is 32- or
    # 64-bit.  Patch it in so 64-bit builds land in "Program Files".
    template = "x64;1033" if args.arch == "amd64" else "Intel;1033"
    subprocess.run(
        [
            "msibuild",
            str(out),
            "-s",
            PRODUCT_NAME,
            MANUFACTURER,
            template,
            "{" + _product_code(args.arch).upper() + "}",
        ],
        check=True,
    )

    size = out.stat().st_size / 1024 / 1024
    print(f"[OK] Built MSI: {out} ({size:.1f} MB, arch={wix_arch}, template={template})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
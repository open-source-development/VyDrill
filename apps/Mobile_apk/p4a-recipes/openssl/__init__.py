"""Build API-21-safe, collision-proof OpenSSL libraries for VyDrill.

Two Android compatibility problems have to be solved together:

* Android added ELF symbol-version support in API 23.  OpenSSL 3's default
  Linux shared-library build exports ``OPENSSL_3.0.0`` versioned symbols, so a
  library such as ``libssl.so`` asks the API 21/22 linker for
  ``CRYPTO_zalloc@OPENSSL_3.0.0`` even though the symbol itself is present in
  ``libcrypto.so``.  Those Android releases cannot resolve that reference and
  the Python interpreter fails before it can start.
* Android releases before linker namespaces (API 21 and 22) ship private
  ``/system/lib/libcrypto.so`` and ``/system/lib/libssl.so`` libraries.  A
  bundled library with either of those names can have its dependency resolved
  to Android's incompatible BoringSSL implementation instead of the bundled
  OpenSSL build.

This recipe therefore removes OpenSSL's GNU version scripts and assigns unique
SONAMEs to the bundled libraries.  The normal ``libcrypto.so`` and
``libssl.so`` build outputs remain available while CPython is being linked,
but only the uniquely named libraries are packaged into the application.
"""

from __future__ import annotations

from multiprocessing import cpu_count
from os import unlink
from os.path import exists, join
from shutil import copy2
import struct

import sh
from pythonforandroid.logger import shprint
from pythonforandroid.recipe import Recipe
from pythonforandroid.util import current_directory


#: Marker written only after a complete, validated compatibility build.
MARKER_NAME = ".vydrill-openssl-compatible-v2"

#: Version definition emitted by OpenSSL's default Linux shared build.
VERSIONED_SYMBOL = b"OPENSSL_3.0.0"

#: Unique runtime names that cannot collide with Android's private libraries.
CRYPTO_LIBRARY = "libcrypto.vydrill.so"
SSL_LIBRARY = "libssl.vydrill.so"

#: OpenSSL's normal link-time output names.
CRYPTO_BUILD_LIBRARY = "libcrypto.so"
SSL_BUILD_LIBRARY = "libssl.so"


class VyDrillOpenSSLRecipe(Recipe):
    """OpenSSL shared libraries that load correctly on Android API 21+."""

    version = "3.3.1"
    url = "https://www.openssl.org/source/openssl-{version}.tar.gz"

    built_libraries = {
        CRYPTO_LIBRARY: ".",
        SSL_LIBRARY: ".",
    }

    def get_build_dir(self, arch):
        """Use the same cache directory as python-for-android's recipe."""
        return join(
            self.get_build_container_dir(arch),
            self.name + self.version[0],
        )

    def include_flags(self, arch):
        openssl_includes = join(self.get_build_dir(arch.arch), "include")
        return " -I" + openssl_includes + " -I" + join(openssl_includes, "openssl")

    def link_dirs_flags(self, arch):
        return " -L" + self.get_build_dir(arch.arch)

    def link_libs_flags(self):
        # CPython's configure step requires OpenSSL's conventional file names.
        # The embedded SONAMEs still ensure that every resulting DT_NEEDED
        # entry points to the collision-proof runtime libraries.
        return " -lcrypto -lssl"

    def link_flags(self, arch):
        return self.link_dirs_flags(arch) + self.link_libs_flags()

    def get_recipe_env(self, arch=None):
        env = super().get_recipe_env(arch)
        env["OPENSSL_VERSION"] = self.version[0]
        env["CC"] = "clang"
        env["ANDROID_NDK_ROOT"] = self.ctx.ndk_dir
        env["PATH"] = f"{self.ctx.ndk.llvm_bin_dir}:{env['PATH']}"
        env["CFLAGS"] += " -Wno-macro-redefined"
        env["MAKE"] = "make"
        return env

    @staticmethod
    def select_build_arch(arch):
        name = arch.arch
        if "arm64" in name:
            return "android-arm64"
        if "v7a" in name:
            return "android-arm"
        if "arm" in name:
            return "android"
        if "x86_64" in name:
            return "android-x86_64"
        if "x86" in name:
            return "android-x86"
        raise ValueError(f"Unsupported Android architecture: {name}")

    @staticmethod
    def _read_bytes(path) -> bytes:
        try:
            with open(path, "rb") as library:
                return library.read()
        except OSError:
            return b""

    @classmethod
    def _contains_versioned_symbols(cls, path) -> bool:
        return VERSIONED_SYMBOL in cls._read_bytes(path)

    @staticmethod
    def _dynamic_metadata(path):
        """Return ``(DT_NEEDED names, DT_SONAME)`` from an ELF file."""
        try:
            with open(path, "rb") as library:
                content = library.read()
        except OSError:
            return (), None

        if len(content) < 52 or content[:4] != b"\x7fELF":
            return (), None
        elf_class = content[4]
        if elf_class not in (1, 2) or content[5] != 1:
            return (), None

        if elf_class == 1:
            section_offset = struct.unpack_from("<I", content, 0x20)[0]
            entry_size, count, names_index = struct.unpack_from(
                "<HHH",
                content,
                0x2E,
            )
            # ELF32 section headers contain 32-bit offsets and sizes.  Using
            # the ELF64 layout here made every 32-bit library appear to have
            # no SONAME, including the valid x86 OpenSSL build.
            section_format = "<IIIIIIIIII"
        else:
            section_offset = struct.unpack_from("<Q", content, 0x28)[0]
            entry_size, count, names_index = struct.unpack_from(
                "<HHH",
                content,
                0x3A,
            )
            section_format = "<IIQQQQIIQQ"

        if not section_offset or not count:
            return (), None
        sections = []
        for index in range(count):
            offset = section_offset + index * entry_size
            if offset + struct.calcsize(section_format) > len(content):
                return (), None
            sections.append(struct.unpack_from(section_format, content, offset))

        def section_name(section):
            name_offset = section[0]
            names_section = sections[names_index]
            names = content[
                names_section[4]:
                names_section[4] + names_section[5]
            ]
            end = names.find(b"\0", name_offset)
            return names[name_offset:end].decode("ascii", "replace")

        by_name = {section_name(section): section for section in sections}
        dynamic = by_name.get(".dynamic")
        if dynamic is None:
            return (), None
        strings = sections[dynamic[6]]
        string_table = content[strings[4]:strings[4] + strings[5]]

        def string_at(index):
            end = string_table.find(b"\0", index)
            if end < 0:
                return ""
            return string_table[index:end].decode("ascii", "replace")

        needed = []
        soname = None
        dynamic_format = "<iI" if elf_class == 1 else "<qQ"
        dynamic_size = struct.calcsize(dynamic_format)
        dynamic_content = content[dynamic[4]:dynamic[4] + dynamic[5]]
        for offset in range(0, len(dynamic_content) - dynamic_size + 1, dynamic_size):
            tag, value = struct.unpack_from(dynamic_format, dynamic_content, offset)
            if tag == 0:
                break
            if tag == 1:  # DT_NEEDED
                needed.append(string_at(value))
            elif tag == 14:  # DT_SONAME
                soname = string_at(value)
        return tuple(needed), soname

    @classmethod
    def _is_valid_runtime_library(cls, path, expected_soname, expected_needed=()):
        if not exists(path):
            return False
        if cls._contains_versioned_symbols(path):
            return False
        needed, soname = cls._dynamic_metadata(path)
        if soname != expected_soname:
            return False
        if "libcrypto.so" in needed or "libssl.so" in needed:
            return False
        return all(name in needed for name in expected_needed)

    def should_build(self, arch):
        """Rebuild cached libraries that are versioned or use unsafe names."""
        build_dir = self.get_build_dir(arch.arch)
        marker = join(build_dir, MARKER_NAME)
        if not exists(marker):
            return True

        crypto = join(build_dir, CRYPTO_LIBRARY)
        ssl = join(build_dir, SSL_LIBRARY)
        if not self._is_valid_runtime_library(crypto, CRYPTO_LIBRARY):
            return True
        if not self._is_valid_runtime_library(
            ssl,
            SSL_LIBRARY,
            (CRYPTO_LIBRARY,),
        ):
            return True
        return False

    @staticmethod
    def _patch_makefile(makefile: str) -> str:
        """Remove symbol versions and assign unique runtime SONAMEs."""
        updated = makefile
        for library in ("libcrypto", "libssl"):
            option = f"-Wl,--version-script={library}.ld"
            if option not in updated:
                raise RuntimeError(
                    f"OpenSSL's generated makefile no longer contains {option}."
                )
            updated = updated.replace(option, "")

        sonames = {
            "-Wl,-soname=libcrypto.so": f"-Wl,-soname={CRYPTO_LIBRARY}",
            "-Wl,-soname=libssl.so": f"-Wl,-soname={SSL_LIBRARY}",
        }
        for old, new in sonames.items():
            if old not in updated:
                raise RuntimeError(
                    f"OpenSSL's generated makefile no longer contains {old}."
                )
            updated = updated.replace(old, new)
        return updated

    def _remove_legacy_collection_libraries(self, arch) -> None:
        """Remove cached OpenSSL files that shadow Android's private libraries."""
        libs_dir = self.ctx.get_libs_dir(arch.arch)
        for legacy_name in (CRYPTO_BUILD_LIBRARY, SSL_BUILD_LIBRARY):
            legacy_path = join(libs_dir, legacy_name)
            if exists(legacy_path):
                unlink(legacy_path)

    def install_libraries(self, arch):
        """Install only the uniquely named libraries into p4a's collection."""
        self._remove_legacy_collection_libraries(arch)
        super().install_libraries(arch)
        self._remove_legacy_collection_libraries(arch)

    def build_arch(self, arch):
        env = self.get_recipe_env(arch)
        build_dir = self.get_build_dir(arch.arch)
        with current_directory(build_dir):
            perl = sh.Command("perl")
            config_args = [
                "shared",
                "no-dso",
                "no-asm",
                "no-tests",
                self.select_build_arch(arch),
                f"-D__ANDROID_API__={self.ctx.ndk_api}",
            ]
            shprint(perl, "Configure", *config_args, _env=env)

            makefile_path = join(build_dir, "Makefile")
            with open(makefile_path, encoding="utf-8") as makefile:
                updated = self._patch_makefile(makefile.read())
            with open(makefile_path, "w", encoding="utf-8") as makefile:
                makefile.write(updated)

            # The old libraries may otherwise be considered up to date by make.
            for library in (
                CRYPTO_BUILD_LIBRARY,
                SSL_BUILD_LIBRARY,
                CRYPTO_LIBRARY,
                SSL_LIBRARY,
            ):
                library_path = join(build_dir, library)
                if exists(library_path):
                    unlink(library_path)

            shprint(sh.make, "-j", str(cpu_count()), _env=env)

            crypto_build = join(build_dir, CRYPTO_BUILD_LIBRARY)
            ssl_build = join(build_dir, SSL_BUILD_LIBRARY)
            for library_path in (crypto_build, ssl_build):
                if not exists(library_path):
                    raise RuntimeError(
                        f"OpenSSL did not build {library_path}."
                    )
                if self._contains_versioned_symbols(library_path):
                    raise RuntimeError(
                        f"{library_path} still contains ELF symbol versions."
                    )

            crypto_runtime = join(build_dir, CRYPTO_LIBRARY)
            ssl_runtime = join(build_dir, SSL_LIBRARY)
            copy2(crypto_build, crypto_runtime)
            copy2(ssl_build, ssl_runtime)

            if not self._is_valid_runtime_library(
                crypto_runtime,
                CRYPTO_LIBRARY,
            ):
                raise RuntimeError(
                    f"{crypto_runtime} does not contain the expected unique SONAME."
                )
            if not self._is_valid_runtime_library(
                ssl_runtime,
                SSL_LIBRARY,
                (CRYPTO_LIBRARY,),
            ):
                raise RuntimeError(
                    f"{ssl_runtime} does not depend on VyDrill's unique OpenSSL libraries."
                )

            with open(join(build_dir, MARKER_NAME), "w", encoding="utf-8") as marker:
                marker.write(
                    "OpenSSL is unversioned and uses VyDrill-specific SONAMEs.\n"
                )


recipe = VyDrillOpenSSLRecipe()

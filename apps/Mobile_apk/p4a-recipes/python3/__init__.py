"""Build CPython with VyDrill's Android 5/6 compatibility fixes.

The upstream python-for-android recipe skips Python whenever its main shared
library already exists.  That is normally correct, but it also means a cache
created with OpenSSL's ELF-versioned libraries can retain an ``_ssl`` module
whose symbols cannot be resolved by Android API 21 or 22.

Android API 21 and 22 also predate linker namespaces and contain private
``libcrypto.so`` and ``libssl.so`` libraries.  Relinking against VyDrill's
uniquely named OpenSSL libraries prevents Android from substituting its
incompatible BoringSSL implementation.

CPython 3.14's ``ctypes`` module reopens ``libpython`` by SONAME on Android.
API 21/22 cannot resolve that name from an extension's linker namespace, so
the bundled standard library accepts an absolute runtime path supplied by the
Android application before Python starts.

This local recipe preserves the upstream build, rebuilds Python when its SSL
links are stale, applies the ctypes compatibility change to every generated
standard-library archive, and validates the resulting dependency metadata.
"""

from __future__ import annotations

from glob import glob
from os import unlink
from os.path import exists, join
import struct
from zipfile import ZipFile

from pythonforandroid.logger import info
from pythonforandroid.recipes.python3 import Python3Recipe


#: Version definition emitted by OpenSSL's default Linux shared build.
VERSIONED_SYMBOL = b"OPENSSL_3.0.0"

#: VyDrill's collision-proof OpenSSL runtime names.
UNIQUE_SSL_LIBRARY = b"libssl.vydrill.so"
UNIQUE_CRYPTO_LIBRARY = b"libcrypto.vydrill.so"

#: Android's private library names, which must not occur in DT_NEEDED entries.
LEGACY_SSL_LIBRARY = b"libssl.so"
LEGACY_CRYPTO_LIBRARY = b"libcrypto.so"

#: CPython's original Android/Cygwin branch in ``Lib/ctypes/__init__.py``.
CTYPES_UPSTREAM_BRANCH = '''elif _sys.platform in ["android", "cygwin"]:
    # These are Unix-like platforms which use a dynamically-linked libpython.
    pythonapi = PyDLL(_sysconfig.get_config_var("LDLIBRARY"))'''

#: VyDrill's Android branch, with a separately handled Cygwin branch.
CTYPES_VYDRILL_BRANCH = '''elif _sys.platform == "android":
    # Android API 21/22 cannot reopen libpython by SONAME from an extension
    # namespace.  The application supplies the runtime's absolute path.
    _python_library = _os.environ.get("ANDROID_LIBPYTHON")
    if not _python_library:
        _python_library = _sysconfig.get_config_var("LDLIBRARY")
    pythonapi = PyDLL(_python_library)
elif _sys.platform == "cygwin":
    # These are Unix-like platforms which use a dynamically-linked libpython.
    pythonapi = PyDLL(_sysconfig.get_config_var("LDLIBRARY"))'''

#: Marker checked in the source and compiled standard-library archive.
CTYPES_PATCH_MARKER = b"ANDROID_LIBPYTHON"


class VyDrillPython3Recipe(Python3Recipe):
    """CPython with an SSL extension compatible with Android API 21."""

    def _ssl_modules(self, arch) -> list[str]:
        """Return every built and installed ``_ssl`` extension for an ABI."""
        android_build = join(self.get_build_dir(arch.arch), "android-build")
        patterns = (
            join(android_build, "build", "lib.*", "_ssl*.so"),
            join(android_build, "Modules", "_ssl*.so"),
            join(android_build, "android-root", "lib", "python*", "lib-dynload", "_ssl*.so"),
        )
        modules: list[str] = []
        for pattern in patterns:
            modules.extend(glob(pattern))
        return modules

    def _main_libraries(self, arch) -> list[str]:
        """Return CPython's build and installed main shared libraries."""
        android_build = join(self.get_build_dir(arch.arch), "android-build")
        return [
            join(self.link_root(arch.arch), self._libpython),
            join(android_build, "android-root", "lib", self._libpython),
        ]

    @staticmethod
    def _read_bytes(path) -> bytes:
        try:
            with open(path, "rb") as module:
                return module.read()
        except OSError:
            return b""

    @staticmethod
    def _dynamic_metadata(path):
        """Return ``(DT_NEEDED names, DT_SONAME)`` from an ELF file."""
        try:
            with open(path, "rb") as module:
                content = module.read()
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
            # ELF32 section headers contain 32-bit offsets and sizes.  The
            # ELF64 layout made valid 32-bit Python libraries appear to have
            # no OpenSSL dependencies at all.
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
    def _is_stale(cls, path, require_unique_ssl: bool = True) -> bool:
        """Return whether an ELF library has unsafe OpenSSL dependencies."""
        if not exists(path):
            return True
        content = cls._read_bytes(path)
        if not content:
            return True
        if VERSIONED_SYMBOL in content:
            return True

        needed, _ = cls._dynamic_metadata(path)
        if LEGACY_SSL_LIBRARY.decode("ascii") in needed:
            return True
        if LEGACY_CRYPTO_LIBRARY.decode("ascii") in needed:
            return True
        if require_unique_ssl:
            if UNIQUE_SSL_LIBRARY.decode("ascii") not in needed:
                return True
            if UNIQUE_CRYPTO_LIBRARY.decode("ascii") not in needed:
                return True
        return False

    def _stale_libraries(self, arch) -> list[str]:
        libraries = self._main_libraries(arch) + self._ssl_modules(arch)
        return [library for library in libraries if self._is_stale(library)]

    def _ctypes_source(self, arch) -> str:
        """Return the CPython ctypes source path for an ABI."""
        return join(self.get_build_dir(arch.arch), "Lib", "ctypes", "__init__.py")

    def _patch_ctypes_source(self, arch) -> None:
        """Teach CPython 3.14 how to reopen libpython on Android 5/6."""
        source_path = self._ctypes_source(arch)
        try:
            with open(source_path, "r", encoding="utf-8") as source_file:
                source = source_file.read()
        except OSError as error:
            raise RuntimeError(
                f"Unable to read CPython's ctypes source for {arch.arch}: {source_path}"
            ) from error

        if CTYPES_PATCH_MARKER.decode("ascii") in source:
            return
        if CTYPES_UPSTREAM_BRANCH not in source:
            raise RuntimeError(
                "Unsupported CPython ctypes Android branch in " + source_path
            )

        source = source.replace(CTYPES_UPSTREAM_BRANCH, CTYPES_VYDRILL_BRANCH)
        with open(source_path, "w", encoding="utf-8") as output:
            output.write(source)
        info(
            "Patched CPython's ctypes loader for Android API 21/22 compatibility "
            f"for {arch.arch}."
        )

    def create_python_bundle(self, dirn, arch):
        """Create the bundle with the Android ctypes compatibility patch."""
        self._patch_ctypes_source(arch)
        site_packages = super().create_python_bundle(dirn, arch)

        stdlib_path = join(dirn, "stdlib.zip")
        with ZipFile(stdlib_path, "r") as archive:
            ctypes_bytecode = archive.read("ctypes/__init__.pyc")
        if CTYPES_PATCH_MARKER not in ctypes_bytecode:
            raise RuntimeError(
                "The generated standard library does not contain VyDrill's "
                "Android ctypes compatibility patch."
            )
        return site_packages

    def should_build(self, arch):
        """Rebuild when the main library is missing or its SSL links are stale."""
        if super().should_build(arch):
            return True
        return bool(self._stale_libraries(arch))

    def build_arch(self, arch):
        stale_libraries = self._stale_libraries(arch)
        if stale_libraries:
            info(
                "Relinking Python's SSL extension with VyDrill's Android-safe "
                f"OpenSSL libraries for {arch.arch}."
            )
            for library in stale_libraries:
                unlink(library)

        super().build_arch(arch)

        main_libraries = self._main_libraries(arch)
        if not any(exists(library) for library in main_libraries):
            raise RuntimeError("Python did not produce its main shared library.")
        stale_libraries = [
            library
            for library in main_libraries
            if self._is_stale(library)
        ]
        if stale_libraries:
            raise RuntimeError(
                "Python's main library still has unsafe OpenSSL dependencies: "
                + ", ".join(stale_libraries)
            )

        modules = self._ssl_modules(arch)
        if not modules:
            raise RuntimeError("Python did not produce its SSL extension.")
        stale_modules = [
            module
            for module in modules
            if self._is_stale(module)
        ]
        if stale_modules:
            raise RuntimeError(
                "Python's SSL extension still has unsafe OpenSSL dependencies: "
                + ", ".join(stale_modules)
            )


recipe = VyDrillPython3Recipe()

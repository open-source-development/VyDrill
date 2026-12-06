"""Build QuickJS-NG as an Android command-line runtime for yt-dlp-ejs."""

from __future__ import annotations

import os
from multiprocessing import cpu_count
from os.path import exists, join

import sh
from pythonforandroid.logger import shprint
from pythonforandroid.recipe import Recipe
from pythonforandroid.util import current_directory


class QuickJSRecipe(Recipe):
    version = "0.18.0"
    url = (
        "https://github.com/quickjs-ng/quickjs/archive/refs/tags/"
        "v{version}.tar.gz"
    )

    built_libraries = {"libquickjsbin.so": "./lib"}

    def should_build(self, arch) -> bool:
        build_dir = self.get_build_dir(arch.arch)
        return not exists(join(build_dir, "lib", "libquickjsbin.so"))

    def build_arch(self, arch) -> None:
        with current_directory(self.get_build_dir(arch.arch)):
            env = arch.get_env()
            build_dir = "build-android"
            toolchain = join(self.ctx.ndk_dir, "build", "cmake", "android.toolchain.cmake")
            cmake_flags = [
                "-S",
                ".",
                "-B",
                build_dir,
                "-G",
                "Ninja",
                f"-DCMAKE_TOOLCHAIN_FILE={toolchain}",
                f"-DANDROID_ABI={arch.arch}",
                f"-DANDROID_PLATFORM=android-{self.ctx.ndk_api}",
                "-DANDROID_STL=none",
                "-DCMAKE_BUILD_TYPE=Release",
                "-DBUILD_SHARED_LIBS=OFF",
                "-DBUILD_QJSC=OFF",
                "-DCMAKE_C_FLAGS=-fPIE -DANDROID",
            ]
            shprint(sh.Command("cmake"), *cmake_flags, _env=env)
            shprint(
                sh.Command("cmake"),
                "--build",
                build_dir,
                "--target",
                "qjs",
                "-j",
                str(cpu_count()),
                _env=env,
            )

            os.makedirs("lib", exist_ok=True)
            shprint(sh.cp, join(build_dir, "qjs"), "lib/libquickjsbin.so")


recipe = QuickJSRecipe()

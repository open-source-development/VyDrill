"""Build libx264 for Android API 21 and newer.

The upstream python-for-android recipe works on 64-bit Android ABIs, but its
configure check selects ``fseeko``/``ftello`` on 32-bit ABIs as well.  Those
64-bit file-offset functions were only introduced in Android API 24, so the
armeabi-v7a and x86 builds fail against the API 21 NDK headers.

This local recipe keeps the upstream build options and removes those two
configure substitutions for 32-bit API-21 builds.  The ordinary ``fseek`` and
``ftell`` functions are available on every supported Android release.
"""

from __future__ import annotations

from multiprocessing import cpu_count
from os.path import exists, join, realpath

import sh
from pythonforandroid.logger import shprint
from pythonforandroid.recipe import Recipe
from pythonforandroid.util import current_directory


class VyDrillLibX264Recipe(Recipe):
    version = "5db6aa6cab1b146e07b60cc1736a01f21da01154"
    url = (
        "https://code.videolan.org/videolan/x264/-/archive/"
        "{version}/x264-{version}.zip"
    )

    built_libraries = {"libx264.a": "lib"}

    def should_build(self, arch) -> bool:
        build_dir = self.get_build_dir(arch.arch)
        return not exists(join(build_dir, "lib", "libx264.a"))

    def build_arch(self, arch) -> None:
        with current_directory(self.get_build_dir(arch.arch)):
            env = self.get_recipe_env(arch)
            configure = sh.Command("./configure")
            shprint(
                configure,
                f"--host={arch.command_prefix}",
                "--disable-asm",
                "--disable-cli",
                "--enable-pic",
                "--enable-static",
                f"--prefix={realpath('.')}",
                _env=env,
            )

            if arch.arch in {"armeabi-v7a", "x86"} and self.ctx.ndk_api < 24:
                config_path = join(realpath("."), "config.h")
                with open(config_path, encoding="utf-8") as config_file:
                    config = config_file.read()
                config = config.replace("#define fseek fseeko\n", "")
                config = config.replace("#define ftell ftello\n", "")
                with open(config_path, "w", encoding="utf-8") as config_file:
                    config_file.write(config)

            shprint(sh.make, "-j", str(cpu_count()), _env=env)
            shprint(sh.make, "install", _env=env)


recipe = VyDrillLibX264Recipe()

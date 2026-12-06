"""Build FFmpeg and FFprobe as Android command-line executables.

The upstream python-for-android FFmpeg recipe targets the SDL bootstrap and
builds only the FFmpeg program.  VyDrill uses the webview bootstrap and also
needs FFprobe for media inspection, so this local recipe builds both programs
and the shared libraries they use.
"""

from __future__ import annotations

import os
from multiprocessing import cpu_count
from os.path import exists, join, realpath

import sh
from pythonforandroid.logger import shprint
from pythonforandroid.recipe import Recipe
from pythonforandroid.util import current_directory


class VyDrillFFmpegRecipe(Recipe):
    version = "8.0.1"
    url = "https://www.ffmpeg.org/releases/ffmpeg-{version}.tar.xz"

    depends = ["libx264", "openssl"]

    built_libraries = {
        "libavcodec.so": "./lib",
        "libavfilter.so": "./lib",
        "libavutil.so": "./lib",
        "libswscale.so": "./lib",
        "libavdevice.so": "./lib",
        "libavformat.so": "./lib",
        "libswresample.so": "./lib",
        "libffmpegbin.so": "./lib",
        "libffprobebin.so": "./lib",
    }

    def should_build(self, arch) -> bool:
        build_dir = self.get_build_dir(arch.arch)
        binaries_exist = (
            exists(join(build_dir, "lib", "libffmpegbin.so"))
            and exists(join(build_dir, "lib", "libffprobebin.so"))
        )
        if not binaries_exist:
            return True

        # Rebuild cached FFmpeg outputs that predate the x264 encoder or
        # native HTTPS support.  Merely enabling libx264 is not sufficient
        # when --disable-everything is used: its encoder must also be
        # selected.  FFmpeg likewise needs an OpenSSL TLS implementation to
        # open YouTube's signed HTTPS media and manifest URLs.
        config_components = join(build_dir, "config_components.h")
        config_header = join(build_dir, "config.h")
        try:
            definitions = set()
            for path in (config_components, config_header):
                with open(path, encoding="utf-8") as config:
                    definitions.update(
                        line.strip() for line in config if line.startswith("#define ")
                    )
        except OSError:
            return True
        required = {
            "#define CONFIG_LIBX264_ENCODER 1",
            "#define CONFIG_OPENSSL 1",
            "#define CONFIG_HTTPS_PROTOCOL 1",
            "#define CONFIG_TLS_PROTOCOL 1",
        }
        return not required.issubset(definitions)

    def get_recipe_env(self, arch, **kwargs):
        env = super().get_recipe_env(arch, **kwargs)
        env["NDK"] = self.ctx.ndk_dir
        return env

    @staticmethod
    def _android_arch(arch) -> str:
        if arch.arch == "arm64-v8a":
            return "aarch64"
        if arch.arch == "armeabi-v7a":
            return "arm"
        if arch.arch == "x86_64":
            return "x86_64"
        if arch.arch == "x86":
            return "x86"
        raise ValueError(f"Unsupported Android architecture: {arch.arch}")

    def build_arch(self, arch) -> None:
        with current_directory(self.get_build_dir(arch.arch)):
            env = arch.get_env()
            cc = arch.get_clang_exe(with_target=True)
            cxx = arch.get_clang_exe(with_target=True, plus_plus=True)
            ld = arch.get_clang_exe(with_target=True)
            android_arch = self._android_arch(arch)

            x264_root = Recipe.get_recipe("libx264", self.ctx).get_build_dir(arch.arch)
            x264_dir = join(x264_root, "libx264")
            if not exists(join(x264_dir, "lib", "libx264.a")):
                x264_dir = x264_root

            # FFmpeg needs its own TLS implementation to open the signed
            # HTTPS media and HLS manifest URLs returned by yt-dlp.  Reuse
            # VyDrill's unversioned OpenSSL build so Android 5/6 cannot
            # substitute the platform's incompatible BoringSSL libraries.
            openssl_recipe = Recipe.get_recipe("openssl", self.ctx)
            openssl_include_flags = openssl_recipe.include_flags(arch).strip()
            openssl_link_dirs_flags = openssl_recipe.link_dirs_flags(arch).strip()
            openssl_link_libs_flags = openssl_recipe.link_libs_flags().strip()
            flags = [
                "--target-os=android",
                "--enable-cross-compile",
                f"--arch={android_arch}",
                f"--cc={cc}",
                f"--cxx={cxx}",
                f"--ld={ld}",
                f"--ar={self.ctx.ndk.llvm_ar}",
                f"--nm={self.ctx.ndk.llvm_nm}",
                f"--strip={self.ctx.ndk.llvm_strip}",
                f"--sysroot={self.ctx.ndk.sysroot}",
                f"--prefix={realpath('.')}",
                "--disable-debug",
                "--disable-doc",
                "--disable-stripping",
                "--disable-static",
                "--enable-shared",
                "--enable-pic",
                "--enable-small",
                "--enable-ffmpeg",
                "--enable-ffprobe",
                "--disable-ffplay",
                "--disable-everything",
                "--enable-avcodec",
                "--enable-avfilter",
                "--enable-avformat",
                "--enable-avdevice",
                "--enable-swscale",
                "--enable-swresample",
                "--enable-network",
                "--enable-indev=file,pipe,lavfi",
                "--enable-outdev=file,pipe,null",
                "--enable-protocol=file,pipe,http,https,rtp,rtmp,tcp,udp,hls,data,tls_openssl",
                "--enable-demuxer=mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,flv,"
                "mpegts,mpegps,mpeg,ogg,flac,wav,mp3,aac,ac3,hls,concat,image2",
                "--enable-parser=aac,ac3,av1,h264,hevc,mpeg4video,mpegvideo,vc1,h263,opus,vorbis,flac",
                "--enable-decoder=aac,ac3,eac3,alac,flac,mp3,opus,vorbis,pcm_s16le,pcm_s24le,"
                "pcm_s32le,h264,hevc,vp8,vp9,av1,mpeg4,mpeg2video,mjpeg,flv,vc1,h263,theora,"
                "png,apng,webp,amr_nb,amr_wb,speex",
                "--enable-encoder=aac,ac3,flac,pcm_s16le,pcm_s24le,pcm_s32le,mjpeg,mpeg2video,"
                "mpeg4,flv,prores,opus,vorbis,alac,h263,wmav2,libx264",
                "--enable-muxer=mov,mp4,ipod,3gp,3g2,m4v,matroska,webm,avi,flv,mpegts,mpegps,"
                "mpeg,ogg,flac,wav,mp3,aac,adts,asf,ipod,hls,null",
                "--enable-filter=aresample,resample,aformat,volume,adelay,atrim,amix,apad,atempo,"
                "highpass,lowpass,equalizer,loudnorm,dynaudnorm,acompressor,channelsplit,channelmap,"
                "pan,anullsrc,anoisesrc,scale,format,setpts,trim,concat",
            ]

            if android_arch in {"arm", "aarch64"}:
                flags.append("--enable-neon")
            else:
                flags.append("--disable-asm")

            env["CFLAGS"] = env.get("CFLAGS", "") + " -DANDROID -fPIC"
            env["CFLAGS"] += " " + openssl_include_flags
            env["LDFLAGS"] = env.get("LDFLAGS", "") + " -L" + join(x264_dir, "lib")
            env["LDFLAGS"] += " " + openssl_link_dirs_flags
            env["CFLAGS"] += " -I" + join(x264_dir, "include")
            # FFmpeg's configure script requires pkg-config to identify the
            # bundled OpenSSL as version 3 before it permits a GPL build.
            # OpenSSL writes its .pc files directly into the build root.
            x264_pkgconfig = join(x264_dir, "lib", "pkgconfig")
            env["PKG_CONFIG_PATH"] = x264_pkgconfig + ":" + openssl_recipe.get_build_dir(arch.arch)
            env["PKG_CONFIG_LIBDIR"] = env["PKG_CONFIG_PATH"]

            flags.extend(
                [
                    "--enable-gpl",
                    "--enable-version3",
                    "--enable-openssl",
                    "--enable-libx264",
                    f"--extra-cflags=-I{join(x264_dir, 'include')} {openssl_include_flags}",
                    f"--extra-ldflags=-L{join(x264_dir, 'lib')} {openssl_link_dirs_flags}",
                    f"--extra-libs=-lx264 {openssl_link_libs_flags}",
                ]
            )

            shprint(sh.Command("./configure"), *flags, _env=env)
            shprint(sh.make, "-j", str(cpu_count()), _env=env)
            shprint(sh.make, "install", _env=env)

            os.makedirs("lib", exist_ok=True)
            shprint(sh.cp, "ffmpeg", "lib/libffmpegbin.so")
            shprint(sh.cp, "ffprobe", "lib/libffprobebin.so")


recipe = VyDrillFFmpegRecipe()

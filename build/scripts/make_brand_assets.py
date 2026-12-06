#!/usr/bin/env python3
"""Derive the application's brand assets from the master logo artwork.

The master artwork is the pair of full-size banners that live in ``docs/``:

* ``logo-dark.png``  — the banner for a dark interface
* ``logo-light.png`` — the banner for a light interface

Everything the application actually ships is derived from those two files so
there is exactly one place where the brand is defined:

===============================  =========================================
Generated file                   Used by
===============================  =========================================
``frontend/public/logo-*.png``   the full banner (dashboard hero)
``frontend/public/mark-*.png``   the square mark (sidebar, splash)
``frontend/public/icon.png``     the window / favicon icon
``shell/.../assets/icon.png``    the native window icon
``shell/.../assets/icon.ico``    the native window icon on Windows
===============================  =========================================

Run it with::

    python build/scripts/make_brand_assets.py

The script is idempotent: it rewrites the derived files from the masters.
"""

from __future__ import annotations

import sys
from pathlib import Path

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
except ImportError:  # pragma: no cover - the script is a developer utility
    print(
        "Pillow is required to regenerate the brand assets: pip install Pillow",
        file=sys.stderr,
    )
    raise SystemExit(2) from None


REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = REPO_ROOT / "docs"
FRONTEND_PUBLIC = REPO_ROOT / "apps" / "desktop" / "frontend" / "public"
SHELL_ASSETS = REPO_ROOT / "apps" / "desktop" / "shell" / "vydrill_desktop" / "assets"

#: The bounding box of the symbol (the "V", the orbit and the drive) inside the
#: 1536x1024 master banner. It was measured from the artwork itself.
MARK_BOX = (390, 91, 1104, 490)

#: The bounding box of the "V" letterform alone, used for the small marks.
LETTER_BOX = (430, 100, 1005, 500)

#: The width of the derived banners and marks, in pixels. The artwork is
#: shown at a fraction of this, so the full 1536 pixels would only waste
#: space in the distribution.
BANNER_WIDTH = 1024
MARK_WIDTH = 512

#: The colour of the banner background behind the symbol.
DARK_BACKGROUND = (0, 8, 31)


def _content_bbox(image: Image.Image, background: tuple[int, int, int]) -> tuple[int, int, int, int]:
    """Return the bounding box of everything that differs from ``background``."""
    difference = ImageChops.difference(
        image.convert("RGB"), Image.new("RGB", image.size, background)
    ).convert("L")
    return difference.point(lambda value: 255 if value > 12 else 0).getbbox() or (
        0,
        0,
        image.width,
        image.height,
    )


def _key_out_background(
    image: Image.Image, background: tuple[int, int, int], tolerance: int = 42
) -> Image.Image:
    """Turn the flat banner background transparent, keeping soft edges.

    The symbol is a saturated blue/violet gradient plus white highlights, so a
    distance test against the background colour separates it cleanly. Pixels
    within ``tolerance`` become transparent and the rest fade in linearly, which
    keeps the anti-aliased outline of the symbol intact.
    """
    rgba = image.convert("RGBA")
    red, green, blue = background
    pixels = rgba.load()
    width, height = rgba.size

    for y in range(height):
        for x in range(width):
            r, g, b, _ = pixels[x, y]
            distance = max(abs(r - red), abs(g - green), abs(b - blue))
            if distance <= tolerance:
                pixels[x, y] = (r, g, b, 0)
            elif distance < tolerance * 2:
                alpha = int(255 * (distance - tolerance) / tolerance)
                pixels[x, y] = (r, g, b, max(0, min(255, alpha)))

    return rgba


def _fit(image: Image.Image, box: int) -> Image.Image:
    """Scale ``image`` so its longest side is ``box`` pixels."""
    scale = box / max(image.size)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.resize(size, Image.LANCZOS)


def _quantize(image: Image.Image, colors: int = 256) -> Image.Image:
    """Reduce the file size of an image without visible banding.

    The artwork is made of smooth gradients, so a 256-colour palette is
    indistinguishable from the original at display size while making the file
    roughly fifteen times smaller. The alpha channel is restored afterwards,
    because the palette cannot carry it.
    """
    if image.mode not in {"RGBA", "RGB"}:
        return image
    alpha = image.getchannel("A") if image.mode == "RGBA" else None
    reduced = image.convert("RGB").quantize(
        colors=colors,
        method=Image.Quantize.FASTOCTREE,
        dither=Image.Dither.FLOYDSTEINBERG,
    )
    result = reduced.convert("RGBA" if alpha is not None else "RGB")
    if alpha is not None:
        result.putalpha(alpha)
    return result


def _save(image: Image.Image, destination: Path, *, quantize: bool = True) -> None:
    """Write one derived asset."""
    if quantize:
        image = _quantize(image)
    image.save(destination, format="PNG", optimize=True)


def _rounded_background(size: int, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    """A rounded-square gradient plate, used as the icon background."""
    plate = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gradient = Image.new("RGBA", (size, size))
    gradient_pixels = gradient.load()
    for y in range(size):
        ratio = y / max(1, size - 1)
        colour = tuple(round(top[i] + (bottom[i] - top[i]) * ratio) for i in range(3))
        for x in range(size):
            gradient_pixels[x, y] = (*colour, 255)

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=int(size * 0.22), fill=255)
    plate.paste(gradient, (0, 0), mask)
    return plate


def build_icon(source: Path, destination: Path, size: int = 512) -> None:
    """Build the square application icon from one of the master banners."""
    banner = Image.open(source).convert("RGB")
    letter = _key_out_background(banner.crop(LETTER_BOX), DARK_BACKGROUND)

    # Scale the letterform so it fills the plate with a comfortable margin.
    inner = int(size * 0.78)
    letter = _fit(letter, inner)

    plate = _rounded_background(size, (16, 24, 68), (5, 9, 32))
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    glow_pixels = glow.load()
    for y in range(size):
        for x in range(size):
            distance = ((x - size / 2) ** 2 + (y - size / 2) ** 2) ** 0.5
            if distance < size * 0.45:
                alpha = int(70 * (1 - distance / (size * 0.45)))
                glow_pixels[x, y] = (86, 92, 255, alpha)
    plate = Image.alpha_composite(plate, glow.filter(ImageFilter.GaussianBlur(size / 14)))

    offset = ((size - letter.width) // 2, (size - letter.height) // 2)
    plate.alpha_composite(letter, offset)

    _save(plate, destination)


def _background_alpha(source: Path) -> Image.Image:
    """Return the alpha channel that separates the symbol from the banner.

    The dark banner has a flat background, so the distance test is reliable
    there. The light banner has soft decorative circles behind the artwork, so
    its own background cannot be keyed reliably. Both banners carry the *same*
    artwork in the *same* place, so the alpha computed once from the dark
    banner is reused for the light one.
    """
    banner = Image.open(source).convert("RGB")
    keyed = _key_out_background(banner.crop(MARK_BOX), DARK_BACKGROUND)
    return keyed.getchannel("A")


def build_mark(source: Path, destination: Path, alpha: Image.Image) -> None:
    """Build the transparent symbol used in the sidebar and on the dashboard."""
    banner = Image.open(source).convert("RGB")
    crop = banner.crop(MARK_BOX).convert("RGBA")
    crop.putalpha(alpha)
    _save(_fit(crop, MARK_WIDTH), destination)


def main() -> int:
    dark = DOCS_DIR / "logo-dark.png"
    light = DOCS_DIR / "logo-light.png"
    for master in (dark, light):
        if not master.is_file():
            print(f"Missing master artwork: {master}", file=sys.stderr)
            return 1

    FRONTEND_PUBLIC.mkdir(parents=True, exist_ok=True)
    SHELL_ASSETS.mkdir(parents=True, exist_ok=True)

    # The full banners, resized and copied.
    for master, name in ((dark, "logo-dark.png"), (light, "logo-light.png")):
        banner = Image.open(master).convert("RGB")
        _save(_fit(banner, BANNER_WIDTH), FRONTEND_PUBLIC / name)

    # The transparent symbol. The alpha comes from the dark banner, whose
    # background is flat; both banners share the same artwork geometry.
    alpha = _background_alpha(dark)
    build_mark(dark, FRONTEND_PUBLIC / "mark-dark.png", alpha)
    build_mark(light, FRONTEND_PUBLIC / "mark-light.png", alpha)

    # The application icon.
    build_icon(dark, FRONTEND_PUBLIC / "icon.png")
    build_icon(dark, SHELL_ASSETS / "icon.png")
    Image.open(SHELL_ASSETS / "icon.png").convert("RGBA").save(
        SHELL_ASSETS / "icon.ico",
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    print("Brand assets written:")
    for path in sorted(FRONTEND_PUBLIC.glob("*.png")):
        print(f"  {path.relative_to(REPO_ROOT)}")
    for path in sorted(SHELL_ASSETS.glob("icon.*")):
        print(f"  {path.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

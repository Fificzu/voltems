"""Generate the HA brand images from the source logos (HA 2026.3+ local brand folder).

Usage: uv run python scripts/brand_images.py [assets/logo] [custom_components/voltems/brand]

Sources: ``black*.png`` for light backgrounds, ``white*.png`` for dark ones; ``*_mini`` is the
square mark. HA wants no padding, square 256/512 icons, logos with the shortest side 128-256
(``@2x``: 256-512) and well compressed PNGs: the logos are flat, so a 256-colour palette keeps
them sharp at a tenth of the size.
"""

from __future__ import annotations

from pathlib import Path
import sys

from PIL import Image

ALPHA_THRESHOLD = 8
VARIANTS = (("black", ""), ("white", "dark_"))


def trimmed(path: Path) -> Image.Image:
    """Crop to the visible pixels (HA: no empty space around the subject)."""
    image = Image.open(path).convert("RGBA")
    mask = image.getchannel("A").point(lambda a: 255 if a > ALPHA_THRESHOLD else 0)
    return image.crop(mask.getbbox())


def save(image: Image.Image, dest: Path) -> None:
    """Palette PNG with transparency."""
    image.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE).save(
        dest, optimize=True
    )


def icon(source: Path, size: int, dest: Path) -> None:
    """Square icon: the trimmed mark centred on a transparent square."""
    mark = trimmed(source)
    side = max(mark.size)
    square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    square.paste(mark, ((side - mark.width) // 2, (side - mark.height) // 2))
    save(square.resize((size, size), Image.Resampling.LANCZOS), dest)


def logo(source: Path, height: int, dest: Path) -> None:
    """Landscape logo scaled to ``height`` (never upscaled for @2x)."""
    image = trimmed(source)
    target = min(height, image.height)
    width = round(image.width * target / image.height)
    save(image.resize((width, target), Image.Resampling.LANCZOS), dest)


PANEL_ASSETS = Path("frontend/src/assets")
PANEL_LOGO_HEIGHT = 44  # 22 CSS px at 2x


def panel_assets(source: Path) -> None:
    """Small header logo inlined into the panel bundle (light and dark)."""
    PANEL_ASSETS.mkdir(parents=True, exist_ok=True)
    for name, theme in (("black", "light"), ("white", "dark")):
        logo(source / f"{name}.png", PANEL_LOGO_HEIGHT, PANEL_ASSETS / f"logo-{theme}.png")


def main(source: Path, out: Path) -> None:
    """Write icon/logo (+ dark_, + @2x) into ``out`` and the panel header images."""
    panel_assets(source)
    out.mkdir(parents=True, exist_ok=True)
    for name, prefix in VARIANTS:
        icon(source / f"{name}_mini.png", 256, out / f"{prefix}icon.png")
        icon(source / f"{name}_mini.png", 512, out / f"{prefix}icon@2x.png")
        logo(source / f"{name}.png", 256, out / f"{prefix}logo.png")
        logo(source / f"{name}.png", 512, out / f"{prefix}logo@2x.png")


if __name__ == "__main__":
    args = sys.argv[1:]
    main(
        Path(args[0] if args else "assets/logo"),
        Path(args[1] if len(args) > 1 else "custom_components/voltems/brand"),
    )

"""Generates a copyright-safe 1200x630 featured image for every post (needed for Google Discover / social shares)."""
import hashlib
import subprocess
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .common import ROOT

PALETTES = [((15, 32, 80), (200, 40, 70)), ((10, 60, 70), (20, 150, 120)), ((60, 20, 90), (230, 110, 40)),
            ((20, 20, 30), (220, 160, 20)), ((90, 10, 40), (240, 90, 90)), ((10, 50, 110), (40, 170, 230))]


@lru_cache
def _font_path(bold=True) -> str | None:
    # 1) Noto Sans Devanagari if installed (GitHub Actions installs it)  2) bundled FreeSans (has Devanagari)
    try:
        q = f"Noto Sans Devanagari:style={'Bold' if bold else 'Regular'}"
        out = subprocess.run(["fc-match", "-f", "%{file}", q], capture_output=True, text=True, timeout=10).stdout
        if out and "Devanagari" in out and Path(out).exists():
            return out
    except Exception:
        pass
    f = ROOT / "static" / "fonts" / ("FreeSansBold.ttf" if bold else "FreeSans.ttf")
    return str(f) if f.exists() else None


def _font(size, bold=True):
    p = _font_path(bold)
    try:
        return ImageFont.truetype(p, size, layout_engine=ImageFont.Layout.RAQM) if p else ImageFont.load_default(size)
    except Exception:
        return ImageFont.truetype(p, size) if p else ImageFont.load_default(size)


def _wrap(draw, text, font, width):
    lines, line = [], ""
    for w in text.split():
        test = f"{line} {w}".strip()
        if draw.textlength(test, font=font) <= width:
            line = test
        else:
            if line:
                lines.append(line)
            line = w
    if line:
        lines.append(line)
    return lines


SIZES = {"": (1200, 630), "1x1": (1200, 1200), "4x3": (1200, 900), "16x9": (1200, 675)}   # Google Article image ratios


def make_og(title: str, category: str, site_name: str, out: Path, size: str = ""):
    W, H = SIZES.get(size, SIZES[""])
    h = int(hashlib.md5(title.encode()).hexdigest(), 16)
    c1, c2 = PALETTES[h % len(PALETTES)]
    # diagonal gradient, drawn small and scaled up (fast)
    small = Image.new("RGB", (60, 32))
    px = small.load()
    for y in range(32):
        for x in range(60):
            t = (x / 59 * 0.65 + y / 31 * 0.35)
            px[x, y] = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
    img = small.resize((W, H), Image.BICUBIC)
    d = ImageDraw.Draw(img)
    d.ellipse((W - 380, -160, W + 160, 380), outline=(255, 255, 255), width=3)
    d.ellipse((-200, H - 220, 260, H + 240), outline=(255, 255, 255), width=2)

    tag = _font(30)
    d.rounded_rectangle((70, 60, 70 + d.textlength(category, font=tag) + 44, 116), 28, fill=(255, 255, 255))
    d.text((92, 66), category, font=tag, fill=c1)

    max_lines = 4 if H < 800 else (5 if H < 1000 else 8)
    fs = 68 if H < 800 else 76
    while fs > 40:
        f = _font(fs)
        lines = _wrap(d, title, f, W - 140)
        if len(lines) <= max_lines:
            break
        fs -= 6
    lines = lines[:max_lines]
    y = 160 + (max_lines - len(lines)) * fs * 0.35 + (H - 630) * 0.25
    for ln in lines:
        d.text((70, y), ln, font=f, fill=(255, 255, 255))
        y += fs * 1.35

    d.rectangle((0, H - 70, W, H), fill=(0, 0, 0))
    d.text((70, H - 58), site_name, font=_font(32), fill=(255, 255, 255))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=84)

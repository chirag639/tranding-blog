"""🎬 Social media makers — a 1080x1350 Instagram picture and a ~25 s vertical video (YouTube Shorts / Reels)
for every post. Built only from the post's own licensed photos (credit printed on each frame) + our own text,
so nothing copyrighted is re-used. Video is encoded with ffmpeg (bundled by the imageio-ffmpeg package)."""
import io
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFilter

from .common import log
from .images import PALETTES, _font, _wrap

CACHE = Path(os.getenv("OG_CACHE", "/tmp/og-cache"))
UA = {"User-Agent": "TodayNews24-MediaMaker/1.0 (+https://todaynews24.in)"}
LANG_WORDS = {
    "hi": {"read": "पूरी खबर पढ़ें", "photo": "फोटो", "points": "मुख्य बातें"},
    "en": {"read": "Read the full story", "photo": "Photo", "points": "Key points"},
    "hinglish": {"read": "Poori khabar padhein", "photo": "Photo", "points": "Main baatein"},
}


def ig_path(slug):
    return CACHE / "ig" / f"{slug}.jpg"


def video_path(slug):
    return CACHE / "media" / f"{slug}.mp4"


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


def _words(post):
    return LANG_WORDS.get(post.get("lang"), LANG_WORDS["hi"])


def _host(base):
    return re.sub(r"^https?://(www\.)?", "", base or "").strip("/")


GENERIC = {"news", "match", "team", "player", "players", "game", "games", "sport", "sports", "cricket", "football",
           "soccer", "stadium", "action", "photo", "image", "live", "today", "india", "indian", "world", "people",
           "crowd", "city", "with", "from", "after", "this", "that", "2025", "2026", "2027", "खबर", "मैच", "टीम"}
WORD = re.compile(r"[\w\u0900-\u097F]+")


def _keywords(text):
    return {w for w in WORD.findall((text or "").lower()) if len(w) >= 4 and w not in GENERIC}


def social_safe(post, im):
    """A photo goes on Instagram/YouTube only if it clearly belongs to this story: the person/place photo found
    by name, or a photo whose caption shares a specific word with the headline or topics. A loosely matched
    'scene' photo (e.g. a baseball pitcher on a cricket story) is skipped and the branded card is used."""
    if im.get("wiki_title"):
        return True
    story = _keywords(post.get("title")) | _keywords(" ".join(post.get("tags") or [])) | _keywords(post.get("topic"))
    return bool(_keywords(im.get("alt")) & story)


def _photos(post, n=3):
    """Download the post's own photos (already licence-checked when the post was made)."""
    out = []
    for im in [i for i in (post.get("images") or []) if social_safe(post, i)][:n + 2]:
        for u in (im.get("url"), im.get("thumb")):
            if not u:
                continue
            try:
                r = requests.get(u, headers=UA, timeout=25)
                if r.ok and len(r.content) < 15_000_000:
                    pic = Image.open(io.BytesIO(r.content)).convert("RGB")
                    if min(pic.size) >= 300:
                        out.append((pic, im))
                        break
            except Exception:
                continue
        if len(out) >= n:
            break
    return out


def _cover(pic, w, h):
    """Crop-to-fill, centred a little above the middle (faces sit high in news photos)."""
    sw, sh = pic.size
    scale = max(w / sw, h / sh)
    pic = pic.resize((max(w, int(sw * scale + 1)), max(h, int(sh * scale + 1))), Image.LANCZOS)
    x = (pic.width - w) // 2
    y = max(0, min(pic.height - h, int((pic.height - h) * 0.4)))
    return pic.crop((x, y, x + w, y + h))


def _gradient(w, h, title):
    import hashlib
    c1, c2 = PALETTES[int(hashlib.md5(title.encode()).hexdigest(), 16) % len(PALETTES)]
    small = Image.new("RGB", (36, 64))
    px = small.load()
    for y in range(64):
        for x in range(36):
            t = x / 35 * 0.35 + y / 63 * 0.65
            px[x, y] = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
    return small.resize((w, h), Image.BICUBIC), c1, c2


def _shade(img, top, alpha=215):
    """Dark fade from `top` to the bottom so white text is always readable."""
    w, h = img.size
    mask = Image.new("L", (1, h))
    for y in range(h):
        mask.putpixel((0, y), 0 if y < top else min(alpha, int((y - top) / max(1, (h - top) * 0.45) * alpha)))
    black = Image.new("RGB", (w, h), (8, 10, 18))
    return Image.composite(black, img, mask.resize((w, h)))


def _fit(d, text, width, max_lines, start, low=34):
    size = start
    while size > low:
        f = _font(size)
        lines = _wrap(d, text, f, width)
        if len(lines) <= max_lines:
            return f, size, lines
        size -= 4
    f = _font(low)
    lines = _wrap(d, text, f, width)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(" ,.।") + "…"
    return f, low, lines


def _tag(d, x, y, text, fill, color, size=30):
    f = _font(size)
    tw = d.textlength(text, font=f)
    d.rounded_rectangle((x, y, x + tw + 40, y + size + 24), (size + 24) // 2, fill=fill)
    d.text((x + 20, y + 10), text, font=f, fill=color)


def _credit_line(im, words):
    if not im:
        return ""
    who = (im.get("credit") or im.get("source") or "").strip()
    lic = (im.get("license") or "").strip()
    return f"{words['photo']}: {who}" + (f" · {lic}" if lic else "") if who else ""


def make_ig(post, category, site_name, base, out: Path, pics=None):
    """1080x1350 (4:5) feed picture: photo on top, headline below, site link at the bottom."""
    W, H = 1080, 1350
    words = _words(post)
    pics = _photos(post, 1) if pics is None else pics
    bg, c1, c2 = _gradient(W, H, post["title"])
    img = bg
    credit = ""
    if pics:
        pic, meta = pics[0]
        img = bg.copy()
        img.paste(_cover(pic, W, 860), (0, 0))
        img = _shade(img, 520, 235)
        credit = _credit_line(meta, words)
    d = ImageDraw.Draw(img)
    _tag(d, 60, 60, category, (255, 255, 255), c1)
    f, size, lines = _fit(d, post["title"], W - 120, 5, 66)
    y = H - 170 - len(lines) * size * 1.3
    d.rectangle((60, y - 26, 200, y - 18), fill=c2)
    for ln in lines:
        d.text((60, y), ln, font=f, fill=(255, 255, 255))
        y += size * 1.3
    d.rectangle((0, H - 110, W, H), fill=(200, 30, 60))
    d.text((60, H - 84), words["read"], font=_font(30), fill=(255, 235, 240))
    host = _host(base) or site_name
    hf = _font(38)
    d.text((W - 60 - d.textlength(host, font=hf), H - 90), host, font=hf, fill=(255, 255, 255))
    if credit:
        cf = _font(20, bold=False)
        d.text((60, H - 140), credit[:95], font=cf, fill=(210, 210, 215))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=88)
    return out


def key_points(post, n=3):
    """Short points for the video: the article's own bullet list, else its first sentences."""
    pts = []
    for ln in (post.get("body") or "").splitlines():
        m = re.match(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)", ln)
        if m:
            t = re.sub(r"[*_`#>\[\]]|\(https?://[^)]*\)", "", m.group(1)).strip()
            if 12 < len(t) < 170:
                pts.append(t)
        if len(pts) >= n:
            break
    if len(pts) < 2:
        txt = post.get("excerpt") or post.get("description") or ""
        pts = [s.strip() for s in re.split(r"(?<=[.!?।])\s+", txt) if 15 < len(s.strip()) < 200][:n]
    return pts[:n]


def _slide_photo(pic, meta, post, category, words, host, title=True):
    W, H = 720, 1280
    bg, c1, c2 = _gradient(W, H, post["title"])
    img = bg.copy()
    if pic is not None:
        img.paste(_cover(pic, W, H), (0, 0))
        img = _shade(img, 560, 230)
    d = ImageDraw.Draw(img)
    _tag(d, 40, 70, category, (255, 255, 255), c1, 26)
    if title:
        f, size, lines = _fit(d, post["title"], W - 80, 6, 54, 32)
        y = H - 230 - len(lines) * size * 1.3
        d.rectangle((40, y - 24, 150, y - 17), fill=c2)
        for ln in lines:
            d.text((40, y), ln, font=f, fill=(255, 255, 255))
            y += size * 1.3
    cr = _credit_line(meta, words)
    if cr:
        d.text((40, H - 190), cr[:70], font=_font(18, bold=False), fill=(205, 205, 210))
    d.rectangle((0, H - 150, W, H), fill=(200, 30, 60))
    d.text((40, H - 128), words["read"], font=_font(26), fill=(255, 235, 240))
    d.text((40, H - 88), host, font=_font(40), fill=(255, 255, 255))
    return img


def _slide_points(points, post, words, host, pic=None):
    W, H = 720, 1280
    bg, c1, c2 = _gradient(W, H, post["title"])
    img = bg
    if pic is not None:
        img = Image.blend(_cover(pic, W, H).filter(ImageFilter.GaussianBlur(22)), Image.new("RGB", (W, H), (8, 10, 18)), 0.72)
    d = ImageDraw.Draw(img)
    _tag(d, 40, 90, words["points"], (255, 255, 255), c1, 30)
    y = 210
    f = _font(36)
    for p in points:
        lines = _wrap(d, p, f, W - 120)[:5]
        if y + len(lines) * 50 > H - 200:
            break
        d.ellipse((40, y + 14, 60, y + 34), fill=c2)
        for ln in lines:
            d.text((80, y), ln, font=f, fill=(255, 255, 255))
            y += 50
        y += 34
    d.rectangle((0, H - 150, W, H), fill=(200, 30, 60))
    d.text((40, H - 128), words["read"], font=_font(26), fill=(255, 235, 240))
    d.text((40, H - 88), host, font=_font(40), fill=(255, 255, 255))
    return img


def _slide_end(post, words, host, site_name):
    W, H = 720, 1280
    img, c1, c2 = _gradient(W, H, post["title"] + "end")
    d = ImageDraw.Draw(img)
    f = _font(44)
    for i, ln in enumerate(_wrap(d, words["read"], f, W - 80)[:2]):
        d.text(((W - d.textlength(ln, font=f)) / 2, 470 + i * 60), ln, font=f, fill=(255, 255, 255))
    hf = _font(56)
    d.rounded_rectangle((40, 610, W - 40, 720), 30, fill=(255, 255, 255))
    d.text(((W - d.textlength(host, font=hf)) / 2, 628), host, font=hf, fill=c1)
    sf = _font(34)
    d.text(((W - d.textlength(site_name, font=sf)) / 2, 790), site_name, font=sf, fill=(255, 255, 255))
    return img


def make_short(post, category, site_name, base, out: Path, seconds=24):
    """~24 s 720x1280 video: photo slides with the headline, a key-points slide, and an end slide with the link."""
    exe = ffmpeg_exe()
    if not exe:
        raise RuntimeError("ffmpeg नहीं मिला (requirements में imageio-ffmpeg चाहिए)")
    words, host = _words(post), _host(base) or site_name
    pics = _photos(post, 3)
    slides = []
    if pics:
        slides.append(_slide_photo(pics[0][0], pics[0][1], post, category, words, host))
    else:
        slides.append(_slide_photo(None, None, post, category, words, host))
    pts = key_points(post)
    if pts:
        slides.append(_slide_points(pts, post, words, host, pics[0][0] if pics else None))
    for pic, meta in pics[1:3]:
        slides.append(_slide_photo(pic, meta, post, category, words, host, title=False))
    slides.append(_slide_end(post, words, host, site_name))
    per = max(3.0, round(seconds / len(slides), 2))
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        lst = []
        for i, sl in enumerate(slides):
            p = Path(tmp) / f"s{i}.jpg"
            sl.save(p, "JPEG", quality=90)
            lst.append(f"file '{p}'\nduration {per}")
        lst.append(f"file '{Path(tmp) / f's{len(slides) - 1}.jpg'}'")
        (Path(tmp) / "list.txt").write_text("\n".join(lst), encoding="utf-8")
        part = out.with_suffix(".part.mp4")
        cmd = [exe, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(Path(tmp) / "list.txt"),
               "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
               "-vf", "scale=720:1280,format=yuv420p,fps=25", "-c:v", "libx264", "-preset", "veryfast",
               "-tune", "stillimage", "-crf", "26", "-c:a", "aac", "-b:a", "64k", "-shortest",
               "-movflags", "+faststart", str(part)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode != 0 or not part.exists():
            raise RuntimeError("वीडियो नहीं बना: " + (r.stderr or "")[-200:])
        part.replace(out)
    log(f"🎬 वीडियो बना: {out.name} ({out.stat().st_size // 1024} KB, {len(slides)} स्लाइड)")
    return out

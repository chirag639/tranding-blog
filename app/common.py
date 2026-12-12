"""Shared helpers: paths, time, logging hooks, slugs."""
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = ROOT / "templates"
STATIC_DIR = ROOT / "static"
IST = timezone(timedelta(minutes=330))

_hooks = []


def add_log_hook(fn):
    _hooks.append(fn)


def log(msg: str):
    print(f"[{datetime.now(IST):%H:%M:%S}] {msg}", flush=True)
    for h in _hooks:
        try:
            h(msg)
        except Exception:
            pass


def now() -> datetime:
    return datetime.now(IST).replace(microsecond=0)


def ascii_slug(text: str, max_words: int = 8) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9\s-]", " ", text).lower()
    words = [w for w in re.split(r"[\s-]+", text) if w][:max_words]
    return "-".join(words)


def norm_topic(text: str) -> str:
    text = unicodedata.normalize("NFKC", (text or "").lower())
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(sorted(set(text.split())))


def word_count(text: str) -> int:
    return len(re.findall(r"\S+", re.sub(r"[#*_>|`\-]", " ", text or "")))

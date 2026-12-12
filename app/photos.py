"""Free, commercial-use photos for each post.

1. Pexels (free API key: https://www.pexels.com/api/ → set PEXELS_API_KEY)  — free for commercial use
2. Openverse (no key needed) — Creative Commons photos that allow commercial use; credit is shown under the photo

The writer AI gives generic visual search phrases (places, objects, scenes — never a person's name),
so we never put a misleading photo of a real person next to a news story.
"""
import os

import requests

from .common import log

UA = {"User-Agent": "TrendingBlogAgent/1.0"}


def _pexels(query, n):
    key = os.getenv("PEXELS_API_KEY")
    if not key:
        return []
    log(f"📸 Pexels पर फ़ोटो खोज रहा है: {query}")
    r = requests.get("https://api.pexels.com/v1/search", timeout=20, headers={"Authorization": key},
                     params={"query": query, "per_page": max(5, n * 3), "orientation": "landscape"})
    r.raise_for_status()
    out = []
    for p in r.json().get("photos", []):
        out.append({"url": p["src"].get("large2x") or p["src"]["large"], "thumb": p["src"].get("large") or p["src"]["medium"],
                    "width": p.get("width"), "height": p.get("height"), "page": p.get("url"),
                    "credit": p.get("photographer", "Pexels"), "credit_url": p.get("photographer_url") or p.get("url"),
                    "source": "Pexels", "license": "Pexels License", "id": f"pexels:{p['id']}"})
    return out


def _openverse(query, n):
    log(f"📸 Openverse पर फ्री फ़ोटो खोज रहा है: {query}")
    r = requests.get("https://api.openverse.org/v1/images/", timeout=25, headers=UA, params={
        "q": query, "license_type": "commercial,modification", "page_size": max(8, n * 4),
        "aspect_ratio": "wide", "mature": "false"})
    r.raise_for_status()
    out = []
    for p in r.json().get("results", []):
        if (p.get("width") or 0) < 1000 or not p.get("url"):
            continue
        lic = f"CC {p.get('license', '').upper()} {p.get('license_version', '')}".strip()
        if (p.get("license") or "").lower() in ("cc0", "pdm"):
            lic = "Public Domain"
        out.append({"url": p["url"], "thumb": p.get("thumbnail") or p["url"], "width": p.get("width"),
                    "height": p.get("height"), "page": p.get("foreign_landing_url"),
                    "credit": p.get("creator") or p.get("source") or "Openverse",
                    "credit_url": p.get("creator_url") or p.get("foreign_landing_url"),
                    "source": (p.get("source") or "Openverse").replace("_", " ").title(), "license": lic,
                    "license_url": p.get("license_url"), "id": f"openverse:{p['id']}"})
    return out


def find_images(queries, n, used_ids=()):
    """queries: [(english_search_phrase, hindi_alt_text)], returns up to n distinct photos."""
    used = set(used_ids)
    picked = []
    for i, (q, alt) in enumerate(queries):
        if len(picked) >= n:
            break
        for source in (_pexels, _openverse):
            try:
                found = [p for p in source(q, n) if p["id"] not in used]
            except Exception as e:
                log(f"  फ़ोटो सर्च फेल ({source.__name__[1:]}): {str(e)[:120]}")
                continue
            if found:
                photo = found[0]
                photo["alt"] = alt or q
                used.add(photo["id"])
                picked.append(photo)
                break
    # not enough distinct queries? take extra results from the first query
    if len(picked) < n and queries:
        for source in (_pexels, _openverse):
            try:
                for p in source(queries[0][0], n):
                    if len(picked) >= n:
                        break
                    if p["id"] not in used:
                        p["alt"] = queries[0][1] or queries[0][0]
                        used.add(p["id"])
                        picked.append(p)
            except Exception:
                pass
            if len(picked) >= n:
                break
    return picked

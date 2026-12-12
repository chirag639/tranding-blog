"""Free, commercial-use photos for each post — no API key needed.

1. Wikipedia: the main photo of the topic's Wikipedia article (only files on Wikimedia Commons = free licence;
   "fair use" posters/logos hosted on Wikipedia itself are skipped)
2. Wikimedia Commons search for the article's scene phrases
3. Openverse (Creative Commons, commercial use allowed)
4. Pexels — only if PEXELS_API_KEY is set
Credit + licence are shown under every photo.

The writer AI gives generic visual search phrases (places, objects, scenes — never a person's name),
so we never put a misleading photo of a real person next to a news story.
"""
import os
import re
import unicodedata
from urllib.parse import quote, unquote

import requests

from .common import log

UA = {"User-Agent": "TrendingBlogAgent/1.0 (https://github.com/chirag639/tranding-blog; blog photo picker)"}
COMMONS = "https://commons.wikimedia.org/w/api.php"
BAD_TITLE = re.compile(r"map|logo|diagram|flag|coat.of.arms|seal|icon|chart|graph|symbol|signature|\.svg|\.gif|\.tif", re.I)


def _plain(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html or "")).strip()


def _commons_info(titles, width=1280):  # 1280 / 960 = Wikimedia standard thumbnail sizes
    """imageinfo (url, size, licence, author) for Commons file titles."""
    r = requests.get(COMMONS, headers=UA, timeout=25, params={
        "action": "query", "format": "json", "titles": "|".join(titles[:20]), "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": width})
    r.raise_for_status()
    out = []
    for pg in (r.json().get("query", {}).get("pages") or {}).values():
        ii = (pg.get("imageinfo") or [None])[0]
        if not ii or ii.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
            continue
        meta = ii.get("extmetadata") or {}
        lic = _plain((meta.get("LicenseShortName") or {}).get("value", ""))
        if not lic or "fair use" in lic.lower() or "non-free" in lic.lower():
            continue
        out.append({"title": pg.get("title", ""), "url": ii.get("thumburl") or ii["url"],
                    "thumb": (ii.get("thumburl") or ii["url"]).replace(f"/{width}px-", "/960px-"),
                    "width": ii.get("thumbwidth") or ii.get("width"), "height": ii.get("thumbheight") or ii.get("height"),
                    "orig_width": ii.get("width") or 0, "page": ii.get("descriptionurl"),
                    "credit": _plain((meta.get("Artist") or {}).get("value", ""))[:80] or "Wikimedia Commons",
                    "credit_url": ii.get("descriptionurl"), "source": "Wikimedia Commons", "license": lic,
                    "license_url": _plain((meta.get("LicenseUrl") or {}).get("value", "")),
                    "id": "commons:" + pg.get("title", "")})
    return out


def _words(t):
    t = unicodedata.normalize("NFKC", (t or "").lower())
    return {w for w in re.findall(r"\w+", t) if len(w) > 1}


def wikipedia_lead(topic, lang):
    """Main photo of the topic's own Wikipedia article (e.g. the stadium, the phone, the person in the news)."""
    for wl in ([lang, "en"] if lang != "en" else ["en"]):
        try:
            log(f"📸 Wikipedia ({wl}) पर '{topic}' की फ़ोटो देख रहा है")
            s = requests.get(f"https://{wl}.wikipedia.org/w/api.php", headers=UA, timeout=20, params={
                "action": "opensearch", "search": topic, "limit": 1, "format": "json"}).json()
            if not s[1]:
                continue
            title = s[1][0]
            tw, pw = _words(topic), _words(title)
            if not tw or len(tw & pw) / len(pw or {1}) < 0.5:   # wiki page must really be about this topic
                continue
            d = requests.get(f"https://{wl}.wikipedia.org/api/rest_v1/page/summary/{quote(title)}", headers=UA, timeout=20).json()
            src = (d.get("originalimage") or {}).get("source", "")
            if "/wikipedia/commons/" not in src:        # local (non-free / fair-use) file → skip
                continue
            fname = unquote(src.split("/")[-1])
            info = _commons_info([f"File:{fname}"])
            if info and info[0]["orig_width"] >= 600:
                info[0]["wiki_title"] = d.get("title", title)
                return info[0]
        except Exception as e:
            log(f"  Wikipedia फ़ोटो फेल: {str(e)[:100]}")
    return None


def _commons(query, n):
    log(f"📸 Wikimedia Commons पर फ़ोटो खोज रहा है: {query}")
    r = requests.get(COMMONS, headers=UA, timeout=25, params={
        "action": "query", "format": "json", "list": "search", "srnamespace": 6,
        "srsearch": f"{query} filetype:bitmap", "srlimit": max(10, n * 5)})
    r.raise_for_status()
    titles = [x["title"] for x in r.json().get("query", {}).get("search", []) if not BAD_TITLE.search(x["title"])]
    if not titles:
        return []
    info = {i["title"]: i for i in _commons_info(titles)}
    return [info[t] for t in titles if t in info and info[t]["orig_width"] >= 1000]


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


SOURCES = (_commons, _openverse, _pexels)


def find_images(queries, n, used_ids=(), topic=None, lang="hi"):
    """queries: [(english_search_phrase, alt_text)], returns up to n distinct photos."""
    used = set(used_ids)
    picked = []
    if topic and n > 0:
        lead = wikipedia_lead(topic, lang)
        if lead and lead["id"] not in used:
            lead["alt"] = lead.get("wiki_title") or topic
            used.add(lead["id"])
            picked.append(lead)
    for i, (q, alt) in enumerate(queries):
        if len(picked) >= n:
            break
        for source in SOURCES:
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
        for source in SOURCES:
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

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

from . import geo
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
                    "meta": " ".join([pg.get("title", ""), _plain((meta.get("ObjectName") or {}).get("value", "")),
                                      _plain((meta.get("ImageDescription") or {}).get("value", ""))[:400],
                                      _plain((meta.get("Categories") or {}).get("value", "")).replace("|", " ")[:400]]),
                    "id": "commons:" + pg.get("title", "")})
    return out


def _words(t):
    t = unicodedata.normalize("NFKC", (t or "").lower())
    return {w for w in re.findall(r"\w+", t) if len(w) > 1}


def wikipedia_lead(topic, lang, quiet=False):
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
            if d.get("type") == "disambiguation":   # "Shadab (disambiguation)" pages have no real subject photo
                continue
            src = (d.get("originalimage") or {}).get("source", "").split("?")[0]   # Wikipedia adds "?utm_source=..."
            if "/wikipedia/commons/" not in src:        # local (non-free / fair-use) file → skip
                continue
            fname = unquote(src.split("/")[-2] if "/thumb/" in src else src.split("/")[-1])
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
                    "source": "Pexels", "license": "Pexels License", "id": f"pexels:{p['id']}",
                    "meta": (p.get("alt") or "") + " " + (p.get("url") or "")})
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
        out.append({"url": p["url"], "thumb": p["url"], "width": p.get("width"),   # Openverse thumb proxy often fails on cards
                    "height": p.get("height"), "page": p.get("foreign_landing_url"),
                    "credit": p.get("creator") or p.get("source") or "Openverse",
                    "credit_url": p.get("creator_url") or p.get("foreign_landing_url"),
                    "source": (p.get("source") or "Openverse").replace("_", " ").title(), "license": lic,
                    "license_url": p.get("license_url"), "title": (p.get("title") or "")[:160], "id": f"openverse:{p['id']}",
                    "meta": " ".join([p.get("title") or ""] + [t.get("name", "") for t in (p.get("tags") or [])[:25]])})
    return out


# Words that make a photo place-specific: a "parliament building" photo must show OUR country's parliament.
PLACE_WORDS = re.compile(r"parliament|assembly|government|ministry|office|court|building|house|headquarter|capitol|"
                         r"city|town|village|district|street|market|station|airport|hospital|school|college|university|"
                         r"election|polling|vote|rally|protest|police|army|temple|church|mosque|palace|fort|bridge|"
                         r"road|highway|metro|railway|stadium|crowd|flag|monument|square|secretariat|collectorate", re.I)
STOP = {"the", "and", "with", "from", "for", "of", "in", "on", "at", "a", "an", "to", "photo", "image", "view",
        "close", "up", "closeup", "people", "person", "night", "day", "inside", "outside", "front", "modern", "old",
        "new", "big", "large", "small", "indian", "india"}


def fits(photo, query, context):
    """True if the photo really matches the story: shares a word with the search phrase, shows no foreign place
    the story doesn't mention, and — for buildings/places/events — shows a place the story is about."""
    meta = photo.get("meta") or " ".join(str(photo.get(k) or "") for k in ("title", "id", "page", "alt"))
    meta_w = geo.words(meta)
    qw = {w for w in geo.words(query) if w not in STOP and len(w) > 2}
    stem = lambda ws: {w[:5] for w in ws}
    hits = len(stem(qw) & stem(meta_w))
    if qw and hits < (2 if len(stem(qw)) >= 3 else 1):   # "oil well testing" must match more than one stray word
        return False
    foreign = geo.foreign_places(meta) - geo.foreign_places(context)
    if foreign:
        log(f"  ✗ फ़ोटो छोड़ी (कहानी से अलग जगह: {', '.join(sorted(foreign)[:3])}): {str(photo.get('title') or photo.get('id'))[:70]}")
        return False
    if PLACE_WORDS.search(query or ""):
        ctx_foreign = geo.foreign_places(context)
        india_story = geo.mentions_india(context) or not ctx_foreign
        ok = (india_story and geo.mentions_india(meta)) or bool(ctx_foreign & geo.foreign_places(meta))
        if not ok:
            log(f"  ✗ फ़ोटो छोड़ी (जगह पक्की नहीं — भारत/कहानी वाली जगह का ज़िक्र नहीं): {str(photo.get('title') or photo.get('id'))[:70]}")
            return False
    return True


SOURCES = (_commons, _openverse, _pexels)


# Subject photos: the main picture of ONE fixed Wikipedia article (an object, never a person), shown with the label
# "प्रतीकात्मक तस्वीर". A free search for "newspaper" once returned a historical portrait, so nothing is searched here.
SUBJECTS = [(re.compile(rx, re.I), article) for rx, article in (
    (r"cricket|\bipl\b|t20|\bodi\b|\bbbl\b|\bpsl\b|bcci|vijay hazare|ranji|wicket|क्रिकेट|विकेट|रन बना", "Cricket ball"),
    (r"boxing|boxer|बॉक्सिंग|मुक्केबाज़", "Boxing glove"),
    (r"football|fifa|premier league|\buefa\b|फुटबॉल|फ़ुटबॉल", "Ball (association football)"),
    (r"\bfog\b|कोहरा|कोहरे|धुंध", "Fog"),
    (r"cyber|hack|phishing|साइबर|हैक", "Computer keyboard"),
    (r"gold|सोना|सोने|गोल्ड", "Gold bar"),
    (r"\bipo\b|sensex|nifty|\bsebi\b|stock|share market|शेयर|आईपीओ", "Bombay Stock Exchange"),
    (r"\bgst\b|\btax\b|\bfd\b|\bbank\b|salary|loan|बैंक|टैक्स|ब्याज|वेतन", "Automated teller machine"),
    (r"box office|\bott\b|hotstar|netflix|movie|film|trailer|फ़िल्म|फिल्म|सिनेमा|रिलीज़", "Movie theater"),
    (r"smartphone|iphone|galaxy|oppo|vivo|redmi|oneplus|स्मार्टफोन|मोबाइल", "Smartphone"),
    (r"openai|chatgpt|claude|gemini|oracle|\bai\b|artificial|एआई", "Data center"),
    (r"exam|result|admit card|score ?card|\bcat\b|\brrb\b|\bssc\b|\bcbse\b|परीक्षा|रिजल्ट|परिणाम जारी", "Pencil"),
    (r"supermoon|cold moon|full moon|सुपरमून|पूर्णिमा", "Full moon"),
    (r"rain|monsoon|cyclone|बारिश|मानसून|तूफान", "Rain"),
)]
ALIASES = {"pm modi": "Narendra Modi", "modi": "Narendra Modi", "rahul gandhi": "Rahul Gandhi", "rohit": "Rohit Sharma",
           "virat": "Virat Kohli", "gambhir": "Gautam Gambhir", "gavaskar": "Sunil Gavaskar", "ongc": "Oil and Natural Gas Corporation"}


def subject_photo(text, lang="hi"):
    """A labelled photo of the story's subject (a cricket ball, fog, an ATM ...), or None."""
    for rx, article in SUBJECTS:
        if rx.search(text or ""):
            lead = wikipedia_lead(article, "en")
            if lead and not BAD_TITLE.search(lead.get("title") or ""):
                lead["alt"] = "Representational photo" if lang == "en" else "प्रतीकात्मक तस्वीर"
                lead["generic"] = True
                return lead
            return None
    return None


def title_names(title):
    """English names written in the headline: "Karan Johar ने CarryMinati को" -> ["Karan Johar", "CarryMinati"]."""
    names = re.findall(r"\b[A-Z][A-Za-z.]+(?:\s+(?:of|the|and|&|[A-Z][A-Za-z.]+))*\s+[A-Z][A-Za-z.]+\b|\b[A-Z][a-z]+[A-Z][A-Za-z]+\b", title or "")
    low = (title or "").lower()
    out = [full for short, full in ALIASES.items() if re.search(rf"\b{re.escape(short)}\b", low)]
    for x in names:
        out += [y.strip() for y in re.split(r"\s+vs?\.?\s+", x) if y.strip()]
        w = x.split()
        if len(w) > 2 and w[1][:1].isupper():      # "Anil Kapoor Dragon First Look" -> also "Anil Kapoor"
            out.append(" ".join(w[:2]))
    return list(dict.fromkeys(ALIASES.get(x.lower(), x) for x in out))[:6]


def _same_name(lead, name):
    """The Wikipedia page is exactly the person/thing in the headline, not something similar."""
    strip = lambda s: {w for w in _words(re.sub(r"\(.*?\)", " ", s or ""))}
    return bool(strip(name)) and strip(lead.get("wiki_title")) == strip(name)


JUDGE_SYSTEM = "You are the photo editor of an Indian news site. You are strict: a wrong photo is worse than no photo."

JUDGE_PROMPT = """Story: {story}

Photos (only their title/description is known):
{rows}

Which photos fit this story? Accept a photo only if it shows
- a person, team, company, place or product that this story is mainly about, or
- a neutral scene or object of exactly this subject (a cyber attack story: a computer screen; a fog story: a foggy road).
Reject: another person, politician, team, country, sport or event; sad or artistic pictures; logos, maps, documents;
anything whose description does not make clear what it shows.
Answer with the numbers only, best first, like: 3, 1
If none fits, answer: NONE"""

NAMES_PROMPT = """Story: {story}

Write the exact English Wikipedia article titles of the 1 to 4 main people, teams, companies, places or products in this story,
most important first, one per line. Full names (e.g. "Narendra Modi", "Bank of India", "Jake Paul"). Nothing else."""


def judge(story, cands):
    """Ask the AI which candidate photos really belong to the story. Returns them best first."""
    from . import llm
    rows = "\n".join(f"{k}. {re.sub(r'[_%]+', ' ', unquote(_describe(c)))[:230]}" for k, c in enumerate(cands, 1))
    out, _ = llm.complete(JUDGE_SYSTEM, JUDGE_PROMPT.format(story=story[:700], rows=rows), min_len=0)
    if "NONE" in out.upper():
        return []
    order = [int(x) for x in re.findall(r"\d+", out.strip().splitlines()[-1])]
    return [cands[k - 1] for k in dict.fromkeys(order) if 0 < k <= len(cands)]


def _describe(c):
    wiki = f"Main photo of the Wikipedia article '{c['wiki_title']}'. " if c.get("wiki_title") else ""
    return wiki + (c.get("meta") or c.get("title") or str(c.get("page") or c.get("url") or ""))


def story_names(story):
    """Main names of an older story that was saved without them."""
    from . import llm
    out, _ = llm.complete(JUDGE_SYSTEM, NAMES_PROMPT.format(story=story[:900]), min_len=2)
    return [x.strip(" -*•\"'.0123456789") for x in out.splitlines() if 2 < len(x.strip()) < 60][:4]


def find_images(queries, n, used_ids=(), topic=None, lang="hi", entities=(), context="", category="news", extra=(), title="", use_ai=True):
    """Photos that really match the story: collect candidates (Wikipedia photo of each main name and of the topic, then
    scene photos for the writer's phrases) and let the AI photo editor accept or reject each one. The exact person/company
    named in the headline is always trusted. If nothing fits: a labelled subject photo, else no photo (the page then
    shows the title card). queries: [(english_search_phrase, alt_text)]. Returns up to n photos."""
    if n <= 0:
        return []
    used = set(used_ids)
    context = context or " ".join([topic or ""] + [q for q, _ in queries])
    cands, ids = [], set()

    def add(p):
        if p and p["id"] not in ids and not BAD_TITLE.search(p.get("title") or ""):
            ids.add(p["id"])
            cands.append(p)

    trusted = []
    in_title = title_names(title)
    names = list(dict.fromkeys(in_title + [e for e in (entities or []) if e][:4]))
    for name in names[:7]:                                   # the same player's photo may repeat across posts
        lead = wikipedia_lead(name, "en")
        if lead and lead["id"] not in ids and not BAD_TITLE.search(lead.get("title") or ""):
            lead["alt"] = lead.get("wiki_title") or name
            add(lead)
            if name in in_title and _same_name(lead, name):
                trusted.append(lead)
    if use_ai and topic and len(topic.split()) > 1:                     # one-word topics ("District") are too vague
        lead = wikipedia_lead(topic, lang)
        if lead and not geo.foreign_places(lead.get("meta", "") + " " + lead.get("wiki_title", "")) - geo.foreign_places(context):
            lead["alt"] = lead.get("wiki_title") or topic
            add(lead)
    for p in extra:
        add(p)
    label = "Representational photo" if lang == "en" else "प्रतीकात्मक तस्वीर"
    for q, alt in (queries if use_ai else []):
        got = 0
        for source in SOURCES:
            if got >= 4 or len(cands) >= 14:
                break
            try:
                found = [p for p in source(q, n) if p["id"] not in used and fits(p, q, context)][:4]
            except Exception as e:
                log(f"  फ़ोटो सर्च फेल ({source.__name__[1:]}): {str(e)[:120]}")
                continue
            for p in found:
                p["alt"] = f"{label}: {alt}" if alt else label
                add(p)
            got += len(found)
    judged = []
    if use_ai and cands:
        try:
            judged = judge(f"{title}\n{context}", cands)
            log(f"  🖼️ फ़ोटो एडिटर: {len(cands)} में से {len(judged)} सही लगीं")
        except Exception as e:      # AI not available: only photos of the names in the headline are safe
            log(f"  फ़ोटो एडिटर उपलब्ध नहीं ({str(e)[:80]})")
    picked = (trusted + [p for p in judged if p not in trusted])[:n]
    if not picked:
        g = subject_photo(f"{title} {topic or ''}", lang)
        if g:
            picked.append(g)
    return picked


def find_video(topic, keyword=None):
    """A recent, embeddable YouTube video about the topic (needs a free YOUTUBE_API_KEY from Google Cloud).
    Shown with YouTube's own player, so the channel keeps its views and credit."""
    key = os.getenv("YOUTUBE_API_KEY")
    if not key:
        return None
    from datetime import datetime, timedelta, timezone
    since = (datetime.now(timezone.utc) - timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
    log(f"🎬 YouTube पर '{keyword or topic}' का वीडियो खोज रहा है")
    r = requests.get("https://www.googleapis.com/youtube/v3/search", timeout=20, params={
        "key": key, "part": "snippet", "q": keyword or topic, "type": "video", "videoEmbeddable": "true",
        "safeSearch": "strict", "order": "relevance", "publishedAfter": since, "regionCode": "IN", "maxResults": 8})
    r.raise_for_status()
    tw = _words(topic) | _words(keyword or "")
    for it in r.json().get("items", []):
        sn = it.get("snippet") or {}
        vid = (it.get("id") or {}).get("videoId")
        if not vid or sn.get("liveBroadcastContent") == "live":
            continue
        if tw and not (tw & _words(sn.get("title", ""))):   # title must share a word with the topic
            continue
        import html as _html
        return {"id": vid, "title": _html.unescape(_plain(sn.get("title", "")))[:120],
                "channel": _html.unescape(_plain(sn.get("channelTitle", "")))[:60]}
    return None

"""Trend discovery + research.

Sources (all free, no API key):
  * Google Trends "Trending now" RSS feed      -> what people are searching right now
  * Google News RSS (top stories + search)     -> latest coverage for each topic
  * The news articles linked from Trends       -> full text for fact-gathering
  * Wikipedia summary                          -> background context
"""
import html
import re
import urllib.parse
import xml.etree.ElementTree as ET

import requests

from . import geo
from .common import log

UA = {"User-Agent": "Mozilla/5.0 (compatible; TrendingBlogAgent/1.0; +https://github.com)"}
HT = "{https://trends.google.com/trending/rss}"
TIMEOUT = 20

# Scripts we cannot write well for a Hindi/English blog (Tamil, Telugu, Kannada, Malayalam, Bengali, Gujarati, Gurmukhi, Odia, Arabic, CJK ...)
OTHER_SCRIPTS = re.compile(r"[ঀ-෿؀-ۿ぀-鿿가-힯]")


def _get(url, **kw):
    r = requests.get(url, headers=UA, timeout=TIMEOUT, **kw)
    r.raise_for_status()
    return r


def _traffic(value: str) -> int:
    v = (value or "").replace(",", "").replace("+", "").strip().upper()
    mult = 1
    if v.endswith("K"):
        mult, v = 1_000, v[:-1]
    elif v.endswith("M"):
        mult, v = 1_000_000, v[:-1]
    elif v.endswith("L"):
        mult, v = 100_000, v[:-1]
    try:
        return int(float(v) * mult)
    except ValueError:
        return 0


def google_trends(geo: str) -> list[dict]:
    """Return trending searches with their news items, highest traffic first."""
    out = []
    log(f"🔭 Google Trends ({geo}) स्कैन कर रहा है")
    for url in (f"https://trends.google.com/trending/rss?geo={geo}",
                f"https://trends.google.com/trends/trendingsearches/daily/rss?geo={geo}"):
        try:
            root = ET.fromstring(_get(url).content)
        except Exception as e:
            log(f"Trends feed failed ({url}): {e}")
            continue
        for item in root.iter("item"):
            news = []
            for n in item.findall(f"{HT}news_item"):
                news.append({
                    "title": html.unescape(n.findtext(f"{HT}news_item_title", "") or ""),
                    "snippet": html.unescape(n.findtext(f"{HT}news_item_snippet", "") or ""),
                    "url": n.findtext(f"{HT}news_item_url", "") or "",
                    "source": n.findtext(f"{HT}news_item_source", "") or "",
                })
            out.append({
                "topic": (item.findtext("title") or "").strip(),
                "traffic": _traffic(item.findtext(f"{HT}approx_traffic", "")),
                "news": news,
                "started": item.findtext("pubDate", "") or "",
                "source": "google_trends",
            })
        if out:
            break
    out.sort(key=lambda t: t["traffic"], reverse=True)
    return out


def google_news_rss(query: str | None, lang: str, geo: str, limit: int = 8) -> list[dict]:
    hl = f"{lang}-{geo}" if lang != "en" else f"en-{geo}"
    ceid = f"{geo}:{lang}"
    if query:
        url = (f"https://news.google.com/rss/search?q={urllib.parse.quote(query + ' when:2d')}"
               f"&hl={hl}&gl={geo}&ceid={ceid}")
    else:
        url = f"https://news.google.com/rss?hl={hl}&gl={geo}&ceid={ceid}"
    log(f"📰 Google News पर सर्च: {query}" if query else "📰 Google News टॉप स्टोरीज़ देख रहा है")
    try:
        root = ET.fromstring(_get(url).content)
    except Exception as e:
        log(f"Google News RSS failed: {e}")
        return []
    items = []
    for item in list(root.iter("item"))[:limit]:
        desc = re.sub(r"<[^>]+>", " ", html.unescape(item.findtext("description", "") or ""))
        src = item.find("source")
        items.append({
            "title": html.unescape(item.findtext("title", "") or ""),
            "snippet": re.sub(r"\s+", " ", desc).strip(),
            "url": item.findtext("link", "") or "",
            "source": src.text if src is not None else "",
            "date": item.findtext("pubDate", "") or "",
        })
    return items


def article_text(url: str, max_chars: int = 3000) -> str:
    from urllib.parse import urlparse
    log(f"🌐 आर्टिकल पढ़ रहा है: {urlparse(url).netloc}")
    try:
        import trafilatura
        raw = _get(url).text
        text = trafilatura.extract(raw, include_comments=False, include_tables=True) or ""
        return re.sub(r"\n{3,}", "\n\n", text)[:max_chars]
    except Exception as e:
        log(f"  article fetch failed: {url[:80]} ({e.__class__.__name__})")
        return ""


def wikipedia_summary(topic: str, lang: str) -> str:
    log(f"📚 Wikipedia पर बैकग्राउंड: {topic}")
    for wl in ([lang, "en"] if lang != "en" else ["en"]):
        try:
            s = _get(f"https://{wl}.wikipedia.org/w/api.php",
                     params={"action": "opensearch", "search": topic, "limit": 1, "format": "json"}).json()
            if not s[1]:
                continue
            title = s[1][0]
            d = _get(f"https://{wl}.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(title)}").json()
            if d.get("extract"):
                return f"{d.get('title')}: {d['extract']}"[:1500]
        except Exception:
            continue
    return ""


def discover_topics(cfg) -> list[dict]:
    topics = google_trends(cfg["geo"])
    log(f"Google Trends: {len(topics)} topics")
    if len(topics) < 5:  # fallback / top-up: Google News top stories
        for n in google_news_rss(None, cfg["language"], cfg["geo"], limit=15):
            headline = re.sub(r"\s+-\s+[^-]+$", "", n["title"])
            topics.append({"topic": headline, "traffic": 0, "news": [n], "source": "google_news"})
        log(f"After Google News top-up: {len(topics)} topics")
    return topics


STOP = set("""the a an and or of in on at to for with from by is are was were be as it its this that these those
after before over under about into vs v live today latest news update updates new top full list kya hai ka ki ke
में की का के है और से को पर ने भी during users says said will how what why when here know check out amid""".split())
GENERIC = set("""sir district news today live update updates result results weather match score video photo song
movie film game rate rates price prices holiday holidays exam admit card job jobs school college bank market stock
share gold silver petrol diesel date time mausam khabar samachar aaj kal breaking trending viral rashifal horoscope
panchang calendar election elections list chart""".split()) | {"समाचार", "मौसम", "खबर", "ख़बर", "राशिफल", "आज"}
MONTHS = r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|जनवरी|फरवरी|मार्च|अप्रैल|मई|जून|जुलाई|अगस्त|सितंबर|अक्टूबर|नवंबर|दिसंबर"
DATE_TOPIC = re.compile(rf"^\s*(\d{{1,2}}\s*({MONTHS})\w*|({MONTHS})\w*\s*\d{{1,2}})(\s*,?\s*\d{{4}})?\s*$"
                        r"|^\s*(aaj|today'?s?|आज)\s*(ka|ki|का|की)?\s*(rashifal|horoscope|राशिफल|panchang|पंचांग|date|tarikh)", re.I)


def content_words(text):
    t = geo.norm(text)
    return {w for w in re.findall(r"[a-z0-9]+|[\u0900-\u097f]+", t) if len(w) > 2 and w not in STOP}


def is_generic(topic: str) -> bool:
    w = content_words(topic)
    return not w or (len(w) == 1 and (next(iter(w)) in GENERIC or len(topic.strip()) <= 3))


def topic_problem(t: dict) -> str | None:
    """Why a trend makes a poor article (None = fine)."""
    name = t["topic"]
    if DATE_TOPIC.search(name):
        return "तारीख़/राशिफल जैसा आम टॉपिक"
    if is_generic(name) and len(t.get("news") or []) < 2:
        return "बहुत आम शब्द, साफ़ खबर नहीं"
    return None


def _anchor(topic):
    """The real story behind a trend = the headlines Google Trends itself attached to it."""
    heads = [n["title"] for n in topic.get("news", []) if n.get("title")]
    words = content_words(topic["topic"]) | set().union(*[content_words(h) for h in heads[:4]] or [set()])
    return heads, {w for w in words if w not in GENERIC} or words


def on_story(item, anchor_words, anchor_foreign, need):
    text = f"{item.get('title', '')} {item.get('snippet', '')}"
    if len(content_words(text) & anchor_words) < need:
        return False
    extra = geo.foreign_places(item.get("title", "")) - anchor_foreign
    return not (extra and not anchor_foreign)   # an Indian story must not pull in US/UK/... coverage


def research(topic: dict, cfg) -> dict:
    """Collect facts for one topic. Returns a dict the writer turns into an article."""
    name = topic["topic"]
    log(f"Researching: {name}")
    heads, anchor_words = _anchor(topic)
    anchor_foreign = geo.foreign_places(" ".join(heads + [name]))
    need = 1 if len(anchor_words) < 4 else 2
    news = list(topic.get("news", []))
    seen = {n["url"] for n in news}
    query = name if not is_generic(name) or not heads else re.sub(r"\s+-\s+[^-]+$", "", heads[0])
    dropped = 0
    for n in google_news_rss(query, cfg["language"], cfg["geo"]) + (
            google_news_rss(query, "en", cfg["geo"], limit=5) if cfg["language"] != "en" else []):
        if n["url"] in seen:
            continue
        if not on_story(n, anchor_words, anchor_foreign, need):
            dropped += 1
            continue
        news.append(n)
        seen.add(n["url"])
    if dropped:
        log(f"  🧹 {dropped} बेमेल खबरें हटाईं (दूसरी कहानी / दूसरा देश)")

    full_texts = []
    direct = [n for n in news if n.get("url") and "news.google.com" not in n["url"]]
    for n in direct[:6]:  # real publisher pages (Google News links cannot be opened)
        if len(full_texts) >= 4:
            break
        if n["source"] not in {x["source"] for x in full_texts}:
            t = article_text(n["url"], 4500)
            if len(t) > 400:
                full_texts.append({"source": n.get("source", ""), "title": n["title"], "url": n["url"], "text": t})

    return {
        "topic": name,
        "focus": heads[0] if heads else "",
        "traffic": topic.get("traffic", 0),
        "started": topic.get("started", ""),
        "news": news[:12],
        "full_texts": full_texts,
        "background": "" if is_generic(name) else wikipedia_summary(name, cfg["language"]),
    }


def research_is_enough(r: dict) -> bool:
    """Never write from thin air: require real coverage to work from."""
    chars = sum(len(t["text"]) for t in r["full_texts"]) + sum(len(n["title"]) + len(n["snippet"]) for n in r["news"])
    outlets = {n.get("source") for n in r["news"] if n.get("source")}
    return len(outlets) >= 2 and chars >= 600 and sum(len(t["text"]) for t in r["full_texts"]) >= 1200


def is_writable_topic(topic: str, cfg) -> bool:
    t = topic.lower()
    if len(t) < 3 or OTHER_SCRIPTS.search(topic):
        return False
    return not any(b.lower() in t for b in cfg.get("blocked_keywords", []))

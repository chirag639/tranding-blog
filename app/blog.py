"""Public blog: renders pages straight from the database (fast in-memory cache)."""
import json
import re
from datetime import datetime, timedelta
from email.utils import format_datetime
from functools import lru_cache
from urllib.parse import quote
from xml.sax.saxutils import escape

import markdown
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markdown.extensions.toc import slugify_unicode

import hashlib

from .common import STATIC_DIR, TEMPLATES_DIR, now
from .pages import static_pages

env = Environment(loader=FileSystemLoader(TEMPLATES_DIR), autoescape=select_autoescape(["html"]))
MONTHS = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]


def fmt_date(iso, lang="hi"):
    d = datetime.fromisoformat(iso)
    if lang in ("en", "hinglish"):
        return f"{d.day} {d:%b %Y}, {d:%I:%M %p}"
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}, {d:%I:%M %p}"


env.filters["date"] = fmt_date


def card_thumb(p, base):
    """Small picture for cards. Unscaled PNG originals can be over 1 MB, so those use our own title card."""
    imgs = p.get("images") or []
    url = (imgs[0].get("thumb") or imgs[0].get("url") or "") if imgs else ""
    if not url or ("/thumb/" not in url and ".png" in url.lower()):
        return f"{base}/og/{p['slug']}.jpg"
    return url.replace("/960px-", "/500px-") if "wikimedia.org" in url else url


env.filters["card_thumb"] = card_thumb
env.filters["tojson_ld"] = lambda d: json.dumps(d, ensure_ascii=False).replace("</", "<\\/")


# words from our own writing prompt that a model sometimes copies into the article ("**Opening paragraph**")
LABEL_LEAK = re.compile(r"^[ \t]*\**[ \t]*(opening paragraph|intro(duction)? paragraph|key takeaways? box)\s*:?\s*\**\s*:?[ \t]*",
                        re.I | re.M)


@lru_cache(maxsize=512)
def md_to_html(body: str):
    body = LABEL_LEAK.sub("", body)
    md = markdown.Markdown(extensions=["tables", "sane_lists", "toc", "attr_list"],
                           extension_configs={"toc": {"slugify": slugify_unicode, "toc_depth": "2"}})
    out = md.convert(body)
    toc = tuple((t["id"], t["name"]) for t in md.toc_tokens)
    out = out.replace("<table>", '<div class="table-wrap"><table>').replace("</table>", "</table></div>")
    return out, toc


def ad_box(code):
    """Wrap a network's ad code. Banners wider than a phone (e.g. 728x90, 468x60) get the
    'ad-wide' class so CSS can hide them on small screens instead of breaking the layout."""
    code = (code or "").strip()
    if not code:
        return ""
    m = re.search(r"['\"]?width['\"]?\s*:\s*(\d+)", code)
    wide = bool(m and int(m.group(1)) > 340)
    return f'<div class="ad{" ad-wide" if wide else ""}">{code}</div>'


env.globals["ad_box"] = ad_box


def ad_unit(s, slot_key):
    client, slot = s.get("adsense_client"), (s.get("adsense_slots") or {}).get(slot_key)
    if not (client and slot):
        return ad_box((s.get("custom_ads") or {}).get(slot_key, ""))
    return (f'<div class="ad"><ins class="adsbygoogle" style="display:block;text-align:center" '
            f'data-ad-layout="in-article" data-ad-format="fluid" data-ad-client="{client}" data-ad-slot="{slot}"></ins>'
            f'<script>(adsbygoogle=window.adsbygoogle||[]).push({{}});</script></div>')


def inject_ads(body_html, s):
    top, mid = ad_unit(s, "in_article_top"), ad_unit(s, "in_article_middle")
    if top:
        parts = body_html.split("</p>", 2)
        if len(parts) == 3:
            body_html = parts[0] + "</p>" + parts[1] + "</p>" + top + parts[2]
    if mid:
        heads = [m.start() for m in re.finditer(r"<h2", body_html)]
        if len(heads) >= 3:
            i = heads[len(heads) // 2]
            body_html = body_html[:i] + mid + body_html[i:]
    return body_html


def figure(img, eager=False, fallback=""):
    if not img:
        return ""
    from html import escape as h
    credit = h(img.get("credit") or img.get("source", ""))
    if img.get("credit_url"):
        credit = f'<a href="{h(img["credit_url"])}" rel="nofollow noopener" target="_blank">{credit}</a>'
    lic = f' · {h(img["license"])}' if img.get("license") and img.get("source") != "Pexels" else ""
    size = f' width="{img["width"]}" height="{img["height"]}"' if img.get("width") and img.get("height") else ""
    onerr = (f"this.onerror=null;this.src='{h(fallback)}';var c=this.nextElementSibling;if(c)c.style.display='none'"
             if fallback else "this.closest('figure').style.display='none'")
    return (f'<figure class="photo"><img src="{h(img["url"])}" alt="{h(img.get("alt", ""))}"{size} '
            f'onerror="{onerr}" '
            f'loading="{"eager" if eager else "lazy"}" decoding="async">'
            f'<figcaption>{h(img.get("alt", ""))} <span>📷 {credit} / {h(img.get("source", ""))}{lic}</span></figcaption></figure>')


def inject_photos(body_html, imgs):
    """Put photo 2 before the 2nd <h2> and photo 3 before the 4th <h2> (and 4 before the 5th)."""
    for img, nth in zip(imgs, (2, 4, 5)):
        heads = [m.start() for m in re.finditer(r"<h2", body_html)]
        if len(heads) >= nth:
            i = heads[nth - 1]
            body_html = body_html[:i] + figure(img) + body_html[i:]
    return body_html


def video_block(v):
    """YouTube's own player (privacy-enhanced mode), loaded only when the reader scrolls to it."""
    if not v or not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", v.get("id", "")):
        return ""
    from html import escape as h
    return (f'<figure class="video"><div class="video-box"><iframe src="https://www.youtube-nocookie.com/embed/{v["id"]}" '
            f'title="{h(v.get("title", ""))}" loading="lazy" allowfullscreen '
            f'allow="accelerometer; encrypted-media; gyroscope; picture-in-picture"></iframe></div>'
            f'<figcaption>{h(v.get("title", ""))} <span>🎬 YouTube / {h(v.get("channel", ""))}</span></figcaption></figure>')


def inject_video(body_html, v):
    """Put the video before the 3rd <h2> (or at the end of a short article)."""
    block = video_block(v)
    if not block:
        return body_html
    heads = [m.start() for m in re.finditer(r"<h2", body_html)]
    if len(heads) >= 3:
        return body_html[:heads[2]] + block + body_html[heads[2]:]
    return body_html + block


def related(post, posts, n=6):
    tags = {t.lower() for t in post.get("tags", [])}
    scored = []
    for p in posts[:400]:
        if p["slug"] == post["slug"] or (post.get("group") and p.get("group") == post.get("group")):
            continue
        sc = (len(tags & {t.lower() for t in p.get("tags", [])}) * 3 + (2 if p["category"] == post["category"] else 0)
              + (3 if p.get("lang") == post.get("lang") else 0))
        scored.append((sc, p["date"], p))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [p for _, _, p in scored[:n]]


POPULAR = {"slugs": []}   # filled by the app from view counters (most read this week)
WEEKDAYS = ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"]


def set_popular(slugs):
    POPULAR["slugs"] = list(slugs)


def popular(posts, n=6):
    by = {p["slug"]: p for p in posts[:600]}
    out = [by[x] for x in POPULAR["slugs"] if x in by][:n]
    return out


LIVE_TRENDS = {"topics": [], "at": ""}
try:
    ASSET_V = hashlib.md5((STATIC_DIR / "style.css").read_bytes()).hexdigest()[:8]
except OSError:
    ASSET_V = "1"
STOP = {"vs", "ka", "ki", "ke", "ko", "se", "me", "mein", "hai", "kya", "kab", "the", "of", "in", "on", "and", "to", "news",
        "latest", "today", "live", "update", "को", "का", "की", "के", "है", "में", "से", "क्या", "कब", "होने", "वाला", "वाली", "आज",
        "january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
        "december", "जनवरी", "फरवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर",
        "दिसंबर"}


def set_live_trends(topics, at=""):
    """Current Google Trends topics (refreshed every hour by the engine)."""
    LIVE_TRENDS["topics"] = [t for t in topics if t][:15]
    LIVE_TRENDS["at"] = at


ACRONYMS = {"ipl", "odi", "bcci", "icc", "isro", "upsc", "ssc", "rrb", "ntpc", "bjp", "t20", "t20i", "gst", "gta", "ind",
            "sl", "sa", "aus", "eng", "nz", "pak", "ban", "wi", "cbse", "neet", "jee", "rbi", "sbi", "ai", "ufc", "wwe",
            "ceo", "nba", "nfl", "fifa", "uefa", "psl", "bbl", "ifl", "isl", "ott", "ipo", "upi", "pm", "cm", "us", "uk", "uae",
            "ssc", "ctet", "hpsc", "bpsc", "uppsc", "rpsc", "kkr", "csk", "rcb", "mi", "srh", "dc", "lsg", "gt", "pbks", "rr"}


def _pretty(t):
    t = re.sub(r"\s+", " ", t).strip(" #")
    out = []
    for w in t.split(" "):
        lw = w.lower()
        if not w.isascii() or w.isupper():
            out.append(w)
        elif lw in ACRONYMS:
            out.append(w.upper())
        elif lw in ("vs", "v", "and", "of", "the", "in", "on", "ka", "ki", "ke", "aur"):
            out.append(lw if out else w[:1].upper() + w[1:])
        else:
            out.append(w[:1].upper() + w[1:])
    return " ".join(out)


WORDS = re.compile(r"[\w\u0900-\u097F]+")   # keeps Hindi words whole (\w alone splits them at vowel signs)


_WORD_INDEX = {"key": None, "rows": []}


def _word_index(posts):
    """(slug, title words, title+tag words) for the newest posts. Built once, reused until a post changes."""
    top = posts[:300]
    key = tuple((p["slug"], p["title"], tuple(p.get("tags", []))) for p in top)
    if _WORD_INDEX["key"] != key:
        rows = []
        for p in top:
            title = set(WORDS.findall(p["title"].lower()))
            rows.append((p["slug"], title, title | set(WORDS.findall(" ".join(p.get("tags", [])).lower()))))
        _WORD_INDEX.update(key=key, rows=rows)
    return _WORD_INDEX["rows"]


def _post_for(posts, topic):
    """Our newest article that best covers a trending search (None if no good match)."""
    words = [w for w in WORDS.findall(topic.lower()) if len(w) > 1 and w not in STOP]
    if not words or all(w.isdigit() for w in words):
        return None
    need = len(words) if len(words) <= 2 else max(2, int(len(words) * 0.7 + 0.5))
    best, best_n = None, 0
    for slug, title, hay in _word_index(posts):
        hits = [w for w in words if w in hay]
        n = len(hits) + sum(w in title for w in words) * 0.5      # a title match counts a bit more
        if len(hits) >= need and any(not w.isdigit() for w in hits) and n > best_n:
            best, best_n = slug, n
    return best


def trending_tags(posts, n=12):
    """What India is searching right now (Google Trends, refreshed hourly), then the most used tags of the
    last day's posts. Each item links to our article on it when there is one."""
    out, seen = [], set()

    from .research import DATE_TOPIC, is_generic

    def add(label):
        if len(out) >= n:
            return
        k = re.sub(r"\W+", " ", label.lower()).strip()
        if not k or k in seen or not (2 < len(k) < 60) or is_generic(label) or DATE_TOPIC.search(label):
            return
        seen.add(k)
        slug = _post_for(posts, label)
        if slug:      # no article yet = the link would open an empty search page
            out.append({"label": _pretty(label), "slug": slug})

    for t in LIVE_TRENDS["topics"]:
        add(t)
    cut = (now() - timedelta(hours=24)).isoformat()
    recent = [p for p in posts[:200] if p.get("date", "") >= cut] or posts[:30]
    count, label = {}, {}
    for p in recent:
        for t in p.get("tags", [])[:4]:
            k = t.strip().lower()
            if 2 < len(k) < 40:
                count[k] = count.get(k, 0) + 1
                label.setdefault(k, t.strip())
    for k, _ in sorted(count.items(), key=lambda x: -x[1]):
        add(label[k])
    return out[:n]


def tag_slug(tag):
    """URL part for a topic page: 'IND vs AUS' -> 'ind-vs-aus', 'मौसम अपडेट' -> 'मौसम-अपडेट'."""
    return re.sub(r"[^0-9a-z\u0900-\u097F]+", "-", (tag or "").strip().lower())[:60].strip("-")


TOPIC_MIN = 3    # a topic page is shown to Google only when it has at least this many articles


def topic_posts(posts, slug):
    """Articles tagged with a topic, newest first, and the topic's display name."""
    items, names = [], {}
    for p in posts[:1500]:
        for t in p.get("tags", []):
            if tag_slug(t) == slug:
                items.append(p)
                names[t.strip()] = names.get(t.strip(), 0) + 1
                break
    name = max(names.items(), key=lambda kv: kv[1])[0] if names else slug.replace("-", " ")
    return items, _pretty(name)


_TOPIC_CACHE = {"key": None, "val": {}}


def topic_index(posts, min_posts=TOPIC_MIN):
    """{slug: (count, newest date)} for topics worth showing to Google: enough articles, and not just a
    longer name for the same articles as another topic ("gta 6" and "gta 6 news" -> only "gta 6")."""
    key = (len(posts), posts[0]["slug"] if posts else "", posts[0].get("updated", "") if posts else "", min_posts)
    if _TOPIC_CACHE["key"] == key:
        return _TOPIC_CACHE["val"]
    sets, dates = {}, {}
    for p in posts[:1500]:
        if p.get("lang") == "hinglish":
            continue
        for t in dict.fromkeys(tag_slug(x) for x in p.get("tags", [])):
            if t:
                sets.setdefault(t, set()).add(p["slug"])
                dates[t] = max(dates.get(t, ""), p.get("updated", p["date"]))
    best = {}
    for t, members in sets.items():
        if len(members) < min_posts:
            continue
        k = frozenset(members)
        if k not in best or (len(t), t) < (len(best[k]), best[k]):
            best[k] = t
    out = {t: (len(sets[t]), dates[t]) for t in best.values()}
    _TOPIC_CACHE.update(key=key, val=out)
    return out


env.filters["tag_slug"] = tag_slug


def seo_keywords(trending, extra=()):
    words, seen = [], set()
    for w in list(extra) + [t["label"] for t in trending]:
        k = w.strip().lower()
        if k and k not in seen:
            seen.add(k)
            words.append(w.strip())
    return ", ".join(words[:20])


def today_label():
    d = now()
    return f"{WEEKDAYS[d.weekday()]}, {d.day} {MONTHS[d.month - 1]} {d.year}"


def ctx(s, base, posts):
    trending = trending_tags(posts)
    return {"keywords": seo_keywords(trending), "asset_v": ASSET_V, "cfg": s, "base": base, "year": now().year, "nav": s["categories"], "ga_id": s.get("ga_id"),
            "gsc": s.get("google_site_verification"), "bing": s.get("bing_site_verification"), "latest": posts[:6],
            "ticker": posts[:10], "trending": trending, "popular": popular(posts),
            "today": today_label()}


LABELS = {
    "hi": {"home": "होम", "min": "मिनट", "toc": "इस लेख में", "faq": "अक्सर पूछे जाने वाले सवाल (FAQ)",
           "sources": "सोर्स और आगे पढ़ें", "share": "शेयर करें", "related": "ये भी पढ़ें", "latest": "ताज़ा लेख",
           "by": "लेखक", "pub": "प्रकाशक", "how": "यह खबर कैसे तैयार हुई",
           "how_src": "{n} न्यूज़ रिपोर्ट पढ़कर तैयार ({names})", "how_trend": "Google Trends पर भारत में {t}+ सर्च",
           "how_ai": "लिखने में AI टूल की मदद ली गई; हर तथ्य नीचे दिए सोर्स से है", "how_fix": "कोई गलती दिखे? हमें बताएँ",
           "updated": "अपडेट"},
    "en": {"home": "Home", "min": "min read", "toc": "In this article", "faq": "Frequently asked questions",
           "sources": "Sources & further reading", "share": "Share", "related": "Read also", "latest": "Latest",
           "by": "By", "pub": "Publisher", "how": "How this story was made",
           "how_src": "Based on {n} news reports ({names})", "how_trend": "{t}+ Google searches in India",
           "how_ai": "Written with the help of an AI tool; every fact comes from the sources below",
           "how_fix": "Spotted a mistake? Tell us", "updated": "Updated"},
    "hinglish": {"home": "Home", "min": "min", "toc": "Is article mein", "faq": "Aksar puchhe jaane wale sawal (FAQ)",
                 "sources": "Sources aur aage padhein", "share": "Share karein", "related": "Ye bhi padhein", "latest": "Taaza articles",
                 "by": "Lekhak", "pub": "Prakashak", "how": "Ye khabar kaise taiyar hui",
                 "how_src": "{n} news reports padhkar taiyar ({names})", "how_trend": "Google Trends par India mein {t}+ search",
                 "how_ai": "Likhne mein AI tool ki madad li gayi; har tathya neeche diye sources se hai",
                 "how_fix": "Koi galti dikhe? Humein batayein", "updated": "Update"},
}
LANG_META = {"en": ("en", "English", "en"), "hi": ("hi", "हिंदी", "hi"), "hinglish": ("hi-Latn", "Hinglish", None)}


def language_links(p, posts_by_slug):
    """Other language versions of the same story (for the switcher + hreflang)."""
    out, hreflangs = [], []
    for lang in ("en", "hi", "hinglish"):
        slug = (p.get("alternates") or {}).get(lang)
        if slug and (slug == p["slug"] or slug in posts_by_slug):
            html_lang, label, hl = LANG_META[lang]
            out.append({"slug": slug, "label": label, "hreflang": html_lang})
            if hl:
                hreflangs.append({"slug": slug, "hreflang": hl})
    return out, (hreflangs if len(hreflangs) > 1 else [])


def news_org(s, base):
    """Who publishes the site, for Google (News/Top stories, knowledge panel): name, logo, trust pages, profiles."""
    org = {"@type": "NewsMediaOrganization", "name": s["site_name"], "url": base + "/",
           "logo": {"@type": "ImageObject", "url": f"{base}/logo.png", "width": 512, "height": 512},
           "publishingPrinciples": f"{base}/editorial-policy/", "correctionsPolicy": f"{base}/editorial-policy/",
           "ethicsPolicy": f"{base}/editorial-policy/", "actionableFeedbackPolicy": f"{base}/contact/"}
    if s.get("publisher_name"):
        org["founder"] = {"@type": "Person", "name": s["publisher_name"], "url": f"{base}/about/#publisher"}
    if s.get("contact_email"):
        org["email"] = s["contact_email"]
        org["contactPoint"] = {"@type": "ContactPoint", "contactType": "customer support", "email": s["contact_email"],
                               "url": f"{base}/contact/"}
    same = [u.strip() for u in (s.get("social_profiles") or []) if isinstance(u, str) and u.strip().startswith("https://")]
    if same:
        org["sameAs"] = same[:10]
    return org


def render_post(s, base, posts, p):
    cat_name = s["categories"].get(p["category"], p["category"])
    body_html, toc = md_to_html(p["body"])
    imgs = p.get("images") or []
    body_html = inject_ads(inject_video(inject_photos(body_html, imgs[1:]), p.get("video")), s)
    url, card = f"{base}/{p['slug']}/", f"{base}/og/{p['slug']}.jpg"
    image = imgs[0]["url"] if imgs else card
    publisher = news_org(s, base)
    lang = p.get("lang") or s.get("language", "hi")
    T = LABELS.get(lang, LABELS["hi"])
    srcs = p.get("sources") or []
    names = ", ".join(dict.fromkeys(x.get("source") for x in srcs if x.get("source")).keys())
    how = [T["how_src"].format(n=len(srcs), names=names[:140])] if srcs else []
    if p.get("traffic"):
        how.append(T["how_trend"].format(t=f"{p['traffic']:,}"))
    how.append(T["how_ai"])
    ld = [{"@context": "https://schema.org", "@type": "NewsArticle", "headline": p["title"][:110],
           "description": p["description"], "datePublished": p["date"],
           "image": [i["url"] for i in imgs[:3]] + [f"{base}/og/{p['slug']}-{r}.jpg" for r in ("16x9", "4x3", "1x1")],
           "thumbnailUrl": card,
           "dateModified": p.get("updated", p["date"]), "inLanguage": LANG_META.get(p.get("lang") or s["language"], (s["language"],))[0], "mainEntityOfPage": url,
           "keywords": ", ".join(p.get("tags", [])), "articleSection": cat_name,
           "author": {"@type": "Organization", "name": s["author"]["name"], "url": f"{base}/about/"},
           "publisher": publisher, "isBasedOn": [x["url"] for x in srcs[:6] if x.get("url")],
           "isAccessibleForFree": True},
          {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
              {"@type": "ListItem", "position": 1, "name": T["home"], "item": base + "/"},
              {"@type": "ListItem", "position": 2, "name": cat_name, "item": f"{base}/category/{p['category']}/"},
              {"@type": "ListItem", "position": 3, "name": p["title"], "item": url}]}]
    if p.get("word_count"):
        ld[0]["wordCount"] = p["word_count"]
    if p.get("faq"):
        ld.append({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}}
            for f in p["faq"]]})
    switch, hl = language_links(p, {x["slug"]: x for x in posts[:600]})
    desc = p["description"] or p.get("excerpt", "")[:160]
    return env.get_template("post.html").render(
        T=T, how=how, noindex=lang == "hinglish", page_lang=LANG_META.get(lang, (lang,))[0], switch=switch, langs=hl,
        **ctx(s, base, posts), page_keywords=", ".join(p.get("tags", [])[:12]), post=p, body_html=body_html, toc=list(toc), cat_name=cat_name, url=url, image=image,
        ld=ld, title=p["title"], description=desc, og_type="article",
        hero=figure(imgs[0], eager=True, fallback=card) if imgs else "",
        ad_bottom=ad_unit(s, "in_article_bottom"), related=related(p, posts),
        read_min=max(2, round(p.get("word_count", 900) / 200)))


def home_sections(s, posts, shown, n=4):
    """Home page blocks: the newest few stories of each category (not already in the top list)."""
    seen = {p["slug"] for p in shown}
    out = []
    for key, name in s["categories"].items():
        items = [p for p in posts[:400] if p["category"] == key and p["slug"] not in seen][:n]
        if items:
            out.append({"key": key, "name": name, "posts": items})
    return out


def render_list(s, base, posts, items, path, page, heading, desc, noindex=False, query=None, page_lang=None):
    per = s["posts_per_page"]
    pages = max(1, -(-len(items) // per))
    if page > pages and not (query is not None and page == 1):
        return None
    is_home = path == "/" and page == 1
    chunk = items[(page - 1) * per: page * per]
    if is_home:   # home: top stories + one block per category; the full list lives at /latest/
        chunk, pages = items[:8], 1
    page_path = path if page == 1 else f"{path}page/{page}/"
    c = ctx(s, base, posts)
    picked, groups = [], set()
    for x in chunk:
        if x.get("group") and x["group"] in groups:
            continue
        groups.add(x.get("group"))
        picked.append(x["title"])
    heads = "; ".join(picked[:3])
    if is_home:
        title = f"{s['site_name']} – आज की ताज़ा खबरें हिंदी और English में"
        desc = f"{s['site_name']}: भारत में आज क्या ट्रेंड कर रहा है — {heads}"
    else:
        title = heading if page == 1 else f"{heading} – पेज {page}"
        desc = f"{desc}: {heads}" if heads and query is None else desc
        if page > 1:
            desc = f"{desc} (पेज {page})"
    desc = desc[:158].rsplit(" ", 1)[0] + "…" if len(desc) > 160 else desc
    return env.get_template("list.html").render(
        **c, page_lang=page_lang, posts=chunk, heading=heading, title=title,
        description=desc, url=base + page_path, page=page, pages=pages, path=path, og_type="website",
        is_home=is_home, image=f"{base}/og-default.jpg", noindex=noindex, query=query,
        sections=home_sections(s, posts, chunk) if is_home else [],
        ld=[{"@context": "https://schema.org", "@type": "WebSite", "name": s["site_name"], "url": base + "/",
             "inLanguage": s["language"], "keywords": c["keywords"],
             "potentialAction": {"@type": "SearchAction", "target": base + "/search/?q={search_term_string}",
                                 "query-input": "required name=search_term_string"}},
            {"@context": "https://schema.org", **news_org(s, base)}] if path == "/" else [])


PAGE_DESC = {
    "about": "{n} के बारे में: कौन चलाता है, खबरें कैसे तैयार होती हैं, हमारे सोर्स और संपर्क की जानकारी।",
    "contact": "{n} से संपर्क करें — सुधार (correction), शिकायत, सुझाव या विज्ञापन के लिए ईमेल और पता।",
    "privacy-policy": "{n} की प्राइवेसी पॉलिसी: कुकीज़, विज्ञापन और एनालिटिक्स से जुड़ी जानकारी।",
    "disclaimer": "{n} का डिस्क्लेमर: खबरों की जानकारी, बाहरी लिंक और AI की मदद से तैयार लेखों के बारे में।",
    "editorial-policy": "{n} की एडिटोरियल पॉलिसी: सोर्स, तथ्य-जाँच, AI का इस्तेमाल और गलती सुधारने का तरीका।",
    "terms": "{n} की नियम और शर्तें — साइट और सामग्री के उपयोग के नियम।",
}


def render_page(s, base, posts, slug):
    pages = static_pages(s | {"site_url": base}, posts)
    if slug not in pages:
        return None
    title, body = pages[slug]
    return env.get_template("page.html").render(
        **ctx(s, base, posts), title=title, description=PAGE_DESC.get(slug, f"{title} — {s['site_name']}").format(n=s["site_name"]),
        body_html=markdown.markdown(body), url=f"{base}/{slug}/", og_type="website",
        image=f"{base}/og-default.jpg", ld=[])


def render_404(s, base, posts):
    return env.get_template("page.html").render(
        **ctx(s, base, posts), title="पेज नहीं मिला", description="पेज नहीं मिला", noindex=True,
        body_html=f'<p>यह पेज मौजूद नहीं है। <a href="{base}/">होम पेज पर जाएँ</a>.</p>',
        url=base + "/404", og_type="website", image=f"{base}/og-default.jpg", ld=[])


def sitemap(s, base, posts):
    """All public pages; every article also lists its photos (Google Images / Discover pick them up faster)."""
    pub = [p for p in posts if p.get("lang") != "hinglish"]
    last = lambda items: max((p.get("updated", p["date"]) for p in items), default=None)
    newest_cat = {}
    for p in pub:
        d = p.get("updated", p["date"])
        if d > newest_cat.get(p["category"], ""):
            newest_cat[p["category"]] = d
    urls = [(base + "/", last(pub[:20]), [])]
    for p in pub:
        imgs = [i["url"] for i in (p.get("images") or [])[:3] if i.get("url")] + [f"{base}/og/{p['slug']}.jpg"]
        urls.append((f"{base}/{p['slug']}/", p.get("updated", p["date"]), imgs))
    urls += [(f"{base}/category/{k}/", newest_cat.get(k), []) for k in s["categories"]]
    urls += [(f"{base}/latest/", last(pub[:20]), [])]
    urls += [(f"{base}/{k}/", last([p for p in pub if (p.get("lang") or s.get("language", "hi")) == code][:20]), [])
             for k, code in (("hindi", "hi"), ("english", "en"))]
    urls += [(f"{base}/topic/{quote(k)}/", d, []) for k, (_, d) in topic_index(pub).items()]
    urls += [(f"{base}/{k}/", None, []) for k in static_pages(s)]
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
           'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">']
    for u, lm, imgs in urls:
        out.append(f"<url><loc>{escape(u)}</loc>" + (f"<lastmod>{lm}</lastmod>" if lm else "")
                   + "".join(f"<image:image><image:loc>{escape(i)}</image:loc></image:image>" for i in imgs) + "</url>")
    return "\n".join(out + ["</urlset>"])


def news_sitemap(s, base, posts):
    cutoff = (now() - timedelta(hours=48)).isoformat()
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
           'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">']
    for p in [p for p in posts if p["date"] >= cutoff and p.get("lang") != "hinglish"][:1000]:
        out.append(f"<url><loc>{escape(base)}/{p['slug']}/</loc><news:news><news:publication>"
                   f"<news:name>{escape(s['site_name'])}</news:name><news:language>{'en' if p.get('lang') == 'en' else 'hi'}</news:language>"
                   f"</news:publication><news:publication_date>{p['date']}</news:publication_date>"
                   f"<news:title>{escape(p['title'])}</news:title></news:news></url>")
    return "\n".join(out + ["</urlset>"])


WEBSUB_HUB = "https://pubsubhubbub.appspot.com/"   # Google's free WebSub hub: tells feed readers/Google about new posts at once


def rss(s, base, posts):
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/"><channel>',
           f"<title>{escape(s['site_name'])}</title><link>{base}/</link>",
           f"<description>{escape(s['site_tagline'])}</description><language>{s['language']}</language>",
           f'<atom:link href="{base}/feed.xml" rel="self" type="application/rss+xml"/>',
           f'<atom:link href="{WEBSUB_HUB}" rel="hub"/>',
           f"<image><url>{base}/logo.png</url><title>{escape(s['site_name'])}</title><link>{base}/</link></image>"]
    if posts:
        out.append(f"<lastBuildDate>{format_datetime(datetime.fromisoformat(posts[0].get('updated', posts[0]['date'])))}</lastBuildDate>")
    for p in posts[:50]:
        if p.get("lang") == "hinglish":
            continue
        imgs = p.get("images") or []
        pic = imgs[0]["url"] if imgs and imgs[0].get("url") else f"{base}/og/{p['slug']}.jpg"
        cat = s["categories"].get(p["category"], p["category"])
        out.append(f"<item><title>{escape(p['title'])}</title><link>{base}/{p['slug']}/</link>"
                   f"<guid>{base}/{p['slug']}/</guid><pubDate>{format_datetime(datetime.fromisoformat(p['date']))}</pubDate>"
                   f"<category>{escape(cat)}</category>"
                   f"<description>{escape(p.get('excerpt') or p['description'])}</description>"
                   f'<media:content url="{escape(pic)}" medium="image"/></item>')
    return "\n".join(out + ["</channel></rss>"])

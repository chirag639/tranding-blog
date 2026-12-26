"""All settings are editable from the dashboard and stored in the database."""
import os

DEFAULTS = {
    # --- Agent control
    "enabled": True,
    "posts_per_run": 1,
    "interval_minutes": 60,
    "max_posts_per_day": 5,
    "active_from": 0,      # hour 0-23 (IST)
    "active_to": 24,       # hour 1-24 (IST)
    "topic_source": "trends_then_queue",   # trends_then_queue | queue_then_trends | queue_only
    "topic_queue": [],
    "min_words": 400,
    "images_per_post": 3,
    "skip_topic_if_covered_within_days": 3,
    "language": "hi",
    "languages": ["en", "hi"],   # Hinglish = Hindi in Roman letters: near-duplicate of the Hindi page, so off
    "geo": "IN",
    "llm_order": "groq,gemini,mistral,openrouter,cerebras,custom,anthropic,xai",
    "blocked_keywords": [
        "death", "dies", "died", "dead", "murder", "killed", "rape", "suicide", "porn", "nude", "leaked video", "mms",
        "मौत", "निधन", "हत्या", "बलात्कार", "आत्महत्या", "मर्डर",
        "satta", "matka", "सट्टा", "betting", "casino", "lottery", "लॉटरी"],

    # --- Website
    "site_name": "ताज़ा ट्रेंड",
    "site_tagline": "आज क्या ट्रेंड कर रहा है — पूरी जानकारी, आसान हिंदी में",
    "site_url": "",
    "locale": "hi_IN",
    "contact_email": "",
    "publisher_name": "",        # real name of the owner / editor shown on About + every article
    "publisher_role": "संस्थापक और प्रकाशक",
    "publisher_bio": "",
    "contact_phone": "",
    "address": "",               # city, state (and full postal address if you have an office)
    "posts_per_page": 20,
    "author": {
        "name": "ताज़ा ट्रेंड डेस्क",
        "about": "हमारी टीम Google Trends और भरोसेमंद न्यूज़ सोर्स से रिसर्च करके रोज़ ट्रेंडिंग विषयों पर आसान हिंदी में लेख तैयार करती है।",
    },
    "categories": {
        "news": "ताज़ा खबर", "sports": "खेल", "entertainment": "मनोरंजन", "tech": "टेक्नोलॉजी",
        "business": "बिज़नेस", "education": "शिक्षा और नौकरी", "lifestyle": "लाइफस्टाइल", "world": "दुनिया",
    },

    # --- Ads & search
    "adsense_client": "",
    "adsense_slots": {"in_article_top": "", "in_article_middle": "", "in_article_bottom": ""},
    "custom_ads": {"head": "", "body_end": "", "in_article_top": "", "in_article_middle": "",
                   "in_article_bottom": "", "sidebar": "", "list_top": ""},
    "ads_txt_extra": "",
    "adsterra_api_key": "",
    "social": {},
    "social_profiles": [],      # https links of the site's own Instagram/YouTube/Facebook/X pages (shown to Google as sameAs)
    "ga_id": "",
    "google_site_verification": "",
    "bing_site_verification": "",
    "indexnow_key": "",
}

INT_FIELDS = {"posts_per_run": (1, 10), "interval_minutes": (10, 1440), "max_posts_per_day": (1, 200),
              "active_from": (0, 23), "active_to": (1, 24), "min_words": (300, 3000), "images_per_post": (0, 4),
              "skip_topic_if_covered_within_days": (1, 30), "posts_per_page": (5, 50)}


OLD_LLM_ORDERS = {"xai,gemini,groq,openrouter,anthropic,custom", "gemini,groq,openrouter,anthropic,custom",
                  "gemini,groq,openrouter,anthropic", ""}


def load(store) -> dict:
    s = dict(DEFAULTS)
    s.update(store.get("settings", {}) or {})
    if os.getenv("SITE_URL") and not s.get("site_url"):
        s["site_url"] = os.environ["SITE_URL"]
    s["site_url"] = (s.get("site_url") or "").rstrip("/")
    # old saved AI order (Grok/Gemini first) -> free Groq first, paid last
    if (s.get("llm_order") or "").replace(" ", "") in OLD_LLM_ORDERS:
        s["llm_order"] = DEFAULTS["llm_order"]
    s["custom_ads"] = {**DEFAULTS["custom_ads"], **(s.get("custom_ads") or {})}
    # Byline follows the site name unless a custom author name was saved
    author = dict(DEFAULTS["author"], **(s.get("author") or {}))
    if author.get("name") == DEFAULTS["author"]["name"] and s.get("site_name") != DEFAULTS["site_name"]:
        author["name"] = f"{s['site_name']} डेस्क"
    s["author"] = author
    if not s.get("_m_no_hinglish") and "hinglish" in (s.get("languages") or []):
        s["languages"] = [x for x in s["languages"] if x != "hinglish"] or ["en", "hi"]
        try:
            cur = store.get("settings", {}) or {}
            cur.update(languages=s["languages"], _m_no_hinglish=True)
            store.put("settings", cur)
        except Exception:
            pass
    if s.get("contact_email") == "your-email@example.com":
        s["contact_email"] = ""
    return s


def update(store, changes: dict, internal: bool = False) -> dict:
    cur = store.get("settings", {}) or {}
    for k, v in changes.items():
        if k not in DEFAULTS:
            continue
        if k == "languages":
            v = [x for x in (v if isinstance(v, list) else str(v).split(",")) if x in ("en", "hi", "hinglish")] or ["hi"]
            cur[k] = v
            continue
        if k == "adsterra_api_key" and isinstance(v, str) and v.strip().startswith("••••"):
            continue  # masked value sent back by the dashboard = keep the saved key
        if k == "social":
            from .social import merge
            cur["social"] = merge(cur.get("social"), v, internal=internal)
            continue
        if k in INT_FIELDS:
            lo, hi = INT_FIELDS[k]
            v = max(lo, min(hi, int(v)))
        elif isinstance(DEFAULTS[k], bool):
            v = bool(v)
        elif isinstance(DEFAULTS[k], list):
            if isinstance(v, str):
                sep = "\n" if k == "topic_queue" else ","
                v = [x.strip() for x in v.replace("\n" if sep == "," else "\r", sep).split(sep) if x.strip()]
        elif isinstance(DEFAULTS[k], dict):
            if not isinstance(v, dict):
                continue
            v = {kk: str(vv) for kk, vv in v.items() if kk in DEFAULTS[k]}
        elif k == "ads_txt_extra":
            v = str(v).strip()
        elif isinstance(v, str):
            v = v.strip()
            if k in ("google_site_verification", "bing_site_verification") and "content=" in v:
                # user pasted the whole <meta ... content="CODE"> tag — keep only the code
                import re as _re
                m = _re.search(r'content\s*=\s*["\']([^"\']+)', v)
                v = m.group(1).strip() if m else v
            if k == "adsense_client" and v:
                import re as _re
                m = _re.search(r"(?:ca-)?pub-\d{10,20}", v)
                v = ("ca-" + m.group(0).replace("ca-", "")) if m else v
        cur[k] = v
    store.put("settings", cur)
    return load(store)

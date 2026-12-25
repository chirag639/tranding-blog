"""One-time clean-up of posts published before the photo / topic checks existed.

* photos showing a foreign place the story never mentions (Swedish parliament on a BJP story) are removed —
  the post then uses its own title card
* posts built on a vague one-word or date trend that mixed in foreign coverage ("District" + Louisiana runoff,
  "13 December" horoscope round-ups) are hidden (not deleted — the dashboard can show them again)
"""
import re

from . import geo, research
from .common import log

AUDIT_KEY = "quality_audit_v1"


def _story_text(p):
    return " ".join([p.get("topic", ""), p.get("title", ""), p.get("description", ""), p.get("body", "")[:6000]])


def wrong_photo(img, story):
    meta = " ".join(str(img.get(k) or "") for k in ("id", "title", "page", "alt", "credit_url"))
    return bool(geo.foreign_places(meta) - geo.foreign_places(story))


def junk_reason(p):
    topic = p.get("topic") or ""
    if not topic:
        return None
    if research.DATE_TOPIC.search(topic):
        return "तारीख़/राशिफल वाला आम टॉपिक"
    if research.is_generic(topic):
        story = _story_text(p)
        if geo.foreign_places(story) and geo.mentions_india(story):
            return "आम शब्द वाला टॉपिक, भारत और विदेश की अलग खबरें मिली हुई"
    return None


def audit(store):
    try:
        if store.get(AUDIT_KEY):
            return
        fixed_photos, hidden = 0, []
        for p in list(store.posts()):
            changed = False
            story = _story_text(p)
            imgs = p.get("images") or []
            keep = [i for i in imgs if not wrong_photo(i, story)]
            if len(keep) != len(imgs):
                fixed_photos += len(imgs) - len(keep)
                p["images"] = keep
                changed = True
            why = junk_reason(p)
            if why and not p.get("hidden"):
                p["hidden"], p["hidden_reason"] = True, why
                hidden.append(p["slug"])
                changed = True
            if changed:
                store.save_post(p)
        # hide the other language versions of a hidden story too
        groups = {p.get("group") for p in store.posts() if p["slug"] in hidden and p.get("group")}
        for p in list(store.posts()):
            if p.get("group") in groups and not p.get("hidden"):
                p["hidden"], p["hidden_reason"] = True, "इसी खबर का दूसरी भाषा वाला वर्ज़न"
                hidden.append(p["slug"])
                store.save_post(p)
        store.put(AUDIT_KEY, {"photos_removed": fixed_photos, "hidden": hidden})
        log(f"🧹 क्वालिटी ऑडिट: {fixed_photos} गलत फ़ोटो हटाईं, {len(hidden)} कमज़ोर पोस्ट छुपाईं {hidden[:8]}")
    except Exception as e:
        log(f"quality audit failed: {e}")


# ---- one-time clean-up after the SEO audit of 25 Dec 2026
CLEANUP_KEY = "seo_cleanup_2026_12_25"
MAX_PER_DAY = 8
WRONG_PHOTOS = {   # slug -> part of the file name of a photo that shows something else
    "ongc-assam-tripura-oil-gas-discovery-hindi": "deepwater_horizon",
    "delhi-fog-2026-flight-cancellations-hindi": "amritsar_airport",
    "gavaskar-dictator-remarks-hindi": "graeme_smith",
}
BLANK_NUMBER = re.compile(r"[-\u2010-\u2015]\s?\?(?=\s|\*|$)", re.M)
UNSOURCED_TABLE = re.compile(r"^###[ \t]*विकास चरण.*?(?=^#{2,3}[ \t])", re.M | re.S)


def _clean_post(p):
    """Fix one old post in place. Returns what changed."""
    from .engine import GAMBLING
    did = []
    body = BLANK_NUMBER.sub("", p.get("body", ""))
    if p["slug"] == "ongc-assam-tripura-oil-gas-discovery-hindi":
        body = UNSOURCED_TABLE.sub("", body)
    if body != p.get("body", ""):
        p["body"] = body
        did.append("text")
    bad = WRONG_PHOTOS.get(p["slug"])
    if bad:
        imgs = p.get("images") or []
        keep = [i for i in imgs if bad not in " ".join(str(v) for v in i.values()).lower().replace(" ", "_")]
        if len(keep) != len(imgs):
            p["images"] = keep
            did.append("photo")
    if not p.get("hidden") and GAMBLING.search(f"{p.get('topic', '')} {p.get('title', '')}"):
        p["hidden"], p["hidden_reason"] = True, "सट्टा/बेटिंग से जुड़ा लेख (AdSense-safe नहीं)"
        did.append("hidden")
    return did


def cleanup_dec25(store):
    try:
        if store.get(CLEANUP_KEY):
            return
        done = {}
        for p in list(store.posts()):
            did = _clean_post(p)
            if did:
                store.save_post(p)
                done[p["slug"]] = did
        cfg = store.get("settings", {}) or {}
        old = cfg.get("max_posts_per_day", 24)
        if old > MAX_PER_DAY:      # can be raised again from the dashboard; this runs only once
            cfg["max_posts_per_day"] = MAX_PER_DAY
            store.put("settings", cfg)
        store.put(CLEANUP_KEY, {"posts": done, "old_max_posts_per_day": old})
        log(f"🧹 SEO सफ़ाई: {len(done)} पुराने लेख ठीक किए, रोज़ की लिमिट {old} → {min(old, MAX_PER_DAY)}")
    except Exception as e:
        log(f"seo cleanup failed: {e}")

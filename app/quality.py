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


# ---- second step (25 Dec 2026): 5 good posts a day, and a photo on recent posts that have none
UPGRADE_KEY = "quality_upgrade_2026_12_25"
TEXT_FIXES = {   # India won the 1985 World Championship of Cricket; the World Cup was 1983
    "gavaskar-dictator-remarks-hindi": [
        ("1985 के विश्व कप जीतने वाली टीम", "1985 की वर्ल्ड चैंपियनशिप ऑफ क्रिकेट जीतने वाली टीम"),
        ("1985 में भारत को विश्व कप जीताने", "1985 में भारत को वर्ल्ड चैंपियनशिप ऑफ क्रिकेट जिताने"),
        ("1985 के विश्व कप टीम", "1985 की वर्ल्ड चैंपियनशिप ऑफ क्रिकेट टीम"),
        ("Gambrih", "Gambhir"), ("Gambri\u200bh", "Gambhir")],
}


def upgrade_dec25(store):
    try:
        if store.get(UPGRADE_KEY):
            return
        cfg = store.get("settings", {}) or {}
        cfg.update(max_posts_per_day=5, posts_per_run=1, min_words=400, images_per_post=max(2, int(cfg.get("images_per_post", 3))))
        if cfg.get("active_from", 0) == 0 and cfg.get("active_to", 24) == 24:
            cfg.update(active_from=6, active_to=22)      # publish while readers are awake
        store.put("settings", cfg)
        store.put(UPGRADE_KEY, {"state": "started"})     # a restart must not repeat the settings change
        for slug, pairs in TEXT_FIXES.items():
            p = store.post(slug)
            if p:
                for k in ("body", "excerpt", "title", "description"):
                    for old, new in pairs:
                        p[k] = (p.get(k) or "").replace(old, new)
                store.save_post(p)
        log("⚙️ रोज़ की लिमिट 5, लेख 400+ शब्द, समय सुबह 6 से रात 10")
    except Exception as e:
        log(f"quality upgrade failed: {e}")


REPHOTO_KEY = "rephoto_2026_12_25"
REPHOTO_POSTS = 40


def rephoto_dec25(store):
    """Go through the newest posts once: the photo editor keeps, replaces or adds photos. Resumes after a restart."""
    from . import photos
    try:
        st = store.get(REPHOTO_KEY) or {"done": []}
        if st.get("finished"):
            return
        seen, groups, changed = set(st["done"]), {}, 0
        for p in store.public_posts()[:REPHOTO_POSTS]:
            if p["slug"] in seen:
                continue
            story = " ".join([p.get("title", ""), p.get("excerpt") or p.get("description", ""), p.get("topic", "")])
            try:
                if p.get("group") and p["group"] in groups:       # other language version: same photos
                    new = groups[p["group"]]
                else:
                    names = p.get("entities") or photos.story_names(story + " " + p.get("body", "")[:500])
                    bad = WRONG_PHOTOS.get(p["slug"], "\0")
                    old = [i for i in p.get("images") or [] if bad not in str(i).lower().replace(" ", "_") and i.get("title")]
                    used = {i["id"] for q in store.posts()[:300] if q["slug"] != p["slug"] for i in (q.get("images") or [])}
                    new = photos.find_images(p.get("image_queries") or [], 2, used, topic=p.get("topic"),
                                             lang=p.get("lang") or "hi", entities=names, category=p.get("category", "news"),
                                             context=story, extra=old)
                    new = [{k: v for k, v in i.items() if k != "meta"} for i in new]
                    groups[p.get("group")] = new
                cur = store.post(p["slug"])
                if cur and new:
                    cur["images"] = new
                    store.save_post(cur)
                    changed += 1
                st["done"].append(p["slug"])
                store.put(REPHOTO_KEY, st)
            except Exception as e:
                log(f"  फ़ोटो सुधार रुका ({p['slug']}): {str(e)[:100]}")
        st["finished"] = True
        store.put(REPHOTO_KEY, st)
        log(f"🖼️ {changed} लेखों की फ़ोटो जाँची/सुधारी")
    except Exception as e:
        log(f"rephoto failed: {e}")

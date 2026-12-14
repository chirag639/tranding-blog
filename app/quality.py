"""One-time clean-up of posts published before the photo / topic checks existed.

* photos showing a foreign place the story never mentions (Swedish parliament on a BJP story) are removed —
  the post then uses its own title card
* posts built on a vague one-word or date trend that mixed in foreign coverage ("District" + Louisiana runoff,
  "13 December" horoscope round-ups) are hidden (not deleted — the dashboard can show them again)
"""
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

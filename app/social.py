"""📣 Social sharer — posts every new blog to the channels you own (set up from the dashboard).

Channels: Telegram channel, Facebook Page, Bluesky, Pinterest board, Mastodon, Discord server.
Reddit / X are NOT automated: Reddit closed new API access and treats auto-posted links as spam;
X charges per post. The dashboard gives one-tap manual share links for those instead.
"""
import re
from datetime import datetime, timezone

import requests

from .common import log, now

UA = {"User-Agent": "TrendingBlogAgent/1.0"}
CHANNELS = {
    "telegram": {"name": "Telegram चैनल", "fields": ["bot_token", "chat_id"]},
    "facebook": {"name": "Facebook पेज", "fields": ["page_id", "page_token"]},
    "bluesky": {"name": "Bluesky", "fields": ["handle", "app_password"]},
    "pinterest": {"name": "Pinterest", "fields": ["access_token", "board_id"]},
    "mastodon": {"name": "Mastodon", "fields": ["instance", "access_token"]},
    "discord": {"name": "Discord", "fields": ["webhook_url"]},
}
SECRET_FIELDS = {"bot_token", "page_token", "app_password", "access_token", "webhook_url"}
MASK = "••••"


def hashtags(post, n=3):
    tags = []
    for t in (post.get("tags") or [])[:n]:
        t = re.sub(r"[\s\-.,:;!?'\"()|/#]+", "", t)
        if 2 < len(t) < 30:
            tags.append("#" + t)
    return " ".join(tags)


def message(post, url, limit=1000):
    head, tail = f"🔥 {post['title']}\n\n", f"\n\n👉 पूरी खबर पढ़ें: {url}\n\n{hashtags(post)}"
    body = post.get("excerpt") or post.get("description") or ""
    room = limit - len(head) - len(tail)
    if len(body) > room:
        body = body[:max(0, room - 1)].rsplit(" ", 1)[0] + "…"
    return (head + body + tail).strip()


def _img(post):
    imgs = post.get("images") or []
    return imgs[0]["url"] if imgs else None


def _ok(r):
    if r.status_code >= 300:
        raise RuntimeError(f"{r.status_code}: {r.text[:200]}")
    return r


# ---------------------------------------------------------------- channels
def telegram(cfg, post, url, card):
    base = f"https://api.telegram.org/bot{cfg['bot_token']}"
    photo = _img(post) or card
    if photo:
        r = requests.post(f"{base}/sendPhoto", timeout=30, data={
            "chat_id": cfg["chat_id"], "photo": photo, "caption": message(post, url, 1000)})
        if r.status_code < 300 and r.json().get("ok"):
            return r.json()["result"]["message_id"]
    r = _ok(requests.post(f"{base}/sendMessage", timeout=30, data={"chat_id": cfg["chat_id"], "text": message(post, url, 4000)}))
    if not r.json().get("ok"):
        raise RuntimeError(r.text[:200])
    return r.json()["result"]["message_id"]


def facebook(cfg, post, url, card):
    r = _ok(requests.post(f"https://graph.facebook.com/{cfg['page_id']}/feed", timeout=30, data={
        "message": message(post, url, 2000), "link": url, "access_token": cfg["page_token"]}))
    return r.json().get("id")


def bluesky(cfg, post, url, card):
    s = _ok(requests.post("https://bsky.social/xrpc/com.atproto.server.createSession", timeout=30,
                          json={"identifier": cfg["handle"].lstrip("@"), "password": cfg["app_password"]})).json()
    auth = {"Authorization": f"Bearer {s['accessJwt']}"}
    tags = hashtags(post, 2)
    text = f"{post['title']}\n\n{url}" + (f"\n{tags}" if tags else "")
    if len(text) > 290:
        text = f"{post['title'][:200]}…\n\n{url}"
    b = text.encode("utf-8")
    start = b.find(url.encode("utf-8"))
    record = {"$type": "app.bsky.feed.post", "text": text,
              "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
              "facets": [{"index": {"byteStart": start, "byteEnd": start + len(url.encode())},
                          "features": [{"$type": "app.bsky.richtext.facet#link", "uri": url}]}],
              "embed": {"$type": "app.bsky.embed.external",
                        "external": {"uri": url, "title": post["title"][:300], "description": (post.get("description") or "")[:300]}}}
    thumb_url = (post.get("images") or [{}])[0].get("thumb") or card
    try:
        img = requests.get(thumb_url, headers=UA, timeout=20)
        if img.ok and len(img.content) < 950_000:
            blob = _ok(requests.post("https://bsky.social/xrpc/com.atproto.repo.uploadBlob", timeout=30,
                                     headers={**auth, "Content-Type": img.headers.get("content-type", "image/jpeg")},
                                     data=img.content)).json()["blob"]
            record["embed"]["external"]["thumb"] = blob
    except Exception:
        pass
    r = _ok(requests.post("https://bsky.social/xrpc/com.atproto.repo.createRecord", timeout=30, headers=auth,
                          json={"repo": s["did"], "collection": "app.bsky.feed.post", "record": record}))
    return r.json().get("uri")


def pinterest(cfg, post, url, card):
    photo = _img(post) or card
    r = _ok(requests.post("https://api.pinterest.com/v5/pins", timeout=30,
                          headers={"Authorization": f"Bearer {cfg['access_token']}"}, json={
        "board_id": cfg["board_id"], "title": post["title"][:100], "link": url,
        "description": f"{post.get('description', '')} {hashtags(post)}"[:500], "alt_text": post["title"][:500],
        "media_source": {"source_type": "image_url", "url": photo}}))
    return r.json().get("id")


def mastodon(cfg, post, url, card):
    inst = cfg["instance"].rstrip("/")
    if not inst.startswith("http"):
        inst = "https://" + inst
    r = _ok(requests.post(f"{inst}/api/v1/statuses", timeout=30, headers={"Authorization": f"Bearer {cfg['access_token']}"},
                          data={"status": message(post, url, 480)}))
    return r.json().get("id")


def discord(cfg, post, url, card):
    _ok(requests.post(cfg["webhook_url"], timeout=30, json={"content": message(post, url, 1900)}))
    return "sent"


SENDERS = {"telegram": telegram, "facebook": facebook, "bluesky": bluesky, "pinterest": pinterest,
           "mastodon": mastodon, "discord": discord}


def ready(ch, cfg):
    return bool(cfg.get("enabled")) and all(cfg.get(f) for f in CHANNELS[ch]["fields"])


def share(post, base, social, only=None, shares_today=None):
    """Share one post to every enabled channel. Returns {channel: {ok, at, id|error}}."""
    url, card = f"{base}/{post['slug']}/", f"{base}/og/{post['slug']}.jpg"
    out = {}
    for ch, fn in SENDERS.items():
        cfg = (social or {}).get(ch) or {}
        if only and ch != only:
            continue
        if not only and not ready(ch, cfg):
            continue
        if not only and shares_today and shares_today.get(ch, 0) >= int(cfg.get("max_per_day") or 24):
            out[ch] = {"ok": False, "at": now().isoformat(), "error": "आज की लिमिट पूरी"}
            continue
        log(f"📣 {CHANNELS[ch]['name']} पर शेयर कर रहा है…")
        try:
            out[ch] = {"ok": True, "at": now().isoformat(), "id": str(fn(cfg, post, url, card))}
            log(f"  ✓ {CHANNELS[ch]['name']} पर पोस्ट हो गई")
        except Exception as e:
            out[ch] = {"ok": False, "at": now().isoformat(), "error": str(e)[:200]}
            log(f"  {CHANNELS[ch]['name']} failed: {str(e)[:160]}")
    return out


def masked(social):
    """Copy for the dashboard — secrets are never sent back to the browser."""
    out = {}
    for ch, cfg in (social or {}).items():
        out[ch] = {k: (MASK + str(v)[-4:] if k in SECRET_FIELDS and v else v) for k, v in cfg.items()}
    return out


def merge(old, new):
    """Merge dashboard changes; a masked secret means 'keep the saved one'."""
    res = {ch: dict(v) for ch, v in (old or {}).items()}
    for ch, cfg in (new or {}).items():
        if ch not in CHANNELS or not isinstance(cfg, dict):
            continue
        cur = res.setdefault(ch, {})
        for k, v in cfg.items():
            if k not in CHANNELS[ch]["fields"] + ["enabled", "max_per_day"]:
                continue
            if isinstance(v, str):
                v = v.strip()
                if v.startswith(MASK):
                    continue
            cur[k] = v
    return res

"""📣 Social sharer — posts every new blog to the channels you own (set up from the dashboard).

Channels: Telegram channel, Facebook Page, Bluesky, Pinterest board, Mastodon, Discord server,
Instagram (a 4:5 picture or a Reel made from the post) and YouTube Shorts (a short video made from the post).
Reddit / X are NOT automated: Reddit closed new API access and treats auto-posted links as spam;
X charges per post. The dashboard gives one-tap manual share links for those instead.
"""
import re
import time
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
    # Instagram: access_token from "Instagram API with Instagram login" (IGAA…) or a Facebook-login token + ig_user_id
    "instagram": {"name": "Instagram", "fields": ["access_token"], "optional": ["ig_user_id"],
                  "options": {"format": ["image", "reel"], "langs": ["hi"]}, "max_per_day": 10},
    # YouTube: Google OAuth client; refresh_token is filled by the "YouTube से जोड़ो" button
    "youtube": {"name": "YouTube Shorts", "fields": ["client_id", "client_secret", "refresh_token"],
                "options": {"privacy": ["public", "unlisted", "private"], "langs": ["hi"]}, "max_per_day": 5},
}
SECRET_FIELDS = {"bot_token", "page_token", "app_password", "access_token", "webhook_url", "client_secret", "refresh_token"}
INTERNAL = {"token_refreshed_at", "connected_as"}   # written by the app itself, never by the dashboard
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


# ---------------------------------------------------------------- Instagram / YouTube (media made from the post)
def _ctx_site(ctx):
    site = (ctx or {}).get("site") or {}
    return site.get("site_name") or "Today News 24", site.get("categories") or {}


def social_caption(post, url, limit=2100, link_note=""):
    credits = []
    for im in (post.get("images") or [])[:3]:
        who = (im.get("credit") or "").strip()
        if who and who not in credits:
            credits.append(f"{who}" + (f" ({im['license']})" if im.get("license") else ""))
    read = {"en": "Read the full story", "hinglish": "Poori khabar padhein"}.get(post.get("lang"), "पूरी खबर पढ़ें")
    photo = "Photo" if post.get("lang") in ("en", "hinglish") else "फोटो"
    tail = f"\n\n👉 {read}: {url}" + (f"\n{link_note}" if link_note else "")
    if credits:
        tail += f"\n\n📷 {photo}: " + "; ".join(credits)
    tags = hashtags(post, 5)
    if tags:
        tail += "\n\n" + tags
    head = f"{post['title']}\n\n"
    body = post.get("excerpt") or post.get("description") or ""
    room = limit - len(head) - len(tail)
    if len(body) > room:
        body = body[:max(0, room - 1)].rsplit(" ", 1)[0] + "…"
    return (head + body + tail).strip()


def _ig_api(cfg):
    tok = cfg["access_token"]
    return ("https://graph.instagram.com/v21.0" if tok.startswith("IG") else "https://graph.facebook.com/v21.0"), tok


def _ig_refresh(cfg, ctx):
    """Instagram-login tokens last 60 days; renew them every ~20 days so posting never silently stops."""
    if not cfg["access_token"].startswith("IG"):
        return
    last = cfg.get("token_refreshed_at") or ""
    if last and (now() - datetime.fromisoformat(last)).days < 20:
        return
    try:
        r = requests.get("https://graph.instagram.com/refresh_access_token", timeout=30,
                         params={"grant_type": "ig_refresh_token", "access_token": cfg["access_token"]})
        if r.ok and r.json().get("access_token"):
            cfg["access_token"] = r.json()["access_token"]
            cfg["token_refreshed_at"] = now().isoformat()
            if (ctx or {}).get("save"):
                ctx["save"]("instagram", {"access_token": cfg["access_token"], "token_refreshed_at": cfg["token_refreshed_at"]})
            log("  Instagram टोकन नया कर दिया (60 दिन और चलेगा)")
    except Exception as e:
        log(f"  Instagram टोकन नया नहीं हुआ: {str(e)[:120]}")


def instagram(cfg, post, url, card, ctx=None):
    from . import media
    _ig_refresh(cfg, ctx)
    api, tok = _ig_api(cfg)
    uid = cfg.get("ig_user_id")
    if not uid:
        if not tok.startswith("IG"):
            raise RuntimeError("Facebook वाले टोकन के साथ Instagram user id भी डालें")
        me = _ok(requests.get(f"{api}/me", timeout=30, params={"fields": "user_id,username", "access_token": tok})).json()
        uid = str(me.get("user_id") or me["id"])
        if (ctx or {}).get("save"):
            ctx["save"]("instagram", {"ig_user_id": uid, "connected_as": me.get("username", "")[:80]})
    base = card.rsplit("/og/", 1)[0]
    site_name, cats = _ctx_site(ctx)
    cat = cats.get(post.get("category"), post.get("category") or "")
    caption = social_caption(post, url, 2100, "🔗 लिंक प्रोफ़ाइल (बायो) में भी है" if post.get("lang") == "hi" else "🔗 Link in bio")
    if cfg.get("format") == "reel":
        media.make_short(post, cat, site_name, base, media.video_path(post["slug"]))
        data = {"media_type": "REELS", "video_url": f"{base}/media/{post['slug']}.mp4", "share_to_feed": "true"}
    else:
        media.make_ig(post, cat, site_name, base, media.ig_path(post["slug"]))
        data = {"image_url": f"{base}/ig/{post['slug']}.jpg"}
    c = _ok(requests.post(f"{api}/{uid}/media", timeout=60, data=dict(data, caption=caption, access_token=tok))).json()["id"]
    for _ in range(36):   # Instagram downloads and checks the file first (a Reel can take a minute or two)
        st = requests.get(f"{api}/{c}", timeout=30, params={"fields": "status_code,status", "access_token": tok}).json()
        code = st.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram ने फ़ाइल नहीं ली: {st.get('status', code)}"[:200])
        time.sleep(5)
    r = _ok(requests.post(f"{api}/{uid}/media_publish", timeout=60, data={"creation_id": c, "access_token": tok}))
    return r.json().get("id")


def yt_access_token(cfg):
    r = requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
        "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
        "refresh_token": cfg["refresh_token"], "grant_type": "refresh_token"})
    if not r.ok:
        raise RuntimeError(f"YouTube लॉगिन टूट गया, डैशबोर्ड में 'YouTube से जोड़ो' फिर दबाएँ ({r.status_code}: {r.text[:120]})")
    return r.json()["access_token"]


def youtube(cfg, post, url, card, ctx=None):
    from . import media
    base = card.rsplit("/og/", 1)[0]
    site_name, cats = _ctx_site(ctx)
    path = media.make_short(post, cats.get(post.get("category"), post.get("category") or ""), site_name, base,
                            media.video_path(post["slug"]))
    title = post["title"]
    if len(title) > 90:
        title = title[:89].rsplit(" ", 1)[0] + "…"
    title = re.sub(r"[<>]", "", title) + " #Shorts"
    lang = post.get("lang") if post.get("lang") in ("hi", "en") else "hi"
    meta = {"snippet": {"title": title[:100], "description": re.sub(r"[<>]", "", social_caption(post, url, 4800)),
                        "tags": [t for t in (post.get("tags") or [])[:10] if len(t) < 30] + ["Shorts", "news"],
                        "categoryId": "25", "defaultLanguage": lang, "defaultAudioLanguage": lang},
            "status": {"privacyStatus": cfg.get("privacy") or "public", "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": False}}
    tok = yt_access_token(cfg)
    size = path.stat().st_size
    init = _ok(requests.post("https://www.googleapis.com/upload/youtube/v3/videos", timeout=60,
                             params={"uploadType": "resumable", "part": "snippet,status"},
                             headers={"Authorization": f"Bearer {tok}", "X-Upload-Content-Type": "video/mp4",
                                      "X-Upload-Content-Length": str(size)}, json=meta))
    with open(path, "rb") as fh:
        r = _ok(requests.put(init.headers["Location"], data=fh, timeout=600,
                             headers={"Authorization": f"Bearer {tok}", "Content-Type": "video/mp4"}))
    return r.json().get("id")


SENDERS = {"telegram": telegram, "facebook": facebook, "bluesky": bluesky, "pinterest": pinterest,
           "mastodon": mastodon, "discord": discord, "instagram": instagram, "youtube": youtube}
WITH_CTX = {"instagram", "youtube"}


def ready(ch, cfg):
    return bool(cfg.get("enabled")) and all(cfg.get(f) for f in CHANNELS[ch]["fields"])


def lang_ok(ch, cfg, post, primary=True):
    """Channels with a language choice (Instagram/YouTube) take every post in those languages;
    the others take only the one 'primary' version of a topic, so followers don't see it 3×."""
    langs = cfg.get("langs")
    if langs is None:
        langs = (CHANNELS[ch].get("options") or {}).get("langs")
    if langs is not None:
        return post.get("lang", "hi") in langs
    return primary


def share(post, base, social, only=None, shares_today=None, primary=True, ctx=None):
    """Share one post to every enabled channel. Returns {channel: {ok, at, id|error}}."""
    url, card = f"{base}/{post['slug']}/", f"{base}/og/{post['slug']}.jpg"
    out = {}
    for ch, fn in SENDERS.items():
        cfg = dict((social or {}).get(ch) or {})
        if only and ch != only:
            continue
        if not only and (not ready(ch, cfg) or not lang_ok(ch, cfg, post, primary)):
            continue
        limit = int(cfg.get("max_per_day") or CHANNELS[ch].get("max_per_day") or 24)
        if not only and shares_today and shares_today.get(ch, 0) >= limit:
            out[ch] = {"ok": False, "at": now().isoformat(), "error": "आज की लिमिट पूरी"}
            continue
        log(f"📣 {CHANNELS[ch]['name']} पर शेयर कर रहा है…")
        try:
            res = fn(cfg, post, url, card, ctx=ctx) if ch in WITH_CTX else fn(cfg, post, url, card)
            out[ch] = {"ok": True, "at": now().isoformat(), "id": str(res)}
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
        if ch == "youtube":   # the browser only needs to know it is connected, never the token
            out[ch]["refresh_token"] = "जुड़ा हुआ ✓" if cfg.get("refresh_token") else ""
    return out


def merge(old, new, internal=False):
    """Merge dashboard changes; a masked secret means 'keep the saved one'.
    internal=True is for the app's own writes (OAuth result, renewed token)."""
    res = {ch: dict(v) for ch, v in (old or {}).items()}
    for ch, cfg in (new or {}).items():
        if ch not in CHANNELS or not isinstance(cfg, dict):
            continue
        cur = res.setdefault(ch, {})
        for k, v in cfg.items():
            spec = CHANNELS[ch]
            allowed = spec["fields"] + spec.get("optional", []) + list(spec.get("options", {})) + ["enabled", "max_per_day"]
            if k in INTERNAL or (ch == "youtube" and k == "refresh_token"):
                if not internal:
                    continue
            elif k not in allowed:
                continue
            if k == "langs":
                v = [x for x in (v if isinstance(v, list) else []) if x in ("hi", "en", "hinglish")]
            elif k in spec.get("options", {}) and k != "langs" and v not in spec["options"][k]:
                continue
            if isinstance(v, str):
                v = v.strip()
                if v.startswith(MASK):
                    continue
            cur[k] = v
    return res

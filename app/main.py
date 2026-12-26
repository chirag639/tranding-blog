"""Web app: public blog + admin dashboard + 24x7 agent scheduler. Start: uvicorn app.main:app"""
import hmac
import os
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, Form, HTTPException, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse,
                               Response)
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import adsterra, blog, llm, settings as settings_mod, social
from .common import STATIC_DIR, log
from .engine import AGENTS, Engine
from .images import make_og
from .store import Store
from .views import Views

ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
def _stable_secret():
    """Login cookie key. Without SECRET_KEY it is derived from the admin password + DB address, so a restart
    (Render free plan sleeps a lot) does not log the owner out. Changing the password still logs everyone out."""
    import hashlib
    base = (os.getenv("ADMIN_PASSWORD") or "") + "|" + (os.getenv("MONGODB_URI") or "")
    return hashlib.sha256(("tranding-blog-session|" + base).encode()).hexdigest() if base.strip("|") else secrets.token_hex(32)


SECRET_KEY = os.getenv("SECRET_KEY") or _stable_secret()
CRON_KEY = os.getenv("CRON_KEY", "")
OG_DIR = Path(os.getenv("OG_CACHE", "/tmp/og-cache"))

store = Store()
engine = Engine(store)
views = Views(store)


@asynccontextmanager
async def lifespan(_app):
    if os.getenv("DISABLE_SCHEDULER") != "1":
        threading.Thread(target=engine.scheduler_loop, daemon=True).start()
    threading.Thread(target=views.loop, daemon=True).start()
    threading.Thread(target=popular_loop, daemon=True).start()
    from . import quality
    threading.Thread(target=lambda: (quality.audit(store), quality.cleanup_dec25(store), quality.upgrade_dec25(store), quality.rephoto_dec25(store)), daemon=True).start()
    log(f"App ready — storage: {store.kind}")
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, max_age=60 * 60 * 24 * 30, https_only=False)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def S():
    return settings_mod.load(store)


NO_REDIRECT = ("/cron", "/health", "/api/", "/admin", "/hit", "/static/")


@app.middleware("http")
async def to_main_domain(request: Request, call_next):
    """Once a site URL is set (dashboard -> साइट URL), send visitors on any other host
    (e.g. the old *.onrender.com address) to the main domain with a 301, so Google sees one site."""
    if request.method in ("GET", "HEAD") and not request.url.path.startswith(NO_REDIRECT):
        try:
            site = (S().get("site_url") or "").rstrip("/")
        except Exception:
            site = ""
        if site:
            from urllib.parse import urlparse
            want = (urlparse(site).hostname or "").lower()
            host = (request.url.hostname or "").lower()
            if want and host and host != want:
                target = site + request.url.path + (("?" + request.url.query) if request.url.query else "")
                return RedirectResponse(target, 301)
    return await call_next(request)


def base_url(request: Request, s):
    return s["site_url"] or str(request.base_url).rstrip("/")


def authed(request: Request):
    if not request.session.get("admin"):
        raise HTTPException(401, "login required")


# ============================================================== admin
@app.get("/admin", response_class=HTMLResponse)
@app.get("/admin/", response_class=HTMLResponse)
def admin_page(request: Request):
    if not request.session.get("admin"):
        return RedirectResponse("/admin/login", 303)
    return HTMLResponse((Path(__file__).parent.parent / "templates" / "admin" / "dashboard.html").read_text(encoding="utf-8"))


@app.get("/admin/login", response_class=HTMLResponse)
def login_page(error: str = ""):
    html = (Path(__file__).parent.parent / "templates" / "admin" / "login.html").read_text(encoding="utf-8")
    note = "" if ADMIN_PASSWORD else "⚠️ ADMIN_PASSWORD सेट नहीं है — अभी पासवर्ड: admin123 (Render में बदलें)"
    return HTMLResponse(html.replace("{{error}}", "गलत पासवर्ड" if error else "").replace("{{note}}", note))


@app.post("/admin/login")
def login(request: Request, password: str = Form(...)):
    if hmac.compare_digest(password, ADMIN_PASSWORD or "admin123"):
        request.session["admin"] = True
        return RedirectResponse("/admin", 303)
    return RedirectResponse("/admin/login?error=1", 303)


@app.get("/admin/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/admin/login", 303)


@app.get("/api/live")
def api_live(request: Request, after: int = 0):
    authed(request)
    return {"state": engine.state, "events": engine.events_after(after)[-150:], "stats": engine.stats()}


@app.get("/api/overview")
def api_overview(request: Request):
    authed(request)
    s = S()
    posts = [{k: p.get(k) for k in ("slug", "title", "date", "word_count", "provider", "category", "traffic", "topic", "shares", "lang")}
             for p in store.posts()[:300]]
    keys = {name: bool(os.getenv(env)) for name, (env, _) in llm.PROVIDERS.items()}
    keys["pexels"] = bool(os.getenv("PEXELS_API_KEY"))
    keys["youtube"] = bool(os.getenv("YOUTUBE_API_KEY"))
    s = _public_settings(s)
    return {"settings": s, "agents": AGENTS, "channels": social.CHANNELS, "posts": posts, "topics": store.recent("topics", 120),
            "runs": store.recent("runs", 60), "keys": keys, "storage": store.kind,
            "base": base_url(request, s), "cron_url": f"{base_url(request, s)}/cron?key={CRON_KEY}" if CRON_KEY else "",
            "password_default": not ADMIN_PASSWORD}


@app.get("/api/views")
def api_views(request: Request):
    authed(request)
    return views.report(store.posts())


@app.post("/hit")
async def hit(request: Request):
    """Called by a tiny script on every blog page (bots don't run it). The admin's own visits are skipped."""
    if request.session.get("admin"):
        return Response(status_code=204)
    try:
        data = await request.json()
    except Exception:
        return Response(status_code=204)
    path = str(data.get("p") or "/")[:200]
    slug = path.strip("/")
    is_post = bool(slug) and "/" not in slug and store.post(slug) is not None
    if is_post or path == "/" or path.startswith(("/category/", "/page/")):
        views.hit(path, str(data.get("r") or "")[:300], request.headers.get("user-agent", ""),
                  request.client.host if request.client else "", request.url.hostname, is_post)
    return Response(status_code=204)


@app.post("/api/settings")
def api_settings(request: Request, data: dict = Body(...)):
    authed(request)
    s = settings_mod.update(store, data)
    engine.emit("scout", "⚙️ सेटिंग्स अपडेट हुईं", "info")
    return {"ok": True, "settings": _public_settings(s)}


def _public_settings(s):
    """Settings for the browser — secrets masked."""
    k = s.get("adsterra_api_key") or ""
    return dict(s, social=social.masked(s.get("social")), adsterra_api_key=("••••" + k[-4:]) if k else "")


@app.get("/api/earnings")
def api_earnings(request: Request):
    authed(request)
    try:
        return adsterra.report(S())
    except Exception as e:
        return {"connected": True, "error": str(e)[:300]}


@app.post("/api/llm/check")
def api_llm_check(request: Request):
    """Test every configured AI key right now and report which one works."""
    authed(request)
    os.environ["LLM_ORDER"] = S()["llm_order"]
    res = llm.check_all()
    if not res:
        return {"ok": False, "error": "कोई AI key नहीं मिली — Render → Environment में GROQ_API_KEY (फ्री) डालें; और भी फ्री: GEMINI_API_KEY, MISTRAL_API_KEY, OPENROUTER_API_KEY"}
    for name, r in res.items():
        engine.emit("writer", f"🧪 AI चेक {name}: " + (f"✅ चल रहा है ({r.get('model')})" if r["ok"] else f"❌ {r['error'][:160]}"),
                    "ok" if r["ok"] else "warn")
    return {"ok": True, "results": res}


@app.post("/api/social/test")
def api_social_test(request: Request, data: dict = Body(...)):
    """Share the newest post to one channel right now (to check the keys work)."""
    authed(request)
    ch = data.get("channel")
    s = S()
    if ch not in social.CHANNELS:
        raise HTTPException(400, "unknown channel")
    cfg = (s.get("social") or {}).get(ch) or {}
    posts = [p for p in store.public_posts() if social.lang_ok(ch, cfg, p, True)] or store.public_posts()
    if not posts:
        return {"ok": False, "error": "अभी कोई पोस्ट नहीं है — पहले एक ब्लॉग बनवाएँ"}
    missing = [f for f in social.CHANNELS[ch]["fields"] if not cfg.get(f)]
    if missing:
        if ch == "youtube" and missing == ["refresh_token"]:
            return {"ok": False, "error": "पहले 'YouTube से जोड़ो' बटन दबाकर अपना चैनल जोड़ें"}
        return {"ok": False, "error": "ये खाने भरकर सेव करें: " + ", ".join(missing)}
    soc = dict(s.get("social") or {})
    if ch == "youtube":   # a test upload stays private, so nothing reaches subscribers by accident
        soc["youtube"] = dict(cfg, privacy="private")
    res = social.share(posts[0], engine.base_url(s) or base_url(request, s), soc, only=ch,
                       ctx={"site": s, "save": engine._save_social})[ch]
    p = dict(posts[0]); p.setdefault("shares", {})[ch] = res
    store.save_post(p)
    engine.emit("social", f"🧪 टेस्ट शेयर {social.CHANNELS[ch]['name']}: {'✅ हो गया' if res['ok'] else '❌ ' + res['error'][:120]}",
                "ok" if res["ok"] else "warn")
    return res


@app.post("/api/toggle")
def api_toggle(request: Request, data: dict = Body(...)):
    authed(request)
    on = bool(data.get("enabled"))
    settings_mod.update(store, {"enabled": on})
    if not on:
        engine.stop()
    engine.emit("scout", "🟢 एजेंट चालू (ON)" if on else "🔴 एजेंट बंद (OFF)", "ok" if on else "warn")
    return {"ok": True, "enabled": on}


@app.post("/api/run")
def api_run(request: Request, data: dict = Body(default={})):
    authed(request)
    started = engine.start(manual=True, posts=max(1, min(10, int(data.get("posts") or S()["posts_per_run"]))))
    return {"ok": started, "msg": "शुरू हो गया" if started else "पहले से काम चल रहा है"}


@app.post("/api/stop")
def api_stop(request: Request):
    authed(request)
    engine.stop()
    engine.emit("scout", "⏹️ रोकने का आदेश मिला — मौजूदा टॉपिक के बाद रुकेगा", "warn")
    return {"ok": True}


@app.get("/api/posts/{slug}")
def api_post_get(request: Request, slug: str):
    authed(request)
    p = store.post(slug)
    if not p:
        raise HTTPException(404)
    return {k: p.get(k) for k in ("slug", "title", "description", "excerpt", "body", "hidden", "lang")}


@app.put("/api/posts/{slug}")
def api_post_edit(request: Request, slug: str, data: dict = Body(...)):
    """Fix a post by hand (wrong facts, bad title) or hide it from the website without deleting it."""
    authed(request)
    p = store.post(slug)
    if not p:
        raise HTTPException(404)
    p = dict(p)
    changed = []
    for k, n in (("title", 110), ("description", 170), ("excerpt", 600)):
        if isinstance(data.get(k), str) and data[k].strip() and data[k].strip() != p.get(k):
            p[k] = data[k].strip()[:n]
            changed.append(k)
    if isinstance(data.get("body"), str) and data["body"].strip() and data["body"] != p.get("body"):
        from .common import word_count
        p["body"] = data["body"].replace("\r\n", "\n").strip()
        p["word_count"] = word_count(p["body"])
        changed.append("body")
    if "hidden" in data and bool(data["hidden"]) != bool(p.get("hidden")):
        p["hidden"] = bool(data["hidden"])
        changed.append("hidden")
    if not changed:
        return {"ok": True, "changed": []}
    from datetime import datetime, timezone
    p["edited_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    store.save_post(p)
    if "title" in changed:
        try:
            (OG_DIR / f"{slug}.jpg").unlink(missing_ok=True)   # share card shows the title, so remake it
        except OSError:
            pass
    what = "छुपाई गई" if p.get("hidden") and "hidden" in changed else "फिर से दिखने लगी" if "hidden" in changed else "बदली गई"
    engine.emit("publisher", f"✏️ पोस्ट {what}: {p['title'][:70]}", "info")
    return {"ok": True, "changed": changed}


@app.delete("/api/posts/{slug}")
def api_delete(request: Request, slug: str):
    authed(request)
    store.delete_post(slug)
    engine.emit("publisher", f"🗑️ पोस्ट हटाई: {slug}", "warn")
    return {"ok": True}


# ============================================================== keep-alive / cron
@app.get("/health")
def health():
    return {"ok": True, "running": engine.state["running"]}


@app.get("/cron")
def cron(key: str = ""):
    if not CRON_KEY or not hmac.compare_digest(key, CRON_KEY):
        raise HTTPException(403)
    engine.tick()
    return {"ok": True, "running": engine.state["running"], "next_run_at": engine.next_run_at().isoformat()}


# ============================================================== public blog
@app.get("/style.css")
def css(request: Request):
    return FileResponse(STATIC_DIR / "style.css", media_type="text/css", headers={"Cache-Control": "public, max-age=86400" if request.query_params.get("v") else "public, max-age=600"})


def _img(path: Path, maker):
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        maker(path)
    return FileResponse(path, headers={"Cache-Control": "public, max-age=604800"})


@app.get("/og/{slug}.jpg")
def og(slug: str):
    size = ""
    if slug.endswith(("-1x1", "-4x3", "-16x9")) and not store.post(slug):
        slug, size = slug.rsplit("-", 1)     # square / 4:3 / 16:9 versions for Google (Top stories, Discover)
    p = store.post(slug)
    if not p:
        raise HTTPException(404)
    s = S()
    name = f"{slug}-{size}.jpg" if size else f"{slug}.jpg"
    return _img(OG_DIR / name,
                lambda f: make_og(p["title"], s["categories"].get(p["category"], p["category"]), s["site_name"], f, size))


def _media_post(slug):
    p = store.public_post(slug)
    if not p or not any(x["slug"] == slug for x in store.public_posts()[:400]):
        raise HTTPException(404)
    s = S()
    return p, s, s["categories"].get(p["category"], p["category"])


@app.get("/ig/{slug}.jpg")
def ig_image(slug: str, request: Request):
    """4:5 picture for Instagram (Instagram fetches it from here when we post)."""
    from . import media
    p, s, cat = _media_post(slug)
    return _img(media.ig_path(slug), lambda f: media.make_ig(p, cat, s["site_name"], engine.base_url(s) or base_url(request, s), f))


_video_lock = threading.Lock()


@app.get("/media/{slug}.mp4")
def short_video(slug: str, request: Request):
    """Vertical short video for Reels / YouTube Shorts (made once, then served from cache)."""
    from . import media
    p, s, cat = _media_post(slug)
    path = media.video_path(slug)
    if not path.exists():
        with _video_lock:   # the small server can only encode one video at a time
            if not path.exists():
                try:
                    media.make_short(p, cat, s["site_name"], engine.base_url(s) or base_url(request, s), path)
                except Exception as e:
                    raise HTTPException(503, f"video not ready: {str(e)[:120]}")
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "public, max-age=604800"})


@app.get("/api/social/preview")
def api_social_preview(request: Request):
    """Links to see the Instagram picture and the video for the newest post — nothing is posted."""
    authed(request)
    posts = store.public_posts()
    if not posts:
        return {"ok": False, "error": "अभी कोई पोस्ट नहीं है"}
    p = posts[0]
    return {"ok": True, "title": p["title"], "image": f"/ig/{p['slug']}.jpg", "video": f"/media/{p['slug']}.mp4"}


YT_SCOPE = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"


def _yt_redirect(request, s):
    return (engine.base_url(s) or base_url(request, s)) + "/admin/youtube/callback"


@app.get("/admin/youtube/connect")
def youtube_connect(request: Request):
    """Sends the owner to Google's own consent page to let the blog upload to their channel."""
    if not request.session.get("admin"):
        return RedirectResponse("/admin/login", 303)
    s = S()
    cfg = (s.get("social") or {}).get("youtube") or {}
    if not cfg.get("client_id") or not cfg.get("client_secret"):
        return RedirectResponse("/admin?yt=need_client#share", 303)
    from urllib.parse import urlencode
    state = secrets.token_urlsafe(24)
    request.session["yt_state"] = state
    q = urlencode({"client_id": cfg["client_id"], "redirect_uri": _yt_redirect(request, s), "response_type": "code",
                   "scope": YT_SCOPE, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true",
                   "state": state})
    return RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + q, 303)


@app.get("/admin/youtube/callback")
def youtube_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    if not request.session.get("admin"):
        return RedirectResponse("/admin/login", 303)
    want = request.session.pop("yt_state", None)
    if error or not code or not want or not hmac.compare_digest(state, want):
        return RedirectResponse("/admin?yt=failed#share", 303)
    import requests as rq
    s = S()
    cfg = (s.get("social") or {}).get("youtube") or {}
    r = rq.post("https://oauth2.googleapis.com/token", timeout=30, data={
        "code": code, "client_id": cfg.get("client_id", ""), "client_secret": cfg.get("client_secret", ""),
        "redirect_uri": _yt_redirect(request, s), "grant_type": "authorization_code"})
    tok = r.json() if r.ok else {}
    if not tok.get("refresh_token"):
        engine.emit("social", f"❌ YouTube नहीं जुड़ा: {r.text[:150]}", "warn")
        return RedirectResponse("/admin?yt=failed#share", 303)
    name = ""
    try:
        ch = rq.get("https://www.googleapis.com/youtube/v3/channels", timeout=30, params={"part": "snippet", "mine": "true"},
                    headers={"Authorization": f"Bearer {tok['access_token']}"}).json()
        name = ((ch.get("items") or [{}])[0].get("snippet") or {}).get("title", "")
    except Exception:
        pass
    settings_mod.update(store, {"social": {"youtube": {"refresh_token": tok["refresh_token"], "connected_as": name[:80]}}},
                        internal=True)
    engine.emit("social", f"✅ YouTube चैनल जुड़ गया{': ' + name if name else ''} (चालू करने का बटन अभी भी आपके हाथ में)", "ok")
    return RedirectResponse("/admin?yt=ok#share", 303)


@app.get("/og-default.jpg")
def og_default():
    s = S()
    return _img(OG_DIR / f"_default_{abs(hash(s['site_name'])) % 10**6}.jpg",
                lambda f: make_og(s["site_tagline"], "ट्रेंडिंग", s["site_name"], f))


@app.get("/logo.png")
def logo():
    brand = STATIC_DIR / "brand" / "logo.png"
    if brand.exists():  # the real brand logo (Today News 24)
        return FileResponse(brand, headers={"Cache-Control": "public, max-age=86400"})
    s = S()

    def mk(f):
        from PIL import Image, ImageDraw
        from .images import _font
        img = Image.new("RGB", (512, 512), (200, 40, 70))
        d = ImageDraw.Draw(img)
        letter = s["site_name"].strip()[:1] or "T"
        fnt = _font(300)
        b = d.textbbox((0, 0), letter, font=fnt)
        d.text(((512 - (b[2] - b[0])) / 2 - b[0], (512 - (b[3] - b[1])) / 2 - b[1]), letter, font=fnt, fill="white")
        img.save(f, "PNG")
    return _img(OG_DIR / f"_logo_{abs(hash(s['site_name'])) % 10**6}.png", mk)


@app.get("/sitemap.xml")
def sitemap(request: Request):
    s = S()
    return Response(blog.sitemap(s, base_url(request, s), store.public_posts()), media_type="application/xml")


@app.get("/news-sitemap.xml")
def news_sitemap(request: Request):
    s = S()
    return Response(blog.news_sitemap(s, base_url(request, s), store.public_posts()), media_type="application/xml")


@app.get("/feed.xml")
def feed(request: Request):
    s = S()
    return Response(blog.rss(s, base_url(request, s), store.public_posts()), media_type="application/rss+xml")


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots(request: Request):
    b = base_url(request, S())
    return f"User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /api/\nDisallow: /search/\n\nSitemap: {b}/sitemap.xml\nSitemap: {b}/news-sitemap.xml\n"


@app.get("/ads.txt", response_class=PlainTextResponse)
def ads_txt():
    s = S()
    lines = []
    if s.get("adsense_client"):
        lines.append(f"google.com, {s['adsense_client'].replace('ca-', '')}, DIRECT, f08c47fec0942fa0")
    lines += [l.strip() for l in (s.get("ads_txt_extra") or "").splitlines() if l.strip()]
    if not lines:
        raise HTTPException(404)
    return "\n".join(lines) + "\n"


@app.get("/{name}.txt", response_class=PlainTextResponse)
def indexnow_key(name: str):
    k = S().get("indexnow_key")
    if k and name == k:
        return k
    raise HTTPException(404)


def html(content, code=200):
    return HTMLResponse(content, code, headers={"Cache-Control": "public, max-age=120"})


@app.get("/", response_class=HTMLResponse)
@app.get("/page/{page}/", response_class=HTMLResponse)
def home(request: Request, page: int = 1):
    s = S()
    posts = store.public_posts()
    out = blog.render_list(s, base_url(request, s), posts, posts, "/", page, "ताज़ा ट्रेंडिंग लेख", s["site_tagline"])
    return html(out) if out else not_found(request)


@app.get("/latest/", response_class=HTMLResponse)
@app.get("/latest/page/{page}/", response_class=HTMLResponse)
def latest(request: Request, page: int = 1):
    s = S()
    posts = store.public_posts()
    out = blog.render_list(s, base_url(request, s), posts, posts, "/latest/", page, "सभी ताज़ा खबरें",
                           f"{s['site_name']} की सभी ताज़ा ट्रेंडिंग खबरें")
    return html(out) if out else not_found(request)


LANG_PAGES = {"hindi": ("hi", "हिंदी खबरें", "आज की ट्रेंडिंग खबरें हिंदी में"),
              "english": ("en", "English News", "Today's trending news in English")}


def lang_page(request: Request, lang: str, page: int = 1):
    s = S()
    posts = store.public_posts()
    code, heading, desc = LANG_PAGES[lang]
    items = [p for p in posts if (p.get("lang") or s.get("language", "hi")) == code]
    out = blog.render_list(s, base_url(request, s), posts, items, f"/{lang}/", page, heading,
                           f"{desc} — {s['site_name']}", page_lang=code)
    return html(out) if out else not_found(request)


@app.get("/hindi/", response_class=HTMLResponse)
@app.get("/hindi/page/{page}/", response_class=HTMLResponse)
def hindi_page(request: Request, page: int = 1):
    return lang_page(request, "hindi", page)


@app.get("/english/", response_class=HTMLResponse)
@app.get("/english/page/{page}/", response_class=HTMLResponse)
def english_page(request: Request, page: int = 1):
    return lang_page(request, "english", page)


@app.get("/search/", response_class=HTMLResponse)
def search(request: Request, q: str = ""):
    s = S()
    posts = store.public_posts()
    q = q.strip()[:80]
    words = [w for w in q.lower().split() if w]
    items = []
    if words:
        for p in posts:
            hay = " ".join([p["title"], p.get("description", ""), " ".join(p.get("tags", []))]).lower()
            if all(w in hay for w in words):
                items.append(p)
    heading = f"“{q}” से जुड़ी खबरें" if q else "खबरें खोजें"
    out = blog.render_list(s, base_url(request, s), posts, items[:60], "/search/", 1, heading,
                           heading, noindex=True, query=q)
    return HTMLResponse(out, headers={"Cache-Control": "public, max-age=60"})


def refresh_popular():
    try:
        rep = views.report(store.posts())
        blog.set_popular([r["slug"] for r in rep["top"]["week"]])
    except Exception as e:
        log(f"popular refresh failed: {e}")


def popular_loop():
    import time
    while True:
        refresh_popular()
        time.sleep(600)


@app.get("/category/{cat}/", response_class=HTMLResponse)
@app.get("/category/{cat}/page/{page}/", response_class=HTMLResponse)
def category(request: Request, cat: str, page: int = 1):
    s = S()
    if cat not in s["categories"]:
        return not_found(request)
    posts = store.public_posts()
    name = s["categories"][cat]
    out = blog.render_list(s, base_url(request, s), posts, [p for p in posts if p["category"] == cat],
                           f"/category/{cat}/", page, name, f"{name} से जुड़ी सभी ट्रेंडिंग खबरें — {s['site_name']}")
    return html(out) if out else not_found(request)


@app.get("/topic/{topic}/", response_class=HTMLResponse)
@app.get("/topic/{topic}/page/{page}/", response_class=HTMLResponse)
def topic_page(request: Request, topic: str, page: int = 1):
    """All articles on one topic (from the articles' tags) — like the topic pages of big news sites.
    Shown to Google only once the topic has a few articles, so thin pages stay out of search."""
    from urllib.parse import quote
    s = S()
    posts = store.public_posts()
    slug = blog.tag_slug(topic)
    if not slug:
        return not_found(request)
    if slug != topic:
        return RedirectResponse(f"/topic/{quote(slug)}/" + (f"page/{page}/" if page > 1 else ""), 301)
    items, name = blog.topic_posts(posts, slug)
    if not items:
        return not_found(request)
    items = [p for p in items if p.get("lang") != "hinglish"] or items
    out = blog.render_list(s, base_url(request, s), posts, items, f"/topic/{quote(slug)}/", page, name,
                           f"{name}: {s['site_name']} पर {name} से जुड़ी सभी ताज़ा खबरें और अपडेट",
                           noindex=slug not in blog.topic_index(posts))
    return html(out) if out else not_found(request)


@app.get("/{slug}/", response_class=HTMLResponse)
def post_or_page(request: Request, slug: str):
    s = S()
    posts = store.public_posts()
    b = base_url(request, s)
    p = store.public_post(slug)
    if p:
        return html(blog.render_post(s, b, posts, p))
    out = blog.render_page(s, b, posts, slug)
    return html(out) if out else not_found(request)


@app.exception_handler(404)
def not_found(request: Request, exc=None):
    if request.url.path.startswith(("/api/", "/admin", "/static/")):
        return JSONResponse({"detail": "not found"}, 404)
    s = S()
    return HTMLResponse(blog.render_404(s, base_url(request, s), store.public_posts()), 404)

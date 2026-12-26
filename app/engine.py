"""The agent team + 24x7 scheduler + live state for the dashboard."""
import re
import os
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta

from . import blog, photos, research, settings as settings_mod, social, writer
from .common import add_log_hook, log, norm_topic, now

AGENTS = [
    {"key": "scout", "name": "ट्रेंड स्काउट", "icon": "🔭", "job": "Google Trends पर ट्रेंडिंग टॉपिक खोजता है"},
    {"key": "researcher", "name": "रिसर्चर", "icon": "🔎", "job": "न्यूज़, आर्टिकल, Wikipedia पढ़ता है"},
    {"key": "writer", "name": "राइटर", "icon": "✍️", "job": "AI से SEO ब्लॉग लिखता है"},
    {"key": "editor", "name": "एडिटर", "icon": "🧐", "job": "क्वालिटी चेक करता है"},
    {"key": "photo", "name": "फ़ोटो एडिटर", "icon": "📸", "job": "पोस्ट के लिए फ्री फ़ोटो चुनता है"},
    {"key": "publisher", "name": "पब्लिशर", "icon": "🚀", "job": "वेबसाइट पर पोस्ट डालता है"},
    {"key": "social", "name": "सोशल शेयरर", "icon": "📢", "job": "Telegram, Facebook वगैरह पर लिंक डालता है"},
    {"key": "indexer", "name": "SEO पिंगर", "icon": "📣", "job": "सर्च इंजन को नए पेज बताता है"},
]
STRONG_BLOCK = ["death", "dies", "died", "killed", "murder", "rape", "suicide", "मौत", "निधन", "हत्या", "आत्महत्या"]
INSTANCE = uuid.uuid4().hex[:8]


GAMBLING = re.compile(r"\w*xxchange|sky\s?exch|dafabet|1xbet|betway|parimatch|4rabet|fun88|lotus365|mahadev (?:book|app)|"
                      r"\bbetting\b|\bcasino\b|\bsatta\b|सट्टा|सट्टेबाज", re.I)


def pick_sources(news, n=6):
    """Sources shown under an article: real publisher links first, one link per outlet."""
    out, seen = [], set()
    for x in sorted((x for x in news if x.get("url")), key=lambda x: "news.google.com" in x["url"]):
        k = (x.get("source") or x["url"]).strip().lower()
        if k not in seen:
            seen.add(k)
            out.append({"title": x["title"], "url": x["url"], "source": x.get("source", "")})
    return out[:n]


class Engine:
    def __init__(self, store):
        self.store = store
        self.events = deque(maxlen=400)
        self.eid = 0
        self.elock = threading.Lock()
        self.run_lock = threading.Lock()
        self.stop_flag = threading.Event()
        self.current_agent = "scout"
        self.state = self._idle_state()
        for e in reversed(store.recent("events", 150)):  # history after restart
            self.eid += 1
            e["id"] = self.eid
            self.events.append(e)
        add_log_hook(self._on_log)
        self._trends_tried = 0.0
        lt = store.get("live_trends") or {}
        blog.set_live_trends(lt.get("topics", []), lt.get("at", ""))

    # ------------------------------------------------------------------ live state / events
    def _idle_state(self):
        return {"running": False, "run_id": None, "topic": None, "started_at": None,
                "agents": {a["key"]: {"status": "idle", "msg": a["job"]} for a in AGENTS}}

    def emit(self, agent, msg, kind="info", data=None, persist=True):
        with self.elock:
            self.eid += 1
            e = {"id": self.eid, "at": now().isoformat(), "agent": agent, "kind": kind, "msg": msg}
            if data:
                e["data"] = data
            self.events.append(e)
        if persist:
            try:
                self.store.add("events", {k: v for k, v in e.items() if k != "id"})
            except Exception:
                pass
        if agent in self.state["agents"] and kind != "flow":
            self.state["agents"][agent]["msg"] = msg

    def _on_log(self, msg):
        # research/llm/writer modules call log(); show those lines under the agent that is working now
        if self.state["running"]:
            kind = "warn" if any(w in msg for w in ("failed", "rejected", "error")) else "info"
            self.emit(self.current_agent, msg, kind)

    def work(self, agent, msg):
        for a, st in self.state["agents"].items():
            if st["status"] == "working" and a != agent:
                st["status"] = "done"
        self.current_agent = agent
        self.state["agents"][agent]["status"] = "working"
        self.emit(agent, msg, "start")

    def flow(self, src, dst, label):
        self.emit(src, label, "flow", {"from": src, "to": dst})

    def events_after(self, after_id):
        with self.elock:
            return [e for e in self.events if e["id"] > after_id]

    # ------------------------------------------------------------------ scheduling
    def meta(self):
        return self.store.get("meta", {}) or {}

    def set_meta(self, **kw):
        m = self.meta()
        m.update(kw)
        self.store.put("meta", m)

    def posts_today(self):
        day = now().date().isoformat()
        return sum(1 for p in self.store.posts() if p["date"].startswith(day))

    def pace_minutes(self, s):
        """Gap between runs. If the chosen interval would use up the daily post limit early (then the blog sits
        silent for hours), the runs are spread evenly over the active hours instead."""
        langs = max(1, len([l for l in s.get("languages") or [] if l in writer.LANGS]) or 1)
        per_run = max(1, s["posts_per_run"]) * langs
        a, b = s["active_from"], s["active_to"]
        active_min = ((b - a) % 24 or 24) * 60
        runs_allowed = max(1, s["max_posts_per_day"] // per_run)
        return max(s["interval_minutes"], int(active_min / runs_allowed))

    def next_run_at(self, s=None):
        s = s or settings_mod.load(self.store)
        last = self.meta().get("last_run_at")
        if not last:
            return now()
        return datetime.fromisoformat(last) + timedelta(minutes=self.pace_minutes(s))

    def in_active_hours(self, s, t=None):
        h = (t or now()).hour
        a, b = s["active_from"], s["active_to"]
        return a <= h < b if a < b else (h >= a or h < b)

    def why_not_due(self, s):
        if not s["enabled"]:
            return "एजेंट बंद (OFF) है"
        if self.state["running"]:
            return "अभी काम चल रहा है"
        if not self.in_active_hours(s):
            return f"एक्टिव टाइम {s['active_from']}:00–{s['active_to']}:00 के बाहर"
        if self.posts_today() >= s["max_posts_per_day"]:
            return "आज की पोस्ट लिमिट पूरी"
        if now() < self.next_run_at(s):
            return None
        return "due"

    def refresh_trends(self, s, trends=None):
        """Keep the site's trending strip / keywords on what India searches right now (at most hourly)."""
        self._trends_tried = time.time()
        try:
            if trends is None:
                trends = research.google_trends(s["geo"])
            topics = []
            for t in trends:
                heads = " ".join(n["title"].lower() for n in t.get("news", [])[:3])
                if (research.is_writable_topic(t["topic"], s) and not research.topic_problem(t)
                        and not research.is_generic(t["topic"]) and not any(w in heads for w in STRONG_BLOCK)):
                    topics.append(t["topic"])
            if topics:
                at = now().isoformat()
                self.store.put("live_trends", {"at": at, "topics": topics[:15]})
                blog.set_live_trends(topics, at)
        except Exception as e:
            log(f"trend refresh failed: {e}")

    def _trends_due(self):
        if time.time() - self._trends_tried < 15 * 60:
            return False
        at = (self.store.get("live_trends") or {}).get("at")
        return not at or now() - datetime.fromisoformat(at) > timedelta(minutes=60)

    def tick(self):
        s = settings_mod.load(self.store)
        if not self.state["running"] and self._trends_due():
            self.refresh_trends(s)
        if self.why_not_due(s) == "due":
            self.start(manual=False)

    def scheduler_loop(self):
        log(f"Scheduler started (instance {INSTANCE})")
        while True:
            try:
                self.tick()
            except Exception as e:
                log(f"scheduler error: {e}")
            time.sleep(20)

    def start(self, manual=False, posts=None):
        if self.state["running"] or not self.run_lock.acquire(blocking=False):
            return False
        threading.Thread(target=self._run_guarded, args=(manual, posts), daemon=True).start()
        return True

    def stop(self):
        self.stop_flag.set()

    def _run_guarded(self, manual, posts):
        try:
            if not self.store.try_lock(INSTANCE, 900):   # a run takes a few minutes; a crashed one frees it in 15
                log("another instance is running the agent — skipping")
                return
            try:
                self.run(manual, posts)
            finally:
                self.store.unlock(INSTANCE)
        except Exception as e:
            self.emit("publisher", f"❌ रन फेल: {e}", "err")
        finally:
            self.state["running"] = False
            self.run_lock.release()

    # ------------------------------------------------------------------ the pipeline
    def run(self, manual=False, posts=None):
        s = settings_mod.load(self.store)
        os.environ["LLM_ORDER"] = s["llm_order"]
        ts = now()
        self.stop_flag.clear()
        self.state = self._idle_state()
        self.state.update(running=True, run_id=uuid.uuid4().hex[:6], started_at=ts.isoformat())
        self.set_meta(last_run_at=ts.isoformat())
        langs = [l for l in s.get("languages") or [] if l in writer.LANGS] or [s.get("language", "hi")]
        want = int(posts or s["posts_per_run"])          # topics this run (each → one post per language)
        if not manual:
            room = s["max_posts_per_day"] - self.posts_today()
            want = min(want, max(0, room // len(langs)) or (1 if room > 0 else 0))
        names = {"en": "English", "hi": "हिंदी", "hinglish": "Hinglish"}
        self.emit("scout", f"▶️ नया रन शुरू ({'मैनुअल' if manual else 'ऑटो'}) — {want} टॉपिक × "
                           f"{len(langs)} भाषा ({', '.join(names[l] for l in langs)})", "ok")

        self.work("scout", "ट्रेंडिंग टॉपिक खोज रहा है…")
        candidates = self._candidates(s)
        self.flow("scout", "researcher", f"{len(candidates)} टॉपिक मिले")

        covered = self.store.since("covered", "at", (ts - timedelta(days=s["skip_topic_if_covered_within_days"])).isoformat())
        written, tried, done_topics, ai_dead = [], 0, 0, False
        for t in candidates:
            if done_topics >= want or tried >= want + 6 or self.stop_flag.is_set() or ai_dead:
                break
            name = t["topic"]
            reason = self._skip_reason(t, s, covered, ts)
            if reason:
                self._topic(t, "skipped", reason)
                continue
            tried += 1
            self.state["topic"] = name
            if t.get("source") == "queue":
                self._pop_queue(name)

            self.work("researcher", f"रिसर्च: {name}")
            r = research.research(t, s)
            if not research.research_is_enough(r):
                self._topic(t, "skipped", "भरोसेमंद न्यूज़ कवरेज कम है")
                self._cover(name, ts, "thin")
                continue
            if GAMBLING.search(" ".join([name] + [n["title"] for n in r["news"]])):
                self._topic(t, "skipped", "सट्टा/बेटिंग से जुड़ी खबर (AdSense-safe नहीं)")
                self._cover(name, ts, "thin")
                continue
            self.flow("researcher", "writer", f"{len(r['news'])} सोर्स + {len(r['full_texts'])} पूरे आर्टिकल")

            # ---- one article per language, all from the same research
            arts = {}
            for lang in langs:
                if self.stop_flag.is_set():
                    break
                self.work("writer", f"{names[lang]} में लिख रहा है: {name}")
                try:
                    a = writer.write_article(r, s, ts.strftime("%d %B %Y, %A"), lang=lang)
                except Exception as e:
                    self.emit("writer", f"❌ AI से लिखवाना फेल: {str(e)[:220]}", "err")
                    ai_dead = True
                    break
                self.work("editor", f"{names[lang]} लेख की क्वालिटी चेक…")
                if not a:
                    self.emit("editor", f"❌ {names[lang]} ड्राफ़्ट क्वालिटी या तथ्य-जाँच में फेल — ये भाषा छोड़ी", "warn")
                    continue
                self.emit("editor", f"✅ {names[lang]} पास: {a['word_count']} शब्द, {len(a['faq'])} FAQ, AI: {a['provider']}", "ok")
                arts[lang] = a
            if not arts:
                self._topic(t, "failed" if ai_dead else "rejected", "AI error / quota" if ai_dead else "क्वालिटी चेक फेल")
                if not ai_dead:
                    self._cover(name, ts, "rejected")
                continue
            first = arts[next(iter(arts))]
            self.flow("editor", "photo", f"{len(arts)} भाषा में लेख")

            # ---- photos once per topic, shared by all language versions
            images = []
            if s["images_per_post"] > 0:
                self.work("photo", "फ्री फ़ोटो ढूँढ रहा है…")
                queries = next((a.get("image_queries") for a in arts.values() if a.get("image_queries")), None) or [[name, name]]
                entities = (arts.get("en") or first).get("entities") or next(
                    (a.get("entities") for a in arts.values() if a.get("entities")), [])
                used = {img["id"] for p in self.store.posts()[:300] for img in (p.get("images") or [])}
                try:
                    ref = arts.get("en") or first
                    images = photos.find_images(queries, s["images_per_post"], used, topic=name, lang=s["language"],
                                                entities=entities, category=first["category"], title=ref.get("title", ""), context=" ".join(
                                                    [name, ref.get("title", ""), ref.get("body", "")[:4000]]
                                                    + [n["title"] for n in r["news"][:6]]))
                except Exception as e:
                    self.emit("photo", f"फ़ोटो नहीं मिली: {str(e)[:120]}", "warn")
                if images:
                    srcs = ", ".join(sorted({i["source"] for i in images}))
                    self.emit("photo", f"✅ {len(images)} फ़ोटो चुनी ({srcs})", "ok")
                else:
                    self.emit("photo", "फ़ोटो नहीं मिली — टाइटल वाली इमेज लगेगी", "warn")
            video = None
            if os.getenv("YOUTUBE_API_KEY"):
                try:
                    video = photos.find_video(name, (arts.get("en") or first).get("keyword") or name)
                    if video:
                        self.emit("photo", f"🎬 वीडियो मिला: {video['title'][:70]} ({video['channel']})", "ok")
                except Exception as e:
                    self.emit("photo", f"वीडियो नहीं मिला: {str(e)[:120]}", "warn")
            self.flow("photo", "publisher", f"{len(arts)} लेख + {len(images)} फ़ोटो" + (" + वीडियो" if video else ""))

            # ---- publish: English gets the plain slug, others get -hindi / -hinglish
            self.work("publisher", "वेबसाइट पर पब्लिश कर रहा है…")
            base = (arts.get("en") or first)["slug"]
            suffix = {"en": "", "hi": "-hindi", "hinglish": "-hinglish"}
            group = uuid.uuid4().hex[:10]
            slugs = {lang: self._unique_slug(base + suffix[lang]) for lang in arts}
            sources = pick_sources(r["news"])
            for lang, a in arts.items():
                if not manual and self.posts_today() >= s["max_posts_per_day"]:
                    self.emit("publisher", "आज की पोस्ट लिमिट पूरी — बाकी भाषा नहीं डाली", "warn")
                    break
                a["images"] = [{k: v for k, v in dict(i, alt=i.get("alt", "")).items() if k != "meta"} for i in images]
                if video:
                    a["video"] = video
                a.update({"slug": slugs[lang], "lang": lang, "group": group, "alternates": slugs, "topic": name,
                          "date": ts.isoformat(), "updated": ts.isoformat(), "traffic": r["traffic"], "sources": sources})
                self.store.save_post(a)
                written.append(a["slug"])
                self.emit("publisher", f"✅ लाइव ({names[lang]}): {a['title']}", "ok", {"slug": a["slug"]})
            self._cover(name, ts, "published", slugs[next(iter(arts))])
            self._topic(t, "published", ", ".join(slugs.values()))
            done_topics += 1
            # share only one version per topic (so channels are not spammed 3×)
            share_lang = next((l for l in s.get("share_language_order", ["hi", "hinglish", "en"]) if l in arts), next(iter(arts)))
            for lang in [share_lang] + [l for l in arts if l != share_lang]:
                post = self.store.post(slugs[lang])
                if post:   # other languages only go to channels that asked for them (Instagram/YouTube)
                    self._share(post, s, primary=(lang == share_lang))

        if written:
            self.flow("social", "indexer", f"{len(written)} नए पेज")
            self.work("indexer", "सर्च इंजन को बता रहा है…")
            self._indexnow(s, written)
            self._websub(s)
        elif not self.stop_flag.is_set():
            self.emit("scout", "इस रन में कोई नई पोस्ट नहीं बनी", "warn")
            if ai_dead and not manual:
                # AI quota full: retry sooner than the normal gap, but back off (15 → 30 → 60 → 120 min) while the
                # free limits stay full, so the blog doesn't hammer the AI all night and resumes by itself
                strikes = int(self.meta().get("ai_strikes", 0)) + 1
                wait = min(15 * 2 ** (strikes - 1), 120)
                retry = ts - timedelta(minutes=self.pace_minutes(s)) + timedelta(minutes=wait)
                self.set_meta(last_run_at=retry.isoformat(), ai_strikes=strikes, ai_slow_until=(ts + timedelta(minutes=wait)).isoformat())
                self.emit("scout", f"⏳ AI की फ्री लिमिट भरी है — {wait} मिनट बाद फिर कोशिश करेगा", "warn")
        if written and self.meta().get("ai_strikes"):
            self.set_meta(ai_strikes=0, ai_slow_until=None)

        for st in self.state["agents"].values():
            if st["status"] == "working":
                st["status"] = "done"
        dur = int((now() - ts).total_seconds())
        stopped = self.stop_flag.is_set()
        self.store.add("runs", {"at": ts.isoformat(), "published": written, "candidates": len(candidates),
                                "seconds": dur, "manual": manual, "stopped": stopped})
        self.emit("indexer" if written else "scout",
                  f"⏹️ रन रोका गया" if stopped else f"🏁 रन पूरा — {len(written)} पोस्ट, {dur} सेकंड", "ok")
        self.state["topic"] = None

    # ------------------------------------------------------------------ helpers
    def _candidates(self, s):
        queue = [{"topic": q, "traffic": 0, "news": [], "source": "queue"} for q in s.get("topic_queue", [])]
        if s["topic_source"] == "queue_only":
            self.emit("scout", f"📝 सिर्फ़ आपकी लिस्ट से: {len(queue)} टॉपिक")
            return queue
        trends = research.discover_topics(s)
        self.refresh_trends(s, [t for t in trends if t.get("traffic") or t.get("source") != "google_news"])
        top = ", ".join(f"{t['topic']} ({t['traffic']:,}+)" if t["traffic"] else t["topic"] for t in trends[:8])
        self.emit("scout", f"📈 टॉप ट्रेंड्स: {top}", "info", {"topics": [
            {"topic": t["topic"], "traffic": t["traffic"]} for t in trends[:25]]})
        return queue + trends if s["topic_source"] == "queue_then_trends" else trends + queue

    def _skip_reason(self, t, s, covered, ts):
        name = t["topic"]
        if not research.is_writable_topic(name, s):
            return "फ़िल्टर (भाषा/ब्लॉक शब्द)"
        if t.get("source") != "queue":
            bad = research.topic_problem(t)
            if bad:
                return bad
        heads = " ".join(n["title"].lower() for n in t.get("news", [])[:3])
        if any(w in heads for w in STRONG_BLOCK):
            return "संवेदनशील खबर (AdSense-safe नहीं)"
        key = set(norm_topic(name).split())
        short = (ts - timedelta(hours=12)).isoformat()
        for c in covered:
            if c.get("status") != "published" and c["at"] < short:
                continue
            other = set(c["key"].split())
            if key and other and len(key & other) / max(1, min(len(key), len(other))) >= 0.6:
                return "पहले ही लिखा जा चुका" if c.get("status") == "published" else "हाल ही में ट्राई हुआ"
        return None

    def _topic(self, t, status, note):
        self.store.add("topics", {"at": now().isoformat(), "topic": t["topic"], "traffic": t.get("traffic", 0),
                                  "status": status, "note": note, "source": t.get("source", "")})
        icon = {"skipped": "⏭️", "published": "✅", "rejected": "❌", "failed": "❌"}.get(status, "•")
        if status == "skipped":
            self.emit("scout", f"{icon} छोड़ा: {t['topic']} — {note}", "skip", persist=False)

    def _cover(self, name, ts, status, slug=None):
        self.store.add("covered", {"key": norm_topic(name), "topic": name, "at": ts.isoformat(), "status": status,
                                   "slug": slug})

    def _pop_queue(self, name):
        cur = self.store.get("settings", {}) or {}
        q = [x for x in cur.get("topic_queue", []) if x != name]
        settings_mod.update(self.store, {"topic_queue": q})

    def _unique_slug(self, slug):
        s, i = slug, 2
        while self.store.post(s):
            s, i = f"{slug}-{i}", i + 1
        return s

    def base_url(self, s):
        return (s.get("site_url") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")

    def shares_today(self):
        day = now().date().isoformat()
        cnt = {}
        for p in self.store.posts()[:200]:
            for ch, r in (p.get("shares") or {}).items():
                if r.get("ok") and r.get("at", "").startswith(day):
                    cnt[ch] = cnt.get(ch, 0) + 1
        return cnt

    def _share(self, a, s, primary=True):
        chans = [c for c in social.CHANNELS if social.ready(c, (s.get("social") or {}).get(c) or {})
                 and social.lang_ok(c, (s.get("social") or {}).get(c) or {}, a, primary)]
        if not primary and not chans:
            return
        self.flow("publisher", "social", "नया लिंक")
        if not chans:
            self.work("social", "कोई चैनल चालू नहीं")
            self.emit("social", "ℹ️ कोई सोशल चैनल सेट नहीं — '📢 शेयरिंग' टैब में Telegram/Facebook जोड़ें", "info")
            return
        base = self.base_url(s)
        if not base:
            self.emit("social", "साइट URL पता नहीं — 'साइट और ऐड्स' में साइट URL डालें", "warn")
            return
        self.work("social", f"{len(chans)} जगह शेयर कर रहा है…")
        res = social.share(a, base, s.get("social"), shares_today=self.shares_today(), primary=primary,
                           ctx={"site": s, "save": self._save_social})
        a["shares"] = res
        self.store.save_post(a)
        ok = [social.CHANNELS[c]["name"] for c, r in res.items() if r["ok"]]
        bad = [f"{social.CHANNELS[c]['name']} ({r['error'][:60]})" for c, r in res.items() if not r["ok"]]
        if ok:
            self.emit("social", f"✅ शेयर हुआ: {', '.join(ok)}", "ok")
        if bad:
            self.emit("social", f"❌ शेयर नहीं हुआ: {'; '.join(bad)}", "warn")

    def _save_social(self, ch, changes):
        settings_mod.update(self.store, {"social": {ch: changes}}, internal=True)

    def _websub(self, s):
        """Tell Google's free WebSub hub that the feed has new posts (Google and feed readers fetch it at once)."""
        base = self.base_url(s)
        if not base:
            return
        import requests
        from .blog import WEBSUB_HUB
        try:
            r = requests.post(WEBSUB_HUB, timeout=15, data={"hub.mode": "publish", "hub.url": f"{base}/feed.xml"})
            self.emit("indexer", f"📡 Google WebSub hub को नई फ़ीड बताई (status {r.status_code})", "ok" if r.status_code < 300 else "warn")
        except Exception as e:
            self.emit("indexer", f"WebSub फेल: {e}", "warn")

    def _indexnow(self, s, slugs):
        key, base = s.get("indexnow_key"), self.base_url(s)
        if not key or not base:
            self.emit("indexer", "ℹ️ IndexNow key/साइट URL सेट नहीं — Google sitemap से खुद पढ़ लेगा", "info")
            return
        import requests
        from urllib.parse import urlparse
        urls = [f"{base}/{x}/" for x in slugs]
        try:
            r = requests.post("https://api.indexnow.org/indexnow", timeout=20, json={
                "host": urlparse(base).netloc, "key": key, "keyLocation": f"{base}/{key}.txt", "urlList": urls})
            self.emit("indexer", f"📣 Bing/Yandex को {len(urls)} URL भेजे (status {r.status_code})", "ok")
        except Exception as e:
            self.emit("indexer", f"IndexNow फेल: {e}", "warn")

    # ------------------------------------------------------------------ dashboard numbers
    def stats(self):
        s = settings_mod.load(self.store)
        posts = self.store.posts()
        t = now()
        hours = []
        for i in range(23, -1, -1):
            h0 = (t - timedelta(hours=i)).replace(minute=0, second=0)
            h1 = h0 + timedelta(hours=1)
            n = sum(1 for p in posts if h0.isoformat() <= p["date"] < h1.isoformat())
            hours.append({"label": h0.strftime("%H"), "count": n})
        providers = {}
        for p in posts[:200]:
            providers[p.get("provider", "?")] = providers.get(p.get("provider", "?"), 0) + 1
        nra = self.next_run_at(s)
        why = self.why_not_due(s)
        day_ago = (t - timedelta(hours=24)).isoformat()
        return {
            "total": len(posts),
            "today": self.posts_today(),
            "last24": sum(1 for p in posts if p["date"] >= day_ago),
            "words_avg": int(sum(p.get("word_count", 0) for p in posts[:50]) / max(1, min(50, len(posts)))),
            "hours": hours,
            "providers": providers,
            "next_run_at": nra.isoformat(),
            "status_note": why if why not in (None, "due") else None,
            "per_hour": round(s["posts_per_run"] * max(1, len(s.get("languages") or [1])) * 60 / self.pace_minutes(s), 2),
            "per_day_est": min(s["max_posts_per_day"],
                               int(s["posts_per_run"] * max(1, len(s.get("languages") or [1])) * ((s["active_to"] - s["active_from"]) % 24 or 24) * 60 / self.pace_minutes(s))),
            "now": t.isoformat(),
            "ai_strikes": int(self.meta().get("ai_strikes", 0) or 0),
            "trends_at": (self.store.get("live_trends") or {}).get("at"),
        }

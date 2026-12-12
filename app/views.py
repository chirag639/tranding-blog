"""Built-in page-view counter (no Google Analytics needed).

* Counted by a tiny script in every page, so search-engine bots (which don't run JS) are not counted.
* The admin's own visits are not counted. A refresh of the same page within 30 minutes counts once.
* Visitors are identified only by a daily-changing anonymous hash — no IP or personal data is stored.
* Counts are buffered in memory and written to the database every 20 seconds.
"""
import hashlib
import os
import re
import threading
import time
from datetime import timedelta

from .common import now

BOTS = re.compile(r"bot|crawl|spider|slurp|preview|facebookexternalhit|whatsapp|telegram|headless|python|curl|wget|"
                  r"monitor|uptime|lighthouse|pingdom|google-?inspection|mediapartners|adsbot|semrush|ahrefs", re.I)
MOBILE = re.compile(r"mobi|android|iphone|ipad", re.I)
SOURCES = [("google", r"google\."), ("bing", r"bing\.|msn\."), ("whatsapp", r"whatsapp|wa\.me"),
           ("facebook", r"facebook\.|fb\.|fb\.me"), ("instagram", r"instagram\."), ("youtube", r"youtube\.|youtu\.be"),
           ("twitter", r"twitter\.|t\.co|x\.com"), ("telegram", r"t\.me|telegram"), ("other_search", r"yahoo|duckduckgo|yandex")]
SOURCE_NAMES = {"google": "Google", "bing": "Bing", "whatsapp": "WhatsApp", "facebook": "Facebook",
                "instagram": "Instagram", "youtube": "YouTube", "twitter": "X / Twitter", "telegram": "Telegram",
                "other_search": "दूसरे सर्च इंजन", "direct": "सीधे (लिंक/बुकमार्क)", "internal": "साइट के अंदर से",
                "other": "दूसरी वेबसाइट"}


def source_of(ref, host):
    if not ref:
        return "direct"
    r = ref.lower()
    if host and host.lower() in r:
        return "internal"
    for name, pat in SOURCES:
        if re.search(pat, r):
            return name
    return "other"


class Views:
    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        self.pending = {}          # counter id -> {field: n}
        self.seen = {}             # (visitor, path) -> ts   (refresh de-dupe)
        self.visitors_today = (None, set())
        self.online = {}           # visitor -> (ts, path)
        self.salt = os.getenv("SECRET_KEY", "salt")

    def _inc(self, cid, field, n=1):
        d = self.pending.setdefault(cid, {})
        d[field] = d.get(field, 0) + n

    def hit(self, path, ref, ua, ip, host, is_post):
        if not ua or BOTS.search(ua):
            return False
        t = now()
        day, hour = t.date().isoformat(), t.strftime("%Y-%m-%dT%H")
        vis = hashlib.sha256(f"{ip}|{ua}|{day}|{self.salt}".encode()).hexdigest()[:16]
        ts = time.time()
        with self.lock:
            if ts - self.seen.get((vis, path), 0) < 1800:
                self.online[vis] = (ts, path)
                return False
            self.seen[(vis, path)] = ts
            self.online[vis] = (ts, path)
            if self.visitors_today[0] != day:
                self.visitors_today = (day, set())
            new_visitor = vis not in self.visitors_today[1]
            self.visitors_today[1].add(vis)
            src = source_of(ref, host)
            self._inc(f"day:{day}", "views")
            self._inc(f"day:{day}", f"src_{src}")
            self._inc(f"day:{day}", "dev_mobile" if MOBILE.search(ua) else "dev_desktop")
            if new_visitor:
                self._inc(f"day:{day}", "visitors")
            self._inc(f"hour:{hour}", "views")
            if is_post:
                self._inc(f"post:{path.strip('/')}", "total")
                self._inc(f"post:{path.strip('/')}", f"d_{day}")
            if len(self.seen) > 50000:
                self.seen = {k: v for k, v in self.seen.items() if ts - v < 1800}
        return True

    def flush(self):
        with self.lock:
            pending, self.pending = self.pending, {}
        if pending:
            try:
                self.store.incr_many(pending)
            except Exception:
                with self.lock:  # put back, try again next time
                    for cid, fields in pending.items():
                        for f, n in fields.items():
                            self._inc(cid, f, n)

    def loop(self):
        while True:
            time.sleep(20)
            self.flush()

    def online_now(self):
        cut = time.time() - 300
        with self.lock:
            self.online = {k: v for k, v in self.online.items() if v[0] > cut}
            pages = {}
            for _, p in self.online.values():
                pages[p] = pages.get(p, 0) + 1
            return len(self.online), sorted(pages.items(), key=lambda x: -x[1])[:5]

    # ------------------------------------------------------------ report for the dashboard
    def report(self, posts):
        self.flush()
        t = now()
        days = [(t - timedelta(days=i)).date().isoformat() for i in range(29, -1, -1)]
        hours = [(t - timedelta(hours=i)).strftime("%Y-%m-%dT%H") for i in range(23, -1, -1)]
        c = self.store.counters([f"day:{d}" for d in days] + [f"hour:{h}" for h in hours])
        post_docs = self.store.counters_prefix("post:")
        titles = {p["slug"]: p for p in posts}
        today, week = days[-1], set(days[-7:])

        def ptotal(doc, which):
            if which == "today":
                return doc.get(f"d_{today}", 0)
            if which == "week":
                return sum(v for k, v in doc.items() if k.startswith("d_") and k[2:] in week)
            return doc.get("total", 0)

        top = {}
        for which in ("today", "week", "all"):
            rows = []
            for cid, doc in post_docs.items():
                slug = cid[5:]
                n = ptotal(doc, which)
                if n and slug in titles:
                    rows.append({"slug": slug, "title": titles[slug]["title"], "views": n,
                                 "date": titles[slug]["date"]})
            top[which] = sorted(rows, key=lambda r: -r["views"])[:30]

        def srcs(day_ids):
            agg = {}
            for d in day_ids:
                for k, v in c.get(f"day:{d}", {}).items():
                    if k.startswith("src_"):
                        agg[k[4:]] = agg.get(k[4:], 0) + v
            return [{"key": k, "name": SOURCE_NAMES.get(k, k), "views": v} for k, v in sorted(agg.items(), key=lambda x: -x[1])]

        td = c.get(f"day:{today}", {})
        online, online_pages = self.online_now()
        return {
            "today": {"views": td.get("views", 0), "visitors": td.get("visitors", 0),
                      "mobile": td.get("dev_mobile", 0), "desktop": td.get("dev_desktop", 0)},
            "yesterday": c.get(f"day:{days[-2]}", {}).get("views", 0),
            "week": sum(c.get(f"day:{d}", {}).get("views", 0) for d in days[-7:]),
            "month": sum(c.get(f"day:{d}", {}).get("views", 0) for d in days),
            "all_time": sum(d.get("total", 0) for d in post_docs.values()),
            "online": online,
            "online_pages": [{"path": p, "title": (titles.get(p.strip("/")) or {}).get("title", p), "n": n} for p, n in online_pages],
            "hours": [{"label": h[-2:], "views": c.get(f"hour:{h}", {}).get("views", 0)} for h in hours],
            "days": [{"label": d[8:10] + "/" + d[5:7], "views": c.get(f"day:{d}", {}).get("views", 0),
                      "visitors": c.get(f"day:{d}", {}).get("visitors", 0)} for d in days],
            "sources_today": srcs([today]),
            "sources_week": srcs(days[-7:]),
            "top": top,
            "per_post": {cid[5:]: {"total": d.get("total", 0), "today": d.get(f"d_{today}", 0)} for cid, d in post_docs.items()},
        }

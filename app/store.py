"""Data storage. MongoDB Atlas (free M0) in production via MONGODB_URI; JSON files locally."""
import json
import os
import threading
import time
from pathlib import Path

from .common import ROOT

COLLECTIONS = ["posts", "covered", "topics", "runs", "events", "kv", "counters"]
LIMITS = {"covered": 3000, "topics": 400, "runs": 1000, "events": 600}


class FileStore:
    """Simple JSON-file store for local testing (Render's disk is wiped on restart — use Mongo there)."""

    def __init__(self, folder):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.data = {}
        for c in COLLECTIONS:
            f = self.dir / f"{c}.json"
            self.data[c] = json.loads(f.read_text(encoding="utf-8")) if f.exists() else ({} if c in ("kv", "counters") else [])

    def _save(self, c):
        (self.dir / f"{c}.json").write_text(json.dumps(self.data[c], ensure_ascii=False), encoding="utf-8")

    # key/value docs (settings, meta, lock)
    def get(self, key, default=None):
        with self.lock:
            return json.loads(json.dumps(self.data["kv"].get(key, default)))

    def put(self, key, value):
        with self.lock:
            self.data["kv"][key] = value
            self._save("kv")

    def try_lock(self, owner, ttl):
        with self.lock:
            cur = self.data["kv"].get("lock")
            if cur and cur["until"] > time.time() and cur["owner"] != owner:
                return False
            self.data["kv"]["lock"] = {"owner": owner, "until": time.time() + ttl}
            self._save("kv")
            return True

    def unlock(self, owner):
        with self.lock:
            if (self.data["kv"].get("lock") or {}).get("owner") == owner:
                self.data["kv"].pop("lock")
                self._save("kv")

    # append-only lists
    def add(self, c, doc):
        with self.lock:
            self.data[c].append(doc)
            if c in LIMITS:
                self.data[c] = self.data[c][-LIMITS[c]:]
            self._save(c)

    def recent(self, c, n):
        with self.lock:
            return list(reversed(self.data[c][-n:]))

    def since(self, c, field, value):
        with self.lock:
            return [d for d in self.data[c] if d.get(field, "") >= value]

    # counters (page views)
    def incr_many(self, updates):
        with self.lock:
            for cid, fields in updates.items():
                doc = self.data["counters"].setdefault(cid, {})
                for f, n in fields.items():
                    doc[f] = doc.get(f, 0) + n
            self._save("counters")

    def counters(self, ids):
        with self.lock:
            return {i: dict(self.data["counters"][i]) for i in ids if i in self.data["counters"]}

    def counters_prefix(self, prefix):
        with self.lock:
            return {k: dict(v) for k, v in self.data["counters"].items() if k.startswith(prefix)}

    # posts
    def all_posts(self):
        with self.lock:
            return sorted(self.data["posts"], key=lambda p: p["date"], reverse=True)

    def save_post(self, post):
        with self.lock:
            self.data["posts"] = [p for p in self.data["posts"] if p["slug"] != post["slug"]] + [post]
            self._save("posts")

    def delete_post(self, slug):
        with self.lock:
            self.data["posts"] = [p for p in self.data["posts"] if p["slug"] != slug]
            self._save("posts")


class MongoStore:
    def __init__(self, uri):
        from pymongo import MongoClient
        self.client = MongoClient(uri, serverSelectionTimeoutMS=15000, tz_aware=False)
        try:
            self.db = self.client.get_default_database()
        except Exception:
            self.db = self.client["trending_blog"]
        self.db.posts.create_index("slug", unique=True)
        self.db.posts.create_index("date")
        for c in ("covered", "topics", "runs", "events"):
            self.db[c].create_index("at")

    @staticmethod
    def _clean(d):
        if d:
            d.pop("_id", None)
        return d

    def get(self, key, default=None):
        d = self.db.kv.find_one({"_id": key})
        return d["value"] if d else default

    def put(self, key, value):
        self.db.kv.replace_one({"_id": key}, {"_id": key, "value": value}, upsert=True)

    def try_lock(self, owner, ttl):
        from pymongo.errors import DuplicateKeyError
        t = time.time()
        try:
            self.db.kv.find_one_and_update(
                {"_id": "lock", "$or": [{"until": {"$lt": t}}, {"owner": owner}]},
                {"$set": {"owner": owner, "until": t + ttl}}, upsert=True)
            return True
        except DuplicateKeyError:
            return False

    def unlock(self, owner):
        self.db.kv.delete_one({"_id": "lock", "owner": owner})

    def add(self, c, doc):
        self.db[c].insert_one(dict(doc))
        if c in LIMITS and self.db[c].estimated_document_count() > LIMITS[c] * 1.2:
            old = list(self.db[c].find({}, {"_id": 1}).sort("_id", -1).skip(LIMITS[c]))
            self.db[c].delete_many({"_id": {"$in": [o["_id"] for o in old]}})

    def recent(self, c, n):
        return [self._clean(d) for d in self.db[c].find().sort("_id", -1).limit(n)]

    def since(self, c, field, value):
        return [self._clean(d) for d in self.db[c].find({field: {"$gte": value}})]

    def all_posts(self):
        return [self._clean(d) for d in self.db.posts.find().sort("date", -1)]

    def incr_many(self, updates):
        from pymongo import UpdateOne
        ops = [UpdateOne({"_id": cid}, {"$inc": fields}, upsert=True) for cid, fields in updates.items()]
        if ops:
            self.db.counters.bulk_write(ops, ordered=False)

    def counters(self, ids):
        return {d.pop("_id"): d for d in self.db.counters.find({"_id": {"$in": list(ids)}})}

    def counters_prefix(self, prefix):
        import re as _re
        return {d.pop("_id"): d for d in self.db.counters.find({"_id": {"$regex": "^" + _re.escape(prefix)}})}

    def save_post(self, post):
        self.db.posts.replace_one({"slug": post["slug"]}, dict(post), upsert=True)

    def delete_post(self, slug):
        self.db.posts.delete_one({"slug": slug})


class Store:
    """Adds an in-memory post cache on top of either backend (blog pages read from memory = fast)."""

    def __init__(self):
        uri = os.getenv("MONGODB_URI")
        self.kind = "mongodb" if uri else "files"
        self.b = MongoStore(uri) if uri else FileStore(os.getenv("DATA_DIR", ROOT / "data"))
        self._posts = None
        self._plock = threading.Lock()

        self._settings = (0.0, None)

    def get(self, key, default=None):
        """Settings are read several times per page view: keep them 30 s (saving from the dashboard refreshes at once)."""
        if key != "settings":
            return self.b.get(key, default)
        at, val = self._settings
        if val is None or time.time() - at > 30:
            val = self.b.get(key, {}) or {}
            self._settings = (time.time(), val)
        return json.loads(json.dumps(val))

    def put(self, key, value):
        self.b.put(key, value)
        if key == "settings":
            self._settings = (0.0, None)

    def __getattr__(self, name):
        return getattr(self.b, name)

    def posts(self):
        with self._plock:
            if self._posts is None:
                self._posts = self.b.all_posts()
            return self._posts

    def post(self, slug):
        return next((p for p in self.posts() if p["slug"] == slug), None)

    def public_posts(self):
        """Posts the website shows (the admin can hide a post without deleting it)."""
        return [p for p in self.posts() if not p.get("hidden")]

    def public_post(self, slug):
        p = self.post(slug)
        return p if p and not p.get("hidden") else None

    def save_post(self, post):
        self.b.save_post(post)
        with self._plock:
            self._posts = None

    def delete_post(self, slug):
        self.b.delete_post(slug)
        with self._plock:
            self._posts = None

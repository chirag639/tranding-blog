"""Adsterra Publisher API — earnings for the dashboard (read-only).

Key: dashboard field "Adsterra API key" (stored in the database) or env ADSTERRA_API_KEY.
Docs: https://api3.adsterratools.com/publisher  (header X-API-Key)
"""
import os
import time
from datetime import timedelta

import requests

from .common import now

BASE = "https://api3.adsterratools.com/publisher"
_cache = {}


def _key(settings):
    return (settings.get("adsterra_api_key") or os.getenv("ADSTERRA_API_KEY") or "").strip()


def _get(key, path, params=None):
    r = requests.get(f"{BASE}/{path}", params=params or {}, timeout=30,
                     headers={"Accept": "application/json", "X-API-Key": key})
    if r.status_code == 401 or r.status_code == 403:
        raise RuntimeError("Adsterra ने key मना कर दी (401/403) — Adsterra → API में नया token बनाकर डालें")
    if r.status_code != 200:
        raise RuntimeError(f"Adsterra API {r.status_code}: {r.text[:200]}")
    return r.json()


def _num(d, *names):
    for n in names:
        if n in d and d[n] not in (None, ""):
            try:
                return float(d[n])
            except (TypeError, ValueError):
                pass
    return 0.0


def _row(d):
    return {"impressions": int(_num(d, "impression", "impressions")), "clicks": int(_num(d, "clicks", "click")),
            "revenue": round(_num(d, "revenue", "income", "earnings"), 4), "cpm": round(_num(d, "cpm"), 3)}


def report(settings):
    key = _key(settings)
    if not key:
        return {"connected": False}
    if _cache.get("key") == key and time.time() - _cache.get("at", 0) < 600:
        return _cache["data"]
    t = now().date()
    start = (t - timedelta(days=29)).isoformat()
    daily = _get(key, "stats.json", {"start_date": start, "finish_date": t.isoformat(), "group_by": "date"})
    rows = {}
    for d in daily.get("items", []):
        day = str(d.get("date", ""))[:10]
        if day:
            rows[day] = _row(d)
    days = []
    for i in range(29, -1, -1):
        day = (t - timedelta(days=i)).isoformat()
        r = rows.get(day, {"impressions": 0, "clicks": 0, "revenue": 0.0, "cpm": 0.0})
        days.append({"date": day, "label": day[8:10] + "/" + day[5:7], **r})

    def total(n):
        sel = days[-n:]
        imp = sum(x["impressions"] for x in sel)
        rev = round(sum(x["revenue"] for x in sel), 2)
        return {"revenue": rev, "impressions": imp, "cpm": round(rev / imp * 1000, 3) if imp else 0}

    placements = []
    try:
        pl = _get(key, "stats.json", {"start_date": (t - timedelta(days=6)).isoformat(), "finish_date": t.isoformat(),
                                      "group_by": "placement"})
        for d in pl.get("items", []):
            name = d.get("placement") or d.get("placement_name") or d.get("title") or f"#{d.get('placement_id', '?')}"
            placements.append({"name": str(name), **_row(d)})
        placements.sort(key=lambda x: -x["revenue"])
    except Exception:
        pass

    data = {"connected": True, "today": total(1), "yesterday": {"revenue": days[-2]["revenue"],
            "impressions": days[-2]["impressions"]}, "week": total(7), "month": total(30), "days": days,
            "placements": placements[:20], "updated": now().strftime("%H:%M")}
    _cache.update(key=key, at=time.time(), data=data)
    return data

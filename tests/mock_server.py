"""Offline end-to-end test: fakes Google Trends/News/article responses, uses MOCK_LLM."""
import os, sys, types
os.environ["MOCK_LLM"] = "1"
os.environ.setdefault("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data-test"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import requests

TRENDS = """<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:atom="http://www.w3.org/2005/Atom" xmlns:ht="https://trends.google.com/trending/rss" version="2.0"><channel>
<item><title>gta 6 release date</title><ht:approx_traffic>20000+</ht:approx_traffic>
 <ht:news_item><ht:news_item_title>GTA 6 release date confirmed</ht:news_item_title><ht:news_item_snippet>Rockstar confirms the launch window.</ht:news_item_snippet><ht:news_item_url>https://news.example/gta6</ht:news_item_url><ht:news_item_source>Example Times</ht:news_item_source></ht:news_item>
</item>
<item><title>washington sundar</title><ht:approx_traffic>1,000,000+</ht:approx_traffic>
 <ht:news_item><ht:news_item_title>Washington Sundar shines with five wickets</ht:news_item_title><ht:news_item_snippet>Spinner takes 5.</ht:news_item_snippet><ht:news_item_url>https://news.example/sundar</ht:news_item_url><ht:news_item_source>Cricket Daily</ht:news_item_source></ht:news_item>
</item>
<item><title>actor dies at 80</title><ht:approx_traffic>500000+</ht:approx_traffic></item>
<item><title>ரஜினி</title><ht:approx_traffic>50000+</ht:approx_traffic></item>
<item><title>मानसून</title><ht:approx_traffic>50000+</ht:approx_traffic>
 <ht:news_item><ht:news_item_title>मानसून अपडेट: कई राज्यों में बारिश</ht:news_item_title><ht:news_item_snippet>IMD ने अलर्ट जारी किया।</ht:news_item_snippet><ht:news_item_url>https://news.example/monsoon</ht:news_item_url><ht:news_item_source>हिंदी न्यूज़</ht:news_item_source></ht:news_item>
</item>
</channel></rss>"""
NEWS = """<?xml version="1.0"?><rss><channel>
<item><title>Big update on the topic - Source A</title><link>https://a.example/1</link><description>&lt;a&gt;Detailed snippet about the story with facts and numbers.&lt;/a&gt;</description><source url="x">Source A</source><pubDate>Sat, 12 Dec 2026 08:00:00 GMT</pubDate></item>
<item><title>Second coverage of the topic - Source B</title><link>https://b.example/2</link><description>More details and reactions from officials.</description><source url="x">Source B</source></item>
<item><title>Third angle on it - Source C</title><link>https://c.example/3</link><description>Context and background.</description><source url="x">Source C</source></item>
</channel></rss>"""
ARTICLE = "<html><body><article><h1>Story</h1>" + "".join(f"<p>Paragraph {i}: officials said detail number {i} about the event, with figure {i*7} and context line {i*3}.</p>" for i in range(40)) + "</article></body></html>"

class R:
    def __init__(s, text, status=200): s.text=text; s.content=text.encode(); s.status_code=status
    def raise_for_status(s):
        if s.status_code>=400: raise requests.HTTPError(s.status_code)
    def json(s):
        import json; return json.loads(s.text)

import time
def fake_get(url, **kw):
    time.sleep(float(os.getenv('MOCK_DELAY', '0.4')))
    if "trends.google.com" in url: return R(TRENDS)
    if "news.google.com" in url:
        import urllib.parse as _u, html as _h
        q = _u.parse_qs(_u.urlparse(url).query).get("q", [""])[0].replace(" when:2d", "")
        body = NEWS.replace("the topic", _h.escape(q)).replace("on it", "on " + _h.escape(q))
        # plus one unrelated foreign story that must be filtered out
        body = body.replace("</channel>", '<item><title>Louisiana runoff results by district</title><link>https://us.example/1</link><description>US election.</description><source url="x">US Paper</source></item></channel>')
        return R(body)
    if "openverse.org" in url:
        import json as _j, random as _r
        q = kw.get("params", {}).get("q", "x")
        return R(_j.dumps({"results": [{"id": f"ov{_r.randint(1, 10**9)}", "url": f"https://picsum.photos/seed/{q.replace(' ', '')}{i}/1600/900",
            "thumbnail": f"https://picsum.photos/seed/{q.replace(' ', '')}{i}/800/450", "width": 1600, "height": 900, "creator": "Test Photographer",
            "creator_url": "https://example.com", "license": "by", "license_version": "2.0", "source": "wikimedia",
            "foreign_landing_url": "https://example.com/p"} for i in range(4)]}))
    if "adsterratools.com" in url:
        import json as _j, datetime as _dt
        if kw.get("headers", {}).get("X-API-Key") != "testkey123":
            return R('{"message":"Unauthorized"}', 401)
        pr = kw.get("params", {})
        if pr.get("group_by") == "placement":
            return R(_j.dumps({"items": [{"placement": "Sidebar 160x600", "impression": 5200, "clicks": 12, "revenue": 1.84, "cpm": 0.35},
                                         {"placement": "Native in-article", "impression": 3100, "clicks": 30, "revenue": 2.9, "cpm": 0.93}]}))
        today = _dt.date.today()
        return R(_j.dumps({"items": [{"date": (today - _dt.timedelta(days=i)).isoformat(), "impression": 800 + i * 37,
                                      "clicks": 3, "revenue": round(0.4 + i * 0.03, 2), "cpm": 0.5} for i in range(10)]}))
    if "commons.wikimedia.org" in url:
        import json as _j
        pr = kw.get("params", {})
        if pr.get("list") == "search":
            q = pr["srsearch"].replace(" filetype:bitmap", "").replace(" ", "_")
            return R(_j.dumps({"query": {"search": [{"title": f"File:{q}_{i}.jpg"} for i in range(3)] + [{"title": "File:Some_map.jpg"}]}}))
        pages = {}
        for i, t in enumerate(pr["titles"].split("|")):
            name = t.replace("File:", "")
            pages[str(i)] = {"title": t, "imageinfo": [{"mime": "image/jpeg", "width": 3000, "height": 2000,
                "url": f"https://upload.wikimedia.org/wikipedia/commons/a/ab/{name}",
                "thumburl": f"https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/{name}/1600px-{name}",
                "thumbwidth": 1600, "thumbheight": 1067, "descriptionurl": f"https://commons.wikimedia.org/wiki/{t}",
                "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"}, "Artist": {"value": "<a href='x'>Test Author</a>"},
                                "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0"}}}]}
        return R(_j.dumps({"query": {"pages": pages}}))
    if "wikipedia.org" in url:
        import json as _j
        pr = kw.get("params", {})
        if str(pr.get("action", "")) == "opensearch":
            return R(_j.dumps(["q", [pr.get("search", "Topic")], [], []]))
        return R(_j.dumps({"title": "Topic", "extract": "Background summary from encyclopedia.",
                           "originalimage": {"source": "https://upload.wikimedia.org/wikipedia/commons/1/11/Lead_photo.jpg"}}))
    return R(ARTICLE)
requests.get = fake_get

_real_post = requests.post
def fake_post(url, **kw):
    """Fake social networks for offline tests."""
    if "api.telegram.org" in url:
        return R('{"ok": true, "result": {"message_id": 42}}')
    if "discord.com" in url:
        return R("", 204)
    if "graph.facebook.com" in url:
        return R('{"error": {"message": "Invalid OAuth access token (test)"}}', 400)
    if "bsky.social" in url and "createSession" in url:
        return R('{"accessJwt": "jwt", "did": "did:plc:test"}')
    if "bsky.social" in url:
        return R('{"uri": "at://did:plc:test/post/1", "blob": {"ref": "x"}}')
    if "indexnow" in url:
        return R("", 200)
    return _real_post(url, **kw)
requests.post = fake_post


import uvicorn
if __name__ == "__main__":
    uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.getenv("PORT", "8000")))

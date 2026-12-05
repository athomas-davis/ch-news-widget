"""Offline test for build_mentions.py with synthetic stories (all text is made up)."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_feed as bf
import build_mentions as bm

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Neighborhood prepares for new center - Street Sense Media</title><link>https://example.org/a-quoted</link>
<source url="https://example.org">Street Sense Media</source><pubDate>Tue, 10 Nov 2026 12:00:00 GMT</pubDate><description>x</description></item>
<item><title>Candidate questionnaire responses - Greater Greater Washington</title><link>https://example.org/b-mention</link>
<source url="https://example.org">Greater Greater Washington</source><pubDate>Thu, 06 Aug 2026 12:00:00 GMT</pubDate></item>
<item><title>Obituary | Someone else - Funeral Home</title><link>https://example.org/c-obit</link>
<source url="https://example.org">Funeral Home</source><pubDate>Wed, 02 Feb 2022 12:00:00 GMT</pubDate></item>
<item><title>Said-colon story - The DC Line</title><link>https://example.org/d-colon</link>
<source url="https://example.org">The DC Line</source><pubDate>Mon, 01 Dec 2026 12:00:00 GMT</pubDate></item>
</channel></rss>"""
OUTLET = """<?xml version="1.0"?><rss><channel>
<item><title>Unrelated outlet story</title><link>https://example.org/e-unrelated</link><description>Nothing about him.</description></item>
<item><title>Plaza update</title><link>https://example.org/f-outlet</link><description>Commissioner Anthony Thomas-Davis (ANC 1A06) weighed in.</description></item>
</channel></rss>"""
PAGES = {
 "a-quoted": "<p>According to Advisory Neighborhood Commissioner Anthony Thomas-Davis, who represents part of ANC 1A, residents were not consulted early.</p><p>“When this idea first came about, my first order of business was to understand where engagement failed,” Thomas-Davis told Street Sense. “Residents deserve answers.”</p>",
 "b-mention": "<p>Here are responses from Columbia Heights candidates, including Anthony Thomas-Davis in 1A06, to our ANC questionnaire.</p>",
 "c-obit": "<p>He is survived by his grandchildren, including Anthony Thomas-Davis, and many friends in Louisiana.</p>",
 "d-colon": "<p>At the ANC 1A meeting, Commissioner Thomas-Davis said:</p><p>“We will keep pressing the agencies until the plaza is safe and clean for every family in Columbia Heights.”</p>",
 "e-unrelated": "<p>No mention here at all, just a regular local story text.</p>",
 "f-outlet": "<p>Commissioner Anthony Thomas-Davis of ANC 1A06 attended. He did not comment.</p>",
}
def fake_get(url, params=None, *, kind="json"):
    if "news.google.com" in url: return RSS.encode()
    if url.endswith("/feed/") or url.endswith("/rss") or "feed" in url: return OUTLET.encode()
    k = url.rstrip("/").split("/")[-1]
    if k in PAGES: return ("<html><body><article>" + PAGES[k] + "</article></body></html>").encode()
    raise RuntimeError("404")
bf.http_get = fake_get
bm.decode_google = lambda u: u            # pretend Google links were decoded
cfg = json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text())
cfg["mentions"]["google_news_queries"] = cfg["mentions"]["google_news_queries"][:1]
res = bm.build(cfg, {})
by = {i["url"].split("/")[-1]: i for i in res["items"]}
for k, i in by.items(): print(f"{k:12} {i['kind']:9} verified={i['verified']} quote={i['quote']!r}")
assert by["a-quoted"]["kind"] == "quoted" and by["a-quoted"]["quote"].startswith("When this idea")
assert by["b-mention"]["kind"] == "mentioned"
assert "c-obit" not in by, "obituary for someone else must be dropped"
assert by["d-colon"]["kind"] == "quoted"
assert "e-unrelated" not in by
assert by["f-outlet"]["kind"] == "mentioned"
# second run: archive keeps items, does not duplicate
res2 = bm.build(cfg, res)
assert len(res2["items"]) == len(res["items"])
# hide list works
cfg["mentions"]["hide_urls"] = ["https://example.org/b-mention"]
assert "b-mention" not in {i["url"].split("/")[-1] for i in bm.build(cfg, res)["items"]}
# manual entries work
cfg["mentions"]["manual"] = [{"title": "TV interview", "url": "https://example.org/tv", "source": "WJLA", "published": "2025-09-24T00:00:00+00:00", "quote": "We need help now."}]
assert any(i.get("manual") for i in bm.build(cfg, res)["items"])
print("ALL TESTS PASSED")

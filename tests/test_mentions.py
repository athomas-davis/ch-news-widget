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
assert "b-mention" not in by, "candidate questionnaires are campaign coverage: never on the official site"
assert "c-obit" not in by, "obituary for someone else must be dropped"
assert by["d-colon"]["kind"] == "quoted"
assert "e-unrelated" not in by
assert by["f-outlet"]["kind"] == "mentioned"
# second run: archive keeps items, does not duplicate
res2 = bm.build(cfg, res)
assert len(res2["items"]) == len(res["items"])
# hide list works
cfg["mentions"]["hide_urls"] = ["https://example.org/f-outlet"]
assert "f-outlet" not in {i["url"].split("/")[-1] for i in bm.build(cfg, res)["items"]}
cfg["mentions"]["hide_urls"] = []
# manual entries work
cfg["mentions"]["manual"] = [{"title": "TV interview", "url": "https://example.org/tv", "source": "WJLA", "published": "2025-09-24T00:00:00+00:00", "quote": "We need help now."}]
assert any(i.get("manual") for i in bm.build(cfg, res)["items"])
# A search that returns a full page has drifted to other people: keep only items that name him
LOOSE_RSS = '<?xml version="1.0"?><rss><channel>' + "".join(
    f'<item><title>NFL legend Thomas Davis story {n} - Sports Site</title><link>https://example.org/nfl-{n}</link>'
    f'<source url="https://example.org">Sports Site</source><pubDate>Mon, 01 Dec 2026 12:00:00 GMT</pubDate></item>'
    for n in range(45)) + '</channel></rss>'
bf.http_get = lambda url, params=None, *, kind="json": LOOSE_RSS.encode() if "news.google.com" in url else (_ for _ in ()).throw(RuntimeError("403"))
cfg3 = json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text())
cfg3["news"]["direct_feeds"] = []; cfg3["mentions"]["extra_feeds"] = []
cfg3["mentions"]["google_news_queries"] = ['"Thomas-Davis" ANC']
assert bm.build(cfg3, {})["items"] == [], "loose searches must not let other Thomas Davises in"
# Old unverified items from a looser rule are purged; hide_titles removes a story for good
old_items = {"items": [{"key": "x", "title": "Thomas Davis Jr. at Notre Dame", "verified": False, "kind": "mentioned", "url": "u"},
                       {"key": "y", "title": "Plaza story", "verified": True, "kind": "mentioned", "url": "v"}]}
kept = {i["key"] for i in bm.build(cfg3, old_items)["items"]}
assert kept == {"y"}, kept
cfg3["mentions"]["hide_titles"] = ["plaza story"]
assert bm.build(cfg3, old_items)["items"] == []
# Relevance: caption-only mentions, passing mentions and .ai sites are dropped; real ANC coverage is kept
REL_RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Store reopens - City Blog</title><link>https://example.org/r-caption</link><source url="https://example.org">City Blog</source></item>
<item><title>Sunset photos - City Blog</title><link>https://example.org/r-passing</link><source url="https://example.org">City Blog</source></item>
<item><title>Local leaders - AI News</title><link>https://example.org/r-ai</link><source url="https://dailybrief.ai">AI News</source></item>
<item><title>Plaza hearing - The 51st</title><link>https://example.org/r-good</link><source url="https://51st.news">The 51st</source></item>
</channel></rss>"""
LONG = " ".join(["The neighborhood store reopened this week after a long renovation and owners thanked customers."] * 20)
REL_PAGES = {
 "r-caption": f"<figure><img><figcaption>Commissioner Anthony Thomas-Davis in Columbia Heights</figcaption></figure><p>{LONG}</p>",
 "r-passing": f"<p>{LONG}</p><p>Photos courtesy of Anthony Thomas-Davis, who shared them with us over the weekend at the river.</p><p>{LONG}</p>",
 "r-ai": f"<p>Commissioner Anthony Thomas-Davis of ANC 1A spoke about the plaza. {LONG}</p>",
 "r-good": f"<p>{LONG}</p><p>At the ANC 1A hearing, Commissioner Anthony Thomas-Davis pressed DPR on plaza repairs.</p>",
}
def rel_get(url, params=None, *, kind="json"):
    if "news.google.com" in url: return REL_RSS.encode()
    k = url.rstrip("/").split("/")[-1]
    if k in REL_PAGES: return ("<html><body><article>" + REL_PAGES[k] + "</article></body></html>").encode()
    raise RuntimeError("404")
bf.http_get = rel_get
cfg4 = json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text())
cfg4["news"]["direct_feeds"] = []; cfg4["mentions"]["extra_feeds"] = []
cfg4["mentions"]["google_news_queries"] = ['"Anthony Thomas-Davis"']
got = {i["url"].split("/")[-1] for i in bm.build(cfg4, {})["items"]}
print("relevance:", got)
assert got == {"r-good"}, got
# Campaign coverage: headline, summary or the paragraph around his name
CAMP_RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Plaza repairs move ahead - The 51st</title><link>https://example.org/c-ok</link><source url="https://51st.news">The 51st</source></item>
<item><title>Neighborhood roundup - City Blog</title><link>https://example.org/c-body</link><source url="https://example.org">City Blog</source></item>
<item><title>Who is running in Ward 1 ANC races - City Blog</title><link>https://example.org/c-title</link><source url="https://example.org">City Blog</source></item>
</channel></rss>"""
CAMP_PAGES = {
 "c-ok": f"<p>{LONG}</p><p>At the ANC 1A hearing, Commissioner Anthony Thomas-Davis pressed DPR on plaza repairs.</p>",
 "c-body": f"<p>{LONG}</p><p>Anthony Thomas-Davis, the ANC 1A06 commissioner, is a candidate for re-election and faces a challenger.</p>",
 "c-title": f"<p>Commissioner Anthony Thomas-Davis of ANC 1A spoke to residents. {LONG}</p>",
}
def camp_get(url, params=None, *, kind="json"):
    if "news.google.com" in url: return CAMP_RSS.encode()
    k = url.rstrip("/").split("/")[-1]
    if k in CAMP_PAGES: return ("<html><body><article>" + CAMP_PAGES[k] + "</article></body></html>").encode()
    raise RuntimeError("404")
bf.http_get = camp_get
got = {i["url"].split("/")[-1] for i in bm.build(cfg4, {})["items"]}
print("campaign:", got)
assert got == {"c-ok"}, got
cfg4["mentions"]["allow_titles"] = ["Neighborhood roundup"]
assert "c-body" in {i["url"].split("/")[-1] for i in bm.build(cfg4, {})["items"]}, "allow_titles lets a reviewed story through"
# archived campaign stories from earlier runs are removed
old_c = {"items": [{"key": "q", "title": "GGWash 2026 questionnaire for ANC candidates", "verified": True, "kind": "mentioned", "url": "u"}]}
cfg4["mentions"]["allow_titles"] = []
assert bm.build(cfg4, old_c)["items"] == [] or all(i["key"] != "q" for i in bm.build(cfg4, old_c)["items"])
print("ALL TESTS PASSED")

#!/usr/bin/env python3
"""
"In the News" feed builder: stories that quote or mention Commissioner Anthony Thomas-Davis.

Searches Google News and the local outlets in config.json, opens each new story, confirms it is about
him (hyphenated name, not someone else) and about his work as Commissioner or in the community (his name
next to his role, Columbia Heights or a civic topic; captions and sidebars don't count), and pulls out his
quote when there is one. Obituaries, sports, weddings, .ai content sites and campaign or election coverage
(this feeds his official site) are skipped. Results are kept
as a growing archive in docs/mentions.json, which the Newsroom code block reads.

Run locally:   python build_mentions.py
Test offline:  python build_mentions.py --fixtures tests/fixtures --out /tmp/mentions.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote_plus

import feedparser

import build_feed as bf
from build_feed import strip_html, norm_title, is_blocked

ROOT = Path(__file__).resolve().parent
OUTPUT_PATH = ROOT / "docs" / "mentions.json"
NOW = datetime.now(timezone.utc)

OPEN_Q = "“\"«"
CLOSE_Q = "”\"»"
SAY = r"(?:said|says|told|added|explained|noted|argued|wrote|asked|stated|according to)"


# =============================================================================
# Finding him in a story
# =============================================================================

def name_res(mcfg: dict):
    # The hyphen is required: "Thomas Davis" without it is a different person (an NFL player, obituaries…).
    full = [re.compile(r"\b" + re.escape(n).replace(r"\-", r"[-‐–]") + r"\b", re.I) for n in mcfg["full_names"]]
    short = [re.compile(r"\b" + re.escape(n).replace(r"\-", r"[-‐–]") + r"\b", re.I) for n in mcfg["short_names"]]
    return full, short


def is_about_him(text: str, mcfg: dict) -> bool:
    """True if the text names him AND mentions his role or neighborhood (ANC, Commissioner, Columbia Heights…).
    The context check keeps out other people with the same name, such as an unrelated obituary."""
    full, short = name_res(mcfg)
    if not any(r.search(text) for r in full + short):
        return False
    t = text.lower()
    return any(c.lower() in t for c in mcfg["context_words"])


def _has_any(text: str, words: list[str]) -> bool:
    t = text.lower()
    return any(re.search(r"\b" + re.escape(w.lower()) + r"(?:s|es)?\b", t) for w in words)


def is_relevant(paras: list[str], mcfg: dict) -> bool:
    """His name must sit next to his role, his neighborhood or a civic topic: in the same paragraph or the one
    before or after it. A passing mention elsewhere on the page (a byline, a list of names) doesn't count."""
    full, short = name_res(mcfg)
    words = mcfg["context_words"] + mcfg.get("civic_words", [])
    for i, p in enumerate(paras):
        if any(r.search(p) for r in full + short):
            window = " ".join(paras[max(0, i - 1): i + 2])
            if _has_any(window, words):
                return True
    return False


def allowed(title: str, mcfg: dict) -> bool:
    t = title.lower()
    return any(a.strip().lower() in t for a in mcfg.get("allow_titles", []) if a.strip())


def campaign_related(text: str, title: str, mcfg: dict) -> bool:
    """Official site: leave out coverage of campaigns and elections."""
    return not allowed(title, mcfg) and _has_any(text, mcfg.get("campaign_words", []))


def campaign_near_name(paras: list[str], title: str, mcfg: dict) -> bool:
    full, short = name_res(mcfg)
    for i, p in enumerate(paras):
        if any(r.search(p) for r in full + short) and campaign_related(" ".join(paras[max(0, i - 1): i + 2]), title, mcfg):
            return True
    return False


def excluded(title: str, source: str, url: str, mcfg: dict) -> bool:
    """Obituaries, sports, weddings, and AI content farms are never about his work."""
    if SKIP_TITLE.search(title) or SKIP_TITLE.search(source) or _has_any(title, mcfg.get("exclude_title_words", [])):
        return True
    if campaign_related(title, title, mcfg):
        return True
    host = re.sub(r"^https?://", "", url or "").split("/")[0].lower()
    return any(host.endswith(e.lower()) for e in mcfg.get("blocked_domain_endings", []) if host)


def _quoted_spans(p: str) -> list[str]:
    spans = re.findall(r"[“\"]([^“”\"]{12,}?)[”\"]", p)
    return [s.strip() for s in spans if len(s.split()) >= 4]


def find_quote(paragraphs: list[str], mcfg: dict) -> str | None:
    """Return his words if a paragraph attributes a quotation to him, else None."""
    full, short = name_res(mcfg)
    names = full + short
    for i, p in enumerate(paragraphs):
        if not any(r.search(p) for r in names):
            continue
        spans = _quoted_spans(p)
        if spans:
            # The attribution must sit next to the quote: "… ," Thomas-Davis said / Thomas-Davis said, "…"
            for r in names:
                for m in r.finditer(p):
                    near = p[max(0, m.start() - 60): m.end() + 60]
                    if re.search(SAY, near, re.I) or re.search(r"[:,]\s*[“\"]", p[m.end(): m.end() + 25]):
                        return max(spans, key=len)
        # "Thomas-Davis said:" followed by a quotation in the next paragraph
        if re.search(SAY + r"\s*[:,]?\s*$", p.strip(), re.I) and i + 1 < len(paragraphs):
            nxt = _quoted_spans(paragraphs[i + 1])
            if nxt:
                return max(nxt, key=len)
    return None


NOTES: list[str] = []


def hidden_title(title: str, mcfg: dict) -> bool:
    t = title.lower()
    return any(h.strip().lower() in t for h in mcfg.get("hide_titles", []) if h.strip())


SKIP_TITLE = re.compile(r"\bobituar(y|ies)\b|funeral home|\bin memoriam\b", re.I)


def paywalled(paras: list[str]) -> bool:
    """A page that only shows a teaser or a subscribe prompt can't prove he isn't in the story."""
    text = " ".join(paras)
    return len(text.split()) < 150 or bool(re.search(r"subscribe to (continue|read)|already a subscriber", text, re.I))


def trim_words(s: str, n: int) -> str:
    w = s.split()
    s = " ".join(w[:n]).rstrip(",;:")
    return s + ("…" if len(w) > n else "")


def article_paragraphs(html_bytes: bytes) -> list[str]:
    s = html_bytes.decode("utf-8", "replace")
    s = re.sub(r"(?is)<(script|style|noscript|svg|nav|header|footer|aside|form|figure|figcaption)[^>]*>.*?</\1>", " ", s)
    paras = [strip_html(body) for attrs, body in re.findall(r"(?is)<p([^>]*)>(.*?)</p>", s)
             if not re.search(r"(?i)class=[\"'][^\"']*(caption|credit|byline|related|newsletter|promo)", attrs)]
    return [p for p in paras if len(p) > 30]


# =============================================================================
# Sources
# =============================================================================

def decode_google(url: str) -> str | None:
    """Google News links are redirects; turn them into the publisher's own URL."""
    if bf.FIXTURES is not None or "news.google.com" not in url:
        return url if "news.google.com" not in url else None
    try:
        from googlenewsdecoder import gnewsdecoder
        r = gnewsdecoder(url, interval=1)
        return r.get("decoded_url") if r.get("status") else None
    except Exception:  # noqa: BLE001
        return None


def candidates(cfg: dict) -> tuple[list[dict], list[str]]:
    ncfg, mcfg = cfg["news"], cfg["mentions"]
    ctx = [c.lower() for c in mcfg["context_words"]]
    feeds = [{"name": "Google News", "google": True,
              # A search that already pairs his name with his role or neighborhood is trusted even when
              # the article itself can't be opened from GitHub's servers.
              "context_query": any(c in q.lower() for c in ctx),
              "url": "https://news.google.com/rss/search?q=" + quote_plus(q) + "&hl=en-US&gl=US&ceid=US:en"}
             for q in mcfg["google_news_queries"]]
    feeds += [f for f in ncfg["direct_feeds"] if f.get("name") != "ANC 1A"] + mcfg.get("extra_feeds", [])
    out, errors = [], []
    for feed in feeds:
        try:
            parsed = feedparser.parse(bf.http_get(feed["url"], kind="bytes"))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{feed['name']}: {e}")
            continue
        # A search that comes back with a full page of results has drifted to other people named Thomas Davis.
        loose = bool(feed.get("google")) and len(parsed.entries) >= mcfg.get("loose_search_results", 40)
        if loose:
            NOTES.append(f"search {feed['url'].split('q=')[1].split('&')[0]} returned {len(parsed.entries)} results; "
                          "only stories that name him in the headline or summary are kept from it")
        for e in parsed.entries:
            title, link = strip_html(e.get("title", "")), e.get("link", "")
            if not title or not link:
                continue
            source, source_url = feed["name"], ""
            if feed.get("google"):
                src = e.get("source") or {}
                source, source_url = src.get("title") or source, src.get("href", "")
                if title.endswith(f" - {source}"):
                    title = title[: -len(source) - 3]
            if is_blocked(source, source_url, link, ncfg):
                continue
            if excluded(title, source, source_url or link, mcfg):
                continue                                       # obituaries, sports, campaigns, AI content farms…
            body = " ".join([title, strip_html(e.get("summary", "")),
                             " ".join(strip_html(c.get("value", "")) for c in e.get("content", []) or [])])
            if campaign_related(body, title, mcfg):
                continue                                       # summary is about a campaign or election
            # Outlet feeds and loose searches: only stories that name him.
            if (not feed.get("google") or loose) and not is_about_him(body, mcfg):
                continue
            if hidden_title(title, mcfg):
                continue
            pp = e.get("published_parsed") or e.get("updated_parsed")
            published = datetime(*pp[:6], tzinfo=timezone.utc).isoformat() if pp else None
            out.append({"title": title, "link": link, "source": source, "published": published,
                        "google": bool(feed.get("google")), "feed_text": body,
                        "context_query": bool(feed.get("context_query")) and not loose})
    # The same story often comes back from several searches: keep one, remembering if any search had context.
    merged: dict[str, dict] = {}
    for c in out:
        k = norm_title(c["title"])
        if k in merged:
            merged[k]["context_query"] = merged[k]["context_query"] or c["context_query"]
        else:
            merged[k] = c
    return list(merged.values()), errors


# =============================================================================
# Build
# =============================================================================

def build(cfg: dict, previous: dict) -> dict:
    mcfg = cfg["mentions"]
    hide = {u.rstrip("/") for u in mcfg.get("hide_urls", [])}
    archive: dict[str, dict] = {}
    for it in previous.get("items", []):
        if it.get("manual") or hidden_title(it.get("title", ""), mcfg) or \
                excluded(it.get("title", ""), it.get("source", ""), it.get("url", ""), mcfg):
            continue
        if not it.get("verified") and not it.get("trusted"):
            continue                                           # kept under an older, looser rule: re-check from scratch
        archive[it["key"]] = it

    found, errors = candidates(cfg)
    checked = 0
    stats = {"candidates": len(found), "opened": 0, "not_opened": 0, "link_not_decoded": 0,
             "dropped_not_about_him": 0, "dropped_not_relevant": 0, "dropped_campaign": 0, "dropped_unverifiable": 0}
    for c in found:
        key = norm_title(c["title"])
        old = archive.get(key)
        if old and old.get("verified") and old.get("kind") == "quoted":
            continue                                           # already confirmed with a quote
        if old and old.get("tries", 0) >= mcfg.get("max_tries", 3):
            continue                                           # gave up re-checking this one
        if checked >= mcfg.get("max_articles_per_run", 25):
            break
        url = decode_google(c["link"]) if c["google"] else c["link"]
        if url and excluded(c["title"], c["source"], url, mcfg):
            archive.pop(key, None)
            continue
        item = old or {"key": key, "title": c["title"], "source": c["source"], "published": c["published"],
                       "first_seen": NOW.isoformat(), "tries": 0}
        item["url"] = url or item.get("url") or c["link"]
        item["tries"] = item.get("tries", 0) + 1
        paras, fetched = [], False
        if url:
            checked += 1
            try:
                paras = article_paragraphs(bf.http_get(url, kind="bytes"))
                fetched = bool(paras)
            except Exception:  # noqa: BLE001
                fetched = False
            time.sleep(0 if bf.FIXTURES else 1)
        stats["opened" if fetched else ("not_opened" if url else "link_not_decoded")] += 1
        text = " ".join(paras) if fetched else c["feed_text"]
        if fetched and campaign_near_name(paras, c["title"], mcfg):
            archive.pop(key, None)                             # he appears as a candidate or in election coverage
            stats["dropped_campaign"] += 1
            continue
        if fetched and is_about_him(text, mcfg) and not is_relevant(paras, mcfg):
            archive.pop(key, None)                             # names him, but not about his ANC or community work
            stats["dropped_not_relevant"] += 1
            continue
        if not is_about_him(text, mcfg):
            if fetched and not paywalled(paras):
                archive.pop(key, None)                         # opened it: it's someone else, or he isn't in it
                stats["dropped_not_about_him"] += 1
                continue
            # Couldn't read the article (blocked, paywalled or the Google link didn't resolve).
            # Keep it if Google matched his name together with his role or neighborhood.
            trusted = c["google"] and (c["context_query"] or _has_any(c["feed_text"], mcfg["context_words"])) \
                and _has_any(c["feed_text"], mcfg["context_words"] + mcfg.get("civic_words", []))
            if not (trusted or is_about_him(c["feed_text"], mcfg)):
                stats["dropped_unverifiable"] += 1
                continue
            item["trusted"] = True
        quote = find_quote(paras, mcfg) if fetched else find_quote([c["feed_text"]], mcfg)
        item.update({
            "kind": "quoted" if quote else "mentioned",
            "quote": trim_words(quote, mcfg.get("quote_max_words", 35)) if quote else None,
            "verified": fetched and is_about_him(text, mcfg),
        })
        archive[key] = item

    items = [i for i in archive.values() if i.get("url", "").rstrip("/") not in hide]
    for m in mcfg.get("manual", []):
        items.append({"key": norm_title(m["title"]), "manual": True, "verified": True,
                      "kind": "quoted" if m.get("quote") else "mentioned", **m})
    if not mcfg.get("include_mentions", True):
        items = [i for i in items if i["kind"] == "quoted"]
    items.sort(key=lambda i: i.get("published") or i.get("first_seen") or "", reverse=True)
    if errors and not found:
        raise RuntimeError("; ".join(errors))
    print("  mentions check:", ", ".join(f"{k} {v}" for k, v in stats.items()))
    for n in NOTES:
        print("  mentions note:", n)
    NOTES.clear()
    if errors:
        print("  mentions warnings:", "; ".join(errors), file=sys.stderr)
    return {"items": items[: mcfg.get("max_items", 200)]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixtures")
    ap.add_argument("--out", default=str(OUTPUT_PATH))
    args = ap.parse_args()
    if args.fixtures:
        bf.FIXTURES = Path(args.fixtures).resolve()
    cfg = json.loads((ROOT / "config.json").read_text())
    if "mentions" not in cfg:
        print("::warning title=No mentions settings::Add the \"mentions\" section to config.json.")
        return 0
    out = Path(args.out)
    previous = {}
    if out.exists():
        try:
            previous = json.loads(out.read_text())
        except Exception:  # noqa: BLE001
            previous = {}
    print("Building mentions.json …")
    result = {"generated_at": NOW.isoformat(), "person": cfg["mentions"]["full_names"][0]}
    try:
        result.update(build(cfg, previous))
        result["status"] = {"ok": True}
        q = sum(1 for i in result["items"] if i["kind"] == "quoted")
        print(f"  mentions: ok ({len(result['items'])} stories, {q} with a quote)")
    except Exception as e:  # noqa: BLE001
        print(f"::warning title=In the News did not refresh::{str(e)[:500]}")
        result["items"] = previous.get("items", [])
        result["status"] = {"ok": False, "stale_since": previous.get("status", {}).get("stale_since") or previous.get("generated_at")}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

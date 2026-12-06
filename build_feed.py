#!/usr/bin/env python3
"""
Columbia Heights + SMD 1A06 news widget — feed builder.

Pulls neighborhood news (RSS) and SMD-level public data (DC GIS), filters it,
and writes one JSON file (docs/news.json) that the Squarespace widget reads.

Run locally:   python build_feed.py
Run in CI:     see .github/workflows/build-feed.yml (every 3 hours)
Test offline:  python build_feed.py --fixtures tests/fixtures
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote_plus

import feedparser
import requests

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
OUTPUT_PATH = ROOT / "docs" / "news.json"

# --- DC GIS endpoints (verified Nov 2026) -----------------------------------
GIS = "https://maps2.dcgis.dc.gov/dcgis/rest/services"
SMD_LAYER = f"{GIS}/DCGIS_DATA/Administrative_Other_Boundaries/MapServer/55"   # Single Member District - 2023
SR_LAYER = f"{GIS}/DCGIS_DATA/ServiceRequests/FeatureServer/13"                 # 311: All Service Requests - Last 90 Days
PERMIT_SERVICE = f"{GIS}/FEEDS/DCRA/FeatureServer"                              # one "Building Permits - YYYY" layer per year

USER_AGENT = "ColumbiaHeightsNewsWidget/1.0 (+https://www.anthonythomasdavisanc.com)"
NOW = datetime.now(timezone.utc)

FIXTURES: Path | None = None  # set by --fixtures for offline tests


# =============================================================================
# HTTP helpers
# =============================================================================

def http_get(url: str, params: dict | None = None, *, kind: str = "json"):
    """GET with retries. In fixture mode, reads a local file instead."""
    if FIXTURES is not None:
        return _fixture_for(url, params, kind)
    last_err = None
    for attempt in range(3):
        try:
            r = requests.get(url, params=params, timeout=30, headers={"User-Agent": USER_AGENT})
            r.raise_for_status()
            if kind == "json":
                data = r.json()
                if isinstance(data, dict) and "error" in data:
                    raise RuntimeError(f"ArcGIS error: {data['error']}")
                return data
            return r.content
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"GET failed for {url}: {last_err}")


def _fixture_for(url: str, params: dict | None, kind: str):
    """Map a request to a fixture file name (offline testing only)."""
    if "news.google.com" in url:
        name = "google_news.xml"
    elif "popville" in url:
        name = "popville.xml"
    elif "washingtoncitypaper" in url:
        name = "citypaper.xml"
    elif "anc1a" in url:
        name = "anc1a.xml"
    elif url.startswith(SMD_LAYER):
        name = "smd.json"
    elif url.startswith(SR_LAYER):
        name = "sr.json"
    elif url.startswith(PERMIT_SERVICE + "/"):
        name = "permits.json"
    elif url == PERMIT_SERVICE:
        name = "permit_service.json"
    elif kind == "bytes":
        name = "empty_feed.xml"
    else:
        raise RuntimeError(f"No fixture for {url}")
    path = FIXTURES / name
    if not path.exists():
        raise RuntimeError(f"Fixture missing: {path}")
    return json.loads(path.read_text()) if kind == "json" else path.read_bytes()


def arcgis_query(layer: str, params: dict, page_size: int = 1000) -> list[dict]:
    """Query an ArcGIS layer with paging. Returns a list of features."""
    out: list[dict] = []
    base = {"f": "json", "outSR": 4326}
    # First request has no paging parameters (some DC GIS layers reject them);
    # only page if the server says there is more.
    data = http_get(f"{layer}/query", {**base, **params})
    feats = data.get("features", [])
    out.extend(feats)
    offset = len(feats)
    while data.get("exceededTransferLimit") and feats and FIXTURES is None and offset <= 20000:
        data = http_get(f"{layer}/query", {**base, **params,
                                           "resultOffset": offset, "resultRecordCount": page_size})
        feats = data.get("features", [])
        out.extend(feats)
        offset += len(feats)
    return out


def ts(dt: datetime) -> str:
    """ArcGIS standardized-query timestamp literal."""
    return f"TIMESTAMP '{dt.strftime('%Y-%m-%d %H:%M:%S')}'"


def epoch_ms_to_iso(v) -> str | None:
    if v in (None, ""):
        return None
    try:
        return datetime.fromtimestamp(int(v) / 1000, tz=timezone.utc).isoformat()
    except Exception:  # noqa: BLE001
        return None


# =============================================================================
# Geography: SMD polygon + point-in-polygon
# =============================================================================

def get_smd_rings(smd_id: str) -> list[list[list[float]]]:
    feats = arcgis_query(SMD_LAYER, {
        "where": f"SMD_ID='{smd_id}'",
        "outFields": "SMD_ID",
        "returnGeometry": "true",
    })
    if not feats:
        raise RuntimeError(f"SMD {smd_id} not found in boundary layer")
    rings = feats[0]["geometry"]["rings"]
    return rings


def bbox(rings) -> tuple[float, float, float, float]:
    xs = [pt[0] for ring in rings for pt in ring]
    ys = [pt[1] for ring in rings for pt in ring]
    return min(xs), min(ys), max(xs), max(ys)


def point_in_rings(x: float, y: float, rings) -> bool:
    """Even-odd rule across all rings (handles holes and multipart)."""
    inside = False
    for ring in rings:
        n = len(ring)
        j = n - 1
        for i in range(n):
            xi, yi = ring[i][0], ring[i][1]
            xj, yj = ring[j][0], ring[j][1]
            if (yi > y) != (yj > y):
                x_cross = (xj - xi) * (y - yi) / (yj - yi) + xi
                if x < x_cross:
                    inside = not inside
            j = i
    return inside


def query_in_smd(layer: str, rings, where: str, out_fields: str) -> list[dict]:
    """Envelope prefilter on the server, exact polygon filter locally."""
    xmin, ymin, xmax, ymax = bbox(rings)
    feats = arcgis_query(layer, {
        "where": where,
        "outFields": out_fields,
        "geometry": f"{xmin},{ymin},{xmax},{ymax}",
        "geometryType": "esriGeometryEnvelope",
        "inSR": 4326,
        "spatialRel": "esriSpatialRelIntersects",
        "returnGeometry": "true",
    })
    kept = []
    for f in feats:
        g = f.get("geometry") or {}
        x, y = g.get("x"), g.get("y")
        if x is None or y is None:
            a = f.get("attributes", {})
            x, y = a.get("LONGITUDE"), a.get("LATITUDE")
        if x is None or y is None:
            continue
        if point_in_rings(float(x), float(y), rings):
            kept.append(f["attributes"])
    return kept


# =============================================================================
# Address formatting (privacy: round residential-type records to the block)
# =============================================================================

_KEEP_UPPER = {"NW", "NE", "SW", "SE", "DC"}


def nice_address(addr: str | None) -> str:
    if not addr:
        return ""
    addr = str(addr).split(",")[0]          # "1338 PARK RD NW, WASHINGTON, DC 20010" -> "1338 PARK RD NW"
    words = []
    for w in addr.strip().split():
        u = w.upper()
        if u in _KEEP_UPPER:
            words.append(u)
        elif u == "AND":
            words.append("&")
        elif re.fullmatch(r"\d+(ST|ND|RD|TH)", u):
            words.append(u[:-2] + u[-2:].lower())
        else:
            words.append(w.capitalize())
    return " ".join(words)


def to_block(addr: str | None) -> str:
    """'1342 KENYON ST NW' -> '1300 block of Kenyon St NW'. Intersections pass through."""
    a = nice_address(addr)
    # House number like 1342, 1342A, 1342-1344 — but not an ordinal street like "14th St".
    m = re.match(r"^(\d+)(?:[A-Za-z]|-\d+[A-Za-z]?)?\s+(.*)$", a)
    if not m:
        return a
    block = (int(m.group(1)) // 100) * 100
    return f"{block} block of {m.group(2)}"


# =============================================================================
# Sections
# =============================================================================

def strip_html(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", t.lower())[:80]


def contains_any(text: str, needles: list[str]) -> bool:
    t = text.lower()
    return any(n.lower() in t for n in needles)


# --- Story matching (collapses several outlets' coverage of the same event) ---------
_STOP = set("""a an and or of in on at to for from by with as is are be was were has have had after before near over
into amid about says said say new dc d c washington columbia heights neighborhood nw ne sw se local area residents
what how why where when who this that these those its it s via more update updates week day today his her their
they he she we you your our up out off still just street st avenue ave road rd place pl open opening opens
reopen reopens metro station""".split())
_SYN = {
    "killed": "fatal", "kill": "fatal", "kills": "fatal", "deadly": "fatal", "fatally": "fatal", "dies": "fatal",
    "died": "fatal", "dead": "fatal", "death": "fatal", "homicide": "fatal",
    "shooting": "shoot", "shot": "shoot", "shootings": "shoot", "gunfire": "shoot",
    "fire": "fire", "blaze": "fire", "crash": "crash", "collision": "crash",
}


def story_tokens(title: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", title.lower()):
        if w in _STOP:
            continue
        w = _SYN.get(w, w)
        if len(w) > 5 and w.endswith("ing"):
            w = w[:-3]
        elif len(w) > 4 and w.endswith("ed"):
            w = w[:-2]
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        w = _SYN.get(w, w)
        if w and w not in _STOP:
            out.add(w)
    return out


def same_story(a: set[str], b: set[str]) -> bool:
    shared = len(a & b)
    return shared >= 2 and shared / max(1, min(len(a), len(b))) >= 0.5


def _domain(url: str) -> str:
    m = re.match(r"https?://([^/]+)", url or "")
    return m.group(1).lower().removeprefix("www.") if m else ""


def foreign_domain(url: str, ncfg: dict) -> bool:
    """Country-code domains (.id, .in, .uk, .ai…) are almost always content farms reposting wire copy."""
    dom = _domain(url)
    tld = dom.rsplit(".", 1)[-1] if "." in dom else ""
    return len(tld) == 2 and tld not in ncfg.get("allowed_two_letter_domains", ["us"])


def is_blocked(source: str, source_url: str, link: str, ncfg: dict) -> bool:
    if foreign_domain(source_url, ncfg) or (not source_url and foreign_domain(link, ncfg)):
        return True
    if re.search(r"\.(id|in|ph|ng|pk|bd|my|vn|ru|cn)$", (source or "").strip().lower()):
        return True                                            # outlet names like "SuaraGarut.ID"
    name = (source or "").strip().lower()
    for b in ncfg.get("block_sources", []):
        b = b.lower()
        if name == b or name.startswith(b + " "):
            return True
    for d in ncfg.get("block_domains", []):
        for u in (source_url, link):
            dom = _domain(u)
            if dom == d or dom.endswith("." + d):
                return True
    return False


def build_news(cfg: dict) -> list[dict]:
    ncfg = cfg["news"]
    cutoff = NOW - timedelta(days=ncfg["max_age_days"])
    title_skip = [re.compile(p, re.I) for p in ncfg.get("exclude_title_patterns", [])]
    feeds: list[dict] = []
    for q in ncfg["google_news_queries"]:
        url = ("https://news.google.com/rss/search?q="
               + quote_plus(f"{q} when:{ncfg['max_age_days']}d")
               + "&hl=en-US&gl=US&ceid=US:en")
        feeds.append({"name": "Google News", "url": url, "google": True})
    feeds.extend(ncfg["direct_feeds"])

    items, seen, errors = [], set(), []
    for feed in feeds:
        try:
            parsed = feedparser.parse(http_get(feed["url"], kind="bytes"))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{feed['name']}: {e}")
            continue
        for e in parsed.entries:
            title = strip_html(e.get("title", ""))
            link = e.get("link", "")
            if not title or not link:
                continue
            source, source_url = feed["name"], ""
            if feed.get("google"):
                src = e.get("source") or {}
                source = src.get("title") or source
                source_url = src.get("href", "")
                suffix = f" - {source}"
                if title.endswith(suffix):
                    title = title[: -len(suffix)]
            if is_blocked(source, source_url, link, ncfg):
                continue
            if any(p.search(title) for p in title_skip):
                continue
            body = " ".join([
                title,
                strip_html(e.get("summary", "")),
                " ".join(strip_html(c.get("value", "")) for c in e.get("content", []) or []),
            ])
            if contains_any(body, ncfg["exclude_if_mentions"]):
                continue
            if not feed.get("google") and not feed.get("skip_keyword_filter"):
                if not contains_any(body, ncfg["must_mention"]):
                    continue
            if feed.get("google") and ncfg.get("google_must_mention_in_headline", True):
                # Google matched the words somewhere on the page; keep only stories that are about the neighborhood
                if not contains_any(body, ncfg["must_mention"] + ncfg.get("smd_keywords", [])):
                    continue
            pp = e.get("published_parsed") or e.get("updated_parsed")
            published = datetime(*pp[:6], tzinfo=timezone.utc) if pp else None
            if published and published < cutoff:
                continue
            key = norm_title(title)
            if key in seen:
                continue
            seen.add(key)
            items.append({
                "title": title,
                "url": link,
                "source": source,
                "published": published.isoformat() if published else None,
                "smd_match": contains_any(body, ncfg["smd_keywords"]),
                "_tokens": story_tokens(title),
                "_when": published or NOW,
            })
    if errors and not items:
        raise RuntimeError("; ".join(errors))
    if errors:
        print("  news warnings:", "; ".join(errors), file=sys.stderr)

    # Collapse repeat coverage: earliest report leads, the rest are listed as "also covered by".
    window = timedelta(days=ncfg.get("same_story_window_days", 3))
    stories: list[dict] = []
    for it in sorted(items, key=lambda i: i["_when"]):
        match = next((s for s in stories
                      if abs(it["_when"] - s["_when"]) <= window and same_story(it["_tokens"], s["_tokens"])), None)
        if match:
            if it["source"] != match["source"] and it["source"] not in [x["source"] for x in match["also"]]:
                match["also"].append({"source": it["source"], "url": it["url"]})
            match["smd_match"] = match["smd_match"] or it["smd_match"]
            match["_tokens"] |= it["_tokens"]
        else:
            stories.append({**it, "also": []})
    stories.sort(key=lambda i: i["published"] or "", reverse=True)
    for s_ in stories:
        s_.pop("_tokens", None)
        s_.pop("_when", None)
    return stories[: ncfg["max_items"]]


def permit_layers(years: list[int]) -> list[str]:
    """DC publishes one 'Building Permits - YYYY' layer per year; find the ones we need by name."""
    info = http_get(PERMIT_SERVICE, {"f": "json"})
    by_name = {l.get("name", "").strip(): l["id"] for l in info.get("layers", [])}
    urls = [f"{PERMIT_SERVICE}/{by_name[f'Building Permits - {y}']}" for y in years
            if f"Building Permits - {y}" in by_name]
    if not urls:
        raise RuntimeError(f"No permit layers found for {years}")
    return urls


def build_permits(cfg: dict, smd_id: str) -> list[dict]:
    pcfg = cfg["permits"]
    start = NOW - timedelta(days=pcfg["max_age_days"])
    types = [t.upper() for t in pcfg.get("include_types", [])]
    skip = {t.upper() for t in pcfg.get("exclude_subtypes", [])}
    where = f"SMD='{smd_id}' AND ISSUE_DATE >= {ts(start)}"
    if types:
        where += " AND PERMIT_TYPE_NAME IN (" + ",".join(f"'{t}'" for t in types) + ")"
    rows = []
    for layer in permit_layers(list(range(start.year, NOW.year + 1))):
        rows += [f["attributes"] for f in arcgis_query(layer, {
            "where": where,
            "outFields": "PERMIT_ID,PERMIT_TYPE_NAME,PERMIT_SUBTYPE_NAME,FULL_ADDRESS,DESC_OF_WORK,ISSUE_DATE",
            "returnGeometry": "false",
        })]
    out, seen = [], set()
    for a in rows:
        sub = (a.get("PERMIT_SUBTYPE_NAME") or "").upper()
        if sub in skip:
            continue
        pid = a.get("PERMIT_ID")
        if pid in seen:
            continue
        seen.add(pid)
        desc = strip_html(a.get("DESC_OF_WORK") or "")
        if desc.isupper():
            desc = desc.capitalize()
        if len(desc) > 160:
            desc = desc[:157].rsplit(" ", 1)[0] + "…"
        out.append({
            "permit_id": pid,
            "kind": sub.title().replace(" And ", " and "),
            "address": nice_address(a.get("FULL_ADDRESS")),
            "description": desc,
            "issued": epoch_ms_to_iso(a.get("ISSUE_DATE")),
        })
    out.sort(key=lambda p: p["issued"] or "", reverse=True)
    return out[: pcfg["max_items"]]


def build_service_requests(cfg: dict, rings) -> dict:
    scfg = cfg["service_requests"]
    start = NOW - timedelta(days=scfg["window_days"])
    rows = query_in_smd(
        SR_LAYER, rings,
        where=f"ADDDATE >= {ts(start)}",
        out_fields="SERVICEREQUESTID,SERVICECODEDESCRIPTION,STREETADDRESS,ADDDATE,SERVICEDUEDATE,RESOLUTIONDATE,SERVICEORDERSTATUS,LATITUDE,LONGITUDE",
    )
    uniq = {}
    for a in rows:
        uniq[a.get("SERVICEREQUESTID") or id(a)] = a
    rows = list(uniq.values())

    def is_closed(a):
        return "CLOSE" in (a.get("SERVICEORDERSTATUS") or "").upper() or bool(a.get("RESOLUTIONDATE"))

    now_ms = NOW.timestamp() * 1000
    open_rows = [a for a in rows if not is_closed(a)]
    overdue = [a for a in open_rows if a.get("SERVICEDUEDATE") and a["SERVICEDUEDATE"] < now_ms]
    types = Counter((a.get("SERVICECODEDESCRIPTION") or "Other").strip().title() for a in rows)
    recent = sorted(rows, key=lambda a: a.get("ADDDATE") or 0, reverse=True)[: scfg["recent_items"]]
    return {
        "window_days": scfg["window_days"],
        "total": len(rows),
        "open": len(open_rows),
        "overdue": len(overdue),
        "top_types": [{"type": t, "count": c} for t, c in types.most_common(scfg["top_types"])],
        "recent": [{
            "type": (a.get("SERVICECODEDESCRIPTION") or "Other").strip().title(),
            "location": to_block(a.get("STREETADDRESS")),
            "date": epoch_ms_to_iso(a.get("ADDDATE")),
            "status": "Closed" if is_closed(a) else "Open",
        } for a in recent],
    }


# =============================================================================
# Main
# =============================================================================

def main() -> int:
    global FIXTURES
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixtures", help="Read sample responses from this folder instead of the network")
    ap.add_argument("--out", default=str(OUTPUT_PATH))
    args = ap.parse_args()
    if args.fixtures:
        FIXTURES = Path(args.fixtures).resolve()

    try:
        cfg = json.loads(CONFIG_PATH.read_text())
    except FileNotFoundError:
        print("::error title=config.json missing::Upload config.json to the top level of the repository.")
        return 1
    except json.JSONDecodeError as e:
        print(f"::error title=config.json has a typo::{e}. Check commas and quotation marks near that line.")
        return 1
    out_path = Path(args.out)
    previous = {}
    if out_path.exists():
        try:
            previous = json.loads(out_path.read_text())
        except Exception:  # noqa: BLE001
            previous = {}

    result = {
        "generated_at": NOW.isoformat(),
        "smd_id": cfg["smd_id"],
        "neighborhood": cfg["neighborhood"],
        "status": {},
    }

    def run(section: str, fn, *fn_args):
        """Run one section; on failure keep the last good copy and mark it stale."""
        try:
            result[section] = fn(*fn_args)
            result["status"][section] = {"ok": True}
            print(f"  {section}: ok")
        except Exception as e:  # noqa: BLE001
            print(f"  {section}: FAILED — {e}", file=sys.stderr)
            print(f"::warning title={section} did not refresh::{str(e)[:500]}")
            fallback = previous.get(section)
            result[section] = fallback if fallback is not None else ([] if section != "service_requests" else None)
            result["status"][section] = {
                "ok": False,
                "stale_since": (previous.get("status", {}).get(section, {}).get("stale_since")
                                or previous.get("generated_at")),
            }

    print("Building news.json …")
    run("news", build_news, cfg)
    try:
        rings = get_smd_rings(cfg["smd_id"])
    except Exception as e:  # noqa: BLE001
        print(f"  SMD boundary: FAILED — {e}", file=sys.stderr)
        print(f"::warning title=SMD boundary lookup failed::{str(e)[:500]}")
        rings = None
    if rings is None:
        run("service_requests", lambda *_: (_ for _ in ()).throw(RuntimeError("no SMD boundary")))
    else:
        run("service_requests", build_service_requests, cfg, rings)
    run("permits", build_permits, cfg, cfg["smd_id"])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"Wrote {out_path}")
    # Fail the CI run only if *everything* failed, so one flaky source doesn't block updates.
    if not any(s["ok"] for s in result["status"].values()):
        print("::error title=Every source failed::See the warnings above for each source's reason.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

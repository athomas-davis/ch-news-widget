#!/usr/bin/env python3
"""
Today in Columbia Heights: live city status builder.

Reads the public newsroom feeds of DPW, the Mayor and DC Public Schools, picks out
dated service changes (schools, trash, parking, street sweeping, leaf collection,
libraries, recreation centers, DMV, benefits centers, snow emergencies, heat and
cold alerts) and writes docs/status.json, which the Squarespace block reads.

It is deliberately cautious: a change is used only when the notice states both the
change and the date. Anything unclear is skipped and the block shows the calendar.

Run locally:   python build_status.py
Tests:         python tests/test_status.py
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import feedparser
import requests

OUTPUT_PATH = Path(__file__).resolve().parent / "docs" / "status.json"
EASTERN = ZoneInfo("America/New_York")
USER_AGENT = "ColumbiaHeightsStatus/1.0 (+https://www.anthonythomasdavisanc.com)"
FEEDS = {
    "DPW": "https://dpw.dc.gov/node/*/newsroom",
    "Mayor": "https://mayor.dc.gov/node/*/newsroom",
    "DCPS": "https://dcps.dc.gov/node/*/newsroom",
}
REQUIRED = {"DPW", "Mayor"}          # DCPS closings also appear in the Mayor's feed
LOOKBACK_DAYS = 14
HEARTBEAT = timedelta(hours=3)       # re-save an unchanged file this often, so the block can show a recent check

MONTHS = {m: i for i, m in enumerate(
    "january february march april may june july august september october november december".split(), 1)}
WEEKDAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_M = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
DATE_RE = re.compile(rf"\b({_M})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(20\d\d))?", re.I)
DAY_RE = re.compile(r"\b(" + "|".join(WEEKDAYS) + r")\b(?!,?\s+" + _M + r")", re.I)
RESUME_RE = re.compile(r"\b(?:and|but|;|,)?\s*(?:will\s+)?(?:re-?open|resum|return|re-?start)\w*", re.I)


# --- text and dates -----------------------------------------------------------

def clean(raw: str) -> str:
    raw = re.sub(r"(?i)</(p|div|li|h\d|tr)>|<br\s*/?>", "\n", html.unescape(raw or ""))
    text = html.unescape(re.sub(r"<[^>]+>", "", raw)).replace("\xa0", " ").replace("\u2019", "'")
    # City notices are often pasted from Word and carry invisible spaces that break matching.
    text = re.sub(r"[\u200b-\u200d\u2060\ufeff\u00ad]", "", text)
    return re.sub(r"[^\S\n]+", " ", text)


def sentences(text: str) -> list[str]:
    text = re.sub(r"\b([ap])\.m\.", r"\1m", text, flags=re.I)
    text = re.sub(r"\b(Mt|St|Dr|Jr)\. ", r"\1 ", text)
    return [s.strip() for s in re.split(r"\n+|(?<=[.!?])\s+(?=[A-Z\"\u201c])", text) if s.strip()]


def _month(word: str) -> int:
    return next(i for m, i in MONTHS.items() if m.startswith(word.lower()[:3]))


def find_dates(text: str, posted: date) -> list[tuple[int, date]]:
    """Every date named in the text with its position. A missing year means the one nearest the posting date."""
    found = []
    for m in DATE_RE.finditer(text):
        try:
            years = [int(m[3])] if m[3] else [posted.year - 1, posted.year, posted.year + 1]
            found.append((m.start(), min((date(y, _month(m[1]), int(m[2])) for y in years),
                                         key=lambda d: abs((d - posted).days))))
        except ValueError:
            continue
    for m in DAY_RE.finditer(text):       # "On Tuesday" with no date: the next one on or after posting
        found.append((m.start(), posted + timedelta(days=(WEEKDAYS.index(m[1].lower()) - posted.weekday()) % 7)))
    return sorted(found)


def days_named(text: str, posted: date) -> list[date]:
    """Dates a statement covers, expanding 'from X through Y'."""
    found = find_dates(text, posted)
    days = [d for _, d in found]
    for (p1, d1), (p2, d2) in zip(found, found[1:]):
        if re.search(r"\b(through|thru|until|to)\b|[\u2013\u2014-]", text[p1:p2]) and d1 < d2 <= d1 + timedelta(days=31):
            days += [d1 + timedelta(days=i) for i in range((d2 - d1).days + 1)]
    return sorted(set(days))


CLOSED = re.compile(r"\b(?:will be|is|are|will remain|remain|remains) closed\b|\bwill close\b", re.I)
# row: (which sentences, what the block should say)
OFFICES = {
    "library": (re.compile(r"\bDC Public Library\b|\bDCPL\b", re.I), "DC Public Library locations are closed."),
    "rec": (re.compile(r"\brecreation centers\b", re.I), "Indoor recreation centers and pools are closed."),
    "dmv": (re.compile(r"\ball\b[^.]*(?:Motor Vehicles|\bDMV\b)", re.I), "All DMV locations are closed. Many services are online."),
    "benefits": (re.compile(r"Economic Security Administration", re.I), "Benefits centers are closed. District Direct is open online."),
}
LIBRARY_OPEN = re.compile(r"open from ([\d:]+ ?[ap]m) to ([\d:]+ ?[ap]m)[^.]*\bM(?:t|ount) Pleasant", re.I)
ALERT = re.compile(r"\b(Extreme )?(Heat|Cold) Alert\b", re.I)
ALERT_ON = re.compile(r"\bactivat\w+|\bin effect\b", re.I)
ALERT_TALK = re.compile(r"\bis triggered\b|\bissues?\b|\bare shared\b|^\s*(?:when|if|during|instead)\b|\bno longer\b|\bended\b|\blifted\b", re.I)


def read_alerts(line: str, posted: date) -> dict[date, str]:
    """'an Extreme Heat Alert for July 15 and 16, and a Heat Alert on July 17' -> a label for each day."""
    found = list(ALERT.finditer(line))
    if not found or not ALERT_ON.search(line) or ALERT_TALK.search(line):
        return {}
    out: dict[date, str] = {}
    for i, m in enumerate(found):
        part = line[m.start(): found[i + 1].start() if i + 1 < len(found) else len(line)]
        part = re.sub(r"\b(?:today|tonight)\b", f"{posted:%B} {posted.day}", part, flags=re.I)
        nxt = posted + timedelta(days=1)
        part = re.sub(r"\btomorrow\b", f"{nxt:%B} {nxt.day}", part, flags=re.I)
        days = days_named(part, posted) or [posted]
        label = ("Extreme " if m[1] else "") + m[2].title() + " Alert"
        for d in days:
            if posted <= d <= posted + timedelta(days=8) and not out.get(d, "").startswith("Extreme"):
                out[d] = label
    return out


# --- reading one notice -------------------------------------------------------

SCHOOL = re.compile(r"\bDC Public Schools\b|\bDCPS\b", re.I)
OTHER_SCHOOL = re.compile(r"charter", re.I)
TRASH = re.compile(r"\b(trash|sanitation services|sanitation collection)\b", re.I)
NOT_TRASH = re.compile(r"\bbulk\b|transfer station|greenery|holiday tree", re.I)
STOPPED = re.compile(r"\bsuspend\w*|\bcancel\w*|\bwill not (?:collect|be collected|pick)|\bno (?:household )?trash|\bnot be (?:any )?collect", re.I)
SNOW_ON = re.compile(r"snow emergency\s+(?:remains?|is|will|has been|goes|takes|begins|continues)\b(?!\s+(?:not|end|be lifted|lifted|over))"
                     r"|\b(?:declar|activat)\w+\s+(?:a|the|an?)?\s*(?:district\s+|citywide\s+)?snow emergency", re.I)
SNOW_OFF = re.compile(r"\b(?:lift|end|deactivat|terminat)\w*\b[^.]*snow emergency|snow emergency[^.]*\b(?:lifted|has ended|ended|is over|deactivated)\b", re.I)
HYPOTHETICAL = re.compile(r"^\s*(?:while|if|when|whenever|during|once|should|in the event)\b|\b(?:if|when|whenever|once)\s+(?:a|the)\s+snow emergency|\b(?:would|could|might|may be)\s+(?:be\s+)?(?:declar|activat|clos)", re.I)


def read_notice(title: str, body: str, posted: date) -> dict:
    """Return {date: {row: [status, explanation]}} plus snow start/stop dates."""
    out: dict = {}
    snow_on: set[date] = set()
    snow_off: date | None = None
    alerts: dict[date, str] = {}
    lines = sentences(body)
    default = days_named(title, posted)
    modified = bool(re.search(r"modified (district )?(government )?(holiday )?(service|schedule|posture)", title, re.I))
    if not default and modified:
        # "Modified District Government Services for X": the opening sentence names the day.
        # The live feed puts headline, date and author lines first, so look a little way down.
        for s in lines[:20]:
            if re.search(r"\bobserve", s, re.I) and find_dates(s, posted):
                default = [find_dates(s, posted)[0][1]]
                break

    def put(days, row, status, why, weak=False):
        for d in days:
            slot = out.setdefault(d, {})
            if not (weak and row in slot):
                slot[row] = [status, why]

    def school(text):
        if not SCHOOL.search(text) or OTHER_SCHOOL.search(text) or HYPOTHETICAL.search(text):
            return
        t = RESUME_RE.split(text)[0] if re.search(r"\bclos", text, re.I) else text
        days = days_named(t, posted) or default
        if re.search(r"two[\s-]*hour(?:s)?\s+(?:delay|late)|\b2[\s-]*hour\s+delay", t, re.I):
            put(days, "schools", "Two-hour delay", "Schools open two hours late.")
        elif re.search(r"dismiss\w*\s+(?:\w+\s+){0,3}early|early dismissal", t, re.I):
            put(days, "schools", "Early dismissal", "Schools let out early. Check with your school for the time.")
        elif re.search(r"\b(?:virtual|remote|distance)\s+(?:learning|instruction)|\bvirtual day", t, re.I):
            put(days, "schools", "Virtual", "Classes are online.")
        elif re.search(r"\bclosed\b|\bwill close\b|\bto close\b|\bclosing\b|\bclosure\b", t, re.I) and not re.search(r"\bnot (?:be )?clos", t, re.I):
            put(days, "schools", "Closed", "School buildings are closed.")

    # Headlines often cover two agencies: read only the part about schools.
    for part in re.split(r";|,?\s+(?:and\s+)?(?=DC Government\b|District Government\b)", title):
        if SCHOOL.search(part):
            school(part if find_dates(part, posted) else title)

    for s in lines:
        school(s)
        main = RESUME_RE.split(s)[0]
        if TRASH.search(s) and not NOT_TRASH.search(s) and not HYPOTHETICAL.search(s):
            if STOPPED.search(main):
                put(days_named(re.split(r"\band residents\b", main)[0], posted) or default, "trash", "Suspended", "No pickup today.")
            elif re.search(r"one[\s-]day (?:slide|delay|late)", s, re.I):
                put(find_dates(s, posted) and [find_dates(s, posted)[0][1]] or default, "trash", "One day late", "Pickups are running a day behind.")
            if re.search(r"delays? throughout the week", s, re.I):
                for d in (days_named(s, posted) or default)[:1]:
                    later = [d + timedelta(days=i) for i in range(1, max(1, 6 - d.weekday()))]
                    put(later, "trash", "Delays possible", "The city says pickups may run late this week.", weak=True)
        if re.search(r"parking enforcement", s, re.I) and STOPPED.search(main) and not HYPOTHETICAL.search(s):
            snowy = re.search(r"except[^.]*snow emergency", s, re.I)
            put(days_named(main, posted) or default, "parking", "Suspended",
                "Suspended, except on snow emergency routes." if snowy else "Never block a hydrant, crosswalk or driveway.")
        if re.search(r"street sweeping", s, re.I) and STOPPED.search(main) and not HYPOTHETICAL.search(s):
            put(days_named(main, posted) or default, "sweep", "Suspended", "No street sweeping today.")

        if re.search(r"leaf collection", s, re.I) and STOPPED.search(main) and not HYPOTHETICAL.search(s):
            put(days_named(main, posted) or default, "leaf", "Suspended", "No leaf collection today.")
        for row, (who, why) in OFFICES.items():
            if who.search(main) and CLOSED.search(main) and not HYPOTHETICAL.search(s):
                put(days_named(main, posted) or default, row, "Closed", why)
        for d, label in read_alerts(s, posted).items():
            if not alerts.get(d, "").startswith("Extreme"):
                alerts[d] = label
    # On some holidays one library per ward opens. That beats a general "libraries are closed".
    for s in lines:
        m = LIBRARY_OPEN.search(s)
        if m:
            put(find_dates(s, posted) and days_named(s, posted) or default, "library", "Holiday hours",
                f"Mt. Pleasant Library is open {m[1]} to {m[2]}.")

    for s in [title] + lines:
        if "snow emergency" not in s.lower() or HYPOTHETICAL.search(s):
            continue
        days = [d for _, d in find_dates(s, posted)]
        if SNOW_OFF.search(s):
            # Ending later on a named day still counts for that day's morning.
            snow_off = min(days) + timedelta(days=1) if days and min(days) > posted else posted
        elif SNOW_ON.search(s):
            if re.search(r"\b(?:through|until)\b", s, re.I) and days:
                start, end = (min(days) if len(set(days)) > 1 else posted), max(days)
            elif days:
                start = end = min(days)
            else:
                start = end = posted
            if (end - start).days <= 10:
                snow_on |= {start + timedelta(days=i) for i in range((end - start).days + 1)}

    notice_days = set(default) if (modified or out or snow_on) else set()
    return {"days": out, "snow_on": snow_on, "snow_off": snow_off, "alerts": alerts, "notice_days": notice_days}


# --- all notices together -----------------------------------------------------

def build(entries: list[dict], today: date) -> dict:
    """entries: {title, body, url, posted: date}. Later notices replace earlier ones."""
    days: dict[str, dict] = {}
    for e in sorted(entries, key=lambda x: x["posted"]):
        if not (today - timedelta(days=LOOKBACK_DAYS) <= e["posted"] <= today + timedelta(days=1)):
            continue
        r = read_notice(e["title"], clean(e["body"]), e["posted"])
        for d, rows in r["days"].items():
            for row, (status, why) in rows.items():
                days.setdefault(d.isoformat(), {})[row] = {"status": status, "why": why, "url": e["url"]}
        for d, label in r["alerts"].items():
            days.setdefault(d.isoformat(), {})["alert"] = {"text": label, "url": e["url"]}
        for d in r["snow_on"]:
            days.setdefault(d.isoformat(), {})["snow"] = {"url": e["url"]}
        if r["snow_off"]:
            for k in list(days):
                if k >= r["snow_off"].isoformat():
                    days[k].pop("snow", None)
        for d in r["notice_days"]:
            days.setdefault(d.isoformat(), {})["notice"] = {"text": re.sub(r"\s+", " ", e["title"]).strip(), "url": e["url"]}
    return {k: v for k, v in sorted(days.items()) if v and k >= today.isoformat()}


def fetch(url: str) -> list[dict]:
    for attempt in range(3):
        try:
            r = requests.get(url, timeout=30, headers={"User-Agent": USER_AGENT})
            r.raise_for_status()
            feed = feedparser.parse(r.content)
            if not feed.entries:
                raise ValueError("the feed was empty")
            break
        except Exception:
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))
    out = []
    for e in feed.entries:
        if e.get("published_parsed"):
            posted = datetime(*e.published_parsed[:6], tzinfo=timezone.utc).astimezone(EASTERN).date()
            link = e.get("link", "")
            if link.startswith("https://") and ".dc.gov/" in link:
                out.append({"title": clean(e.get("title", "")).strip(), "body": e.get("summary", ""), "url": link, "posted": posted})
    return out


def metro(key: str) -> dict:
    """Green Line delays and elevator or escalator outages at Columbia Heights (station E04). Needs a free WMATA key."""
    def get(path, **params):
        r = requests.get(f"https://api.wmata.com/Incidents.svc/json/{path}", params=params, timeout=30, headers={"api_key": key})
        r.raise_for_status()
        return r.json()
    delays = [i for i in get("Incidents").get("Incidents", []) if re.search(r"\bGR\b", i.get("LinesAffected") or "")]
    units = Counter(str(u.get("UnitType", "")).lower() for u in get("ElevatorIncidents", StationCode="E04").get("ElevatorIncidents", []))
    out = [f"{n} {k}{'s' if n > 1 else ''} out at Columbia Heights" for k, n in sorted(units.items()) if k in ("elevator", "escalator")]
    if delays:
        return {"status": "Green Line alert", "why": "; ".join(["Delays or changes on the Green Line"] + out) + "."}
    if out:
        return {"status": "Elevator out" if units["elevator"] else "Escalator out", "why": "; ".join(out) + "."}
    return {"status": "No alerts", "why": "No Green Line alerts or outages at Columbia Heights station.", "ok": True}


# --- leaf collection, block by block -------------------------------------------

GIS = "https://maps2.dcgis.dc.gov/dcgis/rest/services"
SMD_LAYER = f"{GIS}/DCGIS_DATA/Administrative_Other_Boundaries/MapServer/55/query"
LEAF_LAYER = f"{GIS}/DPW/leafCollection2011Site/FeatureServer/0/query"   # the layer behind DPW's public Leaf Tracker
LEAF_PAGE = "https://dpw.dc.gov/leaf"
SMD = "1A06"
_WHEN = rf"((?:{'|'.join(WEEKDAYS)}),?\s+)?({_M}\.?\s+\d{{1,2}}(?:,?\s+20\d\d)?)"
PASS_STARTS = [
    re.compile(rf"\b(first|second) pass\b[^.!]{{0,40}}\bSection ([A-D])\b[^.!]{{0,40}}?\b(?:begins?|starts?)\s+(?:on\s+)?{_WHEN}", re.I),
    re.compile(rf"\bSection ([A-D])(?:'s)?\s+(first|second) pass\s+(?:will\s+)?(?:begins?|starts?)\s+(?:on\s+)?{_WHEN}", re.I),
]


def season_start(today: date) -> date:
    return date(today.year if today.month >= 8 else today.year - 1, 8, 1)


def leaf_starts(text: str, today: date) -> dict:
    """'The second pass for leaf collection in Section A will begin Monday, December 28' -> {'A2': '2026-12-28'}"""
    out = {}
    for i, rx in enumerate(PASS_STARTS):
        for m in rx.finditer(text):
            which, section = (m[1], m[2]) if i == 0 else (m[2], m[1])
            found = find_dates(m[4], today)
            if found and found[0][1] >= season_start(today):
                out[section.upper() + ("1" if which.lower() == "first" else "2")] = found[0][1].isoformat()
    return out


def leaf_summary(blocks: list[dict], today: date) -> dict:
    """Count finished blocks in the section that covers most of the district, and name any blocks in another one."""
    groups: dict[str, list] = {}
    for b in blocks:
        a = {k.lower(): v for k, v in b.items()}
        section = str(a.get("route_num") or "")[-1:].upper()
        if section in "ABCD" and section:
            groups.setdefault(section, []).append(a)
    if not groups:
        raise ValueError("no blocks came back")
    main_section = max(groups, key=lambda s: len(groups[s]))
    begin = season_start(today)

    def tally(rows, n):
        days = []
        for a in rows:
            ms = a.get(f"comdate{n}")
            when = datetime.fromtimestamp(ms / 1000, EASTERN).date() if ms else None
            # Ignore completions left over from an earlier season.
            if a.get("qa_streets" if n == 1 else "qa_streets_pass2") == "Completed" and when and when >= begin:
                days.append(when)
        return {"done": len(days), "total": len(rows), "last": max(days).isoformat() if days else None}

    def nice(name):
        m = re.match(r"(\d+) - \d+ BLOCK OF (.+?) (?:STREET|ROAD|AVENUE|PLACE)\b", str(name or ""))
        return f"{m[1]} block of {m[2].title()}" if m else ""
    return {"section": main_section, "first": tally(groups[main_section], 1), "second": tally(groups[main_section], 2),
            "others": [{"section": s, "blocks": sorted(filter(None, (nice(a.get("blockname")) for a in rows)))}
                       for s, rows in sorted(groups.items()) if s != main_section]}


def inside(point, rings) -> bool:
    x, y = point
    hit = False
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                hit = not hit
    return hit


def touches(paths, rings) -> bool:
    """True if at least a third of the block's length lies in the district, or along its boundary street."""
    pts = []
    for path in paths:
        for (x1, y1), (x2, y2) in zip(path, path[1:]):
            pts += [(x1 + (x2 - x1) * t / 10, y1 + (y2 - y1) * t / 10) for t in range(11)]
    near = 0.00012                       # about 35 feet: boundary lines run down the middle of streets
    ok = sum(any(inside((x + dx, y + dy), rings) for dx, dy in ((0, 0), (near, 0), (-near, 0), (0, near), (0, -near))) for x, y in pts)
    return bool(pts) and ok / len(pts) >= 1 / 3


def leaf(today: date) -> dict:
    def post(url, **data):
        for attempt in range(3):
            try:
                r = requests.post(url, data={"f": "json", **data}, timeout=60, headers={"User-Agent": USER_AGENT})
                r.raise_for_status()
                j = r.json()
                if "error" in j:
                    raise ValueError(j["error"].get("message", "map server error"))
                return j["features"]
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(4 * (attempt + 1))
    shape = post(SMD_LAYER, where=f"SMD_ID='{SMD}'", outFields="SMD_ID", returnGeometry="true", outSR="4326")[0]["geometry"]
    rows = post(LEAF_LAYER, where="1=1", geometry=json.dumps(shape), geometryType="esriGeometryPolygon", inSR="4326",
                # Without the shapes, this server returns only about half the blocks.
                spatialRel="esriSpatialRelIntersects", returnGeometry="true", outSR="4326",
                outFields="Route_Num,BLOCKNAME,QA_Streets,QA_Streets_Pass2,comdate1,comdate2")
    rows = [f for f in rows if touches((f.get("geometry") or {}).get("paths", []), shape["rings"])]
    if len(rows) < 10:
        raise ValueError(f"only {len(rows)} blocks came back")
    out = leaf_summary([f["attributes"] for f in rows], today)
    out["starts"] = {}
    try:
        r = requests.get(LEAF_PAGE, timeout=30, headers={"User-Agent": USER_AGENT})
        r.raise_for_status()
        out["starts"] = leaf_starts(re.sub(r"\s+", " ", clean(re.sub(r"(?s)<(script|style).*?</\1>", "", r.text))), today)
    except Exception as err:
        print(f"Leaf start dates: FAILED \u2014 {err}")
    return out


def main() -> int:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    today = now.astimezone(EASTERN).date()
    old = json.loads(OUTPUT_PATH.read_text()) if OUTPUT_PATH.exists() else {}
    entries, failed = [], []
    for name, url in FEEDS.items():
        try:
            got = fetch(url)
            entries += got
            print(f"{name}: ok, {len(got)} notices")
        except Exception as err:
            failed.append(name)
            print(f"{name}: FAILED \u2014 {err}")
    if REQUIRED <= set(failed):
        print("::error title=City feeds unreachable::Neither DPW nor the Mayor's feed loaded. The last good status.json was kept.")
        return 1
    days = build(entries, today)
    if REQUIRED & set(failed):           # keep what we knew from the feed that is down
        for k, v in old.get("days", {}).items():
            if k >= today.isoformat():
                days[k] = {**v, **days.get(k, {})}
        days = dict(sorted(days.items()))
    for k, v in days.items():
        print(k, json.dumps(v, ensure_ascii=False))
    train = None
    if os.environ.get("WMATA_KEY"):
        try:
            train = metro(os.environ["WMATA_KEY"])
            print("Metro: ok,", train["status"])
        except Exception as err:         # never print the error itself: it could echo request details
            print(f"Metro: FAILED ({type(err).__name__})")
    else:
        print("Metro: skipped, no WMATA_KEY secret yet")
    leaves = None
    if today.month >= 11 or today.month <= 3:
        try:
            leaves = leaf(today)
            if not leaves["starts"]:
                leaves["starts"] = (old.get("leaf") or {}).get("starts", {})
            print("Leaves: ok,", json.dumps(leaves))
        except Exception as err:
            leaves = old.get("leaf")
            print(f"Leaves: FAILED \u2014 {err}")
    if days == old.get("days") and leaves == old.get("leaf") and train == old.get("metro") and old.get("checked_at") and now - datetime.fromisoformat(old["checked_at"]) < HEARTBEAT:
        print("No changes.")
        return 0
    OUTPUT_PATH.write_text(json.dumps({"checked_at": now.isoformat(), "metro": train, "leaf": leaves, "days": days}, indent=1, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

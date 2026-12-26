#!/usr/bin/env python3
"""
Today in Columbia Heights: live city status builder.

Reads the public newsroom feeds of DPW, the Mayor and DC Public Schools, picks out
dated service changes (school closings, trash, parking, street sweeping, snow
emergencies) and writes docs/status.json, which the Squarespace block reads.

It is deliberately cautious: a change is used only when the notice states both the
change and the date. Anything unclear is skipped and the block shows the calendar.

Run locally:   python build_status.py
Tests:         python tests/test_status.py
"""
from __future__ import annotations

import html
import json
import re
import sys
import time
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
    return {"days": out, "snow_on": snow_on, "snow_off": snow_off, "notice_days": notice_days}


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
    if days == old.get("days") and old.get("checked_at") and now - datetime.fromisoformat(old["checked_at"]) < HEARTBEAT:
        print("No changes.")
        return 0
    OUTPUT_PATH.write_text(json.dumps({"checked_at": now.isoformat(), "days": days}, indent=1, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Generate synthetic fixtures for offline testing. All content is fake."""
import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

OUT = Path(__file__).parent / "fixtures"
OUT.mkdir(exist_ok=True)
now = datetime.now(timezone.utc)
ms = lambda d: int(d.timestamp() * 1000)

# A test square standing in for the SMD (NOT the real 1A06 boundary)
ring = [[-77.036, 38.927], [-77.028, 38.927], [-77.028, 38.934], [-77.036, 38.934], [-77.036, 38.927]]
(OUT / "smd.json").write_text(json.dumps({"features": [{"attributes": {"SMD_ID": "1A06"}, "geometry": {"rings": [ring]}}]}))

inside = {"x": -77.032, "y": 38.930}
outside = {"x": -77.020, "y": 38.930}  # in the envelope query result but outside the polygon

def feat(attrs, g):
    return {"attributes": attrs, "geometry": g}

sr = [
    feat({"SERVICEREQUESTID": "S1", "SERVICECODEDESCRIPTION": "BULK COLLECTION", "STREETADDRESS": "1342 KENYON ST NW",
          "ADDDATE": ms(now - timedelta(days=1)), "SERVICEDUEDATE": ms(now + timedelta(days=3)), "SERVICEORDERSTATUS": "OPEN"}, inside),
    feat({"SERVICEREQUESTID": "S2", "SERVICECODEDESCRIPTION": "BULK COLLECTION", "STREETADDRESS": "1310 KENYON ST NW",
          "ADDDATE": ms(now - timedelta(days=2)), "SERVICEDUEDATE": ms(now - timedelta(days=1)), "SERVICEORDERSTATUS": "OPEN"}, inside),
    feat({"SERVICEREQUESTID": "S3", "SERVICECODEDESCRIPTION": "PARKING ENFORCEMENT", "STREETADDRESS": "14TH ST NW AND PARK RD NW",
          "ADDDATE": ms(now - timedelta(days=3)), "RESOLUTIONDATE": ms(now - timedelta(days=2)), "SERVICEORDERSTATUS": "CLOSED"}, inside),
    feat({"SERVICEREQUESTID": "S4", "SERVICECODEDESCRIPTION": "POTHOLE", "STREETADDRESS": "999 OUTSIDE ST NW",
          "ADDDATE": ms(now - timedelta(days=1)), "SERVICEORDERSTATUS": "OPEN"}, outside),
]
(OUT / "sr.json").write_text(json.dumps({"features": sr}))

permits = [
    feat({"PERMIT_ID": "B1", "PERMIT_SUBTYPE_NAME": "TENANT LAYOUT", "FULL_ADDRESS": "3100 14TH ST NW",
          "DESC_OF_WORK": "Sample: interior fit-out for retail tenant", "ISSUE_DATE": ms(now - timedelta(days=4))}, inside),
    feat({"PERMIT_ID": "B2", "PERMIT_SUBTYPE_NAME": "ELECTRICAL - GENERAL", "FULL_ADDRESS": "1300 KENYON ST NW",
          "DESC_OF_WORK": "Sample: minor electrical (should be filtered out)", "ISSUE_DATE": ms(now - timedelta(days=2))}, inside),
    feat({"PERMIT_ID": "B3", "PERMIT_SUBTYPE_NAME": "RAZE", "FULL_ADDRESS": "999 OUTSIDE ST NW",
          "DESC_OF_WORK": "Sample: outside SMD (should be filtered out)", "ISSUE_DATE": ms(now - timedelta(days=2))}, outside),
]
(OUT / "permits.json").write_text(json.dumps({"features": permits}))

biz = [
    feat({"ENTITYNAME": "SAMPLE COFFEE LLC", "ENTITYTRADENAME": "SAMPLE COFFEE", "BUSINESSACTIVITY": "RESTAURANT",
          "PREMISEADDRESS": "3101 14TH ST NW", "INITIALISSUEDATE": ms(now - timedelta(days=10))}, inside),
    feat({"ENTITYNAME": "SAMPLE COFFEE LLC", "ENTITYTRADENAME": "SAMPLE COFFEE", "BUSINESSACTIVITY": "PUBLIC HEALTH FOOD ESTABLISHMENT",
          "PREMISEADDRESS": "3101 14TH ST NW", "INITIALISSUEDATE": ms(now - timedelta(days=10))}, inside),
]
(OUT / "business.json").write_text(json.dumps({"features": biz}))

def rss(title, items):
    body = "".join(
        f"<item><title>{t}</title><link>{l}</link><pubDate>{format_datetime(d)}</pubDate>"
        f"<description>{desc}</description>{src}</item>"
        for t, l, d, desc, src in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>{title}</title>{body}</channel></rss>'

g = rss("Google News", [
    ("Sample: Civic Plaza programming announced - Example Daily", "https://example.com/a", now - timedelta(days=1), "x",
     '<source url="https://example.com">Example Daily</source>'),
    ("Sample: Columbia Heights, Minn. council votes - Twin Cities Example", "https://example.com/mn", now - timedelta(days=1),
     "Columbia Heights, Minn.", '<source url="https://example.com">Twin Cities Example</source>'),
    ("Sample: Old story - Example Daily", "https://example.com/old", now - timedelta(days=90), "x",
     '<source url="https://example.com">Example Daily</source>'),
])
(OUT / "google_news.xml").write_text(g)
(OUT / "popville.xml").write_text(rss("PoPville", [
    ("Sample: New bakery coming to Columbia Heights", "https://example.com/p1", now - timedelta(hours=5), "In Columbia Heights...", ""),
    ("Sample: Something in Navy Yard", "https://example.com/p2", now - timedelta(hours=6), "Not our neighborhood", ""),
    ("Sample: Civic Plaza programming announced", "https://example.com/dup", now - timedelta(days=1), "Columbia Heights dup of google item", ""),
]))
(OUT / "citypaper.xml").write_text(rss("City Paper", []))
(OUT / "anc1a.xml").write_text(rss("ANC 1A", []))
print("fixtures written to", OUT)

"""Offline tests for build_status.py, using wording from real DC notices plus made-up traps."""
import sys
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_status as b

def run(title, body, posted, today=None):
    return b.build([{"title": title, "body": body, "url": "https://mayor.dc.gov/x", "posted": posted}], today or posted)
def st(days, d, row): return days.get(d, {}).get(row, {}).get("status")

# Christmas 2026 (DPW)
x = run("Modified District Government Services for Christmas Day", """<p>(WASHINGTON, DC) – On Friday, December 25, District Government will observe the Christmas holiday.</p>
<p>The DC Department of Public Works (DPW) will not collect household trash, recycling, and food waste on Friday, December 25. Trash, recycling, and food waste collections will “slide” for the remainder of the week into Saturday. Leaf collection will be suspended on Friday, December 25 and resume on Saturday, December 26.</p>
<p>The Fort Totten Transfer Station will be closed on Friday. All services will resume on Saturday, December 26 for bulk trash and recycling.</p>
<p>All parking enforcement will be suspended on Friday, December 25. Parking enforcement will resume on Saturday, December 26.</p>
<p>DC Public Schools (DCPS) will be closed for students for Winter Break from Monday, December 21 through Friday, January 1, 2027. Schools will re-open on Monday, January 4, 2027.</p>
<p>DC Public Library (DCPL) locations will be closed on Thursday, December 24 and Friday, December 25.</p>""", date(2026,12,24))
assert st(x,"2026-12-25","trash")=="Suspended" and st(x,"2026-12-25","parking")=="Suspended"
assert st(x,"2026-12-26","trash") is None and st(x,"2026-12-26","parking") is None
assert st(x,"2027-01-01","schools")=="Closed" and "2027-01-04" not in x
assert "notice" in x["2026-12-25"] and "notice" not in x["2026-12-26"]

# January 26, 2026 (Mayor)
x = run("DC Government to Operate in Modified Posture on Monday, January 26", """<p>DC Public Schools (DCPS) students were already scheduled to be out of school for a professional development and records day. Guidance has been provided that DC public charter schools close for in-person operations on Monday, January 26.</p>
<p>There will be no trash, recycling, and food waste collection on Monday, January 26 and residents may experience delays throughout the week due to the amount of ice and snow in some alleys. Leaf collection remains suspended.</p>
<p>The snow emergency remains in effect through Tuesday, January 27 at 9:30 am. While the snow emergency is in effect, motorists may not park on snow emergency routes.</p>
<p>All parking enforcement will be suspended, except for Snow Emergency Route ticketing and towing.</p>""", date(2026,1,25))
assert st(x,"2026-01-26","trash")=="Suspended" and st(x,"2026-01-27","trash")=="Delays possible" and st(x,"2026-01-31","trash")=="Delays possible", x
assert "2026-02-01" not in x and st(x,"2026-01-26","schools") is None
assert st(x,"2026-01-26","parking")=="Suspended" and "snow" in x["2026-01-26"] and "snow" in x["2026-01-27"] and "snow" not in x["2026-01-28"]

# January 7, 2025 (Mayor): two agencies in one headline
x = run("DC Public Schools Closed on Tuesday, January 7, DC Government to Open at 10AM", """<p>This evening, Mayor Muriel Bowser announced that DC Public Schools will be closed on Tuesday, January 7. The District has received 6-8 inches of snow.</p>
<p>The snow emergency will remain in effect through Tuesday, January 7. DC Government will open at 10:00 a.m. on Tuesday, January 7.</p>
<p>On Tuesday, DPW will resume trash, recycling, and food waste collection on a one-day slide schedule; however, residents may experience delays due to the amount of ice and snow in some alleys.</p>""", date(2025,1,6))
assert st(x,"2025-01-07","schools")=="Closed" and st(x,"2025-01-07","trash")=="One day late" and "snow" in x["2025-01-07"], x
assert "2025-01-08" not in x

# Two-hour delays
x = run("DC Public Schools Will Open on Two-Hour Delay on Monday, February 23; DC Government to Open on Time", "", date(2026,2,22))
assert list(x)==["2026-02-23"] and st(x,"2026-02-23","schools")=="Two-hour delay"
x = run("DC Public Schools to Open with Two Hour Delay, DC Government to Open On Time", "<p>On Wednesday, March 15 DC Public Schools (DCPS) will open with a two hour delay, and DC Government will open on time.</p><p>On Wednesday, the Department of Public Works (DPW) will resume scheduled bulk trash pickup, but street sweeping will remain suspended.</p>", date(2017,3,14))
assert st(x,"2017-03-15","schools")=="Two-hour delay" and st(x,"2017-03-15","trash") is None, x

# Things that must NOT trigger anything
for t, body in [
    ("Winter Weather Update: District Government Prepares for Storms and Possible Light Snow", "<p>The District Snow Team will be on standby beginning late Thursday, December 24. The snow team will deploy a limited fleet.</p>"),
    ("Mayor Bowser to Deploy District Snow Team", "<p>If a snow emergency is declared on Thursday, December 24, cars on snow emergency routes will be towed. When a snow emergency is declared, move your car.</p>"),
    ("DC Public Schools Celebrates Enrollment Growth", "<p>DCPS closed the achievement gap in reading.</p>"),
    ("DC Public Charter Schools Closed on Thursday, December 24", ""),
    ("DPW Announces 2027 Holiday Greenery Collection", "<p>Greenery left with trash on Thursday, December 24 will not be collected.</p>"),
    ("Street Sweeping Resumes Monday, March 2", "<p>Residential street sweeping will resume Monday, March 2.</p>"),
]:
    x = run(t, body, date(2026,12,23)); assert x=={}, (t, x)

# A later notice ends the snow emergency
x = b.build([{"title":"Snow Emergency","body":"<p>Mayor Bowser declared a snow emergency beginning Monday, January 25 through Wednesday, January 27.</p>","url":"https://mayor.dc.gov/a","posted":date(2026,1,24)},
             {"title":"Update","body":"<p>The snow emergency has been lifted.</p>","url":"https://mayor.dc.gov/b","posted":date(2026,1,26)}], date(2026,1,26))
assert x=={}, x
x = run("Update","<p>The snow emergency will be lifted on Tuesday, January 27 at 9:30 am.</p>",date(2026,1,26))
assert x=={}, x
# The live feed repeats the headline, date and author above the text
x = run("Modified District Government Services for Christmas Day", "<span>Modified District Government Services for Christmas Day</span><div><time>Thursday, Dec 24, 2026</time></div><span>staff.name</span><div><time>Thu, 12/24/2026 - 9:29am</time></div><div>Subtitle</div><p>(WASHINGTON, DC) – On Friday, December 25, District Government will observe the Christmas holiday.</p><p>All parking enforcement will be suspended.</p>", date(2026,12,24))
assert "notice" in x["2026-12-25"] and st(x,"2026-12-25","parking")=="Suspended" and "2026-12-24" not in x, x
# Invisible spaces pasted from Word (seen in the real Christmas 2026 feed)
t = b.clean("Modified\u202fDistrict Government Services for Christmas Day")
x = run(t, "<p>On\u202fFriday,\u00a0December\u202f25, District Government will&nbsp;observe the holiday.</p><p>The snow\u202femergency remains in effect through Friday, December\u202f25.</p>", date(2026,12,24))
assert "notice" in x["2026-12-25"] and "snow" in x["2026-12-25"], x
# Offices, libraries and leaf collection (Christmas 2026 wording)
x = run("Modified District Government Services for Christmas Day", """<p>On Friday, December 25, District Government will observe the Christmas holiday.</p>
<p>Leaf collection will be suspended on Friday, December 25 and resume on Saturday, December 26.</p>
<p>DC Public Library (DCPL) locations will be closed on Thursday, December 24 and Friday, December 25. The Library will be available online at dclibrary.org.</p>
<p>DPR recreation centers, community centers, aquatic centers, and offices will be closed on Friday, December 25. DPR facilities will resume normal hours on Saturday, December 26.</p>
<p>The Department of Human Services Economic Security Administration Service Centers will be closed on Friday, December 25.</p>
<p>All Department of Motor Vehicles (DMV) locations will be closed on Friday, December 25.</p>""", date(2026,12,24))
assert st(x,"2026-12-24","library")=="Closed" and all(st(x,"2026-12-25",k)=="Closed" for k in ("library","rec","dmv","benefits")) and st(x,"2026-12-25","leaf")=="Suspended", x
assert "2026-12-26" not in x and "rec" not in x["2026-12-24"], x
# Emancipation Day: one library per ward opens; one DMV office's flood closure is not a citywide closure
x = run("Modified District Government Services for DC Emancipation Day", """<p>On Thursday, April 16, District government will observe the DC Emancipation Day holiday.</p>
<p>DC Public Library (DCPL)</p><p>The following locations will open from 9 am to 5 pm: Mt. Pleasant Library, Southwest Library and Anacostia Library.</p><p>All other DC Public Library locations will be closed.</p>
<p>Due to flooding impacts, the Georgetown DMV Service Center will remain closed to the public until further notice.</p>""", date(2026,4,14))
assert st(x,"2026-04-16","library")=="Holiday hours" and "9 am to 5 pm" in x["2026-04-16"]["library"]["why"] and st(x,"2026-04-16","dmv") is None, x
# Heat and cold alerts
al = lambda x: {k: v["alert"]["text"] for k, v in x.items() if "alert" in v}
x = run("Mayor Bowser Activates Extreme Heat Alert","<p>Mayor Bowser has activated an Extreme Heat Alert for Wednesday, July 15 and Thursday, July 16, and a Heat Alert on Friday, July 17 and Saturday, July 18.</p><p>An Extreme Heat Alert is triggered when the National Weather Service forecasts a heat index of 105 degrees.</p>",date(2026,7,15))
assert al(x)=={"2026-07-15":"Extreme Heat Alert","2026-07-16":"Extreme Heat Alert","2026-07-17":"Heat Alert","2026-07-18":"Heat Alert"}, x
x = run("First Cold Alert","<p>HSEMA will activate a Cold Alert from 7 pm on Friday, November 13, until 9 am on Saturday, November 14.</p>",date(2026,11,13))
assert al(x)=={"2026-11-13":"Cold Alert","2026-11-14":"Cold Alert"}, x
x = run("Update","<p>A Cold Alert is currently in effect until 7 pm tonight, and an Extreme Cold Alert will be in effect from 7 pm tonight until 7 am tomorrow.</p>",date(2026,2,22))
assert al(x)=={"2026-02-22":"Extreme Cold Alert","2026-02-23":"Extreme Cold Alert"}, x
assert al(run("Season starts","<p>When temperatures drop, HSEMA will issue a Cold Alert.</p><p>Cold Alerts and Extreme Cold Alerts are shared through AlertDC.</p>",date(2026,11,1)))=={}
# Metro (made-up responses)
class R:
    def __init__(s,j): s.j=j
    def raise_for_status(s): pass
    def json(s): return s.j
def fake(inc,elev):
    b.requests.get=lambda u,**k: R({"ElevatorIncidents":elev} if "Elevator" in u else {"Incidents":inc})
real=b.requests.get
fake([{"LinesAffected":"RD;"}],[]); assert b.metro("x")["status"]=="No alerts"
fake([{"LinesAffected":"GR; YL;"}],[{"UnitType":"ELEVATOR"}]); m=b.metro("x"); assert m["status"]=="Green Line alert" and "1 elevator out" in m["why"], m
fake([],[{"UnitType":"ELEVATOR"},{"UnitType":"ESCALATOR"},{"UnitType":"ESCALATOR"}]); m=b.metro("x"); assert m=={"status":"Elevator out","why":"1 elevator out at Columbia Heights; 2 escalators out at Columbia Heights."}, m
b.requests.get=real
# Leaf collection
T = date(2026,12,26)
assert b.leaf_starts("The first pass for leaf collection in Section D is underway! Section A, it's time to get ready for your second pass! The second pass for leaf collection in Section A will begin Monday, December 28, 2026. Section A residents, please have your leaves at the curb by Sunday, December 27.", T)=={"A2":"2026-12-28"}
assert b.leaf_starts("Section A's second pass begins December 28! Section C's second pass begins January 25!", T)=={"A2":"2026-12-28","C2":"2027-01-25"}
assert b.leaf_starts("Section A November 2 to November 15 Section B November 16", T)=={}
ms = lambda *d: int(b.datetime(*d, 15, tzinfo=b.timezone.utc).timestamp()*1000)
B = [{"Route_Num":"1C","BLOCKNAME":"1300 - 1399 BLOCK OF KENYON STREET NW","QA_Streets":"Completed","QA_Streets_Pass2":"Not Completed","comdate1":ms(2026,12,3),"comdate2":None},
     {"Route_Num":"1C","BLOCKNAME":"700 - 999 BLOCK OF LAMONT STREET NW","QA_Streets":"Completed","QA_Streets_Pass2":"Completed","comdate1":ms(2026,12,5),"comdate2":ms(2026,1,20)},
     {"Route_Num":"1A","BLOCKNAME":"1400 - 1499 BLOCK OF PARK ROAD NW","QA_Streets":"Completed","QA_Streets_Pass2":"Not Completed","comdate1":ms(2026,11,3),"comdate2":None}]
x = b.leaf_summary(B, T)
assert x["section"]=="C" and x["first"]=={"done":2,"total":2,"last":"2026-12-05"} and x["second"]["done"]==0 and x["others"]==[{"section":"A","blocks":["1400 block of Park"]}], x
sq=[[[0,0],[1,0],[1,1],[0,1],[0,0]]]
assert b.touches([[[.2,.5],[.8,.5]]],sq) and b.touches([[[0,.2],[0,.8]]],sq) and not b.touches([[[.95,.5],[3,.5]]],sq)

# Heat and cold alerts from AlertDC (subjects copied from the real list) and cold.dc.gov
from datetime import datetime
ET = b.EASTERN
def at(*a): return datetime(*a, tzinfo=ET)
def page(*rows):
    trs = "".join(f'<tr><td>{d}</td><td><b><a href="/NRss/RssFeed/AlertDetails/{i}">{t}</a></b><br />{t}. More text.</td></tr>' for i, (d, t) in enumerate(rows))
    return f'<html><body><h1>DC Alerts</h1><table class="table">{trs}</table></body></html>'
DEC31 = page(("12/31/2026 6:30 AM", "[AlertDC] Cold Alert for DC: 9AM Today to 9AM on 1/1"),
             ("12/31/2026 4:40 AM", "Crime Alert 3rd District (PSA 301-308)"),
             ("12/30/2026 8:41 PM", "[AlertDC] Final Update: Road Closure / First Amendment Activity (7th Street and H Street, NW)"),
             ("12/30/2026 6:30 AM", "[AlertDC] Cold Alert for DC: 9AM Today to 9AM on 12/31"),
             ("12/29/2026 7:05 AM", "[AlertDC] Cold Alert for DC: 7PM Today to 9AM on 12/30"))
def alerts_on(windows, now, days=None):
    out = b.apply_windows(dict(days or {}), windows, now)
    return {k: v["alert"]["text"] for k, v in out.items() if "alert" in v}
w, off = b.read_alertdc(DEC31)
assert len(w) == 3 and off == [] and w[0]["start"] == "2026-12-31T09:00:00-05:00" and w[0]["end"] == "2027-01-01T09:00:00-05:00", w
assert w[2]["start"] == "2026-12-29T19:00:00-05:00" and w[2]["end"] == "2026-12-30T09:00:00-05:00", w
now = at(2026, 12, 31, 12, 0)
keep = b.merge_windows([], w, off, now)
assert alerts_on(keep, now) == {"2026-12-31": "Cold Alert", "2027-01-01": "Cold Alert"}, alerts_on(keep, now)
assert b.apply_windows({}, keep, now)["2026-12-31"]["alert"]["url"] == "https://cold.dc.gov/"
assert alerts_on(keep, at(2027, 1, 1, 8, 0)) == {"2027-01-01": "Cold Alert"}          # still on before 9 AM
assert alerts_on(keep, at(2027, 1, 1, 9, 30)) == {}                                  # gone once it ends
assert alerts_on(b.merge_windows(keep, [], [], at(2027, 1, 1, 7, 0)), at(2027, 1, 1, 7, 0)) == {"2027-01-01": "Cold Alert"}  # kept after it scrolls off
assert b.merge_windows(keep, [], [], at(2027, 1, 3)) == []                           # old ones are dropped
# Heat alerts, as AlertDC wrote them in 2026
w, _ = b.read_alertdc(page(("7/1/2026 6:25 AM", "[AlertDC] Extreme Heat Alert for DC: Until Sunday 7/5 8AM")))
assert alerts_on(w, at(2026, 7, 1, 7, 0)) == {f"2026-07-0{i}": "Extreme Heat Alert" for i in range(1, 6)}, alerts_on(w, at(2026, 7, 1, 7, 0))
w, _ = b.read_alertdc(page(("6/14/2026 7:11 AM", "[AlertDC] Heat Alert for DC: Until Monday, 06/15 at 8AM")))
assert alerts_on(w, at(2026, 6, 14, 7, 30)) == {"2026-06-14": "Heat Alert", "2026-06-15": "Heat Alert"}
assert b.apply_windows({}, w, at(2026, 6, 14, 8))["2026-06-14"]["alert"]["url"] == "https://heat.dc.gov/"
w, _ = b.read_alertdc(page(("7/17/2026 6:30 AM", "[AlertDC] Extreme Heat Alert for DC: Until Sunday, 7/19 8AM")))
assert set(alerts_on(w, at(2026, 7, 17, 7))) == {"2026-07-17", "2026-07-18", "2026-07-19"}
# An upgrade to Extreme wins; a newsroom Extreme alert is not downgraded
w, _ = b.read_alertdc(page(("1/12/2027 3:00 PM", "[AlertDC] Extreme Cold Alert for DC: 7PM Today to 7AM on 1/13"),
                           ("1/12/2027 6:30 AM", "[AlertDC] Cold Alert for DC: 9AM Today to 9AM on 1/13")))
assert alerts_on(w, at(2027, 1, 12, 16)) == {"2027-01-12": "Extreme Cold Alert", "2027-01-13": "Extreme Cold Alert"}
w, _ = b.read_alertdc(page(("1/12/2027 6:30 AM", "[AlertDC] Cold Alert for DC: 9AM Today to 9AM on 1/13")))
assert alerts_on(w, at(2027, 1, 12, 10), {"2027-01-12": {"alert": {"text": "Extreme Cold Alert", "url": "x"}}})["2027-01-12"] == "Extreme Cold Alert"
# Lifted early, then traps that must not turn an alert on
w, off = b.read_alertdc(page(("12/31/2026 2:00 PM", "[AlertDC] Cold Alert Lifted"),
                             ("12/31/2026 6:30 AM", "[AlertDC] Cold Alert for DC: 9AM Today to 9AM on 1/1")))
assert len(off) == 1 and alerts_on(b.merge_windows([], w, off, at(2026, 12, 31, 15)), at(2026, 12, 31, 15)) == {}
w, off = b.read_alertdc(page(("12/31/2026 6:30 AM", "[AlertDC] Cold Alert possible this weekend"),
                             ("12/31/2026 6:31 AM", "Crime Alert 4th District: Cold Alert for DC to 9AM on 1/1"),
                             ("12/31/2026 6:32 AM", "[AlertDC] Cold Alert for DC"),
                             ("12/31/2026 6:33 AM", "[AlertDC] Sunset traffic advisory to 9PM"),
                             ("not a date", "[AlertDC] Cold Alert for DC: 9AM Today to 9AM on 1/1")))
assert w == [] and off == [], (w, off)
assert b.read_alertdc("<html>The list is down for maintenance.</html>") == ([], [])
# The same alert from both sources, or read again on every run, is kept once
w, _ = b.read_alertdc(DEC31)
d1 = b.read_dhs("<p>DC IS UNDER A COLD ALERT UNTIL 9:00 AM ON FRIDAY, JANUARY 1</p>", at(2026, 12, 31, 12, 0))
d2 = b.read_dhs("<p>DC IS UNDER A COLD ALERT UNTIL 9:00 AM ON FRIDAY, JANUARY 1</p>", at(2026, 12, 31, 12, 30))
k1 = b.merge_windows([], w + d1, [], at(2026, 12, 31, 12, 0)); k2 = b.merge_windows(k1, d2, [], at(2026, 12, 31, 12, 30))
assert k1 == k2 and len(k1) == 2 and [x["source"] for x in k1 if x["end"].startswith("2027-01-01")] == ["AlertDC"], k2
# cold.dc.gov status lines (real wording)
dhs = lambda body, now: alerts_on(b.read_dhs(f"<html><script>var a='DC is under a Heat Alert until 9am';</script>{body}</html>", now), now)
assert dhs('<p><span><strong>DC is under a Cold Alert until 9am on January 1</strong></span></p><p><strong>Current Alert Status:</strong></p>'
           '<p><font><strong>DC IS UNDER A COLD ALERT UNTIL 9:00 AM ON FRIDAY, JANUARY 1</strong></font></p>', now) == {"2026-12-31": "Cold Alert", "2027-01-01": "Cold Alert"}
assert dhs("<p>Current Alert Status: DC remains under an EXTREME COLD ALERT from 7 AM on Sun, 12/14 until 7 AM on Mon, 12/15</p>", at(2025, 12, 14, 10)) == {"2025-12-14": "Extreme Cold Alert", "2025-12-15": "Extreme Cold Alert"}
assert dhs("<p>DC is not under a Cold Alert.</p>", now) == {}
assert dhs("<p>DC is under a Cold Alert until 9am on December 25</p>", now) == {}      # a status nobody updated
assert dhs("<p>DC is under a Cold Alert until further notice.</p>", now) == {}
assert dhs("<p>DC may be under a Cold Alert until 9am tomorrow.</p>", now) == {}
print("All status tests passed.")

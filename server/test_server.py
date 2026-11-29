"""Run: python3 server/test_server.py"""
import json
from pathlib import Path

from server import BadRequest, Store, parse_feature, parse_reading, track_distance_m

example = json.loads(Path(__file__).with_name("PAYLOAD.md").read_text().split("```json")[1].split("```")[0])
r = parse_reading(example)
assert r["collar_id"] == "CT-0001" and r["fix"] == 1

for bad in ({**example, "v": 2}, {**example, "lat": 91}, {**example, "seq": "1"},
            {**example, "fix": True, "lat": None}, [], {**example, "collar_id": ""}):
    try:
        parse_reading(bad)
        raise AssertionError(f"accepted {bad}")
    except BadRequest:
        pass

nofix = parse_reading({**example, "fix": False, "lat": None, "lon": None})
assert nofix["lat"] is None

s = Store(":memory:")
assert s.insert(r) is True
assert s.insert(r) is False  # duplicate seq is ignored
assert len(s.cows()) == 1

# ~111 m north per step, 60 s apart = ok; a 10 km jump is dropped
pts = [(0, 39.0, -8.0, 1), (60, 39.001, -8.0, 1), (120, 39.1, -8.0, 1), (180, 39.002, -8.0, 1)]
d = track_distance_m(pts)
assert 200 < d < 250, d
# features: seeded once, editable, validated
farm = json.loads(Path(__file__).with_name("farm.json").read_text())
s.seed_features(farm["features"])
s.seed_features(farm["features"])
fs = s.features()
assert len(fs) == len(farm["features"])
f = fs[0]
f["coords"].append([38.9, -8.9])
s.save_feature(parse_feature(f), f["id"])
assert len(s.features()[0]["coords"]) == len(f["coords"])
for bad in ({**f, "geom": "circle"}, {**f, "coords": [[1, 2]]}, {**f, "coords": [[1, 2], [3], [4, 5]]}):
    try:
        parse_feature(bad)
        raise AssertionError(f"accepted {bad}")
    except BadRequest:
        pass
s.delete_feature(f["id"])
assert len(s.features()) == len(farm["features"]) - 1

# heatmap: 10 min in one cell outweighs 5 min elsewhere (the last fix counts one 5-min interval)
s.insert(parse_reading({**example, "seq": 2, "ts": example["ts"] + 300}))
s.insert(parse_reading({**example, "seq": 3, "ts": example["ts"] + 600, "lat": 39.6}))
h = sorted(s.heatmap(0, 10), key=lambda c: -c[2])
assert len(h) == 2 and h[0][2] == 1.0 and h[1][2] == 0.5, h
print("ok")

# cow down: walk, lie still + 0.8 m lower for 60 min, walk, short 10 min down
from server import down_episodes  # noqa: E402
rows, ts, lat = [], 1_700_000_000, 38.9
def add(n, moving, alt):
    global ts, lat
    for _ in range(n):
        ts += 300
        lat += 0.0005 if moving else 0
        rows.append({"ts": ts, "fix": 1, "lat": lat, "lon": -8.9, "alt": alt, "hdop": 1.0})
add(12, True, 6.4); add(12, False, 5.6); add(12, True, 6.4); add(2, False, 5.6); add(12, True, 6.4)
eps = down_episodes(rows)
assert len(eps) == 2, eps
assert 55 <= eps[0]["duration_s"] / 60 <= 70 and eps[0]["p_rest"] > 0.9, eps[0]
assert eps[1]["duration_s"] / 60 <= 15 and eps[1]["p_eating"] > 0.8, eps[1]
# standing still (no altitude drop) is not "down"
rows, ts = [], 1_700_000_000
add(12, True, 6.4); add(12, False, 6.4); add(12, True, 6.4)
assert down_episodes(rows) == [], down_episodes(rows)
print("ok episodes")

# perimeters with an error margin
from server import inside_perimeters, timeline  # noqa: E402
sq = [{"kind": "perimeter", "geom": "polygon", "props": {"margin_m": 15},
       "coords": [[38.900, -8.900], [38.900, -8.899], [38.901, -8.899], [38.901, -8.900]]}]
assert inside_perimeters(38.9005, -8.8995, sq) is True             # inside
assert inside_perimeters(38.9011, -8.8995, sq) is True             # ~11 m outside: within margin
assert inside_perimeters(38.9020, -8.8995, sq) is False            # ~110 m outside
assert inside_perimeters(38.9, -8.9, []) is None                   # no perimeters: unknown

# timeline: stay (down 60 min) -> move -> stay; jitter doesn't create extra stays
import random as _r  # noqa: E402
g = _r.Random(1)
rows, ts, lat = [], 1_700_000_000, 38.9
def put(n, dlat, alt):
    global ts, lat
    for _ in range(n):
        ts += 300
        lat += dlat
        rows.append({"ts": ts, "fix": 1, "lat": lat + g.gauss(0, 0.00002), "lon": -8.9 + g.gauss(0, 0.00002),
                     "alt": alt, "hdop": 1.0})
put(12, 0, 5.6); put(8, 0.0006, 6.4); put(12, 0, 6.4)
res = timeline(rows)
tl, path = res["segments"], res["path"]
assert [s["type"] for s in tl] == ["stay", "move", "stay"], [s["type"] for s in tl]
assert tl[0]["down"] and tl[0]["down"]["p_rest"] > 0.9, tl[0]
assert tl[2]["down"] is None                                       # still but up: standing/grazing
assert 450 < tl[1]["dist_m"] < 650, tl[1]["dist_m"]
# one continuous line: the move starts exactly where stay 1 ends and ends where stay 2 starts
assert tl[1]["i0"] == tl[0]["i1"] and tl[1]["i1"] == tl[2]["i0"], tl
assert path[tl[0]["i0"]][:2] == [tl[0]["lat"], tl[0]["lon"]]
assert not any(v[3] for v in path), "no data gap here"
# a 2 h silence is a gap (dashed), not a cut
put(1, 0.0002, 6.4)
ts += 7200
put(12, 0.0001, 6.4)
assert sum(v[3] for v in timeline(rows)["path"]) == 1
print("ok timeline")

# timeline: grazing in one spot with small shuffles = one stay, not many
rows, ts, lat = [], 1_700_000_000, 38.9
put(6, 0, 6.4); put(1, 0.00025, 6.4); put(6, 0, 6.4); put(1, -0.00025, 6.4); put(6, 0, 6.4)
tl = timeline(rows)["segments"]
assert [s["type"] for s in tl] == ["stay"], [s["type"] for s in tl]
print("ok merge")

# signal: the house LoRa gateway covers range_m (default LORA_RANGE_M); towers are gone (ignored if any remain)
from server import LORA_RANGE_M, covered, linked_radios  # noqa: E402
pt = lambda kind, lat, lon, r=None: {"kind": kind, "geom": "point", "coords": [[lat, lon]],  # noqa: E731
                                     "props": {} if r is None else {"range_m": r}}
radios = linked_radios([pt("house", 38.9, -8.9), pt("tower", 38.95, -8.9, 300)])
assert radios == [(38.9, -8.9, LORA_RANGE_M)]
assert covered(38.93, -8.9, radios)            # ~3.3 km out: LoRa still hears her
assert not covered(38.95, -8.9, radios)        # ~5.5 km: out of range, even next to an old tower
assert linked_radios([pt("house", 38.9, -8.9, 200)]) == [(38.9, -8.9, 200)]
st = Store(":memory:")
st.save_feature(parse_feature(pt("house", 38.9, -8.9, 2000)))
now = int(__import__("time").time())
st.insert(parse_reading({**example, "collar_id": "IN", "ts": now, "lat": 38.9, "lon": -8.9}))
st.insert(parse_reading({**example, "collar_id": "OUT", "ts": now, "lat": 38.93, "lon": -8.9}))
st.insert(parse_reading({**example, "collar_id": "QUIET", "ts": now - 3600, "lat": 38.9, "lon": -8.9}))
m = {c["collar_id"]: c["missing"] for c in st.cows()}
assert m == {"IN": False, "OUT": True, "QUIET": True}, m
# path reset: wiped once she settles at a sleeping point (30 min+, or the sim says she's asleep)
from server import path_start  # noqa: E402
bed = [{"coords": [[38.9, -8.9]], "props": {"radius_m": 40}}]
def fixes(spec):  # [(ts, metres north of the bed)]
    return [{"ts": t, "fix": 1, "lat": 38.9 + m / 111320, "lon": -8.9} for t, m in spec]
day = [(0, 300), (7200, 300), (10000, 10), (10060, 45), (10120, 10), (14000, 10), (20000, 300), (30000, 300)]
assert path_start(fixes(day), bed) == 10000                       # slept 10000-14000 (60 s blip ignored), now out
assert path_start(fixes(day[:5]), bed) is None                    # just arrived (2 min): not settled yet
assert path_start(fixes(day[:5]), bed, asleep=True) == 10000      # ... unless the sim says she's asleep
assert path_start(fixes(day[:6]), bed) == 10000                   # settled: wiped from her arrival
assert path_start(fixes([(0, 300), (100, 300)]), bed) is None
print("ok missing")

# sleeping points: out in the open during sleep time is flagged; daytime never is
from server import in_window, sleep_status  # noqa: E402
assert in_window(23 * 60, "21:00", "06:00") and in_window(2 * 60, "21:00", "06:00")
assert not in_window(12 * 60, "21:00", "06:00") and in_window(12 * 60, "11:00", "13:00")
bed = [{"kind": "sleep", "geom": "point", "coords": [[38.9, -8.9]], "props": {"radius_m": 40, "from": "21:00", "to": "06:00"}}]
assert sleep_status(38.9002, -8.9, bed, 23 * 60) is True       # ~22 m from the sleeping point at night
assert sleep_status(38.902, -8.9, bed, 23 * 60) is False       # ~220 m away at night: out in the open
assert sleep_status(38.902, -8.9, bed, 12 * 60) is None        # daytime: not checked
assert sleep_status(38.902, -8.9, [], 23 * 60) is None         # no sleeping points: not checked
# a sleeping point outside the fence is an allowed area at any hour; elsewhere outside is still outside
st = Store(":memory:")
st.save_feature(parse_feature({"kind": "perimeter", "geom": "polygon", "coords": [[38.9, -8.9], [38.9, -8.899], [38.901, -8.899], [38.901, -8.9]]}))
st.save_feature(parse_feature({"kind": "sleep", "geom": "point", "coords": [[38.91, -8.9]], "props": {"radius_m": 50}}))
st.insert(parse_reading({**example, "collar_id": "BED", "ts": now, "lat": 38.9101, "lon": -8.9}))
st.insert(parse_reading({**example, "collar_id": "AWAY", "ts": now, "lat": 38.92, "lon": -8.9}))
o = {c["collar_id"]: c["outside"] for c in st.cows()}
assert o == {"BED": False, "AWAY": True}, o
print("ok sleep")

# heatmap counts TIME, not readings: 1 fix then 30 min away beats 20 fixes 10 s apart elsewhere
hs = Store(":memory:")
t0 = 1_800_000_000
hs.insert(parse_reading({**example, "collar_id": "H", "seq": 1, "ts": t0, "lat": 38.90, "lon": -8.9}))
for i in range(20):
    hs.insert(parse_reading({**example, "collar_id": "H", "seq": 2 + i, "ts": t0 + 900 + 10 * i, "lat": 38.91, "lon": -8.9}))
h = {round(c[0], 2): c[2] for c in hs.heatmap(0, 10)}
assert h[38.90] > h[38.91], h
print("ok heatmap time")

# activity counters: accepted, validated, and old DBs get the new columns without losing readings
import sqlite3, tempfile, os  # noqa: E401,E402
assert parse_reading({**example, "rest_s": 200, "graze_s": 90, "walk_s": 10})["rest_s"] == 200
try:
    parse_reading({**example, "rest_s": -1})
    raise AssertionError("accepted negative rest_s")
except BadRequest:
    pass
old = os.path.join(tempfile.mkdtemp(), "old.db")
con = sqlite3.connect(old)
con.executescript("CREATE TABLE reading (collar_id TEXT NOT NULL, seq INTEGER NOT NULL, ts INTEGER NOT NULL, "
                  "rx_ts INTEGER NOT NULL, fix INTEGER NOT NULL, lat REAL, lon REAL, alt REAL, hdop REAL, "
                  "sats INTEGER, temp_c REAL, batt_mv INTEGER, PRIMARY KEY (collar_id, seq));"
                  "INSERT INTO reading VALUES ('OLD', 1, 1700000000, 1700000000, 0, NULL, NULL, NULL, NULL, NULL, 30, 4000);")
con.commit()
con.close()
os_ = Store(old)
assert os_.q("SELECT seq, rest_s FROM reading") == [{"seq": 1, "rest_s": None}]
assert os_.insert(parse_reading({**example, "seq": 2, "rest_s": 300, "graze_s": 0, "walk_s": 0}))

# health: one profile per day, each cow against her own usual days; the herd stands in for a new cow
from server import day_metrics, parse_health_event, relative_temp, unusual  # noqa: E402
bed = [{"kind": "sleep", "geom": "point", "coords": [[38.9, -8.9]], "props": {"radius_m": 40}}]
t0, rows = 1_800_000_000, []
for i in range(288):  # one day at 5 min: first half at the sleeping point, then walking north 10 m per reading
    away = i >= 144
    rows.append({"ts": t0 + i * 300, "fix": 1, "lat": 38.9 + (i - 143) * 0.00009 * away, "lon": -8.9, "hdop": 1.0,
                 "temp_c": 33.0, "rest_s": 0 if away else 300, "graze_s": 300 if away else 0, "walk_s": 0})
m = day_metrics(rows, bed, t0, t0 + 86400, milk_kg=25.0)
assert m["rest"] == 12.0 and m["graze"] == 12.0 and m["walk"] == 0.0, m
assert 11.5 <= m["sleep_area"] <= 12.5 and 1.3 < m["dist_km"] < 1.6 and m["temp"] == 33.0 and m["milk"] == 25.0, m
gappy = day_metrics(rows[:100], bed, t0, t0 + 86400)                       # 8 h of data: too little for a day
assert gappy["rest"] is None and gappy["sleep_area"] is None and gappy["temp"] == 33.0, gappy
# temperature vs herd is compared hour by hour: B is only heard in the warm hours, yet she isn't "warmer"
warm = {h: 30.0 + h for h in range(24)}
rel = relative_temp({"A": {"temp_h": warm}, "B": {"temp_h": {h: warm[h] + 0.5 for h in range(12, 20)}}})
assert rel["A"]["temp"] == -0.25 and rel["B"]["temp"] == 0.25, rel
assert relative_temp({"A": {"temp_h": warm}})["A"]["temp"] is None           # no herd to compare with
# a fix every 10 s with 3 m GPS jitter vs every 30th of the same fixes (a 5 min collar): same distance
jit = _r.Random(3)
fast = [{**rows[0], "ts": t0 + i * 10, "lon": -8.9 + jit.gauss(0, 0.00003),
         "lat": 38.9 + max(0, i / 30 - 143) * 0.00009 + jit.gauss(0, 0.00003)} for i in range(8640)]
d10 = day_metrics(fast, bed, t0, t0 + 86400)["dist_km"]
d300 = day_metrics(fast[::30], bed, t0, t0 + 86400)["dist_km"]
assert abs(d10 - d300) < 0.1 * d300, (d10, d300)
# a gappy day (45 min of data every hour, like a collar that only uploads near the router) is not a longer day
gappy = [r for r in fast if (r["ts"] - t0) % 3600 < 2700]
dg = day_metrics(gappy, bed, t0, t0 + 86400)["dist_km"]
assert dg is not None and abs(dg - d300) < 0.25 * d300, (dg, d300)
assert day_metrics([r for r in fast if (r["ts"] - t0) % 3600 < 600], bed, t0, t0 + 86400)["dist_km"] is None  # too little

def day(rest, graze, **kw):
    return {"rest": rest, "graze": graze, "walk": 1.0, **kw}
usual = [day(12 + 0.3 * (k % 3), 10 - 0.3 * (k % 3), milk=25 + k % 2) for k in range(14)]
assert unusual(day(12.4, 9.8, milk=25.5), usual)["reasons"] == []
res = unusual(day(18.0, 5.0, milk=15.0), usual)
assert [r.split(" ")[0] for r in res["reasons"]] == ["Resting", "Grazing", "Milk"], res["reasons"]
assert res["metrics"]["rest"]["base"] == "own" and res["metrics"]["rest"]["usual"] == 12.3, res["metrics"]["rest"]
assert unusual(day(18.0, 5.0), [])["reasons"] is None                        # no history at all: can't tell
res = unusual(day(18.0, 5.0), usual[:2], usual)                              # 2 own days: herd baseline
assert res["metrics"]["rest"]["base"] == "herd" and res["reasons"], res
assert "milk" not in str(unusual({"milk": None}, usual)["reasons"])          # no milk logged today: not judged
assert unusual(day(12, 10), [], usual)["metrics"]["milk"]["usual"] is None  # never milked: no herd "usual milk"

# circadian model: expected hourly activity = median of her days; a day with the same shape scores ~1
from server import SICK_H, health_alerts, rhythm_profile, rhythm_score, sick_cusum, sickness_index  # noqa: E402
shape = {h: (0.8 if 5 <= h < 9 or 17 <= h < 21 else 0.4 if 9 <= h < 17 else 0.05) for h in range(24)}
week = [{"act_h": {h: v + 0.02 * (k % 3) for h, v in shape.items()}} for k in range(10)]
prof = rhythm_profile(week)
assert set(prof) == set(range(24)) and rhythm_score({"act_h": shape}, prof) > 0.99
assert rhythm_score({"act_h": {h: 0.4 for h in range(24)}}, prof) is None              # flat: no correlation
assert rhythm_score({"act_h": {h: shape[h] for h in range(10)}}, prof) is None          # too few hours
# sickness index: z-scores signed so that sick = positive; about N(0,1) on a normal day
assert sickness_index({"rest": 2, "walk": -2, "dist_km": -2, "temp": 2}) == 4.0
assert sickness_index({"rest": 2, "walk": 2}) == 0.0 and sickness_index({"graze": 3}) is None
assert sickness_index({"rest": 50}) == 4.0                                              # one metric is clipped
# CUSUM: steady days stay at 0; small daily steps in the sick direction add up to an early "ill" (watch)
steady = [{"rest": 12 + 0.3 * (k % 3), "graze": 9 - 0.3 * (k % 3), "walk": 1.5 + 0.1 * (k % 2),
           "dist_km": 3 + 0.2 * (k % 3), "temp": 0.1 * (k % 3)} for k in range(28)]
assert sick_cusum(steady[0], steady[1:])["s"] == 0
creep = [{"rest": 12.3 + 0.3 * k, "graze": 8.7 - 0.3 * k, "walk": 1.5 - 0.06 * k, "dist_km": 3.2 - 0.15 * k,
          "temp": 0.1 + 0.09 * k} for k in range(1, 6)][::-1]                           # newest first
assert not unusual(creep[0], creep[1:] + steady)["reasons"]                             # no single day is unusual
sk = sick_cusum(creep[0], creep[1:] + steady)
assert sk["s"] >= SICK_H and sk["days"] >= 3, sk
res = health_alerts(creep[0], creep[1:] + steady)
assert ("ill", "watch") in [(a["kind"], a["severity"]) for a in res["alerts"]], res["alerts"]
assert not health_alerts(steady[0], steady[1:])["alerts"]

# health log: validated; milk needs a value
assert parse_health_event({"kind": "milk", "value": 24.5})["value"] == 24.5
for bad in ({"kind": "milk"}, {"kind": "party"}, {"kind": "vet", "notes": 5}, {"kind": "milk", "value": 900}):
    try:
        parse_health_event(bad)
        raise AssertionError(f"accepted {bad}")
    except BadRequest:
        pass

# end to end through Store.cows(): 10 normal days, then a day spent mostly lying and milking less
st = Store(":memory:")
now, seq = int(__import__("time").time()), 0
for k in range(10, -1, -1):
    for h in range(24):
        seq += 1
        rest = 3300 if k == 0 else 1800  # last 24 h: 55 min of every hour resting instead of 30
        st.insert(parse_reading({**example, "collar_id": "A", "seq": seq, "ts": now - k * 86400 - h * 3600 - 60,
                                 "rest_s": rest, "graze_s": 3600 - rest - 100, "walk_s": 100}))
    st.add_health_event("A", {"ts": now - k * 86400 - 600, "kind": "milk", "value": 14.0 if k == 0 else 25.0, "notes": None})
a = st.cows()[0]
assert a["unusual"] and "Resting higher" in a["unusual_reason"] and "Milk lower" in a["unusual_reason"], a["unusual_reason"]
assert a["health"]["metrics"]["rest"]["usual"] == 12.0, a["health"]["metrics"]["rest"]
d = st.daily("A", 3)
assert d[-1]["rest_h"] is not None and d[-1]["milk_kg"] == 14.0, d[-1]
eid = st.health_events("A", 0)[0]["id"]
st.delete_health_event(eid)
assert len(st.health_events("A", 0)) == 10
print("ok health")

# ---- alerts: patterns, safety signals, lifecycle, verdicts ----
import time  # noqa: E402
from server import (ALERT_CLOSE_S, collar_alerts, health_alerts, heat_stress, near_river,  # noqa: E402
                    relative_herd, status_of)
base = [{"rest": 12 + 0.3 * (k % 3), "graze": 9 - 0.2 * (k % 3), "walk": 2.4 + 0.02 * (k % 2), "dist_km": 3.0,
         "temp": 0.0 + 0.1 * (k % 2), "walk_peak": 0.7 + 0.02 * (k % 3), "herd_m": 130} for k in range(10)]
kinds = lambda today, past=base: {a["kind"] for a in health_alerts(today, past)["alerts"]}  # noqa: E731
assert kinds({**base[0]}) == set()
assert "heat" in kinds({**base[0], "walk_peak": 1.2})
assert "ill" in kinds({**base[0], "rest": 17, "graze": 4, "temp": 1.2})
assert "unusual" not in kinds({**base[0], "rest": 17, "graze": 4, "temp": 1.2})  # the pattern explains it
assert "isolated" in kinds({**base[0], "herd_now_m": 400}) and "isolated" not in kinds({**base[0], "herd_now_m": 150})
assert "calving" in kinds({**base[0], "herd_now_m": 400, "walk_peak": 1.2})
lame_day = {**base[0], "rest": 15, "walk": 2.1, "dist_km": 2.0}
assert "lame" in kinds(lame_day, [lame_day, lame_day] + base) and "lame" not in kinds(lame_day, base)
# relative_herd: the cow 500 m from four others is far; the last 4 hours decide herd_now_m
prof = {c: {"hours": 24, "pos_h": {h: (38.9, -8.9 + 0.0001 * i) for h in range(24)}} for i, c in enumerate("ABCD")}
prof["E"] = {"hours": 24, "pos_h": {h: (38.9045, -8.9) for h in range(24)}}
rh = relative_herd(prof)
assert rh["E"]["herd_now_m"] > 450 and rh["A"]["herd_now_m"] < 20, rh["E"]
# collar: still + flat accelerometer = fallen off; still + twitching for 4 h = cast; low battery
t0 = 1_700_000_000
still = lambda n, rest, temp=33.0: [{"ts": t0 + i * 300, "fix": 1, "lat": 38.9, "lon": -8.9, "hdop": 1.0,  # noqa: E731
                                     "temp_c": temp, "rest_s": rest, "graze_s": 0, "walk_s": 300 - rest,
                                     "batt_mv": 4000} for i in range(n)]
assert [a["kind"] for a in collar_alerts(still(30, 300), 33.0)] == ["collar_off"]
assert [a["kind"] for a in collar_alerts(still(30, 270, 18.0), 33.0)] == ["collar_off"]  # cold: air temperature
assert [a["kind"] for a in collar_alerts(still(52, 270), 33.0)] == ["cast"]
assert collar_alerts(still(52, 270), 33.0, at_bed=True) == [] and collar_alerts(still(30, 270), 33.0) == []
low = still(3, 270)
low[-1]["batt_mv"] = 3300
assert [(a["kind"], a["severity"]) for a in collar_alerts(low)] == [("battery", "act")]
# river band at night
river = [{"coords": [[38.9, -8.9], [38.91, -8.9]], "props": {"width_m": 40}}]
assert near_river(38.905, -8.9003, river) and not near_river(38.905, -8.905, river)
# heat stress: the whole herd 2 C warmer than usual at this hour
now = int(time.mktime((2026, 7, 1, 16, 0, 0, 0, 0, -1)))
past_days = [{c: {"temp_h": {h: 33.0 for h in range(24)}} for c in "ABCD"} for _ in range(8)]
hot = {c: {"temp_h": {k: 35.0 for k in range(24)}} for c in "ABCD"}
assert heat_stress(hot, past_days, now)["kind"] == "heat_stress"
assert heat_stress({c: {"temp_h": {k: 33.2 for k in range(24)}} for c in "ABCD"}, past_days, now) is None
assert status_of([{"severity": "watch"}, {"severity": "act", "verdict": "false"}]) == "watch"
assert status_of([]) == "ok"
# lifecycle: opens once, stays open while active, closes ALERT_CLOSE_S after; verdict stored; listing has a title
st2 = Store(":memory:")
a1 = {"kind": "battery", "severity": "watch", "reason": "3.45 V", "action": "x", "title": "t"}
o = st2.sync_alerts({("C1", "battery"): a1}, 1000)
o = st2.sync_alerts({("C1", "battery"): {**a1, "severity": "act"}}, 1100)
assert len(o) == 1 and o[0]["severity"] == "act" and o[0]["title"] == "Low collar battery"
assert st2.sync_alerts({}, 1100 + ALERT_CLOSE_S - 10)  # still open: grace period
assert st2.sync_alerts({}, 1100 + ALERT_CLOSE_S + 10) == []
st2.set_verdict(o[0]["id"], {"verdict": "false", "note": "new battery fitted"})
row = st2.alerts(0)[0]
assert row["verdict"] == "false" and row["closed"] == 1100 and row["verdict_note"] == "new battery fitted"
for bad in ({"verdict": "maybe"}, {"verdict": "real", "note": 5}):
    try:
        st2.set_verdict(o[0]["id"], bad)
        raise AssertionError(bad)
    except BadRequest:
        pass
# end to end: Store.cows() opens a missing alert and gives the cow a status
# (a slowly worsening day reads as early illness, the more specific explanation of "unusual")
assert a["status"] in ("act", "watch") and any(x["kind"] in ("unusual", "ill") for x in a["alerts"]), a["alerts"]
assert any(r["kind"] in ("unusual", "ill") for r in st.alerts(0, "A"))
print("ok alerts")


import math
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
from server import parse_reading, track_distance_m
from sim import Cow

farm = {"lat": 39.5, "lon": -8.0, "alt": 110, "radius": 300, "spots": [(100, 50), (-120, -80)],
        "alt_noise": 0.25, "zones": {}, "house": None}
cow = Cow(1, farm, random.Random(42))
ts, pts = time.time() - 86400, []
for _ in range(288):
    cow.step(300, ts)
    ts += 300
    r = cow.reading(ts)
    parse_reading(r)
    if r["fix"]:
        pts.append((r["ts"], r["lat"], r["lon"], r["hdop"]))
    assert math.hypot(cow.x, cow.y) < farm["radius"] * 1.5, "cow left the farm without escaping"

km = track_distance_m(pts) / 1000
assert 0.5 < km < 10, f"daily distance {km:.1f} km is not cow-like"

cow.escaped = True
cow.step(3600, ts)
assert math.hypot(cow.x, cow.y) > farm["radius"], "escaped cow stayed inside"

from sim import point_in_poly
farm["zones"] = {7: {"name": "z", "poly": [(400, 400), (700, 400), (700, 700), (400, 700)], "spots": [(550, 550)]}}
cow = Cow(2, farm, random.Random(1))
cow.assign_zone(7)
for _ in range(288):
    cow.step(300, ts)
inside = 0
for _ in range(288):
    cow.step(300, ts)
    inside += point_in_poly(cow.x, cow.y, farm["zones"][7]["poly"])
assert inside > 250, inside


def mean_alt(state):
    cow.state = state
    alts = [r["alt"] for r in (cow.reading(ts) for _ in range(60)) if r["fix"]]
    return sum(alts) / len(alts)
lying, up = mean_alt("lying"), mean_alt("grazing")
assert 0.5 < up - lying < 1.1, (up, lying)

from sim import linked_radios
assert linked_radios([("house", 0, 0, 5000), ("tower", 450, 0, 300)]) == [(0, 0, 5000)]

for st in ("lying", "grazing", "walking", "ruminating"):
    cow.state = st
    assert isinstance(cow.intent(), str) and cow.intent()
cow.cast = True
assert cow.intent() == "cast, can't get up"
cow.cast = False

from server import timeline
for seed in range(5):
    c = Cow(1, {**farm, "zones": {}}, random.Random(seed))
    t, rows = time.time() - 86400, []
    for _ in range(288):
        c.step(300, t)
        t += 300
        r = c.reading(t)
        rows.append({k: r.get(k) for k in ("ts", "fix", "lat", "lon", "alt", "hdop")})
    segs = timeline(rows)["segments"]
    assert all(a["i1"] == b["i0"] for a, b in zip(segs, segs[1:])), f"path breaks (seed {seed})"
print(f"ok (simulated {km:.1f} km/day)")


from sim import in_window
assert in_window(time.mktime((2026, 1, 1, 23, 0, 0, 0, 0, -1)), "21:00", "06:00")
night = time.mktime((2026, 1, 1, 22, 0, 0, 0, 0, -1))
c = Cow(3, {**farm, "zones": {}, "sleep": [(200.0, 100.0, 40, "21:00", "06:00")]}, random.Random(5))
c.x = c.y = 0.0
c._night, c.stays_out = time.strftime("%Y-%m-%d", time.localtime(night - 12 * 3600)), False
c.step(1800, night)
assert math.hypot(c.x - 200, c.y - 100) < 40 and c.state == "lying", (c.x, c.y, c.state)
print("ok sleep")


c = Cow(4, {**farm, "zones": {}}, random.Random(2))
c.reading(ts)
c.step(300, ts)
r = c.reading(ts + 300)
assert r["rest_s"] + r["graze_s"] + r["walk_s"] == 300, r

from eval_unusual import run, verdict
assert verdict(run(0, 23), 22) == [], verdict(run(0, 23), 22)
assert verdict(run(0, 23, sick_from=22), 22)
print("ok unusual")


c = Cow(5, {**farm, "zones": {}}, random.Random(3))
c.reading(ts)
c.collar_off = True
x0 = c.x
c.step(600, ts)
r = c.reading(ts + 600)
assert r["rest_s"] == 600 and r["walk_s"] == 0 and r["temp_c"] < 26 and c.x == x0, r
c = Cow(6, {**farm, "zones": {}}, random.Random(4))
c.cast = True
x0, y0 = c.x, c.y
c.step(3600, ts)
assert (c.x, c.y) == (x0, y0) and c.state == "lying"
from eval_unusual import Herd, SCENARIOS
walk = {}
for heat in (False, True):
    c = Cow(7, {**farm, "zones": {}}, random.Random(9))
    t = time.mktime((2026, 3, 2, 8, 0, 0, 0, 0, -1))
    if heat:
        c.start_heat(t)
    c.reading(t)
    tot = 0
    for _ in range(72):
        c.step(300, t)
        t += 300
        tot += c.reading(t)["walk_s"]
    walk[heat] = tot
assert walk[True] > 1.5 * walk[False], walk
print("ok scenarios")

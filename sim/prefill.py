"""Generate past days for every cow the server knows, ending where her real data starts (no overlap).

Run: python3 sim/prefill.py [--days 7] [--server http://127.0.0.1:8000]

Each cow lives her days in the perimeter where her data starts, and in the last hour walks to her first real
position, so her path joins up. Her temperature offset from the herd is taken from her real data, so her past
matches the cow you see now. Readings carry the accelerometer counters, and dairy breeds get a daily milk
entry in the health log (simulated: the farmer would type it). A few cows get a story to look at:
  STORIES: cow number -> (kind, first day ago, last day ago). "sick" = lethargic, fever, less milk;
  "heat" = restless (oestrus: walks a lot more for a day).
Running it again adds days before the earliest data again; milk is only added for cows with no milk logged yet.
"""
import argparse
import json
import math
import random
import time
import urllib.request

import sim

STORIES = {4: ("sick", 4, 3), 9: ("heat", 2, 2), 6: ("sick", 1, 1)}
MILK_KG = {"Holstein": 30, "Brown Swiss": 25, "Jersey": 21}  # rough daily yields; beef breeds aren't milked
STEP = 300


def get(server, path):
    with urllib.request.urlopen(server.rstrip("/") + path, timeout=30) as r:
        return json.load(r)


def post(server, path, body):
    req = urllib.request.Request(server.rstrip("/") + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=10).close()


def calibrate(tracks):
    """{cid: track rows} -> {cid: temperature offset from the herd in °C}, from the data the server has.
    Compared with the herd hour by hour, so gaps and time of day cancel out."""
    hourly = {}
    for cid, rows in tracks.items():
        for r in rows:
            if r["temp_c"] is not None:
                hourly.setdefault(r["ts"] // 3600, {}).setdefault(cid, []).append(r["temp_c"])
    out = {}
    for cid, rows in tracks.items():
        diffs = []
        for cows in hourly.values():
            if cid in cows and len(cows) >= 2:
                means = {c: sum(v) / len(v) for c, v in cows.items()}
                diffs.append(means[cid] - sum(means.values()) / len(means))
        out[cid] = sum(diffs) / len(diffs) if len(diffs) >= 6 else 0.0
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--server", default="http://127.0.0.1:8000")
    ap.add_argument("--days", type=float, default=7)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    herd = sim.Herd(argparse.Namespace(server=a.server, seed=a.seed, center=None, radius=300, spots=3, alt=5,
                                       alt_noise=0.25, cows=0, wifi=False, interval=300))
    cows = [c for c in get(a.server, "/api/cows") if c["collar_id"].startswith("SIM-")]  # never invent a real collar's past
    tracks = {c["collar_id"]: get(a.server, f"/api/cows/{c['collar_id']}/track?hours={24 * 365}") for c in cows}
    cal = calibrate(tracks)
    for known in cows:
        cid = known["collar_id"]
        n = int(cid[4:])
        track = tracks[cid]
        first = next((r for r in track if r["fix"]), None)
        end = track[0]["ts"] if track else time.time()
        cow = sim.Cow(n, herd.farm, random.Random(a.seed * 1000 + n))
        cow.batt_mv = 4180
        cow.temp_base = 33.0 + cal[cid]
        x0, y0 = herd.to_xy(first["lat"], first["lon"]) if first else (None, None)
        zone = next((z for z, v in herd.farm["zones"].items() if first and sim.point_in_poly(x0, y0, v["poly"])),
                    herd.pick_zone())
        cow.assign_zone(zone, place=True)
        story = STORIES.get(n)
        start = end - a.days * 86400
        restless = cow.restless
        for i in range(steps):
            t = start + i * STEP
            ago = int((end - t) // 86400)  # whole days before her real data
            cow.sick = bool(story and story[0] == "sick" and story[2] <= ago <= story[1])
            cow.restless = restless * (4 if story and story[0] == "heat" and story[2] <= ago <= story[1] else 1)
            if first and end - t <= 3600:  # last hour: walk to where her real data starts
                cow.target, cow.state, cow.state_left = (x0, y0), "walking", 3600
                cow.speed = 0.8 * cow.pace
            cow.step(STEP, t)
            cow.pending.append(cow.reading(t + STEP))
            if len(cow.pending) >= 200:
                sim.flush(a.server, cow)
        sim.flush(a.server, cow)
        gap = math.hypot(cow.x - x0, cow.y - y0) if first else 0
        # milk: one entry per evening, for dairy breeds with nothing logged yet
        kg = MILK_KG.get(known.get("breed"))
        if kg and not any(e["kind"] == "milk" for e in get(a.server, f"/api/cows/{cid}/health?days=3650")):
            day = start
            while day < time.time() - 86400:
                ago = int((end - day) // 86400)
                sick = story and story[0] == "sick" and story[2] <= ago <= story[1]
                lt = time.localtime(day)
                ts = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 18, 30, 0, 0, 0, -1))
                post(a.server, f"/api/cows/{cid}/health",
                     {"ts": int(ts), "kind": "milk", "value": round(kg * (0.7 if sick else 1) + cow.rng.gauss(0, 1), 1)})
                day += 86400
        if story:
            lt = time.localtime(end - story[1] * 86400)
            ts = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 10, 0, 0, 0, 0, -1)))
            note = ("Off feed, lying a lot, warm. Vet called." if story[0] == "sick"
                    else "Mounting other cows, restless. In heat.")
            post(a.server, f"/api/cows/{cid}/health", {"ts": ts, "kind": "vet" if story[0] == "sick" else "heat",
                                                       "notes": note})
        print(f"{cid}: {steps} readings, {a.days:g} days before {time.strftime('%m-%d %H:%M', time.localtime(end))}"
              f"{f', story: {story[0]}' if story else ''}{f', joins {gap:.0f} m off' if gap > 30 else ''}", flush=True)


if __name__ == "__main__":
    main()

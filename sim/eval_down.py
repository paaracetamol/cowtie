"""Score the server's GNSS 'cow down' detector against the simulator's ground truth.

Run: python3 sim/eval_down.py   -> precision/recall per GNSS altitude-noise level.
Re-run after changing COLLAR_DROP_M / STILL_M / REST_MIDPOINT_MIN in server/server.py.
"""
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "sim"), str(ROOT / "server")]
from server import down_episodes  # noqa: E402
from sim import Cow  # noqa: E402


def run(noise, seed, days=3, step=300):
    farm = {"lat": 38.9, "lon": -8.9, "alt": 5, "radius": 300, "spots": [(50, 50), (-80, 20)],
            "alt_noise": noise, "zones": {}, "house": None}
    cow, ts, rows, truth = Cow(1, farm, random.Random(seed)), time.time() - days * 86400, [], {}
    for _ in range(days * 86400 // step):
        cow.step(step, ts)
        ts += step
        r = cow.reading(ts)
        truth[r["ts"]] = cow.state == "lying"
        rows.append({k: r.get(k) for k in ("ts", "fix", "lat", "lon", "alt", "hdop")})
    pred = dict.fromkeys(truth, False)
    for e in down_episodes(rows):
        for t in truth:
            if e["start"] <= t < e["end"]:
                pred[t] = True
    tp = sum(pred[t] and truth[t] for t in truth)
    fp = sum(pred[t] and not truth[t] for t in truth)
    fn = sum(truth[t] and not pred[t] for t in truth)
    return tp / max(tp + fp, 1), tp / max(tp + fn, 1)


if __name__ == "__main__":
    for noise in (0.25, 1.0, 2.0):
        res = [run(noise, s) for s in range(5)]
        print(f"alt noise {noise} m/hdop: precision {sum(r[0] for r in res) / 5:.2f}  "
              f"recall {sum(r[1] for r in res) / 5:.2f}")

"""Download map tiles around the farm in farm.json into static/tiles/{z}/{x}/{y}.jpg.

Run once (re-runs skip tiles already on disk):  python3 server/fetch_tiles.py [--farm server/farm.json]
Change the farm = edit farm.json (center / radius / zooms) and run again.
"""
import argparse
import json
import math
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

OUT = Path(__file__).parent / "static" / "tiles"


def tile_xy(lat, lon, z):
    n = 2 ** z
    return ((lon + 180) / 360 * n,
            (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)


def tiles_for(center, radius_m, z):
    lat, lon = center
    dlat = radius_m / 111320
    dlon = radius_m / (111320 * math.cos(math.radians(lat)))
    x0, y0 = tile_xy(lat + dlat, lon - dlon, z)
    x1, y1 = tile_xy(lat - dlat, lon + dlon, z)
    return [(z, x, y) for x in range(int(x0), int(x1) + 1) for y in range(int(y0), int(y1) + 1)]


def fetch(src, z, x, y):
    path = OUT / str(z) / str(x) / f"{y}.jpg"
    if path.exists():
        return "skip"
    req = urllib.request.Request(src.format(z=z, x=x, y=y), headers={"User-Agent": "cowtie-poc/0.1"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            time.sleep(0.05)  # be polite to the tile server
            return "ok"
        except OSError:
            time.sleep(1 + attempt)
    return "fail"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--farm", default=str(Path(__file__).parent / "farm.json"))
    farm = json.loads(Path(ap.parse_args().farm).read_text())
    t = farm["tiles"]
    jobs = [j for z in range(t["min_zoom"], t["max_zoom"] + 1) for j in tiles_for(farm["center"], t["radius_m"], z)]
    print(f"{len(jobs)} tiles for '{farm['name']}'")
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(lambda j: fetch(t["source"], *j), jobs))
    print({k: res.count(k) for k in set(res)})


if __name__ == "__main__":
    main()

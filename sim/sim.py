
import argparse
import json
import math
import random
import threading
import time
import urllib.error
import urllib.request

NAMES = ["Otis", "Miltank", "Clarabelle", "Ferdinanda", "Motorbread", "Ant", "Kentucky", "Angus", "Bonita",
         "Estrelinha", "Docinha",
         "Mimosa", "Estrela", "Malhada", "Flor", "Luna", "Bela", "Pintada", "Rosa", "Margarida", "Nina", "Clara",
         "Brisa", "Amora", "Canela"]
BREEDS = ["Holstein", "Jersey", "Mertolenga", "Alentejana", "Limousin", "Brown Swiss"]


STATES = {
    "lying":      ((0.0, 0.0), (600, 5400)),
    "ruminating": ((0.0, 0.02), (900, 2700)),
    "grazing":    ((0.03, 0.12), (1800, 5400)),
    "walking":    ((0.6, 0.9), (60, 600)),
}
COLLAR_H = {"lying": 0.6}


REPORTED = {"lying": "rest", "ruminating": "rest", "grazing": "graze", "walking": "walk"}
CLASSIFIER = {"rest": (0.967, 0.005, 0.029), "graze": (0.005, 0.964, 0.031), "walk": (0.146, 0.127, 0.727)}
ACTIVITY = ("rest_s", "graze_s", "walk_s")
BUDGET_TAU_S = 8 * 3600
BUDGET_GAIN = 6.0

HEAT_S = 10 * 3600
CALVING_RESTLESS_S = 6 * 3600


def linked_radios(radios):
    return [r[1:] for r in radios if r[0] == "house"]


LORA_RANGE_M = 5000


STAY_OUT_CHANCE = 0.08


CLOCK = {"mode": None}


def put_json(server, path, body):
    req = urllib.request.Request(server.rstrip("/") + path, method="PUT", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=3).close()


def in_window(t, frm, to):
    if CLOCK["mode"]:
        return CLOCK["mode"] == "night"
    lt = time.localtime(t)
    now = lt.tm_hour * 60 + lt.tm_min
    a, b = (int(x.split(":")[0]) * 60 + int(x.split(":")[1]) for x in (frm, to))
    return a <= now < b if a <= b else now >= a or now < b


def point_in_poly(x, y, poly):
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def random_in_poly(poly, rng, shrink=0.8):
    cx, cy = centroid(poly)
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    for _ in range(200):
        x, y = rng.uniform(min(xs), max(xs)), rng.uniform(min(ys), max(ys))
        if point_in_poly(x, y, poly):
            return cx + (x - cx) * shrink, cy + (y - cy) * shrink
    return cx, cy


def centroid(poly):
    return sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly)


def diurnal_weights(hour):
    night = hour < 5 or hour >= 22
    dawn_dusk = 5 <= hour < 9 or 17 <= hour < 21
    return {
        "lying": 6 if night else 2,
        "ruminating": 2,
        "grazing": 1 if night else (6 if dawn_dusk else 3),
        "walking": 0.2 if night else 0.8,
    }


class Cow:
    def __init__(self, n, farm, rng):
        self.rng = rng
        self.farm = farm
        self.id = f"SIM-{n:04d}"
        self.name = NAMES[(n - 1) % len(NAMES)] + (f" {n}" if n > len(NAMES) else "")
        self.breed = rng.choice(BREEDS)
        self.zone_id = None
        r = farm["radius"] * math.sqrt(rng.random()) * 0.8
        a = rng.uniform(0, 2 * math.pi)
        self.x, self.y = r * math.cos(a), r * math.sin(a)
        self.heading = rng.uniform(0, 2 * math.pi)
        self.state, self.state_left = "lying", rng.uniform(0, 3600)
        self.speed = 0.0
        self.temp_base = rng.gauss(33.0, 0.6)
        self.pace = rng.uniform(0.8, 1.2)
        self.restless = rng.uniform(0.8, 1.25)
        self.rest_target = 0.55 - 0.2 * (self.restless - 1)
        self.rest_avg = self.rest_target
        self.batt_mv = rng.randint(4050, 4180)
        self.seq = int(time.time() * 10000)
        self.pending = []
        self.escaped = self.sick = self.offline = self.gps_fail = False
        self.lame = self.cast = self.collar_off = False
        self.sick_level = 1.0
        self.heat_until, self.calving_at, self.iso_spot, self._t = 0.0, None, None, 0.0
        self.next_due = 0.0
        self.sent = self.failed = 0
        self.target = None
        self.counts = [0.0, 0.0, 0.0]
        self.clf_rng = random.Random(n)
        self.make_spots()

    def area(self):
        z = self.farm["zones"].get(self.zone_id)
        return z["poly"] if z else None

    def inside(self):
        poly = self.area()
        return point_in_poly(self.x, self.y, poly) if poly else math.hypot(self.x, self.y) <= self.farm["radius"]

    def home(self):
        poly = self.area()
        return centroid(poly) if poly else (0.0, 0.0)

    def make_spots(self):
        poly, rng = self.area(), self.rng
        if poly:
            shared = self.farm["zones"][self.zone_id]["spots"]
            personal = random_in_poly(poly, rng, 0.7)
        else:
            shared = self.farm["spots"]
            R = self.farm["radius"]
            personal = (rng.uniform(-1, 1) * R * 0.7, rng.uniform(-1, 1) * R * 0.7)
        self.spots = rng.sample(shared, min(2, len(shared))) + [personal]
        self.target = None

    def assign_zone(self, zone_id, place=False):
        self.zone_id = zone_id
        self.make_spots()
        if place and self.area():
            self.x, self.y = random_in_poly(self.area(), self.rng)

    def restless_now(self):
        t = self._t
        return t < self.heat_until or (self.calving_at is not None and t < self.calving_at + CALVING_RESTLESS_S)

    def start_heat(self, t):
        self.heat_until, self.state_left = t + HEAT_S, 0

    def start_calving(self, t):
        self.calving_at, self.state_left = t, 0

    def isolate(self):
        poly, R = self.area(), self.farm["radius"]
        shared = self.farm["zones"][self.zone_id]["spots"] if poly else self.farm["spots"]
        cands = [random_in_poly(poly, self.rng, 0.9) if poly else
                 (lambda r, a: (r * math.cos(a), r * math.sin(a)))(R * 0.9 * math.sqrt(self.rng.random()),
                                                                    self.rng.uniform(0, 2 * math.pi))
                 for _ in range(60)]
        self.iso_spot = max(cands, key=lambda p: min(math.hypot(p[0] - q[0], p[1] - q[1]) for q in shared))
        self.spots, self.target = [self.iso_spot], None

    def well(self):
        self.sick = self.lame = self.cast = self.collar_off = False
        self.heat_until, self.calving_at, self.iso_spot = 0.0, None, None
        self.make_spots()

    def _new_state(self, hour):
        w = diurnal_weights(hour)
        lvl = self.sick_level if self.sick else 0.0
        if lvl:
            flat = {k: sum(diurnal_weights(h)[k] for h in range(24)) / 24 for k in w}
            w = {k: (1 - 0.7 * lvl) * w[k] + 0.7 * lvl * flat[k] for k in w}
            w["lying"] *= 3 ** lvl
            w["walking"] *= 0.2 ** lvl
            w["grazing"] *= 0.4 ** lvl
        if self.lame and not lvl:
            w["lying"] *= 2.5
            w["walking"] *= 0.25
            w["grazing"] *= 0.8
        if not self.lame and lvl < 1:
            f = math.exp(BUDGET_GAIN * (1 - lvl) * (self.rest_target - self.rest_avg))
            w["lying"] *= f
            w["ruminating"] *= f
            w["grazing"] /= f
        w["walking"] *= self.restless
        restless = self.restless_now()
        if restless:
            w["walking"] *= 8
            w["lying"] *= 0.4
        self.state = self.rng.choices(list(w), weights=list(w.values()))[0]
        lo, hi = STATES[self.state][1]
        self.state_left = self.rng.uniform(lo, hi) * ((2 if self.state == "walking" else 0.5) if restless else 1)
        slo, shi = STATES[self.state][0]
        self.speed = self.rng.uniform(slo, shi) * self.pace * (0.6 if self.lame else 1)
        self.turn = self.rng.gauss(0, 0.004)
        self.target = self.rng.choice(self.spots) if self.state == "walking" and not restless else None
        if self.state in ("lying", "ruminating") and not (self.sick or self.lame or restless) and self.rng.random() < 0.75:
            spot = self.rng.choice(self.spots)
            if math.hypot(spot[0] - self.x, spot[1] - self.y) > 30:
                self.state, self.target, self.state_left = "walking", spot, 1800
                self.speed = self.rng.uniform(*STATES["walking"][0]) * self.pace

    def step(self, dt, ts):
        hour = time.localtime(ts).tm_hour
        t = ts
        if self.collar_off:
            self.counts[0] += dt
            return
        if self.calving_at is not None and ts >= self.calving_at + CALVING_RESTLESS_S and self.iso_spot is None:
            self.isolate()
        while dt > 0:
            h = min(dt, 10.0)
            dt -= h
            t += h
            self._t = t
            if self.cast:
                self.state, self.speed = "lying", 0.0
            self.counts[self.clf_rng.choices((0, 1, 2), CLASSIFIER[REPORTED[self.state]])[0]] += h
            self.rest_avg += h / BUDGET_TAU_S * ((REPORTED[self.state] == "rest") - self.rest_avg)
            if self.cast:
                continue
            spot = None if self.escaped or self.iso_spot or self.restless_now() else self.sleep_spot(t)
            self._mode = None
            if spot:
                sx, sy, r = spot
                d = math.hypot(sx - self.x, sy - self.y)
                self._mode = "going to sleep area"
                if d <= r * 0.6:
                    self._mode = "sleeping"
                    self.state, self.speed, self.state_left, self.target = "lying", 0.0, 600, None
                    continue
                self.state, self.speed, self.state_left = "walking", 0.75 * self.pace, 600
                diff = (math.atan2(sy - self.y, sx - self.x) - self.heading + math.pi) % (2 * math.pi) - math.pi
                self.heading += max(-0.05 * h, min(0.05 * h, diff))
                step = min(self.speed * h, d)
                self.x += math.cos(self.heading) * step
                self.y += math.sin(self.heading) * step
                continue
            self.state_left -= h
            if self.state_left <= 0:
                self._new_state(hour)
            hx, hy = self.home()
            self.turn = 0.97 * getattr(self, "turn", 0.0) + self.rng.gauss(0, 0.0025 if self.state == "grazing" else 0.0012)
            goal = None
            if self.escaped:
                self.state, self.speed = "walking", 0.7 * self.pace
                goal = math.atan2(self.y - hy, self.x - hx)
            elif not self.inside():
                self._mode = "heading back in"
                goal = math.atan2(hy - self.y, hx - self.x)
                self.speed = max(self.speed, 0.4 * self.pace)
            elif self.target:
                tx, ty = self.target
                if math.hypot(tx - self.x, ty - self.y) < 15:
                    self.target = None
                    self.state = self.rng.choice(("lying", "lying", "ruminating", "grazing"))
                    self.speed = STATES[self.state][0][1] * 0.3
                    self.state_left = self.rng.uniform(*STATES[self.state][1])
                    continue
                goal = math.atan2(ty - self.y, tx - self.x)
            if goal is None:
                self.heading += self.turn * h
            else:
                diff = (goal - self.heading + math.pi) % (2 * math.pi) - math.pi
                max_turn = 0.05 * h
                self.heading += max(-max_turn, min(max_turn, diff)) + self.turn * h * 0.3
            if self.state == "grazing":
                self.speed = max(0.0, min(0.15, self.speed + self.rng.gauss(0, 0.01)))
            self.x += math.cos(self.heading) * self.speed * h
            self.y += math.sin(self.heading) * self.speed * h
        self.batt_mv = max(3300.0, self.batt_mv - (t - ts) / 86400 * 3)

    def intent(self):
        if self.collar_off:
            return "collar fell off"
        if self.cast:
            return "cast, can't get up"
        if self.escaped:
            return "escaping the farm"
        state = {"lying": "resting", "ruminating": "ruminating", "grazing": "grazing",
                             "walking": "wandering"}[self.state]
        if self.calving_at is not None:
            return "off alone to calve" if self.iso_spot else "restless, about to calve"
        if self.iso_spot:
            return "going off alone"
        if self.restless_now():
            return "in heat, roaming"
        mode = getattr(self, "_mode", None)
        if mode:
            return mode
        if self.state == "walking" and self.target:
            state = "walking to a favourite spot"
        return f"sick, {state}" if self.sick else f"lame, {state}" if self.lame else state

    def sleep_spot(self, t):
        spots = [s for s in self.farm.get("sleep", []) if in_window(t, s[3], s[4])]
        if not spots:
            return None
        night = time.strftime("%Y-%m-%d", time.localtime(t - 12 * 3600))
        if getattr(self, "_night", None) != night:
            self._night = night
            self.stays_out = self.rng.random() < STAY_OUT_CHANCE
        if self.stays_out:
            return None
        return min(((x, y, r) for x, y, r, _, _ in spots), key=lambda p: math.hypot(p[0] - self.x, p[1] - self.y))

    def reading(self, ts):
        self.seq += 1
        hour = time.localtime(ts).tm_hour + time.localtime(ts).tm_min / 60
        air = 4 * math.sin((hour - 9) / 24 * 2 * math.pi)
        temp = self.temp_base + 0.4 * air + (0.8 if self.state == "lying" else 0)
        temp += (2.0 * self.sick_level if self.sick else 0) + (2.5 if self.farm.get("heatwave") else 0) + self.rng.gauss(0, 0.15)
        if self.collar_off:
            temp = 16 + 1.5 * air + (2.5 if self.farm.get("heatwave") else 0) + self.rng.gauss(0, 0.3)
        r = {"v": 1, "collar_id": self.id, "seq": self.seq, "ts": int(ts),
             "temp_c": round(temp, 1), "batt_mv": round(self.batt_mv),
             **{k: round(v) for k, v in zip(ACTIVITY, self.counts)}}
        self.counts = [0.0, 0.0, 0.0]
        fix = not self.gps_fail and self.rng.random() > 0.03
        if fix:
            lat0, lon0 = self.farm["lat"], self.farm["lon"]
            last = getattr(self, "_noise_ts", ts)
            a = math.exp(-max(ts - last, 0) / 90)
            self._noise_ts = ts
            self.hdop = max(0.6, min(3.0, a * getattr(self, "hdop", 1.2) + (1 - a) * 1.2 + self.rng.gauss(0, 0.15)))
            hdop = round(self.hdop, 1)
            sd = 2.0 * hdop * math.sqrt(1 - a * a)
            self.nx = a * getattr(self, "nx", 0.0) + self.rng.gauss(0, sd)
            self.ny = a * getattr(self, "ny", 0.0) + self.rng.gauss(0, sd)
            nx, ny = self.nx, self.ny
            r.update(fix=True, hdop=hdop, sats=self.rng.randint(6, 14),
                     lat=round(lat0 + (self.y + ny) / 111320, 6),
                     lon=round(lon0 + (self.x + nx) / (111320 * math.cos(math.radians(lat0))), 6),
                     alt=round(self.farm["alt"] + (0.05 if self.collar_off else COLLAR_H.get(self.state, 1.4))
                               + self.rng.gauss(0, self.farm["alt_noise"] * hdop), 2))
        else:
            r.update(fix=False, lat=None, lon=None)
        return r


def post(server, payload, timeout=3):
    req = urllib.request.Request(server.rstrip("/") + "/api/telemetry",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, OSError):
        return None


def farm_center(server):
    try:
        with urllib.request.urlopen(server.rstrip("/") + "/api/farm", timeout=3) as r:
            return json.load(r)["center"]
    except (urllib.error.URLError, OSError, ValueError, KeyError):
        print("could not get farm centre from server; using 39.5,-8.0 (pass --center lat,lon)")
        return 39.5, -8.0


def known_cows(server):
    try:
        with urllib.request.urlopen(server.rstrip("/") + "/api/cows", timeout=3) as r:
            return {c["collar_id"]: c for c in json.load(r)}
    except (urllib.error.URLError, OSError, ValueError, KeyError):
        return {}


def put_profile(server, cow, known):
    born = time.strftime("%Y-%m-%d", time.localtime(time.time() - cow.rng.uniform(2, 10) * 365.25 * 86400))
    body = {k: v for k, v in (("name", cow.name), ("breed", cow.breed), ("birth_date", born)) if not known.get(k)}
    if not body:
        return
    req = urllib.request.Request(f"{server.rstrip('/')}/api/cows/{cow.id}",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="PUT")
    try:
        urllib.request.urlopen(req, timeout=3).close()
    except (urllib.error.URLError, OSError):
        pass


def flush(server, cow):
    while cow.pending:
        code = post(server, cow.pending[0])
        if code in (200, 201):
            cow.pending.pop(0)
            cow.sent += 1
        elif code == 400:
            print(f"\n[{cow.id}] server rejected reading: dropping it")
            cow.pending.pop(0)
        else:
            cow.failed += 1
            return False
    return True


class Herd:
    def __init__(self, args):
        self.a = args
        self.rng = random.Random(args.seed)
        lat, lon = map(float, args.center.split(",")) if args.center else farm_center(args.server)
        R = args.radius
        spots = [(self.rng.uniform(-R, R) * 0.7, self.rng.uniform(-R, R) * 0.7) for _ in range(args.spots)]
        self.farm = {"lat": lat, "lon": lon, "alt": args.alt, "radius": R, "spots": spots,
                     "alt_noise": args.alt_noise, "zones": {}, "house": None}
        self.cows = {}
        self.lock = threading.Lock()
        self.last_ts = {}
        self.next_sync = 0.0
        self.live, self.next_live, self.next_intents = None, 0.0, 0.0
        self.sync_features()
        self.known = known_cows(args.server)
        self.add(args.cows)

    def to_xy(self, lat, lon):
        lat0, lon0 = self.farm["lat"], self.farm["lon"]
        return (lon - lon0) * 111320 * math.cos(math.radians(lat0)), (lat - lat0) * 111320

    def sync_features(self):
        self.next_sync = time.time() + 30
        try:
            with urllib.request.urlopen(self.a.server.rstrip("/") + "/api/features", timeout=3) as r:
                feats = json.load(r)
        except (urllib.error.URLError, OSError, ValueError):
            return
        zones, radios, sleep = {}, [], []
        for f in feats:
            if f["kind"] in ("perimeter", "zone") and f["geom"] == "polygon":
                poly = [self.to_xy(*p) for p in f["coords"]]
                old = self.farm["zones"].get(f["id"])
                spots = (old["spots"] if old and old["poly"] == poly
                         else [random_in_poly(poly, self.rng, 0.7) for _ in range(self.a.spots)])
                zones[f["id"]] = {"name": f["name"] or f"perimeter {f['id']}", "poly": poly, "spots": spots}
            elif f["kind"] == "sleep" and f["geom"] == "point":
                x, y = self.to_xy(*f["coords"][0])
                pr = {"radius_m": 40, "from": "21:00", "to": "06:00", **(f.get("props") or {})}
                sleep.append((x, y, pr["radius_m"], str(pr["from"]), str(pr["to"])))
            elif f["kind"] == "house" and f["geom"] == "point":
                x, y = self.to_xy(*f["coords"][0])
                radios.append((f["kind"], x, y, (f.get("props") or {}).get("range_m", LORA_RANGE_M)))
        self.farm["house"] = next((r[1:] for r in radios if r[0] == "house"), None)
        self.farm["sleep"] = sleep
        self.farm["radios"] = linked_radios(radios)
        changed = {k for k in zones if self.farm["zones"].get(k, {}).get("poly") != zones[k]["poly"]}
        gone = set(self.farm["zones"]) - set(zones)
        self.farm["zones"] = zones
        with self.lock:
            for c in self.cows.values():
                if c.zone_id in gone or (c.zone_id is None and zones):
                    c.assign_zone(self.pick_zone())
                elif c.zone_id in changed:
                    c.make_spots()

    def pick_zone(self):
        if not self.farm["zones"]:
            return None
        count = {z: 0 for z in self.farm["zones"]}
        for c in self.cows.values():
            if c.zone_id in count:
                count[c.zone_id] += 1
        return min(sorted(count), key=lambda z: count[z])

    def in_wifi(self, c):
        return not self.a.wifi or any(math.hypot(c.x - x, c.y - y) <= r for x, y, r in self.farm.get("radios", []))

    def add(self, n):
        with self.lock:
            start = len(self.cows) + 1
            for i in range(start, start + n):
                c = Cow(i, self.farm, random.Random(self.rng.random()))
                c.assign_zone(self.pick_zone(), place=True)
                k = self.known.get(c.id, {})
                if k.get("last_lat") is not None:
                    c.x, c.y = self.to_xy(k["last_lat"], k["last_lon"])
                c.next_due = time.time() + self.rng.uniform(0, self.a.interval)
                self.cows[c.id] = c
                self.last_ts[c.id] = time.time()
                put_profile(self.a.server, c, self.known.get(c.id, {}))
        return start

    def backfill(self, hours):
        now = time.time()
        print(f"backfilling {hours} h of history for {len(self.cows)} cows ...", flush=True)
        for c in self.cows.values():
            ts = now - hours * 3600
            while ts < now:
                c.step(self.a.interval_backfill, ts)
                ts += self.a.interval_backfill
                c.pending.append(c.reading(ts))
                if len(c.pending) >= 50:
                    flush(self.a.server, c)
            flush(self.a.server, c)
            self.last_ts[c.id] = now
        print("backfill done", flush=True)

    def poll_live(self):
        self.next_live = time.time() + 1
        try:
            with urllib.request.urlopen(self.a.server.rstrip("/") + "/api/sim", timeout=2) as r:
                st = json.load(r)
            if st.get("clock") != CLOCK["mode"]:
                put_json(self.a.server, "/api/sim", {"clock": CLOCK["mode"]})
        except (urllib.error.URLError, OSError, ValueError):
            return
        live = st.get("live")
        if live != self.live and live in self.cows:
            self.cows[live].next_due = 0
        self.live = live

    def tick(self):
        now = time.time()
        if now >= self.next_sync:
            self.sync_features()
        if now >= getattr(self, "next_live", 0):
            self.poll_live()
        with self.lock:
            due = [c for c in self.cows.values() if c.next_due <= now]
        for c in due:
            c.step(now - self.last_ts[c.id], now)
            self.last_ts[c.id] = now
            live = c.id == getattr(self, "live", None)
            c.next_due = now + (1 if live else self.a.interval * self.rng.uniform(0.95, 1.05))
            if c.offline:
                c.counts = [0.0, 0.0, 0.0]
                continue
            c.pending.append(c.reading(now))
            del c.pending[:-500]
            if live or self.in_wifi(c):
                flush(self.a.server, c)
        if now >= self.next_intents:
            self.next_intents = now + 2
            with self.lock:
                intents = {c.id: ("collar offline" if c.offline else c.intent()) for c in self.cows.values()}
            try:
                put_json(self.a.server, "/api/sim", {"intents": intents})
            except (urllib.error.URLError, OSError, ValueError):
                pass


HELP = """commands (ID = SIM-0003 or just 3, 'all' works too):
  list                 table of all cows
  show ID              one cow in detail
  escape ID / home ID  cow walks out of the farm / is brought back
  sick ID / heal ID    lethargic + raised temperature / back to normal
  off ID / on ID       collar goes silent / back online (buffered data is sent)
  gpsfail ID / gpsok ID  no GNSS fix / fixes again
  heat ID              in heat (oestrus) for 10 h: restless, walks ~2-4x more
  lame ID              lame: rests more, walks less and slowly (until `well`)
  calving ID           restless for 6 h, then walks off alone and lies down there
  isolate ID           walks off alone and keeps away from the herd
  cast ID              down and can't get up (stays in one spot)
  collaroff ID / collaron ID  collar falls off (lies still at air temperature) / refitted
  battlow ID           collar battery drops to 3.42 V
  well ID              clear heat / lame / calving / isolate / cast / collar-off / sick
  heatwave on|off      the whole herd's collars run ~2.5 C warmer
  time day|night|auto  force sleep time on/off for the herd and the server (auto = real clock)
  add N                add N new cows (spread over the perimeters)
  perimeters           list perimeters and how many cows are in each (alias: zones)
  move ID P            put cow(s) in perimeter P (number from `perimeters`)
  quit"""


def resolve(herd, arg):
    if arg == "all":
        return list(herd.cows.values())
    cid = arg if arg.upper().startswith("SIM-") else f"SIM-{int(arg):04d}" if arg.isdigit() else arg
    c = herd.cows.get(cid.upper())
    if not c:
        print(f"no cow {arg}")
    return [c] if c else []


def repl(herd, stop):
    flags = {"escape": ("escaped", True), "home": ("escaped", False),
             "sick": ("sick", True), "heal": ("sick", False),
             "off": ("offline", True), "on": ("offline", False),
             "gpsfail": ("gps_fail", True), "gpsok": ("gps_fail", False),
             "lame": ("lame", True), "cast": ("cast", True),
             "collaroff": ("collar_off", True), "collaron": ("collar_off", False)}
    actions = {"heat": lambda c: c.start_heat(time.time()),
               "calving": lambda c: c.start_calving(time.time()),
               "isolate": lambda c: c.isolate(),
               "battlow": lambda c: setattr(c, "batt_mv", 3420),
               "well": lambda c: c.well()}
    print(HELP)
    while not stop.is_set():
        try:
            line = input("sim> ").split()
        except EOFError:
            stop.wait()
            return
        if not line:
            continue
        cmd, args = line[0].lower(), line[1:]
        if cmd in ("quit", "exit"):
            stop.set()
        elif cmd == "help":
            print(HELP)
        elif cmd == "list":
            print(f"{'id':10} {'name':14} {'state':11} {'zone':16} {'in':>3} {'seq':>5} {'buf':>4} {'batt':>5} flags")
            for c in herd.cows.values():
                fl = ",".join(k for k in ("escaped", "sick", "offline", "gps_fail", "lame", "cast", "collar_off")
                              if getattr(c, k)) + (",heat" if c.heat_until > time.time() else "") + (
                    ",calving" if c.calving_at else ",isolated" if c.iso_spot else "")
                zn = herd.farm["zones"].get(c.zone_id, {}).get("name", "-")
                print(f"{c.id:10} {c.name[:14]:14} {c.state:11} {zn[:16]:16} {'yes' if c.inside() else 'no':>3} "
                      f"{c.seq:5} {len(c.pending):4} {c.batt_mv:5} {fl}")
        elif cmd == "show" and args:
            for c in resolve(herd, args[0]):
                print({k: v for k, v in vars(c).items() if k not in ("rng", "farm", "pending")})
        elif cmd in flags and args:
            attr, val = flags[cmd]
            for c in resolve(herd, args[0]):
                setattr(c, attr, val)
                if cmd == "home":
                    c.x, c.y = c.home()
                print(f"{c.id} {attr}={val}")
        elif cmd in actions and args:
            for c in resolve(herd, args[0]):
                actions[cmd](c)
                print(f"{c.id} {cmd}")
        elif cmd == "heatwave":
            herd.farm["heatwave"] = not args or args[0] != "off"
            print(f"heatwave {'on' if herd.farm['heatwave'] else 'off'}")
        elif cmd == "time" and args and args[0] in ("day", "night", "auto"):
            CLOCK["mode"] = None if args[0] == "auto" else args[0]
            print(f"time {args[0]} (the server follows within a second)")
        elif cmd in ("perimeters", "zones"):
            herd.sync_features()
            for zid, z in herd.farm["zones"].items():
                n = sum(c.zone_id == zid for c in herd.cows.values())
                print(f"  {zid:3}  {z['name']:24} {n} cows")
            if not herd.farm["zones"]:
                print("  no perimeters on the server; cows use the circle around the centre")
        elif cmd == "move" and len(args) == 2 and args[1].isdigit():
            if int(args[1]) not in herd.farm["zones"]:
                print("unknown perimeter; see `perimeters`")
                continue
            for c in resolve(herd, args[0]):
                c.assign_zone(int(args[1]))
                print(f"{c.id} -> {herd.farm['zones'][int(args[1])]['name']} (walking there)")
        elif cmd == "add":
            n = int(args[0]) if args and args[0].isdigit() else 1
            first = herd.add(n)
            print(f"added SIM-{first:04d} .. SIM-{first + n - 1:04d}")
        else:
            print("unknown command; type help")


def main():
    ap = argparse.ArgumentParser(description="CowTie herd simulator")
    ap.add_argument("--server", default="http://127.0.0.1:8000",
                    help="server base URL, e.g. http://192.168.1.20:8000 from another PC")
    ap.add_argument("--cows", type=int, default=10)
    ap.add_argument("--interval", type=float, default=60, help="seconds between readings per cow (the cow open in the dashboard: 1 s)")
    ap.add_argument("--backfill", type=float, default=0, help="hours of history to send at start-up")
    ap.add_argument("--interval-backfill", type=float, default=300, help="reading interval used for backfill")
    ap.add_argument("--center", default=None, help="farm centre lat,lon (default: ask the server)")
    ap.add_argument("--radius", type=float, default=300, help="farm radius in metres")
    ap.add_argument("--alt", type=float, default=5)
    ap.add_argument("--spots", type=int, default=3, help="herd favourite spots per zone (shade, water...)")
    ap.add_argument("--alt-noise", type=float, default=0.25,
                    help="GNSS vertical noise per unit hdop, metres (real cheap modules: ~1.5-3)")
    ap.add_argument("--lora", "--wifi", dest="wifi", action="store_true",
                    help="collars only upload within the house LoRa gateway's range_m (buffer otherwise)")
    ap.add_argument("--seed", type=int, default=None, help="fix the random seed for repeatable herds")
    a = ap.parse_args()

    herd = Herd(a)
    print(f"{len(herd.cows)} cows -> {a.server} every {a.interval:g}s", flush=True)
    if a.backfill:
        herd.backfill(a.backfill)
    stop = threading.Event()
    threading.Thread(target=repl, args=(herd, stop), daemon=True).start()
    try:
        while not stop.is_set():
            herd.tick()
            stop.wait(0.2)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

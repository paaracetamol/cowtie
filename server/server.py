"""CowTie PoC server: collar ingest API + dashboard. Stdlib only.

Run:  python3 server/server.py [--host 0.0.0.0] [--port 8000] [--db cowtie.db]
"""
import argparse
import json
import math
import mimetypes
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

STATIC = Path(__file__).parent / "static"
SCHEMA = """
CREATE TABLE IF NOT EXISTS cow (
    collar_id  TEXT PRIMARY KEY,
    name       TEXT,
    breed      TEXT,
    birth_date TEXT,
    notes      TEXT
);
CREATE TABLE IF NOT EXISTS reading (
    collar_id TEXT    NOT NULL REFERENCES cow(collar_id),
    seq       INTEGER NOT NULL,
    ts        INTEGER NOT NULL,
    rx_ts     INTEGER NOT NULL,
    fix       INTEGER NOT NULL,
    lat REAL, lon REAL, alt REAL, hdop REAL, sats INTEGER,
    temp_c REAL, batt_mv INTEGER,
    rest_s INTEGER, graze_s INTEGER, walk_s INTEGER,      -- accelerometer seconds since the previous reading
    PRIMARY KEY (collar_id, seq)
);
CREATE INDEX IF NOT EXISTS reading_cow_ts ON reading (collar_id, ts);
CREATE TABLE IF NOT EXISTS health_event (
    id        INTEGER PRIMARY KEY,
    collar_id TEXT    NOT NULL REFERENCES cow(collar_id),
    ts        INTEGER NOT NULL,
    kind      TEXT    NOT NULL,
    value     REAL,                                         -- milk: kg; optional for the other kinds
    notes     TEXT
);
CREATE INDEX IF NOT EXISTS health_event_cow_ts ON health_event (collar_id, ts);
CREATE TABLE IF NOT EXISTS alert (
    id         INTEGER PRIMARY KEY,
    collar_id  TEXT REFERENCES cow(collar_id),               -- NULL = the whole herd (heat stress)
    kind       TEXT    NOT NULL,                            -- see ALERT_INFO
    severity   TEXT    NOT NULL CHECK (severity IN ('watch', 'act')),
    reason     TEXT,
    action     TEXT,
    opened     INTEGER NOT NULL,
    last_seen  INTEGER NOT NULL,                            -- last time the condition was still true
    closed     INTEGER,                                     -- NULL = open
    verdict    TEXT CHECK (verdict IN ('real', 'false', 'known')),  -- the farmer's label, for retuning Z_ALERT
    verdict_note TEXT,
    verdict_ts INTEGER
);
CREATE INDEX IF NOT EXISTS alert_open ON alert (closed, collar_id);
CREATE INDEX IF NOT EXISTS alert_cow ON alert (collar_id, opened);
CREATE TABLE IF NOT EXISTS feature (
    id     INTEGER PRIMARY KEY,
    kind   TEXT NOT NULL,                                   -- free label: perimeter, river, shade, water...
    geom   TEXT NOT NULL CHECK (geom IN ('polygon', 'line', 'point')),
    name   TEXT,
    coords TEXT NOT NULL,                                   -- JSON [[lat, lon], ...]
    props  TEXT NOT NULL DEFAULT '{}'                       -- JSON, free: {"width_m": 30}, {"range_m": 150}...
);
"""
PROFILE_FIELDS = ("name", "breed", "birth_date", "notes")
ACTIVITY = ("rest_s", "graze_s", "walk_s")  # collar classifier output, see model/train_activity.py
# health log, entered by hand. milk = kg (same-day entries add up, so log each milking or the day total)
HEALTH_KINDS = ("milk", "vet", "treatment", "heat", "calving", "lame", "note")
NEED_POINTS = {"polygon": 3, "line": 2, "point": 1}


FARM_FILE = Path(__file__).parent / "farm.json"


class BadRequest(Exception):
    pass


# ---------- validation ----------

def _num(d, key, lo, hi, required=False, cast=float):
    v = d.get(key)
    if v is None:
        if required:
            raise BadRequest(f"{key} is required")
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise BadRequest(f"{key} must be a number")
    if not (lo <= v <= hi):
        raise BadRequest(f"{key} out of range [{lo}, {hi}]")
    return cast(v)


def parse_reading(d):
    if not isinstance(d, dict):
        raise BadRequest("body must be a JSON object")
    if d.get("v") != 1:
        raise BadRequest("unsupported payload version")
    cid = d.get("collar_id")
    if not isinstance(cid, str) or not (1 <= len(cid) <= 32):
        raise BadRequest("collar_id must be a 1-32 char string")
    fix = d.get("fix")
    if not isinstance(fix, bool):
        raise BadRequest("fix must be true/false")
    r = {
        "collar_id": cid,
        "seq": _num(d, "seq", 0, 2**53, True, int),
        "ts": _num(d, "ts", 1_600_000_000, 4_000_000_000, True, int),
        "fix": int(fix),
        "lat": _num(d, "lat", -90, 90, fix),
        "lon": _num(d, "lon", -180, 180, fix),
        "alt": _num(d, "alt", -500, 9000),
        "hdop": _num(d, "hdop", 0, 100),
        "sats": _num(d, "sats", 0, 99, cast=int),
        "temp_c": _num(d, "temp_c", -50, 80),
        "batt_mv": _num(d, "batt_mv", 0, 6000, cast=int),
        **{k: _num(d, k, 0, 7 * 86400, cast=int) for k in ACTIVITY},
    }
    if not fix:
        r["lat"] = r["lon"] = None
    return r


def parse_feature(d):
    if not isinstance(d, dict):
        raise BadRequest("body must be a JSON object")
    geom, kind, name, coords = d.get("geom"), d.get("kind"), d.get("name"), d.get("coords")
    props = d.get("props") or {}
    if geom not in NEED_POINTS:
        raise BadRequest("geom must be 'polygon', 'line' or 'point'")
    if (not isinstance(props, dict) or len(json.dumps(props)) > 2000
            or not all(isinstance(v, (str, int, float, bool)) or v is None for v in props.values())):
        raise BadRequest("props must be a small flat JSON object")
    if not isinstance(kind, str) or not (1 <= len(kind) <= 32):
        raise BadRequest("kind must be a 1-32 char string")
    if name is not None and (not isinstance(name, str) or len(name) > 100):
        raise BadRequest("name must be a string up to 100 chars")
    need = NEED_POINTS[geom]
    most = 1 if geom == "point" else 5000
    if not isinstance(coords, list) or not (need <= len(coords) <= most):
        raise BadRequest(f"coords must be a list of {need}-{most} [lat, lon] points")
    pts = []
    for p in coords:
        if (not isinstance(p, list) or len(p) != 2
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in p)
                or not (-90 <= p[0] <= 90 and -180 <= p[1] <= 180)):
            raise BadRequest("each point must be [lat, lon]")
        pts.append([round(p[0], 7), round(p[1], 7)])
    return {"kind": kind, "geom": geom, "name": name, "coords": pts, "props": props}


# ---------- geo ----------

def haversine_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6371000 * math.asin(math.sqrt(a))


def track_distance_m(points, max_speed=2.0, max_hdop=5.0):
    """points: [(ts, lat, lon, hdop)] sorted by ts. Drops poor fixes and GPS jumps."""
    total, prev = 0.0, None
    for ts, lat, lon, hdop in points:
        if lat is None or (hdop is not None and hdop > max_hdop):
            continue
        if prev:
            d = haversine_m(prev[1], prev[2], lat, lon)
            dt = max(ts - prev[0], 1)
            if d / dt > max_speed:  # ponytail: naive jump filter; Kalman if tracks look noisy
                continue
            total += d
        prev = (ts, lat, lon)
    return total


# ---------- "cow down" detection (GNSS only) ----------
# A cow lying down = collar stops moving AND drops ~0.8 m (neck height standing ~1.4 m, lying ~0.6 m).
# Stillness is the main signal (GNSS fencing products classify lying from >=2 still fixes);
# the altitude drop only raises or lowers confidence. Cheap GNSS vertical error is metres, so this is a
# GUESS. The accelerometer (ARCHITECTURE.md) replaces it later.
COLLAR_DROP_M = 0.8      # expected altitude drop when lying
STILL_M = 12.0           # max movement between fixes to count as "still" (+ hdop noise)
REST_MIDPOINT_MIN = 30   # ponytail: guessed; short down = more likely eating/ruminating, long = rest. Tune with labels.


def _sigmoid(x):
    return 1 / (1 + math.exp(-max(-50, min(50, x))))


def down_episodes(rows):
    """rows: readings (ts, fix, lat, lon, alt, hdop) sorted by ts -> list of 'cow down' episodes."""
    fx = [r for r in rows if r["fix"] and r["lat"] is not None and (r["hdop"] is None or r["hdop"] <= 5)]
    if len(fx) < 3:
        return []
    gaps = sorted(b["ts"] - a["ts"] for a, b in zip(fx, fx[1:]))
    step = max(gaps[len(gaps) // 2], 1)
    alts = sorted(r["alt"] for r in fx if r["alt"] is not None)
    standing = alts[int(len(alts) * 0.75)] if len(alts) >= 5 else None  # cows are up most of the day

    scored = []
    for i, r in enumerate(fx):
        nb = fx[i - 1] if i else fx[1]
        thr = STILL_M + 2.5 * (r["hdop"] or 1)
        still = haversine_m(r["lat"], r["lon"], nb["lat"], nb["lon"]) < thr
        win = [x["alt"] for x in fx[max(0, i - 1):i + 2] if x["alt"] is not None]
        if standing is None or not win:
            drop, p_alt = None, 0.5
        else:
            drop = standing - sorted(win)[len(win) // 2]
            p_alt = _sigmoid((drop - COLLAR_DROP_M / 2) / 0.15)
        scored.append((r, drop, p_alt if still else 0.0))

    eps, cur = [], []
    for item in scored + [None]:
        if item and item[2] >= 0.5 and (not cur or item[0]["ts"] - cur[-1][0]["ts"] <= 3 * step):
            cur.append(item)
            continue
        if cur:
            dur = cur[-1][0]["ts"] - cur[0][0]["ts"] + step
            # the collar's accelerometer says what she did while down; bout length is only the fallback
            rest = sum(x[0].get("rest_s") or 0 for x in cur[1:])
            graze = sum(x[0].get("graze_s") or 0 for x in cur[1:])
            p_rest = rest / (rest + graze) if rest + graze > 0 else _sigmoid((dur / 60 - REST_MIDPOINT_MIN) / 8)
            drops = [d for _, d, _ in cur if d is not None]
            eps.append({
                "label": "cow down",
                "start": cur[0][0]["ts"], "end": cur[-1][0]["ts"] + step, "duration_s": dur,
                "lat": round(sum(x[0]["lat"] for x in cur) / len(cur), 7),
                "lon": round(sum(x[0]["lon"] for x in cur) / len(cur), 7),
                "readings": len(cur),
                # more still fixes in a row = more believable; a single 5-min fix is at most 50% sure
                "confidence": round(sum(x[2] for x in cur) / len(cur) * (1 - 0.5 ** len(cur)), 2),
                "alt_drop_m": round(sum(drops) / len(drops), 2) if drops else None,
                "p_rest": round(p_rest, 2), "p_eating": round(1 - p_rest, 2),
                "source": "accelerometer" if rest + graze > 0 else "bout length",
            })
        cur = [item] if item and item[2] >= 0.5 else []
    return eps


# ---------- health: each cow against her own normal ----------
# One profile per cow per day (day_metrics): accelerometer hours, GPS hours at the sleeping area and distance, collar
# temperature relative to the herd, and milk entered by hand. The last 24 h is compared with her previous days:
# robust z = (x - median) / (1.4826 * MAD), flagged past Z_ALERT. A cow with too little history of her own is compared
# with the rest of the herd, so a new cow isn't blind.
BASELINE_DAYS = 21
MIN_OWN_DAYS = 7
MIN_COVERAGE = 0.5   # a day needs data for half of it, so a quiet collar doesn't look like a lazy cow
DIST_STEP_S = 300    # distance is measured on fixes at least this far apart (the real collar's interval)
# ponytail: Z_ALERT and the floors are tuned on the simulator only (sim/eval_unusual.py: 0.2% false alarms per
# cow-day, 20/20 one-day sicknesses caught). Retune on a real herd,
# using the farmer's "real / false" marks on alerts.
Z_ALERT = 3.5
# key, label, unit, floor on the spread (the smallest day-to-day change that can count as unusual), raises the flag?
# Time at the sleeping area is shown but doesn't flag: a night out already has its own alert (out_at_night).
METRICS = (
    ("rest", "Resting", "h", 1.0, True),
    ("graze", "Grazing", "h", 1.0, True),
    ("walk", "Walking", "h", 1.0, True),
    ("sleep_area", "At sleeping area", "h", 1.0, False),
    ("dist_km", "Distance", "km", 0.6, True),
    ("temp", "Temp. vs herd", "°C", 0.4, True),
    ("milk", "Milk", "kg", 2.0, True),
    # pattern inputs, shown but judged by health_alerts(): busiest 6 h of walking (heat), how far from the herd she gets
    ("walk_peak", "Walking, busiest 6 h", "h", 0.3, False),
    ("herd_m", "Away from herd (p90)", "m", 30, False),
    # circadian model (rhythm()): how well her day follows her own hour-by-hour activity profile (1 = exactly)
    ("rhythm", "Daily rhythm", "r", 0.08, False),  # shown, not judged: see README "Circadian model"
)
# Circadian behaviour model. Healthy cattle keep a steady 24 h rhythm (graze at dawn and dusk, rest at night); it
# flattens 1-2 days before a farmer sees disease (Veissier et al. 1989; Wagner et al. 2020, 2021). Her expected
# activity at each clock hour is the median of her past days at that hour. "rhythm" is the correlation between
# today's 24 hourly values and that profile, judged like any other metric (against her own past rhythm scores).
RHYTHM_MIN_S = 1200   # an hour needs this much accelerometer time to count
RHYTHM_MIN_HOURS = 18  # ... and a day this many such hours to get a rhythm score
# Sickness index + CUSUM (early illness). The daily check above catches one clearly bad day. Illness usually builds
# up: each day she rests a little more, grazes, walks and milks a little less and runs a little warmer, and no
# single metric crosses Z_ALERT for days. Sick animals change all of these together, in a known direction
# ("sickness behaviour", Hart 1988), so the index adds her daily z-scores signed that way (like commercial health
# index scores, e.g. Stangaferro et al. 2016), and a one-sided tabular CUSUM (Page 1954) accumulates the index over
# days: S = max(0, S + index - K), flagged at S >= SICK_H. On the simulator (sim/eval_models.py), at 0.5% false
# alarms, it flags a gradual illness after ~3.3 days on average against 5.6 for the per-metric check (README).
# Grazing is left out on purpose: rest + graze + walk = 24 h, so "grazing down" mostly repeats "resting up" and
# would count the same evidence twice (it raised false alarms 0% -> 1.5% on the simulator).
SICK_SIGN = {"rest": 1, "walk": -1, "dist_km": -1, "temp": 1, "milk": -1}
SICK_CLIP = 4.0                    # one metric can't carry the index alone
DRIFT_DAYS, DRIFT_K, DRIFT_CAP = 7, 0.5, 3.0  # CUSUM over the last week; one wild day adds at most DRIFT_CAP
SICK_H = 3.5                       # ponytail: tuned on the simulator (0 false alarms in 660 cow-days); retune on a herd


def day_metrics(rows, sleeps, t0, t1, milk_kg=None):
    """One cow's readings in [t0, t1) (dicts with ts, fix, lat, lon, hdop, temp_c, rest_s, graze_s, walk_s; sorted)
    -> {metric: value or None}, scaled to 24 h. A metric is None when that part of the data covers too little."""
    span, out = t1 - t0, dict.fromkeys(k for k, *_ in METRICS)
    acc = [sum(r[k] or 0 for r in rows) for k in ACTIVITY]
    if sum(acc) >= MIN_COVERAGE * span:
        for k, v in zip(("rest", "graze", "walk"), acc):
            out[k] = round(v / sum(acc) * 24, 2)
        walk_h = {}
        for r in rows:
            h = int((r["ts"] - t0) // 3600)
            walk_h[h] = walk_h.get(h, 0) + (r["walk_s"] or 0)
        out["walk_peak"] = round(max(sum(walk_h.get(h + i, 0) for i in range(6)) for h in walk_h) / 3600, 2)
        act = {}  # by CLOCK hour (0-23): [active s, total s], for the circadian model (rhythm())
        for r in rows:
            a = act.setdefault(time.localtime(r["ts"] - 1).tm_hour, [0, 0])  # -1: a reading covers the time before it
            a[0] += (r["graze_s"] or 0) + (r["walk_s"] or 0)
            a[1] += sum(r[k] or 0 for k in ACTIVITY)
        out["act_h"] = {h: round(a / t, 3) for h, (a, t) in act.items() if t >= RHYTHM_MIN_S}
    fx = [r for r in rows if r["fix"] and r["lat"] is not None and (r["hdop"] is None or r["hdop"] <= 5)]
    # each fix stands for the time until the next one (capped: in a long silence we don't know where she was)
    w = [min(b["ts"] - a["ts"], GAP_S) for a, b in zip(fx, fx[1:])] + ([min(t1 - fx[-1]["ts"], GAP_S)] if fx else [])
    covered = sum(w)
    if covered >= MIN_COVERAGE * span:
        beds = [(f["coords"][0], {**SLEEP_DEFAULT, **(f.get("props") or {})}["radius_m"]) for f in sleeps]
        at_bed = sum(s for r, s in zip(fx, w) if any(haversine_m(r["lat"], r["lon"], *c) <= rad for c, rad in beds))
        out["sleep_area"] = round(at_bed / covered * 24, 2) if beds else None
        pos = {}  # hourly mean position, so relative_herd() can measure her distance from the herd hour by hour
        for r in fx:
            pos.setdefault(int((r["ts"] - t0) // 3600), []).append((r["lat"], r["lon"]))
        out["pos_h"] = {h: (sum(p[0] for p in v) / len(v), sum(p[1] for p in v) / len(v)) for h, v in pos.items()}
        out["hours"] = math.ceil(span / 3600)
        # GPS distance grows with the fix rate (jitter adds up), so measure on one fix per DIST_STEP_S whatever the rate
        thin = []
        for r in fx:
            if not thin or r["ts"] - thin[-1]["ts"] >= DIST_STEP_S:
                thin.append(r)
        # only within stretches of data: across a gap the path is unknown (and `covered` doesn't count the gap)
        runs, dist = [[]], 0.0
        for r in thin:
            if runs[-1] and r["ts"] - runs[-1][-1]["ts"] > GAP_S:
                runs.append([])
            runs[-1].append(r)
        for run in runs:
            dist += track_distance_m([(r["ts"], r["lat"], r["lon"], r["hdop"]) for r in run])
        moving = sum(run[-1]["ts"] - run[0]["ts"] for run in runs)  # time those stretches span
        out["dist_km"] = round(dist / 1000 * span / moving, 2) if moving >= MIN_COVERAGE * span else None
    temps = [r["temp_c"] for r in rows if r["temp_c"] is not None]
    if len(temps) >= 12:
        out["temp"] = round(sum(temps) / len(temps), 2)
        hours = {}  # hourly means, so relative_temp() can compare with the herd hour by hour
        for r in rows:
            if r["temp_c"] is not None:
                hours.setdefault(int((r["ts"] - t0) // 3600), []).append(r["temp_c"])
        out["temp_h"] = {h: sum(v) / len(v) for h, v in hours.items()}
    out["milk"] = milk_kg
    return out


def _median(xs):
    xs = sorted(xs)
    return (xs[len(xs) // 2] + xs[(len(xs) - 1) // 2]) / 2


def unusual(today, past, herd_past=()):
    """today: day_metrics() of the last 24 h; past: her previous days; herd_past: the other cows' previous days.
    -> {"metrics": {key: {today, usual, z, base}}, "reasons": [...]}. `reasons` is [] when normal, None when
    nothing could be compared yet. Each metric uses her own days if she has MIN_OWN_DAYS of it, else the herd's."""
    res = {"metrics": {}, "reasons": None}
    for key, label, unit, floor, alerts in METRICS:
        x = (today or {}).get(key)
        own = [d[key] for d in past if d.get(key) is not None]
        herd = [d[key] for d in herd_past if d.get(key) is not None]
        # the herd stands in only when she has a value of her own (a beef cow gets no "usual milk" from the dairy cows)
        pool, base = ((own, "own") if len(own) >= MIN_OWN_DAYS else
                      (herd, "herd") if len(herd) >= MIN_OWN_DAYS and (x is not None or own) else (None, None))
        m = {"label": label, "unit": unit, "today": x, "usual": None, "z": None, "base": base, "days": len(own),
             "flag": False}
        res["metrics"][key] = m
        if pool is None:
            continue
        med = _median(pool)
        m["usual"] = round(med, 1)
        if x is None:
            continue
        m["z"] = round((x - med) / max(1.4826 * _median([abs(v - med) for v in pool]), floor), 1)
        res["reasons"] = res["reasons"] or []
        m["flag"] = alerts and abs(m["z"]) > Z_ALERT
        if m["flag"]:
            res["reasons"].append(f"{label} {'higher' if m['z'] > 0 else 'lower'} than usual: {x:.1f} {unit} vs "
                                  f"{med:.1f} {unit}{' (herd)' if base == 'herd' else ''}")
    return res


def _corr(a, b):
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    va, vb = sum((x - ma) ** 2 for x in a), sum((y - mb) ** 2 for y in b)
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb) if va > 1e-12 and vb > 1e-12 else None


def rhythm_profile(days):
    """Her expected active share (grazing + walking) at each clock hour: the median over `days` (day_metrics with
    act_h). -> {hour: share}; hours with under 3 days of data are left out. This is the behaviour prediction:
    what she should be doing at that hour on a normal day."""
    by_h = {}
    for d in days:
        for h, v in (d.get("act_h") or {}).items():
            by_h.setdefault(int(h), []).append(v)
    return {h: round(_median(v), 3) for h, v in by_h.items() if len(v) >= 3}


def rhythm_score(day, profile):
    """Correlation of one day's hourly activity with the profile, or None with under RHYTHM_MIN_HOURS hours."""
    act = {int(h): v for h, v in ((day or {}).get("act_h") or {}).items()}
    hours = [h for h in act if h in profile]
    if len(hours) < RHYTHM_MIN_HOURS:
        return None
    r = _corr([act[h] for h in hours], [profile[h] for h in hours])
    return None if r is None else round(r, 3)


def with_rhythm(today, past):
    """Adds "rhythm" to today (against the profile of all her past days) and to each past day (against the others,
    so a day isn't compared with itself). past: newest first. -> (today, past, profile)."""
    profile = rhythm_profile(past)
    out = []
    for i, d in enumerate(past):
        out.append({**d, "rhythm": rhythm_score(d, rhythm_profile(past[:i] + past[i + 1:BASELINE_DAYS + 1]))})
    return ({**today, "rhythm": rhythm_score(today, profile)} if today is not None else None), out, profile


def sickness_index(zs):
    """{metric: z} -> the signed sum / sqrt(n) over the SICK_SIGN metrics she has (about N(0, 1) on a normal day),
    or None. Positive = looking sick."""
    v = [SICK_SIGN[k] * max(-SICK_CLIP, min(SICK_CLIP, zs[k])) for k in SICK_SIGN if zs.get(k) is not None]
    return sum(v) / math.sqrt(len(v)) if v else None


def sick_cusum(today, past):
    """CUSUM of the sickness index over the last DRIFT_DAYS days, each day's z-scores against the BASELINE_DAYS
    before it. past: newest first. -> {"index": today's index, "s": CUSUM, "days": days it has been rising,
    "z": today's z per metric}."""
    seq, s, days, idx, zs = [today or {}] + list(past), 0.0, 0, None, {}
    floors = {k: f for k, _, _, f, _ in METRICS}
    for i in range(min(DRIFT_DAYS, len(seq)) - 1, -1, -1):  # oldest first
        zs = {k: _z(seq[i].get(k), [d[k] for d in seq[i + 1:i + 1 + BASELINE_DAYS] if d.get(k) is not None],
                    floors[k]) for k in SICK_SIGN}
        idx = sickness_index(zs)
        if idx is None:
            continue
        s = max(0.0, s + min(DRIFT_CAP, idx) - DRIFT_K)
        days = days + 1 if s > 0 else 0
    return {"index": None if idx is None else round(idx, 2), "s": round(s, 2), "days": days,
            "z": {k: None if v is None else round(v, 1) for k, v in zs.items()}}


# ---------- alerts: what is wrong, how sure, and what the farmer should do ----------
# kind: (title, default severity, suggested action). "act" = go and see her now, "watch" = keep an eye on her today.
ALERT_INFO = {
    "missing": ("Missing", "act", "Go to her last position on the map; check the fences and the collar."),
    "outside": ("Outside the perimeter", "act", "Bring her back and check the fence where she got out."),
    "night_out": ("Out in the open at night", "watch", "Check she isn't stuck or hurt; bring her to the sleeping area."),
    "river_night": ("Near the river at night", "act", "Check on her now: risk of drowning or getting stuck in the mud."),
    "unusual": ("Unusual day", "watch", "Look at her today: appetite, gait, temperature, udder."),
    "heat": ("Possible heat (oestrus)", "watch",
             "Watch for standing heat; if confirmed, inseminate about 12 h after it started."),
    "lame": ("Possible lameness", "act", "Watch her walk and lift her feet; trim the hoof or call the vet."),
    "ill": ("Possible illness", "act",
            "Take her rectal temperature (over 39.5 °C is a fever), check appetite and udder, and call the vet."),
    "calving": ("Possible calving", "act",
                "Check her within the hour. Call the vet if she strains for 2 h with no progress."),
    "isolated": ("Away from the herd", "watch", "Check on her: a cow that separates may be sick, calving or stuck."),
    "cast": ("Lying too long in one spot", "act", "Go to her now: she may be cast (stuck on her back) or injured."),
    "collar_off": ("Collar may have fallen off", "watch", "Find the collar at its last position and refit it."),
    "battery": ("Low collar battery", "watch", "Charge or replace the collar battery soon."),
    "heat_stress": ("Heat stress (herd)", "act",
                    "Give shade and plenty of water; don't move or handle the herd in the midday heat."),
}
SEVERITY_RANK = {"act": 2, "watch": 1}
VERDICTS = ("real", "false", "known")


def make_alert(kind, reason, severity=None):
    title, sev, action = ALERT_INFO[kind]
    return {"kind": kind, "title": title, "severity": severity or sev, "reason": reason, "action": action}


# ponytail: every threshold below is tuned on the simulator only (sim/eval_unusual.py scores each pattern).
# Retune on a real herd with the farmer's verdicts (alert.verdict).
# The walk reading carries classifier noise (~3% of resting reads as walking, model/activity_model.json), so a real
# doubling of walking shows as +30-60% on it: the walk-based patterns use small floors and an absolute minimum rise.
HEAT_Z, HEAT_RISE_H, HEAT_FLOOR = 2.5, 0.2, 0.1  # busiest-6-h walking: z above her usual AND this many hours more
LAME_DAYS, LAME_REST_Z, LAME_MOVE_Z = 3, 1.5, -1.0  # each of the last 3 days: resting up, walking or distance down
LAME_FLOOR = {"rest": 0.4, "walk": 0.15, "dist_km": 0.3}  # (3 days in a row: smaller floors than METRICS)
ILL_Z, ILL_TEMP_Z = 2.0, 1.5         # resting up, grazing down, temperature up
ISO_HOURS = 4                        # isolated = every one of the last 4 hours ...
ISO_FACTOR, ISO_EXTRA_M, ISO_MIN_DAYS = 1.8, 100, 3  # ... > 1.8x her usual p90 distance from the herd AND 100 m more
CALVING_RESTLESS_Z = 1.0             # isolated after a restless day (busiest 6 h of walking up) = possible calving


def _z(x, pool, floor):
    if x is None or len(pool) < MIN_OWN_DAYS:
        return None
    med = _median(pool)
    return (x - med) / max(1.4826 * _median([abs(v - med) for v in pool]), floor)


def health_alerts(today, past, herd_past=()):
    """today: day_metrics() of the last 24 h (after relative_temp/relative_herd); past: her previous calendar days,
    NEWEST FIRST; herd_past: the other cows' days. -> unusual() result plus "alerts": specific patterns first
    (heat, lameness, illness, calving, isolation); the generic "unusual" alert only when no pattern explains it."""
    today, past, profile = with_rhythm(today, list(past))
    res = unusual(today, past, herd_past)
    res["sickness"] = sick_cusum(today, past)
    # behaviour prediction for the dashboard: her expected active share per clock hour vs the last 24 h
    res["rhythm"] = {"expected": profile, "actual": (today or {}).get("act_h") or {}}
    today, alerts = today or {}, []
    own = lambda key, days=past: [d[key] for d in days if d.get(key) is not None]  # noqa: E731
    mz = {k: m["z"] for k, m in res["metrics"].items()}
    z_peak = _z(today.get("walk_peak"), own("walk_peak"), HEAT_FLOOR)
    if z_peak is not None and z_peak >= HEAT_Z and today["walk_peak"] >= _median(own("walk_peak")) + HEAT_RISE_H:
        alerts.append(make_alert("heat", f"Walking {today['walk_peak']:.1f} h in her busiest 6 h vs usual "
                                         f"{_median(own('walk_peak')):.1f} h"))
    # lameness: the last LAME_DAYS days (today + the days before) against the days before those
    base, window = past[LAME_DAYS - 1:], [today] + list(past[:LAME_DAYS - 1])
    z = {k: [_z(d.get(k), own(k, base), f) for d in window] for k, f in LAME_FLOOR.items()}
    zm = [min(v for v in (w, d) if v is not None) if (w, d) != (None, None) else None
          for w, d in zip(z["walk"], z["dist_km"])]
    if None not in z["rest"] + zm and min(z["rest"]) >= LAME_REST_Z and max(zm) <= LAME_MOVE_Z:
        alerts.append(make_alert("lame", f"Resting more and walking less for {LAME_DAYS} days: rest "
                                         f"{today['rest']:.1f} h, walk {today['walk']:.1f} h"))
    if (mz.get("rest") or 0) >= ILL_Z and (mz.get("graze") or 0) <= -ILL_Z and (mz.get("temp") or 0) >= ILL_TEMP_Z:
        alerts.append(make_alert("ill", f"Resting {today['rest']:.1f} h, grazing {today['graze']:.1f} h, "
                                        f"{today['temp']:+.1f} °C vs the herd"))
    elif res["sickness"]["s"] >= SICK_H:  # early: small changes adding up over days, all in the sick direction
        sk = res["sickness"]
        parts = [f"{dict((m[0], m[1]) for m in METRICS)[k].lower()} {'up' if v > 0 else 'down'}"
                 for k, v in sk["z"].items() if v is not None and SICK_SIGN[k] * v >= 1]
        alerts.append(make_alert("ill", f"Early signs, building for {sk['days']} days: "
                                        f"{', '.join(parts) or 'small changes across the board'}", "watch"))
    usual_m, now_m = own("herd_m"), today.get("herd_now_m")
    if now_m is not None and len(usual_m) >= ISO_MIN_DAYS:
        u = _median(usual_m)
        if now_m >= max(ISO_FACTOR * u, u + ISO_EXTRA_M):
            why = f"{now_m:.0f}+ m from the herd for the last {ISO_HOURS} h (she usually stays within {u:.0f} m)"
            if z_peak is not None and z_peak >= CALVING_RESTLESS_Z:
                alerts.append(make_alert("calving", "Restless, then went off alone: " + why))
            else:
                alerts.append(make_alert("isolated", why))
    if res["reasons"] and not any(a["kind"] in ("heat", "lame", "ill", "calving") for a in alerts):
        alerts.append(make_alert("unusual", "; ".join(res["reasons"])))
    res["alerts"] = alerts
    return res


def relative_herd(profiles):
    """{collar_id: day_metrics} -> same, plus herd_m (90th percentile over the hours of her distance from the median
    position of the other cows) and herd_now_m (the least of the last ISO_HOURS hours: away all that time)."""
    by_hour = {}
    for cid, m in profiles.items():
        for h, p in (m.get("pos_h") or {}).items():
            by_hour.setdefault(h, {})[cid] = p
    out = {}
    for cid, m in profiles.items():
        d = {}
        for h, p in (m.get("pos_h") or {}).items():
            others = [q for c, q in by_hour[h].items() if c != cid]
            if len(others) >= 2:  # ponytail: one herd centre; per-perimeter centres if herds are kept apart
                d[h] = haversine_m(p[0], p[1], _median([q[0] for q in others]), _median([q[1] for q in others]))
        vals = sorted(d.values())
        last = [d.get(m.get("hours", 24) - 1 - k) for k in range(ISO_HOURS)]
        out[cid] = {**m, "herd_m": round(vals[int(len(vals) * 0.9)]) if len(vals) >= 6 else None,
                    "herd_now_m": round(min(last)) if None not in last else None}
    return out


HEAT_STRESS_C = 1.5  # herd's collars this much warmer than usual at this time of day ...
HEAT_STRESS_SHARE = 2 / 3  # ... with at least this share of the cows 1 °C+ warmer: they warm up together


def heat_stress(today, past, now):
    """today: {cid: day_metrics of the 24 h ending at now}; past: [{cid: day_metrics of a calendar day}].
    Compares each cow's last 3 h of collar temperature with her usual at the same clock hours -> alert or None.
    ponytail: collar NTC (skin/air), so a hot day alone can trip it; add weather data (THI) to tell them apart."""
    keys = (21, 22, 23)  # the last 3 hours of a 24 h window
    clock = [time.localtime(now - 86400 + 3600 * k + 1800).tm_hour for k in keys]
    deltas = []
    for cid, m in today.items():
        th = m.get("temp_h") or {}
        cur = [th[k] for k in keys if k in th]
        usual = []
        for day in past:
            ph = (day.get(cid) or {}).get("temp_h") or {}
            v = [ph[h] for h in clock if h in ph]
            if v:
                usual.append(sum(v) / len(v))
        if cur and len(usual) >= MIN_OWN_DAYS:
            deltas.append(sum(cur) / len(cur) - _median(usual))
    if len(deltas) < 3:
        return None
    med, share = _median(deltas), sum(d >= 1.0 for d in deltas) / len(deltas)
    if med >= HEAT_STRESS_C and share >= HEAT_STRESS_SHARE:
        return make_alert("heat_stress", f"Collars {med:+.1f} °C vs usual for this hour, "
                                         f"{share:.0%} of {len(deltas)} cows warmer together")
    return None


STILL_R_M = 25          # all fixes within this of her last position = she hasn't moved
COLLAR_OFF_S = 2 * 3600  # not moved for 2 h AND the accelerometer is dead flat (or the collar is at air temperature)
COLLAR_FLAT = 0.995      # share of "rest": a cow lying still still twitches (~3% reads as walking, see sim CLASSIFIER)
COLLAR_COLD_C = -4.0     # collar this much colder than the herd = not on a warm neck
CAST_S = 4 * 3600        # still this long, mostly resting, away from a sleeping point (healthy cows: sim 3 h+ ~4%/day)
CAST_REST = 0.8
BATT_WATCH_MV, BATT_ACT_MV = 3500, 3350  # ponytail: single-cell LiPo guesses; use the real discharge curve


def at_sleeping_point(lat, lon, sleeps):
    """Within any sleeping point's radius, whatever the time (a long lie in the barn is never 'cast')."""
    return lat is not None and any(haversine_m(lat, lon, *f["coords"][0]) <= {**SLEEP_DEFAULT, **(f.get("props") or {})}
                                   ["radius_m"] for f in sleeps)


def collar_alerts(rows, herd_temp=None, at_bed=False):
    """rows: one cow's recent readings (ts, fix, lat, lon, hdop, temp_c, rest_s, graze_s, walk_s, batt_mv), sorted.
    herd_temp: the other cows' mean collar temp over the last hour; at_bed: she is at a sleeping point (a long lie
    there is normal). -> alerts for a fallen collar, a cow down too long, a low battery."""
    out = []
    batt = next((r["batt_mv"] for r in reversed(rows) if r.get("batt_mv")), None)
    if batt is not None and batt < BATT_WATCH_MV:
        out.append(make_alert("battery", f"{batt / 1000:.2f} V", "act" if batt < BATT_ACT_MV else "watch"))
    fx = [r for r in rows if r["fix"] and r["lat"] is not None and (r["hdop"] is None or r["hdop"] <= 5)]
    if not fx:
        return out
    last, start = fx[-1], fx[-1]["ts"]
    for r in reversed(fx):
        if haversine_m(r["lat"], r["lon"], last["lat"], last["lon"]) > STILL_R_M:
            break
        start = r["ts"]
    still = last["ts"] - start
    spell = [r for r in rows if start < r["ts"] <= last["ts"]]
    acc = [sum(r.get(k) or 0 for r in spell) for k in ACTIVITY]
    rest_share = acc[0] / sum(acc) if sum(acc) else None
    temps = [r["temp_c"] for r in spell if r.get("temp_c") is not None]
    cold = herd_temp is not None and temps and sum(temps) / len(temps) - herd_temp <= COLLAR_COLD_C
    if still >= COLLAR_OFF_S and ((rest_share is not None and rest_share >= COLLAR_FLAT) or cold):
        why = "no movement at all" if rest_share is not None and rest_share >= COLLAR_FLAT else "collar at air temperature"
        out.append(make_alert("collar_off", f"Not moved for {still / 3600:.1f} h, {why}"))
    elif still >= CAST_S and rest_share is not None and rest_share >= CAST_REST and not at_bed:
        out.append(make_alert("cast", f"Lying in one spot for {still / 3600:.1f} h"))
    return out


RIVER_NEAR_M = 25  # beyond the river's band (width_m / 2)


def near_river(lat, lon, rivers):
    """Is the point within a river's band plus RIVER_NEAR_M? rivers: line features (props.width_m)."""
    for f in rivers:
        lat0, lon0 = f["coords"][0]
        pts = [to_xy(a, b, lat0, lon0) for a, b in f["coords"]]
        x, y = to_xy(lat, lon, lat0, lon0)
        reach = (f.get("props") or {}).get("width_m", 30) / 2 + RIVER_NEAR_M
        if any(dist_to_segment(x, y, *a, *b) <= reach for a, b in zip(pts, pts[1:])):
            return True
    return False


def status_of(alerts):
    """Open alerts -> "act" / "watch" / "ok". Alerts the farmer marked false or known-reason don't count."""
    live = [a for a in alerts if a.get("verdict") not in ("false", "known")]
    return max((a["severity"] for a in live), key=SEVERITY_RANK.get, default="ok")


def parse_health_event(d):
    if not isinstance(d, dict):
        raise BadRequest("body must be a JSON object")
    kind, notes = d.get("kind"), d.get("notes")
    if kind not in HEALTH_KINDS:
        raise BadRequest(f"kind must be one of {', '.join(HEALTH_KINDS)}")
    if notes is not None and (not isinstance(notes, str) or len(notes) > 500):
        raise BadRequest("notes must be a string up to 500 chars")
    ts = _num(d, "ts", 1_600_000_000, 4_000_000_000, cast=int) or int(time.time())
    value = _num(d, "value", 0, 200 if kind == "milk" else 1e6, kind == "milk")
    return {"ts": ts, "kind": kind, "value": value, "notes": notes or None}


# ---------- local geometry (metres around a reference point; fine at farm scale) ----------

def to_xy(lat, lon, lat0, lon0):
    return (lon - lon0) * 111320 * math.cos(math.radians(lat0)), (lat - lat0) * 111320


def point_in_poly(x, y, poly):
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def dist_to_segment(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    t = max(0, min(1, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy or 1)))
    return math.hypot(px - x1 - t * dx, py - y1 - t * dy)


PERIMETER_MARGIN_M = 15  # default GNSS error margin around a perimeter (props.margin_m overrides)


def inside_perimeters(lat, lon, perimeters):
    """True if the point is inside any perimeter or within its error margin. None if there are no perimeters."""
    if not perimeters:
        return None
    for f in perimeters:
        lat0, lon0 = f["coords"][0]
        poly = [to_xy(a, b, lat0, lon0) for a, b in f["coords"]]
        x, y = to_xy(lat, lon, lat0, lon0)
        margin = (f.get("props") or {}).get("margin_m", PERIMETER_MARGIN_M)
        if point_in_poly(x, y, poly) or min(
                dist_to_segment(x, y, *a, *b) for a, b in zip(poly, poly[1:] + poly[:1])) <= margin:
            return True
    return False


LORA_RANGE_M = 5000  # house = LoRa gateway; rural LoRa reaches kilometres (RESEARCH.md: ~15-20 km line of sight)


def linked_radios(features):
    """The house LoRa gateways' coverage: [(lat, lon, range_m)]. (Relay towers are gone: LoRa reaches far enough.)"""
    return [(*f["coords"][0], (f.get("props") or {}).get("range_m", LORA_RANGE_M))
            for f in features if f["geom"] == "point" and f["kind"] == "house"]


def covered(lat, lon, radios):
    return any(haversine_m(lat, lon, a, b) <= r for a, b, r in radios)


ALERT_CLOSE_S = 60  # an alert closes once its condition has been gone this long (no flapping)
DEAD_COLLAR_S = 1800  # inside a perimeter, only this much silence makes her missing (dead collar)
MISSING_MIN_S = 180  # never call a cow missing for less than 3 min of silence
MISSING_SILENCE = 3  # missing after this many expected report intervals with no data
SLEEP_DEFAULT = {"radius_m": 40, "from": "21:00", "to": "06:00"}


def _minutes(hhmm):
    h, m = str(hhmm).split(":")
    return int(h) * 60 + int(m)


PATH_STEP_S = 5     # her path is built from one fix per this many seconds
BED_LEAVE_S = 600   # out of the sleeping area at least this long before coming back counts as a new arrival
BED_SETTLE_S = 1800  # in the sleeping area this long = she's settled for the night: her path is wiped from there


def bed_stays(rows, sleeps):
    """rows: one cow's readings (ts, fix, lat, lon), sorted. -> [(arrival ts, last ts inside)] of her stays at a
    sleeping point, oldest first. GPS jitter at the edge of the radius (out for < BED_LEAVE_S) doesn't end a stay."""
    stays, out_since = [], None
    for r in rows:
        if not r["fix"] or r["lat"] is None:
            continue
        if at_sleeping_point(r["lat"], r["lon"], sleeps):
            if stays and (out_since is None or r["ts"] - out_since < BED_LEAVE_S):
                stays[-1][1] = r["ts"]
            else:
                stays.append([r["ts"], r["ts"]])
            out_since = None
        elif out_since is None:
            out_since = r["ts"]
    return [tuple(x) for x in stays]


def path_start(rows, sleeps, asleep=False):
    """Where her path should start, or None for the whole window: the arrival of her latest stay at a sleeping point
    that lasted BED_SETTLE_S (she slept there), or of the stay she is in now if `asleep` (the simulator says so).
    So the path is wiped once she settles for the night, and the next day starts fresh from her bed."""
    stays = bed_stays(rows, sleeps)
    if asleep and stays:
        return stays[-1][0]
    return next((a for a, b in reversed(stays) if b - a >= BED_SETTLE_S), None)


# test controls shared by the dashboard and the simulator (in memory, gone on restart):
# live = the cow open in the dashboard (the sim sends her every second); clock = force "day"/"night" for sleep logic
# intents = what each simulated cow is up to ("going to sleep area", "grazing"...), shown on the map to debug the sim
SIM = {"live": None, "live_until": 0, "clock": None, "intents": {}, "open": {}}  # open: collar_id -> expiry, every dashboard


def in_window(now_min, frm, to):
    """Is minute-of-day now_min inside [frm, to)? Works across midnight (21:00 -> 06:00)."""
    a, b = _minutes(frm), _minutes(to)
    return a <= now_min < b if a <= b else now_min >= a or now_min < b


def sleep_status(lat, lon, sleeps, now_min):
    """None = not sleep time (or no sleeping points); True = at a sleeping point; False = out in the open."""
    active = []
    for f in sleeps:
        pr = {**SLEEP_DEFAULT, **(f.get("props") or {})}
        try:
            if in_window(now_min, pr["from"], pr["to"]):
                active.append((f["coords"][0], pr["radius_m"]))
        except (ValueError, AttributeError):
            continue  # badly typed time in props: ignore that point
    if not active or lat is None:
        return None
    return any(haversine_m(lat, lon, *c) <= r for c, r in active)


def rdp(pts, eps):
    """Douglas-Peucker line simplification on [(x, y, ...)] in metres."""
    if len(pts) < 3:
        return pts
    (x1, y1), (x2, y2) = pts[0][:2], pts[-1][:2]
    i, d = max(((i, dist_to_segment(p[0], p[1], x1, y1, x2, y2)) for i, p in enumerate(pts[1:-1], 1)),
               key=lambda t: t[1])
    return rdp(pts[:i + 1], eps)[:-1] + rdp(pts[i:], eps) if d > eps else [pts[0], pts[-1]]


# ---------- timeline: raw GNSS points -> one continuous, smoothed path + "stays" and "moves" ----------
STAY_RADIUS_M = 20   # points within this of the stay's centre belong to the same stay (GNSS noise + grazing in place)
STAY_MIN_S = 600     # shorter pauses are part of a move (grazing along), unless the cow was detected down
MERGE_M = 30         # neighbouring stays closer than this (with <=2 points of moving between) become one stay
SMOOTH_S = 90        # smoothing window (s), at least 1.6 report intervals: removes GNSS jitter, keeps real turns
GAP_S = 900          # no data for longer than this (and 3 intervals) = a gap, drawn dashed ("path unknown")
SIMPLIFY_M = 2.0     # Douglas-Peucker tolerance for the drawn line


def timeline(rows):
    """-> {"path": [[lat, lon, ts, gap], ...], "segments": [...]}.
    The path is ONE continuous line through the whole window (stays collapse to their centre), so it never breaks;
    gap=1 marks a vertex reached after a long silence. Segments index into the path."""
    fx = [r for r in rows if r["fix"] and r["lat"] is not None and (r["hdop"] is None or r["hdop"] <= 5)]
    if len(fx) > 2:  # drop single-point spikes only (far from BOTH neighbours); a real relocation is kept
        def fast(a, b):
            return haversine_m(a["lat"], a["lon"], b["lat"], b["lon"]) / max(abs(b["ts"] - a["ts"]), 1) > 3
        fx = [fx[0]] + [b for a, b, c in zip(fx, fx[1:], fx[2:]) if not (fast(a, b) and fast(b, c))] + [fx[-1]]
    if not fx:
        return {"path": [], "segments": []}
    lat0, lon0 = fx[0]["lat"], fx[0]["lon"]
    kx = 111320 * math.cos(math.radians(lat0))
    ts = [r["ts"] for r in fx]
    raw = [to_xy(r["lat"], r["lon"], lat0, lon0) for r in fx]
    gaps = sorted(b - a for a, b in zip(ts, ts[1:])) or [300]
    step = max(gaps[len(gaps) // 2], 1)

    # 1) time-weighted smoothing (works the same for 10 s and 5 min reporting); good fixes count more
    win = max(SMOOTH_S, 1.6 * step)
    xy = []
    for i in range(len(fx)):
        sw = sx = sy = 0.0
        j = i
        while j > 0 and ts[i] - ts[j - 1] <= win:
            j -= 1
        while j < len(fx) and ts[j] - ts[i] <= win:
            w = (1 - abs(ts[j] - ts[i]) / (win + 1)) / max(fx[j]["hdop"] or 1, 0.5) ** 2
            sw, sx, sy = sw + w, sx + w * raw[j][0], sy + w * raw[j][1]
            j += 1
        xy.append((sx / sw, sy / sw))

    downs = down_episodes(rows)
    is_down = lambda t: any(e["start"] <= t < e["end"] for e in downs)  # noqa: E731

    # 2) cluster consecutive points into stays, the rest are moves
    groups, i = [], 0  # (kind, i_from, i_to)
    while i < len(fx):
        k, sx, sy = i + 1, xy[i][0], xy[i][1]
        while (k < len(fx) and ts[k] - ts[k - 1] <= GAP_S
               and math.hypot(xy[k][0] - sx / (k - i), xy[k][1] - sy / (k - i)) <= STAY_RADIUS_M):
            sx, sy, k = sx + xy[k][0], sy + xy[k][1], k + 1
        if k - i >= 2 and (ts[k - 1] - ts[i] >= STAY_MIN_S or is_down(ts[i])):
            groups.append(["stay", i, k - 1])
            i = k
        else:
            if groups and groups[-1][0] == "move" and groups[-1][2] == i - 1:
                groups[-1][2] = i
            else:
                groups.append(["move", i, i])
            i += 1

    def centre_of(a, b):
        return (sum(p[0] for p in xy[a:b + 1]) / (b - a + 1), sum(p[1] for p in xy[a:b + 1]) / (b - a + 1))

    merged = []  # merge stays that are really one: same place, only a short shuffle (or nothing) in between
    for g in groups:
        merged.append(g)
        while True:
            if len(merged) >= 2 and merged[-1][0] == merged[-2][0] == "stay":
                prev = merged[-2]
            elif (len(merged) >= 3 and merged[-1][0] == "stay" and merged[-2][0] == "move"
                  and merged[-3][0] == "stay" and merged[-2][2] - merged[-2][1] <= 1):
                prev = merged[-3]
            else:
                break
            cur = merged[-1]
            (x1, y1), (x2, y2) = centre_of(prev[1], prev[2]), centre_of(cur[1], cur[2])
            if math.hypot(x2 - x1, y2 - y1) > MERGE_M:
                break
            del merged[merged.index(prev):]
            merged.append(["stay", prev[1], cur[2]])

    # 3) one continuous path: stay = its centre at arrival and departure time; move = smoothed points
    verts = []  # (x, y, t, keep)  keep = never simplify away (stay anchors)
    seg_meta = []
    for kind, a, b in merged:
        if kind == "stay":
            cx, cy = centre_of(a, b)
            seg_meta.append((kind, a, b, len(verts)))
            verts += [(cx, cy, ts[a], True), (cx, cy, ts[b], True)]
        else:
            seg_meta.append((kind, a, b, len(verts)))
            verts += [(xy[j][0], xy[j][1], ts[j], False) for j in range(a, b + 1)]
    # mark data gaps on the ORIGINAL timestamps (a stay's own arrival->departure is not a gap) ...
    gap_s = max(GAP_S, 3 * step)
    verts = [(*v, i > 0 and v[2] - verts[i - 1][2] > gap_s and (v[0], v[1]) != verts[i - 1][:2])
             for i, v in enumerate(verts)]
    # ... then simplify runs of move points between anchors (stay centres), splitting runs at gaps
    out_v, run = [], []
    for v in verts:
        if v[3] or v[4]:
            out_v += rdp(run, SIMPLIFY_M)
            run = []
        (out_v if v[3] else run).append(v)
    out_v += rdp(run, SIMPLIFY_M)
    path = []
    for x, y, t, _, gap in out_v:
        lat, lon = round(lat0 + y / 111320, 7), round(lon0 + x / kx, 7)
        if path and path[-1][:3] == [lat, lon, t]:
            continue
        path.append([lat, lon, t, int(gap)])
    times = [p[2] for p in path]

    def idx(t):  # first path vertex at/after time t
        lo, hi = 0, len(times)
        while lo < hi:
            mid = (lo + hi) // 2
            if times[mid] < t:
                lo = mid + 1
            else:
                hi = mid
        return min(lo, len(times) - 1)

    # 4) segments (for the itinerary), indexing into the path
    segs = []
    for n, (kind, a, b, _) in enumerate(seg_meta):
        if kind == "stay" and segs and segs[-1]["type"] == "stay":
            # stay right after stay (different places): the leg between them is a move too
            i0, i1 = segs[-1]["i1"], idx(ts[a])
            part = path[i0:i1 + 1]
            segs.append({"type": "move", "start": segs[-1]["end"], "end": ts[a], "i0": i0, "i1": i1,
                         "gap": any(q[3] for q in part[1:]),
                         "dist_m": round(sum(haversine_m(p[0], p[1], q[0], q[1]) for p, q in zip(part, part[1:])))})
        if kind == "stay":
            cx, cy = centre_of(a, b)
            start, end = ts[a], ts[b]
            over = [(min(end, e["end"]) - max(start, e["start"]), e) for e in downs]
            over = [(o, e) for o, e in over if o > 0]
            seg = {"type": "stay", "start": start, "end": end, "duration_s": end - start,
                   "lat": round(lat0 + cy / 111320, 7), "lon": round(lon0 + cx / kx, 7),
                   "readings": b - a + 1, "down": None, "i0": idx(start), "i1": idx(end)}
            if over and sum(o for o, _ in over) >= 0.5 * max(end - start, 1):
                e = max(over, key=lambda t: t[0])[1]
                seg["down"] = {k: e[k] for k in ("p_rest", "p_eating", "confidence", "alt_drop_m", "source")}
            segs.append(seg)
        else:
            # a move runs from the previous stay's departure to the next stay's arrival
            t_start = ts[seg_meta[n - 1][2]] if n > 0 else ts[a]
            t_end = ts[seg_meta[n + 1][1]] if n + 1 < len(seg_meta) else ts[b]
            i0, i1 = idx(t_start), idx(t_end)
            part = path[i0:i1 + 1]
            dist = sum(haversine_m(p[0], p[1], q[0], q[1]) for p, q in zip(part, part[1:]) if not q[3])
            segs.append({"type": "move", "start": t_start, "end": t_end, "dist_m": round(dist),
                         "gap": any(q[3] for q in part[1:]), "i0": i0, "i1": i1})
    return {"path": path, "segments": segs}


# ---------- storage ----------

class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        old = self.db.execute("SELECT sql FROM sqlite_master WHERE name='feature'").fetchone()
        if old and "point" not in old[0]:  # pre-'point'/'props' schema: rebuild, keep rows
            self.db.executescript("ALTER TABLE feature RENAME TO feature_old;" + SCHEMA +
                                  "INSERT INTO feature (id, kind, geom, name, coords) "
                                  "SELECT id, kind, geom, name, coords FROM feature_old; DROP TABLE feature_old;")
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(reading)")}
        for k in ACTIVITY:  # DBs from before the accelerometer: add the columns, keep every reading
            if k not in cols:
                self.db.execute(f"ALTER TABLE reading ADD COLUMN {k} INTEGER")
        self.lock = threading.Lock()  # ponytail: one global lock, fine for a PoC herd
        self.hlock = threading.Lock()  # health caches below
        self.cows_lock, self._cows = threading.Lock(), None  # cows() cache
        self._days, self._days_at, self._days_key, self._today = {}, {}, None, None
        self.herd_alert = None

    def seed_features(self, features):
        """First run only: copy the hardcoded farm features into the DB; after that the DB is the truth."""
        if self.q("SELECT 1 FROM feature LIMIT 1"):
            return
        for f in features:
            self.save_feature(parse_feature(f))

    def features(self):
        rows = self.q("SELECT * FROM feature ORDER BY id")
        for r in rows:
            r["coords"] = json.loads(r["coords"])
            r["props"] = json.loads(r["props"])
        return rows

    def save_feature(self, f, fid=None):
        self._cows = None  # status depends on this: recompute on the next cows()
        with self.lock, self.db:
            args = (f["kind"], f["geom"], f["name"], json.dumps(f["coords"]), json.dumps(f["props"]))
            if fid is None:
                return self.db.execute("INSERT INTO feature (kind, geom, name, coords, props) VALUES (?,?,?,?,?)",
                                       args).lastrowid
            if not self.db.execute("UPDATE feature SET kind=?, geom=?, name=?, coords=?, props=? WHERE id=?",
                                   args + (fid,)).rowcount:
                raise LookupError
            return fid

    def delete_feature(self, fid):
        self._cows = None  # status depends on this: recompute on the next cows()
        with self.lock, self.db:
            if not self.db.execute("DELETE FROM feature WHERE id=?", (fid,)).rowcount:
                raise LookupError

    def heatmap(self, since, cell_m, collar_id=None):
        """Time-spent grid -> [[lat, lon, weight 0-1]], weight scaled to the 95th percentile.
        Each fix counts for the SECONDS until that cow's next fix (capped at GAP_S: during a data gap we don't know
        where she was), so a collar reporting every 10 s doesn't outweigh one reporting every 5 min."""
        sql = "SELECT collar_id, ts, lat, lon FROM reading WHERE fix=1 AND ts>=? AND (hdop IS NULL OR hdop<=5)"
        args = [since]
        if collar_id:
            sql += " AND collar_id=?"
            args.append(collar_id)
        rows = self.q(sql + " ORDER BY collar_id, ts", args)
        if not rows:
            return []
        dlat = cell_m / 111320
        dlon = cell_m / (111320 * math.cos(math.radians(rows[0]["lat"])))
        bins = {}
        for r, nxt in zip(rows, rows[1:] + [None]):
            same = nxt is not None and nxt["collar_id"] == r["collar_id"]
            secs = min(nxt["ts"] - r["ts"], GAP_S) if same else 300  # last fix of a cow: one typical interval
            k = (round(r["lat"] / dlat), round(r["lon"] / dlon))
            bins[k] = bins.get(k, 0) + secs
        counts = sorted(bins.values())
        top = counts[int(len(counts) * 0.95)] if len(counts) > 20 else counts[-1]  # p95: one hot cell can't wash out the rest
        return [[round(i * dlat, 7), round(j * dlon, 7), round(min(n / top, 1), 3)] for (i, j), n in bins.items()]

    def insert(self, r):
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO cow (collar_id) VALUES (?)", (r["collar_id"],))
            cols = ("collar_id", "seq", "ts", "rx_ts", "fix", "lat", "lon", "alt", "hdop", "sats",
                    "temp_c", "batt_mv") + ACTIVITY
            cur = self.db.execute(
                f"INSERT OR IGNORE INTO reading ({','.join(cols)}) VALUES ({','.join(':' + c for c in cols)})",
                {**dict.fromkeys(ACTIVITY), **r, "rx_ts": int(time.time())})
        if cur.rowcount == 1 and r["ts"] < time.time() - 3600:  # a late, buffered upload: redo that day's profile
            with self.hlock:
                self._days.pop(time.strftime("%Y-%m-%d", time.localtime(r["ts"])), None)
        return cur.rowcount == 1

    def update_profile(self, cid, d, only_empty=False):
        self._cows = None  # status depends on this: recompute on the next cows()
        fields = {k: d[k] for k in PROFILE_FIELDS if k in d}
        for k, v in fields.items():
            if v is not None and (not isinstance(v, str) or len(v) > 500):
                raise BadRequest(f"{k} must be a string up to 500 chars")
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO cow (collar_id) VALUES (?)", (cid,))
            for k, v in fields.items():
                self.db.execute(f"UPDATE cow SET {k}=? WHERE collar_id=?"
                                + (f" AND ({k} IS NULL OR {k}='')" if only_empty else ""), (v, cid))

    def q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    COWS_TTL_S = 5  # the full status pass (distances, health, alerts) is reused this long; positions are always fresh
    LIVE_FIELDS = ("ts", "lat", "lon", "temp_c", "batt_mv", "fix", "last_lat", "last_lon")

    def cows(self):
        """Every cow with her status. The dashboard polls this every second while a cow is open: the expensive pass
        (_cows_full) runs at most every COWS_TTL_S; in between only each cow's latest reading is re-read."""
        with self.cows_lock:  # one full pass at a time (dashboard + the background alert thread)
            if self._cows and time.time() - self._cows[0] < self.COWS_TTL_S:
                live = {r["collar_id"]: r for r in self._latest()}
                return [{**c, **{k: live[c["collar_id"]][k] for k in self.LIVE_FIELDS}} if c["collar_id"] in live else c
                        for c in self._cows[1]]
            self._cows = (time.time(), self._cows_full())
            return self._cows[1]

    def _latest(self):
        return self.q("""
            SELECT c.*, r.ts, r.lat, r.lon, r.temp_c, r.batt_mv, r.fix,
                   (SELECT lat FROM reading WHERE collar_id=c.collar_id AND fix=1
                    ORDER BY ts DESC LIMIT 1) AS last_lat,
                   (SELECT lon FROM reading WHERE collar_id=c.collar_id AND fix=1
                    ORDER BY ts DESC LIMIT 1) AS last_lon
            FROM cow c
            LEFT JOIN reading r ON r.collar_id=c.collar_id
             AND r.ts=(SELECT MAX(ts) FROM reading WHERE collar_id=c.collar_id)
            ORDER BY c.collar_id""")

    def _cows_full(self):
        day_start = int(time.time()) - 86400
        rows = self._latest()
        pts, recent = {}, {}
        for p in self.q("SELECT collar_id, ts, fix, lat, lon, hdop, temp_c, rest_s, graze_s, walk_s, batt_mv "
                        "FROM reading WHERE ts>=? ORDER BY ts", (day_start,)):
            mine = pts.setdefault(p["collar_id"], [])
            # distance on one fix per DIST_STEP_S, like the health check: GPS jitter between fast (live) fixes would
            # add up to fake metres, and it's far cheaper
            if not mine or p["ts"] - mine[-1][0] >= DIST_STEP_S or not p["fix"]:
                mine.append((p["ts"], p["lat"] if p["fix"] else None, p["lon"], p["hdop"]))
            recent.setdefault(p["collar_id"], []).append(p)
        hour_temp = {}  # each cow's mean collar temp over the last hour (a fallen collar reads air temperature)
        for cid, rs in recent.items():
            t = [r["temp_c"] for r in rs if r["ts"] >= day_start + 82800 and r["temp_c"] is not None]
            if t:
                hour_temp[cid] = sum(t) / len(t)
        feats = self.features()
        rivers = [f for f in feats if f["kind"] == "river" and f["geom"] == "line"]
        perims = [f for f in feats if f["kind"] == "perimeter" and f["geom"] == "polygon"]
        radios = linked_radios(feats)
        sleeps = [f for f in feats if f["kind"] == "sleep" and f["geom"] == "point"]
        now = time.time()
        lt = time.localtime(now)
        now_min = lt.tm_hour * 60 + lt.tm_min
        if SIM["clock"]:  # forced from the sim: night = start of the sleep window, day = noon
            fr = {**SLEEP_DEFAULT, **((sleeps[0].get("props") or {}) if sleeps else {})}["from"]
            now_min = int(fr[:2]) * 60 + int(fr[3:5]) if SIM["clock"] == "night" else 12 * 60
        health = self.health(sleeps)
        night = False  # sleep time at any sleeping point (the default window when there are none)
        for pr in [{**SLEEP_DEFAULT, **(f.get("props") or {})} for f in sleeps] or [SLEEP_DEFAULT]:
            try:
                night = night or in_window(now_min, pr["from"], pr["to"])
            except (ValueError, AttributeError):
                pass
        active = {}
        if self.herd_alert:
            active[(None, "heat_stress")] = self.herd_alert
        for c in rows:
            c["health"] = health.get(c["collar_id"]) or {**unusual(None, []), "alerts": []}
            c["unusual"] = bool(c["health"]["reasons"])
            c["unusual_reason"] = "; ".join(c["health"]["reasons"] or []) or None
        for c in rows:
            mine = pts.get(c["collar_id"], [])
            c["dist_24h_m"] = round(track_distance_m(mine))
            # missing: last position outside every linked signal area, or the collar went quiet
            # her slow cadence (90th pct of recent gaps), so a burst of fast/live readings or a changed
            # interval never makes a normal report look late
            stamps = [r["ts"] for r in recent.get(c["collar_id"], [])[-50:]]  # every reading, not the thinned ones
            gaps = sorted(b - a for a, b in zip(stamps, stamps[1:]))
            expected = gaps[int(len(gaps) * 0.9)] if gaps else 300
            reasons = []
            # inside a perimeter she is where she should be: never missing (only a long-dead collar counts)
            fenced = c["last_lat"] is not None and inside_perimeters(c["last_lat"], c["last_lon"], perims) is True
            if not fenced and c["last_lat"] is not None and radios and not covered(c["last_lat"], c["last_lon"], radios):
                reasons.append("outside signal range")
            silence = DEAD_COLLAR_S if fenced else max(MISSING_SILENCE * expected + 30, MISSING_MIN_S)
            if c["ts"] and now - c["ts"] > silence:
                reasons.append(f"no data for {int((now - c['ts']) // 60)} min")
            c["missing"] = bool(reasons)
            c["missing_reason"] = ", ".join(reasons) or None
            # sleep time and not at a sleeping point = left out in the open
            c["out_at_night"] = sleep_status(c["last_lat"], c["last_lon"], sleeps, now_min) is False
            # a sleeping point is an allowed area at any hour (it may sit outside the fence)
            c["outside"] = (inside_perimeters(c["last_lat"], c["last_lon"], perims) is False
                            and not at_sleeping_point(c["last_lat"], c["last_lon"], sleeps)
                            if c["last_lat"] is not None else None)
            c["near_river_night"] = bool(night and c["last_lat"] is not None
                                         and near_river(c["last_lat"], c["last_lon"], rivers))
            # everything wrong with her right now -> the alert table
            cid, found = c["collar_id"], list(c["health"]["alerts"])
            if c["missing"]:
                found.append(make_alert("missing", c["missing_reason"]))
            if c["outside"]:
                found.append(make_alert("outside", "Last position is outside every perimeter"))
            if c["out_at_night"]:
                found.append(make_alert("night_out", "Sleep time and she is not at a sleeping point"))
            if c["near_river_night"]:
                found.append(make_alert("river_night", "Within the river band at night"))
            others = [t for k, t in hour_temp.items() if k != cid]
            mine_recent = [r for r in recent.get(cid, []) if r["ts"] >= now - 8 * 3600]
            found += collar_alerts(mine_recent, _median(others) if others else None,
                                   at_sleeping_point(c["last_lat"], c["last_lon"], sleeps))
            for a in found:
                active[(cid, a["kind"])] = a
        open_ = self.sync_alerts(active, int(now))
        for c in rows:
            # her colour = what is wrong right now; the inbox keeps the ALERT_CLOSE_S grace
            c["alerts"] = sorted((a for a in open_ if a["collar_id"] == c["collar_id"]
                                  and (c["collar_id"], a["kind"]) in active),
                                 key=lambda a: -SEVERITY_RANK[a["severity"]])
            c["status"] = status_of(c["alerts"])
        return rows

    # ---- alerts: opened while a condition holds, closed ALERT_CLOSE_S after it stops; the farmer labels them ----
    def sync_alerts(self, active, now):
        """active: {(collar_id, kind): make_alert()} -> every open alert (dicts, with title)."""
        with self.lock, self.db:
            open_ = {(r["collar_id"], r["kind"]): dict(r)
                     for r in self.db.execute("SELECT * FROM alert WHERE closed IS NULL")}
            for (cid, kind), a in active.items():
                r = open_.get((cid, kind))
                if r:
                    self.db.execute("UPDATE alert SET severity=?, reason=?, action=?, last_seen=? WHERE id=?",
                                    (a["severity"], a["reason"], a["action"], now, r["id"]))
                else:
                    self.db.execute("INSERT INTO alert (collar_id, kind, severity, reason, action, opened, last_seen) "
                                    "VALUES (?,?,?,?,?,?,?)", (cid, kind, a["severity"], a["reason"], a["action"],
                                                               now, now))
            for key, r in open_.items():
                if key not in active and now - r["last_seen"] > ALERT_CLOSE_S:
                    self.db.execute("UPDATE alert SET closed=last_seen WHERE id=?", (r["id"],))
            rows = [dict(r) for r in self.db.execute("SELECT * FROM alert WHERE closed IS NULL")]
        return [_titled(r) for r in rows]

    def alerts(self, since, collar_id=None):
        """Open alerts plus the ones closed since `since`, newest first, with the cow's name."""
        sql = ("SELECT a.*, c.name FROM alert a LEFT JOIN cow c ON c.collar_id=a.collar_id "
               "WHERE (a.closed IS NULL OR a.closed>=?)")
        args = [since]
        if collar_id:
            sql += " AND a.collar_id=?"
            args.append(collar_id)
        return [_titled(r) for r in self.q(sql + " ORDER BY a.closed IS NOT NULL, a.opened DESC", args)]

    def set_verdict(self, aid, d):
        self._cows = None  # a verdict changes her status
        if not isinstance(d, dict) or d.get("verdict") not in VERDICTS + (None,):
            raise BadRequest(f"verdict must be one of {', '.join(VERDICTS)} or null")
        note = d.get("note")
        if note is not None and (not isinstance(note, str) or len(note) > 500):
            raise BadRequest("note must be a string up to 500 chars")
        with self.lock, self.db:
            if not self.db.execute("UPDATE alert SET verdict=?, verdict_note=?, verdict_ts=? WHERE id=?",
                                   (d.get("verdict"), note or None, int(time.time()), aid)).rowcount:
                raise LookupError

    def timeline(self, cid, since, from_bed=False):
        """from_bed: start at her latest arrival at a sleeping point (within the window), so the path resets daily."""
        rows, kept = self.q("SELECT ts, fix, lat, lon, alt, hdop, rest_s, graze_s FROM reading "
                            "WHERE collar_id=? AND ts>=? ORDER BY ts", (cid, since)), []
        for r in rows:  # live mode sends a fix every second; one per PATH_STEP_S is plenty (the path is smoothed anyway)
            if not kept or r["ts"] - kept[-1]["ts"] >= PATH_STEP_S:
                kept.append(r)
            else:  # keep the activity counters of the dropped readings (down detection reads them)
                for k in ("rest_s", "graze_s"):
                    if r[k] is not None:
                        kept[-1][k] = (kept[-1][k] or 0) + r[k]
        rows = kept
        if from_bed:
            sleeps = [f for f in self.features() if f["kind"] == "sleep" and f["geom"] == "point"]
            since = path_start(rows, sleeps, SIM["intents"].get(cid) == "sleeping") or since
            rows = [r for r in rows if r["ts"] >= since]
        return {**timeline(rows), "t0": since}

    def perimeters(self):
        return [f for f in self.features() if f["kind"] == "perimeter" and f["geom"] == "polygon"]

    def track(self, cid, since, bucket=None):
        """Her raw readings, or with `bucket` (s) one averaged row per bucket (the 24 h temperature chart)."""
        if bucket:
            return self.q("SELECT CAST(ts / ? AS INT) * ? + ? / 2 AS ts, AVG(temp_c) AS temp_c, AVG(batt_mv) AS batt_mv "
                          "FROM reading WHERE collar_id=? AND ts>=? GROUP BY CAST(ts / ? AS INT) ORDER BY 1",
                          (bucket, bucket, bucket, cid, since, bucket))
        return self.q("SELECT ts, fix, lat, lon, alt, hdop, sats, temp_c, batt_mv FROM reading "
                      "WHERE collar_id=? AND ts>=? ORDER BY ts", (cid, since))

    def episodes(self, cid, since):
        return down_episodes(self.q("SELECT ts, fix, lat, lon, alt, hdop, rest_s, graze_s FROM reading "
                                    "WHERE collar_id=? AND ts>=? ORDER BY ts", (cid, since)))

    def daily(self, cid, days):
        since = int(time.time()) - days * 86400
        pts = self.q("SELECT ts, fix, lat, lon, hdop, temp_c, rest_s, graze_s, walk_s FROM reading "
                     "WHERE collar_id=? AND ts>=? ORDER BY ts", (cid, since))
        sleeps = [f for f in self.features() if f["kind"] == "sleep" and f["geom"] == "point"]
        by_day = {}
        for p in pts:
            by_day.setdefault(time.strftime("%Y-%m-%d", time.localtime(p["ts"])), []).append(p)
        downs = {}
        for e in self.episodes(cid, since):
            d = downs.setdefault(time.strftime("%Y-%m-%d", time.localtime(e["start"])), [0, 0])
            d[0] += e["duration_s"]
            d[1] += 1
        milk = {}
        for e in self.q("SELECT ts, value FROM health_event WHERE collar_id=? AND kind='milk' AND ts>=?", (cid, since)):
            day = time.strftime("%Y-%m-%d", time.localtime(e["ts"]))
            milk[day] = milk.get(day, 0) + e["value"]
        out = []
        for day in sorted(set(by_day) | set(milk)):
            ps = by_day.get(day, [])
            t0 = int(time.mktime(time.strptime(day, "%Y-%m-%d")))
            m = day_metrics(ps, sleeps, t0, min(_day_after(t0), int(time.time())), milk.get(day))
            temps = [p["temp_c"] for p in ps if p["temp_c"] is not None]
            out.append({
                "day": day,
                "readings": len(ps),
                "dist_m": round(track_distance_m([(p["ts"], p["lat"], p["lon"], p["hdop"]) for p in ps])),
                "temp_avg": round(sum(temps) / len(temps), 1) if temps else None,
                "down_min": round(downs.get(day, [0, 0])[0] / 60),
                "down_bouts": downs.get(day, [0, 0])[1],
                # accelerometer hours that day (None for collars without one)
                **{k[:-2] + "_h": (round(sum(p[k] or 0 for p in ps) / 3600, 1)
                                   if any(p[k] is not None for p in ps) else None) for k in ACTIVITY},
                "sleep_h": m["sleep_area"], "milk_kg": m["milk"],
            })
        return out

    # ---- health ----
    def _rows_by_cow(self, t0, t1):
        rows, milk = {}, {}
        for r in self.q("SELECT collar_id, ts, fix, lat, lon, hdop, temp_c, rest_s, graze_s, walk_s FROM reading "
                        "WHERE ts>=? AND ts<? ORDER BY collar_id, ts", (t0, t1)):
            rows.setdefault(r["collar_id"], []).append(r)
        for e in self.q("SELECT collar_id, SUM(value) AS kg FROM health_event WHERE kind='milk' AND ts>=? AND ts<? "
                        "GROUP BY collar_id", (t0, t1)):
            milk[e["collar_id"]] = round(e["kg"], 1)
        return rows, milk

    def _profiles(self, sleeps, t0, t1):
        rows, milk = self._rows_by_cow(t0, t1)
        return {cid: day_metrics(rows.get(cid, []), sleeps, t0, t1, milk.get(cid)) for cid in set(rows) | set(milk)}

    def health(self, sleeps):
        """{collar_id: unusual(...)}: the last 24 h against her previous calendar days.
        Past days are cached (they only change when late, buffered uploads land, so yesterday is redone every 5 min);
        the last 24 h is cached for 1 min. Editing a sleeping point resets the cache."""
        with self.hlock:
            now = int(time.time())
            key = json.dumps(sleeps, sort_keys=True)
            if self._today and self._today[0] > now - 60 and self._today[1] == key:
                return self._today[2]
            if key != self._days_key:
                self._days, self._days_at, self._days_key = {}, {}, key
            t1 = int(time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1)))  # local midnight today
            past = {}
            for _ in range(BASELINE_DAYS):
                t0 = _day_before(t1)
                day = time.strftime("%Y-%m-%d", time.localtime(t0))
                if day not in self._days or (not past and self._days_at[day] < now - 300):
                    self._days[day], self._days_at[day] = self._profiles(sleeps, t0, t1), now
                past[day] = self._days[day]
                t1 = t0
            for day in set(self._days) - set(past):
                del self._days[day], self._days_at[day]
            today = relative_herd(relative_temp(self._profiles(sleeps, now - 86400, now)))
            # milk is logged once a day, so "today" is today's total if logged yet, else yesterday's (then not also
            # part of her usual)
            midnight = int(time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1)))
            milk_now = self._rows_by_cow(midnight, now + 1)[1]
            yday = next(iter(past))
            for cid in set(today) | set(milk_now) | set(past[yday]):
                kg = milk_now.get(cid)
                if kg is None and past[yday].get(cid, {}).get("milk") is not None:
                    kg = past[yday][cid]["milk"]
                    past[yday] = {**past[yday], cid: {**past[yday][cid], "milk": None}}
                today.setdefault(cid, dict.fromkeys(k for k, *_ in METRICS))["milk"] = kg
            past = [relative_herd(relative_temp(d)) for d in past.values()]  # newest first
            out = {}
            for cid in set(today) | {c for d in past for c in d}:
                mine = [d[cid] for d in past if cid in d]
                herd = [m for d in past for c, m in d.items() if c != cid]
                out[cid] = health_alerts(today.get(cid), mine, herd)
            self.herd_alert = heat_stress(today, past, now)
            self._today = (now, key, out)
            return out

    def health_events(self, cid, since):
        return self.q("SELECT * FROM health_event WHERE collar_id=? AND ts>=? ORDER BY ts DESC", (cid, since))

    def add_health_event(self, cid, e):
        self._cows = None  # status depends on this: recompute on the next cows()
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO cow (collar_id) VALUES (?)", (cid,))
            eid = self.db.execute("INSERT INTO health_event (collar_id, ts, kind, value, notes) VALUES (?,?,?,?,?)",
                                  (cid, e["ts"], e["kind"], e["value"], e["notes"])).lastrowid
        self._forget(e["ts"])
        return eid

    def delete_health_event(self, eid):
        self._cows = None  # status depends on this: recompute on the next cows()
        row = self.q("SELECT ts FROM health_event WHERE id=?", (eid,))
        with self.lock, self.db:
            if not self.db.execute("DELETE FROM health_event WHERE id=?", (eid,)).rowcount:
                raise LookupError
        self._forget(row[0]["ts"])

    def _forget(self, ts):
        """A milk entry changed: recompute that day and the last 24 h on the next request."""
        with self.hlock:
            self._days.pop(time.strftime("%Y-%m-%d", time.localtime(ts)), None)
            self._today = None


def _titled(r):
    return {**r, "title": ALERT_INFO.get(r["kind"], (r["kind"],))[0]}


def _day_before(t):
    """Local midnight one calendar day before local midnight t (DST-safe: days can be 23 or 25 h)."""
    y, m, d = time.localtime(t)[:3]
    return int(time.mktime((y, m, d - 1, 0, 0, 0, 0, 0, -1)))


def _day_after(t):
    y, m, d = time.localtime(t)[:3]
    return int(time.mktime((y, m, d + 1, 0, 0, 0, 0, 0, -1)))


def relative_temp(profiles):
    """{collar_id: day_metrics} -> same, with temp as her difference from the herd, compared hour by hour and then
    averaged: weather and time of day cancel out, and so do gaps (a cow only heard at noon isn't "warmer").
    The collar NTC reads skin/air, not body temperature, so only the difference means anything."""
    by_hour = {}
    for m in profiles.values():
        for h, t in (m.get("temp_h") or {}).items():
            by_hour.setdefault(h, []).append(t)
    herd = {h: sum(v) / len(v) for h, v in by_hour.items() if len(v) >= 2}
    out = {}
    for cid, m in profiles.items():
        diffs = [t - herd[h] for h, t in (m.get("temp_h") or {}).items() if h in herd]
        out[cid] = {**m, "temp": round(sum(diffs) / len(diffs), 2) if len(diffs) >= 6 else None}
    return out


# ---------- http ----------

class Handler(BaseHTTPRequestHandler):
    store = None  # set in main()

    def log_message(self, fmt, *args):
        pass  # quiet; ingest prints its own line

    def send_json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 64_000:
            raise BadRequest("body too large")
        try:
            return json.loads(self.rfile.read(n) or b"null")
        except ValueError:
            raise BadRequest("invalid JSON")

    def route(self, method):
        url = urlparse(self.path)
        parts = [p for p in url.path.split("/") if p]
        qs = parse_qs(url.query)
        try:
            if method == "POST" and parts == ["api", "telemetry"]:
                body = self.read_json()
                r = parse_reading(body)
                new = self.store.insert(r)
                if isinstance(body, dict) and isinstance(body.get("profile"), dict):  # collar-set defaults
                    self.store.update_profile(r["collar_id"], body["profile"], only_empty=True)
                print(f"{'new' if new else 'dup'} {r['collar_id']} seq={r['seq']} "
                      f"fix={bool(r['fix'])} t={r['temp_c']} batt={r['batt_mv']}", flush=True)
                return self.send_json(201 if new else 200, {"ok": True, "duplicate": not new, "now": int(time.time()),
                                                            "interval": 1 if SIM["open"].get(r["collar_id"], 0) > time.time() else 30})
            if parts == ["api", "sim"]:
                if method == "PUT":
                    b = self.read_json()
                    if "live" in b:
                        SIM["live"], SIM["live_until"] = b["live"], time.time() + 30
                        if b["live"]:  # several dashboards can each have a cow open; each renews every 10 s
                            now = time.time()
                            SIM["open"] = {k: t for k, t in SIM["open"].items() if t > now}
                            SIM["open"][str(b["live"])[:40]] = now + 30
                    if b.get("close") and b.get("close") != b.get("live"):
                        SIM["open"].pop(str(b["close"]), None)
                    if "clock" in b and b["clock"] in (None, "day", "night"):
                        SIM["clock"] = b["clock"]
                    if isinstance(b.get("intents"), dict):  # debug only: short strings per collar
                        SIM["intents"] = {str(k)[:40]: str(v)[:60] for k, v in list(b["intents"].items())[:500]}
                return self.send_json(200, {"live": SIM["live"] if SIM["live_until"] > time.time() else None,
                                            "clock": SIM["clock"], "intents": SIM["intents"],
                                            "now": int(time.time())})  # collars without GNSS set their clock here
            if method == "GET" and len(parts) == 3 and parts[:2] == ["api", "collar"]:  # collar asks: am I open?
                return self.send_json(200, {"interval": 1 if SIM["open"].get(parts[2], 0) > time.time() else 30,
                                            "now": int(time.time())})
            if method == "GET" and parts == ["api", "farm"]:
                farm = json.loads(FARM_FILE.read_text())
                return self.send_json(200, {k: farm[k] for k in ("name", "center", "tiles")})
            if parts == ["api", "features"]:
                if method == "GET":
                    return self.send_json(200, self.store.features())
                if method == "POST":
                    fid = self.store.save_feature(parse_feature(self.read_json()))
                    return self.send_json(201, {"id": fid})
            if len(parts) == 3 and parts[:2] == ["api", "features"] and method in ("PUT", "DELETE"):
                fid = int(parts[2])
                if method == "PUT":
                    self.store.save_feature(parse_feature(self.read_json()), fid)
                else:
                    self.store.delete_feature(fid)
                return self.send_json(200, {"ok": True})
            if method == "GET" and parts == ["api", "heatmap"]:
                hours = float(qs.get("hours", ["24"])[0])
                cell = min(max(float(qs.get("cell", ["10"])[0]), 2), 500)
                cid = qs.get("collar_id", [None])[0]
                since = int(float(qs["since"][0])) if "since" in qs else int(time.time() - hours * 3600)  # exact start
                return self.send_json(200, self.store.heatmap(since, cell, cid))
            if method == "GET" and parts == ["api", "cows"]:
                return self.send_json(200, self.store.cows())
            if len(parts) >= 3 and parts[:2] == ["api", "cows"]:
                cid = parts[2]
                if method == "PUT" and len(parts) == 3:
                    self.store.update_profile(cid, self.read_json() or {})
                    return self.send_json(200, {"ok": True})
                if method == "GET" and parts[3:] == ["track"]:
                    hours = float(qs.get("hours", ["24"])[0])
                    bucket = int(qs["bucket"][0]) if "bucket" in qs and qs["bucket"][0].isdigit() else None
                    return self.send_json(200, self.store.track(cid, int(time.time() - hours * 3600), bucket or None))
                if method == "GET" and parts[3:] == ["timeline"]:
                    hours = float(qs.get("hours", ["6"])[0])
                    return self.send_json(200, self.store.timeline(cid, int(time.time() - hours * 3600),
                                                                   qs.get("since", [""])[0] == "sleep"))
                if method == "GET" and parts[3:] == ["episodes"]:
                    hours = float(qs.get("hours", ["24"])[0])
                    return self.send_json(200, self.store.episodes(cid, int(time.time() - hours * 3600)))
                if method == "GET" and parts[3:] == ["daily"]:
                    return self.send_json(200, self.store.daily(cid, int(qs.get("days", ["14"])[0])))
                if parts[3:] == ["health"]:
                    if method == "GET":
                        days = float(qs.get("days", ["60"])[0])
                        return self.send_json(200, self.store.health_events(cid, int(time.time() - days * 86400)))
                    if method == "POST":
                        eid = self.store.add_health_event(cid, parse_health_event(self.read_json()))
                        return self.send_json(201, {"id": eid})
            if method == "GET" and parts == ["api", "alerts"]:
                days = float(qs.get("days", ["7"])[0])
                return self.send_json(200, self.store.alerts(int(time.time() - days * 86400),
                                                             qs.get("collar_id", [None])[0]))
            if method == "PUT" and len(parts) == 3 and parts[:2] == ["api", "alerts"]:
                self.store.set_verdict(int(parts[2]), self.read_json())
                return self.send_json(200, {"ok": True})
            if method == "DELETE" and len(parts) == 3 and parts[:2] == ["api", "health"]:
                self.store.delete_health_event(int(parts[2]))
                return self.send_json(200, {"ok": True})
            if method == "GET" and not parts[:1] == ["api"]:
                return self.static(url.path)
            self.send_json(404, {"error": "not found"})
        except BadRequest as e:
            self.send_json(400, {"error": str(e)})
        except LookupError:
            self.send_json(404, {"error": "not found"})
        except ValueError:
            self.send_json(400, {"error": "bad query parameter"})

    def static(self, path):
        f = (STATIC / path.lstrip("/")).resolve()
        if f.is_dir():
            f = f / "index.html"
        if STATIC.resolve() not in f.parents or not f.is_file():
            return self.send_json(404, {"error": "not found"})
        body = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(f.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_PUT(self):
        self.route("PUT")

    def do_DELETE(self):
        self.route("DELETE")


def main():
    ap = argparse.ArgumentParser(description="CowTie server")
    ap.add_argument("--host", default="0.0.0.0", help="0.0.0.0 = reachable from the LAN")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--db", default=str(Path(__file__).parent / "cowtie.db"))
    ap.add_argument("--reset-features", action="store_true",
                    help="throw away edited boundaries/zones/house and reload them from farm.json")
    a = ap.parse_args()
    Handler.store = Store(a.db)
    if a.reset_features:
        with Handler.store.db:
            Handler.store.db.execute("DELETE FROM feature")
    Handler.store.seed_features(json.loads(FARM_FILE.read_text()).get("features", []))
    def sweep():  # alerts open even when nobody has the dashboard open
        while True:
            try:
                Handler.store.cows()
            except Exception as e:  # noqa: BLE001  keep sweeping; one bad pass shouldn't stop alerts
                print(f"alert sweep failed: {e!r}", flush=True)
            time.sleep(60)
    threading.Thread(target=sweep, daemon=True).start()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"CowTie server on http://{a.host}:{a.port}  (db: {a.db})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

"""Score the server's per-cow health check (unusual days) against the simulator's ground truth.

Run: python3 sim/eval_unusual.py  -> false alarms per healthy cow-day, and how many sick days are caught.
Re-run after changing Z_ALERT / METRICS floors / MIN_OWN_DAYS in server/server.py, or BUDGET_* in sim/sim.py.
Temperature here is the cow's own (one cow, no herd to subtract), and there is no milk.

Then the specific patterns (server.health_alerts / collar_alerts / heat_stress), on a small simulated herd checked
every hour like the live server: false alarms per healthy cow-day for each alert kind, and for each scenario
(heat, lame, sick, calving, isolate, cast, collar-off, heatwave) whether its alert fired in time.
  python3 sim/eval_unusual.py            both parts (~3 min)
  python3 sim/eval_unusual.py patterns   only the patterns
"""
import bisect
import copy
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "sim"), str(ROOT / "server")]
from server import (BASELINE_DAYS, MIN_OWN_DAYS, collar_alerts, day_metrics, health_alerts, heat_stress,  # noqa: E402
                    at_sleeping_point, relative_herd, relative_temp, unusual)
from sim import Cow  # noqa: E402

FARM = {"lat": 38.9, "lon": -8.9, "alt": 5, "radius": 300, "spots": [(50, 50), (-80, 20)], "alt_noise": 0.25,
        "zones": {}, "house": None, "sleep": [(0.0, 0.0, 40, "21:00", "06:00")]}
BED = [{"coords": [[38.9, -8.9]], "props": {"radius_m": 40}}]  # the same sleeping point, as the server sees it
T0 = time.mktime((2026, 3, 1, 0, 0, 0, 0, 0, -1))  # fixed local midnight: the sim's day/night follows the clock


def run(seed, days, sick_from=None, step=300):
    """-> one day_metrics() per day, day 0 first. The cow is sick from day `sick_from` on."""
    cow, out, rows = Cow(seed + 1, FARM, random.Random(seed)), [], []
    for i in range(days * 86400 // step):
        cow.sick = sick_from is not None and i * step >= sick_from * 86400
        cow.step(step, T0 + i * step)
        rows.append(cow.reading(T0 + (i + 1) * step))
        if (i + 1) * step % 86400 == 0:
            d0 = T0 + len(out) * 86400
            out.append(day_metrics([{"fix": int(r["fix"]), "hdop": r.get("hdop"), **r} for r in rows],
                                   BED, d0, d0 + 86400))
            rows = []
    return out


def verdict(daily, today):
    """Check day `today` against the days before it, as the server would at the end of that day."""
    return unusual(daily[today], daily[max(0, today - BASELINE_DAYS):today])["reasons"]


class Herd:
    """A few cows in one paddock, checked every hour the way Store.cows()/Store.health() would."""
    STEP = 300

    def __init__(self, seed, n=6):
        self.cows = [Cow(seed * 100 + k + 1, FARM, random.Random(seed * 100 + k)) for k in range(n)]
        self.rows = {c.id: [] for c in self.cows}
        self.t, self.days = T0, []  # self.days: one relative {cid: profile} per calendar day, oldest first

    def run(self, hours, check=None):
        """Advance; call check(alerts_by_cow, t) every hour. alerts_by_cow: {cid: set of kinds} (+ "HERD")."""
        for i in range(int(hours * 3600 // self.STEP)):
            for c in self.cows:
                c.step(self.STEP, self.t)
                self.rows[c.id].append({"hdop": None, **c.reading(self.t + self.STEP)})
                self.rows[c.id][-1]["fix"] = int(self.rows[c.id][-1]["fix"])
            self.t += self.STEP
            if (self.t - T0) % 86400 == 0:
                d0 = self.t - 86400
                self.days.append(relative_herd(relative_temp(
                    {cid: day_metrics(self._window(cid, d0, self.t), BED, d0, self.t) for cid in self.rows})))
            if check and (self.t - T0) % 3600 == 0 and len(self.days) >= MIN_OWN_DAYS:
                check(self.alerts(), self.t)

    def _window(self, cid, t0, t1):
        rs = self.rows[cid]
        ts = [r["ts"] for r in rs]  # ponytail: rebuilt per call; fine for a few cows
        return rs[bisect.bisect_left(ts, t0):bisect.bisect_left(ts, t1)]

    def alerts(self):
        t = self.t
        today = relative_herd(relative_temp({cid: day_metrics(self._window(cid, t - 86400, t), BED, t - 86400, t)
                                             for cid in self.rows}))
        past = self.days[::-1][:BASELINE_DAYS]
        hour_temp = {}
        for cid in self.rows:
            v = [r["temp_c"] for r in self._window(cid, t - 3600, t + 1)]
            hour_temp[cid] = sum(v) / len(v)
        out = {}
        for cid in self.rows:
            mine = [d[cid] for d in past if cid in d]
            herd = [m for d in past for c, m in d.items() if c != cid]
            kinds = {a["kind"] for a in health_alerts(today[cid], mine, herd)["alerts"]}
            recent = self._window(cid, t - 8 * 3600, t + 1)
            last = next((r for r in reversed(recent) if r["fix"]), None)
            at_bed = last is not None and at_sleeping_point(last["lat"], last["lon"], BED)
            others = sorted(v for k, v in hour_temp.items() if k != cid)
            kinds |= {a["kind"] for a in collar_alerts(recent, others[len(others) // 2], at_bed)}
            out[cid] = kinds
        out["HERD"] = {"heat_stress"} if heat_stress(today, past, t) else set()
        return out


# scenario: (what to do to cow 0, hours to watch, alert kinds that count as caught)
SCENARIOS = {
    "heat": (lambda h, c: c.start_heat(h.t), 14, {"heat"}),
    "lame": (lambda h, c: setattr(c, "lame", True), 4 * 24, {"lame"}),
    "sick": (lambda h, c: setattr(c, "sick", True), 30, {"ill"}),
    "calving": (lambda h, c: c.start_calving(h.t), 14, {"calving"}),
    "isolate": (lambda h, c: c.isolate(), 8, {"isolated", "calving"}),
    "cast": (lambda h, c: setattr(c, "cast", True), 6, {"cast"}),
    "collar-off": (lambda h, c: setattr(c, "collar_off", True), 4, {"collar_off"}),
    "heatwave": (lambda h, c: c.farm.__setitem__("heatwave", True), 6, {"heat_stress"}),
}


def eval_patterns(seeds=range(4), days=14, branch_day=10):
    fa, cow_days, caught, delay = {}, 0, {k: 0 for k in SCENARIOS}, {k: [] for k in SCENARIOS}
    for s in seeds:
        herd, fired = Herd(s), {}

        def note(al, t):
            day = (t - T0 - 1) // 86400
            for cid, kinds in al.items():
                for k in kinds:
                    fired.setdefault(k, set()).add((cid, day))
        herd.run(branch_day * 24 - 10, note)  # branch at 14:00: heat stress needs the afternoon
        snap = copy.deepcopy(herd)
        herd.run(days * 24 - (branch_day * 24 - 10), note)
        cow_days += len(herd.cows) * (days - MIN_OWN_DAYS)
        for k, v in fired.items():
            fa[k] = fa.get(k, 0) + len(v)
        for name, (start, hours, want) in SCENARIOS.items():
            h = copy.deepcopy(snap)
            start(h, h.cows[0])
            t_start, hit = h.t, []

            def watch(al, t):
                target = al["HERD"] if name == "heatwave" else al[h.cows[0].id]
                if not hit and target & want:
                    hit.append(t)
            h.run(hours, watch)
            if hit:
                caught[name] += 1
                delay[name].append((hit[0] - t_start) / 3600)
    print(f"patterns, healthy herd ({cow_days} cow-days, checked hourly): false alarms per cow-day by kind:")
    print("  " + (", ".join(f"{k} {v / cow_days:.1%}" for k, v in sorted(fa.items())) or "none"))
    for name in SCENARIOS:
        d = delay[name]
        print(f"  {name:10} caught {caught[name]}/{len(seeds)}" + (f", after {sum(d) / len(d):.1f} h on average" if d else ""))
    return fa, cow_days, caught


if __name__ == "__main__":
    if sys.argv[1:] == ["patterns"]:
        eval_patterns()
        sys.exit()
    seeds, days = range(20), 30
    alarms, checked, why = 0, 0, {}
    for s in seeds:
        daily = run(s, days)
        for d in range(MIN_OWN_DAYS, days):
            checked += 1
            r = verdict(daily, d)
            alarms += bool(r)
            for x in r:
                why[x.split(" ")[0]] = why.get(x.split(" ")[0], 0) + 1
    caught = sum(bool(verdict(run(s, 23, sick_from=22), 22)) for s in seeds)
    print(f"healthy: {alarms} false alarms in {checked} cow-days ({alarms / checked:.1%})  by metric: {why}")
    print(f"sick (1 day): caught {caught}/{len(seeds)}")
    eval_patterns()

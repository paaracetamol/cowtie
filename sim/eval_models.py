"""Evaluate the behaviour and anomaly models and draw the charts in README.md ("Models") into docs/img/.

    python3 sim/eval_models.py          (~3 min)

1. Behaviour classifier: per-class F1 and confusion matrices, old vs new (from model/activity_model.json; run
   `python3 model/train_activity.py <WASP-lab repo> --compare` first to refresh them).
2. Anomaly detection on a GRADUAL illness: the cow gets a little sicker every day (sick_level += RAMP per day), the way
   most disease builds up before it is obvious. Each day is checked like the server does at the end of the day,
   sweeping the thresholds: false alarms per healthy cow-day against how many days after onset she is first flagged.
   Compared: the single-day robust z of any metric (Z_ALERT swept) and the CUSUM of the sickness index (SICK_H swept).
3. The circadian model: one cow's expected hourly activity (median and quartile band of her past days) against a
   normal day and a sick day.
4. One trace: the largest single-metric z and the sickness-index CUSUM, day by day, for a cow falling ill.
Everything runs on the simulator, so the absolute numbers say how the models behave on the simulator's cows, not on a
real herd (see README).
"""
import json
import math
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "sim"), str(ROOT / "server")]
import server as S  # noqa: E402
from eval_unusual import BED, FARM, T0  # noqa: E402
from sim import Cow  # noqa: E402

OUT = ROOT / "docs" / "img"
SEEDS, DAYS, ONSET, RAMP, WATCH = range(30), 36, 26, 0.12, 10  # sick_level 0.12 on day 1 of illness, 0.6 by day 5
FLAG = [k for k, *_, a in S.METRICS if a]


def simulate(seed, days, onset=None, step=300):
    """-> one day_metrics() per day. From day `onset` on she is sick, sick_level = RAMP * days since onset."""
    cow, out, rows = Cow(seed + 1, FARM, random.Random(seed)), [], []
    for i in range(days * 86400 // step):
        day = i * step // 86400
        cow.sick = onset is not None and day >= onset
        cow.sick_level = min(1.0, RAMP * (day - onset + 1)) if cow.sick else 1.0
        cow.step(step, T0 + i * step)
        r = cow.reading(T0 + (i + 1) * step)
        rows.append({**r, "fix": int(r["fix"]), "hdop": r.get("hdop")})
        if (i + 1) * step % 86400 == 0:
            d0 = T0 + len(out) * 86400
            out.append(S.day_metrics(rows, BED, d0, d0 + 86400))
            rows = []
    return out


def scores(daily, d):
    """Day d checked against the days before it (newest first) -> (max |z| over the flagging metrics, sickness CUSUM)."""
    past = daily[max(0, d - S.BASELINE_DAYS - S.DRIFT_DAYS):d][::-1]
    today, past, _ = S.with_rhythm(daily[d], past)
    res = S.unusual(today, past[:S.BASELINE_DAYS])
    zmax = max((abs(res["metrics"][k]["z"]) for k in FLAG if res["metrics"][k]["z"] is not None), default=0)
    return zmax, S.sick_cusum(today, past)["s"]


def detector_runs():
    healthy, sick = [], []  # healthy: [(z, s)] per checked cow-day; sick: per cow, [(z, s)] for day 0.. of illness
    for seed in SEEDS:
        h = simulate(seed, DAYS)
        healthy += [scores(h, d) for d in range(S.MIN_OWN_DAYS + S.DRIFT_DAYS, DAYS)]
        s = simulate(seed, ONSET + WATCH, onset=ONSET)
        sick.append([scores(s, d) for d in range(ONSET, ONSET + WATCH)])
        print(f"  seed {seed} done", flush=True)
    return healthy, sick


def operating_curve(healthy, sick, z_alert, sick_h):
    flag = lambda zs: zs[0] > z_alert or zs[1] >= sick_h  # noqa: E731
    fa = sum(flag(x) for x in healthy) / len(healthy)
    delays = [next((i + 1 for i, x in enumerate(cow) if flag(x)), WATCH + 1) for cow in sick]
    return fa, sum(delays) / len(delays), sum(d <= 3 for d in delays) / len(delays)


# ---------- tiny SVG charts (stdlib only). Palette: dataviz reference palette, light surface ----------
INK, INK2, GRID, SURF = "#191919", "#666666", "#e6e6e6", "#ffffff"
SERIES = ["#257de0", "#f47230", "#00b894"]
SEQ = ["#eef5fd", "#c6dcf7", "#8fbaf0", "#4f93e6", "#257de0", "#1a5aa6", "#103a6b"]  # one hue, light -> dark
FONT = 'font-family="system-ui,-apple-system,Segoe UI,sans-serif"'


def _svg(w, h, body, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
            f'aria-label="{title}" {FONT}><rect width="{w}" height="{h}" fill="{SURF}"/>'
            f'<text x="16" y="24" font-size="15" font-weight="600" fill="{INK}">{title}</text>{body}</svg>\n')


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _axes(x0, y0, x1, y1, xt, yt, xl, yl, fx, fy):
    """Grid, ticks and axis labels. xt/yt: tick values; fx/fy: value -> pixel."""
    b = []
    for v in yt:
        y = fy(v)
        b.append(f'<line x1="{x0}" x2="{x1}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}"/>'
                 f'<text x="{x0 - 6}" y="{y + 4:.1f}" font-size="11" fill="{INK2}" text-anchor="end">{v:g}</text>')
    for v in xt:
        x = fx(v)
        b.append(f'<text x="{x:.1f}" y="{y0 + 16}" font-size="11" fill="{INK2}" text-anchor="middle">{v:g}</text>')
    b.append(f'<line x1="{x0}" x2="{x1}" y1="{y0}" y2="{y0}" stroke="{INK2}"/>')
    b.append(f'<text x="{(x0 + x1) / 2}" y="{y0 + 34}" font-size="12" fill="{INK2}" text-anchor="middle">{_esc(xl)}</text>')
    b.append(f'<text transform="translate({x0 - 40},{(y0 + y1) / 2}) rotate(-90)" font-size="12" fill="{INK2}" '
             f'text-anchor="middle">{_esc(yl)}</text>')
    return b


def _legend(items, x, y):
    b = []
    for i, (name, color) in enumerate(items):
        b.append(f'<rect x="{x}" y="{y + i * 18 - 9}" width="12" height="4" rx="2" fill="{color}"/>'
                 f'<text x="{x + 18}" y="{y + i * 18 - 3}" font-size="12" fill="{INK}">{_esc(name)}</text>')
    return b


def line_chart(path, title, series, xl, yl, xt, yt, band=None, hline=None):
    """series: [(name, [(x, y)], color, dots)]; band: (color, [(x, lo, hi)]); hline: (y, label). Legend on top."""
    top = 44 + 18 * len(series)
    W, H, x0, y0, x1, y1 = 640, top + 260, 64, top + 210, 620, top + 10
    fx = lambda v: x0 + (v - xt[0]) / (xt[-1] - xt[0]) * (x1 - x0)  # noqa: E731
    fy = lambda v: y0 - (v - yt[0]) / (yt[-1] - yt[0]) * (y0 - y1)  # noqa: E731
    b = _axes(x0, y0, x1, y1, xt, yt, xl, yl, fx, fy)
    if band:
        color, pts = band
        poly = [(fx(x), fy(hi)) for x, lo, hi in pts] + [(fx(x), fy(lo)) for x, lo, hi in pts[::-1]]
        b.append(f'<polygon points="{" ".join(f"{a:.1f},{c:.1f}" for a, c in poly)}" fill="{color}" opacity="0.18"/>')
    if hline:
        y = fy(hline[0])
        b.append(f'<line x1="{x0}" x2="{x1}" y1="{y:.1f}" y2="{y:.1f}" stroke="{INK2}" stroke-dasharray="4 4"/>'
                 f'<text x="{x1}" y="{y - 5:.1f}" font-size="11" fill="{INK2}" text-anchor="end">{_esc(hline[1])}</text>')
    for name, pts, color, dots in series:
        d = " ".join(f"{'M' if i == 0 else 'L'}{fx(x):.1f},{fy(y):.1f}" for i, (x, y) in enumerate(pts))
        b.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round"/>')
        if dots:
            for x, y in pts:
                b.append(f'<circle cx="{fx(x):.1f}" cy="{fy(y):.1f}" r="4" fill="{color}" stroke="{SURF}" '
                         f'stroke-width="2"><title>{_esc(name)}: {x:g}, {y:.2f}</title></circle>')
    b += _legend([(n, c) for n, _, c, _ in series], 16, 50)
    (OUT / path).write_text(_svg(W, H, "".join(b), title))


def bar_chart(path, title, groups, series, yl, yt):
    """groups: names on x; series: [(name, [value per group], color)]."""
    W, H, x0, y0, x1, y1 = 640, 340, 64, 290, 620, 100
    fy = lambda v: y0 - (v - yt[0]) / (yt[-1] - yt[0]) * (y0 - y1)  # noqa: E731
    b = _axes(x0, y0, x1, y1, [], yt, "", yl, lambda v: 0, fy)
    gw = (x1 - x0) / len(groups)
    bw = min(48, (gw - 24) / len(series))
    for g, name in enumerate(groups):
        cx = x0 + gw * (g + 0.5)
        b.append(f'<text x="{cx:.1f}" y="{y0 + 18}" font-size="12" fill="{INK}" text-anchor="middle">{_esc(name)}</text>')
        for k, (sname, vals, color) in enumerate(series):
            x = cx - len(series) * bw / 2 + k * bw + 1
            y = fy(vals[g])
            b.append(f'<path d="M{x:.1f},{y0} V{y + 4:.1f} q0,-4 4,-4 H{x + bw - 6:.1f} q4,0 4,4 V{y0} Z" fill="{color}">'
                     f'<title>{_esc(sname)}, {_esc(name)}: {vals[g]:.2f}</title></path>'
                     f'<text x="{x + (bw - 2) / 2:.1f}" y="{y - 5:.1f}" font-size="11" fill="{INK}" '
                     f'text-anchor="middle">{vals[g]:.2f}</text>')
    b += _legend([(n, c) for n, _, c in series], 16, 50)
    (OUT / path).write_text(_svg(W, H, "".join(b), title))


def confusion_chart(path, title, panels, labels):
    """panels: [(subtitle, {truth: {pred: count}})]; cells shaded by the row share (recall)."""
    cell, W, H = 64, 40 + len(panels) * 300, 330
    b = []
    for p, (sub, conf) in enumerate(panels):
        ox, oy = 110 + p * 300, 80
        b.append(f'<text x="{ox}" y="{oy - 30}" font-size="13" font-weight="600" fill="{INK}">{_esc(sub)}</text>'
                 f'<text x="{ox + cell * 1.5}" y="{oy - 10}" font-size="11" fill="{INK2}" text-anchor="middle">'
                 f'predicted</text>')
        for i, t in enumerate(labels):
            n = sum(conf[t].values())
            b.append(f'<text x="{ox - 6}" y="{oy + i * cell + cell / 2 + 4}" font-size="11" fill="{INK2}" '
                     f'text-anchor="end">{t}</text>')
            for j, pr in enumerate(labels):
                share = conf[t][pr] / n
                fill = SEQ[min(len(SEQ) - 1, int(share * (len(SEQ) - 1) + 0.5))]
                ink = SURF if share > 0.55 else INK
                b.append(f'<rect x="{ox + j * cell + 1}" y="{oy + i * cell + 1}" width="{cell - 2}" height="{cell - 2}" '
                         f'rx="4" fill="{fill}"><title>truth {t}, predicted {pr}: {conf[t][pr]} ({share:.1%})</title>'
                         f'</rect><text x="{ox + j * cell + cell / 2}" y="{oy + i * cell + cell / 2 + 4}" '
                         f'font-size="12" fill="{ink}" text-anchor="middle">{share:.0%}</text>')
        for j, pr in enumerate(labels):
            b.append(f'<text x="{ox + j * cell + cell / 2}" y="{oy + 3 * cell + 16}" font-size="11" fill="{INK2}" '
                     f'text-anchor="middle">{pr}</text>')
        b.append(f'<text transform="translate({ox - 70},{oy + cell * 1.5}) rotate(-90)" font-size="11" fill="{INK2}" '
                 f'text-anchor="middle">true behaviour</text>')
    (OUT / path).write_text(_svg(W, H, "".join(b), title))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    summary = {}
    # 1. classifier
    model = json.loads((ROOT / "model" / "activity_model.json").read_text())
    comp = model.get("comparison") or {}
    old, new = comp.get("v1 features, nearest centroid (old)"), comp.get("v2 features, naive Bayes + HMM filter")
    if old and new and "confusion" in old:
        labs = ["resting", "grazing", "walking"]
        names = list(comp)
        bar_chart("classifier_f1.svg", "Behaviour classifier: F1 on cows it never saw (leave-one-cow-out)",
                  labs + ["macro avg"],
                  [("old: nearest centroid, 5 features", [old["f1"][c] for c in labs] + [sum(old["f1"].values()) / 3],
                    SERIES[0]),
                   ("new: naive Bayes + HMM filter, 10 features", [new["f1"][c] for c in labs] +
                    [sum(new["f1"].values()) / 3], SERIES[1])],
                  "F1", [0, 0.2, 0.4, 0.6, 0.8, 1.0])
        confusion_chart("classifier_confusion.svg", "Where the classifier goes wrong (row = true behaviour)",
                        [("old: nearest centroid", old["confusion"]), ("new: naive Bayes + HMM", new["confusion"])],
                        labs)
        summary["classifier"] = {n: {"accuracy": v["accuracy"], "macro_f1": round(sum(v["f1"].values()) / 3, 3)}
                                 for n, v in comp.items() if n in names}
    else:
        print("no comparison in activity_model.json: run model/train_activity.py <repo> --compare for chart 1")

    # 2. gradual illness: detection delay vs false alarms
    print("simulating detector runs...")
    healthy, sick = detector_runs()
    zs = [2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 6.0, 8.0]
    hs = [2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0, 8.0]
    only_z = [operating_curve(healthy, sick, z, math.inf) for z in zs]
    with_cusum = [operating_curve(healthy, sick, math.inf, h) for h in hs]
    line_chart("detector_tradeoff.svg", "Gradual illness: days to first flag vs false alarms",
               [("old: any metric's daily z past Z_ALERT (2.5-8)", [(fa * 100, d) for fa, d, _ in only_z], SERIES[0],
                 True),
                ("new: CUSUM of the sickness index (SICK_H 2-8)", [(fa * 100, d) for fa, d, _ in with_cusum],
                 SERIES[1], True)],
               "false alarms per healthy cow-day (%)", "days from onset to first flag (mean)",
               [0, 1, 2, 3, 4, 5, 6], [0, 2, 4, 6, 8, 10, 12])
    cur_z, cur_c = (operating_curve(healthy, sick, S.Z_ALERT, math.inf),
                    operating_curve(healthy, sick, math.inf, S.SICK_H))
    summary["detector"] = {
        "healthy_cow_days": len(healthy), "sick_cows": len(sick), "ramp_per_day": RAMP,
        "daily_z_only": {"false_alarm_rate": round(cur_z[0], 4), "mean_delay_days": round(cur_z[1], 2),
                         "caught_within_3_days": round(cur_z[2], 3)},
        "sickness_cusum": {"false_alarm_rate": round(cur_c[0], 4), "mean_delay_days": round(cur_c[1], 2),
                               "caught_within_3_days": round(cur_c[2], 3)},
        "sweep_z": [[z, round(fa, 4), round(d, 2)] for z, (fa, d, _) in zip(zs, only_z)],
        "sweep_cusum": [[h, round(fa, 4), round(d, 2)] for h, (fa, d, _) in zip(hs, with_cusum)]}

    # 3. circadian profile, 4. CUSUM trace: one cow
    seed = 3
    days = simulate(seed, ONSET + 6, onset=ONSET)
    past = days[ONSET - S.BASELINE_DAYS:ONSET]
    prof = S.rhythm_profile(past)
    q = {}
    for h in range(24):
        v = sorted(d["act_h"][h] for d in past if h in (d.get("act_h") or {}))
        q[h] = (v[len(v) // 4], v[3 * len(v) // 4])
    sick_day = days[ONSET + 4]
    line_chart("circadian_profile.svg", "Circadian model: her expected activity by hour vs actual",
               [("expected (median of her last 21 days)", [(h, prof[h] * 100) for h in sorted(prof)], SERIES[0], False),
                ("a normal day", [(h, v * 100) for h, v in sorted(days[ONSET - 1]["act_h"].items())], SERIES[2], True),
                (f"day 5 of a gradual illness (rhythm r = {S.rhythm_score(sick_day, prof):.2f})",
                 [(h, v * 100) for h, v in sorted(sick_day["act_h"].items())], SERIES[1], True)],
               "hour of day", "active (grazing + walking), % of the hour", [0, 4, 8, 12, 16, 20, 24],
               [0, 20, 40, 60, 80, 100], band=(SERIES[0], [(h, q[h][0] * 100, q[h][1] * 100) for h in sorted(q)]),
)
    trace, zline, iline = [], [], []
    for d in range(ONSET - 6, ONSET + 6):
        hist = days[max(0, d - S.BASELINE_DAYS - S.DRIFT_DAYS):d][::-1]
        zmax, _ = scores(days, d)
        sk = S.sick_cusum(days[d], hist)
        zline.append((d - ONSET + 1, zmax))
        iline.append((d - ONSET + 1, sk["index"] or 0))
        trace.append((d - ONSET + 1, sk["s"]))
    line_chart("cusum_trace.svg", "One cow falling ill: old single-day check vs sickness CUSUM",
               [(f"old: largest single-metric |z| (flags past {S.Z_ALERT:g})", zline, SERIES[0], True),
                ("sickness index (that day)", iline, SERIES[2], True),
                (f"new: CUSUM of the index (flags at {S.SICK_H:g})", trace, SERIES[1], True)],
               "day (1 = first day of illness)", "score (robust sd units)", list(range(-5, 7)),
               [-2, 0, 2, 4, 6, 8, 10, 12], hline=(S.SICK_H, f"SICK_H = {S.SICK_H:g}"))
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    t = time.time()
    main()
    print(f"charts in {OUT} ({time.time() - t:.0f} s)")

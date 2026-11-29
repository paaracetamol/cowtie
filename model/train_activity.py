
import csv
import json
import math
import sys
from datetime import datetime
from pathlib import Path

RATE_HZ = 10
WINDOW = 50
LABELS = {"Resting": "resting", "Standing": "resting", "Drinking": "resting", "Licking": "resting",
          "Grazing": "grazing", "Walking": "walking"}
CLASSES = ("grazing", "resting", "walking")
FEATURES = ["abs_gx", "abs_gy", "abs_gz", "log_vedba", "log_jerk", "log_sd_x", "log_sd_y", "log_sd_z",
            "gait_band", "step_ac"]
CHAIN_GAP_S = 10
MIN_SD = 0.05
OUT = Path(__file__).with_name("activity_model.json")


def features(w):
    n = len(w)
    m = [sum(s[k] for s in w) / n for k in range(3)]
    g = math.sqrt(sum(x * x for x in m)) or 1.0
    dyn = [math.sqrt(sum((s[k] - m[k]) ** 2 for k in range(3))) for s in w]
    ve = sum(dyn) / n
    sd = [math.sqrt(sum((s[k] - m[k]) ** 2 for s in w) / n) for k in range(3)]
    jerk = sum(sum(abs(b[k] - a[k]) for k in range(3)) for a, b in zip(w, w[1:])) / (n - 1)
    d0 = [x - ve for x in dyn]
    total = band = 0.0
    for f in range(1, n // 2):
        re = sum(x * math.cos(2 * math.pi * f * i / n) for i, x in enumerate(d0))
        im = sum(x * math.sin(2 * math.pi * f * i / n) for i, x in enumerate(d0))
        total += re * re + im * im
        if 0.6 <= f * RATE_HZ / n <= 2.5:
            band += re * re + im * im
    var = sum(x * x for x in d0) or 1e-9
    ac = max(sum(d0[i] * d0[i + lag] for i in range(n - lag)) / var for lag in range(RATE_HZ // 2, RATE_HZ * 3 // 2 + 1))
    return [abs(m[0]) / g, abs(m[1]) / g, abs(m[2]) / g, math.log(ve + 1e-3), math.log(jerk + 1e-3),
            *[math.log(s + 1e-3) for s in sd], band / (total or 1e-9), ac]


def load(root, feat=features):
    clips = []
    for f in Path(root).glob("*/*.csv"):
        parts = f.stem.split("_")
        with open(f, newline="") as fh:
            rows = list(csv.DictReader(fh))
        if not rows:
            continue
        acc = [(float(r["MPU9250_AX"]), float(r["MPU9250_AY"]), float(r["MPU9250_AZ"])) for r in rows]
        t0 = datetime.strptime(rows[0]["Time"][:19], "%Y-%m-%d %H:%M:%S").timestamp()
        clips.append((parts[2], t0, t0 + len(rows) / RATE_HZ, LABELS.get(parts[1]), acc))
    clips.sort(key=lambda c: c[:2])
    chains = []
    for cow, t0, t1, label, acc in clips:
        if not chains or chains[-1][0] != cow or t0 - chains[-1][1] > CHAIN_GAP_S:
            chains.append([cow, t1, []])
        chains[-1][1] = t1
        chains[-1][2] += [(label, feat(acc[i:i + WINDOW])) for i in range(0, len(acc) - WINDOW + 1, WINDOW)]
    return [(cow, wins) for cow, _, wins in chains]


def fit(chains, prior=True):
    data = [(lab, x) for _, wins in chains for lab, x in wins if lab]
    model = {"classes": {}, "transitions": {}}
    for c in CLASSES:
        xs = [x for lab, x in data if lab == c]
        mu = [sum(x[j] for x in xs) / len(xs) for j in range(len(xs[0]))]
        sd = [max(math.sqrt(sum((x[j] - mu[j]) ** 2 for x in xs) / len(xs)), MIN_SD) for j in range(len(mu))]
        model["classes"][c] = {"mean": [round(v, 4) for v in mu], "sd": [round(v, 4) for v in sd],
                               "log_prior": round(math.log(len(xs) / len(data)), 4) if prior else 0.0}
    for a in CLASSES:
        cnt = {b: 1.0 for b in CLASSES}
        for _, wins in chains:
            for (x, _), (y, _) in zip(wins, wins[1:]):
                if x == a and y:
                    cnt[y] += 1
        model["transitions"][a] = {b: round(v / sum(cnt.values()), 4) for b, v in cnt.items()}
    return model


def loglik(model, x):
    return {c: p["log_prior"] + sum(-0.5 * ((x[j] - mu) / sd) ** 2 - math.log(sd)
                                    for j, (mu, sd) in enumerate(zip(p["mean"], p["sd"])))
            for c, p in model["classes"].items()}


def predict(model, x):
    ll = loglik(model, x)
    return max(ll, key=ll.get)


def filter_step(model, belief, x):
    ll = loglik(model, x)
    top = max(ll.values())
    e = {c: math.exp(v - top) for c, v in ll.items()}
    T = model["transitions"]
    p = e if belief is None else {b: e[b] * sum(belief[a] * T[a][b] for a in CLASSES) for b in CLASSES}
    z = sum(p.values())
    return {c: v / z for c, v in p.items()}


def predict_chain(model, xs, smooth=True):
    out, belief = [], None
    for x in xs:
        if smooth:
            belief = filter_step(model, belief, x)
            out.append(max(belief, key=belief.get))
        else:
            out.append(predict(model, x))
    return out


def leave_one_cow_out(chains, smooth=True, fitter=fit, predictor=None):
    conf = {(a, b): 0 for a in CLASSES for b in CLASSES}
    for cow in sorted({c for c, _ in chains}):
        model = fitter([ch for ch in chains if ch[0] != cow])
        for c, wins in chains:
            if c != cow:
                continue
            pred = (predictor or predict_chain)(model, [x for _, x in wins], smooth)
            for (lab, _), p in zip(wins, pred):
                if lab:
                    conf[lab, p] += 1
    return conf


def scores(conf):
    f1 = {}
    for a in CLASSES:
        tp = conf[a, a]
        p = tp / max(sum(conf[b, a] for b in CLASSES), 1)
        r = tp / max(sum(conf[a, b] for b in CLASSES), 1)
        f1[a] = round(2 * p * r / max(p + r, 1e-9), 3)
    acc = round(sum(conf[a, a] for a in CLASSES) / sum(conf.values()), 3)
    return acc, f1


def fit_centroid(chains):
    data = [(lab, x) for _, wins in chains for lab, x in wins if lab]
    n = len(data[0][1])
    mean = [sum(x[j] for _, x in data) / len(data) for j in range(n)]
    sc = [math.sqrt(sum((x[j] - mean[j]) ** 2 for _, x in data) / len(data)) or 1.0 for j in range(n)]
    cen = {c: [sum(x[j] for lab, x in data if lab == c) / sum(lab == c for lab, _ in data) for j in range(n)]
           for c in CLASSES}
    return sc, cen


def predict_centroid(model, xs, _smooth):
    sc, cen = model
    return [min(cen, key=lambda c: sum(((x[j] - v) / sc[j]) ** 2 for j, v in enumerate(cen[c]))) for x in xs]


def features_v1(w):
    n = len(w)
    m = [sum(s[k] for s in w) / n for k in range(3)]
    g = math.sqrt(sum(x * x for x in m)) or 1.0
    sd = sum(math.sqrt(sum((s[k] - m[k]) ** 2 for s in w) / n) for k in range(3))
    act = sum(sum(abs(b[k] - a[k]) for k in range(3)) for a, b in zip(w, w[1:])) / (n - 1)
    return [abs(m[0]) / g, abs(m[1]) / g, abs(m[2]) / g, math.log(sd + 1e-3), math.log(act + 1e-3)]


def report(name, conf):
    acc, f1 = scores(conf)
    print(f"{name:42} acc {acc:.3f}  macro F1 {sum(f1.values()) / 3:.3f}  " +
          "  ".join(f"{c} {f1[c]:.2f}" for c in CLASSES))
    return acc, f1


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        sys.exit(__doc__)
    chains = load(args[0])
    if not chains:
        sys.exit(f"no labelled CSVs under {args[0]}")
    n = sum(lab is not None for _, w in chains for lab, _ in w)
    print(f"{n} labelled windows of {WINDOW / RATE_HZ:g} s, {len(chains)} recordings, {len({c for c, _ in chains})} cows")
    comparison = {}
    if "--compare" in sys.argv:
        old = load(args[0], features_v1)
        for name, ch, kw in (
                ("v1 features, nearest centroid (old)", old, dict(fitter=fit_centroid, predictor=predict_centroid)),
                ("v1 features, naive Bayes", old, dict(smooth=False)),
                ("v2 features, nearest centroid", chains, dict(fitter=fit_centroid, predictor=predict_centroid)),
                ("v2 features, naive Bayes", chains, dict(smooth=False)),
                ("v2 features, naive Bayes + HMM filter", chains, {})):
            c = leave_one_cow_out(ch, **kw)
            acc, f1 = report(name, c)
            comparison[name] = {"accuracy": acc, "f1": f1, "confusion": {a: {b: c[a, b] for b in CLASSES} for a in CLASSES}}
    conf = leave_one_cow_out(chains)
    acc, f1 = report("chosen: v2 + naive Bayes + HMM filter", conf)
    print("leave-one-cow-out confusion (rows = truth):")
    print(" " * 9 + "".join(f"{b:>9}" for b in CLASSES))
    for a in CLASSES:
        print(f"{a:9}" + "".join(f"{conf[a, b]:9}" for b in CLASSES))
    model = fit(chains)
    model.update(rate_hz=RATE_HZ, window=WINDOW, features=FEATURES,
                 loco={"accuracy": acc, "f1": f1, "confusion": {a: {b: conf[a, b] for b in CLASSES} for a in CLASSES}})
    if comparison:
        model["comparison"] = comparison
    elif OUT.exists():
        model["comparison"] = json.loads(OUT.read_text()).get("comparison", {})
    OUT.write_text(json.dumps(model, indent=1) + "\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()

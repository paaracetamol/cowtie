"""Train the collar's activity classifier (resting / grazing / walking) on the WASP-lab dataset.

    git clone https://github.com/WASP-lab/db-cow-walking /some/dir
    python3 model/train_activity.py /some/dir      -> leave-one-cow-out scores + model/activity_model.json

Data: 10 Holstein cows, free grazing in Chile, neck IoT collar, MPU9250 accelerometer at 10 Hz, labelled from video
(Morales-Vargas et al. 2025, doi:10.3389/fvets.2025.1630083). The data is not copied into this repo.

Why only 3 classes: at the neck, lying and standing still look alike (here F1 ~0.5; MmCows' neck IMU got 0.70+-0.76),
so both count as "resting". Grazing (head down) and walking (rhythmic steps) are clear.
Why abs() on the gravity axes: collars get mounted either way round (grazing tilts y to -0.7 on some cows, +0.7 on
others), and the sign-free features carry across cows.

The model is a nearest centroid over 5 numbers per 5 s window. It is small enough for the ESP32: subtract, divide,
square, sum, 3 times. The firmware has to compute the features exactly like `features()`, with its axes mapped to
the MPU9250's (x along the neck, y up/down, z sideways).
"""
import csv
import json
import math
import sys
from pathlib import Path

RATE_HZ = 10
WINDOW = 50  # samples = 5 s. 10 s scored the same, but walking bouts are short (avg 14 s)
LABELS = {"Resting": "resting", "Standing": "resting", "Drinking": "resting", "Licking": "resting",
          "Grazing": "grazing", "Walking": "walking"}  # the other misc. behaviours are short transitions: skipped
OUT = Path(__file__).with_name("activity_model.json")


def features(w):
    """w: [(ax, ay, az)] in any unit -> [|gx|, |gy|, |gz|, log spread, log activity]."""
    n = len(w)
    m = [sum(s[k] for s in w) / n for k in range(3)]
    g = math.sqrt(sum(x * x for x in m)) or 1.0
    sd = sum(math.sqrt(sum((s[k] - m[k]) ** 2 for s in w) / n) for k in range(3))
    act = sum(sum(abs(b[k] - a[k]) for k in range(3)) for a, b in zip(w, w[1:])) / (n - 1)
    return [abs(m[0]) / g, abs(m[1]) / g, abs(m[2]) / g, math.log(sd + 1e-3), math.log(act + 1e-3)]


def load(root):
    """-> [(cow, label, features)], one per 5 s window. File names: <n>_<Behaviour>_<cow>_<date>_<time>.csv"""
    rows = []
    for f in sorted(Path(root).glob("*/*.csv")):
        parts = f.stem.split("_")
        label = LABELS.get(parts[1])
        if not label:
            continue
        with open(f, newline="") as fh:
            acc = [(float(r["MPU9250_AX"]), float(r["MPU9250_AY"]), float(r["MPU9250_AZ"])) for r in csv.DictReader(fh)]
        for i in range(0, len(acc) - WINDOW + 1, WINDOW):
            rows.append((parts[2], label, features(acc[i:i + WINDOW])))
    return rows


def fit(rows):
    n = len(rows[0][2])
    mean = [sum(r[2][j] for r in rows) / len(rows) for j in range(n)]
    scale = [math.sqrt(sum((r[2][j] - mean[j]) ** 2 for r in rows) / len(rows)) or 1.0 for j in range(n)]
    cent = {}
    for lab in sorted({r[1] for r in rows}):
        xs = [r[2] for r in rows if r[1] == lab]
        cent[lab] = [round(sum(x[j] for x in xs) / len(xs), 4) for j in range(n)]
    return {"scale": [round(s, 4) for s in scale], "centroids": cent}


def predict(model, x):
    sc, cen = model["scale"], model["centroids"]
    return min(cen, key=lambda lab: sum(((x[j] - c) / sc[j]) ** 2 for j, c in enumerate(cen[lab])))


def leave_one_cow_out(rows):
    """Train on 9 cows, test on the 10th, for each cow: how it does on a cow it has never seen."""
    labs = sorted({r[1] for r in rows})
    conf = {(a, b): 0 for a in labs for b in labs}
    for cow in sorted({r[0] for r in rows}):
        model = fit([r for r in rows if r[0] != cow])
        for r in rows:
            if r[0] == cow:
                conf[r[1], predict(model, r[2])] += 1
    return labs, conf


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    rows = load(sys.argv[1])
    if not rows:
        sys.exit(f"no labelled CSVs under {sys.argv[1]}")
    labs, conf = leave_one_cow_out(rows)
    print(f"{len(rows)} windows of {WINDOW / RATE_HZ:g} s from {len({r[0] for r in rows})} cows")
    print("leave-one-cow-out confusion (rows = truth):")
    print(" " * 9 + "".join(f"{b:>9}" for b in labs))
    f1 = {}
    for a in labs:
        tp = conf[a, a]
        p = tp / max(sum(conf[b, a] for b in labs), 1)
        r = tp / max(sum(conf[a, b] for b in labs), 1)
        f1[a] = round(2 * p * r / max(p + r, 1e-9), 3)
        print(f"{a:9}" + "".join(f"{conf[a, b]:9}" for b in labs) + f"   F1 {f1[a]:.2f}")
    acc = sum(conf[a, a] for a in labs) / sum(conf.values())
    print(f"accuracy {acc:.3f}, macro F1 {sum(f1.values()) / len(f1):.3f}")
    model = fit(rows)
    model.update(rate_hz=RATE_HZ, window=WINDOW,
                 features=["abs_gx", "abs_gy", "abs_gz", "log_spread", "log_activity"],
                 loco={"accuracy": round(acc, 3), "f1": f1,
                       "confusion": {a: {b: conf[a, b] for b in labs} for a in labs}})
    OUT.write_text(json.dumps(model, indent=1) + "\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()

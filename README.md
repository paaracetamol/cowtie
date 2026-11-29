# CowTie

See `IDEA.md`, `ARCHITECTURE.md`, `RESEARCH.md`, and `COMPONENTS.txt` for hardware.

## Run (Python 3.9+, no dependencies)

```sh
python3 server/fetch_tiles.py                 # once: downloads satellite tiles for the farm in server/farm.json
python3 server/server.py                      # dashboard + API on http://<this-pc-ip>:8000
python3 sim/sim.py --cows 10 --interval 10 --backfill 24
# from another PC on the LAN:
python3 sim/sim.py --server http://<server-ip>:8000
```
If another PC can't connect, open port 8000 in the server's firewall.
The collar payload format is in `server/PAYLOAD.md`. Run the tests with `python3 server/test_server.py && python3 sim/test_sim.py`.

## Farm map
- `server/farm.json` sets the farm: its centre, the tile source and zoom range, and the starting boundaries (perimeter, river).
  To switch farms, edit it, delete `server/static/tiles/` and run `fetch_tiles.py` again.
  The boundaries are copied into the database on first start only. After that, edit them in the dashboard (**Edit boundaries**).
  To reset them to the file, delete `server/cowtie.db`.
- Feature kinds: `perimeter` (polygon, where the cows should be; `margin_m` = GNSS error band, default 15 m.
  A cow beyond the margin of every perimeter is flagged **outside**. The simulator spreads cows over all perimeters and
  follows your edits within about 30 s), `river` (line, `width_m` = bank band), `house` (point, `range_m` = Wi-Fi range of the router).
  `tower` (point, `range_m`; future idea): a signal relay. It is linked if it is within range of the house or of another linked tower.
  The **Signal** toggle (off by default) shows coverage rings and links.
- `sleep` (point; `radius_m`, `from`, `to`, default 40 m and 21:00–06:00): where the cows sleep. During sleep time, a cow that isn't
  within the radius of a sleeping point is flagged **out at night**. The simulator walks cows there at night, but about 8% of
  nights a cow stays out (`STAY_OUT_CHANCE` in sim/sim.py).
- A cow is **missing** when her last position is outside every linked signal area, or her collar has been silent for more than
  3× its usual interval. Her last position stays on the map in red with a MISSING label.
  Kinds and props are free text; click a shape in edit mode to change them.
  `python3 server/server.py --reset-features` reloads them from farm.json.
- Boundaries never restrict the cows. The perimeters only decide what counts as **outside**.
  The **heatmap** shows where the cows actually spend their time: each position counts for the seconds until the next
  one (capped at 15 min). With a cow selected and "Selected cow only" on, her heatmap uses the same window as her path.
- Map imagery © Esri, Maxar, Earthstar Geographics. The tiles are downloaded for local use and not committed to git.

## "Cow down" detection (GNSS only, a guess)
The server marks a bout as **cow down** when the collar stays still and its altitude drops about 0.8 m.
Short bouts lean towards eating/ruminating and long bouts towards rest (`REST_MIDPOINT_MIN` in `server/server.py`).
`python3 sim/eval_down.py` scores the detector against the simulator's ground truth. It is about 94% precise with
optimistic altitude noise, but only about 60% with the 1–2 m noise typical of real modules. Use an accelerometer for real lying detection.
Simulator options for this: `--alt-noise 1.5` (realistic altitude noise) and `--wifi` (collars only upload within the house's range).

## Health tracking (per cow)
Every cow gets a daily health profile, and her last 24 h is compared with her own usual days (median of up to 3 weeks):

| Metric | From | Raises the **unusual** flag |
|---|---|---|
| Resting / grazing / walking (h) | collar accelerometer (`rest_s`, `graze_s`, `walk_s`) | yes |
| Distance (km) | GPS, one fix per 5 min, only within continuous stretches of data | yes |
| Temp. vs herd (°C) | collar NTC minus the herd's, hour by hour (weather and time of day cancel out) | yes |
| Milk (kg) | health log, typed in by the farmer (today's total, or yesterday's until today is logged) | yes |
| At sleeping area (h) | GPS time within a `sleep` point's radius | no: shown only (a night out has its own alert) |

- The check is a robust z-score on the median and MAD, past 3.5 (`Z_ALERT`, floors in `METRICS`, `server/server.py`).
  For example: "Resting higher than usual: 18.4 h vs 12.6 h; Milk lower than usual: 21.0 kg vs 29.5 kg".
- A cow with under 7 days of a metric is compared with the herd (marked `*`). A metric that she has no value for (milk for a beef cow) isn't judged.
- A day needs data for at least half of it, so a quiet collar doesn't look like a lazy cow.
- **Map, bottom right:** the health card. With no cow selected it shows the herd (unusual cows, herd medians).
  With a cow selected it shows each metric for the last 24 h against her usual, with a 14-day trend line. Red means unusual, amber means drifting.
- **Health log** (cow panel): milk, vet visits, treatments, heat, calving, lameness, notes.
  The API is `GET/POST /api/cows/<id>/health` (`{"kind": "milk", "value": 24.5, "ts": ..., "notes": ...}`) and `DELETE /api/health/<id>`.
- `python3 sim/eval_unusual.py` scores it on the simulator: 0.2% false alarms per cow-day, and 20 of 20 one-day sicknesses caught
  (`sick N` in the simulator). The thresholds are tuned on the simulator only, so retune them on a real herd.
- `python3 sim/prefill.py --days 7` generates past days for every simulated cow, ending where her data starts. It includes milk
  for dairy breeds and a few stories (`STORIES`: two sick episodes and one heat) to look at.

**The classifier** (`model/`): a Gaussian naive Bayes model with a hidden Markov filter, trained on real neck-collar
data. Tested on cows it never saw, it is 94% accurate. See [Models](#models-behaviour-prediction-and-anomaly-detection).

## Cow path
The dashboard doesn't draw raw GPS points. `GET /api/cows/<id>/timeline?hours=6` returns:
- `path`: one continuous line `[lat, lon, ts, gap]`. Positions are smoothed over time (`SMOOTH_S`), so GPS jitter goes away but real
  turns stay. Stops collapse to their centre, so the line always passes through them. `gap=1` means no data before this point,
  drawn as a dashed line.
- `segments`: **stops** (within `STAY_RADIUS_M` for at least `STAY_MIN_S`, or detected down) and **moves**, indexed into the path.
  Each segment starts where the previous one ended.

In the cow panel you get a curved path shaded by time (pale is older, red is now) with arrows, hour labels and a start flag;
numbered stops; a **time scrubber**; hover the line to see the time and click to jump there; hover an itinerary
row to highlight its leg on the map.

## Alerts and animal status

Every cow gets a status: **act** (go and see her now), **watch** (keep an eye on her today) or **ok**. The cow list is sorted by it. Status comes from her open alerts. Alerts you marked *false* or *known reason* don't count.

Alerts are opened by the server, which checks every minute even when no dashboard is open (`alert` table). Each alert closes 10 minutes after its condition stops. Each one carries a reason and a suggested action. In the **Alerts** tab, mark each one *Real*, *False alarm* or *Known reason*. These verdicts are the labels for retuning the thresholds (ARCHITECTURE.md §6).

| kind | severity | when |
|---|---|---|
| `missing`, `outside` | act | as before |
| `night_out` | watch | sleep time and she isn't at a sleeping point |
| `river_night` | act | sleep time and she's within a river's band + 25 m |
| `heat` | watch | walking in her busiest 6 h is well above her usual (z ≥ 2.5 and +0.2 h) |
| `lame` | act | resting up and walking or distance down on each of the last 3 days |
| `ill` | act | resting up, grazing down and temperature up together |
| `calving` | act | away from the herd for 4 h after a restless day |
| `isolated` | watch | away from the herd for 4 h (over 1.8× her usual distance and 100 m more) |
| `cast` | act | still and resting for 4 h away from a sleeping point |
| `collar_off` | watch | not moved for 2 h, with the accelerometer dead flat or the collar at air temperature |
| `battery` | watch / act | below 3.50 V / 3.35 V |
| `heat_stress` | act | herd-level: the collars are 1.5 °C+ warmer than usual for this hour, all together |
| `unusual` | watch | the per-metric check flags her and no specific pattern explains it |

API: `GET /api/alerts?days=7[&collar_id=]` lists open alerts plus the ones closed in that window. `PUT /api/alerts/{id}` with `{"verdict": "real"|"false"|"known"|null, "note": "..."}` records your verdict.

Simulator scenarios: `heat N`, `lame N`, `calving N`, `isolate N`, `cast N`, `collaroff N` / `collaron N`, `battlow N`, `heatwave on|off`, and `well N` to clear them. `python3 sim/eval_unusual.py patterns` scores each pattern for false alarms per cow-day and for detections.

## Models: behaviour prediction and anomaly detection

Three models turn collar data into "is she OK?". Every chart below is drawn by a script in this repo, so you can
re-run and check them:
```sh
python3 model/train_activity.py <github.com/WASP-lab/db-cow-walking clone> --compare   # 1, on real cow data
python3 sim/eval_models.py                                                            # 2 and 3 + all charts (~4 min)
python3 sim/eval_unusual.py                                                           # every alert pattern, hourly
```
The research behind each choice is in `RESEARCH.md` ("Behaviour and health models").

### 1. Behaviour classifier (on the collar): resting / grazing / walking every 5 s

**Data.** [WASP-lab db-cow-walking](https://github.com/WASP-lab/db-cow-walking): 10 Holstein cows on free pasture,
neck collar with an MPU9250 accelerometer at 10 Hz, labelled from video (Morales-Vargas et al. 2025). That is
5,223 labelled 5-second windows. Lying and standing still look the same at the neck, so both count as **resting**.
Back-to-back clips (≤10 s apart) are chained into 221 continuous recordings, so the model can learn how behaviour
follows behaviour.

**Evaluation.** Leave-one-cow-out: train on 9 cows and test on the 10th, for each cow in turn. This is the honest
test for a collar that will meet new cows. Random splits leak a cow's own style into the test set and overstate
accuracy, which is a known pitfall in this literature.

| Model | Accuracy | F1 resting | F1 grazing | F1 walking | Macro F1 |
|---|---|---|---|---|---|
| Nearest centroid, 5 features (**old**) | 0.896 | 0.94 | 0.94 | 0.62 | 0.834 |
| Naive Bayes, 5 features | 0.933 | 0.97 | 0.94 | 0.72 | 0.878 |
| Nearest centroid, 10 features | 0.910 | 0.95 | 0.94 | 0.66 | 0.849 |
| Naive Bayes, 10 features | 0.928 | 0.96 | 0.95 | 0.70 | 0.871 |
| **Naive Bayes, 10 features + HMM filter (new)** | **0.940** | **0.97** | **0.96** | **0.74** | **0.887** |

(LDA and full-covariance QDA were also tried: 0.91 and 0.91–0.92 accuracy, so not better and more costly on the
collar.)

![Classifier F1, old vs new](docs/img/classifier_f1.svg)
![Confusion matrices, old vs new](docs/img/classifier_confusion.svg)

What changed and why:
- **Gait features.** Walking is rhythmic: steps come at about 1–2 Hz. Two new features measure this: the share of
  the movement's power in the 0.6–2.5 Hz band (a 50-point DFT), and the autocorrelation at 0.5–1.5 s lags.
  Head-tossing while grazing is just as intense but not periodic. Per-axis spread and VeDBA (vector dynamic body
  acceleration, the standard activity measure in animal-tag studies) complete the 10 features.
- **Naive Bayes instead of nearest centroid.** Each class has its own spread per feature. Walking varies far more
  than resting, so one shared scale (the old model) misjudged it.
- **HMM forward filter.** A cow that is resting is very likely to still be resting 5 s later. The filter combines
  the classifier's evidence with a 3×3 transition matrix learned from the chained recordings. It is causal (it only
  looks back), so the collar runs it online with 3 floats of state. Williams et al. (2017) report 0.85 → 0.94 with
  HMM smoothing for grazing cattle.
- **Biggest effect for the farm:** resting misread as walking fell from **9.0% to 2.9%**. Resting is ~60% of a
  cow's day, so that noise used to swamp the walking signal that the heat and lameness alerts rely on.

On the collar each window costs the 10 features (≈3k multiply-adds), 30 Gaussian terms and a 3×3 update, which is
trivial for an ESP32. `features()` in `model/train_activity.py` is the reference the firmware must match. The
simulator reproduces the new model's mistakes (`CLASSIFIER` in `sim/sim.py`).

### 2. Behaviour prediction: her circadian profile

Healthy cattle keep a steady 24-hour rhythm: graze at dawn and dusk, rest at night. For every cow the server learns
her **expected activity at each clock hour**: the median active share (grazing + walking) of her last 21 days at
that hour, with the quartiles as her normal range (`rhythm_profile()`). It is returned with each cow's health as
`health.rhythm.expected` vs `health.rhythm.actual`. "Rhythm" (`rhythm_score()`) is the correlation of the last 24 h
with that profile.

![Circadian profile, expected vs a normal day and a sick day](docs/img/circadian_profile.svg)

**Why rhythm is shown but doesn't raise alerts yet.** Research on housed dairy cows (Veissier et al. 1989;
Wagner et al. 2020, 2021) finds the rhythm flattens 1–2 days before disease is visible. On the simulator it did
not separate sick from healthy days. A sick cow mostly does *less* at every hour, so the shape of her day survives,
and the level change is already caught by model 3. A healthy day's rhythm score also varies a lot (a night spent
out, a long walk to water). It is kept as a displayed prediction until real herd data shows whether it adds
warning time.

### 3. Anomaly detection: daily check + sickness index CUSUM

**The daily check (unchanged).** Each metric of the last 24 h (resting, grazing, walking, distance, collar
temperature vs the herd, milk) is compared with her own previous 21 days by a robust z-score. That means median
and MAD instead of mean and standard deviation, so one odd past day doesn't move her "usual". It flags past
|z| > 3.5. This catches a *sudden* change well: one-day sickness is caught 20/20 with 0 false alarms in 460
cow-days.

**The gap.** Most illness, such as ketosis, mastitis, pneumonia or lameness, builds up over days. Each day she rests a
little more, walks a little less and runs a little warmer. No single metric crosses 3.5 until the cow is already
clearly ill.

**The new model (`sickness_index()`, `sick_cusum()` in `server/server.py`).**
1. *Sickness index.* Sick animals change several behaviours together and in a known direction, called "sickness
   behaviour" (Hart 1988). The index adds her daily z-scores signed that way: resting ↑, walking ↓, distance ↓,
   temperature ↑, milk ↓. It divides by √n, so it is about N(0, 1) on a normal day. Commercial health-index scores
   work the same way, for example rumination plus activity (Stangaferro et al. 2016). Grazing is deliberately left
   out: resting + grazing + walking = 24 h, so "grazing down" repeats "resting up". Including it double-counted the
   same evidence and raised false alarms from 0% to 1.5%.
2. *CUSUM.* A one-sided tabular CUSUM (Page 1954) accumulates the index over the last 7 days:
   `S = max(0, S + min(index, 3) − 0.5)`, alarm at `S ≥ SICK_H = 3.5`. This is the standard statistical
   process control tool for small persistent shifts. It is used for dairy lameness and mastitis (de Vries & Reneau
   2010; Miekley et al. 2012). The cap means one wild day can't trigger it alone.
3. The alert is `ill` at **watch** severity: "Early signs, building for N days: resting up, distance down". The
   existing all-three-metrics `ill` rule stays at **act** severity.

**Evaluation (simulator).** 30 cows each fall ill gradually: illness severity rises by 0.12 a day (`sick_level` in
`sim/sim.py`), so by day 5 she is about half as ill as the simulator's full `sick`. Following the literature, a
sick cow in the simulator also loses part of her day/night rhythm. Every day is checked as the server would at
the end of it. The comparison uses 660 healthy cow-days for false alarms.

| Detector | False alarms per healthy cow-day | Days from onset to first flag | Caught within 3 days |
|---|---|---|---|
| Old: any metric's daily z > 3.5 | 0.15% | 5.6 | 0% |
| **New: sickness-index CUSUM ≥ 3.5** | **0%** | **3.2** | **77%** |

![Days to first flag vs false alarms, both detectors over their thresholds](docs/img/detector_tradeoff.svg)

The new curve sits under the old one at every false-alarm rate: earlier at the same alarm cost. Lowering the old
threshold to match the new detector's speed (z > 2.5) costs 2.6% false alarms, roughly one false alert per cow
every 5 weeks. On the hourly herd check (`sim/eval_unusual.py`), the abrupt `sick` scenario is now caught after 10.2 h
instead of 12.0 h, and the early `ill` alert raised no false alarms in 168 healthy cow-days.

![One cow falling ill: the single-day check vs the CUSUM](docs/img/cusum_trace.svg)

In the trace above, the CUSUM crosses its threshold on day 4. The old check's largest z reaches 3.5 only on day 5.

**Other alerts and their scores** (hourly herd check, `python3 sim/eval_unusual.py patterns`, 4 runs each):

| Scenario | Caught | Mean time to alert |
|---|---|---|
| heat (oestrus) | 4/4 | 2.0 h |
| sick (abrupt) | 4/4 | 10.2 h |
| lame | 3/4 | 58 h |
| calving | 2/4 | 10.5 h |
| isolated | 3/4 | 6.0 h |
| cast | 3/4 | 4.0 h |
| collar off | 4/4 | 2.0 h |
| heat stress (herd) | 4/4 | 2.2 h |

### Limits: read before trusting the numbers
- **The classifier numbers are real** (real cows, unseen-cow test), but come from 10 cows on one farm in Chile with
  one collar design. A different collar or fit changes them: retrain with the same script.
- **The anomaly numbers come from the simulator**, and the simulator's sick cows follow the same literature the
  detector is built on (rest more, move less, run warmer). They show the *method* works and how the thresholds
  trade off, not real-world sensitivity. On a real herd, retune `SICK_H`, `Z_ALERT` and the floors from the
  farmer's *Real / False alarm* verdicts on alerts (`alert.verdict`). That is exactly what those labels are for.
- The collar has no rumination sensor (that needs a microphone or a jaw sensor). Rumination time is the
  best-documented early disease signal in the literature, so it is the most valuable sensor to add.

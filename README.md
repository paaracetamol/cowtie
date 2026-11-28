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

**The classifier** (`model/`): `python3 model/train_activity.py <path to github.com/WASP-lab/db-cow-walking>` trains a
nearest-centroid model on 10 pasture cows with neck collars (MPU9250, 10 Hz), and writes `model/activity_model.json`.
Tested on cows it never saw (leave-one-cow-out): resting F1 0.94, grazing 0.94, walking 0.62, about 90% overall.
It needs the accelerometer axes mapped like the MPU9250 in that collar. The simulator reproduces its mistakes (`CLASSIFIER` in `sim/sim.py`).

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

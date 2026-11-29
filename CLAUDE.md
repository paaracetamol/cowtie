# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

CowTie is a proof of concept for a smart cattle collar (ESP32 + GNSS + NTC). The hardware doesn't exist yet, so `sim/` stands in for the collars. Product and research context lives in `IDEA.md`, `ARCHITECTURE.md` (power budget, production design) and `RESEARCH.md`. `COMPONENTS.txt` is filled in by the hardware person. `README.md` is the user-facing reference for every map feature kind and its props.

## Commands

Python 3.9+, standard library only (no pip, no build step). The frontend is plain JS with vendored Leaflet in `server/static/vendor/`, so it needs neither Node nor a bundler.

```sh
python3 server/fetch_tiles.py            # once per farm: satellite tiles -> server/static/tiles/ (gitignored)
python3 server/server.py [--db PATH] [--port 8000] [--reset-features]
python3 sim/sim.py --cows 12 --interval 10 [--backfill 24] [--wifi] [--alt-noise 1.5] [--server http://host:8000]
python3 server/test_server.py            # assert-based script, prints "ok ..." per section
python3 sim/test_sim.py                  # imports server.py too (validates sim output against the server)
python3 sim/eval_down.py                 # precision/recall of the "cow down" detector vs simulator ground truth
python3 sim/eval_unusual.py              # false alarms / sick days caught by the per-cow health check (~3 min)
python3 sim/eval_models.py               # classifier + early-illness detector scores, redraws docs/img/*.svg (~4 min)
python3 sim/prefill.py --days 7          # generate past days for every SIM- cow, ending where her data starts
python3 model/train_activity.py <WASP-lab repo> [--compare]  # retrain the collar's classifier (naive Bayes + HMM filter) -> model/activity_model.json
```
There is no test runner. Each test file is a top-to-bottom script, so you can't run a single test on its own; just run the file, which takes a few seconds. Keep Python 3.9 compatible: no `match`, and no `X | None` hints.

The simulator reads commands from stdin (`list`, `escape 3`, `sick 3`, `off 3`, `move 3 <perimeter id>`, `perimeters`, `add N`, plus the health scenarios `heat`/`lame`/`calving`/`isolate`/`cast`/`collaroff`/`battlow`/`well N` and `heatwave on|off`). With stdin at `/dev/null` it keeps simulating with no prompt.

## Working with the user's live map (important)

The user edits perimeters, rivers, house and sleeping points in the running dashboard. Those edits live **only in the server's SQLite DB** (`feature` table). Often that DB is a scratch file passed via `--db`.
- Before starting work, find the running server (`pgrep -af server/server.py`) and inspect `curl localhost:8000/api/features`.
- Never run `--reset-features`, delete or replace the DB, or PUT over features unless asked. Add new features with POST.
- After restarting the server, confirm `/api/features` is byte-identical to before.
- `server/farm.json` only seeds an empty `feature` table. Changing it doesn't affect an existing DB.
- When stopping processes, use `pkill -f "^python3 server/server.py"`. A pattern that also matches your own shell command will kill the shell.

## Architecture

**Data flow:** collar or sim → `POST /api/telemetry` (JSON spec in `server/PAYLOAD.md`, deduplicated on `(collar_id, seq)`) → SQLite `reading`. The dashboard (`server/static/app.js`) polls `/api/cows` every 10 s and asks for per-cow detail on demand. All analytics are computed on request from raw readings; nothing is precomputed or stored.

**`server/server.py`** is one file containing pure functions and the HTTP layer.
- **Pure functions:** `parse_reading`, `parse_feature`, `down_episodes`, `timeline`, `linked_radios`, `inside_perimeters`, `sleep_status`, `day_metrics`, `relative_temp` and `unusual` are plain functions over dicts or lists, and the tests call them directly. Add new analytics the same way, then wire them into `Store` and `Handler.route`.
- **`Store`:** wraps SQLite behind one global lock. It also migrates old `feature` schemas and adds missing `reading` columns in `__init__`.
- **`Store.cows()`:** the hub of the status logic. It derives `dist_24h_m`, `outside` (perimeters plus `margin_m`), `missing` (last position outside the house LoRa gateway's `range_m` (default 5 km), or silent for more than 3× the cow's median report interval) and `out_at_night` (sleep window active and the cow is not within any `sleep` point radius). It also adds `health` and `unusual` via `Store.health`: a `day_metrics` profile (accelerometer hours, sleeping-area hours, distance, temperature relative to the herd, logged milk) for the last 24 h, compared by `unusual` with her previous calendar days. Past days are cached; yesterday is recomputed every 5 min, and a late reading drops its day from the cache. `health_alerts` (patterns), `collar_alerts` (cast, collar off, battery), `heat_stress` and `near_river` turn all of this into alerts, which `Store.sync_alerts` opens and closes in the `alert` table. Each cow gets a `status` (act / watch / ok), and a background thread runs `cows()` every 60 s so alerts open without a dashboard. `health_alerts` also runs `with_rhythm` (circadian profile, shown not judged) and `sick_cusum` (a CUSUM of the signed `sickness_index`, the early `ill` watch alert). Thresholds are tuned with `sim/eval_unusual.py patterns` and `sim/eval_models.py`; README "Models" holds the results and charts. The `health_event` table is the hand-entered health log (milk feeds the check).
- **`down_episodes`:** guesses lying from GNSS stillness plus a ~0.8 m altitude drop. It's a known-weak heuristic (see README); its tuning constants sit next to it.
- **`timeline`:** turns raw fixes into one continuous `path` of `[lat, lon, ts, gap]`, built by time-weighted smoothing → stay clustering and merging → stays collapsed to their centre → Douglas-Peucker per run. Its `segments` (stays and moves) index into the path with `i0`/`i1`, and the invariant `segs[k].i1 == segs[k+1].i0` is tested. Data gaps are flagged on the original timestamps *before* simplification.
- **Units:** distances use `haversine_m`; polygon maths uses local metres via `to_xy`.
- **`Store.heatmap`:** weights each fix by the seconds until that cow's next fix (capped at `GAP_S`), not by fix count, because report intervals vary (10 s live vs 5 min). The per-cow heatmap in the UI deliberately uses the path window (`#path-hours`), not the toolbar period.

**Features (map objects)** are rows with a free-text `kind`, a `geom` (`polygon` | `line` | `point`) and a free-form JSON `props`. Kinds with behaviour:
- `perimeter`: `margin_m`
- `river`: `width_m`
- `house`: the LoRa gateway, `range_m` (default 5000). Relay towers were removed.
- `sleep`: `radius_m`, `from`, `to`

Unknown kinds still render with default styling. The server, `app.js` (`KIND_STYLE`, `DEFAULT_PROPS`) and `sim.py` (`sync_features`, `linked_radios`) each interpret kinds independently. **When adding or changing a kind, update all three.**

**`sim/sim.py`:** each `Cow` is an independent virtual collar: a behaviour state machine (lying, ruminating, grazing, walking) with rate-limited steering, correlated GNSS noise, altitude that drops when lying, a buffer of unsent readings, and a `seq` that is unique across restarts. `Herd` re-pulls `/api/features` every 30 s. Cows live in `perimeter` polygons, walk to `sleep` points during the sleep window, and with `--lora` (alias `--wifi`) only upload inside the house gateway's range. Each cow reports a debug `intent()` ("going to sleep area", "grazing"...) via `PUT /api/sim`, shown as a side label on the map. Readings carry accelerometer counters passed through the trained classifier's confusion (`CLASSIFIER`); a time-budget feedback (`BUDGET_*`) keeps healthy days steady, and `sick` makes a cow lie down where she is (`sick_level` 0–1 scales it, for gradual-onset evals). On start the sim resumes each cow from the server's last position and only fills profile fields that are empty. It can run on another machine, so it must not import server code; it reimplements what it needs.

**`server/static/app.js`:**
- **Layers:** Leaflet with custom panes (`path` < `cows` < `edit`). Boundary shapes are `interactive` only in edit mode, so they never steal clicks.
- **Cow list and markers:** updated in place (cached `_html`/`_cls`), never rebuilt. This is deliberate, to fix lost clicks and lag.
- **Bands in metres:** river, margin and sleep bands are real-metre widths converted with `metresToPx` and redrawn on `zoomend`.
- **Path view:** by default starts where she last settled at a sleeping point (30 min+, or the sim says "sleeping"; `timeline?since=sleep`, `path_start`), so it is wiped nightly. The panel draws `timeline()` output as a Catmull-Rom spline coloured by age, with a time scrubber.

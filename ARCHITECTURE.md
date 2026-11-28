# CowTie software architecture

Research notes on the software for the CowTie collar (see `IDEA.md`). The goal: run for **6 months or more** on one charge. The prototype uses 2600 mAh. A production unit would use a bigger cell, but the same firmware.

> **Scope right now: proof of concept.** The PoC only needs to run for **a few days**, so the PoC uses **plain Wi-Fi every 5 minutes**, as written in IDEA.md. That's strategy A in §1: about 47 days estimated on 2600 mAh, far more than needed. Even a dev board that draws ~10 mA asleep lasts about 8 days. **Skip LoRa, adaptive reporting, the flash log, OTA and the custom board for the PoC.** Everything below §1 is the path to the 6-month production version, kept here so the PoC doesn't paint us into a corner. The one thing worth keeping in the PoC: **send the data with a sequence number and a timestamp**, so the backend never needs to change later.

### PoC minimum
- Firmware: wake on a timer → GNSS fix (30 s timeout) → read the NTC → Wi-Fi (static IP) → HTTP POST JSON → deep sleep for 5 min.
- Server: one HTTP endpoint → Postgres (PostGIS optional) → a dashboard with a Leaflet map plus per-cow charts.
- An accelerometer is optional. Add it if lying and standing statistics are part of the demo.

---

## 1. The power budget decides everything (production target: 6 months)

| | Value |
|---|---|
| Usable capacity (2600 mAh × 80%, allowing for cold, ageing and the regulator cutoff) | ~2080 mAh |
| 6 months | 4380 h |
| **Average current allowed on 2600 mAh** | **≈ 0.47 mA** |
| Average current allowed on a 10 Ah production pack | ≈ 1.8 mA |

The collar has to average **under half a milliamp**. Each peripheral costs roughly this much:

| Part / state | Current | Notes |
|---|---|---|
| ESP32 deep sleep (timer or RTC IO wake) | ~6 µA chip only | Espressif figure. Dev boards draw 5–15 mA in sleep because of the USB-UART bridge and the LDO, so they can't be used. |
| ESP32 with ULP running | ~100–150 µA | Too much to leave on. The accelerometer does the "always-on" job instead. |
| ESP32 awake, CPU only, 80 MHz | ~20–30 mA | |
| ESP32 Wi-Fi TX/RX | 100–240 mA peaks, ~120 mA average | |
| Wi-Fi connect, best case (static IP, saved BSSID + channel) | ~0.2–0.5 s | DHCP adds 0.5–1.5 s and a scan adds 0.2–0.5 s |
| GNSS (u-blox M10 class) acquiring/tracking | ~7–12 mA | |
| GNSS hot start (time and ephemeris kept in backup) | ~1–5 s | Ephemeris goes stale after about 2–4 h, after which a fix takes about 30 s |
| GNSS backup (V_BCKP only) | tens of µA | Check the module's datasheet |
| LIS3DH, low power at 10 Hz, activity/inactivity on | ~2–6 µA | Runs all the time and wakes the ESP32 through an interrupt |
| LoRa SX1262 TX at 14 dBm | ~45 mA for ~50–400 ms | Sleep < 1 µA |
| 3.3 V LDO quiescent current | AMS1117: ~5 mA (unusable). TPS7A02 / ME6211 / HT7333: 0.03–40 µA | Choose a low-Iq part |
| NTC divider (10k + 10k across 3.3 V) | 165 µA if left powered | Power it from a GPIO only while reading |

### Three firmware strategies, modelled

(Sleep floor is about 25 µA. Boot costs about 0.3 s at 40 mA.)

| Strategy | Avg current | Life on 2600 mAh |
|---|---|---|
| **A. As written in IDEA.md:** wake every 5 min, GNSS fix, Wi-Fi connect + send | ~1.8 mA | **~47 days** |
| **B.** GNSS every 5 min (ESP in light sleep while it waits), buffer locally, LoRa uplink every 15 min | ~0.25 mA | ~11 months |
| **C.** B plus adaptive GNSS (every 30 min while the IMU says the cow is lying or still, assumed 60% of the day) | ~0.16 mA | ~18 months |

You can rerun the model with the one-liner in §9. **B and C meet the 6-month target. A misses it by about 4×,** and per-cycle Wi-Fi connects are the main reason. Real-world losses (cold-start fixes, retries, temperatures below 0 °C) can roughly double the B/C numbers, and they still pass.

**Conclusions:**
1. **Separate sensing from sending.** Sample often, transmit rarely.
2. **Don't use Wi-Fi as the regular uplink.** Its range in a pasture is a few hundred metres, and every connect costs 50–300 mAs. Use LoRa for regular reports and keep Wi-Fi for bulk sync and firmware updates at the barn.
3. **The accelerometer is what makes the power budget work.** It runs at a few µA, decides when the cow is moving, and wakes the ESP32 only when needed.

---

## 2. System overview

```
 ┌──────────── Collar ────────────┐        ┌──── Farm edge ────┐        ┌──────── Server ─────────┐
 │ LIS3DH ─INT─► ESP32 (deep sleep)│  LoRa  │ LoRaWAN gateway   │  IP    │ LoRaWAN Network Server  │
 │ GNSS (load switch + V_BCKP)     │ ─────► │ (RAK/Dragino, 1–2 │ ─────► │ (ChirpStack, self-hosted)│
 │ NTC (GPIO-powered divider)      │        │  per farm)        │        │        │ MQTT           │
 │ RTC RAM ring buffer + flash log │        └───────────────────┘        │ Ingest worker (decode)  │
 │                                 │  Wi-Fi (barn only: bulk + OTA)      │        ▼                │
 └─────────────────────────────────┘ ──────────────────────────────────► │ PostgreSQL + TimescaleDB│
                                                                         │   + PostGIS             │
                                                                         │ Analytics jobs (cron)   │
                                                                         │ Web API + dashboard     │
                                                                         │ Push alerts             │
                                                                         └─────────────────────────┘
```

---

## 3. Firmware (ESP32, ESP-IDF)

**Use ESP-IDF rather than Arduino.** ESP-IDF gives direct control of `esp_sleep_*`, RTC memory, power-domain shutdown and the ULP. Arduino-ESP32 sits on top of IDF and can be used for the prototype, but its defaults (USB CDC, Wi-Fi init) waste power. For LoRaWAN use **RadioLib** or **LMIC (MCCI)**.

### 3.1 The main loop is a wake-reason switch

Deep sleep resets the CPU. Every wake starts again at `app_main()`, and the only state that survives is in RTC memory (8 KB slow RTC RAM, `RTC_DATA_ATTR`). So the firmware isn't an event loop. It's a short program that runs from start to finish on each wake:

```
app_main():
    reason = esp_sleep_get_wakeup_cause()
    switch reason:
      TIMER       -> scheduled_tick()     # GNSS fix and/or uplink, per schedule
      EXT1 (IMU)  -> activity_event()     # cow started or stopped moving: adjust schedule
      cold boot   -> init: load config from NVS, join LoRaWAN (OTAA), first GNSS cold fix
    decide next_wake = min(next_gnss_due, next_uplink_due, next_imu_summary_due)
    configure IMU interrupt as EXT1 wake source
    power-gate: GNSS load switch off (V_BCKP stays), NTC GPIO low, radio sleep
    esp_deep_sleep(next_wake)
```

Design rules:
- **Stay awake for as little time as possible.** Run the CPU at 80 MHz and don't initialise anything the wake reason doesn't need. A timer tick that only reads the IMU FIFO should never start Wi-Fi.
- **Skip the bootloader overhead.** Set `CONFIG_BOOTLOADER_SKIP_VALIDATE_IN_DEEP_SLEEP` and lower the log level. Deep-sleep wake stubs can run tiny jobs (such as draining the IMU FIFO into RTC RAM) without a full boot.
- **Wait for GNSS in light sleep.** A fix takes seconds. Put the ESP32 in light sleep (~0.8 mA) with UART wake, or simply poll every 500 ms in light sleep, instead of busy-waiting at 20–30 mA.
- **Stop GNSS on a time budget.** If no fix arrives within N s (for example 30 s), give up and record "no fix" so a cow under a roof can't drain the battery. Use exponential backoff for repeated failures.
- **Keep the GNSS warm.** Keep V_BCKP powered so the module retains time, almanac and ephemeris, and hot starts in about 1–5 s. Once a few hours have passed since the last fix, allow one longer (~30 s) fix to refresh ephemeris. Better still, use u-blox **AssistNow Offline/Autonomous**: the server sends predicted orbit data down over Wi-Fi at the barn. That makes most fixes hot.
- **Use the watchdog and a brown-out policy.** Enable the RTC watchdog during awake periods. Below about 3.4 V, increase the interval. Below about 3.3 V, send a "low battery" frame and switch to an emergency schedule of one position every 2 h.

### 3.2 Adaptive (smart) reporting

A small state machine kept in RTC RAM, driven by the IMU:

| State | Detected by | GNSS interval | Uplink interval |
|---|---|---|---|
| **Lying / resting** | IMU inactivity interrupt + orientation (neck angle) | 30 min | 30 min |
| **Standing / grazing** | low-level activity | 5–10 min | 15 min |
| **Walking / travelling** | sustained activity | 2–5 min | 15 min |
| **Alarm** (outside geofence or abnormal activity, decided on the device) | rule check after each fix | 1 min for 10 min | Immediate, confirmed uplink |
| **Low battery** | ADC on a divider (switched by a GPIO or MOSFET) | 2 h | 2 h |

Running the geofence check on the collar is cheap (point-in-polygon over a few polygons stored in NVS and updated by downlink). It means an escaped cow is reported at once instead of at the next batch.

### 3.3 Activity sensing without staying awake

- Run the LIS3DH at 10 Hz in low-power mode, with the **32-sample FIFO** plus a watermark interrupt, and the activity/inactivity function on a second interrupt line.
- On a FIFO watermark (about 3 s of data at 10 Hz), the ESP32 wakes for about 5 ms, reads 32 samples and updates **running counters in RTC RAM**: seconds in each posture, step-like peaks, an activity index (sum of |Δa|), and mean pitch and roll. Raw data is never stored or sent.
- That's about 20 wakes a minute at ~5 ms × 20 mA each, roughly 30 µA on average. That's acceptable, but it's the single biggest "always on" cost. To reduce it:
  1. Drop to 1–5 Hz while inactive.
  2. Use a part with a deeper FIFO or built-in classification (for example **LIS2DW12**, or the **LSM6DSOX** with its machine-learning core). The IMU then classifies lying, standing and walking itself and wakes the ESP32 only when the state changes, so the cost falls to about 10 µA.
- **Rumination** needs about 10–25 Hz and frequency analysis of jaw movement. Do it in short windows (for example 1 min every 10 min) rather than continuously.

### 3.4 Local storage and delivery guarantees

- **RTC RAM ring buffer** (about 4–6 KB) for records awaiting uplink. It survives deep sleep but not power loss.
- **Flash log** (an LittleFS or raw-partition append log, with records written in 4 KB pages to limit wear) when RTC RAM fills or the cow is out of coverage for a long time. A 1 MB partition holds about 70k 14-byte records, which is weeks of data.
- **Each record carries a sequence number.** Uplinks are unconfirmed by default to save airtime. The server tracks sequence-number gaps and, in a periodic downlink, asks for "resend from N". Alternatively, the gaps are filled by Wi-Fi bulk sync at the barn. The result is delivery that is eventually complete without paying for an ACK on every packet.

### 3.5 Time

- Take UTC from GNSS on every fix and store it in RTC RAM. Between fixes, the ESP32's RTC (internal 150 kHz RC) drifts about 5%. **Fit a 32.768 kHz crystal** (much more accurate, < ~20 ppm) or correct the drift against each GNSS fix. Records use a 32-bit epoch (or minutes since a base time) taken from the corrected clock.

### 3.6 Firmware updates (OTA)

- Wi-Fi only, and only when all of these hold: the collar is near the barn (inside a geofence, or the barn's SSID is seen in a cheap passive scan once a day), the battery is above 50%, and the server has set an "update pending" flag by downlink.
- Use ESP-IDF's dual OTA partitions with **rollback** (`esp_ota_mark_app_valid_cancel_rollback` after the first successful uplink). A collar that can't be retrieved from a field must never be bricked. Sign images (Secure Boot v2) and encrypt flash for a production build.

---

## 4. Radio and transport

### 4.1 LoRaWAN for the regular uplink (recommended)

- **Hardware:** an SX1262 module (such as an E22, RA-01SH or RFM95-class part) on SPI. Alternatively, change the MCU to an ESP32-S3 + SX1262 combo board, or to an **nRF52/STM32WL**. The STM32WL has LoRa on-chip, sleeps at about 1 µA and is the "production" answer. Keeping the ESP32 is fine for the prototype.
- **Network:** a farm-owned gateway (about €100–200) + **ChirpStack** (open source, self-hosted), or The Things Network for testing. TTN's fair-use limits are **30 s of airtime per device per day and 10 downlinks per day**, and the design has to fit them.
- **Region rules:** EU868 has a 1% duty cycle per sub-band. Use ADR. Most cows near the gateway will run at SF7–SF9.

### 4.2 Payload: binary, delta-encoded, no JSON

Use a 15-minute batch. At most about 51 bytes fit at SF10 and 222 at SF7, so the format must be compact:

```
Header (6 B):  ver:4b | flags:4b | seq:16 | batt_mV/20:8 | base_time(min, 24b)
Per fix (7 B): dt_min:6b | dlat:16 | dlon:16 | hdop/fix:6b | temp(0.5°C):8
Activity (4 B): lying_min:6 | stand_min:6 | walk_min:6 | act_index:14
```
Positions are deltas from the last full fix, in units of about 1 m (16-bit gives ±32 km). A full fix is sent every Nth frame and after a gap. Three fixes plus activity fit in about 31 B, which takes about 60 ms of airtime at SF7. That's about 6 s per day at 96 frames a day, well under TTN's 30 s.

Keep the decoder **in the ingest service, versioned** by the `ver` field rather than in a TTN JS codec, so old and new firmware can run together.

### 4.3 Wi-Fi at the barn: a secondary path

- Use it for flash-log bulk upload, AssistNow downloads, config and OTA. Connect only when you have a reason to.
- **Speed up the connect:** use a static IP or a cached DHCP lease, save the BSSID and channel in RTC RAM, use WPA2-PSK rather than WPA3 (SAE is slow on the ESP32), and keep one TCP or HTTPS connection for the whole sync. Choose HTTPS POST of one binary blob, or MQTT over TLS with session reuse.
- Alternatively, skip the farm AP for bulk transfers and use **ESP-NOW** to a mains-powered ESP32 "barn hub". There's no association or DHCP, so it costs milliseconds instead of seconds. That's a good fit if the farm has no LoRa gateway yet.

### 4.4 If LoRa isn't available at all: a Wi-Fi-only fallback design

Cache readings and connect at most every 1–2 h (or only when inside the barn geofence). That gives about 0.3–0.4 mA, which just meets 6 months on 2600 mAh. Data on the dashboard is then up to an hour old, and geofence alerts are delayed. Document this trade-off rather than hiding it.

---

## 5. Backend

The data volume is small (100 cows × 96 frames a day ≈ 10k rows a day), so use simple, proven tools:

| Concern | Choice | Why |
|---|---|---|
| LoRaWAN network server | **ChirpStack** (Docker) | Open source. Has a built-in MQTT integration. Farms keep their own data. |
| Ingest | One small service (Python or Go) that subscribes to MQTT, decodes the binary by version, checks sequence numbers and writes to the DB. It must be **idempotent on (collar_id, seq)**. | Duplicate uplinks (several gateways, resends) can't create double rows |
| Database | **PostgreSQL + TimescaleDB + PostGIS** | One database handles time-series (hypertables, continuous aggregates for daily stats), geometry (geofences, heatmaps, distances) and relational data (cows, health log) |
| Analytics | Scheduled jobs (cron / APScheduler) hourly and daily, plus a fast rule check per message | No streaming stack is needed at this scale |
| API | REST (FastAPI or Django) | Dashboard + CSV/PDF export |
| Dashboard | Web SPA + **Leaflet/MapLibre** (map, heatmap layer) + charts | Works on a phone in the field |
| Alerts | Web Push / FCM, plus SMS for critical alerts (cow outside fence, collar silent) | |
| Hosting | One small VM or a mini-PC on the farm | Works on a poor farm internet link. Sync to the cloud later if needed. |

### 5.1 Core schema (outline)

```
farm(id, name, boundary geometry)
cow(id, farm_id, name, tag, breed, birth_date, ...)
collar(id, dev_eui, fw_version, battery_mv, last_seen)
collar_assignment(collar_id, cow_id, from_ts, to_ts)        -- collars move between cows
position(cow_id, ts, geom point, hdop, source)              -- hypertable
activity(cow_id, ts_bucket, lying_s, stand_s, walk_s, act_idx, temp_c)  -- hypertable
geofence(id, farm_id, geom polygon, kind)
alert(id, cow_id, ts, kind, severity, details, ack_by, ack_ts)
health_event(id, cow_id, ts, kind, notes, vet)
```
Attach data to the **cow** through `collar_assignment`, not to the collar. Collars get swapped and repaired.

### 5.2 Derived statistics

- **Distance per day:** sum of great-circle distances between consecutive fixes, after dropping jumps above a plausible speed (for example > 2 m/s for 1 fix) and points with HDOP > 5. Distance measured this way **depends on the sampling interval** (IDEA.md: −4 km/day going from 10 s to 15 min), so always store and display the interval. Compare a cow only with herself at the same interval.
- **Lying and resting time:** from the IMU counters, not from GPS.
- **Heatmap and favourite spots:** a PostGIS hex-grid (`ST_HexagonGrid`) or simple 10 m binning, weighted by time spent, split by behaviour (lying versus grazing).
- **Social and isolation:** pairwise distance between cows at aligned timestamps, then "distance to herd centroid" per cow. Isolation means that value moving away from her own baseline.

---

## 6. Per-cow anomaly detection

Start simple. The data is sparse and labelled anomalies are rare.

1. **Features per cow per hour and per day:** lying min, standing min, walking min, activity index, distance, number of lying bouts, mean bout length, temperature minus air temperature (from weather data), distance to herd, % time in favourite zones.
2. **Baseline per cow:** a rolling 14–21-day **median and MAD** per hour of day, because cows follow strong daily cycles (milking, feeding). Robust z-score = (x − median) / (1.4826·MAD).
3. **Alert rules on top:**
   - |z| > 3 sustained for 2+ hours, or a daily total with |z| > 3
   - Specific patterns: activity ↑ about 2× for 6–12 h → **possible heat (oestrus)**; lying ↑ and walking ↓ over 2–3 days → **possible lameness**; restlessness, isolation and more lying bouts → **possible calving**
   - Hard rules that need no model: outside the geofence, no uplink for more than 2 expected intervals, battery low
4. **Later:** once there are a few months of data plus vet labels, add a per-cow **Isolation Forest** or a small autoencoder on the hourly feature vector, or a herd model with a per-cow offset (a mixed model). That way new cows aren't "blind" for their first 3 weeks. Until her own baseline exists, compare a new cow with the herd baseline.
5. **Feedback loop:** the farmer or vet marks each alert "real / false / known reason". Store this. It becomes the labelled dataset and is used to tune thresholds per farm.

The model runs **on the server**, not on the collar. The only "intelligence" on the collar is the posture state machine and the geofence check, because those save power or latency.

---

## 7. Hardware changes the software depends on

These cost very little and have the biggest effect on battery life:

1. **A bare ESP32 module** (for example WROOM-32E, or better an ESP32-C3/C6) **on a custom board, not a dev board.** USB-UART chips and power LEDs add milliamps in sleep.
2. **A low-Iq LDO** (TPS7A02, ME6211, HT7333) or a buck-boost (TPS63802) to use the full Li-ion range.
3. **A load switch (or MOSFET) on the GNSS main supply**, with V_BCKP fed directly from the battery through a diode.
4. **An accelerometer** whose INT pins go to RTC-capable GPIOs (EXT1 wake).
5. **The NTC and battery divider powered from a GPIO**, or a battery divider using 1 MΩ resistors.
6. **A 32.768 kHz crystal** on the RTC.
7. **A LoRa radio** (SX1262).
8. **Optional:** a solar cell (about 0.5–1 W) plus a charger (BQ25570 / CN3065). Even a dim panel covers about 0.2 mA on average, which makes the collar effectively self-sustaining, as in Schulthess et al. 2024.

**About the NTC:** it measures skin and air temperature. Send it as a trend and as a heat-stress index together with weather API data, never as a fever reading.

---

## 8. Build order

1. **Measure first.** Get a µA-capable meter (Nordic PPK2 or Joulescope). Every number in §1 has to be measured on your board. That's the only check that matters.
2. Firmware skeleton: deep sleep + timer wake + RTC counters + GNSS fix with timeout. Measure the sleep current (target < 30 µA).
3. Add IMU interrupt wake, the posture state machine and the adaptive schedule.
4. Add LoRaWAN with the binary payload, ChirpStack and the ingest service into Postgres.
5. Dashboard: map, cow profile, daily stats.
6. Barn Wi-Fi bulk sync and OTA with rollback.
7. Baselines and alerts. Collect labels and iterate.

---

## 9. Re-running the budget

```sh
python3 -c "
cap=2600*0.8*3600; sleep=0.025
life=lambda a: cap/a/86400
a=(0.3*40+8*29+2.5*120)/300+sleep                                # Wi-Fi every 5 min
b=(0.3*40+4*10.5)/300+(0.4*45+1*20)/900+sleep                    # GNSS 5 min, LoRa 15 min
c=0.4*((0.3*40+4*10.5)/300)+0.6*((0.3*40+4*10.5)/1800)+(0.4*45+1*20)/900+sleep  # adaptive
[print(n, round(x,3),'mA', round(life(x)),'days') for n,x in (('A',a),('B',b),('C',c))]"
```
Replace each constant with the value you measure.

---

## Sources

- Espressif, ESP32 low-power solution / deep-sleep current: https://docs.espressif.com/projects/esp-iot-solution/en/latest/low_power_solution/esp32_lowpower_solution.html
- Espressif, deep-sleep current test: https://docs.espressif.com/projects/esp-iot-solution/en/latest/low_power_solution/deep-sleep_current_test.html
- ESP-IDF sleep modes: https://docs.espressif.com/projects/esp-idf/en/v4.4/esp32s3/api-reference/system/sleep_modes.html
- JLCPCB, ESP32 power consumption explained: https://jlcpcb.com/blog/esp32-power-consumption-explained
- u-blox, low-power tracking white paper: https://content.u-blox.com/sites/default/files/Low-power-tracking-applications_WhitePaper_UBX-21014570(1).pdf
- u-blox MAX-M10 product summary: https://content.u-blox.com/sites/default/files/MAX-M10_ProductSummary_UBX-20017987.pdf
- u-blox SAM-M10Q integration manual: https://content.u-blox.com/sites/default/files/documents/SAM-M10Q_IntegrationManual_UBX-22020019.pdf
- ST LIS3DH application note (AN3308): https://cdn.sparkfun.com/assets/learn_tutorials/5/9/6/LIS3DH_AppNote_DocID_18198rev1.pdf
- ST community, LIS3DH activity/inactivity: https://community.st.com/t5/mems-sensors/lis3dh-activity-inactivity-detection/m-p/437162
- Wi-Fi power management / station mode (applied-ee): https://applied-ee.github.io/embedded/docs/networking/wifi/wifi-power-management/
- Schulthess et al. 2024, self-sustainable LoRaWAN cattle tracker: https://arxiv.org/abs/2406.06245

# Collar → server payload (PoC, v1)

The collar sends one HTTP POST per wake, as JSON:

```
POST http://<server-ip>:8000/api/telemetry
Content-Type: application/json
```

```json
{
  "v": 1,
  "collar_id": "CT-0001",
  "seq": 1234,
  "ts": 1764331200,
  "fix": true,
  "lat": 39.512345,
  "lon": -8.012345,
  "alt": 112.4,
  "hdop": 1.3,
  "sats": 9,
  "temp_c": 31.5,
  "batt_mv": 3980,
  "rest_s": 240,
  "graze_s": 50,
  "walk_s": 10
}
```

| Field | Type | Req. | Meaning |
|---|---|---|---|
| `v` | int | yes | Payload version. Always `1` for now. |
| `collar_id` | string, ≤ 32 chars | yes | Fixed per collar. Can be derived from the ESP32 MAC (e.g. `CT-` + last 3 bytes). |
| `seq` | int ≥ 0 | yes | Increments on every reading and is kept in RTC memory. With `collar_id` it forms the dedup key, so resending the same reading is safe. |
| `ts` | int (Unix seconds, UTC) | yes | Time of the reading, taken from GNSS. |
| `fix` | bool | yes | `false` when the GNSS timed out. `lat`/`lon`/`alt`/`hdop` may then be `null`. |
| `lat`, `lon` | float, degrees | if fix | WGS84 |
| `alt` | float, m | no | |
| `hdop` | float | no | Fix quality. Lower is better. Values > 5 are poor. |
| `sats` | int | no | Number of satellites used. |
| `temp_c` | float | no | NTC reading (skin/air temperature, **not** body temperature) |
| `batt_mv` | int | no | Battery voltage in mV |
| `profile` | object | no | `name`, `breed`, `birth_date`, `notes` (strings). Only fills profile fields that are still empty, so edits made in the dashboard win. |
| `rest_s`, `graze_s`, `walk_s` | int, s | no | Accelerometer: seconds spent resting (lying or standing still), grazing and walking **since the previous reading**, from the classifier in `model/` (5 s windows). They should add up to the time since the last reading. Leave them out if the collar has no accelerometer. |

Server responses:
- `201` reading stored
- `200` duplicate (same `collar_id` + `seq` already stored). Treat this as success.
- `400` bad payload. The body says why. **Don't** resend.

- `201`/`200` replies also carry `interval` (seconds until the next reading: 1 while the cow is open in a dashboard, else 30) and `now` (server Unix time, for collars without a GNSS clock).

A collar in its slow mode can poll `GET /api/collar/<collar_id>` (same `interval`/`now`) to switch to 1 s as soon as the cow is opened.

Firmware rule: if the response isn't 200 or 201 (or there's no network), keep the reading in RTC memory and send it on the next wake. Readings already carry `seq`/`ts`, so resending late is fine.

New optional fields can be added under `v: 1` without breaking anything. The server ignores fields it doesn't know.

The accelerometer reports `rest_s` rather than separate lying and standing: at the neck, lying and standing still look alike (F1 about 0.5 on the WASP-lab data), so the classifier merges them. See `model/train_activity.py`.

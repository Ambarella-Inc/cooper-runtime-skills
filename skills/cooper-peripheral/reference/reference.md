# Cooper Peripheral — Reference

Detailed field reference for `scripts/show_vsrc_info.py`.

## Common fields (all outcomes)

| Field | Type | Meaning |
| ----- | ---- | ------- |
| `probe_status` | string | `ok`, `binary_missing`, or `command_failed` — check this first |
| `command` | string | Full command run (default `test_encode --show-vsrc-info`) |
| `captured_at` | string | ISO 8601 timestamp in UTC+8 (`+08:00`) |
| `exit_code` | number | Process exit code from `test_encode` (127 when binary missing) |
| `error` | string | Present when `probe_status` is not `ok` |
| `raw_output` | string | Stripped text from `test_encode --show-vsrc-info` |

Each run writes JSON to `/tmp/vsrc-info-<timestamp>.json`. Prefer stdout `Wrote <path>`; validate `probe_status` before interpreting camera state.

## Schema — probe (`probe_status`: `"ok"`)

```json
{
  "probe_status": "ok",
  "command": "test_encode --show-vsrc-info",
  "captured_at": "2026-05-27T20:00:00+08:00",
  "exit_code": 0,
  "raw_output": "[Vsrc information]:\nVIN Controller[0]:\n...",
  "vsrc_information": {
    "vin_controllers": [
      {
        "vin_controller_id": 0,
        "vsrcs": [
          {
            "vsrc_id": 0,
            "sensor_name": "os08a10",
            "status": "active",
            "stream_status": "is not streaming",
            "attributes": {
              "sensor_id": "0x1013",
              "agc_db_step": "0x180000"
            }
          }
        ]
      }
    ]
  },
  "initialization": {
    "readiness": "sensor_active_not_streaming",
    "summary": "...",
    "sensors_detected": 1,
    "streaming_vsrcs": [],
    "active_not_streaming_vsrcs": ["vsrc[0] on VIN Controller[0]"],
    "inactive_vsrcs": [],
    "recommended_steps": ["..."]
  }
}
```

### Field notes

| Field | Meaning |
| ----- | ------- |
| `vsrc_id` | VSRC index from `vsrc[N]` in probe output |
| `sensor_name` | Driver-reported sensor model (e.g. `os08a10`) |
| `status` | Sensor status from parentheses (typically `active`) |
| `stream_status` | Following `stream status:` line; used for readiness |
| `attributes` | Optional map of all `key: value` pairs inside parentheses (SDK-version-specific; e.g. `sensor_id`, `vinc_id`); omit in user-facing replies |
| `initialization.sensors_detected` | Count of parsed VSRC entries (connected sensors) |
| `initialization.readiness` | Sensor state when `probe_status` is `ok`; or `binary_missing` / `command_failed` on probe errors |
| `initialization.recommended_steps` | Hints for bring-up — omit in user-facing replies unless asked |

**User-facing:** Short summary per VIN/vsrc; omit `raw_output` and `recommended_steps` unless asked.

**Called by another skill:** Return JSON path or structured fields; parent skill reads the file.

## Probe failures

Always check `probe_status` before interpreting `initialization.readiness` or VSRC fields.

| `probe_status` | Script exit | Meaning | What to tell the user |
| -------------- | ----------- | ------- | --------------------- |
| `binary_missing` | `127` | `test_encode` not on PATH | Install Ambarella SDK / add `test_encode` to PATH, or use `--test-encode /path/to/test_encode` |
| `command_failed` | `test_encode` exit code | Command ran but failed | Quote `exit_code`, `error`, and relevant `raw_output`; do **not** report "no camera" |
| `ok` | `0` | Output parsed | Use [Readiness table](#readiness--what-to-tell-the-user) below |

JSON is still written for all outcomes so the agent can read the file path from script stdout.

## Raw command output format

`test_encode --show-vsrc-info` prints text like (field order and optional keys vary by SDK version):

```
[Vsrc information]:
VIN Controller[0]:
        vsrc[0] : sensor info  :  os08a10 (sensor_id: 0x1013, status: active, agc_db_step: 0x180000)
                  stream status:  is not streaming.
```

Some builds also include `vinc_id` / `vinc_sw_id` inside the parentheses. The script matches the line structure (`vsrc[N]`, `sensor info`, `sensor_name`, parentheses) and parses any `key: value` pairs inside the parentheses; only `status` and the following `stream status:` line drive readiness logic.
ANSI color codes may appear in some terminals; the script strips them before parsing.

## Readiness → what to tell the user

Apply only when `probe_status` is `ok`.

| `initialization.readiness` | Meaning | What to do in this skill |
| -------------------------- | ------- | ------------------------ |
| `no_sensor_detected` | No `vsrc[N]` lines parsed (exit code 0) | Report no camera detected; suggest checking wiring/driver — do not run bring-up here |
| `sensor_inactive` | Sensor not active | Report status; suggest troubleshooting — do not run bring-up here |
| `sensor_active_not_streaming` | Sensor probed, not streaming | Report sensor info; prompt user to ask to **initialize / start streaming** on the listed VIN/vsrc |
| `streaming` | Pipeline running | Report success; user can proceed to encode, preview, or inference skills |

## Script options

| Flag | Description |
| ---- | ----------- |
| `-o`, `--output` | JSON path (default `/tmp/vsrc-info-<timestamp>.json`) |
| `--test-encode` | Path to `test_encode` binary (default: `test_encode` on PATH) |

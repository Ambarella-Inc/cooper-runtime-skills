# Cooper Video Stream — Fields and Parameters Reference

Detailed field and parameters reference for `scripts/start_video_stream.py`.

**Agent invocation:** run `scripts/start_video_stream.py` only. Start/stop shell scripts and `test_encode` are internal implementation — do not call them directly or duplicate their behavior in new scripts.

## Common fields (all actions)

| Field | Type | Meaning |
| ----- | ---- | ------- |
| `action` | string | `"start"`, `"stop"`, or `"show_video_info"` — must match the requested operation |
| `stream_status` | string | `ok`, `command_failed`, `binary_missing`, or `needs_user_action` |
| `captured_at` | string | ISO timestamp (UTC+8) when the result was captured |
| `exit_code` | number | Process exit code from the invoked script (`10` = sensor permission needed) |
| `error` | string | Present on failure; human-readable reason |
| `command` | string | Full command line (load_sensor && start_encode, or stop) |
| `manual_commands` | string[] | Present when `needs_manual_modprobe` — sudo commands for the user |

Each run writes JSON to `/tmp/cooper-video-stream-<timestamp>.json`. Prefer stdout `Wrote <path>` from **that invocation**; if `Wrote` was missed, use the latest file by timestamp **only to recover the output path from the same run** — **not** to determine whether the stream is currently active. **Never** treat older `/tmp/cooper-video-stream-*.json` files or a cached path as live encode/RTSP state; run `start_video_stream.py` again (start/stop/query). Validate `action` matches the requested operation.

## start_stream output convention

**Start** is two-phase (orchestrated by `start_video_stream.py`):

1. **`load_sensor.sh [SENSOR_NAME]`** — `sudo -n modprobe …` on Lychee/Systech (or `init.sh --na` otherwise). Exit **`10`** + markers `COOPER_LOAD_SENSOR_RESULT=permission_required` / `COOPER_MANUAL_COMMAND=…` when a password would be required.
2. **`start_encode.sh --encode-codec mjpeg|h264`** — `test_aaa_service`, `test_encode`, `rtsp_server`.

`start_stream.sh` remains a thin compatibility wrapper (load then encode) but agents must use `start_video_stream.py`.

Optional arguments (via Python flags → scripts):

| Argument | Meaning |
| -------- | ------- |
| `--encode-codec mjpeg\|h264` | `test_encode` flag: **`-m`** (MJPEG, default) or **`-h`** (H.264) |
| `SENSOR_NAME` | Sensor **module name**; omitted / `os08a10_mipi_brg` → default `max96712` + `os08a10_mipi_brg` |

| Action | Record this |
| ------ | ----------- |
| `start` phase A permission | `readiness`: `needs_manual_modprobe`, `stream_status`: `needs_user_action`, `manual_commands` |
| `start` success | exit `0`, no `ERROR:`; `readiness`: `streaming` |
| Start failure | Trailing `ERROR:` / non-zero exit (not `10`) |
| `stop` | Full `stop_stream.sh` stdout |
| `--show-video-info` | Raw `test_encode --show-stream-info` |

Scripts run under a **pseudo-terminal** with cwd = scripts dir; capture log `/tmp/cooper-video-stream-capture-<uid>.log`. **No password embedding**; use `sudo -n` only.

## Query convention

`--show-video-info` runs `test_encode --show-stream-info`. Results are split by role:

| Stream | Role | JSON field |
| ------ | ---- | ---------- |
| Stream A | **Display** | `video_info.stream_a` |
| Stream B | **Inference** | `video_info.stream_b` |

Each has `streaming` (`true` when `State: encoding`) and `resolution` (**only when streaming**). `video_info.encoding_active` is `true` when either stream is encoding. `rtsp_running` is whether `rtsp_server` is up. **`video_info.stream_active` is `true` only when both are true** (push stream usable). Query never stops encode; if encoding is stale (`encoding_active` and not `rtsp_running`), **start** will stop-then-start. Use **only** this script action for stream state.

## Automatic pre-check (start and stop)

**Built into the script** — no separate `--show-video-info` call is required before start or stop. No extra JSON fields are added; use existing `command`, `initialization.readiness`, and `initialization.summary`.

Before **start** or **stop**, the script runs `test_encode --show-stream-info` internally. **Start** also checks whether **`rtsp_server`** is running (`pgrep` / `pidof`).

| User intent | Pre-check: encode + RTSP | Script behavior | How to tell in JSON |
| ----------- | -------------------------- | --------------- | ------------------- |
| **Start** | encoding **and** `rtsp_server` up | **Skips** load+encode | `readiness`: `streaming`, **`command`**: `null` |
| **Start** | encoding **but** `rtsp_server` down | **Stop then start** | `rtsp_reconciled`: `true` |
| **Start** | idle | Runs `load_sensor.sh` then `start_encode.sh` | `readiness`: `streaming`, or `needs_manual_modprobe` |
| **Start** | idle, sudo needs password | Stops after load_sensor | `readiness`: `needs_manual_modprobe`, `manual_commands` set |
| **Stop** | `false` (confirmed idle) | **Skips** `stop_stream.sh` | `readiness`: `stopped`, **`command`**: `null`, `summary` contains "not running" / "skipped" |
| **Stop** | `true` **or unknown** | **Always runs** `stop_stream.sh` | `readiness`: `stopped`, **`command`**: `bash …/stop_stream.sh` |

**Stop while encoding:** pre-check never skips stop when `encoding_active` is `true`. If pre-check is inconclusive, stop still runs.

**User-facing — start when already active:** Tell the user the push stream is already active (cite `initialization.summary`, Display/Inference, RTSP URLs). Ask before stop-then-restart.

**User-facing — stop when already idle:** Tell the user no stream is running (`initialization.summary`); do not claim stop ran.

**Status-only query:** run `--show-video-info` once. It does **not** stop encode. `stream_active` is usable push stream (`encoding_active` and `rtsp_running`).

**Called by another skill:** Read `command`, `initialization.readiness`, and `video_info.stream_active` from the **JSON produced by the cooper-video-stream run you just invoked** — not from an older file. If query reports `stream_active: false`, run **start** (start reconciles stale encode). Restart = `--stop` then start (each step produces its own fresh JSON).

## Start command

Start accepts optional **`--encode-codec`** and **`--sensor`** flags:

```bash
python3 scripts/start_video_stream.py
python3 scripts/start_video_stream.py --encode-codec mjpeg
python3 scripts/start_video_stream.py --encode-codec h264
python3 scripts/start_video_stream.py --sensor imx678_mipi
python3 scripts/start_video_stream.py --encode-codec h264 --sensor imx678_mipi
```

Without `--sensor`, `load_sensor.sh` uses default `sudo -n modprobe max96712 …` then `os08a10_mipi_brg brg_id=0x1`. With `--sensor <name>`, `sudo -n modprobe <name> vinc_id=0` (except `os08a10_mipi_brg` → default). On permission failure the process **does not** continue to encode; JSON carries interactive `sudo …` commands (no `-n`) for the user.

## needs_manual_modprobe

| Field | Meaning |
| ----- | ------- |
| `initialization.readiness` | `needs_manual_modprobe` |
| `stream_status` | `needs_user_action` |
| `exit_code` | `10` |
| `manual_commands` / `initialization.manual_commands` | Exact commands for the user |
| `initialization.user_hint` | Short instructions (no password to agent) |
| `initialization.phase` | `load_sensor` |

**Agent:** show commands → wait for user confirmation → re-run the **same** start invocation → expect `streaming` or a real failure.

## Stop command

Stop accepts **only** `--stop` — no other flags:

```bash
python3 scripts/start_video_stream.py --stop
```

This always runs `scripts/stop_stream.sh` (`test_encode --idle`, then stops `test_aaa_service` and `rtsp_server`).

## Script options

| Flag | Description |
| ---- | ----------- |
| *(default)* | Start push stream — optional `--encode-codec`, `--sensor` |
| `--encode-codec {mjpeg,h264}` | Encode format: `test_encode` **`-m`** (MJPEG, default) or **`-h`** (H.264) for streams A and B |
| `--sensor SENSOR_NAME` | Sensor kernel module name for `start_stream.sh` (name only; omit for default `os08a10_mipi_brg` bring-up) |
| `--stop` | Stop push stream via `scripts/stop_stream.sh` — **no extra flags** |
| `--show-video-info` | Query encode streams (`test_encode --show-stream-info`) |
| `--rtsp-interface IFACE` | Repeatable; network interface to probe for RTSP host IP (default: `end0`, `enP1p1s0`) |
| `--test-encode` | Override `test_encode` binary for query (default on PATH) |
| `-o`, `--output` | JSON path (default timestamped) |

## Schema — start (`action`: `"start"`)

After `start_stream.sh` succeeds, runs `test_encode --show-stream-info`. **`video_info` uses the same format as query.** When either stream is encoding, the payload includes **`rtsp_preview`** (also under **`initialization.rtsp_preview`**) with:

| URL key | Host | When |
| ------- | ---- | ---- |
| `urls.localhost` | `127.0.0.1` | Always for each streaming path |
| `urls.end0` | IPv4 on **`end0`** (`ip addr show dev end0`) | When `end0` has an address |
| `urls.enP1p1s0` | IPv4 on **`enP1p1s0`** | When `enP1p1s0` has an address |

By default the script probes **`end0`** and **`enP1p1s0`**. Override with repeatable `--rtsp-interface IFACE` on start.

**RTSP path mapping** (fixed; not the same as encode `canvas_id`):

| Encode stream | Role | RTSP path |
| ------------- | ---- | --------- |
| Stream A | Display | `/stream1` |
| Stream B | Inference | `/stream2` |

`initialization.interface_ips` maps each probed interface name to its IPv4; `initialization.interface_ip_notes` lists interfaces with no address.

```json
{
  "action": "start",
  "stream_status": "ok",
  "command": "bash /path/to/scripts/start_stream.sh imx678_mipi",
  "exit_code": 0,
  "summary_output": "### test_encode ...",
  "rtsp_preview": {
    "port": 554,
    "interfaces": ["end0", "enP1p1s0"],
    "hosts": {
      "localhost": "127.0.0.1",
      "end0": "192.168.1.42",
      "enP1p1s0": "10.0.0.5"
    },
    "streams": [
      {
        "stream": "A",
        "role": "display",
        "path": "/stream1",
        "canvas_id": 0,
        "urls": {
          "localhost": "rtsp://127.0.0.1:554/stream1",
          "end0": "rtsp://192.168.1.42:554/stream1",
          "enP1p1s0": "rtsp://10.0.0.5:554/stream1"
        }
      },
      {
        "stream": "B",
        "role": "inference",
        "path": "/stream2",
        "canvas_id": 2,
        "urls": {
          "localhost": "rtsp://127.0.0.1:554/stream2",
          "end0": "rtsp://192.168.1.42:554/stream2",
          "enP1p1s0": "rtsp://10.0.0.5:554/stream2"
        }
      }
    ]
  },
  "video_info": {
    "stream_a": {
      "role": "display",
      "label": "Stream A",
      "streaming": true,
      "resolution": "1920x1080",
      "reported": true,
      "state": "encoding",
      "canvas_id": 0,
      "format": "H.264",
      "urls": {
        "localhost": "rtsp://127.0.0.1:554/stream1",
        "end0": "rtsp://192.168.1.42:554/stream1",
        "enP1p1s0": "rtsp://10.0.0.5:554/stream1"
      }
    },
    "stream_b": {
      "role": "inference",
      "label": "Stream B",
      "streaming": true,
      "resolution": "720x480",
      "reported": true,
      "state": "encoding",
      "canvas_id": 2,
      "format": "H.264",
      "urls": {
        "localhost": "rtsp://127.0.0.1:554/stream2",
        "end0": "rtsp://192.168.1.42:554/stream2",
        "enP1p1s0": "rtsp://10.0.0.5:554/stream2"
      }
    },
    "stream_active": true,
    "encoding_active": true
  },
  "stream": {
    "script": "start_stream.sh",
    "lua_config": "start_stream_A_1080p_stream_B_720p.lua",
    "sensor": "imx678_mipi"
  },
  "initialization": {
    "readiness": "streaming",
    "summary": "Display (Stream A): streaming 1920x1080; Inference (Stream B): streaming 720x480",
    "display_streaming": true,
    "inference_streaming": true,
    "interface_ips": {
      "end0": "192.168.1.42",
      "enP1p1s0": "10.0.0.5"
    },
    "rtsp_preview": { "...": "same object as top-level rtsp_preview" }
  }
}
```

| `initialization.readiness` | User message (examples) |
| -------------------------- | ----------------------- |
| `streaming` | Start succeeded (`command` set), **or** already active (`command` null, summary says skipped) |
| `startup_failed` / `command_failed` | Start failed |
| `binary_missing` | `start_stream.sh` not found |

| `rtsp_preview` field | Meaning |
| -------------------- | ------- |
| `interfaces` | Interface names probed for RTSP host IPs (default: `end0`, `enP1p1s0`) |
| `hosts.localhost` | Loopback IP (`127.0.0.1`) |
| `hosts.end0` | IPv4 on **`end0`** — omitted if the interface has no address |
| `hosts.enP1p1s0` | IPv4 on **`enP1p1s0`** — omitted if the interface has no address |
| `streams[].stream` | `"A"` (Display) or `"B"` (Inference) |
| `streams[].urls.localhost` | RTSP URL on device loopback |
| `streams[].urls.<iface>` | RTSP URL via probed interface (present only when `hosts.<iface>` is set) |

| `initialization.interface_ips` | Map of probed interface name → IPv4 (only interfaces with an address) |
| `initialization.interface_ip_notes` | Present when one or more probed interfaces have no IPv4 |
| `initialization.rtsp_preview` | Duplicate of top-level `rtsp_preview` for downstream readers |

**User-facing:** Report start success/failure; when successful, include Display/Inference status and localhost RTSP URLs. Interface-specific URLs are in JSON for downstream skills; do not print them to users unless asked.

**Called by another skill:** Return JSON path or structured fields; parent skill reads the file.

## Schema — query (`action`: `"show_video_info"`)

```json
{
  "action": "show_video_info",
  "stream_status": "ok",
  "command": "test_encode --show-stream-info",
  "video_info": {
    "stream_a": {
      "role": "display",
      "label": "Stream A",
      "streaming": true,
      "resolution": "1920x1080",
      "reported": true,
      "state": "encoding",
      "canvas_id": 0,
      "format": "H.264"
    },
    "stream_b": {
      "role": "inference",
      "label": "Stream B",
      "streaming": true,
      "resolution": "720x480",
      "reported": true,
      "state": "encoding",
      "canvas_id": 2,
      "format": "H.264"
    },
    "stream_active": true,
    "encoding_active": true
  },
  "rtsp_running": true,
  "initialization": {
    "readiness": "ok",
    "summary": "Display (Stream A): streaming 1920x1080; Inference (Stream B): streaming 720x480",
    "display_streaming": true,
    "inference_streaming": true
  }
}
```

When stopped, `streaming` is `false` and `resolution` is `null` for each reported stream:

```json
"stream_a": { "role": "display", "label": "Stream A", "streaming": false, "resolution": null, "reported": true, "state": "idle", ... }
```

| Field | Meaning |
| ----- | ------- |
| `video_info.stream_a` | **Display** — Stream A: `streaming`, `resolution` (when streaming) |
| `video_info.stream_b` | **Inference** — Stream B: `streaming`, `resolution` (when streaming) |
| `video_info.encoding_active` | `true` when either stream is encoding |
| `video_info.stream_active` | `true` when encoding **and** `rtsp_server` is running (usable push stream) |
| `rtsp_running` | `rtsp_server` process up |
| `initialization.display_streaming` | Stream A encoding |
| `initialization.inference_streaming` | Stream B encoding |
| `summary_output` | Raw `test_encode --show-stream-info` stdout |

`preview_streams` is retained for downstream skills (e.g. cooper-pipeline) but agents should use `stream_a` / `stream_b`.

**User-facing:** One sentence per role — Display and Inference streaming yes/no; resolution only when streaming.

## Schema — stop (`action`: `"stop"`)

After `stop_stream.sh` succeeds, runs `test_encode --show-stream-info`; `video_info` matches query format (typically both streams `streaming: false`).

```json
{
  "action": "stop",
  "stream_status": "ok",
  "command": "bash /path/to/scripts/stop_stream.sh",
  "exit_code": 0,
  "video_info": {
    "stream_a": { "role": "display", "streaming": false, "resolution": null, ... },
    "stream_b": { "role": "inference", "streaming": false, "resolution": null, ... },
    "stream_active": false,
    "encoding_active": false
  },
  "initialization": {
    "readiness": "stopped",
    "summary": "Display (Stream A): not streaming; Inference (Stream B): not streaming"
  }
}
```

| `initialization.readiness` | User message (examples) |
| -------------------------- | ----------------------- |
| `stopped` | Stop succeeded (`command` set), **or** already idle (`command` null, summary says skipped) |
| `stop_failed` / `command_failed` | Stop failed; quote `error` or ERROR in `summary_output` |
| `binary_missing` | `stop_stream.sh` not found |

**User-facing:** Report stop **success** or **failure** only.

## Stream failures

| `stream_status` | Meaning |
| --------------- | ------- |
| `binary_missing` | `start_stream.sh` / `stop_stream.sh` not found |
| `command_failed` | Non-zero exit or `ERROR:` in `summary_output` |
| `ok` | Command completed successfully |

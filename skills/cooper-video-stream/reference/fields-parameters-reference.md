# Cooper Video Stream — Fields and Parameters Reference

Detailed field and parameters reference for `scripts/start_video_stream.py`.

**Agent invocation:** run `scripts/start_video_stream.py` only. Start/stop shell scripts and `test_encode` are internal implementation — do not call them directly or duplicate their behavior in new scripts.

## Common fields (all actions)

| Field | Type | Meaning |
| ----- | ---- | ------- |
| `action` | string | `"start"`, `"stop"`, or `"show_video_info"` — must match the requested operation |
| `stream_status` | string | `ok`, `command_failed`, or `binary_missing` |
| `captured_at` | string | ISO timestamp (UTC+8) when the result was captured |
| `exit_code` | number | Process exit code from the invoked script |
| `error` | string | Present on failure; human-readable reason |
| `command` | string | Full command line (e.g. `bash …/start_stream.sh` or `bash …/stop_stream.sh`) |

Each run writes JSON to `/tmp/cooper-video-stream-<timestamp>.json`. Prefer stdout `Wrote <path>`; otherwise use the latest file by timestamp. Validate `action` matches the requested operation.

## start_stream output convention

**Start** runs `scripts/start_stream.sh` (same directory as `start_video_stream.py`). The shell script resolves `start_stream_A_1080p_stream_B_720p.lua` via its own `SCRIPT_DIR`, so it works regardless of the caller's cwd. An optional first argument is the sensor **module name** (no modprobe parameters); when omitted, or when the name is `os08a10_mipi_brg`, the script loads the default `max96712` + `os08a10_mipi_brg` pair.

| Action | Record this |
| ------ | ----------- |
| `start` | Full script stdout; success when exit code `0` and no `ERROR:` line |
| Start failure | Trailing `ERROR:` lines from `check_*_proc_rval` |
| `stop` | Full `stop_stream.sh` stdout; success when exit `0` and no `ERROR:` |
| `--show-video-info` | Raw stdout from `test_encode --show-stream-info`; parse `State: encoding` vs `idle` |

JSON fields: `summary_output` (start/stop shell stdout), or `video_info` (start/stop/query — same `stream_a` / `stream_b` layout). After successful start or stop, `video_info` comes from `test_encode --show-stream-info`.

Start runs `start_stream.sh` with a **pseudo-terminal** (same environment as `bash start_stream.sh` in a shell — helps `sudo` in the script), **`cwd`** set to the scripts directory, and stdout logged to `/tmp/cooper-video-stream-capture-<uid>.log` (per-user, avoids `/tmp` permission clashes). Do **not** use `setsid` / detached session — that could SIGHUP background `rtsp_server` when the wrapper exits.

## Query convention

`--show-video-info` runs `test_encode --show-stream-info`. Results are split by role:

| Stream | Role | JSON field |
| ------ | ---- | ---------- |
| Stream A | **Display** | `video_info.stream_a` |
| Stream B | **Inference** | `video_info.stream_b` |

Each has `streaming` (`true` when `State: encoding`) and `resolution` (**only when streaming**). `video_info.stream_active` is `true` when either stream is streaming. Use **only** this script action for stream state.

## Automatic pre-check (start and stop)

**Built into the script** — no separate `--show-video-info` call is required before start or stop. No extra JSON fields are added; use existing `command`, `initialization.readiness`, and `initialization.summary`.

Before **start** or **stop**, the script runs `test_encode --show-stream-info` internally.

| User intent | Pre-check: `stream_active` | Script behavior | How to tell in JSON |
| ----------- | -------------------------- | --------------- | ------------------- |
| **Start** | `true` | **Skips** `start_stream.sh` | `readiness`: `streaming`, **`command`**: `null`, `summary` contains "already active" / "skipped" |
| **Start** | `false` | Runs `start_stream.sh` | `readiness`: `streaming`, **`command`**: `bash …/start_stream.sh` |
| **Stop** | `false` (confirmed idle) | **Skips** `stop_stream.sh` | `readiness`: `stopped`, **`command`**: `null`, `summary` contains "not running" / "skipped" |
| **Stop** | `true` **or unknown** | **Always runs** `stop_stream.sh` | `readiness`: `stopped`, **`command`**: `bash …/stop_stream.sh` |

**Stop while streaming:** pre-check never skips stop when `stream_active` is `true`. If pre-check is inconclusive, stop still runs.

**User-facing — start when already active:** Tell the user the push stream is already active (cite `initialization.summary`, Display/Inference, RTSP URLs). Ask before stop-then-restart.

**User-facing — stop when already idle:** Tell the user no stream is running (`initialization.summary`); do not claim stop ran.

**Status-only query:** run `--show-video-info` once.

**Called by another skill:** Read `command`, `initialization.readiness`, and `video_info.stream_active`; restart = `--stop` then start.

## Start command

Start accepts an optional **`--sensor`** flag — **sensor module name only** (no modprobe parameters):

```bash
python3 scripts/start_video_stream.py
python3 scripts/start_video_stream.py --sensor imx678_mipi
```

Without `--sensor`, `start_stream.sh` runs the default bring-up: `modprobe max96712 …` then `modprobe os08a10_mipi_brg brg_id=0x1` (internal args). With `--sensor <name>`, it runs `modprobe <name> vinc_id=0` on Lychee — **except** `os08a10_mipi_brg`, which uses the same default dual-modprobe sequence. Resolution, stream count, and VCA layout remain fixed via `start_stream_A_1080p_stream_B_720p.lua`.

## Stop command

Stop accepts **only** `--stop` — no other flags:

```bash
python3 scripts/start_video_stream.py --stop
```

This always runs `scripts/stop_stream.sh` (`test_encode --idle`, then stops `test_aaa_service` and `rtsp_server`).

## Script options

| Flag | Description |
| ---- | ----------- |
| *(default)* | Start push stream — optional `--sensor` |
| `--sensor SENSOR_NAME` | Sensor kernel module name for `start_stream.sh` (name only; omit for default `os08a10_mipi_brg` bring-up) |
| `--stop` | Stop push stream via `scripts/stop_stream.sh` — **no extra flags** |
| `--show-video-info` | Query encode streams (`test_encode --show-stream-info`) |
| `--test-encode` | Override `test_encode` binary for query (default on PATH) |
| `-o`, `--output` | JSON path (default timestamped) |

## Schema — start (`action`: `"start"`)

After `start_stream.sh` succeeds, runs `test_encode --show-stream-info`. **`video_info` uses the same format as query.** When either stream is encoding, the payload includes **`rtsp_preview`** (also under **`initialization.rtsp_preview`**) with:

| URL key | Host | When |
| ------- | ---- | ---- |
| `urls.localhost` | `127.0.0.1` | Always for each streaming path |
| `urls.end0` | IPv4 on **`end0`** (`ip addr show dev end0`) | When `end0` has an address |

**RTSP path mapping** (fixed; not the same as encode `canvas_id`):

| Encode stream | Role | RTSP path |
| ------------- | ---- | --------- |
| Stream A | Display | `/stream1` |
| Stream B | Inference | `/stream2` |

`initialization.end0_ip` echoes the detected `end0` IPv4; `initialization.end0_ip_note` is set when `end0` has no address.

```json
{
  "action": "start",
  "stream_status": "ok",
  "command": "bash /path/to/scripts/start_stream.sh imx678_mipi",
  "exit_code": 0,
  "summary_output": "### test_encode ...",
  "rtsp_preview": {
    "port": 554,
    "hosts": {
      "localhost": "127.0.0.1",
      "end0": "192.168.1.42"
    },
    "streams": [
      {
        "stream": "A",
        "role": "display",
        "path": "/stream1",
        "canvas_id": 0,
        "urls": {
          "localhost": "rtsp://127.0.0.1:554/stream1",
          "end0": "rtsp://192.168.1.42:554/stream1"
        }
      },
      {
        "stream": "B",
        "role": "inference",
        "path": "/stream2",
        "canvas_id": 2,
        "urls": {
          "localhost": "rtsp://127.0.0.1:554/stream2",
          "end0": "rtsp://192.168.1.42:554/stream2"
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
        "end0": "rtsp://192.168.1.42:554/stream1"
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
        "end0": "rtsp://192.168.1.42:554/stream2"
      }
    },
    "stream_active": true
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
    "end0_ip": "192.168.1.42",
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
| `hosts.localhost` | Loopback IP (`127.0.0.1`) |
| `hosts.end0` | IPv4 on **`end0`** — read at start via `ip -4 addr show dev end0` (omitted if the interface has no address) |
| `streams[].stream` | `"A"` (Display) or `"B"` (Inference) |
| `streams[].urls.localhost` | RTSP URL on device loopback |
| `streams[].urls.end0` | RTSP URL via `end0` (present only when `hosts.end0` is set) |

| `initialization.end0_ip` | IPv4 read from `end0` at start (`null` if unavailable) |
| `initialization.end0_ip_note` | Present when `end0` has no IPv4 — localhost URLs only |
| `initialization.rtsp_preview` | Duplicate of top-level `rtsp_preview` for downstream readers |

**User-facing:** Report start success/failure; when successful, include Display/Inference status and **both** RTSP URL sets (localhost + end0 when `end0_ip` is set).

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
    "stream_active": true
  },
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
| `video_info.stream_active` | `true` when either stream is streaming |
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
    "stream_active": false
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

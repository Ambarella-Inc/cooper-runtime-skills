---
name: cooper-video-stream
description: >-
  Start, stop, or query Ambarella Cooper video push streaming (RTSP preview,
  VCA analysis canvas). Use when the user asks to start or stop push streaming,
  turn on/off the video stream or camera encode, or check whether streaming is
  active on Cooper.
compatibility:
  arch: aarch64
  deps: test_encode, rtsp_server, test_aaa_service
license: Apache-2.0
---

# Cooper Video Stream — Start / Stop / Query

Start, stop, or query Cooper video push streaming. **Live stream state** must come from a **fresh** run of `scripts/start_video_stream.py` (start/stop pre-check internally; use `--show-video-info` for status-only)—not `ps`, open ports, other OS probes, or **historical JSON**. `--show-video-info` never stops encode. Push stream is usable only when `video_info.stream_active` is true (`encoding_active` **and** `rtsp_running`).

**Always use the bundled scripts** — run `scripts/start_video_stream.py` for start, stop, and query. Do not call `load_sensor.sh`, `start_encode.sh`, `start_stream.sh`, `stop_stream.sh`, `test_encode`, or `rtsp_server` directly; do not write new scripts that reimplement start/stop/query or RTSP URL logic. Read results from the JSON file **that run** writes (`Wrote <path>` on stdout).

**Do not use historical JSON for live state.** Each invocation writes a new snapshot under `/tmp/cooper-video-stream-<timestamp>.json`. To know whether streaming is active **now**, run the script again and read **only** that run's `Wrote <path>` output. Never infer current encode/RTSP status from older `/tmp/cooper-video-stream-*.json` files or a cached path from a prior session. Downstream skills may pass a JSON path for RTSP URLs from the **same** start/query they just ran—not as a substitute for re-checking live state before start/stop.

**Never collect or embed sudo passwords.** Sensor load uses non-interactive `sudo -n`. If privileges are missing, the script returns `needs_manual_modprobe` with commands for the user to run in their own terminal.

## Prerequisites

Run on the target Cooper device (`python3` on PATH).

Before any action, verify via upstream skills (do not duplicate their logic here):

| Check | Skill | Requirement |
|-------|-------|-------------|
| Cooper env | **[cooper-system](../cooper-system/SKILL.md)** | On-device; `AMBARELLA_ARCH` resolvable and exported |
| SDK binaries | **[cooper-sdk](../cooper-sdk/SKILL.md)** | `test_encode`, `rtsp_server`, `test_aaa_service` under `/usr/bin` |
| Runtime | this skill | `python3` available; `scripts/load_sensor.sh`, `scripts/start_encode.sh`, `scripts/stop_stream.sh`, and `scripts/start_stream_A_1080p_stream_B_720p.lua` alongside `start_video_stream.py` |

If any check fails, stop — do not run `start_video_stream.py`.

## Quick start

```bash
python3 scripts/start_video_stream.py                 # start — MJPEG (default), default sensor
python3 scripts/start_video_stream.py --encode-codec h264   # start — H.264
python3 scripts/start_video_stream.py --sensor imx678_mipi   # start — custom sensor
python3 scripts/start_video_stream.py --stop          # stop — no extra flags
python3 scripts/start_video_stream.py --show-video-info   # query (test_encode --show-stream-info)
```

JSON → `/tmp/cooper-video-stream-<timestamp>.json` (UTC+8). Use stdout `Wrote <path>`.

**Start** is a two-phase state machine:
1. **`load_sensor.sh`** — load sensor modules / board init (`sudo -n`; no password in scripts). If `/sys/module/<name>` already exists (e.g. after the user ran manual `sudo modprobe`), treat as success and skip sudo.
2. **`start_encode.sh`** — `test_aaa_service` + `test_encode` + `rtsp_server` (fixed preset: stream A 1920×1080, stream B 720×480; default encode **MJPEG**)

**Stop** runs `scripts/stop_stream.sh` with no extra flags.

**Optional on start:** **`--encode-codec {mjpeg,h264}`**; **`--sensor <sensor-name>`** (module name only). Omit `--sensor` for default `max96712` + `os08a10_mipi_brg`. Naming **`os08a10_mipi_brg`** uses the same default dual-modprobe path.

**After a successful start**, the JSON includes **`rtsp_preview`** with localhost RTSP URLs for each active stream (`urls.localhost`). Interface IPs may also appear in JSON for downstream skills — do **not** print them to the user.

## Instructions

1. **Prerequisites** — cooper-system (env) + cooper-sdk (binaries) + `python3`; abort if any fail.
2. **Choose action** — start, stop, or query only. On **start**, pass **`--encode-codec mjpeg|h264`** when the user specifies encode format (default **mjpeg**). If the user specifies a sensor **name**, pass `--sensor <name>`.
3. **Run** `scripts/start_video_stream.py` (start/stop pre-check encode via `test_encode --show-stream-info`; start also checks `rtsp_server`):
   - **Start** — bare command and/or `--encode-codec` / `--sensor`
   - **Stop** — `--stop` only
   - **Query** — `--show-video-info`
4. **Read JSON** — validate `action`, then `initialization.readiness`, `command`, `video_info`, and on start also `manual_commands` when present.
5. **Respond**:
   - **User-facing — needs_manual_modprobe**: If `initialization.readiness` is `needs_manual_modprobe` (or `stream_status` is `needs_user_action`):
     1. Show `initialization.manual_commands` (or top-level `manual_commands`) for the user to run **in their own terminal**.
     2. Tell them **not** to send the sudo password to the agent.
     3. **Stop this turn** — wait for the user to confirm they finished.
     4. After confirmation, run **the same start command again** (do not skip load_sensor; the script re-checks). Continue only if the new run reaches `streaming` (or report the new failure).
   - **User-facing — start**: If `readiness` is `streaming` and **`command` is `null`**, already active — cite summary + localhost RTSP URLs; ask before restart. If `command` is set and `readiness` is `streaming`, report start success with localhost RTSP URLs. Otherwise report failure (unless `needs_manual_modprobe` above).
   - **User-facing — RTSP URLs**: Report **only** `urls.localhost`. For remote preview: `rtsp://<IP>:554/stream1` and `rtsp://<IP>:554/stream2`.
   - **User-facing — stop / query**: same as before (`stopped` / Display+Inference status).
   - **Called by another skill**: return this run's `Wrote <path>`; if `needs_manual_modprobe`, parent must surface manual steps before continuing deploy. Treat `video_info.stream_active` as usable push stream (`encoding_active` and `rtsp_running`); if query is `false`, run **start**.

Do not use `ps`, ports, stale JSON, or password prompts for stream state. Do not run a separate `--show-video-info` before start/stop unless the user only asked for status.

## Examples

**Start — automatic (NOPASSWD / already privileged)**

```bash
python3 scripts/start_video_stream.py
```

→ `readiness: streaming` — report URLs.

**Start — permission required**

```bash
python3 scripts/start_video_stream.py
```

→ `readiness: needs_manual_modprobe`, `manual_commands: ["sudo modprobe …", …]` — show commands; wait for user; then run the same start command again.

**Start — custom sensor**

```bash
python3 scripts/start_video_stream.py --sensor imx678_mipi
```

**Stop / query**

```bash
python3 scripts/start_video_stream.py --stop
python3 scripts/start_video_stream.py --show-video-info
```

For pre-check flows and edge cases, see [examples/example.md](examples/example.md).

## Additional resources

- JSON schemas, field reference, script flags, pre-check table → [reference/fields-parameters-reference.md](reference/fields-parameters-reference.md)
- Detailed usage examples → [examples/example.md](examples/example.md)

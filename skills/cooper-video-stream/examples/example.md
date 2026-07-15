# Cooper Video Stream — Examples

Concrete usage examples for cooper-video-stream.

**Agent rule:** invoke only `scripts/start_video_stream.py` (see [SKILL.md](../SKILL.md)); never substitute custom shell/Python for start, stop, or query.

## Start stream

```bash
python3 scripts/start_video_stream.py
python3 scripts/start_video_stream.py --sensor imx678_mipi
```

The script pre-checks internally, then runs `scripts/start_stream.sh` only when not already streaming. Pass `--sensor <name>` when the user named a non-default sensor (name only, e.g. `imx678_mipi`). Omit `--sensor` or pass `--sensor os08a10_mipi_brg` for the default bring-up.

Expected stdout: `Wrote /tmp/cooper-video-stream-<timestamp>.json`

→ Read `initialization.readiness`, `command`, and `initialization.summary`:
- **`streaming`** + **`command` set** — start succeeded; cite Display/Inference and RTSP URLs.
- **`streaming`** + **`command` null** — already active; summary says start was skipped. Tell the user; include RTSP URLs; ask before stop-then-restart.

Do not suggest stop/`--stop` unless the user asks how to stop.

## Stop stream

```bash
python3 scripts/start_video_stream.py --stop
```

No extra flags. Pre-check runs internally. **If streaming, `stop_stream.sh` always runs.**

→ Read `initialization.readiness`, `command`, and `initialization.summary`:
- **`stopped`** + **`command` set** — stop succeeded.
- **`stopped`** + **`command` null** — already idle; summary says stop was skipped. Tell the user; do not claim stop ran.

## Query status

```bash
python3 scripts/start_video_stream.py --show-video-info
```

→ e.g. "Display (Stream A): streaming 1920x1080; Inference (Stream B): streaming 720x480." / "Display and Inference not streaming."

Use **only** this command for stream state — no `ps`, `pgrep`, `ss`, `netstat`, or port checks.

## Start when already running

```bash
python3 scripts/start_video_stream.py
```

→ `streaming` + `command` null + summary mentions "already active" → tell user stream is already active.

## Stop while streaming

```bash
python3 scripts/start_video_stream.py --stop
```

→ Pre-check sees `stream_active: true` → runs `stop_stream.sh` normally (`command` set, `readiness`: `stopped`).

## Stop when already idle

```bash
python3 scripts/start_video_stream.py --stop
```

→ `stopped` + `command` null → tell user no stream is running.

## Restart (stop then start)

User confirms restart after start was skipped (already active):

```bash
python3 scripts/start_video_stream.py --stop
python3 scripts/start_video_stream.py
```

## Called by another skill

```bash
python3 scripts/start_video_stream.py
python3 scripts/start_video_stream.py --stop
python3 scripts/start_video_stream.py --show-video-info
```

→ Return JSON path from `Wrote <path>`. Read `command`, `initialization`, and `video_info` — no user-facing prose.

## Status-only query

```bash
python3 scripts/start_video_stream.py --show-video-info
```

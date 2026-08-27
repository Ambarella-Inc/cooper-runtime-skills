# Cooper Video Stream — Examples

Concrete usage examples for cooper-video-stream.

**Agent rule:** invoke only `scripts/start_video_stream.py` (see [SKILL.md](../SKILL.md)); never substitute custom shell/Python for start, stop, or query. **Do not** infer live stream state from historical `/tmp/cooper-video-stream-*.json` or a cached `Wrote` path — run the script again and read **that run's** JSON.

## Start stream

```bash
python3 scripts/start_video_stream.py
python3 scripts/start_video_stream.py --sensor imx678_mipi
```

The script pre-checks internally, then runs **`load_sensor.sh`** then **`start_encode.sh`** when not already streaming.

→ Read `initialization.readiness`, `command`, and `initialization.summary`:
- **`streaming`** + **`command` set** — start succeeded; cite Display/Inference and localhost RTSP URLs.
- **`streaming`** + **`command` null** — already active; ask before stop-then-restart.
- **`needs_manual_modprobe`** — show `manual_commands`; tell user not to send the password; wait for confirmation; re-run the same start command.

## Manual sensor load (permission)

```bash
python3 scripts/start_video_stream.py
```

→ JSON includes `manual_commands` such as `sudo modprobe …`. User runs them locally, replies “done”, agent starts again.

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

## Start when encode active but RTSP down

```bash
python3 scripts/start_video_stream.py
```

→ Pre-check sees encoding but `rtsp_server` not running → runs `stop_stream.sh` then `start_stream.sh` (`rtsp_reconciled`: true, `command` set). Summary mentions restart after RTSP reconcile.

## Stop while streaming

```bash
python3 scripts/start_video_stream.py --stop
```

→ Pre-check sees `encoding_active: true` → runs `stop_stream.sh` normally (`command` set, `readiness`: `stopped`).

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

→ Return JSON path from **`Wrote <path>` of this invocation**. Read `command`, `initialization`, and `video_info` — no user-facing prose. Parent skills must not cache that path across sessions to skip a fresh start/query when live state is needed.

## Status-only query

```bash
python3 scripts/start_video_stream.py --show-video-info
```

→ Read `video_info.stream_active` (usable push stream), `encoding_active`, and `rtsp_running`. Query never stops encode. If `encoding_active` and not `rtsp_running`, `stream_active` is false — run **start** to reconcile.
#!/usr/bin/env python3
"""Start, stop, or query Cooper video streaming; save JSON."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import pty
import re
import select
import shlex
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

UTC8 = timezone(timedelta(hours=8))
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
ERROR_RE = re.compile(r"(?:^|\n)\s*ERROR:", re.IGNORECASE)
# Per-uid log avoids /tmp permission clashes; pty matches interactive `bash start_stream.sh`.
PRE_START_SETTLE_SECONDS = 1.0
STOP_WAIT_SECONDS = 60.0
QUERY_WAIT_SECONDS = 30.0
DEFAULT_TEST_ENCODE = "test_encode"
DEFAULT_RTSP_SERVER = "rtsp_server"
DEFAULT_RTSP_PORT = 554
LOCALHOST_RTSP_HOST = "127.0.0.1"
DEFAULT_RTSP_INTERFACES = ("end0", "enP1p1s0")
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_START_SCRIPT = SCRIPT_DIR / "start_stream.sh"
DEFAULT_LOAD_SENSOR_SCRIPT = SCRIPT_DIR / "load_sensor.sh"
DEFAULT_ENCODE_SCRIPT = SCRIPT_DIR / "start_encode.sh"
DEFAULT_STOP_SCRIPT = SCRIPT_DIR / "stop_stream.sh"
LOAD_SENSOR_PERMISSION_EXIT = 10
NEEDS_USER_ACTION_EXIT = 10
SENSOR_LOAD_WAIT_SECONDS = 60.0
MANUAL_COMMAND_RE = re.compile(r"^COOPER_MANUAL_COMMAND=(.*)$", re.MULTILINE)
LOAD_SENSOR_RESULT_RE = re.compile(r"^COOPER_LOAD_SENSOR_RESULT=(\S+)", re.MULTILINE)
DEFAULT_SENSOR_MODPROBE = (
    "max96712 id=0x01 dts_addr=1 use_max20087=0; "
    "os08a10_mipi_brg brg_id=0x1"
)
DEFAULT_SENSOR_MODULE = "os08a10_mipi_brg"
DEFAULT_ENCODE_CODEC = "mjpeg"
VALID_ENCODE_CODECS = ("mjpeg", "h264")

CompleteFn = Callable[[str, "subprocess.Popen[str]"], bool]


def start_capture_log_path() -> Path:
    """Per-uid capture log so parallel users/agents do not fight over one file."""
    return Path(f"/tmp/cooper-video-stream-capture-{os.getuid()}.log")


def _writable_capture_log() -> Path:
    path = start_capture_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("a", encoding="utf-8"):
            pass
    except OSError as exc:
        raise PermissionError(
            f"Cannot write capture log {path} (uid={os.getuid()}): {exc}"
        ) from exc
    return path


STREAM_HEADER_RE = re.compile(r"^Stream\s+([AB])\b", re.MULTILINE | re.IGNORECASE)


def _parse_stream_block(block: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in block.splitlines()[1:]:
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip().lower()
        if key:
            fields[key] = value.strip()
    return fields


def build_query_argv(test_encode: str) -> list[str]:
    return [test_encode, "--show-stream-info"]


def _empty_role_stream(role: str, label: str) -> dict:
    return {
        "role": role,
        "label": label,
        "streaming": False,
        "resolution": None,
        "reported": False,
    }


def _role_stream_from_block(label: str, fields: dict[str, str]) -> dict:
    role, display_name = ("display", "Display") if label == "A" else ("inference", "Inference")
    state = fields.get("state", "").lower()
    streaming = state == "encoding"
    resolution_raw = fields.get("resolution", "").strip("()")
    canvas_raw = fields.get("canvas source", "")
    canvas_id = int(canvas_raw) if canvas_raw.isdigit() else None

    entry: dict = {
        "role": role,
        "label": f"Stream {label}",
        "streaming": streaming,
        "reported": True,
        "state": state or None,
        "canvas_id": canvas_id,
        "format": fields.get("format"),
        "resolution": resolution_raw if streaming and resolution_raw else None,
    }
    return entry


def _empty_video_info() -> dict:
    stream_a = _empty_role_stream("display", "Stream A")
    stream_b = _empty_role_stream("inference", "Stream B")
    return {
        "stream_a": stream_a,
        "stream_b": stream_b,
        "encoding_active": False,
        "stream_active": False,
    }


def is_encoding_active(video_info: dict | None) -> bool:
    if not video_info:
        return False
    if "encoding_active" in video_info:
        return bool(video_info.get("encoding_active"))
    stream_a = video_info.get("stream_a") or {}
    stream_b = video_info.get("stream_b") or {}
    return bool(stream_a.get("streaming") or stream_b.get("streaming"))


def apply_usable_stream_flags(video_info: dict, *, rtsp_running: bool) -> dict:
    """encoding_active from encode; stream_active is encoding AND rtsp_server up."""
    enc = is_encoding_active(video_info)
    video_info["encoding_active"] = enc
    video_info["stream_active"] = bool(enc and rtsp_running)
    return video_info


def _parse_ip_addr_show_output(text: str) -> str | None:
    for line in text.splitlines():
        parts = line.split()
        for idx, token in enumerate(parts):
            if token == "inet" and idx + 1 < len(parts):
                addr = parts[idx + 1].split("/", 1)[0]
                if addr and not addr.startswith("127."):
                    return addr
    return None


def _interface_ipv4(iface: str) -> str | None:
    """Return the first non-loopback IPv4 on iface (e.g. end0)."""
    commands = (
        ["ip", "-4", "-o", "addr", "show", "dev", iface],
        ["ip", "addr", "show", "dev", iface],
    )
    for argv in commands:
        try:
            result = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
        if result.returncode != 0:
            continue
        ip = _parse_ip_addr_show_output(result.stdout)
        if ip:
            return ip
    return None


def _rtsp_path(stream_id: int) -> str:
    return f"/stream{stream_id}"


def _rtsp_url(host: str, stream_id: int, port: int = DEFAULT_RTSP_PORT) -> str:
    return f"rtsp://{host}:{port}{_rtsp_path(stream_id)}"


def _rtsp_stream_id_for_label(label: str) -> int | None:
    """RTSP path index: Stream A → stream1, Stream B → stream2 (not canvas_id)."""
    if label == "A":
        return 1
    if label == "B":
        return 2
    return None


def _stream_id_for_entry(label: str, stream: dict) -> int | None:
    if stream.get("streaming"):
        return _rtsp_stream_id_for_label(label)
    return None


def _resolve_rtsp_interfaces(cli: list[str] | None = None) -> tuple[str, ...]:
    if cli:
        return tuple(cli)
    return DEFAULT_RTSP_INTERFACES


def _probe_interface_hosts(interfaces: tuple[str, ...]) -> dict[str, str]:
    hosts: dict[str, str] = {"localhost": LOCALHOST_RTSP_HOST}
    for iface in interfaces:
        ip = _interface_ipv4(iface)
        if ip:
            hosts[iface] = ip
    return hosts


def _urls_for_stream(stream_id: int, interface_hosts: dict[str, str]) -> dict[str, str]:
    urls = {"localhost": _rtsp_url(LOCALHOST_RTSP_HOST, stream_id)}
    for iface, ip in interface_hosts.items():
        if iface == "localhost":
            continue
        urls[iface] = _rtsp_url(ip, stream_id)
    return urls


def build_rtsp_preview(
    video_info: dict,
    rtsp_interfaces: tuple[str, ...] | None = None,
) -> dict | None:
    """Build rtsp_preview for start JSON (cooper-pipeline contract)."""
    interfaces = _resolve_rtsp_interfaces(
        list(rtsp_interfaces) if rtsp_interfaces else None
    )
    hosts = _probe_interface_hosts(interfaces)

    streams: list[dict] = []
    for label, key in (("A", "stream_a"), ("B", "stream_b")):
        stream = video_info.get(key) or {}
        if not stream.get("streaming"):
            continue
        stream_id = _stream_id_for_entry(label, stream)
        if stream_id is None:
            continue
        streams.append(
            {
                "stream": label,
                "role": stream.get("role"),
                "path": _rtsp_path(stream_id),
                "canvas_id": stream.get("canvas_id"),
                "urls": _urls_for_stream(stream_id, hosts),
            }
        )

    if not streams:
        return None

    return {
        "port": DEFAULT_RTSP_PORT,
        "interfaces": list(interfaces),
        "hosts": hosts,
        "streams": streams,
    }


def attach_rtsp_urls_to_video_info(video_info: dict, rtsp_preview: dict | None) -> dict:
    if not rtsp_preview:
        return video_info
    by_stream = {
        entry["stream"]: entry.get("urls") or {}
        for entry in rtsp_preview.get("streams") or []
    }
    for label, key in (("A", "stream_a"), ("B", "stream_b")):
        urls = by_stream.get(label)
        if urls and key in video_info:
            video_info[key]["urls"] = urls
    return video_info


def _legacy_preview_streams(stream_a: dict, stream_b: dict) -> list[dict]:
    """Backward-compatible preview list for downstream skills (e.g. cooper-pipeline)."""
    previews: list[dict] = []
    for label, stream in (("A", stream_a), ("B", stream_b)):
        if not stream.get("streaming") or not stream.get("resolution"):
            continue
        previews.append(
            {
                "index": len(previews),
                "id": _rtsp_stream_id_for_label(label),
                "resolution": stream.get("resolution"),
                "name": f"stream_{label}",
                "state": stream.get("state"),
                "role": stream.get("role"),
                "canvas_id": stream.get("canvas_id"),
            }
        )
    return previews


def parse_show_stream_info(text: str) -> dict:
    """Parse `test_encode --show-stream-info` into Display (A) and Inference (B) streams."""
    clean = strip_ansi(text)
    stream_a = _empty_role_stream("display", "Stream A")
    stream_b = _empty_role_stream("inference", "Stream B")

    headers = list(STREAM_HEADER_RE.finditer(clean))
    for idx, match in enumerate(headers):
        start = match.start()
        end = headers[idx + 1].start() if idx + 1 < len(headers) else len(clean)
        block = clean[start:end]
        label = match.group(1).upper()
        fields = _parse_stream_block(block)
        parsed = _role_stream_from_block(label, fields)
        if label == "A":
            stream_a = parsed
        elif label == "B":
            stream_b = parsed

    encoding_active = stream_a.get("streaming") or stream_b.get("streaming")
    info: dict = {
        "stream_a": stream_a,
        "stream_b": stream_b,
        "encoding_active": encoding_active,
        # Legacy fields for cooper-pipeline RTSP derivation.
        "preview_streams": _legacy_preview_streams(stream_a, stream_b),
        "encode_streams": [
            s for s in (stream_a, stream_b) if s.get("reported")
        ],
    }
    return info


def normalize_sensor(sensor: str | None) -> str | None:
    """Return None when sensor name uses the default os08a10_mipi_brg bring-up."""
    if not sensor:
        return None
    name = sensor.strip()
    if name == DEFAULT_SENSOR_MODULE:
        return None
    return name


def normalize_encode_codec(encode_codec: str | None) -> str:
    """Return canonical encode codec: mjpeg (test_encode -m) or h264 (-h)."""
    raw = (encode_codec or DEFAULT_ENCODE_CODEC).strip().lower()
    if raw in ("mjpeg", "mjpg", "m"):
        return "mjpeg"
    if raw in ("h264", "h.264", "h"):
        return "h264"
    raise ValueError(
        f"unsupported encode codec {encode_codec!r}; use one of: {', '.join(VALID_ENCODE_CODECS)}"
    )


def build_load_sensor_argv(load_script: Path, sensor: str | None = None) -> list[str]:
    argv = ["bash", str(load_script)]
    if sensor:
        argv.append(sensor)
    return argv


def build_encode_argv(
    encode_script: Path,
    *,
    encode_codec: str = DEFAULT_ENCODE_CODEC,
) -> list[str]:
    return ["bash", str(encode_script), "--encode-codec", encode_codec]


def build_start_argv(
    start_script: Path,
    sensor: str | None = None,
    *,
    encode_codec: str = DEFAULT_ENCODE_CODEC,
) -> list[str]:
    """Legacy single-script argv (compat wrapper start_stream.sh)."""
    argv = ["bash", str(start_script), "--encode-codec", encode_codec]
    if sensor:
        argv.append(sensor)
    return argv


def build_stop_argv(stop_script: Path) -> list[str]:
    return ["bash", str(stop_script)]


def build_stream_script_options(
    sensor: str | None = None,
    *,
    encode_codec: str = DEFAULT_ENCODE_CODEC,
) -> dict:
    """Fixed encode layout applied by load_sensor + start_encode + lua preset."""
    opts: dict = {
        "script": "start_encode.sh",
        "load_sensor_script": "load_sensor.sh",
        "lua_config": "start_stream_A_1080p_stream_B_720p.lua",
        "stream_A": "1920x1080",
        "stream_B": "720x480",
        "vca_canvas": "720x480",
        "encode_codec": encode_codec,
        "encode_flag": "m" if encode_codec == "mjpeg" else "h",
    }
    if sensor:
        opts["sensor"] = sensor
    else:
        opts["sensor"] = "default"
        opts["default_sensor_modprobe"] = DEFAULT_SENSOR_MODPROBE
    return opts


def parse_load_sensor_output(text: str) -> tuple[str | None, list[str]]:
    """Return (COOPER_LOAD_SENSOR_RESULT, manual_commands)."""
    clean = strip_ansi(text or "")
    result_match = LOAD_SENSOR_RESULT_RE.search(clean)
    result = result_match.group(1) if result_match else None
    commands = [m.group(1).strip() for m in MANUAL_COMMAND_RE.finditer(clean) if m.group(1).strip()]
    return result, commands


def default_manual_modprobe_commands(sensor: str | None) -> list[str]:
    if sensor:
        return [f"sudo modprobe {sensor} vinc_id=0"]
    return [
        "sudo modprobe max96712 id=0x01 dts_addr=1 use_max20087=0",
        "sudo modprobe os08a10_mipi_brg brg_id=0x1",
    ]


def summarize_needs_manual_modprobe(
    *,
    summary_output: str,
    manual_commands: list[str],
    sensor: str | None,
) -> dict:
    cmds = manual_commands or default_manual_modprobe_commands(sensor)
    numbered = "\n".join(f"  {i}. {c}" for i, c in enumerate(cmds, 1))
    return {
        "readiness": "needs_manual_modprobe",
        "summary": (
            "Sensor load needs elevated privileges. Run the listed sudo command(s) "
            "in your own terminal (do not send the password to the agent), then tell "
            "the agent you have finished so start can continue."
        ),
        "stream_running": False,
        "display_streaming": False,
        "inference_streaming": False,
        "errors_detected": False,
        "manual_commands": cmds,
        "user_hint": (
            "Execute these command(s) locally, enter your password if prompted, then "
            "reply that sensor load is done:\n"
            f"{numbered}"
        ),
        "log_path": str(start_capture_log_path()) if start_capture_log_path().is_file() else None,
        "run_folder": None,
        "phase": "load_sensor",
    }


def build_stop_script_options() -> dict:
    return {"action": "stop", "script": "stop_stream.sh"}


def format_command(argv: list[str]) -> str:
    return " ".join(shlex.quote(part) for part in argv)


def _make_nonblocking(stream) -> None:
    if stream is None:
        return
    fd = stream.fileno()
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    fcntl.fcntl(fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)


def _read_stdout_chunk(stream, max_bytes: int = 65536) -> str | None:
    """Read a non-blocking stdout chunk.

    Returns decoded text, ``""`` when the read would block, or ``None`` on EOF /
    closed pipe (so callers can stop draining instead of spinning until timeout).
    """
    if stream is None:
        return None
    try:
        data = os.read(stream.fileno(), max_bytes)
    except BlockingIOError:
        return ""
    except OSError:
        return None
    if not data:
        return None
    return data.decode("utf-8", errors="replace")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def extract_failure_tail(text: str) -> str:
    """Trailing ERROR or last lines when Summary is absent."""
    clean = strip_ansi(text)
    idx = clean.rfind("ERROR:")
    if idx >= 0:
        return clean[idx:].strip()
    lines = [ln for ln in clean.splitlines() if ln.strip()]
    return "\n".join(lines[-25:]).strip()


def merge_captured_output(captured: str, log_text: str) -> str:
    if log_text and log_text not in captured:
        return f"{captured}\n{log_text}".strip()
    return captured.strip()


def _role_status_line(stream: dict) -> str:
    role_title = stream.get("role", "").capitalize() or "Stream"
    label = stream.get("label", "")
    if stream.get("streaming"):
        res = stream.get("resolution") or "unknown"
        return f"{role_title} ({label}): streaming {res}"
    if stream.get("reported"):
        return f"{role_title} ({label}): not streaming"
    return f"{role_title} ({label}): not reported"


def summarize_video_info(
    parsed: dict,
    *,
    exit_code: int | None,
    has_error: bool,
) -> dict:
    stream_a = parsed.get("stream_a") or _empty_role_stream("display", "Stream A")
    stream_b = parsed.get("stream_b") or _empty_role_stream("inference", "Stream B")
    any_reported = stream_a.get("reported") or stream_b.get("reported")
    any_streaming = stream_a.get("streaming") or stream_b.get("streaming")

    if exit_code is not None and exit_code != 0:
        readiness = "command_failed"
        summary = f"test_encode --show-stream-info exited with code {exit_code}."
    elif has_error:
        readiness = "query_failed"
        summary = "Errors in show-stream-info output; video state may be incomplete."
    elif any_streaming:
        readiness = "ok"
        summary = "; ".join([_role_status_line(stream_a), _role_status_line(stream_b)])
    elif any_reported:
        readiness = "ok"
        summary = "; ".join([_role_status_line(stream_a), _role_status_line(stream_b)])
    else:
        readiness = "no_pipeline"
        summary = "No encode stream info in output (pipeline not started)."

    streaming_count = int(stream_a.get("streaming", False)) + int(stream_b.get("streaming", False))
    enc = is_encoding_active(parsed)
    return {
        "readiness": readiness,
        "summary": summary,
        "encoding_active": enc,
        "stream_running": enc,
        "display_streaming": stream_a.get("streaming", False),
        "inference_streaming": stream_b.get("streaming", False),
        "preview_stream_count": streaming_count,
    }


def read_log_tail(path: Path, max_bytes: int = 65536) -> str:
    if not path.is_file():
        return ""
    data = path.read_bytes()
    if len(data) > max_bytes:
        data = data[-max_bytes:]
    return strip_ansi(data.decode("utf-8", errors="replace"))


def summarize_start_from_script(
    *,
    summary_output: str,
    exit_code: int | None,
    video_info: dict | None = None,
    rtsp_preview: dict | None = None,
    rtsp_reconciled: bool = False,
) -> dict:
    has_error = bool(ERROR_RE.search(summary_output))
    ok = exit_code == 0 and not has_error
    stream_a = (video_info or {}).get("stream_a") or _empty_role_stream("display", "Stream A")
    stream_b = (video_info or {}).get("stream_b") or _empty_role_stream("inference", "Stream B")

    if exit_code is not None and exit_code != 0:
        readiness = "command_failed"
        brief = f"Stream start failed (exit {exit_code})."
    elif has_error:
        readiness = "command_failed"
        brief = "ERROR in terminal output; stream start failed."
    elif ok and video_info and is_encoding_active(video_info):
        readiness = "streaming"
        brief = "; ".join([_role_status_line(stream_a), _role_status_line(stream_b)])
    elif ok:
        readiness = "streaming"
        brief = "Stream started; encode state pending or not yet reported."
    else:
        readiness = "startup_failed"
        brief = "start_encode.sh did not complete successfully."

    init: dict = {
        "readiness": readiness,
        "summary": brief,
        "encoding_active": is_encoding_active(video_info),
        "stream_running": is_encoding_active(video_info),
        "display_streaming": stream_a.get("streaming", False),
        "inference_streaming": stream_b.get("streaming", False),
        "errors_detected": has_error,
        "log_path": str(start_capture_log_path()) if start_capture_log_path().is_file() else None,
        "run_folder": None,
        "phase": "start_encode",
    }
    if rtsp_reconciled:
        init["rtsp_reconciled"] = True
        if readiness == "streaming":
            init["summary"] = (
                "Push stream restarted: encode was active but rtsp_server was not running; "
                "stopped stale encode and ran start_encode.sh. "
                f"{brief}"
            )
        elif readiness == "command_failed":
            init["summary"] = (
                "Encode was active but rtsp_server was not running; "
                f"pre-stop succeeded but start failed. {brief}"
            )
    if rtsp_preview:
        _attach_rtsp_to_init(init, rtsp_preview)
    return init


def enrich_active_stream_rtsp(
    video_info: dict,
    rtsp_interfaces: tuple[str, ...] | None = None,
) -> tuple[dict, dict | None]:
    if not is_encoding_active(video_info):
        return video_info, None
    rtsp_preview = build_rtsp_preview(video_info, rtsp_interfaces)
    return attach_rtsp_urls_to_video_info(video_info, rtsp_preview), rtsp_preview


def _attach_rtsp_to_init(init: dict, rtsp_preview: dict | None) -> None:
    if not rtsp_preview:
        return
    init["rtsp_preview"] = rtsp_preview
    hosts = rtsp_preview.get("hosts") or {}
    interfaces = tuple(rtsp_preview.get("interfaces") or DEFAULT_RTSP_INTERFACES)
    interface_ips = {iface: hosts[iface] for iface in interfaces if iface in hosts}
    if interface_ips:
        init["interface_ips"] = interface_ips
    missing = [iface for iface in interfaces if iface not in hosts]
    if missing:
        init["interface_ip_notes"] = [
            f"No IPv4 on {iface}; RTSP URL omitted for that interface."
            for iface in missing
        ]


def summarize_start_skipped_active(
    video_info: dict, rtsp_preview: dict | None = None
) -> dict:
    """Stream already active; start not executed. Uses existing readiness `streaming`."""
    stream_a = video_info.get("stream_a") or _empty_role_stream("display", "Stream A")
    stream_b = video_info.get("stream_b") or _empty_role_stream("inference", "Stream B")
    status_lines = "; ".join([_role_status_line(stream_a), _role_status_line(stream_b)])
    init: dict = {
        "readiness": "streaming",
        "summary": (
            f"Push stream is already active ({status_lines}). "
            "Start was skipped. Stop the stream before starting again."
        ),
        "stream_running": True,
        "display_streaming": stream_a.get("streaming", False),
        "inference_streaming": stream_b.get("streaming", False),
        "errors_detected": False,
        "log_path": None,
        "run_folder": None,
    }
    _attach_rtsp_to_init(init, rtsp_preview)
    return init


def summarize_stop_skipped_idle(video_info: dict) -> dict:
    """Stream already idle; stop not executed. Uses existing readiness `stopped`."""
    stream_a = video_info.get("stream_a") or _empty_role_stream("display", "Stream A")
    stream_b = video_info.get("stream_b") or _empty_role_stream("inference", "Stream B")
    status_lines = "; ".join([_role_status_line(stream_a), _role_status_line(stream_b)])
    return {
        "readiness": "stopped",
        "summary": (
            f"Push stream is not running ({status_lines}). Stop was skipped."
        ),
        "stream_running": False,
        "display_streaming": stream_a.get("streaming", False),
        "inference_streaming": stream_b.get("streaming", False),
        "errors_detected": False,
        "log_path": None,
        "run_folder": None,
    }


def emit_payload(output: Path, payload: dict, init: dict) -> None:
    write_payload(output, payload)
    print(f"Wrote {output}")
    print(json.dumps(init, indent=2, ensure_ascii=False))


def summarize_stop_from_script(
    *,
    summary_output: str,
    exit_code: int | None,
    video_info: dict | None = None,
) -> dict:
    has_error = bool(ERROR_RE.search(summary_output))
    stream_a = (video_info or {}).get("stream_a") or _empty_role_stream("display", "Stream A")
    stream_b = (video_info or {}).get("stream_b") or _empty_role_stream("inference", "Stream B")

    if exit_code is not None and exit_code != 0:
        readiness = "command_failed"
        brief = f"Stop command exited with code {exit_code}."
    elif has_error:
        readiness = "stop_failed"
        brief = "ERROR in terminal output; stop may have failed."
    elif exit_code == 0:
        readiness = "stopped"
        if video_info and not is_encoding_active(video_info):
            brief = "; ".join([_role_status_line(stream_a), _role_status_line(stream_b)])
        else:
            brief = "Push stream stopped (stop_stream.sh)."
    else:
        readiness = "stop_failed"
        brief = "stop_stream.sh did not complete successfully."

    return {
        "readiness": readiness,
        "summary": brief,
        "process_running": False,
        "display_streaming": stream_a.get("streaming", False),
        "inference_streaming": stream_b.get("streaming", False),
        "errors_detected": has_error,
        "log_path": None,
        "run_folder": None,
    }


def write_payload(output: Path, payload: dict) -> None:
    video_info = payload.get("video_info")
    if isinstance(video_info, dict):
        rtsp_running = bool(payload.get("rtsp_running", False))
        apply_usable_stream_flags(video_info, rtsp_running=rtsp_running)
        init = payload.get("initialization")
        if isinstance(init, dict):
            init["encoding_active"] = video_info["encoding_active"]
            init["stream_running"] = video_info["stream_active"]
            if "rtsp_running" in payload:
                init["rtsp_running"] = payload["rtsp_running"]
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def default_output_path(at: datetime | None = None) -> Path:
    """Return /tmp/cooper-video-stream-<timestamp>.json using UTC+8, filesystem-safe."""
    ts = (at or datetime.now(UTC8)).strftime("%Y%m%dT%H%M%S")
    return Path(f"/tmp/cooper-video-stream-{ts}.json")


def _capture_query_complete(buf: str, proc: subprocess.Popen[str]) -> bool:
    if ERROR_RE.search(buf):
        return True
    if "[Encode stream info]" in buf or STREAM_HEADER_RE.search(buf):
        return True
    return proc.poll() is not None


def _capture_start_script_complete(buf: str, proc: subprocess.Popen[str]) -> bool:
    if ERROR_RE.search(buf):
        return True
    return proc.poll() is not None


def _drain_stdout(proc: subprocess.Popen[str], seconds: float = 3.0) -> str:
    """Read any remaining stdout after Summary / Init (never block on live child).

    After pipe EOF, ``select`` can still report readable while ``read`` returns
    empty — treat that as done so we do not spin until the full timeout.
    """
    if not proc.stdout:
        return ""
    chunks: list[str] = []
    deadline = time.monotonic() + seconds
    stdout = proc.stdout
    while time.monotonic() < deadline:
        if proc.poll() is not None and not select.select([stdout], [], [], 0)[0]:
            break
        ready, _, _ = select.select([stdout], [], [], 0.3)
        if not ready:
            if proc.poll() is not None:
                break
            continue
        piece = _read_stdout_chunk(stdout)
        if piece is None:
            # EOF / closed pipe — stop even if select stays readable.
            break
        if piece:
            chunks.append(piece)
    if proc.poll() is not None:
        piece = _read_stdout_chunk(stdout)
        if piece:
            chunks.append(piece)
    return strip_ansi("".join(chunks))


def _combined_capture(
    chunks: list[str],
    log_path: Path | None,
    capture_path: Path | None = None,
) -> str:
    captured = "".join(chunks)
    if capture_path and capture_path.is_file():
        captured = merge_captured_output(captured, read_log_tail(capture_path))
    if log_path:
        captured = merge_captured_output(captured, read_log_tail(log_path))
    return captured


def popen_start_stream(
    argv: list[str],
    *,
    cwd: Path,
) -> tuple[subprocess.Popen, Path]:
    """Run start_stream.sh like an interactive shell: pty + script cwd, no setsid.

    Avoids sudo/requiretty failures and SIGHUP to background rtsp_server when the
    wrapper bash exits (issues seen with start_new_session + shared /tmp log).
    """
    log_path = _writable_capture_log()
    log_path.write_bytes(b"")

    master_fd, slave_fd = pty.openpty()
    proc = subprocess.Popen(
        argv,
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        cwd=str(cwd),
        env=os.environ.copy(),
        close_fds=True,
    )
    os.close(slave_fd)

    def pump_pty_to_log() -> None:
        try:
            with log_path.open("ab") as logf:
                while True:
                    ready, _, _ = select.select([master_fd], [], [], 0.5)
                    if ready:
                        try:
                            chunk = os.read(master_fd, 65536)
                        except OSError:
                            break
                        if not chunk:
                            break
                        logf.write(chunk)
                        logf.flush()
                        continue
                    if proc.poll() is not None:
                        while True:
                            try:
                                chunk = os.read(master_fd, 65536)
                            except OSError:
                                chunk = b""
                            if not chunk:
                                break
                            logf.write(chunk)
                        break
        finally:
            try:
                os.close(master_fd)
            except OSError:
                pass

    threading.Thread(target=pump_pty_to_log, daemon=True).start()
    return proc, log_path


def popen_shell_script(
    argv: list[str],
    *,
    cwd: Path | None = None,
) -> tuple[subprocess.Popen[str], None]:
    """Run a shell script with stdout piped (foreground / tests)."""
    proc = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        cwd=str(cwd) if cwd else None,
        env=os.environ.copy(),
    )
    _make_nonblocking(proc.stdout)
    return proc, None


def run_captured_script(
    argv: list[str],
    *,
    cwd: Path,
    wait_seconds: float,
    foreground: bool = False,
) -> tuple[str, int | None, str]:
    """Run a shell script via PTY (or foreground pipe); return (captured, exit_code, command)."""
    command = format_command(argv)
    if foreground:
        proc, _ = popen_shell_script(argv, cwd=cwd)
        raw = proc.communicate()[0] or ""
        return strip_ansi(raw), proc.returncode, command

    proc, capture_path = popen_start_stream(argv, cwd=cwd)
    captured = wait_until_terminal(
        proc,
        wait_seconds,
        log_path=None,
        capture_path=capture_path,
        complete=_capture_start_script_complete,
    )
    exit_code = proc.poll()
    if exit_code is None:
        try:
            exit_code = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            exit_code = None
    return captured, exit_code, command


def wait_until_terminal(
    proc: subprocess.Popen[str],
    seconds: float,
    *,
    log_path: Path | None = None,
    capture_path: Path | None = None,
    complete: CompleteFn,
) -> str:
    """Read stdout and/or log tails until complete() is true, or timeout."""
    chunks: list[str] = []
    deadline = time.monotonic() + seconds
    stdout = proc.stdout
    fd = stdout.fileno() if stdout else None
    done = False
    last_poll = 0.0

    def terminal_seen() -> bool:
        return complete(
            _combined_capture(chunks, log_path, capture_path),
            proc,
        )

    while time.monotonic() < deadline:
        if proc.poll() is not None and terminal_seen():
            done = True
            break
        if proc.poll() is not None and not done:
            break

        now = time.monotonic()
        if (log_path or capture_path) and now - last_poll >= 0.4:
            last_poll = now
            if terminal_seen():
                done = True
                break

        if fd is None:
            time.sleep(0.2)
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        ready, _, _ = select.select([stdout], [], [], min(0.5, remaining))
        if not ready:
            if terminal_seen():
                done = True
                break
            continue
        piece = _read_stdout_chunk(stdout)
        if piece is None:
            # Pipe EOF: avoid spinning on a still-"readable" closed fd.
            if terminal_seen() or proc.poll() is not None:
                done = True
            break
        if piece:
            chunks.append(piece)
            if terminal_seen():
                done = True
                break

    if done and stdout is not None:
        chunks.append(_drain_stdout(proc))
    elif stdout and proc.poll() is not None:
        piece = _read_stdout_chunk(stdout)
        if piece:
            chunks.append(piece)

    return strip_ansi(_combined_capture(chunks, log_path, capture_path))


def push_stream_fully_active(video_info: dict, *, rtsp_running: bool) -> bool:
    """True when encode is streaming and rtsp_server is up."""
    return is_encoding_active(video_info) and rtsp_running


def is_rtsp_server_running(rtsp_server: str = DEFAULT_RTSP_SERVER) -> bool:
    """Return True when rtsp_server process is present."""
    for argv in (["pgrep", "-x", rtsp_server], ["pidof", rtsp_server]):
        try:
            result = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0 and result.stdout.strip():
            return True
    return False


def execute_stop_stream_script(
    stop_script: Path,
    test_encode: str,
    *,
    stop_wait: float = STOP_WAIT_SECONDS,
    query_wait: float = QUERY_WAIT_SECONDS,
) -> tuple[str, int | None, dict, str]:
    """Run stop_stream.sh and post-query encode state."""
    argv = build_stop_argv(stop_script)
    command = format_command(argv)
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        _make_nonblocking(proc.stdout)
    except FileNotFoundError:
        return command, 127, _empty_video_info(), ""

    captured = wait_until_terminal(
        proc,
        stop_wait,
        log_path=None,
        complete=_capture_start_script_complete,
    )
    exit_code = proc.poll()
    if exit_code is None:
        try:
            exit_code = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            exit_code = None

    summary_output = (
        extract_failure_tail(captured) if ERROR_RE.search(captured) else captured.strip()
    )
    video_info = _empty_video_info()
    if exit_code == 0 and not ERROR_RE.search(captured):
        video_info, _, _ = fetch_stream_video_info(test_encode, query_wait=query_wait)
    return command, exit_code, video_info, summary_output


def fetch_stream_video_info(
    test_encode: str,
    *,
    query_wait: float = QUERY_WAIT_SECONDS,
) -> tuple[dict, str, int | None]:
    """Run test_encode --show-stream-info; return (video_info, raw_output, exit_code)."""
    argv = build_query_argv(test_encode)
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        _make_nonblocking(proc.stdout)
    except FileNotFoundError:
        return _empty_video_info(), "", 127

    captured = wait_until_terminal(
        proc,
        query_wait,
        log_path=None,
        complete=_capture_query_complete,
    )
    exit_code = proc.poll()
    if exit_code is None:
        try:
            exit_code = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            exit_code = None
    return parse_show_stream_info(captured), captured.strip(), exit_code


def run_show_video_info(args: argparse.Namespace, output: Path, captured_at: str) -> int:
    test_encode = args.test_encode
    command = format_command(build_query_argv(test_encode))
    query_wait = getattr(args, "query_wait", QUERY_WAIT_SECONDS)

    parsed, summary_output, exit_code = fetch_stream_video_info(
        test_encode, query_wait=query_wait
    )
    if exit_code == 127:
        msg = f"{test_encode} not found on PATH"
        print(f"error: {msg}", file=sys.stderr)
        init = summarize_video_info(_empty_video_info(), exit_code=127, has_error=True)
        init["readiness"] = "binary_missing"
        init["summary"] = f"{msg}. Install cooper-sdk binaries or pass --test-encode <path>."
        payload = {
            "action": "show_video_info",
            "stream_status": "binary_missing",
            "command": command,
            "captured_at": captured_at,
            "exit_code": 127,
            "error": msg,
            "summary_output": "",
            "video_info": _empty_video_info(),
            "initialization": init,
            "rtsp_running": False,
        }
        write_payload(output, payload)
        print(f"Wrote {output}")
        print(json.dumps(init, indent=2, ensure_ascii=False))
        return 127

    has_error = bool(ERROR_RE.search(summary_output))
    timed_out = (
        not summary_output
        and not (parsed.get("stream_a", {}).get("reported") or parsed.get("stream_b", {}).get("reported"))
        and exit_code in (None, 0)
    )
    rtsp_running = is_rtsp_server_running()
    init = summarize_video_info(
        parsed,
        exit_code=exit_code,
        has_error=has_error or timed_out,
    )
    if (
        is_encoding_active(parsed)
        and not rtsp_running
        and not has_error
        and not timed_out
    ):
        init["summary"] += "; rtsp_server not running (encode stale; start will reconcile)"

    if timed_out and init["readiness"] == "ok":
        init["readiness"] = "query_failed"
        init["summary"] = (
            f"test_encode --show-stream-info did not return stream info within {query_wait:.0f}s."
        )

    if init["readiness"] in ("ok", "no_pipeline"):
        stream_status = "ok"
        script_exit = 0
    elif init["readiness"] == "binary_missing":
        stream_status = "binary_missing"
        script_exit = 127
    else:
        stream_status = "command_failed" if exit_code not in (None, 0) else "ok"
        script_exit = exit_code if exit_code not in (None, 0) else (0 if stream_status == "ok" else 1)

    payload = {
        "action": "show_video_info",
        "stream_status": stream_status,
        "command": command,
        "captured_at": captured_at,
        "exit_code": exit_code,
        "summary_output": summary_output,
        "video_info": parsed,
        "initialization": init,
        "rtsp_running": rtsp_running,
    }
    if stream_status == "command_failed" and exit_code not in (None, 0):
        payload["error"] = f"show-stream-info failed (exit {exit_code})"
        if has_error:
            payload["error"] += "; errors in output"

    write_payload(output, payload)
    print(f"Wrote {output}")
    print(json.dumps(init, indent=2, ensure_ascii=False))
    return script_exit


def run_stop(args: argparse.Namespace, output: Path, captured_at: str) -> int:
    stop_script = Path(args.stop_script)
    argv = build_stop_argv(stop_script)
    command = format_command(argv)
    stream_opts = build_stop_script_options()
    stop_wait = getattr(args, "stop_wait", STOP_WAIT_SECONDS)
    query_wait = getattr(args, "query_wait", QUERY_WAIT_SECONDS)

    if not stop_script.is_file():
        msg = f"{stop_script} not found"
        print(f"error: {msg}", file=sys.stderr)
        init = summarize_stop_from_script(summary_output="", exit_code=127)
        init["readiness"] = "binary_missing"
        init["summary"] = f"{msg}. Ensure cooper-video-stream scripts are installed."
        payload = {
            "action": "stop",
            "stream_status": "binary_missing",
            "command": command,
            "captured_at": captured_at,
            "exit_code": 127,
            "error": msg,
            "summary_output": "",
            "video_info": _empty_video_info(),
            "process_pid": None,
            "stream": stream_opts,
            "initialization": init,
        }
        write_payload(output, payload)
        print(f"Wrote {output}")
        print(json.dumps(init, indent=2, ensure_ascii=False))
        return 127

    pre_video_info, pre_output, query_exit = fetch_stream_video_info(
        args.test_encode, query_wait=query_wait
    )
    state_reliable = (
        query_exit != 127
        and (
            pre_video_info.get("stream_a", {}).get("reported")
            or pre_video_info.get("stream_b", {}).get("reported")
            or (bool(pre_output.strip()) and query_exit in (0, None))
        )
    )
    # Only skip stop when idle is confirmed. Streaming (or unknown) always runs stop_stream.sh.
    if state_reliable and not is_encoding_active(pre_video_info):
        init = summarize_stop_skipped_idle(pre_video_info)
        payload = {
            "action": "stop",
            "stream_status": "ok",
            "command": None,
            "captured_at": captured_at,
            "exit_code": 0,
            "summary_output": pre_output,
            "video_info": pre_video_info,
            "process_pid": None,
            "stream": stream_opts,
            "initialization": init,
            "rtsp_running": is_rtsp_server_running(),
        }
        emit_payload(output, payload, init)
        return 0

    command, exit_code, video_info, summary_output = execute_stop_stream_script(
        stop_script,
        args.test_encode,
        stop_wait=stop_wait,
        query_wait=query_wait,
    )
    if exit_code == 127 and not summary_output:
        msg = "bash not found on PATH"
        print(f"error: {msg}", file=sys.stderr)
        init = summarize_stop_from_script(summary_output="", exit_code=127)
        init["readiness"] = "binary_missing"
        init["summary"] = msg
        payload = {
            "action": "stop",
            "stream_status": "binary_missing",
            "command": command,
            "captured_at": captured_at,
            "exit_code": 127,
            "error": msg,
            "summary_output": "",
            "video_info": _empty_video_info(),
            "process_pid": None,
            "stream": stream_opts,
            "initialization": init,
        }
        write_payload(output, payload)
        print(f"Wrote {output}")
        print(json.dumps(init, indent=2, ensure_ascii=False))
        return 127

    init = summarize_stop_from_script(
        summary_output=summary_output,
        exit_code=exit_code,
        video_info=video_info,
    )

    if init["readiness"] == "stopped":
        stream_status = "ok"
        script_exit = 0
    elif init["readiness"] == "binary_missing":
        stream_status = "binary_missing"
        script_exit = 127
    else:
        stream_status = "command_failed"
        script_exit = exit_code if exit_code not in (None, 0) else 1

    payload = {
        "action": "stop",
        "stream_status": stream_status,
        "command": command,
        "captured_at": captured_at,
        "exit_code": exit_code,
        "summary_output": summary_output,
        "video_info": video_info,
        "process_pid": None,
        "stream": stream_opts,
        "initialization": init,
        "rtsp_running": is_rtsp_server_running(),
    }
    if stream_status == "command_failed":
        payload["error"] = f"Stop command failed (exit {exit_code})"
        if init.get("errors_detected"):
            payload["error"] += "; errors in output"

    write_payload(output, payload)
    print(f"Wrote {output}")
    print(json.dumps(init, indent=2, ensure_ascii=False))
    return script_exit


def run_start(args: argparse.Namespace, output: Path, captured_at: str) -> int:
    load_script = Path(getattr(args, "load_sensor_script", DEFAULT_LOAD_SENSOR_SCRIPT))
    encode_script = Path(getattr(args, "encode_script", DEFAULT_ENCODE_SCRIPT))
    # Legacy override: --start-script still points at the wrapper if callers set it.
    start_script = Path(args.start_script)
    sensor = normalize_sensor(getattr(args, "sensor", None) or None)
    try:
        encode_codec = normalize_encode_codec(getattr(args, "encode_codec", None))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    load_argv = build_load_sensor_argv(load_script, sensor)
    encode_argv = build_encode_argv(encode_script, encode_codec=encode_codec)
    command = f"{format_command(load_argv)} && {format_command(encode_argv)}"
    stream_opts = build_stream_script_options(sensor, encode_codec=encode_codec)
    query_wait = getattr(args, "query_wait", QUERY_WAIT_SECONDS)
    stop_wait = getattr(args, "stop_wait", STOP_WAIT_SECONDS)
    stop_script = Path(args.stop_script)
    sensor_wait = getattr(args, "sensor_load_wait", SENSOR_LOAD_WAIT_SECONDS)

    if not load_script.is_file() or not encode_script.is_file():
        missing = load_script if not load_script.is_file() else encode_script
        # Fall back to legacy monolithic start_stream.sh if split scripts missing.
        if start_script.is_file() and start_script.name == "start_stream.sh":
            load_script = start_script
            encode_script = start_script
            load_argv = build_start_argv(start_script, sensor, encode_codec=encode_codec)
            encode_argv = []
            command = format_command(load_argv)
            stream_opts["script"] = "start_stream.sh"
            stream_opts.pop("load_sensor_script", None)
        else:
            msg = f"{missing} not found"
            print(f"error: {msg}", file=sys.stderr)
            init = summarize_start_from_script(summary_output="", exit_code=127)
            init["readiness"] = "binary_missing"
            init["summary"] = f"{msg}. Ensure cooper-video-stream scripts are installed."
            payload = {
                "action": "start",
                "stream_status": "binary_missing",
                "command": command,
                "captured_at": captured_at,
                "exit_code": 127,
                "error": msg,
                "summary_output": "",
                "video_info": _empty_video_info(),
                "process_pid": None,
                "stream": stream_opts,
                "initialization": init,
            }
            emit_payload(output, payload, init)
            return 127

    pre_video_info, pre_output, query_exit = fetch_stream_video_info(
        args.test_encode, query_wait=query_wait
    )
    if query_exit == 127:
        msg = f"{args.test_encode} not found on PATH"
        print(f"error: {msg}", file=sys.stderr)
        init = summarize_start_from_script(summary_output="", exit_code=127)
        init["readiness"] = "binary_missing"
        init["summary"] = f"{msg}. Install cooper-sdk binaries or pass --test-encode <path>."
        payload = {
            "action": "start",
            "stream_status": "binary_missing",
            "command": command,
            "captured_at": captured_at,
            "exit_code": 127,
            "error": msg,
            "summary_output": pre_output,
            "video_info": _empty_video_info(),
            "process_pid": None,
            "stream": stream_opts,
            "initialization": init,
        }
        emit_payload(output, payload, init)
        return 127

    state_reliable = (
        pre_video_info.get("stream_a", {}).get("reported")
        or pre_video_info.get("stream_b", {}).get("reported")
        or (bool(pre_output.strip()) and query_exit in (0, None))
    )
    rtsp_interfaces = _resolve_rtsp_interfaces(getattr(args, "rtsp_interface", None))
    rtsp_running = is_rtsp_server_running()
    rtsp_reconciled = False
    pre_stop_command: str | None = None
    pre_stop_summary: str | None = None
    pre_stop_exit: int | None = None

    if state_reliable and push_stream_fully_active(pre_video_info, rtsp_running=rtsp_running):
        pre_video_info, rtsp_preview = enrich_active_stream_rtsp(
            pre_video_info, rtsp_interfaces
        )
        init = summarize_start_skipped_active(pre_video_info, rtsp_preview)
        payload = {
            "action": "start",
            "stream_status": "ok",
            "command": None,
            "captured_at": captured_at,
            "exit_code": 0,
            "summary_output": pre_output,
            "video_info": pre_video_info,
            "process_pid": None,
            "stream": stream_opts,
            "initialization": init,
            "rtsp_running": rtsp_running,
        }
        if rtsp_preview:
            payload["rtsp_preview"] = rtsp_preview
        emit_payload(output, payload, init)
        return 0

    if state_reliable and is_encoding_active(pre_video_info) and not rtsp_running:
        if not stop_script.is_file():
            msg = (
                f"{stop_script} not found; encode is streaming but rtsp_server is not running"
            )
            print(f"error: {msg}", file=sys.stderr)
            init = summarize_start_from_script(summary_output=pre_output, exit_code=1)
            init["readiness"] = "command_failed"
            init["summary"] = (
                "Encode is streaming but rtsp_server is not running; "
                f"cannot reconcile without stop script. {msg}."
            )
            init["rtsp_running"] = False
            payload = {
                "action": "start",
                "stream_status": "command_failed",
                "command": command,
                "captured_at": captured_at,
                "exit_code": 1,
                "error": msg,
                "summary_output": pre_output,
                "video_info": pre_video_info,
                "process_pid": None,
                "stream": stream_opts,
                "initialization": init,
                "rtsp_running": False,
            }
            emit_payload(output, payload, init)
            return 1

        pre_stop_command, pre_stop_exit, _, pre_stop_summary = execute_stop_stream_script(
            stop_script,
            args.test_encode,
            stop_wait=stop_wait,
            query_wait=query_wait,
        )
        rtsp_reconciled = True
        pre_output = pre_stop_summary or pre_output
        if pre_stop_exit == 127:
            msg = "bash not found on PATH during RTSP reconcile pre-stop"
            print(f"error: {msg}", file=sys.stderr)
            init = summarize_start_from_script(
                summary_output=pre_stop_summary or "",
                exit_code=127,
                rtsp_reconciled=True,
            )
            init["readiness"] = "binary_missing"
            init["summary"] = (
                "Encode was active but rtsp_server was not running; pre-stop failed. "
                f"{msg}."
            )
            init["rtsp_running"] = False
            payload = {
                "action": "start",
                "stream_status": "binary_missing",
                "command": command,
                "captured_at": captured_at,
                "exit_code": 127,
                "error": msg,
                "summary_output": pre_stop_summary or "",
                "video_info": _empty_video_info(),
                "process_pid": None,
                "stream": stream_opts,
                "initialization": init,
                "rtsp_reconciled": True,
                "pre_stop_command": pre_stop_command,
                "pre_stop_exit_code": pre_stop_exit,
                "rtsp_running": False,
            }
            emit_payload(output, payload, init)
            return 127

        if pre_stop_exit not in (0, None) or ERROR_RE.search(pre_stop_summary or ""):
            msg = (
                f"Encode was active but rtsp_server was not running; "
                f"pre-stop failed (exit {pre_stop_exit})"
            )
            print(f"error: {msg}", file=sys.stderr)
            init = summarize_start_from_script(
                summary_output=pre_stop_summary or "",
                exit_code=pre_stop_exit,
                rtsp_reconciled=True,
            )
            init["readiness"] = "command_failed"
            init["summary"] = msg
            init["rtsp_running"] = False
            payload = {
                "action": "start",
                "stream_status": "command_failed",
                "command": command,
                "captured_at": captured_at,
                "exit_code": pre_stop_exit if pre_stop_exit not in (None, 0) else 1,
                "error": msg,
                "summary_output": pre_stop_summary or "",
                "video_info": _empty_video_info(),
                "process_pid": None,
                "stream": stream_opts,
                "initialization": init,
                "rtsp_reconciled": True,
                "pre_stop_command": pre_stop_command,
                "pre_stop_exit_code": pre_stop_exit,
                "rtsp_running": False,
            }
            emit_payload(output, payload, init)
            return pre_stop_exit if pre_stop_exit not in (None, 0) else 1

    time.sleep(PRE_START_SETTLE_SECONDS)

    scripts_cwd = load_script.parent
    foreground = bool(getattr(args, "foreground", False))
    load_captured = ""
    load_exit: int | None = 0
    load_command = format_command(load_argv)
    encode_captured = ""
    encode_exit: int | None = 0
    encode_command = format_command(encode_argv) if encode_argv else ""

    # --- Phase A: load_sensor (skipped when using legacy monolithic start_stream.sh) ---
    two_phase = bool(encode_argv)
    try:
        if two_phase:
            load_captured, load_exit, load_command = run_captured_script(
                load_argv,
                cwd=scripts_cwd,
                wait_seconds=sensor_wait,
                foreground=foreground,
            )
        else:
            # Legacy: one shot start_stream.sh
            load_captured, load_exit, load_command = run_captured_script(
                load_argv,
                cwd=scripts_cwd,
                wait_seconds=args.startup_wait,
                foreground=foreground,
            )
            encode_captured = load_captured
            encode_exit = load_exit
            encode_command = load_command
            command = load_command
    except (FileNotFoundError, PermissionError, OSError) as exc:
        if isinstance(exc, FileNotFoundError):
            msg = "bash not found on PATH"
            stream_status = "binary_missing"
            script_exit = 127
        else:
            msg = str(exc)
            stream_status = "command_failed"
            script_exit = 1
        print(f"error: {msg}", file=sys.stderr)
        init = summarize_start_from_script(summary_output="", exit_code=script_exit)
        if stream_status == "binary_missing":
            init["readiness"] = "binary_missing"
        else:
            init["readiness"] = "command_failed"
        init["summary"] = msg
        init["phase"] = "load_sensor"
        payload = {
            "action": "start",
            "stream_status": stream_status,
            "command": command,
            "captured_at": captured_at,
            "exit_code": script_exit,
            "error": msg,
            "summary_output": "",
            "video_info": _empty_video_info(),
            "process_pid": None,
            "stream": stream_opts,
            "initialization": init,
        }
        emit_payload(output, payload, init)
        return script_exit

    if two_phase:
        load_summary = (
            extract_failure_tail(load_captured)
            if ERROR_RE.search(load_captured)
            else load_captured.strip()
        )
        load_result, manual_commands = parse_load_sensor_output(load_captured)
        permission_needed = (
            load_exit == LOAD_SENSOR_PERMISSION_EXIT
            or load_result == "permission_required"
        )
        if permission_needed:
            init = summarize_needs_manual_modprobe(
                summary_output=load_summary,
                manual_commands=manual_commands,
                sensor=sensor,
            )
            payload = {
                "action": "start",
                "stream_status": "needs_user_action",
                "command": load_command,
                "captured_at": captured_at,
                "exit_code": LOAD_SENSOR_PERMISSION_EXIT,
                "summary_output": load_summary,
                "video_info": _empty_video_info(),
                "process_pid": None,
                "stream": stream_opts,
                "initialization": init,
                "manual_commands": init["manual_commands"],
                "rtsp_running": is_rtsp_server_running(),
            }
            emit_payload(output, payload, init)
            return NEEDS_USER_ACTION_EXIT

        load_ok = load_exit == 0 and not ERROR_RE.search(load_summary or "")
        if not load_ok:
            init = summarize_start_from_script(
                summary_output=load_summary,
                exit_code=load_exit if load_exit is not None else 1,
            )
            init["phase"] = "load_sensor"
            init["readiness"] = (
                "command_failed" if load_exit not in (0, None) or init.get("errors_detected")
                else "startup_failed"
            )
            if load_exit not in (0, None):
                init["summary"] = f"Sensor load failed (exit {load_exit})."
            payload = {
                "action": "start",
                "stream_status": "command_failed",
                "command": load_command,
                "captured_at": captured_at,
                "exit_code": load_exit if load_exit not in (None, 0) else 1,
                "error": "Sensor load failed",
                "summary_output": load_summary,
                "video_info": _empty_video_info(),
                "process_pid": None,
                "stream": stream_opts,
                "initialization": init,
                "rtsp_running": is_rtsp_server_running(),
            }
            emit_payload(output, payload, init)
            return payload["exit_code"]

        # --- Phase B: start_encode ---
        try:
            encode_captured, encode_exit, encode_command = run_captured_script(
                encode_argv,
                cwd=scripts_cwd,
                wait_seconds=args.startup_wait,
                foreground=foreground,
            )
        except (FileNotFoundError, PermissionError, OSError) as exc:
            msg = "bash not found on PATH" if isinstance(exc, FileNotFoundError) else str(exc)
            script_exit = 127 if isinstance(exc, FileNotFoundError) else 1
            init = summarize_start_from_script(summary_output="", exit_code=script_exit)
            init["phase"] = "start_encode"
            init["readiness"] = (
                "binary_missing" if script_exit == 127 else "command_failed"
            )
            init["summary"] = msg
            payload = {
                "action": "start",
                "stream_status": init["readiness"]
                if init["readiness"] == "binary_missing"
                else "command_failed",
                "command": f"{load_command} && {format_command(encode_argv)}",
                "captured_at": captured_at,
                "exit_code": script_exit,
                "error": msg,
                "summary_output": load_summary,
                "video_info": _empty_video_info(),
                "process_pid": None,
                "stream": stream_opts,
                "initialization": init,
            }
            emit_payload(output, payload, init)
            return script_exit

        command = f"{load_command} && {encode_command}"
        captured = f"{load_captured}\n{encode_captured}".strip()
        exit_code = encode_exit
    else:
        captured = load_captured
        exit_code = load_exit

    summary_output = (
        extract_failure_tail(captured) if ERROR_RE.search(captured) else captured.strip()
    )
    script_ok = exit_code == 0 and not ERROR_RE.search(summary_output or "")
    video_info = _empty_video_info()
    rtsp_preview: dict | None = None
    if script_ok:
        video_info, _, _ = fetch_stream_video_info(args.test_encode)
        video_info, rtsp_preview = enrich_active_stream_rtsp(
            video_info, rtsp_interfaces
        )
    init = summarize_start_from_script(
        summary_output=summary_output,
        exit_code=exit_code,
        video_info=video_info,
        rtsp_preview=rtsp_preview,
        rtsp_reconciled=rtsp_reconciled,
    )

    if init["readiness"] == "streaming":
        stream_status = "ok"
        script_exit = 0
    elif init["readiness"] == "binary_missing":
        stream_status = "binary_missing"
        script_exit = 127
    else:
        stream_status = "command_failed"
        script_exit = exit_code if exit_code not in (None, 0) else 1

    payload = {
        "action": "start",
        "stream_status": stream_status,
        "command": command,
        "captured_at": captured_at,
        "exit_code": exit_code,
        "summary_output": summary_output,
        "video_info": video_info,
        "process_pid": None,
        "stream": stream_opts,
        "initialization": init,
        "rtsp_running": is_rtsp_server_running(),
    }
    if two_phase:
        payload["load_sensor_command"] = load_command
        payload["load_sensor_exit_code"] = load_exit
        payload["encode_command"] = encode_command
        payload["encode_exit_code"] = encode_exit
    if rtsp_reconciled:
        payload["rtsp_reconciled"] = True
        if pre_stop_command:
            payload["pre_stop_command"] = pre_stop_command
        if pre_stop_summary:
            payload["pre_stop_summary_output"] = pre_stop_summary
        if pre_stop_exit is not None:
            payload["pre_stop_exit_code"] = pre_stop_exit
    if rtsp_preview:
        payload["rtsp_preview"] = rtsp_preview
    if stream_status == "command_failed":
        if exit_code not in (None, 0):
            payload["error"] = f"Stream start failed (exit {exit_code})"
        elif init.get("errors_detected"):
            payload["error"] = "ERROR in terminal output"

    emit_payload(output, payload, init)
    return script_exit


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "Start (default): python3 scripts/start_video_stream.py "
            "[--encode-codec {mjpeg,h264}] [--sensor SENSOR_NAME]. "
            "If readiness is needs_manual_modprobe, show manual_commands to the user, "
            "wait for confirmation, then run start again. "
            "Stop: --stop — no extra flags. Query: --show-video-info."
        ),
    )
    parser.add_argument(
        "--encode-codec",
        default=DEFAULT_ENCODE_CODEC,
        choices=VALID_ENCODE_CODECS,
        help=(
            "Encode format for test_encode stream A/B: mjpeg uses -m (default), "
            "h264 uses -h"
        ),
    )
    parser.add_argument(
        "--sensor",
        default=None,
        metavar="SENSOR_NAME",
        help=(
            "Optional kernel module name passed to load_sensor.sh "
            f"(default bring-up: {DEFAULT_SENSOR_MODULE}; "
            f"explicit {DEFAULT_SENSOR_MODULE} uses the same default)"
        ),
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="JSON output path (default: /tmp/cooper-video-stream-<timestamp>.json in UTC+8)",
    )
    parser.add_argument(
        "--start-script",
        type=Path,
        default=DEFAULT_START_SCRIPT,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--load-sensor-script",
        type=Path,
        default=DEFAULT_LOAD_SENSOR_SCRIPT,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--encode-script",
        type=Path,
        default=DEFAULT_ENCODE_SCRIPT,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--stop-script",
        type=Path,
        default=DEFAULT_STOP_SCRIPT,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--startup-wait",
        type=float,
        default=90.0,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--sensor-load-wait",
        type=float,
        default=SENSOR_LOAD_WAIT_SECONDS,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--foreground",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--stop",
        action="store_true",
        help="Stop push stream (scripts/stop_stream.sh; no extra flags)",
    )
    parser.add_argument(
        "--idle",
        action="store_true",
        dest="stop",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--stop-wait",
        type=float,
        default=STOP_WAIT_SECONDS,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--idle-wait",
        type=float,
        dest="stop_wait",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--test-encode",
        default=DEFAULT_TEST_ENCODE,
        help=f"Path to test_encode for --show-video-info (default: {DEFAULT_TEST_ENCODE})",
    )
    parser.add_argument(
        "--query-wait",
        type=float,
        default=QUERY_WAIT_SECONDS,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--show-video-info",
        action="store_true",
        help="Query encode stream state (test_encode --show-stream-info)",
    )
    parser.add_argument(
        "--rtsp-interface",
        action="append",
        dest="rtsp_interface",
        metavar="IFACE",
        help=(
            "Network interface to probe for RTSP host IP (repeatable). "
            f"Default: {', '.join(DEFAULT_RTSP_INTERFACES)}"
        ),
    )
    args = parser.parse_args()
    if args.stop and args.show_video_info:
        parser.error("--stop and --show-video-info are mutually exclusive")

    captured_at_dt = datetime.now(UTC8)
    captured_at = captured_at_dt.isoformat()
    output = args.output or default_output_path(captured_at_dt)

    if args.show_video_info:
        return run_show_video_info(args, output, captured_at)
    if args.stop:
        return run_stop(args, output, captured_at)

    return run_start(args, output, captured_at)


if __name__ == "__main__":
    sys.exit(main())

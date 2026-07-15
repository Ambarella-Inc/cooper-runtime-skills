#!/usr/bin/env python3
"""Run test_encode --show-vsrc-info and save structured JSON."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

UTC8 = timezone(timedelta(hours=8))
from pathlib import Path

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
VIN_CTRL_RE = re.compile(r"^VIN Controller\[(\d+)\]:\s*$")
VSRC_LINE_RE = re.compile(
    r"^\s*vsrc\[(\d+)\]\s*:\s*sensor info\s*:\s*(.+?)\s*\(([^)]+)\)\s*$"
)
STREAM_STATUS_RE = re.compile(r"^\s*stream status:\s*(.+?)\s*$", re.IGNORECASE)


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)
def parse_parenthetical_fields(text: str) -> dict[str, str]:
    """Parse comma-separated ``key: value`` pairs inside vsrc sensor parentheses."""
    fields: dict[str, str] = {}
    for part in text.split(","):
        part = part.strip()
        if not part or ":" not in part:
            continue
        key, _, value = part.partition(":")
        fields[key.strip()] = value.strip()
    return fields


def parse_vsrc_output(text: str) -> dict:
    lines = [ln.rstrip() for ln in strip_ansi(text).splitlines()]
    vin_controllers: list[dict] = []
    current: dict | None = None
    pending_vsrc: dict | None = None

    for line in lines:
        if not line.strip():
            continue
        if line.strip() == "[Vsrc information]:":
            continue

        m_vin = VIN_CTRL_RE.match(line)
        if m_vin:
            if pending_vsrc and current is not None:
                current["vsrcs"].append(pending_vsrc)
                pending_vsrc = None
            if current is not None:
                vin_controllers.append(current)
            current = {"vin_controller_id": int(m_vin.group(1)), "vsrcs": []}
            continue

        m_vsrc = VSRC_LINE_RE.match(line)
        if m_vsrc:
            if pending_vsrc and current is not None:
                current["vsrcs"].append(pending_vsrc)
            attrs = parse_parenthetical_fields(m_vsrc.group(3))
            pending_vsrc = {
                "vsrc_id": int(m_vsrc.group(1)),
                "sensor_name": m_vsrc.group(2).strip(),
                "status": attrs.get("status", ""),
            }
            if attrs:
                pending_vsrc["attributes"] = attrs
            continue

        m_stream = STREAM_STATUS_RE.match(line)
        if m_stream and pending_vsrc is not None:
            pending_vsrc["stream_status"] = m_stream.group(1).strip()
            continue

    if pending_vsrc and current is not None:
        current["vsrcs"].append(pending_vsrc)
    if current is not None:
        vin_controllers.append(current)

    return {"vin_controllers": vin_controllers}


def summarize_initialization(vsrc_info: dict) -> dict:
    """Derive initialization hints from parsed VSRC state."""
    controllers = vsrc_info.get("vin_controllers", [])
    sensors_found = sum(len(c.get("vsrcs", [])) for c in controllers)
    streaming = []
    not_streaming = []
    inactive = []

    for ctrl in controllers:
        for v in ctrl.get("vsrcs", []):
            label = f"vsrc[{v.get('vsrc_id')}] on VIN Controller[{ctrl.get('vin_controller_id')}]"
            status = (v.get("status") or "").lower()
            stream = (v.get("stream_status") or "").lower()
            if status != "active":
                inactive.append(label)
            elif "not streaming" in stream or stream in ("", "unknown"):
                not_streaming.append(label)
            elif "streaming" in stream:
                streaming.append(label)

    if sensors_found == 0:
        readiness = "no_sensor_detected"
        summary = (
            "No VSRC entries found. Check camera wiring, power, and sensor driver "
            "(modprobe <sensor_module> vinc_id=<VIN_ID>) before running test_encode."
        )
    elif inactive:
        readiness = "sensor_inactive"
        summary = (
            f"Sensor(s) reported non-active status: {', '.join(inactive)}. "
            "Verify driver load and I2C/clock/reset in dmesg."
        )
    elif not_streaming and not streaming:
        readiness = "sensor_active_not_streaming"
        summary = (
            "Sensor is active but not streaming. Typical bring-up: "
            "test_aaa_service (if required), then test_encode --resource-cfg <RESOURCE_CFG> "
            "to start the encode/preview pipeline."
        )
    elif streaming:
        readiness = "streaming"
        summary = "At least one VSRC is active and streaming; VIN path appears initialized."
    else:
        readiness = "unknown"
        summary = "Review raw_output and per-vsrc fields."

    return {
        "readiness": readiness,
        "summary": summary,
        "sensors_detected": sensors_found,
        "streaming_vsrcs": streaming,
        "active_not_streaming_vsrcs": not_streaming,
        "inactive_vsrcs": inactive,
        "recommended_steps": [
            "Confirm baseline: dmesg -T | tail -n 200",
            "Load sensor driver: modprobe <sensor_module> vinc_id=<VIN_ID>",
            "Start AAA if platform requires: test_aaa_service",
            "Minimal encode bring-up: test_encode --resource-cfg <RESOURCE_CFG>",
            "Re-run: test_encode --show-vsrc-info to verify stream status",
        ],
    }


def probe_failure_initialization(
    readiness: str,
    summary: str,
    *,
    recommended_steps: list[str] | None = None,
) -> dict:
    return {
        "readiness": readiness,
        "summary": summary,
        "sensors_detected": 0,
        "streaming_vsrcs": [],
        "active_not_streaming_vsrcs": [],
        "inactive_vsrcs": [],
        "recommended_steps": recommended_steps or [],
    }


def write_payload(output: Path, payload: dict) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def default_output_path(at: datetime | None = None) -> Path:
    """Return /tmp/vsrc-info-<timestamp>.json using UTC+8, filesystem-safe."""
    ts = (at or datetime.now(UTC8)).strftime("%Y%m%dT%H%M%S")
    return Path(f"/tmp/vsrc-info-{ts}.json")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="JSON output path (default: /tmp/vsrc-info-<timestamp>.json in UTC+8)",
    )
    parser.add_argument(
        "--test-encode",
        default="test_encode",
        help="Path to test_encode binary (default: test_encode)",
    )
    args = parser.parse_args()
    captured_at_dt = datetime.now(UTC8)
    captured_at = captured_at_dt.isoformat()
    output = args.output or default_output_path(captured_at_dt)
    command = f"{args.test_encode} --show-vsrc-info"
    empty_vsrc: dict = {"vin_controllers": []}

    try:
        proc = subprocess.run(
            [args.test_encode, "--show-vsrc-info"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        msg = f"{args.test_encode} not found on PATH"
        print(f"error: {msg}", file=sys.stderr)
        init = probe_failure_initialization(
            "binary_missing",
            f"{msg}. Install the Ambarella SDK on this device or pass --test-encode <path>.",
            recommended_steps=[
                "Install Ambarella SDK and ensure test_encode is on PATH",
                "Or re-run: python3 scripts/show_vsrc_info.py --test-encode /path/to/test_encode",
            ],
        )
        payload = {
            "probe_status": "binary_missing",
            "command": command,
            "captured_at": captured_at,
            "exit_code": 127,
            "error": msg,
            "raw_output": "",
            "vsrc_information": empty_vsrc,
            "initialization": init,
        }
        write_payload(output, payload)
        print(f"Wrote {output}")
        print(json.dumps(init, indent=2, ensure_ascii=False))
        return 127

    raw = (proc.stdout or "") + (proc.stderr or "")
    clean = strip_ansi(raw)
    parsed = parse_vsrc_output(clean)

    if proc.returncode != 0:
        msg = f"{args.test_encode} exited with code {proc.returncode}"
        print(f"error: {msg}", file=sys.stderr)
        init = probe_failure_initialization(
            "command_failed",
            f"{msg}. See raw_output in JSON for details; do not treat as no_sensor_detected.",
            recommended_steps=[
                "Read raw_output and fix the test_encode failure (permissions, SDK env, device state)",
                "Re-run the probe after test_encode --show-vsrc-info works manually",
            ],
        )
        probe_status = "command_failed"
        script_exit = proc.returncode if proc.returncode != 0 else 1
    else:
        init = summarize_initialization(parsed)
        probe_status = "ok"
        script_exit = 0

    payload = {
        "probe_status": probe_status,
        "command": command,
        "captured_at": captured_at,
        "exit_code": proc.returncode,
        "raw_output": clean.strip(),
        "vsrc_information": parsed,
        "initialization": init,
    }
    if probe_status == "command_failed":
        payload["error"] = f"{args.test_encode} exited with code {proc.returncode}"

    write_payload(output, payload)
    print(f"Wrote {output}")
    print(json.dumps(init, indent=2, ensure_ascii=False))
    return script_exit


if __name__ == "__main__":
    sys.exit(main())

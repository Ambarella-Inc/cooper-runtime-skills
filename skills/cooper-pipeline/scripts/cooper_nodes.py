"""Discover and stop cooper pipeline nodes via pidfiles, proctitle, and /health."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

PIDFILE_DIR = Path("/tmp")
PIDFILE_PREFIX = "cooper-pipeline-"
PROC_TITLE_PREFIX = "cooper-pipeline:"
COMM_PREFIX = "coop:"
PORT_MIN = 9000
PORT_MAX = 9999
HEALTH_HOST = "127.0.0.1"
HEALTH_TIMEOUT = 0.5
_SAFE_NODE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def pidfile_path(node_id: str) -> Path:
    if not _SAFE_NODE_ID_RE.fullmatch(node_id):
        raise ValueError(f"invalid node_id for pidfile: {node_id!r}")
    path = (PIDFILE_DIR / f"{PIDFILE_PREFIX}{node_id}.pid").resolve()
    try:
        path.relative_to(PIDFILE_DIR.resolve())
    except ValueError as exc:
        raise ValueError(f"pidfile path escapes {PIDFILE_DIR}: {node_id!r}") from exc
    return path


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def pid_belongs_to_node(pid: int, node_id: str) -> bool:
    """Refuse kill when pidfile PID is not a cooper-pipeline node with this id."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        parts = [p.decode("utf-8", errors="ignore") for p in raw.split(b"\0") if p]
        text = " ".join(parts)
        if f"{PROC_TITLE_PREFIX}{node_id}" in text:
            return True
        for i, part in enumerate(parts):
            if part in ("--node-id",) and i + 1 < len(parts) and parts[i + 1] == node_id:
                return True
            if part.startswith("--node-id=") and part.split("=", 1)[1] == node_id:
                return True
    except OSError:
        pass
    try:
        comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return comm == f"{COMM_PREFIX}{node_id}"[:15]


def read_pidfile(node_id: str) -> int | None:
    try:
        path = pidfile_path(node_id)
    except ValueError:
        return None
    if not path.is_file():
        return None
    try:
        pid = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    if not pid_alive(pid):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    return pid


def discover_pidfile_nodes() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted(PIDFILE_DIR.glob(f"{PIDFILE_PREFIX}*.pid")):
        node_id = path.name[len(PIDFILE_PREFIX) : -len(".pid")]
        if not _SAFE_NODE_ID_RE.fullmatch(node_id):
            continue
        try:
            pid = int(path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            continue
        if not pid_alive(pid):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        rows.append(
            {
                "id": node_id,
                "pid": pid,
                "source": "pidfile",
                "pidfile": str(path),
            }
        )
    return rows


def discover_proctitle_nodes() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    title_pattern = re.compile(rf"^{re.escape(PROC_TITLE_PREFIX)}(.+)$")
    proc_dir = Path("/proc")
    if not proc_dir.is_dir():
        return rows
    for entry in proc_dir.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        node_id = None
        comm_path = entry / "comm"
        try:
            comm = comm_path.read_text(encoding="utf-8").strip()
        except OSError:
            comm = ""
        if comm.startswith(COMM_PREFIX):
            node_id = comm[len(COMM_PREFIX) :]
        if node_id is None:
            cmdline_path = entry / "cmdline"
            try:
                parts = cmdline_path.read_bytes().split(b"\0")
            except OSError:
                parts = []
            for part in parts[:2]:
                if not part:
                    continue
                try:
                    text = part.decode("utf-8", errors="ignore")
                except Exception:
                    continue
                match = title_pattern.match(text)
                if match:
                    node_id = match.group(1)
                    break
        if not node_id:
            continue
        rows.append(
            {
                "id": node_id,
                "pid": pid,
                "source": "proctitle",
            }
        )
    return rows


def merge_nodes(session_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged = list(session_rows)
    seen = {(r.get("id"), r.get("pid")) for r in merged}
    for row in discover_pidfile_nodes() + discover_proctitle_nodes():
        key = (row.get("id"), row.get("pid"))
        if key in seen:
            continue
        seen.add(key)
        merged.append(
            {
                "id": row["id"],
                "type": None,
                "pid": row["pid"],
                "port": None,
                "url": None,
                "log": row.get("pidfile"),
                "source": row.get("source", "discovered"),
            }
        )
    return merged


def stop_pid(node_id: str, pid: int | None) -> None:
    if not pid:
        print(f"No pid for {node_id}")
        return
    try:
        os.kill(pid, signal.SIGTERM)
        print(f"Stopped {node_id} pid={pid}")
    except ProcessLookupError:
        print(f"Already stopped {node_id} pid={pid}")
    except PermissionError as exc:
        print(f"Cannot stop {node_id} pid={pid}: {exc}")


def remove_pidfile(node_id: str) -> None:
    try:
        pidfile_path(node_id).unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


def stop_by_node_id(node_id: str) -> bool:
    if not _SAFE_NODE_ID_RE.fullmatch(node_id):
        print(f"invalid node_id: {node_id!r}")
        return False
    pid = read_pidfile(node_id)
    if pid is None:
        return False
    if not pid_belongs_to_node(pid, node_id):
        print(
            f"Refusing stop {node_id}: pid {pid} does not match cooper-pipeline identity"
        )
        remove_pidfile(node_id)
        return False
    stop_pid(node_id, pid)
    remove_pidfile(node_id)
    return True


def stop_all_discovered() -> None:
    stop_orphan_nodes()


def _matches_pipeline_prefix(node_id: str, pipeline_id_prefix: str | None) -> bool:
    if pipeline_id_prefix is None:
        return True
    return node_id.startswith(pipeline_id_prefix)


def _list_listening_ports(min_port: int, max_port: int) -> list[int]:
    ports: set[int] = set()
    try:
        out = subprocess.check_output(
            ["ss", "-H", "-ltn"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 4:
                continue
            local = parts[3]
            if local.startswith("*:"):
                port_str = local[2:]
            elif ":" in local:
                port_str = local.rsplit(":", 1)[1]
            else:
                continue
            try:
                port = int(port_str)
            except ValueError:
                continue
            if min_port <= port <= max_port:
                ports.add(port)
    except (FileNotFoundError, subprocess.CalledProcessError, OSError):
        for fname in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                lines = Path(fname).read_text(encoding="utf-8").splitlines()[1:]
            except OSError:
                continue
            for line in lines:
                parts = line.split()
                if len(parts) < 4:
                    continue
                if parts[3] != "0A":
                    continue
                local = parts[1]
                if ":" not in local:
                    continue
                try:
                    port = int(local.split(":")[1], 16)
                except ValueError:
                    continue
                if min_port <= port <= max_port:
                    ports.add(port)
    return sorted(ports)


def _fetch_cooper_health(port: int) -> dict[str, Any] | None:
    url = f"http://{HEALTH_HOST}:{port}/health"
    try:
        with urllib.request.urlopen(url, timeout=HEALTH_TIMEOUT) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    if data.get("status") != "ok":
        return None
    node_id = data.get("node_id")
    if not node_id or not isinstance(node_id, str):
        return None
    return {
        "node_id": node_id,
        "port": port,
        "url": f"http://{HEALTH_HOST}:{port}",
    }


def _pid_listening_on_port(port: int) -> int | None:
    try:
        out = subprocess.check_output(
            ["ss", "-H", "-ltnp", f"sport = :{port}"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (FileNotFoundError, subprocess.CalledProcessError, OSError):
        return None
    match = re.search(r"pid=(\d+)", out)
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def discover_port_nodes() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for port in _list_listening_ports(PORT_MIN, PORT_MAX):
        health = _fetch_cooper_health(port)
        if health is None:
            continue
        rows.append(
            {
                "id": health["node_id"],
                "pid": _pid_listening_on_port(port),
                "port": port,
                "url": health["url"],
                "source": "port",
            }
        )
    return rows


def _merge_orphan_row(
    by_pid: dict[int, dict[str, Any]],
    no_pid: dict[tuple[int | None, str], dict[str, Any]],
    row: dict[str, Any],
    *,
    pipeline_id_prefix: str | None,
) -> None:
    node_id = row.get("id")
    if not node_id or not _matches_pipeline_prefix(node_id, pipeline_id_prefix):
        return
    pid = row.get("pid")
    if pid:
        existing = by_pid.get(pid)
        if existing:
            for key in ("port", "url", "pidfile"):
                if row.get(key) and not existing.get(key):
                    existing[key] = row[key]
            src = existing.get("source", "")
            new_src = row.get("source", "")
            if new_src and new_src not in src.split("+"):
                existing["source"] = f"{src}+{new_src}" if src else new_src
        else:
            by_pid[pid] = dict(row)
        return
    key = (row.get("port"), node_id)
    if key not in no_pid:
        no_pid[key] = dict(row)


def discover_all_orphan_nodes(
    pipeline_id_prefix: str | None = None,
) -> list[dict[str, Any]]:
    by_pid: dict[int, dict[str, Any]] = {}
    no_pid: dict[tuple[int | None, str], dict[str, Any]] = {}

    for row in discover_pidfile_nodes():
        _merge_orphan_row(
            by_pid,
            no_pid,
            {
                "id": row["id"],
                "pid": row["pid"],
                "port": None,
                "url": None,
                "source": "pidfile",
                "pidfile": row.get("pidfile"),
            },
            pipeline_id_prefix=pipeline_id_prefix,
        )
    for row in discover_proctitle_nodes():
        _merge_orphan_row(
            by_pid,
            no_pid,
            {
                "id": row["id"],
                "pid": row["pid"],
                "port": None,
                "url": None,
                "source": "proctitle",
            },
            pipeline_id_prefix=pipeline_id_prefix,
        )
    for row in discover_port_nodes():
        _merge_orphan_row(by_pid, no_pid, row, pipeline_id_prefix=pipeline_id_prefix)

    rows = list(by_pid.values()) + list(no_pid.values())
    rows.sort(key=lambda r: (r.get("id") or "", r.get("port") or 0))
    return rows


def stop_orphan_nodes(
    pipeline_id_prefix: str | None = None,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    rows = discover_all_orphan_nodes(pipeline_id_prefix)
    stopped: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    seen_pids: set[int] = set()

    for row in rows:
        node_id = row["id"]
        pid = row.get("pid")
        if not pid:
            skipped.append(row)
            continue
        if pid in seen_pids:
            continue
        seen_pids.add(pid)
        if dry_run:
            stopped.append(row)
            continue
        if not pid_belongs_to_node(pid, node_id):
            print(
                f"Refusing stop {node_id}: pid {pid} does not match cooper-pipeline identity"
            )
            remove_pidfile(node_id)
            skipped.append(row)
            continue
        stop_pid(node_id, pid)
        remove_pidfile(node_id)
        stopped.append(row)

    return {"stopped": stopped, "skipped": skipped, "count": len(stopped)}

"""Process title and pidfile for cooper pipeline nodes."""
from __future__ import annotations

import atexit
import os
import re

PROC_TITLE_PREFIX = "cooper-pipeline:"
PIDFILE_DIR = "/tmp"
_SAFE_NODE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def pidfile_path(node_id: str) -> str:
    if not _SAFE_NODE_ID_RE.fullmatch(node_id):
        raise ValueError(f"invalid node_id: {node_id!r}")
    path = os.path.realpath(os.path.join(PIDFILE_DIR, f"cooper-pipeline-{node_id}.pid"))
    if not path.startswith(os.path.realpath(PIDFILE_DIR) + os.sep):
        raise ValueError(f"pidfile path escapes {PIDFILE_DIR}: {node_id!r}")
    return path


def install_node_identity(node_id: str) -> None:
    title = f"{PROC_TITLE_PREFIX}{node_id}"
    try:
        import setproctitle

        setproctitle.setproctitle(title)
    except ImportError:
        pass

    path = pidfile_path(node_id)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(str(os.getpid()))
    atexit.register(_remove_pidfile, path)


def _remove_pidfile(path: str) -> None:
    try:
        with open(path, encoding="utf-8") as handle:
            if handle.read().strip() == str(os.getpid()):
                os.remove(path)
    except OSError:
        pass

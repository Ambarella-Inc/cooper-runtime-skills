"""Process title and pidfile for cooper pipeline nodes."""
from __future__ import annotations

import atexit
import os

PROC_TITLE_PREFIX = "cooper-pipeline:"
PIDFILE_DIR = "/tmp"


def pidfile_path(node_id: str) -> str:
    return os.path.join(PIDFILE_DIR, f"cooper-pipeline-{node_id}.pid")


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

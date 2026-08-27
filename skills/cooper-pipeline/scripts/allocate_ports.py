#!/usr/bin/env python3
"""Assign listen ports 9000-9999 from pipeline.state.json; write deploy.env JSON."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from pipeline_lib import allocate_ports, load_state, STATE_FILENAME  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Allocate REST ports for pipeline state")
    parser.add_argument(
        "--state",
        required=True,
        help=f"Path to {STATE_FILENAME}",
    )
    parser.add_argument(
        "--output",
        help="Output deploy.env JSON (default: next to state file)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for URL generation")
    args = parser.parse_args()

    st_path = Path(args.state).expanduser().resolve()
    state = load_state(st_path)
    deploy = allocate_ports(state, host=args.host)
    out = Path(args.output) if args.output else st_path.parent / "deploy.env"
    out = out.expanduser().resolve()
    out.write_text(
        __import__("json").dumps(
            {k: v for k, v in deploy.items() if not str(k).startswith("_")}, indent=2
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {out}")
    for nid, url in (deploy.get("urls") or {}).items():
        print(f"  {nid}: {url}")


if __name__ == "__main__":
    main()

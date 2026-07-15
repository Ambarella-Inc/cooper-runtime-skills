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
        help=f"Path to {STATE_FILENAME}",
    )
    parser.add_argument("--manifest", help=argparse.SUPPRESS)
    parser.add_argument(
        "--output",
        help="Output deploy.env JSON (default: next to state file)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for URL generation")
    args = parser.parse_args()

    if args.manifest:
        raise SystemExit(
            "Manifest-based deploy is removed. Use init_pipeline.sh + deploy_pipeline.sh "
            f"with --state {STATE_FILENAME} instead."
        )

    if not args.state:
        parser.error("--state is required")

    st_path = Path(args.state).expanduser().resolve()
    state = load_state(st_path)
    deploy = allocate_ports(state, host=args.host)
    out = Path(args.output) if args.output else st_path.parent / "deploy.env"
    out.write_text(
        __import__("json").dumps(deploy, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {out}")
    for nid, url in deploy["urls"].items():
        print(f"  {nid}: {url}")


if __name__ == "__main__":
    main()

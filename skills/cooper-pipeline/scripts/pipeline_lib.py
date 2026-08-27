#!/usr/bin/env python3
"""Cooper pipeline runtime: recipes, init, build, deploy, port allocation, start."""
from __future__ import annotations

import hashlib
import argparse
import importlib.util
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore

import node_reuse

PORT_MIN = 9000
PORT_MAX = 9999
SERVER_TYPES = {
    "image_publisher",
    "inference_first",
    "inference_next",
    "display",
}
STATE_FILENAME = "pipeline.state.json"
DEPLOY_FILENAME = "deploy.env"
REGISTRY_FILENAME = "pipelines.json"
SESSION_FILENAME = ".session.json"
LOGS_DIRNAME = "logs"
DEFAULT_RTSP_PORT = 554
RTSP_URL_KEYS = ("localhost", "end0", "enP1p1s0")
WORKSPACE_DIR_FILENAME = ".workspace_dir"
DEFAULT_WORKSPACE_DIR = Path.home() / "cooper_pipelines"
IMAGE_PUBLISHER_ENTRY = "python3 main.py"
_WORKSPACE_ARTIFACT_DIRS = frozenset(
    {"install", "build", "params", "__pycache__", ".git", ".pip_stamp"}
)


def _scaffold_copy_ignore(_dir: str, names: list[str]) -> set[str]:
    return {name for name in names if name in _WORKSPACE_ARTIFACT_DIRS}


@dataclass(frozen=True)
class PipelinePaths:
    workspace_dir: Path
    pipeline_id: str
    pipeline_root: Path
    state_path: Path
    deploy_path: Path
    session_path: Path
    log_dir: Path
    registry_path: Path


def skill_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    check: bool = True,
    capture: bool = False,
) -> subprocess.CompletedProcess[str]:
    argv = list(cmd)
    if argv and argv[0].endswith(".sh"):
        argv = ["bash", *argv]
    return subprocess.run(
        argv,
        cwd=str(cwd) if cwd else None,
        check=check,
        text=True,
        capture_output=capture,
    )


def resolve_video_stream_json(cli_path: str | None) -> Path | None:
    raw = (cli_path or "").strip()
    if not raw:
        return None
    return Path(raw).expanduser().resolve()


def resolve_model_garden_paths(
    cli_dir: str | None,
    cli_local_json: str | None,
) -> tuple[Path | None, Path | None]:
    dir_raw = (cli_dir or "").strip()
    output_dir = Path(dir_raw).expanduser().resolve() if dir_raw else None
    local_raw = (cli_local_json or "").strip()
    local_json = Path(local_raw).expanduser().resolve() if local_raw else None
    return output_dir, local_json


def add_image_publisher_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--image-publisher-url",
        default=None,
        metavar="URL",
        help=(
            "Force-reuse this image publisher base URL for recipe image_pub "
            "(escape hatch; skips NodeKey digest match)"
        ),
    )
    parser.add_argument(
        "--no-reuse",
        action="store_true",
        help="Force Start for every node (disable topology reuse / viewer skip)",
    )


def add_deploy_input_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--video-stream-json",
        default=None,
        help="cooper-video-stream JSON path (stdout Wrote …)",
    )
    parser.add_argument(
        "--model-garden-dir",
        default=None,
        help="model-garden output_dir root (absolute path from prerequisite sync)",
    )
    parser.add_argument(
        "--model-garden-local-json",
        default=None,
        help="Override model-garden local.json (default: {output_dir}/local.json)",
    )


def _rewrite_rtsp_host(url: str, rtsp_host: str) -> str:
    if rtsp_host == "127.0.0.1" and "localhost" in url:
        return url.replace("localhost", "127.0.0.1")
    if rtsp_host == "localhost" and "127.0.0.1" in url:
        return url.replace("127.0.0.1", "localhost")
    m = re.match(r"^(rtsp://)([^:/]+)(:\d+)?(/.*)?$", url)
    if not m:
        return url
    port = m.group(3) or f":{DEFAULT_RTSP_PORT}"
    path = m.group(4) or ""
    return f"{m.group(1)}{rtsp_host}{port}{path}"


def _pick_rtsp_url(urls: dict[str, Any]) -> str | None:
    for key in RTSP_URL_KEYS:
        raw = urls.get(key)
        if raw:
            return str(raw)
    return None


def _url_from_preview_entry(entry: dict[str, Any], rtsp_host: str) -> str | None:
    url = _pick_rtsp_url(entry.get("urls") or {})
    if url:
        return _rewrite_rtsp_host(url, rtsp_host)
    return None


def _is_inference_preview_entry(entry: dict[str, Any]) -> bool:
    """True when entry is the inference RTSP path (role-first; legacy B/stream2)."""
    if entry.get("role") == "inference":
        return True
    return entry.get("stream") == "B" or entry.get("path") == "/stream2"


def _inference_stream_from_video_info(
    video_info: dict[str, Any],
) -> dict[str, Any] | None:
    """Prefer stream_* with role inference; fall back to stream_b."""
    for key in ("stream_a", "stream_b"):
        entry = video_info.get(key)
        if isinstance(entry, dict) and entry.get("role") == "inference":
            return entry
    stream_b = video_info.get("stream_b")
    return stream_b if isinstance(stream_b, dict) else None


def _rtsp_from_stream_entry(
    entry: dict[str, Any], *, rtsp_host: str
) -> str | None:
    url = _pick_rtsp_url(entry.get("urls") or {})
    if url:
        return _rewrite_rtsp_host(url, rtsp_host)
    if not entry.get("streaming"):
        return None
    path = entry.get("path") or "/stream2"
    if not str(path).startswith("/"):
        path = f"/{path}"
    return f"rtsp://{rtsp_host}:{DEFAULT_RTSP_PORT}{path}"


def _derive_rtsp_from_video_info(
    video_info: dict[str, Any], *, rtsp_host: str
) -> str:
    """Legacy fallback: synthesize RTSP from preview_streams (no analysis_canvases)."""
    previews = video_info.get("preview_streams") or []
    if not previews:
        raise SystemExit("video_stream JSON: preview_streams empty")

    chosen: dict[str, Any] | None = None
    for ps in previews:
        if ps.get("role") == "inference":
            chosen = ps
            break
    if chosen is None:
        for ps in previews:
            if ps.get("id") == 2:
                chosen = ps
                break
    if chosen is None:
        chosen = previews[-1]

    stream_id = chosen.get("id")
    if stream_id is None:
        stream_id = chosen.get("index", 0)
        if isinstance(stream_id, int):
            stream_id = stream_id + 1
    return f"rtsp://{rtsp_host}:{DEFAULT_RTSP_PORT}/stream{stream_id}"


def rtsp_from_video_stream_json(path: Path, *, rtsp_host: str = "127.0.0.1") -> str:
    """Derive inference RTSP URL from cooper-video-stream JSON (see deploy-input-contracts.md)."""
    if not path.is_file():
        raise SystemExit(f"video_stream_json not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit(f"Invalid video_stream JSON (object expected): {path}")

    preview = data.get("rtsp_preview") or {}
    init_block = data.get("initialization") or {}
    if not preview:
        preview = init_block.get("rtsp_preview") or {}

    streams = preview.get("streams") or []
    if streams:
        for entry in streams:
            if _is_inference_preview_entry(entry):
                url = _url_from_preview_entry(entry, rtsp_host)
                if url:
                    return url
        for entry in streams:
            url = _url_from_preview_entry(entry, rtsp_host)
            if url:
                return url

    video_info = data.get("video_info") or {}
    if video_info.get("stream_active"):
        infer = _inference_stream_from_video_info(video_info)
        if infer:
            url = _rtsp_from_stream_entry(infer, rtsp_host=rtsp_host)
            if url:
                return url
        if video_info.get("preview_streams"):
            return _derive_rtsp_from_video_info(video_info, rtsp_host=rtsp_host)

    readiness = init_block.get("readiness")
    raise SystemExit(
        f"video_stream JSON at {path} has no usable RTSP fields "
        f"(action={data.get('action')!r}, readiness={readiness!r}). "
        "Agent: run cooper-video-stream query/start and pass --video-stream-json "
        "(stdout Wrote path) — see references/deploy-input-contracts.md"
    )


def _model_garden_catalog_name(short_or_full: str) -> str:
    if short_or_full.startswith("Ambarella/"):
        return short_or_full
    return f"Ambarella/{short_or_full}"


def _chipset_bin_prefix() -> str | None:
    arch = os.environ.get("AMBARELLA_ARCH", "").strip()
    if not arch:
        return None
    return arch.replace("_", "-") + "_"


def _pick_garden_bin(relative_path: str, output_dir: Path) -> Path:
    rel = Path(relative_path)
    if rel.is_absolute():
        path = rel
    else:
        path = (output_dir / rel).resolve()
    if not path.is_file():
        raise SystemExit(f"Model garden bin not found: {path}")
    return path


def _select_garden_file_entry(
    files: list[Any], *, output_dir: Path
) -> Path:
    if not files:
        raise SystemExit("Model garden entry has no files[]")

    prefix = _chipset_bin_prefix()
    rel_paths: list[str] = []
    for item in files:
        if isinstance(item, dict) and item.get("path"):
            rel_paths.append(str(item["path"]))
        elif isinstance(item, str):
            rel_paths.append(item)
    if not rel_paths:
        raise SystemExit("Model garden files[] has no path fields")

    candidates = rel_paths
    if prefix:
        prefixed = [p for p in rel_paths if Path(p).name.startswith(prefix)]
        if prefixed:
            candidates = prefixed

    optimized = [p for p in candidates if "amba_optimized" in Path(p).name]
    chosen = optimized[0] if optimized else candidates[0]
    return _pick_garden_bin(chosen, output_dir)


def resolve_models_from_garden(
    recipe: dict[str, Any],
    *,
    output_dir: Path,
    local_json: Path | None = None,
    keys: list[str] | None = None,
) -> dict[str, str]:
    if not output_dir.is_dir():
        raise SystemExit(f"model-garden output_dir not found: {output_dir}")

    local_file = local_json if local_json else output_dir / "local.json"
    if not local_file.is_file():
        raise SystemExit(f"model-garden local JSON not found: {local_file}")

    catalog = json.loads(local_file.read_text(encoding="utf-8"))
    if not isinstance(catalog, dict):
        raise SystemExit(f"Invalid local.json (object expected): {local_file}")

    resolved: dict[str, str] = {}
    for key, spec in (recipe.get("models") or {}).items():
        if keys is not None and key not in keys:
            continue
        model_name = spec.get("model_name") if isinstance(spec, dict) else spec
        if not model_name:
            raise SystemExit(f"Recipe models.{key} missing model_name")
        entry = catalog.get(_model_garden_catalog_name(str(model_name)))
        if not entry or not isinstance(entry, dict):
            raise SystemExit(
                f"Model {_model_garden_catalog_name(str(model_name))!r} not in {local_file}"
            )
        files = entry.get("files") or []
        resolved[key] = str(_select_garden_file_entry(files, output_dir=output_dir))
    return resolved


def resolve_rtsp_url(
    *,
    cli_url: str | None,
    video_stream_json: str | None = None,
    state: dict[str, Any] | None = None,
    recipe_name: str | None = None,
    rtsp_host: str = "127.0.0.1",
) -> str:
    if cli_url:
        return cli_url.strip()
    vs_path = resolve_video_stream_json(video_stream_json)
    if vs_path:
        return rtsp_from_video_stream_json(vs_path, rtsp_host=rtsp_host)
    if state and recipe_name and state.get("recipe") == recipe_name:
        cached = state.get("rtsp_url")
        if cached:
            return str(cached).strip()
    raise SystemExit(
        "RTSP URL required: pass --rtsp-url, pass --video-stream-json "
        "(cooper-video-stream Wrote path), or reuse pipeline.state.json rtsp_url "
        "for the same recipe. Agent: run cooper-video-stream each deploy — see "
        "references/deploy-input-contracts.md"
    )


def resolve_models(
    recipe: dict[str, Any],
    overrides: dict[str, str | None],
    *,
    model_garden_dir: str | None = None,
    model_garden_local_json: str | None = None,
) -> dict[str, str]:
    models_spec = recipe.get("models") or {}
    if not models_spec:
        return {}

    resolved: dict[str, str] = {}
    missing: list[str] = []
    for key in models_spec:
        path_raw = overrides.get(key)
        if not path_raw:
            missing.append(key)
            continue
        path = Path(str(path_raw)).expanduser().resolve()
        if not path.is_file():
            raise SystemExit(f"Model not found for {key}: {path}")
        resolved[key] = str(path)

    if not missing:
        return resolved

    garden_dir, garden_local = resolve_model_garden_paths(
        model_garden_dir, model_garden_local_json
    )
    if garden_dir:
        garden_paths = resolve_models_from_garden(
            recipe,
            output_dir=garden_dir,
            local_json=garden_local,
            keys=missing,
        )
        for key in missing:
            if key in garden_paths:
                resolved[key] = garden_paths[key]
        missing = [k for k in missing if k not in resolved]

    if missing:
        raise SystemExit(
            f"Missing model paths for recipe keys: {', '.join(missing)}. "
            "Pass --yolox-model / --rtmpose-model or --model-garden-dir — "
            "see references/deploy-input-contracts.md"
        )
    return resolved


def require_ambarella_arch_env() -> str:
    arch = os.environ.get("AMBARELLA_ARCH", "").strip()
    if not arch:
        raise SystemExit(
            "AMBARELLA_ARCH is not set. Export via cooper-system "
            "(eval cooper_env.sh --export) before build — see SKILL.md Prerequisites."
        )
    return arch


def load_recipe(name: str) -> dict[str, Any]:
    if yaml is None:
        raise SystemExit("PyYAML required: pip install pyyaml")
    path = skill_dir() / "assets" / "recipes" / f"{name}.yaml"
    if not path.is_file():
        raise SystemExit(f"Unknown recipe {name!r}: {path} not found")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data.get("nodes"):
        raise SystemExit(f"Invalid recipe (need nodes[]): {path}")
    return data


def recipes_dir() -> Path:
    return skill_dir() / "assets" / "recipes"


def list_recipe_paths() -> list[Path]:
    root = recipes_dir()
    if not root.is_dir():
        return []
    return sorted(root.glob("*.yaml"))


def summarize_recipe(data: dict[str, Any], path: Path) -> dict[str, Any]:
    nodes = data.get("nodes") or []
    inference = [
        n for n in nodes if n.get("type") in ("inference_first", "inference_next")
    ]
    inference_scaffolds = [str(n.get("scaffold") or "") for n in inference]
    return {
        "id": data.get("id") or path.stem,
        "description": data.get("description") or "",
        "node_count": len(nodes),
        "nodes": " + ".join(str(n.get("id", "?")) for n in nodes),
        "inference_chain": " → ".join(str(n.get("id", "?")) for n in inference) or "-",
        "inference_scaffolds": inference_scaffolds,
        "models": sorted((data.get("models") or {}).keys()),
        "file": str(path.name),
    }


def recipe_coverage(rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Which recipes cover which via inference-scaffold prefix (NodeKey reuse fold)."""
    rows = list(rows if rows is not None else load_all_recipes())
    by_id = {r["id"]: r for r in rows}
    covered_by: dict[str, list[str]] = {r["id"]: [] for r in rows}
    covers: dict[str, list[str]] = {r["id"]: [] for r in rows}

    for short in rows:
        s_chain = short.get("inference_scaffolds") or []
        if not s_chain:
            continue
        for long in rows:
            if long["id"] == short["id"]:
                continue
            l_chain = long.get("inference_scaffolds") or []
            if len(l_chain) <= len(s_chain):
                continue
            if l_chain[: len(s_chain)] == s_chain:
                covered_by[short["id"]].append(long["id"])
                covers[long["id"]].append(short["id"])

    for rid in covered_by:
        covered_by[rid] = sorted(covered_by[rid])
        covers[rid] = sorted(covers[rid])

    # Minimal set to deploy for "all pipelines": recipes not covered by a longer one.
    deploy_all = sorted(
        rid for rid, parents in covered_by.items() if not parents and rid in by_id
    )
    subsumed = sorted(rid for rid, parents in covered_by.items() if parents)

    return {
        "covers": covers,
        "covered_by": covered_by,
        "deploy_all_recommended": deploy_all,
        "subsumed_by_longer": subsumed,
    }


def load_all_recipes() -> list[dict[str, Any]]:
    if yaml is None:
        raise SystemExit("PyYAML required: pip install pyyaml")
    rows: list[dict[str, Any]] = []
    for path in list_recipe_paths():
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("nodes"):
            raise SystemExit(f"Invalid recipe (need nodes[]): {path}")
        rows.append(summarize_recipe(data, path))
    return rows


def state_path(pipeline_root: Path) -> Path:
    return pipeline_root / STATE_FILENAME


def node_dir(node: dict[str, Any]) -> str:
    path = node.get("node_dir")
    if not path:
        raise SystemExit(f"Node {node.get('id')!r} missing node_dir in pipeline state")
    return str(path)


def persisted_workspace_path() -> Path | None:
    dot = skill_dir() / WORKSPACE_DIR_FILENAME
    if not dot.is_file():
        return None
    line = dot.read_text(encoding="utf-8").strip()
    if not line:
        return None
    return Path(line).expanduser().resolve()


def persist_workspace_dir(workspace: Path) -> None:
    path = workspace.expanduser().resolve()
    (skill_dir() / WORKSPACE_DIR_FILENAME).write_text(f"{path}\n", encoding="utf-8")


def add_workspace_dir_args(parser: argparse.ArgumentParser, *, required: bool = False) -> None:
    parser.add_argument(
        "--workspace-dir",
        default=None,
        help=(
            "Pipeline workspace root "
            f"(else read {WORKSPACE_DIR_FILENAME} under the cooper-pipeline skill dir)"
        ),
    )
    parser.set_defaults(_workspace_dir_required=required)


def workspace_from_args(args: argparse.Namespace) -> Path | None:
    raw = getattr(args, "workspace_dir", None)
    if raw:
        return Path(raw).expanduser().resolve()
    return persisted_workspace_path()


def require_workspace_from_args(args: argparse.Namespace) -> Path:
    workspace = workspace_from_args(args)
    if workspace is None:
        dot = skill_dir() / WORKSPACE_DIR_FILENAME
        raise SystemExit(
            "--workspace-dir is required when "
            f"{dot} is missing; suggested default: {DEFAULT_WORKSPACE_DIR}"
        )
    return workspace


def ensure_workspace_required(args: argparse.Namespace) -> None:
    if getattr(args, "_workspace_dir_required", False) and workspace_from_args(args) is None:
        raise SystemExit("--workspace-dir is required")


_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def validate_safe_id(value: str, *, kind: str) -> str:
    value = str(value).strip()
    if not value or not _SAFE_ID_RE.fullmatch(value):
        raise SystemExit(
            f"invalid {kind}: {value!r} (expected [A-Za-z0-9][A-Za-z0-9._-]*)"
        )
    return value


def require_pipeline_id(args: argparse.Namespace) -> str:
    pid = getattr(args, "pipeline_id", None)
    if not pid or not str(pid).strip():
        raise SystemExit("--pipeline-id is required")
    return validate_safe_id(str(pid), kind="pipeline_id")


def resolve_pipeline_paths(workspace: Path, pipeline_id: str) -> PipelinePaths:
    workspace = workspace.expanduser().resolve()
    pipeline_id = validate_safe_id(pipeline_id, kind="pipeline_id")
    pipeline_root = (workspace / pipeline_id).resolve()
    try:
        pipeline_root.relative_to(workspace)
    except ValueError as exc:
        raise SystemExit(
            f"pipeline_id escapes workspace: {pipeline_id!r} -> {pipeline_root}"
        ) from exc
    return PipelinePaths(
        workspace_dir=workspace,
        pipeline_id=pipeline_id,
        pipeline_root=pipeline_root,
        state_path=pipeline_root / STATE_FILENAME,
        deploy_path=pipeline_root / DEPLOY_FILENAME,
        session_path=pipeline_root / SESSION_FILENAME,
        log_dir=pipeline_root / LOGS_DIRNAME,
        registry_path=workspace / REGISTRY_FILENAME,
    )


def paths_from_state(st_path: Path, state: dict[str, Any]) -> PipelinePaths:
    pipeline_id = state.get("pipeline_id")
    if not pipeline_id and st_path.name == STATE_FILENAME:
        pipeline_id = st_path.parent.name
    if not pipeline_id:
        raise SystemExit(f"State missing pipeline_id: {st_path}")
    workspace_raw = state.get("workspace_dir")
    if workspace_raw:
        workspace = Path(workspace_raw).expanduser().resolve()
    elif st_path.name == STATE_FILENAME:
        workspace = st_path.parent.parent.expanduser().resolve()
    else:
        workspace = st_path.parent.expanduser().resolve()
    return resolve_pipeline_paths(workspace, str(pipeline_id))


def runtime_node_id(paths: PipelinePaths, logical_id: str) -> str:
    logical_id = validate_safe_id(logical_id, kind="node_id")
    return f"{paths.pipeline_id}_{logical_id}"


def resolve_stop_node_id(paths: PipelinePaths, node_id: str) -> str:
    node_id = validate_safe_id(node_id, kind="node_id")
    prefix = f"{paths.pipeline_id}_"
    if node_id.startswith(prefix):
        return node_id
    return runtime_node_id(paths, node_id)


def _image_publisher_cmd(
    *,
    rtsp_url: str,
    port: int,
    cfg: dict[str, Any],
    node_id: str,
    entry: str | None = None,
) -> list[str]:
    cmd = (entry or IMAGE_PUBLISHER_ENTRY).split()
    cmd += [
        "--rtsp-url",
        rtsp_url,
        "--listen-port",
        str(port),
        "--node-id",
        node_id,
    ]
    if "buffer_frames" in cfg:
        cmd += ["--buffer-frames", str(cfg["buffer_frames"])]
    if cfg.get("publish_every_n") is not None:
        cmd += ["--publish-every-n", str(cfg["publish_every_n"])]
    return cmd


def load_registry(workspace: Path) -> dict[str, Any]:
    path = workspace.expanduser().resolve() / REGISTRY_FILENAME
    if not path.is_file():
        return {"version": 1, "pipelines": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {"version": 1, "pipelines": {}}
    data.setdefault("version", 1)
    data.setdefault("pipelines", {})
    return data


def write_registry(workspace: Path, data: dict[str, Any]) -> None:
    path = workspace.expanduser().resolve() / REGISTRY_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def register_pipeline(paths: PipelinePaths, recipe: str) -> None:
    reg = load_registry(paths.workspace_dir)
    reg["pipelines"][paths.pipeline_id] = {
        "recipe": recipe,
        "state": str(paths.state_path),
        "deploy_env": str(paths.deploy_path),
        "session": str(paths.session_path),
        "pipeline_root": str(paths.pipeline_root),
    }
    write_registry(paths.workspace_dir, reg)


def list_pipeline_ids(workspace: Path) -> list[str]:
    workspace = workspace.expanduser().resolve()
    ids: set[str] = set()
    reg = load_registry(workspace)
    ids.update(reg.get("pipelines") or {})
    for child in workspace.iterdir():
        if not child.is_dir():
            continue
        if (child / STATE_FILENAME).is_file():
            ids.add(child.name)
    return sorted(ids)


def _port_from_http_url(url: str) -> int | None:
    try:
        port = urlparse(str(url).rstrip("/")).port
    except ValueError:
        return None
    return int(port) if port is not None else None


def _live_provider_ports(workspace: Path) -> set[int]:
    """Ports currently tracked as live providers in node_index.json."""
    ports: set[int] = set()
    idx = node_reuse.load_node_index(workspace)
    for entry in (idx.get("providers") or {}).values():
        port = _port_from_http_url(str(entry.get("url") or ""))
        if port is not None:
            ports.add(port)
    return ports


def _write_deploy_env(path: Path, deploy: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(
            {k: v for k, v in deploy.items() if not k.startswith("_")},
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def sync_deploy_env_ports_after_stop(paths: PipelinePaths) -> None:
    """Rewrite deploy.env ports/urls/reuse_plan after stop.

    After stop, release port reservations for killed nodes. Keep entries for
    providers this pipeline still owns in node_index (refcount keep) and for
    remaining session **start** nodes (partial stop). Clear or filter
    ``reuse_plan`` so it does not describe dead reuse bindings.
    """
    if not paths.deploy_path.is_file():
        return
    try:
        deploy = json.loads(paths.deploy_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return

    old_ports = dict(deploy.get("ports") or {})
    old_urls = dict(deploy.get("urls") or {})
    old_reuse_plan = dict(deploy.get("reuse_plan") or {})
    host = str(deploy.get("host") or "127.0.0.1")
    keep_ids: set[str] = set()
    session_ids: set[str] = set()

    idx = node_reuse.load_node_index(paths.workspace_dir)
    for entry in (idx.get("providers") or {}).values():
        if entry.get("owner_pipeline_id") != paths.pipeline_id:
            continue
        logical_id = entry.get("logical_id")
        if logical_id:
            keep_ids.add(str(logical_id))

    if paths.session_path.is_file():
        try:
            sess = json.loads(paths.session_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            sess = {}
        for n in sess.get("nodes") or []:
            logical_id = n.get("logical_id") or n.get("id")
            if not logical_id:
                continue
            session_ids.add(str(logical_id))
            action = n.get("action") or node_reuse.ACTION_START
            if action == node_reuse.ACTION_START:
                keep_ids.add(str(logical_id))

    new_ports = {k: v for k, v in old_ports.items() if k in keep_ids and isinstance(v, int)}
    new_urls: dict[str, str] = {}
    for nid, port in new_ports.items():
        new_urls[nid] = f"http://{host}:{port}"
    # Preserve any kept logical_id URL from index when port map was already empty.
    for entry in (idx.get("providers") or {}).values():
        if entry.get("owner_pipeline_id") != paths.pipeline_id:
            continue
        logical_id = str(entry.get("logical_id") or "")
        if not logical_id or logical_id in new_urls:
            continue
        url = str(entry.get("url") or "").rstrip("/")
        if url:
            new_urls[logical_id] = url
            port = _port_from_http_url(url)
            if port is not None:
                new_ports.setdefault(logical_id, port)

    # Full stop → empty plan; partial stop → only remaining session nodes.
    if paths.session_path.is_file() and session_ids:
        new_reuse_plan = {k: v for k, v in old_reuse_plan.items() if k in session_ids}
    else:
        new_reuse_plan = {}

    if (
        new_ports == old_ports
        and new_urls == old_urls
        and new_reuse_plan == old_reuse_plan
    ):
        return

    deploy["ports"] = new_ports
    deploy["urls"] = new_urls
    deploy["reuse_plan"] = new_reuse_plan
    _write_deploy_env(paths.deploy_path, deploy)
    if not new_ports and old_ports:
        print(f"Released deploy.env ports for {paths.pipeline_id}")
    elif new_ports != old_ports:
        print(f"Updated deploy.env ports for {paths.pipeline_id}: {new_ports}")
    if old_reuse_plan and not new_reuse_plan:
        print(f"Cleared deploy.env reuse_plan for {paths.pipeline_id}")


def collect_reserved_ports(
    workspace: Path,
    *,
    exclude_root: Path | None = None,
    host: str = "127.0.0.1",
) -> set[int]:
    """Ports that must not be reassigned.

    Prefer live signals: node_index providers and ports that still bind. Stale
    deploy.env port lists (after crash / old stop) do not reserve by themselves.
    """
    reserved: set[int] = set()
    workspace = workspace.expanduser().resolve()
    exclude_root = exclude_root.resolve() if exclude_root else None
    live_index = _live_provider_ports(workspace)
    reserved |= live_index

    candidates: list[Path] = []
    reg = load_registry(workspace)
    for info in (reg.get("pipelines") or {}).values():
        dep = info.get("deploy_env")
        if dep:
            candidates.append(Path(dep))
    for dep in workspace.glob(f"*/{DEPLOY_FILENAME}"):
        candidates.append(dep)
    seen: set[Path] = set()
    for dep in candidates:
        dep = dep.expanduser().resolve()
        if dep in seen or not dep.is_file():
            continue
        if exclude_root and dep.parent == exclude_root:
            continue
        seen.add(dep)
        try:
            data = json.loads(dep.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        dep_host = str(data.get("host") or host)
        for port in (data.get("ports") or {}).values():
            if not isinstance(port, int):
                continue
            if port in live_index or port_in_use(port, dep_host):
                reserved.add(port)
    return reserved


def deploy_start_ports_usable(
    deploy: dict[str, Any],
    state: dict[str, Any],
    *,
    host: str = "127.0.0.1",
) -> bool:
    """True when every start node has a free listen port in deploy.env."""
    start_ids = node_reuse.start_node_ids(state)
    if not start_ids:
        return True
    ports = deploy.get("ports") or {}
    for nid in start_ids:
        port = ports.get(nid)
        if not isinstance(port, int):
            return False
        if port_in_use(port, host):
            return False
    return True


def _runtime_id_belongs_to_pipeline(
    node_id: str, pipeline_id: str, workspace: Path
) -> bool:
    """True when ``node_id`` is ``{pipeline_id}_{logical}``, not a longer pipeline id prefix."""
    prefix = f"{pipeline_id}_"
    if not node_id.startswith(prefix):
        return False
    for candidate in sorted(list_pipeline_ids(workspace), key=len, reverse=True):
        if node_id.startswith(f"{candidate}_"):
            return candidate == pipeline_id
    return True


def _other_consumers_for_pidfile(
    workspace: Path,
    pipeline_id: str,
    *,
    runtime_id: str,
    pid: int | None,
) -> set[str]:
    """Other pipelines still consuming this pidfile process via node_index."""
    others: set[str] = set()
    idx = node_reuse.load_node_index(workspace)
    for entry in (idx.get("providers") or {}).values():
        rid = str(entry.get("runtime_id") or "")
        epid = entry.get("pid")
        if rid != runtime_id and (pid is None or epid != pid):
            continue
        others |= set(entry.get("consumers") or []) - {pipeline_id}
    return others


def _reallocate_and_start_pipeline(paths: PipelinePaths, *, host: str) -> None:
    state = load_state(paths.state_path)
    cmd_allocate(
        argparse.Namespace(
            state=str(paths.state_path),
            output=str(paths.deploy_path),
            host=host,
        )
    )
    deploy = json.loads(paths.deploy_path.read_text(encoding="utf-8"))
    deploy["_deploy_path"] = str(paths.deploy_path)
    start_pipeline(
        state,
        deploy,
        session_file=paths.session_path,
        log_dir=paths.log_dir,
        paths=paths,
        host=host,
    )


def _load_cooper_nodes():
    spec = importlib.util.spec_from_file_location(
        "cooper_nodes",
        skill_dir() / "scripts" / "cooper_nodes.py",
    )
    if spec is None or spec.loader is None:
        raise SystemExit("cooper_nodes.py not found")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _stop_one_node(cooper_nodes: Any, node_id: str, pid: int | None) -> bool:
    stopped = False
    if pid is not None and cooper_nodes.pid_alive(pid):
        if not cooper_nodes.pid_belongs_to_node(pid, node_id):
            print(
                f"Refusing stop {node_id}: pid {pid} does not match cooper-pipeline identity"
            )
            cooper_nodes.remove_pidfile(node_id)
            return False
        cooper_nodes.stop_pid(node_id, pid)
        stopped = True
        time.sleep(0.2)
        if cooper_nodes.pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
                print(f"Killed {node_id} pid={pid}")
            except ProcessLookupError:
                pass
    elif cooper_nodes.stop_by_node_id(node_id):
        stopped = True
    cooper_nodes.remove_pidfile(node_id)
    return stopped


def build_workspace_catalog(workspace: Path) -> dict[str, node_reuse.RunningNode]:
    return node_reuse.build_running_catalog(
        workspace,
        list_pipeline_ids_fn=list_pipeline_ids,
        resolve_pipeline_paths_fn=resolve_pipeline_paths,
        load_state_fn=load_state,
    )


def apply_reuse_plan(
    state: dict[str, Any],
    workspace: Path,
    *,
    no_reuse: bool = False,
    force_image_publisher_url: str | None = None,
) -> dict[str, Any]:
    catalog: dict[str, node_reuse.RunningNode] = {}
    if not no_reuse:
        catalog = build_workspace_catalog(workspace)
    plan = node_reuse.detect_reuse_plan(
        state.get("nodes") or [],
        rtsp_url=str(state.get("rtsp_url") or ""),
        catalog=catalog,
        no_reuse=no_reuse,
        force_image_publisher_url=force_image_publisher_url,
    )
    node_reuse.apply_plan_to_state(state, plan)
    for nid, entry in plan.items():
        action = entry.action
        detail = entry.url or entry.reason or ""
        print(f"  plan {nid}: {action}" + (f" ({detail})" if detail else ""))
    return state


def start_dirs_for_recipe(state: dict[str, Any], recipe: dict[str, Any]) -> set[str]:
    start_ids = node_reuse.start_node_ids(state)
    dirs: set[str] = set()
    for rn in recipe.get("nodes") or []:
        if rn.get("id") in start_ids:
            dirs.add(str(rn["dir"]))
    return dirs


def cleanup_orphan_providers(workspace: Path) -> None:
    """Stop provider processes with no consumers whose owner session is gone."""
    workspace = workspace.expanduser().resolve()
    cooper_nodes = _load_cooper_nodes()
    idx = node_reuse.load_node_index(workspace)
    providers = dict(idx.get("providers") or {})
    changed = False
    for key, entry in list(providers.items()):
        consumers = set(entry.get("consumers") or [])
        if consumers:
            continue
        owner = str(entry.get("owner_pipeline_id") or "")
        if owner:
            owner_paths = resolve_pipeline_paths(workspace, owner)
            if owner_paths.session_path.is_file():
                continue
        runtime_id = entry.get("runtime_id")
        pid = entry.get("pid")
        url = entry.get("url")
        print(f"Stopping orphan provider {entry.get('logical_id')} ({key[:8]}…) @ {url}")
        if runtime_id:
            _stop_one_node(cooper_nodes, runtime_id, pid)
        providers.pop(key, None)
        changed = True
    if changed:
        idx["providers"] = providers
        node_reuse.write_node_index(workspace, idx)


def _stop_session_node(
    cooper_nodes: Any,
    paths: PipelinePaths,
    n: dict[str, Any],
    *,
    state_by_id: dict[str, dict[str, Any]],
) -> None:
    """Stop one session node honoring reuse/refcount. Never kills reused providers."""
    action = n.get("action") or node_reuse.ACTION_START
    logical_id = n.get("logical_id") or n.get("id")
    runtime_id = n.get("runtime_id") or n.get("id")
    workspace = paths.workspace_dir

    if action == node_reuse.ACTION_SKIP_VIEWER:
        print(f"  skip stop (skip_viewer): {logical_id}")
        return

    if action == node_reuse.ACTION_REUSE:
        key = None
        st_node = state_by_id.get(str(logical_id)) or {}
        key = st_node.get("node_key")
        if not key:
            rf = n.get("reused_from") or st_node.get("reused_from") or {}
            # Best-effort: remove consumer via matching provider url
            url = (rf.get("url") or n.get("url") or "").rstrip("/")
            idx = node_reuse.load_node_index(workspace)
            for k, entry in (idx.get("providers") or {}).items():
                if str(entry.get("url") or "").rstrip("/") == url:
                    key = k
                    break
        if key:
            node_reuse.remove_consumer(workspace, key, paths.pipeline_id)
            print(f"  unregister reuse consumer: {logical_id}")
        return

    # action == start: kill only when no other consumers remain
    st_node = state_by_id.get(str(logical_id)) or {}
    key = st_node.get("node_key") or n.get("node_key")
    consumers: set[str] = set()
    if key:
        consumers = node_reuse.consumers_of(workspace, key) - {paths.pipeline_id}
    if consumers:
        print(
            f"  keep provider {logical_id} (consumers={sorted(consumers)}); "
            "not stopping process"
        )
        return

    _stop_one_node(cooper_nodes, runtime_id, n.get("pid"))
    if key:
        node_reuse.unregister_provider(workspace, key)


def stop_pipeline(paths: PipelinePaths, node_ids: set[str] | None = None) -> None:
    """Stop one pipeline with refcount: never kill nodes still consumed by others."""
    cooper_nodes = _load_cooper_nodes()
    session_file = paths.session_path
    state_by_id: dict[str, dict[str, Any]] = {}
    if paths.state_path.is_file():
        try:
            st = load_state(paths.state_path)
            state_by_id = {n["id"]: n for n in st.get("nodes") or []}
        except SystemExit:
            state_by_id = {}

    if not session_file.is_file():
        for row in cooper_nodes.discover_pidfile_nodes():
            nid = row.get("id") or ""
            if not _runtime_id_belongs_to_pipeline(
                nid, paths.pipeline_id, paths.workspace_dir
            ):
                continue
            others = _other_consumers_for_pidfile(
                paths.workspace_dir,
                paths.pipeline_id,
                runtime_id=nid,
                pid=row.get("pid"),
            )
            if others:
                print(
                    f"  keep provider {nid} (consumers={sorted(others)}); "
                    "not stopping process"
                )
                continue
            _stop_one_node(cooper_nodes, nid, row.get("pid"))
        cleanup_orphan_providers(paths.workspace_dir)
        sync_deploy_env_ports_after_stop(paths)
        return

    data = json.loads(session_file.read_text(encoding="utf-8"))
    nodes = list(data.get("nodes") or [])
    if node_ids is None:
        for n in reversed(nodes):
            _stop_session_node(cooper_nodes, paths, n, state_by_id=state_by_id)
        time.sleep(0.3)
        session_file.unlink(missing_ok=True)
        print(f"Pipeline session cleared: {session_file}")
        cleanup_orphan_providers(paths.workspace_dir)
        sync_deploy_env_ports_after_stop(paths)
        return

    remaining: list[dict[str, Any]] = []
    stopped_runtime: set[str] = set()
    for n in nodes:
        logical_id = n.get("logical_id") or n.get("id")
        runtime_id = n.get("runtime_id") or n.get("id")
        want = logical_id in node_ids or runtime_id in node_ids
        if not want:
            want = resolve_stop_node_id(paths, logical_id) in {
                resolve_stop_node_id(paths, x) for x in node_ids
            }
        if want:
            _stop_session_node(cooper_nodes, paths, n, state_by_id=state_by_id)
            stopped_runtime.add(str(runtime_id))
        else:
            remaining.append(n)

    for nid in sorted(node_ids):
        runtime_id = resolve_stop_node_id(paths, nid)
        if runtime_id in stopped_runtime:
            continue
        # Only attempt pidfile stop for locally started nodes.
        st_node = state_by_id.get(nid) or {}
        if (st_node.get("deploy_action") or node_reuse.ACTION_START) != node_reuse.ACTION_START:
            continue
        key = st_node.get("node_key")
        if key and (node_reuse.consumers_of(paths.workspace_dir, key) - {paths.pipeline_id}):
            continue
        if not _stop_one_node(cooper_nodes, runtime_id, None):
            print(f"No running node found for id={nid}", file=sys.stderr)

    time.sleep(0.3)
    if remaining:
        data["nodes"] = remaining
        session_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"Session updated ({len(remaining)} node(s) remaining).")
    else:
        session_file.unlink(missing_ok=True)
        print(f"Pipeline session cleared: {session_file}")
    cleanup_orphan_providers(paths.workspace_dir)
    sync_deploy_env_ports_after_stop(paths)


def stop_all_pipelines(workspace: Path) -> None:
    workspace = workspace.expanduser().resolve()
    for pid in list_pipeline_ids(workspace):
        # Always call stop_pipeline: with no session it still sweeps pidfiles
        # for this pipeline_id (failed deploys / cleared sessions).
        stop_pipeline(resolve_pipeline_paths(workspace, pid))
    # Force-clear remaining providers after all sessions gone.
    idx = node_reuse.load_node_index(workspace)
    cooper_nodes = _load_cooper_nodes()
    if idx.get("providers"):
        for key, entry in list((idx.get("providers") or {}).items()):
            _stop_one_node(
                cooper_nodes, entry.get("runtime_id"), entry.get("pid")
            )
        node_reuse.write_node_index(workspace, {"version": 1, "providers": {}})

    # Device-wide orphan sweep: stale viewers / mid-fail starts not in any session.
    result = cooper_nodes.stop_orphan_nodes(None)
    stopped = result.get("stopped") or []
    if stopped:
        print(f"Stopped {len(stopped)} orphan node(s) after --all.")
    skipped = result.get("skipped") or []
    if skipped:
        print(
            f"Skipped {len(skipped)} node(s) without pid (port-only discovery)."
        )
    # Providers force-cleared above — release any leftover deploy.env ports.
    for pid in list_pipeline_ids(workspace):
        sync_deploy_env_ports_after_stop(resolve_pipeline_paths(workspace, pid))


def load_state(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise SystemExit(f"Pipeline state not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data.get("nodes"):
        raise SystemExit(f"Invalid pipeline state (need nodes[]): {path}")
    for node in data["nodes"]:
        if not node.get("node_dir"):
            raise SystemExit(
                f"Invalid pipeline state (node {node.get('id')!r} missing node_dir): {path}"
            )
    return data


def write_state(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def topo_sort(nodes: list[dict[str, Any]]) -> list[str]:
    by_id = {n["id"]: n for n in nodes}
    order: list[str] = []
    seen: set[str] = set()

    def visit(nid: str) -> None:
        if nid in seen:
            return
        seen.add(nid)
        upstream = nodes_by_id_upstream(by_id.get(nid, {}))
        for dep in upstream.values():
            if dep in by_id:
                visit(dep)
        order.append(nid)

    for nid in by_id:
        visit(nid)
    return order


def nodes_by_id_upstream(node: dict[str, Any]) -> dict[str, str]:
    upstream = node.get("upstream") or {}
    out: dict[str, str] = {}
    for key in ("images", "inference"):
        if key in upstream:
            out[key] = upstream[key]
    return out


def materialize_state(
    pipeline_root: Path,
    recipe: dict[str, Any],
    rtsp_url: str,
    models: dict[str, str],
    *,
    pipeline_id: str,
    workspace_dir: Path,
) -> dict[str, Any]:
    pipeline_root = pipeline_root.resolve()
    nodes_out: list[dict[str, Any]] = []

    for rn in recipe["nodes"]:
        nid = rn["id"]
        ntype = rn["type"]
        dir_name = rn["dir"]
        project_node = pipeline_root / dir_name
        node: dict[str, Any] = {
            "id": nid,
            "type": ntype,
            "scaffold": rn.get("scaffold") or "",
            "node_dir": str(project_node),
            "entry": rn.get("entry") or "python3 main.py",
        }
        if rn.get("upstream"):
            node["upstream"] = dict(rn["upstream"])
        cfg = dict(rn.get("config") or {})

        if ntype == "inference_first":
            binary_name = rn.get("binary_name") or "yolox_infer"
            binary = project_node / "install" / "bin" / binary_name
            node["binary"] = str(binary)
            params = project_node / "params"
            scaffold = rn.get("scaffold", "")
            if scaffold == "rtmdet_infer" or binary_name == "rtmdet_infer":
                if "rtmdet" in models:
                    cfg["model_path"] = models["rtmdet"]
                cfg.setdefault("lua_path", str(params / "rtmdet.lua"))
            else:
                if "yolox" in models:
                    cfg["model_path"] = models["yolox"]
                cfg.setdefault("lua_path", str(params / "yolox.lua"))
            cfg.setdefault("label_path", str(params / "label_coco_80.txt"))
        elif ntype == "inference_next":
            binary_name = rn.get("binary_name") or "rtmpose_infer"
            binary = project_node / "install" / "bin" / binary_name
            node["binary"] = str(binary)
            if "rtmpose" in models:
                cfg["model_path"] = models["rtmpose"]
        elif ntype == "image_publisher":
            node["entry"] = rn.get("entry") or IMAGE_PUBLISHER_ENTRY

        if cfg:
            node["config"] = cfg
        nodes_out.append(node)

    ws = workspace_dir.resolve()
    return {
        "recipe": recipe["id"],
        "pipeline_id": pipeline_id,
        "workspace_dir": str(ws),
        "pipeline_root": str(pipeline_root),
        "rtsp_url": rtsp_url,
        "nodes": nodes_out,
    }


def copy_scaffolds(
    pipeline_root: Path,
    recipe: dict[str, Any],
    force: bool,
    *,
    only_dirs: set[str] | None = None,
) -> set[str]:
    """Sync skill scaffolds into workspace. Returns dir names that were copied."""
    scaffold_root = skill_dir() / "assets" / "scaffold"
    copied_keys: set[tuple[str, str]] = set()
    updated_dirs: set[str] = set()

    for rn in recipe["nodes"]:
        dir_name = rn["dir"]
        if only_dirs is not None and dir_name not in only_dirs:
            continue
        sc = rn["scaffold"]
        key = (sc, dir_name)
        if key in copied_keys:
            continue
        copied_keys.add(key)

        src = scaffold_root / sc
        dst = pipeline_root / dir_name
        if not src.is_dir():
            raise SystemExit(f"Scaffold not found: {src}")

        if not force and dst.is_dir() and not scaffold_differs(src, dst):
            print(f"  skip sync {dst} (matches scaffold)")
            continue

        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            shutil.rmtree(dst)
        print(f"  sync {sc} -> {dir_name}")
        shutil.copytree(src, dst, ignore=_scaffold_copy_ignore)
        updated_dirs.add(dir_name)

    return updated_dirs


def setup_inference_params(pipeline_root: Path, recipe: dict[str, Any]) -> None:
    label_src = skill_dir() / "assets" / "label" / "label_coco_80.txt"
    gen = skill_dir() / "scripts" / "gen_lua_config.sh"
    lua_dir = skill_dir() / "assets" / "lua"
    lua_by_scaffold = {
        "yolox_infer": "yolox.lua",
        "rtmdet_infer": "rtmdet.lua",
    }

    for rn in recipe.get("nodes") or []:
        if rn.get("type") != "inference_first":
            continue
        scaffold = rn.get("scaffold", "")
        lua_name = lua_by_scaffold.get(scaffold)
        if not lua_name:
            continue
        node_dir = pipeline_root / rn["dir"]
        params = node_dir / "params"
        params.mkdir(parents=True, exist_ok=True)

        if label_src.is_file():
            shutil.copy2(label_src, params / "label_coco_80.txt")

        template = lua_dir / lua_name
        lua_dst = params / lua_name
        if template.is_file() and gen.is_file():
            run_cmd(
                [
                    str(gen),
                    "--template",
                    str(template),
                    "--output",
                    str(lua_dst),
                ],
            )


def setup_yolox_params(pipeline_root: Path, recipe: dict[str, Any]) -> None:
    setup_inference_params(pipeline_root, recipe)


def _scaffold_rel_paths(root: Path) -> set[Path]:
    paths: set[Path] = set()
    if not root.is_dir():
        return paths
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in _WORKSPACE_ARTIFACT_DIRS for part in rel.parts):
            continue
        paths.add(rel)
    return paths


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scaffold_differs(scaffold_src: Path, workspace_dst: Path) -> bool:
    """True when workspace node dir is missing or out of sync with skill scaffold."""
    if not workspace_dst.is_dir():
        return True
    src_paths = _scaffold_rel_paths(scaffold_src)
    dst_paths = _scaffold_rel_paths(workspace_dst)
    if src_paths != dst_paths:
        return True
    for rel in src_paths:
        if _file_digest(scaffold_src / rel) != _file_digest(workspace_dst / rel):
            return True
    return False


def _node_dir_name(node: dict[str, Any]) -> str:
    return Path(node_dir(node)).name


def inference_node_needs_build(
    node: dict[str, Any], *, synced_dirs: set[str], force: bool = False
) -> bool:
    if force:
        return True
    if _node_dir_name(node) in synced_dirs:
        return True
    return not Path(node.get("binary") or "").is_file()


def cpp_node_needs_build(
    node: dict[str, Any], *, synced_dirs: set[str], force: bool = False
) -> bool:
    return inference_node_needs_build(node, synced_dirs=synced_dirs, force=force)


def python_node_needs_pip(
    node: dict[str, Any], *, synced_dirs: set[str], force: bool = False
) -> bool:
    if force:
        return True
    return _node_dir_name(node) in synced_dirs


def inference_nodes_need_build(
    state: dict[str, Any], *, synced_dirs: set[str], force: bool = False
) -> bool:
    if force:
        return True
    start_ids = node_reuse.start_node_ids(state)
    for node in state.get("nodes") or []:
        if node.get("id") not in start_ids:
            continue
        if node.get("type") in ("inference_first", "inference_next"):
            if cpp_node_needs_build(node, synced_dirs=synced_dirs, force=False):
                return True
    return False


def python_nodes_need_pip(
    state: dict[str, Any], *, synced_dirs: set[str], force: bool = False
) -> bool:
    if force:
        return True
    start_ids = node_reuse.start_node_ids(state)
    for node in state.get("nodes") or []:
        if node.get("id") not in start_ids:
            continue
        ntype = node.get("type")
        if ntype not in ("display", "image_publisher"):
            continue
        if python_node_needs_pip(node, synced_dirs=synced_dirs, force=False):
            return True
    return False


def pipeline_needs_build(
    state: dict[str, Any], *, synced_dirs: set[str], force: bool = False
) -> bool:
    return inference_nodes_need_build(
        state, synced_dirs=synced_dirs, force=force
    ) or python_nodes_need_pip(state, synced_dirs=synced_dirs, force=force)


def session_is_healthy(
    paths: PipelinePaths,
    state: dict[str, Any],
    *,
    recipe_name: str,
    rtsp_url: str | None,
) -> bool:
    if not paths.session_path.is_file() or not paths.deploy_path.is_file():
        return False
    if state.get("recipe") != recipe_name:
        return False
    if rtsp_url is not None and state.get("rtsp_url") != rtsp_url:
        return False
    rows, _ = _status_rows_for_session(paths.session_path, prune=False)
    if not rows:
        return False
    for r in rows:
        action = r.get("action") or node_reuse.ACTION_START
        if action == node_reuse.ACTION_SKIP_VIEWER:
            continue
        if action == node_reuse.ACTION_REUSE:
            if r.get("health") != "ok":
                return False
            continue
        if r.get("state") != "running" or r.get("health") != "ok":
            return False
    return True


def _print_session_viewers(session_file: Path) -> None:
    if not session_file.is_file():
        return
    data = json.loads(session_file.read_text(encoding="utf-8"))
    for n in data.get("nodes") or []:
        if n.get("type") != "display":
            continue
        action = n.get("action") or node_reuse.ACTION_START
        if action == node_reuse.ACTION_SKIP_VIEWER:
            print(f"Viewer skipped ({n.get('reason')}): {n.get('logical_id') or n.get('id')}")
            continue
        url = n.get("url") or ""
        if url:
            label = "reuse " if action == node_reuse.ACTION_REUSE else ""
            print(f"Viewer: {label}{url}/  (MJPEG auto-reconnect)")


def _status_rows_for_session(session_file: Path, *, prune: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cooper_nodes = _load_cooper_nodes()
    data: dict[str, Any] = {"nodes": []}
    if session_file.is_file():
        data = json.loads(session_file.read_text(encoding="utf-8"))

    session_rows: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    for n in list(data.get("nodes") or []):
        action = n.get("action") or node_reuse.ACTION_START
        pid = n.get("pid")
        url = n.get("url") or ""
        logical_id = n.get("logical_id") or n.get("id")
        runtime_id = n.get("runtime_id") or n.get("id")

        if action == node_reuse.ACTION_SKIP_VIEWER:
            session_rows.append(
                {
                    "pipeline_id": data.get("pipeline_id"),
                    "logical_id": logical_id,
                    "id": logical_id,
                    "runtime_id": runtime_id,
                    "type": n.get("type"),
                    "action": action,
                    "pid": None,
                    "port": None,
                    "url": url or None,
                    "log": n.get("log"),
                    "state": "skip_viewer",
                    "health": "n/a",
                    "reason": n.get("reason"),
                    "source": "session",
                }
            )
            kept.append(n)
            continue

        if action == node_reuse.ACTION_REUSE:
            health = _health_ok_url(url)
            session_rows.append(
                {
                    "pipeline_id": data.get("pipeline_id"),
                    "logical_id": logical_id,
                    "id": logical_id,
                    "runtime_id": runtime_id,
                    "type": n.get("type"),
                    "action": action,
                    "pid": None,
                    "port": None,
                    "url": url,
                    "log": n.get("log"),
                    "state": "reuse" if health else "reuse_unhealthy",
                    "health": "ok" if health else "fail",
                    "reused_from": n.get("reused_from"),
                    "source": "session",
                }
            )
            kept.append(n)
            continue

        alive = cooper_nodes.pid_alive(pid)
        health = _health_ok_url(url) if alive else False
        if alive and health:
            state = "running"
        elif alive:
            state = "unhealthy"
        else:
            state = "stopped"
        session_rows.append(
            {
                "pipeline_id": data.get("pipeline_id"),
                "logical_id": logical_id,
                "id": logical_id,
                "runtime_id": runtime_id,
                "type": n.get("type"),
                "action": action,
                "pid": pid,
                "port": n.get("port"),
                "url": url,
                "log": n.get("log"),
                "state": state,
                "health": "ok" if health else ("fail" if alive else "n/a"),
                "source": "session",
            }
        )
        if not (prune and state == "stopped"):
            kept.append(n)

    if prune and session_file.is_file() and len(kept) != len(data.get("nodes") or []):
        if kept:
            data["nodes"] = kept
            session_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        else:
            session_file.unlink(missing_ok=True)

    return session_rows, data


def _print_deploy_done() -> None:
    print("Pipeline is running in the background.")
    print("Ask the agent to stop it, or request the stop command to stop manually.")


def _print_workspace_dir(workspace: Path) -> None:
    print(f"Workspace dir: {workspace.expanduser().resolve()}")


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return False
        except OSError:
            return True


def allocate_ports(
    state: dict[str, Any],
    host: str = "127.0.0.1",
    *,
    reserved: set[int] | None = None,
    skip_node_ids: set[str] | None = None,
) -> dict[str, Any]:
    nodes = state.get("nodes") or []
    used: set[int] = set(reserved or ())
    ports: dict[str, int] = {}
    urls: dict[str, str] = {}
    next_port = PORT_MIN
    skip = set(skip_node_ids or ())
    # Also skip reuse / skip_viewer from deploy_action.
    for node in nodes:
        action = node.get("deploy_action") or node_reuse.ACTION_START
        if action != node_reuse.ACTION_START:
            skip.add(node["id"])

    for node in nodes:
        nid = node["id"]
        if nid in skip:
            continue
        ntype = node["type"]
        if ntype not in SERVER_TYPES:
            raise SystemExit(f"Unknown node type {ntype!r} for {nid}")

        while next_port <= PORT_MAX and (next_port in used or port_in_use(next_port, host)):
            next_port += 1
        if next_port > PORT_MAX:
            raise SystemExit(f"No free port in {PORT_MIN}-{PORT_MAX} for node {nid}")

        ports[nid] = next_port
        urls[nid] = f"http://{host}:{next_port}"
        used.add(next_port)
        next_port += 1

    # Inject reuse URLs (no local port).
    for node in nodes:
        if (node.get("deploy_action") or "") == node_reuse.ACTION_REUSE and node.get("url"):
            urls[node["id"]] = str(node["url"]).rstrip("/")

    deploy: dict[str, Any] = {
        "host": host,
        "ports": ports,
        "urls": urls,
        "rtsp_url": state.get("rtsp_url"),
        "pipeline_root": state.get("pipeline_root"),
        "pipeline_id": state.get("pipeline_id"),
        "workspace_dir": state.get("workspace_dir"),
        "recipe": state.get("recipe"),
        "reuse_plan": state.get("reuse_plan"),
    }
    return deploy


def health_ok(base: str, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    url = base.rstrip("/") + "/health"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.5)
    return False


def _tail_log_file(log_file: Path, *, max_chars: int = 4000) -> str:
    try:
        text = log_file.read_text(encoding="utf-8")
    except OSError:
        return "(could not read log file)"
    if not text.strip():
        return "(log empty — node may have exited before writing output)"
    return text[-max_chars:]


def _node_start_failure(
    nid: str,
    log_file: Path,
    headline: str,
    *,
    proc: subprocess.Popen[Any] | None = None,
    runtime_id: str | None = None,
) -> None:
    if proc is not None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
    if runtime_id:
        try:
            _load_cooper_nodes().remove_pidfile(runtime_id)
        except Exception:
            pass
    tail = _tail_log_file(log_file)
    raise SystemExit(
        f"{headline}\nLog: {log_file}\n--- log tail ---\n{tail}\n--- end log ---\n"
        "Use deploy_pipeline.sh / start_pipeline.sh — do not hand-craft node CLI."
    )


def _rollback_partial_start(
    paths: PipelinePaths,
    *,
    started: list[dict[str, Any]],
    reused_keys: list[str],
) -> None:
    """Undo nodes started / consumers registered before a mid-start failure."""
    if not started and not reused_keys:
        return
    cooper_nodes = _load_cooper_nodes()
    workspace = paths.workspace_dir
    print(f"Rolling back partial start for pipeline {paths.pipeline_id}…")
    for key in reused_keys:
        node_reuse.remove_consumer(workspace, key, paths.pipeline_id)
        print(f"  unregister reuse consumer ({key[:8]}…)")
    for entry in reversed(started):
        runtime_id = str(entry.get("runtime_id") or "")
        pid = entry.get("pid")
        key = entry.get("node_key")
        if key:
            others = node_reuse.consumers_of(workspace, key) - {paths.pipeline_id}
            if others:
                print(
                    f"  keep {runtime_id} (consumers={sorted(others)}); "
                    "not stopping process"
                )
                continue
            node_reuse.unregister_provider(workspace, key)
        if runtime_id:
            _stop_one_node(cooper_nodes, runtime_id, pid)


def start_pipeline(
    state: dict[str, Any],
    deploy: dict[str, Any],
    *,
    session_file: Path,
    log_dir: Path,
    paths: PipelinePaths | None = None,
    host: str = "127.0.0.1",
) -> list[dict[str, Any]]:
    urls = deploy.get("urls") or {}
    ports = deploy.get("ports") or {}
    rtsp_url = state.get("rtsp_url") or deploy.get("rtsp_url")
    nodes = {n["id"]: n for n in state["nodes"]}
    order = topo_sort(state["nodes"])

    if paths is None:
        st = Path(state.get("_state_path", ""))
        paths = paths_from_state(st, state) if st.is_file() else resolve_pipeline_paths(
            Path(state.get("workspace_dir") or state.get("pipeline_root", ".")),
            str(state["pipeline_id"]),
        )

    log_dir.mkdir(parents=True, exist_ok=True)
    session_nodes: list[dict[str, Any]] = []
    workspace = paths.workspace_dir
    started: list[dict[str, Any]] = []
    reused_keys: list[str] = []
    committed = False

    def url_for(nid: str) -> str:
        # Do not use urls.get(nid, f"...{ports[nid]}") — the default is
        # eagerly evaluated and KeyErrors when nid is only in urls (reuse).
        if nid in urls:
            return urls[nid]
        return f"http://{host}:{ports[nid]}"

    try:
        for nid in order:
            node = nodes[nid]
            ntype = node["type"]
            action = node.get("deploy_action") or node_reuse.ACTION_START

            if action == node_reuse.ACTION_SKIP_VIEWER:
                print(
                    f"Skip viewer {nid} ({node.get('skip_reason') or 'skip_viewer'})"
                )
                session_nodes.append(
                    {
                        "logical_id": nid,
                        "runtime_id": runtime_node_id(paths, nid),
                        "id": runtime_node_id(paths, nid),
                        "type": ntype,
                        "action": action,
                        "reason": node.get("skip_reason"),
                        "url": node.get("url"),
                    }
                )
                continue

            if action == node_reuse.ACTION_REUSE:
                url = (node.get("url") or urls.get(nid) or "").rstrip("/")
                print(f"Reuse {nid} ({ntype}) -> {url}")
                rf = node.get("reused_from") or {}
                session_nodes.append(
                    {
                        "logical_id": nid,
                        "runtime_id": rf.get("runtime_id") or runtime_node_id(paths, nid),
                        "id": rf.get("runtime_id") or runtime_node_id(paths, nid),
                        "type": ntype,
                        "action": action,
                        "url": url,
                        "reused_from": rf,
                    }
                )
                key = node.get("node_key")
                if key:
                    node_reuse.add_consumer(workspace, key, paths.pipeline_id)
                    reused_keys.append(key)
                continue

            if nid not in ports:
                raise SystemExit(f"No port allocated for node {nid}")
            port = ports[nid]
            cfg = node.get("config") or {}
            upstream = node.get("upstream") or {}
            runtime_id = runtime_node_id(paths, nid)
            log_file = log_dir / f"{nid}.log"
            lf = open(log_file, "w", encoding="utf-8")

            if ntype == "image_publisher":
                if not rtsp_url:
                    raise SystemExit("rtsp_url required for image_publisher")
                main_py = Path(node_dir(node)) / "main.py"
                if not main_py.is_file():
                    raise SystemExit(
                        f"Missing image_publisher entry for {nid}: {main_py}"
                    )
                cmd = _image_publisher_cmd(
                    rtsp_url=rtsp_url,
                    port=port,
                    cfg=cfg,
                    node_id=runtime_id,
                    entry=node.get("entry") or IMAGE_PUBLISHER_ENTRY,
                )
                cwd = node_dir(node)
            elif ntype == "display":
                entry = node.get("entry") or "python3 main.py"
                cmd = entry.split() + ["--listen-port", str(port)]
                if upstream.get("images"):
                    cmd += ["--upstream-images-url", url_for(upstream["images"])]
                if upstream.get("inference"):
                    cmd += [
                        "--upstream-inference-url",
                        url_for(upstream["inference"]),
                    ]
                cwd = node_dir(node)
            elif ntype in ("inference_first", "inference_next"):
                binary = node.get("binary")
                if not binary or not Path(binary).is_file():
                    raise SystemExit(f"Missing binary for {nid}: {binary}")
                cmd = [binary, "--listen-port", str(port)]
                if upstream.get("images"):
                    cmd += ["--upstream-images-url", url_for(upstream["images"])]
                if upstream.get("inference"):
                    cmd += [
                        "--upstream-inference-url",
                        url_for(upstream["inference"]),
                    ]
                if cfg.get("model_path"):
                    cmd += ["--model-path", cfg["model_path"]]
                if cfg.get("lua_path"):
                    cmd += ["--lua-file", cfg["lua_path"]]
                if cfg.get("label_path"):
                    cmd += ["--label-file", cfg["label_path"]]
                if cfg.get("rtmpose_threshold") is not None:
                    cmd += ["--rtmpose-threshold", str(cfg["rtmpose_threshold"])]
                cwd = node_dir(node)
            else:
                raise SystemExit(f"Unknown type {ntype}")

            cmd += ["--node-id", runtime_id]
            print(f"Starting {nid} ({ntype}) as {runtime_id} on port {port}…")
            print(f"  log: {log_file}")
            proc = subprocess.Popen(
                cmd, cwd=cwd, stdout=lf, stderr=subprocess.STDOUT
            )
            time.sleep(0.5)
            if proc.poll() is not None:
                lf.close()
                _node_start_failure(
                    nid,
                    log_file,
                    f"Node {nid} exited immediately (exit {proc.returncode}).",
                    runtime_id=runtime_id,
                )

            base = url_for(nid)
            if not health_ok(base, timeout=30.0):
                lf.flush()
                lf.close()
                _node_start_failure(
                    nid,
                    log_file,
                    f"Health check failed for {nid} at {base}/health",
                    proc=proc,
                    runtime_id=runtime_id,
                )
            lf.close()

            session_nodes.append(
                {
                    "logical_id": nid,
                    "runtime_id": runtime_id,
                    "id": runtime_id,
                    "type": ntype,
                    "action": node_reuse.ACTION_START,
                    "pid": proc.pid,
                    "port": port,
                    "url": base,
                    "log": str(log_file),
                }
            )
            key = node.get("node_key")
            if key:
                node_reuse.register_provider(
                    workspace,
                    node_key=key,
                    url=base,
                    pipeline_id=paths.pipeline_id,
                    logical_id=nid,
                    runtime_id=runtime_id,
                    pid=proc.pid,
                    ntype=ntype,
                    scaffold=str(node.get("scaffold") or ""),
                )
            started.append(
                {
                    "runtime_id": runtime_id,
                    "pid": proc.pid,
                    "node_key": key,
                }
            )
            print(f"  OK pid={proc.pid} url={base}")

        session = {
            "pipeline_id": paths.pipeline_id,
            "workspace_dir": str(paths.workspace_dir),
            "state": str(state.get("_state_path", "")),
            "deploy_env": str(deploy.get("_deploy_path", "")),
            "recipe": state.get("recipe"),
            "pipeline_root": state.get("pipeline_root"),
            "nodes": session_nodes,
        }
        session_file.write_text(json.dumps(session, indent=2) + "\n", encoding="utf-8")
        committed = True
        print(f"Session written: {session_file}")
        for n in session_nodes:
            if n.get("type") == "display" and n.get("action") == node_reuse.ACTION_START:
                print(f"Viewer: {n['url']}/  (MJPEG auto-reconnect)")
            elif (
                n.get("type") == "display"
                and n.get("action") == node_reuse.ACTION_SKIP_VIEWER
            ):
                print(f"Viewer skipped ({n.get('reason')}): {n.get('logical_id')}")
        for n in session_nodes:
            if (
                n.get("type") == "image_publisher"
                and n.get("action") == node_reuse.ACTION_START
            ):
                print(f"Image publisher: {n['url']}")
            elif (
                n.get("type") == "image_publisher"
                and n.get("action") == node_reuse.ACTION_REUSE
            ):
                print(f"Image publisher (reuse): {n.get('url')}")
        _print_workspace_dir(paths.workspace_dir)
        _print_deploy_done()
        return session_nodes
    finally:
        if not committed:
            _rollback_partial_start(
                paths, started=started, reused_keys=reused_keys
            )


def cmd_init(args: argparse.Namespace) -> int:
    ensure_workspace_required(args)
    pipeline_id = require_pipeline_id(args)
    recipe = load_recipe(args.recipe)
    paths = resolve_pipeline_paths(require_workspace_from_args(args), pipeline_id)
    paths.pipeline_root.mkdir(parents=True, exist_ok=True)
    paths.workspace_dir.mkdir(parents=True, exist_ok=True)

    rtsp = resolve_rtsp_url(
        cli_url=args.rtsp_url,
        video_stream_json=getattr(args, "video_stream_json", None),
        rtsp_host=args.rtsp_host,
    )
    print(f"RTSP: {rtsp}")

    overrides = {
        "yolox": args.yolox_model,
        "rtmpose": args.rtmpose_model,
    }
    models = resolve_models(
        recipe,
        overrides,
        model_garden_dir=getattr(args, "model_garden_dir", None),
        model_garden_local_json=getattr(args, "model_garden_local_json", None),
    )

    print(f"Materializing scaffolds into {paths.pipeline_root}…")
    copy_scaffolds(paths.pipeline_root, recipe, force=args.force)
    setup_yolox_params(paths.pipeline_root, recipe)

    state = materialize_state(
        paths.pipeline_root,
        recipe,
        rtsp,
        models,
        pipeline_id=paths.pipeline_id,
        workspace_dir=paths.workspace_dir,
    )
    force_url = (getattr(args, "image_publisher_url", None) or "").strip().rstrip("/") or None
    apply_reuse_plan(
        state,
        paths.workspace_dir,
        no_reuse=bool(getattr(args, "no_reuse", False)),
        force_image_publisher_url=force_url,
    )
    write_state(paths.state_path, state)
    register_pipeline(paths, recipe["id"])
    persist_workspace_dir(paths.workspace_dir)
    _print_workspace_dir(paths.workspace_dir)
    print(f"Wrote {paths.state_path}")
    for key, path in models.items():
        print(f"  model {key}: {path}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    ensure_workspace_required(args)
    pipeline_id = require_pipeline_id(args)
    require_ambarella_arch_env()
    paths = resolve_pipeline_paths(require_workspace_from_args(args), pipeline_id)
    state = load_state(paths.state_path)
    force = bool(getattr(args, "force", False))
    explicit_sync = getattr(args, "synced_dirs", None)
    start_ids = node_reuse.start_node_ids(state)
    if explicit_sync is None:
        synced_dirs: set[str] = set()
        recipe_name = state.get("recipe")
        if recipe_name:
            recipe = load_recipe(recipe_name)
            only = start_dirs_for_recipe(state, recipe)
            synced_dirs = copy_scaffolds(
                paths.pipeline_root, recipe, force=force, only_dirs=only or None
            )
            if synced_dirs:
                setup_inference_params(paths.pipeline_root, recipe)
    else:
        synced_dirs = set(explicit_sync)

    py_nodes = [
        n
        for n in state["nodes"]
        if n["id"] in start_ids and n["type"] in ("display", "image_publisher")
    ]
    for node in py_nodes:
        req = Path(node_dir(node)) / "requirements.txt"
        if not req.is_file():
            continue
        if force or python_node_needs_pip(node, synced_dirs=synced_dirs, force=force):
            print(f"pip install -r {req}")
            run_cmd(["pip", "install", "-r", str(req)])
        else:
            print(f"  skip pip {node['id']} (scaffold unchanged)")

    build_sh = skill_dir() / "scripts" / "build.sh"
    state_changed = False
    cpp_types = ("inference_first", "inference_next")
    for node in state["nodes"]:
        if node["id"] not in start_ids:
            continue
        if node["type"] not in cpp_types:
            continue
        proj = Path(node_dir(node))
        if not (proj / "CMakeLists.txt").is_file():
            raise SystemExit(f"No CMakeLists.txt in {proj}")
        if not force and not cpp_node_needs_build(
            node, synced_dirs=synced_dirs, force=force
        ):
            print(f"  skip build {node['id']} (scaffold unchanged, binary present)")
            continue
        print(f"Building {node['id']} in {proj}…")
        run_cmd([str(build_sh), "--node-dir", str(proj)])
        binary_name = Path(node["binary"]).name
        node["binary"] = str(proj / "install" / "bin" / binary_name)
        state_changed = True

    if state_changed:
        write_state(paths.state_path, state)
        print(f"Updated {paths.state_path}")
    return 0


def cmd_allocate(args: argparse.Namespace) -> int:
    st_path = Path(args.state).expanduser().resolve()
    state = load_state(st_path)
    paths = paths_from_state(st_path, state)
    reserved = collect_reserved_ports(
        paths.workspace_dir, exclude_root=paths.pipeline_root, host=args.host
    )
    deploy = allocate_ports(state, host=args.host, reserved=reserved)
    out = Path(args.output) if args.output else paths.deploy_path
    deploy["_deploy_path"] = str(out)
    _write_deploy_env(out, deploy)
    print(f"Wrote {out}")
    for nid, url in deploy["urls"].items():
        print(f"  {nid}: {url}")
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    if args.state:
        st_path = Path(args.state).expanduser().resolve()
    else:
        workspace = workspace_from_args(args)
        if workspace is None:
            raise SystemExit("cmd_start requires --state or --workspace-dir with --pipeline-id")
        pipeline_id = require_pipeline_id(args)
        paths = resolve_pipeline_paths(workspace, pipeline_id)
        st_path = paths.state_path
    state = load_state(st_path)
    state["_state_path"] = str(st_path)
    paths = paths_from_state(st_path, state)

    stop_pipeline(paths)

    # Recompute reuse plan after stop so catalog reflects remaining providers.
    force_url = None
    for n in state.get("nodes") or []:
        if n.get("type") == "image_publisher" and (n.get("reused_from") or {}).get(
            "reason"
        ) == "forced_image_publisher_url":
            force_url = n.get("url")
            break
    # Prefer CLI if present
    cli_url = (getattr(args, "image_publisher_url", None) or "").strip().rstrip("/") or None
    apply_reuse_plan(
        state,
        paths.workspace_dir,
        no_reuse=bool(getattr(args, "no_reuse", False)),
        force_image_publisher_url=cli_url or force_url,
    )
    write_state(st_path, state)

    deploy_path = (
        Path(args.deploy_env).expanduser().resolve()
        if args.deploy_env
        else paths.deploy_path
    )
    host = args.host
    reserved = collect_reserved_ports(
        paths.workspace_dir, exclude_root=paths.pipeline_root, host=host
    )
    deploy: dict[str, Any] | None = None
    if deploy_path.is_file():
        deploy = json.loads(deploy_path.read_text(encoding="utf-8"))
        # Refresh reuse URLs into deploy
        for nid, url in node_reuse.reuse_url_map(state).items():
            deploy.setdefault("urls", {})[nid] = url
        # Drop ports for non-start nodes
        start_ids = node_reuse.start_node_ids(state)
        ports = deploy.get("ports") or {}
        deploy["ports"] = {k: v for k, v in ports.items() if k in start_ids}
        if not deploy_start_ports_usable(deploy, state, host=host):
            print("deploy.env start ports unavailable; reallocating…")
            deploy = None
    if deploy is None:
        deploy = allocate_ports(state, host=host, reserved=reserved)
    _write_deploy_env(deploy_path, deploy)
    deploy["_deploy_path"] = str(deploy_path)

    session_file = Path(args.session_file) if args.session_file else paths.session_path
    log_dir = Path(args.log_dir) if args.log_dir else paths.log_dir
    start_pipeline(
        state,
        deploy,
        session_file=session_file,
        log_dir=log_dir,
        paths=paths,
        host=host,
    )
    return 0


def cmd_deploy(args: argparse.Namespace) -> int:
    ensure_workspace_required(args)
    pipeline_id = require_pipeline_id(args)
    paths = resolve_pipeline_paths(require_workspace_from_args(args), pipeline_id)
    st_path = paths.state_path

    recipe_name = args.recipe
    if st_path.is_file() and not recipe_name:
        recipe_name = load_state(st_path).get("recipe")
    if not recipe_name:
        raise SystemExit("--recipe is required when pipeline.state.json does not exist")

    existing_state = load_state(st_path) if st_path.is_file() else None
    rtsp = resolve_rtsp_url(
        cli_url=args.rtsp_url,
        video_stream_json=getattr(args, "video_stream_json", None),
        state=existing_state,
        recipe_name=recipe_name,
        rtsp_host=args.rtsp_host,
    )

    need_init = not st_path.is_file()
    if st_path.is_file():
        existing = load_state(st_path)
        if existing.get("recipe") != recipe_name:
            need_init = True

    rtsp_changed = False
    if st_path.is_file():
        existing = load_state(st_path)
        if existing.get("rtsp_url") != rtsp:
            rtsp_changed = True

    no_reuse = bool(getattr(args, "no_reuse", False))
    force_url = (
        (getattr(args, "image_publisher_url", None) or "").strip().rstrip("/") or None
    )

    if need_init:
        init_args = argparse.Namespace(
            workspace_dir=str(paths.workspace_dir),
            pipeline_id=paths.pipeline_id,
            recipe=recipe_name,
            rtsp_url=rtsp,
            rtsp_host=args.rtsp_host,
            video_stream_json=getattr(args, "video_stream_json", None),
            model_garden_dir=getattr(args, "model_garden_dir", None),
            model_garden_local_json=getattr(args, "model_garden_local_json", None),
            force=False,
            yolox_model=args.yolox_model,
            rtmpose_model=args.rtmpose_model,
            image_publisher_url=force_url,
            no_reuse=no_reuse,
        )
        cmd_init(init_args)
    elif rtsp_changed:
        state = load_state(st_path)
        state["rtsp_url"] = rtsp
        write_state(st_path, state)

    state = load_state(st_path)
    recipe = load_recipe(recipe_name)
    force_build = bool(args.build)

    # Fast path: whole session healthy and no forced restart/rebuild.
    force_restart = bool(getattr(args, "restart", False)) or need_init or rtsp_changed
    if not force_restart and not force_build:
        scaffold_root = skill_dir() / "assets" / "scaffold"
        for rn in recipe.get("nodes") or []:
            src = scaffold_root / rn["scaffold"]
            dst = paths.pipeline_root / rn["dir"]
            if scaffold_differs(src, dst):
                force_restart = True
                break

    if (
        not force_restart
        and not force_build
        and not no_reuse
        and session_is_healthy(
            paths, state, recipe_name=recipe_name, rtsp_url=rtsp
        )
    ):
        print("Pipeline up to date and healthy; reusing running session.")
        register_pipeline(paths, recipe_name)
        persist_workspace_dir(paths.workspace_dir)
        _print_workspace_dir(paths.workspace_dir)
        _print_session_viewers(paths.session_path)
        _print_deploy_done()
        return 0

    # Stop this pipeline's owned nodes (refcount-aware) before planning.
    stop_pipeline(paths)

    state = load_state(st_path)
    print("Detecting node reuse plan…")
    apply_reuse_plan(
        state,
        paths.workspace_dir,
        no_reuse=no_reuse,
        force_image_publisher_url=force_url,
    )
    write_state(st_path, state)

    only_dirs = start_dirs_for_recipe(state, recipe)
    synced_dirs = copy_scaffolds(
        paths.pipeline_root,
        recipe,
        force=force_build or need_init,
        only_dirs=only_dirs or None,
    )
    if synced_dirs:
        setup_inference_params(paths.pipeline_root, recipe)

    need_cpp = inference_nodes_need_build(
        state, synced_dirs=synced_dirs, force=force_build
    )
    need_pip = python_nodes_need_pip(state, synced_dirs=synced_dirs, force=force_build)

    if force_build or need_cpp or need_pip:
        build_args = argparse.Namespace(
            workspace_dir=str(paths.workspace_dir),
            pipeline_id=paths.pipeline_id,
            force=force_build,
            synced_dirs=synced_dirs,
        )
        cmd_build(build_args)
        state = load_state(st_path)

    alloc_args = argparse.Namespace(
        state=str(st_path),
        output=str(paths.deploy_path),
        host=args.host,
    )
    cmd_allocate(alloc_args)

    # start without calling stop again (already stopped)
    state = load_state(st_path)
    state["_state_path"] = str(st_path)
    deploy = json.loads(paths.deploy_path.read_text(encoding="utf-8"))
    deploy["_deploy_path"] = str(paths.deploy_path)
    start_pipeline(
        state,
        deploy,
        session_file=paths.session_path,
        log_dir=paths.log_dir,
        paths=paths,
        host=args.host,
    )
    register_pipeline(paths, load_state(st_path).get("recipe", recipe_name))
    persist_workspace_dir(paths.workspace_dir)
    return 0


def _health_ok_url(url: str) -> bool:
    if not url:
        return False
    try:
        req = urllib.request.Request(url.rstrip("/") + "/health")
        with urllib.request.urlopen(req, timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def _orphan_prefix_from_args(args: argparse.Namespace) -> str | None:
    pipeline_id = getattr(args, "pipeline_id", None)
    if pipeline_id:
        return f"{pipeline_id}_"
    return None


def _print_orphan_rows(rows: list[dict[str, Any]], *, as_json: bool, prefix: str | None) -> None:
    if as_json:
        print(
            json.dumps(
                {
                    "orphans": rows,
                    "count": len(rows),
                    "pipeline_id_prefix": prefix,
                },
                indent=2,
            )
        )
        return
    if not rows:
        scope = f" (prefix={prefix})" if prefix else ""
        print(f"No orphan pipeline nodes found{scope}.")
        return
    for r in rows:
        pid_s = r["pid"] if r.get("pid") is not None else "-"
        port_s = r.get("port") if r.get("port") is not None else "-"
        print(
            f"{r['id']:<24} pid={pid_s}  port={port_s}  "
            f"source={r.get('source', '?')}"
        )


def cmd_status(args: argparse.Namespace) -> int:
    prune = bool(getattr(args, "prune", False))
    as_json = bool(getattr(args, "json", False))

    if getattr(args, "orphans", False):
        prefix = _orphan_prefix_from_args(args)
        cooper_nodes = _load_cooper_nodes()
        rows = cooper_nodes.discover_all_orphan_nodes(prefix)
        _print_orphan_rows(rows, as_json=as_json, prefix=prefix)
        return 0

    if getattr(args, "all", False):
        workspace = require_workspace_from_args(args)
        pipelines_out: list[dict[str, Any]] = []
        all_rows: list[dict[str, Any]] = []
        for pid in list_pipeline_ids(workspace):
            paths = resolve_pipeline_paths(workspace, pid)
            if not paths.session_path.is_file():
                continue
            rows, data = _status_rows_for_session(paths.session_path, prune=prune)
            all_rows.extend(rows)
            pipelines_out.append(
                {
                    "pipeline_id": pid,
                    "recipe": data.get("recipe"),
                    "session": str(paths.session_path),
                    "nodes": rows,
                }
            )
        if as_json:
            print(json.dumps({"workspace": str(workspace), "pipelines": pipelines_out}, indent=2))
        elif not all_rows:
            print("No pipeline nodes in any session.")
        else:
            for block in pipelines_out:
                label = block["pipeline_id"]
                print(f"[{label}] recipe={block.get('recipe')}")
                for r in block["nodes"]:
                    pid_s = r["pid"] if r.get("pid") is not None else "-"
                    act = r.get("action") or ""
                    print(
                        f"  {r['id']:<16} {r['state']:<14} action={act or '-':<12} "
                        f"pid={pid_s}  port={r.get('port', '-')}  health={r.get('health', 'n/a')}"
                    )
        return 0

    if args.state:
        st_path = Path(args.state).expanduser().resolve()
        paths = paths_from_state(st_path, load_state(st_path))
        session_file = paths.session_path
    else:
        workspace = workspace_from_args(args)
        if workspace is None:
            raise SystemExit(
                "--workspace-dir and --pipeline-id are required (or --state, or --all)"
            )
        paths = resolve_pipeline_paths(workspace, require_pipeline_id(args))
        session_file = paths.session_path

    rows, data = _status_rows_for_session(session_file, prune=prune)
    if as_json:
        print(
            json.dumps(
                {
                    "session": str(session_file) if session_file.is_file() else None,
                    "pipeline_id": data.get("pipeline_id"),
                    "recipe": data.get("recipe"),
                    "nodes": rows,
                },
                indent=2,
            )
        )
    elif not rows:
        print("No pipeline nodes in session or pidfiles.")
    else:
        for r in rows:
            pid_s = r["pid"] if r.get("pid") is not None else "-"
            src = r.get("source", "session")
            act = r.get("action") or "-"
            print(
                f"{r['id']:<16} {r['state']:<14} action={act:<12} pid={pid_s}  "
                f"port={r.get('port', '-')}  health={r.get('health', 'n/a')}  "
                f"source={src}"
            )
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    node_ids = set(args.node_id or [])

    if getattr(args, "orphans", False):
        if getattr(args, "all", False):
            raise SystemExit("--orphans cannot be combined with --all")
        if node_ids:
            raise SystemExit("--node-id cannot be combined with --orphans")

        prefix = _orphan_prefix_from_args(args)
        cooper_nodes = _load_cooper_nodes()

        workspace = workspace_from_args(args)
        pipeline_id = getattr(args, "pipeline_id", None)
        if workspace is not None and pipeline_id:
            paths = resolve_pipeline_paths(workspace, pipeline_id)
            stop_pipeline(paths, None)

        result = cooper_nodes.stop_orphan_nodes(prefix)
        stopped = result.get("stopped") or []
        skipped = result.get("skipped") or []
        print(f"Stopped {len(stopped)} orphan node(s).")
        if skipped:
            print(f"Skipped {len(skipped)} node(s) without pid (port-only discovery).")
        return 0

    if getattr(args, "all", False):
        stop_all_pipelines(require_workspace_from_args(args))
        return 0

    workspace = workspace_from_args(args)
    if workspace is None:
        raise SystemExit("--workspace-dir and --pipeline-id are required (or --all)")
    paths = resolve_pipeline_paths(workspace, require_pipeline_id(args))
    stop_pipeline(paths, node_ids or None)
    return 0


def running_recipe_ids(workspace: Path) -> dict[str, str]:
    """Map pipeline_id -> recipe id for sessions that look alive (any start pid or reuse health)."""
    workspace = workspace.expanduser().resolve()
    out: dict[str, str] = {}
    cooper_nodes = _load_cooper_nodes()
    for pid in list_pipeline_ids(workspace):
        paths = resolve_pipeline_paths(workspace, pid)
        if not paths.session_path.is_file():
            continue
        try:
            session = json.loads(paths.session_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        alive = False
        for n in session.get("nodes") or []:
            action = n.get("action") or node_reuse.ACTION_START
            if action == node_reuse.ACTION_SKIP_VIEWER:
                continue
            if action == node_reuse.ACTION_REUSE:
                if _health_ok_url(str(n.get("url") or "")):
                    alive = True
                    break
            elif cooper_nodes.pid_alive(n.get("pid")):
                alive = True
                break
        if not alive:
            continue
        recipe = session.get("recipe")
        if not recipe and paths.state_path.is_file():
            try:
                recipe = load_state(paths.state_path).get("recipe")
            except SystemExit:
                recipe = None
        if recipe:
            out[pid] = str(recipe)
    return out


def resolve_deploy_set(
    requested: list[str],
    *,
    workspace: Path | None = None,
) -> dict[str, Any]:
    """Fold a user-requested recipe list into deploy vs covered (same-request + running)."""
    rows = load_all_recipes()
    coverage = recipe_coverage(rows)
    known = {r["id"] for r in rows}
    req = []
    unknown = []
    seen: set[str] = set()
    for raw in requested:
        rid = str(raw).strip()
        if not rid or rid in seen:
            continue
        seen.add(rid)
        if rid not in known:
            unknown.append(rid)
        else:
            req.append(rid)

    covered_by = coverage["covered_by"]
    running_by_pipeline = running_recipe_ids(workspace) if workspace is not None else {}
    running_recipes = sorted(set(running_by_pipeline.values()))

    # Parents available for coverage: other names in this request OR already running.
    available_parents = set(req) | set(running_recipes)

    deploy: list[str] = []
    covered: dict[str, str] = {}
    already_running: dict[str, list[str]] = {}
    for rid in req:
        # Exact recipe already running somewhere → no new deploy.
        owners = sorted(p for p, r in running_by_pipeline.items() if r == rid)
        if owners:
            already_running[rid] = owners
            continue
        parents = [p for p in covered_by.get(rid, []) if p in available_parents]
        if parents:
            # Prefer a parent that is already running, else one in the request.
            running_parents = [p for p in parents if p in running_recipes]
            pick_from = running_parents or parents
            covered[rid] = sorted(pick_from)[0]
        else:
            deploy.append(rid)

    return {
        "requested": req,
        "unknown": unknown,
        "deploy": sorted(deploy),
        "covered": dict(sorted(covered.items())),
        "already_running": {k: already_running[k] for k in sorted(already_running)},
        "running": running_by_pipeline,
        "covers": coverage["covers"],
        "covered_by": covered_by,
    }


def cmd_list_recipes(args: argparse.Namespace) -> int:
    rows = load_all_recipes()
    coverage = recipe_coverage(rows)
    for r in rows:
        rid = r["id"]
        r["covers"] = coverage["covers"].get(rid) or []
        r["covered_by"] = coverage["covered_by"].get(rid) or []
    as_json = bool(getattr(args, "json", False))
    resolve_raw = (getattr(args, "resolve", None) or "").strip()
    workspace = workspace_from_args(args) if hasattr(args, "workspace_dir") else None
    if workspace is None and getattr(args, "workspace_dir", None):
        workspace = Path(str(args.workspace_dir)).expanduser().resolve()

    if resolve_raw:
        requested = [x for x in re.split(r"[,:\s]+", resolve_raw) if x]
        # For "all", expand to full catalog ids.
        if requested == ["all"] or requested == ["*"]:
            requested = [r["id"] for r in rows]
        resolved = resolve_deploy_set(requested, workspace=workspace)
        if as_json:
            print(json.dumps(resolved, indent=2))
        else:
            print("Requested: " + ", ".join(resolved["requested"] or ["(none)"]))
            if resolved["unknown"]:
                print("Unknown:   " + ", ".join(resolved["unknown"]))
            if resolved.get("running"):
                print(
                    "Running:   "
                    + ", ".join(
                        f"{pid}={recipe}"
                        for pid, recipe in sorted(resolved["running"].items())
                    )
                )
            print("Deploy:    " + ", ".join(resolved["deploy"] or ["(none)"]))
            if resolved.get("already_running"):
                print("Already running (show to user; skip redeploy):")
                for rid, owners in resolved["already_running"].items():
                    print(f"  {rid}  ← pipeline_id {', '.join(owners)}")
            if resolved["covered"]:
                print("Covered (show to user; no separate session):")
                for short, parent in resolved["covered"].items():
                    via = "running" if parent in (resolved.get("running") or {}).values() else "request"
                    print(f"  {short}  ← covered by {parent} ({via})")
            else:
                print("Covered:   (none)")
        return 0

    if as_json:
        print(
            json.dumps(
                {
                    "recipes": rows,
                    "count": len(rows),
                    "coverage": {
                        "deploy_all_recommended": coverage["deploy_all_recommended"],
                        "subsumed_by_longer": coverage["subsumed_by_longer"],
                        "covers": coverage["covers"],
                        "covered_by": coverage["covered_by"],
                    },
                },
                indent=2,
            )
        )
    elif not rows:
        print(f"No recipes under {recipes_dir()}")
    else:
        for r in rows:
            print(
                f"{r['id']:<18} nodes={r['node_count']}  "
                f"chain={r['inference_chain']:<24} {r['nodes']}"
            )
            if r.get("description"):
                print(f"  {r['description']}")
            if r.get("covers"):
                print(f"  covers: {', '.join(r['covers'])}")
            if r.get("covered_by"):
                print(f"  covered_by: {', '.join(r['covered_by'])}")
        print()
        print(
            "Deploy-all recommended (covers catalog via NodeKey reuse): "
            + ", ".join(coverage["deploy_all_recommended"])
        )
        if coverage["subsumed_by_longer"]:
            print(
                "Subsumed short recipes (show to user; do not deploy separately): "
                + ", ".join(coverage["subsumed_by_longer"])
            )
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    ensure_workspace_required(args)
    workspace = require_workspace_from_args(args)
    reg = load_registry(workspace)
    ids = list_pipeline_ids(workspace)
    as_json = bool(getattr(args, "json", False))
    cooper_nodes = _load_cooper_nodes()

    def session_running(session_path: Path) -> bool:
        if not session_path.is_file():
            return False
        data = json.loads(session_path.read_text(encoding="utf-8"))
        return any(cooper_nodes.pid_alive(n.get("pid")) for n in data.get("nodes") or [])

    rows: list[dict[str, Any]] = []

    for pid in ids:
        paths = resolve_pipeline_paths(workspace, pid)
        info = (reg.get("pipelines") or {}).get(pid, {})
        recipe = info.get("recipe")
        if paths.state_path.is_file():
            recipe = recipe or load_state(paths.state_path).get("recipe")
        rows.append(
            {
                "pipeline_id": pid,
                "recipe": recipe,
                "state": str(paths.state_path),
                "running": session_running(paths.session_path),
            }
        )

    if as_json:
        print(json.dumps({"workspace": str(workspace), "pipelines": rows}, indent=2))
    elif not rows:
        print(f"No pipelines under {workspace}")
    else:
        for r in rows:
            run_s = "running" if r["running"] else "stopped"
            print(f"{r['pipeline_id']:<20} recipe={r.get('recipe', '-'):<16} {run_s}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cooper pipeline runtime")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Copy scaffolds and write pipeline.state.json")
    add_workspace_dir_args(p_init, required=True)
    p_init.add_argument("--pipeline-id", required=True, help="Pipeline id under workspace")
    p_init.add_argument("--recipe", required=True)
    p_init.add_argument("--rtsp-url", default=None)
    p_init.add_argument("--rtsp-host", default="127.0.0.1")
    add_deploy_input_args(p_init)
    p_init.add_argument("--force", action="store_true")
    p_init.add_argument("--yolox-model", default=None)
    p_init.add_argument("--rtmpose-model", default=None)
    add_image_publisher_args(p_init)

    p_build = sub.add_parser("build", help="pip install + cmake build inference nodes")
    add_workspace_dir_args(p_build, required=True)
    p_build.add_argument("--pipeline-id", required=True)
    p_build.add_argument("--force", action="store_true", help="Force rebuild all nodes")

    p_alloc = sub.add_parser("allocate", help="Assign ports 9000-9999")
    p_alloc.add_argument("--state", required=True)
    p_alloc.add_argument("--output", default=None)
    p_alloc.add_argument("--host", default="127.0.0.1")

    p_start = sub.add_parser("start", help="Start nodes from state + deploy.env")
    add_workspace_dir_args(p_start)
    p_start.add_argument("--pipeline-id", default=None, help="Required with --workspace-dir")
    p_start.add_argument("--state", default=None)
    p_start.add_argument("--deploy-env", default=None)
    p_start.add_argument("--session-file", default=None)
    p_start.add_argument("--log-dir", default=None)
    p_start.add_argument("--host", default="127.0.0.1")
    add_image_publisher_args(p_start)

    p_deploy = sub.add_parser("deploy", help="init/build/allocate/start orchestration")
    add_workspace_dir_args(p_deploy, required=True)
    p_deploy.add_argument("--pipeline-id", required=True, help="Pipeline id under workspace")
    p_deploy.add_argument("--recipe", default=None)
    p_deploy.add_argument("--rtsp-url", default=None)
    p_deploy.add_argument("--rtsp-host", default="127.0.0.1")
    add_deploy_input_args(p_deploy)
    p_deploy.add_argument("--host", default="127.0.0.1")
    p_deploy.add_argument("--build", action="store_true", help="Force rebuild all nodes")
    p_deploy.add_argument(
        "--restart",
        action="store_true",
        help="Stop and restart even when build is skipped and session is healthy",
    )
    p_deploy.add_argument("--yolox-model", default=None)
    p_deploy.add_argument("--rtmpose-model", default=None)
    add_image_publisher_args(p_deploy)

    p_stop = sub.add_parser("stop", help="Stop pipeline node(s)")
    add_workspace_dir_args(p_stop)
    p_stop.add_argument("--pipeline-id", default=None, help="Required unless --all")
    p_stop.add_argument("--all", action="store_true", help="Stop every pipeline in workspace")
    p_stop.add_argument("--node-id", action="append", default=[])
    p_stop.add_argument(
        "--orphans",
        action="store_true",
        help="Stop discovered orphan nodes (device-wide, or scoped with --pipeline-id)",
    )

    p_status = sub.add_parser("status", help="Report pipeline node status")
    add_workspace_dir_args(p_status)
    p_status.add_argument("--pipeline-id", default=None, help="Required with --workspace-dir")
    p_status.add_argument("--state", default=None)
    p_status.add_argument("--all", action="store_true")
    p_status.add_argument("--json", action="store_true")
    p_status.add_argument("--prune", action="store_true")
    p_status.add_argument(
        "--orphans",
        action="store_true",
        help="List discovered orphan nodes (device-wide, or filter with --pipeline-id)",
    )

    p_list = sub.add_parser("list", help="List pipelines in a workspace")
    add_workspace_dir_args(p_list, required=True)
    p_list.add_argument("--json", action="store_true")

    p_list_recipes = sub.add_parser("list-recipes", help="List built-in recipe catalog")
    add_workspace_dir_args(p_list_recipes, required=False)
    p_list_recipes.add_argument("--json", action="store_true")
    p_list_recipes.add_argument(
        "--resolve",
        default=None,
        metavar="IDS",
        help="Comma/space-separated recipe ids (or 'all') to fold into deploy vs covered",
    )

    args = parser.parse_args(argv)
    handlers = {
        "init": cmd_init,
        "build": cmd_build,
        "allocate": cmd_allocate,
        "start": cmd_start,
        "deploy": cmd_deploy,
        "stop": cmd_stop,
        "status": cmd_status,
        "list": cmd_list,
        "list-recipes": cmd_list_recipes,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

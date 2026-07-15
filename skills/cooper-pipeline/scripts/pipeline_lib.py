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

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore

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
WORKSPACE_DIR_FILENAME = ".workspace_dir"
DEFAULT_WORKSPACE_DIR = Path.home() / "cooper_pipelines"
_WORKSPACE_ARTIFACT_DIRS = frozenset(
    {"install", "build", "params", "__pycache__", ".git"}
)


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
    if rtsp_host == "127.0.0.1":
        return url.replace("localhost", "127.0.0.1")
    if rtsp_host == "localhost":
        return url.replace("127.0.0.1", "localhost")
    m = re.match(r"^(rtsp://)([^:/]+)(:\d+)?(/.*)?$", url)
    if not m:
        return url
    port = m.group(3) or f":{DEFAULT_RTSP_PORT}"
    path = m.group(4) or ""
    return f"{m.group(1)}{rtsp_host}{port}{path}"


def _url_from_preview_entry(entry: dict[str, Any], rtsp_host: str) -> str | None:
    urls = entry.get("urls") or {}
    url = urls.get("localhost") or urls.get("end0")
    if url:
        return _rewrite_rtsp_host(str(url), rtsp_host)
    return None


def _derive_rtsp_from_video_info(
    video_info: dict[str, Any], *, rtsp_host: str
) -> str:
    previews = video_info.get("preview_streams") or []
    if not previews:
        raise SystemExit("video_stream JSON: preview_streams empty")

    canvases = video_info.get("analysis_canvases") or []
    chosen: dict[str, Any] | None = None
    if canvases:
        target_res = canvases[0].get("resolution")
        for ps in previews:
            if ps.get("resolution") == target_res:
                chosen = ps
                break
        if chosen is None:
            # VCA canvas is often 720x480; default dual-stream preview is stream B (720p).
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
            if entry.get("stream") == "B" or entry.get("path") == "/stream2":
                url = _url_from_preview_entry(entry, rtsp_host)
                if url:
                    return url
        for entry in streams:
            url = _url_from_preview_entry(entry, rtsp_host)
            if url:
                return url

    urls = preview.get("urls") or {}
    for key in ("localhost", "end0"):
        raw = urls.get(key)
        if raw:
            return _rewrite_rtsp_host(str(raw), rtsp_host)

    video_info = data.get("video_info") or {}
    if video_info.get("stream_active") and video_info.get("preview_streams"):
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
    return {
        "id": data.get("id") or path.stem,
        "description": data.get("description") or "",
        "node_count": len(nodes),
        "nodes": " + ".join(str(n.get("id", "?")) for n in nodes),
        "inference_chain": " → ".join(str(n.get("id", "?")) for n in inference) or "-",
        "models": sorted((data.get("models") or {}).keys()),
        "file": str(path.name),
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
    path = node.get("node_dir") or node.get("project_dir")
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


def require_pipeline_id(args: argparse.Namespace) -> str:
    pid = getattr(args, "pipeline_id", None)
    if not pid or not str(pid).strip():
        raise SystemExit("--pipeline-id is required")
    return str(pid).strip()


def resolve_pipeline_paths(workspace: Path, pipeline_id: str) -> PipelinePaths:
    workspace = workspace.expanduser().resolve()
    pipeline_id = pipeline_id.strip()
    if not pipeline_id:
        raise SystemExit("--pipeline-id is required")
    pipeline_root = workspace / pipeline_id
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
    return f"{paths.pipeline_id}_{logical_id}"


def resolve_stop_node_id(paths: PipelinePaths, node_id: str) -> str:
    prefix = f"{paths.pipeline_id}_"
    if node_id.startswith(prefix):
        return node_id
    return runtime_node_id(paths, node_id)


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


def collect_reserved_ports(workspace: Path, *, exclude_root: Path | None = None) -> set[int]:
    reserved: set[int] = set()
    workspace = workspace.expanduser().resolve()
    exclude_root = exclude_root.resolve() if exclude_root else None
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
        for port in (data.get("ports") or {}).values():
            if isinstance(port, int):
                reserved.add(port)
    return reserved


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


def stop_pipeline(paths: PipelinePaths, node_ids: set[str] | None = None) -> None:
    """Stop one pipeline. node_ids are logical ids when paths.use_runtime_prefix."""
    cooper_nodes = _load_cooper_nodes()
    session_file = paths.session_path
    if not session_file.is_file():
        prefix = f"{paths.pipeline_id}_"
        for row in cooper_nodes.discover_pidfile_nodes():
            nid = row.get("id") or ""
            if nid.startswith(prefix):
                _stop_one_node(cooper_nodes, nid, row.get("pid"))
        return

    data = json.loads(session_file.read_text(encoding="utf-8"))
    nodes = list(data.get("nodes") or [])
    if node_ids is None:
        for n in reversed(nodes):
            runtime_id = n.get("runtime_id") or n.get("id")
            _stop_one_node(cooper_nodes, runtime_id, n.get("pid"))
        time.sleep(0.3)
        session_file.unlink(missing_ok=True)
        print(f"Pipeline session cleared: {session_file}")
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
            _stop_one_node(cooper_nodes, runtime_id, n.get("pid"))
            stopped_runtime.add(runtime_id)
        else:
            remaining.append(n)

    for nid in sorted(node_ids):
        runtime_id = resolve_stop_node_id(paths, nid)
        if runtime_id in stopped_runtime:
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


def stop_all_pipelines(workspace: Path) -> None:
    workspace = workspace.expanduser().resolve()
    for pid in list_pipeline_ids(workspace):
        paths = resolve_pipeline_paths(workspace, pid)
        if paths.session_path.is_file():
            stop_pipeline(paths)


def load_state(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise SystemExit(f"Pipeline state not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data.get("nodes"):
        raise SystemExit(f"Invalid pipeline state (need nodes[]): {path}")
    for node in data["nodes"]:
        if node.get("project_dir") and not node.get("node_dir"):
            node["node_dir"] = node["project_dir"]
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
    pipeline_root: Path, recipe: dict[str, Any], force: bool
) -> set[str]:
    """Sync skill scaffolds into workspace. Returns dir names that were copied."""
    scaffold_root = skill_dir() / "assets" / "scaffold"
    copied_keys: set[tuple[str, str]] = set()
    updated_dirs: set[str] = set()

    for rn in recipe["nodes"]:
        sc = rn["scaffold"]
        dir_name = rn["dir"]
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
        shutil.copytree(src, dst)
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
    for node in state.get("nodes") or []:
        if node.get("type") in ("inference_first", "inference_next"):
            if inference_node_needs_build(node, synced_dirs=synced_dirs, force=False):
                return True
    return False


def python_nodes_need_pip(
    state: dict[str, Any], *, synced_dirs: set[str], force: bool = False
) -> bool:
    if force:
        return True
    for node in state.get("nodes") or []:
        if node.get("type") in ("image_publisher", "display"):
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
    return all(r.get("state") == "running" and r.get("health") == "ok" for r in rows)


def _print_session_viewers(session_file: Path) -> None:
    if not session_file.is_file():
        return
    data = json.loads(session_file.read_text(encoding="utf-8"))
    for n in data.get("nodes") or []:
        if n.get("type") == "display":
            url = n.get("url") or ""
            if url:
                print(f"Viewer: {url}/  (MJPEG auto-reconnect)")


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
) -> dict[str, Any]:
    nodes = state.get("nodes") or []
    used: set[int] = set(reserved or ())
    ports: dict[str, int] = {}
    urls: dict[str, str] = {}
    next_port = PORT_MIN

    for node in nodes:
        nid = node["id"]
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

    return {
        "host": host,
        "ports": ports,
        "urls": urls,
        "rtsp_url": state.get("rtsp_url"),
        "pipeline_root": state.get("pipeline_root"),
        "pipeline_id": state.get("pipeline_id"),
        "workspace_dir": state.get("workspace_dir"),
        "recipe": state.get("recipe"),
    }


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
) -> None:
    if proc is not None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
    tail = _tail_log_file(log_file)
    raise SystemExit(
        f"{headline}\nLog: {log_file}\n--- log tail ---\n{tail}\n--- end log ---\n"
        "Use deploy_pipeline.sh / start_pipeline.sh — do not hand-craft node CLI."
    )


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

    def url_for(nid: str) -> str:
        return urls.get(nid, f"http://{host}:{ports[nid]}")

    for nid in order:
        node = nodes[nid]
        ntype = node["type"]
        port = ports[nid]
        cfg = node.get("config") or {}
        upstream = node.get("upstream") or {}
        runtime_id = runtime_node_id(paths, nid)
        log_file = log_dir / f"{nid}.log"
        lf = open(log_file, "w", encoding="utf-8")

        if ntype == "image_publisher":
            if not rtsp_url:
                raise SystemExit("rtsp_url required for image_publisher")
            entry = node.get("entry") or "python3 main.py"
            cmd = entry.split() + [
                "--rtsp-url",
                rtsp_url,
                "--listen-port",
                str(port),
            ]
            if "buffer_frames" in cfg:
                cmd += ["--buffer-frames", str(cfg["buffer_frames"])]
            if cfg.get("publish_every_n") is not None:
                cmd += ["--publish-every-n", str(cfg["publish_every_n"])]
            cwd = node_dir(node)
        elif ntype == "display":
            entry = node.get("entry") or "python3 main.py"
            cmd = entry.split() + ["--listen-port", str(port)]
            if upstream.get("images"):
                cmd += ["--upstream-images-url", url_for(upstream["images"])]
            if upstream.get("inference"):
                cmd += ["--upstream-inference-url", url_for(upstream["inference"])]
            cwd = node_dir(node)
        elif ntype in ("inference_first", "inference_next"):
            binary = node.get("binary")
            if not binary or not Path(binary).is_file():
                raise SystemExit(f"Missing binary for {nid}: {binary}")
            cmd = [binary, "--listen-port", str(port)]
            if upstream.get("images"):
                cmd += ["--upstream-images-url", url_for(upstream["images"])]
            if upstream.get("inference"):
                cmd += ["--upstream-inference-url", url_for(upstream["inference"])]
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
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=lf, stderr=subprocess.STDOUT)
        time.sleep(0.5)
        if proc.poll() is not None:
            lf.close()
            _node_start_failure(
                nid,
                log_file,
                f"Node {nid} exited immediately (exit {proc.returncode}).",
            )

        base = url_for(nid)
        infer_timeout = 30.0 if ntype in ("inference_first", "inference_next") else 30.0
        if not health_ok(base, timeout=infer_timeout):
            lf.flush()
            lf.close()
            _node_start_failure(
                nid,
                log_file,
                f"Health check failed for {nid} at {base}/health",
                proc=proc,
            )
        lf.close()

        session_nodes.append(
            {
                "logical_id": nid,
                "runtime_id": runtime_id,
                "id": runtime_id,
                "type": ntype,
                "pid": proc.pid,
                "port": port,
                "url": base,
                "log": str(log_file),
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
    print(f"Session written: {session_file}")
    for n in session_nodes:
        if n["type"] == "display":
            print(f"Viewer: {n['url']}/  (MJPEG auto-reconnect)")
    _print_workspace_dir(paths.workspace_dir)
    _print_deploy_done()
    return session_nodes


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
    if explicit_sync is None:
        synced_dirs: set[str] = set()
        recipe_name = state.get("recipe")
        if recipe_name:
            recipe = load_recipe(recipe_name)
            synced_dirs = copy_scaffolds(paths.pipeline_root, recipe, force=force)
            if synced_dirs:
                setup_inference_params(paths.pipeline_root, recipe)
    else:
        synced_dirs = set(explicit_sync)

    py_nodes = [n for n in state["nodes"] if n["type"] in ("image_publisher", "display")]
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
    for node in state["nodes"]:
        if node["type"] not in ("inference_first", "inference_next"):
            continue
        proj = Path(node_dir(node))
        if not (proj / "CMakeLists.txt").is_file():
            raise SystemExit(f"No CMakeLists.txt in {proj}")
        if not force and not inference_node_needs_build(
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
    reserved = collect_reserved_ports(paths.workspace_dir, exclude_root=paths.pipeline_root)
    deploy = allocate_ports(state, host=args.host, reserved=reserved)
    out = Path(args.output) if args.output else paths.deploy_path
    deploy["_deploy_path"] = str(out)
    out.write_text(json.dumps({k: v for k, v in deploy.items() if not k.startswith("_")}, indent=2) + "\n")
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

    deploy_path = (
        Path(args.deploy_env).expanduser().resolve()
        if args.deploy_env
        else paths.deploy_path
    )
    if not deploy_path.is_file():
        raise SystemExit(f"deploy.env not found: {deploy_path}")
    deploy = json.loads(deploy_path.read_text(encoding="utf-8"))
    deploy["_deploy_path"] = str(deploy_path)

    session_file = Path(args.session_file) if args.session_file else paths.session_path
    log_dir = Path(args.log_dir) if args.log_dir else paths.log_dir
    start_pipeline(
        state,
        deploy,
        session_file=session_file,
        log_dir=log_dir,
        paths=paths,
        host=args.host,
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
        )
        cmd_init(init_args)
    elif rtsp_changed:
        state = load_state(st_path)
        state["rtsp_url"] = rtsp
        write_state(st_path, state)

    state = load_state(st_path)
    recipe = load_recipe(recipe_name)
    force_build = bool(args.build)
    synced_dirs = copy_scaffolds(
        paths.pipeline_root, recipe, force=force_build or need_init
    )
    if synced_dirs:
        setup_inference_params(paths.pipeline_root, recipe)

    need_cpp = inference_nodes_need_build(
        state, synced_dirs=synced_dirs, force=force_build
    )
    need_pip = python_nodes_need_pip(state, synced_dirs=synced_dirs, force=force_build)

    force_restart = (
        bool(getattr(args, "restart", False))
        or need_init
        or rtsp_changed
        or bool(synced_dirs)
        or force_build
    )

    if not force_restart and session_is_healthy(
        paths, state, recipe_name=recipe_name, rtsp_url=rtsp
    ):
        print("Pipeline up to date and healthy; reusing running session.")
        register_pipeline(paths, recipe_name)
        persist_workspace_dir(paths.workspace_dir)
        _print_workspace_dir(paths.workspace_dir)
        _print_session_viewers(paths.session_path)
        _print_deploy_done()
        return 0

    if force_build or need_cpp or need_pip:
        build_args = argparse.Namespace(
            workspace_dir=str(paths.workspace_dir),
            pipeline_id=paths.pipeline_id,
            force=force_build,
            synced_dirs=synced_dirs,
        )
        cmd_build(build_args)
        state = load_state(st_path)

    stop_pipeline(paths)

    alloc_args = argparse.Namespace(
        state=str(st_path),
        output=str(paths.deploy_path),
        host=args.host,
    )
    cmd_allocate(alloc_args)

    start_args = argparse.Namespace(
        workspace_dir=str(paths.workspace_dir),
        pipeline_id=paths.pipeline_id,
        state=str(st_path),
        deploy_env=str(paths.deploy_path),
        session_file=str(paths.session_path),
        log_dir=str(paths.log_dir),
        host=args.host,
    )
    cmd_start(start_args)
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


def _status_rows_for_session(session_file: Path, *, prune: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cooper_nodes = _load_cooper_nodes()
    data: dict[str, Any] = {"nodes": []}
    if session_file.is_file():
        data = json.loads(session_file.read_text(encoding="utf-8"))

    session_rows: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    for n in list(data.get("nodes") or []):
        pid = n.get("pid")
        alive = cooper_nodes.pid_alive(pid)
        url = n.get("url") or ""
        health = _health_ok_url(url) if alive else False
        if alive and health:
            state = "running"
        elif alive:
            state = "unhealthy"
        else:
            state = "stopped"
        logical_id = n.get("logical_id") or n.get("id")
        runtime_id = n.get("runtime_id") or n.get("id")
        session_rows.append(
            {
                "pipeline_id": data.get("pipeline_id"),
                "logical_id": logical_id,
                "id": logical_id,
                "runtime_id": runtime_id,
                "type": n.get("type"),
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
                    print(
                        f"  {r['id']:<16} {r['state']:<10} pid={pid_s}  "
                        f"port={r.get('port', '-')}  health={r.get('health', 'n/a')}"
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
            print(
                f"{r['id']:<16} {r['state']:<10} pid={pid_s}  "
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


def cmd_list_recipes(args: argparse.Namespace) -> int:
    rows = load_all_recipes()
    as_json = bool(getattr(args, "json", False))
    if as_json:
        print(json.dumps({"recipes": rows, "count": len(rows)}, indent=2))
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
    p_list_recipes.add_argument("--json", action="store_true")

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

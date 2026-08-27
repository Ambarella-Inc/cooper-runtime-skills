"""Unified node topology reuse: NodeKey, catalog, deploy plan."""
from __future__ import annotations

import hashlib
import json
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


NODE_INDEX_FILENAME = "node_index.json"
ACTION_START = "start"
ACTION_REUSE = "reuse"
ACTION_SKIP_VIEWER = "skip_viewer"


def _stable_digest(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _file_content_digest(path: Path) -> str | None:
    """Return sha256[:16] of file bytes, or None if unreadable."""
    try:
        if not path.is_file():
            return None
        h = hashlib.sha256()
        with path.open("rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()[:16]
    except OSError:
        return None


def _normalize_config_path(path_key: str, raw: Any) -> str:
    """Normalize a config path for NodeKey digests.

    lua_path / label_path: prefer file *content* digest so identical scaffold copies
    under different pipeline roots share a NodeKey. model_path: resolved absolute
    path (shared Model Garden bins already match across pipelines).
    """
    text = str(raw)
    try:
        resolved = Path(text).expanduser().resolve()
    except OSError:
        return text

    if path_key in ("lua_path", "label_path"):
        content = _file_content_digest(resolved)
        if content:
            return f"sha256:{content}"
    return str(resolved)


def config_digest_for_node(ntype: str, cfg: dict[str, Any] | None) -> str:
    """Strict digest of config fields that affect output semantics."""
    cfg = dict(cfg or {})
    if ntype == "image_publisher":
        keys = ("buffer_frames", "publish_every_n")
    elif ntype in ("inference_first", "inference_next"):
        keys = (
            "model_path",
            "lua_path",
            "label_path",
            "rtmpose_threshold",
        )
    else:
        keys = ()
    slim = {k: cfg[k] for k in keys if k in cfg and cfg[k] is not None}
    for path_key in ("model_path", "lua_path", "label_path"):
        if path_key in slim and slim[path_key]:
            slim[path_key] = _normalize_config_path(path_key, slim[path_key])
    return _stable_digest(slim)


def make_node_key(
    *,
    ntype: str,
    scaffold: str,
    config_digest: str,
    rtsp_url: str | None = None,
    upstream_keys: dict[str, str] | None = None,
) -> str:
    """Return a stable string NodeKey (JSON digest of canonical parts)."""
    parts: dict[str, Any] = {
        "type": ntype,
        "scaffold": scaffold or "",
        "config_digest": config_digest,
    }
    if ntype == "image_publisher":
        parts["rtsp_url"] = (rtsp_url or "").rstrip("/")
    if upstream_keys:
        parts["upstream"] = {k: upstream_keys[k] for k in sorted(upstream_keys)}
    return _stable_digest(parts)


@dataclass
class RunningNode:
    node_key: str
    url: str
    owner_pipeline_id: str
    logical_id: str
    runtime_id: str
    ntype: str
    scaffold: str
    pid: int | None = None
    consumers: set[str] = field(default_factory=set)


@dataclass
class PlanEntry:
    action: str
    url: str | None = None
    provider_pipeline_id: str | None = None
    provider_logical_id: str | None = None
    provider_runtime_id: str | None = None
    reason: str | None = None
    node_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"action": self.action}
        if self.url:
            out["url"] = self.url
        if self.node_key:
            out["node_key"] = self.node_key
        if self.reason:
            out["reason"] = self.reason
        if self.provider_pipeline_id:
            out["reused_from"] = {
                "pipeline_id": self.provider_pipeline_id,
                "logical_id": self.provider_logical_id,
                "runtime_id": self.provider_runtime_id,
                "url": self.url,
            }
        return out


def _health_ok(url: str, timeout: float = 2.0) -> bool:
    if not url:
        return False
    try:
        req = urllib.request.Request(url.rstrip("/") + "/health")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        import os

        os.kill(pid, 0)
        return True
    except OSError:
        return False


def load_node_index(workspace: Path) -> dict[str, Any]:
    path = workspace / NODE_INDEX_FILENAME
    if not path.is_file():
        return {"version": 1, "providers": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "providers": {}}
    data.setdefault("version", 1)
    data.setdefault("providers", {})
    return data


def write_node_index(workspace: Path, data: dict[str, Any]) -> None:
    path = workspace / NODE_INDEX_FILENAME
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def register_provider(
    workspace: Path,
    *,
    node_key: str,
    url: str,
    pipeline_id: str,
    logical_id: str,
    runtime_id: str,
    pid: int | None,
    ntype: str,
    scaffold: str,
) -> None:
    idx = load_node_index(workspace)
    providers = idx.setdefault("providers", {})
    prev = providers.get(node_key) or {}
    consumers = set(prev.get("consumers") or [])
    providers[node_key] = {
        "url": url.rstrip("/"),
        "owner_pipeline_id": pipeline_id,
        "logical_id": logical_id,
        "runtime_id": runtime_id,
        "pid": pid,
        "type": ntype,
        "scaffold": scaffold,
        "consumers": sorted(consumers),
    }
    write_node_index(workspace, idx)


def add_consumer(workspace: Path, node_key: str, consumer_pipeline_id: str) -> None:
    idx = load_node_index(workspace)
    providers = idx.setdefault("providers", {})
    entry = providers.get(node_key)
    if not entry:
        return
    consumers = set(entry.get("consumers") or [])
    consumers.add(consumer_pipeline_id)
    entry["consumers"] = sorted(consumers)
    write_node_index(workspace, idx)


def remove_consumer(workspace: Path, node_key: str, consumer_pipeline_id: str) -> None:
    idx = load_node_index(workspace)
    providers = idx.setdefault("providers", {})
    entry = providers.get(node_key)
    if not entry:
        return
    consumers = set(entry.get("consumers") or [])
    consumers.discard(consumer_pipeline_id)
    entry["consumers"] = sorted(consumers)
    write_node_index(workspace, idx)


def consumers_of(workspace: Path, node_key: str) -> set[str]:
    idx = load_node_index(workspace)
    entry = (idx.get("providers") or {}).get(node_key) or {}
    return set(entry.get("consumers") or [])


def unregister_provider(workspace: Path, node_key: str) -> None:
    idx = load_node_index(workspace)
    providers = idx.setdefault("providers", {})
    providers.pop(node_key, None)
    write_node_index(workspace, idx)


def node_key_from_state_node(
    node: dict[str, Any],
    *,
    rtsp_url: str | None,
    upstream_keys: dict[str, str] | None = None,
) -> str:
    return make_node_key(
        ntype=str(node.get("type") or ""),
        scaffold=str(node.get("scaffold") or ""),
        config_digest=config_digest_for_node(
            str(node.get("type") or ""), node.get("config")
        ),
        rtsp_url=rtsp_url,
        upstream_keys=upstream_keys,
    )


def build_running_catalog(
    workspace: Path,
    *,
    list_pipeline_ids_fn,
    resolve_pipeline_paths_fn,
    load_state_fn,
) -> dict[str, RunningNode]:
    """Map node_key -> first healthy RunningNode found in workspace."""
    catalog: dict[str, RunningNode] = {}
    workspace = workspace.expanduser().resolve()

    # Prefer node_index providers that are still healthy.
    idx = load_node_index(workspace)
    for key, entry in (idx.get("providers") or {}).items():
        url = str(entry.get("url") or "").rstrip("/")
        pid = entry.get("pid")
        if not url or not _health_ok(url):
            continue
        if pid is not None and not _pid_alive(int(pid)):
            # Health ok without pid is still acceptable (external).
            pass
        catalog[key] = RunningNode(
            node_key=key,
            url=url,
            owner_pipeline_id=str(entry.get("owner_pipeline_id") or ""),
            logical_id=str(entry.get("logical_id") or ""),
            runtime_id=str(entry.get("runtime_id") or ""),
            ntype=str(entry.get("type") or ""),
            scaffold=str(entry.get("scaffold") or ""),
            pid=int(pid) if pid is not None else None,
            consumers=set(entry.get("consumers") or []),
        )

    def _ingest_pipeline(pipeline_id: str, state: dict[str, Any], session: dict[str, Any]) -> None:
        rtsp = state.get("rtsp_url")
        nodes_by_id = {n["id"]: n for n in state.get("nodes") or []}
        # Resolve keys in topo-ish order: process session rows after computing keys for all state nodes.
        key_cache: dict[str, str] = {}

        def resolve_key(nid: str, stack: set[str] | None = None) -> str | None:
            if nid in key_cache:
                return key_cache[nid]
            node = nodes_by_id.get(nid)
            if not node:
                return None
            stack = set(stack or ())
            if nid in stack:
                return None
            stack.add(nid)
            upstream = node.get("upstream") or {}
            up_keys: dict[str, str] = {}
            for role in ("images", "inference"):
                dep = upstream.get(role)
                if dep:
                    dk = resolve_key(str(dep), stack)
                    if dk:
                        up_keys[role] = dk
            key = node_key_from_state_node(node, rtsp_url=rtsp, upstream_keys=up_keys or None)
            key_cache[nid] = key
            return key

        for n in state.get("nodes") or []:
            resolve_key(n["id"])

        session_by_logical: dict[str, dict[str, Any]] = {}
        for sn in session.get("nodes") or []:
            lid = sn.get("logical_id") or sn.get("id")
            if lid:
                session_by_logical[str(lid)] = sn

        for nid, node in nodes_by_id.items():
            key = key_cache.get(nid)
            if not key or key in catalog:
                continue
            action = node.get("deploy_action") or ACTION_START
            url = None
            runtime_id = None
            pid = None
            if action == ACTION_REUSE:
                rf = node.get("reused_from") or {}
                url = (rf.get("url") or node.get("url") or "").rstrip("/")
                runtime_id = rf.get("runtime_id")
            elif action == ACTION_SKIP_VIEWER:
                continue
            else:
                sn = session_by_logical.get(nid)
                if not sn:
                    continue
                url = str(sn.get("url") or "").rstrip("/")
                runtime_id = sn.get("runtime_id") or sn.get("id")
                pid = sn.get("pid")
                if pid is not None and not _pid_alive(int(pid)):
                    continue
            if not url or not _health_ok(url):
                continue
            catalog[key] = RunningNode(
                node_key=key,
                url=url,
                owner_pipeline_id=pipeline_id,
                logical_id=nid,
                runtime_id=str(runtime_id or ""),
                ntype=str(node.get("type") or ""),
                scaffold=str(node.get("scaffold") or ""),
                pid=int(pid) if pid is not None else None,
            )

    for pid in list_pipeline_ids_fn(workspace):
        paths = resolve_pipeline_paths_fn(workspace, pid)
        if not paths.state_path.is_file():
            continue
        try:
            state = load_state_fn(paths.state_path)
        except SystemExit:
            continue
        session: dict[str, Any] = {"nodes": []}
        if paths.session_path.is_file():
            try:
                session = json.loads(paths.session_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                session = {"nodes": []}
        _ingest_pipeline(pid, state, session)

    return catalog


def detect_reuse_plan(
    state_nodes: list[dict[str, Any]],
    *,
    rtsp_url: str,
    catalog: dict[str, RunningNode],
    no_reuse: bool = False,
    force_image_publisher_url: str | None = None,
) -> dict[str, PlanEntry]:
    """Return logical_id -> PlanEntry for all state nodes (topo order)."""
    by_id = {n["id"]: n for n in state_nodes}
    order: list[str] = []
    seen: set[str] = set()

    def visit(nid: str) -> None:
        if nid in seen:
            return
        seen.add(nid)
        node = by_id.get(nid, {})
        upstream = node.get("upstream") or {}
        for dep in upstream.values():
            if dep in by_id:
                visit(str(dep))
        order.append(nid)

    for nid in by_id:
        visit(nid)

    keys: dict[str, str] = {}
    plan: dict[str, PlanEntry] = {}

    for nid in order:
        node = by_id[nid]
        ntype = str(node.get("type") or "")
        scaffold = str(node.get("scaffold") or "")
        upstream = node.get("upstream") or {}
        up_keys: dict[str, str] = {}
        for role in ("images", "inference"):
            dep = upstream.get(role)
            if dep and dep in keys:
                up_keys[role] = keys[str(dep)]

        key = make_node_key(
            ntype=ntype,
            scaffold=scaffold,
            config_digest=config_digest_for_node(ntype, node.get("config")),
            rtsp_url=rtsp_url if ntype == "image_publisher" else None,
            upstream_keys=up_keys or None,
        )
        keys[nid] = key

        if no_reuse:
            plan[nid] = PlanEntry(action=ACTION_START, node_key=key)
            continue

        if (
            force_image_publisher_url
            and ntype == "image_publisher"
        ):
            plan[nid] = PlanEntry(
                action=ACTION_REUSE,
                url=force_image_publisher_url.rstrip("/"),
                reason="forced_image_publisher_url",
                node_key=key,
            )
            continue

        if ntype == "display":
            inf = upstream.get("inference")
            if inf and plan.get(str(inf)) and plan[str(inf)].action == ACTION_REUSE:
                plan[nid] = PlanEntry(
                    action=ACTION_SKIP_VIEWER,
                    reason="inference_reused",
                    node_key=key,
                    url=plan[str(inf)].url,
                    provider_pipeline_id=plan[str(inf)].provider_pipeline_id,
                    provider_logical_id=plan[str(inf)].provider_logical_id,
                    provider_runtime_id=plan[str(inf)].provider_runtime_id,
                )
                continue
            match = catalog.get(key)
            if match:
                plan[nid] = PlanEntry(
                    action=ACTION_SKIP_VIEWER,
                    reason="viewer_exists",
                    url=match.url,
                    provider_pipeline_id=match.owner_pipeline_id,
                    provider_logical_id=match.logical_id,
                    provider_runtime_id=match.runtime_id,
                    node_key=key,
                )
                continue
            plan[nid] = PlanEntry(action=ACTION_START, node_key=key)
            continue

        match = catalog.get(key)
        if match:
            plan[nid] = PlanEntry(
                action=ACTION_REUSE,
                url=match.url,
                provider_pipeline_id=match.owner_pipeline_id,
                provider_logical_id=match.logical_id,
                provider_runtime_id=match.runtime_id,
                node_key=key,
            )
        else:
            plan[nid] = PlanEntry(action=ACTION_START, node_key=key)

    return plan


def apply_plan_to_state(
    state: dict[str, Any], plan: dict[str, PlanEntry]
) -> dict[str, Any]:
    for node in state.get("nodes") or []:
        nid = node["id"]
        entry = plan.get(nid)
        if not entry:
            continue
        node["deploy_action"] = entry.action
        node["node_key"] = entry.node_key
        if entry.action == ACTION_REUSE:
            node["reused_from"] = (entry.to_dict().get("reused_from") or {})
            node["url"] = entry.url
        elif entry.action == ACTION_SKIP_VIEWER:
            node.pop("reused_from", None)
            node["skip_reason"] = entry.reason
            if entry.url:
                node["url"] = entry.url
        else:
            node.pop("reused_from", None)
            node.pop("skip_reason", None)
            node.pop("url", None)
    state["reuse_plan"] = {nid: e.to_dict() for nid, e in plan.items()}
    return state


def start_node_ids(state: dict[str, Any]) -> set[str]:
    return {
        n["id"]
        for n in state.get("nodes") or []
        if (n.get("deploy_action") or ACTION_START) == ACTION_START
    }


def reuse_url_map(state: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for n in state.get("nodes") or []:
        action = n.get("deploy_action") or ACTION_START
        if action == ACTION_REUSE and n.get("url"):
            out[n["id"]] = str(n["url"]).rstrip("/")
        elif action == ACTION_SKIP_VIEWER and n.get("url"):
            # not allocated, but may be useful for status
            pass
    return out

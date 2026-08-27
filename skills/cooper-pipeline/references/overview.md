# Pipeline deploy overview

Self-contained runtime deploy from **built-in recipes** and
[`assets/scaffold/`](../assets/scaffold/). Recipe + state workflow only — no external manifest.

## Workspace directory

User confirms absolute **`workspace_dir`** (CLI: **`--workspace-dir`**, e.g. `~/cooper_pipelines`).
Persisted in **`{skill_root}/.workspace_dir`** (cooper-pipeline skill root). Contract:
[workspace-dir-contract.md](workspace-dir-contract.md) `contract_version: 1`.

Scripts read this file when `--workspace-dir` is omitted; successful init/deploy writes it and
prints **`Workspace dir: /absolute/path`**.

**Agent resolve order:**

1. User path in current request → use it.
2. `{skill_root}/.workspace_dir` exists → read from skill root (not workspace or cwd).
3. First use → ask; default `$HOME/cooper_pipelines`.

**Abort:** do not deploy with `/tmp/cooper_pipeline_*` or invented paths unless user specified
and that path was used for init/deploy (which persists to `.workspace_dir`).

Omit `--workspace-dir` on later commands when `.workspace_dir` exists and user did not specify
a different workspace.
Each pipeline requires **`--pipeline-id`** and lives in a subdirectory.
**Default:** `--pipeline-id` equals the recipe id (e.g. `yolox`, `yolox_rtmpose`).
Add a suffix only for parallel instances of the same recipe (e.g. `yolox_2`).
Do not invent `_test` / `_demo` / timestamp suffixes.

| Path | Purpose |
|------|---------|
| `pipelines.json` | Registry: pipeline id → recipe, state, session paths |
| `{pipeline_id}/pipeline.state.json` | Recipe, rtsp_url, node `node_dir`/binary/config paths, `workspace_dir` |
| `{pipeline_id}/deploy.env` | Auto-allocated ports 9000–9999 and URLs |
| `{pipeline_id}/.session.json` | Running pids for this pipeline only |
| `{pipeline_id}/logs/{node_id}.log` | Per-node stdout/stderr |

## Recipes

Built-in catalog: YAML under [`assets/recipes/`](../assets/recipes/).

**List available combinations** (no workspace required):

```bash
"$SKILL/scripts/list_recipes.sh"
"$SKILL/scripts/list_recipes.sh" --json
```

See [`assets/recipes/README.md`](../assets/recipes/README.md). Recipe ids must match files in that directory.

Init syncs scaffold subfolders into `{workspace_dir}/{pipeline_id}/` without modifying
skill scaffolds. Workspace node source is treated as a copy of scaffold — deploy re-syncs
when skill scaffold content differs (hash compare; ignores `install/`, `build/`, `params/`).

## Parallel pipelines

- Deploy/start/stop are **scoped per `--pipeline-id`** — other pipelines keep running.
- **Node topology reuse (default):** before start, deploy builds a workspace catalog of
  healthy running nodes and matches each recipe node by a strict **NodeKey**
  (`type` + `scaffold` + `config_digest` + `rtsp_url` for publishers + resolved
  `upstream` keys). For inference nodes, `lua_path` / `label_path` digests use **file
  content** (not absolute path), so identical scaffold copies under different
  `pipeline_id` dirs can reuse. Match → **reuse** (inject URL only; **never restart**
  the provider). No match → **start** a new process under the owner pipeline directory.
- **Display skip:** if upstream inference is reused (or an identical viewer already
  exists), the display node is **`skip_viewer`** (no local process).
- Multiple image publishers may coexist when RTSP or publisher config digests differ.
- Process `--node-id` uses prefix `{pipeline_id}_{logical_id}` (e.g. `ID_yolox`) for
  pidfiles under `/tmp/cooper-pipeline-*.pid`.
- Port allocation only assigns ports to **start** nodes; reuse URLs are written into
  `deploy.env` without a local port. Reserved ports come from **live** providers
  (`node_index`) and ports that still bind — stale `deploy.env` lists alone do not
  block allocation. Reusing `deploy.env` on start re-checks start ports; any conflict
  triggers a full reallocate.

### Reuse controls (`deploy_pipeline.sh`)

| Flag | Behavior |
|------|----------|
| _(default)_ | NodeKey match → reuse / skip_viewer; else start |
| `--no-reuse` | Force **start** for every node (including new viewers) |
| `--image-publisher-url URL` | Escape hatch: force-reuse that URL for recipe `image_pub` (skips digest match) |

`pipeline.state.json` nodes record `deploy_action` (`start` \| `reuse` \| `skip_viewer`) and
optional `reused_from`. Workspace `node_index.json` tracks providers and consumer
pipeline ids for refcounted stop.

Stopping a pipeline only kills nodes this pipeline **started** when no other pipeline
still consumes them; reuse/skip entries are unregistered only. A missing session still
sweeps this pipeline's pidfiles, but **skips** processes that `node_index.json` shows
other pipelines still consume (same refcount as a live session). After stop, `deploy.env`
**ports/urls** are rewritten to only kept owned providers (and remaining session start
nodes on partial stop), and **`reuse_plan` is cleared** (or filtered to remaining
session nodes) so it does not describe dead bindings. `stop_pipeline.sh --all`
stops every pipeline (including pidfile sweep when a session is missing), remaining
providers, **and** a device-wide orphan sweep, then clears leftover deploy.env ports.
Mid-start / health failures **roll back**
nodes already started in that deploy (and undo reuse consumers); session is written
only after all nodes are healthy.

### Overlapping recipes

Deploy **automatically folds** overlapping subgraphs via NodeKey reuse (e.g. deploy
`yolox` then `yolox_rtmpose` → reuse `image_pub` + `yolox`, skip `viewer_yolox`, start
`rtmpose` + `viewer_rtmpose`). Prefer a single longer recipe when that matches the user
goal; parallel non-overlapping detectors (`yolox` + `rtmdet`) still start separate chains.

| User goal | Deploy | Notes |
|-----------|--------|-------|
| YOLOX detection + RTMPose | `yolox_rtmpose`, or `yolox` then `yolox_rtmpose` (auto-reuse) | Second deploy does not restart reused pub/infer |
| RTMDet detection + RTMPose | `rtmdet_rtmpose` | Same folding rules |
| Compare two detectors in parallel | `yolox` + `rtmdet` | Separate NodeKeys → both start |

Use `--no-reuse` only when you intentionally want duplicate processes.

### Start all / listed / multi-turn pipelines (Agent UX)

`list_recipes.sh --workspace-dir WS --resolve ID,ID|all` folds against **both** the
request and **already-running** recipes (`deploy` / `covered` / `already_running`).

When the user asks over **one or many turns**:

1. Always pass `--workspace-dir` into `--resolve` after the first deploy in a workspace.
2. For **each** name the user asked for, report **started**, **already running**, or
   **covered by \<longer\>** — never drop a listed name from the summary.
3. Extending a short with a long (分多次): deploy the long; NodeKey reuse keeps prior
   pub/infer pids; say so explicitly.

## Deploy sequence

1. **Prerequisite steps** — cooper-system export; cooper-video-stream (`--video-stream-json`);
   model-garden sync (`--model-garden-dir`); see
   [deploy-input-contracts.md](deploy-input-contracts.md).
2. **`deploy_pipeline.sh --workspace-dir WS --pipeline-id ID --recipe NAME`** — one-shot
   init/build/allocate/start (or reuse healthy session).
3. **Verify** — `/health`; display `/` MJPEG viewers.
4. **Stop** — scoped `stop_pipeline.sh` (does **not** idle video stream).

Nodes start only via deploy/start scripts (not hand-built CLI). Failures print `Log:` + log tail on stderr.

Manual steps (same inputs as deploy):

**Incremental deploy:** compares workspace node dirs to skill `assets/scaffold/` (SHA-256 per
file; ignores workspace artifacts `install/`, `build/`, `params/`). When scaffolds match and
`.session.json` shows required nodes healthy (`start` running, `reuse` URL ok,
`skip_viewer` allowed), deploy prints `reusing running session` and skips
stop/allocate/start. Scaffold drift or `--restart` triggers re-plan; only **start** nodes
are synced/built/started. Reused providers are never restarted. Use `--build` to force
rebuild of start nodes; `--no-reuse` to force start for every node.

## Scripts

| Script | Purpose |
|--------|---------|
| `init_pipeline.sh` | Recipe → scaffolds + state (`--pipeline-id` required) |
| `build_pipeline.sh` | Python deps + C++ install bins |
| `allocate_ports.py` | `--state` → deploy.env |
| `start_pipeline.sh` | state + deploy.env → per-pipeline session |
| `deploy_pipeline.sh` | init/build/allocate/start orchestration |
| `list_recipes.sh` | Built-in recipe catalog (`assets/recipes/*.yaml`) |
| `list_pipelines.sh` | `--workspace-dir` → registered pipelines |
| `status_pipeline.sh` | One pipeline (`--pipeline-id`), `--all`, `--orphans`, or `--state` |
| `stop_pipeline.sh` | Stop one pipeline, one node, `--all` (sessions + providers + device-wide orphans), or `--orphans` (scoped with `--pipeline-id`) |

Manifest-based deploy is rejected; use recipe + state workflow.

## Port allocation

```bash
SKILL=/path/to/cooper-pipeline
WS=/absolute/cooper_pipelines
ID=mydemo

python3 "$SKILL/scripts/allocate_ports.py" \
  --state "$WS/$ID/pipeline.state.json" \
  --output "$WS/$ID/deploy.env"
```

## Start / stop / status

```bash
SKILL=/path/to/cooper-pipeline
WS=/absolute/cooper_pipelines

"$SKILL/scripts/list_pipelines.sh" --workspace-dir "$WS"

"$SKILL/scripts/stop_pipeline.sh" --workspace-dir "$WS" --pipeline-id ID

"$SKILL/scripts/start_pipeline.sh" \
  --workspace-dir "$WS" --pipeline-id ID

"$SKILL/scripts/status_pipeline.sh" --workspace-dir "$WS" --all --json
"$SKILL/scripts/stop_pipeline.sh" --workspace-dir "$WS" --pipeline-id ID --node-id LOGICAL

# Orphan discovery (no session / port conflict)
"$SKILL/scripts/status_pipeline.sh" --orphans
"$SKILL/scripts/stop_pipeline.sh" --workspace-dir "$WS" --pipeline-id ID --orphans
```

## Process identity

Runtime node ids are prefixed with `{pipeline_id}_`. Inter-node REST shapes are documented in each scaffold README.

## RTSP and models

[env.md](env.md) and [deploy-input-contracts.md](deploy-input-contracts.md) — Agent passes
deploy inputs; node `upstream` in recipes is inter-node REST wiring only.

## Build

Python nodes (`image_publisher`, `display`): `pip install -r requirements.txt`.
C++ inference nodes: `scripts/build.sh --node-dir …` (requires `AMBARELLA_ARCH` in environment).
Agent exports via cooper-system before build.

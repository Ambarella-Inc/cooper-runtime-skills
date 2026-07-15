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
Each pipeline requires **`--pipeline-id`** and lives in a subdirectory:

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
- Process `--node-id` uses prefix `{pipeline_id}_{logical_id}` (e.g. `ID_yolox`) for
  pidfiles under `/tmp/cooper-pipeline-*.pid`.
- Port allocation skips ports reserved in sibling `deploy.env` files and ports in use.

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
`.session.json` shows all nodes running with `/health` OK, deploy prints
`reusing running session` and skips stop/allocate/start. Scaffold drift triggers re-sync,
rebuild, and restart. Use `--build` to force re-sync/rebuild, `--restart` to force a fresh start.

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
| `stop_pipeline.sh` | Stop one pipeline, one node, `--all`, or `--orphans` (scoped with `--pipeline-id`) |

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

C++ nodes: `scripts/build.sh --node-dir …` (requires `AMBARELLA_ARCH` in environment).
Agent exports via cooper-system before build.

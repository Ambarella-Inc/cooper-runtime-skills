---
name: cooper-pipeline
description: >-
  Deploy and run distributed Cooper REST pipeline on device (recipes, ports
  9000-9999, MJPEG/health). BEFORE deploy: skill_view cooper-system (export
  AMBARELLA_ARCH), cooper-video-stream, ambarella-model-garden; pass
  --video-stream-json and --model-garden-dir to $SKILL_ROOT/scripts/deploy_pipeline.sh
  via terminal with timeout>=600 (never execute_code/subprocess). SKILL_ROOT is this
  skill's SKILL.md directory from skill_view. Never invent RTSP. Never ls -R $HOME or
  use a temp/copy of this skill. Use when the user asks to deploy/start/list/stop
  pipelines, run distributed inference, or open MJPEG viewer — even if they do not
  name this skill. Never use to edit node C++ or Python source.
compatibility: >-
  Ambarella/Cooper device; Python 3 + PyYAML. Agent runs prerequisite on-device
  skills before deploy when inputs are not overridden.
license: Apache-2.0
metadata:
  hermes:
    tags: [cooper, pipeline, rtsp, mjpeg]
    related_skills:
      - cooper-video-stream
      - ambarella-model-garden
      - cooper-system
      - cooper-expert-guide
---

# Cooper Pipeline — Deploy & Run

Self-contained **runtime** skill: copy scaffolds from [`assets/scaffold/`](assets/scaffold/),
build under a user **workspace** (`--workspace-dir`), deploy from built-in **recipes**,
allocate ports, start nodes, query/stop per pipeline or all.

## Agent hard rules (do not skip)

1. **Resolve `$SKILL_ROOT` only from `skill_view("cooper-pipeline")`** (directory that
   contains this `SKILL.md`). Do **not** search `$HOME`, `/tmp`, or `**/temp/**` for
   another `cooper-pipeline` tree; ignore stale copies.
2. **Use `bash` for deployment scripts** — Always invoke `.sh` scripts via `bash` (e.g. `bash deploy_pipeline.sh`) rather than executing them directly if the shell environment or file permissions might cause issues (e.g. `SyntaxError: invalid syntax` if mistakenly called with `python3`).
3. **Before first deploy** — `skill_view` then run prerequisites in order (unless CLI
   overrides skip a step): **`cooper-system`** (export `AMBARELLA_ARCH` — required before
   any C++ build; do this *before* the first `deploy_pipeline.sh` that may compile) →
   `cooper-video-stream` → `ambarella-model-garden` → this skill. Pass contract outputs on
   the CLI ([deploy-input-contracts.md](references/deploy-input-contracts.md)).
4. **Never invent RTSP** — do not fabricate URLs such as `rtsp://127.0.0.1:8554/live`.
   Use `--video-stream-json` from cooper-video-stream `Wrote …json`, or an explicit
   user-provided `--rtsp-url`.
5. **Scripts only via `terminal`** — run `"$SKILL_ROOT/scripts/<name>.sh" …` with the
   `terminal` tool. For `deploy_pipeline.sh` / `build_pipeline.sh` / `build.sh`, set
   **`timeout` ≥ 600** (first C++ build is often 1–5+ min; **exit 124** = tool timeout →
   retry same command with higher timeout). Non-zero exit = failure (read stderr).
   **Forbidden:** `execute_code` / `subprocess` wrapping any `*_pipeline.sh` or `build.sh`
   (those tools often report success when the script exited non-zero).
6. **Avoid passing unrecognized arguments to Python-wrapped shell scripts** — When scripts use `pipeline_lib.py` internally, ensure arguments like `--timeout` are not passed to the Python wrapper if they are intended for the shell execution management. Use the tool's native timeout setting instead.
7. **"Start all" / multiple recipes** — `list_recipes.sh --resolve all --json`, then
   `deploy_pipeline.sh` once per id in `deploy[]` with the **same** video-stream +
   model-garden inputs (each deploy: `terminal` + `timeout` ≥ 600 when a build may run).
8. **Node start** — only `deploy_pipeline.sh` ([Node startup](#node-startup)). Do not
   call `start_pipeline.sh` before `deploy.env` exists; do not start nodes by hand.

**Scripts do not call sibling skills.** The Agent runs prerequisite skills and passes contract
outputs on the CLI — see [references/deploy-input-contracts.md](references/deploy-input-contracts.md).

**Not this skill:** edit node source, OpenAPI, prerequisite skill CLIs, or **manually start
nodes** — use `deploy_pipeline.sh` only ([Node startup](#node-startup)).

**Terminology:** **Deploy inputs** = RTSP / models from prerequisite skills (this doc).
**Node `upstream`** = inter-node REST wiring in recipes (`upstream.images`, `--upstream-images-url`).
Do not conflate the two.

## Workspace layout

User specifies **`--workspace-dir`** and **`--pipeline-id`** for each pipeline.
The absolute workspace path is persisted in **`.workspace_dir`** at the **skill root**
(same directory as this `SKILL.md`). Scripts also read/write this file when
`--workspace-dir` is omitted or after successful init/deploy.

Contract: [references/workspace-dir-contract.md](references/workspace-dir-contract.md).

**`--pipeline-id` (Agent — hard rule):**

- **Default:** `--pipeline-id` **=** `--recipe` (same string), e.g. `--pipeline-id yolox --recipe yolox`.
- **Exceptions only:** user explicitly gives an id; or the **same recipe** needs **parallel
  instances** (then add a suffix, e.g. `yolox_2`).
- **Forbidden:** unnecessary suffixes (`_test`, `_demo`, timestamps, etc.).
- **Same recipe again:** if that pipeline-id already exists and is healthy → treat as
  `already_running` / reuse; do **not** invent a new id.

**Resolve workspace (Agent — follow in order):**

1. Path given in the current request → use it (overwrites `.workspace_dir` on init/deploy).
2. Read **`cat "$SKILL_ROOT/.workspace_dir"`** if file exists.
3. **First use** — ask; suggest default **`$HOME/cooper_pipelines`**.

On successful init/deploy, stdout includes **`Workspace dir: /absolute/path`**.

**Never use:**

- `/tmp/cooper_pipeline_*` or invented temp workspace unless user specified and used for deploy.
- `{pipeline_id}/` subdirectory as `--workspace-dir` (workspace is the parent root).
- `.workspace_dir` under workspace or cwd — only under **`$SKILL_ROOT`**.

```bash
SKILL_ROOT=/path/to/skills/cooper-pipeline
WS="$(cat "$SKILL_ROOT/.workspace_dir")"   # or user path / Workspace dir: stdout line
```

```text
~/cooper_pipelines/              # --workspace-dir
  pipelines.json                 # registry
  node_index.json                # provider catalog + consumers
  yolox/                         # --pipeline-id yolox (= recipe)
    pipeline.state.json
    deploy.env
    .session.json
    logs/
    image_publisher_py/ …        # started here when not reused
    yolox_infer/ …
```

**Naming:** `--workspace-dir` / `workspace_dir` = workspace root; each node has `node_dir` in
`pipeline.state.json`; Python nodes use `pip install -r requirements.txt`; C++ inference build
uses `build.sh --node-dir PATH` (node source root). Image publisher scaffold is
`image_publisher_py` (`python3 main.py`), owned by the pipeline that **starts** it.

## Prerequisites (Agent — before deploy)

On a Cooper device. Pipeline scripts **fail fast** if inputs are missing. **Scripts do not**
run prerequisite skills — **the Agent must** (steps 1–3 below) and pass results on the CLI.

| Step | Skill | Agent action |
|------|-------|--------------|
| 1 | cooper-system | export build environment (`AMBARELLA_ARCH`) — **do before first deploy that may compile**; skip only when binaries already exist and deploy will not rebuild |
| 2 | cooper-video-stream | query; start if idle; note **`Wrote …json`** → `--video-stream-json` (or pass **`--rtsp-url`** on deploy and skip this step) |
| 3 | ambarella-model-garden | sync if needed → read **`Output dir:`** or **`cat $MG_SKILL_ROOT/.output_dir`** → `--model-garden-dir` (or pass **`--{model_type}-model`** and skip this step) |
| 4 | this skill | resolve **`Workspace dir:`** or **`cat $SKILL_ROOT/.workspace_dir`** → `deploy_pipeline.sh --workspace-dir WS --pipeline-id ID --recipe RECIPE` plus deploy inputs from steps 2–3 or CLI overrides |

`$SKILL_ROOT` / `$MG_SKILL_ROOT` = directory containing that skill's `SKILL.md` (documentation placeholders, not shell env vars).

**Pitfalls:**

- **Explicit overrides:** `--rtsp-url` and `--{model_type}-model` (e.g., `--yolox-model`) bypass steps 2–3 when paths are known locally (e.g., `~/demo_resources/models/` or `~/model_garden_models/`). Prefer fresh video-stream JSON each deploy unless overriding RTSP. Overrides must be **real** paths/URLs from the user or a prior successful skill run — not guessed.
- **Environment variables:** **`AMBARELLA_ARCH` is required before build** (CMake / model `.bin` selection). Export via cooper-system; pipeline scripts do not check `SYS_BOARD_BSP` separately.
- **Wrong skill copy:** home-directory `temp/**/cooper-pipeline` (or any tree not returned by `skill_view`) is not authoritative — chmod/`ls -R` there wastes the turn.
- **Missing `deploy.env`:** means deploy never completed; fix prerequisites and re-run `deploy_pipeline.sh`, do not jump to `start_pipeline.sh`.
- **`execute_code` masking failures:** if stdout says success but stderr has `RTSP URL required` / `Prebuilt inference binaries missing`, treat as deploy failure and fix inputs/binaries.
- **Terminal exit 124 / ~60s cut-off:** Hermes/Cursor `terminal` killed a still-running
  build/deploy. Not a compile error. Retry with `timeout` ≥ 600 (or background + notify).
  Do not report “cannot build” after a single short-timeout kill.

Remote target → cooper-remote-device skill.

## Deploy sequence

1. **Prerequisite steps** — steps 1–3 above when needed (step 1 before any compile; steps 2–3 unless using `--rtsp-url` / `--{model_type}-model` overrides). See [deploy-input-contracts.md](references/deploy-input-contracts.md).
2. **`terminal` (`timeout` ≥ 600): `deploy_pipeline.sh --workspace-dir WS --pipeline-id ID --recipe RECIPE`** with deploy inputs from steps 2–3 (`--video-stream-json`, `--model-garden-dir`) or overrides (`--rtsp-url`, `--yolox-model`, …)
   - Recipe id from [`list_recipes.sh`](#available-recipes-catalog)
   - **Incremental:** scaffold hash sync; skip build when scaffold matches and binary exists
   - **Reuse:** scaffold/RTSP unchanged, session healthy → reuses whole session; across
     pipelines, NodeKey match → reuse providers / skip duplicate viewers (never restart)
   - `--build` / `--restart` / `--no-reuse` / `--image-publisher-url` as in
     [overview.md](references/overview.md)
   - init → plan → build(**start** only) → allocate → start (or whole-session reuse)
3. **Verify** — `/health`; display `/` MJPEG URLs.
4. **Status / stop** — `status_pipeline.sh`; `stop_pipeline.sh`.

Deploy success prints **Viewer** URLs and **Image publisher** URL (or
`Image publisher (reuse): …` when NodeKey-reused). In the user reply, always include both —
not only viewers — and note reuse when the pub was not restarted. Pipeline runs in the
background (Agent or user can stop later).

## Node startup

Start/restart **only** via `deploy_pipeline.sh` (or `start_pipeline.sh` after
init/build/allocate). Scripts inject `--listen-port`, upstream URLs, and `--node-id` from
state + `deploy.env`.

**Never:** hand-run node scripts/binaries with `--port` or guessed flags; do not `nohup` nodes
to "fix" deploy.

**On failure:** stderr **`Log:`** + log tail → mid-start failure **rolls back** nodes
this pipeline already started (and undoes reuse consumers). Then `stop_pipeline.sh`
/`--all` if needed, redeploy or `--build`. Permission denied on Python nodes:
`chmod +x` workspace copies. Port in use: stop pipeline first. Tool **exit 124** during
deploy/build → increase `terminal` `timeout` and retry (see hard rule 4).

## Available recipes (catalog)

**When the user asks which pipeline combinations exist** — run `list_recipes.sh` (no workspace
required). YAML under [`assets/recipes/`](assets/recipes/) is the source of truth.

```bash
SKILL=/path/to/cooper-pipeline
"$SKILL/scripts/list_recipes.sh"
"$SKILL/scripts/list_recipes.sh" --json
```

## RTSP and models

Deploy inputs (RTSP URL, model `.bin` paths) — see
[deploy-input-contracts.md](references/deploy-input-contracts.md) and [env.md](references/env.md).
Node-to-node `upstream` wiring is defined in recipes and [overview.md](references/overview.md).

**Recommended deploy flags:**

```bash
SKILL_ROOT=/path/to/skills/cooper-pipeline
deploy_pipeline.sh \
  --workspace-dir "$(cat "$SKILL_ROOT/.workspace_dir")" \
  --pipeline-id ID \
  --recipe RECIPE \
  --video-stream-json /tmp/cooper-video-stream-….json \
  --model-garden-dir /path/to/model_garden_models
```

- **`--rtsp-url`** / `--yolox-model` override JSON contract resolution.
- Pipeline selects the **`role: "inference"`** RTSP URL from video-stream JSON (typically `/stream2`).
- **Stopping a pipeline** only stops nodes it started when no other pipeline still
  consumes them (refcount); reused providers stay up. Use `--all` to stop every
  pipeline session, remaining providers, **and** device-wide orphan nodes (failed
  deploys / stale viewers). Scoped orphan cleanup: `--orphans` (optionally with
  `--pipeline-id`).
- **Stopping a pipeline does not stop the video stream.**

## Parallel pipelines and overlapping recipes
## Parallel pipelines and overlapping recipes

When deploying **multiple pipelines** in one workspace:

- **Overlapping subgraphs are folded automatically** via NodeKey reuse (e.g. `yolox` then
  `yolox_rtmpose` reuses `image_pub` + `yolox`, skips `viewer_yolox`).
- Prefer a single multi-stage recipe when that matches the user goal; parallel
  non-overlapping detectors (`yolox` + `rtmdet`) still start separate chains.
- If the user already runs `yolox` and asks for pose, deploying `yolox_rtmpose`
  alongside is fine (auto-reuse); `--no-reuse` only when duplicates are intentional.
- **Crucial: Deployment of a multi-stage pipeline (e.g. `yolox_rtmpose`) while a 
  constituent short pipeline (e.g. `yolox`) is already running will automatically 
  reuse the active provider nodes (like `image_pub` and `yolox`) and only 
  start the new stages (like `rtmpose` and its viewer).**

## Query, list, and stop


## Query, list, and stop

```bash
SKILL=/path/to/cooper-pipeline
SKILL_ROOT="$SKILL"
WS="$(cat "$SKILL_ROOT/.workspace_dir")"

"$SKILL/scripts/list_recipes.sh"
"$SKILL/scripts/list_pipelines.sh" --workspace-dir "$WS"
"$SKILL/scripts/status_pipeline.sh" --workspace-dir "$WS" --all
"$SKILL/scripts/stop_pipeline.sh" --workspace-dir "$WS" --pipeline-id ID
```

**Orphan nodes** (deploy failed before session write, port conflict, manual starts
without session) — mid-start failure now rolls back that pipeline's started nodes;
historical or external leftovers still need orphan cleanup:

- List: `status_pipeline.sh --orphans` (device-wide) or `--orphans --pipeline-id ID` (one pipeline)
- Stop one pipeline + its orphans: `stop_pipeline.sh --workspace-dir WS --pipeline-id ID --orphans`
- Stop everything in workspace + device-wide orphans: `stop_pipeline.sh --workspace-dir WS --all`
- Orphans only: `stop_pipeline.sh --orphans` (optionally scoped with `--pipeline-id ID`)

Session: `{workspace_dir}/{pipeline_id}/.session.json`. Logs:
`{workspace_dir}/{pipeline_id}/logs/{node_id}.log`.

## Examples

**Agent full deploy (YOLOX)**

→ cooper-system export → cooper-video-stream (`Wrote` JSON) → model-garden sync (`Output dir:` or `.output_dir`) →
`deploy_pipeline.sh --video-stream-json "$VS_JSON" --model-garden-dir "$MG_DIR" --pipeline-id yolox --recipe yolox`

**Explicit overrides**

→ `deploy_pipeline.sh … --rtsp-url rtsp://127.0.0.1:554/stream2 --yolox-model /path/to.bin`

## Additional resources

| Topic | File |
|-------|------|
| Workspace dir persistence contract | [references/workspace-dir-contract.md](references/workspace-dir-contract.md) |
| Deploy input JSON + CLI | [references/deploy-input-contracts.md](references/deploy-input-contracts.md) |
| Recipes, state, scripts | [references/overview.md](references/overview.md) |
| Recipe catalog | [assets/recipes/](assets/recipes/) + `list_recipes.sh` |
| RTSP / model resolution | [references/env.md](references/env.md) |

# Deploy input contracts (prerequisite skill JSON)

cooper-pipeline **reads** prerequisite-skill JSON from paths passed on the **CLI**. It does
**not** run those skill scripts, does **not** use custom env vars, and does **not** read
sibling skill dotfiles or directories.

> **Naming:** **Deploy inputs** (this doc) = RTSP / models from prerequisite skills before
> deploy. **Node `upstream`** (recipes, node CLIs) = inter-node REST wiring
> (`upstream.images`, `--upstream-images-url`, …). Do not conflate the two.

Field names in prerequisite JSON files are the stable contract — see each publishing skill for
how to produce them.

## Agent inputs (CLI only)

| Input | CLI flag |
|-------|----------|
| Video-stream JSON | `--video-stream-json PATH` |
| Model-garden root | `--model-garden-dir PATH` |
| Model-garden catalog override | `--model-garden-local-json PATH` (default `{output_dir}/local.json`) |
| RTSP override | `--rtsp-url URL` |
| RTSP host rewrite | `--rtsp-host HOST` (default `127.0.0.1`) |
| Model override | `--yolox-model`, `--rtmpose-model`, … |
| Disable topology reuse | `--no-reuse` (force Start every node) |
| Force image publisher URL | `--image-publisher-url URL` (escape hatch; skips NodeKey digest) |

**Deploy example (Agent):**

```bash
VS_JSON=/tmp/cooper-video-stream-20260624T205117.json   # cooper-video-stream stdout Wrote
MG_DIR=/home/user/model_garden_models                    # must match model-garden .output_dir or Output dir: line
SKILL=/path/to/cooper-pipeline   # ONLY from skill_view("cooper-pipeline"); not a temp/ copy
WS=~/cooper_pipelines

"$SKILL/scripts/deploy_pipeline.sh" \
  --workspace-dir "$WS" \
  --pipeline-id ID \
  --recipe RECIPE \
  --video-stream-json "$VS_JSON" \
  --model-garden-dir "$MG_DIR"
```

**Prohibited:** inventing RTSP (e.g. `rtsp://127.0.0.1:8554/live`), searching `$HOME` for a
skill copy, or treating `execute_code` success as deploy success when the script exited non-zero.

Pipeline derives **RTSP URL** (`role: "inference"`, typically `/stream2`) and **`.bin` paths**
from those JSON files — Agent passes absolute paths only; no stream id or filename selection.

### Model-garden dir resolution (Agent — before deploy)

cooper-pipeline does **not** read sibling `.output_dir`. Agent resolves `--model-garden-dir`:

1. ambarella-model-garden stdout **`Output dir: /absolute/path`** (after query/sync), or
2. `cat {model_garden_skill_root}/.output_dir` (skill root = directory with that skill's `SKILL.md`).

**Prohibited:** `/tmp/model_garden_*`, workspace model subdirs, or other invented paths unless
the user explicitly specified the path **and** it was written to model-garden `{skill_root}/.output_dir`.

Upstream contract: ambarella-model-garden [output-dir-contract.md](../../ambarella-model-garden/references/output-dir-contract.md) `contract_version: 1`.

## cooper-video-stream JSON

**Agent:** run cooper-video-stream; pass stdout `Wrote /tmp/cooper-video-stream-….json` to
`--video-stream-json`.

### Fields pipeline uses

| Field | When | Purpose |
|-------|------|---------|
| `rtsp_preview.streams[]` | `action: start` | Prefer `role: "inference"`; compat `stream: "B"` / `path: "/stream2"` → first of `streams[].urls.localhost`, `end0`, `enP1p1s0` |
| `video_info.stream_*` with `role: "inference"` | query / start without usable preview | Take `urls` (fall back to `stream_b`); synthesize path if streaming without urls |
| `video_info.stream_active` | query | Must be true to derive URL from `video_info` |
| `video_info.preview_streams[]` | legacy | Prefer `role: "inference"`, else `id: 2`, else last entry |

### RTSP selection rule (inference / image_publisher)

1. **Start JSON:** from `rtsp_preview.streams[]`, prefer **`role: "inference"`** (compat: Stream B / `/stream2`).
2. **Query / no preview:** from `video_info`, use the stream with **`role: "inference"`** (`urls`, else synthesized path); legacy `preview_streams` as last resort.
3. Pick the first available URL key: `localhost`, then `end0`, then `enP1p1s0`.
4. Rewrite `localhost` → `127.0.0.1` when `--rtsp-host` is `127.0.0.1`.

## ambarella-model-garden `local.json`

**Agent:** resolve model root per [Model-garden dir resolution](#model-garden-dir-resolution-agent--before-deploy)
above; pass that absolute path to `--model-garden-dir`. Must match model-garden `.output_dir` or
stdout `Output dir:` line (`contract_version: 1`).

### Fields pipeline uses

| Field | Purpose |
|-------|---------|
| Catalog key | `Ambarella/{model_name}` from recipe (e.g. `Ambarella/YOLOX`) |
| `files[].path` | Relative to output_dir; prefer `*amba_optimized*.bin` |
| Build-time chipset | Filter bin by `{arch_with-hyphens}_` prefix when `AMBARELLA_ARCH` is set in shell |

## Resolution order (pipeline scripts)

### RTSP

1. `--rtsp-url`
2. `--video-stream-json` → rules above
3. `pipeline.state.json` → `rtsp_url` (same recipe only)
4. Error

### Models

1. `--yolox-model`, `--rtmpose-model`, …
2. `--model-garden-dir` + `local.json` contract
3. Error listing missing keys

### Build

- Requires chipset arch in shell (cooper-system export before build).

## Agent workflow (every deploy)

1. **cooper-system** — export build environment.
2. **cooper-video-stream** — query/start; note **`Wrote` JSON path** (required each deploy).
3. **ambarella-model-garden** — sync if needed → read **`Output dir:`** or **`cat $MG_SKILL_ROOT/.output_dir`** → pass to `--model-garden-dir`.
4. **`deploy_pipeline.sh --video-stream-json PATH --model-garden-dir DIR --pipeline-id ID --recipe RECIPE`**

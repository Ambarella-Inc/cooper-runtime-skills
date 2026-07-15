# Deploy environment

Pipeline scripts **do not** invoke prerequisite skills. The Agent passes deploy-input JSON
paths via **CLI flags only** — see [deploy-input-contracts.md](deploy-input-contracts.md).

## RTSP for image publisher

**Resolution order** (first match wins):

1. `--rtsp-url`
2. `--video-stream-json` (pipeline picks stream — see [deploy-input-contracts.md](deploy-input-contracts.md))
3. `pipeline.state.json` → `rtsp_url` (same recipe)

If none match → error pointing to deploy-input-contracts.md.

**Agent:** run cooper-video-stream query/start **before every deploy** when not passing
`--rtsp-url`. Pass `--video-stream-json` from stdout `Wrote …`. State URLs are not live
stream status.

`stop_pipeline.sh` does **not** stop the video stream.

## Models

**Resolution order** per recipe key (`yolox`, `rtmdet`, `rtmpose`, …):

1. `--yolox-model`, `--rtmpose-model`, …
2. `--model-garden-dir` + `local.json` contract

Missing keys → error listing required keys.

**Agent:** pass `--model-garden-dir` with the absolute path from model-garden sync, or
explicit `--yolox-model` etc.

## Build (C++ nodes)

Requires chipset arch exported in the shell (cooper-system) before build.
Pipeline does not call cooper-system scripts.

## Cross-device URLs

First version: **localhost** (`127.0.0.1`) for RTSP URLs from deploy inputs.
`allocate_ports.py --host` when nodes bind on a known IP.

Remote binaries → cooper-remote-device skill.

## PyYAML

```bash
pip install pyyaml
```

## Node logs

`{workspace_dir}/{pipeline_id}/logs/{node_id}.log`

Tail on startup failure before retry.

## Persisted paths (this skill only)

| File | Purpose |
|------|---------|
| `skills/cooper-pipeline/.workspace_dir` | Last workspace root (skill root; see [workspace-dir-contract.md](workspace-dir-contract.md)) |
| `{workspace_dir}/{pipeline_id}/pipeline.state.json` | Runtime state |

After successful init/deploy, stdout includes **`Workspace dir: /absolute/path`**.

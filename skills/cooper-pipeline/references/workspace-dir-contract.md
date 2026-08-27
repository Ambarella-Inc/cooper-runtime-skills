# Workspace directory contract

`contract_version: 1`

Machine-readable contract for pipeline workspace root persistence.
Agent orchestration steps live in [overview.md](overview.md) and [SKILL.md](../SKILL.md);
this doc defines **values only**.

## Persistence file

| Item | Value |
|------|-------|
| Path | `{skill_root}/.workspace_dir` |
| `skill_root` | Directory containing this skill's `SKILL.md` |
| Format | One line, absolute path |
| Git | Typically gitignored; may exist on device from prior sessions |

Example:

```text
/home/user/cooper_pipelines
```

## Agent resolve (before deploy / status / stop)

```bash
SKILL_ROOT=/path/to/skills/cooper-pipeline
WS="$(cat "$SKILL_ROOT/.workspace_dir")"
```

Resolve order:

1. User specifies a workspace path in the current request → use it (overwrites on init/deploy).
2. `{skill_root}/.workspace_dir` exists → read path from file.
3. First use → ask user; offer default **`$HOME/cooper_pipelines`**.

Unlike model-garden `.output_dir`, cooper-pipeline **scripts also read** this file when
`--workspace-dir` is omitted. Agent should still resolve from `{skill_root}` explicitly
for weak-model compliance.

## Script write (automatic)

On successful **init** or **deploy**, `pipeline_lib.py` writes `{skill_root}/.workspace_dir`
via `persist_workspace_dir()`. Agent may also pre-write before first deploy; successful
init/deploy overwrites with the resolved `--workspace-dir`.

## Script stdout (after successful init or deploy)

On successful **init** or **deploy**, scripts print:

```text
Workspace dir: /absolute/path
```

Agent should prefer this line when present; otherwise use `{skill_root}/.workspace_dir`.
Both must match the `--workspace-dir` used (or implied) for the command.

## Layout under workspace

| Path | Purpose |
|------|---------|
| `pipelines.json` | Registry |
| `node_index.json` | Provider NodeKeys, URLs, consumer pipeline ids (refcount) |
| `{pipeline_id}/pipeline.state.json` | Recipe, RTSP, nodes (`deploy_action`, `reused_from`, `node_key`) |
| `{pipeline_id}/deploy.env` | Ports for **start** nodes; URLs also for **reuse** |
| `{pipeline_id}/.session.json` | Started pids plus reuse/skip_viewer rows (no pid) |
| `{pipeline_id}/logs/{node_id}.log` | Node logs for locally started processes |
| `{pipeline_id}/image_publisher_py/` | Owner-pipeline image publisher when action=start |

Each deploy requires **`--pipeline-id`**; workspace is shared across parallel pipelines.
NodeKey reuse may point `deploy.env` URLs at another pipeline's running provider.

## Prohibited (Agent)

Unless the user explicitly specified the path **and** it was used for init/deploy:

- Do not use `/tmp/cooper_pipeline_*` or other invented temporary workspace roots.
- Do not use `{pipeline_id}/` subdirs as `--workspace-dir` (workspace is the parent).
- Do not look for `.workspace_dir` under workspace, cwd, or pipeline subdirs — only under `{skill_root}`.

## Difference from deploy inputs

**Workspace dir** = where pipeline projects live (this skill, intra-skill).
**Deploy inputs** (RTSP, models) = prerequisite skill outputs bridged on CLI — see
[deploy-input-contracts.md](deploy-input-contracts.md).

# Output directory contract

`contract_version: 1`

Machine-readable contract for model storage path persistence and downstream handoff.
Agent orchestration steps live in [workflow.md](workflow.md); this doc defines **values only**.

## Persistence file

| Item | Value |
|------|-------|
| Path | `{skill_root}/.output_dir` |
| `skill_root` | Directory containing this skill's `SKILL.md` |
| Format | One line, absolute path, no trailing newline required |
| Git | Typically gitignored; may exist on device from prior sessions |

Example:

```text
/home/user/model_garden_models
```

## Agent write (persist)

Write or overwrite `{skill_root}/.output_dir` **before** running `model_garden.py`:

1. User specifies a path in the current request → use it.
2. First use, no file → ask user; offer default `$HOME/model_garden_models`.
3. User changes storage location → overwrite with new absolute path.

```bash
SKILL_ROOT=/path/to/skills/ambarella-model-garden
echo /home/user/model_garden_models > "$SKILL_ROOT/.output_dir"
```

## Agent read (resolve)

Before every `--query`, `--sync`, or deploy handoff:

```bash
MG_DIR="$(cat "$SKILL_ROOT/.output_dir")"
```

Resolve order:

1. User specifies a path in the current request → use it (and persist per write rules above).
2. `{skill_root}/.output_dir` exists → read path from file.
3. First use → ask; offer default `$HOME/model_garden_models`; then persist.

## Script stdout (after successful run)

On successful completion of requested `--query` and/or `--sync`, `model_garden.py` prints:

```text
Output dir: /absolute/path
```

Agent should prefer this line for downstream CLI when present; otherwise use
`{skill_root}/.output_dir` contents. Both must match the `--output_dir` passed to the script.

## Downstream consumer

cooper-pipeline **`--model-garden-dir`** must equal this contract's absolute path
(`contract_version: 1`). See cooper-pipeline
[deploy-input-contracts.md](../../cooper-pipeline/references/deploy-input-contracts.md).

Pipeline reads `{output_dir}/local.json` and synced `.bin` files under that root.
It does **not** read `{skill_root}/.output_dir` — the Agent bridges the path on the CLI.

## Prohibited (Agent)

Unless the user explicitly specified the path **and** it was written to
`{skill_root}/.output_dir`:

- Do not use `/tmp/model_garden_*` or other invented temporary directories.
- Do not use workspace subdirectories (e.g. `~/cooper_pipelines/models`) as model root.
- Do not look for `.output_dir` under workspace or cwd — only under `{skill_root}`.

## JSON under output_dir

Relative to the resolved absolute `output_dir`:

| File | After |
|------|-------|
| `local.json` | query or sync |
| `query_result.json` | `--query` |
| `sync_result.json` | `--sync` |
| `remote.json` | catalog refresh |

Field definitions: [output-schemas.md](output-schemas.md).

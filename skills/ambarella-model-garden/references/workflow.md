# Agent workflow

Ordered steps for query/sync operations. Environment tables and chipset rules are in
[SKILL.md](../SKILL.md) Prerequisites; vp_bw gate is in [vp-bw.md](vp-bw.md).
Output dir contract: [output-dir-contract.md](output-dir-contract.md).

1. **Verify environment** — [SKILL.md](../SKILL.md) Prerequisites (Python, cooper-system,
   `--sync` tools). Any failure → **stop**.
2. **Prepare vp_bw (`--sync` only, blocking)** — [vp-bw.md](vp-bw.md). If unresolved, **stop**
   — do not resolve output dir or run `--sync`.
3. **Resolve chipset** — via cooper-system; pass `--chipset <chipset>` on every invocation.
   If unresolved, report error — do not guess.
4. **Resolve output directory** — see [Output directory](#output-directory) below. Ask only
   when user did not specify a path and `{skill_root}/.output_dir` does not exist.
5. **Persist output directory** — write absolute path to `{skill_root}/.output_dir` **before**
   running script. **Abort** if you would run query/sync or hand off to deploy without this
   file containing the path you pass to `--output_dir`.
6. **Run script** — `model_garden.py` with `--chipset`, `--output_dir`, `--model_names`, and
   `--query` / `--sync`. For `--sync`, only after vp_bw passes. Capture stdout/stderr and
   exit code. On success, stdout ends with **`Output dir: /absolute/path`**.
7. **Hand off results** — [output-schemas.md](output-schemas.md) / SKILL Output contract.
   For pipeline deploy: pass **`Output dir:`** value or `.output_dir` contents to
   `--model-garden-dir` (must match). Downstream skills: paths and JSON fields, not user prose.
8. **Summarize (user-facing only)** — When the user asked to query/sync/list:
   - `--output_dir` absolute path
   - Per model: `downloaded`, `latest`, local file paths
   - Per-bin `benchmarks[]`: inference time, CV memory, DRAM bandwidth
9. **On failure** — see [SKILL.md](../SKILL.md) Prerequisites; partial benchmarks or missing
   `dram_bandwidth` → [vp-bw.md](vp-bw.md). JSON field meanings → [output-schemas.md](output-schemas.md).

## Output directory {#output-directory}

Model storage path is saved in **`{skill_root}/.output_dir`** (one line, absolute).
`skill_root` = directory containing this skill's `SKILL.md`. Reuse in later sessions without
asking again.

**Resolve in order:**

1. User specifies a path in the current request → use it.
2. **`{skill_root}/.output_dir` exists** → read path from file.
3. **First use** — ask which directory; offer default **`$HOME/model_garden_models`**.

**Write `{skill_root}/.output_dir`:**

- After user confirms or specifies a path — **before** running script.
- When user changes storage location — overwrite with new absolute path.

```bash
SKILL_ROOT=/path/to/skills/ambarella-model-garden
OUTPUT_DIR="$(cat "$SKILL_ROOT/.output_dir")"
mkdir -p "$OUTPUT_DIR"
```

**Abort (do not proceed to script or deploy handoff):**

- `.output_dir` not read and not written when path is needed.
- Using `/tmp/model_garden_*`, workspace subdirs, or other invented paths without user
  specifying and persisting to `{skill_root}/.output_dir`.
- Passing a different path to `--model-garden-dir` than `.output_dir` / `Output dir:` when
  bridging to cooper-pipeline deploy.

**cooper-pipeline:** `--model-garden-dir` must equal this absolute path
(`output-dir-contract.md` `contract_version: 1`). Pipeline does not read `{skill_root}/.output_dir`
— Agent bridges on the CLI.

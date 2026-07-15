# Pipeline performance — loading and bandwidth

Measure a pipeline's **loading** (cpu usage, vp usage, memory usage) and **VP bandwidth** by differencing snapshots before and after the pipeline is running, then merge with per-process stats.

**Use this reference when the user asks to:** test or measure YOLOX pipeline loading and bandwidth; test any pipeline program's load and bandwidth; measure loading and bandwidth while running a pipeline.

Depends on collectors in [system-performance.md](system-performance.md) and [process-performance.md](process-performance.md).

**Build and start the pipeline via [cooper-pipeline](../../cooper-pipeline/SKILL.md)** — never generate or run `{name}_pipeline` from this skill.

→ Follow the multi-skill sequence below (baseline → cooper-pipeline start → wait → under load → compare).

## Process name

Match the cooper-pipeline install binary basename (without path):

| Pipeline / model | Process name (`<process>`) |
|------------------|----------------------------|
| YOLOX | `yolox_pipeline` |
| YOLOX → RTMPose | project binary from cooper-pipeline (e.g. under `YOLOX_RTMPose/install/bin/`) |
| Other | `{model_key}_pipeline` per [cooper-pipeline overview](../../cooper-pipeline/references/overview.md) |

Use that name for `./scripts/process.sh <process>` and output filenames.

## Multi-skill orchestration

```text
cooper-performance (baseline)
        ↓
cooper-pipeline (build + run_live.sh or user-run script)
        ↓
cooper-pipeline (wait: session pid alive)
        ↓
cooper-performance (under load + delta)
        ↓
cooper-performance (summarize vs baseline)
```

### Phase 1 — Baseline (before pipeline start)

**Precondition:** target `<process>` is **not** running. If it is, stop via cooper-pipeline `scripts/stop_previous_session.sh` first.

From `cooper-performance/`:

```bash
mkdir -p output
./scripts/run.sh --get bandwidth -o output/<process>_baseline_bw.json
```

Record for later delta:

- `bandwidth.vp.bandwidth`, `bandwidth.vp.usage`

### Phase 2 — Build and start (cooper-pipeline)

Switch to **[cooper-pipeline](../../cooper-pipeline/SKILL.md)**:

Do **not** capture under-load metrics until phase 3 passes.

### Phase 3 — Wait until the pipeline is up

Readiness is owned by cooper-pipeline; poll until **all** pass:

1. **Session file** — `${COOPER_PIPELINE_SKILL}/.pipeline_live_session` exists with `"pid"`.
2. **Process alive** — `kill -0 <pid>` succeeds.
3. **Startup complete** — log `${COOPER_PIPELINE_SKILL}/.pipeline_live.log` contains `[pipeline] config:` (see cooper-pipeline [params.md](../../cooper-pipeline/references/params.md)), **or** user confirms OSD on preview stream.

Poll every 2–5 s; typical startup is tens of seconds. If `kill -0` fails, tail the log and stop — do not proceed to phase 4.

When the agent did not start the pipeline (user-run script), wait until the user confirms the same readiness signals.

**Stabilize:** after readiness, wait **30–60 s** so VP bandwidth and CPU samples reflect steady inference (not one-time model load spikes only).

### Phase 4 — Under load

From `cooper-performance/`:

```bash
./scripts/run.sh --get bandwidth -o output/<process>_loaded_bw.json
./scripts/process.sh <process> -o output/<process>_loaded_process.json
```

### Phase 5 — Compute deltas and merge

**VP bandwidth:**

| Metric | Formula |
|--------|---------|
| `bandwidth.used` | loaded `bandwidth.vp.bandwidth` − baseline `bandwidth.vp.bandwidth` (parse MB/s) |
| `bandwidth.usage` | loaded `bandwidth.vp.usage` − baseline `bandwidth.vp.usage` (percentage-scale; `%` suffix in JSON) |

From `cooper-performance/` — **do not hand-merge JSON**; run:

```bash
./scripts/merge_pipeline.sh <process>
```

Reads `output/<process>_baseline_bw.json`, `output/<process>_loaded_bw.json`, and `output/<process>_loaded_process.json`; writes merged result back to `output/<process>_loaded_process.json` (includes `bandwidth.used` / `bandwidth.usage` deltas).

### Phase 6 — Summarize for the user

When summarizing for the user, prefer tables or bullet lists parsed from this JSON `output/<process>_loaded_process.json`.

### Output format — `output/<process>_loaded_process.json`

```json
{
  "process": "yolox_pipeline",
  "pid": "1234",
  "cpu": { "usage": "12.3%" },
  "memory": { "used": "256MB", "usage": "0.5000" },
  "nvp": { "usage": "95%" },
  "bandwidth": { "used": "607.278 MB/s", "usage": "0.0008%" }
}
```

`bandwidth.used` / `bandwidth.usage` are **deltas** from baseline VP snapshots, not absolute system totals. `bandwidth.usage` uses the same scale as `bandwidth.vp.usage` (percentage-scale with `%` suffix).

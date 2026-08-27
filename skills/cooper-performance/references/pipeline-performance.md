# Pipeline performance — loading and bandwidth

Measure a pipeline's **loading** (cpu usage, vp usage, memory usage) and **VP bandwidth** by differencing snapshots before and after the pipeline is running, then merge with per-process stats.

**Use this reference when the user asks to:** test or measure YOLOX pipeline loading and bandwidth; test any pipeline program's load and bandwidth; measure loading and bandwidth while running a pipeline.

Depends on collectors in [system-performance.md](system-performance.md) and [process-performance.md](process-performance.md).

**Pipeline lifecycle and identity only via skill name `cooper-pipeline`** (`skill_view("cooper-pipeline")` and follow that skill): deploy/start/stop/status, recipe/pipeline-id, and which process names to measure. Never invent names, RTSP, or node binaries here; never call cooper-pipeline scripts or scaffolds from this skill.

→ Follow the multi-skill sequence below (resolve → baseline → cooper-pipeline → wait → under load → compare).

## Resolve label and process names

Before collecting, invoke **`cooper-pipeline`** and ask it for:

| Placeholder | Obtain from cooper-pipeline |
|-------------|-----------------------------|
| **`<label>`** | Recipe id and/or pipeline-id used for this run (filename stem for bandwidth / merge outputs) |
| **`<process>`** | Process name(s) to pass to `process.sh` for the inference node(s) under test |

Do **not** hard-code or guess binary/comm names in this skill. If the recipe has multiple inference nodes, get the full list from **cooper-pipeline** and measure each. Publisher / viewer processes only if the user asks.

## Multi-skill orchestration

```text
cooper-pipeline (resolve <label> + <process> list)
        ↓
cooper-performance (baseline VP bandwidth)
        ↓
cooper-pipeline (stop if needed → deploy/start)
        ↓
cooper-pipeline (wait until ready)
        ↓
cooper-performance (under load + delta)
        ↓
cooper-performance (summarize vs baseline)
```

### Phase 0 — Resolve via cooper-pipeline

Invoke **`cooper-pipeline`** to identify the target recipe / pipeline-id (`<label>`) and the process name(s) (`<process>`) for later `process.sh` calls.

### Phase 1 — Baseline (before pipeline start)

**Precondition:** target inference process(es) are **not** running (idle VP snapshot). If a prior pipeline is up and the user wants a clean delta, invoke **`cooper-pipeline`** to stop it — do not run stop scripts from this skill.

From `cooper-performance/`:

```bash
mkdir -p output
./scripts/run.sh --get bandwidth -o output/<label>_baseline_bw.json
```

Record for later delta:

- `bandwidth.vp.bandwidth`, `bandwidth.vp.usage`

### Phase 2 — Deploy and start

Invoke skill **`cooper-pipeline`** to deploy/start the requested recipe (that skill owns prerequisites, workspace, and deploy). Do **not** capture under-load metrics until phase 3 passes. Do not start nodes from cooper-performance.

### Phase 3 — Wait until the pipeline is up

Readiness is owned by **`cooper-pipeline`**: follow that skill until it reports the pipeline is up.

Poll only through **cooper-pipeline** — do not poke session files or logs from this skill. If cooper-pipeline reports failure, stop — do not proceed to phase 4.

When the agent did not start the pipeline (user already running), wait until **cooper-pipeline** confirms readiness.

**Stabilize:** after readiness, wait **30–60 s** so VP bandwidth and CPU samples reflect steady inference (not one-time model load spikes only).

### Phase 4 — Under load

From `cooper-performance/`, using names from phase 0:

```bash
./scripts/run.sh --get bandwidth -o output/<label>_loaded_bw.json
./scripts/process.sh <process> -o output/<label>_loaded_process.json
```

If cooper-pipeline returned multiple process names, run `process.sh` once per name (separate `-o` files). Merge bandwidth into the **primary** inference process JSON that cooper-pipeline identifies.

### Phase 5 — Compute deltas and merge

**VP bandwidth** (system-wide; attributed to the pipeline run):

| Metric | Formula |
|--------|---------|
| `bandwidth.used` | loaded `bandwidth.vp.bandwidth` − baseline `bandwidth.vp.bandwidth` (parse MB/s) |
| `bandwidth.usage` | loaded `bandwidth.vp.usage` − baseline `bandwidth.vp.usage` (percentage-scale; `%` suffix in JSON) |

From `cooper-performance/` — **do not hand-merge JSON**; run:

```bash
./scripts/merge_pipeline.sh <label>
```

Expects `output/<label>_baseline_bw.json`, `output/<label>_loaded_bw.json`, and `output/<label>_loaded_process.json`; writes merged result back to `output/<label>_loaded_process.json` (adds `bandwidth.used` / `bandwidth.usage` deltas).

### Phase 6 — Summarize for the user

Prefer tables or bullets from `output/<label>_loaded_process.json` (and any extra per-node process JSONs). Include `<label>`, VP bandwidth **delta**, and per-process cpu / memory / nvp.

### Output format — `output/<label>_loaded_process.json`

```json
{
  "process": "<process>",
  "pid": "1234",
  "cpu": { "usage": "12.3%" },
  "memory": { "used": "256MB", "usage": "0.5000" },
  "nvp": { "usage": "95%" },
  "bandwidth": { "used": "607.278 MB/s", "usage": "0.0008%" }
}
```

`bandwidth.used` / `bandwidth.usage` are **deltas** from baseline VP snapshots, not absolute system totals. `bandwidth.usage` uses the same scale as `bandwidth.vp.usage` (percentage-scale with `%` suffix).

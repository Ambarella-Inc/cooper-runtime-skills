# System performance

System-level runtime metrics: CPU usage and load, DRAM, DRAM bandwidth, and cavalry (CV) memory.

## CLI reference

```bash
./scripts/run.sh [--get <field>] [-o <file>]
```

| Option | Description |
|--------|-------------|
| *(none)* | Full performance JSON (same as `--get performance`) |
| `--get <field>` | One top-level section, wrapped as `{"<field>": ...}` |
| `-o`, `--output <file>` | Also write to `<file>` (stdout unchanged) |
| `-h`, `--help` | Show help |

| `--get` field | Content |
|---------------|---------|
| `cpu` | Usage % (two `/proc/stat` samples 0.5 s apart), system load 1/5/15 min |
| `dram` | Total/used/buffers/cache/swap and usage ratio (`free -m`) |
| `bandwidth` | Theory DRAM BW plus Cortex/DSP/VP/GDMA/All (~1 s window) |
| `cavalry_mem` | Cavalry (CV) CMA total, used, usage ratio |
| `performance` | Alias for full report (same as no arguments) |

Only **top-level** keys; nested paths like `cpu.usage` are rejected.

## Examples

```bash
./scripts/run.sh                              # full report
./scripts/run.sh --get bandwidth
./scripts/run.sh --get dram
./scripts/run.sh --get cpu -o cpu.json        # save: must use -o
./scripts/run.sh -o perf.json
```

**System load**
```bash
./scripts/run.sh --get cpu -o cpu.json
```

## Output format

- Valid JSON with quoted keys.
- Top-level sections: `cpu`, `dram`, `bandwidth`, `cavalry_mem`.
- `--get <field>` (except `performance`) wraps the section, e.g. `{"cpu": { ... }}`.
- `bandwidth` includes `theory_bw` and per-engine objects (`all`, `cortex`, `dsp`, `vp`, `gdma`) with `bandwidth` and `usage` strings from `dram_statistics`.
- `dram.usage` and `cavalry_mem.usage` are fractional ratios (0–1), not percentages.

### Full report example

```json
{
  "cpu": {
    "usage": "12.3%",
    "load1m": "0.45",
    "load5m": "0.38",
    "load15m": "0.30"
  },
  "dram": {
    "total": "2048 MB",
    "used": "1024 MB",
    "buffers": "64 MB",
    "cache": "512 MB",
    "swap_total": "0 MB",
    "swap_free": "0 MB",
    "usage": "0.5000"
  },
  "bandwidth": {
    "theory_bw": "6400",
    "all": { "bandwidth": "1200 MB/s", "usage": "18.8%" },
    "cortex": { "bandwidth": "400 MB/s", "usage": "6.3%" },
    "dsp": { "bandwidth": "200 MB/s", "usage": "3.1%" },
    "vp": { "bandwidth": "400 MB/s", "usage": "6.3%" },
    "gdma": { "bandwidth": "200 MB/s", "usage": "3.1%" }
  },
  "cavalry_mem": {
    "total": "256MB",
    "used": "128MB",
    "usage": "0.5000"
  }
}
```

When summarizing for the user, prefer tables or bullet lists parsed from this JSON.

# cavalry_top application

The `cavalry_top` application monitors Cavalry (CVflow) device utilization on Cooper hardware. It reports per-device and per-process NVP usage, status, and related metrics. Other Cooper skills often use batch snapshot mode (`-bn1`) for one-shot scripting output.

## Options

| Short | Long | Description | Default |
|-------|------|-------------|---------|
| `-u` | `--sample-usec` | Sample period in microseconds | — |
| `-c` | `--sample-cnt` | Number of samples to collect | — |
| `-b` | `--batch` | Batch mode — collect samples without interactive refresh | off |
| `-n` | `--num-iterations` | Number of iterations (typically used with `-b`) | — |
| `-h` | `--help` | Print help | — |

## Examples

**1. Interactive monitoring (default)**

```bash
cavalry_top
```

**2. Periodic sampling — 100 µs interval, 10 000 samples**

```bash
cavalry_top -u 100 -c 10000
```

**3. One-shot snapshot for scripting**

```bash
cavalry_top -bn1
```

## When done — return to overview

After the user's request is fulfilled (command executed, output explained, or they confirm success):

1. Read [overview.md](overview.md) (**subsequent visit**).
2. Present **only** the numbered next-step prompts — do **not** repeat the overview summary or **More details** doc references.
3. Wait for the user to choose the next Cooper SDK task.

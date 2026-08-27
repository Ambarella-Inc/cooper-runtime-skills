# Process performance

Per-process CPU, memory, and NVP (Cavalry) usage.

## Agent hard rules (do not skip)

1. **Collector only** — answer from `./scripts/process.sh` JSON alone. Never treat the target program's own stdout (VP time, bandwidth banners, etc.) as the answer.
2. **Never launch the target** — `<process_name>` is a **match string** for an already-running process, not a program to run. Forbidden after `process not found` (or any failed collect): `find`/`which` then exec, `/path/to/<name>`, `<name> &`, `nohup`, `./<name>`.
3. **On `process not found`** — report that it is not running; stop. Do not retry by starting it.

## CLI reference

```bash
./scripts/process.sh <process_name> [-o <file>]
```

| Option | Description |
|--------|-------------|
| `<process_name>` | Match `/proc/<pid>/comm` or executable basename exactly. `pgrep -f` hits are rejected unless they pass this check (avoids matching `./process.sh test_nnctrl`). **Match only — never execute** as a shell command or binary path. |
| `-o`, `--output <file>` | Also write output (default when omitted: `output/process.json`) |
| `-h`, `--help` | Show help |

If the process is not running, the script prints `Error: process not found: <process_name>` to stderr, exits with code 1, and does **not** write JSON. That is a final failure for this skill until the process is already running.

## Examples

```bash
./scripts/process.sh test_nnctrl
./scripts/process.sh test_nnctrl -o output/test_nnctrl.json
```

## Output format

```json
{
  "process": "test_nnctrl",
  "pid": "1234",
  "cpu": { "usage": "12.3%" },
  "memory": { "used": "256MB", "usage": "0.5000" },
  "nvp": { "usage": "95%" }
}
```

When summarizing for the user, prefer tables or bullet lists parsed from this JSON only.

## Pitfalls

- **Do not exec the process name** — quoted argument to `process.sh` only; never launch it to “make metrics available”.
- **Do not hunt-and-run** — no `find`/`which`/`ps` followed by executing the binary. Optional `ps` to confirm absence is fine; execution is not.
- **Do not invent metrics** — if exit code is non-zero, do not summarize fake or unrelated tool output.
- **`pgrep -f` false positives** — a shell running `./process.sh <name>` is not the target process; matching requires `comm` or executable basename.
- **NVP N/A** — process not on CVflow, `cavalry_top` missing, or no matching row.

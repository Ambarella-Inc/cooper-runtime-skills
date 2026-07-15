# Process performance

Per-process CPU, memory, and NVP (Cavalry) usage.

## CLI reference

```bash
./scripts/process.sh <process_name> [-o <file>]
```

| Option | Description |
|--------|-------------|
| `<process_name>` | Match `/proc/<pid>/comm` or executable basename exactly. `pgrep -f` hits are rejected unless they pass this check (avoids matching `./process.sh test_nnctrl`). **Never execute** as a shell command. |
| `-o`, `--output <file>` | Also write output (default when omitted: `output/process.json`) |
| `-h`, `--help` | Show help |

If the process is not running, the script prints `Error: process not found: <process_name>` to stderr, exits with code 1, and does **not** write JSON.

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

When summarizing for the user, prefer tables or bullet lists parsed from this JSON.

## Pitfalls
 
- **Do not exec the process name** — quoted argument to the collector only.
- **`pgrep -f` false positives** — a shell running `./process.sh <name>` is not the target process; matching requires `comm` or executable basename.
- **NVP N/A** — process not on CVflow, `cavalry_top` missing, or no matching row.

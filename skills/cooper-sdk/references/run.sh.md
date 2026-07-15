# SDK inventory CLI

Query installed SDK libraries, tools, and demos on a Cooper device via `./scripts/run.sh`.

## Workflow

1. `cd` to the skill directory (`cooper-sdk/`).
2. Run the inventory CLI for full SDK info, or `--get <section>` for one section.
3. Prefer `-o <file>` when the user needs a saved artifact; otherwise print stdout to the user.

Do not assume standard JSON parsers will work without adjustment—see [Output format](#output-format).

## CLI reference

| Option | Description |
|--------|-------------|
| *(none)* | Same as `--get sdk`: libraries, tools, and demos |
| `--get library` | Shared libraries under `/usr/lib64` with name and version |
| `--get tool` | Binaries in `/usr/bin` excluding `test_*` |
| `--get demo` | Binaries in `/usr/bin` whose names start with `test_` |
| `--get sdk` | All three sections (libraries, tools, demos) |
| `--has <name>` | Exit 0 if `/usr/bin/<name>` exists and is executable; else exit 1 |
| `-o <file>` | Write output to `<file>` instead of stdout |
| `-h`, `--help` | Show help |

```bash
./scripts/run.sh [--get <library|tool|demo|sdk>] [--has <name>] [-o <file>]
```

Other Cooper skills use **`--has`** to verify SDK binaries (e.g. `test_encode`,
`eazyai_video.sh`) instead of shipping their own compatibility scripts.

## Examples

Get everything (libraries, tools, demos):

```bash
./scripts/run.sh
```

Same as explicit `sdk` section:

```bash
./scripts/run.sh --get sdk
```

Libraries only:

```bash
./scripts/run.sh --get library
```

Tools only:

```bash
./scripts/run.sh --get tool
```

Demos (`test_*` binaries) only:

```bash
./scripts/run.sh --get demo
```

Save tools list to a file:

```bash
./scripts/run.sh --get tool -o tools.json
```

Verify a required binary before running another skill:

```bash
./scripts/run.sh --has test_encode
./scripts/run.sh --has eazyai_video.sh
```

## Output format

Output is **JSON-like**, not strict JSON:

- Top-level keys are unquoted: `libraries:`, `tools:`, `demos:`.
- Entries use `{"name"="...", "version"="..."}` for libraries (version may be `unknown`).
- Tool and demo entries use `{"name"="..."}` only.

Example (truncated):

```text
{
	libraries: [
		{"name"="libfoo.so", "version"="1.2.3"},
	],
	tools: [
		{"name"="some_tool"},
	],
	demos: [
		{"name"="test_bar"},
	]
}
```

When summarizing for the user, present tables or bullet lists; do not claim the file is RFC 8259 JSON unless you transform it.

## When done — return to overview

After the user's request is fulfilled (command executed, output explained, or they confirm success):

1. Read [overview.md](overview.md) (**subsequent visit**).
2. Present **only** the numbered next-step prompts — do **not** repeat the overview summary or **More details** doc references.
3. Wait for the user to choose the next Cooper SDK task.

# test_nnctrl application

The `test_nnctrl` application uses the NNCtrl library to run networks on CVflow™ hardware. It supports **file mode only** — feed input files to the network and write output files when inference finishes.

## Global options

Apply once per invocation (not scoped to a single `-b` block).

| Short | Long | Description | Default |
|-------|------|-------------|---------|
| `-d` | `--log-level` | libnnctrl log level: `0` Error, `1` Warning, `2` Info, `3` Debug, `4` Verbose | `2` |
| `-V` | `--ctrl-verbose` | Verbose nnctrl library info | off |
| `-c` | `--cache` | mmap cache memory | noncache |
| `-e` | `--print-time` | Print execute time of all networks | disabled |
| `-s` | `--single-run` | Run single DAG in one ioctl per network | off |
| `-k` | `--crc32` | Compare later outputs to first via CRC32 | disabled |
| `-K` | `--cksum` | Compare later outputs to first via checksum (faster than CRC32) | disabled |
| `-t` | `--iter` | Run iterations; `0` = loop forever (`0xffffffff`) | `1` |
| | `--print-interval` | Print interval for average ARM and VP run time | — |
| `-m` | `--mode` | Multi-network scheduling (see [Run modes](#run-modes)) | `0` |
| `-w` | `--ck-bw` | Check whether VP memory bandwidth is sufficient for all networks; loop count follows `-t` | — |
| | `--version` | Show library and cavalry parser version | — |
| `-h` | `--help` | Print help | — |

### Run modes (`-m` / `--mode`)

| Value | Behavior |
|-------|----------|
| `0` | Serial — one network after another |
| `1` | Parallel — multi-thread |
| `2` | Random order switch between networks |

## Network options

Specify after each `-b` / `--cvr-bin`. Repeat `-b` blocks for multiple networks.

| Short | Long | Description | Default / notes |
|-------|------|-------------|-----------------|
| `-b` | `--cvr-bin` | Cavalry_gen network binary (`.bin`) | required per network |
| | `--comm-bin` | Shared weights binary (use before network `-b` blocks) | — |
| | `--in` | Input port: `<name>=<file>` | after network |
| | `--out` | Output port: `<name>=<file>` | after network |
| | `--dummy` | Feed dummy data (`0..255`) to inputs | — |
| `-v` | `--net-verbose` | Verbose neural-network info | after network |
| | `--no` | Do not allocate port memory in libnnctrl | after port |
| | `--no-rotate-flip-poke` | Do not poke rotate-flip for network | — |
| | `--rotate-flip` | Port rotate-flip bitmap (after port). Bits (high→low): `4` pflip, `3` dflip, `2` vflip, `1` hflip, `0` rotate. Example: vflip+rotate = `0x05`. **Output does not support hflip+rotate.** | — |
| | `--update-pitch` | Override port pitch (32-byte CNNGen default may not fit). Requires `--no` on port. | after port |
| | `--export-pitch` | Set port pitch to default; export in/out pitch poke info | after network |
| | `--off-pitch-check` | Disable port pitch check in libnnctrl | on by default |
| | `--update-addr-inc` | Port address increment for batch mode (`--batch N`); use with `--no`. Zero, or non-zero when `--update-pitch` and `--batch` together. | after port |
| | `--off-reuse` | Disable port memory reuse in libnnctrl | reuse on |
| | `--dvi` | Query DVI description by `dvi_id` | after network |
| | `--dump` | Path for blob and DVI dump (must exist); disables port reuse | after network |
| | `--nvp-affinity` | NVP hardware affinity | after network |
| | `--gvp-affinity` | GVP hardware affinity | after network |
| | `--cert` | Certificate file for encrypted network | — |
| | `--key` | re-encrypted-key (dek-encrypted-pek) for encrypted network | — |
| | `--digest` | Digest file for encrypted network | — |
| | `--split` | Issue split ioctl count per network | after network |
| | `--no-auto-resume` | Do not auto-resume when preempted by higher-priority net | disabled |
| | `--no-chip-check` | Skip chip-arch check between NET.bin and libnnctrl (**debug only**) | disabled |
| | `--en-dvi-check` | Check DVI CRC32 on VP hang (slower `load_net`) | disabled |
| | `--priority` | Run priority `0` (lowest) – `31` (highest) | after network |
| | `--feed-mem` | Feed network binary from memory instead of filename | disabled |
| | `--high-mem` | Load network binary partially in high memory (> 3.5 GB) | disabled |
| | `--sep-itm-mem` | Load intermediate IO to separated memory | disabled |
| | `--persist-net` | Do not free network memory after exit | disabled |
| | `--keep-pad` | Keep padding in saved output files | remove padding |
| | `--port-header` | Add header to port binary (dimension, data_format, size, …) | — |
| | `--hw-cksum` | Hardware checksum (internal use) | disabled |
| | `--batch` | Batch count for network run | after network |
| | `--bin-version` | Show cavalry network binary version | requires `-b` |

## Query / inspect options

| Long | Description |
|------|-------------|
| `--show-io` | Show all network input and output tensor info |
| `--show-encrypt` | Encrypt state: `0` unencrypted, `1` encrypted by pek |
| `--show-user` | User data in network binary (hex) |

## Examples

**1. Run one network with cache memory and print execute time**

```bash
test_nnctrl -c -e -b <network.bin> --in <name>=<file> --out <name>=<file>
```

**2. Run one network with multi-IO**

```bash
test_nnctrl -b <network.bin> \
  --in <name_0>=<file_0> --in <name_1>=<file_1> \
  --out <name_0>=<file_0> --out <name_1>=<file_1>
```

**3. Multi-network, single thread, 10 iterations**

```bash
test_nnctrl -m 0 -t 10 \
  -b <network_0.bin> --in <name>=<file> --out <name>=<file> \
  -b <network_1.bin> --in <name>=<file> --out <name>=<file>
```

**4. Multi-network, multi-thread, loop forever, checksum verify**

```bash
test_nnctrl -m 1 -t 0 -k \
  -b <network_0.bin> --in <name>=<file> --out <name>=<file> \
  -b <network_1.bin> --in <name>=<file> --out <name>=<file>
```

**5. Multi-network, random order, loop forever, checksum verify**

```bash
test_nnctrl -m 2 -t 0 -k \
  -b <network_0.bin> --in <name>=<file> --out <name>=<file> \
  -b <network_1.bin> --in <name>=<file> --out <name>=<file>
```

**6. Shared weights + multi-network**

```bash
test_nnctrl --comm-bin <comm.bin> \
  -b <network_0.bin> --in <name>=<file> --out <name>=<file> \
  -b <network_1.bin> --in <name>=<file> --out <name>=<file>
```

**7. Check VP memory bandwidth**

```bash
test_nnctrl -w
```

**8. Library / parser version**

```bash
test_nnctrl --version
```

**9. Network binary version**

```bash
test_nnctrl -b <network.bin> --bin-version
```

## When done — return to overview

After the user's request is fulfilled (command executed, output explained, or they confirm success):

1. Read [overview.md](overview.md) (**subsequent visit**).
2. Present **only** the numbered next-step prompts — do **not** repeat the overview summary or **More details** doc references.
3. Wait for the user to choose the next Cooper SDK task.

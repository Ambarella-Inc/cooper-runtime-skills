# test_cavalry_mem application

The `test_cavalry_mem` application allocates, frees, and benchmarks Cavalry (CVflow) memory on Cooper hardware. It supports memory usage queries, DMA/memcpy performance tests, mempool management, and buffer inspection. Other Cooper skills use `-g` to read total Cavalry memory for capacity checks.

## Memory options

| Short | Long | Description | Default |
|-------|------|-------------|---------|
| `-s` | `--size` | Allocate the specified size of Cavalry memory | — |
| `-d` | `--addr` | Free memory at the specified physical address | — |
| `-c` | `--cache` | Use cached memory | non-cached |
| `-y` | `--auto-recycle` | Auto-recycle memory on leakage | off |
| `-p` | `--share-to-dsp` | Mark memory as shareable to DSP (CV5 only; not needed on CV2x) | off |
| `-f` | `--mem-fd` | Use dmabuf fd | off |
| | `--time` | Measure allocation time | off |

## Performance options

| Short | Long | Description |
|-------|------|-------------|
| `-m` | `--memcpy` | Benchmark memcpy read/write (respects `-c` for cached vs non-cached) |
| | `--dmacopy` | Benchmark DMA copy (non-cached) |
| | `--start-size` | DMA copy benchmark: start size |
| | `--inc-size` | DMA copy benchmark: increment copy size each step |
| | `--inc-addr` | DMA copy benchmark: increment destination start address |

## Loop / stress options

| Short | Long | Description | Default |
|-------|------|-------------|---------|
| | `--loop-cv` | Loop allocate and free Cavalry memory of given size | — |
| | `--loop-os` | Loop allocate and free OS user-space memory of given size | — |
| `-t` | `--iter` | Iteration count; `0` = endless loop | — |

## Query / inspect options

| Short | Long | Description |
|-------|------|-------------|
| `-g` | `--usage-mem` | Print used and free Cavalry memory size |
| | `--query-usage` | Query memory usage for all partitions (`ALL` / `USER` / `SHARE_TO_DSP`) |
| | `--query-buf` | Query Cavalry buffer physical address by `buf_id` |
| | `--show-all-buf` | Show all Cavalry buffer physical addresses and sizes |

## Mempool options

| Long | Description |
|------|-------------|
| `--append` | Append to mempool at specified physical address |
| `--asize` | Size when appending to mempool |
| `--remove` | Remove from mempool at specified physical address |
| `--access` | Access memory after append (for memcpy benchmark) |

## Runtime / debug options

| Short | Long | Description | Default |
|-------|------|-------------|---------|
| `-v` | `--verbose` | Verbose output | off |

## Examples

**1. Allocate Cavalry memory**

```bash
test_cavalry_mem -s <size>
```

**2. Free Cavalry memory by physical address**

```bash
test_cavalry_mem -d <phys_addr>
```

**3. Get used and free memory size**

```bash
test_cavalry_mem -g
```

**4. Memcpy benchmark (non-cached)**

```bash
test_cavalry_mem -m <size>
```

**5. Memcpy benchmark (cached)**

```bash
test_cavalry_mem -m <size> -c
```

**6. DMA copy benchmark (non-cached)**

```bash
test_cavalry_mem --dmacopy <size> --start-size 4096 --inc-size 4096 --inc-addr 1
```

**7. Loop allocate and free Cavalry memory (endless)**

```bash
test_cavalry_mem --loop-cv <size> -t 0
```

**8. Loop allocate and free OS user-space memory (endless)**

```bash
test_cavalry_mem --loop-os <size> -t 0
```

**9. Query IDSP command queue physical address (`buf_id` 13)**

```bash
test_cavalry_mem --query-buf 13
```

**10. Query IDSP message queue physical address (`buf_id` 14)**

```bash
test_cavalry_mem --query-buf 14
```

**11. Query memory usage for all partitions**

```bash
test_cavalry_mem --query-usage
```

**12. Append region to mempool**

```bash
test_cavalry_mem --append <phys_addr> --asize <size>
```

**13. Remove region from mempool**

```bash
test_cavalry_mem --remove <phys_addr>
```

**14. Memcpy benchmark on appended mempool memory**

```bash
test_cavalry_mem --append <phys_addr> --asize <size> --access -y -c
```

**15. Show all Cavalry buffer physical addresses and sizes**

```bash
test_cavalry_mem --show-all-buf
```

## When done — return to overview

After the user's request is fulfilled (command executed, output explained, or they confirm success):

1. Read [overview.md](overview.md) (**subsequent visit**).
2. Present **only** the numbered next-step prompts — do **not** repeat the overview summary or **More details** doc references.
3. Wait for the user to choose the next Cooper SDK task.

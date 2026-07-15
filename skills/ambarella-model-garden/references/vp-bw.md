# DRAM bandwidth (`test_nnctrl -w`)

`--sync` benchmarks call `test_nnctrl -w`, which requires:

```
/usr/share/ambarella/vp_bw/memset_split_0.dvi
```

**Before `--sync`**, ensure this file exists (not handled by `model_garden.py`). This is a
**blocking gate** — do not download or benchmark until it passes.

## Resolution steps

1. If `/usr/share/ambarella/vp_bw/memset_split_0.dvi` exists → proceed.
2. Else locate `assets/vp_bw/arch_<AMBARELLA_ARCH>/memset_split_0.dvi` under this skill
   (e.g. `arch_n1_655/`) and copy to the target path.
3. If copy fails (no write permission / no `sudo`) → **stop immediately**. Do **not** run
   `--sync` (even download-only). Give the user the manual install command and wait for
   confirmation:

```bash
sudo mkdir -p /usr/share/ambarella/vp_bw && \
sudo cp <skill-dir>/assets/vp_bw/arch_${AMBARELLA_ARCH}/memset_split_0.dvi \
  /usr/share/ambarella/vp_bw/memset_split_0.dvi
```

Replace `<skill-dir>` with the absolute path to this skill folder. After the user confirms
installation, re-check the target path, then continue with `--sync`.

## Verify

```bash
test -f /usr/share/ambarella/vp_bw/memset_split_0.dvi || \
  test -f assets/vp_bw/arch_<arch>/memset_split_0.dvi
```

Replace `<arch>` with resolved `AMBARELLA_ARCH` (underscore form, e.g. `n1_655`).

## Partial benchmark failure

If `-e` succeeds but `-w` fails, sync may still write partial results (inference time +
memory without DRAM bandwidth). Re-install vp_bw and re-sync.

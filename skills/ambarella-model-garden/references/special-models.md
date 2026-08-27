# Special Model Rules

Default file selection uses `{chipset}_*.bin`. Archive bundles and LongCLIP deviate from this pattern.

## Default (most models)

For a given `--chipset` (e.g. `n1-655`):

- **Remote selection**: files matching `n1-655_*.bin`
- **Benchmark**: each matching `.bin` is tested with `test_nnctrl`
- **Storage**: `{output_dir}/{ShortName}/n1-655_*.bin`

## Archive bundle models (generic)

Any model whose HuggingFace repo ships `{chipset}_*.tar` or `{chipset}_*.tar.gz` is handled the same way — no per-model whitelist. Examples: **LLaVA-OneVision**, **Florence2**, **InternVL3.5**, **Moondream2**.

| Aspect | Behavior |
|--------|----------|
| Remote files | `{chipset}_*.tar` or `{chipset}_*.tar.gz` (not standalone `.bin`) |
| After download | Script auto-extracts each archive to a sibling directory (filename minus `.tar` / `.tar.gz`) |
| `extracted_dirs` | Relative paths to all extraction directories, stored in `local.json` and result JSON |
| Benchmark | Searches the model directory for `{chipset}_*.bin`; if the model has archives but none match, sync succeeds with empty `benchmarks[]` (bundle-only models) |

Example with `--chipset n1-655`:

```
Florence2/
├── n1-655_florence2_0.23B.tar.gz
└── n1-655_florence2_0.23B/              ← extracted_dirs[0]
    └── …

InternVL3.5/
├── n1-655_internvl_3.5_2B.tar.gz
├── n1-655_internvl_3.5_2B/
├── n1-655_internvl_3.5_4B.tar.gz
└── n1-655_internvl_3.5_4B/              ← multiple extracted_dirs
```

Re-sync removes old extracted directories when the corresponding archive file is replaced or removed.

## LongCLIP

| Aspect | Behavior |
|--------|----------|
| Model bins | `{chipset}_*.bin` (same as default) |
| Extra files | Always downloaded, regardless of chipset prefix: |
| | `longclip_base_patch16_token_embedding_weight.bin` |
| | `tokenizer.json` |
| Benchmark | Only `{chipset}_*.bin` files are benchmarked; auxiliary files are skipped |

The auxiliary files are shared across chipsets and must be present locally but do not produce benchmark entries.

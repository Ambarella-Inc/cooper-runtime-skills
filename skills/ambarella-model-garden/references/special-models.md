# Special Model Rules

Default file selection uses `{chipset}_*.bin`. Two models deviate from this pattern.

## Default (most models)

For a given `--chipset` (e.g. `n1-655`):

- **Remote selection**: files matching `n1-655_*.bin`
- **Benchmark**: each matching `.bin` is tested with `test_nnctrl`
- **Storage**: `{output_dir}/{ShortName}/n1-655_*.bin`

## LLaVA-OneVision

| Aspect | Behavior |
|--------|----------|
| Remote files | `{chipset}_*.tar` (not `.bin`) |
| After download | Script auto-extracts tar to a sibling directory (same name minus `.tar`) |
| `extracted_path` | Relative path to extraction directory, stored in `local.json` and result JSON |
| Benchmark | Script searches extracted directory for testable `{chipset}_*.bin` files |

Example with `--chipset n1-655`:

```
LLaVA-OneVision/
├── n1-655_llava.tar
└── n1-655_llava/              ← extracted_path
    └── n1-655_llava_encoder.bin
```

Re-sync removes old extracted directory if the tar file is replaced.

## LongCLIP

| Aspect | Behavior |
|--------|----------|
| Model bins | `{chipset}_*.bin` (same as default) |
| Extra files | Always downloaded, regardless of chipset prefix: |
| | `longclip_base_patch16_token_embedding_weight.bin` |
| | `tokenizer.json` |
| Benchmark | Only `{chipset}_*.bin` files are benchmarked; auxiliary files are skipped |

The auxiliary files are shared across chipsets and must be present locally but do not produce benchmark entries.

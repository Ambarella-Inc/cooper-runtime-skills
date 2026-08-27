# Output JSON Schemas

Schemas reflect the actual output of `scripts/model_garden.py`. All `last_modified` timestamps use ISO 8601 in UTC+8, e.g. `2025-01-15T10:30:00+08:00`.

## remote.json

Cached catalog from HuggingFace. Refreshed when missing or older than 30 minutes.

```json
[
  {
    "model_name": "Ambarella/RTMPose",
    "last_modified": "2025-01-15T10:30:00+08:00",
    "files": [
      {
        "path": "cv72_cavalry3.0.4_rtmpose.bin",
        "sha256": "abc123..."
      }
    ]
  }
]
```

Only models with at least one file matching the current `--chipset` are included.

## local.json

Persistent registry keyed by full model name (`Ambarella/ModelName`).

```json
{
  "Ambarella/RTMPose": {
    "online": true,
    "last_modified": "2025-01-15T10:30:00+08:00",
    "files": [
      {
        "path": "RTMPose/cv72_cavalry3.0.4_rtmpose.bin",
        "sha256": "abc123...",
        "inputs": [
          {
            "name": "input",
            "shape": "[1, 3, 256, 192]",
            "data_format": "(0, 0, 0, 0)"
          }
        ],
        "outputs": [
          {
            "name": "simcc_x",
            "shape": "[1, 17, 384]",
            "data_format": "(1, 1, 0, 4)"
          },
          {
            "name": "simcc_y",
            "shape": "[1, 17, 512]",
            "data_format": "(1, 1, 0, 4)"
          }
        ]
      }
    ],
    "benchmarks": [
      {
        "path": "RTMPose/cv72_cavalry3.0.4_rtmpose.bin",
        "inference_time_us": "479509",
        "cv_memory": "208.86 MB, 19.05%",
        "dram_bandwidth": "6731 MB/s, 38.46%"
      }
    ]
  }
}
```

Optional fields:

- `extracted_dirs` — list of relative extraction directories for archive bundle models (one entry per archive)

### `files[]` I/O entry

Present after a successful `--sync` benchmark pass (`test_nnctrl --show-io` per `.bin`):

| Field | Meaning |
|-------|---------|
| `inputs[]` | Network input ports |
| `outputs[]` | Network output ports |
| `name` | Port name in the cavalry binary |
| `shape` | `[N, C, H, W]` string from `dim:` |
| `data_format` | `(…)` tuple string from `data_fmt:` |

Downstream inference **codegen** consumers use port counts (`len(inputs)` / `len(outputs)`)
and `shape` for network wiring and preprocess sizing. If missing, re-run `--sync` on device.

## query_result.json

Written after `--query`. One entry per requested model.

```json
[
  {
    "model_name": "Ambarella/RTMPose",
    "online": true,
    "result": "success",
    "last_modified": "2025-01-15T10:30:00+08:00",
    "downloaded": true,
    "latest": true,
    "files": [
      {
        "path": "RTMPose/cv72_cavalry3.0.4_rtmpose.bin",
        "inputs": [{ "name": "input", "shape": "[1, 3, 256, 192]", "data_format": "(0, 0, 0, 0)" }],
        "outputs": [
          { "name": "simcc_x", "shape": "[1, 17, 384]", "data_format": "(1, 1, 0, 4)" },
          { "name": "simcc_y", "shape": "[1, 17, 512]", "data_format": "(1, 1, 0, 4)" }
        ]
      }
    ],
    "benchmarks": [
      {
        "path": "RTMPose/cv72_cavalry3.0.4_rtmpose.bin",
        "inference_time_us": "479509",
        "cv_memory": "208.86 MB, 19.05%",
        "dram_bandwidth": "6731 MB/s, 38.46%"
      }
    ]
  }
]
```

Field notes:

| Field | Meaning |
|-------|---------|
| `result` | `"success"` when query completed with a live remote catalog; otherwise a warning or error reason (see below) |
| `online` | Model exists in remote catalog (`false` if removed from HuggingFace) |
| `downloaded` | Local copy exists in `local.json` |
| `latest` | Local `last_modified` matches `remote.json`. If `result` is a cache warning, `remote.json` was not refreshed from HuggingFace — `latest` only reflects the cached catalog, not the live website |
| `files` | Local paths if downloaded, otherwise remote repo paths; includes `inputs` / `outputs` when synced |
| `benchmarks` | From `local.json`; empty if not yet synced |

When `online` is `false`, the model is absent from the remote catalog but may still have local data from a previous sync.

`result` values:

| Value | Meaning |
|-------|---------|
| `"success"` | Remote catalog is current; per-model status is reliable |
| `Cannot reach HuggingFace ...; using cached remote.json` | HF unreachable; `online` / `latest` are based on cached `remote.json`, not the live website |
| `Failed to refresh remote catalog: ...; using cached remote.json` | Refresh failed; using previously cached `remote.json` |
| `Cannot reach HuggingFace ...; no cached remote.json available` | HF unreachable and no cache |
| `Model not found in remote catalog: ...` | Model not in catalog (may be combined with a cache warning) |

## sync_result.json

Written after `--sync`. One entry per requested model.

```json
[
  {
    "model_name": "Ambarella/RTMPose",
    "online": true,
    "result": "success",
    "last_modified": "2025-01-15T10:30:00+08:00",
    "files": [
      {
        "path": "RTMPose/cv72_cavalry3.0.4_rtmpose.bin",
        "inputs": [{ "name": "input", "shape": "[1, 3, 256, 192]", "data_format": "(0, 0, 0, 0)" }],
        "outputs": [
          { "name": "simcc_x", "shape": "[1, 17, 384]", "data_format": "(1, 1, 0, 4)" },
          { "name": "simcc_y", "shape": "[1, 17, 512]", "data_format": "(1, 1, 0, 4)" }
        ]
      }
    ],
    "benchmarks": [
      {
        "path": "RTMPose/cv72_cavalry3.0.4_rtmpose.bin",
        "inference_time_us": "479509",
        "cv_memory": "208.86 MB, 19.05%",
        "dram_bandwidth": "6731 MB/s, 38.46%"
      }
    ],
    "added_files": [],
    "removed_files": []
  }
]
```

Field notes:

| Field | Meaning |
|-------|---------|
| `result` | `"success"` if download and all benchmarks completed; otherwise a specific failure reason (e.g. `test_nnctrl -w failed for ...`). Partial benchmark failures still populate `benchmarks[]` with available metrics; `inputs` / `outputs` are written when `--show-io` succeeds even if `-w` fails. |
| `added_files` | Newly downloaded files (empty on first full download) |
| `removed_files` | Files deleted because remote removed them |
| `extracted_dirs` | Present for archive bundle models; lists all extraction directories |

If the model is already up to date, `result` is `"success"` and `added_files` / `removed_files` are empty arrays with existing benchmarks returned unchanged.

Partial benchmark failure example (`-e` succeeded, `-w` failed — inference time and memory are kept):

```json
{
  "model_name": "Ambarella/DeepLabV3Plus",
  "online": true,
  "result": "test_nnctrl -w failed for /home/user/models/DeepLabV3Plus/n1-655_deeplab_v3plus_resnet50_act16.bin: check bw of all nets err",
  "files": [...],
  "benchmarks": [
    {
      "path": "DeepLabV3Plus/n1-655_deeplab_v3plus_resnet50_act16.bin",
      "inference_time_us": "10302",
      "cv_memory": "35.90 MB, 3.27%"
    }
  ]
}
```

Complete benchmark failure example (`-e` failed — no metrics available):

```json
{
  "model_name": "Ambarella/SomeModel",
  "online": true,
  "result": "test_nnctrl -e failed for /home/user/models/SomeModel/model.bin: ...",
  "files": [...],
  "benchmarks": []
}
```

## benchmarks[] entry

Each testable `.bin` file gets one benchmark object:

| Field | Source | Example |
|-------|--------|---------|
| `path` | Relative to `--output_dir` | `RTMPose/cv72_xxx.bin` |
| `inference_time_us` | `test_nnctrl -e` → `total_vp_time` | `"479509"` |
| `cv_memory` | Model memory vs total CV memory | `"208.86 MB, 19.05%"` |
| `dram_bandwidth` | Net bandwidth vs total VP margin BW (omitted when `test_nnctrl -w` fails or `/usr/share/ambarella/vp_bw/memset_split_0.dvi` is missing) | `"6731 MB/s, 38.46%"` |

Models with multiple `.bin` files (or extracted tar contents) produce multiple `benchmarks[]` entries.

## Local file layout

Models are stored under `{output_dir}/{ShortName}/`:

```
/path/to/models/
├── remote.json
├── local.json
├── query_result.json
├── sync_result.json
├── RTMPose/
│   └── n1-655_cavalry3.0.4_rtmpose.bin
└── LLaVA-OneVision/
    ├── n1-655_xxx.tar.gz
    └── n1-655_xxx/          ← extracted contents (extracted_dirs)
        └── …
```

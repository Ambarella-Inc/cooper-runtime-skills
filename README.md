# Cooper Runtime Skills

This repository provides Cooper Runtime Skills for Cooper Foundry on-device development.  These skills enable an agent to discover system and Cooper software development kit (SDK) capabilities, manage peripherals and video streaming, query and synchronize models from the model garden on [Hugging Face](https://huggingface.co/Ambarella/models), deploy inference pipelines, measure performance, access remote boards, and debug multi-skill workflows.<br>
Refer to the `SKILL.md` file in each skill under `skills/` for detailed instructions.

## Pre-Conditions

These skills have been tested under the following environment.  Other hardware, sensors, or SDK versions may work but are not guaranteed.

### Hardware

| Item | Tested Configuration |
|------|----------------------|
| Board | Ambarella DevKit |
| Camera | os08a10_mipi_brg connected to VIN0-A |

### Software

| Tag | Cooper Foundry |
|-----|----------------|
| v1.0 | 2.3 (Lychee operating system (OS) Cooper SDK 2.5.4) |

## Install

Install the agent and skills on the host machine (for example, a development PC or Cooper board running Hermes).

1. (Optional) Install skill dependencies.

    Only **ambarella-model-garden** requires extra Python packages. The **cooper-pipeline** requires `python3` and PyYAML.  The scaffold nodes install their own `requirements.txt` during the pipeline build.

    ```bash
    pip install -r skills/ambarella-model-garden/requirements.txt
    pip install pyyaml
    ```

2. Configure the agent.

    Follow the steps below to configure the agent.  For Hermes, set `external_dirs` in `~/.hermes/config.yaml` to this repository's `skills/` directory (recommended, refer to the **Install These Skills** section below).  Alternatively, copy each subfolder under `skills/` into `~/.hermes/skills/<skill-name>/` (one folder per skill, each containing `SKILL.md`).

    - Hermes (example)

        **Official Install**

        ```bash
        curl -fsSL https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh | bash
        hermes setup          # Optional setup again
        hermes doctor          # Optional health check
        ```

        Reference links:

        - [Hermes Agent documentation](https://hermes-agent.nousresearch.com/docs/)
        - [GitHub — NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent)

        **Cooper Setup Choices**

        | Prompt | Choice |
        |--------|--------|
        | How would you like to set up Hermes? | **Full setup**, configure every provider, tool and option by the user (bring the user's own keys) |
        | Select provider | **Custom endpoint** (enter the URL manually) |
        | API base URL | The user's OpenAI-compatible endpoint (e.g. `https://api.example.com/v1`) |
        | API key | The user's (optional if the endpoint does not require one) |
        | Select terminal backend | **Local**, run directly on this machine (default) |
        | … | Configure other options as needed |

        **Install These Skills**

        In `~/.hermes/config.yaml`, set `external_dirs` inside the existing `skills:` block
        (Do not add a second top-level `skills:`, YAML keeps the last one only, which clears the user's path):

        ```yaml
        skills:
          external_dirs:
            - /absolute/path/to/cooper-runtime-skills/skills
        ```

        Reload (`/reload-skills` or restart the command-line interface (CLI)), then verify:

        ```bash
        hermes skills list
        ```

        > **Note:** Do not symlink this repository or individual skills into `~/.hermes/skills/`.  Hermes trusts `SKILL.md` only if its resolved path stays under `~/.hermes/skills/` or `external_dirs`; symlinks that point outside those directories trigger *outside the trusted skills directory* warnings and can break `skill_manage`.  Use the `external_dirs` above or copy each skill under `~/.hermes/skills/<skill-name>/`.

## Skills Overview

| Skill | Purpose | Runs on |
|-------|---------|---------|
| [ambarella-model-garden](skills/ambarella-model-garden/SKILL.md) | Query, synchronize, and benchmark `.bin` models from the model garden | Cooper device for synchronization; host for queries |
| [cooper-expert-guide](skills/cooper-expert-guide/SKILL.md) | Living knowledge base of verified pitfalls and fixes | Reference (read before multi-skill workflows) |
| [cooper-peripheral](skills/cooper-peripheral/SKILL.md) | Connected cameras video source (VSRC) / video input (VIN), sensor status, and streaming readiness | Cooper device |
| [cooper-performance](skills/cooper-performance/SKILL.md) | Live central processing unit (CPU), load, DRAM, bandwidth, and computer vision (CV) memory; per-process and pipeline metrics | Cooper device |
| [cooper-pipeline](skills/cooper-pipeline/SKILL.md) | Deploy and run distributed Cooper REST pipelines from built-in recipes | Cooper device |
| [cooper-remote-device](skills/cooper-remote-device/SKILL.md) | Secure shell (SSH) / remote sync (rsync or tar/scp fallback) bridge to run any device skill on a remote board | Agent host |
| [cooper-sdk](skills/cooper-sdk/SKILL.md) | Installed SDK libraries, tools, and `test_*` demos | Cooper device |
| [cooper-system](skills/cooper-system/SKILL.md) | Hardware specifications: CPU / DRAM / vector processor (VP) / network, and `AMBARELLA_ARCH` resolution | Cooper device |
| [cooper-video-stream](skills/cooper-video-stream/SKILL.md) | Start / stop / query fixed dual-stream real-time streaming protocol (RTSP) (Display 1920×1080 + Inference 720×480) | Cooper device |

With lightweight agent models (for example, ~30B), **cooper-pipeline** has only been validated using completed recipes from `list_recipes.sh`: `yolox`, `yolox_rtmpose`, `rtmdet`, and `rtmdet_rtmpose`.  Do not generate or edit the node source from scratch under those models.

### Skill Workflow (Prerequisites)

The table below shows the recommended **call order** between skills.  These are runtime prerequisites and are not package or build dependencies.

| Run This Skill | Check or Run First |
|----------------|-------------------|
| ambarella-model-garden | cooper-system (synchronized on the Cooper device) |
| cooper-performance | cooper-system, pipeline loading / bandwidth also needs cooper-pipeline |
| cooper-peripheral | cooper-system, cooper-sdk |
| cooper-pipeline | cooper-system, ambarella-model-garden, cooper-video-stream (live only) |
| cooper-video-stream | cooper-system, cooper-sdk |
| cooper-performance / cooper-peripheral / cooper-pipeline / cooper-video-stream | cooper-remote-device when not on-device or when the user names another board |
| Device or machine learning (ML) workflows (debugging) | cooper-expert-guide (read the index before retrying) |

```
cooper-system ──┬──► cooper-peripheral
cooper-sdk ─────┤
                ├──► cooper-video-stream ──┐
cooper-system ──┼──► ambarella-model-garden ┼──► cooper-pipeline
                │                           │
cooper-system - - - - - - - - - - - - - - -┘  (cooper-performance; optional metrics)
cooper-remote-device - - - - - - - - - - - -  (off-board / remote board)
cooper-expert-guide  - - - - - - - - - - - - -  (multi-skill debug; optional read)
```

If the `cooper-system` reports that the agent host is already on-device, the device skills run locally.  Otherwise, the agent follows **cooper-remote-device** first when the user names another board.

## Prompt Examples

The prompts below are examples.  The agent follows each skill's `SKILL.md` before replying.

### ambarella-model-garden

| Feature | Example Prompt | Expected Outcome |
|---------|----------------|------------------|
| Query | Is RTMPose downloaded for this chip name? | Yes or no; synchronized model filename is shown when present |
| Synchronization | Download YOLOX for this board and run benchmarks. | Model files are downloaded and benchmarking is completed with throughput summary |
| Input / output (IO) schema | What are the IO shapes for this model? | IO tensor names, shapes, and data types are shown |

Output files include `query_result.json`, `sync_result.json`, `local.json`, and `remote.json` under the skill output directory (path persisted in `.output_dir` at the skill root; default `$HOME/model_garden_models`).

### cooper-expert-guide

| Feature | Example Prompt | Expected Outcome |
|---------|----------------|------------------|
| Before debug | The pipeline failed, any known fixes? | Matching pitfalls from the expert guide index cited before retrying |
| After fix | We fixed hold_data errors by … please record this. | Verified entry added or updated in the expert guide index |

### cooper-peripheral

| Feature | Example Prompt | Expected Outcome |
|---------|----------------|------------------|
| List sensors | What sensor is connected to this device? | Sensor name, VIN / VSRC topology, and streaming status per port |
| Readiness | Is the camera initialized? | Sensor readiness in plain language (for example, detected but not streaming) |

The output is written to `/tmp/vsrc-info-<UTC+8 timestamp>.json`.

### cooper-performance

| Feature | Example Prompt | Expected Outcome |
|---------|----------------|------------------|
| Snapshot | Cooper device performance — how is the device doing? | CPU usage, load averages, DRAM, bandwidth, and CV memory |
| CPU / memory | What is the CPU usage and memory usage on this device? | CPU usage % and DRAM used versus total |
| System load | What is the system load on this device? | 1 / 5 / 15-minute load averages (for example, 0.45 / 0.38 / 0.30) |
| Bandwidth | What is the VP DRAM bandwidth usage? | VP and overall DRAM bandwidth and usage % |
| Process | What is the performance of the running `test_nnctrl` process on this Cooper device? | That process's CPU %, memory used, and neural vector processor (NVP) / CV usage |
| Pipeline | Measure loading and bandwidth while running the YOLOX pipeline. | Summary of baseline versus under-load CPU, memory, NVP loading, and VP bandwidth while the pipeline runs |

### cooper-pipeline

| Feature | Example Prompt | Expected Outcome |
|---------|----------------|------------------|
| Live YOLOX | Run the YOLOX pipeline on this device. | Live YOLOX inference with MJPEG viewer URL for overlay preview |
| Multi-stage | Run the YOLOX RTMPose pipeline on this device. | Detection and pose overlay on the MJPEG viewer |
| List / status | What pipeline recipes are available? | Available recipe IDs or status of running pipeline sessions |

### cooper-remote-device

| Feature | Example Prompt | Expected Outcome |
|---------|----------------|------------------|
| Remote run | Run cooper-peripheral on board `192.168.1.10`. | Sensor and readiness results from the remote board |
| SSH setup | Connect to my Cooper board at `10.0.0.5`. | Passwordless SSH key access configured and confirmed |

### cooper-sdk

| Feature | Example Prompt | Expected Outcome |
|---------|----------------|------------------|
| Full inventory | What is installed in the Cooper SDK? | Installed libraries, tools, and `test_*` demos as a table or bullets |
| Libraries | What libraries are installed in the Cooper SDK? | Shared library names and versions |
| Demos | What demos are accessible in Cooper SDK? | `test_*` demo binaries available on the device |
| Tools | What tools are in the Cooper SDK? | User-space Cooper SDK tools (non-demo binaries) |
| Binary check | Is test_encode available on Cooper device? | Whether `test_encode` is installed and executable (yes / no) |

### cooper-system

| Feature | Example Prompt | Expected Outcome |
|---------|----------------|------------------|
| Full report | What are the full system specs on this device? | CPU, DRAM, disk, VP, network, OS, and Cooper SDK version in readable form |
| Device specs | What are the device specs on this Cooper board? | Same summary, or the sections the user names |
| VP status | What is the VP / Cavalry status on this device? | Cavalry memory usage and per-device VP rows |
| OS / SDK | What OS and SDK versions are on this device? | OS name / version and Cooper SDK release |
| Network | What is the network info on this board? | Up interfaces with link speed and IP addresses |
| System on chip (SoC) / arch | What is the AMBARELLA_ARCH on this board? | SoC name (for example, N1, N1-655, and CV72) and board support package (BSP) (evaluation kit (EVK)) name |
| DRAM (total) | How much DRAM does this device have? | Total physical DRAM size, theory bandwidth, and DDR frequency |

### cooper-video-stream

| Feature | Example Prompt | Expected Outcome |
|---------|----------------|------------------|
| Start | Start a stream on this device. | Agent confirms Display / Inference streaming and localhost RTSP URLs; hints remote preview as `rtsp://<IP>:554/stream1` / `stream2`, or reports the stream was already active |
| Start (sensor) | Start a stream on this device with sensor os08a10_mipi_brg. | Same as Start; agent passes `--sensor os08a10_mipi_brg` (sensor module name only) |
| Status | What is the stream status on this device? | Display (Stream A) and Inference (Stream B) streaming yes / no; resolution only when active |
| Stop | Stop the stream preview on this device. | Stop the stream or stream already inactive |

Users can open the RTSP preview URL in the VideoLAN Client (VLC) player after a successful start.

## Disclaimer

These skills are intended for use with an **AI agent** that can run commands and modify files on the host system or Cooper device. Unchecked agent actions may result in data loss, configuration changes, or disruption of running services.  Users should review proposed commands prior to approval and maintain appropriate backups and version control on systems where the agent has write access.

Skill behavior was validated under Hermes with the Gemma 4 26B A4B IT model. Results are not guaranteed with other agents or models, and may also change when agent settings differ (for example, memory / context configuration).

This software is provided “AS IS” without warranty.  The authors and contributors shall not be liable for any damages arising from its use.  Users assume all risks.

## License

This repository and all skills in it are licensed under the [Apache License, Version 2.0](LICENSE).

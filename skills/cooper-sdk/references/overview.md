# Overview

The Cooper Pro includes a high-performance and power-efficient N1-655 SoC, which provides the following features:

- AI acceleration CVflow® engines
- Image signal processor (ISP)
- Stream coder / decoder (codec)
- Graphics processing unit (GPU) for the user interface (UI) display
- Rich peripheral interfaces

## Hardware

The following table includes details of all Cooper Pro components.

| Item | Specifications | Size / Channel Number |
|------|----------------|----------------------|
| Boot mode | eMMC + SSD | |
| Boot device | eMMC 0IM20F | 64 GB |
| Boot device | SSD | 500 GB |
| Video input (VIN) | MAX96712 | x1 (Mini-Fakra x4 in) |
| VOUT | Bridged mobile industry processor interface (MIPI) DSI® to HDMI VOUT | x1 |
| Network | Native RGMII giga-Ethernet (RTL8211F) | x2 |
| Network | Peripheral component interconnect express (PCIe) AQC113 10G NIC (M.2 add-on card) | x1 |
| Network | WiFi + Bluetooth (BT) module (AW-XM612) | x1 |
| External storage | Push-push microSD socket | x1 |
| External storage | 500 GB solid state drive (SSD) (M.2 add-on card) | x1 |
| Audio | Native microphone | x1 |
| Audio | Native loudspeaker | x1 |
| USB | Native USB 3.2 Gen 2 Type-C host | x1 |
| USB | USB hub to USB Type-A host | x3 |
| USB | Native USB 2.0 Type-C device only for AmbaUSB and 4x universal asynchronous receiver / transmitter (UART) | x1 |
| Power | DC 2.5-mm jack | x1 |
| Button | Power button (press to power on, press and hold for 2.5 s to power off) | x1 |
| Button | Hardware reset button | x1 |
| Button | Force USB button | x1 |
| Microcontroller unit (MCU) | EFM8LB11F32E | x1 |

**More details, refer to cooper_doc/cooper_n1_655/cooper/d9/dfb/coop_cooper_pro_page.html#cooper_pro_hw**

## System

This section provides a complete system introduction for the Cooper Pro DK.
The Cooper Pro is preloaded with a full-featured desktop system (Lychee),
which includes the features below:

- Lychee desktop system with standard Linux kernel on Cluster0 (derived from Fedora)
- Pure standard Linux kernel on Cluster1 (Limited functionality)
- Common camera drivers
- Ambarella features
  - IDSP image processing application programming interfaces (APIs) and unit tests (valid in Cluster0 only)
  - VDSP encoder APIs and unit tests (valid in Cluster0 only)
  - CVflow AI acceleration APIs and unit tests (valid in all clusters)
  - Software decoder unit tests (valid in all clusters)
  - CooperHome web server (provides statistics for Cluster0 only; statistics for other clusters will be available in a future version)
- Additional components
  - Secure shell (SSH) / real-time streaming protocol (RTSP) server
  - Public frameworks, such as Robot Operating System 2 (ROS 2™). Note that ROS is a trademark of Open Robotics.
  - And More

**More details, refer to cooper_doc/cooper_n1_655/cooper/d9/dfb/coop_cooper_pro_page.html#cooper_pro_sys**

## CVFlow

The Cavalry device driver (V3) is for multiple chip families, including CV7x and N1 families. The neural vector processor (NVP) includes a set of Linux device drivers that encapsulate the lower-level complexities of the NVP functionalities.

The drivers conform to the standard Linux driver model, exposing a series of APIs that can be invoked by IOCTL() system calls.

These APIs are used by applications to configure and control the NVP in detail. Prototypes for the APIs and structures can be found in cavalry_ioctl.h in each SDK package.

If there are any conflicts between the header files and this document, users should refer to the source code for the latest information.

**More details, refer to cooper_doc/cooper_n1_655/cvflow/d2/dc8/cv_driver_cavalry_page.html**

## Image

The Ambarella Cooper family systems on chip (SoCs) implemented as a SoC architecture, supports a variety of digital signal processor (DSP) core functionalities ideal for multi-VIN camera application.

This document provides an introduction and guidance on each of the supported DSP feature, as well as unit test examples to run or experience these features. The feature sets include the video input and output control unit, image processing pipeline, H.265 / H.264 / Motion-JPEG codec, stream overlay, privacy mask insertion, digital pan / tilt / zoom, and more.

**More details, refer to cooper_doc/cooper_n1_655/video/d9/d14/video_ov_page.html**

## Agent output rules

| Visit | When | Show to user |
|-------|------|--------------|
| **First visit** | Skill triggered; no cooper-sdk task completed yet in this session | Overview summary (Hardware, System, CVFlow, Image) + all **More details** doc references below + numbered next-step prompts |
| **Subsequent visit** | Returning after a task reference completes | Numbered next-step prompts only — do **not** repeat summary or **More details** references |

## Available unit tests — choose your next step

On **first visit**, present this table after the overview summary and **More details** references. On **subsequent visit**, present **only** this table.

| # | Topic | Example prompts |
|---|-------|-----------------|
| 1 | SDK inventory — list shared libraries, tools, and demos | "What SDK libraries and demos are installed?" · "Is `test_nnctrl` available in cooper sdk?" · "What version is libnnctrl?" |
| 2 | AI inference on CVflow (`test_nnctrl`) — inputs/outputs, multi-net scheduling | "How do I run a network with test_nnctrl?" · "How do I run multiple networks in parallel?" · "Show IO tensor info for a network bin" |
| 3 | Camera / ISP capture (`test_yuvcap`) — YUV, ME, raw, motion from canvas or VIN | "How to capture one YUV frame from canvas" · "How to capture raw or ME1 data" · "How do I set NV12 YUV format?" |
| 4 | Cavalry memory (`test_cavalry_mem`) — allocate, free, query, benchmark | "How much Cavalry memory is free?" · "How do I allocate memory with test_cavalry_mem?" · "Query IDSP cmd queue physical address" |
| 5 | NVP utilization (`cavalry_top`) — interactive or batch snapshot | "How do I check NVP utilization?" · "How much VP does this process use?" · "What are the cavalry_top sampling options?" |

**Agent routing** — open exactly one task reference (not this file):

| # | Reference |
|---|-----------|
| 1 | [run.sh.md](run.sh.md) |
| 2 | [test_nnctrl.md](test_nnctrl.md) |
| 3 | [test_yuvcap.md](test_yuvcap.md) |
| 4 | [test_cavalry_mem.md](test_cavalry_mem.md) |
| 5 | [cavalry_top.md](cavalry_top.md) |

When a task reference finishes, **return here** (**subsequent visit**) and show **only** the numbered options — not the overview summary or **More details** references.


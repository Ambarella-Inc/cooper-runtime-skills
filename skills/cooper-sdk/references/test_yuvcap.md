# test_yuvcap application

The `test_yuvcap` application captures YUV, ME, raw, motion, and related buffer data from IAV canvas or VIN sources. Output can be saved to files locally or streamed to a PC over TCP/USB.

## Source options

| Short | Long | Description | Default |
|-------|------|-------------|---------|
| `-c` | `--channel` | Source channel id | `0` |
| `-i` | `--vinc` | VIN id (raw capture only), `0`–`13` | `0` |
| `-b` | `--buffer` | Canvas buffer id | — |
| `-g` | `--canvas-group-map` | Group canvas buffer map, `0`–`FFFFF` | — |

## Capture type options

Select one capture mode per invocation (unless noted).

| Short | Long | Description |
|-------|------|-------------|
| `-Y` | `--yuv` | Capture YUV data from source buffer |
| `-m` | `--me1` | Capture ME1 data from source buffer |
| `-M` | `--me0` | Capture ME0 data from source buffer |
| `-R` | `--raw` | Capture raw data |
| `-S` | `--raw-slice` | Capture raw slice data |
| `-P` | `--pyramids` | Capture YUV for multiple pyramids, range `m~n` |
| `-L` | `--y12` | Capture 12-bit luma image data |
| `-V` | `--vc-raw` | Capture MIPI VC raw data |
| | `--decoder` | Capture decoded YUV data, `0`–`7`; default `0` |
| | `--motion` | Capture IDSP motion data |
| | `--hdr-md-motion` | Capture HDR MD NN motion data |
| | `--canvas-motion` | Capture canvas motion data |
| | `--c2y-raw` | Capture channel C2Y raw data |
| | `--vin-mipi-data` | Capture VIN MIPI data |

### Raw capture options

| Short | Long | Description | Default |
|-------|------|-------------|---------|
| `-E` | `--raw-ce` | Capture raw contrast-enhance image data, `0` or `1` | `0` |
| `-q` | `--query-extra-raw` | Query extra raw info flag | — |

## Output options

| Short | Long | Description | Default |
|-------|------|-------------|---------|
| `-f` | `--filename` | Output filename (e.g. `?.yuv`) | — |
| `-F` | `--format` | YUV data format (see [YUV formats](#yuv-formats)) | `0` (IYUV) |
| `-r` | `--frames` | Frame count; `0` = continuous. For raw slice, means slice count | — |
| `-d` | `--delay-frame-cap-data` | Delay 1 frame — capture previous frame, discard current. Effective frame count is half of `-r` | off |
| | `--save-file-per-frame` | Save one file per frame | off |
| | `--me-without-uv` | Save ME data without UV field | off |

## Transport options

| Short | Long | Description |
|-------|------|-------------|
| `-t` | `--tcp` | Send data to PC over TCP |
| `-u` | `--usb` | Send data to PC over USB |
| `-D` | `--direct-io` | Use direct I/O to write data to disk |

## Runtime / debug options

| Short | Long | Description | Default |
|-------|------|-------------|---------|
| `-B` | `--non-block` | Read method: `0` block, `1` non-block | `0` (block) |
| `-v` | `--verbose` | Print more messages | off |
| | `--info-only` | Print buffer information only; do not save files | off |
| `-a` | `--dma-buf` | Query canvas buffer through dma-buf fd | off |
| `-s` | `--shared-mem` | Memory pool: `0` private, `1` IAV shared memory | `0` |
| `-C` | `--crc-check` | CRC32 check on output data | off |

## YUV formats

### Encode buffer (YUV420) — `-F` values `0`–`2`, `6`

| Value | Name | Layout |
|-------|------|--------|
| `0` | IYUV (I420) | Planar Y, then U, then V |
| `1` | YV12 | Planar Y, then V, then U |
| `2` | NV12 | Planar Y, then interleaved UV |
| `6` | YUV444 | — |

```
IYUV:  YYYYYYYY…  UUUU…  VVVV…
YV12:  YYYYYYYY…  VVVV…  UUUU…
NV12:  YYYYYYYY…  UVUVUV…
```

### Preview buffer (YUV422) — `-F` values `3`–`5`

| Value | Name | Layout |
|-------|------|--------|
| `3` | YU16 | Planar Y, then U, then V |
| `4` | YV16 | Planar Y, then V, then U |
| `5` | NV16 | Planar Y, then interleaved UV |

```
YU16:  YYYYYYYY…  UUUUUU…  VVVVVV…
YV16:  YYYYYYYY…  VVVVVV…  UUUUUU…
NV16:  YYYYYYYY…  UVUVUV…
```

## Examples

**1. Single preview frame, IYUV format**

```bash
test_yuvcap -b 1 -Y -f 1.yuv -F 0 -r 1 --tcp
```

**2. 30 frames of YUV data, YV12 format**

```bash
test_yuvcap -b 1 -Y -f 1.yuv -F 1 -r 30 --tcp
```

**3. Continuous YV12 capture with 1-frame delay**

```bash
test_yuvcap -b 1 -Y -f 1.yuv -F 1 -r 0 --tcp -d
```

**4. PBG data from Main buffer**

```bash
test_yuvcap -p -Y -f pbg.yuv --tcp
```

**5. 30 frames of ME1 data**

```bash
test_yuvcap -b 0 -m -b 1 -m -f 2.me1 -r 30 --tcp
```

**6. Continuous ME1 capture**

```bash
test_yuvcap -b 0 -m -b 1 -m -f 2.me1 -r 0 --tcp
```

**7. Raw data from RGB sensor on vinc0**

```bash
test_yuvcap -i 0 -R -f cap_raw --tcp
```

**8. Raw slice data from RGB sensor on vinc0**

```bash
test_yuvcap -i 0 -S -f cap_raw_slice --tcp
```

**9. Raw + contrast-enhance raw from vinc0**

```bash
test_yuvcap -i 0 -R -E 1 -f cap_raw --tcp
```

**10. 30 frames of YUV data, NV16 format**

```bash
test_yuvcap -b 2 -Y -f 1.yuv -F 5 -r 30 --tcp
```

**11. 5 frames from 4 pyramids on channel 0, NV12 format**

```bash
test_yuvcap -c 0 -P 0~3 -f cap_pyramid -r 5 --tcp
```

**12. Single Y12 luma frame from C2Y on channel 0**

```bash
test_yuvcap -c 0 -L -f y12_test -r 1 --tcp
```

**13. Single IDSP motion data from channel 0**

```bash
test_yuvcap -c 0 --motion -f mo_test -r 1 --tcp
```

**14. Single HDR MD NN motion data from channel 0**

```bash
test_yuvcap -c 0 --hdr-md-motion -f hdr_md_mo_test -r 1 --tcp
```

**15. Single canvas motion data from canvas 0**

```bash
test_yuvcap -b 0 --canvas-motion -f canvas_mo_test -r 1 --tcp
```

**16. Single C2Y raw frame from channel 0**

```bash
test_yuvcap -c 0 --c2y-raw -f c2y-raw-test -r 1 --tcp
```

## When done — return to overview

After the user's request is fulfilled (command executed, output explained, or they confirm success):

1. Read [overview.md](overview.md) (**subsequent visit**).
2. Present **only** the numbered next-step prompts — do **not** repeat the overview summary or **More details** doc references.
3. Wait for the user to choose the next Cooper SDK task.

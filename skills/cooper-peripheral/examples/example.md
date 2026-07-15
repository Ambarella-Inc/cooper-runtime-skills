# Cooper Peripheral — Examples

Concrete usage examples for cooper-peripheral.

## List connected cameras

**Prerequisite:** cooper-system (env) + cooper-sdk (`test_encode`) confirmed; then:

```bash
python3 scripts/show_vsrc_info.py
```

Expected stdout: `Wrote /tmp/vsrc-info-<timestamp>.json`

→ User-facing: "VIN Controller[0] vsrc[0]: os08a10, active, not streaming."

## Sensor active but not streaming

After probe with `probe_status` `ok` and `initialization.readiness` `sensor_active_not_streaming`:

→ "Sensor os08a10 detected on VIN Controller[0] but not streaming yet. Ask to initialize or start streaming when ready."

Do **not** run `modprobe`, `test_aaa_service`, or `test_encode` bring-up from this skill.

## No sensor detected

`probe_status` is `ok`, `initialization.readiness` is `no_sensor_detected`:

→ "No camera detected on VIN controllers. Check wiring, power, and sensor driver."

## Probe failed — binary missing

`probe_status` is `binary_missing`:

```bash
python3 scripts/show_vsrc_info.py --test-encode /path/to/test_encode
```

→ Tell user to install Ambarella SDK or pass `--test-encode`. Do **not** report "no camera detected."

## Probe failed — command error

`probe_status` is `command_failed`:

→ Quote `exit_code`, `error`, and relevant lines from `raw_output`. Do not treat as `no_sensor_detected`.

## Called by another skill

```bash
python3 scripts/show_vsrc_info.py
```

→ Return only `/tmp/vsrc-info-<timestamp>.json` (from `Wrote <path>`). Parent skill reads `probe_status`, `vsrc_information`, and `initialization` — no user-facing prose.

## Cooper SDK not loaded

`AMBARELLA_ARCH` unset — compatibility check fails:

→ Stop. Tell user to source the Cooper SDK env script on the target device, then retry. Do not run the probe.

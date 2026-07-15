# Display node scaffold

Python MJPEG preview: inference JSON + aligned JPEG → OSD → Bottle `/mjpeg`.

**Multi-network pipelines:** deploy one instance per inference stage (different manifest `id`,
port, `--node-id`, and `--upstream-inference-url`). See [nodes/display.md](../../references/nodes/display.md).

## Setup

```bash
pip install -r requirements.txt
```

## Run (dev)

```bash
python3 main.py \
  --listen-port 9002 \
  --upstream-images-url http://127.0.0.1:9000 \
  --upstream-inference-url http://127.0.0.1:9001
```

## Deploy flags (runtime-injected)

| Flag | Purpose |
|------|---------|
| `--listen-port` | HTTP port (9000–9999) |
| `--upstream-images-url` | Image publisher base URL |
| `--upstream-inference-url` | Paired inference node base URL (this stage only) |
| `--node-id` | Health JSON `node_id` (default `viewer`) |

## Verify

```bash
curl -s http://127.0.0.1:9002/health
# Browser: http://127.0.0.1:9002/mjpeg
```

## Process identity (manual)

Process title **`cooper-pipeline:{node_id}`** (default `cooper-pipeline:viewer`);
pidfile **`/tmp/cooper-pipeline-{node_id}.pid`**.

```bash
pgrep -a -f 'cooper-pipeline:viewer'
cat /tmp/cooper-pipeline-viewer.pid
kill "$(cat /tmp/cooper-pipeline-viewer.pid)"
```

See [nodes/display.md](../../references/nodes/display.md).

# Image publisher node

RTSP → N-frame JPEG ring buffer → Bottle REST ([openapi.yaml](../../references/openapi.yaml)).

## Setup

```bash
pip install -r requirements.txt
```

## Run (dev)

```bash
python3 main.py \
  --rtsp-url rtsp://127.0.0.1:554/stream0 \
  --listen-port 9000 \
  --buffer-frames 30
```

## Deploy flags (runtime-injected)

| Flag | Purpose |
|------|---------|
| `--rtsp-url` | RTSP source |
| `--listen-port` | HTTP server port (9000–9999) |
| `--buffer-frames` | Published-frame ring buffer size (default 10) |
| `--publish-every-n` | Publish 1 frame per N captured RTSP frames (default 3) |
| `--node-id` | Health JSON `node_id` (default `image_pub`) |

## Verify

```bash
curl -s http://127.0.0.1:9000/health
curl -sI http://127.0.0.1:9000/ | grep -i content-type
curl -sI http://127.0.0.1:9000/images/latest | grep X-Timestamp-Ms
curl -sI "http://127.0.0.1:9000/images/by_timestamp?ts_ms=1234567890"
```

## Process identity (manual)

Process title **`cooper-pipeline:{node_id}`** (default `cooper-pipeline:image_pub`);
pidfile **`/tmp/cooper-pipeline-{node_id}.pid`**.

```bash
pgrep -a -f 'cooper-pipeline:image_pub'
cat /tmp/cooper-pipeline-image_pub.pid
kill "$(cat /tmp/cooper-pipeline-image_pub.pid)"
```

See [nodes/image_publisher.md](../../references/nodes/image_publisher.md).

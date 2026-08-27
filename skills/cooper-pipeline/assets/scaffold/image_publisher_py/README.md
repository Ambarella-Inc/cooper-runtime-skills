# Image publisher node (Python)

RTSP → N-frame JPEG ring buffer → Bottle REST (see skill `references/openapi.yaml`).

Threaded WSGI server so concurrent clients (especially long-poll) do not block each other;
JPEG payloads are immutable `bytes` shared by reference across responses.

## Setup

```bash
pip install -r requirements.txt
```

## Run (dev)

```bash
python3 main.py \
  --rtsp-url rtsp://127.0.0.1:554/stream2 \
  --listen-port 9000 \
  --buffer-frames 10
```

## Deploy flags (runtime-injected)

| Flag | Purpose |
|------|---------|
| `--rtsp-url` | RTSP source |
| `--listen-port` | HTTP server port (9000–9999) |
| `--buffer-frames` | Published-frame ring buffer size (default 10) |
| `--publish-every-n` | Publish 1 frame per N captured RTSP frames (default 1) |
| `--node-id` | Health JSON `node_id` (default `image_pub`) |

## Verify

```bash
curl -s http://127.0.0.1:9000/health
curl -sI http://127.0.0.1:9000/ | grep -i content-type
curl -sI "http://127.0.0.1:9000/images/latest?since_seq=0" | grep -E 'X-Timestamp-Ms|X-Publish-Seq'
curl -sI "http://127.0.0.1:9000/images/by_timestamp?ts_ms=1234567890"
```

## Process identity (pidfile + process title)

On start this node sets process title **`cooper-pipeline:{node_id}`** (default
`cooper-pipeline:image_pub`) and writes **`/tmp/cooper-pipeline-{node_id}.pid`**.

```bash
pgrep -a -f 'cooper-pipeline:image_pub'
cat /tmp/cooper-pipeline-image_pub.pid
curl -s http://127.0.0.1:9000/health
kill "$(cat /tmp/cooper-pipeline-image_pub.pid)"
# Or (no deploy session required):
/path/to/cooper-pipeline/scripts/stop_pipeline.sh --node-id image_pub
```

Runtime **cooper-pipeline** also lists/stops nodes via
`status_pipeline.sh` / `stop_pipeline.sh`.

# RTMPose inference_next node

C++ REST node: polls upstream YOLOX `/inference/latest` and aligned JPEG, runs RTMPose on
person detections, serves enriched `/inference/latest` JSON (keypoints + skeleton lines).

## Dependencies

- Cooper EazyAI stack (`libamba-eazyai-$AMBARELLA_ARCH`, utils)
- cpp-httplib (bundled under `third_party/cpp-httplib/`)
- Model Garden RTMPose `.bin`
- Upstream **image_publisher** and **inference_first** (e.g. YOLOX) nodes

## Build

```bash
export AMBARELLA_ARCH=n1_655   # from cooper-system
mkdir -p build && cd build
cmake .. -DCMAKE_INSTALL_PREFIX=../install
make -j"$(nproc)" && make install
```

Or from a deploy workspace via [cooper-pipeline](../../cooper-pipeline/SKILL.md):

```bash
COOPER_PIPELINE=/path/to/cooper-pipeline
"${COOPER_PIPELINE}/scripts/build.sh" --node-dir "$(pwd)"
```

Binary: `install/bin/rtmpose_infer`

## Run (YOLOX → RTMPose chain)

Typical ports: image_pub `:9000`, yolox `:9001`, rtmpose `:9002`, viewer_yolox `:9003`,
viewer_rtmpose `:9004`.

```bash
MODEL=/home/lychee/model_garden_models/RTMPose/n1-655_rtmpose_m_amba_optimized.bin

./install/bin/rtmpose_infer \
  --listen-port 9002 \
  --upstream-images-url http://127.0.0.1:9000 \
  --upstream-inference-url http://127.0.0.1:9001 \
  --model-path "${MODEL}" \
  --rtmpose-threshold 0.5 \
  --node-id rtmpose
```

Pair **viewer_rtmpose** with this node (`--upstream-inference-url http://127.0.0.1:9002`).
Use **viewer_yolox** for the upstream detector (`--upstream-inference-url http://127.0.0.1:9001`).
Deploy as recipe `yolox_rtmpose` or `rtmdet_rtmpose` (two display nodes).

## Verify

```bash
curl -sI http://127.0.0.1:9002/ | grep -i content-type
curl -s http://127.0.0.1:9002/health
curl -s http://127.0.0.1:9002/inference/latest | head -c 800
```

Person detections include `point_2d_array` and `line_2d_array` (normalized [0,1]).
`/inference/latest` returns `503` until the first frame is processed.

## Process identity (pidfile + process title)

On start this node sets Linux comm name **`coop:{node_id}`** (default `coop:rtmpose`, 15-char
limit) and writes **`/tmp/cooper-pipeline-{node_id}.pid`**.

```bash
pgrep -a rtmpose_infer
ps -p "$(cat /tmp/cooper-pipeline-rtmpose.pid)" -o pid,comm,args

cat /tmp/cooper-pipeline-rtmpose.pid
curl -s http://127.0.0.1:9002/health

kill "$(cat /tmp/cooper-pipeline-rtmpose.pid)"
# Or:
/path/to/cooper-pipeline/scripts/stop_pipeline.sh --node-id rtmpose
```

## Manifest handoff snippet

```yaml
- id: rtmpose
  type: inference_next
  node_dir: /abs/cooper_pipelines/demo/rtmpose_infer
  binary: /abs/cooper_pipelines/demo/rtmpose_infer/install/bin/rtmpose_infer
  upstream:
    images: image_pub
    inference: yolox
  config:
    model_path: /abs/model_garden_models/RTMPose/n1-655_rtmpose_m_amba_optimized.bin
    rtmpose_threshold: 0.5
```

Runtime deploy: `deploy_pipeline.sh --workspace-dir WS --pipeline-id ID --recipe yolox_rtmpose`.

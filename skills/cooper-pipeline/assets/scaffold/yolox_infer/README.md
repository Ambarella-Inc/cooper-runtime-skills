# YOLOX inference_first node

C++ REST inference node: polls upstream image publisher JPEG, runs YOLOX on VP, serves
`/inference/latest` JSON per OpenAPI.

## Dependencies

- Cooper EazyAI stack (`libamba-eazyai-$AMBARELLA_ARCH`, utils, postprocess, lua)
- cpp-httplib (bundled under `third_party/cpp-httplib/`)
- Model Garden YOLOX `.bin`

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

Binary: `install/bin/yolox_infer`

## Run (dev, with image publisher on :9000)

```bash
MODEL=/home/lychee/model_garden_models/YOLOX/n1-655_yolox_s_amba_optimized.bin

./install/bin/yolox_infer \
  --listen-port 9001 \
  --upstream-images-url http://127.0.0.1:9000 \
  --model-path "${MODEL}" \
  --lua-file params/yolox.lua \
  --label-file params/label_coco_80.txt \
  --node-id yolox
```

## Verify

```bash
curl -sI http://127.0.0.1:9001/ | grep -i content-type
curl -s http://127.0.0.1:9001/health
curl -s http://127.0.0.1:9001/inference/latest | head -c 500
```

`/inference/latest` returns `503` until the first frame is processed.

## Process identity (pidfile + process title)

On start this node sets Linux comm name **`coop:{node_id}`** (default `coop:yolox`, 15-char
limit) and writes **`/tmp/cooper-pipeline-{node_id}.pid`**.

```bash
# comm name (short) or binary name in ps
pgrep -a yolox_infer
ps -p "$(cat /tmp/cooper-pipeline-yolox.pid)" -o pid,comm,args

cat /tmp/cooper-pipeline-yolox.pid
curl -s http://127.0.0.1:9001/health

kill "$(cat /tmp/cooper-pipeline-yolox.pid)"
# Or:
/path/to/cooper-pipeline/scripts/stop_pipeline.sh --node-id yolox
```

## Manifest handoff snippet

```yaml
- id: yolox
  type: inference_first
  node_dir: /abs/cooper_pipelines/yolox/yolox_infer
  binary: /abs/cooper_pipelines/yolox/yolox_infer/install/bin/yolox_infer
  upstream:
    images: image_pub
  config:
    model_path: /abs/model_garden_models/YOLOX/n1-655_yolox_s_amba_optimized.bin
    lua_path: /abs/cooper_pipelines/yolox/yolox_infer/params/yolox.lua
    label_path: /abs/cooper_pipelines/yolox/yolox_infer/params/label_coco_80.txt
```

Runtime deploy: `deploy_pipeline.sh --workspace-dir WS --pipeline-id ID --recipe RECIPE`.

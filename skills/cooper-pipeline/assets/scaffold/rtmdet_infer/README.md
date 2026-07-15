# RTMDet inference_first node

C++ REST inference node: polls upstream image publisher JPEG, runs RTMDet on VP (multi-scale
outputs + `ea_postp_rtmdet`), serves `/inference/latest` JSON per OpenAPI.

## Dependencies

- Cooper EazyAI stack (`libamba-eazyai-$AMBARELLA_ARCH`, utils, postprocess, lua)
- cpp-httplib (bundled under `third_party/cpp-httplib/`)
- Model Garden RTMDet `.bin` (three output feature maps)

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

Binary: `install/bin/rtmdet_infer`

## Run (dev, with image publisher on :9000)

```bash
MODEL=/home/lychee/model_garden_models/RTMDet/n1-655_rtmdet_s_amba_optimized.bin

./install/bin/rtmdet_infer \
  --listen-port 9001 \
  --upstream-images-url http://127.0.0.1:9000 \
  --model-path "${MODEL}" \
  --lua-file params/rtmdet.lua \
  --label-file params/label_coco_80.txt \
  --node-id rtmdet
```

## Verify

```bash
curl -sI http://127.0.0.1:9001/ | grep -i content-type
curl -s http://127.0.0.1:9001/health
curl -s http://127.0.0.1:9001/inference/latest | head -c 500
```

`/inference/latest` returns `503` until the first frame is processed.

## Process identity (pidfile + process title)

On start this node sets Linux comm name **`coop:{node_id}`** (default `coop:rtmdet`, 15-char
limit) and writes **`/tmp/cooper-pipeline-{node_id}.pid`**.

```bash
pgrep -a rtmdet_infer
ps -p "$(cat /tmp/cooper-pipeline-rtmdet.pid)" -o pid,comm,args

cat /tmp/cooper-pipeline-rtmdet.pid
curl -s http://127.0.0.1:9001/health

kill "$(cat /tmp/cooper-pipeline-rtmdet.pid)"
```

## Manifest handoff snippet

```yaml
- id: rtmdet
  type: inference_first
  node_dir: /abs/cooper_pipelines/rtmdet/rtmdet_infer
  binary: /abs/cooper_pipelines/rtmdet/rtmdet_infer/install/bin/rtmdet_infer
  upstream:
    images: image_pub
  config:
    model_path: /abs/model_garden_models/RTMDet/n1-655_rtmdet_nano_amba_optimized.bin
    lua_path: /abs/cooper_pipelines/rtmdet/rtmdet_infer/params/rtmdet.lua
    label_path: /abs/cooper_pipelines/rtmdet/rtmdet_infer/params/label_coco_80.txt
```

Runtime deploy: `deploy_pipeline.sh --workspace-dir WS --pipeline-id ID --recipe RECIPE`.

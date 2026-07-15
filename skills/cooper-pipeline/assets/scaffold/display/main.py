#!/usr/bin/env python3
"""Display node: inference JSON + aligned JPEG → OSD → MJPEG HTTP."""
from __future__ import annotations

import argparse
import sys
import threading
import time
from collections import deque
from datetime import datetime
from socketserver import ThreadingMixIn
from typing import Any, Deque, Generator, Optional
from wsgiref.simple_server import WSGIServer, make_server

import cv2
import httpx
import numpy as np
from bottle import Bottle, HTTPResponse

from cooper_node_identity import install_node_identity

BOUNDARY = b"--frame"
POLL_INTERVAL_S = 0.05
MJPEG_FPS = 15

# Matches cooper_pipeline/YOLOX bbox_color_for_class() (EA_16_COLORS → OpenCV BGR).
_BBOX_COLOR_WHITE = (255, 255, 255)
_BBOX_COLOR_PALETTE: tuple[tuple[int, int, int], ...] = (
    (0, 255, 0),      # Lime
    (0, 0, 255),      # Red
    (255, 0, 0),      # Blue
    (0, 255, 255),    # Yellow
    (255, 255, 0),    # Aqua
    (255, 0, 255),    # Fuchsia
    (0, 128, 128),    # Olive
    (128, 128, 0),    # Teal
    (0, 0, 128),      # Maroon
    (128, 0, 128),    # Purple
    (128, 0, 0),      # Navy
    (0, 128, 0),      # Green
)

# Skeleton OSD colors (OpenCV BGR).
_SKELETON_LINE_COLOR = (255, 0, 0)    # Blue
_SKELETON_POINT_COLOR = (0, 255, 255)  # Yellow

# Top-left metrics (FPS, CVflow) and top-right timestamp.
_OSD_METRIC_FONT = cv2.FONT_HERSHEY_SIMPLEX
_OSD_METRIC_SCALE = 0.4
_OSD_METRIC_THICKNESS = 1
_OSD_METRIC_MARGIN = 8
_OSD_METRIC_GAP = 4

_VIEWER_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>__NETWORK_NAME__</title>
  <style>
    body { margin: 0; background: #111; color: #ccc; font-family: sans-serif; }
    #status { padding: 8px 12px; font-size: 14px; }
    #status.error { color: #f88; }
    img { display: block; max-width: 100%; height: auto; margin: 0 auto; }
    img.hidden { visibility: hidden; }
  </style>
</head>
<body>
  <div id="status">连接中…</div>
  <img id="stream" class="hidden" alt="MJPEG stream">
  <script>
    const NETWORK_NAME = "__NETWORK_NAME__";
    const img = document.getElementById("stream");
    const status = document.getElementById("status");
    const STALL_MS = 3000;
    const WATCHDOG_MS = 1500;
    const HEALTH_TIMEOUT_MS = 2500;
    let streaming = false;
    let reconnecting = false;
    let lastFrameAt = 0;
    let watchdogTimer = null;

    function setStatus(msg, isError) {
      status.textContent = NETWORK_NAME + " · " + msg;
      status.className = isError ? "error" : "";
    }

    function streamUrl() {
      return "/mjpeg?_=" + Date.now();
    }

    function clearWatchdog() {
      if (watchdogTimer !== null) {
        clearInterval(watchdogTimer);
        watchdogTimer = null;
      }
    }

    function stopStream() {
      clearWatchdog();
      img.removeAttribute("src");
      img.classList.add("hidden");
      streaming = false;
      lastFrameAt = 0;
    }

    async function fetchHealth(timeoutMs) {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), timeoutMs);
      try {
        const r = await fetch("/health", { cache: "no-store", signal: ctrl.signal });
        return r.ok;
      } catch (e) {
        return false;
      } finally {
        clearTimeout(timer);
      }
    }

    function handleDisconnect() {
      if (!streaming || reconnecting) return;
      stopStream();
      reconnectLoop(true);
    }

    function startWatchdog() {
      clearWatchdog();
      watchdogTimer = setInterval(async () => {
        if (!streaming || reconnecting) return;
        const stalled = lastFrameAt > 0 && (Date.now() - lastFrameAt) > STALL_MS;
        if (stalled) {
          handleDisconnect();
          return;
        }
        if (!(await fetchHealth(HEALTH_TIMEOUT_MS))) {
          handleDisconnect();
        }
      }, WATCHDOG_MS);
    }

    function startStream() {
      stopStream();
      img.classList.add("hidden");
      setStatus("连接中…", false);
      img.src = streamUrl();
      streaming = true;
      startWatchdog();
    }

    async function reconnectLoop(fromDisconnect) {
      if (reconnecting) return;
      reconnecting = true;
      stopStream();
      setStatus(fromDisconnect ? "连接已断开，正在重连…" : "等待显示服务…", true);
      while (true) {
        if (await fetchHealth(HEALTH_TIMEOUT_MS)) {
          reconnecting = false;
          startStream();
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, 1500));
      }
    }

    img.addEventListener("load", () => {
      lastFrameAt = Date.now();
      img.classList.remove("hidden");
      if (streaming) {
        setStatus("已连接", false);
      }
    });

    img.addEventListener("error", () => {
      handleDisconnect();
    });

    reconnectLoop();
  </script>
</body>
</html>
"""


def network_display_name(node_id: str) -> str:
    name = node_id.removeprefix("viewer_") if node_id.startswith("viewer_") else node_id
    aliases = {"yolox": "YOLOX", "rtmpose": "RTMPose", "viewer": "Pipeline"}
    return aliases.get(name.lower(), name.replace("_", " ").title())


def viewer_html(node_id: str) -> str:
    title = network_display_name(node_id)
    return _VIEWER_HTML_TEMPLATE.replace("__NETWORK_NAME__", title)


def bbox_color(class_id: int) -> tuple[int, int, int]:
    if class_id < 0:
        return _BBOX_COLOR_WHITE
    return _BBOX_COLOR_PALETTE[class_id % len(_BBOX_COLOR_PALETTE)]


def format_timestamp_ms(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000.0).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def draw_label_box(
    img: np.ndarray,
    text: str,
    x: int,
    y: int,
    *,
    align_right: bool = False,
    scale: float = _OSD_METRIC_SCALE,
    thickness: int = _OSD_METRIC_THICKNESS,
    margin: int = _OSD_METRIC_MARGIN,
) -> None:
    font = _OSD_METRIC_FONT
    (tw, th), baseline = cv2.getTextSize(text, font, scale, thickness)
    h, w = img.shape[:2]
    if align_right:
        x = max(margin, min(x, w - tw - margin))
    else:
        x = max(margin, x)
    y = max(th + margin, min(y, h - margin))
    x1 = x - 4
    y1 = y - th - 4
    x2 = x + tw + 4 if not align_right else x + tw + 4
    y2 = y + baseline + 4
    cv2.rectangle(img, (x1, y1), (min(w - margin, x2), min(h - margin, y2)), (0, 0, 0), -1)
    cv2.putText(img, text, (x, y), font, scale, _BBOX_COLOR_WHITE, thickness, cv2.LINE_AA)


def draw_top_left_metrics(
    img: np.ndarray, fps: float, vp_time_us: Optional[float] = None
) -> None:
    scale = _OSD_METRIC_SCALE
    thickness = _OSD_METRIC_THICKNESS
    margin = _OSD_METRIC_MARGIN
    gap = _OSD_METRIC_GAP

    fps_text = f"FPS: {fps:.1f}"
    (_tw, th), baseline = cv2.getTextSize(fps_text, _OSD_METRIC_FONT, scale, thickness)
    y_baseline = th + margin
    draw_label_box(img, fps_text, margin, y_baseline)

    if vp_time_us is None or vp_time_us <= 0:
        return

    infer_ms = float(vp_time_us) / 1000.0
    infer_text = f"CVflow: {infer_ms:.3f} ms"
    (_tw2, th2), baseline2 = cv2.getTextSize(
        infer_text, _OSD_METRIC_FONT, scale, thickness
    )
    y_baseline2 = y_baseline + baseline + 4 + gap + th2
    draw_label_box(img, infer_text, margin, y_baseline2)


def draw_timestamp(img: np.ndarray, ts_ms: int) -> None:
    if ts_ms <= 0:
        return
    text = format_timestamp_ms(ts_ms)
    scale = _OSD_METRIC_SCALE
    thickness = _OSD_METRIC_THICKNESS
    margin = _OSD_METRIC_MARGIN
    (tw, th), _baseline = cv2.getTextSize(text, _OSD_METRIC_FONT, scale, thickness)
    _h, w = img.shape[:2]
    draw_label_box(img, text, w - tw - margin, th + margin, align_right=True)


def add_stream_overlay(
    jpeg_bytes: bytes, fps: float, vp_time_us: Optional[float] = None
) -> Optional[bytes]:
    arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return None
    draw_top_left_metrics(img, fps, vp_time_us)
    ok, encoded = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    if not ok:
        return None
    return encoded.tobytes()


def draw_overlays(jpeg_bytes: bytes, inference: dict[str, Any]) -> Optional[bytes]:
    arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return None

    h, w = img.shape[:2]
    for det in inference.get("detections") or []:
        box = det.get("bounding_box_2d") or {}
        x1 = int(float(box.get("x1", 0)) * w)
        y1 = int(float(box.get("y1", 0)) * h)
        x2 = int(float(box.get("x2", 0)) * w)
        y2 = int(float(box.get("y2", 0)) * h)
        label = str(det.get("label") or "unknown")
        score = float(det.get("score", 0))
        raw_class_id = det.get("class_id")
        class_id = int(raw_class_id) if raw_class_id is not None else -1
        color = bbox_color(class_id)
        cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
        cv2.putText(
            img,
            f"{label}:{score:.2f}",
            (x1, max(y1 - 4, 0)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            _BBOX_COLOR_WHITE,
            1,
            cv2.LINE_AA,
        )

        for seg in det.get("line_2d_array") or []:
            p1 = seg.get("p1") or {}
            p2 = seg.get("p2") or {}
            cv2.line(
                img,
                (int(float(p1.get("x", 0)) * w), int(float(p1.get("y", 0)) * h)),
                (int(float(p2.get("x", 0)) * w), int(float(p2.get("y", 0)) * h)),
                _SKELETON_LINE_COLOR,
                2,
            )

        for pt in det.get("point_2d_array") or []:
            px = int(float(pt.get("x", 0)) * w)
            py = int(float(pt.get("y", 0)) * h)
            cv2.circle(img, (px, py), 3, _SKELETON_POINT_COLOR, -1)

    ts_ms = int(inference.get("timestamp_ms") or 0)
    draw_timestamp(img, ts_ms)

    ok, encoded = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    if not ok:
        return None
    return encoded.tobytes()


class LatestFrame:
    """Thread-safe latest MJPEG JPEG bytes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jpeg: Optional[bytes] = None
        self._updated_at: Optional[float] = None
        self._vp_time_us: Optional[float] = None

    def set(self, jpeg: bytes, vp_time_us: Optional[float] = None) -> None:
        with self._lock:
            self._jpeg = jpeg
            self._updated_at = time.monotonic()
            self._vp_time_us = vp_time_us

    def snapshot(self) -> tuple[Optional[bytes], Optional[float]]:
        with self._lock:
            return self._jpeg, self._vp_time_us

    def get(self) -> Optional[bytes]:
        with self._lock:
            return self._jpeg

    def vp_time_us(self) -> Optional[float]:
        with self._lock:
            return self._vp_time_us

    def status(self) -> dict[str, Any]:
        with self._lock:
            if self._jpeg is None or self._updated_at is None:
                return {"has_frame": False, "age_ms": None}
            age_ms = int((time.monotonic() - self._updated_at) * 1000)
            return {"has_frame": True, "age_ms": age_ms}


class FpsCounter:
    """Rolling output frame rate over a short window."""

    def __init__(self, window_s: float = 1.0) -> None:
        self._window_s = window_s
        self._lock = threading.Lock()
        self._ticks: Deque[float] = deque()

    def tick(self) -> float:
        now = time.monotonic()
        with self._lock:
            self._ticks.append(now)
            cutoff = now - self._window_s
            while self._ticks and self._ticks[0] < cutoff:
                self._ticks.popleft()
            if len(self._ticks) < 2:
                return 0.0
            span = self._ticks[-1] - self._ticks[0]
            if span <= 0:
                return float(len(self._ticks))
            return (len(self._ticks) - 1) / span


def poll_loop(
    images_url: str,
    inference_url: str,
    frame_store: LatestFrame,
    stop_event: threading.Event,
) -> None:
    with httpx.Client(base_url=images_url, timeout=5.0) as img_client, httpx.Client(
        base_url=inference_url, timeout=5.0
    ) as inf_client:
        last_ts: Optional[int] = None
        while not stop_event.is_set():
            try:
                inf_resp = inf_client.get("/inference/latest")
                if inf_resp.status_code != 200:
                    time.sleep(POLL_INTERVAL_S)
                    continue
                inference = inf_resp.json()
                ts_ms = int(inference.get("timestamp_ms", 0))
                if ts_ms == last_ts:
                    time.sleep(POLL_INTERVAL_S)
                    continue

                img_resp = img_client.get(
                    "/images/by_timestamp", params={"ts_ms": ts_ms}
                )
                if img_resp.status_code != 200:
                    time.sleep(POLL_INTERVAL_S)
                    continue

                overlay = draw_overlays(img_resp.content, inference)
                if overlay is not None:
                    raw_vp = inference.get("vp_time_us")
                    vp_time_us: Optional[float] = None
                    if raw_vp is not None:
                        vp = float(raw_vp)
                        if vp > 0:
                            vp_time_us = vp
                    frame_store.set(overlay, vp_time_us)
                    last_ts = ts_ms
            except httpx.HTTPError as exc:
                print(f"[display] upstream error: {exc}", file=sys.stderr, flush=True)
                time.sleep(0.2)


def create_app(frame_store: LatestFrame, fps_counter: FpsCounter, node_id: str) -> Bottle:
    app = Bottle()

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "node_id": node_id}

    @app.get("/")
    def viewer() -> str:
        return viewer_html(node_id)

    @app.get("/frame/status")
    def frame_status() -> dict:
        return frame_store.status()

    @app.get("/mjpeg")
    def mjpeg() -> HTTPResponse:
        interval = 1.0 / MJPEG_FPS

        def stream() -> Generator[bytes, None, None]:
            while True:
                jpeg, vp_time_us = frame_store.snapshot()
                if jpeg:
                    fps = fps_counter.tick()
                    out = add_stream_overlay(jpeg, fps, vp_time_us)
                    if out is not None:
                        jpeg = out
                    yield (
                        BOUNDARY
                        + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(jpeg)).encode()
                        + b"\r\n\r\n"
                        + jpeg
                        + b"\r\n"
                    )
                time.sleep(interval)

        return HTTPResponse(
            stream(),
            content_type="multipart/x-mixed-replace; boundary=frame",
        )

    return app


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = True


def run_threaded(app: Bottle, host: str, port: int) -> None:
    httpd = make_server(host, port, app, server_class=ThreadingWSGIServer)
    httpd.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="Cooper display node (MJPEG)")
    parser.add_argument("--listen-port", type=int, default=9002)
    parser.add_argument("--upstream-images-url", required=True)
    parser.add_argument("--upstream-inference-url", required=True)
    parser.add_argument("--node-id", default="viewer")
    args = parser.parse_args()

    install_node_identity(args.node_id)

    frame_store = LatestFrame()
    fps_counter = FpsCounter()
    stop_event = threading.Event()
    poller = threading.Thread(
        target=poll_loop,
        args=(args.upstream_images_url, args.upstream_inference_url, frame_store, stop_event),
        daemon=True,
        name="display-poll",
    )
    poller.start()

    app = create_app(frame_store, fps_counter, args.node_id)
    print(
        f"[display] listening on 0.0.0.0:{args.listen_port} node_id={args.node_id}",
        file=sys.stderr,
        flush=True,
    )
    print(
        f"[display] viewer: http://127.0.0.1:{args.listen_port}/  (auto-reconnect)",
        file=sys.stderr,
        flush=True,
    )
    try:
        run_threaded(app, "0.0.0.0", args.listen_port)
    finally:
        stop_event.set()
        poller.join(timeout=2.0)


if __name__ == "__main__":
    main()

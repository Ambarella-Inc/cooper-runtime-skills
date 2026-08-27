#!/usr/bin/env python3
"""Display node: inference JSON + aligned JPEG → OSD → MJPEG HTTP."""
from __future__ import annotations

import argparse
import html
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
# Long-poll upstream inference; client timeout must exceed server wait (10s).
INFERENCE_LONG_POLL_TIMEOUT_S = 15.0
# Max render loop rate: upstream poll throttle and MJPEG emit check share this interval.
RENDER_MAX_FPS = 10.0
RENDER_INTERVAL_S = 1.0 / RENDER_MAX_FPS
_OVERLAY_JPEG_QUALITY = 55
# Avoid ~40ms keep-alive stalls with cpp-httplib on device (see httpx + localhost).
_HTTPX_LIMITS = httpx.Limits(max_keepalive_connections=0)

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
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Display</title>
  <style>
    body { margin: 0; background: #111; color: #ccc; font-family: sans-serif; padding: 12px; }
    h1 { font-size: 20px; margin: 0 0 8px; }
    .meta { color: #999; margin-bottom: 12px; font-size: 14px; }
    #status { padding: 0 0 8px; font-size: 14px; }
    #status.error { color: #f88; }
    #metrics { font-size: 14px; line-height: 1.6; margin-bottom: 16px; }
    #metrics dt { color: #888; display: inline; }
    #metrics dd { display: inline; margin: 0 16px 0 4px; color: #ddd; }
    #preview { margin-bottom: 16px; }
    #apis { font-size: 14px; border-top: 1px solid #333; padding-top: 12px; }
    #apis .section { margin-top: 12px; }
    #apis .section:first-child { margin-top: 0; }
    #apis .hint { color: #888; font-size: 13px; margin: 4px 0 0; }
    #apis ul { margin: 6px 0 0; padding-left: 18px; }
    #apis a { color: #8cf; }
    img { display: block; max-width: 100%; height: auto; margin: 0 auto; background: #000; }
    img.hidden { visibility: hidden; }
  </style>
</head>
<body>
  <h1>Display</h1>
  <p class="meta">node_id: __NODE_ID__</p>
  <dl id="metrics">
    <dt>Render FPS</dt><dd id="render-fps">—</dd>
    <dt>Infer FPS</dt><dd id="infer-fps">—</dd>
  </dl>
  <div id="preview">
    <div id="status">Connecting…</div>
    <img id="stream" class="hidden" alt="MJPEG stream">
  </div>
  <div id="apis">
    <div class="section">
      <div>REST API</div>
      <ul>
        <li><a href="/health">/health</a> — JSON status</li>
        <li><a href="/stats">/stats</a> — live metrics JSON</li>
        <li><a href="/frame/status">/frame/status</a> — rendered frame freshness</li>
        <li><a href="/mjpeg">/mjpeg</a> — MJPEG stream</li>
      </ul>
    </div>
    <div class="section">
      <div>Upstream APIs</div>
      <p class="hint">Used by this node for polling; links open the upstream service.</p>
      <p class="meta">inference: __INFERENCE_BASE__</p>
      <ul>
        <li><a href="__INF_LATEST__" target="_blank" rel="noopener">/inference/latest</a> — latest JSON snapshot</li>
        <li><a href="__INF_LONGPOLL__" target="_blank" rel="noopener">__INF_LONGPOLL_LABEL__</a> — long-poll JSON</li>
      </ul>
      <p class="meta">images: __IMAGES_BASE__</p>
      <ul>
        <li><a href="__IMG_LATEST__" target="_blank" rel="noopener">/images/latest</a> — latest JPEG snapshot</li>
        <li><a href="__IMG_LONGPOLL__" target="_blank" rel="noopener">__IMG_LONGPOLL_LABEL__</a> — long-poll JPEG</li>
        <li><a href="__IMG_BY_TS__" target="_blank" rel="noopener">__IMG_BY_TS_LABEL__</a> — aligned JPEG (ts from upstream)</li>
      </ul>
    </div>
  </div>
  <script>
    const img = document.getElementById("stream");
    const status = document.getElementById("status");
    const STALL_MS = 3000;
    const WATCHDOG_MS = 1500;
    const HEALTH_TIMEOUT_MS = 2500;
    let streaming = false;
    let reconnecting = false;
    let watchdogTimer = null;

    function formatFps(v) {
      return v > 0 ? v.toFixed(1) : "—";
    }

    async function refreshMetrics() {
      try {
        const r = await fetch("/stats", { cache: "no-store" });
        if (!r.ok) return;
        const s = await r.json();
        document.getElementById("render-fps").textContent = formatFps(s.render_fps);
        document.getElementById("infer-fps").textContent = formatFps(s.infer_fps);
      } catch (e) { /* ignore */ }
      finally { setTimeout(refreshMetrics, 500); }
    }

    function setStatus(msg, isError) {
      status.textContent = msg;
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

    function markFrameVisible() {
      if (img.naturalWidth <= 0 || img.naturalHeight <= 0) return false;
      img.classList.remove("hidden");
      return true;
    }

    function waitForFirstFrame() {
      if (!streaming || markFrameVisible()) return;
      setTimeout(waitForFirstFrame, 100);
    }

    function startWatchdog() {
      clearWatchdog();
      watchdogTimer = setInterval(async () => {
        if (!streaming || reconnecting) return;

        if (!(await fetchHealth(HEALTH_TIMEOUT_MS))) {
          handleDisconnect();
          return;
        }

        try {
          const r = await fetch("/frame/status", { cache: "no-store" });
          if (!r.ok) return;
          const s = await r.json();

          if (s.has_frame && markFrameVisible()) {
            if (s.age_ms != null && s.age_ms <= STALL_MS) {
              setStatus("Connected", false);
            } else {
              // Upstream stalled (e.g. RTSP stopped) — keep last frame, do not reconnect.
              setStatus("No new frames", false);
            }
            return;
          }

          img.classList.add("hidden");
          setStatus("Waiting for frames…", false);
        } catch (e) { /* ignore */ }
      }, WATCHDOG_MS);
    }

    function startStream() {
      stopStream();
      img.classList.add("hidden");
      setStatus("Connecting…", false);
      img.src = streamUrl();
      streaming = true;
      startWatchdog();
      waitForFirstFrame();
    }

    async function reconnectLoop(fromDisconnect) {
      if (reconnecting) return;
      reconnecting = true;
      stopStream();
      setStatus(fromDisconnect ? "Disconnected, reconnecting…" : "Waiting for display service…", true);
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
      markFrameVisible();
    });

    img.addEventListener("error", () => {
      handleDisconnect();
    });

    reconnectLoop();
    refreshMetrics();
  </script>
</body>
</html>
"""


def probe_upstream_link_params(
    images_url: str,
    inference_url: str,
    frame_store: "LatestFrame",
) -> tuple[int, int, int]:
    """Return (image_publish_seq, timestamp_ms, inference_publish_seq).

    Browser JS cannot read cross-port upstream headers (CORS), so the display
    server probes /stats (and inference JSON for ts) when serving the index.
    """
    images_base = images_url.rstrip("/")
    inference_base = inference_url.rstrip("/")
    img_seq = 0
    inf_seq = 0
    ts_ms = 0
    status = frame_store.status()
    raw_ts = status.get("timestamp_ms")
    if raw_ts is not None:
        try:
            ts_ms = int(raw_ts)
        except (TypeError, ValueError):
            ts_ms = 0
    try:
        with httpx.Client(timeout=1.5) as client:
            r = client.get(f"{images_base}/stats")
            if r.status_code == 200:
                img_seq = int(r.json().get("publish_seq") or 0)
            r = client.get(f"{inference_base}/stats")
            if r.status_code == 200:
                inf_seq = int(r.json().get("publish_seq") or 0)
            if ts_ms <= 0:
                r = client.get(f"{inference_base}/inference/latest")
                if r.status_code == 200:
                    body = r.json()
                    ts_ms = int(body.get("timestamp_ms") or 0)
                    if inf_seq <= 0:
                        hdr = r.headers.get("X-Publish-Seq")
                        if hdr:
                            inf_seq = int(hdr)
    except Exception as exc:
        print(f"[display] upstream probe for API links: {exc}", file=sys.stderr, flush=True)
    return img_seq, ts_ms, inf_seq


def viewer_html(
    node_id: str,
    images_url: str,
    inference_url: str,
    *,
    image_seq: int = 0,
    timestamp_ms: int = 0,
    inference_seq: int = 0,
) -> str:
    images_base = images_url.rstrip("/")
    inference_base = inference_url.rstrip("/")
    img_long = f"/images/latest?since_seq={int(image_seq)}"
    img_ts = f"/images/by_timestamp?ts_ms={int(timestamp_ms)}"
    inf_long = f"/inference/latest?since_seq={int(inference_seq)}"
    return (
        _VIEWER_HTML_TEMPLATE.replace("__NODE_ID__", html.escape(node_id))
        .replace("__INFERENCE_BASE__", html.escape(inference_base))
        .replace("__IMAGES_BASE__", html.escape(images_base))
        .replace(
            "__INF_LATEST__",
            html.escape(f"{inference_base}/inference/latest", quote=True),
        )
        .replace(
            "__INF_LONGPOLL__",
            html.escape(f"{inference_base}{inf_long}", quote=True),
        )
        .replace("__INF_LONGPOLL_LABEL__", html.escape(inf_long))
        .replace(
            "__IMG_LATEST__",
            html.escape(f"{images_base}/images/latest", quote=True),
        )
        .replace(
            "__IMG_LONGPOLL__",
            html.escape(f"{images_base}{img_long}", quote=True),
        )
        .replace("__IMG_LONGPOLL_LABEL__", html.escape(img_long))
        .replace(
            "__IMG_BY_TS__",
            html.escape(f"{images_base}{img_ts}", quote=True),
        )
        .replace("__IMG_BY_TS_LABEL__", html.escape(img_ts))
    )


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
    font = _OSD_METRIC_FONT
    pad = 4
    label_value_gap = 4

    fps_label = "FPS:"
    fps_value = f"{fps:.1f}"
    (lw_fps, th), baseline = cv2.getTextSize(fps_label, font, scale, thickness)
    (vw_fps, _), _ = cv2.getTextSize(fps_value, font, scale, thickness)

    show_cvflow = vp_time_us is not None and vp_time_us > 0
    cvflow_label = "CVflow:"
    cvflow_value = ""
    lw_cv = th_cv = baseline_cv = vw_cv = 0
    if show_cvflow:
        infer_ms = float(vp_time_us) / 1000.0
        cvflow_value = f"{infer_ms:.3f} ms"
        (lw_cv, th_cv), baseline_cv = cv2.getTextSize(
            cvflow_label, font, scale, thickness
        )
        (vw_cv, _), _ = cv2.getTextSize(cvflow_value, font, scale, thickness)

    label_col_w = max(lw_fps, lw_cv if show_cvflow else lw_fps)
    value_x = margin + label_col_w + label_value_gap
    y_fps = th + margin
    y_cvflow = y_fps + baseline + pad + gap + th_cv if show_cvflow else y_fps

    h, w = img.shape[:2]
    box_left = margin - pad
    box_top = y_fps - th - pad
    box_right = min(
        w - margin,
        value_x + max(vw_fps, vw_cv if show_cvflow else vw_fps) + pad,
    )
    box_bottom = min(
        h - margin,
        (y_cvflow if show_cvflow else y_fps)
        + (baseline_cv if show_cvflow else baseline)
        + pad,
    )
    cv2.rectangle(img, (box_left, box_top), (box_right, box_bottom), (0, 0, 0), -1)

    cv2.putText(
        img, fps_label, (margin, y_fps), font, scale, _BBOX_COLOR_WHITE, thickness, cv2.LINE_AA
    )
    cv2.putText(
        img, fps_value, (value_x, y_fps), font, scale, _BBOX_COLOR_WHITE, thickness, cv2.LINE_AA
    )
    if show_cvflow:
        cv2.putText(
            img,
            cvflow_label,
            (margin, y_cvflow),
            font,
            scale,
            _BBOX_COLOR_WHITE,
            thickness,
            cv2.LINE_AA,
        )
        cv2.putText(
            img,
            cvflow_value,
            (value_x, y_cvflow),
            font,
            scale,
            _BBOX_COLOR_WHITE,
            thickness,
            cv2.LINE_AA,
        )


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


def draw_overlays(
    jpeg_bytes: bytes,
    inference: dict[str, Any],
    *,
    fps: Optional[float] = None,
    vp_time_us: Optional[float] = None,
) -> Optional[bytes]:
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
    if fps is not None:
        draw_top_left_metrics(img, fps, vp_time_us)

    ok, encoded = cv2.imencode(
        ".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), _OVERLAY_JPEG_QUALITY]
    )
    if not ok:
        return None
    return encoded.tobytes()


class LatestFrame:
    """Thread-safe latest MJPEG JPEG bytes + source timestamp."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jpeg: Optional[bytes] = None
        self._updated_at: Optional[float] = None
        self._vp_time_us: Optional[float] = None
        self._timestamp_ms: Optional[int] = None

    def set(
        self,
        jpeg: bytes,
        vp_time_us: Optional[float] = None,
        timestamp_ms: Optional[int] = None,
    ) -> None:
        with self._lock:
            self._jpeg = jpeg
            self._updated_at = time.monotonic()
            self._vp_time_us = vp_time_us
            self._timestamp_ms = timestamp_ms

    def snapshot(self) -> tuple[Optional[bytes], Optional[float], Optional[int]]:
        with self._lock:
            return self._jpeg, self._vp_time_us, self._timestamp_ms

    def get(self) -> Optional[bytes]:
        with self._lock:
            return self._jpeg

    def vp_time_us(self) -> Optional[float]:
        with self._lock:
            return self._vp_time_us

    def status(self) -> dict[str, Any]:
        with self._lock:
            if self._jpeg is None or self._updated_at is None:
                return {"has_frame": False, "age_ms": None, "timestamp_ms": None}
            age_ms = int((time.monotonic() - self._updated_at) * 1000)
            return {
                "has_frame": True,
                "age_ms": age_ms,
                "timestamp_ms": self._timestamp_ms,
            }


class InferSeqFps:
    """Infer rate from source image timestamp_ms and publish_seq (5s source-time window)."""

    def __init__(self, window_ms: float = 5000.0) -> None:
        self._window_ms = window_ms
        self._lock = threading.Lock()
        self._samples: Deque[tuple[int, int]] = deque()

    def note(self, publish_seq: int, timestamp_ms: int) -> None:
        with self._lock:
            if self._samples and publish_seq <= self._samples[-1][1]:
                return
            self._samples.append((timestamp_ms, publish_seq))
            cutoff = timestamp_ms - int(self._window_ms)
            while self._samples and self._samples[0][0] < cutoff:
                self._samples.popleft()

    def rate(self) -> float:
        with self._lock:
            if len(self._samples) < 2:
                return 0.0
            ts0, s0 = self._samples[0]
            ts1, s1 = self._samples[-1]
            dt_ms = ts1 - ts0
            if dt_ms <= 0 or s1 <= s0:
                return 0.0
            return (s1 - s0) * 1000.0 / dt_ms


class RenderFpsCounter:
    """Display render throughput (MJPEG frames produced per second)."""

    def __init__(self, window_s: float = 5.0) -> None:
        self._window_s = window_s
        self._lock = threading.Lock()
        self._ticks: Deque[float] = deque()

    def tick(self) -> None:
        now = time.monotonic()
        with self._lock:
            self._ticks.append(now)
            cutoff = now - self._window_s
            while self._ticks and self._ticks[0] < cutoff:
                self._ticks.popleft()

    def rate(self) -> float:
        with self._lock:
            if len(self._ticks) < 2:
                return 0.0
            span = self._ticks[-1] - self._ticks[0]
            if span <= 0:
                return float(len(self._ticks))
            return (len(self._ticks) - 1) / span


class DisplayMetrics:
    def __init__(self) -> None:
        self.infer_seq_fps = InferSeqFps()
        self.render_fps = RenderFpsCounter()

    def status(self) -> dict[str, float]:
        return {
            "infer_fps": self.infer_seq_fps.rate(),
            "render_fps": self.render_fps.rate(),
        }


def parse_publish_seq(response: httpx.Response) -> Optional[int]:
    raw = response.headers.get("X-Publish-Seq")
    if raw is None or raw == "":
        return None
    raw = raw.split(",")[0].strip()
    try:
        return int(raw)
    except ValueError:
        return None


def poll_loop(
    images_url: str,
    inference_url: str,
    frame_store: LatestFrame,
    metrics: DisplayMetrics,
    stop_event: threading.Event,
) -> None:
    with httpx.Client(
        base_url=images_url, timeout=5.0, limits=_HTTPX_LIMITS
    ) as img_client, httpx.Client(
        base_url=inference_url, timeout=INFERENCE_LONG_POLL_TIMEOUT_S, limits=_HTTPX_LIMITS
    ) as inf_client:
        last_seq = 0
        while not stop_event.is_set():
            loop_start = time.monotonic()
            try:
                inf_resp = inf_client.get(
                    "/inference/latest", params={"since_seq": last_seq}
                )
                if inf_resp.status_code == 503:
                    time.sleep(0.1)
                    continue
                if inf_resp.status_code == 204:
                    continue
                if inf_resp.status_code != 200:
                    time.sleep(RENDER_INTERVAL_S)
                    continue
                publish_seq = parse_publish_seq(inf_resp)
                inference = inf_resp.json()
                ts_ms = int(inference.get("timestamp_ms", 0))
                if publish_seq is None or ts_ms <= 0:
                    time.sleep(RENDER_INTERVAL_S)
                    continue
                if publish_seq <= last_seq:
                    continue

                metrics.infer_seq_fps.note(publish_seq, ts_ms)
                last_seq = publish_seq
                infer_fps = metrics.infer_seq_fps.rate()

                img_resp = img_client.get(
                    "/images/by_timestamp", params={"ts_ms": ts_ms}
                )
                if img_resp.status_code != 200:
                    time.sleep(RENDER_INTERVAL_S)
                    continue

                raw_vp = inference.get("vp_time_us")
                vp_time_us: Optional[float] = None
                if raw_vp is not None:
                    vp = float(raw_vp)
                    if vp > 0:
                        vp_time_us = vp
                overlay = draw_overlays(
                    img_resp.content, inference, fps=infer_fps, vp_time_us=vp_time_us
                )
                if overlay is not None:
                    frame_store.set(overlay, vp_time_us, timestamp_ms=ts_ms)
                    metrics.render_fps.tick()
            except httpx.HTTPError as exc:
                print(f"[display] upstream error: {exc}", file=sys.stderr, flush=True)
                time.sleep(0.2)
            finally:
                elapsed = time.monotonic() - loop_start
                if elapsed < RENDER_INTERVAL_S:
                    time.sleep(RENDER_INTERVAL_S - elapsed)


def create_app(
    frame_store: LatestFrame,
    metrics: DisplayMetrics,
    node_id: str,
    images_url: str,
    inference_url: str,
) -> Bottle:
    app = Bottle()

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "node_id": node_id}

    @app.get("/stats")
    def stats() -> dict:
        out = metrics.status()
        out["render_max_fps"] = RENDER_MAX_FPS
        return out

    @app.get("/")
    def viewer() -> str:
        img_seq, ts_ms, inf_seq = probe_upstream_link_params(
            images_url, inference_url, frame_store
        )
        return viewer_html(
            node_id,
            images_url,
            inference_url,
            image_seq=img_seq,
            timestamp_ms=ts_ms,
            inference_seq=inf_seq,
        )

    @app.get("/frame/status")
    def frame_status() -> dict:
        return frame_store.status()

    @app.get("/mjpeg")
    def mjpeg() -> HTTPResponse:
        def stream() -> Generator[bytes, None, None]:
            last_emitted_ts: Optional[int] = None
            while True:
                jpeg, _vp_time_us, ts_ms = frame_store.snapshot()
                # Emit only on new timestamp; JPEG already has OSD from poll.
                if jpeg and ts_ms is not None and ts_ms != last_emitted_ts:
                    yield (
                        BOUNDARY
                        + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(jpeg)).encode()
                        + b"\r\n\r\n"
                        + jpeg
                        + b"\r\n"
                    )
                    last_emitted_ts = ts_ms
                time.sleep(RENDER_INTERVAL_S)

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
    metrics = DisplayMetrics()
    stop_event = threading.Event()
    poller = threading.Thread(
        target=poll_loop,
        args=(
            args.upstream_images_url,
            args.upstream_inference_url,
            frame_store,
            metrics,
            stop_event,
        ),
        daemon=True,
        name="display-poll",
    )
    poller.start()

    app = create_app(
        frame_store,
        metrics,
        args.node_id,
        args.upstream_images_url,
        args.upstream_inference_url,
    )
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

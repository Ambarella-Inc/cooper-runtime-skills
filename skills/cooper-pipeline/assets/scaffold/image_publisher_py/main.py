#!/usr/bin/env python3
"""Image publisher node: RTSP → JPEG ring buffer → Bottle REST (OpenAPI).

Concurrency notes for multi-client load:
- ThreadingWSGIServer: one OS thread per HTTP request so long-polls do not
  serialize other clients.
- RingBuffer stores JPEG as immutable ``bytes`` shared by reference — clients
  read the same buffer without per-response copies.
- Locks are held only for buffer bookkeeping; response bodies are written
  after the lock is released.
- Condition.notify_all wakes all waiters on each published frame.
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from socketserver import ThreadingMixIn
from typing import Deque, Optional
from wsgiref.simple_server import WSGIServer, make_server

import cv2
from bottle import Bottle, HTTPResponse, request

from cooper_node_identity import install_node_identity

LONG_POLL_TIMEOUT_S = 10.0
RENDER_MAX_FPS = 10
JPEG_QUALITY = 85
_FPS_WINDOW_S = 5.0


@dataclass(frozen=True)
class Frame:
    publish_seq: int
    timestamp_ms: int
    jpeg: bytes


class FpsRolling:
    def __init__(self, window_s: float = _FPS_WINDOW_S) -> None:
        self._window_s = window_s
        self._lock = threading.Lock()
        self._ticks: Deque[float] = deque()

    def tick(self) -> None:
        now = time.monotonic()
        cutoff = now - self._window_s
        with self._lock:
            self._ticks.append(now)
            while self._ticks and self._ticks[0] < cutoff:
                self._ticks.popleft()

    def rate(self) -> float:
        with self._lock:
            if len(self._ticks) < 2:
                return 0.0
            span = self._ticks[-1] - self._ticks[0]
            if span <= 0.0:
                return float(len(self._ticks))
            return (len(self._ticks) - 1) / span


class PublisherStats:
    def __init__(self, rtsp_url: str) -> None:
        self.rtsp_url = rtsp_url
        self.read_fps = FpsRolling()
        self.publish_fps = FpsRolling()
        self._lock = threading.Lock()
        self._stream_fps = 0.0
        self._width = 0
        self._height = 0

    def set_nominal_stream_fps(self, fps: float) -> None:
        with self._lock:
            self._stream_fps = fps if fps > 0.0 else 0.0

    def set_frame_size(self, width: int, height: int) -> None:
        if width <= 0 or height <= 0:
            return
        with self._lock:
            self._width = width
            self._height = height

    def on_read_frame(self, width: int, height: int) -> None:
        self.read_fps.tick()
        self.set_frame_size(width, height)

    def on_publish(self) -> None:
        self.publish_fps.tick()

    def to_dict(self, publish_seq: int, has_frame: bool) -> dict:
        with self._lock:
            width = self._width
            height = self._height
            stream_fps = self._stream_fps
        return {
            "rtsp_url": self.rtsp_url,
            "width": width,
            "height": height,
            "stream_fps": round(stream_fps, 2),
            "read_fps": round(self.read_fps.rate(), 2),
            "publish_fps": round(self.publish_fps.rate(), 2),
            "publish_seq": publish_seq,
            "has_frame": has_frame,
        }


class RingBuffer:
    """Thread-safe N-frame ring; JPEG bytes are shared by reference."""

    def __init__(self, maxlen: int) -> None:
        self._maxlen = max(1, maxlen)
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._publish_seq = 0
        self._frames: Deque[Frame] = deque()

    def push(self, timestamp_ms: int, jpeg: bytes) -> int:
        with self._cv:
            self._publish_seq += 1
            if len(self._frames) >= self._maxlen:
                self._frames.popleft()
            self._frames.append(
                Frame(
                    publish_seq=self._publish_seq,
                    timestamp_ms=timestamp_ms,
                    jpeg=jpeg,
                )
            )
            self._cv.notify_all()
            return self._publish_seq

    def get_latest(self) -> Optional[Frame]:
        with self._lock:
            if not self._frames:
                return None
            return self._frames[-1]

    def wait_for_newer(self, since_seq: int, timeout_s: float) -> Optional[Frame]:
        deadline = time.monotonic() + timeout_s
        with self._cv:
            while True:
                if not self._frames:
                    return None
                latest = self._frames[-1]
                if latest.publish_seq > since_seq:
                    return latest
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cv.wait(timeout=remaining)

    def get_closest(self, ts_ms: int) -> Optional[Frame]:
        with self._lock:
            if not self._frames:
                return None
            best = self._frames[0]
            best_delta = abs(best.timestamp_ms - ts_ms)
            for frame in self._frames:
                delta = abs(frame.timestamp_ms - ts_ms)
                if delta < best_delta:
                    best = frame
                    best_delta = delta
            return best


def _now_ms() -> int:
    return int(time.time() * 1000)


def rtsp_capture_loop(
    rtsp_url: str,
    buffer: RingBuffer,
    stats: PublisherStats,
    stop: threading.Event,
    publish_every_n: int,
) -> None:
    if publish_every_n < 1:
        return

    cap: Optional[cv2.VideoCapture] = None
    captured = 0
    encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY]

    while not stop.is_set():
        if cap is None or not cap.isOpened():
            print(f"[image_publisher] connecting to {rtsp_url}", file=sys.stderr, flush=True)
            if cap is not None:
                cap.release()
            cap = cv2.VideoCapture(rtsp_url)
            if not cap.isOpened():
                print(
                    "[image_publisher] RTSP open failed; retry in 2s",
                    file=sys.stderr,
                    flush=True,
                )
                stop.wait(2.0)
                continue
            stats.set_nominal_stream_fps(float(cap.get(cv2.CAP_PROP_FPS) or 0.0))
            stats.set_frame_size(
                int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0),
                int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0),
            )

        ok, frame = cap.read()
        if not ok or frame is None or frame.size == 0:
            print(
                "[image_publisher] frame read failed; reconnecting",
                file=sys.stderr,
                flush=True,
            )
            cap.release()
            cap = None
            stop.wait(0.5)
            continue

        height, width = frame.shape[:2]
        stats.on_read_frame(width, height)

        captured += 1
        if (captured - 1) % publish_every_n != 0:
            continue

        ok, encoded = cv2.imencode(".jpg", frame, encode_params)
        if not ok or encoded is None or encoded.size == 0:
            continue

        # Immutable bytes: safe to share across HTTP worker threads.
        jpeg = encoded.tobytes()
        buffer.push(_now_ms(), jpeg)
        stats.on_publish()

    if cap is not None and cap.isOpened():
        cap.release()


def _build_index_html(
    node_id: str, *, publish_seq: int = 0, timestamp_ms: int = 0
) -> str:
    poll_ms = 1000 // RENDER_MAX_FPS
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Image Publisher</title>
  <style>
    body {{ margin: 0; background: #111; color: #ccc; font-family: sans-serif; }}
    h1 {{ margin: 16px 12px 4px; font-size: 20px; }}
    .meta {{ margin: 0 12px 12px; font-size: 14px; color: #999; }}
    #stats {{ margin: 0 12px 12px; font-size: 14px; line-height: 1.5; }}
    #stats dt {{ color: #888; display: inline; }}
    #stats dd {{ display: inline; margin: 0 16px 0 4px; color: #ddd; }}
    #preview {{ padding: 0 12px 12px; border-bottom: 1px solid #333; }}
    #frame-status {{ font-size: 14px; margin-bottom: 8px; min-height: 1.2em; }}
    #frame-status.error {{ color: #f88; }}
    #frame {{ display: block; max-width: 100%; height: auto; margin: 0 auto; background: #000; }}
    #frame.hidden {{ visibility: hidden; }}
    #apis {{ padding: 12px; font-size: 14px; }}
    #apis ul {{ margin: 8px 0 0; padding-left: 18px; }}
    #apis a {{ color: #8cf; }}
    code {{ color: #ddd; }}
  </style>
</head>
<body>
  <h1>Image Publisher</h1>
  <p class="meta">node_id: {node_id}</p>
  <dl id="stats">
    <dt>Stream</dt><dd id="rtsp-url">—</dd>
    <dt>Resolution</dt><dd id="resolution">—</dd>
    <dt>Stream FPS</dt><dd id="stream-fps">—</dd>
    <dt>Read FPS</dt><dd id="read-fps">—</dd>
    <dt>Publish FPS</dt><dd id="publish-fps">—</dd>
    <dt>Render FPS</dt><dd id="render-fps">—</dd>
  </dl>
  <div id="preview">
    <div id="frame-status">Waiting for first frame…</div>
    <img id="frame" class="hidden" alt="Latest frame">
  </div>
  <div id="apis">
    <div>REST API</div>
    <ul>
      <li><a href="/health">/health</a> — JSON status</li>
      <li><a href="/stats">/stats</a> — live metrics JSON</li>
      <li><a href="/images/latest">/images/latest</a> — latest JPEG snapshot (503 until first frame)</li>
      <li><a href="/images/latest?since_seq={publish_seq}">/images/latest?since_seq={publish_seq}</a> — long-poll JPEG (204 if no new frame within {int(LONG_POLL_TIMEOUT_S)}s)</li>
      <li><a href="/images/by_timestamp?ts_ms={timestamp_ms}">/images/by_timestamp?ts_ms={timestamp_ms}</a> — closest buffered JPEG</li>
    </ul>
  </div>
  <script>
    const img = document.getElementById("frame");
    const status = document.getElementById("frame-status");
    const RENDER_MAX_FPS = {RENDER_MAX_FPS};
    const POLL_MS = {poll_ms};
    const RETRY_MS = 500;
    const STATS_MS = 500;
    const RENDER_WINDOW_MS = 5000;
    let timer = null;
    let statsTimer = null;
    let lastSeq = 0;
    let hasFrame = false;
    let blobUrl = null;
    let renderTimes = [];

    function setStatus(msg, isError) {{
      status.textContent = msg;
      status.className = isError ? "error" : "";
    }}

    function formatFps(v) {{
      return v > 0 ? v.toFixed(1) : "—";
    }}

    function noteRender() {{
      const now = performance.now();
      renderTimes.push(now);
      const cutoff = now - RENDER_WINDOW_MS;
      while (renderTimes.length && renderTimes[0] < cutoff) renderTimes.shift();
      let fps = 0;
      if (renderTimes.length >= 2) {{
        const span = (renderTimes[renderTimes.length - 1] - renderTimes[0]) / 1000;
        fps = span > 0 ? (renderTimes.length - 1) / span : renderTimes.length;
      }}
      document.getElementById("render-fps").textContent = formatFps(fps);
    }}

    async function refreshStats() {{
      try {{
        const r = await fetch("/stats", {{ cache: "no-store" }});
        if (!r.ok) return;
        const s = await r.json();
        document.getElementById("rtsp-url").textContent = s.rtsp_url || "—";
        if (s.width > 0 && s.height > 0) {{
          document.getElementById("resolution").textContent = s.width + "×" + s.height;
        }} else {{
          document.getElementById("resolution").textContent = "—";
        }}
        document.getElementById("stream-fps").textContent = formatFps(s.stream_fps);
        document.getElementById("read-fps").textContent = formatFps(s.read_fps);
        document.getElementById("publish-fps").textContent = formatFps(s.publish_fps);
      }} catch (err) {{
        /* ignore */
      }} finally {{
        statsTimer = setTimeout(refreshStats, STATS_MS);
      }}
    }}

    function scheduleRefresh(delay) {{
      if (timer !== null) clearTimeout(timer);
      timer = setTimeout(refreshFrame, delay);
    }}

    function showBlob(url, seq) {{
      const next = new Image();
      next.onload = () => {{
        if (blobUrl !== null) URL.revokeObjectURL(blobUrl);
        blobUrl = url;
        img.src = url;
        img.classList.remove("hidden");
        hasFrame = true;
        lastSeq = seq;
        setStatus("Latest frame · seq " + seq, false);
        noteRender();
        scheduleRefresh(POLL_MS);
      }};
      next.onerror = () => {{
        URL.revokeObjectURL(url);
        scheduleRefresh(RETRY_MS);
      }};
      next.src = url;
    }}

    async function refreshFrame() {{
      const path = lastSeq > 0
        ? "/images/latest?since_seq=" + lastSeq + "&_=" + Date.now()
        : "/images/latest?_=" + Date.now();
      try {{
        const response = await fetch(path, {{ cache: "no-store" }});
        if (response.status === 503) {{
          if (!hasFrame) setStatus("Waiting for first frame…", true);
          scheduleRefresh(RETRY_MS);
          return;
        }}
        if (response.status === 204) {{
          scheduleRefresh(POLL_MS);
          return;
        }}
        if (!response.ok) {{
          scheduleRefresh(RETRY_MS);
          return;
        }}
        const seq = parseInt(response.headers.get("X-Publish-Seq") || "0", 10);
        const blob = await response.blob();
        showBlob(URL.createObjectURL(blob), seq);
      }} catch (err) {{
        if (!hasFrame) setStatus("Waiting for first frame…", true);
        scheduleRefresh(RETRY_MS);
      }}
    }}

    refreshFrame();
    refreshStats();
  </script>
</body>
</html>"""


def _jpeg_response(frame: Frame) -> HTTPResponse:
    return HTTPResponse(
        body=frame.jpeg,
        status=200,
        headers={
            "Content-Type": "image/jpeg",
            "X-Publish-Seq": str(frame.publish_seq),
            "X-Timestamp-Ms": str(frame.timestamp_ms),
            "Content-Length": str(len(frame.jpeg)),
        },
    )


def _parse_since_seq() -> tuple[Optional[int], Optional[HTTPResponse]]:
    """Return (since_seq, error_response). Empty value means 0 (match C++)."""
    raw = request.query.get("since_seq")
    if raw is None or raw == "":
        return 0, None
    try:
        return int(raw), None
    except ValueError:
        return None, HTTPResponse(body="since_seq must be an integer", status=400)


def create_app(cfg_node_id: str, buffer: RingBuffer, stats: PublisherStats) -> Bottle:
    app = Bottle()

    @app.get("/")
    def index() -> HTTPResponse:
        latest = buffer.get_latest()
        publish_seq = latest.publish_seq if latest is not None else 0
        timestamp_ms = latest.timestamp_ms if latest is not None else 0
        return HTTPResponse(
            body=_build_index_html(
                cfg_node_id, publish_seq=publish_seq, timestamp_ms=timestamp_ms
            ),
            status=200,
            headers={"Content-Type": "text/html; charset=utf-8"},
        )

    @app.get("/health")
    def health() -> HTTPResponse:
        body = json.dumps({"status": "ok", "node_id": cfg_node_id}, separators=(",", ":"))
        return HTTPResponse(
            body=body,
            status=200,
            headers={"Content-Type": "application/json"},
        )

    @app.get("/stats")
    def stats_route() -> HTTPResponse:
        latest = buffer.get_latest()
        seq = latest.publish_seq if latest is not None else 0
        body = json.dumps(
            stats.to_dict(seq, latest is not None),
            separators=(",", ":"),
        )
        return HTTPResponse(
            body=body,
            status=200,
            headers={"Content-Type": "application/json"},
        )

    @app.get("/images/latest")
    def images_latest() -> HTTPResponse:
        # Bottle FormsDict: missing key → ""; only treat as long-poll when key present.
        if "since_seq" not in request.query:
            latest = buffer.get_latest()
            if latest is None:
                return HTTPResponse(body="No frame available", status=503)
            return _jpeg_response(latest)

        since_seq, err = _parse_since_seq()
        if err is not None:
            return err
        assert since_seq is not None

        latest = buffer.get_latest()
        if latest is None:
            return HTTPResponse(body="No frame available", status=503)

        if latest.publish_seq > since_seq:
            return _jpeg_response(latest)

        waited = buffer.wait_for_newer(since_seq, LONG_POLL_TIMEOUT_S)
        if waited is None:
            latest = buffer.get_latest()
            if latest is None:
                return HTTPResponse(body="No frame available", status=503)
            return HTTPResponse(
                body=b"",
                status=204,
                headers={
                    "X-Publish-Seq": str(latest.publish_seq),
                    "X-Timestamp-Ms": str(latest.timestamp_ms),
                },
            )
        return _jpeg_response(waited)

    @app.get("/images/by_timestamp")
    def images_by_timestamp() -> HTTPResponse:
        raw = request.query.get("ts_ms")
        if raw is None or raw == "":
            return HTTPResponse(body="Missing query parameter ts_ms", status=400)
        try:
            ts_ms = int(raw)
        except ValueError:
            return HTTPResponse(body="ts_ms must be an integer", status=400)

        frame = buffer.get_closest(ts_ms)
        if frame is None:
            return HTTPResponse(body="No frame in buffer", status=404)
        return _jpeg_response(frame)

    return app


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = True
    # Do not block server shutdown waiting for long-poll workers.
    block_on_close = False


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Cooper image publisher (Python)")
    parser.add_argument("--listen-port", type=int, default=9000)
    parser.add_argument("--rtsp-url", required=True)
    parser.add_argument("--buffer-frames", type=int, default=10)
    parser.add_argument("--publish-every-n", type=int, default=1)
    parser.add_argument("--node-id", default="image_pub")
    args = parser.parse_args(argv)
    if args.buffer_frames < 1:
        parser.error("--buffer-frames must be >= 1")
    if args.publish_every_n < 1:
        parser.error("--publish-every-n must be >= 1")
    return args


def main() -> None:
    args = parse_args()
    print(f"[image_publisher] config: listen_port={args.listen_port}", flush=True)
    print(f"[image_publisher] config: rtsp_url={args.rtsp_url}", flush=True)
    print(f"[image_publisher] config: buffer_frames={args.buffer_frames}", flush=True)
    print(f"[image_publisher] config: publish_every_n={args.publish_every_n}", flush=True)
    print(f"[image_publisher] config: node_id={args.node_id}", flush=True)

    install_node_identity(args.node_id)

    buffer = RingBuffer(args.buffer_frames)
    stats = PublisherStats(args.rtsp_url)
    stop = threading.Event()

    def _on_signal(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    capture = threading.Thread(
        target=rtsp_capture_loop,
        args=(args.rtsp_url, buffer, stats, stop, args.publish_every_n),
        daemon=True,
        name="rtsp-capture",
    )
    capture.start()

    app = create_app(args.node_id, buffer, stats)
    print(
        f"[image_publisher] listening on 0.0.0.0:{args.listen_port} "
        f"node_id={args.node_id} publish_every_n={args.publish_every_n}",
        file=sys.stderr,
        flush=True,
    )

    httpd = make_server(
        "0.0.0.0",
        args.listen_port,
        app,
        server_class=ThreadingWSGIServer,
    )

    # Serve until signal; shutdown unblocks serve_forever.
    server_thread = threading.Thread(target=httpd.serve_forever, daemon=True, name="http")
    server_thread.start()
    try:
        while not stop.is_set():
            stop.wait(0.5)
    finally:
        stop.set()
        httpd.shutdown()
        capture.join(timeout=3.0)
        server_thread.join(timeout=2.0)


if __name__ == "__main__":
    main()

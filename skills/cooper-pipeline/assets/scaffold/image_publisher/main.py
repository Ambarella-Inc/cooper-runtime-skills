#!/usr/bin/env python3
"""Image publisher: RTSP → JPEG ring buffer → Bottle REST."""
from __future__ import annotations

import argparse
import collections
import sys
import threading
import time
from typing import Deque, Optional, Tuple

import cv2
from bottle import Bottle, HTTPError, HTTPResponse, request, run

from cooper_node_identity import install_node_identity

Frame = Tuple[int, bytes]


def index_html(node_id: str) -> str:
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Image Publisher</title></head>
<body>
<h1>Image Publisher</h1>
<p>node_id: {node_id}</p>
<ul>
  <li><a href="/health">/health</a> — JSON status</li>
  <li><a href="/images/latest">/images/latest</a> — latest JPEG (503 until a frame is published)</li>
  <li><code>/images/by_timestamp?ts_ms=&lt;ms&gt;</code> — closest buffered JPEG</li>
</ul>
</body></html>"""


class RingBuffer:
    """Thread-safe fixed-size buffer of (timestamp_ms, jpeg_bytes)."""

    def __init__(self, maxlen: int) -> None:
        self._buf: Deque[Frame] = collections.deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def push(self, timestamp_ms: int, jpeg_bytes: bytes) -> None:
        with self._lock:
            self._buf.append((timestamp_ms, jpeg_bytes))

    def get_latest(self) -> Optional[Frame]:
        with self._lock:
            if not self._buf:
                return None
            return self._buf[-1]

    def get_closest(self, ts_ms: int) -> Optional[Frame]:
        with self._lock:
            if not self._buf:
                return None
            return min(self._buf, key=lambda item: abs(item[0] - ts_ms))


class RtspCaptureThread(threading.Thread):
    """Background RTSP reader; reconnects on failure."""

    def __init__(
        self,
        rtsp_url: str,
        buffer: RingBuffer,
        stop_event: threading.Event,
        publish_every_n: int = 3,
    ) -> None:
        super().__init__(daemon=True, name="rtsp-capture")
        self._rtsp_url = rtsp_url
        self._buffer = buffer
        self._stop = stop_event
        self._publish_every_n = publish_every_n
        self._captured = 0

    def run(self) -> None:
        cap: Optional[cv2.VideoCapture] = None
        while not self._stop.is_set():
            if cap is None or not cap.isOpened():
                if cap is not None:
                    cap.release()
                print(f"[image_publisher] connecting to {self._rtsp_url}", file=sys.stderr, flush=True)
                cap = cv2.VideoCapture(self._rtsp_url)
                if not cap.isOpened():
                    print("[image_publisher] RTSP open failed; retry in 2s", file=sys.stderr, flush=True)
                    time.sleep(2.0)
                    continue

            ok, frame = cap.read()
            if not ok or frame is None:
                print("[image_publisher] frame read failed; reconnecting", file=sys.stderr, flush=True)
                cap.release()
                cap = None
                time.sleep(0.5)
                continue

            ok_enc, encoded = cv2.imencode(
                ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85]
            )
            if not ok_enc:
                continue

            self._captured += 1
            if (self._captured - 1) % self._publish_every_n != 0:
                continue

            ts_ms = int(time.time() * 1000)
            self._buffer.push(ts_ms, encoded.tobytes())

        if cap is not None:
            cap.release()


def create_app(buffer: RingBuffer, node_id: str) -> Bottle:
    app = Bottle()

    @app.get("/")
    def index() -> HTTPResponse:
        return HTTPResponse(
            index_html(node_id),
            status=200,
            headers={"Content-Type": "text/html; charset=utf-8"},
        )

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "node_id": node_id}

    @app.get("/images/latest")
    def images_latest() -> HTTPResponse:
        frame = buffer.get_latest()
        if frame is None:
            raise HTTPError(503, "No frame available")
        ts_ms, jpeg = frame
        return HTTPResponse(
            jpeg,
            status=200,
            headers={"Content-Type": "image/jpeg", "X-Timestamp-Ms": str(ts_ms)},
        )

    @app.get("/images/by_timestamp")
    def images_by_timestamp():
        raw = request.query.get("ts_ms")
        if raw is None or raw == "":
            return HTTPResponse("Missing query parameter ts_ms", status=400)
        try:
            ts_ms = int(raw)
        except ValueError:
            return HTTPResponse("ts_ms must be an integer", status=400)

        frame = buffer.get_closest(ts_ms)
        if frame is None:
            return HTTPResponse("No frame in buffer", status=404)
        actual_ts, jpeg = frame
        return HTTPResponse(
            jpeg,
            status=200,
            headers={
                "Content-Type": "image/jpeg",
                "X-Timestamp-Ms": str(actual_ts),
            },
        )

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Cooper image publisher node")
    parser.add_argument("--rtsp-url", required=True, help="RTSP input URL")
    parser.add_argument("--listen-port", type=int, default=9000, help="HTTP listen port")
    parser.add_argument("--buffer-frames", type=int, default=10, help="Ring buffer size")
    parser.add_argument(
        "--publish-every-n",
        type=int,
        default=3,
        help="Publish 1 frame per N captured RTSP frames (default 3)",
    )
    parser.add_argument("--node-id", default="image_pub", help="Node id for /health JSON")
    args = parser.parse_args()

    if args.buffer_frames < 1:
        print("--buffer-frames must be >= 1", file=sys.stderr)
        sys.exit(1)
    if args.publish_every_n < 1:
        print("--publish-every-n must be >= 1", file=sys.stderr)
        sys.exit(1)

    install_node_identity(args.node_id)

    buffer = RingBuffer(args.buffer_frames)
    stop_event = threading.Event()
    capture = RtspCaptureThread(
        args.rtsp_url, buffer, stop_event, publish_every_n=args.publish_every_n
    )
    capture.start()

    app = create_app(buffer, args.node_id)
    print(
        f"[image_publisher] listening on 0.0.0.0:{args.listen_port} "
        f"node_id={args.node_id} publish_every_n={args.publish_every_n}",
        file=sys.stderr,
        flush=True,
    )
    try:
        run(app, host="0.0.0.0", port=args.listen_port, quiet=True)
    finally:
        stop_event.set()
        capture.join(timeout=3.0)


if __name__ == "__main__":
    main()

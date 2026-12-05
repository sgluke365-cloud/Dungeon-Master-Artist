"""A stand-in for Cloudflare Workers AI, for tests: no account, no internet, no cost.

It answers POST /accounts/<id>/ai/run/@cf/black-forest-labs/flux-2-klein-4b the way Cloudflare
does ({"result": {"image": base64}, "success": true}), with a plain PNG of the size asked for.
It checks what Cloudflare checks (the token, at most four reference images, each under 512x512)
and records every request so tests can look at the prompts and references.

    python3 tests/fake_cloudflare.py --port 8799      run it on its own
    STORY_PICTURES_API=http://127.0.0.1:8799/client/v4  point Story Pictures at it
"""
from __future__ import annotations

import argparse
import base64
import json
import struct
import threading
import time
import zlib
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import List, Optional

GOOD_TOKEN = "test-token-0123456789abcdef"
ACCOUNT = "0123456789abcdef0123456789abcdef"


def png(width: int, height: int, color=(150, 110, 70)) -> bytes:
    """A plain picture: a dusky sky fading down into the given colour, with a dark horizon band."""
    rows = []
    for y in range(height):
        t = y / max(1, height - 1)
        sky = (24, 30, 58)
        c = tuple(int(sky[i] + (color[i] - sky[i]) * t) for i in range(3))
        if 0.62 < t < 0.7:
            c = tuple(v // 3 for v in c)
        rows.append(b"\x00" + bytes(c) * width)
    raw = b"".join(rows)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b""))


def png_size(data: bytes):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    return None


class Fake:
    def __init__(self):
        self.requests: List[dict] = []
        self.mode = "ok"        # ok | limit | auth | error500 | flaky | flagged
        self.delay = 0.0        # seconds before answering
        self.lock = threading.Lock()
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.count = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/client/v4"

    def start(self, port: int = 0) -> "Fake":
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self, code: int, obj: dict) -> None:
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if fake.delay:
                    time.sleep(fake.delay)
                with fake.lock:
                    fake.count += 1
                    n = fake.count
                if self.headers.get("Authorization") != f"Bearer {GOOD_TOKEN}" or fake.mode == "auth":
                    return self.answer(401, {"success": False, "errors": [{"code": 10000, "message": "Authentication error"}]})
                if not self.path.startswith(f"/client/v4/accounts/{ACCOUNT}/ai/run/@cf/black-forest-labs/flux-2-klein"):
                    return self.answer(404, {"success": False, "errors": [{"code": 7003, "message": "Could not route to /ai/run"}]})
                if fake.mode == "limit":
                    return self.answer(429, {"success": False, "errors": [{"code": 4006, "message": "you have used up your daily free allocation of 10,000 neurons"}]})
                if fake.mode == "error500" or (fake.mode == "flaky" and n % 2 == 1):
                    return self.answer(500, {"success": False, "errors": [{"code": 3043, "message": "Internal server error"}]})
                msg = BytesParser(policy=HTTP).parsebytes(
                    f"Content-Type: {self.headers.get('Content-Type')}\r\n\r\n".encode() + body)
                if not msg.is_multipart():
                    return self.answer(400, {"success": False, "errors": [{"code": 5006, "message": "multipart form data required"}]})
                fields, images = {}, {}
                for part in msg.iter_parts():
                    name = part.get_param("name", header="content-disposition")
                    data = part.get_payload(decode=True) or b""
                    if part.get_filename():
                        images[name] = data
                    else:
                        fields[name] = data.decode("utf-8")
                req = {"path": self.path, "fields": fields,
                       "images": {k: {"bytes": len(v), "size": png_size(v), "data": v} for k, v in images.items()},
                       "time": time.time()}
                with fake.lock:
                    fake.requests.append(req)
                if "prompt" not in fields:
                    return self.answer(400, {"success": False, "errors": [{"code": 5006, "message": "prompt is required"}]})
                bad = [k for k in images if k not in {f"input_image_{i}" for i in range(4)}]
                if bad or len(images) > 4:
                    return self.answer(400, {"success": False, "errors": [{"code": 5006, "message": f"bad image fields {bad}"}]})
                for k, v in images.items():
                    size = png_size(v)
                    if size and (size[0] >= 512 or size[1] >= 512):
                        return self.answer(400, {"success": False, "errors": [{"code": 5006, "message": "All input images must be smaller than 512x512"}]})
                if fake.mode == "flagged":
                    return self.answer(400, {"success": False, "errors": [{"code": 3030, "message": "Input prompt contains NSFW content."}]})
                w, h = int(fields.get("width", 1024)), int(fields.get("height", 1024))
                if not (256 <= w <= 1920 and 256 <= h <= 1920):
                    return self.answer(400, {"success": False, "errors": [{"code": 5006, "message": "width/height out of range"}]})
                shade = (60 + 37 * n % 160, 80 + 23 * n % 140, 100 + 11 * n % 120)
                image = base64.b64encode(png(w, h, shade)).decode()
                return self.answer(200, {"result": {"image": image}, "success": True, "errors": [], "messages": []})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--delay", type=float, default=0.0)
    a = ap.parse_args()
    f = Fake()
    f.delay = a.delay
    f.start(a.port)
    print(f"Fake Cloudflare at {f.url}  (account {ACCOUNT}, token {GOOD_TOKEN})", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass

"""Tiny local server for the bar-by-bar review page: serves the folder, POST /save writes review.json.

usage: python serve_review.py DIR [PORT]     (binds 127.0.0.1 only)
"""
import json
import sys
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

root = Path(sys.argv[1]).resolve()
port = int(sys.argv[2]) if len(sys.argv) > 2 else 8767


class H(SimpleHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/save":
            self.send_error(404)
            return
        origin = self.headers.get("Origin")
        if origin and origin != f"http://127.0.0.1:{port}" and origin != f"http://localhost:{port}":
            self.send_error(403)  # only the review page itself may save
            return
        n = int(self.headers.get("Content-Length", 0))
        if n > 2_000_000:
            self.send_error(413)
            return
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
            assert isinstance(data, dict) and isinstance(data.get("marks", {}), dict)
        except Exception:  # noqa: BLE001
            self.send_error(400)
            return
        data["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        (root / "review.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok": true}')

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("127.0.0.1", port), partial(H, directory=str(root))).serve_forever()

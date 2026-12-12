"""Local preview server for the FRIDAY dashboard with a mocked backend.

Usage: python3 tests/friday_serve.py [port] [docs_dir]
Open http://127.0.0.1:<port>/friday-next/?code=mockcode&state=mockstate#today
Options: &mock=empty (no records), &mock=fresh (brand-new account), &pepper=ready (budget checked,
assets synced), &fail=action1,action2 (HTTP 502), &delay=ms.
Test-only: injects tests/friday_mock.js and tests/friday_browser_boot.js
into the served index.html. Nothing here is published.
"""
import functools
import http.server
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
INJECT = b'<script src="/__mock/friday_mock.js"></script><script src="/__mock/friday_browser_boot.js"></script>'


class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        if path in ("/__mock/friday_mock.js", "/__mock/friday_browser_boot.js"):
            return self.send_bytes((HERE / path.rsplit("/", 1)[1]).read_bytes(), "text/javascript")
        if path in ("/friday-next/", "/friday-next/index.html"):
            html = (Path(self.directory) / "friday-next/index.html").read_bytes()
            head = html.index(b">", html.index(b"<head")) + 1
            return self.send_bytes(html[:head] + INJECT + html[head:], "text/html; charset=utf-8")
        return super().do_GET()

    def send_bytes(self, data, kind):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    docs = sys.argv[2] if len(sys.argv) > 2 else str(HERE.parent / "docs")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Handler, directory=docs))
    print(f"FRIDAY mock preview on http://127.0.0.1:{port}/friday-next/?code=mockcode&state=mockstate")
    server.serve_forever()

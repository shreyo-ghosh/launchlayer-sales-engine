"""Local-only HTTP lab, no dependencies, secrets or external services."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/", "/health"):
            status, body = 200, b"LaunchLayer incident lab: healthy\n"
        else:
            status, body = 404, b"Not found\n"
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    with ThreadingHTTPServer(("0.0.0.0", 8000), Handler) as server:
        print("Lab listening on port 8000", flush=True)
        server.serve_forever()

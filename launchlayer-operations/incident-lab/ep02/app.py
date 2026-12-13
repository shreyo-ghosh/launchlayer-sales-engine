"""Local Linux listener lab. Standard library only."""
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"listener healthy\n")

if __name__ == "__main__":
    port=int(os.environ.get("LAB_PORT","8001"))
    with ThreadingHTTPServer(("127.0.0.1",port),Handler) as server:
        print(f"Listening on {port}",flush=True)
        server.serve_forever()

"""Offline HTTP contract test; not a Docker networking acceptance test."""
import importlib.util
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from http.server import ThreadingHTTPServer

PATH = Path(__file__).resolve().parents[1] / "launchlayer-operations" / "incident-lab" / "ep01" / "app.py"
spec = importlib.util.spec_from_file_location("r12_incident_app", PATH)
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class IncidentLabTests(unittest.TestCase):
    def test_health_and_missing_route(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), app.Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = "http://127.0.0.1:" + str(server.server_port)
            try:
                with urllib.request.urlopen(url + "/health", timeout=3) as response:
                    self.assertEqual(response.status, 200)
                    self.assertIn(b"healthy", response.read())
                with self.assertRaises(urllib.error.HTTPError) as err:
                    urllib.request.urlopen(url + "/missing", timeout=3)
                self.assertEqual(err.exception.code, 404)
                err.exception.close()
            finally:
                server.shutdown()
                thread.join(timeout=3)

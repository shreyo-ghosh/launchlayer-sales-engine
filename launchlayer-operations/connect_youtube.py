"""Run locally. Google prompts the channel owner in the default browser."""
import base64
import argparse
import hashlib
import json
import secrets
import subprocess
import tempfile
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlencode, parse_qs, urlsplit
from urllib.request import Request, urlopen

ACCOUNT_HASH = "f2e100ac81b307d8821f06c4aa046688e17ff005b52d7b691b4f13eb47c61b14"
CHANNEL = "UCOafZATka7QRig0GFKX9n6w"


def save_credentials(aws, config, renew):
    name = "/launchlayer/youtube/oauth"
    args = ["ssm", "put-parameter", "--name", name, "--type", "SecureString", "--tier", "Standard"]
    if renew:
        old = json.loads(subprocess.check_output(aws + ["ssm", "get-parameter", "--name", name,
                                                       "--with-decryption", "--output", "json"]))["Parameter"]
        if old["Type"] != "SecureString" or json.loads(old["Value"])["client_id"] != config["client_id"]:
            raise SystemExit("Existing parameter does not match this OAuth client. Nothing changed.")
        args.append("--overwrite")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/"secret"
        path.write_bytes(json.dumps(config).encode())
        saved = subprocess.run(aws + args + ["--value", "file://"+str(path)], capture_output=True)
        if saved.returncode:
            raise SystemExit("Credential save failed. Check AWS permissions and renewal mode.")


def connect(renew=False):
    client = json.loads((Path.home()/"Downloads/launchlayer-youtube.json").read_text(encoding="utf8"))["installed"]
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            params = parse_qs(url.query)
            if url.path != "/" or params.get("state") != [state]:
                return self.send_error(400)
            result["code"] = params.get("code", [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Return to FRIDAY for channel verification. You can close this tab.")

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        redirect = f"http://127.0.0.1:{server.server_port}/"
        auth = dict(client_id=client["client_id"], response_type="code", redirect_uri=redirect,
                    scope="https://www.googleapis.com/auth/youtube.force-ssl", state=state,
                    code_challenge=challenge, code_challenge_method="S256", access_type="offline", prompt="consent")
        webbrowser.open("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(auth))
        server.timeout = 5
        deadline = time.monotonic()+420
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if not result.get("code"):
        raise SystemExit("Authorization cancelled or timed out.")
    config = dict(client_id=client["client_id"], client_secret=client["client_secret"])
    payload = urlencode(dict(config, code=result["code"], code_verifier=verifier,
                             redirect_uri=redirect, grant_type="authorization_code")).encode()
    with urlopen("https://oauth2.googleapis.com/token", payload, timeout=12) as response:
        token = json.load(response)
    request = Request("https://www.googleapis.com/youtube/v3/channels?part=id&mine=true",
                      headers={"Authorization": "Bearer " + token["access_token"]})
    with urlopen(request, timeout=12) as response:
        if [i["id"] for i in json.load(response)["items"]] != [CHANNEL]:
            raise SystemExit("Different channel selected. Nothing stored.")
    config["refresh_token"] = token["refresh_token"]
    aws = ["aws", "--region", "ap-south-1"]
    identity = json.loads(subprocess.check_output(aws+["sts","get-caller-identity","--output","json"]))
    if ":user/" not in identity["Arn"] or hashlib.sha256(identity["Account"].encode()).hexdigest() != ACCOUNT_HASH:
        raise SystemExit("Unexpected AWS identity.")
    save_credentials(aws, config, renew)
    print("Verified Launch Layer and stored its OAuth credentials in Mumbai.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--renew", action="store_true", help="Replace the same client's expired authorization")
    connect(parser.parse_args().renew)

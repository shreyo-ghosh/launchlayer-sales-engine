"""Loopback dashboard and the scheduled manager's instruction inbox."""
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import ledger

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1:8769"
TEAM = [line.split("|")[1:4] for line in (ROOT / "team.md").read_text(encoding="utf-8").splitlines()
        if line.startswith("| ") and not line.startswith(("| Call sign", "| ---"))]
TEAM = [[field.strip() for field in row] for row in TEAM]


def inbox(action, data):
    with closing(sqlite3.connect(ROOT / "instructions.sqlite3", timeout=5)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS instructions(
            id INTEGER PRIMARY KEY, agent TEXT, message TEXT, created TEXT,
            status TEXT DEFAULT 'queued', outcome TEXT DEFAULT '')""")
        db.execute("BEGIN IMMEDIATE")
        if "channel" not in {row["name"] for row in db.execute("PRAGMA table_info(instructions)")}:
            db.execute("ALTER TABLE instructions ADD COLUMN channel TEXT DEFAULT 'LinkedIn'")
        if action == "queue":
            channel = data["channel"]
            if channel not in [*ledger.CHANNELS.values(), "All channels"]:
                raise ValueError("Invalid channel")
            message = data["message"].strip()
            if data["agent"] not in [row[0] for row in TEAM] or not 1 <= len(message) <= 1000:
                raise ValueError("Choose a team member and enter 1 to 1000 characters")
            if not db.execute("SELECT 1 FROM instructions WHERE agent=? AND message=? AND channel=? AND status='queued'",
                              (data["agent"], message, channel)).fetchone():
                db.execute("INSERT INTO instructions(agent,message,created,channel) VALUES(?,?,?,?)",
                           (data["agent"], message, datetime.now(ledger.IST).isoformat(), channel))
        elif action in ("cancel", "done", "blocked"):
            outcome = data.get("outcome", "").strip()
            if action != "cancel" and not outcome:
                raise ValueError("An outcome is required")
            updated = db.execute("UPDATE instructions SET status=?,outcome=? WHERE id=? AND status='queued'",
                                 ("cancelled" if action == "cancel" else action, outcome, int(data["id"])))
            if not updated.rowcount:
                raise ValueError("Instruction already closed or missing")
        return [dict(row) for row in db.execute(
            "SELECT * FROM instructions ORDER BY status='queued' DESC, id DESC")]


def snapshot():
    schedules = (Path.home() / ".codex/automations").glob("*/automation.toml")
    import tomllib
    config = {}
    for schedule in schedules:
        candidate = tomllib.loads(schedule.read_text(encoding="utf-8"))
        if candidate.get("name") == "Nick Fury · LaunchLayer social and sales review":
            config = candidate
            break
    notes = sorted(ROOT.glob("20??-??-??.md"), reverse=True)
    return dict(team=TEAM, orders=inbox("list", {}), status=config.get("status", "UNKNOWN"),
                posts=[dict(item, channel=name) for page, name in ledger.CHANNELS.items()
                       for item in ledger.run({"action":"review","page":page})],
                journal=notes[0].read_text(encoding="utf-8") if notes else "No review yet")


class Dashboard(BaseHTTPRequestHandler):
    def respond(self, body, code=200, mime="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.headers.get("Host") != HOST:
            return self.send_error(403)
        if self.path == "/":
            return self.respond((ROOT / "friday.html").read_bytes(), mime="text/html")
        if self.path == "/status":
            return self.respond(snapshot())
        self.send_error(404)

    def do_POST(self):
        if (self.headers.get("Host") != HOST or self.headers.get("Origin") != "http://" + HOST
                or self.headers.get("Content-Type") != "application/json" or self.path not in ("/queue", "/cancel")):
            return self.send_error(403)
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size <= 12000:
                raise ValueError("Invalid request size")
            self.respond(inbox(self.path[1:], json.loads(self.rfile.read(size))))
        except (TypeError, ValueError, AttributeError, KeyError):
            self.respond({"error":"Check the instruction or refresh its status."}, 400)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        ThreadingHTTPServer(("127.0.0.1", 8769), Dashboard).serve_forever()
    else:
        command = sys.argv[1]
        args = json.load(sys.stdin) if command != "list" else {}
        print(json.dumps(inbox(command, args), ensure_ascii=False))

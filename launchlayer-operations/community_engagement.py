"""Operation Community Growth: private review ledger, no platform write capability."""
import argparse
import hashlib
import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

IST = timezone(timedelta(hours=5, minutes=30))
BATCH_LIMIT = 5
FIELDS = ("platform", "account", "target_url", "creator", "title", "evidence_url",
          "evidence_note", "evidence_status", "text")

def canonical_target(platform, url):
    p = urlsplit(url)
    if p.scheme != "https" or p.username or p.password or p.port or p.fragment:
        raise ValueError("HTTPS native post URL required")
    if platform == "youtube" and p.hostname in {"www.youtube.com", "youtube.com", "m.youtube.com"}:
        if p.path == "/watch":
            video = parse_qs(p.query).get("v", [])
            ident = video[0] if len(video) == 1 else ""
        else:
            ident = p.path.removeprefix("/shorts/").strip("/") if p.path.startswith("/shorts/") else ""
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", ident):
            return f"https://www.youtube.com/watch?v={ident}"
    if platform == "instagram" and p.hostname in {"www.instagram.com", "instagram.com"}:
        match = re.fullmatch(r"/(?:reel|p)/([A-Za-z0-9_-]{5,40})/?", p.path)
        if match:
            # Canonical identity across /p and /reel aliases.
            return f"https://www.instagram.com/p/{match[1]}/"
    raise ValueError("Target must be a specific native YouTube video or Instagram post")

def normalize(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))

def digest(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()

def candidate(raw):
    if set(raw) != set(FIELDS) or any(not isinstance(raw[k], str) or not raw[k].strip() for k in FIELDS):
        raise ValueError("Complete candidate evidence, account and exact comment text required")
    d = {k: raw[k].strip() for k in FIELDS}
    limits = {"platform": 16, "account": 100, "target_url": 500, "creator": 100,
              "title": 300, "evidence_url": 500, "evidence_note": 1000,
              "evidence_status": 30, "text": 500}
    if any(len(d[k]) > limits[k] for k in FIELDS):
        raise ValueError("Field exceeds pilot length limit")
    if d["platform"] not in ("youtube", "instagram") or not re.fullmatch(r"@[\w.\-]+", d["account"]):
        raise ValueError("Explicit platform and brand handle required")
    d["target_url"] = canonical_target(d["platform"], d["target_url"])
    if d["evidence_status"] not in ("public_index", "native_read"):
        raise ValueError("Public source check required; no fabricated evidence")
    if urlsplit(d["evidence_url"]).scheme != "https" or not urlsplit(d["evidence_url"]).hostname:
        raise ValueError("Valid evidence URL required")
    n = normalize(d["text"])
    if len(n.split()) < 8 or re.search(r"https?\s*:|www\.|\b(?:[a-z0-9-]+\.)+(?:com|in|net|org|io|tech)\b", d["text"], re.I):
        raise ValueError("Use a substantive, link-free contribution")
    if re.search(r"\b(sub for sub|sub4sub|follow for follow|follow me|check out (?:my|our) channel|subscribe to (?:my|our)|dm me|visit (?:my|our)|like my video)\b", n):
        raise ValueError("Promotional or reciprocal engagement is not eligible")
    fingerprint = digest(json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    return d, fingerprint, digest(n)

class Ledger:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        # The caller must place the database in an owner-private directory, never a Git repo.
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("""CREATE TABLE IF NOT EXISTS queue(
            fingerprint TEXT PRIMARY KEY, payload TEXT NOT NULL, platform TEXT NOT NULL,
            account TEXT NOT NULL, target TEXT NOT NULL, creator TEXT NOT NULL,
            text_hash TEXT NOT NULL UNIQUE, state TEXT NOT NULL,
            reserved_day TEXT, evidence TEXT, created_at TEXT NOT NULL,
            UNIQUE(platform, account, target))""")

    def close(self):
        self.db.close()

    def stage(self, items):
        if not isinstance(items, list) or not 1 <= len(items) <= BATCH_LIMIT:
            raise ValueError("Review 1–5 candidates at a time")
        vetted = [candidate(x) for x in items]
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for d, fp, th in vetted:
                self.db.execute("INSERT INTO queue VALUES(?,?,?,?,?,?,?, 'draft',NULL,NULL,?)",
                                (fp, json.dumps(d, ensure_ascii=False), d["platform"],
                                 d["account"].casefold(), d["target_url"], d["creator"].casefold(),
                                 th, datetime.now(IST).isoformat()))
            self.db.execute("COMMIT")
        except sqlite3.IntegrityError as exc:
            self.db.execute("ROLLBACK")
            raise ValueError("Duplicate target or text; no batch entries staged") from exc
        except Exception:
            self.db.execute("ROLLBACK")
            raise
        return [fp for _, fp, _ in vetted]

    def review(self, fingerprint, *, owner_confirmed, source_checked, technical_checked):
        if not (owner_confirmed is True and source_checked is True and technical_checked is True):
            raise ValueError("Explicit owner approval, native target check and technical review required")
        cur = self.db.execute("UPDATE queue SET state='approved' WHERE fingerprint=? AND state='draft'",
                              (fingerprint,))
        if cur.rowcount != 1:
            raise ValueError("Only exact staged drafts can be approved")

    def reserve(self, fingerprint, *, today=None):
        # Manual posting handoff only; no browser, HTTP, API or credentials in this module.
        day = today or datetime.now(IST).date().isoformat()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            r = self.db.execute("SELECT * FROM queue WHERE fingerprint=? AND state='approved'", (fingerprint,)).fetchone()
            if not r:
                raise ValueError("Only a separately approved candidate can be reserved")
            count = self.db.execute("SELECT COUNT(*) FROM queue WHERE reserved_day=?", (day,)).fetchone()[0]
            if count >= BATCH_LIMIT:
                raise ValueError("Daily pilot limit reached")
            if self.db.execute("SELECT 1 FROM queue WHERE reserved_day=? AND platform=? AND creator=?",
                               (day, r["platform"], r["creator"])).fetchone():
                raise ValueError("Only one contribution per creator per platform per day")
            self.db.execute("UPDATE queue SET state='reserved', reserved_day=? WHERE fingerprint=?", (day, fingerprint))
            self.db.execute("COMMIT")
            return json.loads(r["payload"])
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    def record(self, fingerprint, outcome, evidence):
        if outcome not in ("reported_posted", "uncertain", "not_posted") or not evidence.strip() or len(evidence) > 500:
            raise ValueError("Record an observed/manual outcome and bounded evidence")
        # reported_posted is an operator report, not a verified provider receipt.
        cur = self.db.execute("UPDATE queue SET state=?, evidence=? WHERE fingerprint=? AND state='reserved'",
                              (outcome, evidence, fingerprint))
        if cur.rowcount != 1:
            raise ValueError("Only reserved items may record an outcome. Never automatically retry.")

    def list(self):
        return [{"fingerprint": r["fingerprint"], "state": r["state"],
                 "reserved_day": r["reserved_day"], "outcome_evidence": r["evidence"],
                 **json.loads(r["payload"])}
                for r in self.db.execute("SELECT * FROM queue ORDER BY created_at,fingerprint")]

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", required=True, help="private persistent SQLite path outside Git")
    subs = p.add_subparsers(dest="command", required=True)
    stage = subs.add_parser("stage")
    stage.add_argument("--candidates", required=True)
    subs.add_parser("list")
    approve = subs.add_parser("approve")
    approve.add_argument("fingerprint")
    for flag in ("owner-confirmed", "source-checked", "technical-checked"):
        approve.add_argument("--" + flag, action="store_true")
    reserve = subs.add_parser("reserve")
    reserve.add_argument("fingerprint")
    outcome = subs.add_parser("record")
    outcome.add_argument("fingerprint")
    outcome.add_argument("outcome", choices=["reported_posted","uncertain","not_posted"])
    outcome.add_argument("--evidence", required=True)
    a = p.parse_args()
    ledger = Ledger(a.db)
    try:
        if a.command == "stage":
            result = ledger.stage(json.loads(Path(a.candidates).read_text(encoding="utf-8")))
        elif a.command == "list":
            result = ledger.list()
        elif a.command == "approve":
            ledger.review(a.fingerprint, owner_confirmed=a.owner_confirmed,
                          source_checked=a.source_checked, technical_checked=a.technical_checked)
            result = "approved for manual handoff"
        elif a.command == "reserve":
            result = ledger.reserve(a.fingerprint)
        else:
            ledger.record(a.fingerprint, a.outcome, a.evidence)
            result = a.outcome
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError, sqlite3.Error) as exc:
        p.exit(2, f"STOP: {exc}\n")
    finally:
        ledger.close()

if __name__ == "__main__":
    main()

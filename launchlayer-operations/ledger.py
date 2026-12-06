"""Channel-isolated publishing, engagement and measurement records."""
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


IST = timezone(timedelta(hours=5, minutes=30))
PAGE = "linkedin-143744064"
CHANNELS = {PAGE: "LinkedIn", "instagram-17841476097716229": "Instagram",
            "youtube-UCOafZATka7QRig0GFKX9n6w": "YouTube"}
DB = Path(__file__).with_name("actions.sqlite3")
CHECKPOINTS = (24, 72, 168)
METRICS = ("impressions", "clicks", "comments", "reactions", "reposts", "qualified", "bookings", "wins")
METRICS += ("views", "likes", "saves", "shares", "subscribers", "watch_seconds", "reach")


def measure(db, data, now):
    group = required(data, "group")
    post = db.execute(
        "SELECT at_ist FROM actions WHERE kind='post' AND state='published' AND group_id=?",
        (group,),
    ).fetchone()
    if post is None or instant(post["at_ist"]) > now:
        raise ValueError("Verify publication before measuring")
    values = {key: data.get(key) for key in METRICS}
    for value in values.values():
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError("Counts must be nonnegative integers or null")
    if all(value is None for value in values.values()):
        raise ValueError("Record missing access in the journal instead")
    evidence = required(data, "evidence")
    if any(values[key] for key in ("qualified", "bookings", "wins")):
        required(data, "attribution")
    observation = dict(values, evidence=evidence, attribution=data.get("attribution"))
    db.execute(
        "INSERT INTO observations(group_id, captured, details) VALUES(?,?,?) "
        "ON CONFLICT(group_id, captured) DO UPDATE SET details=excluded.details",
        (group, now.isoformat(), json.dumps(observation)),
    )
    return {"decision": "measured", "group": group, "captured": now.isoformat()}


def experiment(metrics):
    if not metrics:
        return "Collect the first post-level observation."
    if metrics.get("wins") or metrics.get("bookings"):
        return "Repeat the buyer problem and CTA once to test whether the attributed conversion repeats."
    if metrics.get("qualified"):
        return "Answer the buyer's specific decision question and test a consultation CTA."
    if metrics.get("comments"):
        return "Review the actual threads for buyer intent before changing the offer."
    if metrics.get("clicks"):
        return "Check the destination and booking path before changing the hook."
    if metrics.get("views") and metrics.get("comments") == 0:
        return "Keep the topic and test a concrete question in the opening seconds."
    if metrics.get("impressions") and metrics.get("clicks") == metrics.get("comments") == 0:
        return "Test one specific buyer problem with the same audience and response format."
    return "Check reach and missing metrics before drawing a conclusion."


def review(db, now):
    result = []
    for post in db.execute("SELECT * FROM actions WHERE kind='post' ORDER BY at_ist DESC"):
        start = instant(post["at_ist"])
        item = {"group": post["group_id"], "state": post["state"], "at": post["at_ist"],
                "title": post["title"], "posted_id": post["posted_id"]}
        result.append(item)
        if post["state"] != "published":
            item["delivery_check_due"] = now >= start
            continue
        observations = db.execute(
            "SELECT captured, details FROM observations WHERE group_id=? ORDER BY captured",
            (post["group_id"],),
        ).fetchall()
        age = (now - start).total_seconds() / 3600
        item["age_hours"] = round(age, 2)
        item["checkpoints"] = {}
        for hour in CHECKPOINTS:
            due = start + timedelta(hours=hour)
            # Retain actual observation ages. A late first read cannot reconstruct an earlier result.
            end = due + timedelta(hours=16)
            sample = next((row for row in observations if due <= instant(row["captured"]) < end), None)
            if sample:
                item["checkpoints"][hour] = dict(json.loads(sample["details"]), captured=sample["captured"])
            else:
                item["checkpoints"][hour] = "upcoming" if now < due else "due" if now < end else "missed"
        latest = json.loads(observations[-1]["details"]) if observations else None
        if latest:
            latest["captured"] = observations[-1]["captured"]
        item["latest"] = latest
        item["next_test"] = experiment(latest)
    return result


def instant(value):
    when = datetime.fromisoformat(value)
    if when.utcoffset() is None:
        raise ValueError("Include a timezone offset")
    return when.astimezone(IST)


def fingerprint(text):
    normalized = " ".join(text.casefold().split())
    if not normalized:
        raise ValueError("Empty post")
    return hashlib.sha256(normalized.encode()).hexdigest()


def required(data, field):
    value = data.get(field)
    if not isinstance(value, str) or not value.strip() or value.strip() != value:
        raise ValueError(f"Invalid {field}")
    return value


def record(db, data, now):
    if data.get("page") not in CHANNELS:
        raise ValueError("Wrong company")
    action = data["action"]
    if action == "measure":
        return measure(db, data, now)
    if action == "review":
        return review(db, now)
    if action == "list":
        return [dict(row) for row in db.execute("SELECT * FROM actions ORDER BY at_ist")]
    if action == "reply":
        parent = required(data, "parent")
        post = required(data, "post")
        published = db.execute(
            "SELECT 1 FROM actions WHERE kind='post' AND state='published' AND posted_id=?",
            (post,),
        ).fetchone()
        if not published:
            raise ValueError("Reconcile the company post before replying")
        raw = json.dumps([post, parent])
        key = "reply-" + (fingerprint(raw) if data["page"] == PAGE else hashlib.sha256(raw.encode()).hexdigest())
        if db.execute("SELECT 1 FROM actions WHERE id=?", (key,)).fetchone():
            return {"decision": "hold", "reason": "already reserved or answered"}
        db.execute(
            "INSERT INTO actions(id,kind,at_ist,state,posted_id,parent) VALUES(?,?,?,?,?,?)",
            (key, "reply", now.isoformat(), "pending", post, parent),
        )
        return {"decision": "reserved", "id": key}
    if action == "confirm_reply":
        result = db.execute(
            "UPDATE actions SET state='confirmed' WHERE kind='reply' AND id=? AND state='pending'",
            (required(data, "id"),),
        )
        if result.rowcount != 1:
            raise ValueError("No open reply reservation")
        return {"decision": "confirmed"}
    if action not in {"observe", "reserve"}:
        raise ValueError("Unknown action")
    at = instant(data["at"])
    digest = fingerprint(data["text"])
    day = at.date()
    key = "launchlayer-" + CHANNELS[data["page"]].lower() + "-" + day.isoformat()
    if action == "observe":
        group = required(data, "group")
        state = data["state"]
        if state not in {"published", "scheduled"}:
            raise ValueError("Keep uncertain or failed deliveries pending for reconciliation")
        post = required(data, "post") if state == "published" else None
        existing = db.execute(
            "SELECT * FROM actions WHERE kind='post' AND (group_id=? OR posted_id=?)",
            (group, post),
        ).fetchone()
        if not existing:
            existing = db.execute(
                "SELECT * FROM actions WHERE kind='post' AND state='pending' AND digest=?",
                (digest,),
            ).fetchone()
        if existing:
            key = existing["id"]
            if existing["state"] == "published" and existing["posted_id"] != post:
                raise ValueError("Conflicting or stale publication status")
            db.execute(
                "UPDATE actions SET at_ist=?,state=?,digest=?,group_id=?,posted_id=? WHERE id=?",
                (at.isoformat(), state, digest, group, post, key),
            )
        else:
            key = "observed-" + group
            db.execute(
                "INSERT INTO actions(id,kind,at_ist,state,digest,group_id,posted_id) VALUES(?,?,?,?,?,?,?)",
                (key, "post", at.isoformat(), state, digest, group, post),
            )
        db.execute("UPDATE actions SET title=? WHERE id=?", (data["text"].strip().splitlines()[0][:110], key))
        return {"decision": "recorded", "id": key}
    if at <= now or at > instant(data["horizon"]):
        return {"decision": "hold", "reason": "past or outside scheduling horizon"}
    if min(data["monthly_remaining"], data["queue_remaining"]) < 1:
        return {"decision": "hold", "reason": "quota"}
    rows = db.execute("SELECT * FROM actions WHERE kind='post'").fetchall()
    if any(row["state"] != "published" for row in rows):
        return {"decision": "hold", "reason": "reconcile outstanding post first"}
    # When a follow-up depends on another post, use the real delivery time.
    # Late observations still inform the decision without backdating a checkpoint.
    if "learn_from" in data:
        source = required(data, "learn_from")
        prior = next((row for row in rows if row["group_id"] == source), None)
        if prior is None:
            raise ValueError("Unknown source post")
        due = instant(prior["at_ist"]) + timedelta(hours=24)
        if now < due:
            return {"decision": "hold", "reason": "first day still in progress", "due": due.isoformat()}
        observation = db.execute(
            "SELECT details FROM observations WHERE group_id=? AND captured>=? AND captured<=? "
            "ORDER BY captured DESC LIMIT 1", (source, due.isoformat(), now.isoformat()),
        ).fetchone()
        if observation is None:
            return {"decision": "hold", "reason": "review the source post after its first day"}
    if any(row["digest"] == digest or row["id"] == key for row in rows):
        return {"decision": "hold", "reason": "repeated text or slot"}
    dates = [instant(row["at_ist"]).date() for row in rows]
    if day in dates or sum(0 <= (day - other).days < 7 for other in dates) >= 3:
        return {"decision": "hold", "reason": "daily or rolling weekly limit"}
    db.execute(
        "INSERT INTO actions(id,kind,at_ist,state,digest) VALUES(?,?,?,?,?)",
        (key, "post", at.isoformat(), "pending", digest),
    )
    if "learn_from" in data:
        return {"decision": "reserved", "id": key, "source": source,
                "next_test": experiment(json.loads(observation["details"]))}
    return {"decision": "reserved", "id": key}


def run(data, path=None, now=None):
    page = data.get("page")
    if page not in CHANNELS:
        raise ValueError("Unknown LaunchLayer channel")
    path = Path(path or DB)
    if page != PAGE:
        path = path.with_name(CHANNELS[page].lower() + "-" + path.name)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS actions(
                id TEXT PRIMARY KEY, kind TEXT, at_ist TEXT, state TEXT,
                digest TEXT, group_id TEXT UNIQUE, posted_id TEXT, parent TEXT
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS observations(
                group_id TEXT, captured TEXT, details TEXT NOT NULL,
                PRIMARY KEY(group_id, captured)
            )""")
            if "title" not in {row["name"] for row in db.execute("PRAGMA table_info(actions)")}:
                db.execute("ALTER TABLE actions ADD COLUMN title TEXT")
            return record(db, data, now or datetime.now(IST))
    finally:
        db.close()


if __name__ == "__main__":
    print(json.dumps(run(json.load(sys.stdin)), indent=2))

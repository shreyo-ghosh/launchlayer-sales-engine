"""AWS manager and authenticated FRIDAY inbox. No model or desktop dependency."""
import hashlib
import hmac
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
GUIDE = Path(__file__).with_name("team.md")
if not GUIDE.exists():
    GUIDE = GUIDE.parent.parent / "launchlayer-operations" / "team.md"
TEAM = [[x.strip() for x in line.split("|")[1:4]]
        for line in GUIDE.read_text(encoding="utf8").splitlines()
        if line.startswith("| ") and not line.startswith(("| Call sign", "| ---"))]
PAGES = {"LinkedIn": "linkedin-143744064", "Instagram": "instagram-17841476097716229",
         "YouTube": "youtube-UCOafZATka7QRig0GFKX9n6w"}
TOPICS = [
    ("rollback", "Before a release, name the rollback owner, define a failure signal and rehearse recovery in staging.",
     "https://docs.aws.amazon.com/wellarchitected/latest/reliability-pillar/rel_tracking_change_management_automated_changemgmt.html"),
    ("cloud cost", "Start with the service driving the increase. Compare usage by region and tag before resizing anything.",
     "https://docs.aws.amazon.com/cost-management/latest/userguide/ce-filtering.html"),
    ("containers", "A running container can still fail requests. Separate readiness from liveness and test both under load.",
     "https://kubernetes.io/docs/concepts/configuration/liveness-readiness-startup-probes/")]


def read(url, headers=None):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=3) as res:
        return res.read(1500000)


def delivery(post, key):
    if not re.fullmatch("[a-f0-9]{24}", post["group"]):
        raise ValueError()
    result = json.loads(read("https://api.publora.com/api/v1/get-post/" + post["group"],
                             {"x-publora-key": key}))
    if (result.get("success") and result.get("postGroupId") == post["group"]
            and result.get("platforms") == [PAGES[post["channel"]]]
            and result.get("status") in ("published", "scheduled", "failed")):
        return result["status"]
    raise ValueError()


def review(data, now, key):
    today = now.date().isoformat()
    lines = [now.strftime("%d %b %Y · %H:%M IST"), "Research · AWS DevOps Blog"]
    try:
        article = ET.fromstring(read("https://aws.amazon.com/blogs/devops/feed/")).find("./channel/item")
        lines.append(article.findtext("title") + " · " + article.findtext("pubDate") + "\n" + article.findtext("link"))
    except Exception:
        lines.append("Feed unavailable. Using reference library.")
    for p in data["posts"]:
        if p["state"] == "scheduled" and key:
            try:
                p["state"] = delivery(p, key)
                p["verified"] = now.isoformat()
            except Exception:
                lines.append(p["channel"] + " · delivery verification unavailable")
        p["delivery_check_due"] = p["state"] == "scheduled" and datetime.fromisoformat(p["at"]) <= now
    if not key:
        lines.append("Publora key unavailable. Queue is last known only.")
    for order in data["orders"]:
        if order["status"] != "queued":
            continue
        topic = next((t for t, _, _ in TOPICS if t in order["message"].lower()), None)
        if topic and order["message"].lower().strip() == "focus " + topic:
            for channel in PAGES:
                if order["channel"] in (channel, "All channels"):
                    data.setdefault("focus", {})[channel] = topic
            order.update(status="done", outcome="Editorial focus set to " + topic)
        else:
            order.update(status="blocked", outcome="Supported commands: focus rollback, focus containers, focus cloud cost.")
    for i, channel in enumerate(PAGES):
        posts = [p for p in data["posts"] if p["channel"] == channel]
        lines.append("\n" + channel)
        for p in posts:
            lines.append(("Verification due" if p["delivery_check_due"] else p["state"]) + " · " + p["title"])
        measured = [p for p in posts if (p.get("latest") or {}).get("qualified") is not None and p.get("topic")]
        winner = max(measured, key=lambda p: p["latest"]["qualified"], default={})
        preferred = data.get("focus", {}).get(channel) or (winner.get("topic") if winner.get("latest", {}).get("qualified") else None)
        topic, tip, url = next((item for item in TOPICS if item[0] == preferred), TOPICS[(now.toordinal()+i) % len(TOPICS)])
        hook = ["Agency delivery leads, what would you check before the next client handover?",
                "Save this production check for your next deployment.",
                "Pause before the reveal. What would you check first?"][i]
        lines.extend(["Next draft · " + topic, hook + " " + tip + " What is blocking your team?", url,
                      "Test the opening question. Compare qualified inquiries at 72 hours." if not preferred else "Selected focus · " + topic])
    lines.append("\nUnmeasured engagement and revenue are unknown. Drafts have not been submitted.")
    data.update(journal="\n".join(lines), status="AWS · reviewed " + now.strftime("%d %b %H:%M IST"))
    data.setdefault("history", {})[today] = data["journal"]
    data["history"] = dict(sorted(data["history"].items())[-7:])


def reply(status, value):
    return {"statusCode": status, "headers": {"content-type": "application/json", "cache-control": "no-store"},
            "body": json.dumps(value, ensure_ascii=False)}


def handler(event, context):
    import boto3
    now = datetime.now(IST)
    http = "requestContext" in event
    if http:
        token = event.get("headers", {}).get("authorization", "").removeprefix("Bearer ")
        if not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), os.environ["ACCESS_HASH"]):
            return reply(401, {})
        try:
            event = json.loads(event["body"])
            if not isinstance(event, dict) or event.get("action") not in ("status", "queue", "cancel"):
                return reply(400, {})
        except (ValueError, KeyError, TypeError):
            return reply(400, {})
    table = boto3.resource("dynamodb").Table(os.environ["TABLE"])
    item = table.get_item(Key={"pk": "friday#manager"}, ConsistentRead=True).get("Item", {})
    rev = int(item.get("rev", 0))
    data = json.loads(item.get("data", '{"posts":[],"orders":[],"journal":"","status":"Waiting for review"}'))
    action = event["action"]
    if action == "status":
        return reply(200, dict(data, team=TEAM))
    if action == "seed" and not http and not data["posts"]:
        data["posts"] = event["posts"]
    elif action == "review" and not http:
        try:
            key = boto3.client("ssm").get_parameter(Name="/launchlayer/publora/secure-key", WithDecryption=True)["Parameter"]["Value"]
        except Exception:
            key = None
        review(data, now, key)
    elif action == "queue":
        msg = event.get("message")
        if (not isinstance(msg, str) or not 0 < len(msg.strip()) <= 1000 or event.get("agent") not in [r[0] for r in TEAM]
                or event.get("channel") not in [*PAGES, "All channels"]):
            return reply(400, {})
        if len([o for o in data["orders"] if o["status"] == "queued"]) >= 20:
            return reply(409, {})
        data["orders"].insert(0, dict(id=rev+1, channel=event["channel"], message=msg.strip(), agent=event["agent"],
                                      status="queued", created=now.isoformat()))
        data["orders"] = data["orders"][:50]
    elif action == "cancel":
        order = next((o for o in data["orders"] if o["id"] == event.get("id") and o["status"] == "queued"), None)
        if not order:
            return reply(409, {})
        order["status"] = "cancelled"
    else:
        return reply(400, {})
    table.put_item(Item={"pk": "friday#manager", "rev": rev+1, "data": json.dumps(data, ensure_ascii=False)},
                   ConditionExpression="attribute_not_exists(pk) OR rev = :old", ExpressionAttributeValues={":old": rev})
    return reply(200, {"revision": rev+1})

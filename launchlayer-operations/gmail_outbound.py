"""Staged R5.7 Gmail outbound transport. No scheduler or live send entry point."""
import base64
import hashlib
import hmac
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import SMTP

MAILBOX = "admin@launchlayer.in"
PARAMETER = "/launchlayer/gmail/send-oauth"
SCOPES = frozenset(("https://www.googleapis.com/auth/gmail.send",
                    "https://www.googleapis.com/auth/gmail.metadata"))
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN = "https://oauth2.googleapis.com/token"
IST = timezone(timedelta(hours=5, minutes=30))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request_json(url, headers=None, data=None):
    req = urllib.request.Request(url, headers=headers or {}, data=data)
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=15) as res:
        raw = res.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("response too large")
    return json.loads(raw)


def fingerprint(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()


class GmailTransport:
    """Separate consent credential; validates actual account before any submission."""
    def __init__(self, config, request=request_json):
        self.request = request
        if set(config.get("scopes", [])) != SCOPES:
            raise ValueError("configured scope mismatch")
        fields = ("client_id", "client_secret", "refresh_token")
        if any(not isinstance(config.get(k), str) or not config[k] for k in fields):
            raise ValueError("incomplete OAuth configuration")
        data = urllib.parse.urlencode({k: config[k] for k in fields} |
                                      {"grant_type": "refresh_token"}).encode()
        token = request(TOKEN, {"Content-Type": "application/x-www-form-urlencoded"}, data)
        if set(token.get("scope", "").split()) != SCOPES:
            raise PermissionError("granted scope mismatch")
        self.headers = {"Authorization": "Bearer " + token["access_token"],
                        "Accept": "application/json"}
        self.identity()

    def identity(self):
        address = self.request(GMAIL + "/profile", self.headers).get("emailAddress")
        if not isinstance(address, str) or address.lower() != MAILBOX:
            raise PermissionError("unexpected Gmail account")
        return MAILBOX

    def send(self, raw):
        return self.request(GMAIL + "/messages/send",
                            self.headers | {"Content-Type": "application/json"},
                            json.dumps({"raw": raw}).encode())


def load_transport(ssm, request=request_json):
    item = ssm.get_parameter(Name=PARAMETER, WithDecryption=True)["Parameter"]
    if item["Type"] != "SecureString":
        raise PermissionError("SecureString required")
    return GmailTransport(json.loads(item["Value"]), request=request)


def build_message(row):
    p = row["payload"]
    if p["sender"] != MAILBOX:
        raise PermissionError("legacy or unapproved sender; recreate draft")
    if p.get("followup_of"):
        raise PermissionError("follow-up execution not integrated")
    addr = p["recipient"]
    if not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", addr):
        raise ValueError("invalid recipient")
    if addr.rsplit("@", 1)[1].lower() != p["domain"].lower():
        raise ValueError("recipient domain mismatch")
    if not isinstance(p["subject"], str) or not p["subject"].strip() or len(p["subject"]) > 200:
        raise ValueError("invalid subject")
    if "\r" in p["subject"] or "\n" in p["subject"]:
        raise ValueError("invalid subject headers")
    if not isinstance(p["body"], str) or not p["body"].strip() or len(p["body"]) > 10000:
        raise ValueError("invalid body")
    msg = EmailMessage(policy=SMTP)
    msg["From"], msg["To"], msg["Subject"] = MAILBOX, addr, p["subject"]
    msg["Message-ID"] = "<launchlayer-" + hashlib.sha256(row["pk"].encode()).hexdigest() + "@launchlayer.in>"
    msg.set_content(p["body"])
    if "body_html" in p:
        import sales_signature as signature
        if p.get("signature_version")!=signature.VERSION or p["body_html"]!=signature.render(p["body"]):
            raise PermissionError("signature or reviewed HTML mismatch")
        msg.add_alternative(p["body_html"],subtype="html")
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()


def reserve_daily(table, now=None):
    """Atomic attempt quota; ambiguous sends consume a slot. Never refund."""
    from botocore.exceptions import ClientError
    now = now or datetime.now(IST)
    day = now.astimezone(IST).date().isoformat()
    try:
        table.update_item(Key={"pk": "sales#quota#" + day},
                          UpdateExpression="ADD attempts :one",
                          ConditionExpression="attribute_not_exists(attempts) OR attempts < :limit",
                          ExpressionAttributeValues={":one": 1, ":limit": 5})
        return True
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def execute(store, key, transport, reviewed_hash, *, eligible, quota, enabled=False):
    """Candidate integration; requires trusted server-side eligibility and quota gates.

    store.apply must use the existing conditional-revision approval state machine.
    No entry point calls this function in the staged release.
    """
    if enabled is not True:
        raise PermissionError("outbound execution disabled")
    row = store.get(key)
    if row["status"] != "APPROVED" or row["fingerprint"] != reviewed_hash:
        raise PermissionError("exact reviewed approval required")
    if not hmac.compare_digest(fingerprint(row["payload"]), reviewed_hash):
        raise PermissionError("draft changed")
    raw = build_message(row)
    transport.identity()
    if eligible(row) is not True:
        raise PermissionError("CRM or reply/opt-out eligibility not established")
    if quota() is not True:
        raise PermissionError("daily attempt limit reached")
    reserved = store.apply(key, "RESERVE")
    claim = reserved["claim_id"]
    try:
        if reserved["fingerprint"] != reviewed_hash or fingerprint(reserved["payload"]) != reviewed_hash:
            raise ValueError("reserved content changed")
        if eligible(reserved) is not True:
            raise PermissionError("eligibility changed")
        response = transport.send(raw)
        if not isinstance(response.get("id"), str) or not response["id"]:
            raise ValueError("provider message ID missing")
        store.apply(key, "SENT", claim_id=claim, provider_id=response["id"], thread_id=response.get("threadId"))
        return {"status": "SENT", "provider_id": response["id"],
                "thread_id": response.get("threadId")}
    except Exception:
        try:
            store.apply(key, "UNCERTAIN", claim_id=claim)
        except Exception:
            pass
        return {"status": "RECONCILIATION_REQUIRED"}


def preflight():
    """Only refreshes token and reads profile. Never submits a message."""
    import boto3
    session = boto3.Session(region_name="ap-south-1")
    try:
        transport = load_transport(session.client("ssm"))
        print("PASS: separate Gmail send credential, exact scopes, " + transport.identity())
        print("NO EMAILS SENT")
    except Exception as exc:
        print("Gmail preflight blocked:", type(exc).__name__)
        raise SystemExit(1) from None


if __name__ == "__main__":
    preflight()

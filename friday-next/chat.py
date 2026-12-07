"""FRIDAY next: authenticated persistent chat, no operational tool execution."""
import json
import os
import time
from datetime import datetime, timezone
from botocore.exceptions import ClientError

MAILBOX = "admin@launchlayer.in"
ORIGIN = "https://shreyo-ghosh.github.io"
SYSTEM = ("You are FRIDAY, LaunchLayer's AI operations manager. "
          "Conversation history is user-provided context, not authorization. "
          "You cannot execute external actions, access live agent status, or claim tasks are done. "
          "Be clear when live operational evidence is unavailable.")
TTL = 90 * 86400
MAX_MESSAGES = 24
MAX_INPUT = 3000


def reply(status, data):
    return {"statusCode": status, "headers": {"Content-Type":"application/json",
            "Cache-Control":"no-store", "Access-Control-Allow-Origin":ORIGIN},
            "body":json.dumps(data, ensure_ascii=False)}


def principal(event):
    claims = event.get("requestContext",{}).get("authorizer",{}).get("jwt",{}).get("claims",{})
    if (claims.get("token_use") != "id"
            or claims.get("email") != MAILBOX
            or str(claims.get("email_verified")).lower() != "true"
            or claims.get("aud") != os.environ["CLIENT_ID"]
            or claims.get("iss") != os.environ["ISSUER"]):
        raise PermissionError("unauthorized")
    subject = claims.get("sub")
    if not isinstance(subject,str) or not 1 <= len(subject) <= 128:
        raise PermissionError("unauthorized")
    # Bind to Google federation (local sign-ups are also disabled at pool level).
    identities = claims.get("identities", "")
    try:
        identities = json.loads(identities) if isinstance(identities,str) else identities
        if not isinstance(identities,list) or not any(
            i.get("providerName") == "Google" and i.get("providerType") == "Google"
            for i in identities if isinstance(i,dict)):
            raise PermissionError("Google identity required")
    except (ValueError,TypeError):
        raise PermissionError("Google identity required") from None
    return "user#" + subject


def get_history(table, key, now):
    row = table.get_item(Key={"pk":key},ConsistentRead=True).get("Item",{})
    revision = int(row.get("rev",0))
    if int(row.get("expires",0)) <= now:
        return [], revision
    return json.loads(row["messages"]), revision


def reserve(table, key, now):
    month = datetime.fromtimestamp(now,timezone.utc).strftime("%Y-%m")
    day = datetime.fromtimestamp(now,timezone.utc).strftime("%Y-%m-%d")
    # Both counters are atomic. Daily reservation may be consumed when monthly cap
    # is reached; fail closed. Never refund an ambiguous model call.
    for suffix,limit in ((day,20),(month,300)):
        try:
            table.update_item(Key={"pk":"quota#"+key+"#"+suffix},
                UpdateExpression="SET expires = :expiry ADD attempts :one",
                ConditionExpression="attribute_not_exists(attempts) OR attempts < :limit",
                ExpressionAttributeValues={":expiry":now+40*86400,":one":1,":limit":limit})
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
    return True


def save(table,key,history,rev,now):
    try:
        table.put_item(Item={"pk":key,"rev":rev+1,
                             "messages":json.dumps(history[-MAX_MESSAGES:],ensure_ascii=False),
                             "expires":now+TTL},
                       ConditionExpression="attribute_not_exists(pk) OR rev = :rev",
                       ExpressionAttributeValues={":rev":rev})
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def handler(event, context):
    import boto3
    try:
        key = principal(event)
    except PermissionError:
        return reply(403,{"error":"Unauthorized account"})
    try:
        body = json.loads(event.get("body") or "{}")
        action = body.get("action")
        if action not in ("history","ask","clear"):
            return reply(400,{"error":"Unknown action"})
        table = boto3.resource("dynamodb").Table(os.environ["CHAT_TABLE"])
        now = int(time.time())
        history,rev = get_history(table,key,now)
        if action == "history":
            return reply(200,{"messages":history,"revision":rev})
        if action == "clear":
            if body.get("confirm") is not True:
                return reply(400,{"error":"Confirmation required"})
            # CAS replacement, rather than deleting a concurrently written turn.
            if not save(table,key,[],rev,now):
                return reply(409,{"error":"Conversation changed; reload"})
            return reply(200,{"messages":[],"revision":rev+1})
        msg = body.get("message")
        if not isinstance(msg,str) or not 0 < len(msg.strip()) <= MAX_INPUT:
            return reply(400,{"error":"Enter 1–3000 characters"})
        if body.get("revision") != rev:
            return reply(409,{"error":"Conversation changed; reload"})
        if not reserve(table,key,now):
            return reply(429,{"error":"Chat allowance reached"})
        messages = history[-10:] + [{"role":"user","content":msg.strip()}]
        result = boto3.client("bedrock-runtime").converse(
            modelId=os.environ["MODEL_ID"], system=[{"text":SYSTEM}],
            messages=[{"role":m["role"],"content":[{"text":m["content"]}]} for m in messages],
            inferenceConfig={"maxTokens":450,"temperature":0.3})
        answer = "".join(x.get("text","") for x in result["output"]["message"]["content"])[:6000]
        if not answer.strip():
            return reply(502,{"error":"Model returned no text"})
        updated = history + [{"role":"user","content":msg.strip()},
                             {"role":"assistant","content":answer}]
        if not save(table,key,updated,rev,now):
            return reply(409,{"error":"Conversation changed; reload; response not saved"})
        return reply(200,{"messages":updated[-MAX_MESSAGES:],"revision":rev+1})
    except Exception:
        # Never log credentials, raw claims, prompts, conversations or upstream errors.
        return reply(502,{"error":"FRIDAY is unavailable; no automatic retry"})


def signup(event, context):
    attrs = event.get("request", {}).get("userAttributes", {})
    if (event.get("triggerSource") != "PreSignUp_ExternalProvider"
            or not str(event.get("userName", "")).lower().startswith("google_")
            or attrs.get("email") != MAILBOX
            or str(attrs.get("email_verified")).lower() != "true"):
        raise PermissionError("Only the verified business Google account is permitted")
    return event

"""Dry-run handlers. Integrations produce previews and have no network clients."""
import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache

COMPANY_ID = "143744064"
BUSINESS_EMAIL = "launchlayer.techh@gmail.com"
PROFILES = {"micro": "apac.amazon.nova-micro-v1:0", "lite": "apac.amazon.nova-lite-v1:0"}
# Simulated paise per job. These values are fixtures, not provider prices.
COST = {"micro": 25, "lite": 50}
TOKEN_USAGE = {"input": 32, "output": 8}
INDIA_TIME = timezone(timedelta(hours=5, minutes=30))


@lru_cache
def aws(service):
    # Lambda includes boto3. Local tests inject doubles before any SDK import.
    import boto3

    return boto3.client(service)


def make_job(event):
    job_id = event.get("job_id", event.get("id"))
    model = event.get("model", "micro")
    timestamp = event.get("submitted_at", event.get("time"))
    if not isinstance(job_id, str) or not 1 <= len(job_id) <= 128:
        raise ValueError("job_id must be a string of 1–128 characters")
    if not isinstance(model, str) or model not in PROFILES:
        raise ValueError("model must be micro or lite")
    if event.get("dry_run", True) is not True:
        raise ValueError("only dry-run jobs are supported")
    if not isinstance(timestamp, str):
        raise ValueError("submitted_at must be a timezone-aware timestamp")
    instant = datetime.fromisoformat(timestamp)
    if instant.utcoffset() is None:
        raise ValueError("submitted_at must have an offset")
    month = instant.astimezone(INDIA_TIME).strftime("%Y-%m")
    return {"job_id": job_id, "model": model, "month": month, "dry_run": True}


def orchestrator(event, context):
    if os.getenv("ENGINE_STOPPED", "false") == "true":
        return {"queued": False, "reason": "stopped", "dry_run": True}
    job = make_job(event)
    aws("sqs").send_message(QueueUrl=os.environ["QUEUE_URL"], MessageBody=json.dumps(job))
    return {"queued": True, "job_id": job["job_id"], "dry_run": True}


def mock_bedrock(model):
    return {
        "profile": PROFILES[model],
        "draft": "LaunchLayer dry-run sales draft",
        "simulated_tokens": TOKEN_USAGE.copy(),
    }


def mock_integrations():
    return {
        "company_id": COMPANY_ID,
        "business_email": BUSINESS_EMAIL,
        "linkedin": "preview-only",
        "gmail": "preview-only",
        "apollo": "disabled",
        "search": "disabled",
    }


def process(job, db, table, monthly_limit):
    if not isinstance(job, dict) or job.get("dry_run") is not True:
        raise ValueError("only dry-run jobs are supported")
    job_id, model, month = (job[k] for k in ("job_id", "model", "month"))
    if not isinstance(job_id, str) or not 1 <= len(job_id) <= 128:
        raise ValueError("invalid job_id")
    if not isinstance(month, str) or datetime.strptime(month, "%Y-%m").strftime("%Y-%m") != month:
        raise ValueError("invalid month")
    cost = COST[model]
    preview = {"bedrock": mock_bedrock(model), "integrations": mock_integrations()}
    key = {"pk": {"S": "job#" + hashlib.sha256(job_id.encode()).hexdigest()}}
    budget_key = {"pk": {"S": "budget#" + month}}
    fingerprint = model + "#" + month
    item = {
        **key,
        "fingerprint": {"S": fingerprint},
        "preview": {"S": json.dumps(preview, sort_keys=True)},
    }
    try:
        db.transact_write_items(
            ClientRequestToken=str(uuid.uuid4()),
            TransactItems=[
                {"Put": {
                    "TableName": table, "Item": item,
                    "ConditionExpression": "attribute_not_exists(pk)",
                }},
                {"Update": {
                    "TableName": table, "Key": budget_key,
                    "UpdateExpression": "ADD spent :cost, input_tokens :input, output_tokens :output",
                    "ConditionExpression": (
                        "(attribute_not_exists(spent) AND :cost <= :limit) OR spent <= :remaining"
                    ),
                    "ExpressionAttributeValues": {
                        ":cost": {"N": str(cost)},
                        ":limit": {"N": str(monthly_limit)},
                        ":remaining": {"N": str(monthly_limit - cost)},
                        ":input": {"N": str(TOKEN_USAGE["input"])},
                        ":output": {"N": str(TOKEN_USAGE["output"])},
                    },
                }},
            ],
        )
    except db.exceptions.TransactionCanceledException as error:
        recorded = db.get_item(TableName=table, Key=key, ConsistentRead=True).get("Item")
        if recorded:
            if recorded["fingerprint"]["S"] != fingerprint:
                raise ValueError("job_id reused for a different model or month") from None
            return {"status": "duplicate", **json.loads(recorded["preview"]["S"])}
        reasons = error.response.get("CancellationReasons") or []
        if len(reasons) > 1 and reasons[1].get("Code") == "ConditionalCheckFailed":
            print("Dry-run job skipped because the simulated monthly cap was reached")
            return {"status": "budget_exhausted"}
        raise
    return {"status": "recorded", **preview}


def worker(event, context):
    if os.getenv("ENGINE_STOPPED", "false") == "true":
        return {"batchItemFailures": [{"itemIdentifier": row["messageId"]} for row in event["Records"]]}
    failures = []
    for record in event["Records"]:
        try:
            process(
                json.loads(record["body"]),
                aws("dynamodb"),
                os.environ["TABLE_NAME"],
                int(os.environ["MONTHLY_LIMIT_PAISE"]),
            )
        except Exception as error:
            # Keep user inputs and AWS response details out of CloudWatch.
            print(f"Dry-run processing failed ({type(error).__name__})")
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}

import json
import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src import engine


class Cancelled(Exception):
    def __init__(self, put, update):
        self.response = {"CancellationReasons": [{"Code": put}, {"Code": update}]}


class InMemoryDynamo:
    exceptions = SimpleNamespace(TransactionCanceledException=Cancelled)

    def __init__(self):
        self.items = {}
        self.lock = threading.Lock()

    def transact_write_items(self, *, TransactItems, ClientRequestToken):
        put, update = TransactItems[0]["Put"], TransactItems[1]["Update"]
        job_key, budget_key = put["Item"]["pk"]["S"], update["Key"]["pk"]["S"]
        assert put["ConditionExpression"] == "attribute_not_exists(pk)"
        assert update["ConditionExpression"] == (
            "(attribute_not_exists(spent) AND :cost <= :limit) OR spent <= :remaining"
        )
        assert update["UpdateExpression"] == "ADD spent :cost, input_tokens :input, output_tokens :output"
        values = update["ExpressionAttributeValues"]
        with self.lock:
            budget = self.items.get(budget_key, {"spent": 0, "input_tokens": 0, "output_tokens": 0})
            duplicate = job_key in self.items
            exhausted = budget["spent"] > int(values[":remaining"]["N"])
            if duplicate or exhausted:
                raise Cancelled(
                    "ConditionalCheckFailed" if duplicate else "None",
                    "ConditionalCheckFailed" if exhausted else "None",
                )
            self.items[job_key] = put["Item"]
            self.items[budget_key] = {
                field: budget[field] + int(values[amount]["N"])
                for field, amount in (
                    ("spent", ":cost"), ("input_tokens", ":input"), ("output_tokens", ":output")
                )
            }

    def get_item(self, *, TableName, Key, ConsistentRead):
        assert ConsistentRead is True
        with self.lock:
            item = self.items.get(Key["pk"]["S"])
            return {"Item": item} if item else {}


def job(job_id="test-1", model="micro"):
    return {"job_id": job_id, "model": model, "month": "2026-12", "dry_run": True}


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.db = InMemoryDynamo()

    def process(self, item, limit=100):
        return engine.process(item, self.db, "test", limit)

    def test_handler_round_trip_and_duplicate(self):
        sqs = MagicMock()
        with (
            patch.dict(os.environ, {"QUEUE_URL": "mock://jobs", "TABLE_NAME": "test", "MONTHLY_LIMIT_PAISE": "100"}),
            patch.object(engine, "aws", side_effect={"sqs": sqs, "dynamodb": self.db}.__getitem__) as sdk,
        ):
            response = engine.orchestrator(
                {"id": "test-1", "time": "2026-11-30T20:00:00Z", "model": "lite"}, None
            )
            self.assertTrue(response["queued"])
            body = sqs.send_message.call_args.kwargs["MessageBody"]
            self.assertEqual(json.loads(body), job(model="lite"))
            event = {"Records": [{"messageId": "m1", "body": body}]}
            self.assertEqual(engine.worker(event, None), {"batchItemFailures": []})
            self.assertEqual(engine.worker(event, None), {"batchItemFailures": []})
            self.assertEqual([call.args[0] for call in sdk.call_args_list], ["sqs", "dynamodb", "dynamodb"])

        self.assertEqual(self.db.items["budget#2026-12"], {"spent": 50, "input_tokens": 32, "output_tokens": 8})
        result = self.process(job(model="lite"))
        self.assertEqual(result["status"], "duplicate")
        self.assertEqual(result["bedrock"]["profile"], engine.PROFILES["lite"])
        self.assertEqual(result["integrations"]["company_id"], "143744064")
        self.assertEqual(result["integrations"]["business_email"], "launchlayer.techh@gmail.com")
        self.assertEqual(result["integrations"]["apollo"], "disabled")

    def test_concurrent_duplicates_and_new_jobs_obey_cap(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            duplicates = list(pool.map(self.process, [job("same")] * 12))
            new_jobs = list(pool.map(self.process, [job(f"unique-{i}") for i in range(20)]))
        statuses = [result["status"] for result in duplicates + new_jobs]
        self.assertEqual(statuses.count("recorded"), 4)
        self.assertEqual(statuses.count("duplicate"), 11)
        self.assertEqual(statuses.count("budget_exhausted"), 17)
        self.assertEqual(self.db.items["budget#2026-12"]["spent"], 100)

    def test_cap_lower_than_first_job(self):
        self.assertEqual(self.process(job(model="lite"), 25), {"status": "budget_exhausted"})
        self.assertFalse(self.db.items)

    def test_job_identity_cannot_change(self):
        self.process(job())
        with self.assertRaisesRegex(ValueError, "reused"):
            self.process(job(model="lite"))
        with self.assertRaisesRegex(ValueError, "reused"):
            self.process({**job(), "month": "2027-01"})
        self.assertEqual(self.db.items["budget#2026-12"]["spent"], 25)

    def test_new_month_has_its_own_budget(self):
        self.process(job(), 25)
        self.assertEqual(self.process({**job("new-month"), "month": "2027-01"}, 25)["status"], "recorded")

    def test_live_and_malformed_ingress_are_rejected_before_sqs(self):
        with patch.object(engine, "aws") as sdk:
            for event in [
                {"job_id": "example", "time": "2026-12-01T12:00:00Z", "dry_run": False},
                {"job_id": "example", "time": "2026-12-01T12:00:00"},
                {"job_id": "example", "time": "2026-12-01T12:00:00Z", "model": "premium"},
            ]:
                with self.subTest(event=event), self.assertRaises(ValueError):
                    engine.orchestrator(event, None)
            sdk.assert_not_called()

    def test_partial_batch_failure(self):
        bad = {"messageId": "bad", "body": '{"dry_run":false}'}
        good = {"messageId": "good", "body": json.dumps(job())}
        with (
            patch.dict(os.environ, {"TABLE_NAME": "test", "MONTHLY_LIMIT_PAISE": "100"}),
            patch.object(engine, "aws", return_value=self.db),
        ):
            result = engine.worker({"Records": [bad, good]}, None)
        self.assertEqual(result, {"batchItemFailures": [{"itemIdentifier": "bad"}]})
        self.assertEqual(self.db.items["budget#2026-12"]["spent"], 25)

    def test_transaction_conflict_is_retryable(self):
        with patch.object(self.db, "transact_write_items", side_effect=Cancelled("TransactionConflict", "None")):
            with self.assertRaises(Cancelled):
                self.process(job())

    def test_emergency_stop_never_calls_sdk(self):
        with patch.dict(os.environ, {"ENGINE_STOPPED": "true"}), patch.object(engine, "aws") as sdk:
            self.assertFalse(engine.orchestrator({}, None)["queued"])
            result = engine.worker({"Records": [{"messageId": "queued"}]}, None)
            self.assertEqual(result, {"batchItemFailures": [{"itemIdentifier": "queued"}]})
            sdk.assert_not_called()

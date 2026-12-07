import base64
import json
import unittest
from email import policy
from email.parser import BytesParser

import gmail_outbound as g


def config():
    return {"client_id": "test", "client_secret": "test", "refresh_token": "test",
            "scopes": sorted(g.SCOPES)}


class FakeHTTP:
    def __init__(self, address=g.MAILBOX, scopes=None):
        self.address = address
        self.scopes = g.SCOPES if scopes is None else scopes
        self.urls = []
    def __call__(self, url, headers=None, data=None):
        self.urls.append(url)
        if url == g.TOKEN:
            return {"access_token": "test", "scope": " ".join(self.scopes)}
        if url == g.GMAIL + "/profile":
            return {"emailAddress": self.address}
        raise AssertionError("unexpected network operation")


class FakeStore:
    def __init__(self):
        payload = {"sender": g.MAILBOX, "recipient": "cto@example.com", "domain": "example.com",
                   "subject": "Cloud support", "body": "Synthetic draft.", "followup_of": None}
        self.row = {"pk": "sales#approval#test", "status": "APPROVED",
                    "payload": payload, "fingerprint": g.fingerprint(payload)}
    def get(self, key):
        return self.row
    def apply(self, key, action, **kw):
        if action == "RESERVE":
            if self.row["status"] != "APPROVED":
                raise ValueError("already reserved")
            self.row["claim_id"] = "claim"
            self.row["status"] = "SENDING"
        else:
            if self.row["status"] != "SENDING" or kw["claim_id"] != "claim":
                raise ValueError("invalid claim")
            self.row["status"] = action
        return self.row


class FakeTransport:
    def __init__(self, fail=False):
        self.calls = 0
        self.raw = None
        self.fail = fail
    def identity(self):
        return g.MAILBOX
    def send(self, raw):
        self.calls += 1
        self.raw = raw
        if self.fail:
            raise TimeoutError()
        return {"id": "fake-message", "threadId": "fake-thread"}


class OAuthTests(unittest.TestCase):
    def test_preflight_never_sends(self):
        http = FakeHTTP()
        t = g.GmailTransport(config(), request=http)
        self.assertEqual(t.identity(), g.MAILBOX)
        self.assertTrue(all(url in (g.TOKEN, g.GMAIL + "/profile") for url in http.urls))

    def test_wrong_mailbox(self):
        with self.assertRaises(PermissionError):
            g.GmailTransport(config(), request=FakeHTTP(address="wrong@example.com"))

    def test_missing_granted_send_scope(self):
        with self.assertRaises(PermissionError):
            g.GmailTransport(config(), request=FakeHTTP(scopes=[]))

    def test_excess_configured_scope(self):
        c = config()
        c["scopes"].append("https://mail.google.com/")
        with self.assertRaises(ValueError):
            g.GmailTransport(c, request=FakeHTTP())


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.transport = FakeTransport()
    def run_send(self, **kwargs):
        options = {"eligible": lambda row: True, "quota": lambda: True, "enabled": True}
        options.update(kwargs)
        return g.execute(self.store, self.store.row["pk"], self.transport,
                         self.store.row["fingerprint"], **options)

    def test_approved_submission_and_exact_mime(self):
        result = self.run_send()
        self.assertEqual(result["thread_id"], "fake-thread")
        self.assertEqual(self.store.row["status"], "SENT")
        m = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(self.transport.raw))
        self.assertEqual(m["From"], g.MAILBOX)
        self.assertEqual(m["To"], "cto@example.com")
        self.assertEqual(m["Subject"], "Cloud support")
        self.assertEqual(m.get_content().strip(), "Synthetic draft.")
        self.assertIsNone(m["Cc"])
        self.assertIsNone(m["Bcc"])

    def test_disabled(self):
        with self.assertRaises(PermissionError):
            self.run_send(enabled=False)
        self.assertEqual(self.transport.calls, 0)

    def test_unapproved(self):
        self.store.row["status"] = "DRAFT"
        with self.assertRaises(PermissionError):
            self.run_send()
        self.assertEqual(self.transport.calls, 0)

    def test_modified_draft(self):
        self.store.row["payload"]["body"] = "Changed"
        with self.assertRaises(PermissionError):
            self.run_send()
        self.assertEqual(self.transport.calls, 0)

    def test_legacy_sender_rejected_even_with_matching_hash(self):
        self.store.row["payload"]["sender"] = "launchlayer.techh@gmail.com"
        self.store.row["fingerprint"] = g.fingerprint(self.store.row["payload"])
        with self.assertRaises(PermissionError):
            self.run_send()
        self.assertEqual(self.transport.calls, 0)

    def test_followups_held(self):
        self.store.row["payload"]["followup_of"] = "previous"
        self.store.row["fingerprint"] = g.fingerprint(self.store.row["payload"])
        with self.assertRaises(PermissionError):
            self.run_send()
        self.assertEqual(self.transport.calls, 0)

    def test_eligibility_required(self):
        with self.assertRaises(PermissionError):
            self.run_send(eligible=lambda row: False)
        self.assertEqual(self.transport.calls, 0)

    def test_quota_required(self):
        with self.assertRaises(PermissionError):
            self.run_send(quota=lambda: False)
        self.assertEqual(self.transport.calls, 0)

    def test_second_attempt_blocked(self):
        self.run_send()
        with self.assertRaises(PermissionError):
            self.run_send()
        self.assertEqual(self.transport.calls, 1)

    def test_ambiguous_result_not_retried(self):
        self.transport.fail = True
        self.assertEqual(self.run_send()["status"], "RECONCILIATION_REQUIRED")
        self.assertEqual(self.store.row["status"], "UNCERTAIN")
        with self.assertRaises(PermissionError):
            self.run_send()
        self.assertEqual(self.transport.calls, 1)

    def test_eligibility_recheck_after_reservation(self):
        answers = iter([True, False])
        self.assertEqual(self.run_send(eligible=lambda row: next(answers))["status"],
                         "RECONCILIATION_REQUIRED")
        self.assertEqual(self.transport.calls, 0)


if __name__ == "__main__":
    unittest.main()

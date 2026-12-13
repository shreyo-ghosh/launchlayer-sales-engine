"""Mocked verification tests; no network access."""
import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("r12_readback", Path(__file__).resolve().parents[1] / "bootstrap" / "r12_infra_readback.py")
rb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rb)


class ReadbackTests(unittest.TestCase):
    def test_exact_role(self):
        def reader(*args):
            return {
                "get-caller-identity": {"Account": rb.ACCOUNT},
                "get-role": {"Role": {"Arn": f"arn:aws:iam::{rb.ACCOUNT}:role/{rb.ROLE}",
                                      "AssumeRolePolicyDocument": rb.TRUST}},
                "list-role-policies": {"PolicyNames": [rb.POLICY]},
                "list-attached-role-policies": {"AttachedPolicies": []},
                "get-role-policy": {"PolicyDocument": rb.INVOKE},
            }[args[1]]
        rb.verify(reader)

    def test_wrong_account(self):
        with self.assertRaisesRegex(rb.VerificationError, "AWS account: MISMATCH"):
            rb.verify(lambda *args: {"Account": "wrong"})

    @patch.object(rb.subprocess, "run")
    def test_denied_redacts_raw_stderr(self, run):
        run.return_value = subprocess.CompletedProcess([], 254, "", "AccessDenied secret-value")
        with self.assertRaisesRegex(rb.VerificationError, r"^iam/get-role: AccessDenied \(exit 254\)$"):
            rb.read("iam", "get-role", "--role-name", rb.ROLE)

    def test_unexpected_policy(self):
        def reader(*args):
            return {
                "get-caller-identity": {"Account": rb.ACCOUNT},
                "get-role": {"Role": {"Arn": f"arn:aws:iam::{rb.ACCOUNT}:role/{rb.ROLE}",
                                      "AssumeRolePolicyDocument": rb.TRUST}},
                "list-role-policies": {"PolicyNames": [rb.POLICY, "extra"]},
            }[args[1]]
        with self.assertRaisesRegex(rb.VerificationError, "inline policy inventory: MISMATCH"):
            rb.verify(reader)

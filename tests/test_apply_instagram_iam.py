import json
import unittest
from pathlib import Path

from bootstrap import apply_instagram_iam as iam

ROOT = Path(__file__).resolve().parent.parent
SSM = "arn:aws:ssm:ap-south-1:197517025619:parameter/launchlayer/"


def policy(*statements):
    return json.dumps({"Version": "2012-10-17", "Statement": list(statements)})


LOGS = {"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": "arn:aws:logs:ap-south-1:197517025619:log-group:/aws/lambda/launchlayer-hawkeye:*"}
PUBLORA = {"Effect": "Allow", "Action": "ssm:GetParameter", "Resource": SSM + "publora/secure-key"}
HAWKEYE = {"Effect": "Allow", "Action": "ssm:GetParameter", "Resource": [SSM + "publora/secure-key", SSM + "instagram/access-token"]}
CHAT = {"Effect": "Allow", "Action": "ssm:GetParameter", "Resource": [SSM + "instagram/access-token", SSM + "instagram/token-meta",
        SSM + "youtube/oauth", SSM + "publora/secure-key", SSM + "calendly/read-token"]}


def change(address, before, after, actions=("update",), **extra):
    common = {"name": "company-page-delivery", "role": "launchlayer-hawkeye"}
    return {"mode": "managed", "address": address, "change": {"actions": list(actions),
            "before": {**common, "policy": before}, "after": {**common, "policy": after, **extra}}}


class ApplyInstagramIam(unittest.TestCase):
    def test_hawkeye_grant_is_the_only_change(self):
        found = iam.check([change("aws_iam_role_policy.hawkeye", policy(LOGS, PUBLORA), policy(LOGS, HAWKEYE)),
                           change("aws_iam_role.hawkeye", "x", "x", actions=("no-op",))], "nick-fury")
        self.assertEqual(found, {"role": "launchlayer-hawkeye", "name": "company-page-delivery"})

    def test_chat_grant_is_a_new_statement(self):
        self.assertIsNotNone(iam.check([change("aws_iam_role_policy.chat", policy(LOGS), policy(LOGS, CHAT))], "friday-next"))

    def test_already_applied_is_nothing_to_do(self):
        self.assertIsNone(iam.check([change("aws_iam_role_policy.chat", policy(CHAT), policy(CHAT), actions=("no-op",))], "friday-next"))

    def test_other_resource_change_stops(self):
        with self.assertRaisesRegex(SystemExit, "unexpected change: aws_lambda_function.hawkeye"):
            iam.check([change("aws_iam_role_policy.hawkeye", policy(PUBLORA), policy(HAWKEYE)),
                       change("aws_lambda_function.hawkeye", "a", "b")], "nick-fury")

    def test_replacing_the_policy_stops(self):
        with self.assertRaisesRegex(SystemExit, "unexpected change"):
            iam.check([change("aws_iam_role_policy.hawkeye", policy(PUBLORA), policy(HAWKEYE), actions=("delete", "create"))], "nick-fury")

    def test_extra_grant_stops(self):
        wider = dict(CHAT, Resource=CHAT["Resource"] + [SSM + "youtube/analytics-oauth"])
        with self.assertRaisesRegex(SystemExit, "beyond the Instagram read"):
            iam.check([change("aws_iam_role_policy.chat", policy(LOGS), policy(LOGS, wider))], "friday-next")

    def test_live_drift_stops(self):
        with self.assertRaisesRegex(SystemExit, "beyond the Instagram read"):
            iam.check([change("aws_iam_role_policy.hawkeye", policy(PUBLORA), policy(LOGS, HAWKEYE))], "nick-fury")

    def test_missing_grant_stops(self):
        partial = dict(CHAT, Resource=SSM + "instagram/access-token")
        with self.assertRaisesRegex(SystemExit, "expected Instagram names"):
            iam.check([change("aws_iam_role_policy.chat", policy(LOGS), policy(LOGS, partial))], "friday-next")

    def test_unknown_policy_or_other_attribute_stops(self):
        with self.assertRaisesRegex(SystemExit, "not fully known"):
            iam.check([change("aws_iam_role_policy.chat", policy(LOGS), None)], "friday-next")
        with self.assertRaisesRegex(SystemExit, "more than the policy"):
            iam.check([change("aws_iam_role_policy.chat", policy(LOGS), policy(LOGS, CHAT), role="other")], "friday-next")

    def test_deny_or_condition_on_the_read_stops(self):
        deny = {"Effect": "Deny", "Action": "ssm:GetParameter", "Resource": SSM + "instagram/access-token"}
        with self.assertRaisesRegex(SystemExit, "expected Instagram names"):
            iam.check([change("aws_iam_role_policy.chat", policy(LOGS), policy(LOGS, CHAT, deny))], "friday-next")
        conditional = dict(CHAT, Condition={"Bool": {"aws:SecureTransport": "true"}})
        with self.assertRaisesRegex(SystemExit, "expected Instagram names"):
            iam.check([change("aws_iam_role_policy.chat", policy(LOGS), policy(LOGS, conditional))], "friday-next")

    def test_empty_plan_or_ungranted_no_op_stops(self):
        with self.assertRaisesRegex(SystemExit, "exactly one"):
            iam.check([], "friday-next")
        with self.assertRaisesRegex(SystemExit, "expected Instagram names"):
            iam.check([change("aws_iam_role_policy.chat", policy(LOGS), policy(LOGS), actions=("no-op",))], "friday-next")

    def test_grants_match_terraform(self):
        for stack, spec in iam.STACKS.items():
            name = spec["address"].split(".")[1]
            source = (ROOT / stack / ("hawkeye.tf" if name == "hawkeye" else "main.tf")).read_text()
            block = source[source.index(f'resource "aws_iam_role_policy" "{name}"'):]
            block = block[:block.index("\n}\n")]
            for grant in spec["grants"]:
                self.assertIn(grant.replace("197517025619", "${var.account_id}"), block)


if __name__ == "__main__":
    unittest.main()

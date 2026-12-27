"""Render a slot-scoped reviewer policy for inspection only; never mutate IAM."""
import argparse
import json
from pathlib import Path

import review_voice as reviewer
import cloud_voice as worker


def policy(role, slot, bundle, video, cover, *, managed_version=None):
    reviewer.require(role in worker.ROLES and worker.queue.JOB.fullmatch(slot),
                     "invalid role or slot")
    reviewer.validate_bundle(bundle, video, cover)
    bucket = "arn:aws:s3:::" + worker.BUCKET
    review = bucket + "/" + worker.ROOT + "review/" + slot
    ballot = bucket + "/" + worker.ROOT + role + "/" + slot
    statements = [
        {"Sid": "ReadBucketSafety", "Effect": "Allow",
         "Action": ["s3:GetBucketVersioning", "s3:GetBucketPublicAccessBlock"],
         "Resource": bucket},
        {"Sid": "ReadReviewAndOwnBallot", "Effect": "Allow",
         "Action": "s3:GetObject", "Resource": [review, ballot]},
        {"Sid": "WriteOwnBallotOnlyOnce", "Effect": "Allow", "Action": "s3:PutObject",
         "Resource": ballot, "Condition": {"StringEquals": {"s3:if-none-match": "*"}}},
    ]
    if managed_version is not None:
        import managed_review
        pin = managed_review.version(managed_version)
        reviewer.require("${" not in pin and len(pin) <= 1024, "invalid review version")
        statements[1] = {"Sid": "ReadPinnedReview", "Effect": "Allow",
                         "Action": "s3:GetObjectVersion", "Resource": review,
                         "Condition": {"StringEquals": {"s3:VersionId": pin}}}
        statements[2]["Resource"] = bucket + "/" + managed_review.ROOT + role + "/" + slot
    for name, suffix in (("video", ".mp4"), ("cover", ".jpg")):
        refs = [bundle["candidates"][ch][name] for ch in worker.CHANNELS]
        reviewer.require(refs[0] == refs[1], "review requires same immutable media versions")
        ref = refs[0]
        reviewer.require(worker.queue.render.HEX.fullmatch(ref["sha256"]), "invalid digest")
        # StringEquals, not StringLike; reject policy variable expansion.
        reviewer.require("${" not in ref["version_id"], "invalid version")
        statements.append({"Sid": "ReadExact" + name.title(), "Effect": "Allow",
                           "Action": "s3:GetObjectVersion",
                           "Resource": bucket + "/hawkeye-campaign/" + ref["sha256"] + suffix,
                           "Condition": {"StringEquals": {"s3:VersionId": ref["version_id"]}}})
    return {"Version": "2012-10-17", "Statement": statements}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", required=True, choices=worker.ROLES)
    parser.add_argument("--slot", required=True)
    parser.add_argument("--bundle", required=True)
    parser.add_argument("--video", required=True)
    parser.add_argument("--cover", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--managed-version", help="Review VersionId for an isolated managed signer")
    args = parser.parse_args()
    reviewer.write_new(Path(args.output), policy(args.role, args.slot, reviewer.read_json(args.bundle),
                                                 Path(args.video), Path(args.cover), managed_version=args.managed_version))
    print("POLICY_DRAFT_ONLY: verify independent custody and live effective policies before enrollment.")


if __name__ == "__main__":
    main()

"""One authorized, sealed review pair to restricted intake. No provider or stage call."""
import json
import os
from datetime import datetime, timedelta, timezone

import managed_review as custody
from cloud_voice import require


def collect(s3, slot, version, hold_version, keys):
    store, bundle = custody.load(s3, slot, version)
    media = bundle["packet"]["media_sha256"]
    held = custody.pinned(store, custody.ROOT + "held/" + media, hold_version)
    versions = held["versions"]
    require(set(versions) == set(custody.worker.ROLES))
    proofs = {r: custody.pinned(store, custody.ROOT + r + "/" + slot, v)
              for r, v in versions.items()}
    require(held == dict(status="HELD", slot=slot, version=version,
                         bundle=custody.sha(bundle), versions=versions, proofs=custody.sha(proofs)))
    custody.verify(keys, slot, version, bundle, proofs, custody.worker.ROLES, int(custody.time.time()))
    return dict(bundle=bundle, proofs=proofs, slot=slot, version=version)


def main():
    import boto3
    from botocore.config import Config
    session = boto3.Session(region_name="ap-south-1")
    config = Config(retries={"total_max_attempts": 1}, connect_timeout=5, read_timeout=35)
    require(session.client("sts", config=config).get_caller_identity()["Account"] == "197517025619")
    record = collect(session.client("s3", config=config), os.environ["VOICE_SLOT"],
                     os.environ["REVIEW_VERSION"], os.environ["HOLD_VERSION"],
                     json.loads(os.environ["VOICE_PUBLIC_KEYS"], object_pairs_hook=custody.review.pairs))
    require(custody.sha(record) == os.environ["AUTHORIZED_RECORD_SHA256"])
    day = datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()
    event = dict(action="hawkeye_ingest_managed_pair", day=day, record=record)
    response = session.client("lambda", config=config).invoke(
        FunctionName="arn:aws:lambda:ap-south-1:197517025619:function:launchlayer-hawkeye-intake",
        InvocationType="RequestResponse", Payload=custody.encode(event))
    require(response["StatusCode"] == 200 and "FunctionError" not in response)
    result = json.loads(response["Payload"].read(4096))
    require(result["status"] == "REGISTERED" and result["count"] == 2
            and result["verified_objects"] == 2 and result["publication_authorized"] is False)
    print("REGISTERED two reviewed candidates. No publication authorized.")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("HOLD. Reconcile read-only. Do not retry.") from None

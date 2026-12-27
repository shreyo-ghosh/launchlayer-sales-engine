"""Read-only hosted reviewer intake; never generates approvals or keys."""
import hashlib
import json
import os
from pathlib import Path

import cloud_voice as worker
import review_voice as reviewer


def exact_media(s3, ref, suffix, target, limit):
    sha = ref["sha256"]
    reviewer.require(isinstance(sha, str) and len(sha) == 64
                     and all(c in "0123456789abcdef" for c in sha), "invalid digest")
    version = ref["version_id"]
    reviewer.require(isinstance(version, str) and version not in ("", "null"),
                     "missing immutable version")
    obj = s3.get_object(Bucket=worker.BUCKET, ExpectedBucketOwner="197517025619",
                        Key="hawkeye-campaign/" + sha + suffix, VersionId=version)
    reviewer.require(obj.get("VersionId") == version and
                     0 < obj["ContentLength"] <= limit and
                     obj["ContentLength"] == ref["bytes"], "version or size mismatch")
    with obj["Body"] as body:
        data = body.read(limit + 1)
    reviewer.require(len(data) == ref["bytes"] and hashlib.sha256(data).hexdigest() == sha,
                     "media integrity failure")
    with target.open("xb") as out:
        out.write(data)


def prepare(s3, slot, role, root):
    reviewer.require(role in reviewer.ROLES and worker.queue.JOB.fullmatch(slot),
                     "invalid role or slot")
    store = worker.Store(s3)
    raw = store.read("review/" + slot)
    if raw is None:
        return "WAITING_MEDIA"
    bundle = json.loads(raw, object_pairs_hook=reviewer.pairs)
    candidate = bundle["candidates"]["Instagram"]
    video, cover = root / "video.mp4", root / "cover.jpg"
    exact_media(s3, candidate["video"], ".mp4", video, 12000000)
    exact_media(s3, candidate["cover"], ".jpg", cover, 2000000)
    reviewer.validate_bundle(bundle, video, cover)
    reviewer.write_new(root / "bundle.json", bundle)
    reviewer.write_new(root / "votes.json", reviewer.blank_votes(role, bundle))
    return "REVIEW_REQUIRED"


def main():
    import boto3
    # Role must be pinned by the independently controlled runtime, not supplied
    # by the producer. IAM isolation and genuine review remain deployment gates.
    role = os.environ["REVIEWER_ROLE"]
    slot = os.environ["VOICE_SLOT"]
    root = Path(os.environ["REVIEW_WORKDIR"])
    root.mkdir(mode=0o700, exist_ok=False)
    print(prepare(boto3.client("s3"), slot, role, root))


if __name__ == "__main__":
    main()

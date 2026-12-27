"""One private, immutable production slot per hosted tick. Never call providers."""
import hashlib
import json
import subprocess
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import owner_voice_queue as queue

BUCKET = "launchlayer-sales-dev-197517025619-ap-south-1"
ROOT = "owner-voice/v1/"
CHANNELS = ("Instagram", "YouTube")
REVIEWERS = ("thor", "pepper", "iron_man")
ROLES = REVIEWERS + ("owner",)
digest = queue.render.digest


def require(ok):
    if not ok:
        raise ValueError("held")


def technical_pass(vote):
    evidence = vote.get("evidence")
    return (set(vote) == {"fingerprint", "approved", "technical_claims_verified", "evidence"}
            and vote["approved"] is True and vote["technical_claims_verified"] is True
            and isinstance(evidence, str) and 20 <= len(evidence.strip()) <= 2000)


def independent_pass(packet, channel, payload, ballots):
    fp = digest(dict(channel=channel, kind="video", native_payload=payload))
    require(payload["video"]["sha256"] == packet["media_sha256"])
    require(packet.get("machine_pass") is True)
    for role in REVIEWERS:
        require(ballots[role][channel]["fingerprint"] == fp)
    review = ballots["thor"][channel]["review"]
    assessment = queue.render.thor.assess(packet, review)
    require(assessment["rubric_pass"] and assessment["score"] >= 95)
    require(ballots["pepper"][channel]["approved"] is True)
    require(technical_pass(ballots["iron_man"][channel]))
    return fp, assessment, review


def approved(packet, candidates, ballots, review_digests):
    require(set(ballots) == set(ROLES) and set(review_digests) == set(REVIEWERS))
    assets = []
    for channel in CHANNELS:
        payload = candidates[channel]
        base = dict(channel=channel, kind="video", native_payload=payload)
        fp, assessment, review = independent_pass(packet, channel, payload, ballots)
        owner = ballots["owner"][channel]
        require(owner["fingerprint"] == fp and owner["review_ballots_sha256"] == review_digests)
        require(all(owner[k] is True for k in (
            "approved", "rights_clear", "speaker_verified", "captions_verified", "script_verified")))
        opening = dict(fingerprint=fp, reviewer="THOR", stage="FINAL_MEDIA",
                       critical_defects=False, scores=review["opening_scores"])
        assets.append(dict(base, fingerprint=fp, technical_review=fp, owner_approval=fp,
                           rights_clear=True, pepper_review=fp, thor_final_review=fp,
                           thor_score=assessment["score"], thor_opening_review=opening))
    return assets


class Store:
    def ballot(self, role, slot, data):
        verifier = Path(__file__).with_name("verify_voice.mjs")
        result = subprocess.run(["node", str(verifier), role, slot], input=data,
                                capture_output=True, check=True, timeout=10)
        return json.loads(result.stdout)

    def __init__(self, s3):
        self.s3 = s3
        self.args = dict(Bucket=BUCKET, ExpectedBucketOwner="197517025619")
        require(s3.get_bucket_versioning(**self.args).get("Status") == "Enabled")
        block = s3.get_public_access_block(**self.args)["PublicAccessBlockConfiguration"]
        require(len(block) == 4 and all(block.values()))

    def read(self, key, limit=200000):
        try:
            obj = self.s3.get_object(**self.args, Key=ROOT + key)
        except self.s3.exceptions.NoSuchKey:
            return None
        require(0 < obj["ContentLength"] <= limit)
        data = obj["Body"].read(limit + 1)
        require(len(data) == obj["ContentLength"])
        return data

    def put(self, key, data):
        result = self.s3.put_object(**self.args, Key=key, Body=data, IfNoneMatch="*")
        version = result.get("VersionId")
        require(version and version != "null")
        return version

    def media(self, path, limit):
        size = path.stat().st_size
        require(0 < size <= limit)
        sha = queue.render.thor.sha(path)
        key = "hawkeye-campaign/" + sha + path.suffix
        try:
            version = self.put(key, path.read_bytes())
        except self.s3.exceptions.ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise
            obj = self.s3.get_object(**self.args, Key=key)
            require(obj["ContentLength"] == size and
                    hashlib.sha256(obj["Body"].read()).hexdigest() == sha)
            version = obj["VersionId"]
            require(version and version != "null")
        return dict(sha256=sha, bytes=size, version_id=version)


def render_finished(store, slot, root, raw, existing_claim=None):
    """Accept finished media only through the same immutable, reviewed intake.

    Producer metadata is not an approval or technical evidence. Decode the
    exact MP4 on the hosted worker; do not trust a supplied machine packet.
    """
    manifest = json.loads(raw)
    require(isinstance(manifest, dict) and set(manifest) == {
        "schema", "profile", "video_sha256", "cover_sha256", "metadata_sha256"})
    require(type(manifest["schema"]) is int and manifest["schema"] == 1
            and manifest["profile"] in queue.render.thor.PROFILES)
    src = "incoming/" + slot + "/"
    for name, field, limit in (
        ("video.mp4", "video_sha256", 12000000),
        ("cover.jpg", "cover_sha256", 2000000),
        ("metadata.json", "metadata_sha256", 16000),
    ):
        data = store.read(src + name, limit)
        if data is None:
            return "WAITING_INPUT"
        require(hashlib.sha256(data).hexdigest() == manifest[field])
        (root / name).write_bytes(data)
    require((root / "cover.jpg").read_bytes().startswith(b"\xff\xd8"))
    candidates = json.loads((root / "metadata.json").read_bytes())
    require(isinstance(candidates, dict) and set(candidates) == set(CHANNELS))
    for channel in CHANNELS:
        n = candidates[channel]
        require(isinstance(n, dict) and set(n) == {
            "publish_at", "title", "copy", "tags", "synthetic_disclosure"})
        # Fail before claiming malformed metadata. Hawkeye still independently
        # enforces the future slot, reserve, identity and native payload checks.
        at = datetime.fromisoformat(n["publish_at"])
        require(at.utcoffset() is not None and not at.second and not at.microsecond
                and at.minute in (0, 30))
        local = at.astimezone(timezone(timedelta(hours=5, minutes=30)))
        require(7 <= local.hour <= 19 and local.minute in (0, 30))
        require(isinstance(n["title"], str) and 1 <= len(n["title"]) <= 95
                and isinstance(n["copy"], str) and 1 <= len(n["copy"]) <= 1900)
        require(isinstance(n["tags"], list) and len(n["tags"]) <= 20
                and all(isinstance(t, str) and 1 <= len(t) <= 50 for t in n["tags"])
                and len(",".join(n["tags"])) <= 450)
        require(isinstance(n["synthetic_disclosure"], str)
                and 10 <= len(n["synthetic_disclosure"]) <= 150)
    packet = queue.render.thor.inspect(root / "video.mp4", manifest["profile"])
    require(packet["machine_pass"] is True and packet["media_sha256"] == manifest["video_sha256"])
    # Claim before creating any durable campaign media or review bundle.
    claim = json.dumps({"kind": "finished-v1", "manifest_sha256": hashlib.sha256(raw).hexdigest()}, sort_keys=True).encode()
    if existing_claim is None:
        store.put(ROOT + "claims/" + slot, claim)
    else:
        require(existing_claim == claim)
    video = store.media(root / "video.mp4", 12000000)
    cover = store.media(root / "cover.jpg", 2000000)
    require(video["sha256"] == manifest["video_sha256"] and cover["sha256"] == manifest["cover_sha256"])
    fps = {}
    for channel in CHANNELS:
        candidates[channel].update(video=video, cover=cover, schema=1)
        fps[channel] = digest(dict(channel=channel, kind="video", native_payload=candidates[channel]))
    bundle = dict(packet=packet, candidates=candidates, fingerprints=fps, job_id=digest(manifest))
    store.put(ROOT + "review/" + slot, json.dumps(bundle).encode())
    return "WAITING_REVIEW"


def render(store, slot, root):
    src = "incoming/" + slot + "/"
    job, claims = root / "job", root / "claims-local"
    job.mkdir()
    claims.mkdir()
    raw = store.read(src + "production.json", 16000)
    finished = store.read(src + "finished.json", 16000)
    require(not (raw and finished))
    if finished:
        return render_finished(store, slot, root, finished)
    if not raw:
        return "WAITING_REQUEST"
    d = json.loads(raw)
    (job / "production.json").write_bytes(raw)
    for name, limit in [(d["voiceover_file"], 64000000), (d["script"]["file"], 100000),
                        (d["footage"]["file"], 250000000), ("cover.jpg", 2000000),
                        ("metadata.json", 16000)]:
        require(queue.render.NAME.fullmatch(name))
        data = store.read(src + name, limit)
        if data is None:
            return "WAITING_INPUT"
        with (job / name).open("xb") as f:
            f.write(data)
    queue.read_request(job)
    candidates = json.loads((job / "metadata.json").read_bytes())
    model = root / "model"
    model.mkdir()
    for name, expected in {
        "config.json": "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828",
        "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
        "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
        "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
    }.items():
        blob = store.read("model/" + name, 500000000)
        require(hashlib.sha256(blob).hexdigest() == expected)
        (model / name).write_bytes(blob)
    # S3 GET returns a completed object. Keep the queue's local stability checks.
    import time
    time.sleep(queue.STABLE_SECONDS + 1)
    store.put(ROOT + "claims/" + slot, b"PROCESSING_OR_UNCERTAIN")
    row = queue.process(job, claims, model, "en")
    require(row["state"] == "RENDERED_REVIEW_REQUIRED")
    folder = claims / row["job_id"]
    status = json.loads((folder / "status.json").read_bytes())
    out = folder / "rendered" / status["render_job_id"]
    manifest = json.loads((out / "manifest.json").read_bytes())
    video = store.media(out / "video.mp4", 12000000)
    cover = store.media(job / "cover.jpg", 2000000)
    require(video["sha256"] == row["media_sha256"])
    fps = {}
    for channel in CHANNELS:
        candidates[channel].update(video=video, cover=cover, schema=1)
        fps[channel] = digest(dict(channel=channel, kind="video", native_payload=candidates[channel]))
    bundle = dict(packet=manifest["technical_review"], candidates=candidates, fingerprints=fps,
                  job_id=row["job_id"])
    store.put(ROOT + "review/" + slot, json.dumps(bundle).encode())
    return "WAITING_REVIEW"


def tick(store, invoke, slot, day):
    if store.read("registered/" + slot):
        return "REGISTERED"
    status = invoke(dict(action="hawkeye_native_campaign_status", day=day))
    require(status.get("status") in ("OBSERVED", "NOT_STAGED") and status.get("budget_fresh") is True)
    raw = store.read("review/" + slot)
    if not raw:
        claim = store.read("claims/" + slot)
        if claim:
            # Only deterministic finished-media staging can be resumed. No provider calls,
            # no legacy claim replay and no changed manifest accepted.
            finished = store.read("incoming/" + slot + "/finished.json", 16000)
            if not finished or store.read("incoming/" + slot + "/production.json", 16000):
                return "UNCERTAIN"
            expected = json.dumps({"kind": "finished-v1", "manifest_sha256": hashlib.sha256(finished).hexdigest()}, sort_keys=True).encode()
            if claim != expected:
                return "UNCERTAIN"
            with tempfile.TemporaryDirectory() as directory:
                return render_finished(store, slot, Path(directory), finished, existing_claim=claim)
        with tempfile.TemporaryDirectory() as directory:
            return render(store, slot, Path(directory))
    bundle = json.loads(raw)
    ballots = {}
    review_digests = {}
    for role in ROLES:
        vote = store.read(role + "/" + slot)
        if not vote:
            return "WAITING_REVIEW"
        ballots[role] = store.ballot(role, slot, vote)
        if role in REVIEWERS:
            review_digests[role] = digest(json.loads(vote))
    assets = approved(bundle["packet"], bundle["candidates"], ballots, review_digests)
    result = invoke(dict(action="hawkeye_ingest_reviewed_native", day=day,
                         assets=assets, assets_sha256=digest(assets)))
    require(result["status"] in ("REGISTERED", "ALREADY_REGISTERED"))
    store.put(ROOT + "registered/" + slot, digest(assets).encode())
    return "REGISTERED"


def main():
    import boto3
    slot = os.environ["VOICE_SLOT"]
    require(queue.JOB.fullmatch(slot))
    from botocore.config import Config
    client = boto3.client("lambda", config=Config(retries={"total_max_attempts": 1}))

    def invoke(event):
        target = "launchlayer-hawkeye-intake" if event["action"] == "hawkeye_ingest_reviewed_native" else "launchlayer-hawkeye"
        response = client.invoke(FunctionName=target, Payload=json.dumps(event).encode())
        require(response["StatusCode"] == 200 and "FunctionError" not in response)
        return json.loads(response["Payload"].read())

    day = datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()
    state = tick(Store(boto3.client("s3")), invoke, slot, day)
    print(state)
    require(state != "UNCERTAIN")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit("Private worker held: " + type(exc).__name__) from None



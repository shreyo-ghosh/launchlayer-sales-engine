"""Opt-in rehearsal only. No production entrypoint, registration or release."""
import base64
import hashlib
import json
import subprocess
import tempfile
import time
from pathlib import Path

import cloud_voice as worker
import hosted_review_intake as intake
import review_voice as review
from cloud_voice import require

ROOT = "avengers-managed/v1/"
TTL = 3600
VERIFY = """
const {createPublicKey,verify}=require('node:crypto');
const {keys,checks}=JSON.parse(require('node:fs').readFileSync(0));
const pubs = Object.values(keys).map(k=>createPublicKey(k));
if (pubs.some(k=>k.asymmetricKeyType!=='ed25519') ||
    new Set(pubs.map(k=>k.export({format:'jwk'}).x)).size!==4) throw Error('keys');
for(const [role,data,sig] of checks)
  if(!verify(null,Buffer.from(data,'base64'),createPublicKey(keys[role]),
             Buffer.from(sig,'base64'))) throw Error('signature');
"""


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(value):
    return hashlib.sha256(encode(value)).hexdigest()


def version(value):
    require(isinstance(value, str) and value.strip() == value and value.lower() not in ("", "null"))
    return value


def pinned(store, key, pin):
    obj = store.s3.get_object(**store.args, Key=key, VersionId=version(pin))
    with obj["Body"] as body:
        require(obj["VersionId"] == pin and 0 < obj["ContentLength"] <= review.MAX_JSON)
        data = body.read(review.MAX_JSON + 1)
        require(len(data) == obj["ContentLength"])
    return json.loads(data, object_pairs_hook=review.pairs)


def load(s3, slot, pin):
    require(worker.queue.JOB.fullmatch(slot))
    # An injected client must disable SDK retries too, including ambiguous PUTs.
    require(s3.meta.config.retries.get("total_max_attempts") == 1)
    store = worker.Store(s3)
    bundle = pinned(store, worker.ROOT + "review/" + slot, pin)
    first, second = (bundle["candidates"][ch] for ch in worker.CHANNELS)
    with tempfile.TemporaryDirectory() as tmp:
        for name, suffix, limit in (("video", ".mp4", 12000000), ("cover", ".jpg", 2000000)):
            require(first[name] == second[name])
            version(first[name]["version_id"])
            intake.exact_media(s3, first[name], suffix, Path(tmp, name + suffix), limit)
        review.validate_bundle(bundle, Path(tmp, "video.mp4"), Path(tmp, "cover.jpg"))
    for candidate in (first, second):
        disclosure = candidate["synthetic_disclosure"]
        require(isinstance(disclosure, str) and 10 <= len(disclosure.strip()) <= len(disclosure) <= 150)
    return store, bundle


def verify(keys, slot, pin, bundle, proofs, roles, now, *, lambda_runtime=False):
    require(set(keys) == set(worker.ROLES) and set(proofs) == set(roles))
    require(all(isinstance(k, str) and k.startswith("-----BEGIN PUBLIC KEY-----") for k in keys.values()))
    checks, votes = [], {}
    for role in roles:
        envelope = proofs[role]
        require(set(envelope) == {"message", "signature"})
        m, sig = envelope["message"], envelope["signature"]
        require(set(m) == {"scope", "role", "slot", "version", "bundle", "issued", "votes", "disclosure_verified"})
        require((m["scope"], m["role"], m["slot"], m["version"], m["bundle"]) ==
                (ROOT, role, slot, pin, sha(bundle)))
        require(type(m["issued"]) is int and 0 <= now - m["issued"] < TTL)
        require(m["disclosure_verified"] is (role == "owner"))
        require(base64.b64encode(base64.b64decode(sig, validate=True)).decode() == sig)
        checks.append([role, base64.b64encode(encode(m)).decode(), sig])
        votes[role] = m["votes"]
        review.validate_votes(role, bundle, votes[role])
    if lambda_runtime:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        public = {r: load_pem_public_key(k.encode()) for r, k in keys.items()}
        require(all(isinstance(k, Ed25519PublicKey) for k in public.values()))
        require(len({k.public_bytes_raw() for k in public.values()}) == len(worker.ROLES))
        try:
            for role, data, sig in checks:
                public[role].verify(base64.b64decode(sig), base64.b64decode(data))
        except InvalidSignature:
            raise ValueError("held") from None
    else:
        try:
            subprocess.run(["node", "-e", VERIFY], input=encode(dict(keys=keys, checks=checks)),
                           capture_output=True, timeout=10, check=True)
        except subprocess.CalledProcessError:
            raise ValueError("held") from None
    if "owner" in roles:
        require(all(proofs[r]["message"]["issued"] <= proofs["owner"]["message"]["issued"]
                    for r in worker.REVIEWERS))
        worker.approved(bundle["packet"], bundle["candidates"], votes,
                        {r: sha(proofs[r]) for r in worker.REVIEWERS})
    return votes


def signer(role, keys, sign_bytes):
    """Bind once in the isolated runtime. sign_bytes returns raw Ed25519 signature."""
    require(role in worker.ROLES)

    def submit(s3, slot, pin, votes, *, proofs=None, disclosure_verified=False):
        store, bundle = load(s3, slot, pin)
        review.validate_votes(role, bundle, votes)
        require(disclosure_verified is (role == "owner"))
        now = int(time.time())
        if role == "owner":
            require(isinstance(proofs, dict))
            checked = verify(keys, slot, pin, bundle, proofs, worker.REVIEWERS, now)
            for ch in worker.CHANNELS:
                worker.independent_pass(bundle["packet"], ch, bundle["candidates"][ch], checked)
                require(votes[ch]["review_ballots_sha256"] == {r: sha(p) for r, p in proofs.items()})
        else:
            require(proofs is None)
        message = dict(scope=ROOT, role=role, slot=slot, version=pin, bundle=sha(bundle),
                       issued=now, votes=votes, disclosure_verified=disclosure_verified)
        signature = base64.b64encode(sign_bytes(encode(message))).decode()
        envelope = dict(message=message, signature=signature)
        group = {**(proofs or {}), role: envelope}
        verify(keys, slot, pin, bundle, group, worker.ROLES if proofs else (role,), int(time.time()))
        data = encode(envelope)
        require(len(data) <= review.MAX_JSON)
        return version(store.put(ROOT + role + "/" + slot, data))

    return submit


def seal(s3, slot, pin, versions, keys):
    """One conditional hold per video across slots. Propagate all uncertainty."""
    require(set(versions) == set(worker.ROLES))
    store, bundle = load(s3, slot, pin)
    proofs = {r: pinned(store, ROOT + r + "/" + slot, versions[r]) for r in worker.ROLES}
    verify(keys, slot, pin, bundle, proofs, worker.ROLES, int(time.time()))
    record = dict(status="HELD", slot=slot, version=pin, bundle=sha(bundle),
                  versions=versions, proofs=sha(proofs))
    return version(store.put(ROOT + "held/" + bundle["packet"]["media_sha256"], encode(record)))

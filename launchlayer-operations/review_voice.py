"""Offline reviewer-side ballot preparation. No AWS, signing-key creation or publication."""
import argparse
import json
import os
import subprocess
from pathlib import Path

import cloud_voice as worker

ROLES = worker.ROLES
MAX_JSON = 200_000
OWNER_FLAGS = ("approved", "rights_clear", "speaker_verified", "captions_verified", "script_verified")
SIGN_JS = """
const { readFileSync } = require('node:fs');
const { createPrivateKey, sign } = require('node:crypto');
const key = createPrivateKey(readFileSync(process.argv[1]));
if (key.asymmetricKeyType !== 'ed25519') throw Error('Ed25519 required');
const bytes = readFileSync(0);
process.stdout.write(JSON.stringify({payload: bytes.toString('base64'),
  signature: sign(null, bytes, key).toString('base64')}));
"""


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def pairs(items):
    result = {}
    for key, value in items:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def read_json(path):
    with Path(path).open("rb") as source:
        raw = source.read(MAX_JSON + 1)
    require(0 < len(raw) <= MAX_JSON, "oversized or empty JSON")
    return json.loads(raw, object_pairs_hook=pairs)


def check_ref(ref, file, limit):
    require(isinstance(ref, dict) and set(ref) == {"sha256", "bytes", "version_id"},
            "invalid immutable reference")
    require(isinstance(ref["version_id"], str) and ref["version_id"] not in ("", "null"),
            "versioned reference required")
    require(type(ref["bytes"]) is int and 0 < ref["bytes"] <= limit and
            Path(file).stat().st_size == ref["bytes"], "media byte count mismatch")
    require(worker.queue.render.thor.sha(file) == ref["sha256"], "media SHA-256 mismatch")


def validate_bundle(bundle, video, cover):
    require(isinstance(bundle, dict) and set(bundle) == {"packet", "candidates", "fingerprints", "job_id"},
            "unexpected review bundle")
    packet, candidates, fps = bundle["packet"], bundle["candidates"], bundle["fingerprints"]
    require(set(candidates) == set(worker.CHANNELS) and set(fps) == set(worker.CHANNELS),
            "expected exact Instagram and YouTube pair")
    require(packet.get("machine_pass") is True, "machine gate did not pass")
    for channel in worker.CHANNELS:
        payload = candidates[channel]
        require(payload.get("schema") == 1, "unexpected native payload schema")
        check_ref(payload["video"], video, 12_000_000)
        check_ref(payload["cover"], cover, 2_000_000)
        require(payload["video"]["sha256"] == packet["media_sha256"], "packet media mismatch")
        expected = worker.digest(dict(channel=channel, kind="video", native_payload=payload))
        require(fps[channel] == expected, "candidate fingerprint mismatch")
    with Path(cover).open("rb") as f:
        require(f.read(2) == b"\xff\xd8", "JPEG cover required")
    return fps


def blank_votes(role, bundle):
    template_path = Path(__file__).resolve().parents[1] / "thor" / "final-media-review-template.json"
    out = {}
    for channel in worker.CHANNELS:
        entry = {"fingerprint": bundle["fingerprints"][channel]}
        if role == "thor":
            review = read_json(template_path)
            review.update(profile=bundle["packet"]["profile"], media_sha256=bundle["packet"]["media_sha256"])
            entry["review"] = review
        elif role == "pepper":
            entry["approved"] = False
        elif role == "iron_man":
            entry.update(approved=False, technical_claims_verified=False, evidence="")
        else:
            entry.update(dict.fromkeys(OWNER_FLAGS, False))
            entry["review_ballots_sha256"] = {}
        out[channel] = entry
    return out


def validate_votes(role, bundle, votes):
    require(isinstance(votes, dict) and set(votes) == set(worker.CHANNELS), "two channel votes required")
    extra = {"thor": {"review"}, "pepper": {"approved"},
             "iron_man": {"approved", "technical_claims_verified", "evidence"},
             "owner": set(OWNER_FLAGS) | {"review_ballots_sha256"}}[role]
    for channel in worker.CHANNELS:
        entry = votes[channel]
        require(set(entry) == {"fingerprint"} | extra and
                entry["fingerprint"] == bundle["fingerprints"][channel],
                "vote not bound to the exact reviewed candidate")
        if role == "thor":
            score = worker.queue.render.thor.assess(bundle["packet"], entry["review"])
            require(score["rubric_pass"] and score["score"] >= 95, "THOR review gate did not pass")
        elif role == "iron_man":
            require(worker.technical_pass(entry), "technical review and evidence required")
        elif role == "owner":
            require(all(entry[k] is True for k in OWNER_FLAGS), "explicit owner attestation missing")
            hashes = entry["review_ballots_sha256"]
            require(isinstance(hashes, dict) and set(hashes) == set(worker.REVIEWERS)
                    and all(isinstance(v, str) and worker.queue.render.HEX.fullmatch(v) for v in hashes.values()),
                    "all independent ballot digests required")
        else:
            require(all(entry[k] is True for k in extra), "explicit approval/attestation missing")


def authenticated_votes(role, slot, envelope, keys):
    verifier = Path(__file__).with_name("verify_voice.mjs")
    checked = subprocess.run(["node", str(verifier), role, slot],
                             input=json.dumps(envelope, allow_nan=False).encode(),
                             env=dict(os.environ, VOICE_PUBLIC_KEYS=json.dumps(keys)),
                             capture_output=True, check=True, timeout=10)
    return json.loads(checked.stdout)


def owner_prerequisites(slot, bundle, votes, proofs, keys):
    require(isinstance(proofs, dict) and set(proofs) == set(worker.REVIEWERS),
            "three actual signed independent ballots required")
    hashes = {role: worker.digest(proofs[role]) for role in worker.REVIEWERS}
    verified = {}
    for role in worker.REVIEWERS:
        verified[role] = authenticated_votes(role, slot, proofs[role], keys)
        validate_votes(role, bundle, verified[role])
    for channel in worker.CHANNELS:
        worker.independent_pass(bundle["packet"], channel, bundle["candidates"][channel], verified)
        require(votes[channel]["review_ballots_sha256"] == hashes, "owner proof mismatch")


def signed_ballot(role, slot, bundle, votes, private_key, keys, proofs=None):
    require(role in ROLES and worker.queue.JOB.fullmatch(slot), "invalid role/slot")
    validate_votes(role, bundle, votes)
    if role == "owner":
        owner_prerequisites(slot, bundle, votes, proofs, keys)
    else:
        require(proofs is None, "unexpected owner proof input")
    payload = json.dumps(dict(scope="owner-voice/v1", role=role, slot=slot, votes=votes),
                         ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    result = subprocess.run(["node", "-e", SIGN_JS, str(Path(private_key).resolve(strict=True))],
                            input=payload, capture_output=True, check=True, timeout=10)
    envelope = json.loads(result.stdout)
    # Verify with the exact existing production verifier; never accept a
    # private key whose public key is not enrolled for this role.
    verifier = Path(__file__).with_name("verify_voice.mjs")
    checked = subprocess.run(["node", str(verifier), role, slot], input=result.stdout,
                             env=dict(os.environ, VOICE_PUBLIC_KEYS=json.dumps(keys)),
                             capture_output=True, check=True, timeout=10)
    require(json.loads(checked.stdout) == votes, "signed votes changed")
    return envelope


def write_new(path, data):
    # Exclusive creation; no overwriting a prior review or signed ballot.
    with Path(path).open("x", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("template", "sign"))
    parser.add_argument("--role", required=True, choices=ROLES)
    parser.add_argument("--slot", required=True)
    parser.add_argument("--bundle", required=True)
    parser.add_argument("--video", required=True)
    parser.add_argument("--cover", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--votes")
    parser.add_argument("--private-key")
    parser.add_argument("--public-keys")
    parser.add_argument("--review-proofs", help="owner only: private JSON mapping reviewer roles to signed envelopes")
    args = parser.parse_args()
    require(worker.queue.JOB.fullmatch(args.slot), "invalid slot")
    bundle = read_json(args.bundle)
    validate_bundle(bundle, args.video, args.cover)
    if args.operation == "template":
        write_new(args.output, blank_votes(args.role, bundle))
        print("UNAPPROVED_TEMPLATE: review exact media, cover and channel metadata before completing.")
    else:
        require(args.votes and args.private_key and args.public_keys, "signing inputs required")
        result = signed_ballot(args.role, args.slot, bundle, read_json(args.votes),
                               args.private_key, read_json(args.public_keys),
                               read_json(args.review_proofs) if args.review_proofs else None)
        write_new(args.output, result)
        print("SIGNED_BALLOT: not registered or published; upload only using independently scoped identity.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        raise SystemExit("Reviewer ballot held: invalid inputs, incomplete review or key mismatch.") from None


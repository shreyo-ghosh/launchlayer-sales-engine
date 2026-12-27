# P0 independent reviewer enrollment — approved design, activation still gated

Approved architecture: existing private hosted owner-voice worker, existing Hawkeye
scheduler and existing INR 300 monthly ceiling. This proposal adds no paid service
or provider. Enrollment is a one-time operator action, not a daily owner action.
The responsible owner approved the design on 27 Dec 2026. Do not enroll until four distinct
independently controlled execution identities are available. Different model
names, private-key files or AWS roles under one shared runtime do not prove
independent custody.

## Roles and custody

| Principal | Read | Write | Explicitly excluded |
|---|---|---|---|
| producer | own incoming slot | frozen incoming slot only | review, ballots, campaign, provider credentials |
| hosted worker | incoming, pinned model, review, ballots, campaign media as existing runbook | conditional claims/review/registered and content-addressed campaign media | ballot writes, provider credentials, deletion |
| THOR | exact private review bundle and referenced media versions | only thor/SLOT immutable ballot | Pepper/Iron Man/owner ballots, intake, registration, posting |
| Pepper | same exact private assets | only pepper/SLOT immutable ballot | THOR/Iron Man/owner ballots, intake, registration, posting |
| Iron Man | same exact private assets | only iron_man/SLOT immutable ballot | other ballots, intake, registration, posting |
| delegated owner | same exact private assets plus authorized rights/source facts and privately delivered signed prerequisite envelopes | only owner/SLOT immutable ballot | writing or S3 reading other ballot paths, intake, registration, posting |
| Hawkeye | existing reviewed intake and exact immutable media | existing ledger and guarded release | no change |

Bind each reviewer role's AWS session to its own pre-existing, independently
controlled identity. For example, separately administered external GitHub OIDC
repositories/environments can be used only if they actually preserve distinct
signing custody. Verify issuer, audience, subject, trust policy, role permissions,
separate custodian control and no ability for the producer/worker to sign on their
behalf. The owner-controlled thor-audit account does not by itself meet this
requirement. Do not create new shared credentials, broaden existing policies or
give reviewers Lambda invocation/publishing access.

Use private versioned bucket and public access blocks from the existing runbook.
For the hosted read-only intake helper, allow GetBucketVersioning and GetBucketPublicAccessBlock on the exact bucket (no object access through those actions).
A reviewer needs S3 GetObject (including own ballot readback for reconciliation) for the exact owner-voice/v1/review/SLOT object and
GetObjectVersion for the referenced hawkeye-campaign/SHA.mp4 and SHA.jpg versions. Restrict each GetObjectVersion grant by the exact s3:VersionId; no unversioned media read.
Give conditional PutObject only for their owner-voice/v1/ROLE/SLOT ballot;
enforce no overwrite, no delete, no access to other roles' ballots. Verify the
effective IAM/bucket policy, including missing-object behavior and conditional
writes, in production. Do not grant bucket-wide List/Get/Put or SSM secrets.
Restrict to slot-specific paths where possible; reissue scoped access for a new
slot. Keep private key under each signer's own access controls, never on the
producer, hosted worker, in GitHub variables, logs or this repository. Register
only independently verified Ed25519 SPKI public PEMs in VOICE_PUBLIC_KEYS.

## Finished media (optional, still same review and budget gates)

For a pre-rendered product video, provide only:
- video.mp4 (<=12,000,000 bytes)
- cover.jpg (<=2,000,000 bytes)
- metadata.json (two channels, same schema as owner-voice inputs, accurate synthetic disclosure)
- finished.json (upload last): schema=1, profile="short" (or flagship),
  video_sha256, cover_sha256, metadata_sha256, each SHA-256 of the exact file bytes.

No production.json may exist for that slot. The worker independently decodes
the MP4 with the existing THOR inspector and requires every machine gate.
It uses the same immutable claim, exact object versions/fingerprints, review
bundle and authenticated ballots. A machine pass is not publication approval.
Synthetic narration/source provenance must be verified by the delegated owner
accurately, not represented as the owner's voice. Rights, speaker/source,
captions and script attestations remain mandatory. No fake or placeholder
approval may be signed. Revision requires a new candidate and new reviews.

## Offline reviewer utility

Each reviewer runs this using their independent runtime after downloading the
review bundle and the exact referenced media versions as authorized. Do not
download a mutable latest version in place of the referenced version.

```
python launchlayer-operations/review_voice.py template --role thor --slot SLOT --bundle review.json --video video.mp4 --cover cover.jpg --output votes.json
```

Inspect full video playback, cover, and each channel's metadata. Complete the
unapproved votes.json template with truthful evidence/attestations. Use the full
existing THOR rubric; a score under 95 or failed creative/opening/critical gate
cannot be signed. Each signer must separately verify that the slot and media
are the intended ones, and the public key set matches the authorized enrollment.

```
python launchlayer-operations/review_voice.py sign --role thor --slot SLOT --bundle review.json --video video.mp4 --cover cover.jpg --votes votes.json --private-key PRIVATE_PEM --public-keys enrolled-public-keys.json --output ballot.json
```

Replace the role with pepper, iron_man or owner on their respective independent runtimes.
Iron Man must explicitly approve and verify technical claims in the exact media and
metadata, with concise actual evidence (20–2000 characters) for each platform.
For owner signing, the three reviewers privately deliver their signed envelopes
through an authorized channel to the owner reviewer only; never share keys.
Use a private JSON mapping thor, pepper, iron_man to the complete signed envelopes
as --review-proofs. Fill each owner vote's review_ballots_sha256 with the canonical
SHA-256 of each signed envelope (worker.digest); the helper verifies each signature,
slot, exact fingerprints and passed review before signing. The hosted worker
rechecks those digests against the actual S3 ballots before registration. No
owner signature can substitute for any independent reviewer.

The helper verifies exact bytes, immutable references, fingerprint, existing
THOR rubric and signer key with the production verifier. It does not invent
scores, create keys, inspect playback on the reviewer's behalf or upload anything.
Use authenticated, role-scoped credentials to upload ballot.json conditionally
to the matching role/slot only. Reconcile an existing ballot instead of overwriting.

## Slot-specific policy draft

After obtaining the actual immutable reviewed bundle, generate one local policy
draft per dedicated identity (no AWS write):

```
python launchlayer-operations/reviewer_policy.py --role iron_man --slot SLOT --bundle review.json --video video.mp4 --cover cover.jpg --output policy.json
```

The output permits only exact review and own ballot readback, exact version media
reads, bucket safety readback and conditional own ballot writes. Use the scoped
allow-list as both the identity policy and permissions boundary only after custody
and effective permissions are independently verified. Check resource policies,
session grants and trust paths for bypass; the draft does not prove enforcement.
S3 conditional creation protects the current object; deny deletes and verify
no prior deletion markers or alternate write grants. Never attach this to an
existing unrelated role.

## Custody verification before enrollment

Record the separately controlled execution principal and custodian for each of the
four identities; independently obtain its public key fingerprint and verify proof
of possession on a fresh challenge (not a publication ballot). Confirm exact OIDC
issuer/audience/subject, permissions boundary, effective role and bucket policies,
and that producer, hosted worker, other reviewers and repository administrators
cannot obtain each signing key or alter that signer's execution. An IAM role or
four distinct public keys by themselves do not prove this. Verify reviewer read
of exact versions and conditional write only of its own ballot; test denial of
other ballots, deletion, overwrite, unversioned media reads, SSM, role assumption
and Lambda invocation using policy simulation or safe negative probes. Never
upload a test ballot into an actual publication slot. If any identity, key custody
or permission is unverifiable, do not set VOICE_PUBLIC_KEYS or VOICE_SLOT.

The hosted worker is a trusted registering runtime: the existing Hawkeye Lambda
reviewed-intake action accepts fingerprint-bound attestations from that runtime.
The four signatures are verified by the worker, not independently by Lambda.
A broadly callable Lambda or compromised registering principal is not a proof
of end-to-end custody isolation; verify existing invocation grants and do not
activate if untrusted callers can bypass this boundary.

## Today's target (27 Dec, 19:00 IST)

Target one reviewed Part 2 marketing short on Instagram and YouTube in the
existing half-hour slot. It is a target, not a booked/published campaign.
Keep Part 1 out of the intake because it was manually posted.

1. Before 10:00 IST: approve design, enroll independently controlled signers,
   check budget/Actions allowance, protected CI, slot and duplicate status.
2. Before 12:00 IST: stage frozen private input, dispatch hosted worker.
3. Before 14:00 IST: review exact media and upload all valid separate ballots.
4. Before 16:00 IST: register, observe both future campaign slots and fresh
   budget, verify no duplicates; wait for native scheduler to publish at 19:00.
5. After 19:00 IST: verify both provider receipts, fresh readback and following
   scheduler tick; no manual replay of uncertain attempts.

If enrollment, quality, rights, budget, registration or cadence checks fail,
hold publication. Never move a time already included in a fingerprint, fabricate
votes, bypass gate, clear claim or replay uncertain media. Clear VOICE_SLOT
after registration as in existing runbook. Current cloud workers still need
live credentials and validated configuration; no public posting is attested by
this proposal.


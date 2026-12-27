# Hosted owner narration

The workflow stays inactive without VOICE_ROLE_ARN, VOICE_SLOT and VOICE_PUBLIC_KEYS.
Use a unique slot identifier for each production. Keep it selected through registration.
The schedule polls four times a day. Allow time for review and a future half-hour slot.
Clear VOICE_SLOT after registration. Confirm included Actions minutes and combined
monthly spend within INR 300 before activation. Keep paid overage disabled.
The existing fresh Hawkeye budget record is mandatory even before first staging.

## Private access

Use GitHub OIDC restricted to this repository's main branch and sts.amazonaws.com.
Use the existing Hawkeye bucket in ap-south-1 with versioning and all public access
blocks enabled. The worker needs bucket versioning and public access block read,
prefix-scoped ListBucket for missing keys, GetObject under owner-voice/v1/ and
hawkeye-campaign/, conditional PutObject only for claims, review, registered and
hawkeye-campaign/, and InvokeFunction on launchlayer-hawkeye. No deletion, provider
credentials or ballot writes. Restrict producer writes to incoming and model
provisioning to an administrator. Give each reviewer private read access to the
review bundle and referenced media versions and write access only to their own
ballot prefix. Never commit media, private keys or ballots. Verify policies before use.

## Slot lifecycle

Paths below are relative to owner-voice/v1/. Provision model/ from the four
checksum-pinned small checkpoint files. In incoming/SLOT/ use the production.json,
script, footage and assigned recording from r14-owner-voice-queue.md. Include a
JPEG cover.jpg up to 2 MB and metadata.json keyed by Instagram and YouTube.
Each value contains publish_at with offset, title, copy, tags and synthetic_disclosure
according to Hawkeye schema 1. Upload complete objects and freeze the slot.
The worker sets the immutable video and cover references. Video must fit 12 MB.

Review review/SLOT and play the exact hawkeye-campaign/SHA.mp4 version with its
cover and metadata. VOICE_PUBLIC_KEYS is a JSON object mapping thor, pepper, iron_man and
owner to four distinct Ed25519 SPKI public PEM strings. Verify key ownership separately.
Each signer signs the original UTF-8 JSON bytes of an object containing scope
"owner-voice/v1", role, slot and votes. Each votes object maps Instagram and
YouTube to separate entries with the corresponding exact fingerprint from the
bundle. Include these additional fields in each entry.

* thor supplies review using thor/final-media-review-template.json after full
  playback with timestamped evidence for every dimension.
* pepper supplies approved after editorial review.
* iron_man supplies approved, technical_claims_verified and bounded actual evidence.
* owner supplies approved, rights_clear, speaker_verified, captions_verified and
  script_verified. All five must be true; also supply review_ballots_sha256 mapping
  the three independent roles to the canonical SHA-256 of their signed envelopes.
  Before owner signing, use --review-proofs with the actual separate signed envelopes.
  The worker verifies all four signatures and proof equality. Legacy three-key
  configurations fail closed. No signer enrollment is implied by a code merge.

Upload an envelope with payload (base64 of signed bytes) and signature (base64
of detached Ed25519 signature) at ROLE/SLOT. No private key belongs on the runner.
Any changed fingerprint requires new votes. Registration uses Hawkeye reviewed
intake only. The existing scheduled publisher owns promotion, reservations and
provider reconciliation. Registration alone does not prove publication.

A claim without a review bundle requires investigation. Never clear a claim or
requeue uncertain media automatically. Missing inputs or approvals resume on
the next poll. An interrupted registration can reconcile through ALREADY_REGISTERED.
For acceptance verify budget, signed reviews, campaign slots, reservation and
one provider receipt plus live provider readback per channel. Recheck after
another scheduled tick for duplicate attempts with the laptop offline.


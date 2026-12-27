# Optional Avengers custody rehearsal

Status **HELD**. [Independent enrollment](p0-reviewer-enrollment.md) remains the default.
PR #98 at 8ce6243 checks distinct Ed25519 keys, signed channel votes and
owner prerequisite hashes. The worker turns these into Hawkeye attestations.
Hawkeye trusts the registering principal. Distinct keys alone cannot establish
independent administration. Existing v1 ballots have no signed expiry, and
Store.read selects the current review or ballot. Leave that protocol untouched.

## Local contract

Run `python -B -m unittest test_managed_review` from launchlayer-operations with
Node on PATH. Fixtures use temporary test keys and an in-memory S3 double.
There is no environment switch, workflow, credential loader or release adapter.

* Pin slot, review VersionId and public registry outside producer inputs. Each
  isolated runtime binds managed_review.signer(role, keys, sign_bytes) once.
  Only the runtime supplies the raw Ed25519 signing capability. Never expose
  an arbitrary signing endpoint. Supply the reviewed votes to the returned
  submit function. It rechecks both media versions and bytes before signing.
* Pepper approves editorial content, Iron Man verifies technical claims with
  evidence and THOR reviews full playback, opening and rubric at 95 or above.
  Use review_voice.blank_votes as the starting point. Deliver exact signed
  messages privately to the delegated Business Owner via a read-only collector.
  For each channel set review_ballots_sha256 to the role mapping of
  managed_review.sha(envelope). Require affirmative rights, speaker, captions,
  script and approval, plus disclosure_verified=True after comparing both
  disclosures to the source facts. Missing facts mean hold.
* All signers use sorted compact ASCII JSON, a distinct scope, exact bundle
  digest and integer UTC epoch seconds. Reject future or hour-old signatures.
  The owner signs only after verifying all three proofs. seal repeats verification
  using four pinned ballot versions and conditionally records HELD by video
  SHA-256. No registration, release, logging of media or automatic retry.
  All exceptions stop processing. Use a single-attempt client and disable
  orchestration retries. On timeout, conflict, absent receipt or uncertain
  provider state freeze the slot and reconcile versions, claims, native ledger
  and receipts read-only. Never clear claims, replay media or reschedule it.
  The hold covers identical bytes in this namespace only. It cannot detect
  re-encodes, manual posts or legacy campaigns. Exclude Part 1 and all past media.

## One-time enrollment proposal requiring separate owner approval

1. Record the owner's acceptance of common administration, named delegates,
   evidence sources, permitted channels, expiration and revocation authority.
   Keep independent custody if separate administrators are required. Check
   existing free allowance and INR 300/month ceiling including storage and CI.
   Hold on stale or unavailable cost data. No paid providers or PATs.
2. After authorization, isolate four ephemeral runners with separate protected
   environments, no shared caches or writable artifacts, pinned reviewed code
   and actions, protected branches and no untrusted PR execution. Bind each
   short-lived AWS session to GitHub OIDC issuer token.actions.githubusercontent.com,
   exact audience sts.amazonaws.com and exact subject
   `repo:shreyo-ghosh/launchlayer-sales-engine:environment:REVIEWER_ENV`
   replacing REVIEWER_ENV with one unique protected environment per role.
   Restrict deployment branches separately. Grant only id-token write and
   contents read. Deny role chaining, IAM edits and signing for another role.
3. Enroll one distinct Ed25519 key per runtime in existing isolated key stores
   with non-exportable signing where available. Verify SPKI fingerprints out
   of band, pin public registry and trusted clock, audit access. Never store
   private material in repository, shared worker, logs or workflow variables.
   If isolation is unavailable stay held. Revoke compromised sessions and keys,
   invalidate pending proofs and re-enroll before considering new work.
4. Validate effective permissions on synthetic data. Require the existing
   private bucket, versioning enabled and all public access blocks. Grant bucket
   safety reads and GetObjectVersion only on exact review/SLOT under owner-voice/v1
   and referenced hawkeye-campaign objects with exact s3:VersionId conditions.
   Each signer gets PutObject only on avengers-managed/v1/ROLE/SLOT with
   s3:if-none-match equal to *. Enforce conditional creation at bucket level,
   deny deletes, version removal, lifecycle replacement and unversioned reads.
   Only the separate collector reads pinned ballot versions and writes a
   conditional held/SHA under the managed prefix. No listing, provider secrets,
   Lambda invocation, production ballots or registration. Scope each new
   session to its slot and versions. Test denied operations and receipt recovery.
5. Require separate approval for policy changes and again for any activation.
   Before integration require verified machine inspection, cross-lane duplicate
   checks, fresh budget and a trusted verifier at the native Hawkeye boundary.
   Keep native Hawkeye as sole publisher. Never translate managed signatures
   into independent approvals.

## Residual threats

A shared repository or AWS administrator can replace workflow code, alter
trust, substitute keys, disable retention or impersonate all four roles.
Separate execution limits a single compromised runner but cannot prevent
administrator collusion. Independently administered custody needs distinct
controllers over code, keys, registry and access changes. Conditional writes
are not WORM storage. A malicious producer can misstate machine results or
rights. Signatures prove assertions, not their truth. A compromised registrar
could bypass the worker. Monitor changes outside the shared trust boundary
and suspend on drift. No live IAM, retention, clock, credential, cost or
publication guarantees are established by these tests.

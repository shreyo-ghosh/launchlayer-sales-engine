# Native campaign ingestion — controlled candidate

No Publora calls are needed for Instagram or YouTube campaign delivery. The existing half-hour Nick Fury tick invokes Hawkeye; a dedicated immutable campaign ledger takes priority over generic short-video reserve entries on the active dates. Future slots are ignored, elapsed slots are not replayed. LinkedIn remains on its existing route.

## Deployment gate

This is not a production deployment. Run CI and an independent THOR engineering review, merge the reviewed release, verify/deploy through the existing code-only OIDC workflow, and independently check the deployed package and runtime IAM/settings. R13 PR 68 also changes manager.py; rebase and repeat the exact-head checks if it merges first. Do not disable protections or enable the publisher without checking single-writer ownership.

Current checked-in Terraform predates parts of the owner-applied autonomy settings. Do not apply the whole module blindly. Required runtime prerequisites: both manager and Hawkeye AUTONOMY_ENABLED and AUTO_PUBLISH_ENABLED, approved global/channel autonomy configuration, disabled legacy publisher, existing half-hour EventBridge tick, fresh verified budget evidence, native credentials and destination identity, and scoped DynamoDB access to delivery/autonomy keys. The new S3 permission is only s3:GetObjectVersion on arn:aws:s3:::launchlayer-sales-dev-197517025619-ap-south-1/hawkeye-campaign/*. Review live role drift and grant only that prefix permission if missing. Do not make the bucket public or print tokens. YouTube needs upload and identity/readback capability; Instagram needs native publishing access. The native media is read from a private versioned object and validated byte-for-byte. Meta receives short-lived presigned URLs, including the cover. YouTube Shorts custom thumbnails are not promised; the cover is retained for review/mobile frame selection. No automatic public retry after an uncertain provider write.

## Operator staging

From the authenticated owner workstation, validate locally:

    python bootstrap/hawkeye_campaign.py --pack PATH_TO_Hawkeye_EP01_Native_Publishing_Pack.zip

After reviewing the deployment/permissions, prepare private objects and the exact candidate fingerprints:

    python bootstrap/hawkeye_campaign.py --pack PATH_TO_Hawkeye_EP01_Native_Publishing_Pack.zip --prepare

The generated hawkeye-native-candidates.json is private. It contains no approvals. Obtain actual Pepper, Iron Man, THOR final-media and business-owner review evidence for each exact fingerprint (including both platforms' metadata and version IDs). Supply a separate JSON file with schema: 1 and reviews mapping each candidate fingerprint to rights_clear=true, technical_review, owner_approval, pepper_review, thor_final_review (all equal the candidate fingerprint), thor_score, and thor_opening_review (fingerprint, reviewer THOR, stage FINAL_MEDIA, critical_defects false, and five named scores specificity/curiosity/visible_proof/truthfulness/audience_fit). Do not fill these from fixtures or invent scores. THOR final score must be at least 95 and opening at least 18/20. The approved record is the existing owner-trusted review format, not cryptographic proof of reviewer identity.

    python bootstrap/hawkeye_campaign.py --stage --reviews PATH_TO_REAL_REVIEW_JSON

Staging never publishes immediately. It refuses elapsed slots, a conflicting active campaign, wrong account and invalid review bindings. Check the returned STAGED receipt and reconcile provider IDs after the scheduled window. An elapsed slot or an unconfirmed Instagram container requires explicit operator reconciliation rather than catch-up. The current candidate supports one bounded campaign at a time; replacing an old ledger needs an explicit reviewed reconciliation procedure.

The CLI requires existing owner AWS access and boto3; no access key should be supplied to chat. Storage/request usage is not guaranteed zero; honor the existing INR 300 budget. No new service subscription.

## Automated approved-reserve promotion

Once independently reviewed exact native assets are present in the existing authenticated approved-assets reserve, Hawkeye promotes future entries into the immutable campaign at its normal tick or via budget recovery. No owner-side staging command or new IAM grant is required for promotion. Recovery runs after successful main CD and daily. A missing reserve is a real blocker, not success. Elapsed slots are excluded without retiming or changing fingerprints. Existing campaigns are not replaced. A normal tick may append additional independently reviewed future slots to the same ledger using an exact previous-value compare-and-swap; existing entries, their approval fingerprints and receipt keys are preserved. Duplicate channel/day, repeated channel/media SHA, uncertain new fingerprints, stale budget, elapsed new slots and capacity violations fail closed. Up to 40 exact reviewed slots remain bounded to the existing ledger; this is not indefinite campaign rollover. The existing delivery path validates private S3 object versions and bytes before any provider write. Production acceptance still requires staged assets and platform receipts/readback; this automation does not generate or approve media.

## Private reviewed-native intake (no daily AWS staging command)

The existing owner-authenticated `POST /nick-fury` now accepts `nick_fury_ingest_reviewed_native` with an exact reviewed batch of at most two future platform assets and `confirm: true`. It uses the existing manager-to-Hawkeye permission, verifies each exact S3 object version and SHA256 through the existing scoped read helper, and records the separate revision-guarded native intake ledger. It does not call any publishing provider. The normal approved-reserve promotion reads this ledger as well as existing native reserve records and still requires a fresh verified budget. Generic reserve replacement cannot erase the private native intake. Identical content cannot be requeued on the same channel merely by changing its metadata or posting time. Existing active campaigns remain immutable; explicit reconciliation is still required before replacement.

A producer with a current authenticated owner session can use `python bootstrap/hawkeye_campaign.py --register --candidate PRIVATE_CANDIDATE_JSON --reviews PRIVATE_REVIEW_JSON` after media is privately uploaded and the actual fingerprint-bound reviews are obtained. Supply the existing owner ID token in the worker process environment (`FRIDAY_OWNER_ID_TOKEN`), not on the command line, in source control, or in chat. No new token handling or AWS privileges. The token must be renewed by an existing authorized session; unattended renewal/media upload is a separate prerequisite. The returned registration receipt is not a publishing or provider receipt. Check current campaign status before retry, never replay past slots or manually published media. The repo is public: keep candidates, reviews, credentials and unpublished media out of Git.

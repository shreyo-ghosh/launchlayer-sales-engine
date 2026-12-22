# Operation Community Growth — private review pilot

Purpose: earn trust through original, helpful technical contributions to relevant
YouTube and Instagram discussions. There is no enabled unattended publisher; a separate guarded native YouTube
adapter is available for authorized execution. Links, promotional replies, reciprocal engagements and blind
retries are excluded. Never use the user's personal account.

Pepper scouts relevant recent public discussions and writes 1–5 individually
tailored candidates only when useful. Prefer recent uploads with a live discussion.
Save private evidence (title, permalink and what the post teaches) with each
candidate. If native content cannot be checked, label the evidence public_index
and hold it for verification. Iron Man verifies each factual technical claim.
User reviews the **exact** account, target and text before any public comment.
FRIDAY records manually reported outcomes and later actual observed replies.

The SQLite ledger is deliberately local/private, not in a Lambda, public GitHub
repository, artifact logs or shared checkout. Keep it in an owner-private
directory. Do not commit candidates, evidence, database, approvals or receipts;
tests use fictitious fixtures only. No provider credentials, IAM or new spend.

Run from the repository with Python 3.12+:

    python launchlayer-operations/community_engagement.py --db /private/path/community.db stage --candidates /private/path/candidates.json
    python launchlayer-operations/community_engagement.py --db /private/path/community.db list

Each candidate is a JSON object with platform (youtube or instagram), account
(brand @handle), target_url (exact native video/post), creator, title,
evidence_url, evidence_note, evidence_status (public_index or native_read), and
text (original substantive link-free comment). An index may identify a target
but doesn't prove it is currently accessible or open for commenting.

After an actual human approval of the fingerprint and confirmed source
and technical checks, the authorized local operator may record:

    python launchlayer-operations/community_engagement.py --db /private/path/community.db approve EXACT_FINGERPRINT --owner-confirmed --source-checked --technical-checked

Do NOT set these flags based on a search result, inferred permission or blanket
approval. Approval is not a provider receipt. Next reserve the approved exact
candidate before the operator manually posts from the reviewed brand account:

    python launchlayer-operations/community_engagement.py --db /private/path/community.db reserve EXACT_FINGERPRINT

Reservation enforces at most five total comments per IST day and one per creator
per platform per day, in addition to duplicate target and text prevention. The
cap is an internal pilot limit, not a platform safety guarantee. Always stop
when no valuable contribution is available.

Record reported_posted only with genuine operator evidence, uncertain on unknown
results, not_posted if confirmed not sent. The ledger never claims provider
verification and reserved/uncertain outcomes cannot automatically be retried.

    python launchlayer-operations/community_engagement.py --db /private/path/community.db record EXACT_FINGERPRINT uncertain --evidence "No provider confirmation"

Run the contract tests:

    python -m unittest discover -s launchlayer-operations -p test_community_engagement.py -v

Acceptance: track actual comments, replies, platform profile visits and follow
growth separately; do not attribute all new viewers to comments or invent
metrics. A live provider test requires explicit exact-text approval and an
available authorized platform operation. The local CLI is not a scheduled
cloud publication service or an authenticated remote approval endpoint.


## Hawkeye native YouTube adapter (optional, disabled by default)

The separate `hawkeye_community.py` adapter implements the official YouTube
Data API top-level video comment operation; the existing native video uploader,
schedule, IAM and SSM parameter are unchanged. Instagram third-party media
comment publication remains unsupported by this adapter. Meta comment
moderation/replies on owned media do not authorize arbitrary third-party posts.

Read-only credential capability check (from an already authorized private AWS
execution environment with boto3 and existing SSM read permission):

    python launchlayer-operations/hawkeye_community.py --db /private/path/community.db check-auth

It uses the existing SecureString read-only and verifies both the provider's
actual refreshed scope (youtube.force-ssl) and exact existing brand channel ID.
Do not print credentials, overwrite upload tokens, add broad permissions, or
initiate unauthorized consent. If the scope is absent or unproven, stop and
use a one-time owner-confirmed OAuth authorization through the existing secure
credential setup; the upload capability must remain intact. This check never
posts a comment. The official scope is broader than comment creation, so
provider consent must be explicit and credential access remain least privilege.

After exact source and technical review and explicit approval of the immutable
fingerprint, **read only**:

    python launchlayer-operations/hawkeye_community.py --db /private/path/community.db preflight EXACT_FINGERPRINT

The API checks the public third-party video ID/title, comment availability,
bounded recent brand-comment duplicate scan and authorized brand identity.
Metadata is not evidence that the whole video was reviewed. A large discussion
where the bounded scan is incomplete stops safely rather than sending blindly.

The actual send API is `publish(ledger, fingerprint, provider, checkpoint)`:
it performs native preflight, reserves atomically in the original review queue,
and requires a durable checkpoint of that reservation before the single write.
The orchestrator's checkpoint MUST implement a real optimistic compare-and-swap
of the canonical ledger for shared or materialized queues; a failure/uncertain
commit is a stop. Only the run that acquired that reservation may write, never a
later process resuming a reserved item. On an uncertain insert or readback,
record uncertain and never retry. Provider success requires exact comment ID,
author channel, target video and text readback. This is authenticated readback,
not independent proof of public visibility. Save outcomes with CAS too.

For a sole authoritative local SQLite database outside Library and never
mirrored into another writable database, the explicitly opted-in CLI can use
synchronous FULL local commits:

    python launchlayer-operations/hawkeye_community.py --db /private/path/community.db publish EXACT_FINGERPRINT --authoritative-local-ledger

Do not use this flag to bypass the existing Library canonical ledger or migrate
without a verified single-writer handoff. Library-materialized files are explicitly rejected by direct CLI publish.
For the existing shared Library ledger, the scheduled orchestrator can use
the separate blocking stdin/stdout bridge:

    python launchlayer-operations/hawkeye_community.py --db /private/path/community.db publish-shared EXACT_FINGERPRINT

Start only after verifying the exact Library ID/current version and
materializing that revision into a private, DELETE-journal SQLite file.
The child prints a LIBRARY_CAS_REQUIRED JSON object at each checkpoint.
The host must use the actual Library replacement operation on that exact file,
with the announced expected_current_version, confirm successful replacement
of the same ID and incremented version, apply returned Library xattrs to the
same path, then send exactly one JSON line containing:
type LIBRARY_CAS_COMMITTED, same phase, library_file_id, fingerprint, sha256,
and current_version_number (expected_current_version + 1).
Do not acknowledge a conflict, timeout, partial/uncertain save or different
ID/hash. Close the process input or stop; do not restart a reserved attempt.
The reservation checkpoint is before the single insert; the outcome checkpoint
is after the actual provider result. Any conflict or lost acknowledgement
fails closed. If outcome save is uncertain, reconcile read-only; do not resend.
The subprocess verifies the xattrs, version and exact bytes on acknowledgement.
This bridge presupposes a trusted host performing real Library CAS, not a
simulated acknowledgement in a production run. Mocked checkpoint tests are
not evidence of live cross-system integration. No automatic provider writes
have been enabled. Never post a comment for which exact approval and
native source verification are absent.

Run all regression and mocked native provider contract tests:

    python -m unittest discover -s launchlayer-operations -p 'test_*community*.py' -v

Provider docs:
- https://developers.google.com/youtube/data/reference/rest/v3/commentThreads/insert
- https://developers.google.com/youtube/data/reference/rest/v3/comments/list
- https://developers.facebook.com/docs/business-sdk/common-scenarios/instagram-management

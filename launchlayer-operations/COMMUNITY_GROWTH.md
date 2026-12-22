# Operation Community Growth — private review pilot

Purpose: earn trust through original, helpful technical contributions to relevant
YouTube and Instagram discussions. There is no automated comment publisher in
this release; links, promotional replies, reciprocal engagements and blind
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

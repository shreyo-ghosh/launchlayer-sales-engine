# Operation R5 — shared contracts and release coordination

Additive, review-only development on isolated branches. Existing CRM v1 is authoritative; do not rewrite its schema or infer contact permission. No live changes are authorized by this document.

- Lead: stable domain and evidence reference, source URL/date, explicit demand vs fit hypothesis, bounded score, next action and due date. No contact permission derived from score.
- Prospect state is separate from CRM deal stage. Qualification requires human-confirmed need, scope, buyer and next step; preserve existing QUALIFIED/DISCOVERY/PROPOSAL/WON/LOST stages.
- Commercial events: stable deduplication ID, type, timezone-aware timestamp, private evidence hash, source reference and owner scope. Never store customer records in this public repository.
- Money: decimal strings, explicit currency, separate contracts, invoices and receipts. Unknown is null. No mixed-currency aggregation. Never infer payment from WON.
- Observation: OBSERVED/PARTIAL/UNAVAILABLE/HELD/NOT_OBSERVED; incomplete counts null, verified zero permitted.
- Sending: existing exact approval, separate fresh send authorization, explicit permission, suppression, recipient locking, daily cap across first-contact and follow-up. No bypass or uncertain retry. No automatic sends in prototypes.
- Storage: owner-private keys, bounded CAS, backward-compatible migration, no TTL on consent/suppression. No production schema changes until review.
- Budget: INR 500/month target (with a 90% automated hard stop on autonomous paid AI calls; not an AWS billing cap). No new paid services or provider credits without approval.
- Branches are based on this shared foundation. PRs target main, merge foundation first; rebase/merge reviewed changes, rerun CI and THOR. Serialize shared production changes. Never commit secrets, PII, plans or state.
- Each sprint must supply unit tests, dependency review, private live evidence and rollback plan. A draft PR is not acceptance. Existing signed independent THOR closure remains required.
- Offline first: python -m unittest discover -s business -v. No AWS calls, model calls, or sends from these modules.
- S1: reconcile actual state privately, not blind apply; S3/4: no send activation before effective IAM, eligibility, suppression and owner approval; S6 company page only; S8 independently verify original evidence.

## Iteration 2 private operator boundary
Run read-only CLI from trusted Mumbai-targeted non-root AWS shell. Each tool requires exact authenticated owner and exclusive private output outside checkout. Never print or commit the private report. Live provider access only by explicit operator invocation. Draft PR tests use synthetic evidence; no CI live AWS/provider calls. No writes, sends, or applies authorized by these tools.

## Iteration 3 authenticated commercial API
FRIDAY existing authenticated POST boundary supports r5_business_view, r5_leads_preview/commit, and r5_proposal_preview. New owner-private #business-leads-v1 registry: max 200 records / 160 KB, CAS, no TTL, exact preview digest and confirmation, no change to CRM v1, no permission inference, no send. Conflicting duplicate evidence holds instead of overwriting. Proposal preview is read-only and never issues a quote. The current FRIDAY IAM policy already permits owner-scoped keys; verify deployed effective policy privately before accepting. No new role or deployment authorized. Worker and Vision cannot access new keys under their current policies. UI and operator export are separate dependent changes. The modified chat.py is also a member of Daredevil's package; update and verify package separately rather than assuming code parity.

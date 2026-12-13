# R12 consolidated growth execution

Build and test all changes in GitHub first. AWS is intentionally untouched until one consolidated release. PR #56/#57 supply Pepper, Black Widow and Doctor Strange evidence; #59 supplies an actual CI-tested Docker incident; this wave adds Vision daily account snapshots, a bounded learner-question sample, a cross-agent brief and previous-day feedback.

## One deployment only

1. Merge each exact-head PR after CI and THOR engineering; do not bypass branch rules.
2. From an existing authorized AWS CLI session, run `python bootstrap/r12_infra_readback.py`. Production readback via GitHub failed at iam:GetRole: AccessDenied; do not change the deployment role just for diagnostics. Review exact trust and policy evidence plus the infrastructure diff before a separate narrowly scoped baseline reconciliation.
3. Review current main SHA, dispatch existing Avengers CI/CD verify, confirm the actual changed packages, backups and unchanged configuration. Deploy the same verified main SHA through the existing gate; keep the review-only Daredevil settings. Deployment is sequential, not atomic; follow existing rollback runbook on partial failure.
4. Publish matching gated FRIDAY Pages release. Check native analytics and creator collection, authenticated owner-only dashboard and daily cache. Verify snapshot state and latest source timestamps. Do not confuse GitHub CI with production.
5. Review the business evidence before marking capabilities operational. Dec 14–20 IST is the fixed pilot window; if activation misses it, change campaign dates consistently across code, workflow and tests before release. Never backfill invented observations.

## Growth command

Daily existing analytics tick stores the first fresh native account counter snapshot per platform/day (up to seven days, expires after 45 days). FRIDAY reports each platform's own observed baseline and latest counter, not a campaign-attributed or rolling-window delta; missing observations stay unknown. A first observation is not necessarily sprint start. No new schedule, IAM, model, or infrastructure. A separate existing creator invocation samples at most three public videos, 15 comments each, and keeps up to five bounded technical questions per video, no author identity. Public comments are untrusted data. Worst-case 11 Data API list requests plus OAuth refresh; parallel bounded comment requests. No Instagram competitor permission is assumed.

The daily brief links dated topic evidence, learner questions, accepted prior inbound review, a single hook experiment, nine proposed agent deliverables and previous-day native checkpoint feedback. A topic from title matches is not proof of demand or performance. The default Docker pilot is explicitly unverified market-wise, although the lab passed Docker CI. Work requests are not new Lambda dispatches or claims of agent completion. Existing sales and final-media approval lanes remain unchanged.

## EP01 release checklist

- Spider-Man: record actual screen and voice; use CI-verified lab and production pack. No fabricated screenshots.
- Iron Man: capture exact failed and corrected requests on recording machine; reverify changed commands.
- THOR: independently review actual final media and bind approval to the exact immutable fingerprint. A CI lab pass is not final-media acceptance.
- Hawkeye: use channel-native packaging below, verify provider readiness and exact asset approval, reconcile after delivery.
- Captain America: inspect sampled questions and accepted inbound queue. No automated external comments or DMs. Reply only after rechecking identity and thread state.
- Vision/Pepper: record native 24h/72h post results, confirmed format, and Studio CTR/stayed-to-watch when available. No cross-format comparisons, invented causal effects or guaranteed growth.

Remaining work: actual media recording and final review, live production acceptance, Instagram competitor analytics, smaller-creator/outlier comparisons with confirmed formats, and direct specialist orchestration of the content-only lane. No public action, paid subscription, budget increase, or automatic release is authorized by this runbook.

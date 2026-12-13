# R12.10 consolidated release acceptance

This checklist separates engineering, production, and business acceptance. Complete the remaining R12 development and merge only after exact-head CI passes. No AWS deployment is requested during development. The final AWS session is a single consolidated release, not a claim of atomic multi-function update.

## A. Engineering acceptance

- Exact main SHA, all required CI and THOR engineering gate passed; confirm each relevant test actually ran, including five technical labs and real MP4 rejection/measurement tests.
- Offline R12 end-to-end test covers fixed/smaller research, owner isolation, once-per-day reservations, combined topic evidence, persisted draft, technical hold, campaign registration and matched observations. This simulates provider and DynamoDB boundaries, not live production.
- Review exact release diff, ensure no IAM expansion, new infrastructure, schedule, paid inference, sales or public authorization changes. One extra daily YouTube search consumes standard API quota; verify existing project limits.
- The R12 sprint is fixed Dec 14–20 IST; campaign registration ends Dec 23 and late readback Dec 24. If deployment misses this window, update date boundaries coherently in manager, FRIDAY, workflow, tests and docs before release. Do not invent a baseline.
- Current workflow capability handshake (r12-growth-v3) keeps new R12 actions dormant on the old FRIDAY package; an analytics-only pass is not evidence of R12 execution.

## B. One consolidated AWS release

1. Use an existing authorized AWS CLI session for the read-only `python bootstrap/r12_infra_readback.py`. GitHub deploy-role readback previously failed at iam:GetRole: AccessDenied. Confirm exact live role, trust, policy inventory and invoke-only policy; no permission expansion or baseline bypass. If it fails, stop and resolve through authorized access.
2. Review known Terraform baseline diff and actual deployed configuration, then reconcile the baseline only with that evidence. Record exact main release SHA after any reconciliation.
3. Use existing Avengers CI/CD workflow_dispatch with operation verify and expected_release_sha. Confirm the plan identifies only intended packages and settings, backup/rollback prerequisites, and review-only Daredevil. Do not proceed on unknown package/config drift.
4. Dispatch deploy with the identical verified SHA; inspect each sequential update and THOR deployment artifact. Stop on partial failure and use existing rollback procedure if necessary.
5. Publish matching gated FRIDAY dashboard; verify the runtime capability marker, sign-in owner isolation, provider identities, native source statuses, daily fixed and smaller-peer collection, private lane record, and no public action. A blocked source or pending reservation is a real blocker.
6. Review exact AWS billing and existing cap of INR 500/month; no new resources or paid subscriptions planned. Existing budget/approval guards remain in force. Verify actual spend before calling budget acceptance complete.

## C. Business acceptance (not implied by CI)

- Pepper: daily topic, source evidence, execution states, blockers and feedback visible. Black Widow: public cohort and learner questions; competitor format remains unconfirmed, Instagram competitor data unavailable.
- Spider-Man/Iron Man: record one lab with real terminal and narration; validate exact recording commands. THOR: inspect actual finished MP4, full playback, reviewer independence, rights/disclosure and exact fingerprint. Machine pass alone is not quality approval.
- Hawkeye: existing exact asset authorization and provider readiness gates; no automatic enablement. Captain America: review genuine questions; no automated external comments or DMs. 
- Vision: register published post IDs, confirm format and publication time, observe real 24h/72h metrics and capture Studio CTR/retention separately. Sparse or missing data is not a winner.
- Nick Fury: track live engineering, production, and business status separately. The scheduled content executor runs inside FRIDAY, not independent specialist Lambda invocations. Independent dispatch, authenticated human creative approval and actual marketing outcomes are not claimed complete.

A release is operational only after these observed checks, not because a PR was merged.

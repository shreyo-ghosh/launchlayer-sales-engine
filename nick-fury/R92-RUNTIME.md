# R9.2 — Pepper runtime review
Pepper is now represented in Nick Fury's existing scheduled tick and authenticated status projection (`plan.pepper_marketing`). No separate Lambda, EventBridge rule, model call, credential grant or publication route is added.
The deployed manager archive is single-file. The continuity policy is mirrored verbatim from pepper.py with namespaced identifiers and a CI parity test. A future reviewed multi-file packaging migration may remove the mirror.

## Evidence and limitations
The existing Hawkeye preflight supplies exact company channel identity, connection health and monthly quota. Same-day evidence older than six hours is not trusted. The existing channel_readiness function supplies technical review and approval state; it does not imply that a final video exists. Pepper emits independent channel work requests even when another channel is disconnected. The manager's existing social analytics fields remain the performance evidence, not inferred measurements.
The provider preflight is not a complete queue reconciliation, and no immutable approved-asset or usage ledger and fresh budget check are connected to this adapter. Thus the planner always fails closed to reconciliation, approved buffer days remain null, and publication_authorized remains false. Work requests are diagnostics, not dispatched tasks.

## Release
Require all PR checks, merge, then use the existing Avengers CI/CD workflow with operation=verify and expected_release_sha equal to the merged main commit. Review the code-only package plan before deploying through the established workflow. Check Thor deployment evidence and authenticated status after the next existing tick. No infrastructure changes or publication are part of this release.
Next integration: authoritative queue and per-channel delivery reconciliation, immutable final-asset approval and rights evidence, budget evidence, and a tested reservation adapter. Do not relax owner approval or THOR final-media review to claim autonomy.

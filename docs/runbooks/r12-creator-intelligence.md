# R12 wave 2A — Creator evidence and owner dashboard

Prerequisite: wave 1 code release and existing native analytics OAuth. The FRIDAY Live analytics panel now renders Pepper's campaign scorecard with metric provenance and next actions. The separate Collect today's benchmarks button calls authenticated r12_creator_refresh. The existing 07:00 IST analytics workflow now invokes a separate IAM-only collector action during Dec 14–20. Manual refresh shares the same daily owner-bound cache; reload reads the existing cache without calling providers. The sales worker is unchanged.

## Benchmark cohort
- TechWorld with Nana (UCdngmbVKX1Tgre699-XLlUA)
- Abhishek Veeramalla (UCnnQ3ybuyFdzvgv2Ky5jnAA)
- Cloud Champ (UCbg9O0JF3rVKev6wpI5_u5g)
- DevOps Shack (UC1XLb_DoX2eNWGKjkh2epwA)
- SRE Chronicles (UCDNoCJmhJUDfy8SvP4LBRlQ; smaller peer)

These are editorial reference channels, not a statistically representative competitor set. Verify account identity, inspect original videos and distinguish Shorts from long-form before comparing. Latest six uploads per channel; no search.list, private competitor data, format inference, paid AI, or invented outlier ranking. Maximum 30 video records, up to 8 Data API list requests and one OAuth refresh per owner per IST day, using existing quota. The dated owner-scoped record is reserved before collecting and cached for that day; uncertainty/failure blocks repeat collection rather than retrying automatically. Records have an eight-day expiry. No data appears in public Git files.

## Operational acceptance
1. CI and independent THOR code review; no infra changes in this PR.
2. Resolve the existing INFRA_BASELINE gate using live readback and separately reviewed reconciliation, not an arbitrary bump.
3. Verify and deploy exact current main SHA using the existing Avengers CI/CD manual workflow, inspect all package updates including Daredevil, and retain THOR deployment evidence.
4. Dispatch the separate gated FRIDAY Pages release for matching SHA. Sign in and verify both panels, owner-only route, private-video exclusion, real values, missing-data markers, daily cache, and no external writes.
5. Compare actual public evidence with LaunchLayer native data at comparable ages and confirmed formats. Doctor Strange's deterministic recommendation requires recent topic title matches from at least two distinct sampled channels. It is an advisory topic-coverage signal, not proof of breakout performance or learner demand. Black Widow must still inspect audience questions, smaller creator outliers and Instagram examples; no unsupported competitor analytics are invented.
6. Preserve all existing budget and approval controls, sales objectives and scheduling. No additional paid subscriptions. No new permissions. The existing daily job returns sanitized counts and state only; if collection is uncertain, no automatic retry is allowed. If OAuth, quota or dashboard access fails, use public/manual research rather than weakening guards.

Official API reference: https://developers.google.com/youtube/data/sample_requests and https://developers.google.com/youtube/data/determine_quota_cost .

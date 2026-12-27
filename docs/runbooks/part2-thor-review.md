# Part 2 release review • 27 December 2026

**HOLD on #98, #99 and #100.** This is an implementation review and acceptance
checklist. No independent reviewer signed it. The [baseline](../../thor/findings.json)
remains unchanged. All 34 findings remain OPEN. No waiver, signing key, approval,
production plan approval or provider receipt is included here.

## Review of the stack

| PR and reviewed head | Finding and disposition |
|---|---|
| #98 • 8ce6243 | Four distinct keys and owner prerequisite hashes are useful. The legacy worker emits fingerprint attestations, lacks signed expiry and reads current ballot versions. Do not authorize this route for Part 2. |
| #99 • 106f417 | Managed rehearsal pins media and ballots but stops at HELD. The original Hawkeye proof format differs. Its [failed run](https://github.com/shreyo-ghosh/launchlayer-sales-engine/actions/runs/52087902626) missed cryptography. Preserve the branch as ancestry. |
| #100 • e038603 and follow-up | Consolidates both ancestors. The original [CI](https://github.com/shreyo-ghosh/launchlayer-sales-engine/actions/runs/52097687354) passed. This review found an unnecessary manager invocation grant, shared reserve writes, wildcard media access, legacy fallback and expiring duplicate protection. The follow-up isolates intake, pins media access and retains a conditional per-channel claim. Recheck current HEAD before any decision. |

No submitted reviews were observed on any PR. #98 is open and has no automatic
merge configured. #99 and #100 are drafts. The active main ruleset requires
`ci` and `Thor engineering gate`, with **zero mandatory approving reviews**.
The thor-audit environment has required reviewers but permits self-review.
Auto-deployment is configured true, with no repository pause variable observed.
Do not merge the stack piecemeal. Require an independent reviewer of the entire
diff and deployment controls, prevent self-approval and confirm a deployment hold
before any merge. The GitHub checks alone cannot attest independent custody.

## Ten critical findings

The scope assessment below is for this single native pair. THOR has no automatic
per-channel waiver. All ten still prevent an unqualified operational sign-off.
G2 automated evidence, G3 exact deployment evidence and **every** AT code in the
mapped package are required for independent closure by [closure.py](../../thor/closure.py).
Any narrower release scope requires an explicit independently accepted decision.

| THOR | Part 2 relevance | Evidence and remaining remediation |
|---|---|---|
| 001 • FC01 | Sales lane | Sales execution remains unverified. Keep outbound disabled. Prove controlled execution, consent, reservation and CRM receipt on an approved case. See thor/README.md and launchlayer-operations/sales_probe.py. |
| 002 • FC02 | Direct | Managed-only handler rejects legacy actions. test_managed_review runs the pair through simulated provider calls and rejects replay. Establish isolated live channel readiness and exact native receipts without global dependencies. |
| 003 • FC03 | Conditional on edits | test_hold_stale_execution_without_dispatch proves a hold, not regeneration. Freeze this candidate. Any correction requires a new candidate, supersession reconciliation and fresh votes. Prove safe same-day revision without replay. |
| 004 • FC04 | Outbound suppression | test_durable_hold_survives_review_expiry covers FRIDAY. Reconcile legacy holds, prove atomic suppression before reservation in every outbound workflow and keep sends disabled until proven. |
| 005 • FC05 | Direct | The production intake and campaign rows were absent. Require approved deployed SHA, private version readback, exact approvals, staged fingerprints, native public IDs and independent visibility readback. Never infer production acceptance from CI. |
| 018 • FC05 | Direct | test_native_boundary_rechecks_exact_managed_pair exercises signed intake, staging, simulated official APIs, elapsed history and duplicate fences. Repeat under separately authorized live conditions, then reconcile each provider ID. |
| 019 • FC06 | Direct | Scoped Terraform preview has four creates and two updates. Deployment and effective permissions remain unverified. Check role trust, exact versions, positive reads and denied cross-role writes, provider access and signing. |
| 020 • FC12 | Direct governance | test_signed_approval_reopen_and_tamper exercises the verifier. Require independent enrollment, external key fingerprint and ledger checkpoint, no self-approval, original evidence review and signed decisions. No ledger was supplied. |
| 021 • FC01 | CRM lane | test_native_crm_tolerates_small_timestamp_drift_and_blocks_prior_outbound is synthetic. Prove authorized CRM round trip and idempotent record reconciliation separately. No CRM operation belongs in media release. |
| 022 • FC04 | Cross-runtime outbound | The FRIDAY hold test does not prove cross-runtime enforcement. Exercise an opt-out concurrent with a pending send in each runtime and prove every writer refuses it without retries. |

## Other 24 findings

| FC and open THOR numbers | Evidence or required action |
|---|---|
| FC02 • 015, 027 | Remove legacy provider access in the scoped plan. Reconcile provider history including Part 1 and re-encodes before release. New claims cannot establish historical absence. |
| FC03 • 026, 028 | Reject stale work and changes to approved siblings. Demonstrate per-channel revision and recovery without automatic retries. |
| FC04 • 013 | Test terminal-only archive and capacity under backlog with durable suppression retained. |
| FC05 • 025 | Verify the deployed restricted entrypoint and denial of legacy intake through the publisher. |
| FC07 • 006, 007, 014 | Discovery coverage, LinkedIn engagement and consented follow-up require separate evidence. No such activity authorized here. |
| FC08 • 008, 009, 029 | Exact finished MP4 passed 8/8 machine checks. Preserve original bytes. Require independent playback, opening, voice, quality, rights and cover review. |
| FC09 • 010, 030, 033 | AWS Budgets reported USD 0.068 actual, 0.083 forecast and 2.50 monthly limit without cost filters. Verify all-in INR costs and attribution, free allowance and CI usage. No paid cost query. |
| FC10 • 011, 032, 034 | Legacy Friday rule was DISABLED. Check all writers and prove normalized hashes agree across collector, intake and publisher. |
| FC11 • 012, 016 | Preserve provider timestamps and IDs separately from observation time. Establish revenue baseline in the commercial lane. |
| FC12 • 017, 023, 024, 031 | Reconcile checklist totals against the register. Require behavioral tests, an independent deployment reader and durable private evidence beyond CI retention. |

For a signed closure run the verifier on the independent reviewer's machine with
the external trust anchor and checkpoint described in [THOR's instructions](../../thor/README.md).
Never edit OPEN states, generate reviewer keys in CI, sign on another role's behalf
or use the deployment identity as independent acceptance.

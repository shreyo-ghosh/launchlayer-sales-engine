# Operation THOR R1.1

Thor is a deterministic read-only engineering gate, independent of runtime agent assignment.
The register starts with all 17 audit findings OPEN. Passing CI does not resolve them.
The AWS code-release job depends on both existing CI and the Thor job. Pages also runs Thor checks.
No autonomous runtime auditor, live provider evidence, branch protection, or production approval is claimed.
Changes to the gate itself require independent owner review; repository administrators can bypass editable workflow controls.

R1 starts durable FRIDAY-private suppression (no expiration; hashed source and recipient), read-only channel diagnostics and revision eligibility. Existing stopped items can migrate only while their review record is available. Cross-runtime suppression, independent channel dispatch, and actual same-day regeneration remain open. Do not enable external sends until cross-runtime atomic suppression and eligibility are verified.

Closure requires independent evidence tied to the deployed SHA, live acceptance, and explicit owner review. The initial register intentionally refuses closure until a separately reviewed evidence intake is implemented.

R1.2 adds independent owner approval and explicit LinkedIn text submission. R1.4 adds a single owner-confirmed same-day revision with CAS and fresh review, prohibited after any channel approval or delivery. R1.3 allows closed review archival; the active queue is still bounded and cross-runtime suppression remains a release blocker. All findings stay open until live acceptance.

## THOR-R2.1 acceptance
- CI performs real offline rendering of a synthetic narrated H.264/AAC MP4. Private drafts must never be committed or uploaded as public-repository artifacts. On a trusted Linux operator machine, run `python launchlayer-operations/render_narrated.py /private/draft.json /private/new-output`; voice is synthetic, final asset review remains mandatory. No native publish caller added.
- After successful code deployment, Thor independently reads all nine allowlisted live Lambda ZIPs and compares source bytes against exact HEAD. Sanitized hashes only are retained in a 30-day workflow artifact. No production invocation or business approval.
- The staged Gmail executor requires a trusted FRIDAY principal and table, checks recipient suppression twice and adds the FRIDAY conditional check to the atomic reservation. IAM, principal configuration, old-record migration, durable consent and live activation are still outstanding. No operational sending caller.
- Existing AWS-authenticated operators may run `python launchlayer-operations/sales_probe.py --output /private/sales-probe.json`. This checks read-only credentials, not write access or consent.
- An operator with existing CE permissions may explicitly authorize a potentially billable Cost Explorer request: `python launchlayer-operations/cost_baseline.py --confirm-billing-query --output /private/cost.json`. This measures the whole account in USD, not project-only spend. No new role grants, automated billing queries, or INR budget claim.

## R3.0 — Functional closure
The baseline is now 34 findings, partitioned exactly into 12 packages (10 critical, 20 high, 4 medium). All remain OPEN in the immutable baseline. `closure.py` verifies a separate private, hash-chained Ed25519-signed decision ledger; each approval requires G2/G3 and every mapped package live test, bound to the finding and release. A trusted independent reviewer must validate the original evidence before signing. The public key fingerprint and expected ledger head must be held outside the implementation repository. No key enrollment, signature, live evidence, or closure is claimed. Reopening requires signed regression evidence. Do not commit private evidence or signing keys. Protect audit policies and checkpoints independently before production use.
The private evidence JSON schema and signed event schema are documented by the verifier and tests. Run on a trusted audit machine with OpenSSL: `python thor/closure.py --ledger /private/ledger.json --evidence-dir /private/evidence --public-key /private/reviewer.pem --trusted-key-sha256 TRUSTED_FINGERPRINT --expected-head TRUSTED_HEAD`. The result is an attestation integrity check, not direct proof of provider facts. The engineering CI gate does not accept edited OPEN statuses as closures.
R3.1 begins read-only prospect reconciliation, explicit tagged-cost queries (coverage and FX unverified), full media decode and audible audio validation, and stale-running escalation without automatic resend or regeneration. `bootstrap/permission_inventory.py` requires an independently authorized read-only operator; it is not invoked by CI and does not establish effective permissions. Separate Terraform proposal review is mandatory. No native publishing or sales sending enabled.

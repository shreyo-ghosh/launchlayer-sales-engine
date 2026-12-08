# THOR-R3.1 — review-only infrastructure proposal

DO NOT APPLY. This standalone module is deliberately outside current managed state.
The existing code release role and all current resource definitions stay untouched.
The mock-provider plan test establishes a proposed resource shape, NOT a real account plan.

## First wave
- Separate GitHub OIDC audit identity: read only nine Lambda packages/configs and declared IAM role policies. The `thor-audit` GitHub environment MUST be protected by an independent reviewer, main-only branch policy, no self-review, and verified immutable subject customization before trust is enabled. No private ledger reads or provider credentials.
- Separate sales read role: exact Gmail readonly and HubSpot contacts-read SecureString parameters, assumable only by the explicitly reviewed operator role. SSM IAM alone does NOT enforce provider OAuth scopes; verify exact Gmail grant, HubSpot read-only token, portal and subscription separately. A custom KMS key may require a separately reviewed decrypt grant; not included.
- Separate billing read role: two Cost Explorer read APIs only; account-wide read scope is inherent in this proposed policy. Requires explicit query cost approval.
- No new Lambda, schedule, database, bucket, credential, send scope, CRM write scope, native publishing, or public access.

Before approval: run bootstrap/permission_inventory.py using an authorized metadata-read identity; verify current role policies and effective authorization including SCPs/boundaries; verify names do not already exist; inspect existing state and confirm operator role identity; confirm GitHub environment protections and independent reviewer; establish cost allocation tags. Check actual OIDC trust against the existing verified immutable subject. Reconcile separate state, generate an actual saved Terraform plan with the exact approved operator role and AWS identity, review all creates/deletes/replacements, and obtain explicit owner authorization for that exact plan. Do not publish state/plan contents or credentials. No apply workflow in this PR. The existing code-only pipeline intentionally refuses changes to its approved infrastructure directories.

No AWS billing charges or mutations are initiated by mock validation.

## Governance activation checklist (owner review required)

The repository is public. No live configuration, secret values, private evidence, state or plan files may be committed or uploaded to public Actions artifacts. Lambda GetFunction/GetFunctionConfiguration can expose environment values and package bytes, despite read-only IAM classification. Before granting the proposed audit role, independently inspect current environment keys and package content in a private session; move any embedded credentials to appropriately scoped secret storage and rotate exposed secrets if found. Do not grant the audit identity SSM access. The sales-read role can retrieve credential material and must be trusted as a secret-bearing role, not just metadata-read.

This PR makes Avengers regression and Thor engineering jobs run on pull requests without AWS credentials. The release job is explicitly restricted to main pushes and authorized manual runs. PR concurrency is isolated from production. Require the always-running PR CI and Thor check contexts after successful runs, not the post-merge release job or path-filtered proposal checks. Protect main with required PR review by an independent eligible reviewer, stale-review dismissal, latest-push review, strict current-base checks, no force-push/deletion and no routine bypass. Do not lock a sole owner out by requiring an unavailable reviewer; establish a separate trusted reviewer first.

Create the protected thor-audit environment with main-only deployments, independent required reviewer, self-review disabled and admin bypass disabled where available. No new AWS assumption workflow is activated in this PR. Verify the actual immutable OIDC subject privately before approving trust. The private Ed25519 signing key and ledger checkpoint belong with the independent reviewer, outside the repository; test closure and reopening with synthetic evidence before any real decision.

Acceptance requires a private live IAM inventory, explicit existing trusted operator role, real saved plan and owner approval of its exact hash. Mock plan success is not authorization. Do not apply until the owner has reviewed the actual plan.

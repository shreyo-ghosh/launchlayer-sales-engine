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

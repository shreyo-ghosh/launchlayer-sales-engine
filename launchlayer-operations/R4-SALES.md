# THOR R4.0 — First sales vertical slice (review candidate)
 
This branch adds an operator-run bridge to the existing authenticated FRIDAY sales review and staged Gmail executor. It is not an autonomous worker deployment. Existing infrastructure and outbound eligibility are unchanged. All 34 Thor findings remain OPEN.
 
- `sales_signature.py`: deterministic branded plain/HTML alternatives, original logo reference, current sender and company links. The exact plain text is included in the FRIDAY draft before owner approval. HTML is rendered deterministically and validated against the approved payload before MIME construction.
- `daredevil.py stage`: creates an email review in the existing private FRIDAY queue, using the existing source and channel restrictions. No scraping, inferred buyer permission, provider write or send. Provide a private verified input JSON with source, email, subject, body. Existing review capacity applies.
- Owner reviews and approves in the existing FRIDAY interface. `execute` requires explicit command confirmation, exact review ID, fresh decision, canonical recipient, verified consent and exact HubSpot match; existing Gmail executor rechecks live provider identity, preferences, history and durable suppression and reserves atomically. No automatic retry.
- `observe`: confirmed Gmail message and thread IDs (where available), proposed CRM activity and inbound metadata review; follow-up due is advisory. No automatic CRM writes or follow-up submission. CRM activity must be owner-approved; inbound metadata cannot establish consent.
 
Prerequisites: non-root authorized existing operator, actual verified FRIDAY principal (not guessed), private permissions to existing two tables and three existing SecureString parameters, correct HubSpot subscription type, owner-verified consent evidence. Verify read and send scopes with existing probes. Root must not be used for automation. The existing IAM permissions of the deployed manager and FRIDAY Lambda do not cover this operator bridge; no new role, Lambda, secrets, schedule or Terraform apply is included. Do not put private input, credentials, recipient records or output in this public repository.
 
Commands from a trusted private checkout, after review:
 
```bash
python launchlayer-operations/daredevil.py stage --owner 'user#<verified-subject>' --input /private/prospect.json
# Review exact content in FRIDAY and approve it there.
python launchlayer-operations/daredevil.py execute --owner 'user#<verified-subject>' --id '<review-id>' --confirm-exact-approved-send
python launchlayer-operations/daredevil.py observe --owner 'user#<verified-subject>' --id '<review-id>'
```
 
Do not run execute until live provider scopes, consent storage, cross-runtime suppression migration and exact operator permission are verified. First-contact eligibility deliberately blocks existing email history. Follow-up execution and reconciliation of historic connector sends remain separate. No postal address is invented; verify jurisdiction and required footer details before approving a real prospect.
 
CI checks the synthetic acceptance path; no live mail, CRM, AWS calls or secret reads are performed by these tests. PR runs must never assume the deployment role. Remaining R4 gaps: consent writer and migration, CRM activity write + confirmed readback, scheduled execution with scoped runtime identity and Nick Fury dispatch, broader buyer discovery inputs, real reply/follow-up workflow and dashboard projections. Confirm actual live end-to-end results before marking any finding closed.

# Approval-controlled Gmail: eligibility integration (staged)

This module is intentionally not exposed as a Lambda handler, scheduled job,
GitHub Action, or dashboard command. Do not enable it until an authenticated
owner approval/consent writer, suppression workflow and live read-only acceptance
have been implemented and reviewed.

- Existing separate Gmail send credential remains unchanged.
- Gmail read credential must refresh to exactly gmail.readonly and identify the
  LaunchLayer mailbox. A search hit anywhere, incomplete result, or failure holds
  first-contact outreach; this intentionally excludes follow-ups and inbound replies.
- CRM read configuration requires an owner-selected subscription type, contacts
  and communication-preferences read permissions, and the expected portal.
  The existing deals-only credential does not establish these permissions.
- Owner-verified explicit permission must be bound to the exact email, CRM
  contact, subscription type, evidence digest and recent verification time.
  Public lead discovery and default CRM subscription status are not consent.
- v2 approval rows contain the exact payload, fingerprint, approval time,
  owner identity and revision. Existing public-response draft rows are separate.
- Atomic recipient lock and approved-row reservation, five attempts/day,
  live eligibility recheck after reservation, terminal uncertain state.
- No automatic retry, no follow-up execution, no CRM mutations. Recipient locks
  are retained pending an explicit reviewed retention/reconciliation policy.
- API response contracts are tested using synthetic fixtures; real account
  permissions, portal identity and fields still need verification.
- No secrets, contact records, email bodies or approval payloads belong in
  GitHub, workflow inputs, logs or artifacts.

Before activation: verify live read-only scope and CRM subscription type;
implement owner-authenticated consent/approval/suppression actions; grant a
separate least-privilege runtime role for the exact records and secret paths;
test transaction conflicts, consent revocation and provider timeout handling
against a private sandbox; obtain explicit authorization for the first exact email.

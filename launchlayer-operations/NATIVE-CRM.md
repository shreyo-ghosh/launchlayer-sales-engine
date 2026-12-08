# R4.1 Native CRM migration candidate

Uses the existing FRIDAY DynamoDB table, one private CAS-protected owner aggregate, no TTL. Bounded to 200 KB; scale by partitioning before exceeding limits. Import is preview-only unless explicitly confirmed. Import never creates permission, and an opt-out remains suppressed. No private data in public GitHub, CI logs or artifacts.

Export reviewed prospects and their associated companies, deals, opt-outs and exact Gmail metadata privately. Exclude vendor/sample entries; retain no-email prospects using source IDs. Resolve conflicts before confirming import. Manifest shape (synthetic example):

```json
{"source":"HUBSPOT_EXPORT","companies":[{"source_id":"1","domain":"example.com","name":"Example"}],"contacts":[{"source_id":"2","email":"","domain":"example.com","name":"Example contact","title":"","opt_out":null}],"deals":[],"activities":[]}
```

Deal fields: source_id, domain, name, stage (QUALIFIED/DISCOVERY/PROPOSAL/WON/LOST), currency, amount (decimal string or null), closed_at (timezone-aware ISO or null), campaign (exact tag or empty). Gmail activity fields: email, provider_id, thread_id, direction (OUTBOUND/INBOUND), at (timezone-aware ISO), subject. Only provider-confirmed events, no message bodies. Imported deals are not cash receipts.

Run from a trusted non-root AWS operator with existing approved access:
```sh
python launchlayer-operations/native_crm.py import --owner VERIFIED_FRIDAY_PRINCIPAL --input /private/migration.json
python launchlayer-operations/native_crm.py import --owner VERIFIED_FRIDAY_PRINCIPAL --input /private/migration.json --confirm-import
python launchlayer-operations/native_crm.py summary --owner VERIFIED_FRIDAY_PRINCIPAL
```
FRIDAY authenticated action native_crm_status returns counts only. No migration or consent writer is exposed publicly. Daredevil now reconciles against native CRM, but eligible sends still require fresh exact owner approval, independent explicit permission evidence, existing cross-runtime suppression and a native permission record. Imported contacts are UNKNOWN or SUPPRESSED; no sending is enabled by migration. An explicit private owner-attested permission command writes the native permission and corresponding legacy consent record atomically, with suppression conditions. It refuses to overwrite existing consent; legacy permission reconciliation and live review remain necessary before native activation. Existing legacy HubSpot reader remains for compatibility; Vision and Nick Fury remain unchanged until native summary/dispatch access is reviewed. Do not disconnect HubSpot or claim migration complete before reconciliation. No new infrastructure or outbound actions in this candidate.

## Private operator reconciliation
Run sync-mail with the same --owner to preview exact Gmail metadata, then --confirm-sync only after reviewing counts; ambiguous contacts are held and drafts are excluded. followups shows review-only due items; it never authorizes a send. The permission command requires a private JSON input with email and evidence_sha256, and --confirm-explicit-permission; use only after actual explicit permission is independently established, not on public-address discovery. Confirmed native sends attempt to persist a CRM activity; if the CRM write fails, the send remains confirmed and the activity is held for reconciliation, never resending. 

The combined HUBSPOT_GMAIL_RECONCILED manifest preserves source IDs for contacts and exact Gmail message and thread IDs. Named HubSpot contacts without confirmed mailbox addresses remain separate from observed recipient addresses, preventing false identity merges. FRIDAY exposes a private Native CRM summary panel; no customer data is embedded in the public page.

## R4.2 activation
After deployment, sign into FRIDAY and choose the private migration JSON under Native CRM. Preview and confirm exact counts; no command-line AWS access is required for this authenticated action. The deal panel records owner-confirmed qualified opportunities and evidence-backed stage transitions, never cash receipts. The operator worker native_sales_tick.py reads accepted Black Widow discovery records, stages up to five public/tender reviews, reconciles Gmail metadata, prepares review-only threaded follow-up copy and (only with explicit execution flag and complete sync) executes fresh exact eligible first-contact approvals. Run with --owner VERIFIED_FRIDAY_PRINCIPAL --private-output /private/tick.json --confirm-sync. It stages discovery reviews even without a send flag. Use --execute-exact-approved only after live preflight and explicit authorization. No scheduler installed and no follow-up submission path; do not call this production automation until runtime access, bounded workload, and live acceptance are verified. No provider email guessed from public posts. The existing 200 KB aggregate and 30-item review capacity still apply. The FRIDAY import validator is currently embedded due to single-file Lambda packaging; parity tests should guard drift.

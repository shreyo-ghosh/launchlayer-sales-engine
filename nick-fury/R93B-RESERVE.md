# R9.3B — Approved text reserve

Adds explicit, authenticated owner registration of current-day, technically reviewed LinkedIn text with exact approval fingerprint and explicit rights confirmation. The manifest is written once via the existing CAS-protected daily plan, retains a hash of the reviewed copy and batch, and is revalidated against the source plan on every bounded seven-day projection. Duplicate copy hashes are flagged and known native delivery reservations, failures, uncertain or published outcomes are excluded from reconciliation candidates. Missing native delivery evidence is not evidence of unused content.

The authenticated status exposes `plan.pepper_marketing.reserve`. To register a previously approved current-day LinkedIn draft, the existing authenticated manager API accepts:
```json
{"action":"nick_fury_register_reserve","day":"YYYY-MM-DD","channel":"LinkedIn","fingerprint":"<exact approval fingerprint>","confirm":true,"rights_clear":true}
```
This route registers rights confirmation, not publishing permission. It does not create, schedule, or publish a post. A dedicated dashboard control is not included yet. No changes to IAM, Terraform or the single-file release layout.

Video registration remains disabled: final media must be stored and verified against immutable asset bytes, independently accepted by THOR, technically reviewed and owner approved. Provider queue counts cannot establish cross-publisher usage or rights. Until authoritative usage and budget evidence are integrated, approved unused count and buffer days remain unknown; publishing remains fail-closed. The seven-day projection is not a seven-day supply guarantee.

Release: require CI and gated code-only verify/deploy against approved main SHA. Verify the authenticated status and registration path using exact owner-confirmed content, without publication. Next: integrate a real rendered-media production path and final-asset manifest, reconcile provider and native usage, and then enable authorized reservation consumption.

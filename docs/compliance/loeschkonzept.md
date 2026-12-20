# Retention and deletion plan (Löschkonzept)

Principle: keep as little as possible, for as short as possible. What the app keeps
locally is metadata. The report itself lives in Dynamics 365, the system of record, under
the customer's records policy.

| Data | Where | Content | Kept for | Deleted by |
|---|---|---|---|---|
| Raw technician note | memory only | full text, may contain secrets | until the draft is made | never written to disk |
| Redacted draft | memory / UI session | report without secrets | until approved or discarded | session end |
| Secret values | memory only (`RedactionContext`) | originals for the approval check | until approval | process / session end |
| Send queue: payload | `queue.sqlite3` | approved, checked report | until delivered | overwritten on delivery (`secure_delete`) |
| Send queue: delivered job | `queue.sqlite3` | ticket id, hash, timestamps, attempts | 90 days | `techdoc purge` |
| Send queue: failed job | `queue.sqlite3` | still holds the payload | 30 days (a person must resolve it) | `techdoc purge` |
| Audit log | `logs/audit.jsonl` | ticket id, approver id and role, counts, hash, no content | 365 days | `techdoc purge` |
| App log | console / container log only (no file) | counts and ticket ids, no content | 30 days in production | Log Analytics retention (Azure) / journald limits (Proxmox) |
| Secret register (reuse / rotation debt) | `secrets_registry.sqlite3` | keyed HMAC of the credential and of the customer, ticket id, type, dates; no value, no name | open: until marked rotated; rotated: 365 days | `techdoc purge` |
| Superseded report versions | `outbox/history/` (mock only) | earlier approved versions | 30 days | `techdoc purge` |
| Report in Dynamics 365 | Dynamics (production) | the approved report | customer policy; as a basis for invoices typically 8 years (§ 147 AO, § 257 HGB as amended from 2025) for accounting records, 6 years for business letters | Dynamics retention policies |

Periods are configurable in `config.yaml` (`retention:`); `techdoc purge --dry-run` shows
what would go. In production `techdoc purge` runs nightly (an Azure Container Apps job or a
cron on the Proxmox VM).

Right to erasure (Art. 17 GDPR): the app itself holds no content about a person beyond
the approver id in the audit log; requests concern the report in Dynamics and are handled
there. Approver ids in the audit log are kept for the stated period because they are needed
to prove who approved what (Art. 17(3)(e), legal claims).

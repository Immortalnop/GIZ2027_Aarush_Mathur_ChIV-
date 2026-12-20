# DSFA one-pager (data protection impact assessment, GDPR Art. 35)

Status: draft for a pilot at an IT systems house. Prepared in a prototype that uses only
synthetic data; to be completed with the controller's DPO before any real use.

## 1. Processing

| | |
|---|---|
| Purpose | Turn a technician's free-text notes into a structured service report, check it for secrets, have the technician approve it, write it to Dynamics 365 Field Service. |
| Controller | The IT systems house (employer of the technicians, contractor of the customer). |
| Data subjects | Technicians (employees); customer contact persons named in notes and tickets. |
| Data | Ticket metadata, work done, changes, follow-ups; names, e-mail addresses and phone numbers that appear in notes; approver id and role; edit rate per report. **Not wanted:** credentials. They are detected and replaced before anything else sees the note, and approval is blocked if one reappears. |
| Legal basis | Art. 6(1)(b) GDPR (performance of the service contract with the customer); for employee data Art. 88 GDPR with § 26 BDSG, plus a works agreement (see 4). |
| Recipients | Dynamics 365 (the controller's tenant). Model: local Ollama (no transfer) or Azure OpenAI in an EU region under the Microsoft DPA (Art. 28); for a cloud model, names, e-mails and phone numbers are pseudonymised before sending. |
| Storage | See `loeschkonzept.md`. The raw note is never stored. |

## 2. Is a DSFA required?

Probably not mandatory: no special categories, no large-scale systematic monitoring of
public areas, and it is not on the DSK "Muss-Liste" as such. It is carried out anyway,
because (a) new technology (LLM) is used and (b) metrics per employee exist (edit rate,
approvals), which could be misused for performance monitoring.

## 3. Risks and measures

| Risk | Likelihood / severity before | Measures in the system | After |
|---|---|---|---|
| Customer credentials leak into the CRM, logs or a cloud model | high / high | Four detection layers before any model call; fail-closed; second check at approval; server-side check in the write-back; leak tests on every commit (0 of 21 real secrets leaked in the round-2 blind test) | low / high |
| Personal data sent to a third country | medium / medium | Local model by default; Azure OpenAI only in an EU region; names, e-mails and phone numbers pseudonymised before a cloud call (on by default for every model that leaves the machine, `egress.pseudonymize_personal_data`) and the prompt passes the egress gate before sending | low / medium |
| Model invents work that was not done (incorrect records about a person's work) | medium / medium | Every entry must quote the note; unsupported entries are removed and shown; a human approves every report | low / medium |
| Performance monitoring of technicians via edit rates or approval counts | medium / high | Audit log holds metadata only; edit rates are reported aggregated, never ranked per person; works agreement (4); retention limits | low / medium |
| Unauthorised approval | low / medium | Roles (trainees cannot approve); approver taken from the sign-in, not typed; Entra ID in production | low / low |
| Loss of an approved report (outage, throttling) | medium / low | Transactional send queue, retries with Retry-After, failed queue for a person | low / low |

## 4. Works council (Betriebsrat)

The audit log and edit rates are technically suited to monitor employees' performance, so
introduction needs the works council's co-determination (§ 87(1) no. 6 BetrVG). Proposed
content of a works agreement: purpose limited to quality of documentation; no ranking or
individual evaluation from edit rates; access to the audit log only for admins and the DPO;
retention as in the deletion plan.

## 5. Result

With the measures above the residual risk is acceptable for a pilot. Open before go-live:
DPA and EU-region check for the chosen model host, works agreement, record of processing
activities (Art. 30) entry, DPO sign-off.

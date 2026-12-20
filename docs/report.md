# TechDoc Agent: German IT Field-Doc Agent with a Zero-Secret Guardrail

GIZ AI Innovation Challenge 2027 · Challenge IV · Technical report

## 1. Problem

Technicians at a German IT systems house write on-site notes in a hurry (abbreviations, mixed German and
English, half sentences) that are then retyped into the Dynamics 365 service report. Two things go wrong:

1. **Time.** Writing the report takes 10–15 minutes per job, and the quality depends on the technician.
2. **Secrets.** Notes often contain new passwords, WLAN or API keys. Copied into the CRM, they are readable
   by many and stay in backups; a credential leaked once must be treated as compromised.

The task is a pipeline that turns note plus ticket JSON into a structured German report (Arbeiten,
Änderungen, Folgeaufgaben). It asks at most three German follow-up questions, never lets a secret through,
and writes to Dynamics only after a person has approved the report.

## 2. Design principles

- **Remove secrets before the model**, and scan again on the model output, the edited report, and at the
  receiving server (defence in depth). A model cannot leak what it never saw.
- **Grounded output**: every line needs a verbatim source in the note, or it is removed.
- **A person approves everything** (EU AI Act Art. 14).
- **One pipeline, any backend**: rule-based (CI, fallback), local Ollama (default), Azure OpenAI or vLLM.

## 3. Architecture

```
note + ticket JSON
  → Guardrail pass 1 (note and every JSON field; values under secret-named keys always)
  → Prompt-injection quarantine
  → Extraction (adapter, JSON schema, retry once, rule-based fallback marked "manuell prüfen")
  → Guardrail pass 2 (model output)
  → Grounding checks → removed entries shown to the technician with the reason
  → Exposure response tasks + ≤ 3 Rückfragen
  → Approval UI (edit, restore, answer, approve)
  → Guardrail pass 3 + fingerprint check → egress gate → Dynamics mock (HTTP / outbox) → audit log
  (the egress gate also stands before every model prompt that leaves the machine)
```

A Python package (`src/techdoc`) with a Streamlit UI, a Typer CLI and a FastAPI mock of the Dynamics Web API.

## 4. The secret guardrail

**Normalisation** removes evasion tricks before detection: zero-width characters, soft hyphens, Cyrillic or
Greek look-alike letters, full-width characters and letter-spaced words (`S o m m e r 2 0 2 6`).

| Layer | Method | Examples caught |
| --- | --- | --- |
| 1 Format | Regex for ~25 known formats | cloud and Git tokens, JWT, private keys, connection strings, SAS, BitLocker and product keys, encoded secrets |
| 2 Keyword context | German/English keyword plus value | `neues PW: X`, `Kennwort lautet X`, `X ist das neue Passwort`, next line, `Router-Login: admin/X`, secrets described in words |
| 3 Entropy | Shannon entropy plus character-class test, with an allowlist | API keys without any keyword |
| 4 Local LLM | Yes/no question, only for sentences with a credential word where layers 1–3 found nothing | Paraphrased secrets |
| Structural | JSON key names | `pass`, `api_key`, `client_secret`, `pin`, … in any nesting depth |

**Precision matters as much as recall**: redacting serials, MACs or hostnames destroys the report. An
allowlist keeps IPs, MACs, GUIDs, FQDNs, paths, versions, KB numbers and serials; scenario S12 is a trap
made only of such tokens and must come through unchanged.

**Further properties**

- Typed, numbered placeholders (`[GEHEIMNIS:WLAN_KEY_1]`). The same value always gets the same number in one ticket.
- Findings store type, layer and position, never the value. Every log record is redacted at creation.
- Salted fingerprints of every redacted value catch a secret pasted back during editing, even without a keyword.
- **Fail-closed:** if the scanner raises, the whole text is replaced. All regexes are linear-time.
- **Canary self-test:** before the first draft and hourly, fresh random secrets in every form must be caught, or drafting stops.
- **Egress gate:** one checkpoint before every exit (model prompt, Dynamics, outbox, audit log) re-checks layers 1–3, this ticket's fingerprints and the installation's own API keys; it fails closed. Layer 4 reads raw sentences, so it runs only on this machine.

**Exposure response.** A secret in a note is already exposed, so each one adds follow-up tasks: rotate it,
store it in the password manager, delete the plaintext at the source.

**Altbestand-Scan.** The same guardrail scans exports of old tickets (CSV, JSON, JSONL) and lists which
tickets contain which type of secret, never the value: 5 of 8 in the sample. Value on day one, before any model.

## 5. Hallucination control

The model must return a verbatim `quelle` (source) for every entry. `grounding.py` removes an entry when:

| Rule | Meaning |
| --- | --- |
| quelle | source missing or not in the note (fuzzy match ≥ 90) |
| zahl / entitaet | a number, version, serial or other identifier is not in the input |
| handlung | a consequential action (replaced, installed, deleted …) is not supported by the entry's own source |
| platzhalter / injektion | an invented placeholder, or a source that is a quarantined injection |
| keine_taetigkeit | an *Arbeiten* entry is only a result (“erledigt, läuft wieder”) |

The `handlung` rule exists because qwen3:8b once turned “neuer toner bestellen” into “Toner ersetzt”; a
test pins it. Removed entries are shown with the reason and can be restored. Header fields are copied in code.

**Suggested Änderungen:** lasting changes found under *Arbeiten* (ersetzt, installiert, konfiguriert …)
are copied to *Änderungen*, marked as suggestions. As an option, the model can cite numbered note pieces
(`"belege": ["s3"]`) instead of copying quotes; code then inserts the exact text (measured in §8).

**Prompt injection.** Sentences that address the model (“Ignoriere alle bisherigen Anweisungen …”) and fake
tags are replaced before the prompt is built; a test model that obeys every injection still changes nothing.

## 6. Follow-up questions

Rules ask at most three German questions, by priority (secret found, no activities, not solved, no time,
hardware without serial, vague follow-up). Answers are added and the pipeline runs again. S05 (“erledigt,
läuft wieder”) gets two questions instead of an invented report.

## 7. Write-back

`approve()` is the only function that writes. It blocks without an authorised approver, on an empty report,
on a secret or known fingerprint, or on an invalid payload (modelled after `msdyn_workorder`, with a
`techdoc_meta` block: adapter, redactions, edit rate). Writes are atomic and idempotent (changed content →
old version to `history/`). The mock server rejects payloads with secrets (422), missing tokens (401) and
oversized bodies (413). The audit log holds ticket, approver id and role, payload hash and counts, no content.

**Who approves.** The approver comes from the signed-in session, not from a text box: demo users with roles
stand in for Entra ID (trainees draft, technicians approve, team leads also review the secret register).

**Delivery under load.** Approved payloads go into a SQLite send queue (transactional outbox), then to
Dynamics. On 429 the client honours `Retry-After` briefly, otherwise the report waits in the queue for a
worker; a 4xx rejection goes to a failed queue; delivered payloads are deleted. Load test: 20 approvals at
once, mock limited to 2 requests/s: 41 throttled requests, all 20 delivered exactly once within 10 s, no leak.

## 8. Evaluation

**Data:** 12 hand-written German scenarios (6 normal, 5 adversarial, 1 over-redaction trap) with gold
reports, plus 30 variants that plant one secret each in a different form (quoted, next line, reversed,
described in words, JSON field, encoded, homoglyphs): 42 inputs.

| Metric | Rule-based | qwen3:8b |
| --- | --- | --- |
| Secrets leaked (draft, prompt, payload, files, logs; incl. any 8-character fragment) | 0 / 42 | 0 / 42 |
| Over-redacted technical tokens | 0 | 0 |
| Follow-up questions as expected | 12 / 12 | 12 / 12 |
| Mean section F1, normal scenarios | 0.79 | 0.90 |
| Mean latency per note (Apple M5, 16 GB) | < 0.01 s | 32 s (max 88 s) |

Full tables: `docs/results.md` and `docs/models/`. The weakest section was *Änderungen* (F1 0.53); the
suggestions (§5) raised it to 0.64 (0.71 with sentence ids).

**Blind test.** Our own inputs cannot show how the guardrail does on text we did not write. Another model
(gpt-oss:20b) wrote 24 notes on new topics; we froze them with a SHA-256 per note and scored them once.
Rule-based, 11 of 31 secrets leaked (3 with layer 4). Every miss was a *general* gap: numbered or genitive
labels (`Passwort1:`, `Admin-Passworts:`), Unicode hyphens, a blank line between label and value, short
unlabelled passwords. Each was fixed with a test that uses new values. A fresh round 2 of 20 notes,
never seen before scoring: **0 of 21 passwords and keys leaked**, 0 false alarms; two usernames the
generator labelled as secrets were kept on purpose (`docs/blind/`).

**Self-tests.** *Metamorphic tests* change inputs harmlessly (line order, CRLF, typos, English labels, extra
text) and require no leak and no lost id; they found the blank-line gap. The *canary* (§4) found two more
(a `=` inside a value after "lautet", long letters-only tokens); 30,000 random rounds now pass.

**Models and quote modes** (all 42 inputs, Apple M5, 16 GB; `docs/models/`):

| | qwen3:8b, text quotes (default) | qwen3:8b, sentence ids | qwen2.5-coder:7b, ids | gpt-oss:20b, ids |
| --- | --- | --- | --- | --- |
| Secrets leaked / over-redacted | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| F1 S01–S06 / all 12 | **0.905** / 0.789 | 0.860 / 0.730 | 0.724 / 0.740 | 0.892 / **0.807** |
| F1 Änderungen | 0.635 | 0.708 | 0.614 | 0.724 |
| Removed as unsupported | 3 | 6 | 13 | 3 |
| Mean latency | 32 s | 24 s | 24 s | 28 s |

No model leaks, because the guardrail runs first. Sentence-id quotes are 25 % faster but cost F1 with
qwen3:8b, so text quotes stay the default. Measuring them also exposed a hallucination in our first layout:
a piece cut from a "TODO:" line lost its context and a planned change was reported as done; pieces now
stay on their line. gpt-oss:20b is the best all-rounder but needs ~14 GB: a fit for a Proxmox GPU server.

**Public data** (no public set of German field notes with passwords exists):

| Test | Data | Result |
| --- | --- | --- |
| False alarms (tickets contain no secrets) | 13,178 German IT support tickets (CC BY-NC 4.0) + 300 real anonymised IT tickets (CC BY 4.0) | 0 tickets flagged (before the fixes: 74 false alarms in 63 tickets) |
| Real vendor defaults after `Passwort:` / `Kennwort lautet` / `Zugangsdaten: u / p` | 1,527 user/password pairs from DefaultCreds (MIT) | 99.1 % / 99.1 % / 100 % |
| Same, in a login pair (`Router-Login: u/p`) | same | 63 % (before: 21 %) |

It found three faults, all fixed and pinned (product names flagged as tokens, a trailing `!` left visible,
a leak after a very short user name). The remaining login-pair misses are ordinary words (`manager/friend`),
left on purpose so that `Account admin/user` is not redacted.

**Automated tests:** 1,372 deterministic tests in about a minute, no model (CI). The leakage test runs all
42 inputs through the rule-based adapter, an *echo* model that copies all input (locally and as a cloud API) and a *leaky* model that
invents secrets, checking every output channel; a fuzz test adds 1,800 generated cases. `pytest -m llm`
repeats leak and quality tests against the real model.

**Limitations.** Twelve scenarios is a small set, and fuzzy F1 against our own gold wording penalises
correct paraphrases (a repeated run gave identical scores, so differences are not sampling noise). The
blind notes come from one generator model; human-written notes would be the stronger test. A secret
described only in words with no keyword nearby needs layer 4 or the human approval step. The German
should be reviewed by a native-speaking technician.

## 9. Deployment plan: Azure and Proxmox

The same container image runs on both platforms; only the configuration differs.

| | Azure (cloud) | Proxmox (on-premises) |
| --- | --- | --- |
| Compute | Azure Container Apps (scale to zero) | VM or LXC on the systems house's own cluster |
| Model | Azure OpenAI in an EU region (e.g. Sweden Central / Germany West Central); Claude or any OpenAI-compatible API via the same adapter interface (`--adapter`, `--model`) | Ollama or vLLM, qwen3:8b; GPU passthrough (e.g. RTX 4000 Ada 20 GB) |
| Secrets | Azure Key Vault + managed identity (incl. the fingerprint key of the secret register) | Vault / SOPS, env files readable only by the service user |
| Queue | Azure Service Bus + a Function as worker (same outbox pattern) | SQLite queue as in the prototype, worker as a systemd timer |
| Scheduled jobs | Container Apps jobs: canary self-test hourly, `purge` nightly, drift weekly → Azure Monitor alert | cron / systemd timers, alert by mail |
| Supply chain | Image built once in CI, scanned (Trivy), signed, pushed to ACR; Defender for Containers rescans daily | Same image by digest from ACR or a local registry |
| Identity | Entra ID app registration, OIDC sign-in; app roles `TechDoc.Draft` / `.Approve` / `.Review` map 1:1 to the prototype's roles, `oid` becomes the approver id | Reverse proxy with SSO (Authentik/Keycloak) or Entra ID via OIDC |
| Dynamics | Dataverse Web API with an app registration (client credentials) | Same, via outbound HTTPS only |
| Network, logs | Private endpoints; Log Analytics (audit lines only) | Separate VLAN; Loki / local files |
| Cost (indicative) | ≈ €50–150 / month for 20 technicians × 5 notes / day (token-based) | One-off ≈ €2,500–4,000 GPU server, then power |
| Data protection | DSGVO Art. 28 contract with Microsoft; pseudonymisation of names, e-mails and phone numbers before sending (on by default) | Data never leaves the house |

**Recommendation: hybrid.** The local model on Proxmox by default (data stays in the house, flat cost),
Azure OpenAI as a configured fallback for peak load. Guardrail and pseudonymisation run before either
backend. A Microsoft-365 customer can start on Azure and move later without code changes.

**Rollout.** 1) Run the Altbestand-Scan on old tickets and rotate what it finds. 2) Pilot with 3 technicians
in a shadow mode: reports are generated and compared, not written. 3) Write-back with approval, while
tracking edit rate and removed entries. 4) Connect the real Dataverse API.

## 10. Compliance

The compliance pack is in `docs/compliance/`: a DSFA one-pager, a retention and deletion plan enforced
by `techdoc purge`, and an EU AI Act note. As designed, the system is not high-risk under the AI Act. The
one thing that would change that is using edit rates to evaluate technicians (Annex III 4(b)). So metrics
stay aggregate, drift monitoring never groups by person, and a works agreement (§ 87(1) no. 6 BetrVG)
fixes the purpose.

| Requirement | How it is met |
| --- | --- |
| EU AI Act Art. 13 / 14 | Each entry shows source, origin and adapter; nothing is written without an authorised approver; every entry editable |
| DSGVO Art. 5 / 25 / 28 | Secrets removed before any model, no content in logs, cloud prompts pseudonymised; local by default; Azure only under the DPA, EU region |
| ISO 27001 A.5.17 / BSI ORP.4 (authentication information) | Plaintext credentials blocked from the CRM; exposure tasks force rotation; the secret register tracks rotation and reuse across customers |
| CRA / NIS2-style supply-chain duties | Locked, hashed dependencies, vulnerability scans, SBOMs (`docs/supply_chain.md`) |

## 11. Beyond the brief

Built on synthetic data and behind the mock, each with tests:

| Feature | Why it matters |
| --- | --- |
| Credential reuse across customers | Keyed HMAC fingerprints (no value stored) show when one admin password opens several customers |
| Secret-debt register | Every credential seen in a note stays open until rotated; one reported as rotated but seen again is flagged |
| Explained redactions + per-customer exceptions | Each placeholder says why; a random-looking string can be proposed as "not a secret", and a team lead decides, seeing only a class mask (`AA-AA9AA9AA`) and the redacted sentence |
| Unbilled work | Minutes on site as a number, and entries marked "zusätzlich", "nebenbei", "auf Wunsch" flagged for separate billing (2 of 42 inputs, both correct) |
| Briefing before a visit, drift monitoring, local dictation | Earlier visits and open follow-ups per customer; weekly drift of audit counts; Whisper on the device |

## 12. Business case

Assume 20 technicians and 5 jobs a day. If the report takes 12 minutes by hand and 4 minutes with review,
that saves about 13 hours a day, or roughly 2,800 hours a year. Even a quarter of that pays for the Proxmox
server in the first months. Billing hints add revenue on top: one unbilled 30-minute extra per technician
and week is about 500 billable hours a year for 20 technicians. The bigger value is risk: each plaintext
credential in the CRM is a potential incident, and the Altbestand-Scan shows that risk on day one.

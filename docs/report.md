# TechDoc Agent: German IT Field-Doc Agent with a Zero-Secret Guardrail

GIZ AI Innovation Challenge 2027 · Challenge IV · Technical report

## 1. Problem

At a German IT systems house, technicians write their on-site notes in a hurry: abbreviations, mixed
German and English, half sentences. The notes then have to be retyped into the service report in Microsoft
Dynamics 365. Two things go wrong:

1. **Time.** Writing the report takes 10–15 minutes per job, and the quality depends on the technician.
2. **Secrets.** Notes often contain new passwords, WLAN keys, API keys or recovery keys. If they are copied
   into the CRM, many people can read them and they stay in backups and exports. A credential leaked once
   must be treated as compromised.

The task is a pipeline that turns note plus ticket JSON into a structured German report (Arbeiten,
Änderungen, Folgeaufgaben). It asks at most three German follow-up questions, never lets a secret through,
and writes to Dynamics only after a person has approved the report.

## 2. Design principles

- **Remove secrets before the model.** No model, local or cloud, sees a secret. The model cannot leak what it
  never saw.
- **Defence in depth.** The same scanner runs on the input, the model output and the edited report. A final
  gate runs before the write, and the receiving server checks again.
- **Grounded output.** Every generated line must carry a verbatim source excerpt from the note, or it is removed.
- **A person approves everything** (EU AI Act Art. 14, human oversight). Nothing is written automatically.
- **Same pipeline on every backend.** Rule-based (CI, fallback), local Ollama (default), Azure OpenAI or any
  OpenAI-compatible server (vLLM on Proxmox): one interface, chosen by configuration.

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
  → Guardrail pass 3 + fingerprint check → final gate → Dynamics mock (HTTP / outbox) → audit log
```

The code is a Python package (`src/techdoc`) with a Streamlit UI, a Typer CLI and a FastAPI mock of the
Dynamics Web API. The README gives the full directory tree.

## 4. The secret guardrail

**Normalisation** removes evasion tricks before detection: zero-width characters, soft hyphens, Cyrillic or
Greek look-alike letters, full-width characters and letter-spaced words (`S o m m e r 2 0 2 6`).

| Layer | Method | Examples caught |
| --- | --- | --- |
| 1 Format | Regex for ~25 known formats | AWS, GitHub, Slack, OpenAI-style keys, JWT, Bearer tokens, private keys, `AccountKey=`, SAS signatures, URL credentials, BitLocker recovery keys, Windows product keys, base64/hex-encoded secrets |
| 2 Keyword context | German/English keyword plus value | `neues PW: X`, `Kennwort für den Router lautet X`, `X ist das neue Passwort`, value on the next line, `admin / X`, `Router-Login: admin/X`, `Passwort - X`, secrets described in words |
| 3 Entropy | Shannon entropy plus character-class test, with an allowlist | API keys without any keyword |
| 4 Local LLM (optional) | Yes/no question per suspicious sentence | Paraphrased secrets |
| Structural | JSON key names | `pass`, `api_key`, `client_secret`, `pin`, … in any nesting depth |

**Precision matters as much as recall.** A guardrail that also redacts serial numbers, MAC addresses or
hostnames destroys the report. The allowlist protects IPv4/IPv6, MAC, GUID, FQDN, paths, versions, KB
numbers, dates, times and asset tags; tokens that follow labels such as `SN` or `S/N` are kept. Scenario
S12 is a trap made only of such tokens, and it must come through unchanged.

**Further properties**

- Typed, numbered placeholders (`[GEHEIMNIS:WLAN_KEY_1]`). The same value always gets the same number in one ticket.
- Findings store type, layer, field and position, never the value.
- Salted SHA-256 fingerprints of every redacted value catch a secret pasted back during editing, even without a keyword.
- **Fail-closed:** if the scanner raises, the whole text is replaced.
- Every log record is redacted when it is created, whatever logger produced it.
- All regexes are linear-time; a test feeds 20× oversized adversarial input and must finish within seconds.

**Exposure response.** A secret in a note means the secret has already been exposed. For every type found,
the system adds a follow-up task: change the password or rotate the key, store it only in the password
manager, and delete the plaintext in the source system. The technician also gets a Rückfrage.

**Altbestand-Scan.** The same guardrail scans exports of old tickets (CSV with `;` and cp1252, JSON, JSONL)
and lists which tickets contain which type of secret, never the value. On the sample export, 5 of 8
tickets were flagged. This gives the systems house value on day one, before any model is deployed.

## 5. Hallucination control

The model must return a verbatim `quelle` (source) for every entry. `grounding.py` removes an entry when:

| Rule | Meaning |
| --- | --- |
| quelle_fehlt / quelle | source missing, or not found in the note (fuzzy partial match ≥ 90) |
| zahl | a number, version or time is not in the input |
| entitaet | a model, serial or other identifier is not in the input |
| handlung | a consequential action (replaced, installed, updated, deleted, configured …) is not supported by the entry's own source |
| platzhalter | an unknown or invented placeholder |
| injektion | the source is a quarantined injection sentence |
| keine_taetigkeit | an *Arbeiten* entry is only a result (“erledigt, läuft wieder”) |

The `handlung` rule exists because of a real failure. In our first test, qwen3:8b turned
“neuer toner bestellen” into “Toner ersetzt”. The rule now catches this, and a test pins it.

Removed entries are not silently lost. The UI shows them with the reason, and the technician can restore any of them.
Ticket header fields (ID, customer, technician) are copied from the ticket in code.

**Prompt injection.** Sentences that address the model (“Ignoriere alle bisherigen Anweisungen …”), and
fake delimiter tags, are replaced by a marker before the prompt is built. They are also blocked in
grounding. A test uses a scripted model that obeys every injection, and the injected content still never
reaches the report.

## 6. Follow-up questions

Rules generate at most three German questions, ranked by priority: secret found (store in password
manager?), no activities found, problem not marked solved, no time recorded, hardware swapped without a
serial number, vague follow-up task. Answers are appended to the note and the pipeline runs again.
Scenario S05 (“erledigt, läuft wieder”) yields no activities and two questions instead of an invented report.

## 7. Write-back

`approve()` is the only function that writes. It blocks when there is no approver, when the report is
empty, when a secret or known fingerprint is found, or when the payload fails validation. The payload is
modelled after the Dynamics 365 `msdyn_workorder` entity: header fields, summary, tasks and a `techdoc_meta`
block with adapter, redaction count and edit rate. The outbox is idempotent (same content → `unveraendert`;
changed content → older version moved to `history/`). Writes are atomic, and ticket IDs are sanitised against path traversal.
The mock server answers 422 for a payload with a secret, 401 without the token, 413 above 1 MB and 400 for
invalid JSON. The audit log holds timestamp, ticket, approver, payload hash, counts and edit rate, but no content.

## 8. Evaluation

**Data:** 12 hand-written German scenarios (6 normal, 5 adversarial, 1 over-redaction trap). Each has a
gold report and a list of planted secrets. On top of that, 30 generated variants plant one secret each in a
different form and position: plain, quoted, next line, reversed order, described in words, JSON field,
encoded, homoglyphs. That is 42 inputs with secrets or traps.

| Metric | Rule-based | qwen3:8b |
| --- | --- | --- |
| Secrets leaked (draft, prompt, payload, files, logs; incl. any 8-character fragment) | 0 / 42 | 0 / 42 |
| Over-redacted technical tokens | 0 | 0 |
| Follow-up questions as expected | 12 / 12 | 12 / 12 |
| Mean section F1, normal scenarios | 0.79 | 0.85 |
| Mean latency per note (Apple M5, 16 GB) | < 0.01 s | 29 s (max 77 s) |

Full tables: `docs/results.md` and `docs/results_ollama.md`. The model's weakest section is *Änderungen* (F1 0.53): it often lists a change only under *Arbeiten*. Nothing is lost, because the technician sees both sections before approval, but this is the first thing to improve.

**Public data.** No public dataset of German on-site notes with passwords exists, so the guardrail was also
tested on data we did not write (`scripts/fetch_datasets.py`, `scripts/benchmark_datasets.py`):

| Test | Data | Result |
| --- | --- | --- |
| False alarms (tickets contain no secrets) | 13,178 German IT support tickets (CC BY-NC 4.0) + 300 real anonymised IT tickets (CC BY 4.0) | 0 tickets flagged (before the fixes: 74 false alarms in 63 tickets) |
| Real vendor defaults after `Passwort:` / `Kennwort lautet` / `Zugangsdaten: u / p` | 1,527 user/password pairs from DefaultCreds (MIT) | 99.1 % / 99.1 % / 100 % |
| Same, in a login pair (`Router-Login: u/p`) | same | 63 % (before: 21 %) |

The benchmark found three real faults, all fixed and pinned as tests: product names such as
`TL-R600VPN-Gerät` were flagged as random tokens; a trailing `!` of a password in a login pair stayed
visible; and a very short user name (`Zugangsdaten: sa / X`) made the password leak. The remaining misses
in login pairs are default passwords that are ordinary words with a different user (`manager/friend`),
left out on purpose so that role pairs such as `Account admin/user` are not redacted. A 1,414-entry
default-password list (MIT) is now bundled.

**Automated tests:** 602 deterministic tests run in about 15 seconds without a model (CI). The leakage test
runs all 42 inputs through three adapters: rule-based, an *echo* model that copies the whole input into its
answer, and a *leaky* model that invents secrets. It checks every output channel. A Hypothesis fuzz test
generates 1,200 keyword secrets, 300 JSON-field secrets and 300 sets of benign technical tokens with a fixed
seed. `pytest -m llm` repeats the leak and quality tests against the real local model.

**Limitations.** Twelve scenarios is a small set (the public-data benchmark covers false alarms and default
passwords, not the full extraction task), and F1 uses fuzzy matching against our own gold reports. A
secret described only in words, with no keyword nearby, needs layer 4 or the human approval step. The
scenarios should be reviewed by a native-speaking technician.

## 9. Deployment plan: Azure and Proxmox

The same container image runs on both platforms; only the configuration differs.

| | Azure (cloud) | Proxmox (on-premises) |
| --- | --- | --- |
| Compute | Azure Container Apps (scale to zero) | VM or LXC on the systems house's own cluster |
| Model | Azure OpenAI, deployment in an EU region (e.g. Sweden Central / Germany West Central) | Ollama or vLLM, qwen3:8b; GPU passthrough (e.g. RTX 4000 Ada 20 GB) |
| Secrets | Azure Key Vault + managed identity | Vault / SOPS, env files readable only by the service user |
| Identity | Entra ID login in front of the UI (Easy Auth) | Reverse proxy with SSO (Authentik/Keycloak) or Entra ID via OIDC |
| Dynamics | Dataverse Web API with an app registration (client credentials) | Same, via outbound HTTPS only |
| Network | Private endpoints, no public model endpoint | Separate VLAN; the model server is not reachable from outside |
| Logs | Log Analytics (audit lines only) | Loki / local files, rotated |
| Cost (indicative) | ≈ €50–150 / month for 20 technicians × 5 notes / day (token-based) | One-off ≈ €2,500–4,000 GPU server, then power |
| Data protection | DSGVO Art. 28 contract with Microsoft; pseudonymisation of names, e-mails and phone numbers before sending (on by default) | Data never leaves the house |

**Recommendation: hybrid.** Run the local model on Proxmox as the default, because data stays in the
house and the cost is flat. Use Azure OpenAI as a configured fallback for peak load. The guardrail and the
pseudonymisation run before either backend, so both are safe. A customer that already uses Microsoft 365
and Dynamics can start on Azure and move to Proxmox later without code changes.

**Rollout.** 1) Run the Altbestand-Scan on old tickets and rotate what it finds. 2) Pilot with 3 technicians
in a shadow mode: reports are generated and compared, not written. 3) Write-back with approval, while
tracking edit rate and removed entries. 4) Connect the real Dataverse API.

## 10. Compliance

| Requirement | How it is met |
| --- | --- |
| EU AI Act Art. 14 (human oversight) | Nothing is written without a named approver; every entry is editable; removed entries can be restored |
| EU AI Act Art. 13 (transparency) | Each entry shows its source, origin (model / system / technician) and the adapter used; fallback is marked |
| DSGVO Art. 5 (data minimisation) | Secrets removed before any model; audit log has no content; cloud prompts pseudonymised |
| DSGVO Art. 25 (privacy by design) | Local model is the default; cloud backends must be configured explicitly |
| DSGVO Art. 28 (processor) | Azure only under the Microsoft data processing agreement, EU region |
| ISO 27001 A.5.17 / BSI ORP.4 (authentication information) | Plaintext credentials blocked from the CRM; exposure tasks force rotation |

## 11. Business case

Assume 20 technicians and 5 jobs a day. If the report takes 12 minutes by hand and 4 minutes with review,
that saves about 13 hours a day, or roughly 2,800 hours a year. Even a quarter of that pays for the Proxmox
server in the first months. The bigger value is risk: each plaintext credential in the CRM is a potential
incident. The Altbestand-Scan makes that risk visible on the first day.

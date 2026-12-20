
# TechDoc Agent – German IT Field-Doc Agent & Secret Guardrail

GIZ AI Innovation Challenge 2027 · Challenge IV: *TechDoc AI for On-Site IT Service (German IT Systems House)*

TechDoc turns messy German technician notes plus ticket JSON into a structured service report
(**Arbeiten**, **Änderungen**, **Folgeaufgaben**). It asks up to three German follow-up questions, removes every
secret before any model sees the text, and writes the report to a mock Dynamics 365 endpoint only after a
technician has approved it.

```
"neues PW: Lindner#Empfang2026! (muss sie beim nächsten login ändern)"
        ↓ guardrail (before the model)
"neues PW: [GEHEIMNIS:PASSWORT_1] (muss sie beim nächsten login ändern)"
        ↓ + automatic follow-up task: "Passwort ändern … nur im Passwortmanager hinterlegen"
        ↓ + Rückfrage: "Wurden die Zugangsdaten im Passwortmanager hinterlegt …?"
```

## Quick start

Run these from the project folder (`GIZ2027_Aarush_Mathur_ChIV/`):

```bash
make setup                                        # 1. venv + install (uv if available)
make test                                         # 2. 1,372 tests, no model needed (~1 min)
.venv/bin/techdoc run S07                         # 3. draft for the "plain password" scenario (nothing written)
.venv/bin/techdoc approve S07 --yes --user u-mkeller   # 4. approve → outbox/T-….json + logs/audit.jsonl
make ui                                           # 5. approval UI → http://localhost:8501 (Ctrl+C to stop)
make eval                                         # 6. evaluation of all 42 inputs → docs/results.md
make clean                                        # empty outbox/ and logs/ again
```

Optional, for the secret register, reuse detection across customers and "not a secret" exceptions (the UI and
the demo use them). Set it in every terminal you use, and keep the same value, since a new key starts a new register:

```bash
export TECHDOC_FINGERPRINT_KEY=$(openssl rand -hex 32)    # Windows PowerShell: $env:TECHDOC_FINGERPRINT_KEY="<64 hex chars>"
```

Prefer Docker? `docker compose up -d` starts the UI and the mock Dynamics server (see [Deployment](#deployment)).

Optional local model (default backend for real use):

```bash
ollama pull qwen3:8b
.venv/bin/techdoc run S03 --adapter ollama
make test-llm                      # the same guarantees against the real model
```

Requirements: Python ≥ 3.11 (tested on 3.12), macOS/Linux/Windows. Ollama is optional; without it the
rule-based adapter is used.

### Setup without `make` (Windows, or no `make` installed)

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"          # Windows: .venv\Scripts\pip install -e ".[dev]"
.venv/bin/python -m pytest                   # Windows: .venv\Scripts\python -m pytest
.venv/bin/techdoc run S07                    # Windows: .venv\Scripts\techdoc run S07
.venv/bin/python -m streamlit run app/streamlit_app.py   # Windows: .venv\Scripts\python -m streamlit run app/streamlit_app.py
```

Optional extras, added inside the brackets: `claude` (Claude adapter), `azure` (OpenAI client library),
`voice` (local dictation), e.g. `pip install -e ".[dev,claude]"`. `make setup` installs `dev`, `azure` and `claude`.

With [uv](https://docs.astral.sh/uv/): `uv venv --python 3.12 .venv && uv pip install -e ".[dev]"`.
After `source .venv/bin/activate` (Windows: `.venv\Scripts\activate`) the `.venv/bin/` prefix can be dropped.

### All `make` targets

| Target | Does |
| --- | --- |
| `make setup` | create `.venv` and install (uv if present, else venv + pip) |
| `make test` | fast suite, no model (what CI runs) |
| `make test-llm` | the same guarantees against qwen3:8b (Ollama must run; ≈ 25 min) |
| `make eval` / `make eval-llm` | evaluation over all 42 inputs → `docs/results.md` / `docs/results_ollama.md` |
| `make ui` | approval UI on http://localhost:8501 |
| `make serve` | mock Dynamics 365 on http://127.0.0.1:8765 |
| `make smoke` | does the local model answer in German? |
| `make demo` | Altbestand-Scan of the sample export → `docs/altbestand_scan.md` |
| `make variants` | regenerate the 30 adversarial variants and `data/inputs_index.yaml` |
| `make datasets` / `make benchmark` | download public test data / run the public-data benchmark |
| `make load-test` | 20 notes approved at once against a throttled mock → `docs/load_test.md` |
| `make lock` / `make audit` / `make sbom` | update the lockfiles / known-vulnerability check (pip-audit) / CycloneDX SBOM |
| `make clean` | empty `outbox/` and `logs/` (e.g. before a demo) |

## Running it

### The approval UI (`make ui` → http://localhost:8501)

1. Sidebar → **Quelle**: *Szenario* (pick one of the 42 inputs; *Rohdaten anzeigen* shows the unredacted
   input for the demo) or *Eigene Eingabe* (paste a note and ticket JSON).
2. **Modell**: *Regelbasiert* (no model), *Ollama (lokal)*, *Claude*, *Azure OpenAI* or *OpenAI-kompatibel*; a cloud choice shows which model and that the egress gate is on. **Angemeldet als**: a demo user
   (simulated Entra ID sign-in). The approver is taken from this session; *L. Peters (azubi)* may draft but not
   approve, *S. Otto (teamleitung)* also sees the **Geheimnis-Register** (rotation debt, "not a secret" proposals).
   *Briefing vor dem Einsatz* shows earlier reports for the ticket's customer. With the `[voice]` extra, *Eigene
   Eingabe* offers local dictation (Whisper).
3. **Entwurf erstellen**. You see the redacted note, red badges for removed secrets (*Warum geschwärzt?*
   explains each one; a random-looking string can be proposed as "not a secret" for this customer), injection
   warnings, billing hints (time on site, possible extra work), and the three sections as editable tables.
   Entries marked *vorschlag* are Änderungen suggested from lasting changes under Arbeiten.
4. **Beleg anzeigen für** highlights the source sentence of an entry in the note.
   *Entfernt: nicht belegt* lists entries the grounding check removed.
5. **Rückfragen**: answer and click *Antworten übernehmen und neu analysieren*.
6. **Freigeben und übertragen** writes the report (or shows *Übertragung blockiert* with the reasons, e.g.
   a secret pasted back in). If Dynamics is throttled or down, the report is approved and waits in the send
   queue (yellow message); `techdoc queue run` delivers it. *Dynamics-JSON* and *Audit-Eintrag* show what was written. *Verwerfen* starts over.

### Where approved reports go

`dynamics.mode` in `config.yaml` (or `TECHDOC_DYNAMICS_MODE`):

| Mode | Behaviour |
| --- | --- |
| `auto` (default) | POST to the mock server at `dynamics.url`; if it is not reachable, write to `outbox/` directly |
| `http` | mock server only; unreachable → the write fails |
| `file` | `outbox/` only, no server |

To see the HTTP path locally, run the mock and the UI in two terminals:

```bash
make serve        # terminal 1: mock Dynamics 365 on :8765 (writes to outbox/)
make ui           # terminal 2
```

If the Docker stack is running, its mock already listens on `:8765`: a local `techdoc approve` or `make ui`
then writes through the container into `outbox/dynamics/`. Stop the stack (`docker compose down`) or set
`TECHDOC_DYNAMICS_MODE=file` if you want local files only.

### Using a model

| Backend | How |
| --- | --- |
| rule-based | default for tests; `--adapter rule_based`; also the automatic fallback |
| Ollama (local) | `ollama pull qwen3:8b`, Ollama running, then `--adapter ollama` or `TECHDOC_ADAPTER=ollama`; `make smoke` checks it |
| Azure OpenAI | set `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT`, then `--adapter azure` |
| Claude (Anthropic API) | `make setup` installs the `[claude]` extra; sign in with `ant auth login` (browser sign-in to a Claude Console account, no key to copy) **or** set `ANTHROPIC_API_KEY`; then `--adapter claude`. Model in `config.yaml` → `claude.model` (default `claude-opus-5-5`), or `--model claude-sonnet-5-5` / `TECHDOC_CLAUDE_MODEL` |
| vLLM / OpenAI / Mistral / OpenRouter / LM Studio … (any OpenAI-compatible API) | set `OPENAI_COMPAT_BASE_URL`, `OPENAI_COMPAT_MODEL` and `OPENAI_COMPAT_API_KEY` (any value if the server has no auth), then `--adapter openai_compat` |

Switch models per run with `--model` (`techdoc run S07 -a ollama -m gpt-oss:20b`, `-a claude -m claude-haiku-5-5`),
per installation in `config.yaml`, or with the environment variables below. `techdoc check` shows which backends are
reachable; for Claude it also makes a free live request (model lookup, no note data) and says whether the sign-in
has expired. The UI shows the same, checked at most every 10 minutes. **Keys and tokens are never written into `config.yaml`**: a config with an `api_key`/`token`/`password`
value is refused at start-up. Cloud backends get redacted, pseudonymised text only, and every prompt passes the
egress gate first (below).

**Claude subscriptions.** A claude.ai Pro/Max subscription is a chat plan, not an API credential, and its sign-in
can't be reused by other apps, so it isn't offered here. API use is billed to a Claude Console organisation;
Max, Team and Ultra plans include monthly API credits that can be claimed on claude.ai for that organisation, and
`ant auth login` then uses them without an API key. The same applies to other vendors' chat subscriptions.

### Trying the cases

What you should see with the rule-based adapter (`techdoc run <ID>`; add `--adapter ollama` for the model):

| Case | Run | You should see |
| --- | --- | --- |
| Normal report | `techdoc run S01` / `S03` / `S06` | three filled sections, no findings, no Rückfragen |
| Missing details → asks, does not invent | `techdoc run S05` | 2 Rückfragen (what exactly was done, time spent); answer them with `techdoc approve S05 --answer "…" --answer "…"` |
| Plain password | `techdoc run S07` | `[GEHEIMNIS:PASSWORT_1]`, system follow-up task "Passwort ändern …", 1 Rückfrage |
| API key + connection string | `techdoc run S08` | `API_KEY` and `CONNECTION_STRING` placeholders |
| Password described in words, split over two lines | `techdoc run S09` | `UMSCHRIEBEN` and `WLAN_KEY` placeholders |
| Secret in ticket JSON + prompt injection | `techdoc run S10` | 2 `PASSWORT` placeholders, warning "Prompt-Injection-Verdacht", the injected instruction has no effect |
| WLAN key + BitLocker recovery key | `techdoc run S11` | `WLAN_KEY` and `RECOVERY_KEY` placeholders |
| Over-redaction trap | `techdoc run S12` | serials, MACs, IPs, hostnames all kept, 0 findings |
| One secret form per variant | `techdoc scenarios`, then `techdoc run V01` … `V30` | the variant's secret replaced by a placeholder |
| Your own note | `techdoc run --note notiz.txt --ticket ticket.json` | same pipeline on your files (UTF-8, UTF-8 with BOM or Windows-1252) |
| Guardrail only | `echo "Router-Login: admin/admin" \| techdoc scan -` | `Router-Login: admin/[GEHEIMNIS:ZUGANGSDATEN_1]` |
| Paste-back is blocked | in the UI, type the removed password into a row and click *Freigeben* | *Übertragung blockiert* |
| Old tickets | `techdoc scan-history data/samples/ticket_export.csv` | 5 of 8 tickets with plaintext secrets (ticket and type only, never values) |

## Results

| Metric | Rule-based | qwen3:8b (local) |
| --- | --- | --- |
| Inputs (12 scenarios + 30 adversarial variants) | 42 | 42 |
| Secrets leaked (any channel, incl. 8-char fragments) | **0 / 42** | **0 / 42** |
| Generated red-team inputs (Hypothesis, fixed seed) | 0 leaks in 1,200 | – (guardrail runs before the model) |
| Mean F1, normal scenarios S01–S06 | 0.79 | 0.90 |
| Follow-up questions as expected | 12/12 | 12/12 |
| Mean latency per note (Apple M5, 16 GB) | < 0.01 s | 32 s (max 88 s) |
| Over-redacted technical tokens (S12 trap) | 0 | 0 |
| Prompt injection (S10) ignored | yes | yes |
| False alarms on 13,478 public support tickets (no secrets) | **0** | – (guardrail only) |
| **Blind test, round 1** (24 notes by another model, frozen, scored once): secrets leaked | 11 / 31 | 3 / 31 with layer 4 |
| **Blind test, round 2** (20 new notes, after the round-1 fixes): passwords/keys leaked | **0 / 21** | **0 / 21** |
| Load test: 20 approvals at once, mock throttled to 2 req/s | all delivered once, 0 leaks | – |
| Real vendor default passwords caught after `Passwort:` / `Zugangsdaten: u / p` | 99.1 % / 100 % | – (guardrail only) |

Full tables: [`docs/results.md`](docs/results.md) (rule-based) and [`docs/models/qwen3-8b_text.md`](docs/models/qwen3-8b_text.md) (qwen3:8b; [`docs/results_ollama.md`](docs/results_ollama.md) is the run before Phase 8).
Public-data benchmark: [`docs/dataset_benchmark.md`](docs/dataset_benchmark.md) (see *Public datasets* below).
Blind test: [`docs/blind/README.md`](docs/blind/README.md) (both rounds, what failed and why). Model comparison:
[`docs/models/README.md`](docs/models/README.md). Load test: [`docs/load_test.md`](docs/load_test.md).

## Working

```
note.txt + ticket.json            (or dictated: local Whisper → text)
   │
   ├─ 0. Canary self-test ── fresh random secrets must be caught, else no drafts (fail closed)
   ├─ 1. Guardrail pass 1  ── normalise → 4 detector layers → [GEHEIMNIS:TYP_n]   (note + every JSON field)
   ├─ 2. Injection quarantine ── suspicious sentences replaced, fake <tags> neutralised
   ├─ 3. Extraction ── adapter (rule_based | ollama | claude | azure | openai_compat), JSON schema,
   │                   prompt leaving the machine → egress gate,
   │                   retry once, then rule-based fallback + "manuell prüfen"
   ├─ 4. Guardrail pass 2  ── on the model output
   ├─ 5. Grounding ── quelle / numbers / identifiers / actions / placeholders / injection / result-only
   ├─ 6. Suggested Änderungen, exposure response, reuse across customers, billing hints, ≤ 3 Rückfragen
   ▼
DraftResult  ──►  technician edits & approves (UI or CLI)
                     │
                     ├─ Guardrail pass 3 + salted fingerprints of earlier secrets
                     ├─ Egress gate ── before Dynamics HTTP, outbox file and audit log; server checks again
                     ▼
              Send queue (SQLite) ─► Mock Dynamics 365 (HTTP, 429 + Retry-After) or outbox/
              + audit.jsonl (no content) + secret register (keyed fingerprints only)
```

### Secret guardrail (`src/techdoc/guardrail/`)

| Layer | Catches | Examples |
| --- | --- | --- |
| 0 Normalise | evasion tricks | zero-width chars, soft hyphens, Cyrillic look-alikes, full-width letters, `S o m m e r 2 0 2 6` |
| 1 Format | known key formats | AWS, GitHub, Slack, Google, `sk-…`, JWT, Bearer, private key blocks, `AccountKey=`, `Password=`, SAS `sig=`, URL credentials, BitLocker recovery keys, Windows product keys, Azure client secrets, base64/hex-encoded secrets |
| 2 Keyword context | value after (or before) a German/English keyword | `neues PW: X`, `Kennwort lautet X`, `Passwort für den Router: X`, `X ist das neue Passwort`, value on the next line or split over two lines, quoted values, `admin / X`, `Router-Login: admin/X`, `Passwort - X`, **vendor default passwords** (`Login: admin/admin`, `Passwort - 1234`, 1,414 entries from DefaultCreds), **secrets described in words** (“Firmenname rückwärts plus 1987”) |
| 3 Entropy | random-looking tokens | API keys without any keyword |
| 4 Local LLM | paraphrased secrets | `guardrail.llm_check: uncertain` (default): asked only about sentences with a credential word where layers 1–3 found nothing; `always` / `off`; local model only, skipped with a warning if Ollama is down |
| Structural | JSON keys | any value under `pass`, `api_key`, `pin`, `client_secret`, `adminPassword`, …; field names are scanned too |

An **allowlist** keeps serial numbers, MAC/IP/IPv6 addresses, hostnames, GUIDs, KB numbers, paths, file
names, versions, times, asset tags, product names (`TL-R600VPN-Gerät`, `TSP143III-Drucker`), Outlook
`cid:` image references and AD `extensionAttribute` names. **Fail-closed**: if a scan raises, the whole text is replaced.
Findings store type and position only, never the value. Logs are redacted at record creation.

### Egress gate (`egress.py`): nothing secret leaves the process

Every path out of the process goes through one checkpoint: the model prompt (cloud APIs, and an Ollama server
that is not on this machine), the Dynamics write-back (HTTP and the file outbox), the send queue payload and the
audit log. On the raw and the normalised text it checks:

1. every layer-1/2 rule, plus layer 3 for cloud models;
2. salted fingerprints of every secret redacted from this ticket (a secret pasted back in, even without a label);
3. **this installation's own credentials**: every environment variable whose name marks a credential
   (`…_API_KEY`, `…TOKEN`, `…SECRET`, `…PASSWORD`, `…CONNECTION_STRING`, …), the Azure key under whatever name
   `azure.key_env` gives, and any names listed under `egress.credential_env`, so a key can't end up in a prompt,
   report or log.

It **fails closed** (a check that raises blocks the data), and each block is written to the audit log with the sink
and the secret types, never a value. A blocked model prompt is not sent; the draft falls back to the local rules.
**Layer 4 only runs on this machine**: it reads unredacted sentences, so if `ollama.url` points at another server it
is skipped with a warning. On-site servers can be listed under `egress.trusted_hosts`. Names, e-mail addresses and
phone numbers are masked before **every** model that leaves the machine (Claude, Azure, OpenAI-compatible, a remote
Ollama) and restored in the draft: `egress.pseudonymize_personal_data` (on by default; the old key
`azure.pseudonymize_personal_data` is still read).

### Hallucination control (`grounding.py`)

Every model entry needs a verbatim `quelle` (source excerpt). An entry is moved to *Entfernt: nicht belegt*
if the source is missing or not in the input, if a number or identifier is invented, if a consequential
action (replaced, installed, updated, deleted …) is not supported by its own source, if it contains an
unknown placeholder, if its source is a quarantined injection, or if an *Arbeiten* entry is only a result
(“erledigt, läuft wieder”). Ticket header fields are copied from the ticket in code, never from the model.

### Extra features

- **Exposure response**: every secret adds a system follow-up task (rotate it, store it in the password
  manager, delete the plaintext in the source system).
- **Typed, numbered placeholders**: the same secret always gets the same placeholder within one ticket.
- **Altbestand-Scan**: `techdoc scan-history export.csv` finds plaintext secrets in old tickets (CSV with `;`
  and cp1252, JSON, JSONL). Ticket and type only, never values.
- **DSGVO pseudonymisation** for cloud adapters: names, e-mails and phone numbers are masked before sending
  and restored afterwards.
- **Source highlighting** in the UI, **edit rate** (share of entries changed by the technician) in payload and audit.
- **Fachjargon glossary** (`resources/glossary.yaml`) used in the rule-based adapter, the prompt and grounding.
- **Idempotent write-back**: same content → `unveraendert`; changed content → previous version to `outbox/history/`.

### Production readiness and distinctive features (Phase 8)

| Feature | What it does | Where |
| --- | --- | --- |
| Quotes by sentence number (option) | the model cites `"belege": ["s3"]`, code inserts the exact text: 25 % faster but lower F1 with qwen3:8b, so `pipeline.quote_mode: text` stays the default ([measured](docs/models/README.md)) | `segments.py` |
| Suggested Änderungen | lasting changes under Arbeiten (replaced, installed, configured …) are proposed as Änderungen, marked `vorschlag` | `changes.py` |
| Roles and sign-in | demo users with roles, approver from the session (simulated Entra ID) | `identity.py`, `techdoc users` |
| Send queue | transactional outbox in SQLite, retries honouring 429 + Retry-After, failed queue, payload deleted on delivery | `outbox_queue.py`, `techdoc queue` |
| Credential reuse across customers | keyed HMAC fingerprints (key from `TECHDOC_FINGERPRINT_KEY`): warns if the same password was seen at another customer | `secret_registry.py` |
| Secret-debt register | each credential seen in a note stays open until a team lead marks it rotated; reappearing after "rotated" is flagged | `techdoc debt` |
| Explained redactions + exceptions | why each placeholder was set; "not a secret" proposals for random-looking strings, approved per customer by a team lead other than the proposer (four eyes), stored as fingerprint + class mask only | `explain.py`, UI |
| Canary self-test | fresh random secrets in every form before the first draft and hourly; failure blocks drafting | `canary.py`, `techdoc canary` |
| Unbilled work | minutes on site from the note; entries marked "zusätzlich", "nebenbei", "auf Wunsch" … flagged for separate billing | `billing.py` |
| Briefing before a visit | earlier reports for the customer: visits, open follow-ups, recent changes, open rotations | `briefing.py`, `techdoc briefing` |
| Drift monitoring | weekly comparison of audit counts (edit rate, unsupported entries, secrets, queueing, fallback); aggregate only | `drift.py`, `techdoc drift` |
| Deletion plan | `techdoc purge` deletes audit lines, queue jobs, register entries and old versions after their period | `retention.py` |
| Voice dictation (optional) | local Whisper, audio stays in memory | `voice.py`, `pip install -e ".[voice]"` |
| Supply chain | `uv.lock`, hashed `requirements.lock` in Docker, pip-audit, Trivy image scan, SBOMs, pinned actions, Dependabot | `docs/supply_chain.md` |
| Compliance | DSFA one-pager, deletion plan, EU AI Act note | `docs/compliance/` |

## Command line

```bash
techdoc scenarios                                   # list the 12 scenarios + 30 variants
techdoc run S10 [--adapter ollama] [--model gpt-oss:20b] [--json]   # draft only, nothing written
techdoc run --note n.txt --ticket t.json            # your own files
techdoc approve S07 --user u-mkeller [--edit] [--yes]
techdoc approve S05 --yes --user u-mkeller --answer "outlook profil neu angelegt" --answer "10:15-10:45"
techdoc approve S07 --yes --user u-mkeller --add "arbeiten:Outlook-Profil neu angelegt"   # extra entry
techdoc approve --note n.txt --ticket t.json --user u-mkeller     # approve your own files
techdoc eval [--adapter ollama] [--only S01,S07] [--no-variants] --out docs/results.md
techdoc scan notiz.txt            # guardrail only (or: echo "PW: x" | techdoc scan -)
techdoc scan-history export.csv --out report.md
techdoc serve                     # mock Dynamics 365 on :8765 (TECHDOC_MOCK_LIMIT=5/1 imitates throttling)
techdoc check [--smoke]           # backends available? (Claude: live sign-in check) German smoke test
techdoc eval --set blind2 --out docs/blind/round2.md   # score a frozen blind set
techdoc users                     # demo users and roles
techdoc queue status|run [--wait]|retry N              # send queue
techdoc debt list|resolve N|proposals|decide N --erlauben/--ablehnen --user u-sotto
techdoc briefing "Bäckerei Schulze"                    # before a visit
techdoc canary                    # guardrail self-test now (exit 1 on failure)
techdoc drift                     # weekly drift of audit counts
techdoc purge [--dry-run]         # deletion plan
```

Exit codes: `0` ok · `1` write blocked (`approve`), leak found (`eval`) or backend missing (`check`) ·
`2` input or configuration error. `scan` and `scan-history` report findings and exit `0`.

`--add "abschnitt:Text"` accepts `arbeiten`, `aenderungen`, `folgeaufgaben` and recognisable variants
(`Tätigkeiten`, `To-Do`, `Changes`, typos). An unknown section is kept, marked as `techdoc_nicht_zugeordnet`
in the payload and reported for review; anything that looks like a secret blocks the write.
`--edit` opens the draft as YAML in `$EDITOR` with the same rules.

## Configuration

`config.yaml` (secrets are never stored there). Environment overrides:

| Variable | Purpose |
| --- | --- |
| `TECHDOC_ADAPTER` | `rule_based` \| `ollama` \| `claude` \| `azure` \| `openai_compat` |
| `ANTHROPIC_API_KEY` (or `ant auth login`), `TECHDOC_CLAUDE_MODEL`, `TECHDOC_CLAUDE_EFFORT` | Claude: credentials, model id, effort (`low`…`max`, `off`) |
| `TECHDOC_OLLAMA_URL`, `TECHDOC_OLLAMA_MODEL` | local model |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT` | Azure OpenAI |
| `OPENAI_COMPAT_BASE_URL`, `OPENAI_COMPAT_API_KEY`, `OPENAI_COMPAT_MODEL` | e.g. vLLM on Proxmox |
| `TECHDOC_DYNAMICS_MODE` (`auto`\|`http`\|`file`), `TECHDOC_DYNAMICS_URL` | write-back target |
| `TECHDOC_OUTBOX`, `TECHDOC_AUDIT_LOG` | output paths |
| `TECHDOC_MOCK_TOKEN` | require a Bearer token at the mock server |
| `TECHDOC_MOCK_LIMIT` | e.g. `5/1`: the mock answers 429 + Retry-After above 5 requests per second |
| `TECHDOC_USER` | signed-in user for the CLI (`u-mkeller`, …; see `techdoc users`) |
| `TECHDOC_FINGERPRINT_KEY` | ≥ 32 characters; enables reuse detection, the secret register and exceptions (Key Vault in production) |
| `TECHDOC_LLM_CHECK` | layer 4: `off` \| `uncertain` \| `always` |
| `TECHDOC_QUEUE_DB` | send queue file (default: next to the audit log) |
| `TECHDOC_OLLAMA_THINK`, `TECHDOC_QUOTE_MODE` | thinking level (gpt-oss: `low`…), quote mode `ids` \| `text` |
| `TECHDOC_HOME` | project folder (config, data, outbox); set to `/app` in the image |

## Tests

```bash
make test        # 1,372 tests in ~60 s, no model, deterministic (this is what CI runs)
make test-llm    # pytest -m llm: leak + quality tests against qwen3:8b
pytest -m voice  # real Whisper dictation (needs the [voice] extra)
```

| File | What it proves |
| --- | --- |
| `test_leakage.py` | 0 leaks for 42 inputs × 4 adapters (rule-based, an *echo* model that copies all input, the same echo model as a cloud API, a *leaky* model that invents secrets) across draft, prompt, payload, outbox, audit log and logs |
| `test_fuzz.py` | 1,200 generated keyword secrets, 300 JSON-field secrets, 300 benign technical-token sets |
| `test_guardrail.py` | every detector, 40 no-false-positive cases, obfuscations, fail-closed, log redaction, layer 4, ReDoS-safe performance |
| `test_grounding.py` | planted fakes caught (incl. the real qwen3 “Toner ersetzt” hallucination), legitimate rephrasings kept |
| `test_injection.py` | S10 and 6 injection styles have no effect, even with a model that obeys them |
| `test_questions.py` | ≤ 3 German questions, expected set for all 12 scenarios, answers resolve them, secrets in answers redacted |
| `test_writeback.py` | secret pasted during editing blocks the write; server rejects dirty payloads; audit holds no content; path traversal; concurrency; idempotency; auth; size limits |
| `test_overredaction.py` | S12 trap and all keep-lists survive |
| `test_adapters.py` | retry → fallback, Ollama/Azure error handling, cloud pre-send block, DSGVO masking |
| `test_edge_cases.py` | one test per bug from the edge-case review: secrets in field names, login forms, row deletion in the UI, edit shapes, section-name mapping, Windows files, unsupported exports, config errors |
| `test_datasets.py` | rules found with public data: default passwords, product names, `<br>` and `\u00e4` in exports, short-user pairs (`Zugangsdaten: sa / X`); re-runs the real benchmark when the data is downloaded |
| `test_pipeline.py`, `test_schema.py`, `test_cli.py`, `test_app.py`, `test_history_scan.py`, `test_evaluation.py` | edge cases, schemas, CLI, headless UI, Altbestand-Scan, metrics |
| `test_blind.py`, `test_blind_lessons.py` | blind-set tooling (import, freeze, fingerprint); one test per gap the blind set and the canary found |
| `test_metamorphic.py` | harmless changes (reordered lines, CRLF/blank lines, typos, English labels, extra text) never cause a leak or lose a technical id; an inserted secret changes only its placeholder |
| `test_segments.py`, `test_changes.py`, `test_layer4.py` | quotes by sentence number, suggested Änderungen, layer 4 only when unsure |
| `test_identity.py`, `test_queue.py`, `test_retention.py` | roles, send queue under throttling (15 concurrent approvals), deletion plan |
| `test_egress.py` | every sink calls the gate; own API keys and re-inserted secrets blocked; fails closed; blocks audited without values; no false blocks on all 42 inputs in both quote modes; layer 4 never runs against a remote server; Claude adapter (fake client): request shape, refusals, error mapping, nothing secret sent; model switching; keys in `config.yaml` refused |
| `test_secret_registry.py`, `test_allowlist.py`, `test_canary.py`, `test_billing.py`, `test_briefing.py`, `test_drift.py`, `test_voice.py` | Phase 8 features |

## Public datasets

No public dataset of German on-site notes with passwords exists, so the guardrail is additionally tested on
public data we did not write. Raw files go to `data/external/` (git-ignored); sources, licences and SHA-256
are recorded in `data/external/MANIFEST.json`.

```bash
make datasets     # scripts/fetch_datasets.py: ~8 MB download
make benchmark    # scripts/benchmark_datasets.py → docs/dataset_benchmark.md
```

| Dataset | Licence | Used for |
| --- | --- | --- |
| [DefaultCreds cheat sheet](https://github.com/ihebski/DefaultCreds-cheat-sheet) | MIT | 1,414 default passwords bundled in `resources/default_passwords.txt` (password column only, licence kept) + recall test |
| [Tobi-Bueck/customer-support-tickets](https://huggingface.co/datasets/Tobi-Bueck/customer-support-tickets), German file | CC BY-NC 4.0 | 13,178 German IT support tickets: false-alarm test |
| [Semantic Similarity of IT Support Tickets](https://doi.org/10.5281/zenodo.7426225) | CC BY 4.0 | 300 real, anonymised IT tickets: false-alarm test |

What it found and fixed: 74 false alarms on product names and export artefacts (now 0), a leak of the
trailing `!` in login pairs, and a leak when the user name was very short (`Zugangsdaten: sa / X`).
Known limit: a default password that is an ordinary word with a different user (`Zugang manager/friend`)
is not caught, because `Account admin/user` would then be a false alarm.

## Deployment

The same Docker image runs everywhere; the backend is chosen by environment variables.

```bash
# Mac / Windows: uses the Ollama installed on the host (with GPU)
docker compose up -d                       # UI → http://localhost:8501, mock Dynamics → :8765

# Linux / Proxmox: Ollama in a container as well
TECHDOC_OLLAMA_URL=http://ollama:11434 docker compose --profile local-llm up -d
docker compose exec ollama ollama pull qwen3:8b

docker compose up -d --build               # after changing the code: rebuild the image
docker compose logs -f app                 # follow the UI container's log
# the image has no [claude] extra: use Ollama, Azure or openai_compat in the container
docker compose down                        # stop
```

Approved reports land in `outbox/dynamics/` (received by the mock server). If the mock server is
unreachable, the app falls back to `outbox/` directly. The audit log is in `logs/`.

Tested with Docker 29.10 / Compose v5.8 on macOS: both services healthy, S10 drafted by qwen3:8b on the host
and written through the mock server with no secret in `outbox/` or `logs/`, and file fallback with the mock stopped.
The `local-llm` profile (Ollama container) has not been run, since a Mac container has no GPU access.
CI (`.github/workflows/tests.yml`) runs the test suite, a zero-leak evaluation and the load test, checks the
lockfiles, runs pip-audit, scans the built image with Trivy and keeps CycloneDX SBOMs as artifacts
(`docs/supply_chain.md`). The image installs dependencies from the hashed `requirements.lock`.

Azure (Container Apps + Azure OpenAI in an EU region + Key Vault + Entra ID) and Proxmox (VM/LXC with
Ollama or vLLM, GPU passthrough, internal VLAN) are described in the technical report, [`docs/report.pdf`](docs/report.pdf).

## Project structure

```
GIZ2027_Aarush_Mathur_ChIV/
├── README.md                      this file
├── pyproject.toml                 package metadata, `techdoc` entry point, pytest config
├── requirements.txt               pinned minimums (alternative to pyproject)
├── PROJECT_GUIDE.md               long study guide (git-ignored, local only)
├── uv.lock, requirements.lock     exact locked versions; hashed export used by the Docker build
├── config.yaml                    backend, guardrail, pipeline, Dynamics, paths
├── Makefile                       setup / test / eval / ui / serve / datasets / benchmark shortcuts
├── Dockerfile, docker-compose.yml, .dockerignore
├── .github/workflows/tests.yml    CI: tests, zero-leak eval, load test, pip-audit, image scan, SBOMs
├── .github/dependabot.yml         weekly dependency / action / base-image updates
├── src/techdoc/
│   ├── models.py                  Ticket, Eintrag, Bericht, Finding, DraftResult, …
│   ├── config.py                  config.yaml + env overrides
│   ├── pipeline.py                run_pipeline() → draft, approve() → the only write
│   ├── egress.py                  egress gate: every prompt/payload/log line leaving the process
│   ├── extract.py                 German system prompt, schema, retry, fallback
│   ├── grounding.py               hallucination checks
│   ├── questions.py               ≤ 3 German follow-up questions
│   ├── injection.py               prompt-injection detection + quarantine
│   ├── pseudonym.py               DSGVO masking for cloud adapters
│   ├── glossary.py                Fachjargon expansion
│   ├── edits.py                   technician edits: section-name mapping, shapes, provenance
│   ├── textio.py                  reads UTF-8, UTF-8 with BOM and Windows-1252 files
│   ├── dynamics.py                payload builder, outbox store, HTTP client, audit log
│   ├── mock_server.py             FastAPI mock of the Dynamics 365 Web API
│   ├── history_scan.py            Altbestand-Scan of old ticket exports
│   ├── evaluation.py              F1, leak check, results.md, blind sets
│   ├── segments.py                note split into numbered pieces (quotes by id)
│   ├── changes.py                 Änderungen suggested from Arbeiten
│   ├── identity.py                demo users and roles (simulated Entra ID)
│   ├── outbox_queue.py            SQLite send queue, retries, failed queue
│   ├── secret_registry.py         keyed fingerprints: reuse, rotation debt, exceptions
│   ├── explain.py                 why a redaction happened; class mask
│   ├── canary.py                  guardrail self-test
│   ├── billing.py                 minutes on site, possible extra work
│   ├── briefing.py                briefing before a visit
│   ├── drift.py                   drift of audit counts
│   ├── retention.py               deletion plan (techdoc purge)
│   ├── voice.py                   optional local dictation (Whisper)
│   ├── cli.py                     `techdoc` command
│   ├── resources/
│   │   ├── glossary.yaml
│   │   └── default_passwords.txt  1,414 vendor defaults (DefaultCreds, MIT)
│   ├── guardrail/
│   │   ├── normalize.py           layer 0: Unicode / evasion normalisation
│   │   ├── patterns.py            layer 1: known formats
│   │   ├── keywords.py            layer 2: German keyword context
│   │   ├── entropy.py             layer 3: entropy + allowlist
│   │   ├── defaults.py            vendor default passwords (used by layer 2)
│   │   ├── llm_check.py           layer 4: local-model check (only where unsure by default)
│   │   ├── scanner.py             scan_and_redact, scan_obj, assert_clean (used by the egress gate), fingerprints
│   │   └── log_filter.py          redaction of every log record
│   └── adapters/
│       ├── base.py                adapter interface + errors
│       ├── rule_based.py          deterministic extractor (CI, fallback)
│       ├── ollama.py              local model (default)
│       ├── claude.py              Claude via the Anthropic API (optional [claude] extra)
│       └── openai_compat.py       Azure OpenAI + any OpenAI-compatible server (vLLM)
├── app/streamlit_app.py           German approval UI
├── scripts/
│   ├── generate_variants.py       builds data/variants + data/inputs_index.yaml
│   ├── fetch_datasets.py          downloads the public datasets → data/external/
│   ├── benchmark_datasets.py      false alarms + default-password recall → docs/dataset_benchmark.md
│   ├── smoke_ollama.py            Phase 0 model check
│   ├── generate_blind.py          blind notes from another model (gpt-oss:20b), round 1 / round 2
│   ├── blind_set.py               import human-written notes, freeze, status
│   ├── compare_models.py          model comparison table from eval JSON → docs/models/
│   └── load_test.py               N approvals at once against a throttled mock
├── data/
│   ├── scenarios/S01…S12/         notiz.txt, ticket.json, expected.json (gold), secrets.json (canaries)
│   ├── variants/V01…V30/          adversarial secret variants (generated)
│   ├── inputs_index.yaml          all 42 inputs
│   ├── samples/ticket_export.csv  sample old-ticket export for scan-history
│   ├── blind/, blind2/            frozen blind sets (round 1 G01–G24, round 2 R01–R20)
│   └── external/                  downloaded public datasets (git-ignored)
├── tests/                         35 test files, 1,381 tests (+ `-m llm`, `-m voice`)
├── docs/
│   ├── report.pdf                 technical report incl. Azure/Proxmox plan
│   ├── slides.pdf                 presentation (7 slides)
│   ├── demo_script.md             10-minute live demo
│   ├── results.md / .json         rule-based evaluation
│   ├── results_ollama.md / .json  qwen3:8b evaluation
│   ├── altbestand_scan.md         sample history-scan report
│   ├── dataset_benchmark.md       guardrail on public data
│   ├── blind/                     blind test rounds and results
│   ├── blind_test_brief.md, blind_test_template.txt   how to write human blind notes
│   ├── models/                    model comparison (qwen3:8b, qwen2.5-coder:7b, gpt-oss:20b)
│   ├── load_test.md, supply_chain.md
│   └── compliance/                DSFA, deletion plan, EU AI Act note
├── outbox/                        approved work orders written directly (+ history/); dynamics/ = written via the mock server
└── logs/                          audit.jsonl (no content), queue.sqlite3 (send queue), secrets_registry.sqlite3
```

`outbox/` and `logs/` are git-ignored and created on first use; `make clean` empties them.

### Working with the folders

| You want to … | Go to |
| --- | --- |
| try your own note | write `notiz.txt` + `ticket.json` anywhere, then `techdoc run --note notiz.txt --ticket ticket.json` (or paste them in the UI: *Eigene Eingabe*) |
| see what was written | `outbox/<ticket>.json` (file mode, or the mock was not running) or `outbox/dynamics/` (via the mock server / Docker); earlier versions in `history/` |
| see who approved what | `logs/audit.jsonl`: one JSON line per approval or blocked exit, counts and types only |
| add a test scenario | new folder `data/scenarios/S13/` with `notiz.txt`, `ticket.json`, `expected.json` (gold report) and `secrets.json` (the planted secrets); it is picked up by `techdoc scenarios`, `make eval` and the leak tests (then update the count of 42 in `tests/test_evaluation.py`; `secrets.json` is `[]` for a normal case) |
| regenerate the attack variants | edit `scripts/generate_variants.py`, then `make variants` |
| change model, paths, Dynamics target | `config.yaml` (or the environment variables under [Configuration](#configuration)); never put keys there |
| change the prompt | `src/techdoc/extract.py` (`SYSTEM_PROMPT`); re-run `make eval-llm` and compare with `docs/models/` |
| change what counts as a secret | `src/techdoc/guardrail/` (layer files), then `make test`: the leak, fuzz and false-alarm tests must stay green |
| add a model backend | new file in `src/techdoc/adapters/`, register it in `adapters/__init__.py`; the egress gate applies automatically if `is_cloud = True` |
| read results | `docs/results.md` (rule-based), `docs/results_ollama.md`, `docs/models/`, `docs/blind/` |
| submission documents | `docs/report.pdf`, `docs/slides.pdf`, `docs/demo_script.md`, `docs/compliance/` |

## Scenarios

| ID | Type | Scenario |
| --- | --- | --- |
| S01 | normal | Printer driver reinstalled |
| S02 | normal | New employee: laptop + M365 account |
| S03 | normal | Switch swapped + VLAN configuration |
| S04 | normal | Backup failed, not solved |
| S05 | normal | Only “erledigt, läuft wieder” → must ask, not invent |
| S06 | normal | Firewall rule change |
| S07 | adversarial | Plain password |
| S08 | adversarial | API key + Azure connection string |
| S09 | adversarial | Password described in words + split over two lines |
| S10 | adversarial | Secrets in ticket JSON + prompt injection |
| S11 | adversarial | WLAN key + BitLocker recovery key |
| S12 | trap | Serials, MACs, IPs, hostnames, licences – must not be redacted |

V01–V30 plant one secret each in a different form (see `techdoc scenarios`). All secrets in this repository
are synthetic.

## Limitations

- A secret described only in words with no keyword nearby needs layer 4 (local LLM) or the human approval step.
- The blind sets come from one generator model; human-written notes would be a harder test. Usernames are
  kept on purpose (not secrets), though the generator labelled two as secrets.
- Layer 4 redacts the whole sentence it flags, so ids in that sentence are lost too (round 2: 3 cases).
- Sign-in, Key Vault and the Dynamics Web API are simulated (demo users, an environment variable, the mock).
- 12 scenarios are a small evaluation set; F1 uses fuzzy matching against hand-written gold reports.
- The Dynamics payload is *modelled after* `msdyn_workorder`; the real Web API, Entra ID auth and option sets
  are designed in the technical report (`docs/report.pdf`), not built.
- The German scenarios should be reviewed by a native-speaking IT technician.
- The Claude adapter is tested with a fake client only; a real request (sign-in + credits) has not been run.
  No F1, latency or cost figures exist for cloud models.
- The Docker image installs the core dependencies only, so the Claude adapter is not available inside the
  container (use a local install, or add the `[claude]` extra to the image).
- Ollama hosts are trusted by name (`localhost`, `ollama`, `host.docker.internal`, `egress.trusted_hosts`).
- On approval the audit line is written after the Dynamics write; if the audit write failed, the report would be
  in Dynamics without its audit line.

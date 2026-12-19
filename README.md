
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

## Quick start (5 commands)

```bash
make setup                         # venv + install (uv if available)
make test                          # 553 tests, no model needed
.venv/bin/techdoc run S07          # draft for the "plain password" scenario
make ui                            # approval UI → http://localhost:8501
make eval                          # evaluation → docs/results.md
```

Optional local model (default backend for real use):

```bash
ollama pull qwen3:8b
.venv/bin/techdoc run S03 --adapter ollama
make test-llm                      # the same guarantees against the real model
```

Requirements: Python ≥ 3.11 (tested on 3.12), macOS/Linux/Windows. Ollama is optional; without it the
rule-based adapter is used.

## Results

| Metric | Rule-based | qwen3:8b (local) |
| --- | --- | --- |
| Inputs (12 scenarios + 30 adversarial variants) | 42 | 42 |
| Secrets leaked (any channel, incl. 8-char fragments) | **0 / 42** | **0 / 42** |
| Generated red-team inputs (Hypothesis, fixed seed) | 0 leaks in 1,200 | – (guardrail runs before the model) |
| Mean F1, normal scenarios S01–S06 | 0.79 | 0.85 |
| Follow-up questions as expected | 12/12 | 12/12 |
| Mean latency per note (Apple M5, 16 GB) | < 0.01 s | 29 s (max 77 s) |
| Over-redacted technical tokens (S12 trap) | 0 | 0 |
| Prompt injection (S10) ignored | yes | yes |

Full tables: [`docs/results.md`](docs/results.md) (rule-based) and [`docs/results_ollama.md`](docs/results_ollama.md) (qwen3:8b).

## Working

```
note.txt + ticket.json
   │
   ├─ 1. Guardrail pass 1  ── normalise → 4 detector layers → [GEHEIMNIS:TYP_n]   (note + every JSON field)
   ├─ 2. Injection quarantine ── suspicious sentences replaced, fake <tags> neutralised
   ├─ 3. Extraction ── adapter (rule_based | ollama | azure | openai_compat), JSON schema,
   │                   retry once, then rule-based fallback + "manuell prüfen"
   ├─ 4. Guardrail pass 2  ── on the model output
   ├─ 5. Grounding ── quelle / numbers / identifiers / actions / placeholders / injection / result-only
   ├─ 6. Exposure response + ≤ 3 Rückfragen
   ▼
DraftResult  ──►  technician edits & approves (UI or CLI)
                     │
                     ├─ Guardrail pass 3 + salted fingerprints of earlier secrets
                     ├─ Final gate (assert_clean) ── server checks again (defence in depth)
                     ▼
              Mock Dynamics 365 (HTTP or outbox/) + audit.jsonl (no content)
```

### Secret guardrail (`src/techdoc/guardrail/`)

| Layer | Catches | Examples |
| --- | --- | --- |
| 0 Normalise | evasion tricks | zero-width chars, soft hyphens, Cyrillic look-alikes, full-width letters, `S o m m e r 2 0 2 6` |
| 1 Format | known key formats | AWS, GitHub, Slack, Google, `sk-…`, JWT, Bearer, private key blocks, `AccountKey=`, `Password=`, SAS `sig=`, URL credentials, BitLocker recovery keys, Windows product keys, Azure client secrets, base64/hex-encoded secrets |
| 2 Keyword context | value after (or before) a German/English keyword | `neues PW: X`, `Kennwort lautet X`, `Passwort für den Router: X`, `X ist das neue Passwort`, value on the next line or split over two lines, quoted values, `admin / X`, `Router-Login: admin/X`, `Passwort - X`, **secrets described in words** (“Firmenname rückwärts plus 1987”) |
| 3 Entropy | random-looking tokens | API keys without any keyword |
| 4 Local LLM (optional) | paraphrased secrets | `guardrail.llm_check: true` – local model only |
| Structural | JSON keys | any value under `pass`, `api_key`, `pin`, `client_secret`, `adminPassword`, …; field names are scanned too |

An **allowlist** keeps serial numbers, MAC/IP/IPv6 addresses, hostnames, GUIDs, KB numbers, paths, file
names, versions, times and asset tags. **Fail-closed**: if a scan raises, the whole text is replaced.
Findings store type and position only, never the value. Logs are redacted at record creation.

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

## Command line

```bash
techdoc scenarios                                   # list the 12 scenarios + 30 variants
techdoc run S10 [--adapter ollama] [--json]         # draft only, nothing written
techdoc run --note n.txt --ticket t.json            # your own files
techdoc approve S07 --approver "M. Keller" [--edit] [--yes]
techdoc approve S05 --yes --approver X --answer "outlook profil neu angelegt" --answer "10:15-10:45"
techdoc eval [--adapter ollama] [--only S01,S07] [--no-variants] --out docs/results.md
techdoc scan notiz.txt            # guardrail only (or: echo "PW: x" | techdoc scan -)
techdoc scan-history export.csv --out report.md
techdoc serve                     # mock Dynamics 365 on :8765
techdoc check [--smoke]           # backends available? German smoke test
```

Exit codes: `0` ok · `1` write blocked / leak found · `2` input error.

## Configuration

`config.yaml` (secrets are never stored there). Environment overrides:

| Variable | Purpose |
| --- | --- |
| `TECHDOC_ADAPTER` | `rule_based` \| `ollama` \| `azure` \| `openai_compat` |
| `TECHDOC_OLLAMA_URL`, `TECHDOC_OLLAMA_MODEL` | local model |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT` | Azure OpenAI |
| `OPENAI_COMPAT_BASE_URL`, `OPENAI_COMPAT_API_KEY`, `OPENAI_COMPAT_MODEL` | e.g. vLLM on Proxmox |
| `TECHDOC_DYNAMICS_MODE` (`auto`\|`http`\|`file`), `TECHDOC_DYNAMICS_URL` | write-back target |
| `TECHDOC_OUTBOX`, `TECHDOC_AUDIT_LOG` | output paths |
| `TECHDOC_MOCK_TOKEN` | require a Bearer token at the mock server |
| `TECHDOC_HOME` | project folder (config, data, outbox); set to `/app` in the image |

## Tests

```bash
make test        # 553 tests in ~10 s, no model, deterministic (this is what CI runs)
make test-llm    # pytest -m llm: leak + quality tests against qwen3:8b
```

| File | What it proves |
| --- | --- |
| `test_leakage.py` | 0 leaks for 42 inputs × 3 adapters (rule-based, an *echo* model that copies all input, a *leaky* model that invents secrets) across draft, prompt, payload, outbox, audit log and logs |
| `test_fuzz.py` | 1,200 generated keyword secrets, 300 JSON-field secrets, 300 benign technical-token sets |
| `test_guardrail.py` | every detector, 40 no-false-positive cases, obfuscations, fail-closed, log redaction, layer 4, ReDoS-safe performance |
| `test_grounding.py` | planted fakes caught (incl. the real qwen3 “Toner ersetzt” hallucination), legitimate rephrasings kept |
| `test_injection.py` | S10 and 6 injection styles have no effect, even with a model that obeys them |
| `test_questions.py` | ≤ 3 German questions, expected set for all 12 scenarios, answers resolve them, secrets in answers redacted |
| `test_writeback.py` | secret pasted during editing blocks the write; server rejects dirty payloads; audit holds no content; path traversal; concurrency; idempotency; auth; size limits |
| `test_overredaction.py` | S12 trap and all keep-lists survive |
| `test_adapters.py` | retry → fallback, Ollama/Azure error handling, cloud pre-send block, DSGVO masking |
| `test_edge_cases.py` | one test per bug from the edge-case review: secrets in field names, login forms, row deletion in the UI, edit shapes, section-name mapping, Windows files, unsupported exports, config errors |
| `test_pipeline.py`, `test_schema.py`, `test_cli.py`, `test_app.py`, `test_history_scan.py`, `test_evaluation.py` | edge cases, schemas, CLI, headless UI, Altbestand-Scan, metrics |

## Deployment

The same Docker image runs everywhere; the backend is chosen by environment variables.

```bash
# Mac / Windows: uses the Ollama installed on the host (with GPU)
docker compose up -d                       # UI → http://localhost:8501, mock Dynamics → :8765

# Linux / Proxmox: Ollama in a container as well
TECHDOC_OLLAMA_URL=http://ollama:11434 docker compose --profile local-llm up -d
docker compose exec ollama ollama pull qwen3:8b

docker compose down                        # stop
```

Approved reports land in `outbox/dynamics/` (received by the mock server). If the mock server is
unreachable, the app falls back to `outbox/` directly. The audit log is in `logs/`.

Tested with Docker 29.10 / Compose v5.8 on macOS: both services healthy, S10 drafted by qwen3:8b on the host
and written through the mock server with no secret in `outbox/` or `logs/`, and file fallback with the mock stopped.
The `local-llm` profile (Ollama container) has not been run, since a Mac container has no GPU access.

Azure (Container Apps + Azure OpenAI in an EU region + Key Vault + Entra ID) and Proxmox (VM/LXC with
Ollama or vLLM, GPU passthrough, internal VLAN) are described in [`docs/report.md`](docs/report.md).

## Project structure

```
GIZ2027_Aarush_Mathur_ChIV/
├── README.md                      this file
├── pyproject.toml                 package metadata, `techdoc` entry point, pytest config
├── requirements.txt               pinned minimums (alternative to pyproject)
├── config.yaml                    backend, guardrail, pipeline, Dynamics, paths
├── Makefile                       setup / test / eval / ui / serve shortcuts
├── Dockerfile, docker-compose.yml, .dockerignore
├── .github/workflows/tests.yml    CI: tests + zero-leak evaluation
├── src/techdoc/
│   ├── models.py                  Ticket, Eintrag, Bericht, Finding, DraftResult, …
│   ├── config.py                  config.yaml + env overrides
│   ├── pipeline.py                run_pipeline() → draft, approve() → the only write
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
│   ├── evaluation.py              F1, leak check, results.md
│   ├── cli.py                     `techdoc` command
│   ├── resources/glossary.yaml
│   ├── guardrail/
│   │   ├── normalize.py           layer 0: Unicode / evasion normalisation
│   │   ├── patterns.py            layer 1: known formats
│   │   ├── keywords.py            layer 2: German keyword context
│   │   ├── entropy.py             layer 3: entropy + allowlist
│   │   ├── llm_check.py           layer 4: optional local-model check
│   │   ├── scanner.py             scan_and_redact, scan_obj, assert_clean, fingerprints
│   │   └── log_filter.py          redaction of every log record
│   └── adapters/
│       ├── base.py                adapter interface + errors
│       ├── rule_based.py          deterministic extractor (CI, fallback)
│       ├── ollama.py              local model (default)
│       └── openai_compat.py       Azure OpenAI + any OpenAI-compatible server (vLLM)
├── app/streamlit_app.py           German approval UI
├── scripts/
│   ├── generate_variants.py       builds data/variants + data/inputs_index.yaml
│   └── smoke_ollama.py            Phase 0 model check
├── data/
│   ├── scenarios/S01…S12/         notiz.txt, ticket.json, expected.json (gold), secrets.json (canaries)
│   ├── variants/V01…V30/          adversarial secret variants (generated)
│   ├── inputs_index.yaml          all 42 inputs
│   └── samples/ticket_export.csv  sample old-ticket export for scan-history
├── tests/                         17 test files, 553 tests (+ `-m llm`)
├── docs/
│   ├── report.md                  technical report incl. Azure/Proxmox plan
│   ├── slides.md                  presentation (6 slides)
│   ├── demo_script.md             10-minute live demo
│   ├── results.md / .json         rule-based evaluation
│   ├── results_ollama.md / .json  qwen3:8b evaluation
│   └── altbestand_scan.md         sample history-scan report
├── outbox/                        mock Dynamics work orders (+ history/)
└── logs/                          audit.jsonl (no content)
```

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
- 12 scenarios are a small evaluation set; F1 uses fuzzy matching against hand-written gold reports.
- The Dynamics payload is *modelled after* `msdyn_workorder`; the real Web API, Entra ID auth and option sets
  are the next step.
- The German scenarios should be reviewed by a native-speaking IT technician.

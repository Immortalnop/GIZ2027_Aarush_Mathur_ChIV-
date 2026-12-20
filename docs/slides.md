# TechDoc Agent – slides (7)

---

## 1 · The problem

- Technicians' notes: `drucker 2.OG druckt nicht, treiber deinst. + neu inst., neues PW: Lindner#Empfang2026!`
- Retyping into Dynamics 365: 10–15 min per job, uneven quality
- Passwords, WLAN keys, API keys end up in the CRM → readable by many, kept in backups
- **Goal:** structured German report in seconds, **zero secrets**, a person approves every write

---

## 2 · How it works

```
note + ticket ─► Guardrail ─► Injection quarantine ─► Model (local qwen3:8b)
                    │                                    │
                    │                          Guardrail ─► Grounding ─► ≤ 3 Rückfragen
                    ▼                                                         │
        [GEHEIMNIS:PASSWORT_1]           Technician edits & approves ◄────────┘
                                                   │
                                   Guardrail + fingerprints ─► Dynamics mock + audit
```

- The model never sees a secret · every line has a verbatim source · nothing is written without approval

---

## 3 · The secret guardrail

| Layer | Catches |
| --- | --- |
| Normalise | look-alike letters, zero-width chars, `S o m m e r` |
| Format | AWS, GitHub, JWT, `AccountKey=`, BitLocker, private keys, base64 |
| German keywords | `neues PW:`, `Kennwort lautet`, `X ist das neue Passwort`, next line, “Firmenname rückwärts + 1987” |
| Entropy + allowlist | random keys – but **keeps** serials, MACs, IPs, hostnames |
| Fingerprints | secret pasted back during editing → write blocked |

Plus: automatic “rotate this credential” follow-up tasks · fail-closed · logs redacted

---

## 4 · Results

| | Rule-based | qwen3:8b (local) |
| --- | --- | --- |
| Secrets leaked | **0 / 42** | **0 / 42** |
| Generated attacks (fuzz) | 0 / 1,200 | – |
| Over-redaction (S12 trap) | 0 | 0 |
| Rückfragen as expected | 12 / 12 | 12 / 12 |
| F1, normal scenarios | 0.79 | 0.90 |
| False alarms on 13,478 public tickets | 0 | – |
| **Blind notes by another model, frozen first** | round 1: 11 / 31 leaked → fixed · round 2: **0 / 21** | with layer 4: 3 / 31 · **0 / 21** |

- Honest blind test: we froze notes we had never seen, scored once, published the misses, fixed them as general rules, and measured again on a fresh round
- 99–100 % of 1,527 real vendor default passwords caught after a keyword
- 1,372 automated tests · metamorphic tests · hallucination “Toner ersetzt” caught and pinned · prompt injection (S10) has no effect

---

## 5 · Deployment: Azure or Proxmox – same container

| Azure | Proxmox |
| --- | --- |
| Container Apps + Azure OpenAI (EU region) | VM + Ollama/vLLM, GPU passthrough |
| Key Vault, Entra ID app roles (draft / approve / review) | Vault, SSO proxy, separate VLAN |
| Service Bus queue honours Dynamics 429 + Retry-After | same send queue (SQLite) |
| ≈ €50–150 / month | ≈ €3,000 one-off |

Built and tested behind the mock: roles, send queue (20 approvals at once, throttled: all delivered once, 0 leaks), canary self-test, drift alerts, deletion plan · Supply chain: locked + hashed deps, pip-audit, image scan, SBOM

**Recommendation: hybrid** – local by default, Azure as peak fallback. The model is one switch (Ollama, Azure, Claude, any OpenAI-compatible API); names pseudonymised and every prompt checked at the egress gate before it leaves.
EU AI Act Art. 14 (human approval) · DSGVO Art. 5/25/28

---

## 6 · Beyond the brief

- **Same password at several customers?** Keyed fingerprints (no value stored) warn the technician
- **Secret debt:** every credential seen stays open until rotated; “rotated” but seen again → flagged
- **Canary:** the guardrail tests itself hourly with fresh random secrets; failure blocks drafting (it already found 2 real gaps)
- **Why redacted?** Each placeholder explains itself; “not a secret” proposals decided by a team lead, seeing only a class mask
- **Unbilled work:** minutes on site + “nebenbei / zusätzlich / auf Wunsch” flagged for billing
- Briefing before a visit · drift monitoring · local voice dictation

---

## 7 · Business case & next steps

- 20 technicians × 5 jobs × 8 min saved ≈ **2,800 hours / year**
- Day one: **Altbestand-Scan** finds plaintext secrets in old tickets (5 of 8 in our sample)
- Next: pilot in shadow mode with 3 technicians → blind round with human-written notes → real Dataverse API + Entra ID → native-speaker review of the German
- Compliance pack ready: DSFA, deletion plan, EU AI Act note (not high-risk as designed)
- Thank you – live demo

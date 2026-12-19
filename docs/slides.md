# TechDoc Agent – slides (6)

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
| F1, normal scenarios | 0.79 | 0.85 |
| False alarms on 13,478 public tickets | 0 | – |

- Tested on public data too: 0 false alarms on 13,478 support tickets, 99–100 % of 1,527 real vendor default passwords caught after a keyword
- 602 automated tests in 15 s · hallucination “Toner ersetzt” caught and pinned as a test
- Prompt injection in the ticket (S10) has no effect

---

## 5 · Deployment: Azure or Proxmox – same container

| Azure | Proxmox |
| --- | --- |
| Container Apps + Azure OpenAI (EU region) | VM + Ollama/vLLM, GPU passthrough |
| Key Vault, Entra ID | Vault, SSO proxy, separate VLAN |
| ≈ €50–150 / month | ≈ €3,000 one-off |

**Recommendation: hybrid** – local by default, Azure as peak fallback. Names pseudonymised before any cloud call.
EU AI Act Art. 14 (human approval) · DSGVO Art. 5/25/28

---

## 6 · Business case & next steps

- 20 technicians × 5 jobs × 8 min saved ≈ **2,800 hours / year**
- Day one: **Altbestand-Scan** finds plaintext secrets in old tickets (5 of 8 in our sample)
- Next: pilot in shadow mode with 3 technicians → real Dataverse API → native-speaker review of the German
- Thank you – live demo

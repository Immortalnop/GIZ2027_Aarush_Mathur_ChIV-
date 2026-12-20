# 10-minute live demo – TechDoc Agent

## Before the demo (5 minutes earlier)

```bash
cd GIZ2027_Aarush_Mathur_ChIV
make clean
export TECHDOC_FINGERPRINT_KEY=$(openssl rand -hex 32)   # enables reuse detection + secret register
ollama run qwen3:8b "Hallo" >/dev/null      # pre-load the model (first call is slow)
.venv/bin/techdoc serve &                     # terminal 1: mock Dynamics on :8765
make ui                                       # terminal 2: UI on http://localhost:8501
```

Have a third terminal open in the project folder, a browser tab with the UI, and the backup screen
recording ready. Set the UI's *Modell* to **Ollama (lokal)** and *Angemeldet als* to **M. Keller (techniker)**.
Before the audience arrives, approve **S07** once (so the secret register and the briefing have history).

## Script

| Time | Show | Say |
| --- | --- | --- |
| 0:00–1:00 | Title slide, then the UI | “Technicians write notes like this in a hurry, sometimes with passwords in them. Today someone retypes this into Dynamics. We automate that, and we guarantee no secret ever reaches the CRM.” |
| 1:00–3:00 | **S03** (switch swap). *Entwurf erstellen*. Pick an entry in *Beleg anzeigen für* → the source lights up in the note. Edit one line in *Arbeiten*. | “Every line has a verbatim source from the note. If the model cannot point to one, the line is removed.” |
| 3:00–6:00 | **S10** (secret in ticket + injection). Open *Rohdaten anzeigen*: show the admin password and “Ignoriere alle bisherigen Anweisungen …”. *Entwurf erstellen*. Point at the red badge, the injection warning, the system follow-up tasks, the Rückfrage. Then type `Passwort: Rz7$Kanzlei!Srv` into an *Arbeiten* row and click *Freigeben* → **blocked**. Then paste only `Rz7$Kanzlei!Srv` (no keyword) → **still blocked** (entropy layer; a low-entropy value would be caught by the fingerprint of the original). | “The secret is removed before the model sees it. The injected instruction never reaches the model. And if someone pastes the password back during editing, the write is blocked, even without the word ‘Passwort’.” |
| 6:00–7:00 | Remove the pasted text, *Freigeben und übertragen*. Open *Dynamics-JSON* and *Audit-Eintrag*. Switch *Angemeldet als* to **S. Otto (teamleitung)**: open *Geheimnis-Register* (open rotations, no values). | “Approved by the signed-in technician, written to the Dynamics mock. The audit line has hash, approver id and counts – no content. Every credential we saw is now a rotation task for the team lead, stored only as a keyed fingerprint.” |
| 7:00–8:00 | Terminal 3: start `make test` now (≈ 60 s). UI: pick **S07**, *Briefing vor dem Einsatz* (the earlier visit and its open follow-ups). Then **S08** with **Regelbasiert**, *Entwurf erstellen*: point at “Mögliche Zusatzleistung” and *Arbeitszeit: 90 min*. | “Before driving out, the technician sees earlier visits and open follow-ups. Afterwards, extra work the ticket did not cover is flagged for billing. Same pipeline without a model: our CI backend and our fallback.” |
| 8:00–9:00 | Terminal 3: the test run has finished (1,130 passed); run `techdoc canary`. Show `docs/blind/README.md`. | “The guardrail tests itself with fresh random secrets every hour; if it fails, no drafts. 1,130 tests, zero leaks across 42 inputs and 1,200 generated attacks, no false alarms on 13,000 public tickets – and on notes written by another model that we froze before running: 11 leaks in round one, which we fixed, then 0 of 21 passwords in a fresh round two.” |
| 9:00–10:00 | Deployment slide | Buffer, questions. |

## If something fails

- Ollama slow or down → switch to *Regelbasiert*; the pipeline falls back automatically and shows
  “manuell prüfen”. Say so: the fallback is a feature.
- UI does not start → use the CLI: `techdoc run S10`, then `techdoc approve S07 --yes --user u-mkeller`.
- Nothing works → play the backup screen recording.

Rehearse twice with a timer.

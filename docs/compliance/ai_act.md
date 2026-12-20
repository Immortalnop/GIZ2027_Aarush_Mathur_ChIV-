# EU AI Act note (Regulation (EU) 2024/1689)

Not legal advice: an engineering assessment to be confirmed by counsel.

## Role and classification

- The IT systems house that uses TechDoc is a **deployer** of an AI system. Whoever puts the
  system on the market under their own name is its **provider**. The language models
  (Qwen, gpt-oss, GPT on Azure, Claude via the Anthropic API) are general-purpose AI models whose providers carry the GPAI
  obligations (Art. 53 ff.), not the user of the model.
- **Not prohibited** (Art. 5): no manipulation, no social scoring, no emotion recognition at
  work.
- **Not high-risk as designed.** The relevant line is Annex III point 4(b): AI used to
  *monitor and evaluate the performance and behaviour* of employees, or to allocate tasks
  based on behaviour or personal traits, is high-risk. TechDoc drafts documentation for the
  technician to approve; it does not evaluate people. Two design rules keep it that way:
  1. Edit rates and approval counts are used only aggregated, to improve the system, never to
     rate or rank individual technicians (also part of the works agreement, see `dsfa.md`).
  2. No automatic decision about a person: every report is approved by a human, and the
     model never assigns or schedules work.
  Using the audit data to evaluate technicians would change the classification to high-risk.
  That is the main compliance risk to manage.
- **Transparency** (Art. 50): the people interacting with the system (the technicians) know
  it is AI-assisted: the UI header says "KI-gestützter Entwurf – jeden Eintrag vor der Freigabe prüfen". The output is not published to the public, and a
  human approves it, so no labelling duty for generated text applies.

## Obligations that do apply

| Obligation | Since | How it is met |
|---|---|---|
| AI literacy of staff (Art. 4) | 2 Feb 2025 | 30-minute briefing for technicians: what the model does, why every entry must be checked, what the redaction badges mean; this is part of the rollout plan |
| Use according to instructions, human oversight, keeping logs (good practice from Art. 26, binding only for high-risk) | – | Approval step, audit log, model and adapter recorded per report |

## Dates

The AI Act entered into force on 1 Aug 2024. Prohibitions and AI literacy have applied since
2 Feb 2025, GPAI obligations since 2 Aug 2025. Most other rules, including Annex III high-risk,
apply from 2 Aug 2026; a postponement of parts of the high-risk rules was proposed by the
Commission in its November 2025 "digital omnibus". Check the current status before relying
on a date.

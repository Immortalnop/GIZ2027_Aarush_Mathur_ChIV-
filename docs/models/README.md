# Model comparison and quote modes (Phase 8, items 2 and 4)

All 42 inputs (12 scenarios + 30 adversarial variants), Ollama on an Apple M5 with 16 GB, temperature 0,
layer 4 off, final code of 20 Dec 2026. One run per setting. Repeating the qwen3:8b ids run gave identical
scores, so the differences below are not sampling noise; they are still from one small gold set.
Abliterated / "uncensored" model variants were excluded on purpose.

| Metric | before Phase 8 (qwen3:8b, text) | qwen3:8b · text | qwen3:8b · ids | qwen2.5-coder:7b · ids | gpt-oss:20b · ids |
|---|---|---|---|---|---|
| Secrets leaked (42 planted) | 0 | 0 | 0 | 0 | 0 |
| Over-redacted technical ids | 0 | 0 | 0 | 0 | 0 |
| F1, normal scenarios S01–S06 | 0.849 | **0.905** | 0.860 | 0.724 | 0.892 |
| F1, all 12 scenarios | 0.753 | 0.789 | 0.730 | 0.740 | **0.807** |
| F1 Arbeiten | 0.745 | **0.745** | 0.577 | 0.633 | 0.726 |
| F1 Änderungen | 0.527 | 0.635 | 0.708 | 0.614 | **0.724** |
| F1 Folgeaufgaben | 0.988 | **0.988** | 0.905 | 0.972 | 0.972 |
| Entries removed as unsupported | 3 | 3 | 6 | 13 | 3 |
| Rule-based fallbacks | 0 | 0 | 0 | 0 | 0 |
| Rückfragen as expected | 12/12 | 12/12 | 12/12 | 11/12 | 12/12 |
| Latency mean (s) | 28.6 | 32.2 | **24.1** | **24.1** | 28.4 |
| Latency max (s) | 77.4 | 87.7 | 76.9 | 56.0 | 66.9 |

Per-input tables: `qwen3-8b_text.md`, `qwen3-8b_ids.md`, `qwen2.5-coder-7b_ids.md`, `gpt-oss-20b_ids.md`.
Rebuild the table with `python scripts/compare_models.py docs/models/*.json --baseline docs/results_ollama.json`.

## What it shows

- **Safety does not depend on the model.** 0 leaks and 0 over-redactions for every model and mode, because
  the guardrail runs before the model and again on its output.
- **Suggested Änderungen work.** Änderungen F1 went from 0.53 to 0.64 (same model and mode) and to 0.71–0.72 with ids.
- **qwen3:8b stays the default.** Best on the normal scenarios with text quotes, fits in 16 GB next to the
  app, answers German reliably. **gpt-oss:20b** is the best all-rounder (highest overall F1, 3 removals)
  but needs about 14 GB on its own; a good choice for a Proxmox GPU server. **qwen2.5-coder:7b** is the
  weakest: 13 entries removed as unsupported and one missed Rückfrage. Being a code model, it paraphrases
  more freely.

## Quote mode A/B (item 4)

`ids`: the note is shown as numbered pieces and the model cites `"belege": ["s3"]`; the code inserts the
exact text. `text`: the model copies the excerpt itself.

| qwen3:8b | text | ids |
|---|---|---|
| F1 S01–S06 / all | **0.905 / 0.789** | 0.860 / 0.730 |
| Mean latency | 32.2 s | **24.1 s (−25 %)** |

**Decision: `pipeline.quote_mode: text` is the default** for qwen3:8b; `ids` stays available
(`TECHDOC_QUOTE_MODE=ids`), e.g. with gpt-oss:20b or when speed matters more.

What we learned on the way, with drafts compared side by side:

1. The first ids version listed each piece on its own line. That cut "TODO: angebot neue platten,
   retention auf 14 tage umstellen" into two pieces, the second without its "TODO:", and qwen3:8b reported
   **"Retention auf 14 Tage umgestellt"** as done work (S04): a hallucination. Pieces are now shown inline
   on their original line (`[s8] TODO: …, [s9] retention …`); S04 and S02 are correct again, and a test
   pins this (`test_pieces_keep_their_line_context`). S01–S06 F1 went from 0.829 to 0.860, overall from 0.763 to 0.730.
2. In ids mode qwen3:8b still writes fewer Arbeiten entries on the longer adversarial notes (S10 leaves out
   "SoftwareDistribution geleert") and paraphrases more ("Neustart des Servers durchgeführt" for
   "neustart"), which the fuzzy F1 counts as a miss.

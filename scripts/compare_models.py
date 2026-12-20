"""Model comparison table (Phase 8, items 2 + 4) from `techdoc eval` result files.

    python scripts/compare_models.py docs/models/*.json --baseline docs/results_ollama.json --out docs/models/table.md
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROWS = [
    ("secrets_leaked", "Secrets leaked (42 planted)", "{}"),
    ("overredaction", "Over-redacted technical ids", "{}"),
    ("f1_mean_S01_S06", "F1, normal scenarios S01–S06", "{:.3f}"),
    ("f1_mean_all", "F1, all 12 scenarios", "{:.3f}"),
    ("f1_arbeiten", "F1 Arbeiten", "{:.3f}"),
    ("f1_aenderungen", "F1 Änderungen", "{:.3f}"),
    ("f1_folgeaufgaben", "F1 Folgeaufgaben", "{:.3f}"),
    ("removed_unsupported", "Entries removed as unsupported", "{}"),
    ("fallbacks", "Rule-based fallbacks", "{}"),
    ("questions_match", "Rückfragen as expected", "{}"),
    ("latency_mean_s", "Latency mean (s)", "{:.1f}"),
    ("latency_max_s", "Latency max (s)", "{:.1f}"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--baseline", type=Path, help="earlier run, shown as the first column")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    cols = ([("before Phase 8 (qwen3:8b, quotes as text)", a.baseline)] if a.baseline else []) + \
           [(f.stem.replace("_", " · "), f) for f in a.files]
    data = [(name, json.loads(f.read_text("utf-8"))["summary"]) for name, f in cols]
    md = ["| Metric | " + " | ".join(n for n, _ in data) + " |", "|---" * (len(data) + 1) + "|"]
    for key, label, fmt in ROWS:
        md.append(f"| {label} | " + " | ".join(fmt.format(s[key]) if key in s else "–" for _, s in data) + " |")
    text = "\n".join(md) + "\n"
    print(text)
    if a.out:
        a.out.write_text(text, "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

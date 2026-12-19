"""Phase 0 check: is the local model reachable and does it answer in German JSON?

Usage: python scripts/smoke_ollama.py [model]
"""
from __future__ import annotations

import sys
import time

from techdoc.adapters import OllamaAdapter
from techdoc.config import load_config
from techdoc.extract import SCHEMA


def main() -> int:
    cfg = load_config()["ollama"]
    model = sys.argv[1] if len(sys.argv) > 1 else cfg["model"]
    a = OllamaAdapter(url=cfg["url"], model=model, timeout_s=cfg["timeout_s"])
    if not a.available():
        print(f"FEHLER: Ollama unter {cfg['url']} nicht erreichbar oder Modell {model} fehlt (ollama pull {model})")
        return 1
    t = time.perf_counter()
    out = a.generate_json("Strukturiere die Notiz. Antworte nur mit JSON.",
                          "<notiz>\nFasse zusammen: Drucker repariert, Treiber neu inst.\n</notiz>", SCHEMA)
    print(f"OK ({time.perf_counter() - t:.1f} s): {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

PY ?= .venv/bin/python
TECHDOC ?= .venv/bin/techdoc

.PHONY: setup test test-llm eval eval-llm ui serve variants smoke demo datasets benchmark clean

setup:            ## create venv and install (uses uv if present, else venv+pip)
	@command -v uv >/dev/null && uv venv --python 3.12 .venv && uv pip install --python $(PY) -e ".[dev,azure]" \
	  || (python3 -m venv .venv && $(PY) -m pip install -e ".[dev,azure]")

test:             ## full suite, no model needed (rule-based + fakes)
	$(PY) -m pytest

test-llm:         ## same guarantees against the real local model
	$(PY) -m pytest -m llm

eval:             ## rule-based evaluation -> docs/results.md
	$(TECHDOC) eval --adapter rule_based --out docs/results.md

eval-llm:         ## qwen3:8b evaluation -> docs/results_ollama.md
	$(TECHDOC) eval --adapter ollama --out docs/results_ollama.md

ui:               ## approval UI on http://localhost:8501
	$(PY) -m streamlit run app/streamlit_app.py

serve:            ## mock Dynamics 365 on http://127.0.0.1:8765
	$(TECHDOC) serve

variants:         ## regenerate the adversarial variants + inputs index
	$(PY) scripts/generate_variants.py

smoke:            ## Phase 0 check: Ollama answers in German
	$(PY) scripts/smoke_ollama.py

demo:             ## scan an old-ticket export (Altbestand-Scan)
	$(TECHDOC) scan-history data/samples/ticket_export.csv --out docs/altbestand_scan.md

datasets:         ## download public test data into data/external/ (git-ignored, ~8 MB)
	$(PY) scripts/fetch_datasets.py

benchmark:        ## false alarms + default-password recall on public data -> docs/dataset_benchmark.md
	$(PY) scripts/benchmark_datasets.py

clean:
	rm -rf outbox/*.json outbox/history logs/*.jsonl logs/*.log .pytest_cache .hypothesis

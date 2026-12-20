PY ?= .venv/bin/python
TECHDOC ?= .venv/bin/techdoc

.PHONY: setup test test-llm eval eval-llm ui serve variants smoke demo datasets benchmark load-test lock audit sbom clean

setup:            ## create venv and install (uses uv if present, else venv+pip)
	@command -v uv >/dev/null && uv sync --locked --extra dev --extra azure --extra claude \
	  || (python3 -m venv .venv && $(PY) -m pip install -e ".[dev,azure,claude]")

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

load-test:        ## 20 notes approved at once against a throttled mock (429 + Retry-After)
	$(PY) scripts/load_test.py --n 20 --limit 5/1 --out docs/load_test.md

lock:             ## after changing dependencies: update uv.lock and the hashed requirements.lock
	uv lock && uv export --frozen --no-emit-project --format requirements-txt -o requirements.lock

audit:            ## known vulnerabilities in all locked dependencies (pip-audit)
	uv export --frozen --all-extras --no-emit-project --format requirements-txt -o /tmp/techdoc-all.lock
	uvx pip-audit -r /tmp/techdoc-all.lock --require-hashes --disable-pip

sbom:             ## CycloneDX SBOM of the Python dependencies -> sbom-python.cdx.json
	uvx --from cyclonedx-bom cyclonedx-py requirements requirements.lock --output-format JSON -o sbom-python.cdx.json

clean:
	rm -rf outbox/*.json outbox/history logs/*.jsonl logs/*.log logs/queue.sqlite3* .pytest_cache .hypothesis

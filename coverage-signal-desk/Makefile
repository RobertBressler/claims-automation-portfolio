PY ?= python3

.PHONY: test demo data serve
test:            ## run the full test suite
	$(PY) -m pytest -q

demo:            ## run the end-to-end demo on synthetic data
	$(PY) -m coverage_desk demo

data:            ## regenerate the synthetic data set (deterministic)
	$(PY) scripts/generate_synthetic.py

serve:           ## local API for the orchestrator (needs COVERAGE_DESK_API_TOKEN)
	$(PY) -m coverage_desk serve --db desk.sqlite3 --crm crm.jsonl

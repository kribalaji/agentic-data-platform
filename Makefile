.PHONY: setup data dbt build test eval eval-live api lint clean

DB ?= warehouse/larkspur.duckdb

setup:            ## install with uv (Python 3.11+)
	uv sync --extra dbt --extra dev

data:             ## generate fictional retail data with known injected faults
	uv run python data_gen/generate.py --db $(DB) --inject-faults

dbt:              ## build and test the lakehouse
	cd warehouse && uv run dbt build --profiles-dir .

build: data dbt

test:
	uv run pytest -q

eval:             ## offline execution-accuracy eval (no API key needed)
	uv run python evals/run.py --mode replay

eval-live:        ## evaluate the configured LLM (needs ANTHROPIC_API_KEY or GEMINI_API_KEY)
	uv run python evals/run.py --mode live --min-accuracy 0.8

api:
	uv run uvicorn adp.api:app --reload --port 8000

lint:
	uv run ruff check src tests evals data_gen

clean:
	rm -rf warehouse/target warehouse/logs $(DB) evals/last_report.json

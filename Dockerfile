FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN uv pip install --system ".[dbt]"
COPY . .
RUN python data_gen/generate.py --db warehouse/larkspur.duckdb --inject-faults \
 && cd warehouse && dbt build --profiles-dir . \
 && useradd -m adp && chown -R adp /app
USER adp
ENV ADP_ROOT=/app ADP_DUCKDB_PATH=/app/warehouse/larkspur.duckdb
EXPOSE 8000
CMD ["uvicorn", "adp.api:app", "--host", "0.0.0.0", "--port", "8000"]

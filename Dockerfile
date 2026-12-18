FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project --no-dev
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl libgomp1 \
    && rm -rf /var/lib/apt/lists/* && useradd -m forge
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY --chown=forge src ./src
COPY --chown=forge configs ./configs
COPY --chown=forge dashboard ./dashboard
COPY --chown=forge docs/evidence ./docs/evidence
COPY --chown=forge .streamlit ./.streamlit
RUN mkdir -p data artifacts && chown forge data artifacts
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 OMP_NUM_THREADS=1
USER forge
ENTRYPOINT ["forge"]
CMD ["--help"]

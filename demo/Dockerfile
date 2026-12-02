# Build from the repo root:  docker build -f demo/Dockerfile -t ca-sales-tax-demo .
FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_DEV=1
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev --group demo
COPY demo ./demo
RUN useradd --create-home app
USER app
EXPOSE 8080
CMD ["/app/.venv/bin/uvicorn", "demo.app:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]

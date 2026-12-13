FROM python:3.13-slim

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml README.md ./
RUN uv sync --no-dev --no-install-project

RUN uv run playwright install --with-deps chromium

COPY src ./src
COPY AGENTS.md ./
RUN uv sync --no-dev

CMD ["uv", "run", "ga6-agent"]

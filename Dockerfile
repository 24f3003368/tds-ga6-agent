FROM python:3.13-slim

WORKDIR /app

# Playwright's bundled Node driver requires libatomic1 before `playwright install` can run.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

COPY pyproject.toml README.md ./
RUN uv sync --no-dev --no-install-project

RUN uv run playwright install --with-deps chromium

COPY src ./src
COPY AGENTS.md ./
RUN uv sync --no-dev

CMD ["uv", "run", "ga6-agent"]

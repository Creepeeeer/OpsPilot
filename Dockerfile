FROM public.ecr.aws/docker/library/node:24.11.1-bookworm-slim AS ui
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS deps
WORKDIR /opt/opspilot/backend
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache

FROM python:3.12-slim
WORKDIR /opt/opspilot/backend
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=deps /opt/opspilot/backend/.venv .venv
COPY --from=ui /build/dist ../frontend/dist
COPY examples/queue-runbook.md ../examples/
COPY backend/app/ app/
COPY backend/evals/ evals/
COPY docker/demo.py ./
USER 10001:10001
CMD [".venv/bin/python", "demo.py"]

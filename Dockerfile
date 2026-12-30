# On networks that inspect HTTPS, pass the root certificate: --secret id=extra_ca,src=<file.pem>
FROM --platform=$BUILDPLATFORM node:24-slim AS frontend
RUN --mount=type=secret,id=extra_ca NODE_EXTRA_CA_CERTS=/run/secrets/extra_ca npm install -g pnpm@11.22.0
WORKDIR /srv/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml* ./
RUN --mount=type=secret,id=extra_ca NODE_EXTRA_CA_CERTS=/run/secrets/extra_ca pnpm install --frozen-lockfile
COPY frontend ./
RUN pnpm vite build

# esbuild and Tailwind ship native binaries, so this stage has to run on the target platform.
FROM node:24-slim AS builder
RUN --mount=type=secret,id=extra_ca NODE_EXTRA_CA_CERTS=/run/secrets/extra_ca npm install -g pnpm@11.22.0
WORKDIR /srv/builder
COPY builder/package.json builder/pnpm-lock.yaml builder/pnpm-workspace.yaml ./
RUN --mount=type=secret,id=extra_ca NODE_EXTRA_CA_CERTS=/run/secrets/extra_ca pnpm install --frozen-lockfile --prod
COPY builder/*.mjs ./

FROM python:3.13-slim AS backend
RUN pip install --no-cache-dir uv
WORKDIR /srv/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --compile-bytecode --python-preference only-system

FROM python:3.13-slim
RUN useradd --system --create-home --uid 1000 atoms
COPY --from=builder /usr/local/bin/node /usr/local/bin/node
COPY --from=builder /srv/builder /srv/builder
COPY --from=backend /srv/backend/.venv /srv/backend/.venv
COPY --from=frontend /srv/frontend/dist /srv/frontend/dist
COPY examples /srv/examples
COPY backend/app /srv/backend/app
ENV PATH=/srv/backend/.venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /srv/backend
USER atoms
EXPOSE 8000
# One worker only: runs live in this process.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--timeout-graceful-shutdown", "5"]

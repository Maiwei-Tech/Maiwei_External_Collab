FROM node:24-bookworm-slim AS frontend
WORKDIR /ui
RUN npm install --global pnpm@10
COPY pure-admin-thin/package.json pure-admin-thin/pnpm-lock.yaml pure-admin-thin/pnpm-workspace.yaml ./
RUN HUSKY=0 pnpm install --frozen-lockfile
COPY pure-admin-thin/ ./
COPY docs/ /docs/
COPY backend/ /backend/
RUN pnpm build

FROM python:3.12-slim-bookworm AS backend
WORKDIR /app
COPY requirements.txt ./
COPY requirements-linux-py312.lock ./
RUN --mount=type=cache,target=/root/.cache/pip python -m pip install --disable-pip-version-check -r requirements.txt -c requirements-linux-py312.lock
COPY backend/ ./backend/
COPY sandbox/ ./sandbox/
COPY --from=frontend /ui/dist/ ./pure-admin-thin/dist/
ENV PYTHONPATH=/app/sandbox:/app/backend PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Asia/Shanghai
WORKDIR /app/backend
CMD ["uvicorn", "local_app:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]

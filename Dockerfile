FROM node:22-alpine AS web

WORKDIR /web

COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY web ./
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    tzdata \
 && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY readme.md ./

COPY app ./app
COPY infra ./infra
COPY monitor ./monitor
COPY job.py ./job.py
COPY --from=web /web/dist ./web/dist

RUN pip install --no-cache-dir .

EXPOSE 5000

CMD ["python", "-m", "app.server"]
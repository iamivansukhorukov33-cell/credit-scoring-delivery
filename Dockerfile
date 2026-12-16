# syntax=docker/dockerfile:1
FROM python:3.12-slim AS builder
WORKDIR /build
COPY requirements-api.txt .
RUN pip wheel --no-cache-dir --wheel-dir /wheels -r requirements-api.txt

# DVC включён в отдельный этап: сборка с --target dvc-model и DVC remote.
FROM python:3.12-slim AS dvc-model
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir 'dvc[s3]==3.64.0'
WORKDIR /artifacts
COPY .dvc .dvc
COPY models.dvc .
ARG DVC_REMOTE
RUN test -n "$DVC_REMOTE" && dvc remote add -d artifacts "$DVC_REMOTE" && dvc remote modify artifacts endpointurl https://storage.yandexcloud.net
RUN --mount=type=secret,id=aws_credentials,target=/root/.aws/credentials dvc pull models.dvc

# Обычная сборка полностью автономна: проверенные модели входят в контекст.
FROM python:3.12-slim AS runtime
WORKDIR /app
COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir /wheels/* && rm -rf /wheels && useradd --uid 10001 --create-home scoring
COPY app ./app
ARG MODEL_SOURCE=models/v1
COPY ${MODEL_SOURCE} ./models/v1
USER 10001
ENV MODEL_DIR=/app/models/v1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
EXPOSE 8000
HEALTHCHECK --interval=30s --start-period=20s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready')"
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]

# Для remote-сборки: --target runtime-dvc; ключи доступны только через BuildKit secret.
FROM runtime AS runtime-dvc
COPY --from=dvc-model --chown=10001:10001 /artifacts/models/v1 ./models/v1

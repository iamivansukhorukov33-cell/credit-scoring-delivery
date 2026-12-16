"""API с ONNX, метриками, проверкой схемы и журналом без данных клиентов."""

import hmac  # Безопасное сравнение ключа.
import json  # Структурированные журналы.
import logging  # Запись событий в stdout.
import os  # Конфигурация контейнера.
import time  # Измерение задержек.
from contextlib import asynccontextmanager  # Жизненный цикл API.
from pathlib import Path  # Пути моделей.
from typing import Annotated, Literal  # Типы входа.
import numpy as np  # Формирование матрицы.
import onnxruntime as ort  # Инференс ONNX.
from fastapi import FastAPI, Header, HTTPException, Response  # HTTP-интерфейс.
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    create_model,
    model_validator,
)  # Строгая валидация.
from prometheus_client import (
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    CONTENT_TYPE_LATEST,
)  # Метрики сервиса.
from app.common import ROOT, FEATURES  # Общая схема.

logger = logging.getLogger("scoring")  # Журнал без персональных признаков.
logging.basicConfig(level=logging.INFO, format="%(message)s")  # Чистый JSON в stdout.
REQUESTS = Counter(
    "scoring_requests_total", "HTTP requests", ["path", "status"]
)  # Счётчик запросов.
LATENCY = Histogram(
    "scoring_latency_seconds", "Prediction latency", ["version"]
)  # Время инференса.
PREDICTIONS = Counter(
    "scoring_predictions_total", "Predicted classes", ["version", "predicted_class"]
)  # Распределение прогнозов.
DRIFT = Gauge(
    "scoring_data_drift", "Last labelled batch data drift"
)  # Последний результат мониторинга.
PERFORMANCE = Gauge(
    "scoring_performance_alert", "Observed labelled AUC regression"
)  # Снижение качества.
UPDATED = Gauge(
    "scoring_monitor_timestamp_seconds", "Monitoring update timestamp"
)  # Свежесть мониторинга.


class FeatureBase(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False
    )  # Отклоняем лишние поля, NaN, infinity.

    @model_validator(mode="after")
    def validate_ranges(self):
        if (
            not 18 <= self.AGE <= 100 or self.LIMIT_BAL < 0
        ):  # Проверяем возраст и лимит.
            raise ValueError("AGE must be 18..100 and LIMIT_BAL >= 0")
        if (
            self.SEX not in [1, 2]
            or self.EDUCATION not in [1, 2, 3, 4]
            or self.MARRIAGE not in [1, 2, 3]
        ):  # Коды очищенного набора.
            raise ValueError("Invalid demographic category")
        if any(
            not -2 <= getattr(self, key) <= 8
            for key in FEATURES
            if key.startswith("PAY_") and not key.startswith("PAY_AMT")
        ):  # Коды просрочек.
            raise ValueError("Invalid payment status")
        if any(
            getattr(self, key) < 0 for key in FEATURES if key.startswith("PAY_AMT")
        ):  # Платежи неотрицательны.
            raise ValueError("Payment amounts must be nonnegative")
        return self  # Возвращаем проверенную запись.


Client = create_model(
    "Client", __base__=FeatureBase, **{key: (float, ...) for key in FEATURES}
)  # Обязательные 23 признака.


class PredictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # Запрещаем неизвестные поля запроса.
    clients: Annotated[
        list[Client], Field(min_length=1, max_length=256)
    ]  # Ограничиваем размер пакета.
    version: Literal["int8", "fp32", "challenger"] = (
        "int8"  # A/B: две архитектуры; INT8 — оптимизация основной.
    )


@asynccontextmanager
async def lifespan(app):
    options = ort.SessionOptions()  # Настройки CPU.
    options.intra_op_num_threads = int(
        os.getenv("ORT_THREADS", "1")
    )  # Число потоков через ConfigMap.
    folder = Path(os.getenv("MODEL_DIR", str(ROOT / "models/v1")))  # Версия модели.
    app.state.sessions = {
        key: ort.InferenceSession(
            str(folder / name), options, providers=["CPUExecutionProvider"]
        )
        for key, name in {
            "int8": "network.int8.onnx",
            "fp32": "network.onnx",
            "challenger": "challenger.onnx",
        }.items()
    }  # Загрузка перед готовностью.
    app.state.metadata = json.loads(
        (folder / "metadata.json").read_text()
    )  # Метаданные выбранной версии.
    yield  # Сервис готов.
    app.state.sessions.clear()  # Освобождаем модель.


app = FastAPI(
    title="Credit scoring deployment", lifespan=lifespan
)  # OpenAPI-документация.


@app.middleware("http")
async def observe(request, call_next):
    response = await call_next(request)  # Выполняем обработку.
    path = (
        request.url.path
        if request.url.path in {"/predict", "/health", "/ready", "/metrics", "/model"}
        else "other"
    )  # Ограничиваем кардинальность.
    REQUESTS.labels(
        path, str(response.status_code)
    ).inc()  # Считаем и ошибки валидации.
    logger.info(
        json.dumps(
            {"event": "http_request", "path": path, "status": response.status_code}
        )
    )  # Клиентские признаки и ключ не логируем.
    return response  # Отдаём HTTP-ответ.


@app.get("/health")
def health():
    return {"status": "alive"}  # Проверка процесса.


@app.get("/ready")
def ready():
    if not getattr(app.state, "sessions", None):  # Проверяем доступность моделей.
        raise HTTPException(503, "Models unavailable")
    return {"status": "ready"}  # Можно направлять трафик.


@app.get("/model")
def model_info():
    return {
        "release": os.getenv("MODEL_VERSION", "v1"),
        "features": FEATURES,
        "architecture": app.state.metadata["architecture"],
    }  # Контракт версии.


@app.post("/predict")
def predict(payload: PredictRequest, x_api_key: str | None = Header(default=None)):
    expected = os.getenv(
        "API_KEY", "local-demo-key"
    )  # В облаке ключ поступает из Secret.
    if not expected or not hmac.compare_digest(
        x_api_key or "", expected
    ):  # Аутентификация запроса.
        raise HTTPException(401, "Invalid API key")
    with np.errstate(over="ignore"):  # Переполнение обрабатываем явным ответом 422.
        x = np.asarray(
            [[getattr(client, key) for key in FEATURES] for client in payload.clients],
            dtype=np.float32,
        )  # Строго фиксированный порядок.
    if not np.isfinite(x).all():  # Проверяем переполнение после float32-конвертации.
        raise HTTPException(422, "Values exceed float32 range")
    engine = app.state.sessions[payload.version]  # Выбранный A/B-вариант.
    start = time.perf_counter()  # Начало инференса.
    probability = engine.run(None, {engine.get_inputs()[0].name: x})[1][
        :, 1
    ]  # Вероятности дефолта.
    LATENCY.labels(payload.version).observe(
        time.perf_counter() - start
    )  # Измеренная задержка.
    results = [
        {"probability": float(p), "prediction": int(p >= 0.5)} for p in probability
    ]  # Решение по фиксированному порогу.
    for result in results:  # Обновляем агрегаты классов.
        PREDICTIONS.labels(
            payload.version, str(result["prediction"])
        ).inc()  # Без идентификаторов клиентов.
    return {
        "release": os.getenv("MODEL_VERSION", "v1"),
        "variant": payload.version,
        "results": results,
    }  # Ответ с версией.


@app.get("/metrics")
def metrics():
    path = Path(
        os.getenv("DRIFT_REPORT", str(ROOT / "reports/drift-summary.json"))
    )  # Последний пакет мониторинга.
    try:
        summary = json.loads(path.read_text())
        DRIFT.set(int(summary["data_drift"]))
        PERFORMANCE.set(int(summary["performance_alert"]))
        UPDATED.set(float(summary["timestamp"]))
    except FileNotFoundError:
        UPDATED.set(0)
    except (OSError, ValueError, KeyError, TypeError):
        UPDATED.set(0)
        logger.warning("Drift report unavailable or invalid")
    return Response(
        generate_latest(), media_type=CONTENT_TYPE_LATEST
    )  # Формат Prometheus.

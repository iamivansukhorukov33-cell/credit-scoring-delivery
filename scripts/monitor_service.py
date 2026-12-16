"""Отдельный экспортёр дрейфа: один процесс с периодической проверкой пакетов."""

import os
import threading
import time
import logging
from pathlib import Path
from fastapi import FastAPI, Response
from prometheus_client import Gauge, generate_latest, CONTENT_TYPE_LATEST
from app.common import ROOT
from scripts.drift import check

app = FastAPI(title="Batch drift exporter")  # Внутренний сервис мониторинга.
DRIFT = Gauge("scoring_batch_data_drift", "Batch drift signal")  # Изменение признаков.
PERF = Gauge(
    "scoring_batch_performance_alert", "Labelled quality regression"
)  # Снижение AUC.
STAMP = Gauge(
    "scoring_batch_monitor_timestamp_seconds", "Last successful monitor"
)  # Контроль свежести.
FAILURES = Gauge(
    "scoring_batch_monitor_failed", "Most recent run failed"
)  # Ошибки мониторинга.


def run():
    while True:  # Работает отдельно от API, не блокирует инференс.
        try:
            result = check(
                Path(os.getenv("REFERENCE_DATA", str(ROOT / "data/reference.csv"))),
                Path(os.getenv("CURRENT_DATA", str(ROOT / "data/current.csv"))),
                Path(os.getenv("REPORT_DIR", "/tmp/reports")),
                Path(os.getenv("MODEL_DIR", str(ROOT / "models/v1"))),
            )  # Новые файлы могут поступать через PVC.
            DRIFT.set(result["data_drift"])
            PERF.set(result["performance_alert"])
            STAMP.set(result["timestamp"])
            FAILURES.set(0)
        except Exception:
            logging.exception(
                "Batch monitoring failed"
            )  # Ошибка видна и в логах, и в метриках.
            FAILURES.set(1)
        time.sleep(
            int(os.getenv("MONITOR_INTERVAL", "3600"))
        )  # Периодическое обновление.


@app.on_event("startup")
def start():
    threading.Thread(
        target=run, daemon=True
    ).start()  # Один поток на единственную реплику экспортёра.


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/health")
def health():
    return {"status": "alive"}

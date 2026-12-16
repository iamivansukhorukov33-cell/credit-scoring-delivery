"""Измерить реальную HTTP-нагрузку на локальный или облачный API."""

import concurrent.futures
import os
import time
import httpx
import numpy as np
import pandas as pd
from app.common import ROOT, FEATURES, write_json


def main():
    records = (
        pd.read_csv(ROOT / "data/test.csv")[FEATURES].head(300).to_dict("records")
    )  # Реальные клиенты.
    url = os.getenv("SCORING_URL", "http://127.0.0.1:8000")  # Целевой инстанс.

    def request(row):
        started = time.perf_counter()  # Включаем очередь соединения в задержку.
        response = client.post(
            "/predict",
            json={"clients": [row]},
            headers={"X-API-Key": os.environ["API_KEY"]},
        )  # Реальный запрос.
        response.raise_for_status()  # Ошибку не прячем в среднем.
        assert len(response.json()["results"]) == 1  # Проверяем полезный ответ.
        return (time.perf_counter() - started) * 1000  # Миллисекунды.

    with httpx.Client(
        base_url=url, timeout=30
    ) as client:  # Пул соединений безопасен для потоков.
        started = time.perf_counter()  # Общая длительность.
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=8
        ) as pool:  # Восемь параллельных запросов.
            latencies = list(pool.map(request, records))  # 300 успешных ответов.
        elapsed = time.perf_counter() - started  # Время всего окна.
    write_json(
        ROOT / "reports/http-load.json",
        {
            "requests": len(records),
            "concurrency": 8,
            "errors": 0,
            "seconds": elapsed,
            "requests_per_second": len(records) / elapsed,
            "p50_ms": float(np.median(latencies)),
            "p95_ms": float(np.quantile(latencies, 0.95)),
            "scope": "HTTP on one local host; not a cloud capacity test",
        },
    )  # Проверяемый отчёт.


if __name__ == "__main__":
    main()  # Команда нагрузки.

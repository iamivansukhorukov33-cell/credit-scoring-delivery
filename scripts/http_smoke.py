"""Реальный HTTP-запрос и сравнение ответа с локальным ONNX."""

import json
import os
import httpx
import numpy as np
import pandas as pd
from app.common import ROOT, FEATURES, matrix, write_json
from scripts.train import session, probabilities


def main():
    url = os.getenv("SCORING_URL", "http://127.0.0.1:8000")  # Адрес сервиса.
    data = pd.read_csv(ROOT / "data/test.csv").head(10)  # Десять разных клиентов.
    body = {
        "clients": data[FEATURES].to_dict("records"),
        "version": "int8",
    }  # Фиксированный вариант.
    with httpx.Client(base_url=url, timeout=20) as client:  # Настоящий HTTP.
        client.get("/ready").raise_for_status()  # Модель загружена.
        response = client.post(
            "/predict", json=body, headers={"X-API-Key": os.environ["API_KEY"]}
        )  # Ключ из окружения.
        response.raise_for_status()  # Ошибка останавливает доставку.
        result = response.json()  # Десериализация.
        expected = probabilities(
            session(ROOT / "models/v1/network.int8.onnx"), matrix(data)
        )  # Эталон из этой сборки.
        np.testing.assert_allclose(
            [x["probability"] for x in result["results"]], expected, atol=1e-6
        )  # Проверка версии и чисел.
        assert (
            client.post("/predict", json=body).status_code == 401
        )  # Проверяем защиту.
        client.get("/metrics").raise_for_status()  # Экспорт метрик работает.
    write_json(
        ROOT / "reports/http-smoke.json",
        {
            "clients": len(data),
            "onnx_matches": True,
            "authentication_checked": True,
            "response": result,
        },
    )  # Доказательство проверки.
    print(json.dumps(result, indent=2))  # Показать на защите.


if __name__ == "__main__":
    main()  # Выполнение команды.

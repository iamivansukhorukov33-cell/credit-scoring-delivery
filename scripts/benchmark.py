"""Сравнение CPU-профилей; GPU-результаты не имитируются."""

import concurrent.futures  # Параллельные запросы.
import platform  # Окружение замеров.
import time  # Длительности.
import joblib  # Исходная нейросеть.
import numpy as np  # Квантили задержек.
import pandas as pd  # Тестовые данные.
from app.common import ROOT, matrix, write_json  # Общие функции.
from scripts.train import session, probabilities  # ONNX-выполнение.


def main():
    x = matrix(pd.read_csv(ROOT / "data/test.csv"))  # Реальные тестовые клиенты.
    model = joblib.load(ROOT / "models/v1/network.joblib")  # Исходная нейросеть.
    rows = []  # Таблица замеров.
    for name in ["sklearn", "fp32", "int8"]:  # Сравниваем форматы.
        for threads in [1] if name == "sklearn" else [1, 2]:  # Два CPU-профиля ONNX.
            engine = (
                None
                if name == "sklearn"
                else session(
                    ROOT
                    / "models/v1"
                    / ("network.onnx" if name == "fp32" else "network.int8.onnx"),
                    threads,
                )
            )  # Инициализация вне замера.
            for batch in [1, 32, 256]:  # Несколько размеров пакета.
                sample = x[:batch]  # Фиксированная нагрузка.

                def predict():
                    return (
                        model.predict_proba(sample)
                        if engine is None
                        else probabilities(engine, sample)
                    )  # Одинаковые признаки.

                for _ in range(20):  # Прогрев выполнения.
                    predict()  # Не учитываем в статистике.
                for concurrency in [1, 4]:  # Последовательная и параллельная нагрузка.

                    def measured(_):
                        start = time.perf_counter()  # Начало запроса.
                        predict()  # Инференс.
                        return (time.perf_counter() - start) * 1000  # Миллисекунды.

                    start = time.perf_counter()  # Начало общего окна.
                    with concurrent.futures.ThreadPoolExecutor(
                        max_workers=concurrency
                    ) as pool:  # Пул запросов.
                        elapsed = list(
                            pool.map(measured, range(200))
                        )  # 200 завершённых запросов.
                    total = time.perf_counter() - start  # Полное время с планированием.
                    rows.append(
                        {
                            "format": name,
                            "threads": threads,
                            "batch": batch,
                            "concurrency": concurrency,
                            "p50_ms": float(np.median(elapsed)),
                            "p95_ms": float(np.quantile(elapsed, 0.95)),
                            "clients_per_second": 200 * batch / total,
                        }
                    )  # Наблюдаемые результаты.
    write_json(
        ROOT / "reports/benchmark.json",
        {
            "host": platform.platform(),
            "processor": platform.machine(),
            "gpu_tested": False,
            "results": rows,
        },
    )  # Никаких вымышленных GPU-замеров.
    pd.DataFrame(rows).to_csv(
        ROOT / "reports/benchmark.csv", index=False
    )  # Таблица для отчёта.


if __name__ == "__main__":
    main()  # Запуск сравнения.

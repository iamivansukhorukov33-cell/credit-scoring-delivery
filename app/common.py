"""Общие правила подготовки входных данных."""

import json  # Чтение метаданных.
from pathlib import Path  # Работа с путями.
import numpy as np  # Числовые массивы.

ROOT = Path(__file__).resolve().parents[1]  # Корень проекта.
FEATURES = [
    "LIMIT_BAL",
    "SEX",
    "EDUCATION",
    "MARRIAGE",
    "AGE",
    "PAY_0",
    *[f"PAY_{i}" for i in range(2, 7)],
    *[f"BILL_AMT{i}" for i in range(1, 7)],
    *[f"PAY_AMT{i}" for i in range(1, 7)],
]  # Порядок 23 признаков.
TARGET = "default"  # Целевой класс.


def matrix(frame):
    values = frame[FEATURES].to_numpy(dtype=np.float32)  # Исключаем ID и целевой класс.
    if not np.isfinite(values).all():  # Запрещаем пропуски и бесконечность.
        raise ValueError("Input contains NaN or infinity")
    return values  # Возвращаем матрицу в порядке схемы.


def write_json(path, value):
    path = Path(path)  # Приводим к пути.
    path.parent.mkdir(parents=True, exist_ok=True)  # Создаём каталог.
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8"
    )  # Записываем отчёт.

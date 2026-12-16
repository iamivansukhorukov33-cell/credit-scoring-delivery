"""Evidently: дрейф признаков и контроль качества при наличии новых меток."""

import argparse  # Пути текущего пакета.
import json  # Машиночитаемый сигнал.
import time  # Метка свежести.
from pathlib import Path  # Пути отчётов.
import numpy as np  # Распределения.
import pandas as pd  # Пакеты клиентов.
from evidently import Report  # Современный API Evidently 0.7.
from evidently.presets import DataDriftPreset  # Отчёт дрейфа признаков.
from sklearn.metrics import roc_auc_score  # Контроль качества с метками.
from app.common import ROOT, FEATURES, TARGET, matrix, write_json  # Схема данных.
from scripts.train import session, probabilities  # Предсказания ONNX.


def psi(reference, current):
    bounds = np.unique(
        np.quantile(reference, np.linspace(0, 1, 11))
    )  # Границы по эталонной выборке.
    bounds = np.r_[-np.inf, bounds[1:-1], np.inf]  # Учитываем выход за диапазон.
    if len(bounds) == 2:  # Постоянный признак тоже может сместиться.
        value = reference[0]  # Единственное эталонное значение.
        bounds = [
            -np.inf,
            value - 1e-6,
            value + 1e-6,
            np.inf,
        ]  # Отдельные интервалы вокруг константы.
    a = np.maximum(
        np.histogram(reference, bins=bounds)[0] / len(reference), 1e-6
    )  # Эталонные доли.
    b = np.maximum(
        np.histogram(current, bins=bounds)[0] / len(current), 1e-6
    )  # Текущие доли.
    return float(np.sum((b - a) * np.log(b / a)))  # Индекс стабильности.


def check(reference_path, current_path, out, model_dir):
    reference = pd.read_csv(reference_path)  # Эталон с отложенными метками.
    current = pd.read_csv(current_path)  # Текущий пакет с метками при наличии.
    if (
        len(reference) < 200 or len(current) < 200
    ):  # Защищаемся от бессмысленных малых пакетов.
        raise ValueError("At least 200 observations per batch required")
    matrix(reference)  # Проверка конечности и схемы.
    matrix(current)  # Проверка текущего пакета.
    out.mkdir(parents=True, exist_ok=True)  # Каталог отчётов.
    snapshot = Report([DataDriftPreset()]).run(
        current_data=current[FEATURES], reference_data=reference[FEATURES]
    )  # Фактический Evidently-отчёт.
    snapshot.save_html(str(out / "evidently-drift.html"))  # Визуальный отчёт.
    (out / "evidently-drift.json").write_text(snapshot.json())  # Все метрики Evidently.
    values = {
        name: psi(reference[name], current[name]) for name in FEATURES
    }  # Объяснимый сигнал для оркестратора.
    shifted_share = sum(v >= 0.2 for v in values.values()) / len(
        FEATURES
    )  # Доля изменившихся признаков.
    result = {
        "timestamp": time.time(),
        "rows_reference": len(reference),
        "rows_current": len(current),
        "psi": values,
        "drifted_share": shifted_share,
        "data_drift": shifted_share >= 0.2,
        "performance_alert": False,
        "labels_available": TARGET in current and TARGET in reference,
        "concept_drift_proven": False,
    }  # Дрейф признаков не доказывает смену связи X→Y.
    if result["labels_available"]:  # Качество оцениваем только с фактическим исходом.
        if (
            reference[TARGET].nunique() != 2 or current[TARGET].nunique() != 2
        ):  # AUC требует оба класса.
            raise ValueError("Labelled batches must contain both classes")
        engine = session(model_dir / "network.int8.onnx")  # Та же модель, что у API.
        base_auc = float(
            roc_auc_score(reference[TARGET], probabilities(engine, matrix(reference)))
        )  # Эталонное качество.
        now_auc = float(
            roc_auc_score(current[TARGET], probabilities(engine, matrix(current)))
        )  # Текущее качество.
        result.update(
            reference_auc=base_auc,
            current_auc=now_auc,
            performance_alert=now_auc < base_auc - 0.05,
        )  # Сигнал деградации, не доказательство причины.
    result["retrain_required"] = (
        result["data_drift"] or result["performance_alert"]
    )  # Условие переобучения.
    temporary = out / "drift-summary.tmp"  # Не оставляем читателю половину JSON.
    write_json(temporary, result)  # Записываем новый сигнал.
    temporary.replace(out / "drift-summary.json")  # Атомарная замена.
    print(json.dumps(result, indent=2))  # Вывод для оркестратора.
    return result  # Сигнал для Airflow.


if __name__ == "__main__":
    parser = argparse.ArgumentParser()  # Параметры запуска.
    parser.add_argument(
        "--reference", type=Path, default=ROOT / "data/reference.csv"
    )  # Отложенный эталон.
    parser.add_argument(
        "--current", type=Path, default=ROOT / "data/current.csv"
    )  # Новый пакет.
    parser.add_argument(
        "--out", type=Path, default=ROOT / "reports"
    )  # Общий том с API.
    parser.add_argument(
        "--model-dir", type=Path, default=ROOT / "models/v1"
    )  # Версия ONNX.
    args = parser.parse_args()  # Читаем аргументы.
    check(args.reference, args.current, args.out, args.model_dir)  # Выполняем проверку.

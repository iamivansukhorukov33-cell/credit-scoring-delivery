"""Обучить нейросеть, экспортировать ONNX и проверить INT8-квантизацию."""

import argparse  # Параметры команды.
import hashlib  # Контрольные суммы.
import json  # Метаданные.
import platform  # Сведения о процессоре.
import time  # Измерение длительности.
from pathlib import Path  # Пути к данным.
import joblib  # Сохранение исходной нейросети.
import numpy as np  # Массивы.
import onnx  # Проверка формата модели.
import onnxruntime as ort  # Выполнение ONNX на CPU.
import pandas as pd  # Табличные данные.
from onnxruntime.quantization import QuantType, quantize_dynamic  # INT8-квантизация.
from sklearn.metrics import (
    roc_auc_score,
    precision_score,
    recall_score,
    f1_score,
)  # Метрики качества.
from sklearn.model_selection import train_test_split  # Отложенная валидация.
from sklearn.neural_network import MLPClassifier  # Полносвязная нейросеть.
from sklearn.pipeline import Pipeline  # Предобработка вместе с моделью.
from sklearn.preprocessing import StandardScaler  # Масштабирование признаков.
from skl2onnx import convert_sklearn  # Экспорт нейросети.
from skl2onnx.common.data_types import FloatTensorType  # Схема входа ONNX.
from app.common import ROOT, FEATURES, TARGET, matrix, write_json  # Общие функции.


def quality(y, probability):
    predicted = probability >= 0.5  # Фиксированный порог классификации.
    return {
        "roc_auc": float(roc_auc_score(y, probability)),
        "precision": float(precision_score(y, predicted, zero_division=0)),
        "recall": float(recall_score(y, predicted)),
        "f1": float(f1_score(y, predicted)),
    }  # Четыре метрики.


def session(path, threads=1):
    options = ort.SessionOptions()  # Настройки выполнения.
    options.intra_op_num_threads = threads  # Ограничиваем потоки.
    options.inter_op_num_threads = 1  # Не создаём лишних потоков.
    return ort.InferenceSession(
        str(path), options, providers=["CPUExecutionProvider"]
    )  # CPU-выполнение.


def probabilities(engine, x):
    return engine.run(None, {engine.get_inputs()[0].name: x})[1][
        :, 1
    ]  # Вероятность дефолта.


def train(data_dir, output):
    output.mkdir(parents=True, exist_ok=True)  # Каталог версии.
    train_df = pd.read_csv(data_dir / "train.csv")  # Только обучающие данные.
    test_df = pd.read_csv(data_dir / "test.csv")  # Независимый итоговый тест.
    assert not set(train_df.ID) & set(test_df.ID), (
        "Train/test ID overlap"
    )  # Защита от утечки клиентов.
    x = matrix(train_df)  # Формируем признаки.
    y = train_df[TARGET].to_numpy()  # Выделяем целевой класс.
    fit_x, val_x, fit_y, val_y = train_test_split(
        x, y, test_size=0.2, random_state=42, stratify=y
    )  # Валидация внутри train.
    candidates = []  # Результаты выбора архитектуры.
    winner = None  # Лучшая модель.
    fitted_candidates = []  # Сохраняем альтернативу для A/B-проверки.
    for layers in [(32, 16), (64, 32)]:  # Сравниваем две архитектуры.
        model = Pipeline(
            [
                ("scale", StandardScaler()),
                (
                    "nn",
                    MLPClassifier(
                        hidden_layer_sizes=layers,
                        activation="relu",
                        max_iter=120,
                        early_stopping=True,
                        n_iter_no_change=12,
                        random_state=42,
                        alpha=0.01,
                    ),
                ),
            ]
        )  # Нейросеть с ранней остановкой.
        model.fit(fit_x, fit_y)  # Обучение без доступа к test.
        fitted_candidates.append(model)  # Отдельная нейросеть для каждой архитектуры.
        score = float(
            roc_auc_score(val_y, model.predict_proba(val_x)[:, 1])
        )  # Выбор только на validation.
        candidates.append(
            {"layers": layers, "validation_auc": score}
        )  # Сохраняем эксперимент.
        if winner is None or score > winner[0]:  # Сравниваем кандидатов.
            winner = (score, model)  # Сохраняем лучшего.
    model = winner[1]  # Фиксируем архитектуру по валидации.
    model.fit(x, y)  # Переобучаем на полном train, test не используется.
    joblib.dump(model, output / "network.joblib")  # Исходная NN-модель.
    graph = convert_sklearn(
        model,
        initial_types=[("features", FloatTensorType([None, len(FEATURES)]))],
        options={id(model.named_steps["nn"]): {"zipmap": False}},
        target_opset=17,
    )  # ONNX с плотными вероятностями.
    graph.ir_version = min(graph.ir_version, 10)  # Совместимость с ONNX Runtime.
    onnx.checker.check_model(graph)  # Проверяем структуру графа.
    (output / "network.onnx").write_bytes(graph.SerializeToString())  # Сохраняем FP32.
    challenger = next(
        item for item in fitted_candidates if item is not model
    )  # Вторая архитектура.
    challenger.fit(x, y)  # Обучаем альтернативу на полном train.
    alternative = convert_sklearn(
        challenger,
        initial_types=[("features", FloatTensorType([None, len(FEATURES)]))],
        options={id(challenger.named_steps["nn"]): {"zipmap": False}},
        target_opset=17,
    )  # ONNX второй нейросети.
    alternative.ir_version = min(alternative.ir_version, 10)  # Совместимость runtime.
    onnx.checker.check_model(alternative)  # Проверяем граф.
    (output / "challenger.onnx").write_bytes(
        alternative.SerializeToString()
    )  # Артефакт B.
    quantize_dynamic(
        str(output / "network.onnx"),
        str(output / "network.int8.onnx"),
        weight_type=QuantType.QInt8,
        op_types_to_quantize=["MatMul"],
    )  # Квантуем веса нейросети.
    test_x = matrix(test_df)  # Итоговая независимая выборка.
    original = model.predict_proba(test_x)[:, 1]  # Эталонный прогноз sklearn.
    floating = probabilities(
        session(output / "network.onnx"), test_x
    )  # Проверяем конвертацию на всех клиентах.
    integer = probabilities(
        session(output / "network.int8.onnx"), test_x
    )  # Проверяем оптимизацию.
    conversion_error = float(
        np.max(np.abs(original - floating))
    )  # Максимальная ошибка экспорта.
    assert conversion_error < 1e-4, conversion_error  # Строгий допуск FP32.
    baseline = quality(test_df[TARGET], floating)  # Качество FP32.
    optimized = quality(test_df[TARGET], integer)  # Качество INT8.
    assert optimized["roc_auc"] >= baseline["roc_auc"] - 0.01, (
        "Quantization quality regression"
    )  # Допуск потери AUC.
    summary = {
        "architecture": list(model.named_steps["nn"].hidden_layer_sizes),
        "selection": candidates,
        "train_rows": len(train_df),
        "test_rows": len(test_df),
        "features": FEATURES,
        "fp32": baseline,
        "int8": optimized,
        "challenger_architecture": list(
            challenger.named_steps["nn"].hidden_layer_sizes
        ),
        "challenger": quality(
            test_df[TARGET], probabilities(session(output / "challenger.onnx"), test_x)
        ),
        "max_conversion_error": conversion_error,
        "max_quantization_error": float(np.max(np.abs(floating - integer))),
        "bytes_fp32": (output / "network.onnx").stat().st_size,
        "bytes_int8": (output / "network.int8.onnx").stat().st_size,
        "cpu": platform.machine(),
        "gpu_tested": False,
    }  # Проверяемые результаты.
    write_json(output / "metadata.json", summary)  # Метаданные версии.
    hashes = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in output.glob("*.onnx")
    }  # Целостность моделей.
    write_json(output / "sha256.json", hashes)  # Контрольные суммы.
    print(json.dumps(summary, indent=2))  # Выводим результаты обучения.
    return summary  # Возвращаем отчёт для пайплайна.


if __name__ == "__main__":
    parser = argparse.ArgumentParser()  # Командная строка.
    parser.add_argument(
        "--data-dir", type=Path, default=ROOT / "data"
    )  # Версия обучающих данных.
    parser.add_argument(
        "--output", type=Path, default=ROOT / "models" / "v1"
    )  # Версия артефактов.
    args = parser.parse_args()  # Читаем параметры.
    started = time.perf_counter()  # Начало обучения.
    train(args.data_dir, args.output)  # Запускаем весь этап.
    print(
        f"Training seconds: {time.perf_counter() - started:.2f}"
    )  # Фактическое время.

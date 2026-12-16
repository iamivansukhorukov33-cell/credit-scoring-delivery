"""Проверки контракта, конвертации, квантизации и сигналов дрейфа."""

import json
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from app.api import app
from app.common import ROOT, FEATURES, matrix
from scripts.drift import psi
from scripts.train import session, probabilities


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("API_KEY", "test-key")  # Изолированный тестовый ключ.
    with TestClient(app) as client:  # Включаем жизненный цикл загрузки ONNX.
        yield client


@pytest.fixture
def payload():
    row = pd.read_csv(ROOT / "data/test.csv").iloc[0]  # Реальный клиент без ID и цели.
    return {"clients": [{key: float(row[key]) for key in FEATURES}]}  # Контракт пакета.


def test_readiness(client):
    assert client.get("/ready").status_code == 200  # Модели действительно загружены.


def test_auth_required(client, payload):
    assert client.post("/predict", json=payload).status_code == 401  # Ключ обязателен.


def test_prediction_matches_runtime(client, payload):
    response = client.post(
        "/predict", json=payload, headers={"X-API-Key": "test-key"}
    )  # Полный путь HTTP→ONNX.
    assert response.status_code == 200
    x = np.asarray([[payload["clients"][0][key] for key in FEATURES]], dtype=np.float32)
    expected = probabilities(session(ROOT / "models/v1/network.int8.onnx"), x)[0]
    assert response.json()["results"][0]["probability"] == pytest.approx(
        float(expected), abs=1e-6
    )


@pytest.mark.parametrize(
    "change", ["missing", "age", "extra", "empty", "large", "overflow"]
)
def test_invalid_inputs(client, payload, change):
    if change == "missing":
        del payload["clients"][0]["AGE"]
    elif change == "age":
        payload["clients"][0]["AGE"] = 5
    elif change == "extra":
        payload["clients"][0]["ID"] = 123
    elif change == "empty":
        payload["clients"] = []
    elif change == "large":
        payload["clients"] *= 257
    else:
        payload["clients"][0]["BILL_AMT1"] = 1e200
    assert (
        client.post(
            "/predict", json=payload, headers={"X-API-Key": "test-key"}
        ).status_code
        == 422
    )


def test_ab_variants(client, payload):
    values = []
    for version in ["int8", "fp32"]:  # Оба варианта проходят реальный обработчик.
        payload["version"] = version
        result = client.post(
            "/predict", json=payload, headers={"X-API-Key": "test-key"}
        ).json()
        values.append(result["results"][0]["probability"])
    assert (
        abs(values[0] - values[1]) < 0.1
    )  # Разрешённая погрешность квантизации одного клиента.


def test_metrics_count_errors(client, payload):
    client.post("/predict", json=payload)  # Ошибка аутентификации должна учитываться.
    response = client.get("/metrics")
    assert 'status="401"' in response.text
    assert "scoring_latency_seconds" in response.text


def test_psi_detects_constant_shift():
    assert psi(np.ones(1000), np.ones(1000)) == 0
    assert psi(np.ones(1000), np.ones(1000) * 2) > 0.2
    assert psi(np.ones(1000), np.zeros(1000)) > 0.2


def test_no_customer_leakage():
    train = pd.read_csv(ROOT / "data/train.csv")
    test = pd.read_csv(ROOT / "data/test.csv")
    assert not set(train.ID) & set(test.ID)
    assert "ID" not in FEATURES and "default" not in FEATURES


def test_export_contract():
    metadata = json.loads((ROOT / "models/v1/metadata.json").read_text())
    assert metadata["max_conversion_error"] < 1e-4
    assert metadata["int8"]["roc_auc"] >= metadata["fp32"]["roc_auc"] - 0.01
    assert metadata["bytes_int8"] < metadata["bytes_fp32"]


def test_matrix_rejects_nan():
    data = pd.read_csv(ROOT / "data/test.csv").head(1)
    data.loc[0, "AGE"] = np.nan
    with pytest.raises(ValueError):
        matrix(data)


def test_distinct_neural_networks(client, payload):
    outcomes = []
    for version in ["fp32", "challenger"]:
        payload["version"] = version
        response = client.post(
            "/predict", json=payload, headers={"X-API-Key": "test-key"}
        )
        assert response.status_code == 200
        outcomes.append(response.json()["results"][0]["probability"])
    assert (
        outcomes[0] != outcomes[1]
    )  # Ветка B использует другую обученную архитектуру.


def test_monitor_detects_shift_and_decay(tmp_path):
    from scripts.drift import check

    reference = pd.read_csv(ROOT / "data/reference.csv")
    current = reference.copy()
    for column in FEATURES:
        if "AMT" in column or column == "LIMIT_BAL":
            current[column] = (
                current[column] * 20 + 1000000
            )  # Сильный наблюдаемый сдвиг.
    current["default"] = np.random.default_rng(42).permutation(
        current["default"].values
    )  # Теряется зависимость X→Y.
    current.to_csv(tmp_path / "shifted.csv", index=False)
    result = check(
        ROOT / "data/reference.csv",
        tmp_path / "shifted.csv",
        tmp_path / "reports",
        ROOT / "models/v1",
    )
    assert result["data_drift"] and result["performance_alert"]
    assert result["retrain_required"] and not result["concept_drift_proven"]


def test_failed_deployment_rolls_back(monkeypatch):
    from types import SimpleNamespace
    from scripts import promote

    commands = []

    def command(args, **kwargs):
        commands.append(args)
        return SimpleNamespace(
            stdout="registry/api:previous\n" if "get" in args else ""
        )

    def fail(_):
        raise RuntimeError("Smoke failed")

    monkeypatch.setattr(promote.subprocess, "run", command)
    monkeypatch.setattr(promote, "smoke", fail)
    with pytest.raises(RuntimeError, match="Smoke failed"):
        promote.deploy("scoring-staging", "registry/api:candidate", "http://unused")
    assert any(
        "api=registry/api:previous" in args for args in commands
    )  # Проверяем восстановление старой версии при ошибке.

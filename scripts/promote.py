"""Качество кандидата проверяется до замены образа в Kubernetes."""

import argparse
import os
import subprocess
from pathlib import Path
import httpx
from app.common import ROOT, FEATURES, matrix, write_json
from scripts.train import quality, probabilities, session
import pandas as pd


def gate(candidate, data_dir):
    validation = pd.read_csv(
        data_dir / "validation.csv"
    )  # Отдельный acceptance-набор, не итоговый test.
    for name in ["train", "test"]:
        other = pd.read_csv(
            data_dir / f"{name}.csv"
        )  # Ни одна validation-запись не участвует в обучении или test.
        if set(validation.ID) & set(other.ID):
            raise ValueError("Validation ID leakage")
    x = matrix(validation)
    base = quality(
        validation["default"],
        probabilities(session(ROOT / "models/v1/network.int8.onnx"), x),
    )
    new = quality(
        validation["default"],
        probabilities(session(candidate / "network.int8.onnx"), x),
    )
    if (
        new["roc_auc"] < base["roc_auc"] - 0.005
        or new["recall"] < base["recall"] - 0.02
    ):
        raise RuntimeError(f"Candidate rejected: {new}, baseline: {base}")
    write_json(
        candidate / "promotion-gate.json",
        {"baseline": base, "candidate": new, "accepted": True},
    )


def smoke(url, expected_model=None):
    row = pd.read_csv(ROOT / "data/current.csv").iloc[0]
    payload = {"clients": [{key: float(row[key]) for key in FEATURES}]}
    with httpx.Client(base_url=url, timeout=20) as client:
        client.get("/ready").raise_for_status()
        response = client.post(
            "/predict", json=payload, headers={"X-API-Key": os.environ["API_KEY"]}
        )
        response.raise_for_status()
        assert 0 <= response.json()["results"][0]["probability"] <= 1
        if expected_model:
            expected = probabilities(
                session(Path(expected_model) / "network.int8.onnx"),
                matrix(pd.DataFrame([row])),
            )[0]  # Проверяем именно доставленный артефакт.
            if (
                abs(response.json()["results"][0]["probability"] - float(expected))
                > 1e-6
            ):
                raise RuntimeError("Deployed model does not match candidate")


def deploy(namespace, image, base_url, monitor_image=None, expected_model=None):
    def kubectl(*args):
        return subprocess.run(
            ["kubectl", "-n", namespace, *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    previous = kubectl(
        "get",
        "deployment/api",
        "-o",
        "jsonpath={.spec.template.spec.containers[0].image}",
    )
    previous_monitor = (
        kubectl(
            "get",
            "deployment/drift",
            "-o",
            "jsonpath={.spec.template.spec.containers[0].image}",
        )
        if monitor_image
        else None
    )
    try:
        kubectl("set", "image", "deployment/api", f"api={image}")
        kubectl("rollout", "status", "deployment/api", "--timeout=180s")
        if monitor_image:
            kubectl(
                "set", "image", "deployment/drift", f"drift={monitor_image}"
            )  # Мониторинг использует ту же версию модели.
            kubectl("rollout", "status", "deployment/drift", "--timeout=180s")
        if expected_model:
            smoke(base_url, expected_model)
        else:
            smoke(base_url)  # После переключения проверяем не только readiness.
    except Exception:
        kubectl(
            "set", "image", "deployment/api", f"api={previous}"
        )  # Возвращаем точный предыдущий образ.
        kubectl("rollout", "status", "deployment/api", "--timeout=180s")
        if previous_monitor:
            kubectl("set", "image", "deployment/drift", f"drift={previous_monitor}")
            kubectl("rollout", "status", "deployment/drift", "--timeout=180s")
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data/retraining")
    parser.add_argument("--namespace")
    parser.add_argument("--image")
    parser.add_argument("--url")
    parser.add_argument("--monitor-image")
    parser.add_argument("--expected-model", type=Path)
    args = parser.parse_args()
    if args.candidate:
        gate(args.candidate, args.data_dir)
    if args.namespace:
        deploy(
            args.namespace,
            args.image,
            args.url,
            args.monitor_image,
            args.expected_model,
        )

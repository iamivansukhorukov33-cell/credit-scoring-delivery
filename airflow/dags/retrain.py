"""Airflow 2.10: дрейф → кандидат → quality gate → образ → staging → production."""

import os
from datetime import datetime, timedelta
from airflow import DAG
from airflow.operators.python import ShortCircuitOperator
from airflow.operators.bash import BashOperator

PROJECT = os.environ.get(
    "SCORING_PROJECT", "/opt/scoring"
)  # Проект с данными на worker.
PYTHON = os.environ.get(
    "SCORING_PYTHON", "/opt/scoring/.venv/bin/python"
)  # Изолированное training-окружение.


def drift_gate():
    import json
    import subprocess
    from pathlib import Path

    subprocess.run(
        [PYTHON, "-m", "scripts.drift"], cwd=PROJECT, check=True
    )  # Вычисления выполняются в training-окружении.
    result = json.loads(
        (Path(PROJECT) / "reports/drift-summary.json").read_text()
    )  # Читаем результат команды.
    return result["retrain_required"]  # Без сигнала нижние этапы пропускаются.


with DAG(
    "credit_scoring_retrain",
    start_date=datetime(2026, 1, 1),
    schedule="@daily",
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 1, "retry_delay": timedelta(minutes=5)},
    tags=["mlops", "scoring"],
) as dag:
    check_drift = ShortCircuitOperator(
        task_id="check_drift", python_callable=drift_gate
    )
    train = BashOperator(
        task_id="train_candidate",
        bash_command=f'cd "{PROJECT}" && "{PYTHON}" -m scripts.train --data-dir data/retraining --output models/candidate',
        execution_timeout=timedelta(minutes=30),
    )
    validate = BashOperator(
        task_id="quality_gate",
        bash_command=f'cd "{PROJECT}" && "{PYTHON}" -m scripts.promote --candidate models/candidate --data-dir data/retraining',
    )
    build = BashOperator(
        task_id="build_push",
        bash_command=f'cd "{PROJECT}" && docker build --target runtime --build-arg MODEL_SOURCE=models/candidate -t "$IMAGE_REPOSITORY:airflow-{{{{ ts_nodash }}}}" . && docker push "$IMAGE_REPOSITORY:airflow-{{{{ ts_nodash }}}}" && docker build -f Dockerfile.training --build-arg MODEL_SOURCE=models/candidate -t "$IMAGE_REPOSITORY-training:airflow-{{{{ ts_nodash }}}}" . && docker push "$IMAGE_REPOSITORY-training:airflow-{{{{ ts_nodash }}}}"',
    )
    staging = BashOperator(
        task_id="deploy_staging",
        bash_command=f'cd "{PROJECT}" && "{PYTHON}" -m scripts.promote --namespace scoring-staging --image "$IMAGE_REPOSITORY:airflow-{{{{ ts_nodash }}}}" --monitor-image "$IMAGE_REPOSITORY-training:airflow-{{{{ ts_nodash }}}}" --expected-model models/candidate --url "$STAGING_URL"',
    )
    production = BashOperator(
        task_id="deploy_production",
        bash_command=f'cd "{PROJECT}" && "{PYTHON}" -m scripts.promote --namespace scoring-production --image "$IMAGE_REPOSITORY:airflow-{{{{ ts_nodash }}}}" --monitor-image "$IMAGE_REPOSITORY-training:airflow-{{{{ ts_nodash }}}}" --expected-model models/candidate --url "$PRODUCTION_URL"',
    )
    update_baseline = BashOperator(
        task_id="update_baseline",
        bash_command=f'cd "{PROJECT}" && mkdir -p models/releases && cp -R models/candidate "models/releases/airflow-{{{{ ts_nodash }}}}" && cp models/candidate/* models/v1/',
    )  # После успешной доставки обновляем локальный эталон.
    (
        check_drift
        >> train
        >> validate
        >> build
        >> staging
        >> production
        >> update_baseline
    )

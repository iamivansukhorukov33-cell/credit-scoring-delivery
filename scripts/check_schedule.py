"""Check scheduled (non-manual) run of the daily DAG with an isolated Airflow DB."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

root = Path(__file__).resolve().parents[1]
airflow = Path(sys.executable).with_name("airflow")
with tempfile.TemporaryDirectory(prefix="daily_") as temp:
    work = Path(temp)
    for folder in ("app", "scripts", "models/v1", "data"):
        shutil.copytree(root / folder, work / folder)
    (work / "reports").mkdir()
    (work / "dags").mkdir()
    src = root / "airflow/dags/retrain.py"
    shutil.copy(src, work / "dags")
    db = work / "local.db"
    env = dict(
        PATH=str(airflow.parent) + ":/usr/bin:/bin",
        HOME=str(work),
        AIRFLOW_HOME=str(work / "af"),
        AIRFLOW__DATABASE__SQL_ALCHEMY_CONN="sqlite:///" + str(db),
        AIRFLOW__CORE__LOAD_EXAMPLES="False",
        AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION="False",
        AIRFLOW__CORE__EXECUTOR="SequentialExecutor",
        AIRFLOW__CORE__DAGS_FOLDER=str(work / "dags"),
        AIRFLOW__SCHEDULER__DAG_DIR_LIST_INTERVAL="5",
        SCORING_PROJECT=str(work),
        SCORING_PYTHON=os.environ["SCORING_PYTHON"],
        DOCKER_HOST="unix://" + str(work / "disabled.sock"),
        KUBECONFIG="/dev/null",
    )
    subprocess.run([airflow, "db", "migrate"], env=env, cwd=work, check=True)
    proc = subprocess.Popen(
        [airflow, "scheduler"], env=env, cwd=work, start_new_session=True
    )
    try:
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        for _ in range(150):
            time.sleep(1)
            if proc.poll() is not None:
                raise RuntimeError("Scheduler stopped")
            row = con.execute(
                "select run_id,run_type,state,start_date,end_date,data_interval_start,data_interval_end from dag_run where dag_id='credit_scoring_retrain' and run_type='scheduled'"
            ).fetchone()
            if row:
                tasks = dict(
                    con.execute(
                        "select task_id,state from task_instance where run_id=?",
                        (row["run_id"],),
                    )
                )
                if row["state"] == "failed" or any(
                    x in ("failed", "up_for_retry") for x in tasks.values()
                ):
                    raise RuntimeError(str(tasks))
                if row["state"] == "success":
                    break
        else:
            raise TimeoutError("No completed scheduled run")
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
    drift = json.loads((work / "reports/drift-summary.json").read_text())
    if (
        drift["retrain_required"]
        or len(tasks) != 7
        or tasks.pop("check_drift") != "success"
        or set(tasks.values()) != {"skipped"}
    ):
        raise RuntimeError(str(tasks))
    result = dict(row)
    result.update(
        tasks={"check_drift": "success", **tasks},
        schedule="@daily",
        drifted_share=drift["drifted_share"],
        dag_sha256=hashlib.sha256(src.read_bytes()).hexdigest(),
    )
    (root / "reports/scheduled-run.json").write_text(
        json.dumps(result, indent=2) + "\n"
    )
    print(result)

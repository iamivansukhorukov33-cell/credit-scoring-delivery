"""Run only local stages of the actual Airflow DAG in an isolated temporary project."""

import hashlib
import json
import os
import runpy
import shutil
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime, timezone, timedelta

ROOT = Path(__file__).resolve().parents[1]


def main():
    python = os.environ["SCORING_PYTHON"]
    if not Path(python).is_absolute():
        raise ValueError("SCORING_PYTHON must be absolute")
    with tempfile.TemporaryDirectory(prefix="scoring_demo_") as folder:
        work = Path(folder)
        os.environ.update(
            AIRFLOW_HOME=str(work / "af"),
            AIRFLOW__DATABASE__SQL_ALCHEMY_CONN="sqlite:///" + str(work / "local.db"),
            AIRFLOW__CORE__LOAD_EXAMPLES="False",
            AIRFLOW__CORE__EXECUTOR="SequentialExecutor",
            AIRFLOW__CORE__DAGS_FOLDER=str(work / "empty"),
            SCORING_PROJECT=str(work),
        )
        from airflow import __version__
        from airflow.utils import db

        db.initdb()
        for name in ("app", "scripts", "data", "models/v1"):
            shutil.copytree(ROOT / name, work / name)
        (work / "reports").mkdir()
        original = work / "models/v1/network.int8.onnx"
        report = {
            "airflow": __version__,
            "mode": "dag.test, local subset, historical replay",
            "baseline_sha256": hashlib.sha256(original.read_bytes()).hexdigest(),
            "runs": [],
        }
        full = runpy.run_path(str(ROOT / "airflow/dags/retrain.py"))["dag"]
        dag = full.partial_subset(
            task_ids_or_regex=["check_drift", "train_candidate", "quality_gate"],
            include_upstream=False,
            include_downstream=False,
        )
        if set(dag.task_ids) != {"check_drift", "train_candidate", "quality_gate"}:
            raise RuntimeError("Unexpected task list")
        for i, scenario in enumerate(("original", "synthetic_shift")):
            if i:
                subprocess.run(
                    [
                        python,
                        "-c",
                        """
import pandas as pd
from pathlib import Path
from sklearn.model_selection import train_test_split
p = Path('data/retraining')
p.mkdir(exist_ok=True)
train = pd.read_csv('data/train.csv')
hold = pd.read_csv('data/test.csv')
val, test = train_test_split(hold, test_size=0.5, random_state=42, stratify=hold['default'])
assert pd.concat([train, val, test]).ID.is_unique
for name, frame in [('train',train),('validation',val),('test',test)]:
    frame.to_csv(p / (name+'.csv'),index=False)
# Change only the monitoring batch. Neither validation nor test enters training.
batch = pd.read_csv('data/current.csv').drop(columns=['default'])
for k in range(1,7):
    batch['BILL_AMT'+str(k)] += 100000
batch.to_csv('data/current.csv',index=False)
""",
                    ],
                    cwd=work,
                    check=True,
                )
            run = dag.test(
                execution_date=datetime.now(timezone.utc) - timedelta(days=2 - i)
            )
            states = {t.task_id: str(t.state) for t in run.get_task_instances()}
            signal = json.loads((work / "reports/drift-summary.json").read_text())
            report["runs"].append(
                dict(
                    scenario=scenario,
                    state=str(run.state),
                    tasks=states,
                    drifted_share=signal["drifted_share"],
                    retrain_required=signal["retrain_required"],
                )
            )
            expected = "success" if i else "skipped"
            if run.state != "success" or states != dict(
                check_drift="success", train_candidate=expected, quality_gate=expected
            ):
                raise RuntimeError(str(states))
        candidate = work / "models/candidate"
        report["gate"] = json.loads((candidate / "promotion-gate.json").read_text())
        report["candidate_sha256"] = hashlib.sha256(
            (candidate / "network.int8.onnx").read_bytes()
        ).hexdigest()
        report["baseline_unchanged"] = (
            report["baseline_sha256"]
            == hashlib.sha256(original.read_bytes()).hexdigest()
        )
        (ROOT / "reports/airflow-demo.json").write_text(
            json.dumps(report, indent=2) + "\n"
        )
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

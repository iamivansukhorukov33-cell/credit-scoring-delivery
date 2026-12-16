"""Produce and test an alternative INT8 model for a local rollout exercise."""

from pathlib import Path
import json
import hashlib
import os
import shutil
from onnxruntime.quantization import QuantType, quantize_dynamic
from fastapi.testclient import TestClient
from app.api import app

root = Path(__file__).resolve().parents[1]
base = root / "models/v1"
alt = root / "deployment/local/alternative"
alt.mkdir(exist_ok=True, parents=True)
for name in ["network.onnx", "challenger.onnx"]:
    shutil.copyfile(base / "challenger.onnx", alt / name)
quantize_dynamic(
    str(alt / "network.onnx"),
    str(alt / "network.int8.onnx"),
    weight_type=QuantType.QInt8,
    op_types_to_quantize=["MatMul"],
)
meta = json.loads((base / "metadata.json").read_text())
(alt / "metadata.json").write_text(
    json.dumps(
        dict(architecture=meta["challenger_architecture"], features=meta["features"]),
        indent=2,
    )
    + "\n"
)
request = json.loads((root / "examples/request.json").read_text())
results = []
for release, folder in [("v1", base), ("alternative", alt), ("v1", base)]:
    os.environ.update(
        MODEL_DIR=str(folder), MODEL_VERSION=release, API_KEY="local-test"
    )
    with TestClient(app) as client:
        client.get("/ready").raise_for_status()
        r = client.post("/predict", json=request, headers={"X-API-Key": "local-test"})
        r.raise_for_status()
        results.append(
            dict(
                response=r.json(),
                sha256=hashlib.sha256(
                    (folder / "network.int8.onnx").read_bytes()
                ).hexdigest(),
            )
        )
assert (
    results[0] == results[2]
    and results[0]["response"]["results"] != results[1]["response"]["results"]
)
report = json.dumps(
    dict(
        mode="FastAPI TestClient, separate application lifespans, no Kubernetes",
        checks=results,
    ),
    indent=2,
)
print(report)
(root / "reports/model-switch.json").write_text(report + "\n")

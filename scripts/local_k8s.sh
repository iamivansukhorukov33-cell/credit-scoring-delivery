#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export LC_ALL=C
cluster() { kubectl --context docker-desktop "$@"; }
ns="scoring-check-$(openssl rand -hex 5)"
local_kube() { cluster --namespace "$ns" "$@"; }
server="$(cluster config view --minify -o jsonpath='{.clusters[0].cluster.server}')"
case "$server" in
  https://kubernetes.docker.internal:*|https://127.0.0.1:*|https://localhost:*) ;;
  *) echo "Expected local Docker Desktop Kubernetes"; exit 1 ;;
esac
cluster get nodes
base="${LOCAL_API_IMAGE:-credit-scoring-deployment2-api:latest}"
[[ "$base" =~ ^[a-zA-Z0-9._:-]+$ ]] || exit 1
cleanup() {
  if [[ "${created:-}" == yes ]]; then
    cluster delete namespace "$ns" --wait=false || echo "Check namespace $ns"
  fi
 }
trap cleanup EXIT
cluster create namespace "$ns"
created=yes
local_kube create secret generic scoring-api --from-literal=api-key="$(openssl rand -hex 20)"
local_kube create configmap scoring-config --from-literal=ORT_THREADS=1
local_kube create configmap model-alt --from-file=deployment/local/alternative/
awk '/^kind: Deployment$/{print "apiVersion: apps/v1"; p=1} /^---/ && p{exit} p' deployment/kubernetes/staging/resources.yaml |
sed -e "s/scoring-staging/$ns/g" -e "s/scoring-api:local/$base/g" -e 's/IfNotPresent/Never/' -e 's/replicas: 2/replicas: 1/' |
awk '/^        volumeMounts:/{print; print "        - name: alternative\n          mountPath: /app/models/alternative\n          readOnly: true";next}
     /^      volumes:/{print; print "      - name: alternative\n        configMap:\n          name: model-alt";next} {print}' |
local_kube create -f -
verify() {
  local_kube rollout status deployment/api --timeout=150s || { local_kube get pods; return 1; }
  local pod
  pod="$(local_kube get pods -l app=api --field-selector=status.phase=Running --sort-by=.metadata.creationTimestamp -o name | tail -1)"
  echo "$pod"
  local_kube exec -i "$pod" -- python -c '
import json,sys,hashlib,os,urllib.request as u,pathlib
report=json.loads(sys.stdin.readline())
data=sys.stdin.read()
expected=report["checks"][int(sys.argv[1])]
req=u.Request("http://127.0.0.1:8000/predict",data.encode(),headers={"X-API-Key":os.environ["API_KEY"],"Content-Type":"application/json"})
actual=json.load(u.urlopen(req,timeout=10))
sha=hashlib.sha256((pathlib.Path(os.environ["MODEL_DIR"])/"network.int8.onnx").read_bytes()).hexdigest()
assert sha==expected["sha256"] and actual["release"]==expected["response"]["release"]
assert abs(actual["results"][0]["probability"]-expected["response"]["results"][0]["probability"])<1e-5
print(json.dumps(dict(sha256=sha,response=actual)))' "$1" < <(tr -d '\n' < reports/model-switch.json; echo; cat examples/request.json)
}
verify 0
if [[ "${1:-}" == "--failure" ]]; then
  [[ "$(kubectl config current-context)" == docker-desktop ]] || exit 2
  local_kube patch deployment/api -p '{"spec":{"progressDeadlineSeconds":20}}'
  python - "$ns" "$base" <<'PYTHON'
import sys,subprocess
from scripts.promote import deploy
ns,baseline=sys.argv[1:]
bad=ns+":missing"
try:
    deploy(ns,bad,"http://127.0.0.1:1")
except subprocess.CalledProcessError as exc:
    if "exceeded its progress deadline" not in exc.stderr or "rollout" not in exc.cmd:
        raise
    print("Expected failure:", exc.stderr.strip())
else:
    raise RuntimeError("Missing image was not rejected")
def read(*args):
    return subprocess.check_output(["kubectl","--context","docker-desktop","-n",ns,*args],text=True).strip()
assert read("get","deployment/api","-o","jsonpath={.spec.template.spec.containers[0].image}")==baseline
images=read("get","rs","-o","jsonpath={.items[*].spec.template.spec.containers[0].image}").split()
assert bad in images and baseline in images
print("Rejected:",bad,"Restored:",baseline)
PYTHON
  local_kube get rs
  verify 2
  echo "PASS: automatic rollback after failed rollout"
  exit 0
fi
local_kube set env deployment/api MODEL_DIR=/app/models/alternative MODEL_VERSION=alternative
verify 1
local_kube rollout undo deployment/api --to-revision=1
verify 2
local_kube rollout history deployment/api
echo "PASS: Kubernetes v1 -> alternative -> v1"

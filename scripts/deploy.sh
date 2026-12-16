#!/usr/bin/env bash
set -euo pipefail
environment=${1:?staging or production}
repository=${2:?image repository}
release=${3:?immutable image tag}
target_url=${4:?internal API URL}
case "$environment" in staging|production) ;; *) exit 2 ;; esac
namespace="scoring-$environment"
: "${API_KEY:?API_KEY is required}"
# Секрет создаётся из окружения, не из Git.
kubectl create namespace "$namespace" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$namespace" create secret generic scoring-api --from-literal=api-key="$API_KEY" --dry-run=client -o yaml | kubectl apply -f -
mkdir -p .rendered
python - "$environment" "$repository" "$release" <<'PY'
import sys
import yaml
from pathlib import Path
text=Path(f'deployment/kubernetes/{sys.argv[1]}/resources.yaml').read_text()
for name in ['api','frontend','training']:
    text=text.replace(f'scoring-{name}:local',f'{sys.argv[2]}-{name}:{sys.argv[3]}')
documents=list(yaml.safe_load_all(text))
for document in documents:
    if document['kind']=='ConfigMap' and document['metadata']['name']=='scoring-config':
        document['data']['MODEL_VERSION']=sys.argv[3]
Path('.rendered/resources.yaml').write_text(yaml.safe_dump_all(documents,sort_keys=False))
PY
kubectl -n "$namespace" get deployment -o json > .rendered/previous.json
kubectl -n "$namespace" get configmap scoring-config -o json > .rendered/previous-config.json 2>/dev/null || printf '{}' > .rendered/previous-config.json
rollback() {
  python - "$namespace" <<'PY'
import json,subprocess,sys
from pathlib import Path
config=json.loads(Path('.rendered/previous-config.json').read_text())
if config.get('kind')=='ConfigMap':
    restored={'apiVersion':'v1','kind':'ConfigMap','metadata':{'name':'scoring-config','namespace':sys.argv[1]},'data':config['data']}
    subprocess.run(['kubectl','apply','-f','-'],input=json.dumps(restored),text=True,check=True)
for deployment in json.loads(Path('.rendered/previous.json').read_text())['items']:
    name=deployment['metadata']['name']
    if name not in ['api','frontend','drift']:
        continue
    images=[f"{c['name']}={c['image']}" for c in deployment['spec']['template']['spec']['containers']]
    subprocess.run(['kubectl','-n',sys.argv[1],'set','image',f'deployment/{name}',*images],check=True)
    subprocess.run(['kubectl','-n',sys.argv[1],'rollout','status',f'deployment/{name}','--timeout=180s'],check=True)
PY
}
trap rollback ERR
kubectl apply -f .rendered/resources.yaml
kubectl -n "$namespace" rollout status deployment/api --timeout=180s
kubectl -n "$namespace" rollout status deployment/frontend --timeout=180s
kubectl -n "$namespace" rollout status deployment/drift --timeout=180s
SCORING_URL="$target_url" python -m scripts.http_smoke
trap - ERR

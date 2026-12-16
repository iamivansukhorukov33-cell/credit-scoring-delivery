# Cloud Infrastructure as Code (облачная инфраструктура в коде)
Выбран Yandex Cloud. Модули: `network` — VPC, подсеть, security group; `kubernetes` — managed master и CPU/GPU node groups; `storage` — приватный версионируемый bucket; `monitoring` — log group. Prometheus, Grafana, Loki и Alloy устанавливаются отдельным Helm-скриптом.
## Предварительные условия
Нужны cloud_id, folder_id, сервисный аккаунт с правами создания ресурсов, S3-ключ для backend и bucket, квоты и доступ к приватному API кластера. Ключи передаются через `YC_TOKEN` или `YC_SERVICE_ACCOUNT_KEY_FILE`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`. Они не входят в проект.
Создание облачных ресурсов платное. В этой работе terraform apply не выполнялся, денег на облако не потрачено.
## Remote state (удалённое состояние)
Сначала создайте state bucket в `infrastructure/bootstrap`: `terraform init`, `terraform plan -var='state_bucket=ВАШ_УНИКАЛЬНЫЙ_BUCKET'`, затем примените согласованный план. Bootstrap использует локальное состояние: храните его защищённо. `prevent_destroy` защищает bucket от обычного удаления Terraform.
Для staging скопируйте `backend.hcl.example` в `backend.hcl`, `terraform.tfvars.example` в `terraform.tfvars` и заполните значения. Затем:
```bash
cd infrastructure/environments/staging
terraform init -backend-config=backend.hcl
terraform validate
terraform plan -out=staging.tfplan
```
У production отдельный ключ состояния, отдельная сеть и отдельный bucket артефактов. Одновременно запускать apply с одним ключом состояния нельзя: в данной конфигурации блокировка S3 state не заявляется. Перед реальной командной работой настройте поддерживаемую блокировку или сериализацию операций через CI.
## Kubernetes
Master приватный. Runner доставки должен иметь маршрут в VPC: VPN, bastion или self-hosted runner в сети. `admin_cidrs` ограничивает доступ; публичный API и публичный ingress Terraform не создаёт. Ноды имеют NAT для скачивания образов. Сетевые политики Calico включены.
CPU-группа: 2–4 ноды по 2 vCPU/4 GiB. Это стартовая конфигурация, не результат облачного capacity-теста. GPU-группа выключена; её включение требует проверки доступности зоны, квот и актуального типа GPU, а для работы модели на GPU — отдельного runtime-образа с GPU execution provider и драйверов. Текущий API выполняет модель на CPU даже на GPU-ноде.
После создания кластера получите kubeconfig через `yc managed-kubernetes cluster get-credentials ID --internal`. Установите ingress-nginx и metrics-server, если их нет. Замените `scoring.example.com` в Ingress своим доменом; создайте TLS Secret `scoring-tls` в namespace. Для приватного GHCR настройте imagePullSecrets.
Deployment содержит rolling update, readiness/liveness, ConfigMap, ссылку на Secret, Service, Ingress, HPA, PDB и NetworkPolicy. API-ключ создаёт deploy.sh из переменной окружения. Мониторинг запускается в отдельном namespace.
## DVC
В архив входят `.dvc/cache`, `data.dvc`, `models.dvc` и реальные данные/модели. Для внешнего remote:
```bash
dvc remote add -d artifacts s3://ВАШ_BUCKET/dvc
dvc remote modify artifacts endpointurl https://storage.yandexcloud.net
dvc push
```
Для сборки из remote используйте Docker BuildKit target `runtime-dvc`, аргумент `DVC_REMOTE=s3://ВАШ_BUCKET/dvc` и secret `aws_credentials`, указывающий на локальный AWS credentials-файл. В обычной офлайн-сборке target `runtime` берёт модели из архива. DVC pull и push во внешнее хранилище в текущей среде не проверялись.
## Источники конфигурации
- https://yandex.cloud/en/docs/terraform/resources/kubernetes_cluster
- https://yandex.cloud/en/docs/terraform/resources/kubernetes_node_group
- https://yandex.cloud/en/docs/managed-kubernetes/operations/connect/security-groups
- https://onnxruntime.ai/docs/performance/model-optimizations/quantization.html
- https://docs.evidentlyai.com/docs/library/report

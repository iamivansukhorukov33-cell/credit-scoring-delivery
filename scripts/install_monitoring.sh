#!/usr/bin/env bash
set -euo pipefail
: "${GRAFANA_PASSWORD:?Set a Grafana password}"
kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -
kubectl -n monitoring create secret generic grafana-admin --from-literal=admin-user=admin --from-literal=admin-password="$GRAFANA_PASSWORD" --dry-run=client -o yaml | kubectl apply -f -
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo add grafana https://grafana.github.io/helm-charts
helm repo update
# Зафиксируйте версии charts после проверки совместимости в своём кластере.
: "${PROMETHEUS_CHART_VERSION:?Set tested kube-prometheus-stack chart version}"
: "${LOKI_CHART_VERSION:?Set tested Loki chart version}"
: "${ALLOY_CHART_VERSION:?Set tested Alloy chart version}"
helm upgrade --install metrics prometheus-community/kube-prometheus-stack --version "$PROMETHEUS_CHART_VERSION" -n monitoring -f monitoring/kubernetes/prometheus-values.yaml --wait --timeout 10m
helm upgrade --install loki grafana/loki --version "$LOKI_CHART_VERSION" -n monitoring -f monitoring/kubernetes/loki-values.yaml --wait --timeout 10m
helm upgrade --install alloy grafana/alloy --version "$ALLOY_CHART_VERSION" -n monitoring -f monitoring/kubernetes/alloy-values.yaml --wait --timeout 10m
kubectl -n monitoring create configmap scoring-dashboard --from-file=monitoring/grafana/dashboards/scoring.json --dry-run=client -o yaml | kubectl apply -f -
kubectl -n monitoring label configmap scoring-dashboard grafana_dashboard=1 --overwrite
kubectl apply -f monitoring/kubernetes/custom-resources.yaml

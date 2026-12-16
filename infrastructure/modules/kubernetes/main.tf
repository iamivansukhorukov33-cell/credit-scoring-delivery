terraform {
  required_providers {
    yandex = { source = "yandex-cloud/yandex", version = "= 0.250.0" }
  }
}
variable "name" { type = string }
variable "folder_id" { type = string }
variable "zone" { type = string }
variable "network_id" { type = string }
variable "subnet_id" { type = string }
variable "security_group_id" { type = string }
variable "enable_gpu" { type = bool }
resource "yandex_iam_service_account" "cluster" { name = "${var.name}-cluster" }
resource "yandex_iam_service_account" "nodes" { name = "${var.name}-nodes" }
resource "yandex_resourcemanager_folder_iam_member" "cluster" {
  for_each  = toset(["k8s.clusters.agent", "vpc.publicAdmin", "load-balancer.admin"])
  folder_id = var.folder_id
  role      = each.value
  member    = "serviceAccount:${yandex_iam_service_account.cluster.id}"
}
resource "yandex_resourcemanager_folder_iam_member" "nodes" {
  for_each  = toset(["container-registry.images.puller", "logging.writer", "monitoring.editor"])
  folder_id = var.folder_id
  role      = each.value
  member    = "serviceAccount:${yandex_iam_service_account.nodes.id}"
}
resource "yandex_kubernetes_cluster" "main" {
  name               = var.name
  network_id         = var.network_id
  cluster_ipv4_range = "10.96.0.0/16"
  service_ipv4_range = "10.112.0.0/16"
  master {
    public_ip          = false
    security_group_ids = [var.security_group_id]
    zonal {
      zone      = var.zone
      subnet_id = var.subnet_id
    }
  }
  service_account_id      = yandex_iam_service_account.cluster.id
  node_service_account_id = yandex_iam_service_account.nodes.id
  network_policy_provider = "CALICO"
  release_channel         = "REGULAR"
  depends_on              = [yandex_resourcemanager_folder_iam_member.cluster, yandex_resourcemanager_folder_iam_member.nodes]
}
resource "yandex_kubernetes_node_group" "cpu" {
  cluster_id  = yandex_kubernetes_cluster.main.id
  name        = "${var.name}-cpu"
  node_labels = { workload = "cpu" }
  instance_template {
    platform_id = "standard-v3"
    resources {
      cores  = 2
      memory = 4
    }
    boot_disk {
      type = "network-ssd"
      size = 64
    }
    network_interface {
      nat                = true
      subnet_ids         = [var.subnet_id]
      security_group_ids = [var.security_group_id]
    }
  }
  scale_policy {
    auto_scale {
      min     = 2
      max     = 4
      initial = 2
    }
  }
  allocation_policy {
    location { zone = var.zone }
  }
}
resource "yandex_kubernetes_node_group" "gpu" {
  count       = var.enable_gpu ? 1 : 0
  cluster_id  = yandex_kubernetes_cluster.main.id
  name        = "${var.name}-gpu"
  node_labels = { workload = "gpu" }
  node_taints = ["nvidia.com/gpu=present:NoSchedule"]
  instance_template {
    platform_id = "gpu-standard-v3"
    resources {
      cores  = 8
      memory = 32
      gpus   = 1
    }
    boot_disk {
      type = "network-ssd"
      size = 100
    }
    network_interface {
      nat                = true
      subnet_ids         = [var.subnet_id]
      security_group_ids = [var.security_group_id]
    }
    container_runtime { type = "containerd" }
  }
  scale_policy {
    fixed_scale { size = 1 }
  }
  allocation_policy {
    location { zone = var.zone }
  }
}
output "cluster_id" { value = yandex_kubernetes_cluster.main.id }
output "endpoint" { value = yandex_kubernetes_cluster.main.master[0].internal_v4_endpoint }

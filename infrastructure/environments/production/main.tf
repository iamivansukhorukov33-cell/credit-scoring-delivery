terraform {
  required_version = ">= 1.13, < 2.0"
  required_providers {
    yandex = { source = "yandex-cloud/yandex", version = "= 0.250.0" }
  }
  backend "s3" {}
}
provider "yandex" {
  cloud_id  = var.cloud_id
  folder_id = var.folder_id
  zone      = var.zone
}
variable "cloud_id" { type = string }
variable "folder_id" { type = string }
variable "zone" {
  type    = string
  default = "ru-central1-a"
}
variable "admin_cidrs" { type = list(string) }
variable "artifact_bucket" { type = string }
variable "enable_gpu" {
  type    = bool
  default = false
}
locals { name = "scoring-production" }
module "network" {
  source      = "../../modules/network"
  name        = local.name
  zone        = var.zone
  cidr        = "10.21.0.0/24"
  admin_cidrs = var.admin_cidrs
}
module "kubernetes" {
  source            = "../../modules/kubernetes"
  name              = local.name
  folder_id         = var.folder_id
  zone              = var.zone
  network_id        = module.network.network_id
  subnet_id         = module.network.subnet_id
  security_group_id = module.network.security_group_id
  enable_gpu        = var.enable_gpu
}
module "storage" {
  source = "../../modules/storage"
  bucket = var.artifact_bucket
}
module "monitoring" {
  source    = "../../modules/monitoring"
  name      = local.name
  folder_id = var.folder_id
}
output "cluster_id" { value = module.kubernetes.cluster_id }
output "endpoint" { value = module.kubernetes.endpoint }

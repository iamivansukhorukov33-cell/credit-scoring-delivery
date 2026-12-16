terraform {
  required_providers {
    yandex = { source = "yandex-cloud/yandex", version = "= 0.250.0" }
  }
}
variable "name" { type = string }
variable "folder_id" { type = string }
resource "yandex_logging_group" "main" {
  name             = var.name
  folder_id        = var.folder_id
  retention_period = "168h"
}
output "log_group_id" { value = yandex_logging_group.main.id }

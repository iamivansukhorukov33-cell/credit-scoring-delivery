terraform {
  required_providers {
    yandex = { source = "yandex-cloud/yandex", version = "= 0.250.0" }
  }
}
provider "yandex" {}
variable "state_bucket" { type = string }
resource "yandex_storage_bucket" "state" {
  bucket        = var.state_bucket
  acl           = "private"
  force_destroy = false
  versioning { enabled = true }
  anonymous_access_flags {
    read        = false
    list        = false
    config_read = false
  }
  lifecycle { prevent_destroy = true }
}

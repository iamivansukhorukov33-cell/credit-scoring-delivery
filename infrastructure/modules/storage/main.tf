terraform {
  required_providers {
    yandex = { source = "yandex-cloud/yandex", version = "= 0.250.0" }
  }
}
variable "bucket" { type = string }
resource "yandex_storage_bucket" "main" {
  bucket        = var.bucket
  acl           = "private"
  force_destroy = false
  versioning { enabled = true }
  anonymous_access_flags {
    read        = false
    list        = false
    config_read = false
  }
}
output "bucket" { value = yandex_storage_bucket.main.bucket }

terraform {
  required_providers {
    yandex = { source = "yandex-cloud/yandex", version = "= 0.250.0" }
  }
}
variable "name" { type = string }
variable "zone" { type = string }
variable "cidr" { type = string }
variable "admin_cidrs" { type = list(string) }
resource "yandex_vpc_network" "main" { name = var.name }
resource "yandex_vpc_subnet" "main" {
  name           = var.name
  zone           = var.zone
  network_id     = yandex_vpc_network.main.id
  v4_cidr_blocks = [var.cidr]
}
resource "yandex_vpc_security_group" "main" {
  name       = var.name
  network_id = yandex_vpc_network.main.id
  ingress {
    protocol          = "ANY"
    predefined_target = "self_security_group"
    from_port         = 0
    to_port           = 65535
  }
  ingress {
    protocol       = "ANY"
    v4_cidr_blocks = [var.cidr, "10.96.0.0/16", "10.112.0.0/16"]
    from_port      = 0
    to_port        = 65535
  }
  ingress {
    protocol          = "TCP"
    predefined_target = "loadbalancer_healthchecks"
    from_port         = 0
    to_port           = 65535
  }
  dynamic "ingress" {
    for_each = toset([443, 6443])
    content {
      protocol       = "TCP"
      port           = ingress.value
      v4_cidr_blocks = var.admin_cidrs
    }
  }
  ingress {
    protocol       = "ICMP"
    v4_cidr_blocks = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]
  }
  egress {
    protocol       = "ANY"
    from_port      = 0
    to_port        = 65535
    v4_cidr_blocks = ["0.0.0.0/0"]
  }
}
output "network_id" { value = yandex_vpc_network.main.id }
output "subnet_id" { value = yandex_vpc_subnet.main.id }
output "security_group_id" { value = yandex_vpc_security_group.main.id }

terraform {
  required_providers {
    waldur = {
      source  = "siimrebane/waldur"
      version = "~> 0.3"
    }
  }
  backend "http" {}
}

provider "waldur" {
  endpoint = "https://minu.etais.ee"
  token    = var.waldur_token
}

variable "waldur_token" {
  type      = string
  sensitive = true
}

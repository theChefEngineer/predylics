terraform {
  required_version = ">= 1.6"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 7.0"
    }
  }
}

variable "project_id" {
  type = string
}

variable "region" {
  type    = string
  default = "europe-west1"
}

variable "image" {
  type = string
}

variable "live" {
  type    = bool
  default = false
}

variable "secret_versions" {
  type    = map(string)
  default = {}
  validation {
    condition     = alltrue([for v in values(var.secret_versions) : can(regex("^[1-9][0-9]*$", v))])
    error_message = "Utilisez des numéros de version Secret Manager."
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  name = var.live ? "predylics-whatsapp" : "predylics-demo"

  credentials = var.live ? toset([
    "DATABASE_URL",
    "WA_SALES_PHONE_ID",
    "WA_ACCESS_TOKEN",
    "WA_VERIFY_TOKEN",
    "WA_APP_SECRET",
    "QUEUE_KEY",
    "OPENAI_API_KEY",
  ]) : toset([])

  secrets = var.live ? setunion(local.credentials, ["CLINIC_CONFIG"]) : toset([])
}

resource "google_service_account" "runtime" {
  account_id = local.name
}

resource "google_secret_manager_secret_iam_member" "access" {
  for_each  = local.secrets
  secret_id = "predylics-${replace(lower(each.key), "_", "-")}"
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_cloud_run_v2_service" "app" {
  name                 = local.name
  location             = var.region
  deletion_protection  = false
  ingress              = var.live ? "INGRESS_TRAFFIC_ALL" : "INGRESS_TRAFFIC_INTERNAL_ONLY"
  invoker_iam_disabled = var.live

  template {
    service_account = google_service_account.runtime.email

    scaling {
      min_instance_count = var.live ? 1 : 0
      max_instance_count = 1
    }

    containers {
      image = var.image

      ports {
        container_port = 8080
      }

      resources {
        limits   = { cpu = "1", memory = "512Mi" }
        cpu_idle = !var.live
      }

      env {
        name  = "MODE"
        value = var.live ? "whatsapp" : "demo"
      }

      dynamic "env" {
        for_each = local.credentials
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret_iam_member.access[env.key].secret_id
              version = lookup(var.secret_versions, env.key, "1")
            }
          }
        }
      }

      dynamic "env" {
        for_each = var.live ? [1] : []
        content {
          name  = "CLINIC_CONFIG"
          value = "/app/clinic/clinic.json"
        }
      }

      dynamic "volume_mounts" {
        for_each = var.live ? [1] : []
        content {
          name       = "clinic"
          mount_path = "/app/clinic"
        }
      }
    }

    dynamic "volumes" {
      for_each = var.live ? [1] : []
      content {
        name = "clinic"
        secret {
          secret = google_secret_manager_secret_iam_member.access["CLINIC_CONFIG"].secret_id
          items {
            version = "latest"
            path    = "clinic.json"
          }
        }
      }
    }
  }
}

output "service_url" {
  value = google_cloud_run_v2_service.app.uri
}

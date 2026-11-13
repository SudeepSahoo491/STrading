# One-time: the private bucket that holds an environment's Terraform state (versioned, uniform
# access, no public access). Run once per project after approval; this configuration's own tiny
# state is then copied into the same bucket (prefix "bootstrap"), so nothing stays on the laptop.
#
#   terraform -chdir=infra/terraform/bootstrap init
#   terraform -chdir=infra/terraform/bootstrap apply -var project_id=strading-dev-uniqueid

terraform {
  required_version = ">= 1.11"
  # Partial configuration: -backend-config="bucket=<project>-tfstate" -backend-config="prefix=bootstrap"
  backend "gcs" {}
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.40, < 8.0"
    }
  }
}

variable "project_id" {
  type = string
}

provider "google" {
  project               = var.project_id
  billing_project       = var.project_id
  user_project_override = true
}

resource "google_storage_bucket" "tfstate" {
  name                        = "${var.project_id}-tfstate"
  location                    = "asia-south1"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false
  versioning {
    enabled = true
  }
  lifecycle_rule {
    condition {
      num_newer_versions = 20
    }
    action {
      type = "Delete"
    }
  }
}

output "state_bucket" {
  value = google_storage_bucket.tfstate.name
}

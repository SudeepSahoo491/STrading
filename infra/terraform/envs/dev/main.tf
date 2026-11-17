# STrading DEV (D-127): the full cloud shape without the load balancer and Cloud Armor.
#
#   terraform -chdir=infra/terraform/envs/dev init
#   TF_VAR_alert_email=... TF_VAR_iap_members='["user:..."]' terraform plan -out dev.plan
#
# Personal values (the alert email, the IAP Gmail accounts) come from TF_VAR_* variables and are
# never committed. Applying needs the owner's explicit confirmation of the shown plan.

terraform {
  required_version = ">= 1.11"
  backend "gcs" {
    bucket = "strading-dev-uniqueid-tfstate"
    prefix = "env"
  }
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.40, < 8.0"
    }
    google-beta = {
      source  = "hashicorp/google-beta"
      version = ">= 6.40, < 8.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.7"
    }
  }
}

provider "google" {
  project               = "strading-dev-uniqueid"
  region                = "asia-south1"
  billing_project       = "strading-dev-uniqueid"
  user_project_override = true
}

provider "google-beta" {
  project               = "strading-dev-uniqueid"
  region                = "asia-south1"
  billing_project       = "strading-dev-uniqueid"
  user_project_override = true
}

variable "alert_email" {
  type      = string
  sensitive = true
}

variable "iap_members" {
  type      = list(string)
  default   = []
  sensitive = true
}

variable "dev_test_phone_numbers" {
  type      = map(string)
  default   = {}
  sensitive = true
}

# The customer website (owner D-133). Off by default: a plan without these values changes
# nothing. To enable it, pass the Firebase Web App's public configuration from a local,
# git-ignored variables file (never committed):
#
#   terraform plan -var-file=website-dev.tfvars -out dev.plan
variable "public_site_enabled" {
  type    = bool
  default = false
}

variable "public_site_firebase_api_key" {
  type    = string
  default = ""
}

variable "public_site_firebase_auth_domain" {
  type    = string
  default = ""
}

variable "public_site_firebase_app_id" {
  type    = string
  default = ""
}

module "env" {
  source = "../../modules/environment"

  project_id          = "strading-dev-uniqueid"
  project_number      = "14537563512"
  env                 = "dev"
  billing_account     = "017F27-C90937-6B4991"
  budget_amount       = 5000 # INR, about $60 (owner, 2026-11-10); STAGING: 15000
  alert_email         = var.alert_email
  github_deploy_ref   = "refs/heads/develop"
  firebase_project_id = "strading-dev-uniqueid"
  # D-139: release certificate; DEV stays in stub mode, so this is configuration only.
  integrity_signing_cert_sha256 = ["D3:E2:B5:8E:35:3C:44:0C:FD:01:F2:4E:56:9B:E8:EE:05:54:75:68:CE:4C:E3:74:00:B8:96:18:26:E0:5C:AA"]

  # Test-only database: shared core, 3 days of backups and PITR (never called production-grade).
  db_tier             = "db-f1-micro"
  db_disk_gb          = 10
  db_disk_limit_gb    = 20
  db_backups_retained = 3
  db_pitr_days        = 3

  max_instances = { api = 3, admin_api = 1, jobs = 2, media = 1 }
  subnet_cidr   = "10.20.0.0/24"
  psa_prefix    = "10.21.0.0"

  iap_members            = var.iap_members
  dev_test_phone_numbers = var.dev_test_phone_numbers

  public_site_enabled              = var.public_site_enabled
  public_site_firebase_api_key     = var.public_site_firebase_api_key
  public_site_firebase_auth_domain = var.public_site_firebase_auth_domain
  public_site_firebase_app_id      = var.public_site_firebase_app_id
  # DEV has no load balancer: the website is opened on the customer API's own Cloud Run host.
  # firsttracker.in is not served from DEV and is deliberately not listed here.
  public_site_hosts = ["api-14537563512.asia-south1.run.app"]
}

output "service_urls" {
  value = module.env.service_urls
}

output "artifact_registry" {
  value = module.env.artifact_registry
}

output "workload_identity_provider" {
  value = module.env.workload_identity_provider
}

output "deployer_service_account" {
  value = module.env.deployer_service_account
}

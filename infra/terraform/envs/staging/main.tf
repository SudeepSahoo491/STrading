# STrading STAGING (owner-approved Model B, 2026-11-12): its own project, state, network,
# database, Valkey, buckets, secrets, keys, identities and Identity Platform; nothing shared with
# DEV at runtime. Shared only: the billing account, the organisation and the container images
# (promoted by digest). No load balancer, Cloud Armor or NAT yet; the edge is a documented switch
# (`edge`) for when public website routing or launch needs it. The customer website stays off.
#
#   terraform -chdir=infra/terraform/envs/staging init
#   TF_VAR_alert_email=... TF_VAR_iap_members='["user:..."]' terraform plan -out staging.plan
#
# Personal values (the alert email, the IAP Gmail accounts) come from TF_VAR_* variables and are
# never committed. Applying needs the owner's explicit confirmation of the shown plan.

terraform {
  required_version = ">= 1.11"
  # The state bucket is created once by ../../bootstrap (owner approval; not created yet).
  backend "gcs" {
    bucket = "strading-staging-uniqueid-tfstate"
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
  project               = "strading-staging-uniqueid"
  region                = "asia-south1"
  billing_project       = "strading-staging-uniqueid"
  user_project_override = true
}

provider "google-beta" {
  project               = "strading-staging-uniqueid"
  region                = "asia-south1"
  billing_project       = "strading-staging-uniqueid"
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

# The customer website (owner D-133, enabled for the Phase 12 acceptance on 2026-11-16). The
# Firebase Web App's public configuration comes from a local, git-ignored variables file:
#
#   terraform plan -var-file=website-staging.tfvars -out staging.plan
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

  project_id          = "strading-staging-uniqueid"
  project_number      = "1059947366395"
  env                 = "staging"
  billing_account     = "017F27-C90937-6B4991"
  budget_amount       = 6000 # INR; alerts at 50/80/100 % and the forecast (never a cap; owner decision)
  alert_email         = var.alert_email
  github_deploy_ref   = "refs/heads/main" # DEV-style condition only; STAGING uses staging_deployer
  firebase_project_id = "strading-staging-uniqueid"
  # D-139: the customer release certificate (public fingerprint, owner keystore D-089).
  integrity_signing_cert_sha256 = ["D3:E2:B5:8E:35:3C:44:0C:FD:01:F2:4E:56:9B:E8:EE:05:54:75:68:CE:4C:E3:74:00:B8:96:18:26:E0:5C:AA"]

  # Model B: the smallest suitable tier, upgraded only when measurements show the need.
  # DEV's identical tier over 3 days with acceptance testing: <= 6 connections, CPU <= 53 %,
  # memory ~180 of 614 MiB, disk 11 %. 14 daily backups and 7 days of PITR (approved).
  # D-146 (owner 2026-11-19): this project is also the production environment, with no added
  # fixed cost: a bigger tier or warm instances only when the owner asks.
  db_tier             = "db-f1-micro"
  db_disk_gb          = 10
  db_disk_limit_gb    = 20
  db_backups_retained = 14
  db_pitr_days        = 7

  # Small caps keep worst-case database connections near db-f1-micro's ~25 and spend bounded.
  # The file checker runs up to 3 copies while files wait (pay per use, nothing when idle;
  # owner 2026-11-19): a warm copy handles a file in 0.5-4.6 s, a new copy needs ~25 s to load
  # ClamAV, and waiting files stay safely queued in the database.
  max_instances                  = { api = 2, admin_api = 1, jobs = 2, media = 3 }
  db_connections_alert_threshold = 18

  # Its own address ranges (distinct from DEV's 10.20/10.21, never peered).
  subnet_cidr = "10.30.0.0/24"
  psa_prefix  = "10.31.0.0"

  # The Super Admin API: IAP directly on Cloud Run (as in DEV), only these Google accounts.
  iap_members = var.iap_members

  # The deploy gate (GitHub Free has no required reviewers on private repositories): Google
  # accepts a GitHub token only for this workflow, on main, started by hand by the owner.
  staging_deployer = {
    actor_id = "230702542" # SudeepSahoo491 (numeric ID never changes, unlike the login)
    workflow = ".github/workflows/deploy-staging.yml"
    ref      = "refs/heads/main"
  }

  # The customer website: on only when the git-ignored variables file supplies its values.
  public_site_enabled              = var.public_site_enabled
  public_site_firebase_api_key     = var.public_site_firebase_api_key
  public_site_firebase_auth_domain = var.public_site_firebase_auth_domain
  public_site_firebase_app_id      = var.public_site_firebase_app_id
  public_site_hosts                = ["api-1059947366395.asia-south1.run.app"]
  # The admin web behind IAP, for the Super Admin's one-time bootstrap (D-083, 2026-11-17). It
  # reuses the STAGING Firebase Web App's public configuration.
  admin_web = {
    hosts                = ["admin-api-1059947366395.asia-south1.run.app"]
    firebase_web_api_key = var.public_site_firebase_api_key
    firebase_auth_domain = var.public_site_firebase_auth_domain
  }
  # Owner D2 (2026-11-17): the website's download button links ONLY the customer APK.
  # Owner change request #19: the file is just "STrading.apk" (each new build replaces it; the
  # bucket keeps earlier builds as non-current versions).
  customer_apk_download_url = "https://storage.googleapis.com/${google_storage_bucket.customer_apk_downloads.name}/STrading.apk"
  # The invite link the app copies: the website on the branded domain, which registers with the
  # code filled in (moved from the run.app address on 2026-11-22, once the domain was verified and
  # had its certificate; the run.app website keeps working for older links).
  referral_link_base_url = "https://strading.firsttracker.in"
  # The branded website (owner 2026-11-22): Firebase Hosting site + strading.firsttracker.in (the
  # owner's chosen name, replacing staging.firsttracker.in the same day).
  website_hosting = {
    site_id       = "strading-staging-web"
    custom_domain = "strading.firsttracker.in"
  }
  # Off until approved: the public edge, the bootstrap-token secret.
  edge                           = null
  admin_bootstrap_secret_enabled = true # Super Admin bootstrap (D-082 item 7), 2026-11-17
}

# ---- Image promotion from DEV (owner D-134 item 4) -------------------------------------------
# STAGING's deployer may only READ images from DEV's one repository, to copy the exact digest
# DEV accepted. Repository-level, read-only, never project-wide; no write, delete or admin role,
# no access to anything else in DEV. A *_member binding: DEV's own grants are left untouched.
provider "google" {
  alias                 = "dev"
  project               = "strading-dev-uniqueid"
  region                = "asia-south1"
  billing_project       = "strading-dev-uniqueid"
  user_project_override = true
}

resource "google_artifact_registry_repository_iam_member" "promote_from_dev" {
  provider   = google.dev
  project    = "strading-dev-uniqueid"
  location   = "asia-south1"
  repository = "strading"
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${module.env.deployer_service_account}"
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

output "app_secrets_to_seed" {
  value = module.env.app_secrets_to_seed
}

# ---- Owner D2 (2026-11-17): the customer APK download for the website ------------------------
# The ONE exception to "no public buckets": a dedicated bucket that holds ONLY the customer APK.
# The organisation enforces uniform bucket-level access, so the exposure is set on the bucket:
# allUsers get roles/storage.legacyObjectReader (download an object by its exact name; no listing,
# no bucket metadata). Nothing but the customer APK may ever be stored here; the Super Admin APK
# never goes here. Every other bucket keeps uniform access and enforced public-access prevention.
resource "google_storage_bucket" "customer_apk_downloads" {
  project                     = "strading-staging-uniqueid"
  name                        = "strading-staging-uniqueid-customer-apk"
  location                    = "asia-south1"
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "inherited"
  force_destroy               = false
  versioning {
    enabled = true
  }
  labels = { env = "staging", app = "strading", purpose = "customer-apk-download" }
}

resource "google_storage_bucket_iam_member" "customer_apk_public_read" {
  bucket = google_storage_bucket.customer_apk_downloads.name
  role   = "roles/storage.legacyObjectReader"
  member = "allUsers"
}

output "website_dns_records" {
  description = "DNS records the owner adds at Hostinger for staging.firsttracker.in."
  value       = module.env.website_dns_records
}

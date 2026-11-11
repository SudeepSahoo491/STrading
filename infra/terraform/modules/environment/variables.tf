variable "project_id" {
  type        = string
  description = "The environment's own project (DEV and STAGING never share one)."
}

variable "project_number" {
  type = string
}

variable "env" {
  type = string
  validation {
    condition     = contains(["dev", "staging"], var.env)
    error_message = "Phase 12 builds dev and staging only; production is a Phase 14 decision."
  }
}

variable "region" {
  type    = string
  default = "asia-south1"
}

variable "zone" {
  type    = string
  default = "asia-south1-a"
}

variable "billing_account" {
  type = string
}

variable "budget_amount" {
  type        = number
  description = "Monthly budget in the billing account's currency; alerts at 50, 80, 100 % (warnings, not a cap)."
}

variable "budget_currency" {
  type        = string
  default     = "INR"
  description = "Must equal the billing account's currency (the account bills in INR)."
}

variable "alert_email" {
  type        = string
  description = "Where alerts and budget warnings go. Passed as TF_VAR_alert_email, never committed."
  sensitive   = true
}

variable "github_repository" {
  type    = string
  default = "SudeepSahoo491/STrading"
}

variable "github_deploy_ref" {
  type        = string
  description = "DEV: refs/heads/develop. STAGING: deploys only from the GitHub environment 'staging'."
}

variable "db_tier" {
  type = string
}

variable "db_disk_gb" {
  type = number
}

variable "db_disk_limit_gb" {
  type = number
}

variable "db_backups_retained" {
  type = number
}

variable "db_pitr_days" {
  type = number
}

variable "max_instances" {
  type = object({ api = number, admin_api = number, jobs = number, media = number })
}

variable "subnet_cidr" {
  type = string
}

variable "psa_prefix" {
  type        = string
  description = "Private services access range for Cloud SQL (network address only)."
}

variable "dev_test_phone_numbers" {
  type        = map(string)
  default     = {}
  sensitive   = true
  description = "DEV only: fictional E.164 numbers and their fixed codes (TF_VAR_*, never committed)."
}

variable "iap_members" {
  type        = list(string)
  default     = []
  sensitive   = true
  description = "user:<gmail> entries allowed through IAP (the owner's two Gmail accounts)."
}

variable "firebase_project_id" {
  type        = string
  description = "Identity Platform/Firebase project for phone OTP and Google sign-in (this project)."
}

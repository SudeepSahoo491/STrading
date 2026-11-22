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

variable "admin_web" {
  type = object({
    hosts                = list(string) # the admin API hosts the browser opens (Firebase authorised domains)
    firebase_web_api_key = string       # public Firebase web configuration, not a secret
    firebase_auth_domain = string
  })
  default     = null
  description = "null: the admin API serves no web pages. Set: it serves the built admin web behind IAP (the Super Admin's one-time bootstrap and invitations, D-083)."
}

variable "customer_apk_download_url" {
  type        = string
  default     = ""
  description = "HTTPS address of the customer APK the website's download button links to (owner D2, 2026-11-17). Empty: no button. Never the Super Admin APK."
  validation {
    condition     = var.customer_apk_download_url == "" || can(regex("^https://[A-Za-z0-9.-]+(/[A-Za-z0-9._~-]+)+\\.apk$", var.customer_apk_download_url))
    error_message = "customer_apk_download_url must be an HTTPS address of an .apk file, without a query."
  }
  validation {
    condition     = !can(regex("(?i)admin", var.customer_apk_download_url))
    error_message = "The website may only link the customer APK, never a Super Admin build."
  }
}

variable "integrity_signing_cert_sha256" {
  type        = list(string)
  description = "D-139: SHA-256 fingerprints (AA:BB:...) of the customer app signing certificates whose builds may attest. Public values. STAGING/PROD: the release certificate only."
  validation {
    condition     = length(var.integrity_signing_cert_sha256) > 0 && alltrue([for f in var.integrity_signing_cert_sha256 : can(regex("^([0-9A-F]{2}:){31}[0-9A-F]{2}$", f))])
    error_message = "List at least one upper-case SHA-256 fingerprint (AA:BB:...)."
  }
}

variable "firebase_project_id" {
  type        = string
  description = "Identity Platform/Firebase project for phone OTP and Google sign-in (this project)."
}

# ---- The customer website (owner D-133): off unless explicitly enabled ---------------------
# One switch for the whole feature. Off (the default): the customer API gets none of these
# variables and Firebase gets no extra authorised domain, so nothing changes. The three Firebase
# values are the Web App's public configuration (not secrets). They are still supplied from a
# local, git-ignored variables file and never committed.

variable "public_site_enabled" {
  type        = bool
  default     = false
  description = "Serve the customer website and its /v1/web/auth routes from the customer API."

  validation {
    condition = !var.public_site_enabled || (
      var.public_site_firebase_api_key != "" &&
      var.public_site_firebase_auth_domain != "" &&
      var.public_site_firebase_app_id != ""
    )
    error_message = "Enabling the website needs all three Firebase Web App values: public_site_firebase_api_key, public_site_firebase_auth_domain and public_site_firebase_app_id."
  }

  validation {
    condition     = !var.public_site_enabled || length(var.public_site_hosts) > 0
    error_message = "Enabling the website needs at least one host in public_site_hosts (it becomes a Firebase authorised domain)."
  }
}

variable "public_site_firebase_api_key" {
  type    = string
  default = ""
  # Public Web SDK configuration, not a secret (owner F9): kept visible in plans for review.
  description = "apiKey of the Firebase Web App (the browser key, never an Android key)."

  validation {
    condition     = var.public_site_firebase_api_key == "" || can(regex("^[A-Za-z0-9_-]{8,64}$", var.public_site_firebase_api_key))
    error_message = "public_site_firebase_api_key is not a Firebase API key."
  }
}

variable "public_site_firebase_auth_domain" {
  type        = string
  default     = ""
  description = "authDomain of the Firebase Web App, for example <project>.firebaseapp.com."

  validation {
    condition     = var.public_site_firebase_auth_domain == "" || can(regex("^[a-z0-9.-]{4,128}$", var.public_site_firebase_auth_domain))
    error_message = "public_site_firebase_auth_domain must be a host name without a scheme or path."
  }
}

variable "public_site_firebase_app_id" {
  type    = string
  default = ""
  # Public Web SDK configuration, not a secret (owner F9): kept visible in plans for review.
  description = "appId of the Firebase Web App (1:<project number>:web:<hex>), never an Android app ID."

  validation {
    condition     = var.public_site_firebase_app_id == "" || can(regex("^[0-9]:[0-9]{1,20}:web:[0-9a-f]{1,40}$", var.public_site_firebase_app_id))
    error_message = "public_site_firebase_app_id must be a Firebase Web App ID (…:web:…), not an Android app ID."
  }
}

variable "public_site_hosts" {
  type        = list(string)
  default     = []
  description = "Hosts the website is opened on. Added to Firebase's authorised domains only while the website is enabled."

  validation {
    condition     = alltrue([for h in var.public_site_hosts : can(regex("^[a-z0-9]([a-z0-9.-]{2,251})[a-z0-9]$", h))])
    error_message = "public_site_hosts takes bare host names (no https://, no path)."
  }
}

# ---- The public edge (STAGING): load balancer, TLS, Cloud Armor, IAP on the admin backend ----
variable "edge" {
  type = object({
    site_hosts                  = list(string) # the customer website's hosts (first = canonical)
    api_host                    = string       # the Android app's API host
    admin_host                  = string       # the Super Admin API host (IAP)
    api_rate_limit_per_minute   = optional(number, 600)
    admin_rate_limit_per_minute = optional(number, 120)
    waf_preview                 = optional(bool, false) # true = log WAF matches without blocking
  })
  default     = null
  description = "null (DEV): no load balancer; Cloud Run's own URLs. Set (STAGING): the global external ALB."

  validation {
    condition = var.edge == null || alltrue([
      for h in try(concat(var.edge.site_hosts, [var.edge.api_host, var.edge.admin_host]), []) :
      can(regex("^[a-z0-9]([a-z0-9.-]{1,251})[a-z0-9]$", h))
    ])
    error_message = "edge hosts are bare host names (no scheme, no path)."
  }
  validation {
    condition     = var.edge == null || try(length(var.edge.site_hosts) > 0, false)
    error_message = "edge.site_hosts needs at least one host."
  }
}

# ---- The one-time Super Admin bootstrap token (owner decision pending) -----------------------
variable "admin_bootstrap_secret_enabled" {
  type        = bool
  default     = false
  description = "Create the bootstrap-token secret and the migrate identity's add-version grant. Off until the owner approves the bootstrap method."
}

# ---- Who may deploy STAGING (Workload Identity condition; owner decision pending) ------------
variable "staging_deployer" {
  type = object({
    actor_id = string # the GitHub account's immutable numeric ID allowed to start a deploy
    workflow = string # the workflow file allowed to deploy, e.g. .github/workflows/deploy-staging.yml
    ref      = string # the branch it must run from, e.g. refs/heads/main
  })
  default     = null
  description = "STAGING only. Google accepts a GitHub token only for this workflow, run manually from this ref by this account."

  validation {
    condition     = var.staging_deployer == null || can(regex("^[0-9]{1,20}$", var.staging_deployer.actor_id))
    error_message = "staging_deployer.actor_id is the numeric GitHub account ID."
  }
  validation {
    condition     = var.env == "dev" || var.staging_deployer != null
    error_message = "STAGING needs staging_deployer: without it no deploy gate exists."
  }
  validation {
    condition     = var.staging_deployer == null || can(regex("^refs/heads/[A-Za-z0-9._/-]+$", var.staging_deployer.ref))
    error_message = "staging_deployer.ref is a branch ref such as refs/heads/main."
  }
  validation {
    condition     = var.staging_deployer == null || can(regex("^\\.github/workflows/[A-Za-z0-9._-]+\\.ya?ml$", var.staging_deployer.workflow))
    error_message = "staging_deployer.workflow is a path such as .github/workflows/deploy-staging.yml."
  }
}

variable "db_connections_alert_threshold" {
  type        = number
  default     = null
  description = "Alert when the database holds more connections than this for 5 minutes (null: no alert)."
}

variable "min_instances" {
  description = "Warm instances per service key (api, admin-api, jobs, media); unlisted services scale to zero."
  type        = map(number)
  default     = {}
}

variable "db_max_connections" {
  description = "PostgreSQL max_connections; null keeps the tier's default."
  type        = number
  default     = null
}

variable "referral_link_base_url" {
  description = "HTTPS base of the invite links the app offers (<base>/r/<code>, D-069); empty = no invite link."
  type        = string
  default     = ""
  validation {
    condition     = var.referral_link_base_url == "" || can(regex("^https://[A-Za-z0-9.-]+$", var.referral_link_base_url))
    error_message = "referral_link_base_url is https://<host> with no path."
  }
}

variable "play_integrity_quota_alert" {
  description = "Alert near the 10,000-a-day Play Integrity quota (off until the owner asks; no added cost by default)."
  type        = bool
  default     = false
}

variable "website_hosting" {
  description = "The customer website on Firebase Hosting under a branded domain (owner 2026-11-22): the Hosting site ID and the custom domain. null = not used."
  type = object({
    site_id       = string
    custom_domain = string
  })
  default = null
  validation {
    condition     = var.website_hosting == null || can(regex("^[a-z0-9-]{6,30}$", var.website_hosting.site_id))
    error_message = "website_hosting.site_id is 6-30 lower-case letters, digits or hyphens."
  }
}

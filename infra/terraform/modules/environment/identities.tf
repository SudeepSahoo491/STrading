# One service account per workload, each with only what it needs. No keys exist for any of them
# (the organisation forbids key creation); GitHub uses Workload Identity Federation (wif.tf).

locals {
  workloads = {
    api       = "Customer API"
    admin-api = "Super Admin API"
    jobs      = "Order jobs worker"
    media     = "Media processor and malware scanner"
    migrate   = "Database migrations"
    clamav    = "ClamAV signature mirror"
    invoker   = "Push, task and scheduler caller"
    deployer  = "GitHub Actions deployer"
  }
}

resource "google_service_account" "sa" {
  for_each     = local.workloads
  project      = var.project_id
  account_id   = "strading-${each.key}"
  display_name = "STrading ${var.env}: ${each.value}"
  depends_on   = [google_project_service.api]
}

locals {
  sa      = { for k, v in google_service_account.sa : k => v.email }
  iam_db  = { for k in ["api", "admin-api", "jobs", "media"] : k => trimsuffix(google_service_account.sa[k].email, ".gserviceaccount.com") }
  db_user = ["api", "admin-api", "jobs", "media", "migrate"]
}

# Cloud SQL: connect through the connector; the four services log in with IAM.
resource "google_project_iam_member" "sql_client" {
  for_each = toset(local.db_user)
  project  = var.project_id
  role     = "roles/cloudsql.client"
  member   = "serviceAccount:${local.sa[each.key]}"
}

resource "google_project_iam_member" "sql_instance_user" {
  for_each = local.iam_db
  project  = var.project_id
  role     = "roles/cloudsql.instanceUser"
  member   = "serviceAccount:${local.sa[each.key]}"
}

# Valkey with IAM authentication.
resource "google_project_iam_member" "valkey_user" {
  for_each = toset(["api", "admin-api"])
  project  = var.project_id
  role     = "roles/memorystore.dbConnectionUser"
  member   = "serviceAccount:${local.sa[each.key]}"
}

# The API and admin API sign their own short-lived storage URLs (IAM signBlob, F4).
resource "google_service_account_iam_member" "self_sign" {
  for_each           = toset(["api", "admin-api"])
  service_account_id = google_service_account.sa[each.key].name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:${local.sa[each.key]}"
}

# Every service writes logs and metrics.
resource "google_project_iam_member" "telemetry" {
  for_each = { for pair in setproduct(["api", "admin-api", "jobs", "media", "migrate", "clamav"], ["roles/logging.logWriter", "roles/monitoring.metricWriter"]) : "${pair[0]}-${pair[1]}" => pair }
  project  = var.project_id
  role     = each.value[1]
  member   = "serviceAccount:${local.sa[each.value[0]]}"
}

# Pub/Sub mints the push tokens as the invoker identity; Cloud Tasks' creator (the jobs worker)
# may attach it; Cloud Scheduler's agent does the same.
resource "google_service_account_iam_member" "invoker_token_pubsub" {
  service_account_id = google_service_account.sa["invoker"].name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:service-${var.project_number}@gcp-sa-pubsub.iam.gserviceaccount.com"
  depends_on         = [google_project_service.api]
}

resource "google_service_account_iam_member" "invoker_actas_jobs" {
  service_account_id = google_service_account.sa["invoker"].name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${local.sa["jobs"]}"
}

# The deleter role for the retention passes: delete, never create or overwrite.
resource "google_project_iam_custom_role" "object_deleter" {
  project     = var.project_id
  role_id     = "stradingObjectDeleter"
  title       = "STrading object deleter (retention)"
  permissions = ["storage.objects.delete", "storage.objects.get"]
}

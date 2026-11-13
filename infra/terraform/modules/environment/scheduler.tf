# The safety sweep (the jobs worker; it also re-wakes the media-processor only when an upload has
# waited, so ClamAV is never cold-started for nothing), the scanner self-test, the signature mirror and the weekly logical export.

resource "google_project_iam_custom_role" "sql_exporter" {
  project     = var.project_id
  role_id     = "stradingSqlExporter"
  title       = "STrading weekly database export"
  permissions = ["cloudsql.instances.export", "cloudsql.instances.get"]
}

resource "google_project_iam_member" "invoker_exports" {
  project = var.project_id
  role    = google_project_iam_custom_role.sql_exporter.id
  member  = "serviceAccount:${local.sa["invoker"]}"
}

locals {
  oidc_jobs = {
    jobs-sweep     = { schedule = "*/10 * * * *", target = "jobs", path = "/internal/wake" }
    media-selftest = { schedule = "30 3 * * *", target = "media", path = "/internal/selftest" }
  }
}

resource "google_cloud_scheduler_job" "oidc" {
  for_each         = local.oidc_jobs
  project          = var.project_id
  region           = var.region
  name             = each.key
  schedule         = each.value.schedule
  time_zone        = "Asia/Kolkata"
  attempt_deadline = "900s"
  retry_config {
    retry_count = 1
  }
  http_target {
    http_method = "POST"
    uri         = "${local.url[each.value.target]}${each.value.path}"
    body        = base64encode("{}")
    headers     = { "Content-Type" = "application/json" }
    oidc_token {
      service_account_email = local.sa["invoker"]
      audience              = local.url[each.value.target]
    }
  }
  depends_on = [google_project_service.api]
}

resource "google_cloud_scheduler_job" "clamav_mirror" {
  project   = var.project_id
  region    = var.region
  name      = "clamav-mirror"
  schedule  = "15 */6 * * *"
  time_zone = "Asia/Kolkata"
  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/${google_cloud_run_v2_job.clamav_mirror.id}:run"
    oauth_token {
      service_account_email = local.sa["invoker"]
    }
  }
}

resource "google_cloud_scheduler_job" "sql_export" {
  project   = var.project_id
  region    = var.region
  name      = "db-weekly-export"
  schedule  = "0 4 * * 0"
  time_zone = "Asia/Kolkata"
  http_target {
    http_method = "POST"
    uri         = "https://sqladmin.googleapis.com/v1/projects/${var.project_id}/instances/${google_sql_database_instance.pg.name}/export"
    headers     = { "Content-Type" = "application/json" }
    body = base64encode(jsonencode({
      exportContext = {
        fileType  = "SQL"
        uri       = "gs://${google_storage_bucket.b["db-exports"].name}/weekly/strading.sql.gz"
        databases = ["strading"]
        offload   = false
      }
    }))
    oauth_token {
      service_account_email = local.sa["invoker"]
    }
  }
}

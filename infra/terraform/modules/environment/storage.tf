# Private buckets: uniform access, public access prevention enforced, soft delete. Only the media
# processor can write approved and preview content, so no endpoint can skip the scan (F7).

locals {
  buckets = {
    quarantine    = { lifecycle_days = 30 } # rejected uploads kept 30 days for investigation
    approved      = { lifecycle_days = 0 }
    previews      = { lifecycle_days = 0 }
    tutorials     = { lifecycle_days = 0 } # D-155: Customer Care tutorial videos (private)
    clamav-mirror = { lifecycle_days = 0 }
    db-exports    = { lifecycle_days = 90 }
  }
}

resource "google_storage_bucket" "b" {
  for_each                    = local.buckets
  project                     = var.project_id
  name                        = "${var.project_id}-${each.key}"
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false
  soft_delete_policy {
    retention_duration_seconds = 604800
  }
  dynamic "lifecycle_rule" {
    for_each = each.value.lifecycle_days > 0 ? [each.value.lifecycle_days] : []
    content {
      condition {
        age = lifecycle_rule.value
      }
      action {
        type = "Delete"
      }
    }
  }
  depends_on = [google_project_service.api]
}

locals {
  bucket_grants = {
    api-quarantine-create  = ["quarantine", "roles/storage.objectCreator", "api"]
    api-approved-read      = ["approved", "roles/storage.objectViewer", "api"]
    api-previews-read      = ["previews", "roles/storage.objectViewer", "api"]
    admin-approved-read    = ["approved", "roles/storage.objectViewer", "admin-api"]
    admin-previews-read    = ["previews", "roles/storage.objectViewer", "admin-api"]
    # D-155: SUPER_ADMIN uploads, replaces and deletes tutorial videos through admin-api's signed
    # URLs; the customer API only signs short-lived GETs for members.
    admin-tutorials-admin = ["tutorials", "roles/storage.objectAdmin", "admin-api"]
    api-tutorials-read    = ["tutorials", "roles/storage.objectViewer", "api"]
    media-quarantine-admin = ["quarantine", "roles/storage.objectAdmin", "media"]
    media-approved-create  = ["approved", "roles/storage.objectCreator", "media"]
    media-approved-read    = ["approved", "roles/storage.objectViewer", "media"]
    media-previews-create  = ["previews", "roles/storage.objectCreator", "media"]
    media-mirror-read      = ["clamav-mirror", "roles/storage.objectViewer", "media"]
    clamav-mirror-admin    = ["clamav-mirror", "roles/storage.objectAdmin", "clamav"]
  }
}

resource "google_storage_bucket_iam_member" "grant" {
  for_each = local.bucket_grants
  bucket   = google_storage_bucket.b[each.value[0]].name
  role     = each.value[1]
  member   = "serviceAccount:${local.sa[each.value[2]]}"
}

resource "google_storage_bucket_iam_member" "jobs_delete_approved" {
  bucket = google_storage_bucket.b["approved"].name
  role   = google_project_iam_custom_role.object_deleter.id
  member = "serviceAccount:${local.sa["jobs"]}"
}

# D-156: the retention pass also deletes the preview of a retired product that nobody bought.
resource "google_storage_bucket_iam_member" "jobs_delete_previews" {
  bucket = google_storage_bucket.b["previews"].name
  role   = google_project_iam_custom_role.object_deleter.id
  member = "serviceAccount:${local.sa["jobs"]}"
}

# The weekly logical export is written by the Cloud SQL instance's own service agent.
resource "google_storage_bucket_iam_member" "sql_export" {
  bucket = google_storage_bucket.b["db-exports"].name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_sql_database_instance.pg.service_account_email_address}"
}

resource "google_artifact_registry_repository" "images" {
  project       = var.project_id
  location      = var.region
  repository_id = "strading"
  format        = "DOCKER"
  docker_config {
    immutable_tags = true
  }
  cleanup_policy_dry_run = false
  cleanup_policies {
    id     = "keep-last-10"
    action = "KEEP"
    most_recent_versions {
      keep_count = 10
    }
  }
  cleanup_policies {
    id     = "delete-older"
    action = "DELETE"
    condition {
      older_than = "2592000s"
    }
  }
  depends_on = [google_project_service.api]
}

resource "google_artifact_registry_repository_iam_member" "pull" {
  for_each   = toset(["api", "admin-api", "jobs", "media", "migrate", "clamav"])
  project    = var.project_id
  location   = var.region
  repository = google_artifact_registry_repository.images.name
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${local.sa[each.key]}"
}

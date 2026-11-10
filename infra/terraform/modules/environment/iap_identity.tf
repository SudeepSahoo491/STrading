# IAP on the admin API (D-127 item 4): only the owner's Google accounts pass. The app's Android
# OAuth client is allowed programmatic access once it exists (Google Auth Platform, created by
# the owner in the console: Google's OAuth client admin API is retired).

resource "google_iap_web_cloud_run_service_iam_member" "admins" {
  for_each               = toset(nonsensitive(var.iap_members))
  project                = var.project_id
  location               = var.region
  cloud_run_service_name = google_cloud_run_v2_service.svc["admin-api"].name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = each.value
}

resource "google_iap_settings" "admin" {
  count = var.iap_android_client_id == "" ? 0 : 1
  name  = "projects/${var.project_number}/iap_web/cloud_run-${var.region}/services/${google_cloud_run_v2_service.svc["admin-api"].name}"
  access_settings {
    oauth_settings {
      programmatic_clients = [var.iap_android_client_id]
    }
  }
}

# Identity Platform: phone OTP for customers and staff, India only (SMS cost and abuse control).
resource "google_identity_platform_config" "auth" {
  project = var.project_id
  sign_in {
    phone_number {
      enabled = true
    }
    email {
      enabled           = false # no email/password sign-in (D-044: OTP only)
      password_required = false
    }
    allow_duplicate_emails = false
  }
  sms_region_config {
    allowlist_only {
      allowed_regions = ["IN"]
    }
  }
  authorized_domains = ["localhost", "${var.project_id}.firebaseapp.com"]
  depends_on         = [google_project_service.api]
}

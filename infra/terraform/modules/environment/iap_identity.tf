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

# IAP settings (custom OAuth client, programmatic clients) are NOT managed here: the provider's
# resource also controls the OAuth client secret the owner entered in the console, and an update
# could erase it. The Android client is allowed with a field-masked API update instead
# (accessSettings.oauthSettings.programmaticClients only), recorded in the DEV report.

# Identity Platform: phone OTP for customers and staff, India only (SMS cost and abuse control).
resource "google_identity_platform_config" "auth" {
  project = var.project_id
  sign_in {
    phone_number {
      enabled = true
      # DEV only: fictional numbers with fixed codes for automated tests, no SMS is ever sent.
      test_phone_numbers = var.env == "dev" ? var.dev_test_phone_numbers : {}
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
  # Terraform owns this list: a domain added only in the Firebase console is removed by the
  # next apply. The customer website's hosts (D-133) are authorised only while it is enabled.
  # localhost is for DEV work only; STAGING authorises only Firebase's own handler domain.
  authorized_domains = concat(
    var.env == "dev" ? ["localhost"] : [],
    ["${var.project_id}.firebaseapp.com"],
    var.public_site_enabled ? var.public_site_hosts : [],
    var.public_site_enabled ? local.website_hosting_hosts : [],
    var.admin_web == null ? [] : var.admin_web.hosts,
  )
  depends_on = [google_project_service.api]
}

# D-142: Identity Platform's service agent creates the reCAPTCHA Enterprise assessments for phone
# sign-in (reCAPTCHA SMS defense). The agent itself is created once with
# `gcloud beta services identity create --service=identitytoolkit.googleapis.com`.
resource "google_project_iam_member" "identitytoolkit_agent" {
  project    = var.project_id
  role       = "roles/identitytoolkit.serviceAgent"
  member     = "serviceAccount:service-${var.project_number}@gcp-sa-identitytoolkit.iam.gserviceaccount.com"
  depends_on = [google_project_service.api]
}

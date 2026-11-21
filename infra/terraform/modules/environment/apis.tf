locals {
  apis = [
    "artifactregistry.googleapis.com",
    "billingbudgets.googleapis.com",
    "cloudkms.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "cloudscheduler.googleapis.com",
    "cloudtasks.googleapis.com",
    "compute.googleapis.com",
    "containeranalysis.googleapis.com",
    "containerscanning.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "iap.googleapis.com",
    "identitytoolkit.googleapis.com",
    "logging.googleapis.com",
    "memorystore.googleapis.com",
    "monitoring.googleapis.com",
    # D-139: Play Integrity default verdicts, Cloud-Console path (no Play Console link).
    "playintegrity.googleapis.com",
    "networkconnectivity.googleapis.com",
    "pubsub.googleapis.com",
    # D-142: Firebase phone sign-in checks the app invisibly with reCAPTCHA Enterprise (SMS defense),
    # so apps installed outside the Play Store never see a browser reCAPTCHA page.
    "recaptchaenterprise.googleapis.com",
    "firebasehosting.googleapis.com", # the branded customer website (owner 2026-11-22)
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "servicenetworking.googleapis.com",
    "sqladmin.googleapis.com",
    "sts.googleapis.com",
  ]
  # Artifact Analysis scans only promoted release candidates (STAGING), never DEV (approved plan).
  enabled_apis = var.env == "dev" ? [for api in local.apis : api if api != "containerscanning.googleapis.com"] : local.apis
}

resource "google_project_service" "api" {
  for_each           = toset(local.enabled_apis)
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

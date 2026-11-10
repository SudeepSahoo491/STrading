# Key custody (Q-042, D-127): the secrets that hold the application's encryption keys (phone,
# payment data, staff secrets, token signing) and the migration URL are encrypted at rest with a
# customer-managed key in Mumbai, rotated every 90 days. Key rings can never be deleted (Cloud
# KMS rule); key versions can only be scheduled for destruction, after a waiting period.

resource "google_kms_key_ring" "strading" {
  project    = var.project_id
  name       = "strading-${var.env}"
  location   = var.region
  depends_on = [google_project_service.api]
}

resource "google_kms_crypto_key" "secrets" {
  name            = "secrets"
  key_ring        = google_kms_key_ring.strading.id
  purpose         = "ENCRYPT_DECRYPT"
  rotation_period = "7776000s" # 90 days
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_project_service_identity" "secretmanager" {
  provider = google-beta
  project  = var.project_id
  service  = "secretmanager.googleapis.com"
}

resource "google_kms_crypto_key_iam_member" "secretmanager" {
  crypto_key_id = google_kms_crypto_key.secrets.id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = google_project_service_identity.secretmanager.member
}

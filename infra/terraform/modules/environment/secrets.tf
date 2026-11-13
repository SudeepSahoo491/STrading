# Application keys live in Secret Manager. Terraform creates the empty secrets and who may read
# them; the values are generated once by infra/scripts/seed-secrets (never in Terraform state,
# Git, images or the APK) and are never overwritten.

locals {
  app_secrets = {
    phone-encryption-key        = ["api", "admin-api"]
    phone-hmac-key              = ["api", "admin-api"]
    access-token-signing-key    = ["api"]
    payment-data-encryption-key = ["api", "admin-api"]
    payment-data-hmac-key       = ["api", "admin-api"]
    staff-secret-encryption-key = ["admin-api"]
  }
  secret_readers = merge([for name, readers in local.app_secrets : { for r in readers : "${name}/${r}" => { secret = name, reader = r } }]...)
}

resource "google_secret_manager_secret" "app" {
  for_each  = local.app_secrets
  project   = var.project_id
  secret_id = each.key
  replication {
    user_managed {
      replicas {
        location = var.region
        customer_managed_encryption {
          kms_key_name = google_kms_crypto_key.secrets.id
        }
      }
    }
  }
  labels     = { env = var.env, app = "strading" }
  depends_on = [google_kms_crypto_key_iam_member.secretmanager]
}

resource "google_secret_manager_secret_iam_member" "app" {
  for_each  = local.secret_readers
  secret_id = google_secret_manager_secret.app[each.value.secret].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${local.sa[each.value.reader]}"
}

# The one-time Super Admin bootstrap token (D-127 bootstrap delivery). The migration job's
# identity may only ADD a version (the tool never prints the token); reading is left to the
# project owner (no service may read it). The owner destroys the version after use.
# Off until the owner approves the bootstrap method (admin_bootstrap_secret_enabled).
resource "google_secret_manager_secret" "bootstrap_token" {
  count     = var.admin_bootstrap_secret_enabled ? 1 : 0
  project   = var.project_id
  secret_id = "admin-bootstrap-token"
  replication {
    user_managed {
      replicas {
        location = var.region
        customer_managed_encryption {
          kms_key_name = google_kms_crypto_key.secrets.id
        }
      }
    }
  }
  labels     = { env = var.env, app = "strading", purpose = "one-time-bootstrap" }
  depends_on = [google_kms_crypto_key_iam_member.secretmanager]
}

resource "google_secret_manager_secret_iam_member" "bootstrap_token_adder" {
  count     = var.admin_bootstrap_secret_enabled ? 1 : 0
  secret_id = google_secret_manager_secret.bootstrap_token[0].id
  role      = "roles/secretmanager.secretVersionAdder"
  member    = "serviceAccount:${local.sa["migrate"]}"
}

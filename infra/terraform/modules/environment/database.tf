# PostgreSQL 16 on a private IP only, TLS required, automated backups and point-in-time recovery,
# deletion protection. Services authenticate with IAM (no passwords); the only password is the
# built-in "postgres" login used by the migration job, generated here as an ephemeral value and
# written only through write-only arguments, so it never enters the Terraform state.

resource "google_sql_database_instance" "pg" {
  project             = var.project_id
  name                = "strading-${var.env}-pg"
  region              = var.region
  database_version    = "POSTGRES_16"
  deletion_protection = true

  settings {
    edition                     = "ENTERPRISE"
    tier                        = var.db_tier
    availability_type           = "ZONAL"
    disk_type                   = "PD_SSD"
    disk_size                   = var.db_disk_gb
    disk_autoresize             = true
    disk_autoresize_limit       = var.db_disk_limit_gb
    deletion_protection_enabled = true
    user_labels                 = { env = var.env, app = "strading" }

    location_preference {
      zone = var.zone
    }

    ip_configuration {
      ipv4_enabled                                  = false
      private_network                               = google_compute_network.vpc.id
      ssl_mode                                      = "ENCRYPTED_ONLY"
      enable_private_path_for_google_cloud_services = true
    }

    backup_configuration {
      enabled                        = true
      start_time                     = "20:30" # 02:00 IST
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = var.db_pitr_days
      backup_retention_settings {
        retained_backups = var.db_backups_retained
        retention_unit   = "COUNT"
      }
    }

    maintenance_window {
      day          = 7  # Sunday
      hour         = 21 # 02:30 IST
      update_track = "stable"
    }

    database_flags {
      name  = "cloudsql.iam_authentication"
      value = "on"
    }
    database_flags {
      name  = "log_min_duration_statement"
      value = "2000"
    }
    # Room for every service's pool at its maximum instance count (owner 2026-11-19: many
    # members uploading at once must not stall the file checker).
    dynamic "database_flags" {
      for_each = var.db_max_connections == null ? [] : [var.db_max_connections]
      content {
        name  = "max_connections"
        value = tostring(database_flags.value)
      }
    }
  }

  depends_on = [google_service_networking_connection.psa]
}

resource "google_sql_database" "strading" {
  project  = var.project_id
  instance = google_sql_database_instance.pg.name
  name     = "strading"
}

resource "google_sql_user" "iam" {
  for_each = local.iam_db
  project  = var.project_id
  instance = google_sql_database_instance.pg.name
  name     = each.value
  type     = "CLOUD_IAM_SERVICE_ACCOUNT"
}

ephemeral "random_password" "migrator" {
  length  = 40
  special = false
}

resource "google_sql_user" "postgres" {
  project             = var.project_id
  instance            = google_sql_database_instance.pg.name
  name                = "postgres"
  password_wo         = ephemeral.random_password.migrator.result
  password_wo_version = 1
}

resource "google_secret_manager_secret" "migration_url" {
  project   = var.project_id
  secret_id = "db-migration-url"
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
  depends_on = [google_kms_crypto_key_iam_member.secretmanager]
}

resource "google_secret_manager_secret_version" "migration_url" {
  secret                 = google_secret_manager_secret.migration_url.id
  secret_data_wo         = "postgresql+asyncpg://postgres:${ephemeral.random_password.migrator.result}@/strading"
  secret_data_wo_version = 1
}

resource "google_secret_manager_secret_iam_member" "migration_url" {
  secret_id = google_secret_manager_secret.migration_url.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${local.sa["migrate"]}"
}

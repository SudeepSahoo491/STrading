# Cloud Run: four services that scale to zero, plus the migration and signature-mirror jobs.
# Terraform owns configuration and identity; GitHub Actions deploys the images (ignored here),
# always by digest, after tests and scans (D-127 item 6).

locals {
  placeholder_image = "us-docker.pkg.dev/cloudrun/container/hello"
  run_names = {
    api       = "api"
    admin-api = "admin-api"
    jobs      = "jobs-worker"
    media     = "media-processor"
  }
  # Deterministic service URLs: the push token audiences and the wake URL.
  url = { for k, name in local.run_names : k => "https://${name}-${var.project_number}.${var.region}.run.app" }

  db_url = { for k, user in local.iam_db : k => "postgresql+asyncpg://${urlencode(user)}@/strading" }

  common_env = {
    STRADING_ENV                = var.env
    STRADING_LOG_JSON           = "true"
    STRADING_GCP_PROJECT_ID     = var.project_id
    STRADING_CLOUDSQL_INSTANCE  = google_sql_database_instance.pg.connection_name
    STRADING_WAKE_TOPIC_EVENTS  = google_pubsub_topic.wake["outbox-events"].name
    STRADING_WAKE_TOPIC_UPLOADS = google_pubsub_topic.wake["upload-received"].name
  }
  storage_env = {
    STRADING_STORAGE_BUCKET_QUARANTINE = google_storage_bucket.b["quarantine"].name
    STRADING_STORAGE_BUCKET_APPROVED   = google_storage_bucket.b["approved"].name
    STRADING_STORAGE_BUCKET_PREVIEWS   = google_storage_bucket.b["previews"].name
    STRADING_STORAGE_BUCKET_TUTORIALS  = google_storage_bucket.b["tutorials"].name
  }
  redis_env = {
    STRADING_REDIS_URL      = "rediss://${local.valkey_host}:6379/0"
    STRADING_REDIS_IAM_AUTH = "true"
    STRADING_REDIS_CA_PEM   = local.valkey_ca
  }
  push_env = {
    STRADING_PUSH_INVOKER_EMAILS = jsonencode([local.sa["invoker"]])
  }
  # The customer website (D-133), on the customer API only and only while enabled. Off: no
  # variable is set at all, so the backend default (website and its routes unavailable) applies.
  # The names are kept apart from the values so the for_each keys never depend on the values
  # (public Web SDK configuration, owner F9).
  public_site_env = {
    STRADING_PUBLIC_SITE_ENABLED              = "true"
    STRADING_PUBLIC_SITE_FIREBASE_API_KEY     = var.public_site_firebase_api_key
    STRADING_PUBLIC_SITE_FIREBASE_AUTH_DOMAIN = var.public_site_firebase_auth_domain
    STRADING_PUBLIC_SITE_FIREBASE_APP_ID      = var.public_site_firebase_app_id
  }
  public_site_env_names = var.public_site_enabled ? [
    "STRADING_PUBLIC_SITE_ENABLED",
    "STRADING_PUBLIC_SITE_FIREBASE_API_KEY",
    "STRADING_PUBLIC_SITE_FIREBASE_APP_ID",
    "STRADING_PUBLIC_SITE_FIREBASE_AUTH_DOMAIN",
  ] : []

  services = {
    api = {
      port = 8000, cpu = "1", memory = "1Gi", concurrency = 40, timeout = "60s", ingress = "INGRESS_TRAFFIC_ALL"
      args = []
      env = merge(local.common_env, local.storage_env, local.redis_env, {
        STRADING_SERVICE_NAME         = "api"
        STRADING_DATABASE_URL         = local.db_url["api"]
        STRADING_TRUSTED_PROXY_HOPS   = var.edge == null ? "1" : "2" # F2: 1 hop at the run.app URL; 2 only behind the external load balancer
        STRADING_STORAGE_SIGNER_EMAIL = local.sa["api"]
        STRADING_FIREBASE_PROJECT_ID  = var.firebase_project_id
        STRADING_INTEGRITY_MODE       = var.env == "dev" ? "stub" : "play"
        # D-139: the app signing certificates Key Attestation and Play Integrity must name.
        STRADING_INTEGRITY_SIGNING_CERT_SHA256 = jsonencode(var.integrity_signing_cert_sha256)
        }, var.customer_apk_download_url == "" ? {} : {
        # Owner D2 (2026-11-17): the website's download button; the customer APK only.
        STRADING_CUSTOMER_APK_DOWNLOAD_URL = var.customer_apk_download_url
        }, var.referral_link_base_url == "" ? {} : {
        # The invite link the app's Team tab copies: <base>/r/<code> opens the website's
        # registration with the code filled in (owner 2026-11-19).
        STRADING_REFERRAL_LINK_BASE_URL = var.referral_link_base_url
        }, length(local.website_hosting_hosts) == 0 ? {} : {
        # The branded website (Firebase Hosting) calls the website routes cross-origin.
        STRADING_PUBLIC_SITE_CORS_ORIGINS = jsonencode([for h in local.website_hosting_hosts : "https://${h}"])
      })
      secrets = ["phone-encryption-key", "phone-hmac-key", "access-token-signing-key", "payment-data-encryption-key", "payment-data-hmac-key"]
    }
    admin-api = {
      port = 8080, cpu = "1", memory = "1Gi", concurrency = 20, timeout = "60s", ingress = "INGRESS_TRAFFIC_ALL"
      args = ["uvicorn", "--factory", "strading.admin_api.main:create_admin_api_app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
      env = merge(local.common_env, local.storage_env, local.redis_env, {
        STRADING_SERVICE_NAME         = "admin-api"
        STRADING_DATABASE_URL         = local.db_url["admin-api"]
        STRADING_TRUSTED_PROXY_HOPS   = var.edge == null ? "1" : "2" # F2: 1 hop at the run.app URL; 2 only behind the external load balancer
        STRADING_STORAGE_SIGNER_EMAIL = local.sa["admin-api"]
        STRADING_FIREBASE_PROJECT_ID  = var.firebase_project_id
        STRADING_ADMIN_IAP_AUDIENCE   = "/projects/${var.project_number}/locations/${var.region}/services/admin-api"
        }, var.admin_web == null ? {} : {
        # The built admin web (in the image at /app/admin-web-dist), behind IAP (D-083).
        STRADING_ADMIN_WEB_DIST_DIR         = "/app/admin-web-dist"
        STRADING_ADMIN_FIREBASE_WEB_API_KEY = var.admin_web.firebase_web_api_key
        STRADING_ADMIN_FIREBASE_AUTH_DOMAIN = var.admin_web.firebase_auth_domain
        # The admin web's exact HTTPS origin(s). Behind Cloud Run the app sees plain http, so the
        # same-origin shortcut never matches the browser's https Origin (CSRF_FAILED, 2026-11-18).
        STRADING_ADMIN_ALLOWED_ORIGINS = jsonencode([for h in var.admin_web.hosts : "https://${h}"])
        # A first run with phone, two Gmail sign-ins (and the IAP account switch) and the
        # authenticator does not fit the 10-minute default (2026-11-18); 30 minutes is the maximum.
        STRADING_ADMIN_FLOW_TTL_SECONDS = "1800"
      })
      secrets = ["phone-encryption-key", "phone-hmac-key", "payment-data-encryption-key", "payment-data-hmac-key", "staff-secret-encryption-key"]
    }
    jobs = {
      port = 8080, cpu = "1", memory = "1Gi", concurrency = 4, timeout = "600s", ingress = "INGRESS_TRAFFIC_INTERNAL_ONLY"
      args = ["uvicorn", "--factory", "strading.jobs.http:create_jobs_app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
      env = merge(local.common_env, local.push_env, {
        STRADING_SERVICE_NAME        = "order-jobs"
        STRADING_DATABASE_URL        = local.db_url["jobs"]
        STRADING_PUSH_AUDIENCE       = local.url["jobs"]
        STRADING_WAKE_URL            = "${local.url["jobs"]}/internal/wake"
        STRADING_TASKS_QUEUE         = google_cloud_tasks_queue.timers.id
        STRADING_TASKS_INVOKER_EMAIL = local.sa["invoker"]
      })
      secrets = []
    }
    media = {
      port = 8080, cpu = "2", memory = "8Gi", concurrency = 1, timeout = "900s", ingress = "INGRESS_TRAFFIC_INTERNAL_ONLY"
      args = ["uvicorn", "--factory", "strading.media.http:create_media_app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
      env = merge(local.common_env, local.storage_env, local.push_env, {
        STRADING_SERVICE_NAME         = "media-processor"
        STRADING_DATABASE_URL         = local.db_url["media"]
        STRADING_PUSH_AUDIENCE        = local.url["media"]
        STRADING_CLAMAV_MIRROR_BUCKET = google_storage_bucket.b["clamav-mirror"].name
        # 2026-11-27: ClamAV published no daily signatures for over 48 h (US holiday), so the
        # 48 h default stopped every upload although the mirror held the newest release. 7 days
        # is ClamAV's own "outdated" threshold; the mirror still refreshes every 6 hours.
        STRADING_CLAMAV_MAX_SIGNATURE_AGE_HOURS = "168"
      })
      secrets = []
    }
  }
}

resource "google_cloud_run_v2_service" "svc" {
  for_each             = local.services
  project              = var.project_id
  name                 = local.run_names[each.key]
  location             = var.region
  ingress              = each.value.ingress
  deletion_protection  = true
  iap_enabled          = each.key == "admin-api"
  invoker_iam_disabled = false

  template {
    service_account                  = local.sa[each.key]
    timeout                          = each.value.timeout
    max_instance_request_concurrency = each.value.concurrency
    execution_environment            = "EXECUTION_ENVIRONMENT_GEN2"
    scaling {
      # Warm instances where the first request must not wait (the file checker loads ClamAV
      # for ~25 s, owner 2026-11-19); 0 elsewhere.
      min_instance_count = lookup(var.min_instances, each.key, 0)
      max_instance_count = var.max_instances[replace(each.key, "-", "_")]
    }
    vpc_access {
      egress = "PRIVATE_RANGES_ONLY"
      network_interfaces {
        network    = google_compute_network.vpc.id
        subnetwork = google_compute_subnetwork.run.id
      }
    }
    containers {
      image = local.placeholder_image
      args  = each.value.args
      ports {
        container_port = each.value.port
      }
      resources {
        limits            = { cpu = each.value.cpu, memory = each.value.memory }
        cpu_idle          = true
        startup_cpu_boost = true
      }
      dynamic "env" {
        for_each = each.value.env
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = toset(each.value.secrets)
        content {
          name = "STRADING_${upper(replace(env.value, "-", "_"))}"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.app[env.value].secret_id
              version = "latest"
            }
          }
        }
      }
      dynamic "env" {
        for_each = each.key == "api" ? toset(local.public_site_env_names) : toset([])
        content {
          name  = env.value
          value = local.public_site_env[env.value]
        }
      }
    }
  }

  lifecycle {
    # GitHub Actions deploys the images (by digest). The revision name is deliberately NOT
    # ignored: the deploy step stamps a name such as api-00011-dop into the service, and an
    # ignored name would make every Terraform update re-send it, which Cloud Run refuses (409).
    # Left unset here, Terraform clears it and Cloud Run generates a fresh name.
    ignore_changes = [template[0].containers[0].image, client, client_version]

    # F6: the API sizes its password-hashing pool from STRADING_CONTAINER_CPU_LIMIT and
    # STRADING_CONTAINER_MEMORY_LIMIT_MIB, whose defaults are exactly this size. Resizing the
    # api service without passing the new limits would mis-size the pool, so it fails the plan.
    precondition {
      condition     = each.key != "api" || (each.value.cpu == "1" && each.value.memory == "1Gi")
      error_message = "The api service's CPU or memory changed: also pass STRADING_CONTAINER_CPU_LIMIT and STRADING_CONTAINER_MEMORY_LIMIT_MIB (F6)."
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.app,
    google_project_iam_member.sql_client,
    google_artifact_registry_repository_iam_member.pull,
  ]
}

# The customer API is public (the app authenticates itself); the admin API admits only IAP;
# the workers admit only the invoker identity.
resource "google_cloud_run_v2_service_iam_member" "api_public" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.svc["api"].name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_cloud_run_v2_service_iam_member" "admin_iap_agent" {
  project    = var.project_id
  location   = var.region
  name       = google_cloud_run_v2_service.svc["admin-api"].name
  role       = "roles/run.invoker"
  member     = "serviceAccount:service-${var.project_number}@gcp-sa-iap.iam.gserviceaccount.com"
  depends_on = [google_project_service.api]
}

resource "google_cloud_run_v2_service_iam_member" "worker_invoker" {
  for_each = toset(["jobs", "media"])
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.svc[each.key].name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${local.sa["invoker"]}"
}

resource "google_cloud_run_v2_job" "migrate" {
  project             = var.project_id
  name                = "migrate"
  location            = var.region
  deletion_protection = true
  template {
    task_count = 1
    template {
      service_account = local.sa["migrate"]
      max_retries     = 0
      timeout         = "900s"
      vpc_access {
        egress = "PRIVATE_RANGES_ONLY"
        network_interfaces {
          network    = google_compute_network.vpc.id
          subnetwork = google_compute_subnetwork.run.id
        }
      }
      containers {
        image   = local.placeholder_image
        command = ["sh", "-c"]
        args    = ["alembic upgrade head && python -m strading.tools.cloud_db_users"]
        resources {
          limits = { cpu = "1", memory = "1Gi" }
        }
        env {
          name  = "STRADING_ENV"
          value = var.env
        }
        env {
          name  = "STRADING_GCP_PROJECT_ID"
          value = var.project_id
        }
        env {
          name  = "STRADING_CLOUDSQL_INSTANCE"
          value = google_sql_database_instance.pg.connection_name
        }
        env {
          name = "STRADING_MIGRATION_DATABASE_URL"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.migration_url.secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }
  lifecycle {
    ignore_changes = [template[0].template[0].containers[0].image, client, client_version]
  }
  depends_on = [google_secret_manager_secret_iam_member.migration_url]
}

resource "google_cloud_run_v2_job" "clamav_mirror" {
  project             = var.project_id
  name                = "clamav-mirror"
  location            = var.region
  deletion_protection = true
  template {
    task_count = 1
    template {
      service_account = local.sa["clamav"]
      max_retries     = 1
      timeout         = "1200s"
      containers {
        image   = local.placeholder_image
        command = ["python", "-m", "strading.media.clamd_runtime"]
        args    = ["update", "--bucket", google_storage_bucket.b["clamav-mirror"].name]
        resources {
          limits = { cpu = "1", memory = "2Gi" }
        }
      }
    }
  }
  lifecycle {
    ignore_changes = [template[0].template[0].containers[0].image, client, client_version]
  }
}

resource "google_cloud_run_v2_job_iam_member" "scheduler_runs_mirror" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_job.clamav_mirror.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${local.sa["invoker"]}"
}

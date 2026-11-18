# Wake-ups (F6): Pub/Sub push to the internal worker services with OIDC tokens, retries with
# backoff and dead-letter topics after 5 attempts; Cloud Tasks for timer deadlines.

locals {
  topics = {
    outbox-events = { target = "jobs", ack_seconds = 300, attempts = 5 }
    # More attempts: during an upload burst every busy instance answers 429, which counts as an
    # attempt; the work itself waits safely in the database and is claimed by a running loop.
    upload-received = { target = "media", ack_seconds = 600, attempts = 20 }
  }
}

resource "google_pubsub_topic" "wake" {
  for_each                   = local.topics
  project                    = var.project_id
  name                       = each.key
  message_retention_duration = "86400s"
  depends_on                 = [google_project_service.api]
}

resource "google_pubsub_topic" "dead" {
  for_each   = local.topics
  project    = var.project_id
  name       = "${each.key}-dead"
  depends_on = [google_project_service.api]
}

resource "google_pubsub_subscription" "push" {
  for_each                   = local.topics
  project                    = var.project_id
  name                       = "${each.key}-push"
  topic                      = google_pubsub_topic.wake[each.key].id
  ack_deadline_seconds       = each.value.ack_seconds
  message_retention_duration = "86400s"
  expiration_policy {
    ttl = ""
  }
  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "600s"
  }
  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.dead[each.key].id
    max_delivery_attempts = each.value.attempts
  }
  # The deterministic service URL, exactly what the worker expects as the token audience
  # (STRADING_PUSH_AUDIENCE) and what Cloud Scheduler uses.
  push_config {
    push_endpoint = "${local.url[each.value.target]}/internal/wake"
    oidc_token {
      service_account_email = local.sa["invoker"]
      audience              = local.url[each.value.target]
    }
  }
}

# Dead letters are kept for inspection (7 days) and alerted on (monitoring.tf).
resource "google_pubsub_subscription" "dead" {
  for_each                   = local.topics
  project                    = var.project_id
  name                       = "${each.key}-dead-inspect"
  topic                      = google_pubsub_topic.dead[each.key].id
  message_retention_duration = "604800s"
  expiration_policy {
    ttl = ""
  }
}

# Pub/Sub's service agent forwards failed messages to the dead-letter topics.
resource "google_pubsub_topic_iam_member" "dead_publisher" {
  for_each = local.topics
  project  = var.project_id
  topic    = google_pubsub_topic.dead[each.key].name
  role     = "roles/pubsub.publisher"
  member   = "serviceAccount:service-${var.project_number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}

resource "google_pubsub_subscription_iam_member" "dead_subscriber" {
  for_each     = local.topics
  project      = var.project_id
  subscription = google_pubsub_subscription.push[each.key].name
  role         = "roles/pubsub.subscriber"
  member       = "serviceAccount:service-${var.project_number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}

# Every service that commits outbox events may publish wake-ups (never read them).
resource "google_pubsub_topic_iam_member" "publisher" {
  for_each = { for pair in setproduct(keys(local.topics), ["api", "admin-api", "jobs", "media"]) : "${pair[0]}/${pair[1]}" => pair }
  project  = var.project_id
  topic    = google_pubsub_topic.wake[each.value[0]].name
  role     = "roles/pubsub.publisher"
  member   = "serviceAccount:${local.sa[each.value[1]]}"
}

resource "google_cloud_tasks_queue" "timers" {
  project  = var.project_id
  name     = "order-timers"
  location = var.region
  rate_limits {
    max_dispatches_per_second = 5
    max_concurrent_dispatches = 2
  }
  retry_config {
    max_attempts  = 5
    min_backoff   = "10s"
    max_backoff   = "300s"
    max_doublings = 4
  }
  depends_on = [google_project_service.api]
}

resource "google_cloud_tasks_queue_iam_member" "jobs_enqueue" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_tasks_queue.timers.name
  role     = "roles/cloudtasks.enqueuer"
  member   = "serviceAccount:${local.sa["jobs"]}"
}

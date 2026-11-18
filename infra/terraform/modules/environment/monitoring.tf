# Alerts by email: failures, dead letters, the scanner, the database, uptime, unexpected
# resource or permission changes, and the monthly budget (warnings, never a spending cap).

resource "google_monitoring_notification_channel" "email" {
  project      = var.project_id
  display_name = "STrading ${var.env} owner"
  type         = "email"
  labels       = { email_address = var.alert_email }
  depends_on   = [google_project_service.api]
}

locals {
  channel = [google_monitoring_notification_channel.email.name]
  log_alerts = {
    scanner = {
      title  = "Malware scanner: stale signatures, failed self-test or failed mirror update"
      filter = "jsonPayload.message=(\"clamav_signatures_stale\" OR \"clamav_selftest_failed\" OR \"clamav_mirror_update_failed\")"
    }
    worker-failures = {
      title  = "A worker wake-up or pass failed"
      filter = "jsonPayload.message=(\"order_jobs_wake_failed\" OR \"media_wake_failed\" OR \"media_worker_loop_error\")"
    }
    rejected-pushes = {
      title  = "Refused calls to an internal worker or the admin API (IAP)"
      filter = "jsonPayload.message=(\"worker.wake_rejected\" OR \"media.wake_rejected\" OR \"admin.iap_rejected\" OR \"admin.iap_account_mismatch\")"
    }
    scheduler = {
      title  = "A scheduled job failed (sweep, self-test, mirror, export)"
      filter = "resource.type=\"cloud_scheduler_job\" AND severity>=ERROR"
    }
    unexpected-changes = {
      title  = "Resource or permission created or changed outside the deployer"
      filter = "logName:\"cloudaudit.googleapis.com%2Factivity\" AND protoPayload.methodName=~\"(create|insert|SetIamPolicy|setIamPolicy)\" AND NOT protoPayload.authenticationInfo.principalEmail=(\"${local.sa["deployer"]}\") AND NOT protoPayload.authenticationInfo.principalEmail:\"gserviceaccount.com\""
    }
  }
}

resource "google_monitoring_alert_policy" "logs" {
  for_each     = local.log_alerts
  project      = var.project_id
  display_name = "[${var.env}] ${each.value.title}"
  combiner     = "OR"
  conditions {
    display_name = each.value.title
    condition_matched_log {
      filter = each.value.filter
    }
  }
  alert_strategy {
    notification_rate_limit {
      period = "3600s"
    }
    auto_close = "86400s"
  }
  notification_channels = local.channel
}

resource "google_monitoring_alert_policy" "dead_letters" {
  project      = var.project_id
  display_name = "[${var.env}] Dead-lettered wake-ups (work failed on every attempt)"
  combiner     = "OR"
  conditions {
    display_name = "Undelivered dead letters"
    condition_threshold {
      filter          = "resource.type=\"pubsub_subscription\" AND resource.labels.subscription_id=monitoring.regex.full_match(\".*-dead-inspect\") AND metric.type=\"pubsub.googleapis.com/subscription/num_undelivered_messages\""
      comparison      = "COMPARISON_GT"
      threshold_value = 0
      duration        = "0s"
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_MAX"
      }
    }
  }
  notification_channels = local.channel
}

resource "google_monitoring_alert_policy" "errors_5xx" {
  project      = var.project_id
  display_name = "[${var.env}] Server errors (5xx) on a service"
  combiner     = "OR"
  conditions {
    display_name = "5xx responses"
    condition_threshold {
      filter          = "resource.type=\"cloud_run_revision\" AND metric.type=\"run.googleapis.com/request_count\" AND metric.labels.response_code_class=\"5xx\""
      comparison      = "COMPARISON_GT"
      threshold_value = 5
      duration        = "300s"
      aggregations {
        alignment_period     = "300s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
        group_by_fields      = ["resource.label.service_name"]
      }
    }
  }
  notification_channels = local.channel
}

# Connection headroom on a small tier (db-f1-micro allows about 25). Set per environment;
# null (DEV) creates nothing.
resource "google_monitoring_alert_policy" "db_connections" {
  count        = var.db_connections_alert_threshold == null ? 0 : 1
  project      = var.project_id
  display_name = "[${var.env}] Database connections near the tier's limit"
  combiner     = "OR"
  conditions {
    display_name = "More than ${coalesce(var.db_connections_alert_threshold, 0)} connections for 5 minutes"
    condition_threshold {
      filter          = "resource.type=\"cloudsql_database\" AND metric.type=\"cloudsql.googleapis.com/database/postgresql/num_backends\""
      comparison      = "COMPARISON_GT"
      threshold_value = coalesce(var.db_connections_alert_threshold, 0)
      duration        = "300s"
      aggregations {
        alignment_period     = "60s"
        per_series_aligner   = "ALIGN_MAX"
        cross_series_reducer = "REDUCE_SUM"
      }
    }
  }
  notification_channels = local.channel
}

resource "google_monitoring_alert_policy" "database" {
  project      = var.project_id
  display_name = "[${var.env}] Database CPU or disk high"
  combiner     = "OR"
  conditions {
    display_name = "CPU above 80% for 10 minutes"
    condition_threshold {
      filter          = "resource.type=\"cloudsql_database\" AND metric.type=\"cloudsql.googleapis.com/database/cpu/utilization\""
      comparison      = "COMPARISON_GT"
      threshold_value = 0.8
      duration        = "600s"
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_MEAN"
      }
    }
  }
  conditions {
    display_name = "Disk above 80%"
    condition_threshold {
      filter          = "resource.type=\"cloudsql_database\" AND metric.type=\"cloudsql.googleapis.com/database/disk/utilization\""
      comparison      = "COMPARISON_GT"
      threshold_value = 0.8
      duration        = "300s"
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_MAX"
      }
    }
  }
  notification_channels = local.channel
}

resource "google_monitoring_uptime_check_config" "api" {
  project      = var.project_id
  display_name = "[${var.env}] Customer API live"
  timeout      = "10s"
  period       = "300s"
  http_check {
    path         = "/health/live"
    port         = 443
    use_ssl      = true
    validate_ssl = true
  }
  monitored_resource {
    type   = "uptime_url"
    labels = { project_id = var.project_id, host = trimprefix(local.url["api"], "https://") }
  }
}

resource "google_monitoring_alert_policy" "uptime" {
  project      = var.project_id
  display_name = "[${var.env}] Customer API is down"
  combiner     = "OR"
  conditions {
    display_name = "Uptime check failing"
    condition_threshold {
      filter          = "metric.type=\"monitoring.googleapis.com/uptime_check/check_passed\" AND resource.type=\"uptime_url\" AND metric.labels.check_id=\"${google_monitoring_uptime_check_config.api.uptime_check_id}\""
      comparison      = "COMPARISON_GT"
      threshold_value = 1
      duration        = "600s"
      aggregations {
        alignment_period     = "300s"
        per_series_aligner   = "ALIGN_NEXT_OLDER"
        cross_series_reducer = "REDUCE_COUNT_FALSE"
        group_by_fields      = ["resource.label.host"]
      }
    }
  }
  notification_channels = local.channel
}

resource "google_billing_budget" "monthly" {
  billing_account = var.billing_account
  display_name    = "STrading ${var.env} monthly"
  budget_filter {
    projects = ["projects/${var.project_number}"]
  }
  amount {
    specified_amount {
      currency_code = var.budget_currency
      units         = tostring(var.budget_amount)
    }
  }
  threshold_rules {
    threshold_percent = 0.5
  }
  threshold_rules {
    threshold_percent = 0.8
  }
  threshold_rules {
    threshold_percent = 1.0
  }
  threshold_rules {
    threshold_percent = 1.0
    spend_basis       = "FORECASTED_SPEND"
  }
  all_updates_rule {
    monitoring_notification_channels = local.channel
    disable_default_iam_recipients   = false
  }
  depends_on = [google_project_service.api]
}

# Play Integrity off Google Play allows 10,000 verdict decodes a day (Phase 13). Warn when an
# hour's use would exhaust that pace (400 an hour = 9,600 a day), before sign-ins start failing.
resource "google_monitoring_alert_policy" "play_integrity_quota" {
  count        = var.env != "dev" && var.play_integrity_quota_alert ? 1 : 0
  project      = var.project_id
  display_name = "[${var.env}] Play Integrity use near the daily quota"
  combiner     = "OR"
  conditions {
    display_name = "More than 400 Play Integrity calls in an hour"
    condition_threshold {
      filter          = "resource.type=\"consumed_api\" AND resource.labels.service=\"playintegrity.googleapis.com\" AND metric.type=\"serviceruntime.googleapis.com/api/request_count\""
      comparison      = "COMPARISON_GT"
      threshold_value = 400
      duration        = "0s"
      aggregations {
        alignment_period     = "3600s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
      }
    }
  }
  notification_channels = local.channel
}

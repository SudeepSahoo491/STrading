# The public edge (STAGING; approved Phase 12 design): one global external Application Load
# Balancer with Google-managed TLS, Cloud Armor in front of both public backends, and IAP on the
# admin backend. Created only when `edge` is set; DEV has none and keeps Cloud Run's own URLs.
#
#   site_hosts  -> api backend    (the customer website, D-133; off until public_site_enabled)
#   api_host    -> api backend    (the Android app's API)
#   admin_host  -> admin backend  (IAP: only the owner's Google accounts)
#   anything else (a bare IP, an unknown host) -> redirected to the first site host
#
# Cloud Run ingress is "internal + load balancer" for api and admin-api, so the run.app URLs
# refuse outside callers and every public request passes Cloud Armor (and IAP for admin).

locals {
  edge_enabled = var.edge != null
  edge_hosts   = local.edge_enabled ? distinct(concat(var.edge.site_hosts, [var.edge.api_host, var.edge.admin_host])) : []
  edge_backends = local.edge_enabled ? {
    api   = local.run_names["api"]
    admin = local.run_names["admin-api"]
  } : {}
}

resource "google_compute_global_address" "edge" {
  count      = local.edge_enabled ? 1 : 0
  project    = var.project_id
  name       = "strading-${var.env}-edge"
  ip_version = "IPV4"
  depends_on = [google_project_service.api]
}

# Serverless network endpoint groups name the Cloud Run services by name (not by resource), so
# the admin backend's ID can flow into the admin service's IAP audience without a cycle.
resource "google_compute_region_network_endpoint_group" "edge" {
  for_each              = local.edge_backends
  project               = var.project_id
  name                  = "strading-${var.env}-${each.key}-neg"
  region                = var.region
  network_endpoint_type = "SERVERLESS"
  cloud_run {
    service = each.value
  }
  depends_on = [google_project_service.api]
}

resource "google_compute_backend_service" "edge" {
  for_each              = local.edge_backends
  project               = var.project_id
  name                  = "strading-${var.env}-${each.key}"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  protocol              = "HTTPS"
  security_policy       = google_compute_security_policy.edge[0].id
  backend {
    group = google_compute_region_network_endpoint_group.edge[each.key].id
  }
  log_config {
    enable      = true
    sample_rate = each.key == "admin" ? 1.0 : 0.2 # every admin request; a fifth of the rest
  }
  dynamic "iap" {
    for_each = each.key == "admin" ? [1] : []
    content {
      # The OAuth client is the project's IAP setting, entered by the owner in the console (its
      # secret never enters Terraform state).
      enabled = true
    }
  }
}

# ---- Cloud Armor: in addition to the app's own authentication and limits, never instead ----
resource "google_compute_security_policy" "edge" {
  count       = local.edge_enabled ? 1 : 0
  project     = var.project_id
  name        = "strading-${var.env}-edge"
  description = "Per-IP rate limits and the preconfigured WAF for the STrading public edge."
  type        = "CLOUD_ARMOR"

  advanced_options_config {
    json_parsing = "STANDARD" # inspect JSON bodies field by field (fewer false positives)
    log_level    = "NORMAL"
  }

  rule {
    priority    = 1000
    description = "Admin host: at most ${var.edge.admin_rate_limit_per_minute} requests a minute per IP."
    action      = "throttle"
    match {
      expr {
        expression = "request.headers['host'].lower() == '${var.edge.admin_host}'"
      }
    }
    rate_limit_options {
      conform_action = "allow"
      exceed_action  = "deny(429)"
      enforce_on_key = "IP"
      rate_limit_threshold {
        count        = var.edge.admin_rate_limit_per_minute
        interval_sec = 60
      }
    }
  }

  rule {
    priority    = 1100
    description = "Everything else: at most ${var.edge.api_rate_limit_per_minute} requests a minute per IP."
    action      = "throttle"
    match {
      versioned_expr = "SRC_IPS_V1"
      config {
        src_ip_ranges = ["*"]
      }
    }
    rate_limit_options {
      conform_action = "allow"
      exceed_action  = "deny(429)"
      enforce_on_key = "IP"
      rate_limit_threshold {
        count        = var.edge.api_rate_limit_per_minute
        interval_sec = 60
      }
    }
  }

  rule {
    priority    = 2000
    description = "Preconfigured WAF: SQL injection, XSS, local file inclusion, remote code execution."
    action      = "deny(403)"
    preview     = var.edge.waf_preview
    match {
      expr {
        expression = join(" || ", [for set in ["sqli-v33-stable", "xss-v33-stable", "lfi-v33-stable", "rce-v33-stable"] : "evaluatePreconfiguredWaf('${set}', {'sensitivity': 1})"])
      }
    }
  }

  rule {
    priority    = 2100
    description = "Preconfigured WAF: scanners, protocol attacks, method enforcement."
    action      = "deny(403)"
    preview     = var.edge.waf_preview
    match {
      expr {
        expression = join(" || ", [for set in ["scannerdetection-v33-stable", "protocolattack-v33-stable", "methodenforcement-v33-stable"] : "evaluatePreconfiguredWaf('${set}', {'sensitivity': 1})"])
      }
    }
  }

  rule {
    priority    = 2147483647
    description = "Default: allow (the application authenticates and authorizes every request)."
    action      = "allow"
    match {
      versioned_expr = "SRC_IPS_V1"
      config {
        src_ip_ranges = ["*"]
      }
    }
  }

  depends_on = [google_project_service.api]
}

# ---- TLS, routing and the forwarding rules ----------------------------------------------------
resource "google_compute_managed_ssl_certificate" "edge" {
  count   = local.edge_enabled ? 1 : 0
  project = var.project_id
  name    = "strading-${var.env}-edge"
  managed {
    domains = local.edge_hosts # becomes ACTIVE only after each host's DNS points at the edge IP
  }
  lifecycle {
    create_before_destroy = true
  }
  depends_on = [google_project_service.api]
}

resource "google_compute_ssl_policy" "edge" {
  count           = local.edge_enabled ? 1 : 0
  project         = var.project_id
  name            = "strading-${var.env}-tls"
  profile         = "MODERN"
  min_tls_version = "TLS_1_2"
  depends_on      = [google_project_service.api]
}

resource "google_compute_url_map" "edge" {
  count   = local.edge_enabled ? 1 : 0
  project = var.project_id
  name    = "strading-${var.env}-edge"

  default_url_redirect {
    host_redirect          = var.edge.site_hosts[0]
    https_redirect         = true
    strip_query            = true
    redirect_response_code = "MOVED_PERMANENTLY_DEFAULT"
  }

  host_rule {
    hosts        = distinct(concat(var.edge.site_hosts, [var.edge.api_host]))
    path_matcher = "api"
  }
  host_rule {
    hosts        = [var.edge.admin_host]
    path_matcher = "admin"
  }
  path_matcher {
    name            = "api"
    default_service = google_compute_backend_service.edge["api"].id
  }
  path_matcher {
    name            = "admin"
    default_service = google_compute_backend_service.edge["admin"].id
  }
}

resource "google_compute_target_https_proxy" "edge" {
  count            = local.edge_enabled ? 1 : 0
  project          = var.project_id
  name             = "strading-${var.env}-edge"
  url_map          = google_compute_url_map.edge[0].id
  ssl_certificates = [google_compute_managed_ssl_certificate.edge[0].id]
  ssl_policy       = google_compute_ssl_policy.edge[0].id
}

resource "google_compute_global_forwarding_rule" "https" {
  count                 = local.edge_enabled ? 1 : 0
  project               = var.project_id
  name                  = "strading-${var.env}-https"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  ip_address            = google_compute_global_address.edge[0].id
  port_range            = "443"
  target                = google_compute_target_https_proxy.edge[0].id
}

# Plain HTTP only redirects to HTTPS; it never reaches a backend.
resource "google_compute_url_map" "http_redirect" {
  count   = local.edge_enabled ? 1 : 0
  project = var.project_id
  name    = "strading-${var.env}-http-redirect"
  default_url_redirect {
    https_redirect         = true
    strip_query            = false
    redirect_response_code = "MOVED_PERMANENTLY_DEFAULT"
  }
}

resource "google_compute_target_http_proxy" "http_redirect" {
  count   = local.edge_enabled ? 1 : 0
  project = var.project_id
  name    = "strading-${var.env}-http-redirect"
  url_map = google_compute_url_map.http_redirect[0].id
}

resource "google_compute_global_forwarding_rule" "http" {
  count                 = local.edge_enabled ? 1 : 0
  project               = var.project_id
  name                  = "strading-${var.env}-http"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  ip_address            = google_compute_global_address.edge[0].id
  port_range            = "80"
  target                = google_compute_target_http_proxy.http_redirect[0].id
}

# Only the owner's Google accounts pass IAP on the admin backend.
resource "google_iap_web_backend_service_iam_member" "admins" {
  for_each            = local.edge_enabled ? toset(nonsensitive(var.iap_members)) : toset([])
  project             = var.project_id
  web_backend_service = google_compute_backend_service.edge["admin"].name
  role                = "roles/iap.httpsResourceAccessor"
  member              = each.value
}

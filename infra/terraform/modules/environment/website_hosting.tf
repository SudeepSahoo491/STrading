# The customer website on the branded domain (owner 2026-11-22): Firebase Hosting serves the same
# static page (built by strading.tools.hosting_site), and the page calls the API directly, so
# the API keeps seeing each visitor's own address for its per-IP limits (a Hosting rewrite to
# Cloud Run would make every visitor look like Hosting). Cloud Run domain mapping is not available
# in asia-south1, and a load balancer would add a monthly cost.
#
# The custom domain needs DNS records at the domain's registrar (the owner adds them); Firebase
# then verifies the domain and issues the certificate. Terraform never changes DNS.
resource "google_firebase_hosting_site" "website" {
  count      = var.website_hosting == null ? 0 : 1
  provider   = google-beta
  project    = var.project_id
  site_id    = var.website_hosting.site_id
  depends_on = [google_project_service.api]
}

resource "google_firebase_hosting_custom_domain" "website" {
  count                 = var.website_hosting == null ? 0 : 1
  provider              = google-beta
  project               = var.project_id
  site_id               = google_firebase_hosting_site.website[0].site_id
  custom_domain         = var.website_hosting.custom_domain
  wait_dns_verification = false
}

locals {
  # Where the website is served on Hosting: the branded domain and the site's own address.
  website_hosting_hosts = var.website_hosting == null ? [] : [
    var.website_hosting.custom_domain,
    "${var.website_hosting.site_id}.web.app",
  ]
}

output "website_dns_records" {
  description = "The DNS records the owner adds at the registrar for the branded website."
  value       = var.website_hosting == null ? null : google_firebase_hosting_custom_domain.website[0].required_dns_updates
}

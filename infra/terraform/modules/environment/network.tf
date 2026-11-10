# A private network: Cloud SQL and Valkey have private addresses only and no public IP. Cloud Run
# reaches them through Direct VPC egress (private ranges only; public Google APIs go direct).

resource "google_compute_network" "vpc" {
  project                 = var.project_id
  name                    = "strading-${var.env}"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.api]
}

resource "google_compute_subnetwork" "run" {
  project                  = var.project_id
  name                     = "strading-${var.env}-run"
  region                   = var.region
  network                  = google_compute_network.vpc.id
  ip_cidr_range            = var.subnet_cidr
  private_ip_google_access = true
}

# No ingress from anywhere except Google's health-check ranges is needed: nothing listens on
# VM ports. Deny all ingress explicitly (defence in depth over the implied deny).
resource "google_compute_firewall" "deny_all_ingress" {
  project   = var.project_id
  name      = "strading-${var.env}-deny-ingress"
  network   = google_compute_network.vpc.id
  direction = "INGRESS"
  priority  = 65000
  deny {
    protocol = "all"
  }
  source_ranges = ["0.0.0.0/0"]
}

resource "google_compute_global_address" "psa" {
  project       = var.project_id
  name          = "strading-${var.env}-psa"
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  address       = var.psa_prefix
  prefix_length = 20
  network       = google_compute_network.vpc.id
}

resource "google_service_networking_connection" "psa" {
  network                 = google_compute_network.vpc.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.psa.name]
}

# Lets Memorystore create its private endpoint in this subnet (Private Service Connect).
resource "google_network_connectivity_service_connection_policy" "memorystore" {
  project       = var.project_id
  name          = "strading-${var.env}-memorystore"
  location      = var.region
  service_class = "gcp-memorystore"
  network       = google_compute_network.vpc.id
  psc_config {
    subnetworks = [google_compute_subnetwork.run.id]
  }
}

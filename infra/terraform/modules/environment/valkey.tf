# Memorystore for Valkey: managed, private endpoint only, TLS (server authentication) and IAM
# authentication. It holds rate-limit counters and short-lived nonces only (no persistence).

resource "google_memorystore_instance" "valkey" {
  project                     = var.project_id
  instance_id                 = "strading-${var.env}-valkey"
  location                    = var.region
  mode                        = "CLUSTER_DISABLED"
  node_type                   = "SHARED_CORE_NANO"
  shard_count                 = 1
  replica_count               = 0
  engine_version              = "VALKEY_8_0"
  authorization_mode          = "IAM_AUTH"
  transit_encryption_mode     = "SERVER_AUTHENTICATION"
  deletion_protection_enabled = true
  labels                      = { env = var.env, app = "strading" }

  desired_auto_created_endpoints {
    network    = google_compute_network.vpc.id
    project_id = var.project_id
  }

  persistence_config {
    mode = "DISABLED"
  }

  depends_on = [google_network_connectivity_service_connection_policy.memorystore]
}

locals {
  valkey_host = google_memorystore_instance.valkey.endpoints[0].connections[0].psc_auto_connection[0].ip_address
  valkey_ca   = join("\n", flatten([for ca in google_memorystore_instance.valkey.managed_server_ca : [for c in ca.ca_certs : c.certificates]]))
}

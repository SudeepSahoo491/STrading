output "service_urls" {
  value = local.url
}

output "cloudsql_connection_name" {
  value = google_sql_database_instance.pg.connection_name
}

output "artifact_registry" {
  value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "workload_identity_provider" {
  value = google_iam_workload_identity_pool_provider.github.name
}

output "deployer_service_account" {
  value = local.sa["deployer"]
}

output "app_secrets_to_seed" {
  value = keys(local.app_secrets)
}

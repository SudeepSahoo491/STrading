# GitHub Actions deploys with short-lived credentials (Workload Identity Federation); no
# service-account key exists anywhere (D-127 item 6). Only this repository, and only the agreed
# ref (DEV: develop) or GitHub environment (STAGING: "staging", owner approval), may deploy.

resource "google_iam_workload_identity_pool" "github" {
  project                   = var.project_id
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
  depends_on                = [google_project_service.api]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-actions"
  display_name                       = "GitHub Actions OIDC"
  attribute_mapping = {
    "google.subject"        = "assertion.sub"
    "attribute.repository"  = "assertion.repository"
    "attribute.ref"         = "assertion.ref"
    "attribute.environment" = "assertion.environment"
  }
  # DEV: any workflow run on the deploy ref. STAGING: GitHub Free can't require reviewers on a
  # private repository, so Google enforces the gate itself: only the one deploy workflow, from
  # the release ref, started by hand (workflow_dispatch) by the owner's own account.
  attribute_condition = var.env == "dev" ? "assertion.repository == '${var.github_repository}' && assertion.ref == '${var.github_deploy_ref}'" : join(" && ", [
    "assertion.repository == '${var.github_repository}'",
    "assertion.ref == '${var.staging_deployer.ref}'",
    "assertion.workflow_ref == '${var.github_repository}/${var.staging_deployer.workflow}@${var.staging_deployer.ref}'",
    "assertion.event_name == 'workflow_dispatch'",
    "assertion.actor_id == '${var.staging_deployer.actor_id}'",
  ])
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "deployer_wif" {
  service_account_id = google_service_account.sa["deployer"].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repository}"
}

# Deploy revisions and run the migration job; push images; act as the runtime identities.
resource "google_project_iam_member" "deployer" {
  # STAGING also reads Artifact Analysis results: deploy-staging.yml refuses a promoted image with
  # a fixable critical or high finding. Read-only; DEV has no Artifact Analysis.
  for_each = toset(var.env == "dev" ? ["roles/run.developer"] : ["roles/run.developer", "roles/containeranalysis.occurrences.viewer"])
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${local.sa["deployer"]}"
}

resource "google_artifact_registry_repository_iam_member" "deployer_push" {
  project    = var.project_id
  location   = var.region
  repository = google_artifact_registry_repository.images.name
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${local.sa["deployer"]}"
}

resource "google_service_account_iam_member" "deployer_actas" {
  for_each           = toset(["api", "admin-api", "jobs", "media", "migrate", "clamav"])
  service_account_id = google_service_account.sa[each.key].name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${local.sa["deployer"]}"
}

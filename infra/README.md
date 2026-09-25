# infra/ — Infrastructure and deployment config (no secrets)

- `local/`: local-only development scaffolding (Firebase Auth emulator image). Used by the
  root `compose.yaml`. Never used for any cloud environment.
- Terraform for dev/staging/prod (D-021) arrives in **Phase 12**, and nothing is applied
  until the owner explicitly authorizes cloud work. No secret values are ever stored here.

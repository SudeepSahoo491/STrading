# STrading

A secure Android marketplace for legitimately licensable digital products. It is a
marketplace, not an investment platform. The backend is the only authority; the apps are
untrusted clients.

- **Specification:** `STrading.pdf` (kept locally, never committed) distilled into [docs/](docs/).
  Start with [CLAUDE.md](CLAUDE.md) and [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).
- **Status:** Phase 2 (database foundation and ledger primitives) built on top of Phase 1. No business features yet.

## Repository layout (D-001)

| Path | Contents |
|---|---|
| `docs/` | Specification and design documents |
| `backend/` | FastAPI services (`api` now; `admin-api` and workers later) sharing the `strading` package |
| `mobile/` | Flutter Android app (Phase 11, reserved) |
| `admin-web/` | Admin web frontend (Phase 10, reserved) |
| `infra/` | Local emulator scaffolding; Terraform from Phase 12 (no secrets) |
| `scripts/` | Developer tooling (secret scan) |

## Run the local API (one command)

Prerequisite: Docker Desktop with the engine running.

```sh
docker compose up --build -d
```

This starts PostgreSQL 16 and Redis, applies the database migrations (one-shot `migrate`
service), creates local-only authentication keys on first start (one-shot `local-keys`
service, stored in the `local-keys` Docker volume, never in the repository), and starts the
API on `127.0.0.1` only. The API connects as the least-privilege `strading_api` user and uses
local test doubles for Firebase (emulator tokens) and Play Integrity (stub), which settings
refuse outside local/test. Check it:

```sh
curl http://127.0.0.1:8000/health/ready
# {"success":true,"data":{"status":"ready"},"request_id":"REQ-..."}
```

Interactive docs (local only): http://127.0.0.1:8000/docs. Stop with `docker compose down`
(add `-v` to also delete the local database and the local keys; they belong together,
because stored phone numbers are encrypted with those keys).

Emulators for later phases (GCS on `:4443`, Firebase Auth on `:9099`, offline `demo-` project):

```sh
docker compose --profile emulators up --build -d
```

## Backend development

Prerequisites: [uv](https://docs.astral.sh/uv/) (it provides Python 3.12 for the project).

```sh
cd backend
uv sync                                   # create .venv from the lockfile
uv run pytest                             # unit tests + integration tests (need Docker)
uv run ruff format --check . && uv run ruff check .
uv run mypy                               # strict type checking
uv run bandit -c pyproject.toml -r src migrations   # SAST
uv run python -m strading.tools.export_openapi   # regenerate openapi/api-v1.json
```

Database migrations (Alembic, schemas `core`, `ledger`, `audit`, `ops`):

```sh
uv run --env-file .env.local alembic upgrade head      # apply
uv run --env-file .env.local alembic downgrade -1      # step back
uv run --env-file .env.local alembic upgrade head --sql  # print SQL for review
```

Outbox dispatcher (local logging publisher): `uv run --env-file .env.local python -m strading.ops.dispatch_outbox --once`

Run the API outside Docker against the compose databases:

```sh
cp .env.example .env.local                # git-ignored; local placeholder values only
# Reuse the compose stack's local keys, so both APIs read the same local database correctly:
# (Git Bash on Windows: prefix with MSYS_NO_PATHCONV=1 so the container path is kept.)
docker compose run --rm --no-deps -T local-keys cat /app/local-keys/keys.env >> .env.local
uv run --env-file .env.local uvicorn --factory strading.api.main:create_api_app --reload --no-access-log
```

Without the compose stack, `uv run --env-file .env.local python -m strading.tools.local_keys`
appends new local-only keys to `.env.local` instead (never with a database that already
holds data encrypted with other keys).

Integration tests start real PostgreSQL 16 and Redis containers (testcontainers). Without
Docker they are skipped with an explicit reason; CI sets `STRADING_REQUIRE_INTEGRATION=1`
so they can never be silently skipped there.

## Security tooling

- **Secret scan:** `scripts/secret-scan.sh` (Git Bash) or `scripts/secret-scan.ps1`
  (PowerShell). It runs gitleaks from Docker over the Git history and the working tree.
- **Pre-commit hooks** (formatting, lint, types, private-key detection, gitleaks):
  `uv run --project backend pre-commit install` from the repository root.
- **CI** ([.github/workflows/backend-ci.yml](.github/workflows/backend-ci.yml)): lint, type
  check, tests with real PostgreSQL/Redis, OpenAPI drift check, pip-audit, bandit, semgrep,
  image build and gitleaks. It runs only after the owner connects a GitHub remote.

## Rules that never change

- No secrets in code, docs, commits, images or config. Production secrets live in Google
  Secret Manager / KMS. Local development uses emulators and placeholder values only.
- `STrading.pdf` and `docs/reference/little_ui_example/` are never committed.
- No cloud resources, deployments or APKs without the owner's explicit instruction.

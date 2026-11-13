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
| `backend/` | FastAPI services and workers (`api`, the P4 `media-processor`; `admin-api` later) sharing the `strading` package |
| `mobile/` | Flutter Android app (Phase 11, reserved) |
| `admin-web/` | Admin web frontend (Phase 10, reserved) |
| `infra/` | Local emulator and ClamAV configuration; Terraform from Phase 12 (no secrets) |
| `scripts/` | Developer tooling (secret scan, staged P4 media verification) |

## Run the local stack

Prerequisite: Docker Desktop with the engine running. Two commands (D-047 item 21):

```sh
docker compose up --build -d                  # API, database and emulators only
docker compose --profile media up --build -d  # the complete P4 media pipeline
```

- `docker compose up` starts the API, the database (PostgreSQL 16 with migrations), Redis
  and the emulators (Cloud Storage on `:4443`, Firebase Auth on `:9099`, offline `demo-`
  project). Upload URLs are issued, but uploaded files are not processed.
- `docker compose --profile media up --build -d` also starts ClamAV and the
  `media-processor` worker, which validates, scans, fingerprints and previews uploads.
  ClamAV needs about 1.5–2 GB of memory and refreshes its signatures when online.

The default command starts PostgreSQL 16 and Redis, applies the database migrations (one-shot `migrate`
service), creates local-only authentication and URL-signing keys on first start (one-shot
`local-keys` service, stored in the `local-keys` Docker volume, never in the repository), and starts the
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

The storage emulator enforces no access control, so it proves nothing about bucket privacy;
real private Cloud Storage with signed access is verified in P12 (Q-041). Nothing is
processed or uploadable until the owner publishes the `uploads.rules` and consent policies
(D-048, Q-040); tests publish explicit test policies.

P4 verification with the media profile enabled, in explicit stages (the same stages run in
CI; Git Bash works on Windows):

```sh
scripts/verify-p4-media.sh start        # a. start the stack with the media profile
scripts/verify-p4-media.sh wait-clamav  # b. wait until ClamAV is healthy
scripts/verify-p4-media.sh wait-worker  # c. wait for API readiness and the polling worker
scripts/verify-p4-media.sh test         # d. the media E2E tests
scripts/verify-p4-media.sh diagnose     # e. on failure: worker logs, event-consumption and upload state
scripts/verify-p4-media.sh down         # f. remove the containers (volumes are kept)
scripts/verify-p4-media.sh all          # a-d, then e on failure, then f
```

With the stack already running, stage d alone is
`cd backend && STRADING_E2E_BASE_URL=http://127.0.0.1:8000 uv run pytest tests/e2e -m media_e2e`.
On a machine with little memory, build the images one at a time first:
`COMPOSE_PARALLEL_LIMIT=1 docker compose --profile media build`.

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

Integration tests start real PostgreSQL 16, Redis, storage-emulator and ClamAV containers
(testcontainers). Without Docker they are skipped with an explicit reason; CI sets
`STRADING_REQUIRE_INTEGRATION=1` so they can never be silently skipped there. Video and
audio fingerprint tests need `ffmpeg` and `fpcalc` (CI installs them and sets
`STRADING_REQUIRE_MEDIA_TOOLS=1`). Where the host antivirus blocks the EICAR test file
(for example Microsoft Defender), the EICAR tests skip locally and run in CI and in the
media containers.

Media-processor outside Docker (needs ClamAV, the storage emulator, ffmpeg and fpcalc):
`uv sync --extra media`, then `uv run python -m strading.media.worker`.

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

## Super Admin app (Phase 11A)

`super-admin-mobile/` is a separate Android app for the Super Admin (D-083 item 4, D-105, D-106), never part of the consumer APK. See its [README](super-admin-mobile/README.md).

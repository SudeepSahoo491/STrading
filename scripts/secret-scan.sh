#!/usr/bin/env bash
# Scan the repository for secrets with gitleaks (Docker image; nothing installed locally).
#   1. git history (every commit)   2. the working tree (catches uncommitted files)
# Findings are redacted in the output. Exit code 1 means a leak was found.
set -euo pipefail
# Git Bash on Windows rewrites "/repo/..." arguments into Windows paths; disable that.
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/.."
IMAGE="zricethezav/gitleaks:v8.30.1"
ROOT="$(pwd -W 2>/dev/null || pwd)"
docker run --rm -v "${ROOT}:/repo" "${IMAGE}" git /repo --config /repo/.gitleaks.toml --redact --verbose --exit-code 1
docker run --rm -v "${ROOT}:/repo" "${IMAGE}" dir /repo --config /repo/.gitleaks.toml --redact --verbose --exit-code 1

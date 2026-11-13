#!/usr/bin/env bash
# Scan the repository for secrets with gitleaks (Docker image; nothing installed locally).
#   1. git history (every commit): strict .gitleaks.toml, no exceptions
#   2. the working tree (catches uncommitted files): .gitleaks.worktree.toml, which only
#      additionally ignores backend/.env.local (local development keys), and only while that
#      file is git-ignored and untracked; otherwise the strict config is used.
# Findings are redacted in the output. Exit code 1 means a leak was found.
set -euo pipefail
# Git Bash on Windows rewrites "/repo/..." arguments into Windows paths; disable that.
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/.."
IMAGE="zricethezav/gitleaks:v8.30.1"
ROOT="$(pwd -W 2>/dev/null || pwd)"
LOCAL_KEYS="backend/.env.local"

docker run --rm -v "${ROOT}:/repo" "${IMAGE}" git /repo --config /repo/.gitleaks.toml --redact --verbose --exit-code 1

WORKTREE_CONFIG=".gitleaks.worktree.toml"
if git ls-files --error-unmatch "${LOCAL_KEYS}" >/dev/null 2>&1 || ! git check-ignore -q "${LOCAL_KEYS}"; then
  echo "${LOCAL_KEYS} is tracked or not git-ignored: scanning the working tree strictly." >&2
  WORKTREE_CONFIG=".gitleaks.toml"
fi
docker run --rm -v "${ROOT}:/repo" "${IMAGE}" dir /repo --config "/repo/${WORKTREE_CONFIG}" --redact --verbose --exit-code 1

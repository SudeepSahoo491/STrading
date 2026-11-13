#!/usr/bin/env bash
# P4 verification with the media profile enabled (owner clarification, D-047 item 21).
#
# Explicit stages, each short enough to run on its own:
#   scripts/verify-p4-media.sh start        # a. start the stack with the media profile
#   scripts/verify-p4-media.sh wait-clamav  # b. wait until ClamAV is healthy
#   scripts/verify-p4-media.sh wait-worker  # c. wait until the API is ready and the worker polls
#   scripts/verify-p4-media.sh test         # d. run the media E2E tests (tests/e2e)
#   scripts/verify-p4-media.sh diagnose     # e. worker logs + event-consumption and upload state
#   scripts/verify-p4-media.sh down         # f. remove the containers (volumes are kept)
#   scripts/verify-p4-media.sh all          # a-d, then e on failure, then f
#
# Nothing here changes the tests or their timeouts; a failing stage exits non-zero.
set -euo pipefail
export MSYS_NO_PATHCONV=1  # Git Bash on Windows: keep container paths as written
cd "$(dirname "$0")/.."

COMPOSE=(docker compose --profile media)
API_URL="${STRADING_E2E_BASE_URL:-http://127.0.0.1:8000}"
CLAMAV_WAIT_SECONDS="${CLAMAV_WAIT_SECONDS:-900}"
WORKER_WAIT_SECONDS="${WORKER_WAIT_SECONDS:-300}"

stage() { printf '\n==> %s\n' "$*"; }

start() {
  stage "a. start the media profile"
  "${COMPOSE[@]}" up --build -d
  "${COMPOSE[@]}" ps
}

wait_clamav() {
  stage "b. wait for ClamAV health (up to ${CLAMAV_WAIT_SECONDS}s)"
  local container status elapsed=0
  container="$("${COMPOSE[@]}" ps -q clamav)"
  [ -n "$container" ] || { echo "clamav is not running"; return 1; }
  while :; do
    status="$(docker inspect -f '{{.State.Health.Status}}' "$container")"
    [ "$status" = "healthy" ] && { echo "ClamAV healthy after ${elapsed}s"; return 0; }
    [ "$elapsed" -ge "$CLAMAV_WAIT_SECONDS" ] && { echo "ClamAV not healthy: $status"; return 1; }
    sleep 10; elapsed=$((elapsed + 10))
  done
}

wait_worker() {
  stage "c. wait for API readiness and the media worker (up to ${WORKER_WAIT_SECONDS}s)"
  local elapsed=0 container
  while ! curl -fsS "${API_URL}/health/ready" > /dev/null 2>&1; do
    [ "$elapsed" -ge "$WORKER_WAIT_SECONDS" ] && { echo "API not ready"; return 1; }
    sleep 5; elapsed=$((elapsed + 5))
  done
  echo "API ready"
  while :; do
    container="$("${COMPOSE[@]}" ps -q media-processor)"
    if [ -n "$container" ] && [ "$(docker inspect -f '{{.State.Running}}' "$container")" = "true" ] \
      && "${COMPOSE[@]}" logs media-processor 2>/dev/null | grep -q '"media_worker_started"'; then
      echo "media-processor running and polling"
      return 0
    fi
    [ "$elapsed" -ge "$WORKER_WAIT_SECONDS" ] && { echo "media-processor not ready"; return 1; }
    sleep 5; elapsed=$((elapsed + 5))
  done
}

run_tests() {
  stage "d. media E2E tests"
  (cd backend && STRADING_E2E_BASE_URL="$API_URL" uv run pytest tests/e2e -m media_e2e -v -rA)
}

diagnose() {
  stage "e. diagnostics: media-processor logs"
  "${COMPOSE[@]}" logs --no-color --tail 80 media-processor || true
  stage "e. diagnostics: event consumption and upload state"
  "${COMPOSE[@]}" exec -T postgres psql -U strading -d strading -c \
    "SELECT consumer, status, attempts, last_error_type, count(*) FROM ops.event_consumptions GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3;" \
    -c "SELECT purpose, status, rejection_reason, count(*) FROM core.uploads GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;" \
    -c "SELECT count(*) AS unconsumed_upload_events FROM ops.media_events e WHERE NOT EXISTS (SELECT 1 FROM ops.event_consumptions c WHERE c.event_id = e.id);" \
    || true
}

down() {
  stage "f. clean up containers (volumes kept; add -v manually to delete local data)"
  "${COMPOSE[@]}" down
}

case "${1:-all}" in
  start) start ;;
  wait-clamav) wait_clamav ;;
  wait-worker) wait_worker ;;
  test) run_tests ;;
  diagnose) diagnose ;;
  down) down ;;
  all)
    status=0
    { start && wait_clamav && wait_worker && run_tests; } || status=$?
    [ "$status" -eq 0 ] || diagnose
    down
    exit "$status"
    ;;
  *) echo "usage: $0 [start|wait-clamav|wait-worker|test|diagnose|down|all]" >&2; exit 2 ;;
esac

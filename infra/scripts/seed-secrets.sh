#!/usr/bin/env bash
# Generate the application keys once and store them in Secret Manager (D-127).
#
#   infra/scripts/seed-secrets.sh <project-id>
#
# * Each value is generated in memory (Python `secrets` / `cryptography`) inside a throwaway
#   container and piped straight into `gcloud secrets versions add --data-file=-`: it never
#   touches a file, the terminal, Git, Terraform state or an image.
# * A secret that already has an enabled version is never touched: keys are never overwritten
#   (replacing a key would make existing encrypted data unreadable).
set -euo pipefail

PROJECT="${1:?usage: seed-secrets.sh <project-id>}"
GCLOUD="${GCLOUD:-gcloud}"
IMAGE="${SEED_IMAGE:-python:3.12.14-slim}"

generate() {
  # $1 = kind: key32 (base64 of 32 random bytes) or ec-p256 (PEM private key)
  docker run --rm -i "$IMAGE" sh -c '
    if [ "$0" = "ec-p256" ]; then
      pip install --quiet --disable-pip-version-check "cryptography>=44" >/dev/null 2>&1
      python -c "
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
key = ec.generate_private_key(ec.SECP256R1())
import sys
sys.stdout.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode())
"
    else
      python -c "import base64, secrets, sys; sys.stdout.write(base64.b64encode(secrets.token_bytes(32)).decode())"
    fi' "$1"
}

seed() {
  local name="$1" kind="$2"
  if [ -n "$("$GCLOUD" secrets versions list "$name" --project="$PROJECT" --filter="state=ENABLED" --limit=1 --format='value(name)')" ]; then
    echo "skip  $name (already has a value; never overwritten)"
    return
  fi
  generate "$kind" | "$GCLOUD" secrets versions add "$name" --project="$PROJECT" --data-file=- --quiet >/dev/null
  echo "added $name"
}

seed phone-encryption-key key32
seed phone-hmac-key key32
seed payment-data-encryption-key key32
seed payment-data-hmac-key key32
seed staff-secret-encryption-key key32
seed access-token-signing-key ec-p256

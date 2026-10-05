"""Generate local-only authentication keys (local development and tests only).

    docker compose up --build -d          # runs this automatically (one-shot local-keys service)
    uv run --env-file .env.local python -m strading.tools.local_keys   # API run on the host

Writes, only if each is missing (existing keys are never replaced, because replacing the
phone keys would orphan every stored phone):

* ``STRADING_PHONE_ENCRYPTION_KEY`` and ``STRADING_PHONE_HMAC_KEY``: 32 random bytes each;
* ``STRADING_ACCESS_TOKEN_SIGNING_KEY``: a new EC P-256 private key (PEM, one line);
* ``STRADING_STORAGE_SIGNING_KEY``: a new RSA-2048 private key (PEM, one line) that signs
  upload and preview URLs for the local storage emulator (P4, D-047). The cloud signs with IAM
  signBlob instead (P12).
* ``STRADING_PAYMENT_DATA_ENCRYPTION_KEY`` and ``STRADING_PAYMENT_DATA_HMAC_KEY``: 32 random
  bytes each, protecting sellers' payment details (P6, D-062). Never replaced once written.
* ``STRADING_STAFF_SECRET_ENCRYPTION_KEY``: 32 random bytes protecting staff authenticator
  secrets and deriving the admin CSRF key (P10, D-087). Never replaced once written.

Where the keys live:
* **Docker Compose:** a named volume (``local-keys``), created on first start. The keys never
  touch the repository. ``docker compose down -v`` deletes them with the local database.
* **API on the host:** the git-ignored ``backend/.env.local`` (default ``--env-file``).

These keys protect local test data only. They are never used in the cloud, where keys come
from Secret Manager and Cloud KMS (P12). The tool refuses to run unless ``STRADING_ENV`` is
``local`` or ``test``, creates the file readable by its owner only (where the OS supports
it) and never prints key values.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from strading.auth.phone import generate_key
from strading.auth.tokens import generate_signing_key_pem
from strading.storage.signing import generate_rsa_signing_key_pem

DEFAULT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env.local"
ALLOWED_ENVIRONMENTS = frozenset({"local", "test"})
KEYS = (
    "STRADING_PHONE_ENCRYPTION_KEY",
    "STRADING_PHONE_HMAC_KEY",
    "STRADING_ACCESS_TOKEN_SIGNING_KEY",
    "STRADING_STORAGE_SIGNING_KEY",
    # P6: sellers' bank account numbers and UPI IDs (encryption) and duplicate detection (HMAC).
    "STRADING_PAYMENT_DATA_ENCRYPTION_KEY",
    "STRADING_PAYMENT_DATA_HMAC_KEY",
    # P10: staff authenticator secrets (AES-256-GCM) and the admin CSRF key derivation.
    "STRADING_STAFF_SECRET_ENCRYPTION_KEY",
)
_PEM_KEYS = {
    "STRADING_ACCESS_TOKEN_SIGNING_KEY": generate_signing_key_pem,
    "STRADING_STORAGE_SIGNING_KEY": generate_rsa_signing_key_pem,
}


def _existing_names(path: Path) -> set[str]:
    if not path.exists():
        return set()
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, _ = line.partition("=")
        if separator and not name.lstrip().startswith("#"):
            names.add(name.strip())
    return names


def _value(name: str) -> str:
    if name in _PEM_KEYS:
        # One line, quoted, with literal "\n": read by uv, Compose and POSIX sh alike.
        return '"' + _PEM_KEYS[name]().strip().replace("\n", "\\n") + '"'
    return generate_key()


def ensure_local_keys(path: Path) -> list[str]:
    """Append the missing keys to ``path``; returns the names that were added."""
    missing = [name for name in KEYS if name not in _existing_names(path)]
    if missing:
        lines = ["", "# Local-only auth keys (strading.tools.local_keys). Never use elsewhere."]
        lines += [f"{name}={_value(name)}" for name in missing]
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(descriptor, "a", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines) + "\n")
    return missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    args = parser.parse_args(argv)
    if os.environ.get("STRADING_ENV") not in ALLOWED_ENVIRONMENTS:
        sys.stderr.write("Refusing to run: STRADING_ENV must be 'local' or 'test'.\n")
        return 2
    added = ensure_local_keys(args.env_file)
    sys.stdout.write(
        f"{args.env_file}: added {', '.join(added)}\n"
        if added
        else f"{args.env_file}: keys present\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

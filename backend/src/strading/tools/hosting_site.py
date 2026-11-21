"""Publish the customer website to Firebase Hosting on the branded domain (owner 2026-11-22).

    python -m strading.tools.hosting_site --site strading-staging-web \
        --api https://api-1059947366395.asia-south1.run.app \
        --auth-domain strading-staging-uniqueid.firebaseapp.com [--dry-run]

The page and its assets are the same files the API serves (``strading.public_site``); only the
``strading-api`` meta tag names the API, so the page calls it directly (CORS, no cookies) and the
API keeps each visitor's own address for its per-IP limits. Every response carries the same
security headers as the API-served page, with the API added to ``connect-src``. ``/r/<code>``
(invite links) serves the page, which reads the code from its own address.

Upload uses the Firebase Hosting REST API (create a version, upload the gzipped files, finalize,
release) with the caller's gcloud access token. Nothing secret is published: the page holds only
public Firebase web identifiers, fetched from the API at run time.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import subprocess  # nosec B404 - runs gcloud for the operator's own access token
import sys
import urllib.request
from importlib import resources
from typing import Any, Final

from strading.api.routes.public_site import (
    _GOOGLE_CONNECT,
    _RECAPTCHA_CONNECT,
    _RECAPTCHA_FRAMES,
    _RECAPTCHA_SCRIPTS,
    FIREBASE_SDK,
)

HOSTING: Final = "https://firebasehosting.googleapis.com/v1beta1"
ASSETS: Final = ("site.css", "site.js", "app-icon.png")
_ORIGIN = re.compile(r"^https://[a-z0-9.-]+$")


def csp(api: str, auth_domain: str) -> str:
    directives = [
        "default-src 'none'",
        f"script-src 'self' {FIREBASE_SDK} {' '.join(_RECAPTCHA_SCRIPTS)}",
        "style-src 'self'",
        "img-src 'self'",
        f"connect-src 'self' {api} {' '.join((*_GOOGLE_CONNECT, *_RECAPTCHA_CONNECT))}",
        f"frame-src {' '.join((*_RECAPTCHA_FRAMES, f'https://{auth_domain}'))}",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
        "object-src 'none'",
        "manifest-src 'none'",
    ]
    return "; ".join(directives)


def files(api: str) -> dict[str, bytes]:
    """The published paths and their contents."""
    package = resources.files("strading.public_site")
    page = package.joinpath("index.html").read_text("utf-8")
    marker = '<meta name="strading-api" content="">'
    if page.count(marker) != 1:
        raise RuntimeError("index.html has no single strading-api meta tag")
    page = page.replace(marker, f'<meta name="strading-api" content="{api}">')
    out = {"/index.html": page.encode("utf-8")}
    for name in ASSETS:
        out[f"/site/{name}"] = package.joinpath(name).read_bytes()
    return out


def config(api: str, auth_domain: str) -> dict[str, Any]:
    security = {
        "Content-Security-Policy": csp(api, auth_domain),
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin",
        "X-Frame-Options": "DENY",
        "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
        "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    }
    return {
        "headers": [
            {"glob": "**", "headers": {**security, "Cache-Control": "no-cache"}},
            {"glob": "/site/**", "headers": {**security, "Cache-Control": "public, max-age=3600"}},
        ],
        "rewrites": [{"glob": "/r/**", "path": "/index.html"}],
        "cleanUrls": False,
        "trailingSlashBehavior": "REMOVE",
    }


def _token() -> str:
    result = subprocess.run(
        ["gcloud", "auth", "print-access-token"],  # noqa: S607 - the operator's gcloud
        capture_output=True,
        text=True,
        check=True,
        shell=sys.platform == "win32",  # gcloud is a .cmd on Windows
    )
    return result.stdout.strip()


def _call(
    method: str, url: str, token: str, project: str, body: Any = None, raw: bytes | None = None
) -> Any:
    data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    request = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - fixed https host
    request.add_header("Authorization", f"Bearer {token}")
    request.add_header("x-goog-user-project", project)
    request.add_header(
        "Content-Type", "application/octet-stream" if raw is not None else "application/json"
    )
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 - fixed https host  # nosec B310
        text = response.read().decode() or "{}"
    return json.loads(text)


def publish(site: str, api: str, auth_domain: str, project: str, *, dry_run: bool) -> str:
    if not _ORIGIN.fullmatch(api):
        raise SystemExit("--api must be a plain https origin")
    content = files(api)
    gzipped = {path: gzip.compress(data, mtime=0) for path, data in content.items()}
    hashes = {path: hashlib.sha256(data).hexdigest() for path, data in gzipped.items()}
    if dry_run:
        sys.stdout.write(
            json.dumps({"files": hashes, "config": config(api, auth_domain)}, indent=1) + "\n"
        )
        return "dry-run"
    token = _token()
    version = _call(
        "POST",
        f"{HOSTING}/sites/{site}/versions",
        token,
        project,
        {"config": config(api, auth_domain)},
    )["name"]
    populate = _call(
        "POST", f"{HOSTING}/{version}:populateFiles", token, project, {"files": hashes}
    )
    by_hash = {digest: path for path, digest in hashes.items()}
    for digest in populate.get("uploadRequiredHashes", []):
        _call(
            "POST",
            f"{populate['uploadUrl']}/{digest}",
            token,
            project,
            raw=gzipped[by_hash[digest]],
        )
    _call(
        "PATCH", f"{HOSTING}/{version}?update_mask=status", token, project, {"status": "FINALIZED"}
    )
    release = _call(
        "POST", f"{HOSTING}/sites/{site}/releases?versionName={version}", token, project, {}
    )
    released: str = release.get("name", version)
    sys.stdout.write(f"released {released}\n")
    return released


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", required=True)
    parser.add_argument("--api", required=True)
    parser.add_argument("--auth-domain", required=True)
    parser.add_argument("--project", default="strading-staging-uniqueid")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    publish(args.site, args.api, args.auth_domain, args.project, dry_run=args.dry_run)


if __name__ == "__main__":
    main()

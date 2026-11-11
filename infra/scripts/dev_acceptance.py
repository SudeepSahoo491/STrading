"""DEV acceptance: customer sign-in, signed upload, quarantine privacy, clean file, EICAR (D-127).

Run inside the backend test image (it uses the project's own fixtures), for example:

    docker run --rm -v D:/STrading-develop-worktree/backend:/app -w /app \
      -v D:/STrading-dev-local:/local:ro -e PYTHONPATH=/app/src:/app \
      strading-media-test:p12 /deps/.venv/bin/python /app/../infra/scripts/dev_acceptance.py

It signs in with the **fictional DEV test numbers** (no SMS is sent), reads their codes and the
public Firebase API key from /local (outside Git), and talks only to DEV's public API. It prints
evidence, never a token, code or key.
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from typing import Any

import httpx2

from strading.auth.integrity import STUB_PASS_TOKEN
from tests import media_samples as samples

API = "https://api-14537563512.asia-south1.run.app"
INTEGRITY = {"X-Integrity-Token": STUB_PASS_TOKEN}
FIREBASE = "https://identitytoolkit.googleapis.com/v1"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail else ''}", flush=True)
    return ok


def firebase_id_token(http: httpx2.Client, key: str, phone: str, code: str) -> str:
    sent = http.post(f"{FIREBASE}/accounts:sendVerificationCode", params={"key": key}, json={"phoneNumber": phone})
    sent.raise_for_status()
    signed = http.post(
        f"{FIREBASE}/accounts:signInWithPhoneNumber",
        params={"key": key},
        json={"sessionInfo": sent.json()["sessionInfo"], "code": code},
    )
    signed.raise_for_status()
    return str(signed.json()["idToken"])


def sign_in(http: httpx2.Client, key: str, phone: str, code: str, username: str) -> dict[str, Any]:
    nonce = http.post(f"{API}/v1/auth/start", json={"phone": phone}, headers=INTEGRITY).json()["data"]["nonce"]
    client = {"installation_id": str(uuid.uuid4()), "platform": "ANDROID", "app_version": "1.0.0"}
    verified = http.post(
        f"{API}/v1/auth/verify",
        json={"firebase_id_token": firebase_id_token(http, key, phone, code), "nonce": nonce, "client": client},
        headers=INTEGRITY,
    )
    data = verified.json()["data"]
    if data["outcome"] == "REGISTRATION_REQUIRED":
        registered = http.post(
            f"{API}/v1/auth/register",
            json={"signup_ticket": data["signup_ticket"], "username": username, "client": client},
            headers=INTEGRITY,
        )
        check(f"register {username}", registered.status_code == 201, str(registered.status_code))
        data = registered.json()["data"]
    return data


def bearer(session: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {session['tokens']['access_token']}", **INTEGRITY}


def keyed(session: dict[str, Any]) -> dict[str, str]:
    return {**bearer(session), "Idempotency-Key": str(uuid.uuid4())}


def accept_terms(http: httpx2.Client, session: dict[str, Any]) -> None:
    for term in session["user"].get("terms_required", []):
        response = http.post(
            f"{API}/v1/consents",
            json={"document_type": term["document_type"], "version": term["version"]},
            headers=bearer(session),
        )
        check(f"accept {term['document_type']} v{term['version']}", response.status_code == 200)


def submit(http: httpx2.Client, session: dict[str, Any], data: bytes, content_type: str, product_type: str) -> str | None:
    product = http.post(
        f"{API}/v1/products",
        json={"title": f"DEV acceptance {product_type.lower()}", "description": "Acceptance test.", "product_type": product_type},
        headers=keyed(session),
    )
    if not check(f"create {product_type} product", product.status_code == 201, str(product.status_code)):
        print(product.text[:300])
        return None
    product_id = product.json()["data"]["product_id"]
    names = {"image/png": "photo.png", "application/pdf": "book.pdf"}
    grant = http.post(
        f"{API}/v1/uploads",
        json={"purpose": "PRODUCT_FILE", "product_id": product_id, "content_type": content_type,
              "file_name": names[content_type], "size_bytes": len(data)},
        headers=keyed(session),
    )
    if not check("signed upload grant", grant.status_code == 201, str(grant.status_code)):
        print(grant.text[:300])
        return None
    g = grant.json()["data"]
    url = httpx2.URL(g["signed_put_url"])
    bucket = url.path.strip("/").split("/")[0]
    check("upload goes to Google Cloud Storage over HTTPS", url.scheme == "https" and url.host == "storage.googleapis.com")
    check("upload goes to the private quarantine bucket", bucket.endswith("-quarantine"), bucket)
    check("signed URL is short-lived (V4, <= 3600 s)", int(url.params.get("X-Goog-Expires", "99999")) <= 3600, url.params.get("X-Goog-Expires", ""))
    unsigned = f"https://storage.googleapis.com{url.path}"
    put = http.put(g["signed_put_url"], content=data, headers=g["required_headers"])
    check("file stored through the signed URL", put.status_code == 200, str(put.status_code))
    anonymous = http.get(unsigned)
    check("quarantined object is NOT readable without credentials", anonymous.status_code in (401, 403), str(anonymous.status_code))
    reuse = http.get(g["signed_put_url"])
    check("the upload URL cannot be used to read the file", reuse.status_code in (400, 401, 403), str(reuse.status_code))
    version = http.post(f"{API}/v1/products/{product_id}/versions", json={"upload_id": g["upload_id"]}, headers=keyed(session))
    check("file claimed as a product version", version.status_code == 201, str(version.status_code))
    return str(product_id)


def wait_version(http: httpx2.Client, session: dict[str, Any], product_id: str, limit: float = 420) -> dict[str, Any]:
    started = time.monotonic()
    current: dict[str, Any] = {}
    while time.monotonic() - started < limit:
        body = http.get(f"{API}/v1/products/{product_id}", headers=bearer(session)).json()
        current = body["data"].get("current_version") or {}
        if current.get("rejection_reason") or current.get("processing_status") in ("READY", "REJECTED", "FAILED") or current.get("status") in ("READY", "REJECTED", "FAILED"):
            break
        time.sleep(10)
    current["_seconds"] = round(time.monotonic() - started)
    return current


def main() -> int:
    key = json.load(open("/local/firebase-com.strading.app.json", encoding="utf-8-sig"))["STRADING_FIREBASE_API_KEY"]
    codes: dict[str, str] = json.load(open("/local/dev-test-phones.json", encoding="utf-8"))
    with httpx2.Client(timeout=60) as http:
        seller = sign_in(http, key, "+919999000001", codes["+919999000001"], "devseller1")
        check("customer signed in with a DEV test number (no SMS)", bool(seller.get("tokens", {}).get("access_token")))
        accept_terms(http, seller)
        other = sign_in(http, key, "+919999000002", codes["+919999000002"], "devbuyer2")
        accept_terms(http, other)

        clean = submit(http, seller, samples.image_bytes(), "image/png", "PHOTO")
        infected = submit(http, seller, samples.pdf_with_eicar(), "application/pdf", "EBOOK")

        anon = http.get(f"{API}/v1/products/{clean}") if clean else None
        check("product API refuses unauthenticated access", anon is not None and anon.status_code == 401, str(anon.status_code if anon else ""))
        idor = http.get(f"{API}/v1/products/{clean}", headers=bearer(other)) if clean else None
        check("another customer cannot read the seller's product", idor is not None and idor.status_code in (403, 404), str(idor.status_code if idor else ""))

        if clean:
            v = wait_version(http, seller, clean)
            print("clean version:", {k: v.get(k) for k in ("status", "processing_status", "scan_status", "rejection_reason", "_seconds")})
            check("clean PNG passed validation and the malware scan", not v.get("rejection_reason") and "READY" in json.dumps(v), json.dumps(v)[:200])
        if infected:
            v = wait_version(http, seller, infected)
            print("EICAR version:", {k: v.get(k) for k in ("status", "processing_status", "scan_status", "rejection_reason", "_seconds")})
            check("EICAR PDF rejected as MALWARE_DETECTED", v.get("rejection_reason") == "MALWARE_DETECTED", json.dumps(v)[:200])
            check("the signature name is not revealed to the customer", "Eicar" not in json.dumps(v))
    failed = [name for name, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

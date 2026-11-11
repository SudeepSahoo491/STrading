"""Live DEV check of D-130 (run in the backend test image like dev_acceptance.py): sign-in still
needs a verified phone token; payment destinations change without an SMS step-up but only with the
owner's own session. Uses the fictional DEV number +919999000003 (no SMS is ever sent)."""

from __future__ import annotations

import json
import sys
import time
import uuid

import httpx2

from strading.auth.integrity import STUB_PASS_TOKEN

API = "https://api-14537563512.asia-south1.run.app"
INTEGRITY = {"X-Integrity-Token": STUB_PASS_TOKEN}
FIREBASE = "https://identitytoolkit.googleapis.com/v1"
PHONE = "+919999000003"
failures = 0


def check(name: str, ok: bool, detail: object = "") -> None:
    global failures
    failures += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'}  {name}  -- {detail}", flush=True)


def main() -> int:
    key = json.load(open("/local/firebase-com.strading.app.json", encoding="utf-8-sig"))["STRADING_FIREBASE_API_KEY"]
    code = json.load(open("/local/dev-test-phones.json", encoding="utf-8"))[PHONE]
    client = {"installation_id": str(uuid.uuid4()), "platform": "ANDROID", "app_version": "1.0.0"}
    with httpx2.Client(timeout=60) as http:
        nonce = http.post(f"{API}/v1/auth/start", json={"phone": PHONE}, headers=INTEGRITY).json()["data"]["nonce"]
        forged = http.post(
            f"{API}/v1/auth/verify",
            json={"firebase_id_token": "forged.token.value", "nonce": nonce, "client": client},
            headers=INTEGRITY,
        )
        check("sign-in refuses a forged phone token", forged.status_code in (400, 401), forged.status_code)

        nonce = http.post(f"{API}/v1/auth/start", json={"phone": PHONE}, headers=INTEGRITY).json()["data"]["nonce"]
        session = http.post(f"{FIREBASE}/accounts:sendVerificationCode", params={"key": key}, json={"phoneNumber": PHONE}).json()["sessionInfo"]
        token = http.post(f"{FIREBASE}/accounts:signInWithPhoneNumber", params={"key": key}, json={"sessionInfo": session, "code": code}).json()["idToken"]
        data = http.post(
            f"{API}/v1/auth/verify",
            json={"firebase_id_token": token, "nonce": nonce, "client": client},
            headers=INTEGRITY,
        ).json()["data"]
        if data["outcome"] == "REGISTRATION_REQUIRED":
            data = http.post(
                f"{API}/v1/auth/register",
                json={"signup_ticket": data["signup_ticket"], "username": "devauthcheck3", "client": client},
                headers=INTEGRITY,
            ).json()["data"]
        check("sign-in with a verified phone token (fictional number, no SMS)", bool(data.get("tokens")), data.get("outcome", "registered"))
        auth = {"Authorization": f"Bearer {data['tokens']['access_token']}", **INTEGRITY}
        for term in data["user"].get("terms_required", []):
            http.post(f"{API}/v1/consents", json={"document_type": term["document_type"], "version": term["version"]}, headers=auth)

        body = {"type": "UPI", "upi_vpa": f"devcheck{uuid.uuid4().hex[:6]}@okaxis"}
        anonymous = http.post(f"{API}/v1/payment-destinations", json=body, headers={**INTEGRITY, "Idempotency-Key": str(uuid.uuid4())})
        check("destination change refused without a session", anonymous.status_code == 401, anonymous.status_code)
        added = http.post(f"{API}/v1/payment-destinations", json=body, headers={**auth, "Idempotency-Key": str(uuid.uuid4())})
        check("destination added with the session only, no SMS step-up", added.status_code == 201, added.status_code)
        if added.status_code == 201:
            destination = added.json()["data"]["destination_id"]
            removed = http.request("DELETE", f"{API}/v1/payment-destinations/{destination}", headers={**auth, "Idempotency-Key": str(uuid.uuid4())})
            check("destination removed with the session only, no SMS step-up", removed.status_code == 200, removed.status_code)
        titles: list[str] = []
        for _ in range(12):  # the alert is projected asynchronously (Pub/Sub wake-up)
            messages = http.get(f"{API}/v1/notifications", headers=auth)
            if messages.status_code == 200:
                titles = [item.get("title") for item in messages.json()["data"].get("items", [])]
                if "Payment destination changed" in titles:
                    break
            time.sleep(10)
        check("owner alerted in the Message Box (security alert)", "Payment destination changed" in titles, titles[:5])
    print(f"\n{'all passed' if failures == 0 else f'{failures} failed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

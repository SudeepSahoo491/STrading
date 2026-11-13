"""Check the no-traffic candidate revisions before traffic moves (D-127 item 6).

    python3 infra/scripts/check_candidates.py <region> <tag>

* every service's tagged candidate revision must be Ready;
* the customer API candidate's ``/health/ready`` (database and Valkey reachable) must answer 200.

The admin API sits behind IAP and the workers accept internal traffic only, so for them the
revision's own Ready condition (its start-up probe passed) is the check.
"""

from __future__ import annotations

import json
import subprocess  # nosec B404 - fixed gcloud commands
import sys
import time
import urllib.request

SERVICES = ("api", "admin-api", "jobs-worker", "media-processor")


def describe(service: str, region: str) -> dict:  # type: ignore[type-arg]
    out = subprocess.run(  # noqa: S603  # nosec B603 B607 - fixed gcloud command
        ["gcloud", "run", "services", "describe", service, "--region", region, "--format", "json"],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return json.loads(out)  # type: ignore[no-any-return]


def candidate(service: str, region: str, tag: str) -> dict:  # type: ignore[type-arg]
    traffic = describe(service, region)["status"].get("traffic", [])
    matches = [entry for entry in traffic if entry.get("tag") == tag]
    if not matches:
        raise SystemExit(f"{service}: no candidate tagged {tag}")
    return matches[0]  # type: ignore[no-any-return]


def revision_ready(revision: str, region: str) -> bool:
    out = subprocess.run(  # noqa: S603  # nosec B603 B607 - fixed gcloud command
        ["gcloud", "run", "revisions", "describe", revision, "--region", region, "--format", "json"],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    conditions = json.loads(out)["status"].get("conditions", [])
    return any(c.get("type") == "Ready" and c.get("status") == "True" for c in conditions)


def main(region: str, tag: str) -> int:
    for service in SERVICES:
        entry = candidate(service, region, tag)
        if not revision_ready(entry["revisionName"], region):
            print(f"{service}: candidate {entry['revisionName']} is not Ready")
            return 1
        print(f"{service}: {entry['revisionName']} Ready")
    url = candidate("api", region, tag)["url"] + "/health/ready"
    for _ in range(6):
        try:
            with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310 # nosec B310
                if response.status == 200:
                    print("api candidate: /health/ready 200")
                    return 0
        except OSError as exc:
            print(f"api candidate not ready yet: {exc}")
        time.sleep(10)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2]))

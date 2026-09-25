# scripts/ — Developer tooling

| Script | Purpose |
|---|---|
| `secret-scan.sh` / `secret-scan.ps1` | gitleaks over the Git history and the working tree (Docker image, nothing installed). |

Backend tooling lives in the backend package, e.g.
`uv run python -m strading.tools.export_openapi` (run from `backend/`).

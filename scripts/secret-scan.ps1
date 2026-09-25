# Scan the repository for secrets with gitleaks (Docker image; nothing installed locally).
#   1. git history (every commit)   2. the working tree (catches uncommitted files)
# Findings are redacted in the output. A non-zero exit code means a leak was found.
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
$image = "zricethezav/gitleaks:v8.30.1"
docker run --rm -v "${root}:/repo" $image git /repo --config /repo/.gitleaks.toml --redact --verbose --exit-code 1
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
docker run --rm -v "${root}:/repo" $image dir /repo --config /repo/.gitleaks.toml --redact --verbose --exit-code 1
exit $LASTEXITCODE

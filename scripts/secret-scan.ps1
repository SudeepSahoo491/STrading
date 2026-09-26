# Scan the repository for secrets with gitleaks (Docker image; nothing installed locally).
#   1. git history (every commit): strict .gitleaks.toml, no exceptions
#   2. the working tree (catches uncommitted files): .gitleaks.worktree.toml, which only
#      additionally ignores backend/.env.local (local development keys), and only while that
#      file is git-ignored and untracked; otherwise the strict config is used.
# Findings are redacted in the output. A non-zero exit code means a leak was found.
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
$image = "zricethezav/gitleaks:v8.30.1"
$localKeys = "backend/.env.local"

docker run --rm -v "${root}:/repo" $image git /repo --config /repo/.gitleaks.toml --redact --verbose --exit-code 1
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$worktreeConfig = ".gitleaks.worktree.toml"
git -C $root ls-files --error-unmatch $localKeys 2>$null | Out-Null
$tracked = ($LASTEXITCODE -eq 0)
git -C $root check-ignore -q $localKeys
$ignored = ($LASTEXITCODE -eq 0)
if ($tracked -or -not $ignored) {
    Write-Warning "$localKeys is tracked or not git-ignored: scanning the working tree strictly."
    $worktreeConfig = ".gitleaks.toml"
}
docker run --rm -v "${root}:/repo" $image dir /repo --config "/repo/$worktreeConfig" --redact --verbose --exit-code 1
exit $LASTEXITCODE

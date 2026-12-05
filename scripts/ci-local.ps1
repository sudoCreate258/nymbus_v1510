# SPDX-License-Identifier: AGPL-3.0-or-later
# Local CI gate: the same checks as GitHub Actions, run in Docker.
#   pytest -q  and  makemigrations --check --dry-run
# Usage: powershell -File scripts/ci-local.ps1   (needs Docker Desktop and a .env)
# Writes the result (commit, date, test summary) to .agents/ci-local-last.txt.
$ErrorActionPreference = "Stop"
Set-Location (git rev-parse --show-toplevel)

$commit = git rev-parse --short HEAD
git diff --quiet HEAD --
$dirty = if ($LASTEXITCODE -ne 0) { " (with uncommitted changes)" } else { "" }
Write-Output "Local CI gate on $commit$dirty"

# Never the live stack: own Compose project per branch (own db container and volume), own database name.
$slug = ((git rev-parse --abbrev-ref HEAD).ToLower() -replace '[^a-z0-9]', '-' -replace '-+', '-').Trim('-')
if ($slug.Length -gt 40) { $slug = $slug.Substring(0, 40) }
if (-not $slug) { $slug = "detached" }
$env:COMPOSE_PROJECT_NAME = "nymbus-test-$slug"
$env:POSTGRES_DB = "nymbus_test"
Write-Output "Test stack: Compose project $env:COMPOSE_PROJECT_NAME, database $env:POSTGRES_DB"

$ErrorActionPreference = "Continue"
$out = docker compose run --rm -T -e TWIN_WEB_LOG= -e POSTGRES_DB=nymbus_test web sh -c "pytest -q -rf -p no:cacheprovider && python manage.py makemigrations --check --dry-run && python manage.py render_service_worker --out .agents/sw-rendered.js" 2>&1 | ForEach-Object { "$_" }
$status = $LASTEXITCODE
# Keep the names of failed tests (only the summary goes to ci-local-last.txt), so a flaky failure can be traced.
$failed = @($out | Select-String -Pattern "^FAILED " | ForEach-Object { $_.Line })
if ($failed.Count -gt 0) {
    New-Item -ItemType Directory -Force .agents | Out-Null
    [System.IO.File]::WriteAllText((Join-Path (Get-Location) ".agents/ci-local-last-output.txt"), ($out -join "`n"))
    [System.IO.File]::AppendAllText((Join-Path (Get-Location) ".agents/ci-local-failures.txt"),
        "$((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')) ${commit}:`n" + ($failed -join "`n") + "`n")
    $failed | Write-Output
}
if ($status -eq 0) {
    # JavaScript syntax (official node image; the scripts are not run in a browser here).
    $root = (Get-Location).Path
    $js = docker run --rm -v "${root}:/w" -w /w node:22-alpine sh -c "node --check ui/static/ui/offline.js && node --check ui/static/ui/twin.js && node --check .agents/sw-rendered.js && echo 'JavaScript syntax OK'" 2>&1 | ForEach-Object { "$_" }
    $status = $LASTEXITCODE
    $out = @($out) + @($js)
}
if ($status -eq 0) {
    # Insole firmware (K1): both feet build + packet encoder host tests (docker run, never compose).
    $fw = docker run --rm -e SRC=/src -v "$((Get-Location).Path)/firmware/insole:/src:ro" -v nymbus-test-pio:/root/.platformio python:3.12 sh -c "pip install -q -r /src/requirements-pio.txt && cp -r /src /tmp/fw && rm -rf /tmp/fw/.pio /tmp/fw/include/insole_local.h && cd /tmp/fw && pio run -e left -e right && pio test -e native" 2>&1 | ForEach-Object { "$_" }
    $status = $LASTEXITCODE
    $out = @($out) + @($fw | Select-Object -Last 3)
}
$out | Select-Object -Last 5 | Write-Output
$summary = ($out | Select-String -Pattern "\d+ (passed|failed)" | Select-Object -Last 1).Line

New-Item -ItemType Directory -Force .agents | Out-Null
$result = if ($status -eq 0) { "PASS" } else { "FAIL" }
$stamp = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
# No BOM (PowerShell 5's -Encoding utf8 adds one), so the pre-push hook can match the line.
[System.IO.File]::WriteAllText((Join-Path (Get-Location) ".agents/ci-local-last.txt"), "$result $stamp $commit${dirty}: $summary`n")
Write-Output "Local CI gate: $result ($summary)"
exit $status

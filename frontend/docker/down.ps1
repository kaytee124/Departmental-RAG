<#
.SYNOPSIS
  Stop the local EP-AI stack started by up.ps1.

.PARAMETER Reset
  Also remove the Postgres data volume (full reset: migrations, users, RAG index).

.PARAMETER PurgeUploads
  Also delete everything under frontend/uploads (staged recon files, workbooks, artifacts).
#>
[CmdletBinding()]
param(
  [switch]$Reset,
  [switch]$PurgeUploads
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$ComposeFiles = @(
  "--env-file", (Join-Path $RepoRoot ".env"),
  "-f", (Join-Path $RepoRoot "deployment\docker\docker-compose.local.yml"),
  "-f", (Join-Path $RepoRoot "frontend\docker\compose.testconsole.yml")
)

Push-Location $RepoRoot
try {
  $args = @("compose") + $ComposeFiles + @("down")
  if ($Reset) { $args += "-v" }
  & docker @args
}
finally {
  Pop-Location
}

if ($PurgeUploads) {
  foreach ($d in @("recon_incoming", "recon_output", "mock_s3")) {
    $p = Join-Path $RepoRoot "frontend\uploads\$d"
    if (Test-Path $p) {
      Get-ChildItem $p -Force | Where-Object { $_.Name -ne ".gitkeep" } | Remove-Item -Recurse -Force
    }
  }
  Write-Host "Uploads purged."
}

Write-Host "Stack stopped." -ForegroundColor Green

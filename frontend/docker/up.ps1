<#
.SYNOPSIS
  Bring up the full EP-AI stack locally for the test console.

.DESCRIPTION
  1. Starts Docker Desktop if the engine is not responding.
  2. Builds + starts postgres (pgvector), Ollama, and the API with the test-console override.
  3. Pulls the Ask model into Ollama, runs Alembic migrations, bootstraps Superadmin, indexes RAG.
  4. Seeds the demo department users used by the Login quick-fill buttons.

.PARAMETER NoBuild
  Skip `--build` (reuse the existing image).

.PARAMETER SkipIndex
  Skip RAG indexing (useful if you only changed users / want a fast restart).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File frontend/docker/up.ps1
#>
[CmdletBinding()]
param(
  [switch]$NoBuild,
  [switch]$SkipIndex
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$FrontendDir = Join-Path $RepoRoot "frontend"
# --env-file makes ${POSTGRES_*} interpolation in the compose files read the repo .env
# (Compose otherwise only looks for a .env next to the first compose file).
$ComposeFiles = @(
  "--env-file", (Join-Path $RepoRoot ".env"),
  "-f", (Join-Path $RepoRoot "deployment\docker\docker-compose.local.yml"),
  "-f", (Join-Path $RepoRoot "frontend\docker\compose.testconsole.yml")
)

function Write-Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

function Test-DockerReady {
  try { docker info 2>$null | Out-Null; return ($LASTEXITCODE -eq 0) } catch { return $false }
}

# ---------------------------------------------------------------- 0. prereqs
if (-not (Test-Path (Join-Path $RepoRoot ".env"))) {
  Write-Host ".env not found at repo root. Copy .env.example to .env first." -ForegroundColor Red
  exit 1
}

foreach ($d in @("uploads\recon_incoming", "uploads\recon_output", "uploads\mock_s3", ".cache\huggingface")) {
  New-Item -ItemType Directory -Force -Path (Join-Path $FrontendDir $d) | Out-Null
}

# ---------------------------------------------------------------- 1. docker
Write-Step "Checking Docker engine"
if (-not (Test-DockerReady)) {
  $desktop = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
  if (-not (Test-Path $desktop)) {
    Write-Host "Docker engine not reachable and Docker Desktop not found at $desktop" -ForegroundColor Red
    exit 1
  }
  Write-Host "Starting Docker Desktop..."
  Start-Process -FilePath $desktop | Out-Null
  $deadline = (Get-Date).AddMinutes(3)
  while (-not (Test-DockerReady)) {
    if ((Get-Date) -gt $deadline) {
      Write-Host "Docker engine did not become ready within 3 minutes." -ForegroundColor Red
      exit 1
    }
    Start-Sleep -Seconds 3
    Write-Host "." -NoNewline
  }
  Write-Host ""
}
Write-Host "Docker engine ready."

# ---------------------------------------------------------------- 2. compose up
Write-Step "Starting postgres + ollama + api"
Push-Location $RepoRoot
try {
  $upArgs = @("compose") + $ComposeFiles + @("up", "-d")
  if (-not $NoBuild) { $upArgs += "--build" }
  & docker @upArgs
  if ($LASTEXITCODE -ne 0) { throw "docker compose up failed" }

  # wait for the API container to be healthy
  Write-Host "Waiting for API health..."
  $deadline = (Get-Date).AddMinutes(5)
  while ($true) {
    try {
      $r = Invoke-WebRequest -Uri "http://localhost:8001/health" -UseBasicParsing -TimeoutSec 3
      if ($r.StatusCode -eq 200) { break }
    } catch { }
    if ((Get-Date) -gt $deadline) {
      & docker @(@("compose") + $ComposeFiles + @("logs", "--tail", "50", "api"))
      throw "API did not become healthy within 5 minutes"
    }
    Start-Sleep -Seconds 3
    Write-Host "." -NoNewline
  }
  Write-Host ""

  # -------------------------------------------------------------- 2b. Ollama model
  Write-Step "Pulling Ollama Ask model (first run can take several minutes)"
  $askModel = "qwen2.5:7b"
  $envPath = Join-Path $RepoRoot ".env"
  foreach ($line in Get-Content $envPath) {
    if ($line -match '^\s*OLLAMA_ASK_MODEL\s*=\s*(.+)\s*$') {
      $askModel = $Matches[1].Trim().Trim('"').Trim("'")
      break
    }
  }
  $pullDeadline = (Get-Date).AddMinutes(30)
  while ($true) {
    & docker @(@("compose") + $ComposeFiles + @("exec", "-T", "ollama", "ollama", "pull", $askModel))
    if ($LASTEXITCODE -eq 0) { break }
    if ((Get-Date) -gt $pullDeadline) {
      Write-Host "Ollama model pull did not finish within 30 minutes (Ask may fail until it succeeds)." -ForegroundColor Yellow
      break
    }
    Write-Host "Retrying ollama pull..."
    Start-Sleep -Seconds 5
  }

  # -------------------------------------------------------------- 3. migrate / bootstrap / index
  Write-Step "Running Alembic migrations"
  & docker @(@("compose") + $ComposeFiles + @("exec", "-T", "api", "alembic", "upgrade", "head"))
  if ($LASTEXITCODE -ne 0) { throw "alembic upgrade head failed" }

  Write-Step "Bootstrapping Superadmin"
  & docker @(@("compose") + $ComposeFiles + @("exec", "-T", "api", "python", "scripts/bootstrap_admin.py"))
  if ($LASTEXITCODE -ne 0) { throw "bootstrap_admin failed" }

  if (-not $SkipIndex) {
    Write-Step "Indexing RAG Knowledge (first run downloads the embedding model)"
    & docker @(@("compose") + $ComposeFiles + @("exec", "-T", "api", "python", "scripts/index_rag_knowledge.py"))
    if ($LASTEXITCODE -ne 0) { throw "index_rag_knowledge failed" }
  }

  # -------------------------------------------------------------- 4. demo users
  Write-Step "Seeding demo users"
  & node (Join-Path $FrontendDir "tools\seed-demo-users.mjs")
  if ($LASTEXITCODE -ne 0) { Write-Host "Demo user seeding reported errors (see above)." -ForegroundColor Yellow }
}
finally {
  Pop-Location
}

Write-Host ""
Write-Host "Stack is up." -ForegroundColor Green
Write-Host "  API:      http://localhost:8001/docs"
Write-Host "  Postgres: localhost:5432"
Write-Host "  Ollama:   http://localhost:11434  (Ask model pulled via compose/up.ps1)"
Write-Host "  Frontend: cd frontend; npm run dev   ->  http://localhost:3000"
Write-Host "  Uploads:  frontend/uploads/{recon_incoming,recon_output,mock_s3}"

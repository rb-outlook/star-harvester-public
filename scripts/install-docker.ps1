# Installs Docker Desktop (free for personal/small-business use) and verifies the
# engine. Idempotent-ish: winget will report if already installed.
# Run in an elevated PowerShell if the UAC prompt does not appear automatically.

$ErrorActionPreference = "Stop"

Write-Host "Installing Docker Desktop via winget..."
winget install --id Docker.DockerDesktop -e `
    --accept-package-agreements --accept-source-agreements --disable-interactivity

# Refresh PATH for this session so 'docker' resolves without a new shell.
$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
            [System.Environment]::GetEnvironmentVariable("Path", "User")

Write-Host "Docker CLI:" (docker --version)

Write-Host "Starting Docker Desktop..."
$exe = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
if (Test-Path $exe) { Start-Process $exe }

Write-Host "Waiting for the Docker engine (up to 3 min)..."
$deadline = (Get-Date).AddSeconds(180)
$ok = $false
while ((Get-Date) -lt $deadline) {
    docker info *> $null
    if ($LASTEXITCODE -eq 0) { $ok = $true; break }
    Start-Sleep -Seconds 5
}

if ($ok) {
    Write-Host "Engine is up. Verifying with hello-world..."
    docker run --rm hello-world | Out-Null
    Write-Host "Docker is ready."
} else {
    Write-Warning "Engine not ready. Open Docker Desktop once and accept the service agreement, then re-run."
}

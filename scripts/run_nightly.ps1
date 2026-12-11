# Nightly entrypoint invoked by Task Scheduler at 22:30.
# Ensures Docker is running, then runs one harvest cycle. Logs to logs/.

$ErrorActionPreference = "Continue"

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

# Refresh PATH so docker/git resolve under the scheduler's session.
$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
            [System.Environment]::GetEnvironmentVariable("Path", "User")

$logDir = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir ("run-{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))

"[{0}] Starting nightly run" -f (Get-Date) | Tee-Object -FilePath $log -Append

# Make sure Docker Desktop is running (best-effort).
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    $exe = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    if (Test-Path $exe) { Start-Process $exe }
    $deadline = (Get-Date).AddSeconds(180)
    while ((Get-Date) -lt $deadline) {
        docker info *> $null
        if ($LASTEXITCODE -eq 0) { break }
        Start-Sleep -Seconds 5
    }
}

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }

& $python -m star_harvester run-once *>> $log
"[{0}] Nightly run finished (exit {1})" -f (Get-Date), $LASTEXITCODE | Tee-Object -FilePath $log -Append

$schedule = Join-Path $root "scripts\schedule-static-deploy.ps1"
if (Test-Path $schedule) {
    try {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $schedule *>> $log
    } catch {
        "[{0}] Failed to schedule static deploy: {1}" -f (Get-Date), $_ | Tee-Object -FilePath $log -Append
    }
}

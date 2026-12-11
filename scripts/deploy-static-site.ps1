# Build index.html + plans/ and push to origin for Hostinger Git deploy.
# Invoked directly or by the StarHarvester-StaticDeploy scheduled task.

$ErrorActionPreference = "Stop"

$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root

$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
            [System.Environment]::GetEnvironmentVariable("Path", "User")

$LogDir = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Log = Join-Path $LogDir ("deploy-{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))

function Write-Log([string]$Message) {
    $line = "[{0}] {1}" -f (Get-Date), $Message
    $line | Tee-Object -FilePath $Log -Append
}

Write-Log "Starting static site deploy"

try {
    $Build = Join-Path $Root "scripts\build-hostinger-static.ps1"
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Build *>> $Log
    if ($LASTEXITCODE -ne 0) { throw "build-hostinger-static.ps1 failed (exit $LASTEXITCODE)" }

    git add index.html plans/
    $Changes = git status --porcelain index.html plans/
    if (-not $Changes) {
        Write-Log "No changes to index.html or plans/; skipping commit and push"
        return
    }

    $Date = Get-Date -Format "yyyy-MM-dd"
    git commit -m "chore: refresh static shortlist snapshot ($Date)"
    if ($LASTEXITCODE -ne 0) { throw "git commit failed (exit $LASTEXITCODE)" }

    $Branch = git rev-parse --abbrev-ref HEAD
    if ($Branch -ne "main") {
        Write-Log "Committed on branch '$Branch'; skipping push (expected main)"
        return
    }

    git push origin main
    if ($LASTEXITCODE -ne 0) { throw "git push failed (exit $LASTEXITCODE)" }

    Write-Log "Static site deploy finished"
} finally {
    Unregister-ScheduledTask -TaskName "StarHarvester-StaticDeploy" -Confirm:$false -ErrorAction SilentlyContinue
}
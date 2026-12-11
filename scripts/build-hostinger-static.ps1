# Build index.html for Hostinger Git deploy (view-only snapshot).
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { throw "Missing venv: $Python" }
& $Python -m star_harvester build-static-site --live
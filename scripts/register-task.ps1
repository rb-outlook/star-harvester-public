# Registers a daily Windows Task Scheduler job that runs the nightly harvest at
# 22:30. The run itself holds the selection window open until the 23:00 cutoff
# (configurable in config.yaml), then clones/builds/plans the chosen repo.

$ErrorActionPreference = "Stop"

$taskName = "StarHarvester-Nightly"
$root = Split-Path -Parent $PSScriptRoot
$script = Join-Path $root "scripts\run_nightly.ps1"

$action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""

$trigger = New-ScheduledTaskTrigger -Daily -At 10:30PM

$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -DontStopOnIdleEnd `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)

Register-ScheduledTask `
    -TaskName $taskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Description "Star Harvester nightly trending-repo shortlist, build, and monetization plan." `
    -Force

Write-Host "Registered scheduled task '$taskName' (daily 10:30 PM)."
Write-Host "Static deploy is scheduled automatically ~30 min after each nightly run finishes."
Write-Host "Remove with: Unregister-ScheduledTask -TaskName '$taskName' -Confirm:`$false"

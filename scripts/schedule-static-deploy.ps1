# Schedule a one-shot static deploy ~30 minutes after the nightly run finishes.
param(
    [int]$DelayMinutes = 30
)

$ErrorActionPreference = "Stop"

$TaskName = "StarHarvester-StaticDeploy"
$Root = Split-Path $PSScriptRoot -Parent
$Script = Join-Path $Root "scripts\deploy-static-site.ps1"
$StartAt = (Get-Date).AddMinutes($DelayMinutes)

Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue

$Action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$Script`""

$Trigger = New-ScheduledTaskTrigger -Once -At $StartAt

$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -DontStopOnIdleEnd `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Star Harvester static shortlist export + git push for Hostinger." `
    -Force | Out-Null

Write-Output ("Scheduled '{0}' for {1}" -f $TaskName, $StartAt.ToString("yyyy-MM-dd HH:mm:ss"))
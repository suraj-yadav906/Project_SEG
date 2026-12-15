# Registers a daily Windows Task Scheduler job to back up SEG MySQL + uploads to OneDrive.
# Run in PowerShell from the SEG project folder:
#   powershell -ExecutionPolicy Bypass -File .\deploy\setup_windows_backup_task.ps1

$ErrorActionPreference = "Stop"

$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$ScriptPath = Join-Path $ProjectDir "scripts\backup_to_onedrive.py"
$PythonExe = (Get-Command python).Source
$TaskName = "SEG_MySQL_OneDrive_Daily_Backup"

$Action = New-ScheduledTaskAction -Execute $PythonExe -Argument "`"$ScriptPath`"" -WorkingDirectory $ProjectDir
$Trigger = New-ScheduledTaskTrigger -Daily -At 2:00AM
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Daily MySQL & Uploads backup for Society Empowerment Group to OneDrive" -Force

Write-Host "Scheduled task '$TaskName' registered cleanly to run daily at 2:00 AM." -ForegroundColor Green
Write-Host "Running an immediate test backup now..."
& $PythonExe $ScriptPath

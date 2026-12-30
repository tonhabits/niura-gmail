# Register Niura Gmail as a Windows Scheduled Task (runs at logon, restarts on failure).
# Usage (PowerShell, run as the user who will own the gateway):
#   .\install-task.ps1 -AppDir C:\niura-gmail-1.3.0 -HomeDir $env:USERPROFILE\.capy\niura
param(
    [Parameter(Mandatory = $true)][string]$AppDir,
    [string]$HomeDir = "$env:USERPROFILE\.capy\niura",
    [string]$TaskName = "NiuraGmail",
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$daemon = Join-Path $AppDir "bin\niura-gmaild"
if (-not (Test-Path $daemon)) { throw "niura-gmaild not found at $daemon" }
New-Item -ItemType Directory -Force -Path $HomeDir | Out-Null

$action = New-ScheduledTaskAction -Execute $Python -Argument "`"$daemon`"" -WorkingDirectory $AppDir
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

$envAction = @"
[Environment]::SetEnvironmentVariable('NIURA_HOME', '$HomeDir', 'User')
"@
Invoke-Expression $envAction

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description "Niura Gmail deterministic gateway daemon (127.0.0.1:8790)" -Force
Start-ScheduledTask -TaskName $TaskName
Write-Host "Registered task '$TaskName'. Panel: http://127.0.0.1:8790/panel"
Write-Host "Uninstall: Unregister-ScheduledTask -TaskName $TaskName -Confirm:`$false"

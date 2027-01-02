# Create (or remove) Windows shortcuts for the Niura Gmail desktop app.
# Usage (PowerShell, run as the user who will use the gateway):
#   .\packaging\windows\install-shortcut.ps1 -AppDir C:\niura-gmail-1.63.0
#   .\packaging\windows\install-shortcut.ps1 -AppDir C:\niura-gmail-1.63.0 -NoDesktop
#   .\packaging\windows\install-shortcut.ps1 -Remove
#
# The shortcut runs niura-gmail-app.pyw under pythonw.exe (no console window),
# falling back to pyw.exe -3 or the .pyw file association, and uses
# docs\assets\icon.ico as its icon. User data stays in %NIURA_HOME% and is never
# touched by this script.
param(
    [string]$AppDir = "",
    [string]$PythonW = "",
    [string]$Name = "Niura Gmail",
    [switch]$NoDesktop,
    [switch]$NoStartMenu,
    [switch]$Remove
)

$ErrorActionPreference = "Stop"

if (-not $AppDir) {
    $AppDir = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
}
$AppDir = (Resolve-Path -LiteralPath $AppDir).Path
$script = Join-Path $AppDir "niura-gmail-app.pyw"
$icon = Join-Path $AppDir "docs\assets\icon.ico"

$targets = @()
if (-not $NoDesktop) {
    $desktopDir = [Environment]::GetFolderPath("Desktop")
    if ($desktopDir) { $targets += (Join-Path $desktopDir ($Name + ".lnk")) }
}
if (-not $NoStartMenu) {
    $programsDir = [Environment]::GetFolderPath("Programs")
    if ($programsDir) { $targets += (Join-Path $programsDir ($Name + ".lnk")) }
}

if ($Remove) {
    $removed = 0
    foreach ($lnk in $targets) {
        if (Test-Path -LiteralPath $lnk) {
            Remove-Item -LiteralPath $lnk -Force
            Write-Host "Removed shortcut: $lnk"
            $removed++
        }
    }
    if ($removed -eq 0) { Write-Host "No Niura Gmail shortcuts found." }
    exit 0
}

if (-not (Test-Path -LiteralPath $script)) { throw "niura-gmail-app.pyw not found at $script (pass -AppDir pointing at the extracted release folder)" }
if (-not (Test-Path -LiteralPath $icon)) { throw "icon.ico not found at $icon" }
if ($targets.Count -eq 0) { throw "No shortcut locations available (both desktop and Start Menu disabled or missing)" }

$targetPath = $script
$arguments = ""
if ($PythonW) {
    if (-not (Test-Path -LiteralPath $PythonW)) { throw "pythonw.exe not found at $PythonW" }
    $targetPath = (Resolve-Path -LiteralPath $PythonW).Path
    $arguments = "`"$script`""
} else {
    $pythonwCmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    $pywCmd = Get-Command pyw.exe -ErrorAction SilentlyContinue
    if ($pythonwCmd) {
        $targetPath = $pythonwCmd.Source
        $arguments = "`"$script`""
    } elseif ($pywCmd) {
        $targetPath = $pywCmd.Source
        $arguments = "-3 `"$script`""
    }
}

$shell = New-Object -ComObject WScript.Shell
foreach ($lnk in $targets) {
    $parent = Split-Path -Parent $lnk
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
    $shortcut = $shell.CreateShortcut($lnk)
    $shortcut.TargetPath = $targetPath
    $shortcut.Arguments = $arguments
    $shortcut.WorkingDirectory = $AppDir
    $shortcut.IconLocation = "$icon,0"
    $shortcut.Description = "Niura Gmail - self-hosted Gmail-native routing gateway"
    $shortcut.WindowStyle = 1
    $shortcut.Save()
    Write-Host "Created shortcut: $lnk -> $targetPath $arguments"
}
Write-Host "Tip: register the daemon at logon with .\packaging\windows\install-task.ps1 -AppDir `"$AppDir`""
Write-Host "Remove shortcuts later with: .\packaging\windows\install-shortcut.ps1 -Remove"

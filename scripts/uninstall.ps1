# tgllm uninstaller.
#
# Removes an install created by install.ps1: the folder, and the PATH entry if
# one was added. Your config and chat history in %LOCALAPPDATA%\tgllm are kept
# unless you ask for them to be removed too.
#
# Usage:
#   .\uninstall.ps1 [-Destination <path>] [-Yes] [-RemoveConfig]

[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$Destination,
    [switch]$Yes,
    [switch]$RemoveConfig
)

$ErrorActionPreference = "Stop"
$script:AutoYes = [bool]$Yes
$script:IsFile = [bool]$PSCommandPath
$DefaultDest = Join-Path $env:LOCALAPPDATA "Programs\tgllm"

function Write-Step([string]$msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Write-Ok([string]$msg) { Write-Host "[ok] $msg" -ForegroundColor Green }
function Write-Note([string]$msg) { Write-Host "[!] $msg" -ForegroundColor Yellow }

function Confirm-Yes([string]$Question) {
    if ($script:AutoYes) { Write-Host "$Question -> yes"; return $true }
    $answer = Read-Host "$Question [y/N]"
    return (-not [string]::IsNullOrWhiteSpace($answer)) -and $answer.Trim().ToLower().StartsWith("y")
}

function Get-UserPath {
    return [Environment]::GetEnvironmentVariable("Path", "User")
}

function Remove-UserPath([string]$userPath, [string]$folder) {
    if (-not $userPath) { return $null }
    $target = Normalize-PathEntry $folder
    $parts = @($userPath -split ';' | Where-Object { $_ -ne '' })
    $kept = @($parts | Where-Object { (Normalize-PathEntry $_) -ne $target })
    if ($kept.Count -eq $parts.Count) { return $null }
    [Environment]::SetEnvironmentVariable("Path", ($kept -join ';'), "User")
    return $true
}

function Normalize-PathEntry([string]$entry) {
    return $entry.Trim().TrimEnd('\', '/').Replace('/', '\').ToLowerInvariant()
}

function Get-RunningFrom([string]$folder) {
    # Processes whose executable lives under $folder (e.g. a running bot's
    # .venv\Scripts\python.exe). The tgllm.lock file is not a signal: it is
    # left on disk after a normal exit.
    $prefix = (Normalize-PathEntry $folder) + '\'
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and
                       (Normalize-PathEntry $_.ExecutablePath).StartsWith($prefix) } |
        Select-Object ProcessId, Name
}

Write-Step "tgllm uninstaller"

if ($Destination) {
    $raw = $Destination
} else {
    $answer = Read-Host "Install location [$DefaultDest]"
    $raw = if ([string]::IsNullOrWhiteSpace($answer)) { $DefaultDest } else { $answer }
}
$expanded = [Environment]::ExpandEnvironmentVariables($raw.Trim().Trim('"'))
if ($expanded -match '^~($|[\\/])') { $expanded = $HOME + $expanded.Substring(1) }
$dest = [IO.Path]::GetFullPath($expanded)

if (-not (Test-Path -LiteralPath $dest)) {
    Write-Host "Nothing to remove: '$dest' does not exist." -ForegroundColor Red
    if ($script:IsFile) { exit 1 } else { return }
}

# Never operate on a drive root (e.g. "-Destination C:\ -Yes").
if ($dest -eq [IO.Path]::GetPathRoot($dest)) {
    Write-Host "Refusing to remove a drive root: '$dest'" -ForegroundColor Red
    if ($script:IsFile) { exit 1 } else { return }
}

$shim = Join-Path $dest "tgllm.cmd"
if (-not (Test-Path -LiteralPath $shim)) {
    Write-Note "'$dest' doesn't look like a tgllm install (no tgllm.cmd)."
    if (-not (Confirm-Yes "Remove it anyway?")) { return }
}

$portableConfig = Join-Path $dest "config.json"
$isPortable = Test-Path -LiteralPath $portableConfig
if ($isPortable) {
    Write-Note "This looks like a portable install: removing the folder also removes config.json and chat history inside it."
}

if (-not (Confirm-Yes "Remove '$dest' and its PATH entry?")) {
    Write-Host "Cancelled."
    return
}
if ($PSCmdlet -and -not $PSCmdlet.ShouldProcess($dest, "Remove tgllm")) { return }

# A running bot keeps its .venv files locked; removing would fail halfway.
$running = Get-RunningFrom $dest
if ($running) {
    Write-Note "tgllm is still running from this folder:"
    $running | ForEach-Object { Write-Host ("    pid {0}  {1}" -f $_.ProcessId, $_.Name) }
    Write-Note "Stop it first, then run the uninstaller again."
    if ($script:IsFile) { exit 1 } else { return }
}

$removedPath = Remove-UserPath (Get-UserPath) $dest
if ($removedPath) { Write-Ok "Removed from your user PATH" } else { Write-Note "No PATH entry to remove" }

try {
    Remove-Item -LiteralPath $dest -Recurse -Force
    Write-Ok "Removed $dest"
} catch {
    Write-Note "Could not remove '$dest': $($_.Exception.Message)"
    Write-Note "If tgllm is running, stop it and run the uninstaller again."
    if ($script:IsFile) { exit 1 } else { return }
}

$configDir = Join-Path $env:LOCALAPPDATA "tgllm"
$removeConfig = [bool]$RemoveConfig
if (-not $removeConfig -and -not $isPortable -and
    (Test-Path -LiteralPath $configDir)) {
    if ($script:AutoYes) {
        # Deleting user data never defaults to yes, even in unattended mode.
        Write-Note "Kept your config and history in $configDir (pass -RemoveConfig to delete them)"
    } else {
        $removeConfig = Confirm-Yes "Also delete your config and chat history in $configDir?"
    }
}
if ($removeConfig -and (Test-Path -LiteralPath $configDir) -and -not $isPortable) {
    Remove-Item -LiteralPath $configDir -Recurse -Force
    Write-Ok "Removed $configDir"
} elseif ((Test-Path -LiteralPath $configDir) -and -not $isPortable) {
    Write-Note "Kept your config and history in $configDir"
}

Write-Host ""
Write-Ok "Uninstall complete"
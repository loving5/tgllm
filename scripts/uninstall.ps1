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

Write-Step "tgllm uninstaller"

if ($Destination) {
    $dest = [IO.Path]::GetFullPath([Environment]::ExpandEnvironmentVariables($Destination.Trim().Trim('"')))
} else {
    $answer = Read-Host "Install location [$DefaultDest]"
    $dest = if ([string]::IsNullOrWhiteSpace($answer)) { $DefaultDest } else { $answer }
    $dest = [IO.Path]::GetFullPath([Environment]::ExpandEnvironmentVariables($dest))
}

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

$removedPath = Remove-UserPath (Get-UserPath) $dest
if ($removedPath) { Write-Ok "Removed from your user PATH" } else { Write-Note "No PATH entry to remove" }

Remove-Item -LiteralPath $dest -Recurse -Force
Write-Ok "Removed $dest"

$configDir = Join-Path $env:LOCALAPPDATA "tgllm"
$removeConfig = [bool]$RemoveConfig
if (-not $removeConfig -and -not $isPortable -and
    (Test-Path -LiteralPath $configDir)) {
    $removeConfig = Confirm-Yes "Also delete your config and chat history in $configDir?"
}
if ($removeConfig -and (Test-Path -LiteralPath $configDir) -and -not $isPortable) {
    Remove-Item -LiteralPath $configDir -Recurse -Force
    Write-Ok "Removed $configDir"
} elseif ((Test-Path -LiteralPath $configDir) -and -not $isPortable) {
    Write-Note "Kept your config and history in $configDir"
}

Write-Host ""
Write-Ok "Uninstall complete"
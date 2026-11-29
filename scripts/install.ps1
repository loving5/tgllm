# tgllm Windows installer.
#
# Puts tgllm in a folder you choose, with its own Python environment inside it.
# Nothing is installed globally and nothing else on your system is modified
# except (optionally) your user PATH.
#
# Usage:
#   .\install.ps1 [-Destination <path>] [-Yes] [-NoPath] [-Portable] [-NoSetup]
#
# One-liner from the repo:
#   iwr -useb https://raw.githubusercontent.com/loving5/tgllm/main/scripts/install.ps1 | iex

[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$Destination,
    [switch]$Yes,
    [switch]$NoPath,
    [switch]$Portable,
    [switch]$NoSetup
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
# true when run via -File (a real script); false when piped through iex,
# where "exit" would close the caller's terminal window
$script:IsFile = [bool]$PSCommandPath

$Repo = "loving5/tgllm"
$DefaultDest = Join-Path $env:LOCALAPPDATA "Programs\tgllm"
$script:AutoYes = [bool]$Yes

function Write-Step([string]$msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Write-Ok([string]$msg) { Write-Host "[ok] $msg" -ForegroundColor Green }
function Write-Note([string]$msg) { Write-Host "[!] $msg" -ForegroundColor Yellow }

function Ask-YesNo([string]$Question, [bool]$Default = $true) {
    if ($script:AutoYes) {
        Write-Host "$Question -> $(if ($Default) { 'yes' } else { 'no' })"
        return $Default
    }
    $hint = if ($Default) { "Y/n" } else { "y/N" }
    $answer = Read-Host "$Question [$hint]"
    if ([string]::IsNullOrWhiteSpace($answer)) { return $Default }
    return $answer.Trim().ToLower().StartsWith("y")
}

function Resolve-FullPath([string]$path) {
    $expanded = [Environment]::ExpandEnvironmentVariables($path.Trim().Trim('"'))
    return [IO.Path]::GetFullPath($expanded)
}

function Get-PythonInfo {
    $attempts = @()
    if (Get-Command python -ErrorAction SilentlyContinue) { $attempts += "python" }
    if (Get-Command py -ErrorAction SilentlyContinue) { $attempts += "py -3" }
    $probe = "import sys,json;print(json.dumps({'exe':sys.executable,'ok':sys.version_info>=(3,10)}))"
    foreach ($cmd in $attempts) {
        try {
            $raw = Invoke-Expression "$cmd -c `"$probe`"" 2>$null
            if (-not $raw) { continue }
            $info = ($raw | Select-Object -Last 1) | ConvertFrom-Json
            if ($info.ok) { return $info }
        } catch { }
    }
    return $null
}

function Get-UserPath {
    return [Environment]::GetEnvironmentVariable("Path", "User")
}

function Test-PathEntry([string]$userPath, [string]$folder) {
    if (-not $userPath) { return $false }
    return ($userPath -split ';' | Where-Object { $_ -ne '' } |
        Where-Object { $_.TrimEnd('\') -ieq $folder.TrimEnd('\') }).Count -gt 0
}

function Add-UserPath([string]$folder) {
    $current = Get-UserPath
    if (Test-PathEntry $current $folder) { return $false }
    $parts = @()
    if ($current) { $parts = @($current -split ';' | Where-Object { $_ -ne '' }) }
    $parts += $folder
    [Environment]::SetEnvironmentVariable("Path", ($parts -join ';'), "User")
    return $true
}

# ---------- destination ----------

Write-Step "tgllm installer"

if ($Destination) {
    $dest = Resolve-FullPath $Destination
} elseif ($script:AutoYes) {
    $dest = Resolve-FullPath $DefaultDest
} else {
    while ($true) {
        $answer = Read-Host "Install location [$DefaultDest]"
        $dest = if ([string]::IsNullOrWhiteSpace($answer)) {
            Resolve-FullPath $DefaultDest
        } else {
            Resolve-FullPath $answer
        }
        if (Test-Path -LiteralPath $dest -PathType Leaf) {
            Write-Note "That path is a file, not a folder."
            continue
        }
        if ((Test-Path -LiteralPath $dest) -and
            (@(Get-ChildItem -LiteralPath $dest -Force -ErrorAction SilentlyContinue).Count -gt 0)) {
            if (-not (Ask-YesNo "Folder '$dest' is not empty. Install into it anyway?" $false)) {
                continue
            }
        }
        break
    }
}

if ($PSCmdlet -and -not $PSCmdlet.ShouldProcess($dest, "Install tgllm")) { return }
New-Item -ItemType Directory -Path $dest -Force | Out-Null
Write-Ok "Install folder: $dest"

# ---------- python ----------

Write-Step "Looking for Python 3.10 or newer"
$python = Get-PythonInfo
if (-not $python) {
    Write-Host ""
    Write-Host "Python 3.10+ was not found." -ForegroundColor Red
    Write-Host "Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'),"
    Write-Host "then run this installer again."
    if ($script:IsFile) { exit 1 } else { return }
}
Write-Ok "Using Python: $($python.exe)"

# ---------- venv + tgllm ----------

$venvDir = Join-Path $dest ".venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"

if (-not (Test-Path -LiteralPath $venvPython)) {
    Write-Step "Creating a private Python environment"
    & $python.exe -m venv $venvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython)) {
        Write-Host "Could not create the virtual environment in $venvDir" -ForegroundColor Red
        if ($script:IsFile) { exit 1 } else { return }
    }
}
Write-Ok "Environment: $venvDir"

Write-Step "Downloading tgllm"
$installTarget = $null
try {
    $release = Invoke-RestMethod `
        -Uri "https://api.github.com/repos/$Repo/releases/latest" `
        -Headers @{ "User-Agent" = "tgllm-installer"; "Accept" = "application/vnd.github+json" }
    $asset = $release.assets | Where-Object { $_.name -like "tgllm-*.whl" } | Select-Object -First 1
    if ($asset) {
        $tmpDir = Join-Path ([IO.Path]::GetTempPath()) ("tgllm-install-" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $tmpDir -Force | Out-Null
        $wheel = Join-Path $tmpDir $asset.name
        Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $wheel -UseBasicParsing
        $installTarget = $wheel
        Write-Ok "Release $($release.tag_name)"
    }
} catch {
    Write-Note "Could not reach the GitHub releases API: $($_.Exception.Message)"
}

if ($installTarget) {
    & $venvPython -m pip install --no-cache-dir --disable-pip-version-check $installTarget
    Remove-Item -LiteralPath (Split-Path -Parent $installTarget) -Recurse -Force -ErrorAction SilentlyContinue
} else {
    Write-Step "Falling back to installing from git"
    & $venvPython -m pip install --no-cache-dir --disable-pip-version-check "git+https://github.com/$Repo.git"
}
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing tgllm failed. See the pip output above." -ForegroundColor Red
    if ($script:IsFile) { exit 1 } else { return }
}
Write-Ok "tgllm installed"

# ---------- launcher ----------

$shim = Join-Path $dest "tgllm.cmd"
$shimLines = @("@echo off")
if ($Portable) { $shimLines += 'set "TGLLM_CONFIG=%~dp0config.json"' }
$shimLines += '"%~dp0.venv\Scripts\python.exe" -m tgllm %*'
Set-Content -LiteralPath $shim -Value $shimLines -Encoding Ascii
Write-Ok "Launcher: $shim"

# ---------- PATH ----------

$addedToPath = $false
if (-not $NoPath -and -not (Test-PathEntry (Get-UserPath) $dest)) {
    if (Ask-YesNo "Add '$dest' to your user PATH so 'tgllm' works anywhere?" $true) {
        $addedToPath = Add-UserPath $dest
        if ($addedToPath) {
            $env:PATH = "$dest;$env:PATH"
            Write-Ok "Added to your user PATH (open a new terminal to keep it)"
        }
    }
} elseif (Test-PathEntry (Get-UserPath) $dest) {
    Write-Ok "Already on your PATH"
}

# ---------- done ----------

Write-Host ""
Write-Ok "tgllm is ready"
Write-Host "    Folder:     $dest"
if ($Portable) {
    Write-Host "    Config:     $(Join-Path $dest 'config.json') (portable mode)"
} else {
    Write-Host "    Config:     $env:APPDATA\tgllm\config.json"
}
if ($addedToPath) {
    Write-Host "    Command:    tgllm  (available in a new terminal)"
} else {
    Write-Host "    Command:    $shim"
}
Write-Host "    Uninstall:  .\scripts\uninstall.ps1 -Destination `"$dest`""
Write-Host ""

if (-not $NoSetup) {
    if (Ask-YesNo "Run 'tgllm setup' now?" $true) {
        & $shim setup
    }
}
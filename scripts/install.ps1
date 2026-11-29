# tgllm Windows installer.
#
# Puts tgllm in a folder you choose, with its own Python environment inside it.
# Nothing is installed globally and nothing else on your system is modified
# except (optionally) your user PATH.
#
# Usage:
#   .\install.ps1 [-Destination <path>] [-Yes] [-NoPath] [-Portable] [-NoSetup]
#                 [-WheelPath <file.whl>]
#
# -Destination is used exactly as given. The interactive picker treats your
# choice as a location and creates a "tgllm" folder inside it.
#
# One-liner from the repo:
#   irm https://raw.githubusercontent.com/loving5/tgllm/main/scripts/install.ps1 | iex

[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$Destination,
    [switch]$Yes,
    [switch]$NoPath,
    [switch]$Portable,
    [switch]$NoSetup,
    [string]$WheelPath
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
# true when run via -File; false when piped through iex, where "exit" would
# close the caller's terminal window
$script:IsFile = [bool]$PSCommandPath
$script:AutoYes = [bool]$Yes

$Repo = "loving5/tgllm"
$DefaultDest = Join-Path $env:LOCALAPPDATA "Programs\tgllm"

function Write-Step([string]$msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Write-Ok([string]$msg) { Write-Host "[ok] $msg" -ForegroundColor Green }
function Write-Note([string]$msg) { Write-Host "[!] $msg" -ForegroundColor Yellow }

function Fail([string]$msg) {
    Write-Host ""
    Write-Host $msg -ForegroundColor Red
    if ($script:IsFile) { exit 1 }
    throw "tgllm install failed: $msg"
}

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

function Get-UserPath {
    return [Environment]::GetEnvironmentVariable("Path", "User")
}

function Normalize-PathEntry([string]$entry) {
    return $entry.Trim().TrimEnd('\', '/').Replace('/', '\').ToLowerInvariant()
}

function Test-PathEntry([string]$userPath, [string]$folder) {
    if (-not $userPath) { return $false }
    $target = Normalize-PathEntry $folder
    $entries = $userPath -split ';' | Where-Object { $_ -ne '' }
    foreach ($entry in $entries) {
        if ((Normalize-PathEntry $entry) -eq $target) { return $true }
    }
    return $false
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

function Resolve-Destination([string]$path) {
    $expanded = [Environment]::ExpandEnvironmentVariables($path.Trim().Trim('"'))
    if ($expanded -match '^~($|[\\/])') {
        $expanded = $HOME + $expanded.Substring(1)
    }
    try {
        $resolved = [IO.Path]::GetFullPath($expanded)
    } catch {
        Write-Note "That path isn't valid: $($_.Exception.Message)"
        return $null
    }
    if (Test-Path -LiteralPath $resolved -PathType Leaf) {
        Write-Note "That's a file, not a folder."
        return $null
    }
    if ($resolved -eq [IO.Path]::GetPathRoot($resolved)) {
        Write-Note "Pick a folder, not a drive root."
        return $null
    }
    return $resolved
}

function Test-FolderHasContent([string]$path) {
    return (Test-Path -LiteralPath $path) -and
           (@(Get-ChildItem -LiteralPath $path -Force -ErrorAction SilentlyContinue).Count -gt 0)
}

function Get-InstallTarget([string]$location) {
    # The picker chooses where to install *into*, so keep the app in a folder
    # named "tgllm" unless the chosen path already ends with that name or is
    # already an install (older installs may live in a differently named
    # folder — re-picking one must update it, not nest a new folder inside).
    # (-Destination skips this and is used verbatim.)
    $trimmed = $location.Trim().TrimEnd('\', '/')
    if (-not $trimmed) { return $location }
    if ((Split-Path -Leaf $trimmed) -ieq "tgllm") { return $trimmed }
    if (Test-ExistingInstall $trimmed) { return $trimmed }
    return Join-Path $trimmed "tgllm"
}

# ---------- folder picker ----------

function Show-FolderDialog([string]$InitialPath) {
    # Opens the native Windows folder dialog in a separate STA process,
    # because pwsh 7 runs MTA by default.
    if ($env:TGLLM_NO_GUI) { return $null }
    if (-not [Environment]::UserInteractive) { return $null }

    $outFile = Join-Path ([IO.Path]::GetTempPath()) ("tgllm-dir-" + [guid]::NewGuid().ToString("N") + ".txt")
    $code = @'
Add-Type -AssemblyName System.Windows.Forms
$dlg = New-Object System.Windows.Forms.FolderBrowserDialog
$dlg.Description = "Choose where to create the tgllm folder"
$dlg.UseDescriptionForTitle = $true
$dlg.ShowNewFolderButton = $true
if ($env:TGLLM_INITIAL -and (Test-Path -LiteralPath $env:TGLLM_INITIAL)) { $dlg.SelectedPath = $env:TGLLM_INITIAL }
if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
    [IO.File]::WriteAllText($env:TGLLM_OUTFILE, $dlg.SelectedPath)
}
'@

    $oldInitial = $env:TGLLM_INITIAL
    $oldOut = $env:TGLLM_OUTFILE
    $env:TGLLM_INITIAL = $InitialPath
    $env:TGLLM_OUTFILE = $outFile
    try {
        $hostExe = (Get-Process -Id $PID).Path
        $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($code))
        Start-Process -FilePath $hostExe `
            -ArgumentList "-NoProfile", "-STA", "-EncodedCommand", $encoded `
            -Wait -WindowStyle Hidden
        if (Test-Path -LiteralPath $outFile) {
            $picked = (Get-Content -LiteralPath $outFile -Raw).Trim()
            if ($picked) { return $picked }
        }
    } catch {
        Write-Note "Couldn't open the folder dialog: $($_.Exception.Message)"
    } finally {
        Remove-Item -LiteralPath $outFile -Force -ErrorAction SilentlyContinue
        $env:TGLLM_INITIAL = $oldInitial
        $env:TGLLM_OUTFILE = $oldOut
    }
    return $null
}

function Read-InstallLocation {
    while ($true) {
        Write-Host ""
        Write-Host "Where should tgllm be installed?" -ForegroundColor White
        Write-Host "  1) $DefaultDest  (suggested)"
        Write-Host "  2) Browse for a location..."
        Write-Host "  3) Type a location..."
        Write-Host "tgllm goes into a folder named 'tgllm' inside the location you pick."
        $answer = Read-Host "Choice [1]"
        $choice = if ([string]::IsNullOrWhiteSpace($answer)) { "1" } else { $answer.Trim() }

        if ($choice -eq "1") {
            $candidate = $DefaultDest
        } elseif ($choice -in @("2", "b", "browse")) {
            $initial = Split-Path -Parent $DefaultDest
            $picked = Show-FolderDialog $initial
            if (-not $picked) {
                Write-Note "No location chosen. Pick an option again."
                continue
            }
            $candidate = Get-InstallTarget $picked
        } elseif ($choice -in @("3", "t", "type")) {
            $typed = Read-Host "Location"
            if ([string]::IsNullOrWhiteSpace($typed)) { continue }
            $candidate = Get-InstallTarget $typed
        } else {
            # allow typing a location straight at the menu
            $candidate = Get-InstallTarget $choice
        }

        $resolved = Resolve-Destination $candidate
        if ($resolved) { return $resolved }
    }
}

# ---------- existing install ----------

function Test-ExistingInstall([string]$dest) {
    return (Test-Path -LiteralPath (Join-Path $dest "tgllm.cmd")) -or
           (Test-Path -LiteralPath (Join-Path $dest ".venv\Scripts\python.exe"))
}

function Read-ExistingAction {
    if ($script:AutoYes) { return "update" }
    Write-Host ""
    Write-Host "tgllm is already installed in this folder." -ForegroundColor White
    Write-Host "  1) Update to the latest version (keeps config and history)"
    Write-Host "  2) Fresh reinstall (rebuilds the environment, keeps config)"
    Write-Host "  3) Choose a different folder"
    Write-Host "  4) Cancel"
    while ($true) {
        $answer = Read-Host "Choice [1]"
        switch (($answer.Trim())) {
            "" { return "update" }
            "1" { return "update" }
            "2" { return "reinstall" }
            "3" { return "different" }
            "4" { return "cancel" }
            default { Write-Note "Enter 1, 2, 3 or 4." }
        }
    }
}

# ---------- python ----------

function Get-PythonInfo {
    $probe = "import sys,json;print(json.dumps({'exe':sys.executable,'ok':sys.version_info>=(3,10)}))"
    $candidates = @(
        @{ Exe = "python"; Extra = @() },
        @{ Exe = "py"; Extra = @("-3") }
    )
    foreach ($candidate in $candidates) {
        if (-not (Get-Command $candidate.Exe -ErrorAction SilentlyContinue)) { continue }
        try {
            $argList = @($candidate.Extra) + @("-c", $probe)
            $raw = & $candidate.Exe @argList 2>$null
            if ($LASTEXITCODE -ne 0 -or -not $raw) { continue }
            $info = ($raw | Select-Object -Last 1) | ConvertFrom-Json
            if ($info.ok) { return $info }
        } catch { }
    }
    return $null
}

function Ensure-Venv([string]$PythonExe, [string]$Dest, [bool]$Fresh) {
    $venvDir = Join-Path $Dest ".venv"
    $venvPython = Join-Path $venvDir "Scripts\python.exe"

    if ($Fresh -and (Test-Path -LiteralPath $venvDir)) {
        Remove-Item -LiteralPath $venvDir -Recurse -Force
    }
    if (-not $Fresh -and (Test-Path -LiteralPath $venvPython)) {
        & $venvPython -c "print('ok')" *> $null
        if ($LASTEXITCODE -eq 0) { return $venvPython }
        Write-Note "The existing environment looks broken; rebuilding it."
        Remove-Item -LiteralPath $venvDir -Recurse -Force -ErrorAction SilentlyContinue
    }

    Write-Step "Creating a private Python environment"
    & $PythonExe -m venv $venvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython)) {
        Fail "Could not create the virtual environment in $venvDir"
    }
    return $venvPython
}

function Test-WheelChecksum([string]$Wheel, [string]$Digest) {
    if (-not ($Digest -and $Digest.StartsWith("sha256:"))) {
        Write-Note "No SHA-256 was published for this wheel; installing without verification."
        return
    }
    $expected = $Digest.Substring(7).ToLowerInvariant()
    $actual = (Get-FileHash -LiteralPath $Wheel -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected) {
        Fail "The downloaded wheel failed its checksum check, so nothing was installed."
    }
    Write-Ok "Checksum verified"
}

function Get-ReleaseWheel {
    try {
        $release = Invoke-RestMethod `
            -Uri "https://api.github.com/repos/$Repo/releases/latest" `
            -Headers @{ "User-Agent" = "tgllm-installer"; "Accept" = "application/vnd.github+json" }
    } catch {
        Write-Note "Could not reach the GitHub releases API: $($_.Exception.Message)"
        return $null
    }
    $asset = $release.assets | Where-Object { $_.name -like "tgllm-*.whl" } | Select-Object -First 1
    if (-not $asset) { return $null }

    $dir = Join-Path ([IO.Path]::GetTempPath()) ("tgllm-install-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    $wheel = Join-Path $dir $asset.name
    try {
        Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $wheel -UseBasicParsing
        Test-WheelChecksum $wheel $asset.digest
        Write-Ok "Downloaded $($release.tag_name)"
        return @{ Wheel = $wheel; Dir = $dir }
    } catch {
        Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
        throw
    }
}

function Resolve-WheelSource([string]$LocalWheel) {
    # Returns @{ Wheel; Dir } for a downloaded/local wheel, or $null when the
    # user agreed to install from git instead. Fails hard otherwise.
    if ($LocalWheel) {
        if (-not (Test-Path -LiteralPath $LocalWheel -PathType Leaf)) {
            Fail "The wheel given with -WheelPath doesn't exist: $LocalWheel"
        }
        $wheel = (Resolve-Path -LiteralPath $LocalWheel).Path
        Write-Ok "Using local wheel: $wheel"
        return @{ Wheel = $wheel; Dir = $null }
    }
    $download = Get-ReleaseWheel
    if ($download) { return $download }
    # Unverified fallback: ask first. -Yes answers the default ("no"), so
    # automation never silently bypasses the checksum path.
    $useGit = Ask-YesNo ("Could not download the verified release. " +
                         "Install from git main instead (no checksum)?") $false
    if (-not $useGit) {
        Fail ("Nothing was installed. Try again later, or pass a known-good " +
              "wheel with -WheelPath.")
    }
    Write-Note "Installing from git main without checksum verification."
    return $null
}

# ---------- banner ----------

Write-Step "tgllm installer"

# ---------- destination ----------

if ($Destination) {
    $dest = Resolve-Destination $Destination
    if (-not $dest) { Fail "The destination given with -Destination isn't usable: $Destination" }
    $destFromArgument = $true
} elseif ($script:AutoYes) {
    $dest = [IO.Path]::GetFullPath($DefaultDest)
    $destFromArgument = $true
} else {
    $dest = Read-InstallLocation
    $destFromArgument = $false
}

$fresh = $false
while ($true) {
    if (Test-ExistingInstall $dest) {
        $action = Read-ExistingAction
        if ($action -eq "update") {
            Write-Ok "Updating the existing install"
            break
        } elseif ($action -eq "reinstall") {
            Write-Ok "Doing a fresh reinstall"
            $fresh = $true
            break
        } elseif ($action -eq "different") {
            $dest = Read-InstallLocation
            $destFromArgument = $false
            continue
        } else {
            Write-Host "Cancelled."
            return
        }
    } elseif (Test-FolderHasContent $dest) {
        if ($script:AutoYes) { break }
        if (Ask-YesNo "Folder '$dest' is not empty. Use it anyway?" $false) { break }
        if ($destFromArgument) { Fail "The destination given with -Destination is not empty: $Destination" }
        $dest = Read-InstallLocation
    } else {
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
    Fail ("Python 3.10+ was not found. Install it from https://www.python.org/downloads/ " +
          "(tick 'Add python.exe to PATH'), then run this installer again.")
}
Write-Ok "Using Python: $($python.exe)"

# ---------- wheel ----------

# Resolve the wheel before building the environment, so a download or
# checksum failure leaves nothing behind.
Write-Step "Getting tgllm"
$download = Resolve-WheelSource $WheelPath

# ---------- environment ----------

$venvPython = Ensure-Venv -PythonExe $python.exe -Dest $dest -Fresh $fresh
Write-Ok "Environment: $(Join-Path $dest '.venv')"

# ---------- tgllm ----------

Write-Step "Installing tgllm"
try {
    if ($download) {
        & $venvPython -m pip install --no-cache-dir --disable-pip-version-check $download.Wheel
    } else {
        & $venvPython -m pip install --no-cache-dir --disable-pip-version-check "git+https://github.com/$Repo.git"
    }
    if ($LASTEXITCODE -ne 0) {
        Fail "Installing tgllm failed. See the pip output above."
    }
} finally {
    if ($download -and $download.Dir) {
        Remove-Item -LiteralPath $download.Dir -Recurse -Force -ErrorAction SilentlyContinue
    }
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
if (-not $NoPath) {
    if (Test-PathEntry (Get-UserPath) $dest) {
        Write-Ok "Already on your PATH"
    } elseif (Ask-YesNo "Add '$dest' to your user PATH so 'tgllm' works anywhere?" $true) {
        if (Add-UserPath $dest) {
            $env:PATH = "$dest;$env:PATH"
            $addedToPath = $true
            Write-Ok "Added to your user PATH (open a new terminal to keep it)"
        }
    }
}

# ---------- done ----------

Write-Host ""
Write-Ok "tgllm is ready"
Write-Host "    Folder:     $dest"
if ($Portable) {
    Write-Host "    Config:     $(Join-Path $dest 'config.json') (portable mode)"
} else {
    Write-Host "    Config:     $env:LOCALAPPDATA\tgllm\config.json"
}
if ($addedToPath) {
    Write-Host "    Command:    tgllm  (available in a new terminal)"
} else {
    Write-Host "    Command:    $shim"
}
Write-Host "    Uninstall:  irm https://raw.githubusercontent.com/$Repo/main/scripts/uninstall.ps1 | iex"
Write-Host "                (enter the tgllm folder when asked; from a clone: .\scripts\uninstall.ps1 -Destination `"$dest`")"
Write-Host ""

if (-not $NoSetup -and -not $script:AutoYes) {
    if (Ask-YesNo "Run 'tgllm setup' now?" $true) {
        & $shim setup
    }
} elseif (-not $NoSetup) {
    Write-Note "Skipped the setup prompt (-Yes). Run 'tgllm setup' when you're ready."
}
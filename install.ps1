<#
.SYNOPSIS
    Installs AgentView into a local .venv, ensures Playwright Chromium is ready,
    and links this repository as a skill via NTFS Directory Junctions.

.DESCRIPTION
    Strict Windows PowerShell 5.1 compatible installer for AgentView.
#>

$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvDir = Join-Path $RepoRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPlaywright = Join-Path $VenvDir "Scripts\playwright.exe"

Write-Host "[agentview] Repository root: $RepoRoot"

# 1. Create or reuse .venv
if (-not (Test-Path -LiteralPath $VenvPython)) {
    $pythonCmd = Get-Command python -ErrorAction SilentlyContinue
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue

    if ($null -ne $pythonCmd) {
        Write-Host "[agentview] Creating virtual environment at $VenvDir..."
        python -m venv "$VenvDir"
        if ($LASTEXITCODE -ne 0) {
            Write-Error "Failed to create virtual environment using 'python -m venv' (exit code $LASTEXITCODE)."
            exit $LASTEXITCODE
        }
    } elseif ($null -ne $pyLauncher) {
        Write-Host "[agentview] Creating virtual environment at $VenvDir using py -3..."
        py -3 -m venv "$VenvDir"
        if ($LASTEXITCODE -ne 0) {
            Write-Error "Failed to create virtual environment using 'py -3 -m venv' (exit code $LASTEXITCODE)."
            exit $LASTEXITCODE
        }
    } else {
        Write-Error "Python 3.10+ was not found on PATH. Install Python and re-run install.ps1."
        exit 1
    }
} else {
    Write-Host "[agentview] Reusing existing virtual environment at $VenvDir."
}

if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Error "Expected virtual environment Python at '$VenvPython', but it was not found."
    exit 1
}

# 2. Upgrade pip cleanly (optional / non-fatal)
Write-Host "[agentview] Upgrading pip (optional)..."
$prevErrorAction = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& "$VenvPython" -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) {
    Write-Warning "[agentview] pip upgrade returned exit code $LASTEXITCODE; continuing with existing pip."
}
$ErrorActionPreference = $prevErrorAction

# 3. Install AgentView in editable mode
Write-Host "[agentview] Installing AgentView package in editable mode..."
$prevErrorAction = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& "$VenvPython" -m pip install -e "$RepoRoot"
$pipExit = $LASTEXITCODE
$ErrorActionPreference = $prevErrorAction
if ($pipExit -ne 0) {
    Write-Error "Failed to install AgentView package (exit code $pipExit)."
    exit $pipExit
}

# 4. Check system Chrome / Edge and ensure Playwright Chromium is installed
$BrowserCandidates = @(
    "C:\Program Files\Google\Chrome\Application\chrome.exe",
    "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "C:\Program Files\Microsoft\Edge\Application\msedge.exe"
)

$DetectedBrowsers = @()
foreach ($browserPath in $BrowserCandidates) {
    if (Test-Path -LiteralPath $browserPath) {
        $DetectedBrowsers += $browserPath
    }
}

if ($DetectedBrowsers.Count -gt 0) {
    Write-Host "[agentview] Detected system Chromium browser(s):"
    foreach ($detected in $DetectedBrowsers) {
        Write-Host "  - $detected"
    }
    Write-Host "[agentview] Ensuring Playwright Chromium runtime is also ready..."
} else {
    Write-Host "[agentview] No system Chrome or Edge detected in standard paths; installing Playwright Chromium runtime..."
}

$prevErrorAction = $ErrorActionPreference
$ErrorActionPreference = "Continue"
if (Test-Path -LiteralPath $VenvPlaywright) {
    & "$VenvPlaywright" install chromium
    $pwExit = $LASTEXITCODE
} else {
    & "$VenvPython" -m playwright install chromium
    $pwExit = $LASTEXITCODE
}
$ErrorActionPreference = $prevErrorAction
if ($pwExit -ne 0) {
    Write-Error "Failed to install Playwright Chromium (exit code $pwExit)."
    exit $pwExit
}

# 5. Link repository into agent skill directories via NTFS Directory Junctions
$SkillLinks = @(
    (Join-Path $HOME ".claude\skills\agentview"),
    (Join-Path $HOME ".gemini\skills\agentview"),
    (Join-Path $HOME ".codex\skills\agentview"),
    (Join-Path $HOME ".cursor\skills\agentview")
)

foreach ($LinkPath in $SkillLinks) {
    $ParentDir = Split-Path -Parent $LinkPath
    if (-not (Test-Path -LiteralPath $ParentDir)) {
        New-Item -ItemType Directory -Path $ParentDir -Force | Out-Null
    }

    $ExistingItem = Get-Item -LiteralPath $LinkPath -Force -ErrorAction SilentlyContinue
    if ($null -ne $ExistingItem) {
        $IsReparsePoint = ($ExistingItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
        if ($IsReparsePoint) {
            Write-Host "[agentview] Replacing existing junction at $LinkPath..."
            (Get-Item -LiteralPath $LinkPath -Force).Delete()
        } else {
            Write-Warning "[agentview] Skipping '$LinkPath': a non-junction file or directory already exists. Move or remove it manually to link AgentView."
            continue
        }
    }

    New-Item -ItemType Junction -Path $LinkPath -Target $RepoRoot | Out-Null
    Write-Host "[agentview] Linked $LinkPath -> $RepoRoot"
}

Write-Host ""
Write-Host "[agentview] Installation complete."
Write-Host "[agentview] Run an audit with:"
Write-Host "  `$env:PYTHONUTF8 = `"1`"; & `"$VenvPython`" `"$RepoRoot\scripts\run_audit.py`" audit `"https://example.com`" --viewport desktop --fast --out-dir ./.agentview-out"

#requires -Version 5.1
<#
.SYNOPSIS
    Start the local DataOps GuardAgent console. Press Ctrl+C to stop both services.
.EXAMPLE
    .\start_local.ps1 -SmokeTest -ApiPort 8067 -WebPort 5167
#>
[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [switch]$SkipInstall,
    [switch]$SmokeTest,
    [ValidateRange(1024,65535)][int]$ApiPort = 8000,
    [ValidateRange(1024,65535)][int]$WebPort = 5173
)

# Keep the entry point ASCII so Windows PowerShell 5.1 and PowerShell 7 agree.
$ErrorActionPreference = 'Stop'

function Test-GuardDependencyStamp {
    param([string]$Stamp, [string]$Fingerprint)
    return (Test-Path -LiteralPath $Stamp -PathType Leaf) -and
        (([string](Get-Content -LiteralPath $Stamp -Raw)).Trim() -eq $Fingerprint)
}

function Assert-GuardPortAvailable {
    param([int]$Port)
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
    try {
        $listener.ExclusiveAddressUse = $true
        $listener.Start()
    } catch {
        throw "Port $Port is unavailable. Pick different -ApiPort and -WebPort values."
    } finally {
        $listener.Stop()
    }
}

$previousUtf8 = $env:PYTHONUTF8
Push-Location -LiteralPath $PSScriptRoot
try {
    $env:PYTHONUTF8 = '1'
    if ($ApiPort -eq $WebPort) { throw '-ApiPort and -WebPort must be different.' }
    Assert-GuardPortAvailable -Port $ApiPort
    Assert-GuardPortAvailable -Port $WebPort

    if (-not (Get-Command node.exe -ErrorAction SilentlyContinue) -or
        -not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) {
        throw 'Install Node.js 22.12+ and npm, then reopen PowerShell.'
    }
    $nodeVersion = [version](& node.exe -p 'process.versions.node')
    if ($nodeVersion -lt [version]'22.12.0') {
        throw 'Install Node.js 22.12 or newer (Node.js 24 recommended).'
    }

    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        if ($SkipInstall) { throw 'Missing .venv. Run without -SkipInstall once.' }
        Write-Host '[1/3] Creating the project Python environment...'
        if (Get-Command py.exe -ErrorAction SilentlyContinue) {
            & py.exe -3 -m venv .venv
        } elseif (Get-Command python.exe -ErrorAction SilentlyContinue) {
            & python.exe -m venv .venv
        } else {
            throw 'Install Python 3.10+ with pip and venv, then reopen PowerShell.'
        }
        if ($LASTEXITCODE -ne 0) { throw 'Python could not create .venv.' }
    }
    & $python -c 'import sys; sys.exit(sys.version_info < (3, 10))'
    if ($LASTEXITCODE -ne 0) { throw 'The project .venv needs Python 3.10 or newer.' }

    $vite = 'frontend\node_modules\vite\bin\vite.js'
    if (-not $SkipInstall) {
        # Save stamps only after successful installs. Matching files skip network access.
        $pythonStamp = '.venv\.guard-requirements'
        $pythonHash = (Get-FileHash -LiteralPath 'requirements.txt','requirements-dev.txt').Hash -join '-'
        if (-not (Test-GuardDependencyStamp $pythonStamp $pythonHash)) {
            Write-Host '[1/3] Installing Python dependencies...'
            & $python -m pip install --disable-pip-version-check -r requirements-dev.txt
            if ($LASTEXITCODE -ne 0) { throw 'pip install failed. Check Python and package index connectivity.' }
            Set-Content -LiteralPath $pythonStamp -Value $pythonHash -Encoding Ascii
        }
        $npmStamp = 'frontend\node_modules\.guard-lock'
        $npmHash = (Get-FileHash -LiteralPath 'frontend\package.json','frontend\package-lock.json').Hash -join '-'
        if (-not (Test-Path -LiteralPath $vite) -or -not (Test-GuardDependencyStamp $npmStamp $npmHash)) {
            Write-Host '[2/3] Installing locked frontend dependencies...'
            & npm.cmd --prefix frontend ci --include=dev --no-audit --no-fund
            if ($LASTEXITCODE -ne 0) { throw 'npm ci failed. Check Node.js and registry connectivity.' }
            Set-Content -LiteralPath $npmStamp -Value $npmHash -Encoding Ascii
        }
    }
    if (-not (Test-Path -LiteralPath $vite)) {
        throw 'Vite is missing. Run without -SkipInstall once.'
    }
    Write-Host '[3/3] Starting DataOps GuardAgent on loopback...'
    $launchArgs = @('-m', 'scripts.smoke_test', '--api-port', $ApiPort, '--web-port', $WebPort)
    if (-not $SmokeTest) { $launchArgs += '--serve' }
    if ($NoBrowser) { $launchArgs += '--no-browser' }
    & $python @launchArgs
    if ($LASTEXITCODE -notin @(0, 130, -1073741510)) {
        throw 'DataOps GuardAgent failed. Check the startup messages above.'
    }
} finally {
    $env:PYTHONUTF8 = $previousUtf8
    Pop-Location
}

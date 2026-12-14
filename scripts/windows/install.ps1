# install.ps1 - WS Skim install / update for Windows.
#
# The Windows installer (WS-Skim-Setup.exe) runs this for you.  From a git
# checkout, run it from inside the tree:
#
#     git clone https://github.com/wa1hco/WS-Skim.git C:\ws-skim
#     cd C:\ws-skim
#     .\scripts\windows\install.ps1
#
# Re-runnable: existing venv is reused when compatible, requirements
# re-resolved.  Uses the venv's python.exe directly so there are no
# PowerShell execution-policy concerns - no activate step required.
#
# Python / NumPy policy
# --------------------
# Supported range comes from pyproject.toml requires-python (a line like
# >=3.10,<3.13).  Prefer the newest supported version (3.12, then 3.11,
# then 3.10).  Newer Pythons are refused: numpy==1.26.4 (UHD ABI) has
# official wheels only through 3.12.  If none of those is installed,
# install official CPython 3.12 for this user.
#
# Also installs Ettus UHD (WinUSB + B210 FPGA/FX3 firmware images) via
# scripts\windows\Install-UhdWindows.ps1 unless -SkipUhd is passed.  That step needs
# admin + internet the first time (~233 MB).  Python `import uhd` still
# requires the B210 kit env\ or conda-forge uhd (no Windows pip wheels).

param(
    [switch]$SkipUhd,
    # Set by WS-Skim-Setup.exe: keep the console open on failure so the
    # user can read the error before the window closes.
    [switch]$PauseOnError
)

$ErrorActionPreference = 'Stop'

function Exit-Install([int] $Code) {
    if ($Code -ne 0 -and $PauseOnError) {
        Write-Host ''
        Read-Host 'WS Skim setup did not finish. Press Enter to close this window'
    }
    exit $Code
}

trap {
    Write-Host "ERROR: $_" -ForegroundColor Red
    Exit-Install 1
}

# Always operate relative to the script's own directory so PowerShell's
# (frequently-resetting) cwd never confuses us.
$RepoDir = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location $RepoDir

# Supported range from pyproject.toml requires-python (">=3.10,<3.13").
function Get-RequiresPythonRange {
    $toml = Join-Path $RepoDir 'pyproject.toml'
    $hit = Select-String -Path $toml -Pattern '^requires-python\s*=\s*">=3\.(\d+),<3\.(\d+)"' | Select-Object -First 1
    if (-not $hit) {
        throw 'could not read requires-python from pyproject.toml'
    }
    $minMinor = [int]$hit.Matches[0].Groups[1].Value
    $maxMinor = [int]$hit.Matches[0].Groups[2].Value - 1
    if ($maxMinor -lt $minMinor) {
        throw 'requires-python range is empty'
    }
    return @{ MinMinor = $minMinor; MaxMinor = $maxMinor }
}
$script:PyRange = Get-RequiresPythonRange
$script:PyMinMinor = $script:PyRange.MinMinor
$script:PyMaxMinor = $script:PyRange.MaxMinor

# -- 1. Discover usable Python interpreters --------------------
# Refuse the Microsoft Store stub.  On a fresh Win11 install ``python``
# resolves to ``...\WindowsApps\python.exe`` which launches the Store
# instead of running anything.

function Test-PythonCandidate([string] $Exe) {
    if (-not $Exe -or -not (Test-Path -LiteralPath $Exe)) { return $null }
    if ($Exe -like '*WindowsApps*') { return $null }
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $line = & $Exe -c "import sys; v=sys.version_info; print('%d.%d.%d' % (v[0], v[1], v[2])); print(sys.executable)" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $line) { return $null }
        $parts = @($line | ForEach-Object { "$_".Trim() } | Where-Object { $_ })
        if ($parts.Count -lt 1) { return $null }
        $ver = $parts[0]
        $maj, $min, $pat = $ver.Split('.')
        if ([int]$maj -ne 3) { return $null }
        # Accept the inclusive range from pyproject.toml requires-python.
        if ([int]$min -lt $script:PyMinMinor -or [int]$min -gt $script:PyMaxMinor) { return $null }
        $resolved = $Exe
        if ($parts.Count -ge 2 -and (Test-Path -LiteralPath $parts[1])) { $resolved = $parts[1] }
        if ($resolved -like '*WindowsApps*') { return $null }
        return @{ Exe = $resolved; Version = $ver; Minor = [int]$min }
    } catch {
        return $null
    } finally {
        $ErrorActionPreference = $prev
    }
}

function Get-PythonCandidates {
    $found = @()
    $seen = @{}
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    # Prefer newest supported first (e.g. 3.12 -> 3.10).
    $tags = @()
    for ($m = $script:PyMaxMinor; $m -ge $script:PyMinMinor; $m--) {
        $tags += "-3.$m"
    }
    foreach ($tag in $tags) {
        if (-not $pyLauncher) { break }
        try {
            $out = & py $tag -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) {
                $info = Test-PythonCandidate $out.Trim()
                if ($info -and -not $seen.ContainsKey($info.Exe)) {
                    $seen[$info.Exe] = $true
                    $found += $info
                }
            }
        } catch { }
    }
    # Per-user python.org location (where Install-PythonForUser puts it).
    $pyUserExe = Join-Path $env:LOCALAPPDATA ("Programs\Python\Python3{0}\python.exe" -f $script:PyMaxMinor)
    foreach ($exe in @($pyUserExe)) {
        $info = Test-PythonCandidate $exe
        if ($info -and -not $seen.ContainsKey($info.Exe)) {
            $seen[$info.Exe] = $true
            $found += $info
        }
    }
    foreach ($name in @('python', 'python3')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        $info = Test-PythonCandidate $cmd.Source
        if ($info -and -not $seen.ContainsKey($info.Exe)) {
            $seen[$info.Exe] = $true
            $found += $info
        }
    }
    # Stable preference: higher minor first, then keep discovery order.
    return @($found | Sort-Object -Property Minor -Descending)
}

# -- 1b. No usable Python: install official CPython for this user ------------
# Adapted from PR #6.  Per-user (no admin), so it works from the per-user
# WS-Skim-Setup.exe.  Tries winget first, then the python.org installer.
# The minor version is the requires-python ceiling (3.12).  3.12.10 is the
# last 3.12 release with Windows installers, and 3.12 has numpy==1.26.4 wheels.
$PyUserDir = Join-Path $env:LOCALAPPDATA ("Programs\Python\Python3{0}" -f $script:PyMaxMinor)

function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user    = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = (@($machine, $user) | Where-Object { $_ }) -join ';'
}

function Install-PythonForUser {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Host "Installing Python 3.$($script:PyMaxMinor) with winget (this user only) ..." -ForegroundColor Cyan
        $prev = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        & winget install -e --id "Python.Python.3.$($script:PyMaxMinor)" --scope user --source winget `
            --accept-package-agreements --accept-source-agreements --disable-interactivity
        Write-Host "  winget exit code: $LASTEXITCODE"
        $ErrorActionPreference = $prev
        Update-SessionPath
        if (@(Get-PythonCandidates).Count -gt 0) { return $true }
    } else {
        Write-Host 'winget is not available; using the python.org installer.' -ForegroundColor Yellow
    }

    $ver = '3.12.10'
    $url = "https://www.python.org/ftp/python/$ver/python-$ver-amd64.exe"
    $exe = Join-Path $env:TEMP "ws-skim-python-$ver-amd64.exe"
    Write-Host "Downloading Python $ver from python.org (~26 MB) ..." -ForegroundColor Cyan
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    try {
        Invoke-WebRequest -Uri $url -OutFile $exe -UseBasicParsing
    } catch {
        Write-Host "  download failed: $_" -ForegroundColor Red
        return $false
    }
    if (-not (Test-Path $exe) -or (Get-Item $exe).Length -lt 10MB) {
        Write-Host '  download incomplete' -ForegroundColor Red
        return $false
    }
    Write-Host "Installing Python $ver for this user ..." -ForegroundColor Cyan
    $pyArgs = "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0 Include_doc=0 TargetDir=`"$PyUserDir`""
    $p = Start-Process -FilePath $exe -ArgumentList $pyArgs -Wait -PassThru
    Write-Host "  installer exit code: $($p.ExitCode)"
    Update-SessionPath
    return (@(Get-PythonCandidates).Count -gt 0)
}

$candidates = @(Get-PythonCandidates)
if ($candidates.Count -eq 0) {
    if (Install-PythonForUser) { $candidates = @(Get-PythonCandidates) }
}
if ($candidates.Count -eq 0) {
    Write-Host "ERROR: no suitable Python 3.$($script:PyMinMinor)-3.$($script:PyMaxMinor) found on PATH." -ForegroundColor Red
    Write-Host "  Install Python 3.$($script:PyMaxMinor) from https://www.python.org/downloads/" -ForegroundColor Red
    Write-Host '  (the python.org installer, NOT the Microsoft Store one).' -ForegroundColor Red
    Exit-Install 1
}

Write-Host "Python candidates (preferred first):" -ForegroundColor Cyan
foreach ($c in $candidates) {
    Write-Host ("  {0}  {1}" -f $c.Version, $c.Exe)
}

# -- 2-4. Create venv + install requirements (with Python fallback) ------
$VenvDir = Join-Path $RepoDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$ReqFile = Join-Path $RepoDir "requirements.txt"
$installed = $false
$lastError = ""

foreach ($pythonInfo in $candidates) {
    $PythonExe = $pythonInfo.Exe
    Write-Host ""
    Write-Host "Trying Python $($pythonInfo.Version) at $PythonExe ..." -ForegroundColor Cyan

    # Drop an incompatible existing venv (different major.minor).
    if (Test-Path $VenvPython) {
        $venvVer = & $VenvPython -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        $wantVer = '{0}.{1}' -f 3, $pythonInfo.Minor
        if ($venvVer -and $venvVer -ne $wantVer) {
            Write-Host "Existing .venv is Python $venvVer; recreating for $wantVer ..." -ForegroundColor Yellow
            Remove-Item -LiteralPath $VenvDir -Recurse -Force
        }
    }

    if (-not (Test-Path $VenvPython)) {
        Write-Host "Creating venv at $VenvDir ..." -ForegroundColor Cyan
        & $PythonExe -m venv $VenvDir
        if ($LASTEXITCODE -ne 0) {
            $lastError = "venv creation failed with Python $($pythonInfo.Version)"
            Write-Host "ERROR: $lastError" -ForegroundColor Red
            if (Test-Path $VenvDir) {
                Remove-Item -LiteralPath $VenvDir -Recurse -Force -ErrorAction SilentlyContinue
            }
            continue
        }
    }

    Write-Host "Upgrading pip ..." -ForegroundColor Cyan
    & $VenvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) {
        $lastError = "pip upgrade failed with Python $($pythonInfo.Version)"
        Write-Host "ERROR: $lastError" -ForegroundColor Red
        Remove-Item -LiteralPath $VenvDir -Recurse -Force -ErrorAction SilentlyContinue
        continue
    }

    Write-Host "Installing requirements (numpy==1.26.4) ..." -ForegroundColor Cyan
    & $VenvPython -m pip install -r $ReqFile
    if ($LASTEXITCODE -ne 0) {
        $lastError = "pip install failed with Python $($pythonInfo.Version)"
        Write-Host "ERROR: $lastError" -ForegroundColor Red
        Write-Host "  Falling back to an older supported Python ..." -ForegroundColor Yellow
        Remove-Item -LiteralPath $VenvDir -Recurse -Force -ErrorAction SilentlyContinue
        continue
    }

    # Confirm numpy pin landed.
    $npVer = & $VenvPython -c "import numpy; print(numpy.__version__)" 2>$null
    if (-not $npVer) {
        $lastError = "numpy import failed after install (Python $($pythonInfo.Version))"
        Write-Host "ERROR: $lastError" -ForegroundColor Red
        Remove-Item -LiteralPath $VenvDir -Recurse -Force -ErrorAction SilentlyContinue
        continue
    }
    if ($npVer -ne '1.26.4') {
        Write-Host "WARNING: expected numpy 1.26.4, got $npVer" -ForegroundColor Yellow
    } else {
        Write-Host "numpy $npVer OK" -ForegroundColor Green
    }

    $installed = $true
    Write-Host "Using Python $($pythonInfo.Version) + numpy $npVer" -ForegroundColor Green
    break
}

if (-not $installed) {
    Write-Host ""
    Write-Host "ERROR: could not create a working venv." -ForegroundColor Red
    if ($lastError) { Write-Host "  Last failure: $lastError" -ForegroundColor Red }
    Write-Host "  Install Python 3.$($script:PyMaxMinor) from https://www.python.org/downloads/ and re-run." -ForegroundColor Yellow
    Exit-Install 1
}

# -- 4b. GPU extras (CuPy + NVIDIA CUDA libraries) ---------------------
# Installed automatically on a computer with an NVIDIA graphics card and its
# driver, with nothing for the operator to answer; computers without one skip
# this quietly and WS Skim runs on the CPU.  This runs on every install and
# update (the venv is kept across updates), so the GPU packages are put back
# if they are missing and kept in line with requirements-gpu.txt.  A failure
# here never stops the install.
function Test-NvidiaDriver {
    # nvcuda.dll is the driver's CUDA library; it is there only when an NVIDIA
    # driver is installed.
    if (Test-Path -LiteralPath (Join-Path $env:SystemRoot 'System32\nvcuda.dll')) { return $true }
    $smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if ($smi) {
        & $smi.Source -L *> $null
        if ($LASTEXITCODE -eq 0) { return $true }
    }
    return $false
}

$wantGpu = $false
$gpuOverride = $env:WS_SKIM_GPU   # developer override: 1 forces the step, 0 skips it
if ($gpuOverride) {
    $wantGpu = ($gpuOverride -eq '1')
} else {
    try { $wantGpu = Test-NvidiaDriver } catch { $wantGpu = $false }
    if ($wantGpu) {
        Write-Host ""
        Write-Host "NVIDIA graphics card found: setting up GPU acceleration ..." -ForegroundColor Cyan
    }
}
if ($wantGpu) {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $gpuLogDir = Join-Path $env:LOCALAPPDATA 'WS-Skim\logs'
        New-Item -ItemType Directory -Force -Path $gpuLogDir | Out-Null
        $gpuLog = Join-Path $gpuLogDir 'install-gpu.log'
        $gpuErrLog = "$gpuLog.err"
        $gpuReq = Join-Path $RepoDir 'requirements-gpu.txt'
        Write-Host "Installing the GPU packages (CuPy and NVIDIA's CUDA libraries, a few hundred MB) ..." -ForegroundColor Cyan
        $gpuPip = Start-Process -FilePath $VenvPython -ArgumentList @('-m', 'pip', 'install', '-r', ('"{0}"' -f $gpuReq)) -Wait -PassThru -NoNewWindow -RedirectStandardOutput $gpuLog -RedirectStandardError $gpuErrLog
        if (Test-Path -LiteralPath $gpuErrLog) {
            Get-Content -LiteralPath $gpuErrLog | Add-Content -LiteralPath $gpuLog
            Remove-Item -LiteralPath $gpuErrLog -Force -ErrorAction SilentlyContinue
        }
        $gpuReady = $false
        $gpuMsg = ''
        if ($gpuPip.ExitCode -eq 0) {
            # Try the GPU for real, so the operator knows now whether it will be used.
            $gpuMsg = (& $VenvPython -c "import sys; from ws_skim.cuda_preload import gpu_self_test; ok, msg = gpu_self_test(); print(msg); sys.exit(0 if ok else 1)" 2>$null | Select-Object -Last 1)
            $gpuReady = ($LASTEXITCODE -eq 0)
        }
        if ($gpuReady) {
            Write-Host "GPU acceleration is ready: $gpuMsg." -ForegroundColor Green
        } else {
            Write-Host "Note: GPU acceleration is not available on this computer, so WS Skim" -ForegroundColor Yellow
            Write-Host "      will use the CPU instead. Everything else is installed." -ForegroundColor Yellow
            if ($gpuMsg) { Write-Host "      Reason: $gpuMsg" -ForegroundColor Yellow }
            Write-Host "      (Details: $gpuLog)" -ForegroundColor Yellow
        }
    } catch {
        Write-Host "Note: GPU acceleration could not be set up, so WS Skim will use the CPU instead." -ForegroundColor Yellow
        Write-Host "      Everything else is installed." -ForegroundColor Yellow
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

# -- 5. Ettus UHD + B210 firmware (for router / USRP) -------------------
if (-not $SkipUhd) {
    Write-Host ""
    Write-Host "Installing / verifying Ettus UHD + B210 firmware ..." -ForegroundColor Cyan
    $uhdHelper = Join-Path $RepoDir 'scripts\windows\Install-UhdWindows.ps1'
    if (-not (Test-Path -LiteralPath $uhdHelper)) {
        Write-Host "WARNING: $uhdHelper missing; skipping UHD install." -ForegroundColor Yellow
    } else {
        $uhdProc = Start-Process -FilePath 'powershell.exe' `
            -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$uhdHelper`"") `
            -Wait -PassThru
        if ($uhdProc.ExitCode -ne 0) {
            Write-Host "WARNING: UHD / B210 firmware install failed (exit $($uhdProc.ExitCode))." -ForegroundColor Yellow
            Write-Host "  Router/B210 will not work until UHD is installed." -ForegroundColor Yellow
            Write-Host "  Retry: powershell -ExecutionPolicy Bypass -File scripts\windows\Install-UhdWindows.ps1" -ForegroundColor Yellow
            Write-Host "  Or use the offline kit: scripts\windows\install-b210.bat" -ForegroundColor Yellow
        }
    }
} else {
    Write-Host "Skipping Ettus UHD install (-SkipUhd)." -ForegroundColor Yellow
}

# -- 6. Verify jt9 discovery --------------------------------------------
Write-Host "Verifying jt9 discovery ..." -ForegroundColor Cyan
$jt9Path = & $VenvPython -c "from ws_skim.decode.msk144_detection import find_jt9; p = find_jt9(); print(p if p else '')"
if (-not $jt9Path) {
    Write-Host "WARNING: jt9 not found." -ForegroundColor Yellow
    Write-Host "  Install WSJT-X from https://wsjt.sourceforge.io/ (provides jt9.exe)," -ForegroundColor Yellow
    Write-Host "  then start WS Skim again." -ForegroundColor Yellow
} else {
    Write-Host "jt9: $jt9Path" -ForegroundColor Green
}

# -- 7. Resolve installed version (single source of truth) --------------
$WsSkimVersion = & $VenvPython -c "from ws_skim.buildinfo import version_string; print(version_string())" 2>$null
if (-not $WsSkimVersion) { $WsSkimVersion = "???" }

# -- 8. Done ------------------------------------------------------------
Write-Host ""
Write-Host "WS Skim v$WsSkimVersion ready." -ForegroundColor Green
Write-Host "To run:"
Write-Host "    cd $RepoDir"
Write-Host "    .\scripts\windows\run.bat"
Write-Host "Router (needs UHD firmware above + a Python with 'import uhd'):"
Write-Host "    .\scripts\windows\run-router.bat"
Write-Host "  B210 Python bindings: use kit env\ or conda install -c conda-forge uhd"
Write-Host "  (pip .venv alone cannot import uhd on Windows)."
Write-Host ""
Write-Host "The first launch may take ~10 s while numba JIT-compiles its hot paths."

<#
.SYNOPSIS
    Verify a shipped VyDrill Windows bundle on a real Windows machine.

.DESCRIPTION
    This is the on-hardware counterpart of build/scripts/verify_bundle_health.py
    and build/scripts/run_bundle_job.py.  It exists because the question that
    matters most — "does the installer actually work on my Windows 10/11 PC?"
    — cannot be answered from a build machine: the Windows bundle is built
    with console="False", so it has no console output, and its embedded
    WebView2 runtime cannot start under Wine.

    It therefore needs **nothing but Windows itself**: PowerShell ships with
    Windows 10 and Windows 11, so the script runs on a clean target machine
    with no Python, no .NET SDK and no extra tooling.

    What it proves
    --------------
    1. The bundle starts and its local bridge comes up.
    2. FFmpeg and FFprobe are found **inside the bundle** — the two red rows
       of the Diagnostics screen.
    3. A JavaScript runtime is found **inside the bundle**, and the yt-dlp
       challenge solver is present — the other two red rows.
    4. (With -RunJob) A real download runs end to end and completes.  This is
       the check that catches the "lots of red errors" surface, because every
       red error row in the queue was a job that ended in FAILED.
    5. The application's own log is scanned for ERROR records, and every one
       of them is printed — so the report contains the *actual* error text
       instead of a paraphrase.

    The bridge address is read from the instance lock file in the data root
    (<data-root>\vydrill.lock), never from stdout: the Windows bundle has no
    stdout at all.

.PARAMETER Bundle
    The folder that contains vydrill.exe.  Either an extracted
    vydrill-1.0.0-windows-<arch>.tar.xz or an installed MSI tree such as
    "C:\Program Files\VyDrill".

.PARAMETER ExpectArch
    Check that the running process reports this architecture.  Accepted:
    amd64, i386, arm64.  The engine reports the *process* architecture
    (x86_64 / i386), not the CPU's, which is why a 32-bit Python on a
    64-bit Windows still reports i386.

.PARAMETER RunJob
    Also run a real download job through the bundle.  Needs network access.

.PARAMETER Url
    The URL the job downloads.  The default is the first video on YouTube:
    public, tiny, and it exercises the challenge solver.

.PARAMETER ExeName
    The name of the executable inside the bundle.  The default is the Windows
    one; it is only overridden to run this same script as a self-test
    against a non-Windows bundle.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File build\scripts\verify_windows_bundle.ps1 -Bundle "C:\Program Files\VyDrill"

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File build\scripts\verify_windows_bundle.ps1 -Bundle .\VyDrill -RunJob
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Bundle,

    [string]$ExpectArch = "",

    [switch]$RunJob,

    [string]$Url = "https://www.youtube.com/watch?v=jNQXAC9IVRw",

    [int]$TimeoutSeconds = 180,

    [int]$JobTimeoutSeconds = 900,

    [string]$ExeName = "vydrill.exe"
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

$script:Failures = New-Object System.Collections.Generic.List[string]

function Add-Failure([string]$Message) {
    $script:Failures.Add($Message)
    Write-Host "  [FAIL] $Message" -ForegroundColor Red
}

function Write-Ok([string]$Message) {
    Write-Host "  [ OK ] $Message" -ForegroundColor Green
}

function Write-Info([string]$Message) {
    Write-Host "  [INFO] $Message" -ForegroundColor Gray
}

# The engine answers with the CPU spelling it derives from the process
# pointer size, while the installers are named after the packaging
# architecture.  Both spellings therefore have to be accepted.
function Test-ArchMatches([string]$Target, [string]$Expected) {
    if (-not $Expected) { return $true }
    $wanted = switch ($Expected.ToLower()) {
        "amd64" { @("amd64", "x86_64", "x64") }
        "x86_64" { @("amd64", "x86_64", "x64") }
        "x64" { @("amd64", "x86_64", "x64") }
        "i386" { @("i386", "i686", "x86") }
        "x86" { @("i386", "i686", "x86") }
        "arm64" { @("arm64", "aarch64") }
        "aarch64" { @("arm64", "aarch64") }
        default { @($Expected.ToLower()) }
    }
    $reported = ""
    if ($Target -and $Target.Contains("-")) {
        $reported = $Target.Substring($Target.LastIndexOf("-") + 1).ToLower()
    }
    return $wanted -contains $reported
}

# Whether a path the bundle reported lies inside the bundle.  A path is
# compared after normalisation so that "C:\Program Files\VyDrill\..." and the
# resolved bundle path agree.
function Test-InsideBundle([string]$Reported, [string]$BundleRoot) {
    if (-not $Reported) { return $true }
    $root = (Resolve-Path -LiteralPath $BundleRoot -ErrorAction SilentlyContinue)
    if (-not $root) { return $true }
    $rootPath = $root.ProviderPath.TrimEnd('\', '/')
    $candidate = $Reported.TrimEnd('\', '/')
    try {
        if (Test-Path -LiteralPath $candidate) {
            $candidate = (Resolve-Path -LiteralPath $candidate).ProviderPath.TrimEnd('\', '/')
        }
    } catch {
        # An unresolvable path cannot be inside the bundle.
        return $false
    }
    return $candidate.StartsWith($rootPath, [System.StringComparison]::OrdinalIgnoreCase)
}

# Send one command to the bridge and return the decoded answer.
function Invoke-BridgeCommand([int]$Port, [string]$Token, [string]$Command, $Payload) {
    $uri = "http://127.0.0.1:$Port/api/v1/$Command"
    $body = if ($null -eq $Payload) { "{}" } else { ($Payload | ConvertTo-Json -Depth 12 -Compress) }
    # The body is encoded as UTF-8 explicitly rather than left to the
    # cmdlet's default: the bridge decodes it as UTF-8, and Windows PowerShell
    # 5.1 would otherwise encode a string body with the machine's own code
    # page.
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($body)
    $headers = @{
        "X-VyDrill-Token" = $Token
        "Origin"          = "http://127.0.0.1:$Port"
    }
    $response = Invoke-WebRequest -Uri $uri -Method Post -Body $bytes `
        -ContentType "application/json; charset=utf-8" -Headers $headers `
        -UseBasicParsing -TimeoutSec 120
    return ($response.Content | ConvertFrom-Json)
}

# Read the bridge address out of the instance lock file.  The lock is written
# atomically, so a reader never sees half of it.
function Wait-ForBridge([string]$DataRoot, [int]$Timeout) {
    $lockPath = Join-Path $DataRoot "vydrill.lock"
    $deadline = (Get-Date).AddSeconds($Timeout)
    while ((Get-Date) -lt $deadline) {
        if (Test-Path -LiteralPath $lockPath) {
            try {
                $raw = (Get-Content -LiteralPath $lockPath -Raw -ErrorAction Stop)
                if ($raw -and $raw.Trim()) {
                    $info = $raw | ConvertFrom-Json
                    if ($info.port -and $info.token) {
                        return @{ Port = [int]$info.port; Token = [string]$info.token }
                    }
                }
            } catch {
                # A half-written lock file is retried on the next pass.
            }
        }
        Start-Sleep -Milliseconds 250
    }
    return $null
}

# --------------------------------------------------------------------------
# 1. Locate the bundle
# --------------------------------------------------------------------------

Write-Host ""
Write-Host "VyDrill Windows bundle verification" -ForegroundColor Cyan
Write-Host "====================================" -ForegroundColor Cyan

if (-not (Test-Path -LiteralPath $Bundle -PathType Container)) {
    Write-Host "FAIL: '$Bundle' is not a folder." -ForegroundColor Red
    exit 2
}
$bundleRoot = (Resolve-Path -LiteralPath $Bundle).ProviderPath

$exe = Join-Path $bundleRoot $ExeName
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
    Write-Host "FAIL: '$exe' does not exist." -ForegroundColor Red
    exit 2
}

Write-Host ""
Write-Host "Bundle:  $bundleRoot"
Write-Host "Machine: $([System.Environment]::MachineName)  ($([System.Environment]::OSVersion.VersionString))"
Write-Host ""

# --------------------------------------------------------------------------
# 2. Start the bundle
# --------------------------------------------------------------------------

$stamp = [Guid]::NewGuid().ToString("N").Substring(0, 12)
# $env:TEMP is the normal place on Windows; GetTempPath() is the portable
# fallback so the same script can also be run as a self-test elsewhere.
$tempRoot = if ($env:TEMP) { $env:TEMP } else { [System.IO.Path]::GetTempPath() }
$workRoot = Join-Path $tempRoot "vydrill-verify-$stamp"
$dataRoot = Join-Path $workRoot "data"
$configRoot = Join-Path $workRoot "config"
$outRoot = Join-Path $workRoot "out"
foreach ($dir in @($dataRoot, $configRoot, $outRoot)) {
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
}

Write-Host "Launching the bundle..."
$process = $null
try {
    # --no-window keeps the native web view out of the way: the check is
    # about the engine and its bundled dependencies, not about the window.
    $process = Start-Process -FilePath $exe `
        -ArgumentList @("--no-window", "--data-root", $dataRoot, "--config-root", $configRoot) `
        -WorkingDirectory $bundleRoot -PassThru
    Write-Ok "launched (pid $($process.Id))"
} catch {
    Write-Host "FAIL: the bundle could not be started: $($_.Exception.Message)" -ForegroundColor Red
    exit 2
}

try {
    # ----------------------------------------------------------------------
    # 3. Find the bridge
    # ----------------------------------------------------------------------

    $address = Wait-ForBridge -DataRoot $dataRoot -Timeout $TimeoutSeconds
    if (-not $address) {
        Add-Failure "the bundle did not publish its bridge address within $TimeoutSeconds seconds"
        throw "no bridge"
    }
    Write-Ok "bridge listening on port $($address.Port)"

    # ----------------------------------------------------------------------
    # 4. The health report — the four red rows of the Diagnostics screen
    # ----------------------------------------------------------------------

    Write-Host ""
    Write-Host "Diagnostics" -ForegroundColor Cyan
    $health = Invoke-BridgeCommand -Port $address.Port -Token $address.Token -Command "diagnostics.health" -Payload @{}
    $payload = if ($health.payload) { $health.payload } else { $health }

    $binaries = $payload.binaries
    $javascript = $payload.javascript

    # --- FFmpeg and FFprobe ---------------------------------------------
    if ($binaries.healthy) {
        Write-Ok "FFmpeg and FFprobe are both available"
    } else {
        Add-Failure "the bundle reports unhealthy FFmpeg/FFprobe binaries"
    }
    foreach ($entry in $binaries.binaries) {
        $name = $entry.name
        if ($entry.found) {
            Write-Ok "$name $($entry.version) -> $($entry.path)"
        } else {
            Add-Failure "$name was not found: $($entry.error)"
        }
        if ($entry.path -and -not (Test-InsideBundle $entry.path $bundleRoot)) {
            Add-Failure "$name resolved outside the bundle: $($entry.path)"
        }
    }
    Write-Info "target: $($binaries.target)"
    if (-not (Test-ArchMatches "$($binaries.target)" $ExpectArch)) {
        Add-Failure "the target '$($binaries.target)' does not match the expected architecture '$ExpectArch'"
    }

    # --- The JavaScript runtime -----------------------------------------
    if ($javascript.available) {
        Write-Ok "JavaScript runtime: $($javascript.name) $($javascript.version)"
    } else {
        Add-Failure "no JavaScript runtime: $($javascript.error)"
    }
    if ($javascript.path -and -not (Test-InsideBundle $javascript.path $bundleRoot)) {
        Add-Failure "the JavaScript runtime resolved outside the bundle: $($javascript.path)"
    }

    # --- The challenge solver -------------------------------------------
    if ($javascript.solver_available) {
        Write-Ok "challenge solver: $($javascript.solver_package) $($javascript.solver_version)"
    } else {
        Add-Failure "no challenge solver: $($javascript.solver_error)"
    }

    # --- The database ----------------------------------------------------
    # The Diagnostics screen reads this row from app.get_status rather than
    # from diagnostics.health, so it is read from there too.  A failed
    # integrity check is the fifth red row on that screen.
    $status = Invoke-BridgeCommand -Port $address.Port -Token $address.Token -Command "app.get_status" -Payload @{}
    $statusPayload = if ($status.payload) { $status.payload } else { $status }
    if ($statusPayload.database) {
        if ($statusPayload.database.healthy) {
            Write-Ok "database integrity check passed (schema $($statusPayload.database.schema_version))"
        } else {
            Add-Failure "the database integrity check failed"
        }
    } else {
        Add-Failure "the bundle did not report its database status"
    }

    # ----------------------------------------------------------------------
    # 5. A real download, end to end
    # ----------------------------------------------------------------------

    if ($RunJob) {
        Write-Host ""
        Write-Host "End-to-end download" -ForegroundColor Cyan
        $created = Invoke-BridgeCommand -Port $address.Port -Token $address.Token -Command "job.create" -Payload @{
            config = @{
                url              = $Url
                output_dir       = $outRoot
                filename_template = "{title}.{ext}"
                overwrite        = "overwrite"
            }
        }
        if (-not $created.ok) {
            Add-Failure "the bridge refused the job: $($created | ConvertTo-Json -Depth 6 -Compress)"
        } else {
            $job = $created.payload.job
            $jobId = $created.payload.job_id
            if (-not $jobId) { $jobId = $job.id }
            Write-Ok "job $jobId created"

            $deadline = (Get-Date).AddSeconds($JobTimeoutSeconds)
            $state = ""
            $lastState = ""
            $jobInfo = $null
            $outputs = @()
            while ((Get-Date) -lt $deadline) {
                $answer = Invoke-BridgeCommand -Port $address.Port -Token $address.Token -Command "job.get" -Payload @{ job_id = $jobId }
                $body = $answer.payload
                $jobInfo = $body.job
                $state = $jobInfo.state
                if ($state -ne $lastState) {
                    Write-Info "state: $state"
                    $lastState = $state
                }
                if ($state -in @("COMPLETED", "FAILED", "CANCELLED")) {
                    $outputs = $body.outputs
                    break
                }
                Start-Sleep -Seconds 2
            }

            Write-Info "final state: $state"
            Write-Info "title: $($jobInfo.title)"
            if ($jobInfo.error_code) { Write-Info "error code:    $($jobInfo.error_code)" }
            if ($jobInfo.error_message) { Write-Info "error message: $($jobInfo.error_message)" }

            if ($state -ne "COMPLETED") {
                Add-Failure "the job ended in '$state' instead of COMPLETED"
            }
            if ($jobInfo.error_message) {
                Add-Failure "the job reported an error: $($jobInfo.error_message)"
            }
            foreach ($output in $outputs) {
                Write-Info "output: $($output.path) ($($output.size_bytes) bytes)"
            }

            $produced = @(Get-ChildItem -LiteralPath $outRoot -Recurse -File -ErrorAction SilentlyContinue |
                Where-Object { $_.Extension.ToLower() -notin @(".part", ".ytdl") })
            if ($produced.Count -eq 0) {
                Add-Failure "no media file was written to the output folder"
            }
            foreach ($file in $produced) {
                Write-Ok "file: $($file.FullName) ($($file.Length) bytes)"
                if ($file.Length -lt 1024) {
                    Add-Failure "$($file.Name) is suspiciously small ($($file.Length) bytes)"
                }
            }
        }
    } else {
        Write-Host ""
        Write-Info "Skipping the download job (pass -RunJob to include it)."
    }

    # ----------------------------------------------------------------------
    # 6. The application's own log — the actual error text
    # ----------------------------------------------------------------------

    Write-Host ""
    Write-Host "Application log" -ForegroundColor Cyan
    $logPath = Join-Path (Join-Path $dataRoot "logs") "vydrill.log"
    if (Test-Path -LiteralPath $logPath) {
        $errorLines = @(Get-Content -LiteralPath $logPath -ErrorAction SilentlyContinue |
            Where-Object { $_ -match '"level"\s*:\s*"ERROR"' })
        if ($errorLines.Count -gt 0) {
            Add-Failure "the log holds $($errorLines.Count) ERROR record(s)"
            Write-Host ""
            Write-Host "  --- ERROR records (please paste these back) ---" -ForegroundColor Yellow
            foreach ($line in $errorLines) { Write-Host "  $line" -ForegroundColor Yellow }
            Write-Host "  --------------------------------------------" -ForegroundColor Yellow
        } else {
            Write-Ok "no ERROR records in vydrill.log"
        }
    } else {
        Write-Info "no log file at $logPath"
    }

} catch {
    if ($_.Exception.Message -ne "no bridge") {
        Add-Failure "the verification could not be completed: $($_.Exception.Message)"
    }
} finally {
    # ----------------------------------------------------------------------
    # 7. Stop the bundle
    # ----------------------------------------------------------------------
    if ($process -and -not $process.HasExited) {
        # taskkill /T takes the children (ffmpeg, yt-dlp) with it.  It only
        # exists on Windows; elsewhere the process group is stopped directly.
        if (Get-Command taskkill.exe -ErrorAction SilentlyContinue) {
            & taskkill.exe /T /F /PID $process.Id *> $null
        } else {
            try { Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue } catch { }
        }
        Start-Sleep -Milliseconds 500
    }
}

Write-Host ""
Write-Host "====================================" -ForegroundColor Cyan
if ($script:Failures.Count -gt 0) {
    Write-Host "RESULT: FAIL" -ForegroundColor Red
    foreach ($failure in $script:Failures) { Write-Host "  - $failure" -ForegroundColor Red }
    Write-Host ""
    Write-Host "Working folder kept for inspection: $workRoot" -ForegroundColor Yellow
    exit 1
}
Write-Host "RESULT: PASS" -ForegroundColor Green
Write-Host ""
exit 0

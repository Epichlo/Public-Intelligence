# ==============================================================================
# Public Intelligence - One-Click Windows Host Node Installer (PowerShell)
# ==============================================================================
param(
    # This project operates NO network. bootstrap.public-intelligence.net is NXDOMAIN
    # and the hosted Scheduler does not answer, yet both were written into every .env
    # this script generated -- so the happy path produced a node that connected to
    # nothing, slowly. See docs/decisions/D6-is-there-a-network.md and ROADMAP C1.
    #
    # 8000 is the Scheduler's port. Reaching another network is now an explicit
    # -BootstrapRouter, because it always was a decision and used to be a hidden one.
    [string]$SchedulerUrl = $(if ($env:SCHEDULER_URL) { $env:SCHEDULER_URL } else { "http://localhost:8000" }),
    [string[]]$BootstrapRouter = @(),

    # Invite code from the operator (scripts/mint_invite.py). D4 made this the
    # admission mechanism and install.sh gained --invite-code; this file did not,
    # so a Windows host was refused by any Scheduler that had issued one and had to
    # append the line to .env by hand.
    # The environment is the quiet path for both secrets, as in install.sh: a
    # parameter is kept in PSReadLine's history file and shown in a process
    # listing (M-0e0182bae2). Passing one still works, and is warned about below.
    [string]$InviteCode = $(if ($env:INVITE_CODE) { $env:INVITE_CODE } else { "" }),

    # The operator's shared ADMISSION secret. /nodes/register is guarded by
    # verify_auth_token, which compares this against the Scheduler's own token --
    # so the random per-install token generated below can never satisfy it, and a
    # host installed the documented way looped on 401 forever.
    #
    # It is written to NODE_FLEET_TOKEN and does NOT replace this host's own
    # credential (decision D9). It briefly did, which gave every node on a fleet the
    # same key and let any of them forge mesh messages as any other.
    #
    # Left empty, the node sends its own credential for admission too, which is what
    # it always did and is correct against a Scheduler that sets no fleet token.
    # -FleetToken is the accurate name; -NetworkAuthToken is kept as an alias
    # because it is what the parameter was called when it shipped.
    [Alias("FleetToken")]
    [string]$NetworkAuthToken = $(if ($env:NETWORK_AUTH_TOKEN) { $env:NETWORK_AUTH_TOKEN } else { "" })
)

$ErrorActionPreference = "Stop"

# Same warning install.sh gives (M-79cdf85a40): keyed on the parameter having been
# passed, so a value that came from the environment says nothing. A foreach
# statement, not Where-Object: inside a pipeline script block $PSBoundParameters is
# that block's own (empty) dictionary, not this script's.
$SecretParams = @()
foreach ($Name in @('NetworkAuthToken', 'InviteCode')) {
    if ($PSBoundParameters.ContainsKey($Name)) { $SecretParams += $Name }
}
if ($SecretParams) {
    Write-Host "[WARN] -$($SecretParams -join ', -') put a secret on the command line, where shell history and the process list can show it." -ForegroundColor Yellow
    Write-Host "[WARN] Prefer the environment: set `$env:NETWORK_AUTH_TOKEN and `$env:INVITE_CODE before running this script." -ForegroundColor Yellow
}

# PowerShell's $ErrorActionPreference does NOT trap a native command's exit code.
# Without this, pip could fail and the script would continue to print
# "Installation Complete! Host Node is Ready", launch a daemon that could not import
# its own package, report it as "launched successfully", and exit 0. That happened,
# on a real machine, and cost more than the failure itself would have.
#
# install.sh has had `set -e` since it was written. This is the equivalent.
function Assert-LastExitCode {
    param([string]$What)
    if ($LASTEXITCODE -ne 0) {
        Write-Host ""
        Write-Host "[FAIL] $What (exit code $LASTEXITCODE)" -ForegroundColor Red
        Write-Host "[FAIL] Installation aborted. The node was NOT installed and has NOT started." -ForegroundColor Red
        exit 1
    }
}

# Replace KEY's line in .env with KEY=VALUE, taking VALUE literally. `-replace` hands
# its replacement string to Regex.Replace, which reads `$&`, `$1` and `$$` in a fleet
# token, URL or invite code as substitutions, so the value was written altered
# (M-690927d327). The install.sh twin is set_env_line (M-dd9fd4fdea). Anchored on the
# key at the start of the line, as there; an ordinal compare, not the culture's.
# A key with no line is appended, as install.sh does: rewriting nothing and then
# printing "[OK] Updated" left the node on its default (M-90013bf68d).
function Set-EnvLine {
    param([string]$Path, [string]$Key, [string]$Value)
    $Found = $false
    $Lines = @(@(Get-Content $Path) | ForEach-Object {
        if ($_.StartsWith("$Key=", [System.StringComparison]::Ordinal)) { $Found = $true; "$Key=$Value" } else { $_ }
    })
    if (-not $Found) { $Lines += "$Key=$Value" }
    $Lines | Set-Content $Path
}

# Hosts that installers before D6 wrote as DEFAULTS and that this project does not
# operate. Never written: matched only so that a re-run replaces such a value in an
# existing .env instead of keeping it forever. The install.sh twin is KNOWN_DEAD_HOSTS.
$KnownDeadHosts = @("public-intelligence.net", "scheduler-publicintelligence.onrender.com")

# True when $Value names a known-dead host (or a subdomain of one) as a host, not as
# a substring of someone else's name. Twin of install.sh names_a_dead_host.
function Test-NamesDeadHost {
    param([string]$Value)
    foreach ($DeadHost in $KnownDeadHosts) {
        if ($Value -match ('(^|[/.@"])' + [regex]::Escape($DeadHost) + '([:/"]|$)')) { return $true }
    }
    return $false
}

# The router list $Value with every entry naming a known-dead host removed, as JSON.
# An operator's own router beside a dead one is kept: a mixed list used to be
# replaced by [] as a whole. A value that is not a flat list of quoted strings gives
# [] -- it named a dead host, and nothing in it can be kept with confidence.
# Twin of install.sh without_dead_routers.
function Remove-DeadRouters {
    param([string]$Value)
    $Trimmed = "$Value".Trim()
    if ($Trimmed -notmatch '^\[(.*)\]$') { return "[]" }
    $Inner = $Matches[1]
    $Kept = @()
    foreach ($Item in ($Inner -split ',')) {
        $Item = $Item.Trim()
        if ($Item -eq "") { continue }
        if ($Item -notmatch '^"[^"\\]*"$') { return "[]" }
        if (Test-NamesDeadHost $Item) { continue }
        $Kept += $Item
    }
    return "[" + ($Kept -join ",") + "]"
}

# The value of KEY in an env file, or $null.
function Get-EnvValue {
    param([string]$Path, [string]$Key)
    $Line = @(Get-Content $Path) | Where-Object { $_.StartsWith("$Key=", [System.StringComparison]::Ordinal) } | Select-Object -First 1
    if ($Line) { return $Line.Substring($Key.Length + 1) }
    return $null
}

# Whether the node registered with the Scheduler, and if it was refused, why. The twin
# of report_registration in scripts/launch_host_node.sh, which is what install.sh
# --start ends with: same endpoint, same lines. A daemon answering /health says
# nothing about registration -- a wrong fleet token is a 401 loop only the log
# showed. It reports and never changes the exit status: it neither exits nor
# raises, and swallows its own errors. See specs/install-ps1-reports-registration.md and D27.
function Write-Registration {
    param([string]$ReadyUrl)
    $Ready = $null
    $Client = $null
    try {
        # HttpClient, not Invoke-WebRequest: a node that has not registered answers
        # 503, and that body is the one that says why. Invoke-WebRequest raises on a
        # 503 and Windows PowerShell 5.1 has no -SkipHttpErrorCheck (the launcher's
        # `curl -f` lost this body the same way). No proxy for loopback, as
        # `curl --noproxy "*"` (D21); 3 seconds, as `curl -m 3`.
        Add-Type -AssemblyName System.Net.Http
        $Handler = New-Object System.Net.Http.HttpClientHandler
        $Handler.UseProxy = $false
        $Client = New-Object System.Net.Http.HttpClient($Handler)
        $Client.Timeout = [TimeSpan]::FromSeconds(3)
        $Response = $Client.GetAsync($ReadyUrl).GetAwaiter().GetResult()
        $Ready = $Response.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json
    } catch {
        $Ready = $null
    } finally {
        if ($Client) { $Client.Dispose() }
    }
    if ($null -eq $Ready -or -not ($Ready.PSObject.Properties.Name -contains 'scheduler_registered')) {
        Write-Host "Registration: unknown (could not read $ReadyUrl)." -ForegroundColor Yellow
        return
    }
    # Only a JSON boolean true: "true" or 1 is not believed (fail closed).
    if (($Ready.scheduler_registered -is [bool]) -and $Ready.scheduler_registered) {
        Write-Host "Registration: registered with the Scheduler." -ForegroundColor Green
        return
    }
    # Only the kind and the hint, which the node builds from the kind of failure; the
    # Scheduler's reply text never reaches /health/ready, and nothing else is echoed.
    $Kind = [string]$Ready.registration_error
    $Hint = [string]$Ready.registration_hint
    if ($Kind) {
        Write-Host "Registration: NOT registered with the Scheduler ($Kind)." -ForegroundColor Red
        if ($Hint) { Write-Host "  $Hint" -ForegroundColor Red }
    } else {
        Write-Host "Registration: not registered yet. The node registers in the background;" -ForegroundColor Yellow
        Write-Host "  check again with: curl.exe -s $ReadyUrl" -ForegroundColor Yellow
    }
}

Write-Host "==============================================================================" -ForegroundColor Cyan
Write-Host "          Public Intelligence Decentralized Compute Node Installer (Windows)   " -ForegroundColor Cyan
Write-Host "==============================================================================" -ForegroundColor Cyan
Write-Host ""

Write-Host "[INFO] Detecting Windows system hardware capabilities..." -ForegroundColor Blue

# Hardware discovery
$OS = (Get-CimInstance Win32_OperatingSystem).Caption
$CPU = (Get-CimInstance Win32_Processor).Name
$Cores = (Get-CimInstance Win32_Processor).NumberOfLogicalProcessors
$RAM_Bytes = (Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory
$RAM_GB = [math]::Round($RAM_Bytes / 1GB, 2)

$GPU_Obj = Get-CimInstance Win32_VideoController | Select-Object -First 1
$GPU_Name = if ($GPU_Obj) { $GPU_Obj.Name } else { "Generic Display Adapter" }

Write-Host "[OK] Hardware Auto-Discovery Results:" -ForegroundColor Green
Write-Host "[OK]   - Operating System  : $OS" -ForegroundColor Green
Write-Host "[OK]   - CPU Model         : $CPU ($Cores cores)" -ForegroundColor Green
Write-Host "[OK]   - Host System RAM   : $RAM_GB GB" -ForegroundColor Green
Write-Host "[OK]   - GPU Vendor / Model: $GPU_Name" -ForegroundColor Green
Write-Host ""

# Verify & Auto-Install Python
Write-Host "[INFO] Verifying system prerequisites..." -ForegroundColor Blue
$PythonCmd = $null

function Test-PythonCandidate ($cmd) {
    try {
        $res = (& $cmd --version 2>&1).ToString()
        # 3.11+, as the error below and the package require. "Python 3*" accepted a
        # 3.8 that then failed inside pip (M-038d4495a1).
        if ($res -match '^Python 3\.(\d+)') { return ([int]$Matches[1] -ge 11) }
    } catch {}
    return $false
}

if (Test-PythonCandidate "python") {
    $PythonCmd = "python"
} elseif (Test-PythonCandidate "py") {
    $PythonCmd = "py"
}

if (-not $PythonCmd) {
    Write-Host "[INFO] Python 3 not found on system. Installing Python 3.12 automatically via winget..." -ForegroundColor Yellow
    if (Get-Command "winget" -ErrorAction SilentlyContinue) {
        try {
            winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
            $env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")
            if (Test-PythonCandidate "python") { $PythonCmd = "python" }
            elseif (Test-PythonCandidate "py") { $PythonCmd = "py" }
        } catch {
            Write-Host "[WARN] Automatic winget installation failed." -ForegroundColor Yellow
        }
    }
}

if (-not $PythonCmd) {
    Write-Host "[ERROR] Python 3.11+ is required but could not be auto-installed." -ForegroundColor Red
    Write-Host "[ERROR] Please download & install Python 3.12 from https://www.python.org/downloads/ and check 'Add Python to PATH'." -ForegroundColor Red
    exit 1
}

$PyVersion = (& $PythonCmd --version 2>&1).ToString()
Write-Host "[OK] $PyVersion verified." -ForegroundColor Green

# Target Working Directory Resolution
#
# The Node package lives at "packages/node" since the 2026-08-04 monorepo migration.
# This script used to set $NodeDir to its own directory, find no pyproject.toml
# there (the repo root has none), fall through to the clone branch, and install
# Epichlo/Node-PublicIntelligence -- the ARCHIVED pre-monorepo repo. Windows hosts
# got no error; they got a node frozen before 1.4, 1.6, 2.1, 2.3 and 2.4. Silently
# installing stale software is worse than failing.
# See specs/installer-actually-installs.md.
$ScriptDir = Get-Location
if ($MyInvocation.MyCommand.Path -and (Test-Path -Path $MyInvocation.MyCommand.Path -PathType Leaf)) {
    $ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
}

$RepoRoot = $ScriptDir
$NodeDir = Join-Path $RepoRoot "packages/node"

if (-not (Test-Path (Join-Path $NodeDir "pyproject.toml"))) {
    # Not run from inside a checkout: fetch the monorepo, then install the node
    # package from within it.
    $WorkDir = Join-Path $env:USERPROFILE "PublicIntelligence"
    if (Test-Path (Join-Path $WorkDir ".git")) {
        Write-Host "[INFO] Updating existing Public Intelligence checkout..." -ForegroundColor Blue
        # $ErrorActionPreference does not trap native exit codes, and without this
        # guard an offline or partial pull silently installed whatever stale tree
        # already sat there -- reported as a fresh install. Same lesson as pip.
        git -C $WorkDir pull origin main --quiet
        Assert-LastExitCode "Could not update the existing checkout at $WorkDir (offline or partial fetch?)"
    } else {
        Write-Host "[INFO] Downloading Public Intelligence from GitHub..." -ForegroundColor Blue
        # A zip download has no .git, so the next run lands here and deletes it. The
        # node's .env holds this host's credential, which the Scheduler already has;
        # losing it orphaned the host (M-d2ee53a536). Carried across the re-download.
        $SavedEnv = $null
        $OldEnv = Join-Path $WorkDir "packages/node/.env"
        if (Test-Path $OldEnv) {
            $SavedEnv = Join-Path $env:TEMP "public-intelligence-node.env.keep"
            Copy-Item -Path $OldEnv -Destination $SavedEnv -Force
        }
        if (Test-Path $WorkDir) { Remove-Item -Path $WorkDir -Recurse -Force }
        if (Get-Command "git" -ErrorAction SilentlyContinue) {
            # A failed clone otherwise left the previous message standing over
            # nothing, or over a half-written directory. Fail like every pip step.
            git clone --depth 1 https://github.com/Epichlo/Public-Intelligence.git $WorkDir --quiet
            Assert-LastExitCode "Could not download Public Intelligence from GitHub"
        } else {
            $ZipPath = Join-Path $env:TEMP "public_intelligence_main.zip"
            # A stalled download otherwise hung the install with no bound (M-d921ca22b0).
            # A timeout or a truncated archive throws under $ErrorActionPreference =
            # "Stop", from here or from Expand-Archive, so neither is installed.
            Invoke-WebRequest -Uri "https://github.com/Epichlo/Public-Intelligence/archive/refs/heads/main.zip" -OutFile $ZipPath -UseBasicParsing -TimeoutSec 300
            Expand-Archive -Path $ZipPath -DestinationPath $env:TEMP -Force
            $Extracted = Join-Path $env:TEMP "Public-Intelligence-main"
            if (Test-Path $Extracted) {
                New-Item -ItemType Directory -Path $WorkDir -Force | Out-Null
                Copy-Item -Path "$Extracted\*" -Destination $WorkDir -Recurse -Force
                Remove-Item -Path $Extracted -Recurse -Force
            }
            if (Test-Path $ZipPath) { Remove-Item -Path $ZipPath -Force }
        }
        if ($SavedEnv) {
            Copy-Item -Path $SavedEnv -Destination (Join-Path $WorkDir "packages/node/.env") -Force
            Remove-Item -Path $SavedEnv -Force
            Write-Host "[OK] Kept the existing packages/node/.env across the re-download." -ForegroundColor Green
        }
    }
    $RepoRoot = $WorkDir
    $NodeDir = Join-Path $RepoRoot "packages/node"
}

if (-not (Test-Path (Join-Path $NodeDir "pyproject.toml"))) {
    Write-Host "[ERROR] Could not find the node package at $NodeDir." -ForegroundColor Red
    Write-Host "[ERROR] Expected 'packages/node/pyproject.toml' under $RepoRoot." -ForegroundColor Red
    exit 1
}

# Environment Setup
$EnvFile = Join-Path $NodeDir ".env"

# Empty by default: Zenoh then scouts the local network, which is correct for
# machines on one LAN and does not dial a host that does not exist.
$BootstrapRoutersJson = if ($BootstrapRouter.Count -gt 0) {
    "[" + (($BootstrapRouter | ForEach-Object { '"' + $_ + '"' }) -join ",") + "]"
} else {
    "[]"
}

# Per-install credential for the node's control API. The node binds 0.0.0.0, so
# without this any machine on the LAN could stop the node or spend its GPU. The
# API fails closed: no token means it serves nothing.
$AuthTokenBytes = New-Object 'System.Byte[]' 32
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($AuthTokenBytes)
$AuthToken = ($AuthTokenBytes | ForEach-Object { $_.ToString("x2") }) -join ''

# Decision D9. The supplied fleet token is written alongside the generated one, not
# over it. Overwriting made every host's stored credential the fleet secret, and it
# also put the fleet secret in the dashboard's env as this node's key.
if ($NetworkAuthToken) {
    Write-Host "[INFO] Using the operator-supplied fleet token for admission (NODE_FLEET_TOKEN)." -ForegroundColor Blue
    Write-Host "[INFO] This host keeps its own generated NODE_NETWORK_AUTH_TOKEN. See docs/decisions/D9." -ForegroundColor Blue
}

# Same three steps install.sh applies to `hostname`: keep [a-z0-9], fall back to
# "host", cut to 119 so "node-win-" + it fits the Scheduler's 128-char NODE_ID_PATTERN.
# COMPUTERNAME went in verbatim, so an unusual one produced a node that could never register.
# Invariant lowercasing and case-sensitive -creplace: a Turkish culture's ToLower() maps
# "I" to a non-ASCII dotless i, which case-insensitive -replace need not strip.
$HostnameRaw = ($env:COMPUTERNAME + "").ToLowerInvariant() -creplace '[^a-z0-9]', ''
if (-not $HostnameRaw) { $HostnameRaw = "host" }
if ($HostnameRaw.Length -gt 119) { $HostnameRaw = $HostnameRaw.Substring(0, 119) }

if (-not (Test-Path $EnvFile)) {
    Write-Host "[INFO] Creating packages/node/.env configuration..." -ForegroundColor Blue
    $EnvContent = @"
NODE_ID=node-win-$HostnameRaw
NODE_HOST=0.0.0.0
NODE_PORT=8080
NODE_SCHEDULER_URL=$SchedulerUrl
NODE_OLLAMA_HOST=http://localhost:11434
NODE_BOOTSTRAP_ROUTERS=$BootstrapRoutersJson
NODE_ZENOH_GOSSIP_SCOUTING=true
NODE_ZENOH_MULTICAST_SCOUTING=true
NODE_NETWORK_AUTH_TOKEN=$AuthToken
NODE_FLEET_TOKEN=$NetworkAuthToken
NODE_INVITE_CODE=$InviteCode
"@
    # NOT Set-Content: under Windows PowerShell 5.1, `-Encoding UTF8` writes a
    # UTF-8 BOM, and python-dotenv reads env files as utf-8 WITHOUT stripping
    # one -- so the first key arrived as \ufeffNODE_ID, pydantic-settings never
    # matched it, and every such host silently registered as the default id
    # "node-local", colliding with any second host queryable through the mesh.
    # WriteAllText with UTF8Encoding($false) emits BOM-less UTF-8 identically
    # under powershell.exe and pwsh.
    [System.IO.File]::WriteAllText($EnvFile, $EnvContent, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "[OK] Environment configured: $EnvFile" -ForegroundColor Green
    Write-Host "[OK] Generated NODE_NETWORK_AUTH_TOKEN for the local control API." -ForegroundColor Green
} else {
    # A re-run without -SchedulerUrl used to reset the URL to the default
    # (M-85e357fd15). Only a URL the caller chose replaces the existing one.
    if ($PSBoundParameters.ContainsKey('SchedulerUrl') -or $env:SCHEDULER_URL -or
        -not (Select-String -Path $EnvFile -Pattern '^NODE_SCHEDULER_URL=' -Quiet)) {
        Set-EnvLine -Path $EnvFile -Key "NODE_SCHEDULER_URL" -Value $SchedulerUrl
        Write-Host "[OK] Updated NODE_SCHEDULER_URL in $EnvFile to $SchedulerUrl" -ForegroundColor Green
    } elseif (Test-NamesDeadHost (Get-EnvValue -Path $EnvFile -Key "NODE_SCHEDULER_URL")) {
        # A value an old installer chose, pointing at a host nobody runs (D6).
        $DeadUrl = Get-EnvValue -Path $EnvFile -Key "NODE_SCHEDULER_URL"
        Set-EnvLine -Path $EnvFile -Key "NODE_SCHEDULER_URL" -Value $SchedulerUrl
        Write-Host "[WARN] NODE_SCHEDULER_URL=$DeadUrl is a pre-D6 default that no one operates; replaced with $SchedulerUrl (pass -SchedulerUrl to choose another)." -ForegroundColor Yellow
    } else {
        Write-Host "[INFO] Kept NODE_SCHEDULER_URL in $EnvFile (pass -SchedulerUrl to change it)." -ForegroundColor Blue
    }

    # Upgrade path: installs predating the control-API credential have no token,
    # and the API fails closed, so add one rather than leave the node unreachable.
    if (-not (Select-String -Path $EnvFile -Pattern '^NODE_NETWORK_AUTH_TOKEN=' -Quiet)) {
        Add-Content -Path $EnvFile -Value "NODE_NETWORK_AUTH_TOKEN=$AuthToken"
        Write-Host "[OK] Added NODE_NETWORK_AUTH_TOKEN to $EnvFile (control API now requires it)." -ForegroundColor Green
    }

    # Upgrade path for D9: a host installed before the split has no fleet token line.
    # Replaced rather than appended when one already exists -- a rotated fleet secret
    # is the ordinary reason to re-run this, and two NODE_FLEET_TOKEN= lines would
    # resolve by parse order rather than by intent.
    if ($NetworkAuthToken) {
        if (Select-String -Path $EnvFile -Pattern '^NODE_FLEET_TOKEN=' -Quiet) {
            Set-EnvLine -Path $EnvFile -Key "NODE_FLEET_TOKEN" -Value $NetworkAuthToken
        } else {
            Add-Content -Path $EnvFile -Value "NODE_FLEET_TOKEN=$NetworkAuthToken"
        }
        Write-Host "[OK] Set NODE_FLEET_TOKEN in $EnvFile (admission secret, decision D9)." -ForegroundColor Green
    }

    # Same upgrade path as the token: an install predating D4 has no invite line,
    # and re-running with -InviteCode has to be able to set one.
    if ($InviteCode) {
        if (Select-String -Path $EnvFile -Pattern '^NODE_INVITE_CODE=' -Quiet) {
            Set-EnvLine -Path $EnvFile -Key "NODE_INVITE_CODE" -Value $InviteCode
        } else {
            Add-Content -Path $EnvFile -Value "NODE_INVITE_CODE=$InviteCode"
        }
        Write-Host "[OK] Set NODE_INVITE_CODE in $EnvFile (decision D4)." -ForegroundColor Green
    }

    # Only when routers were passed: install.sh leaves them alone on re-run, and an
    # unconditional rewrite reset a WAN host's routers to [] (M-3375f93430).
    if ($BootstrapRouter.Count -gt 0) {
        Set-EnvLine -Path $EnvFile -Key "NODE_BOOTSTRAP_ROUTERS" -Value $BootstrapRoutersJson
        Write-Host "[OK] Set NODE_BOOTSTRAP_ROUTERS in $EnvFile." -ForegroundColor Green
    } elseif (Test-NamesDeadHost (Get-EnvValue -Path $EnvFile -Key "NODE_BOOTSTRAP_ROUTERS")) {
        $DeadRouters = Get-EnvValue -Path $EnvFile -Key "NODE_BOOTSTRAP_ROUTERS"
        $KeptRouters = Remove-DeadRouters $DeadRouters
        Set-EnvLine -Path $EnvFile -Key "NODE_BOOTSTRAP_ROUTERS" -Value $KeptRouters
        Write-Host "[WARN] NODE_BOOTSTRAP_ROUTERS=$DeadRouters names a pre-D6 router no one operates; replaced with $KeptRouters (only the dead entries dropped; [] is multicast scouting; pass -BootstrapRouter to choose one)." -ForegroundColor Yellow
    }
}

Write-Host "[INFO] Control API credential is in $EnvFile as NODE_NETWORK_AUTH_TOKEN." -ForegroundColor Blue
Write-Host "[INFO] Send it as the 'X-Network-Auth-Token' header, or set NODE_AUTH_TOKEN for the dashboard." -ForegroundColor Blue
Write-Host "[INFO] The operator's fleet token, if any, is NODE_FLEET_TOKEN -- a different secret (D9)." -ForegroundColor Blue

# Virtual Environment
$VenvDir = Join-Path $NodeDir ".venv"
if (-not (Test-Path $VenvDir)) {
    Write-Host "[INFO] Creating Python Virtual Environment in packages/node/.venv..." -ForegroundColor Blue
    & $PythonCmd -m venv $VenvDir
    Assert-LastExitCode "Could not create the virtual environment"
}

$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPip = Join-Path $VenvDir "Scripts\pip.exe"

# packages/shared FIRST. `public-intelligence-node` depends on
# `public-intelligence-shared` (ROADMAP C8), which is a local path dependency with no
# presence on any index -- so installing node first makes pip search PyPI, find
# nothing, and fail with "No matching distribution found". install.sh has installed
# both in this order since C8; this file was never updated to match.
$SharedDir = Join-Path $RepoRoot "packages/shared"
Write-Host "[INFO] Installing shared package (packages/shared)..." -ForegroundColor Blue
& $VenvPip install -e $SharedDir --quiet
Assert-LastExitCode "Failed to install packages/shared"

Write-Host "[INFO] Installing Node dependencies..." -ForegroundColor Blue
& $VenvPip install -e "$NodeDir[dev]" --quiet
Assert-LastExitCode "Failed to install packages/node"

# Only reached when every step above actually succeeded. This banner used to print
# unconditionally, including over a failed pip.
Write-Host ""
Write-Host "==============================================================================" -ForegroundColor Green
Write-Host "               Installation Complete! Host Node is Ready.                    " -ForegroundColor Green
Write-Host "==============================================================================" -ForegroundColor Green
Write-Host ""

# Launch detached background daemon with both output streams on record.
#
# python.exe, not pythonw: under pythonw the interpreter's sys.stdout and
# sys.stderr are None, so an import-time traceback prints NOWHERE -- not to a
# console, not to a redirected pipe, simply nowhere -- and a daemon that died
# in its first second was undiagnosable forever (the exact failure the first
# real CI execution of this installer hit). The POSIX launcher has always kept
# `nohup >> node.log`; this is that, in PowerShell's idiom. Start-Process
# refuses to redirect both streams into one file, so stderr gets its own.
Write-Host "Launching Host Node Daemon in persistent background..." -ForegroundColor Yellow
$NodePort = 8080
$DaemonLog = Join-Path $NodeDir "node.log"
$DaemonErrLog = Join-Path $NodeDir "node.err.log"

# Refuse to launch onto a port something already holds. The health probe below cannot
# tell a new daemon from a STALE one on the same port: the new process fails to bind
# and exits, but a probe landing first gets the old daemon's 200 and reports success
# while traffic keeps hitting the old node. Matching PIDs afterwards is unreliable --
# a venv's python.exe is a launcher that spawns the real interpreter -- so check first.
$PortHolder = Get-NetTCPConnection -LocalPort $NodePort -State Listen -ErrorAction SilentlyContinue |
    Select-Object -First 1
if ($PortHolder) {
    $HolderPid = $PortHolder.OwningProcess
    $HolderName = (Get-Process -Id $HolderPid -ErrorAction SilentlyContinue).ProcessName
    Write-Host "[ERROR] Port $NodePort is already in use by PID $HolderPid ($HolderName)." -ForegroundColor Red
    Write-Host "        Likely a node from an earlier install. Stop it, then re-run:" -ForegroundColor Red
    Write-Host "          Stop-Process -Id $HolderPid" -ForegroundColor Red
    exit 1
}

$Daemon = Start-Process -FilePath $VenvPython `
    -ArgumentList "-m node.main --host 0.0.0.0 --port $NodePort" `
    -WorkingDirectory $NodeDir -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $DaemonLog -RedirectStandardError $DaemonErrLog

# A detached process reports nothing back: its output is discarded and
# $ErrorActionPreference traps nothing for it. The success message below used to
# print unconditionally, which is the launch twin of the pip defect Assert-LastExitCode
# fixed above: a daemon whose imports fail, or whose port a STALE pre-update daemon
# already holds -- so a re-run "succeeded" while traffic kept hitting the old node --
# looked identical to a working one. /health answers 200 ("degraded") even when Ollama
# and the Scheduler are down, so reaching it proves exactly what an installer can
# honestly prove: the process survived startup and is serving.
# 127.0.0.1, not localhost: the daemon binds 0.0.0.0 (IPv4-only), and on Windows
# `localhost` resolves to ::1 first -- the second real CI execution watched a
# fully healthy daemon ("Uvicorn running on http://0.0.0.0:8080" in its own log)
# fail every localhost probe for 90 seconds because they dialed the IPv6 door.
$HealthUrl = "http://127.0.0.1:$NodePort/health"
$Serving = $false
for ($Attempt = 1; $Attempt -le 30; $Attempt++) {
    if ($Daemon.HasExited) { break }
    try {
        $Probe = Invoke-WebRequest -Uri $HealthUrl -UseBasicParsing -TimeoutSec 5
        if ($Probe.StatusCode -eq 200) { $Serving = $true; break }
    } catch {
        # Silence here cost a full diagnosis cycle: refused, timed out, proxied and
        # answered-by-nobody all looked identical while the daemon swore it was
        # serving. Say WHY each knock failed (first, then every tenth).
        if (($Attempt -eq 1) -or ($Attempt % 10 -eq 0)) {
            Write-Host "[INFO] Health probe attempt ${Attempt} failed: $($_.Exception.Message)" -ForegroundColor DarkGray
        }
    }
    Start-Sleep -Seconds 1
}

if (-not $Serving) {
    # Who owns the port, if anyone? A LISTENING entry means the daemon bound but
    # never served; its absence means it never bound at all despite its own log.
    $PortOwner = netstat -ano | Select-String ":$NodePort\s"
    foreach ($Line in $PortOwner) { Write-Host "[ERROR] netstat: $($Line.ToString().Trim())" -ForegroundColor Red }
    # Cross-examination with a second, independent HTTP stack: if curl.exe gets an
    # answer that Invoke-WebRequest's HttpClient never sees, the daemon serves and
    # the .NET probe stack lies; if curl also hangs, the daemon truly is mute --
    # bound but not serving, which points inside the process, not at the probe.
    $CurlVerdict = & curl.exe -s -m 12 -o NUL -w "HTTP %{http_code} after %{time_total}s" $HealthUrl 2>&1
    Write-Host "[ERROR] curl.exe cross-check: ${CurlVerdict}" -ForegroundColor Red
    $Established = (Get-NetTCPConnection -LocalPort $NodePort -State Established -ErrorAction SilentlyContinue | Measure-Object).Count
    Write-Host "[ERROR] established connections on port ${NodePort}: ${Established}" -ForegroundColor Red
    Write-Host ""
    Write-Host "[ERROR] The Host Node daemon did not answer ${HealthUrl} within 30 seconds." -ForegroundColor Red
    if ($Daemon.HasExited) {
        Write-Host "[ERROR] Its process exited immediately with code $($Daemon.ExitCode)." -ForegroundColor Red
        # The daemon's own words are the diagnosis. Print them here, where a host
        # operator (or CI) sees them, instead of leaving them buried in a file.
        foreach ($Log in @($DaemonErrLog, $DaemonLog)) {
            if (Test-Path $Log) {
                $Lines = Get-Content $Log -ErrorAction SilentlyContinue
                if ($Lines) {
                    Write-Host "[ERROR] --- $((Split-Path $Log -Leaf)) ---" -ForegroundColor Red
                    $Lines | Select-Object -Last 40 | ForEach-Object { Write-Host "[ERROR] $_" -ForegroundColor Red }
                }
            }
        }
    }
    Write-Host "[ERROR] Full daemon output: ${DaemonLog} and ${DaemonErrLog}" -ForegroundColor Red
    Write-Host "[ERROR] If a node was installed here before and still runs, THAT stale pre-update" -ForegroundColor Red
    Write-Host "[ERROR] process holds the port: stop it (Task Manager -> python.exe under" -ForegroundColor Red
    Write-Host "[ERROR] packages\node\.venv), then re-run this installer." -ForegroundColor Red
    # Ours, still alive but not serving: stop it, or it keeps the port and the next
    # re-run fails exactly as the message above describes (M-0672b8d525).
    if (-not $Daemon.HasExited) {
        Stop-Process -Id $Daemon.Id -Force -ErrorAction SilentlyContinue
        Write-Host "[ERROR] Stopped the daemon this run started (PID $($Daemon.Id))." -ForegroundColor Red
    }
    Write-Host "[ERROR] Installation aborted before claiming success." -ForegroundColor Red
    exit 1
}

Write-Host "[OK] Host Node daemon launched successfully in persistent background!" -ForegroundColor Green
Write-Host "[INFO] The node will continue running even if you close PowerShell." -ForegroundColor Blue
# What install.sh --start prints through the launcher. Reports; does not gate.
Write-Registration -ReadyUrl "http://127.0.0.1:$NodePort/health/ready"
Write-Host ""
# The Set-Location is load-bearing, not tidiness. Settings resolve env_file=".env"
# against the WORKING DIRECTORY, so a node started from the repo root finds no
# config and silently runs on defaults -- wrong id, no credential, and a
# scheduler_url pointing at the host's own localhost. This command previously had no
# `cd`, so following it produced a node that retried "All connection attempts failed"
# against a Scheduler that was up the entire time.
Write-Host "To manually check or restart your node, run:" -ForegroundColor Yellow
Write-Host "   Set-Location '$NodeDir'" -ForegroundColor Cyan
Write-Host "   & '$VenvPython' -m node.main --host 0.0.0.0 --port 8080" -ForegroundColor Cyan
Write-Host ""
Write-Host "[INFO] Start it from packages/node -- it reads .env from the working directory." -ForegroundColor Blue

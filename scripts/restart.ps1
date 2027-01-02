param(
    [switch]$StatusOnly
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$appPy = Join-Path $repoRoot "app.py"
$venvPyw = Join-Path $repoRoot ".venv\Scripts\pythonw.exe"
$venvPy = Join-Path $repoRoot ".venv\Scripts\python.exe"

function Get-HubDesktopProcesses {
    Get-CimInstance Win32_Process | Where-Object {
        ($_.Name -match '^pythonw?\.exe$') -and
        ($_.CommandLine -match 'google_account_hub') -and
        ($_.CommandLine -match 'app\.py')
    }
}

$existing = @(Get-HubDesktopProcesses)

if ($StatusOnly) {
    if ($existing.Count -gt 0) {
        $pids = ($existing | Select-Object -ExpandProperty ProcessId) -join ","
        Write-Host "[Handoff Desktop] RUNNING (PID: $pids)" -ForegroundColor Green
        exit 0
    } else {
        Write-Host "[Handoff Desktop] NOT RUNNING" -ForegroundColor Yellow
        exit 0
    }
}

if ($existing.Count -gt 0) {
    foreach ($proc in $existing) {
        Write-Host "[Handoff Desktop] Stopping old PID $($proc.ProcessId)..."
        Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
    }
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 150
        if (@(Get-HubDesktopProcesses).Count -eq 0) {
            break
        }
    }
}

$exe = if (Test-Path $venvPyw) { $venvPyw } elseif (Test-Path $venvPy) { $venvPy } else { "pythonw.exe" }
$started = Start-Process -FilePath $exe -ArgumentList @($appPy) -WorkingDirectory $repoRoot -PassThru

Start-Sleep -Milliseconds 800
$alive = @(Get-HubDesktopProcesses)
if ($alive.Count -gt 0) {
    $pids = ($alive | Select-Object -ExpandProperty ProcessId) -join ","
    Write-Host "[Handoff Desktop] Restarted OK (PID: $pids)" -ForegroundColor Green
    exit 0
} elseif ($started -and -not $started.HasExited) {
    Write-Host "[Handoff Desktop] Started (PID: $($started.Id))" -ForegroundColor Green
    exit 0
} else {
    Write-Host "[Handoff Desktop] Failed to start ($exe $appPy)" -ForegroundColor Red
    exit 1
}

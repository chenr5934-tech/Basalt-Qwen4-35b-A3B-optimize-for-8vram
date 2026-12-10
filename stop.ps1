# basalt stop logic: graceful unload, then kill by port / command-line signature
$ErrorActionPreference = 'SilentlyContinue'
$Port = 8090
$Url  = "http://127.0.0.1:$Port"

function Count-Left {
    $c = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
    $b = @(Get-Process basalt -ErrorAction SilentlyContinue)
    $s = @(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'serve\.server' })
    return [pscustomobject]@{ Port = $c.Count; Basalt = $b.Count; Serve = $s.Count }
}

$before = Count-Left
if ($before.Port -eq 0 -and $before.Basalt -eq 0 -and $before.Serve -eq 0) {
    Write-Host "[basalt] not running"
    exit 0
}
Write-Host ("[basalt] before: port {0} / basalt.exe {1} / serve.server {2}" -f $before.Port, $before.Basalt, $before.Serve)

# 1) graceful unload so the engine saves its learned expert placement
Write-Host "[basalt] 1/4 graceful unload (save expert placement)..."
try {
    $r = Invoke-RestMethod -Method Post -Uri "$Url/v1/unload" -ContentType 'application/json' -Body '{}' -TimeoutSec 120
    Write-Host ("      unload: " + $r.status)
} catch {
    Write-Host ("      unload skipped: " + $_.Exception.Message)
}
Start-Sleep -Seconds 8

# 2) key step: find the grandchild process actually holding port 8090
Write-Host "[basalt] 2/4 killing listeners on port $Port..."
$pids = @()
1..3 | ForEach-Object {
    $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($c) { $pids += $c.OwningProcess }
    Start-Sleep -Milliseconds 800
}
$pids = $pids | Sort-Object -Unique
if ($pids) {
    foreach ($p in $pids) {
        $proc = Get-Process -Id $p -ErrorAction SilentlyContinue
        $nm = if ($proc) { $proc.ProcessName } else { '?' }
        Write-Host ("      kill PID {0} ({1})" -f $p, $nm)
        Stop-Process -Id $p -Force -ErrorAction SilentlyContinue
    }
} else {
    Write-Host "      no listener on port"
}

# 3) kill basalt.exe itself
Write-Host "[basalt] 3/4 killing basalt.exe..."
& taskkill /F /T /IM basalt.exe 2>&1 | Out-Null

# 4) fallback: kill every serve.server by command-line signature
Write-Host "[basalt] 4/4 fallback: killing serve.server..."
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'serve\.server' } | ForEach-Object {
    Write-Host ("      kill serve.server PID " + $_.ProcessId)
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
}

Start-Sleep -Seconds 2

$after = Count-Left
if ($after.Port -eq 0 -and $after.Basalt -eq 0 -and $after.Serve -eq 0) {
    Write-Host "[basalt] stopped. port released, VRAM released."
    exit 0
}
Write-Host ("[basalt] WARNING leftovers: port {0} / basalt.exe {1} / serve.server {2}" -f $after.Port, $after.Basalt, $after.Serve)
exit 1

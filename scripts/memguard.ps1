# Machine memory guard. The queue (lockq.sh) measures load only when it grants a slot and does not see processes
# outside the queue; an analysis script run outside it can eat 15-30 GB and freeze the machine.
#
# Every $Sec seconds: if used memory >= $KillPct %, kill the tree of the largest compute process (python, rustc,
# cargo, a slicer) bigger than $MinGB GB that descends from this project's commands (not other projects), except the
# project's page server listening on -Port. The logged command line masks values after = and token/secret/password/key.
# When used memory >= $ServerPct %, the page server is restarted with <StateDir>\restart<Port>.ps1, at most once
# per 10 minutes. A MEMGUARD line goes to run.log and alerts.log in the state dir. One instance (memguard.pid);
# started by the queue watcher (lockq.sh watchd); a second start with a live instance exits at once.
#
# -StateDir: queue state directory (paths.state_dir); -Port: page server port (page.port). Without -Port (0) the
# guard does not protect any server and lockq.sh does not start it at all.
param([int]$KillPct = 90, [int]$ServerPct = 95, [int]$MinGB = 3, [int]$Sec = 5, [string]$StateDir = '', [int]$Port = 0)
if (-not $StateDir) { exit 0 }
$D = $StateDir
# The project root is two levels above the queue state dir (output/orchestrator). Only processes that descend from
# a command of this project (its command line names the root) may be killed: a job of another project is not ours.
$Root = Split-Path (Split-Path $D -Parent) -Parent
# Compare paths with forward slashes and without case: Git Bash writes C:/x/y, PowerShell writes C:\x\y.
$RootN = ($Root -replace '\\', '/').TrimEnd('/')
function Test-OwnProcess([int]$procId) {
  $cur = $procId
  for ($i = 0; $i -lt 16 -and $cur -gt 4; $i++) {
    $pr = Get-CimInstance Win32_Process -Filter "ProcessId=$cur" -ErrorAction SilentlyContinue
    if (-not $pr) { return $false }
    $cl = if ($pr.CommandLine) { $pr.CommandLine -replace '\\', '/' } else { '' }
    if ($cl -and $cl.IndexOf($RootN, [StringComparison]::OrdinalIgnoreCase) -ge 0) { return $true }
    $cur = [int]$pr.ParentProcessId
  }
  return $false
}
# Command line for the log: values after = and after token/secret/password/key words are masked.
function Mask-CommandLine([string]$raw) {
  if (-not $raw) { return '' }
  $m = ($raw -replace '=\S+', '=***') -replace '(?i)((?:token|secret|password|key)\s+)\S+', '$1***'
  return $m.Substring(0, [math]::Min(200, $m.Length))
}
$pidf = Join-Path $D 'memguard.pid'
$old = Get-Content $pidf -ErrorAction SilentlyContinue
if ($old -and (Get-Process -Id $old -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match 'pwsh' })) { exit 0 }
$PID | Set-Content $pidf
function Write-Guard([string]$m) {
  $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') MEMGUARD $m"
  foreach ($f in 'run.log', 'alerts.log') { Add-Content -Path (Join-Path $D $f) -Value $line -Encoding utf8 }
}
Write-Guard "start $PID (threshold $KillPct%, process from $MinGB GB)"
$lastRestart = [datetime]::MinValue
$names = "Name='python.exe' OR Name='rustc.exe' OR Name='cargo.exe'"
while ($true) {
  try {
    $os = Get-CimInstance Win32_OperatingSystem
    $used = 100 - [math]::Round($os.FreePhysicalMemory * 100 / $os.TotalVisibleMemorySize)
    if ($used -ge $KillPct) {
      $keep = @()
      if ($Port -gt 0) {
        try { $keep = @((Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop).OwningProcess) } catch {}
      }
      $big = Get-CimInstance Win32_Process -Filter $names |
        Where-Object { $_.PrivatePageCount -gt $MinGB * 1GB } | Sort-Object PrivatePageCount -Descending
      $p = $big | Where-Object { $keep -notcontains $_.ProcessId -and (Test-OwnProcess $_.ProcessId) } | Select-Object -First 1
      if ($p) {
        $gb = [math]::Round($p.PrivatePageCount / 1GB, 1)
        $cmd = Mask-CommandLine $p.CommandLine
        taskkill /PID $p.ProcessId /T /F | Out-Null
        Write-Guard "memory $used%: killed $($p.Name) $($p.ProcessId) $gb GB: $cmd"
        Start-Sleep 5; continue
      }
      $rs = Join-Path $D "restart$Port.ps1"
      # the page server is identified by its pid (the listener on $Port), never by "the largest process"
      $srv = if ($keep.Count -gt 0) { Get-Process -Id $keep[0] -ErrorAction SilentlyContinue } else { $null }
      if ($Port -gt 0 -and $srv -and $used -ge $ServerPct -and (Test-Path $rs) -and ((Get-Date) - $lastRestart).TotalMinutes -ge 10) {
        # a page server that ate the memory is restarted (its scene lives on the server, a browser refresh brings it back)
        $gb = [math]::Round($srv.PrivateMemorySize64 / 1GB, 1)
        $r = & pwsh -NoProfile -File $rs
        $lastRestart = Get-Date
        Write-Guard "memory $used%: server $Port held $gb GB - restarted ($r)"; continue
      }
      if ($srv) { Write-Guard "memory $used%: server $Port is the largest, restart at $ServerPct% (at most once per 10 minutes)"; Start-Sleep 30; continue }
    }
  } catch { }
  Start-Sleep $Sec
}

# Process tree of a queue holder: is the root alive and how many CPU seconds the whole tree used.
# One-line output: "<alive 0|1> <cpu_seconds> <process count>".
# -Extra: comma-separated winpids of run's descendants taken from the MSYS table (fork+exec of Git Bash detaches the
# parent in Windows).
param([int]$Root, [string]$Extra = '')
$all = Get-CimInstance Win32_Process | Select-Object ProcessId, ParentProcessId
$kids = @{}
foreach ($p in $all) {
    $k = [int]$p.ParentProcessId
    if (-not $kids.ContainsKey($k)) { $kids[$k] = New-Object System.Collections.Generic.List[int] }
    $kids[$k].Add([int]$p.ProcessId)
}
$alive = [int](@($all | Where-Object { $_.ProcessId -eq $Root }).Count -gt 0)
$ids = New-Object System.Collections.Generic.List[int]
$queue = New-Object System.Collections.Generic.Queue[int]
$seen = New-Object System.Collections.Generic.HashSet[int]
$live = New-Object System.Collections.Generic.HashSet[int]; foreach ($p in $all) { [void]$live.Add([int]$p.ProcessId) }
if ($alive) { $queue.Enqueue($Root) }
foreach ($e in $Extra.Split(',', [StringSplitOptions]::RemoveEmptyEntries)) { $v = [int]$e; if ($live.Contains($v)) { $queue.Enqueue($v) } }
while ($queue.Count -gt 0) {
    $x = $queue.Dequeue(); if (-not $seen.Add($x)) { continue }; $ids.Add($x)
    if ($kids.ContainsKey($x)) { foreach ($c in $kids[$x]) { if ($c -ne $x) { $queue.Enqueue($c) } } }
}
$cpu = 0.0
foreach ($i in $ids) { try { $cpu += (Get-Process -Id $i -ErrorAction Stop).CPU } catch {} }
"{0} {1:F1} {2}" -f $alive, $cpu, $ids.Count

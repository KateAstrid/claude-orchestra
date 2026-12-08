# Machine load for the queue (lockq.sh, slot grant): "<cpu %> <ram used %> <free GB>".
# CPU is the "CPU utilization" of Task Manager (the Processor Utility counter, frequency aware), averaged over $Sec
# seconds from raw counters: the difference of two samples gives the exact mean over the whole window, not three
# instantaneous points. Instantaneous samples jumped between 42% and 93% and a slot was granted into a dip, while
# Processor Time showed 74-87% when Task Manager showed 93-100%.
# WMI counters, not Get-Counter: counter names are localized.
param([int]$Sec = 10)
$f = "Name='_Total'"
$a = Get-CimInstance Win32_PerfRawData_Counters_ProcessorInformation -Filter $f
Start-Sleep -Seconds $Sec
$b = Get-CimInstance Win32_PerfRawData_Counters_ProcessorInformation -Filter $f
$db = [double]($b.PercentProcessorUtility_Base - $a.PercentProcessorUtility_Base)
if ($db -gt 0) {
    $cpu = [math]::Min(100, [double]($b.PercentProcessorUtility - $a.PercentProcessorUtility) / $db)
} else {
    # no Utility counter: processor time from raw counters over the same window
    $p = Get-CimInstance Win32_PerfRawData_PerfOS_Processor -Filter $f
    Start-Sleep -Seconds $Sec
    $q = Get-CimInstance Win32_PerfRawData_PerfOS_Processor -Filter $f
    $cpu = 100 * (1 - ($q.PercentProcessorTime - $p.PercentProcessorTime) / ($q.Timestamp_Sys100NS - $p.Timestamp_Sys100NS))
}
$o = Get-CimInstance Win32_OperatingSystem
$ram = [int](100 - 100 * $o.FreePhysicalMemory / $o.TotalVisibleMemorySize)
[string]::Format([Globalization.CultureInfo]::InvariantCulture, "{0} {1} {2:F1}", [int]$cpu, $ram, ($o.FreePhysicalMemory / 1MB))

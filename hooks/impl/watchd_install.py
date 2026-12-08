#!/usr/bin/env python
"""SessionStart: keeps the Task Scheduler job of the queue watchdog stable across plugin updates.

Problem: the path `${CLAUDE_PLUGIN_ROOT}` changes on every update (a new version folder). A job written with the path
of version 0.1.0 would point at a deleted folder after the update.

Solution: the job runs NOT the script of a version but a shim `watchd-<project>.ps1` in the plugin data folder
(`${CLAUDE_PLUGIN_DATA}`, survives updates). On every run the shim looks for the newest version of `orchestra-kit`
in the plugin cache (`<config>/plugins/cache/*/orchestra-kit/<version>/scripts/lockq.sh`) and runs
`lockq.sh watchd` of that version with CLAUDE_PROJECT_DIR of the project. The job is registered once (or again, if the
path to the shim in it has changed); on a plugin update it is not re-registered.

Works only on Windows and only if queue.watchdog_task is set in .claude/orchestra.json. Fail-open: any error is
silently skipped (the session is not blocked). Invocation: SessionStart (no matcher).
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

INSTALL_PS1 = r"""
param([string]$Task, [string]$Launcher)
$ErrorActionPreference = 'Stop'
$arg = '-NoProfile -WindowStyle Hidden -File "' + $Launcher + '"'
$existing = Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue
if ($existing -and ($existing.Actions | Where-Object { $_.Arguments -eq $arg })) { Write-Output 'same'; exit 0 }
# A job with this name that does not run our launcher (watchd-*.ps1) is not ours: it is never replaced.
if ($existing -and -not ($existing.Actions | Where-Object { $_.Arguments -like '*watchd-*.ps1*' })) { Write-Output 'foreign'; exit 0 }
$action = New-ScheduledTaskAction -Execute 'pwsh.exe' -Argument $arg
$triggers = @((New-ScheduledTaskTrigger -AtLogOn),
              (New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) -RepetitionInterval (New-TimeSpan -Minutes 5)))
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $Task -Action $action -Trigger $triggers -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $Task
Write-Output 'registered'
"""

LAUNCHER = r"""# Queue watchdog shim (created by the orchestra-kit plugin, rewritten on every session start).
$ErrorActionPreference = 'SilentlyContinue'
$proj = '{proj}'
$cache = '{cache}'
$cands = Get-ChildItem -Path $cache -Recurse -Filter lockq.sh -ErrorAction SilentlyContinue |
  Where-Object {{ $_.Directory.Name -eq 'scripts' -and $_.Directory.Parent.Parent.Name -eq 'orchestra-kit' }}
$pick = $cands | Sort-Object {{ try {{ [version]$_.Directory.Parent.Name }} catch {{ [version]'0.0' }} }} -Descending | Select-Object -First 1
if (-not $pick) {{ exit 1 }}
$bash = 'C:\Program Files\Git\bin\bash.exe'
if (-not (Test-Path $bash)) {{ $bash = 'bash' }}
$env:CLAUDE_PROJECT_DIR = $proj
& $bash ($pick.FullName -replace '\\', '/') watchd
"""


def main() -> int:
    if os.name != "nt":
        return 0
    try:
        from config import load
        cfg = load()
        task = cfg.get("queue.watchdog_task")
        if not task:
            return 0
        proj = str(cfg.project_dir)
        cfgdir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        cache = cfgdir / "plugins" / "cache"
        data = Path(os.environ.get("CLAUDE_PLUGIN_DATA") or cfgdir / "plugins" / "data" / "orchestra-kit")
        data.mkdir(parents=True, exist_ok=True)
        slug = hashlib.sha1(proj.lower().encode("utf-8")).hexdigest()[:10]
        launcher = data / f"watchd-{slug}.ps1"
        install = data / "install-watchd.ps1"
        launcher.write_text(LAUNCHER.format(proj=proj.replace("'", "''"),
                                            cache=str(cache).replace("'", "''")), encoding="utf-8-sig")
        install.write_text(INSTALL_PS1, encoding="utf-8-sig")
        if os.environ.get("ORCH_WATCHD_DRYRUN"):  # tests: the files are written, the job is not touched
            print(str(launcher))
            return 0
        # A failed installation does not block the session (fail-open): the return code and the output are ignored.
        subprocess.run(["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(install),
                            "-Task", task, "-Launcher", str(launcher)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25)
        return 0
    except Exception:
        return 0


if __name__ == "__main__":
    sys.exit(main())

"""Memory limit for one lockq queue entry. A watcher alone is not enough: it kills runs that hit the machine's
limit, and the work does not get done. A per-run limit fails only the run that overspends.

    python memcap.py <GB> -- <command with arguments>

The process joins a Windows Job Object with a JobMemoryLimit on the whole tree: the command and all its children.
Exceeding it refuses memory allocation (MemoryError in Python, an error in Rust) for that run only, instead of
freezing the machine. 0 GB means no limit. The exit code is the command's; stderr gets the peak memory and, when the
limit is reached, a line "memcap: limit ... exhausted".
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
from ctypes import wintypes

JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9


class _Basic(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD)]


class _Io(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _Extended(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _Basic), ("IoInfo", _Io),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def _job(limit: int):
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObject")
    info = _Extended()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_JOB_MEMORY
    info.JobMemoryLimit = limit
    if not k32.SetInformationJobObject(wintypes.HANDLE(job), JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                       ctypes.byref(info), ctypes.sizeof(info)):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject")
    if not k32.AssignProcessToJobObject(wintypes.HANDLE(job),
                                        wintypes.HANDLE(k32.GetCurrentProcess())):
        raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject")
    return k32, job


def _peak(k32, job) -> int:
    info = _Extended()
    ok = k32.QueryInformationJobObject(wintypes.HANDLE(job), JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                       ctypes.byref(info), ctypes.sizeof(info), None)
    return int(info.PeakJobMemoryUsed) if ok else 0


class _Accounting(ctypes.Structure):
    _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                ("ThisPeriodTotalUserTime", ctypes.c_int64),
                ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]


JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION = 1
JOB_OBJECT_BASIC_PROCESS_ID_LIST = 3


def _account(k32, job) -> tuple[float, list[int]]:
    """CPU seconds of the whole job (all processes, finished ones included: the sum never drops) and the pids of
    the job's live processes."""
    acc = _Accounting()
    cpu = 0.0
    if k32.QueryInformationJobObject(wintypes.HANDLE(job), JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION,
                                     ctypes.byref(acc), ctypes.sizeof(acc), None):
        cpu = (acc.TotalUserTime + acc.TotalKernelTime) / 1e7
    n = 1024
    buf = (ctypes.c_size_t * (n + 2))()  # two DWORD header fields - the first is a ULONG_PTR
    pids: list[int] = []
    if k32.QueryInformationJobObject(wintypes.HANDLE(job), JOB_OBJECT_BASIC_PROCESS_ID_LIST,
                                     ctypes.byref(buf), ctypes.sizeof(buf), None):
        listed = int(buf[0]) >> 32
        pids = [int(buf[1 + i]) for i in range(min(listed, n))]
    return cpu, pids


def _report_cpu(k32, job, path: str, every: float, stop: threading.Event) -> None:
    """The queue watcher does not see descendants of a nested `bash script` under memcap (the Windows parent chain
    breaks on fork+exec and the MSYS table starts anew under the native process) and used to drop live runs as
    "hung +0.0 s". Every `every` seconds the CPU and pids of the whole job go to a file (`run.meta/<name>.jobcpu`):
    the watcher takes it instead of the tree sum and kills those pids too."""
    while True:
        try:
            cpu, pids = _account(k32, job)
            tmp = f"{path}.{os.getpid()}"
            with open(tmp, "w", encoding="ascii") as fh:
                fh.write(f"{cpu:.1f} {','.join(map(str, pids))}\n")
            os.replace(tmp, path)
        except OSError:
            pass
        if stop.wait(every):
            break
    try:
        os.remove(path)
    except OSError:
        pass


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] != "--":
        print("memcap: python memcap.py <GB> -- <command>", file=sys.stderr)
        return 2
    gb, cmd = float(argv[0]), argv[2:]
    # CreateProcess does not find a relative path with slashes (.venv/Scripts/python.exe failed with
    # FileNotFoundError): make the path absolute, resolve a bare name through PATH
    exe = cmd[0]
    if not os.path.isabs(exe) and ('/' in exe or os.sep in exe):
        exe = os.path.abspath(exe)
    else:
        exe = shutil.which(exe) or exe
    cmd = [exe, *cmd[1:]]
    if gb <= 0:
        return subprocess.call(cmd)
    limit = int(gb * 1024 ** 3)
    try:
        k32, job = _job(limit)
    except OSError as err:  # better no limit than no run: the memory guard remains the safety net
        print(f"memcap: limit not set ({err}), running without it", file=sys.stderr)
        return subprocess.call(cmd)
    report = os.environ.get("LQ_JOBCPU")  # lockq run: run.meta/<name>.jobcpu
    stop = threading.Event()
    writer = None
    if report:
        every = float(os.environ.get("LQ_JOBCPU_S", "15"))
        writer = threading.Thread(target=_report_cpu, daemon=True,
                                  args=(k32, job, report, every, stop))
        writer.start()
    try:
        rc = subprocess.call(cmd)
    finally:
        stop.set()
        if writer is not None:
            writer.join(5)
    peak = _peak(k32, job)
    note = f"memcap: peak {peak / 1024 ** 3:.1f} GB of {gb:g} GB"
    if peak >= limit * 0.98:
        note += (f"; limit {gb:g} GB exhausted - the run ran out of memory "
                 "(raise it with LQ_MEM_GB=<GB> before run)")
    print(note, file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Find the bash that runs the plugin's shell commands in scripts (smoke check, remote status).

On Windows a bare "bash" is often the WSL launcher C:\\Windows\\System32\\bash.exe, which fails without an installed
distribution; Git Bash is the bash the plugin needs. Order on Windows: the CLAUDE_CODE_GIT_BASH_PATH variable, then bash on PATH unless it is in System32 or WindowsApps, then the Git for Windows install locations.
On Linux and macOS the plain "bash" is used.
"""
from __future__ import annotations

import os
import shutil

GIT_BASH_CANDIDATES = (
    r"C:\Program Files\Git\bin\bash.exe",
    r"C:\Program Files\Git\usr\bin\bash.exe",
)


class BashNotFound(RuntimeError):
    """No usable bash on this machine (Windows without Git for Windows)."""


def is_wsl_or_store_bash(path: str) -> bool:
    """True for the WSL launcher (System32) and the Store alias (WindowsApps)."""
    low = path.replace("/", "\\").lower()
    return "\\windows\\system32\\" in low or "\\windowsapps\\" in low


def find_windows_bash(env_path: str, which_bash: str | None, which_git: str | None) -> str:
    """Pure choice on Windows: the arguments are the env value, shutil.which("bash") and shutil.which("git")."""
    env_path = (env_path or "").strip()
    if env_path and os.path.isfile(env_path):
        return env_path
    if which_bash and not is_wsl_or_store_bash(which_bash):
        return which_bash
    candidates = list(GIT_BASH_CANDIDATES)
    if which_git:
        # git.exe sits in <Git>\cmd or <Git>\mingw64\bin; <Git>\bin\bash.exe is next to it
        candidates.append(os.path.normpath(os.path.join(os.path.dirname(which_git), os.pardir, "bin", "bash.exe")))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return os.path.normpath(candidate)
    raise BashNotFound("bash not found: install Git for Windows (https://git-scm.com) or set CLAUDE_CODE_GIT_BASH_PATH "
                       "to its bin\\bash.exe; the WSL bash in System32 cannot run the scripts")


def find_bash() -> str:
    """The bash command for subprocess: "bash" off Windows, an absolute path to Git Bash on Windows."""
    if os.name != "nt":
        return "bash"
    return find_windows_bash(os.environ.get("CLAUDE_CODE_GIT_BASH_PATH", ""), shutil.which("bash"), shutil.which("git"))

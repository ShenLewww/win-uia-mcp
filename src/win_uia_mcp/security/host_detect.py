"""Zero-config parent process tree inspection to auto-detect the driving AI Harness."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import re
from dataclasses import dataclass

import win32gui
import win32process

TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

# System root processes where ancestor walking should stop
_SYSTEM_ROOTS = {
    "explorer.exe",
    "services.exe",
    "svchost.exe",
    "wininit.exe",
    "smss.exe",
    "csrss.exe",
    "winlogon.exe",
    "system",
    "registry",
    "idle",
}

# Intermediate CLI/runtime wrappers that sit between a GUI Harness and win-uia-mcp
_WRAPPER_PROCS = {
    "python.exe",
    "pythonw.exe",
    "py.exe",
    "uv.exe",
    "uvx.exe",
    "node.exe",
    "pnpm.exe",
    "npm.exe",
    "npx.exe",
    "cmd.exe",
    "conhost.exe",
    "powershell.exe",
    "pwsh.exe",
    "bash.exe",
    "sh.exe",
    "wsl.exe",
    "openconsole.exe",
}


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


@dataclass
class DetectedHost:
    pid: int
    process_name: str
    slug: str
    label: str
    window_title: str = ""


def make_target_slug(name: str) -> str:
    stem = name.strip().lower()
    if stem.endswith(".exe"):
        stem = stem[:-4]
    slug = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", stem).strip("-")
    return slug or "custom-harness"


def _snapshot_process_table() -> dict[int, tuple[int, str]]:
    """Return {pid: (ppid, exe_basename)} via Win32 CreateToolhelp32Snapshot."""
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return {}
    table: dict[int, tuple[int, str]] = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                table[int(entry.th32ProcessID)] = (
                    int(entry.th32ParentProcessID),
                    str(entry.szExeFile),
                )
                if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snap)
    return table


def _visible_window_titles_by_pid() -> dict[int, str]:
    titles: dict[int, str] = {}

    def _cb(hwnd: int, _extra: object) -> bool:
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if not title:
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid and pid not in titles:
                titles[pid] = title
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception:
        pass
    return titles


def detect_parent_host(
    start_pid: int | None = None,
    max_hops: int = 8,
    process_table: dict[int, tuple[int, str]] | None = None,
    visible_titles: dict[int, str] | None = None,
) -> DetectedHost | None:
    """Walk the ancestor process chain and identify the driving GUI Harness process."""
    table = process_table if process_table is not None else _snapshot_process_table()
    if not table:
        return None
    titles = visible_titles if visible_titles is not None else _visible_window_titles_by_pid()

    pid = start_pid if start_pid is not None else os.getpid()
    visited: set[int] = {pid}
    ancestors: list[tuple[int, str]] = []

    cur = pid
    for _ in range(max_hops):
        info = table.get(cur)
        if info is None:
            break
        ppid, _exe = info
        if not ppid or ppid in visited:
            break
        visited.add(ppid)
        p_info = table.get(ppid)
        if p_info is None:
            break
        p_name = p_info[1]
        if p_name.lower() in _SYSTEM_ROOTS:
            break
        ancestors.append((ppid, p_name))
        cur = ppid

    if not ancestors:
        return None

    # Priority 1: outermost non-wrapper ancestor that owns a visible GUI window
    gui_candidates = [
        (apid, aname)
        for apid, aname in ancestors
        if aname.lower() not in _WRAPPER_PROCS and apid in titles
    ]
    if gui_candidates:
        chosen_pid, chosen_name = gui_candidates[-1]
    else:
        # Priority 2: outermost non-wrapper ancestor (handles background/headless helpers)
        non_wrappers = [
            (apid, aname)
            for apid, aname in ancestors
            if aname.lower() not in _WRAPPER_PROCS
            and "language_server" not in aname.lower()
        ]
        if not non_wrappers:
            return None
        chosen_pid, chosen_name = non_wrappers[-1]

    stem = chosen_name[:-4] if chosen_name.lower().endswith(".exe") else chosen_name
    return DetectedHost(
        pid=chosen_pid,
        process_name=chosen_name,
        slug=make_target_slug(chosen_name),
        label=stem,
        window_title=titles.get(chosen_pid, ""),
    )

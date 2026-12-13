"""Win32 window enumeration, resolution, and reliable foreground activation."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import difflib
import time
from dataclasses import dataclass
from pathlib import Path

import win32con
import win32gui
import win32process

from win_uia_mcp.security.guard import SecurityGuard

DWMWA_CLOAKED = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GA_ROOT = 2


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    process_name: str
    pid: int
    is_foreground: bool
    rect: tuple[int, int, int, int]
    is_minimized: bool
    blocked: bool = False
    blocked_reason: str = ""


def _is_window_cloaked(hwnd: int) -> bool:
    try:
        cloaked = wintypes.DWORD(0)
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_CLOAKED),
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def get_process_name_by_pid(pid: int) -> str:
    if not pid:
        return ""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf_len = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
            return Path(buf.value).name
    except Exception:
        pass
    finally:
        kernel32.CloseHandle(handle)
    return ""


def get_window_info(
    hwnd: int,
    security_guard: SecurityGuard | None = None,
    fg_hwnd: int | None = None,
) -> WindowInfo:
    if fg_hwnd is None:
        fg_hwnd = win32gui.GetForegroundWindow()
    title = win32gui.GetWindowText(hwnd) or ""
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
    except Exception:
        pid = 0
    process_name = get_process_name_by_pid(pid)
    try:
        rect = win32gui.GetWindowRect(hwnd)
    except Exception:
        rect = (0, 0, 0, 0)
    try:
        is_minimized = bool(win32gui.IsIconic(hwnd))
    except Exception:
        is_minimized = False

    blocked = False
    blocked_reason = ""
    if security_guard is not None:
        blocked, blocked_reason = security_guard.evaluate(
            title=title, process_name=process_name
        )

    return WindowInfo(
        hwnd=hwnd,
        title=title,
        process_name=process_name,
        pid=pid,
        is_foreground=(hwnd == fg_hwnd),
        rect=(rect[0], rect[1], rect[2], rect[3]),
        is_minimized=is_minimized,
        blocked=blocked,
        blocked_reason=blocked_reason,
    )


def get_root_window_at_point(
    x: int, y: int, security_guard: SecurityGuard | None = None
) -> WindowInfo | None:
    try:
        hwnd = win32gui.WindowFromPoint((int(x), int(y)))
        if not hwnd:
            return None
        root = ctypes.windll.user32.GetAncestor(wintypes.HWND(hwnd), GA_ROOT)
        target = int(root) if root else int(hwnd)
        if not win32gui.IsWindow(target):
            return None
        return get_window_info(target, security_guard=security_guard)
    except Exception:
        return None


def list_windows(
    only_visible: bool = True,
    security_guard: SecurityGuard | None = None,
) -> list[WindowInfo]:
    fg_hwnd = win32gui.GetForegroundWindow()
    results: list[WindowInfo] = []

    def _callback(hwnd: int, _extra: object) -> bool:
        if only_visible:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            if _is_window_cloaked(hwnd):
                return True

        title = win32gui.GetWindowText(hwnd) or ""
        if only_visible and not title.strip():
            return True

        try:
            l, t, r, b = win32gui.GetWindowRect(hwnd)
        except Exception:
            return True

        if only_visible and not win32gui.IsIconic(hwnd):
            if (r - l) <= 1 or (b - t) <= 1:
                return True

        info = get_window_info(hwnd, security_guard=security_guard, fg_hwnd=fg_hwnd)
        results.append(info)
        return True

    win32gui.EnumWindows(_callback, None)
    # Put foreground window first, then preserve Z-order
    results.sort(key=lambda w: (not w.is_foreground,))
    return results


def format_window_list(windows: list[WindowInfo]) -> str:
    if not windows:
        return "未检测到符合条件的窗口。"
    lines = [f"Windows ({len(windows)}):"]
    for w in windows:
        l, t, r, b = w.rect
        flags = []
        if w.is_foreground:
            flags.append("FG")
        if w.is_minimized:
            flags.append("MIN")
        if w.blocked:
            flags.append("BLOCKED")
        flag_str = f" [{','.join(flags)}]" if flags else ""
        # Redact sensitive window titles so LLM never sees private banking/password titles
        display_title = "[SENSITIVE_REDACTED]" if w.blocked else w.title.replace("\n", " ")[:80]
        proc = w.process_name or "unknown"
        lines.append(
            f"- hwnd={w.hwnd} | {proc} | \"{display_title}\" | rect=({l},{t},{r},{b}){flag_str}"
        )
    return "\n".join(lines)


def _parse_hwnd(hwnd_or_title: str | int) -> int | None:
    if isinstance(hwnd_or_title, int):
        return hwnd_or_title
    s = str(hwnd_or_title).strip()
    if s.isdigit():
        return int(s)
    if s.lower().startswith("0x"):
        try:
            return int(s, 16)
        except ValueError:
            return None
    return None


def resolve_window(
    hwnd_or_title: str | int | None,
    security_guard: SecurityGuard | None = None,
) -> WindowInfo:
    """Resolve a target window by hwnd, title substring, or foreground (None), enforcing security."""
    if hwnd_or_title is None or str(hwnd_or_title).strip() == "":
        fg = win32gui.GetForegroundWindow()
        if not fg or not win32gui.IsWindow(fg):
            raise ValueError("当前没有有效的前台窗口，请先调用 win_list_windows 指定目标窗口。")
        info = get_window_info(fg, security_guard=security_guard)
        if security_guard is not None:
            security_guard.check_or_raise(info.title, info.process_name)
        return info

    parsed_hwnd = _parse_hwnd(hwnd_or_title)
    if parsed_hwnd is not None:
        if not win32gui.IsWindow(parsed_hwnd):
            raise ValueError(f"窗口句柄 hwnd={parsed_hwnd} 不存在或已关闭。")
        info = get_window_info(parsed_hwnd, security_guard=security_guard)
        if security_guard is not None:
            security_guard.check_or_raise(info.title, info.process_name)
        return info

    query = str(hwnd_or_title).strip().lower()
    windows = list_windows(only_visible=True, security_guard=security_guard)

    # Match priority: exact title -> title substring -> process name
    exact = [w for w in windows if w.title.strip().lower() == query]
    candidates = exact or [w for w in windows if query in w.title.lower()]
    if not candidates:
        candidates = [
            w for w in windows if query in (w.process_name or "").lower()
        ]
    if not candidates:
        suggestions = _suggest_similar_windows(query, windows, limit=5)
        if suggestions:
            cand_lines = "\n".join(f"  - {s}" for s in suggestions)
            raise ValueError(
                f"未找到匹配 '{hwnd_or_title}' 的可见窗口。相近候选窗口：\n{cand_lines}"
            )
        raise ValueError(f"未找到匹配 '{hwnd_or_title}' 的可见窗口，请先调用 win_list_windows 查看当前窗口列表。")

    target = candidates[0]
    if security_guard is not None:
        security_guard.check_or_raise(target.title, target.process_name)
    return target


def _suggest_similar_windows(
    query: str, windows: list[WindowInfo], limit: int = 5
) -> list[str]:
    """Rank visible windows by fuzzy similarity on title/process for AI self-correction."""
    if not windows:
        return []
    q = query.strip().lower()
    q_tokens = [tok for tok in q.replace("-", " ").replace("_", " ").split() if tok]
    scored: list[tuple[float, WindowInfo]] = []
    for w in windows:
        proc = (w.process_name or "").lower()
        proc_stem = proc[:-4] if proc.endswith(".exe") else proc
        # Never leak blocked window titles in suggestions
        title_for_match = "" if w.blocked else (w.title or "").lower()

        s_proc = difflib.SequenceMatcher(None, q, proc_stem).ratio() if proc_stem else 0.0
        s_title = difflib.SequenceMatcher(None, q, title_for_match).ratio() if title_for_match else 0.0
        token_bonus = 0.0
        if q_tokens:
            hay = f"{proc_stem} {title_for_match}"
            hits = sum(1 for tok in q_tokens if tok in hay)
            token_bonus = 0.35 * (hits / len(q_tokens))
        score = max(s_proc, s_title) + token_bonus
        scored.append((score, w))

    scored.sort(key=lambda item: (-item[0], not item[1].is_foreground))
    # Prefer genuinely similar entries; fall back to top visible windows if all scores are low
    top = [w for score, w in scored if score >= 0.25][:limit]
    if not top:
        top = [w for _score, w in scored if not w.blocked][: min(3, limit)]
    out: list[str] = []
    for w in top:
        disp_title = "[SENSITIVE_REDACTED]" if w.blocked else w.title.replace("\n", " ")[:60]
        flag = " [BLOCKED]" if w.blocked else ""
        out.append(f'hwnd={w.hwnd} | {w.process_name or "unknown"} | "{disp_title}"{flag}')
    return out


def focus_window(
    hwnd_or_title: str | int,
    security_guard: SecurityGuard | None = None,
) -> WindowInfo:
    """Restore (if minimized) and reliably bring target window to foreground."""
    info = resolve_window(hwnd_or_title, security_guard=security_guard)
    hwnd = info.hwnd
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        time.sleep(0.05)

    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass

    if win32gui.GetForegroundWindow() != hwnd:
        # Windows foreground-lock workaround: attach input queue briefly
        fg_hwnd = win32gui.GetForegroundWindow()
        fg_tid = win32process.GetWindowThreadProcessId(fg_hwnd)[0] if fg_hwnd else 0
        target_tid = win32process.GetWindowThreadProcessId(hwnd)[0]
        cur_tid = kernel32.GetCurrentThreadId()

        attached_fg = False
        attached_target = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if target_tid and target_tid != cur_tid:
                attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
            win32gui.BringWindowToTop(hwnd)
            win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        finally:
            if attached_target:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)

    time.sleep(0.05)
    return get_window_info(hwnd, security_guard=security_guard)

"""Win32 + UIA action executor with clipboard protection and 0-Token frame diff."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import time
from typing import Any

import win32api
import win32clipboard
import win32con
import win32gui

from win_uia_mcp.config import ConfigManager
from win_uia_mcp.perception.capture import capture_window
from win_uia_mcp.perception.frame_diff import FrameDiffResult, compute_frame_diff
from win_uia_mcp.perception.windows import (
    WindowInfo,
    focus_window,
    get_root_window_at_point,
    get_window_info,
    resolve_window,
)
from win_uia_mcp.security.guard import SecurityBlockedError, SecurityGuard
from win_uia_mcp.security.killswitch import KillSwitchManager
from win_uia_mcp.state import OcrElementNode, SnapshotStore, UIElementNode

logger = logging.getLogger(__name__)

_VK_TABLE: dict[str, int] = {
    "ctrl": win32con.VK_CONTROL,
    "control": win32con.VK_CONTROL,
    "alt": win32con.VK_MENU,
    "menu": win32con.VK_MENU,
    "shift": win32con.VK_SHIFT,
    "win": win32con.VK_LWIN,
    "lwin": win32con.VK_LWIN,
    "rwin": win32con.VK_RWIN,
    "enter": win32con.VK_RETURN,
    "return": win32con.VK_RETURN,
    "tab": win32con.VK_TAB,
    "esc": win32con.VK_ESCAPE,
    "escape": win32con.VK_ESCAPE,
    "space": win32con.VK_SPACE,
    "backspace": win32con.VK_BACK,
    "bs": win32con.VK_BACK,
    "delete": win32con.VK_DELETE,
    "del": win32con.VK_DELETE,
    "insert": win32con.VK_INSERT,
    "ins": win32con.VK_INSERT,
    "home": win32con.VK_HOME,
    "end": win32con.VK_END,
    "pageup": win32con.VK_PRIOR,
    "pgup": win32con.VK_PRIOR,
    "pagedown": win32con.VK_NEXT,
    "pgdn": win32con.VK_NEXT,
    "up": win32con.VK_UP,
    "down": win32con.VK_DOWN,
    "left": win32con.VK_LEFT,
    "right": win32con.VK_RIGHT,
    "capslock": win32con.VK_CAPITAL,
    "printscreen": win32con.VK_SNAPSHOT,
    "f1": win32con.VK_F1,
    "f2": win32con.VK_F2,
    "f3": win32con.VK_F3,
    "f4": win32con.VK_F4,
    "f5": win32con.VK_F5,
    "f6": win32con.VK_F6,
    "f7": win32con.VK_F7,
    "f8": win32con.VK_F8,
    "f9": win32con.VK_F9,
    "f10": win32con.VK_F10,
    "f11": win32con.VK_F11,
    "f12": win32con.VK_F12,
}

_MODIFIER_VKS = {
    win32con.VK_CONTROL,
    win32con.VK_MENU,
    win32con.VK_SHIFT,
    win32con.VK_LWIN,
    win32con.VK_RWIN,
}

# Safe Windows Shell global shortcuts that target the OS shell rather than the active app.
# Allowed even when a protected Harness window currently holds foreground focus.
_SAFE_SYSTEM_HOTKEYS: frozenset[frozenset[int]] = frozenset(
    {
        frozenset({win32con.VK_LWIN, ord("R")}),  # Run dialog
        frozenset({win32con.VK_LWIN, ord("D")}),  # Show desktop
        frozenset({win32con.VK_LWIN, ord("E")}),  # File Explorer
        frozenset({win32con.VK_LWIN, ord("M")}),  # Minimize all
        frozenset({win32con.VK_LWIN, win32con.VK_SHIFT, ord("M")}),  # Restore minimized
        frozenset({win32con.VK_LWIN, ord("I")}),  # Windows Settings
        frozenset({win32con.VK_LWIN, ord("S")}),  # Windows Search
        frozenset({win32con.VK_LWIN, win32con.VK_TAB}),  # Task View
        frozenset({win32con.VK_MENU, win32con.VK_TAB}),  # Alt+Tab window switch
    }
)


def is_safe_system_hotkey(vks: list[int]) -> bool:
    """Return True if the normalized key combination targets Windows Shell safely."""
    norm = frozenset(win32con.VK_LWIN if vk == win32con.VK_RWIN else vk for vk in vks)
    return norm in _SAFE_SYSTEM_HOTKEYS


def _key_to_vk(key: str) -> int:
    k = key.strip().lower()
    if k in _VK_TABLE:
        return _VK_TABLE[k]
    if len(k) == 1:
        if "a" <= k <= "z" or "0" <= k <= "9":
            return ord(k.upper())
        res = ctypes.windll.user32.VkKeyScanW(ord(k))
        if res != -1:
            return res & 0xFF
    raise ValueError(f"不支持的按键名称: '{key}'")


def _parse_keys(keys: str | list[str]) -> list[int]:
    if isinstance(keys, str):
        parts = [p.strip() for p in keys.replace("-", "+").split("+") if p.strip()]
    else:
        parts = [str(p).strip() for p in keys if str(p).strip()]
    if not parts:
        raise ValueError("快捷键列表不能为空。")
    return [_key_to_vk(p) for p in parts]


def _send_vk_combo(vks: list[int]) -> None:
    modifiers = [vk for vk in vks if vk in _MODIFIER_VKS]
    regular = [vk for vk in vks if vk not in _MODIFIER_VKS]
    ordered = modifiers + regular

    for vk in ordered:
        win32api.keybd_event(vk, 0, 0, 0)
        time.sleep(0.01)
    time.sleep(0.02)
    for vk in reversed(ordered):
        win32api.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP, 0)
        time.sleep(0.01)


def _post_message_click(hwnd: int, x: int, y: int, ct: str) -> str:
    child_hwnd = win32gui.WindowFromPoint((int(x), int(y)))
    target = child_hwnd if (child_hwnd and win32gui.IsWindow(child_hwnd)) else hwnd
    cx, cy = win32gui.ScreenToClient(target, (int(x), int(y)))
    lparam = win32api.MAKELONG(cx, cy)
    if ct == "left":
        win32gui.PostMessage(target, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lparam)
        time.sleep(0.02)
        win32gui.PostMessage(target, win32con.WM_LBUTTONUP, 0, lparam)
        return "post_message"
    if ct == "double":
        for _ in range(2):
            win32gui.PostMessage(target, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lparam)
            time.sleep(0.02)
            win32gui.PostMessage(target, win32con.WM_LBUTTONUP, 0, lparam)
            time.sleep(0.04)
        return "post_message_double"
    if ct == "right":
        win32gui.PostMessage(target, win32con.WM_RBUTTONDOWN, win32con.MK_RBUTTON, lparam)
        time.sleep(0.02)
        win32gui.PostMessage(target, win32con.WM_RBUTTONUP, 0, lparam)
        return "post_message_right"
    raise ValueError(f"PostMessage 不支持的 click_type='{ct}'")


def _mouse_click_at(
    x: int, y: int, click_type: str = "left", target_hwnd: int | None = None
) -> str:
    ct = (click_type or "left").strip().lower()
    if ct not in {"left", "double", "right", "middle"}:
        raise ValueError(
            f"不支持的 click_type='{click_type}'，可选: left | double | right | middle"
        )
    try:
        win32api.SetCursorPos((int(x), int(y)))
    except Exception:
        if target_hwnd and win32gui.IsWindow(target_hwnd):
            return _post_message_click(target_hwnd, x, y, ct)
        raise

    time.sleep(0.02)
    if ct == "left":
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.02)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    elif ct == "double":
        for _ in range(2):
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            time.sleep(0.02)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            time.sleep(0.04)
    elif ct == "right":
        win32api.mouse_event(win32con.MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
        time.sleep(0.02)
        win32api.mouse_event(win32con.MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
    elif ct == "middle":
        win32api.mouse_event(win32con.MOUSEEVENTF_MIDDLEDOWN, 0, 0, 0, 0)
        time.sleep(0.02)
        win32api.mouse_event(win32con.MOUSEEVENTF_MIDDLEUP, 0, 0, 0, 0)
    return ct


def _open_clipboard_retry(retries: int = 5, delay: float = 0.02) -> bool:
    for _ in range(retries):
        try:
            win32clipboard.OpenClipboard()
            return True
        except Exception:
            time.sleep(delay)
    return False


def _clipboard_get_text() -> tuple[bool, str | None]:
    if not _open_clipboard_retry():
        return (False, None)
    try:
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            data = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
            return (True, str(data))
        return (False, None)
    except Exception:
        return (False, None)
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass


def _clipboard_set_text(text: str | None) -> bool:
    if not _open_clipboard_retry():
        return False
    try:
        win32clipboard.EmptyClipboard()
        if text is not None:
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
        return True
    except Exception:
        return False
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass


_ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32
INPUT_KEYBOARD = 1
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_KEYUP = 0x0002


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


def _send_unicode_text(text: str) -> None:
    """Inject arbitrary Unicode (CJK/ASCII) directly via Win32 SendInput KEYEVENTF_UNICODE."""
    if not text:
        return
    user32 = ctypes.windll.user32
    events: list[_INPUT] = []
    # Encode as UTF-16LE code units so surrogate pairs work too
    utf16 = text.encode("utf-16-le")
    for i in range(0, len(utf16), 2):
        code_unit = int.from_bytes(utf16[i : i + 2], "little")
        if code_unit == 0x000A:  # '\n' -> Enter
            down = _INPUT(type=INPUT_KEYBOARD)
            down.union.ki = _KEYBDINPUT(wVk=win32con.VK_RETURN, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
            up = _INPUT(type=INPUT_KEYBOARD)
            up.union.ki = _KEYBDINPUT(wVk=win32con.VK_RETURN, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
            events.extend([down, up])
        elif code_unit == 0x000D:  # skip '\r'
            continue
        else:
            down = _INPUT(type=INPUT_KEYBOARD)
            down.union.ki = _KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
            up = _INPUT(type=INPUT_KEYBOARD)
            up.union.ki = _KEYBDINPUT(
                wVk=0,
                wScan=code_unit,
                dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                time=0,
                dwExtraInfo=0,
            )
            events.extend([down, up])

    if not events:
        return
    arr = (_INPUT * len(events))(*events)
    sent = user32.SendInput(len(events), ctypes.byref(arr), ctypes.sizeof(_INPUT))
    if sent != len(events):
        raise RuntimeError(f"SendInput 仅发送 {sent}/{len(events)} 个键盘事件。")
    time.sleep(0.03)


def _paste_text_preserving_clipboard(text: str) -> tuple[str, bool | None]:
    """Paste via clipboard with restore, falling back to KEYEVENTF_UNICODE if clipboard is locked.

    Returns `(method, clipboard_restored)` where `clipboard_restored` is `bool` when clipboard
    was used and `None` when clipboard was never modified.
    """
    had_text, previous = _clipboard_get_text()
    if _clipboard_set_text(text):
        restored = False
        try:
            time.sleep(0.02)
            _send_vk_combo([win32con.VK_CONTROL, ord("V")])
            time.sleep(0.06)
        finally:
            restored = _clipboard_set_text(previous if had_text else None)
            if not restored:
                time.sleep(0.04)
                restored = _clipboard_set_text(previous if had_text else None)
        return ("clipboard", restored)

    logger.info("Clipboard unavailable; falling back to Win32 KEYEVENTF_UNICODE input.")
    _send_unicode_text(text)
    return ("unicode_input", None)


def _try_uia_invoke(node: UIElementNode) -> str | None:
    """Attempt native UIA Pattern activation before falling back to mouse simulation."""
    ctrl = node.control
    if ctrl is None:
        return None
    try:
        if node.control_type in {"CheckBox"}:
            tog = ctrl.GetTogglePattern()
            if tog is not None:
                tog.Toggle()
                return "toggle"
        if node.control_type in {"RadioButton", "TabItem"}:
            sel = ctrl.GetSelectionItemPattern()
            if sel is not None:
                sel.Select()
                return "select"
        inv = ctrl.GetInvokePattern()
        if inv is not None:
            inv.Invoke()
            return "invoke"
    except Exception as exc:
        logger.debug("UIA pattern fallback to mouse click for %s: %s", node.ref_id, exc)
    return None


def _try_uia_set_value(node: UIElementNode, text: str, append: bool = False) -> bool:
    ctrl = node.control
    if ctrl is None:
        return False
    try:
        pat = ctrl.GetValuePattern()
        if pat is None or getattr(pat, "IsReadOnly", False):
            return False
        target = (str(pat.Value or "") + text) if append else text
        pat.SetValue(target)
        # Verify value actually stuck (some RichEdit controls silently ignore SetValue)
        if pat.Value == target:
            return True
    except Exception as exc:
        logger.debug("ValuePattern.SetValue fallback for %s: %s", node.ref_id, exc)
    return False


class ActionExecutor:
    """Executes guarded desktop actions inside the COMWorker thread."""

    def __init__(
        self,
        config_manager: ConfigManager,
        security_guard: SecurityGuard,
        killswitch: KillSwitchManager,
        store: SnapshotStore,
    ) -> None:
        self._config_manager = config_manager
        self._guard = security_guard
        self._killswitch = killswitch
        self._store = store

    def _resolve_active_window(self) -> WindowInfo:
        try:
            return resolve_window(None, security_guard=self._guard)
        except ValueError:
            last_hwnd = self._store.last_hwnd
            if last_hwnd and win32gui.IsWindow(last_hwnd):
                return resolve_window(last_hwnd, security_guard=self._guard)
            raise

    def _safe_capture(self, hwnd: int | None):
        if not hwnd:
            return None
        try:
            return capture_window(hwnd).image
        except Exception:
            return None

    def _finish_diff(
        self, hwnd: int | None, before_img: Any, verify_diff: bool
    ) -> FrameDiffResult | None:
        cfg = self._config_manager.get().frame_diff
        if not verify_diff or not cfg.enabled or before_img is None or not hwnd:
            return None
        if cfg.post_action_delay_ms > 0:
            time.sleep(cfg.post_action_delay_ms / 1000.0)
        if not win32gui.IsWindow(hwnd) or win32gui.IsIconic(hwnd):
            return FrameDiffResult(screen_changed=True, diff_pct=100.0, elapsed_ms=0.0)
        after_img = self._safe_capture(hwnd)
        if after_img is None:
            return None
        return compute_frame_diff(before_img, after_img, cfg)

    def click(
        self,
        element_id: str | None = None,
        x: int | None = None,
        y: int | None = None,
        click_type: str = "left",
        verify_diff: bool = True,
    ) -> tuple[str, WindowInfo | None]:
        self._killswitch.check_or_raise()
        cfg = self._config_manager.get()

        target_win: WindowInfo | None = None
        uia_node: UIElementNode | None = None
        ocr_node: OcrElementNode | None = None
        cx: int
        cy: int
        label: str

        if element_id is not None and str(element_id).strip() != "":
            kind, node = self._store.resolve(
                str(element_id), ttl_sec=cfg.uia.snapshot_ttl_sec
            )
            if kind == "uia":
                assert isinstance(node, UIElementNode)
                uia_node = node
                cx, cy = node.center
                label = f'{node.ref_id} {node.control_type} "{node.name}" ({cx},{cy})'
            else:
                assert isinstance(node, OcrElementNode)
                ocr_node = node
                cx, cy = node.center
                label = f'{node.ref_id} OCR "{node.text}" ({cx},{cy})'

            if win32gui.IsWindow(node.hwnd):
                target_win = get_window_info(node.hwnd, security_guard=self._guard)
                self._guard.check_or_raise(target_win.title, target_win.process_name)
        elif x is not None and y is not None:
            cx, cy = int(x), int(y)
            label = f"({cx},{cy})"
            target_win = get_root_window_at_point(cx, cy, security_guard=self._guard)
            if target_win is not None:
                self._guard.check_or_raise(target_win.title, target_win.process_name)
        else:
            raise ValueError("win_click 需要提供 element_id（如 '#12' / '#ocr1'）或坐标 (x, y)。")

        hwnd = target_win.hwnd if target_win else None
        before_img = self._safe_capture(hwnd) if verify_diff else None

        method = click_type.lower()
        ct = click_type.strip().lower()
        invoked_pattern: str | None = None
        if uia_node is not None and ct == "left":
            invoked_pattern = _try_uia_invoke(uia_node)

        if invoked_pattern is not None:
            method = invoked_pattern
        else:
            if target_win is not None and not target_win.is_foreground:
                try:
                    focus_window(target_win.hwnd, security_guard=self._guard)
                    # Refresh before frame after focusing if window was occluded
                    if verify_diff and before_img is None:
                        before_img = self._safe_capture(hwnd)
                except Exception:
                    pass
            method = _mouse_click_at(cx, cy, click_type=ct, target_hwnd=hwnd)

        diff = self._finish_diff(hwnd, before_img, verify_diff)
        diff_str = f" {diff.format_suffix()}" if diff is not None else ""
        return (f"clicked {label} [method={method}]{diff_str}", target_win)

    def type_text(
        self,
        element_id: str | None = None,
        text: str = "",
        clear_first: bool = False,
        press_enter: bool = False,
        verify_diff: bool = True,
    ) -> tuple[str, WindowInfo | None]:
        self._killswitch.check_or_raise()
        cfg = self._config_manager.get()

        uia_node: UIElementNode | None = None
        ocr_node: OcrElementNode | None = None
        target_win: WindowInfo | None = None
        target_label = "focused"

        if element_id is not None and str(element_id).strip() != "":
            kind, node = self._store.resolve(
                str(element_id), ttl_sec=cfg.uia.snapshot_ttl_sec
            )
            if kind == "uia":
                assert isinstance(node, UIElementNode)
                uia_node = node
                target_label = node.ref_id
            else:
                assert isinstance(node, OcrElementNode)
                ocr_node = node
                target_label = node.ref_id
            if win32gui.IsWindow(node.hwnd):
                target_win = get_window_info(node.hwnd, security_guard=self._guard)
                self._guard.check_or_raise(target_win.title, target_win.process_name)
        else:
            target_win = self._resolve_active_window()

        hwnd = target_win.hwnd if target_win else None
        if target_win is not None and not target_win.is_foreground:
            focus_window(target_win.hwnd, security_guard=self._guard)

        before_img = self._safe_capture(hwnd) if verify_diff else None

        # Focus target element if specified
        if uia_node is not None:
            focused = False
            if uia_node.control is not None:
                try:
                    uia_node.control.SetFocus()
                    focused = True
                except Exception:
                    focused = False
            if not focused:
                _mouse_click_at(uia_node.center[0], uia_node.center[1], "left", target_hwnd=hwnd)
            time.sleep(0.03)
        elif ocr_node is not None:
            _mouse_click_at(ocr_node.center[0], ocr_node.center[1], "left", target_hwnd=hwnd)
            time.sleep(0.03)

        method = "clipboard"
        clipboard_restored: bool | None = None
        used_value_pattern = False
        if (
            uia_node is not None
            and clear_first
            and "\n" not in text
            and "\r" not in text
        ):
            used_value_pattern = _try_uia_set_value(uia_node, text)
            if used_value_pattern:
                method = "value_pattern"

        if not used_value_pattern:
            if clear_first:
                _send_vk_combo([win32con.VK_CONTROL, ord("A")])
                time.sleep(0.02)
                _send_vk_combo([win32con.VK_BACK])
                time.sleep(0.02)
            if text:
                try:
                    method, clipboard_restored = _paste_text_preserving_clipboard(text)
                except Exception:
                    if uia_node is not None and _try_uia_set_value(
                        uia_node, text, append=(not clear_first)
                    ):
                        method = "value_pattern_append"
                        clipboard_restored = None
                    else:
                        raise

        if press_enter:
            time.sleep(0.02)
            _send_vk_combo([win32con.VK_RETURN])

        diff = self._finish_diff(hwnd, before_img, verify_diff)
        diff_str = f" {diff.format_suffix()}" if diff is not None else ""
        enter_tag = "+Enter" if press_enter else ""
        cb_tag = (
            f" clipboard_restored={str(clipboard_restored).lower()}"
            if clipboard_restored is not None
            else ""
        )
        return (
            f"typed {len(text)} chars into {target_label}{enter_tag} [method={method}]{cb_tag}{diff_str}",
            target_win,
        )

    def hotkey(
        self, keys: str | list[str], verify_diff: bool = True
    ) -> tuple[str, WindowInfo | None]:
        self._killswitch.check_or_raise()
        vks = _parse_keys(keys)
        key_desc = keys if isinstance(keys, str) else "+".join(keys)

        if is_safe_system_hotkey(vks):
            target_win: WindowInfo | None = None
            before_img = None
            try:
                target_win = self._resolve_active_window()
                before_img = self._safe_capture(target_win.hwnd) if verify_diff else None
            except (SecurityBlockedError, ValueError):
                # Foreground is a protected window or desktop; allow OS shell shortcut
                # without ever capturing/reading pixels from the protected window.
                target_win = None
                before_img = None

            _send_vk_combo(vks)

            diff = (
                self._finish_diff(target_win.hwnd, before_img, verify_diff)
                if target_win is not None
                else None
            )
            diff_str = f" {diff.format_suffix()}" if diff is not None else ""
            sys_tag = " [system_hotkey]" if target_win is None else ""
            return (f"hotkey [{key_desc}]{sys_tag}{diff_str}", target_win)

        try:
            target_win = self._resolve_active_window()
        except SecurityBlockedError as exc:
            raise SecurityBlockedError(
                f"{exc} 可先调用 win_focus_window 切换焦点到其他非受保护窗口后再发送快捷键。"
            ) from exc

        before_img = self._safe_capture(target_win.hwnd) if verify_diff else None

        _send_vk_combo(vks)

        diff = self._finish_diff(target_win.hwnd, before_img, verify_diff)
        diff_str = f" {diff.format_suffix()}" if diff is not None else ""
        return (f"hotkey [{key_desc}]{diff_str}", target_win)

    def scroll(
        self,
        direction: str = "down",
        amount: int = 3,
        element_id: str | None = None,
    ) -> tuple[str, WindowInfo | None]:
        self._killswitch.check_or_raise()
        cfg = self._config_manager.get()
        d = (direction or "down").strip().lower()
        steps = max(1, min(int(amount), 50))
        target_win: WindowInfo | None = None

        if element_id is not None and str(element_id).strip() != "":
            _, node = self._store.resolve(
                str(element_id), ttl_sec=cfg.uia.snapshot_ttl_sec
            )
            if win32gui.IsWindow(node.hwnd):
                target_win = get_window_info(node.hwnd, security_guard=self._guard)
                self._guard.check_or_raise(target_win.title, target_win.process_name)
                if not target_win.is_foreground:
                    focus_window(target_win.hwnd, security_guard=self._guard)
            win32api.SetCursorPos((int(node.center[0]), int(node.center[1])))
            time.sleep(0.02)
        else:
            target_win = self._resolve_active_window()

        delta = 120 * steps
        if d == "up":
            win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, delta, 0)
        elif d == "down":
            win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, -delta, 0)
        elif d == "right":
            win32api.mouse_event(win32con.MOUSEEVENTF_HWHEEL, 0, 0, delta, 0)
        elif d == "left":
            win32api.mouse_event(win32con.MOUSEEVENTF_HWHEEL, 0, 0, -delta, 0)
        else:
            raise ValueError(
                f"不支持的滚动方向 '{direction}'，可选: up | down | left | right"
            )

        target_desc = f" on {element_id}" if element_id else ""
        return (f"scrolled {d} x{steps}{target_desc}", target_win)

    def run_batch(
        self,
        actions: list[dict[str, Any]],
        verify_diff: bool = True,
        step_delay_ms: int = 60,
    ) -> tuple[str, WindowInfo | None]:
        """Execute a sequence of guarded actions in a single COMWorker call with end-to-end frame diff."""
        self._killswitch.check_or_raise()
        if not actions:
            raise ValueError("win_batch 的 actions 列表不能为空。")
        if len(actions) > 30:
            raise ValueError("单次 win_batch 最多允许 30 步动作。")

        delay_sec = max(0, min(int(step_delay_ms), 2000)) / 1000.0

        # Best-effort capture before batch on current active/last window
        initial_win: WindowInfo | None = None
        try:
            initial_win = self._resolve_active_window()
        except Exception:
            initial_win = None

        # If first action focuses a different window, capture after focus so diff targets that window
        first_op = str(actions[0].get("op", "")).strip().lower()
        before_hwnd = initial_win.hwnd if (initial_win and first_op != "focus") else None
        before_img = self._safe_capture(before_hwnd) if (verify_diff and before_hwnd) else None

        step_logs: list[str] = []
        last_win: WindowInfo | None = initial_win

        for idx, step in enumerate(actions, start=1):
            self._killswitch.check_or_raise()
            if not isinstance(step, dict):
                raise ValueError(f"第 {idx} 步动作必须是对象 dict。")
            op = str(step.get("op", "")).strip().lower()

            if op == "focus":
                win = focus_window(
                    step.get("hwnd_or_title", ""), security_guard=self._guard
                )
                last_win = win
                self._store.set_last_hwnd(win.hwnd)
                if verify_diff and before_img is None:
                    before_hwnd = win.hwnd
                    before_img = self._safe_capture(before_hwnd)
                step_logs.append(f"{idx}.focus({win.hwnd})")
            elif op == "click":
                msg, win = self.click(
                    element_id=step.get("element_id"),
                    x=step.get("x"),
                    y=step.get("y"),
                    click_type=str(step.get("click_type", "left")),
                    verify_diff=False,
                )
                if win is not None:
                    last_win = win
                    if verify_diff and before_img is None:
                        before_hwnd = win.hwnd
                step_logs.append(f"{idx}.{msg}")
            elif op == "type":
                msg, win = self.type_text(
                    element_id=step.get("element_id"),
                    text=str(step.get("text", "")),
                    clear_first=bool(step.get("clear_first", False)),
                    press_enter=bool(step.get("press_enter", False)),
                    verify_diff=False,
                )
                if win is not None:
                    last_win = win
                step_logs.append(f"{idx}.{msg}")
            elif op == "hotkey":
                msg, win = self.hotkey(keys=step.get("keys", ""), verify_diff=False)
                if win is not None:
                    last_win = win
                step_logs.append(f"{idx}.{msg}")
            elif op == "scroll":
                msg, win = self.scroll(
                    direction=str(step.get("direction", "down")),
                    amount=int(step.get("amount", 3)),
                    element_id=step.get("element_id"),
                )
                if win is not None:
                    last_win = win
                step_logs.append(f"{idx}.{msg}")
            elif op == "sleep":
                ms = max(0, min(int(step.get("ms", 100)), 3000))
                time.sleep(ms / 1000.0)
                step_logs.append(f"{idx}.sleep({ms}ms)")
            else:
                raise ValueError(
                    f"第 {idx} 步不支持的 op='{op}'，可选: focus | click | type | hotkey | scroll | sleep"
                )

            if delay_sec > 0 and idx < len(actions) and op != "sleep":
                time.sleep(delay_sec)

        diff_hwnd = last_win.hwnd if last_win else before_hwnd
        diff = self._finish_diff(diff_hwnd, before_img, verify_diff)
        diff_str = f" {diff.format_suffix()}" if diff is not None else ""
        summary = f"batch({len(actions)} steps) ok{diff_str}\n" + "\n".join(step_logs)
        return (summary, last_win)

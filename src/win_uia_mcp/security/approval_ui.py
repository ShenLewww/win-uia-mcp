"""Bottom-center slide-up topmost native Windows approval card (isolated subprocess).

Runs as a tiny standalone GUI subprocess (`python -m win_uia_mcp.security.approval_ui`)
so it never touches the MCP server's COMWorker thread or asyncio event loop.

Key ergonomic features:
- Zero focus steal (`WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST`) so the
  target desktop window never loses focus or caret position.
- Temporary system-wide Win32 `RegisterHotKey` listener active ONLY while the card
  is visible: press your chosen hotkey (e.g. Enter / Alt+Y / F8) from any fullscreen
  app without touching the mouse, and Windows swallows the keypress so it never leaks
  into the underlying window.
"""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes as wintypes
import json
import math
import os
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

CREATE_NO_WINDOW = 0x08000000
SPI_GETWORKAREA = 0x0030
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_MODIFIER_MAP: dict[str, tuple[int, str]] = {
    "alt": (MOD_ALT, "Alt"),
    "ctrl": (MOD_CONTROL, "Ctrl"),
    "control": (MOD_CONTROL, "Ctrl"),
    "shift": (MOD_SHIFT, "Shift"),
    "win": (MOD_WIN, "Win"),
    "meta": (MOD_WIN, "Win"),
}

_SPECIAL_VK_MAP: dict[str, tuple[int, str]] = {
    "enter": (0x0D, "Enter"),
    "return": (0x0D, "Enter"),
    "esc": (0x1B, "Esc"),
    "escape": (0x1B, "Esc"),
    "space": (0x20, "Space"),
    "tab": (0x09, "Tab"),
    "backspace": (0x08, "Backspace"),
    "ins": (0x2D, "Insert"),
    "insert": (0x2D, "Insert"),
    "del": (0x2E, "Delete"),
    "delete": (0x2E, "Delete"),
    "home": (0x24, "Home"),
    "end": (0x23, "End"),
    "pgup": (0x21, "PageUp"),
    "pageup": (0x21, "PageUp"),
    "pgdn": (0x22, "PageDown"),
    "pagedown": (0x22, "PageDown"),
    "up": (0x26, "Up"),
    "down": (0x28, "Down"),
    "left": (0x25, "Left"),
    "right": (0x27, "Right"),
    "f1": (0x70, "F1"),
    "f2": (0x71, "F2"),
    "f3": (0x72, "F3"),
    "f4": (0x73, "F4"),
    "f5": (0x74, "F5"),
    "f6": (0x75, "F6"),
    "f7": (0x76, "F7"),
    "f8": (0x77, "F8"),
    "f9": (0x78, "F9"),
    "f10": (0x79, "F10"),
    "f11": (0x7A, "F11"),
    "f12": (0x7B, "F12"),
    "`": (0xC0, "`"),
    "-": (0xBD, "-"),
    "=": (0xBB, "="),
    "[": (0xDB, "["),
    "]": (0xDD, "]"),
}


def parse_hotkey_spec(spec: str, fallback: str = "Enter") -> tuple[int, int, str]:
    """Parse a human hotkey string like 'Alt+Y', 'F8', 'Enter', '5', 'Esc'.

    Returns `(win32_modifiers, win32_vk, canonical_label)`.
    Raises ValueError if invalid when fallback is empty.
    """
    raw = str(spec or "").strip()
    if not raw:
        if fallback and fallback != spec:
            return parse_hotkey_spec(fallback, fallback="")
        raise ValueError("快捷键不能为空")

    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        if fallback and fallback != spec:
            return parse_hotkey_spec(fallback, fallback="")
        raise ValueError(f"无效快捷键：{spec}")

    mods = 0
    mod_labels: list[str] = []
    seen_mods: set[str] = set()
    key_token = parts[-1].lower()

    for tok in parts[:-1]:
        t = tok.lower()
        if t not in _MODIFIER_MAP:
            if fallback and fallback != spec:
                return parse_hotkey_spec(fallback, fallback="")
            raise ValueError(f"不支持的修饰键：{tok}")
        bit, canon = _MODIFIER_MAP[t]
        if canon not in seen_mods:
            mods |= bit
            mod_labels.append(canon)
            seen_mods.add(canon)

    vk = 0
    key_label = ""
    if key_token in _SPECIAL_VK_MAP:
        vk, key_label = _SPECIAL_VK_MAP[key_token]
    elif len(key_token) == 1 and "a" <= key_token <= "z":
        vk = ord(key_token.upper())
        key_label = key_token.upper()
    elif len(key_token) == 1 and "0" <= key_token <= "9":
        vk = ord(key_token)
        key_label = key_token
    else:
        if fallback and fallback != spec:
            return parse_hotkey_spec(fallback, fallback="")
        raise ValueError(f"不支持的按键：{parts[-1]}")

    canon = "+".join([*mod_labels, key_label]) if mod_labels else key_label
    return mods, vk, canon


def validate_hotkey_spec(spec: str) -> str:
    """Validate and return canonical hotkey string, raising ValueError if invalid."""
    _mods, _vk, canon = parse_hotkey_spec(spec, fallback="")
    return canon


def _synth_chime_wav(
    notes: list[dict[str, float]],
    sample_rate: int = 24000,
    volume: float = 0.24,
) -> bytes:
    """Synthesize silky, bouncy 'jelly / soft-bubble' UI chimes into in-memory 16-bit WAV.

    Physical recipe for a velvety, zero-harshness jelly feel:
    - Pure rounded low/mid sine body (no metallic or sharp high harmonics)
    - Smooth damped-spring pitch curve (`freq` -> `freq_end` with subtle elastic `bounce`)
    - Soft 10ms raised-cosine onset and velvety cosine tail so every note feels plump & smooth
    """
    if not notes:
        return b""
    total_sec = max(n["start"] + n["dur"] for n in notes) + 0.025
    total_samples = max(1, int(total_sec * sample_rate))
    buf = [0.0] * total_samples

    for n in notes:
        start_s = n["start"]
        dur_s = n["dur"]
        f0 = n["freq"]
        f1 = n.get("freq_end", f0)
        decay = n.get("decay", 14.0)
        bounce = n.get("bounce", 0.0)      # subtle damped-spring pitch wobble (jelly elasticity)
        bounce_hz = n.get("bounce_hz", 26.0)
        warmth = n.get("warmth", 0.14)     # gentle sub-octave plush body
        gain = n.get("gain", 1.0) * volume

        i0 = max(0, int(start_s * sample_rate))
        n_samp = max(1, int(dur_s * sample_rate))
        attack = max(1, int(0.011 * sample_rate))   # 11ms velvety cosine swell
        tail = max(1, int(0.032 * sample_rate))     # 32ms silky tail

        phase = 0.0
        sub_phase = 0.0
        for j in range(n_samp):
            idx = i0 + j
            if idx >= total_samples:
                break
            t = j / float(sample_rate)
            frac = j / float(n_samp)
            # Smooth cubic ease-out pitch glide + optional damped spring jelly wobble
            eased = 1.0 - (1.0 - frac) ** 3
            freq = f0 + (f1 - f0) * eased
            if bounce > 0.0:
                freq *= 1.0 + bounce * math.exp(-16.0 * t) * math.sin(2.0 * math.pi * bounce_hz * t)

            step = 2.0 * math.pi * max(40.0, freq) / float(sample_rate)
            phase += step
            sub_phase += step * 0.5

            if j < attack:
                env = 0.5 * (1.0 - math.cos(math.pi * j / float(attack)))
            else:
                env = math.exp(-decay * (t - 0.011))

            rem = n_samp - j
            if rem < tail:
                env *= 0.5 * (1.0 - math.cos(math.pi * rem / float(tail)))

            sample = (
                (1.0 - warmth) * math.sin(phase)
                + warmth * math.sin(sub_phase)
            ) * env
            buf[idx] += sample * gain

    pcm = bytearray(total_samples * 2)
    for idx, val in enumerate(buf):
        clamped = max(-0.96, min(0.96, val))
        struct.pack_into("<h", pcm, idx * 2, int(clamped * 32767))

    data_size = len(pcm)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,  # PCM
        1,  # mono
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        data_size,
    )
    return header + bytes(pcm)


_SOUND_PRESETS: dict[str, list[dict[str, float]]] = {
    # Silky jelly slide-up: plump soft bubble -> elastic warm settle (zero sharp highs)
    "popup": [
        {"start": 0.000, "dur": 0.115, "freq": 295.0, "freq_end": 440.0, "decay": 15.0, "bounce": 0.035, "bounce_hz": 24.0, "warmth": 0.16, "gain": 0.82},
        {"start": 0.058, "dur": 0.185, "freq": 430.0, "freq_end": 554.0, "decay": 12.0, "bounce": 0.045, "bounce_hz": 22.0, "warmth": 0.14, "gain": 0.90},
    ],
    # Plump squishy bubble "bloop" upward for allow (~70ms)
    "allow": [
        {"start": 0.000, "dur": 0.072, "freq": 330.0, "freq_end": 600.0, "decay": 22.0, "bounce": 0.04, "bounce_hz": 30.0, "warmth": 0.15, "gain": 0.95},
    ],
    # Playful double jelly bounce for 5-min snooze (~90ms)
    "snooze_5m": [
        {"start": 0.000, "dur": 0.062, "freq": 350.0, "freq_end": 500.0, "decay": 24.0, "bounce": 0.03, "warmth": 0.14, "gain": 0.80},
        {"start": 0.036, "dur": 0.080, "freq": 460.0, "freq_end": 650.0, "decay": 18.0, "bounce": 0.045, "warmth": 0.12, "gain": 0.90},
    ],
    # Soft cushiony downward squish for deny (~75ms)
    "deny": [
        {"start": 0.000, "dur": 0.076, "freq": 360.0, "freq_end": 215.0, "decay": 21.0, "bounce": 0.03, "bounce_hz": 20.0, "warmth": 0.18, "gain": 0.95},
    ],
}

_SOUND_CACHE: dict[str, bytes] = {}


def _play_card_sound(kind: str, enabled: bool = True) -> None:
    """Asynchronously play a gentle synthesized UI chime on Windows (never blocks).

    Note: Python's winsound forbids combining SND_MEMORY with SND_ASYNC in C, so we
    play SND_MEMORY synchronously on a tiny daemon thread instead.
    """
    if not enabled or os.name != "nt":
        return
    notes = _SOUND_PRESETS.get(kind)
    if not notes:
        return
    wav = _SOUND_CACHE.get(kind)
    if wav is None:
        wav = _synth_chime_wav(notes)
        _SOUND_CACHE[kind] = wav

    def _worker(buf: bytes) -> None:
        try:
            import winsound

            winsound.PlaySound(buf, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except Exception:
            pass

    threading.Thread(target=_worker, args=(wav,), name="win-uia-chime", daemon=True).start()


class ApprovalDeniedError(PermissionError):
    """Raised when the user explicitly denies an in-plugin approval prompt."""


class ApprovalTimeoutError(ApprovalDeniedError):
    """Raised when the bottom approval card times out without user interaction."""


def format_action_summary(tool: str, args: dict[str, Any]) -> str:
    """Build a concise, redacted, human-readable description for the approval card."""
    if tool == "win_click":
        if args.get("element_id"):
            return f"点击元素 {args['element_id']} ({args.get('click_type', 'left')})"
        return f"点击坐标 ({args.get('x')}, {args.get('y')}) ({args.get('click_type', 'left')})"
    if tool == "win_type":
        text_len = len(str(args.get("text", "")))
        target = args.get("element_id") or "当前焦点输入框"
        enter = " + 回车" if args.get("press_enter") else ""
        return f"向 {target} 输入 {text_len} 个字符{enter}"
    if tool == "win_hotkey":
        keys = args.get("keys", "")
        k_str = keys if isinstance(keys, str) else "+".join(str(k) for k in keys)
        return f"发送快捷键 [{k_str}]"
    if tool == "win_scroll":
        return f"滚轮向 {args.get('direction', 'down')} 滚动 ×{args.get('amount', 3)}"
    if tool == "win_focus_window":
        return f"置顶切换窗口：{args.get('hwnd_or_title')}"
    if tool == "win_screenshot":
        target = args.get("hwnd_or_title") or "当前前台窗口"
        return f"截取窗口画面：{target}"
    if tool == "win_batch":
        actions = args.get("actions") or []
        ops = [str(a.get("op", "?")) for a in actions[:5] if isinstance(a, dict)]
        more = f" 等共 {len(actions)} 步" if len(actions) > 5 else f"（共 {len(actions)} 步）"
        return f"批量动作：{' → '.join(ops)}{more}"
    return f"执行操作 {tool}"


async def prompt_approval_async(
    tool: str,
    action_desc: str,
    timeout_sec: int = 30,
    killswitch_flag: Path | None = None,
    preview: bool = False,
    allow_key: str = "Enter",
    snooze_key: str = "5",
    deny_key: str = "Esc",
    sound_enabled: bool = True,
) -> str:
    """Spawn the bottom-center slide-up approval card and return decision string.

    Returns one of: 'allow' | 'snooze_5m' | 'deny' | 'timeout' | 'killswitch'.
    """
    payload = {
        "tool": tool,
        "action_desc": action_desc,
        "timeout_sec": max(5, min(int(timeout_sec), 120)),
        "killswitch_flag": str(killswitch_flag) if killswitch_flag else "",
        "preview": preview,
        "allow_key": allow_key or "Enter",
        "snooze_key": snooze_key or "5",
        "deny_key": deny_key or "Esc",
        "sound_enabled": bool(sound_enabled),
    }
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "win_uia_mcp.security.approval_ui",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    try:
        stdout_bytes, _stderr = await asyncio.wait_for(
            proc.communicate(json.dumps(payload, ensure_ascii=True).encode("utf-8")),
            timeout=payload["timeout_sec"] + 8,
        )
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        return "timeout"

    raw = (stdout_bytes or b"").decode("utf-8", errors="ignore").strip()
    for line in reversed(raw.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
                return str(data.get("decision", "deny"))
            except json.JSONDecodeError:
                pass
    return "deny"


def _enable_hidpi() -> float:
    try:
        user32 = ctypes.windll.user32
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = ctypes.c_bool
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
        if dpi and dpi >= 96:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def _get_work_area() -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    if ctypes.windll.user32.SystemParametersInfoW(
        SPI_GETWORKAREA, 0, ctypes.byref(rect), 0
    ):
        return (rect.left, rect.top, rect.right, rect.bottom)
    return (0, 0, 1920, 1040)


def _apply_win11_noactivate_style(hwnd: int) -> None:
    """Apply rounded corners + WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST."""
    try:
        user32 = ctypes.windll.user32
        is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
        get_wl = user32.GetWindowLongPtrW if is_64 else user32.GetWindowLongW
        set_wl = user32.SetWindowLongPtrW if is_64 else user32.SetWindowLongW
        get_wl.argtypes = [wintypes.HWND, ctypes.c_int]
        get_wl.restype = ctypes.c_ssize_t
        set_wl.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_wl.restype = ctypes.c_ssize_t

        ex = get_wl(wintypes.HWND(hwnd), GWL_EXSTYLE)
        new_ex = ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
        set_wl(wintypes.HWND(hwnd), GWL_EXSTYLE, new_ex)
        user32.SetWindowPos(
            wintypes.HWND(hwnd),
            wintypes.HWND(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
    except Exception:
        pass

    try:
        dwmapi = ctypes.windll.dwmapi
        dark = wintypes.INT(1)
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_USE_IMMERSIVE_DARK_MODE),
            ctypes.byref(dark),
            ctypes.sizeof(dark),
        )
        pref = wintypes.INT(DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_WINDOW_CORNER_PREFERENCE),
            ctypes.byref(pref),
            ctypes.sizeof(pref),
        )
    except Exception:
        pass


class _TemporaryGlobalHotkeys:
    """Registers Win32 global hotkeys on a dedicated message thread while card is open."""

    def __init__(
        self,
        bindings: list[tuple[int, int, int, str]],
        on_decision: Callable[[str], None],
    ) -> None:
        # bindings: list of (hotkey_id, mods, vk, decision_value)
        self._bindings = bindings
        self._on_decision = on_decision
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self.registered_ids: set[int] = set()

    def start(self) -> None:
        if os.name != "nt":
            return
        self._thread = threading.Thread(
            target=self._run, name="win-uia-approval-hk", daemon=True
        )
        self._thread.start()
        self._ready.wait(timeout=0.5)

    def stop(self) -> None:
        tid = self._thread_id
        if tid and os.name == "nt":
            try:
                ctypes.windll.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.4)

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())

        # Ensure thread message queue exists before registering hotkeys
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

        id_to_decision: dict[int, str] = {}
        for hk_id, mods, vk, decision in self._bindings:
            if user32.RegisterHotKey(None, hk_id, mods | MOD_NOREPEAT, vk):
                self.registered_ids.add(hk_id)
                id_to_decision[hk_id] = decision

        self._ready.set()

        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    dec = id_to_decision.get(int(msg.wParam))
                    if dec:
                        self._on_decision(dec)
                        break
        finally:
            for hk_id in list(self.registered_ids):
                try:
                    user32.UnregisterHotKey(None, hk_id)
                except Exception:
                    pass
            self.registered_ids.clear()


def _run_bottom_card(payload: dict[str, Any]) -> str:
    import tkinter as tk

    scale = _enable_hidpi()
    wa_l, wa_t, wa_r, wa_b = _get_work_area()

    prev_hwnd = 0
    try:
        prev_hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:
        prev_hwnd = 0

    allow_mods, allow_vk, allow_lbl = parse_hotkey_spec(
        str(payload.get("allow_key", "Enter")), fallback="Enter"
    )
    snooze_mods, snooze_vk, snooze_lbl = parse_hotkey_spec(
        str(payload.get("snooze_key", "5")), fallback="5"
    )
    deny_mods, deny_vk, deny_lbl = parse_hotkey_spec(
        str(payload.get("deny_key", "Esc")), fallback="Esc"
    )

    card_w = int(round(528 * scale))
    card_h = int(round(148 * scale))
    target_x = wa_l + ((wa_r - wa_l) - card_w) // 2
    target_y = wa_b - card_h - int(round(18 * scale))
    start_y = target_y + int(round(56 * scale))

    timeout_sec = max(5, int(payload.get("timeout_sec", 30)))
    tool_name = str(payload.get("tool", "win_action"))
    action_desc = str(payload.get("action_desc", ""))
    ks_path_str = str(payload.get("killswitch_flag", ""))
    ks_path = Path(ks_path_str) if ks_path_str else None
    is_preview = bool(payload.get("preview", False))
    sound_enabled = bool(payload.get("sound_enabled", True))

    bg = "#151821"
    border = "#2a3142"
    fg1 = "#f3f5fa"
    fg2 = "#97a1b3"
    ok_bg = "#10b981"
    ok_hover = "#0ea371"
    warn_bg = "#2b2518"
    warn_fg = "#f59e0b"
    deny_bg = "#232734"
    deny_hover = "#332229"
    deny_fg = "#e5e7eb"

    root = tk.Tk()
    root.overrideredirect(True)
    root.configure(bg=border)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.0)
    root.geometry(f"{card_w}x{card_h}+{target_x}+{start_y}")

    # Apply native Windows 11 rounded corners + WS_EX_NOACTIVATE (zero focus steal)
    root.update_idletasks()
    card_hwnd = 0
    try:
        card_hwnd = int(ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id())
        _apply_win11_noactivate_style(card_hwnd)
    except Exception:
        pass

    pad = max(1, int(round(1 * scale)))
    inner = tk.Frame(root, bg=bg)
    inner.pack(fill="both", expand=True, padx=pad, pady=pad)

    # Top row: status dot + title + tool + countdown
    top_row = tk.Frame(inner, bg=bg)
    top_row.pack(fill="x", padx=int(16 * scale), pady=(int(11 * scale), int(4 * scale)))

    dot_canvas = tk.Canvas(
        top_row,
        width=int(12 * scale),
        height=int(12 * scale),
        bg=bg,
        highlightthickness=0,
    )
    dot_canvas.pack(side="left", padx=(0, int(7 * scale)))
    dot_canvas.create_oval(
        int(1 * scale),
        int(1 * scale),
        int(10 * scale),
        int(10 * scale),
        fill=ok_bg,
        outline="",
    )

    title_text = "SudoWin · 授权确认（预览）" if is_preview else "SudoWin · 授权确认"
    tk.Label(
        top_row,
        text=title_text,
        bg=bg,
        fg=fg1,
        font=("Microsoft YaHei UI", 10, "bold"),
    ).pack(side="left")

    tk.Label(
        top_row,
        text=f"  {tool_name}",
        bg=bg,
        fg="#60a5fa",
        font=("Consolas", 9, "bold"),
    ).pack(side="left")

    countdown_lbl = tk.Label(
        top_row,
        text=f"{timeout_sec}s",
        bg=bg,
        fg=fg2,
        font=("Consolas", 9),
    )
    countdown_lbl.pack(side="right")

    # Middle description
    desc_lbl = tk.Label(
        inner,
        text=action_desc,
        bg=bg,
        fg=fg1,
        anchor="w",
        justify="left",
        font=("Microsoft YaHei UI", 10),
    )
    desc_lbl.pack(fill="x", padx=int(16 * scale), pady=(int(2 * scale), int(9 * scale)))

    decision = {"value": "deny", "closing": False}
    hk_listener_ref: dict[str, _TemporaryGlobalHotkeys | None] = {"inst": None}

    def finish(val: str) -> None:
        if decision["closing"]:
            return
        decision["closing"] = True
        decision["value"] = val

        # Gentle non-blocking confirmation chime (finishes within the 96ms slide-out)
        if val in {"allow", "snooze_5m", "deny"}:
            _play_card_sound(val, enabled=sound_enabled)

        # Release global hotkeys immediately so keys return to Windows right away
        inst = hk_listener_ref.get("inst")
        if inst is not None:
            inst.stop()
            hk_listener_ref["inst"] = None

        # Silky slide-down exit animation (~96ms)
        steps = 8

        def _out(step: int) -> None:
            t = step / float(steps)
            eased = t * t
            cur_y = int(round(target_y + (34 * scale) * eased))
            alpha = max(0.0, 0.97 * (1.0 - eased))
            try:
                root.geometry(f"{card_w}x{card_h}+{target_x}+{cur_y}")
                root.attributes("-alpha", alpha)
            except Exception:
                pass
            if step < steps:
                root.after(12, _out, step + 1)
            else:
                try:
                    # Only restore previous foreground window if our card somehow became active
                    if prev_hwnd and card_hwnd:
                        cur_fg = int(ctypes.windll.user32.GetForegroundWindow() or 0)
                        if cur_fg == card_hwnd:
                            ctypes.windll.user32.SetForegroundWindow(wintypes.HWND(prev_hwnd))
                except Exception:
                    pass
                root.destroy()

        _out(1)

    # Start temporary global hotkeys (zero focus steal, zero mouse movement)
    hk_listener = _TemporaryGlobalHotkeys(
        bindings=[
            (101, allow_mods, allow_vk, "allow"),
            (102, snooze_mods, snooze_vk, "snooze_5m"),
            (103, deny_mods, deny_vk, "deny"),
        ],
        on_decision=lambda dec: root.after(0, finish, dec),
    )
    hk_listener.start()
    hk_listener_ref["inst"] = hk_listener

    # Action buttons
    btn_row = tk.Frame(inner, bg=bg)
    btn_row.pack(fill="x", padx=int(16 * scale), pady=(0, int(6 * scale)))

    def _make_btn(parent, text, bg_c, fg_c, hover_c, cmd, side="left", padx=(0, 8)):
        b = tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=bg_c,
            fg=fg_c,
            activebackground=hover_c,
            activeforeground=fg_c,
            relief="flat",
            bd=0,
            takefocus=0,
            cursor="hand2",
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=int(12 * scale),
            pady=int(5 * scale),
        )
        b.bind("<Enter>", lambda _e: b.configure(bg=hover_c))
        b.bind("<Leave>", lambda _e: b.configure(bg=bg_c))
        b.pack(side=side, padx=padx)
        return b

    _make_btn(
        btn_row,
        f"允许  [{allow_lbl}]",
        ok_bg,
        "#ffffff",
        ok_hover,
        lambda: finish("allow"),
        side="left",
        padx=(0, int(8 * scale)),
    )
    _make_btn(
        btn_row,
        f"5 分钟免确认  [{snooze_lbl}]",
        warn_bg,
        warn_fg,
        "#3b311d",
        lambda: finish("snooze_5m"),
        side="left",
        padx=(0, int(8 * scale)),
    )
    _make_btn(
        btn_row,
        f"拒绝  [{deny_lbl}]",
        deny_bg,
        deny_fg,
        deny_hover,
        lambda: finish("deny"),
        side="right",
        padx=(0, 0),
    )

    # Subtle ergonomic hint line
    hk_status = (
        "全局按键已就绪 · 不抢当前焦点，无需动鼠标"
        if len(hk_listener.registered_ids) == 3
        else "部分热键被其他软件占用 · 可在面板更换按键或直接点击"
    )
    tk.Label(
        inner,
        text=hk_status,
        bg=bg,
        fg="#647084",
        anchor="w",
        font=("Microsoft YaHei UI", 8),
    ).pack(fill="x", padx=int(16 * scale), pady=(0, int(6 * scale)))

    # Bottom thin countdown progress bar
    bar_h = max(3, int(round(3 * scale)))
    bar_canvas = tk.Canvas(inner, height=bar_h, bg="#1e2330", highlightthickness=0)
    bar_canvas.pack(side="bottom", fill="x")
    bar_rect = bar_canvas.create_rectangle(0, 0, card_w, bar_h, fill=ok_bg, outline="")

    # Local fallback keyboard bindings if user explicitly focuses the window
    root.bind("<Return>", lambda _e: finish("allow"))
    root.bind("<Escape>", lambda _e: finish("deny"))

    # Slide-up entrance animation (cubic ease-out, ~180ms) — deliberately NO focus_force()
    in_steps = 15

    def _slide_in(step: int) -> None:
        if decision["closing"]:
            return
        t = step / float(in_steps)
        eased = 1.0 - (1.0 - t) ** 3
        cur_y = int(round(start_y + (target_y - start_y) * eased))
        alpha = min(0.97, 0.97 * eased)
        root.geometry(f"{card_w}x{card_h}+{target_x}+{cur_y}")
        root.attributes("-alpha", alpha)
        if step < in_steps:
            root.after(12, _slide_in, step + 1)
        else:
            try:
                if card_hwnd:
                    ctypes.windll.user32.SetWindowPos(
                        wintypes.HWND(card_hwnd),
                        wintypes.HWND(HWND_TOPMOST),
                        0,
                        0,
                        0,
                        0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                    )
            except Exception:
                pass

    started_at = time.monotonic()

    def _tick() -> None:
        if decision["closing"]:
            return
        if ks_path is not None and ks_path.exists():
            finish("killswitch")
            return
        elapsed = time.monotonic() - started_at
        rem = max(0.0, timeout_sec - elapsed)
        countdown_lbl.configure(text=f"{int(rem + 0.99)}s")
        ratio = max(0.0, rem / float(timeout_sec))
        bar_canvas.coords(bar_rect, 0, 0, int(card_w * ratio), bar_h)
        if rem <= 0.0:
            finish("timeout")
            return
        root.after(100, _tick)

    _play_card_sound("popup", enabled=sound_enabled)
    root.after(10, _slide_in, 1)
    root.after(100, _tick)
    try:
        root.mainloop()
    finally:
        inst = hk_listener_ref.get("inst")
        if inst is not None:
            inst.stop()
    return decision["value"]


def main() -> int:
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace").strip()
    if not raw:
        payload = {
            "tool": "win_click",
            "action_desc": '点击 #ocr21 "开始游戏"（Steam）',
            "timeout_sec": 15,
            "preview": True,
            "allow_key": "Enter",
            "snooze_key": "5",
            "deny_key": "Esc",
            "sound_enabled": True,
        }
    else:
        payload = json.loads(raw)
    decision = _run_bottom_card(payload)
    sys.stdout.write(json.dumps({"decision": decision}) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

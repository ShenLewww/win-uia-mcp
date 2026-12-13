"""Global Win32 emergency killswitch (Ctrl+Alt+F12 to trip, dynamic ESC to resume)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import json
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from win_uia_mcp.config import ConfigManager

logger = logging.getLogger(__name__)

# Win32 constants
WM_HOTKEY = 0x0312
WM_TIMER = 0x0113
WM_QUIT = 0x0012

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

HOTKEY_TRIP_ID = 1001
HOTKEY_RESUME_ID = 1002
TIMER_SYNC_ID = 2001

_MOD_MAP = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
}

_VK_MAP = {
    "esc": 0x1B,
    "escape": 0x1B,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
    "pause": 0x13,
    "scrolllock": 0x91,
}


class KillSwitchTrippedError(RuntimeError):
    """Raised when an action tool is invoked while emergency stop is engaged."""


def _parse_modifiers(mods: list[str]) -> int:
    flags = MOD_NOREPEAT
    for m in mods:
        flags |= _MOD_MAP.get(m.strip().lower(), 0)
    return flags


def _parse_vk(key: str) -> int:
    k = key.strip().lower()
    if k in _VK_MAP:
        return _VK_MAP[k]
    if len(k) == 1:
        return ord(k.upper())
    return 0x7B  # Default F12


class KillSwitchManager:
    """Cross-process emergency killswitch backed by Win32 RegisterHotKey + flag file.

    - Normally only registers the trip hotkey (default Ctrl+Alt+F12), NEVER hijacking ESC.
    - Once tripped, writes `state_file` (so all stdio/HTTP instances & any GUI stay in sync)
      and dynamically registers the resume key (default ESC).
    - Pressing ESC immediately unregisters ESC, removes `state_file`, and restores operation.
    - If another win-uia-mcp instance already owns the Win32 hotkey, this instance
      gracefully degrades to follower mode and still mirrors `state_file` in real time.
    """

    def __init__(self, config_manager: ConfigManager) -> None:
        self._config_manager = config_manager
        self._tripped_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._owns_hotkey: bool = False
        self._resume_registered: bool = False
        self._stop_event = threading.Event()

    @property
    def state_file(self) -> Path:
        cfg = self._config_manager.get().security.emergency_hotkey
        return self._config_manager.resolve_path(cfg.state_file)

    def is_tripped(self) -> bool:
        if self._tripped_event.is_set():
            if not self.state_file.exists():
                self._tripped_event.clear()
                return False
            return True
        if self.state_file.exists():
            self._tripped_event.set()
            return True
        return False

    def check_or_raise(self) -> None:
        if self.is_tripped():
            cfg = self._config_manager.get().security.emergency_hotkey
            resume_hint = (
                f"按 {cfg.resume_key.upper()} 键解除"
                if cfg.allow_hotkey_resume
                else "手动删除急停锁文件或重启服务解除"
            )
            raise KillSwitchTrippedError(
                f"紧急急停已触发（{'+'.join(cfg.modifiers).upper()}+{cfg.key.upper()}），"
                f"所有桌面操控已熔断。请由人工{resume_hint}后再继续。"
            )

    def trip(self, reason: str = "hotkey") -> None:
        self._tripped_event.set()
        sf = self.state_file
        try:
            sf.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "tripped": True,
                "reason": reason,
                "pid": os.getpid(),
                "timestamp": datetime.now().isoformat(timespec="seconds"),
            }
            sf.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            logger.warning("Failed to write killswitch flag %s: %s", sf, exc)

    def resume(self, reason: str = "resume_key") -> None:
        self._tripped_event.clear()
        sf = self.state_file
        try:
            if sf.exists():
                sf.unlink()
        except OSError as exc:
            logger.warning("Failed to remove killswitch flag %s: %s", sf, exc)
        logger.info("Killswitch resumed (%s)", reason)

    def start(self) -> None:
        cfg = self._config_manager.get().security.emergency_hotkey
        if not cfg.enabled:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._hotkey_loop,
            name="win-uia-killswitch",
            daemon=True,
        )
        self._thread.start()

    def _beep(self, kind: int) -> None:
        try:
            ctypes.windll.user32.MessageBeep(kind)
        except Exception:
            pass

    def _hotkey_loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()

        cfg = self._config_manager.get().security.emergency_hotkey
        trip_mods = _parse_modifiers(cfg.modifiers)
        trip_vk = _parse_vk(cfg.key)
        resume_vk = _parse_vk(cfg.resume_key)

        if not user32.RegisterHotKey(None, HOTKEY_TRIP_ID, trip_mods, trip_vk):
            logger.info(
                "Emergency hotkey %s+%s already owned by another process; running in shared-flag follower mode.",
                "+".join(cfg.modifiers),
                cfg.key,
            )
            self._owns_hotkey = False
            return

        self._owns_hotkey = True
        logger.info(
            "Emergency killswitch armed: %s+%s (resume: %s while tripped)",
            "+".join(cfg.modifiers).upper(),
            cfg.key.upper(),
            cfg.resume_key.upper() if cfg.allow_hotkey_resume else "manual",
        )

        # Periodic sync timer (500ms) so external GUI toggling killswitch.flag syncs dynamic ESC registration
        timer_handle = user32.SetTimer(None, TIMER_SYNC_ID, 500, None)

        def _sync_resume_registration() -> None:
            current_cfg = self._config_manager.get().security.emergency_hotkey
            tripped = self.is_tripped()
            if tripped and current_cfg.allow_hotkey_resume and not self._resume_registered:
                if user32.RegisterHotKey(None, HOTKEY_RESUME_ID, MOD_NOREPEAT, resume_vk):
                    self._resume_registered = True
                else:
                    logger.warning(
                        "Unable to register %s for resume; press %s+%s again to resume.",
                        current_cfg.resume_key.upper(),
                        "+".join(current_cfg.modifiers).upper(),
                        current_cfg.key.upper(),
                    )
            elif (not tripped) and self._resume_registered:
                user32.UnregisterHotKey(None, HOTKEY_RESUME_ID)
                self._resume_registered = False

        _sync_resume_registration()

        msg = wintypes.MSG()
        try:
            while not self._stop_event.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break

                if msg.message == WM_HOTKEY:
                    hotkey_id = msg.wParam
                    current_cfg = self._config_manager.get().security.emergency_hotkey
                    if hotkey_id == HOTKEY_TRIP_ID:
                        if self.is_tripped() and current_cfg.allow_hotkey_resume and not self._resume_registered:
                            # Fallback toggle if ESC was occupied by another app
                            self.resume(reason="trip_hotkey_fallback")
                            self._beep(0x00000040)  # MB_ICONASTERISK
                        else:
                            self.trip(reason="emergency_hotkey")
                            self._beep(0x00000010)  # MB_ICONHAND
                            _sync_resume_registration()
                    elif hotkey_id == HOTKEY_RESUME_ID:
                        if self._resume_registered:
                            user32.UnregisterHotKey(None, HOTKEY_RESUME_ID)
                            self._resume_registered = False
                        self.resume(reason="esc_hotkey")
                        self._beep(0x00000040)
                elif msg.message == WM_TIMER:
                    _sync_resume_registration()
        finally:
            if timer_handle:
                user32.KillTimer(None, timer_handle)
            if self._resume_registered:
                user32.UnregisterHotKey(None, HOTKEY_RESUME_ID)
                self._resume_registered = False
            user32.UnregisterHotKey(None, HOTKEY_TRIP_ID)
            self._owns_hotkey = False

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread_id is not None:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        self._thread_id = None

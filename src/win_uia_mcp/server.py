"""FastMCP / MCPServer definition exposing the 3-layer Windows UIA control tools."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from mcp.types import CallToolResult, ImageContent, TextContent

try:
    from mcp.server.mcpserver import Image as McpImage
    from mcp.server.mcpserver import MCPServer as _BaseMCPServer
except ImportError:  # Compatibility with mcp 1.x
    from mcp.server.fastmcp import FastMCP as _BaseMCPServer  # type: ignore[no-redef]
    from mcp.server.fastmcp import Image as McpImage  # type: ignore[no-redef]

from win_uia_mcp.actions.executor import ActionExecutor
from win_uia_mcp.com_worker import COMWorker
from win_uia_mcp.config import ConfigManager, HarnessTargetRule
from win_uia_mcp.perception.capture import capture_window, resize_and_encode_jpeg
from win_uia_mcp.perception.uia_tree import scan_ui_tree
from win_uia_mcp.perception.windows import (
    WindowInfo,
    focus_window,
    format_window_list,
    list_windows,
    resolve_window,
)
from win_uia_mcp.security.approval_ui import (
    ApprovalDeniedError,
    ApprovalTimeoutError,
    format_action_summary,
    prompt_approval_async,
    validate_hotkey_spec,
)
from win_uia_mcp.security.audit import AuditLogger
from win_uia_mcp.security.guard import SecurityBlockedError, SecurityGuard
from win_uia_mcp.security.host_detect import (
    DetectedHost,
    detect_parent_host,
    make_target_slug,
)
from win_uia_mcp.security.killswitch import KillSwitchManager, KillSwitchTrippedError
from win_uia_mcp.state import SnapshotStore

logger = logging.getLogger(__name__)

SERVER_INSTRUCTIONS = """Windows Desktop Control MCP Server (win-uia-mcp).
Follow the ultra-fast, low-token 3-layer perception hierarchy:
1. Layer 1 (default, 0 image tokens): call win_list_windows -> win_ui_tree to get compact #id elements. When auto_ocr=True (default) and UIA nodes are sparse (<5, e.g. Electron/Canvas), Layer 2 native Windows OCR (~0.2s) runs automatically in the same call and returns #ocrN elements immediately.
2. Layer 2 (standalone, 0 image tokens): call win_ocr_scan directly anytime to refresh #ocrN elements. Note: local OCR can misread stylized game art fonts, decorative typography, or low-contrast icons — for those screens, switch directly to win_screenshot(annotate=True).
3. Layer 3 (last resort): call win_screenshot only when both UIA and OCR cannot resolve icons, stylized fonts, or visual layout.
4. For multi-step sequences (e.g. focus + hotkey + sleep + type + click), prefer win_batch to execute all steps in a single round-trip with end-to-end 0-token frame diff."""


class WinUiaRuntime:
    """Owns lifecycle of COMWorker, KillSwitch, SecurityGuard, SnapshotStore, and AuditLogger."""

    def __init__(self, config_path: str | Path | None = None) -> None:
        self.config_manager = ConfigManager(config_path)
        cfg = self.config_manager.get()
        self.security_guard = SecurityGuard(self.config_manager)
        self.killswitch = KillSwitchManager(self.config_manager)
        self.audit = AuditLogger(self.config_manager)
        self.store = SnapshotStore()
        self.com_worker = COMWorker(search_timeout_sec=cfg.uia.search_timeout_sec)
        self.executor = ActionExecutor(
            config_manager=self.config_manager,
            security_guard=self.security_guard,
            killswitch=self.killswitch,
            store=self.store,
        )
        self.detected_host: DetectedHost | None = None
        self._started = False

    def _register_detected_host(self) -> None:
        cfg = self.config_manager.get()
        if not cfg.security.self_harness_guard.auto_detect_parent_host:
            return
        try:
            host = detect_parent_host()
        except Exception as exc:
            logger.debug("Parent host detection skipped: %s", exc)
            return
        if host is None:
            return

        self.detected_host = host
        proc_lower = host.process_name.lower()
        stem_lower = (
            proc_lower[:-4] if proc_lower.endswith(".exe") else proc_lower
        )

        # Check if any existing target already covers this host process
        for rule in cfg.security.self_harness_guard.targets.values():
            for p in rule.processes:
                pl = p.strip().lower()
                pl_stem = pl[:-4] if pl.endswith(".exe") else pl
                if proc_lower == pl or stem_lower == pl_stem:
                    logger.info(
                        "Auto-detected parent host '%s' (already protected under '%s')",
                        host.process_name,
                        rule.label,
                    )
                    return

        # Brand-new unknown Harness: auto-register & lock by default
        def _add_auto(c: Any) -> None:
            targets = c.security.self_harness_guard.targets
            slug = host.slug
            if slug in targets:
                return
            targets[slug] = HarnessTargetRule(
                label=host.label,
                blocked=True,
                allow_until=None,
                processes=[proc_lower],
                keywords=[stem_lower] if len(stem_lower) >= 3 else [],
                auto_detected=True,
            )

        try:
            if self.config_manager.config_path.exists():
                self.config_manager.update(_add_auto)
            else:
                _add_auto(cfg)
            logger.info(
                "Auto-detected new parent host '%s' -> locked under self_harness_guard[%s]",
                host.process_name,
                host.slug,
            )
        except Exception as exc:
            logger.warning("Failed to persist auto-detected host '%s': %s", host.process_name, exc)

    def start(self) -> None:
        if self._started:
            return
        self._register_detected_host()
        self.com_worker.start()
        self.killswitch.start()
        self._started = True

    def stop(self) -> None:
        if not self._started:
            return
        self.killswitch.stop()
        self.com_worker.stop()
        self._started = False

    def build_dashboard_state(self) -> dict[str, Any]:
        cfg = self.config_manager.get()
        now = time.time()
        ks_cfg = cfg.security.emergency_hotkey
        detected_proc = (
            self.detected_host.process_name.lower() if self.detected_host else ""
        )
        targets_list: list[dict[str, Any]] = []
        for key, rule in cfg.security.self_harness_guard.targets.items():
            rem = rule.temp_remaining_sec(now)
            currently_blocked = (
                cfg.security.self_harness_guard.block_self_harnesses
                and rule.is_currently_blocked(now)
            )
            is_current_host = bool(
                detected_proc
                and any(p.strip().lower() == detected_proc for p in rule.processes)
            )
            targets_list.append(
                {
                    "key": key,
                    "label": rule.label,
                    "blocked": rule.blocked,
                    "currently_blocked": currently_blocked,
                    "temp_remaining_sec": rem,
                    "processes": list(rule.processes),
                    "keywords": list(rule.keywords),
                    "auto_detected": rule.auto_detected,
                    "is_current_host": is_current_host,
                }
            )

        return {
            "server_time": now,
            "config_path": str(self.config_manager.config_path),
            "detected_host": (
                {
                    "process_name": self.detected_host.process_name,
                    "label": self.detected_host.label,
                }
                if self.detected_host
                else None
            ),
            "killswitch": {
                "tripped": self.killswitch.is_tripped(),
                "hotkey": "+".join(m.upper() for m in ks_cfg.modifiers) + "+" + ks_cfg.key.upper(),
                "resume_key": ks_cfg.resume_key.upper(),
            },
            "approval": {
                "mode": cfg.security.approval.mode,
                "timeout_sec": cfg.security.approval.timeout_sec,
                "snooze_remaining_sec": cfg.security.approval.snooze_remaining_sec(now),
                "allow_key": cfg.security.approval.allow_key,
                "snooze_key": cfg.security.approval.snooze_key,
                "deny_key": cfg.security.approval.deny_key,
                "sound_enabled": bool(cfg.security.approval.sound_enabled),
            },
            "self_harness_guard": {
                "block_self_harnesses": cfg.security.self_harness_guard.block_self_harnesses,
                "auto_detect_parent_host": cfg.security.self_harness_guard.auto_detect_parent_host,
                "targets": targets_list,
            },
            "settings": {
                "ocr_enabled": cfg.ocr.enabled,
                "ocr_engine": cfg.ocr.engine,
                "frame_diff_enabled": cfg.frame_diff.enabled,
                "change_threshold_pct": cfg.frame_diff.change_threshold_pct,
                "post_action_delay_ms": cfg.frame_diff.post_action_delay_ms,
                "screenshot_quality": cfg.screenshot.default_quality,
            },
            "blacklist": {
                "processes": list(cfg.security.blocked_processes),
                "keywords": list(cfg.security.blocked_title_keywords),
            },
            "stats": self.audit.compute_stats(),
            "recent_audit": self.audit.read_recent(limit=25),
        }


PANEL_APP_URI = "ui://win-uia/panel.html"
PANEL_ENTRYPOINTS_META: dict[str, Any] = {
    "ui": {"resourceUri": PANEL_APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "WinUIA 控制面板", "hideFloatingComposer": True},
            {"type": "global", "title": "WinUIA 控制面板"},
        ]
    },
}
APP_ONLY_META: dict[str, Any] = {"ui": {"visibility": ["app"]}}


def _load_panel_html() -> str:
    env_override = os.environ.get("WIN_UIA_PANEL_HTML")
    if env_override:
        p = Path(env_override).expanduser()
        if p.exists():
            return p.read_text(encoding="utf-8")
    bundled = Path(__file__).resolve().parent / "ui" / "panel.html"
    if bundled.exists():
        return bundled.read_text(encoding="utf-8")
    return "<!doctype html><html><body><p>WinUIA Control Panel bundle not found.</p></body></html>"


def create_server(config_path: str | Path | None = None) -> tuple[_BaseMCPServer, WinUiaRuntime]:
    runtime = WinUiaRuntime(config_path=config_path)

    @asynccontextmanager
    async def lifespan(_server: Any) -> AsyncIterator[dict[str, Any]]:
        runtime.start()
        try:
            yield {"runtime": runtime}
        finally:
            runtime.stop()

    mcp = _BaseMCPServer(
        name="win-uia-mcp",
        instructions=SERVER_INSTRUCTIONS,
        lifespan=lifespan,
    )

    async def _maybe_confirm_action(tool_name: str, args: dict[str, Any]) -> None:
        cfg = runtime.config_manager.get()
        if not cfg.security.approval.requires_approval(tool_name):
            return
        runtime.killswitch.check_or_raise()
        desc = format_action_summary(tool_name, args)
        decision = await prompt_approval_async(
            tool=tool_name,
            action_desc=desc,
            timeout_sec=cfg.security.approval.timeout_sec,
            killswitch_flag=runtime.killswitch.state_file,
            allow_key=cfg.security.approval.allow_key,
            snooze_key=cfg.security.approval.snooze_key,
            deny_key=cfg.security.approval.deny_key,
            sound_enabled=cfg.security.approval.sound_enabled,
        )
        if decision == "allow":
            return
        if decision == "snooze_5m":
            runtime.config_manager.update(
                lambda c: setattr(c.security.approval, "snooze_until", time.time() + 300.0)
            )
            return
        if decision == "killswitch":
            runtime.killswitch.check_or_raise()
            raise KillSwitchTrippedError("紧急急停已触发，操作已中止。")
        if decision == "timeout":
            raise ApprovalTimeoutError(
                f"等待用户底部确认超时（{cfg.security.approval.timeout_sec}s），用户可能未注意到弹窗：{desc}。"
                "[HINT] 这不是用户主动拒绝，请提醒用户留意屏幕最底部的确认浮卡后再重试。"
            )
        raise ApprovalDeniedError(f"用户主动拒绝了该操作：{desc}（请勿未经允许重复同一操作）")

    async def _run_audited(
        tool_name: str,
        args: dict[str, Any],
        fn: Any,
        timeout: float = 15.0,
    ) -> Any:
        t0 = time.perf_counter()
        target_win: WindowInfo | None = None
        try:
            await _maybe_confirm_action(tool_name, args)
            result = await runtime.com_worker.run(fn, timeout=timeout)
            duration_ms = (time.perf_counter() - t0) * 1000.0
            if isinstance(result, tuple) and len(result) == 2 and (
                result[1] is None or isinstance(result[1], WindowInfo)
            ):
                payload, target_win = result
            else:
                payload = result
            summary = payload if isinstance(payload, str) else str(type(payload).__name__)
            runtime.audit.record(
                tool=tool_name,
                args=args,
                status="ok",
                duration_ms=duration_ms,
                target_hwnd=target_win.hwnd if target_win else None,
                target_process=target_win.process_name if target_win else None,
                target_title=target_win.title if target_win else None,
                summary=summary,
            )
            return payload
        except ApprovalTimeoutError as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool=tool_name, args=args, status="timeout", duration_ms=duration_ms, summary=str(exc)
            )
            return f"[APPROVAL_TIMEOUT] {exc}"
        except ApprovalDeniedError as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool=tool_name, args=args, status="denied", duration_ms=duration_ms, summary=str(exc)
            )
            return f"[DENIED] {exc}"
        except KillSwitchTrippedError as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool=tool_name, args=args, status="killswitch", duration_ms=duration_ms, summary=str(exc)
            )
            return f"[KILLSWITCH] {exc}"
        except SecurityBlockedError as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool=tool_name, args=args, status="blocked", duration_ms=duration_ms, summary=str(exc)
            )
            return f"[BLOCKED] {exc}"
        except Exception as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool=tool_name, args=args, status="error", duration_ms=duration_ms, summary=str(exc)
            )
            return f"[ERROR] {exc}"

    @mcp.tool()
    async def win_list_windows(only_visible: bool = True) -> str:
        """列出桌面窗口（hwnd、进程名、标题、矩形区域、是否前台及安全状态）。"""

        def _work() -> tuple[str, WindowInfo | None]:
            wins = list_windows(
                only_visible=only_visible, security_guard=runtime.security_guard
            )
            return (format_window_list(wins), None)

        return await _run_audited(
            "win_list_windows", {"only_visible": only_visible}, _work
        )

    @mcp.tool()
    async def win_focus_window(hwnd_or_title: str | int) -> str:
        """激活并置顶指定窗口（支持 hwnd 整数或窗口标题关键词）。"""

        def _work() -> tuple[str, WindowInfo | None]:
            runtime.killswitch.check_or_raise()
            win = focus_window(hwnd_or_title, security_guard=runtime.security_guard)
            l, t, r, b = win.rect
            return (
                f'focused hwnd={win.hwnd} "{win.title}" ({win.process_name}) rect=({l},{t},{r},{b})',
                win,
            )

        return await _run_audited(
            "win_focus_window", {"hwnd_or_title": hwnd_or_title}, _work
        )

    @mcp.tool()
    async def win_ui_tree(
        hwnd_or_title: str | int | None = None,
        query: str | None = None,
        max_depth: int = 8,
        interactive_only: bool = True,
        auto_ocr: bool = True,
    ) -> str:
        """Layer 1 感知（默认首选，0 图片 Token）：获取精简 UIA 节点树并缓存 #1, #2...；若为自绘/Electron 界面且 auto_ocr=True，原地自动追加 0.2s 本地 OCR 结果省去二次往返。"""
        from win_uia_mcp.perception.ocr_engine import run_ocr_on_capture_async

        t0 = time.perf_counter()
        args = {
            "hwnd_or_title": hwnd_or_title,
            "query": query,
            "max_depth": max_depth,
            "interactive_only": interactive_only,
            "auto_ocr": auto_ocr,
        }
        try:
            def _uia_step():
                cfg = runtime.config_manager.get()
                win = resolve_window(hwnd_or_title, security_guard=runtime.security_guard)
                res = scan_ui_tree(
                    window=win,
                    store=runtime.store,
                    cfg=cfg.uia,
                    query=query,
                    max_depth=max_depth,
                    max_nodes=cfg.uia.default_max_nodes,
                    interactive_only=interactive_only,
                )
                cap = None
                if auto_ocr and cfg.ocr.enabled and (
                    res.sparse_hint or (bool(query) and len(res.nodes) == 0)
                ):
                    try:
                        cap = capture_window(win.hwnd)
                    except Exception:
                        cap = None
                return (res, win, cap, cfg.ocr)

            res, win, cap, ocr_cfg = await runtime.com_worker.run(_uia_step, timeout=20.0)
            out_text = res.text

            if cap is not None:
                ocr_text = await run_ocr_on_capture_async(
                    win, cap, runtime.store, ocr_cfg, query=query
                )
                out_text = f"{out_text}\n\n[AUTO_OCR_FALLBACK]\n{ocr_text}"

            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool="win_ui_tree",
                args=args,
                status="ok",
                duration_ms=duration_ms,
                target_hwnd=win.hwnd,
                target_process=win.process_name,
                target_title=win.title,
                summary=out_text.splitlines()[0] if out_text else "",
            )
            return out_text
        except SecurityBlockedError as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool="win_ui_tree", args=args, status="blocked", duration_ms=duration_ms, summary=str(exc)
            )
            return f"[BLOCKED] {exc}"
        except Exception as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool="win_ui_tree", args=args, status="error", duration_ms=duration_ms, summary=str(exc)
            )
            return f"[ERROR] {exc}"

    @mcp.tool()
    async def win_ocr_scan(
        hwnd_or_title: str | int | None = None,
        query: str | None = None,
    ) -> str:
        """Layer 2 感知（盲区中间层，0 图片 Token）：优先调用 Windows 原生 WinRT OCR（~0.2s）识别窗口文字与坐标并缓存 #ocr1, #ocr2... 编号。注意：游戏艺术字、特殊装饰字体或低对比度文字容易识别偏差，遇到此类界面建议直接改用 win_screenshot(annotate=True)。"""
        from win_uia_mcp.perception.ocr_engine import run_ocr_on_capture_async

        t0 = time.perf_counter()
        args = {"hwnd_or_title": hwnd_or_title, "query": query}
        try:
            def _capture_step():
                win = resolve_window(hwnd_or_title, security_guard=runtime.security_guard)
                cap = capture_window(win.hwnd)
                return (win, cap)

            win, cap = await runtime.com_worker.run(_capture_step, timeout=10.0)
            cfg = runtime.config_manager.get().ocr
            text = await run_ocr_on_capture_async(
                win, cap, runtime.store, cfg, query=query
            )
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool="win_ocr_scan",
                args=args,
                status="ok",
                duration_ms=duration_ms,
                target_hwnd=win.hwnd,
                target_process=win.process_name,
                target_title=win.title,
                summary=text.splitlines()[0] if text else "",
            )
            return text
        except SecurityBlockedError as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool="win_ocr_scan", args=args, status="blocked", duration_ms=duration_ms, summary=str(exc)
            )
            return f"[BLOCKED] {exc}"
        except Exception as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool="win_ocr_scan", args=args, status="error", duration_ms=duration_ms, summary=str(exc)
            )
            return f"[ERROR] {exc}"

    @mcp.tool()
    async def win_click(
        element_id: str | None = None,
        x: int | None = None,
        y: int | None = None,
        click_type: str = "left",
        verify_diff: bool = True,
    ) -> str:
        """点击元素（支持 '#12'、'#ocr3' 或屏幕坐标 x, y），自动执行本地 0-Token 帧差验证。"""

        def _work() -> tuple[str, WindowInfo | None]:
            return runtime.executor.click(
                element_id=element_id,
                x=x,
                y=y,
                click_type=click_type,
                verify_diff=verify_diff,
            )

        return await _run_audited(
            "win_click",
            {
                "element_id": element_id,
                "x": x,
                "y": y,
                "click_type": click_type,
                "verify_diff": verify_diff,
            },
            _work,
        )

    @mcp.tool()
    async def win_type(
        element_id: str | None = None,
        text: str = "",
        clear_first: bool = False,
        press_enter: bool = False,
        verify_diff: bool = True,
    ) -> str:
        """聚焦并输入文本（中文自动通过剪贴板粘贴并恢复原剪贴板，或走 ValuePattern），自带帧差验证。"""

        def _work() -> tuple[str, WindowInfo | None]:
            return runtime.executor.type_text(
                element_id=element_id,
                text=text,
                clear_first=clear_first,
                press_enter=press_enter,
                verify_diff=verify_diff,
            )

        return await _run_audited(
            "win_type",
            {
                "element_id": element_id,
                "text": text,
                "clear_first": clear_first,
                "press_enter": press_enter,
                "verify_diff": verify_diff,
            },
            _work,
        )

    @mcp.tool()
    async def win_hotkey(
        keys: str | list[str],
        verify_diff: bool = True,
    ) -> str:
        """发送全局/前台窗口快捷键（如 'ctrl+s' 或 ['ctrl', 'shift', 'p']），自带帧差验证。"""

        def _work() -> tuple[str, WindowInfo | None]:
            return runtime.executor.hotkey(keys=keys, verify_diff=verify_diff)

        return await _run_audited(
            "win_hotkey",
            {"keys": keys, "verify_diff": verify_diff},
            _work,
        )

    @mcp.tool()
    async def win_scroll(
        direction: str = "down",
        amount: int = 3,
        element_id: str | None = None,
    ) -> str:
        """滚轮滚动（direction: up | down | left | right，可选指定 element_id 位置）。"""

        def _work() -> tuple[str, WindowInfo | None]:
            return runtime.executor.scroll(
                direction=direction, amount=amount, element_id=element_id
            )

        return await _run_audited(
            "win_scroll",
            {"direction": direction, "amount": amount, "element_id": element_id},
            _work,
        )

    @mcp.tool()
    async def win_batch(
        actions: list[dict[str, Any]],
        verify_diff: bool = True,
        step_delay_ms: int = 60,
    ) -> str:
        """高速批量执行连续动作（大幅减少大模型往返延迟，末尾统一做 0-Token 帧差验证）。

        每步 actions[i] 为一个 dict，按 op 区分参数：
        - focus:  {"op": "focus", "hwnd_or_title": 123 或 "记事本"}
        - hotkey: {"op": "hotkey", "keys": "win+r" 或 ["ctrl", "s"]}
        - sleep:  {"op": "sleep", "ms": 500}  (0~3000ms)
        - type:   {"op": "type", "text": "notepad", "element_id": "#12"(可选), "clear_first": false(可选), "press_enter": true(可选)}
        - click:  {"op": "click", "element_id": "#14" 或 "#ocr3"(或用 "x": 100, "y": 200), "click_type": "left|double|right|middle"(可选)}
        - scroll: {"op": "scroll", "direction": "up|down|left|right", "amount": 3, "element_id": "#12"(可选)}

        完整示例：
        [{"op":"focus","hwnd_or_title":123},
         {"op":"hotkey","keys":"win+r"},
         {"op":"sleep","ms":500},
         {"op":"type","text":"notepad","press_enter":true},
         {"op":"click","element_id":"#14"}]
        """

        def _work() -> tuple[str, WindowInfo | None]:
            return runtime.executor.run_batch(
                actions=actions,
                verify_diff=verify_diff,
                step_delay_ms=step_delay_ms,
            )

        return await _run_audited(
            "win_batch",
            {
                "actions": actions,
                "verify_diff": verify_diff,
                "step_delay_ms": step_delay_ms,
            },
            _work,
            timeout=30.0,
        )

    @mcp.tool()
    async def win_screenshot(
        hwnd_or_title: str | int | None = None,
        annotate: bool = True,
        max_width: int = 1280,
        quality: int = 75,
        save_only: bool = False,
    ) -> list[TextContent | ImageContent]:
        """Layer 3 视觉兜底：截取压缩窗口图片（可选 Set-of-Mark 标框/坐标网格；纯文本模型可设 save_only=True）。"""
        t0 = time.perf_counter()
        args = {
            "hwnd_or_title": hwnd_or_title,
            "annotate": annotate,
            "max_width": max_width,
            "quality": quality,
            "save_only": save_only,
        }

        def _work() -> tuple[tuple[str, bytes | None], WindowInfo | None]:
            cfg = runtime.config_manager.get()
            win = resolve_window(hwnd_or_title, security_guard=runtime.security_guard)
            cap = capture_window(win.hwnd)
            img = cap.image
            ann_note = "raw"

            if annotate:
                try:
                    from win_uia_mcp.perception.annotate import annotate_screenshot

                    uia_nodes = runtime.store.get_uia_nodes_for_hwnd(
                        win.hwnd, ttl_sec=cfg.uia.snapshot_ttl_sec
                    )
                    ocr_nodes = runtime.store.get_ocr_nodes_for_hwnd(
                        win.hwnd, ttl_sec=cfg.uia.snapshot_ttl_sec
                    )
                    img, ann_note = annotate_screenshot(
                        image=img,
                        capture_bbox=cap.bbox,
                        uia_nodes=uia_nodes,
                        ocr_nodes=ocr_nodes,
                        grid_step=cfg.screenshot.grid_step,
                    )
                except ImportError:
                    ann_note = "raw(annotator_pending)"

            jpeg_bytes, out_w, out_h, scale = resize_and_encode_jpeg(
                img,
                max_width=max_width or cfg.screenshot.default_max_width,
                quality=quality or cfg.screenshot.default_quality,
            )
            l, t, r, b = cap.bbox
            summary = (
                f'Screenshot hwnd={win.hwnd} "{win.title}" ({win.process_name}) '
                f"screen_rect=({l},{t},{r},{b}) img={out_w}x{out_h} scale={scale:.3f} "
                f"size={len(jpeg_bytes)//1024}KB mode={ann_note}"
            )

            if save_only:
                save_dir = runtime.config_manager.resolve_path(cfg.screenshot.save_dir)
                save_dir.mkdir(parents=True, exist_ok=True)
                fname = f"shot_{win.hwnd}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.jpg"
                out_path = save_dir / fname
                out_path.write_bytes(jpeg_bytes)
                return ((f"{summary} saved={out_path}", None), win)

            return ((summary, jpeg_bytes), win)

        try:
            await _maybe_confirm_action("win_screenshot", args)
            (summary, jpeg_bytes), win = await runtime.com_worker.run(_work, timeout=15.0)
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool="win_screenshot",
                args=args,
                status="ok",
                duration_ms=duration_ms,
                target_hwnd=win.hwnd if win else None,
                target_process=win.process_name if win else None,
                target_title=win.title if win else None,
                summary=summary,
            )
            blocks: list[TextContent | ImageContent] = [
                TextContent(type="text", text=summary)
            ]
            if jpeg_bytes is not None:
                blocks.append(McpImage(data=jpeg_bytes, format="jpeg").to_image_content())
            return blocks
        except ApprovalTimeoutError as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool="win_screenshot", args=args, status="timeout", duration_ms=duration_ms, summary=str(exc)
            )
            return [TextContent(type="text", text=f"[APPROVAL_TIMEOUT] {exc}")]
        except ApprovalDeniedError as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool="win_screenshot", args=args, status="denied", duration_ms=duration_ms, summary=str(exc)
            )
            return [TextContent(type="text", text=f"[DENIED] {exc}")]
        except SecurityBlockedError as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool="win_screenshot", args=args, status="blocked", duration_ms=duration_ms, summary=str(exc)
            )
            return [TextContent(type="text", text=f"[BLOCKED] {exc}")]
        except Exception as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            runtime.audit.record(
                tool="win_screenshot", args=args, status="error", duration_ms=duration_ms, summary=str(exc)
            )
            return [TextContent(type="text", text=f"[ERROR] {exc}")]

    # ── MCP App Control Panel Resource + Entrypoint + App-Only Tools ─────────

    @mcp.resource(
        PANEL_APP_URI,
        name="WinUIA Control Panel",
        description="Minimalist interactive control panel for WinUIA desktop automation guardrails and live telemetry.",
        mime_type="text/html;profile=mcp-app",
        meta={"ui": {"prefersBorder": False}},
    )
    def win_uia_panel_html() -> str:
        return _load_panel_html()

    @mcp.tool(
        name="win_control_panel",
        title="WinUIA 控制面板",
        meta=PANEL_ENTRYPOINTS_META,
    )
    async def win_control_panel() -> CallToolResult:
        """打开 WinUIA 桌面操控可视化控制面板（支持侧边栏与全页视图，管理急停、Harness 放行开关、黑名单与实时审计流）。"""
        state = runtime.build_dashboard_state()
        ks = "已熔断" if state["killswitch"]["tripped"] else "正常运行"
        protected = sum(
            1 for t in state["self_harness_guard"]["targets"] if t["currently_blocked"]
        )
        total = len(state["self_harness_guard"]["targets"])
        summary = (
            f"WinUIA 控制面板已打开 | 状态: {ks} | "
            f"受保护 Harness: {protected}/{total} | "
            f"已省截图: {state['stats']['saved_screenshots']} 次"
        )
        return CallToolResult(
            content=[TextContent(type="text", text=summary)],
            structured_content=state,
        )

    @mcp.tool(name="app_get_dashboard", meta=APP_ONLY_META)
    async def app_get_dashboard() -> CallToolResult:
        """App-only: fetch live guardrails, stats, and recent audit events."""
        state = runtime.build_dashboard_state()
        return CallToolResult(
            content=[TextContent(type="text", text="ok")],
            structured_content=state,
        )

    @mcp.tool(name="app_set_killswitch", meta=APP_ONLY_META)
    async def app_set_killswitch(tripped: bool) -> CallToolResult:
        """App-only: engage or resume global killswitch from UI panel (hidden from AI model)."""
        if tripped:
            runtime.killswitch.trip(reason="ui_panel")
        else:
            runtime.killswitch.resume(reason="ui_panel")
        state = runtime.build_dashboard_state()
        return CallToolResult(
            content=[TextContent(type="text", text="killswitch_updated")],
            structured_content=state,
        )

    @mcp.tool(name="app_set_harness_target", meta=APP_ONLY_META)
    async def app_set_harness_target(
        target: str,
        blocked: bool = True,
        temp_minutes: int | None = None,
    ) -> CallToolResult:
        """App-only: toggle per-harness self-protection or grant temporary timed access (hidden from AI model)."""

        def _mutate(cfg: Any) -> None:
            guard_cfg = cfg.security.self_harness_guard
            if target == "__master__":
                guard_cfg.block_self_harnesses = bool(blocked)
                if blocked:
                    for rule in guard_cfg.targets.values():
                        rule.allow_until = None
                return

            rule = guard_cfg.targets.get(target)
            if rule is None:
                raise ValueError(f"Unknown harness target: {target}")

            if temp_minutes is not None and temp_minutes > 0:
                # Keep blocked=True so guard auto-relocks the moment allow_until expires
                guard_cfg.block_self_harnesses = True
                rule.blocked = True
                rule.allow_until = time.time() + float(temp_minutes) * 60.0
            elif blocked:
                guard_cfg.block_self_harnesses = True
                rule.blocked = True
                rule.allow_until = None
            else:
                rule.blocked = False
                rule.allow_until = None

        runtime.config_manager.update(_mutate)
        state = runtime.build_dashboard_state()
        return CallToolResult(
            content=[TextContent(type="text", text="harness_guard_updated")],
            structured_content=state,
        )

    @mcp.tool(name="app_update_settings", meta=APP_ONLY_META)
    async def app_update_settings(
        ocr_engine: str | None = None,
        change_threshold_pct: float | None = None,
        add_process: str | None = None,
        remove_process: str | None = None,
        add_keyword: str | None = None,
        remove_keyword: str | None = None,
    ) -> CallToolResult:
        """App-only: persist OCR/frame-diff/blacklist edits atomically to config.yaml (hidden from AI model)."""

        def _mutate(cfg: Any) -> None:
            if ocr_engine is not None and ocr_engine in {"auto", "winrt", "rapidocr", "disabled"}:
                cfg.ocr.engine = ocr_engine
                cfg.ocr.enabled = ocr_engine != "disabled"
            if change_threshold_pct is not None:
                cfg.frame_diff.change_threshold_pct = max(
                    0.01, min(5.0, float(change_threshold_pct))
                )
            if add_process:
                val = add_process.strip().lower()
                if val and val not in [p.lower() for p in cfg.security.blocked_processes]:
                    cfg.security.blocked_processes.append(val)
            if remove_process:
                rm = remove_process.strip().lower()
                cfg.security.blocked_processes = [
                    p for p in cfg.security.blocked_processes if p.lower() != rm
                ]
            if add_keyword:
                val = add_keyword.strip()
                if val and val.lower() not in [k.lower() for k in cfg.security.blocked_title_keywords]:
                    cfg.security.blocked_title_keywords.append(val)
            if remove_keyword:
                rm = remove_keyword.strip().lower()
                cfg.security.blocked_title_keywords = [
                    k for k in cfg.security.blocked_title_keywords if k.lower() != rm
                ]

        runtime.config_manager.update(_mutate)
        state = runtime.build_dashboard_state()
        return CallToolResult(
            content=[TextContent(type="text", text="settings_updated")],
            structured_content=state,
        )

    @mcp.tool(name="app_list_running_apps", meta=APP_ONLY_META)
    async def app_list_running_apps() -> CallToolResult:
        """App-only: list currently open desktop apps for one-click Harness guard addition."""

        def _scan() -> list[dict[str, Any]]:
            cfg = runtime.config_manager.get()
            existing_procs: set[str] = set()
            for rule in cfg.security.self_harness_guard.targets.values():
                for p in rule.processes:
                    existing_procs.add(p.strip().lower())

            skip_shell = {"explorer.exe", "nvidia overlay.exe", "textinputhost.exe", "shellexperiencehost.exe"}
            wins = list_windows(only_visible=True, security_guard=None)
            seen_procs: dict[str, dict[str, Any]] = {}
            for w in wins:
                proc = (w.process_name or "").strip()
                proc_low = proc.lower()
                if not proc_low or proc_low in skip_shell:
                    continue
                if proc_low in seen_procs:
                    continue
                stem = proc[:-4] if proc_low.endswith(".exe") else proc
                seen_procs[proc_low] = {
                    "process_name": proc,
                    "label": stem,
                    "sample_title": (w.title or "")[:50],
                    "already_guarded": proc_low in existing_procs,
                }
            return list(seen_procs.values())

        apps = await runtime.com_worker.run(_scan, timeout=10.0)
        return CallToolResult(
            content=[TextContent(type="text", text="ok")],
            structured_content={"running_apps": apps},
        )

    @mcp.tool(name="app_add_harness_target", meta=APP_ONLY_META)
    async def app_add_harness_target(
        label: str,
        process_name: str = "",
        keyword: str = "",
        blocked: bool = True,
    ) -> CallToolResult:
        """App-only: add a custom Harness target to self_harness_guard (hidden from AI model)."""
        clean_label = label.strip()
        clean_proc = process_name.strip().lower()
        clean_kw = keyword.strip()
        if not clean_label:
            raise ValueError("Harness 名称不能为空。")
        if not clean_proc and not clean_kw:
            raise ValueError("请至少提供进程名或窗口标题关键词之一。")

        slug = make_target_slug(clean_proc or clean_label)

        def _mutate(cfg: Any) -> None:
            targets = cfg.security.self_harness_guard.targets
            if slug in targets:
                rule = targets[slug]
                rule.label = clean_label
                if clean_proc and clean_proc not in [p.lower() for p in rule.processes]:
                    rule.processes.append(clean_proc)
                if clean_kw and clean_kw.lower() not in [k.lower() for k in rule.keywords]:
                    rule.keywords.append(clean_kw)
                rule.blocked = bool(blocked)
                rule.allow_until = None
            else:
                targets[slug] = HarnessTargetRule(
                    label=clean_label,
                    blocked=bool(blocked),
                    allow_until=None,
                    processes=[clean_proc] if clean_proc else [],
                    keywords=[clean_kw] if clean_kw else [],
                    auto_detected=False,
                )

        runtime.config_manager.update(_mutate)
        state = runtime.build_dashboard_state()
        return CallToolResult(
            content=[TextContent(type="text", text="harness_added")],
            structured_content=state,
        )

    @mcp.tool(name="app_remove_harness_target", meta=APP_ONLY_META)
    async def app_remove_harness_target(target: str) -> CallToolResult:
        """App-only: remove a Harness target from self_harness_guard (hidden from AI model)."""

        def _mutate(cfg: Any) -> None:
            cfg.security.self_harness_guard.targets.pop(target, None)

        runtime.config_manager.update(_mutate)
        state = runtime.build_dashboard_state()
        return CallToolResult(
            content=[TextContent(type="text", text="harness_removed")],
            structured_content=state,
        )

    @mcp.tool(name="app_set_approval_mode", meta=APP_ONLY_META)
    async def app_set_approval_mode(
        mode: str | None = None,
        clear_snooze: bool = False,
        allow_key: str | None = None,
        snooze_key: str | None = None,
        deny_key: str | None = None,
        sound_enabled: bool | None = None,
    ) -> CallToolResult:
        """App-only: switch in-plugin execution approval mode, hotkeys & sound chime."""

        def _mutate(cfg: Any) -> None:
            appr = cfg.security.approval
            if mode is not None and mode in {"auto", "confirm_actions", "strict"}:
                appr.mode = mode
            if clear_snooze:
                appr.snooze_until = None
            if sound_enabled is not None:
                appr.sound_enabled = bool(sound_enabled)
            next_allow = validate_hotkey_spec(allow_key) if allow_key is not None else appr.allow_key
            next_snooze = validate_hotkey_spec(snooze_key) if snooze_key is not None else appr.snooze_key
            next_deny = validate_hotkey_spec(deny_key) if deny_key is not None else appr.deny_key
            if len({next_allow.lower(), next_snooze.lower(), next_deny.lower()}) < 3:
                raise ValueError("允许、5分钟免确认、拒绝三个按键不能重复。")
            appr.allow_key = next_allow
            appr.snooze_key = next_snooze
            appr.deny_key = next_deny

        runtime.config_manager.update(_mutate)
        state = runtime.build_dashboard_state()
        return CallToolResult(
            content=[TextContent(type="text", text="approval_mode_updated")],
            structured_content=state,
        )

    @mcp.tool(name="app_preview_approval", meta=APP_ONLY_META)
    async def app_preview_approval() -> CallToolResult:
        """App-only: pop a harmless preview of the bottom-center slide-up approval card."""
        cfg = runtime.config_manager.get()
        decision = await prompt_approval_async(
            tool="win_click",
            action_desc='预览示例：点击 #ocr21 "开始游戏"（不会实际点击屏幕）',
            timeout_sec=15,
            killswitch_flag=runtime.killswitch.state_file,
            preview=True,
            allow_key=cfg.security.approval.allow_key,
            snooze_key=cfg.security.approval.snooze_key,
            deny_key=cfg.security.approval.deny_key,
            sound_enabled=cfg.security.approval.sound_enabled,
        )
        state = runtime.build_dashboard_state()
        state["preview_decision"] = decision
        return CallToolResult(
            content=[TextContent(type="text", text=f"preview:{decision}")],
            structured_content=state,
        )

    return mcp, runtime

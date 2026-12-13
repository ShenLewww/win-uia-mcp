"""Tests for granular per-harness guard, timed auto-relock, and MCP App control panel."""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest
import yaml
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from win_uia_mcp.config import ApprovalConfig, ConfigManager
from win_uia_mcp.security.approval_ui import format_action_summary
from win_uia_mcp.security.guard import SecurityBlockedError, SecurityGuard
from win_uia_mcp.security.host_detect import detect_parent_host
from win_uia_mcp.server import PANEL_APP_URI, WinUiaRuntime


def test_approval_policy_modes_snooze_and_redacted_summary() -> None:
    auto_cfg = ApprovalConfig(mode="auto")
    assert not auto_cfg.requires_approval("win_click")
    assert not auto_cfg.requires_approval("win_batch")

    act_cfg = ApprovalConfig(mode="confirm_actions")
    assert not act_cfg.requires_approval("win_list_windows")
    assert not act_cfg.requires_approval("win_ui_tree")
    assert not act_cfg.requires_approval("win_ocr_scan")
    assert not act_cfg.requires_approval("win_focus_window")
    assert act_cfg.requires_approval("win_click")
    assert act_cfg.requires_approval("win_type")
    assert act_cfg.requires_approval("win_batch")

    # Snooze temporarily bypasses prompts until expiry
    act_cfg.snooze_until = time.time() + 120.0
    assert not act_cfg.requires_approval("win_click")
    act_cfg.snooze_until = time.time() - 1.0
    assert act_cfg.requires_approval("win_click")

    strict_cfg = ApprovalConfig(mode="strict")
    assert strict_cfg.requires_approval("win_focus_window")
    assert strict_cfg.requires_approval("win_screenshot")
    assert not strict_cfg.requires_approval("win_ui_tree")

    # Typed text must never be exposed verbatim in approval summary
    desc = format_action_summary("win_type", {"element_id": "#1", "text": "TopSecret999", "press_enter": True})
    assert "TopSecret999" not in desc
    assert "12 个字符" in desc


def test_detect_parent_host_skips_wrappers_and_finds_gui_harness() -> None:
    # Simulate: explorer.exe (1) -> MyCustomHarness.exe (10) -> language_server.exe (20) -> python.exe (30)
    proc_table = {
        1: (0, "explorer.exe"),
        10: (1, "MyCustomHarness.exe"),
        20: (10, "language_server_windows_x64.exe"),
        30: (20, "python.exe"),
    }
    visible_titles = {10: "MyCustomHarness - Workspace"}
    host = detect_parent_host(
        start_pid=30,
        process_table=proc_table,
        visible_titles=visible_titles,
    )
    assert host is not None
    assert host.process_name == "MyCustomHarness.exe"
    assert host.slug == "mycustomharness"
    assert host.label == "MyCustomHarness"


def test_per_harness_toggle_and_timed_auto_relock(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        yaml.safe_dump(
            {
                "security": {
                    "self_harness_guard": {
                        "block_self_harnesses": True,
                        "targets": {
                            "dsh": {
                                "label": "DSH",
                                "blocked": True,
                                "allow_until": None,
                                "processes": ["deepseek harness.exe"],
                                "keywords": ["deepseek harness"],
                            },
                            "astrbot": {
                                "label": "AstrBot",
                                "blocked": True,
                                "allow_until": None,
                                "processes": ["astrbot.exe"],
                                "keywords": ["astrbot"],
                            },
                        },
                    }
                }
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    cm = ConfigManager(cfg_file)
    guard = SecurityGuard(cm)

    # Both blocked initially
    with pytest.raises(SecurityBlockedError):
        guard.check_or_raise(title="DeepSeek Harness", process_name="DeepSeek Harness.exe")
    with pytest.raises(SecurityBlockedError):
        guard.check_or_raise(title="AstrBot", process_name="astrbot.exe")

    # Temporarily allow DSH for 1 second while keeping AstrBot locked
    cm.update(
        lambda cfg: setattr(
            cfg.security.self_harness_guard.targets["dsh"],
            "allow_until",
            time.time() + 0.35,
        )
    )
    guard.check_or_raise(title="DeepSeek Harness", process_name="DeepSeek Harness.exe")
    with pytest.raises(SecurityBlockedError):
        guard.check_or_raise(title="AstrBot", process_name="astrbot.exe")

    # Wait for countdown expiry -> auto-relocks automatically!
    time.sleep(0.42)
    with pytest.raises(SecurityBlockedError):
        guard.check_or_raise(title="DeepSeek Harness", process_name="DeepSeek Harness.exe")


def test_mcp_app_resource_and_app_only_tools_over_stdio() -> None:
    async def _run() -> None:
        repo_root = Path(__file__).resolve().parents[1]
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "win_uia_mcp", "--transport", "stdio"],
            cwd=str(repo_root),
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await asyncio.wait_for(session.initialize(), timeout=10.0)

                # Verify panel entrypoint tool + app-only metadata
                tools_res = await asyncio.wait_for(session.list_tools(), timeout=10.0)
                by_name = {t.name: t for t in tools_res.tools}
                assert "win_control_panel" in by_name
                panel_meta = getattr(by_name["win_control_panel"], "meta", None) or {}
                assert panel_meta.get("ui", {}).get("resourceUri") == PANEL_APP_URI
                assert "com.google.antigravity/ui" in panel_meta

                for app_tool in (
                    "app_get_dashboard",
                    "app_set_killswitch",
                    "app_set_harness_target",
                    "app_update_settings",
                    "app_list_running_apps",
                    "app_add_harness_target",
                    "app_remove_harness_target",
                    "app_set_approval_mode",
                    "app_preview_approval",
                ):
                    assert app_tool in by_name
                    meta = getattr(by_name[app_tool], "meta", None) or {}
                    assert meta.get("ui", {}).get("visibility") == ["app"]

                # Verify ui:// resource serves bundled self-contained HTML with mcp-app MIME
                resources_res = await asyncio.wait_for(session.list_resources(), timeout=10.0)
                uris = {str(r.uri): r for r in resources_res.resources}
                assert PANEL_APP_URI in uris
                mime = getattr(uris[PANEL_APP_URI], "mimeType", None) or getattr(
                    uris[PANEL_APP_URI], "mime_type", None
                )
                assert mime == "text/html;profile=mcp-app"

                read_res = await asyncio.wait_for(
                    session.read_resource(PANEL_APP_URI), timeout=10.0
                )
                html_text = read_res.contents[0].text
                assert "WinUIA 控制面板" in html_text
                assert "/*__INLINE_JS__*/" not in html_text
                assert len(html_text) > 5000

                # Call win_control_panel with empty {} as host entrypoints do
                panel_call = await asyncio.wait_for(
                    session.call_tool("win_control_panel", {}), timeout=10.0
                )
                sc = getattr(panel_call, "structuredContent", None) or getattr(
                    panel_call, "structured_content", None
                )
                assert isinstance(sc, dict)
                assert "killswitch" in sc
                assert "self_harness_guard" in sc
                assert "stats" in sc

    asyncio.run(_run())

"""Unit tests for security guardrails, hot-reload, killswitch, audit redaction, and frame diff."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
import yaml
from PIL import Image, ImageDraw

from win_uia_mcp.config import ConfigManager
from win_uia_mcp.perception.frame_diff import compute_frame_diff
from win_uia_mcp.perception.uia_tree import format_ui_tree
from win_uia_mcp.perception.windows import WindowInfo
from win_uia_mcp.security.audit import AuditLogger
from win_uia_mcp.security.guard import SecurityBlockedError, SecurityGuard
from win_uia_mcp.security.killswitch import KillSwitchManager, KillSwitchTrippedError
from win_uia_mcp.state import OcrElementNode, SnapshotStore, UIElementNode


def _make_config(tmp_path: Path, overrides: dict | None = None) -> ConfigManager:
    data = {
        "security": {
            "blocked_processes": ["keepass.exe", "regedit.exe"],
            "blocked_title_keywords": ["密码", "银行", "registry editor"],
            "self_harness_guard": {
                "block_self_harnesses": True,
                "harness_processes": ["astrbot.exe", "napcat.exe", "dsh.exe"],
                "harness_title_keywords": ["astrbot", "napcat", "deepseek harness"],
            },
            "emergency_hotkey": {
                "enabled": False,
                "modifiers": ["ctrl", "alt"],
                "key": "f12",
                "resume_key": "esc",
                "allow_hotkey_resume": True,
                "state_file": "logs/killswitch.flag",
            },
            "audit_log": {
                "enabled": True,
                "path": "logs/audit.log",
                "redact_typed_text": True,
            },
        }
    }
    if overrides:
        data.update(overrides)
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return ConfigManager(cfg_file)


def test_security_guard_blocks_sensitive_and_hot_reloads_harness_toggle(tmp_path: Path) -> None:
    cm = _make_config(tmp_path)
    guard = SecurityGuard(cm)

    # Core sensitive targets always blocked
    with pytest.raises(SecurityBlockedError):
        guard.check_or_raise(title="My Vault", process_name="keepass.exe")
    with pytest.raises(SecurityBlockedError):
        guard.check_or_raise(title="招商银行网银", process_name="chrome.exe")

    # Self-harness blocked by default
    with pytest.raises(SecurityBlockedError):
        guard.check_or_raise(title="DeepSeek Harness - Workspace", process_name="electron.exe")
    with pytest.raises(SecurityBlockedError):
        guard.check_or_raise(title="Console", process_name="astrbot.exe")

    # Normal window allowed
    guard.check_or_raise(title="无标题 - 记事本", process_name="Notepad.exe")

    # Simulate external GUI flipping block_self_harnesses -> False in config.yaml
    time.sleep(0.02)
    raw = yaml.safe_load(cm.config_path.read_text(encoding="utf-8"))
    raw["security"]["self_harness_guard"]["block_self_harnesses"] = False
    cm.config_path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")

    # Immediately allowed via mtime hot-reload without restarting
    guard.check_or_raise(title="DeepSeek Harness - Workspace", process_name="electron.exe")
    guard.check_or_raise(title="Console", process_name="astrbot.exe")

    # Core sensitive targets remain blocked
    with pytest.raises(SecurityBlockedError):
        guard.check_or_raise(title="招商银行网银", process_name="chrome.exe")


def test_killswitch_shared_flag_sync(tmp_path: Path) -> None:
    cm = _make_config(tmp_path)
    ks1 = KillSwitchManager(cm)
    ks2 = KillSwitchManager(cm)

    assert not ks1.is_tripped()
    assert not ks2.is_tripped()

    ks1.trip("test_hotkey")
    assert ks1.is_tripped()
    assert ks2.is_tripped()
    with pytest.raises(KillSwitchTrippedError):
        ks2.check_or_raise()

    ks1.resume("esc")
    assert not ks1.is_tripped()
    assert not ks2.is_tripped()
    ks2.check_or_raise()


def test_audit_logger_redacts_typed_text(tmp_path: Path) -> None:
    cm = _make_config(tmp_path)
    audit = AuditLogger(cm)
    audit.record(
        tool="win_type",
        args={"element_id": "#3", "text": "SuperSecretPassword123!", "press_enter": True},
        status="ok",
        duration_ms=18.4,
        target_hwnd=12345,
        target_process="Notepad.exe",
        target_title="无标题 - 记事本",
        summary="typed 23 chars",
    )

    log_file = tmp_path / "logs" / "audit.log"
    assert log_file.exists()
    entry = json.loads(log_file.read_text(encoding="utf-8").strip())
    assert "SuperSecretPassword123!" not in json.dumps(entry)
    assert entry["args"]["text"] == "[REDACTED len=23]"
    assert entry["tool"] == "win_type"

    # Nested redaction inside win_batch actions
    sanitized = audit.sanitize_args(
        {"actions": [{"op": "type", "element_id": "#1", "text": "MyBatchSecret"}]}
    )
    assert sanitized["actions"][0]["text"] == "[REDACTED len=13]"


def test_frame_diff_detects_change_and_static_frames() -> None:
    img1 = Image.new("RGB", (640, 480), color=(240, 240, 240))
    img2 = img1.copy()

    same = compute_frame_diff(img1, img2)
    assert not same.screen_changed
    assert same.diff_pct == 0.0
    assert "画面未变化" in same.format_suffix()

    # Draw a clearly visible rectangle (~10% area)
    draw = ImageDraw.Draw(img2)
    draw.rectangle([100, 100, 320, 260], fill=(20, 80, 200))

    changed = compute_frame_diff(img1, img2)
    assert changed.screen_changed
    assert changed.diff_pct > 5.0
    assert changed.elapsed_ms < 100.0
    assert "screen_changed=true" in changed.format_suffix()


def test_snapshot_store_resolve_uia_and_ocr() -> None:
    store = SnapshotStore()
    store.set_uia_snapshot(
        hwnd=100,
        nodes=[
            UIElementNode(
                node_id=12,
                control_type="Button",
                name="发送",
                bbox=(950, 600, 1010, 640),
                center=(980, 620),
                hwnd=100,
            )
        ],
    )
    store.set_ocr_snapshot(
        hwnd=100,
        nodes=[
            OcrElementNode(
                node_id=3,
                text="确认登录",
                confidence=0.98,
                bbox=(100, 200, 200, 230),
                center=(150, 215),
                hwnd=100,
            )
        ],
    )

    kind1, node1 = store.resolve("#12")
    assert kind1 == "uia" and node1.center == (980, 620)
    kind2, node2 = store.resolve("12")
    assert kind2 == "uia" and node2.node_id == 12
    kind3, node3 = store.resolve("#ocr3")
    assert kind3 == "ocr" and node3.center == (150, 215)
    kind4, node4 = store.resolve("ocr3")
    assert kind4 == "ocr" and node4.text == "确认登录"


def test_uia_tree_sparse_hint_and_compact_format() -> None:
    win = WindowInfo(
        hwnd=999,
        title="Canvas Game",
        process_name="game.exe",
        pid=42,
        is_foreground=True,
        rect=(0, 0, 800, 600),
        is_minimized=False,
    )
    nodes = [
        UIElementNode(
            node_id=1,
            control_type="Button",
            name="发送",
            bbox=(950, 600, 1010, 640),
            center=(980, 620),
            hwnd=999,
        )
    ]
    out = format_ui_tree(win, nodes, sparse_hint=True)
    assert '#1 Button "发送" (980,620)' in out
    assert "[HINT] UIA 节点极少" in out


def test_approval_hotkey_parse_and_cli_update(tmp_path: Path) -> None:
    from win_uia_mcp.control_cli import handle_command
    from win_uia_mcp.security.approval_ui import MOD_ALT, parse_hotkey_spec, validate_hotkey_spec

    mods, vk, canon = parse_hotkey_spec("alt+y")
    assert mods == MOD_ALT and vk == ord("Y") and canon == "Alt+Y"

    mods2, vk2, canon2 = parse_hotkey_spec("f8")
    assert mods2 == 0 and vk2 == 0x77 and canon2 == "F8"

    assert validate_hotkey_spec("enter") == "Enter"

    cfg_file = tmp_path / "config.yaml"
    state = handle_command(
        "set-approval",
        {"mode": "confirm_actions", "allow_key": "alt+y", "snooze_key": "alt+5", "deny_key": "alt+n"},
        config_path=str(cfg_file),
    )
    assert state["approval"]["allow_key"] == "Alt+Y"
    assert state["approval"]["snooze_key"] == "Alt+5"
    assert state["approval"]["deny_key"] == "Alt+N"

    # Duplicate hotkeys should raise ValueError
    with pytest.raises(ValueError):
        handle_command(
            "set-approval",
            {"allow_key": "F8", "snooze_key": "F8"},
            config_path=str(cfg_file),
        )


def test_guard_process_first_no_false_positive_on_notepad_title(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("security:\n  self_harness_guard:\n    block_self_harnesses: true\n", encoding="utf-8")
    guard = SecurityGuard(ConfigManager(cfg_file))

    # Standalone Notepad editing a file mentioning "Antigravity" must NOT be falsely locked
    blocked_np, _ = guard.evaluate(title="Antigravity 笔记.txt - 记事本", process_name="notepad.exe")
    assert not blocked_np

    # True Antigravity host MUST be locked even if its window title has no keyword
    blocked_host, reason_host = guard.evaluate(title="Untitled Workspace", process_name="Antigravity.exe")
    assert blocked_host
    assert "antigravity.exe" in reason_host.lower()

    # Browser tab hosting AstrBot WebUI SHOULD still be protected via container keyword fallback
    blocked_web, reason_web = guard.evaluate(title="AstrBot 管理后台 - Microsoft Edge", process_name="msedge.exe")
    assert blocked_web
    assert "msedge.exe" in reason_web.lower() and "astrbot" in reason_web.lower()


def test_safe_system_hotkey_and_fuzzy_window_suggestions_and_multitab_hint() -> None:
    from win_uia_mcp.actions.executor import _parse_keys, is_safe_system_hotkey
    from win_uia_mcp.perception.windows import _suggest_similar_windows

    assert is_safe_system_hotkey(_parse_keys("win+r"))
    assert is_safe_system_hotkey(_parse_keys("win+d"))
    assert not is_safe_system_hotkey(_parse_keys("ctrl+s"))
    assert not is_safe_system_hotkey(_parse_keys("alt+f4"))

    wins = [
        WindowInfo(101, "无标题 - 记事本", "notepad.exe", 1, True, (0, 0, 800, 600), False),
        WindowInfo(102, "秘密银行登录", "msedge.exe", 2, False, (0, 0, 800, 600), False, blocked=True),
        WindowInfo(103, "Steam", "steamwebhelper.exe", 3, False, (0, 0, 800, 600), False),
    ]
    cands = _suggest_similar_windows("notepd", wins)
    assert any("notepad.exe" in c for c in cands)
    assert all("秘密银行" not in c for c in cands)

    # Multi-tab session recovery hint
    tab_nodes = [
        UIElementNode(1, "TabItem", "旧笔记1.txt", (0, 0, 100, 30), (50, 15), 101),
        UIElementNode(2, "TabItem", "旧笔记2.txt", (100, 0, 200, 30), (150, 15), 101),
        UIElementNode(3, "Document", "文本编辑器", (0, 30, 800, 600), (400, 300), 101),
    ]
    tree_out = format_ui_tree(wins[0], tab_nodes)
    assert "窗口含多个已有标签页" in tree_out and "2 个 TabItem" in tree_out


def test_approval_chime_wav_synthesis_and_sound_toggle(tmp_path: Path) -> None:
    from win_uia_mcp.control_cli import handle_command
    from win_uia_mcp.security.approval_ui import _SOUND_PRESETS, _synth_chime_wav

    for name, notes in _SOUND_PRESETS.items():
        wav = _synth_chime_wav(notes)
        assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE", f"invalid wav for {name}"
        assert len(wav) > 1000

    cfg_file = tmp_path / "config.yaml"
    st_off = handle_command("set-approval", {"sound_enabled": False}, config_path=str(cfg_file))
    assert st_off["approval"]["sound_enabled"] is False
    st_on = handle_command("set-approval", {"sound_enabled": True}, config_path=str(cfg_file))
    assert st_on["approval"]["sound_enabled"] is True

"""Lightweight JSON CLI control plane for external Harness UI plugins (DSH, AstrBot, Tray).

Avoids importing heavy perception/UIA libraries on status queries so dashboard reads finish in ~40-60ms.
"""

from __future__ import annotations

import asyncio
import json
import platform
import sys
import time
from pathlib import Path
from typing import Any

from win_uia_mcp.config import ConfigManager, HarnessTargetRule
from win_uia_mcp.security.audit import AuditLogger
from win_uia_mcp.security.host_detect import make_target_slug
from win_uia_mcp.security.killswitch import KillSwitchManager


def build_state(cm: ConfigManager, ks: KillSwitchManager, audit: AuditLogger) -> dict[str, Any]:
    cfg = cm.get()
    now = time.time()
    ks_cfg = cfg.security.emergency_hotkey
    targets_list: list[dict[str, Any]] = []
    for key, rule in cfg.security.self_harness_guard.targets.items():
        rem = rule.temp_remaining_sec(now)
        currently_blocked = (
            cfg.security.self_harness_guard.block_self_harnesses
            and rule.is_currently_blocked(now)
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
                "is_current_host": (key == "dsh"),
            }
        )

    return {
        "server_time": now,
        "config_path": str(cm.config_path),
        "killswitch": {
            "tripped": ks.is_tripped(),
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
        "stats": audit.compute_stats(),
        "recent_audit": audit.read_recent(limit=30),
    }


def run_diagnose(cm: ConfigManager) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    checks.append(
        {
            "id": "python",
            "label": "Python 运行时",
            "ok": True,
            "detail": f"Python {platform.python_version()} ({sys.executable})",
        }
    )

    for pkg_id, label, mod_name in [
        ("uia", "Layer 1 UIA (uiautomation)", "uiautomation"),
        ("pywin32", "Win32 窗口与截屏 (pywin32)", "win32gui"),
        ("mcp", "官方 MCP SDK", "mcp"),
    ]:
        try:
            __import__(mod_name)
            checks.append({"id": pkg_id, "label": label, "ok": True, "detail": "已就绪"})
        except Exception as exc:
            checks.append({"id": pkg_id, "label": label, "ok": False, "detail": str(exc)})

    # Check WinRT native OCR
    try:
        from winrt.windows.media.ocr import OcrEngine

        eng = OcrEngine.try_create_from_user_profile_languages()
        if eng is not None:
            lang = eng.recognizer_language.language_tag
            checks.append(
                {
                    "id": "winrt_ocr",
                    "label": "Layer 2 原生 WinRT OCR (~0.2s)",
                    "ok": True,
                    "detail": f"系统原生引擎就绪（语言: {lang}）",
                }
            )
        else:
            checks.append(
                {
                    "id": "winrt_ocr",
                    "label": "Layer 2 原生 WinRT OCR (~0.2s)",
                    "ok": False,
                    "detail": "未检测到系统 OCR 语言包，将回退至 RapidOCR",
                }
            )
    except Exception:
        checks.append(
            {
                "id": "winrt_ocr",
                "label": "Layer 2 原生 WinRT OCR (~0.2s)",
                "ok": False,
                "detail": "未安装 winrt OCR 绑定（可执行 uv sync --extra ocr）",
            }
        )

    # Check RapidOCR fallback
    try:
        import rapidocr_onnxruntime  # noqa: F401

        checks.append(
            {
                "id": "rapidocr",
                "label": "Layer 2 备选 RapidOCR",
                "ok": True,
                "detail": "已安装（WinRT 不可用时自动接管）",
            }
        )
    except Exception:
        checks.append(
            {
                "id": "rapidocr",
                "label": "Layer 2 备选 RapidOCR",
                "ok": False,
                "detail": "可选组件未安装",
            }
        )

    checks.append(
        {
            "id": "config",
            "label": "共享配置文件 (config.yaml)",
            "ok": cm.config_path.exists(),
            "detail": str(cm.config_path),
        }
    )

    return {"ok": all(c["ok"] for c in checks[:4]), "checks": checks}


def handle_command(cmd: str, payload: dict[str, Any], config_path: str | None = None) -> dict[str, Any]:
    cm = ConfigManager(config_path)
    ks = KillSwitchManager(cm)
    audit = AuditLogger(cm)

    if cmd == "dashboard":
        return build_state(cm, ks, audit)

    if cmd == "diagnose":
        return run_diagnose(cm)

    if cmd == "set-killswitch":
        if bool(payload.get("tripped")):
            ks.trip(reason="dsh_panel")
        else:
            ks.resume(reason="dsh_panel")
        return build_state(cm, ks, audit)

    if cmd == "set-approval":
        from win_uia_mcp.security.approval_ui import validate_hotkey_spec

        mode = payload.get("mode")
        clear_snooze = bool(payload.get("clear_snooze", False))
        allow_key = payload.get("allow_key")
        snooze_key = payload.get("snooze_key")
        deny_key = payload.get("deny_key")
        sound_enabled = payload.get("sound_enabled")

        def _mut_appr(cfg: Any) -> None:
            appr = cfg.security.approval
            if mode in {"auto", "confirm_actions", "strict"}:
                appr.mode = mode
            if clear_snooze:
                appr.snooze_until = None
            if sound_enabled is not None:
                appr.sound_enabled = bool(sound_enabled)
            next_allow = validate_hotkey_spec(str(allow_key)) if allow_key is not None else appr.allow_key
            next_snooze = validate_hotkey_spec(str(snooze_key)) if snooze_key is not None else appr.snooze_key
            next_deny = validate_hotkey_spec(str(deny_key)) if deny_key is not None else appr.deny_key
            if len({next_allow.lower(), next_snooze.lower(), next_deny.lower()}) < 3:
                raise ValueError("允许、5分钟免确认、拒绝三个按键不能重复。")
            appr.allow_key = next_allow
            appr.snooze_key = next_snooze
            appr.deny_key = next_deny

        cm.update(_mut_appr)
        return build_state(cm, ks, audit)

    if cmd == "preview-approval":
        from win_uia_mcp.security.approval_ui import prompt_approval_async

        cfg = cm.get()
        decision = asyncio.run(
            prompt_approval_async(
                tool="win_click",
                action_desc='DSH 面板预览：点击 #ocr21 "开始游戏"（不会实际点击屏幕）',
                timeout_sec=15,
                killswitch_flag=ks.state_file,
                preview=True,
                allow_key=cfg.security.approval.allow_key,
                snooze_key=cfg.security.approval.snooze_key,
                deny_key=cfg.security.approval.deny_key,
                sound_enabled=cfg.security.approval.sound_enabled,
            )
        )
        state = build_state(cm, ks, audit)
        state["preview_decision"] = decision
        return state

    if cmd == "set-harness":
        target = str(payload.get("target", ""))
        blocked = bool(payload.get("blocked", True))
        temp_minutes = payload.get("temp_minutes")

        def _mut_harness(cfg: Any) -> None:
            guard_cfg = cfg.security.self_harness_guard
            if target == "__master__":
                guard_cfg.block_self_harnesses = blocked
                if blocked:
                    for r in guard_cfg.targets.values():
                        r.allow_until = None
                return
            rule = guard_cfg.targets.get(target)
            if rule is None:
                raise ValueError(f"Unknown harness target: {target}")
            if temp_minutes is not None and int(temp_minutes) > 0:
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

        cm.update(_mut_harness)
        return build_state(cm, ks, audit)

    if cmd == "add-harness":
        label = str(payload.get("label", "")).strip()
        proc = str(payload.get("process_name", "")).strip().lower()
        kw = str(payload.get("keyword", "")).strip()
        blocked = bool(payload.get("blocked", True))
        if not label or (not proc and not kw):
            raise ValueError("名称以及进程名/关键词至少提供一项。")
        slug = make_target_slug(proc or label)

        def _mut_add(cfg: Any) -> None:
            targets = cfg.security.self_harness_guard.targets
            if slug in targets:
                r = targets[slug]
                r.label = label
                if proc and proc not in [p.lower() for p in r.processes]:
                    r.processes.append(proc)
                if kw and kw.lower() not in [k.lower() for k in r.keywords]:
                    r.keywords.append(kw)
                r.blocked = blocked
                r.allow_until = None
            else:
                targets[slug] = HarnessTargetRule(
                    label=label,
                    blocked=blocked,
                    allow_until=None,
                    processes=[proc] if proc else [],
                    keywords=[kw] if kw else [],
                    auto_detected=False,
                )

        cm.update(_mut_add)
        return build_state(cm, ks, audit)

    if cmd == "remove-harness":
        target = str(payload.get("target", ""))
        cm.update(lambda cfg: cfg.security.self_harness_guard.targets.pop(target, None))
        return build_state(cm, ks, audit)

    if cmd == "update-settings":
        def _mut_set(cfg: Any) -> None:
            ocr_engine = payload.get("ocr_engine")
            if ocr_engine in {"auto", "winrt", "rapidocr", "disabled"}:
                cfg.ocr.engine = ocr_engine
                cfg.ocr.enabled = ocr_engine != "disabled"
            diff_pct = payload.get("change_threshold_pct")
            if diff_pct is not None:
                cfg.frame_diff.change_threshold_pct = max(0.01, min(5.0, float(diff_pct)))
            add_proc = str(payload.get("add_process") or "").strip().lower()
            if add_proc and add_proc not in [p.lower() for p in cfg.security.blocked_processes]:
                cfg.security.blocked_processes.append(add_proc)
            rm_proc = str(payload.get("remove_process") or "").strip().lower()
            if rm_proc:
                cfg.security.blocked_processes = [
                    p for p in cfg.security.blocked_processes if p.lower() != rm_proc
                ]
            add_kw = str(payload.get("add_keyword") or "").strip()
            if add_kw and add_kw.lower() not in [k.lower() for k in cfg.security.blocked_title_keywords]:
                cfg.security.blocked_title_keywords.append(add_kw)
            rm_kw = str(payload.get("remove_keyword") or "").strip().lower()
            if rm_kw:
                cfg.security.blocked_title_keywords = [
                    k for k in cfg.security.blocked_title_keywords if k.lower() != rm_kw
                ]

        cm.update(_mut_set)
        return build_state(cm, ks, audit)

    if cmd == "list-running-apps":
        from win_uia_mcp.perception.windows import list_windows

        cfg = cm.get()
        existing_procs = {
            p.strip().lower()
            for r in cfg.security.self_harness_guard.targets.values()
            for p in r.processes
        }
        skip_shell = {
            "explorer.exe",
            "nvidia overlay.exe",
            "textinputhost.exe",
            "shellexperiencehost.exe",
        }
        wins = list_windows(only_visible=True, security_guard=None)
        seen: dict[str, dict[str, Any]] = {}
        for w in wins:
            proc = (w.process_name or "").strip()
            low = proc.lower()
            if not low or low in skip_shell or low in seen:
                continue
            stem = proc[:-4] if low.endswith(".exe") else proc
            seen[low] = {
                "process_name": proc,
                "label": stem,
                "sample_title": (w.title or "")[:50],
                "already_guarded": low in existing_procs,
            }
        return {"running_apps": list(seen.values())}

    raise ValueError(f"Unknown command: {cmd}")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        sys.stderr.write("Usage: python -m win_uia_mcp.control_cli <cmd> [json-payload]\n")
        return 2
    cmd = args[0]
    payload: dict[str, Any] = {}
    if len(args) >= 2 and args[1].strip():
        payload = json.loads(args[1])
    elif not sys.stdin.isatty():
        # Read raw UTF-8 bytes directly so Windows GBK codepages never corrupt Chinese paths
        raw = sys.stdin.buffer.read().decode("utf-8", errors="strict").strip()
        if raw:
            payload = json.loads(raw)

    config_path = payload.pop("config_path", None) if isinstance(payload, dict) else None
    try:
        result = handle_command(cmd, payload, config_path=config_path)
        # ensure_ascii=True emits pure 7-bit \uXXXX JSON — immune to any Windows locale/codepage
        sys.stdout.buffer.write(
            (json.dumps({"ok": True, "data": result}, ensure_ascii=True) + "\n").encode("ascii")
        )
        sys.stdout.buffer.flush()
        return 0
    except Exception as exc:
        sys.stdout.buffer.write(
            (json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=True) + "\n").encode("ascii")
        )
        sys.stdout.buffer.flush()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

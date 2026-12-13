"""Configuration loading, mtime hot-reloading, and atomic GUI-safe persistence."""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

logger = logging.getLogger(__name__)


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    default_transport: str = "stdio"
    log_level: str = "INFO"


@dataclass
class HarnessTargetRule:
    label: str
    blocked: bool = True
    allow_until: float | None = None
    processes: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    auto_detected: bool = False

    def is_currently_blocked(self, now: float | None = None) -> bool:
        if not self.blocked:
            return False
        if self.allow_until is not None:
            ts = time.time() if now is None else now
            if ts < self.allow_until:
                return False
        return True

    def temp_remaining_sec(self, now: float | None = None) -> int:
        if self.allow_until is None:
            return 0
        ts = time.time() if now is None else now
        rem = int(round(self.allow_until - ts))
        return max(0, rem)


def default_harness_targets() -> dict[str, HarnessTargetRule]:
    return {
        "dsh": HarnessTargetRule(
            label="DSH (DeepSeek Harness)",
            blocked=True,
            allow_until=None,
            processes=["deepseek harness.exe", "deepseek-harness.exe", "dsh.exe"],
            keywords=["deepseek harness", "dsh"],
        ),
        "antigravity": HarnessTargetRule(
            label="Antigravity",
            blocked=True,
            allow_until=None,
            processes=["antigravity.exe"],
            keywords=["antigravity"],
        ),
        "astrbot": HarnessTargetRule(
            label="AstrBot (阿深)",
            blocked=True,
            allow_until=None,
            processes=["astrbot.exe"],
            keywords=["astrbot"],
        ),
        "napcat": HarnessTargetRule(
            label="NapCat",
            blocked=True,
            allow_until=None,
            processes=["napcat.exe"],
            keywords=["napcat"],
        ),
    }


@dataclass
class SelfHarnessGuardConfig:
    block_self_harnesses: bool = True
    auto_detect_parent_host: bool = True
    targets: dict[str, HarnessTargetRule] = field(default_factory=default_harness_targets)
    # Legacy flat lists retained for backwards compatibility with hand-edited configs
    harness_processes: list[str] = field(default_factory=list)
    harness_title_keywords: list[str] = field(default_factory=list)


@dataclass
class EmergencyHotkeyConfig:
    enabled: bool = True
    modifiers: list[str] = field(default_factory=lambda: ["ctrl", "alt"])
    key: str = "f12"
    resume_key: str = "esc"
    allow_hotkey_resume: bool = True
    state_file: str = "logs/killswitch.flag"


@dataclass
class AuditLogConfig:
    enabled: bool = True
    path: str = "logs/audit.log"
    max_bytes: int = 5 * 1024 * 1024
    backup_count: int = 5
    redact_typed_text: bool = True


@dataclass
class ApprovalConfig:
    mode: str = "auto"  # auto | confirm_actions | strict
    timeout_sec: int = 30
    snooze_until: float | None = None
    allow_key: str = "Enter"
    snooze_key: str = "5"
    deny_key: str = "Esc"
    sound_enabled: bool = True

    def snooze_remaining_sec(self, now: float | None = None) -> int:
        if self.snooze_until is None:
            return 0
        ts = time.time() if now is None else now
        return max(0, int(round(self.snooze_until - ts)))

    def requires_approval(self, tool_name: str, now: float | None = None) -> bool:
        m = (self.mode or "auto").strip().lower()
        if m == "auto":
            return False
        if self.snooze_remaining_sec(now) > 0:
            return False
        write_tools = {"win_click", "win_type", "win_hotkey", "win_scroll", "win_batch"}
        strict_extra = {"win_focus_window", "win_screenshot"}
        if m == "confirm_actions":
            return tool_name in write_tools
        if m == "strict":
            return tool_name in write_tools or tool_name in strict_extra
        return False


@dataclass
class SecurityConfig:
    blocked_processes: list[str] = field(
        default_factory=lambda: [
            "keepass.exe",
            "keepassxc.exe",
            "1password.exe",
            "bitwarden.exe",
            "enpass.exe",
            "lastpass.exe",
            "consent.exe",
            "regedit.exe",
            "credwiz.exe",
            "taskmgr.exe",
        ]
    )
    blocked_title_keywords: list[str] = field(
        default_factory=lambda: [
            "密码",
            "password",
            "1password",
            "bitwarden",
            "keepass",
            "银行",
            "网银",
            "支付宝",
            "微信支付",
            "收银台",
            "付款",
            "支付",
            "凭据管理器",
            "credential manager",
            "注册表编辑器",
            "registry editor",
            "用户账户控制",
            "user account control",
        ]
    )
    self_harness_guard: SelfHarnessGuardConfig = field(
        default_factory=SelfHarnessGuardConfig
    )
    emergency_hotkey: EmergencyHotkeyConfig = field(
        default_factory=EmergencyHotkeyConfig
    )
    audit_log: AuditLogConfig = field(default_factory=AuditLogConfig)
    approval: ApprovalConfig = field(default_factory=ApprovalConfig)


@dataclass
class UiaConfig:
    default_max_depth: int = 8
    default_max_nodes: int = 150
    sparse_node_threshold: int = 5
    search_timeout_sec: float = 1.5
    tree_time_budget_sec: float = 5.0
    snapshot_ttl_sec: float = 300.0


@dataclass
class FrameDiffConfig:
    enabled: bool = True
    thumb_width: int = 320
    post_action_delay_ms: int = 120
    pixel_delta_threshold: int = 15
    change_threshold_pct: float = 0.05


@dataclass
class OcrConfig:
    enabled: bool = True
    engine: str = "auto"
    min_confidence: float = 0.5
    max_results: int = 150
    max_width: int = 1280


@dataclass
class ScreenshotConfig:
    default_max_width: int = 1280
    default_quality: int = 75
    default_annotate: bool = True
    grid_step: int = 100
    save_dir: str = "logs/screenshots"


@dataclass
class AppConfig:
    server: ServerConfig = field(default_factory=ServerConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)
    uia: UiaConfig = field(default_factory=UiaConfig)
    frame_diff: FrameDiffConfig = field(default_factory=FrameDiffConfig)
    ocr: OcrConfig = field(default_factory=OcrConfig)
    screenshot: ScreenshotConfig = field(default_factory=ScreenshotConfig)


def _merge_dataclass(cls: type, data: dict[str, Any] | None) -> Any:
    if not isinstance(data, dict):
        return cls()
    defaults = cls()
    kwargs: dict[str, Any] = {}
    for key in defaults.__dataclass_fields__:
        if key in data and data[key] is not None:
            kwargs[key] = data[key]
    return cls(**kwargs)


def _parse_self_harness_guard(raw: dict[str, Any] | None) -> SelfHarnessGuardConfig:
    if not isinstance(raw, dict):
        return SelfHarnessGuardConfig()

    block_all = bool(raw.get("block_self_harnesses", True))
    auto_detect = bool(raw.get("auto_detect_parent_host", True))
    legacy_procs = list(raw.get("harness_processes") or [])
    legacy_kws = list(raw.get("harness_title_keywords") or [])

    raw_targets = raw.get("targets")
    defaults = default_harness_targets()
    if isinstance(raw_targets, dict):
        parsed_targets: dict[str, HarnessTargetRule] = {}
        for key, item in raw_targets.items():
            if not isinstance(item, dict):
                continue
            default_item = defaults.get(key)
            label = str(item.get("label") or (default_item.label if default_item else key))
            blocked = bool(item.get("blocked", True))
            allow_until_raw = item.get("allow_until")
            allow_until = float(allow_until_raw) if allow_until_raw is not None else None
            procs = list(
                item.get(
                    "processes",
                    default_item.processes if default_item else [],
                )
            )
            kws = list(
                item.get(
                    "keywords",
                    default_item.keywords if default_item else [],
                )
            )
            auto_det = bool(item.get("auto_detected", False))
            parsed_targets[str(key)] = HarnessTargetRule(
                label=label,
                blocked=blocked,
                allow_until=allow_until,
                processes=procs,
                keywords=kws,
                auto_detected=auto_det,
            )
        targets = parsed_targets
    else:
        targets = defaults

    return SelfHarnessGuardConfig(
        block_self_harnesses=block_all,
        auto_detect_parent_host=auto_detect,
        targets=targets,
        harness_processes=legacy_procs,
        harness_title_keywords=legacy_kws,
    )


def parse_config(raw: dict[str, Any] | None) -> AppConfig:
    if not isinstance(raw, dict):
        return AppConfig()

    sec_raw = raw.get("security") or {}
    sec = SecurityConfig(
        blocked_processes=list(
            sec_raw.get("blocked_processes", SecurityConfig().blocked_processes)
        ),
        blocked_title_keywords=list(
            sec_raw.get(
                "blocked_title_keywords", SecurityConfig().blocked_title_keywords
            )
        ),
        self_harness_guard=_parse_self_harness_guard(sec_raw.get("self_harness_guard")),
        emergency_hotkey=_merge_dataclass(
            EmergencyHotkeyConfig, sec_raw.get("emergency_hotkey")
        ),
        audit_log=_merge_dataclass(AuditLogConfig, sec_raw.get("audit_log")),
        approval=_merge_dataclass(ApprovalConfig, sec_raw.get("approval")),
    )

    return AppConfig(
        server=_merge_dataclass(ServerConfig, raw.get("server")),
        security=sec,
        uia=_merge_dataclass(UiaConfig, raw.get("uia")),
        frame_diff=_merge_dataclass(FrameDiffConfig, raw.get("frame_diff")),
        ocr=_merge_dataclass(OcrConfig, raw.get("ocr")),
        screenshot=_merge_dataclass(ScreenshotConfig, raw.get("screenshot")),
    )


def serialize_config(cfg: AppConfig) -> dict[str, Any]:
    targets_dict: dict[str, Any] = {}
    for k, rule in cfg.security.self_harness_guard.targets.items():
        entry: dict[str, Any] = {
            "label": rule.label,
            "blocked": bool(rule.blocked),
            "processes": list(rule.processes),
            "keywords": list(rule.keywords),
        }
        if rule.auto_detected:
            entry["auto_detected"] = True
        if rule.allow_until is not None and rule.allow_until > time.time():
            entry["allow_until"] = round(rule.allow_until, 1)
        else:
            entry["allow_until"] = None
        targets_dict[k] = entry

    return {
        "server": {
            "host": cfg.server.host,
            "port": cfg.server.port,
            "default_transport": cfg.server.default_transport,
            "log_level": cfg.server.log_level,
        },
        "security": {
            "blocked_processes": list(cfg.security.blocked_processes),
            "blocked_title_keywords": list(cfg.security.blocked_title_keywords),
            "self_harness_guard": {
                "block_self_harnesses": bool(cfg.security.self_harness_guard.block_self_harnesses),
                "auto_detect_parent_host": bool(cfg.security.self_harness_guard.auto_detect_parent_host),
                "targets": targets_dict,
                **(
                    {"harness_processes": list(cfg.security.self_harness_guard.harness_processes)}
                    if cfg.security.self_harness_guard.harness_processes
                    else {}
                ),
                **(
                    {"harness_title_keywords": list(cfg.security.self_harness_guard.harness_title_keywords)}
                    if cfg.security.self_harness_guard.harness_title_keywords
                    else {}
                ),
            },
            "emergency_hotkey": {
                "enabled": cfg.security.emergency_hotkey.enabled,
                "modifiers": list(cfg.security.emergency_hotkey.modifiers),
                "key": cfg.security.emergency_hotkey.key,
                "resume_key": cfg.security.emergency_hotkey.resume_key,
                "allow_hotkey_resume": cfg.security.emergency_hotkey.allow_hotkey_resume,
                "state_file": cfg.security.emergency_hotkey.state_file,
            },
            "audit_log": {
                "enabled": cfg.security.audit_log.enabled,
                "path": cfg.security.audit_log.path,
                "max_bytes": cfg.security.audit_log.max_bytes,
                "backup_count": cfg.security.audit_log.backup_count,
                "redact_typed_text": cfg.security.audit_log.redact_typed_text,
            },
            "approval": {
                "mode": cfg.security.approval.mode,
                "timeout_sec": cfg.security.approval.timeout_sec,
                "snooze_until": (
                    round(cfg.security.approval.snooze_until, 1)
                    if cfg.security.approval.snooze_until is not None
                    and cfg.security.approval.snooze_until > time.time()
                    else None
                ),
                "allow_key": cfg.security.approval.allow_key,
                "snooze_key": cfg.security.approval.snooze_key,
                "deny_key": cfg.security.approval.deny_key,
                "sound_enabled": bool(cfg.security.approval.sound_enabled),
            },
        },
        "uia": {
            "default_max_depth": cfg.uia.default_max_depth,
            "default_max_nodes": cfg.uia.default_max_nodes,
            "sparse_node_threshold": cfg.uia.sparse_node_threshold,
            "search_timeout_sec": cfg.uia.search_timeout_sec,
            "tree_time_budget_sec": cfg.uia.tree_time_budget_sec,
            "snapshot_ttl_sec": cfg.uia.snapshot_ttl_sec,
        },
        "frame_diff": {
            "enabled": cfg.frame_diff.enabled,
            "thumb_width": cfg.frame_diff.thumb_width,
            "post_action_delay_ms": cfg.frame_diff.post_action_delay_ms,
            "pixel_delta_threshold": cfg.frame_diff.pixel_delta_threshold,
            "change_threshold_pct": cfg.frame_diff.change_threshold_pct,
        },
        "ocr": {
            "enabled": cfg.ocr.enabled,
            "engine": cfg.ocr.engine,
            "min_confidence": cfg.ocr.min_confidence,
            "max_results": cfg.ocr.max_results,
            "max_width": cfg.ocr.max_width,
        },
        "screenshot": {
            "default_max_width": cfg.screenshot.default_max_width,
            "default_quality": cfg.screenshot.default_quality,
            "default_annotate": cfg.screenshot.default_annotate,
            "grid_step": cfg.screenshot.grid_step,
            "save_dir": cfg.screenshot.save_dir,
        },
    }


def find_default_config_path() -> Path:
    env_path = os.environ.get("WIN_UIA_MCP_CONFIG")
    if env_path:
        return Path(env_path).expanduser().resolve()

    cwd_candidate = Path.cwd() / "config.yaml"
    if cwd_candidate.exists():
        return cwd_candidate.resolve()

    repo_root = Path(__file__).resolve().parents[2]
    repo_candidate = repo_root / "config.yaml"
    if repo_candidate.exists():
        return repo_candidate.resolve()

    return cwd_candidate.resolve()


class ConfigManager:
    """Thread-safe YAML configuration loader with mtime hot-reload and atomic saves."""

    def __init__(self, config_path: Path | str | None = None) -> None:
        self._lock = threading.RLock()
        self.config_path: Path = (
            Path(config_path).expanduser().resolve()
            if config_path
            else find_default_config_path()
        )
        self.base_dir: Path = self.config_path.parent
        self._mtime_ns: int = -1
        self._config: AppConfig = AppConfig()
        self.reload(force=True)

    def resolve_path(self, relative_or_abs: str | Path) -> Path:
        p = Path(relative_or_abs)
        if p.is_absolute():
            return p
        return (self.base_dir / p).resolve()

    def reload(self, force: bool = False) -> AppConfig:
        with self._lock:
            if not self.config_path.exists():
                if force:
                    self._config = AppConfig()
                    self._mtime_ns = -1
                return self._config

            try:
                stat = self.config_path.stat()
            except OSError:
                return self._config

            if not force and stat.st_mtime_ns == self._mtime_ns:
                return self._config

            try:
                with self.config_path.open("r", encoding="utf-8") as fh:
                    raw = yaml.safe_load(fh)
                self._config = parse_config(raw)
                self._mtime_ns = stat.st_mtime_ns
            except Exception as exc:
                logger.warning(
                    "Failed to reload config %s (keeping previous): %s",
                    self.config_path,
                    exc,
                )
            return self._config

    def get(self) -> AppConfig:
        return self.reload(force=False)

    def update(self, mutator: Callable[[AppConfig], None]) -> AppConfig:
        """Reload latest config, apply mutator in-place, and atomically write config.yaml."""
        with self._lock:
            cfg = self.reload(force=False)
            mutator(cfg)
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            serialized = yaml.safe_dump(
                serialize_config(cfg),
                allow_unicode=True,
                sort_keys=False,
                default_flow_style=False,
            )
            fd, tmp_name = tempfile.mkstemp(
                prefix=".config.", suffix=".tmp", dir=str(self.config_path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(serialized)
                os.replace(tmp_name, self.config_path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            try:
                self._mtime_ns = self.config_path.stat().st_mtime_ns
            except OSError:
                pass
            self._config = cfg
            return cfg

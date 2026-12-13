"""Local rotating JSONL audit log with automatic redaction of typed text."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from win_uia_mcp.config import ConfigManager


SENSITIVE_ARG_KEYS = {"text", "password", "secret", "token"}


class AuditLogger:
    """Writes structured JSONL audit records to a rotating file."""

    def __init__(self, config_manager: ConfigManager) -> None:
        self._config_manager = config_manager
        self._logger: logging.Logger | None = None
        self._handler_path: Path | None = None

    def _ensure_logger(self) -> logging.Logger | None:
        cfg = self._config_manager.get().security.audit_log
        if not cfg.enabled:
            return None

        target_path = self._config_manager.resolve_path(cfg.path)
        if self._logger is not None and self._handler_path == target_path:
            return self._logger

        target_path.parent.mkdir(parents=True, exist_ok=True)
        audit_logger = logging.getLogger(f"win_uia_mcp.audit.{id(self)}")
        audit_logger.setLevel(logging.INFO)
        audit_logger.propagate = False
        for h in list(audit_logger.handlers):
            audit_logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass

        handler = RotatingFileHandler(
            filename=str(target_path),
            maxBytes=cfg.max_bytes,
            backupCount=cfg.backup_count,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        audit_logger.addHandler(handler)
        self._logger = audit_logger
        self._handler_path = target_path
        return self._logger

    def _sanitize_value(self, value: Any, redact: bool) -> Any:
        if isinstance(value, dict):
            out: dict[str, Any] = {}
            for k, v in value.items():
                if redact and str(k).lower() in SENSITIVE_ARG_KEYS and isinstance(v, str):
                    out[k] = f"[REDACTED len={len(v)}]"
                else:
                    out[k] = self._sanitize_value(v, redact)
            return out
        if isinstance(value, list):
            return [self._sanitize_value(item, redact) for item in value]
        return value

    def sanitize_args(self, args: dict[str, Any]) -> dict[str, Any]:
        redact = self._config_manager.get().security.audit_log.redact_typed_text
        return self._sanitize_value(args, redact)

    def record(
        self,
        tool: str,
        args: dict[str, Any],
        status: str,
        duration_ms: float,
        target_hwnd: int | None = None,
        target_process: str | None = None,
        target_title: str | None = None,
        summary: str = "",
    ) -> None:
        audit_logger = self._ensure_logger()
        if audit_logger is None:
            return

        entry = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "tool": tool,
            "args": self.sanitize_args(args),
            "status": status,
            "duration_ms": round(duration_ms, 1),
            "target": {
                "hwnd": target_hwnd,
                "process": target_process or "",
                "title": (target_title or "")[:120],
            },
            "summary": summary[:300],
        }
        try:
            audit_logger.info(json.dumps(entry, ensure_ascii=False))
        except Exception:
            pass

    def _read_all_entries(self, max_lines: int = 500) -> list[dict[str, Any]]:
        cfg = self._config_manager.get().security.audit_log
        target_path = self._config_manager.resolve_path(cfg.path)
        if not target_path.exists():
            return []
        try:
            lines = target_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return []
        entries: list[dict[str, Any]] = []
        for raw in lines[-max_lines:]:
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    entries.append(obj)
            except json.JSONDecodeError:
                continue
        return entries

    def read_recent(self, limit: int = 30) -> list[dict[str, Any]]:
        entries = self._read_all_entries(max_lines=max(limit, 100))
        return list(reversed(entries[-limit:]))

    def compute_stats(self) -> dict[str, Any]:
        entries = self._read_all_entries(max_lines=500)
        l1_count = 0
        l2_count = 0
        l3_count = 0
        action_count = 0
        blocked_count = 0
        uia_durations: list[float] = []
        ocr_durations: list[float] = []

        for e in entries:
            tool = str(e.get("tool", ""))
            status = str(e.get("status", ""))
            dur = float(e.get("duration_ms", 0.0) or 0.0)
            summary = str(e.get("summary", ""))

            if status in {"blocked", "killswitch"}:
                blocked_count += 1
            if tool == "win_ui_tree":
                l1_count += 1
                if dur > 0:
                    uia_durations.append(dur)
                if "[AUTO_OCR_FALLBACK]" in summary:
                    l2_count += 1
            elif tool == "win_ocr_scan":
                l2_count += 1
                if dur > 0:
                    ocr_durations.append(dur)
            elif tool == "win_screenshot":
                l3_count += 1
            elif tool in {"win_click", "win_type", "win_hotkey", "win_scroll", "win_batch"}:
                action_count += 1

        saved_screenshots = l1_count + l2_count + action_count
        return {
            "total_calls": len(entries),
            "l1_uia_calls": l1_count,
            "l2_ocr_calls": l2_count,
            "l3_screenshot_calls": l3_count,
            "action_calls": action_count,
            "blocked_calls": blocked_count,
            "avg_uia_ms": round(sum(uia_durations) / len(uia_durations), 1) if uia_durations else 0.0,
            "avg_ocr_ms": round(sum(ocr_durations) / len(ocr_durations), 1) if ocr_durations else 0.0,
            "saved_screenshots": saved_screenshots,
            "estimated_saved_tokens": saved_screenshots * 1200,
        }

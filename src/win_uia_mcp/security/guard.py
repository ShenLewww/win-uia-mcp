"""Sensitive window/process blacklist and granular self-harness guard with auto-relock."""

from __future__ import annotations

import time
from pathlib import Path

from win_uia_mcp.config import ConfigManager


class SecurityBlockedError(PermissionError):
    """Raised when a target window or process violates security guardrails."""


# Generic host/container processes (browsers, terminals, runtimes) where a guarded
# web/CLI harness (e.g. AstrBot WebUI, DSH Web) may legitimately live inside a tab.
# For standalone apps like notepad.exe, process-backed harness rules must NOT match
# solely because the user happened to open a file with "Antigravity" in its title.
_CONTAINER_HOST_PROCESSES: frozenset[str] = frozenset(
    {
        "chrome.exe",
        "msedge.exe",
        "firefox.exe",
        "brave.exe",
        "opera.exe",
        "vivaldi.exe",
        "arc.exe",
        "electron.exe",
        "msedgewebview2.exe",
        "python.exe",
        "pythonw.exe",
        "node.exe",
        "cmd.exe",
        "powershell.exe",
        "pwsh.exe",
        "windowsterminal.exe",
        "wt.exe",
        "conhost.exe",
    }
)


def _normalize_proc(name: str) -> str:
    if not name:
        return ""
    return Path(name.strip()).name.lower()


def _proc_matches(proc: str, proc_stem: str, pattern: str) -> bool:
    if not proc:
        return False
    p = _normalize_proc(pattern)
    p_stem = p[:-4] if p.endswith(".exe") else p
    return proc == p or proc_stem == p_stem


def _find_matching_proc(proc: str, proc_stem: str, patterns: list[str]) -> str | None:
    for pattern in patterns:
        if _proc_matches(proc, proc_stem, pattern):
            return pattern
    return None


def _find_matching_keyword(title_lower: str, keywords: list[str]) -> str | None:
    if not title_lower:
        return None
    for kw in keywords:
        kw_norm = kw.strip().lower()
        if kw_norm and kw_norm in title_lower:
            return kw
    return None


class SecurityGuard:
    """Enforces sensitive-window blacklists and per-harness toggleable guards with hot-reload."""

    def __init__(self, config_manager: ConfigManager) -> None:
        self._config_manager = config_manager

    def evaluate(self, title: str = "", process_name: str = "") -> tuple[bool, str]:
        """Return (is_blocked, detailed_reason)."""
        cfg = self._config_manager.get().security
        proc = _normalize_proc(process_name)
        proc_stem = proc[:-4] if proc.endswith(".exe") else proc
        title_lower = (title or "").lower()
        proc_disp = process_name or "unknown"

        # 1. Core sensitive processes (always blocked)
        hit_proc = _find_matching_proc(proc, proc_stem, cfg.blocked_processes)
        if hit_proc is not None:
            return (
                True,
                f"安全拦截：进程 '{proc_disp}' 命中敏感进程黑名单规则 '{hit_proc}'。",
            )

        # 2. Core sensitive title keywords (always blocked)
        hit_kw = _find_matching_keyword(title_lower, cfg.blocked_title_keywords)
        if hit_kw is not None:
            return (
                True,
                f"安全拦截：窗口（进程 '{proc_disp}'）标题命中敏感关键词规则 '{hit_kw}'，禁止读取或操控。",
            )

        # 3. Granular self-harness guard (per-target toggles + temporary countdown auto-relock)
        #    Process-first matching:
        #    - If a rule specifies `processes`, matching `processes` always triggers regardless of title.
        #    - `keywords` on a process-backed rule only apply as a supplement when the window is a
        #      generic container/browser/terminal or has no resolvable process name, preventing false
        #      positives on e.g. Notepad editing a note titled "Antigravity".
        #    - If a rule has ONLY `keywords` (no `processes`), title keyword matching applies directly.
        harness = cfg.self_harness_guard
        if harness.block_self_harnesses:
            now = time.time()
            is_container_or_unknown = (not proc) or (proc in _CONTAINER_HOST_PROCESSES)
            matched_target_keys: set[str] = set()

            for key, rule in harness.targets.items():
                matched_proc = _find_matching_proc(proc, proc_stem, rule.processes)
                matched_kw: str | None = None
                if matched_proc is None:
                    has_proc_rules = any(p.strip() for p in rule.processes)
                    if (not has_proc_rules) or is_container_or_unknown:
                        matched_kw = _find_matching_keyword(title_lower, rule.keywords)

                if matched_proc is not None or matched_kw is not None:
                    matched_target_keys.add(key)
                    if rule.is_currently_blocked(now):
                        if matched_proc is not None:
                            rule_detail = f"进程 '{proc_disp}' 命中规则 '{matched_proc}'"
                        elif not proc:
                            rule_detail = f"未知进程窗口标题命中关键词 '{matched_kw}'"
                        elif proc in _CONTAINER_HOST_PROCESSES:
                            rule_detail = f"容器/浏览器进程 '{proc_disp}' 标题命中关键词 '{matched_kw}'"
                        else:
                            rule_detail = f"标题命中关键词 '{matched_kw}'"
                        return (
                            True,
                            f"安全拦截：目标属于受保护的 Harness「{rule.label}」（{rule_detail}）。"
                            "如需放行，请在控制面板中临时或永久解锁该宿主开关。",
                        )

            # Backwards compatibility for any custom legacy flat lists not matched by a target
            if not matched_target_keys:
                legacy_proc = _find_matching_proc(proc, proc_stem, harness.harness_processes)
                if legacy_proc is not None:
                    return (
                        True,
                        f"安全拦截：进程 '{proc_disp}' 命中 self_harness_guard 进程规则 '{legacy_proc}'。",
                    )
                if is_container_or_unknown or not harness.harness_processes:
                    legacy_kw = _find_matching_keyword(title_lower, harness.harness_title_keywords)
                    if legacy_kw is not None:
                        return (
                            True,
                            f"安全拦截：窗口（进程 '{proc_disp}'）标题命中 self_harness_guard 关键词 '{legacy_kw}'。",
                        )

        return (False, "")

    def check_or_raise(self, title: str = "", process_name: str = "") -> None:
        blocked, reason = self.evaluate(title=title, process_name=process_name)
        if blocked:
            raise SecurityBlockedError(reason)

"""Layer 1 perception: ultra-compact Windows UI Automation node tree."""

from __future__ import annotations

import time
from dataclasses import dataclass

import uiautomation as auto

from win_uia_mcp.config import UiaConfig
from win_uia_mcp.perception.windows import WindowInfo
from win_uia_mcp.state import SnapshotStore, UIElementNode

# Interactive UIA control types worth exposing directly to the model
INTERACTIVE_CONTROL_TYPES = {
    "Button",
    "Edit",
    "ComboBox",
    "CheckBox",
    "RadioButton",
    "MenuItem",
    "TabItem",
    "ListItem",
    "TreeItem",
    "Hyperlink",
    "Slider",
    "Spinner",
    "Document",
    "DataItem",
    "SplitButton",
    "Calendar",
}

# Controls that may carry useful read-only text even when interactive_only=True
READOUT_CONTROL_TYPES = {
    "Text",
    "StatusBar",
}

# Pure layout containers collapsed transparently during traversal
LAYOUT_CONTAINERS = {
    "Window",
    "Pane",
    "Group",
    "Custom",
    "ToolBar",
    "MenuBar",
    "Menu",
    "Tab",
    "List",
    "Tree",
    "Table",
    "DataGrid",
    "Header",
    "ScrollBar",
    "TitleBar",
    "Separator",
    "Thumb",
    "ToolTip",
}

# Controls whose value/toggle state is compact and informative
VALUE_CONTROL_TYPES = {"Edit", "ComboBox", "Document", "Slider", "Spinner"}
TOGGLE_CONTROL_TYPES = {"CheckBox", "RadioButton"}


@dataclass
class UiaTreeResult:
    window: WindowInfo
    nodes: list[UIElementNode]
    text: str
    truncated: bool
    timed_out: bool
    sparse_hint: bool


def _is_pua_only(s: str) -> bool:
    """Return True if string consists solely of Unicode Private Use Area icon glyphs (Segoe Fluent Icons etc.)."""
    stripped = "".join(s.split())
    if not stripped:
        return True
    return all(
        (0xE000 <= ord(ch) <= 0xF8FF)
        or (0xF0000 <= ord(ch) <= 0xFFFFD)
        or (0x100000 <= ord(ch) <= 0x10FFFD)
        for ch in stripped
    )


def _clean_text(s: str, max_len: int = 60) -> str:
    if not s:
        return ""
    cleaned = " ".join(s.replace("\r", " ").replace("\n", " ").split())
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1] + "…"
    return cleaned


def _short_type(control_type_name: str) -> str:
    if control_type_name.endswith("Control"):
        return control_type_name[:-7]
    return control_type_name or "Unknown"


def _extract_compact_value(ctrl: auto.Control, short_type: str) -> str:
    try:
        if short_type in TOGGLE_CONTROL_TYPES:
            pat = ctrl.GetTogglePattern()
            if pat is not None:
                state = pat.ToggleState
                return "checked" if state == 1 else ("indeterminate" if state == 2 else "unchecked")
        if short_type in VALUE_CONTROL_TYPES:
            pat = ctrl.GetValuePattern()
            if pat is not None:
                val = pat.Value
                if val:
                    return _clean_text(str(val), max_len=40)
    except Exception:
        pass
    return ""


def _safe_rect(ctrl: auto.Control) -> tuple[int, int, int, int] | None:
    try:
        r = ctrl.BoundingRectangle
        if r is None:
            return None
        l, t, ri, b = int(r.left), int(r.top), int(r.right), int(r.bottom)
        if ri <= l or b <= t:
            return None
        return (l, t, ri, b)
    except Exception:
        return None


def _is_offscreen(ctrl: auto.Control) -> bool:
    try:
        return bool(ctrl.IsOffscreen)
    except Exception:
        return False


def _intersects(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def scan_ui_tree(
    window: WindowInfo,
    store: SnapshotStore,
    cfg: UiaConfig,
    query: str | None = None,
    max_depth: int | None = None,
    max_nodes: int | None = None,
    interactive_only: bool = True,
) -> UiaTreeResult:
    """Walk the target window's UIA tree, collapsing layout containers into compact lines."""
    effective_depth = max(1, min(int(max_depth or cfg.default_max_depth), 20))
    effective_max_nodes = max(1, min(int(max_nodes or cfg.default_max_nodes), 500))
    query_norm = (query or "").strip().lower()
    deadline = time.monotonic() + cfg.tree_time_budget_sec

    root = auto.ControlFromHandle(window.hwnd)
    if root is None:
        raise RuntimeError(f"无法获取窗口 hwnd={window.hwnd} 的 UIA 根节点。")

    win_rect = window.rect
    has_win_rect = (win_rect[2] > win_rect[0]) and (win_rect[3] > win_rect[1])

    nodes: list[UIElementNode] = []
    truncated = False
    timed_out = False
    next_id = 1

    def _walk(ctrl: auto.Control, depth: int, ancestor_text: str, inside_named_leaf_btn: bool) -> None:
        nonlocal next_id, truncated, timed_out
        if truncated or timed_out:
            return
        if time.monotonic() > deadline:
            timed_out = True
            return
        if depth > effective_depth:
            return

        try:
            children = ctrl.GetChildren()
        except Exception:
            return

        for child in children:
            if truncated or timed_out:
                return
            if time.monotonic() > deadline:
                timed_out = True
                return

            try:
                ctype_raw = child.ControlTypeName or ""
                ctype = _short_type(ctype_raw)
            except Exception:
                continue

            # Skip offscreen subtrees unless container might hold visible children
            offscreen = _is_offscreen(child)
            rect = _safe_rect(child)
            if offscreen and ctype not in LAYOUT_CONTAINERS:
                continue

            try:
                name_raw = child.Name or ""
            except Exception:
                name_raw = ""
            name = _clean_text(name_raw, max_len=60)

            try:
                auto_id = (child.AutomationId or "").strip()
            except Exception:
                auto_id = ""

            is_interactive = ctype in INTERACTIVE_CONTROL_TYPES
            is_readout = ctype in READOUT_CONTROL_TYPES

            should_emit = False
            if rect is not None and (not has_win_rect or _intersects(rect, win_rect)):
                if is_interactive:
                    # Keep interactive controls if they have a name, automation_id, or are editable inputs
                    if name or auto_id or ctype in {"Edit", "Document", "ComboBox", "Slider", "Spinner"}:
                        should_emit = True
                elif is_readout and name and not _is_pua_only(name):
                    # Deduplicate inner TextControl inside already-named Button/MenuItem/Hyperlink or repeating ancestor
                    if not inside_named_leaf_btn and not (
                        ancestor_text and name.lower() == ancestor_text.lower()
                    ):
                        should_emit = True
                elif not interactive_only and name and not _is_pua_only(name) and ctype not in {"ScrollBar", "Separator", "Thumb"}:
                    should_emit = True

            emitted_text = ancestor_text
            if should_emit and rect is not None:
                val = _extract_compact_value(child, ctype) if (is_interactive or ctype in VALUE_CONTROL_TYPES) else ""
                if query_norm:
                    haystack = f"{ctype} {name} {val} {auto_id}".lower()
                    matched = query_norm in haystack
                else:
                    matched = True

                if matched:
                    if len(nodes) >= effective_max_nodes:
                        truncated = True
                        return
                    cx = (rect[0] + rect[2]) // 2
                    cy = (rect[1] + rect[3]) // 2
                    nodes.append(
                        UIElementNode(
                            node_id=next_id,
                            control_type=ctype,
                            name=name,
                            bbox=rect,
                            center=(cx, cy),
                            hwnd=window.hwnd,
                            is_interactive=is_interactive,
                            value=val,
                            automation_id=auto_id,
                            control=child,
                        )
                    )
                    next_id += 1
                if name:
                    emitted_text = name

            child_inside_btn = inside_named_leaf_btn or (
                bool(name) and ctype in {"Button", "MenuItem", "Hyperlink", "SplitButton"}
            )
            # Recurse into children (skip recursing deep into leaf Text/Image/Separator)
            if depth < effective_depth and ctype not in {"Text", "Image", "Separator", "Thumb"}:
                _walk(child, depth + 1, emitted_text, child_inside_btn)

    _walk(root, 1, "", False)
    store.set_uia_snapshot(window.hwnd, nodes)

    sparse_hint = (not query_norm) and (len(nodes) < cfg.sparse_node_threshold)
    text = format_ui_tree(
        window=window,
        nodes=nodes,
        truncated=truncated,
        timed_out=timed_out,
        sparse_hint=sparse_hint,
        query=query,
    )
    return UiaTreeResult(
        window=window,
        nodes=nodes,
        text=text,
        truncated=truncated,
        timed_out=timed_out,
        sparse_hint=sparse_hint,
    )


def format_ui_tree(
    window: WindowInfo,
    nodes: list[UIElementNode],
    truncated: bool = False,
    timed_out: bool = False,
    sparse_hint: bool = False,
    query: str | None = None,
) -> str:
    header_parts = [
        f'Window hwnd={window.hwnd} "{_clean_text(window.title, 60)}" ({window.process_name})',
        f"nodes={len(nodes)}",
    ]
    if query:
        header_parts.append(f'query="{query}"')
    if truncated:
        header_parts.append("TRUNCATED")
    if timed_out:
        header_parts.append("TIMEOUT_PARTIAL")

    lines = [" | ".join(header_parts)]
    for n in nodes:
        label = f'"{n.name}"' if n.name else (f'id={n.automation_id}' if n.automation_id else '""')
        val_part = ""
        if n.value and n.value != n.name:
            if n.control_type in TOGGLE_CONTROL_TYPES:
                val_part = f" [{n.value}]"
            else:
                val_part = f' val="{n.value}"'
        cx, cy = n.center
        lines.append(f"#{n.node_id} {n.control_type} {label}{val_part} ({cx},{cy})")

    tab_count = sum(1 for n in nodes if n.control_type == "TabItem")
    if tab_count >= 2:
        lines.append(
            f"[HINT] 窗口含多个已有标签页（检测到 {tab_count} 个 TabItem），可能存在会话恢复内容，请勿误修改或关闭用户原有标签页。"
        )

    if sparse_hint:
        lines.append(
            "[HINT] UIA 节点极少，可能是自绘界面，建议改用 win_ocr_scan 或 win_screenshot"
        )
    elif not nodes and query:
        lines.append(f'[HINT] 未找到包含 "{query}" 的 UIA 节点，可去掉 query 查看全量节点或改用 win_ocr_scan')

    return "\n".join(lines)

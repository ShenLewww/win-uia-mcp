"""In-memory snapshot cache for Layer 1 (UIA) and Layer 2 (OCR) elements."""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class UIElementNode:
    node_id: int
    control_type: str
    name: str
    bbox: tuple[int, int, int, int]
    center: tuple[int, int]
    hwnd: int
    is_interactive: bool = True
    value: str = ""
    automation_id: str = ""
    control: Any = field(default=None, repr=False)

    @property
    def ref_id(self) -> str:
        return f"#{self.node_id}"


@dataclass
class OcrElementNode:
    node_id: int
    text: str
    confidence: float
    bbox: tuple[int, int, int, int]
    center: tuple[int, int]
    hwnd: int

    @property
    def ref_id(self) -> str:
        return f"#ocr{self.node_id}"


_UIA_ID_RE = re.compile(r"^#?(\d+)$")
_OCR_ID_RE = re.compile(r"^#?ocr(\d+)$", re.IGNORECASE)


class SnapshotStore:
    """Stores the latest UIA node snapshot (#1..#N) and OCR snapshot (#ocr1..#ocrN)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._uia_nodes: dict[int, UIElementNode] = {}
        self._uia_hwnd: int | None = None
        self._uia_ts: float = 0.0

        self._ocr_nodes: dict[int, OcrElementNode] = {}
        self._ocr_hwnd: int | None = None
        self._ocr_ts: float = 0.0
        self._last_hwnd: int | None = None

    @property
    def last_hwnd(self) -> int | None:
        with self._lock:
            return self._last_hwnd

    def set_last_hwnd(self, hwnd: int | None) -> None:
        with self._lock:
            if hwnd:
                self._last_hwnd = hwnd

    def set_uia_snapshot(self, hwnd: int, nodes: list[UIElementNode]) -> None:
        with self._lock:
            self._uia_nodes = {node.node_id: node for node in nodes}
            self._uia_hwnd = hwnd
            self._uia_ts = time.monotonic()
            self._last_hwnd = hwnd

    def set_ocr_snapshot(self, hwnd: int, nodes: list[OcrElementNode]) -> None:
        with self._lock:
            self._ocr_nodes = {node.node_id: node for node in nodes}
            self._ocr_hwnd = hwnd
            self._ocr_ts = time.monotonic()
            self._last_hwnd = hwnd

    def get_uia_nodes_for_hwnd(
        self, hwnd: int | None, ttl_sec: float = 300.0
    ) -> list[UIElementNode]:
        with self._lock:
            if not self._uia_nodes:
                return []
            if time.monotonic() - self._uia_ts > ttl_sec:
                return []
            if hwnd is not None and self._uia_hwnd != hwnd:
                return []
            return [self._uia_nodes[k] for k in sorted(self._uia_nodes)]

    def get_ocr_nodes_for_hwnd(
        self, hwnd: int | None, ttl_sec: float = 300.0
    ) -> list[OcrElementNode]:
        with self._lock:
            if not self._ocr_nodes:
                return []
            if time.monotonic() - self._ocr_ts > ttl_sec:
                return []
            if hwnd is not None and self._ocr_hwnd != hwnd:
                return []
            return [self._ocr_nodes[k] for k in sorted(self._ocr_nodes)]

    def resolve(
        self, element_id: str, ttl_sec: float = 300.0
    ) -> tuple[Literal["uia", "ocr"], UIElementNode | OcrElementNode]:
        raw = str(element_id).strip()
        now = time.monotonic()

        with self._lock:
            m_ocr = _OCR_ID_RE.match(raw)
            if m_ocr:
                idx = int(m_ocr.group(1))
                if not self._ocr_nodes:
                    raise ValueError(
                        f"元素 {raw} 不存在：尚未执行 win_ocr_scan。"
                    )
                if now - self._ocr_ts > ttl_sec:
                    raise ValueError(
                        f"OCR 快照已过期（超过 {int(ttl_sec)}s），请重新调用 win_ocr_scan。"
                    )
                node = self._ocr_nodes.get(idx)
                if node is None:
                    raise ValueError(
                        f"未找到 OCR 元素 {raw}，当前缓存范围 #ocr1..#ocr{len(self._ocr_nodes)}。"
                    )
                return ("ocr", node)

            m_uia = _UIA_ID_RE.match(raw)
            if m_uia:
                idx = int(m_uia.group(1))
                if not self._uia_nodes:
                    raise ValueError(
                        f"元素 {raw} 不存在：尚未执行 win_ui_tree。"
                    )
                if now - self._uia_ts > ttl_sec:
                    raise ValueError(
                        f"UIA 快照已过期（超过 {int(ttl_sec)}s），请重新调用 win_ui_tree。"
                    )
                node = self._uia_nodes.get(idx)
                if node is None:
                    raise ValueError(
                        f"未找到 UIA 元素 {raw}，当前缓存范围 #1..#{len(self._uia_nodes)}。"
                    )
                return ("uia", node)

        raise ValueError(
            f"无效的 element_id 格式 '{element_id}'，应为 '#12' / '12' 或 '#ocr3' / 'ocr3'。"
        )

    def clear(self) -> None:
        with self._lock:
            self._uia_nodes.clear()
            self._uia_hwnd = None
            self._uia_ts = 0.0
            self._ocr_nodes.clear()
            self._ocr_hwnd = None
            self._ocr_ts = 0.0

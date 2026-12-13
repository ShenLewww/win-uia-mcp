"""Local 0-Token frame difference detector (<30ms, zero LLM image tokens)."""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
from PIL import Image

from win_uia_mcp.config import FrameDiffConfig


@dataclass
class FrameDiffResult:
    screen_changed: bool
    diff_pct: float
    elapsed_ms: float

    def format_suffix(self) -> str:
        changed_str = "true" if self.screen_changed else "false"
        pct_str = f"{self.diff_pct:.2f}%" if self.diff_pct < 1.0 else f"{self.diff_pct:.1f}%"
        base = f"(screen_changed={changed_str}, diff={pct_str})"
        if not self.screen_changed:
            return (
                f"{base} [HINT] 画面未变化，操作可能未生效，请重新检查节点树或截图确认"
            )
        return base


def _to_gray_thumbnail(img: Image.Image, thumb_width: int) -> np.ndarray:
    w, h = img.size
    if thumb_width > 0 and w > thumb_width:
        scale = thumb_width / float(w)
        new_h = max(1, int(round(h * scale)))
        resized = img.resize((thumb_width, new_h), Image.Resampling.BILINEAR)
    else:
        resized = img
    return np.asarray(resized.convert("L"), dtype=np.int16)


def compute_frame_diff(
    before: Image.Image,
    after: Image.Image,
    cfg: FrameDiffConfig | None = None,
) -> FrameDiffResult:
    """Compare two PIL images at low resolution and return pixel change percentage."""
    t0 = time.perf_counter()
    c = cfg or FrameDiffConfig()

    arr_b = _to_gray_thumbnail(before, c.thumb_width)
    arr_a = _to_gray_thumbnail(after, c.thumb_width)

    if arr_a.shape != arr_b.shape:
        # Window resized -> guaranteed visual change
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return FrameDiffResult(screen_changed=True, diff_pct=100.0, elapsed_ms=elapsed_ms)

    delta = np.abs(arr_a - arr_b)
    changed_ratio = float(np.mean(delta > c.pixel_delta_threshold))
    diff_pct = changed_ratio * 100.0
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    return FrameDiffResult(
        screen_changed=(diff_pct >= c.change_threshold_pct),
        diff_pct=diff_pct,
        elapsed_ms=elapsed_ms,
    )

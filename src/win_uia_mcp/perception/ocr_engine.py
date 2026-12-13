"""Layer 2 perception: ultra-fast Windows native WinRT OCR (~0.2s) with RapidOCR & 2-layer fallback."""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from typing import Any

import numpy as np
from PIL import Image

from win_uia_mcp.config import OcrConfig
from win_uia_mcp.perception.capture import CaptureResult, capture_window
from win_uia_mcp.perception.windows import WindowInfo
from win_uia_mcp.state import OcrElementNode, SnapshotStore

logger = logging.getLogger(__name__)

_ENGINE_LOCK = threading.Lock()
_WINRT_ENGINE: Any = None
_WINRT_CHECKED = False
_WINRT_ERROR: str = ""

_RAPIDOCR_INSTANCE: Any = None
_RAPIDOCR_CHECKED = False
_RAPIDOCR_ERROR: str = ""

# Collapse spurious spaces inserted by Windows OCR between CJK characters while keeping English spaces
_CJK_SPACE_RE = re.compile(
    r"(?<=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])\s+(?=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])"
)


def _clean_text(s: str, max_len: int = 80, collapse_cjk_spaces: bool = False) -> str:
    cleaned = " ".join(s.replace("\r", " ").replace("\n", " ").split())
    if collapse_cjk_spaces:
        cleaned = _CJK_SPACE_RE.sub("", cleaned)
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1] + "…"
    return cleaned


def _get_winrt_engine() -> tuple[Any | None, str]:
    global _WINRT_ENGINE, _WINRT_CHECKED, _WINRT_ERROR
    with _ENGINE_LOCK:
        if _WINRT_CHECKED:
            return (_WINRT_ENGINE, _WINRT_ERROR)
        _WINRT_CHECKED = True
        try:
            from winrt.windows.media.ocr import OcrEngine

            eng = OcrEngine.try_create_from_user_profile_languages()
            if eng is None:
                _WINRT_ERROR = "Windows WinRT OCR 未检测到可用语言包。"
                return (None, _WINRT_ERROR)
            _WINRT_ENGINE = eng
            _WINRT_ERROR = ""
            return (_WINRT_ENGINE, "")
        except ImportError:
            _WINRT_ERROR = "未安装 winrt-Windows.Media.Ocr。"
            return (None, _WINRT_ERROR)
        except Exception as exc:
            _WINRT_ERROR = f"Windows WinRT OCR 初始化失败: {exc}"
            logger.warning(_WINRT_ERROR)
            return (None, _WINRT_ERROR)


def get_ocr_engine() -> tuple[Any | None, str]:
    """Lazily initialize RapidOCR fallback engine."""
    global _RAPIDOCR_INSTANCE, _RAPIDOCR_ERROR, _RAPIDOCR_CHECKED
    with _ENGINE_LOCK:
        if _RAPIDOCR_CHECKED:
            return (_RAPIDOCR_INSTANCE, _RAPIDOCR_ERROR or "")
        _RAPIDOCR_CHECKED = True
        try:
            from rapidocr_onnxruntime import RapidOCR

            _RAPIDOCR_INSTANCE = RapidOCR()
            _RAPIDOCR_ERROR = ""
            return (_RAPIDOCR_INSTANCE, "")
        except ImportError:
            _RAPIDOCR_ERROR = (
                "未安装可选 OCR 依赖（当前自动降级为 Layer 1 UIA + Layer 3 截图两层模式）。"
                "如需启用本地 OCR，请执行: uv sync --extra ocr"
            )
            return (None, _RAPIDOCR_ERROR)
        except Exception as exc:
            _RAPIDOCR_ERROR = f"RapidOCR 初始化失败（已降级为两层模式）: {exc}"
            logger.warning(_RAPIDOCR_ERROR)
            return (None, _RAPIDOCR_ERROR)


def _split_winrt_line_words(
    line: Any, origin_x: int, origin_y: int, inv_scale: float
) -> list[tuple[int, int, str, float, tuple[int, int, int, int]]]:
    """Split a WinRT OcrLine into distinct clickable segments when columns are far apart."""
    words = list(getattr(line, "words", []) or [])
    if not words:
        return []

    heights = [float(w.bounding_rect.height) for w in words if w.bounding_rect.height > 0]
    med_h = sorted(heights)[len(heights) // 2] if heights else 20.0
    gap_threshold = max(36.0, med_h * 2.2)

    segments: list[list[Any]] = [[words[0]]]
    for w in words[1:]:
        prev = segments[-1][-1]
        prev_right = float(prev.bounding_rect.x + prev.bounding_rect.width)
        cur_left = float(w.bounding_rect.x)
        if cur_left - prev_right > gap_threshold:
            segments.append([w])
        else:
            segments[-1].append(w)

    results: list[tuple[int, int, str, float, tuple[int, int, int, int]]] = []
    for seg in segments:
        raw_text = " ".join(str(w.text) for w in seg)
        cleaned = _clean_text(raw_text, collapse_cjk_spaces=True)
        if not cleaned:
            continue
        xs1 = [float(w.bounding_rect.x) * inv_scale for w in seg]
        ys1 = [float(w.bounding_rect.y) * inv_scale for w in seg]
        xs2 = [float(w.bounding_rect.x + w.bounding_rect.width) * inv_scale for w in seg]
        ys2 = [float(w.bounding_rect.y + w.bounding_rect.height) * inv_scale for w in seg]
        l = origin_x + int(round(min(xs1)))
        t = origin_y + int(round(min(ys1)))
        r = origin_x + int(round(max(xs2)))
        b = origin_y + int(round(max(ys2)))
        results.append((t // 12, l, cleaned, 0.99, (l, t, r, b)))
    return results


async def _run_winrt_ocr_async(
    cap: CaptureResult,
) -> tuple[list[tuple[int, int, str, float, tuple[int, int, int, int]]], float]:
    from winrt.windows.graphics.imaging import (
        BitmapAlphaMode,
        BitmapPixelFormat,
        SoftwareBitmap,
    )
    from winrt.windows.storage.streams import DataWriter

    eng, err = _get_winrt_engine()
    if eng is None:
        raise RuntimeError(err)

    t0 = time.perf_counter()
    # WinRT OCR runs at ~190ms even at 2560x1600, so keep native resolution up to 3840px
    ocr_img = cap.image.convert("RGBA")
    inv_scale = 1.0
    max_dim = 3840
    if max(ocr_img.width, ocr_img.height) > max_dim:
        scale = max_dim / float(max(ocr_img.width, ocr_img.height))
        ocr_img = ocr_img.resize(
            (max(1, int(round(ocr_img.width * scale))), max(1, int(round(ocr_img.height * scale)))),
            Image.Resampling.BILINEAR,
        )
        inv_scale = 1.0 / scale

    raw_bytes = ocr_img.tobytes("raw", "BGRA")
    writer = DataWriter()
    writer.write_bytes(raw_bytes)
    buf = writer.detach_buffer()
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        buf,
        BitmapPixelFormat.BGRA8,
        ocr_img.width,
        ocr_img.height,
        BitmapAlphaMode.PREMULTIPLIED,
    )
    ocr_result = await eng.recognize_async(bitmap)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    origin_x, origin_y = cap.bbox[0], cap.bbox[1]
    parsed: list[tuple[int, int, str, float, tuple[int, int, int, int]]] = []
    for line in ocr_result.lines:
        parsed.extend(_split_winrt_line_words(line, origin_x, origin_y, inv_scale))
    return (parsed, elapsed_ms)


def _run_rapidocr_sync(
    cap: CaptureResult, cfg: OcrConfig
) -> tuple[list[tuple[int, int, str, float, tuple[int, int, int, int]]], float]:
    engine, err = get_ocr_engine()
    if engine is None:
        raise RuntimeError(err)

    t0 = time.perf_counter()
    ocr_img = cap.image
    inv_scale = 1.0
    max_w = getattr(cfg, "max_width", 1280)
    if max_w > 0 and ocr_img.width > max_w:
        scale = max_w / float(ocr_img.width)
        new_h = max(1, int(round(ocr_img.height * scale)))
        ocr_img = ocr_img.resize((max_w, new_h), Image.Resampling.BILINEAR)
        inv_scale = 1.0 / scale

    raw_result, _elapse = engine(np.asarray(ocr_img))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    origin_x, origin_y = cap.bbox[0], cap.bbox[1]
    parsed: list[tuple[int, int, str, float, tuple[int, int, int, int]]] = []
    if raw_result:
        for item in raw_result:
            try:
                box, text, score = item[0], str(item[1]), float(item[2])
            except Exception:
                continue
            if score < cfg.min_confidence:
                continue
            cleaned = _clean_text(text)
            if not cleaned:
                continue
            xs = [float(pt[0]) * inv_scale for pt in box]
            ys = [float(pt[1]) * inv_scale for pt in box]
            l = origin_x + int(round(min(xs)))
            t = origin_y + int(round(min(ys)))
            r = origin_x + int(round(max(xs)))
            b = origin_y + int(round(max(ys)))
            parsed.append((t // 12, l, cleaned, score, (l, t, r, b)))
    return (parsed, elapsed_ms)


def _finalize_ocr_output(
    window: WindowInfo,
    store: SnapshotStore,
    cfg: OcrConfig,
    parsed: list[tuple[int, int, str, float, tuple[int, int, int, int]]],
    elapsed_ms: float,
    engine_name: str,
    query: str | None = None,
) -> str:
    query_norm = (query or "").strip().lower()
    if query_norm:
        parsed = [p for p in parsed if query_norm in p[2].lower()]

    parsed.sort(key=lambda x: (x[0], x[1]))
    truncated = len(parsed) > cfg.max_results
    parsed = parsed[: cfg.max_results]

    nodes: list[OcrElementNode] = []
    for idx, (_ry, _rx, text, score, bbox) in enumerate(parsed, start=1):
        cx = (bbox[0] + bbox[2]) // 2
        cy = (bbox[1] + bbox[3]) // 2
        nodes.append(
            OcrElementNode(
                node_id=idx,
                text=text,
                confidence=score,
                bbox=bbox,
                center=(cx, cy),
                hwnd=window.hwnd,
            )
        )

    store.set_ocr_snapshot(window.hwnd, nodes)

    header = [
        f'OCR hwnd={window.hwnd} "{_clean_text(window.title, 60)}" ({window.process_name})',
        f"engine={engine_name}",
        f"blocks={len(nodes)}",
        f"{elapsed_ms:.0f}ms",
    ]
    if query:
        header.append(f'query="{query}"')
    if truncated:
        header.append("TRUNCATED")

    lines = [" | ".join(header)]
    for n in nodes:
        lines.append(f'{n.ref_id} "{n.text}" ({n.center[0]},{n.center[1]})')

    if not nodes:
        if query:
            lines.append(
                f'[HINT] OCR 未识别到包含 "{query}" 的文字，可去掉 query 重试或使用 win_screenshot'
            )
        else:
            lines.append(
                "[HINT] OCR 未识别到文字（可能是纯图形/图标界面），建议调用 win_screenshot"
            )

    return "\n".join(lines)


async def run_ocr_on_capture_async(
    window: WindowInfo,
    cap: CaptureResult,
    store: SnapshotStore,
    cfg: OcrConfig,
    query: str | None = None,
) -> str:
    """Async Layer 2 OCR runner: auto prefers native Windows WinRT (~0.2s) -> RapidOCR -> fallback."""
    engine_pref = (cfg.engine or "auto").strip().lower()
    if not cfg.enabled or engine_pref == "disabled":
        return (
            "[OCR_DISABLED] 本地 OCR 已在 config.yaml 中禁用，请使用 win_ui_tree 或 win_screenshot。"
        )

    errors: list[str] = []

    if engine_pref in {"auto", "winrt"}:
        eng, err = _get_winrt_engine()
        if eng is not None:
            try:
                parsed, elapsed_ms = await _run_winrt_ocr_async(cap)
                return _finalize_ocr_output(
                    window, store, cfg, parsed, elapsed_ms, "winrt", query=query
                )
            except Exception as exc:
                logger.warning("WinRT OCR failed, trying fallback: %s", exc)
                errors.append(f"winrt: {exc}")
        elif err:
            errors.append(err)

    if engine_pref in {"auto", "rapidocr"}:
        eng, err = get_ocr_engine()
        if eng is not None:
            try:
                parsed, elapsed_ms = await asyncio.to_thread(_run_rapidocr_sync, cap, cfg)
                return _finalize_ocr_output(
                    window, store, cfg, parsed, elapsed_ms, "rapidocr", query=query
                )
            except Exception as exc:
                logger.warning("RapidOCR failed: %s", exc)
                errors.append(f"rapidocr: {exc}")
        elif err:
            errors.append(err)

    detail = " | ".join(errors) if errors else "无可用 OCR 引擎。"
    return f"[OCR_UNAVAILABLE] {detail}\n[HINT] 请改用 win_screenshot 进行视觉兜底。"


def run_ocr_on_capture(
    window: WindowInfo,
    cap: CaptureResult,
    store: SnapshotStore,
    cfg: OcrConfig,
    query: str | None = None,
) -> str:
    """Synchronous Layer 2 OCR runner (uses RapidOCR or runs WinRT when no loop is active)."""
    engine_pref = (cfg.engine or "auto").strip().lower()
    if not cfg.enabled or engine_pref == "disabled":
        return (
            "[OCR_DISABLED] 本地 OCR 已在 config.yaml 中禁用，请使用 win_ui_tree 或 win_screenshot。"
        )

    errors: list[str] = []

    if engine_pref in {"auto", "winrt"}:
        eng, err = _get_winrt_engine()
        if eng is not None:
            try:
                parsed, elapsed_ms = asyncio.run(_run_winrt_ocr_async(cap))
                return _finalize_ocr_output(
                    window, store, cfg, parsed, elapsed_ms, "winrt", query=query
                )
            except Exception as exc:
                errors.append(f"winrt: {exc}")
        elif err:
            errors.append(err)

    if engine_pref in {"auto", "rapidocr"}:
        eng, err = get_ocr_engine()
        if eng is not None:
            try:
                parsed, elapsed_ms = _run_rapidocr_sync(cap, cfg)
                return _finalize_ocr_output(
                    window, store, cfg, parsed, elapsed_ms, "rapidocr", query=query
                )
            except Exception as exc:
                errors.append(f"rapidocr: {exc}")
        elif err:
            errors.append(err)

    detail = " | ".join(errors) if errors else "无可用 OCR 引擎。"
    return f"[OCR_UNAVAILABLE] {detail}\n[HINT] 请改用 win_screenshot 进行视觉兜底。"


def run_ocr_scan(
    window: WindowInfo,
    store: SnapshotStore,
    cfg: OcrConfig,
    query: str | None = None,
) -> str:
    """Capture target window and run local OCR synchronously."""
    engine_pref = (cfg.engine or "auto").strip().lower()
    if not cfg.enabled or engine_pref == "disabled":
        return (
            "[OCR_DISABLED] 本地 OCR 已在 config.yaml 中禁用，请使用 win_ui_tree 或 win_screenshot。"
        )
    # Fast availability check before capturing
    winrt_ok = engine_pref in {"auto", "winrt"} and _get_winrt_engine()[0] is not None
    rapid_ok = engine_pref in {"auto", "rapidocr"} and get_ocr_engine()[0] is not None
    if not (winrt_ok or rapid_ok):
        _, err = get_ocr_engine()
        return f"[OCR_UNAVAILABLE] {err}\n[HINT] 请改用 win_screenshot 进行视觉兜底。"
    cap = capture_window(window.hwnd)
    return run_ocr_on_capture(window=window, cap=cap, store=store, cfg=cfg, query=query)

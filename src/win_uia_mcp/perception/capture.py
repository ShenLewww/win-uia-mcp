"""Fast Win32 window/screen capture (PrintWindow PW_RENDERFULLCONTENT -> BitBlt fallback) and JPEG compression."""

from __future__ import annotations

import ctypes
import io
from dataclasses import dataclass

import numpy as np
import win32con
import win32gui
import win32ui
from PIL import Image

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
PW_RENDERFULLCONTENT = 2


@dataclass
class CaptureResult:
    image: Image.Image
    bbox: tuple[int, int, int, int]  # Actual captured screen coordinates (l, t, r, b)


def get_virtual_screen_rect() -> tuple[int, int, int, int]:
    user32 = ctypes.windll.user32
    x = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    y = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    w = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    h = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    return (x, y, x + w, y + h)


def capture_rect(bbox: tuple[int, int, int, int]) -> CaptureResult:
    """Capture an arbitrary virtual-screen rectangle via native Win32 BitBlt (<10ms)."""
    vx1, vy1, vx2, vy2 = get_virtual_screen_rect()
    l = max(vx1, int(bbox[0]))
    t = max(vy1, int(bbox[1]))
    r = min(vx2, int(bbox[2]))
    b = min(vy2, int(bbox[3]))
    w = r - l
    h = b - t
    if w <= 0 or h <= 0:
        raise ValueError(f"截屏区域无效或完全在屏幕外: {bbox}")

    hdesktop = win32gui.GetDesktopWindow()
    hdc_screen = win32gui.GetWindowDC(hdesktop)
    src_dc = win32ui.CreateDCFromHandle(hdc_screen)
    mem_dc = src_dc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    try:
        bmp.CreateCompatibleBitmap(src_dc, w, h)
        mem_dc.SelectObject(bmp)
        mem_dc.BitBlt((0, 0), (w, h), src_dc, (l, t), win32con.SRCCOPY)
        bmp_info = bmp.GetInfo()
        bmp_bytes = bmp.GetBitmapBits(True)
        img = Image.frombuffer(
            "RGB",
            (bmp_info["bmWidth"], bmp_info["bmHeight"]),
            bmp_bytes,
            "raw",
            "BGRX",
            0,
            1,
        ).copy()
        return CaptureResult(image=img, bbox=(l, t, r, b))
    finally:
        try:
            win32gui.DeleteObject(bmp.GetHandle())
        except Exception:
            pass
        try:
            mem_dc.DeleteDC()
        except Exception:
            pass
        try:
            src_dc.DeleteDC()
        except Exception:
            pass
        try:
            win32gui.ReleaseDC(hdesktop, hdc_screen)
        except Exception:
            pass


def _capture_print_window(hwnd: int, rect: tuple[int, int, int, int]) -> CaptureResult | None:
    l, t, r, b = rect
    w = r - l
    h = b - t
    if w <= 0 or h <= 0:
        return None

    hdc_win = win32gui.GetWindowDC(hwnd)
    if not hdc_win:
        return None
    src_dc = win32ui.CreateDCFromHandle(hdc_win)
    mem_dc = src_dc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    try:
        bmp.CreateCompatibleBitmap(src_dc, w, h)
        mem_dc.SelectObject(bmp)
        ok = ctypes.windll.user32.PrintWindow(
            hwnd, mem_dc.GetSafeHdc(), PW_RENDERFULLCONTENT
        )
        if not ok:
            ok = ctypes.windll.user32.PrintWindow(hwnd, mem_dc.GetSafeHdc(), 0)
        if not ok:
            return None

        bmp_info = bmp.GetInfo()
        bmp_bytes = bmp.GetBitmapBits(True)
        # Guard against rare all-black frames from protected/exclusive surfaces
        if not np.frombuffer(bmp_bytes, dtype=np.uint8).any():
            return None

        img = Image.frombuffer(
            "RGB",
            (bmp_info["bmWidth"], bmp_info["bmHeight"]),
            bmp_bytes,
            "raw",
            "BGRX",
            0,
            1,
        ).copy()
        return CaptureResult(image=img, bbox=(l, t, r, b))
    except Exception:
        return None
    finally:
        try:
            win32gui.DeleteObject(bmp.GetHandle())
        except Exception:
            pass
        try:
            mem_dc.DeleteDC()
        except Exception:
            pass
        try:
            src_dc.DeleteDC()
        except Exception:
            pass
        try:
            win32gui.ReleaseDC(hwnd, hdc_win)
        except Exception:
            pass


def capture_window(hwnd: int) -> CaptureResult:
    """Capture a window cleanly via PrintWindow (works even if occluded), falling back to BitBlt."""
    if not win32gui.IsWindow(hwnd):
        raise ValueError(f"窗口 hwnd={hwnd} 无效或已关闭。")
    if win32gui.IsIconic(hwnd):
        raise ValueError(f"窗口 hwnd={hwnd} 处于最小化状态，请先调用 win_focus_window 恢复窗口。")
    rect = win32gui.GetWindowRect(hwnd)
    res = _capture_print_window(hwnd, rect)
    if res is not None:
        return res
    return capture_rect(rect)


def resize_and_encode_jpeg(
    image: Image.Image, max_width: int = 1280, quality: int = 75
) -> tuple[bytes, int, int, float]:
    """Scale down image if wider than max_width and compress to JPEG bytes."""
    orig_w, orig_h = image.size
    scale = 1.0
    out_img = image
    if max_width > 0 and orig_w > max_width:
        scale = max_width / float(orig_w)
        new_h = max(1, int(round(orig_h * scale)))
        out_img = image.resize((max_width, new_h), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    out_img.convert("RGB").save(buf, format="JPEG", quality=max(10, min(95, quality)), optimize=True)
    return (buf.getvalue(), out_img.width, out_img.height, scale)

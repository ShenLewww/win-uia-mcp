"""End-to-end Windows smoke test verifying all 3 perception layers + 0-Token frame diff.

Tests:
1. Real Windows Notepad (Layer 1 UIA tree + char stats + ValuePattern & Chinese input + Layer 2 OCR + Layer 3 SoM+Grid JPEG).
2. Native Win32 Calculator (UWP calc.exe on host desktop, or native Win32 BUTTON/STATIC fixture in isolated desktop):
   Layer 1 UIA InvokePattern click ('7', '+', '5', '=' -> '12') + 0-Token frame diff.
3. Custom-drawn Canvas/Tkinter window:
   Layer 1 sparse-node [HINT] (<5 nodes) -> Layer 2 local OCR (#ocrN) -> win_click('#ocrN') + 0-Token frame diff.
"""

from __future__ import annotations

import subprocess
import sys
import time

import win32con
import win32gui

from win_uia_mcp.actions.executor import _clipboard_get_text, _clipboard_set_text
from win_uia_mcp.perception.annotate import annotate_screenshot
from win_uia_mcp.perception.capture import capture_window, resize_and_encode_jpeg
from win_uia_mcp.perception.ocr_engine import run_ocr_on_capture
from win_uia_mcp.perception.uia_tree import scan_ui_tree
from win_uia_mcp.perception.windows import focus_window, list_windows
from win_uia_mcp.server import WinUiaRuntime

# Native Win32 Calculator with genuine Win32 BUTTON & STATIC controls (exposes full UIA + InvokePattern)
_NATIVE_WIN32_CALC_SCRIPT = r"""
import win32api, win32con, win32gui

state = {"buf": ""}
display_hwnd = None
btn_map = {}

def wnd_proc(hwnd, msg, wparam, lparam):
    global display_hwnd
    if msg == win32con.WM_COMMAND:
        ctl_id = win32api.LOWORD(wparam)
        ch = btn_map.get(ctl_id)
        if ch is not None:
            if ch == "C":
                state["buf"] = ""
                win32gui.SetWindowText(display_hwnd, "0")
            elif ch == "=":
                try:
                    res = str(eval(state["buf"] or "0"))
                except Exception:
                    res = "Error"
                state["buf"] = res
                win32gui.SetWindowText(display_hwnd, res)
            else:
                state["buf"] += ch
                win32gui.SetWindowText(display_hwnd, state["buf"])
            return 0
    elif msg == win32con.WM_DESTROY:
        win32gui.PostQuitMessage(0)
        return 0
    return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

hinst = win32api.GetModuleHandle(None)
wc = win32gui.WNDCLASS()
wc.lpfnWndProc = wnd_proc
wc.lpszClassName = "WinUiaNativeCalcClass"
wc.hInstance = hinst
wc.hbrBackground = win32con.COLOR_BTNFACE + 1
cls = win32gui.RegisterClass(wc)

hwnd = win32gui.CreateWindowEx(
    0, cls, "WinUIA Native Calculator",
    win32con.WS_OVERLAPPEDWINDOW | win32con.WS_VISIBLE,
    180, 140, 320, 360, 0, 0, hinst, None
)

display_hwnd = win32gui.CreateWindowEx(
    win32con.WS_EX_CLIENTEDGE, "STATIC", "0",
    win32con.WS_CHILD | win32con.WS_VISIBLE | win32con.SS_RIGHT,
    16, 16, 270, 40, hwnd, 100, hinst, None
)

rows = [
    ["7", "8", "9", "+"],
    ["4", "5", "6", "-"],
    ["1", "2", "3", "*"],
    ["C", "0", "=", "/"],
]
cid = 200
for r_i, row in enumerate(rows):
    for c_i, ch in enumerate(row):
        btn_map[cid] = ch
        win32gui.CreateWindowEx(
            0, "BUTTON", ch,
            win32con.WS_CHILD | win32con.WS_VISIBLE | win32con.BS_PUSHBUTTON,
            16 + c_i * 68, 72 + r_i * 58, 60, 48, hwnd, cid, hinst, None
        )
        cid += 1

win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
win32gui.UpdateWindow(hwnd)
win32gui.PumpMessages()
"""

# Self-drawn Tkinter Canvas app (UIA sees <5 nodes -> triggers Layer 2 local OCR degradation!)
_CANVAS_OCR_APP_SCRIPT = r"""
import tkinter as tk

root = tk.Tk()
root.title("WinUIA Canvas Demo")
root.geometry("420x260+240+180")
root.configure(bg="#ffffff")

status = tk.Label(root, text="Status: Waiting", font=("Segoe UI", 18, "bold"), bg="#ffffff", fg="#111111")
status.pack(pady=30)

def on_confirm():
    status.config(text="Status: Confirmed OK", fg="#0a7a28", bg="#e6ffed")

btn = tk.Button(root, text="Confirm Action", font=("Segoe UI", 16, "bold"), bg="#1d4ed8", fg="#ffffff", padx=24, pady=12, command=on_confirm)
btn.pack(pady=20)

root.mainloop()
"""


def _wait_for_window(runtime: WinUiaRuntime, keywords: list[str], timeout: float = 8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        wins = runtime.com_worker.run_sync(
            list_windows, True, runtime.security_guard
        )
        for w in wins:
            low_title = w.title.lower()
            low_proc = w.process_name.lower()
            for kw in keywords:
                if kw in low_title or kw in low_proc:
                    return w
        time.sleep(0.2)
    return None


def _close_window(hwnd: int) -> None:
    try:
        if win32gui.IsWindow(hwnd):
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    except Exception:
        pass


def run_notepad_smoke(runtime: WinUiaRuntime) -> dict:
    print("\n=== [1/3] Real Windows Notepad Smoke Test ===")
    proc = subprocess.Popen(["notepad.exe"])
    time.sleep(0.7)
    win = _wait_for_window(runtime, ["notepad.exe", "记事本", "notepad"], timeout=8.0)
    if win is None:
        proc.terminate()
        raise RuntimeError("未检测到记事本窗口。")

    sentinel = "CLIPBOARD_SENTINEL_KEEP_ME_2026"
    clipboard_available = _clipboard_set_text(sentinel)

    try:
        win = runtime.com_worker.run_sync(focus_window, win.hwnd, runtime.security_guard)
        time.sleep(0.25)

        t0 = time.perf_counter()
        tree = runtime.com_worker.run_sync(
            scan_ui_tree,
            win,
            runtime.store,
            runtime.config_manager.get().uia,
            None,
            8,
            150,
            True,
        )
        scan_ms = (time.perf_counter() - t0) * 1000.0
        char_count = len(tree.text)
        print(f"Notepad UIA scan: {len(tree.nodes)} nodes, {char_count} chars, {scan_ms:.1f} ms")
        print("\n".join(tree.text.splitlines()[:10]))

        edit_node = next(
            (n for n in tree.nodes if n.control_type in {"Document", "Edit"}), None
        )
        target_id = edit_node.ref_id if edit_node else None

        type_msg_1, _ = runtime.com_worker.run_sync(
            runtime.executor.type_text,
            target_id,
            "你好 win-uia-mcp！第一行 ValuePattern 验证。",
            True,
            True,
            True,
        )
        print("Notepad type #1:", type_msg_1)
        assert "screen_changed=true" in type_msg_1

        type_msg_2, _ = runtime.com_worker.run_sync(
            runtime.executor.type_text,
            target_id,
            "第二行中文输入 + 剪贴板/Unicode 降级验证！",
            False,
            False,
            True,
        )
        print("Notepad type #2:", type_msg_2)
        assert "screen_changed=true" in type_msg_2

        if clipboard_available:
            had_clip, clip_val = _clipboard_get_text()
            assert had_clip and clip_val == sentinel

        cap = runtime.com_worker.run_sync(capture_window, win.hwnd)
        annotated, mode = annotate_screenshot(
            cap.image,
            cap.bbox,
            uia_nodes=tree.nodes,
            grid_step=runtime.config_manager.get().screenshot.grid_step,
        )
        jpeg_bytes, out_w, out_h, scale = resize_and_encode_jpeg(annotated, 1280, 75)
        print(
            f"Notepad Layer 3 JPEG: {out_w}x{out_h}, {len(jpeg_bytes)/1024:.1f} KB, "
            f"scale={scale:.2f}, mode={mode}"
        )

        # Clear text before closing so Notepad won't prompt Save
        runtime.com_worker.run_sync(runtime.executor.type_text, target_id, "", True, False, False)

        return {
            "app": "Notepad (native)",
            "nodes": len(tree.nodes),
            "chars": char_count,
            "scan_ms": round(scan_ms, 1),
            "jpeg_kb": round(len(jpeg_bytes) / 1024, 1),
        }
    finally:
        _close_window(win.hwnd)
        time.sleep(0.25)
        try:
            proc.terminate()
        except Exception:
            pass


def run_calculator_smoke(runtime: WinUiaRuntime) -> dict:
    print("\n=== [2/3] Native Win32 Calculator Smoke Test (Layer 1 InvokePattern + Frame Diff) ===")
    fallback_proc = None
    launched_native = False
    win = _wait_for_window(runtime, ["计算器", "calculator"], timeout=0.3)
    if win is None:
        try:
            subprocess.Popen(["calc.exe"])
            launched_native = True
            win = _wait_for_window(runtime, ["计算器", "calculator"], timeout=2.0)
        except Exception:
            win = None

    app_label = "Calculator (native UWP)"
    if win is None:
        launched_native = False
        app_label = "Calculator (native Win32 BUTTON/STATIC)"
        fallback_proc = subprocess.Popen([sys.executable, "-c", _NATIVE_WIN32_CALC_SCRIPT])
        win = _wait_for_window(runtime, ["winuia native calculator"], timeout=8.0)

    if win is None:
        if fallback_proc:
            fallback_proc.terminate()
        raise RuntimeError("未检测到计算器窗口。")

    try:
        win = runtime.com_worker.run_sync(focus_window, win.hwnd, runtime.security_guard)
        time.sleep(0.25)

        t0 = time.perf_counter()
        tree = runtime.com_worker.run_sync(
            scan_ui_tree,
            win,
            runtime.store,
            runtime.config_manager.get().uia,
            None,
            8,
            150,
            True,
        )
        scan_ms = (time.perf_counter() - t0) * 1000.0
        char_count = len(tree.text)
        print(f"Calculator UIA scan: {len(tree.nodes)} nodes, {char_count} chars, {scan_ms:.1f} ms")
        print("\n".join(tree.text.splitlines()[:14]))

        def _find_btn(auto_ids: list[str], names: list[str]):
            for n in tree.nodes:
                if n.control_type == "Button":
                    if n.automation_id in auto_ids or n.name in names:
                        return n
            return None

        btn_clear = _find_btn(["clearButton", "clearEntryButton"], ["清除", "Clear", "C"])
        btn_7 = _find_btn(["num7Button"], ["七", "Seven", "7"])
        btn_plus = _find_btn(["plusButton"], ["加", "Plus", "+"])
        btn_5 = _find_btn(["num5Button"], ["五", "Five", "5"])
        btn_eq = _find_btn(["equalButton"], ["等于", "Equals", "="])

        if btn_clear:
            runtime.com_worker.run_sync(
                runtime.executor.click, btn_clear.ref_id, None, None, "left", False
            )

        for label, btn in [("7", btn_7), ("+", btn_plus), ("5", btn_5), ("=", btn_eq)]:
            assert btn is not None, f"计算器未找到按钮 {label}"
            msg, _ = runtime.com_worker.run_sync(
                runtime.executor.click, btn.ref_id, None, None, "left", True
            )
            print(f"Click {label}: {msg}")

        after_tree = runtime.com_worker.run_sync(
            scan_ui_tree,
            win,
            runtime.store,
            runtime.config_manager.get().uia,
            None,
            8,
            150,
            True,
        )
        display_line = ""
        for n in after_tree.nodes:
            if n.automation_id == "CalculatorResults" or (n.control_type == "Text" and "12" in n.name):
                display_line = f'{n.ref_id} {n.control_type} "{n.name}"'
                if "12" in n.name:
                    break
        print(f"Calculator result node: {display_line}")
        assert "12" in display_line, f"Expected 12 in Calculator display, got:\n{after_tree.text}"

        return {
            "app": app_label,
            "nodes": len(tree.nodes),
            "chars": char_count,
            "scan_ms": round(scan_ms, 1),
            "verified_7_plus_5_eq_12": True,
        }
    finally:
        if launched_native:
            _close_window(win.hwnd)
        if fallback_proc is not None:
            fallback_proc.terminate()
            try:
                fallback_proc.wait(timeout=2.0)
            except Exception:
                pass


def run_canvas_ocr_smoke(runtime: WinUiaRuntime) -> dict:
    print("\n=== [3/3] Custom-Drawn Canvas App Smoke Test (Layer 1 Sparse Hint -> Layer 2 OCR Click) ===")
    proc = subprocess.Popen([sys.executable, "-c", _CANVAS_OCR_APP_SCRIPT])
    win = _wait_for_window(runtime, ["winuia canvas demo"], timeout=8.0)
    if win is None:
        proc.terminate()
        raise RuntimeError("未检测到自绘 Canvas 演示窗口。")

    try:
        win = runtime.com_worker.run_sync(focus_window, win.hwnd, runtime.security_guard)
        time.sleep(0.35)

        tree = runtime.com_worker.run_sync(
            scan_ui_tree,
            win,
            runtime.store,
            runtime.config_manager.get().uia,
            None,
            8,
            150,
            True,
        )
        print("Layer 1 UIA on Canvas app:")
        print(tree.text)
        assert tree.sparse_hint, "Expected sparse_hint=True on custom-drawn Tkinter window"

        cap = runtime.com_worker.run_sync(capture_window, win.hwnd)
        ocr_text = run_ocr_on_capture(
            win, cap, runtime.store, runtime.config_manager.get().ocr, None
        )
        print("Layer 2 OCR output:")
        print(ocr_text)

        ocr_nodes = runtime.store.get_ocr_nodes_for_hwnd(win.hwnd)
        assert len(ocr_nodes) >= 2, f"Expected >=2 OCR text blocks, got:\n{ocr_text}"
        confirm_node = next(
            (n for n in ocr_nodes if "confirm" in n.text.lower() or "action" in n.text.lower()),
            None,
        )
        assert confirm_node is not None, f"Confirm button text not detected by OCR:\n{ocr_text}"
        clicked_ocr = False
        click_msg, _ = runtime.com_worker.run_sync(
            runtime.executor.click, confirm_node.ref_id, None, None, "left", True
        )
        print("Layer 2 OCR click:", click_msg)

        cap_after = runtime.com_worker.run_sync(capture_window, win.hwnd)
        after_ocr = run_ocr_on_capture(
            win, cap_after, runtime.store, runtime.config_manager.get().ocr, None
        )
        print("After OCR click readout:", " | ".join(after_ocr.splitlines()[:4]))
        clicked_ocr = ("confirmed" in after_ocr.lower()) or ("ok" in after_ocr.lower())

        # Verify Set-of-Mark annotation includes OCR boxes
        annotated, mode = annotate_screenshot(
            cap.image, cap.bbox, uia_nodes=tree.nodes, ocr_nodes=ocr_nodes, grid_step=100
        )
        jpeg_bytes, out_w, out_h, _ = resize_and_encode_jpeg(annotated, 1280, 75)
        print(f"Canvas Layer 3 JPEG: {out_w}x{out_h}, {len(jpeg_bytes)/1024:.1f} KB, mode={mode}")

        return {
            "app": "Canvas/Tkinter (self-drawn)",
            "uia_nodes": len(tree.nodes),
            "sparse_hint_triggered": tree.sparse_hint,
            "ocr_blocks": len(ocr_nodes),
            "ocr_click_verified": clicked_ocr,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2.0)
        except Exception:
            pass


def main() -> int:
    runtime = WinUiaRuntime()
    runtime.start()
    try:
        notepad_stats = run_notepad_smoke(runtime)
        calc_stats = run_calculator_smoke(runtime)
        canvas_stats = run_canvas_ocr_smoke(runtime)
        print("\n=== ALL 3-LAYER SMOKE TESTS PASSED ===")
        print(notepad_stats)
        print(calc_stats)
        print(canvas_stats)
        return 0
    finally:
        runtime.stop()


if __name__ == "__main__":
    sys.exit(main())

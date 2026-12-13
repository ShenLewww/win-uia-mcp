---
name: win-uia-desktop
description: Ultra-low-token Windows desktop automation workflow using WinUIA (Layer 1 UIA -> Layer 2 WinRT OCR -> Layer 3 Screenshot + win_batch + Control Panel).
---

# WinUIA Desktop Control Workflow

Use this workflow whenever automating Windows desktop applications through the `win-uia` MCP server:

1. **Discover & Target**: Call `win_list_windows()` first to inspect `hwnd`, process name, and `[BLOCKED]` security flags. Never attempt to circumvent `[BLOCKED]` windows.
2. **Layer 1 First (0 image tokens)**: Call `win_ui_tree(hwnd_or_title=..., auto_ocr=True)`.
   - For native Win32/UWP apps, you get compact `#1, #2...` elements in ~80–180 ms.
   - For Electron/Canvas/custom-drawn apps (`<5` UIA nodes), `auto_ocr=True` automatically appends Layer 2 Windows native WinRT OCR (`#ocr1, #ocr2...`, ~0.2s, 0 image tokens) in the same tool call.
   - **OCR Limitation**: Local OCR can misread stylized game art fonts, decorative typography, or low-contrast icons — for those screens, go straight to `win_screenshot(annotate=True)`.
3. **Batch Multi-Step Actions**: Whenever performing 2+ consecutive interactions (e.g., focus + hotkey + sleep + type + click), prefer `win_batch(actions=[...])` to finish in a single round-trip with end-to-end 0-token frame diff.
4. **Layer 3 Last Resort**: Call `win_screenshot(annotate=True)` only when both UIA and OCR cannot resolve icons, stylized fonts, or visual layout.
5. **Control Panel**: When the user asks to view or adjust emergency stop, per-harness self-protection toggles, OCR engine, or blacklist rules, call `win_control_panel()` to open the interactive side pane. Never modify `config.yaml` directly to bypass a locked harness without explicit user approval.

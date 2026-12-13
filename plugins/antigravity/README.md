# SudoWin (`win-uia-control`) — Antigravity Plugin

Native Antigravity Plugin for **SudoWin** (Windows Desktop Authorization & Automation Hub), bundling the `win-uia-mcp` server, the `win-uia-desktop` workflow skill, and a minimalist animated **MCP App Control Panel** (`aux_pane` side pane + `global` sidebar view).

## Features
- **Zero-model-access safety controls** (`visibility: ["app"]`): Emergency stop toggle, per-harness guard toggles (`DSH` / `Antigravity` / `AstrBot` / `NapCat`) with timed auto-relock (`5 / 15 / 30 min`), OCR engine selector, frame-diff threshold slider, and blacklist chip editor.
- **3-Layer Token Savings Telemetry**: Live breakdown of Layer 1 UIA / Layer 2 WinRT OCR / Layer 3 Screenshot calls and estimated saved image tokens.
- **Live Redacted Audit Feed**: Auto-refreshing stream of desktop actions with typed text redacted.

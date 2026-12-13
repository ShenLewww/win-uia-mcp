# SudoWin (`win-uia-mcp`)

> **Windows 桌面授权与自动化中枢**  
> 轻量、高稳定、极省 Token 的 Windows 原生 MCP Server + DSH / Antigravity 控制面板：三层感知降级（UIA 节点树 → Windows 原生 0.2s WinRT OCR → 按需标框截图）+ 本地 0-Token 帧差验证 + 屏幕底部不抢焦点全局热键审批浮卡。

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10-3.12](https://img.shields.io/badge/Python-3.10%20--%203.12-3776ab.svg)](pyproject.toml)
[![Platform: Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078d4.svg)](#)

支持同时接入 **DeepSeek Harness (DSH)**、**Antigravity**、**AstrBot**、**Claude Desktop** 及任何标准 MCP 客户端（`stdio` / `streamable-http` / `sse`）。

---

## 核心架构：三层感知降级 + 本地 0-Token 帧差

```text
Layer 1: Windows UIA 节点树（默认快路径，0 图片 Token，~80-180ms）
   │  折叠纯布局容器，输出极致紧凑编号：#12 Button "发送" (980,620)
   │  自动识别多标签页会话恢复（TabItem >= 2）并提醒 AI 避免误改旧文件
   ▼  若有效节点 < 5（Electron / Canvas / Steam / 游戏自绘界面），auto_ocr=True 自动触发：
Layer 2: Windows 原生 WinRT OCR（盲区中间层，0 图片 Token，~0.2s 跑满 2K 屏）
   │  直接缓存 #ocr1, #ocr2... 坐标，支持 win_click("#ocr1")；无 WinRT 时降级 RapidOCR
   ▼  仅纯图标 / 艺术字 / 复杂排版时由模型主动调用：
Layer 3: 按需压缩截图（Set-of-Mark #id 标框 + 100px 物理坐标网格，默认 1280px JPEG q=75）
```

- **本地 0-Token 帧差验证**：`win_click` / `win_type` / `win_hotkey` / `win_batch` 前后在本地用 `numpy` 对比 320px 灰度缩略图（< 30ms，0 图片 Token），直接告诉模型 `screen_changed=true/false` 及变化百分比。
- **高速批处理 `win_batch`**：把 `focus → hotkey → sleep → type → click` 合并为单次工具调用，消除多轮 LLM 往返延迟。
- **单线程 COM MTA 安全隔离**：所有 UIA/Win32 调用在专用 `COMWorker` 线程串行执行，Per-Monitor V2 DPI 对齐，OCR 异步脱离 COM 线程避免死锁。

---

## 立体安全护栏（多端共享热重载）

1. **进程优先的自身 Harness 保护 (`self_harness_guard`)**：
   - 自动识别拉起本服务的父级 GUI 宿主进程（如 `Antigravity.exe`、`DeepSeek Harness.exe`）并默认锁定；
   - 按进程名优先匹配，避免记事本打开含关键词的笔记被误锁；支持 `5 / 15 / 30 分钟` 临时放行到期自动重新上锁。
2. **屏幕底部不抢焦点审批浮卡（`WS_EX_NOACTIVATE` + 临时全局热键 + 果冻提示音）**：
   - 宿主侧信任本 MCP 后，点击/输入/热键直接从 Windows 屏幕最底部滑出置顶确认卡，**不抢当前窗口焦点、无需切回 Harness、无需动鼠标**；
   - 支持自定义全局放行快捷键（`Enter/5/Esc`、`Alt+Y/Alt+5/Alt+N`、`F8/F9/F10` 或独立微调），浮卡关闭瞬间立即释放热键；
   - 明确区分 `[DENIED]`（用户主动拒绝）与 `[APPROVAL_TIMEOUT]`（超时未点，提示 AI 让用户留意底部浮卡）。
3. **系统级安全快捷键智能放行**：`win+r`、`win+d`、`win+e`、`alt+tab` 等发往 Windows Shell 的安全快捷键不受前台受保护窗口阻断（且不读取受保护窗口画面）。
4. **全局急停热键**：`Ctrl+Alt+F12` 立即熔断全部写入操作；熔断期间动态注册一次 `ESC` 即可解除（平时绝不劫持 `ESC`），通过 `logs/killswitch.flag` 跨进程同步。
5. **敏感进程/标题黑名单 + 脱敏审计日志**：默认拦截密码管理器、网银/支付、UAC/注册表/凭据管理器，输入文本自动脱敏并汇报 `clipboard_restored=true/false`。

---

## 仓库结构

```text
win-uia-mcp/
├── src/win_uia_mcp/          # Python MCP 核心服务与安全护栏
│   ├── perception/           # Layer 1 UIA / Layer 2 WinRT & RapidOCR / Layer 3 截图标注 / 帧差
│   ├── actions/              # UIA Pattern + Win32 执行器（含 win_batch 与剪贴板恢复）
│   ├── security/             # 进程优先护栏 / 宿主识别 / 急停锁 / 底部果冻音浮卡 / 审计统计
│   ├── ui/panel.html         # 已打包的 Antigravity MCP App 控制面板
│   ├── server.py             # MCP Server（11 个模型工具 + 9 个 app-only 安全控制工具）
│   └── control_cli.py        # 轻量 JSON 控制面 CLI（供外部 Harness 插件调用）
├── plugins/
│   ├── dsh/                  # DeepSeek Harness 专属原生插件（可独立发布至 DSH 插件市场）
│   └── antigravity/          # Antigravity 原生插件 + Skill + 控制面板源码
├── tests/                    # 单元测试 + 协议测试 + 真实窗口冒烟测试
├── config.example.yaml       # 开箱即用配置模板（运行前复制为 config.yaml）
└── pyproject.toml
```

---

## 快速开始

### 1. 安装核心服务（Windows 10/11 + Python 3.10–3.12）

推荐使用 [`uv`](https://docs.astral.sh/uv/)（固定 Python 3.12 以获得完整 `pywin32` / `winrt` 预编译轮子）：

```powershell
git clone https://github.com/ShenLewww/win-uia-mcp.git
cd win-uia-mcp

# 安装核心 + Layer 2 OCR（Windows 原生 WinRT OCR + RapidOCR 兜底）
uv sync --python 3.12 --extra ocr

# 若仅需两层模式（UIA + 截图），省略 --extra ocr 即可：
# uv sync --python 3.12

# 复制配置模板
Copy-Item config.example.yaml config.yaml
```

验证安装：

```powershell
uv run pytest -v
```

### 2. 启动命令

```powershell
# stdio（默认，适合 Antigravity / DSH / Claude Desktop 直连）
uv run win-uia-mcp --transport stdio

# streamable-http（适合 AstrBot 或远程/本地 HTTP 客户端）
uv run win-uia-mcp --transport streamable-http --host 127.0.0.1 --port 8765

# SSE（兼容旧版 MCP 客户端）
uv run win-uia-mcp --transport sse --host 127.0.0.1 --port 8765
```

---

## 各客户端接入指南

### A. DeepSeek Harness (DSH) + 专属可视化面板 (`plugins/dsh`)

1. 在 DSH Home 层配置 `~/.dsh/cordis.patch.yml` 中挂载 MCP（或安装 `dsh-win-uia` 插件后直接在面板内点击「一键写入配置」）：

```yaml
- id: mcp-manager
  name: '@deepseek-ai/dsh-mcp-manager'
  config:
    servers:
      win-uia-mcp:
        enabled: true
        transport: stdio
        command: '<PATH_TO_WIN_UIA_MCP>\.venv\Scripts\python.exe'
        args: ['-m', 'win_uia_mcp', '--transport', 'stdio']
        cwd: '<PATH_TO_WIN_UIA_MCP>'
        env:
          PYTHONUTF8: '1'
          WIN_UIA_MCP_CONFIG: '<PATH_TO_WIN_UIA_MCP>\config.yaml'
        startupTimeoutMs: 30000
        toolCallTimeoutMs: 60000
```

2. 从 **DSH 插件市场** 安装 `dsh-win-uia`（或参考 [plugins/dsh/README.md](plugins/dsh/README.md) 本地挂载），重启 DSH 后左侧栏即出现 **「桌面操控」** 主面板，支持**按 DSH 工作区分别设置 `完整 / 只读 / 禁用` 权限**。

### B. Antigravity 原生插件 (`plugins/antigravity`)

参考 [plugins/antigravity/README.md](plugins/antigravity/README.md) 将 `plugins/antigravity` 复制到 `~/.gemini/config/plugins/win-uia-control/`，并将 `mcp_config.json` 中的 `<PATH_TO_WIN_UIA_MCP>` 替换为你的本地克隆路径即可获得侧边栏 + 全局控制面板与内置 Skill。

### C. AstrBot（HTTP / Streamable HTTP）

先在本地启动 HTTP 服务：

```powershell
uv run win-uia-mcp --transport streamable-http --host 127.0.0.1 --port 8765
```

然后在 AstrBot 后台 **MCP 服务配置** 中添加：
- **Transport**：`streamable_http`
- **URL**：`http://127.0.0.1:8765/mcp`

### D. Claude Desktop

在 `claude_desktop_config.json` 中添加：

```json
{
  "mcpServers": {
    "win-uia": {
      "command": "uv",
      "args": ["run", "--directory", "<PATH_TO_WIN_UIA_MCP>", "win-uia-mcp", "--transport", "stdio"],
      "env": {
        "PYTHONUTF8": "1",
        "WIN_UIA_MCP_CONFIG": "<PATH_TO_WIN_UIA_MCP>\\config.yaml"
      }
    }
  }
}
```

---

## MCP 工具清单

| 工具 | 层级 | 说明 |
| :--- | :--- | :--- |
| `win_list_windows` | 感知 | 列出可见桌面窗口（含 `hwnd`、进程名、坐标、`[FG]`/`[BLOCKED]` 标记，敏感标题自动脱敏） |
| `win_focus_window` | 控制 | 置顶激活指定窗口（找不到时自动返回最相近的模糊候选列表） |
| `win_ui_tree` | Layer 1 | 精简 UIA 节点树（`#1, #2...`），`auto_ocr=True` 遇稀疏界面自动串联 Layer 2 OCR，自动提示多标签页 |
| `win_ocr_scan` | Layer 2 | 本地 OCR 识别文字与坐标（`#ocr1, #ocr2...`），优先 Windows 原生 WinRT OCR (~0.2s) |
| `win_click` | 动作 | 点击 `#12` / `#ocr3` / `(x, y)`，优先 UIA Invoke/Toggle/Select Pattern，自带帧差验证 |
| `win_type` | 动作 | 聚焦并输入文本（中文剪贴板粘贴自动恢复并汇报 `clipboard_restored` / ValuePattern） |
| `win_hotkey` | 动作 | 发送快捷键（安全系统快捷键如 `win+r`/`win+d` 智能放行） |
| `win_scroll` | 动作 | 滚轮滚动（`up / down / left / right`） |
| `win_batch` | 动作 | 单次调用连续执行 `focus / hotkey / sleep / type / click / scroll`（最多 30 步），末尾统一帧差 |
| `win_screenshot` | Layer 3 | 视觉兜底截图（压缩 JPEG + Set-of-Mark 标框 + 坐标网格，纯文本模型可用 `save_only=True`） |
| `win_control_panel` | UI | 打开 Antigravity 内置交互式控制面板（所有安全开关工具均标记 `visibility: ["app"]`，AI 模型不可见） |

---

## 开发与打包

```powershell
# 运行全量单元测试
uv run pytest -v

# 重新构建 Antigravity 控制面板（修改 plugins/antigravity/ui/src/* 后）
node plugins/antigravity/ui/build.mjs

# 打包 DSH 插件市场发布包 (.tgz)
cd plugins/dsh
npm pack
```

## License

[MIT](LICENSE)

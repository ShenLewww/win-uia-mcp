# SudoWin (`dsh-win-uia`) — Windows 桌面授权与自动化中枢（DSH 原生插件）

专为 **DeepSeek Harness (DSH)** 定制的原生 Windows 桌面授权与自动化中枢，零外部 npm 依赖，配合开源核心 `win-uia-mcp` 实现**三层感知极省 Token + 零焦点抢夺全局热键审批 + 按工作区差异化授权**。

## DSH 专属特色
1. **原生左侧栏主面板（「SudoWin」）**：完整融入 DSH 浅/深色主题与主画布，极简留白 + 丝滑弹簧过渡动效。
2. **按工作区差异化桌面权限（DSH 专属）**：通过 `ctx.tools.guard` 为每个 DSH 工作区独立设定 **`完整操控` / `仅只读感知` / `禁用`**（例如给学习/维护区设为只读，给自动化工作区设为完整操控）。
3. **三层省 Token & 省视觉费用看板**：实时统计 Layer 1 UIA / Layer 2 Windows 原生 WinRT OCR (~0.2s) / Layer 3 截图兜底占比、已省多模态截图次数与估算省费。
4. **屏幕底部置顶审批浮卡（不抢焦点 + 全局热键 + 果冻提示音）**：
   - 全自动 / 动作确认 / 严格确认三档热切换；
   - 支持自由选择全局放行快捷键（`Enter/5/Esc`、`Alt+Y/Alt+5/Alt+N`、`F8/F9/F10` 或单独微调），全屏应用内无需动鼠标即可盲按放行；
   - 内置柔润果冻音效，支持面板一键静音与「预览浮卡」试听。
5. **进程优先自身 Harness 保护 + 一键体检向导**：自动识别并锁定 DSH 自身窗口（支持 5 / 15 / 30 分钟临时放行到期自动上锁），内置 8 项市场用户环境体检与一键挂载向导。

## 市场用户 2 步上手

### 第 1 步：在 DSH 插件市场安装 `dsh-win-uia`
在 DSH 插件市场搜索并安装 **`dsh-win-uia`** 后重启 DSH，左侧栏会出现 **「桌面操控」** 入口。

### 第 2 步：安装 Python 核心并一键挂载（Windows 10/11）
在 PowerShell 运行：

```powershell
git clone https://github.com/ShenLewww/win-uia-mcp.git "$HOME\.win-uia-mcp"
uv sync --directory "$HOME\.win-uia-mcp" --python 3.12 --extra ocr
```

随后在 DSH 左侧打开 **「桌面操控」** 面板：
- 面板会自动发现 `$HOME\.win-uia-mcp`（也可通过环境变量 `WIN_UIA_MCP_DIR` 指定自定义目录）；
- 点击面板顶部的 **「一键挂载到 DSH」** 按钮（自动备份并写入 `~/.dsh/cordis.patch.yml`），重启 DSH 即可让小深开始高效操控桌面！

## 安全与隐私说明
- 所有接口仅监听本机回环地址（`127.0.0.1` / `::1`），零云端遥测；
- 审计日志自动对输入文本脱敏，敏感窗口（密码管理器、网银、支付、UAC 等）默认硬拦截；
- 任何时候按下 **`Ctrl+Alt+F12`** 立即全局急停熔断，按一次 **`ESC`** 解除。

## License
[MIT](LICENSE)

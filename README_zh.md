# QuickAsk 中文说明

QuickAsk 是一款桌面悬浮 AI 助手。读到需要解释的段落、看到报错截图，或想问一份日志时，可以在当前窗口直接唤起 QuickAsk，把选中的内容带进对话。

[English](./README.md) | 简体中文 | [下载最新版](https://github.com/longgangda/QuickAsk/releases/latest)

<p align="center">
  <img src="./docs/hero-dark.png" alt="QuickAsk 悬浮窗口的深色界面示例" width="680" />
</p>

[代码对话](./docs/chat-code.png) · [浅色界面](./docs/light-mode.png) · [模型通道设置](./docs/settings-quick-add.png)

## 快速开始

从 [GitHub Releases](https://github.com/longgangda/QuickAsk/releases/latest) 下载对应的压缩包。便携发行版附带运行所需的依赖，无需另装 Python。

| 平台 | 下载文件 | 启动方式 |
| --- | --- | --- |
| Windows x64 | `QuickAsk-Windows-x64.zip` | 解压后双击 `QuickAsk.exe` |
| macOS（Apple 芯片） | `QuickAsk-macOS-arm64.zip` | 解压 `QuickAsk.app` 到 `/Applications`，开源未签名包首次运行前先执行 `xattr -cr /Applications/QuickAsk.app` |
| Linux x64 | `QuickAsk-Linux-x64.tar.gz` | 解压后运行 `./QuickAsk/QuickAsk` |

打开 **设置 → 模型与网络**，可以选择 **Continue with ChatGPT** 登录，通过「快速添加模型通道」接入在线模型，或者扫描已经启动的 Ollama、LM Studio。保存后就能提问。macOS 的全局快捷键和截屏需要「辅助功能」与「屏幕录制」权限；Linux 的 X11 会话可安装 `xdotool` 支持快捷键自动复制选中文字。

## 提问、贴屏和参考图画板

- **划词提问**：选中文字后按 `Alt + Q`，浮窗会带入选区并尽量恢复原来的剪贴板内容。没有选中文字时，同一个快捷键会进入截图。浮窗已聚焦或置顶时再按 `Alt + Q`，可直接拉起截图并追加到当前多图提问中。
- **截图、共享屏幕与附件提问**：按 `Alt + Shift + Q` 可直接截图（Windows 下单击自动选中鼠标下的窗口，拖动自由框选，按空格选中当前屏幕）。截图可用于提问、复制、贴屏或放入画板。点击输入框旁的 `+` 工具菜单可附加本地文件、开关 **共享屏幕**（开启后每次提问自动附带当前屏幕画面）或 **联网搜索**。图片、文本、代码、配置和日志也可直接拖入对话。看图需要模型支持图片输入；长文本可能截断，PDF、Word 等二进制文档需先转为文本或图片。
- **单图贴屏**：把报错、参考图或设计稿留在桌面上对照。支持置顶、缩放、透明度、旋转和翻转，也能送回 QuickAsk 提问。按住 `Ctrl` 拖动贴图，可直接拖入支持接收图片的聊天窗口或编辑器。
- **B 站视频贴屏（Windows）**：右键托盘选择「B 站视频贴屏」，粘贴视频网址或含 `b23.tv` 链接的分享文字。移动鼠标显示控制条，单击画面播放或暂停，拖动画面移动，拖动右下角缩放；关闭时记住窗口位置和大小。默认按 `F8` 播放/暂停，`F7` 后退 5 秒，`F9` 前进 5 秒，`F10` 切换下一集，`Alt + X` 开关鼠标穿透（再次打开同一托盘项可解除穿透或关闭视频）。在 **设置 → 通用与规则 → B 站视频贴屏** 中可修改快捷键、快进/快退步长（1–120 秒）和不透明度（20%–100%）。快捷键仅在贴屏期间占用；游戏建议使用无边框窗口模式。需安装 Microsoft Edge，独立临时窗口不沿用日常浏览器的登录状态。
- **参考图画板（RefBoard）**：把多张截图或参考图放在一起对比。支持拖入本地图片、从网页拖图或粘贴图片，也支持多选、紧凑网格排版、撤销和重做，并可选中多张图一起提问。`.qref` 画板文件同时保存图片和排版，复制一个文件即可带走整块画板，且自动保存上次使用的内容。

浮窗支持流式显示 Markdown，包括代码高亮、表格和列表。窗口可置顶、自由缩放，支持深色和浅色主题；互动背景（「字符鲨鱼」「呼吸点阵」）、字号和排版密度可在 **设置 → 外观与排版** 中调整。

## ChatGPT 订阅与 Codex

在 **设置 → 模型与网络** 选择 **Continue with ChatGPT**，通过系统浏览器授权。符合条件的账号可以使用 ChatGPT 订阅额度，选择 ChatGPT 分组中的模型即可直接提问或发送截图。凭据保存在本机加密文件中，Windows 使用 DPAPI，macOS 和 Linux 需要可用的系统钥匙串。可在同一页刷新模型、管理用量或退出登录。

已安装并通过 ChatGPT 登录 Codex CLI 的用户也可以选择 Codex 通道。QuickAsk 会在后台预热并复用会话，空闲 30 分钟后释放，模型菜单按可用档位显示推理强度。

## 模型通道与用量查看

QuickAsk 通过你配置的通道发送请求。通道决定可用模型、图片输入、联网等能力，也决定问题发往哪台服务。

| 需求 | 支持的入口 | 需要知道的区别 |
| --- | --- | --- |
| 使用 ChatGPT 订阅 | **Continue with ChatGPT** | 走浏览器 OAuth 授权，支持文本和截图提问，用量在 [ChatGPT 设置](https://chatgpt.com/settings/usage) 查看 |
| 连接在线模型 | OpenAI、Google Gemini、DeepSeek、OpenRouter 等内置预设 | 通常需要服务商提供的 API Key。处理截图时选支持图片输入的模型；聚合服务商不同模型能力各异 |
| 连接自定义服务 | **Custom**，接入兼容 OpenAI 协议的服务（如阿里云百炼、Kimi、硅基流动或自建服务） | 填写接口地址（Base URL）、密钥和模型，需要账户开通对应 API 权限 |
| 本机运行模型 | Ollama 或 LM Studio | 先启动本地服务，再在 QuickAsk 里扫描。默认本机地址通常无需密钥，请求发往本机 |
| 使用已安装的命令行助手 | Antigravity、Claude Code、Codex 等本机 CLI 通道 | 可用于普通对话。QuickAsk 自带的工作区文件工具和修改审批需要支持工具调用的 API 模型 |

- **底栏用量与余额**：切换到支持的通道时，输入栏底部会显示用量入口——**DeepSeek** 支持查询账户余额并设置低余额提醒阈值；**Gemini** 展示本机今日/累计请求与 Token 统计并可直达 AI Studio 用量页；**Codex** 显示本机 5 小时和每周剩余比例；**ChatGPT 订阅** 可一键打开官方用量页。
- **自动识别与联网**：QuickAsk 可根据部分密钥格式识别服务商，也可在通道表单中点「测通并拉取模型」。默认预设下自动识别可能向多个候选服务商测试同一把密钥；接入第三方或自建服务时，可选 **Custom** 明确填写接口地址跳过探测。联网搜索能力取决于当前通道与模型（Gemini 使用对应服务的搜索能力）。进阶配置示例见 [config.example.json](./config.example.json)，包括代理、上下文长度和会话转交目标。

## 角色、上下文与长期记忆

| 功能 | 管什么 | 适合什么时候用 |
| --- | --- | --- |
| **角色预设** | 改变回答方式。QuickAsk 内置「QuickAsk 助手」「编程搭档」「精准翻译」「写作润色」，也可以编辑角色规则 | 经常在日常问答、排查代码、中英互译和润色之间切换 |
| **对话压缩 `/compact`** | 由当前模型总结已有对话，保留原始记录。后续请求使用摘要和较新的对话 | 同一问题已经聊了很多轮，希望带着结论继续。「主窗口继续」会把摘要和草稿等对话内容复制到剪贴板，便于粘贴到对应应用 |
| **长期记忆 `memory.md`** | 为多个对话提供共同偏好。默认关闭「随提问发送长期记忆」，开启后随请求发送 | 想一直使用某种语言、单位或输出格式。文件用 UTF-8 编码，内容应在 8,000 字符以内 |

角色、长期记忆与历史轮数都在 **设置 → 通用与规则**。历史对话保存在本机 `history.db`，可在浮窗中重新打开、检索或清空。

## Agent 模式与文件修改

普通对话可分析你主动带入的文件。打开 **Agent 模式** 并选择工作区后，模型还可以列出目录、搜索内容、读取文本并提出修改，适合在项目文件夹内定位报错、更新文档或修改小段代码。

QuickAsk 内置文件工具只在你选定的工作区内操作。读取和搜索可直接执行，创建或改写文件前会显示修改对比，等你确认后才写入；需要撤销时在原工作区找到对应记录即可。应用会记住最近使用的 5 个工作区，切换前请先结束或停止当前的 Agent 请求。

## 数据位置、密钥与更新

首次启动会创建 `config.json`。默认情况下，设置、历史数据库 `history.db` 和长期记忆 `memory.md` 使用同一个用户配置目录，便携包解压后也会读写同一目录。

| 平台 | 默认配置目录 |
| --- | --- |
| Windows | `%APPDATA%\QuickAsk\` |
| macOS | `~/Library/Application Support/QuickAsk/` |
| Linux | `~/.config/quickask/`，设有 `XDG_CONFIG_HOME` 时使用该目录下的 `quickask/` |

- **在线通道** 会把本次问题和所附的图片、文本发给对应服务商。对话上下文、长期记忆和 Agent 读取的工作区内容也可能随请求发送。单纯贴屏或在画板里整理图片时，图片留在本地。
- **API 密钥与凭据**：推荐使用 `env:变量名` 从环境变量读取，或启用系统凭据库（Windows 凭据管理器 / macOS 钥匙串 / Linux Secret Service）。Gemini 密钥通过请求头 `x-goog-api-key` 发送且不写入 URL，报错信息自动脱敏。直接填写密钥且系统凭据库不可用时，密钥可能保存在 `config.json` 中。
- **截图目录和保留天数** 可在设置中调整，保留天数设为 `0` 即关闭自动清理。
- **检查更新**：可在 **设置 → 通用与规则 → 检查更新** 查询 GitHub Releases。Windows 打包版支持在应用内下载并安装新版 ZIP，更新时保留设置和对话历史；macOS 和 Linux 通过发布页下载新包。

## 常用快捷键

设置中可将 `F1` 至 `F12` 单独绑定为快捷键，实际可用性取决于系统和其他应用的占用情况。Windows 截图时，单击选择鼠标下的窗口，拖动自由框选，按空格选择当前屏幕。

| 快捷键 | 作用 |
| --- | --- |
| `Alt + Q` | 智能提问：获取选区文字、进入截图，或浮窗聚焦时追加截图 |
| `Alt + Shift + Q` | 直接进入窗口/区域截图 |
| `Ctrl + Alt + Q` | 显示或隐藏 QuickAsk 浮窗 |
| `Ctrl + N` | 新开对话 |
| `/` | 打开快捷指令菜单（`/explain`、`/translate`、`/fix`、`/summarize`、`/compact`、`/capture`、`/new`） |
| `Esc` | 关闭当前菜单/设置、停止回答或隐藏浮窗（随当前状态变化） |

全局快捷键可在设置中修改并检测系统冲突。

## 从源码运行与打包

项目使用 Python 3.10+、PyQt6 和 Qt WebEngine。在项目根目录安装依赖并运行：

```powershell
python -m pip install -r requirements.txt
python app.py --demo
```

三平台打包脚本分别为 [build_windows.ps1](./packaging/build_windows.ps1)、[build_macos.sh](./packaging/build_macos.sh) 和 [build_linux.sh](./packaging/build_linux.sh)。推送版本标签（如 `v1.3.0`）会自动触发 GitHub Actions 完成三平台测试、打包并发布到 GitHub Releases。

运行完整单元测试（无界面 WebEngine 用例与 CI 一致）：

```powershell
$env:QT_QPA_PLATFORM='offscreen'; $env:QTWEBENGINE_DISABLE_SANDBOX='1'; $env:QTWEBENGINE_CHROMIUM_FLAGS='--disable-gpu'
python -m unittest discover -s tests -v
```

界面的玻璃边缘折射基于开源 Liquid Glass 方案，渲染参数见 [web/liquid-glass.js](./web/liquid-glass.js)。

## 许可证

QuickAsk 使用 MIT 许可证，见 [LICENSE](./LICENSE)。

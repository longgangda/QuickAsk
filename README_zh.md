# QuickAsk

**Ask anything, quietly.** 一款轻量、高颜值的桌面悬浮 AI 助手——在任意软件中按下全局快捷键即可无损划词或高清框选截屏，无需切换窗口即可获得流式回答。

[English](./README.md) | 简体中文

<p align="center">
  <img src="./docs/hero-dark.png" alt="QuickAsk 暗黑冷玻璃主界面" width="680" />
</p>

> **平台支持**：当前原生支持 **Windows 10 / 11**（Win32 全局热键、高 DPI 零偏移框选截屏、无损剪贴板还原）。macOS 与 Linux 支持在后续计划中。

## 界面预览

| 流式对话与代码高亮 | 极雅浅白纸墨主题 | 30 秒图形化接入通道 |
| :---: | :---: | :---: |
| ![流式对话](./docs/chat-code.png) | ![浅色主题](./docs/light-mode.png) | ![快速添加通道](./docs/settings-quick-add.png) |

## 核心特性

- **智能划词 / 框选（`Alt+Q`）**：选中文字时自动无损抓取并还原剪贴板；未选中文字时自动切入全屏框选截屏。
- **强制框选截屏（`Alt+Shift+Q`）**：支持高分屏与多显示器精准裁剪，大图自动等比压缩防接口超限。
- **多通道零锁定**：仅依赖 Python 标准库 + PyQt5，原生支持 **OpenAI**、**Google Gemini**、**DeepSeek**、**OpenRouter**、**Ollama / LM Studio** 本地免 Key 模型及任意 OpenAI 兼容接口。
- **30 秒免 JSON 上手**：首次启动无 `config.json` 自动生成默认配置；设置页内置**「快速添加模型通道」**表单与一键扫描本地模型，保存即热生效，无需重启。
- **顺手交互细节**：流式增量 Markdown（支持表格、有序/无序列表、代码高亮与安全链接）、拖拽本地代码/文本/图片文件、`/` 斜杠指令、浅色/深色主题持久化、窗口真置顶、右下角自由拖拽调窗、右键快捷复制粘贴、自动中英文切换。
- **安全与隐私**：支持 `env:环境变量名` 与可选系统钥匙串（`keyring`）加密存储密钥、Gemini 密钥仅通过 `x-goog-api-key` 请求头传递、报错文案自动脱敏、支持自动清理过期历史截图。

## 快速开始

### 1. 环境要求
- Windows 10 / 11
- Python **3.9+**

### 2. 安装依赖
```bash
git clone https://github.com/longgangda/QuickAsk.git
cd QuickAsk
pip install -r requirements.txt
# 可选：安装 keyring 后图形化输入的 API Key 自动加密存入 Windows 凭据管理器
# pip install keyring
```

### 3. 启动运行
```bash
# 启动并立即弹出主浮窗
python app.py --demo

# 或静默启动到系统托盘（无控制台黑框）
pythonw quickask.pyw
```

首次启动会自动创建 `config.json`。点击浮窗左上角**设置（齿轮）图标 → 模型与网络**：
- 可在**「快速添加模型通道」**选择 OpenAI / Gemini / DeepSeek / OpenRouter / Ollama 一键接入；
- 或点击**「开始扫描」**自动发现本机 Ollama / LM Studio 或环境变量里的 API Key，并支持**「一键适配全部」**。

## 极速“秒回”通道推荐（国内 / 海外 / 本地）

如果想获得**按回车 0.2~0.9 秒就开始刷刷吐字**的“秒回”体验，推荐直接接入轻量化直连 HTTP API 或本地显卡小模型（尽量避开自带大量插件与工具上下文的重型编程 CLI，这类 CLI 单轮通常需要 8~10 秒）：

### 国内用户（免代理直连，最省心）
无需折腾代理、没有跨国网络握手延迟，响应最稳最快：

| 推荐通道 | 首字速度 | 费用 | 在 QuickAsk 中怎么配 |
| :--- | :---: | :--- | :--- |
| **智谱清言**（`glm-4-flash`） | **0.3~0.8 秒** | 官方提供免费额度 | 设置 → 快速添加 → 选 **Custom**，接口填 `https://open.bigmodel.cn/api/paas/v4` |
| **硅基流动（SiliconFlow）**（轻量 Qwen 等） | **0.3~0.8 秒** | 提供多款免费模型 | 设置 → 快速添加 → 选 **Custom**，接口填 `https://api.siliconflow.cn/v1` |
| **DeepSeek**（`deepseek-chat`） | **0.4~0.9 秒** | 极低价，直连稳定 | 设置 → 快速添加 → 选 **DeepSeek**，填入 Key 即可 |
| **豆包（火山方舟）/ 通义千问** | **0.4~0.9 秒** | 低价，免代理直连 | 设置 → 快速添加 → 选 **Custom**，填入对应 OpenAI 兼容地址与 Key |

### 海外 / 有代理用户（超快推理与多模态）
| 推荐通道 | 首字速度 | 费用 | 在 QuickAsk 中怎么配 |
| :--- | :---: | :--- | :--- |
| **Groq / Cerebras**（专用加速芯片） | **0.2~0.4 秒** | 提供免费额度 | 设置 → 快速添加 → 选 **Custom**（OpenAI 兼容地址 + Key），全网最快 |
| **Google Gemini**（`gemini-3.5-flash-lite` 等） | **0.5~1.5 秒** | AI Studio 有免费额度 | 设置 → 快速添加 → 选 **Gemini**（原生支持截屏识图） |
| **OpenAI**（`gpt-4o-mini`）/ **OpenRouter** | **0.5~1.2 秒** | 按量 / 含免费模型 | 设置 → 快速添加 → 选 **OpenAI** 或 **OpenRouter** |

### 本地离线运行（不限地区，永久免费免 Key）
- **Ollama / LM Studio**（推荐 `qwen2.5:7b`、`qwen3:4b` 等轻量模型）：在有独立显卡（建议 6~8 GB 及以上显存）的电脑上首字仅 **0.2~0.6 秒**，完全断网可用、零费用、隐私不出本机。本地启动后在 QuickAsk 点击 **「开始扫描 → 一键适配」** 即可自动接入。

## 对话压缩与长期记忆

- 完成一轮对话后，输入 `/compact`，用当前模型生成摘要。原消息仍可回看，后续提问使用摘要与更新的对话轮次。「主窗口继续」会复制摘要、更新的消息和当前草稿。
- 在「设置 → 通用与规则」点「编辑 memory.md」，编辑配置文件旁边的记忆文件。需要在不同会话中随提问发送时，开启「随提问发送长期记忆」并保存设置。开关默认关闭，文件请使用 UTF-8 编码并控制在 8,000 字符以内。

## Agent 工作区

开启 Agent 模式后，点工作区旁的「切换」，可以选择最近授权的 5 个目录之一，也可以选择其他文件夹。切换前先结束或停止正在执行的 Agent 请求。如需撤销之前的文件修改，请先切回修改发生的工作区。

## 默认快捷键

| 快捷键 | 功能 |
| :--- | :--- |
| `Alt+Q` | 智能划词提问（无选中内容时自动进入框选截屏） |
| `Alt+Shift+Q` | 强制框选截屏 |
| `Ctrl+N` | 新开对话 |
| `/` | 唤起斜杠指令菜单（`/explain`、`/translate`、`/fix`、`/summarize`、`/capture`、`/new`） |
| `Esc` | 逐级关闭菜单 / 设置页 / 停止生成 / 隐藏浮窗 |

所有全局快捷键均可在设置页自由录制修改并实时生效。

## 打包 Windows 免安装 `.exe`

```powershell
# 一键生成 dist/QuickAsk/QuickAsk.exe 与 dist/QuickAsk-Windows-x64.zip
./packaging/build_windows.ps1
```

推送版本标签（例如 `git tag v1.0.0; git push origin v1.0.0`）即可触发 GitHub Actions 自动构建并发布到 GitHub Releases。

## 运行测试

```bash
python -m unittest discover -s tests -v
```

## 开源协议

基于 MIT 协议开源，详见 [`LICENSE`](./LICENSE)。

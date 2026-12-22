# QuickAsk

**Ask anything, quietly.** A lightweight floating AI assistant for your desktop — highlight text, capture a window or screen region, or share your screen with a global hotkey and get streaming answers without leaving your current app.

English | [简体中文](./README_zh.md) | [Download Latest](https://github.com/longgangda/QuickAsk/releases/latest)

<p align="center">
  <img src="./docs/hero-dark.png" alt="QuickAsk Dark Glass UI" width="680" />
</p>

> **Platform Support**: Built with **PyQt6** and **Qt WebEngine** for **Windows 10 / 11**, **macOS (Apple Silicon)**, and **Linux (x64)** — with native/cross-platform global hotkeys, high-DPI capture, Pin-to-Screen, Bilibili Video Pin (Windows), and RefBoard.

## Screenshots

| Streaming Code & Context | Light Paper-Ink Theme | 30-Second Visual Provider Setup |
| :---: | :---: | :---: |
| ![Streaming Chat](./docs/chat-code.png) | ![Light Mode](./docs/light-mode.png) | ![Quick Add Provider](./docs/settings-quick-add.png) |

## Quick Start

### Option A: Portable Release (Recommended, No Python Required)
1. Download the archive for your OS from [GitHub Releases](https://github.com/longgangda/QuickAsk/releases/latest):
   - **Windows x64**: `QuickAsk-Windows-x64.zip` → extract and double-click **`QuickAsk.exe`**.
   - **macOS (Apple Silicon)**: `QuickAsk-macOS-arm64.zip` → extract `QuickAsk.app` to `/Applications`. Because open-source builds are unsigned, run `xattr -cr /Applications/QuickAsk.app` before first launch, and grant **Accessibility** and **Screen Recording** permissions in *System Settings → Privacy & Security*.
   - **Linux x64**: `QuickAsk-Linux-x64.tar.gz` → extract and run `./QuickAsk/QuickAsk` (optional: install `xdotool` on X11 for auto-copy on hotkey).
2. Open **Settings (top-left gear) → Models & Net** to sign in with ChatGPT, connect an online API provider via **Quick Add**, or click **Scan Now** to detect local Ollama / LM Studio models and API key environment variables.

### Option B: Run from Source
- Requires **Python 3.10+** on Windows 10 / 11, macOS 13+, or Linux (x64).

```bash
git clone https://github.com/longgangda/QuickAsk.git
cd QuickAsk
pip install -r requirements.txt
# Optional on Windows: enable OS Credential Manager storage for API keys
# (macOS/Linux install keyring automatically via requirements.txt; ChatGPT login on Windows uses DPAPI directly)
# pip install keyring

# Run with an immediate preview window
python app.py --demo

# Or launch silently into the system tray (no console window)
pythonw quickask.pyw
```

## Ask, Capture, Pin & RefBoard

- **Smart Ask (`Alt+Q`)**: Captures highlighted text and restores your previous clipboard afterward. When nothing is selected, the same hotkey launches screen capture. When the QuickAsk window is already focused or pinned, pressing `Alt+Q` captures another screenshot and appends it to the current prompt.
- **Region & Smart Window Capture (`Alt+Shift+Q`)**: High-DPI screen capture with an inline action bar — send to AI, copy, **Pin to Screen**, or add to **RefBoard**. On Windows, click once to snap to the window under the cursor, drag to select a custom region, or press `Space` to capture the current display. Drag-and-drop images, text, code, config, or log files directly into the composer.
- **Composer Tools (`+` Menu)**: Attach local files, toggle **Screen Share** (automatically sends a fresh screenshot of your current display with each prompt), or toggle **Web Search** when supported by the active model/provider.
- **Pin to Screen**: Keep an error screenshot, spec, or design reference floating on top with zoom, opacity, rotate, flip, send-back-to-AI, and **`Ctrl + Left-Drag`** drag-out into chat apps, browsers, or editors.
- **Bilibili Video Pin (Windows)**: Right-click the tray icon and choose **Bilibili Video Pin**, then paste a Bilibili URL or share text containing a `b23.tv` link. Move the cursor to reveal controls, click the video to play/pause, drag to move, and drag the bottom-right corner to resize (window position and size are remembered). Default shortcuts: `F8` play/pause, `F7` seek back 5s, `F9` seek forward 5s, `F10` next episode, `Alt+X` toggle click-through (open the tray item again to exit click-through or close). Shortcuts, shared seek step (1–120s), and opacity (20%–100%) are configurable in **Settings → General → Bilibili Video Pin** and are only bound while a video is pinned. Requires Microsoft Edge (runs in an isolated temporary profile without reusing your regular browser login; borderless windowed mode is recommended for games).
- **RefBoard (Reference Canvas)**: Arrange multiple screenshots or local/web images on an infinite canvas with multi-select, tight grid packing, undo/redo, auto-save, and send-selected-to-AI. Save and share entire boards as single `.qref` files.
- **Streaming UI & Interactive Backgrounds**: Streams Markdown with syntax highlighting, tables, and lists in Dark or Light Paper-Ink themes, with Liquid Glass refraction (`web/liquid-glass.js`), adjustable font size/density, and interactive **ASCII Sharks** and **Breathing Dots** backgrounds in **Settings → Appearance**.

## ChatGPT Plans & Codex

Choose **Continue with ChatGPT** in **Settings → Models & Net** to authorize QuickAsk in your browser. Eligible accounts can use their ChatGPT plan for text and image requests. Credentials are encrypted locally using Windows DPAPI or a key protected by the system keyring on macOS and Linux. Refresh models, manage usage, or sign out in the same settings pane.

The separate **Codex** option uses your local Codex CLI signed in with ChatGPT. QuickAsk warms up the process in the background, reuses conversations, and releases the process after 30 idle minutes. The model menu exposes available reasoning levels.

## Supported Providers & Usage Monitoring

| Provider | Type | Recommended Key Config | Vision (Screenshots) |
| :--- | :--- | :--- | :---: |
| **ChatGPT Plan** | `chatgpt_plan` | Browser OAuth (**Continue with ChatGPT**) | Yes |
| **OpenAI** | `openai_compat` | `env:OPENAI_API_KEY` | Yes |
| **Google Gemini** | `gemini` | `env:GEMINI_API_KEY` | Yes |
| **DeepSeek** | `openai_compat` | `env:DEEPSEEK_API_KEY` | Text |
| **OpenRouter** | `openai_compat` | `env:OPENROUTER_API_KEY` | Model-dependent |
| **Custom OpenAI-Compatible** | `openai_compat` | API key or `env:VAR_NAME` | Model-dependent |
| **Ollama / LM Studio** | `openai_compat` | Not required (local) | Model-dependent |
| **Local CLIs** (Codex / Claude Code / Antigravity) | `codex_cli` / CLI | Local CLI login | CLI-dependent |

- **Usage & Quota Indicator**: The composer footer shows provider usage when available — live **DeepSeek** balance with a configurable low-balance alert threshold, **Gemini** local request/token totals with a shortcut to AI Studio usage, **Codex** 5-hour and weekly remaining quota percentages, and a direct link to [ChatGPT usage settings](https://chatgpt.com/settings/usage) for ChatGPT Plan models.
- **Auto-Detection & Config**: QuickAsk can identify some API keys by format and probe endpoints via **Test & Fetch Models** (use **Custom** with an explicit Base URL to skip multi-provider probing). See [`config.example.json`](./config.example.json) for manual proxy, handoff, and context options.

## Fast Response Guide (Sub-Second Replies)

For instant, typewriter-fast replies (typically **0.2–0.9s** to first token), connect a direct HTTP API or local GPU model in **Settings → Models & Net** instead of heavy agentic CLIs:

### Global / International Users
| Option | Typical Latency | Cost | How to Connect in QuickAsk |
| :--- | :---: | :--- | :--- |
| **Groq / Cerebras** (ultra-fast inference chips) | **0.2–0.4s** | Free tier available | **Quick Add → Custom** (OpenAI-compatible Base URL + API Key) |
| **Google Gemini** (`gemini-3.5-flash-lite` / `gemini-flash-lite-latest`) | **0.5–1.5s** | Free tier on AI Studio | **Quick Add → Gemini** (supports screenshot vision) |
| **OpenAI** (`gpt-4o-mini`) / **OpenRouter** | **0.5–1.2s** | Pay-as-you-go / free models | **Quick Add → OpenAI / OpenRouter** |

### Mainland China Users (No Proxy Required)
| Option | Typical Latency | Cost | How to Connect in QuickAsk |
| :--- | :---: | :--- | :--- |
| **Zhipu AI** (`glm-4-flash`) | **0.3–0.8s** | Free tier available | **Quick Add → Custom** (`https://open.bigmodel.cn/api/paas/v4`) |
| **SiliconFlow (硅基流动)** (Qwen / GLM lightweight models) | **0.3–0.8s** | Free models available | **Quick Add → Custom** (`https://api.siliconflow.cn/v1`) |
| **DeepSeek** (`deepseek-chat`) / **Doubao** / **Qwen (DashScope)** | **0.4–0.9s** | Low cost, direct access | **Quick Add → DeepSeek** (or **Custom** for Doubao / DashScope) |

### Local Offline (All Regions, Free & Private)
- **Ollama / LM Studio** (e.g., `qwen2.5:7b`, `qwen3:4b`): **0.2–0.6s** on a dedicated GPU (6–8 GB+ VRAM recommended), zero network latency, no API key needed. Once running locally, click **Scan Now → One-Click Adapt** in QuickAsk to connect automatically.

## Personas, Context, History & Memory

- **Persona Presets**: Built-in presets (**QuickAsk Assistant**, **Coding Partner**, **Accurate Translator**, **Writing Polish**) plus custom system instructions in **Settings → General**.
- **Conversation Compaction (`/compact`)**: Enter `/compact` after a completed turn to summarize the conversation with the current model while keeping the original transcript. Follow-up turns use the summary plus newer messages, and **Continue in Main App** copies the compressed context and any draft to the clipboard.
- **Long-Term Memory (`memory.md`)**: In **Settings → General**, click **Edit memory.md** to open the shared memory file beside `config.json`. Enable **Send Saved Memory with Prompts** (off by default) to include it across chats. Save as UTF-8 within 8,000 characters.
- **Local History**: Conversations are stored locally in `history.db` and can be reopened, searched, or cleared from the popup.

## Agent Workspaces

Enable **Agent Mode** and authorize a folder to let tool-capable API models list directories, search files, read text, and propose edits strictly inside that workspace. File creation and edits show a diff for approval before writing, and edits can be undone inside their original workspace. Select **Change** to reopen any of the 5 most recently authorized folders; finish or stop the active Agent request before switching workspaces.

## Data Locations, Security & Updates

On first launch, QuickAsk stores `config.json`, `history.db`, and `memory.md` in your user config directory (portable builds use the same directory):

| Platform | Default Config Directory |
| :--- | :--- |
| Windows | `%APPDATA%\QuickAsk\` |
| macOS | `~/Library/Application Support/QuickAsk/` |
| Linux | `~/.config/quickask/` (or `$XDG_CONFIG_HOME/quickask/`) |

- **Keys & Secrets**: Prefer `env:VAR_NAME` references or OS credential storage (Windows Credential Manager / macOS Keychain / Linux Secret Service). Gemini API keys are sent in the `x-goog-api-key` header rather than URLs, and secrets are masked in error messages.
- **Screenshots**: Storage folder and retention days are configurable in Settings (`0` disables auto-cleanup). Pin-to-Screen and RefBoard stay local unless you explicitly send an image to an online model.
- **Updates**: Check **Settings → General → Check for Updates** against GitHub Releases. Packaged Windows builds can download and install the matching ZIP in-app while preserving settings and history; macOS and Linux link to the Releases page.

## Default Shortcuts

You can assign `F1` through `F12` individually when not reserved by the OS or other apps. In Windows capture mode, click to select a window, drag for a custom region, or press `Space` to select the current display.

| Shortcut | Action |
| :--- | :--- |
| `Alt+Q` | Smart Ask (capture selected text, launch capture, or append another shot when QuickAsk is focused) |
| `Alt+Shift+Q` | Force region / window capture |
| `Ctrl+Alt+Q` | Show or hide the QuickAsk popup |
| `Ctrl+N` | Start a new chat |
| `/` | Open slash commands (`/explain`, `/translate`, `/fix`, `/summarize`, `/compact`, `/capture`, `/new`) |
| `Esc` | Dismiss menus / Settings / stop generation / hide popup |

All global hotkeys can be customized and checked for system conflicts in Settings.

## Packaging & Tests

Portable packages can be built locally for each OS:

```powershell
# Windows: builds dist/QuickAsk/QuickAsk.exe and dist/QuickAsk-Windows-x64.zip
./packaging/build_windows.ps1
```

```bash
# macOS (Apple Silicon / Intel): builds dist/QuickAsk-macOS-*.zip
bash packaging/build_macos.sh

# Linux x64: builds dist/QuickAsk-Linux-x64.tar.gz
bash packaging/build_linux.sh
```

Pushing a version tag (for example, `git tag -a v1.3.0 -m "QuickAsk v1.3.0" && git push origin v1.3.0`) runs the test suite on Windows, macOS, and Linux via GitHub Actions and publishes all three platform archives to GitHub Releases.

Run the unit test suite locally (offscreen WebEngine tests mirror CI):

```bash
QT_QPA_PLATFORM=offscreen QTWEBENGINE_DISABLE_SANDBOX=1 QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu" python -m unittest discover -s tests -v
```

## License

MIT License — see [`LICENSE`](./LICENSE).

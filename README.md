# QuickAsk

**Ask anything, quietly.** A lightweight, glassmorphic floating AI assistant for your desktop — highlight any text or capture any screen region with a global hotkey and get instant streaming answers without leaving your current window.

English | [简体中文](./README_zh.md)

<p align="center">
  <img src="./docs/hero-dark.png" alt="QuickAsk Dark Glass UI" width="680" />
</p>

> **Platform Support**: Built with **PyQt6** for **Windows 10 / 11**, **macOS (Apple Silicon)**, and **Linux (x64)** — featuring native/cross-platform global hotkeys, high-DPI region capture, lossless clipboard selection, Pin-to-Screen, and RefBoard.

## Screenshots

| Streaming Code & Context | Light Paper-Ink Theme | 30-Second Visual Provider Setup |
| :---: | :---: | :---: |
| ![Streaming Chat](./docs/chat-code.png) | ![Light Mode](./docs/light-mode.png) | ![Quick Add Provider](./docs/settings-quick-add.png) |

## Highlights

- **Smart Ask (`Alt+Q`)**: Automatically captures selected text (restoring your clipboard afterward) — or seamlessly launches region screenshot capture when nothing is selected.
- **Region Screenshot (`Alt+Shift+Q`), Pin-to-Screen & RefBoard**: High-DPI crisp area selection with an inline floating action bar — send to AI, copy, **Pin to Screen** (floating always-on-top image with zoom/opacity/rotate/flip and **`Ctrl + Left-Drag`** drag-out into chat apps/browsers/editors), or collect multiple shots onto the built-in **RefBoard** infinite reference canvas (`.qref` save/load, tight grid pack, undo/redo, drag local/web images).
- **Liquid Glass UI**: Real optical edge refraction powered by an adapted [`shuding/liquid-glass`](https://github.com/shuding/liquid-glass) (MIT) SDF + SVG `<feDisplacementMap>` shader across the floating composer and settings controls, with full Dark & Light Paper-Ink themes and customizable `web/liquid-glass.js` parameters.
- **Multi-Provider, Zero Vendor Lock-in**: Built-in support for **OpenAI**, **Google Gemini**, **DeepSeek**, **OpenRouter**, **Ollama / LM Studio** (local & keyless), and any OpenAI-compatible endpoint — using Python standard library + PyQt6.
- **30-Second Visual Setup**: Auto-generates a clean config on first launch and includes a built-in **Quick Add Provider** form inside Settings (no manual JSON editing required).
- **Thoughtful UX**: Incremental streaming Markdown (tables, ordered/unordered lists, syntax highlighting, safe links), drag-and-drop local text/code/image files, `/` slash commands, instant hot-apply settings without restart, dark/light themes, pin-on-top toggle, free bottom-right window resizing, and automatic English/Chinese locale detection.
- **Privacy & Safety First**: Recommends `env:VAR_NAME` environment variables or optional OS Keychain (`keyring`) storage for API keys, passes Gemini keys via `x-goog-api-key` headers (never in URLs), masks secrets in error messages, and supports auto-cleaning old screenshots.

## Quick Start

### Option A: Portable Release (Recommended, No Python Required)
1. Download the archive for your OS from [GitHub Releases](https://github.com/longgangda/QuickAsk/releases):
   - **Windows**: `QuickAsk-Windows-x64.zip` → extract and double-click **`QuickAsk.exe`**.
   - **macOS (Apple Silicon)**: `QuickAsk-macOS-arm64.zip` → extract `QuickAsk.app` to `/Applications`. Because open-source builds are unsigned, run `xattr -cr /Applications/QuickAsk.app` on first launch, and grant **Accessibility** + **Screen Recording** permissions in *System Settings → Privacy & Security*.
   - **Linux (x64)**: `QuickAsk-Linux-x64.tar.gz` → extract and run `./QuickAsk/QuickAsk` (optional: install `xdotool` on X11 for auto-copy on hotkey).
2. Open **Settings (top-left gear) → Models & Net** to add a provider or auto-scan local Ollama / LM Studio models.

### Option B: Run from Source
#### 1. Prerequisites
- Windows 10 / 11, macOS 13+ (Apple Silicon / Intel), or Linux (x64)
- Python **3.10+**

#### 2. Install Dependencies
```bash
git clone https://github.com/longgangda/QuickAsk.git
cd QuickAsk
pip install -r requirements.txt
# Optional: enable encrypted OS Keychain storage for API keys
# pip install keyring
```

#### 3. Run
```bash
# Run with immediate preview window
python app.py --demo

# Or launch silently into the system tray (no console window)
pythonw quickask.pyw
```

On first launch, QuickAsk automatically creates `config.json`. Click the **Settings (gear)** icon in the top-left corner → **Models & Net** to either:
- Use **Quick Add Provider** to connect OpenAI / Gemini / DeepSeek / OpenRouter / Ollama in seconds, or
- Click **Scan Now** to auto-detect local Ollama / LM Studio models or existing `OPENAI_API_KEY` / `GEMINI_API_KEY` / `DEEPSEEK_API_KEY` environment variables.

## ChatGPT plans and Codex

Choose **Continue with ChatGPT** in model settings to authorize QuickAsk in your browser. Eligible accounts can use their ChatGPT plan for text and image requests. Credentials are encrypted locally using Windows DPAPI or a key protected by the system keyring on macOS and Linux. Refresh models, manage usage or sign out in the same settings pane.

The separate Codex option uses your local Codex CLI signed in with ChatGPT. QuickAsk warms up the process, reuses conversations and releases the process after 30 idle minutes. The model menu shows available reasoning levels. The 5-hour and weekly percentages come from local Codex. Check [ChatGPT settings](https://chatgpt.com/settings/usage) for direct plan usage.

## Supported Providers

| Provider | Type | Recommended Key Config | Vision (Screenshots) |
| :--- | :--- | :--- | :---: |
| **OpenAI** | `openai_compat` | `env:OPENAI_API_KEY` | Yes |
| **Google Gemini** | `gemini` | `env:GEMINI_API_KEY` | Yes |
| **DeepSeek** | `openai_compat` | `env:DEEPSEEK_API_KEY` | Text |
| **OpenRouter** | `openai_compat` | `env:OPENROUTER_API_KEY` | Model-dependent |
| **Ollama / LM Studio** | `openai_compat` | Not required (local) | Model-dependent |

See [`config.example.json`](./config.example.json) for full manual configuration options (custom proxies, handoff targets, context limits).

## Fast Response Guide (Sub-Second Replies)

For instant, typewriter-fast replies (typically **0.2–0.9s** to first token), connect a lightweight direct HTTP API or a local GPU model in **Settings → Models & Net** instead of heavy agentic CLIs (which carry large tool/plugin prompts and take ~8–10s per turn):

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

## Conversation context

- Enter `/compact` after a completed turn to summarize the conversation with the selected model. The chat keeps its original messages. Follow-up prompts use the summary with newer turns, and **Continue in Main App** copies the same compressed context and any draft.
- In **Settings → General**, use **Edit memory.md** to open the memory file beside `config.json`. To include its contents in future prompts across chats, enable **Send Saved Memory with Prompts** and save settings. The switch starts off. Save the file as UTF-8 and keep it within 8,000 characters.

## Agent workspaces

In Agent mode, select **Change** to reopen one of the five most recently authorized folders or choose another folder. Finish or stop the active Agent request before switching. To undo an earlier file edit, switch back to the workspace where it was made.

## Default Shortcuts

You can assign F1 through F12 individually when available. In Windows capture mode, click to select a window, drag for a custom region, or press Space to select the current display.

| Shortcut | Action |
| :--- | :--- |
| `Alt+Q` | Smart Ask (capture selected text, or launch region screenshot) |
| `Alt+Shift+Q` | Force region screenshot |
| `Ctrl+N` | Start a new chat |
| `/` | Open slash commands (`/explain`, `/translate`, `/fix`, `/summarize`, `/capture`, `/new`) |
| `Esc` | Dismiss menus / Settings / stop generation / hide popup |

All global hotkeys can be customized and checked for system conflicts in Settings.

## Packaging (Windows Portable `.exe`)

```powershell
# Builds dist/QuickAsk/QuickAsk.exe and dist/QuickAsk-Windows-x64.zip
./packaging/build_windows.ps1
```

Pushing a version tag (e.g., `git tag v1.0.0 && git push origin v1.0.0`) automatically builds and publishes the portable ZIP via GitHub Actions Releases.

## Running Tests

```bash
python -m unittest discover -s tests -v
```

## License

MIT License — see [`LICENSE`](./LICENSE).

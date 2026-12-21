/* QuickAsk Main Frontend Application Controller */
(() => {
  'use strict';
  const { SmoothOcean } = window.QuickAskOcean;
  const BgMod = window.QuickAskBackgrounds || {};
  const InteractiveBackgroundManager = BgMod.InteractiveBackgroundManager || SmoothOcean;
  const BG_SCENE_CATALOG = Array.isArray(BgMod.SCENE_CATALOG) ? BgMod.SCENE_CATALOG : [];
  const { escapeHtml, highlightCode, formatInline, renderMarkdown, renderTextLines, extractChoiceBlocks } = window.QuickAskMarkdown;
  const { I18N, SLASH_COMMANDS, QA_PRESETS, DEFAULT_GREETINGS, formatNetLabelForLang } = window.QuickAskI18N;

  // Chromium 83（QtWebEngine 5.15）兼容键盘焦点指示：Tab 键显露高定焦点环，鼠标点击零残影
  (function initKeyboardFocusMode() {
    const root = document.documentElement;
    let lastFocused = null;
    const clearKbdFocus = () => {
      if (lastFocused) {
        lastFocused.removeAttribute('data-kbd-focus');
        lastFocused = null;
      }
    };
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Tab') root.classList.add('kbd-nav');
    }, true);
    document.addEventListener('mousedown', () => {
      root.classList.remove('kbd-nav');
      clearKbdFocus();
    }, true);
    document.addEventListener('focusin', (e) => {
      clearKbdFocus();
      if (!root.classList.contains('kbd-nav')) return;
      const el = e.target;
      if (el && el.nodeType === 1 && el.id !== 'promptInput' && el.matches('button, [tabindex]')) {
        el.setAttribute('data-kbd-focus', 'true');
        lastFocused = el;
      }
    }, true);
    document.addEventListener('focusout', clearKbdFocus, true);
    window.addEventListener('blur', clearKbdFocus);
  })();

  function generateSessionId() {
    return 's_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7);
  }

  // 2. 前端状态、模型缩写（如 Cl / Nl / Nh / Sm）与交互逻辑
  // ===========================================================================
  function getModelShort(m) {
    if (!m) return 'Cl';
    if (m.short) return m.short;
    const parts = (m.label || m.id || 'Carbon Low').trim().split(/[\s-]+/).filter(Boolean);
    const first = parts[0] ? parts[0][0].toUpperCase() : 'C';
    const second = parts[1] ? parts[1][0].toLowerCase() : '';
    return first + second;
  }

  const sharkCanvas = document.getElementById('sharkCanvas');
  const ocean = new InteractiveBackgroundManager(sharkCanvas, 'dark');

  let bridge = null;
  const state = {
    sessionId: generateSessionId(),
    compaction: null,
    compacting: false,
    models: [],
    currentModel: '',
    selectedModelMeta: null,
    source: '桌面',
    selectedText: '',
    attachedImages: [],
    attachedFiles: [],
    messages: [],
    codeBlocksByMsg: [],
    busy: false,
    pinned: false,
    lang: 'zh',
    historyTurns: 6,
    maxTokens: 0,
    systemPrompt: '',
    appVersion: '',
    isFrozen: false,
    personas: [
      {
        id: 'default',
        label_zh: 'QuickAsk 助手',
        label_en: 'QuickAsk',
        prompt_zh: '回复简洁直接、结论先行；优先给出可直接执行的做法或清晰要点，不寒暄、不重复用户原话；不确定时直说边界，不编造事实。',
        prompt_en: 'Be concise and direct: lead with the answer, provide actionable steps or clear bullet points, skip filler, and state uncertainty honestly without fabricating facts.',
      },
      {
        id: 'coder',
        label_zh: '编程搭档',
        label_en: 'Coding',
        prompt_zh: '你以资深软件工程师方式协作：优先定位根因并给出最小可运行修改，代码块注明语言，关键位置保留简明中文注释，主动提醒边界条件与潜在副作用。',
        prompt_en: 'Respond like a pragmatic senior software engineer: diagnose the root cause first, provide minimal runnable fixes with fenced code blocks and brief comments, and flag edge cases or side effects.',
      },
      {
        id: 'translator',
        label_zh: '精准翻译',
        label_en: 'Translator',
        prompt_zh: '你是中英精准互译专家：若输入主要是外文则译为自然流畅的简体中文，若主要是中文则译为地道英文；保留专有名词、代码与 Markdown 结构，只输出译文与必要术语说明，不附多余寒暄。',
        prompt_en: 'Translate accurately and naturally: Chinese to idiomatic English, non-Chinese to natural Simplified Chinese. Preserve technical terms, code, and Markdown formatting, returning only the translation plus brief glossary notes if needed.',
      },
      {
        id: 'writer',
        label_zh: '写作润色',
        label_en: 'Writing',
        prompt_zh: '你是中文与双语写作润色助手：在保持原意与核心事实的前提下优化表达逻辑、删去套话与冗余修饰，使行文自然有张力；如原文意图不清，先给推荐改写版再附一条简短说明。',
        prompt_en: 'Polish and tighten writing while preserving original meaning and facts: improve flow and clarity, remove cliches and filler, and provide a clean ready-to-use revision first with a brief note if assumptions were made.',
      },
    ],
    assistant: {
      identity_enabled: true,
      persona: 'default',
      custom_prompts: {},
    },
    updateInfo: null,
    updateDownloading: false,
    hotkeySmart: 'Alt+Q',
    hotkeyRegion: 'Alt+Shift+Q',
    hotkeyToggle: 'Ctrl+Alt+Q',
    recordingRole: '',
    hotkeyErrors: {},
    savedSettings: null,
    cmdActiveIdx: 0,
    cmdFiltered: [],
    userScrolledUp: false,
    webSearch: false,
    screenShare: false,
    agentMode: false,
    workspaceDir: '',
    thinkStep: -1,
    thinkStartedAt: 0,
    thinkTimer: 0,
    lastGreetingIdx: -1,
    historyItems: [],
    historyOpen: false,
    appearance: {
      opacity: 92,
      font_size: 13,
      accent_color: '#38BDF8',
      text_contrast: 'standard',
      ocean_bg: true,
      bg_scene: 'ascii',
      bg_params: {
        matrix: { density: 52, wave: 68 },
        gravity: { count: 64, link: 58 },
        firefly: { count: 48, wind: 62 },
        rain: { density: 52, wind: 10 },
      },
      density: 'comfortable',
      shark_count: 2,
      fish_count: 36,
      greetings: [],
    },
  };

  const usagePanel = window.QuickAskUsage(state, () => bridge);
  const elViewport = document.querySelector('.viewport');
  const elShell = document.getElementById('shell');
  const elStage = document.getElementById('stage');
  const elChat = document.getElementById('chatScroll');
  const elChatNavRail = document.getElementById('chatNavRail');
  const elCtxGauge = document.getElementById('ctxGauge');
  const elCtxGaugeFill = document.getElementById('ctxGaugeFill');
  const elCtxGaugeTip = document.getElementById('ctxGaugeTip');
  const elBtnHistory = document.getElementById('btnHistory');
  const elHistoryScrim = document.getElementById('historyScrim');
  const elHistoryDrawer = document.getElementById('historyDrawer');
  const elHistoryList = document.getElementById('historyList');
  const elInpHistorySearch = document.getElementById('inpHistorySearch');
  const elHistoryCountText = document.getElementById('historyCountText');
  const elBtnHistoryClear = document.getElementById('btnHistoryClear');
  const elInput = document.getElementById('promptInput');
  const elSource = document.getElementById('sourceLabel');
  const elBtnModel = document.getElementById('btnModel');
  const elModelMenu = document.getElementById('modelMenu');
  const elCmdMenu = document.getElementById('cmdMenu');
  const elComposerHints = document.getElementById('composerHints');
  const elCtxBar = document.getElementById('ctxBar');
  const elCtxImagesRow = document.getElementById('ctxImagesRow');
  const elCtxPrimaryRow = document.getElementById('ctxPrimaryRow');
  const elCtxFilesRow = document.getElementById('ctxFilesRow');
  const elCtxQuote = document.getElementById('ctxQuoteBar');
  const elCtxSnippet = document.getElementById('ctxSnippet');
  const elBtnSend = document.getElementById('btnSend');
  const elBtnNew = document.getElementById('btnNewChat');
  const elBtnAttachFile = document.getElementById('btnAttachFile');
  const elBtnScreenShare = document.getElementById('btnScreenShare');
  const elBtnWebSearch = document.getElementById('btnWebSearch');
  const elComposerTools = document.getElementById('composerTools');
  const elBtnComposerTools = document.getElementById('btnComposerTools');
  const elComposerToolsPanel = document.getElementById('composerToolsPanel');
  const elWebSearchPill = document.getElementById('webSearchPill');
  const elWebSearchText = document.getElementById('webSearchText');
  const elBtnWebSearchOff = document.getElementById('btnWebSearchOff');
  const elLiveSharePill = document.getElementById('liveSharePill');
  const elLiveShareText = document.getElementById('liveShareText');
  const elBtnLiveShareOff = document.getElementById('btnLiveShareOff');
  const elBtnAgentMode = document.getElementById('btnAgentMode');
  const elAgentWsBar = document.getElementById('agentWsBar');
  const elBtnPickWorkspace = document.getElementById('btnPickWorkspace');
  const elAgentWsLabel = document.getElementById('agentWsLabel');
  const elAgentWsPath = document.getElementById('agentWsPath');
  const elBtnChangeWorkspace = document.getElementById('btnChangeWorkspace');
  const elBtnAgentOff = document.getElementById('btnAgentOff');
  const elToast = document.getElementById('toast');

  const toastStack = [];
  function syncToastStack() {
    elToast.classList.toggle('has-items', toastStack.length > 0);
    toastStack.forEach((item, i) => {
      item.el.dataset.idx = String(i);
    });
  }
  function dismissToast(entry) {
    const idx = toastStack.indexOf(entry);
    if (idx === -1) return;
    clearTimeout(entry.timer);
    toastStack.splice(idx, 1);
    entry.el.classList.add('leaving');
    syncToastStack();
    setTimeout(() => entry.el.remove(), 200);
  }
  function showToast(msg) {
    if (!msg) return;
    const node = document.createElement('div');
    node.className = 'toast-item';
    node.textContent = msg;
    elToast.prepend(node);
    const entry = { el: node, timer: null };
    toastStack.unshift(entry);
    while (toastStack.length > 3) {
      dismissToast(toastStack[toastStack.length - 1]);
    }
    requestAnimationFrame(() => syncToastStack());
    entry.timer = setTimeout(() => dismissToast(entry), 1800);
  }

  function updateSourceDisplay(src) {
    const label = (src || '').trim();
    const quiet = !label || label === '桌面' || label === '手动打开' || label === '托盘呼出'
      || label === 'Desktop' || label === 'Manual' || label === 'Tray';
    elSource.textContent = quiet ? '' : label;
    elSource.classList.toggle('hidden', quiet);
  }

  function hasAnyContext() {
    return Boolean(state.attachedImages.length > 0 || state.selectedText || state.attachedFiles.length > 0);
  }

  function syncNewChatBtn() {
    const show = state.messages.length > 0 || hasAnyContext();
    elBtnNew.style.display = show ? 'inline-flex' : 'none';
  }

  function updateSendReady() {
    const hasPrompt = elInput.value.trim().length > 0;
    elBtnSend.classList.toggle('ready', hasPrompt || hasAnyContext() || state.screenShare || state.busy);
  }

  function updateInputPlaceholder() {
    const en = state.lang === 'en';
    if (state.attachedImages.length > 1) {
      elInput.placeholder = en ? `Ask about these ${state.attachedImages.length} images…` : `针对这 ${state.attachedImages.length} 张图片提问…`;
    } else if (state.attachedImages.length === 1) {
      elInput.placeholder = en ? 'Ask about this image…' : '针对图片提问…';
    } else if (state.screenShare) {
      elInput.placeholder = en ? 'Ask about your live screen…' : '直接针对当前屏幕提问…';
    } else if (state.attachedFiles.length > 0) {
      elInput.placeholder = en ? 'Ask about attached files…' : '针对已附加文件提问…';
    } else if (state.selectedText) {
      elInput.placeholder = en ? 'Ask about selection…' : '针对选中内容提问…';
    } else if (state.agentMode) {
      elInput.placeholder = en
        ? (state.workspaceDir ? 'Ask Agent to inspect or edit files in workspace…' : 'Pick a workspace folder above to run Agent…')
        : (state.workspaceDir ? '在 Agent 模式下查看、搜索或修改工作区文件…' : '先点击上方选择授权工作区目录…');
    } else {
      elInput.placeholder = en
        ? 'Ask anything, or / …'
        : '提问，或输入 / 指令…';
    }
  }

  function renderComposerHints() {
    if (!elComposerHints) return;
    const en = state.lang === 'en';
    const hkSmart = escapeHtml(state.hotkeySmart || 'Alt+Q');
    if (en) {
      elComposerHints.innerHTML =
        `<span><span class="hint-kbd">${hkSmart}</span>Ask</span>` +
        `<span><span class="hint-kbd">/</span>Commands</span>` +
        `<span><span class="hint-kbd">Ctrl+N</span>New</span>`;
    } else {
      elComposerHints.innerHTML =
        `<span><span class="hint-kbd">${hkSmart}</span>划词</span>` +
        `<span><span class="hint-kbd">/</span>指令</span>` +
        `<span><span class="hint-kbd">Ctrl+N</span>新对话</span>`;
    }
  }

  function updateSettingsContextTip() {
    const en = state.lang === 'en';
    const turnsText = state.historyTurns > 0
      ? (en ? `${state.historyTurns} turns` : `${state.historyTurns} 轮记忆`)
      : (en ? 'Single-turn' : '单轮');
    const ruleTag = state.systemPrompt ? (en ? ' · Rule on' : ' · 规则已开') : '';
    const tokenTag = state.maxTokens > 0 ? ` · ${state.maxTokens}t` : '';
    if (elBtnSettings) {
      elBtnSettings.dataset.tip = en
        ? `Settings · ${turnsText}${ruleTag}${tokenTag}`
        : `设置 · ${turnsText}${ruleTag}${tokenTag}`;
    }
  }

  let programmaticScroll = false;
  let streamRenderRaf = 0;
  let navSyncRaf = 0;

  // 创建唯一悬浮预览气泡节点，避免在 overflow-y:auto 的轨道里被裁切
  const elChatNavTip = document.createElement('div');
  elChatNavTip.className = 'chat-nav-tip';
  elChatNavTip.setAttribute('aria-hidden', 'true');
  document.body.appendChild(elChatNavTip);

  function hideChatNavTip() {
    elChatNavTip.classList.remove('visible');
  }

  function showChatNavTip(dotEl) {
    if (!dotEl) return;
    const text = dotEl.dataset.preview || '';
    if (!text) return;
    const rect = dotEl.getBoundingClientRect();
    elChatNavTip.textContent = text;
    elChatNavTip.style.top = (rect.top + rect.height / 2) + 'px';
    elChatNavTip.style.right = (window.innerWidth - rect.left + 8) + 'px';
    elChatNavTip.classList.add('visible');
  }

  function renderChatNavRail() {
    if (!elChatNavRail) return;
    const userTurns = [];
    for (let i = 0; i < state.messages.length; i++) {
      if (state.messages[i] && state.messages[i].role === 'user') {
        userTurns.push({ msgIdx: i, text: state.messages[i].text || '' });
      }
    }
    if (!userTurns.length) {
      elChatNavRail.innerHTML = '';
      elChatNavRail.classList.remove('visible');
      hideChatNavTip();
      return;
    }
    elChatNavRail.innerHTML = userTurns.map((u, idx) => {
      const clean = u.text.replace(/\s+/g, ' ').trim();
      const short = clean.length > 20 ? clean.slice(0, 20) + '…' : clean;
      const preview = `${idx + 1} · ${short || (state.lang === 'en' ? 'Attachment' : '附件提问')}`;
      return `<button class="chat-nav-dot" type="button" data-msg-idx="${u.msgIdx}" data-preview="${escapeHtml(preview)}" aria-label="${escapeHtml(preview)}"><span class="chat-nav-pip"></span></button>`;
    }).join('');
    elChatNavRail.classList.add('visible');
    syncActiveChatNavDot();
  }

  function syncActiveChatNavDot() {
    if (!elChatNavRail || !elChatNavRail.classList.contains('visible')) return;
    const dots = elChatNavRail.querySelectorAll('.chat-nav-dot');
    if (!dots.length) return;
    const scrollTop = elChat.scrollTop;
    const viewMid = scrollTop + Math.min(120, elChat.clientHeight * 0.38);
    let activeIdx = dots[0].dataset.msgIdx;
    // 若已滚到底部，直接点亮最后一个用户圆点
    const distToBottom = elChat.scrollHeight - scrollTop - elChat.clientHeight;
    if (distToBottom <= 20) {
      activeIdx = dots[dots.length - 1].dataset.msgIdx;
    } else {
      const chatRect = elChat.getBoundingClientRect();
      for (let i = 0; i < dots.length; i++) {
        const midx = dots[i].dataset.msgIdx;
        const row = elChat.querySelector(`.msg-row[data-msg-idx="${midx}"]`);
        if (row) {
          const relTop = row.getBoundingClientRect().top - chatRect.top + scrollTop;
          if (relTop <= viewMid) {
            activeIdx = midx;
          }
        }
      }
    }
    dots.forEach((d) => d.classList.toggle('active', d.dataset.msgIdx === activeIdx));
  }

  if (elChatNavRail) {
    elChatNavRail.addEventListener('mouseover', (e) => {
      const dot = e.target.closest('.chat-nav-dot');
      if (dot) showChatNavTip(dot);
    });
    elChatNavRail.addEventListener('mouseout', (e) => {
      if (!e.relatedTarget || !elChatNavRail.contains(e.relatedTarget)) {
        hideChatNavTip();
      }
    });
    elChatNavRail.addEventListener('click', (e) => {
      const dot = e.target.closest('.chat-nav-dot');
      if (!dot) return;
      const midx = dot.dataset.msgIdx;
      const row = elChat.querySelector(`.msg-row[data-msg-idx="${midx}"]`);
      if (!row) return;
      state.userScrolledUp = true;
      hideChatNavTip();
      const relTop = row.getBoundingClientRect().top - elChat.getBoundingClientRect().top + elChat.scrollTop;
      const targetTop = Math.max(0, relTop - 14);
      elChat.scrollTo({ top: targetTop, behavior: 'smooth' });
      elChatNavRail.querySelectorAll('.chat-nav-dot').forEach((d) => {
        d.classList.toggle('active', d === dot);
      });
      const bubble = row.querySelector('.msg-user');
      if (bubble) {
        bubble.classList.remove('nav-flash');
        void bubble.offsetWidth;
        bubble.classList.add('nav-flash');
      }
    });
  }

  function scrollChatToBottom() {
    if (state.userScrolledUp) return;
    programmaticScroll = true;
    elChat.scrollTop = elChat.scrollHeight;
    requestAnimationFrame(() => {
      programmaticScroll = false;
      syncActiveChatNavDot();
    });
  }

  function buildMessageRowNode(m, idx) {
    const row = document.createElement('div');
    row.dataset.msgIdx = String(idx);
    if (m.role === 'user') {
      row.className = 'msg-row msg-user-wrap';
      const ctxBadge = m.ctxSummary
        ? `<div class="msg-user-ctx">${escapeHtml(m.ctxSummary)}</div>`
        : '';
      row.innerHTML = `${ctxBadge}<div class="msg-user">${escapeHtml(m.text)}</div>`;
      return row;
    }
    row.className = 'msg-row';
    if (m.isError) {
      row.innerHTML = `<div class="msg-error"><svg class="msg-error-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12.5"/><circle cx="12" cy="16" r="0.8" fill="currentColor"/></svg><div class="msg-error-body">${escapeHtml(m.text)}</div></div>`;
      return row;
    }
    const aiEl = document.createElement('div');
    aiEl.className = 'msg-ai';
    if (m.thoughtSec) {
      const th = document.createElement('div');
      th.className = 'msg-thinking-inline is-done';
      const en = state.lang === 'en';
      th.innerHTML = `<svg class="think-done-ico" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 13l4 4L19 7"/></svg><span class="think-text">${en ? `First response in ${escapeHtml(m.thoughtSec)}s` : `等待首字 ${escapeHtml(m.thoughtSec)}s`}</span>`;
      row.appendChild(th);
    }
    const toolsEl = document.createElement('div');
    toolsEl.className = 'msg-tools';
    row.appendChild(toolsEl);
    renderToolStepsInto(toolsEl, m.toolSteps || []);
    row.appendChild(aiEl);
    const choicesEl = document.createElement('div');
    choicesEl.className = 'msg-choices';
    row.appendChild(choicesEl);
    updateAssistantNode(aiEl, m, idx, state.busy && idx === state.messages.length - 1);
    if (m.answerInfo) usagePanel.showAnswer(row, m.answerInfo);
    return row;
  }

  // ---- 对话内联选择弹窗卡片（仿 Antigravity：API 原生暂停回传 + CLI qa-choice 兜底） ----
  function parseChoiceOptionMeta(rawOpt) {
    const s = String(rawOpt || '').trim();
    const m = s.match(/^(?:\(Recommended\)|\[Recommended\]|（推荐）|\(推荐\))\s*(.+)$/i);
    if (m && m[1]) {
      return { recommended: true, label: m[1].trim(), raw: s };
    }
    return { recommended: false, label: s, raw: s };
  }

  function createChoiceCardModel({ id, callId, mode, questions }) {
    const qs = Array.isArray(questions) ? questions : [];
    return {
      id: id || ('choice_' + Date.now() + '_' + Math.random().toString(36).slice(2, 6)),
      call_id: callId || '',
      mode: mode === 'cli' ? 'cli' : 'tool',
      questions: qs,
      activeIdx: 0,
      status: 'pending',
      drafts: qs.map(() => ({ selected: [], otherActive: false, custom: '' })),
      answers: [],
    };
  }

  function hasChoiceCardDraftValue(card, qIdx) {
    const d = card && card.drafts && card.drafts[qIdx];
    if (!d) return false;
    return (Array.isArray(d.selected) && d.selected.length > 0) || (d.otherActive && String(d.custom || '').trim().length > 0);
  }

  function hasAnyChoiceCardSelection(card) {
    if (!card || !Array.isArray(card.questions)) return false;
    for (let i = 0; i < card.questions.length; i++) {
      if (hasChoiceCardDraftValue(card, i)) return true;
    }
    return false;
  }

  function syncCliChoiceCards(msg, msgIdx, blocks) {
    if (!Array.isArray(blocks) || !blocks.length) return;
    if (!Array.isArray(msg.choiceCards)) msg.choiceCards = [];
    for (let i = 0; i < blocks.length; i++) {
      const blk = blocks[i];
      const cid = `cli_${msgIdx}_${blk.index}`;
      const existing = msg.choiceCards.find((c) => c && c.id === cid);
      if (!existing) {
        msg.choiceCards.push(createChoiceCardModel({
          id: cid,
          callId: '',
          mode: 'cli',
          questions: blk.questions,
        }));
      }
    }
  }

  function renderChoiceCardsInto(container, cards, msgIdx, hasOpenChoice = false) {
    if (!container) return;
    const list = Array.isArray(cards) ? cards : [];
    const en = state.lang === 'en';
    if (!list.length && !hasOpenChoice) {
      container.innerHTML = '';
      return;
    }
    const htmlParts = list.map((card) => {
      const status = card.status || 'pending';
      const qs = Array.isArray(card.questions) ? card.questions : [];
      if (!qs.length) return '';

      if (status === 'submitted' || status === 'skipped') {
        const ico = status === 'submitted'
          ? '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 13l4 4L19 7"/></svg>'
          : '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M5 12h14"/></svg>';
        let linesHtml = '';
        if (status === 'skipped') {
          linesHtml = `<div class="qa-choice-summary-line"><span class="qa-choice-summary-q">${en ? 'Skipped choice card' : '已跳过本次选择'}</span></div>`;
        } else {
          const ansList = Array.isArray(card.answers) ? card.answers : [];
          linesHtml = ansList.map((a, idx) => {
            const picked = [];
            if (Array.isArray(a.selected)) {
              picked.push(...a.selected.map((s) => parseChoiceOptionMeta(s).label));
            }
            if (a.custom) picked.push(a.custom);
            const valTxt = picked.length ? picked.join(en ? ', ' : '、') : (en ? '(Unanswered)' : '（未作答）');
            const qLabel = qs.length > 1 ? `Q${idx + 1}: ` : `${a.question || ''} `;
            return `<div class="qa-choice-summary-line"><span class="qa-choice-summary-q">${escapeHtml(qLabel)}</span><span class="qa-choice-summary-a">${escapeHtml(valTxt)}</span></div>`;
          }).join('');
        }
        return `
          <div class="qa-choice-card" data-status="${escapeHtml(status)}" data-card-id="${escapeHtml(card.id)}" data-msg-idx="${msgIdx}">
            <div class="qa-choice-summary">
              <span class="qa-choice-summary-ico" aria-hidden="true">${ico}</span>
              <div class="qa-choice-summary-body">${linesHtml}</div>
            </div>
          </div>`;
      }

      const activeIdx = Math.max(0, Math.min(qs.length - 1, Number(card.activeIdx || 0)));
      card.activeIdx = activeIdx;
      const curQ = qs[activeIdx];
      const draft = (card.drafts && card.drafts[activeIdx]) || { selected: [], otherActive: false, custom: '' };
      const isMulti = !!curQ.is_multi_select;
      const isLastQ = activeIdx === qs.length - 1;

      const pagerHtml = qs.length > 1
        ? `<div class="qa-choice-pager">
            <button class="qa-choice-page-btn" type="button" data-choice-action="prev" data-card-id="${escapeHtml(card.id)}" data-msg-idx="${msgIdx}" ${activeIdx <= 0 ? 'disabled' : ''} aria-label="${en ? 'Previous' : '上一题'}">
              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"/></svg>
            </button>
            <span class="qa-choice-page-num">${activeIdx + 1} / ${qs.length}</span>
            <button class="qa-choice-page-btn" type="button" data-choice-action="next" data-card-id="${escapeHtml(card.id)}" data-msg-idx="${msgIdx}" ${isLastQ ? 'disabled' : ''} aria-label="${en ? 'Next' : '下一题'}">
              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"/></svg>
            </button>
          </div>`
        : '';

      const optsHtml = curQ.options.map((rawOpt, optIdx) => {
        const meta = parseChoiceOptionMeta(rawOpt);
        const isSel = Array.isArray(draft.selected) && draft.selected.includes(rawOpt);
        const recHtml = meta.recommended
          ? `<span class="qa-choice-rec">${en ? 'Recommended' : '推荐'}</span>`
          : '';
        const idxInner = isSel
          ? '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 13l4 4L19 7"/></svg>'
          : String(optIdx + 1);
        return `
          <button class="qa-choice-opt ${isSel ? 'selected' : ''}" type="button" data-choice-action="toggle-opt" data-card-id="${escapeHtml(card.id)}" data-msg-idx="${msgIdx}" data-opt-idx="${optIdx}">
            <span class="qa-choice-idx" aria-hidden="true">${idxInner}</span>
            <span class="qa-choice-opt-main">${recHtml}${escapeHtml(meta.label)}</span>
          </button>`;
      }).join('');

      const otherIdxNum = curQ.options.length + 1;
      const otherActive = !!draft.otherActive;
      const otherIdxInner = otherActive
        ? '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 13l4 4L19 7"/></svg>'
        : String(otherIdxNum);
      const otherInputHtml = otherActive
        ? `<div class="qa-choice-other-input-box">
            <input class="qa-choice-other-input" type="text" data-choice-other-input="true" data-card-id="${escapeHtml(card.id)}" data-msg-idx="${msgIdx}" value="${escapeHtml(draft.custom || '')}" placeholder="${en ? 'Type your own answer…' : '输入你的补充或自定义选项…'}" />
          </div>`
        : '';

      const canSubmitNow = isLastQ ? hasAnyChoiceCardSelection(card) : true;
      const primaryLabel = isLastQ
        ? (en ? 'Submit' : '确认提交')
        : (en ? 'Next' : '下一题');

      return `
        <div class="qa-choice-card" data-status="pending" data-card-id="${escapeHtml(card.id)}" data-msg-idx="${msgIdx}">
          <div class="qa-choice-head">
            <div class="qa-choice-head-left">
              <span class="qa-choice-ico" aria-hidden="true">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                  <rect x="3" y="4" width="18" height="16" rx="3"/>
                  <path d="M8 9h8M8 13h5"/>
                </svg>
              </span>
              <span class="qa-choice-title">${en ? 'Clarify Choice' : '请选择方向'}</span>
              ${isMulti ? `<span class="qa-choice-mode-pill">${en ? 'Multi-select' : '可多选'}</span>` : ''}
            </div>
            ${pagerHtml}
          </div>
          <div class="qa-choice-body">
            <div class="qa-choice-question">${escapeHtml(curQ.question)}</div>
            <div class="qa-choice-list">
              ${optsHtml}
              <div class="qa-choice-other-wrap">
                <button class="qa-choice-opt ${otherActive ? 'selected' : ''}" type="button" data-choice-action="toggle-other" data-card-id="${escapeHtml(card.id)}" data-msg-idx="${msgIdx}">
                  <span class="qa-choice-idx" aria-hidden="true">${otherIdxInner}</span>
                  <span class="qa-choice-opt-main">${en ? 'Other (custom input)' : '其他（自定义输入）'}</span>
                </button>
                ${otherInputHtml}
              </div>
            </div>
          </div>
          <div class="qa-choice-foot">
            <span class="qa-choice-hint">${en ? '1-9 pick · Enter confirm · Esc skip' : '数字键快选 · Enter 确认 · Esc 跳过'}</span>
            <div class="qa-choice-actions">
              <button class="qa-choice-btn" type="button" data-choice-action="skip" data-card-id="${escapeHtml(card.id)}" data-msg-idx="${msgIdx}">${en ? 'Skip' : '跳过'}</button>
              <button class="qa-choice-btn primary" type="button" data-choice-action="${isLastQ ? 'submit' : 'next'}" data-card-id="${escapeHtml(card.id)}" data-msg-idx="${msgIdx}" ${canSubmitNow ? '' : 'disabled'}>${primaryLabel}</button>
            </div>
          </div>
        </div>`;
    });

    if (hasOpenChoice) {
      htmlParts.push(`
        <div class="qa-choice-skeleton">
          <svg class="penumbra-arc" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 3a9 9 0 1 1-9 9" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>
          <span>${en ? 'Preparing interactive options…' : '正在整理选择项…'}</span>
        </div>`);
    }
    container.innerHTML = htmlParts.join('');
  }

  function refreshChoiceCardsDomForIndex(msgIdx, focusOtherCardId = '') {
    let row = elChat.querySelector(`.msg-row[data-msg-idx="${msgIdx}"]`);
    const msg = state.messages[msgIdx];
    if (!msg) return;
    if (!row) {
      renderChat();
      row = elChat.querySelector(`.msg-row[data-msg-idx="${msgIdx}"]`);
    }
    if (!row) return;
    let choicesEl = row.querySelector('.msg-choices');
    if (!choicesEl) {
      choicesEl = document.createElement('div');
      choicesEl.className = 'msg-choices';
      const actBar = row.querySelector('.msg-actions');
      if (actBar) row.insertBefore(choicesEl, actBar);
      else row.appendChild(choicesEl);
    }
    renderChoiceCardsInto(choicesEl, msg.choiceCards || [], msgIdx, !!msg._hasOpenChoice);
    if (focusOtherCardId) {
      const inp = choicesEl.querySelector(`.qa-choice-other-input[data-card-id="${CSS.escape(focusOtherCardId)}"]`);
      if (inp) {
        inp.focus();
        inp.setSelectionRange(inp.value.length, inp.value.length);
      }
    }
    scrollChatToBottom();
  }

  function findChoiceCardRef(cardId, hintMsgIdx) {
    if (Number.isInteger(hintMsgIdx) && state.messages[hintMsgIdx]) {
      const cards = state.messages[hintMsgIdx].choiceCards || [];
      const found = cards.find((c) => c && c.id === cardId);
      if (found) return { card: found, msgIdx: hintMsgIdx };
    }
    for (let i = state.messages.length - 1; i >= 0; i--) {
      const cards = state.messages[i] && state.messages[i].choiceCards;
      if (!Array.isArray(cards)) continue;
      const found = cards.find((c) => c && c.id === cardId);
      if (found) return { card: found, msgIdx: i };
    }
    return null;
  }

  function getActivePendingChoiceCard() {
    for (let i = state.messages.length - 1; i >= 0; i--) {
      const cards = state.messages[i] && state.messages[i].choiceCards;
      if (!Array.isArray(cards)) continue;
      for (let j = cards.length - 1; j >= 0; j--) {
        if (cards[j] && cards[j].status === 'pending') {
          return { card: cards[j], msgIdx: i };
        }
      }
    }
    return null;
  }

  function formatCliChoiceReply(answers, en) {
    if (!Array.isArray(answers) || !answers.length) return '';
    if (answers.length === 1) {
      const a = answers[0];
      const parts = [];
      if (Array.isArray(a.selected)) {
        parts.push(...a.selected.map((s) => parseChoiceOptionMeta(s).label));
      }
      if (a.custom) parts.push(a.custom);
      const joined = parts.join(en ? ', ' : '、');
      return en ? `I choose: ${joined}` : `我选择：${joined}`;
    }
    return answers.map((a, idx) => {
      const parts = [];
      if (Array.isArray(a.selected)) {
        parts.push(...a.selected.map((s) => parseChoiceOptionMeta(s).label));
      }
      if (a.custom) parts.push(a.custom);
      const joined = parts.join(en ? ', ' : '、') || (en ? '(Skipped)' : '（跳过）');
      return `${idx + 1}. ${a.question} -> ${joined}`;
    }).join('\n');
  }

  function finalizeChoiceCard(card, msgIdx, skipped) {
    if (!card || card.status !== 'pending') return;
    const en = state.lang === 'en';
    const qs = Array.isArray(card.questions) ? card.questions : [];
    const answers = qs.map((q, idx) => {
      const d = (card.drafts && card.drafts[idx]) || { selected: [], otherActive: false, custom: '' };
      return {
        question: q.question,
        selected: Array.isArray(d.selected) ? d.selected.slice() : [],
        custom: d.otherActive ? String(d.custom || '').trim() : '',
      };
    });
    card.answers = answers;
    card.status = skipped ? 'skipped' : 'submitted';
    refreshChoiceCardsDomForIndex(msgIdx);
    persistCurrentSession();

    if (card.mode === 'tool') {
      if (bridge && bridge.submitQuestionAnswer && card.call_id) {
        const payload = skipped ? { skipped: true } : { skipped: false, answers };
        bridge.submitQuestionAnswer(card.call_id, JSON.stringify(payload));
      }
    } else if (!skipped && !state.busy) {
      const replyText = formatCliChoiceReply(answers, en);
      if (replyText) submitPrompt(replyText, false);
    }
  }

  function renderDiffLinesHtml(diffText) {
    const raw = String(diffText || '');
    if (!raw) {
      return `<div class="diff-line">${state.lang === 'en' ? '(No textual differences)' : '（无文本差异）'}</div>`;
    }
    return raw.split(/\r?\n/).map((line) => {
      let cls = 'diff-line';
      if (line.startsWith('@@')) cls += ' hunk';
      else if (line.startsWith('+') && !line.startsWith('+++')) cls += ' add';
      else if (line.startsWith('-') && !line.startsWith('---')) cls += ' del';
      return `<div class="${cls}">${escapeHtml(line)}</div>`;
    }).join('');
  }

  function renderToolStepsInto(container, steps) {
    if (!container) return;
    if (!Array.isArray(steps) || !steps.length) {
      container.innerHTML = '';
      container.style.display = 'none';
      return;
    }
    container.style.display = 'block';
    const en = state.lang === 'en';
    container.innerHTML = steps.map((st) => {
      if (st.kind === 'diff') {
        const kindTxt = st.is_new ? (en ? 'NEW' : '新建') : (en ? 'EDIT' : '修改');
        const status = st.status || 'pending';
        let statusLabel = '';
        let actionsHtml = '';
        if (status === 'pending') {
          statusLabel = en ? 'Review diff before writing' : '写入前请核对变更内容';
          actionsHtml = `
            <button class="tool-act-btn" type="button" data-tool-action="deny" data-call-id="${escapeHtml(st.call_id)}">${en ? 'Deny' : '拒绝'}</button>
            <button class="tool-act-btn primary" type="button" data-tool-action="allow" data-call-id="${escapeHtml(st.call_id)}">${en ? 'Allow Write' : '允许写入'}</button>`;
        } else if (status === 'applying') {
          statusLabel = en ? 'Applying…' : '正在写入…';
        } else if (status === 'done') {
          const msTxt = st.duration_ms ? ` · ${escapeHtml(st.duration_ms)}ms` : '';
          statusLabel = (en ? 'Applied' : '已写入磁盘') + msTxt;
          if (st.undo_id) {
            actionsHtml = `<button class="tool-act-btn undo" type="button" data-tool-action="undo" data-call-id="${escapeHtml(st.undo_id)}">${en ? 'Undo' : '撤销修改'}</button>`;
          }
        } else if (status === 'undone') {
          statusLabel = en ? 'Reverted' : '已撤销恢复';
        } else if (status === 'denied') {
          statusLabel = en ? 'Denied · no file modified' : '已拒绝 · 未写入磁盘';
        } else {
          statusLabel = escapeHtml(st.summary || (en ? 'Failed' : '执行失败'));
        }
        return `
          <div class="tool-diff-card" data-status="${escapeHtml(status)}" data-call-id="${escapeHtml(st.call_id)}">
            <div class="tool-diff-head">
              <div class="tool-diff-title">
                <span class="tool-diff-kind">${kindTxt}</span>
                <span class="tool-diff-path" title="${escapeHtml(st.path || '')}">${escapeHtml(st.path || '')}</span>
              </div>
              <div class="tool-diff-stats">
                <span class="diff-stat-add">+${Number(st.added || 0)}</span>
                <span class="diff-stat-del">-${Number(st.removed || 0)}</span>
              </div>
            </div>
            <div class="tool-diff-body">${renderDiffLinesHtml(st.diff)}</div>
            <div class="tool-diff-foot">
              <span class="tool-diff-status">${statusLabel}</span>
              <div class="tool-diff-actions">${actionsHtml}</div>
            </div>
          </div>`;
      }
      const status = st.status || 'running';
      let ico = '<svg class="penumbra-arc" viewBox="0 0 24 24" fill="none"><path d="M12 3a9 9 0 1 1-9 9" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>';
      if (status === 'done') {
        ico = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 13l4 4L19 7"/></svg>';
      } else if (status === 'error' || status === 'denied') {
        ico = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>';
      }
      const dur = st.duration_ms ? `<span class="tool-step-dur">${escapeHtml(st.duration_ms)}ms</span>` : '';
      return `
        <div class="tool-step-pill" data-status="${escapeHtml(status)}" data-call-id="${escapeHtml(st.call_id || '')}">
          <span class="tool-step-ico" aria-hidden="true">${ico}</span>
          <span class="tool-step-name">${escapeHtml(st.tool || 'tool')}</span>
          <span class="tool-step-summary" title="${escapeHtml(st.summary || '')}">${escapeHtml(st.summary || '')}</span>
          ${dur}
        </div>`;
    }).join('');
  }

  function ensureActiveAssistantMessage() {
    const last = state.messages[state.messages.length - 1];
    if (!last || last.role !== 'assistant' || last.isError) {
      const thoughtSec = state.thinkStartedAt
        ? Math.max(0.1, (performance.now() - state.thinkStartedAt) / 1000).toFixed(1)
        : '';
      setStepProgress(2, true);
      state.messages.push({ role: 'assistant', text: '', thoughtSec, toolSteps: [] });
      renderChat();
    } else {
      if (!Array.isArray(last.toolSteps)) last.toolSteps = [];
      setStepProgress(2, true);
    }
    return state.messages.length - 1;
  }

  function refreshToolStepsDomForIndex(msgIdx) {
    const row = elChat.querySelector(`.msg-row[data-msg-idx="${msgIdx}"]`);
    const msg = state.messages[msgIdx];
    if (!row || !msg) return;
    let toolsEl = row.querySelector('.msg-tools');
    if (!toolsEl) {
      toolsEl = document.createElement('div');
      toolsEl.className = 'msg-tools';
      const aiEl = row.querySelector('.msg-ai');
      if (aiEl) row.insertBefore(toolsEl, aiEl);
      else row.appendChild(toolsEl);
    }
    renderToolStepsInto(toolsEl, msg.toolSteps || []);
    scrollChatToBottom();
  }

  // ---- 多条问候语随机池（支持用户自定义与防连抽重复） ----
  function splitGreetingPair(raw) {
    const s = String(raw || '').trim();
    if (!s) return ['', ''];
    if (s.includes('|')) {
      const idx = s.indexOf('|');
      return [s.slice(0, idx), s.slice(idx + 1)];
    }
    const cnIdx = s.indexOf('，');
    if (cnIdx > 0 && cnIdx < s.length - 1) {
      return [s.slice(0, cnIdx + 1), s.slice(cnIdx + 1)];
    }
    const enIdx = s.indexOf(',');
    if (enIdx > 0 && enIdx < s.length - 1) {
      return [s.slice(0, enIdx + 1) + ' ', s.slice(enIdx + 1).trim()];
    }
    return ['', s];
  }

  function applyRandomGreeting(forceNew = true) {
    const elSoft = document.getElementById('heroSoft');
    const elAccent = document.getElementById('heroAccent');
    if (!elSoft || !elAccent) return;
    const custom = Array.isArray(state.appearance.greetings) ? state.appearance.greetings.filter(Boolean) : [];
    const pool = custom.length
      ? custom.map(splitGreetingPair)
      : ((DEFAULT_GREETINGS && DEFAULT_GREETINGS[state.lang === 'en' ? 'en' : 'zh']) || [['随时提问，', '静默随行']]);
    if (!pool.length) return;
    let idx = state.lastGreetingIdx;
    if (forceNew || idx < 0 || idx >= pool.length) {
      if (pool.length === 1) {
        idx = 0;
      } else {
        let tries = 0;
        do {
          idx = Math.floor(Math.random() * pool.length);
          tries += 1;
        } while (idx === state.lastGreetingIdx && tries < 6);
      }
      state.lastGreetingIdx = idx;
    }
    const pair = pool[idx] || pool[0];
    elSoft.textContent = pair[0] || '';
    elAccent.textContent = pair[1] || '';
    const titleEl = elSoft.parentElement;
    if (titleEl && forceNew) {
      titleEl.style.animation = 'none';
      void titleEl.offsetWidth;
      titleEl.style.animation = '';
    }
  }

  // ---- 最左侧上下文占用细管（零依赖轻量 Token 估算） ----
  function estimateTextTokens(text) {
    const s = String(text || '');
    if (!s) return 0;
    let cjk = 0;
    for (let i = 0; i < s.length; i++) {
      if (s.charCodeAt(i) > 0x2e7f) cjk += 1;
    }
    const ascii = s.length - cjk;
    return Math.ceil(cjk * 0.68 + ascii * 0.27);
  }

  function getContextBudgetTokens() {
    const turns = Math.max(1, state.historyTurns || 6);
    const id = String(state.currentModel || '').toLowerCase();
    let modelWindow = 32000;
    if (id.includes('gemini')) modelWindow = 64000;
    else if (id.includes('deepseek') || id.includes('gpt-4') || id.includes('claude')) modelWindow = 48000;
    else if (id.includes('qwen') || id.includes('llama')) modelWindow = 16000;
    // 结合用户设置的 history_turns 给一个既反映对话长度又反映真实上下文容量的直观参考上限
    return Math.min(modelWindow, Math.max(8000, turns * 3200));
  }

  function getUncompactedMessages() {
    return state.compaction ? state.messages.slice(state.compaction.covered) : state.messages;
  }

  function updateContextGauge() {
    if (!elCtxGauge || !elCtxGaugeFill) return;
    let total = estimateTextTokens(state.systemPrompt);
    let turns = 0;
    const retainedMessages = state.historyTurns > 0
      ? getUncompactedMessages().filter((m) => m && !m.isError).slice(-2 * state.historyTurns)
      : [];
    if (state.compaction && state.historyTurns > 0) {
      total += estimateTextTokens(state.compaction.summary);
    }
    for (const m of retainedMessages) {
      if (m.role === 'user') turns += 1;
      total += estimateTextTokens(m.historyText || m.text || '');
    }
    total += estimateTextTokens(elInput ? elInput.value : '');
    total += estimateTextTokens(state.selectedText);
    for (let i = 0; i < state.attachedFiles.length; i++) {
      total += estimateTextTokens(state.attachedFiles[i].content || '');
    }
    total += state.attachedImages.length * 900;

    const budget = getContextBudgetTokens();
    const ratio = Math.max(0, Math.min(1, total / budget));
    const pct = Math.round(ratio * 100);
    elCtxGaugeFill.style.transform = `scaleY(${Math.max(state.messages.length ? 0.04 : 0, ratio).toFixed(4)})`;
    const level = pct >= 80 ? 'danger' : (pct >= 60 ? 'warn' : 'normal');
    elCtxGauge.dataset.level = level;
    const fmtK = (n) => (n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n));
    const en = state.lang === 'en';
    const tipText = en
      ? `Context ~${pct}% · ~${fmtK(total)} / ${fmtK(budget)} tokens · ${turns} turn(s)`
      : `上下文约 ${pct}% · ~${fmtK(total)} / ${fmtK(budget)} tokens · ${turns} 轮`;
    const compacted = state.compaction && state.historyTurns > 0;
    elCtxGauge.dataset.summary = compacted ? tipText + ' · ' + I18N[state.lang].compact_in_context : tipText;
    if (elCtxGaugeTip && elCtxGaugeTip.classList.contains('visible')) {
      elCtxGaugeTip.textContent = elCtxGauge.dataset.summary;
    }
  }

  if (elCtxGauge && elCtxGaugeTip) {
    elCtxGauge.addEventListener('mouseenter', () => {
      if (!state.messages.length && !hasAnyContext()) return;
      elCtxGaugeTip.textContent = elCtxGauge.dataset.summary || '';
      elCtxGaugeTip.classList.add('visible');
    });
    elCtxGauge.addEventListener('mouseleave', () => {
      elCtxGaugeTip.classList.remove('visible');
    });
  }

  // ---- SQLite 本地历史对话持久化与抽屉控制 ----
  let historySearchTimer = 0;
  let pendingDeleteHistoryId = '';
  let pendingDeleteHistoryTimer = 0;
  let pendingClearHistory = false;
  let pendingClearHistoryTimer = 0;
  const deletingSessions = new Set();
  let clearingSession = null;

  function forgetCurrentSession(id) {
    if (id !== state.sessionId) return;
    stopCurrentGeneration(false);
    state.sessionId = generateSessionId();
    state.compaction = null;
    state.messages = [];
    state.userScrolledUp = false;
    renderChat(true);
    updateContextGauge();
  }

  function currentSessionPayload() {
    const validMsgs = state.messages.filter((m) => m && (m.role === 'user' || m.role === 'assistant'));
    if (!validMsgs.some((m) => m.role === 'user' && !m.isError)) return null;
    return {
      id: state.sessionId,
      model: state.currentModel,
      source: state.source,
      compaction: state.compaction,
      messages: validMsgs.map((m) => ({
        role: m.role,
        text: m.text || '',
        historyText: m.historyText || '',
        ctxSummary: m.ctxSummary || '',
        isError: !!m.isError,
        thoughtSec: m.thoughtSec || '',
        answerInfo: m.answerInfo,
        choiceCards: Array.isArray(m.choiceCards)
          ? m.choiceCards
            .filter((c) => c && (c.status === 'submitted' || c.status === 'skipped'))
            .map((c) => ({
              id: c.id,
              mode: c.mode,
              status: c.status,
              questions: c.questions,
              answers: c.answers || [],
            }))
          : [],
      })),
    };
  }

  function persistCurrentSession() {
    if (!bridge || !bridge.saveSession || deletingSessions.has(state.sessionId) || clearingSession === state.sessionId) return;
    const session = currentSessionPayload();
    if (session) bridge.saveSession(JSON.stringify(session));
  }

  function formatHistoryTime(tsSec) {
    const d = new Date((Number(tsSec) || 0) * 1000);
    const now = new Date();
    const pad = (n) => (n < 10 ? '0' + n : String(n));
    const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    const sameDay = d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
    if (sameDay) return hm;
    return `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
  }

  function getHistoryGroupKey(tsSec) {
    const d = new Date((Number(tsSec) || 0) * 1000);
    const now = new Date();
    const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const startYest = startToday - 86400000;
    const t = d.getTime();
    if (t >= startToday) return 'today';
    if (t >= startYest) return 'yesterday';
    return 'earlier';
  }

  function renderHistoryList(items) {
    if (!elHistoryList) return;
    const list = Array.isArray(items) ? items : [];
    state.historyItems = list;
    const en = state.lang === 'en';
    if (elHistoryCountText) {
      elHistoryCountText.textContent = en ? `${list.length} chat(s)` : `${list.length} 条记录`;
    }
    if (!list.length) {
      const q = elInpHistorySearch ? elInpHistorySearch.value.trim() : '';
      elHistoryList.innerHTML = `<div class="history-empty">${
        q
          ? (en ? 'No matching chats found.' : '未找到匹配的对话记录')
          : (en ? 'Your conversations are saved here automatically so you can resume anytime.' : '你的对话会自动保存在这里，随时可回溯继续提问')
      }</div>`;
      return;
    }
    const labels = en
      ? { today: 'Today', yesterday: 'Yesterday', earlier: 'Earlier' }
      : { today: '今天', yesterday: '昨天', earlier: '更早' };
    let html = '';
    let lastGroup = '';
    for (let i = 0; i < list.length; i++) {
      const it = list[i];
      const gk = getHistoryGroupKey(it.updated_at);
      if (gk !== lastGroup) {
        lastGroup = gk;
        html += `<div class="history-group-label">${labels[gk]}</div>`;
      }
      const isCur = it.id === state.sessionId;
      const isConf = pendingDeleteHistoryId === it.id;
      const turnsLabel = en ? `${it.turn_count || 1}t` : `${it.turn_count || 1} 轮`;
      const meta = [formatHistoryTime(it.updated_at), turnsLabel, it.model || ''].filter(Boolean).join(' · ');
      const delInner = isConf
        ? (en ? 'Confirm' : '确认')
        : '<svg width="11.5" height="11.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>';
      html += `
        <div class="history-item ${isCur ? 'active' : ''}" data-sid="${escapeHtml(it.id)}">
          <div class="history-item-body">
            <div class="history-item-title">${escapeHtml(it.title || '')}</div>
            <div class="history-item-meta">${escapeHtml(meta)}</div>
          </div>
          <button class="history-item-del ${isConf ? 'confirming' : ''}" type="button" data-del-sid="${escapeHtml(it.id)}" aria-label="${en ? 'Delete' : '删除'}">${delInner}</button>
        </div>`;
    }
    elHistoryList.innerHTML = html;
  }

  function openHistoryDrawer() {
    closeModelMenu();
    closeCmdMenu();
    if (elSettingsBackdrop && elSettingsBackdrop.classList.contains('open')) {
      closeSettings(true);
    }
    state.historyOpen = true;
    elShell.classList.add('history-open');
    if (elBtnHistory) elBtnHistory.dataset.active = 'true';
    const q = elInpHistorySearch ? elInpHistorySearch.value.trim() : '';
    if (bridge && bridge.listSessions) bridge.listSessions(q);
    else renderHistoryList(state.historyItems);
  }

  function closeHistoryDrawer() {
    state.historyOpen = false;
    elShell.classList.remove('history-open');
    if (elBtnHistory) elBtnHistory.dataset.active = 'false';
    pendingDeleteHistoryId = '';
    pendingClearHistory = false;
    if (elBtnHistoryClear) {
      elBtnHistoryClear.classList.remove('confirming');
      elBtnHistoryClear.textContent = I18N[state.lang || 'zh'].history_clear;
    }
  }

  if (elBtnHistory) {
    elBtnHistory.addEventListener('click', () => {
      if (state.historyOpen) closeHistoryDrawer();
      else openHistoryDrawer();
    });
  }
  if (elHistoryScrim) elHistoryScrim.addEventListener('click', closeHistoryDrawer);
  const elBtnHistoryClose = document.getElementById('btnHistoryClose');
  if (elBtnHistoryClose) elBtnHistoryClose.addEventListener('click', closeHistoryDrawer);
  const elBtnHistoryNew = document.getElementById('btnHistoryNew');
  if (elBtnHistoryNew) {
    elBtnHistoryNew.addEventListener('click', () => {
      closeHistoryDrawer();
      startNewChat();
    });
  }
  if (elInpHistorySearch) {
    elInpHistorySearch.addEventListener('input', () => {
      clearTimeout(historySearchTimer);
      historySearchTimer = setTimeout(() => {
        if (bridge && bridge.listSessions) bridge.listSessions(elInpHistorySearch.value.trim());
      }, 160);
    });
  }
  if (elHistoryList) {
    elHistoryList.addEventListener('click', (e) => {
      const delBtn = e.target.closest('.history-item-del');
      if (delBtn) {
        e.stopPropagation();
        const sid = delBtn.dataset.delSid || '';
        if (!sid) return;
        if (pendingDeleteHistoryId !== sid) {
          pendingDeleteHistoryId = sid;
          clearTimeout(pendingDeleteHistoryTimer);
          pendingDeleteHistoryTimer = setTimeout(() => {
            pendingDeleteHistoryId = '';
            renderHistoryList(state.historyItems);
          }, 2600);
          renderHistoryList(state.historyItems);
          return;
        }
        clearTimeout(pendingDeleteHistoryTimer);
        pendingDeleteHistoryId = '';
        if (bridge && bridge.deleteSession && !deletingSessions.has(sid)) {
          deletingSessions.add(sid);
          bridge.deleteSession(sid);
        }
        return;
      }
      const row = e.target.closest('.history-item');
      if (!row) return;
      const sid = row.dataset.sid || '';
      if (!sid) return;
      if (bridge && bridge.loadSession) bridge.loadSession(sid);
      closeHistoryDrawer();
    });
  }
  if (elBtnHistoryClear) {
    elBtnHistoryClear.addEventListener('click', () => {
      if (!state.historyItems.length) return;
      const en = state.lang === 'en';
      if (!pendingClearHistory) {
        pendingClearHistory = true;
        elBtnHistoryClear.classList.add('confirming');
        elBtnHistoryClear.textContent = en ? 'Confirm Clear' : '确认清空';
        clearTimeout(pendingClearHistoryTimer);
        pendingClearHistoryTimer = setTimeout(() => {
          pendingClearHistory = false;
          elBtnHistoryClear.classList.remove('confirming');
          elBtnHistoryClear.textContent = I18N[state.lang || 'zh'].history_clear;
        }, 2600);
        return;
      }
      clearTimeout(pendingClearHistoryTimer);
      pendingClearHistory = false;
      elBtnHistoryClear.classList.remove('confirming');
      elBtnHistoryClear.textContent = I18N[state.lang || 'zh'].history_clear;
      if (bridge && bridge.clearSessions && clearingSession === null) {
        clearingSession = state.sessionId;
        bridge.clearSessions();
      }
    });
  }

  // 只有最后一段纯文本追加时复用节点。代码、行内标记和段落结构变化仍交给 Markdown。
  const streamingHtml = new WeakMap();
  function renderStreamBody(el, html, dot) {
    const previous = streamingHtml.get(el);
    if (dot) streamingHtml.set(el, html);
    else streamingHtml.delete(el);
    if (dot && previous && html === previous) return;
    const tail = el.lastElementChild;
    const paragraph = tail && tail.previousElementSibling;
    if (dot && previous && previous.endsWith('</p>') && html.endsWith('</p>')
        && tail && tail.classList.contains('stream-dot') && paragraph && paragraph.tagName === 'P'
        && html.startsWith(previous.slice(0, -4))) {
      const added = html.slice(previous.length - 4, -4);
      if (added && !/[<&]/.test(added)) {
        if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
          paragraph.append(added);
        } else {
          const span = document.createElement('span');
          span.className = 'stream-fragment';
          span.textContent = added;
          span.addEventListener('animationend', () => {
            span.replaceWith(...span.childNodes);
            paragraph.normalize();
          }, { once: true });
          paragraph.appendChild(span);
        }
        return;
      }
    }
    el.innerHTML = html + dot;
  }

  function updateAssistantNode(aiEl, m, idx, isStreaming) {
    const codeOut = [];
    state.codeBlocksByMsg[idx] = codeOut;
    const extracted = typeof extractChoiceBlocks === 'function'
      ? extractChoiceBlocks(m.text, isStreaming)
      : { cleanText: m.text || '', blocks: [], hasOpenChoice: false };
    m._hasOpenChoice = !!extracted.hasOpenChoice;
    if (!m.restored && extracted.blocks.length) {
      syncCliChoiceCards(m, idx, extracted.blocks);
    }
    const hasPendingApproval = Array.isArray(m.toolSteps)
      && m.toolSteps.some((s) => s && s.kind === 'diff' && s.status === 'pending');
    const hasPendingChoice = Array.isArray(m.choiceCards)
      && m.choiceCards.some((c) => c && c.status === 'pending');
    const showDot = isStreaming && !((hasPendingApproval || hasPendingChoice) && !extracted.cleanText);
    const dot = showDot ? '<span class="stream-dot" aria-hidden="true"></span>' : '';
    renderStreamBody(aiEl, renderMarkdown(extracted.cleanText, idx, codeOut, isStreaming), dot);
    const row = aiEl.parentElement;
    if (!row) return;
    let choicesEl = row.querySelector('.msg-choices');
    if (!choicesEl) {
      choicesEl = document.createElement('div');
      choicesEl.className = 'msg-choices';
      aiEl.insertAdjacentElement('afterend', choicesEl);
    }
    // 若用户正在选择卡片的自定义输入框打字，避免流式重绘抢走光标焦点
    const activeInputInChoices = document.activeElement && choicesEl.contains(document.activeElement);
    if (!activeInputInChoices) {
      renderChoiceCardsInto(choicesEl, m.choiceCards || [], idx, m._hasOpenChoice);
    }
    let actBar = row.querySelector('.msg-actions');
    if (isStreaming || !m.text) {
      if (actBar) actBar.remove();
      return;
    }
    if (!actBar) {
      actBar = document.createElement('div');
      actBar.className = 'msg-actions';
      const en = state.lang === 'en';
      actBar.innerHTML = `
        <button class="msg-act-btn" type="button" data-msg-action="copy" data-msg-idx="${idx}">
          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
          <span>${en ? 'Copy' : '复制全文'}</span>
        </button>
        <button class="msg-act-btn" type="button" data-msg-action="retry" data-msg-idx="${idx}">
          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-2.64-6.36L21 8"/><path d="M21 3v5h-5"/></svg>
          <span>${en ? 'Retry' : '重新回答'}</span>
        </button>`;
      row.appendChild(actBar);
    }
  }

  function syncChatEmptyState() {
    const isEmpty = state.messages.length === 0;
    elStage.classList.toggle('is-empty', isEmpty);
    elShell.classList.toggle('in-chat', !isEmpty);
    syncNewChatBtn();
    return isEmpty;
  }

  function removeInlineThinkingNode() {
    const old = elChat.querySelector('.msg-thinking-holder');
    if (old) old.remove();
  }

  function renderInlineThinkingNode() {
    if (!state.busy || state.thinkStep < 0 || state.thinkStep >= 2) {
      removeInlineThinkingNode();
      return;
    }
    const last = state.messages[state.messages.length - 1];
    if (!state.compacting && last && last.role === 'assistant' && !last.isError && last.text) {
      removeInlineThinkingNode();
      return;
    }
    let holder = elChat.querySelector('.msg-thinking-holder');
    const en = state.lang === 'en';
    const labelText = state.compacting
      ? ((I18N[state.lang] && I18N[state.lang].compact_running) || (en ? 'Summarizing the conversation…' : '正在生成对话摘要…'))
      : (state.thinkStep === 0
        ? (en ? 'Preparing context…' : '整理上下文…')
        : (en ? 'Waiting for reply…' : '等待回复…'));
    const sec = state.thinkStartedAt
      ? Math.max(0.1, (performance.now() - state.thinkStartedAt) / 1000).toFixed(1) + 's'
      : '';
    if (!holder) {
      holder = document.createElement('div');
      holder.className = 'msg-row msg-thinking-holder';
      holder.innerHTML = `
        <div class="msg-thinking-inline">
          <span class="think-grid" aria-hidden="true"></span>
          <span class="think-text"></span>
          <span class="think-elapsed"></span>
        </div>`;
      elChat.appendChild(holder);
    } else if (holder !== elChat.lastElementChild) {
      elChat.appendChild(holder);
    }
    const txtEl = holder.querySelector('.think-text');
    const secEl = holder.querySelector('.think-elapsed');
    if (txtEl) txtEl.textContent = labelText;
    if (secEl) secEl.textContent = sec;
  }

  let lastRenderedSessionId = '';

  function renderChat(forceRebuild = false) {
    if (streamRenderRaf) {
      cancelAnimationFrame(streamRenderRaf);
      streamRenderRaf = 0;
    }
    if (syncChatEmptyState()) {
      elChat.innerHTML = '';
      state.codeBlocksByMsg = [];
      lastRenderedSessionId = state.sessionId;
      renderChatNavRail();
      updateContextGauge();
      return;
    }
    removeInlineThinkingNode();
    // 增量同步：仅追加新增消息，更新最后一条流式消息，绝不销毁历史消息 DOM（保留用户选区与滚动条）；
    // 切换会话或显式 forceRebuild 时强制整表重建，防止跨会话旧 DOM 残留串台
    const existingCount = elChat.children.length;
    if (forceRebuild || lastRenderedSessionId !== state.sessionId || existingCount > state.messages.length) {
      elChat.innerHTML = '';
      state.codeBlocksByMsg = [];
    }
    lastRenderedSessionId = state.sessionId;
    const prevCount = elChat.children.length;
    for (let i = prevCount; i < state.messages.length; i++) {
      elChat.appendChild(buildMessageRowNode(state.messages[i], i));
    }
    if (prevCount !== state.messages.length) {
      renderChatNavRail();
    }
    const lastIdx = state.messages.length - 1;
    const lastMsg = state.messages[lastIdx];
    const lastRow = elChat.lastElementChild;
    if (lastMsg && lastMsg.role === 'assistant' && !lastMsg.isError && lastRow) {
      const aiEl = lastRow.querySelector('.msg-ai');
      if (aiEl) {
        updateAssistantNode(aiEl, lastMsg, lastIdx, state.busy);
      }
    }
    renderInlineThinkingNode();
    updateContextGauge();
    scrollChatToBottom();
  }

  function scheduleStreamRender() {
    if (streamRenderRaf) return;
    streamRenderRaf = requestAnimationFrame(() => {
      streamRenderRaf = 0;
      const lastIdx = state.messages.length - 1;
      if (lastIdx < 0) return;
      const lastMsg = state.messages[lastIdx];
      if (!lastMsg || lastMsg.role !== 'assistant' || lastMsg.isError) return;
      syncChatEmptyState();
      removeInlineThinkingNode();
      if (elChat.children.length <= lastIdx) {
        for (let i = elChat.children.length; i <= lastIdx; i++) {
          elChat.appendChild(buildMessageRowNode(state.messages[i], i));
        }
      } else {
        const lastRow = elChat.lastElementChild;
        const aiEl = lastRow && lastRow.querySelector('.msg-ai');
        if (aiEl) updateAssistantNode(aiEl, lastMsg, lastIdx, state.busy);
      }
      updateContextGauge();
      scrollChatToBottom();
    });
  }

  elChat.addEventListener('scroll', () => {
    if (!navSyncRaf) {
      navSyncRaf = requestAnimationFrame(() => {
        navSyncRaf = 0;
        syncActiveChatNavDot();
      });
    }
    if (programmaticScroll) return;
    const distToBottom = elChat.scrollHeight - elChat.scrollTop - elChat.clientHeight;
    state.userScrolledUp = distToBottom > 28;
  }, { passive: true });

  const MAX_ATTACHED_IMAGES = 8;

  function addAttachedImages(items, replace = false) {
    if (replace) state.attachedImages = [];
    if (!Array.isArray(items) || !items.length) return 0;
    const existing = new Set(state.attachedImages.map((img) => img.path));
    let added = 0;
    for (const item of items) {
      if (!item || !item.path || existing.has(item.path)) continue;
      if (state.attachedImages.length >= MAX_ATTACHED_IMAGES) break;
      state.attachedImages.push({
        path: item.path,
        name: item.name || item.path.split(/[\\/]/).pop() || 'image',
        data_url: item.data_url || '',
        dim: item.dim || '',
      });
      existing.add(item.path);
      added += 1;
    }
    return added;
  }

  let ctxSwitchTimer = 0;
  function renderContext(animateSwitch = false) {
    const hasImages = state.attachedImages.length > 0;
    const hasQuote = Boolean(state.selectedText);
    const hasFiles = state.attachedFiles.length > 0;
    const anyCtx = hasImages || hasQuote || hasFiles;
    const en = state.lang === 'en';

    if (animateSwitch && elCtxBar.classList.contains('visible')) {
      elCtxBar.classList.add('switching');
      clearTimeout(ctxSwitchTimer);
      ctxSwitchTimer = setTimeout(() => elCtxBar.classList.remove('switching'), 130);
    }

    if (elCtxImagesRow) {
      if (hasImages) {
        const rmLabel = en ? 'Remove' : '移除';
        const addTip = en ? 'Add another screenshot' : '继续截屏加图';
        const tilesHtml = state.attachedImages.map((img, idx) => `
          <div class="ctx-img-tile" data-img-idx="${idx}" title="${escapeHtml(img.dim ? `${img.dim} · ${en ? 'Click to preview' : '点击查看大图'}` : (en ? 'Click to preview' : '点击查看大图'))}">
            <img class="ctx-img-thumb" src="${escapeHtml(img.data_url || '')}" alt="attachment-${idx + 1}" />
            <button class="ctx-img-rm" type="button" data-img-rm="${idx}" aria-label="${rmLabel}">
              <svg width="8" height="8" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round">
                <path d="M6 6l12 12M18 6L6 18"/>
              </svg>
            </button>
          </div>
        `).join('');
        const addBtnHtml = state.attachedImages.length < MAX_ATTACHED_IMAGES
          ? `<button class="ctx-img-add" type="button" id="btnAddMoreShot" data-tip="${addTip}" aria-label="${addTip}">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round">
                <path d="M12 5v14M5 12h14"/>
              </svg>
            </button>`
          : '';
        elCtxImagesRow.innerHTML = tilesHtml + addBtnHtml;
        elCtxImagesRow.classList.add('visible');
      } else {
        elCtxImagesRow.innerHTML = '';
        elCtxImagesRow.classList.remove('visible');
      }
    }

    if (hasQuote) {
      if (elCtxQuote) elCtxQuote.style.display = 'block';
      elCtxSnippet.textContent = state.selectedText.replace(/\s+/g, ' ');
      elCtxPrimaryRow.classList.add('visible');
    } else {
      elCtxPrimaryRow.classList.remove('visible');
    }

    if (hasFiles) {
      const truncMark = en ? ' · trimmed' : ' · 已截断';
      elCtxFilesRow.innerHTML = state.attachedFiles.map((f, idx) => `
        <span class="ctx-file-chip" title="${escapeHtml(f.path || f.name)}">
          <span class="ctx-file-name">${escapeHtml(f.name)}</span>
          <span class="ctx-file-meta">${escapeHtml(f.size_label || '')}${f.truncated ? truncMark : ''}</span>
          <button class="ctx-file-rm" data-file-idx="${idx}" aria-label="remove">
            <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round">
              <path d="M6 6l12 12M18 6L6 18"/>
            </svg>
          </button>
        </span>
      `).join('');
      elCtxFilesRow.classList.add('visible');
    } else {
      elCtxFilesRow.innerHTML = '';
      elCtxFilesRow.classList.remove('visible');
    }

    elCtxBar.classList.toggle('visible', anyCtx);
    updateInputPlaceholder();
    syncNewChatBtn();
    updateSendReady();
    updateContextGauge();
  }

  if (elCtxImagesRow) {
    elCtxImagesRow.addEventListener('click', (e) => {
      const rmBtn = e.target.closest('.ctx-img-rm');
      if (rmBtn) {
        e.stopPropagation();
        const idx = parseInt(rmBtn.dataset.imgRm, 10);
        if (!isNaN(idx) && idx >= 0 && idx < state.attachedImages.length) {
          state.attachedImages.splice(idx, 1);
          renderContext(true);
        }
        return;
      }
      if (e.target.closest('#btnAddMoreShot')) {
        if (bridge && bridge.recapture) bridge.recapture();
        return;
      }
      const tile = e.target.closest('.ctx-img-tile');
      if (tile) {
        const idx = parseInt(tile.dataset.imgIdx, 10);
        const item = !isNaN(idx) ? state.attachedImages[idx] : null;
        if (item && item.path && bridge && bridge.openImagePreview) {
          bridge.openImagePreview(item.path);
        }
      }
    });
  }

  elCtxFilesRow.addEventListener('click', (e) => {
    const rm = e.target.closest('.ctx-file-rm');
    if (!rm) return;
    const idx = parseInt(rm.dataset.fileIdx, 10);
    if (!isNaN(idx) && idx >= 0 && idx < state.attachedFiles.length) {
      state.attachedFiles.splice(idx, 1);
      renderContext(true);
    }
  });

  // ---- `/` 搜索引导斜杠指令菜单（1.6 锚点展开 + 25ms 交错 + 滑动高亮块） ----
  function closeCmdMenu() {
    if (!elCmdMenu.classList.contains('open') && state.cmdFiltered.length === 0) return;
    elCmdMenu.classList.remove('open');
    state.cmdFiltered = [];
  }

  function syncCmdHighlight() {
    const items = elCmdMenu.querySelectorAll('.cmd-item');
    const pill = elCmdMenu.querySelector('.cmd-hover-pill');
    items.forEach((el, i) => el.classList.toggle('active', i === state.cmdActiveIdx));
    const active = items[state.cmdActiveIdx];
    if (active && pill) {
      pill.style.opacity = '1';
      pill.style.height = active.offsetHeight + 'px';
      pill.style.transform = `translateY(${active.offsetTop}px)`;
    }
  }

  function updateCmdMenu() {
    const val = elInput.value;
    if (!val.startsWith('/') || val.indexOf(' ') !== -1 || val.indexOf('\n') !== -1) {
      closeCmdMenu();
      return;
    }
    const q = val.toLowerCase();
    const list = SLASH_COMMANDS.filter((c) => c.cmd.startsWith(q));
    if (!list.length) {
      closeCmdMenu();
      return;
    }
    state.cmdFiltered = list;
    state.cmdActiveIdx = Math.min(state.cmdActiveIdx, list.length - 1);
    const en = state.lang === 'en';
    elCmdMenu.innerHTML = '<div class="cmd-hover-pill" aria-hidden="true"></div>' + list.map((c, i) => `
      <div class="cmd-item ${i === state.cmdActiveIdx ? 'active' : ''}" data-idx="${i}" style="--i:${i}">
        <span class="cmd-slash">${escapeHtml(c.cmd)}</span>
        <span class="cmd-desc">${escapeHtml(en ? c.en : c.zh)}</span>
      </div>
    `).join('');
    elCmdMenu.classList.add('open');
    requestAnimationFrame(syncCmdHighlight);
  }

  function executeSlashCommand(item) {
    if (!item) return;
    closeCmdMenu();
    if (item.action === 'compact') {
      submitPrompt(item.cmd);
      return;
    }
    elInput.value = '';
    autoResizeInput();
    if (item.action === 'capture') {
      if (bridge) bridge.recapture();
      return;
    }
    if (item.action === 'new') {
      startNewChat();
      return;
    }
    const prompt = state.lang === 'en' ? item.promptEn : item.promptZh;
    if (hasAnyContext()) {
      submitPrompt(prompt);
    } else {
      elInput.value = prompt + ' ';
      autoResizeInput();
      elInput.focus();
    }
  }

  elCmdMenu.addEventListener('mousemove', (e) => {
    const row = e.target.closest('.cmd-item');
    if (!row) return;
    const idx = parseInt(row.dataset.idx, 10);
    if (!isNaN(idx)) {
      state.cmdActiveIdx = idx;
      syncCmdHighlight();
    }
  });
  elCmdMenu.addEventListener('mousedown', (e) => {
    const row = e.target.closest('.cmd-item');
    if (!row) return;
    e.preventDefault();
    const idx = parseInt(row.dataset.idx, 10);
    if (!isNaN(idx) && state.cmdFiltered[idx]) {
      executeSlashCommand(state.cmdFiltered[idx]);
    }
  });

  function startNewChat(silent = false) {
    if (bridge) bridge.stopGeneration();
    persistCurrentSession();
    closeCmdMenu();
    closeModelMenu();
    closeHistoryDrawer();
    state.sessionId = generateSessionId();
    state.compaction = null;
    state.messages = [];
    state.selectedText = '';
    state.attachedImages = [];
    state.attachedFiles = [];
    state.source = '桌面';
    state.userScrolledUp = false;
    elInput.value = '';
    autoResizeInput();
    updateSourceDisplay('');
    setBusy(false);
    setStepProgress(-1, false);
    applyRandomGreeting(true);
    renderContext();
    renderChat();
    elInput.focus();
    if (!silent) {
      showToast(state.lang === 'en' ? 'New chat started' : '已开启新对话');
    }
  }

  function stopThinkTimer() {
    if (state.thinkTimer) {
      clearInterval(state.thinkTimer);
      state.thinkTimer = 0;
    }
  }

  function setStepProgress(stepIdx, visible) {
    if (!visible || stepIdx < 0) {
      stopThinkTimer();
      state.thinkStep = -1;
      state.thinkStartedAt = 0;
      removeInlineThinkingNode();
      return;
    }
    if (stepIdx < 2) {
      state.thinkStep = stepIdx;
      if (!state.thinkStartedAt) state.thinkStartedAt = performance.now();
      renderInlineThinkingNode();
      scrollChatToBottom();
      if (!state.thinkTimer) {
        state.thinkTimer = setInterval(() => {
          if (!state.busy || state.thinkStep < 0 || state.thinkStep >= 2) {
            stopThinkTimer();
            return;
          }
          renderInlineThinkingNode();
        }, 100);
      }
    } else {
      stopThinkTimer();
      state.thinkStep = 2;
      removeInlineThinkingNode();
    }
  }

  function setBusy(busy) {
    state.busy = busy;
    if (!busy) state.compacting = false;
    const en = state.lang === 'en';
    elBtnSend.dataset.state = busy ? 'busy' : 'idle';
    elBtnSend.dataset.tip = busy ? (en ? 'Stop' : '停止') : (en ? 'Send' : '发送');
    if (elBtnModel) elBtnModel.classList.toggle('is-busy', !!busy);
    updateSendReady();
  }

  function autoResizeInput() {
    elInput.style.height = '28px';
    const sh = elInput.scrollHeight;
    const targetH = elInput.value.indexOf('\n') === -1 && sh <= 32 ? 28 : Math.min(88, Math.max(28, sh));
    elInput.style.height = targetH + 'px';
    elInput.style.overflowY = sh > 88 ? 'auto' : 'hidden';
    elInput.parentElement.classList.toggle('multiline', targetH > 30);
    updateSendReady();
  }
  elInput.addEventListener('input', () => {
    autoResizeInput();
    updateCmdMenu();
    updateContextGauge();
  });

  function openModelScanGuide() {
    openSettings('models');
    if (elBtnScanModels && !elBtnScanModels.classList.contains('is-scanning')) {
      elBtnScanModels.click();
    }
  }

  function buildContextSummary() {
    const parts = [];
    if (state.attachedImages.length > 0) {
      const n = state.attachedImages.length;
      parts.push(state.lang === 'en' ? (n === 1 ? '1 image' : `${n} images`) : `${n} 张图片`);
    } else if (state.screenShare) {
      parts.push(state.lang === 'en' ? 'Live Screen' : '共享屏幕');
    }
    if (state.webSearch) {
      parts.push(state.lang === 'en' ? 'Search requested' : '已请求搜索');
    }
    if (state.agentMode) {
      const wsName = (state.workspaceDir || '').split(/[\\/]/).filter(Boolean).pop() || '';
      parts.push(state.lang === 'en' ? (wsName ? `Agent · ${wsName}` : 'Agent') : (wsName ? `Agent · ${wsName}` : 'Agent 模式'));
    }
    if (state.selectedText) {
      const snip = state.selectedText.replace(/\s+/g, ' ').slice(0, 26);
      parts.push(state.lang === 'en' ? `Selection: "${snip}${state.selectedText.length > 26 ? '…' : ''}"` : `引用：“${snip}${state.selectedText.length > 26 ? '…' : ''}”`);
    }
    if (state.attachedFiles.length > 0) {
      const names = state.attachedFiles.map((f) => f.name).slice(0, 2).join(', ');
      const extra = state.attachedFiles.length > 2 ? ` +${state.attachedFiles.length - 2}` : '';
      parts.push(state.lang === 'en' ? `Files: ${names}${extra}` : `文件：${names}${extra}`);
    }
    return parts.join(' · ');
  }

  function buildHistoryTextForUser(promptText, selectedText, files) {
    const chunks = [];
    if (selectedText) chunks.push(`[Selected]\n${selectedText}`);
    if (Array.isArray(files) && files.length) {
      for (const f of files) {
        if (f && f.name && f.content) {
          chunks.push(`[File: ${f.name}]\n${f.content.slice(0, 4000)}`);
        }
      }
    }
    chunks.push(promptText);
    return chunks.join('\n\n');
  }

  function stopCurrentGeneration(showNotice = true) {
    if (!state.busy) return;
    if (bridge) bridge.stopGeneration();
    setBusy(false);
    setStepProgress(-1, false);
    renderChat();
    if (showNotice) {
      showToast(state.lang === 'en' ? 'Stopped' : '已停止');
    }
  }

  function startCompaction() {
    const dict = I18N[state.lang] || I18N.zh;
    if (!bridge || !bridge.compactConversation) {
      showToast(dict.compact_unavailable);
      return;
    }
    if (state.historyTurns <= 0) {
      closeCmdMenu();
      showToast(state.lang === 'en'
        ? 'Single-turn mode (History Turns = 0) does not need compaction.'
        : '当前为单轮模式（历史轮数为 0），无需压缩对话');
      return;
    }
    const session = currentSessionPayload();
    if (!session) {
      showToast(dict.compact_empty);
      return;
    }
    closeCmdMenu();
    elInput.value = '';
    autoResizeInput();
    state.userScrolledUp = false;
    state.compacting = true;
    setBusy(true);
    setStepProgress(0, true);
    showToast(dict.compact_running);
    bridge.compactConversation(JSON.stringify(session));
  }

  function submitPrompt(overrideText, allowStop = false) {
    if (state.busy) {
      if (allowStop) {
        stopCurrentGeneration(true);
      } else {
        showToast(state.lang === 'en' ? 'Generating… click Stop or press Esc' : '正在生成中，点击停止按钮或按 Esc 停止');
      }
      return;
    }
    if (!state.models.length) {
      showToast(state.lang === 'en' ? 'No model configured — scanning local models…' : '未配置可用模型，正在打开本机模型扫描…');
      openModelScanGuide();
      return;
    }
    let text = (overrideText !== undefined ? overrideText : elInput.value).trim();
    if (text.toLowerCase() === '/compact') {
      startCompaction();
      return;
    }
    if (!usagePanel.validQuery(text, showToast)) return;
    if (!text) {
      if (state.attachedImages.length > 1) text = state.lang === 'en' ? 'Summarize and compare these images concisely.' : '结合这几张图片用简洁中文总结重点或对比差异。';
      else if (state.attachedImages.length === 1) text = state.lang === 'en' ? 'Summarize this image concisely.' : '结合图片用简洁中文总结核心信息。';
      else if (state.screenShare) text = state.lang === 'en' ? 'Describe what is on my current screen and help me.' : '结合我当前的屏幕画面，简明说明重点内容或下一步建议。';
      else if (state.attachedFiles.length > 0) text = state.lang === 'en' ? 'Summarize the attached files.' : '结合附带文件用简洁中文总结核心内容。';
      else if (state.selectedText) text = state.lang === 'en' ? 'Explain this selection concisely.' : '用简洁中文解释这段内容。';
      else return;
    }
    closeCmdMenu();
    if (overrideText === undefined) {
      elInput.value = '';
      autoResizeInput();
    }

    // 仅携带有效非错误历史，防止错误卡片或孤立消息污染多轮上下文
    const priorHistory = getUncompactedMessages()
      .filter((m) => !m.isError && (m.role === 'user' || m.role === 'assistant'))
      .map((m) => ({ role: m.role, text: m.historyText || m.text }));

    const sendSelected = state.selectedText;
    const sendImagesSnap = state.attachedImages.map((img) => ({
      path: img.path || '',
      name: img.name || '',
      data_url: img.data_url || '',
      dim: img.dim || '',
    }));
    const sendImagePaths = sendImagesSnap.map((img) => img.path).filter(Boolean);
    const sendImagePath = sendImagePaths[0] || '';
    const sendFiles = state.attachedFiles.map((f) => ({
      name: f.name,
      path: f.path,
      truncated: !!f.truncated,
      content: f.content,
    }));
    const ctxSummary = buildContextSummary();
    const historyText = buildHistoryTextForUser(text, sendSelected, sendFiles);
    const retryCtx = {
      selectedText: sendSelected,
      images: sendImagesSnap,
      files: sendFiles.map((f) => ({
        name: f.name,
        path: f.path,
        truncated: f.truncated,
        content: f.content,
      })),
    };

    // 本轮附件立即归档到该条用户消息并清空待发送方砖，防止后续追问重复上传大图与大文件
    state.selectedText = '';
    state.attachedImages = [];
    state.attachedFiles = [];
    renderContext();

    state.userScrolledUp = false;
    state.messages.push({ role: 'user', text, historyText, ctxSummary, retryCtx });
    renderChat();
    setBusy(true);
    setStepProgress(0, true);

    if (bridge) {
      bridge.sendPrompt(JSON.stringify({
        prompt: text,
        model: state.currentModel,
        selected_text: sendSelected,
        image_path: sendImagePath,
        image_paths: sendImagePaths,
        files: sendFiles,
        session_id: state.sessionId,
        history_text: historyText,
        reasoning_effort: reasoningChoice.get(state.currentModel) || undefined,
        history: priorHistory,
        compaction_summary: state.compaction && state.historyTurns > 0 ? state.compaction.summary : '',
        source: state.source,
        web_search: !!state.webSearch,
        screen_share: !!state.screenShare,
        agent_mode: !!state.agentMode,
      }));
    }
  }

  elBtnSend.addEventListener('click', () => submitPrompt(undefined, true));
  elInput.addEventListener('keydown', (e) => {
    if (e.isComposing) return;
    if (elCmdMenu.classList.contains('open') && state.cmdFiltered.length) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        state.cmdActiveIdx = (state.cmdActiveIdx + 1) % state.cmdFiltered.length;
        syncCmdHighlight();
        return;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        state.cmdActiveIdx = (state.cmdActiveIdx - 1 + state.cmdFiltered.length) % state.cmdFiltered.length;
        syncCmdHighlight();
        return;
      }
      if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
        e.preventDefault();
        executeSlashCommand(state.cmdFiltered[state.cmdActiveIdx]);
        return;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        closeCmdMenu();
        return;
      }
    }
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      submitPrompt(undefined, false);
    }
  });
  document.addEventListener('keydown', (e) => {
    if (state.recordingRole) {
      handleHotkeyRecordingKeydown(e);
      return;
    }
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'n') {
      if (!elSettingsBackdrop.classList.contains('open')) {
        e.preventDefault();
        startNewChat();
        return;
      }
    }
    if (e.key === 'Escape') {
      e.preventDefault();
      if (usagePanel.close()) return;
      const pendingChoice = getActivePendingChoiceCard();
      if (elCmdMenu.classList.contains('open')) closeCmdMenu();
      else if (elOceanPopover && elOceanPopover.classList.contains('open')) closeOceanPopover();
      else if (state.historyOpen) closeHistoryDrawer();
      else if (elSettingsBackdrop.classList.contains('open')) closeSettings(true);
      else if (elModelMenu.classList.contains('open')) closeModelMenu();
      else if (pendingChoice) finalizeChoiceCard(pendingChoice.card, pendingChoice.msgIdx, true);
      else if (state.busy) stopCurrentGeneration(true);
      else if (bridge) bridge.closePopup();
      return;
    }
    // 当存在活跃的内联选择卡片且焦点不在文本输入框中时，支持数字键 1-9 快选与 Enter 确认
    const ae = document.activeElement;
    const inOtherChoiceInput = !!(ae && ae.classList && ae.classList.contains('qa-choice-other-input'));
    const inTextEditor = !!(ae && (ae.tagName === 'TEXTAREA' || (ae.tagName === 'INPUT' && !inOtherChoiceInput)));
    if (!inTextEditor && !elSettingsBackdrop.classList.contains('open') && !state.historyOpen) {
      const pending = getActivePendingChoiceCard();
      if (pending) {
        const { card, msgIdx } = pending;
        const qs = card.questions || [];
        const curIdx = Math.max(0, Math.min(qs.length - 1, Number(card.activeIdx || 0)));
        const curQ = qs[curIdx];
        const draft = card.drafts && card.drafts[curIdx];
        if (inOtherChoiceInput) {
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            if (curIdx < qs.length - 1) {
              card.activeIdx = curIdx + 1;
              refreshChoiceCardsDomForIndex(msgIdx);
            } else if (hasAnyChoiceCardSelection(card)) {
              finalizeChoiceCard(card, msgIdx, false);
            }
          }
          return;
        }
        if (!e.ctrlKey && !e.metaKey && !e.altKey && /^[1-9]$/.test(e.key) && curQ && draft) {
          const num = parseInt(e.key, 10);
          if (num <= curQ.options.length) {
            e.preventDefault();
            const val = curQ.options[num - 1];
            if (curQ.is_multi_select) {
              const pos = draft.selected.indexOf(val);
              if (pos >= 0) draft.selected.splice(pos, 1);
              else draft.selected.push(val);
            } else {
              draft.selected = [val];
              draft.otherActive = false;
            }
            refreshChoiceCardsDomForIndex(msgIdx);
            return;
          }
          if (num === curQ.options.length + 1) {
            e.preventDefault();
            draft.otherActive = !draft.otherActive;
            if (!curQ.is_multi_select && draft.otherActive) draft.selected = [];
            refreshChoiceCardsDomForIndex(msgIdx, draft.otherActive ? card.id : '');
            return;
          }
        }
        if (e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.metaKey) {
          e.preventDefault();
          if (curIdx < qs.length - 1) {
            card.activeIdx = curIdx + 1;
            refreshChoiceCardsDomForIndex(msgIdx);
          } else if (hasAnyChoiceCardSelection(card)) {
            finalizeChoiceCard(card, msgIdx, false);
          }
        }
      }
    }
  });

  const elHeroQuickRow = document.getElementById('heroQuickRow');
  if (elHeroQuickRow) {
    elHeroQuickRow.addEventListener('click', (e) => {
      const chip = e.target.closest('.hero-chip');
      if (!chip) return;
      const kind = chip.dataset.quick || '';
      const en = state.lang === 'en';
      if (kind === 'screen') {
        if (!state.screenShare) {
          state.screenShare = true;
          syncModeToggleVisuals();
          updateInputPlaceholder();
          updateSendReady();
        }
        submitPrompt(en
          ? 'Look at my current screen and summarize the key points or next step.'
          : '结合我当前的屏幕画面，简明说明重点内容或下一步建议。', false);
      } else if (kind === 'debug') {
        elInput.value = en ? 'Help me debug this error: ' : '帮我排查并修复这个问题：';
        autoResizeInput();
        elInput.focus();
      } else if (kind === 'translate') {
        elInput.value = en ? 'Translate this cleanly: ' : '请将下面内容自然准确地翻译：';
        autoResizeInput();
        elInput.focus();
      }
    });
  }

  elChat.addEventListener('input', (e) => {
    const inp = e.target.closest('.qa-choice-other-input');
    if (!inp) return;
    const cardId = inp.dataset.cardId || '';
    const hintIdx = parseInt(inp.dataset.msgIdx, 10);
    const ref = findChoiceCardRef(cardId, isNaN(hintIdx) ? -1 : hintIdx);
    if (!ref || ref.card.status !== 'pending') return;
    const { card } = ref;
    const curIdx = Math.max(0, Math.min((card.questions || []).length - 1, Number(card.activeIdx || 0)));
    const draft = card.drafts && card.drafts[curIdx];
    if (!draft) return;
    draft.custom = inp.value;
    draft.otherActive = true;
    const cardEl = inp.closest('.qa-choice-card');
    if (cardEl) {
      const submitBtn = cardEl.querySelector('.qa-choice-btn.primary[data-choice-action="submit"]');
      if (submitBtn) submitBtn.disabled = !hasAnyChoiceCardSelection(card);
    }
  });

  elChat.addEventListener('click', (e) => {
    const choiceEl = e.target.closest('[data-choice-action]');
    if (choiceEl) {
      const action = choiceEl.dataset.choiceAction;
      const cardId = choiceEl.dataset.cardId || '';
      const hintIdx = parseInt(choiceEl.dataset.msgIdx, 10);
      const ref = findChoiceCardRef(cardId, isNaN(hintIdx) ? -1 : hintIdx);
      if (!ref || ref.card.status !== 'pending') return;
      const { card, msgIdx } = ref;
      const qs = card.questions || [];
      const curIdx = Math.max(0, Math.min(qs.length - 1, Number(card.activeIdx || 0)));
      const curQ = qs[curIdx];
      const draft = card.drafts && card.drafts[curIdx];
      if (action === 'toggle-opt' && curQ && draft) {
        const optIdx = parseInt(choiceEl.dataset.optIdx, 10);
        const val = curQ.options[optIdx];
        if (val !== undefined) {
          if (curQ.is_multi_select) {
            const pos = draft.selected.indexOf(val);
            if (pos >= 0) draft.selected.splice(pos, 1);
            else draft.selected.push(val);
          } else {
            draft.selected = [val];
            draft.otherActive = false;
          }
          refreshChoiceCardsDomForIndex(msgIdx);
        }
      } else if (action === 'toggle-other' && curQ && draft) {
        draft.otherActive = !draft.otherActive;
        if (!curQ.is_multi_select && draft.otherActive) {
          draft.selected = [];
        }
        refreshChoiceCardsDomForIndex(msgIdx, draft.otherActive ? card.id : '');
      } else if (action === 'prev') {
        if (curIdx > 0) {
          card.activeIdx = curIdx - 1;
          refreshChoiceCardsDomForIndex(msgIdx);
        }
      } else if (action === 'next') {
        if (curIdx < qs.length - 1) {
          card.activeIdx = curIdx + 1;
          refreshChoiceCardsDomForIndex(msgIdx);
        }
      } else if (action === 'skip') {
        finalizeChoiceCard(card, msgIdx, true);
      } else if (action === 'submit') {
        if (hasAnyChoiceCardSelection(card)) {
          finalizeChoiceCard(card, msgIdx, false);
        }
      }
      return;
    }
    const toolBtn = e.target.closest('.tool-act-btn');
    if (toolBtn) {
      const action = toolBtn.dataset.toolAction;
      const callId = toolBtn.dataset.callId || '';
      if (!callId) return;
      if (action === 'allow' || action === 'deny') {
        const approved = action === 'allow';
        for (let i = state.messages.length - 1; i >= 0; i--) {
          const steps = state.messages[i] && state.messages[i].toolSteps;
          if (!Array.isArray(steps)) continue;
          const st = steps.find((s) => s.call_id === callId);
          if (st && st.status === 'pending') {
            st.status = approved ? 'applying' : 'denied';
            refreshToolStepsDomForIndex(i);
            break;
          }
        }
        if (bridge && bridge.approveToolCall) bridge.approveToolCall(callId, approved);
      } else if (action === 'undo') {
        if (bridge && bridge.undoToolChange) bridge.undoToolChange(callId);
      }
      return;
    }
    const actBtn = e.target.closest('.msg-act-btn');
    if (actBtn) {
      const action = actBtn.dataset.msgAction;
      const msgIdx = parseInt(actBtn.dataset.msgIdx, 10);
      const msg = !isNaN(msgIdx) ? state.messages[msgIdx] : null;
      if (!msg) return;
      const en = state.lang === 'en';
      if (action === 'copy') {
        if (bridge && bridge.copyText) bridge.copyText(msg.text || '');
        actBtn.classList.add('copied');
        const sp = actBtn.querySelector('span');
        if (sp) sp.textContent = en ? 'Copied' : '已复制';
        showToast(en ? 'Answer copied' : '已复制完整回答');
        setTimeout(() => {
          actBtn.classList.remove('copied');
          if (sp) sp.textContent = en ? 'Copy' : '复制全文';
        }, 1300);
      } else if (action === 'retry' && !state.busy) {
        let userIdx = -1;
        let userMsg = null;
        for (let i = msgIdx - 1; i >= 0; i--) {
          if (state.messages[i] && state.messages[i].role === 'user') {
            userIdx = i;
            userMsg = state.messages[i];
            break;
          }
        }
        const userText = userMsg ? (userMsg.text || '') : '';
        if (userIdx >= 0 && userText && usagePanel.validQuery(userText, showToast)) {
          const savedCtx = userMsg.retryCtx || null;
          // 弹出旧提问与不满意的旧回答（及其后续轮次），避免将旧错误/旧回复带入历史并重复堆叠气泡
          state.messages.splice(userIdx);
          if (state.compaction && state.compaction.covered > userIdx) {
            state.compaction = null;
          }
          renderChat(true);
          if (savedCtx) {
            state.selectedText = savedCtx.selectedText || '';
            state.attachedImages = Array.isArray(savedCtx.images)
              ? savedCtx.images.map((im) => ({
                path: im.path || '',
                name: im.name || '',
                data_url: im.data_url || '',
                dim: im.dim || '',
              }))
              : [];
            state.attachedFiles = Array.isArray(savedCtx.files)
              ? savedCtx.files.map((f) => ({
                name: f.name,
                path: f.path,
                truncated: !!f.truncated,
                content: f.content,
              }))
              : [];
          }
          submitPrompt(userText, false);
        }
      }
      return;
    }
    const btn = e.target.closest('.copy-btn');
    if (!btn) return;
    const msgIdx = parseInt(btn.dataset.msgIdx, 10);
    const codeIdx = parseInt(btn.dataset.codeIdx, 10);
    const msgCodes = state.codeBlocksByMsg[msgIdx];
    if (!isNaN(msgIdx) && !isNaN(codeIdx) && msgCodes && msgCodes[codeIdx] !== undefined) {
      if (bridge) bridge.copyText(msgCodes[codeIdx]);
      btn.classList.add('copied');
      btn.querySelector('span').textContent = 'COPIED';
      showToast(state.lang === 'en' ? 'Copied' : '已复制');
      setTimeout(() => {
        btn.classList.remove('copied');
        const sp = btn.querySelector('span');
        if (sp) sp.textContent = 'COPY';
      }, 1300);
    }
  });

  document.addEventListener('mousedown', (e) => {
    // 阻止左键点击任意 button 时抢夺并驻留焦点，彻底消除旧版 Chromium 橙色焦点方框，同时保留输入框光标
    if (e.button !== 0) return;
    const btn = e.target.closest('button');
    if (btn) {
      e.preventDefault();
      if (btn.hasAttribute('data-tip')) {
        btn.classList.add('hide-tip');
        btn.addEventListener('mouseleave', () => btn.classList.remove('hide-tip'), { once: true });
      }
    }
  });

  const elTopbar = document.getElementById('topbar');
  let isWindowDragging = false;
  function finishWindowDrag() {
    if (!isWindowDragging) return;
    isWindowDragging = false;
    elTopbar.classList.remove('dragging');
    document.body.classList.remove('is-dragging');
    if (bridge && bridge.endWindowDrag) bridge.endWindowDrag();
  }
  elTopbar.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    if (e.target.closest('button')) return;
    e.preventDefault();
    isWindowDragging = true;
    elTopbar.classList.add('dragging');
    document.body.classList.add('is-dragging');
    if (bridge) bridge.startWindowDrag();
  });
  window.addEventListener('mouseup', finishWindowDrag);
  window.addEventListener('pointerup', finishWindowDrag);
  window.addEventListener('blur', finishWindowDrag);

  // ---- 右下角非阻塞自由拖拽缩放 ----
  const elResizeGrip = document.getElementById('resizeGrip');
  let isWindowResizing = false;
  function finishWindowResize() {
    if (!isWindowResizing) return;
    isWindowResizing = false;
    document.body.classList.remove('is-resizing');
    if (bridge && bridge.endWindowResize) bridge.endWindowResize();
  }
  if (elResizeGrip) {
    elResizeGrip.addEventListener('mousedown', (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      isWindowResizing = true;
      document.body.classList.add('is-resizing');
      if (bridge && bridge.startWindowResize) bridge.startWindowResize();
    });
  }
  window.addEventListener('mouseup', finishWindowResize);
  window.addEventListener('pointerup', finishWindowResize);
  window.addEventListener('blur', finishWindowResize);

  function closeModelMenu() {
    if (!elModelMenu.classList.contains('open') && elBtnModel.dataset.open !== 'true') return;
    elModelMenu.classList.remove('open');
    elBtnModel.dataset.open = 'false';
  }
  elBtnModel.addEventListener('click', (e) => {
    e.stopPropagation();
    const open = !elModelMenu.classList.contains('open');
    elModelMenu.classList.toggle('open', open);
    if (open && /^codex[:-]/.test(state.currentModel)) planAction('codex_efforts');
    elBtnModel.dataset.open = open ? 'true' : 'false';
  });
  const elBtnOceanDock = document.getElementById('btnOceanDock');
  const elOceanDockIcon = document.getElementById('oceanDockIcon');
  const elOceanPopover = document.getElementById('oceanPopover');
  const elBgSceneDockTabs = document.getElementById('bgSceneDockTabs');
  const elBgOceanControls = document.getElementById('bgOceanControls');
  const elBgSceneCustomControls = document.getElementById('bgSceneCustomControls');
  const elBgSceneSettingList = document.getElementById('bgSceneSettingList');
  const elBtnSharkMinus = document.getElementById('btnSharkMinus');
  const elBtnSharkPlus = document.getElementById('btnSharkPlus');
  const elValSharkCount = document.getElementById('valSharkCount');
  const elBtnFishMinus = document.getElementById('btnFishMinus');
  const elBtnFishPlus = document.getElementById('btnFishPlus');
  const elValFishCount = document.getElementById('valFishCount');
  let oceanSaveTimer = 0;
  let bgSceneSaveTimer = 0;

  function cloneBgParams(raw) {
    const base = {
      matrix: { density: 52, wave: 68 },
      gravity: { count: 64, link: 58 },
      firefly: { count: 48, wind: 62 },
      rain: { density: 52, wind: 10 },
    };
    const src = (raw && typeof raw === 'object') ? raw : {};
    Object.keys(base).forEach((k) => {
      if (src[k] && typeof src[k] === 'object') {
        base[k] = Object.assign({}, base[k], src[k]);
      }
    });
    return base;
  }

  function getAvailableBgScenes() {
    if (ocean && typeof ocean.getAvailableScenes === 'function') {
      return ocean.getAvailableScenes();
    }
    return BG_SCENE_CATALOG;
  }

  function renderBgSceneSelectors() {
    const scenes = getAvailableBgScenes();
    const en = state.lang === 'en';
    const cur = state.appearance.bg_scene || 'ascii';
    if (elBgSceneDockTabs) {
      elBgSceneDockTabs.innerHTML = scenes.map((sc) => {
        const active = sc.id === cur;
        const lbl = en ? sc.labelEn : sc.labelZh;
        return `<button class="bg-scene-tab ${active ? 'active' : ''}" type="button" data-bg-scene="${escapeHtml(sc.id)}"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${sc.icon || ''}</svg><span>${escapeHtml(lbl)}</span></button>`;
      }).join('');
    }
    if (elBgSceneSettingList) {
      elBgSceneSettingList.innerHTML = scenes.map((sc) => {
        const active = sc.id === cur;
        const lbl = en ? sc.labelEn : sc.labelZh;
        return `<button class="settings-bg-chip ${active ? 'active' : ''}" type="button" data-settings-bg-scene="${escapeHtml(sc.id)}"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${sc.icon || ''}</svg><span>${escapeHtml(lbl)}</span></button>`;
      }).join('');
    }
    const activeMeta = scenes.find((s) => s.id === cur) || scenes[0];
    if (activeMeta && elOceanDockIcon && activeMeta.icon) {
      elOceanDockIcon.innerHTML = activeMeta.icon;
    }
    if (elBtnOceanDock && activeMeta) {
      elBtnOceanDock.dataset.tip = en ? `Backdrop: ${activeMeta.labelEn}` : `互动背景：${activeMeta.labelZh}`;
    }
    if (elBgOceanControls && elBgSceneCustomControls) {
      if (cur === 'ascii' || !activeMeta) {
        elBgOceanControls.style.display = '';
        elBgSceneCustomControls.style.display = 'none';
        elBgSceneCustomControls.innerHTML = '';
      } else {
        elBgOceanControls.style.display = 'none';
        elBgSceneCustomControls.style.display = '';
        const paramsObj = (state.appearance.bg_params && state.appearance.bg_params[cur]) || {};
        elBgSceneCustomControls.innerHTML = (activeMeta.controls || []).map((ctrl) => {
          const val = paramsObj[ctrl.key] !== undefined ? paramsObj[ctrl.key] : ctrl.min;
          const lbl = en ? ctrl.labelEn : ctrl.labelZh;
          return `
            <div class="ocean-pop-row ocean-pop-slider-row">
              <div class="ocean-pop-head">
                <span class="ocean-pop-label">${escapeHtml(lbl)}</span>
                <span class="ocean-pop-num" data-bg-param-val="${escapeHtml(ctrl.key)}">${escapeHtml(val)}</span>
              </div>
              <input class="qa-range ocean-mini-range" type="range" data-bg-param-scene="${escapeHtml(cur)}" data-bg-param-key="${escapeHtml(ctrl.key)}" min="${ctrl.min}" max="${ctrl.max}" step="1" value="${val}" />
            </div>`;
        }).join('');
      }
    }
  }

  function persistBackgroundSceneDebounced() {
    if (!bridge || !bridge.setBackgroundScene) return;
    clearTimeout(bgSceneSaveTimer);
    bgSceneSaveTimer = setTimeout(() => {
      bridge.setBackgroundScene(
        state.appearance.bg_scene || 'ascii',
        JSON.stringify(state.appearance.bg_params || {})
      );
    }, 180);
  }

  function syncBackgroundSceneUI(sceneId, bgParams, persist = false) {
    const scenes = getAvailableBgScenes();
    const rawId = String(sceneId || 'ascii').trim().toLowerCase();
    const validId = scenes.some((s) => s.id === rawId) ? rawId : 'ascii';
    const nextParams = cloneBgParams(bgParams || state.appearance.bg_params);
    state.appearance.bg_scene = validId;
    state.appearance.bg_params = nextParams;
    if (state.savedSettings && persist) {
      state.savedSettings.bg_scene = validId;
      state.savedSettings.bg_params = cloneBgParams(nextParams);
    }
    if (ocean && typeof ocean.setSceneParams === 'function') {
      Object.keys(nextParams).forEach((k) => ocean.setSceneParams(k, nextParams[k]));
    }
    if (ocean && typeof ocean.setScene === 'function') {
      ocean.setScene(validId);
    }
    renderBgSceneSelectors();
    if (persist) persistBackgroundSceneDebounced();
  }

  function closeOceanPopover() {
    if (elOceanPopover && !elOceanPopover.classList.contains('open') && (!elBtnOceanDock || elBtnOceanDock.dataset.open !== 'true')) return;
    if (elOceanPopover) elOceanPopover.classList.remove('open');
    if (elBtnOceanDock) elBtnOceanDock.dataset.open = 'false';
  }

  function syncOceanCountsUI(sharks, fish, persist = false) {
    const s = Math.max(0, Math.min(5, parseInt(sharks, 10)));
    const f = Math.max(0, Math.min(80, parseInt(fish, 10)));
    const safeS = isNaN(s) ? 2 : s;
    const safeF = isNaN(f) ? 36 : f;
    state.appearance.shark_count = safeS;
    state.appearance.fish_count = safeF;
    if (state.savedSettings) {
      state.savedSettings.shark_count = safeS;
      state.savedSettings.fish_count = safeF;
    }
    if (elValSharkCount) elValSharkCount.textContent = String(safeS);
    if (elValFishCount) elValFishCount.textContent = String(safeF);
    elBtnFishMinus.disabled = safeF <= 0;
    elBtnFishPlus.disabled = safeF >= 80;
    if (elBtnSharkMinus) elBtnSharkMinus.disabled = safeS <= 0;
    if (elBtnSharkPlus) elBtnSharkPlus.disabled = safeS >= 5;
    if (ocean && typeof ocean.setCounts === 'function') {
      ocean.setCounts(safeS, safeF);
    }
    if (persist && bridge && bridge.setOceanCounts) {
      clearTimeout(oceanSaveTimer);
      oceanSaveTimer = setTimeout(() => {
        bridge.setOceanCounts(state.appearance.shark_count, state.appearance.fish_count);
      }, 220);
    }
  }

  if (elBtnOceanDock) {
    elBtnOceanDock.addEventListener('click', (e) => {
      e.stopPropagation();
      const open = elOceanPopover && !elOceanPopover.classList.contains('open');
      if (open) renderBgSceneSelectors();
      if (elOceanPopover) elOceanPopover.classList.toggle('open', !!open);
      elBtnOceanDock.dataset.open = open ? 'true' : 'false';
    });
  }
  if (elBgSceneDockTabs) {
    elBgSceneDockTabs.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-bg-scene]');
      if (!btn) return;
      syncBackgroundSceneUI(btn.dataset.bgScene, state.appearance.bg_params, true);
    });
  }
  if (elBgSceneCustomControls) {
    elBgSceneCustomControls.addEventListener('input', (e) => {
      const inp = e.target.closest('input[data-bg-param-key]');
      if (!inp) return;
      const sc = inp.dataset.bgParamScene || state.appearance.bg_scene || 'ascii';
      const key = inp.dataset.bgParamKey;
      const val = parseInt(inp.value, 10);
      if (!key || isNaN(val)) return;
      if (!state.appearance.bg_params) state.appearance.bg_params = cloneBgParams();
      if (!state.appearance.bg_params[sc]) state.appearance.bg_params[sc] = {};
      state.appearance.bg_params[sc][key] = val;
      if (state.savedSettings) {
        state.savedSettings.bg_params = cloneBgParams(state.appearance.bg_params);
      }
      const numEl = elBgSceneCustomControls.querySelector(`[data-bg-param-val="${CSS.escape(key)}"]`);
      if (numEl) numEl.textContent = String(val);
      if (ocean && typeof ocean.setSceneParams === 'function') {
        ocean.setSceneParams(sc, { [key]: val });
      }
      persistBackgroundSceneDebounced();
    });
  }
  if (elBgSceneSettingList) {
    elBgSceneSettingList.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-settings-bg-scene]');
      if (!btn) return;
      applyAppearance({ bg_scene: btn.dataset.settingsBgScene });
    });
  }
  if (elBtnSharkMinus) {
    elBtnSharkMinus.addEventListener('click', () => {
      syncOceanCountsUI((state.appearance.shark_count ?? 2) - 1, state.appearance.fish_count ?? 36, true);
    });
  }
  if (elBtnSharkPlus) {
    elBtnSharkPlus.addEventListener('click', () => {
      syncOceanCountsUI((state.appearance.shark_count ?? 2) + 1, state.appearance.fish_count ?? 36, true);
    });
  }
  for (const [button, delta] of [[elBtnFishMinus, -1], [elBtnFishPlus, 1]]) {
    button.addEventListener('click', () => {
      syncOceanCountsUI(state.appearance.shark_count, state.appearance.fish_count + delta, true);
    });
  }

  document.addEventListener('click', (e) => {
    if (!e.target.closest('.composer-wrap')) {
      closeModelMenu();
      closeCmdMenu();
    }
    if (!e.target.closest('#oceanDock')) {
      closeOceanPopover();
    }
  });

  const reasoningChoice = new Map();
  let codexEfforts = {};
  function renderReasoning() {
    const model = state.models.find(m => m.id === state.currentModel);
    const levels = model && (model.efforts || codexEfforts[model.id]);
    const area = elModelMenu.querySelector('.model-menu-foot');
    if (!area) return;
    elModelMenu.querySelector('.reasoning-row')?.remove();
    if (!Array.isArray(levels) || !levels.length) return;
    const en = state.lang === 'en';
    const row = document.createElement('label');
    row.className = 'model-menu-foot reasoning-row';
    row.textContent = en ? 'Reasoning' : '推理强度';
    const select = document.createElement('select');
    select.add(new Option(en ? 'Default' : '跟随默认', ''));
    const names = { low: '快速', medium: '均衡', high: '深度', xhigh: '专家', max: '最大', ultra: '超高', persistent: '持续' };
    for (const level of levels) {
      select.add(new Option(en || !names[level] ? level : names[level] + ' · ' + level, level));
    }
    select.value = reasoningChoice.get(model.id) || '';
    select.addEventListener('change', () => reasoningChoice.set(model.id, select.value));
    row.appendChild(select);
    area.before(row);
  }

  function renderModels() {
    if (!state.models.some(m => m.id === state.currentModel)) state.currentModel = state.models[0]?.id || '';
    syncModeToggleVisuals();
    usagePanel.refresh();
    const en = state.lang === 'en';
    const hasModels = state.models.length > 0;
    elBtnModel.classList.toggle('is-empty', !hasModels);
    const jsonMiniBtn = `<button class="model-json-mini" id="btnOpenConfig" type="button" title="${en ? 'Edit config.json' : '编辑 config.json'}" aria-label="${en ? 'Edit config.json' : '编辑 config.json'}"><svg width="11.5" height="11.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg></button>`;

    if (!hasModels) {
      elModelMenu.innerHTML =
        `<div class="model-menu-scroll"><div class="model-hover-pill" aria-hidden="true"></div>` +
        `<div class="model-config-btn" id="btnScanFromMenu"><span>${en ? 'Scan local models…' : '扫描本机模型…'}</span><span>→</span></div></div>` +
        `<div class="model-divider"></div>` +
        `<div class="model-menu-foot"><div class="model-config-btn" id="btnManageModels"><span>${en ? 'Add or manage models…' : '添加 / 管理模型…'}</span><span>→</span></div>${jsonMiniBtn}</div>`;
      const lbl = document.getElementById('modelLabel');
      if (lbl) lbl.textContent = en ? 'No Model' : '未配置模型';
      elBtnModel.dataset.tip = en ? 'Configure or scan models' : '未连接模型，点击配置或扫描';
      return;
    }

    // 按服务商极简分组（超过 1 个服务商时展示克制分组标题）
    const groups = [];
    const groupMap = {};
    for (let i = 0; i < state.models.length; i++) {
      const m = state.models[i];
      const gKey = m.provider_label || m.provider || (en ? 'Models' : '模型');
      if (!groupMap[gKey]) {
        groupMap[gKey] = [];
        groups.push({ name: gKey, items: groupMap[gKey] });
      }
      groupMap[gKey].push(m);
    }
    const showGroupHead = groups.length > 1;
    let rowIdx = 0;
    const rowsHtml = groups.map((g) => {
      const headHtml = showGroupHead ? `<div class="model-group-head">${escapeHtml(g.name)}</div>` : '';
      const itemsHtml = g.items.map((m) => {
        const short = getModelShort(m);
        const isCur = m.id === state.currentModel;
        const idx = rowIdx++;
        const tag = !showGroupHead && m.provider_label ? `<span class="model-tag">${escapeHtml(m.provider_label)}</span>` : '';
        return `
          <div class="model-item ${isCur ? 'active' : ''}" data-id="${escapeHtml(m.id)}" style="--i:${idx}">
            <span class="model-badge">${escapeHtml(short)}</span>
            <span class="model-name">${escapeHtml(m.label)}</span>
            ${tag}
            <svg class="model-check" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M5 13l4 4L19 7"/>
            </svg>
          </div>`;
      }).join('');
      return headHtml + itemsHtml;
    }).join('');

    elModelMenu.innerHTML =
      `<div class="model-menu-scroll"><div class="model-hover-pill" aria-hidden="true"></div>${rowsHtml}</div>` +
      `<div class="model-divider"></div>` +
      `<div class="model-menu-foot"><div class="model-config-btn" id="btnManageModels"><span>${en ? 'Manage models…' : '管理与添加模型…'}</span><span>→</span></div>${jsonMiniBtn}</div>`;

    const cur = state.models.find((m) => m.id === state.currentModel) || state.models[0];
    if (cur) {
      const lbl = document.getElementById('modelLabel');
      if (lbl) lbl.textContent = cur.label;
      elBtnModel.dataset.tip = `${cur.label}${cur.provider_label ? ' · ' + cur.provider_label : ''}`;
    }
    renderReasoning();
    if (typeof renderConfiguredModels === 'function') renderConfiguredModels();
    updateContextGauge();
  }
  elModelMenu.addEventListener('mousemove', (e) => {
    const item = e.target.closest('.model-item');
    const pill = elModelMenu.querySelector('.model-hover-pill');
    if (!item || !pill) return;
    pill.style.opacity = '1';
    pill.style.height = item.offsetHeight + 'px';
    pill.style.transform = `translateY(${item.offsetTop}px)`;
  });
  elModelMenu.addEventListener('mouseleave', () => {
    const pill = elModelMenu.querySelector('.model-hover-pill');
    if (pill) pill.style.opacity = '0';
  });
  elModelMenu.addEventListener('click', (e) => {
    if (e.target.closest('#btnScanFromMenu')) {
      closeModelMenu();
      openModelScanGuide();
      return;
    }
    if (e.target.closest('#btnManageModels')) {
      closeModelMenu();
      openSettings('models');
      return;
    }
    if (e.target.closest('#btnOpenConfig')) {
      closeModelMenu();
      if (bridge && bridge.openConfig) bridge.openConfig();
      return;
    }
    const item = e.target.closest('.model-item');
    if (!item) return;
    const nextId = item.dataset.id;
    const changed = nextId !== state.currentModel;
    state.currentModel = nextId;
    syncModeToggleVisuals();
    usagePanel.close();
    state.selectedModelMeta = { id: state.currentModel, label: '', source_type: 'configured' };
    if (state.savedSettings) state.savedSettings.currentModel = state.currentModel;
    closeModelMenu();
    if (changed) {
      elBtnModel.classList.add('is-switching');
      setTimeout(() => {
        renderModels();
        elBtnModel.classList.remove('is-switching');
      }, 95);
    } else {
      renderModels();
    }
    if (bridge && bridge.setDefaultModel) {
      bridge.setDefaultModel(state.currentModel);
    }
  });

  const themeBtn = document.getElementById('btnTheme');
  const themeIcon = document.getElementById('themeIcon');
  function applyTheme(t) {
    const mode = t === 'light' ? 'light' : 'dark';
    document.documentElement.dataset.theme = mode;
    if (mode === 'dark') {
      themeIcon.innerHTML = '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>';
    } else {
      themeIcon.innerHTML = '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>';
    }
    ocean.setTheme(mode);
    if (typeof applyAppearance === 'function') applyAppearance(state.appearance);
  }
  // 连点期间按钮仍即时响应，只将最终选择同步给窗口、托盘和配置文件。
  let themeTimer = 0;
  let pendingTheme = null;
  function commitTheme() {
    clearTimeout(themeTimer);
    const next = pendingTheme;
    pendingTheme = null;
    if (!next || next === document.documentElement.dataset.theme) return;
    elShell.classList.add('theme-switchable');
    applyTheme(next);
    if (bridge && bridge.setTheme) bridge.setTheme(next);
  }
  themeBtn.addEventListener('click', () => {
    const current = pendingTheme || document.documentElement.dataset.theme;
    pendingTheme = current === 'dark' ? 'light' : 'dark';
    clearTimeout(themeTimer);
    themeTimer = setTimeout(commitTheme, 260);
  });

  const elBtnPin = document.getElementById('btnPin');
  function applyPinnedVisual(pinned) {
    state.pinned = !!pinned;
    if (elBtnPin) elBtnPin.dataset.active = state.pinned ? 'true' : 'false';
  }
  elBtnPin.addEventListener('click', () => {
    applyPinnedVisual(!state.pinned);
    if (bridge) bridge.togglePin(state.pinned);
    showToast(state.pinned
      ? (state.lang === 'en' ? 'Pinned on top' : '已置顶')
      : (state.lang === 'en' ? 'Unpinned' : '取消置顶'));
  });
  document.getElementById('btnClose').addEventListener('click', () => bridge && bridge.closePopup());
  const elBtnCapture = document.getElementById('btnCapture');
  if (elBtnCapture) elBtnCapture.addEventListener('click', () => bridge && bridge.recapture());
  function closeComposerTools(restoreFocus = false) {
    if (elComposerToolsPanel.hidden) return;
    elComposerToolsPanel.hidden = true;
    elBtnComposerTools.setAttribute('aria-expanded', 'false');
    if (restoreFocus) elBtnComposerTools.focus();
  }
  elBtnComposerTools.addEventListener('click', () => {
    if (!elComposerToolsPanel.hidden) {
      closeComposerTools();
      return;
    }
    closeModelMenu();
    closeCmdMenu();
    elComposerToolsPanel.hidden = false;
    elBtnComposerTools.setAttribute('aria-expanded', 'true');
    elBtnAttachFile.focus();
  });
  elComposerTools.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !elComposerToolsPanel.hidden) {
      event.preventDefault();
      event.stopPropagation();
      closeComposerTools(true);
    }
  });
  elComposerTools.addEventListener('focusout', (event) => {
    if (event.relatedTarget && !elComposerTools.contains(event.relatedTarget)) closeComposerTools();
  });
  document.addEventListener('pointerdown', (event) => {
    if (!elComposerTools.contains(event.target)) closeComposerTools();
  });
  elBtnAttachFile.addEventListener('click', () => {
    closeComposerTools(true);
    if (bridge && bridge.pickLocalFiles) bridge.pickLocalFiles();
  });
  function syncModeToggleVisuals() {
    const en = state.lang === 'en';
    if (elBtnScreenShare) {
      elBtnScreenShare.dataset.active = state.screenShare ? 'true' : 'false';
      elBtnScreenShare.setAttribute('aria-pressed', String(!!state.screenShare));
      elBtnScreenShare.dataset.tip = state.screenShare
        ? (en ? 'Live screen sharing ON (click to stop)' : '共享屏幕已开启（点击关闭）')
        : (en ? 'Share Screen: auto-capture live screen when asking' : '共享屏幕：开启后提问自动带入当前屏幕');
    }
    if (elLiveSharePill) {
      elLiveSharePill.classList.toggle('visible', !!state.screenShare);
    }
    if (elLiveShareText) {
      elLiveShareText.textContent = en
        ? 'Sharing live screen · current view attaches when you ask'
        : '正在共享屏幕 · 提问将自动带入当前画面';
    }
    usagePanel.syncSearch(elBtnWebSearch, elWebSearchPill, elWebSearchText);
    if (elBtnAgentMode) {
      elBtnAgentMode.dataset.active = state.agentMode ? 'true' : 'false';
      elBtnAgentMode.dataset.tip = state.agentMode
        ? (en ? 'Agent Mode ON (click to return to Chat)' : 'Agent 模式已开启（点击切回轻量问答）')
        : (en ? 'Agent Mode: read & safely edit workspace files with diff approval' : 'Agent 模式：开启后可读写授权工作区文件（写前 Diff 确认）');
    }
    if (elAgentWsBar) {
      elAgentWsBar.classList.toggle('visible', !!state.agentMode);
      elAgentWsBar.classList.toggle('needs-dir', !!state.agentMode && !state.workspaceDir);
    }
    const workspacePopupRole = state.workspaceDir ? 'menu' : 'dialog';
    if (elBtnPickWorkspace) {
      elBtnPickWorkspace.dataset.tip = en ? 'Change authorized workspace folder' : '切换授权工作区目录';
      elBtnPickWorkspace.setAttribute('aria-haspopup', workspacePopupRole);
    }
    if (elBtnChangeWorkspace) {
      elBtnChangeWorkspace.setAttribute('aria-haspopup', workspacePopupRole);
      elBtnChangeWorkspace.textContent = state.workspaceDir
        ? (en ? 'Change' : '切换')
        : (en ? 'Select' : '选择');
    }
    if (elAgentWsLabel && elAgentWsPath) {
      if (state.workspaceDir) {
        const clean = state.workspaceDir.replace(/[\\/]+$/, '');
        const folderName = clean.split(/[\\/]/).pop() || clean;
        elAgentWsLabel.textContent = folderName;
        elAgentWsPath.textContent = clean;
        elAgentWsPath.title = clean;
      } else {
        elAgentWsLabel.textContent = en ? 'Select workspace folder…' : '选择授权工作区目录…';
        elAgentWsPath.textContent = '';
        elAgentWsPath.title = '';
      }
    }
  }
  function setAgentMode(enabled, persist = true, autoPickIfEmpty = false) {
    state.agentMode = !!enabled;
    syncModeToggleVisuals();
    updateInputPlaceholder();
    if (persist && bridge && bridge.setAgentMode) {
      bridge.setAgentMode(state.agentMode);
    }
    if (state.agentMode && autoPickIfEmpty && !state.workspaceDir && bridge && bridge.pickWorkspaceDir) {
      bridge.pickWorkspaceDir();
    }
  }
  if (elBtnAgentMode) {
    elBtnAgentMode.addEventListener('click', () => {
      const next = !state.agentMode;
      setAgentMode(next, true, next);
      showToast(next
        ? (state.lang === 'en' ? 'Agent Mode enabled' : '已切换至 Agent 模式')
        : (state.lang === 'en' ? 'Back to Chat Mode' : '已切回普通问答模式'));
    });
  }
  function openWorkspaceMenu(event) {
    if (!bridge || !bridge.showWorkspaceMenu) return;
    const anchor = event.currentTarget.getBoundingClientRect();
    bridge.showWorkspaceMenu(Math.round(anchor.left), Math.round(anchor.bottom) + 4);
  }
  if (elBtnPickWorkspace) elBtnPickWorkspace.addEventListener('click', openWorkspaceMenu);
  if (elBtnChangeWorkspace) elBtnChangeWorkspace.addEventListener('click', openWorkspaceMenu);
  if (elBtnAgentOff) {
    elBtnAgentOff.addEventListener('click', () => {
      setAgentMode(false, true, false);
      showToast(state.lang === 'en' ? 'Back to Chat Mode' : '已切回普通问答模式');
    });
  }
    if (elBtnScreenShare) {
      elBtnScreenShare.addEventListener('click', () => {
        state.screenShare = !state.screenShare;
        syncModeToggleVisuals();
        closeComposerTools(true);
        updateInputPlaceholder();
        updateSendReady();
        showToast(state.screenShare
          ? (state.lang === 'en' ? 'Live screen sharing enabled' : '已开启共享屏幕：提问将自动看当前屏幕')
          : (state.lang === 'en' ? 'Screen sharing stopped' : '已关闭共享屏幕'));
      });
    }
    if (elBtnLiveShareOff) {
      elBtnLiveShareOff.addEventListener('click', () => {
        state.screenShare = false;
        syncModeToggleVisuals();
        elBtnComposerTools.focus();
        updateInputPlaceholder();
        updateSendReady();
        showToast(state.lang === 'en' ? 'Screen sharing stopped' : '已关闭共享屏幕');
      });
    }
  if (elBtnWebSearch) {
    elBtnWebSearch.addEventListener('click', () => {
      state.webSearch = !state.webSearch;
      syncModeToggleVisuals();
      closeComposerTools(true);
      showToast(state.webSearch
        ? (state.lang === 'en' ? 'Web Search enabled' : '已开启联网搜索')
        : (state.lang === 'en' ? 'Web Search disabled' : '已关闭联网搜索'));
    });
  }
  elBtnWebSearchOff.addEventListener('click', () => {
    elBtnWebSearch.click();
    elBtnComposerTools.focus();
  });
  syncModeToggleVisuals();
  document.getElementById('btnClearCtx').addEventListener('click', () => {
    state.selectedText = '';
    renderContext(true);
  });
  document.addEventListener('paste', (e) => {
    if (elSettingsBackdrop.classList.contains('open')) return;
    const cd = e.clipboardData;
    if (!cd || !cd.items) return;
    for (let i = 0; i < cd.items.length; i++) {
      const it = cd.items[i];
      if (it && it.type && it.type.indexOf('image/') === 0) {
        e.preventDefault();
        if (bridge && bridge.pasteClipboardImage) bridge.pasteClipboardImage();
        return;
      }
    }
  });
  document.getElementById('btnNewChat').addEventListener('click', () => startNewChat());
  document.getElementById('btnHandoff').addEventListener('click', () => {
    if (bridge) {
      bridge.handoff(JSON.stringify({
        model: state.currentModel,
        selected_text: state.selectedText,
        image_path: (state.attachedImages[0] && state.attachedImages[0].path) || '',
        image_paths: state.attachedImages.map((img) => img.path),
        source: state.source,
        messages: getUncompactedMessages().filter((m) => !m.isError),
        compaction_summary: state.compaction ? state.compaction.summary : '',
        draft: elInput.value.trim(),
      }));
    }
  });

  const elSettingsBackdrop = document.getElementById('settingsBackdrop');
  const elSettingsScroll = document.querySelector('.settings-scroll');
  const elSettingsUpdateDot = document.getElementById('settingsUpdateDot');
  const elBtnQaIdentity = document.getElementById('btnQaIdentity');
  const elPersonaPills = document.getElementById('personaPills');
  const elBtnResetPersona = document.getElementById('btnResetPersona');
  const elInpSysPrompt = document.getElementById('inpSysPrompt');
  const elUpdateCard = document.getElementById('updateCard');
  const elValAppVersion = document.getElementById('valAppVersion');
  const elValUpdateStatus = document.getElementById('valUpdateStatus');
  const elBtnCheckUpdate = document.getElementById('btnCheckUpdate');
  const elUpdateCheckBtnText = document.getElementById('updateCheckBtnText');
  const elUpdateDetailBox = document.getElementById('updateDetailBox');
  const elUpdateNotes = document.getElementById('updateNotes');
  const elUpdateProgressWrap = document.getElementById('updateProgressWrap');
  const elUpdateProgressFill = document.getElementById('updateProgressFill');
  const elUpdateProgressText = document.getElementById('updateProgressText');
  const elUpdateErrorMsg = document.getElementById('updateErrorMsg');
  const elBtnOpenRelease = document.getElementById('btnOpenRelease');
  const elBtnInstallUpdate = document.getElementById('btnInstallUpdate');
  const elInpHistoryTurns = document.getElementById('inpHistoryTurns');
  const elBtnMemoryEnabled = document.getElementById('btnMemoryEnabled');
  const elInpMaxTokens = document.getElementById('inpMaxTokens');
  const elInpScreenshotDir = document.getElementById('inpScreenshotDir');
  const elInpRetentionDays = document.getElementById('inpRetentionDays');
  const elBtnRecRegion = document.getElementById('btnRecRegion');
  const elBtnRecSmart = document.getElementById('btnRecSmart');
  const elBtnInstant = document.getElementById('btnInstant');
  const hotkeys = {
    hotkey_smart: [elBtnRecSmart, 'hotkeySmart', 'Alt+Q'],
    hotkey_region: [elBtnRecRegion, 'hotkeyRegion', 'Alt+Shift+Q'],
    hotkey_toggle: [document.getElementById('btnRecToggle'), 'hotkeyToggle', 'Ctrl+Alt+Q'],
  };
  const videoSettings = document.getElementById('videoSettings');
  const videoNumbers = ['video_seconds', 'video_opacity'].map(id => document.getElementById(id));
  const videoKeys = {
    video_toggle: [document.getElementById('btnRecVideoToggle'), 'videoToggle', 'F8'],
    video_back: [document.getElementById('btnRecVideoBack'), 'videoBack', 'F7'],
    video_forward: [document.getElementById('btnRecVideoForward'), 'videoForward', 'F9'],
    video_next: [document.getElementById('btnRecVideoNext'), 'videoNext', 'F10'],
    video_pass: [document.getElementById('btnRecVideoPass'), 'videoPass', 'Alt+X'],
  };
  Object.assign(hotkeys, videoKeys);
  function videoValues() {
    if (videoSettings.hidden) return {};
    const values = { video_enabled: true };
    for (const [role, [, key]] of Object.entries(videoKeys)) values[role] = state[key];
    for (const input of videoNumbers) values[input.id] = input.valueAsNumber;
    return values;
  }
  function setInstant(enabled) {
    elBtnInstant.dataset.checked = String(enabled);
    elBtnInstant.setAttribute('aria-checked', String(enabled));
  }
  elBtnInstant.addEventListener('click', () => setInstant(elBtnInstant.dataset.checked !== 'true'));
  const elHotkeyErrorMsg = document.getElementById('hotkeyErrorMsg');
  const elFormErrorMsg = document.getElementById('formErrorMsg');
  const elLangSeg = document.getElementById('langSeg');
  const elBtnAutoStart = document.getElementById('btnAutoStart');
  const elNetLabelText = document.getElementById('netLabelText');
  const elRiskThumb = document.getElementById('riskThumb');
  const elRiskScoreText = document.getElementById('riskScoreText');
  const elBtnSettings = document.getElementById('btnSettings');
  const elBtnCheckNet = document.getElementById('btnCheckNet');
  const elBtnScanModels = document.getElementById('btnScanModels');
  const elScanBtnText = document.getElementById('scanBtnText');
  const elScanResultBox = document.getElementById('scanResultBox');
  const elConfiguredModelsList = document.getElementById('configuredModelsList');
  const elKeyringWarnBanner = document.getElementById('keyringWarnBanner');
  const elValConfigPath = document.getElementById('valConfigPath');
  const elBtnOpenConfigDir = document.getElementById('btnOpenConfigDir');
  const elInpOpacity = document.getElementById('inpOpacity');
  const elValOpacity = document.getElementById('valOpacity');
  const elInpFontSize = document.getElementById('inpFontSize');
  const elValFontSize = document.getElementById('valFontSize');
  const elValAccentHex = document.getElementById('valAccentHex');
  const elAccentSwatches = document.getElementById('accentSwatches');
  const elAccentCustomWrap = document.getElementById('accentCustomWrap');
  const elColorPickerPanel = document.getElementById('colorPickerPanel');
  const elCpSvBoard = document.getElementById('cpSvBoard');
  const elCpSvThumb = document.getElementById('cpSvThumb');
  const elCpHueBar = document.getElementById('cpHueBar');
  const elCpHueThumb = document.getElementById('cpHueThumb');
  const elCpPreviewChip = document.getElementById('cpPreviewChip');
  const elCpHexInput = document.getElementById('cpHexInput');
  const elCpExtSwatches = document.getElementById('cpExtSwatches');
  const elContrastSeg = document.getElementById('contrastSeg');
  const elDensitySeg = document.getElementById('densitySeg');
  const elBtnOceanBg = document.getElementById('btnOceanBg');
  const elInpGreetings = document.getElementById('inpGreetings');
  const elBtnResetAppearance = document.getElementById('btnResetAppearance');
  const elBtnSaveSettings = document.getElementById('btnSaveSettings');
  const elSaveBtnText = document.getElementById('saveBtnText');
  const elSettingsNavPill = document.getElementById('settingsNavPill');
  let scanStartedAt = 0;

  const DEFAULT_APPEARANCE = {
    opacity: 92,
    font_size: 13,
    accent_color: '#38BDF8',
    text_contrast: 'standard',
    ocean_bg: true,
    bg_scene: 'ascii',
    bg_params: {
      matrix: { density: 52, wave: 68 },
      gravity: { count: 64, link: 58 },
      firefly: { count: 48, wind: 62 },
      rain: { density: 52, wind: 10 },
    },
    density: 'comfortable',
    shark_count: 2,
    fish_count: 36,
    greetings: [],
  };

  function parseHexRgb(hex) {
    const m = /^#([0-9a-f]{6})$/i.exec(String(hex || '').trim());
    if (!m) return { r: 56, g: 189, b: 248, hex: '#38BDF8' };
    const n = parseInt(m[1], 16);
    return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255, hex: '#' + m[1].toUpperCase() };
  }

  function rgbToHsv(r, g, b) {
    const rn = r / 255;
    const gn = g / 255;
    const bn = b / 255;
    const max = Math.max(rn, gn, bn);
    const min = Math.min(rn, gn, bn);
    const d = max - min;
    let h = 0;
    if (d > 1e-6) {
      if (max === rn) h = 60 * (((gn - bn) / d) % 6);
      else if (max === gn) h = 60 * ((bn - rn) / d + 2);
      else h = 60 * ((rn - gn) / d + 4);
      if (h < 0) h += 360;
    }
    const s = max === 0 ? 0 : d / max;
    return { h, s, v: max };
  }

  function hsvToHex(h, s, v) {
    const hh = ((h % 360) + 360) % 360;
    const ss = Math.max(0, Math.min(1, s));
    const vv = Math.max(0, Math.min(1, v));
    const c = vv * ss;
    const x = c * (1 - Math.abs(((hh / 60) % 2) - 1));
    const m = vv - c;
    let r = 0, g = 0, b = 0;
    if (hh < 60) { r = c; g = x; }
    else if (hh < 120) { r = x; g = c; }
    else if (hh < 180) { g = c; b = x; }
    else if (hh < 240) { g = x; b = c; }
    else if (hh < 300) { r = x; b = c; }
    else { r = c; b = x; }
    const to2 = (u) => {
      const s2 = Math.round((u + m) * 255).toString(16).toUpperCase();
      return s2.length < 2 ? '0' + s2 : s2;
    };
    return '#' + to2(r) + to2(g) + to2(b);
  }

  const cpState = { h: 199, s: 0.77, v: 0.97 };

  function renderColorPickerUI(hex, syncHsvFromHex = true) {
    const rgb = parseHexRgb(hex);
    if (syncHsvFromHex) {
      const curHex = hsvToHex(cpState.h, cpState.s, cpState.v);
      if (curHex !== rgb.hex) {
        const hsv = rgbToHsv(rgb.r, rgb.g, rgb.b);
        if (hsv.s > 0.005) cpState.h = hsv.h;
        cpState.s = hsv.s;
        cpState.v = hsv.v;
      }
    }
    const hueCss = `hsl(${Math.round(cpState.h)}, 100%, 50%)`;
    if (elCpSvBoard) elCpSvBoard.style.backgroundColor = hueCss;
    if (elCpSvThumb) {
      elCpSvThumb.style.left = `${(cpState.s * 100).toFixed(2)}%`;
      elCpSvThumb.style.top = `${((1 - cpState.v) * 100).toFixed(2)}%`;
      elCpSvThumb.style.background = rgb.hex;
    }
    if (elCpHueThumb) {
      elCpHueThumb.style.left = `${((cpState.h / 360) * 100).toFixed(2)}%`;
      elCpHueThumb.style.background = hueCss;
    }
    if (elCpPreviewChip) elCpPreviewChip.style.background = rgb.hex;
    if (elCpHexInput && document.activeElement !== elCpHexInput) {
      elCpHexInput.value = rgb.hex;
      elCpHexInput.classList.remove('invalid');
    }
    if (elCpExtSwatches) {
      elCpExtSwatches.querySelectorAll('.cp-ext-dot').forEach((btn) => {
        btn.classList.toggle('active', (btn.dataset.color || '').toUpperCase() === rgb.hex);
      });
    }
  }

  function setColorPickerOpen(open) {
    const flag = !!open;
    if (elColorPickerPanel) elColorPickerPanel.classList.toggle('open', flag);
    if (elAccentCustomWrap) elAccentCustomWrap.setAttribute('aria-expanded', flag ? 'true' : 'false');
    if (flag) renderColorPickerUI(state.appearance.accent_color, true);
  }

  function srgbChannelToLinear(c) {
    const v = c / 255;
    return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
  }

  function relativeLuminance(r, g, b) {
    return (
      0.2126 * srgbChannelToLinear(r)
      + 0.7152 * srgbChannelToLinear(g)
      + 0.0722 * srgbChannelToLinear(b)
    );
  }

  function adjustAccentForTheme(rgb, isLight) {
    let r = rgb.r;
    let g = rgb.g;
    let b = rgb.b;
    if (isLight) {
      // 浅色底基于 WCAG 相对亮度自适应压深，保证 6 个预设与任意自定义色均有 >= 5.2:1 对比度
      let guard = 0;
      while (relativeLuminance(r, g, b) > 0.145 && guard < 18) {
        r = Math.round(r * 0.86);
        g = Math.round(g * 0.86);
        b = Math.round(b * 0.86);
        guard++;
      }
    } else {
      let guard = 0;
      while (relativeLuminance(r, g, b) < 0.36 && guard < 18) {
        r = Math.round(r + (255 - r) * 0.22);
        g = Math.round(g + (255 - g) * 0.22);
        b = Math.round(b + (255 - b) * 0.22);
        guard++;
      }
    }
    return { r, g, b, css: `rgb(${r}, ${g}, ${b})` };
  }

  function syncChoiceSegPill(seg) {
    if (!seg) return;
    const pill = seg.querySelector('.choice-pill');
    const active = seg.querySelector('.choice-btn.active');
    if (!pill || !active || active.offsetWidth <= 0) return;
    pill.style.width = `${active.offsetWidth}px`;
    pill.style.transform = `translateX(${active.offsetLeft}px)`;
    pill.style.opacity = '1';
  }

  function syncAllChoicePills() {
    syncChoiceSegPill(elContrastSeg);
    syncChoiceSegPill(elDensitySeg);
  }

  function applyAppearance(cfg) {
    const src = Object.assign({}, DEFAULT_APPEARANCE, state.appearance, cfg || {});
    const opacity = Math.max(55, Math.min(98, parseInt(src.opacity, 10) || 92));
    const fontSize = Math.max(12, Math.min(18, parseInt(src.font_size, 10) || 13));
    const rgb = parseHexRgb(src.accent_color);
    const contrast = (src.text_contrast === 'soft' || src.text_contrast === 'high') ? src.text_contrast : 'standard';
    const density = src.density === 'compact' ? 'compact' : 'comfortable';
    const oceanBg = src.ocean_bg !== false;
    const bgScene = String(src.bg_scene || 'ascii').trim().toLowerCase();
    const bgParams = cloneBgParams(src.bg_params);
    const sharkCount = Math.max(0, Math.min(5, Number.isFinite(Number(src.shark_count)) ? parseInt(src.shark_count, 10) : 2));
    const fishCount = Math.max(0, Math.min(80, Number.isFinite(Number(src.fish_count)) ? parseInt(src.fish_count, 10) : 36));
    const greetings = Array.isArray(src.greetings)
      ? src.greetings.map((g) => String(g || '').trim()).filter(Boolean).slice(0, 24)
      : [];

    state.appearance = {
      opacity,
      font_size: fontSize,
      accent_color: rgb.hex,
      text_contrast: contrast,
      ocean_bg: oceanBg,
      bg_scene: bgScene,
      bg_params: bgParams,
      density,
      shark_count: sharkCount,
      fish_count: fishCount,
      greetings,
    };
    if (elInpGreetings) {
      elInpGreetings.value = greetings.join('\n');
    }
    syncOceanCountsUI(sharkCount, fishCount, false);
    syncBackgroundSceneUI(bgScene, bgParams, false);

    const root = document.documentElement;
    const isLight = root.dataset.theme === 'light';
    const isNativeFrame = root.classList.contains('native-frame');
    if (isNativeFrame) {
      root.style.setProperty('--shell-alpha', '1');
      root.style.setProperty('--shell-alpha-deep', '1');
      if (bridge && bridge.setWindowOpacity) bridge.setWindowOpacity(opacity);
    } else {
      const alpha = (opacity / 100).toFixed(2);
      const alphaDeep = Math.min(0.99, opacity / 100 + 0.03).toFixed(2);
      root.style.setProperty('--shell-alpha', alpha);
      root.style.setProperty('--shell-alpha-deep', alphaDeep);
    }
    root.style.setProperty('--chat-font-size', `${fontSize}px`);
    root.style.setProperty('--chat-line-height', density === 'compact' ? '1.52' : '1.72');
    const fg = adjustAccentForTheme(rgb, isLight);
    const tint = isLight ? fg : rgb;
    root.style.setProperty('--accent-color', rgb.hex);
    root.style.setProperty('--inline-fg', fg.css);
    root.style.setProperty('--inline-bg', `rgba(${tint.r}, ${tint.g}, ${tint.b}, ${isLight ? 0.10 : 0.12})`);
    root.style.setProperty('--inline-border', `rgba(${tint.r}, ${tint.g}, ${tint.b}, ${isLight ? 0.30 : 0.28})`);

    root.dataset.contrast = contrast;
    root.dataset.ocean = oceanBg ? 'on' : 'off';
    if (ocean && typeof ocean.setEnabled === 'function') {
      ocean.setEnabled(oceanBg);
    }

    if (elInpOpacity) elInpOpacity.value = String(opacity);
    if (elValOpacity) elValOpacity.textContent = `${opacity}%`;
    if (elInpFontSize) elInpFontSize.value = String(fontSize);
    if (elValFontSize) elValFontSize.textContent = `${fontSize}px`;
    if (elValAccentHex) elValAccentHex.textContent = rgb.hex;
    renderColorPickerUI(rgb.hex, true);
    if (elAccentSwatches) {
      let matchedPreset = false;
      elAccentSwatches.querySelectorAll('.accent-swatch').forEach((btn) => {
        const hit = (btn.dataset.color || '').toUpperCase() === rgb.hex;
        btn.classList.toggle('active', hit);
        if (hit) matchedPreset = true;
      });
      if (elAccentCustomWrap) elAccentCustomWrap.classList.toggle('active', !matchedPreset);
    }
    if (elContrastSeg) {
      elContrastSeg.dataset.val = contrast;
      elContrastSeg.querySelectorAll('.choice-btn').forEach((b) => {
        b.classList.toggle('active', b.dataset.val === contrast);
      });
    }
    if (elDensitySeg) {
      elDensitySeg.dataset.val = density;
      elDensitySeg.querySelectorAll('.choice-btn').forEach((b) => {
        b.classList.toggle('active', b.dataset.val === density);
      });
    }
    requestAnimationFrame(syncAllChoicePills);
    if (elBtnOceanBg) {
      elBtnOceanBg.dataset.checked = oceanBg ? 'true' : 'false';
      elBtnOceanBg.setAttribute('aria-checked', oceanBg ? 'true' : 'false');
    }
  }

  let deleteConfirmTimer = null;
  let pendingDeleteModelId = '';

  const planActions = document.getElementById('planActions');
  let plan = { connected: false, busy: '' };
  function planAction(action) {
    if (!bridge || !bridge.chatGPTPlan) return;
    if (['login', 'new', 'logout', 'refresh'].includes(action)) {
      plan.busy = action === 'new' ? 'login' : action;
      plan.error = '';
      renderPlan();
    }
    bridge.chatGPTPlan(action);
  }
  function renderPlan() {
    if (!planActions) return;
    const en = state.lang === 'en';
    const label = (zh, english) => en ? english : zh;
    document.getElementById('planTitle').textContent = label('ChatGPT 订阅', 'ChatGPT plan');
    const sub = document.getElementById('planStatus');
    sub.textContent = plan.busy === 'login'
      ? label('请在浏览器中完成授权…', 'Finish signing in in your browser…')
      : plan.busy ? label('正在更新…', 'Updating…')
      : plan.connected ? [plan.email, label('已连接 · 使用 ChatGPT 订阅额度', 'Connected · Uses your ChatGPT plan')].filter(Boolean).join(' · ')
      : label('使用 ChatGPT 订阅额度，无需 API Key。', 'Use your ChatGPT plan without an API key.');
    document.getElementById('planError').textContent = plan.error || '';
    planActions.textContent = '';
    function add(action, title) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'settings-ghost-btn';
      button.textContent = title;
      button.addEventListener('click', () => planAction(action));
      planActions.appendChild(button);
    }
    if (plan.busy === 'login') add('cancel', label('取消', 'Cancel'));
    else if (!plan.busy && !plan.connected) {
      add('login', 'Continue with ChatGPT');
      if (plan.returning) add('new', label('其他账号', 'Other account'));
    }
    else if (!plan.busy) {
      add('usage', label('管理用量', 'Manage usage'));
      add('refresh', label('刷新模型', 'Refresh models'));
      add('logout', label('退出登录', 'Sign out'));
    }
  }

  function updatePlan(info) {
    plan = { ...info, busy: '' };
    renderPlan();
    const dialog = document.getElementById('planWelcome');
    if (plan.first && !dialog.open && typeof dialog.showModal === 'function') {
      const en = state.lang === 'en';
      document.getElementById('planWelcomeTitle').textContent = en ? 'ChatGPT connected' : '已连接 ChatGPT';
      document.getElementById('planWelcomeText').textContent = en
        ? 'ChatGPT models use your plan allowance. Manage usage in ChatGPT settings.'
        : '选择 ChatGPT 模型时，会使用你的订阅额度。你可以在 ChatGPT 设置中管理用量。';
      document.body.appendChild(dialog);
      document.getElementById('planGotIt').textContent = en ? 'Got it' : '知道了';
      dialog.onclose = () => planAction('welcome');
      dialog.showModal();
    }
  }

  function renderConfiguredModels() {
    if (!elConfiguredModelsList) return;
    const en = state.lang === 'en';
    if (!state.models.length) {
      elConfiguredModelsList.innerHTML = `<div class="cfg-model-empty">${
        en ? 'No models configured yet. Scan or add one below.' : '暂无已配置模型，可在下方扫描一键适配或快速添加。'
      }</div>`;
      return;
    }
    const delTip = en ? 'Remove model' : '删除此模型';
    const confirmText = en ? 'Confirm' : '确认删除';
    elConfiguredModelsList.innerHTML = state.models.map((m) => {
      const isCur = m.id === state.currentModel;
      const isConfirm = pendingDeleteModelId === m.id;
      const delInner = isConfirm
        ? `<span>${confirmText}</span>`
        : `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/></svg>`;
      return `
        <div class="cfg-model-row ${isCur ? 'active' : ''}" data-id="${escapeHtml(m.id)}">
          <div class="cfg-model-info">
            <span class="cfg-model-dot" aria-hidden="true"></span>
            <span class="cfg-model-name">${escapeHtml(m.label || m.id)}</span>
          </div>
          <div class="cfg-model-right">
            <span class="model-tag">${escapeHtml(m.provider_label || m.provider || '')}</span>
            <button class="cfg-model-del ${isConfirm ? 'confirming' : ''}" type="button" data-del-id="${escapeHtml(m.id)}" title="${delTip}" aria-label="${delTip}">${delInner}</button>
          </div>
        </div>`;
    }).join('');
  }

  if (elConfiguredModelsList) {
    elConfiguredModelsList.addEventListener('click', (e) => {
      const delBtn = e.target.closest('.cfg-model-del');
      if (delBtn) {
        e.stopPropagation();
        const mid = delBtn.dataset.delId || '';
        if (!mid) return;
        if (pendingDeleteModelId !== mid) {
          pendingDeleteModelId = mid;
          clearTimeout(deleteConfirmTimer);
          deleteConfirmTimer = setTimeout(() => {
            pendingDeleteModelId = '';
            renderConfiguredModels();
          }, 2600);
          renderConfiguredModels();
          return;
        }
        clearTimeout(deleteConfirmTimer);
        pendingDeleteModelId = '';
        if (bridge && bridge.removeModel) {
          bridge.removeModel(mid);
        } else {
          state.models = state.models.filter((m) => m.id !== mid);
          if (state.currentModel === mid) state.currentModel = (state.models[0] && state.models[0].id) || '';
          renderModels();
        }
        return;
      }
      const row = e.target.closest('.cfg-model-row');
      if (!row) return;
      const mid = row.dataset.id || '';
      if (!mid || mid === state.currentModel) return;
      if (bridge && bridge.applyScannedModels) {
        bridge.applyScannedModels(JSON.stringify({ mode: 'single', switch_to_id: mid, models: [] }));
      } else {
        state.currentModel = mid;
        renderModels();
      }
    });
  }

  if (elInpOpacity) {
    elInpOpacity.addEventListener('input', () => applyAppearance({ opacity: parseInt(elInpOpacity.value, 10) }));
  }
  if (elInpFontSize) {
    elInpFontSize.addEventListener('input', () => applyAppearance({ font_size: parseInt(elInpFontSize.value, 10) }));
  }
  if (elAccentSwatches) {
    elAccentSwatches.addEventListener('click', (e) => {
      const btn = e.target.closest('.accent-swatch');
      if (btn && btn.dataset.color) applyAppearance({ accent_color: btn.dataset.color });
    });
  }
  if (elAccentCustomWrap) {
    elAccentCustomWrap.addEventListener('click', () => {
      const isOpen = elColorPickerPanel && elColorPickerPanel.classList.contains('open');
      setColorPickerOpen(!isOpen);
    });
  }
  if (elValAccentHex) {
    elValAccentHex.addEventListener('click', () => {
      const isOpen = elColorPickerPanel && elColorPickerPanel.classList.contains('open');
      setColorPickerOpen(!isOpen);
    });
  }
  if (elCpExtSwatches) {
    elCpExtSwatches.addEventListener('click', (e) => {
      const btn = e.target.closest('.cp-ext-dot');
      if (btn && btn.dataset.color) applyAppearance({ accent_color: btn.dataset.color });
    });
  }
  function bindColorDrag(el, onPoint) {
    if (!el) return;
    const applyPt = (ev) => {
      const rect = el.getBoundingClientRect();
      if (rect.width < 1 || rect.height < 1) return;
      const rx = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
      const ry = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
      onPoint(rx, ry);
    };
    const onMove = (ev) => applyPt(ev);
    const onUp = () => {
      el.classList.remove('dragging');
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
    };
    el.addEventListener('pointerdown', (ev) => {
      if (ev.button !== 0) return;
      ev.preventDefault();
      el.classList.add('dragging');
      applyPt(ev);
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
      window.addEventListener('pointercancel', onUp);
    });
  }
  bindColorDrag(elCpSvBoard, (rx, ry) => {
    cpState.s = rx;
    cpState.v = 1 - ry;
    const hex = hsvToHex(cpState.h, cpState.s, cpState.v);
    renderColorPickerUI(hex, false);
    applyAppearance({ accent_color: hex });
  });
  bindColorDrag(elCpHueBar, (rx) => {
    cpState.h = Math.min(359.9, rx * 360);
    const hex = hsvToHex(cpState.h, cpState.s, cpState.v);
    renderColorPickerUI(hex, false);
    applyAppearance({ accent_color: hex });
  });
  if (elCpHexInput) {
    const commitHex = (strictReset) => {
      let raw = String(elCpHexInput.value || '').trim().replace(/^#/, '');
      if (/^[0-9a-f]{3}$/i.test(raw)) {
        raw = raw[0] + raw[0] + raw[1] + raw[1] + raw[2] + raw[2];
      }
      if (/^[0-9a-f]{6}$/i.test(raw)) {
        elCpHexInput.classList.remove('invalid');
        applyAppearance({ accent_color: '#' + raw.toUpperCase() });
        if (strictReset) elCpHexInput.value = '#' + raw.toUpperCase();
      } else {
        elCpHexInput.classList.toggle('invalid', raw.length > 0 && !strictReset);
        if (strictReset) {
          elCpHexInput.value = state.appearance.accent_color;
          elCpHexInput.classList.remove('invalid');
        }
      }
    };
    elCpHexInput.addEventListener('input', () => commitHex(false));
    elCpHexInput.addEventListener('blur', () => commitHex(true));
    elCpHexInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        commitHex(true);
        elCpHexInput.blur();
      }
    });
  }
  if (elContrastSeg) {
    elContrastSeg.addEventListener('click', (e) => {
      const btn = e.target.closest('.choice-btn');
      if (btn && btn.dataset.val) applyAppearance({ text_contrast: btn.dataset.val });
    });
  }
  if (elDensitySeg) {
    elDensitySeg.addEventListener('click', (e) => {
      const btn = e.target.closest('.choice-btn');
      if (btn && btn.dataset.val) applyAppearance({ density: btn.dataset.val });
    });
  }
  if (elBtnOceanBg) {
    elBtnOceanBg.addEventListener('click', () => applyAppearance({ ocean_bg: !state.appearance.ocean_bg }));
  }
  if (elBtnResetAppearance) {
    elBtnResetAppearance.addEventListener('click', () => {
      applyAppearance(DEFAULT_APPEARANCE);
      showToast(state.lang === 'en' ? 'Appearance reset (click Save to persist)' : '已恢复默认外观（点「保存设置」永久生效）');
    });
  }

  // ---- 2.4 等宽滚轮数字跳动（30ms 按位交错） ----
  function renderOdometer(el, num) {
    if (!el) return;
    const str = String(Math.max(0, Math.round(num)));
    const digits = str.split('');
    if (el.dataset.odoLen !== String(digits.length)) {
      el.dataset.odoLen = String(digits.length);
      el.innerHTML = digits.map(() => {
        const colDigits = '0123456789'.split('').map((d) => `<span class="odo-digit">${d}</span>`).join('');
        return `<span class="odo-col"><span class="odo-strip">${colDigits}</span></span>`;
      }).join('');
    }
    const strips = el.querySelectorAll('.odo-strip');
    requestAnimationFrame(() => {
      digits.forEach((d, idx) => {
        const strip = strips[idx];
        if (!strip) return;
        const n = parseInt(d, 10);
        if (!isNaN(n)) {
          strip.style.transitionDelay = `${idx * 30}ms`;
          strip.style.transform = `translateY(${-n * 14}px)`;
        }
      });
    });
  }

  // ---- 快捷键录制器与冲突显示 ----
  function setHotkeyButtonValue(role, spec) {
    const btn = hotkeys[role][0];
    if (!btn) return;
    btn.dataset.value = spec;
    btn.textContent = spec;
    btn.classList.remove('recording');
  }

  function renderHotkeyErrors() {
    const msgs = Object.values(state.hotkeyErrors).filter(Boolean);
    for (const [role, [btn, key]] of Object.entries(hotkeys)) {
      const duplicate = Object.values(hotkeys).some(([, other]) => other !== key && state[key] === state[other]);
      if (duplicate) msgs.push(state.lang === 'en' ? 'Global hotkeys must be distinct.' : '全局快捷键不能相同');
      btn.classList.toggle('has-error', duplicate || Boolean(state.hotkeyErrors[role]));
    }
    if (elHotkeyErrorMsg) {
      elHotkeyErrorMsg.textContent = msgs[0] || '';
      elHotkeyErrorMsg.classList.toggle('visible', msgs.length > 0);
    }
  }

  function startHotkeyRecording(role) {
    if (state.recordingRole && state.recordingRole !== role) {
      cancelHotkeyRecording();
    }
    state.recordingRole = role;
    // 录制期间临时暂停系统全局热键，允许用户安全按到原快捷键不误触截屏/划词
    if (bridge && bridge.setHotkeyRecording) bridge.setHotkeyRecording(true);
    const btn = hotkeys[role][0];
    if (btn) {
      btn.classList.add('recording');
      btn.classList.remove('has-error');
      btn.textContent = state.lang === 'en' ? 'Press keys…' : '请按快捷键…';
    }
  }

  function cancelHotkeyRecording() {
    if (!state.recordingRole) return;
    const role = state.recordingRole;
    state.recordingRole = '';
    if (bridge && bridge.setHotkeyRecording) bridge.setHotkeyRecording(false);
    const prev = state[hotkeys[role][1]];
    setHotkeyButtonValue(role, prev);
  }

  function handleHotkeyRecordingKeydown(e) {
    e.preventDefault();
    e.stopPropagation();
    const role = state.recordingRole;
    if (!role) return;
    if (e.key === 'Escape') {
      cancelHotkeyRecording();
      return;
    }
    const mods = [];
    if (e.ctrlKey) mods.push('Ctrl');
    if (e.altKey) mods.push('Alt');
    if (e.shiftKey) mods.push('Shift');
    if (e.metaKey) mods.push('Win');

    const k = e.key;
    if (k === 'Control' || k === 'Alt' || k === 'Shift' || k === 'Meta') {
      const btn = hotkeys[role][0];
      if (btn && mods.length) btn.textContent = mods.join('+') + '+…';
      return;
    }
    let mainKey = '';
    if (/^[a-zA-Z0-9]$/.test(k)) mainKey = k.toUpperCase();
    else if (/^F([1-9]|1[0-2])$/i.test(k)) mainKey = k.toUpperCase();
    else {
      showToast(state.lang === 'en' ? 'Press F1–F12 or combine a letter or number with a modifier' : '可单按 F1–F12，字母或数字需搭配修饰键');
      return;
    }
    if (!mods.length && !(/^F\d+$/.test(mainKey))) {
      showToast(state.lang === 'en' ? 'Use a modifier for letters and numbers, or press F1–F12' : '可单按 F1–F12，字母或数字需搭配修饰键');
      return;
    }
    const spec = [...mods, mainKey].join('+');
    state.recordingRole = '';
    if (bridge && bridge.setHotkeyRecording) bridge.setHotkeyRecording(false);
    updateHotkey(role, spec);
  }

  function updateHotkey(role, spec) {
    state[hotkeys[role][1]] = spec;
    delete state.hotkeyErrors[role];
    setHotkeyButtonValue(role, spec);
    renderHotkeyErrors();
    if (bridge && bridge.testHotkey) bridge.testHotkey(spec, role, '');
  }
  for (const [role, [btn, , fallback]] of Object.entries(hotkeys)) {
    btn.addEventListener('click', () => startHotkeyRecording(role));
    document.getElementById(btn.id.replace('Rec', 'Reset')).addEventListener('click', () => {
      cancelHotkeyRecording();
      updateHotkey(role, fallback);
    });
  }

  function setSaveBtnState(st) {
    if (!elBtnSaveSettings) return;
    elBtnSaveSettings.dataset.state = st;
    if (elSaveBtnText) {
      if (st === 'done') {
        elSaveBtnText.textContent = state.lang === 'en' ? 'Saved' : '已保存';
      } else {
        elSaveBtnText.textContent = I18N[state.lang || 'zh'].save;
      }
    }
  }

  function isAutoAdaptableSource(m) {
    if (!m) return false;
    if (m.auto_adaptable !== undefined) return !!m.auto_adaptable;
    const s = m.source_type || '';
    return s === 'ollama' || s === 'lmstudio' || s === 'gemini_env' || s === 'deepseek_env'
      || s === 'env' || s === 'openai_env' || s === 'openrouter_env' || s === 'claude_cli' || s === 'codex_cli';
  }

  function renderScannedModels(res) {
    if (!res) return;
    state.lastScan = res;
    const list = res.models || [];
    const en = state.lang === 'en';
    elScanResultBox.classList.add('visible');
    if (!list.length) {
      elScanResultBox.innerHTML = `
        <div class="scan-empty-guide">
          <div class="scan-empty-title">${en ? 'No local or configured models detected' : '暂未检测到本机可用模型'}</div>
          <ol class="scan-empty-steps">
            <li>${en ? 'Start Ollama (11434) or LM Studio (1234) for free local models' : '启动本地 Ollama（11434）或 LM Studio（1234）免 Key 直连'}</li>
            <li>${en ? 'Or fill in an API Key in the Quick Add box below (no JSON editing)' : '或直接在下方「快速添加模型通道」里填入任意 API Key 即可使用'}</li>
            <li>${en ? 'Or open config.json for advanced configuration' : '高阶用户也可点击下方按钮打开 config.json 手动配置'}</li>
          </ol>
          <button class="settings-ghost-btn" id="btnScanOpenJson">${en ? 'Edit config.json' : '打开 config.json'}</button>
        </div>`;
      return;
    }
    const recId = res.recommended_id || '';
    const recWord = en ? 'Recommended' : '推荐';
    const adaptableList = list.filter((m) => !m.configured && isAutoAdaptableSource(m));
    const readyCount = list.filter((m) => m.configured).length;

    let summaryHtml = '';
    if (adaptableList.length > 0) {
      const summaryText = en
        ? `${adaptableList.length} model(s) ready to adapt`
        : `发现 ${adaptableList.length} 个可直连模型`;
      const btnText = en
        ? `Adapt All (${adaptableList.length})`
        : `一键适配全部 (${adaptableList.length})`;
      summaryHtml = `
        <div class="scan-summary-bar">
          <span class="scan-summary-text">${summaryText}</span>
          <button class="scan-adapt-all-btn" id="btnAdaptAllModels">${btnText}</button>
        </div>`;
    } else if (readyCount > 0) {
      const readyText = en
        ? `${readyCount} ready — click any row to switch`
        : `${readyCount} 个模型已就绪，点击任意行切换`;
      summaryHtml = `
        <div class="scan-summary-bar">
          <span class="scan-summary-text">${readyText}</span>
        </div>`;
    }

    elScanResultBox.innerHTML = summaryHtml + list.map((m, idx) => {
      const isSel = m.id === state.currentModel;
      const isRec = m.id === recId;
      const autoConnect = isAutoAdaptableSource(m);
      let badgeHtml = '';
      if (m.configured) {
        badgeHtml = `<span class="scan-status-badge ready">${en ? 'Ready' : '已就绪'}</span>`;
      } else if (autoConnect) {
        badgeHtml = `<span class="scan-status-badge auto">${en ? 'One-Click' : '一键适配'}</span>`;
      } else {
        badgeHtml = `<span class="scan-status-badge setup">${en ? 'Add Key' : '填 Key 启用'}</span>`;
      }
      return `
        <div class="scan-model-row ${isSel ? 'selected' : ''}"
             data-id="${escapeHtml(m.id)}"
             data-label="${escapeHtml(m.label)}"
             data-configured="${m.configured ? '1' : '0'}"
             data-adaptable="${autoConnect ? '1' : '0'}"
             data-source="${escapeHtml(m.source_type || '')}"
             data-preset="${escapeHtml(m.preset || '')}"
             style="--i:${idx}">
          <div class="scan-model-left">
            <span class="scan-model-dot"></span>
            <span class="scan-model-name">${escapeHtml(m.label)}</span>
          </div>
          <div class="scan-model-meta">
            ${isRec ? `<span class="scan-rec-badge">${recWord}</span>` : ''}
            ${badgeHtml}
            <span class="model-tag">${escapeHtml(m.provider || '')}</span>
          </div>
        </div>`;
    }).join('');
  }

  function applyLang(lang) {
    const code = lang === 'en' ? 'en' : 'zh';
    state.lang = code;
    renderPlan();
    elLangSeg.dataset.lang = code;
    const dict = I18N[code];
    document.querySelectorAll('[data-i18n]').forEach((el) => {
      const k = el.dataset.i18n;
      if (dict[k]) el.textContent = dict[k];
    });
    elInpSysPrompt.placeholder = code === 'en'
      ? 'Customize rules for this persona, or leave empty for none…'
      : '可直接微调当前角色的回复习惯与约束，留空则不附加角色规则…';
    renderPersonaUI();
    renderUpdateCard();
    const btnJson = document.getElementById('btnOpenJson');
    if (btnJson) btnJson.dataset.tip = code === 'en' ? 'Edit config.json' : '编辑 config.json';
    if (elBtnCheckNet) elBtnCheckNet.dataset.tip = code === 'en' ? 'Re-evaluate' : '重新评估';
    if (elBtnNew) elBtnNew.dataset.tip = code === 'en' ? 'New Chat (Ctrl+N)' : '新开对话 (Ctrl+N)';
    const toolLabels = [
      [elBtnComposerTools, null, 'Question tools', '提问工具'],
      [elBtnAttachFile, 'toolAttachLabel', 'Attach local files', '附加本地文件'],
      [elBtnScreenShare, 'toolShareLabel', 'Share screen', '共享屏幕'],
      [elBtnWebSearch, 'toolSearchLabel', 'Web search', '联网搜索'],
      [elBtnLiveShareOff, null, 'Stop screen sharing', '关闭共享屏幕'],
      [elBtnWebSearchOff, null, 'Turn off web search', '关闭联网搜索'],
    ];
    toolLabels.forEach(([button, labelId, english, chinese]) => {
      const label = code === 'en' ? english : chinese;
      button.setAttribute('aria-label', label);
      if (labelId) document.getElementById(labelId).textContent = label;
      else if (button === elBtnComposerTools) button.dataset.tip = label;
    });
    const btnHandoff = document.getElementById('btnHandoff');
    if (btnHandoff) btnHandoff.dataset.tip = code === 'en' ? 'Continue in Main App' : '主窗口继续';
    const btnThemeEl = document.getElementById('btnTheme');
    if (btnThemeEl) btnThemeEl.dataset.tip = code === 'en' ? 'Light / Dark' : '浅色 / 深色';
    if (elBtnPin) elBtnPin.dataset.tip = code === 'en' ? 'Pin on top' : '置顶';
    const btnCloseEl = document.getElementById('btnClose');
    if (btnCloseEl) btnCloseEl.dataset.tip = code === 'en' ? 'Close' : '关闭';
    const btnClearCtxEl = document.getElementById('btnClearCtx');
    if (btnClearCtxEl) btnClearCtxEl.dataset.tip = code === 'en' ? 'Remove' : '移除';
    if (elBtnSend) elBtnSend.dataset.tip = state.busy ? (code === 'en' ? 'Stop' : '停止') : (code === 'en' ? 'Send' : '发送');
    const btnCap = document.getElementById('btnCapture');
    if (btnCap) btnCap.dataset.tip = code === 'en' ? `Capture (${state.hotkeyRegion})` : `截屏 (${state.hotkeyRegion})`;
    const elQScreen = document.getElementById('quickLabelScreen');
    const elQDebug = document.getElementById('quickLabelDebug');
    const elQTrans = document.getElementById('quickLabelTranslate');
    applyRandomGreeting(false);
    if (elQScreen) elQScreen.textContent = code === 'en' ? 'Inspect my screen' : '看看当前屏幕';
    if (elQDebug) elQDebug.textContent = code === 'en' ? 'Debug & fix code' : '排查报错 / 代码';
    if (elQTrans) elQTrans.textContent = code === 'en' ? 'Translate cleanly' : '中英精准互译';
    if (elBtnHistory) elBtnHistory.dataset.tip = code === 'en' ? 'Chat History' : '历史对话';
    if (elInpHistorySearch) elInpHistorySearch.placeholder = code === 'en' ? 'Search history…' : '搜索历史对话…';
    if (elBtnHistoryNew) elBtnHistoryNew.dataset.tip = code === 'en' ? 'New Chat' : '新开对话';
    if (elBtnHistoryClose) elBtnHistoryClose.dataset.tip = code === 'en' ? 'Close' : '关闭';
    if (elInpGreetings) {
      elInpGreetings.placeholder = code === 'en'
        ? 'Ask anything, |quietly.\nSelect or capture, |answered instantly.'
        : '随时提问，|静默随行\n划词即问，|所见即答';
    }
    const elLblSharks = document.getElementById('lblOceanSharks');
    const elLblFish = document.getElementById('lblOceanFish');
    if (elLblSharks) elLblSharks.textContent = code === 'en' ? 'Sharks' : '鲨鱼';
    if (elLblFish) elLblFish.textContent = code === 'en' ? 'Fish' : '小鱼群';
    renderBgSceneSelectors();
    const elAccentHexBtn = document.getElementById('valAccentHex');
    if (elAccentHexBtn) elAccentHexBtn.title = code === 'en' ? 'Toggle color picker' : '展开调色板';
    const elAccentWrap = document.getElementById('accentCustomWrap');
    if (elAccentWrap) {
      elAccentWrap.dataset.tip = code === 'en' ? 'Custom color' : '自定义颜色';
      elAccentWrap.setAttribute('aria-label', code === 'en' ? 'Custom color palette' : '自定义调色板');
    }
    const elColorPanel = document.getElementById('colorPickerPanel');
    if (elColorPanel) elColorPanel.setAttribute('aria-label', code === 'en' ? 'Color palette' : '调色板');
    const elCpHex = document.getElementById('cpHexInput');
    if (elCpHex) elCpHex.setAttribute('aria-label', code === 'en' ? 'HEX color value' : 'HEX 色值');
    document.querySelectorAll('.msg-act-btn').forEach((btn) => {
      const act = btn.dataset.msgAction;
      const sp = btn.querySelector('span');
      if (act === 'copy' && sp && !btn.classList.contains('copied')) {
        sp.textContent = code === 'en' ? 'Copy' : '复制全文';
      } else if (act === 'retry' && sp) {
        sp.textContent = code === 'en' ? 'Retry' : '重新回答';
      }
    });
    syncModeToggleVisuals();
    if (typeof syncQuickAddPresetUI === 'function') syncQuickAddPresetUI();
    updateInputPlaceholder();
    renderComposerHints();
    updateSettingsContextTip();
    renderModels();
    if (state.lastNet) applyNetworkHealth(state.lastNet);
    if (state.lastScan) renderScannedModels(state.lastScan);
  }

  function applyNetworkHealth(net) {
    if (!net) return;
    state.lastNet = net;
    const hasProxy = net.has_proxy !== undefined ? !!net.has_proxy : (net.label && net.label !== '直连');
    const ptype = net.proxy_type || net.label || (hasProxy ? '系统代理' : '直连');
    if (state.lang === 'en') {
      if (!hasProxy) {
        elNetLabelText.textContent = 'Network: Direct (Healthy)';
      } else {
        elNetLabelText.textContent = `Proxy: Active · ${formatNetLabelForLang(ptype, true)}`;
      }
    } else {
      if (!hasProxy) {
        elNetLabelText.textContent = '当前网络：直连（正常）';
      } else {
        elNetLabelText.textContent = `当前代理：已开启 · ${ptype}`;
      }
    }
    const score = Math.max(6, Math.min(94, Number(net.score ?? 88)));
    elRiskThumb.style.left = score + '%';
    renderOdometer(elRiskScoreText, score);
  }

  function clearFormValidationUI() {
    [usagePanel.threshold, elInpHistoryTurns, elInpMaxTokens, elInpRetentionDays, elInpScreenshotDir].forEach((el) => {
      if (el) el.classList.remove('has-error');
    });
    if (elFormErrorMsg) {
      elFormErrorMsg.textContent = '';
      elFormErrorMsg.classList.remove('visible');
    }
  }

  function validateSettingsForm() {
    clearFormValidationUI();
    const en = state.lang === 'en';
    const fail = (el, msg) => {
      if (el) el.classList.add('has-error');
      if (elFormErrorMsg) {
        elFormErrorMsg.textContent = msg;
        elFormErrorMsg.classList.add('visible');
      }
      return msg;
    };

    if (!Number.isFinite(usagePanel.threshold.valueAsNumber) || !usagePanel.threshold.validity.valid) {
      return fail(usagePanel.threshold, en ? 'Enter a balance between 0 and 1,000,000.' : '提醒金额应在 0 到 1000000 之间');
    }
    const rawTurns = elInpHistoryTurns ? elInpHistoryTurns.value.trim() : '6';
    const turns = Number(rawTurns);
    if (rawTurns === '' || !Number.isInteger(turns) || turns < 0 || turns > 30) {
      return fail(elInpHistoryTurns, en ? 'History turns must be an integer between 0 and 30.' : '历史轮数必须是 0 到 30 之间的整数');
    }

    const rawTokens = elInpMaxTokens ? elInpMaxTokens.value.trim() : '0';
    const tokens = Number(rawTokens);
    if (rawTokens === '' || !Number.isInteger(tokens) || tokens < 0 || tokens > 128000) {
      return fail(elInpMaxTokens, en ? 'Max output tokens must be between 0 and 128000.' : '最大输出 Token 必须是 0 到 128000 之间的整数');
    }

    const rawDays = elInpRetentionDays ? elInpRetentionDays.value.trim() : '7';
    const days = Number(rawDays);
    if (rawDays === '' || !Number.isInteger(days) || days < 0 || days > 365) {
      return fail(elInpRetentionDays, en ? 'Auto-clean days must be between 0 and 365.' : '自动清理天数必须是 0 到 365 之间的整数');
    }

    const dirVal = elInpScreenshotDir ? elInpScreenshotDir.value.trim() : '';
    if (!dirVal || /[*?"<>|]/.test(dirVal)) {
      return fail(elInpScreenshotDir, en ? 'Screenshot directory is empty or contains invalid characters.' : '截图保存目录不能为空，且不能包含 * ? " < > | 等非法字符');
    }
    return '';
  }

  [usagePanel.threshold, elInpHistoryTurns, elInpMaxTokens, elInpRetentionDays, elInpScreenshotDir].forEach((el) => {
    if (el) el.addEventListener('input', () => validateSettingsForm());
  });

  function cloneAssistantSettings(src) {
    const raw = (src && typeof src === 'object') ? src : {};
    const custom = {};
    if (raw.custom_prompts && typeof raw.custom_prompts === 'object') {
      Object.keys(raw.custom_prompts).forEach((k) => {
        if (typeof raw.custom_prompts[k] === 'string') {
          custom[k] = raw.custom_prompts[k];
        }
      });
    }
    return {
      identity_enabled: raw.identity_enabled !== false,
      persona: String(raw.persona || 'default').toLowerCase(),
      custom_prompts: custom,
    };
  }

  function getPersonaMeta(personaId) {
    const list = Array.isArray(state.personas) && state.personas.length ? state.personas : [];
    return list.find((p) => p.id === personaId) || list[0] || {
      id: 'default', label_zh: 'QuickAsk 助手', label_en: 'QuickAsk', prompt_zh: '', prompt_en: '',
    };
  }

  function getBuiltinPersonaText(personaId) {
    const meta = getPersonaMeta(personaId);
    return state.lang === 'en' ? (meta.prompt_en || '') : (meta.prompt_zh || '');
  }

  function renderPersonaUI() {
    const asst = state.assistant || { identity_enabled: true, persona: 'default', custom_prompts: {} };
    const pid = asst.persona || 'default';
    const en = state.lang === 'en';
    if (elBtnQaIdentity) {
      const checked = String(asst.identity_enabled !== false);
      elBtnQaIdentity.dataset.checked = checked;
      elBtnQaIdentity.setAttribute('aria-checked', checked);
    }
    if (elPersonaPills) {
      elPersonaPills.querySelectorAll('.preset-pill').forEach((btn) => {
        const id = btn.dataset.persona || 'default';
        const meta = getPersonaMeta(id);
        btn.textContent = en ? (meta.label_en || id) : (meta.label_zh || id);
        btn.classList.toggle('active', id === pid);
      });
    }
    const hasCustom = Object.prototype.hasOwnProperty.call(asst.custom_prompts || {}, pid);
    const val = hasCustom ? asst.custom_prompts[pid] : getBuiltinPersonaText(pid);
    if (elInpSysPrompt && elInpSysPrompt.value !== val) {
      elInpSysPrompt.value = val;
    }
    if (elBtnResetPersona) {
      elBtnResetPersona.style.display = hasCustom ? '' : 'none';
    }
  }

  function setUpdateCheckState(st) {
    if (!elBtnCheckUpdate) return;
    elBtnCheckUpdate.dataset.state = st;
    if (elUpdateCheckBtnText) {
      const en = state.lang === 'en';
      if (st === 'loading') elUpdateCheckBtnText.textContent = en ? 'Checking…' : '检查中…';
      else elUpdateCheckBtnText.textContent = I18N[state.lang || 'zh'].update_check_btn;
    }
  }

  function renderUpdateCard() {
    const en = state.lang === 'en';
    const ver = state.appVersion;
    if (elValAppVersion) elValAppVersion.textContent = ver ? 'v' + ver : '—';
    const info = state.updateInfo;
    const hasUpdate = Boolean(info && info.ok && info.has_update);

    if (elSettingsUpdateDot) {
      elSettingsUpdateDot.classList.toggle('visible', hasUpdate);
    }
    if (elUpdateCard) {
      elUpdateCard.classList.toggle('has-update', hasUpdate);
    }
    if (elUpdateDetailBox) {
      elUpdateDetailBox.classList.toggle('visible', hasUpdate);
    }
    if (elValUpdateStatus) {
      if (!info) {
        elValUpdateStatus.textContent = I18N[state.lang || 'zh'].update_idle_sub;
      } else if (!info.ok) {
        elValUpdateStatus.textContent = info.error || (en ? 'Update check failed' : '检查更新失败');
      } else if (hasUpdate) {
        elValUpdateStatus.textContent = en
          ? `New version v${info.latest_version} available`
          : `发现新版本 v${info.latest_version}，可一键更新`;
      } else {
        elValUpdateStatus.textContent = en
          ? `Up to date (v${ver})`
          : `已是最新版本（v${ver}）`;
      }
    }
    if (hasUpdate) {
      if (elUpdateNotes) {
        const notes = String(info.release_notes || '').trim();
        elUpdateNotes.textContent = notes || (en ? `QuickAsk v${info.latest_version} is ready.` : `QuickAsk v${info.latest_version} 已发布，建议更新以获取最新修复与改进。`);
      }
      if (elBtnInstallUpdate) {
        if (state.updateDownloading) {
          elBtnInstallUpdate.disabled = true;
          elBtnInstallUpdate.textContent = en ? 'Downloading…' : '下载更新中…';
        } else {
          elBtnInstallUpdate.disabled = false;
          elBtnInstallUpdate.textContent = info.can_auto_install
            ? (en ? 'Update & Restart' : '一键更新并重启')
            : (en ? 'Download Update' : '前往下载新版');
        }
      }
    }
  }

  function applySettingsToForm(s, recordSnapshot = true) {
    if (!s) return;
    state.systemPrompt = s.system_prompt || '';
    if (s.assistant && typeof s.assistant === 'object') {
      state.assistant = cloneAssistantSettings(s.assistant);
    } else {
      state.assistant = {
        identity_enabled: true,
        persona: 'default',
        custom_prompts: state.systemPrompt ? { default: state.systemPrompt } : {},
      };
    }
    state.historyTurns = Number.isFinite(Number(s.history_turns)) ? Number(s.history_turns) : 6;
    state.maxTokens = Number.isFinite(Number(s.max_tokens)) ? Number(s.max_tokens) : 0;
    state.retentionDays = Number.isFinite(Number(s.retention_days)) ? Number(s.retention_days) : 7;
    state.hotkeySmart = s.hotkey_smart || 'Alt+Q';
    state.hotkeyRegion = s.hotkey_region || 'Alt+Shift+Q';
    videoSettings.hidden = !s.video_enabled;
    for (const [role, [, key, fallback]] of Object.entries(videoKeys)) {
      state[key] = s.video_enabled ? (s[role] || fallback) : role;
      setHotkeyButtonValue(role, state[key]);
    }
    for (const input of videoNumbers) input.value = s[input.id] ?? input.defaultValue;
    state.hotkeyToggle = s.hotkey_toggle || 'Ctrl+Alt+Q';
    setInstant(s.instant === true);
    usagePanel.threshold.value = String(s.low_balance ?? 0);
    setHotkeyButtonValue('hotkey_toggle', state.hotkeyToggle);
    state.hotkeyErrors = {};

    if (elInpHistoryTurns) elInpHistoryTurns.value = String(state.historyTurns);
    const memoryEnabled = String(s.memory_enabled === true);
    elBtnMemoryEnabled.dataset.checked = memoryEnabled;
    elBtnMemoryEnabled.setAttribute('aria-checked', memoryEnabled);
    if (elInpMaxTokens) elInpMaxTokens.value = String(state.maxTokens);
    if (elInpRetentionDays) elInpRetentionDays.value = String(state.retentionDays);
    elInpScreenshotDir.value = s.screenshot_dir || '';
    setHotkeyButtonValue('hotkey_smart', state.hotkeySmart);
    setHotkeyButtonValue('hotkey_region', state.hotkeyRegion);
    renderHotkeyErrors();
    clearFormValidationUI();

    applyLang(s.lang || 'zh');
    renderPersonaUI();
    renderUpdateCard();
    applyAppearance({
      opacity: s.opacity,
      font_size: s.font_size,
      accent_color: s.accent_color,
      text_contrast: s.text_contrast,
      ocean_bg: s.ocean_bg,
      bg_scene: s.bg_scene,
      bg_params: s.bg_params,
      density: s.density,
      shark_count: s.shark_count,
      fish_count: s.fish_count,
      greetings: s.greetings,
    });
    if (s.auto_start !== undefined) {
      applyAutoStartVisual(!!s.auto_start);
    }
    if (s.net_score !== undefined || s.proxy_label !== undefined) {
      applyNetworkHealth({
        has_proxy: s.has_proxy,
        proxy_type: s.proxy_type,
        label: s.proxy_label,
        score: s.net_score,
      });
    }
    if (recordSnapshot) {
      state.savedSettings = {
        system_prompt: state.systemPrompt,
        assistant: cloneAssistantSettings(state.assistant),
        history_turns: state.historyTurns,
        memory_enabled: s.memory_enabled === true,
        max_tokens: state.maxTokens,
        retention_days: state.retentionDays,
        hotkey_smart: state.hotkeySmart,
        hotkey_region: state.hotkeyRegion,
        hotkey_toggle: state.hotkeyToggle,
        ...videoValues(),
        instant: elBtnInstant.dataset.checked === 'true',
        low_balance: usagePanel.threshold.valueAsNumber,
        screenshot_dir: s.screenshot_dir || '',
        lang: state.lang,
        auto_start: state.autoStart,
        opacity: state.appearance.opacity,
        font_size: state.appearance.font_size,
        accent_color: state.appearance.accent_color,
        text_contrast: state.appearance.text_contrast,
        ocean_bg: state.appearance.ocean_bg,
        bg_scene: state.appearance.bg_scene,
        bg_params: cloneBgParams(state.appearance.bg_params),
        density: state.appearance.density,
        shark_count: state.appearance.shark_count,
        fish_count: state.appearance.fish_count,
        greetings: state.appearance.greetings.slice(),
        has_proxy: s.has_proxy ?? (state.lastNet && state.lastNet.has_proxy),
        proxy_type: s.proxy_type ?? (state.lastNet && state.lastNet.proxy_type),
        proxy_label: s.proxy_label ?? (state.lastNet && state.lastNet.label),
        net_score: s.net_score ?? (state.lastNet && state.lastNet.score),
        currentModel: state.currentModel,
      };
    }
  }

  function restoreSettingsSnapshot() {
    if (!state.savedSettings) return;
    const snap = state.savedSettings;
    state.currentModel = snap.currentModel || state.currentModel;
    state.selectedModelMeta = null;
    applySettingsToForm(snap, false);
    renderModels();
  }

  function syncSettingsNavPill() {
    if (!elSettingsNavPill) return;
    const active = document.querySelector('.settings-nav-item.active');
    if (!active) return;
    elSettingsNavPill.style.opacity = '1';
    elSettingsNavPill.style.height = active.offsetHeight + 'px';
    elSettingsNavPill.style.transform = `translateY(${active.offsetTop}px)`;
  }

  function switchSettingsPane(target) {
    const valid = target === 'models' || target === 'appearance' ? target : 'general';
    document.querySelectorAll('.settings-nav-item').forEach((b) => {
      b.classList.toggle('active', b.dataset.pane === valid);
    });
    document.getElementById('paneGeneral').classList.toggle('active', valid === 'general');
    const elAppPane = document.getElementById('paneAppearance');
    if (elAppPane) elAppPane.classList.toggle('active', valid === 'appearance');
    if (valid !== 'appearance') setColorPickerOpen(false);
    document.getElementById('paneModels').classList.toggle('active', valid === 'models');
    if (elSettingsScroll) elSettingsScroll.scrollTop = 0;
    if (valid === 'appearance') requestAnimationFrame(syncAllChoicePills);
    if (valid === 'models') {
      renderConfiguredModels();
      if (!plan.busy) planAction('status');
    }
    requestAnimationFrame(syncSettingsNavPill);
  }

  function openSettings(pane = 'general') {
    closeComposerTools();
    ocean.resume();
    closeModelMenu();
    closeCmdMenu();
    closeHistoryDrawer();
    // 每次打开前同步当前已保存快照，保证编辑起点干净
    if (state.savedSettings) {
      state.savedSettings.currentModel = state.currentModel;
      applySettingsToForm(state.savedSettings, false);
    }
    setSaveBtnState('idle');
    switchSettingsPane(pane);
    elSettingsBackdrop.classList.add('open');
    elShell.classList.add('settings-open');
    elBtnSettings.dataset.active = 'true';
    requestAnimationFrame(() => {
      if (elSettingsScroll) elSettingsScroll.scrollTop = 0;
      syncSettingsNavPill();
      syncAllChoicePills();
    });
  }
  function closeSettings(restore = true) {
    cancelHotkeyRecording();
    setColorPickerOpen(false);
    if (restore) {
      restoreSettingsSnapshot();
    }
    elSettingsBackdrop.classList.remove('open');
    elShell.classList.remove('settings-open');
    elBtnSettings.dataset.active = 'false';
  }
  elBtnSettings.addEventListener('click', () => {
    if (elSettingsBackdrop.classList.contains('open')) closeSettings(true);
    else openSettings('general');
  });
  document.getElementById('btnCloseSettings').addEventListener('click', () => closeSettings(true));
  document.getElementById('btnCancelSettings').addEventListener('click', () => closeSettings(true));
  document.querySelectorAll('.settings-nav-item').forEach((btn) => {
    btn.addEventListener('click', () => switchSettingsPane(btn.dataset.pane));
  });
  function applyAutoStartVisual(enabled) {
    state.autoStart = !!enabled;
    if (elBtnAutoStart) {
      elBtnAutoStart.dataset.checked = state.autoStart ? 'true' : 'false';
      elBtnAutoStart.setAttribute('aria-checked', state.autoStart ? 'true' : 'false');
    }
  }
  elLangSeg.addEventListener('click', (e) => {
    const btn = e.target.closest('.lang-btn');
    if (btn) applyLang(btn.dataset.val);
  });
  if (elBtnAutoStart) {
    elBtnAutoStart.addEventListener('click', () => {
      const next = !state.autoStart;
      applyAutoStartVisual(next);
      if (bridge && bridge.setAutoStart) bridge.setAutoStart(next);
    });
  }
  elBtnCheckNet.addEventListener('click', () => {
    elBtnCheckNet.classList.add('is-spinning');
    if (bridge && bridge.checkNetwork) bridge.checkNetwork();
    setTimeout(() => elBtnCheckNet.classList.remove('is-spinning'), 620);
  });
  elBtnScanModels.addEventListener('click', () => {
    scanStartedAt = performance.now();
    elBtnScanModels.classList.add('is-scanning');
    if (elScanBtnText) elScanBtnText.textContent = state.lang === 'en' ? 'Scanning…' : '扫描中…';
    if (bridge && bridge.scanModels) bridge.scanModels();
  });
  elScanResultBox.addEventListener('click', (e) => {
    if (e.target.closest('#btnScanOpenJson')) {
      if (bridge && bridge.openConfig) bridge.openConfig();
      return;
    }
    const adaptAllBtn = e.target.closest('#btnAdaptAllModels');
    if (adaptAllBtn) {
      const list = (state.lastScan && state.lastScan.models) || [];
      const adaptable = list.filter((m) => !m.configured && isAutoAdaptableSource(m));
      if (!adaptable.length) return;
      adaptAllBtn.classList.add('is-busy');
      if (bridge && bridge.applyScannedModels) {
        bridge.applyScannedModels(JSON.stringify({
          mode: 'all',
          models: adaptable.map((m) => ({
            id: m.id,
            label: m.label,
            source_type: m.source_type,
          })),
        }));
      }
      return;
    }
    const row = e.target.closest('.scan-model-row');
    if (!row) return;
    const mid = row.dataset.id;
    const label = row.dataset.label || mid;
    const isConfigured = row.dataset.configured === '1';
    const isAdaptable = row.dataset.adaptable === '1';
    const srcType = row.dataset.source || '';
    const preset = row.dataset.preset || '';
    if (!mid) return;
    if (!isConfigured && !isAdaptable) {
      // 小白友好：点黄色「填 Key 启用」自动跳转到下方图形化表单并预选对应厂商，免手改 JSON
      if (preset && elPresetPills) {
        const targetPill = elPresetPills.querySelector(`.preset-pill[data-preset="${preset}"]`);
        if (targetPill) targetPill.click();
      }
      const qaBox = document.getElementById('quickAddBox');
      if (qaBox) qaBox.scrollIntoView({ behavior: 'smooth', block: 'center' });
      if (elInpQaApiKey) setTimeout(() => elInpQaApiKey.focus(), 180);
      showToast(state.lang === 'en'
        ? `Paste your ${label} API Key below and click "Add & Use"`
        : `在下方粘贴 ${label} 的 API Key，点「添加并设为默认」即可启用`);
      return;
    }
    // 已就绪或一键适配行：单击直接持久化生效，无需再点底部「保存设置」
    if (bridge && bridge.applyScannedModels) {
      bridge.applyScannedModels(JSON.stringify({
        mode: 'single',
        switch_to_id: mid,
        models: isConfigured ? [] : [{ id: mid, label, source_type: srcType }],
      }));
    } else {
      state.currentModel = mid;
      state.selectedModelMeta = { id: mid, label, source_type: srcType };
      if (isConfigured) renderModels();
      elScanResultBox.querySelectorAll('.scan-model-row').forEach((r) => {
        r.classList.toggle('selected', r.dataset.id === mid);
      });
    }
  });
  document.getElementById('btnPickDir').addEventListener('click', () => {
    if (bridge && bridge.pickScreenshotDir) bridge.pickScreenshotDir();
  });
  elBtnMemoryEnabled.addEventListener('click', () => {
    const enabled = String(elBtnMemoryEnabled.dataset.checked !== 'true');
    elBtnMemoryEnabled.dataset.checked = enabled;
    elBtnMemoryEnabled.setAttribute('aria-checked', enabled);
  });
  document.getElementById('btnOpenMemory').addEventListener('click', () => {
    if (bridge && bridge.openMemory) bridge.openMemory();
  });
  if (elBtnQaIdentity) {
    elBtnQaIdentity.addEventListener('click', () => {
      const next = elBtnQaIdentity.dataset.checked !== 'true';
      state.assistant.identity_enabled = next;
      const val = String(next);
      elBtnQaIdentity.dataset.checked = val;
      elBtnQaIdentity.setAttribute('aria-checked', val);
    });
  }
  if (elPersonaPills) {
    elPersonaPills.addEventListener('click', (e) => {
      const btn = e.target.closest('.preset-pill');
      if (!btn) return;
      const nextId = btn.dataset.persona || 'default';
      if (nextId === state.assistant.persona) return;
      state.assistant.persona = nextId;
      renderPersonaUI();
    });
  }
  if (elInpSysPrompt) {
    elInpSysPrompt.addEventListener('input', () => {
      const pid = (state.assistant && state.assistant.persona) || 'default';
      const curText = elInpSysPrompt.value.trim();
      const builtin = getBuiltinPersonaText(pid).trim();
      if (!state.assistant.custom_prompts) state.assistant.custom_prompts = {};
      if (curText === builtin) {
        delete state.assistant.custom_prompts[pid];
      } else {
        state.assistant.custom_prompts[pid] = curText;
      }
      if (elBtnResetPersona) {
        elBtnResetPersona.style.display = Object.prototype.hasOwnProperty.call(state.assistant.custom_prompts, pid) ? '' : 'none';
      }
    });
  }
  if (elBtnResetPersona) {
    elBtnResetPersona.addEventListener('click', () => {
      const pid = (state.assistant && state.assistant.persona) || 'default';
      if (state.assistant && state.assistant.custom_prompts) {
        delete state.assistant.custom_prompts[pid];
      }
      renderPersonaUI();
    });
  }
  if (elBtnCheckUpdate) {
    elBtnCheckUpdate.addEventListener('click', () => {
      if (elUpdateErrorMsg) elUpdateErrorMsg.textContent = '';
      setUpdateCheckState('loading');
      if (bridge && bridge.checkForUpdates) {
        bridge.checkForUpdates(true);
      } else {
        setTimeout(() => setUpdateCheckState('idle'), 300);
      }
    });
  }
  if (elBtnOpenRelease) {
    elBtnOpenRelease.addEventListener('click', () => {
      const url = (state.updateInfo && state.updateInfo.release_url) || '';
      if (bridge && bridge.openReleasePage) bridge.openReleasePage(url);
    });
  }
  if (elBtnInstallUpdate) {
    elBtnInstallUpdate.addEventListener('click', () => {
      if (state.updateDownloading) return;
      if (elUpdateErrorMsg) elUpdateErrorMsg.textContent = '';
      const canAuto = Boolean(state.updateInfo && state.updateInfo.can_auto_install);
      if (canAuto) {
        state.updateDownloading = true;
        if (elUpdateProgressWrap) elUpdateProgressWrap.classList.add('visible');
        if (elUpdateProgressFill) elUpdateProgressFill.style.width = '0%';
        if (elUpdateProgressText) elUpdateProgressText.textContent = '0%';
        renderUpdateCard();
      }
      if (bridge && bridge.installAppUpdate) {
        bridge.installAppUpdate();
      }
    });
  }
  document.getElementById('btnOpenJson').addEventListener('click', () => {
    if (bridge && bridge.openConfig) bridge.openConfig();
  });
  if (elBtnOpenConfigDir) {
    elBtnOpenConfigDir.addEventListener('click', () => {
      if (bridge && bridge.openConfigDir) bridge.openConfigDir();
    });
  }

  function renderKeyringWarnings() {
    if (!elKeyringWarnBanner) return;
    const list = Array.isArray(state.keyringWarnings) ? state.keyringWarnings : [];
    if (!list.length) {
      elKeyringWarnBanner.textContent = '';
      elKeyringWarnBanner.classList.remove('visible');
      return;
    }
    const en = state.lang === 'en';
    elKeyringWarnBanner.textContent = en
      ? `API key in OS keyring cannot be read here (${list.join(', ')}). Re-enter API key below to restore.`
      : `检测到以下通道密钥存放在系统钥匙串中，当前环境无法读取：${list.join('、')}，请在下方重新填入 API Key 恢复。`;
    elKeyringWarnBanner.classList.add('visible');
  }

  // ---- 30 秒傻瓜式模型配置（粘贴 Key 自动识别 + 一键测通 + 拉取推荐模型） ----
  let qaCurrentPreset = 'openai';
  const elPresetPills = document.getElementById('presetPills');
  const elInpQaModel = document.getElementById('inpQaModel');
  const elInpQaBaseUrl = document.getElementById('inpQaBaseUrl');
  const elInpQaApiKey = document.getElementById('inpQaApiKey');
  const elQaBaseUrlWrap = document.getElementById('qaBaseUrlWrap');
  const elQaKeyWrap = document.getElementById('qaKeyWrap');
  const elQaDetectedTag = document.getElementById('qaDetectedTag');
  const elQaFetchedBox = document.getElementById('qaFetchedBox');
  const elQaFetchedStatus = document.getElementById('qaFetchedStatus');
  const elQaFetchedChips = document.getElementById('qaFetchedChips');
  const elBtnQaTest = document.getElementById('btnQaTest');
  const elQaTestBtnText = document.getElementById('qaTestBtnText');
  const elQaErrorMsg = document.getElementById('qaErrorMsg');
  const elBtnQuickAdd = document.getElementById('btnQuickAdd');

  function setQaTestBtnState(st) {
    if (!elBtnQaTest) return;
    elBtnQaTest.dataset.state = st;
    if (elQaTestBtnText) {
      const en = state.lang === 'en';
      if (st === 'loading') elQaTestBtnText.textContent = en ? 'Testing…' : '测通中…';
      else if (st === 'ok') elQaTestBtnText.textContent = en ? 'Connected' : '已连通';
      else elQaTestBtnText.textContent = I18N[state.lang || 'zh'].qa_test_btn;
    }
  }

  function clearQaFetchedUI() {
    if (elQaFetchedBox) elQaFetchedBox.classList.remove('visible');
    if (elQaFetchedChips) elQaFetchedChips.innerHTML = '';
    if (elQaFetchedStatus) elQaFetchedStatus.textContent = '';
    setQaTestBtnState('idle');
  }

  function selectQaPreset(presetName, resetValues = true) {
    qaCurrentPreset = presetName || 'openai';
    if (elPresetPills) {
      elPresetPills.querySelectorAll('.preset-pill').forEach((b) => {
        b.classList.toggle('active', b.dataset.preset === qaCurrentPreset);
      });
    }
    syncQuickAddPresetUI(resetValues);
  }

  function setQaDetectedTag(text, mode = 'ok') {
    if (!elQaDetectedTag) return;
    const msg = String(text || '').trim();
    elQaDetectedTag.textContent = msg;
    elQaDetectedTag.title = msg;
    elQaDetectedTag.classList.remove('visible', 'hint', 'warn');
    if (msg) {
      elQaDetectedTag.classList.add('visible');
      if (mode === 'hint' || mode === 'warn') {
        elQaDetectedTag.classList.add(mode);
      }
    }
  }

  function syncQuickAddPresetUI(resetValues = false) {
    const p = QA_PRESETS[qaCurrentPreset] || QA_PRESETS.openai;
    if (elQaBaseUrlWrap) elQaBaseUrlWrap.style.display = p.showUrl ? 'flex' : 'none';
    if (elQaKeyWrap) elQaKeyWrap.style.display = p.showKey ? 'flex' : 'none';
    if (elInpQaApiKey) elInpQaApiKey.placeholder = state.lang === 'en' ? p.keyPhEn : p.keyPhZh;
    if (resetValues) {
      if (elInpQaModel) elInpQaModel.value = p.model;
      if (elInpQaBaseUrl) elInpQaBaseUrl.value = p.url;
      if (elInpQaApiKey) elInpQaApiKey.value = '';
      if (elQaErrorMsg) elQaErrorMsg.textContent = '';
      setQaDetectedTag('');
      clearQaFetchedUI();
    }
  }

  const QA_KEY_PROFILES = [
    {
      vendor: 'gemini',
      preset: 'gemini',
      labelZh: 'Gemini',
      labelEn: 'Gemini',
      url: '',
      model: 'gemini-3.5-flash-lite',
      match: (k) => k.startsWith('AIza') || k.startsWith('AQ.'),
    },
    {
      vendor: 'openrouter',
      preset: 'openrouter',
      labelZh: 'OpenRouter',
      labelEn: 'OpenRouter',
      url: 'https://openrouter.ai/api/v1',
      model: 'openai/gpt-4o-mini',
      match: (k) => k.startsWith('sk-or-'),
    },
    {
      vendor: 'anthropic',
      preset: '',
      labelZh: 'Anthropic (Claude)',
      labelEn: 'Anthropic (Claude)',
      url: '',
      model: '',
      unsupported: true,
      match: (k) => k.startsWith('sk-ant-'),
    },
    {
      vendor: 'openai',
      preset: 'openai',
      labelZh: 'OpenAI',
      labelEn: 'OpenAI',
      url: 'https://api.openai.com/v1',
      model: 'gpt-4o-mini',
      match: (k) => k.startsWith('sk-proj-') || k.startsWith('sk-svcacct-') || k.startsWith('sk-admin-'),
    },
    {
      vendor: 'groq',
      preset: 'custom',
      labelZh: 'Groq',
      labelEn: 'Groq',
      url: 'https://api.groq.com/openai/v1',
      model: 'llama-3.3-70b-versatile',
      match: (k) => k.startsWith('gsk_'),
    },
    {
      vendor: 'xai',
      preset: 'custom',
      labelZh: 'xAI (Grok)',
      labelEn: 'xAI (Grok)',
      url: 'https://api.x.ai/v1',
      model: 'grok-3-mini',
      match: (k) => k.startsWith('xai-'),
    },
    {
      vendor: 'perplexity',
      preset: 'custom',
      labelZh: 'Perplexity',
      labelEn: 'Perplexity',
      url: 'https://api.perplexity.ai',
      model: 'sonar',
      match: (k) => k.startsWith('pplx-'),
    },
    {
      vendor: 'cerebras',
      preset: 'custom',
      labelZh: 'Cerebras',
      labelEn: 'Cerebras',
      url: 'https://api.cerebras.ai/v1',
      model: 'llama-3.3-70b',
      match: (k) => k.startsWith('csk-'),
    },
    {
      vendor: 'fireworks',
      preset: 'custom',
      labelZh: 'Fireworks',
      labelEn: 'Fireworks',
      url: 'https://api.fireworks.ai/inference/v1',
      model: 'accounts/fireworks/models/deepseek-v3',
      match: (k) => k.startsWith('fw_'),
    },
    {
      vendor: 'zhipu',
      preset: 'custom',
      labelZh: '智谱 GLM',
      labelEn: 'Zhipu GLM',
      url: 'https://open.bigmodel.cn/api/paas/v4',
      model: 'glm-4-flash',
      match: (k) => /^[0-9a-fA-F]{32}\.[A-Za-z0-9]{16}$/.test(k),
    },
  ];

  const KNOWN_OFFICIAL_URLS = new Set([
    'https://api.openai.com/v1',
    'https://api.deepseek.com/v1',
    'https://openrouter.ai/api/v1',
    ...QA_KEY_PROFILES.map((p) => p.url).filter(Boolean),
  ].map((u) => u.replace(/\/+$/, '').toLowerCase()));

  function detectKeyProfile(rawKey) {
    const k = String(rawKey || '').trim();
    if (!k || k.startsWith('env:') || k.startsWith('keyring:')) return null;
    for (const item of QA_KEY_PROFILES) {
      if (item.match(k)) return item;
    }
    return null;
  }

  function hasUserCustomBaseUrl() {
    if (qaCurrentPreset !== 'custom') return false;
    const cur = (elInpQaBaseUrl ? elInpQaBaseUrl.value.trim() : '').replace(/\/+$/, '').toLowerCase();
    return Boolean(cur && !KNOWN_OFFICIAL_URLS.has(cur));
  }

  if (elInpQaApiKey) {
    elInpQaApiKey.addEventListener('input', () => {
      const val = elInpQaApiKey.value.trim();
      const profile = detectKeyProfile(val);
      const en = state.lang === 'en';
      if (profile && profile.unsupported) {
        if (!hasUserCustomBaseUrl()) {
          setQaDetectedTag(
            en
              ? 'Claude native API unsupported — use OpenRouter or Custom proxy'
              : '暂不支持 Claude 原生接口，建议用 OpenRouter 或 Custom 中转',
            'warn'
          );
        } else {
          setQaDetectedTag('');
        }
        return;
      }
      if (profile) {
        // 用户在 Custom 下手动填了自己的中转地址时，绝不覆盖用户配置
        if (hasUserCustomBaseUrl()) {
          setQaDetectedTag('');
          return;
        }
        const label = en ? profile.labelEn : profile.labelZh;
        const targetUrl = profile.url || '';
        const curUrl = (elInpQaBaseUrl ? elInpQaBaseUrl.value.trim() : '').replace(/\/+$/, '').toLowerCase();
        const needSwitch = qaCurrentPreset !== profile.preset || (targetUrl && curUrl !== targetUrl.toLowerCase());
        if (needSwitch) {
          const prevKey = val;
          selectQaPreset(profile.preset, false);
          if (elInpQaModel && profile.model) elInpQaModel.value = profile.model;
          if (elInpQaBaseUrl) elInpQaBaseUrl.value = targetUrl;
          elInpQaApiKey.value = prevKey;
          clearQaFetchedUI();
        }
        setQaDetectedTag(en ? `Auto-detected: ${label}` : `已自动识别为 ${label}`, 'ok');
        return;
      }
      if (!val || val.startsWith('env:') || val.startsWith('keyring:')) {
        setQaDetectedTag('');
        return;
      }
      // 通用 sk- Key（DeepSeek / 阿里云百炼 / Kimi / 硅基流动 / OpenAI 旧版）无法仅靠前缀唯一区分
      if (val.startsWith('sk-') && val.length >= 12 && (qaCurrentPreset === 'openai' || qaCurrentPreset === 'deepseek')) {
        const isHex32 = /^sk-[0-9a-f]{32}$/.test(val);
        if (isHex32 && qaCurrentPreset !== 'deepseek') {
          setQaDetectedTag(
            en
              ? 'Matches DeepSeek / DashScope — click Test to detect'
              : '常见于 DeepSeek / 阿里云百炼，点「测通」自动识别',
            'hint'
          );
        } else {
          setQaDetectedTag(
            en
              ? 'Generic sk- key — click Test to auto-detect provider'
              : '通用 sk- Key，点「测通」自动识别主流厂商',
            'hint'
          );
        }
        return;
      }
      setQaDetectedTag('');
    });
  }

  if (elPresetPills) {
    elPresetPills.addEventListener('click', (e) => {
      const btn = e.target.closest('.preset-pill');
      if (!btn) return;
      selectQaPreset(btn.dataset.preset || 'openai', true);
    });
  }
  if (elBtnQaTest) {
    elBtnQaTest.addEventListener('click', () => {
      if (elQaErrorMsg) elQaErrorMsg.textContent = '';
      setQaTestBtnState('loading');
      const payload = {
        preset: qaCurrentPreset,
        base_url: elInpQaBaseUrl ? elInpQaBaseUrl.value.trim() : '',
        api_key: elInpQaApiKey ? elInpQaApiKey.value.trim() : '',
      };
      if (bridge && bridge.testProviderConnection) {
        bridge.testProviderConnection(JSON.stringify(payload));
      } else {
        setTimeout(() => setQaTestBtnState('idle'), 300);
      }
    });
  }
  if (elQaFetchedChips) {
    elQaFetchedChips.addEventListener('click', (e) => {
      const chip = e.target.closest('.qa-model-chip');
      if (!chip) return;
      const mid = chip.dataset.modelId || '';
      if (!mid) return;
      if (elInpQaModel) elInpQaModel.value = mid;
      elQaFetchedChips.querySelectorAll('.qa-model-chip').forEach((c) => {
        c.classList.toggle('active', c === chip);
      });
    });
  }
  if (elBtnQuickAdd) {
    elBtnQuickAdd.addEventListener('click', () => {
      if (elQaErrorMsg) elQaErrorMsg.textContent = '';
      const payload = {
        preset: qaCurrentPreset,
        model_id: elInpQaModel ? elInpQaModel.value.trim() : '',
        base_url: elInpQaBaseUrl ? elInpQaBaseUrl.value.trim() : '',
        api_key: elInpQaApiKey ? elInpQaApiKey.value.trim() : '',
      };
      if (bridge && bridge.quickAddProvider) {
        bridge.quickAddProvider(JSON.stringify(payload));
      }
    });
  }
  syncQuickAddPresetUI(true);
  elBtnSaveSettings.addEventListener('click', () => {
    cancelHotkeyRecording();
    const formErr = validateSettingsForm();
    if (formErr) {
      elBtnSaveSettings.classList.remove('shake');
      void elBtnSaveSettings.offsetWidth;
      elBtnSaveSettings.classList.add('shake');
      switchSettingsPane('general');
      showToast(formErr);
      return;
    }
    if (!videoSettings.hidden) {
      for (const input of videoNumbers) {
        if (!input.value || !input.checkValidity()) {
          switchSettingsPane('general');
          input.focus();
          showToast(input.min + ' – ' + input.max);
          return;
        }
      }
    }
    const hasErr = Object.values(state.hotkeyErrors).some(Boolean)
      || new Set(Object.values(hotkeys).map(([, key]) => state[key])).size !== Object.keys(hotkeys).length;
    if (hasErr) {
      elBtnSaveSettings.classList.remove('shake');
      void elBtnSaveSettings.offsetWidth;
      elBtnSaveSettings.classList.add('shake');
      switchSettingsPane('general');
      showToast(state.lang === 'en' ? 'Fix hotkey conflict before saving' : '请先解决快捷键冲突再保存');
      return;
    }
    setSaveBtnState('loading');
    const turns = elInpHistoryTurns ? parseInt(elInpHistoryTurns.value, 10) : 6;
    const tokens = elInpMaxTokens ? parseInt(elInpMaxTokens.value, 10) : 0;
    const retentionDays = elInpRetentionDays ? parseInt(elInpRetentionDays.value, 10) : 7;
    const customGreetings = elInpGreetings
      ? elInpGreetings.value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean).slice(0, 24)
      : [];
    state.appearance.greetings = customGreetings;
    if (bridge && bridge.saveSettings) {
      bridge.saveSettings(JSON.stringify({
        system_prompt: elInpSysPrompt.value.trim(),
        assistant: cloneAssistantSettings(state.assistant),
        history_turns: isNaN(turns) ? 6 : turns,
        memory_enabled: elBtnMemoryEnabled.dataset.checked === 'true',
        max_tokens: isNaN(tokens) ? 0 : tokens,
        retention_days: isNaN(retentionDays) ? 7 : retentionDays,
        hotkey_smart: state.hotkeySmart,
        hotkey_region: state.hotkeyRegion,
        hotkey_toggle: state.hotkeyToggle,
        ...videoValues(),
        instant: elBtnInstant.dataset.checked === 'true',
        low_balance: usagePanel.threshold.valueAsNumber,
        screenshot_dir: elInpScreenshotDir.value.trim(),
        lang: state.lang || 'zh',
        theme: document.documentElement.dataset.theme === 'light' ? 'light' : 'dark',
        opacity: state.appearance.opacity,
        font_size: state.appearance.font_size,
        accent_color: state.appearance.accent_color,
        text_contrast: state.appearance.text_contrast,
        ocean_bg: state.appearance.ocean_bg,
        bg_scene: state.appearance.bg_scene,
        bg_params: cloneBgParams(state.appearance.bg_params),
        density: state.appearance.density,
        shark_count: state.appearance.shark_count,
        fish_count: state.appearance.fish_count,
        greetings: customGreetings,
        selected_model: (state.selectedModelMeta && state.selectedModelMeta.id) || state.currentModel,
        selected_model_label: (state.selectedModelMeta && state.selectedModelMeta.label) || '',
        selected_model_source: (state.selectedModelMeta && state.selectedModelMeta.source_type) || '',
        restart: false,
      }));
    } else {
      setTimeout(() => {
        setSaveBtnState('done');
        setTimeout(() => closeSettings(false), 280);
      }, 260);
    }
  });

  let composing = false;
  elInput.addEventListener('compositionstart', () => { composing = true; });
  elInput.addEventListener('compositionend', () => { composing = false; });
  window.QuickAskUI = {
    refreshUsage() { usagePanel.refresh(); },
    onUsage(id, result) { usagePanel.update(id, result); },
    onUsageChanged(provider) { usagePanel.changed(provider); },
    onResponseInfo(info) {
      const last = state.messages[state.messages.length - 1];
      if (last && last.role === 'assistant' && !last.isError) last.answerInfo = info;
      if (/^(chatgpt:|codex[:-])/.test(state.currentModel)) usagePanel.refresh(true);
    },
    canHidePopup() {
      return !(state.busy || state.compacting || composing || elInput.value.length || state.selectedText
        || state.attachedImages.length || state.attachedFiles.length || state.screenShare
        || state.recordingRole || state.historyOpen || isWindowDragging || isWindowResizing
        || !elComposerToolsPanel.hidden || document.querySelector('.open, .qa-choice-card[data-status="pending"]')
        || state.messages.some(m => m.toolSteps?.some(step => step.kind === 'diff' && step.status === 'pending')));
    },
    resumePopup() {
      ocean.resume();
      if (!elSettingsBackdrop.classList.contains('open')) elInput.focus();
    },
    initConfig(cfg) {
      if (cfg.app_version) state.appVersion = String(cfg.app_version);
      state.isFrozen = !!cfg.is_frozen;
      document.documentElement.classList.toggle('native-frame', !!cfg.native_frame);
      if (Array.isArray(cfg.personas) && cfg.personas.length) {
        state.personas = cfg.personas;
      }
      state.models = cfg.models || [];
      if (state.models.some(m => m.provider === 'chatgpt_plan')) planAction('status');
      state.currentModel = cfg.default_model || (state.models[0] && state.models[0].id) || '';
      state.keyringAvailable = !!cfg.keyring_available;
      state.keyringWarnings = Array.isArray(cfg.keyring_warnings) ? cfg.keyring_warnings : [];
      state.configPath = cfg.config_path || '';
      if (elValConfigPath) {
        elValConfigPath.textContent = state.configPath || 'config.json';
        elValConfigPath.title = state.configPath || '';
      }
      applyTheme(cfg.theme || 'dark');
      applyPinnedVisual(!!cfg.pinned);
      if (cfg.agent && typeof cfg.agent === 'object') {
        state.agentMode = !!cfg.agent.enabled;
        state.workspaceDir = String(cfg.agent.workspace_dir || '');
      }
      syncModeToggleVisuals();
      updateInputPlaceholder();
      if (cfg.settings) applySettingsToForm(cfg.settings, true);
      else renderModels();
      applyRandomGreeting(true);
      updateContextGauge();
      renderKeyringWarnings();
      if (state.keyringWarnings.length) {
        showToast(state.lang === 'en'
          ? `Keyring unavailable for: ${state.keyringWarnings.join(', ')}`
          : `部分通道密钥需重新填写：${state.keyringWarnings.join('、')}`);
      }
      if (Array.isArray(cfg.hotkey_conflicts) && cfg.hotkey_conflicts.length) {
        showToast(state.lang === 'en'
          ? `Hotkey conflict: ${cfg.hotkey_conflicts.join(', ')}`
          : `热键被占用：${cfg.hotkey_conflicts.join('、')}，请在设置中修改`);
      }
      renderUpdateCard();
    },
    onUpdateStatus(res) {
      setUpdateCheckState('idle');
      if (!res) return;
      state.updateInfo = res;
      renderUpdateCard();
      const en = state.lang === 'en';
      if (res.manual) {
        if (!res.ok) {
          showToast(res.error || (en ? 'Update check failed' : '检查更新失败'));
        } else if (res.has_update) {
          showToast(en ? `New version v${res.latest_version} available` : `发现新版本 v${res.latest_version}`);
        } else {
          showToast(en ? `Already on the latest version (v${state.appVersion})` : `当前已是最新版本（v${state.appVersion}）`);
        }
      }
    },
    onUpdateProgress(p) {
      if (!p) return;
      const pct = Math.max(0, Math.min(100, Number(p.percent) || 0));
      state.updateDownloading = true;
      if (elUpdateProgressWrap) elUpdateProgressWrap.classList.add('visible');
      if (elUpdateProgressFill) elUpdateProgressFill.style.width = `${pct}%`;
      if (elUpdateProgressText) elUpdateProgressText.textContent = `${pct}%`;
      renderUpdateCard();
    },
    onUpdateInstallResult(res) {
      state.updateDownloading = false;
      if (!res) {
        renderUpdateCard();
        return;
      }
      if (!res.ok) {
        if (elUpdateProgressWrap) elUpdateProgressWrap.classList.remove('visible');
        if (elUpdateErrorMsg) elUpdateErrorMsg.textContent = res.error || (state.lang === 'en' ? 'Update failed' : '更新失败');
        renderUpdateCard();
        return;
      }
      if (res.message) showToast(res.message);
      if (!res.restarting) {
        if (elUpdateProgressWrap) elUpdateProgressWrap.classList.remove('visible');
      }
      renderUpdateCard();
    },
    onDisplayMetricsChanged() {
      if (ocean) {
        if (typeof ocean.resize === 'function') ocean.resize();
        if (state.appearance.ocean_bg && typeof ocean.resume === 'function') ocean.resume();
      }
    },
    onScreenshotDirPicked(dirPath) {
      if (dirPath) {
        elInpScreenshotDir.value = dirPath;
        validateSettingsForm();
      }
    },
    onHotkeyTested(res) {
      if (!res) return;
      const role = res.role || 'hotkey_region';
      if (res.ok) {
        state[hotkeys[role][1]] = res.normalized;
        setHotkeyButtonValue(role, res.normalized);
        delete state.hotkeyErrors[role];
      } else {
        state.hotkeyErrors[role] = res.error || (state.lang === 'en' ? 'Hotkey unavailable' : '快捷键不可用');
      }
      renderHotkeyErrors();
    },
    onSettingsSaveError(err) {
      setSaveBtnState('idle');
      elBtnSaveSettings.classList.remove('shake');
      void elBtnSaveSettings.offsetWidth;
      elBtnSaveSettings.classList.add('shake');
      if (err && err.field) {
        state.hotkeyErrors[err.field] = err.message || '保存失败';
        renderHotkeyErrors();
        switchSettingsPane('general');
      }
      showToast((err && err.message) || (state.lang === 'en' ? 'Save failed' : '保存失败'));
    },
    onSettingsSaved(s) {
      if (s && Array.isArray(s.models)) {
        state.models = s.models;
      }
      if (s && s.default_model) {
        state.currentModel = s.default_model;
      }
      state.selectedModelMeta = null;
      applySettingsToForm(s, true);
      renderModels();
      setSaveBtnState('done');
      if (!s || !s.restarting) {
        setTimeout(() => {
          closeSettings(false);
          setSaveBtnState('idle');
        }, 320);
      }
    },
    onQuickAddProviderResult(res) {
      if (!res) return;
      if (!res.ok) {
        if (elQaErrorMsg) elQaErrorMsg.textContent = res.error || (state.lang === 'en' ? 'Failed to add provider' : '添加失败');
        return;
      }
      if (elQaErrorMsg) elQaErrorMsg.textContent = '';
      if (elInpQaApiKey) elInpQaApiKey.value = '';
      setQaDetectedTag('');
      clearQaFetchedUI();
      if (Array.isArray(res.models)) state.models = res.models;
      if (res.default_model) state.currentModel = res.default_model;
      if (state.savedSettings) state.savedSettings.currentModel = state.currentModel;
      renderModels();
      showToast(res.message || (state.lang === 'en' ? 'Provider added' : '模型通道已添加'));
    },
    onProviderTested(res) {
      if (!res) {
        setQaTestBtnState('idle');
        return;
      }
      if (!res.ok) {
        setQaTestBtnState('idle');
        if (elQaFetchedBox) elQaFetchedBox.classList.remove('visible');
        if (elQaErrorMsg) elQaErrorMsg.textContent = res.error || (state.lang === 'en' ? 'Connection failed' : '连接测试失败');
        return;
      }
      setQaTestBtnState('ok');
      if (elQaErrorMsg) elQaErrorMsg.textContent = '';
      const en = state.lang === 'en';
      const targetPreset = res.detected_preset || qaCurrentPreset;
      const targetUrl = typeof res.detected_base_url === 'string'
        ? res.detected_base_url
        : ((QA_PRESETS[targetPreset] && QA_PRESETS[targetPreset].url) || '');
      const curUrl = elInpQaBaseUrl ? elInpQaBaseUrl.value.trim() : '';
      const didSwitch = targetPreset !== qaCurrentPreset
        || (targetUrl && targetUrl.replace(/\/+$/, '').toLowerCase() !== curUrl.replace(/\/+$/, '').toLowerCase());
      if (didSwitch) {
        const keepKey = elInpQaApiKey ? elInpQaApiKey.value : '';
        selectQaPreset(targetPreset, false);
        if (elInpQaBaseUrl) elInpQaBaseUrl.value = targetUrl;
        if (elInpQaApiKey) elInpQaApiKey.value = keepKey;
      }
      if (res.detected_label && (didSwitch || (elQaDetectedTag && elQaDetectedTag.classList.contains('hint')))) {
        setQaDetectedTag(
          en ? `Auto-detected: ${res.detected_label}` : `已自动识别为 ${res.detected_label}`,
          'ok'
        );
      }
      const list = Array.isArray(res.models) ? res.models : [];
      if (res.recommended_id && elInpQaModel) {
        elInpQaModel.value = res.recommended_id;
      }
      if (elQaFetchedStatus) elQaFetchedStatus.textContent = res.message || '';
      if (elQaFetchedChips) {
        const curVal = elInpQaModel ? elInpQaModel.value.trim() : '';
        elQaFetchedChips.innerHTML = list.map((m) => `
          <button class="qa-model-chip ${m.id === curVal ? 'active' : ''}" type="button" data-model-id="${escapeHtml(m.id)}">${escapeHtml(m.id)}</button>
        `).join('');
      }
      if (elQaFetchedBox) elQaFetchedBox.classList.add('visible');
      if (res.message) showToast(res.message);
    },
    onHistoryList(res) {
      renderHistoryList((res && res.items) || []);
    },
    onCompactResult(result) {
      if (!result || result.id !== state.sessionId || !state.compacting) return;
      setBusy(false);
      setStepProgress(-1, false);
      if (result.error) {
        showToast(result.error);
        return;
      }
      state.compaction = result.compaction;
      updateContextGauge();
      showToast(I18N[state.lang].compact_saved);
    },
    onHistoryLoaded(sess) {
      if (!sess || !Array.isArray(sess.messages)) return;
      if (bridge) bridge.stopGeneration();
      state.sessionId = sess.id || generateSessionId();
      state.compaction = sess.compaction && sess.compaction.summary ? sess.compaction : null;
      state.messages = sess.messages.map((m) => ({
        role: m.role,
        text: m.text || '',
        historyText: m.historyText || '',
        ctxSummary: m.ctxSummary || '',
        isError: !!m.isError,
        thoughtSec: m.thoughtSec || '',
        answerInfo: m.answerInfo,
        restored: true,
        choiceCards: Array.isArray(m.choiceCards)
          ? m.choiceCards.filter(c => c && (c.status === 'submitted' || c.status === 'skipped'))
          : [],
      }));
      state.selectedText = '';
      state.attachedImages = [];
      state.attachedFiles = [];
      state.source = sess.source || '桌面';
      state.userScrolledUp = false;
      setBusy(false);
      setStepProgress(-1, false);
      updateSourceDisplay(state.source);
      renderContext();
      renderChat(true);
      elInput.focus();
    },
    onHistoryDeleted(res) {
      if (!res) return;
      deletingSessions.delete(res.id);
      if (!res.ok) {
        showToast(state.lang === 'en' ? 'Could not delete conversation' : '删除对话失败');
        return;
      }
      forgetCurrentSession(res.id);
      state.historyItems = state.historyItems.filter((it) => it.id !== res.id);
      renderHistoryList(state.historyItems);
    },
    onHistoryCleared(res) {
      const id = clearingSession;
      clearingSession = null;
      if (!res || !res.ok) {
        showToast(state.lang === 'en' ? 'Could not clear history' : '清空历史失败，请重试');
        return;
      }
      forgetCurrentSession(id);
      state.historyItems = [];
      renderHistoryList([]);
      showToast(state.lang === 'en' ? 'History cleared' : '已清空历史对话');
    },
    onChatGPTPlan: updatePlan,
    onCodexEfforts(data) { codexEfforts = data; renderReasoning(); },
    onScannedModelsApplied(res) {
      if (!res) return;
      if (!res.ok) {
        const btn = document.getElementById('btnAdaptAllModels');
        if (btn) btn.classList.remove('is-busy');
        showToast(res.error || (state.lang === 'en' ? 'Auto-adapt failed' : '一键适配失败'));
        return;
      }
      if (Array.isArray(res.models)) state.models = res.models;
      if (res.default_model) state.currentModel = res.default_model;
      state.selectedModelMeta = null;
      if (state.savedSettings) state.savedSettings.currentModel = state.currentModel;
      renderModels();
      if (state.lastScan && Array.isArray(state.lastScan.models)) {
        const readyIds = new Set(state.models.map((m) => m.id));
        state.lastScan.models = state.lastScan.models.map((m) => (
          readyIds.has(m.id)
            ? Object.assign({}, m, { configured: true, auto_adaptable: false })
            : m
        ));
        state.lastScan.configured_count = state.lastScan.models.filter((m) => m.configured).length;
        state.lastScan.adaptable_count = state.lastScan.models.filter((m) => !m.configured && m.auto_adaptable).length;
        renderScannedModels(state.lastScan);
      }
      if (res.message) showToast(res.message);
    },
    onAutoStartUpdated(res) {
      if (!res) return;
      applyAutoStartVisual(!!res.enabled);
      if (state.savedSettings) state.savedSettings.auto_start = !!res.enabled;
      if (res.message) showToast(res.message);
    },
    onModelRemoved(res) {
      if (!res) return;
      if (!res.ok) {
        showToast(res.error || (state.lang === 'en' ? 'Failed to remove model' : '删除模型失败'));
        return;
      }
      if (Array.isArray(res.models)) state.models = res.models;
      state.currentModel = res.default_model || (state.models[0] && state.models[0].id) || '';
      if (state.savedSettings) state.savedSettings.currentModel = state.currentModel;
      renderModels();
      if (state.lastScan && Array.isArray(state.lastScan.models)) {
        const readyIds = new Set(state.models.map((m) => m.id));
        state.lastScan.models = state.lastScan.models.map((m) => (
          m.id === res.removed_id
            ? Object.assign({}, m, { configured: false, auto_adaptable: isAutoAdaptableSource(m) })
            : Object.assign({}, m, { configured: readyIds.has(m.id) })
        ));
        renderScannedModels(state.lastScan);
      }
      if (res.message) showToast(res.message);
    },
    setFileDropActive(active) {
      elShell.classList.toggle('drop-active', !!active);
    },
    onLocalFilesAttached(payload) {
      if (!payload) return;
      const incomingImages = Array.isArray(payload.images) && payload.images.length
        ? payload.images
        : (payload.image && payload.image.path ? [payload.image] : []);
      const addedImgs = addAttachedImages(incomingImages, false);
      let addedFiles = 0;
      if (Array.isArray(payload.files) && payload.files.length) {
        const existing = new Set(state.attachedFiles.map((f) => f.path));
        for (const f of payload.files) {
          if (!existing.has(f.path)) {
            state.attachedFiles.push(f);
            existing.add(f.path);
            addedFiles += 1;
          }
        }
      }
      renderContext(true);
      if (Array.isArray(payload.errors) && payload.errors.length) {
        showToast(payload.errors[0]);
      } else if (addedImgs > 0 || addedFiles > 0) {
        const en = state.lang === 'en';
        if (addedImgs > 0 && addedFiles === 0) {
          showToast(en
            ? `Added ${addedImgs} image(s) (${state.attachedImages.length}/${MAX_ATTACHED_IMAGES})`
            : `已添加 ${addedImgs} 张图片（共 ${state.attachedImages.length} 张）`);
        } else {
          const cnt = addedImgs + addedFiles;
          showToast(en ? `Attached ${cnt} item(s)` : `已附加 ${cnt} 项本地内容`);
        }
      }
    },
    onNetworkSilentUpdate(net) {
      applyNetworkHealth(net);
      if (state.savedSettings && net) {
        state.savedSettings.has_proxy = net.has_proxy;
        state.savedSettings.proxy_type = net.proxy_type;
        state.savedSettings.proxy_label = net.label;
        state.savedSettings.net_score = net.score;
      }
    },
    onNetworkEvaluated(net) {
      applyNetworkHealth(net);
      const label = formatNetLabelForLang(net && net.label, state.lang === 'en');
      showToast(state.lang === 'en' ? `Network: ${label} (${net.score}/100)` : `网络评估：${label}（${net.score}/100）`);
    },
    onModelsScanned(res) {
      const elapsed = performance.now() - scanStartedAt;
      const wait = Math.max(0, 420 - elapsed);
      setTimeout(() => {
        elBtnScanModels.classList.remove('is-scanning');
        if (elScanBtnText) elScanBtnText.textContent = I18N[state.lang || 'zh'].scan_btn;
        renderScannedModels(res);
        if (elScanResultBox && elScanResultBox.scrollIntoView) {
          requestAnimationFrame(() => elScanResultBox.scrollIntoView({ behavior: 'smooth', block: 'nearest' }));
        }
      }, wait);
    },
    openContext(data) {
      ocean.resume();
      // Qt 唤起时可能已显示上一帧，不再把整个窗口重置成透明。
      if (elSettingsBackdrop.classList.contains('open')) {
        closeSettings(true);
      }
      if (state.historyOpen) closeHistoryDrawer();
      state.source = data.source || '桌面';
      updateSourceDisplay(state.source);
      if (data.reset_chat) {
        if (state.busy || state.compacting) stopCurrentGeneration(false);
        persistCurrentSession();
        state.sessionId = generateSessionId();
        state.compaction = null;
        state.messages = [];
        state.codeBlocksByMsg = [];
        state.attachedImages = [];
        state.attachedFiles = [];
        state.selectedText = data.selected_text || '';
        state.userScrolledUp = false;
        setBusy(false);
        setStepProgress(-1, false);
        applyRandomGreeting(true);
      } else if (data.selected_text) {
        state.selectedText = data.selected_text;
      }

      const incomingImgs = [];
      if (Array.isArray(data.images) && data.images.length) {
        for (let i = 0; i < data.images.length; i++) {
          const item = data.images[i];
          if (item && item.path) {
            incomingImgs.push({
              path: item.path,
              name: item.name || item.path.split(/[\\/]/).pop() || 'screenshot.png',
              data_url: item.data_url || '',
              dim: item.dim || '',
            });
          }
        }
      } else if (data.image_path) {
        incomingImgs.push({
          path: data.image_path,
          name: data.image_name || data.image_path.split(/[\\/]/).pop() || 'screenshot.png',
          data_url: data.image_data_url || '',
          dim: data.image_dim || '',
        });
      }
      if (incomingImgs.length) {
        const prevLen = state.attachedImages.length;
        const added = addAttachedImages(incomingImgs, !data.append_image && !!data.reset_chat);
        if (data.append_image && added > 0 && prevLen > 0) {
          showToast(state.lang === 'en'
            ? `Added image #${state.attachedImages.length}`
            : `已追加第 ${state.attachedImages.length} 张截图`);
        } else if (data.append_image && added === 0 && state.attachedImages.length >= MAX_ATTACHED_IMAGES) {
          showToast(state.lang === 'en'
            ? `Max ${MAX_ATTACHED_IMAGES} images reached`
            : `单轮最多附带 ${MAX_ATTACHED_IMAGES} 张图片`);
        }
      }
      // 仅恢复窗口时保留现有消息、选区、附件和滚动位置。
      if (data.reset_chat || data.selected_text || incomingImgs.length) {
        renderContext(!!data.append_image);
      }
      if (data.reset_chat) renderChat();
      setTimeout(() => elInput.focus(), 40);
    },
    onPopupHidden() {
      usagePanel.close();
      commitTheme();
      cancelHotkeyRecording();
      persistCurrentSession();
      ocean.pause();
      if (state.busy) {
        setBusy(false);
        setStepProgress(-1, false);
        renderChat();
      }
    },
    onWorkspaceDirChanged(dirPath) {
      state.workspaceDir = String(dirPath || '');
      syncModeToggleVisuals();
      updateInputPlaceholder();
      if (state.workspaceDir) {
        const folderName = state.workspaceDir.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || state.workspaceDir;
        showToast(state.lang === 'en' ? `Workspace: ${folderName}` : `已授权工作区：${folderName}`);
      }
    },
    onToolEvent(ev) {
      if (!ev || !ev.call_id) return;
      const msgIdx = ensureActiveAssistantMessage();
      const msg = state.messages[msgIdx];
      const steps = msg.toolSteps || (msg.toolSteps = []);
      let existing = steps.find((s) => s.call_id === ev.call_id);
      if (existing) {
        existing.status = ev.status || existing.status;
        if (ev.summary) existing.summary = ev.summary;
        if (ev.duration_ms !== undefined) existing.duration_ms = ev.duration_ms;
        if (ev.undo_id) existing.undo_id = ev.undo_id;
        if (ev.added !== undefined) existing.added = ev.added;
        if (ev.removed !== undefined) existing.removed = ev.removed;
      } else {
        steps.push({
          kind: 'pill',
          call_id: ev.call_id,
          tool: ev.tool || 'tool',
          level: ev.level || 'L1',
          status: ev.status || 'running',
          path: ev.path || '',
          summary: ev.summary || '',
          duration_ms: ev.duration_ms,
        });
      }
      refreshToolStepsDomForIndex(msgIdx);
    },
    onToolApprovalRequested(req) {
      if (!req || !req.call_id) return;
      const msgIdx = ensureActiveAssistantMessage();
      const msg = state.messages[msgIdx];
      const steps = msg.toolSteps || (msg.toolSteps = []);
      let existing = steps.find((s) => s.call_id === req.call_id);
      if (!existing) {
        steps.push({
          kind: 'diff',
          call_id: req.call_id,
          tool: req.tool || 'patch_file',
          path: req.path || '',
          is_new: !!req.is_new,
          diff: req.diff || '',
          added: Number(req.added || 0),
          removed: Number(req.removed || 0),
          status: 'pending',
        });
      }
      refreshToolStepsDomForIndex(msgIdx);
    },
    onQuestionRequested(req) {
      if (!req || !req.call_id || !Array.isArray(req.questions) || !req.questions.length) return;
      const msgIdx = ensureActiveAssistantMessage();
      const msg = state.messages[msgIdx];
      const cards = msg.choiceCards || (msg.choiceCards = []);
      let existing = cards.find((c) => c && c.call_id === req.call_id);
      if (!existing) {
        cards.push(createChoiceCardModel({
          id: `tool_${req.call_id}`,
          callId: req.call_id,
          mode: 'tool',
          questions: req.questions,
        }));
      }
      refreshChoiceCardsDomForIndex(msgIdx);
    },
    onToolUndoResult(res) {
      if (!res) return;
      if (!res.ok) {
        showToast(res.error || (state.lang === 'en' ? 'Undo failed' : '撤销失败'));
        return;
      }
      const cid = res.call_id || '';
      for (let i = state.messages.length - 1; i >= 0; i--) {
        const steps = state.messages[i] && state.messages[i].toolSteps;
        if (!Array.isArray(steps)) continue;
        const st = steps.find((s) => s.call_id === cid || s.undo_id === cid);
        if (st) {
          st.status = 'undone';
          refreshToolStepsDomForIndex(i);
          break;
        }
      }
      if (res.message) showToast(res.message);
    },
    setStep(stepIdx, visible) { setStepProgress(stepIdx, visible); },
    appendDelta(delta) {
      if (!state.busy) return;
      const last = state.messages[state.messages.length - 1];
      if (!last || last.role !== 'assistant' || last.isError) {
        const thoughtSec = state.thinkStartedAt
          ? Math.max(0.1, (performance.now() - state.thinkStartedAt) / 1000).toFixed(1)
          : '';
        setStepProgress(2, true);
        state.messages.push({ role: 'assistant', text: '', thoughtSec });
      } else {
        setStepProgress(2, true);
      }
      state.messages[state.messages.length - 1].text += delta;
      scheduleStreamRender();
    },
    appendError(errorText) {
      if (!state.busy) return;
      setStepProgress(-1, false);
      const msg = (errorText || '').trim();
      if (!msg) return;
      state.messages.push({ role: 'assistant', text: msg, isError: true });
      renderChat();
    },
    finishStream(toastMsg) {
      if (!state.busy) return;
      setBusy(false);
      setStepProgress(-1, false);
      renderChat();
      const last = state.messages[state.messages.length - 1];
      if (last?.answerInfo) usagePanel.showAnswer(elChat.lastElementChild, last.answerInfo);
      persistCurrentSession();
      if (toastMsg) showToast(toastMsg);
    },
    toast(msg) { showToast(msg); },
    openSettings(pane) {
      openSettings(pane === 'models' || pane === 'appearance' ? pane : 'general');
    },
    endDragVisual() {
      isWindowDragging = false;
      elTopbar.classList.remove('dragging');
      document.body.classList.remove('is-dragging');
    },
    endResizeVisual() {
      isWindowResizing = false;
      document.body.classList.remove('is-resizing');
      if (ocean) {
        if (typeof ocean.resize === 'function') ocean.resize();
        if (state.appearance.ocean_bg && typeof ocean.resume === 'function') ocean.resume();
      }
    },
    getOceanMetrics() {
      if (ocean && typeof ocean.getMetrics === 'function') return ocean.getMetrics();
      return {
        scene: state.appearance.bg_scene || 'ascii',
        time: ocean ? ocean.time : 0,
        frames: ocean ? ocean.frameCount : 0
      };
    },
    setBackgroundScenePreview(sceneId, params) {
      syncBackgroundSceneUI(sceneId, params || state.appearance.bg_params, false);
    }
  };

  if (typeof QWebChannel !== 'undefined' && typeof qt !== 'undefined') {
    new QWebChannel(qt.webChannelTransport, (channel) => {
      bridge = channel.objects.bridge;
      bridge.onReady();
    });
  }
})();

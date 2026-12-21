/* Provider usage and evidence displayed separately from the streamed Markdown. */
window.QuickAskUsage = function (state, getBridge) {
  'use strict';
  const byId = id => document.getElementById(id);
  const button = byId('btnUsage');
  const panel = byId('usagePanel');
  const details = byId('usageDetails');
  const reload = byId('btnRefreshUsage');
  const portal = byId('btnUsagePortal');
  const threshold = byId('inpLowBalance');
  const current = () => state.models.find(m => m.id === state.currentModel);
  const t = (zh, en) => state.lang === 'en' ? en : zh;
  const isPlan = () => ['chatgpt_plan', 'codex_cli'].includes(current()?.provider_type);
  let activeId;
  setInterval(() => {
    if (!document.hidden && isPlan() && !state.busy && !reload.disabled) refresh();
  }, 90000);

  function setIndicator(label) {
    const compact = current()?.service === 'gemini';
    const description = compact ? t('查看本机用量', 'View local usage') + ' · ' + label : label;
    button.dataset.tip = description;
    button.setAttribute('aria-label', description);
    if (!compact) {
      button.textContent = label;
    } else if (!button.querySelector('svg')) {
      button.innerHTML = '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><path d="M3 13V9M8 13V3M13 13V6"/></svg>';
    }
  }

  function close() {
    if (panel.hidden) return false;
    if (panel.contains(document.activeElement)) button.focus();
    panel.hidden = true;
    panel.classList.remove('open');
    button.setAttribute('aria-expanded', 'false');
    return true;
  }
  function refresh(force = false) {
    const m = current();
    button.hidden = !m?.service && !isPlan();
    button.classList.toggle('plan-quota', isPlan());
    byId('composerHints').classList.toggle('has-quota', isPlan());
    if (button.hidden || m.id !== activeId) {
      close();
      activeId = m?.id;
      details.textContent = t('查询中…', 'Loading…');
      setIndicator(details.textContent);
      button.classList.remove('low');
    }
    if (button.hidden) return;
    portal.hidden = m.service !== 'gemini' && !isPlan();
    portal.textContent = isPlan() ? t('管理用量', 'Manage usage') : 'AI Studio';
    const b = getBridge();
    if (!b) return;
    reload.disabled = true;
    b.requestUsage(m.id, force);
  }
  button.addEventListener('click', () => {
    if (close()) return;
    panel.hidden = false;
    panel.classList.add('open');
    button.setAttribute('aria-expanded', 'true');
    refresh();
  });
  document.addEventListener('pointerdown', e => {
    if (!panel.contains(e.target) && !button.contains(e.target)) close();
  }, true);
  reload.addEventListener('click', () => refresh(true));
  portal.addEventListener('click', () => {
    if (isPlan()) getBridge()?.chatGPTPlan('usage');
    else getBridge()?.openSource('https://aistudio.google.com/usage');
  });

  function update(id, result) {
    if (id !== state.currentModel || id !== activeId) return;
    reload.disabled = false;
    const lines = [];
    let low = false;
    if (isPlan()) {
      const windows = result?.windows || {};
      const labels = [];
      lines.push(t('Codex 账号 · 剩余额度', 'Codex account · Remaining'));
      for (const [key, title, brief] of [['five', t('5 小时', '5 hours'), '5h'], ['week', t('每周', 'Weekly'), t('周', '7d')]]) {
        const w = windows[key];
        const valid = Number.isFinite(w?.left);
        const value = valid ? w.left + '%' : '—';
        labels.push(brief + ' ' + value);
        low = low || (valid && w.left <= 10);
        const reset = w?.reset ? new Date(w.reset * 1000).toLocaleString(t('zh-CN', 'en-US'), {
          month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false
        }) : '';
        lines.push(title + '  ' + value + (reset ? '  ·  ' + reset + t(' 重置', ' reset') : ''));
      }
      if (result?.updated) lines.push(t('更新于 ', 'Updated ') + result.updated);
      else lines.push(t('暂时无法读取，请稍后刷新。', 'Unavailable. Try refreshing later.'));
      if (current()?.provider_type === 'chatgpt_plan') {
        lines.push(t('直连额度请在 ChatGPT 中查看。', 'From local Codex. Check ChatGPT for direct plan usage.'));
      }
      setIndicator(result?.updated ? 'Codex ' + labels.join(' · ') : t('查看额度', 'Usage'));
      if (result?.updated) {
        const compact = document.createElement('span');
        compact.className = 'quota-short';
        compact.textContent = t('额度', 'Limits');
        const full = document.createElement('span');
        full.className = 'quota-long';
        full.textContent = button.textContent;
        button.textContent = '';
        button.append(full, compact);
      }
      button.dataset.tip = lines.slice(0, 3).join(' · ');
      button.setAttribute('aria-label', button.dataset.tip);
    } else if (result?.balances?.length) {
      const amount = row => (row.currency === 'CNY' ? '¥' : '$') + row.total_balance;
      setIndicator((result.failed ? t('旧 ', 'Old ') : '') + amount(result.balances[0]));
      if (result.failed) lines.push(t('刷新失败，以下为上次余额', 'Refresh failed · last known balance'));
      if (!result.available) lines.push(t('账户不可用', 'Account unavailable'));
      for (const row of result.balances) {
        const below = threshold.valueAsNumber > 0 && Number(row.total_balance) < threshold.valueAsNumber;
        low = low || below || !result.available;
        lines.push(`DeepSeek · ${row.currency} ${amount(row)}${below ? t(' · 余额偏低', ' · Low') : ''}`);
        lines.push(`${t('充值', 'Top-ups')} ${row.topped_up_balance} · ${t('赠送', 'Grants')} ${row.granted_balance}`);
      }
      lines.push(`${t('更新于', 'Updated')} ${result.updated}`);
    } else if (result?.today && result.all) {
      const format = row => {
        let s = `${row.requests} ${t('次', 'requests')}`;
        if (row.reported) s += ` · ${row.tokens.toLocaleString()} tokens`;
        if (row.reported < row.requests) s += ` (${row.requests - row.reported} ${t('次未返回用量', 'unreported')})`;
        return s;
      };
      const today = result.today.requests ? `${t('今日', 'Today')} ${format(result.today)}`
        : t('今天还没有请求', 'No requests today');
      setIndicator(today);
      lines.push(t('Gemini · 本机当前通道用量', 'Gemini · Local provider usage'),
        today, `${t('累计', 'Total')} ${format(result.all)}`,
        t('账户配额请在 AI Studio 查看', 'Check account limits in AI Studio'));
    } else {
      setIndicator(t('查询失败', 'Unavailable'));
      lines.push(t('无法获取数据，请稍后刷新', 'Usage unavailable. Try refreshing later.'));
    }
    details.textContent = lines.join('\n');
    button.classList.toggle('low', low);
    if (result?.balances?.length) button.dataset.tip = lines[0];
  }

  function syncSearch(btn, pill, label) {
    const service = current()?.service;
    const enabled = !state.agentMode && !!service;
    if (!enabled) state.webSearch = false;
    btn.disabled = !enabled;
    btn.dataset.active = String(state.webSearch);
    btn.setAttribute('aria-pressed', String(state.webSearch));
    const unsupported = state.agentMode ? t('Agent 模式不可用', 'Unavailable in Agent mode')
      : t('仅支持 DeepSeek 和 Gemini 直连', 'Direct DeepSeek or Gemini only');
    const name = service === 'deepseek' ? t('联网搜索 · 单独计费', 'Web search · billed separately')
      : t('联网搜索 · Google', 'Google Search');
    byId('toolSearchLabel').textContent = enabled ? name : t('联网搜索 · 不可用', 'Web search · unavailable');
    btn.dataset.tip = enabled ? name : unsupported;
    btn.setAttribute('aria-label', btn.dataset.tip);
    label.textContent = service === 'deepseek' ? t('搜索本次输入 · 单独计费', 'Search input · billed separately')
      : t('请求 Google 搜索', 'Request Google Search');
    pill.classList.toggle('visible', state.webSearch);
  }
  function validQuery(text, notify) {
    if (!state.webSearch || current()?.service !== 'deepseek' || (text && [...text].length <= 128)) return true;
    notify(t('DeepSeek 搜索需要输入 1–128 个字符，可关闭搜索后发送', 'Enter 1–128 characters or turn off DeepSeek search.'));
    return false;
  }
  function showAnswer(row, info) {
    if (!row || row.querySelector('.answer-info')) return;
    const sources = Array.isArray(info.sources) ? info.sources : [];
    const meta = document.createElement(sources.length || info.timing ? 'details' : 'div');
    meta.className = 'answer-info';
    const heading = document.createElement(sources.length || info.timing ? 'summary' : 'span');
    const parts = [info.model];
    if (Number.isInteger(info.usage?.total)) parts.push(`${info.usage.total.toLocaleString()} tokens`);
    if (sources.length) parts.push(t(`${sources.length} 条来源`, `${sources.length} sources`));
    else if (info.mode === 'no_sources') parts.push(t('未返回来源，内容未经核实', 'No sources returned · unverified'));
    else parts.push(t('未请求搜索', 'Search off'));
    heading.textContent = parts.join(' · ');
    if (info.timing) {
      const { prepare, headers, stream } = info.timing;
      parts.push(t('耗时详情', 'Timing'));
      heading.textContent = parts.join(' · ');
      const note = document.createElement('div');
      note.textContent = [
        t('处理输入', 'Input') + ' ' + prepare + 's',
        t('认证及等待响应头', 'Auth and response headers') + ' ' + headers + 's',
        t('响应头至首字', 'Headers to first text') + ' ' + stream + 's'
      ].join(' · ');
      meta.appendChild(note);
    }
    meta.insertBefore(heading, meta.firstChild);
    sources.forEach((src, i) => {
      let host;
      try {
        const u = new URL(src.url);
        if (u.protocol !== 'http:' && u.protocol !== 'https:') return;
        host = u.hostname;
      } catch { return; }
      const link = document.createElement('button');
      link.type = 'button';
      link.textContent = `[${i + 1}] ${src.title} · ${host}`;
      link.addEventListener('click', () => getBridge()?.openSource(src.url));
      meta.appendChild(link);
      if (src.quote) {
        const quote = document.createElement('div');
        quote.textContent = src.quote;
        meta.appendChild(quote);
      }
    });
    row.insertBefore(meta, row.querySelector('.msg-actions'));
  }
  function changed(provider) {
    if (current()?.provider === provider) refresh();
  }
  return { threshold, refresh, update, changed, close, syncSearch, validQuery, showAnswer };
};

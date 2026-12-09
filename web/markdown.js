/* QuickAsk Markdown & Code Highlighting Engine (Zero-dependency, Chrome 83 compatible) */
(() => {
  'use strict';

  function escapeHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function escapeAttr(s) {
    return escapeHtml(s);
  }

  // 分离单双引号防 "it's" 错位；# 注释避开 #fff / #3B82F6 等十六进制颜色值
  const TOKEN_RE = /(#(?![0-9a-fA-F]{3,8}\b).*$|\/\/.*$)|("(?:\\.|[^\\"\n])*"|'(?:\\.|[^\\'\n])*')|\b(def|return|import|from|class|if|else|elif|for|in|while|try|except|finally|with|as|async|await|const|let|var|function|export|default|type|interface|fn|pub|lambda|pass|break|continue|new|throw|catch|switch|case)\b|\b(True|False|None|true|false|null|undefined|-?\d+(?:\.\d+)?)\b|\b(int|float|bool|str|list|dict|tuple|set|round|len|range|print|Optional|Any|Promise|Array|Record|Map|Set)\b|(->|<=|>=|===|!==|==|!=|=>)/gm;

  function highlightCode(raw) {
    let out = '';
    let last = 0;
    TOKEN_RE.lastIndex = 0;
    let m;
    while ((m = TOKEN_RE.exec(raw)) !== null) {
      if (m.index > last) out += escapeHtml(raw.slice(last, m.index));
      const tok = escapeHtml(m[0]);
      if (m[1]) out += `<span class="tok-com">${tok}</span>`;
      else if (m[2]) out += `<span class="tok-str">${tok}</span>`;
      else if (m[3]) out += `<span class="tok-kw">${tok}</span>`;
      else if (m[4]) out += `<span class="tok-num">${tok}</span>`;
      else if (m[5]) out += `<span class="tok-fn">${tok}</span>`;
      else if (m[6]) out += `<span class="tok-op">${tok}</span>`;
      else out += tok;
      last = TOKEN_RE.lastIndex;
    }
    if (last < raw.length) out += escapeHtml(raw.slice(last));
    return out;
  }

  function formatInline(s) {
    const raw = String(s == null ? '' : s).replace(/\u0000/g, '');
    // 1. 先提取行内代码占位，保护内部 `*` / `[` / 网址不被误解析
    const codes = [];
    let safe = raw.replace(/`([^`]+)`/g, (_m, code) => {
      const idx = codes.length;
      codes.push(`<code class="inline">${escapeHtml(code)}</code>`);
      return `\u0000CODE${idx}\u0000`;
    });

    // 2. 安全 Markdown 链接：仅放行 http:// 与 https:// 协议，先提取再单次转义避免 URL 中 & 被双重转义
    const links = [];
    safe = safe.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)\u0000]+)\)/g, (_m, label, url) => {
      const idx = links.length;
      links.push(`<a class="md-link" href="${escapeAttr(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(label)}</a>`);
      return `\u0000LINK${idx}\u0000`;
    });

    // 3. 裸网址自动识别（http:// / https://）：自动上强调色并可点击，安全剥离末尾标点
    safe = safe.replace(/(https?:\/\/[^\s<>"'\u0000\u3000\uFF00-\uFFEF\u4E00-\u9FFF]+)/g, (rawUrl) => {
      let url = rawUrl;
      let trail = '';
      while (url.length > 8 && /[.,;:!?)]$/.test(url)) {
        const ch = url.slice(-1);
        if (ch === ')' && (url.match(/\(/g) || []).length >= (url.match(/\)/g) || []).length) {
          break;
        }
        trail = ch + trail;
        url = url.slice(0, -1);
      }
      const idx = links.length;
      const safeUrl = escapeAttr(url);
      links.push(`<a class="md-link" href="${safeUrl}" target="_blank" rel="noopener noreferrer">${safeUrl}</a>`);
      return `\u0000LINK${idx}\u0000${trail}`;
    });

    // 4. 统一转义剩余普通文本（占位符不含 HTML 特殊字符，不受影响）
    safe = escapeHtml(safe);

    // 5. 加粗与斜体
    safe = safe.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    safe = safe.replace(/(^|[^\w*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');

    safe = safe.replace(/\u0000LINK(\d+)\u0000/g, (_m, i) => links[Number(i)] || '');
    return safe.replace(/\u0000CODE(\d+)\u0000/g, (_m, i) => codes[Number(i)] || '');
  }

  function buildCodeCardHtml(lang, raw, msgIdx, codeOut) {
    const codeIdx = codeOut.length;
    codeOut.push(raw);
    return `
      <div class="code-card">
        <div class="code-head">
          <span>${escapeHtml((lang || 'code').trim().toLowerCase())}</span>
          <button class="copy-btn" data-msg-idx="${msgIdx}" data-code-idx="${codeIdx}">
            <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
              <rect x="9" y="9" width="13" height="13" rx="2"/>
              <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>
            </svg>
            <span>COPY</span>
          </button>
        </div>
        <div class="code-body">${highlightCode(raw)}</div>
      </div>`;
  }

  function parseTableCells(line) {
    let s = String(line == null ? '' : line).trim();
    if (s.startsWith('|')) s = s.slice(1);
    if (s.endsWith('|')) {
      let bs = 0;
      for (let k = s.length - 2; k >= 0 && s[k] === '\\'; k--) bs += 1;
      if (bs % 2 === 0) s = s.slice(0, -1);
    }
    const cells = [];
    let cur = '';
    let codeTicks = 0;
    for (let i = 0; i < s.length; i++) {
      const ch = s[i];
      if (codeTicks === 0 && ch === '\\' && i + 1 < s.length && s[i + 1] === '|') {
        cur += '|';
        i += 1;
        continue;
      }
      if (ch === '`') {
        let n = 1;
        while (i + n < s.length && s[i + n] === '`') n += 1;
        const ticks = s.slice(i, i + n);
        if (codeTicks === 0) {
          if (s.indexOf(ticks, i + n) !== -1) {
            codeTicks = n;
          }
        } else if (n === codeTicks) {
          codeTicks = 0;
        }
        cur += ticks;
        i += n - 1;
        continue;
      }
      if (codeTicks === 0 && ch === '|') {
        cells.push(cur.trim());
        cur = '';
        continue;
      }
      cur += ch;
    }
    cells.push(cur.trim());
    return cells;
  }

  function isTableDivider(line) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.indexOf('|') === -1) return false;
    const cells = parseTableCells(trimmed);
    return cells.length >= 2 && cells.every((c) => /^:?-{2,}:?$/.test(c));
  }

  function renderTextLines(chunk) {
    const lines = String(chunk == null ? '' : chunk).replace(/\r\n?/g, '\n').split('\n');
    let out = '';
    let listTag = '';

    const closeList = () => {
      if (listTag) {
        out += `</${listTag}>`;
        listTag = '';
      }
    };

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trimEnd();
      if (!line.trim()) {
        closeList();
        continue;
      }

      // Markdown 表格识别（表头行 + 分隔行）
      if (line.indexOf('|') !== -1 && i + 1 < lines.length && isTableDivider(lines[i + 1])) {
        closeList();
        const headers = parseTableCells(line);
        i += 1; // 跳过分隔行
        let thead = '<thead><tr>' + headers.map((h) => `<th>${formatInline(h)}</th>`).join('') + '</tr></thead>';
        let tbodyRows = '';
        while (i + 1 < lines.length && lines[i + 1].trim() && lines[i + 1].indexOf('|') !== -1) {
          i += 1;
          const cells = parseTableCells(lines[i]);
          tbodyRows += '<tr>' + headers.map((_h, idx) => `<td>${formatInline(cells[idx] || '')}</td>`).join('') + '</tr>';
        }
        out += `<div class="md-table-wrap"><table class="md-table">${thead}<tbody>${tbodyRows}</tbody></table></div>`;
        continue;
      }

      const mh = line.match(/^#{1,4}\s+(.+)$/);
      if (mh) {
        closeList();
        out += `<h3>${formatInline(mh[1])}</h3>`;
        continue;
      }

      const mq = line.match(/^>\s?(.*)$/);
      if (mq) {
        closeList();
        out += `<blockquote>${formatInline(mq[1])}</blockquote>`;
        continue;
      }

      const mul = line.match(/^\s*[-*]\s+(.+)$/);
      if (mul) {
        if (listTag !== 'ul') {
          closeList();
          out += '<ul>';
          listTag = 'ul';
        }
        out += `<li>${formatInline(mul[1])}</li>`;
        continue;
      }

      const mol = line.match(/^\s*\d+\.\s+(.+)$/);
      if (mol) {
        if (listTag !== 'ol') {
          closeList();
          out += '<ol>';
          listTag = 'ol';
        }
        out += `<li>${formatInline(mol[1])}</li>`;
        continue;
      }

      closeList();
      out += `<p>${formatInline(line)}</p>`;
    }

    closeList();
    return out;
  }

  function renderMarkdown(md, msgIdx, codeOut, isStreaming = false) {
    const text = String(md == null ? '' : md).replace(/\r\n?/g, '\n');
    const fence = /```([a-zA-Z0-9_+#.-]*)[ \t]*\n([\s\S]*?)```/g;
    let html = '';
    let pos = 0;
    let m;
    while ((m = fence.exec(text)) !== null) {
      if (m.index > pos) html += renderTextLines(text.slice(pos, m.index));
      const raw = m[2].replace(/\n$/, '');
      html += buildCodeCardHtml(m[1], raw, msgIdx, codeOut);
      pos = fence.lastIndex;
    }
    if (pos < text.length) {
      const tail = text.slice(pos);
      const openFence = isStreaming ? tail.match(/```([a-zA-Z0-9_+#.-]*)[ \t]*\n([\s\S]*)$/) : null;
      if (openFence) {
        const before = tail.slice(0, openFence.index);
        if (before) html += renderTextLines(before);
        html += buildCodeCardHtml(openFence[1], openFence[2], msgIdx, codeOut);
      } else {
        html += renderTextLines(tail);
      }
    }
    return html;
  }

  function normalizeChoiceQuestions(rawObj) {
    const rawList = Array.isArray(rawObj && rawObj.questions)
      ? rawObj.questions
      : (rawObj && typeof rawObj.question === 'string' && Array.isArray(rawObj.options) ? [rawObj] : []);
    const prefixRe = /^(?:[A-Za-z]|[1-9]\d?)\s*[\.\)\-、:：]\s*/;
    const otherRe = /^(?:other(?:\s*\(.*\))?|其他(?:[（(].*[）)])?|自定义(?:输入)?)$/i;
    const out = [];
    for (let i = 0; i < rawList.length && out.length < 6; i++) {
      const item = rawList[i];
      if (!item || typeof item !== 'object') continue;
      const q = String(item.question || '').trim();
      if (!q || !Array.isArray(item.options)) continue;
      const opts = [];
      const seen = new Set();
      for (let j = 0; j < item.options.length && opts.length < 8; j++) {
        let opt = String(item.options[j] || '').trim().replace(prefixRe, '').trim();
        if (!opt || otherRe.test(opt)) continue;
        const key = opt.toLowerCase();
        if (seen.has(key)) continue;
        seen.add(key);
        opts.push(opt.slice(0, 220));
      }
      if (opts.length < 2) continue;
      out.push({
        question: q.slice(0, 300),
        options: opts,
        is_multi_select: !!item.is_multi_select,
      });
    }
    return out;
  }

  function extractChoiceBlocks(md, isStreaming = false) {
    const text = String(md == null ? '' : md).replace(/\r\n?/g, '\n');
    const blocks = [];
    let clean = '';
    let pos = 0;
    let hasOpenChoice = false;
    const fence = /```([a-zA-Z0-9_+#.-]*)[ \t]*\n([\s\S]*?)```/g;
    let m;
    while ((m = fence.exec(text)) !== null) {
      const lang = (m[1] || '').trim().toLowerCase();
      if (lang === 'qa-choice') {
        try {
          const parsed = JSON.parse(m[2].trim());
          const qs = normalizeChoiceQuestions(parsed);
          if (qs.length) {
            clean += text.slice(pos, m.index);
            blocks.push({ index: blocks.length, questions: qs });
            pos = fence.lastIndex;
            continue;
          }
        } catch (_err) {
          // 非法 JSON 时保持原样，避免吞掉正文
        }
      }
      clean += text.slice(pos, fence.lastIndex);
      pos = fence.lastIndex;
    }
    if (pos < text.length) {
      const tail = text.slice(pos);
      if (isStreaming) {
        const open = tail.match(/```qa-choice[ \t]*\n[\s\S]*$/i);
        if (open) {
          clean += tail.slice(0, open.index);
          hasOpenChoice = true;
        } else {
          clean += tail;
        }
      } else {
        clean += tail;
      }
    }
    return {
      cleanText: clean.trimEnd(),
      blocks,
      hasOpenChoice,
    };
  }

  window.QuickAskMarkdown = {
    escapeHtml,
    highlightCode,
    formatInline,
    renderTextLines,
    renderMarkdown,
    normalizeChoiceQuestions,
    extractChoiceBlocks,
  };
})();

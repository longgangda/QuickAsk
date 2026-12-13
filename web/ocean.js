/* QuickAsk Interactive Ocean & Bionic Sharks Canvas Engine */
(() => {
  'use strict';
  // ===========================================================================
  // 1. 字符鲨鱼 & 鼠标互动引擎（灵敏避让 + 点击水波 + 静置环游）
  // ===========================================================================
  const TAU = Math.PI * 2;
  const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
  const lerp = (a, b, t) => a + (b - a) * t;
  function angleDiff(from, to) {
    let d = ((to - from + Math.PI) % TAU) - Math.PI;
    return d < -Math.PI ? d + TAU : d;
  }

  class SmoothOcean {
    constructor(canvas, theme = 'dark') {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.theme = theme === 'light' ? 'light' : 'dark';
      this.w = 0;
      this.h = 0;
      this.dpr = 1;
      this.time = 0;
      this.frameCount = 0;
      this.lastTs = 0;
      this.raf = 0;
      this.enabled = true;
      this.stillMode = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

      this.pointer = {
        x: -999, y: -999, vx: 0, vy: 0, speed: 0,
        inside: false, lastMoveAt: 0,
      };
      this.ripples = [];
      this.wakes = [];
      this.gridSpacing = 22;
      this.cols = 0;
      this.rows = 0;
      this.energy = new Float32Array(0);
      this.sharks = [];
      this.fish = [];
      this.targetSharkCount = 2;
      this.targetFishCount = 36;
      this._sharkSeq = 0;
      this._sharkBuf = document.createElement('canvas');
      this._sharkCtx = this._sharkBuf.getContext('2d');
      this._seeded = false;
      this._seedRaf = 0;
      document.addEventListener('visibilitychange', () => {
        if (!document.hidden && !this._seeded && this.enabled) this.resize();
      });
      this._resizeRaf = 0;

      this._onResize = () => {
        if (this._resizeRaf) cancelAnimationFrame(this._resizeRaf);
        this._resizeRaf = requestAnimationFrame(() => {
          this._resizeRaf = 0;
          this.resize();
        });
      };
      this._ro = new ResizeObserver(this._onResize);
      this._ro.observe(canvas);

      window.addEventListener('pointermove', this._handleMove, { passive: true });
      window.addEventListener('pointerdown', this._handleDown, { passive: true });
      document.documentElement.addEventListener('pointerleave', this._handleLeave);
      window.addEventListener('blur', this._handleLeave);

      this.resize();
      if (!this.stillMode) {
        this.lastTs = performance.now();
        this.raf = requestAnimationFrame(this._loop);
      }
    }

    setTheme(theme) {
      this.theme = theme === 'light' ? 'light' : 'dark';
      if (this.enabled && this.stillMode) this.render();
    }

    pause() {
      if (this.raf) {
        cancelAnimationFrame(this.raf);
        this.raf = 0;
      }
      this._paused = true;
    }

    resume() {
      this._paused = false;
      if (this.enabled && !this._seeded) this.resize();
      if (!this.enabled) return;
      if (this.stillMode) {
        this.render();
        return;
      }
      if (!this.raf) {
        this.lastTs = performance.now();
        this.raf = requestAnimationFrame(this._loop);
      }
    }

    setEnabled(flag) {
      this.enabled = !!flag;
      if (!this.enabled) {
        this.canvas.classList.remove('ocean-pending');
        this.pause();
        if (this.ctx && this.canvas) {
          this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
        }
      } else {
        this.resume();
      }
    }

    resize() {
      // 切到点阵时，共享画布由当前场景独占。
      if (!this.enabled) return;
      const cw = this.canvas.clientWidth;
      const ch = this.canvas.clientHeight;
      const rect = (cw >= 2 && ch >= 2) ? { width: cw, height: ch } : this.canvas.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) return;
      this.dpr = Math.min(window.devicePixelRatio || 1, 2);
      const first = this.w === 0;
      const nextW = Math.round(rect.width);
      const nextH = Math.round(rect.height);
      const nextPixW = Math.round(nextW * this.dpr);
      const nextPixH = Math.round(nextH * this.dpr);
      const sizeChanged = first || this._sharkBuf.width !== nextPixW || this._sharkBuf.height !== nextPixH
        || this.canvas.width !== nextPixW || this.canvas.height !== nextPixH;
      const scaleX = first ? 1 : nextW / this.w;
      const scaleY = first ? 1 : nextH / this.h;
      this.w = nextW;
      this.h = nextH;
      if (sizeChanged) {
        this.canvas.width = nextPixW;
        this.canvas.height = nextPixH;
        this.cols = Math.max(4, Math.floor(this.w / this.gridSpacing) + 1);
        this.rows = Math.max(4, Math.floor(this.h / this.gridSpacing) + 1);
        this.energy = new Float32Array(this.cols * this.rows);
        if (this._sharkBuf) {
          this._sharkBuf.width = this.canvas.width;
          this._sharkBuf.height = this.canvas.height;
        }
      }

      if (!this._seeded) {
        if (!this.enabled || this._paused) return;
        this.canvas.classList.add('ocean-pending');
        if (this._seedRaf) cancelAnimationFrame(this._seedRaf);
        // WebEngine 启动时可能短暂使用占位尺寸。连续两帧布局稳定后再生成鱼群。
        const settle = (frames) => {
          this._seedRaf = requestAnimationFrame(() => {
            this._seedRaf = 0;
            if (!this.enabled || this._paused || document.hidden) return;
            if (this.canvas.clientWidth !== nextW || this.canvas.clientHeight !== nextH) {
              if (this.canvas.clientWidth && this.canvas.clientHeight) this.resize();
              return;
            }
            if (nextW < 240 || nextH < 130) return;
            if (frames > 1) return settle(frames - 1);
            this._seed();
            this._seeded = true;
            for (let i = 0; i < 10; i++) this.step(1 / 60);
            this.render();
            this.canvas.classList.remove('ocean-pending');
          });
        };
        settle(2);
        return;
      }
      if (scaleX !== 1 || scaleY !== 1) {
        for (const f of this.fish) {
          f.x *= scaleX;
          f.y *= scaleY;
        }
        for (const sh of this.sharks) {
          const dx = sh.nodes[0] * (scaleX - 1);
          const dy = sh.nodes[1] * (scaleY - 1);
          for (let k = 0; k < sh.N; k++) {
            sh.nodes[k * 2] += dx;
            sh.nodes[k * 2 + 1] += dy;
          }
        }
      }
      // 给 canvas.width 赋值会同步清空像素，立即重绘一帧确保任何时候都不出现透明空画布
      if (this.enabled) {
        this.render();
      }
    }

    _createShark(idx, fromEdge = false) {
      const minSide = Math.min(this.w || 640, this.h || 420);
      const presets = [
        { kind: 'mako', ratio: 0.21, lo: 52, hi: 78, depth: 0.72, dir: -1, cx: 0.68, cy: 0.36, angle: 2.4 },
        { kind: 'hammerhead', ratio: 0.28, lo: 74, hi: 108, depth: 1.0, dir: 1, cx: 0.34, cy: 0.42, angle: -0.35 },
        { kind: 'mako', ratio: 0.19, lo: 48, hi: 70, depth: 0.58, dir: 1, cx: 0.16, cy: 0.24, angle: 0.45 },
        { kind: 'hammerhead', ratio: 0.24, lo: 64, hi: 92, depth: 0.84, dir: -1, cx: 0.82, cy: 0.62, angle: 2.8 },
        { kind: 'mako', ratio: 0.22, lo: 54, hi: 80, depth: 0.66, dir: 1, cx: 0.50, cy: 0.20, angle: 0.9 },
      ];
      const def = presets[idx % presets.length];
      const length = clamp(minSide * def.ratio, def.lo, def.hi);
      const N = 18;
      let cx = (this.w || 640) * def.cx;
      let cy = (this.h || 420) * def.cy;
      let angle = def.angle;
      if (fromEdge && this.w > 20 && this.h > 20) {
        const fromLeft = idx % 2 === 0;
        cx = fromLeft ? -length * 0.25 : this.w + length * 0.25;
        cy = this.h * (0.20 + ((idx * 0.19) % 0.56));
        angle = fromLeft ? (Math.random() - 0.5) * 0.5 : Math.PI + (Math.random() - 0.5) * 0.5;
      }
      const nodes = new Float32Array(N * 2);
      const seg = length / (N - 1);
      for (let k = 0; k < N; k++) {
        nodes[k * 2] = cx - Math.cos(angle) * seg * k;
        nodes[k * 2 + 1] = cy - Math.sin(angle) * seg * k;
      }
      return {
        kind: def.kind,
        length,
        depth: def.depth,
        dir: def.dir,
        id: idx + 1,
        N,
        nodes,
        heading: angle,
        speed: 34 + (idx % 3) * 3,
        phase: idx * 2.2,
        turn: 0,
        wander: 0,
        alert: 0,
        orbitDir: def.dir,
        leaving: false,
      };
    }

    _createFish(fromEdge = false) {
      const w = this.w || 640;
      const h = this.h || 420;
      let x = w * (0.08 + Math.random() * 0.84);
      let y = h * (0.12 + Math.random() * 0.68);
      let a = Math.random() * TAU;
      if (fromEdge && this.w > 20 && this.h > 20) {
        const side = Math.floor(Math.random() * 4);
        if (side === 0) { x = 6; y = h * (0.12 + Math.random() * 0.72); a = (Math.random() - 0.5) * 0.9; }
        else if (side === 1) { x = w - 6; y = h * (0.12 + Math.random() * 0.72); a = Math.PI + (Math.random() - 0.5) * 0.9; }
        else if (side === 2) { x = w * (0.12 + Math.random() * 0.76); y = 6; a = Math.PI * 0.5 + (Math.random() - 0.5) * 0.9; }
        else { x = w * (0.12 + Math.random() * 0.76); y = h - 6; a = -Math.PI * 0.5 + (Math.random() - 0.5) * 0.9; }
      }
      const sp = 24 + Math.random() * 18;
      return {
        x,
        y,
        vx: Math.cos(a) * sp,
        vy: Math.sin(a) * sp,
        depth: 0.35 + Math.random() * 0.65,
        alarm: 0,
        turn: 0,
        leaving: false,
      };
    }

    _seed() {
      this.sharks = [];
      this._sharkSeq = 0;
      for (let i = 0; i < this.targetSharkCount; i++) {
        this.sharks.push(this._createShark(this._sharkSeq++, false));
      }
      this.fish = [];
      for (let i = 0; i < this.targetFishCount; i++) {
        let f;
        for (let attempt = 0; attempt < 16; attempt++) {
          f = this._createFish(false);
          if (this.fish.some(o => Math.hypot(o.x - f.x, o.y - f.y) < 18)) continue;
          if (!this.sharks.some(sh => sh.nodes.some((x, j) => j % 2 === 0 &&
            Math.hypot(x - f.x, sh.nodes[j + 1] - f.y) < 40))) break;
        }
        const angle = (f.y < this.h / 2 ? 0 : Math.PI) + (Math.random() - 0.5) * 0.9;
        const speed = Math.hypot(f.vx, f.vy);
        f.vx = Math.cos(angle) * speed;
        f.vy = Math.sin(angle) * speed;
        this.fish.push(f);
      }
    }

    _edgeExitScore(x, y, dirX, dirY) {
      const W = this.w || 640;
      const H = this.h || 420;
      const cx = W * 0.5;
      const cy = H * 0.5;
      const ox = x - cx;
      const oy = y - cy;
      const dist = Math.hypot(ox, oy) || 1;
      // 朝向指向外侧且离边缘越近，越优先先自然游出
      const outwardDot = (ox / dist) * dirX + (oy / dist) * dirY;
      const edgeDist = Math.min(x, W - x, y, H - y);
      const edgeScore = 1 - clamp(edgeDist / (Math.min(W, H) * 0.5 || 1), -0.5, 1);
      return outwardDot * 0.9 + edgeScore * 1.1;
    }

    setCounts(sharkCount, fishCount) {
      const s = clamp(Math.round(Number(sharkCount)), 0, 5);
      const f = clamp(Math.round(Number(fishCount)), 0, 80);
      this.targetSharkCount = isNaN(s) ? 2 : s;
      this.targetFishCount = isNaN(f) ? 36 : f;

      if (!this._seeded) return;
      // 静态模式不跑逐帧动画，直接即时调整并重绘
      if (this.stillMode) {
        this.sharks = this.sharks.filter((sh) => !sh.leaving);
        while (this.sharks.length < this.targetSharkCount) {
          this.sharks.push(this._createShark(this._sharkSeq++, false));
        }
        if (this.sharks.length > this.targetSharkCount) {
          this.sharks.length = this.targetSharkCount;
        }
        this.fish = this.fish.filter((fi) => !fi.leaving);
        while (this.fish.length < this.targetFishCount) {
          this.fish.push(this._createFish(false));
        }
        if (this.fish.length > this.targetFishCount) {
          this.fish.length = this.targetFishCount;
        }
        if (this.enabled) this.render();
        return;
      }

      const cx = (this.w || 640) * 0.5;
      const cy = (this.h || 420) * 0.5;

      // ---- 鲨鱼：增加时优先召回画内离场鲨鱼，减少时标记保持原方向游出 ----
      const activeSharks = this.sharks.filter((sh) => !sh.leaving);
      if (activeSharks.length < this.targetSharkCount) {
        let need = this.targetSharkCount - activeSharks.length;
        const recallable = this.sharks
          .filter((sh) => sh.leaving && sh.nodes[0] > -sh.length * 0.4 && sh.nodes[0] < (this.w || 640) + sh.length * 0.4 && sh.nodes[1] > -sh.length * 0.4 && sh.nodes[1] < (this.h || 420) + sh.length * 0.4)
          .sort((a, b) => Math.hypot(a.nodes[0] - cx, a.nodes[1] - cy) - Math.hypot(b.nodes[0] - cx, b.nodes[1] - cy));
        for (let i = 0; i < recallable.length && need > 0; i++) {
          recallable[i].leaving = false;
          recallable[i].outSec = 0;
          need -= 1;
        }
        while (need > 0) {
          this.sharks.push(this._createShark(this._sharkSeq++, true));
          need -= 1;
        }
      } else if (activeSharks.length > this.targetSharkCount) {
        const drop = activeSharks.length - this.targetSharkCount;
        activeSharks
          .sort((a, b) =>
            this._edgeExitScore(b.nodes[0], b.nodes[1], Math.cos(b.heading), Math.sin(b.heading)) -
            this._edgeExitScore(a.nodes[0], a.nodes[1], Math.cos(a.heading), Math.sin(a.heading))
          );
        for (let i = 0; i < drop; i++) {
          activeSharks[i].leaving = true;
          activeSharks[i].outSec = 0;
        }
      }

      // ---- 小鱼群：增加时优先召回画内离场小鱼，减少时保持当前航向游出屏幕 ----
      const activeFish = this.fish.filter((fi) => !fi.leaving);
      if (activeFish.length < this.targetFishCount) {
        let need = this.targetFishCount - activeFish.length;
        const recallable = this.fish
          .filter((fi) => fi.leaving && fi.x >= -10 && fi.x <= (this.w || 640) + 10 && fi.y >= -10 && fi.y <= (this.h || 420) + 10)
          .sort((a, b) => Math.hypot(a.x - cx, a.y - cy) - Math.hypot(b.x - cx, b.y - cy));
        for (let i = 0; i < recallable.length && need > 0; i++) {
          recallable[i].leaving = false;
          recallable[i].outSec = 0;
          need -= 1;
        }
        while (need > 0) {
          this.fish.push(this._createFish(true));
          need -= 1;
        }
      } else if (activeFish.length > this.targetFishCount) {
        const drop = activeFish.length - this.targetFishCount;
        activeFish.sort((a, b) => {
          const sa = Math.hypot(a.vx, a.vy) || 1;
          const sb = Math.hypot(b.vx, b.vy) || 1;
          return this._edgeExitScore(b.x, b.y, b.vx / sb, b.vy / sb) -
            this._edgeExitScore(a.x, a.y, a.vx / sa, a.vy / sa);
        });
        for (let i = 0; i < drop; i++) {
          const fi = activeFish[i];
          fi.leaving = true;
          fi.outSec = 0;
          const sp = Math.hypot(fi.vx, fi.vy);
          if (sp < 12) {
            const ang = Math.atan2(fi.y - cy, fi.x - cx);
            fi.vx = Math.cos(ang) * 48;
            fi.vy = Math.sin(ang) * 48;
          }
        }
      }
    }

    _toLocal(e) {
      const rect = this.canvas.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;
      return { x, y, inside: x >= 0 && y >= 0 && x <= rect.width && y <= rect.height };
    }

    _isOverUiControl(target) {
      const shell = document.getElementById('shell');
      if (shell && (shell.classList.contains('settings-open') || shell.classList.contains('history-open'))) {
        return true;
      }
      if (!target || typeof target.closest !== 'function') return false;
      return !!target.closest(
        'button, input, textarea, select, label, a, [role="button"], ' +
        '.topbar, .composer, .composer-subbar, .hero-chip, .hero-quick-row, ' +
        '.model-menu, .cmd-menu, .history-drawer, .settings-backdrop, ' +
        '.ocean-dock, .ctx-bar, .toast, .live-share-pill, .agent-ws-bar, .chat-scroll'
      );
    }

    _handleMove = (e) => {
      if (!this.enabled || this._paused || this.stillMode) return;
      // 悬停在任意 UI 按钮/控件或打开设置/历史页时，禁止背景点阵跟着发亮闪烁
      if (this._isOverUiControl(e.target)) {
        this.pointer.inside = false;
        this.pointer.speed = 0;
        return;
      }
      const { x, y, inside } = this._toLocal(e);
      if (!inside) {
        this.pointer.inside = false;
        return;
      }
      const dx = this.pointer.inside ? x - this.pointer.x : 0;
      const dy = this.pointer.inside ? y - this.pointer.y : 0;
      this.pointer.vx = dx;
      this.pointer.vy = dy;
      this.pointer.speed = Math.hypot(dx, dy);
      this.pointer.x = x;
      this.pointer.y = y;
      this.pointer.inside = true;
      this.pointer.lastMoveAt = this.time;
      this._depositEnergy(x, y, clamp(0.10 + this.pointer.speed * 0.008, 0.10, 0.28));
    };

    _handleDown = (e) => {
      if (!this.enabled || this._paused || this.stillMode) return;
      if (e.target.closest('button, textarea, input, .topbar, .composer, .composer-subbar, .model-menu, .chat-scroll, .ctx-bar, .ocean-dock')) {
        return;
      }
      const { x, y, inside } = this._toLocal(e);
      if (!inside) return;
      this.splash(x, y);
    };

    _handleLeave = () => {
      this.pointer.inside = false;
      this.pointer.speed = 0;
    };

    splash(x, y) {
      this.ripples.push({ x, y, r: 4, maxR: 78, life: 1.0, delay: 0 });
      this.ripples.push({ x, y, r: 2, maxR: 52, life: 1.0, delay: 0.14 });
      this._depositEnergy(x, y, 0.95);

      for (const f of this.fish) {
        const dx = f.x - x;
        const dy = f.y - y;
        const d = Math.hypot(dx, dy);
        if (d < 150 && d > 0.5) {
          const push = (1 - d / 150) * 140;
          f.vx += (dx / d) * push;
          f.vy += (dy / d) * push;
          f.alarm = 1;
        }
      }
      for (const sh of this.sharks) {
        const dx = sh.nodes[0] - x;
        const dy = sh.nodes[1] - y;
        const d = Math.hypot(dx, dy);
        if (d < 170 && d > 0.5) {
          sh.alert = Math.max(sh.alert, 1.0 - d / 190);
          sh.speed = Math.max(sh.speed, 118);
        }
      }
    }

    _depositEnergy(x, y, amount) {
      if (!this.cols || !this.rows) return;
      const c = Math.round(x / this.gridSpacing);
      const r = Math.round(y / this.gridSpacing);
      for (let dr = -1; dr <= 1; dr++) {
        for (let dc = -1; dc <= 1; dc++) {
          const cc = c + dc;
          const rr = r + dr;
          if (cc < 0 || rr < 0 || cc >= this.cols || rr >= this.rows) continue;
          const falloff = dc === 0 && dr === 0 ? 1 : 0.45;
          const idx = rr * this.cols + cc;
          this.energy[idx] = Math.min(1, this.energy[idx] + amount * falloff);
        }
      }
    }

    _loop = (now) => {
      if (this._paused) {
        this.raf = 0;
        return;
      }
      // 钳位 dt 为正值区间，防止 Chromium 83 rAF vsync 时间戳略早于 performance.now() 产生负步长
      const dt = clamp((now - this.lastTs) / 1000, 0.001, 0.05);
      this.lastTs = now;
      this.frameCount += 1;
      try {
        this.step(dt);
        this.render();
      } catch (err) {
        // 单帧异常不终止动画循环
      }
      this.raf = requestAnimationFrame(this._loop);
    };

    step(dt) {
      if (!this._seeded || !this.w || !this.h) return;
      this.time += dt;
      this.pointer.speed *= Math.exp(-dt * 8);

      for (let i = 0; i < this.energy.length; i++) {
        if (this.energy[i] > 0.004) this.energy[i] *= Math.exp(-dt * 2.1);
        else this.energy[i] = 0;
      }

      for (let i = this.ripples.length - 1; i >= 0; i--) {
        const rp = this.ripples[i];
        if (rp.delay > 0) {
          rp.delay -= dt;
          continue;
        }
        rp.life -= dt * 0.92;
        rp.r += (rp.maxR - rp.r) * Math.min(1, dt * 4.4);
        if (rp.life <= 0) this.ripples.splice(i, 1);
      }

      for (let i = this.wakes.length - 1; i >= 0; i--) {
        const wk = this.wakes[i];
        wk.life -= dt * 1.15;
        wk.r += dt * 14;
        if (wk.life <= 0) this.wakes.splice(i, 1);
      }

      this._stepFish(dt);
      this._stepSharks(dt);
    }

    _stepFish(dt) {
      const { w: W, h: H, fish, sharks, pointer } = this;
      const idleSec = this.time - pointer.lastMoveAt;
      const px = pointer.x;
      const py = pointer.y;

      for (let i = fish.length - 1; i >= 0; i--) {
        const f = fish[i];

        // 离场小鱼：保持当前航向顺滑加速游出屏幕，不再受群聚或边界回拉牵引
        if (f.leaving) {
          const sp = Math.hypot(f.vx, f.vy) || 1;
          const exitSp = 64 + f.depth * 14;
          const nextSp = lerp(sp, exitSp, Math.min(1, dt * 3.2));
          f.vx = (f.vx / sp) * nextSp;
          f.vy = (f.vy / sp) * nextSp;
          f.x += f.vx * dt;
          f.y += f.vy * dt;
          f.turn = lerp(f.turn, 0, Math.min(1, dt * 6));
          f.alarm = Math.max(0, f.alarm - dt * 1.2);
          if (f.x < -28 || f.x > W + 28 || f.y < -28 || f.y > H + 28) {
            fish.splice(i, 1);
          }
          continue;
        }

        let ax = 0;
        let ay = 0;

        // 群聚规则（忽略离场小鱼，防止把留守鱼群带偏）
        let cx = 0, cy = 0, vx = 0, vy = 0, cnt = 0;
        for (let j = 0; j < fish.length; j++) {
          if (i === j) continue;
          const o = fish[j];
          if (o.leaving) continue;
          const dx = o.x - f.x;
          const dy = o.y - f.y;
          const d = Math.hypot(dx, dy);
          if (d < 46 && d > 0.1) {
            cx += o.x; cy += o.y;
            vx += o.vx; vy += o.vy;
            cnt++;
            if (d < 16) {
              ax -= (dx / d) * (16 - d) * 4.2;
              ay -= (dy / d) * (16 - d) * 4.2;
            }
          }
        }
        if (cnt > 0) {
          ax += ((cx / cnt - f.x) * 0.6 + (vx / cnt - f.vx) * 0.55);
          ay += ((cy / cnt - f.y) * 0.6 + (vy / cnt - f.vy) * 0.55);
        }

        // 躲避鲨鱼
        for (const sh of sharks) {
          const dx = f.x - sh.nodes[0];
          const dy = f.y - sh.nodes[1];
          const d = Math.hypot(dx, dy);
          if (d < 64 && d > 0.5) {
            const p = (1 - d / 64) * 190;
            ax += (dx / d) * p;
            ay += (dy / d) * p;
            f.alarm = Math.max(f.alarm, 0.8);
          }
        }

        // 躲避移动中的鼠标，鼠标静置则轻微游近周围
        if (pointer.inside) {
          const dx = f.x - px;
          const dy = f.y - py;
          const d = Math.hypot(dx, dy);
          if (d < 78 && d > 0.5 && idleSec < 1.2) {
            const p = (1 - d / 78) * (150 + pointer.speed * 4);
            ax += (dx / d) * p;
            ay += (dy / d) * p;
            f.alarm = Math.max(f.alarm, 0.7);
          }
        }

        // 方式 A/B 自由出框 + 定时归巢（允许游出对话框边缘，框外巡游 2.2s 后柔和游回）
        const isOut = f.x < -12 || f.x > W + 12 || f.y < -12 || f.y > H + 12;
        f.outSec = isOut ? (f.outSec || 0) + dt : 0;
        const outPad = 95;
        if (f.x < -outPad) ax += (-outPad - f.x) * 2.2;
        if (f.x > W + outPad) ax -= (f.x - (W + outPad)) * 2.2;
        if (f.y < -outPad * 0.7) ay += (-outPad * 0.7 - f.y) * 2.2;
        if (f.y > H + outPad * 0.7) ay -= (f.y - (H + outPad * 0.7)) * 2.2;
        if (f.outSec > 2.2) {
          const toCx = W * 0.5 - f.x;
          const toCy = H * 0.45 - f.y;
          const distC = Math.hypot(toCx, toCy) || 1;
          const pull = Math.min(180, 55 + (f.outSec - 2.2) * 45);
          ax += (toCx / distC) * pull;
          ay += (toCy / distC) * pull;
        }

        const prevAngle = Math.atan2(f.vy, f.vx);
        f.vx += ax * dt;
        f.vy += ay * dt;
        const maxSp = f.alarm > 0.2 ? 96 : 44;
        const minSp = 24;
        const sp = Math.hypot(f.vx, f.vy) || 1;
        const targetSp = clamp(sp, minSp, maxSp);
        f.vx = (f.vx / sp) * lerp(sp, targetSp, Math.min(1, dt * 6));
        f.vy = (f.vy / sp) * lerp(sp, targetSp, Math.min(1, dt * 6));

        f.x += f.vx * dt;
        f.y += f.vy * dt;
        const newAngle = Math.atan2(f.vy, f.vx);
        f.turn = angleDiff(prevAngle, newAngle) / (dt || 0.016);
        f.alarm = Math.max(0, f.alarm - dt * 0.9);
      }
    }

    _stepSharks(dt) {
      const { w: W, h: H, sharks, pointer } = this;
      const idleSec = this.time - pointer.lastMoveAt;
      const activePointer = pointer.inside;

      for (let i = sharks.length - 1; i >= 0; i--) {
        const sh = sharks[i];
        const L = sh.length;
        const n = sh.nodes;
        const hx = n[0];
        const hy = n[1];
        const cxW = W * 0.5;
        const cyW = H * 0.42;

        // 离场鲨鱼：保持当前航向顺滑游出画面，待整条脊柱与尾鳍彻底离开视野后再移除
        if (sh.leaving) {
          sh.alert = Math.max(0, sh.alert - dt * 1.4);
          sh.turn = lerp(sh.turn, 0, Math.min(1, dt * 4));
          const exitSpeed = (34 + L * 0.09) * 1.32;
          sh.speed = lerp(sh.speed, exitSpeed, Math.min(1, dt * 2.6));
          sh.phase += dt * (2.6 + sh.speed / 16);

          n[0] += Math.cos(sh.heading) * sh.speed * dt;
          n[1] += Math.sin(sh.heading) * sh.speed * dt;

          const seg = L / (sh.N - 1);
          const maxBend = 0.16;
          let prevAng = sh.heading + Math.PI;
          for (let k = 1; k < sh.N; k++) {
            const px = n[(k - 1) * 2];
            const py = n[(k - 1) * 2 + 1];
            let ang = Math.atan2(n[k * 2 + 1] - py, n[k * 2] - px);
            ang = prevAng + clamp(angleDiff(prevAng, ang), -maxBend, maxBend);
            n[k * 2] = px + Math.cos(ang) * seg;
            n[k * 2 + 1] = py + Math.sin(ang) * seg;
            prevAng = ang;
          }

          this._depositEnergy(n[0], n[1], 0.045);
          this._depositEnergy(n[(sh.N - 1) * 2], n[(sh.N - 1) * 2 + 1], 0.06);

          const margin = Math.max(32, L * 0.28);
          let anyVisible = false;
          for (let k = 0; k < sh.N; k++) {
            const nx = n[k * 2];
            const ny = n[k * 2 + 1];
            if (nx >= -margin && nx <= W + margin && ny >= -margin && ny <= H + margin) {
              anyVisible = true;
              break;
            }
          }
          if (!anyVisible) {
            sharks.splice(i, 1);
          }
          continue;
        }

        let dx = Math.cos(sh.heading);
        let dy = Math.sin(sh.heading);

        // 悠然游弋摆动
        sh.wander = clamp(sh.wander + (Math.random() - 0.5) * dt * 2.4, -0.75, 0.75);
        dx += Math.cos(sh.heading + sh.wander) * 0.32;
        dy += Math.sin(sh.heading + sh.wander) * 0.32;

        // 默认巡游轨迹（偏重上方开阔水域，避开底栏输入区）
        const ox = hx - cxW;
        const oy = (hy - cyW) * 1.35;
        const or = Math.hypot(ox, oy) || 1;
        const targetR = Math.min(W, H) * 0.29;
        const radial = clamp((targetR - or) / targetR, -1, 1);
        dx += ((-oy / or) * sh.orbitDir + (ox / or) * radial * 0.85) * 0.58;
        dy += ((ox / or) * sh.orbitDir + (oy / or) * radial * 0.85) * 0.58;

        // 避开另一条鲨鱼
        for (const other of sharks) {
          if (other === sh) continue;
          for (let k = 0; k < other.N; k += 4) {
            const rx = hx - other.nodes[k * 2];
            const ry = hy - other.nodes[k * 2 + 1];
            const d = Math.hypot(rx, ry);
            const safe = (L + other.length) * 0.42;
            if (d < safe && d > 1) {
              const push = (1 - d / safe) * 2.4;
              dx += (rx / d) * push;
              dy += (ry / d) * push;
            }
          }
        }

        // ---- 核心鼠标互动：灵敏逃逸躲避 + 静置安全环游 ----
        let fleeing = false;
        if (activePointer) {
          // 检测光标到头部与前躯的最近距离
          let minD = Infinity;
          let repelX = 0;
          let repelY = 0;
          for (let k = 0; k <= 6; k += 2) {
            const rx = n[k * 2] - pointer.x;
            const ry = n[k * 2 + 1] - pointer.y;
            const d = Math.hypot(rx, ry);
            if (d < minD) {
              minD = d;
              repelX = rx;
              repelY = ry;
            }
          }

          const fleeRadius = 112;
          if (idleSec < 1.5 && minD < fleeRadius && minD > 0.5) {
            fleeing = true;
            const strength = Math.pow(1 - minD / fleeRadius, 1.35) * (4.8 + pointer.speed * 0.14);
            dx += (repelX / minD) * strength;
            dy += (repelY / minD) * strength;
            sh.alert = Math.min(1, sh.alert + dt * 4.5);
          } else if (idleSec >= 1.5) {
            // 鼠标静置时，以 90px 安全半径环游光标
            const rx = hx - pointer.x;
            const ry = hy - pointer.y;
            const d = Math.hypot(rx, ry) || 1;
            const safeOrbit = 90;
            const radPull = clamp((safeOrbit - d) / safeOrbit, -1, 1);
            dx += ((-ry / d) * sh.orbitDir + (rx / d) * radPull * 1.1) * 0.95;
            dy += ((rx / d) * sh.orbitDir + (ry / d) * radPull * 1.1) * 0.95;
          }
        }

        sh.alert = fleeing ? sh.alert : Math.max(0, sh.alert - dt * 1.4);

        // 方式 A/B 自由出框 + 定时归巢（允许大鱼整条游出对话框，框外巡游 2.5s 后平滑折返）
        const isSharkOut = hx < -20 || hx > W + 20 || hy < -20 || hy > H + 20;
        sh.outSec = isSharkOut ? (sh.outSec || 0) + dt : 0;
        const outX = L * 1.15;
        const outY = L * 0.85;
        if (hx < -outX) dx += ((-outX - hx) / outX) * 3.4;
        if (hx > W + outX) dx -= ((hx - (W + outX)) / outX) * 3.4;
        if (hy < -outY) dy += ((-outY - hy) / outY) * 3.4;
        if (hy > H + outY) dy -= ((hy - (H + outY)) / outY) * 3.4;
        if (sh.outSec > 2.5) {
          const toCx = cxW - hx;
          const toCy = cyW - hy;
          const distC = Math.hypot(toCx, toCy) || 1;
          const homePull = Math.min(3.8, 1.4 + (sh.outSec - 2.5) * 0.7);
          dx += (toCx / distC) * homePull;
          dy += (toCy / distC) * homePull;
        }

        const desired = Math.atan2(dy, dx);
        const maxTurn = (fleeing || sh.alert > 0.2 ? 3.5 : 1.35) * dt;
        const turned = clamp(angleDiff(sh.heading, desired), -maxTurn, maxTurn);
        sh.heading += turned;
        sh.turn = lerp(sh.turn, turned / (dt || 0.016), Math.min(1, dt * 6));

        const cruise = 34 + L * 0.09;
        const targetSpeed = cruise * (1 + sh.alert * 1.25);
        sh.speed = lerp(sh.speed, targetSpeed, Math.min(1, dt * (fleeing ? 6.5 : 2.2)));
        sh.phase += dt * (2.6 + sh.speed / 16);

        n[0] = clamp(n[0] + Math.cos(sh.heading) * sh.speed * dt, -outX * 1.3, W + outX * 1.3);
        n[1] = clamp(n[1] + Math.sin(sh.heading) * sh.speed * dt, -outY * 1.3, H + outY * 1.3);

        const seg = L / (sh.N - 1);
        const maxBend = 0.16;
        let prevAng = sh.heading + Math.PI;
        for (let k = 1; k < sh.N; k++) {
          const px = n[(k - 1) * 2];
          const py = n[(k - 1) * 2 + 1];
          let ang = Math.atan2(n[k * 2 + 1] - py, n[k * 2] - px);
          ang = prevAng + clamp(angleDiff(prevAng, ang), -maxBend, maxBend);
          n[k * 2] = px + Math.cos(ang) * seg;
          n[k * 2 + 1] = py + Math.sin(ang) * seg;
          prevAng = ang;
        }

        // 游动水波唤醒网格微光，急转逃逸时尾部弹出极细微尾迹环
        this._depositEnergy(n[0], n[1], 0.055 * (1 + sh.alert));
        this._depositEnergy(n[(sh.N - 1) * 2], n[(sh.N - 1) * 2 + 1], 0.075 * (1 + sh.alert));
        if (sh.alert > 0.45 && Math.random() < dt * 11) {
          this.wakes.push({
            x: n[(sh.N - 1) * 2],
            y: n[(sh.N - 1) * 2 + 1],
            r: 2,
            life: 0.65,
          });
        }
      }
    }

    render() {
      const { ctx, w: W, h: H, dpr, theme } = this;
      if (!W || !H) return;
      const isDark = theme === 'dark';

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);

      // 1. 深海环境柔光 + 极微尘点阵（受水波场激发才微亮，绝非死板网格）
      const gs = this.gridSpacing;
      for (let r = 0; r < this.rows; r++) {
        for (let c = 0; c < this.cols; c++) {
          const e = this.energy[r * this.cols + c];
          const x = c * gs + gs * 0.5;
          const y = r * gs + gs * 0.5;
          if (x > W - 6 || y > H - 6) continue;
          // 静置时网格亮度固定，只有交互产生局部波纹。
          const alpha = isDark
            ? 0.030 + e * 0.14
            : 0.034 + e * 0.10;
          ctx.fillStyle = isDark
            ? (e > 0.22 ? `rgba(125, 211, 252, ${alpha.toFixed(3)})` : `rgba(186, 200, 224, ${alpha.toFixed(3)})`)
            : `rgba(30, 41, 59, ${alpha.toFixed(3)})`;
          const rad = e > 0.28 ? 0.85 : 0.65;
          ctx.beginPath();
          ctx.arc(x, y, rad, 0, TAU);
          ctx.fill();
        }
      }

      // 2. 点击扩散水波纹 & 尾迹水纹
      for (const rp of this.ripples) {
        if (rp.delay > 0) continue;
        const a = clamp(rp.life, 0, 1) * (isDark ? 0.34 : 0.24);
        ctx.strokeStyle = isDark ? `rgba(147, 197, 253, ${a.toFixed(3)})` : `rgba(30, 41, 59, ${a.toFixed(3)})`;
        ctx.lineWidth = 0.85;
        ctx.beginPath();
        ctx.arc(rp.x, rp.y, rp.r, 0, TAU);
        ctx.stroke();
      }
      for (const wk of this.wakes) {
        const a = clamp(wk.life, 0, 1) * (isDark ? 0.22 : 0.15);
        ctx.strokeStyle = isDark ? `rgba(147, 197, 253, ${a.toFixed(3)})` : `rgba(30, 41, 59, ${a.toFixed(3)})`;
        ctx.lineWidth = 0.7;
        ctx.beginPath();
        ctx.arc(wk.x, wk.y, wk.r, 0, TAU);
        ctx.stroke();
      }

      // 3. 纯流线微光游鱼群（平滑微梭形，无任何字符）
      for (const f of this.fish) {
        const ang = Math.atan2(f.vy, f.vx);
        const glint = clamp(Math.abs(f.turn) * 0.25 + f.alarm * 0.5, 0, 0.55);
        const alpha = (0.18 + f.depth * 0.24 + glint * 0.32);
        ctx.save();
        ctx.translate(f.x, f.y);
        ctx.rotate(ang);
        ctx.fillStyle = isDark
          ? `rgba(210, 224, 248, ${alpha.toFixed(3)})`
          : `rgba(30, 41, 59, ${(alpha * 0.85).toFixed(3)})`;
        ctx.beginPath();
        ctx.ellipse(0, 0, 3.2, 0.95, 0, 0, TAU);
        ctx.fill();
        ctx.restore();
      }

      // 4. 纯净无字符流线仿生鲨鱼
      for (const sh of this.sharks) {
        this._drawSleekShark(sh, isDark);
      }
    }

    // LeiBox ASCII Shark Ocean (stacked): mask the existing animated body with a cached glyph tile.
    _characterMask() {
      if (!this._glyphMask) {
        const tile = document.createElement('canvas');
        tile.width = 90;
        tile.height = 56;
        const g = tile.getContext('2d');
        g.font = 'bold 8px monospace';
        const chars = '+=x#*%@/:-';
        for (let y = 0; y < 8; y++) {
          for (let x = 0; x < 18; x++) {
            g.fillText(chars[(x * 3 + y * 7 + x * y) % chars.length], x * 5, y * 7 + 6);
          }
        }
        this._glyphMask = this._sharkCtx.createPattern(tile, 'repeat');
      }
      return this._glyphMask;
    }

    _drawSleekShark(sh, isDark) {
      const mainCtx = this.ctx;
      const buf = this._sharkBuf;
      const bctx = this._sharkCtx;
      if (!buf || !bctx) return;

      const N = sh.N;
      const n = sh.nodes;
      const L = sh.length;
      const swim = clamp(sh.speed / 45, 0.7, 2.2);

      // 生成行波平滑中轴脊点 (sx[], sy[]) 与切向量 (txArr[], tyArr[])
      const sx = new Float32Array(N);
      const sy = new Float32Array(N);
      const txArr = new Float32Array(N);
      const tyArr = new Float32Array(N);

      for (let k = 0; k < N; k++) {
        const s = k / (N - 1);
        const a = Math.max(0, k - 1);
        const b = Math.min(N - 1, k + 1);
        let tx = n[a * 2] - n[b * 2];
        let ty = n[a * 2 + 1] - n[b * 2 + 1];
        const tl = Math.hypot(tx, ty) || 1;
        tx /= tl;
        ty /= tl;
        txArr[k] = tx;
        tyArr[k] = ty;
        const amp = L * 0.044 * (0.06 + 0.94 * Math.pow(s, 1.75)) * Math.min(swim, 1.45);
        const wave = amp * Math.sin(sh.phase - s * 5.0);
        sx[k] = n[k * 2] - ty * wave;
        sy[k] = n[k * 2 + 1] + tx * wave;
      }

      const depthAlpha = 0.58 + 0.42 * sh.depth;
      const isHammer = sh.kind === 'hammerhead';

      // 计算躯干半宽剖面
      const leftPts = [];
      const rightPts = [];
      for (let k = 0; k < N; k++) {
        const s = k / (N - 1);
        let hw;
        if (isHammer) {
          if (s < 0.08) hw = L * 0.042;
          else if (s < 0.28) hw = L * (0.042 + 0.056 * Math.sin(((s - 0.08) / 0.20) * (Math.PI / 2)));
          else hw = L * Math.max(0.010, 0.098 * Math.pow(1 - (s - 0.28) / 0.72, 1.25));
        } else {
          if (s < 0.14) hw = L * 0.086 * Math.pow(Math.sin((s / 0.14) * (Math.PI / 2)), 0.85);
          else if (s < 0.30) hw = L * (0.086 + 0.012 * ((s - 0.14) / 0.16));
          else hw = L * Math.max(0.010, 0.098 * Math.pow(1 - (s - 0.30) / 0.70, 1.22));
        }
        const nx = -tyArr[k];
        const ny = txArr[k];
        leftPts.push([sx[k] + nx * hw, sy[k] + ny * hw]);
        rightPts.push([sx[k] - nx * hw, sy[k] - ny * hw]);
      }

      const ptAt = (k, alongOff, crossOff) => {
        const idx = clamp(Math.round(k), 0, N - 1);
        const nx = -tyArr[idx];
        const ny = txArr[idx];
        return [
          sx[idx] + txArr[idx] * alongOff + nx * crossOff,
          sy[idx] + tyArr[idx] * alongOff + ny * crossOff,
        ];
      };
      const bank = clamp(sh.turn * 0.25, -0.28, 0.28);

      // ---- 在离屏画布先用实心 100% 不透明融合一体剪影，彻底消灭内部交界重影与接缝线 ----
      bctx.setTransform(1, 0, 0, 1, 0, 0);
      bctx.clearRect(0, 0, buf.width, buf.height);
      bctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      bctx.globalCompositeOperation = 'source-over';

      const bodyGrad = bctx.createLinearGradient(sx[0], sy[0], sx[N - 1], sy[N - 1]);
      if (isDark) {
        bodyGrad.addColorStop(0, '#9FB4D6');
        bodyGrad.addColorStop(0.45, '#6F84A8');
        bodyGrad.addColorStop(1, '#485A78');
      } else {
        bodyGrad.addColorStop(0, '#273244');
        bodyGrad.addColorStop(0.5, '#475569');
        bodyGrad.addColorStop(1, '#64748B');
      }
      bctx.fillStyle = bodyGrad;

      // 1) 左右胸鳍（纯剪影无缝并入躯干）
      for (const side of [-1, 1]) {
        const stretch = 1 + (side < 0 ? bank : -bank);
        const rootLead = ptAt(N * 0.19, 0, side * L * 0.036);
        const rootTrail = ptAt(N * 0.36, 0, side * L * 0.025);
        const tip = ptAt(N * 0.43, -L * 0.04, side * L * 0.24 * stretch);
        const ctrl = ptAt(N * 0.30, L * 0.02, side * L * 0.16 * stretch);
        bctx.beginPath();
        bctx.moveTo(rootLead[0], rootLead[1]);
        bctx.quadraticCurveTo(ctrl[0], ctrl[1], tip[0], tip[1]);
        bctx.quadraticCurveTo(
          (tip[0] + rootTrail[0]) * 0.5 - txArr[6] * L * 0.032,
          (tip[1] + rootTrail[1]) * 0.5 - tyArr[6] * L * 0.032,
          rootTrail[0], rootTrail[1]
        );
        bctx.closePath();
        bctx.fill();
      }

      // 2) 腹鳍
      for (const side of [-1, 1]) {
        const rLead = ptAt(N * 0.58, 0, side * L * 0.015);
        const rTrail = ptAt(N * 0.66, 0, side * L * 0.012);
        const tip = ptAt(N * 0.69, -L * 0.012, side * L * 0.082);
        bctx.beginPath();
        bctx.moveTo(rLead[0], rLead[1]);
        bctx.lineTo(tip[0], tip[1]);
        bctx.lineTo(rTrail[0], rTrail[1]);
        bctx.closePath();
        bctx.fill();
      }

      // 3) 一体躯干与锤头（若为双髻鲨，头翼顺滑并入颈部无横切接缝）
      bctx.beginPath();
      if (isHammer) {
        const span = L * 0.165;
        const t0 = txArr[0], t1 = tyArr[0];
        const nx = -t1, ny = t0;
        const hx0 = sx[0], hy0 = sy[0];
        const tipL = [hx0 - t0 * L * 0.032 + nx * span, hy0 - t1 * L * 0.032 + ny * span];
        const tipR = [hx0 - t0 * L * 0.032 - nx * span, hy0 - t1 * L * 0.032 - ny * span];
        const frontMid = [hx0 + t0 * L * 0.044, hy0 + t1 * L * 0.044];
        bctx.moveTo(frontMid[0], frontMid[1]);
        bctx.quadraticCurveTo(frontMid[0] + nx * span * 0.58, frontMid[1] + ny * span * 0.58, tipL[0], tipL[1]);
        bctx.quadraticCurveTo(tipL[0] - t0 * L * 0.032, tipL[1] - t1 * L * 0.032, leftPts[1][0], leftPts[1][1]);
        for (let k = 2; k < N; k++) bctx.lineTo(leftPts[k][0], leftPts[k][1]);
        for (let k = N - 1; k >= 1; k--) bctx.lineTo(rightPts[k][0], rightPts[k][1]);
        bctx.quadraticCurveTo(tipR[0] - t0 * L * 0.032, tipR[1] - t1 * L * 0.032, tipR[0], tipR[1]);
        bctx.quadraticCurveTo(frontMid[0] - nx * span * 0.58, frontMid[1] - ny * span * 0.58, frontMid[0], frontMid[1]);
      } else {
        bctx.moveTo(leftPts[0][0], leftPts[0][1]);
        for (let k = 1; k < N; k++) bctx.lineTo(leftPts[k][0], leftPts[k][1]);
        for (let k = N - 1; k >= 0; k--) bctx.lineTo(rightPts[k][0], rightPts[k][1]);
      }
      bctx.closePath();
      bctx.fill();

      // 4) 新月形尾鳍
      const tailRoot = [sx[N - 2], sy[N - 2]];
      const tailMid = [sx[N - 1], sy[N - 1]];
      const tTailX = txArr[N - 1], tTailY = tyArr[N - 1];
      const nTailX = -tTailY, nTailY = tTailX;
      const upperTip = [tailMid[0] - tTailX * L * 0.13 + nTailX * L * 0.105, tailMid[1] - tTailY * L * 0.13 + nTailY * L * 0.105];
      const lowerTip = [tailMid[0] - tTailX * L * 0.095 - nTailX * L * 0.075, tailMid[1] - tTailY * L * 0.095 - nTailY * L * 0.075];
      const notch = [tailMid[0] - tTailX * L * 0.055, tailMid[1] - tTailY * L * 0.055];
      bctx.beginPath();
      bctx.moveTo(tailRoot[0], tailRoot[1]);
      bctx.quadraticCurveTo(tailMid[0] + nTailX * L * 0.04, tailMid[1] + nTailY * L * 0.04, upperTip[0], upperTip[1]);
      bctx.quadraticCurveTo(notch[0], notch[1], lowerTip[0], lowerTip[1]);
      bctx.quadraticCurveTo(tailMid[0] - nTailX * L * 0.03, tailMid[1] - nTailY * L * 0.03, tailRoot[0], tailRoot[1]);
      bctx.closePath();
      bctx.fill();

      // 5) 双髻鲨微眼点（保持躯干纯粹一体渐变剪影，无贯穿中轴线与多余描边）
      if (isHammer) {
        const span = L * 0.165;
        const t0 = txArr[0], t1 = tyArr[0];
        const nx = -t1, ny = t0;
        const hx0 = sx[0], hy0 = sy[0];
        bctx.fillStyle = isDark ? 'rgba(235, 248, 255, 0.90)' : 'rgba(15, 23, 42, 0.85)';
        for (const sign of [-1, 1]) {
          const ex = hx0 - t0 * L * 0.025 + sign * nx * span * 0.96;
          const ey = hy0 - t1 * L * 0.025 + sign * ny * span * 0.96;
          bctx.beginPath();
          bctx.arc(ex, ey, 1.15, 0, TAU);
          bctx.fill();
        }
      }

      bctx.save();
      bctx.globalCompositeOperation = 'destination-in';
      bctx.fillStyle = this._characterMask();
      bctx.fillRect(0, 0, this.w, this.h);
      bctx.restore();

      mainCtx.save();
      mainCtx.setTransform(1, 0, 0, 1, 0, 0);
      mainCtx.globalAlpha = (isDark ? 0.68 : 0.50) * depthAlpha;
      mainCtx.drawImage(buf, 0, 0);
      mainCtx.restore();
    }
  }


  window.QuickAskOcean = { SmoothOcean };
})();

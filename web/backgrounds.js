/* QuickAsk Interactive Background Scene Manager & Modular Canvas Scenes (Zero-dependency) */
(() => {
  'use strict';

  const TAU = Math.PI * 2;
  const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
  const lerp = (a, b, t) => a + (b - a) * t;

  function angleDiff(from, to) {
    let d = ((to - from + Math.PI) % TAU) - Math.PI;
    return d < -Math.PI ? d + TAU : d;
  }

  function parseCssAccentRgb(fallback) {
    try {
      const raw = getComputedStyle(document.documentElement).getPropertyValue('--accent-color').trim();
      const m = raw.match(/^#?([0-9a-f]{6})$/i);
      if (m) {
        const n = parseInt(m[1], 16);
        return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
      }
    } catch (_err) {
      // 忽略极端环境下样式未就绪
    }
    return fallback;
  }

  // ===========================================================================
  // 场景 1：磁力点阵（Magnetic Matrix）
  // Linear / Apple 风格精密微磁针阵列：光标实时磁力指向 + 移动尾迹 + 点击全屏弹性波浪
  // ===========================================================================
  class MagneticMatrixScene {
    constructor() {
      this.id = 'matrix';
      this.params = { density: 52, wave: 68 };
      this.w = 0;
      this.h = 0;
      this.cols = 0;
      this.rows = 0;
      this.spacing = 30;
      this.offsetX = 0;
      this.offsetY = 0;
      this.angles = new Float32Array(0);
      this.energies = new Float32Array(0);
      this.ripples = [];
    }

    setParams(patch) {
      if (!patch || typeof patch !== 'object') return;
      const prevDensity = this.params.density;
      if (patch.density !== undefined) {
        this.params.density = clamp(Math.round(Number(patch.density) || 52), 15, 100);
      }
      if (patch.wave !== undefined) {
        this.params.wave = clamp(Math.round(Number(patch.wave) || 68), 10, 100);
      }
      if (this.w > 0 && this.h > 0 && this.params.density !== prevDensity) {
        this.resize(this.w, this.h);
      }
    }

    resize(w, h) {
      this.w = w;
      this.h = h;
      // density: 15 -> ~42px 稀疏优雅, 52 -> ~31px 均衡精致, 100 -> ~21px 精密细腻
      const t = (this.params.density - 15) / 85;
      this.spacing = Math.round(lerp(42, 21, clamp(t, 0, 1)));
      this.cols = Math.max(4, Math.floor((w - 28) / this.spacing) + 1);
      this.rows = Math.max(4, Math.floor((h - 28) / this.spacing) + 1);
      this.offsetX = (w - (this.cols - 1) * this.spacing) * 0.5;
      this.offsetY = (h - (this.rows - 1) * this.spacing) * 0.5;
      const n = this.cols * this.rows;
      this.angles = new Float32Array(n);
      this.energies = new Float32Array(n);
      for (let r = 0; r < this.rows; r++) {
        for (let c = 0; c < this.cols; c++) {
          this.angles[r * this.cols + c] = -0.35 + Math.sin(c * 0.22 + r * 0.16) * 0.14;
        }
      }
    }

    onPointerDown(x, y) {
      const waveAmp = 0.55 + (this.params.wave / 100) * 0.95;
      this.ripples.push({
        x,
        y,
        r: 8,
        speed: 230 + this.params.wave * 2.1,
        maxR: Math.hypot(this.w, this.h) * 0.92,
        amp: waveAmp,
        life: 1,
      });
      if (this.ripples.length > 5) this.ripples.shift();
    }

    step(dt, time, pointer) {
      // 推进点击弹性波浪
      for (let i = this.ripples.length - 1; i >= 0; i--) {
        const rp = this.ripples[i];
        rp.r += rp.speed * dt;
        rp.life = Math.max(0, 1 - rp.r / rp.maxR);
        if (rp.life <= 0.005) this.ripples.splice(i, 1);
      }

      const influenceR = 185;
      const influenceR2 = influenceR * influenceR;
      const px = pointer.x;
      const py = pointer.y;
      const pInside = pointer.inside;
      const pSpeedBoost = clamp(pointer.speed / 1200, 0, 0.55);
      const decay = Math.exp(-3.4 * dt);
      const springK = 1 - Math.exp(-10.5 * dt);

      for (let r = 0; r < this.rows; r++) {
        const gy = this.offsetY + r * this.spacing;
        for (let c = 0; c < this.cols; c++) {
          const idx = r * this.cols + c;
          const gx = this.offsetX + c * this.spacing;

          // 静谧基础流场：缓慢柔顺的斜向微风律动
          let targetAngle = -0.32 + Math.sin(time * 0.55 + c * 0.24 + r * 0.18) * 0.22;
          let targetEnergy = 0;

          // 光标磁力场：连续高斯衰减，越近指向越精准、点亮越柔和
          if (pInside) {
            const dx = px - gx;
            const dy = py - gy;
            const d2 = dx * dx + dy * dy;
            if (d2 < influenceR2) {
              const d = Math.sqrt(d2);
              const u = d / influenceR;
              const gauss = Math.exp(-3.2 * u * u);
              const toPointer = Math.atan2(dy, dx);
              const diff = angleDiff(targetAngle, toPointer);
              targetAngle += diff * clamp(gauss * 1.15, 0, 1);
              targetEnergy = Math.max(targetEnergy, gauss * (0.78 + pSpeedBoost));
            }
          }

          // 点击弹性波浪：径向偏转与波峰高光
          for (let k = 0; k < this.ripples.length; k++) {
            const rp = this.ripples[k];
            const dx = gx - rp.x;
            const dy = gy - rp.y;
            const dist = Math.hypot(dx, dy);
            const band = dist - rp.r;
            if (Math.abs(band) < 68) {
              const env = Math.exp(-(band * band) / 1150) * rp.life * rp.amp;
              const radialAngle = Math.atan2(dy, dx);
              const waveTwist = Math.sin(band * 0.085) * 1.15 * env;
              targetAngle += angleDiff(targetAngle, radialAngle + waveTwist) * clamp(env * 1.1, 0, 0.95);
              targetEnergy = Math.max(targetEnergy, clamp(env * 1.05, 0, 1));
            }
          }

          const prevA = this.angles[idx];
          this.angles[idx] = prevA + angleDiff(prevA, targetAngle) * springK;
          const nextE = Math.max(this.energies[idx] * decay, targetEnergy);
          this.energies[idx] = nextE < 0.004 ? 0 : clamp(nextE, 0, 1.15);
        }
      }
    }

    render(ctx, theme, time, pointer) {
      const isLight = theme === 'light';
      const accent = parseCssAccentRgb(isLight ? { r: 2, g: 132, b: 199 } : { r: 56, g: 189, b: 248 });
      const baseRgb = isLight ? { r: 30, g: 48, b: 74 } : { r: 192, g: 210, b: 236 };
      const baseLen = clamp(this.spacing * 0.34, 6.5, 11.5);

      ctx.save();
      ctx.lineCap = 'round';

      // 光标极柔和径向气场（克制不刺眼）
      if (pointer.inside) {
        const g = ctx.createRadialGradient(pointer.x, pointer.y, 4, pointer.x, pointer.y, 175);
        g.addColorStop(0, `rgba(${accent.r},${accent.g},${accent.b},${isLight ? 0.08 : 0.11})`);
        g.addColorStop(0.55, `rgba(${accent.r},${accent.g},${accent.b},${isLight ? 0.025 : 0.035})`);
        g.addColorStop(1, `rgba(${accent.r},${accent.g},${accent.b},0)`);
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, this.w, this.h);
      }

      // 渲染每一根精密微磁针
      for (let r = 0; r < this.rows; r++) {
        const gy = this.offsetY + r * this.spacing;
        for (let c = 0; c < this.cols; c++) {
          const idx = r * this.cols + c;
          const gx = this.offsetX + c * this.spacing;
          const e = clamp(this.energies[idx], 0, 1);
          const ang = this.angles[idx];
          const breathe = 0.5 + 0.5 * Math.sin(time * 0.9 + c * 0.3 + r * 0.25);

          const len = baseLen * (0.9 + 0.1 * breathe + e * 0.42);
          const half = len * 0.5;
          const cos = Math.cos(ang);
          const sin = Math.sin(ang);

          // 弹性位移：被波浪/磁力激活时轻柔沿方向漂移 2~4px
          const shift = e * 2.8;
          const cx = gx + cos * shift;
          const cy = gy + sin * shift;

          const cr = Math.round(lerp(baseRgb.r, accent.r, clamp(e * 1.15, 0, 1)));
          const cg = Math.round(lerp(baseRgb.g, accent.g, clamp(e * 1.15, 0, 1)));
          const cb = Math.round(lerp(baseRgb.b, accent.b, clamp(e * 1.15, 0, 1)));
          const alpha = isLight
            ? (0.16 + 0.04 * breathe + e * 0.56)
            : (0.13 + 0.04 * breathe + e * 0.56);

          ctx.strokeStyle = `rgba(${cr},${cg},${cb},${alpha.toFixed(3)})`;
          ctx.lineWidth = 1.15 + e * 0.85;
          ctx.beginPath();
          ctx.moveTo(cx - cos * half, cy - sin * half);
          ctx.lineTo(cx + cos * half, cy + sin * half);
          ctx.stroke();

          // 激活磁针前端微光针尖
          if (e > 0.22) {
            ctx.fillStyle = `rgba(${accent.r},${accent.g},${accent.b},${(e * (isLight ? 0.62 : 0.72)).toFixed(3)})`;
            ctx.beginPath();
            ctx.arc(cx + cos * half, cy + sin * half, 1.15 + e * 0.65, 0, TAU);
            ctx.fill();
          }
        }
      }

      // 渲染点击弹性扩散细环
      for (let k = 0; k < this.ripples.length; k++) {
        const rp = this.ripples[k];
        const a = rp.life * (isLight ? 0.18 : 0.20);
        ctx.strokeStyle = `rgba(${accent.r},${accent.g},${accent.b},${a.toFixed(3)})`;
        ctx.lineWidth = 1.1;
        ctx.beginPath();
        ctx.arc(rp.x, rp.y, rp.r, 0, TAU);
        ctx.stroke();
      }

      ctx.restore();
    }
  }

  // ===========================================================================
  // 统一互动背景板管理器（兼容 SmoothOcean 全部 API，支持多场景即时热切换）
  // ===========================================================================
  const SCENE_CATALOG = [
    {
      id: 'ocean',
      labelZh: '深海鲨鱼',
      labelEn: 'Ocean',
      icon: '<path d="M6.5 12c2.8-4 7.5-5.2 12.5-2.6.8.4.8 1.5 0 2-5 2.6-9.7 1.4-12.5-2.6z"/><path d="M6.5 12L3 9.2v5.6L6.5 12z"/><circle cx="15.8" cy="11.2" r="0.8" fill="currentColor" stroke="none"/>',
      controls: [
        { key: 'shark_count', type: 'stepper', min: 0, max: 5, labelZh: '鲨鱼', labelEn: 'Sharks' },
        { key: 'fish_count', type: 'range', min: 0, max: 80, labelZh: '小鱼群', labelEn: 'Fish' },
      ],
    },
    {
      id: 'matrix',
      labelZh: '磁力点阵',
      labelEn: 'Matrix',
      icon: '<circle cx="6" cy="6" r="1.4" fill="currentColor" stroke="none"/><circle cx="12" cy="6" r="1.4" fill="currentColor" stroke="none"/><circle cx="18" cy="6" r="1.4" fill="currentColor" stroke="none"/><circle cx="6" cy="12" r="1.4" fill="currentColor" stroke="none"/><path d="M10.2 13.8l3.6-3.6"/><circle cx="18" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="6" cy="18" r="1.4" fill="currentColor" stroke="none"/><circle cx="12" cy="18" r="1.4" fill="currentColor" stroke="none"/><circle cx="18" cy="18" r="1.4" fill="currentColor" stroke="none"/>',
      controls: [
        { key: 'density', type: 'range', min: 15, max: 100, labelZh: '点阵密度', labelEn: 'Density' },
        { key: 'wave', type: 'range', min: 10, max: 100, labelZh: '波浪弹性', labelEn: 'Wave' },
      ],
    },
  ];

  class InteractiveBackgroundManager {
    constructor(canvas, theme = 'dark') {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.theme = theme === 'light' ? 'light' : 'dark';
      this.enabled = true;
      this._paused = false;
      this.sceneId = 'ocean';
      this.w = 0;
      this.h = 0;
      this.dpr = 1;
      this.time = 0;
      this.frameCount = 0;
      this.lastTs = 0;
      this.raf = 0;
      this.stillMode = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

      this.pointer = { x: -999, y: -999, vx: 0, vy: 0, speed: 0, inside: false };

      const SmoothOceanCtor = window.QuickAskOcean && window.QuickAskOcean.SmoothOcean;
      this._ocean = SmoothOceanCtor ? new SmoothOceanCtor(canvas, this.theme) : null;
      this._scenes = {
        matrix: new MagneticMatrixScene(),
      };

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

      this._syncActiveEngine();
    }

    _handleMove = (e) => {
      if (this.sceneId === 'ocean' || !this.enabled || this._paused) return;
      const rect = this.canvas.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;
      if (this.pointer.inside) {
        const dx = x - this.pointer.x;
        const dy = y - this.pointer.y;
        this.pointer.vx = lerp(this.pointer.vx, dx * 60, 0.35);
        this.pointer.vy = lerp(this.pointer.vy, dy * 60, 0.35);
        this.pointer.speed = Math.hypot(this.pointer.vx, this.pointer.vy);
      }
      this.pointer.x = x;
      this.pointer.y = y;
      this.pointer.inside = x >= 0 && x <= rect.width && y >= 0 && y <= rect.height;
    };

    _handleDown = (e) => {
      if (this.sceneId === 'ocean' || !this.enabled || this._paused) return;
      const rect = this.canvas.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;
      if (x < 0 || x > rect.width || y < 0 || y > rect.height) return;
      const sc = this._scenes[this.sceneId];
      if (sc && typeof sc.onPointerDown === 'function') {
        sc.onPointerDown(x, y);
        if (this.stillMode) this._renderCustom();
      }
    };

    _handleLeave = () => {
      this.pointer.inside = false;
      this.pointer.vx = 0;
      this.pointer.vy = 0;
      this.pointer.speed = 0;
    };

    _stopCustomLoop() {
      if (this.raf) {
        cancelAnimationFrame(this.raf);
        this.raf = 0;
      }
    }

    _startCustomLoop() {
      if (!this.enabled || this._paused || this.sceneId === 'ocean') return;
      this.resize();
      if (this.stillMode) {
        const sc = this._scenes[this.sceneId];
        if (sc) {
          sc.step(1 / 60, this.time, this.pointer);
          this._renderCustom();
        }
        return;
      }
      if (!this.raf) {
        this.lastTs = performance.now();
        this.raf = requestAnimationFrame(this._loop);
      }
    }

    _syncActiveEngine() {
      if (!this.enabled) {
        this._stopCustomLoop();
        if (this._ocean) this._ocean.setEnabled(false);
        if (this.ctx && this.canvas) {
          this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
        }
        return;
      }
      if (this.sceneId === 'ocean') {
        this._stopCustomLoop();
        if (this._ocean) {
          this._ocean.setTheme(this.theme);
          this._ocean.setEnabled(true);
          if (this._paused) this._ocean.pause();
          else {
            this._ocean.resize();
            this._ocean.resume();
          }
        }
      } else {
        if (this._ocean) this._ocean.setEnabled(false);
        this.resize();
        if (!this._paused) this._startCustomLoop();
      }
    }

    _loop = (ts) => {
      this.raf = 0;
      if (!this.enabled || this._paused || this.sceneId === 'ocean') return;
      const dt = clamp((ts - (this.lastTs || ts)) / 1000, 0.004, 0.05);
      this.lastTs = ts;
      this.time += dt;
      this.frameCount += 1;
      this.pointer.speed *= Math.exp(-6 * dt);
      const sc = this._scenes[this.sceneId];
      if (sc) {
        if (this.w < 2 || this.h < 2) this.resize();
        if (this.w >= 2 && this.h >= 2) {
          sc.step(dt, this.time, this.pointer);
          this._renderCustom();
        }
      }
      this.raf = requestAnimationFrame(this._loop);
    };

    _renderCustom() {
      const sc = this._scenes[this.sceneId];
      if (!sc || !this.ctx || this.w < 2 || this.h < 2) return;
      this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      this.ctx.clearRect(0, 0, this.w, this.h);
      sc.render(this.ctx, this.theme, this.time, this.pointer);
    }

    getAvailableScenes() {
      return SCENE_CATALOG.slice();
    }

    getScene() {
      return this.sceneId;
    }

    setScene(sceneId) {
      const raw = String(sceneId || 'ocean').trim().toLowerCase();
      const target = (raw === 'ocean' || this._scenes[raw]) ? raw : 'ocean';
      if (this.sceneId === target) return target;
      this.sceneId = target;
      this._syncActiveEngine();
      return target;
    }

    setSceneParams(sceneId, patch) {
      const sc = this._scenes[sceneId];
      if (sc && typeof sc.setParams === 'function') {
        sc.setParams(patch);
        if (this.sceneId === sceneId && this.stillMode && this.enabled) {
          this._renderCustom();
        }
      }
    }

    getSceneParams(sceneId) {
      const sc = this._scenes[sceneId];
      return sc && sc.params ? Object.assign({}, sc.params) : {};
    }

    setTheme(theme) {
      this.theme = theme === 'light' ? 'light' : 'dark';
      if (this._ocean) this._ocean.setTheme(this.theme);
      if (this.sceneId !== 'ocean' && this.stillMode && this.enabled) {
        this._renderCustom();
      }
    }

    setEnabled(flag) {
      this.enabled = !!flag;
      this._syncActiveEngine();
    }

    pause() {
      this._paused = true;
      this._stopCustomLoop();
      if (this._ocean) this._ocean.pause();
    }

    resume() {
      this._paused = false;
      if (!this.enabled) return;
      if (this.sceneId === 'ocean') {
        if (this._ocean) this._ocean.resume();
      } else {
        this._startCustomLoop();
      }
    }

    resize() {
      if (this.sceneId === 'ocean') {
        if (this._ocean) this._ocean.resize();
        return;
      }
      const cw = this.canvas.clientWidth;
      const ch = this.canvas.clientHeight;
      const rect = (cw >= 2 && ch >= 2) ? { width: cw, height: ch } : this.canvas.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) return;
      this.dpr = Math.min(window.devicePixelRatio || 1, 2);
      const nextW = Math.round(rect.width);
      const nextH = Math.round(rect.height);
      const changed = nextW !== this.w || nextH !== this.h;
      this.w = nextW;
      this.h = nextH;
      const bw = Math.round(nextW * this.dpr);
      const bh = Math.round(nextH * this.dpr);
      if (this.canvas.width !== bw || this.canvas.height !== bh) {
        this.canvas.width = bw;
        this.canvas.height = bh;
      }
      const sc = this._scenes[this.sceneId];
      if (sc && (changed || sc.w !== nextW || sc.h !== nextH)) {
        sc.resize(nextW, nextH);
      }
      if (this.stillMode && this.enabled) this._renderCustom();
    }

    setCounts(sharks, fish) {
      if (this._ocean && typeof this._ocean.setCounts === 'function') {
        this._ocean.setCounts(sharks, fish);
      }
    }

    getMetrics() {
      if (this.sceneId === 'ocean' && this._ocean) {
        return { scene: 'ocean', time: this._ocean.time, frames: this._ocean.frameCount };
      }
      return { scene: this.sceneId, time: this.time, frames: this.frameCount };
    }
  }

  window.QuickAskBackgrounds = {
    InteractiveBackgroundManager,
    SCENE_CATALOG,
  };
})();

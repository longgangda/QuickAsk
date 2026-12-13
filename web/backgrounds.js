/* QuickAsk Interactive Background Scene Manager & Modular Canvas Scenes (Zero-dependency) */
(() => {
  'use strict';

  const TAU = Math.PI * 2;
  const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
  // LeiBox Dot Grid Loader — https://leibox.pantoria.cn/docs/animations/ai-generating
  // Native DOM port of the preserved reference HTML. No iframe or runtime eval.
  // Adapted from AiImageGenerationEngine.js for QuickAsk's shared Canvas and clock.
  class DotGridScene {
    constructor() {
      this.params = { density: 52, wave: 68 };
    }

    setParams(patch) {
      if (Number.isFinite(patch.density)) this.params.density = clamp(patch.density, 15, 100);
      if (Number.isFinite(patch.wave)) this.params.wave = clamp(patch.wave, 10, 100);
    }

    resize(w, h) {
      this.w = w;
      this.h = h;
    }

    render(ctx, theme, time) {
      // 默认短边 20 行，长边补列，保持圆点等距。wave 沿用原配置字段。
      const rows = Math.round(10 + this.params.density / 5);
      const pitch = Math.min(this.w, this.h) / rows;
      const cols = Math.round(this.w / pitch);
      const lines = Math.round(this.h / pitch);
      const t = time * 1.2;
      const x1 = Math.sin(t * 0.7) * 90;
      const y1 = Math.cos(t * 1.1) * 70;
      const x2 = Math.sin(2 - t * 1.2) * 70;
      const y2 = Math.cos(t * 0.8 + 1.5) * 95;
      const pulse = (Math.sin(t * 0.35) + 1) / 2;
      const strength = this.params.wave / 68;
      const falloff = (x, y) => Math.pow(Math.max(0, 1 - Math.hypot(x, y) / 110), 1.4);
      ctx.fillStyle = theme === 'light' ? '#354158' : '#cbd5e1';
      for (let j = 0; j < lines; j++) {
        const y = j - (lines - 1) / 2;
        for (let i = 0; i < cols; i++) {
          const x = i - (cols - 1) / 2;
          const a = falloff(x * 18 - x1, y * 18 - y1);
          const b = falloff(x * 18 - x2, y * 18 - y2);
          const intensity = Math.min(1, (a + pulse * b) * strength);
          ctx.globalAlpha = 0.09 + intensity * 0.33;
          ctx.beginPath();
          ctx.arc(this.w / 2 + x * pitch, this.h / 2 + y * pitch,
            Math.min(pitch, 24) / 3 * (0.333 + 0.317 * intensity), 0, TAU);
          ctx.fill();
        }
      }
      ctx.globalAlpha = 1;
    }
  }

  const SCENE_CATALOG = [
    {
      id: 'ascii',
      labelZh: '字符鲨鱼',
      labelEn: 'ASCII sharks',
      icon: '<path d="M8 6L2 12l6 6M16 6l6 6-6 6M14 4l-4 16"/>',
      controls: [
        { key: 'shark_count', type: 'stepper', min: 0, max: 5, labelZh: '鲨鱼', labelEn: 'Sharks' },
        { key: 'fish_count', type: 'range', min: 0, max: 80, labelZh: '小鱼群', labelEn: 'Fish' },
      ],
    },
    {
      id: 'matrix',
      labelZh: '呼吸点阵',
      labelEn: 'Breathing dots',
      icon: '<circle cx="6" cy="6" r="1.4" fill="currentColor" stroke="none"/><circle cx="12" cy="6" r="1.4" fill="currentColor" stroke="none"/><circle cx="18" cy="6" r="1.4" fill="currentColor" stroke="none"/><circle cx="6" cy="12" r="1.4" fill="currentColor" stroke="none"/><path d="M10.2 13.8l3.6-3.6"/><circle cx="18" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="6" cy="18" r="1.4" fill="currentColor" stroke="none"/><circle cx="12" cy="18" r="1.4" fill="currentColor" stroke="none"/><circle cx="18" cy="18" r="1.4" fill="currentColor" stroke="none"/>',
      controls: [
        { key: 'density', type: 'range', min: 15, max: 100, labelZh: '点阵密度', labelEn: 'Density' },
        { key: 'wave', type: 'range', min: 10, max: 100, labelZh: '呼吸强度', labelEn: 'Pulse strength' },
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
      this.sceneId = 'ascii';
      this.w = 0;
      this.h = 0;
      this.dpr = 1;
      this.time = 0;
      this.frameCount = 0;
      this.lastTs = 0;
      this.raf = 0;
      this.stillMode = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

      const SmoothOceanCtor = window.QuickAskOcean && window.QuickAskOcean.SmoothOcean;
      this._ocean = SmoothOceanCtor ? new SmoothOceanCtor(canvas, this.theme) : null;
      this._scenes = {
        matrix: new DotGridScene(),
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
      canvas.addEventListener('contextrestored', this._onResize);

      this._syncActiveEngine();
    }

    _stopCustomLoop() {
      if (this.raf) {
        cancelAnimationFrame(this.raf);
        this.raf = 0;
      }
    }

    _startCustomLoop() {
      if (!this.enabled || this._paused || this._usesOcean) return;
      this.resize();
      if (this.stillMode) return;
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
      if (this._usesOcean) {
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
        if (!this._paused) this._startCustomLoop();
      }
    }

    _loop = (ts) => {
      this.raf = 0;
      if (!this.enabled || this._paused || this._usesOcean) return;
      const dt = clamp((ts - (this.lastTs || ts)) / 1000, 0.004, 0.05);
      this.lastTs = ts;
      this.time += dt;
      this.frameCount += 1;
      this._renderCustom();
      this.raf = requestAnimationFrame(this._loop);
    };

    _renderCustom() {
      const sc = this._scenes[this.sceneId];
      if (!sc || !this.ctx || this.w < 2 || this.h < 2) return;
      this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      this.ctx.clearRect(0, 0, this.w, this.h);
      sc.render(this.ctx, this.theme, this.time);
    }

    get _usesOcean() {
      return this.sceneId === 'ascii';
    }

    getAvailableScenes() {
      return SCENE_CATALOG.slice();
    }

    getScene() {
      return this.sceneId;
    }

    setScene(sceneId) {
      const raw = String(sceneId || 'ascii').trim().toLowerCase();
      const target = (raw === 'ascii' || this._scenes[raw]) ? raw : 'ascii';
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
      if (!this._usesOcean && this.stillMode && this.enabled) {
        this._renderCustom();
      }
    }

    setEnabled(flag) {
      if (this.enabled === !!flag) return;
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
      if (this._usesOcean) {
        if (this._ocean) this._ocean.resume();
      } else {
        this._startCustomLoop();
      }
    }

    resize() {
      if (this._usesOcean) {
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
      if (this.enabled && !this._paused) this._renderCustom();
    }

    setCounts(sharks, fish) {
      if (this._ocean && typeof this._ocean.setCounts === 'function') {
        this._ocean.setCounts(sharks, fish);
      }
    }

    getMetrics() {
      if (this._usesOcean && this._ocean) {
        return { scene: this.sceneId, time: this._ocean.time, frames: this._ocean.frameCount };
      }
      return { scene: this.sceneId, time: this.time, frames: this.frameCount };
    }
  }

  window.QuickAskBackgrounds = {
    InteractiveBackgroundManager,
    SCENE_CATALOG,
  };
})();

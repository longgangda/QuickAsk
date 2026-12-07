/*
 * QuickAsk Liquid Glass Engine
 * Adapted directly from shuding/liquid-glass (https://github.com/shuding/liquid-glass)
 *
 * MIT License
 * Copyright (c) 2025 Shu Ding
 *
 * 上游原版仓库已完整下载至本机：E:\QuickAsk_refs\liquid-glass\liquid-glass.js
 * 本文件保留了原项目的核心光学算法与 Shader 类：
 *   - smoothStep / length / roundedRectSDF / texture
 *   - Shader.updateShader() UV 位移采样、maxScale 归一化、R/G 通道贴图编码与 feDisplacementMap 驱动
 *   - 原版 fragment 凸透镜边缘折光曲线与 backdrop-filter: url(#filter) blur/contrast/brightness/saturate 组合
 *
 * 为适配 QuickAsk 桌面端（PyQt5 QtWebEngine / Chromium 83）所做的最小必要改造：
 *   1. 将原版「单个全屏可拖拽 300×200 浮窗」改为「驱动现有 UI 胶囊的多槽位 SVG 滤镜」（输入舱 + 设置/快捷胶囊）
 *   2. 对 feImage 同时写入 href 与 xlink:href 并加 preserveAspectRatio="none"，确保 Chromium 83 响应式铺满不同宽度的按钮
 *   3. 暴露统一配置对象 LIQUID_GLASS_CONFIG，并将 CSS backdrop-filter 光学参数同步写入 CSS 变量，改一处即全局生效
 *   4. 保留原版可拖拽浮窗体验为可选调试方法 window.QuickAskLiquidGlass.toggleDemoLens()（默认关闭）
 */

(function () {
  'use strict';

  /* ============================================================================
   * 🎛️ 液态玻璃参数总控台（改这里即可调节折射强度、模糊度、边缘厚度与通透感）
   * 修改后保存文件并重启 QuickAsk 即可生效；也可在控制台调用
   * window.QuickAskLiquidGlass.update({ composer: { refractScale: 0.7 } }) 实时预览
   * ============================================================================ */
  const LIQUID_GLASS_CONFIG = {
    // 总开关：false 时退回普通 CSS 磨砂玻璃
    enabled: true,

    // 1) 主输入舱（.composer）光学参数
    composer: {
      filterId: 'lgComposerFilter',
      width: 460,          // 位移贴图画布宽度（px），与输入舱典型宽度接近即可
      height: 44,          // 位移贴图画布高度（px）
      canvasDPI: 1,        // 贴图分辨率倍率（原版为 1；调至 2 更细腻但初始化略慢几毫秒）
      sdfWidth: 0.36,      // SDF 内部平直区半宽（原版 0.30；越大中间文字区越平、边缘折光带越细）
      sdfHeight: 0.24,     // SDF 内部平直区半高（原版 0.20）
      sdfRadius: 0.50,     // SDF 圆角半径（原版 0.60；越大越圆润）
      edgeOffset: 0.15,    // 边缘位移偏移量（原版 0.15；调小会让折光更往中间扩散）
      edgeSoftness: 0.80,  // smoothStep 过渡软硬度（原版 0.80；越小边缘弯折越陡峭锐利）
      refractScale: 0.36,  // 折射强度倍率（0=无折射，0.36=克制 UI 玻璃，1.0=shuding 原版强水滴放大）
      blurPx: 2.0,         // 背景模糊半径 px（原版 0.25；越低折射水波越明显，越高越像雾面磨砂）
      contrast: 1.20,      // 透射对比度（原版 1.20）
      brightness: 1.05,    // 透射亮度（原版 1.05）
      saturate: 1.20,      // 透射色彩饱和度（原版 1.10）
    },

    // 2) 小胶囊控件（.hero-chip / .toast-item / 设置页导航胶囊 / 分段开关 / 幽灵按钮）
    pill: {
      filterId: 'lgPillFilter',
      width: 160,
      height: 32,
      canvasDPI: 1,
      sdfWidth: 0.32,
      sdfHeight: 0.22,
      sdfRadius: 0.55,
      edgeOffset: 0.15,
      edgeSoftness: 0.80,
      refractScale: 0.42,
      blurPx: 1.8,
      contrast: 1.10,
      brightness: 1.03,
      saturate: 1.22,
    },
  };

  /* ---- 以下四个核心光学函数逐行沿用自 shuding/liquid-glass/liquid-glass.js ---- */
  function smoothStep(a, b, t) {
    t = Math.max(0, Math.min(1, (t - a) / (b - a)));
    return t * t * (3 - 2 * t);
  }

  function length(x, y) {
    return Math.sqrt(x * x + y * y);
  }

  function roundedRectSDF(x, y, width, height, radius) {
    const qx = Math.abs(x) - width + radius;
    const qy = Math.abs(y) - height + radius;
    return Math.min(Math.max(qx, qy), 0) + length(Math.max(qx, 0), Math.max(qy, 0)) - radius;
  }

  function texture(x, y) {
    return { type: 't', x: x, y: y };
  }

  function createDefaultFragment(slotCfg) {
    const sdfW = slotCfg.sdfWidth;
    const sdfH = slotCfg.sdfHeight;
    const sdfR = slotCfg.sdfRadius;
    const edgeOffset = slotCfg.edgeOffset;
    const edgeSoftness = slotCfg.edgeSoftness;
    return function (uv) {
      const ix = uv.x - 0.5;
      const iy = uv.y - 0.5;
      const distanceToEdge = roundedRectSDF(ix, iy, sdfW, sdfH, sdfR);
      const displacement = smoothStep(edgeSoftness, 0, distanceToEdge - edgeOffset);
      const scaled = smoothStep(0, 1, displacement);
      return texture(ix * scaled + 0.5, iy * scaled + 0.5);
    };
  }

  /* ---- 核心 Shader 类：直接基于 shuding/liquid-glass 的 Shader 引擎 ---- */
  class LiquidGlassShader {
    constructor(options) {
      const opts = options || {};
      this.id = opts.filterId || ('liquid-glass-' + Math.random().toString(36).substr(2, 9));
      this.width = Math.max(16, Math.round(opts.width || 160));
      this.height = Math.max(16, Math.round(opts.height || 32));
      this.canvasDPI = Math.max(0.5, Math.min(2, Number(opts.canvasDPI) || 1));
      this.refractScale = opts.refractScale !== undefined ? Number(opts.refractScale) : 1.0;
      this.fragment = opts.fragment || createDefaultFragment(opts);

      this.mouse = { x: 0.5, y: 0.5 };
      this.mouseUsed = false;
      this.lastMaxScale = 0;
      this.lastAppliedScale = 0;

      this.canvas = document.createElement('canvas');
      this.canvas.width = Math.round(this.width * this.canvasDPI);
      this.canvas.height = Math.round(this.height * this.canvasDPI);
      this.context = this.canvas.getContext('2d');

      this.filterEl = null;
      this.feImage = null;
      this.feDisplacementMap = null;
    }

    ensureFilterDom(defsEl) {
      let filter = document.getElementById(this.id);
      if (!filter) {
        filter = document.createElementNS('http://www.w3.org/2000/svg', 'filter');
        filter.setAttribute('id', this.id);
        defsEl.appendChild(filter);
      }
      filter.setAttribute('color-interpolation-filters', 'sRGB');
      filter.setAttribute('x', '0%');
      filter.setAttribute('y', '0%');
      filter.setAttribute('width', '100%');
      filter.setAttribute('height', '100%');

      const mapId = this.id + '_map';
      let feImage = filter.querySelector('feImage');
      if (!feImage) {
        feImage = document.createElementNS('http://www.w3.org/2000/svg', 'feImage');
        filter.appendChild(feImage);
      }
      feImage.setAttribute('id', mapId);
      feImage.setAttribute('result', mapId);
      feImage.setAttribute('x', '0');
      feImage.setAttribute('y', '0');
      feImage.setAttribute('width', '100%');
      feImage.setAttribute('height', '100%');
      feImage.setAttribute('preserveAspectRatio', 'none');

      let feDisp = filter.querySelector('feDisplacementMap');
      if (!feDisp) {
        feDisp = document.createElementNS('http://www.w3.org/2000/svg', 'feDisplacementMap');
        filter.appendChild(feDisp);
      }
      feDisp.setAttribute('in', 'SourceGraphic');
      feDisp.setAttribute('in2', mapId);
      feDisp.setAttribute('xChannelSelector', 'R');
      feDisp.setAttribute('yChannelSelector', 'G');

      this.filterEl = filter;
      this.feImage = feImage;
      this.feDisplacementMap = feDisp;
    }

    updateShader() {
      if (!this.context || !this.feImage || !this.feDisplacementMap) return;

      const self = this;
      const mouseProxy = new Proxy(this.mouse, {
        get: function (target, prop) {
          self.mouseUsed = true;
          return target[prop];
        },
      });
      this.mouseUsed = false;

      const w = Math.round(this.width * this.canvasDPI);
      const h = Math.round(this.height * this.canvasDPI);
      if (this.canvas.width !== w || this.canvas.height !== h) {
        this.canvas.width = w;
        this.canvas.height = h;
      }

      const data = new Uint8ClampedArray(w * h * 4);
      let maxScale = 0;
      const rawValues = [];

      for (let i = 0; i < data.length; i += 4) {
        const x = (i / 4) % w;
        const y = Math.floor(i / 4 / w);
        const pos = this.fragment({ x: x / w, y: y / h }, mouseProxy);
        const dx = pos.x * w - x;
        const dy = pos.y * h - y;
        maxScale = Math.max(maxScale, Math.abs(dx), Math.abs(dy));
        rawValues.push(dx, dy);
      }

      // 与 shuding/liquid-glass 保持一致的 maxScale 归一化
      maxScale = Math.max(1e-5, maxScale * 0.5);

      let index = 0;
      for (let i = 0; i < data.length; i += 4) {
        const r = rawValues[index++] / maxScale + 0.5;
        const g = rawValues[index++] / maxScale + 0.5;
        data[i] = r * 255;
        data[i + 1] = g * 255;
        data[i + 2] = 0;
        data[i + 3] = 255;
      }

      this.context.putImageData(new ImageData(data, w, h), 0, 0);
      const dataUrl = this.canvas.toDataURL();
      // 同时写入 href 与 xlink:href，确保 Chromium 83 (QtWebEngine 5.15) 稳定生效
      this.feImage.setAttribute('href', dataUrl);
      this.feImage.setAttributeNS('http://www.w3.org/1999/xlink', 'xlink:href', dataUrl);

      const appliedScale = Math.max(0, (maxScale / this.canvasDPI) * this.refractScale);
      this.lastMaxScale = maxScale / this.canvasDPI;
      this.lastAppliedScale = appliedScale;
      this.feDisplacementMap.setAttribute('scale', appliedScale.toFixed(2));
    }
  }

  function ensureSvgDefs() {
    let svg = document.getElementById('liquidGlassDefs');
    if (!svg) {
      svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('id', 'liquidGlassDefs');
      svg.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
      svg.setAttribute('width', '0');
      svg.setAttribute('height', '0');
      svg.setAttribute('aria-hidden', 'true');
      svg.style.cssText = 'position:absolute;width:0;height:0;pointer-events:none;';
      document.body.insertBefore(svg, document.body.firstChild);
    }
    let defs = svg.querySelector('defs');
    if (!defs) {
      defs = document.createElementNS('http://www.w3.org/2000/svg', 'defs');
      svg.appendChild(defs);
    }
    return defs;
  }

  function formatBackdropCss(slotCfg) {
    const blur = Math.max(0, Number(slotCfg.blurPx) || 0).toFixed(2).replace(/\.00$/, '');
    const contrast = Math.max(0.5, Number(slotCfg.contrast) || 1).toFixed(2).replace(/0$/, '').replace(/\.$/, '');
    const brightness = Math.max(0.5, Number(slotCfg.brightness) || 1).toFixed(2).replace(/0$/, '').replace(/\.$/, '');
    const saturate = Math.max(0.5, Number(slotCfg.saturate) || 1).toFixed(2).replace(/0$/, '').replace(/\.$/, '');
    return (
      'url(#' + slotCfg.filterId + ') ' +
      'blur(' + blur + 'px) ' +
      'contrast(' + contrast + ') ' +
      'brightness(' + brightness + ') ' +
      'saturate(' + saturate + ')'
    );
  }

  const state = {
    config: {
      enabled: LIQUID_GLASS_CONFIG.enabled,
      composer: Object.assign({}, LIQUID_GLASS_CONFIG.composer),
      pill: Object.assign({}, LIQUID_GLASS_CONFIG.pill),
    },
    shaders: {},
    demoLens: null,
  };

  function applyConfig() {
    const root = document.documentElement;
    if (
      !state.config.enabled ||
      (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches)
    ) {
      root.classList.remove('lg-ready');
      return;
    }

    try {
      const defs = ensureSvgDefs();
      ['composer', 'pill'].forEach(function (slotName) {
        const slotCfg = state.config[slotName];
        const shader = new LiquidGlassShader(slotCfg);
        shader.ensureFilterDom(defs);
        shader.updateShader();
        state.shaders[slotName] = shader;
      });

      root.style.setProperty('--lg-composer-backdrop', formatBackdropCss(state.config.composer));
      root.style.setProperty('--lg-pill-backdrop', formatBackdropCss(state.config.pill));
      root.classList.add('lg-ready');
    } catch (_e) {
      root.classList.remove('lg-ready');
    }
  }

  /* ---- 可选：一键呼出 shuding/liquid-glass 原版 300×200 可拖拽水滴镜片做对照体验 ---- */
  function toggleDemoLens() {
    if (state.demoLens) {
      state.demoLens.destroy();
      state.demoLens = null;
      return false;
    }
    const defs = ensureSvgDefs();
    const demoCfg = {
      filterId: 'lgShudingDemoFilter',
      width: 220,
      height: 120,
      canvasDPI: 1,
      sdfWidth: 0.3,
      sdfHeight: 0.2,
      sdfRadius: 0.6,
      edgeOffset: 0.15,
      edgeSoftness: 0.8,
      refractScale: 1.0,
    };
    const shader = new LiquidGlassShader(demoCfg);
    shader.ensureFilterDom(defs);
    shader.updateShader();

    const box = document.createElement('div');
    box.style.cssText =
      'position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);' +
      'width:' + demoCfg.width + 'px;height:' + demoCfg.height + 'px;' +
      'border-radius:120px;overflow:hidden;cursor:grab;z-index:9999;' +
      'border:1px solid rgba(255,255,255,0.28);' +
      'box-shadow:0 8px 24px rgba(0,0,0,0.28);' +
      'backdrop-filter:url(#' + demoCfg.filterId + ') blur(0.25px) contrast(1.2) brightness(1.05) saturate(1.1);' +
      '-webkit-backdrop-filter:url(#' + demoCfg.filterId + ') blur(0.25px) contrast(1.2) brightness(1.05) saturate(1.1);';

    let dragging = false;
    let sx = 0, sy = 0, ix = 0, iy = 0;
    const onDown = function (e) {
      dragging = true;
      box.style.cursor = 'grabbing';
      sx = e.clientX;
      sy = e.clientY;
      const r = box.getBoundingClientRect();
      ix = r.left;
      iy = r.top;
      e.preventDefault();
    };
    const onMove = function (e) {
      if (!dragging) return;
      box.style.left = Math.max(8, Math.min(window.innerWidth - demoCfg.width - 8, ix + e.clientX - sx)) + 'px';
      box.style.top = Math.max(8, Math.min(window.innerHeight - demoCfg.height - 8, iy + e.clientY - sy)) + 'px';
      box.style.transform = 'none';
    };
    const onUp = function () {
      dragging = false;
      box.style.cursor = 'grab';
    };
    box.addEventListener('mousedown', onDown);
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
    document.body.appendChild(box);

    state.demoLens = {
      destroy: function () {
        box.removeEventListener('mousedown', onDown);
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
        box.remove();
        if (shader.filterEl) shader.filterEl.remove();
      },
    };
    return true;
  }

  window.LIQUID_GLASS_CONFIG = LIQUID_GLASS_CONFIG;
  window.QuickAskLiquidGlass = {
    source: 'https://github.com/shuding/liquid-glass',
    Shader: LiquidGlassShader,
    smoothStep: smoothStep,
    roundedRectSDF: roundedRectSDF,
    getConfig: function () {
      return {
        enabled: state.config.enabled,
        composer: Object.assign({}, state.config.composer),
        pill: Object.assign({}, state.config.pill),
      };
    },
    getMetrics: function () {
      const out = {};
      Object.keys(state.shaders).forEach(function (k) {
        const s = state.shaders[k];
        out[k] = {
          filterId: s.id,
          width: s.width,
          height: s.height,
          rawMaxScale: Number(s.lastMaxScale.toFixed(2)),
          appliedScale: Number(s.lastAppliedScale.toFixed(2)),
        };
      });
      return out;
    },
    update: function (patch) {
      if (!patch || typeof patch !== 'object') return;
      if (patch.enabled !== undefined) state.config.enabled = !!patch.enabled;
      if (patch.composer && typeof patch.composer === 'object') {
        Object.assign(state.config.composer, patch.composer);
      }
      if (patch.pill && typeof patch.pill === 'object') {
        Object.assign(state.config.pill, patch.pill);
      }
      applyConfig();
    },
    reset: function () {
      state.config.enabled = LIQUID_GLASS_CONFIG.enabled;
      state.config.composer = Object.assign({}, LIQUID_GLASS_CONFIG.composer);
      state.config.pill = Object.assign({}, LIQUID_GLASS_CONFIG.pill);
      applyConfig();
    },
    toggleDemoLens: toggleDemoLens,
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', applyConfig);
  } else {
    applyConfig();
  }
})();

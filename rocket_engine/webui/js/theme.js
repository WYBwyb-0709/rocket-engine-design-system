/* ==========================================================================
   主题（主色）设置：HSL 令牌派生 + 本地/服务端双持久化
   ========================================================================== */
(function () {
  "use strict";

  const { $, $$, esc, toast, openModal } = UI;

  const STORAGE_KEY = "rocket_theme_v19";
  const DEFAULTS = { hue: 260, sat: 100, light: 73.5 };
  const PRESETS = [
    { name: "紫晶", hue: 260, sat: 100, light: 73.5 },
    { name: "靛蓝", hue: 222, sat: 92, light: 70 },
    { name: "青瓷", hue: 182, sat: 56, light: 68 },
    { name: "琥珀", hue: 38, sat: 95, light: 64 },
    { name: "赤铜", hue: 12, sat: 78, light: 66 },
    { name: "苔绿", hue: 132, sat: 42, light: 66 },
    { name: "冷银", hue: 236, sat: 16, light: 78 },
  ];

  let current = Object.assign({}, DEFAULTS);

  function clamp(value, min, max, fallback) {
    const number = Number(value);
    if (!Number.isFinite(number)) return fallback;
    return Math.min(max, Math.max(min, number));
  }

  function normalize(raw) {
    const data = raw || {};
    return {
      hue: Math.round(clamp(data.hue, 0, 360, DEFAULTS.hue)),
      sat: Math.round(clamp(data.sat, 0, 100, DEFAULTS.sat)),
      light: Math.round(clamp(data.light, 30, 92, DEFAULTS.light) * 10) / 10,
    };
  }

  function apply(raw) {
    current = normalize(raw);
    const root = document.documentElement;
    root.style.setProperty("--accent-h", String(current.hue));
    root.style.setProperty("--accent-s", current.sat + "%");
    root.style.setProperty("--accent-l", current.light + "%");
    return Object.assign({}, current);
  }

  function accentCss() {
    try {
      const value = getComputedStyle(document.documentElement)
        .getPropertyValue("--violet").trim();
      return value || "hsl(260 100% 73.5%)";
    } catch (_) {
      return "hsl(260 100% 73.5%)";
    }
  }

  function readLocal() {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      return raw ? normalize(JSON.parse(raw)) : null;
    } catch (_) {
      return null;
    }
  }

  function writeLocal(theme) {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(theme));
    } catch (_) {
      /* 隐私模式 / 无存储时忽略 */
    }
  }

  async function init() {
    const local = readLocal();
    if (local) apply(local);
    try {
      const data = await Api.get("/api/settings/theme");
      if (data && data.theme) {
        apply(data.theme);
        writeLocal(current);
      }
    } catch (_) {
      /* 服务未就绪时沿用本地缓存 */
    }
  }

  function swatchHTML() {
    return PRESETS.map((item) =>
      `<button class="theme-swatch" type="button" data-hue="${item.hue}" ` +
        `data-sat="${item.sat}" data-light="${item.light}">` +
        `<span class="theme-swatch__dot" style="background:hsl(${item.hue} ${item.sat}% ${item.light}%)"></span>` +
        `${esc(item.name)}</button>`).join("");
  }

  function open() {
    const initial = Object.assign({}, current);
    const body =
      `<div class="theme-preview">` +
        `<div class="theme-orb"></div>` +
        `<div class="theme-ramp"><span></span><span></span><span></span><span></span></div>` +
      `</div>` +
      `<div class="theme-row">` +
        `<span class="theme-row__label">色相 / HUE</span>` +
        `<input type="range" id="theme-hue" min="0" max="360" step="1" value="${current.hue}">` +
        `<span class="theme-row__value" id="theme-hue-val">${current.hue}°</span>` +
      `</div>` +
      `<div class="theme-row">` +
        `<span class="theme-row__label">饱和 / SAT</span>` +
        `<input type="range" id="theme-sat" min="0" max="100" step="1" value="${current.sat}">` +
        `<span class="theme-row__value" id="theme-sat-val">${current.sat}%</span>` +
      `</div>` +
      `<div class="theme-row">` +
        `<span class="theme-row__label">亮度 / LIGHT</span>` +
        `<input type="range" id="theme-light" min="30" max="92" step="0.5" value="${current.light}">` +
        `<span class="theme-row__value" id="theme-light-val">${current.light}%</span>` +
      `</div>` +
      `<div class="theme-swatches">${swatchHTML()}</div>` +
      `<div class="note" style="margin-top:16px"><span>配色写入 <b>~\\rocket_theme_v19.json</b>，重启后仍然生效；` +
        `只改变强调色，不改变布局与计算。</span></div>` +
      `<div class="form-error" id="theme-error"></div>`;

    let saved = false;
    const modal = openModal({
      index: "T1",
      title: "界面配色",
      sub: "THEME / ACCENT CHANNEL",
      narrow: true,
      body,
      footer:
        `<button class="btn" id="theme-reset" type="button">恢复默认</button>` +
        `<button class="btn" data-close type="button">取消</button>` +
        `<button class="btn btn--primary" id="theme-save" type="button">保存配色</button>`,
      onClose: () => {
        if (!saved) apply(initial);
      },
    });

    const hue = $("#theme-hue", modal.overlay);
    const sat = $("#theme-sat", modal.overlay);
    const light = $("#theme-light", modal.overlay);
    const hueValue = $("#theme-hue-val", modal.overlay);
    const satValue = $("#theme-sat-val", modal.overlay);
    const lightValue = $("#theme-light-val", modal.overlay);
    const error = $("#theme-error", modal.overlay);

    function sync(theme) {
      hue.value = theme.hue;
      sat.value = theme.sat;
      light.value = theme.light;
      hueValue.textContent = theme.hue + "°";
      satValue.textContent = theme.sat + "%";
      lightValue.textContent = theme.light + "%";
      $$(".theme-swatch", modal.overlay).forEach((button) => {
        const match = Number(button.dataset.hue) === theme.hue &&
          Number(button.dataset.sat) === theme.sat &&
          Number(button.dataset.light) === theme.light;
        button.classList.toggle("is-on", match);
      });
    }

    function preview() {
      apply({ hue: hue.value, sat: sat.value, light: light.value });
      hueValue.textContent = hue.value + "°";
      satValue.textContent = sat.value + "%";
      lightValue.textContent = String(Number(light.value).toFixed(1)) + "%";
      $$(".theme-swatch", modal.overlay).forEach((button) => {
        button.classList.toggle("is-on",
          Number(button.dataset.hue) === Number(hue.value) &&
          Number(button.dataset.sat) === Number(sat.value) &&
          Number(button.dataset.light) === Number(light.value));
      });
    }

    [hue, sat, light].forEach((input) => input.addEventListener("input", preview));

    $$(".theme-swatch", modal.overlay).forEach((button) => {
      button.addEventListener("click", () => {
        sync(apply({
          hue: button.dataset.hue,
          sat: button.dataset.sat,
          light: button.dataset.light,
        }));
      });
    });

    $("#theme-reset", modal.overlay).addEventListener("click", () => {
      sync(apply(DEFAULTS));
    });

    $("#theme-save", modal.overlay).addEventListener("click", async () => {
      const button = $("#theme-save", modal.overlay);
      const payload = Object.assign({}, current);
      error.textContent = "";
      button.disabled = true;
      button.textContent = "保存中…";
      try {
        await Api.post("/api/settings/theme", { theme: payload });
        writeLocal(payload);
        saved = true;
        toast("配色已保存，重启后生效", "ok");
        modal.close();
      } catch (err) {
        error.textContent = err.message || "保存失败";
        button.disabled = false;
        button.textContent = "保存配色";
      }
    });

    sync(current);
  }

  window.Theme = {
    init,
    open,
    apply,
    accentCss,
    defaults: DEFAULTS,
    presets: PRESETS,
    current: () => Object.assign({}, current),
  };
})();

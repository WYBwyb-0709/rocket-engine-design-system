/* ==========================================================================
   通用 UI：弹窗 / 提示 / 状态
   ========================================================================== */
(function () {
  "use strict";

  const $ = (selector, root) => (root || document).querySelector(selector);
  const $$ = (selector, root) => Array.from((root || document).querySelectorAll(selector));

  function esc(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]));
  }

  function fmt(value, digits) {
    const number = Number(value);
    if (!Number.isFinite(number)) return "—";
    if (digits !== undefined) return number.toFixed(digits);
    if (Math.abs(number) >= 1000) return number.toFixed(0);
    if (Math.abs(number) >= 100) return number.toFixed(1);
    if (Math.abs(number) >= 10) return number.toFixed(1);
    return number.toFixed(2);
  }

  function setStatus(text, tone) {
    const sys = $("#sys");
    if (sys) sys.className = "sys sys--" + (tone || "idle");
    const label = $("#sys-text");
    if (label) label.textContent = text;
  }

  function toast(message, level) {
    const root = $("#toast-root");
    if (!root) return;
    const node = document.createElement("div");
    node.className = "toast toast--" + (level || "info");
    node.textContent = message;
    root.appendChild(node);
    setTimeout(() => {
      node.classList.add("is-out");
      setTimeout(() => node.remove(), 220);
    }, 3600);
  }

  function openModal(options) {
    const opts = options || {};
    const root = $("#modal-root");
    const overlay = document.createElement("div");
    overlay.className = "overlay";
    let classes = "modal";
    if (opts.wide) classes += " modal--wide";
    if (opts.narrow) classes += " modal--narrow";
    if (opts.viewer) classes += " modal--viewer";
    overlay.innerHTML =
      `<div class="${classes}" role="dialog" aria-modal="true" aria-label="${esc(opts.title || "对话框")}">` +
        `<header class="modal__head">` +
          (opts.index ? `<div class="modal__index">${esc(opts.index)}</div>` : "") +
          `<div><div class="modal__title">${esc(opts.title || "")}</div>` +
          (opts.sub ? `<div class="modal__sub">${esc(opts.sub)}</div>` : "") +
          `</div>` +
          `<button class="modal__close" type="button" aria-label="关闭">×</button>` +
        `</header>` +
        `<div class="modal__body">${opts.body || ""}</div>` +
        (opts.footer ? `<footer class="modal__foot">${opts.footer}</footer>` : "") +
      `</div>`;
    root.appendChild(overlay);

    const dialog = $(".modal", overlay);
    let closed = false;
    function close() {
      if (closed) return;
      closed = true;
      overlay.remove();
      document.removeEventListener("keydown", onKey, true);
      if (typeof opts.onClose === "function") opts.onClose();
    }
    function onKey(event) {
      if (event.key === "Escape" && document.querySelector(".overlay:last-of-type") === overlay) {
        event.preventDefault();
        event.stopPropagation();
        close();
      }
    }
    overlay.addEventListener("mousedown", (event) => {
      if (event.target === overlay) close();
    });
    $(".modal__close", overlay).addEventListener("click", close);
    $$("[data-close]", overlay).forEach((button) => button.addEventListener("click", close));
    document.addEventListener("keydown", onKey, true);

    const focusTarget = overlay.querySelector("input, select, textarea, button.btn--primary");
    if (focusTarget) setTimeout(() => focusTarget.focus(), 30);

    return {
      overlay,
      dialog,
      close,
      body: $(".modal__body", overlay),
      footer: $(".modal__foot", overlay),
    };
  }

  function confirm(title, message, okLabel) {
    return new Promise((resolve) => {
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        resolve(value);
      };
      const modal = openModal({
        index: "?",
        title,
        sub: "CONFIRM / 确认",
        narrow: true,
        body: `<div class="help">${message}</div>`,
        footer: `<button class="btn" data-close type="button">取消</button>` +
          `<button class="btn btn--primary" id="confirm-ok" type="button">${esc(okLabel || "确认")}</button>`,
        onClose: () => finish(false),
      });
      $("#confirm-ok", modal.overlay).addEventListener("click", () => {
        finish(true);
        modal.close();
      });
    });
  }

  function kv(items) {
    const rows = items.map((item) => {
      const tone = item.tone ? ` is-${item.tone}` : "";
      return `<div class="kv__item"><div class="kv__label">${esc(item.label)}</div>` +
        `<div class="kv__value${tone}">${esc(item.value)}` +
        (item.unit ? `<small>${esc(item.unit)}</small>` : "") + `</div></div>`;
    }).join("");
    return `<div class="kv">${rows}</div>`;
  }

  function banner(label, text, value, tone) {
    return `<div class="result-banner${tone ? " is-" + tone : ""}">` +
      `<div><div class="result-banner__label">${esc(label)}</div>` +
      `<div class="result-banner__text">${text}</div></div>` +
      (value !== undefined && value !== null
        ? `<div class="result-banner__value">${esc(value)}</div>` : "") +
      `</div>`;
  }

  window.UI = { $, $$, esc, fmt, toast, setStatus, openModal, confirm, kv, banner };
})();

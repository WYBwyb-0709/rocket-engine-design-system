/* ==========================================================================
   玻璃交互：指针高光、背景视差
   ========================================================================== */
(function () {
  "use strict";

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let raf = 0;
  let pointer = { x: 0, y: 0 };
  let current = { x: 0, y: 0 };

  function bindGlass(root) {
    const panels = Array.from(root.querySelectorAll(".glass"));
    panels.forEach((panel) => {
      panel.addEventListener("pointermove", (event) => {
        const rect = panel.getBoundingClientRect();
        const x = ((event.clientX - rect.left) / Math.max(rect.width, 1)) * 100;
        const y = ((event.clientY - rect.top) / Math.max(rect.height, 1)) * 100;
        panel.style.setProperty("--mx", `${x.toFixed(2)}%`);
        panel.style.setProperty("--my", `${y.toFixed(2)}%`);
      });
      panel.addEventListener("pointerleave", () => {
        panel.style.setProperty("--mx", "22%");
        panel.style.setProperty("--my", "-6%");
      });
    });
  }

  function bindParallax() {
    if (reduceMotion) return;
    const layers = Array.from(document.querySelectorAll("[data-parallax]"));
    if (!layers.length) return;
    window.addEventListener("pointermove", (event) => {
      pointer.x = (event.clientX / window.innerWidth - 0.5) * 2;
      pointer.y = (event.clientY / window.innerHeight - 0.5) * 2;
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        current.x += (pointer.x - current.x) * 0.08;
        current.y += (pointer.y - current.y) * 0.08;
        layers.forEach((layer) => {
          const strength = Number(layer.dataset.parallax || 8);
          layer.style.transform =
            `translate3d(${(-current.x * strength).toFixed(2)}px, ` +
            `${(-current.y * strength).toFixed(2)}px, 0)`;
        });
      });
    }, { passive: true });
  }

  function init() {
    bindGlass(document);
    bindParallax();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }

  window.GlassFX = { bindGlass };
})();

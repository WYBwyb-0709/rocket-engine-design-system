/* ==========================================================================
   轻量 SVG 图表（零依赖）
   ========================================================================== */
(function () {
  "use strict";

  let uid = 0;

  function accent() {
    try {
      const value = getComputedStyle(document.documentElement)
        .getPropertyValue("--violet").trim();
      return value || "#a678ff";
    } catch (_) {
      return "#a678ff";
    }
  }

  function palette() {
    return [accent(), "#5fe3b4", "#f5b301", "#6aa8ff"];
  }

  function esc(value) {
    return String(value).replace(/[&<>"]/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;",
    }[ch]));
  }

  function fmt(value, digits) {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
    const number = Number(value);
    if (digits !== undefined) return number.toFixed(digits);
    if (Math.abs(number) >= 1000) return number.toFixed(0);
    if (Math.abs(number) >= 100) return number.toFixed(1);
    if (Math.abs(number) >= 10) return number.toFixed(1);
    return number.toFixed(2);
  }

  function niceTicks(min, max, count) {
    if (!Number.isFinite(min) || !Number.isFinite(max)) return [0, 1];
    if (min === max) {
      const pad = Math.abs(min) * 0.1 || 1;
      min -= pad;
      max += pad;
    }
    const span = max - min;
    const step0 = span / Math.max(count, 1);
    const magnitude = Math.pow(10, Math.floor(Math.log10(step0)));
    const residual = step0 / magnitude;
    let step = magnitude;
    if (residual >= 7.5) step = magnitude * 10;
    else if (residual >= 3.5) step = magnitude * 5;
    else if (residual >= 1.5) step = magnitude * 2;
    const start = Math.ceil(min / step) * step;
    const ticks = [];
    for (let value = start; value <= max + step * 0.5; value += step) {
      ticks.push(Number(value.toFixed(10)));
    }
    return ticks.length ? ticks : [min, max];
  }

  function heatColor(t) {
    const clamped = Math.max(0, Math.min(1, t));
    const hue = 268 - 224 * clamped;
    const sat = 76 + 10 * clamped;
    const light = 64 - 8 * clamped;
    return `hsl(${hue.toFixed(1)} ${sat.toFixed(1)}% ${light.toFixed(1)}%)`;
  }

  function svgWrap(width, height, inner, label) {
    return `<svg class="chart" viewBox="0 0 ${width} ${height}" role="img" ` +
      `aria-label="${esc(label || "chart")}" preserveAspectRatio="none">${inner}</svg>`;
  }

  function lineChart(container, options) {
    const width = 520;
    const height = options.height || 210;
    const margin = { left: 40, right: 14, top: 16, bottom: 28 };
    const innerW = width - margin.left - margin.right;
    const innerH = height - margin.top - margin.bottom;
    const xValues = (options.x || []).map(Number);
    const series = (options.series || []).filter((item) => item && item.values);
    if (!xValues.length || !series.length) {
      container.innerHTML = `<div class="log__empty">暂无数据</div>`;
      return;
    }

    let yMin = Infinity;
    let yMax = -Infinity;
    series.forEach((item) => item.values.forEach((value) => {
      const number = Number(value);
      if (Number.isFinite(number)) {
        yMin = Math.min(yMin, number);
        yMax = Math.max(yMax, number);
      }
    }));
    if (!Number.isFinite(yMin)) { yMin = 0; yMax = 1; }
    if (yMin === yMax) { yMin -= 1; yMax += 1; }
    const yPad = (yMax - yMin) * 0.08;
    yMin = options.zero ? Math.min(0, yMin) : yMin - yPad;
    yMax += yPad;
    const xMin = Math.min(...xValues);
    const xMax = Math.max(...xValues);
    const spanX = xMax - xMin || 1;

    const sx = (value) => margin.left + ((value - xMin) / spanX) * innerW;
    const sy = (value) => margin.top + innerH - ((value - yMin) / (yMax - yMin)) * innerH;

    const yTicks = niceTicks(yMin, yMax, 4);
    const xTickCount = 5;
    const xTicks = [];
    for (let i = 0; i < xTickCount; i += 1) {
      xTicks.push(xMin + (spanX * i) / (xTickCount - 1));
    }

    let inner = "";
    yTicks.forEach((tick) => {
      const y = sy(tick);
      inner += `<line class="grid-line" x1="${margin.left}" y1="${y}" x2="${width - margin.right}" y2="${y}"/>`;
      inner += `<text x="${margin.left - 6}" y="${y + 3}" text-anchor="end">${esc(fmt(tick))}</text>`;
    });
    xTicks.forEach((tick) => {
      const x = sx(tick);
      inner += `<line class="grid-line" x1="${x}" y1="${margin.top}" x2="${x}" y2="${margin.top + innerH}"/>`;
      inner += `<text x="${x}" y="${height - 9}" text-anchor="middle">${esc(fmt(tick))}</text>`;
    });
    inner += `<line class="axis-line" x1="${margin.left}" y1="${margin.top + innerH}" x2="${width - margin.right}" y2="${margin.top + innerH}"/>`;
    inner += `<line class="axis-line" x1="${margin.left}" y1="${margin.top}" x2="${margin.left}" y2="${margin.top + innerH}"/>`;

    series.forEach((item, index) => {
      const colors = palette();
      const color = item.color || colors[index % colors.length];
      const points = item.values.map((value, i) => {
        const number = Number(value);
        return Number.isFinite(number) ? [sx(xValues[i]), sy(number)] : null;
      }).filter(Boolean);
      if (!points.length) return;
      const line = points.map((point) => `${point[0].toFixed(1)},${point[1].toFixed(1)}`).join(" ");
      if (item.area !== false) {
        const gradientId = `grad-${++uid}`;
        const top = margin.top;
        const bottom = margin.top + innerH;
        inner += `<defs><linearGradient id="${gradientId}" x1="0" y1="0" x2="0" y2="1">` +
          `<stop offset="0%" stop-color="${color}" stop-opacity="0.30"/>` +
          `<stop offset="100%" stop-color="${color}" stop-opacity="0"/>` +
          `</linearGradient></defs>`;
        const areaPoints = `${points[0][0].toFixed(1)},${bottom} ${line} ` +
          `${points[points.length - 1][0].toFixed(1)},${bottom}`;
        inner += `<polygon class="series-area" points="${areaPoints}" fill="url(#${gradientId})"/>`;
      }
      inner += `<polyline class="series-line" points="${line}" stroke="${color}"/>`;
      points.forEach((point, i) => {
        const value = item.values[i];
        inner += `<circle class="dot" cx="${point[0].toFixed(1)}" cy="${point[1].toFixed(1)}" ` +
          `r="2.2" fill="${color}"><title>${esc(item.name || "")}: ${esc(fmt(value))}</title></circle>`;
      });
    });

    container.innerHTML = svgWrap(width, height, inner, options.label || "line chart");
  }

  function scatterChart(container, options) {
    const width = 520;
    const height = options.height || 232;
    const margin = { left: 42, right: 14, top: 16, bottom: 28 };
    const innerW = width - margin.left - margin.right;
    const innerH = height - margin.top - margin.bottom;
    const points = (options.points || []).filter((point) =>
      Number.isFinite(Number(point[options.xKey])) &&
      Number.isFinite(Number(point[options.yKey])) &&
      Number.isFinite(Number(point[options.valueKey])));
    if (!points.length) {
      container.innerHTML = `<div class="log__empty">暂无数据</div>`;
      return;
    }
    const xs = points.map((point) => Number(point[options.xKey]));
    const ys = points.map((point) => Number(point[options.yKey]));
    const values = points.map((point) => Number(point[options.valueKey]));
    let xMin = Math.min(...xs);
    let xMax = Math.max(...xs);
    let yMin = Math.min(...ys);
    let yMax = Math.max(...ys);
    if (xMin === xMax) { xMin -= 1; xMax += 1; }
    if (yMin === yMax) { yMin -= 1; yMax += 1; }
    const xPad = (xMax - xMin) * 0.06;
    const yPad = (yMax - yMin) * 0.08;
    xMin -= xPad; xMax += xPad; yMin -= yPad; yMax += yPad;
    const vMin = Math.min(...values);
    const vMax = Math.max(...values);
    const spanV = vMax - vMin || 1;
    const sx = (value) => margin.left + ((value - xMin) / (xMax - xMin)) * innerW;
    const sy = (value) => margin.top + innerH - ((value - yMin) / (yMax - yMin)) * innerH;

    const yTicks = niceTicks(yMin, yMax, 4);
    const xTicks = niceTicks(xMin, xMax, 4);
    let inner = "";
    yTicks.forEach((tick) => {
      const y = sy(tick);
      inner += `<line class="grid-line" x1="${margin.left}" y1="${y}" x2="${width - margin.right}" y2="${y}"/>`;
      inner += `<text x="${margin.left - 6}" y="${y + 3}" text-anchor="end">${esc(fmt(tick))}</text>`;
    });
    xTicks.forEach((tick) => {
      const x = sx(tick);
      inner += `<line class="grid-line" x1="${x}" y1="${margin.top}" x2="${x}" y2="${margin.top + innerH}"/>`;
      inner += `<text x="${x}" y="${height - 9}" text-anchor="middle">${esc(fmt(tick))}</text>`;
    });
    inner += `<line class="axis-line" x1="${margin.left}" y1="${margin.top + innerH}" x2="${width - margin.right}" y2="${margin.top + innerH}"/>`;
    inner += `<line class="axis-line" x1="${margin.left}" y1="${margin.top}" x2="${margin.left}" y2="${margin.top + innerH}"/>`;

    const sorted = points.map((point, index) => ({ point, value: values[index] }))
      .sort((a, b) => a.value - b.value);
    sorted.forEach(({ point, value }) => {
      const t = (value - vMin) / spanV;
      const x = sx(Number(point[options.xKey]));
      const y = sy(Number(point[options.yKey]));
      inner += `<circle class="dot" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="4.2" ` +
        `fill="${heatColor(t)}" fill-opacity="0.92">` +
        `<title>Pc ${esc(fmt(point.Pc))} MPa · MR ${esc(fmt(point.mr))} · ` +
        `${esc(options.valueLabel || "")} ${esc(fmt(value))} ${esc(options.unit || "")}</title></circle>`;
    });

    container.innerHTML = svgWrap(width, height, inner, options.label || "scatter chart");
  }

  function barChart(container, options) {
    const items = options.items || [];
    const width = 520;
    const rowHeight = 30;
    const height = Math.max(110, items.length * rowHeight + 24);
    if (!items.length) {
      container.innerHTML = `<div class="log__empty">暂无数据</div>`;
      return;
    }
    const labelWidth = 64;
    const valueWidth = 78;
    const innerW = width - labelWidth - valueWidth - 16;
    const max = Math.max(...items.map((item) => Math.abs(Number(item.value) || 0)), 1e-9);
    let inner = "";
    items.forEach((item, index) => {
      const value = Number(item.value) || 0;
      const ratio = Math.abs(value) / max;
      const y = 14 + index * rowHeight;
      const barW = Math.max(2, ratio * innerW);
      inner += `<text x="0" y="${y + 14}" fill="#a9a3ba">${esc(item.label)}</text>`;
      inner += `<rect x="${labelWidth}" y="${y + 4}" width="${innerW}" height="12" rx="2" ` +
        `fill="rgba(255,255,255,.04)"/>`;
      inner += `<rect x="${labelWidth}" y="${y + 4}" width="${barW.toFixed(1)}" height="12" rx="2" ` +
        `fill="${item.color || accent()}" fill-opacity="0.8"/>`;
      inner += `<text x="${width - valueWidth + 4}" y="${y + 14}" text-anchor="start">` +
        `${esc(item.display !== undefined ? item.display : fmt(value))}</text>`;
    });
    container.innerHTML = svgWrap(width, height, inner, options.label || "bar chart");
  }

  window.Charts = { lineChart, scatterChart, barChart, heatColor, fmt };
})();

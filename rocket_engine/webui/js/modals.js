/* ==========================================================================
   结果面板 / 对话框
   ========================================================================== */
(function () {
  "use strict";

  const { $, esc, fmt, openModal, kv, banner, toast } = UI;
  const Modals = {};

  function accent() {
    try {
      const value = getComputedStyle(document.documentElement)
        .getPropertyValue("--violet").trim();
      return value || "#a678ff";
    } catch (_) {
      return "#a678ff";
    }
  }

  function componentCard(item, index) {
    const integrated = Boolean(item.included_in);
    const mass = integrated
      ? `<span class="comp-card__mass">集成<small>计入 ${esc(item.included_in)}</small></span>`
      : `<span class="comp-card__mass">${esc(fmt(item.mass_kg, 2))}<small>kg</small></span>`;
    const dims = (item.dims || []).map((dim) =>
      `<span class="comp-chip">${esc(dim.label)} <b>${esc(dim.value)}</b></span>`).join("");
    const basis = (item.basis || []).map((line) => `<li>${esc(line)}</li>`).join("");
    return `<article class="comp-card" data-cat="${esc(item.category)}">` +
      `<div class="comp-card__head">` +
        `<span class="comp-card__idx">${String(index + 1).padStart(2, "0")}</span>` +
        `<span class="comp-card__name">${esc(item.name)}</span>` +
        `<span class="comp-card__cat">${esc(item.category)}</span>` +
        mass +
      `</div>` +
      `<div class="comp-card__meta">` +
        `<span>数量 <b>×${esc(item.qty)}</b></span>` +
        `<span>材料 <b>${esc(item.material)}</b></span>` +
        `<span>口径 <b>${integrated ? "集成" : "干重"}</b></span>` +
      `</div>` +
      (dims ? `<div class="comp-chips">${dims}</div>` : "") +
      (basis ? `<ul class="comp-card__basis">${basis}</ul>` : "") +
      (item.notes ? `<div class="comp-card__note">${esc(item.notes)}</div>` : "") +
      `</article>`;
  }

  function normalizedDesign(raw) {
    const source = raw || {};
    const components = source.components || [];
    const summary = source.component_summary || source.summary || {};
    const cycle = source.cycle || summary.cycle || {};
    return {
      components,
      summary,
      cycle,
      checks: source.component_checks || [],
      pressure: source.pressure_budget || {},
      flows: source.flows || {},
    };
  }

  Modals.components = function (rawDesign) {
    const design = normalizedDesign(rawDesign);
    if (!design.components.length) {
      toast("当前结果没有部件清单，请先完成设计", "warn");
      return;
    }
    const summary = design.summary;
    const cycle = design.cycle || {};
    const categories = {};
    design.components.forEach((item) => {
      categories[item.category] = (categories[item.category] || 0) + 1;
    });
    const catNames = Object.keys(categories);
    const failCount = design.checks.filter((item) => item.status !== "pass").length;

    const filters = catNames.map((name) =>
      `<button class="comp-filter" data-cat="${esc(name)}" type="button">` +
        `${esc(name)} <b>${categories[name]}</b></button>`).join("");

    let body = banner(
      "ASSEMBLY / 整机部件构成",
      `${esc(cycle.name || "循环方式待定")} · ${esc(cycle.reason || "由总体参数推导")}`,
      `${fmt(summary.engine_dry_mass_kg, 1)} kg`);

    body += kv([
      { label: "发动机干重", value: fmt(summary.engine_dry_mass_kg, 1), unit: "kg" },
      { label: "含贮箱干重", value: fmt(summary.stage_dry_mass_kg, 1), unit: "kg" },
      { label: "发动机推重比", value: fmt(summary.engine_twr, 1) },
      { label: "比质量", value: fmt(summary.specific_mass_kg_per_kN, 2), unit: "kg/kN" },
      { label: "涡轮泵功率", value: fmt(summary.pump_power_kW, 0), unit: "kW" },
      { label: "涡轮泵转速", value: fmt(summary.turbopump_rpm, 0), unit: "rpm" },
      { label: "喷注压降", value: fmt(summary.injector_dp_MPa, 2), unit: "MPa" },
      { label: "冷却压降", value: fmt(summary.cooling_dp_MPa, 2), unit: "MPa" },
      { label: "推进剂装载", value: fmt(summary.propellant_load_kg, 1), unit: "kg" },
      { label: "部件数量", value: fmt(summary.component_count, 0) },
      { label: "总流量", value: fmt(summary.m_dot_total_kg_s, 2), unit: "kg/s" },
      { label: "闭环校验", value: failCount ? `${failCount} 项关注` : "全部通过" },
    ]);

    body += `<div class="comp-toolbar" id="comp-toolbar">` +
      `<button class="comp-filter is-on" data-cat="*" type="button">全部 <b>${design.components.length}</b></button>` +
      filters + `</div>` +
      `<div class="comp-list" id="comp-list">` +
      design.components.map(componentCard).join("") + `</div>`;

    if (design.checks.length) {
      body += `<div class="group__label" style="margin:20px 0 6px">闭环校验 <span>CLOSED-LOOP CHECKS</span></div>` +
        design.checks.map((item) =>
          `<div class="comp-check">` +
            `<span class="comp-check__flag is-${esc(item.status)}">${esc(item.status.toUpperCase())}</span>` +
            `<span class="comp-check__name">${esc(item.name)}</span>` +
            `<span class="comp-check__value">${esc(item.value)}</span>` +
            `<span class="comp-check__detail">${esc(item.detail)}</span>` +
          `</div>`).join("");
    }

    if (design.pressure && design.pressure.chamber_MPa !== undefined) {
      const p = design.pressure;
      body += `<div class="group__label" style="margin:20px 0 6px">压力预算 <span>PRESSURE BUDGET</span></div>` +
        kv([
          { label: "主室压力", value: fmt(p.chamber_MPa, 2), unit: "MPa" },
          { label: "喷注压降", value: fmt(p.injector_dp_MPa, 2), unit: "MPa" },
          { label: "管路压降", value: fmt(p.line_dp_MPa, 2), unit: "MPa" },
          { label: "冷却压降", value: fmt(p.cooling_dp_MPa, 2), unit: "MPa" },
          { label: "液氧泵出口", value: fmt(p.pump_discharge_ox_MPa, 2), unit: "MPa" },
          { label: "燃料泵出口", value: fmt(p.pump_discharge_fuel_MPa, 2), unit: "MPa" },
        ]);
    }

    body += `<div class="note" style="margin-top:16px"><span>部件质量均为概念级一维估算；` +
      `涡轮泵、阀门与传感器采用以 100 kN 级为锚点的经验相关式，详细设计需替换为厂商数据。</span></div>`;

    const modal = openModal({
      index: "B1",
      title: "整机部件清单",
      sub: `COMPONENT BREAKDOWN / ${design.components.length} ITEMS`,
      wide: true,
      body,
      footer: `<span class="stamp">${design.components.length} ITEMS · ${failCount ? failCount + " WARN" : "ALL PASS"}</span>` +
        `<button class="btn" id="comp-export" type="button">导出 HTML 报告</button>` +
        `<button class="btn" data-close type="button">关闭</button>`,
    });

    const toolbar = $("#comp-toolbar", modal.overlay);
    const list = $("#comp-list", modal.overlay);
    toolbar.addEventListener("click", (event) => {
      const button = event.target.closest(".comp-filter");
      if (!button) return;
      const category = button.dataset.cat;
      Array.from(toolbar.querySelectorAll(".comp-filter")).forEach((item) => {
        item.classList.toggle("is-on", item === button);
      });
      Array.from(list.children).forEach((card) => {
        card.hidden = !(category === "*" || card.dataset.cat === category);
      });
    });

    $("#comp-export", modal.overlay).addEventListener("click", async () => {
      try {
        await Api.saveUrl("/api/report?format=html", "rocket_report.html");
        toast("报告已导出", "ok");
      } catch (error) {
        if (error.message !== "已取消保存") toast(error.message, "err");
      }
    });
  };

  Modals.scanDialog = function (onRun) {
    const body =
      `<div class="grid-2">` +
        `<div class="field"><span class="field__label">室压下限<span class="field__unit">MPa</span></span>` +
          `<input class="input" id="scan-pc-min" type="number" step="0.1" value="4.0"></div>` +
        `<div class="field"><span class="field__label">室压上限<span class="field__unit">MPa</span></span>` +
          `<input class="input" id="scan-pc-max" type="number" step="0.1" value="10.0"></div>` +
        `<div class="field"><span class="field__label">混合比下限<span class="field__unit">O/F</span></span>` +
          `<input class="input" id="scan-mr-min" type="number" step="0.1" value="2.8"></div>` +
        `<div class="field"><span class="field__label">混合比上限<span class="field__unit">O/F</span></span>` +
          `<input class="input" id="scan-mr-max" type="number" step="0.1" value="4.0"></div>` +
        `<div class="field"><span class="field__label">扫描步数<span class="field__unit">每轴</span></span>` +
          `<input class="input" id="scan-steps" type="number" step="1" min="2" max="16" value="8"></div>` +
      `</div>` +
      `<div class="note" style="margin-top:14px"><span>扫描按“步数 × 步数”运行，8 步即 64 个设计点。每个点都会做热力学、冷却与壁厚计算，可能需要数分钟。</span></div>` +
      `<div class="form-error" id="scan-error"></div>`;
    const modal = openModal({
      index: "A1",
      title: "参数扫描",
      sub: "PARAMETER SWEEP / Pc × MR",
      body,
      footer: `<span class="stamp">2D SWEEP</span>` +
        `<button class="btn" data-close type="button">取消</button>` +
        `<button class="btn btn--primary" id="scan-run" type="button">开始扫描</button>`,
    });
    $("#scan-run", modal.overlay).addEventListener("click", () => {
      const pcMin = Number($("#scan-pc-min", modal.overlay).value);
      const pcMax = Number($("#scan-pc-max", modal.overlay).value);
      const mrMin = Number($("#scan-mr-min", modal.overlay).value);
      const mrMax = Number($("#scan-mr-max", modal.overlay).value);
      const steps = Math.round(Number($("#scan-steps", modal.overlay).value));
      const error = $("#scan-error", modal.overlay);
      if (!(pcMin > 0 && pcMax > pcMin)) { error.textContent = "室压范围无效"; return; }
      if (!(mrMin > 0 && mrMax > mrMin)) { error.textContent = "混合比范围无效"; return; }
      if (!(steps >= 2 && steps <= 16)) { error.textContent = "步数需在 2–16 之间"; return; }
      modal.close();
      onRun({ pc_min: pcMin, pc_max: pcMax, mr_min: mrMin, mr_max: mrMax, steps });
    });
  };

  Modals.estimate = function (result) {
    const c = result.chamber || {};
    const cool = result.cooling || {};
    const warnings = result.warnings || [];
    const comp = result.component_summary || {};
    const cycle = result.cycle || comp.cycle || {};
    let body = banner(
      "ESTIMATE / 快速估算",
      `${esc(result.fuel || "—")} / ${esc(result.oxidizer || "—")} · ${esc(result.material || "—")}`,
      `${fmt(c.Isp, 1)} s`);
    body += kv([
      { label: "燃烧温度", value: fmt(c.Tc, 0), unit: "K" },
      { label: "比热比", value: fmt(c.k, 3) },
      { label: "特征速度 c*", value: fmt(c.c_star, 1), unit: "m/s" },
      { label: "理论比冲", value: fmt(c.Isp, 2), unit: "s" },
      { label: "推力系数", value: fmt(c.Cf, 3) },
      { label: "喉部直径", value: fmt(Number(c.Dt) * 1000, 2), unit: "mm" },
      { label: "出口直径", value: fmt(Number(c.De) * 1000, 2), unit: "mm" },
      { label: "面积比", value: fmt(c.ar_e, 2) },
      { label: "推力室长度", value: fmt(Number(c.L_total) * 1000, 1), unit: "mm" },
      { label: "冷却通道", value: fmt(cool.N, 0) },
      { label: "通道尺寸", value: `${fmt(cool.h_mm, 2)} × ${fmt(cool.w_mm, 2)}`, unit: "mm" },
      { label: "热壁温度", value: fmt(cool.T_wall_est, 0), unit: "K" },
      { label: "冷却压降", value: fmt(cool.dp_kPa, 1), unit: "kPa" },
      { label: "冷却流速", value: fmt(cool.v_actual, 1), unit: "m/s" },
      { label: "雷诺数", value: fmt(cool.Re, 0) },
      { label: "冷却剂", value: esc(result.coolant || "—") },
      { label: "循环方式", value: cycle.name || "—" },
      { label: "发动机干重", value: fmt(comp.engine_dry_mass_kg, 1), unit: "kg" },
      { label: "发动机推重比", value: fmt(comp.engine_twr, 1) },
      { label: "部件数量", value: fmt(comp.component_count, 0) },
    ]);
    if (result.chem_warning) {
      body += `<div class="note" style="margin-top:12px"><span>热力学警告：${esc(result.chem_warning)}</span></div>`;
    }
    if (warnings.length) {
      body += `<div class="note" style="margin-top:12px"><span>${esc(warnings.join("；"))}</span></div>`;
    }
    body += `<div class="note" style="margin-top:12px"><span>快速估算不生成网格；需要三维预览、报告与导出时请执行完整设计。` +
      `部件质量与闭环校验已包含在估算结果中。</span></div>`;
    const modal = openModal({
      index: "E0",
      title: "快速估算",
      sub: "QUICK ESTIMATE",
      body,
      footer: `<button class="btn" id="est-components" type="button">查看部件清单</button>` +
        `<button class="btn" data-close type="button">关闭</button>`,
    });
    $("#est-components", modal.overlay).addEventListener("click", () => {
      modal.close();
      Modals.components(result);
    });
  };

  Modals.scan = function (result, handlers) {
    const points = result.points || [];
    if (!points.length) {
      toast("扫描没有有效设计点", "warn");
      return;
    }
    const best = result.best || points.reduce((a, b) => (b.Isp > a.Isp ? b : a), points[0]);
    const mapped = points.map((point) => Object.assign({}, point, {
      dp_kpa: Number(point.dp || 0) * 1000,
      q_mw: Number(point.q_wall || 0) / 1e6,
    }));
    const body =
      banner("BEST / 最佳比冲",
        `Pc ${fmt(best.Pc, 2)} MPa · MR ${fmt(best.mr, 2)} · 壁厚 ${fmt(best.t_wall, 2)} mm`,
        `${fmt(best.Isp, 1)} s`) +
      `<div class="heat-legend"><span>低</span><span class="heat-legend__bar"></span><span>高</span>` +
        `<span class="heat-legend__axis">横轴 Pc / MPa · 纵轴 MR / O/F</span></div>` +
      `<div class="chart-grid">` +
        `<div class="chart-card"><div class="chart-card__head"><span class="chart-card__title">比冲 / Isp</span><span class="chart-card__unit">s</span></div><div id="scan-chart-isp"></div></div>` +
        `<div class="chart-card"><div class="chart-card__head"><span class="chart-card__title">壁厚 / WALL</span><span class="chart-card__unit">mm</span></div><div id="scan-chart-wall"></div></div>` +
        `<div class="chart-card"><div class="chart-card__head"><span class="chart-card__title">压降 / ΔP</span><span class="chart-card__unit">kPa</span></div><div id="scan-chart-dp"></div></div>` +
        `<div class="chart-card"><div class="chart-card__head"><span class="chart-card__title">热流 / Q_WALL</span><span class="chart-card__unit">MW/m²</span></div><div id="scan-chart-q"></div></div>` +
      `</div>` +
      `<div class="table-wrap" style="margin-top:12px;max-height:250px"><table class="table">` +
        `<thead><tr><th>Pc<br>MPa</th><th>MR</th><th>Isp<br>s</th><th>Tc<br>K</th><th>通道</th><th>壁厚<br>mm</th><th>ΔP<br>kPa</th><th>热流<br>MW/m²</th></tr></thead>` +
        `<tbody>` + mapped.slice().sort((a, b) => b.Isp - a.Isp).slice(0, 12).map((point) => {
          const isBest = point.Pc === best.Pc && point.mr === best.mr;
          return `<tr class="${isBest ? "is-best" : ""}"><td>${fmt(point.Pc, 2)}</td><td>${fmt(point.mr, 2)}</td>` +
            `<td>${fmt(point.Isp, 1)}</td><td>${fmt(point.Tc, 0)}</td><td>${fmt(point.N, 0)}</td>` +
            `<td>${fmt(point.t_wall, 2)}</td><td>${fmt(point.dp_kpa, 1)}</td><td>${fmt(point.q_mw, 2)}</td></tr>`;
        }).join("") +
        `</tbody></table></div>` +
      `<div class="note" style="margin-top:10px"><span>表中按比冲排序显示前 12 个点；各图颜色独立映射，暖色为该图数值较大者。</span></div>`;

    const modal = openModal({
      index: "A2",
      title: "参数扫描结果",
      sub: `PARAMETER SWEEP / ${points.length} POINTS`,
      wide: true,
      body,
      footer: `<span class="stamp">${points.length} VALID POINTS</span>` +
        `<button class="btn" id="scan-csv" type="button">导出 CSV</button>` +
        `<button class="btn btn--primary" id="scan-apply" type="button">应用最佳点</button>` +
        `<button class="btn" data-close type="button">关闭</button>`,
    });

    const chartOpts = { points: mapped, xKey: "Pc", yKey: "mr", xLabel: "Pc", yLabel: "MR" };
    Charts.scatterChart($("#scan-chart-isp", modal.overlay), Object.assign({}, chartOpts, {
      valueKey: "Isp", valueLabel: "Isp", unit: "s", label: "比冲扫描",
    }));
    Charts.scatterChart($("#scan-chart-wall", modal.overlay), Object.assign({}, chartOpts, {
      valueKey: "t_wall", valueLabel: "壁厚", unit: "mm", label: "壁厚扫描",
    }));
    Charts.scatterChart($("#scan-chart-dp", modal.overlay), Object.assign({}, chartOpts, {
      valueKey: "dp_kpa", valueLabel: "压降", unit: "kPa", label: "压降扫描",
    }));
    Charts.scatterChart($("#scan-chart-q", modal.overlay), Object.assign({}, chartOpts, {
      valueKey: "q_mw", valueLabel: "热流", unit: "MW/m²", label: "热流扫描",
    }));

    $("#scan-apply", modal.overlay).addEventListener("click", () => {
      modal.close();
      if (handlers && handlers.onApply) handlers.onApply(best);
    });
    $("#scan-csv", modal.overlay).addEventListener("click", () => {
      if (handlers && handlers.onCsv) handlers.onCsv();
    });
  };

  Modals.sensitivity = function (result) {
    const data = result.results || {};
    const entries = Object.entries(data);
    const items = entries.map(([key, item]) => ({
      label: key === "Pc" ? "室压 Pc" : "混合比 MR",
      value: Number(item.sensitivity) || 0,
      display: `${fmt(item.sensitivity, 2)} s/%`,
      color: key === "Pc" ? accent() : "#5fe3b4",
    }));
    let body = banner("SENSITIVITY / 敏感度", "参数扰动 ±20% 时比冲的变化率", null);
    body += `<div class="chart-card"><div class="chart-card__head"><span class="chart-card__title">敏感度</span><span class="chart-card__unit">s / %</span></div><div id="sens-chart"></div></div>`;
    body += `<div class="table-wrap" style="margin-top:12px"><table class="table"><thead><tr>` +
      `<th>参数</th><th>基准值</th><th>基准比冲 s</th><th>敏感度 s/%</th><th>影响范围 s</th>` +
      `</tr></thead><tbody>` + entries.map(([key, item]) => {
        const base = key === "Pc" ? `${fmt(Number(item.base) / 1e6, 2)} MPa` : fmt(item.base, 3);
        const range = Array.isArray(item.impact_range) ? item.impact_range : [];
        return `<tr><td>${key === "Pc" ? "室压" : "混合比"}</td><td>${base}</td>` +
          `<td>${fmt(item.base_Isp, 2)}</td><td>${fmt(item.sensitivity, 3)}</td>` +
          `<td>${fmt(range[0], 2)} – ${fmt(range[1], 2)}</td></tr>`;
      }).join("") + `</tbody></table></div>`;
    body += `<div class="note" style="margin-top:10px"><span>敏感度为单位百分比变化对应的比冲变化；数值越大，说明该参数越值得优先调优。</span></div>`;
    const modal = openModal({
      index: "A3",
      title: "敏感度分析",
      sub: "SENSITIVITY / ±20%",
      body,
      footer: `<button class="btn" data-close type="button">关闭</button>`,
    });
    Charts.barChart($("#sens-chart", modal.overlay), { items, label: "敏感度" });
  };

  Modals.curves = function (result) {
    const points = result.points || [];
    if (!points.length) {
      toast("没有性能曲线数据", "warn");
      return;
    }
    const sea = points[0];
    const vac = points[points.length - 1];
    const x = points.map((point) => Number(point.altitude) / 1000);
    let body = banner("PERFORMANCE / 高度特性",
      `海平面 ${fmt(sea.Isp, 1)} s → 真空 ${fmt(vac.Isp, 1)} s · 真空推力 ${fmt(Number(vac.thrust) / 1000, 1)} kN`,
      `${fmt(vac.Isp, 1)} s`);
    body += `<div class="chart-grid">` +
      `<div class="chart-card"><div class="chart-card__head"><span class="chart-card__title">比冲 / Isp</span><span class="chart-card__unit">s · 高度 km</span></div><div id="curve-isp"></div></div>` +
      `<div class="chart-card"><div class="chart-card__head"><span class="chart-card__title">推力 / THRUST</span><span class="chart-card__unit">kN · 高度 km</span></div><div id="curve-thrust"></div></div>` +
      `</div>`;
    body += `<div class="note" style="margin-top:12px"><span>曲线基于标准大气模型与固定面积比计算；真空比冲为理想膨胀值 × 喷管效率。</span></div>`;
    const modal = openModal({
      index: "A4",
      title: "性能曲线",
      sub: "PERFORMANCE / ALTITUDE",
      wide: true,
      body,
      footer: `<button class="btn" data-close type="button">关闭</button>`,
    });
    Charts.lineChart($("#curve-isp", modal.overlay), {
      x,
      series: [
        { name: "Isp", values: points.map((point) => point.Isp), color: accent() },
        { name: "Isp_vac", values: points.map((point) => point.Isp_vac), color: "#5fe3b4", area: false },
      ],
      label: "比冲随高度",
    });
    Charts.lineChart($("#curve-thrust", modal.overlay), {
      x,
      series: [{ name: "推力", values: points.map((point) => Number(point.thrust) / 1000), color: "#f5b301" }],
      label: "推力随高度",
    });
  };

  Modals.stress = function (result) {
    const stress = result.stress || {};
    const margin = Number(stress.margin) || 0;
    const tone = margin >= 0.2 ? "ok" : margin >= 0 ? "warn" : "bad";
    let body = banner(
      "STRESS / 薄壁评估",
      `${esc(result.material || "—")} · 壁厚 ${fmt(result.t_wall_mm, 2)} mm · 屈服 ${fmt(stress.yield_strength, 0)} MPa`,
      `${margin >= 0 ? "+" : ""}${fmt(margin, 2)}`,
      tone === "ok" ? "" : tone);
    body += kv([
      { label: "环向应力", value: fmt(stress.hoop_stress, 1), unit: "MPa" },
      { label: "轴向应力", value: fmt(stress.axial_stress, 1), unit: "MPa" },
      { label: "热应力", value: fmt(stress.thermal_stress, 1), unit: "MPa" },
      { label: "von Mises", value: fmt(stress.von_mises, 1), unit: "MPa", tone: tone === "bad" ? "bad" : "" },
      { label: "屈服强度", value: fmt(stress.yield_strength, 1), unit: "MPa" },
      { label: "安全系数", value: fmt(stress.safety_factor, 2) },
      { label: "安全裕度", value: `${margin >= 0 ? "+" : ""}${fmt(margin, 2)}`, tone },
      { label: "壁温差 ΔT", value: fmt(stress.delta_T_wall, 0), unit: "K" },
      { label: "热壁温度", value: fmt(stress.T_wall_used, 0), unit: "K" },
      { label: "冷壁温度", value: fmt(stress.T_wall_cool, 0), unit: "K" },
      { label: "内衬材料", value: esc(stress.liner_material || "—") },
      { label: "工况", value: margin >= 0 ? "满足" : "不满足", tone },
    ]);
    body += `<div class="note" style="margin-top:12px"><span>简化薄壁圆筒 + 温差热应力评估，用于快速筛选；最终设计请使用有限元分析复核。</span></div>`;
    openModal({
      index: "A5",
      title: "应力分析",
      sub: "STRESS / THIN WALL",
      body,
      footer: `<button class="btn" data-close type="button">关闭</button>`,
    });
  };

  Modals.optimize = function (result, handlers) {
    let body;
    let footer = `<button class="btn" data-close type="button">关闭</button>`;
    if (result.success) {
      body = banner("OPTIMIZATION / 最优解", "差分进化已收敛", `${fmt(result.Isp, 2)} s`);
      body += kv([
        { label: "室压", value: fmt(result.Pc_MPa, 2), unit: "MPa" },
        { label: "混合比", value: fmt(result.mr, 3) },
        { label: "比冲", value: fmt(result.Isp, 2), unit: "s" },
      ]);
      body += `<div class="note" style="margin-top:12px"><span>应用后只更新输入参数；需要重新设计才能得到对应的几何与冷却结果。</span></div>`;
      footer = `<button class="btn btn--primary" id="opt-apply" type="button">应用到参数</button>` + footer;
    } else {
      body = banner("OPTIMIZATION / 未收敛", "本次搜索没有找到更优解，可放宽参数范围后重试", null, "warn");
      body += `<div class="note" style="margin-top:12px"><span>常见原因：目标函数平台区过宽、迭代次数不足、或边界内没有可行设计。</span></div>`;
    }
    const modal = openModal({
      index: "A6",
      title: "设计优化",
      sub: "OPTIMIZATION / DIFFERENTIAL EVOLUTION",
      body,
      footer,
    });
    if (result.success) {
      $("#opt-apply", modal.overlay).addEventListener("click", () => {
        modal.close();
        if (handlers && handlers.onApply) {
          handlers.onApply({ pc: Number(result.Pc_MPa).toFixed(2), mr: Number(result.mr).toFixed(3) });
        }
      });
    }
  };

  Modals.alloy = function (onCreated) {
    const elements = ["Ni", "Cr", "Fe", "Mo", "Nb", "Ti", "Al", "Co", "W"];
    const defaults = { Ni: 58, Cr: 20, Fe: 10, Mo: 5, Nb: 4, Ti: 1, Al: 1, Co: 1, W: 0 };
    const inputs = elements.map((element) =>
      `<div class="field"><span class="field__label">${element}<span class="field__unit">wt%</span></span>` +
      `<input class="input alloy-el" data-element="${element}" type="number" step="0.1" min="0" value="${defaults[element]}"></div>`).join("");
    const body =
      `<div class="grid-3" style="margin-bottom:16px">` +
        `<div class="field"><span class="field__label">密度<span class="field__unit">kg/m³</span></span><input class="input" id="alloy-density" type="number" value="8000"></div>` +
        `<div class="field"><span class="field__label">屈服强度<span class="field__unit">MPa</span></span><input class="input" id="alloy-yield" type="number" value="500"></div>` +
        `<div class="field"><span class="field__label">热导率<span class="field__unit">W/(m·K)</span></span><input class="input" id="alloy-cond" type="number" value="30"></div>` +
      `</div>` +
      `<div class="group__label">元素配比 <span>COMPOSITION / WT %</span></div>` +
      `<div class="alloy-grid">${inputs}</div>` +
      `<div class="alloy-total">合计 <strong id="alloy-total">100.0%</strong></div>` +
      `<div class="note"><span>元素合计会自动归一化到 100%。该材料仅保存在本机 ~/rocket_materials_v19.json。</span></div>` +
      `<div class="form-error" id="alloy-error"></div>`;
    const modal = openModal({
      index: "M1",
      title: "自定义合金",
      sub: "CUSTOM ALLOY / USER DEFINED",
      body,
      footer: `<button class="btn" data-close type="button">取消</button>` +
        `<button class="btn btn--primary" id="alloy-create" type="button">注册合金</button>`,
    });
    const totalEl = $("#alloy-total", modal.overlay);
    const errorEl = $("#alloy-error", modal.overlay);
    const fields = Array.from(modal.overlay.querySelectorAll(".alloy-el"));

    function readComposition() {
      const composition = {};
      let total = 0;
      fields.forEach((input) => {
        const value = Math.max(0, Number(input.value) || 0);
        composition[input.dataset.element] = value;
        total += value;
      });
      return { composition, total };
    }

    function updateTotal() {
      const { total } = readComposition();
      totalEl.textContent = `${total.toFixed(1)}%`;
      totalEl.classList.toggle("is-bad", Math.abs(total - 100) > 0.15);
    }
    fields.forEach((input) => input.addEventListener("input", updateTotal));
    updateTotal();

    $("#alloy-create", modal.overlay).addEventListener("click", async () => {
      const { composition, total } = readComposition();
      const density = Number($("#alloy-density", modal.overlay).value);
      const yieldMpa = Number($("#alloy-yield", modal.overlay).value);
      const cond = Number($("#alloy-cond", modal.overlay).value);
      errorEl.textContent = "";
      if (total <= 0) { errorEl.textContent = "至少输入一种元素"; return; }
      if (!(density > 0)) { errorEl.textContent = "密度必须大于 0"; return; }
      if (!(yieldMpa > 0)) { errorEl.textContent = "屈服强度必须大于 0"; return; }
      if (!(cond > 0)) { errorEl.textContent = "热导率必须大于 0"; return; }
      const normalized = {};
      Object.keys(composition).forEach((key) => {
        if (composition[key] > 0) normalized[key] = (composition[key] / total) * 100;
      });
      const button = $("#alloy-create", modal.overlay);
      button.disabled = true;
      button.textContent = "注册中…";
      try {
        const response = await Api.post("/api/material/custom", {
          composition: normalized,
          density,
          yield_mpa: yieldMpa,
          thermal_cond: cond,
        });
        modal.close();
        if (onCreated) onCreated(response);
      } catch (error) {
        errorEl.textContent = error.message;
        button.disabled = false;
        button.textContent = "注册合金";
      }
    });
  };

  Modals.help = function () {
    const body = `<div class="help">` +
      `<h3>快速开始</h3>` +
      `<ol><li>在左侧选择预设，或直接修改推力、室压、混合比、循环方式与工作时间。</li>` +
      `<li>点击「开始设计」，等待几何生成完成。</li>` +
      `<li>用「查看完整部件清单」浏览整机部件（尺寸 / 材料 / 数量 / 质量 / 设计依据）与闭环校验。</li>` +
      `<li>用「3D 预览」检查模型，用「报告 / STL / GLB」导出结果；右上角配色按钮可改主色。</li></ol>` +
      `<h3>分析工具</h3>` +
      `<ul><li><b>快速估算</b>：只算热力学、冷却与部件构成，不生成网格。</li>` +
      `<li><b>整机部件</b>：推力室、喷注器、冷却夹套、涡轮泵、燃气发生器/预燃室、阀门管路、贮箱、机架、点火与测量。</li>` +
      `<li><b>参数扫描</b>：室压 × 混合比二维扫描，输出最佳点并可应用。</li>` +
      `<li><b>敏感度</b>：比较室压与混合比对比冲的影响。</li>` +
      `<li><b>性能曲线</b>：比冲、推力随高度变化。</li>` +
      `<li><b>应力</b>：薄壁圆筒 + 温差热应力快速评估。</li>` +
      `<li><b>优化</b>：差分进化搜索指定范围内的最高比冲。</li></ul>` +
      `<h3>快捷键</h3><table class="kbd-table">` +
      `<tr><td>Ctrl + Enter</td><td>开始设计</td></tr>` +
      `<tr><td>Ctrl + O</td><td>打开项目</td></tr>` +
      `<tr><td>Ctrl + S</td><td>导出 STL</td></tr>` +
      `<tr><td>Ctrl + Shift + S</td><td>保存项目</td></tr>` +
      `<tr><td>Ctrl + E</td><td>导出报告</td></tr>` +
      `<tr><td>F1</td><td>帮助</td></tr>` +
      `<tr><td>Esc</td><td>关闭对话框 / 取消输入</td></tr>` +
      `</table>` +
      `<h3>说明</h3>` +
      `<p>所有计算在本机完成，服务只监听 127.0.0.1。硬性约束：壁厚 ≥ 8 mm、通道 ≥ 2.5 mm。设计结果不替代试验与有限元复核。</p>` +
      `</div>`;
    openModal({
      index: "H1",
      title: "帮助",
      sub: "OPERATION MANUAL / V19.0",
      body,
      footer: `<button class="btn" data-close type="button">关闭</button>`,
    });
  };

  Modals.about = function (version, designVersion) {
    const body = `<div class="help">` +
      banner("SYSTEM", "火箭发动机设计系统", `v${esc(version)}`) +
      kv([
        { label: "设计核心", value: `v${esc(designVersion)}` },
        { label: "界面", value: "HTML / 液态玻璃" },
        { label: "三维", value: "three.js r128" },
        { label: "网格", value: "trimesh" },
        { label: "运行方式", value: "本机回环服务" },
      ]) +
      `<h3>模块</h3>` +
      `<p>热力学平衡、钟形 / 气尖喷管、再生冷却、多材料壁厚、打印性检查、支撑生成、参数扫描、敏感度、应力与优化。</p>` +
      `<h3>许可与免责</h3>` +
      `<p>仅供设计与教学研究。实际制造前必须完成独立校核、材料认证与热试车。</p>` +
      `</div>`;
    openModal({
      index: "H2",
      title: "关于",
      sub: "ABOUT / BUILD",
      body,
      footer: `<button class="btn" data-close type="button">关闭</button>`,
    });
  };

  window.Modals = Modals;
})();

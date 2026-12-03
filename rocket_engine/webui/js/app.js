/* ==========================================================================
   主应用：参数、任务、结果、导出
   ========================================================================== */
(function () {
  "use strict";

  const { $, $$, esc, fmt, toast, setStatus, openModal, confirm } = UI;

  const GROUPS = {
    overall: "#fields-overall",
    propellant: "#fields-propellant",
    cooling: "#fields-cooling",
    bimetal: "#fields-bimetal",
    geometry: "#fields-geometry",
    print: "#fields-print",
  };

  const FIELDS = [
    { key: "thrust", group: "overall", label: "推力", unit: "kN", hint: "目标真空 / 海平面推力", step: "1" },
    { key: "pc", group: "overall", label: "室压", unit: "MPa", hint: "常用 3–15 MPa", step: "0.1" },
    { key: "mr", group: "overall", label: "混合比", unit: "O/F", hint: "氧化剂 / 燃料", step: "0.1" },
    { key: "sea_level", group: "overall", label: "工作环境", type: "seg", options: [["海平面", "true"], ["真空", "false"]] },
    { key: "engine_cycle", group: "overall", label: "循环方式", type: "select", optionsKey: "engine_cycles", hint: "自动按燃料与室压选择" },
    { key: "burn_time", group: "overall", label: "工作时间", unit: "s", hint: "决定推进剂装载与贮箱容积", step: "1" },

    { key: "fuel", group: "propellant", label: "燃料", type: "select", optionsKey: "fuels" },
    { key: "oxidizer", group: "propellant", label: "氧化剂", type: "select", optionsKey: "oxidizers" },
    { key: "material", group: "propellant", label: "材料", type: "select", optionsKey: "materials", span: 2 },

    { key: "sf", group: "cooling", label: "安全系数", step: "0.5", hint: "屈服安全系数" },
    { key: "N_init", group: "cooling", label: "初始通道数", step: "1" },
    { key: "coolant", group: "cooling", label: "冷却剂", type: "select", optionsKey: "coolants" },
    { key: "nozzle", group: "cooling", label: "喷管型面", type: "select", optionsKey: "nozzles" },
    { key: "coils", group: "cooling", label: "螺旋圈数", step: "1" },
    { key: "v_design", group: "cooling", label: "设计流速", unit: "m/s", step: "0.5" },
    { key: "liner", group: "cooling", label: "内衬厚度", unit: "mm", hint: "铜合金内衬", step: "0.1" },

    { key: "multi_material", group: "bimetal", label: "多材料复合结构", type: "check", span: 2 },
    { key: "inner_material", group: "bimetal", label: "内层材料", type: "select", optionsKey: "materials" },
    { key: "outer_material", group: "bimetal", label: "外层材料", type: "select", optionsKey: "materials" },

    { key: "channel_factor", group: "geometry", label: "通道宽度系数", step: "0.05" },
    { key: "pipe_factor", group: "geometry", label: "冷却管外径系数", step: "0.05" },
    { key: "pipe_inner", group: "geometry", label: "冷却管内径系数", step: "0.05" },
    { key: "pipe_length", group: "geometry", label: "冷却管长度", unit: "m", step: "0.01" },
    { key: "inj_radius", group: "geometry", label: "喷注器半径系数", step: "0.05" },
    { key: "inj_thick", group: "geometry", label: "喷注器厚度", unit: "m", step: "0.001" },
    { key: "hole_radius", group: "geometry", label: "喷孔半径", unit: "m", step: "0.0001" },
    { key: "segments", group: "geometry", label: "每圈分段数", step: "1" },
    { key: "hole_pattern", group: "geometry", label: "孔分布", type: "text", hint: "例如 1x6x12", span: 2 },

    { key: "layer_height", group: "print", label: "层高", unit: "mm", step: "0.01" },
    { key: "overhang", group: "print", label: "悬垂角", unit: "°", step: "1" },
    { key: "machining", group: "print", label: "加工余量", unit: "mm", step: "0.1" },
    { key: "heat_treatment", group: "print", label: "热处理", type: "select", optionsKey: "heat_treatments" },
    { key: "channel_shape", group: "print", label: "通道形状", type: "select", optionsKey: "channel_shapes" },
    { key: "precision", group: "print", label: "网格精度", type: "select", optionsKey: "precision" },
  ];

  const CHECK_GROUPS = {
    interfaces: [
      ["add_flanges", "法兰"],
      ["add_igniter", "点火器"],
      ["add_sensor", "传感器"],
      ["add_seal", "密封件"],
      ["merge_injector", "合并喷注器"],
    ],
    post: [["add_support", "生成支撑"]],
  };

  const BOOL_FIELDS = [
    "add_support", "add_flanges", "add_igniter", "add_sensor", "add_seal",
    "merge_injector", "multi_material", "sea_level",
  ];

  const S = {
    boot: null,
    presets: {},
    materials: {},
    values: {},
    job: null,
    pollTimer: null,
    pollErrors: 0,
    logs: [],
    logCount: 0,
    logFilter: "ALL",
    autoScroll: true,
    busy: false,
    result: null,
    parts: null,
    hasMesh: false,
    hasInjector: false,
    viewer: null,
    clockTimer: null,
  };

  // -------------------------------------------------------------------------
  // 启动
  // -------------------------------------------------------------------------
  async function init() {
    bindStatic();
    await Theme.init();
    try {
      S.boot = await Api.get("/api/bootstrap");
    } catch (error) {
      setStatus("离线", "err");
      toast("无法连接本地服务：" + error.message, "err");
      return;
    }
    S.presets = S.boot.presets || {};
    S.materials = S.boot.materials || {};
    S.values = Object.assign({}, S.boot.defaults || {});
    const endpoint = $("#api-endpoint");
    if (endpoint) {
      endpoint.textContent = S.boot.cloud ? "CLOUD API · 服务端计算" : "LOCAL API · 127.0.0.1";
    }
    buildPresetOptions();
    buildFields();
    syncInputs(Object.keys(S.presets)[0] || "__custom");
    updateBimetalState();
    updateLimitLabels();
    refreshActions();
    if (window.Accel) await Accel.init();
    await restoreState();
    setStatus("待机", "idle");
    startClock();
  }

  function startClock() {
    const tick = () => {
      const now = new Date();
      const pad = (value) => String(value).padStart(2, "0");
      const clock = $("#clock");
      if (clock) clock.textContent = `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
    };
    tick();
    S.clockTimer = setInterval(tick, 1000);
  }

  // -------------------------------------------------------------------------
  // 字段渲染
  // -------------------------------------------------------------------------
  function buildPresetOptions() {
    const select = $("#preset-select");
    if (!select) return;
    select.innerHTML = "";
    Object.keys(S.presets).forEach((name) => {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = name;
      select.appendChild(option);
    });
    const custom = document.createElement("option");
    custom.value = "__custom";
    custom.textContent = "自定义参数";
    select.appendChild(custom);
  }

  function buildFields() {
    Object.values(GROUPS).forEach((selector) => {
      const host = $(selector);
      if (host) host.innerHTML = "";
    });
    FIELDS.forEach((field) => {
      const host = $(GROUPS[field.group]);
      if (host) host.insertAdjacentHTML("beforeend", fieldHTML(field));
    });
    Object.entries(CHECK_GROUPS).forEach(([group, items]) => {
      const host = $(group === "interfaces" ? "#checks-interfaces" : "#checks-post");
      if (!host) return;
      host.innerHTML = items.map(([key, label]) =>
        `<label class="check"><input type="checkbox" data-check="${key}">${esc(label)}</label>`).join("");
    });
  }

  function selectOptions(field) {
    let entries = [];
    switch (field.optionsKey) {
      case "materials":
        entries = Object.entries(S.materials).map(([key, material]) =>
          [key, material.name + (material.custom ? " · 自定义" : "")]);
        if (field.key === "material") {
          entries = [["自动推荐", "自动推荐"]].concat(entries, [["__custom__", "自定义合金…"]]);
        }
        break;
      case "fuels":
        entries = (S.boot.fuels || []).map((value) => [value, value]);
        break;
      case "oxidizers":
        entries = (S.boot.oxidizers || []).map((value) => [value, value]);
        break;
      case "coolants":
        entries = (S.boot.coolants || []).map((value) => [value, value]);
        break;
      case "nozzles":
        entries = (S.boot.nozzles || []).map((value) => [value, value]);
        break;
      case "engine_cycles":
        entries = (S.boot.engine_cycles || []).map((value) => [value, value]);
        break;
      case "heat_treatments":
        entries = (S.boot.heat_treatments || []).map((value) => [value, value]);
        break;
      case "channel_shapes":
        entries = (S.boot.channel_shapes || []).map((value) => [value, value]);
        break;
      case "precision":
        entries = Object.keys(S.boot.precision || {}).map((value) => [value, value]);
        break;
      default:
        entries = [];
    }
    return entries.map(([value, label]) =>
      `<option value="${esc(value)}">${esc(label)}</option>`).join("");
  }

  function fieldHTML(field) {
    const span = field.span ? " span-2" : "";
    const unit = field.unit ? `<span class="field__unit">${esc(field.unit)}</span>` : "";
    const header = `<span class="field__label">${esc(field.label)}${unit}</span>`;
    const hint = field.hint ? `<span class="field__hint">${esc(field.hint)}</span>` : "";
    if (field.type === "seg") {
      const buttons = field.options.map(([label, value]) =>
        `<button type="button" data-seg="${field.key}" data-value="${esc(value)}">${esc(label)}</button>`).join("");
      return `<div class="field${span}" data-field="${field.key}">${header}<div class="seg">${buttons}</div>${hint}</div>`;
    }
    if (field.type === "select") {
      return `<div class="field${span}" data-field="${field.key}">${header}` +
        `<select class="input" data-key="${field.key}">${selectOptions(field)}</select>${hint}</div>`;
    }
    if (field.type === "check") {
      return `<label class="check" style="grid-column:span ${field.span ? 2 : 1};height:34px">` +
        `<input type="checkbox" data-check="${field.key}">${esc(field.label)}</label>`;
    }
    const type = field.type === "text" ? "text" : "number";
    const extra = type === "number" ? `step="${field.step || "any"}" inputmode="decimal"` : "";
    return `<div class="field${span}" data-field="${field.key}">${header}` +
      `<input class="input" type="${type}" data-key="${field.key}" ${extra} autocomplete="off" spellcheck="false">` +
      `${hint}</div>`;
  }

  function syncInputs(presetName) {
    FIELDS.forEach((field) => {
      const value = S.values[field.key];
      if (field.type === "seg") {
        $$(`[data-seg="${field.key}"]`).forEach((button) => {
          button.classList.toggle("is-on", String(value) === button.dataset.value);
        });
      } else if (field.type === "select") {
        const select = $(`[data-key="${field.key}"]`);
        if (!select) return;
        const text = value === undefined || value === null ? "" : String(value);
        if (text && !Array.from(select.options).some((option) => option.value === text)) {
          const option = document.createElement("option");
          option.value = text;
          option.textContent = text;
          select.appendChild(option);
        }
        select.value = text;
      } else if (field.type === "check") {
        const box = $(`[data-check="${field.key}"]`);
        if (box) box.checked = Boolean(value);
      } else {
        const input = $(`[data-key="${field.key}"]`);
        if (input) input.value = value === undefined || value === null ? "" : value;
      }
    });
    Object.values(CHECK_GROUPS).flat().forEach(([key]) => {
      const box = $(`[data-check="${key}"]`);
      if (box) box.checked = Boolean(S.values[key]);
    });
    setPresetSelection(presetName || "__custom");
  }

  function setPresetSelection(name) {
    const select = $("#preset-select");
    if (!select) return;
    let target = name;
    if (target !== "__custom" && !Array.from(select.options).some((option) => option.value === target)) {
      target = "__custom";
    }
    if (target === "__custom" && !Array.from(select.options).some((option) => option.value === "__custom")) {
      const option = document.createElement("option");
      option.value = "__custom";
      option.textContent = "自定义参数";
      select.appendChild(option);
    }
    select.value = target;
  }

  function markCustom() {
    const select = $("#preset-select");
    if (select && select.value !== "__custom") {
      if (!Array.from(select.options).some((option) => option.value === "__custom")) {
        const option = document.createElement("option");
        option.value = "__custom";
        option.textContent = "自定义参数";
        select.appendChild(option);
      }
      select.value = "__custom";
    }
  }

  function updateBimetalState() {
    if (S.busy) return;
    const multi = parseBool(S.values.multi_material);
    ["inner_material", "outer_material"].forEach((key) => {
      const select = $(`[data-key="${key}"]`);
      if (!select) return;
      select.disabled = !multi;
      const field = select.closest(".field");
      if (field) field.classList.toggle("is-muted", !multi);
    });
  }

  function updateLimitLabels() {
    const limits = S.boot.limits || {};
    const wall = fmt(limits.min_wall_mm, 1);
    const channel = fmt(limits.min_channel_mm, 2);
    const radius = fmt(limits.min_channel_radius_mm, 2);
    const stamp = $("#constraint-stamp");
    if (stamp) stamp.textContent = `WALL ≥ ${wall} MM · CHANNEL ≥ ${channel} MM`;
    const note = $("#limits-note");
    if (note) note.innerHTML = `<span>硬性约束：壁厚 ≥ ${esc(wall)} mm，通道 ≥ ${esc(channel)} mm，通道半径 ≥ ${esc(radius)} mm。</span>`;
  }

  function applyPreset(name) {
    const preset = S.presets[name];
    if (!preset) return;
    S.values = Object.assign({}, S.boot.defaults, preset);
    syncInputs(name);
    updateBimetalState();
    toast(`已载入预设：${name}`, "ok");
  }

  function setValues(values, presetName) {
    S.values = Object.assign({}, S.boot.defaults, values || {});
    syncInputs(presetName || "__custom");
    updateBimetalState();
  }

  function patchValues(patch) {
    Object.assign(S.values, patch || {});
    syncInputs("__custom");
    updateBimetalState();
    refreshActions();
  }

  function parseBool(value) {
    if (typeof value === "boolean") return value;
    if (typeof value === "number") return value !== 0;
    return ["true", "1", "yes", "on", "是"].includes(String(value).trim().toLowerCase());
  }

  function collectValues() {
    const values = Object.assign({}, S.values);
    BOOL_FIELDS.forEach((key) => { values[key] = parseBool(values[key]); });
    return values;
  }

  // -------------------------------------------------------------------------
  // 事件绑定
  // -------------------------------------------------------------------------
  function bindStatic() {
    $("#btn-design").addEventListener("click", () => startDesign());
    $("#btn-estimate").addEventListener("click", () => startEstimate());
    $("#btn-cancel").addEventListener("click", () => cancelJob());
    $("#btn-preview").addEventListener("click", () => openViewer());
    $("#btn-theme").addEventListener("click", () => Theme.open());
    $("#btn-help").addEventListener("click", () => Modals.help());
    $("#btn-components").addEventListener("click", () => openComponents());

    $("#btn-scan").addEventListener("click", () => {
      if (!guardBusy()) return;
      Modals.scanDialog((options) => startScan(options));
    });
    $("#btn-sensitivity").addEventListener("click", () => startSensitivity());
    $("#btn-curves").addEventListener("click", () => startCurves());
    $("#btn-stress").addEventListener("click", () => startStress());
    $("#btn-optimize").addEventListener("click", () => startOptimize());

    $("#btn-stl").addEventListener("click", () => exportStl());
    $("#btn-glb").addEventListener("click", () => exportGlb());
    $("#btn-report").addEventListener("click", () => openReport());
    $("#btn-save-project").addEventListener("click", () => saveProject());
    $("#btn-open-project").addEventListener("click", () => {
      if (!guardBusy()) return;
      $("#project-input").click();
    });

    $("#preset-select").addEventListener("change", (event) => {
      if (event.target.value === "__custom") return;
      applyPreset(event.target.value);
    });
    $("#preset-save").addEventListener("click", () => savePreset());
    $("#preset-load").addEventListener("click", () => {
      if (S.busy) return;
      $("#preset-input").click();
    });
    $("#preset-reset").addEventListener("click", () => {
      if (S.busy) return;
      applyPreset("热试车默认");
    });

    $("#preset-input").addEventListener("change", (event) => loadPreset(event));
    $("#project-input").addEventListener("change", (event) => openProject(event));

    $$("#param-tabs .tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        $$("#param-tabs .tab").forEach((item) => item.classList.toggle("is-on", item === tab));
        $$("#param-body .tab-panel").forEach((panel) => {
          panel.classList.toggle("is-on", panel.dataset.panel === tab.dataset.tab);
        });
      });
    });

    $("#log-filter").addEventListener("change", (event) => {
      S.logFilter = event.target.value;
      renderLogs();
    });
    $("#log-scroll").addEventListener("change", (event) => {
      S.autoScroll = event.target.checked;
      if (S.autoScroll) {
        const body = $("#log-body");
        body.scrollTop = body.scrollHeight;
      }
    });
    $("#log-clear").addEventListener("click", () => {
      S.logs = [];
      $("#log-body").innerHTML = `<div class="log__empty">日志已清空</div>`;
    });

    $("#param-body").addEventListener("input", (event) => {
      const target = event.target;
      if (target.matches("[data-key]") && target.tagName !== "SELECT") {
        S.values[target.dataset.key] = target.value;
        markCustom();
      }
    });
    $("#param-body").addEventListener("change", (event) => {
      const target = event.target;
      if (target.matches("select[data-key]")) {
        const key = target.dataset.key;
        if (key === "material" && target.value === "__custom__") {
          target.value = S.values.material || "自动推荐";
          Modals.alloy((response) => onAlloyCreated(response));
          return;
        }
        S.values[key] = target.value;
        markCustom();
        updateBimetalState();
      } else if (target.matches("input[data-check]")) {
        S.values[target.dataset.check] = target.checked;
        markCustom();
        updateBimetalState();
      }
    });
    $("#param-body").addEventListener("click", (event) => {
      const segment = event.target.closest("[data-seg]");
      if (!segment) return;
      const key = segment.dataset.seg;
      S.values[key] = segment.dataset.value;
      $$(`[data-seg="${key}"]`).forEach((button) => {
        button.classList.toggle("is-on", button === segment);
      });
      markCustom();
      updateBimetalState();
    });

    document.addEventListener("keydown", (event) => {
      const modalOpen = Boolean(document.querySelector(".overlay"));
      if (event.key === "F1") {
        event.preventDefault();
        Modals.help();
        return;
      }
      if (modalOpen) return;
      if (event.ctrlKey && event.key === "Enter") {
        event.preventDefault();
        startDesign();
      } else if (event.ctrlKey && !event.shiftKey && event.key.toLowerCase() === "s") {
        event.preventDefault();
        exportStl();
      } else if (event.ctrlKey && event.shiftKey && event.key.toLowerCase() === "s") {
        event.preventDefault();
        saveProject();
      } else if (event.ctrlKey && event.key.toLowerCase() === "o") {
        event.preventDefault();
        if (guardBusy()) $("#project-input").click();
      } else if (event.ctrlKey && event.key.toLowerCase() === "e") {
        event.preventDefault();
        openReport();
      }
    });
  }

  function guardBusy() {
    if (S.busy) {
      toast("已有任务在运行", "warn");
      return false;
    }
    return true;
  }

  // -------------------------------------------------------------------------
  // 任务
  // -------------------------------------------------------------------------
  function resetLog() {
    S.logs = [];
    S.logCount = 0;
    S.logFilter = $("#log-filter").value || "ALL";
    const body = $("#log-body");
    body.innerHTML = `<div class="log__empty">任务准备中</div>`;
  }

  async function startJob(kind, endpoint, payload, label) {
    if (!guardBusy()) return;
    resetLog();
    setBusy(true);
    setStatus(label || "运行中", "run");
    setProgress(0, label || "准备中");
    try {
      const response = await Api.post(endpoint, payload);
      S.job = { id: response.job_id, kind };
      S.pollErrors = 0;
      S.pollTimer = setTimeout(pollJob, 180);
    } catch (error) {
      setBusy(false);
      setStatus("错误", "err");
      setProgress(0, "任务未启动");
      toast(error.message, "err");
    }
  }

  async function pollJob() {
    if (!S.job) return;
    const job = S.job;
    try {
      const snapshot = await Api.get(
        `/api/jobs/${job.id}/wait?log_from=${S.logCount}&timeout=15`);
      S.pollErrors = 0;
      appendLogs(snapshot.logs || []);
      S.logCount = Number(snapshot.log_count) || (S.logCount + (snapshot.logs || []).length);
      setProgress(snapshot.progress || 0, snapshot.step || "");
      if (snapshot.status === "running") {
        S.pollTimer = setTimeout(pollJob, 350);
        return;
      }
      finishJob(snapshot);
    } catch (error) {
      S.pollErrors += 1;
      if (S.pollErrors > 6) {
        S.job = null;
        setBusy(false);
        setStatus("错误", "err");
        toast("任务连接中断：" + error.message, "err");
        return;
      }
      S.pollTimer = setTimeout(pollJob, 800);
    }
  }

  function finishJob(snapshot) {
    const kind = snapshot.kind;
    clearTimeout(S.pollTimer);
    S.job = null;
    setBusy(false);
    setProgress(snapshot.progress === undefined ? 0 : snapshot.progress, snapshot.step || "");
    if (snapshot.status === "done") {
      setStatus("就绪", "ok");
      handleResult(kind, snapshot.result);
    } else if (snapshot.status === "cancelled") {
      setStatus("已取消", "warn");
      setProgress(snapshot.progress || 0, "已取消");
      toast("任务已取消", "warn");
    } else {
      const message = snapshot.error || "任务失败";
      const brief = message.length > 80 ? message.slice(0, 80) + "…" : message;
      setStatus("错误", "err");
      setProgress(snapshot.progress || 0, `任务失败：${brief}`);
      toast(message, "err");
    }
  }

  function handleResult(kind, result) {
    if (!result) return;
    try {
      if (kind === "design") {
        S.result = result.design || null;
        S.hasMesh = Boolean(result.has_mesh);
        S.hasInjector = Boolean(result.has_injector);
        if (S.result) updateMetrics(S.result);
        renderAssembly(S.result);
        renderSummary({ design: S.result, warnings: result.warnings || [] });
        setProgress(100, "设计完成");
        refreshActions();
        const isp = result.summary ? result.summary.Isp : (S.result ? S.result.Isp : null);
        toast(`设计完成${isp ? `：${fmt(isp, 1)} s 比冲` : ""}`, "ok");
      } else if (kind === "estimate") {
        showEstimateParts(result);
        Modals.estimate(result);
      } else if (kind === "scan") {
        Modals.scan(result, {
          onApply: (best) => applyScanBest(best),
          onCsv: () => exportScanCsv(),
        });
      } else if (kind === "sensitivity") {
        Modals.sensitivity(result);
      } else if (kind === "curves") {
        Modals.curves(result);
      } else if (kind === "stress") {
        Modals.stress(result);
      } else if (kind === "optimize") {
        Modals.optimize(result, { onApply: (patch) => applyOptimize(patch) });
      }
    } catch (error) {
      console.error(error);
      toast("结果展示失败：" + error.message, "err");
    }
  }

  function updateMetrics(design) {
    const set = (name, value, unit) => {
      const element = document.querySelector(`[data-metric="${name}"]`);
      if (!element) return;
      element.innerHTML = `${esc(value)}${unit ? `<small>${esc(unit)}</small>` : ""}`;
    };
    set("thrust", fmt(Number(design.thrust) / 1000, 1), "kN");
    set("isp", fmt(design.Isp, 1), "s");
    set("pc", fmt(Number(design.Pc) / 1e6, 2), "MPa");
    set("dt", fmt(Number(design.Dt) * 1000, 2), "mm");
    set("wall", fmt(Number(design.t_wall) * 1000, 2), "mm");
    set("channels", fmt(design.N, 0), "");
    set("twall", fmt(design.T_wall_est, 0), "K");
    set("dp", fmt(Number(design.dp) / 1000, 1), "kPa");
    const comp = design.component_summary || {};
    set("dry", fmt(comp.engine_dry_mass_kg, 1), "kg");
    set("twr", fmt(comp.engine_twr, 1), "");
    set("mdot", fmt(comp.m_dot_total_kg_s, 2), "kg/s");
    set("parts", fmt(comp.component_count, 0), "");
  }

  function renderAssembly(design) {
    const host = $("#assembly-cats");
    const cycleEl = $("#assembly-cycle");
    const massEl = $("#assembly-mass");
    const hint = $("#assembly-hint");
    if (!host) return;
    S.parts = design || null;
    const summary = design && design.component_summary;
    const components = design && design.components;
    if (!summary || !components || !components.length) {
      host.innerHTML = `<div class="assembly__empty">完成设计后显示各部件族的质量分布与闭环校验</div>`;
      if (cycleEl) cycleEl.textContent = "待设计";
      if (massEl) massEl.innerHTML = "—<small>kg 干重</small>";
      if (hint) hint.textContent = "尺寸、材料、数量与设计依据";
      refreshActions();
      return;
    }
    const cycle = design.cycle || summary.cycle || {};
    if (cycleEl) cycleEl.textContent = cycle.name || "—";
    if (massEl) {
      massEl.innerHTML = `${esc(fmt(summary.stage_dry_mass_kg, 1))}<small>kg 干重</small>`;
    }
    const categories = Object.entries(summary.mass_by_category_kg || {})
      .sort((a, b) => Number(b[1]) - Number(a[1]));
    const max = Math.max.apply(null, categories.map((item) => Number(item[1]) || 0).concat(1));
    host.innerHTML = categories.map(([name, mass]) =>
      `<div class="asm-chip"><div class="asm-chip__row">` +
        `<span class="asm-chip__name">${esc(name)}</span>` +
        `<span class="asm-chip__value">${esc(fmt(mass, 1))}<small>kg</small></span>` +
      `</div><div class="asm-chip__bar"><i style="width:${Math.max(4, (Number(mass) / max) * 100)}%"></i></div></div>`
    ).join("");
    const fails = (design.component_checks || []).filter((item) => item.status !== "pass").length;
    if (hint) {
      hint.textContent = `${summary.component_count} 项部件 · ` +
        (fails ? `${fails} 项校验需关注` : "闭环校验通过");
    }
    refreshActions();
  }

  // 快速估算也把整机部件结果同步到顶部指标与部件条（不覆盖正式设计结果与导出按钮）。
  function showEstimateParts(result) {
    if (!result || !result.components || !result.components.length) return;
    const chamber = result.chamber || {};
    const cooling = result.cooling || {};
    const view = {
      thrust: chamber.F,
      Isp: chamber.Isp,
      Pc: chamber.Pc,
      Dt: chamber.Dt,
      N: cooling.N,
      T_wall_est: cooling.T_wall_est,
      dp: Number(cooling.dp_kPa || 0) * 1000,
      component_summary: result.component_summary,
      components: result.components,
      component_checks: result.component_checks,
      cycle: result.cycle,
    };
    updateMetrics(view);
    renderAssembly(view);
    refreshActions();
  }

  function renderSummary(result) {
    const design = (result && result.design) || S.result;
    const summary = $("#summary");
    if (!design) {
      summary.innerHTML = `<span class="muted">设置参数后点击「开始设计」。计算在本地完成，过程可随时取消。</span>`;
      return;
    }
    const warnings = (result && result.warnings) || design.warnings || [];
    const material = (S.materials[design.material] || {}).name || design.material || "—";
    const parts = [
      `<span class="key">MATERIAL</span>${esc(material)}`,
      `<span class="key">PROPELLANT</span>${esc(design.fuel || "—")} / ${esc(design.oxidizer || "—")}`,
      `<span class="key">AREA</span>${fmt(design.ar_e, 2)}`,
      `<span class="key">C*</span>${fmt(design.c_star, 1)} m/s`,
      `<span class="key">COOLING</span>${fmt(design.N, 0)} ch · ${fmt(design.T_out, 0)} K`,
    ];
    let html = parts.join(` <span class="muted">·</span> `);
    if (warnings.length) {
      const brief = warnings.slice(0, 2).join("；");
      html += `<br><span class="warn">告警 ${warnings.length}：${esc(brief)}${warnings.length > 2 ? " …" : ""}</span>`;
    }
    summary.innerHTML = html;
  }

  function setProgress(percent, step) {
    const value = Math.max(0, Math.min(100, Number(percent) || 0));
    const fill = $("#progress-fill");
    if (fill) fill.style.width = `${value}%`;
    const pct = $("#pct");
    if (pct) pct.textContent = `${value.toFixed(1)}%`;
    if (step) {
      const label = $("#step");
      if (label) label.textContent = step;
    }
  }

  function setBusy(busy) {
    S.busy = busy;
    document.body.classList.toggle("is-busy", busy);
    $$("#param-body input, #param-body select, #param-body button").forEach((element) => {
      element.disabled = busy;
    });
    $$("#preset-select, #preset-save, #preset-load, #preset-reset, #btn-design, " +
      "#btn-estimate, #btn-scan, #btn-sensitivity, #btn-curves, #btn-stress, " +
      "#btn-optimize, #btn-open-project").forEach((element) => {
      element.disabled = busy;
    });
    $("#btn-cancel").disabled = !busy;
    if (busy) {
      ["#btn-preview", "#btn-stl", "#btn-glb", "#btn-report", "#btn-save-project",
       "#btn-components"].forEach((selector) => {
        const element = $(selector);
        if (element) element.disabled = true;
      });
    } else {
      updateBimetalState();
      refreshActions();
    }
  }

  function refreshActions() {
    const hasDesign = Boolean(S.result);
    const hasMesh = Boolean(S.hasMesh);
    const busyHint = S.busy ? "任务运行中，请稍候" : "";
    const meshHint = busyHint || (hasMesh ? "3D 预览" : "需先完成设计并生成网格");
    const preview = $("#btn-preview");
    if (preview) {
      preview.disabled = S.busy || !hasMesh;
      preview.title = meshHint;
    }
    ["#btn-stl", "#btn-glb"].forEach((selector) => {
      const element = $(selector);
      if (element) {
        element.disabled = S.busy || !hasMesh;
        element.title = busyHint || (hasMesh ? `导出 ${selector === "#btn-stl" ? "STL" : "GLB"}` : "需先完成设计并生成网格");
      }
    });
    const reportButton = $("#btn-report");
    if (reportButton) {
      reportButton.disabled = S.busy || !hasDesign;
      reportButton.title = busyHint || (hasDesign ? "导出设计报告" : "需先完成一次完整设计");
    }
    const saveButton = $("#btn-save-project");
    if (saveButton) {
      saveButton.disabled = S.busy || !(hasDesign && hasMesh);
      saveButton.title = busyHint || (hasDesign && hasMesh ? "保存项目文件" : "需先完成设计并生成网格");
    }
    const componentsButton = $("#btn-components");
    if (componentsButton) {
      componentsButton.disabled = S.busy || !(S.parts && S.parts.components);
      componentsButton.title = busyHint || (S.parts && S.parts.components ? "查看完整部件清单" : "需先完成设计或快速估算");
    }
  }

  async function restoreState() {
    let state;
    try {
      state = await Api.get("/api/state");
    } catch (_) {
      // 服务刚启动时没有历史结果，忽略即可
      return;
    }
    if (state.materials) S.materials = state.materials;
    const restored = state.ui_state || {};
    const defaults = S.boot.defaults || {};
    const differs = Object.keys(restored).some((key) =>
      String(restored[key]) !== String(defaults[key])) ||
      Object.keys(defaults).some((key) => !(key in restored));
    if (differs) {
      S.values = Object.assign({}, defaults, restored);
      buildFields();
      syncInputs("__custom");
      updateBimetalState();
    }
    if (state.has_design && state.design) {
      S.result = state.design;
      S.hasMesh = Boolean(state.has_mesh);
      S.hasInjector = Boolean(state.has_injector);
      updateMetrics(state.design);
      renderAssembly(state.design);
      renderSummary({ design: state.design, warnings: state.design.warnings || [] });
      setProgress(100, "已恢复上次设计");
      refreshActions();
    }
  }

  // -------------------------------------------------------------------------
  // 格式校验
  // -------------------------------------------------------------------------
  function setInvalid(key, invalid) {
    const field = document.querySelector(`[data-field="${key}"]`);
    if (field) field.classList.toggle("is-invalid", Boolean(invalid));
  }

  function validateCoreParams() {
    const checks = [
      ["thrust", Number(S.values.thrust) > 0, "推力必须大于 0"],
      ["pc", Number(S.values.pc) > 0, "室压必须大于 0"],
      ["mr", Number(S.values.mr) > 0, "混合比必须大于 0"],
    ];
    for (const [key, ok, message] of checks) {
      setInvalid(key, !ok);
      if (!ok) {
        toast(message, "warn");
        return false;
      }
    }
    return true;
  }

  function validateParams() {
    if (!validateCoreParams()) return false;
    const checks = [
      ["sf", Number(S.values.sf) > 0, "安全系数必须大于 0"],
      ["N_init", Number(S.values.N_init) >= 8, "初始通道数至少为 8"],
      ["coils", Number(S.values.coils) >= 1, "螺旋圈数至少为 1"],
      ["segments", Number(S.values.segments) >= 8, "分段数至少为 8"],
    ];
    for (const [key, ok, message] of checks) {
      setInvalid(key, !ok);
      if (!ok) {
        toast(message, "warn");
        return false;
      }
    }
    const pattern = String(S.values.hole_pattern || "").trim();
    const patternOk = !pattern || /^\d+(x\d+)+$/i.test(pattern);
    setInvalid("hole_pattern", !patternOk);
    if (!patternOk) {
      toast("孔分布格式应为 数字x数字x…，例如 1x6x12", "warn");
      return false;
    }
    return true;
  }

  // -------------------------------------------------------------------------
  // 启动任务
  // -------------------------------------------------------------------------
  async function startDesign() {
    if (!guardBusy()) return;
    if (!validateParams()) return;
    const coils = Number(S.values.coils) || 0;
    const segments = Number(S.values.segments) || 0;
    if (coils * segments > 1200) {
      const ok = await confirm(
        "几何规模较大",
        `螺旋圈数 × 每圈分段数 = <b>${coils * segments}</b>，布尔运算与网格清理可能耗时较长。是否继续？`,
        "继续设计");
      if (!ok) return;
    }
    startJob("design", "/api/design", { values: collectValues() }, "正在设计");
  }

  function startEstimate() {
    if (!guardBusy()) return;
    if (!validateCoreParams()) return;
    startJob("estimate", "/api/estimate", { values: collectValues() }, "快速估算");
  }

  function startScan(options) {
    startJob("scan", "/api/scan", Object.assign({ values: collectValues() }, options), "参数扫描");
  }

  function startSensitivity() {
    if (!guardBusy()) return;
    if (!validateCoreParams()) return;
    startJob("sensitivity", "/api/sensitivity", { values: collectValues() }, "敏感度分析");
  }

  function startCurves() {
    if (!guardBusy()) return;
    if (!S.result) { toast("请先完成一次完整设计", "warn"); return; }
    startJob("curves", "/api/curves", { values: collectValues() }, "性能曲线");
  }

  function startStress() {
    if (!guardBusy()) return;
    if (!S.result) { toast("请先完成一次完整设计", "warn"); return; }
    startJob("stress", "/api/stress", { values: collectValues() }, "应力分析");
  }

  async function startOptimize() {
    if (!guardBusy()) return;
    if (!validateCoreParams()) return;
    const ok = await confirm(
      "启动设计优化",
      "范围：室压 4–10 MPa，混合比 2.8–4.0。<br>差分进化 20 代 × 种群 6，可能需要数分钟。",
      "开始优化");
    if (!ok) return;
    startJob("optimize", "/api/optimize", { values: collectValues() }, "设计优化");
  }

  async function cancelJob() {
    if (!S.job) return;
    try {
      await Api.post(`/api/jobs/${S.job.id}/cancel`, {});
      setStatus("正在取消", "warn");
      const step = $("#step");
      if (step) step.textContent = "正在取消";
    } catch (error) {
      toast(error.message, "err");
    }
  }

  function applyScanBest(best) {
    if (!best) return;
    patchValues({ pc: Number(best.Pc).toFixed(2), mr: Number(best.mr).toFixed(2) });
    toast("已应用最佳点，重新设计后生效", "ok");
  }

  function applyOptimize(patch) {
    patchValues(patch);
    toast("已应用优化参数，重新设计后生效", "ok");
  }

  // -------------------------------------------------------------------------
  // 日志
  // -------------------------------------------------------------------------
  function matchLog(entry) {
    return S.logFilter === "ALL" || entry.level === S.logFilter;
  }

  function logLine(entry) {
    const level = entry.level || "INFO";
    return `<div class="log__line log__line--${esc(level)}">` +
      `<span class="log__time">[${esc(entry.time || "")}]</span>` +
      `<span class="log__msg">${esc(entry.msg || "")}</span></div>`;
  }

  function appendLogs(entries) {
    if (!entries || !entries.length) return;
    entries.forEach((entry) => S.logs.push(entry));
    if (S.logs.length > 4000) S.logs.splice(0, 1200);
    const body = $("#log-body");
    const empty = body.querySelector(".log__empty");
    if (empty) empty.remove();
    const fragment = document.createDocumentFragment();
    const holder = document.createElement("div");
    holder.innerHTML = entries.filter(matchLog).map(logLine).join("");
    while (holder.firstChild) fragment.appendChild(holder.firstChild);
    body.appendChild(fragment);
    while (body.children.length > 1600) body.removeChild(body.firstChild);
    if (S.autoScroll) body.scrollTop = body.scrollHeight;
  }

  function renderLogs() {
    const body = $("#log-body");
    const entries = S.logs.filter(matchLog);
    if (!entries.length) {
      body.innerHTML = `<div class="log__empty">${S.logs.length ? "当前筛选无日志" : "等待任务"}</div>`;
      return;
    }
    body.innerHTML = entries.map(logLine).join("");
    if (S.autoScroll) body.scrollTop = body.scrollHeight;
  }

  // -------------------------------------------------------------------------
  // 预设 / 项目 / 导出
  // -------------------------------------------------------------------------
  async function savePreset() {
    if (!guardBusy()) return;
    const payload = {
      app: "rocket_engine",
      version: S.boot.version,
      saved_at: new Date().toISOString(),
      values: collectValues(),
    };
    try {
      await Api.saveBlob(
        `rocket_preset_${Api.timestamp()}.json`,
        new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" }));
      toast("预设已保存", "ok");
    } catch (error) {
      if (error.message !== "已取消保存") toast(error.message, "err");
    }
  }

  async function loadPreset(event) {
    const file = event.target.files && event.target.files[0];
    if (!file) return;
    try {
      const text = await file.text();
      const data = JSON.parse(text);
      const values = data && data.values ? data.values : data;
      if (!values || typeof values !== "object") throw new Error("文件格式不正确");
      setValues(values, "__custom");
      toast("预设已载入", "ok");
    } catch (error) {
      toast("载入预设失败：" + error.message, "err");
    } finally {
      event.target.value = "";
    }
  }

  async function saveProject() {
    if (S.busy) return;
    if (!S.hasMesh || !S.result) {
      toast("完成设计并生成网格后才能保存项目", "warn");
      return;
    }
    try {
      await Api.saveUrl("/api/project/save", "rocket_engine_project.rde");
      toast("项目已保存", "ok");
    } catch (error) {
      if (error.message !== "已取消保存") toast(error.message, "err");
    }
  }

  async function openProject(event) {
    const file = event.target.files && event.target.files[0];
    if (!file) return;
    if (!guardBusy()) return;
    try {
      setStatus("正在打开项目", "run");
      const data = await Api.blobToBase64(file);
      const response = await Api.post("/api/project/open", { data_b64: data });
      const materials = await Api.get("/api/materials");
      S.materials = materials.materials || S.materials;
      S.result = response.design || null;
      S.hasMesh = Boolean(response.has_mesh);
      S.hasInjector = Boolean(response.has_injector);
      S.values = Object.assign({}, S.boot.defaults, response.ui_state || {});
      buildFields();
      syncInputs("__custom");
      updateBimetalState();
      if (S.result) {
        updateMetrics(S.result);
        renderAssembly(S.result);
        renderSummary({ design: S.result, warnings: S.result.warnings || [] });
      }
      setProgress(100, "项目已载入");
      refreshActions();
      setStatus("就绪", "ok");
      toast("项目已载入", "ok");
    } catch (error) {
      setStatus("错误", "err");
      toast("打开项目失败：" + error.message, "err");
    } finally {
      event.target.value = "";
    }
  }

  async function exportStl() {
    if (S.busy) return;
    if (!S.hasMesh) {
      toast("完成设计并生成网格后才能导出 STL", "warn");
      return;
    }
    try {
      const allowance = Math.max(0, Number(S.values.machining) || 0) / 1000;
      await Api.saveUrl(`/api/export/stl?kind=chamber&allowance=${allowance}`, "chamber.stl");
      if (S.hasInjector) {
        await Api.saveUrl("/api/export/stl?kind=injector&allowance=0", "injector.stl");
      }
      toast("STL 已导出", "ok");
    } catch (error) {
      if (error.message !== "已取消保存") toast(error.message, "err");
    }
  }

  async function exportGlb() {
    if (S.busy) return;
    if (!S.hasMesh) {
      toast("完成设计并生成网格后才能导出 GLB", "warn");
      return;
    }
    try {
      await Api.saveUrl("/api/export/glb?kind=chamber", "chamber.glb");
      if (S.hasInjector) {
        await Api.saveUrl("/api/export/glb?kind=injector", "injector.glb");
      }
      toast("GLB 已导出", "ok");
    } catch (error) {
      if (error.message !== "已取消保存") toast(error.message, "err");
    }
  }

  async function exportScanCsv() {
    try {
      await Api.saveUrl("/api/scan.csv", "scan.csv");
      toast("扫描 CSV 已导出", "ok");
    } catch (error) {
      if (error.message !== "已取消保存") toast(error.message, "err");
    }
  }

  function openReport() {
    if (S.busy) return;
    if (!S.result) {
      toast("请先完成一次完整设计后再导出报告", "warn");
      return;
    }
    const body =
      `<div class="help" style="margin-bottom:14px">报告包含总体参数、整机汇总、部件清单（尺寸/材料/数量/质量/设计依据）与闭环校验。</div>` +
      `<div class="grid-3">` +
        `<button class="btn" data-format="txt" type="button">纯文本 TXT</button>` +
        `<button class="btn" data-format="md" type="button">Markdown</button>` +
        `<button class="btn" data-format="html" type="button">HTML 深色</button>` +
      `</div>` +
      `<div class="note" style="margin-top:14px"><span>HTML 报告可直接在浏览器中查看或打印为 PDF。</span></div>`;
    const modal = openModal({
      index: "E1",
      title: "导出设计报告",
      sub: "REPORT / EXPORT",
      narrow: true,
      body,
      footer: `<button class="btn" data-close type="button">取消</button>`,
    });
    $$("[data-format]", modal.overlay).forEach((button) => {
      button.addEventListener("click", async () => {
        const format = button.dataset.format;
        const extension = format === "md" ? "md" : format === "html" ? "html" : "txt";
        modal.close();
        try {
          await Api.saveUrl(`/api/report?format=${format}`, `rocket_report.${extension}`);
          toast("报告已导出", "ok");
        } catch (error) {
          if (error.message !== "已取消保存") toast(error.message, "err");
        }
      });
    });
  }

  function openComponents() {
    if (S.busy) return;
    if (!S.parts || !S.parts.components) {
      toast("请先完成一次设计或快速估算", "warn");
      return;
    }
    Modals.components(S.parts);
  }

  function openViewer() {
    if (S.busy) return;
    if (!S.hasMesh) {
      toast("完成设计并生成网格后才能预览", "warn");
      return;
    }
    const modal = openModal({
      index: "V1",
      title: "三维预览",
      sub: "3D PREVIEW / GLB",
      wide: true,
      viewer: true,
      body: `<div class="viewer-wrap" id="viewer-host"></div>`,
      footer: `<span class="stamp">拖拽旋转 · 滚轮缩放 · 线框检查</span>` +
        `<button class="btn" data-close type="button">关闭</button>`,
      onClose: () => {
        if (S.viewer) {
          try { S.viewer.dispose(); } catch (_) { /* ignore */ }
          S.viewer = null;
        }
      },
    });
    try {
      S.viewer = Viewer3D.mount($("#viewer-host", modal.overlay), {
        hasInjector: S.hasInjector,
        renderMode: window.Accel ? Accel.renderMode() : "opengl",
      });
    } catch (error) {
      toast("三维预览初始化失败：" + error.message, "err");
      modal.close();
    }
  }

  // -------------------------------------------------------------------------
  // 自定义合金
  // -------------------------------------------------------------------------
  function onAlloyCreated(response) {
    S.materials = response.materials || S.materials;
    S.values.material = response.key;
    buildFields();
    syncInputs("__custom");
    updateBimetalState();
    refreshActions();
    toast(`已注册 ${response.key}`, "ok");
  }

  // -------------------------------------------------------------------------
  // 移除初始占位
  // -------------------------------------------------------------------------
  function clearPlaceholder() {
    const summary = $("#summary");
    if (summary) {
      summary.innerHTML = `<span class="muted">设置参数后点击「开始设计」。计算在本地完成，过程可随时取消。</span>`;
    }
  }

  init();
})();

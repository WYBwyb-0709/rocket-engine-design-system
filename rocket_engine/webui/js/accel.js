/* ==========================================================================
   加速后端：CPU / OpenGL / CUDA 选择、GPU 枚举、自检与回退提示
   ========================================================================== */
(function () {
  "use strict";

  const { $, esc, toast, openModal } = window.UI;
  const S = { status: null, gl: null, warned: false };

  function glAvailable() {
    if (S.gl !== null) return S.gl;
    try {
      const canvas = document.createElement("canvas");
      const gl = canvas.getContext("webgl2") || canvas.getContext("webgl") ||
        canvas.getContext("experimental-webgl");
      S.gl = !!gl;
    } catch (_) {
      S.gl = false;
    }
    return S.gl;
  }

  function isFallback(status) {
    if (!status || !status.resolved) return false;
    const resolved = status.resolved;
    if (resolved.requested === "cuda") return resolved.compute !== "cuda";
    if (resolved.requested === "opengl") return resolved.render !== "opengl";
    return false;
  }

  // 后端 reasons 已改为 {code,severity,message} 对象数组；统一取可读文本
  function reasonTexts(resolved) {
    if (!resolved) return [];
    if (Array.isArray(resolved.reason_texts) && resolved.reason_texts.length) {
      return resolved.reason_texts;
    }
    return (resolved.reasons || [])
      .map((item) => (typeof item === "string" ? item : (item && item.message) || ""))
      .filter(Boolean);
  }

  function renderBadge() {
    const badge = $("#accel-badge");
    if (!badge) return;
    if (!S.status || !S.status.resolved) {
      badge.textContent = "加速状态未知";
      badge.title = "无法读取加速状态";
      return;
    }
    const resolved = S.status.resolved;
    const configError = S.status.config_error || "";
    badge.textContent = resolved.label;
    badge.classList.toggle("is-warn", isFallback(S.status) || !!configError);
    badge.title = [configError ? "配置错误：" + configError : ""]
      .concat(reasonTexts(resolved)).filter(Boolean).join("；");
  }

  async function refresh() {
    try {
      S.status = await Api.get("/api/accel/status?gl=" + (glAvailable() ? 1 : 0));
    } catch (_) {
      S.status = null;
    }
    renderBadge();
    return S.status;
  }

  function deviceOptions(devices, selected) {
    if (!devices || !devices.length) {
      return `<option value="0">未检测到 NVIDIA GPU</option>`;
    }
    const rows = devices.map((item) => {
      const free = item.memory_free_mb == null ? "—" : item.memory_free_mb;
      const total = item.memory_total_mb == null ? "—" : item.memory_total_mb;
      return `<option value="${item.index}"${item.index === selected ? " selected" : ""}>` +
        `GPU ${item.index} · ${esc(item.name)} · ${free}/${total} MB · CC ${esc(item.compute_cap)}</option>`;
    });
    if (!devices.some((item) => item.index === selected)) {
      rows.push(`<option value="${selected}" selected>GPU ${selected}（当前不可见）</option>`);
    }
    return rows.join("");
  }

  function runtimeLine(runtimes) {
    const parts = [];
    parts.push(runtimes.cupy ? "CuPy 可用" : "CuPy 缺失");
    parts.push(runtimes.torch ? (runtimes.torch_cuda ? "PyTorch CUDA 可用" : "PyTorch 无 CUDA") : "PyTorch 缺失");
    return parts.join(" · ");
  }

  async function runSelftest(backend, device, multi, target) {
    target.textContent = "计算中…";
    try {
      const result = await Api.post("/api/accel/selftest", {
        backend, device, multi_gpu: multi, size: 512,
        gl_available: glAvailable(),
      });
      if (result.accelerated) {
        const check = result.allclose === false
          ? ` · <span class="accel-warn">结果校验失败：${esc(result.note || "与 CPU 参考不一致")}</span>`
          : " · 结果校验通过";
        target.innerHTML =
          `<b>CPU ${result.cpu_ms} ms</b> → <b>CUDA ${result.cuda_ms} ms</b>` +
          ` · 加速 <b>${result.speedup}×</b>（${esc(result.engine)}，${result.size}×${result.size} float32，${result.runs} 次取中位数）` +
          check;
      } else {
        target.innerHTML = `<b>CPU ${result.cpu_ms} ms</b> · ${result.cpu_gflops} GFLOPS` +
          `（${result.size}×${result.size} float32，${result.runs} 次取中位数）` +
          (result.note ? `；<span class="accel-warn">${esc(result.note)}</span>` : "");
      }
    } catch (error) {
      target.innerHTML = `<span class="accel-warn">自检失败：${esc(error.message)}</span>`;
    }
  }

  async function open() {
    await refresh();
    const status = S.status || {};
    const loadFailed = !S.status || !status.resolved;
    const settings = status.settings || { backend: "cpu", device: 0, multi_gpu: false };
    const devices = status.devices || [];
    const runtimes = status.runtimes || {};
    const packaging = status.packaging || {};
    const cudaSupported = !!packaging.cuda_supported;
    const resolved = status.resolved || { label: "CPU · 软件渲染", reasons: [] };
    const selectedDevice = resolved.device != null ? resolved.device : settings.device;
    let backend = settings.backend;
    let device = settings.device;
    let multi = settings.multi_gpu;

    const body =
      `<div class="accel-block">` +
        `<div class="group__label">后端选择 <span>COMPUTE / RENDER</span></div>` +
        `<div class="seg" id="accel-backend">` +
          `<button type="button" data-value="cpu">CPU</button>` +
          `<button type="button" data-value="opengl">OpenGL</button>` +
          `<button type="button" data-value="cuda">CUDA</button>` +
        `</div>` +
        `<div class="accel-note" id="accel-backend-note"></div>` +
      `</div>` +
      `<div class="accel-block">` +
        `<div class="group__label">GPU 设备 <span>DEVICES</span></div>` +
        `<select class="mini-select" id="accel-device">${deviceOptions(devices, selectedDevice)}</select>` +
        `<label class="check accel-multi"><input type="checkbox" id="accel-multi"${multi ? " checked" : ""}>` +
          `多卡切分（仅 CUDA，需 2 张以上显卡）</label>` +
        `<div class="accel-note" id="accel-multi-eff"></div>` +
        `<div class="accel-note">${esc(runtimeLine(runtimes))}</div>` +
        (status.errors && status.errors.length
          ? `<div class="accel-note accel-warn">${esc(status.errors.join("；"))}</div>` : "") +
        (loadFailed
          ? `<div class="accel-note accel-warn">加速状态不可用，无法保存设置（请重启程序或检查后端）。</div>` : "") +
      `</div>` +
      `<div class="accel-block">` +
        `<div class="group__label">矩阵自检 <span>SELFTEST</span></div>` +
        `<div class="accel-actions">` +
          `<button class="mini" id="accel-run" type="button">运行 512×512 矩阵自检</button>` +
          `<span class="accel-note" id="accel-self-text">真实计时，CPU 与所选后端同规模对比</span>` +
        `</div>` +
      `</div>` +
      `<div class="accel-note" id="accel-reasons">当前生效：<b>${esc(resolved.label)}</b>` +
        (reasonTexts(resolved).length
          ? `；${esc(reasonTexts(resolved).join("；"))}` : "") + `</div>` +
      `<div class="note" style="margin-top:14px"><span>默认 CPU。CUDA 仅用于矩阵自检，` +
        `不参与设计计算；OpenGL 只影响渲染。缺少驱动、CUDA 运行时或显卡时会自动回退并给出原因。` +
        `设置写入 <b>~\\rocket_accel_v19.json</b>，重启后生效。</span></div>`;

    let saved = false;
    const modal = openModal({
      index: "A1",
      title: "加速后端",
      sub: "ACCELERATION / CPU · OPENGL · CUDA",
      narrow: true,
      body,
      footer:
        `<button class="btn" data-close type="button">取消</button>` +
        `<button class="btn btn--primary" id="accel-save" type="button"` +
          (loadFailed ? ` disabled title="加速状态不可用"` : ``) + `>保存并应用</button>`,
      onClose: () => {
        if (!saved) renderBadge();
      },
    });

    const seg = $("#accel-backend", modal.overlay);
    const deviceSelect = $("#accel-device", modal.overlay);
    const multiBox = $("#accel-multi", modal.overlay);
    const backendNote = $("#accel-backend-note", modal.overlay);
    const result = $("#accel-self-text", modal.overlay);

    const cudaButton = seg.querySelector('button[data-value="cuda"]');
    const multiEffect = $("#accel-multi-eff", modal.overlay);

    function paint() {
      if (!cudaSupported && backend === "cuda") backend = "cpu";
      seg.querySelectorAll("button").forEach((button) => {
        button.classList.toggle("is-on", button.dataset.value === backend);
      });
      if (cudaButton) {
        cudaButton.disabled = !cudaSupported;
        cudaButton.title = cudaSupported ? "" : "缺少 CUDA 运行时（CuPy / CUDA 版 PyTorch）";
      }
      deviceSelect.disabled = !devices.length;
      multiBox.disabled = backend !== "cuda" || devices.length < 2 || !cudaSupported;
      const notes = {
        cpu: "CPU 计算 + Pillow 软件栅格渲染；兼容性最好，速度以 CPU 为准。",
        opengl: "CPU 计算 + 浏览器 WebGL（three.js）渲染；WebGL 不可用时自动回退软件栅格。",
        cuda: cudaSupported
          ? "CUDA 仅用于 512×512 矩阵自检（不参与设计计算）+ WebGL 渲染；需要 NVIDIA 显卡与驱动。"
          : "当前缺少 CUDA 运行时（CuPy / CUDA 版 PyTorch），CUDA 自检不可用。",
      };
      backendNote.textContent = notes[backend] || "";
      if (!multiEffect) return;
      if (!multi) {
        multiEffect.textContent = "";
        return;
      }
      const effective = resolved.multi_gpu;
      if (effective) {
        multiEffect.textContent = "实际：多卡切分已生效";
      } else {
        const texts = reasonTexts(resolved);
        multiEffect.textContent = "实际：单卡运行" +
          (texts.length ? "（" + texts[0] + "）" : "");
      }
    }

    seg.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-value]");
      if (!button) return;
      backend = button.dataset.value;
      paint();
    });
    deviceSelect.addEventListener("change", () => {
      device = Number(deviceSelect.value) || 0;
    });
    multiBox.addEventListener("change", () => {
      multi = multiBox.checked;
    });
    $("#accel-run", modal.overlay).addEventListener("click", () => {
      runSelftest(backend, device, multi, result);
    });
    $("#accel-save", modal.overlay).addEventListener("click", async () => {
      if (loadFailed) {
        toast("加速状态不可用，已阻止保存以免覆盖磁盘配置", "warn");
        return;
      }
      try {
        const response = await Api.post("/api/settings/accel", {
          settings: {
            backend, device, multi_gpu: multi,
            device_uuid: (status.settings && status.settings.device_uuid) || null,
          },
          gl_available: glAvailable(),
        });
        saved = true;
        if (response.status) {
          S.status = response.status;
        } else {
          await refresh();  // 响应缺 status 时不能读 S.status.resolved
        }
        renderBadge();
        modal.close();
        const texts = reasonTexts(S.status && S.status.resolved);
        if (isFallback(S.status)) {
          toast("已保存，但加速不可用：" + (texts[0] || "环境不支持"), "warn");
        } else {
          const label = S.status && S.status.resolved ? S.status.resolved.label : "已保存";
          toast("加速设置已保存：" + label, "ok");
        }
      } catch (error) {
        toast("保存失败：" + error.message, "err");
      }
    });
    paint();
  }

  async function init() {
    await refresh();
    const button = $("#btn-accel");
    if (button) button.addEventListener("click", open);
    if (S.status && isFallback(S.status) && !S.warned) {
      S.warned = true;
      const texts = reasonTexts(S.status.resolved);
      toast("加速后端已回退：" + (texts[0] || "环境不支持"), "warn");
    }
  }

  function renderMode() {
    return (S.status && S.status.resolved && S.status.resolved.render) || "opengl";
  }

  window.Accel = { init, open, refresh, renderMode, status: () => S.status };
})();

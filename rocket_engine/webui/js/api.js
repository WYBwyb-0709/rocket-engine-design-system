/* ==========================================================================
   API 客户端 / 文件保存
   ========================================================================== */
(function () {
  "use strict";

  async function errorMessage(response) {
    let detail = "";
    try {
      const data = await response.json();
      detail = data.detail || data.message || JSON.stringify(data);
    } catch (_) {
      try { detail = await response.text(); } catch (_) { detail = ""; }
    }
    if (typeof detail !== "string") detail = JSON.stringify(detail);
    return detail || `请求失败 (${response.status})`;
  }

  async function get(path) {
    const response = await fetch(path, { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(await errorMessage(response));
    return response.json();
  }

  async function post(path, body) {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(body || {}),
    });
    if (!response.ok) throw new Error(await errorMessage(response));
    return response.json();
  }

  function blobToBase64(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const result = String(reader.result || "");
        const comma = result.indexOf(",");
        resolve(comma >= 0 ? result.slice(comma + 1) : result);
      };
      reader.onerror = () => reject(reader.error || new Error("读取文件失败"));
      reader.readAsDataURL(blob);
    });
  }

  async function saveBlob(filename, blob) {
    const bridge = window.pywebview && window.pywebview.api;
    if (bridge && typeof bridge.save_file === "function") {
      const b64 = await blobToBase64(blob);
      const result = await bridge.save_file(filename, b64);
      if (result && result.saved) return result.path || filename;
      throw new Error("已取消保存");
    }
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    return filename;
  }

  async function saveUrl(path, filename) {
    const response = await fetch(path);
    if (!response.ok) throw new Error(await errorMessage(response));
    const blob = await response.blob();
    return saveBlob(filename, blob);
  }

  function timestamp() {
    const now = new Date();
    const pad = (value) => String(value).padStart(2, "0");
    return `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_` +
      `${pad(now.getHours())}${pad(now.getMinutes())}`;
  }

  window.Api = {
    get, post, saveBlob, saveUrl, blobToBase64, timestamp,
  };
})();

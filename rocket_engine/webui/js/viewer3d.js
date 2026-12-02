/* ==========================================================================
   three.js 3D 预览
   ========================================================================== */
(function () {
  "use strict";

  function fmtMm(value) {
    const number = Number(value) * 1000;
    if (!Number.isFinite(number)) return "—";
    if (Math.abs(number) >= 100) return number.toFixed(0);
    return number.toFixed(1);
  }

  function canUseWebGL() {
    try {
      const canvas = document.createElement("canvas");
      const gl = canvas.getContext("webgl2") || canvas.getContext("webgl") ||
        canvas.getContext("experimental-webgl");
      return !!gl;
    } catch (_) {
      return false;
    }
  }

  /* 软件栅格回退：后端用 Pillow 生成 PNG，前端只做静态展示。 */
  function mountSoftware(container, options, reason) {
    const opts = options || {};
    container.innerHTML = `
      <img class="viewer-shot" alt="发动机软件渲染预览">
      <div class="viewer-tools">
        <button class="mini" data-view="chamber" type="button">腔体</button>
        <button class="mini" data-view="injector" type="button"${opts.hasInjector ? "" : " disabled"}>喷注器</button>
      </div>
      <div class="viewer-stats" id="viewer-stats">软件光栅 <b>—</b></div>
      <div class="viewer-soft-note">${reason}</div>
    `;
    const image = container.querySelector(".viewer-shot");
    const stats = container.querySelector("#viewer-stats");
    let current = "";
    function load(kind) {
      if (current === kind) return;
      current = kind;
      container.querySelectorAll("[data-view]").forEach((button) => {
        button.classList.toggle("is-active", button.dataset.view === kind);
      });
      stats.innerHTML = "软件光栅 <b>渲染中…</b>";
      const url = `/api/mesh/${kind}/preview.png?size=960&t=${Date.now()}`;
      image.onload = () => {
        stats.innerHTML = `软件光栅 <b>${kind === "chamber" ? "腔体" : "喷注器"}</b>`;
      };
      image.onerror = () => {
        stats.innerHTML = `<b>预览生成失败</b>`;
      };
      image.src = url;
    }
    container.querySelectorAll("[data-view]").forEach((button) => {
      button.addEventListener("click", () => {
        if (!button.disabled) load(button.dataset.view);
      });
    });
    load("chamber");
    return { dispose() { image.onload = null; image.onerror = null; image.src = ""; } };
  }

  function mount(container, options) {
    const opts = options || {};
    const glOk = canUseWebGL();
    if (opts.renderMode === "software" || !glOk) {
      return mountSoftware(container, opts, glOk
        ? "已选择 CPU 后端：使用 Pillow 软件栅格预览（无 WebGL）"
        : "当前环境不支持 WebGL，已自动回退软件栅格预览");
    }
    container.innerHTML = `
      <div class="viewer-loading">加载模型</div>
      <div class="viewer-tools">
        <button class="mini" data-view="chamber" type="button">腔体</button>
        <button class="mini" data-view="injector" type="button"${opts.hasInjector ? "" : " disabled"}>喷注器</button>
        <button class="mini" data-act="wire" type="button">线框</button>
        <button class="mini" data-act="rotate" type="button">旋转</button>
        <button class="mini" data-act="reset" type="button">复位</button>
      </div>
      <div class="viewer-stats" id="viewer-stats">尺寸 <b>—</b></div>
      <div class="viewer-hint">拖拽旋转 · 滚轮缩放</div>
    `;
    const loading = container.querySelector(".viewer-loading");
    const stats = container.querySelector("#viewer-stats");

    if (!window.THREE) {
      loading.textContent = "three.js 未加载";
      return { dispose() {} };
    }

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(34, 1, 0.01, 1000);
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x000000, 0);
    if (THREE.sRGBEncoding !== undefined) renderer.outputEncoding = THREE.sRGBEncoding;
    if (THREE.ACESFilmicToneMapping !== undefined) {
      renderer.toneMapping = THREE.ACESFilmicToneMapping;
      renderer.toneMappingExposure = 1.12;
    }
    renderer.domElement.setAttribute("aria-label", "发动机三维预览");
    container.insertBefore(renderer.domElement, container.firstChild);

    const controls = new THREE.OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.07;
    controls.rotateSpeed = 0.7;
    controls.zoomSpeed = 0.85;
    controls.panSpeed = 0.5;
    controls.autoRotateSpeed = 0.9;

    scene.add(new THREE.AmbientLight(0x584a78, 0.9));
    const hemi = new THREE.HemisphereLight(0xa98cff, 0x09070f, 0.55);
    scene.add(hemi);
    const key = new THREE.DirectionalLight(0xf3ecff, 1.25);
    key.position.set(1.4, 2.2, 1.6);
    scene.add(key);
    const rim = new THREE.PointLight(0x9d6bff, 1.35, 12, 2);
    rim.position.set(-2.2, 1.1, -1.8);
    scene.add(rim);
    const warm = new THREE.PointLight(0xf5b301, 0.5, 10, 2);
    warm.position.set(2.4, -0.9, 1.2);
    scene.add(warm);

    const grid = new THREE.GridHelper(4, 16, 0x6a4bd0, 0x241d3a);
    grid.material.transparent = true;
    grid.material.opacity = 0.45;
    grid.position.y = -1;
    scene.add(grid);

    const group = new THREE.Group();
    group.rotation.x = -Math.PI / 2; // 把设计坐标系 (Z 向上) 转成 three.js 的 Y 向上
    scene.add(group);

    const loader = new THREE.GLTFLoader();
    let disposed = false;
    let frame = 0;
    let modelRoot = null;
    let wireframe = false;
    let currentView = "";
    let autoRotate = false;
    let meshMaterial = null;

    function resize() {
      const width = Math.max(container.clientWidth, 320);
      const height = Math.max(container.clientHeight, 320);
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
    }

    const observer = new ResizeObserver(resize);
    observer.observe(container);
    resize();

    function animate() {
      if (disposed) return;
      frame = requestAnimationFrame(animate);
      controls.autoRotate = autoRotate;
      controls.update();
      renderer.render(scene, camera);
    }
    animate();

    function disposeModel() {
      if (!modelRoot) return;
      group.remove(modelRoot);
      modelRoot.traverse((child) => {
        if (child.isMesh) {
          if (child.geometry) child.geometry.dispose();
          if (child.material) {
            const materials = Array.isArray(child.material) ? child.material : [child.material];
            materials.forEach((material) => material.dispose && material.dispose());
          }
        }
      });
      modelRoot = null;
    }

    function frameModel() {
      group.position.set(0, 0, 0);
      group.updateMatrixWorld(true);
      const box = new THREE.Box3().setFromObject(group);
      if (box.isEmpty()) return;
      const size = box.getSize(new THREE.Vector3());
      const center = box.getCenter(new THREE.Vector3());
      group.position.sub(center);
      group.updateMatrixWorld(true);
      const centered = new THREE.Box3().setFromObject(group);
      const maxDim = Math.max(size.x, size.y, size.z) || 1;
      grid.position.y = centered.min.y - maxDim * 0.02;
      const scale = Math.max(0.5, maxDim);
      grid.scale.setScalar(scale / 1.8);
      grid.position.y = centered.min.y;

      camera.near = maxDim / 100;
      camera.far = maxDim * 100;
      const distance = maxDim * 1.85;
      camera.position.set(distance * 0.72, distance * 0.46, distance * 0.78);
      controls.target.set(0, 0, 0);
      controls.minDistance = maxDim * 0.35;
      controls.maxDistance = maxDim * 6;
      camera.updateProjectionMatrix();
      controls.update();
      stats.innerHTML = `<span>尺寸 <b>${fmtMm(size.x)} × ${fmtMm(size.z)} × ${fmtMm(size.y)} mm</b></span>`;
    }

    function applyMaterial(root) {
      meshMaterial = new THREE.MeshStandardMaterial({
        color: 0xb8a6df,
        metalness: 0.38,
        roughness: 0.38,
        emissive: 0x1a1030,
        emissiveIntensity: 0.6,
        side: THREE.DoubleSide,
        wireframe,
      });
      root.traverse((child) => {
        if (!child.isMesh) return;
        // 导出的 GLB 不带法线；缺少法线时 PBR 光照会得到全黑结果，需要就地补算。
        const geometry = child.geometry;
        if (geometry && !geometry.getAttribute("normal") && geometry.computeVertexNormals) {
          try {
            geometry.computeVertexNormals();
          } catch (_) { /* 保底：无法计算时仅靠自发光与基础光照 */ }
        }
        child.material = meshMaterial;
        child.castShadow = false;
        child.receiveShadow = false;
      });
    }

    function setLoading(text) {
      loading.textContent = text;
      loading.classList.remove("is-hidden");
    }

    function load(kind) {
      if (currentView === kind && modelRoot) return;
      currentView = kind;
      disposeModel();
      setLoading("加载模型");
      container.querySelectorAll("[data-view]").forEach((button) => {
        button.classList.toggle("is-active", button.dataset.view === kind);
      });
      const url = `/api/mesh/${kind}?t=${Date.now()}`;
      loader.load(url, (gltf) => {
        if (disposed) return;
        modelRoot = gltf.scene;
        applyMaterial(modelRoot);
        group.add(modelRoot);
        frameModel();
        loading.classList.add("is-hidden");
      }, (event) => {
        if (event && event.total) {
          setLoading(`加载模型 ${Math.round((event.loaded / event.total) * 100)}%`);
        }
      }, (error) => {
        console.error(error);
        setLoading("模型加载失败");
      });
    }

    container.querySelectorAll("[data-view]").forEach((button) => {
      button.addEventListener("click", () => {
        if (button.disabled) return;
        load(button.dataset.view);
      });
    });

    container.querySelectorAll("[data-act]").forEach((button) => {
      button.addEventListener("click", () => {
        const action = button.dataset.act;
        if (action === "wire") {
          wireframe = !wireframe;
          if (meshMaterial) meshMaterial.wireframe = wireframe;
          button.classList.toggle("is-active", wireframe);
        } else if (action === "rotate") {
          autoRotate = !autoRotate;
          button.classList.toggle("is-active", autoRotate);
        } else if (action === "reset") {
          frameModel();
        }
      });
    });

    setLoading("加载模型");
    load("chamber");

    if (window.__VIEWER_DEBUG) {
      window.__viewer = {
        scene, camera, renderer, group, controls,
        get material() { return meshMaterial; },
        get model() { return modelRoot; },
      };
    }

    return {
      dispose() {
        disposed = true;
        cancelAnimationFrame(frame);
        observer.disconnect();
        disposeModel();
        controls.dispose();
        renderer.dispose();
        if (renderer.domElement && renderer.domElement.parentNode) {
          renderer.domElement.parentNode.removeChild(renderer.domElement);
        }
      },
    };
  }

  window.Viewer3D = { mount };
})();

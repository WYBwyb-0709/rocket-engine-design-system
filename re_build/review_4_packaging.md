# 4 号审查报告 · 打包与依赖（rocket_engine）

> 审查范围：CUDA 可选加速（`accel.py`、`render_backend.py`、`webui/js/accel.js`、`tests/test_accel.py`）在 PyInstaller onefile（`RocketEngine_v19.spec` → `RocketEngine_v19.exe`，82.8 MB）下的打包与依赖风险。
> 约束：本轮**未改任何代码**、**未重新打包**、**未安装/下载任何依赖**；本机无 NVIDIA 显卡，所有 GPU 实卡行为均为**未在真卡验证**。
> 标注约定：**[已验证]** = 本轮实际执行命令并看到输出；**[静态推断]** = 读源码/读 PyInstaller loader 源码得出的结论，未在 exe 内运行验证。

## 一、结论速览

1. "未新增依赖" 这句**在打包层面成立**：包内没有 CuPy / torch，Pillow 也不是本功能新增（旧 tk exe 里就有）；`accel.py`、`render_backend.py`、`webui/js/accel.js` 都已被自动收集，**spec 无需改动即可打出可运行包**（已验证）。
2. 但 CUDA 在打包版里**永远不可能真正生效**：frozen 后 `importlib.util.find_spec("cupy")` 恒为 `None`，用户在自己机器上 `pip install cupy` 也看不见（[静态推断]，依据 PyInstaller loader 源码）。这是"装了也用不上"的假加速。
3. 即使不用 exe、直接跑源码，`accel.matmul()` **也没有任何业务调用点**（仅测试与 selftest 用），所以"CUDA 并行计算"目前不加速任何设计计算（[已验证] 全仓 grep）。
4. 软依赖的写法在 frozen 下是**安全的**：只会误判为"没有"（false negative），不会误判为"有"（false positive），也不会抛异常导致服务崩（[已验证] loader 源码 + [静态推断]）。
5. `render_backend.py` **不构成内存尖峰**：8.2 万面 / 960px 实测 tracemalloc 峰值 18.7 MB、进程峰值工作集 80.7 MB（[已验证]），3 GB 机器不会因此 OOM；真正的代价是**耗时 ~12 s**（[已验证]）。
6. 其余问题集中在：软件预览 12 s 且全程持 `STATE_LOCK`、`nvidia-smi` 子进程在窗口化 exe 下会闪黑框、临时目录每次启动泄漏、matplotlib 死重 ~7 MB、spec 的相对路径与木偶清单脆弱性。

## 二、问题清单

### P1-1 CUDA 在打包版恒不可用，UI 仍允许选择（产品承诺与实际不符）

- 位置：`accel.py:101`（`"cupy": importlib.util.find_spec("cupy") is not None`）、`accel.py:269`、`accel.py:203`；UI 文案 `webui/js/accel.js:168`。
- 后果：onefile 运行时 `sys.path` 只含 `_MEIPASS`（及 `base_library.zip`），用户的 `site-packages` 不在其中；`PyiFrozenFinder.find_spec()` 对不在 PYZ、也不在 `_MEIPASS` 的名字直接返回 `None`。因此**用户在装完 exe 后再 `pip install cupy` 也永远不会被包内服务看到**，CUDA 选项永远走回退分支，并给出"未安装 CuPy / CUDA 版 PyTorch"的错误原因（实际是"打包版不含运行时"，归因不准）。
- 修法（任选其一，均不改行为契约）：
  - 在 `resolve()`/`status()` 里检测 `getattr(sys, "frozen", False)`，frozen 下把原因改成"打包版未内置 CUDA 运行时（构建时未收集 CuPy）"，并在 UI 里把 CUDA 选项置灰/标注"打包版不可用"。
  - 或明确声明"仅源码运行支持 CUDA"，README + UI 同步。
  - **不建议**为"支持运行时安装"去把 CuPy 打进包：CuPy 含 CUDA 运行库，体积数百 MB 级别，与"磁盘紧张 / 82.8 MB 产物"直接冲突。
- 证据：[已验证] 包内 `cupy`/`torch` 条目数均为 0；[静态推断] frozen 查找语义。

### P1-2 `accel.matmul()` 无业务调用点，"CUDA 并行计算"不加速任何计算

- 位置：`accel.py:261-277`；全仓引用只有 `tests/test_accel.py:96`、`accel.py:348-393`（selftest）。
- 后果：设计主流程（`design.py` / `components.py`）完全没接 `accel`，用户即使成功开启 CUDA，实际设计/优化/热力学计算仍是纯 NumPy/CPU；selftest 能跑出加速比，会让 UI 看起来"已加速"，但业务无感。
- 修法：要么把矩阵热点接到 `accel.matmul()` 并实测（并处理"NumPy 与 CuPy 往返拷贝"成本），要么把 UI 文案从"CUDA 并行计算"改成"GPU 自检 / 实验性"，避免误导。
- 证据：[已验证] `grep -n "accel\."` 全仓结果。

### P2-3 `nvidia-smi` 子进程在窗口化 exe 下会闪黑框

- 位置：`accel.py:41-58`（`subprocess.run(command, capture_output=True, text=True, timeout=8, check=False)`），spec `console=False`（`RocketEngine_v19.spec:67`）。
- 后果：在有 NVIDIA 驱动的机器上，任何一次枚举（`/api/bootstrap`、打开加速面板、30 s 缓存过期后的 status）都会弹出一个短暂的黑色控制台窗口。属可见的 UI 瑕疵，且在无显卡机器上不会暴露，容易被漏测。
- 修法：Windows 下加 `creationflags=subprocess.CREATE_NO_WINDOW`（并配 `startupinfo` 隐藏窗口），或沿用 `shell=False` + 上述 flags。
- 证据：[静态推断]（本机无 `nvidia-smi`，无法触发；[已验证] `nvidia-smi` 不在 PATH）。

### P2-4 软件预览 ~12 s，且在 `STATE_LOCK` 内做渲染

- 位置：`server.py:451-464`（`preview_path`，`with STATE_LOCK:` 覆盖到 `render_backend.render_mesh_png(...)`）、`render_backend.py:80-89`（逐面 `ImageDraw.polygon` 循环）。
- 后果：8.2 万面 / 960px 实测 11.97 s（[已验证]）；同期所有需要 `STATE_LOCK` 的接口（建网格、任务状态、保存/加载等）被阻塞，最长可卡十几秒；前端 `viewer3d.js:47` 在 WebGL 不可用时按 chamber/injector 各请求一次，串行则 ~24 s。3 GB 机器若 WebView2 走软件渲染，这条路径会真实触发。
- 修法：锁内只做"缓存命中/占位标记"，把渲染放到锁外并用 per-key 锁；或渲染前做面数阈值降采样（例如 >3 万面先 `mesh.simplify`/降低 `size`），至少把 12 s 压到 1-3 s 量级。
- 证据：[已验证] 基准耗时。

### P2-5 `TEMP_DIR` 每次启动新建且从不清理（磁盘紧张下累积）

- 位置：`server.py:51`（`tempfile.mkdtemp(prefix="rocket_web_")`），全文件无 `rmtree`；预览图写入 `server.py:461`。
- 后果：每启动一次进程就在 `%TEMP%` 留一个目录；本轮观测到当天已累积 **88 个** `rocket_web_*` 目录（多数为空，少数 1.6 MB）。预览 PNG 还会按 `mesh_generation` 累积（单张 ~192 KB，[已验证]）。
- 修法：启动时清理本前缀下超过 N 小时的旧目录（带同样前缀，避免误删他人目录）；或退出时 `shutil.rmtree(TEMP_DIR, ignore_errors=True)`；预览只保留最新一代。
- 证据：[已验证] `Get-ChildItem $env:TEMP -Filter rocket_web_*` 计数与大小。

### P2-6 matplotlib 被打进包（~7.1 MB 压缩 / 14.6 MB 解压），当前 exe 已不含 tk 界面却仍保留

- 位置：`design.py:2699-2704`（GIF 导出函数内 `import matplotlib.pyplot as plt`，PyInstaller 会静态收集）；`RocketEngine_v19.spec` 未 `excludes`。
- 后果：包内 matplotlib 相关条目 309 个，压缩 7.1 MB；`user.py`/`ui_components.py` 已不在包内（[已验证] 条目数 0），因此这份体积只服务一个"可选 GIF 动画导出"，对磁盘与冷启动解包都是净负担；若 GIF 导出缺 `imageio` 本来就会失败回退，收益更低。
- 修法：若确认 GIF 导出在桌面端可舍弃，可在 spec 加 `excludes=['matplotlib', 'matplotlib.backends.backend_tkagg']` 再打一版验证；**必须真机回归**报表/GIF 相关入口，不能仅凭静态判断。规划上不建议本轮为验证体积而重新打包。
- 证据：[已验证] 归档条目与字节统计、全仓 matplotlib 引用点。

### P2-7 hiddenimports 里有装不上的条目（httptools）

- 位置：`RocketEngine_v19.spec:18`（`uvicorn.protocols.http.httptools_impl`）。
- 后果：环境里没有 `httptools`（[已验证] `find_spec` 为 False、包内条目 0），PyInstaller 构建会打 "Hidden import not found" 警告；运行期 uvicorn 自动回退 h11（h11 已打包，[已验证] 11 条）。功能无碍，但清单失真，后续容易被误读为"已启用 httptools"。
- 修法：删掉该条目，或安装 httptools（不推荐，体积收益为负）。

### P2-8 spec 的脆弱性（以后新增文件/子目录时的漏收集风险）

- 位置：`RocketEngine_v19.spec:40`（`Analysis(['launch.py'])` 相对路径）、`:43`（`datas=[('webui','webui')]` 相对路径）、`:4-5`（`hiddenimports` 未显式列 `accel`/`render_backend`）。
- 现状：`datas` 是整目录拷贝，**新增子目录会自动带入**（[已验证] `webui/js/accel.js` 在包内，16 个文件与源码一一对应；目录就地比对已由其他 agent 做过，此处不重复）。
- 风险点：
  1. `datas`/`Analysis` 用相对路径 → 构建必须 `cwd=rocket_engine`（README 已写明），否则 `datas` 找不到 `webui` 直接失败（是"大声失败"，不算隐蔽）。
  2. `accel`/`render_backend` 能进包只因 `server.py:31-33` 是**顶层静态 import**；若以后有人改成函数内 `importlib.import_module("accel")` 这种动态名字，PyInstaller 不会收集 → 运行时 ImportError（隐蔽）。同类隐患已有先例：`design.py:112` 的 `_LazyModule("trimesh")` 靠 `collect_submodules('trimesh')` 兜底。
  3. `upx=True`（`spec:64`）在压缩 DLL/PYD 时偶尔触发杀软误报或启动异常；本轮未测，仅提示。
- 修法：`datas` 用 `Path(__file__).parent / 'webui'` 绝对化；`hiddenimports` 补 `'accel', 'render_backend'`；动态导入处旁加注释约束"新模块必须进 spec"。

### P2-9 `render_backend` 失败路径无兜底（PIL 缺失/网格异常 → 500）

- 位置：`render_backend.py:25`（函数内 `from PIL import ...`）、`:31` / `:33`（`raise ValueError`）、`server.py:1162`（无 try/except）。
- 后果：`/api/mesh/{kind}/preview.png` 会以 500 结束，前端只显示"预览生成失败"（`viewer3d.js:52`），没有可操作提示。PIL 当前确实在包内（[已验证]），但若以后瘦身 exe 移除了 Pillow 就会变成运行期 500 而非清晰降级。
- 修法：接口层捕获 ImportError/ValueError，返回 503 + `{"reason": "..."}`，前端显示原因；Pillow 缺失时直接告知"软件预览不可用"。

## 三、只读验证证据（命令与输出）

### E1 包内实际收集了什么（onefile 归档清单）

命令：

```
.\.venv\Scripts\pyi-archive_viewer.exe -l -r "rocket_engine\RocketEngine_v19.exe"
```

关键输出（节选）：

```
 0, 1634401, 10935, 'accel'
 0, 12274045, 3535, 'render_backend'
 0, 16398128, 35266, 'server'
 4358938, 1030966, 2662400, 1, 'b', 'PIL\_imaging.cp313-win_amd64.pyd'
 61361673, 3230, 9351, 1, 'b', 'webui\js\accel.js'
```

条目计数（同一份清单上过滤）：

| 名字 | 条目数 |
|---|---|
| accel / render_backend / server | 1 / 1 / 1 |
| cupy | **0** |
| torch | **0** |
| httptools | **0** |
| h11 | 11 |
| uvicorn | 45 |
| manifold3d | 1 |
| user（tk 界面） | **0** |
| ui_components（tk 界面） | **0** |
| PIL | 存在（见上） |
| webui | 16 个文件，含 `js/accel.js`，与源码目录一一对应 |

### E2 Pillow 不是本次新增的依赖（旧 tk exe 对照）

命令：对 `rocket_engine\RocketEngine_v19_tk.exe`（cp312，旧产物）做同样归档列举并过滤。

输出：`PIL` 相关行 105 条，含同一组 `PIL\_imaging/_avif/_webp/_imagingcms/_imagingft` 的 `.pyd`；`render_backend`/`accel`/`webui` 条目为 0（该旧包无这些文件）。

结论：**Pillow 在本次改动前就已在包里**，`render_backend.py` 没有引入新的解包体积。

### E3 构建环境与可选依赖探测

命令：

```
.\.venv\Scripts\python.exe -c "import sys; print(sys.version); import importlib.util as u; [print(n, u.find_spec(n) is not None) for n in ['cupy','torch','PIL','httptools','h11']]"
```

输出：

```
3.13.13 (tags/v3.13.13:01104ce, Apr  7 2026, 19:25:48) [MSC v.1944 64 bit (AMD64)]
cupy False
torch False
PIL True
httptools False
h11 True
```

补充：`site-packages` 里 Pillow 13.0.0、PyInstaller 6.22.3、trimesh 5.2.0、pywebview 6.2.1；**没有 cupy / torch**。`nvidia-smi` 不在 PATH（`Get-Command nvidia-smi` 无输出）。

> 注意：exe 是 cp313 构建，而 `requirements.txt` 注释仍写 "Python 3.12"；旧 tk exe 是 cp312。属文档漂移，不影响运行（[已验证]）。

### E4 frozen 下 `find_spec` 的真实语义（读 PyInstaller loader 源码）

`.venv\Lib\site-packages\PyInstaller\loader\pyimod02_importers.py`：

- `PyiFrozenFinder.find_spec()`（L262-290）：先查 PYZ；未命中时用 fallback finder（基于 `sys.path` 上的 `FileFinder`）在 `_MEIPASS` 内找；再找不到就 **`return None`**，不会抛异常。
- `install()`（L655-680）：只移除 `WindowsRegistryFinder`，不加入用户 `site-packages`；`sys.path` 由 bootloader 设为 `_MEIPASS` 体系。
- `pyiboot01_bootstrap.py`（L33-40）：显式清空 `VIRTUAL_ENV`，防止被第三方包追加到 `sys.path`。

结论（[静态推断]）：包内 `find_spec("cupy")` **恒为 None**，不会误报为 True；`cupy` 未被收集时 `_cupy()` 也永远不会被调用。软依赖模式在 frozen 下是安全的"降级"，但也是"永远降级"。

### E5 `render_backend` 耗时与内存实测（本机 venv，非 exe）

脚本（临时目录，非仓库文件）：`%TEMP%\render_bench.py`、`render_bench2.py`，用 `trimesh.creation.icosphere(subdivisions=6)`（81920 面 / 40962 顶点），`size=960`：

```
faces 81920 verts 40962
result {'faces': 81920, 'drawn': 81920, 'size': 960, 'seconds': 11.974, ...}
png_size 192420
```

内存（第二次运行同时开 `tracemalloc`，注意 tracemalloc 会让耗时膨胀到 217 s，**耗时以第一次 11.974 s 为准**）：

```
mem_before(ok,ws_MB,peak_MB) (1, 60.0, 65.7)
tracemalloc_peak_MB 18.7
mem_after(ok,ws_MB,peak_MB) (1, 17.0, 80.7)
```

结论：**内存尖峰不存在**（进程峰值工作集 80.7 MB，Python 层峰值 18.7 MB），3 GB 机器不会因这一步 OOM；瓶颈是 **CPU 时间 12 s**（逐面 Python 循环 + 无背面剔除）。

### E6 临时目录泄漏

命令：`Get-ChildItem $env:TEMP -Filter "rocket_web_*" -Directory`。

输出：当天存在 **88 个** `rocket_web_*` 目录（多数 0 文件；少数 1.6 MB / 2 文件，含 GLB 与预览 PNG）。`server.py` 全文没有 `rmtree`。

### E7 冷启动相关（静态）

- onefile 启动需把 ~82.8 MB 归档解到 `%TEMP%`；本轮未计时（不重新打包、不长时间运行 GUI）。
- `launch.py:154-160,181` 在启动后立刻起 `_preload` 线程，`design.preload()`（`design.py:178-186`）导入 `trimesh` + `scipy.interpolate/optimize` → 与 UI 首屏并行，3 GB 机器上是内存/CPU 竞争点。这属既有行为，与本轮新增文件无关（新增 `accel`/`render_backend` 顶层只 import numpy，**无解包膨胀**，[已验证] 包内新增条目仅 3.5 KB + 10.9 KB 级）。

## 四、明确区分"已验证 / 静态推断"

| 结论 | 状态 |
|---|---|
| 包内含 accel、render_backend、webui/js/accel.js；不含 cupy、torch、httptools | 已验证（E1） |
| Pillow 在本次改动前已在包内 | 已验证（E2） |
| venv 无 cupy/torch；本机无 nvidia-smi | 已验证（E3） |
| 8.2 万面/960px 渲染 11.974 s，峰值工作集 80.7 MB | 已验证（E5） |
| TEMP 下 88 个残留目录、无 rmtree | 已验证（E6） |
| matplotlib 7.1 MB 压缩 / 309 条目 | 已验证（E1 统计） |
| frozen 下 `find_spec("cupy")` 恒 None、装 CuPy 也用不上 | **静态推断**（E4，依据 PyInstaller loader 源码，未在 exe 内运行） |
| 窗口化 exe 调 nvidia-smi 会闪黑框 | **静态推断**（无卡、未运行 exe） |
| 包内 CUDA 实算不可用 | **未在真卡验证**（本机无 NVIDIA 显卡；任何"GPU 可用"断言均不成立） |
| onefile 冷启动秒数 | 未测（不重新打包、不长时间跑 GUI） |

## 五、给 spec 的最小改动建议（本轮不执行）

```python
# 本轮不修改；供后续打包时评估
from pathlib import Path
ROOT = Path(__file__).resolve().parent
datas = [(str(ROOT / 'webui'), 'webui')]
hiddenimports += ['accel', 'render_backend']          # 显式化，防未来改成动态导入
# hiddenimports 删除 'uvicorn.protocols.http.httptools_impl'（环境无 httptools）
# 可选：excludes=['matplotlib', ...] 前必须真机回归 GIF/报表入口，不建议凭静态判断就瘦身
```

---

## 六、第二轮补充核查（可选依赖 / 线程 / 子进程 / 冷启动）

### C1 是否有"顶层 import 可选依赖"（会让服务缺依赖时直接崩）

全仓 `*.py` 的 import 位置核查（[已验证] grep）：

- `accel.py` 顶层只有 `numpy` + 标准库；`torch`/`cupy` 全在函数内（`accel.py:92,257,316`）。
- `render_backend.py` 顶层只有 `numpy` + `math/time`；`from PIL import Image, ImageDraw` 在函数内（`render_backend.py:25`）。
- `design.py` 顶层只有 `numpy`；`trimesh` 用 `_LazyModule`（`design.py:112`），`scipy` 惰性（`:115-118`），`manifold3d` 仅在 `preload()/依赖检查` 函数内（`:188,2753`）。
- `server.py:31-33` 对 `accel` / `render_backend` 是顶层 import，但这三个模块自身都没有顶层可选依赖，因此**缺 CuPy/torch/PIL 时服务仍能启动**（[已验证] 源码）。

结论：软依赖写法正确；最坏情况是功能降级（预览 500 / CUDA 回退），不是启动崩溃。

### C2 多进程 / 递归启动风险

全仓 grep `multiprocessing|freeze_support|sys\.executable|importlib\.metadata|pkg_resources` → **0 命中**（[已验证]）。

- 没有 `multiprocessing`，不存在 frozen 下缺 `freeze_support()` 或子进程重复启动 exe 的问题。
- `accel.py` 唯一的子进程是 `nvidia-smi`，`command[0]` 取自 `shutil.which()` 的**绝对路径**（`accel.py:43-52`），不会解析成 `sys.executable`，**不存在"exe 启动自己"的递归风险**（[已验证] 源码）。
- 未使用 `importlib.metadata` / `pkg_resources`，因此不存在"打包后版本元数据查不到"的隐患（[已验证]）。

### C3 preload 线程在 frozen 下的行为

- `launch.py:181` 启动 `_preload` daemon 线程 → `design.preload()`（`design.py:178-186`）导入 `trimesh`、`scipy.interpolate/optimize`、`manifold3d`。
- frozen 下这些模块都在 PYZ 内（[已验证] archive 有 trimesh/scipy/manifold3d 条目），导入路径正常；异常被 `except Exception: pass` 吞掉（`launch.py:154-160`），不会中断主流程。
- 风险点（[静态推断]）：该线程与 UI 首屏、以及后续 `bootstrap` 请求并发，在 3 GB 机器上形成短时内存/CPU 竞争；且 `accel.status()` 在 `/api/bootstrap`（`server.py:941`）里同步执行，如果未来把 torch 打进包，`_torch_cuda_available()` 会在这里触发 1–2 s 导入（`accel.py:89-95`），拉长首屏。当前包内无 torch，因此不触发（[已验证] 条目 0）。
- 线程本身不涉及 GIL 之外的资源，无 frozen 特有问题。

### C4 `nvidia-smi` 子进程（补充）

- 调用点唯一（`accel.py:41-58`），带 `timeout=8`、`check=False`、`capture_output=True`，异常被吞并写入 `errors` → 不会因无驱动崩溃（[已验证] 源码）。
- 在 windowed（`console=False`）exe 内会弹控制台窗口（见 P2-3）；本机无 `nvidia-smi`，无法实测（[静态推断]）。
- 缓存 30 s（`CACHE_TTL`）意味着 status 轮询不会每次都起子进程；但 `matmul()`（`accel.py:268`）每次调用都会 `resolve()` → `load_settings()` + 缓存枚举，若未来真的接入设计热路径，**每个矩阵乘都走一次设置读取**（含 JSON 文件读，30 s 内不读盘但会加锁），这是接入前需要改的点（[已验证] 源码，[静态推断] 性能）。

### C5 冷启动与 3 GB 内存

- 新增文件对解包体积的贡献：`accel.py` 10.9 KB + `render_backend.py` 3.5 KB + `accel.js` 9.3 KB（压缩后更小，[已验证] archive 条目字节），可忽略；Pillow 为既有内容（E2）。
- onefile 每次启动仍要解 ~82.8 MB 归档；`upx=True`（`spec:64`）可能进一步拉长解包并增加杀软误报概率，本轮未测（[静态推断]）。
- 运行期内存：实测单次软件预览峰值工作集 80.7 MB（E5）；服务本体 + trimesh/scipy 预加载的常驻占用未在本轮测量（未长时间运行 GUI），不给出数字（[未测]）。
- **不存在"解包/导入膨胀导致 OOM"的证据**；真正与 3 GB 相关的是"12 s 渲染 + 锁"与"预加载线程竞争"，见 P2-4。

### C6 未做的验证（明确声明）

- 未在 exe 内运行任何代码（运行 exe 会拉起 WebView2/浏览器窗口，干扰同机其他 agent；且约束要求只读审查），因此以下均为静态推断：frozen 下 `find_spec` 的实际返回值、`nvidia-smi` 黑框、CUDA 回退文案。
- 未做真卡验证：本机无 NVIDIA 显卡，**任何"GPU 在打包/非打包环境可用"的断言都不成立**。

## 七、汇总（按优先级）

| 编号 | 严重度 | 一句话 | 状态 |
|---|---|---|---|
| P1-1 | P1 | 打包版永远用不上 CUDA，UI 却允许选择 | 静态推断 + 归档已验证 |
| P1-2 | P1 | `matmul` 未接入业务，CUDA 不加速任何计算 | 已验证 |
| P2-3 | P2 | `nvidia-smi` 在窗口化 exe 闪黑框 | 静态推断 |
| P2-4 | P2 | 软件预览 12 s 且持 `STATE_LOCK`，阻塞其它接口 | 已验证（耗时/锁） |
| P2-5 | P2 | `TEMP_DIR` 每次启动泄漏，已积 88 个目录 | 已验证 |
| P2-6 | P2 | matplotlib 7.1 MB 死重（仅服务可选 GIF 导出） | 已验证（体积） |
| P2-7 | P2 | hiddenimports 含未安装的 httptools | 已验证 |
| P2-8 | P2 | spec 相对路径 + 未显式列新模块，未来易漏收集 | 静态推断 |
| P2-9 | P2 | 预览失败无兜底，直接 500 | 已验证（源码） |

**关于"spec 是否真的无需改动"**：当前版本**确实无需改动**即可正常打包（[已验证] 归档内三个新文件齐全、16 个 webui 文件齐全）。上面第五节的改动只是"降低未来踩坑概率 / 瘦身"的可选项，不是本轮必须项。

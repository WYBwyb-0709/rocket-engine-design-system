# CUDA 加速 · 四路审查合并修复计划

> 汇总人视角：四份报告（1 号数值正确性、2 号回退与异常安全、3 号多卡枚举与调度、4 号打包与依赖）逐条对照源码复核后合并。
> 本轮**未修改任何产品代码**，只新建本文件；唯一执行的测试是 `tests/test_accel.py`。
> 环境：Windows / Python 3.13 / **无 NVIDIA 显卡、无 nvidia-smi、无 CuPy/torch**。

## 0. 本轮基线（自测）

| 项目 | 命令 | 结果 |
|---|---|---|
| 现有测试 | `.\.venv\Scripts\python.exe -m pytest tests\test_accel.py -q`（cwd=`rocket_engine`） | **12 passed, 1 warning, 46.43 s**（全绿，说明当前缺陷全部无测试保护） |
| `multi_gpu` 强转 | `accel._normalize({"multi_gpu":"false"})` | `multi_gpu=True`（`bool("false")` 为真） |
| `device` 强转 | `accel._normalize({"device":"3.9"})` | `device=0`（`int("3.9")` 抛错后回默认） |
| `matmul` 精度 | `accel.matmul(float64, float64)` | 输出 `float32` |
| int64 截断 | `accel.matmul([[2**24+1]],[[1]])` | `16777216`（丢 1） |
| `size` 钳位 | `selftest(size=0)` / `selftest(size=-7)` | `512` / `64` |
| 软件预览耗时 | `render_backend.render_mesh_png(icosphere(sub=6)=81920 面, size=960)` | **3.18 / 3.87 / 3.53 / 2.06 s**（4 号报 11.97 s） |
| TEMP 泄漏 | `(Get-ChildItem $env:TEMP -Filter rocket_web_* -Directory).Count` | **85** |

### 复核差异（必须标注）

| 原报告结论 | 复核结果 | 处理 |
|---|---|---|
| 4 号 P2-4「8.2 万面/960px 实测 11.97 s」 | **复核不成立（量级）**：同参数本轮 4 次为 2.06–3.87 s，波动大；11.97 s 无法复现 | 保留"锁内渲染"结构缺陷（FIX-27），耗时量级下调为 2–4 s（串行两次约 4–8 s） |
| 3 号 P2-8「`split(",")` 非 CSV 解析」 | **成立但影响面需限定**：仅当 GPU 名含逗号时错位 | 与"列数 <5 跳过"合并为 FIX-20 |
| 2 号 P1-2「用户选 20 GB 卡被按 100 MB 卡判死」 | **代码成立**：`_select_device` 返回**用户填写的数字**，`resolve:205` 用该数字**当下标** `devices[device_index]`；仅当 smi index 与列表位置不一致（CUDA_VISIBLE_DEVICES / MIG / 非连续序号）时触发 | 保留为 FIX-07 触发条件 |
| 4 号 P2-5「当天 84–88 个 `rocket_web_*`」 | 成立（本轮 85，最新一个 20:02 创建） | 保留 |
| 4 号 P1-1「frozen 后 `find_spec("cupy")` 恒 None」 | 代码依据成立：本机 PyInstaller `PyiFrozenFinder.find_spec` 在 PYZ 未命中且 fallback（`_MEIPASS`）未命中时 **`return None`**（`pyimod02_importers.py:277-290`）；但**未在 exe 内实跑**，仍属静态推断 | 保留为 FIX-03 |
| 1 号「8 个变异 6 个漏网」 | **本轮未重跑变异测试**，沿用报告结论 | 作为 FIX-13 的证据，不新增断言 |

其余所有引用行号（`accel.py:48-50,52,61-63,101,110-120,132-139,144-158,165-171,169,196-201,202-210,215-219,231,261-277,300-332,359,382-385`；`accel.js:44-52,94-103,188-206,224-228`；`server.py:51,451-464,941,1162`；`render_backend.py:25-33,80-89`；`spec:18,40,43,67`；`tests/test_accel.py:72-98`）**均已逐条打开确认，无行号偏移**。

---

## 1. 去重合并表（32 条唯一问题）

严重度规则：同一缺陷多人独立发现时取最高严重度；产品承诺失真/静默错误→P0，功能正确性→P1，健壮性/体验/体积→P2。

### P0（2 条）

| 编号 | 缺陷（一句话） | 发现者 | 文件:行号 | 触发条件 | 后果 |
|---|---|---|---|---|---|
| FIX-01 | CUDA **从未接入任何设计计算**：`accel.matmul` 全仓无业务调用方，`components.py` 零矩阵运算，`design.py` 只有 3 元 `lstsq` 与 `Nx3 @ 3`；前端 `computeMode()` 定义后无人调用 | 1号P0-1、2号P1-4、3号P1-6、4号P1-2（4 人） | `accel.py:261-277`；`design.py:547,2171-2183`；`components.py`（无匹配）；`accel.js:224-226,228` | 任何设计/优化/分析流程 | 用户开启 CUDA 后设计计算**仍是纯 CPU**；自检却显示加速比 → 假加速 |
| FIX-02 | **静默降级且谎报**：`resolve` 可判 `compute="cuda"`、label 显示 `CUDA:0`，但 `matmul` 内 `except Exception: pass` 后直接跑 NumPy；GPU 返回 NaN 原样透传 | 1号P1-4、2号P0-1（2 人） | `accel.py:269-277`（`except` 在 275-276）、`accel.py:202,219` | CuPy 已装但设备忙/OOM/驱动异常；矩阵含 NaN | 调用方拿到错误结果却以为来自 GPU；无法定位失败原因 |

### P1（11 条）

| 编号 | 缺陷（一句话） | 发现者 | 文件:行号 | 触发条件 | 后果 |
|---|---|---|---|---|---|
| FIX-03 | 打包版 CUDA **永远不可用**：frozen 下 `find_spec("cupy")` 恒 `None`，且回退原因误归因为"未安装 CuPy" | 4号P1-1（1 人，**需决策 b**） | `accel.py:101,202-203,269`；`accel.js:168` | 运行 onefile exe | 用户装 CuPy 也看不见；UI 仍允许选 CUDA |
| FIX-04 | `matmul` 无条件降 `float32`（含 fallback 返回） | 1号P1-3（1 人） | `accel.py:266-267,277` | 传 float64 / int64 / 高精度标量 | 相对误差 8.98e-8；`2^24+1→16777216` |
| FIX-05 | **无 CPU↔GPU 等价断言**；多卡 `merged` 算出后 `_ = merged` 丢弃；selftest 返回体无 `allclose/max_abs_diff/dtype` | 1号P0-2（1 人，原标 P0） | `accel.py:328-329,386-393` | 每次 selftest / 多卡自检 | 算错了也没人知道；"加速比"可对应错误结果 |
| FIX-06 | `resolve` 仅凭 `find_spec` 宣称 CUDA，不 import、不试算 | 1号P1-5（1 人） | `accel.py:101,202` | CuPy 装损坏/ABI 不匹配/无驱动 | 状态页说可用，实算必失败 |
| FIX-07 | **设备身份混淆**：smi `index` 既当 CUDA ordinal（272/302/325/333）又当列表下标（169-171/205/216/219），未处理 `CUDA_VISIBLE_DEVICES`/MIG | 1号P1-6、2号P1-2、3号P1-3、3号P1-4（4 人） | `accel.py:169-171,205,215-217,219,272,302,325-333` | 非连续 index / CVD 子集 / MIG | 显存判到错卡 → 误回退或选中不存在设备；固定在用错卡 |
| FIX-08 | 多卡计时**含 H2D/回传/cat**，`torch.cuda.synchronize()` 无参，`zip(chunks,targets)` 静默截断，等分不按显存加权，无单卡失败降级 | 1号P1-7、3号P2-14（2 人） | `accel.py:317-332,382-385` | 2 张以上卡 + `multi_gpu` | 加速比被传输开销污染；卡数/分片不匹配时静默少算 |
| FIX-09 | **CuPy 路径无视 `multi_gpu`** | 3号P1-1（1 人） | `accel.py:300-314` vs `317-332` | 装 CuPy + 勾多卡 | 多卡设置形同虚设，仍单卡跑 |
| FIX-10 | 多卡分支**忽略用户选中 device**，固定用全部卡 | 3号P1-2（1 人） | `accel.py:317-325` | 多卡 + 用户选 1 号卡 | 与 UI 选择不符，结果不可预期 |
| FIX-11 | 持久化存 `index` 而非 **UUID** | 3号P1-5（1 人） | `accel.py:133-140,152-158` | 换卡/换槽/驱动重排 | 重启后指向另一张卡 |
| FIX-12 | UI 状态获取失败→默认 `{cpu,0,false}`→**保存覆盖磁盘上的 cuda 配置** | 2号P1-3（1 人） | `accel.js:44-52,94-103,188-206` | `/api/accel/status` 超时/失败时打开面板并保存 | 静默把用户的 CUDA 设置抹成 CPU |
| FIX-13 | 测试**无鉴别力 + 恒真断言 + 无多卡/解析覆盖**：`arange(16)`/`2*eye`、`label.startswith(("CPU","CUDA","OpenGL"))`、只断言 `cpu_ms>0` | 1号P2-12、1号P2-13、1号P2-10、2号P2-13、3号P1-7（3 人） | `tests/test_accel.py:72-81,92-98,101-109`；`accel.py:359` | 任何回归/变异 | 1 号变异实验 6/8 漏网（float32→float16、chunk dim、计时写死、显存门槛→-1） |

### P2（19 条）

| 编号 | 缺陷（一句话） | 发现者 | 文件:行号 | 触发条件 | 后果 |
|---|---|---|---|---|---|
| FIX-14 | 显存 `None`（`[N/A]`/解析失败）**反而放行** CUDA | 1号P2-8、3号P2-10（2 人） | `accel.py:80-84,207-210` | 字段缺失/`[N/A]` | 显存未知即视为充足 |
| FIX-15 | 设置**非原子写** + 每次 `matmul` 重新 `resolve()`（读盘+加锁）；读失败静默回默认 | 1号P2-9、2号P2-10、4号C4（3 人） | `accel.py:144-158,268` | 并发读写/崩溃中断；高频调用 | 配置文件截断为半截 JSON；热路径反复读设置 |
| FIX-16 | `size` 静默钳位（0→512、-7→64、9000→2048） | 1号P2-11（1 人） | `accel.py:359` | 用户/API 传越界 size | 用户以为测了 9000 实际 2048 |
| FIX-17 | `/api/bootstrap` 同步跑 `nvidia-smi`（`timeout=8`），与 preload 线程争资源 | 2号P2-5（1 人） | `accel.py:52`；`server.py:941` | 有驱动但 smi 慢/卡死 | 首屏最长 +8 s；且串行阻塞 |
| FIX-18 | 回退原因**排序把根因压后**（设备号提示在 reasons[0]），toast 只显示第一条 | 2号P2-6（1 人） | `accel.py:186-201`；`accel.js:199,216` | 设备号越界 + 运行时缺失 | 用户只看到"设备号不存在"，真因被隐藏 |
| FIX-19 | 配置强转 `bool("false")→True`、`bool("0")→True`、`"3.9"→0`、`device:true→1` | 2号P2-7、3号P2-12（2 人） | `accel.py:132-139` | 前端/脚本传字符串 | 关闭多卡反而开启；设备号归 0 |
| FIX-20 | nvidia-smi 解析脆弱：`split(",")` 非 CSV；`len(fields)<5` 直接 `continue`；`compute_cap` 字段让老驱动整条命令失败 | 2号P2-8、3号P2-8、3号P2-9（2 人） | `accel.py:48-50,61-63,75-76` | GPU 名含逗号 / 少列 / 老驱动不支持 `compute_cap` | 全部卡丢失并提示"未返回任何设备" |
| FIX-21 | 枚举缓存 30 s **无失效机制** | 2号P2-9（1 人） | `accel.py:110-120` | 插拔卡/驱动更新后 | 30 s 内状态陈旧 |
| FIX-22 | 并发枚举**缓存雪崩**：锁内只读写缓存，`_enumerate_uncached` 在锁外 → N 线程起 N 个子进程 | 2号P2-11（1 人） | `accel.py:112-118` | 首屏并发请求 | 8 线程实测 8 次调用，多进程开销 |
| FIX-23 | 保存成功但响应缺 `status` 时，`S.status` 为 null → 取 `.resolved.label` 抛错 → 弹"保存失败" | 2号P2-12（1 人） | `accel.js:195,201,203-205` | 后端响应体裁剪/异常 | 成功被报成失败，用户重复操作 |
| FIX-24 | `multi_gpu` 上报**只看设置不看真实能力**（设备数/后端） | 3号P2-11（1 人） | `accel.py:231`；`accel.js:118-119` | 1 张卡 + API 直接写 `multi_gpu=true` | 状态显示多卡开启，实际单卡 |
| FIX-25 | 保存**不校验设备**；多卡只查**一张卡**显存 | 3号P2-13（1 人） | `accel.py:152,205-208` | 保存越界设备 / 第二张卡显存不足 | 保存成功但运行期回退；多卡中途 OOM |
| FIX-26 | `nvidia-smi` 子进程无 `CREATE_NO_WINDOW` | 4号P2-3（1 人） | `accel.py:41-58`；`spec:67 console=False` | 窗口化 exe + 有驱动 | 每次枚举闪黑框 |
| FIX-27 | 软件预览在 **`STATE_LOCK` 内**执行逐面 Python 循环 | 4号P2-4（1 人，**耗时复核不成立**） | `server.py:451-464`；`render_backend.py:80-89` | WebGL 不可用 | 其他需锁接口被阻塞数秒（本轮 2–4 s/次，前端串行约 2 次） |
| FIX-28 | `TEMP_DIR` 每次启动新建且**从不清理** | 4号P2-5（1 人） | `server.py:51,461`（全文无 `rmtree`） | 每启动一次 | 已积 85 个目录；预览 PNG 按代际累积 |
| FIX-29 | matplotlib 静态收集 309 条目 / 7.1 MB，只服务可选 GIF 导出 | 4号P2-6（1 人） | `design.py:2702`；`spec` 无 excludes | 打包 | 体积/解包/冷启动净负担 |
| FIX-30 | hiddenimports 含**未安装**的 httptools | 4号P2-7（1 人） | `spec:18` | 构建 | 告警噪声、清单失真（运行期回退 h11 无碍） |
| FIX-31 | spec 用**相对路径**，且未显式列 `accel`/`render_backend` | 4号P2-8（1 人） | `spec:40,43,4-5` | 换 cwd 构建 / 未来改动态导入 | 构建失败或运行期 ImportError（隐蔽） |
| FIX-32 | `render_backend` 失败路径**无兜底**（PIL 缺失/网格异常 → 500） | 4号P2-9（1 人） | `render_backend.py:25,31,33`；`server.py:1162` | 网格异常 / Pillow 被瘦身 | 前端只显示"预览生成失败"，无原因 |

### 被合并掉的重复项（原编号 → 归并目标）

| 合并到 | 原编号 |
|---|---|
| FIX-01 | 1号P0-1 ≡ 2号P1-4 ≡ 3号P1-6 ≡ 4号P1-2 |
| FIX-02 | 1号P1-4 ≡ 2号P0-1 |
| FIX-05 | 1号P0-2（1 号把"无等价断言/丢结果/缺字段"合并，本轮不再拆） |
| FIX-06 | 1号P1-5 |
| FIX-07 | 1号P1-6 ≡ 2号P1-2 ≡ 3号P1-3 ≡ 3号P1-4 |
| FIX-08 | 1号P1-7 ≡ 3号P2-14 |
| FIX-13 | 1号P2-10 + 1号P2-12 + 1号P2-13 + 2号P2-13 + 3号P1-7 |
| FIX-14 | 1号P2-8 ≡ 3号P2-10 |
| FIX-15 | 1号P2-9 + 2号P2-10 + 4号C4（同一处 `save_settings`/`matmul:268`） |
| FIX-19 | 2号P2-7 ≡ 3号P2-12 |
| FIX-20 | 2号P2-8 + 3号P2-8 + 3号P2-9（同一函数 `_run_nvidia_smi`） |

---

## 2. 逐条修法 + 验收标准

### 通用测试脚手架（本机可执行，无需 GPU）

```python
# tests/test_accel.py 新增 fixture
@pytest.fixture()
def fake_smi(monkeypatch):
    """注入伪造的设备列表，取代真实 nvidia-smi。"""
    def _fake():
        return ([{"index": 0, "name": "Fake A", "memory_total_mb": 24576,
                  "memory_free_mb": 24000, "compute_cap": "8.6", "uuid": "GPU-aaa"},
                 {"index": 2, "name": "Fake B", "memory_total_mb": 8192,
                  "memory_free_mb": 8000, "compute_cap": "7.5", "uuid": "GPU-bbb"}], None)
    monkeypatch.setattr(accel, "_run_nvidia_smi", _fake)
    monkeypatch.setitem(accel._CACHE, "at", 0.0)
    monkeypatch.setitem(accel._CACHE, "info", None)
```

```python
# 伪造 CuPy（不安装、不下载）：把探测收敛到唯一入口后可 patch
class FakeCupy:
    class cuda:
        class Device:
            def __init__(self, i): self.i = i
            def __enter__(self): return self
            def __exit__(self, *a): return False
    @staticmethod
    def asarray(x): return x
    @staticmethod
    def asnumpy(x): return x
```

> 前置改动：把 `importlib.util.find_spec(NAME)` 收敛成一个可 patch 的函数
> `_has_module(name) -> bool` 与 `_probe_runtime() -> dict`，所有探测只走这一处（见 FIX-06）。

---

### FIX-01 · CUDA 未接入设计主链路（P0）

- 修法（取决于决策 a）：
  - **若选 benchmark-only（推荐）**：不改业务计算。`resolve()` 增加 `"compute_scope": "benchmark-only"`；`accel.js` 徽标文案与 `notes.cuda` 改为"CUDA 自检（不参与设计计算）"；`accel.js:224-228` 删除未使用的 `computeMode` 导出（或接入 `app.js` 用于展示，二选一，不可保留死代码）。
  - **若选真接入**：在 `design.py` 中只接**大矩阵热点**（当前无）：需先插入埋点测量各段耗时，确认存在 `>=512×512` 的 matmul 才接；调用统一走 `accel.mm(a,b)`，并在接口层保证返回 `np.ndarray`、dtype/np 对齐。
- 验收（本机，选 benchmark-only 时）：
  - 静态断言：`inspect.getsource(server)` / `Path("design.py").read_text()` 中不出现 `accel.matmul`（说明未伪装接入）；
  - `grep -c "computeMode" webui/js/*.js == 1`（仅定义处）→ 修复后应为 `0` 或"定义+调用 ≥2"；
  - API：`GET /api/accel/status` 的 `resolved.compute_scope == "benchmark-only"`；`/api/bootstrap` 同步字段存在；
  - JS 静态断言：`accel.js` 中出现"仅自检"字样。
- 真卡待验证：无（此方案不涉及 GPU 计算路径正确性）。

### FIX-02 · 静默降级与 NaN 透传（P0）

- 修法：
  1. `matmul` 内把 `except Exception: pass` 改为 `except Exception as exc: LAST_ERROR = f"CUDA 计算失败，已回退 CPU：{exc}"`，并通过返回/状态字段暴露（`matmul` 保持返回 ndarray 契约时，增加模块级 `last_error()` 或 `matmul(..., return_meta=True)`）；
  2. `status/resolve` 的 `compute` 语义改为"**实际可执行**"：`resolve` 不因 `find_spec` 成功就报 cuda，需在 `_probe_runtime()` 里做一次最小试算（`cupy.zeros(1)` 或 `torch.zeros(1, device=...)`，失败即降级）；
  3. 结果校验：`if not np.all(np.isfinite(result)): raise`（或降级 + 记录原因），禁止 NaN 原样返回。
- 验收（本机）：
  - 注入 `FakeCupy.asarray` 返回 `np.full(..., np.nan)` → `matmul` 结果含非有限值时抛出/标记，且 `status()["resolved"]["compute"] == "cpu"`；
  - 注入 `FakeCupy` 使 `cupy.cuda.Device` 构造抛 `RuntimeError` → `matmul` 返回正确 NumPy 结果 **且** `accel.last_error()` 含"回退"；
  - 断言 `inspect.getsource(accel.matmul)` 不含 `except Exception:\n        pass`（即 `"pass"` 紧邻 except 的 AST 检查）。
- 真卡待验证：真实 OOM/驱动异常时的回退文案与恢复。

### FIX-03 · 打包版 CUDA 恒不可用（P1，需决策 b）

- 修法（推荐"接受不支持 + 诚实告知"）：
  - 新增 `_frozen()` 判定（`getattr(sys, "frozen", False)`）；frozen 时 `resolve` 原因固定为"打包版未内置 CUDA 运行时（需源码运行或自编译含 CuPy 的包）"，不再输出"未安装 CuPy"；
  - `status()` 增 `"packaging": {"frozen": bool, "cuda_supported": bool}`；
  - `accel.js` 在 frozen 时禁用 CUDA 按钮并加标注（复用 `status.packaging`）。
  - 若决策选"改探测方式"：运行时 `importlib.import_module("cupy")` + 环境变量 `ROCKET_ACCEL_ALLOW_CUDA=1` 逃生门（默认关闭，frozen 下不自动探测用户 site-packages）。
- 验收（本机，无需 exe）：
  - `monkeypatch.setattr(sys, "frozen", True, raising=False)`；`monkeypatch.setattr(accel, "_has_module", lambda n: False)` → `resolve(...)["reasons"][0]` 含"打包版"，且不含"未安装 CuPy"；
  - `status()["packaging"]["cuda_supported"] is False`；
  - JS 静态断言：`accel.js` 存在 `packaging` / `frozen` 分支字符串。
- 不可验证：frozen 下 `find_spec` 的真实返回值需重打包 exe（本轮禁止）。

### FIX-04 · 无条件 float32（P1）

- 修法：`matmul(a,b, dtype=None)`：
  - 若入参 dtype 不一致或为 `float64/float32` 之外的整型/高精度 → 抛 `TypeError("accel.matmul 仅支持 float32/float64，收到 dtype=...")`，不做静默降型；
  - 显式允许 `np.float64` 时保留 `float64`（GPU 后端若只支持 f32，则按决策 a 明确"CUDA 路径仅 float32，float64 输入强制走 CPU"并记录原因）。
- 验收：`assert accel.matmul(np.eye(2,dtype=np.float64), np.eye(2,dtype=np.float64)).dtype == np.float64`；`pytest.raises(TypeError)` for `int64`；`2**24+1` 用例改为断言"拒收或精确"，不再静默丢 1。
- 真卡待验证：CuPy/torch 的 f64 支持（CuPy 支持 f64，torch CUDA 亦支持，但性能减半）。

### FIX-05 · 缺等价断言 / 丢弃多卡结果 / selftest 无精度字段（P1）

- 修法：
  1. `_cuda_matmul_ms` 多卡分支 `merged` 参与 `np.testing.assert_allclose(merged, a@b, rtol=1e-4, atol=1e-4)`，失败则抛；
  2. `selftest` 返回体增加 `"dtype": "float32"`、`"max_abs_diff": float`、`"allclose": bool`、`"rtol": 1e-4`；
  3. 单卡分支同样做一次等价校验（首次运行，不计入计时）。
- 验收（本机，mock）：`FakeCupy` 返回人为扰动结果 `a@b + 1e-3` → `selftest()["allclose"] is False` 且 `ok is False`；正常返回 → `allclose` 真；断言返回体包含四个新字段。
- 真卡待验证：f32 下 `2*size^3` 规模的 `max_abs_diff` 实际量级（需据实测调 rtol）。

### FIX-06 · `find_spec` 即宣称可用（P1）

- 修法：引入唯一探测入口：
  ```python
  def _probe_runtime() -> dict:   # 结果进 30 s 缓存
      # 1) find_spec 只做"是否存在"
      # 2) 存在则 import + 最小试算，任何异常 → available=False + reason
      ...
  ```
  `resolve` 只用 `runtimes["cupy"]`/`["torch_cuda"]`，不再各处重复 `find_spec`（`accel.py:101,269`）。
- 验收：`monkeypatch.setattr(accel, "_has_module", lambda n: True)` + 注入会抛错的 `sys.modules["cupy"]` → `resolve` 必须回退 CPU 且原因含"试算失败"；断言 `accel.matmul` 源码中不再出现 `find_spec`。
- 真卡待验证：真实 import 耗时（CuPy 首次 import 约 1–3 s，需确认不进热路径）。

### FIX-07 · index 混用（P1，4 人）

- 修法：
  1. smi 查询字段加 `uuid`（`--query-gpu=index,uuid,name,memory.total,memory.free,compute_cap`）；
  2. 设备身份统一用 `uuid` 持久化与匹配；`index` 只在**展示**时使用；
  3. 新增 `_cuda_ordinal(device, devices)`：优先 `uuid` → 若存在 `CUDA_VISIBLE_DEVICES` 则按其顺序映射；映射失败返回 `None` → 明确回退原因；
  4. `_select_device` 返回 **uuid**（或列表位置），`resolve` 中 `devices[pos]` 与显存判定必须用同一对象；
  5. 所有 `cupy.cuda.Device(...)` / `torch.cuda.*` 使用映射后的 ordinal，禁止直接用 `item["index"]`。
- 验收（本机，mock）：`fake_smi` 返回 `index=[0,2]`；`save_settings({"device":2})` → `resolve()["device"]==2`、`device_uuid=="GPU-bbb"`、显存取到 `8000 MB`（而非 `devices[2]` 越界回退）；`monkeypatch.setenv("CUDA_VISIBLE_DEVICES","2")` → ordinal 映射为 0 且原因字段记录映射；`device=20` → 明确"设备不存在"且不回退到错卡。
- 真卡待验证：CVD 子集、MIG 实例、`index` 非连续时的真实 ordinal 对应关系。

### FIX-08 · 多卡计时口径与 zip 截断（P1）

- 修法：
  1. 计时前完成 H2D 与预热；计时区间只包含 `@` 与 `synchronize`；
  2. `torch.cuda.synchronize()` → 逐设备 `torch.cuda.synchronize(i)`（或 `torch.cuda.synchronize()` 但需注释说明其为全局）；
  3. `zip(chunks, targets)` 前断言 `len(chunks)==len(targets)`，否则抛 `ValueError`；
  4. 按 `memory_total_mb` 或 `max(1, free)` 加权切分；
  5. 任一卡失败 → 捕获并降级到单卡，`engine` 标注 `torch:single:downgraded`。
- 验收（本机，mock）：注入假 torch（记录调用序列）→ 断言计时循环内不含 `.to(` / `.cpu()`；`zip` 长度不等时抛 `ValueError`；单卡抛错时 `engine` 含 `downgraded`、`ok is True`。
- 真卡待验证：真实加速比（且不得据此改文案，除非有实测）。

### FIX-09 / FIX-10 · 多卡分支不一致（P1）

- 修法：抽出 `_dispatch(engine, settings, devices)`：CuPy 与 torch 都读 `multi_gpu` 与用户 `device`；`multi_gpu` 且设备数 ≥2 → 多卡；否则单卡且必须是用户选中设备；`resolve` 与 selftest 共用同一 `_dispatch`，避免两套语义。
- 验收：`fake_smi` 2 卡 + `runtimes={"cupy":True}` + `multi_gpu=True` → selftest `engine` 含 `multi`；`multi_gpu=False` + `device=2` → `engine` 为单卡且 ordinal 由 FIX-07 映射。
- 真卡待验证：CuPy 多卡实现细节（CuPy 无 torch 式 `device_count` 分片，需按 ordinal 手动切分）。

### FIX-11 · 持久化 index（P1）

- 修法：设置模型从 `device:int` 迁移为 `device_uuid:str`（保留 `device` 作为兼容展示字段，读取时如遇旧 JSON 则按 index 一次性解析成 uuid 并回写）。`_normalize` 校验 uuid 形如 `GPU-`。
- 验收：保存后 JSON 含 `device_uuid`；用旧格式 JSON（只有 `device`）读取 → 自动补齐 uuid；uuid 不存在 → 回退并给原因。
- 真卡待验证：换槽/换卡后 uuid 稳定性。

### FIX-12 · UI 覆盖磁盘配置（P1）

- 修法：`open()` 中 `if (!S.status) { toast("无法读取加速状态，已禁止保存以避免覆盖配置","err"); 禁用保存按钮 }`；不再用默认值静默提交；`settings` 仅在 `status` 成功时初始化。
- 验收（静态 + 手动）：断言 `accel.js` 中 `open()` 内存在 `if (!S.status)` 分支且保存按钮被禁用；`fetch` 失败注入（改 `Api.get` 抛错）后点击保存 → 不发出 POST（可用 JS 单测或浏览器断点，本机可做，无 GPU 依赖）。
- 真卡待验证：无。

### FIX-13 · 测试无鉴别力（P1）

- 修法（本机全部可做）：
  1. 新增参数化的 `fake_smi`/`FakeCupy` 用例覆盖 FIX-02/03/04/05/06/07/08/09/10/14/19/20/21/22/24/25；
  2. 替换恒真断言：`assert resolved["compute"] in ("cpu","cuda")` 且 **cuda 时必须 `resolved["reasons"]==[]`**；
  3. 覆盖钳位：`selftest(size=0/-7/9000)` → 修后应**抛 ValueError**，断言不再静默；
  4. 计时防伪：`selftest(256)` 与 `selftest(512)` 的 `cpu_ms` 比值应显著（>3，理想 ≈8），写死常量的变异会被抓；
  5. 精度：`allclose`/`max_abs_diff`/`dtype` 字段断言；
  6. 解析：CSV 字段含逗号、缺列、`[N/A]`、老驱动（缺 `compute_cap`）四组用例。
- 验收：`pytest tests/test_accel.py -q` 全绿，且新增用例对 4 个已知变异（float16、chunk dim=1、计时写死、显存门槛 -1）至少抓 3 个（本地可执行变异：临时改副本，不改产品文件）。
- 真卡待验证：无。

### FIX-14 ~ FIX-32（P2）修法与验收（合并叙述，逐条要点）

| 编号 | 修法 | 本机验收 | 真卡待验证 |
|---|---|---|---|
| FIX-14 | `free is None` → 视为**未知**并回退，原因"显存信息不可用"；仅当 `free >= MIN` 才 cuda | mock 返回 `memory_free_mb=None` → `compute=="cpu"` 且原因含"显存" | 无 |
| FIX-15 | `save_settings` 写 `STORE.with_suffix(".tmp")` + `os.replace`；读失败区分"不存在/损坏"并给原因；`matmul` 用 `_cached_settings()`（带 TTL，不每次读盘） | 静态断言源码含 `os.replace`；损坏 JSON（写 `"{bad"`）→ `last_error()` 含"配置损坏"而非静默默认 | 无 |
| FIX-16 | `size` 越界抛 `ValueError`（`<64 or >2048`），不钳位；`selftest` 与 API 同步（API 返回 422） | `pytest.raises(ValueError)`；`POST /api/accel/selftest {"size":0}` → 400/422 | 无 |
| FIX-17 | bootstrap 不调用 `accel.status()`；改为 `/api/accel/status` 按需 + 启动后台预热线程写入缓存；smi `timeout` 降到 3 s | 断言 `bootstrap()` 源码不含 `accel.status()`；`GET /api/bootstrap` 响应中 accel 字段标注 `"deferred": True` 或改由前端二次拉取（需前端同步改） | 真实 smi 冷调用耗时分布 |
| FIX-18 | reasons 改为结构化 `[{"code","severity","message"}]`，`select_device` 提示降为 `info`；前端 toast 用 `severity=="error"` 的第一条，全部原因在 tooltip | mock 触发"设备越界 + 无运行时" → `reasons[0].code == "runtime_missing"`；JS 断言取 `severity` 而非 `[0]` | 无 |
| FIX-19 | `_as_bool(v)`：仅 `True/False/"true"/"false"/1/0/"1"/"0"` 合法，其余抛 `ValueError`；`device` 只接受整数（`"3.9"` 抛错） | `_normalize({"multi_gpu":"false"})["multi_gpu"] is False`；`_normalize({"device":"3.9"})` 抛 `ValueError` | 无 |
| FIX-20 | 用 `csv.reader` 解析；缺列时按"能解析多少算多少"并记录；`compute_cap` 拆成第二次查询（失败不影响主查询） | mock 返回 `<3 列` 行 + 含逗号名字 + 只返回 4 列的旧格式 → 设备仍被解析且 `errors` 记录降级；`compute_cap` 缺失 → `"未知"` 且设备不丢 | 老驱动（如 470 之前）实测字段支持 |
| FIX-21 | `enumerate_gpus` 暴露 `force` 给设置保存路径；设备变更（保存后）强制刷新；TTL 降到 10 s 可配置 | 保存后立即 `status()` → 新设备可见（`_CACHE` 被清） | 无 |
| FIX-22 | 单飞：`_CACHE_LOCK` 内用 `threading.Event`/`_INFLIGHT`，第二个线程等待第一个结果 | `fake_smi` 计数 + `threading.Barrier` 8 线程 → 断言计数 `== 1` | 无 |
| FIX-23 | `const status = response.status || await refresh();` 再判断；`renderBadge()` 前判空 | JS 静态断言：保存分支不直接取 `S.status.resolved` 而不判空 | 无 |
| FIX-24 | `multi_gpu = requested and 实际多卡分支命中`（由 `_dispatch` 返回）；单卡/单后端 → false 并给原因 | mock 2 卡 + cupy（单卡语义）→ `resolved.multi_gpu is False` | 无 |
| FIX-25 | `save_settings` 校验 `device_uuid` 属于当前枚举；多卡时逐卡校验显存（任一 `< MIN` → 回退并给出卡号） | mock 第二卡 `free=256` → 保存返回 warning 且 `resolve` 回退 | 无 |
| FIX-26 | `subprocess.run(..., creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0, startupinfo=...)` | 静态断言源码含 `CREATE_NO_WINDOW` 且被 `os.name` 保护；本机可调用（无 smi 时也应不报错） | 窗口化 exe 无黑框（需重打包） |
| FIX-27 | `preview_path` 锁内只查/占位，渲染在锁外 + per-key `threading.Lock`；`render_backend` 加面数阈值（>3 万先降采样或降 size） | 并发测试：线程 A 调 preview（mock 渲染 sleep 1 s），线程 B 读 `/api/state` → B 不被阻塞（断言耗时 < 0.5 s） | 真实 WebView2 软件渲染端到端（本机已涉外，可做但需浏览器） |
| FIX-28 | 启动时清理同前缀且 `mtime > 24 h` 的目录；`atexit` 时 `rmtree(TEMP_DIR)`；预览只保留最新代 | 单测：在 tmp 建 3 个 `rocket_web_*`（2 个老、1 个新）→ 调用清理函数后老目录消失、新目录保留 | 无 |
| FIX-29 | 若决策保留：不改；若要瘦身：spec `excludes=['matplotlib']` 并把 `export_animation` 的入口在桌面端隐藏。**本轮不改** | 静态断言 spec 文本（本轮不打包） | 需重打包 + GIF 入口回归（本轮禁止） |
| FIX-30 | 删除 `spec:18` 该行 | 静态断言 `"httptools_impl" not in spec_text` | 无 |
| FIX-31 | `ROOT = Path(SPECPATH)`/`Path(__file__)`（PyInstaller spec 可用 `SPECPATH`），`datas=[(str(ROOT/"webui"),"webui")]`；`hiddenimports += ['accel','render_backend']` | 静态断言 spec 文本含 `SPECPATH`/绝对化与两个模块名 | 无 |
| FIX-32 | `mesh_preview` 捕获 `ImportError/ValueError` → `HTTPException(503, detail={"reason":...})`；前端显示原因 | `TestClient` + monkeypatch `render_backend.render_mesh_png` 抛 `ValueError("网格为空")` → 断言 503 且 `detail` 可读 | 无 |

---

## 3. 两个方向性决策（需用户拍板）

### (a) CUDA 真接进设计计算 vs 降级为 benchmark-only

**建议：明确降级为 benchmark-only（自检专用，诚实标注）。**

理由（已用代码核对，非猜测）：
1. **当前没有可加速的热点**：`design.py` 全文件只有 1 处 `lstsq`（3 元方程，`design.py:547`）和 3 处 `Nx3 @ 3` 投影（`design.py:2171-2183`）；`components.py` 零矩阵运算。GPU 在 `n < 10^4` 的算子上是负收益（H2D + kernel launch 固定开销 ~10–100 µs，CPU 侧 3×3 是纳秒级）。
2. **精度方向相反**：设计链是 float64 语义（`np.asarray(..., dtype=float)`），`matmul` 强制 float32 会引入 8.98e-8 相对误差；推力/壁厚这类量的下游敏感受影响。
3. **接进去要改业务契约**：`accel.matmul` 返回 ndarray 无 meta、无 dtype 保证，接入后每个热点都要处理"是否 GPU / 精度 / 回退"三态，回归面远大于收益。
4. 若用户坚持真接：必须先做（i）埋点基线（各段耗时占比）、（ii）CPU↔GPU 等价断言、（iii）端到端 A/B——三项都缺一不可，且应作为独立特性立项，不并入本轮修复。

### (b) 打包版 `find_spec` 恒 None

**建议：接受"打包版不支持 CUDA"，同时把探测与文案改诚实；保留一个默认关闭的环境变量逃生门。**

理由：
1. 把 CuPy/CUDA 运行库打进包是数百 MB 级，与 82.8 MB 产物和"磁盘紧张"目标直接冲突；
2. 当前"装了也用不上 + 还提示未安装 CuPy"是**错误归因**，比"不支持"更伤信任；
3. 逃生门（`ROCKET_ACCEL_ALLOW_CUDA=1` + 运行时 `import`）成本最低，未来若用户自备 CUDA 环境可验证，但默认不进主路径（避免拉长首屏）。
4. 不推荐：在包内塞 CuPy、或通过 subprocess 调用户 python——两者都引入新的部署脆弱点。

---

## 4. 修复批次（按依赖，每批独立可验证/可回滚）

| 批次 | 目标 | 包含 | 最小改动集 | 验证 | 回滚 |
|---|---|---|---|---|---|
| **B1 诚实告知** | 让用户不再被谎报 | FIX-01(文案)、FIX-02、FIX-03(文案/字段)、FIX-06、FIX-18、FIX-23、FIX-24 | `accel.py`: 新增 `_probe_runtime()`/`last_error()`/`compute_scope`/结构化 reasons/`_has_module`；`accel.js`: 徽标文案 + 判空 + reasons 取 severity；`server.py`: selftest 字段透传 | `pytest tests/test_accel.py` + 新增 mock 用例；JS 静态断言 | 纯字符串/新增字段，回滚只需 revert 单文件 |
| **B2 设备身份与枚举** | 修根因：别选错卡、别丢卡 | FIX-07、FIX-11、FIX-14、FIX-19、FIX-20、FIX-21、FIX-22、FIX-25、FIX-15、FIX-16、FIX-17、FIX-26 | `accel.py`: smi 查询加 `uuid`、`csv.reader`、`_cuda_ordinal`、`_select_device` 返回身份、单飞缓存、原子写、严格类型转换、size 抛错；`accel.js`: device 选项改用 uuid；`server.py`: bootstrap 去掉同步 `accel.status()` | 全套 mock 用例 + 并发单飞测试 + 静态断言（`os.replace`/`CREATE_NO_WINDOW`） | 回滚 B2 单独 revert；读取端同时兼容旧 JSON（`device` 字段） |
| **B3 计算正确性** | 只在"真接"决策下才扩大；benchmark-only 下缩为正确性护栏 | FIX-04、FIX-05、FIX-08、FIX-09、FIX-10 | `accel.py`: dtype 显式校验、`_dispatch` 统一、多卡计时口径、`allclose` 字段 | mock FakeCupy/torch 序列断言；`selftest` 返回字段断言 | 仅 `accel.py` 函数体内，可整文件 revert |
| **B4 体验与打包** | 外围成本 | FIX-13、FIX-27、FIX-28、FIX-29、FIX-30、FIX-31、FIX-32 | `tests/test_accel.py`（用例重写）、`server.py`（锁外渲染 + TEMP 清理）、`spec`（删 httptools、绝对路径、hiddenimports）、`server.py:1157-1163`（503 兜底） | 全量 `pytest tests/test_accel.py`；并发不阻塞测试；静态 spec 断言 | spec 改动须下次打包才生效，源码回滚无副作用 |

依赖关系：B1 不改计算语义 → B3 的"回退原因"依赖 B1 的结构化 reasons → B2 的身份模型是 B3 多卡实现的前提 → B4 独立。

---

## 5. 不可验证清单（本机无卡，只能 mock/静态）

| 条目 | 原因 | 替代验证 |
|---|---|---|
| FIX-03 frozen 实际返回 `None` | 需重打包并运行 exe（本轮禁止） | 读 PyInstaller loader 源码 + 单测模拟 `sys.frozen` |
| FIX-04/05/08/09/10 的 GPU 分支 | 无 CUDA runtime，严禁装 CuPy/torch | FakeCupy/FakeTorch 注入，断言调用序列与字段 |
| FIX-07 真实 ordinal（CVD/MIG/非连续 index） | 无卡 | mock 设备列表 + `CUDA_VISIBLE_DEVICES` env |
| FIX-17 smi 冷调用时长 | 无 nvidia-smi | 仅在真实机器上可测；本轮只做"不阻塞 bootstrap"的静态/结构断言 |
| FIX-26 黑框 | 无卡 + 窗口化 exe | 源码静态断言 flag |
| FIX-27 真实 12 s | 4 号实测与本轮复测（2–4 s）不一致 | 本轮结论采用自测值；锁结构用并发单测验证 |
| FIX-29 体积/GIF 回归 | 需重打包 | 本轮不改，仅记录 |
| 1 号变异实验 6/8 漏网 | 未重跑变异测试 | 沿用报告；FIX-13 的计时比值用例可替代部分验证 |

---

## 6. 交付判定（本轮）

- 产品代码：**零改动**（本轮只新增本文件）。
- 测试：`tests/test_accel.py` 12 项全绿（46.43 s），说明修复前所有上述缺陷均无测试保护。
- 下一步：先拍板决策 (a)(b)，再执行 B1（最低风险、可直接验证）。

# CUDA 四路审查 · 去重合并修复清单（交给修复阶段）

> 合并来源：`re_build/review_1_numeric.md`（1 号）、`re_build/review_2_fallback.md`（2 号）、`re_build/review_3_multigpu.md`（3 号，18 项）、`re_build/review_4_packaging.md`（4 号，9 项）。
> 代码基线：`rocket_engine/accel.py`、`server.py` 2026-11-01 20:21 批次之后；行号已按当前代码逐条重校。
> 取重规则：同一根因多人命中取最高严重度；产品承诺失真/默认路径不可用 → P0；功能正确性 → P1；健壮性/体验/体积 → P2。
> 本文件只做合并，**未修改任何产品代码**。旧文件 `re_build/cuda_fix_plan.md` 的行号已过期，以本清单为准。

## 0. 本轮验证基线（可直接复跑）

| 项目 | 命令 | 结果 |
|---|---|---|
| 加速测试 | `.\.venv\Scripts\python.exe -m pytest tests\test_accel.py -q`（cwd=`rocket_engine`） | **8 failed, 4 passed, 24.63 s** |
| 默认 CPU 解析 | `accel.resolve({"backend":"cpu"}, {...})` | `UnboundLocalError: multi_effective` |
| float32 精度 | `2**24+1` 经 `np.float32` | `16777216.0`（丢 1） |
| 严格类型 | `accel._as_device("3.9", 0)` / `_as_bool("false", True, ...)` | 抛 `ValueError` / 返回 `False`（已修复） |

> 结论：20:21 修复批次修掉了 18 条旧问题，但引入 2 条新回归（C01/C08），且测试未同步（C09）。**当前默认 CPU 配置下加速面板/自检/矩阵乘法均 500，必须先止血。**

## 1. P0（2 条，阻断交付）

| 编号 | 严重度 | 文件:行号 | 缺陷 | 修法 | 验收标准 |
|---|---|---|---|---|---|
| C01 | P0 | `accel.py:646, 692` | `multi_effective` 只在 `requested=="cuda"` 分支内赋值，cpu/opengl 路径返回时未定义 → `/api/accel/status`、`/api/accel/selftest`、`matmul` 全部 500（新回归；1 号 N1-01、2 号 N2-01、3 号回归） | 把 `multi_effective = False` 上移到 `compute/render` 初始化处，cuda 分支只置 True；补 cpu/opengl 回归用例 | `pytest tests/test_accel.py -q` 全绿；默认配置 `GET /api/accel/status?gl=0`、`POST /api/accel/selftest` 均 200；`resolve(cpu).multi_gpu == False` |
| C02 | P0 | `accel.js:164-169, 224-228`；`accel.py:697, 741, 905` | CUDA 实为 benchmark-only（`wired:false`），但面板仍写“CUDA 并行计算”，`computeMode()` 定义后 0 调用；打包版/缺运行时也照常允许选择并勾多卡（1 号 P0-1、2 号 P1-4、3 号 P1-6、4 号 P1-1/P1-2） | 二选一：①推荐 benchmark-only——文案改“CUDA 自检（不参与设计计算）”，删除 `computeMode` 或真实接入；按 `packaging.cuda_supported`/`runtimes` 禁用 CUDA 与多卡按钮并显示原因；②真接入则先埋点确认 ≥512×512 业务 matmul 存在，再统一走 `accel.matmul` | JS 文案含“仅自检/不参与设计计算”，并注明“仅 512×512 自检，不代表设计计算”；`grep -c computeMode` 为 0 或存在真实调用；`cuda_supported=false` 时 CUDA/多卡控件 disabled；`/api/accel/status` 的 `wired=false`、`compute_scope="benchmark-only"` 与 UI 一致 |

## 2. P1（7 条，功能正确性）

| 编号 | 严重度 | 文件:行号 | 缺陷 | 修法 | 验收标准 |
|---|---|---|---|---|---|
| C03 | P1 | `accel.py:769-770, 787` | `matmul` 无条件 `float32`，float64/int64 静默降精度（1 号 P1-3） | 按 `np.result_type(a,b)` 推断计算 dtype；仅显式要求/显存不足时降精度；返回保持 dtype 或经 meta 告知实际 dtype | `matmul(float64,float64)` 返回 float64 且 `allclose(1e-12)`；int64 不静默降精度（或明确 `TypeError`）；3 种 dtype 单测 |
| C04 | P1 | `accel.py:758-760, 842-843, 924-931, 751-755` | 无 CPU↔GPU 等价断言；多卡 `merged` 算完 `_ = merged` 丢弃；selftest 不返回 `allclose/max_abs_diff/dtype`；CuPy 不校验 `get_device_id()==ordinal`（1 号 P0-2、3 号 N3-07） | selftest 增加参考结果比对并返回 `max_abs_diff/allclose/dtype/shape_ok`；多卡校验 `merged.shape==a.shape` 并参与比对；CuPy 内断言设备号；不通过 → `ok=false` + 原因 | 篡改 GPU 结果时 selftest `ok=false`；正常路径 `allclose=true` 且有 `max_abs_diff`；mock 设备号不一致时抛错；shape 不匹配必失败 |
| C05 | P1 | `accel.py:828-846, 852-857` | 多卡计时把 H2D/D2H/`cat` 计入区间，单卡放在区间外；`torch.cuda.synchronize()` 无参只同步 cuda:0；`zip(chunks,targets)` 静默截断；等分不按显存加权；无单卡失败降级（1 号 P1-7、3 号 N3-05/06/15） | 计时只包 kernel：预拷贝到各卡、逐卡 `synchronize(device)`；`len(chunks)==len(targets)` 否则抛错；按显存加权切分（或明确等分并标注）；单卡失败降级为单卡并记录；分别上报 `h2d_ms/d2h_ms/kernel_ms` | mock torch 断言计时区间内无 `.to(`/`.cpu()`；`zip` 长度不等抛 `RuntimeError`；device≠0 时单卡计时含对应设备同步；返回体含分项耗时 |
| C06 | P1 | `accel.py:828-832` | 多卡分支忽略用户选中 device，固定用全部卡（3 号 N3-03） | 多卡目标 = 用户选中卡优先（单卡失败降级）+ 其余卡；或明确“多卡=全部可见卡”并在 UI 展示所选集合 | 选 device=1 且多卡时，mock 断言首批目标从 ordinal 1 开始；返回体列出实际参与卡 |
| C07 | P1 | `accel.js:44-52, 94-103, 188-206` | 状态接口失败 → `S.status=null` → 面板用默认 `{cpu,0,false}` → 保存即覆盖磁盘 CUDA 配置（2 号 P1-3） | 加载失败时禁用保存并提示“状态不可用”；或保存前 GET 校验；后端改为只更新显式字段（PATCH 语义） | mock `Api.get` 抛错 → 保存按钮 disabled；恢复后保存不丢 `backend/device_uuid`；接口级用例覆盖 |
| C08 | P1 | `accel.js:41, 131-133, 199, 216`；`accel.py:694-696` | `reasons` 已变为 `{code,severity,message}` 对象数组，JS 仍 `join()`/取 `[0]` → 回退原因显示 `[object Object]`（新回归） | 统一改用 `reason_texts` 或 `reasons.map(r=>r.message)`；需要分级时用 `severity` | mock `gpu_missing` 回退时 DOM/toast 为可读中文；`grep -n "reasons.join\|reasons\[0\]" webui/js` 为 0 |
| C09 | P1 | `tests/test_accel.py:44-59, 92-109, 156-159` | 8 条红灯；断言仍按旧契约（`device=-3` 钳位、无 `device_uuid`、bootstrap 有 `resolved`）；矩阵用 `arange/eye` 无鉴别力（1 号 P2-10/12/13、2 号 P2-13、3 号 N3-16） | 按新契约更新 3 条旧断言；改用随机矩阵+固定 seed，断言 dtype/`max_abs_diff`/非对称；补 cpu/opengl resolve、reasons 契约、多卡 mock 用例 | `pytest tests/test_accel.py -q` 12+ passed；把 C01/C03 改坏后至少 1 条用例失败（变异可复现） |

## 3. P2（17 条，健壮性/体验/体积）

| 编号 | 严重度 | 文件:行号 | 缺陷 | 修法 | 验收标准 |
|---|---|---|---|---|---|
| C10 | P2 | `accel.js:195-205` | 保存成功但响应缺 `status` 时读 `S.status.resolved.label` 抛错 → 误报“保存失败”（2 号 P2-12） | 保存后强制 `await refresh()`；`status` 缺失只提示“已保存”；对 null 防御 | mock 响应仅 `{ok:true}` → toast“已保存”，无异常 |
| C11 | P2 | `server.py:451-464` | 软件预览在 `STATE_LOCK` 内逐面渲染，阻塞其它接口（4 号 P2-4；耗时按复核 2–4 s/次） | 锁内只查缓存；未命中释放锁渲染，完成后二次加锁写缓存（单航班防重复） | mock 渲染 sleep 2 s 时，并发状态接口不被拖慢；缓存命中不加锁 |
| C12 | P2 | `server.py:51` | `TEMP_DIR` 每次启动新建且从不清理（4 号 P2-5，已积 85–88 个） | 启动清理 7 天前 `rocket_web_*`；`atexit` 删本进程目录；记录清理数量 | 连续启动 2 次目录数不增长；旧目录按阈值删除；单测 mock `TEMP_DIR` |
| C13 | P2 | `RocketEngine_v19.spec:39-51`（`excludes=[]`） | matplotlib 被静态收集（约 7.1 MB 压缩），仅 Tk 3D/GIF 可选路径需要（4 号 P2-6） | 在 spec 增加 `excludes=['matplotlib','mpl_toolkits']`，改为运行时可选导入提示 | 构建清单不含 matplotlib；GIF/3D 缺失时给出安装提示而非崩溃（不重打包验证，仅静态检查 spec） |
| C14 | P2 | `RocketEngine_v19.spec:18` | hiddenimports 含未安装的 `uvicorn.protocols.http.httptools_impl`（4 号 P2-7） | 删除该条，或在构建环境安装 httptools 后保留；二者择一并注释 | spec 不再引用未安装模块；构建告警消失（静态检查） |
| C15 | P2 | `RocketEngine_v19.spec:4-5, 40, 43` | `Analysis(['launch.py'])` 与 `datas=[('webui','webui')]` 用相对路径，且未显式列 `accel`/`render_backend`（4 号 P2-8） | 用 `Path(SPECPATH)` 拼绝对路径；hiddenimports 显式加入 `accel`、`render_backend` | 从任意 cwd 构建均通过；静态断言 spec 含两模块 |
| C16 | P2 | `server.py:1162-1168`；`render_backend.py:30-33` | 预览异常直接 500，无原因（4 号 P2-9） | 捕获 `ValueError`→422 中文原因；`ImportError`（Pillow）→501 安装提示；返回 JSON 错误体 | 空网格→422 含“网格”；mock 缺 Pillow→501 含安装提示 |
| C17 | P2 | `accel.py:48, 621-630` | 显存阈值固定 512 MB，不看 `memory_total`、与矩阵规模无关（3 号 N3-12） | 阈值改为 `max(MIN_FREE_MEMORY_MB, 估算需求×安全系数)`；估算按 `size²×4×3` 字节；仍保底 512 MB | 512 矩阵与 2048 矩阵的放行阈值不同；显存不足时 reasons 含所需/可用数值 |
| C18 | P2 | `accel.js:54-64, 102` | 设备下拉按 `item.index === selected` 选中；持久化 UUID 指向的卡 index 变化时无正确选中项（3 号 N3-13） | 以 `resolved.device`（后端已按 UUID 解析）初始化；无匹配项时追加“GPU N（当前不可见）”并提示 | mock 列表 index=[0,2] 且 uuid 指向 2 → 下拉选中 2；无匹配时给出提示 |
| C19 | P2 | `accel.js:103, 118`；`accel.py:692-693` | 多卡勾选框只反映请求值，不展示 `multi_gpu` 实际生效值；回退 CPU 时仍勾选（3 号 N3-14） | 勾选框用 `multi_gpu_requested`，旁边显示“实际：已生效/单卡（原因）”；回退时置灰 | mock 单卡 + 勾多卡 → 勾选保留但显示“实际单卡”及原因 |
| C20 | P2 | `accel.py:790-800` | CPU 基准无 warmup，首次含 BLAS 初始化，speedup 偏高（1 号 N1-09） | CPU 侧先跑 1 次不计时 warmup，再取 3 次中位数 | 单测 patch `perf_counter` 断言调用次数为 4（1+3）；`runs` 仍报 3 |
| C21 | P2 | `server.py:1026-1029` | selftest 非 `ValueError` 异常统一 500，回退原因丢失（2 号 N2-06） | 已知 `RuntimeError` 返回 200 + `ok:false` + `note` + `last_error/breaker`；仅未知异常 500 | mock GPU 抛 `RuntimeError("OOM")` → 200、`ok=false`、note 含 OOM |
| C22 | P2 | `accel.py:413-443, 703-710` | 配置损坏/读失败静默回默认，只在 `errors` 小字提示（2 号 N2-10） | `status` 增加顶层 `config_error`；徽标 is-warn + 面板显著提示；损坏文件备份 `.bak` | 写非法 JSON → `config_error` 非空且徽标告警；修复后提示消失 |
| C23 | P2 | `accel.py:712-722` | `status()` 的 UUID 迁移直接 `_atomic_write`，绕过保存路径，不更新 `_SETTINGS_CACHE`（2 号 N2-11） | 迁移复用 `save_settings` 写路径（或写后显式失效缓存）；失败降级为内存迁移并记 reason | 迁移后 `load_settings_cached()` 与磁盘一致；mock 写失败不抛 500 |
| C24 | P2 | `accel.py:310-321` | 枚举缓存直接返回同一可变 dict/list，调用方修改会污染缓存（3 号 N3-11 剩余项） | 返回 `copy.deepcopy` 或不可变结构（`MappingProxyType`+tuple） | 修改返回值后再次 `enumerate_gpus()` 不受影响（单测） |
| C25 | P2 | `accel.py:194-195` | `subprocess.run(..., text=True)` 未指定编码/错误策略，非 UTF-8 locale 下 nvidia-smi 输出含非 ASCII 时 `UnicodeDecodeError` 被通用 except 吞成“调用失败”（3 号 N3-18 剩余项） | 补 `encoding="utf-8", errors="replace"`（与 `CREATE_NO_WINDOW` 同处） | mock stdout 含非法 UTF-8 字节仍返回设备列表；静态断言源码含 `errors="replace"` |
| C26 | P2 | `accel.py:771`（`matmul` 每次 `resolve(load_settings_cached())`）、`accel.py:806`（`_cuda_matmul_ms` 内 `enumerate_gpus()`） | 若未来把 `matmul` 接入设计热路径，每次矩阵乘都会走设置读取（`os.stat`+锁）与枚举缓存查询；当前 benchmark-only 下无业务调用，故仅为接入前约束（4 号 C4） | 保持 benchmark-only 则不改；若决策真接入，`matmul` 改用带 TTL 的设置/枚举快照（进程内缓存，不在热路径 `stat`） | 接入时单测断言连续 100 次 `matmul` 仅读取设置 1 次（mock `os.stat`/`load_settings` 计数）；当前阶段静态检查 `design.py` 无 `accel.matmul` 调用即可 |

## 4. 去重归并表（原报告 → 本清单）

| 本清单 | 原始编号 |
|---|---|
| C01 | 1 号 N1-01 ≡ 2 号 N2-01（20:21 批次新回归） |
| C02 | 1 号 N1-02 ≡ 2 号 N2-05 ≡ 4 号 P1-1/P1-2 ≡ 3 号 N3-04（UI 部分）（+N1-08 文案部分） |
| C03 | 1 号 N1-03 |
| C04 | 1 号 N1-04 ≡ 3 号 N3-07（+N1-06/N1-07） |
| C05 | 1 号 N1-05 ≡ 3 号 N3-05/N3-06/N3-15 |
| C06 | 3 号 N3-03 |
| C07 | 2 号 N2-02 |
| C08 | 2 号 N2-03（20:21 契约变更未同步前端，新回归） |
| C09 | 1 号 N1-10/N1-11 ≡ 2 号 N2-12 ≡ 3 号 N3-16 |
| C10 | 2 号 N2-04 |
| C11 | 4 号 P2-4 |
| C12 | 4 号 P2-5 ≡ 2 号 N2-09 |
| C13 | 4 号 P2-6 |
| C14 | 4 号 P2-7 |
| C15 | 4 号 P2-8 |
| C16 | 4 号 P2-9 ≡ 2 号 N2-07 |
| C17 | 3 号 N3-12 |
| C18 | 3 号 N3-13 |
| C19 | 3 号 N3-14 |
| C20 | 1 号 N1-09 |
| C21 | 2 号 N2-06 |
| C22 | 2 号 N2-10 |
| C23 | 2 号 N2-11 |
| C24 | 3 号 N3-11（缓存对象部分；TTL 已缩短为 10 s） |
| C25 | 3 号 N3-18（编码部分；窗口隐藏已修） |
| C26 | 4 号 C4（`matmul` 热路径重复读设置；仅接入前约束） |

## 5. 已修复回填（18 条，勿重复修）

| 原编号 | 现状 | 证据（当前代码） |
|---|---|---|
| FIX-02 / 2 号 P0-1 | ✅ | `last_error()`、`_trip_breaker`、`_ensure_finite`（`accel.py:72-92, 758-787`） |
| FIX-03 / 4 号 P1-1 | ✅ 后端 | `_has_module` frozen 返回 False + `frozen_no_cuda` 原因 + `ROCKET_ACCEL_ALLOW_CUDA`（`accel.py:114-121, 146-149, 611-613`）；UI 部分并入 C02 |
| FIX-06 / 1 号 P1-5 | ✅ | `_probe_runtime` 执行 `cupy.zeros(1)` 最小试算（`accel.py:124-163`） |
| FIX-07 / 1 号 P1-6、2 号 P1-2、3 号 N3-01/02 | ✅ | UUID 持久化 + `_cuda_ordinal` + `CUDA_VISIBLE_DEVICES` 映射（`accel.py:482-512, 551-564, 621-643`） |
| FIX-09 / 3 号 N3-04 | ✅ | CuPy + 多卡时明确返回 `multi_gpu_unavailable`（`accel.py:652-655`） |
| FIX-11 / 3 号 P1-5 | ✅ | 存 `device_uuid` 而非 index（`accel.py:504-512`） |
| FIX-14 / 1 号 P2-8、3 号 N3-10 | ✅ | 显存未知保守回退（`accel.py:623-626`） |
| FIX-15 / 1 号 P2-9、2 号 P2-10 | ✅ | `_atomic_write` + mtime 缓存（`accel.py:453-479`） |
| FIX-16 / 1 号 P2-11 | ✅ | `_validate_size` 越界抛 `ValueError`（`accel.py:864-873`） |
| FIX-17 / 2 号 P2-5 | ✅ | bootstrap 返回 `{"deferred": True}`（`server.py:941-942`） |
| FIX-18 / 2 号 P2-6 | ✅ | `device_note` 最后追加（`accel.py:670-671`） |
| FIX-19 / 2 号 P2-7、3 号 N3-17 | ✅ | `_as_bool` / `_as_device` 严格解析（`accel.py:344-382`） |
| FIX-20 / 2 号 P2-8/9、3 号 N3-09/N3-10 | ✅ | `csv.reader` + 三段降级查询 + 名称逗号合并（`accel.py:61-65, 175-270`） |
| FIX-21 / 3 号 N3-11 | ✅ 部分 | TTL 10 s + 保存/重置失效（`accel.py:283-308`）；可变对象问题见 C24 |
| FIX-22 / 2 号 P2-11 | ✅ | 单航班缓存（`accel.py:310-337`） |
| FIX-24 / 3 号 P2-11 | ✅ 部分 | 返回 `multi_gpu`（生效）与 `multi_gpu_requested`（请求）；展示见 C19 |
| FIX-25 / 3 号 N3-08/N3-13 | ✅ | `_validate_device` + 多卡逐卡显存检查（`accel.py:482-502, 657-663`） |
| FIX-26 / 4 号 P2-3、3 号 N3-18 | ✅ 部分 | `CREATE_NO_WINDOW`（`accel.py:191-192`）；编码部分见 C25 |

## 6. 修复阶段执行顺序与约束

| 批次 | 内容 | 目的 |
|---|---|---|
| B0 止血 | C01 → C08 → C09 | 先恢复 `/api/accel/status`、自检、matmul 与测试绿灯 |
| B1 数值契约 | C03 → C04 → C05 → C06 → C20 | 精度、等价断言、计时口径、多卡调度 |
| B2 回退/UI | C02 → C07 → C10 → C17 → C18 → C19 → C21 → C22 → C23 → C24 → C25 → C26 | 承诺一致、配置不丢、原因可读、枚举稳健 |
| B3 打包/资源 | C11 → C12 → C13 → C14 → C15 → C16 | 锁、临时目录、体积、spec 健壮性 |

约束（对修复阶段）：
1. 只改 `rocket_engine/` 源码与 `tests/`；不改接口契约中的 `wired:false` / `compute_scope:"benchmark-only"`（除非决策改为真接入）。
2. **不安装/不运行 CUDA、CuPy、torch**；GPU 路径用 monkeypatch/mock 验证。
3. **不在 3 GB 内存机器上重打包 exe**；C13/C14/C15 只做 spec 静态检查。
4. 真卡相关验收（多卡切分、CuPy 设备一致性、真实加速比）标记为“待有卡环境”，不阻塞本机批次。
5. 每批次结束跑一次 `pytest tests/test_accel.py -q`，B0 后必须 ≥12 passed 才继续。

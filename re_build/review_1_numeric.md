# 1 号审查报告 · 数值正确性与并行逻辑（重跑交付）

> 审查对象：`rocket_engine/accel.py`（`matmul` / `_cupy_matmul` / `_cuda_matmul_ms` / `selftest` / `resolve`）、`rocket_engine/tests/test_accel.py`、`webui/js/accel.js`（仅看与数值/口径相关处）
> 方式：只读审查 + 纯 CPU 验证 + mock 推断；**未安装/未运行 CUDA / CuPy / torch，未修改产品代码**
> 代码基线：`accel.py` / `server.py` 2026-11-01 20:21 批次之后
> 环境：Windows / Python 3.13 / 无 NVIDIA 卡、无 nvidia-smi、无 CuPy/torch
> 交付状态：首轮审查已于 19:22 完成但报告未落盘；本文件为重新推进后的落盘版本，行号已按当前代码重校。

## 一、结论速览

1. **当前 CPU 路径直接抛异常**：`resolve()` 在非 CUDA 请求下引用未赋值的 `multi_effective`，`matmul` / `selftest` / `/api/accel/status` 全部 500（见 N1-01，与 2 号 N2-01 同一缺陷）。
2. **CUDA 仍是 benchmark-only**，但前端面板文案仍写“CUDA 并行计算”，属承诺失真（N1-02）。
3. **精度契约不存在**：`matmul` 无条件 `float32`，float64/int64 静默降精度；selftest 不做 CPU↔GPU 等价断言，多卡结果算完即丢（N1-03、N1-04）。
4. **计时口径不对称**：多卡把 H2D/D2H 计入区间、`torch.cuda.synchronize()` 无参，加速比不可用于判断数值正确性（N1-05）。
5. 首轮点名的“仅凭 `find_spec` 宣称 CUDA”“设备 index 当 ordinal”“size 静默钳位”“bool 宽松强转”在当前代码中**已修复**，见第四节。

## 二、问题清单

### P0

#### N1-01 · CPU/OpenGL 路径 `multi_effective` 未赋值，数值链路整体不可用
- **位置**：`accel.py:646`（`multi_effective = False` 仅在 `requested == "cuda"` 分支内定义）、`accel.py:692`（返回值无条件引用）
- **证据**：[已验证] `resolve({"backend":"cpu"}, {"devices":[],"runtimes":{}})` → `UnboundLocalError: cannot access local variable 'multi_effective'`；`pytest tests/test_accel.py -q` → **8 failed, 4 passed（24.63 s）**，其中 `test_matmul_cpu_matches_numpy / test_selftest_reports_real_cpu_timing / test_api_accel_status_and_settings / test_api_selftest_cpu` 均因此失败。
- **后果**：默认 CPU 用户打开加速面板、点自检、任何 `matmul` 调用全部 500；数值正确性无从谈起。
- **修法**：把 `multi_effective = False` 提到函数开头（与 `compute`/`render` 同层），`cuda` 分支只做置 True；不要在分支内首次赋值。
- **验收标准**：`pytest tests/test_accel.py -q` 全部通过；`GET /api/accel/status?gl=0` 返回 200 且 `resolved.multi_gpu == false`；`accel.matmul(np.eye(4),np.eye(4))` 正常返回。

#### N1-02 · CUDA 未接入设计计算，前端仍承诺“并行计算”
- **位置**：`accel.js:168`（`cuda: "CUDA 并行计算 + WebGL 渲染…"`）、`accel.js:224-226`（`computeMode()` 定义后全仓无调用）、`accel.py:697,741,905`（后端已声明 `wired: false` / `compute_scope: "benchmark-only"`）
- **证据**：[已验证] `grep -rn "computeMode" webui/js` 仅定义与导出 2 处、调用 0 处；`grep -rn "matmul" design.py components.py` 无业务调用；后端 label 为 `CUDA:N · 仅自检`。
- **后果**：用户以为设计计算已被 CUDA 加速，实际只有自检基准；属于产品承诺与实际不符。
- **修法**：二选一并写死——
  1. **benchmark-only（推荐）**：`accel.js:168` 文案改为“CUDA 自检（不参与设计计算）”，删除 `computeMode` 或真正接入展示；面板增加“仅自检”徽标；
  2. 真接入：先埋点确认存在 ≥512×512 业务 matmul，再统一走 `accel.matmul`，否则不做。
- **验收标准**：JS 文案含“仅自检”；`grep -c computeMode` 为 0 或存在真实调用点 ≥1；`GET /api/accel/status` 的 `wired == false`、`compute_scope == "benchmark-only"` 与 UI 文案一致。

### P1

#### N1-03 · `matmul` 无条件降 float32，静默丢精度
- **位置**：`accel.py:769-770`（`np.asarray(..., dtype=np.float32)`）、`accel.py:787`（fallback 也用 float32 数组）
- **证据**：[已验证] `2**24+1` 经 float32 → `16777216.0`（丢 1）；float64 输入无任何提示被降级；selftest 固定用 float32，无法暴露。
- **后果**：调用方传 float64/int64 得到与 NumPy 默认语义不同的结果，且返回 dtype 恒为 float32。
- **修法**：按输入 dtype 推断计算 dtype（`np.result_type(a, b)`，GPU 侧 `cupy.result_type`），仅在用户显式要求 `float32` 或显存不足时降精度；返回值保留原 dtype（或在 `matmul` 签名中返回 meta 说明实际 dtype）。
- **验收标准**：`matmul(float64, float64)` 返回 float64 且 `allclose` 到 1e-12；`matmul(int64)` 不做浮点降精度或明确抛 `TypeError`；单测覆盖 3 种 dtype。

#### N1-04 · 无 CPU↔GPU 等价断言，多卡结果被丢弃
- **位置**：`accel.py:758-760`（只查有限值）、`accel.py:842-843`（`merged` 计算后 `_ = merged`）、`accel.py:924-931`（selftest 返回体无 `allclose/max_abs_diff/dtype`）
- **证据**：[已验证·静态] 全仓无 `allclose`/`max_abs_diff` 与 GPU 结果比对；多卡分支 `torch.cat` 后不校验、不返回。
- **后果**：切分维度写错、卡数不匹配、内核异常时都可能给出“加速比”而结果无人校验。
- **修法**：selftest 增加 `cpu_ref` 与 GPU 结果比对，返回 `max_abs_diff`、`allclose(rtol=1e-4, atol=1e-3)`、`dtype`；多卡分支校验 `merged.shape == a.shape` 并参与比对；不通过则 `ok=false` 且 `note` 写明偏差。
- **验收标准**：mock/fake 后端返回错误结果时 selftest `ok == false`；正常路径返回 `allclose == true` 且 `max_abs_diff` 有值；单测覆盖“篡改结果 → 必须失败”。

#### N1-05 · 多卡计时含 H2D/D2H，`synchronize()` 无参导致口径失真
- **位置**：`accel.py:828-846`（计时区间内 `chunk.to(...)`、`part.cpu()`、`torch.cat`）、`accel.py:841`（`torch.cuda.synchronize()` 无 device）、`accel.py:852-857`（单卡计时在区间外做拷贝）
- **证据**：[静态推断] 单卡把 `tensor.to(cuda)` 放在计时外，多卡把每次传输放在计时内；无参 `synchronize()` 只同步当前设备（默认 cuda:0），选择 device≠0 时单卡计时只测到 kernel launch。
- **后果**：多卡加速比被传输开销污染；device≠0 时出现虚假加速。
- **修法**：计时区间只包住 kernel（数据预拷贝到各卡、`torch.cuda.synchronize(device)` 逐卡同步）；`torch.chunk` 用 `zip` 前校验 `len(chunks) == len(targets)`，不等时抛错；记录 `h2d_ms/d2h_ms` 与 `kernel_ms` 分开上报。
- **验收标准**：mock torch 下断言计时区间内不出现 `.to(` / `.cpu()`；`cuda_ms` 与 `h2d_ms+d2h_ms` 分列；`zip` 长度不等时抛 `RuntimeError` 而非静默少算。

#### N1-06 · CuPy 路径无精度/设备一致性保证
- **位置**：`accel.py:751-755`（`cupy.asarray(float32)` → `asnumpy`）
- **证据**：[静态推断] 入参已被 float32 化，输出 dtype 固定 float32；未校验 `cupy.zeros(1)` 之外的实际算力设备与 `ordinal` 一致。
- **后果**：与 N1-03 叠加后，CuPy 路径的“等价”只在 float32 下成立且无断言。
- **修法**：随 N1-03 一并按 dtype 计算；在 `with cupy.cuda.Device(ordinal)` 内断言 `cupy.cuda.get_device_id() == ordinal` 并写入返回 meta。
- **验收标准**：mock CuPy 下 `get_device_id()` 与请求 ordinal 不一致时抛错；返回值 dtype 与输入一致。

### P2

#### N1-07 · `_ensure_finite` 只拦 NaN/Inf，不拦数量级偏差
- **位置**：`accel.py:758-760`
- **证据**：[已验证·静态] 仅 `np.isfinite`，无参考值比对。
- **后果**：结果全为有限但完全错误时照常返回。
- **修法**：并入 N1-04 的等价断言；`matmul` 至少校验 `shape`，可选抽样与 CPU 结果比对。
- **验收标准**：shape 不匹配必须抛错；抽样比对失败写入 `last_error`。

#### N1-08 · 加速比只代表 512×512 自检，不能代表业务负载
- **位置**：`accel.js:77`（固定 `size: 512`）、`accel.py:876-931`
- **证据**：[已验证·静态] 前端写死 512；selftest 无工作集/传输量维度。
- **后果**：用户以 512 的加速比推断大网格耗时，预期失真。
- **修法**：UI 文案明确“仅 512×512 自检，不代表设计计算”；如需更真实数据，提供 256/512/1024 三档下拉。
- **验收标准**：界面文案含“不代表设计计算”；选择不同 size 时请求体 size 随之变化。

#### N1-09 · CPU 基准无 warmup，加速比偏高
- **位置**：`accel.py:790-800`
- **证据**：[静态推断] 3 次全计时，首次含 BLAS 线程/内存池初始化；GPU 侧有 warmup。
- **后果**：CPU 中位数偏高，speedup 被高估。
- **修法**：CPU 侧先跑 1 次不计时 warmup，再取 3 次中位数；GPU 保持现有 warmup。
- **验收标准**：`_cpu_matmul_ms` 的计时样本数仍为 3 且含 warmup 分支（单测可 patch `perf_counter` 断言调用次数）。

#### N1-10 · 测试矩阵常量、无鉴别力
- **位置**：`tests/test_accel.py:92-98`（`arange(16)` / `2*eye`）
- **证据**：[已验证] 首轮变异实验 8 个变异中 6 个漏网（float32→float16、chunk dim、计时写死、显存门槛改 -1 等），本轮未重跑变异，但用例强度未变。
- **后果**：数值回归无法被测试捕获。
- **修法**：改用随机矩阵 + 固定 seed；断言 `dtype`、`max_abs_diff`、非对称矩阵；至少覆盖一条 GPU mock 路径。
- **验收标准**：把 `_ensure_finite` 或 dtype 改坏后至少 1 个用例失败（变异测试可复现）。

### P2（测试契约）

#### N1-11 · 现有断言与当前契约脱节
- **位置**：`tests/test_accel.py:44-50`（期望 3 个键，实际含 `device_uuid`）、`tests/test_accel.py:53-59`（期望 `device=-3` 钳位，实际抛 `ValueError`）、`tests/test_accel.py:156-159`（期望 bootstrap 含 `accel.resolved`，实际已 deferred）
- **证据**：[已验证] pytest 输出：`test_default_is_cpu` 多出 `device_uuid`；`test_save_and_load_clamps` 抛 `ValueError: device 必须是非负整数`；`test_bootstrap_contains_accel` `KeyError: 'resolved'`。
- **后果**：基线红灯，无法区分“新回归”和“契约变更”。
- **修法**：按新契约更新断言（`device_uuid` 字段、严格校验、bootstrap deferred 后由前端拉 `/api/accel/status`）。
- **验收标准**：`pytest tests/test_accel.py -q` 12 passed；断言中不再出现“钳位”语义。

## 三、数值链路复核（当前代码）

| 检查点 | 结果 | 依据 |
|---|---|---|
| `matmul` CPU 路径可执行 | ❌ 抛 `UnboundLocalError` | N1-01 |
| float64 保真 | ❌ 降 float32 | N1-03 |
| int64 保真 | ❌ `2^24+1 → 16777216` | N1-03 |
| CPU↔GPU 等价断言 | ❌ 不存在 | N1-04 |
| 多卡结果被校验 | ❌ `_ = merged` | N1-04 |
| CuPy 设备与 ordinal 一致 | ⚠️ 无断言 | N1-06 |
| 计时只含 kernel | ❌ 多卡含 H2D/D2H | N1-05 |
| size 越界行为 | ✅ 抛 `ValueError`（首轮为静默钳位） | 已修复 |
| bool/device 强转 | ✅ 严格解析 | 已修复 |

## 四、首轮问题已修复回填（供合并时去重）

| 首轮编号 | 当前状态 | 证据 |
|---|---|---|
| 原 P1-5「仅凭 find_spec 宣称 CUDA」 | ✅ 已修复 | `_probe_runtime` 执行 `cupy.zeros(1)` 最小试算（`accel.py:124-163`） |
| 原 P1-6「index 当 CUDA ordinal」 | ✅ 已修复 | `_cuda_ordinal` + UUID 优先（`accel.py:551-564,621-643`） |
| 原 P1-4「静默吞异常/NaN 透传」 | ✅ 已修复 | `last_error()` / `_trip_breaker` / `_ensure_finite`（`accel.py:72-92,758-787`） |
| 原 P2-11「size 静默钳位」 | ✅ 已修复 | `_validate_size` 抛错（`accel.py:864-873`） |
| 原 P2-8「显存未知反而放行」 | ✅ 已修复 | 未知显存保守回退（`accel.py:623-626`） |
| 原 P2-9「非原子写/每次读盘」 | ✅ 已修复 | `_atomic_write` + mtime 缓存（`accel.py:453-479`） |
| 原 P2-12/13「测试弱」 | ❌ 未修复且现有 8 条红灯 | 见 N1-10 / N1-11 |

## 五、未做与限制

- 真卡、CuPy、torch 路径**全部未执行**（按任务约束不安装、不运行）。
- 多卡计时与精度结论为静态推断 + mock 语义推演，需有卡环境复验。
- 本轮仅执行 `pytest tests/test_accel.py` 与只读 Python 片段，未改动任何产品代码。

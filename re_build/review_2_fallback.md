# 2 号审查报告 · 回退与异常安全（重跑交付）

> 审查对象：`rocket_engine/accel.py`（枚举/缓存/settings/`resolve`/`matmul`/`selftest`）、`rocket_engine/server.py`（accel 与预览接口、`TEMP_DIR`）、`webui/js/accel.js`、`tests/test_accel.py`
> 方式：只读审查 + 纯 CPU 执行 + mock 推断；**未安装/未运行 CUDA / CuPy / torch，未修改产品代码**
> 代码基线：`accel.py` / `server.py` 2026-11-01 20:21 批次之后
> 环境：Windows / Python 3.13 / 无 NVIDIA 卡、无 nvidia-smi、无 CuPy/torch
> 交付状态：首轮结论已被合并进旧计划但报告未落盘；本文件为重新推进后的落盘版本，行号已按当前代码重校。

## 一、结论速览

1. **回退主干已成形**（strict 类型、原子写、单航班缓存、CSV 解析、`CREATE_NO_WINDOW`、熔断、未知显存保守回退均已在当前代码中），但 **20:21 批次引入一个 P0 回归**：`resolve()` 对非 CUDA 请求引用未赋值的 `multi_effective`，默认 CPU 状态接口/自检/矩阵乘法全部 500（N2-01）。
2. **前端回退展示与新后端契约不匹配**：`reasons` 已从字符串数组变成对象数组，但 `accel.js` 仍 `join()`/取 `[0]`，用户会看到 `[object Object]`（N2-03）。
3. **状态获取失败仍会覆盖磁盘配置**：`refresh()` 失败 → `S.status = null` → 面板用默认 `{cpu,0,false}` → 保存即覆盖原 CUDA 设置（N2-04、N2-05）。
4. 预览/临时目录两处异常安全缺口未处理：锁内渲染、`TEMP_DIR` 从不清理（N2-08、N2-09，归 4 号同源）。

## 二、问题清单

### P0

#### N2-01 · `resolve()` 非 CUDA 分支未定义 `multi_effective`，默认 CPU 全链路 500
- **位置**：`accel.py:646`（仅 cuda 分支赋值）、`accel.py:692`（无条件读取）
- **证据**：[已验证] `resolve({"backend":"cpu"}, {"devices":[],"runtimes":{}})` → `UnboundLocalError`；pytest **8 failed / 4 passed（24.63 s）**；`test_api_selftest_cpu` 实际 500。
- **后果**：用户不装 CUDA（绝大多数）也会触发；加速面板、自检、`matmul` 全部不可用，属交付阻断级回归。
- **修法**：在 `resolve()` 顶部 `compute = "cpu"` 旁统一 `multi_effective = False`，cuda 分支只置 True；补充 cpu/opengl 的回归用例。
- **验收标准**：`pytest tests/test_accel.py -q` 全绿；默认配置下 `GET /api/accel/status?gl=0`、`POST /api/accel/selftest`、`matmul` 均 200/正常；`resolved.multi_gpu == false`。

#### N2-02 · 状态接口失败时保存会用默认值覆盖磁盘 CUDA 配置
- **位置**：`accel.js:44-52`（失败置 `S.status = null`）、`accel.js:94-103`（用默认 `{backend:"cpu",device:0,multi_gpu:false}`）、`accel.js:188-206`（原样提交）
- **证据**：[静态推断] `open()` 不区分“加载失败”和“从未配置”；`S.status` 为 null 时 UI 照常可保存。
- **后果**：一次 `/api/accel/status` 超时/500，用户打开面板点保存就把 CUDA 设置抹成 CPU，且提示“已保存”。
- **修法**：`refresh()` 失败时记录 `{}` 并禁用保存按钮/显示“状态不可用，未加载配置”；或保存前先 GET 一次，失败则拒绝提交；后端 PATCH 语义只更新显式字段。
- **验收标准**：mock `Api.get` 抛错 → 保存按钮 disabled；恢复后保存不再丢失 `backend/device_uuid`；单测（JS 或接口级）覆盖该路径。

### P1

#### N2-03 · `reasons` 契约变更未同步前端，回退原因显示 `[object Object]`
- **位置**：`accel.js:41`（`resolved.reasons.join("；")`）、`accel.js:131-133`、`accel.js:199`、`accel.js:216`；后端 `accel.py:694-696`（`reasons` 为 dict 列表，另有 `reason_texts` 为字符串列表）
- **证据**：[已验证·静态] 后端 `reasons` 每项为 `{code,severity,message}`；JS 直接 `join`/取 `[0]` 再拼字符串。
- **后果**：徽标 tooltip、面板“当前生效”、保存 toast、启动 toast 全部显示 `[object Object]`，回退原因对用户不可读。
- **修法**：统一改用 `reason_texts`（或 `reasons.map(r => r.message)`）；如要按严重度着色，使用 `severity` 字段。
- **验收标准**：mock 一个 `gpu_missing` 回退，DOM/toast 文本为可读中文，不含 `[object Object]`；`grep -n "reasons.join\|reasons\\[0\\]" webui/js` 为 0。

#### N2-04 · 保存成功但响应缺 `status` 时误报“保存失败”
- **位置**：`accel.js:195-205`（`S.status = response.status || S.status` 后直接 `S.status.resolved.label`）
- **证据**：[静态推断] `S.status` 可能仍为 null（见 N2-02），`response.status` 缺失时进入 else 分支抛 `TypeError`，被 catch 显示“保存失败”。
- **后果**：实际已保存却提示失败，用户重复保存；与 N2-02 叠加会二次覆盖配置。
- **修法**：保存成功后强制 `await refresh()` 再渲染；`response.status` 缺失时只提示“已保存”不读取 resolved；对 null 做防御。
- **验收标准**：mock 响应仅 `{ok:true}` → toast 为“已保存”，无异常；`S.status` 为 null 时不抛错。

#### N2-05 · 打包版/不可用环境仍允许选择 CUDA 并勾多卡
- **位置**：`accel.js:164`（多卡仅按 `devices.length` 禁用）、`accel.js:168`（cuda 文案承诺可用）；后端 `accel.py:609-619`（才给出 `frozen_no_cuda` / `runtime_missing`）
- **证据**：[静态推断] 后端已能解释不可用原因，但前端无 `runtimes`/`packaging` 判定，按钮恒可点。
- **后果**：用户反复选择必然回退的 CUDA，体验差、误以为配置损坏。
- **修法**：`paint()` 中依据 `status.packaging.cuda_supported` 与 `runtimes` 禁用 CUDA 按钮并给出 inline 说明；多卡需 `devices.length>=2 && !runtimes.cupy`。
- **验收标准**：mock `cuda_supported=false` → CUDA 按钮 disabled 且显示原因；多卡勾选在同条件下 disabled。

#### N2-06 · `selftest` 内部异常被 500 吞成通用文案
- **位置**：`server.py:1026-1029`
- **证据**：[静态推断] `ValueError → 422` 有细分，其余异常统一 `500 "加速自检失败: {exc}"`，前端只显示该字符串。
- **后果**：回退原因（OOM/驱动/ordinal）丢失，用户无法自助排查。
- **修法**：捕获 `RuntimeError` 等已知异常返回 `ok:false` + `note`（200），仅未知异常 500；把 `last_error()`/`breaker_reason()` 一并返回。
- **验收标准**：mock GPU 抛 `RuntimeError("OOM")` → 响应 200 且 `ok=false`、`note` 含 OOM；前端可展示 note。

### P2

#### N2-07 · 软件预览异常直接 500，无原因
- **位置**：`server.py:1162-1168`；`render_backend.py:30-33`
- **证据**：[已验证·静态] `render_mesh_png` 抛 `ValueError("网格不可用/为空")`，端点未捕获。
- **后果**：前端只看到“预览生成失败”，无法区分空网格/缺 Pillow。
- **修法**：捕获 `ValueError` → 422 + 中文原因；捕获 `ImportError`（Pillow 缺失）→ 501 + 安装提示；返回 JSON 错误体。
- **验收标准**：传入空网格 → 422 且 body 含“网格”；卸载 Pillow（mock）→ 501 且提示安装。

#### N2-08 · 软件预览在 `STATE_LOCK` 内执行
- **位置**：`server.py:451-464`（锁覆盖 `render_mesh_png` 调用）
- **证据**：[已验证·静态] 渲染全程持锁；4 号实测同参数 2–4 s/次。
- **后果**：预览期间其它需锁接口（任务、网格、导出）全部阻塞。
- **修法**：锁内只查缓存；未命中则释放锁渲染，渲染完成后二次加锁写入缓存（单航班防重复渲染）。
- **验收标准**：并发请求预览 + 状态接口时，状态接口 P95 不被渲染拖慢（mock 渲染 sleep 2 s，断言其并行返回）。

#### N2-09 · `TEMP_DIR` 每次启动新建且从不清理
- **位置**：`server.py:51`；全文件无 `rmtree`
- **证据**：[已验证] 首轮盘点当日 85–88 个 `rocket_web_*`；本机 TEMP 仍持续累积。
- **后果**：磁盘紧张（F 盘曾仅剩 0.6 MB）时进一步恶化；预览 PNG 按代际堆积。
- **修法**：启动时清理 7 天前的 `rocket_web_*`；`atexit`/关停时删除本进程目录；启动日志记录清理数量。
- **验收标准**：连续启动 2 次 → 目录数不增长；旧目录按阈值被删；单测 mock `TEMP_DIR` 验证清理。

#### N2-10 · 配置损坏/读失败静默回默认，用户无感
- **位置**：`accel.py:413-443`（`_read_store`/`_load_with_error`）、`accel.py:703-710`（`status` 仅把错误塞进 `errors`）
- **证据**：[已验证·静态] 损坏 JSON → 默认 CPU + `last_error`，UI 只在面板底部小字显示 `status.errors`。
- **后果**：用户以为 CUDA 仍开启，实际每次回退 CPU；且下一次保存会覆盖损坏文件（可接受）但原因丢失。
- **修法**：`status` 增加顶层 `config_error` 字段并在徽标/面板显著提示“配置已回退默认”；备份损坏文件为 `.bak`。
- **验收标准**：写入非法 JSON → `status.config_error` 非空、徽标 is-warn；恢复后提示消失。

#### N2-11 · `status()` 迁移写盘绕过保存路径
- **位置**：`accel.py:712-722`
- **证据**：[已验证·静态] 直接 `_atomic_write`，不调用 `_invalidate_cache`/更新 `_SETTINGS_CACHE`；写失败仅 append errors。
- **后果**：迁移后热路径缓存可能仍为旧值；写失败无重试。
- **修法**：迁移走 `save_settings` 的同一写路径（或写后显式失效缓存）；失败降级为只读内存迁移并记录 reason。
- **验收标准**：迁移后 `load_settings_cached()` 与磁盘一致；mock 写失败时 `status.errors` 含原因且不抛 500。

#### N2-12 · 测试与行为变更脱节（基线红灯）
- **位置**：`tests/test_accel.py:44-50`、`53-59`、`156-159`
- **证据**：[已验证] 8 failed：`device_uuid` 新字段、`device=-3` 改为抛错、bootstrap 改 deferred、`multi_effective` 回归。
- **后果**：无法用测试判断修复是否引入回归。
- **修法**：按新契约更新 3 条断言；新增 cpu/opengl resolve 回归用例、`reasons` 契约用例（API 级）。
- **验收标准**：`pytest tests/test_accel.py -q` 12 passed；新增用例能在 N2-01 复现时失败。

## 三、回退路径矩阵（当前代码）

| 场景 | 期望 | 当前 | 结论 |
|---|---|---|---|
| 无 nvidia-smi | CPU + 原因 | ✅ `gpu_missing` | 通过 |
| 有卡无运行时 | CPU + 原因 | ✅ `runtime_missing` | 通过 |
| 打包版无 CuPy | CPU + 明确提示 | ✅ `frozen_no_cuda` | 后端通过，前端未禁用（N2-05） |
| 显存未知 | 保守回退 | ✅ `vram_unknown` | 通过 |
| 设备号不存在 | 回退首卡 + 原因 | ✅ `device_not_found` | 通过 |
| CVD 下 ordinal 不可映射 | 回退 | ✅ `cuda_ordinal_unmapped` | 通过 |
| GPU 抛异常 | 回退 CPU + last_error | ✅ | 通过 |
| GPU 返回 NaN | 熔断 + 回退 | ✅ | 通过 |
| 默认 CPU 请求 | 正常返回 | ❌ `UnboundLocalError` | **回归 N2-01** |
| 状态接口失败后保存 | 不覆盖磁盘 | ❌ 覆盖 | N2-02 |
| 回退原因展示 | 可读中文 | ❌ `[object Object]` | N2-03 |

## 四、首轮问题已修复回填（供合并时去重）

| 首轮编号 | 当前状态 | 证据 |
|---|---|---|
| 原 P0-1「静默降级且谎报」 | ✅ 已修复 | `last_error` / `_trip_breaker` / `_ensure_finite`（`accel.py:72-92,758-787`） |
| 原 P1-2「设备身份混淆」 | ✅ 已修复 | UUID 持久化 + `_cuda_ordinal`（`accel.py:482-512,551-564`） |
| 原 P2-5「bootstrap 同步跑 nvidia-smi」 | ✅ 已修复 | bootstrap 返回 `{"deferred": True}`（`server.py:941-942`） |
| 原 P2-6「回退原因排序压后根因」 | ✅ 已修复 | `device_note` 最后追加（`accel.py:670-671`） |
| 原 P2-7「bool/数值宽松转换」 | ✅ 已修复 | `_as_bool`/`_as_device` 严格抛错（`accel.py:344-382`） |
| 原 P2-8/9「smi 解析脆弱」 | ✅ 已修复 | `csv.reader` + 三段降级查询（`accel.py:61-65,175-270`） |
| 原 P2-10「非原子写」 | ✅ 已修复 | `_atomic_write`（`accel.py:467-479`） |
| 原 P2-11「缓存雪崩」 | ✅ 已修复 | 单航班 + 10 s TTL（`accel.py:310-337`） |
| 原 P2-13「测试无鉴别力」 | ❌ 未修复且 8 条红灯 | 见 N2-12 |

## 五、未做与限制

- 真卡、CuPy、torch、frozen exe 路径**全部未执行**（按任务约束不安装、不运行、不重打包）。
- N2-03/04/05 为前端静态推断，未在浏览器内实测（本机无 WebGL 时也可复现 tooltip/toast 文本）。
- 本轮仅执行 `pytest tests/test_accel.py` 与两个只读 Python 片段，未改动任何产品代码。

# 3 号审查报告 · 多卡枚举与调度

> 审查对象：`rocket_engine/accel.py`（`_run_nvidia_smi` / `_enumerate_uncached` / `enumerate_gpus` 缓存 / `_select_device` / `resolve` / `_cuda_matmul_ms`）、`rocket_engine/server.py`（accel API）、`rocket_engine/webui/js/accel.js`、`rocket_engine/tests/test_accel.py`
> 方式：只读审查 + 纯 CPU 现有测试 + `%TEMP%` 下 mock nvidia-smi（不装/不跑 CUDA、不改任何源码）。
> 环境：Windows / Python 3.13 / 无 NVIDIA 卡、无 nvidia-smi、无 CuPy、无 torch。

## 一、结论速览

1. **设备身份模型是错的（P0）**：`nvidia-smi` 的 `index` 被同时当作 CUDA ordinal、列表下标和展示号，`CUDA_VISIBLE_DEVICES` / MIG / 非连续序号下会选错卡或越界崩溃。
2. **三个下标语义在同一函数里打架（P0）**：`device >= len(devices)` 判存在性、`devices[device_index]` 当列表第 N 个、`device_name` 按 `item["index"]` 匹配；mock `index=[0,2,3]` 时一次请求同时指向三张不同的卡（label=CUDA:1、name=GPU-0、显存判据=GPU-2）。
3. **多卡只有 torch 一条腿（P1）**：CuPy 分支完全不读 `multi_gpu`，但 `resolve` 仍返回 `multi_gpu=true`、UI 仍允许勾选且无任何提示 → 用户以为多卡生效。
4. **多卡计时口径与单卡不对称（P1）**：multi 在计时区间内做 B 的分块 H2D 与 `cat(...).cpu()` 的 D2H，单卡把拷贝放在区间外；且 `torch.cuda.synchronize()` 无参只同步 **当前设备**（默认为 cuda:0），选择 device≠0 时单卡计时几乎只测到 kernel launch → 虚假加速比。`torch.chunk(dim=0)` + `cat(dim=0)` 数学上等价（复核通过），CRLF/乱序/空行解析也正常。
5. **多卡调度不做任何工程化约束（P1/P2）**：忽略用户选中卡、不做逐卡显存检查、等分行切分、无卡数上限、结果 `_ = merged` 直接丢弃且不与 CPU 比对；现有测试对多卡 **零覆盖**（12 项全绿只走"0 卡"路径）。

---

## 二、问题清单

### P0

#### N3-01 · 用 nvidia-smi `index` 直接当 CUDA ordinal
- **位置**：`accel.py:169-171`（`_select_device` 直接把 `settings["device"]` 当序号返回）、`accel.py:219`（`label = f"CUDA:{device_index}"`）、`accel.py:272`（`cupy.cuda.Device(int(resolved["device"]))`）、`accel.py:302`（`cupy.cuda.Device(device)`）、`accel.py:325`（`chunk.to(f"cuda:{idx}")`）、`accel.py:333-334`（`tensor_a/…to(f"cuda:{device}")`）
- **证据**：[已验证] mock `index=[0,2,3]`，请求 `device=1` → `resolve.device=1`、`label="CUDA:1"`，而物理上不存在 ordinal 1 的卡；[静态推断] `nvidia-smi --query-gpu=index` 返回的是**驱动枚举的物理序号**，而 CuPy/torch 的 `cuda:N` 是 **CUDA runtime 在 `CUDA_VISIBLE_DEVICES` 过滤后的可见序号**（torch 文档：ordinal 为 "the device ordinal … in the visible set"），两者不是同一坐标空间；MIG 下 `--query-gpu` 只列物理 GPU，实例需用 MIG UUID 才能被 torch 寻址。
- **后果**：设 `CUDA_VISIBLE_DEVICES=2` 时用户选 GPU2 → `cuda:2` 不存在 → `RuntimeError: invalid device ordinal`（自检 500）；`CUDA_VISIBLE_DEVICES=""` 时本应不可用却仍判 `compute="cuda"`；MIG 环境永远选不到实例，显存取的是整卡值。热插拔/驱动重编号后持久化的数字指向另一张卡。
- **修法**：
  1. `_run_nvidia_smi` 查询字段加 `uuid`：`--query-gpu=index,uuid,name,memory.total,memory.free,compute_cap`，设备字典增加 `"uuid"`。
  2. 新增 `_cuda_ordinal(device, devices) -> int|None`：先按 `uuid` 身份匹配；若存在 `CUDA_VISIBLE_DEVICES`（支持 `0,1` / UUID / MIG-UUID 混合），按该顺序把物理身份映射成可见 ordinal；映射不到返回 `None` 并给明确原因。
  3. `_normalize`/持久化改存 `device_uuid`（`device` 仅作兼容展示与迁移），`resolve` 输出 `device_uuid` + `ordinal` 两个字段。
  4. 所有 GPU 调用（`cupy.cuda.Device`、`torch.cuda.*`、`f"cuda:{i}"`）统一用 `ordinal`，禁止直接用 `item["index"]`。
  5. MIG 实例用 UUID 寻址，并在 `devices` 里标 `"mig": true` / `parent_uuid`。
- **验收标准**：mock `index=[0,2]` + `monkeypatch.setenv("CUDA_VISIBLE_DEVICES","2")` → `resolve({"device":2,…}).ordinal == 0`，`device_uuid == "GPU-bbb"`；`CUDA_VISIBLE_DEVICES=""` → `compute=="cpu"` 且 `reasons` 含"设备对 CUDA 不可见"；`device=99` → 回退并在 reasons 里给出原因，不产生任何 `cuda:99`。

#### N3-02 · `device` / 列表下标 / `item["index"]` 三种语义混用
- **位置**：`accel.py:169`（`if device < 0 or device >= len(devices)`）、`accel.py:205`（`target = devices[device_index] if device_index < len(devices) else devices[0]`）、`accel.py:216`（`next((item for item in devices if item["index"] == device_index), devices[0])`）、`accel.py:219`（同一数字进 label）
- **证据**：[已验证] mock `index=[0,2,3]`（GPU-0 free=500、GPU-2 free=20000、GPU-3 free=15000），实测：

  | 请求 device | resolved.device | label | device_name | 显存判据实际取自 |
  |---|---|---|---|---|
  | 1 | 1 | `CUDA:1 · WebGL` | GPU-0（500 MB，本该被拒） | devices[1]=GPU-2（20000 MB）→ 放行 |
  | 2 | 2 | `CUDA:2 · WebGL` | GPU-2 | devices[2]=GPU-3（15000 MB） |
  | 3 | 0（`note="设备号 3 不存在，已改用设备 0"`，但 3 明明存在） | `CPU · WebGL` | GPU-0 | devices[0]=GPU-0 |

  → 一次请求同时指向三张不同的卡；`device=3` 被误判不存在并回退。`device=0` 走对但被 500 MB 阈值拒（见 N3-12）。
- **后果**：显存检查查错卡 → 充足卡被误拒 / 不足卡被放行（N3-12 的阈值问题被放大）；`device_name` 与 label 错卡，UI 文案与实际执行设备不一致；`device=3` 这种"存在但被判不存在"会让用户无法用第 3 张卡。
- **修法**：统一语义 —— `settings["device"]` 定义为 "nvidia-smi index（或 uuid）"，`_select_device` 改为按身份查找：`pos = next((i for i,d in enumerate(devices) if d["index"]==device), None)`，返回 `(pos, note)`；`resolve` 用同一个 `pos` 取 `target`、`device_name`、`label`；`_cuda_matmul_ms` 只接收 `ordinal`。禁止再用 `device >= len(devices)` 判存在性。
- **验收标准**：mock `index=[0,2,3]`：请求 3 → `resolve.device==3`、`device_name=="GPU-3"`、显存判据取 15000；请求 2 → `device==2`、`name=="GPU-2"`、判据 20000；请求 1 → 回退 0 且 `note` 存在（不再返回 1）。三者均由同一条断言验证"label/name/显存来源一致"。

### P1

#### N3-03 · multi 分支忽略用户选中卡；CVD 下会越界崩溃
- **位置**：`accel.py:317-318`（`if multi_gpu and len(devices) > 1: targets = [int(item["index"]) for item in devices]`，函数参数 `device` 在 multi 分支中未被使用）、`accel.py:380`（把 `resolved["device"]` 传进来后仍被忽略）
- **证据**：[已验证] 伪 CuPy 注入下 `_cuda_matmul_ms(256, device=5, multi_gpu=True, devices=[0,2,3])` 走的是 `cupy.cuda.Device(5)` 且 `multi_gpu` 不参与 → 说明 multi 语义与 `device` 参数互斥；[静态推断] torch multi 分支 `targets` 取自全部 `devices`，与选中设备无关。
- **后果**：用户选 GPU3 却把计算投到所有卡（含用户想避开的卡）；`CUDA_VISIBLE_DEVICES` 只暴露部分卡时，`targets` 里的不可见 ordinal 直接 `invalid device ordinal` → `selftest` 抛异常 → `server.py:1023-1024` 转 500 → UI 显示"自检失败"（正常路径崩溃）。
- **修法**：明确二选一并写进 UI：a) "多卡 = 选中卡 + 其它卡"（选中卡必参与）；b) "多卡 = 全部卡"。推荐 b，但 `accel.js:159-171` 的 `paint()` 在 multi 勾选时把设备下拉置灰并显示"多卡模式将使用全部 N 张卡"，避免用户以为选择仍生效。`targets` 必须来自 N3-01 的"可见 ordinal 列表"，并在进入 loop 前 `assert all(0 <= o < torch.cuda.device_count() for o in ordinals)`，失败则降级单卡 + reason。
- **验收标准**：mock 3 卡、选中 GPU3、开 multi → `resolved` 返回 `multi_gpu=true` 且 `device==3`（或 `label` 含 `multi×3` 且 UI 下拉置灰并提示"全部卡"）；mock `CUDA_VISIBLE_DEVICES=0` + multi → 自动降为 `engine="torch"`，`note` 含"仅 1 张卡可见"，不得抛 500。

#### N3-04 · CuPy 分支完全忽略 multi_gpu，UI 仍允许开启且无提示
- **位置**：`accel.py:300-314`（CuPy 分支函数体内没有任何 `multi_gpu` 引用）、`accel.py:231`（`"multi_gpu": bool(settings["multi_gpu"] and compute == "cuda")` 只看后端不看运行时/设备数）、`accel.js:164`（`multiBox.disabled = backend !== "cuda" || devices.length < 2`，未看 `runtimes.torch_cuda`）、`accel.js:118-119`（勾选框无引擎说明）
- **证据**：[已验证] mock `runtimes={cupy:True, torch:False, torch_cuda:False}` + 2 卡 + `multi_gpu=true` → `resolve` 返回 `compute="cuda"`、**`multi_gpu=true`**、`label="CUDA:0 · WebGL"`、`reasons=[]`；[已验证] 伪 CuPy 下 `_cuda_matmul_ms(..., multi_gpu=True)` 返回 `engine="cupy"`（单卡）。
- **后果**：装 CuPy 的机器上多卡开关形同虚设，状态页却显示已启用；用户拿"多卡"结论去做设计决策；`multi_gpu=true` 被持久化后每次启动都误报。与 N3-14（状态不可见）叠加后完全无法自行发现。
- **修法**：
  1. `resolve` 改为 `multi_effective = bool(settings["multi_gpu"] and compute=="cuda" and runtimes.get("torch_cuda") and len(devices) > 1)`，否则 `multi_gpu=false` 并 `reasons.append("多卡切分仅支持 CUDA 版 PyTorch；当前引擎为 CuPy/单卡，已按单卡运行")`。
  2. `status()` 增加 `"multi_gpu_supported": bool` 与 `"multi_gpu_reason": str`。
  3. `accel.js:164` 改为 `multiBox.disabled = backend !== "cuda" || devices.length < 2 || !runtimes.torch_cuda`，并在勾选框后追加 `<span>` 显示"当前引擎不支持多卡"。
- **验收标准**：mock `torch_cuda:False, cupy:True` + 2 卡 + `multi_gpu:true` → `resolve().multi_gpu is False` 且 `reasons[0]` 含"多卡切分仅支持"；UI 静态断言 `accel.js` 的 disabled 条件含 `torch_cuda`；mock `torch_cuda:True` + 2 卡 → `multi_gpu is True`。

#### N3-05 · 多卡计时把 H2D/D2H 计入，与单卡口径不对称
- **位置**：`accel.py:323-330`（`for _ in range(3): start=…; parts=[chunk.to(f"cuda:{idx}") @ tb.to(f"cuda:{idx}") …]; …; merged = torch.cat([part.cpu() …])`）、对照 `accel.py:333-342`（单卡 `tensor_a/tensor_b` 的 `.to()` 在循环外，计时区间内只有 `@` 与 `synchronize`）
- **证据**：[静态推断] multi 每个计时轮次都重复上传 **B 全量**（`size²×4` 字节，2048 时 16 MB/卡/轮）+ A 分块，并把 `part.cpu()` 的 D2H 与 `torch.cat` 计入；单卡只在循环外上传一次。`torch.chunk(dim=0)` 按行切、`cat(dim=0)` 按行拼，与 `A@B` 的行块结果**数学等价**（复核通过，不是问题）。
- **后果**：同样的矩阵规模，多卡必然比单卡多出"B 的 N 份重复上传 + N 份 D2H + CPU cat"，加速比被系统性压低（大矩阵尤为明显），"多卡更慢"的对照结论失真；也无法据此判断分片策略好坏。
- **修法**：在计时前把各卡权重常驻：`devs=[(torch.from_numpy(a).chunk(n)[i], torch.from_numpy(b)).to(...)]` 或 `b_g = tb.to(f"cuda:{o}")` 预分配；计时区间只保留 `chunk_g @ b_g` + `torch.cuda.synchronize(o)`；若确实要端到端口径，则单卡也必须把上传放进循环内，二者必须同口径。返回值增加 `"timing_scope": "kernel-only"|"end-to-end"`，UI 文案同步。
- **验收标准**：注入假 torch 记录调用序列 → 断言计时循环体内不出现 `.to(` / `.cpu()` / `.cat(`；`selftest` 返回含 `timing_scope=="kernel-only"`；同卡数下 `size` 512→2048，multi 耗时增幅与单卡同量级（非随卡数 ×N）。

#### N3-06 · `torch.cuda.synchronize()` 无参只同步当前设备，device≠0 时计时虚假
- **位置**：`accel.py:327`（multi 分支）、`accel.py:336`、`accel.py:341`（单卡分支）
- **证据**：[静态推断，依据 PyTorch 文档签名] `torch.cuda.synchronize(device=None)` 的语义是"等待**该**设备上所有 stream 的 kernel 完成；`device` 为 None 时使用 `current_device()`"。本文件从未 `torch.cuda.set_device()` 或用 `with torch.cuda.device(idx)` 包裹，当前设备始终是默认 `cuda:0`。因此：单卡分支选 `device=2/3` 时，计时循环内只有 kernel 入队，**没有等待目标设备**（单卡分支全程无 `.cpu()`/`item()`），`gpu_ms` 可能只剩 launch 开销（典型 10–100 µs）→ 加速比被虚报数十倍。multi 分支当前因 `part.cpu()` 是阻塞 D2H 而"歪打正着"地等到了各卡，但一旦按 N3-05 把 `.cpu()` 移出计时区间，就会立刻变成"只等 GPU0"。
- **后果**：选择非 0 号卡的自检可能显示几十倍加速，是"严重误导"级别；多卡改口径后必然复发。
- **修法**：所有同步都逐设备显式：`for o in ordinals: torch.cuda.synchronize(o)`；或统一在 `with torch.cuda.device(o):` 内执行 `@` 与 `synchronize(o)`。禁止依赖无参 `synchronize()` 的"全局同步"假设（torch 没有全局同步 API）。
- **验收标准**：注入假 torch（记录 `synchronize` 的实参）→ 断言单卡 `device=2` 时调用了 `synchronize(2)`；multi 时对每个目标 ordinal 都调用一次 `synchronize(o)`；`accel.py` 源码中不存在无参 `torch.cuda.synchronize()`（可用 AST/静态断言）。

#### N3-07 · 多卡结果算完即丢，不做等价校验
- **位置**：`accel.py:328-329`（`merged = torch.cat([...]); _ = merged`）、`accel.py:386-393`（`selftest` 返回体无 `max_abs_diff` / `allclose` / `dtype`）
- **证据**：[静态推断] `merged` 只被赋给 `_` 后丢弃；自检只返回耗时与 GFLOPS；单卡分支同样不回读结果。
- **后果**：chunk↔设备映射写错、dtype/stream 竞态、某卡驱动异常返回旧数据，都能"通过自检"并报告加速比；用户得到的是"加速了多少"而非"算得对不对"。
- **修法**：计时外单独跑一次并校验：`chunks = [chunk.to(...) for ...]; merged = torch.cat([p.cpu() for p in parts], 0); np.testing.assert_allclose(merged, a @ b, rtol=1e-4, atol=1e-4)`；失败置 `ok=False, note="多卡结果与 CPU 不一致"`；返回体加 `dtype`、`max_abs_diff`、`allclose`。
- **验收标准**：把任一 chunk 人为替换为错值（临时 mock 打补丁）→ `selftest()["ok"] is False` 且 `note` 含"不一致"；正常路径 → `allclose is True`、`max_abs_diff < 1e-3`。

#### N3-08 · 多卡不做逐卡显存检查
- **位置**：`accel.py:205-210`（只对 `target` 一张卡判 `MIN_FREE_MEMORY_MB`）、`accel.py:317-318`（把 `devices` 全部纳入 multi）
- **证据**：[静态推断] `multi_gpu` 生效后，其余卡的 `memory_free_mb` 不再参与任何判断；`free is None` 时 `isinstance` 为假直接放行（`accel.py:207`）。
- **后果**：任一副卡被别的进程占满仍会启动多卡 → OOM / `CUDA error: out of memory` → 自检 500。这是"勾了多卡就失败"的最常见环境原因之一。
- **修法**：multi 前对每个目标卡执行同一阈值判断（阈值按 N3-12 改为需求驱动），不足的卡剔除并记 reason（"设备 X 空闲显存仅 Y MB，已从多卡中剔除"）；不可用卡数为 0 则整体降级单卡；显存读取强制 `enumerate_gpus(force=True)`。
- **验收标准**：mock 三卡 `free=[300,20000,15000]` + multi → `reasons` 含"设备 0 … 已从多卡中剔除"，`targets` 长度为 2；三卡均不足 → `multi_gpu=false` 且回退提示。

#### N3-09 · 老驱动/字段不支持时整条枚举失败，全部卡丢失
- **位置**：`accel.py:46-50`（固定查询含 `compute_cap`）、`accel.py:55-58`（`returncode != 0` 直接 `return [], "nvidia-smi 执行失败：{reason}"`）、`accel.py:75-77`
- **证据**：[已验证] 伪造 stderr `Field "compute_cap" is not a valid field to be queried for this GPU.` + `rc=1` → `devices=[]`，`error` 为该英文原句；超时 → `devices=[]`、`error="…timed out after 8 seconds"`。
- **后果**：有 GPU 但驱动不接受该字段（老驱动 / 部分数据中心驱动 / nvidia-smi 包装脚本）→ 判为"未检测到 GPU"，CUDA 永久不可用；`resolve` 把英文原句直接塞进 `reasons`，UI 展示英文报错。
- **修法**：主查询失败时降级重试：`--query-gpu=index,uuid,name,memory.total,memory.free`（去掉 `compute_cap`）→ 再降级 `--query-gpu=index,name`；`compute_cap` 缺失填 `"未知"`；错误文案中文化并保留原始 detail（`errors` 增加第二项 `detail`）。
- **验收标准**：mock `rc=1` + stderr 含 `compute_cap` → 降级后 `devices` 长度 == 3、`compute_cap=="未知"`、`errors == []`；两次查询都失败才返回空列表，且 `errors[0]` 为中文、`errors[1]` 为原始 detail。

### P2

#### N3-10 · 逗号切分错位 / `N/A` 显存被静默放行
- **位置**：`accel.py:61-63`（`line.split(",")` 且 `len(fields) < 5: continue`）、`accel.py:68-74`、`accel.py:206-207`（`free is None` 时跳过检查）
- **证据**：[已验证] `0, NVIDIA A100-SXM4-40GB, MIG 3g.20gb, 40960, 3800, N/A` → 解析为 `name="NVIDIA A100-SXM4-40GB"`、`memory_total_mb=None`、`memory_free_mb=40960`、`compute_cap="3800"`（整体右移一列，静默错值）；`compute_cap=N/A` 正常映射为"未知"（这部分是对的）；`len<5` 的行被丢弃且无任何提示。
- **后果**：显存/算力数值错位并进入 UI 与阈值判断；`free` 为 `N/A` 时反而"放行 CUDA"（显存未知即视充足）；丢行没有任何 errors，用户看到"少一张卡"却查不到原因。
- **修法**：`_run_nvidia_smi` 改用 `csv.reader`（或 `split(",", 4)` 只切前 4 列），解析后校验 `memory_free <= memory_total`，不满足则两者置 `None` 并记录一条 error；丢弃行改为"记录 errors + 计数"而非静默 `continue`；`free is None` 时按"未知"处理（见 N3-12）。
- **验收标准**：名称含逗号的行解析出 `name` 完整、`total=40960`、`free=3800`、`compute_cap="N/A"→"未知"`；`free > total` 的行被判解析异常（`errors` 非空）且不参与 CUDA 判定。

#### N3-11 · 枚举缓存返回同一可变对象 + 30s 显存快照让判断过时
- **位置**：`accel.py:110-120`（`return cached` 直传、无拷贝；TTL=30s）、`accel.py:204-208`（用缓存里的 `memory_free_mb` 决策）
- **证据**：[已验证] 30s 内第二次调用 `second is first == True`；nvidia-smi 新输出 `free=100` 完全不可见（仍返回 900）；外部改 `enumerate_gpus()["devices"][0]["memory_free_mb"]` 会污染后续 30s 的所有决策。
- **后果**：GPU 刚被占满时仍判 CUDA 可用；任何调用方误改缓存（含测试 monkeypatch）会全局影响；热插拔后 30s 内状态陈旧。
- **修法**：缓存读出 `copy.deepcopy`；显存类决策调用 `enumerate_gpus(force=True)`（或拆 `_gpu_memory_snapshot()` 单独短 TTL）；`save_settings` 成功后主动失效缓存。
- **验收标准**：`enumerate_gpus()` 两次返回值不是同一对象，改其中一个不影响另一个；`selftest`/`resolve` 调用前后 `_CACHE["at"]` 已刷新（force 生效）；保存设置后 `status()` 立刻反映新设备。

#### N3-12 · 固定 512 MB 阈值、不看 total、与矩阵规模无关
- **位置**：`accel.py:30`（`MIN_FREE_MEMORY_MB = 512`）、`accel.py:207`（只与 `free` 比较）、`accel.py:248`（`status` 原样回传阈值）
- **证据**：[已验证] GPU-0 `free=500` → 直接判 `CPU · WebGL`（`reasons` 含"空闲显存仅 500 MB"），而自检最大 2048×2048 float32 仅需约 16 MB/张；[静态推断] `memory_total_mb` 全程未参与判断。
- **后果**：小矩阵过度保守（500 MB 可用的卡被拒）；大任务/真实负载下又过松；MIG 5 GB 切片与 24 GB 整卡同一阈值；阈值不可配置且 UI 无法解释。
- **修法**：按需求估算：`need_mb = ceil(size*size*4*3 / 1e6 * 1.5)`（a/b/结果 + 余量），与 `free` 比较；同时要求 `need_mb <= memory_total_mb * 0.8`；`selftest` 传入 size，`resolve` 增加 `need_mb` 参数或由调用方传 `required_mb`；`status` 回传 `min_free_memory_mb` 保留但改为"默认最小"。
- **验收标准**：`size=512` 时 `free=400` 仍判 CUDA 可用；`size=2048` 时 `free=600` 判不可用，`reasons` 含"需要约 47 MB"；`total=1024` 的卡即使 `free=900` 也被判不可用。

#### N3-13 · 设备号无上界归一 + UI 选中态与实际提交值错位
- **位置**：`accel.py:138`（`"device": max(0, device)`，无上界）、`accel.py:152-158`（保存不校验设备）、`accel.py:169-170`（运行期才回退）、`accel.js:61`（`item.index === selected` 无匹配时浏览器默认显示首项，但闭包里的 `device` 仍是旧值）、`accel.js:179-181`
- **证据**：[已验证] devices=`[0]`、持久化 `device=1` → `resolve.device=0` 且 `note` 存在，但 STORE 里仍是 1；[静态推断] UI 打开时 `selected=1` 不在 options → 显示 GPU0，不改下拉直接保存会 POST `device=1`。
- **后果**："显示 GPU0 / 存 1 / 运行期用 0"三值不一致，用户无法理解；多卡热拔后反复出现回退提示。
- **修法**：`save_settings` 若有 `devices` 则把 `device` 归一化到最近存在的 index/uuid 并写回；`resolve` 的归一结果在 `status()` 里回传 `settings_effective`；`accel.js` 的 `open()` 用 `deviceSelect.value` 初始化 `device`，或显式插入"（已失效，将回退）"选项。
- **验收标准**：devices=`[0,2]`、保存 `device=1` → STORE 中 `device` 变为 0 或 2，且 `GET /api/accel/status` 的 settings 与下拉显示一致；重开弹窗无 option 缺失。

#### N3-14 · multi 生效状态不可见；回退 CPU 时勾选框仍勾选
- **位置**：`accel.py:219-224`（multi 时 `label` 仍是 `CUDA:{device}`）、`accel.py:231`（`compute!=cuda` 时返回 false）、`accel.js:103/118`（checkbox 用持久化值）、`accel.js:131-133`（"当前生效"不带 multi）、`accel.js:81-83`（自检成功只显示 engine 原文）
- **证据**：[静态推断] `resolve().multi_gpu=true` 但 `label="CUDA:0 · WebGL"`（已由 N3-04 实测复现）；持久化 `multi_gpu=true` + 无 CUDA 运行时 → `resolved.multi_gpu=false`，而 `open()` 里 `multi = settings.multi_gpu` 仍为 true → 勾选框显示"已勾选"且 `paint()` 在 `backend=cuda && devices>=2` 时不禁用 → UI 与 resolve 不一致。
- **后果**：用户无法判断多卡是否真的启用；回退 CPU 后界面仍宣称"多卡切分"开启；与 N3-04 叠加时完全误导。
- **修法**：`label` 在 multi 生效时改为 `CUDA:multi×N · …`；`status` 增加 `multi_gpu_devices: ["GPU-xxx", …]`；`accel.js` 的 checkbox 用 `resolved.multi_gpu`（而非 settings）作为 checked/disabled 依据，并在旁边渲染"当前：单卡/多卡 N 张"；自检行显示引擎别名（cupy / torch / torch:multi:N）。
- **验收标准**：mock 2 卡 + torch_cuda + multi → `label` 以 `CUDA:multi×2` 开头且 `multi_gpu_devices` 长度 2；mock 无运行时 + 持久化 multi=true → 打开面板时 checkbox 未勾选且 disabled，文案含"当前回退 CPU"。

#### N3-15 · 等分切分、无卡数上限、卡数/行数退化
- **位置**：`accel.py:321`（`torch.chunk(ta, len(targets), dim=0)`）、`accel.py:332`（`engine=f"torch:multi:{len(targets)}gpu"`，与实际参与数无关）、`accel.py:317`（唯一条件 `len(devices) > 1`）
- **证据**：[静态推断] 不按显存/算力加权 → 异构机由最慢卡拖尾；`selftest(size=64)` + 8 卡 → 每块 8 行，launch/拷贝开销压倒计算；卡数 > `size` 时 `torch.chunk` 返回少于 n 块、`zip` 静默截断但 `engine` 仍报 `{len(targets)}gpu`（谎报卡数）。
- **后果**：小矩阵/异构机上多卡稳定变慢，指标却显示 8 卡参与；分片不均时慢卡决定整体耗时。
- **修法**：设 `MAX_MULTI_GPU = 4`（或按 `need_mb`/free 决定）；`if size < 256 or len(ordinals) > size // 64: 回退单卡 + note`；按 `memory_free_mb` 比例分配行数；`engine` 用实际使用块数 `len(parts)`。
- **验收标准**：`size=64` + 8 卡 → `engine=="torch"`（单卡）且 `note` 含"矩阵过小"；`size=2048` + 4 卡 → `engine=="torch:multi:4gpu"`；`free` 不等（20000 vs 5000）→ 分块行数比例约 4:1（注入假 torch 断言 chunk 数）。

#### N3-16 · 测试对多卡/解析零覆盖
- **位置**：`tests/test_accel.py:62-69`（只验字段存在）、`tests/test_accel.py:72-81`（依赖真实主机，本机恒 0 卡）、`tests/test_accel.py:101-109`（selftest 只测 CPU）、`tests/test_accel.py:117-135`（`multi_gpu` 固定 False）、`tests/test_accel.py:138-146`（API 自检只传 backend/size）
- **证据**：[已验证] `12 passed, 1 warning in 27.99s` 全绿；全仓无 mock nvidia-smi 的 fixture，无 `_select_device` / 非连续 index / 乱序 / 多卡分支 / CuPy-only 组合的用例。
- **后果**：本报告 P0/P1 全部无测试保护；本机测试等价于"永远走空设备分支"，任何多卡回归都无感。
- **修法**：加 `fake_smi` fixture（`monkeypatch.setattr(accel, "_run_nvidia_smi", lambda: (FAKE, None))` + 清 `_CACHE`），覆盖：`index=[0,2,3]` 乱序、请求 3、请求 1；名称含逗号；`rc!=0` 降级；`memory_free_mb=None`；`runtimes` 为 cupy-only 时的 multi=false；`_cuda_matmul_ms` 用假 torch 模块断言 ordinals/同步参数/计时区间。
- **验收标准**：新增 ≥8 条不依赖真 GPU 的用例；其中一条断言 `index=[0,2,3]` + 请求 3 → `resolve()["device"] == 3`；一条断言 cupy-only + multi → `resolved["multi_gpu"] is False`；一条断言计时循环内无 `.to(`/`.cpu()`。`pytest tests/test_accel.py -q` 全绿。

#### N3-17 · 布尔/数值宽松转换
- **位置**：`accel.py:132-139`（`bool(data.get("multi_gpu", …))`、`int(data.get("device", …))`）、`server.py:1019-1020`（`int_value(device, 0)`、`multi_gpu=payload.get("multi_gpu")` 直接透传）
- **证据**：[静态推断] `bool("false")==True`、`bool("0")==True`、`bool("off")==True`；`int("3.9")` 抛 ValueError 后回 0；`device=2.9` 被截断为 2（静默换卡）；`multi_gpu=2` 被当 True。
- **后果**：旧前端/脚本传字符串开关时"关闭多卡反而开启"、"选错卡号"。
- **修法**：统一 `_as_bool(v, default)`（接受 bool / 0-1 / "true,false,1,0,on,off,yes,no"），其余记录 reason 并取默认；`_as_int(v)` 拒绝非整数（不静默截断）；`server.py` 的 selftest 不直接透传，先经 `_normalize`。
- **验收标准**：`_normalize({"multi_gpu":"false"})["multi_gpu"] is False`、`"off"→False`、`"yes"→True`；`{"device":"3.9"}` 抛 `ValueError` 或取默认并记录；`POST /api/accel/selftest {"multi_gpu":"false"}` 不得启用多卡。

#### N3-18 · Windows 子进程无隐藏窗口与统一编码
- **位置**：`accel.py:52`（`subprocess.run(command, capture_output=True, text=True, timeout=8, check=False)`）
- **证据**：[静态推断] 未传 `creationflags=CREATE_NO_WINDOW`；`text=True` 用 locale 编码解码，`errors` 默认 strict。
- **后果**：窗口化 exe 每次枚举（`/api/bootstrap` 同步调用 `accel.status()`，`server.py:941`）可能闪黑框；非 UTF-8 locale 下若 nvidia-smi 输出含非 ASCII 字符 → `UnicodeDecodeError` 落入通用 `except` → "调用失败"，枚举失败。
- **修法**：加 `creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0`、`encoding="utf-8", errors="replace"`。
- **验收标准**：静态断言源码含 `CREATE_NO_WINDOW` 且被平台判断保护；mock stdout 含非法 UTF-8 字节仍能返回设备列表（`errors="replace"` 生效）。

---

## 三、验证证据

### 1. 现有测试（纯 CPU，真实仓库代码）

```
PS> $env:PYTHONDONTWRITEBYTECODE="1"
PS> .\.venv\Scripts\python.exe -m pytest tests\test_accel.py -q --no-header -p no:cacheprovider   # cwd=rocket_engine
............                                                             [100%]
12 passed, 1 warning in 27.99s
```
→ 12 项全绿，但 `devices` 在本机为空，多卡解析/调度分支一次都没执行（佐证 N3-16）。

### 2. mock nvidia-smi / 伪 CuPy（临时脚本，位于 `%TEMP%\rev3_mock\mock_review3.py`，不修改仓库、不安装任何包）

关键输出节选（脚本仅替换 `accel.shutil.which` / `accel.subprocess.run` / `sys.modules["cupy"]`，CuPy 用 numpy 背书的桩，**未接触真实 CUDA**）：

```
[A] 乱序 + 非连续 index + CRLF
devices = [{"index": 2, "name": "NVIDIA GeForce RTX 4090", ..., "memory_free_mb": 20000},
           {"index": 0, "name": "NVIDIA GeForce RTX 3090", ..., "memory_free_mb": 500},
           {"index": 3, "name": "Tesla V100-SXM2", ..., "memory_free_mb": 15000}]
error   = None                                   # CRLF / 乱序 / 空行解析正常

[B] 名称含逗号 / N/A
devices = [{"index": 0, "name": "NVIDIA A100-SXM4-40GB", "memory_total_mb": null,
            "memory_free_mb": 40960, "compute_cap": "3800"}, ...]
                                                 # 整体右移一列，静默错值 -> N3-10

[C] 老驱动不认 compute_cap（rc=1）
devices = [] | error = nvidia-smi 执行失败：Field "compute_cap" is not a valid field ...  -> N3-09

[D] 超时
([], "nvidia-smi 调用失败：Command 'nvidia-smi' timed out after 8 seconds")

[E] index=[0,2,3]（GPU-0 free=500 / GPU-2 20000 / GPU-3 15000）
requested device= 0 -> resolved.device=0 | name=GPU-0  | label=CPU · WebGL        | note=None
requested device= 1 -> resolved.device=1 | name=GPU-0  | label=CUDA:1 · WebGL     | note=None
requested device= 2 -> resolved.device=2 | name=GPU-2  | label=CUDA:2 · WebGL     | note=None
requested device= 3 -> resolved.device=0 | name=GPU-0  | label=CPU · WebGL        | note=设备号 3 不存在，已改用设备 0
requested device= 5 -> resolved.device=0 | name=GPU-0  | label=CPU · WebGL        | note=设备号 5 不存在，已改用设备 0
                                                 # device=1：label/name/显存判据 指向三张不同卡 -> N3-02
                                                 # device=3：存在却被判不存在 -> N3-02

[F] devices=[0]、持久化 device=1
resolved = {"device": 0, "device_name": "GPU-0", "multi_gpu": false, "compute": "cpu"}
reasons = ['设备号 1 不存在，已改用设备 0', '设备 0 空闲显存仅 500 MB（< 512 MB）']

[G] 2 卡 + 只有 CuPy（torch_cuda=False）+ multi_gpu=true
resolved = {"compute": "cuda", "multi_gpu": true, "label": "CUDA:0 · WebGL"} | reasons = []
                                                 # 多卡"被接受"却无任何提示 -> N3-04

[H] 伪 CuPy：multi_gpu=True 时 CuPy 分支是否理会
   -> entered cupy.cuda.Device( 5 )
multi_gpu=True 且 runtime=cupy -> engine = cupy | ms = 0.902 | 请求 device=5（不存在）仍直接使用
                                                 # CuPy 分支无视 multi、无 device 校验 -> N3-03 / N3-04

[I] 枚举缓存
同一对象(缓存直接返回) = True | free = 900 | 新输出 100MB 未被看到
缓存 info 对象可被外部篡改 -> 影响后续 30s 决策： 900
                                                 # -> N3-11
```

### 3. 复核为"正常"的点（避免下游误改）

- `torch.chunk(dim=0)` 行切 + `torch.cat(dim=0)` 拼回：`A@B` 的行块等价，**不是** bug；只有卡数 > 行数时 `zip` 截断（N3-15）。
- CRLF、乱序、空行、`compute_cap=N/A → "未知"` 解析均正确（[A] 实测）。
- `subprocess.run` 的 `TimeoutExpired` 被 `except Exception` 捕获并返回结构化原因（[D]），不会抛出（但文案为英文，见 N3-09/N3-18）。
- `resolve` 在 `compute != cuda` 时确实把 `multi_gpu` 置 false（`accel.py:231`），问题只在 UI 不跟随（N3-14）。

---

## 四、未验证声明

1. 本机**无 NVIDIA 显卡、无 nvidia-smi、无 CUDA 运行时**：所有 GPU 执行路径（`cupy.cuda.Device`、`torch.cuda.*`、真实多卡 kernel）均为静态推断或桩替换，**未在真卡上跑过**。
2. **未安装、未下载 CuPy / torch**；`[H]` 中的 `cupy` 是 numpy 背书的假模块，只用于观察"分支是否读取 multi_gpu / 用了哪个 device"，其耗时无物理意义。
3. 未运行 exe / GUI / 未重新打包；UI 结论均为 `webui/js/accel.js` 静态阅读，未做浏览器点击验证。
4. `torch.cuda.synchronize()` 只同步当前设备的判断依据是 PyTorch 文档签名（`device=None` 时使用 `current_device()`），**未在 torch 运行时验证**。
5. `CUDA_VISIBLE_DEVICES` / MIG / 设备热插拔的真实 ordinal 映射关系、MIG UUID 寻址行为，均未在真机验证（仅按 CUDA 语义推断）。
6. 多卡真实加速比、H2D/D2H 实测占比未测；报告中"加速比被压低/虚报"属结构性推断，不是实测数值。

---

## 五、汇总表

| 编号 | 严重度 | 一句话 | 状态 |
|---|---|---|---|
| N3-01 | P0 | nvidia-smi `index` 直接当 CUDA ordinal，CVD/MIG/热插拔下选错卡或越界 | 待修 |
| N3-02 | P0 | `device` / 列表下标 / `item["index"]` 三语义混用，一次请求指向三张不同的卡 | 待修 |
| N3-03 | P1 | multi 忽略用户选中卡，且用全部 index 作 ordinal，CVD 下 `invalid device ordinal` 崩溃 | 待修 |
| N3-04 | P1 | CuPy 分支完全忽略 multi_gpu，resolve 仍报 true、UI 仍可勾选且无提示 | 待修 |
| N3-05 | P1 | 多卡计时含 B 重复 H2D + `cat(...).cpu()` D2H，与单卡口径不对称 → 加速比失真 | 待修 |
| N3-06 | P1 | `torch.cuda.synchronize()` 无参只同步当前设备，device≠0 时单卡计时只测到 launch → 虚报加速 | 待修 |
| N3-07 | P1 | 多卡结果 `_ = merged` 直接丢弃，且无 CPU↔多卡等价校验 | 待修 |
| N3-08 | P1 | 多卡只查一张卡显存，其余卡（含显存不足卡）全量纳入 → OOM | 待修 |
| N3-09 | P1 | 老驱动不支持 `compute_cap` 时整条枚举失败，全部卡丢失 | 待修 |
| N3-10 | P2 | `split(",")` 非 CSV，名称含逗号整体错列；`N/A` 显存反而放行、丢行无提示 | 待修 |
| N3-11 | P2 | 枚举缓存直传可变对象 + 30s 显存快照，决策会过时/可被外部污染 | 待修 |
| N3-12 | P2 | 固定 512 MB 显存阈值，与矩阵规模、`total`、卡数无关 | 待修 |
| N3-13 | P2 | 设备号只做下界钳位；UI 显示首项却提交旧的越界值 | 待修 |
| N3-14 | P2 | multi 生效状态不可见；回退 CPU 时勾选框仍显示已勾选 | 待修 |
| N3-15 | P2 | 等分行切分、无卡数上限、卡数>行数时 zip 静默截断且谎报卡数 | 待修 |
| N3-16 | P2 | 测试对多卡/解析零覆盖，12 项全绿只走 0 卡路径 | 待修 |
| N3-17 | P2 | `bool("false")==True`、`int("3.9")` 回 0、server 直接透传 `multi_gpu` | 待修 |
| N3-18 | P2 | Windows 子进程无 `CREATE_NO_WINDOW`、无统一编码，可能闪窗/解码失败 | 待修 |

**统计**：P0 × 2，P1 × 7，P2 × 9，合计 18 条。

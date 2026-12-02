# CUDA 审查修复进度（可恢复状态）

> 基线：`re_build/cuda_fix_list.md`（C01–C26）。本轮已按清单完成全部修复项。
> 代码基线：`rocket_engine/accel.py`、`server.py`、`webui/js/accel.js`、
> `webui/css/app.css`、`RocketEngine_v19.spec`、`tests/test_accel.py`。

## 已完成

| 编号 | 结果 | 关键位置 |
|---|---|---|
| C01 | `multi_effective` 在 resolve 入口初始化为 False，cpu/opengl 不再 UnboundLocalError | `accel.py::resolve` |
| C02 | CUDA 统一表述为“仅自检、不参与设计计算”；`computeMode` 删除；缺少运行时禁用 CUDA/多卡按钮并给原因 | `accel.js`、`app.css` |
| C03 | matmul 按 `np.result_type` 保持 float64/int64，不再无条件 float32 | `accel.py::matmul` |
| C04 | selftest 增加 CPU 参考比对：`allclose/max_abs_diff/dtype/shape_ok/verification`；CuPy 校验设备号；多卡校验合并形状 | `accel.py::_compare_result`、`selftest` |
| C05 | 多卡仅计 kernel 区间、逐卡 synchronize、H2D/D2H 分项、切分数量校验、失败降级单卡 | `accel.py::_torch_multi_ms` |
| C06 | 多卡设备顺序以选中卡优先，其余卡追加 | 同上 |
| C07 | 加速状态读取失败时禁用保存并提示，避免覆盖磁盘配置 | `accel.js::open` |
| C08 | 回退原因统一走 `reason_texts` / `message`，不再出现 `[object Object]` | `accel.js` |
| C09 | 测试按新契约重写并扩充到 15 项，全部通过 | `tests/test_accel.py` |
| C10 | 保存响应缺 `status` 时自动 refresh，仅提示“已保存” | `accel.js` |
| C11 | 软件预览锁内只查缓存，渲染移出锁，避免阻塞其它接口 | `server.py::preview_path` |
| C12 | 启动清理 7 天前 `rocket_web_*`，退出删除本进程目录 | `server.py::_cleanup_temp_dirs` |
| C13 | spec 排除 matplotlib/mpl_toolkits | `RocketEngine_v19.spec` |
| C14 | 移除未安装的 `httptools_impl` hiddenimport | 同上 |
| C15 | spec 使用 `SPECPATH` 绝对路径，显式 hiddenimports `accel`/`render_backend` | 同上 |
| C16 | 预览错误分级：缺 Pillow → 501，网格异常 → 422，404 透传 | `server.py::mesh_preview` |
| C17 | 显存阈值按矩阵规模 `size²×4×3×1.2` 动态计算，保底 512 MB | `accel.py::_required_vram_mb` |
| C18 | 设备下拉以 `resolved.device` 选中，无匹配项追加“当前不可见” | `accel.js::deviceOptions` |
| C19 | 多卡复选框保留请求值，并显示实际生效/单卡及原因 | `accel.js` |
| C20 | CPU 基准增加 warmup，仅计时 3 次取中位数 | `accel.py::_cpu_matmul_ms` |
| C21 | selftest 的已知 RuntimeError 返回 200 + ok:false + last_error/breaker | `server.py::accel_selftest` |
| C22 | status 顶层增加 `config_error`；损坏配置备份 `.bak` | `accel.py` |
| C23 | UUID 迁移写盘后失效设置/枚举缓存 | `accel.py::status` |
| C24 | 枚举缓存返回深拷贝，调用方修改不污染缓存 | `accel.py::enumerate_gpus` |
| C25 | nvidia-smi 调用固定 UTF-8 + errors=replace | `accel.py::_run_nvidia_smi` |
| C26 | 保持 benchmark-only：`design.py` 无 `accel.matmul` 调用（静态检查） | 无需改动 |

## 验证

```bat
cd rocket_engine
..\.venv\Scripts\python.exe -m pytest tests\test_accel.py -q      :: 16 passed
..\.venv\Scripts\python.exe -m pytest tests\test_api.py tests\test_components.py -q  :: 18 passed
..\.venv\Scripts\python.exe -m pytest tests -q                    :: 178 passed（136.88 s）
node --check webui\js\accel.js                                    :: 通过
```

## 交互/视觉取舍

- CUDA 不可用时按钮禁用并保留说明，而不是隐藏，避免用户误以为功能消失。
- 保存失败/状态不可用时明确阻止保存，优先保护已有配置。
- 自检结果增加“结果校验通过/失败”，让加速数字可被信任。
- 预览渲染移出全局锁，减少卡顿；CPU 基准 warmup 让加速比更真实。

## 恢复提示

- 本地已初始化 git，最近提交即本状态；无远端配置。
- 若要继续：直接 `git log --oneline -5` 查看，随后按需补跑全量测试。

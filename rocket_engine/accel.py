# -*- coding: utf-8 -*-
"""accel.py - 可选加速后端（CPU / OpenGL / CUDA 自检）

CUDA 在本项目中**只是自检 / benchmark-only**，不参与任何设计计算：
`matmul()` 没有业务调用方，接口层统一返回 `wired: false` 与
`compute_scope: "benchmark-only"`，界面文案同步标注“仅自检”。

设计原则：
* 默认 CPU；CUDA / OpenGL 必须由用户在界面显式开启（opt-in）；
* GPU 通过 nvidia-smi 枚举，不强制安装、也不主动导入 torch / cupy
  （探测统一走 `_probe_runtime()`，包含一次最小试算，失败即降级并记录原因）；
* 无 NVIDIA 卡、无 nvidia-smi、无 CUDA 运行时、显存未知/不足、设备号越界
  或 CUDA ordinal 无法映射时一律回退 CPU，并把结构化原因写进 status；
* 设备身份以 nvidia-smi 的 **uuid** 持久化，`index` 只用于展示；
  smi index → CUDA ordinal 的映射单独维护（支持 CUDA_VISIBLE_DEVICES）；
* 设置原子写入（临时文件 + os.replace），读失败/损坏会在 errors 中留痕；
* 枚举带 10 s 缓存与单航班（并发调用只允许一次真实 nvidia-smi 探测）；
* GPU 路径任何失败都会写入 `last_error()`；GPU 返回 NaN/Inf 会熔断并回退 CPU；
* selftest 只做真实计算并返回真实计时，不伪造加速数据。
"""
from __future__ import annotations

import copy
import csv
import importlib
import importlib.util
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

STORE = Path(os.path.expanduser("~/rocket_accel_v19.json"))
BACKENDS = ("cpu", "opengl", "cuda")
DEFAULT_SETTINGS: dict[str, Any] = {
    "backend": "cpu",
    "device": 0,
    "device_uuid": None,
    "multi_gpu": False,
}
MIN_FREE_MEMORY_MB = 512
SMI_TIMEOUT = 3.0
DEFAULT_CACHE_TTL = 10.0
COMPUTE_SCOPE = "benchmark-only"
ALLOW_FROZEN_CUDA_ENV = "ROCKET_ACCEL_ALLOW_CUDA"

_CACHE_COND = threading.Condition(threading.Lock())
_CACHE: dict[str, Any] = {"at": 0.0, "info": None, "inflight": False}
_STATE_LOCK = threading.Lock()
_LAST_ERROR: str | None = None
_BREAKER: str | None = None
_SETTINGS_CACHE: dict[str, Any] = {"mtime": None, "value": None}

_QUERY_ATTEMPTS: tuple[tuple[str, ...], ...] = (
    ("index", "uuid", "name", "memory.total", "memory.free", "compute_cap"),
    ("index", "uuid", "name", "memory.total", "memory.free"),
    ("index", "name", "memory.total", "memory.free"),
)


# ---------------------------------------------------------------------------
# 运行时状态（错误可见性 / 熔断）
# ---------------------------------------------------------------------------

def _set_last_error(message: str | None) -> None:
    global _LAST_ERROR
    with _STATE_LOCK:
        _LAST_ERROR = message


def last_error() -> str | None:
    with _STATE_LOCK:
        return _LAST_ERROR


def _trip_breaker(reason: str) -> None:
    global _BREAKER
    with _STATE_LOCK:
        _BREAKER = reason
        _LAST_ERROR = reason


def breaker_reason() -> str | None:
    with _STATE_LOCK:
        return _BREAKER


def reset_runtime_state() -> None:
    """清空 last_error / 熔断状态，并让枚举缓存失效（供测试与恢复使用）。"""
    global _LAST_ERROR, _BREAKER
    with _STATE_LOCK:
        _LAST_ERROR = None
        _BREAKER = None
        _SETTINGS_CACHE["mtime"] = None
        _SETTINGS_CACHE["value"] = None
    _invalidate_cache()


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _allow_frozen_cuda() -> bool:
    return os.environ.get(ALLOW_FROZEN_CUDA_ENV, "").strip() == "1"


def _has_module(name: str) -> bool:
    """唯一的“模块是否存在”入口；打包版默认不探测用户 site-packages。"""
    if _frozen() and not _allow_frozen_cuda():
        return False
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def _probe_runtime() -> dict[str, Any]:
    """探测 CUDA 运行时：存在性检查 + 最小试算，任何失败都记录原因。"""
    result: dict[str, Any] = {
        "cupy": False,
        "torch": False,
        "torch_cuda": False,
        "frozen": _frozen(),
        "allow_frozen_cuda": _allow_frozen_cuda(),
        "cupy_reason": None,
        "torch_cuda_reason": None,
    }
    if _has_module("torch"):
        result["torch"] = True
        try:
            import torch  # noqa: PLC0415

            result["torch_cuda"] = bool(torch.cuda.is_available())
            if not result["torch_cuda"]:
                result["torch_cuda_reason"] = "PyTorch 未启用 CUDA（无驱动/无显卡）"
        except Exception as exc:  # noqa: BLE001
            result["torch_cuda_reason"] = f"PyTorch 导入失败：{exc}"

    if _frozen() and not _allow_frozen_cuda():
        result["cupy_reason"] = (
            "打包版未内置 CUDA 运行时（需源码运行或自编译含 CuPy 的包）")
        return result
    if not _has_module("cupy"):
        result["cupy_reason"] = "未安装 CuPy"
        return result
    try:
        cupy = importlib.import_module("cupy")
        cupy.zeros(1)  # 最小试算：无驱动/ABI 不匹配会在这一步失败
        count = int(cupy.cuda.runtime.getDeviceCount())
        if count <= 0:
            raise RuntimeError("CuPy 报告 0 个可用设备")
    except Exception as exc:  # noqa: BLE001
        result["cupy_reason"] = f"CuPy 运行时试算失败：{exc}"
        return result
    result["cupy"] = True
    return result


# ---------------------------------------------------------------------------
# 硬件枚举
# ---------------------------------------------------------------------------

def _smi_command(exe: str, fields: tuple[str, ...]) -> list[str]:
    return [exe, "--query-gpu=" + ",".join(fields),
            "--format=csv,noheader,nounits"]


def _run_nvidia_smi() -> tuple[list[dict[str, Any]], str | None, list[str]]:
    """调用 nvidia-smi 枚举 GPU；返回 (设备列表, 错误原因, 降级/解析告警)。

    字段不被老驱动支持时逐级降级查询，而不是整条命令失败就返回零设备；
    失败时保留 nvidia-smi 原始首行线索。
    """
    exe = shutil.which("nvidia-smi")
    if not exe:
        return [], "未找到 nvidia-smi：本机未安装 NVIDIA 驱动或不在 PATH 中", []

    warnings: list[str] = []
    failure_notes: list[str] = []
    raw_first = ""
    for attempt, fields in enumerate(_QUERY_ATTEMPTS):
        command = _smi_command(exe, fields)
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            proc = subprocess.run(command, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace",
                                  timeout=SMI_TIMEOUT, check=False, **kwargs)
        except subprocess.TimeoutExpired:
            return [], f"nvidia-smi 调用超时（{SMI_TIMEOUT:g} s）", warnings
        except Exception as exc:  # noqa: BLE001
            return [], f"nvidia-smi 调用失败：{exc}", warnings

        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        lines = [line.strip() for line in combined.splitlines() if line.strip()]
        if lines and not raw_first:
            raw_first = lines[0]

        if proc.returncode != 0:
            note = lines[0] if lines else f"退出码 {proc.returncode}"
            failure_notes.append(note)
            warnings.append(
                f"nvidia-smi 查询字段 {','.join(fields)} 失败：{note}；已尝试降级查询")
            continue

        devices, parse_warnings = _parse_smi(proc.stdout or "", fields)
        warnings.extend(parse_warnings)
        if devices:
            if attempt > 0:
                warnings.append(
                    "nvidia-smi 已降级为较少字段查询（老驱动可能不支持 compute_cap / uuid）")
            return devices, None, warnings

    detail = failure_notes[0] if failure_notes else (raw_first or "无输出")
    return [], f"nvidia-smi 未返回可解析设备；原始首行：{detail}", warnings


def _parse_smi(stdout: str, fields: tuple[str, ...]) -> tuple[list[dict[str, Any]], list[str]]:
    """用 csv.reader 解析 nvidia-smi 输出（处理引号、逗号、缺列、[N/A]）。"""
    devices: list[dict[str, Any]] = []
    warnings: list[str] = []
    reader = csv.reader(io.StringIO(stdout))
    for lineno, row in enumerate(reader, 1):
        cells = [cell.strip() for cell in row]
        if not cells or not any(cells):
            continue
        if len(cells) < len(fields):
            warnings.append(
                f"nvidia-smi 第 {lineno} 行字段不足（期望 {len(fields)}，实际 {len(cells)}），已跳过")
            continue
        if len(cells) > len(fields):
            name_pos = fields.index("name") if "name" in fields else 0
            extra = len(cells) - len(fields)
            cells = (cells[:name_pos]
                     + [", ".join(cells[name_pos:name_pos + extra + 1])]
                     + cells[name_pos + extra + 1:])
            warnings.append(f"nvidia-smi 第 {lineno} 行字段多于预期，已合并 GPU 名称中的逗号")
        pos = {name: i for i, name in enumerate(fields)}
        try:
            index = int(cells[pos["index"]])
        except (KeyError, ValueError):
            warnings.append(f"nvidia-smi 第 {lineno} 行设备号无法解析，已跳过")
            continue
        name = cells[pos["name"]] if "name" in pos else ""
        if name in ("N/A", "[N/A]", ""):
            name = ""
        uuid = cells[pos["uuid"]] if "uuid" in pos else None
        if uuid in ("N/A", "[N/A]", ""):
            uuid = None
        total = _int_or_none(cells[pos["memory.total"]]) if "memory.total" in pos else None
        free = _int_or_none(cells[pos["memory.free"]]) if "memory.free" in pos else None
        cap = cells[pos["compute_cap"]] if "compute_cap" in pos else "未知"
        if cap in ("N/A", "[N/A]", ""):
            cap = "未知"
        devices.append({
            "index": index,
            "uuid": uuid,
            "name": name,
            "memory_total_mb": total,
            "memory_free_mb": free,
            "compute_cap": cap,
        })
    return devices, warnings


def _int_or_none(text: str) -> int | None:
    value = str(text).strip()
    if value in ("", "N/A", "[N/A]", "Not Supported"):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _cache_ttl() -> float:
    raw = os.environ.get("ROCKET_ACCEL_CACHE_TTL")
    if not raw:
        return DEFAULT_CACHE_TTL
    try:
        return max(1.0, float(raw))
    except ValueError:
        return DEFAULT_CACHE_TTL


def _enumerate_uncached() -> dict[str, Any]:
    devices, error, warnings = _run_nvidia_smi()
    runtimes = _probe_runtime()
    runtimes["nvidia_smi"] = shutil.which("nvidia-smi") is not None
    errors = list(warnings)
    if error:
        errors.append(error)
    return {"devices": devices, "runtimes": runtimes, "errors": errors}


def _invalidate_cache() -> None:
    with _CACHE_COND:
        _CACHE["at"] = 0.0
        _CACHE["info"] = None
        _CACHE_COND.notify_all()


def enumerate_gpus(force: bool = False) -> dict[str, Any]:
    """带缓存的 GPU 枚举；并发调用只允许一次真实探测（单航班）。"""
    with _CACHE_COND:
        cached = _CACHE.get("info")
        if (not force and cached is not None
                and time.time() - float(_CACHE.get("at", 0.0)) < _cache_ttl()):
            return copy.deepcopy(cached)
        if _CACHE.get("inflight"):
            while _CACHE.get("inflight"):
                _CACHE_COND.wait()
            return copy.deepcopy(_CACHE.get("info")
                                 or {"devices": [], "runtimes": {}, "errors": []})
        _CACHE["inflight"] = True

    try:
        info = _enumerate_uncached()
    except Exception as exc:  # noqa: BLE001
        info = {
            "devices": [],
            "runtimes": {"cupy": False, "torch": False, "torch_cuda": False,
                         "nvidia_smi": False},
            "errors": [f"GPU 枚举异常：{exc}"],
        }
    with _CACHE_COND:
        _CACHE["info"] = info
        _CACHE["at"] = time.time()
        _CACHE["inflight"] = False
        _CACHE_COND.notify_all()
    return copy.deepcopy(info)


# ---------------------------------------------------------------------------
# 设置读写（严格类型 + 原子写）
# ---------------------------------------------------------------------------

def _as_bool(value: Any, default: bool, field: str) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1"):
            return True
        if lowered in ("false", "0"):
            return False
    raise ValueError(f"{field} 只接受布尔值（true/false/1/0），收到 {value!r}")


def _as_device(value: Any, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError("device 只接受整数设备号，收到布尔值")
    if isinstance(value, int):
        number = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        if not re.fullmatch(r"[+-]?\d+", text):
            raise ValueError(f"device 只接受整数设备号，收到 {value!r}")
        number = int(text)
    elif isinstance(value, float):
        if not value.is_integer():
            raise ValueError(f"device 只接受整数设备号，收到 {value!r}")
        number = int(value)
    else:
        raise ValueError(f"device 只接受整数设备号，收到 {value!r}")
    if number < 0:
        raise ValueError("device 必须是非负整数")
    return number


def _as_uuid(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"device_uuid 必须是字符串，收到 {value!r}")
    text = value.strip()
    if not text:
        return None
    if not re.match(r"^(GPU|MIG)-", text):
        raise ValueError(f"device_uuid 非法（应以 GPU- 或 MIG- 开头）：{value!r}")
    return text


def _normalize(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    backend = str(data.get("backend", DEFAULT_SETTINGS["backend"])).lower()
    if backend not in BACKENDS:
        backend = DEFAULT_SETTINGS["backend"]
    settings = {
        "backend": backend,
        "device": _as_device(data.get("device"), int(DEFAULT_SETTINGS["device"])),
        "device_uuid": _as_uuid(data.get("device_uuid")),
        "multi_gpu": _as_bool(data.get("multi_gpu"), bool(DEFAULT_SETTINGS["multi_gpu"]),
                              "multi_gpu"),
    }
    return settings


def _read_store() -> tuple[Any, str | None]:
    try:
        text = STORE.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, None
    except OSError as exc:
        return {}, f"无法读取加速配置：{exc}"
    try:
        data = json.loads(text)
    except ValueError as exc:
        backup = STORE.with_name(STORE.name + ".bak")
        try:
            if not backup.exists():
                shutil.copy2(STORE, backup)
        except OSError:
            pass
        return {}, f"加速配置文件损坏，已使用默认值（原文件备份为 {backup.name}）：{exc}"
    if not isinstance(data, dict):
        return {}, "加速配置文件格式异常（不是 JSON 对象），已使用默认值"
    return data, None


def _load_with_error() -> tuple[dict[str, Any], str | None]:
    raw, error = _read_store()
    if error:
        return dict(DEFAULT_SETTINGS), error
    try:
        return _normalize(raw), None
    except ValueError as exc:
        return dict(DEFAULT_SETTINGS), f"加速配置内容非法，已使用默认值：{exc}"


def load_settings() -> dict[str, Any]:
    settings, error = _load_with_error()
    if error:
        _set_last_error(error)
    return settings


def _store_mtime() -> int | None:
    try:
        return STORE.stat().st_mtime_ns
    except OSError:
        return None


def load_settings_cached() -> dict[str, Any]:
    """热路径读取：按文件 mtime 命中缓存，避免每次 matmul 都读盘解析。"""
    mtime = _store_mtime()
    with _STATE_LOCK:
        if (mtime is not None and _SETTINGS_CACHE["mtime"] == mtime
                and _SETTINGS_CACHE["value"] is not None):
            return dict(_SETTINGS_CACHE["value"])
    settings = load_settings()
    with _STATE_LOCK:
        _SETTINGS_CACHE["mtime"] = mtime
        _SETTINGS_CACHE["value"] = dict(settings)
    return settings


def _atomic_write(settings: dict[str, Any]) -> None:
    tmp = STORE.with_name(STORE.name + ".tmp")
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, STORE)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise ValueError(f"无法保存加速配置：{exc}") from exc


def _validate_device(settings: dict[str, Any]) -> None:
    """保存前校验设备身份（仅 CUDA；无 GPU 环境无法校验时放行并由状态解释）。"""
    if settings["backend"] != "cuda":
        return
    devices = enumerate_gpus().get("devices", [])
    if not devices:
        return
    uuid = settings["device_uuid"]
    if uuid:
        match = next((item for item in devices if item.get("uuid") == uuid), None)
        if match is None:
            available = "、".join(str(item.get("uuid") or item["index"]) for item in devices)
            raise ValueError(f"设备 UUID {uuid} 不存在（当前检测到：{available}）")
        settings["device"] = int(match["index"])
        return
    match = next((item for item in devices if item["index"] == settings["device"]), None)
    if match is None:
        raise ValueError(f"设备号 {settings['device']} 不存在")
    if match.get("uuid"):
        settings["device_uuid"] = match["uuid"]


def save_settings(raw: Any) -> dict[str, Any]:
    settings = _normalize(raw)
    _validate_device(settings)
    _atomic_write(settings)
    _invalidate_cache()
    with _STATE_LOCK:
        _SETTINGS_CACHE["mtime"] = None
        _SETTINGS_CACHE["value"] = None
    return settings


# ---------------------------------------------------------------------------
# 后端解析（请求 -> 实际生效）
# ---------------------------------------------------------------------------

def _reason(code: str, severity: str, message: str) -> dict[str, str]:
    return {"code": code, "severity": severity, "message": message}


def _select_device(settings: dict[str, Any],
                   devices: list[dict[str, Any]]) -> tuple[dict[str, Any] | None,
                                                          dict[str, str] | None]:
    """按 uuid 优先、index 兜底选设备；禁止用 index 当列表下标。"""
    if not devices:
        return None, None
    wanted_uuid = settings.get("device_uuid")
    if wanted_uuid:
        match = next((item for item in devices if item.get("uuid") == wanted_uuid), None)
        if match is not None:
            return match, None
    wanted_index = int(settings["device"])
    match = next((item for item in devices if item["index"] == wanted_index), None)
    if match is not None:
        if wanted_uuid:
            return match, _reason(
                "device_uuid_stale", "warn",
                f"设备 UUID {wanted_uuid} 未找到，已按设备号 {wanted_index} 匹配")
        return match, None
    if wanted_uuid:
        return devices[0], _reason(
            "device_uuid_stale", "warn",
            f"设备 UUID {wanted_uuid} 与设备号 {wanted_index} 均不存在，已改用设备 {devices[0]['index']}")
    return devices[0], _reason(
        "device_not_found", "info",
        f"设备号 {wanted_index} 不存在，已改用设备 {devices[0]['index']}")


def _cuda_ordinal(device: dict[str, Any], devices: list[dict[str, Any]]) -> int | None:
    """smi 设备身份 → CUDA ordinal；CUDA_VISIBLE_DEVICES 存在时按可见顺序映射。"""
    visible = os.environ.get("CUDA_VISIBLE_DEVICES")
    if visible is not None and visible.strip() and visible.strip() != "-1":
        entries = [part.strip() for part in visible.split(",") if part.strip()]
        for position, entry in enumerate(entries):
            if entry == str(device.get("index")):
                return position
            if device.get("uuid") and entry == device.get("uuid"):
                return position
        return None
    if device.get("index") is None:
        return None
    return int(device["index"])


def _vram_unknown(device: dict[str, Any]) -> bool:
    return device.get("memory_free_mb") is None


def _required_vram_mb(size: int) -> int:
    """按矩阵规模估算显存需求，保底 512 MB。

    3 份 float32 缓冲（A/B/C）再乘 16 倍余量，覆盖 CUDA 分配器碎片与
    cuBLAS workspace；因此 512 与 2048 规模的放行阈值不同。
    """
    needed = int(math.ceil(size * size * 4 * 3 * 16 / (1024 * 1024)))
    return max(MIN_FREE_MEMORY_MB, needed)


def resolve(settings: dict[str, Any], info: dict[str, Any] | None = None,
            gl_available: bool | None = None, size: int = 512) -> dict[str, Any]:
    """把用户请求解析成实际生效的 (compute, render) 后端及结构化回退原因。"""
    settings = _normalize(settings)
    info = info or enumerate_gpus()
    devices = info.get("devices", [])
    runtimes = info.get("runtimes", {})
    requested = settings["backend"]
    compute = "cpu"
    render = "software"
    compute_reasons: list[dict[str, str]] = []
    render_reasons: list[dict[str, str]] = []
    target, device_note = _select_device(settings, devices)
    ordinal: int | None = None
    multi_effective = False
    required_vram_mb = _required_vram_mb(int(size))

    if requested == "opengl":
        render = "opengl"
        if gl_available is False:
            render = "software"
            render_reasons.append(_reason(
                "webgl_unavailable", "warn",
                "当前浏览器/WebView 不支持 WebGL，已回退软件栅格渲染"))
    elif requested == "cuda":
        render = "opengl"
        if gl_available is False:
            render = "software"
            render_reasons.append(_reason(
                "webgl_unavailable", "warn",
                "当前浏览器/WebView 不支持 WebGL，渲染已回退软件栅格"))
        compute_ok = True
        breaker = breaker_reason()
        if breaker:
            compute_ok = False
            compute_reasons.append(_reason("gpu_breaker", "error", breaker))
        elif not devices:
            detail = info.get("errors") or ["未检测到 NVIDIA GPU"]
            compute_ok = False
            compute_reasons.append(_reason("gpu_missing", "error", str(detail[0])))
        elif not (runtimes.get("cupy") or runtimes.get("torch_cuda")):
            compute_ok = False
            if _frozen() and not _allow_frozen_cuda():
                message = ("打包版未内置 CUDA 运行时（需源码运行或自编译含 CuPy 的包）")
                compute_reasons.append(_reason("frozen_no_cuda", "error", message))
            else:
                details = [text for text in (runtimes.get("cupy_reason"),
                                             runtimes.get("torch_cuda_reason")) if text]
                message = "CUDA 运行时不可用：" + ("；".join(details) or
                                            "未安装 CuPy / CUDA 版 PyTorch")
                compute_reasons.append(_reason("runtime_missing", "error", message))

        if compute_ok and target is not None:
            free = target.get("memory_free_mb")
            if free is None:
                compute_reasons.append(_reason(
                    "vram_unknown", "error",
                    f"设备 {target['index']} 空闲显存未知，保守回退 CPU"))
            elif free < required_vram_mb:
                compute_reasons.append(_reason(
                    "vram_insufficient", "error",
                    f"设备 {target['index']} 空闲显存仅 {free} MB（< {required_vram_mb} MB，"
                    f"矩阵 {int(size)}×{int(size)} 所需）"))
            else:
                ordinal = _cuda_ordinal(target, devices)
                if ordinal is None:
                    compute_reasons.append(_reason(
                        "cuda_ordinal_unmapped", "error",
                        f"设备 {target['index']} 不在 CUDA_VISIBLE_DEVICES 中，无法映射 CUDA ordinal"))
                else:
                    compute = "cuda"
                    visible = os.environ.get("CUDA_VISIBLE_DEVICES")
                    if visible is not None and visible.strip() and visible.strip() != "-1":
                        compute_reasons.append(_reason(
                            "cuda_visible_map", "info",
                            f"CUDA_VISIBLE_DEVICES={visible}：设备 {target['index']} 映射为 ordinal {ordinal}"))

        multi_requested = bool(settings["multi_gpu"])
        if compute == "cuda" and multi_requested:
            if len(devices) < 2:
                compute_reasons.append(_reason(
                    "multi_gpu_unavailable", "info",
                    f"仅检测到 {len(devices)} 张显卡，无法多卡切分"))
            elif runtimes.get("cupy"):
                compute_reasons.append(_reason(
                    "multi_gpu_unavailable", "info",
                    "当前 CuPy 后端为单卡模式，多卡切分尚未接入（仍按单卡运行）"))
            else:
                bad = [item for item in devices if _vram_unknown(item)
                       or int(item["memory_free_mb"]) < required_vram_mb]
                if bad:
                    labels = "、".join(str(item["index"]) for item in bad)
                    compute_reasons.append(_reason(
                        "multi_gpu_vram", "warn",
                        f"多卡需要全部显卡空闲显存 ≥ {required_vram_mb} MB；设备 {labels} 不满足，已按单卡运行"))
                else:
                    multi_effective = True
    else:
        render_reasons.append(_reason(
            "cpu_default", "info", "CPU 为默认后端，未启用 GPU 加速"))

    if device_note is not None:
        compute_reasons.append(device_note)
    reasons = compute_reasons + render_reasons

    device_name = str(target.get("name", "")) if target else ""
    shown_device = int(target["index"]) if target else int(settings["device"])
    device_uuid = target.get("uuid") if target else settings.get("device_uuid")
    if compute == "cuda":
        label = f"CUDA:{shown_device} · 仅自检"
    elif requested == "opengl":
        label = "OpenGL"
    else:
        label = "CPU"
    label += " · WebGL" if render == "opengl" else " · 软件渲染"
    return {
        "requested": requested,
        "compute": compute,
        "render": render,
        "device": shown_device,
        "device_uuid": device_uuid,
        "cuda_ordinal": ordinal if compute == "cuda" else None,
        "device_name": device_name,
        "multi_gpu": multi_effective,
        "multi_gpu_requested": bool(settings["multi_gpu"]),
        "reasons": reasons,
        "reason_texts": [item["message"] for item in reasons],
        "label": label,
        "wired": False,
        "compute_scope": COMPUTE_SCOPE,
        "breaker": breaker_reason(),
    }


def status(gl_available: bool | None = None) -> dict[str, Any]:
    info = enumerate_gpus()
    settings, config_error = _load_with_error()
    devices = info.get("devices", [])
    errors = list(info.get("errors", []))
    if config_error:
        errors.append(config_error)
        _set_last_error(config_error)

    migrated = False
    if settings.get("device_uuid") is None and devices:
        match = next((item for item in devices
                      if item["index"] == int(settings["device"])), None)
        if match is not None and match.get("uuid"):
            settings["device_uuid"] = match["uuid"]
            migrated = True
            try:
                _atomic_write(settings)
                _invalidate_cache()
                with _STATE_LOCK:
                    _SETTINGS_CACHE["mtime"] = None
                    _SETTINGS_CACHE["value"] = None
            except ValueError as exc:
                errors.append(f"设备 UUID 迁移写入失败：{exc}")

    resolved = resolve(settings, info, gl_available=gl_available)
    runtimes = info.get("runtimes", {})
    return {
        "settings": settings,
        "defaults": dict(DEFAULT_SETTINGS),
        "devices": devices,
        "runtimes": runtimes,
        "errors": errors,
        "config_error": config_error,
        "resolved": resolved,
        "min_free_memory_mb": MIN_FREE_MEMORY_MB,
        "packaging": {
            "frozen": _frozen(),
            "allow_frozen_cuda": _allow_frozen_cuda(),
            "cuda_supported": bool(runtimes.get("cupy") or runtimes.get("torch_cuda")),
        },
        "last_error": last_error(),
        "breaker": breaker_reason(),
        "wired": False,
        "compute_scope": COMPUTE_SCOPE,
        "settings_migrated": migrated,
    }


# ---------------------------------------------------------------------------
# 计算调度
# ---------------------------------------------------------------------------

def _cupy_matmul(array_a: np.ndarray, array_b: np.ndarray, ordinal: int) -> np.ndarray:
    cupy = importlib.import_module("cupy")
    with cupy.cuda.Device(int(ordinal)):
        product = cupy.asarray(array_a) @ cupy.asarray(array_b)
        return np.asarray(cupy.asnumpy(product))


def _ensure_finite(result: np.ndarray, context: str) -> None:
    if not np.all(np.isfinite(result)):
        raise RuntimeError(f"{context}返回非有限值（NaN/Inf）")


def matmul(a: Any, b: Any, gl_available: bool | None = None) -> np.ndarray:
    """按当前设置执行矩阵乘法：CUDA 自检路径可用时走 CuPy，否则回退 NumPy。

    返回始终是 numpy 数组，调用方无需感知后端。CUDA 失败会写入 last_error()，
    返回 NaN/Inf 会熔断（后续 resolve 直接回退 CPU）。
    """
    raw_a = np.asarray(a)
    raw_b = np.asarray(b)
    dtype = np.result_type(raw_a.dtype, raw_b.dtype)
    array_a = raw_a.astype(dtype, copy=False)
    array_b = raw_b.astype(dtype, copy=False)
    resolved = resolve(load_settings_cached(), gl_available=gl_available)
    if resolved["compute"] == "cuda" and dtype.kind in "fc":
        ordinal = resolved.get("cuda_ordinal")
        try:
            if ordinal is None:
                raise RuntimeError("CUDA ordinal 映射缺失")
            result = _cupy_matmul(array_a, array_b, int(ordinal))
            _ensure_finite(result, "CUDA 计算")
        except Exception as exc:  # noqa: BLE001
            message = f"CUDA 计算失败，已回退 CPU：{exc}"
            if "非有限值" in str(exc):
                _trip_breaker(message)
            else:
                _set_last_error(message)
        else:
            return result
    return array_a @ array_b


def _compare_result(result: Any, reference: np.ndarray,
                    label: str) -> dict[str, Any]:
    """比较后端结果与 NumPy 参考值，返回可直接写入 selftest 的结构化校验。"""
    array = np.asarray(result)
    dtype_name = str(array.dtype)
    shape_ok = array.shape == reference.shape
    if not shape_ok:
        return {
            "allclose": False,
            "max_abs_diff": None,
            "dtype": dtype_name,
            "reference_dtype": str(reference.dtype),
            "shape_ok": False,
            "note": f"{label} 形状 {array.shape} 与参考 {reference.shape} 不一致",
        }
    if array.dtype.kind == "c" or reference.dtype.kind == "c":
        difference = np.abs(array - reference)
    else:
        difference = np.abs(array.astype(np.float64) - reference.astype(np.float64))
    max_abs_diff = float(difference.max()) if difference.size else 0.0
    if reference.dtype.kind in "fc" and reference.dtype.itemsize <= 4:
        allclose = bool(np.allclose(array, reference, rtol=1e-3, atol=1e-2))
    else:
        allclose = bool(np.allclose(array, reference, rtol=1e-9, atol=1e-12))
    return {
        "allclose": allclose,
        "max_abs_diff": round(max_abs_diff, 9),
        "dtype": dtype_name,
        "reference_dtype": str(reference.dtype),
        "shape_ok": True,
    }


def _cpu_matmul_ms(size: int, runs: int = 3) -> tuple[float, int]:
    rng = np.random.default_rng(1234)
    a = rng.standard_normal((size, size), dtype=np.float32)
    b = rng.standard_normal((size, size), dtype=np.float32)
    a @ b  # warmup：排除 BLAS 首次初始化对速度比的干扰
    samples = []
    for _ in range(runs):
        start = time.perf_counter()
        a @ b
        samples.append((time.perf_counter() - start) * 1000.0)
    samples.sort()
    return samples[len(samples) // 2], runs


def _torch_single_ms(a: np.ndarray, b: np.ndarray, ordinal: int,
                     reference: np.ndarray) -> tuple[float, int, str, dict[str, Any],
                                                     dict[str, Any]]:
    """单卡 torch 计时：只计 kernel 区间，H2D/D2H 分别计时。"""
    import torch  # noqa: PLC0415

    tensor_a = torch.from_numpy(a).to(f"cuda:{ordinal}")
    tensor_b = torch.from_numpy(b).to(f"cuda:{ordinal}")
    warm = tensor_a @ tensor_b
    if not bool(torch.isfinite(warm).all().item()):
        raise RuntimeError("CUDA 自检返回非有限值（NaN/Inf）")
    torch.cuda.synchronize(ordinal)
    samples = []
    for _ in range(3):
        start = time.perf_counter()
        tensor_a @ tensor_b
        torch.cuda.synchronize(ordinal)
        samples.append((time.perf_counter() - start) * 1000.0)
    samples.sort()
    median = samples[len(samples) // 2]
    verification = _compare_result(warm.cpu().numpy(), reference, "CUDA(torch 单卡)")
    timings = {
        "kernel_ms": round(median, 3),
        "h2d_ms": None,
        "d2h_ms": None,
        "devices": [int(ordinal)],
    }
    return median, 3, "torch", verification, timings


def _torch_multi_ms(a: np.ndarray, b: np.ndarray, ordinal: int,
                    devices: list[dict[str, Any]],
                    reference: np.ndarray) -> tuple[float, int, str, dict[str, Any],
                                                     dict[str, Any]]:
    """多卡 torch 计时：选中卡优先、按显存加权切分、逐卡同步，单卡失败降级。"""
    import torch  # noqa: PLC0415

    entries: list[tuple[int, int]] = []
    for item in devices:
        mapped = _cuda_ordinal(item, devices)
        if mapped is None:
            continue
        entries.append((int(mapped), int(item.get("memory_free_mb") or 0)))
    entries.sort(key=lambda pair: 0 if pair[0] == int(ordinal) else 1)
    targets = [pair[0] for pair in entries]
    weights = [pair[1] if pair[1] > 0 else 1 for pair in entries]
    if len(targets) < 2:
        raise RuntimeError("多卡设备不足 2 张")

    total_weight = float(sum(weights))
    sizes = [max(1, int(round(a.shape[0] * weight / total_weight)))
             for weight in weights]
    sizes[-1] = a.shape[0] - sum(sizes[:-1])
    if min(sizes) <= 0:
        sizes = [a.shape[0] // len(targets)] * len(targets)
        sizes[-1] = a.shape[0] - sum(sizes[:-1])

    tensor_a = torch.from_numpy(a)
    tensor_b = torch.from_numpy(b)
    chunks = torch.split(tensor_a, sizes, dim=0)
    if len(chunks) != len(targets):
        raise RuntimeError(
            f"多卡切分数量 {len(chunks)} 与目标设备 {len(targets)} 不一致")

    try:
        h2d_start = time.perf_counter()
        device_chunks = [(chunk.to(f"cuda:{idx}"), tensor_b.to(f"cuda:{idx}"))
                         for chunk, idx in zip(chunks, targets)]
        for idx in targets:
            torch.cuda.synchronize(idx)
        h2d_ms = (time.perf_counter() - h2d_start) * 1000.0
        # warmup 不计入 kernel 计时
        for chunk, matrix in device_chunks:
            chunk @ matrix
        for idx in targets:
            torch.cuda.synchronize(idx)
    except Exception as exc:  # noqa: BLE001
        fallback = _torch_single_ms(a, b, int(ordinal), reference)
        fallback[3]["note"] = f"多卡初始化失败，已降级单卡：{exc}"
        return fallback

    try:
        samples = []
        parts = []
        for _ in range(3):
            start = time.perf_counter()
            parts = [chunk @ matrix for chunk, matrix in device_chunks]
            for idx in targets:
                torch.cuda.synchronize(idx)
            samples.append((time.perf_counter() - start) * 1000.0)
        samples.sort()
        median = samples[len(samples) // 2]

        d2h_start = time.perf_counter()
        merged = torch.cat([part.cpu() for part in parts], dim=0)
        torch.cuda.synchronize(targets[0])
        d2h_ms = (time.perf_counter() - d2h_start) * 1000.0
        if tuple(merged.shape) != tuple(a.shape):
            raise RuntimeError(
                f"多卡合并结果形状 {tuple(merged.shape)} 与参考 {tuple(a.shape)} 不一致")
    except Exception as exc:  # noqa: BLE001
        fallback = _torch_single_ms(a, b, int(ordinal), reference)
        fallback[3]["note"] = f"多卡执行失败，已降级单卡：{exc}"
        return fallback

    verification = _compare_result(merged.numpy(), reference,
                                   "CUDA(torch 多卡)")
    timings = {
        "kernel_ms": round(median, 3),
        "h2d_ms": round(h2d_ms, 3),
        "d2h_ms": round(d2h_ms, 3),
        "devices": targets,
    }
    return median, 3, f"torch:multi:{len(targets)}gpu", verification, timings


def _cuda_matmul_ms(size: int, ordinal: int, multi_gpu: bool,
                    devices: list[dict[str, Any]]) -> tuple[float, int, str,
                                                             dict[str, Any],
                                                             dict[str, Any]]:
    """真实 GPU 矩阵乘法计时；返回 (耗时 ms, 次数, 后端, 校验, 分项计时)。"""
    runtimes = enumerate_gpus().get("runtimes", {})
    rng = np.random.default_rng(1234)
    a = rng.standard_normal((size, size), dtype=np.float32)
    b = rng.standard_normal((size, size), dtype=np.float32)
    reference = a @ b
    if runtimes.get("cupy"):
        cupy = importlib.import_module("cupy")
        with cupy.cuda.Device(int(ordinal)):
            actual = int(cupy.cuda.runtime.getDevice())
            if actual != int(ordinal):
                raise RuntimeError(
                    f"CuPy 当前设备 {actual} 与请求 ordinal {ordinal} 不一致")
            ga = cupy.asarray(a)
            gb = cupy.asarray(b)
            warm = np.asarray(cupy.asnumpy(ga @ gb))
            _ensure_finite(warm, "CUDA 自检")
            cupy.cuda.stream.get_current_stream().synchronize()
            samples = []
            for _ in range(3):
                start = time.perf_counter()
                ga @ gb
                cupy.cuda.stream.get_current_stream().synchronize()
                samples.append((time.perf_counter() - start) * 1000.0)
        samples.sort()
        median = samples[len(samples) // 2]
        verification = _compare_result(warm, reference, "CUDA(CuPy)")
        timings = {
            "kernel_ms": round(median, 3),
            "h2d_ms": None,
            "d2h_ms": None,
            "devices": [int(ordinal)],
        }
        return median, 3, "cupy", verification, timings
    if runtimes.get("torch_cuda"):
        if multi_gpu and len(devices) > 1:
            return _torch_multi_ms(a, b, int(ordinal), devices, reference)
        return _torch_single_ms(a, b, int(ordinal), reference)
    raise RuntimeError("没有可用的 CUDA 运行时（CuPy / CUDA 版 PyTorch 均缺失）")


def _validate_size(size: Any) -> int:
    if size is None:
        return 512
    try:
        value = int(size)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"selftest.size 必须是整数，收到 {size!r}") from exc
    if value < 64 or value > 2048:
        raise ValueError(f"selftest.size 必须在 64–2048 之间，收到 {value}")
    return value


def selftest(size: int = 512, backend: str | None = None, device: int | None = None,
             multi_gpu: bool | None = None, gl_available: bool | None = None,
             device_uuid: str | None = None) -> dict[str, Any]:
    """真实执行一次矩阵乘法基准（CPU 与所请求后端），返回真实计时与原因。"""
    settings = load_settings()
    if backend is not None:
        settings["backend"] = backend
    if device is not None:
        settings["device"] = device
    if device_uuid is not None:
        settings["device_uuid"] = device_uuid
    if multi_gpu is not None:
        settings["multi_gpu"] = multi_gpu
    settings = _normalize(settings)
    size = _validate_size(size)
    info = enumerate_gpus()
    resolved = resolve(settings, info, gl_available=gl_available, size=size)

    cpu_ms, cpu_runs = _cpu_matmul_ms(size)
    result: dict[str, Any] = {
        "size": size,
        "runs": cpu_runs,
        "cpu_ms": round(cpu_ms, 3),
        "cpu_gflops": round(2.0 * size ** 3 / (cpu_ms / 1000.0) / 1e9, 3),
        "requested": resolved["requested"],
        "effective": resolved["compute"],
        "reasons": resolved["reasons"],
        "reason_texts": resolved["reason_texts"],
        "scope": COMPUTE_SCOPE,
        "wired": False,
        "ok": True,
        "accelerated": False,
    }
    if resolved["compute"] != "cuda":
        result["note"] = "未启用 CUDA，本次只测到 CPU 基准（CUDA 仅用于自检，不参与设计计算）"
        return result
    try:
        gpu_ms, gpu_runs, engine, verification, timings = _cuda_matmul_ms(
            size, int(resolved["cuda_ordinal"]), bool(resolved["multi_gpu"]),
            info.get("devices", []))
    except Exception as exc:  # noqa: BLE001
        message = f"CUDA 基准失败：{exc}"
        if "非有限值" in str(exc):
            _trip_breaker(message)
        _set_last_error(message)
        result["ok"] = False
        result["note"] = message
        return result
    passed = bool(verification.get("allclose")) and bool(verification.get("shape_ok"))
    result.update({
        "runs": gpu_runs,
        "cuda_ms": round(gpu_ms, 3),
        "cuda_gflops": round(2.0 * size ** 3 / (gpu_ms / 1000.0) / 1e9, 3),
        "engine": engine,
        "speedup": round(cpu_ms / gpu_ms, 2) if gpu_ms > 0 else None,
        "accelerated": True,
        "verification": verification,
        "timings": timings,
        "dtype": verification.get("dtype"),
        "shape_ok": verification.get("shape_ok"),
        "allclose": verification.get("allclose"),
        "max_abs_diff": verification.get("max_abs_diff"),
    })
    if not passed:
        result["ok"] = False
        result["note"] = (verification.get("note")
                          or "CUDA 结果与 CPU 参考值不一致，已标记自检失败")
    return result

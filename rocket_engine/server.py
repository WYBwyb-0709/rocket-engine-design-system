# -*- coding: utf-8 -*-
"""本地 Web API：把 design.py 的计算能力暴露给 webui/。

设计原则：
* 只监听 127.0.0.1，由 launch.py 注入一次性 token；
* 计算任务在后台线程中执行，前端轮询 /api/jobs/{id}；
* 同一时间只允许一个重任务，避免多份布尔运算互相抢内存；
* design.py 不做任何修改。
"""
from __future__ import annotations

import atexit
import base64
import io
import json
import math
import os
import secrets
import shutil
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

import accel
import design
import render_backend
import report
from components import design_components
from design import (
    COOLANT_PROPS, DEFAULT_LAYER_HEIGHT, DEFAULT_LINER_THICKNESS,
    DEFAULT_MACHINING_ALLOWANCE, DEFAULT_OVERHANG_ANGLE, DEFAULT_SAFETY_FACTOR,
    FUEL_TYPES, HARD_MIN_CHANNEL, HARD_MIN_CHANNEL_RADIUS, HARD_MIN_WALL,
    HEAT_LOAD_FACTOR, MATERIALS, OXIDIZER_TYPES,
    build_engine, design_chamber, design_cooling, design_optimization,
    export_for_printing, get_material, load_project as load_project_file,
    multi_material_design, parameter_scan, performance_curves,
    save_project as save_project_file, sensitivity_analysis, stress_analysis,
    thickness_design,
)

APP_VERSION = "19.0"
BASE_DIR = Path(__file__).resolve().parent
WEBUI_DIR = BASE_DIR / "webui"
TEMP_DIR = Path(tempfile.mkdtemp(prefix="rocket_web_"))


def _cleanup_temp_dirs(max_age_days: float = 7.0) -> int:
    """清理历史进程遗留的 rocket_web_* 临时目录（仅删除超过阈值的）。"""
    root = Path(tempfile.gettempdir())
    cutoff = time.time() - max_age_days * 86400.0
    removed = 0
    try:
        entries = list(root.glob("rocket_web_*"))
    except OSError:
        return 0
    for entry in entries:
        if entry == TEMP_DIR:
            continue
        try:
            if entry.is_dir() and entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


_cleanup_temp_dirs()
atexit.register(lambda: shutil.rmtree(TEMP_DIR, ignore_errors=True))

MATERIAL_STORE = Path(os.path.expanduser("~/rocket_materials_v19.json"))
THEME_STORE = Path(os.path.expanduser("~/rocket_theme_v19.json"))

# 云端部署：数据目录、项目上传上限、跨域来源均可通过环境变量覆盖。
DATA_DIR = Path(os.environ.get("ROCKET_DATA_DIR", "~")).expanduser()
try:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MATERIAL_STORE = DATA_DIR / "rocket_materials_v19.json"
    THEME_STORE = DATA_DIR / "rocket_theme_v19.json"
except OSError:
    # 目录不可写时保持用户主目录默认值，避免服务启动失败。
    pass

MAX_PROJECT_BYTES = int(float(os.environ.get("ROCKET_MAX_PROJECT_MB", "300")) * 1024 * 1024)
CORS_ORIGINS = [item.strip() for item in os.environ.get("ROCKET_CORS_ORIGINS", "").split(",")
                if item.strip()]

PRECISION_RES = {"低": 30, "中": 45, "高": 60}
NOZZLE_TYPES = ["钟形", "气尖式"]
CHANNEL_SHAPES = ["矩形", "圆形", "梯形"]
HEAT_TREATMENTS = ["固溶+时效", "打印态", "固溶", "时效"]
ENGINE_CYCLES = ["自动", "燃气发生器", "分级燃烧", "膨胀循环"]
DEFAULT_THEME = {"hue": 260.0, "sat": 100.0, "light": 73.5}


def _liner_default() -> str:
    return f"{DEFAULT_LINER_THICKNESS * 1000:g}"


PRESETS: dict[str, dict[str, Any]] = {
    "热试车默认": {
        "thrust": "100", "pc": "6.0", "mr": "3.4", "sf": f"{DEFAULT_SAFETY_FACTOR:g}",
        "channel_factor": "0.8", "coils": "4", "pipe_length": "0.10",
        "N_init": "120", "v_design": "10.0", "liner": _liner_default(),
        "material": "Inconel718_HT", "coolant": "甲烷", "nozzle": "钟形",
        "channel_shape": "矩形", "add_support": True, "add_flanges": True,
        "add_igniter": True, "add_sensor": True, "add_seal": True,
        "multi_material": True, "fuel": "甲烷", "oxidizer": "液氧",
        "inner_material": "铜合金_GRCop84", "outer_material": "Inconel718_HT",
        "precision": "高", "sea_level": True, "heat_treatment": "固溶+时效",
        "layer_height": "0.04", "overhang": "45", "machining": "0.5",
        "pipe_factor": "0.6", "pipe_inner": "0.5", "inj_radius": "0.9",
        "inj_thick": "0.005", "hole_radius": "0.0015", "hole_pattern": "1x6x12",
        "segments": "30", "merge_injector": False, "engine_cycle": "自动", "burn_time": "120",
    },
    "真空性能": {
        "thrust": "100", "pc": "5.0", "mr": "3.2", "sf": "5.0",
        "channel_factor": "0.7", "coils": "3", "pipe_length": "0.08",
        "N_init": "100", "v_design": "12.0", "liner": _liner_default(),
        "material": "Inconel718_HT", "coolant": "甲烷", "nozzle": "钟形",
        "channel_shape": "矩形", "add_support": True, "add_flanges": True,
        "add_igniter": True, "add_sensor": True, "add_seal": True,
        "multi_material": True, "fuel": "甲烷", "oxidizer": "液氧",
        "inner_material": "铜合金_GRCop84", "outer_material": "Inconel718_HT",
        "precision": "高", "sea_level": False, "heat_treatment": "固溶+时效",
        "layer_height": "0.04", "overhang": "45", "machining": "0.5",
        "pipe_factor": "0.6", "pipe_inner": "0.5", "inj_radius": "0.9",
        "inj_thick": "0.005", "hole_radius": "0.0015", "hole_pattern": "1x6x12",
        "segments": "30", "merge_injector": False, "engine_cycle": "自动", "burn_time": "120",
    },
    "轻量化": {
        "thrust": "50", "pc": "4.0", "mr": "3.0", "sf": "4.0",
        "channel_factor": "0.6", "coils": "2", "pipe_length": "0.06",
        "N_init": "80", "v_design": "15.0", "liner": "1.0",
        "material": "Inconel718_HT", "coolant": "甲烷", "nozzle": "钟形",
        "channel_shape": "矩形", "add_support": True, "add_flanges": False,
        "add_igniter": True, "add_sensor": False, "add_seal": False,
        "multi_material": False, "fuel": "甲烷", "oxidizer": "液氧",
        "inner_material": "铜合金_GRCop84", "outer_material": "Inconel718_HT",
        "precision": "低", "sea_level": True, "heat_treatment": "固溶+时效",
        "layer_height": "0.06", "overhang": "45", "machining": "0.5",
        "pipe_factor": "0.6", "pipe_inner": "0.5", "inj_radius": "0.9",
        "inj_thick": "0.005", "hole_radius": "0.0015", "hole_pattern": "1x6x12",
        "segments": "24", "merge_injector": False, "engine_cycle": "自动", "burn_time": "120",
    },
}
DEFAULT_VALUES = dict(PRESETS["热试车默认"])

BOOL_FIELDS = {
    "add_support", "add_flanges", "add_igniter", "add_sensor", "add_seal",
    "merge_injector", "multi_material", "sea_level",
}
INT_FIELDS = {"coils", "N_init", "segments"}

# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

def bool_value(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "y", "是", "on")
    if isinstance(value, (int, float)):
        return value != 0
    return default


def float_value(value: Any, default: float) -> float:
    try:
        text = str(value).strip()
        return float(text) if text else float(default)
    except Exception:
        return float(default)


def int_value(value: Any, default: int) -> int:
    try:
        text = str(value).strip()
        return int(float(text)) if text else int(default)
    except Exception:
        return int(default)


def _clamp_theme(raw: Any) -> dict[str, float]:
    """把主题输入限制在可见区间：色相 0–360、饱和 0–100%、亮度 30–92%。"""
    data = raw if isinstance(raw, dict) else {}
    theme: dict[str, float] = {}
    for key, limits in (("hue", (0.0, 360.0)), ("sat", (0.0, 100.0)), ("light", (30.0, 92.0))):
        try:
            value = float(data.get(key, DEFAULT_THEME[key]))
        except (TypeError, ValueError):
            value = float(DEFAULT_THEME[key])
        theme[key] = round(min(max(value, limits[0]), limits[1]), 1)
    return theme


def load_theme() -> dict[str, float]:
    theme = dict(DEFAULT_THEME)
    try:
        stored = json.loads(THEME_STORE.read_text(encoding="utf-8"))
        if isinstance(stored, dict):
            theme.update({key: stored[key] for key in DEFAULT_THEME if key in stored})
    except (OSError, ValueError):
        pass
    return _clamp_theme(theme)


def json_safe(value: Any) -> Any:
    """递归转换 numpy / tuple / set，保证 JSON 可序列化。"""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, np.ndarray):
        return [json_safe(item) for item in value.tolist()]
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(item) for item in value]
    try:
        if hasattr(value, "item"):
            return json_safe(value.item())
    except Exception:
        pass
    return str(value)


def normalize_values(raw: Any) -> dict[str, Any]:
    values = dict(DEFAULT_VALUES)
    if isinstance(raw, dict):
        for key, item in raw.items():
            if key in values or key in BOOL_FIELDS:
                values[key] = item
    for key in BOOL_FIELDS:
        values[key] = bool_value(values.get(key), bool(DEFAULT_VALUES.get(key, False)))
    return values


def resolve_material(values: dict[str, Any]) -> str:
    key = str(values.get("material", "自动推荐"))
    if key == "自动推荐" or key not in MATERIALS:
        return "Inconel718_HT"
    return key


def build_user_params(values: dict[str, Any]) -> dict[str, Any]:
    return {
        "sf": float_value(values.get("sf"), DEFAULT_SAFETY_FACTOR),
        "channel_radius_factor": float_value(values.get("channel_factor"), 0.8),
        "pipe_radius_factor": float_value(values.get("pipe_factor"), 0.6),
        "pipe_inner_radius_factor": float_value(values.get("pipe_inner"), 0.5),
        "pipe_length": float_value(values.get("pipe_length"), 0.10),
        "injector_radius_frac": float_value(values.get("inj_radius"), 0.9),
        "injector_thick": float_value(values.get("inj_thick"), 0.005),
        "hole_radius": float_value(values.get("hole_radius"), 0.0015),
        "hole_pattern": "".join(str(values.get("hole_pattern", "1x6x12")).split()),
        "segments_per_turn": int_value(values.get("segments"), 30),
        "N_init": int_value(values.get("N_init"), 120),
        "coils": int_value(values.get("coils"), 4),
        "v_design": float_value(values.get("v_design"), 10.0),
        "add_flanges": bool_value(values.get("add_flanges"), True),
        "add_igniter": bool_value(values.get("add_igniter"), True),
        "add_sensor": bool_value(values.get("add_sensor"), True),
        "add_seal": bool_value(values.get("add_seal"), True),
        "merge_injector": bool_value(values.get("merge_injector"), False),
        "multi_material": bool_value(values.get("multi_material"), True),
    }


def build_print_settings(values: dict[str, Any]) -> dict[str, Any]:
    liner_mm = float_value(values.get("liner"), DEFAULT_LINER_THICKNESS * 1000.0)
    return {
        "layer_height": float_value(values.get("layer_height"), 40.0) / 1000.0,
        "overhang_angle": float_value(values.get("overhang"), DEFAULT_OVERHANG_ANGLE),
        "machining_allowance": float_value(
            values.get("machining"), DEFAULT_MACHINING_ALLOWANCE * 1000.0) / 1000.0,
        "add_support": bool_value(values.get("add_support"), True),
        "heat_treatment": str(values.get("heat_treatment", "固溶+时效")),
        "channel_shape": str(values.get("channel_shape", "矩形")),
        "liner_thickness": max(liner_mm / 1000.0, 0.0004),
    }


# ---------------------------------------------------------------------------
# 自定义材料
# ---------------------------------------------------------------------------
CUSTOM_MATERIALS: dict[str, dict[str, Any]] = {}


def register_custom_material(name: str, spec: dict[str, Any]) -> str:
    yield_pa = float(spec.get("yield_strength", 500e6))
    cond = float(spec.get("thermal_cond", 30.0))
    density = float(spec.get("density", 8000.0))
    material = {
        "name": spec.get("name", name),
        "density": density,
        "thermal_cond": lambda T, value=cond: float(value),
        "yield_strength": lambda T, value=yield_pa: float(value),
        "heat_treatment": spec.get("heat_treatment", "用户定义"),
        "min_wall": float(spec.get("min_wall", 0.003)),
        "min_channel": float(spec.get("min_channel", 0.001)),
        "printable": True,
        "max_temp": float(spec.get("max_temp", 850.0)),
        "youngs_modulus": float(spec.get("youngs_modulus", 200e9)),
        "thermal_expansion": float(spec.get("thermal_expansion", 1.2e-5)),
        "poisson": float(spec.get("poisson", 0.3)),
        "composition": spec.get("composition", {}),
    }
    MATERIALS[name] = material
    CUSTOM_MATERIALS[name] = {
        "name": material["name"], "density": density,
        "yield_strength": yield_pa, "thermal_cond": cond,
        "min_wall": material["min_wall"], "min_channel": material["min_channel"],
        "max_temp": material["max_temp"],
        "youngs_modulus": material["youngs_modulus"],
        "thermal_expansion": material["thermal_expansion"],
        "poisson": material["poisson"],
        "composition": material["composition"],
        "heat_treatment": material["heat_treatment"],
    }
    return name


def load_custom_materials() -> None:
    if not MATERIAL_STORE.exists():
        return
    try:
        data = json.loads(MATERIAL_STORE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return
        for name, spec in data.items():
            try:
                register_custom_material(str(name), spec)
            except Exception:
                continue
    except Exception:
        pass


def save_custom_materials() -> None:
    try:
        MATERIAL_STORE.write_text(
            json.dumps(CUSTOM_MATERIALS, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except Exception:
        pass


def materials_payload() -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key, material in MATERIALS.items():
        try:
            cond = float(material["thermal_cond"](300.0))
        except Exception:
            cond = 0.0
        try:
            yield_pa = float(material["yield_strength"](300.0))
        except Exception:
            yield_pa = 0.0
        payload[key] = {
            "key": key,
            "name": material.get("name", key),
            "density": float(material.get("density", 0.0) or 0.0),
            "yield_mpa": yield_pa / 1e6,
            "thermal_cond": cond,
            "min_wall": float(material.get("min_wall", HARD_MIN_WALL) or HARD_MIN_WALL),
            "min_channel": float(material.get("min_channel", HARD_MIN_CHANNEL) or HARD_MIN_CHANNEL),
            "printable": bool(material.get("printable", True)),
            "heat_treatment": material.get("heat_treatment", ""),
            "custom": key in CUSTOM_MATERIALS,
        }
    return payload


# ---------------------------------------------------------------------------
# 状态与任务
# ---------------------------------------------------------------------------
STATE_LOCK = threading.RLock()
JOBS: dict[str, "Job"] = {}
ACTIVE_JOB: "Job | None" = None


class Job:
    def __init__(self, kind: str):
        self.id = secrets.token_hex(8)
        self.kind = kind
        self.status = "running"
        self.progress = 0.0
        self.step = ""
        self.logs: list[dict[str, str]] = []
        self.result: Any = None
        self.error: str | None = None
        self.cancel = threading.Event()
        self.started = time.time()
        self.ended: float | None = None

    def log(self, message: Any, level: str = "INFO") -> None:
        entry = {
            "time": time.strftime("%H:%M:%S"),
            "level": level,
            "msg": str(message),
        }
        with STATE_LOCK:
            self.logs.append(entry)
            if len(self.logs) > 4000:
                del self.logs[:1200]

    def update(self, percent: float, step: str = "") -> None:
        with STATE_LOCK:
            self.progress = max(0.0, min(float(percent), 100.0))
            if step:
                self.step = str(step)

    def snapshot(self, log_from: int = 0) -> dict[str, Any]:
        with STATE_LOCK:
            logs = self.logs[log_from:] if log_from > 0 else list(self.logs)
            return {
                "id": self.id,
                "kind": self.kind,
                "status": self.status,
                "progress": round(self.progress, 2),
                "step": self.step,
                "logs": list(logs),
                "log_count": len(self.logs),
                "result": json_safe(self.result) if self.status == "done" else None,
                "error": self.error,
            }


class AppState:
    def __init__(self) -> None:
        self.design_result: dict[str, Any] | None = None
        self.last_design: dict[str, Any] | None = None
        self.chamber_mesh = None
        self.injector_mesh = None
        self.ui_state: dict[str, Any] = dict(DEFAULT_VALUES)
        self.scan_results: list[dict[str, Any]] | None = None
        self.mesh_generation = 0
        self.mesh_cache: dict[str, Path] = {}

    def set_design(self, design_result, last_design, chamber_mesh, injector_mesh,
                   ui_state) -> None:
        with STATE_LOCK:
            self.design_result = design_result
            self.last_design = last_design
            self.chamber_mesh = chamber_mesh
            self.injector_mesh = injector_mesh
            self.ui_state = dict(ui_state or DEFAULT_VALUES)
            self.mesh_generation += 1
            self.mesh_cache.clear()

    def clear_meshes(self) -> None:
        with STATE_LOCK:
            self.mesh_generation += 1
            self.mesh_cache.clear()

    def has_mesh(self, kind: str) -> bool:
        mesh = self.chamber_mesh if kind == "chamber" else self.injector_mesh
        try:
            return mesh is not None and len(mesh.vertices) > 0
        except Exception:
            return False

    def mesh_path(self, kind: str) -> Path:
        with STATE_LOCK:
            if kind in self.mesh_cache and self.mesh_cache[kind].exists():
                return self.mesh_cache[kind]
            mesh = self.chamber_mesh if kind == "chamber" else self.injector_mesh
            if mesh is None or len(mesh.vertices) == 0:
                raise HTTPException(404, "模型不存在")
            path = TEMP_DIR / f"mesh_{self.mesh_generation}_{kind}.glb"
            design.export_glb(mesh, str(path))
            self.mesh_cache[kind] = path
            return path

    def preview_path(self, kind: str, size: int = 960) -> Path:
        """软件渲染预览图（WebGL 不可用时的回退路径），按网格代数缓存。

        锁内只查缓存；渲染在锁外进行，避免 2–4 s 的逐面绘制阻塞其它接口。
        """
        key = f"preview_{kind}_{size}"
        with STATE_LOCK:
            cached = self.mesh_cache.get(key)
            if cached and cached.exists():
                return cached
            mesh = self.chamber_mesh if kind == "chamber" else self.injector_mesh
            if mesh is None or len(mesh.vertices) == 0:
                raise HTTPException(404, "模型不存在")
            generation = self.mesh_generation
            path = TEMP_DIR / f"preview_{generation}_{kind}_{size}.png"
        render_backend.render_mesh_png(mesh, path, size=size)
        with STATE_LOCK:
            if self.mesh_generation == generation:
                self.mesh_cache[key] = path
        return path


STATE = AppState()
load_custom_materials()


def friendly_error(exc: Exception) -> str:
    """把常见底层异常转成可执行的中文提示，避免界面直接显示英文错误。"""
    text = str(exc).strip()
    lowered = text.lower()
    if isinstance(exc, MemoryError) or "memoryerror" in lowered:
        return "内存不足：请降低网格精度，或减少螺旋圈数与每圈分段数后重试"
    if "no module named" in lowered and ("manifold" in lowered or "trimesh" in lowered):
        return "缺少几何依赖：请安装 manifold3d / trimesh 后重试"
    if isinstance(exc, PermissionError):
        return "临时文件写入被拒绝：请检查磁盘权限或安全软件"
    if isinstance(exc, OSError) and "no space" in lowered:
        return "磁盘空间不足：请清理临时目录后重试"
    return text or exc.__class__.__name__


def remember_values(values: dict[str, Any]) -> None:
    """任务启动时记住当前参数，重启界面后可恢复（不仅限完整设计）。"""
    with STATE_LOCK:
        STATE.ui_state = dict(values)


def start_job(kind: str, worker) -> Job:
    global ACTIVE_JOB
    with STATE_LOCK:
        if ACTIVE_JOB is not None and ACTIVE_JOB.status == "running":
            raise HTTPException(409, "已有任务正在运行，请等待完成或取消")
        job = Job(kind)
        JOBS[job.id] = job
        ACTIVE_JOB = job
        if len(JOBS) > 30:
            for stale in list(JOBS)[:-20]:
                JOBS.pop(stale, None)

    def runner() -> None:
        global ACTIVE_JOB
        try:
            worker(job)
            with STATE_LOCK:
                if job.cancel.is_set():
                    job.status = "cancelled"
                else:
                    job.status = "done"
                    job.progress = 100.0
        except Exception as exc:  # noqa: BLE001
            cancelled = "取消" in str(exc)
            with STATE_LOCK:
                job.status = "cancelled" if cancelled else "error"
                job.error = None if cancelled else friendly_error(exc)
                if cancelled:
                    job.log("任务已取消", "WARNING")
                else:
                    job.log(f"错误: {job.error}", "ERROR")
                    job.log(traceback.format_exc(), "ERROR")
        finally:
            with STATE_LOCK:
                job.ended = time.time()
                if ACTIVE_JOB is job:
                    ACTIVE_JOB = None

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    return job


# ---------------------------------------------------------------------------
# 计算任务
# ---------------------------------------------------------------------------

def worker_design(job: Job, raw_values: dict[str, Any]) -> None:
    values = normalize_values(raw_values)
    thrust = float_value(values.get("thrust"), 100.0) * 1000.0
    pc = float_value(values.get("pc"), 6.0) * 1e6
    mr = float_value(values.get("mr"), 3.4)
    if thrust <= 0:
        raise ValueError("推力必须大于 0")
    if pc <= 0 or mr <= 0:
        raise ValueError("室压与混合比必须大于 0")
    user_params = build_user_params(values)
    print_settings = build_print_settings(values)
    pattern = user_params.get("hole_pattern", "")
    if pattern:
        parts = pattern.lower().split("x")
        if not parts or not all(part.isdigit() and int(part) >= 0 for part in parts):
            raise ValueError("孔分布格式错误，应为 数字x数字x...，例如 1x6x12")

    material = resolve_material(values)
    coolant = str(values.get("coolant", "甲烷"))
    nozzle = str(values.get("nozzle", "钟形"))
    sea_level = bool_value(values.get("sea_level"), True)
    fuel = str(values.get("fuel", "甲烷"))
    oxidizer = str(values.get("oxidizer", "液氧"))
    inner_material = str(values.get("inner_material", "铜合金_GRCop84"))
    outer_material = str(values.get("outer_material", "Inconel718_HT"))
    precision = str(values.get("precision", "高"))
    res = PRECISION_RES.get(precision, 60)

    with STATE_LOCK:
        STATE.ui_state = dict(values)

    job.update(2, "热力学计算")
    job.log("设计启动...")
    job.log(f"推进剂: {fuel} / {oxidizer}；材料: "
            f"{MATERIALS.get(material, {}).get('name', material)}")
    chamber = design_chamber(
        pc, thrust, mr, sea_level=sea_level, nozzle_type=nozzle,
        fuel_type=fuel, oxidizer_type=oxidizer)
    if chamber.get("chem_warning"):
        job.log(f"热力学警告: {chamber['chem_warning']}", "WARNING")
    job.log(f"燃烧室: Tc={chamber['Tc']:.0f} K, Isp={chamber['Isp']:.1f} s, "
            f"c*={chamber['c_star']:.1f} m/s, 面积比={chamber['ar_e']:.1f}")

    job.update(6, "冷却设计")
    job.log("冷却设计...")
    multi = bool(user_params.get("multi_material", False))
    liner_material = inner_material if multi else material
    cooling = design_cooling(
        chamber, material, coolant=coolant,
        N_init=user_params["N_init"], coils=user_params["coils"],
        v_design=user_params["v_design"], print_settings=print_settings,
        heat_load_factor=HEAT_LOAD_FACTOR, liner_material=liner_material)
    job.log(f"冷却: N={cooling['N']}, 通道 "
            f"{cooling['h'] * 1000:.2f}×{cooling['w'] * 1000:.2f} mm, "
            f"流速 {cooling['v_actual']:.1f} m/s")
    job.log(f"热壁温度 {cooling['T_wall_est']:.0f} K, "
            f"冷却压降 {cooling['dp_MPa'] * 1000:.1f} kPa, Re={cooling['Re']:.0f}")
    for warning in cooling.get("warnings", []):
        job.log(str(warning), "WARNING")

    job.update(9, "壁厚计算")
    job.log("壁厚计算...")
    if multi:
        t_wall = multi_material_design(
            chamber, inner_material, outer_material, SF=user_params["sf"])
        t_wall_total = float(t_wall["total"])
        job.log(f"多材料壁厚: 内层 {t_wall['inner'] * 1000:.2f} mm, "
                f"外层 {t_wall['outer'] * 1000:.2f} mm, "
                f"总厚 {t_wall_total * 1000:.2f} mm")
    else:
        t_wall = thickness_design(
            chamber, material, SF=user_params["sf"],
            T_wall=min(float(cooling["T_wall_est"]), 900.0))
        t_wall_total = float(t_wall["cylindrical"])
        job.log(f"壁厚: 圆柱段 {t_wall['cylindrical'] * 1000:.2f} mm, "
                f"喉部 {t_wall['throat'] * 1000:.2f} mm")

    job.update(11, "部件构成")
    job.log("生成整机部件清单...")
    component_result = design_components(
        chamber, cooling, t_wall,
        material=outer_material if multi else material,
        liner_material=inner_material if multi else None,
        fuel=fuel, oxidizer=oxidizer, coolant=coolant,
        cycle=str(values.get("engine_cycle", "自动")),
        burn_time=float_value(values.get("burn_time"), 120.0),
        user_params=user_params)
    comp_summary = component_result["summary"]
    job.log(f"循环方式: {component_result['cycle']['name']}；"
            f"发动机干重 {comp_summary['engine_dry_mass_kg']:.1f} kg，"
            f"部件 {comp_summary['component_count']} 项")
    for item in component_result["checks"]:
        if item["status"] != "pass":
            job.log(f"闭环校验[{item['name']}] {item['status']}: {item['detail']}", "WARNING")

    job.update(12, "几何生成")
    job.log("几何生成...")

    def progress_cb(pct: float, msg: str = "") -> None:
        if job.cancel.is_set():
            raise RuntimeError("设计已取消")
        job.update(12 + float(pct) * 0.86, msg or "几何生成")
        if msg:
            job.log(msg, "WARNING")

    params = {"chamber": chamber, "t_wall": t_wall, "cooling": cooling}
    chamber_mesh, injector_mesh, print_warnings = build_engine(
        params, progress_cb=progress_cb, res=res, user_params=user_params,
        print_settings=print_settings, cancel_flag=job.cancel)
    if job.cancel.is_set():
        raise RuntimeError("设计已取消")

    job.update(99, "整理结果")
    job.log("几何生成完成")

    design_result = dict(chamber)
    design_result.update({
        "thrust": thrust,
        "t_wall": t_wall_total,
        "N": cooling["N"],
        "T_out": cooling["T_out"],
        "q_wall": cooling["q_wall"],
        "dp": cooling["dp"],
        "dp_MPa": cooling["dp_MPa"],
        "T_wall_est": cooling["T_wall_est"],
        "T_wall_gas": cooling.get("T_wall_gas", cooling["T_wall_est"]),
        "T_wall_cool": cooling.get("T_wall_cool", cooling["T_in"]),
        "t_liner": cooling.get("t_liner", 0.0015),
        "liner_material": cooling.get("liner_material", ""),
        "fuel": fuel, "oxidizer": oxidizer, "material": material,
        "cycle": component_result["cycle"],
        "components": component_result["components"],
        "component_summary": component_result["summary"],
        "component_checks": component_result["checks"],
        "flows": component_result["flows"],
        "pressure_budget": component_result["pressure_budget"],
        "component_notes": component_result["notes"],
        "warnings": list(cooling.get("warnings", [])) + list(print_warnings),
    })
    last_design = {
        "chamber": chamber, "cooling": cooling, "t_wall": t_wall,
        "user_params": user_params, "print_settings": print_settings,
        "material": material, "material_choice": material,
        "liner_material": liner_material,
        "components": component_result,
    }
    STATE.set_design(design_result, last_design, chamber_mesh, injector_mesh, values)
    if print_warnings:
        job.log("打印性提示: " + "; ".join(print_warnings), "WARNING")
    job.result = {
        "design": json_safe(design_result),
        "has_mesh": True,
        "has_injector": bool(
            injector_mesh is not None and len(injector_mesh.vertices) > 0),
        "warnings": [str(item) for item in design_result.get("warnings", [])],
        "summary": {
            "thrust_kN": thrust / 1000.0,
            "Isp": design_result.get("Isp", 0.0),
            "Pc_MPa": pc / 1e6,
            "Dt_mm": float(design_result.get("Dt", 0.0)) * 1000.0,
            "t_wall_mm": t_wall_total * 1000.0,
            "N": int(cooling.get("N", 0)),
            "T_wall_K": float(design_result.get("T_wall_est", 0.0)),
            "dp_kPa": float(cooling.get("dp", 0.0)) / 1000.0,
        },
        "cycle": json_safe(component_result["cycle"]),
        "components": json_safe(component_result["components"]),
        "component_summary": json_safe(component_result["summary"]),
        "component_checks": json_safe(component_result["checks"]),
        "flows": json_safe(component_result["flows"]),
        "pressure_budget": json_safe(component_result["pressure_budget"]),
    }
    job.update(100, "设计完成")
    job.log("设计完成，可预览或导出")


def worker_estimate(job: Job, raw_values: dict[str, Any]) -> None:
    values = normalize_values(raw_values)
    thrust = float_value(values.get("thrust"), 100.0) * 1000.0
    pc = float_value(values.get("pc"), 6.0) * 1e6
    mr = float_value(values.get("mr"), 3.4)
    if thrust <= 0 or pc <= 0 or mr <= 0:
        raise ValueError("推力、室压与混合比必须大于 0")
    remember_values(values)
    material = resolve_material(values)
    coolant = str(values.get("coolant", "甲烷"))
    fuel = str(values.get("fuel", "甲烷"))
    oxidizer = str(values.get("oxidizer", "液氧"))
    print_settings = {"liner_thickness": build_print_settings(values)["liner_thickness"]}
    job.update(20, "热力学计算")
    job.log("快速估算...")
    chamber = design_chamber(
        pc, thrust, mr, sea_level=bool_value(values.get("sea_level"), True),
        nozzle_type=str(values.get("nozzle", "钟形")),
        fuel_type=fuel, oxidizer_type=oxidizer)
    job.update(60, "冷却估算")
    cooling = design_cooling(
        chamber, material, coolant=coolant,
        N_init=int_value(values.get("N_init"), 120),
        coils=int_value(values.get("coils"), 2),
        v_design=float_value(values.get("v_design"), 10.0),
        print_settings=print_settings)
    warnings = list(cooling.get("warnings", []))
    chem_warning = chamber.get("chem_warning")
    job.update(80, "部件构成")
    component_result = design_components(
        chamber, cooling, None,
        material=material, fuel=fuel, oxidizer=oxidizer, coolant=coolant,
        cycle=str(values.get("engine_cycle", "自动")),
        burn_time=float_value(values.get("burn_time"), 120.0),
        user_params=build_user_params(values))
    job.result = {
        "chamber": json_safe(chamber),
        "cooling": json_safe({
            "N": cooling.get("N"),
            "h_mm": float(cooling.get("h", 0.0)) * 1000.0,
            "w_mm": float(cooling.get("w", 0.0)) * 1000.0,
            "T_wall_est": cooling.get("T_wall_est"),
            "dp_kPa": float(cooling.get("dp", 0.0)) / 1000.0,
            "v_actual": cooling.get("v_actual"),
            "Re": cooling.get("Re"),
        }),
        "material": MATERIALS.get(material, {}).get("name", material),
        "coolant": coolant,
        "fuel": fuel,
        "oxidizer": oxidizer,
        "warnings": warnings,
        "chem_warning": chem_warning,
        "cycle": json_safe(component_result["cycle"]),
        "components": json_safe(component_result["components"]),
        "component_summary": json_safe(component_result["summary"]),
        "component_checks": json_safe(component_result["checks"]),
    }
    job.log(f"估算: Isp={chamber['Isp']:.1f}s, "
            f"热壁={cooling['T_wall_est']:.0f}K, "
            f"压降={cooling['dp_MPa'] * 1000:.0f}kPa")
    job.update(100, "估算完成")


def worker_scan(job: Job, body: dict[str, Any]) -> None:
    values = normalize_values(body.get("values", {}))
    remember_values(values)
    thrust = float_value(values.get("thrust"), 100.0) * 1000.0
    if thrust <= 0:
        raise ValueError("推力必须为正数")
    pc_min = float_value(body.get("pc_min"), 4.0)
    pc_max = float_value(body.get("pc_max"), 10.0)
    mr_min = float_value(body.get("mr_min"), 2.8)
    mr_max = float_value(body.get("mr_max"), 4.0)
    steps = max(2, min(int_value(body.get("steps"), 8), 20))
    if pc_max <= pc_min or mr_max <= mr_min:
        raise ValueError("最大值必须大于最小值")
    job.log(f"开始参数扫描: Pc {pc_min}-{pc_max} MPa, "
            f"MR {mr_min}-{mr_max}, {steps}×{steps}")
    last = [0.0]

    def progress_cb(pct: float) -> None:
        if pct - last[0] >= 1.0 or pct >= 100.0:
            last[0] = pct
            job.update(pct, f"扫描 {pct:.1f}%")

    results = parameter_scan(
        thrust, {"Pc": (pc_min * 1e6, pc_max * 1e6), "mr": (mr_min, mr_max)},
        steps, callback=progress_cb,
        fuel_type=str(values.get("fuel", "甲烷")),
        oxidizer_type=str(values.get("oxidizer", "液氧")),
        material=resolve_material(values),
        coolant=str(values.get("coolant", "甲烷")),
        sea_level=bool_value(values.get("sea_level"), True),
        nozzle_type=str(values.get("nozzle", "钟形")))
    with STATE_LOCK:
        STATE.scan_results = results
    best = max(results, key=lambda item: item["Isp"]) if results else None
    job.result = {
        "points": json_safe(results),
        "best": json_safe(best),
        "count": len(results),
    }
    job.log(f"扫描完成，共 {len(results)} 个有效设计点")
    job.update(100, "扫描完成")


def worker_sensitivity(job: Job, raw_values: dict[str, Any]) -> None:
    values = normalize_values(raw_values)
    remember_values(values)
    thrust = float_value(values.get("thrust"), 100.0) * 1000.0
    pc = float_value(values.get("pc"), 6.0) * 1e6
    mr = float_value(values.get("mr"), 3.4)
    if thrust <= 0 or pc <= 0 or mr <= 0:
        raise ValueError("请检查推力 / 室压 / 混合比")
    job.log("运行敏感度分析...")
    results = sensitivity_analysis(
        thrust, pc, mr,
        fuel_type=str(values.get("fuel", "甲烷")),
        oxidizer_type=str(values.get("oxidizer", "液氧")))
    job.result = {"results": json_safe(results)}
    job.log("敏感度分析完成")
    job.update(100, "敏感度完成")


def worker_curves(job: Job, raw_values: dict[str, Any]) -> None:
    with STATE_LOCK:
        design_result = STATE.design_result
    if not design_result:
        raise ValueError("请先完成设计")
    job.log("计算性能曲线...")
    curves = performance_curves(design_result)
    job.result = {"points": json_safe(curves)}
    job.log("性能曲线完成")
    job.update(100, "曲线完成")


def worker_stress(job: Job, raw_values: dict[str, Any]) -> None:
    with STATE_LOCK:
        design_result = STATE.design_result
        last_design = STATE.last_design
        ui_state = dict(STATE.ui_state)
    if not design_result:
        raise ValueError("请先完成设计")
    values = normalize_values({**ui_state, **(raw_values or {})})
    material_key = resolve_material(values)
    material = get_material(material_key)
    liner_key = None
    if last_design and (last_design.get("user_params") or {}).get("multi_material"):
        liner_key = last_design.get("liner_material")
    t_wall = float(design_result.get("t_wall", HARD_MIN_WALL) or HARD_MIN_WALL)
    T_wall = float(design_result.get("T_wall_est", 800.0) or 800.0)
    job.log("应力分析...")
    stress = stress_analysis(design_result, t_wall, material,
                             T_wall=T_wall, liner_material=liner_key)
    if stress.get("error"):
        raise ValueError(f"计算失败: {stress['error']}")
    job.result = {
        "stress": json_safe(stress),
        "material": material.get("name", material_key),
        "t_wall_mm": t_wall * 1000.0,
    }
    job.log(f"应力分析完成: 安全裕度 {stress['margin']:.2f}")
    job.update(100, "应力完成")


def worker_optimize(job: Job, raw_values: dict[str, Any]) -> None:
    values = normalize_values(raw_values)
    remember_values(values)
    thrust = float_value(values.get("thrust"), 100.0) * 1000.0
    if thrust <= 0:
        raise ValueError("推力必须为正数")
    sea_level = bool_value(values.get("sea_level"), True)
    nozzle = str(values.get("nozzle", "钟形"))
    fuel = str(values.get("fuel", "甲烷"))
    oxidizer = str(values.get("oxidizer", "液氧"))
    job.update(2, "优化搜索")
    job.log("启动优化引擎（差分进化）...")

    def objective(x):
        pc_value, mr_value = float(x[0]), float(x[1])
        try:
            chamber = design_chamber(
                pc_value, thrust, mr_value, sea_level=sea_level,
                nozzle_type=nozzle, fuel_type=fuel, oxidizer_type=oxidizer)
            return -float(chamber["Isp"])
        except Exception:
            return 1e6

    result = design_optimization(objective, [(4e6, 10e6), (2.8, 4.0)],
                                 maxiter=20, popsize=6)
    success = bool(getattr(result, "success", False))
    if success:
        best_pc = float(result.x[0])
        best_mr = float(result.x[1])
        best_isp = -float(result.fun)
        job.log(f"优化完成: Pc={best_pc / 1e6:.2f} MPa, "
                f"MR={best_mr:.3f}, Isp={best_isp:.2f} s")
        job.result = {
            "success": True,
            "Pc_MPa": best_pc / 1e6,
            "mr": best_mr,
            "Isp": best_isp,
        }
    else:
        job.result = {"success": False}
        job.log("优化未收敛，请尝试调整参数范围", "WARNING")
    job.update(100, "优化完成")


# ---------------------------------------------------------------------------
# FastAPI
# ---------------------------------------------------------------------------
app = FastAPI(title="火箭发动机设计系统 API", version=APP_VERSION, docs_url=None,
              redoc_url=None)
TOKEN = (os.environ.get("ROCKET_TOKEN") or os.environ.get("RE_TOKEN") or "").strip()
CLOUD_MODE = bool_value(os.environ.get("ROCKET_CLOUD", ""), False)

# 云端：大响应（设计结果、日志、报告）压缩传输；可选跨域供独立前端调用。
app.add_middleware(GZipMiddleware, minimum_size=1024)
if CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


def _bearer_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return ""


@app.middleware("http")
async def token_guard(request: Request, call_next):
    # 健康检查供容器/负载均衡探活；其余路径必须携带 token。
    open_paths = ("/favicon.ico", "/api/health")
    if TOKEN and request.url.path not in open_paths:
        # 跨域预检不携带业务 token，交给 CORS 中间件响应。
        if CORS_ORIGINS and request.method == "OPTIONS":
            return await call_next(request)
        supplied = (request.query_params.get("token")
                    or request.cookies.get("re_token")
                    or _bearer_token(request))
        if supplied != TOKEN:
            return JSONResponse({"detail": "forbidden"}, status_code=403)
        response = await call_next(request)
        if request.query_params.get("token") == TOKEN:
            response.set_cookie("re_token", TOKEN, httponly=True, samesite="strict")
        return response
    return await call_next(request)


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "version": APP_VERSION,
        "platform": sys.platform,
        "cloud": CLOUD_MODE,
        "compute_scope": accel.COMPUTE_SCOPE,
    }


@app.get("/api/bootstrap")
def bootstrap():
    return json_safe({
        "version": APP_VERSION,
        "design_version": design.__version__,
        "cloud": CLOUD_MODE,
        "platform": sys.platform,
        "presets": PRESETS,
        "defaults": DEFAULT_VALUES,
        "materials": materials_payload(),
        "fuels": list(FUEL_TYPES.keys()),
        "oxidizers": list(OXIDIZER_TYPES.keys()),
        "coolants": list(COOLANT_PROPS.keys()),
        "nozzles": NOZZLE_TYPES,
        "channel_shapes": CHANNEL_SHAPES,
        "heat_treatments": HEAT_TREATMENTS,
        "engine_cycles": ENGINE_CYCLES,
        "theme": load_theme(),
        # 避免首屏同步跑 nvidia-smi：加速状态由前端二次拉取 /api/accel/status
        "accel": {"deferred": True, "compute_scope": accel.COMPUTE_SCOPE},
        "precision": PRECISION_RES,
        "limits": {
            "min_wall_mm": HARD_MIN_WALL * 1000.0,
            "min_channel_mm": HARD_MIN_CHANNEL * 1000.0,
            "min_channel_radius_mm": HARD_MIN_CHANNEL_RADIUS * 1000.0,
            "default_safety": DEFAULT_SAFETY_FACTOR,
        },
    })


@app.get("/api/state")
def state_snapshot():
    with STATE_LOCK:
        has_design = STATE.design_result is not None
        return json_safe({
            "has_design": has_design,
            "has_mesh": STATE.has_mesh("chamber"),
            "has_injector": STATE.has_mesh("injector"),
            "design": STATE.design_result if has_design else None,
            "ui_state": STATE.ui_state,
            "scan_count": len(STATE.scan_results or []),
            "materials": materials_payload(),
        })


@app.get("/api/materials")
def materials():
    return json_safe({"materials": materials_payload()})


@app.get("/api/settings/theme")
def get_theme():
    return json_safe({"theme": load_theme(), "default": DEFAULT_THEME})


@app.post("/api/settings/theme")
def save_theme(payload: dict[str, Any] = Body(...)):
    theme = _clamp_theme(payload.get("theme", payload))
    try:
        THEME_STORE.write_text(
            json.dumps(theme, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        raise HTTPException(500, f"无法保存主题配置: {exc}")
    return {"ok": True, "theme": theme}


@app.get("/api/settings/accel")
def get_accel_settings(gl: int | None = Query(None, description="前端 WebGL 可用性，1/0")):
    return json_safe(accel.status(gl_available=None if gl is None else bool(gl)))


@app.post("/api/settings/accel")
def save_accel_settings(payload: dict[str, Any] = Body(...)):
    raw = payload.get("settings", payload)
    try:
        settings = accel.save_settings(raw)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return json_safe({
        "ok": True,
        "settings": settings,
        "status": accel.status(gl_available=payload.get("gl_available")),
    })


@app.get("/api/accel/status")
def accel_status(gl: int | None = Query(None, description="前端 WebGL 可用性，1/0")):
    return json_safe(accel.status(gl_available=None if gl is None else bool(gl)))


@app.post("/api/accel/selftest")
def accel_selftest(payload: dict[str, Any] = Body(...)):
    device = payload.get("device")
    size = payload.get("size")
    try:
        result = accel.selftest(
            size=512 if size is None else size,
            backend=payload.get("backend"),
            device=None if device is None else device,
            multi_gpu=payload.get("multi_gpu"),
            gl_available=payload.get("gl_available"),
            device_uuid=payload.get("device_uuid"),
        )
    except ValueError as exc:
        raise HTTPException(422, f"加速自检参数非法: {exc}")
    except RuntimeError as exc:
        # 已知运行时故障（OOM / 设备不可用）保留原因，不当成服务端 500
        return json_safe({
            "ok": False,
            "note": f"加速自检失败：{exc}",
            "last_error": accel.last_error(),
            "breaker": accel.breaker_reason(),
        })
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"加速自检失败: {exc}")
    return json_safe(result)


@app.post("/api/material/custom")
def add_custom_material(payload: dict[str, Any] = Body(...)):
    composition_in = payload.get("composition") or {}
    if not isinstance(composition_in, dict) or not composition_in:
        raise HTTPException(400, "至少输入一种元素")
    composition = {}
    total = 0.0
    for element, raw in composition_in.items():
        try:
            value = float(raw)
        except Exception:
            continue
        if value > 0:
            composition[str(element)] = value / 100.0
            total += value
    if total <= 0:
        raise HTTPException(400, "至少输入一种元素")
    density = float_value(payload.get("density"), 0.0)
    yield_mpa = float_value(payload.get("yield_mpa"), 0.0)
    thermal_cond = float_value(payload.get("thermal_cond"), 0.0)
    if density <= 0 or yield_mpa <= 0 or thermal_cond <= 0:
        raise HTTPException(400, "密度 / 屈服强度 / 热导率必须大于 0")
    base = "自定义合金"
    name = base
    index = 2
    while name in MATERIALS:
        name = f"{base}_{index}"
        index += 1
    register_custom_material(name, {
        "name": name,
        "density": density,
        "yield_strength": yield_mpa * 1e6,
        "thermal_cond": thermal_cond,
        "composition": composition,
        "min_wall": 0.003,
        "min_channel": 0.001,
        "max_temp": 850.0,
        "youngs_modulus": 200e9,
        "thermal_expansion": 1.2e-5,
        "poisson": 0.3,
        "heat_treatment": "用户定义",
    })
    save_custom_materials()
    return json_safe({
        "key": name,
        "materials": materials_payload(),
        "density": density,
        "yield_mpa": yield_mpa,
        "thermal_cond": thermal_cond,
    })


def _job_or_404(job_id: str) -> Job:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")
    return job


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str, log_from: int = Query(0, ge=0)):
    return json_safe(_job_or_404(job_id).snapshot(log_from))


@app.get("/api/jobs/{job_id}/wait")
def job_wait(job_id: str, log_from: int = Query(0, ge=0),
             timeout: float = Query(20.0, ge=1.0, le=25.0)):
    """长轮询：任务结束或产生新日志时立即返回，减少云端轮询请求数。"""
    job = _job_or_404(job_id)
    deadline = time.time() + timeout
    while True:
        with STATE_LOCK:
            if (job.status != "running" or len(job.logs) > log_from
                    or time.time() >= deadline):
                return json_safe(job.snapshot(log_from))
        time.sleep(0.15)


@app.post("/api/jobs/{job_id}/cancel")
def job_cancel(job_id: str):
    job = _job_or_404(job_id)
    if job.status == "running":
        job.cancel.set()
        job.log("正在取消，请稍候...", "WARNING")
        job.update(job.progress, "正在取消")
    return {"ok": True, "status": job.status}


@app.post("/api/design")
def api_design(payload: dict[str, Any] = Body(...)):
    job = start_job("design", lambda item: worker_design(item, payload.get("values") or {}))
    return {"job_id": job.id}


@app.post("/api/estimate")
def api_estimate(payload: dict[str, Any] = Body(...)):
    job = start_job("estimate", lambda item: worker_estimate(item, payload.get("values") or {}))
    return {"job_id": job.id}


@app.post("/api/scan")
def api_scan(payload: dict[str, Any] = Body(...)):
    job = start_job("scan", lambda item: worker_scan(item, payload))
    return {"job_id": job.id}


@app.post("/api/sensitivity")
def api_sensitivity(payload: dict[str, Any] = Body(...)):
    job = start_job("sensitivity",
                    lambda item: worker_sensitivity(item, payload.get("values") or {}))
    return {"job_id": job.id}


@app.post("/api/curves")
def api_curves(payload: dict[str, Any] = Body(...)):
    job = start_job("curves", lambda item: worker_curves(item, payload.get("values") or {}))
    return {"job_id": job.id}


@app.post("/api/stress")
def api_stress(payload: dict[str, Any] = Body(...)):
    job = start_job("stress", lambda item: worker_stress(item, payload.get("values") or {}))
    return {"job_id": job.id}


@app.post("/api/optimize")
def api_optimize(payload: dict[str, Any] = Body(...)):
    job = start_job("optimize", lambda item: worker_optimize(item, payload.get("values") or {}))
    return {"job_id": job.id}


# ---------------------------------------------------------------------------
# 网格 / 导出
# ---------------------------------------------------------------------------
@app.get("/api/mesh/{kind}")
def mesh_glb(kind: str):
    if kind not in ("chamber", "injector"):
        raise HTTPException(404, "未知模型")
    path = STATE.mesh_path(kind)
    return FileResponse(str(path), media_type="model/gltf-binary",
                        filename=f"{kind}.glb")


@app.get("/api/mesh/{kind}/preview.png")
def mesh_preview(kind: str, size: int = Query(960, ge=320, le=1600)):
    """无 WebGL 时的软件渲染预览（Pillow 光栅化，按网格代数缓存）。"""
    if kind not in ("chamber", "injector"):
        raise HTTPException(404, "未知模型")
    try:
        path = STATE.preview_path(kind, int(size))
    except HTTPException:
        raise
    except ImportError as exc:
        raise HTTPException(501, f"软件预览不可用：缺少 Pillow（pip install pillow）：{exc}")
    except ValueError as exc:
        raise HTTPException(422, f"无法生成软件预览：{exc}")
    return FileResponse(str(path), media_type="image/png")


def _mesh_for(kind: str):
    if kind not in ("chamber", "injector"):
        raise HTTPException(400, "未知模型")
    mesh = STATE.chamber_mesh if kind == "chamber" else STATE.injector_mesh
    if mesh is None or len(mesh.vertices) == 0:
        raise HTTPException(404, "模型不存在")
    return mesh


@app.get("/api/export/stl")
def export_stl(kind: str = "chamber", allowance: float = DEFAULT_MACHINING_ALLOWANCE):
    mesh = _mesh_for(kind)
    path = TEMP_DIR / f"export_{kind}.stl"
    export_for_printing(mesh, str(path), float(allowance or 0.0))
    data = path.read_bytes()
    return Response(data, media_type="model/stl", headers={
        "Content-Disposition": f'attachment; filename="{kind}.stl"',
    })


@app.get("/api/export/glb")
def export_glb(kind: str = "chamber"):
    mesh = _mesh_for(kind)
    path = TEMP_DIR / f"export_{kind}.glb"
    design.export_glb(mesh, str(path))
    return Response(path.read_bytes(), media_type="model/gltf-binary", headers={
        "Content-Disposition": f'attachment; filename="{kind}.glb"',
    })


@app.get("/api/report")
def export_report(format: str = "txt"):
    with STATE_LOCK:
        design_result = STATE.design_result
        last_design = STATE.last_design
    if not design_result:
        raise HTTPException(400, "尚无设计结果")
    fmt = format.lower()
    if fmt == "md":
        content, filename = report.markdown_report(design_result, last_design), "report.md"
    elif fmt == "html":
        content, filename = report.html_report(design_result, last_design), "report.html"
    else:
        content, filename = report.text_report(design_result, last_design), "report.txt"
    return Response(content.encode("utf-8"), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/api/scan.csv")
def export_scan_csv():
    with STATE_LOCK:
        results = list(STATE.scan_results or [])
    if not results:
        raise HTTPException(400, "暂无扫描结果")
    buffer = io.StringIO()
    buffer.write("Pc_MPa,mr,Isp_s,Tc_K,Dt_mm,N,t_wall_mm,dp_MPa,q_wall_W_m2,T_out_K,ar_e\n")
    for item in results:
        buffer.write(
            f"{item['Pc']:.4f},{item['mr']:.4f},{item['Isp']:.3f},"
            f"{item['Tc']:.2f},{item['Dt']:.3f},{item['N']},"
            f"{item['t_wall']:.4f},{item['dp']:.5f},"
            f"{item['q_wall']:.1f},{item['T_out']:.2f},{item['ar_e']:.3f}\n")
    return Response(buffer.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="scan.csv"'})


@app.get("/api/project/save")
def project_save():
    with STATE_LOCK:
        if STATE.chamber_mesh is None or STATE.last_design is None:
            raise HTTPException(400, "请先完成设计")
        last = STATE.last_design
        params = {
            "schema": 2,
            "app_version": APP_VERSION,
            "design": STATE.design_result or {},
            "chamber": last.get("chamber", {}),
            "cooling": last.get("cooling", {}),
            "t_wall": last.get("t_wall", {}),
            "user_params": last.get("user_params", {}),
            "print_settings": last.get("print_settings", {}),
            "material": last.get("material", "Inconel718_HT"),
            "material_spec": CUSTOM_MATERIALS.get(last.get("material", "")),
            "ui": STATE.ui_state,
        }
        mesh = STATE.chamber_mesh
        injector = STATE.injector_mesh
    path = TEMP_DIR / f"project_{secrets.token_hex(4)}.rde"
    try:
        save_project_file(params, mesh, str(path), injector_mesh=injector)
        data = path.read_bytes()
    finally:
        try:
            path.unlink()
        except OSError:
            pass
    return Response(data, media_type="application/octet-stream", headers={
        "Content-Disposition": 'attachment; filename="project.rde"',
    })


@app.post("/api/project/open")
def project_open(payload: dict[str, Any] = Body(...)):
    data_b64 = str(payload.get("data_b64", ""))
    if not data_b64:
        raise HTTPException(400, "项目数据为空")
    try:
        raw = base64.b64decode(data_b64)
    except Exception as exc:
        raise HTTPException(400, f"项目数据损坏: {exc}") from exc
    if len(raw) > MAX_PROJECT_BYTES:
        raise HTTPException(413, f"项目文件过大（上限 {MAX_PROJECT_BYTES // (1024 * 1024)} MB）")
    path = TEMP_DIR / f"open_{secrets.token_hex(4)}.rde"
    path.write_bytes(raw)
    try:
        params, mesh, injector_mesh = load_project_file(str(path))
    except Exception as exc:
        raise HTTPException(400, f"打开项目失败: {exc}") from exc
    finally:
        try:
            path.unlink()
        except OSError:
            pass
    if not isinstance(params, dict):
        raise HTTPException(400, "项目参数损坏")

    spec = params.get("material_spec")
    material = str(params.get("material", "Inconel718_HT"))
    if isinstance(spec, dict):
        try:
            register_custom_material(material, spec)
            save_custom_materials()
        except Exception:
            pass

    chamber = params.get("chamber") or {}
    cooling = params.get("cooling") or {}
    t_wall = params.get("t_wall") or {}
    design_result = params.get("design") or {}
    if not design_result and chamber:
        design_result = dict(chamber)
        design_result.update({
            "thrust": 0.0,
            "t_wall": t_wall.get("total", t_wall.get("cylindrical", 0.0)),
            "N": cooling.get("N", 0), "T_out": cooling.get("T_out", 0.0),
            "q_wall": cooling.get("q_wall", 0.0), "dp": cooling.get("dp", 0.0),
            "T_wall_est": cooling.get("T_wall_est", 0.0),
            "T_wall_gas": cooling.get("T_wall_gas", 0.0),
            "T_wall_cool": cooling.get("T_wall_cool", 0.0),
        })
    design_result.setdefault("T_wall_gas", cooling.get("T_wall_gas", 0.0))
    design_result.setdefault("T_wall_cool", cooling.get("T_wall_cool", 0.0))
    last_design = {
        "chamber": chamber, "cooling": cooling, "t_wall": t_wall,
        "user_params": params.get("user_params", {}),
        "print_settings": params.get("print_settings", {}),
        "material": material,
        "material_choice": material,
        "liner_material": cooling.get("liner_material_key") or material,
    }
    ui_state = normalize_values(params.get("ui") or {})
    STATE.set_design(design_result, last_design, mesh, injector_mesh, ui_state)
    return json_safe({
        "ok": True,
        "design": design_result,
        "ui_state": STATE.ui_state,
        "material": material,
        "has_mesh": True,
        "has_injector": bool(injector_mesh is not None and len(injector_mesh.vertices) > 0),
    })


# ---------------------------------------------------------------------------
# 静态文件
# ---------------------------------------------------------------------------
if WEBUI_DIR.exists():
    app.mount("/ui", StaticFiles(directory=str(WEBUI_DIR)), name="ui")


@app.get("/")
def index():
    target = WEBUI_DIR / "index.html"
    if not target.exists():
        raise HTTPException(503, "webui 尚未部署")
    return FileResponse(str(target), media_type="text/html; charset=utf-8")


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)

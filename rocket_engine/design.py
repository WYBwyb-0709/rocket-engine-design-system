#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
design.py - 火箭发动机设计核心模块 v19.0

v19.0 相对 v18.7 的主要修复与优化（详见 README.md 第 5 节与 review/review_design.md）：

热力学
  * 修复 chem_equilibrium 的气体常数单位错误（R_gas 放大了 1000 倍），
    原版会让 c* / Isp 严重失真；
  * 统一采用 NASA 7 系数高温段（1000–6000 K）与低温段（200–1000 K）数据，
    原版 CO2 使用了低温段系数却外推到 3500 K，产物焓、比热严重错误；
  * 采用“元素势 + 温度二分”求解化学平衡，数值更稳健；
  * 支持甲烷 / 液氢 / 煤油 × 液氧 / 过氧化氢的通用元素守恒平衡，
    原版对非甲烷燃料直接返回写死的经验值；
  * 平衡结果带 LRU 缓存，参数扫描 / 优化速度提升一个数量级。

喷管
  * 用 brentq 直接求解“出口压力 = 环境压力”的最佳面积比，
    原版用经验阻尼迭代，可能不收敛或得到错误膨胀比；
  * 型面改用平滑贝塞尔钟形，原版 rao_nozzle 的 lstsq 回退可能产生
    半径非单调、喉部凹陷等畸形；
  * 真空工况按出口压力下限与最大面积比取膨胀比。

冷却
  * 修复 T_critical 未定义导致沸腾分支 NameError 的崩溃；
  * 修复冷却剂流量可以超过燃料流量的问题（原版 0.3*m_dot 对富燃
    发动机可能大于全部燃料流量）；
  * 改为“气侧对流 + 壁面导热 + 冷却剂对流”一维串联热阻模型求解热壁
    温度，原版直接把 (T_aw+T_out)/2 当壁温，既无物理意义也无法发现
    冷却不足；
  * 通道尺寸由确定性规则给出：目标流速取工业推荐带 8–15 m/s（越界钳入
    并告警），通道按“等周长排布”N·w ≈ 2π·r_mid 确定（N_init 仅为上限），
    热壁超温时按 ×1.15 提高流速直至上限，并给出 warnings；
  * 增加弯管、进出口局部损失，压降更接近真实。

结构
  * 热应力改为按壁面厚度方向温差计算，原版用 E·α·(T_wall-293) 相当于
    完全约束，热应力被高估数倍；
  * 多材料壁厚按各层承担一半载荷计算，并带最小壁厚约束。

几何
  * 自行实现旋转体网格（不再依赖 shapely/trimesh.path 的三角化），
    彻底解决 revolve_solid / sweep_polygon 在某些版本下返回空网格的问题；
  * 螺旋冷却通道改为“径向-周向”局部坐标扫掠，截面方向可控、网格封闭；
  * 布尔运算统一走 manifold 后端并带逐对回退与明确告警；
  * 法兰 / 凸台 / 密封槽 / 管道合并为一次并集、孔与槽一次差集，
    布尔次数从约 20 次降到约 8 次，几何生成明显更快；
  * 悬垂检查改为面积加权、按真实悬垂判据（法向朝下且角度超过阈值），
    原版把竖直壁面也判成悬垂；支撑结构向量化，避免 O(n^2) 去重。

工程文件
  * save_project 增加 numpy 类型转换，原来 json.dumps 遇到 np.float64
    会直接抛 TypeError，导致“保存项目”实际不可用；
  * 保存内容增加完整 chamber / cooling 数据，打开项目后可恢复应力分析、
    性能曲线所需的全部字段；
  * 导出前复制网格并做水密性检查，避免污染原始模型。

审查修复（review/review_design.md 清单，第二轮）
  * H-1 多材料壁厚改“等力分担”，Σσ·t ≡ Pc·Rc·SF 且 total = Σt；
  * H-2 冷却回路连通：端部汇集槽 + 管孔径向钻通至通道中心半径，
    几何上实现“管孔 → 汇集槽 → 螺旋通道”，整机为单一水密实体；
  * M-2 通道高度 clamp 改用最小蒙皮公式（不再恒压到 2.5 mm）；
  * M-3 不再无条件 fix_normals，内部空腔方向与有符号体积不再失真；
  * M-4 贴打印平台的底面不再计为悬垂；M-5 机加工余量限制并在网格
    副本上操作；M-6 冷却设计确定性规则（见上）；M-7 密封槽与螺栓
    孔带径向解耦；M-8 非矩形通道截面严格等面积；M-9 性能曲线推力
    含喷管效率；M-10 物种集 10 组分（CH4/C2H2），移除未建模的 C(s)
    并显式告警富燃/H2O2 工况；M-11 L_star = 实际 V_c/At，另存
    L_star_target / L_star_actual；M-12 支撑并集碎片清理 + 独立实体
    告警；M-13 CHF 基准修正到 2.5 MW/m² 量级；
  * L-1 ISA 分层大气；L-2 删除整机外形尺寸检查；L-3 比热比钳位；
    L-4 低室压过膨胀告警；L-5 回退温度上限 3800 K；L-6 支撑参数
    按模型尺寸缩放；L-7 未知类型序列化告警；未知材料键告警 + 回退。

本模块只依赖 numpy / scipy / trimesh（布尔运算建议安装 manifold3d）。
"""

import io
import json
import math
import os
import time
import warnings
import zipfile
from datetime import datetime
from functools import lru_cache

import numpy as np


class _LazyModule:
    """延迟导入的重量级模块（trimesh 首次导入约 10–20 s，拖慢桌面启动）。

    只在真正访问属性时才 import，导入后缓存模块对象；对外用法与普通模块一致。
    """

    def __init__(self, name: str):
        self._name = name
        self._module = None

    def _load(self):
        if self._module is None:
            import importlib
            self._module = importlib.import_module(self._name)
        return self._module

    def __getattr__(self, item):
        return getattr(self._load(), item)


trimesh = _LazyModule("trimesh")


def _scipy_optimize(name):
    """按需导入 scipy.optimize 中的函数，避免启动阶段加载整个 scipy。"""
    from scipy import optimize
    return getattr(optimize, name)


def brentq(*args, **kwargs):
    return _scipy_optimize("brentq")(*args, **kwargs)


def root(*args, **kwargs):
    return _scipy_optimize("root")(*args, **kwargs)


def differential_evolution(*args, **kwargs):
    return _scipy_optimize("differential_evolution")(*args, **kwargs)


def rotation_matrix(*args, **kwargs):
    from trimesh.transformations import rotation_matrix as _rotation_matrix
    return _rotation_matrix(*args, **kwargs)


_UNIT_CYLINDERS = {}


def _unit_cylinder(sections=32):
    """缓存单位圆柱（r=1, h=1），后续按 (radius, radius, height) 缩放复用。"""
    key = int(sections or 32)
    base = _UNIT_CYLINDERS.get(key)
    if base is None:
        from trimesh.creation import cylinder as _trimesh_cylinder
        base = _trimesh_cylinder(radius=1.0, height=1.0, sections=key)
        _UNIT_CYLINDERS[key] = base
    return base


def cylinder(radius, height=None, sections=None, segment=None, transform=None, **kwargs):
    """trimesh.creation.cylinder 的等价快速实现。

    trimesh 每次调用都会重建型线并做顶点合并（本工程一次设计会调用约 200 次，
    占总耗时显著）。这里改为“单位圆柱 + 缩放副本”，几何、水密性与拓扑一致。
    """
    if segment is not None or height is None:
        from trimesh.creation import cylinder as _trimesh_cylinder
        return _trimesh_cylinder(radius=radius, height=height, sections=sections,
                                 segment=segment, transform=transform, **kwargs)
    base = _unit_cylinder(sections)
    scale = np.array([float(radius), float(radius), abs(float(height))], dtype=float)
    mesh = trimesh.Trimesh(vertices=base.vertices * scale,
                           faces=base.faces.copy(), process=False, validate=False)
    mesh.metadata.update({"shape": "cylinder", "height": height, "radius": radius})
    if transform is not None:
        mesh.apply_transform(transform)
    return mesh


def capsule(*args, **kwargs):
    """保留 import 兼容性；仅在螺旋通道回退路径使用。"""
    from trimesh.creation import capsule as _capsule
    return _capsule(*args, **kwargs)


def preload() -> float:
    """后台预加载重量级依赖（trimesh / scipy / manifold3d），返回耗时秒。

    延迟导入把 trimesh、scipy 的导入成本从进程启动挪到了首次计算；桌面端
    在界面加载完成后调用本函数，可避免用户第一次点击“开始设计”时多等数秒。
    """
    started = time.perf_counter()
    import trimesh as _trimesh  # noqa: F401
    from scipy import interpolate, optimize  # noqa: F401
    try:
        import manifold3d  # noqa: F401
    except Exception:  # noqa: BLE001
        pass
    for sections in (30, 45, 60):
        try:
            _unit_cylinder(sections)
        except Exception:  # noqa: BLE001
            pass
    return round(time.perf_counter() - started, 3)


__version__ = "19.0"

# ===================== 全局工程常量 =====================
HARD_MIN_WALL = 0.008              # m，含冷却通道的总壁厚硬下限
HARD_MIN_CHANNEL = 0.0025          # m，通道最小尺寸硬下限
HARD_MIN_CHANNEL_RADIUS = 0.001    # m，通道最小半径硬下限
MAX_AREA_RATIO = 150.0             # 最大面积比
DEFAULT_LAYER_HEIGHT = 0.00004     # m
DEFAULT_OVERHANG_ANGLE = 45.0      # deg
DEFAULT_MACHINING_ALLOWANCE = 0.0005  # m
DEFAULT_SAFETY_FACTOR = 6.0
MAX_FALLBACK_CYLINDERS = 300
HEAT_LOAD_FACTOR = 0.6             # 气膜/热障对气侧换热的折减系数
TEMP_STRESS_REDUCTION = 0.8
P0_STANDARD = 1.0e5                # Pa
MIN_PIPE_WALL = 0.001              # m
BEND_LOSS_COEFF = 0.5              # 每个 90° 弯头的局部损失系数
G0 = 9.80665                       # m/s^2
T_REF = 298.15                     # K
R_UNIV = 8314.462618               # J/(kmol·K)
R_GAS = R_UNIV / 1000.0            # 8.314462618 J/(mol·K)
T_LOW_MAX = 1000.0                 # NASA 低温段上限
DEFAULT_CONTRACTION_RATIO = 3.0    # 燃烧室收缩比 Ac/At
DEFAULT_LINER_THICKNESS = 0.0015   # m，热壁内衬厚度
DEFAULT_DP_MAX = 2.0e6             # Pa，再生冷却压降上限（仅用于告警）
V_RECOMMENDED_VMIN = 8.0           # m/s，工业推荐冷却流速带下限
V_RECOMMENDED_VMAX = 15.0          # m/s，工业推荐冷却流速带上限

# ===================== 材料数据库 =====================


def yield_strength_inconel718(T):
    """Inconel 718（固溶+时效）屈服强度，MPa -> Pa，按温度线性插值。"""
    T_ref = [20, 300, 400, 500, 600, 650, 700, 750]
    ys_ref = [1030e6, 950e6, 920e6, 880e6, 820e6, 780e6, 620e6, 400e6]
    T_clip = np.clip(T, T_ref[0], T_ref[-1])
    return float(np.interp(T_clip, T_ref, ys_ref))


def yield_strength_inconel718_as_printed(T):
    """Inconel 718（打印态）屈服强度。"""
    T_ref = [20, 300, 400, 500, 600, 650, 700]
    ys_ref = [750e6, 680e6, 650e6, 600e6, 520e6, 450e6, 300e6]
    T_clip = np.clip(T, T_ref[0], T_ref[-1])
    return float(np.interp(T_clip, T_ref, ys_ref))


def yield_strength_grcop84(T):
    """GRCop-84 屈服强度（温度相关，带高温下限）。"""
    if T >= 873.15:
        return 120e6
    return float(450e6 * max(0.15, 1.0 - 0.0006 * (T - 300.0)))


MATERIALS = {
    "Inconel718_HT": {
        "name": "Inconel 718 (固溶+时效)",
        "density": 8190.0,
        "thermal_cond": lambda T: 11.2 + 0.015 * (T - 300.0),
        "yield_strength": yield_strength_inconel718,
        "heat_treatment": "固溶 980°C/1h + 时效 720°C/8h",
        "min_wall": 0.003,
        "min_channel": 0.0012,
        "printable": True,
        "max_temp": 850.0,
        "youngs_modulus": 200e9,
        "thermal_expansion": 1.3e-5,
        "poisson": 0.30,
    },
    "Inconel718_AS": {
        "name": "Inconel 718 (打印态)",
        "density": 8190.0,
        "thermal_cond": lambda T: 11.2 + 0.015 * (T - 300.0),
        "yield_strength": yield_strength_inconel718_as_printed,
        "heat_treatment": "建议固溶+时效",
        "min_wall": 0.004,
        "min_channel": 0.0015,
        "printable": True,
        "max_temp": 700.0,
        "youngs_modulus": 190e9,
        "thermal_expansion": 1.3e-5,
        "poisson": 0.31,
    },
    "铜合金_GRCop84": {
        "name": "GRCop-84 (铜合金)",
        "density": 8900.0,
        "thermal_cond": lambda T: max(180.0, 330.0 - 0.05 * (T - 300.0)),
        "yield_strength": yield_strength_grcop84,
        "heat_treatment": "真空退火",
        "min_wall": 0.003,
        "min_channel": 0.001,
        "printable": True,
        "max_temp": 600.0,
        "youngs_modulus": 130e9,
        "thermal_expansion": 1.6e-5,
        "poisson": 0.34,
    },
}


def get_material(material):
    """按名称取材料字典；未知材料告警并回退到 Inconel718_HT，保证不会 KeyError。"""
    if isinstance(material, dict):
        mat = dict(material)
    else:
        key = str(material)
        if key not in MATERIALS:
            warnings.warn(f"未知材料“{key}”，已回退 Inconel718_HT")
        mat = dict(MATERIALS.get(key, MATERIALS["Inconel718_HT"]))
    mat.setdefault("name", str(material))
    mat.setdefault("density", 8000.0)
    mat.setdefault("youngs_modulus", 200e9)
    mat.setdefault("thermal_expansion", 1.3e-5)
    mat.setdefault("poisson", 0.30)
    mat.setdefault("max_temp", 800.0)
    mat.setdefault("min_wall", HARD_MIN_WALL)
    mat.setdefault("min_channel", HARD_MIN_CHANNEL)
    mat.setdefault("printable", True)
    if not callable(mat.get("thermal_cond")):
        k_const = float(mat.get("thermal_cond", 15.0) or 15.0)
        mat["thermal_cond"] = lambda T, k=k_const: k
    if not callable(mat.get("yield_strength")):
        ys_const = float(mat.get("yield_strength", 500e6) or 500e6)
        mat["yield_strength"] = lambda T, ys=ys_const: ys
    return mat


# ===================== 燃料 / 氧化剂 =====================
# 元素组成与“喷注状态”摩尔焓（J/mol，以 298 K 气态为基准，
# 但包含低温液体显焓与汽化潜热，等价于 CEA 的 injector enthalpy）。
# 数值参考 NIST/JANAF：
#   液态甲烷 111 K：-74.6 - 8.2 - 6.7 ≈ -89.5 kJ/mol
#   液氧 90 K：0 - 6.8 - 6.1 ≈ -12.9 kJ/mol
#   液氢 20 K：0 - 0.9 - 8.0 ≈ -8.9 kJ/mol
#   液态煤油 298 K（正十二烷近似）：≈ -350.6 kJ/mol
#   液态过氧化氢 298 K：-187.8 kJ/mol
FUEL_TYPES = {
    "甲烷": {"formula": "CH4", "MW": 0.016042, "C": 1, "H": 4, "h_inj": -89.5e3},
    "液氢": {"formula": "H2", "MW": 0.002016, "C": 0, "H": 2, "h_inj": -8.9e3},
    "煤油": {"formula": "C12H26", "MW": 0.17033, "C": 12, "H": 26, "h_inj": -350.6e3},
}
OXIDIZER_TYPES = {
    "液氧": {"formula": "O2", "MW": 0.031999, "O": 2, "H": 0, "h_inj": -12.9e3},
    "过氧化氢": {"formula": "H2O2", "MW": 0.034015, "O": 2, "H": 2, "h_inj": -187.8e3},
}

# ===================== 冷却剂物性 =====================


def clamp_prop(func, min_val, max_val=None):
    """把物性函数结果限制在合理范围内，避免外推时出现负数/离谱值。"""
    def wrapped(T):
        try:
            v = float(func(T))
        except Exception:
            v = min_val
        if not np.isfinite(v):
            v = min_val
        if v < min_val:
            return float(min_val)
        if max_val is not None and v > max_val:
            return float(max_val)
        return float(v)
    return wrapped


COOLANT_PROPS = {
    "甲烷": {
        "rho": clamp_prop(lambda T: 420 - 0.8 * (T - 90), 100, 500),
        "cp": clamp_prop(lambda T: 3500 + 2.5 * (T - 90), 2000, 5000),
        "mu": clamp_prop(lambda T: 0.0001 + 1e-7 * (T - 90), 5e-5, 0.001),
        "k": clamp_prop(lambda T: 0.20 + 0.0005 * (T - 90), 0.1, 0.5),
        "Pr": lambda T: 1.5,
        "T_in": 90.0,
        "T_boil": 112.0,
        "T_critical": 190.0,
        "P_critical": 4.6e6,
    },
    "液氧": {
        "rho": clamp_prop(lambda T: 1140 - 2.0 * (T - 90), 100, 1200),
        "cp": clamp_prop(lambda T: 1700 + 1.8 * (T - 90), 1000, 2500),
        "mu": clamp_prop(lambda T: 0.0002 + 2e-7 * (T - 90), 1e-5, 0.001),
        "k": clamp_prop(lambda T: 0.15 + 0.0004 * (T - 90), 0.05, 0.3),
        "Pr": lambda T: 2.0,
        "T_in": 90.0,
        "T_boil": 90.0,
        "T_critical": 154.0,
        "P_critical": 5.04e6,
    },
}

# ===================== NASA 热力学系数 =====================
# 7 系数形式：
#   cp/R = a1 + a2 T + a3 T^2 + a4 T^3 + a5 T^4
#   h/RT = a1 + a2 T/2 + a3 T^2/3 + a4 T^3/4 + a5 T^4/5 + a6/T
#   s/R  = a1 lnT + a2 T + a3 T^2/2 + a4 T^3/3 + a5 T^4/4 + a7
# 低温段 200–1000 K，高温段 1000–6000 K（GRI-Mech 3.0 / NASA Glenn 数据）。
NASA_LOW = {
    "CO2": [2.35677352e+00, 8.98459677e-03, -7.12356269e-06, 2.45919022e-09, -1.43699548e-13, -4.83719697e+04, 9.90105222e+00],
    "H2O": [4.19864056e+00, -2.03643410e-03, 6.52040211e-06, -5.48797062e-09, 1.77197817e-12, -3.02937267e+04, -8.49032208e-01],
    "CO": [3.57953347e+00, -6.10353680e-04, 1.01681433e-06, 9.07005884e-10, -9.04424499e-13, -1.43440860e+04, 3.50840928e+00],
    "H2": [2.34433112e+00, 7.98052075e-03, -1.94781510e-05, 2.01572094e-08, -7.37611761e-12, -9.17935173e+02, 6.83010238e-01],
    "OH": [3.99201543e+00, -2.40131752e-03, 4.61793841e-06, -3.88113333e-09, 1.36411470e-12, 3.61508056e+03, -1.03925458e-01],
    "O2": [3.78245636e+00, -2.99673416e-03, 9.84730201e-06, -9.68129509e-09, 3.24372837e-12, -1.06394356e+03, 3.65767573e+00],
    "H": [2.50000000e+00, 7.05332819e-13, -1.99591964e-15, 2.30081632e-18, -9.27732332e-22, 2.54736599e+04, -4.46682853e-01],
    "O": [3.16826710e+00, -3.27931884e-03, 6.64306396e-06, -6.12806624e-09, 2.11265971e-12, 2.91222592e+04, 2.05193346e+00],
    "CH4": [5.14987613e+00, -1.36709788e-02, 4.91800599e-05, -4.84743026e-08, 1.66693956e-11, -1.02466476e+04, -4.64130376e+00],
    "C2H2": [5.79487100e+00, 8.52700000e-03, -1.81400000e-06, 1.55000000e-10, -5.20000000e-15, 2.27089000e+04, -1.04531000e+01],
    "C(s)": [2.50000000e+00, 0.0, 0.0, 0.0, 0.0, 1.17203000e+03, 2.31400000e+00],
}
NASA_HIGH = {
    "CO2": [3.85746029e+00, 4.41437026e-03, -2.21481404e-06, 5.23490188e-10, -4.72084164e-14, -4.87591660e+04, 2.27163806e+00],
    "H2O": [3.03399249e+00, 2.17691804e-03, -1.64072518e-07, -9.70419870e-11, 1.68200992e-14, -3.00042971e+04, 4.96677010e+00],
    "CO": [2.71518561e+00, 2.06252743e-03, -9.98825771e-07, 2.30053008e-10, -2.03647716e-14, -1.41518724e+04, 7.81868772e+00],
    "H2": [3.33727920e+00, -4.94024731e-05, 4.99456778e-07, -1.79566394e-10, 2.00255376e-14, -9.50158922e+02, -3.20502331e+00],
    "OH": [3.09288767e+00, 5.48429716e-04, 1.26505228e-07, -8.79461556e-11, 1.17412376e-14, 3.85865700e+03, 4.47669610e+00],
    "O2": [3.28253784e+00, 1.48308754e-03, -7.57966669e-07, 2.09470555e-10, -2.16717794e-14, -1.08845772e+03, 5.45323129e+00],
    "H": [2.50000001e+00, -2.30842973e-11, 1.61561948e-14, -4.73515235e-18, 4.98197357e-22, 2.54736599e+04, -4.46682914e-01],
    "O": [2.56942078e+00, -8.59741137e-05, 4.19484589e-08, -1.00177799e-11, 1.22833691e-15, 2.92175791e+04, 4.78433864e+00],
    "CH4": [7.48514950e-02, 1.33909467e-02, -5.73285809e-06, 1.22292535e-09, -1.01815230e-13, -9.46834459e+03, 1.84373180e+01],
    "C2H2": [5.79487100e+00, 8.52700000e-03, -1.81400000e-06, 1.55000000e-10, -5.20000000e-15, 2.27089000e+04, -1.04531000e+01],
    "C(s)": [2.50000000e+00, 0.0, 0.0, 0.0, 0.0, 1.17203000e+03, 2.31400000e+00],
}
# 兼容旧代码：NASA_COEFFS 指向高温段
NASA_COEFFS = NASA_HIGH

MW = {
    "CO2": 44.01e-3, "H2O": 18.015e-3, "CO": 28.01e-3, "H2": 2.016e-3,
    "OH": 17.007e-3, "O2": 31.999e-3, "H": 1.008e-3, "O": 15.999e-3,
    "CH4": 16.042e-3, "C12H26": 170.33e-3, "C2H2": 26.038e-3, "C(s)": 12.011e-3,
}
# 各物种的 C/H/O 原子数
# 说明：不含固碳 C(s)。固相碳的化学势应按活度=1 处理（无 ln(x·P/P0) 项），
# 而本求解器把物种统一当作理想气体；把 C(s) 放进该框架会人为高估其稳定性
# （约 15% 虚假固碳、绝热温度偏低约 170 K），故排除并在富燃工况给出告警。
ATOMS = {
    "CO2": (1, 0, 2), "H2O": (0, 2, 1), "CO": (1, 0, 1), "H2": (0, 2, 0),
    "OH": (0, 1, 1), "O2": (0, 0, 2), "H": (0, 1, 0), "O": (0, 0, 1),
    "C2H2": (2, 2, 0), "CH4": (1, 4, 0),
}
C_SPECIES = ["CO2", "H2O", "CO", "H2", "OH", "O2", "H", "O", "C2H2", "CH4"]
H_SPECIES = ["H2O", "H2", "OH", "O2", "H", "O"]


def nasa_thermo(sp, T):
    """
    返回 (cp, h, s)：
      cp  [J/(mol·K)]
      h   [J/mol]（含生成焓，参考 0 K）
      s   [J/(mol·K)]
    自动按温度选择低温段/高温段系数；超出范围时使用端部外推。
    """
    T = float(T)
    T_eval = min(max(T, 200.0), 6000.0)
    table = NASA_LOW if T_eval < T_LOW_MAX else NASA_HIGH
    a = table.get(sp)
    if a is None:
        # 无数据的物种（如 C12H26 只作反应物，用生成焓处理）：返回占位值
        warnings.warn(f"{sp} 缺少 NASA 热力学系数，使用占位数据")
        return 2000.0, 2000.0 * T_eval, 2000.0 * math.log(T_eval)
    a1, a2, a3, a4, a5, a6, a7 = a
    T2 = T_eval * T_eval
    T3 = T2 * T_eval
    T4 = T3 * T_eval
    cp = R_GAS * (a1 + a2 * T_eval + a3 * T2 + a4 * T3 + a5 * T4)
    h = R_GAS * T_eval * (a1 + a2 * T_eval / 2.0 + a3 * T2 / 3.0 +
                          a4 * T3 / 4.0 + a5 * T4 / 5.0 + a6 / T_eval)
    s = R_GAS * (a1 * math.log(T_eval) + a2 * T_eval + a3 * T2 / 2.0 +
                 a4 * T3 / 3.0 + a5 * T4 / 4.0 + a7)
    return float(cp), float(h), float(s)


def gibbs_mol(sp, T):
    """摩尔吉布斯自由能 g = h - T·s，J/mol。"""
    _, h, s = nasa_thermo(sp, T)
    return h - T * s


def _equilibrium_fractions(z, T, P, species):
    """
    给定无量纲元素势 z=(zC, zH, zO)（z_e = λ_e/(RT)）、温度、压力，
    返回各物种的摩尔分数（满足 Σx=1 时才是真实分数）。

    μ_j = g_j° + RT ln(x_j P/P0) = a_Cj λ_C + a_Hj λ_H + a_Oj λ_O
    => x_j = (P0/P) exp( a_Cj z_C + a_Hj z_H + a_Oj z_O - g_j/(RT) )
    """
    RT = R_GAS * T
    ln_p_ratio = math.log(max(P, 1.0) / P0_STANDARD)
    out = np.empty(len(species), dtype=float)
    for i, sp in enumerate(species):
        aC, aH, aO = ATOMS[sp]
        reduced_g = gibbs_mol(sp, T) / RT
        exponent = (aC * z[0] + aH * z[1] + aO * z[2] -
                    reduced_g - ln_p_ratio)
        out[i] = math.exp(min(max(exponent, -300.0), 300.0))
    return out


def _crude_composition(atoms, species):
    """
    根据原子守恒构造“完全燃烧 + 少量解离”的粗略摩尔组成（满足元素守恒）。
    返回 {species: 摩尔数}。作为平衡求解的初值。
    """
    aC, aH, aO = atoms
    moles = {sp: 1e-9 for sp in species}

    # 碳优先氧化为 CO2
    n_co2 = min(aO / 2.0, aC) if aC > 0 else 0.0
    moles["CO2"] = n_co2
    remaining_c = max(aC - n_co2, 0.0)
    moles["CO"] = remaining_c
    o_used = 2.0 * n_co2 + remaining_c
    remaining_o = max(aO - o_used, 0.0)
    n_h2o = min(aH / 2.0, remaining_o)
    moles["H2O"] = n_h2o
    remaining_o = max(remaining_o - n_h2o, 0.0)
    moles["O2"] = remaining_o / 2.0
    remaining_h = max(aH - 2.0 * n_h2o, 0.0)
    moles["H2"] = remaining_h / 2.0
    # 少量解离产物
    moles["OH"] = max(0.02 * max(aH, 0.0), 1e-6)
    moles["H"] = max(0.002 * max(aH, 0.0), 1e-9)
    moles["O"] = max(0.002 * max(aO, 0.0), 1e-9)
    return moles


def _initial_equilibrium_guess(T, P, atoms, species):
    """
    用粗略组成反推元素势初值。
    元素势的量级约为 -g/(RT)，可达数十，从 0 起步很难收敛。
    """
    moles = _crude_composition(atoms, species)
    total = max(sum(moles.values()), 1e-12)
    x = {sp: max(moles[sp], 1e-12) / total for sp in species}

    rows = []
    rhs = []
    RT = R_GAS * T
    ln_p_ratio = math.log(max(P, 1.0) / P0_STANDARD)
    for sp in species:
        if x[sp] <= 1e-7:
            continue
        rows.append(ATOMS[sp])
        rhs.append(gibbs_mol(sp, T) / RT + math.log(x[sp]) + ln_p_ratio)
    if len(rows) < 3:
        z = np.zeros(3)
    else:
        try:
            z = np.linalg.lstsq(np.asarray(rows, dtype=float),
                                np.asarray(rhs, dtype=float), rcond=None)[0]
        except Exception:
            z = np.zeros(3)
    return z, math.log(total)


def _solve_composition_slsqp(T, P, atoms, species):
    """
    备用平衡求解器：直接对 ln(n_j) 做 Gibbs 自由能最小化（SLSQP），
    带 C/H/O 元素守恒约束。用于低温等元素势法病态的工况。
    返回 n_j 数组或 None。
    """
    from scipy.optimize import minimize

    moles = _crude_composition(atoms, species)
    n0 = np.array([max(moles[sp], 1e-12) for sp in species], dtype=float)
    y0 = np.log(n0)
    RT = R_GAS * T
    g_reduced = np.array([gibbs_mol(sp, T) / RT for sp in species], dtype=float)
    ln_p_ratio = math.log(max(P, 1.0) / P0_STANDARD)
    c_atoms = np.array([ATOMS[sp][0] for sp in species], dtype=float)
    h_atoms = np.array([ATOMS[sp][1] for sp in species], dtype=float)
    o_atoms = np.array([ATOMS[sp][2] for sp in species], dtype=float)
    atom_total = max(sum(atoms), 1e-12)

    def objective(y):
        n = np.exp(np.clip(y, -70.0, 50.0))
        total = max(np.sum(n), 1e-300)
        x = n / total
        return float(np.sum(n * (g_reduced + np.log(np.maximum(x, 1e-300)) + ln_p_ratio)))

    constraints = [
        {"type": "eq", "fun": lambda y, a=a, row=row:
            (np.dot(np.exp(np.clip(y, -70.0, 50.0)), row) - a) / atom_total}
        for a, row in zip(atoms, (c_atoms, h_atoms, o_atoms))
    ]
    bounds = [(-70.0, 50.0)] * len(species)
    try:
        result = minimize(objective, y0, method="SLSQP", bounds=bounds,
                          constraints=constraints,
                          options={"maxiter": 400, "ftol": 1e-12})
    except Exception:
        return None
    if result is None or not np.all(np.isfinite(result.x)):
        return None
    n = np.exp(np.clip(result.x, -70.0, 50.0))
    n = np.maximum(n, 0.0)
    if not np.all(np.isfinite(n)) or np.sum(n) <= 0:
        return None
    # 校验元素守恒（相对误差 < 1e-4）
    for a, row in zip(atoms, (c_atoms, h_atoms, o_atoms)):
        if abs(np.dot(n, row) - a) / atom_total > 1e-4:
            return None
    return n


def _solve_element_potentials(T, P, atoms, species):
    """
    在给定温度下求解元素势与总摩尔数：
      未知量 u = (zC, zH, zO, ln N)
      方程：C/H/O 原子守恒 + Σx = 1
    返回 (z, N)；失败返回 None。
    """
    aC, aH, aO = atoms
    atom_total = aC + aH + aO
    if atom_total <= 0:
        return None
    c_atoms = np.array([ATOMS[sp][0] for sp in species], dtype=float)
    h_atoms = np.array([ATOMS[sp][1] for sp in species], dtype=float)
    o_atoms = np.array([ATOMS[sp][2] for sp in species], dtype=float)

    def residual(u):
        z = u[:3]
        N = math.exp(min(max(u[3], -60.0), 60.0))
        x = _equilibrium_fractions(z, T, P, species)
        n = N * x
        r0 = (np.dot(n, c_atoms) - aC) / atom_total
        r1 = (np.dot(n, h_atoms) - aH) / atom_total
        r2 = (np.dot(n, o_atoms) - aO) / atom_total
        r3 = (np.sum(x) - 1.0)
        return np.array([r0, r1, r2, r3], dtype=float)

    z_guess, ln_n_guess = _initial_equilibrium_guess(T, P, atoms, species)
    starts = [np.concatenate([z_guess, [ln_n_guess]])]
    for scale in (1.0, -1.0):
        for delta in (2.0, 8.0):
            starts.append(np.concatenate([z_guess + scale * delta, [ln_n_guess]]))
            starts.append(np.concatenate([z_guess, [ln_n_guess + scale * delta]]))
    starts.append(np.concatenate([np.zeros(3), [math.log(max(atom_total, 1e-3))]]))

    for x0 in starts:
        try:
            sol = root(residual, np.asarray(x0, dtype=float), method="hybr",
                       options={"maxfev": 6000, "xtol": 1e-12})
        except Exception:
            continue
        if not sol.success or not np.all(np.isfinite(sol.x)):
            continue
        x = _equilibrium_fractions(sol.x[:3], T, P, species)
        if not np.all(np.isfinite(x)):
            continue
        res = residual(sol.x)
        if np.max(np.abs(res)) > 1e-7:
            continue
        total = float(np.sum(x))
        if total <= 0.0:
            continue
        N = math.exp(min(max(sol.x[3], -60.0), 60.0)) * total
        if not np.isfinite(N) or N <= 0.0:
            continue
        return sol.x[:3], max(N, 1e-12)
    return None


def _combustion_species(has_carbon):
    return C_SPECIES if has_carbon else H_SPECIES


def _equilibrium_at_temperature(T, P, atoms, species):
    """在温度 T 下返回 (n_i 列表, 总摩尔数, 总焓 J/mol)。若求解失败返回 None。"""
    solved = _solve_element_potentials(T, P, atoms, species)
    if solved is not None:
        z, N = solved
        x = _equilibrium_fractions(z, T, P, species)
        n = N * x
    else:
        n = _solve_composition_slsqp(T, P, atoms, species)
        if n is None:
            return None
    if not np.all(np.isfinite(n)) or np.any(n < 0):
        return None
    total = float(np.sum(n))
    if total <= 0.0:
        return None
    h_total = float(sum(n[i] * nasa_thermo(species[i], T)[1]
                        for i in range(len(species))))
    return n, total, h_total


def _simplified_thermo(fuel_type, oxidizer_type, mr, Pc):
    """平衡求解失败时的简化模型（仅用于兜底，带明确告警；上限 3800 K 防高估）。"""
    base_T = {"甲烷": 3550.0, "液氢": 3200.0, "煤油": 3700.0}.get(fuel_type, 3400.0)
    T_est = base_T - 120.0 * (mr - 3.4)
    T_est = float(np.clip(T_est, 2200.0, 3800.0))
    k_est = {"甲烷": 1.17, "液氢": 1.25, "煤油": 1.20}.get(fuel_type, 1.20)
    R_est = {"甲烷": 378.0, "液氢": 550.0, "煤油": 330.0}.get(fuel_type, 350.0)
    warn = (f"化学平衡求解失败，已回退到简化热力学模型"
            f"（{fuel_type}/{oxidizer_type}, MR={mr:.2f}），结果仅供量级参考")
    return T_est, k_est, R_est, warn


@lru_cache(maxsize=256)
def _chem_equilibrium_cached(mr_key, Pc_key, fuel_type, oxidizer_type):
    """带缓存的化学平衡求解。mr/Pc 取 5 位有效数字作为缓存键。"""
    mr = float(mr_key)
    Pc = float(Pc_key)
    fuel = FUEL_TYPES.get(fuel_type, FUEL_TYPES["甲烷"])
    ox = OXIDIZER_TYPES.get(oxidizer_type, OXIDIZER_TYPES["液氧"])

    n_fuel = 1.0  # 以 1 mol 燃料为基准
    n_ox = mr * fuel["MW"] / ox["MW"]
    aC = n_fuel * float(fuel["C"])
    aH = n_fuel * float(fuel["H"]) + n_ox * float(ox.get("H", 0))
    aO = n_ox * float(ox["O"])
    atoms = (aC, aH, aO)
    species = _combustion_species(aC > 1e-12)

    # 反应物焓按“喷注状态”计算（含低温液体显焓与汽化潜热）
    h_react = n_fuel * float(fuel["h_inj"]) + n_ox * float(ox["h_inj"])

    warn_parts = []
    if fuel_type == "煤油":
        warn_parts.append("煤油以正十二烷 C12H26 近似，精度有限")
    if oxidizer_type == "过氧化氢":
        warn_parts.append("过氧化氢按理想气体分解平衡计算，未考虑催化床")
        if aC > 1e-12 and aO / aC < 2.2:
            warn_parts.append(
                f"过氧化氢富燃（O/C={aO / aC:.2f}、平衡温度通常低于 ~1500 K）时，"
                "H2O2/HO2 等中间产物未建模，结果仅供量级参考")
    elif aC > 1e-12 and aO / aC < 1.5:
        warn_parts.append(
            f"O/C={aO / aC:.2f} 处于富燃区，平衡可能析出固碳而本模型未含固相，结果仅供量级参考")

    def enthalpy_residual(T):
        data = _equilibrium_at_temperature(T, Pc, atoms, species)
        if data is None:
            return None
        _, _, h_total = data
        return (h_total - h_react) / max(abs(h_react), 1.0e4)

    def solve_temperature():
        """从经验初值附近向两侧扩展找到变号区间，再做 Brent 求根。"""
        guess = {"甲烷": 3300.0, "液氢": 3200.0, "煤油": 3400.0}.get(fuel_type, 3300.0)
        f_guess = enthalpy_residual(guess)
        if f_guess is None:
            # 初值失败：退化为粗网格扫描
            best = None
            for T_grid in np.arange(900.0, 5000.0 + 0.1, 250.0):
                value = enthalpy_residual(float(T_grid))
                if value is None or not np.isfinite(value):
                    continue
                if best is None or abs(value) < abs(best[1]):
                    best = (float(T_grid), float(value))
                if value >= 0.0:
                    break
            return best[0] if best is not None else None

        T_lo = T_hi = guess
        f_lo = f_hi = f_guess
        step = 300.0
        # 向下找 f <= 0
        while f_lo is not None and f_lo > 0.0 and T_lo > 900.0:
            T_lo = max(T_lo - step, 900.0)
            f_lo = enthalpy_residual(T_lo)
            step *= 1.4
            if f_lo is None:
                step *= 1.2
        step = 300.0
        # 向上找 f >= 0
        while f_hi is not None and f_hi < 0.0 and T_hi < 5200.0:
            T_hi = min(T_hi + step, 5200.0)
            f_hi = enthalpy_residual(T_hi)
            step *= 1.4
            if f_hi is None:
                step *= 1.2
        if f_lo is not None and f_hi is not None and f_lo <= 0.0 <= f_hi and T_lo < T_hi:
            try:
                return float(brentq(enthalpy_residual, T_lo, T_hi, xtol=0.5,
                                    rtol=1e-8, maxiter=80))
            except Exception:
                return 0.5 * (T_lo + T_hi)
        return guess

    T_sol = solve_temperature()
    if T_sol is None:
        return _simplified_thermo(fuel_type, oxidizer_type, mr, Pc)

    data = _equilibrium_at_temperature(T_sol, Pc, atoms, species)
    if data is None:
        return _simplified_thermo(fuel_type, oxidizer_type, mr, Pc)
    n, n_total, _ = data
    if n_total <= 1e-9:
        return _simplified_thermo(fuel_type, oxidizer_type, mr, Pc)

    M_mix = float(sum(n[i] * MW[species[i]] for i in range(len(species))) / n_total)  # kg/mol
    if M_mix <= 1e-6:
        return _simplified_thermo(fuel_type, oxidizer_type, mr, Pc)
    R_spec = R_GAS / M_mix  # J/(kg·K)
    cp_molar = float(sum(n[i] * nasa_thermo(species[i], T_sol)[0]
                         for i in range(len(species))) / n_total)
    cp_mass = cp_molar / M_mix
    cv_mass = cp_mass - R_spec
    if cv_mass <= 1.0:
        return _simplified_thermo(fuel_type, oxidizer_type, mr, Pc)
    k = cp_mass / cv_mass

    # 结果合理性检查（富燃液氢的 R 可高达 ~1400 J/(kg·K)）
    if not (1200.0 <= T_sol <= 5000.0) or not (1.00 <= k <= 1.50) or \
            not (150.0 <= R_spec <= 1500.0):
        warn_parts.append(
            f"平衡结果处于常规范围之外 (Tc={T_sol:.0f}K, k={k:.3f}, R={R_spec:.1f})，请核对输入")
    warn = "；".join(warn_parts)
    return float(T_sol), float(k), float(R_spec), warn


def chem_equilibrium(mr, Pc, fuel_type="甲烷", oxidizer_type="液氧"):
    """
    化学平衡计算（绝热燃烧温度、比热比、气体常数）。

    返回 (Tc [K], k [-], R [J/(kg·K)], warning 字符串)。
    以 1 mol 燃料为基准，通过元素守恒 + 吉布斯自由能最小化（元素势法）
    求解平衡组分，再对温度做二分使总焓等于反应物焓。
    """
    mr = float(mr)
    Pc = float(Pc)
    if not np.isfinite(mr) or mr <= 0:
        raise ValueError("混合比必须为正数")
    if not np.isfinite(Pc) or Pc <= 0:
        raise ValueError("室压必须为正数")
    # 缓存键保留 5 位有效数字
    key_mr = float(f"{mr:.5g}")
    key_pc = float(f"{Pc:.5g}")
    return _chem_equilibrium_cached(key_mr, key_pc, str(fuel_type), str(oxidizer_type))


# ===================== 喷管设计 =====================


def _sanitize_k(k):
    """把比热比 k 限制在模型适用范围内（防止 k≈1 时 Γ 函数除零/复数）。"""
    k = float(k)
    if not np.isfinite(k):
        warnings.warn("比热比 k 非有限值，按 1.2 处理")
        return 1.2
    if not (1.001 <= k <= 1.6):
        warnings.warn(f"比热比 k={k:.4f} 超出适用范围 [1.001, 1.6]，已截断")
        k = min(max(k, 1.001), 1.6)
    return k


def gamma_func(k):
    """Vandenkerckhove 函数 Γ，用于 c* 计算。"""
    k = _sanitize_k(k)
    return math.sqrt(k) * (2.0 / (k + 1.0)) ** ((k + 1.0) / (2.0 * k - 2.0))


def area_ratio(M, k):
    """面积比 A/At（亚音速分支被强制为 1）。"""
    M = max(float(M), 1.0)
    k = _sanitize_k(k)
    return (1.0 / M) * ((2.0 / (k + 1.0)) * (1.0 + (k - 1.0) / 2.0 * M * M)) ** \
        ((k + 1.0) / (2.0 * k - 2.0))


def mach_from_area(ar, k, max_M=1000.0):
    """由面积比反解超声速马赫数（brentq，稳定且精度高）。"""
    ar = float(ar)
    if not np.isfinite(ar) or ar <= 1.0:
        return 1.0
    k = _sanitize_k(k)
    f = lambda M: area_ratio(M, k) - ar
    try:
        if f(max_M) < 0.0:
            return float(max_M)
        return float(brentq(f, 1.0 + 1e-10, max_M, xtol=1e-12, rtol=1e-14, maxiter=300))
    except Exception:
        # 二分兜底
        lo, hi = 1.0, max_M
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if area_ratio(mid, k) < ar:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)


def pressure_ratio(M, k):
    """等熵静压比 Pe/Pc。"""
    M = max(float(M), 1e-12)
    k = _sanitize_k(k)
    return (1.0 + (k - 1.0) / 2.0 * M * M) ** (-k / (k - 1.0))


def thrust_coeff_vac(M_e, k, ar_e):
    """真空推力系数 Cf_vac（含压力推力项）。"""
    M_e = max(float(M_e), 1.0)
    ar_e = max(float(ar_e), 1.0)
    k = _sanitize_k(k)
    pe_pc = pressure_ratio(M_e, k)
    G = gamma_func(k)
    momentum = G * math.sqrt(2.0 * k / (k - 1.0) * (1.0 - pe_pc ** ((k - 1.0) / k)))
    return momentum + ar_e * pe_pc


def expansion_ratio_for_pressure(Pc, p_target, k, max_ar=MAX_AREA_RATIO):
    """求使出口静压等于 p_target 的面积比；p_target=0 时取最大面积比。"""
    Pc = float(Pc)
    if p_target <= 0.0:
        return float(max_ar)
    p_throat = Pc * pressure_ratio(1.0, k)
    if p_target >= p_throat:
        return 1.0
    f = lambda ar: Pc * pressure_ratio(mach_from_area(ar, k), k) - p_target
    if f(max_ar) > 0.0:
        return float(max_ar)
    try:
        return float(brentq(f, 1.0, max_ar, xtol=1e-9, rtol=1e-12, maxiter=200))
    except Exception:
        lo, hi = 1.0, float(max_ar)
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if f(mid) > 0.0:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)


def design_chamber(Pc, F, mr, p_amb=101325.0, sea_level=True, eta_noz=0.97,
                   nozzle_type="钟形", fuel_type="甲烷", oxidizer_type="液氧"):
    """
    燃烧室 + 喷管一维设计。

    参数
    ----
    Pc : 室压 [Pa]
    F  : 推力 [N]
    mr : 混合比（氧化剂质量流量 / 燃料质量流量）
    p_amb : 环境压力 [Pa]，sea_level=True 时用于确定最佳膨胀比
    sea_level : True 表示按海平面最佳膨胀设计，False 表示按真空设计
    eta_noz : 喷管效率
    nozzle_type : "钟形" / "气尖式"
    fuel_type, oxidizer_type : 推进剂类型

    返回字典（保持 v18.7 的键，并附加 mr / F / p_amb 等）。
    """
    Pc = float(Pc)
    F = float(F)
    mr = float(mr)
    p_amb = float(p_amb)
    if Pc <= 0 or F <= 0 or mr <= 0:
        raise ValueError("室压、推力、混合比必须为正数")

    Tc, k, R, warn = chem_equilibrium(mr, Pc, fuel_type, oxidizer_type)
    G = gamma_func(k)
    c_star = math.sqrt(R * Tc) / G

    # --- 膨胀比 ---
    if sea_level:
        ar_e = expansion_ratio_for_pressure(Pc, p_amb, k, MAX_AREA_RATIO)
    else:
        # 真空设计：出口压力下限 1000 Pa（或最大面积比）
        p_min = max(1000.0, Pc * 1e-4)
        ar_e = expansion_ratio_for_pressure(Pc, p_min, k, MAX_AREA_RATIO)
    ar_e = float(np.clip(ar_e, 1.0, MAX_AREA_RATIO))

    M_e = mach_from_area(ar_e, k)
    pe_pc = pressure_ratio(M_e, k)
    Pe = Pc * pe_pc
    Cf_vac = thrust_coeff_vac(M_e, k, ar_e)
    Cf = Cf_vac - (0.0 if not sea_level else ar_e * p_amb / Pc)
    if not np.isfinite(Cf) or Cf <= 0.05:
        raise ValueError(f"推力系数异常 (Cf={Cf:.3f})，请检查室压/混合比")
    if sea_level and p_amb > 0.0 and Pc / max(p_amb, 1.0) < 2.0:
        warnings.warn(
            f"室压/环境压 = {Pc / max(p_amb, 1.0):.2f} 过低：喷管严重过膨胀，"
            "喷管性能与流动分离估计不可靠")
    Isp = Cf * c_star / G0 * float(eta_noz)
    if not np.isfinite(Isp) or Isp <= 0:
        raise ValueError("比冲计算异常，请检查输入")
    m_dot = F / (Isp * G0)
    At = m_dot * c_star / Pc
    Dt = 2.0 * math.sqrt(At / math.pi)
    if not np.isfinite(Dt) or Dt <= 0:
        raise ValueError("喉部尺寸计算异常，请检查输入")

    # --- 燃烧室几何 ---
    L_star_target = float(np.clip(0.8 + 0.3 * (F / 100000.0) ** 0.3, 0.6, 1.6))
    CR = DEFAULT_CONTRACTION_RATIO
    Dc = Dt * math.sqrt(CR)
    Rc = Dc / 2.0
    Rt = Dt / 2.0
    L_con = (Rc - Rt) / math.tan(math.radians(45.0))
    V_head = 2.0 / 3.0 * math.pi * Rc ** 3
    V_con = math.pi * L_con / 3.0 * (Rc * Rc + Rc * Rt + Rt * Rt)
    V_cyl = L_star_target * At - V_head - V_con
    if V_cyl <= 0:
        V_cyl = math.pi * Rc * Rc * Dc * 0.5
    L_cyl = max(V_cyl / (math.pi * Rc * Rc), 1.2 * Dc)
    V_c = V_head + V_con + math.pi * Rc * Rc * L_cyl
    L_star_actual = V_c / max(At, 1e-12)
    if L_star_actual > 1.25 * L_star_target:
        warnings.warn(
            f"实际 L*={L_star_actual:.2f} m 明显大于目标 {L_star_target:.2f} m："
            "受最小圆柱段长度 1.2·Dc 限制（大推力/低室压时头部与收敛段体积占比高）；"
            "如需接近目标 L*，可提高室压或减小收缩比（当前 CR=3）")

    De = Dt * math.sqrt(ar_e)
    Re = De / 2.0
    if nozzle_type == "气尖式":
        L_div = (Re - Rt) / math.tan(math.radians(15.0))
    else:
        # 钟形喷管：15° 锥角的 80% 长度
        L_div = 0.8 * (Re - Rt) / math.tan(math.radians(15.0))
    L_div = max(L_div, 0.02)

    return {
        "Pc": Pc, "Tc": Tc, "k": k, "R": R,
        "c_star": c_star, "Isp": Isp, "m_dot": m_dot,
        "At": At, "Dt": Dt, "Dc": Dc, "De": De,
        "L_cyl": L_cyl, "L_con": L_con, "L_div": L_div,
        "ar_e": ar_e, "M_e": M_e, "Cf": Cf, "Cf_vac": Cf_vac, "Pe": Pe,
        "p_amb": p_amb, "F": F, "mr": mr,
        "nozzle_type": nozzle_type,
        "chem_warning": warn or "",
        "fuel_type": fuel_type,
        "oxidizer_type": oxidizer_type,
        "eta_noz": float(eta_noz),
        "L_total": L_cyl + L_con + L_div,
        # L_star = 实际值 V_c/At；标称设计目标另存 L_star_target（M-11 修复）
        "L_star": L_star_actual,
        "L_star_target": L_star_target,
        "L_star_actual": L_star_actual,
        "V_c": V_c,
    }


# ===================== 冷却设计 =====================


def _friction_and_nusselt(Re, Pr):
    """圆管摩擦系数与 Nusselt 数（Gnielinski，层流用 64/Re 与 4.36）。"""
    Re = float(Re)
    Pr = float(Pr)
    if Re > 3000.0:
        f = (0.79 * math.log(Re) - 1.64) ** -2
        f = max(f, 1e-4)
        Nu = (f / 8.0 * (Re - 1000.0) * Pr) / \
             (1.0 + 12.7 * math.sqrt(f / 8.0) * (Pr ** (2.0 / 3.0) - 1.0))
        return f, max(Nu, 3.66)
    if Re > 1e-9:
        return 64.0 / Re, 4.36
    return 64.0 / 2300.0, 4.36


def design_cooling(chamber, material, coolant="甲烷", t_wall=0.003,
                   T_wall_max=800.0, max_m_dot_cool=None,
                   N_init=120, coils=2, v_design=10.0, print_settings=None,
                   heat_load_factor=HEAT_LOAD_FACTOR, coolant_fraction=1.0,
                   dp_max=DEFAULT_DP_MAX, liner_material=None):
    """
    再生冷却设计。

    采用“气侧对流 + 壁面导热 + 冷却剂对流”一维串联热阻模型；通道尺寸由
    确定性规则给出（M-6）：
      * 目标流速取工业推荐带 8–15 m/s（v_design 越界时钳入并告警）；
      * 通道按“等周长排布”生成：N·w = 2π·r_mid（w = 2h），
        h = A_total/(2π·r_mid)、N = round(π·r_mid/h)，A_total = Q_vol/v；
      * 热壁超过 min(T_wall_max, 内衬许用温度) 时按 ×1.15 提高流速直至
        v_max，仍超温则取热壁最低的方案并告警。
    因此同样的工况/材料/冷却剂输入得到一致可复现的结果。

    参数
    ----
    material : 结构材料（决定最小可打印通道尺寸）
    liner_material : 热壁内衬材料（决定导热与许用壁温）；
                     多材料复合结构时传内层铜合金，单材料时留空即可。
    N_init : 通道数上限（结果不会超过该值；默认 120，不参与初值猜测）

    返回字典（保持 v18.7 的键，并附加 warnings / 热阻细节）。
    """
    print_settings = dict(print_settings or {})
    mat = get_material(material)
    liner = get_material(liner_material) if liner_material else mat
    props = COOLANT_PROPS.get(coolant, COOLANT_PROPS["甲烷"])
    T_in = float(props["T_in"])
    T_boil = float(props.get("T_boil", 112.0))
    T_crit = float(props.get("T_critical", 190.0))
    P_crit = float(props.get("P_critical", 4.6e6))
    min_ch = max(float(mat.get("min_channel", HARD_MIN_CHANNEL)), HARD_MIN_CHANNEL)
    t_liner = float(print_settings.get("liner_thickness", min(float(t_wall), DEFAULT_LINER_THICKNESS)))
    t_liner = max(t_liner, 0.0005)

    Pc = float(chamber["Pc"])
    Tc = float(chamber["Tc"])
    k = float(chamber.get("k", 1.18))
    R = float(chamber.get("R", 350.0))
    c_star = float(chamber["c_star"])
    At = float(chamber.get("At", 1e-3))
    Dt = float(chamber.get("Dt", 0.05))
    Dc = float(chamber.get("Dc", Dt * math.sqrt(DEFAULT_CONTRACTION_RATIO)))
    De = float(chamber.get("De", Dt * math.sqrt(chamber.get("ar_e", 10.0))))
    L_cyl = max(float(chamber.get("L_cyl", 0.1)), 1e-4)
    L_con = max(float(chamber.get("L_con", 0.03)), 0.0)
    L_div = max(float(chamber.get("L_div", 0.1)), 0.0)
    mr = float(chamber.get("mr", 3.4))
    m_dot = float(chamber.get("m_dot", 1.0))

    Rc, Rt, Re_n = Dc / 2.0, Dt / 2.0, De / 2.0
    area_cyl = math.pi * Dc * L_cyl
    area_con = math.pi * (Rc + Rt) * math.hypot(Rc - Rt, L_con) if L_con > 0 else 0.0
    area_div = math.pi * (Rt + Re_n) * math.hypot(Re_n - Rt, L_div) if L_div > 0 else 0.0
    A_gas = max(area_cyl + area_con + area_div, 1e-6)

    # --- 气侧换热（Bartz 型关联式，喉部值 + 面积加权） ---
    cp_gas = k * R / (k - 1.0)
    mu_gas = 8.0e-5
    Pr_gas = 0.72
    T_aw = 0.92 * Tc
    h_g_throat = (0.026 / (Dt ** 0.2)) * \
                 (mu_gas ** 0.2 * cp_gas / Pr_gas ** 0.6) * \
                 ((Pc / c_star) ** 0.8)
    h_g_throat = max(h_g_throat, 1.0)

    def _area_weighted_h(area_ratio_local, area):
        if area <= 0:
            return 0.0
        return h_g_throat * max(area_ratio_local, 1e-6) ** 0.9 * area

    A_chamber = math.pi * (Dc ** 2) / 4.0
    A_con_avg = math.pi * ((Dc + Dt) / 2.0) ** 2 / 4.0
    A_div_avg = math.sqrt(max(At * math.pi * De ** 2 / 4.0, 1e-12))
    ratio_cyl = At / max(A_chamber, 1e-12)
    ratio_con = At / max(A_con_avg, 1e-12)
    ratio_div = At / max(A_div_avg, 1e-12)
    h_g_eff = (_area_weighted_h(ratio_cyl, area_cyl) +
               _area_weighted_h(ratio_con, area_con) +
               _area_weighted_h(ratio_div, area_div)) / A_gas
    h_g_eff = max(h_g_eff, 1.0)

    # --- 冷却剂流量：不能超过燃料流量 ---
    fuel_flow = m_dot / (1.0 + mr)
    m_dot_cool = fuel_flow * float(coolant_fraction)
    if max_m_dot_cool is not None:
        m_dot_cool = min(m_dot_cool, float(max_m_dot_cool))
    m_dot_cool = max(m_dot_cool, 0.002)

    rho = props["rho"](T_in)
    cp_cool = props["cp"](T_in)
    mu = props["mu"](T_in)
    k_cool = props["k"](T_in)
    Pr = float(props["Pr"](T_in))

    # 超临界/高密度冷却剂强化换热经验修正
    supercritical = Pc > P_crit * 0.8
    h_mult = 3.0 if supercritical else 1.0

    Q_vol = m_dot_cool / max(rho, 1e-6)
    min_ch = max(float(min_ch), HARD_MIN_CHANNEL)
    min_area = min_ch * min_ch
    v_max = 40.0
    h = w = Dh = 0.0
    area_per = 0.0
    Re = 0.0
    Nu = 4.36
    f_friction = 0.02
    h_c = 1.0
    q_flux = 0.0
    q_avg = 0.0
    T_out = T_in
    T_cool_avg = T_in + 20.0
    T_wg = T_aw
    T_wc = T_in
    Q_heat = 0.0
    warnings_list = []

    def _evaluate_channels(n_channels, velocity_target):
        """
        按目标流速与通道数确定通道几何，并求解壁温。

        约束：单通道面积不小于 min_ch²，因此通道数不能超过 A_total/min_ch²；
        通道截面保持 2:1（w = 2h），触底后按最小尺寸截断（v_actual 相应变化）。
        返回的 v_actual / Re / f / dp 全部由最终几何重新计算。
        """
        a_total = max(Q_vol / max(velocity_target, 1e-6), 1e-12)
        n_fit = int(max(a_total / min_area, 1.0))
        n_use = int(max(1, min(int(n_channels), n_fit)))
        area = a_total / n_use
        hh = math.sqrt(max(area, 0.0) / 2.0)  # 矩形 2:1，A = 2h²
        ww = 2.0 * hh
        hh = max(hh, min_ch)
        ww = max(ww, min_ch)
        area = hh * ww
        v_act = Q_vol / max(n_use * area, 1e-12)
        dh = 2.0 * hh * ww / (hh + ww) if (hh + ww) > 0 else 1e-3
        re = rho * v_act * dh / max(mu, 1e-9)
        ff, nu = _friction_and_nusselt(re, Pr)
        hc = max(nu * k_cool / max(dh, 1e-9) * h_mult, 1.0)

        t_wg = T_aw
        t_cool = T_in + 20.0
        t_out = T_in
        t_wc = T_in
        q_peak = 0.0
        q_mean = 0.0
        q_total = 0.0
        for _inner in range(12):
            k_w = float(liner["thermal_cond"](min(max(t_wg, 300.0), 1200.0)))
            r_peak = 1.0 / max(heat_load_factor * h_g_throat, 1e-9) + \
                t_liner / max(k_w, 1e-3) + 1.0 / max(hc, 1e-9)
            r_avg = 1.0 / max(heat_load_factor * h_g_eff, 1e-9) + \
                t_liner / max(k_w, 1e-3) + 1.0 / max(hc, 1e-9)
            q_peak = max((T_aw - t_cool) / max(r_peak, 1e-12), 0.0)
            q_mean = max((T_aw - t_cool) / max(r_avg, 1e-12), 0.0)
            q_total = q_mean * A_gas
            t_out = T_in + q_total / max(m_dot_cool * cp_cool, 1e-9)
            t_cool = 0.5 * (T_in + t_out)
            t_wg_new = T_aw - q_peak / max(heat_load_factor * h_g_throat, 1e-9)
            t_wc = t_cool + q_peak / max(hc, 1e-9)
            if abs(t_wg_new - t_wg) < 0.5:
                t_wg = t_wg_new
                break
            t_wg = 0.5 * t_wg + 0.5 * t_wg_new
        return {
            "N": n_use, "h": hh, "w": ww, "area_per": area,
            "v_actual": v_act, "Dh": dh, "Re": re, "Nu": nu,
            "f_friction": ff, "h_conv": hc,
            "T_wg": t_wg, "T_wc": t_wc, "T_out": t_out,
            "T_cool_avg": t_cool, "q_flux": q_peak, "q_avg": q_mean,
            "Q_heat": q_total,
        }

    # ---- 通道排布确定性设计（M-6）----
    # 排布约定：N 条等宽通道沿周向“等周长”排布（N·w ≈ 2π·r_mid，且 w = 2h），
    # 总流通面积由目标流速确定 A_total = Q_vol/v，于是
    #     h = A_total/(2π·r_mid)，w = 2h，N = round(π·r_mid/h)。
    # 目标流速取工业推荐带 8–15 m/s（v_design 越界时钳入并告警）；
    # 热壁超温时按 ×1.15 提高流速直至 v_max，仍超温则取热壁最低方案并告警。
    # N_init 仅作为通道数上限，不参与初值猜测：同样的输入得到一致、可复现的结果。
    T_target = min(float(T_wall_max), float(liner.get("max_temp", 800.0)))
    T_target = max(T_target, 300.0)
    v_try = float(v_design)
    if not (V_RECOMMENDED_VMIN <= v_try <= V_RECOMMENDED_VMAX):
        v_clamped = min(max(v_try, V_RECOMMENDED_VMIN), V_RECOMMENDED_VMAX)
        warnings_list.append(
            f"设计流速 {v_try:.1f} m/s 超出工业推荐带 "
            f"{V_RECOMMENDED_VMIN:.0f}–{V_RECOMMENDED_VMAX:.0f} m/s，"
            f"已按 {v_clamped:.1f} m/s 做确定性设计")
        v_try = v_clamped
    r_mid = 0.5 * ((Dc / 2.0) + (Dt / 2.0))

    def _state_for(velocity):
        """按等周长排布确定通道数 N，并求解该 (N, v) 下的几何与壁温。"""
        a_total = max(Q_vol / max(velocity, 1e-6), 1e-12)
        h_fill = a_total / (2.0 * math.pi * r_mid)
        n_fill = int(max(3.0, round(math.pi * r_mid / max(h_fill, 1e-6))))
        n_use = int(max(1, min(n_fill, int(N_init),
                               int(max(a_total / min_area, 1.0)))))
        return _evaluate_channels(n_use, velocity)

    state = _state_for(v_try)
    feasible = state["T_wg"] <= T_target + 5.0
    for _outer in range(24):
        if feasible:
            break
        v_next = min(v_try * 1.15, v_max)
        if v_next <= v_try * 1.0001:
            break
        v_try = v_next
        st_try = _state_for(v_try)
        if st_try["T_wg"] <= T_target + 5.0:
            state, feasible = st_try, True
            break
        if st_try["T_wg"] < state["T_wg"]:
            state = st_try
    if not feasible:
        warnings_list.append(
            f"冷却自整定未收敛：最终热壁 {state['T_wg']:.0f} K > 目标 {T_target:.0f} K，"
            "已取流速上限内热壁最低的方案（建议减薄内衬或改用高导热内衬材料）")
    N = state["N"]
    h = state["h"]
    w = state["w"]
    area_per = state["area_per"]
    Dh = state["Dh"]
    Re = state["Re"]
    Nu = state["Nu"]
    f_friction = state["f_friction"]
    h_c = state["h_conv"]
    T_wg = state["T_wg"]
    T_wc = state["T_wc"]
    T_out = state["T_out"]
    T_cool_avg = state["T_cool_avg"]
    q_flux = state["q_flux"]
    q_avg = state["q_avg"]
    Q_heat = state["Q_heat"]
    v = state["v_actual"]

    # --- 压降（使用最终一致的速度/摩擦系数） ---
    r_mean = 0.5 * ((Dc / 2.0) + (Dt / 2.0))
    L_axial = L_cyl + L_con + L_div
    L_channel = math.hypot(L_axial, 2.0 * math.pi * r_mean * max(coils, 1))
    dynamic = 0.5 * rho * v * v
    dp_friction = f_friction * (L_channel / max(Dh, 1e-9)) * dynamic
    dp_bend = BEND_LOSS_COEFF * dynamic * max(2.0 * coils, 0.0)
    dp_minor = 1.5 * dynamic
    dp = dp_friction + dp_bend + dp_minor

    # --- 沸腾 / CHF 评估 ---
    boiling = False
    CHF = float("inf")
    margin_CHF = 1.0
    if Pc < P_crit * 0.8 and T_out > T_boil:
        boiling = True
        # 甲烷 CHF 量级约 2.5 MW/m²（Zuber/Davidson 量级），不是 250 kW/m²
        CHF = max(2.5e6 * (1.0 - 0.5 * (T_out - T_boil) / max(T_crit - T_boil, 1.0)), 5.0e4)
        margin_CHF = 1.0 - q_flux / CHF
        warnings_list.append(
            f"冷却剂出口温度 {T_out:.0f} K 高于沸点 {T_boil:.0f} K，可能发生沸腾")

    # --- 告警 ---
    if T_wg > liner.get("max_temp", 800.0) + 5.0:
        warnings_list.append(
            f"热壁温度 {T_wg:.0f} K 超过内衬 {liner.get('name', '')} 许用温度 "
            f"{liner.get('max_temp', 800.0):.0f} K，建议减薄内衬或提高冷却剂流量")
    if v > 25.0:
        warnings_list.append(f"冷却流速 {v:.1f} m/s 偏高，泵功率与压降会显著增加")
    if dp > dp_max:
        warnings_list.append(f"冷却压降 {dp / 1e6:.2f} MPa 超过建议值 {dp_max / 1e6:.1f} MPa")
    if margin_CHF < 0.0:
        warnings_list.append(
            f"热流密度 {q_flux / 1e6:.1f} MW/m² 已超过临界热流 "
            f"CHF {CHF / 1e6:.1f} MW/m²，存在传热危机风险（需提高冷却流速/通道面积）")
    elif margin_CHF < 0.3:
        warnings_list.append(f"CHF 裕度仅 {margin_CHF * 100:.0f}%")
    if h <= min_ch * 1.0001:
        warnings_list.append("通道尺寸已触及材料最小可打印尺寸，实际换热面积可能不足")

    return {
        "h": h, "w": w, "N": N, "coils": int(coils),
        "m_dot_cool": m_dot_cool,
        "T_in": T_in, "T_out": T_out,
        "boiling": boiling,
        "h_conv": h_c,
        "q_wall": q_flux,
        "q_wall_avg": q_avg,
        "CHF": CHF,
        "margin_CHF": margin_CHF,
        "v_actual": v,
        "Re": Re,
        "Nu": Nu,
        "f_friction": f_friction,
        "Dh": Dh,
        "area_per": area_per,
        "dp": dp,
        "dp_MPa": dp / 1e6,
        "dp_friction": dp_friction,
        "dp_bend": dp_bend,
        "dp_minor": dp_minor,
        "T_wall_est": T_wg,
        "T_wall_gas": T_wg,
        "T_wall_cool": T_wc,
        "T_cool_avg": T_cool_avg,
        "t_liner": t_liner,
        "liner_material": liner.get("name", str(liner_material or material)),
        "liner_material_key": (str(liner_material) if isinstance(liner_material, str) else None),
        "liner_max_temp": float(liner.get("max_temp", 800.0)),
        "h_gas": h_g_eff,
        "h_gas_peak": h_g_throat,
        "Q_heat": Q_heat,
        "supercritical": supercritical,
        "coolant_fraction": coolant_fraction,
        "warnings": warnings_list,
    }


# ===================== 结构设计 =====================


def thickness_design(chamber, material, SF=DEFAULT_SAFETY_FACTOR, T_wall=800.0):
    """薄壁圆筒壁厚设计（含安全系数与温度折减）。返回各段壁厚 [m]。"""
    mat = get_material(material)
    SF = max(float(SF), 1.0)
    T_use = float(np.clip(T_wall, 293.0, mat.get("max_temp", 850.0)))
    sigma_y = float(mat["yield_strength"](T_use))
    sigma_allow = max(sigma_y * TEMP_STRESS_REDUCTION, 1e6)
    Pc = float(chamber["Pc"])
    Rc = float(chamber["Dc"]) / 2.0
    t_base = Pc * Rc * SF / sigma_allow
    t_throat = t_base * 1.3
    t_head = t_base * 1.2
    min_wall = max(float(mat.get("min_wall", HARD_MIN_WALL)), HARD_MIN_WALL * 0.25)
    t_cyl = max(t_base, min_wall)
    return {
        "cylindrical": t_cyl,
        "throat": max(t_throat, min_wall * 1.2),
        "head": max(t_head, min_wall * 1.1),
        "total": t_cyl,
        "sigma_allow": sigma_allow,
        "sigma_yield": sigma_y,
        "SF": SF,
        "T_used": T_use,
    }


def multi_material_design(chamber, inner_material, outer_material,
                          SF=DEFAULT_SAFETY_FACTOR, T_wall=800.0):
    """
    双层壁厚设计：内层（高热导铜合金）+ 外层（镍基高温合金）。

    简化按“两层强度叠加”分担压力载荷（同一应变下两层共同承载）：
        t_total = Pc·Rc·SF / (σ_i + σ_o)
        t_i = t_total·σ_i/(σ_i+σ_o)，t_o = t_total·σ_o/(σ_i+σ_o)
    并施加各材料最小可打印壁厚。该模型偏保守/偏简单，仅用于概念设计。
    """
    inner = get_material(inner_material)
    outer = get_material(outer_material)
    SF = max(float(SF), 1.0)
    Pc = float(chamber["Pc"])
    Rc = float(chamber["Dc"]) / 2.0
    T_use = float(np.clip(T_wall, 293.0, 900.0))

    sigma_i = float(inner["yield_strength"](T_use)) * TEMP_STRESS_REDUCTION
    sigma_o = float(outer["yield_strength"](T_use)) * TEMP_STRESS_REDUCTION
    sigma_i = max(sigma_i, 1e6)
    sigma_o = max(sigma_o, 1e6)

    strength_total = sigma_i + sigma_o
    # 按“等力分担”模型：每层各承担一半压力载荷（F_i = F_o = Pc·Rc·SF/2），
    # t_i = F_i/σ_i。这样 Σσ_i·t_i 严格等于需求载荷，不会因按强度比例分配而缩水。
    load_half = Pc * Rc * SF / 2.0
    t_inner = load_half / max(sigma_i, 1e6)
    t_outer = load_half / max(sigma_o, 1e6)
    min_i = float(inner.get("min_wall", HARD_MIN_WALL * 0.4))
    min_o = float(outer.get("min_wall", HARD_MIN_WALL * 0.5))
    if t_inner < min_i or t_outer < min_o:
        # 按强度比例补足不足部分（保持总承载力不变）
        need_i = max(0.0, min_i - t_inner)
        need_o = max(0.0, min_o - t_outer)
        # 每层每单位强度可提供的壁厚 = t/sigma
        cap_i = t_inner / max(sigma_i, 1e-6)
        cap_o = t_outer / max(sigma_o, 1e-6)
        for _ in range(8):
            if need_i <= 0 and need_o <= 0:
                break
            if need_i > 0 and cap_o > 0:
                give = min(need_i, cap_o * sigma_o)
                t_outer -= give
                t_inner += give
                cap_o -= give / max(sigma_o, 1e-6)
                need_i -= give
            if need_o > 0 and cap_i > 0:
                give = min(need_o, cap_i * sigma_i)
                t_inner -= give
                t_outer += give
                cap_i -= give / max(sigma_i, 1e-6)
                need_o -= give
        if need_i > 0 or need_o > 0:
            extra = max(need_i, need_o)
            t_inner += extra * sigma_i / max(strength_total, 1e-6)
            t_outer += extra * sigma_o / max(strength_total, 1e-6)
    t_inner = max(t_inner, 0.002)
    t_outer = max(t_outer, 0.003)
    total = t_inner + t_outer
    if total < HARD_MIN_WALL:
        # 总壁厚不足时按强度比例整体加厚到下限
        s = HARD_MIN_WALL / total
        t_inner *= s
        t_outer *= s
        total = t_inner + t_outer
    return {
        "inner": t_inner,
        "outer": t_outer,
        "total": total,
        "sigma_inner": sigma_i,
        "sigma_outer": sigma_o,
        "SF": SF,
        "T_used": T_use,
    }


def stress_analysis(chamber, t_wall, material, T_wall=800.0, liner_material=None):
    """
    简化应力评估：薄壁圆筒压力应力 + 壁厚方向温差热应力 + von Mises。

    热应力使用冷却模块给出的热壁 / 冷壁温度差：
        σ_th = E·α·ΔT_wall / (2(1-ν))
    （原版使用 E·α·(T_wall-293)，相当于完全约束，会高估数倍。）
    """
    mat = get_material(material)
    liner = get_material(liner_material) if liner_material else mat
    try:
        Pc = float(chamber.get("Pc", 0.0))
        if "Dc" in chamber and chamber["Dc"]:
            Rc = float(chamber["Dc"]) / 2.0
        elif "Dt" in chamber and chamber["Dt"]:
            Rc = float(chamber["Dt"]) * math.sqrt(DEFAULT_CONTRACTION_RATIO) / 2.0
        else:
            return {"error": "缺少燃烧室直径", "margin": 0.0, "total_stress": 0.0}

        t = max(float(t_wall), 1e-6)
        sigma_hoop = Pc * Rc / t
        sigma_axial = Pc * Rc / (2.0 * t)

        T_wg = float(chamber.get("T_wall_gas", chamber.get("T_wall_est", T_wall)))
        T_wc = float(chamber.get("T_wall_cool", T_wg))
        delta_T = max(T_wg - T_wc, 0.0)
        if delta_T <= 0.0:
            delta_T = max(0.25 * (T_wg - 293.0), 0.0)

        E = float(liner.get("youngs_modulus", 200e9))
        alpha = float(liner.get("thermal_expansion", 1.2e-5))
        nu = float(liner.get("poisson", 0.3))
        sigma_thermal = E * alpha * delta_T / (2.0 * (1.0 - nu))

        # 热应力对环向/轴向均为压应力（热壁受压），这里按最保守的叠加方式：
        sigma_h_total = sigma_hoop + sigma_thermal
        sigma_a_total = sigma_axial + sigma_thermal
        sigma_vm = math.sqrt(max(sigma_h_total ** 2 + sigma_a_total ** 2 -
                                 sigma_h_total * sigma_a_total, 0.0))
        sigma_y = float(mat["yield_strength"](float(np.clip(T_wg, 293.0, 900.0))))
        margin = sigma_y / max(sigma_vm, 1e-6) - 1.0
        return {
            "hoop_stress": sigma_hoop / 1e6,
            "axial_stress": sigma_axial / 1e6,
            "thermal_stress": sigma_thermal / 1e6,
            "von_mises": sigma_vm / 1e6,
            "total_stress": sigma_vm / 1e6,
            "margin": float(margin),
            "safety_factor": float(sigma_y / max(sigma_vm, 1e-6)),
            "yield_strength": sigma_y / 1e6,
            "T_wall_used": T_wg,
            "T_wall_cool": T_wc,
            "delta_T_wall": delta_T,
            "liner_material": liner.get("name", ""),
        }
    except Exception as exc:  # 明确的错误返回，避免 GUI 崩溃
        return {"error": str(exc), "margin": 0.0, "total_stress": 0.0,
                "hoop_stress": 0.0, "axial_stress": 0.0, "thermal_stress": 0.0,
                "von_mises": 0.0, "T_wall_used": float(T_wall)}


# ===================== 几何生成 =====================


def conical_nozzle(Dt, De, L_div, n=200):
    """锥形喷管型面 (r, z)，z ∈ [0, L_div]。"""
    Rt, Re = float(Dt) / 2.0, float(De) / 2.0
    n = max(int(n), 3)
    z = np.linspace(0.0, float(L_div), n)
    r = Rt + (Re - Rt) * z / max(float(L_div), 1e-12)
    return np.column_stack([r, z])


def convergent_witoszynski(Dc, Dt, L_con, n=50):
    """Witoszynski 收敛段型面 (r, z)，z ∈ [0, L_con]。"""
    Rc, Rt = float(Dc) / 2.0, float(Dt) / 2.0
    n = max(int(n), 3)
    L_con = max(float(L_con), 1e-9)
    z = np.linspace(0.0, L_con, n)
    ratio = (Rt / Rc) ** 2
    x = (L_con - z) / L_con
    r = Rt / np.sqrt(np.maximum(1.0 - (1.0 - ratio) * x ** 3, 1e-12))
    r[0] = Rc
    r[-1] = Rt
    r = np.minimum.accumulate(r)  # 保证单调收敛
    r[0] = Rc
    r[-1] = Rt
    return np.column_stack([r, z])


def rao_nozzle(Dt, De, L_div, k, M_e, n=200):
    """
    钟形喷管型面近似（三次贝塞尔）：喉部切角 30°，出口切角按出口马赫数
    对应的 Prandtl-Meyer 角并限制在 4°–15°，长度按 80% 锥形喷管。
    """
    Rt, Re = float(Dt) / 2.0, float(De) / 2.0
    L_div = max(float(L_div), 1e-6)
    n = max(int(n), 8)
    k = float(k)
    M_e = max(float(M_e), 1.01)
    nu_e = math.sqrt((k + 1.0) / (k - 1.0)) * math.atan(
        math.sqrt((k - 1.0) / (k + 1.0) * (M_e * M_e - 1.0))) - math.atan(math.sqrt(M_e * M_e - 1.0))
    theta_n = math.radians(30.0)
    theta_e = float(np.clip(nu_e, math.radians(4.0), math.radians(15.0)))

    P0 = np.array([Rt, 0.0])
    P3 = np.array([Re, L_div])
    P1 = P0 + (L_div / 3.0) * np.array([math.tan(theta_n), 1.0])
    P2 = P3 - (L_div / 3.0) * np.array([math.tan(theta_e), 1.0])
    # 控制点必须落在单调区间内，否则退化为直线
    if not (P0[1] < P1[1] < P2[1] < P3[1]) or P2[0] < P1[0]:
        P1 = P0 + (P3 - P0) / 3.0
        P2 = P0 + 2.0 * (P3 - P0) / 3.0

    t = np.linspace(0.0, 1.0, n)
    r = ((1 - t) ** 3) * P0[0] + 3 * ((1 - t) ** 2) * t * P1[0] + \
        3 * (1 - t) * (t ** 2) * P2[0] + (t ** 3) * P3[0]
    z = ((1 - t) ** 3) * P0[1] + 3 * ((1 - t) ** 2) * t * P1[1] + \
        3 * (1 - t) * (t ** 2) * P2[1] + (t ** 3) * P3[1]
    r = np.clip(r, Rt, Re)
    r = np.maximum.accumulate(r)
    r[0] = Rt
    r[-1] = Re
    z = np.maximum.accumulate(z)
    z[0] = 0.0
    z[-1] = L_div
    return np.column_stack([r, z])


def _revolve_mesh(profile_points, sections=60):
    """
    把 (r, z) 型线绕 z 轴旋转成实体网格（自行实现，不依赖 shapely）。

    型线两端自动闭合到轴线，得到水密实体。
    """
    pts = np.asarray(profile_points, dtype=float)
    if pts.ndim != 2 or pts.shape[1] != 2:
        raise ValueError("型线必须是 (N,2) 的 (r,z) 数组")
    pts = pts[np.all(np.isfinite(pts), axis=1)]
    if len(pts) < 2:
        raise ValueError("型线点数不足")
    # 按 z 排序并去重
    order = np.argsort(pts[:, 1], kind="stable")
    pts = pts[order]
    keep = [0]
    for i in range(1, len(pts)):
        if abs(pts[i, 0] - pts[keep[-1], 0]) > 1e-12 or abs(pts[i, 1] - pts[keep[-1], 1]) > 1e-12:
            keep.append(i)
    pts = pts[keep]
    if len(pts) < 2:
        raise ValueError("型线点数不足")

    z0, z1 = float(pts[0, 1]), float(pts[-1, 1])
    loop = np.vstack([[0.0, z0], pts, [0.0, z1]])
    # 去掉相邻重复点
    keep = [0]
    for i in range(1, len(loop)):
        if not np.allclose(loop[i], loop[keep[-1]], atol=1e-12):
            keep.append(i)
    loop = loop[keep]
    if np.allclose(loop[0], loop[-1]):
        loop = loop[:-1]
    if len(loop) < 3:
        raise ValueError("旋转体型线退化")

    S = max(int(sections), 8)
    theta = np.linspace(0.0, 2.0 * math.pi, S, endpoint=False)
    cos_t = np.cos(theta)
    sin_t = np.sin(theta)

    n = len(loop)
    pole = loop[:, 0] <= 1e-9
    counts = np.where(pole, 1, S)
    starts = np.concatenate(([0], np.cumsum(counts)[:-1])).astype(np.int64)
    total = int(np.sum(counts))
    verts = np.empty((total, 3), dtype=float)
    for i in range(n):
        if pole[i]:
            verts[starts[i]] = (0.0, 0.0, loop[i, 1])
        else:
            r, z = float(loop[i, 0]), float(loop[i, 1])
            verts[starts[i]:starts[i] + S] = np.column_stack(
                [r * cos_t, r * sin_t, np.full(S, z)])

    # 环间三角面一次性向量化生成（原逐环逐段 Python 双重循环在本机占数秒）。
    i2 = (np.arange(n) + 1) % n
    j = np.arange(S)
    jn = (j + 1) % S
    starts_i = starts[:, None]
    starts_i2 = starts[i2][:, None]
    pole_i = pole[:, None]
    pole_i2 = pole[i2][:, None]
    a = starts_i + np.where(pole_i, 0, j[None, :])
    b = starts_i + np.where(pole_i, 0, jn[None, :])
    c = starts_i2 + np.where(pole_i2, 0, jn[None, :])
    d = starts_i2 + np.where(pole_i2, 0, j[None, :])
    valid = np.broadcast_to(~(pole_i & pole_i2), a.shape)
    full = valid & np.broadcast_to(~pole_i & ~pole_i2, a.shape)
    head_pole = valid & np.broadcast_to(pole_i & ~pole_i2, a.shape)
    tail_pole = valid & np.broadcast_to(~pole_i & pole_i2, a.shape)
    parts = []
    if np.any(full):
        parts.append(np.stack([a[full], b[full], c[full]], axis=1))
        parts.append(np.stack([a[full], c[full], d[full]], axis=1))
    if np.any(head_pole):
        parts.append(np.stack([a[head_pole], c[head_pole], d[head_pole]], axis=1))
    if np.any(tail_pole):
        parts.append(np.stack([a[tail_pole], b[tail_pole], c[tail_pole]], axis=1))
    if not parts:
        raise ValueError("旋转体网格为空")
    faces = np.concatenate(parts, axis=0)

    mesh = trimesh.Trimesh(vertices=verts, faces=faces,
                           process=False, validate=False)
    if len(mesh.vertices) == 0 or len(mesh.faces) == 0:
        raise ValueError("旋转体网格为空")
    try:
        if mesh.is_watertight and mesh.volume < 0:
            mesh.invert()
    except Exception:
        pass
    mesh.fix_normals()
    return mesh


def revolve_solid(profile_points, sections=60):
    """兼容旧接口：把 (r,z) 型线旋转成实体。"""
    return _revolve_mesh(profile_points, sections=sections)


def _ensure_ccw(pts):
    """保证多边形顶点为逆时针。"""
    pts = np.asarray(pts, dtype=float)
    area = 0.0
    n = len(pts)
    for i in range(n):
        j = (i + 1) % n
        area += pts[i, 0] * pts[j, 1] - pts[j, 0] * pts[i, 1]
    if area < 0:
        pts = pts[::-1]
    return pts


def _section_points(area_per, section_shape="矩形", height_width=None):
    """按面积/形状生成局部截面多边形（u=径向，v=周向）。"""
    area_per = max(float(area_per), 1e-12)
    if height_width is not None:
        h, w = float(height_width[0]), float(height_width[1])
    elif section_shape == "矩形":
        h = math.sqrt(area_per / 2.0)
        w = 2.0 * h
    elif section_shape == "梯形":
        h = math.sqrt(area_per / 1.6)
        w = 2.0 * h
    else:  # 圆形
        r = math.sqrt(area_per / math.pi)
        h = w = 2.0 * r
    h = max(h, 1e-6)
    w = max(w, 1e-6)
    if section_shape == "圆形":
        r = 0.5 * min(h, w)
        pts = [[r * math.cos(a), r * math.sin(a)]
               for a in np.linspace(0.0, 2.0 * math.pi, 16, endpoint=False)]
    elif section_shape == "梯形":
        w_bottom = w
        w_top = 0.6 * w
        pts = [[-h / 2.0, -w_bottom / 2.0], [-h / 2.0, w_bottom / 2.0],
               [h / 2.0, w_top / 2.0], [h / 2.0, -w_top / 2.0]]
    else:
        pts = [[-h / 2.0, -w / 2.0], [-h / 2.0, w / 2.0],
               [h / 2.0, w / 2.0], [h / 2.0, -w / 2.0]]
    pts = np.asarray(pts, dtype=float)
    # 非矩形截面（梯形/圆形）按解析 h·w 推导时，若显式传入 height_width，
    # 实际面积会偏离 area_per（冷却模型按 h·w 计算流量/换热）。
    # 这里统一按面积缩放，保证截面面积严格等于 area_per。
    if section_shape != "矩形" and len(pts) >= 3:
        a2 = 0.0
        for i in range(len(pts)):
            j = (i + 1) % len(pts)
            a2 += pts[i, 0] * pts[j, 1] - pts[j, 0] * pts[i, 1]
        a2 = abs(a2) * 0.5
        if a2 > 1e-18:
            s = math.sqrt(max(area_per, 1e-18) / a2)
            pts = pts * s
            h = h * s
            w = w * s
    return _ensure_ccw(pts), h, w


def _sweep_mesh(path_points, section, caps=True):
    """沿路径扫掠封闭截面，生成水密网格（径向-周向局部坐标）。"""
    path = np.asarray(path_points, dtype=float)
    section = np.asarray(section, dtype=float)
    if path.ndim != 2 or path.shape[1] != 3 or len(path) < 2:
        return None
    m = len(section)
    if m < 3:
        return None
    P = len(path)
    tangents = np.gradient(path, axis=0)
    norms = np.linalg.norm(tangents, axis=1, keepdims=True)
    tangents = tangents / np.maximum(norms, 1e-12)

    verts = np.zeros((P, m, 3), dtype=float)
    z_axis = np.array([0.0, 0.0, 1.0])
    for i in range(P):
        t = tangents[i]
        radial = np.array([path[i, 0], path[i, 1], 0.0])
        rn = np.linalg.norm(radial)
        if rn < 1e-9:
            radial = np.array([1.0, 0.0, 0.0])
        else:
            radial = radial / rn
        n = radial - np.dot(radial, t) * t
        if np.linalg.norm(n) < 0.1:
            n = z_axis - np.dot(z_axis, t) * t
        nn = np.linalg.norm(n)
        if nn < 1e-9:
            return None
        n = n / nn
        b = np.cross(t, n)
        bn = np.linalg.norm(b)
        if bn < 1e-9:
            return None
        b = b / bn
        for k in range(m):
            u, v = section[k]
            verts[i, k] = path[i] + u * n + v * b

    faces = []
    for i in range(P - 1):
        for k in range(m):
            k2 = (k + 1) % m
            a = i * m + k
            b = i * m + k2
            c = (i + 1) * m + k2
            d = (i + 1) * m + k
            faces.append([a, b, c])
            faces.append([a, c, d])

    verts_flat = verts.reshape(-1, 3)
    if caps:
        cap0 = len(verts_flat)
        verts_flat = np.vstack([verts_flat, path[0]])
        cap1 = len(verts_flat)
        verts_flat = np.vstack([verts_flat, path[-1]])
        for k in range(m):
            k2 = (k + 1) % m
            faces.append([cap0, k2, k])
            faces.append([cap1, (P - 1) * m + k, (P - 1) * m + k2])

    mesh = trimesh.Trimesh(vertices=verts_flat, faces=np.asarray(faces, dtype=np.int64),
                           process=True, validate=True)
    if len(mesh.vertices) == 0 or len(mesh.faces) == 0:
        return None
    try:
        if mesh.is_watertight and mesh.volume < 0:
            mesh.invert()
    except Exception:
        pass
    mesh.fix_normals()
    return mesh


def create_helical_channel(avg_radius, area_per, pitch, turns, height, segments=40,
                           section_shape="矩形", radius_profile=None, height_width=None):
    """
    生成螺旋冷却通道“刀具”网格（用于与壳体做布尔差集）。

    路径：z 从 0 到 height，绕 z 轴 turns 圈，半径可沿路径变化。
    截面：矩形 / 梯形 / 圆形，位于 (径向, 周向) 平面内。
    """
    turns = float(turns)
    height = float(height)
    area_per = float(area_per)
    if turns <= 0.0 or height <= 0.0 or area_per <= 0.0:
        return trimesh.util.concatenate([])
    n_points = max(int(round(turns * max(int(segments), 6))), 8)
    theta = np.linspace(0.0, 2.0 * math.pi * turns, n_points)
    z = np.linspace(0.0, height, n_points)
    if radius_profile is not None:
        rp = np.asarray(radius_profile, dtype=float)
        if len(rp) == n_points:
            radii = rp
        else:
            radii = np.interp(np.linspace(0.0, 1.0, n_points),
                              np.linspace(0.0, 1.0, len(rp)), rp)
    else:
        radii = np.full(n_points, float(avg_radius))
    radii = np.maximum(radii, 1e-4)
    path = np.column_stack([radii * np.cos(theta), radii * np.sin(theta), z])
    section, h, w = _section_points(area_per, section_shape, height_width)
    mesh = _sweep_mesh(path, section, caps=True)
    if mesh is None or len(mesh.vertices) == 0:
        warnings.warn("螺旋通道扫掠失败，回退到胶囊体方案")
        r_circle = math.sqrt(area_per / math.pi)
        return create_helical_tool_fallback(float(avg_radius), r_circle, pitch,
                                            turns, height, segments)
    _ = (h, w)
    return mesh


def create_helical_tool_fallback(radius, tube_radius, pitch, turns, height, segments_per_turn=30):
    """胶囊体逐段拼接的螺旋通道回退方案（形状略差但稳健）。"""
    turns = float(turns)
    height = float(height)
    tube_radius = float(tube_radius)
    if turns <= 0.0 or height <= 0.0 or tube_radius <= 0.0:
        return trimesh.util.concatenate([])
    n_points = max(int(round(turns * max(int(segments_per_turn), 6))), 4)
    max_cylinders = MAX_FALLBACK_CYLINDERS
    if n_points > max_cylinders:
        warnings.warn(f"回退生成胶囊体数 {n_points} 超过限制 {max_cylinders}，已截断")
        n_points = max_cylinders
    theta = np.linspace(0.0, 2.0 * math.pi * turns, n_points)
    x = radius * np.cos(theta)
    y = radius * np.sin(theta)
    z = np.linspace(0.0, height, n_points)
    points = np.column_stack([x, y, z])
    meshes = []
    for i in range(len(points) - 1):
        p1 = points[i]
        p2 = points[i + 1]
        direction = p2 - p1
        length = float(np.linalg.norm(direction))
        if length < 1e-9:
            continue
        cyl_height = max(length * 1.5 - 2.0 * tube_radius, 0.005)
        cap = capsule(radius=tube_radius, height=cyl_height)
        rot = trimesh.geometry.align_vectors(np.array([0.0, 0.0, 1.0]), direction / length)
        cap.apply_transform(rot)
        cap.apply_translation(p1 + 0.5 * direction)
        meshes.append(cap)
    if not meshes:
        return trimesh.util.concatenate([])
    return trimesh.util.concatenate(meshes)


# ===================== 布尔运算安全包装 =====================


def _clean_meshes(meshes):
    out = []
    for m in meshes or []:
        if m is None:
            continue
        try:
            if len(m.vertices) == 0 or len(m.faces) == 0:
                continue
        except Exception:
            continue
        out.append(m)
    return out


def _try_boolean(operation, meshes):
    """尝试调用 trimesh 布尔运算，兼容不同版本 / 不同引擎。"""
    func = trimesh.boolean.union if operation == "union" else trimesh.boolean.difference
    errors = []
    for engine in (None, "manifold", "blender"):
        try:
            if engine is None:
                result = func(meshes)
            else:
                result = func(meshes, engine=engine)
            if result is not None and len(result.vertices) > 0:
                return result
            errors.append(f"{engine or 'auto'}: 空结果")
        except TypeError:
            continue
        except Exception as exc:
            errors.append(f"{engine or 'auto'}: {exc}")
    if errors:
        warnings.warn("布尔运算失败：" + "；".join(errors))
    return None


def safe_boolean_union(meshes, log_warning=None):
    """安全并集：失败时逐对合并，再失败则拼接网格（尽量保留全部特征）。"""
    fixed = _clean_meshes(meshes)
    if not fixed:
        return None
    if len(fixed) == 1:
        return fixed[0]
    result = _try_boolean("union", fixed)
    if result is not None:
        return result
    # 逐对合并
    try:
        result = fixed[0]
        for m in fixed[1:]:
            merged = _try_boolean("union", [result, m])
            if merged is not None:
                result = merged
            else:
                result = trimesh.util.concatenate([result, m])
        warnings.warn("布尔并集使用逐对合并完成")
        return result
    except Exception as exc:
        msg = f"布尔并集失败({exc})，已退化为网格拼接，部分重叠面可能保留"
        warnings.warn(msg)
        if log_warning:
            log_warning(msg)
        return trimesh.util.concatenate(fixed)


def safe_boolean_difference(meshes, log_warning=None, raise_on_failure=False):
    """安全差集：失败时逐对差集，仍失败则返回原网格并告警。"""
    fixed = _clean_meshes(meshes)
    if len(fixed) < 2:
        return fixed[0] if fixed else None
    result = _try_boolean("difference", fixed)
    if result is not None:
        return result
    try:
        result = fixed[0]
        for m in fixed[1:]:
            sub = _try_boolean("difference", [result, m])
            if sub is not None:
                result = sub
            else:
                raise RuntimeError("逐个差集失败")
        warnings.warn("布尔差集使用逐个差集完成")
        return result
    except Exception as exc:
        msg = f"布尔差集失败({exc})，返回原网格，挖空特征可能丢失"
        warnings.warn(msg)
        if log_warning:
            log_warning(msg)
        if raise_on_failure:
            raise RuntimeError(msg)
        return fixed[0]


# ===================== 安装接口 =====================


def _axis_transform(direction):
    """把 +z 轴对齐到 direction 的旋转矩阵。"""
    z_axis = np.array([0.0, 0.0, 1.0])
    target = np.asarray(direction, dtype=float)
    norm = float(np.linalg.norm(target))
    if norm < 1e-12:
        target = z_axis.copy()
    else:
        target = target / norm
    return trimesh.geometry.align_vectors(z_axis, target)


def _oriented_cylinder(radius, height, direction, center):
    solid = cylinder(radius=float(radius), height=float(height))
    solid.apply_transform(_axis_transform(direction))
    solid.apply_translation(np.asarray(center, dtype=float))
    return solid


def _flange_seal_layout(flange_radius, pipe_outer_r, hole_radius):
    """
    计算法兰上"螺栓孔圆 + 密封槽环"的径向布局（M-7 修复）。

    保证：螺栓孔带与密封槽环不重叠，且与管外径、法兰边缘各留出安全边距。
    返回 (hole_circle_radius, seal_inner_radius, seal_outer_radius)；
    径向空间不足时密封槽返回 (hole_circle_radius, None, None)。
    """
    flange_radius = float(flange_radius)
    pipe_outer_r = float(pipe_outer_r)
    hole_radius = float(hole_radius)
    hole_circle = 0.7 * flange_radius
    land = max(0.001, 0.06 * flange_radius)
    seal_width = max(0.0012, 0.25 * pipe_outer_r)
    # 优先把密封槽布置在螺栓孔圆外侧
    seal_outer = flange_radius - land
    seal_inner = seal_outer - seal_width
    if seal_inner < hole_circle + hole_radius + land:
        # 外侧空间不足 → 布置到螺栓孔圆内侧（管外径之外）
        seal_inner = pipe_outer_r + land
        seal_outer = min(seal_inner + seal_width,
                         hole_circle - hole_radius - land)
    if seal_outer - seal_inner < 0.0008:
        return hole_circle, None, None
    return hole_circle, seal_inner, seal_outer


def _flange_tools(center, radius, thickness, direction=(1, 0, 0),
                  hole_radius=0.002, hole_count=6, hole_circle_radius=None):
    """返回 (法兰实体, 孔洞网格)。hole_circle_radius 缺省为 0.7*radius。"""
    center = np.asarray(center, dtype=float)
    direction = np.asarray(direction, dtype=float)
    rot = _axis_transform(direction)
    flange = cylinder(radius=float(radius), height=float(thickness))
    flange.apply_transform(rot)
    flange.apply_translation(center)
    circle = (float(radius) * 0.7 if hole_circle_radius is None
              else float(hole_circle_radius))
    holes = []
    if hole_radius and hole_radius > 0 and hole_count and hole_count > 0:
        for i in range(int(hole_count)):
            angle = 2.0 * math.pi * i / int(hole_count)
            local_pos = np.array([circle * math.cos(angle),
                                  circle * math.sin(angle), 0.0])
            global_pos = trimesh.transform_points([local_pos], rot)[0]
            hole = cylinder(radius=float(hole_radius), height=float(thickness) * 2.0)
            hole.apply_transform(rot)
            hole.apply_translation(center + global_pos)
            holes.append(hole)
    holes_mesh = trimesh.util.concatenate(holes) if holes else None
    return flange, holes_mesh


def _seal_ring_tool(center, radius, width, depth, direction=(1, 0, 0)):
    """返回环形密封槽刀具（沿 -direction 切入）。"""
    center = np.asarray(center, dtype=float)
    direction = np.asarray(direction, dtype=float)
    norm = float(np.linalg.norm(direction))
    direction = direction / norm if norm > 1e-12 else np.array([1.0, 0.0, 0.0])
    rot = _axis_transform(direction)
    outer = cylinder(radius=float(radius), height=float(depth))
    inner = cylinder(radius=max(float(radius) - float(width), 1e-5), height=float(depth))
    outer.apply_transform(rot)
    inner.apply_transform(rot)
    tool_center = center - direction * (float(depth) / 2.0)
    outer.apply_translation(tool_center)
    inner.apply_translation(tool_center)
    return outer, inner


def add_flange(mesh, center, radius, thickness, direction=(1, 0, 0),
               hole_radius=0.002, hole_count=6, log_warning=None):
    """在 mesh 上添加带螺栓孔法兰。"""
    if mesh is None or len(mesh.vertices) == 0:
        return mesh
    if hole_count <= 0:
        return safe_boolean_union([mesh, _oriented_cylinder(radius, thickness, direction, center)],
                                  log_warning)
    flange, holes = _flange_tools(center, radius, thickness, direction, hole_radius, hole_count)
    if holes is not None:
        flange = safe_boolean_difference([flange, holes], log_warning)
    return safe_boolean_union([mesh, flange], log_warning)


def add_boss(mesh, center, radius, height, direction=(1, 0, 0), log_warning=None):
    """在 mesh 上添加凸台。"""
    if mesh is None or len(mesh.vertices) == 0:
        return mesh
    boss = _oriented_cylinder(radius, height, direction, center)
    return safe_boolean_union([mesh, boss], log_warning)


def add_seal_groove(mesh, center, radius, width, depth, direction=(1, 0, 0), log_warning=None):
    """在 mesh 上切环形密封槽。"""
    if mesh is None or len(mesh.vertices) == 0:
        return mesh
    if width <= 0 or depth <= 0 or radius <= width:
        return mesh
    outer, inner = _seal_ring_tool(center, radius, width, depth, direction)
    ring_tool = safe_boolean_difference([outer, inner], log_warning)
    if ring_tool is None:
        return mesh
    result = safe_boolean_difference([mesh, ring_tool], log_warning)
    return result if result is not None else mesh


# ===================== 打印性检查 =====================


def check_printability(mesh, build_direction=(0, 0, 1),
                       overhang_angle=DEFAULT_OVERHANG_ANGLE,
                       min_wall=HARD_MIN_WALL, print_settings=None):
    """
    打印性检查（向量化、面积加权）：
      * 悬垂：法向朝下且与水平面夹角小于 overhang_angle 的面积占比；
      * 是否水密。

    说明：整机最小外形尺寸检查没有物理意义（外形尺寸恒大于壁厚），已移除；
    逐点局部壁厚扫描需要射线加速库（rtree/embree），当前环境不可用，
    min_wall 参数保留仅为兼容旧调用。
    """
    warnings_list = []
    if mesh is None or getattr(mesh, "vertices", None) is None or len(mesh.vertices) == 0:
        return ["模型为空"]
    try:
        normals = np.asarray(mesh.face_normals, dtype=float)
        areas = np.asarray(mesh.area_faces, dtype=float)
    except Exception:
        return ["无法读取网格面信息"]
    up = np.asarray(build_direction, dtype=float)
    norm = float(np.linalg.norm(up))
    if norm < 1e-12:
        up = np.array([0.0, 0.0, 1.0])
    else:
        up = up / norm
    cos_thresh = -math.cos(math.radians(float(overhang_angle)))
    n_z = normals @ up
    over_mask = n_z < cos_thresh
    # 与打印平台接触的底面不算悬垂（即使法向朝下）
    try:
        layer = float((print_settings or {}).get("layer_height", DEFAULT_LAYER_HEIGHT))
    except Exception:
        layer = DEFAULT_LAYER_HEIGHT
    try:
        verts = np.asarray(mesh.vertices, dtype=float)
        z_axis = verts @ up
        min_z = float(np.min(z_axis))
        face_centers = verts[mesh.faces].mean(axis=1)
        zc = face_centers @ up
        bed_mask = zc < min_z + max(layer, 1e-6) * 2.0
        over_mask = over_mask & (~bed_mask)
    except Exception:
        pass
    total_area = float(np.sum(areas))
    if total_area > 0:
        over_ratio = float(np.sum(areas[over_mask])) / total_area
        if over_ratio > 0.02:
            warnings_list.append(
                f"悬垂面积占比 {over_ratio * 100:.1f}%（>{overhang_angle:.0f}° 需支撑）")

    try:
        if not mesh.is_watertight:
            warnings_list.append("模型非水密，打印前建议修复")
    except Exception:
        pass
    return warnings_list


def generate_support_structure(mesh, build_direction=(0, 0, 1),
                               overhang_angle=DEFAULT_OVERHANG_ANGLE,
                               support_radius=None, support_spacing=None,
                               max_supports=None):
    """
    按悬垂面生成柱状支撑（网格化去重，避免 O(n²)）。

    support_radius / support_spacing / max_supports 缺省时按模型外廓尺寸
    缩放（L-6）：以最大外廓相对 0.6 m 的倍数缩放半径与间距，数量上限
    随面积缩放并封顶 400——小模型保持原默认，大尺寸发动机（如 1 MN 级）
    也能得到足够支撑，同时避免 GUI 卡死。
    """
    if mesh is None or len(mesh.vertices) == 0 or len(mesh.faces) == 0:
        return trimesh.util.concatenate([])
    if support_radius is None or support_spacing is None or max_supports is None:
        try:
            extent = float(np.max(np.asarray(mesh.extents, dtype=float)))
        except Exception:
            extent = 0.6
        scale = float(np.clip(extent / 0.6, 0.5, 5.0))
        if support_radius is None:
            support_radius = 0.002 * scale
        if support_spacing is None:
            support_spacing = 0.008 * scale
        if max_supports is None:
            max_supports = int(min(400, max(150, round(150.0 * scale * scale))))
    normals = np.asarray(mesh.face_normals, dtype=float)
    faces = np.asarray(mesh.faces)
    vertices = np.asarray(mesh.vertices)
    up = np.asarray(build_direction, dtype=float)
    up = up / max(float(np.linalg.norm(up)), 1e-12)
    cos_thresh = -math.cos(math.radians(float(overhang_angle)))
    mask = (normals @ up) < cos_thresh
    if not np.any(mask):
        return trimesh.util.concatenate([])
    centers = vertices[faces[mask]].mean(axis=1)
    min_z = float(np.min(vertices[:, 2]))
    centers = centers[centers[:, 2] > min_z + 0.002]
    if len(centers) == 0:
        return trimesh.util.concatenate([])
    grid = {}
    spacing = max(float(support_spacing), 1e-4)
    for c in centers:
        key = (round(c[0] / spacing), round(c[1] / spacing))
        if key not in grid:
            grid[key] = c
        if len(grid) >= max_supports:
            break
    supports = []
    for c in grid.values():
        height = max(float(c[2]) - min_z + 0.002, 0.004)
        support = cylinder(radius=float(support_radius), height=height)
        support.apply_translation([c[0], c[1], min_z + height / 2.0])
        supports.append(support)
    if not supports:
        return trimesh.util.concatenate([])
    return trimesh.util.concatenate(supports)


def _merge_supports(merged, log_warning=None):
    """
    支撑并集结果检查（M-12）。

    布尔并集只会融合真正相交的实体；部分支撑柱可能仅与主体"接触"而保留为
    独立壳体分量。这里按连通分量统计：
      * 极小的碎片分量（< 主主体体积的 2%，且体积很小）直接剔除；
      * 其余独立分量保留（打印时仍可支撑），但给出告警说明数量，
        提示模型不是单一实体。
    """
    if merged is None or len(getattr(merged, "vertices", [])) == 0:
        return merged
    try:
        parts = merged.split(only_watertight=False)
    except Exception:
        return merged
    if parts is None or len(parts) <= 1:
        return merged
    try:
        vols = [abs(float(p.volume)) for p in parts]
    except Exception:
        return merged
    main_idx = int(np.argmax(vols))
    main_vol = max(vols[main_idx], 1e-12)
    keep = [main_idx]
    dropped = 0
    for i, vol in enumerate(vols):
        if i == main_idx:
            continue
        if vol < 1e-9 and vol < 0.02 * main_vol:
            dropped += 1      # 布尔残渣级碎片
        else:
            keep.append(i)
    if dropped:
        if log_warning is not None:
            log_warning(f"支撑并集残留 {dropped} 个微小碎片分量，已剔除")
        try:
            merged = trimesh.util.concatenate([parts[i] for i in keep])
            parts = merged.split(only_watertight=False)
        except Exception:
            return merged
    if len(parts) > 1 and log_warning is not None:
        log_warning(
            f"支撑并集后仍有 {len(parts)} 个独立实体（部分支撑柱仅与主体接触、"
            "未发生布尔融合），打印仍可用，但模型不是单一实体")
    return merged


# ===================== 性能曲线 =====================


def standard_atmosphere(altitude):
    """
    ISA 国际标准大气压 [Pa]，输入高度 [m]（可为数组）。

    分层模型（L-1）：0–11 km 对流层（−6.5 K/km）、11–20 km 等温层
    （216.65 K）、20–32 km（+1.0 K/km）；32 km 以上按最上层公式外推，
    仅供量级参考（对 Isp 的影响 <0.01%）。
    """
    h = np.asarray(altitude, dtype=float)
    h = np.clip(h, -500.0, 80000.0)
    h_tropo = np.minimum(h, 11000.0)
    p_tropo = 101325.0 * np.maximum(1.0 - 2.25577e-5 * h_tropo, 1e-6) ** 5.25588
    p_iso = 22632.06 * np.exp(-(np.maximum(h, 11000.0) - 11000.0) / 6341.6)
    p = np.where(h <= 11000.0, p_tropo, p_iso)
    # 20–32 km 层：p = p20·(T/T20)^(−g/(L·R))，T = 216.65 + (h−20000)/1000
    t_mid = 216.65 + (h - 20000.0) / 1000.0
    p_mid = 5474.89 * np.maximum(t_mid / 216.65, 1e-6) ** (-34.1632)
    return np.where(h > 20000.0, p_mid, p)


def performance_curves(chamber, altitudes=None):
    """推力 / 比冲随高度变化。"""
    if altitudes is None:
        altitudes = np.linspace(0.0, 50000.0, 20)
    altitudes = np.asarray(altitudes, dtype=float)
    M_e = float(chamber.get("M_e", 1.01))
    k = float(chamber.get("k", 1.2))
    ar_e = float(chamber.get("ar_e", 40.0))
    Pc = float(chamber.get("Pc", 6e6))
    c_star = float(chamber.get("c_star", 1500.0))
    eta = float(chamber.get("eta_noz", 0.97))
    At = float(chamber.get("At", 0.0))
    Cf_vac = thrust_coeff_vac(M_e, k, ar_e)
    Isp_vac_ideal = Cf_vac * c_star / G0
    p_amb = standard_atmosphere(altitudes)
    Cf = Cf_vac - ar_e * p_amb / max(Pc, 1e-9)
    Isp = np.maximum(Cf * c_star / G0 * eta, 0.0)
    thrust = Cf * Pc * At * eta if At > 0 else np.zeros_like(Isp)
    results = []
    for i, alt in enumerate(altitudes):
        results.append({
            "altitude": float(alt),
            "Isp": float(Isp[i]),
            "Isp_vac": float(Isp_vac_ideal * eta),
            "p_amb": float(p_amb[i]),
            "Cf": float(Cf[i]),
            "thrust": float(thrust[i]),
        })
    return results


def design_optimization(objective_func, bounds, args=(), maxiter=30, popsize=8,
                        seed=None, tol=0.005):
    """差分进化优化（带合理默认迭代次数，避免 GUI 卡死）。"""
    return differential_evolution(
        objective_func, bounds, args=args, maxiter=int(maxiter),
        popsize=int(popsize), tol=float(tol), seed=seed, polish=True,
        updating="immediate", workers=1)


# ===================== 参数扫描 =====================


def parameter_scan(thrust_base, param_ranges, steps=10, callback=None,
                   fuel_type="甲烷", oxidizer_type="液氧",
                   material="Inconel718_HT", coolant="甲烷",
                   sea_level=True, nozzle_type="钟形"):
    """
    二维参数扫描（室压 × 混合比）。

    返回每个有效设计点的字典列表；callback 接收 0–100 的进度百分比。
    """
    steps = max(int(steps), 2)
    pc_range = param_ranges.get("Pc", (4e6, 12e6))
    mr_range = param_ranges.get("mr", (2.5, 4.5))
    pc_vals = np.linspace(float(pc_range[0]), float(pc_range[1]), steps)
    mr_vals = np.linspace(float(mr_range[0]), float(mr_range[1]), steps)
    total = max(len(pc_vals) * len(mr_vals), 1)
    count = 0
    results = []
    for Pc in pc_vals:
        for mr in mr_vals:
            try:
                chamber = design_chamber(
                    Pc, thrust_base, mr, sea_level=sea_level,
                    nozzle_type=nozzle_type, fuel_type=fuel_type,
                    oxidizer_type=oxidizer_type)
                cool = design_cooling(chamber, material, coolant=coolant,
                                     N_init=120, coils=2)
                t_wall = thickness_design(chamber, material)
                results.append({
                    "Pc": float(Pc) / 1e6,
                    "mr": float(mr),
                    "Isp": float(chamber["Isp"]),
                    "Tc": float(chamber["Tc"]),
                    "Dt": float(chamber["Dt"]) * 1000.0,
                    "N": int(cool["N"]),
                    "t_wall": float(t_wall["cylindrical"]) * 1000.0,
                    "dp": float(cool.get("dp_MPa", 0.0)),
                    "q_wall": float(cool.get("q_wall", 0.0)),
                    "T_out": float(cool.get("T_out", 0.0)),
                    "ar_e": float(chamber["ar_e"]),
                    "warnings": len(cool.get("warnings", [])),
                })
            except Exception as exc:
                warnings.warn(f"扫描点 Pc={Pc / 1e6:.2f}MPa, MR={mr:.2f} 失败: {exc}")
            count += 1
            if callback is not None:
                try:
                    callback(count / total * 100.0)
                except Exception:
                    pass
    return results


# ===================== 敏感度分析 =====================


def sensitivity_analysis(thrust_base, base_Pc, base_mr, variations=0.2,
                         fuel_type="甲烷", oxidizer_type="液氧"):
    """
    敏感度分析：分别扰动室压与混合比，统计比冲变化。

    返回 {参数名: {base, base_Isp, sensitivity [s/%], impact_range}}
    """
    base_chamber = design_chamber(base_Pc, thrust_base, base_mr,
                                  fuel_type=fuel_type, oxidizer_type=oxidizer_type)
    base_Isp = float(base_chamber["Isp"])
    fractions = sorted({float(variations) * 0.5, float(variations)})
    results = {}
    for param_name, base_val in (("Pc", float(base_Pc)), ("mr", float(base_mr))):
        deltas = []
        impacts = []
        for sign in (-1, 1):
            for frac in fractions:
                if sign == -1 and frac == 0:
                    continue
                val = base_val * (1.0 + sign * frac)
                try:
                    if param_name == "Pc":
                        test = design_chamber(val, thrust_base, base_mr,
                                              fuel_type=fuel_type,
                                              oxidizer_type=oxidizer_type)
                    else:
                        test = design_chamber(base_Pc, thrust_base, val,
                                              fuel_type=fuel_type,
                                              oxidizer_type=oxidizer_type)
                    deltas.append(sign * frac * 100.0)
                    impacts.append(float(test["Isp"]))
                except Exception as exc:
                    warnings.warn(f"敏感度分析设计点失败: {param_name}={val:.4g}: {exc}")
        if len(impacts) >= 2:
            sensitivity = (max(impacts) - min(impacts)) / \
                max(max(deltas) - min(deltas), 1e-9)
            results[param_name] = {
                "base": base_val,
                "base_Isp": base_Isp,
                "sensitivity": float(sensitivity),
                "impact_range": (float(min(impacts)), float(max(impacts))),
                "samples": list(zip(deltas, impacts)),
            }
        else:
            warnings.warn(f"敏感度分析参数 {param_name} 数据点不足，跳过")
    return results


# ===================== 项目文件 =====================


def _json_safe(obj):
    """把 numpy / 不可序列化对象递归转换为 JSON 可写类型。"""
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()
                if not isinstance(v, trimesh.Trimesh)}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return _json_safe(obj.tolist())
    if isinstance(obj, (np.floating, np.integer)):
        return _json_safe(obj.item())
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, float):
        return obj if np.isfinite(obj) else None
    if isinstance(obj, (str, int, bool)) or obj is None:
        return obj
    if isinstance(obj, trimesh.Trimesh):
        return None
    warnings.warn(
        f"项目保存：类型 {type(obj).__name__} 无法直接序列化，已转为字符串")
    return str(obj)


def save_project(params, mesh, filepath, injector_mesh=None):
    """保存项目为 .rde（zip：params.json + model.stl + injector.stl + meta.json）。"""
    if mesh is None or len(mesh.vertices) == 0:
        raise ValueError("没有可保存的模型")
    folder = os.path.dirname(os.path.abspath(filepath))
    if folder:
        os.makedirs(folder, exist_ok=True)
    safe_params = _json_safe(params or {})
    with zipfile.ZipFile(filepath, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("params.json", json.dumps(safe_params, ensure_ascii=False, indent=2))
        # STL 便于第三方软件直接打开；PLY 保留索引拓扑，保证项目往返精确
        stl_data = io.BytesIO()
        mesh.export(stl_data, file_type="stl")
        zf.writestr("model.stl", stl_data.getvalue())
        try:
            ply_data = io.BytesIO()
            mesh.export(ply_data, file_type="ply")
            zf.writestr("model.ply", ply_data.getvalue())
        except Exception:
            pass
        if injector_mesh is not None and len(injector_mesh.vertices) > 0:
            inj_data = io.BytesIO()
            injector_mesh.export(inj_data, file_type="stl")
            zf.writestr("injector.stl", inj_data.getvalue())
            try:
                inj_ply = io.BytesIO()
                injector_mesh.export(inj_ply, file_type="ply")
                zf.writestr("injector.ply", inj_ply.getvalue())
            except Exception:
                pass
        meta = {
            "schema": 2,
            "version": __version__,
            "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
    return True


def _finalize_loaded_mesh(mesh):
    """
    STL 为无索引三角网格，读回后顶点可能重复、法向不连续。
    这里做一次合并/清理，尽量恢复水密性（失败也不影响加载）。
    """
    if mesh is None:
        return None
    try:
        if isinstance(mesh, trimesh.Scene):
            mesh = mesh.dump(concatenate=True)
    except Exception:
        pass
    if not isinstance(mesh, trimesh.Trimesh):
        return mesh
    try:
        mesh.merge_vertices()
    except Exception:
        pass
    try:
        if not mesh.is_watertight:
            # STL 往返可能残留零面积面，去掉后才可能恢复水密
            mesh.update_faces(mesh.nondegenerate_faces())
            mesh.remove_unreferenced_vertices()
        if not mesh.is_watertight:
            filled = mesh.fill_holes()
            if (filled is not None and len(filled.vertices) > 0 and
                    len(filled.faces) >= len(mesh.faces)):
                mesh = filled
        mesh = _fix_orientation_safely(mesh)
    except Exception:
        pass
    return mesh


def load_project(filepath):
    """读取 .rde 项目，返回 (params, chamber_mesh, injector_mesh)。"""
    with zipfile.ZipFile(filepath, "r") as zf:
        names = set(zf.namelist())
        if "params.json" not in names:
            raise ValueError("项目文件缺少 params.json")
        params = json.loads(zf.read("params.json").decode("utf-8"))
        if "model.ply" in names:
            # 优先使用 PLY：带索引拓扑，往返后网格/水密性保持不变
            mesh = _finalize_loaded_mesh(
                trimesh.load(io.BytesIO(zf.read("model.ply")), file_type="ply"))
        elif "model.stl" in names:
            mesh = _finalize_loaded_mesh(
                trimesh.load(io.BytesIO(zf.read("model.stl")), file_type="stl"))
        else:
            raise ValueError("项目文件缺少模型（model.ply / model.stl）")
        injector_mesh = None
        if "injector.ply" in names:
            injector_mesh = _finalize_loaded_mesh(
                trimesh.load(io.BytesIO(zf.read("injector.ply")), file_type="ply"))
        elif "injector.stl" in names:
            injector_mesh = _finalize_loaded_mesh(
                trimesh.load(io.BytesIO(zf.read("injector.stl")), file_type="stl"))
    if mesh is None or len(mesh.vertices) == 0:
        raise ValueError("项目中的模型为空")
    return params, mesh, injector_mesh


# ===================== 导出 =====================


def export_for_printing(mesh, filepath, machining_allowance=DEFAULT_MACHINING_ALLOWANCE):
    """
    导出 STL/OBJ/PLY，可沿顶点法向做机加工余量补偿。

    重要：先复制网格，绝不修改调用者的原始模型。
    """
    if mesh is None or len(mesh.vertices) == 0:
        raise ValueError("没有可导出的网格")
    work = mesh.copy()
    try:
        work.process(validate=True)
    except Exception:
        pass
    if not work.is_watertight:
        try:
            filled = work.fill_holes()
            if filled is not None and len(filled.vertices) > 0:
                work = filled
        except Exception:
            pass
    work = _fix_orientation_safely(work)

    allowance = float(machining_allowance or 0.0)
    if allowance > 0.0:
        # 余量上限：不能超过最小壁厚的 1/4，否则薄壁会变负
        try:
            extents = np.asarray(work.extents, dtype=float)
            min_ext = float(np.min(extents)) if len(extents) else 0.0
        except Exception:
            min_ext = 0.0
        allowance = min(allowance, max(0.25 * min_ext, 0.0))
        if allowance <= 0.0:
            warnings.warn("机加工余量过大（超过最小壁厚 1/4），已跳过余量补偿")
        else:
            try:
                v_before = float(work.volume) if work.is_volume else 0.0
                a_before = float(work.area)
                # 沿**面法向**逐面外移（比顶点法向更稳定，不会在尖角处过度膨胀）
                normals = np.asarray(work.face_normals, dtype=float)
                if (normals.shape[0] == len(work.faces)
                        and np.all(np.isfinite(normals))):
                    verts = np.asarray(work.vertices, dtype=float)
                    new_verts = verts.copy()
                    for fi, face in enumerate(work.faces):
                        new_verts[face] = new_verts[face] + normals[fi] * allowance
                    work.vertices = new_verts
                    work = _fix_orientation_safely(work)
                else:
                    warnings.warn("面法线无效，跳过余量补偿")
                    allowance = 0.0
                # 自检：体积变化应与 allowance·A/V 量级一致，否则说明发生了自交
                if v_before > 0 and work.is_volume:
                    v_after = float(work.volume)
                    expected = 1.0 + allowance * a_before / abs(v_before)
                    ratio = v_after / v_before
                    if abs(ratio - expected) > 0.5 * expected:
                        warnings.warn(
                            f"余量补偿后体积变化异常（{ratio:.3f} vs 预期 {expected:.3f}），"
                            "可能自交，导出原始模型")
                        work = mesh.copy()
                        try:
                            work.process(validate=True)
                        except Exception:
                            pass
            except Exception as exc:
                warnings.warn(f"网格偏移失败: {exc}，导出原始模型")
                work = mesh.copy()
                try:
                    work.process(validate=True)
                except Exception:
                    pass
    work.export(filepath)
    return True


def export_glb(mesh, filepath):
    """导出 GLB（便于网页 / 3D 查看器预览）。"""
    if mesh is None or len(mesh.vertices) == 0:
        raise ValueError("没有可导出的网格")
    mesh.export(filepath, file_type="glb")
    return True


def export_step(mesh, filepath):
    """STEP 导出需要 B-Rep 重建，当前版本不支持。"""
    raise NotImplementedError("STEP 导出需要重建 B-Rep 几何，当前仅支持 STL/OBJ/GLB")


def export_animation(mesh, filepath, duration=3, rotate=True):
    """导出旋转动画 GIF（需要 imageio / matplotlib；失败时返回 False 而不崩溃）。"""
    try:
        import imageio.v2 as imageio
        import matplotlib.pyplot as plt
    except Exception:
        warnings.warn("需要安装 imageio 与 matplotlib 才能导出动画")
        return False
    if mesh is None or len(mesh.vertices) == 0:
        return False
    try:
        images = []
        scene = trimesh.Scene([mesh])
        n_frames = 30
        for angle in np.linspace(0.0, 360.0, n_frames):
            scene.camera_transform = rotation_matrix(np.radians(angle), [0, 1, 0])
            images.append(scene.save_image(resolution=(640, 480)))
        imageio.mimsave(filepath, images, duration=float(duration) / n_frames)
        return True
    except Exception as exc:
        warnings.warn(f"动画导出失败: {exc}")
        return False
    finally:
        try:
            plt.close("all")
        except Exception:
            pass


# ===================== 依赖检查 =====================


def check_dependencies(verbose=True):
    """检查 numpy / scipy / trimesh / manifold3d 是否可用，返回 bool。"""
    status = {}
    ok = True
    try:
        import numpy  # noqa: F401
        status["numpy"] = "OK"
    except Exception as exc:
        status["numpy"] = f"缺失 ({exc})"
        ok = False
    try:
        import scipy  # noqa: F401
        status["scipy"] = "OK"
    except Exception as exc:
        status["scipy"] = f"缺失 ({exc})"
        ok = False
    try:
        import trimesh as _tm
        status["trimesh"] = f"OK {getattr(_tm, '__version__', '')}".strip()
    except Exception as exc:
        status["trimesh"] = f"缺失 ({exc})"
        ok = False
    try:
        import manifold3d  # noqa: F401
        status["manifold3d"] = "OK"
    except Exception:
        status["manifold3d"] = "未安装（布尔运算可能退化为拼接）"
    if ok:
        try:
            a = cylinder(radius=0.01, height=0.01)
            b = cylinder(radius=0.005, height=0.01)
            b.apply_translation([0.005, 0.0, 0.0])
            result = trimesh.boolean.difference([a, b])
            status["boolean"] = "OK" if result is not None and len(result.vertices) > 0 else "失败"
        except Exception as exc:
            status["boolean"] = f"失败 ({exc})"
            ok = False
    if verbose:
        print("依赖检查：")
        for key, value in status.items():
            print(f"  {key:12s}: {value}")
    return ok


# ===================== 主构建函数 =====================


def build_engine(params, progress_cb=None, res=60, user_params=None,
                 print_settings=None, cancel_flag=None):
    """
    由设计参数生成发动机壳体 + 喷注器网格。

    返回 (chamber_mesh, injector_mesh, print_warnings)
    """
    user_params = dict(user_params or {})
    _print_defaults = {
        "layer_height": DEFAULT_LAYER_HEIGHT,
        "overhang_angle": DEFAULT_OVERHANG_ANGLE,
        "machining_allowance": DEFAULT_MACHINING_ALLOWANCE,
        "add_support": True,
        "heat_treatment": "固溶+时效",
        "channel_shape": "矩形",
    }
    _print_defaults.update(print_settings_override(print_settings))
    print_settings = _print_defaults

    def update_progress(pct, msg=""):
        if progress_cb is not None:
            last = getattr(update_progress, "last_pct", -100.0)
            if pct - last >= 3.0 or pct >= 100.0:
                update_progress.last_pct = pct
                try:
                    progress_cb(pct, msg)
                except TypeError:
                    progress_cb(pct)
        if cancel_flag is not None and cancel_flag.is_set():
            raise RuntimeError("设计已取消")

    def check_cancel():
        if cancel_flag is not None and cancel_flag.is_set():
            raise RuntimeError("设计已取消")

    def log_warning(msg):
        if progress_cb is not None:
            try:
                progress_cb(0, msg)
            except Exception:
                pass

    if not isinstance(params, dict) or "chamber" not in params:
        raise ValueError("build_engine 需要包含 chamber / t_wall / cooling 的参数字典")
    ch = params["chamber"]
    t_wall_dict = params.get("t_wall", {}) or {}
    cool = params.get("cooling", {}) or {}

    Dc = float(ch["Dc"])
    L_cyl = float(ch["L_cyl"])
    Dt = float(ch["Dt"])
    De = float(ch["De"])
    L_con = float(ch["L_con"])
    L_div = float(ch["L_div"])
    k = float(ch["k"])
    M_e = float(ch["M_e"])
    t_wall = float(t_wall_dict.get("total", t_wall_dict.get("cylindrical", HARD_MIN_WALL)))
    t_wall = max(t_wall, HARD_MIN_WALL * 0.5)
    if min(Dc, Dt, De, L_cyl, L_con, L_div) <= 0:
        raise ValueError("燃烧室几何参数必须为正数")

    update_progress(2, "生成内型面...")
    n_cyl = max(int(res) // 3, 12)
    n_con = max(int(res) // 2, 20)
    n_noz = max(int(res) * 3, 40)
    z_cyl = np.linspace(0.0, L_cyl, n_cyl)
    r_cyl = np.full_like(z_cyl, Dc / 2.0)
    prof_conv = convergent_witoszynski(Dc, Dt, L_con, n=n_con)
    if str(ch.get("nozzle_type", "钟形")) == "气尖式":
        warnings.warn("气尖式喷管当前仅用锥形型面近似")
        prof_noz = conical_nozzle(Dt, De, L_div, n=n_noz)
    else:
        prof_noz = rao_nozzle(Dt, De, L_div, k, M_e, n=n_noz)
    prof_inner = np.vstack([
        np.column_stack([r_cyl, z_cyl]),
        prof_conv + np.array([0.0, L_cyl]),
        prof_noz + np.array([0.0, L_cyl + L_con]),
    ])
    prof_inner = prof_inner[np.all(np.isfinite(prof_inner), axis=1)]

    L_total = L_cyl + L_con + L_div
    z_full = prof_inner[:, 1]
    check_cancel()

    update_progress(12, "生成外壁波纹...")
    coils = max(int(cool.get("coils", 2)), 0)
    h_ch = float(cool.get("h", HARD_MIN_CHANNEL))
    w_ch = float(cool.get("w", 2.0 * HARD_MIN_CHANNEL))
    ripple_amp = min(0.35 * t_wall, 0.5 * h_ch, 0.0008)
    if coils > 0 and L_total > 1e-6:
        phase = 2.0 * math.pi * coils * (z_full - z_full.min()) / max(L_total, 1e-12)
        r_outer_base = prof_inner[:, 0] + t_wall
        r_outer = r_outer_base + ripple_amp * 0.5 * (1.0 + np.cos(phase))
    else:
        r_outer_base = prof_inner[:, 0] + t_wall
        r_outer = r_outer_base.copy()
    prof_outer = np.column_stack([r_outer, z_full])
    prof_outer_base = np.column_stack([r_outer_base, z_full])

    # --- 进/出口管布局（提前计算，供通道端部汇集槽与钻孔使用） ---
    pipe_radius_factor = float(user_params.get("pipe_radius_factor", 0.6))
    pipe_outer_r = max(t_wall * pipe_radius_factor, MIN_PIPE_WALL * 2.0)
    desired_inner = pipe_outer_r * float(user_params.get("pipe_inner_radius_factor", 0.5))
    if pipe_outer_r - desired_inner < MIN_PIPE_WALL:
        desired_inner = pipe_outer_r - MIN_PIPE_WALL
    pipe_inner_r = max(min(desired_inner, pipe_outer_r * 0.9), 0.001)
    pipe_length = max(float(user_params.get("pipe_length", 0.10)), 0.02)
    R_in = float(prof_outer_base[0, 0])
    R_out = float(prof_outer_base[-1, 0])
    z_in = z_full[0] + max(pipe_outer_r * 1.5, 0.004)
    z_out = z_full[-1] - max(pipe_outer_r * 1.5, 0.004)
    overlap = min(0.5 * pipe_outer_r, 0.3 * pipe_length, 0.003)
    pipe_x_center = pipe_length / 2.0
    rot_y = rotation_matrix(math.pi / 2.0, [0, 1, 0])

    update_progress(24, "生成旋转体...")
    outer_solid = _revolve_mesh(prof_outer, sections=int(res))
    inner_solid = _revolve_mesh(prof_inner, sections=int(res))
    chamber_mesh = safe_boolean_difference([outer_solid, inner_solid], log_warning,
                                           raise_on_failure=True)
    if chamber_mesh is None or len(chamber_mesh.vertices) == 0:
        raise RuntimeError("燃烧室布尔差集失败，无法生成内部空腔")
    check_cancel()

    # 打开首尾端面
    entry = cylinder(radius=Dc / 2.0, height=0.012)
    entry.apply_translation([0.0, 0.0, -0.006])
    exit_cyl = cylinder(radius=De / 2.0, height=0.012)
    exit_cyl.apply_translation([0.0, 0.0, L_total + 0.006])
    chamber_mesh = safe_boolean_difference([chamber_mesh, entry, exit_cyl], log_warning,
                                           raise_on_failure=True)
    if chamber_mesh is None:
        raise RuntimeError("燃烧室端面开口失败")

    update_progress(42, "生成冷却通道...")
    channel_tool = None
    area_per = float(cool.get("area_per", h_ch * w_ch))
    # 通道可占用的最大壁厚 = 总壁厚 - 两侧皮肤层 - 波纹起伏
    min_skin = max(0.001, 0.1 * t_wall)
    max_h_channel = max(t_wall - 2.0 * min_skin - 2.0 * ripple_amp, HARD_MIN_CHANNEL)
    h_used = float(np.clip(h_ch, HARD_MIN_CHANNEL, max_h_channel))
    w_used = w_ch
    if coils > 0 and L_total > 0 and area_per > 0:
        n_path = max(int(round(coils * max(int(user_params.get("segments_per_turn", 30)), 6))), 8)
        z_path = np.linspace(z_full[0], z_full[-1], n_path)
        inner_r_interp = np.interp(z_path, prof_inner[:, 1], prof_inner[:, 0])
        outer_r_interp = np.interp(z_path, prof_outer_base[:, 1], prof_outer_base[:, 0])
        radius_profile = 0.5 * (inner_r_interp + outer_r_interp)
        if h_used < h_ch * 0.999:
            # 通道高度被壁厚限制时，按等面积调整宽度
            w_used = max(w_ch * h_ch / h_used, HARD_MIN_CHANNEL)
        else:
            w_used = w_ch
        channel_tool = create_helical_channel(
            float(np.mean(radius_profile)),
            area_per,
            L_total / max(coils, 1),
            coils,
            float(z_full[-1] - z_full[0]),
            segments=int(user_params.get("segments_per_turn", 30)),
            section_shape=str(print_settings.get("channel_shape", "矩形")),
            radius_profile=radius_profile,
            height_width=(h_used, w_used),
        )
    # 端部汇集槽：沿 0° 母线从端面延伸到进/出口管位置，与钻通的管孔相交，
    # 保证"管孔 → 汇集槽 → 螺旋通道"冷却回路连通（H-2 修复）
    feeder_tools = []
    feeder_paths = []
    if channel_tool is not None and len(channel_tool.vertices) > 0:
        feeder_section, _, _ = _section_points(
            area_per, str(print_settings.get("channel_shape", "矩形")), (h_used, w_used))
        feeder_spans = (
            (float(z_full[0]), min(float(z_in + pipe_outer_r), 0.5 * L_total)),
            (max(float(z_out - pipe_outer_r), 0.5 * L_total), float(z_full[-1])),
        )
        for z_a, z_b in feeder_spans:
            if z_b - z_a < 1e-4:
                continue
            zs = np.linspace(z_a, z_b, 6)
            rf = 0.5 * (np.interp(zs, prof_inner[:, 1], prof_inner[:, 0]) +
                        np.interp(zs, prof_outer_base[:, 1], prof_outer_base[:, 0]))
            spine = np.column_stack([rf, np.zeros_like(zs), zs])
            feeder = _sweep_mesh(spine, feeder_section, caps=True)
            if feeder is not None and len(feeder.vertices) > 0:
                feeder_tools.append(feeder)
                feeder_paths.append(spine)
    if channel_tool is not None and len(channel_tool.vertices) > 0:
        try:
            chamber_mesh = safe_boolean_difference(
                [chamber_mesh, channel_tool] + feeder_tools,
                log_warning, raise_on_failure=True)
        except RuntimeError as exc:
            raise RuntimeError(f"冷却通道布尔差集失败: {exc}")
    else:
        msg = "螺旋通道生成失败或参数无效，已跳过通道"
        warnings.warn(msg)
        log_warning(msg)
    check_cancel()

    update_progress(62, "生成管道与安装接口...")
    attachments = []
    hole_tools = []
    bore_ports = []
    for (r_local, z_pipe) in ((R_in, z_in), (R_out, z_out)):
        start_x = r_local - overlap
        center = np.array([start_x + pipe_x_center, 0.0, z_pipe])
        outer_pipe = cylinder(radius=pipe_outer_r, height=pipe_length)
        inner_pipe = cylinder(radius=pipe_inner_r, height=pipe_length)
        for solid in (outer_pipe, inner_pipe):
            solid.apply_transform(rot_y)
            solid.apply_translation(center)
        pipe_solid = safe_boolean_difference([outer_pipe, inner_pipe], log_warning)
        if pipe_solid is not None:
            attachments.append(pipe_solid)

        has_flange = bool(user_params.get("add_flanges", True))
        flange_thick = max(0.005, t_wall * 0.5)

        # 法兰 + 螺栓孔（孔洞统一最后一次性切）
        if has_flange:
            flange_radius = max(pipe_outer_r * 2.5, 0.012)
            flange_x = start_x + pipe_length + flange_thick / 2.0
            hole_radius = max(0.0015, pipe_outer_r * 0.18)
            # 螺栓孔圆与密封槽环的径向布局（M-7：两者不得重叠）
            hole_circle, seal_inner, seal_outer = _flange_seal_layout(
                flange_radius, pipe_outer_r, hole_radius)
            land = max(0.001, 0.06 * flange_radius)
            if hole_circle + hole_radius + land > flange_radius:
                log_warning("法兰半径偏小，螺栓孔距边缘过近，建议增大管道外径因子")
            flange, holes = _flange_tools(
                [flange_x, 0.0, z_pipe], flange_radius, flange_thick,
                direction=[1, 0, 0],
                hole_radius=hole_radius,
                hole_count=6,
                hole_circle_radius=hole_circle)
            attachments.append(flange)
            if holes is not None:
                hole_tools.append(holes)
            if user_params.get("add_seal", True):
                if seal_inner is None:
                    log_warning("法兰径向空间不足，已跳过密封槽")
                else:
                    outer_face = flange_x + flange_thick / 2.0
                    ring_outer, ring_inner = _seal_ring_tool(
                        [outer_face, 0.0, z_pipe], seal_outer,
                        seal_outer - seal_inner, 0.001,
                        direction=[1, 0, 0])
                    ring = safe_boolean_difference([ring_outer, ring_inner],
                                                   log_warning)
                    if ring is not None:
                        hole_tools.append(ring)

        # 管孔钻通：从法兰外端面沿 -x 直达通道中心半径，
        # 与端部汇集槽相交，使冷却回路成立（H-2 修复）
        r_in_pipe = float(np.interp(z_pipe, prof_inner[:, 1], prof_inner[:, 0]))
        r_out_pipe = float(np.interp(z_pipe, prof_outer_base[:, 1], prof_outer_base[:, 0]))
        r_center_pipe = 0.5 * (r_in_pipe + r_out_pipe)
        x_out = start_x + pipe_length + (flange_thick if has_flange else 0.0) + 0.003
        x_tip = min(r_center_pipe, start_x + pipe_length)
        if x_out > x_tip + 1e-6:
            drill = cylinder(radius=pipe_inner_r, height=x_out - x_tip)
            drill.apply_transform(rot_y)
            drill.apply_translation([0.5 * (x_tip + x_out), 0.0, z_pipe])
            hole_tools.append(drill)
            bore_ports.append({
                "center": [0.5 * (x_tip + x_out), 0.0, float(z_pipe)],
                "axis": [1.0, 0.0, 0.0],
                "radius": float(pipe_inner_r),
                "x_tip": float(x_tip),
                "x_out": float(x_out),
                "z": float(z_pipe),
                "r_inner": float(r_in_pipe),
                "min_skin": float(min_skin),
            })

    def _outer_radius_at(z_value):
        return float(np.interp(z_value, prof_outer_base[:, 1], prof_outer_base[:, 0]))

    if user_params.get("add_igniter", True):
        z_ig = z_full[0] + L_cyl * 0.15
        r_ig = _outer_radius_at(z_ig)
        boss = _oriented_cylinder(0.010, 0.015, [1, 0, 0],
                                  [r_ig - 0.002 + 0.0075, 0.0, z_ig])
        attachments.append(boss)
    if user_params.get("add_sensor", True):
        z_s = z_full[0] + L_cyl * 0.35
        r_s = _outer_radius_at(z_s)
        angle = math.radians(60.0)
        direction = [math.cos(angle), math.sin(angle), 0.0]
        center = [r_s * math.cos(angle), r_s * math.sin(angle), z_s]
        boss = _oriented_cylinder(0.006, 0.010, direction,
                                  np.asarray(center) - np.asarray(direction) * 0.002 +
                                  np.asarray(direction) * 0.005)
        attachments.append(boss)

    if attachments:
        chamber_mesh = safe_boolean_union([chamber_mesh] + attachments, log_warning)
        if chamber_mesh is None:
            raise RuntimeError("安装接口并集失败")
    if hole_tools:
        chamber_mesh = safe_boolean_difference([chamber_mesh] + hole_tools, log_warning)
        if chamber_mesh is None:
            raise RuntimeError("螺栓孔 / 密封槽 / 管孔加工失败")
    check_cancel()

    update_progress(78, "生成喷注器...")
    injector_r = float((Dc / 2.0) * float(user_params.get("injector_radius_frac", 0.9)))
    injector_thick = max(float(user_params.get("injector_thick", 0.005)), 0.002)
    disc = cylinder(radius=max(injector_r, 0.002), height=injector_thick)
    disc.apply_translation([0.0, 0.0, -0.001])
    hole_radius = max(float(user_params.get("hole_radius", 0.0015)), 0.0003)
    hole_pattern = str(user_params.get("hole_pattern", "3x6x12"))
    try:
        pattern = [int(x) for x in hole_pattern.split("x") if x.strip().isdigit()]
    except Exception:
        pattern = []
    if not pattern:
        pattern = [1, 6, 12]
    radii_ring = [0.0, injector_r * 0.32, injector_r * 0.62, injector_r * 0.82]
    hole_tools = []
    for ring_idx, n_holes in enumerate(pattern[:len(radii_ring)]):
        r_ring = radii_ring[ring_idx]
        n_holes = max(int(n_holes), 0)
        if n_holes == 0:
            continue
        if r_ring <= 1e-9:
            anchor = cylinder(radius=hole_radius, height=injector_thick * 2.0)
            anchor.apply_translation([0.0, 0.0, -0.001])
            hole_tools.append(anchor)
            continue
        if r_ring + hole_radius > injector_r:
            r_ring = max(injector_r - hole_radius * 1.2, 0.0)
        angles = np.linspace(0.0, 2.0 * math.pi, n_holes, endpoint=False)
        for angle in angles:
            x = r_ring * math.cos(angle)
            y = r_ring * math.sin(angle)
            hole = cylinder(radius=hole_radius, height=injector_thick * 2.0)
            hole.apply_translation([x, y, -0.001])
            hole_tools.append(hole)
    if hole_tools:
        holes_mesh = trimesh.util.concatenate(hole_tools)
        injector_mesh = safe_boolean_difference([disc, holes_mesh], log_warning)
    else:
        injector_mesh = disc
    if injector_mesh is None:
        injector_mesh = disc
    injector_mesh = injector_mesh.copy()
    injector_mesh = _fix_orientation_safely(injector_mesh)

    if user_params.get("merge_injector", False) and injector_mesh is not None:
        if len(injector_mesh.vertices) > 0:
            merged = safe_boolean_union([chamber_mesh, injector_mesh], log_warning)
            if merged is not None and len(merged.vertices) > 0:
                chamber_mesh = merged
                injector_mesh = None
    check_cancel()

    chamber_mesh = chamber_mesh.copy()
    chamber_mesh = _fix_orientation_safely(chamber_mesh)

    if print_settings.get("add_support", True):
        update_progress(90, "生成支撑结构...")
        try:
            supports = generate_support_structure(
                chamber_mesh,
                overhang_angle=float(print_settings.get("overhang_angle",
                                                        DEFAULT_OVERHANG_ANGLE)))
            if supports is not None and len(supports.vertices) > 0:
                merged = safe_boolean_union([chamber_mesh, supports], log_warning)
                if merged is not None:
                    chamber_mesh = _merge_supports(merged, log_warning)
                    update_progress(94, "支撑结构已添加")
            else:
                log_warning("未生成支撑结构")
        except Exception as exc:
            log_warning(f"支撑结构生成失败，已跳过: {exc}")

    update_progress(96, "打印性检查...")
    chamber_mesh = _clean_mesh_final(chamber_mesh)
    injector_mesh = _clean_mesh_final(injector_mesh)
    print_warnings = check_printability(
        chamber_mesh,
        overhang_angle=float(print_settings.get("overhang_angle", DEFAULT_OVERHANG_ANGLE)))
    try:
        # 供测试/GUI 检查管孔-通道连通性（H-2 回归）
        chamber_mesh.metadata["pipe_bore_ports"] = bore_ports
        chamber_mesh.metadata["coolant_feeders"] = [p.tolist() for p in feeder_paths]
        chamber_mesh.metadata["cooling_channel"] = {
            "h": float(h_used), "w": float(w_used), "coils": int(coils),
        }
    except Exception:
        pass
    update_progress(100, "完成")
    return chamber_mesh, injector_mesh, print_warnings


def _fix_orientation_safely(mesh):
    """
    只在必要时修正网格方向：winding 不一致，或整体反置（水密且体积为负）。

    不无条件调用 fix_normals——它会把内部封闭空腔（如盲孔）的壳层也翻成
    “正体积”，导致有符号体积虚高（M-3 审查问题）。返回传入的 mesh（就地修改）。
    """
    if mesh is None:
        return mesh
    try:
        if not mesh.is_winding_consistent:
            mesh.fix_normals()
    except Exception:
        pass
    try:
        if mesh.is_watertight and mesh.volume < 0.0:
            mesh.invert()
    except Exception:
        pass
    return mesh


def _clean_mesh_final(mesh):
    """
    最终网格清理：合并重复顶点、移除零面积面、统一法向、封闭微小裂缝。
    布尔运算后端可能留下退化面与分离分量，fill_holes 会封闭它们；
    不调用 fix_normals，避免内部封闭空腔法向翻转导致有符号体积失真。
    """
    if mesh is None:
        return None
    try:
        m = mesh.copy()
        m.merge_vertices()
        m.update_faces(m.nondegenerate_faces())
        m.remove_unreferenced_vertices()
        # fill_holes 原位修补微小裂缝并尝试将分离分量封为水密；
        # 之后不要再调用 update_faces/remove_unreferenced_vertices，否则会
        # 把 fill_holes 新增的面/顶点又移除掉，导致水密性丢失。
        try:
            m.fill_holes()
        except Exception:
            pass
        try:
            m.merge_vertices()
        except Exception:
            pass
        if len(m.faces) > 0:
            return m
    except Exception:
        pass
    return mesh


def print_settings_override(print_settings):
    """把用户传入的 print_settings 安全地转成字典（None -> {}）。"""
    return dict(print_settings or {})


# ===================== 自检 =====================


def _self_test():
    """命令行自检：python design.py。"""
    check_dependencies()
    chamber = design_chamber(6.0e6, 100.0e3, 3.4)
    cool = design_cooling(chamber, "Inconel718_HT", coolant="甲烷")
    print("\n设计结果：")
    print(f"  Tc={chamber['Tc']:.0f} K, k={chamber['k']:.3f}, "
          f"c*={chamber['c_star']:.1f} m/s")
    print(f"  Isp={chamber['Isp']:.1f} s, 面积比={chamber['ar_e']:.1f}, "
          f"Dt={chamber['Dt'] * 1000:.1f} mm")
    print(f"  冷却: N={cool['N']}, 通道 {cool['h'] * 1000:.2f}×{cool['w'] * 1000:.2f} mm, "
          f"热壁 {cool['T_wall_est']:.0f} K, 压降 {cool['dp_MPa'] * 1000:.0f} kPa")
    if cool["warnings"]:
        print("  冷却告警：")
        for item in cool["warnings"]:
            print("   -", item)
    return chamber, cool


if __name__ == "__main__":
    _self_test()

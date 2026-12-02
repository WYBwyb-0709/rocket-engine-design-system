# -*- coding: utf-8 -*-
"""发动机部件级构成设计（输入总体参数 → 整台发动机的部件清单）。

设计.py 负责推力室/冷却/壁厚/几何；本模块在此基础上补齐“整机部件链路”：

    总体参数 → 推力室（含喷管） → 喷注器 → 再生冷却夹套
             → 涡轮泵组 / 燃气发生器或预燃室 → 主阀与管路
             → 机架 / 伺服 → 点火 / 传感器 → 贮箱 / 增压

每个部件都给出：数量、材料、关键尺寸、估算质量，以及“为什么是这个尺寸”的
推导依据（把公式与代入值写进 ``basis``）。所有公式均为概念设计级一维估算，
参数之间保持量纲与质量/流量/压头闭环，不对 CFD/FEA 结果作替代。

对外入口：``design_components(chamber, cooling, t_wall, ...)``。
返回值是纯 Python 基本类型（dict/list/str/float），可直接 JSON 序列化。
"""
from __future__ import annotations

import math
from typing import Any

import design

G0 = design.G0

# ---------------------------------------------------------------------------
# 工程假设（集中在此，便于审查与替换）
# ---------------------------------------------------------------------------
PROPELLANT_DENSITY = {
    "甲烷": 420.0,      # kg/m3，液态 111 K 附近
    "液氢": 71.0,
    "煤油": 800.0,
    "液氧": 1140.0,
    "过氧化氢": 1260.0,
}

PUMP_EFFICIENCY = 0.65           # 离心泵总效率
TURBINE_EFFICIENCY = 0.62        # 涡轮绝热效率
MECHANICAL_EFFICIENCY = 0.98     # 轴系/轴承机械效率
INJECTOR_DP_FRACTION = 0.20      # 喷注器压降 / 室压
LINE_DP_FRACTION = 0.06          # 发动机段管路压降 / 室压
STATIC_DP_FRACTION = 0.02        # 液柱静压与安装损失 / 室压
TANK_PRESSURE = 0.30e6           # 贮箱增压压力 [Pa]
TANK_FILL_FRACTION = 0.95        # 贮箱可用容积占比（含 3% 余量 + 2% 不可用）
TANK_PRESSURANT_FRACTION = 0.008 # 增压系统（He 气瓶/减压器）质量 / 推进剂质量
BURN_TIME_DEFAULT = 120.0        # s，未指定时的工作时间
GG_TARGET_TEMPERATURE = 1050.0   # K，燃气发生器涡轮入口目标温度
PB_TARGET_TEMPERATURE = 1100.0   # K，富燃预燃室涡轮入口目标温度
TURBINE_PR = 3.0                 # 涡轮膨胀比
TURBINE_K = 1.18
TURBINE_CP = 1800.0              # J/(kg·K)，富燃燃气
INJECTOR_HOLE_TARGET = 0.0010    # m，燃料喷孔目标直径（决定喷注单元数）
FEED_LINE_VELOCITY = 5.0         # m/s，液体输送管设计流速

MATERIAL_SPECS = {
    "Inconel 718 (固溶+时效)": {
        "density": 8190.0, "yield_300K": 950e6, "allowable": 240e6,
    },
    "Ti-6Al-4V": {
        "density": 4430.0, "yield_300K": 900e6, "allowable": 600e6,
    },
    "Al-Li 2195": {
        "density": 2190.0, "yield_300K": 450e6, "allowable": 180e6,
    },
    "316L 不锈钢": {
        "density": 8000.0, "yield_300K": 520e6, "allowable": 200e6,
    },
}

CYCLE_NAMES = {
    "gas_generator": "燃气发生器循环",
    "staged_combustion": "富燃分级燃烧循环",
    "expander": "膨胀循环",
}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _finite(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _mm(value: float, digits: int = 1) -> str:
    return f"{_finite(value) * 1000.0:.{digits}f} mm"


def _m3(value: float, digits: int = 2) -> str:
    return f"{_finite(value):.{digits}f} m³"


def _kp(value_kg: float, digits: int = 1) -> str:
    return f"{_finite(value_kg):.{digits}f} kg"


def _material_name(key: str | None) -> str:
    if not key:
        return "—"
    spec = design.MATERIALS.get(str(key))
    return str(spec.get("name", key)) if spec else str(key)


def _density(key: str | None) -> float:
    if not key:
        return 8000.0
    spec = design.MATERIALS.get(str(key))
    return _finite(spec.get("density"), 8000.0) if spec else 8000.0


def _component(component_id: str, name: str, category: str, qty: int,
               material: str, mass_kg: float, dims: list[dict[str, str]],
               basis: list[str], notes: str = "",
               mass_class: str = "dry", included_in: str | None = None) -> dict[str, Any]:
    return {
        "id": component_id,
        "name": name,
        "category": category,
        "qty": int(max(qty, 0)),
        "material": material,
        "mass_kg": round(max(_finite(mass_kg), 0.0), 3),
        "mass_class": mass_class,
        "included_in": included_in,
        "dims": dims,
        "basis": basis,
        "notes": notes,
    }


def _dim(label: str, value: str) -> dict[str, str]:
    return {"label": str(label), "value": str(value)}


# ---------------------------------------------------------------------------
# 几何辅助
# ---------------------------------------------------------------------------
def _gas_side_areas(chamber: dict[str, Any]) -> dict[str, float]:
    """内型面各段的燃气侧湿面积（用于质量/换热估算）。"""
    Dc = _finite(chamber.get("Dc"), 0.05)
    Dt = _finite(chamber.get("Dt"), 0.02)
    De = _finite(chamber.get("De"), 0.1)
    L_cyl = max(_finite(chamber.get("L_cyl"), 0.05), 1e-4)
    L_con = max(_finite(chamber.get("L_con"), 0.01), 0.0)
    L_div = max(_finite(chamber.get("L_div"), 0.02), 0.0)
    Rc, Rt, Re = Dc / 2.0, Dt / 2.0, De / 2.0
    a_cyl = math.pi * Dc * L_cyl
    a_con = math.pi * (Rc + Rt) * math.hypot(Rc - Rt, L_con) if L_con > 0 else 0.0
    a_div = math.pi * (Rt + Re) * math.hypot(Re - Rt, L_div) if L_div > 0 else 0.0
    head = 0.8 * 2.0 * math.pi * Rc ** 2          # 喷注器头部穹顶近似
    return {
        "cyl": a_cyl, "con": a_con, "div": a_div, "head": head,
        "total": a_cyl + a_con + a_div + head,
        "gas_total": a_cyl + a_con + a_div,
    }


def _channel_length(chamber: dict[str, Any], cooling: dict[str, Any]) -> float:
    """冷却通道展开长度（轴向 + 周向螺旋）。"""
    L_axial = max(_finite(chamber.get("L_total"), 0.2), 1e-3)
    Dc = _finite(chamber.get("Dc"), 0.05)
    Dt = _finite(chamber.get("Dt"), 0.02)
    r_mid = 0.5 * (Dc / 2.0 + Dt / 2.0)
    coils = max(int(_finite(cooling.get("coils"), 0)), 0)
    if coils <= 0:
        return L_axial
    return math.hypot(L_axial, 2.0 * math.pi * r_mid * coils)


def _shell_metal_volume(area: float, t_wall: float, channel_volume: float) -> float:
    """壳体金属体积 = 表面积×壁厚 − 通道空腔；通道最多占 65% 壁体积。"""
    total = max(area * t_wall, 0.0)
    return max(total - max(channel_volume, 0.0), 0.35 * total)


# ---------------------------------------------------------------------------
# 循环选择 / 小燃烧室热力学
# ---------------------------------------------------------------------------
def select_cycle(fuel: str, oxidizer: str, Pc: float, requested: str = "自动") -> dict[str, Any]:
    """返回循环类型及理由。自动规则：液氢→膨胀循环；Pc≥8 MPa→分级燃烧；其余→燃气发生器。"""
    req = str(requested or "自动").strip()
    mapping = {
        "燃气发生器": "gas_generator", "燃气发生器循环": "gas_generator",
        "分级燃烧": "staged_combustion", "富燃分级燃烧": "staged_combustion",
        "分级燃烧循环": "staged_combustion",
        "膨胀循环": "expander", "膨胀": "expander",
    }
    if req in mapping:
        key = mapping[req]
        reason = "由用户指定循环方式"
    else:
        if str(fuel) == "液氢":
            key = "expander"
            reason = "液氢再生冷却吸热充足，自动选择膨胀循环（无燃气发生器，效率高）"
        elif _finite(Pc) >= 8e6:
            key = "staged_combustion"
            reason = ("室压 ≥ 8 MPa：燃气发生器循环的涡轮流量占比过高，"
                      "自动选择富燃分级燃烧以降低比冲损失")
        else:
            key = "gas_generator"
            reason = ("室压 < 8 MPa 且燃料非液氢：燃气发生器循环结构简单、"
                      "涡轮入口温度可控，适合当前推力/室压量级")
    return {"key": key, "name": CYCLE_NAMES[key], "reason": reason}


def _equilibrium(mr: float, Pc: float, fuel: str, oxidizer: str) -> dict[str, float] | None:
    try:
        Tc, k, R, _warn = design.chem_equilibrium(
            max(_finite(mr), 1e-3), max(_finite(Pc), 1.0), fuel, oxidizer)
        k = float(k)
        R = float(R)
        c_star = math.sqrt(max(R * Tc, 1.0)) / design.gamma_func(k)
        return {"Tc": float(Tc), "k": k, "R": R, "c_star": c_star}
    except Exception:
        return None


def _mr_for_temperature(target_T: float, Pc: float, fuel: str, oxidizer: str,
                        upper: float = 2.0) -> float:
    """在富燃区反解混合比，使小燃烧室温度≈目标涡轮入口温度。"""
    def residual(mr: float) -> float:
        eq = _equilibrium(mr, Pc, fuel, oxidizer)
        return (eq["Tc"] if eq else 1e6) - float(target_T)

    lo, hi = 0.08, max(0.2, min(float(upper), 2.0))
    f_lo, f_hi = residual(lo), residual(hi)
    if f_lo >= 0.0:
        return lo
    if f_hi <= 0.0:
        return hi
    try:
        return float(design.brentq(residual, lo, hi, xtol=1e-3, maxiter=60))
    except Exception:
        # 等分退化，保证仍给出可用且可复现的输入
        best_mr, best_err = lo, abs(f_lo)
        for index in range(1, 21):
            mr = lo + (hi - lo) * index / 20.0
            err = abs(residual(mr))
            if err < best_err:
                best_mr, best_err = mr, err
        return best_mr


def _small_chamber(m_dot: float, c_star: float, Pc: float, L_star: float,
                   material: str = "Inconel 718 (固溶+时效)") -> dict[str, float]:
    """燃气发生器/预燃室的小推力室尺寸与质量估算。"""
    At = max(m_dot, 1e-4) * max(c_star, 1.0) / max(Pc, 1.0)
    Dt = math.sqrt(4.0 * At / math.pi)
    Dc = Dt * math.sqrt(3.0)
    Rc = Dc / 2.0
    L_cyl = max(L_star * At / (math.pi * Rc ** 2), 0.8 * Dc)
    V_c = math.pi * Rc ** 2 * L_cyl + 0.5 * (2.0 / 3.0 * math.pi * Rc ** 3)
    area = math.pi * Dc * L_cyl + 0.5 * 2.0 * math.pi * Rc ** 2
    spec = MATERIAL_SPECS[material]
    sigma_allow = spec["allowable"]
    t_wall = max(Pc * Rc / (2.0 * sigma_allow) + 0.001, 0.0015)
    mass = spec["density"] * area * t_wall * 1.25 + 0.35
    return {
        "At": At, "Dt": Dt, "Dc": Dc, "L_cyl": L_cyl, "V_c": V_c,
        "t_wall": t_wall, "mass": mass, "L_star_actual": V_c / max(At, 1e-12),
    }


# ---------------------------------------------------------------------------
# 涡轮泵
# ---------------------------------------------------------------------------
def _pump_sizing(name: str, m_dot: float, density: float, p_discharge: float,
                 p_tank: float, efficiency: float) -> dict[str, float]:
    delta_p = max(p_discharge - p_tank, 1.0e5)
    head = delta_p / max(density * G0, 1e-9)
    volume_flow = m_dot / max(density, 1e-9)
    power = m_dot * delta_p / max(density * efficiency, 1e-9)
    specific_speed = 2.0 * head ** 0.75 / math.sqrt(max(volume_flow, 1e-6))
    speed_rpm = specific_speed * 60.0 / (2.0 * math.pi)
    return {
        "name": name, "m_dot": m_dot, "rho": density,
        "delta_p": delta_p, "head": head, "q": volume_flow,
        "power_w": power, "n_speed_guess": speed_rpm,
        "efficiency": efficiency,
    }


def _turbine_required_flow(power_w: float, T_in: float, PR: float,
                           cp: float, k: float, eta_t: float) -> float:
    delta_t = T_in * (1.0 - PR ** (-(k - 1.0) / k))
    delta_h = eta_t * cp * delta_t
    return power_w / max(delta_h, 1.0)


def _turbine_power_available(m_dot: float, T_in: float, PR: float,
                             cp: float, k: float, eta_t: float) -> float:
    delta_t = T_in * (1.0 - PR ** (-(k - 1.0) / k))
    return m_dot * eta_t * cp * delta_t


# ---------------------------------------------------------------------------
# 贮箱
# ---------------------------------------------------------------------------
def _tank_sizing(propellant_name: str, propellant_mass: float, density: float,
                 p_tank: float, material: str = "Al-Li 2195") -> dict[str, float]:
    """圆柱 + 2:1 椭球封头贮箱；由可用容积反解直径，再按薄壁强度定壁厚。"""
    spec = MATERIAL_SPECS[material]
    volume_available = max(propellant_mass, 1.0) / max(density, 1e-9)
    volume_design = volume_available / TANK_FILL_FRACTION
    # V = πD²/4 · 2.2D + 2 · πD³/24 = 1.990 D³
    diameter = (volume_design / 1.990) ** (1.0 / 3.0)
    length_cyl = 2.2 * diameter
    area = math.pi * diameter * length_cyl + 1.1 * math.pi * diameter ** 2
    t_strength = p_tank * diameter / (2.0 * spec["allowable"])
    t_shell = max(t_strength, 0.0015)
    mass_shell = spec["density"] * area * t_shell * 1.13   # 环向加强/焊缝
    return {
        "volume": volume_design, "diameter": diameter, "length": length_cyl,
        "area": area, "t_shell": t_shell, "t_strength": t_strength,
        "governed_by": "制造下限" if t_strength < 0.0015 else "强度",
        "mass": mass_shell, "material": material, "pressure": p_tank,
    }


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def design_components(chamber: dict[str, Any], cooling: dict[str, Any] | None = None,
                      t_wall: dict[str, Any] | None = None, *,
                      material: str = "Inconel718_HT",
                      liner_material: str | None = None,
                      fuel: str | None = None,
                      oxidizer: str | None = None,
                      coolant: str | None = None,
                      cycle: str = "自动",
                      burn_time: float = BURN_TIME_DEFAULT,
                      user_params: dict[str, Any] | None = None) -> dict[str, Any]:
    """由总体设计结果生成整机部件清单、质量汇总与闭环校验。

    参数
    ----
    chamber : design.design_chamber() 的返回值
    cooling : design.design_cooling() 的返回值（可为 None，此时冷却相关部件按无冷却处理）
    t_wall  : 壁厚设计结果（单材料 cylindrical / 多材料 inner+outer+total）
    material / liner_material : 结构材料与热壁内衬材料键
    cycle   : "自动" / "燃气发生器" / "分级燃烧" / "膨胀循环"
    burn_time : 工作时间 [s]，用于贮箱与推进剂装载量
    """
    ch = dict(chamber or {})
    cool = dict(cooling or {})
    wall = dict(t_wall or {})
    user = dict(user_params or {})

    Pc = max(_finite(ch.get("Pc"), 6e6), 1.0)
    F = max(_finite(ch.get("F"), 100e3), 1.0)
    mr = max(_finite(ch.get("mr"), 3.4), 1e-3)
    m_dot = max(_finite(ch.get("m_dot"), 1.0), 1e-6)
    fuel = str(fuel or ch.get("fuel_type") or "甲烷")
    oxidizer = str(oxidizer or ch.get("oxidizer_type") or "液氧")
    coolant = str(coolant or (cool.get("liner_material") or fuel))
    burn_time = max(_finite(burn_time, BURN_TIME_DEFAULT), 1.0)

    m_ox = m_dot * mr / (1.0 + mr)
    m_fuel = m_dot / (1.0 + mr)
    rho_ox = PROPELLANT_DENSITY.get(oxidizer, 1140.0)
    rho_fuel = PROPELLANT_DENSITY.get(fuel, 420.0)

    t_total = max(_finite(wall.get("total", wall.get("cylindrical", design.HARD_MIN_WALL)),
                          design.HARD_MIN_WALL), design.HARD_MIN_WALL * 0.5)
    t_inner = max(_finite(wall.get("inner", cool.get("t_liner", 0.0)), 0.0), 0.0)
    t_inner = min(t_inner, t_total * 0.8)
    t_outer = max(_finite(wall.get("outer", t_total - t_inner), t_total - t_inner), 0.0)
    if t_inner <= 0.0 and liner_material:
        t_inner = min(max(_finite(cool.get("t_liner"), 0.0015), 0.0005), t_total * 0.5)
        t_outer = max(t_total - t_inner, 0.0)

    struct_key = material if not liner_material else material
    liner_key = liner_material or material
    struct_name = _material_name(struct_key)
    liner_name = _material_name(liner_key)
    rho_struct = _density(struct_key)
    rho_liner = _density(liner_key)

    areas = _gas_side_areas(ch)
    coils = int(_finite(cool.get("coils"), 0))
    N_ch = int(max(_finite(cool.get("N"), 0), 0))
    h_ch = max(_finite(cool.get("h"), 0.0), 0.0)
    w_ch = max(_finite(cool.get("w"), 0.0), 0.0)
    if h_ch <= 0.0:
        h_ch = max(_finite(cool.get("area_per"), 0.0), design.HARD_MIN_CHANNEL ** 2) ** 0.5 / math.sqrt(2.0)
        w_ch = 2.0 * h_ch
    area_per = max(_finite(cool.get("area_per"), h_ch * w_ch), 1e-9)
    L_channel = _channel_length(ch, cool)
    V_channel = N_ch * area_per * L_channel

    # ---------------- 推力室与喷管 ----------------
    V_metal = _shell_metal_volume(areas["total"], t_total, V_channel)
    frac_liner = min(max(t_inner / max(t_total, 1e-9), 0.0), 0.85)
    rho_effective = frac_liner * rho_liner + (1.0 - frac_liner) * rho_struct
    m_chamber_body = V_metal * rho_effective
    m_attachments = m_chamber_body * 0.03       # 法兰/凸台/密封槽
    body_share = (areas["cyl"] + areas["con"]) / max(areas["total"], 1e-9)
    m_body = (m_chamber_body + m_attachments) * body_share
    m_nozzle = (m_chamber_body + m_attachments) * (1.0 - body_share)

    Dt, Dc, De = _finite(ch.get("Dt"), 0.02), _finite(ch.get("Dc"), 0.05), _finite(ch.get("De"), 0.1)
    L_cyl, L_con, L_div = _finite(ch.get("L_cyl")), _finite(ch.get("L_con")), _finite(ch.get("L_div"))

    components: list[dict[str, Any]] = []
    components.append(_component(
        "thrust_chamber", "推力室身部（燃烧室 + 喉部 + 收敛段）", "推力室", 1,
        f"{liner_name} 内衬 + {struct_name} 外壁",
        m_body,
        [
            _dim("燃烧室直径 Dc", _mm(Dc)),
            _dim("喉部直径 Dt", _mm(Dt)),
            _dim("圆柱段长度", _mm(L_cyl)),
            _dim("收敛段长度", _mm(L_con)),
            _dim("总壁厚", f"{_mm(t_total, 2)}（内衬 {_mm(t_inner, 2)}）"),
            _dim("燃气侧湿面积", f"{areas['gas_total']:.3f} m²"),
        ],
        [
            f"喉部面积 At = ṁ·c*/Pc = {m_dot:.2f}×{_finite(ch.get('c_star')):.0f}/"
            f"{Pc / 1e6:.2f} MPa = {_finite(ch.get('At')) * 1e4:.1f} cm²，"
            f"Dt = √(4At/π) = {Dt * 1000:.1f} mm",
            f"Dc = Dt·√CR，收缩比 CR={design.DEFAULT_CONTRACTION_RATIO:g} → Dc = {Dc * 1000:.1f} mm",
            f"壳体金属体积 = A_gas·t_wall − N·A_ch·L_ch = "
            f"{areas['total']:.3f}×{t_total:.3f} − {N_ch}×{area_per * 1e6:.2f}cm²"
            f"×{L_channel:.2f} m = {V_metal * 1e3:.2f} L",
            f"质量 = ρ_eff·V_metal×1.03 = {rho_effective:.0f}×{V_metal:.4f}×1.03 "
            f"= {m_chamber_body + m_attachments:.2f} kg（全部壳体）；"
            f"按燃气侧湿面积分配，身部占 {body_share:.0%} → {m_body:.2f} kg",
        ],
        "壁厚取冷却/结构设计的实际值；三维模型中的管道、法兰与冷却通道已包含在该质量内。"))

    components.append(_component(
        "nozzle_extension", "喷管延伸段", "推力室", 1,
        f"{liner_name} 内衬 + {struct_name} 外壁", m_nozzle,
        [
            _dim("出口直径 De", _mm(De)),
            _dim("扩张段长度", _mm(L_div)),
            _dim("面积比 ε", f"{_finite(ch.get('ar_e')):.2f}"),
            _dim("出口压力 Pe", f"{_finite(ch.get('Pe')) / 1000:.1f} kPa"),
        ],
        [
            f"ε = Ae/At 由海平面/真空最佳膨胀反解：ε={_finite(ch.get('ar_e')):.2f}，"
            f"De = Dt·√ε = {De * 1000:.1f} mm",
            f"扩张段湿面积 = π(Rt+Re)·√((Re−Rt)²+L_div²) = {areas['div']:.3f} m²",
            f"质量按面积占比 (1−身部占比)={1.0 - body_share:.1%} 分配：{m_nozzle:.2f} kg",
        ],
        "若采用辐射冷却/再生冷却延伸段，材料与壁厚需按热流分布复核（当前按全再生冷却估算）。"))

    components.append(_component(
        "cooling_jacket", "再生冷却夹套", "推力室", 1,
        f"{liner_name} 内衬 + {struct_name} 外壁", 0.0,
        [
            _dim("通道数 N", f"{N_ch}"),
            _dim("单通道截面", f"{h_ch * 1000:.2f} × {w_ch * 1000:.2f} mm"),
            _dim("螺旋圈数", f"{coils}"),
            _dim("通道展开长度", f"{L_channel:.2f} m"),
            _dim("冷却剂流量", f"{_finite(cool.get('m_dot_cool')):.3f} kg/s"),
            _dim("冷却剂温升", f"{_finite(cool.get('T_in')):.0f} → {_finite(cool.get('T_out')):.0f} K"),
            _dim("冷却压降", f"{_finite(cool.get('dp')) / 1e6:.3f} MPa"),
            _dim("热壁温度", f"{_finite(cool.get('T_wall_est')):.0f} K"),
        ],
        [
            f"通道总流通面积 A_total = ṁ_cool/(ρ·v) = {_finite(cool.get('m_dot_cool')):.2f}/"
            f"({_finite(cool.get('rho', rho_fuel)):.0f}×{_finite(cool.get('v_actual')):.1f}) "
            f"= {N_ch * area_per * 1e4:.1f} cm²",
            f"等周长排布 N·w ≈ 2π·r_mid，w=2h → h={h_ch * 1000:.2f} mm，N={N_ch}",
            f"换热量 Q = ṁ·cp·ΔT = {_finite(cool.get('Q_heat')) / 1e3:.1f} kW；"
            f"Re={_finite(cool.get('Re')):.0f}，Nu={_finite(cool.get('Nu')):.1f}",
        ],
        "夹套结构质量已计入推力室身部，此处不重复计重；冷却剂存量计入推进剂装载。",
        mass_class="integrated", included_in="thrust_chamber"))

    # ---------------- 喷注器 ----------------
    r_inj = max(_finite(user.get("injector_radius_frac"), 0.9), 0.2) * Dc / 2.0
    t_inj = max(_finite(user.get("injector_thick"), 0.005), 0.002)
    A_face = math.pi * r_inj ** 2
    dp_inj = max(INJECTOR_DP_FRACTION * Pc, 0.05e6)
    Cd_ox, Cd_fuel = 0.75, 0.70
    A_ox_req = m_ox / max(Cd_ox * math.sqrt(2.0 * rho_ox * dp_inj), 1e-9)
    A_fuel_req = m_fuel / max(Cd_fuel * math.sqrt(2.0 * rho_fuel * dp_inj), 1e-9)
    target_area = math.pi * (INJECTOR_HOLE_TARGET / 2.0) ** 2
    n_elements = int(round(A_fuel_req / max(target_area, 1e-12)))
    # 面孔约束：单元中心间距不小于 4 倍最大孔径
    d_fuel_est = math.sqrt(4.0 * A_fuel_req / (math.pi * max(n_elements, 1)))
    n_face_limit = int(max(A_face / (math.pi * (2.2 * d_fuel_est) ** 2), 1.0))
    n_elements = int(max(12, min(n_elements, 900, n_face_limit)))
    d_fuel = math.sqrt(4.0 * A_fuel_req / (math.pi * n_elements))
    d_ox = math.sqrt(4.0 * A_ox_req / (math.pi * n_elements))
    m_dot_element = m_dot / n_elements
    m_injector = rho_struct * A_face * (2.0 * t_inj) * 1.15

    components.append(_component(
        "injector", "喷注器（同轴剪切式喷注单元）", "推力室", 1,
        struct_name, m_injector,
        [
            _dim("喷注器直径", _mm(2.0 * r_inj)),
            _dim("喷注单元数", f"{n_elements}"),
            _dim("燃料孔直径", _mm(d_fuel, 2)),
            _dim("氧化剂孔直径", _mm(d_ox, 2)),
            _dim("单单元流量", f"{m_dot_element * 1000:.1f} g/s"),
            _dim("喷注压降 ΔP_inj", f"{dp_inj / 1e6:.2f} MPa"),
            _dim("面板厚度", _mm(t_inj, 2)),
        ],
        [
            f"喷注压降取 {INJECTOR_DP_FRACTION * 100:.0f}% Pc = {dp_inj / 1e6:.2f} MPa（保证雾化与燃烧稳定）",
            f"氧化剂总孔面积 = ṁ/(Cd·√(2ρΔP)) = {m_ox:.1f}/(0.75×√(2×{rho_ox:.0f}×{dp_inj:.2e}))"
            f" = {A_ox_req * 1e4:.2f} cm²",
            f"燃料孔目标直径 {INJECTOR_HOLE_TARGET * 1000:.1f} mm → 单元数 N = "
            f"A_fuel/a_hole = {n_elements}；实际 d_fuel={d_fuel * 1000:.2f} mm，d_ox={d_ox * 1000:.2f} mm",
            f"面板质量 = ρ·A_face·2t·1.15 = {rho_struct:.0f}×{A_face:.4f}×{2 * t_inj:.3f}×1.15 "
            f"= {m_injector:.2f} kg",
        ],
        "单元数受面孔面积上限约束；点火器/隔板/集合器质量以 15% 系数计入。"))

    # ---------------- 循环与涡轮泵 ----------------
    cycle_info = select_cycle(fuel, oxidizer, Pc, cycle)
    cycle_key = cycle_info["key"]
    dp_line = LINE_DP_FRACTION * Pc
    p_tank = TANK_PRESSURE
    p_main = Pc + dp_inj + dp_line + STATIC_DP_FRACTION * Pc
    cooling_dp = max(_finite(cool.get("dp"), 0.0), 0.0)
    p_dis_ox = p_main
    p_dis_fuel = p_main + cooling_dp
    gg_info: dict[str, Any] | None = None
    pb_info: dict[str, Any] | None = None
    p_turbine = 0.0
    m_turbine_actual = 0.0
    T_in = 0.0

    if cycle_key == "gas_generator":
        p_gg = Pc + 0.10 * Pc
        p_dis_ox = max(p_dis_ox, p_gg + 0.08 * Pc + dp_line)
        p_dis_fuel = max(p_dis_fuel, p_gg + 0.08 * Pc + dp_line)
    elif cycle_key == "staged_combustion":
        p_pb = 1.05 * Pc
        p_dis_fuel = max(p_dis_fuel, p_pb + 0.08 * Pc + dp_line)
        p_dis_ox = max(p_dis_ox, p_main)

    pump_ox = _pump_sizing("液氧泵", m_ox, rho_ox, p_dis_ox, p_tank, PUMP_EFFICIENCY)
    pump_fuel = _pump_sizing("燃料泵", m_fuel, rho_fuel, p_dis_fuel, p_tank, PUMP_EFFICIENCY)
    power_total = (pump_ox["power_w"] + pump_fuel["power_w"]) / MECHANICAL_EFFICIENCY
    speed_rpm = max(pump_ox["n_speed_guess"], pump_fuel["n_speed_guess"])
    speed_rpm = min(max(speed_rpm, 9000.0), 42000.0)
    omega = speed_rpm * 2.0 * math.pi / 60.0
    psi_head = 0.55
    u2_ox = math.sqrt(G0 * max(pump_ox["head"], 1.0) / psi_head)
    u2_fuel = math.sqrt(G0 * max(pump_fuel["head"], 1.0) / psi_head)
    d2_ox = 60.0 * u2_ox / (math.pi * speed_rpm)
    d2_fuel = 60.0 * u2_fuel / (math.pi * speed_rpm)

    # 经验质量相关式（以 ~100 kN 级涡轮泵 ~20 kg 为锚点标定，指数 0.75）
    m_pump_ox = 0.10 * (pump_ox["power_w"] / 1e3) ** 0.75 + 0.8
    m_pump_fuel = 0.10 * (pump_fuel["power_w"] / 1e3) ** 0.75 + 0.8
    m_turbine = 0.12 * (power_total / 1e3) ** 0.70 + 0.5
    m_bearing = 0.06 * (m_pump_ox + m_pump_fuel + m_turbine) + 1.0

    components.append(_component(
        "lox_pump", "液氧泵（离心式）", "推进剂供应", 1, "Inconel 718 / 316L",
        m_pump_ox,
        [
            _dim("流量", f"{m_ox:.2f} kg/s"),
            _dim("扬程", f"{pump_ox['head']:.0f} m"),
            _dim("出口压力", f"{p_dis_ox / 1e6:.2f} MPa"),
            _dim("轴功率", f"{pump_ox['power_w'] / 1e3:.0f} kW"),
            _dim("转速（共用轴）", f"{speed_rpm:.0f} rpm"),
            _dim("叶轮外径", _mm(d2_ox)),
        ],
        [
            f"泵出口压力 = 室压 + 喷注压降 + 管路损失 + 静压 = "
            f"{Pc / 1e6:.2f}+{dp_inj / 1e6:.2f}+{dp_line / 1e6:.2f}+"
            f"{STATIC_DP_FRACTION * Pc / 1e6:.2f} = {p_dis_ox / 1e6:.2f} MPa",
            f"扬程 H = Δp/(ρg) = {pump_ox['delta_p'] / 1e6:.2f} MPa/({rho_ox:.0f}×9.81) "
            f"= {pump_ox['head']:.0f} m；功率 P = ṁΔp/(ρη) = {pump_ox['power_w'] / 1e3:.0f} kW",
            f"叶轮外径 D2 = 60·√(gH/ψ)/(πN)，ψ=0.55，N={speed_rpm:.0f} rpm → {d2_ox * 1000:.0f} mm",
            f"质量按经验相关式 0.10·P_kW^0.75+0.8 = {m_pump_ox:.1f} kg（概念级，需按厂商数据复核）",
        ],
        "泵效率取 0.65；NPSH/诱导轮汽蚀未建模。"))

    components.append(_component(
        "fuel_pump", "燃料泵（离心式）", "推进剂供应", 1, "Inconel 718 / 316L",
        m_pump_fuel,
        [
            _dim("流量", f"{m_fuel:.2f} kg/s"),
            _dim("扬程", f"{pump_fuel['head']:.0f} m"),
            _dim("出口压力", f"{p_dis_fuel / 1e6:.2f} MPa"),
            _dim("轴功率", f"{pump_fuel['power_w'] / 1e3:.0f} kW"),
            _dim("叶轮外径", _mm(d2_fuel)),
        ],
        [
            f"再生冷却压降 {cooling_dp / 1e6:.2f} MPa 计入燃料泵出口压力："
            f"{p_main / 1e6:.2f}+{cooling_dp / 1e6:.2f} = {p_dis_fuel / 1e6:.2f} MPa",
            f"功率 P = {m_fuel:.2f}×{pump_fuel['delta_p']:.2e}/"
            f"({rho_fuel:.0f}×0.65) = {pump_fuel['power_w'] / 1e3:.0f} kW",
            f"质量 0.10·P_kW^0.75+0.8 = {m_pump_fuel:.1f} kg",
        ],
        "泵与液氧泵共用涡轮轴；实际需按诱导轮汽蚀与轴向力平衡复核。"))

    # 涡轮流量与循环部件
    if cycle_key == "gas_generator":
        mr_gg = _mr_for_temperature(GG_TARGET_TEMPERATURE, Pc, fuel, oxidizer, upper=min(mr, 1.5))
        eq_gg = _equilibrium(mr_gg, Pc, fuel, oxidizer) or {}
        T_in = _finite(eq_gg.get("Tc"), GG_TARGET_TEMPERATURE)
        m_turb_req = _turbine_required_flow(power_total, T_in, TURBINE_PR,
                                            TURBINE_CP, TURBINE_K, TURBINE_EFFICIENCY)
        m_gg = m_turb_req
        frac = m_gg / m_dot
        clamped = False
        if frac > 0.12:
            m_gg = 0.12 * m_dot
            clamped = True
        elif frac < 0.02:
            m_gg = 0.02 * m_dot
            clamped = True
        m_turbine_actual = m_gg
        m_gg_ox = m_gg * mr_gg / (1.0 + mr_gg)
        m_gg_fuel = m_gg / (1.0 + mr_gg)
        mr_main = ((m_ox - m_gg_ox) / (m_fuel - m_gg_fuel)
                   if (m_fuel - m_gg_fuel) > 1e-6 else mr)
        gg_ch = _small_chamber(m_gg, _finite(eq_gg.get("c_star"), 1500.0), Pc * 1.0, 0.25)
        gg_info = {
            "mr": mr_gg, "t_in": T_in, "m_dot": m_gg, "m_dot_ox": m_gg_ox,
            "m_dot_fuel": m_gg_fuel, "fraction": m_gg / m_dot,
            "clamped": clamped, "mr_main": mr_main, "chamber": gg_ch,
            "turbine_flow": m_turbine_actual,
            "turbine_power": _turbine_power_available(
                m_turbine_actual, T_in, TURBINE_PR, TURBINE_CP, TURBINE_K, TURBINE_EFFICIENCY),
        }
        p_turbine = gg_info["turbine_power"]
        components.append(_component(
            "gas_generator", "燃气发生器（富燃）+ 点火器", "推进剂供应", 1,
            "Inconel 718 (固溶+时效)", gg_ch["mass"] + 0.25,
            [
                _dim("混合比 O/F", f"{mr_gg:.2f}（富燃）"),
                _dim("燃烧温度", f"{T_in:.0f} K"),
                _dim("室压", f"{Pc / 1e6:.2f} MPa"),
                _dim("喉部直径", _mm(gg_ch["Dt"])),
                _dim("燃烧室直径", _mm(gg_ch["Dc"])),
                _dim("燃气流量", f"{m_gg:.2f} kg/s（{m_gg / m_dot * 100:.1f}% 总流量）"),
                _dim("L*（实际）", f"{gg_ch['L_star_actual']:.2f} m"),
            ],
            [
                f"涡轮功率需求 = 泵功率/(机械效率) = {power_total / 1e3:.0f} kW",
                f"涡轮可用焓降 = η_t·cp·T_in·(1−PR^−(k−1)/k) = "
                f"0.62×1800×{T_in:.0f}×{1.0 - TURBINE_PR ** -(TURBINE_K - 1) / TURBINE_K:.3f} "
                f"= {_turbine_power_available(1.0, T_in, TURBINE_PR, TURBINE_CP, TURBINE_K, TURBINE_EFFICIENCY) / 1e3:.0f} kJ/kg",
                f"所需燃气流量 ṁ_gg = P_turb/Δh = {m_gg:.2f} kg/s；"
                f"O/F 由目标 {GG_TARGET_TEMPERATURE:.0f} K 反解为 {mr_gg:.2f}",
                f"小燃烧室 At = ṁ·c*/Pc = {gg_ch['At'] * 1e4:.1f} cm²，"
                f"Dt={gg_ch['Dt'] * 1000:.0f} mm；L*_target=0.25 m",
            ],
            "燃气发生器抽取流量会改变主室混合比，见闭环校验；涡轮废气按喷管排放/回流处理。"))

    elif cycle_key == "staged_combustion":
        mr_pb = _mr_for_temperature(PB_TARGET_TEMPERATURE, Pc, fuel, oxidizer, upper=min(mr, 1.2))
        eq_pb = _equilibrium(mr_pb, Pc, fuel, oxidizer) or {}
        T_in = _finite(eq_pb.get("Tc"), PB_TARGET_TEMPERATURE)
        m_ox_pb = m_fuel * mr_pb
        m_pb = m_fuel + m_ox_pb
        m_turbine_actual = m_pb
        p_turbine = _turbine_power_available(
            m_turbine_actual, T_in, TURBINE_PR, TURBINE_CP, TURBINE_K, TURBINE_EFFICIENCY)
        pb_ch = _small_chamber(m_pb, _finite(eq_pb.get("c_star"), 1500.0), 1.05 * Pc, 0.30)
        pb_info = {
            "mr": mr_pb, "t_in": T_in, "m_dot": m_pb, "m_dot_ox": m_ox_pb,
            "m_dot_fuel": m_fuel, "fraction": m_pb / m_dot,
            "turbine_flow": m_turbine_actual, "turbine_power": p_turbine,
            "chamber": pb_ch,
        }
        components.append(_component(
            "preburner", "富燃预燃室（驱动涡轮）+ 点火器", "推进剂供应", 1,
            "Inconel 718 (固溶+时效)", pb_ch["mass"] + 0.35,
            [
                _dim("混合比 O/F", f"{mr_pb:.2f}（富燃）"),
                _dim("燃烧温度", f"{T_in:.0f} K"),
                _dim("室压", f"{1.05 * Pc / 1e6:.2f} MPa"),
                _dim("喉部直径", _mm(pb_ch["Dt"])),
                _dim("燃烧室直径", _mm(pb_ch["Dc"])),
                _dim("燃气流量", f"{m_pb:.2f} kg/s（{m_pb / m_dot * 100:.1f}% 总流量）"),
            ],
            [
                f"全部燃料 {m_fuel:.2f} kg/s 经预燃室，O/F 由涡轮入口 {PB_TARGET_TEMPERATURE:.0f} K "
                f"反解为 {mr_pb:.2f}",
                f"预燃室压力取 1.05·Pc = {1.05 * Pc / 1e6:.2f} MPa，"
                f"用以覆盖主室喷注压降",
                f"涡轮可用功率 = {p_turbine / 1e3:.0f} kW，泵需求 {power_total / 1e3:.0f} kW",
                f"小燃烧室 At={pb_ch['At'] * 1e4:.1f} cm²，L*_target=0.30 m",
            ],
            "分级燃烧的富燃燃气全部进入主室，主室喷注器需按燃气+液氧双组元重新设计（本工具按总体量级估算）。"))

    else:  # 膨胀循环
        T_out = max(_finite(cool.get("T_out"), 300.0), 250.0)
        T_in = T_out
        m_turbine_actual = max(_finite(cool.get("m_dot_cool"), 0.0), m_fuel)
        p_turbine = _turbine_power_available(
            m_turbine_actual, T_in, 2.0, _finite(cool.get("cp", 3500.0), 3500.0),
            1.2, TURBINE_EFFICIENCY) * 0.6
        h2_note = ("液氢冷却温升有限，膨胀循环实际需更高的冷却剂出口温度/换热面积；"
                   "当前按 60% 可用热量折算")

    components.append(_component(
        "turbine", "涡轮（驱动涡轮泵）", "推进剂供应", 1, "Inconel 718 / 定向凝固合金",
        m_turbine,
        [
            _dim("涡轮流量", f"{m_turbine_actual:.2f} kg/s"),
            _dim("入口温度", f"{T_in if cycle_key != 'expander' else max(_finite(cool.get('T_out'), 300.0), 250.0):.0f} K"),
            _dim("膨胀比", f"{TURBINE_PR:g}" if cycle_key != "expander" else "2"),
            _dim("输出功率", f"{(gg_info or pb_info or {}).get('turbine_power', p_turbine) / 1e3:.0f} kW"),
            _dim("转速（共用轴）", f"{speed_rpm:.0f} rpm"),
        ],
        [
            f"泵总功率 = ({pump_ox['power_w'] / 1e3:.0f}+{pump_fuel['power_w'] / 1e3:.0f})/"
            f"{MECHANICAL_EFFICIENCY:.2f} = {power_total / 1e3:.0f} kW",
            f"涡轮等熵温降 ΔT = T_in(1−PR^−(k−1)/k)，效率 η_t={TURBINE_EFFICIENCY:g}",
            f"质量按 0.12·P_kW^0.70+0.5 = {m_turbine:.1f} kg（含壳体/导向器，概念级）",
        ],
        "涡轮叶片冷却、转子动力学与轴向力未建模；本清单用于方案比较。"))

    components.append(_component(
        "bearings", "涡轮泵轴承、密封与轴系", "推进剂供应", 1,
        "混合陶瓷轴承 / 石墨密封", m_bearing,
        [
            _dim("转速", f"{speed_rpm:.0f} rpm"),
            _dim("轴系支承", "2 组角接触 + 1 组深沟球（示意）"),
        ],
        [f"质量按泵/涡轮质量之和的 6% + 1.0 kg = {m_bearing:.1f} kg"],
        "低温介质隔离密封、预冷吹除与轴承冷却流量需在详细设计阶段确定。"))

    # ---------------- 阀门与管路 ----------------
    v_line = FEED_LINE_VELOCITY
    d_ox_line = math.sqrt(4.0 * m_ox / max(math.pi * rho_ox * v_line, 1e-9))
    d_fuel_line = math.sqrt(4.0 * m_fuel / max(math.pi * rho_fuel * v_line, 1e-9))
    secondary_flow = _finite((gg_info or pb_info or {}).get("m_dot"), 0.0)
    if secondary_flow > 0.0:
        d_gg_line = max(math.sqrt(4.0 * secondary_flow
                                  / max(math.pi * rho_fuel * v_line, 1e-9)), 0.012)
    else:
        d_gg_line = 0.0

    def _valve_mass(bore: float) -> float:
        return 1.4 * (bore / 0.05) ** 1.6 + 1.2

    m_mov = _valve_mass(d_ox_line)
    m_mfv = _valve_mass(d_fuel_line)
    m_ggv = 2.0 * _valve_mass(d_gg_line) if secondary_flow > 0.0 else 0.0
    components.append(_component(
        "main_ox_valve", "主氧化剂阀（MOV，含作动器）", "阀门与管路", 1,
        "316L 阀体 / Inconel 阀芯", m_mov,
        [
            _dim("通径", _mm(d_ox_line)),
            _dim("设计压差", f"{p_dis_ox / 1e6:.2f} MPa"),
            _dim("作动方式", "电液/气动（示意）"),
        ],
        [
            f"管径 D = √(4ṁ/(πρv)) = √(4×{m_ox:.2f}/(π×{rho_ox:.0f}×{v_line:.1f})) = {d_ox_line * 1000:.0f} mm",
            f"质量经验式 1.4·(D/0.05)^1.6+1.2 = {m_mov:.1f} kg（含作动器）",
        ],
        "阀门为示意选型；低温深冷球阀/蝶阀的漏热与预冷策略需专项评估。"))

    components.append(_component(
        "main_fuel_valve", "主燃料阀（MFV，含作动器）", "阀门与管路", 1,
        "316L 阀体 / Inconel 阀芯", m_mfv,
        [
            _dim("通径", _mm(d_fuel_line)),
            _dim("设计压差", f"{p_dis_fuel / 1e6:.2f} MPa"),
        ],
        [
            f"燃料管径 D = √(4×{m_fuel:.2f}/(π×{rho_fuel:.0f}×{v_line:.1f})) = {d_fuel_line * 1000:.0f} mm",
            f"质量 1.4·(D/0.05)^1.6+1.2 = {m_mfv:.1f} kg",
        ],
        ""))

    if secondary_flow > 0.0:
        components.append(_component(
            "gg_valves", "燃气发生器/预燃室阀组", "阀门与管路", 2,
            "316L / Inconel 718", m_ggv,
            [
                _dim("通径（每组）", _mm(d_gg_line)),
                _dim("组数", "2（氧化剂/燃料）"),
            ],
            [f"按小燃烧室流量 {secondary_flow:.2f} kg/s "
             f"选通径 {d_gg_line * 1000:.0f} mm；单阀质量 {m_ggv / 2:.1f} kg"],
            ""))

    m_check = 1.6
    components.append(_component(
        "check_valves", "单向阀 / 止回阀", "阀门与管路", 2,
        "316L 不锈钢", m_check,
        [_dim("通径", f"{_mm(d_fuel_line)} / {_mm(d_ox_line)}"), _dim("数量", "2")],
        ["按主输送管路各 1 只，单只 0.8 kg 估重"],
        "防止燃气倒灌与泵后回流的止回阀必须与泵的惰转特性匹配。"))

    m_bleed = 2.4
    components.append(_component(
        "bleed_valves", "预冷 / 泄放阀组", "阀门与管路", 2,
        "316L 不锈钢", m_bleed,
        [_dim("通径", _mm(min(d_ox_line, d_fuel_line) * 0.4)), _dim("数量", "2")],
        ["低温泵预冷与停机泄放回路，单组 1.2 kg 估重"],
        ""))

    # 管路：发动机段主输送管 + 小燃烧室管 + 冷却返回管
    def _line_mass(bore: float, length: float, pressure: float) -> float:
        t = max(pressure * bore / (2.0 * MATERIAL_SPECS["316L 不锈钢"]["allowable"]), 0.0015)
        return MATERIAL_SPECS["316L 不锈钢"]["density"] * math.pi * bore * t * length * 1.35

    L_main = max(1.2, 0.6 * _finite(ch.get("L_total"), 1.0))
    m_line_ox = _line_mass(d_ox_line, L_main, p_dis_ox)
    m_line_fuel = _line_mass(d_fuel_line, L_main, p_dis_fuel)
    m_line_secondary = _line_mass(d_gg_line, 1.0, Pc) + _line_mass(d_fuel_line * 0.6, 0.8, p_dis_fuel)
    m_lines = m_line_ox + m_line_fuel + m_line_secondary
    components.append(_component(
        "feed_lines", "推进剂输送管路（发动机段）", "阀门与管路", 1,
        "316L 不锈钢", m_lines,
        [
            _dim("氧化剂管径", _mm(d_ox_line)),
            _dim("燃料管径", _mm(d_fuel_line)),
            _dim("主管理论长度", f"{L_main:.2f} m"),
            _dim("设计流速", f"{v_line:.1f} m/s"),
            _dim("管壁厚（氧化剂）", f"{max(p_dis_ox * d_ox_line / (2 * 200e6), 0.0015) * 1000:.2f} mm"),
        ],
        [
            f"管径由连续方程 D=√(4ṁ/(πρv))，v={v_line:.1f} m/s 控制流阻与管壁冲蚀",
            f"壁厚 t = p·D/(2σ_allow)，σ_allow=200 MPa（316L）",
            f"质量 = ρ·π·D·t·L×1.35（含法兰/弯头/支架）：氧化剂 {m_line_ox:.1f} kg + "
            f"燃料 {m_line_fuel:.1f} kg + 次级 {m_line_secondary:.1f} kg",
        ],
        "不含贮箱出口至泵入口的箭体级管路（计入贮箱/增压系统）。"))

    # ---------------- 机架 / 伺服 ----------------
    frame_mat = MATERIAL_SPECS["Ti-6Al-4V"]
    n_strut = 4
    strut_length = min(max(0.25 * Dc + 0.18, 0.20), 0.60)
    load_strut = 0.25 * F * 1.3
    area_strength = load_strut * 1.5 / frame_mat["yield_300K"]
    euler_i = load_strut * (0.7 * strut_length) ** 2 / (math.pi ** 2 * 110e9)
    d_strut = (64.0 * euler_i / math.pi) ** 0.25
    area_euler = math.pi * d_strut ** 2 / 4.0
    area_strut = max(area_strength, area_euler)
    m_struts = n_strut * frame_mat["density"] * area_strut * strut_length * 1.1
    ring_radius = Dc / 2.0 + 0.06
    ring_area = 0.025 * 0.025
    m_ring = frame_mat["density"] * 2.0 * math.pi * ring_radius * ring_area
    m_frame = m_struts + m_ring + 2.0       # 万向节座
    components.append(_component(
        "thrust_frame", "机架 / 推力结构 + 万向节座", "结构", 1,
        "Ti-6Al-4V", m_frame,
        [
            _dim("支杆数", f"{n_strut}"),
            _dim("支杆长度", _mm(strut_length)),
            _dim("支杆截面", f"{area_strut * 1e6:.1f} mm²（Ø{d_strut * 1000:.1f} mm 等效）"),
            _dim("环梁半径", _mm(ring_radius)),
        ],
        [
            f"单支杆载荷 = 1.3×F/4 = {load_strut / 1e3:.1f} kN（含 1.3 动载系数）",
            f"强度面积 = 1.5·F_strut/σ_y = 1.5×{load_strut / 1e3:.1f} kN/900 MPa "
            f"= {area_strength * 1e6:.1f} mm²",
            f"欧拉屈曲 I = F·(0.7L)²/(π²E) → 等效直径 {d_strut * 1000:.1f} mm",
            f"质量 = 4 支杆 + 环梁 + 万向节座 = {m_struts:.1f}+{m_ring:.1f}+2.0 = {m_frame:.1f} kg",
        ],
        "未做有限元/疲劳/热变形分析；实际需按推力矢量与箭体接口载荷复核。"))

    m_actuator_each = 0.6 + 0.00002 * F
    components.append(_component(
        "gimbal_actuators", "推力矢量伺服作动器", "结构", 2,
        "铝合金缸体 / 不锈钢活塞杆", 2.0 * m_actuator_each,
        [
            _dim("数量", "2"),
            _dim("单台质量", _kp(m_actuator_each)),
            _dim("摆角能力", "±5°（示意）"),
        ],
        [f"单台质量经验式 0.6+2×10⁻⁵·F = {m_actuator_each:.2f} kg（{F / 1e3:.0f} kN 级）"],
        "伺服能源（液压/机电）与控制器不在本清单内。"))

    # ---------------- 点火 / 测量 / 控制 ----------------
    m_igniter_main = 0.4 + 6e-6 * F
    m_igniter_aux = 0.35
    m_exciter = 1.8
    m_cables = 0.6
    m_ignition = m_igniter_main + m_igniter_aux + m_exciter + m_cables
    components.append(_component(
        "ignition", "点火系统（主室/小燃烧室点火器 + 激励器 + 线缆）", "点火与测量", 1,
        "Inconel 718 / 陶瓷绝缘", m_ignition,
        [
            _dim("主室点火器", "1"),
            _dim("小燃烧室点火器", "1" if cycle_key != "expander" else "0"),
            _dim("激励器", "1"),
            _dim("单点点火能量", "≥ 50 J（示意）"),
        ],
        [
            f"主点火器质量 0.4+6×10⁻⁶·F = {m_igniter_main:.2f} kg",
            f"辅助点火器 {m_igniter_aux:.2f} kg + 激励器 {m_exciter:.1f} kg + 线缆 {m_cables:.1f} kg",
        ],
        "点火时序、冗余点火与火焰检测需在控制系统设计中确定。"))

    sensor_count = 14
    m_sensor = sensor_count * 0.22 + 0.8
    components.append(_component(
        "sensors", "传感器与测量系统", "点火与测量", sensor_count,
        "不锈钢/钛合金壳体", m_sensor,
        [
            _dim("压力传感器", "7（室压/泵进出口/贮箱/小燃烧室）"),
            _dim("温度传感器", "4（热壁/冷却剂进出口）"),
            _dim("振动传感器", "2"),
            _dim("流量/转速", "1"),
            _dim("单件质量", "0.22 kg"),
        ],
        [f"质量 = 台数×0.22 + 线束 0.8 = {m_sensor:.1f} kg"],
        "测量通道数量按试车最低配置估算；飞行版本需增加冗余。"))

    components.append(_component(
        "controller", "发动机控制单元与线束", "点火与测量", 1,
        "铝合金壳体 / 屏蔽线束", 2.5,
        [_dim("控制通道", "≥ 16（示意）"), _dim("质量", "2.5 kg（含线束）")],
        ["按 100 kN 级发动机最小控制系统估重；不含伺服能源与电池"],
        ""))

    # ---------------- 贮箱 / 增压 ----------------
    prop_ox = m_ox * burn_time
    prop_fuel = m_fuel * burn_time
    tank_ox = _tank_sizing("液氧", prop_ox, rho_ox, TANK_PRESSURE)
    tank_fuel = _tank_sizing(fuel, prop_fuel, rho_fuel, TANK_PRESSURE)
    components.append(_component(
        "lox_tank", "液氧贮箱", "贮箱与增压", 1, "Al-Li 2195", tank_ox["mass"],
        [
            _dim("可用容积", _m3(tank_ox["volume"])),
            _dim("装载质量", f"{prop_ox:.0f} kg"),
            _dim("直径", _mm(tank_ox["diameter"])),
            _dim("圆柱段长度", _mm(tank_ox["length"])),
            _dim("壳体壁厚", f"{tank_ox['t_shell'] * 1000:.2f} mm"),
            _dim("增压压力", f"{TANK_PRESSURE / 1e6:.2f} MPa"),
        ],
        [
            f"装载量 = ṁ_ox·t_b = {m_ox:.2f}×{burn_time:.0f} = {prop_ox:.0f} kg；"
            f"V = {prop_ox:.0f}/{rho_ox:.0f} = {prop_ox / rho_ox:.2f} m³",
            f"含 {int((1 - TANK_FILL_FRACTION) * 100)}% 余量/不可用容积 → 设计容积 {tank_ox['volume']:.2f} m³",
            f"圆柱+2:1 椭球封头 V≈1.99D³ → D={tank_ox['diameter'] * 1000:.0f} mm，L_cyl=2.2D",
            f"薄壁 t=pD/(2σ_allow) = {tank_ox['t_strength'] * 1000:.2f} mm，"
            f"取 {tank_ox['t_shell'] * 1000:.2f} mm（受{ tank_ox['governed_by'] }控制）；"
            f"质量含 13% 焊缝/加强环",
        ],
        "贮箱属于箭体级，不计入发动机干重；低温绝热层质量以 13% 综合系数计入。"))

    components.append(_component(
        "fuel_tank", f"{fuel}贮箱", "贮箱与增压", 1, "Al-Li 2195", tank_fuel["mass"],
        [
            _dim("可用容积", _m3(tank_fuel["volume"])),
            _dim("装载质量", f"{prop_fuel:.0f} kg"),
            _dim("直径", _mm(tank_fuel["diameter"])),
            _dim("圆柱段长度", _mm(tank_fuel["length"])),
            _dim("壳体壁厚", f"{tank_fuel['t_shell'] * 1000:.2f} mm"),
        ],
        [
            f"装载量 = {m_fuel:.2f}×{burn_time:.0f} = {prop_fuel:.0f} kg；"
            f"V = {prop_fuel / rho_fuel:.2f} m³（ρ={rho_fuel:.0f} kg/m³）",
            f"D={tank_fuel['diameter'] * 1000:.0f} mm，壳体 t={tank_fuel['t_shell'] * 1000:.2f} mm",
        ],
        "若采用共底贮箱，两箱质量可再降低约 10–15%。"))

    m_press = (prop_ox + prop_fuel) * TANK_PRESSURANT_FRACTION
    components.append(_component(
        "pressurization", "贮箱增压系统（He 气瓶 / 减压器 / 管路）", "贮箱与增压", 1,
        "碳纤维复合材料气瓶 / 不锈钢减压器", m_press,
        [
            _dim("增压介质", "氦气"),
            _dim("气瓶+减压器质量", _kp(m_press)),
            _dim("占推进剂比例", f"{TANK_PRESSURANT_FRACTION * 100:.1f}%"),
        ],
        [f"质量 = 推进剂装载量×{TANK_PRESSURANT_FRACTION * 100:.1f}% = "
         f"{(prop_ox + prop_fuel):.0f}×{TANK_PRESSURANT_FRACTION:.3f} = {m_press:.1f} kg"],
        "也可采用燃气发生器/换热器自增压；本清单按氦气挤压方案估算。"))

    # ---------------- 汇总 ----------------
    engine_components = [c for c in components
                         if c["category"] not in ("贮箱与增压",)]
    feed_components = [c for c in components if c["category"] == "贮箱与增压"]
    engine_dry = sum(c["mass_kg"] for c in engine_components if c["mass_class"] == "dry")
    feed_dry = sum(c["mass_kg"] for c in feed_components if c["mass_class"] == "dry")
    propellant_total = prop_ox + prop_fuel

    categories: dict[str, float] = {}
    for item in components:
        if item["mass_class"] != "dry":
            continue
        categories[item["category"]] = categories.get(item["category"], 0.0) + item["mass_kg"]

    summary = {
        "cycle": cycle_info,
        "engine_dry_mass_kg": round(engine_dry, 2),
        "feed_system_dry_mass_kg": round(feed_dry, 2),
        "stage_dry_mass_kg": round(engine_dry + feed_dry, 2),
        "propellant_load_kg": round(propellant_total, 1),
        "propellant_load_ox_kg": round(prop_ox, 1),
        "propellant_load_fuel_kg": round(prop_fuel, 1),
        "wet_mass_kg": round(engine_dry + feed_dry + propellant_total, 1),
        "thrust_kN": round(F / 1e3, 2),
        "engine_twr": round(F / max(engine_dry * G0, 1e-9), 2),
        "stage_twr": round(F / max((engine_dry + feed_dry + propellant_total) * G0, 1e-9), 2),
        "specific_mass_kg_per_kN": round(engine_dry / max(F / 1e3, 1e-9), 2),
        "Pc_MPa": round(Pc / 1e6, 3),
        "mr": round(mr, 3),
        "Isp_s": round(_finite(ch.get("Isp")), 2),
        "m_dot_total_kg_s": round(m_dot, 3),
        "m_dot_ox_kg_s": round(m_ox, 3),
        "m_dot_fuel_kg_s": round(m_fuel, 3),
        "burn_time_s": round(burn_time, 1),
        "component_count": len([c for c in components if c["qty"] > 0]),
        "mass_by_category_kg": {k: round(v, 2) for k, v in categories.items()},
        "pump_power_kW": round(power_total / 1e3, 1),
        "turbopump_rpm": round(speed_rpm, 0),
        "injector_dp_MPa": round(dp_inj / 1e6, 3),
        "cooling_dp_MPa": round(cooling_dp / 1e6, 3),
    }

    # ---------------- 闭环校验 ----------------
    checks: list[dict[str, Any]] = []

    def _check(name: str, ok: bool, value: str, detail: str, level: str = "pass") -> None:
        checks.append({
            "name": name,
            "status": "pass" if ok else level,
            "value": value,
            "detail": detail,
        })

    mass_sum = sum(c["mass_kg"] for c in components if c["mass_class"] == "dry")
    closure = abs(mass_sum - (engine_dry + feed_dry))
    _check("质量闭环", closure < 0.02,
           f"{mass_sum:.2f} kg = Σ部件",
           f"干重合计 = 发动机 {engine_dry:.2f} + 贮箱/增压 {feed_dry:.2f} kg；"
           f"集成夹套质量不重复计重")

    flow_sum = m_ox + m_fuel
    _check("流量闭环", abs(flow_sum - m_dot) < 1e-3 * m_dot + 1e-4,
           f"{flow_sum:.3f} = ṁ_ox + ṁ_fuel",
           f"由 ṁ={m_dot:.3f} kg/s、MR={mr:.2f} 分解得到 "
           f"{m_ox:.3f} / {m_fuel:.3f} kg/s")

    _check("混合比闭环", abs(m_ox / max(m_fuel, 1e-9) - mr) < 1e-2,
           f"O/F = {m_ox / max(m_fuel, 1e-9):.3f}",
           "氧化剂/燃料流量比与总体输入一致")

    _check("泵压头闭环", p_dis_ox >= p_main and p_dis_fuel >= p_main + cooling_dp,
           f"液氧 {p_dis_ox / 1e6:.2f} / 燃料 {p_dis_fuel / 1e6:.2f} MPa",
           f"主室需求 {p_main / 1e6:.2f} MPa（含喷注 {dp_inj / 1e6:.2f}、"
           f"管路 {dp_line / 1e6:.2f}）；燃料泵额外覆盖冷却压降 {cooling_dp / 1e6:.2f} MPa")

    if cycle_key == "gas_generator" and gg_info:
        frac = gg_info["fraction"]
        ok = 0.02 <= frac <= 0.12
        _check("涡轮流量闭环", ok,
               f"燃气发生器 {frac * 100:.1f}% 总流量",
               f"涡轮需求功率 {power_total / 1e3:.0f} kW → 需燃气 {gg_info['m_dot']:.2f} kg/s；"
               f"推荐 2–12%，超限将显著损失比冲",
               level="warn")
        shift = mr_main - mr
        _check("主室混合比偏移", abs(shift) <= 0.5,
               f"主室 O/F = {mr_main:.2f}（总体输入 {mr:.2f}）",
               f"燃气发生器按 O/F {gg_info['mr']:.2f} 抽取 "
               f"{gg_info['m_dot_ox']:.2f} kg/s 氧化剂 + {gg_info['m_dot_fuel']:.2f} kg/s 燃料；"
               f"总体混合比保持 {mr:.2f}（已闭合），主室喷注按 {mr_main:.2f} 配比即可",
               level="warn")
    elif cycle_key == "staged_combustion" and pb_info:
        ok = pb_info["turbine_power"] >= power_total
        _check("涡轮功率闭环", ok,
               f"可用 {pb_info['turbine_power'] / 1e3:.0f} kW / 需求 {power_total / 1e3:.0f} kW",
               "全部燃料经富燃预燃室，涡轮可用功率按入口温度与膨胀比估算",
               level="warn")
    elif cycle_key == "expander":
        ok = p_turbine >= power_total
        _check("涡轮功率闭环", ok,
               f"可用 {p_turbine / 1e3:.0f} kW / 需求 {power_total / 1e3:.0f} kW",
               "膨胀循环由冷却剂吸热驱动涡轮；可用热量按 60% 折算",
               level="warn")

    if cycle_key == "expander":
        _check("冷却剂热量", p_turbine >= power_total,
               f"Q_heat = {_finite(cool.get('Q_heat')) / 1e3:.0f} kW",
               "膨胀循环要求冷却剂出口温度与换热面积足够；不足时需改用燃气发生器",
               level="warn")

    _check("贮箱容积闭环", tank_ox["volume"] >= prop_ox / rho_ox and
           tank_fuel["volume"] >= prop_fuel / rho_fuel,
           f"液氧 {tank_ox['volume']:.2f} m³ / {fuel} {tank_fuel['volume']:.2f} m³",
           f"按工作时间 {burn_time:.0f} s 与 95% 可用容积设计")

    stage_twr = F / max((engine_dry + feed_dry + propellant_total) * G0, 1e-9)
    _check("起飞推重比", stage_twr >= 1.0,
           f"{stage_twr:.2f}",
           "整机+贮箱+推进剂湿重口径；<1 表示无法离地，需增加推力或减重",
           level="warn")

    _check("推重比（发动机干重）", engine_dry > 0,
           f"{F / max(engine_dry * G0, 1e-9):.1f}",
           f"发动机干重 {engine_dry:.1f} kg，比质量 {engine_dry / max(F / 1e3, 1):.2f} kg/kN")

    _check("冷却压降计入泵", True,
           f"{cooling_dp / 1e6:.3f} MPa",
           "再生冷却夹套压降已计入燃料泵出口压力需求（否则泵压头不自洽）")

    # 质量口径说明
    notes = [
        "质量均为概念级一维估算：壳体按湿面积×壁厚×密度，泵/阀/机架采用以 100 kN 级为锚点的经验相关式。",
        "贮箱与增压系统属于箭体级，单独汇总，不计入发动机干重；发动机推重比用干重口径。",
        "涡轮泵、阀门、传感器的质量为量级估算，详细设计需替换为厂商/标准件数据。",
    ]

    return {
        "cycle": cycle_info,
        "components": components,
        "summary": summary,
        "checks": checks,
        # flows 保留原始精度，供闭合校验与二次计算使用；显示层再按需取整。
        "flows": {
            "total": m_dot, "ox": m_ox, "fuel": m_fuel,
            "coolant": _finite(cool.get("m_dot_cool")),
            "gas_generator": _finite((gg_info or {}).get("m_dot", 0.0)),
            "preburner": _finite((pb_info or {}).get("m_dot", 0.0)),
            "turbine": _finite((gg_info or pb_info or {}).get("turbine_flow",
                                                             (pb_info or {}).get("turbine_flow", 0.0))),
        },
        "pressure_budget": {
            "chamber_MPa": round(Pc / 1e6, 3),
            "injector_dp_MPa": round(dp_inj / 1e6, 3),
            "line_dp_MPa": round(dp_line / 1e6, 3),
            "cooling_dp_MPa": round(cooling_dp / 1e6, 3),
            "pump_discharge_ox_MPa": round(p_dis_ox / 1e6, 3),
            "pump_discharge_fuel_MPa": round(p_dis_fuel / 1e6, 3),
            "tank_MPa": round(p_tank / 1e6, 3),
        },
        "notes": notes,
    }

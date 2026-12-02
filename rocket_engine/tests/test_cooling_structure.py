# -*- coding: utf-8 -*-
"""再生冷却、壁厚与应力分析测试（对应任务 5 / 6 / 7）。"""

import numpy as np
import pytest

import design

COOLING_KEYS = (
    "N", "h", "w", "m_dot_cool", "T_in", "T_out", "boiling", "h_conv",
    "q_wall", "CHF", "margin_CHF", "v_actual", "Re", "Nu", "f_friction", "Dh",
    "area_per", "dp", "dp_MPa", "dp_friction", "dp_bend", "dp_minor",
    "T_wall_est", "T_wall_gas", "T_wall_cool", "t_liner", "h_gas", "Q_heat",
    "warnings",
)


# --------------------------------------------------------------------------- #
# 5. design_cooling
# --------------------------------------------------------------------------- #

def test_design_cooling_methane_physical_consistency(cooling, chamber):
    """甲烷再生冷却的通道、温升、压降与热流应符合物理约束。"""
    # 通道数量与尺寸
    assert cooling["N"] >= 1
    assert cooling["h"] >= design.HARD_MIN_CHANNEL, (
        f"通道高度 {cooling['h'] * 1000:.3f} mm 小于硬下限 "
        f"{design.HARD_MIN_CHANNEL * 1000:.1f} mm")
    assert cooling["w"] >= design.HARD_MIN_CHANNEL
    assert 1e-4 <= cooling["h"] <= 0.01, f"通道高度 {cooling['h']} m 量级不合理"
    assert 1e-4 <= cooling["w"] <= 0.02, f"通道宽度 {cooling['w']} m 量级不合理"

    # 温度链：冷却剂入口 < 热壁 < 燃气总温
    assert cooling["T_in"] > 0.0
    assert cooling["T_out"] > 0.0
    assert cooling["T_in"] < cooling["T_wall_est"] < chamber["Tc"], (
        f"温度链异常: T_in={cooling['T_in']:.0f}, "
        f"T_wall={cooling['T_wall_est']:.0f}, Tc={chamber['Tc']:.0f} K")
    # 冷却剂沿程吸热，出口温度应高于入口
    assert cooling["T_out"] > cooling["T_in"]

    # 压降与热流必须为正
    assert cooling["dp"] > 0.0
    assert cooling["dp_MPa"] == pytest.approx(cooling["dp"] / 1e6, rel=1e-12)
    assert cooling["q_wall"] > 0.0
    assert cooling["h_conv"] > 0.0
    assert cooling["Q_heat"] > 0.0
    # 压降分量之和与总压降一致
    assert cooling["dp"] == pytest.approx(
        cooling["dp_friction"] + cooling["dp_bend"] + cooling["dp_minor"], rel=1e-9)

    # CHF / margin 键存在且取值自洽
    assert cooling["CHF"] > 0.0
    assert 0.0 <= cooling["margin_CHF"] <= 1.0 + 1e-9

    # 必需的键齐全；warnings 必须是 list（允许超温等告警）
    for key in COOLING_KEYS:
        assert key in cooling, f"冷却结果缺少键 {key}"
    assert isinstance(cooling["warnings"], list)
    for item in cooling["warnings"]:
        assert isinstance(item, str)


def test_design_cooling_lox_coolant_does_not_crash(chamber):
    """液氧作冷却剂时不应抛异常，返回结构完整且数值有限。"""
    cooling = design.design_cooling(chamber, "Inconel718_HT", coolant="液氧")
    assert cooling["N"] >= 1
    assert cooling["h"] >= design.HARD_MIN_CHANNEL
    assert np.isfinite([cooling["T_out"], cooling["T_wall_est"],
                        cooling["dp"], cooling["q_wall"]]).all()
    assert cooling["T_out"] > 0.0
    assert cooling["dp"] > 0.0
    assert cooling["q_wall"] > 0.0
    assert isinstance(cooling["warnings"], list)


def test_design_cooling_channel_area_conserved(cooling):
    """通道截面积 = h × w，且总流通面积与流速、体积流量自洽。

    v_actual 必须等于 Q_vol / (N·h·w)。若迭代在“通道已到材料最小尺寸、
    壁温仍超限”时不收敛，返回的流速不能是上一次迭代乘 1.15 后的陈旧值。
    """
    assert cooling["area_per"] == pytest.approx(cooling["h"] * cooling["w"], rel=1e-9)
    # 用模块自带的冷却剂物性计算体积流量（甲烷 T_in=90 K 时 rho=420 kg/m³）
    rho = design.COOLANT_PROPS["甲烷"]["rho"](cooling["T_in"])
    q_vol = cooling["m_dot_cool"] / rho
    v_expected = q_vol / (cooling["N"] * cooling["area_per"])
    assert cooling["v_actual"] == pytest.approx(v_expected, rel=0.02), (
        f"v_actual={cooling['v_actual']:.3f} m/s 与 Q_vol/(N·area_per)="
        f"{v_expected:.3f} m/s 不一致（迭代收敛/返回值更新问题）")
    # 雷诺数也应与返回的 v/Dh 自洽
    mu = design.COOLANT_PROPS["甲烷"]["mu"](cooling["T_in"])
    re_expected = rho * cooling["v_actual"] * cooling["Dh"] / mu
    assert cooling["Re"] == pytest.approx(re_expected, rel=1e-6)


# --------------------------------------------------------------------------- #
# 6. 壁厚设计
# --------------------------------------------------------------------------- #

def test_thickness_design(thickness):
    """单材料壁厚：>0，且不低于材料最小壁厚。"""
    material = design.get_material("Inconel718_HT")
    min_wall = float(material["min_wall"])
    for key in ("cylindrical", "throat", "head", "total"):
        assert thickness[key] > 0.0, f"{key} 壁厚应为正"
    assert thickness["cylindrical"] >= min_wall, (
        f"筒段壁厚 {thickness['cylindrical']} < 材料最小壁厚 {min_wall}")
    assert thickness["throat"] >= min_wall
    assert thickness["head"] >= min_wall
    # 应力与安全系数自洽
    assert thickness["sigma_allow"] > 0.0
    assert thickness["sigma_yield"] > 0.0
    assert thickness["SF"] >= 1.0


def test_thickness_scales_with_pressure(chamber):
    """室压升高时所需壁厚应增大（薄壁圆筒 t ∝ Pc）。"""
    low = design.thickness_design({**chamber, "Pc": 3e6}, "Inconel718_HT")
    high = design.thickness_design({**chamber, "Pc": 9e6}, "Inconel718_HT")
    assert high["cylindrical"] > low["cylindrical"]


def test_multi_material_design(chamber):
    """双层壁厚：内外层均 >0，总壁厚不小于两层之和（浮点容差）。"""
    result = design.multi_material_design(chamber, "铜合金_GRCop84", "Inconel718_HT")
    assert result["inner"] > 0.0
    assert result["outer"] > 0.0
    assert result["total"] >= result["inner"] + result["outer"] - 1e-12
    assert result["total"] >= design.HARD_MIN_WALL - 1e-12
    assert result["sigma_inner"] > 0.0
    assert result["sigma_outer"] > 0.0


# --------------------------------------------------------------------------- #
# 7. 应力分析
# --------------------------------------------------------------------------- #

def test_stress_analysis_with_wall_temperatures(chamber, cooling, thickness):
    """给定热壁/冷壁温度时，热应力必须 >0 且各项应力有限。"""
    chamber_with_walls = dict(chamber)
    chamber_with_walls["T_wall_gas"] = cooling["T_wall_gas"]
    chamber_with_walls["T_wall_cool"] = cooling["T_wall_cool"]
    assert chamber_with_walls["T_wall_gas"] > chamber_with_walls["T_wall_cool"]

    result = design.stress_analysis(
        chamber_with_walls, thickness["total"], "Inconel718_HT")

    assert "error" not in result, f"应力分析返回错误: {result.get('error')}"
    assert result["thermal_stress"] > 0.0, "存在壁面温差时热应力应 >0"
    assert result["hoop_stress"] > 0.0
    assert result["axial_stress"] > 0.0
    assert np.isfinite(result["margin"])
    assert np.isfinite(result["von_mises"])
    assert result["von_mises"] > 0.0
    assert result["total_stress"] == pytest.approx(result["von_mises"], rel=1e-12)
    # 热应力按 E·α·ΔT/(2(1-ν)) 计算，应与温差成正比
    expected_thermal = (200e9 * 1.3e-5 * result["delta_T_wall"]
                        / (2.0 * (1.0 - 0.30))) / 1e6
    assert result["thermal_stress"] == pytest.approx(expected_thermal, rel=1e-6)
    # 安全系数与裕度自洽：margin = sigma_y / von_mises - 1
    assert result["safety_factor"] == pytest.approx(1.0 + result["margin"], rel=1e-9)


def test_stress_analysis_default_wall_temperature(chamber, cooling, thickness):
    """不显式提供壁面温度时（传入 T_wall_est），应力仍应有限。"""
    result = design.stress_analysis(
        chamber, thickness["total"], "Inconel718_HT",
        T_wall=cooling["T_wall_est"])
    assert np.isfinite(result["margin"])
    assert np.isfinite(result["von_mises"])
    assert result["von_mises"] > 0.0


def test_stress_analysis_missing_fields_returns_dict():
    """缺少几何字段时应返回带 error 的 dict，而不是抛异常（GUI 防崩溃）。"""
    empty = design.stress_analysis({}, 0.01, "Inconel718_HT")
    assert isinstance(empty, dict)
    assert "error" in empty
    partial = design.stress_analysis({"Pc": 6e6}, 0.01, "Inconel718_HT")
    assert isinstance(partial, dict)
    assert "error" in partial

    # 有 Dt 但没有 Dc 时仍可用 Dt 推算
    dt_only = design.stress_analysis({"Pc": 6e6, "Dt": 0.12}, 0.01, "Inconel718_HT")
    assert "error" not in dt_only
    assert np.isfinite(dt_only["von_mises"])

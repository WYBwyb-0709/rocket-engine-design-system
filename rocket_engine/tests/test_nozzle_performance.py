# -*- coding: utf-8 -*-
"""喷管设计、性能曲线、参数扫描与敏感度分析测试（对应任务 4 / 12 / 13）。"""

import numpy as np
import pytest

import design

P_AMB_SEA_LEVEL = 101325.0


# --------------------------------------------------------------------------- #
# 4. design_chamber：海平面 / 真空
# --------------------------------------------------------------------------- #

def test_design_chamber_sea_level_physical_ranges(chamber):
    """海平面基准设计点的一维参数应落在工程合理范围。"""
    # 比冲：甲烷/液氧海平面 250–310 s
    assert 250.0 <= chamber["Isp"] <= 310.0, f"Isp = {chamber['Isp']:.2f} s 超出 250–310"
    # 面积比：6 MPa → 1 atm 最佳膨胀约 5–30
    assert 5.0 <= chamber["ar_e"] <= 30.0, f"ar_e = {chamber['ar_e']:.2f} 超出 5–30"
    # 喉部直径：100 kN 级发动机约 0.08–0.20 m
    assert 0.08 <= chamber["Dt"] <= 0.20, f"Dt = {chamber['Dt']:.4f} m 超出 0.08–0.20"


def test_design_chamber_geometry_positive(chamber):
    """燃烧室/收敛段/扩张段长度必须为正，且总长等于各段之和。"""
    for key in ("L_cyl", "L_con", "L_div"):
        assert chamber[key] > 0.0, f"{key} = {chamber[key]} 应为正"
    assert chamber["L_total"] == pytest.approx(
        chamber["L_cyl"] + chamber["L_con"] + chamber["L_div"], rel=1e-12)
    # 喉部面积与直径的一致性
    assert chamber["At"] == pytest.approx(np.pi * (chamber["Dt"] / 2.0) ** 2, rel=1e-12)
    # 扩张比与出口/喉部直径的一致性
    assert chamber["ar_e"] == pytest.approx((chamber["De"] / chamber["Dt"]) ** 2, rel=1e-9)
    # 燃烧室直径由收缩比确定（默认 3）
    assert chamber["Dc"] > chamber["Dt"]


def test_design_chamber_sea_level_exit_pressure_matches_ambient(chamber):
    """海平面按最佳膨胀设计：出口静压应等于环境压力（相对误差 <5%）。"""
    assert chamber["Pe"] == pytest.approx(P_AMB_SEA_LEVEL, rel=0.05), (
        f"Pe = {chamber['Pe']:.0f} Pa，相对 101325 Pa 偏差 "
        f"{abs(chamber['Pe'] - P_AMB_SEA_LEVEL) / P_AMB_SEA_LEVEL:.1%}")


def test_design_chamber_vacuum_expands_more_and_higher_isp(chamber, vacuum_chamber):
    """真空设计：面积比不小于海平面设计，且比冲更高。"""
    assert vacuum_chamber["ar_e"] >= chamber["ar_e"]
    assert vacuum_chamber["Isp"] > chamber["Isp"], (
        f"真空 Isp={vacuum_chamber['Isp']:.1f} s 未高于海平面 Isp={chamber['Isp']:.1f} s")
    assert vacuum_chamber["Pe"] < chamber["Pe"]


def test_design_chamber_mass_and_thrust_consistency(chamber):
    """推力、质量流量与比冲应自洽：F = m_dot * Isp * g0。"""
    recovered = chamber["m_dot"] * chamber["Isp"] * design.G0
    assert recovered == pytest.approx(chamber["F"], rel=1e-9)


# --------------------------------------------------------------------------- #
# 12. 性能曲线
# --------------------------------------------------------------------------- #

def test_performance_curves_shape_and_altitudes(chamber):
    curves = design.performance_curves(chamber)
    assert isinstance(curves, list)
    assert len(curves) == 20, f"性能曲线应有 20 个点，实际 {len(curves)}"
    altitudes = np.array([point["altitude"] for point in curves])
    assert altitudes[0] == pytest.approx(0.0)
    assert altitudes[-1] == pytest.approx(50000.0)
    assert np.all(np.diff(altitudes) > 0.0), "高度序列不是单调递增"
    for point in curves:
        for key in ("Isp", "Isp_vac", "p_amb", "Cf", "thrust"):
            assert key in point
            assert np.isfinite(point[key]), f"{key} 非有限值: {point[key]}"


def test_performance_curves_isp_extremes(chamber):
    """Isp 在高度 0 处最低、50 km 处最高（环境压力随高度下降）。"""
    curves = design.performance_curves(chamber)
    isp = np.array([point["Isp"] for point in curves])
    assert int(np.argmin(isp)) == 0, "Isp 最低点不在高度 0"
    assert int(np.argmax(isp)) == len(curves) - 1, "Isp 最高点不在 50 km"
    assert isp[-1] > isp[0]


def test_performance_curves_ambient_pressure_monotonic(chamber):
    """环境压力应随高度严格单调下降（ISA 标准大气）。"""
    curves = design.performance_curves(chamber)
    p_amb = np.array([point["p_amb"] for point in curves])
    assert np.all(np.diff(p_amb) < 0.0), "环境压力不是单调下降"
    assert p_amb[0] == pytest.approx(P_AMB_SEA_LEVEL, rel=1e-6)
    assert 0.0 < p_amb[-1] < p_amb[0]


# --------------------------------------------------------------------------- #
# 13. 参数扫描 / 敏感度
# --------------------------------------------------------------------------- #

def test_parameter_scan_grid_and_callback(chamber):
    """3×3 参数扫描应返回 9 个点（允许个别失败但 ≥7），callback 收尾到 100。"""
    progress = []
    results = design.parameter_scan(
        100e3,
        {"Pc": (5e6, 7e6), "mr": (3.0, 3.6)},
        steps=3,
        callback=progress.append,
    )
    assert 7 <= len(results) <= 9, f"扫描返回 {len(results)} 个点，应约 9（≥7）"
    assert next(iter(progress), None) is not None, "callback 未被调用"
    assert progress[-1] == pytest.approx(100.0, rel=1e-9), (
        f"callback 最后进度为 {progress[-1]}，未到 100")
    # 结果覆盖室压/混合比网格边界
    pc_values = sorted({round(item["Pc"], 6) for item in results})
    mr_values = sorted({round(item["mr"], 6) for item in results})
    assert pc_values[0] == pytest.approx(5.0) and pc_values[-1] == pytest.approx(7.0)
    assert mr_values[0] == pytest.approx(3.0) and mr_values[-1] == pytest.approx(3.6)
    for item in results:
        assert np.isfinite(item["Isp"]) and item["Isp"] > 200.0, f"扫描点 Isp 异常: {item}"
        assert np.isfinite(item["Tc"]) and item["Tc"] > 1500.0, f"扫描点 Tc 异常: {item}"
        assert item["Dt"] > 0.0 and item["t_wall"] > 0.0
        assert item["N"] >= 1


def test_parameter_scan_failure_does_not_abort(chamber):
    """非法扫描范围不应抛异常，而是返回空/少量结果（健壮性）。"""
    progress = []
    results = design.parameter_scan(
        100e3, {"Pc": (-1.0, 0.0), "mr": (3.0, 3.6)}, steps=2,
        callback=progress.append)
    assert isinstance(results, list)
    assert progress[-1] == pytest.approx(100.0)


def test_sensitivity_analysis(chamber):
    """敏感度分析应返回 Pc / mr 两项，基准 Isp 与 design_chamber 一致。"""
    sensitivity = design.sensitivity_analysis(100e3, 6e6, 3.4)
    assert set(sensitivity.keys()) == {"Pc", "mr"}, f"实际键: {set(sensitivity.keys())}"
    for name, item in sensitivity.items():
        assert item["base_Isp"] == pytest.approx(chamber["Isp"], rel=1e-9), (
            f"{name}: base_Isp={item['base_Isp']:.4f} 与 design_chamber "
            f"Isp={chamber['Isp']:.4f} 不一致")
        assert len(item["samples"]) >= 2
        assert np.isfinite(item["sensitivity"])
        assert item["sensitivity"] > 0.0, f"{name} 敏感度应为正"
        lo, hi = item["impact_range"]
        assert lo <= hi and np.isfinite([lo, hi]).all()
    assert sensitivity["Pc"]["base"] == pytest.approx(6e6)
    assert sensitivity["mr"]["base"] == pytest.approx(3.4)

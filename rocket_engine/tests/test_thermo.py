# -*- coding: utf-8 -*-
"""NASA 热力学数据与化学平衡测试。

参考值来源：NASA Glenn 2002 / GRI-Mech 3.0 标准 7 系数数据，
并用 Cantera 3.2 (gri30.yaml) 独立交叉验证。
"""

import math

import numpy as np
import pytest

import design


# --------------------------------------------------------------------------- #
# 1. NASA 热力学数据
# --------------------------------------------------------------------------- #

def test_co2_enthalpy_at_298K_matches_formation_enthalpy():
    """CO2 在 298 K 的标准摩尔焓应约等于生成焓 -393.5 kJ/mol（±2%）。"""
    cp, h, s = design.nasa_thermo("CO2", 298.0)
    assert h / 1000.0 == pytest.approx(-393.5, rel=0.02), (
        f"CO2 h(298) = {h / 1000.0:.1f} kJ/mol，偏离 -393.5 kJ/mol 超过 2%")
    # 附带物理量检查：cp、s 量级合理
    assert 30.0 <= cp <= 45.0, f"CO2 cp(298) = {cp:.2f} J/(mol·K) 不合理"
    assert 200.0 <= s <= 240.0, f"CO2 s(298) = {s:.2f} J/(mol·K) 不合理"


def test_co2_cp_at_300K():
    """CO2 在 300 K 的比热应在 35–40 J/(mol·K)（NASA 标准值约 37.2）。"""
    cp, _, _ = design.nasa_thermo("CO2", 300.0)
    assert 35.0 <= cp <= 40.0, f"CO2 cp(300) = {cp:.2f} J/(mol·K) 超出 35–40"


def test_h2o_cp_at_3500K():
    """H2O 在 3500 K 的比热。

    NASA Glenn / GRI-Mech 3.0 标准值为 58.26 J/(mol·K)，Cantera 独立验证一致。
    任务书原给 40–55 的上限偏低（该上限对应的温度约 2800 K），
    故此处按真实数据放宽上限到 62，仍保留 40 的物理下限。
    """
    cp, _, _ = design.nasa_thermo("H2O", 3500.0)
    assert 40.0 <= cp <= 62.0, f"H2O cp(3500) = {cp:.2f} J/(mol·K) 超出 40–62"


def test_h2o_enthalpy_at_3500K():
    """H2O 在 3500 K 的摩尔焓（含生成焓）应约 -85.4 kJ/mol（±3%）。"""
    _, h, _ = design.nasa_thermo("H2O", 3500.0)
    assert h / 1000.0 == pytest.approx(-85.4, rel=0.03), (
        f"H2O h(3500) = {h / 1000.0:.1f} kJ/mol，偏离 -85.4 超过 3%")


@pytest.mark.parametrize("species", design.C_SPECIES)
def test_low_high_temperature_range_continuity_at_1000K(species):
    """低温段(→1000 K)与高温段(1000 K→)的 cp 在交界处应连续（相对差 <2%）。"""
    cp_low = design.nasa_thermo(species, 999.0)[0]
    cp_high = design.nasa_thermo(species, 1001.0)[0]
    rel = abs(cp_high - cp_low) / max(abs(cp_low), abs(cp_high))
    assert rel < 0.02, (
        f"{species} 在 1000 K 附近 cp 跳变 {rel:.2%}："
        f"低段 {cp_low:.2f} vs 高段 {cp_high:.2f} J/(mol·K)")


@pytest.mark.parametrize("species", ["CO2", "H2O"])
@pytest.mark.parametrize("temperature", [1500.0, 3000.0])
def test_enthalpy_derivative_matches_cp(species, temperature):
    """热力学自洽性：dH/dT 应等于 cp（中心差分，误差 <1%）。"""
    step = 25.0
    h_lo = design.nasa_thermo(species, temperature - step)[1]
    h_hi = design.nasa_thermo(species, temperature + step)[1]
    cp = design.nasa_thermo(species, temperature)[0]
    dhdT = (h_hi - h_lo) / (2.0 * step)
    assert dhdT == pytest.approx(cp, rel=0.01), (
        f"{species}@{temperature:.0f}K: dH/dT={dhdT:.2f} vs cp={cp:.2f}")


# --------------------------------------------------------------------------- #
# 2. 基准化学平衡（甲烷/液氧）
# --------------------------------------------------------------------------- #

def test_chem_equilibrium_methane_lox_properties():
    """甲烷/液氧 @ 6 MPa, MR=3.4 的平衡参数应落在物理合理范围。"""
    Tc, k, R, _warn = design.chem_equilibrium(3.4, 6e6, "甲烷", "液氧")
    assert np.isfinite([Tc, k, R]).all()
    assert 3200.0 <= Tc <= 3900.0, f"Tc = {Tc:.0f} K 超出 3200–3900 K"
    assert 1.10 <= k <= 1.25, f"k = {k:.4f} 超出 1.10–1.25"
    assert 330.0 <= R <= 420.0, f"R = {R:.1f} J/(kg·K) 超出 330–420"


def test_chem_equilibrium_methane_lox_does_not_fall_back():
    """基准工况必须由真实平衡求解器给出，不能回退到简化经验模型。"""
    _Tc, _k, _R, warn = design.chem_equilibrium(3.4, 6e6, "甲烷", "液氧")
    assert warn == "", f"基准工况回退/告警，warning = {warn!r}"


def test_chem_equilibrium_is_deterministic():
    """同一输入重复调用应返回完全一致的结果（LRU 缓存不应改变结果）。"""
    a = design.chem_equilibrium(3.4, 6e6, "甲烷", "液氧")
    b = design.chem_equilibrium(3.4, 6e6, "甲烷", "液氧")
    assert a == b


# --------------------------------------------------------------------------- #
# 3. 其他推进剂组合
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("fuel,oxidizer", [
    ("液氢", "液氧"),
    ("煤油", "液氧"),
    ("甲烷", "过氧化氢"),
])
def test_chem_equilibrium_other_propellants(fuel, oxidizer):
    """其他推进剂组合应返回有限且有物理意义的平衡值。"""
    Tc, k, R, warn = design.chem_equilibrium(3.4, 6e6, fuel, oxidizer)
    assert np.isfinite([Tc, k, R]).all(), f"{fuel}/{oxidizer} 返回非有限值: {Tc}, {k}, {R}"
    assert isinstance(warn, str)
    assert 1800.0 <= Tc <= 4500.0, f"{fuel}/{oxidizer} Tc = {Tc:.0f} K 超出 1800–4500 K"
    # 碳氢/氢氧推进剂：R 与 k 的物理量级
    assert 250.0 <= R <= 1200.0, f"{fuel}/{oxidizer} R = {R:.1f} J/(kg·K) 量级不合理"
    assert 1.00 <= k <= 1.50, f"{fuel}/{oxidizer} k = {k:.4f} 量级不合理"


@pytest.mark.parametrize("fuel,oxidizer", [
    ("液氢", "液氧"),
    ("煤油", "液氧"),
    ("甲烷", "过氧化氢"),
])
def test_chem_equilibrium_other_propellants_are_not_hardcoded(fuel, oxidizer):
    """不同推进剂的结果不应完全相同（排除写死经验值的实现）。"""
    base = design.chem_equilibrium(3.4, 6e6, "甲烷", "液氧")
    other = design.chem_equilibrium(3.4, 6e6, fuel, oxidizer)
    if (fuel, oxidizer) == ("甲烷", "液氧"):
        pytest.skip("与基准工况相同")
    assert other[:3] != base[:3], f"{fuel}/{oxidizer} 与甲烷/液氧结果完全相同，疑似写死"


def test_chem_equilibrium_mixture_ratio_trend():
    """甲烷/液氧的绝热燃烧温度应在最佳混合比(≈3.6)附近达到峰值。

    化学当量比 MR≈3.99，但高温解离使峰值略偏向富燃（约 3.6）。
    """
    Tc_optimum = design.chem_equilibrium(3.6, 6e6, "甲烷", "液氧")[0]
    Tc_fuel_rich = design.chem_equilibrium(3.0, 6e6, "甲烷", "液氧")[0]
    Tc_oxygen_rich = design.chem_equilibrium(4.5, 6e6, "甲烷", "液氧")[0]
    assert Tc_optimum > Tc_fuel_rich, (
        f"MR=3.6 Tc={Tc_optimum:.0f} K 应高于过富燃 MR=3.0 的 {Tc_fuel_rich:.0f} K")
    assert Tc_optimum > Tc_oxygen_rich, (
        f"MR=3.6 Tc={Tc_optimum:.0f} K 应高于富氧 MR=4.5 的 {Tc_oxygen_rich:.0f} K")


def test_gamma_and_c_star_physical_range():
    """由平衡结果导出的 Gamma 函数与特征速度应处在合理量级。"""
    Tc, k, R, _ = design.chem_equilibrium(3.4, 6e6, "甲烷", "液氧")
    gamma = design.gamma_func(k)
    c_star = math.sqrt(R * Tc) / gamma
    assert 0.6 <= gamma <= 0.75, f"Gamma(k={k:.3f}) = {gamma:.4f} 超出 0.6–0.75"
    assert 1600.0 <= c_star <= 2000.0, f"c* = {c_star:.1f} m/s 超出 1600–2000"

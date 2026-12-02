# -*- coding: utf-8 -*-
"""边界条件与健壮性测试（对应任务 14）。"""

import numpy as np
import pytest

import design


# --------------------------------------------------------------------------- #
# 非法输入
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("pc,thrust,mr", [
    (0.0, 100e3, 3.4),      # 室压为 0
    (-6e6, 100e3, 3.4),     # 室压为负
    (6e6, -1.0, 3.4),       # 推力为负
    (6e6, 0.0, 3.4),        # 推力为 0
    (6e6, 100e3, 0.0),      # 混合比为 0
    (6e6, 100e3, -2.0),     # 混合比为负
])
def test_design_chamber_rejects_invalid_inputs(pc, thrust, mr):
    """design_chamber 对非正输入必须抛 ValueError（而不是除零/NaN）。"""
    with pytest.raises(ValueError):
        design.design_chamber(pc, thrust, mr)


@pytest.mark.parametrize("mr,pc", [
    (0.0, 6e6),
    (-1.0, 6e6),
    (3.4, 0.0),
    (3.4, -6e6),
])
def test_chem_equilibrium_rejects_invalid_inputs(mr, pc):
    """chem_equilibrium 对非正输入必须抛 ValueError。"""
    with pytest.raises(ValueError):
        design.chem_equilibrium(mr, pc, "甲烷", "液氧")


@pytest.mark.parametrize("mr,pc", [
    (float("nan"), 6e6),
    (3.4, float("inf")),
])
def test_chem_equilibrium_rejects_non_finite_inputs(mr, pc):
    """非有限输入也必须被拒绝。"""
    with pytest.raises(ValueError):
        design.chem_equilibrium(mr, pc, "甲烷", "液氧")


# --------------------------------------------------------------------------- #
# 未知材料回退
# --------------------------------------------------------------------------- #

def test_unknown_material_falls_back_without_exception():
    """未知材料名不应抛异常，应回退到默认材料并返回可用字典。"""
    material = design.get_material("不存在的材料")
    assert isinstance(material, dict)
    assert callable(material["thermal_cond"])
    assert callable(material["yield_strength"])
    assert material["density"] > 0.0
    assert material["thermal_cond"](500.0) > 0.0
    assert material["yield_strength"](500.0) > 0.0
    assert material["min_wall"] > 0.0
    assert material["max_temp"] > 0.0


def test_known_material_properties_physical():
    """寄存器里的三种材料关键物性应处在合理区间。"""
    inconel = design.get_material("Inconel718_HT")
    assert 7500.0 <= inconel["density"] <= 9000.0
    assert 150e9 <= inconel["youngs_modulus"] <= 250e9
    # 屈服强度随温度升高而下降
    assert inconel["yield_strength"](300.0) > inconel["yield_strength"](750.0)
    # 热导率随温度升高而上升（Inconel 718）
    assert inconel["thermal_cond"](700.0) > inconel["thermal_cond"](300.0)


# --------------------------------------------------------------------------- #
# 依赖检查
# --------------------------------------------------------------------------- #

def test_check_dependencies():
    """numpy/scipy/trimesh/manifold 均可用，且布尔运算自检通过。"""
    assert design.check_dependencies(verbose=False) is True


def test_standard_atmosphere_physical():
    """ISA 标准大气：海平面 101325 Pa，10 km 约 26.4 kPa，20 km 约 5.5 kPa。"""
    assert design.standard_atmosphere(0.0) == pytest.approx(101325.0, rel=1e-6)
    assert design.standard_atmosphere(10000.0) == pytest.approx(26436.0, rel=0.02)
    assert design.standard_atmosphere(20000.0) == pytest.approx(5475.0, rel=0.02)
    altitudes = np.linspace(0.0, 50000.0, 50)
    pressures = design.standard_atmosphere(altitudes)
    assert np.all(np.diff(pressures) < 0.0), "标准大气压随高度非单调下降"

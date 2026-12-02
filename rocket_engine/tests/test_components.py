# -*- coding: utf-8 -*-
"""整机部件构成链路测试：输入总体参数 → 部件清单 / 质量与流量闭环。"""
import math

import components
import design


def _build(pc=6e6, thrust=100e3, mr=3.4, fuel="甲烷", oxidizer="液氧",
           material="Inconel718_HT", cycle="自动", burn_time=120.0):
    chamber = design.design_chamber(pc, thrust, mr, fuel_type=fuel,
                                    oxidizer_type=oxidizer)
    cooling = design.design_cooling(chamber, material)
    t_wall = design.thickness_design(chamber, material)
    result = components.design_components(
        chamber, cooling, t_wall, material=material, fuel=fuel,
        oxidizer=oxidizer, coolant=fuel, cycle=cycle, burn_time=burn_time)
    return chamber, cooling, t_wall, result


def test_component_chain_complete():
    """核心诉求：输出必须覆盖整台发动机的主要部件。"""
    _ch, _cool, _tw, result = _build()
    ids = {item["id"] for item in result["components"]}
    required = {
        "thrust_chamber", "nozzle_extension", "injector", "cooling_jacket",
        "lox_pump", "fuel_pump", "turbine", "main_ox_valve", "main_fuel_valve",
        "feed_lines", "thrust_frame", "ignition", "sensors", "lox_tank", "fuel_tank",
    }
    missing = required - ids
    assert not missing, f"缺少部件: {missing}"
    assert any(key in ids for key in ("gas_generator", "preburner")), "缺少小燃烧室"
    assert result["summary"]["component_count"] >= 20


def test_every_component_has_traceable_data():
    _ch, _cool, _tw, result = _build()
    for item in result["components"]:
        assert item["name"], item
        assert item["category"], item
        assert int(item["qty"]) >= 1, item
        assert item["material"], item
        assert float(item["mass_kg"]) >= 0.0, item
        assert item["dims"], f"{item['id']} 缺少关键尺寸"
        assert item["basis"], f"{item['id']} 缺少设计依据（为什么是这个尺寸）"
        for dim in item["dims"]:
            assert dim["label"] and dim["value"]
        for line in item["basis"]:
            assert isinstance(line, str) and line


def test_mass_and_flow_closure():
    chamber, cooling, _tw, result = _build()
    summary = result["summary"]
    masses = [item["mass_kg"] for item in result["components"]
              if item["mass_class"] == "dry"]
    total = sum(masses)
    expected = summary["engine_dry_mass_kg"] + summary["feed_system_dry_mass_kg"]
    assert math.isclose(total, expected, rel_tol=1e-6, abs_tol=0.02)

    # 汇总值保留 3 位小数，两股流量独立取整后求和允许半个末位误差。
    assert math.isclose(summary["m_dot_ox_kg_s"] + summary["m_dot_fuel_kg_s"],
                        summary["m_dot_total_kg_s"], rel_tol=1e-6, abs_tol=0.002)
    mr = summary["m_dot_ox_kg_s"] / summary["m_dot_fuel_kg_s"]
    assert math.isclose(mr, chamber["mr"], rel_tol=0.002)

    flows = result["flows"]
    assert math.isclose(flows["ox"] + flows["fuel"], flows["total"], rel_tol=1e-9)
    assert math.isclose(flows["total"], chamber["m_dot"], rel_tol=1e-6)


def test_pressure_and_energy_closure():
    chamber, cooling, _tw, result = _build()
    budget = result["pressure_budget"]
    pc = chamber["Pc"] / 1e6
    assert budget["chamber_MPa"] == round(pc, 3)
    assert budget["injector_dp_MPa"] > 0.0
    assert budget["pump_discharge_ox_MPa"] > budget["chamber_MPa"]
    assert budget["pump_discharge_fuel_MPa"] > budget["pump_discharge_ox_MPa"]
    assert budget["cooling_dp_MPa"] > 0.0

    summary = result["summary"]
    # 泵功率 = Σ(ṁΔp/ρη)/机械效率，量纲 kW
    assert 50.0 < summary["pump_power_kW"] < 5000.0
    assert 6000.0 <= summary["turbopump_rpm"] <= 45000.0
    assert summary["engine_twr"] > 1.0
    statuses = {item["name"]: item["status"] for item in result["checks"]}
    assert statuses["质量闭环"] == "pass"
    assert statuses["流量闭环"] == "pass"
    assert statuses["混合比闭环"] == "pass"
    assert statuses["泵压头闭环"] == "pass"


def test_cycle_selection_rules():
    assert components.select_cycle("甲烷", "液氧", 6e6)["key"] == "gas_generator"
    assert components.select_cycle("甲烷", "液氧", 9e6)["key"] == "staged_combustion"
    assert components.select_cycle("液氢", "液氧", 5e6)["key"] == "expander"
    forced = components.select_cycle("甲烷", "液氧", 6e6, "分级燃烧")
    assert forced["key"] == "staged_combustion"
    assert forced["reason"] == "由用户指定循环方式"


def test_cycle_variants_produce_distinct_hardware():
    _ch1, _c1, _t1, gg = _build(cycle="燃气发生器")
    _ch2, _c2, _t2, staged = _build(pc=9e6, cycle="分级燃烧")
    _ch3, _c3, _t3, exp = _build(mr=5.5, fuel="液氢", cycle="膨胀循环")

    gg_ids = {item["id"] for item in gg["components"]}
    staged_ids = {item["id"] for item in staged["components"]}
    exp_ids = {item["id"] for item in exp["components"]}
    assert "gas_generator" in gg_ids
    assert "preburner" in staged_ids
    assert "gas_generator" not in staged_ids
    assert "gg_valves" not in exp_ids
    for result in (gg, staged, exp):
        assert result["summary"]["engine_dry_mass_kg"] > 0.0
        assert result["checks"]


def test_tank_sizing_tracks_burn_time():
    _ch, _cool, _tw, short = _build(burn_time=60.0)
    _ch2, _cool2, _tw2, long = _build(burn_time=240.0)
    assert long["summary"]["propellant_load_kg"] > short["summary"]["propellant_load_kg"]
    ratio = long["summary"]["propellant_load_kg"] / short["summary"]["propellant_load_kg"]
    assert math.isclose(ratio, 4.0, rel_tol=1e-3)
    ox_tank = next(item for item in long["components"] if item["id"] == "lox_tank")
    assert ox_tank["mass_kg"] > 0.0
    assert long["summary"]["stage_dry_mass_kg"] > short["summary"]["stage_dry_mass_kg"]


def test_determinism():
    _ch, _cool, _tw, first = _build()
    _ch2, _cool2, _tw2, second = _build()
    assert first["summary"] == second["summary"]
    assert [item["id"] for item in first["components"]] == \
           [item["id"] for item in second["components"]]


def test_missing_cooling_is_tolerated():
    chamber = design.design_chamber(6e6, 100e3, 3.4)
    result = components.design_components(chamber, None, None, material="Inconel718_HT")
    assert result["summary"]["component_count"] >= 20
    assert result["summary"]["engine_dry_mass_kg"] > 0.0

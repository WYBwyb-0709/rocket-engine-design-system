# -*- coding: utf-8 -*-
"""审查修复项回归测试（review/review_design.md）。

覆盖修复点：
  * H-1  双层壁厚载荷分担（σ_i·t_i + σ_o·t_o = Pc·Rc·SF）
  * H-2  冷却回路连通（管孔 → 端部汇集槽 → 螺旋通道）
  * M-4  贴平台的底面不算悬垂
  * M-6  冷却设计确定性（推荐流速带、N_init 仅作上限）
  * M-7  法兰密封槽与螺栓孔带不重叠
  * M-9  性能曲线推力与设计推力一致（含喷管效率）
  * M-11 L* 双键（目标/实际）与实际值一致性
  * M-12 支撑并集碎片剔除 / 独立实体告警
  * M-13 CHF 裕度量级与自洽性
  * L-1  ISA 分层大气、L-2 打印性删除整机外形尺寸检查
  * L-3  k 越界钳位、L-4 低室压过膨胀告警、L-5 回退温度上限
  * L-6  支撑参数按模型尺寸缩放
"""

import math
import warnings

import numpy as np
import pytest
import trimesh

import design


# --------------------------------------------------------------------------- #
# H-1 多材料壁厚：等力分担，Σσ·t = Pc·Rc·SF
# --------------------------------------------------------------------------- #

def test_multi_material_load_sharing(chamber):
    """两层承载力之和应等于需求载荷（相对误差 <1%），且 total = Σt。"""
    SF = 6.0
    result = design.multi_material_design(
        chamber, "铜合金_GRCop84", "Inconel718_HT", SF=SF)
    required = chamber["Pc"] * chamber["Dc"] / 2.0 * SF
    capacity = (result["sigma_inner"] * result["inner"]
                + result["sigma_outer"] * result["outer"])
    assert capacity == pytest.approx(required, rel=0.01), (
        f"两层承载力 {capacity / 1e6:.3f} MN/m ≠ 需求 {required / 1e6:.3f} MN/m")
    assert result["total"] == pytest.approx(
        result["inner"] + result["outer"], rel=1e-9), (
        "total 与两层之和不一致（存在未分配的幽灵厚度）")
    assert result["total"] >= design.HARD_MIN_WALL - 1e-12


# --------------------------------------------------------------------------- #
# H-2 冷却回路连通：管孔 → 端部汇集槽 → 螺旋通道
# --------------------------------------------------------------------------- #

_PROBE_R = 0.00035
_PROBE_H = 0.0004


def _material_volume(mesh, point):
    """用微型圆柱探针测量 point 处的材料体积 [m³]（0 = 空腔）。"""
    probe = design.cylinder(radius=_PROBE_R, height=_PROBE_H)
    probe.apply_translation(point)
    inter = trimesh.boolean.intersection([mesh, probe], engine="manifold")
    if inter is None or len(inter.vertices) == 0:
        return 0.0
    return float(inter.volume)


def test_cooling_loop_connectivity(engine):
    """H-2：整机单一水密实体；每个管口钻孔贯通、内壁蒙皮保留；
    端部汇集槽与螺旋通道在交叠窗口内真正相交。"""
    mesh = engine["mesh"]
    assert mesh.is_watertight
    assert mesh.body_count == 1, f"整机应为单一实体，实际 {mesh.body_count} 个"

    ports = mesh.metadata["pipe_bore_ports"]
    feeders = [np.asarray(p, dtype=float)
               for p in mesh.metadata["coolant_feeders"]]
    meta = mesh.metadata["cooling_channel"]
    h_c, w_c, coils = float(meta["h"]), float(meta["w"]), float(meta["coils"])
    L_total = float(engine["params"]["chamber"]["L_total"])

    assert len(ports) >= 2, "进/出口管孔元数据缺失"
    assert len(feeders) >= 2, "端部汇集槽元数据缺失"

    for port in ports:
        z_p = float(port["z"])
        x_tip, x_out = float(port["x_tip"]), float(port["x_out"])
        span = x_out - x_tip
        assert span > 0.0, "管孔长度非正"
        assert x_tip > float(port["r_inner"]), "钻孔穿透燃气侧内壁"
        # 钻孔贯通：轴线取样应为空腔
        for frac in (0.15, 0.5, 0.85):
            pt = (x_tip + frac * span, 0.0, z_p)
            assert _material_volume(mesh, pt) <= 1e-18, (
                f"z={z_p * 1e3:.1f}mm 管孔在 {frac:.2f} 处未贯通")
        # 内壁蒙皮：燃气侧壁必须保留
        skin_pt = (float(port["r_inner"]) + 0.4 * float(port["min_skin"]),
                   0.0, z_p)
        assert _material_volume(mesh, skin_pt) > 1e-15, (
            f"z={z_p * 1e3:.1f}mm 处内壁蒙皮被切穿")
        # 端部汇集槽：钻头尖端以内（沿半径）应为空腔
        feeder_pt = (x_tip - 0.25 * h_c, 0.0, z_p)
        assert _material_volume(mesh, feeder_pt) <= 1e-18, (
            f"z={z_p * 1e3:.1f}mm 处端部汇集槽缺失或未与管孔相接")

    # 汇集槽 ∩ 螺旋通道：在端部交叠窗口取“距两槽中线各 0.25w”的点，应为空腔
    for path, at_head in ((feeders[0], True), (feeders[-1], False)):
        z_face = float(path[0, 2] if at_head else path[-1, 2])
        z_ref = z_face + (0.0005 if at_head else -0.0005)
        rc0 = float(np.interp(z_ref, path[:, 2], path[:, 0]))
        arc_rate = rc0 * 2.0 * math.pi * coils / max(L_total, 1e-12)
        z_off = 0.5 * w_c / max(arc_rate, 1e-12)
        span_z = abs(float(path[-1, 2]) - float(path[0, 2]))
        assert z_off < span_z + 1e-12, (
            "汇集槽交叠窗口计算异常（槽长不足）")
        z_pt = z_face + (z_off if at_head else -z_off)
        rc = float(np.interp(z_pt, path[:, 2], path[:, 0]))
        ang = 0.25 * w_c / max(rc, 1e-12)
        pt = (rc * math.cos(ang), rc * math.sin(ang), z_pt)
        assert _material_volume(mesh, pt) <= 1e-18, (
            f"汇集槽与螺旋通道在 z={z_pt * 1e3:.2f}mm 处未相交（冷却回路断开）")


# --------------------------------------------------------------------------- #
# M-4 / L-2 打印性：贴平台的底面不算悬垂；不再检查整机外形尺寸
# --------------------------------------------------------------------------- #

def test_printability_bottom_face_on_plate_is_not_overhang():
    """贴打印平台的底面不应计为悬垂；整机外形尺寸检查已删除（L-2）。"""
    box = trimesh.creation.box(extents=[0.04, 0.04, 0.04])
    box.apply_translation([0.0, 0.0, 0.02])
    warns = design.check_printability(box, print_settings={"layer_height": 0.0005})
    assert isinstance(warns, list)
    assert not any("悬垂" in w for w in warns), warns
    assert not any("最小外形尺寸" in w for w in warns), warns

    # 真悬垂（顶部外伸的法兰边）必须检出
    pillar = trimesh.creation.box(extents=[0.02, 0.02, 0.04])
    pillar.apply_translation([0.0, 0.0, 0.02])
    slab = trimesh.creation.box(extents=[0.06, 0.06, 0.005])
    slab.apply_translation([0.0, 0.0, 0.0425])
    t_shape = trimesh.util.concatenate([pillar, slab])
    warns_t = design.check_printability(t_shape, print_settings={"layer_height": 0.0005})
    assert any("悬垂" in w for w in warns_t), warns_t


# --------------------------------------------------------------------------- #
# M-6 冷却设计确定性
# --------------------------------------------------------------------------- #

def test_cooling_deterministic_same_input(chamber):
    """同输入结果完全一致；推荐带内流速不产生越界告警。"""
    kwargs = dict(coolant="甲烷", N_init=80, v_design=12.0)
    a = design.design_cooling(chamber, "Inconel718_HT", **kwargs)
    b = design.design_cooling(chamber, "Inconel718_HT", **kwargs)
    for key in ("N", "h", "w", "v_actual", "dp", "T_wall_est", "margin_CHF"):
        assert a[key] == pytest.approx(b[key], rel=1e-12, abs=0.0), (
            f"同输入两次调用 {key} 不一致：{a[key]} vs {b[key]}")
    assert not any("推荐带" in w for w in a["warnings"]), a["warnings"]


def test_cooling_velocity_clamped_to_recommended_band(chamber):
    """v_design 超出工业推荐带 8–15 m/s 时钳入并告警，结果仍合法。"""
    low = design.design_cooling(chamber, "Inconel718_HT",
                                coolant="甲烷", v_design=2.0)
    high = design.design_cooling(chamber, "Inconel718_HT",
                                 coolant="甲烷", v_design=50.0)
    assert any("推荐带" in w for w in low["warnings"]), low["warnings"]
    assert any("推荐带" in w for w in high["warnings"]), high["warnings"]
    for res in (low, high):
        assert np.isfinite(res["v_actual"]) and res["v_actual"] > 0.0
        assert res["dp"] > 0.0


def test_cooling_N_init_is_upper_bound(chamber):
    """N_init 只作为通道数上限；可行工况下 v_actual 等于目标流速，几何不成病态。"""
    small = design.design_cooling(
        chamber, "Inconel718_HT", coolant="甲烷",
        liner_material="铜合金_GRCop84", N_init=40, v_design=10.0)
    big = design.design_cooling(
        chamber, "Inconel718_HT", coolant="甲烷",
        liner_material="铜合金_GRCop84", N_init=400, v_design=10.0)
    assert small["N"] <= 40, small["N"]
    assert big["N"] > small["N"], "N_init 上限未生效"
    assert big["v_actual"] == pytest.approx(10.0, rel=0.01), (
        f"目标流速 10 m/s 下 v_actual={big['v_actual']:.2f} m/s")
    # 截面保持 2:1 附近的合理范围，防止回归为“N=1、宽 446 mm”类病态结果
    assert 0.1 <= big["h"] / big["w"] <= 0.6, (big["h"], big["w"])
    assert big["w"] < 0.02, big["w"]


# --------------------------------------------------------------------------- #
# M-2 / M-3 / M-5 / M-8 几何与导出
# --------------------------------------------------------------------------- #

def test_build_engine_channel_geometry_matches_cooling(engine):
    """M-2：几何通道尺寸与冷却模型一致（该工况未被壁厚钳制）。"""
    meta = engine["mesh"].metadata["cooling_channel"]
    cool = engine["params"]["cooling"]
    t_wall = float(engine["params"]["t_wall"]["total"])
    assert meta["h"] == pytest.approx(cool["h"], rel=1e-6)
    assert meta["w"] == pytest.approx(cool["w"], rel=1e-6)
    assert cool["h"] >= design.HARD_MIN_CHANNEL
    assert 2.0 * cool["h"] < t_wall, "通道带应能放入总壁厚"


def test_fix_orientation_preserves_internal_cavity():
    """M-3：含有内部封闭空腔的网格方向不被翻转、体积不虚高。"""
    outer = trimesh.creation.box(extents=[0.1, 0.1, 0.1])
    inner = trimesh.creation.box(extents=[0.04, 0.04, 0.04])
    inner.invert()  # 空腔壳层：法向指向空腔内部
    cavity = trimesh.util.concatenate([outer, inner])
    expected = 0.1 ** 3 - 0.04 ** 3
    assert float(cavity.volume) == pytest.approx(expected, rel=1e-6)
    design._fix_orientation_safely(cavity)
    assert float(cavity.volume) == pytest.approx(expected, rel=1e-6), (
        "内部空腔方向被 fix_normals 翻转，有符号体积失真")


def test_export_allowance_bounded_and_source_unchanged(tmp_path):
    """M-5：极端机加工余量受限（异常时回退原始网格），且不污染原网格。"""
    box = trimesh.creation.box(extents=[0.06, 0.06, 0.06])
    before = float(box.volume)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # 允许“余量补偿异常→回退”告警
        assert design.export_for_printing(
            box, str(tmp_path / "box.stl"), machining_allowance=1.0) is True
    assert float(box.volume) == pytest.approx(before, rel=1e-9)
    loaded = trimesh.load(str(tmp_path / "box.stl"))
    if isinstance(loaded, trimesh.Scene):
        loaded = trimesh.util.concatenate(tuple(loaded.geometry.values()))
    assert loaded.is_watertight
    assert loaded.volume < 10.0 * before, "余量异常放大（未受限）"


def test_section_points_area_exact_for_all_shapes():
    """M-8：矩形/梯形/圆形截面面积均严格等于目标面积。"""
    area = 4e-4
    for shape in ("矩形", "梯形", "圆形"):
        pts, h, w = design._section_points(area, shape)
        x, y = pts[:, 0], pts[:, 1]
        poly_area = 0.5 * abs(np.dot(x, np.roll(y, -1))
                              - np.dot(y, np.roll(x, -1)))
        assert poly_area == pytest.approx(area, rel=1e-9), (shape, poly_area)
        assert h > 0.0 and w > 0.0


# --------------------------------------------------------------------------- #
# M-7 法兰密封槽布局
# --------------------------------------------------------------------------- #

def test_flange_seal_layout_does_not_overlap_bolt_band():
    """密封槽环与螺栓孔带径向不重叠，且不超出法兰边缘/侵入管外径。"""
    for flange_r, pipe_r, hole_r in ((0.030, 0.006, 0.0025),
                                     (0.030, 0.006, 0.005),
                                     (0.048, 0.010, 0.004)):
        hole_circle, seal_in, seal_out = design._flange_seal_layout(
            flange_r, pipe_r, hole_r)
        assert hole_circle > pipe_r
        assert hole_circle < flange_r
        if seal_in is None:
            continue
        assert seal_out > seal_in
        assert seal_in >= pipe_r - 1e-12
        assert seal_out <= flange_r + 1e-12
        assert (seal_in >= hole_circle + hole_r - 1e-12 or
                seal_out <= hole_circle - hole_r + 1e-12), (
            f"密封槽 [{seal_in:.4f}, {seal_out:.4f}] 与螺栓孔带 "
            f"{hole_circle:.4f}±{hole_r:.4f} 重叠")

    # 径向空间极小时：不生成密封槽（而不是切穿密封面）
    _, seal_in, seal_out = design._flange_seal_layout(0.020, 0.012, 0.004)
    assert seal_in is None and seal_out is None


# --------------------------------------------------------------------------- #
# M-9 性能曲线推力
# --------------------------------------------------------------------------- #

def test_performance_curves_thrust_matches_design(chamber):
    """海平面曲线推力应等于设计推力（含喷管效率），相对误差 <1e-3。"""
    curves = design.performance_curves(chamber)
    assert len(curves) >= 2
    assert curves[0]["altitude"] == pytest.approx(0.0)
    assert curves[0]["thrust"] == pytest.approx(chamber["F"], rel=1e-3), (
        f"曲线推力 {curves[0]['thrust']:.1f} N ≠ 设计推力 {chamber['F']:.1f} N")
    # 真空推力应高于海平面推力
    assert curves[-1]["thrust"] > curves[0]["thrust"]


# --------------------------------------------------------------------------- #
# M-11 L* 双键与实际值
# --------------------------------------------------------------------------- #

def test_l_star_keys_consistency(chamber):
    """L_star 为实际值（V_c/At），另存目标/实际键。"""
    for key in ("L_star", "L_star_target", "L_star_actual"):
        assert key in chamber, f"缺少键 {key}"
    assert chamber["L_star"] == pytest.approx(chamber["L_star_actual"], rel=1e-9)
    assert chamber["L_star_actual"] == pytest.approx(
        chamber["V_c"] / chamber["At"], rel=1e-6)
    assert chamber["L_star_target"] > 0.0


def test_l_star_warns_when_cylinder_floor_dominates():
    """大推力/低室压时实际 L* 远超目标（1.2·Dc 下限主导），应给出告警。"""
    with pytest.warns(UserWarning, match="L\\*"):
        big = design.design_chamber(6e6, 1.0e6, 3.4)
    assert big["L_star_actual"] > 1.25 * big["L_star_target"]


# --------------------------------------------------------------------------- #
# M-12 支撑并集处理
# --------------------------------------------------------------------------- #

def test_merge_supports_drops_debris_keeps_bodies():
    """布尔残渣级碎片被剔除；独立大分量保留并告警。"""
    main = trimesh.creation.box(extents=[0.1, 0.1, 0.1])
    main.apply_translation([0.0, 0.0, 0.05])
    support = trimesh.creation.cylinder(radius=0.004, height=0.06)
    support.apply_translation([0.05, 0.0, 0.03])
    debris = trimesh.creation.box(extents=[0.0005, 0.0005, 0.0005])
    debris.apply_translation([0.0, 0.0, 0.3])
    merged = trimesh.util.concatenate([main, support, debris])

    messages = []
    kept = design._merge_supports(merged, messages.append)
    parts = kept.split(only_watertight=False)
    assert len(parts) == 2, f"应保留 2 个分量（主体+支撑），实际 {len(parts)}"
    assert any("碎片" in m for m in messages), messages
    assert any("独立实体" in m for m in messages), messages


# --------------------------------------------------------------------------- #
# M-13 CHF 裕度
# --------------------------------------------------------------------------- #

def test_chf_margin_sane_and_consistent():
    """沸腾工况：CHF 为合理量级，margin = 1 − q/CHF 自洽，且不缺荒谬负值。"""
    chamber = design.design_chamber(1.0e6, 100.0e3, 3.4)
    cooling = design.design_cooling(chamber, "Inconel718_HT", coolant="甲烷")
    if not cooling["boiling"]:
        pytest.skip("该工况未触发沸腾模型")
    assert cooling["CHF"] >= 5.0e4
    assert cooling["margin_CHF"] == pytest.approx(
        1.0 - cooling["q_wall"] / cooling["CHF"], rel=1e-9)
    assert cooling["margin_CHF"] > -5.0, (
        f"CHF 裕度 {cooling['margin_CHF'] * 100:.0f}% 为荒谬负值")
    if cooling["margin_CHF"] < 0.0:
        assert any("临界热流" in w for w in cooling["warnings"]), cooling["warnings"]


# --------------------------------------------------------------------------- #
# L-1 / L-3 / L-4 / L-5 / L-6
# --------------------------------------------------------------------------- #

def test_standard_atmosphere_isa_layers():
    """ISA 分层参考值：0 / 11 / 20 / 32 km。"""
    p = design.standard_atmosphere(np.array([0.0, 11000.0, 20000.0, 32000.0]))
    assert p[0] == pytest.approx(101325.0, rel=1e-6)
    assert p[1] == pytest.approx(22632.1, rel=0.01)
    assert p[2] == pytest.approx(5474.9, rel=0.02)
    assert p[3] == pytest.approx(868.0, rel=0.03)


def test_sanitize_k_clamps_out_of_range():
    """k 越界/非法时钳位并告警；gamma_func 不再崩溃。"""
    with pytest.warns(UserWarning):
        assert design._sanitize_k(0.9) == pytest.approx(1.001)
    with pytest.warns(UserWarning):
        assert design._sanitize_k(1.8) == pytest.approx(1.6)
    with pytest.warns(UserWarning):
        assert design._sanitize_k(float("nan")) == pytest.approx(1.2)
    assert design._sanitize_k(1.2) == pytest.approx(1.2)
    assert np.isfinite(design.gamma_func(0.9))
    assert np.isfinite(design.gamma_func(1.0005))


def test_low_pressure_overexpansion_warning():
    """室压/环境压 < 2 时给出严重过膨胀告警（L-4）。"""
    with pytest.warns(UserWarning, match="过膨胀"):
        design.design_chamber(0.20e6, 100.0e3, 3.4)


def test_simplified_thermo_fallback_capped():
    """极端富燃回退温度不超过 3800 K（L-5）。"""
    T, k, R, warn = design._simplified_thermo("甲烷", "液氧", 0.2, 6e6)
    assert 2200.0 <= T <= 3800.0, T
    assert "简化热力学" in warn
    assert k > 1.0 and R > 0.0


def test_support_structure_scales_with_model():
    """支撑参数缺省时按模型尺寸缩放，能正常生成支撑（L-6）。"""
    pillar = trimesh.creation.box(extents=[0.02, 0.02, 0.04])
    pillar.apply_translation([0.0, 0.0, 0.02])
    slab = trimesh.creation.box(extents=[0.06, 0.06, 0.005])
    slab.apply_translation([0.0, 0.0, 0.0425])
    t_shape = trimesh.util.concatenate([pillar, slab])
    supports = design.generate_support_structure(t_shape)
    assert supports is not None and len(supports.vertices) > 0
    # 显式参数仍按给定值生效
    explicit = design.generate_support_structure(
        t_shape, support_radius=0.002, support_spacing=0.008, max_supports=150)
    assert explicit is not None

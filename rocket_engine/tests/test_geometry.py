# -*- coding: utf-8 -*-
"""几何生成测试：旋转体、扫掠、螺旋通道、布尔运算（对应任务 8）。"""

import math

import numpy as np
import pytest
import trimesh

import design


# --------------------------------------------------------------------------- #
# _revolve_mesh
# --------------------------------------------------------------------------- #

def test_revolve_constant_radius_gives_cylinder():
    """半径 0.1 m、高 1 m 的型线旋转后应为圆柱，体积 = πr²h（±1%）。

    任务书写作“r=0.05→0.1、z=0→1、体积≈π*0.01*1”，其中 π*0.01*1 对应
    半径 0.1 m 的等半径圆柱；这里用等半径型线精确对上该期望值。
    """
    profile = np.array([[0.1, 0.0], [0.1, 1.0]])
    mesh = design._revolve_mesh(profile, sections=60)
    expected = math.pi * 0.1 ** 2 * 1.0
    assert mesh.is_watertight, "旋转体网格不水密"
    assert mesh.volume == pytest.approx(expected, rel=0.01), (
        f"圆柱体积 {mesh.volume:.6f} m³，期望 {expected:.6f} m³")
    assert mesh.volume > 0.0


def test_revolve_tapered_profile_volume():
    """半径由 0.05 m 线性增至 0.1 m 的型线旋转后为圆台。

    正确体积应为 V = πh(R² + Rr + r²)/3（g=0.01833 m³），而不是 π*0.01*1。
    """
    profile = np.array([[0.05, 0.0], [0.1, 1.0]])
    mesh = design._revolve_mesh(profile, sections=60)
    expected = math.pi / 3.0 * 1.0 * (0.1 ** 2 + 0.1 * 0.05 + 0.05 ** 2)
    assert mesh.is_watertight
    assert mesh.volume == pytest.approx(expected, rel=0.01), (
        f"圆台体积 {mesh.volume:.6f} m³，解析值 {expected:.6f} m³")


def test_revolve_mesh_orientation_and_bounds():
    """旋转体应位于 z∈[0,1]、半径不超过型线最大半径。"""
    profile = np.array([[0.05, 0.0], [0.1, 1.0]])
    mesh = design._revolve_mesh(profile, sections=48)
    vertices = np.asarray(mesh.vertices)
    assert vertices[:, 2].min() == pytest.approx(0.0, abs=1e-9)
    assert vertices[:, 2].max() == pytest.approx(1.0, abs=1e-9)
    radius = np.hypot(vertices[:, 0], vertices[:, 1])
    assert radius.max() == pytest.approx(0.1, abs=1e-6)


# --------------------------------------------------------------------------- #
# _sweep_mesh
# --------------------------------------------------------------------------- #

def test_sweep_mesh_straight_pipe_volume():
    """直管扫掠体积 = 截面面积 × 路径长度（误差 <1e-6），且水密。"""
    length = 0.5
    path = np.column_stack([
        np.zeros(11), np.zeros(11), np.linspace(0.0, length, 11),
    ])
    section, h, w = design._section_points(4e-4, "矩形")
    section_area = h * w
    assert section_area == pytest.approx(4e-4, rel=1e-9), "矩形截面面积应为设定值"

    mesh = design._sweep_mesh(path, section)
    assert mesh is not None, "扫掠返回 None"
    assert mesh.is_watertight, "直管网格不水密"
    expected = section_area * length
    assert mesh.volume == pytest.approx(expected, rel=1e-6), (
        f"直管体积 {mesh.volume:.9f} m³，期望 {expected:.9f} m³")


def test_sweep_mesh_rejects_invalid_input():
    """非法路径 / 截面应返回 None 而不是崩溃。"""
    assert design._sweep_mesh(np.zeros((1, 3)), np.array([[0, 0], [1, 0], [1, 1]])) is None
    path = np.column_stack([np.zeros(5), np.zeros(5), np.linspace(0, 0.1, 5)])
    assert design._sweep_mesh(path, np.array([[0.0, 0.0], [0.1, 0.0]])) is None


# --------------------------------------------------------------------------- #
# create_helical_channel
# --------------------------------------------------------------------------- #

def test_helical_channel_is_closed_solid():
    """螺旋冷却通道刀具应为体积 >0 的水密实体，且体积与(周长)量级一致。"""
    avg_radius, area_per, turns, height = 0.105, 1.2e-5, 2.0, 0.4
    mesh = design.create_helical_channel(
        avg_radius, area_per, pitch=0.1, turns=turns, height=height, segments=20)
    assert mesh is not None
    assert len(mesh.vertices) > 0
    assert mesh.is_watertight, "螺旋通道网格不水密"
    assert mesh.volume > 0.0

    path_length = math.hypot(height, 2.0 * math.pi * avg_radius * turns)
    expected = area_per * path_length
    # 离散折线略短于真实螺旋，允许 50% 的离散化误差带
    assert 0.5 * expected <= mesh.volume <= 1.5 * expected, (
        f"螺旋通道体积 {mesh.volume:.3e} m³ 与截面积×路径长 {expected:.3e} m³ 量级不符")


def test_helical_channel_invalid_parameters_return_empty_mesh():
    """非法参数应返回空网格而不是抛异常（GUI 内调用）。"""
    empty = design.create_helical_channel(0.1, 1e-5, 0.1, turns=0.0, height=0.4)
    assert empty is not None
    assert len(empty.vertices) == 0


# --------------------------------------------------------------------------- #
# 布尔运算
# --------------------------------------------------------------------------- #

def test_trimesh_boolean_difference_small_hole():
    """trimesh 布尔差集可用：小圆柱在圆柱上挖孔，体积符合解析值（±2%）。"""
    outer = trimesh.creation.cylinder(radius=0.1, height=0.2, sections=64)
    inner = trimesh.creation.cylinder(radius=0.03, height=0.4, sections=64)
    result = trimesh.boolean.difference([outer, inner])
    assert result is not None, "trimesh 布尔差集返回 None"
    assert len(result.vertices) > 0
    assert result.is_watertight, "布尔差集结果不水密"

    expected = math.pi * (0.1 ** 2 - 0.03 ** 2) * 0.2
    assert result.volume == pytest.approx(expected, rel=0.02), (
        f"挖孔后体积 {result.volume:.6f} m³，解析值 {expected:.6f} m³")


def test_safe_boolean_difference_wrapper():
    """design.safe_boolean_difference 包装器结果与解析值一致且水密。"""
    outer = trimesh.creation.cylinder(radius=0.08, height=0.15)
    inner = trimesh.creation.cylinder(radius=0.02, height=0.3)
    result = design.safe_boolean_difference([outer, inner])
    assert result is not None and len(result.vertices) > 0
    expected = math.pi * (0.08 ** 2 - 0.02 ** 2) * 0.15
    assert result.volume == pytest.approx(expected, rel=0.02)

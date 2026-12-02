# -*- coding: utf-8 -*-
"""build_engine 冒烟测试与工程文件 / 导出测试（对应任务 9 / 10 / 11）。"""

import numpy as np
import pytest
import trimesh

import design


def _as_trimesh(loaded):
    """trimesh.load 对单几何体可能返回 Scene，统一转成 Trimesh。"""
    if isinstance(loaded, trimesh.Scene):
        return trimesh.util.concatenate(tuple(loaded.geometry.values()))
    return loaded


# --------------------------------------------------------------------------- #
# 9. build_engine 冒烟
# --------------------------------------------------------------------------- #

def test_build_engine_smoke(engine):
    """完整几何构建：网格非空、水密、体积合理，且在 120 s 内完成。"""
    mesh = engine["mesh"]
    injector = engine["injector"]

    assert engine["elapsed"] < 120.0, f"build_engine 耗时 {engine['elapsed']:.1f} s 超过 120 s"
    assert mesh is not None
    assert len(mesh.vertices) > 1000, f"燃烧室顶点数仅 {len(mesh.vertices)}（应 >1000）"
    assert len(mesh.faces) > 0
    assert mesh.is_watertight, "燃烧室网格不水密"
    assert mesh.volume > 0.0, "燃烧室网格体积应为正"

    # 网格包围盒应与设计尺寸同量级（总长约 0.64 m、最大直径约 0.33 m）
    extents = np.asarray(mesh.extents)
    assert 0.3 <= extents[2] <= 1.2, f"轴向尺寸 {extents[2]:.3f} m 与设计总长不符"
    assert 0.1 <= extents[0] <= 1.0, f"径向尺寸 {extents[0]:.3f} m 与设计直径不符"

    assert injector is not None, "喷注器网格为空"
    assert len(injector.vertices) > 100, f"喷注器顶点数仅 {len(injector.vertices)}（应 >100）"
    assert injector.volume > 0.0

    assert isinstance(engine["print_warnings"], list)


def test_build_engine_progress_callback(chamber, cooling, thickness):
    """build_engine 的进度回调应单调递增并以 100 收尾。"""
    progress = []

    def callback(pct, msg=""):
        progress.append(float(pct))

    design.build_engine(
        {"chamber": chamber, "cooling": cooling, "t_wall": thickness},
        progress_cb=callback,
        res=16,
        user_params={"segments_per_turn": 8, "pipe_length": 0.05},
        print_settings={"add_support": False},
    )
    assert progress, "进度回调未被调用"
    assert progress[-1] == pytest.approx(100.0), f"进度未收尾到 100: {progress[-5:]}"
    assert max(progress) == pytest.approx(100.0)
    # 至少经历 5 次中间进度更新（几何/冷却/喷注器/打印检查等阶段）
    assert len(progress) >= 5, f"进度回调仅被调用 {len(progress)} 次"


# --------------------------------------------------------------------------- #
# 10. save_project / load_project 往返
# --------------------------------------------------------------------------- #

def test_save_load_roundtrip(engine, tmp_path):
    """工程文件往返：numpy 类型可序列化、参数近似相等、网格拓扑一致。"""
    params = dict(engine["params"])
    params.update({
        "np_float": np.float64(1.25),
        "np_bool": np.bool_(True),
        "np_array": np.array([1.0, 2.0, 3.0]),
        "np_2d": np.arange(6.0).reshape(2, 3),
        "np_int": np.int64(42),
    })
    filepath = tmp_path / "engine.rde"

    assert design.save_project(
        params, engine["mesh"], str(filepath),
        injector_mesh=engine["injector"]) is True
    assert filepath.exists() and filepath.stat().st_size > 0, "工程文件未生成"

    loaded_params, loaded_mesh, loaded_injector = design.load_project(str(filepath))

    # numpy 类型被转换为 JSON 原生类型，且数值保持一致
    assert set(loaded_params) == set(params)
    assert isinstance(loaded_params["np_float"], float)
    assert loaded_params["np_float"] == pytest.approx(1.25)
    assert loaded_params["np_bool"] is True
    assert loaded_params["np_int"] == 42
    assert np.allclose(np.asarray(loaded_params["np_array"]), [1.0, 2.0, 3.0])
    assert np.allclose(np.asarray(loaded_params["np_2d"]), np.arange(6.0).reshape(2, 3))

    # chamber / cooling / t_wall 关键参数往返近似相等
    assert loaded_params["chamber"]["Isp"] == pytest.approx(
        engine["params"]["chamber"]["Isp"], rel=1e-12)
    assert loaded_params["chamber"]["Tc"] == pytest.approx(
        engine["params"]["chamber"]["Tc"], rel=1e-12)
    assert loaded_params["cooling"]["N"] == engine["params"]["cooling"]["N"]
    assert loaded_params["t_wall"]["cylindrical"] == pytest.approx(
        engine["params"]["t_wall"]["cylindrical"], rel=1e-12)

    # 网格：面数严格一致；STL 为无索引三角网格，顶点数允许 ≤0.5% 的合并误差
    original_mesh = engine["mesh"]
    assert len(loaded_mesh.faces) == len(original_mesh.faces)
    n_orig = len(original_mesh.vertices)
    n_loaded = len(loaded_mesh.vertices)
    assert abs(n_loaded - n_orig) <= max(4, int(0.005 * n_orig)), (
        f"往返后顶点数 {n_loaded} 与原始 {n_orig} 差异过大")
    assert loaded_mesh.volume == pytest.approx(original_mesh.volume, rel=1e-6)

    # 喷注器随工程文件一起保存/恢复
    assert loaded_injector is not None
    assert len(loaded_injector.vertices) > 0


def test_save_project_rejects_empty_mesh(tmp_path):
    """空网格保存应抛 ValueError。"""
    with pytest.raises(ValueError):
        design.save_project({"chamber": {}}, None, str(tmp_path / "x.rde"))


# --------------------------------------------------------------------------- #
# 11. 导出
# --------------------------------------------------------------------------- #

def test_export_for_printing_writes_stl_and_preserves_source(engine, tmp_path):
    """导出 STL 后可重新加载，且不修改调用方原始网格。"""
    mesh = engine["mesh"]
    vertices_before = np.array(mesh.vertices, copy=True)
    faces_before = np.array(mesh.faces, copy=True)

    filepath = tmp_path / "engine_print.stl"
    assert design.export_for_printing(mesh, str(filepath)) is True
    assert filepath.exists() and filepath.stat().st_size > 0, "STL 文件未生成"

    reloaded = _as_trimesh(trimesh.load(str(filepath)))
    assert reloaded is not None
    assert len(reloaded.vertices) > 0, "重新加载的 STL 顶点数为 0"
    assert len(reloaded.faces) > 0

    # 原始网格必须逐点、逐面保持不变（np.allclose 检查）
    assert np.allclose(vertices_before, mesh.vertices), "导出后原始网格顶点被修改"
    assert np.array_equal(faces_before, mesh.faces), "导出后原始网格面被修改"


def test_export_glb_writes_file(engine, tmp_path):
    """GLB 导出应生成非空文件。"""
    filepath = tmp_path / "engine.glb"
    assert design.export_glb(engine["mesh"], str(filepath)) is True
    assert filepath.exists() and filepath.stat().st_size > 0, "GLB 文件未生成"

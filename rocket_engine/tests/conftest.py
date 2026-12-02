# -*- coding: utf-8 -*-
"""pytest 共享 fixture 与全局卫生策略。

设计基准 fixture（会话级，重计算只做一次）
------------------------------------------
* ``chamber``        : 海平面基准设计点 100 kN / 6 MPa / MR 3.4（甲烷-液氧）
* ``vacuum_chamber`` : 同工况真空设计点（对比膨胀比 / 比冲 / 出口压力）
* ``cooling``        : 甲烷再生冷却设计（Inconel718_HT 结构材料，默认参数）
* ``thickness``      : 单材料薄壁圆筒壁厚（Inconel718_HT）
* ``engine``         : 完整几何构建结果（网格 / 喷注器 / 参数 / 打印告警 / 耗时）

Tk 回收卫生
-----------
测试反复创建/销毁 Tk 根窗口会留下带 ``__del__`` 的 tkinter 循环引用
（Variable、Widget、挂起的 after 回调等）。这些对象若拖到后续用例的分配
过程中才被 GC 发现，其终结器执行的 Tcl 调用会逐个等待事件循环轮询
（每个对象约 20ms），整套测试会从 ~20s 膨胀到数分钟甚至超时（实测：同一
个 App 创建 2.6s → 88s）。因此每个用例结束后在主线程立即 ``gc.collect()``，
让上一用例的 Tk 垃圾就地回收。
"""

import gc
import time

import pytest

import design

# --------------------------------------------------------------------------- #
# 设计基准常数（各用例共享同一组工况）
# --------------------------------------------------------------------------- #
BASELINE_THRUST = 100e3        # 设计推力 [N]
BASELINE_PC = 6e6              # 室压 [Pa]
BASELINE_MR = 3.4              # 混合比（氧化剂/燃料）
BASELINE_MATERIAL = "Inconel718_HT"
ENGINE_RES = 24                # 几何分辨率（res=16 时网格不水密；24 通过且最省时）


@pytest.fixture(scope="session")
def chamber():
    """海平面最佳膨胀基准设计点（甲烷 / 液氧，默认喷管与喷管效率）。"""
    return design.design_chamber(BASELINE_PC, BASELINE_THRUST, BASELINE_MR)


@pytest.fixture(scope="session")
def vacuum_chamber():
    """同工况真空设计点：面积比更大、比冲更高、出口压力更低。"""
    return design.design_chamber(BASELINE_PC, BASELINE_THRUST, BASELINE_MR,
                                 sea_level=False)


@pytest.fixture(scope="session")
def cooling(chamber):
    """甲烷再生冷却设计（单材料 Inconel718_HT，默认流速与通道数上限）。"""
    return design.design_cooling(chamber, BASELINE_MATERIAL)


@pytest.fixture(scope="session")
def thickness(chamber):
    """单材料薄壁圆筒壁厚设计（默认安全系数与壁温）。"""
    return design.thickness_design(chamber, BASELINE_MATERIAL)


@pytest.fixture(scope="session")
def engine(chamber, cooling, thickness):
    """完整几何构建（含冷却通道与端部管孔），供几何 / 导出 / 连通性用例复用。"""
    params = {"chamber": chamber, "cooling": cooling, "t_wall": thickness}
    user_params = {"segments_per_turn": 8, "pipe_length": 0.05}
    print_settings = {"add_support": False}

    start = time.perf_counter()
    mesh, injector, print_warnings = design.build_engine(
        params, res=ENGINE_RES, user_params=user_params,
        print_settings=print_settings)
    elapsed = time.perf_counter() - start

    return {
        "mesh": mesh,
        "injector": injector,
        "print_warnings": print_warnings,
        "params": params,
        "elapsed": elapsed,
    }


# --------------------------------------------------------------------------- #
# 全局卫生：用例结束后立即回收 Tk 垃圾（详见模块 docstring）
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _collect_tk_garbage():
    yield
    gc.collect()

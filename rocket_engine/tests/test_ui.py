# -*- coding: utf-8 -*-
"""user.py (主界面 App) 测试：预设、状态往返、自定义材料、报告、
工程文件、按钮状态、线程/关闭、端到端设计。

无图形显示环境时，`app` fixture 会 pytest.skip 并说明检测方式。
端到端用例标记为 slow。
"""

import gc
import math
import os
import re
import sys
import time

import numpy as np
import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

tk = pytest.importorskip("tkinter", reason="未安装 tkinter，跳过 Tk 界面测试")

import design
import user


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #

def _patch_dialogs(monkeypatch):
    """屏蔽所有阻塞式对话框（GUI 测试不能真的等待用户输入）。"""
    monkeypatch.setattr(user.messagebox, "showinfo", lambda *a, **k: None)
    monkeypatch.setattr(user.messagebox, "showwarning", lambda *a, **k: None)
    monkeypatch.setattr(user.messagebox, "showerror", lambda *a, **k: None)
    monkeypatch.setattr(user.messagebox, "askyesno", lambda *a, **k: True)
    monkeypatch.setattr(user.messagebox, "askokcancel", lambda *a, **k: True)
    monkeypatch.setattr(user.simpledialog, "askstring", lambda *a, **k: None)
    monkeypatch.setattr(user.simpledialog, "askfloat", lambda *a, **k: None)
    monkeypatch.setattr(user.filedialog, "asksaveasfilename", lambda *a, **k: "")
    monkeypatch.setattr(user.filedialog, "askopenfilename", lambda *a, **k: "")


@pytest.fixture
def app(monkeypatch):
    """创建隐藏的 App 主窗口；无显示环境则跳过。"""
    # 上一个用例销毁 Tk 根后，tkinter 的 Variable/widget 会留下带 __del__ 的
    # 循环引用，只能由 GC 回收。若留到本用例：设计工作线程的大量分配触发 GC
    # 时，终结器会在工作线程里执行跨线程 Tcl 调用（"main thread is not in
    # main loop"），每次调用都要等主线程事件泵一轮，会把 ~2 s 的设计拖慢到
    # 40~120 s（test_start_end_to_end 曾因此超时）。故先在主线程主动回收，
    # 让终结器在正确的线程上执行，保持工作线程环境干净。
    gc.collect()
    _patch_dialogs(monkeypatch)
    try:
        application = user.App()
    except tk.TclError as exc:  # 无 DISPLAY / 无桌面会话
        pytest.skip(f"无图形显示环境，跳过 App 测试: {exc}")
    application.withdraw()
    application.update()
    yield application
    if not getattr(application, "_closed", True):
        try:
            application.on_close()
        except Exception:
            pass


def _set_entry(entry, value):
    entry.delete(0, tk.END)
    entry.insert(0, str(value))


# --------------------------------------------------------------------------- #
# 1. 模块导入 / 基础窗口
# --------------------------------------------------------------------------- #

def test_module_import_and_version():
    assert user.APP_VERSION == "19.0"
    assert issubclass(user.App, tk.Tk)
    assert user.App.PRESETS  # 预设表非空
    assert {"热试车默认", "真空性能", "轻量化"} <= set(user.App.PRESETS)
    assert set(user.App.PRECISION_RES) == {"低", "中", "高"}


def test_app_creates_and_is_withdrawn(app):
    assert app.winfo_exists()
    assert "火箭发动机设计系统" in app.title()
    assert app._closed is False
    # _poll_ui_queue 已在 __init__ 中排程
    assert app.after_id is not None
    assert app.state() == "withdrawn"


# --------------------------------------------------------------------------- #
# 2. 预设回填
# --------------------------------------------------------------------------- #

def test_preset_vacuum_performance(app):
    app.load_preset("真空性能")
    assert app.pc_entry.get() == "5.0"
    assert app.mr_entry.get() == "3.2"
    assert app.precision_var.get() == "高"
    assert app.sea_level_var.get() is False
    assert app.multi_material_var.get() is True


def test_preset_lightweight(app):
    app.load_preset("轻量化")
    assert app.thrust_entry.get() == "50"
    assert app.pc_entry.get() == "4.0"
    assert app.mr_entry.get() == "3.0"
    assert app.precision_var.get() == "低"
    assert app.sea_level_var.get() is True
    assert app.multi_material_var.get() is False


# --------------------------------------------------------------------------- #
# 3. UI 状态往返
# --------------------------------------------------------------------------- #

def test_collect_apply_ui_state_roundtrip(app):
    app.load_preset("真空性能")
    _set_entry(app.thrust_entry, "77")
    _set_entry(app.hole_pattern_entry, "1x4x8")
    app.precision_var.set("中")
    app.add_support_var.set(False)
    app.multi_material_var.set(False)
    state = app._collect_ui_state()

    # 先破坏当前状态，再恢复
    app.load_preset("热试车默认")
    assert app.thrust_entry.get() != "77"
    assert app.hole_pattern_entry.get() != "1x4x8"

    app._apply_ui_state(state)
    restored = app._collect_ui_state()
    assert restored == state
    assert restored["thrust_entry"] == "77"
    assert restored["precision_var"] == "中"
    assert restored["add_support_var"] is False


# --------------------------------------------------------------------------- #
# 4. 自定义材料注册 / 持久化
# --------------------------------------------------------------------------- #

def test_register_custom_material_and_persist(app, tmp_path, monkeypatch):
    store = tmp_path / "materials.json"
    monkeypatch.setattr(app, "_material_store_path", lambda: str(store))
    name = "QA测试合金"
    spec = {
        "name": name,
        "density": 7777.0,
        "yield_strength": 666e6,
        "thermal_cond": 42.0,
        "min_wall": 0.003,
        "min_channel": 0.001,
        "max_temp": 900.0,
        "composition": {"Ni": 0.5, "Cr": 0.3, "Fe": 0.2},
        "heat_treatment": "用户定义",
    }
    try:
        app._register_custom_material(name, spec)
        assert name in design.MATERIALS
        assert name in app.custom_materials
        material = design.get_material(name)
        assert material["density"] == pytest.approx(7777.0)
        assert callable(material["yield_strength"])
        assert callable(material["thermal_cond"])
        assert material["yield_strength"](25.0) == pytest.approx(666e6)
        assert material["thermal_cond"](900.0) == pytest.approx(42.0)

        app._save_custom_materials()
        assert store.exists() and store.stat().st_size > 0

        # 模拟重启：清空内存后从磁盘重新加载
        design.MATERIALS.pop(name)
        app.custom_materials.pop(name)
        app._load_custom_materials()
        assert name in design.MATERIALS, "重新加载后自定义材料丢失"
        reloaded = design.get_material(name)
        assert callable(reloaded["thermal_cond"])
        assert reloaded["thermal_cond"](600.0) == pytest.approx(42.0)
        assert reloaded["yield_strength"](600.0) == pytest.approx(666e6)
    finally:
        design.MATERIALS.pop(name, None)
        app.custom_materials.pop(name, None)


# --------------------------------------------------------------------------- #
# 5. 设计报告
# --------------------------------------------------------------------------- #

def test_reports_contain_isp_material_and_warnings(app):
    app.design_result = {
        "Isp": 281.0, "material": "Inconel718_HT",
        "Pc": 6e6, "mr": 3.4, "Tc": 3500.0,
        "warnings": ["测试告警QA"],
    }
    app.last_design = {"cooling": {"coils": 2}}

    text = app._generate_text_report()
    markdown = app._generate_markdown_report()
    html = app._generate_html_report()

    for content in (text, markdown, html):
        assert "281.0" in content, "报告缺少比冲数值"
        assert "比冲" in content
        assert "Inconel" in content, "报告缺少材料名"
        assert "测试告警QA" in content, "报告缺少告警信息"
    assert text.startswith("=")
    assert markdown.startswith("# 火箭发动机设计报告")
    assert "<html>" in html and "<table" in html


# --------------------------------------------------------------------------- #
# 6. 按钮动作状态
# --------------------------------------------------------------------------- #

def test_refresh_action_states_toggles_buttons(app):
    # 清空状态：全部动作按钮应为 disabled
    app.chamber_mesh = None
    app.design_result = None
    app.last_full_params = None
    app._refresh_action_states()
    for button in (app.preview_btn, app.export_stl_btn, app.export_glb_btn,
                   app.export_report_btn, app.iterate_btn):
        assert button.instate(["disabled"]), f"{button} 在无模型时应为 disabled"

    # 有模型 + 结果：预览/导出 STL/GLB/报告/微调均为 normal
    import trimesh
    app.chamber_mesh = trimesh.creation.cylinder(radius=0.05, height=0.1)
    app.design_result = {"Isp": 280.0}
    app.last_full_params = {"thrust_entry": "100"}
    app._refresh_action_states()
    for button in (app.preview_btn, app.export_stl_btn, app.export_glb_btn,
                   app.export_report_btn, app.iterate_btn):
        assert button.instate(["!disabled"]), f"{button} 在有模型/结果时应为 normal"


# --------------------------------------------------------------------------- #
# 7. 校验工具
# --------------------------------------------------------------------------- #

def test_parse_bool():
    assert user.App._parse_bool(True) is True
    assert user.App._parse_bool("TRUE") is True
    assert user.App._parse_bool("yes") is True
    assert user.App._parse_bool("是") is True
    assert user.App._parse_bool(1) is True
    assert user.App._parse_bool("0") is False
    assert user.App._parse_bool("false") is False
    assert user.App._parse_bool("") is False
    assert user.App._parse_bool(None) is False
    assert user.App._parse_bool(None, default=True) is True


def test_validate_positive_float():
    assert user.App._validate_positive_float("") is True
    assert user.App._validate_positive_float("1.5") is True
    assert user.App._validate_positive_float("0") is False
    assert user.App._validate_positive_float("-1") is False
    assert user.App._validate_positive_float("abc") is False


def test_validate_positive_int():
    assert user.App._validate_positive_int("") is True
    assert user.App._validate_positive_int("3") is True
    assert user.App._validate_positive_int("0") is False
    assert user.App._validate_positive_int("-2") is False
    assert user.App._validate_positive_int("2.5") is False
    assert user.App._validate_positive_int("abc") is False


def test_validate_pattern():
    assert user.App._validate_pattern("") is True
    assert user.App._validate_pattern("1x6x12") is True
    assert user.App._validate_pattern("3X6") is True       # 大小写不敏感
    assert user.App._validate_pattern("0x6") is True       # 允许 0 圈
    assert user.App._validate_pattern("1x6x") is False
    assert user.App._validate_pattern("abc") is False
    assert user.App._validate_pattern("1x-2") is False


def test_resolve_material(app):
    app.mat_var.set("自动推荐")
    assert app._resolve_material() == "Inconel718_HT"
    app.mat_var.set("铜合金_GRCop84")
    assert app._resolve_material() == "铜合金_GRCop84"
    app.mat_var.set("不存在的材料")
    assert app._resolve_material() == "Inconel718_HT"


def test_precision_res_mapping():
    assert user.App.PRECISION_RES == {"低": 30, "中": 45, "高": 60}


# --------------------------------------------------------------------------- #
# 8. 工程文件（.rde，PLY 索引拓扑）与 UI 状态往返
# --------------------------------------------------------------------------- #

def test_project_save_and_open_restores_mesh_and_ui(app, tmp_path, monkeypatch):
    mesh = design._revolve_mesh(np.array([[0.08, 0.0], [0.08, 0.2]]), sections=24)
    assert mesh.is_watertight
    app.chamber_mesh = mesh
    app.injector_mesh = None
    app.last_design = {
        "chamber": {"Pc": 6e6},
        "cooling": {"N": 80},
        "t_wall": {"cylindrical": 0.01},
        "user_params": {"N_init": 80},
        "print_settings": {"add_support": False},
        "material": "Inconel718_HT",
    }
    app.design_result = {"Isp": 281.0, "material": "Inconel718_HT", "Pc": 6e6}
    app.load_preset("真空性能")
    saved_state = app._collect_ui_state()

    path = tmp_path / "project.rde"
    monkeypatch.setattr(user.filedialog, "asksaveasfilename",
                        lambda *a, **k: str(path))
    app.save_project()
    assert path.exists() and path.stat().st_size > 0, "项目文件未生成"

    # 破坏当前状态后重新打开项目
    app.chamber_mesh = None
    app.design_result = None
    app.last_design = None
    app.load_preset("轻量化")
    monkeypatch.setattr(user.filedialog, "askopenfilename",
                        lambda *a, **k: str(path))
    app.open_project()
    app.update()

    assert app.chamber_mesh is not None, "打开项目后网格未恢复"
    assert len(app.chamber_mesh.faces) == len(mesh.faces)
    assert len(app.chamber_mesh.vertices) == len(mesh.vertices), (
        "PLY 索引拓扑应按顶点数精确恢复")
    assert app.chamber_mesh.is_watertight, "打开项目后网格不水密"
    assert app.design_result is not None
    assert app._collect_ui_state() == saved_state, "打开项目后 UI 状态未恢复"


# --------------------------------------------------------------------------- #
# 9. 线程 / 关闭
# --------------------------------------------------------------------------- #

def test_cancel_design_when_idle_does_not_raise(app):
    assert app.design_running is False
    app.cancel_design()  # 非设计状态调用不应抛异常
    assert app.design_running is False
    assert app.cancel_btn.instate(["disabled"])


def test_on_close_and_poll_after_destroy(app):
    app.on_close()
    assert app._closed is True
    assert app.after_id is None
    # destroy 之后队列轮询 / 投递必须安全返回，不再调度 after
    app._poll_ui_queue()
    app.queue_ui(lambda: None)
    app.log("关闭后的日志")
    assert app.after_id is None


# --------------------------------------------------------------------------- #
# 10. 端到端设计（slow）
# --------------------------------------------------------------------------- #

@pytest.mark.slow
def test_start_end_to_end(app, monkeypatch):
    errors = []
    monkeypatch.setattr(user.messagebox, "showerror",
                        lambda *a, **k: errors.append(a))

    _set_entry(app.thrust_entry, "100")
    _set_entry(app.pc_entry, "6.0")
    _set_entry(app.mr_entry, "3.4")
    app.precision_var.set("低")
    app.add_support_var.set(False)
    _set_entry(app.coils_entry, "2")
    _set_entry(app.N_entry, "80")
    _set_entry(app.segments_entry, "12")  # 与“低”精度匹配，缩短几何生成时间
    app.update()

    started = time.time()
    app.start()
    deadline = started + 120.0
    while time.time() < deadline:
        app.update()
        if not app.design_running:
            break
        time.sleep(0.02)
    # 再泵若干轮事件，让设计线程投递的 UI 队列回调全部执行
    for _ in range(40):
        app.update()
        time.sleep(0.005)
    elapsed = time.time() - started

    assert not app.design_running, f"设计超过 120 s 未完成（已等待 {elapsed:.1f} s）"
    assert errors == [], f"设计过程中弹出错误对话框: {errors}"
    assert app.chamber_mesh is not None, "设计未生成燃烧室网格"
    assert len(app.chamber_mesh.vertices) > 1000, (
        f"燃烧室顶点数仅 {len(app.chamber_mesh.vertices)}（应 >1000）")
    assert app.design_result is not None, "design_result 为空"
    assert 250.0 <= app.design_result["Isp"] <= 320.0, (
        f"Isp = {app.design_result['Isp']:.1f} s 超出 250–320")
    assert app.last_design is not None
    t_wall_est = app.last_design["cooling"]["T_wall_est"]
    assert math.isfinite(t_wall_est) and t_wall_est > 0.0

    app._refresh_action_states()
    for button in (app.preview_btn, app.export_stl_btn, app.export_glb_btn,
                   app.export_report_btn, app.iterate_btn):
        assert button.instate(["!disabled"]), f"设计完成后 {button} 仍为 disabled"

    report = app._generate_text_report()  # 不应抛异常
    assert "比冲" in report
    assert f"{app.design_result['Isp']:.1f}" in report
    assert "完成" in app.status.cget("text")

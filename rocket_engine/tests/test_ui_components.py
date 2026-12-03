# -*- coding: utf-8 -*-
"""ui_components.py 测试：字体、ToolTip、GlassFrame、AlloyDialog、HelpWindow。

Tk 可用性：本文件所有用例依赖图形环境；`tk_root` fixture 无法创建 Tk 时
自动 pytest.skip（报告会明确显示 skipped 原因）。
"""

import os
import re
import sys
import time

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

tk = pytest.importorskip("tkinter", reason="未安装 tkinter，跳过 Tk 组件测试")
from tkinter import ttk  # noqa: E402

import ui_components as U


# --------------------------------------------------------------------------- #
# fixtures / helpers
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def tk_root():
    """模块级隐藏 Tk 根窗口；无显示环境时跳过整个模块。"""
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # 无 DISPLAY / 无桌面会话
        pytest.skip(f"无图形显示环境，跳过 Tk 组件测试: {exc}")
    root.withdraw()
    root.update()
    yield root
    try:
        root.update()
        root.destroy()
    except Exception:
        pass


@pytest.fixture
def silent_messagebox(monkeypatch):
    """屏蔽弹窗，并返回记录列表 [(kind, args), ...]。"""
    calls = []

    def recorder(kind):
        def _record(*args, **kwargs):
            calls.append((kind, args))
            return None
        return _record

    for kind in ("showinfo", "showwarning", "showerror"):
        monkeypatch.setattr(U.messagebox, kind, recorder(kind))
    monkeypatch.setattr(U.messagebox, "askyesno", lambda *a, **k: True)
    return calls


def _pump(widget, seconds=0.0):
    widget.update()
    if seconds:
        time.sleep(seconds)
        widget.update()


# --------------------------------------------------------------------------- #
# 1. 模块导入 / 字体 / ToolTip / GlassFrame / center_window
# --------------------------------------------------------------------------- #

def test_module_import_and_version():
    assert U.__version__ == "19.0"
    for key in ("bg_primary", "bg_glass", "accent", "error", "text_primary"):
        assert key in U.COLORS
        assert re.fullmatch(r"#[0-9A-Fa-f]{6}", U.COLORS[key])


def test_get_chinese_font_family_returns_string(tk_root):
    family = U.get_chinese_font_family()
    assert isinstance(family, str) and family.strip(), f"字体名无效: {family!r}"
    # 结果应被缓存：重复调用返回同一对象/值
    assert U.get_chinese_font_family() == family
    assert U._font_cache["family"] == family


def test_tooltip_on_ttk_entry_show_and_hide(tk_root):
    entry = ttk.Entry(tk_root)
    entry.pack()
    tk_root.update()

    tooltip = U.ToolTip(entry, "室压输入提示：常用 3–15 MPa")
    assert tooltip.tip_window is None

    # 直接显示 / 隐藏（不依赖真实鼠标事件）
    tooltip.show()
    assert tooltip.tip_window is not None, "ToolTip.show() 未创建提示窗口"
    tk_root.update()
    tooltip.hide()
    assert tooltip.tip_window is None, "ToolTip.hide() 未销毁提示窗口"

    # _schedule 之后 hide 必须能取消挂起的 after 回调
    tooltip._schedule()
    assert tooltip._after_id is not None
    tooltip.hide()
    assert tooltip._after_id is None


def test_tooltip_on_tk_frame_without_crashing(tk_root):
    frame = tk.Frame(tk_root)
    frame.pack()
    tk_root.update()
    tooltip = U.ToolTip(frame, "frame tooltip")
    tooltip.show()
    assert tooltip.tip_window is not None
    tooltip.hide()
    assert tooltip.tip_window is None


def test_glass_frame_creation_and_manual_draw(tk_root):
    tk_root.geometry("400x300")
    glass = U.GlassFrame(tk_root, radius=14, bg=U.COLORS["bg_glass"])
    glass.pack(fill=tk.BOTH, expand=True)
    tk_root.update()

    assert glass.radius == 14
    # 手动触发 _draw 不抛异常，且尺寸足够时应绘制玻璃多边形
    glass._last_size = (0, 0)
    glass._draw()
    tk_root.update()
    width, height = glass.winfo_width(), glass.winfo_height()
    if width >= 4 and height >= 4:
        assert len(glass.find_withtag("glass")) >= 1, "GlassFrame._draw() 未绘制任何元素"
    assert glass._last_size == (width, height) or width < 4

    glass.destroy()


def test_center_window_does_not_raise(tk_root):
    window = tk.Toplevel(tk_root)
    window.withdraw()
    U.center_window(window, tk_root, width=300, height=200)
    try:
        window.update_idletasks()
        geometry = window.geometry()
        assert isinstance(geometry, str)
        assert re.match(r"^\d+x\d+[+-]\d+[+-]\d+$", geometry), f"geometry 格式异常: {geometry}"
    finally:
        window.destroy()


def test_help_window_creation(tk_root):
    window = U.HelpWindow(tk_root)
    try:
        window.update_idletasks()
        assert window.winfo_exists()
        assert "帮助" in window.title()
        # 帮助文本应包含版本与主要功能说明
        texts = [child for child in window.winfo_children()]
        assert texts
    finally:
        window.destroy()


# --------------------------------------------------------------------------- #
# 2. AlloyDialog
# --------------------------------------------------------------------------- #

def _fill_elements(dialog, values):
    for element, value in values.items():
        entry = dialog.entries[element]
        entry.delete(0, tk.END)
        entry.insert(0, str(value))


def test_alloy_dialog_calculate_and_apply(tk_root, silent_messagebox):
    received = []
    dialog = U.AlloyDialog(tk_root, lambda *args: received.append(args))
    try:
        _pump(tk_root, 0.08)  # 让 after(60ms) 的 focus_set 先执行，避免销毁后回调
        _fill_elements(dialog, {
            "Ni": 50, "Cr": 20, "Fe": 10, "Mo": 10, "Nb": 5, "Ti": 5,
        })
        assert dialog.update_total() == pytest.approx(100.0)

        dialog.calculate()

        # callback 收到 (composition, density, yield_Pa, thermal_cond)
        assert len(received) == 1, "calculate() 未调用回调"
        composition, density, yield_pa, thermal_cond = received[0]
        assert sum(composition.values()) == pytest.approx(1.0, abs=1e-9)
        assert composition["Ni"] == pytest.approx(0.50)
        assert composition["Cr"] == pytest.approx(0.20)
        assert composition["Ti"] == pytest.approx(0.05)
        assert density == pytest.approx(8000.0)
        assert yield_pa == pytest.approx(500e6)          # 界面单位 MPa → Pa
        assert thermal_cond == pytest.approx(30.0)

        # result 字段应与回调一致；对话框已销毁，只读取 Python 属性
        assert dialog.result is not None
        assert dialog.result[0] == composition
        assert dialog.result[1:] == (density, yield_pa, thermal_cond)
    finally:
        try:
            dialog.destroy()
        except Exception:
            pass


def test_alloy_dialog_normalizes_non_100_percent(tk_root, silent_messagebox):
    """总和不是 100% 且用户确认归一化时，成分应按比例缩放后应用。"""
    received = []
    dialog = U.AlloyDialog(tk_root, lambda *args: received.append(args))
    try:
        _pump(tk_root, 0.08)
        _fill_elements(dialog, {"Ni": 25, "Cr": 25})
        assert dialog.update_total() == pytest.approx(50.0)

        dialog.calculate()

        assert len(received) == 1, "归一化后应调用一次回调"
        composition = received[0][0]
        assert sum(composition.values()) == pytest.approx(1.0, abs=1e-9)
        assert composition["Ni"] == pytest.approx(0.5)
        assert composition["Cr"] == pytest.approx(0.5)
        assert dialog.result is not None
    finally:
        try:
            dialog.destroy()
        except Exception:
            pass


def test_alloy_dialog_cancel_branch(tk_root, monkeypatch):
    """非 100% 且用户拒绝归一化：不回调，result 保持 None；取消分支同样为 None。"""
    monkeypatch.setattr(U.messagebox, "askyesno", lambda *a, **k: False)
    monkeypatch.setattr(U.messagebox, "showinfo", lambda *a, **k: None)
    monkeypatch.setattr(U.messagebox, "showwarning", lambda *a, **k: None)
    monkeypatch.setattr(U.messagebox, "showerror", lambda *a, **k: None)
    received = []
    dialog = U.AlloyDialog(tk_root, lambda *args: received.append(args))
    try:
        _pump(tk_root, 0.08)
        _fill_elements(dialog, {"Ni": 25})
        dialog.calculate()
        assert dialog.result is None
        assert received == []

        dialog.cancel()
        assert dialog.result is None
        assert received == []
    finally:
        try:
            dialog.destroy()
        except Exception:
            pass


def test_alloy_dialog_rejects_invalid_properties(tk_root, monkeypatch):
    """物性参数非法时应报错且不应用（result 保持 None、不调用回调）。"""
    errors = []
    monkeypatch.setattr(U.messagebox, "showerror",
                        lambda *a, **k: errors.append(a))
    monkeypatch.setattr(U.messagebox, "askyesno", lambda *a, **k: True)
    monkeypatch.setattr(U.messagebox, "showwarning", lambda *a, **k: None)
    received = []
    dialog = U.AlloyDialog(tk_root, lambda *args: received.append(args))
    try:
        _pump(tk_root, 0.08)
        _fill_elements(dialog, {"Ni": 100})
        dialog.ys_entry.delete(0, tk.END)
        dialog.ys_entry.insert(0, "0")  # 屈服强度必须 > 0
        dialog.calculate()
        assert dialog.result is None
        assert received == []
        assert errors, "非法物性应弹出错误提示"
    finally:
        try:
            dialog.destroy()
        except Exception:
            pass


@pytest.mark.parametrize("value,expected", [
    ("", True), ("1.5", True), ("-2.5", True), ("0", True),
    ("abc", False), ("1.2.3", False),
])
def test_alloy_dialog_validate_float(value, expected):
    assert U.AlloyDialog._validate_float(value) is expected

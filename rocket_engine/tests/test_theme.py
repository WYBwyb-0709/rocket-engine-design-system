# -*- coding: utf-8 -*-
"""界面主题（紫晶：Liquid Glass）回归测试。

覆盖：
  * 设计令牌完整性（COLORS 键、hex 格式、主题键）；
  * 关键配色 WCAG 对比度（正文 AA ≥ 4.5，弱文本 ≥ 3.0）；
  * ui_components._blend 线性插值与被截断行为；
  * 底布与磨砂玻璃渲染（PIL 像素级：透明度、材质色、光泽方向）；
  * GlassFrame 绘制（Tk 环境不可用时跳过）。
"""

import os
import re
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

tk = pytest.importorskip("tkinter", reason="未安装 tkinter，跳过主题测试")

import ui_components as U


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #

def _relative_luminance(color):
    channels = [int(color[index:index + 2], 16) / 255.0 for index in (1, 3, 5)]

    def linearize(value):
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    r, g, b = (linearize(value) for value in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(foreground, background):
    lum_fg = _relative_luminance(foreground)
    lum_bg = _relative_luminance(background)
    lighter, darker = max(lum_fg, lum_bg), min(lum_fg, lum_bg)
    return (lighter + 0.05) / (darker + 0.05)


# --------------------------------------------------------------------------- #
# 1. 令牌完整性
# --------------------------------------------------------------------------- #

def test_theme_tokens_present_and_hex():
    legacy_keys = (
        "bg_primary", "bg_secondary", "bg_glass", "glass_border",
        "glass_highlight", "text_primary", "text_secondary", "text_muted",
        "accent", "accent_hover", "accent_dim", "success", "error",
        "warning", "border",
    )
    theme_keys = ("glass_sheen", "glass_depth", "accent_glow", "grid_line", "log_info")
    for key in legacy_keys + theme_keys:
        assert key in U.COLORS, f"缺少颜色令牌: {key}"
        assert re.fullmatch(r"#[0-9A-Fa-f]{6}", U.COLORS[key]), \
            f"{key} 不是合法 hex 颜色: {U.COLORS[key]}"
    # 主题应为紫色系：主色 R/B 通道显著高于 G
    accent = U.COLORS["accent"]
    r, g, b = (int(accent[index:index + 2], 16) for index in (1, 3, 5))
    assert b > g and r > g, f"主色不是紫色系: {accent}"


# --------------------------------------------------------------------------- #
# 2. 对比度（WCAG）
# --------------------------------------------------------------------------- #

def test_theme_contrast_wcag_aa():
    C = U.COLORS
    checks = [
        (C["text_primary"], C["bg_primary"], 4.5),
        (C["text_secondary"], C["bg_glass"], 4.5),
        (C["accent"], C["bg_secondary"], 4.5),
        (C["accent"], C["bg_glass"], 4.5),
        (C["accent_hover"], C["bg_secondary"], 4.5),
        (C["log_info"], C["bg_secondary"], 4.5),
        (C["success"], C["bg_glass"], 4.5),
        (C["error"], C["bg_glass"], 4.5),
        (C["warning"], C["bg_glass"], 4.5),
        (C["text_muted"], C["bg_secondary"], 3.0),
        (C["bg_primary"], C["accent"], 4.5),
    ]
    for foreground, background, minimum in checks:
        ratio = _contrast(foreground, background)
        assert ratio >= minimum, \
            f"{foreground} on {background} 对比度 {ratio:.2f} < {minimum}"


# --------------------------------------------------------------------------- #
# 3. _blend 插值
# --------------------------------------------------------------------------- #

def test_blend_endpoints_midpoint_and_clamp():
    assert U._blend("#000000", "#FFFFFF", 0.0) == "#000000"
    assert U._blend("#000000", "#FFFFFF", 1.0) == "#FFFFFF"
    assert U._blend("#000000", "#FFFFFF", 0.5) == "#808080"
    # 同色插值恒等
    assert U._blend("#A678FF", "#A678FF", 0.37) == "#A678FF"
    # 越界参数被截断
    assert U._blend("#000000", "#FFFFFF", 2.0) == "#FFFFFF"
    assert U._blend("#000000", "#FFFFFF", -1.0) == "#000000"


# --------------------------------------------------------------------------- #
# 4. GlassFrame 几何与绘制
# --------------------------------------------------------------------------- #

def test_glass_corner_inset_geometry():
    inset = U.GlassFrame._corner_inset
    assert inset(10, 0) == pytest.approx(0.0)
    assert inset(10, 10) == pytest.approx(10.0)
    # 越界 depth 被截断到 [0, radius]
    assert inset(10, 99) == pytest.approx(10.0)
    assert inset(10, -5) == pytest.approx(0.0)
    # 内缩量随 depth 单调不减
    values = [inset(12, depth) for depth in range(13)]
    assert all(b >= a - 1e-9 for a, b in zip(values, values[1:]))


def test_render_backdrop_is_dark_purple():
    if not U._PIL_OK:
        pytest.skip("无 Pillow，跳过底布渲染测试")
    image = U.render_backdrop_image(320, 200, origin=(0, 0), ref_size=(320, 200))
    assert image is not None
    assert image.size == (320, 200)
    from PIL import ImageStat
    mean = ImageStat.Stat(image).mean
    # 深色 + 紫色倾向（B > G），且不是死黑
    assert mean[2] < 90 and mean[2] > 8
    assert mean[2] > mean[1]


def test_render_glass_image_material_properties():
    if not U._PIL_OK:
        pytest.skip("无 Pillow，跳过磨砂渲染测试")
    image = U.render_glass_image(200, 140, radius=14,
                                 material=U.COLORS["bg_glass"],
                                 origin=(40, 30), ref_size=(900, 600))
    assert image is not None
    assert image.size == (200, 140)
    assert image.mode == "RGBA"
    # 圆角外透明、中心为不透明材质
    assert image.getpixel((0, 0))[3] == 0
    assert image.getpixel((199, 0))[3] == 0
    center = image.getpixel((100, 70))
    assert center[3] == 255
    material = U._hex_to_rgb(U.COLORS["bg_glass"])
    assert all(abs(center[i] - material[i]) <= 24 for i in range(3)), center
    # 顶部光泽方向：首行明显亮于末行
    top_cells = [image.getpixel((x, 1)) for x in range(24, 176, 8)]
    bottom_cells = [image.getpixel((x, 137)) for x in range(24, 176, 8)]
    top_sum = sum(p[0] + p[1] + p[2] for p in top_cells)
    bottom_sum = sum(p[0] + p[1] + p[2] for p in bottom_cells)
    assert top_sum > bottom_sum + 100


@pytest.fixture
def tk_root_or_skip():
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"无图形显示环境，跳过 Tk 绘制测试: {exc}")
    root.withdraw()
    root.update()
    yield root
    try:
        root.update()
        root.destroy()
    except Exception:
        pass


def test_glass_frame_draws_material(tk_root_or_skip):
    root = tk_root_or_skip
    root.geometry("420x320")
    glass = U.GlassFrame(root, radius=14, bg=U.COLORS["bg_glass"])
    glass.pack(fill=tk.BOTH, expand=True)
    root.update()
    glass._last_size = (0, 0)
    glass._draw()
    root.update()
    # 新材质默认关闭角括号，保持界面克制
    assert glass.brackets is False
    items = glass.find_withtag("glass")
    assert items, "玻璃材质未绘制"
    if U._PIL_OK:
        assert any(glass.type(item) == "image" for item in items)
        assert glass._photo is not None
    else:
        assert len(items) >= 8
    glass.destroy()


def test_glass_frame_chamfer_variant(tk_root_or_skip):
    root = tk_root_or_skip
    root.geometry("300x240")
    glass = U.GlassFrame(root, radius=12, bg=U.COLORS["bg_glass"],
                         chamfer=10, brackets=False)
    glass.pack(fill=tk.BOTH, expand=True)
    root.update()
    glass._last_size = (0, 0)
    glass._draw()
    root.update()
    assert glass.chamfer == 10
    if glass.winfo_width() >= 40:
        assert glass.find_withtag("glass")
        if U._PIL_OK:
            image = U.render_glass_image(300, 240, radius=12, chamfer=10,
                                         material=U.COLORS["bg_glass"],
                                         origin=(0, 0), ref_size=(900, 600))
            if image is not None:
                # 右上切角：角点透明
                assert image.getpixel((299, 0))[3] == 0
    glass.destroy()

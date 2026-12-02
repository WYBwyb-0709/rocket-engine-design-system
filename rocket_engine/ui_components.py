#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ui_components.py - UI 辅助组件 v19.0

v19.0 修复与优化：
  * ToolTip：ttk 控件没有 bbox("insert")，原版只捕获 TypeError/ValueError，
    鼠标悬停会抛 AttributeError；现在完全防御、支持多行文本与延迟显示，
    并在控件销毁 / 离开 / 点击时可靠清理；
  * GlassFrame：原版在窗口第一次 Configure 时把 radius 永久改小，
    之后圆角再也不恢复；现在保留基础半径，按当前尺寸动态裁剪；
  * get_chinese_font_family：缓存字体列表，避免每次创建 Font 对象造成
    Tk 资源泄漏，并真正检查字体是否可用；
  * AlloyDialog：修复归一化后直接 return、必须再点一次才会应用的问题；
    增加数值校验、回车确认 / Esc 取消、模态窗口与居中显示；
  * Preview3DWindow：原版在子线程里调用 trimesh.viewer.show()（需要 pyglet
    且要求主线程），失败后还会跨线程操作 Tk，容易崩溃；现在改为纯
    matplotlib 3D 视图，直接在主线程渲染，支持鼠标拖拽旋转 / 滚轮缩放，
    并对大网格自动抽稀，不依赖 pyglet / OpenGL；
  * HelpWindow：补充滚动条、版本信息，Esc 关闭。
"""

import math
import threading
import traceback
import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox, ttk

try:  # Pillow：磨砂玻璃与底布渲染（缺失时自动退化为纯 Tk 绘制）
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageTk
    _PIL_OK = True
except Exception:  # pragma: no cover - 无 Pillow 的环境
    Image = ImageChops = ImageDraw = ImageFilter = ImageTk = None
    _PIL_OK = False

__version__ = "19.0"

# ---------------------------------------------------------------------------
# 设计令牌：终末地工业风 × 液态玻璃，紫色（紫晶）主色。
# 近黑紫画布上由「玻璃表面 + 1px 细线 + 单一亮紫信号」构成层级；
# 文本/主色均已按 WCAG AA 校验（深底 ≥ 4.5:1）。
# ---------------------------------------------------------------------------
COLORS = {
    # —— 画布 / 表面 ——
    "bg_primary": "#08070D",
    "bg_secondary": "#0F0D18",
    "bg_glass": "#15121F",
    # —— 液态玻璃材质 ——
    "glass_border": "#2B2440",
    "glass_highlight": "#4A3F78",
    "glass_sheen": "#1E1933",
    "glass_depth": "#0E0C17",
    # —— 文本层级 ——
    "text_primary": "#ECEAF5",
    "text_secondary": "#B3AECD",
    "text_muted": "#7D7797",
    # —— 主色：紫（终末地“特殊/战术”信号色）——
    "accent": "#A678FF",
    "accent_hover": "#C4A3FF",
    "accent_dim": "#4C3585",
    "accent_glow": "#7B5CD6",
    # —— 语义色 ——
    "success": "#4ADEA0",
    "error": "#FF6B7A",
    "warning": "#F5A524",
    # —— 结构 / 装饰 / 日志 ——
    "border": "#2B2440",
    "grid_line": "#14111E",
    "log_info": "#8FE3B8",
}


def _hex_to_rgb(color):
    """#RRGGBB → (r, g, b)。"""
    value = color.lstrip("#")
    return tuple(int(value[index:index + 2], 16) for index in (0, 2, 4))


def _blend(color_a, color_b, t):
    """在 color_a 与 color_b 之间线性插值（t=0 → a，t=1 → b）。"""
    rgb_a = _hex_to_rgb(color_a)
    rgb_b = _hex_to_rgb(color_b)
    t = max(0.0, min(1.0, float(t)))
    mixed = [round(a + (b - a) * t) for a, b in zip(rgb_a, rgb_b)]
    return "#{:02X}{:02X}{:02X}".format(*mixed)


def _smoothstep(value):
    value = max(0.0, min(1.0, float(value)))
    return value * value * (3.0 - 2.0 * value)


# ---------------------------------------------------------------------------
# 底布模型：主窗口底图与玻璃面板采样共用。玻璃面板能真正折射/模糊背后的
# 光晕，靠的就是两边用同一个函数取色，而不是各画各的。
# ---------------------------------------------------------------------------
BACKDROP_BASE = "#07060C"
BACKDROP_GLOWS = (
    # (圆心x, 圆心y, 半径, 颜色, 强度)：坐标与半径按参考矩形归一化
    (0.14, 0.00, 0.62, "#6A4FD0", 0.30),
    (0.96, 1.00, 0.55, "#4A34A0", 0.22),
    (0.56, 0.42, 0.90, "#241C48", 0.16),
)
BACKDROP_VIGNETTE = 0.24


def backdrop_rgb(x, y, ref_w, ref_h):
    """窗口坐标 (x, y) 处的底布颜色；(ref_w, ref_h) 为光晕几何的参考矩形。"""
    r, g, b = _hex_to_rgb(BACKDROP_BASE)
    diagonal = math.hypot(ref_w, ref_h) or 1.0
    for cx_f, cy_f, radius_f, color, strength in BACKDROP_GLOWS:
        cx, cy = cx_f * ref_w, cy_f * ref_h
        radius = max(radius_f * diagonal, 1.0)
        distance = math.hypot(x - cx, y - cy) / radius
        if distance >= 1.0:
            continue
        alpha = strength * (1.0 - distance) ** 2
        gr, gg, gb = _hex_to_rgb(color)
        r += (gr - r) * alpha
        g += (gg - g) * alpha
        b += (gb - b) * alpha
    nx = (x - ref_w / 2.0) / max(ref_w / 2.0, 1.0)
    ny = (y - ref_h / 2.0) / max(ref_h / 2.0, 1.0)
    factor = 1.0 - BACKDROP_VIGNETTE * _smoothstep(math.hypot(nx, ny) / 1.41421356)
    return int(r * factor), int(g * factor), int(b * factor)


def window_anchor(widget):
    """widget 左上角在所属窗口中的坐标，返回 (x, y, 窗口宽, 窗口高)。"""
    top = widget.winfo_toplevel()
    try:
        x = widget.winfo_rootx() - top.winfo_rootx()
        y = widget.winfo_rooty() - top.winfo_rooty()
    except Exception:
        x = y = 0
    return x, y, max(int(top.winfo_width()), 1), max(int(top.winfo_height()), 1)


def render_backdrop_image(width, height, origin=(0, 0), ref_size=None, cell=6):
    """整窗底布：低分辨率采样底布模型后双三次放大，平滑无带状过渡。"""
    if not _PIL_OK:
        return None
    ref_w, ref_h = ref_size or (width, height)
    ox, oy = origin
    grid_w = max(2, int(math.ceil(width / cell)) + 1)
    grid_h = max(2, int(math.ceil(height / cell)) + 1)
    small = Image.new("RGB", (grid_w, grid_h))
    pixels = small.load()
    for gy in range(grid_h):
        world_y = oy + gy * cell
        for gx in range(grid_w):
            pixels[gx, gy] = backdrop_rgb(ox + gx * cell, world_y, ref_w, ref_h)
    return small.resize((max(int(width), 2), max(int(height), 2)), Image.BICUBIC)


def render_glass_image(width, height, radius=16, material=None, origin=(0, 0),
                       ref_size=None, chamfer=0, brackets=False):
    """磨砂「液态玻璃」面板。

    与纯描边假玻璃的区别：先真实采样面板背后的底布并做高斯模糊（背后的
    光晕透过玻璃可见），再叠加材质色、顶部光泽、底部内阴影、1px 亮边与
    顶部镜面高光；圆角/切角用超采样抗锯齿，补齐 Tk 画布画不出的平滑边缘。
    """
    if not _PIL_OK:
        return None
    material = material or COLORS["bg_glass"]
    width, height = max(int(width), 6), max(int(height), 6)
    radius = max(int(radius), 2)
    ref_w, ref_h = ref_size or (width, height)
    ox, oy = origin

    scale = max(0.6, min(2.0, 1500.0 / max(width, height)))
    W, H = max(int(width * scale), 8), max(int(height * scale), 8)
    R = int(max(min(radius * scale, min(W, H) / 2.0 - 1), 2))
    line_w = max(int(round(scale)), 1)

    # 1) 面板背后的底布：稀疏采样 → 模糊 → 放大（磨砂折射）
    cell = 10
    grid_w = max(2, int(math.ceil(width / cell)) + 1)
    grid_h = max(2, int(math.ceil(height / cell)) + 1)
    small = Image.new("RGB", (grid_w, grid_h))
    pixels = small.load()
    for gy in range(grid_h):
        world_y = oy + gy * cell
        for gx in range(grid_w):
            pixels[gx, gy] = backdrop_rgb(ox + gx * cell, world_y, ref_w, ref_h)
    blur = small.filter(ImageFilter.GaussianBlur(0.7)).resize((W, H), Image.BICUBIC)

    # 2) 材质色高不透明度覆盖，保留少量背后光晕（正则玻璃的自适应不透明）
    base = Image.blend(blur, Image.new("RGB", (W, H), _hex_to_rgb(material)), 0.82)
    panel = base.convert("RGBA")

    # 3) 顶部光泽 + 底部内阴影（纵向光照层次）
    if H >= 6:
        light = Image.new("L", (1, H), 0)
        dark = Image.new("L", (1, H), 0)
        light_px, dark_px = light.load(), dark.load()
        for y in range(H):
            t = y / (H - 1)
            if t < 0.42:
                light_px[0, y] = int(round(30 * (1 - t / 0.42) ** 1.6))
            if t > 0.68:
                dark_px[0, y] = int(round(34 * ((t - 0.68) / 0.32) ** 1.5))
        glossy = Image.new("RGBA", (W, H), (255, 255, 255, 0))
        glossy.putalpha(light.resize((W, H)))
        panel = Image.alpha_composite(panel, glossy)
        shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        shade.putalpha(dark.resize((W, H)))
        panel = Image.alpha_composite(panel, shade)

    # 4) 1px 亮边 + 顶部镜面高光
    rim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    rim_draw = ImageDraw.Draw(rim)
    inset = line_w
    box = [inset, inset, W - 1 - inset, H - 1 - inset]
    try:
        rim_draw.rounded_rectangle(box, radius=R,
                                   outline=(255, 255, 255, 46), width=line_w)
    except AttributeError:  # pragma: no cover - 老版本 Pillow
        rim_draw.rectangle(box, outline=(255, 255, 255, 46), width=line_w)
    spec_left = inset + R + 2 * line_w
    spec_right = W - inset - R - 2 * line_w
    if spec_right - spec_left > 6:
        rim_draw.line([(spec_left, inset), (spec_right, inset)],
                      fill=(255, 255, 255, 128), width=line_w)
    panel = Image.alpha_composite(panel, rim)

    # 5) 可选角括号（默认关闭，保持克制）
    if brackets:
        bracket_draw = ImageDraw.Draw(panel)
        tick = _hex_to_rgb(COLORS["glass_highlight"])
        arm = max(int(10 * scale), 6)
        for cx, cy, dx, dy in ((inset, inset, 1, 1), (W - 1 - inset, inset, -1, 1),
                               (inset, H - 1 - inset, 1, -1),
                               (W - 1 - inset, H - 1 - inset, -1, -1)):
            bracket_draw.line([(cx, cy), (cx + arm * dx, cy)],
                              fill=tick + (255,), width=line_w)
            bracket_draw.line([(cx, cy), (cx, cy + arm * dy)],
                              fill=tick + (255,), width=line_w)

    # 6) 圆角 / 可选切角蒙版（超采样后下采样 → 平滑边缘）
    mask = Image.new("L", (W, H), 0)
    mask_draw = ImageDraw.Draw(mask)
    try:
        mask_draw.rounded_rectangle([0, 0, W - 1, H - 1], radius=R, fill=255)
    except AttributeError:  # pragma: no cover - 老版本 Pillow
        mask_draw.rectangle([0, 0, W - 1, H - 1], fill=255)
    if chamfer:
        cf = int(max(min(chamfer * scale, W / 3.0), 2))
        mask_draw.polygon([(W - cf - 1, 0), (W - 1, 0), (W - 1, cf + 1)], fill=0)
    panel.putalpha(ImageChops.multiply(panel.getchannel("A"), mask))
    if (W, H) != (width, height):
        panel = panel.resize((width, height), Image.LANCZOS)
    return panel


_FONT_CANDIDATES = [
    "微软雅黑", "Microsoft YaHei", "思源黑体", "Source Han Sans",
    "Noto Sans CJK SC", "SimHei", "PingFang SC", "Segoe UI", "TkDefaultFont",
]
_font_cache = {"family": None}


def get_chinese_font_family():
    """返回当前系统可用的中文字体名；结果缓存，避免反复创建 Font。"""
    if _font_cache["family"]:
        return _font_cache["family"]
    family = "TkDefaultFont"
    try:
        available = set(tkfont.families())
        for candidate in _FONT_CANDIDATES:
            if candidate in available:
                family = candidate
                break
        else:
            # 退化：只要没有专门中文字体，至少用 TkDefaultFont
            family = "TkDefaultFont"
    except Exception:
        family = "Microsoft YaHei"
    _font_cache["family"] = family
    return family


def center_window(window, parent=None, width=None, height=None):
    """把 Toplevel 居中到父窗口（或屏幕）。"""
    try:
        window.update_idletasks()
        w = int(width or window.winfo_width())
        h = int(height or window.winfo_height())
        if parent is not None and parent.winfo_exists():
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            x = px + max((pw - w) // 2, 0)
            y = py + max((ph - h) // 2, 0)
        else:
            x = (window.winfo_screenwidth() - w) // 2
            y = (window.winfo_screenheight() - h) // 2
        window.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")
    except Exception:
        pass


class ToolTip:
    """通用悬浮提示；兼容 ttk.Entry / ttk.Button 等没有 bbox 的控件。"""

    def __init__(self, widget, text, delay=450, wraplength=340):
        self.widget = widget
        self.text = str(text)
        self.delay = int(delay)
        self.wraplength = int(wraplength)
        self.tip_window = None
        self._after_id = None
        try:
            widget.bind("<Enter>", self._schedule, add="+")
            widget.bind("<Leave>", self.hide, add="+")
            widget.bind("<ButtonPress>", self.hide, add="+")
            widget.bind("<Destroy>", self.hide, add="+")
        except Exception:
            pass

    def _schedule(self, event=None):
        self.hide()
        try:
            self._after_id = self.widget.after(self.delay, self.show)
        except Exception:
            self._after_id = None

    def show(self):
        self._after_id = None
        if self.tip_window is not None or not self.text:
            return
        try:
            if not self.widget.winfo_exists():
                return
            x = self.widget.winfo_rootx() + 20
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 8
        except Exception:
            return
        try:
            self.tip_window = tw = tk.Toplevel(self.widget)
            tw.wm_overrideredirect(True)
            tw.wm_geometry(f"+{max(x, 0)}+{max(y, 0)}")
            tw.configure(bg=COLORS["glass_highlight"])
            label = tk.Label(
                tw, text=self.text, justify=tk.LEFT,
                bg=COLORS["glass_sheen"], fg=COLORS["text_primary"],
                relief=tk.SOLID, borderwidth=1,
                wraplength=self.wraplength,
                font=(get_chinese_font_family(), 10),
            )
            label.pack(padx=8, pady=6)
            tw.attributes("-topmost", True)
        except Exception:
            self.tip_window = None

    def hide(self, event=None):
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        if self.tip_window is not None:
            try:
                self.tip_window.destroy()
            except Exception:
                pass
            self.tip_window = None


class GlassFrame(tk.Canvas):
    """圆角“液态玻璃”背景容器，子控件可直接 pack 到本 Canvas。

    材质 = 真磨砂玻璃：采样并模糊面板背后的底布（PIL 渲染），叠加材质色、
    顶部光泽、底部内阴影、1px 亮边与顶部镜面高光；圆角超采样抗锯齿。
    无 Pillow 时自动退化为纯 Tk 渐变绘制。
    """

    def __init__(self, parent, radius=16, bg=COLORS["bg_glass"], chamfer=0,
                 brackets=False, **kwargs):
        kwargs.setdefault("highlightthickness", 0)
        kwargs.setdefault("bg", COLORS["bg_primary"])
        super().__init__(parent, **kwargs)
        self.radius = max(int(radius), 2)
        self.bg = bg
        self.chamfer = max(int(chamfer), 0)
        self.brackets = bool(brackets)
        self._last_size = (0, 0)
        self._photo = None
        self.bind("<Configure>", self._draw, add="+")
        self.after_idle(self._draw)

    @staticmethod
    def _corner_inset(radius, depth):
        """圆角逐行水平内缩量；depth 为距圆弧中心的垂直距离。"""
        depth = max(0.0, min(float(radius), float(depth)))
        return radius - math.sqrt(max(radius * radius - depth * depth, 0.0))

    def _draw(self, event=None):
        try:
            w = int(self.winfo_width())
            h = int(self.winfo_height())
        except Exception:
            return
        if w < 4 or h < 4:
            return
        if (w, h) == self._last_size:
            return
        self._last_size = (w, h)
        self.delete("glass")
        try:
            self._paint(w, h)
        except Exception:
            pass

    # ------------------------------------------------------------------
    def _paint(self, w, h):
        """真磨砂玻璃：PIL 渲染（背后光晕模糊 + 材质 + 光泽 + 抗锯齿圆角）。"""
        image = None
        if _PIL_OK:
            try:
                gx, gy, ref_w, ref_h = window_anchor(self)
                image = render_glass_image(
                    w, h, radius=self.radius, material=self.bg,
                    origin=(gx, gy), ref_size=(ref_w, ref_h),
                    chamfer=self.chamfer, brackets=self.brackets)
            except Exception:
                image = None
        if image is None:
            self._paint_fallback(w, h)
            return
        self._photo = ImageTk.PhotoImage(image)
        self.create_image(0, 0, anchor="nw", image=self._photo, tags="glass")

    def _paint_fallback(self, w, h):
        """无 Pillow 时的退化材质：纯 Tk 渐变 + 亮边（保留原实现）。"""
        C = COLORS
        r = max(min(self.radius, w // 2, h // 2), 2)
        chamfer = min(self.chamfer, w // 3) if self.chamfer else 0

        # 1) 玻璃渐变：上缘受光 → 中部材质 → 底部落地
        top = _blend(self.bg, "#FFFFFF", 0.05)
        bottom = _blend(self.bg, "#000000", 0.40)
        for y in range(2, h - 1, 2):
            t = y / max(h - 1, 1)
            if t < 0.5:
                color = _blend(top, self.bg, t / 0.5)
            else:
                color = _blend(self.bg, bottom, (t - 0.5) / 0.5)
            if y <= r:
                inset = self._corner_inset(r, r + 1 - y)
            elif y >= h - 1 - r:
                inset = self._corner_inset(r, y - (h - 1 - r))
            else:
                inset = 0.0
            left = 1 + inset
            right = w - 2 - inset
            if chamfer and y <= chamfer + 1:
                right = min(right, w - 2)
                right = min(right, w - 2 - chamfer + y)
            if right - left >= 1:
                self.create_line(left, y, right, y, fill=color, width=2,
                                 tags="glass")

        # 2) 1px 轮廓（含可选右上切角）
        self.create_polygon(self._outline_points(w, h, r, chamfer), fill="",
                            outline=C["glass_border"], width=1, tags="glass")

        # 3) 顶部镜面高光 + 主色信号短线 + 左侧受光线
        x0, x1 = r + 4, w - r - 4
        if x1 - x0 > 8:
            self.create_line(x0, 2, x1, 2, fill=C["glass_highlight"],
                             width=1, tags="glass")
            glint = min(x0 + 46, x1)
            self.create_line(x0, 2, glint, 2, fill=C["accent"], width=2,
                             tags="glass")
        if h - r - 6 > r + 6:
            self.create_line(2, r + 6, 2, h - r - 6,
                             fill=_blend(C["glass_border"], self.bg, 0.35),
                             width=1, tags="glass")

        # 4) 终末地角括号
        if self.brackets:
            for cx, cy, dx, dy in ((6, 6, 1, 1), (w - 7, 6, -1, 1),
                                   (6, h - 7, 1, -1), (w - 7, h - 7, -1, -1)):
                self.create_line(cx, cy, cx + 10 * dx, cy,
                                 fill=C["accent_dim"], width=1, tags="glass")
                self.create_line(cx, cy, cx, cy + 10 * dy,
                                 fill=C["accent_dim"], width=1, tags="glass")

    @staticmethod
    def _outline_points(w, h, r, chamfer):
        """生成外轮廓多边形（顺时针：圆角 + 可选右上切角）。"""
        points = []

        def arc(cx, cy, start_deg, end_deg, steps=6):
            for index in range(steps + 1):
                angle = math.radians(start_deg + (end_deg - start_deg) * index / steps)
                points.append(cx + r * math.cos(angle))
                points.append(cy + r * math.sin(angle))

        arc(1 + r, 1 + r, 180, 270)            # 左上
        if chamfer:
            points.extend([w - 1 - chamfer, 1, w - 1, 1 + chamfer])
        else:
            arc(w - 1 - r, 1 + r, 270, 360)    # 右上
        arc(w - 1 - r, h - 1 - r, 0, 90)       # 右下
        arc(1 + r, h - 1 - r, 90, 180)         # 左下
        return points


class AlloyDialog(tk.Toplevel):
    """自定义合金配比对话框。回调签名：callback(comp_dict, density, yield_pa, cond)。"""

    ELEMENTS = ["Ni", "Cr", "Fe", "Mo", "Nb", "Ti", "Al", "Co", "W"]

    def __init__(self, parent, callback):
        super().__init__(parent)
        self.title("自定义合金配比")
        self.configure(bg=COLORS["bg_primary"])
        tk.Frame(self, bg=COLORS["accent"], height=2).pack(fill=tk.X)
        self.resizable(False, False)
        self.callback = callback
        self.entries = {}
        self.result = None
        font = get_chinese_font_family()
        self._font = font

        try:
            self.transient(parent)
        except Exception:
            pass

        tk.Label(self, text="自定义合金", font=(font, 18, "bold"),
                 bg=COLORS["bg_primary"], fg=COLORS["accent"]).pack(pady=(16, 4))
        tk.Label(self, text="输入各元素重量百分比（%），总和需为 100%",
                 font=(font, 10), bg=COLORS["bg_primary"],
                 fg=COLORS["text_muted"]).pack(pady=(0, 8))

        vcmd = (self.register(self._validate_float), "%P")
        body = tk.Frame(self, bg=COLORS["bg_primary"])
        body.pack(fill=tk.BOTH, expand=True, padx=24)
        for index, element in enumerate(self.ELEMENTS):
            row = tk.Frame(body, bg=COLORS["bg_primary"])
            row.pack(fill=tk.X, pady=2)
            tk.Label(row, text=element, width=4, anchor="w",
                     bg=COLORS["bg_primary"], fg=COLORS["text_primary"],
                     font=(font, 12)).pack(side=tk.LEFT)
            entry = tk.Entry(row, width=10, bg=COLORS["bg_secondary"], fg="white",
                             insertbackground=COLORS["accent"],
                             font=(font, 12), relief=tk.FLAT,
                             validate="key", validatecommand=vcmd)
            entry.pack(side=tk.LEFT, padx=8)
            entry.bind("<KeyRelease>", lambda e: self.update_total())
            self.entries[element] = entry

        self.total_label = tk.Label(self, text="总百分比: 0.0%", bg=COLORS["bg_primary"],
                                    fg=COLORS["accent"], font=(font, 12, "bold"))
        self.total_label.pack(pady=6)

        props = tk.LabelFrame(self, text="合金物性", bg=COLORS["bg_primary"],
                              fg=COLORS["accent"], font=(font, 10, "bold"),
                              relief=tk.FLAT, bd=0, labelanchor="n",
                              highlightthickness=1,
                              highlightbackground=COLORS["glass_border"])
        props.pack(fill=tk.X, padx=24, pady=6)
        self.density_entry = self._add_prop_entry(props, "密度 (kg/m³):", "8000")
        self.ys_entry = self._add_prop_entry(props, "屈服强度 (MPa):", "500")
        self.tc_entry = self._add_prop_entry(props, "热导率 (W/(m·K)):", "30")

        buttons = tk.Frame(self, bg=COLORS["bg_primary"])
        buttons.pack(pady=14)
        tk.Button(buttons, text="计算并应用", command=self.calculate,
                  bg=COLORS["accent"], fg=COLORS["bg_primary"],
                  font=(font, 12, "bold"), relief=tk.FLAT, padx=18, pady=6,
                  activebackground=COLORS["accent_hover"],
                  activeforeground=COLORS["bg_primary"],
                  cursor="hand2").pack(side=tk.LEFT, padx=8)
        tk.Button(buttons, text="取消", command=self.cancel,
                  bg=COLORS["bg_secondary"], fg=COLORS["text_secondary"],
                  font=(font, 12), relief=tk.FLAT, padx=16, pady=6,
                  activebackground=COLORS["glass_highlight"],
                  cursor="hand2").pack(side=tk.LEFT, padx=8)

        self.bind("<Return>", lambda e: self.calculate())
        self.bind("<Escape>", lambda e: self.cancel())
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        center_window(self, parent, width=460, height=650)
        try:
            self.grab_set()
        except Exception:
            pass
        self.after(60, lambda: self.entries[self.ELEMENTS[0]].focus_set())

    def _add_prop_entry(self, parent, label, default):
        row = tk.Frame(parent, bg=COLORS["bg_primary"])
        row.pack(fill=tk.X, pady=3)
        tk.Label(row, text=label, bg=COLORS["bg_primary"],
                 fg=COLORS["text_secondary"],
                 font=(self._font, 11)).pack(side=tk.LEFT, padx=4)
        entry = tk.Entry(row, width=12, bg=COLORS["bg_secondary"], fg="white",
                         insertbackground=COLORS["accent"], relief=tk.FLAT,
                         font=(self._font, 11))
        entry.pack(side=tk.LEFT, padx=6)
        entry.insert(0, default)
        return entry

    @staticmethod
    def _validate_float(value):
        if value == "":
            return True
        try:
            float(value)
            return True
        except ValueError:
            return False

    def update_total(self):
        total = 0.0
        for entry in self.entries.values():
            try:
                text = entry.get().strip()
                if text:
                    total += float(text)
            except ValueError:
                pass
        self.total_label.config(text=f"总百分比: {total:.1f}%")
        return total

    def calculate(self):
        total = self.update_total()
        if total <= 0.0:
            messagebox.showwarning("配比错误", "至少输入一种元素的百分比", parent=self)
            return
        if abs(total - 100.0) > 0.1:
            if not messagebox.askyesno(
                    "配比归一化",
                    f"当前总和为 {total:.1f}%，是否自动归一化到 100% 并应用？",
                    parent=self):
                return
            for entry in self.entries.values():
                try:
                    text = entry.get().strip()
                    if not text:
                        continue
                    val = float(text)
                    if val > 0:
                        entry.delete(0, tk.END)
                        entry.insert(0, f"{val / total * 100.0:.2f}")
                except Exception:
                    continue
            self.update_total()
            total = 100.0

        composition = {}
        for element, entry in self.entries.items():
            try:
                text = entry.get().strip()
                if not text:
                    continue
                val = float(text)
                if val > 0:
                    composition[element] = val / 100.0
            except ValueError:
                continue

        try:
            density = float(self.density_entry.get().strip() or 0.0)
            yield_mpa = float(self.ys_entry.get().strip() or 0.0)
            thermal_cond = float(self.tc_entry.get().strip() or 0.0)
        except ValueError:
            messagebox.showerror("物性错误", "密度 / 屈服强度 / 热导率必须是数字", parent=self)
            return
        if density <= 0 or yield_mpa <= 0 or thermal_cond <= 0:
            messagebox.showerror("物性错误", "物性参数必须大于 0", parent=self)
            return
        if not composition:
            messagebox.showwarning("配比错误", "至少输入一种元素", parent=self)
            return

        self.result = (composition, density, yield_mpa * 1e6, thermal_cond)
        try:
            self.callback(composition, density, yield_mpa * 1e6, thermal_cond)
        finally:
            self.destroy()

    def cancel(self):
        self.result = None
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()


class HelpWindow(tk.Toplevel):
    """帮助窗口（只读文本 + 滚动条）。"""

    HELP_TEXT = """火箭发动机设计系统 v19.0 · 液氧/甲烷

【快速入门】
1. 设置推力（必填）、室压、混合比与推进剂组合
2. 在“高级设置 / 几何 / 制造”标签页中调整细节
3. 点击“开始设计”，过程可随时取消
4. 设计完成后可 3D 预览、导出 STL/GLB、生成设计报告

【v19.0 主要修复】
· 化学平衡单位错误（气体常数放大 1000 倍）
· NASA 低/高温系数混用导致产物焓、比热失真
· 冷却沸腾分支 T_critical 未定义的崩溃
· 冷却剂流量可能超过燃料流量
· 热应力按“完全约束”计算导致高估数倍
· 旋转体 / 螺旋通道在部分环境下生成空网格
· 项目保存遇到 numpy 类型直接报 TypeError
· 3D 预览在子线程调用 OpenGL 查看器导致崩溃
· 参数扫描传递冷却剂、打开项目恢复完整字段

【功能一览】
· 多燃料：甲烷 / 液氢 / 煤油（× 液氧 / 过氧化氢）
· 冷却压降、壁温、CHF 裕度评估
· 多材料复合结构（内层铜合金 + 外层镍基合金）
· 参数扫描、敏感度分析、差分进化优化
· 性能曲线（ISA 标准大气）、应力分析
· 支撑结构自动生成、打印性检查
· 项目文件保存 / 打开（.rde）

【快捷键】
  Ctrl+Enter   开始设计
  Ctrl+E       导出报告
  Ctrl+S       导出 STL
  Ctrl+G       导出 GLB
  Ctrl+O       打开项目
  Ctrl+Shift+S 保存项目
  F1           打开帮助
  Esc          关闭当前对话框
"""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("帮助 - 火箭发动机设计系统")
        self.configure(bg=COLORS["bg_primary"])
        tk.Frame(self, bg=COLORS["accent"], height=2).pack(fill=tk.X)
        font = get_chinese_font_family()
        try:
            self.transient(parent)
        except Exception:
            pass

        header = tk.Frame(self, bg=COLORS["bg_primary"])
        header.pack(fill=tk.X, padx=16, pady=(12, 0))
        tk.Label(header, text="帮助", font=(font, 16, "bold"),
                 bg=COLORS["bg_primary"], fg=COLORS["accent"]).pack(side=tk.LEFT)

        body = tk.Frame(self, bg=COLORS["bg_primary"])
        body.pack(fill=tk.BOTH, expand=True, padx=16, pady=10)
        scrollbar = ttk.Scrollbar(body, orient="vertical")
        text = tk.Text(body, wrap=tk.WORD, bg=COLORS["bg_secondary"],
                       fg=COLORS["text_secondary"], font=(font, 11),
                       relief=tk.FLAT, bd=0, padx=16, pady=12,
                       yscrollcommand=scrollbar.set)
        scrollbar.config(command=text.yview)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        text.insert("1.0", self.HELP_TEXT)
        text.config(state=tk.DISABLED)

        footer = tk.Frame(self, bg=COLORS["bg_primary"])
        footer.pack(fill=tk.X, padx=16, pady=(0, 12))
        tk.Button(footer, text="关闭 (Esc)", command=self.destroy,
                  bg=COLORS["accent"], fg=COLORS["bg_primary"],
                  font=(font, 11, "bold"), relief=tk.FLAT, padx=18, pady=5,
                  cursor="hand2").pack(side=tk.RIGHT)
        self.bind("<Escape>", lambda e: self.destroy())
        center_window(self, parent, width=680, height=620)


class Preview3DWindow(tk.Toplevel):
    """
    3D 模型预览（matplotlib 3D，纯主线程）。

    原版使用 trimesh.viewer.show()，它依赖 pyglet 且必须在主线程创建窗口，
    放到线程里调用经常崩溃；这里改成内置渲染器，支持拖拽旋转 / 滚轮缩放。
    """

    MAX_PREVIEW_FACES = 12000

    def __init__(self, parent, mesh):
        super().__init__(parent)
        self.title("3D 模型预览")
        self.configure(bg=COLORS["bg_primary"])
        tk.Frame(self, bg=COLORS["accent"], height=2).pack(fill=tk.X)
        self.mesh = mesh
        self._azim = 35.0
        self._elev = 22.0
        self._drag = None
        self._canvas = None
        self._ax = None
        font = get_chinese_font_family()
        self._font = font
        try:
            self.transient(parent)
        except Exception:
            pass

        header = tk.Frame(self, bg=COLORS["bg_primary"])
        header.pack(fill=tk.X, padx=12, pady=(10, 4))
        tk.Label(header, text="3D 模型预览", font=(font, 15, "bold"),
                 bg=COLORS["bg_primary"], fg=COLORS["accent"]).pack(side=tk.LEFT)
        self.info_label = tk.Label(header, text=self._mesh_summary(),
                                   font=(font, 10), bg=COLORS["bg_primary"],
                                   fg=COLORS["text_muted"])
        self.info_label.pack(side=tk.RIGHT)

        self.plot_frame = tk.Frame(self, bg=COLORS["bg_primary"])
        self.plot_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=6)

        footer = tk.Frame(self, bg=COLORS["bg_primary"])
        footer.pack(fill=tk.X, padx=12, pady=(0, 10))
        tk.Label(footer, text="鼠标左键拖拽旋转 · 滚轮缩放 · 右键拖拽平移",
                 font=(font, 10), bg=COLORS["bg_primary"],
                 fg=COLORS["text_muted"]).pack(side=tk.LEFT)
        tk.Button(footer, text="重置视角", command=self._reset_view,
                  bg=COLORS["bg_secondary"], fg=COLORS["text_primary"],
                  font=(font, 10), relief=tk.FLAT, padx=12, pady=4,
                  cursor="hand2").pack(side=tk.RIGHT, padx=4)
        tk.Button(footer, text="关闭", command=self.destroy,
                  bg=COLORS["accent"], fg=COLORS["bg_primary"],
                  font=(font, 10, "bold"), relief=tk.FLAT, padx=12, pady=4,
                  cursor="hand2").pack(side=tk.RIGHT, padx=4)

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda e: self.destroy())
        center_window(self, parent, width=820, height=680)
        self.after(50, self._render)

    def _mesh_summary(self):
        try:
            n_vertices = len(self.mesh.vertices)
            n_faces = len(self.mesh.faces)
            watertight = "水密" if self.mesh.is_watertight else "非水密"
            return f"{n_vertices} 顶点 / {n_faces} 面 · {watertight}"
        except Exception:
            return ""

    def _render(self):
        try:
            import numpy as np
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
            from matplotlib.figure import Figure
            from mpl_toolkits.mplot3d.art3d import Poly3DCollection
        except Exception as exc:  # matplotlib 缺失时给出清晰提示
            for widget in self.plot_frame.winfo_children():
                widget.destroy()
            tk.Label(self.plot_frame,
                     text=f"无法加载 matplotlib 3D 渲染器：{exc}\n"
                          "请安装 matplotlib（pip install matplotlib）",
                     bg=COLORS["bg_primary"], fg=COLORS["error"],
                     font=(self._font, 12), wraplength=600).pack(expand=True)
            return

        try:
            mesh = self.mesh
            vertices = np.asarray(mesh.vertices, dtype=float)
            faces = np.asarray(mesh.faces, dtype=int)
            if len(faces) == 0:
                raise ValueError("模型没有三角面")
            # 大网格抽稀，保证交互流畅
            if len(faces) > self.MAX_PREVIEW_FACES:
                step = int(math.ceil(len(faces) / self.MAX_PREVIEW_FACES))
                faces = faces[::step]
            triangles = vertices[faces]

            normals = np.cross(triangles[:, 1] - triangles[:, 0],
                               triangles[:, 2] - triangles[:, 0])
            lengths = np.linalg.norm(normals, axis=1)
            lengths[lengths < 1e-15] = 1.0
            normals = normals / lengths[:, None]
            light = np.array([0.35, -0.55, 0.76])
            light = light / np.linalg.norm(light)
            intensity = np.clip(normals @ light, 0.0, 1.0)
            base = np.array([0.80, 0.56, 1.00])  # 主色：紫
            dark = np.array([0.10, 0.08, 0.16])
            colors = dark[None, :] + (base - dark)[None, :] * (0.25 + 0.75 * intensity[:, None])
            alphas = np.full((len(triangles), 1), 1.0)
            facecolors = np.hstack([colors, alphas])

            fig = Figure(figsize=(7.2, 5.6), dpi=100)
            fig.patch.set_facecolor(COLORS["bg_primary"])
            ax = fig.add_subplot(111, projection="3d")
            ax.set_facecolor(COLORS["bg_primary"])
            collection = Poly3DCollection(triangles, facecolors=facecolors,
                                          edgecolors="none", linewidths=0.0)
            ax.add_collection3d(collection)

            mins = vertices.min(axis=0)
            maxs = vertices.max(axis=0)
            center = (mins + maxs) / 2.0
            span = max(float(np.max(maxs - mins)), 1e-6)
            ax.set_xlim(center[0] - span / 2, center[0] + span / 2)
            ax.set_ylim(center[1] - span / 2, center[1] + span / 2)
            ax.set_zlim(center[2] - span / 2, center[2] + span / 2)
            try:
                ax.set_box_aspect((1, 1, 1))
            except Exception:
                pass
            ax.view_init(elev=self._elev, azim=self._azim)
            ax.set_axis_off()

            canvas = FigureCanvasTkAgg(fig, master=self.plot_frame)
            canvas.draw()
            widget = canvas.get_tk_widget()
            widget.pack(fill=tk.BOTH, expand=True)
            self._canvas = canvas
            self._ax = ax
            self._fig = fig
            canvas.mpl_connect("button_press_event", self._on_press)
            canvas.mpl_connect("button_release_event", self._on_release)
            canvas.mpl_connect("motion_notify_event", self._on_motion)
            canvas.mpl_connect("scroll_event", self._on_scroll)
        except Exception as exc:
            traceback.print_exc()
            for widget in self.plot_frame.winfo_children():
                widget.destroy()
            tk.Label(self.plot_frame,
                     text=f"3D 预览渲染失败：{exc}\n\n可以改用“导出 GLB”在浏览器/查看器中打开。",
                     bg=COLORS["bg_primary"], fg=COLORS["error"],
                     font=(self._font, 12), wraplength=600,
                     justify=tk.LEFT).pack(expand=True)

    def _reset_view(self):
        self._azim, self._elev = 35.0, 22.0
        self._redraw()

    def _redraw(self):
        if self._ax is None or self._canvas is None:
            return
        try:
            self._ax.view_init(elev=self._elev, azim=self._azim)
            self._canvas.draw_idle()
        except Exception:
            pass

    def _on_press(self, event):
        if event.button == 1:
            self._drag = (event.x, event.y, self._azim, self._elev)

    def _on_release(self, event):
        self._drag = None

    def _on_motion(self, event):
        if self._drag is None:
            return
        x0, y0, azim0, elev0 = self._drag
        self._azim = (azim0 + (event.x - x0) * 0.4) % 360.0
        self._elev = max(-89.0, min(89.0, elev0 + (event.y - y0) * 0.4))
        self._redraw()

    def _on_scroll(self, event):
        if self._ax is None:
            return
        try:
            scale = 1.15 if event.button == "up" else 1 / 1.15
            for axis in (self._ax.xaxis, self._ax.yaxis, self._ax.zaxis):
                low, high = axis.get_view_interval()
                mid = 0.5 * (low + high)
                axis.set_view_interval(mid + (low - mid) * scale,
                                       mid + (high - mid) * scale)
            self._redraw()
        except Exception:
            pass

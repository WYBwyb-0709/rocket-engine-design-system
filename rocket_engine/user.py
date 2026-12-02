#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
user.py - 火箭发动机设计系统主界面 v19.0

v19.0 修复与优化：
  * 修复“高级设置 / 几何 / 制造”滚动标签页宽度被固定为 1 像素、
    内容几乎不可见的问题（Canvas 窗口宽度随 <Configure> 同步）；
  * 项目保存 / 打开恢复全部字段（含几何、冷却、压力、材料、打印参数），
    并兼容 numpy 类型，修复保存时 json 序列化崩溃；
  * 自定义合金物性改为可 JSON 序列化的规格存储，修复保存自定义材料时
    “Object of type function is not JSON serializable”；
  * 取消 / 失败后按钮状态正确恢复（不会出现没模型却能点导出）；
  * 设计线程与 UI 队列解耦，所有 Tk 调用回到主线程；关闭窗口时取消
    after 回调，避免 "application has been destroyed" 报错；
  * 3D 预览改用内置 matplotlib 渲染（见 ui_components.py），不再依赖
    pyglet 子线程；
  * 参数扫描传递冷却剂 / 工作环境 / 喷管类型，结果窗口可导出 CSV、
    一键应用最佳点；
  * 优化 / 敏感度 / 性能曲线 / 应力分析全部带异常保护与结果展示；
  * 新增内衬厚度、精度（网格分辨率）控件，预设可正确回填；
  * 报告导出增加材料、冷却、告警等完整信息。
"""

import json
import os
import queue
import sys
import threading
import time
import traceback
from datetime import datetime

import numpy as np

import matplotlib

try:  # 确保在无显示环境下也能安全 import 本模块（例如单元测试）
    matplotlib.use("TkAgg")
except Exception:
    pass

import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

# 中文字体（matplotlib 默认 DejaVu Sans 不含中文，图表会显示方块）
try:
    plt.rcParams["font.sans-serif"] = [
        "Microsoft YaHei", "微软雅黑", "SimHei", "SimSun",
        "Noto Sans CJK SC", "DejaVu Sans",
    ]
    plt.rcParams["axes.unicode_minus"] = False
except Exception:
    pass

import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk, Canvas, Toplevel, Menu, simpledialog

from design import (
    MATERIALS, COOLANT_PROPS, FUEL_TYPES, OXIDIZER_TYPES,
    design_chamber, design_cooling, thickness_design,
    build_engine, export_for_printing, export_glb,
    DEFAULT_LAYER_HEIGHT, DEFAULT_OVERHANG_ANGLE,
    DEFAULT_MACHINING_ALLOWANCE, HARD_MIN_WALL, HARD_MIN_CHANNEL,
    HARD_MIN_CHANNEL_RADIUS, DEFAULT_SAFETY_FACTOR, DEFAULT_LINER_THICKNESS,
    check_dependencies, HEAT_LOAD_FACTOR, get_material,
    multi_material_design, parameter_scan, sensitivity_analysis,
    performance_curves, design_optimization, stress_analysis,
    save_project as save_project_file,
    load_project as load_project_file,
    __version__ as DESIGN_VERSION,
)
from ui_components import (
    COLORS, get_chinese_font_family, ToolTip, GlassFrame,
    AlloyDialog, HelpWindow, Preview3DWindow, center_window, _blend,
    window_anchor, render_backdrop_image, render_glass_image,
)

APP_VERSION = "19.0"


class App(tk.Tk):
    """主应用窗口。"""

    # ------------------------------------------------------------------
    # 预设与常量
    # ------------------------------------------------------------------
    PRESETS = {
        "热试车默认": {
            "thrust": "100", "pc": "6.0", "mr": "3.4", "sf": "6.0",
            "channel_factor": "0.8", "coils": "4", "pipe_length": "0.10",
            "N_init": "120", "v_design": "10.0", "liner": str(DEFAULT_LINER_THICKNESS * 1000),
            "material": "Inconel718_HT", "coolant": "甲烷", "nozzle": "钟形",
            "channel_shape": "矩形", "add_support": True, "add_flanges": True,
            "add_igniter": True, "add_sensor": True, "add_seal": True,
            "multi_material": True, "fuel": "甲烷", "oxidizer": "液氧",
            "inner_material": "铜合金_GRCop84", "outer_material": "Inconel718_HT",
            "precision": "高", "sea_level": True, "heat_treatment": "固溶+时效",
            "layer_height": "0.04", "overhang": "45", "machining": "0.5",
            "pipe_factor": "0.6", "pipe_inner": "0.5", "inj_radius": "0.9",
            "inj_thick": "0.005", "hole_radius": "0.0015", "hole_pattern": "1x6x12",
            "segments": "30", "merge_injector": False,
        },
        "真空性能": {
            "thrust": "100", "pc": "5.0", "mr": "3.2", "sf": "5.0",
            "channel_factor": "0.7", "coils": "3", "pipe_length": "0.08",
            "N_init": "100", "v_design": "12.0", "liner": str(DEFAULT_LINER_THICKNESS * 1000),
            "material": "Inconel718_HT", "coolant": "甲烷", "nozzle": "钟形",
            "channel_shape": "矩形", "add_support": True, "add_flanges": True,
            "add_igniter": True, "add_sensor": True, "add_seal": True,
            "multi_material": True, "fuel": "甲烷", "oxidizer": "液氧",
            "inner_material": "铜合金_GRCop84", "outer_material": "Inconel718_HT",
            "precision": "高", "sea_level": False, "heat_treatment": "固溶+时效",
            "layer_height": "0.04", "overhang": "45", "machining": "0.5",
            "pipe_factor": "0.6", "pipe_inner": "0.5", "inj_radius": "0.9",
            "inj_thick": "0.005", "hole_radius": "0.0015", "hole_pattern": "1x6x12",
            "segments": "30", "merge_injector": False,
        },
        "轻量化": {
            "thrust": "50", "pc": "4.0", "mr": "3.0", "sf": "4.0",
            "channel_factor": "0.6", "coils": "2", "pipe_length": "0.06",
            "N_init": "80", "v_design": "15.0", "liner": "1.0",
            "material": "Inconel718_HT", "coolant": "甲烷", "nozzle": "钟形",
            "channel_shape": "矩形", "add_support": True, "add_flanges": False,
            "add_igniter": True, "add_sensor": False, "add_seal": False,
            "multi_material": False, "fuel": "甲烷", "oxidizer": "液氧",
            "inner_material": "铜合金_GRCop84", "outer_material": "Inconel718_HT",
            "precision": "低", "sea_level": True, "heat_treatment": "固溶+时效",
            "layer_height": "0.06", "overhang": "45", "machining": "0.5",
            "pipe_factor": "0.6", "pipe_inner": "0.5", "inj_radius": "0.9",
            "inj_thick": "0.005", "hole_radius": "0.0015", "hole_pattern": "1x6x12",
            "segments": "24", "merge_injector": False,
        },
    }
    PRECISION_RES = {"低": 30, "中": 45, "高": 60}

    ENTRY_FIELDS = [
        "thrust_entry", "pc_entry", "mr_entry", "sf_entry",
        "channel_factor_entry", "pipe_factor_entry", "pipe_inner_entry",
        "pipe_length_entry", "inj_radius_entry", "inj_thick_entry",
        "hole_radius_entry", "hole_pattern_entry", "segments_entry",
        "N_entry", "coils_entry", "v_design_entry", "liner_entry",
        "layer_height_entry", "overhang_entry", "machining_entry",
    ]
    VAR_FIELDS = [
        "mat_var", "coolant_var", "nozzle_var", "channel_shape_var",
        "add_support_var", "add_flanges_var", "add_igniter_var",
        "add_sensor_var", "add_seal_var", "merge_injector_var",
        "sea_level_var", "precision_var", "multi_material_var",
        "fuel_type_var", "oxidizer_type_var", "inner_material_var",
        "outer_material_var", "heat_treatment_var",
    ]

    def __init__(self):
        super().__init__()
        self.title(f"火箭发动机设计系统 v{APP_VERSION}")
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        w = min(1320, int(screen_w * 0.92))
        h = min(1000, int(screen_h * 0.92))
        self.geometry(f"{w}x{h}")
        self.minsize(960, 720)
        self.configure(bg=COLORS["bg_primary"])

        # 运行时状态
        self.design_running = False
        self.design_thread = None
        self.cancel_event = threading.Event()
        self.design_result = None
        self.last_design = None          # {chamber, cooling, t_wall, user_params, print_settings}
        self.ui_queue = queue.Queue()
        self.after_id = None
        self._closed = False
        self.chamber_mesh = None
        self.injector_mesh = None
        self.last_full_params = None
        self.history = []
        self.history_index = -1
        self.scan_results = []
        self.custom_materials = {}
        self.current_project_path = None
        self.main_menu = None

        # 变量（必须在创建控件前初始化，预设回填会用到）
        self.precision_var = tk.StringVar(value="高")
        self.multi_material_var = tk.BooleanVar(value=False)
        self.inner_material_var = tk.StringVar(value="铜合金_GRCop84")
        self.outer_material_var = tk.StringVar(value="Inconel718_HT")
        self.fuel_type_var = tk.StringVar(value="甲烷")
        self.oxidizer_type_var = tk.StringVar(value="液氧")
        self.sea_level_var = tk.BooleanVar(value=True)
        self.merge_injector_var = tk.BooleanVar(value=False)
        self.mat_var = tk.StringVar(value="Inconel718_HT")

        self._load_custom_materials()

        self._setup_styles()
        self._create_menu()
        self._create_widgets()
        self._bind_shortcuts()
        self._refresh_action_states()
        self.load_preset("热试车默认")
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        ok = check_dependencies(verbose=False)
        self.log(f"依赖检查：{'全部就绪' if ok else '部分依赖缺失，请查看控制台警告'}")
        self.log(f"设计核心版本 v{DESIGN_VERSION} · UI 版本 v{APP_VERSION}")
        self._poll_ui_queue()

    # ------------------------------------------------------------------
    # 样式
    # ------------------------------------------------------------------
    def _setup_styles(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        font = get_chinese_font_family()
        C = COLORS

        def _conf(name, **options):
            try:
                style.configure(name, **options)
            except tk.TclError:
                pass

        def _map(name, **options):
            try:
                style.map(name, **options)
            except tk.TclError:
                pass

        # 所有经典 tk.Menu（菜单栏 / OptionMenu 弹层）统一深紫玻璃风
        for pattern, value in (
                ("*Menu.background", C["bg_secondary"]),
                ("*Menu.foreground", C["text_primary"]),
                ("*Menu.activeBackground", C["accent_dim"]),
                ("*Menu.activeForeground", C["text_primary"]),
                ("*Menu.selectColor", C["accent"]),
                ("*Menu.relief", "flat"),
                ("*Menu.borderWidth", 0),
                ("*Menu.font", "{%s} 10" % font)):
            try:
                self.option_add(pattern, value)
            except Exception:
                pass

        _conf(".", background=C["bg_primary"], foreground=C["text_secondary"],
              fieldbackground=C["bg_secondary"], font=(font, 10), borderwidth=0)
        _conf("TFrame", background=C["bg_primary"])
        _conf("TLabel", background=C["bg_primary"],
              foreground=C["text_secondary"], font=(font, 10))
        _conf("Bold.TLabel", font=(font, 11, "bold"),
              background=C["bg_primary"], foreground=C["text_primary"])
        _conf("Header.TLabel", font=(font, 20, "bold"),
              foreground=C["accent"], background=C["bg_primary"])
        _conf("Accent.TLabel", font=(font, 10, "bold"),
              foreground=C["accent"], background=C["bg_primary"])
        _conf("Muted.TLabel", font=("Consolas", 9),
              foreground=C["text_muted"], background=C["bg_primary"])

        # —— 按钮：玻璃底座（悬停提亮 / 按下主色）——
        _conf("TButton", background=C["bg_secondary"], foreground=C["text_primary"],
              font=(font, 10, "bold"), padding=(10, 6), relief="flat",
              borderwidth=1, bordercolor=C["glass_border"],
              lightcolor=C["bg_secondary"], darkcolor=C["bg_secondary"],
              focuscolor=C["bg_secondary"])
        _map("TButton",
             background=[("disabled", C["bg_secondary"]),
                         ("pressed", C["accent_dim"]),
                         ("active", C["glass_sheen"])],
             foreground=[("disabled", C["text_muted"]),
                         ("pressed", C["text_primary"])],
             bordercolor=[("active", C["glass_highlight"]),
                          ("focus", C["accent_dim"])],
             lightcolor=[("active", C["glass_sheen"])],
             darkcolor=[("active", C["glass_sheen"])])
        _conf("Accent.TButton", background=C["accent"], foreground=C["bg_primary"],
              font=(font, 10, "bold"), padding=(14, 6), relief="flat",
              borderwidth=0, bordercolor=C["accent"],
              lightcolor=C["accent"], darkcolor=C["accent"])
        _map("Accent.TButton",
             background=[("disabled", C["accent_dim"]),
                         ("pressed", C["accent_glow"]),
                         ("active", C["accent_hover"])],
             foreground=[("disabled", C["text_secondary"])],
             lightcolor=[("active", C["accent_hover"]),
                         ("pressed", C["accent_glow"])],
             darkcolor=[("active", C["accent_hover"]),
                        ("pressed", C["accent_glow"])])

        # —— 输入框 / 下拉按钮 ——
        _conf("TEntry", fieldbackground=C["bg_secondary"],
              foreground=C["text_primary"], insertcolor=C["accent"],
              bordercolor=C["glass_border"], lightcolor=C["glass_border"],
              darkcolor=C["glass_border"], padding=(6, 4), relief="flat",
              selectbackground=C["accent_dim"],
              selectforeground=C["text_primary"])
        _map("TEntry",
             bordercolor=[("focus", C["accent"])],
             lightcolor=[("focus", C["accent"])],
             darkcolor=[("focus", C["accent"])])
        _conf("TMenubutton", background=C["bg_secondary"],
              foreground=C["text_primary"], font=(font, 10), padding=(10, 4),
              relief="flat", borderwidth=1, bordercolor=C["glass_border"],
              lightcolor=C["bg_secondary"], darkcolor=C["bg_secondary"],
              arrowcolor=C["accent"])
        _map("TMenubutton",
             background=[("active", C["glass_sheen"])],
             bordercolor=[("active", C["glass_highlight"])],
             lightcolor=[("active", C["glass_sheen"])],
             darkcolor=[("active", C["glass_sheen"])])

        # —— 复选 / 单选 ——
        for name in ("TCheckbutton", "TRadiobutton"):
            _conf(name, background=C["bg_glass"], foreground=C["text_secondary"],
                  font=(font, 10), focuscolor=C["bg_glass"],
                  indicatorcolor=C["bg_secondary"],
                  bordercolor=C["glass_border"],
                  lightcolor=C["glass_border"], darkcolor=C["glass_border"])
            _map(name,
                 background=[("active", C["bg_glass"])],
                 foreground=[("selected", C["text_primary"]),
                             ("active", C["accent_hover"])],
                 indicatorcolor=[("selected", C["accent"]),
                                 ("pressed", C["accent_hover"])])

        # —— 进度条（细身仪表条）——
        _conf("TProgressbar", background=C["accent"],
              troughcolor=C["bg_secondary"], bordercolor=C["bg_secondary"],
              lightcolor=C["accent"], darkcolor=C["accent"], thickness=8)
        _conf("Red.Horizontal.TProgressbar", background=C["error"],
              troughcolor=C["bg_secondary"], bordercolor=C["bg_secondary"],
              lightcolor=C["error"], darkcolor=C["error"], thickness=8)

        # —— 分组框 ——
        _conf("TLabelframe", background=C["bg_glass"],
              bordercolor=C["glass_border"], lightcolor=C["glass_border"],
              darkcolor=C["glass_border"], relief="flat")
        _conf("TLabelframe.Label", background=C["bg_glass"],
              foreground=C["accent"], font=(font, 10, "bold"))

        # —— 标签页：选中=玻璃高光 + 主色文字 ——
        _conf("TNotebook", background=C["bg_glass"], borderwidth=0,
              tabmargins=(6, 6, 6, 0))
        _conf("TNotebook.Tab", background=C["bg_secondary"],
              foreground=C["text_muted"], font=(font, 10, "bold"),
              padding=(18, 6), borderwidth=0,
              bordercolor=C["bg_secondary"],
              lightcolor=C["bg_secondary"], darkcolor=C["bg_secondary"])
        _map("TNotebook.Tab",
             background=[("selected", C["glass_sheen"]),
                         ("active", C["bg_secondary"])],
             foreground=[("selected", C["accent"]),
                         ("active", C["text_secondary"])],
             lightcolor=[("selected", C["glass_sheen"])],
             darkcolor=[("selected", C["glass_sheen"])])

        # —— 滚动条 ——
        for orient in ("Vertical", "Horizontal"):
            _conf(orient + ".TScrollbar", background=C["glass_highlight"],
                  troughcolor=C["bg_primary"], bordercolor=C["bg_primary"],
                  arrowcolor=C["text_muted"], relief="flat",
                  lightcolor=C["glass_highlight"],
                  darkcolor=C["glass_highlight"])
            _map(orient + ".TScrollbar",
                 background=[("active", C["accent_dim"])],
                 lightcolor=[("active", C["accent_dim"])],
                 darkcolor=[("active", C["accent_dim"])])

        # —— 滑杆 / 窗格 ——
        _conf("TScale", background=C["bg_glass"],
              troughcolor=C["bg_secondary"], bordercolor=C["glass_border"],
              lightcolor=C["accent"], darkcolor=C["accent"])
        _conf("TPanedwindow", background=C["bg_primary"], borderwidth=0)
        try:
            style.configure("Sash", sashthickness=6)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # 菜单
    # ------------------------------------------------------------------
    def _create_menu(self):
        menubar = Menu(self)
        self.main_menu = menubar
        self.config(menu=menubar)

        file_menu = Menu(menubar, tearoff=0)
        menubar.add_cascade(label="文件", menu=file_menu)
        file_menu.add_command(label="打开项目", command=self.open_project,
                              accelerator="Ctrl+O")
        file_menu.add_command(label="保存项目", command=self.save_project,
                              accelerator="Ctrl+Shift+S")
        file_menu.add_separator()
        file_menu.add_command(label="导出 STL", command=self.export_stl,
                              accelerator="Ctrl+S")
        file_menu.add_command(label="导出 GLB", command=self.export_glb,
                              accelerator="Ctrl+G")
        file_menu.add_command(label="导出报告", command=self.export_report,
                              accelerator="Ctrl+E")
        file_menu.add_separator()
        file_menu.add_command(label="退出", command=self.on_close)

        edit_menu = Menu(menubar, tearoff=0)
        menubar.add_cascade(label="编辑", menu=edit_menu)
        edit_menu.add_command(label="重置参数", command=self.reset_defaults)
        edit_menu.add_command(label="加载自定义预设...", command=self.load_custom_preset)
        edit_menu.add_command(label="保存当前预设...", command=self.save_current_preset)

        tools_menu = Menu(menubar, tearoff=0)
        menubar.add_cascade(label="工具", menu=tools_menu)
        tools_menu.add_command(label="参数扫描", command=self.start_scan)
        tools_menu.add_command(label="敏感度分析", command=self.run_sensitivity)
        tools_menu.add_command(label="性能曲线", command=self.show_performance_curves)
        tools_menu.add_command(label="应力分析", command=self.run_stress_analysis)
        tools_menu.add_command(label="优化设计", command=self.run_optimization)

        help_menu = Menu(menubar, tearoff=0)
        menubar.add_cascade(label="帮助", menu=help_menu)
        help_menu.add_command(label="快速入门", command=self.open_help, accelerator="F1")
        help_menu.add_command(label="关于", command=self.show_about)

    # ------------------------------------------------------------------
    # 自定义材料（可序列化）
    # ------------------------------------------------------------------
    def _material_store_path(self):
        return os.path.expanduser("~/rocket_materials_v19.json")

    def _load_custom_materials(self):
        path = self._material_store_path()
        if not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                return
            for name, spec in data.items():
                try:
                    self._register_custom_material(name, spec)
                except Exception:
                    continue
        except Exception:
            pass

    def _save_custom_materials(self):
        data = {}
        for name, spec in self.custom_materials.items():
            data[name] = {
                "name": spec.get("name", name),
                "density": float(spec.get("density", 8000.0)),
                "yield_strength": float(spec.get("yield_strength", 500e6)),
                "thermal_cond": float(spec.get("thermal_cond", 30.0)),
                "min_wall": float(spec.get("min_wall", 0.003)),
                "min_channel": float(spec.get("min_channel", 0.001)),
                "max_temp": float(spec.get("max_temp", 800.0)),
                "youngs_modulus": float(spec.get("youngs_modulus", 200e9)),
                "thermal_expansion": float(spec.get("thermal_expansion", 1.2e-5)),
                "poisson": float(spec.get("poisson", 0.3)),
                "composition": spec.get("composition", {}),
                "heat_treatment": spec.get("heat_treatment", "用户定义"),
            }
        try:
            with open(self._material_store_path(), "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
        except Exception as exc:
            self.log(f"保存自定义材料失败: {exc}", level="WARNING")

    def _register_custom_material(self, name, spec):
        """把可序列化规格注册进 MATERIALS（重建物性函数）。"""
        yield_pa = float(spec.get("yield_strength", 500e6))
        cond = float(spec.get("thermal_cond", 30.0))
        density = float(spec.get("density", 8000.0))
        material = {
            "name": spec.get("name", name),
            "density": density,
            "thermal_cond": lambda T, value=cond: float(value),
            "yield_strength": lambda T, value=yield_pa: float(value),
            "heat_treatment": spec.get("heat_treatment", "用户定义"),
            "min_wall": float(spec.get("min_wall", 0.003)),
            "min_channel": float(spec.get("min_channel", 0.001)),
            "printable": True,
            "max_temp": float(spec.get("max_temp", 800.0)),
            "youngs_modulus": float(spec.get("youngs_modulus", 200e9)),
            "thermal_expansion": float(spec.get("thermal_expansion", 1.2e-5)),
            "poisson": float(spec.get("poisson", 0.3)),
            "composition": spec.get("composition", {}),
        }
        MATERIALS[name] = material
        self.custom_materials[name] = {
            "name": material["name"], "density": density,
            "yield_strength": yield_pa, "thermal_cond": cond,
            "min_wall": material["min_wall"], "min_channel": material["min_channel"],
            "max_temp": material["max_temp"],
            "youngs_modulus": material["youngs_modulus"],
            "thermal_expansion": material["thermal_expansion"],
            "poisson": material["poisson"],
            "composition": material["composition"],
            "heat_treatment": material["heat_treatment"],
        }
        return name

    def on_material_change(self, selection):
        if selection == "自定义合金...":
            prev = self.mat_var.get()
            if prev == "自定义合金...":
                prev = "Inconel718_HT"
            self.open_alloy_dialog(prev)
        else:
            self.mat_var.set(selection)

    def open_alloy_dialog(self, prev_material="Inconel718_HT"):
        def on_alloy(composition, density, yield_pa, thermal_cond):
            base_name = "自定义合金"
            name = base_name
            index = 2
            while name in MATERIALS:
                name = f"{base_name}_{index}"
                index += 1
            self._register_custom_material(name, {
                "name": name,
                "density": density,
                "yield_strength": yield_pa,
                "thermal_cond": thermal_cond,
                "composition": composition,
                "min_wall": 0.003,
                "min_channel": 0.001,
                "max_temp": 850.0,
                "youngs_modulus": 200e9,
                "thermal_expansion": 1.2e-5,
                "poisson": 0.3,
                "heat_treatment": "用户定义",
            })
            self._save_custom_materials()
            self._refresh_material_menu(name)
            self.mat_var.set(name)
            self.log(f"自定义合金已添加: {name}，密度 {density:.0f} kg/m³，"
                     f"屈服 {yield_pa / 1e6:.0f} MPa，热导 {thermal_cond:.1f} W/(m·K)")
            self.log(f"   成分: " + ", ".join(f"{k}={v * 100:.1f}%"
                                               for k, v in composition.items()))

        dialog = AlloyDialog(self, on_alloy)
        try:
            self.wait_window(dialog)
        except Exception:
            pass
        if getattr(dialog, "result", None) is None:
            # 取消：恢复原材料选择
            self.mat_var.set(prev_material if prev_material in MATERIALS else "Inconel718_HT")

    def _refresh_material_menu(self, selected=None):
        if getattr(self, "mat_menu", None) is None:
            return
        menu = self.mat_menu["menu"]
        menu.delete(0, tk.END)
        options = ["自动推荐"] + list(MATERIALS.keys()) + ["自定义合金..."]
        for option in options:
            if option == "自定义合金...":
                menu.add_command(label=option,
                                 command=lambda: self.on_material_change("自定义合金..."))
            else:
                menu.add_command(label=option,
                                 command=lambda value=option: self.mat_var.set(value))
        if selected is not None:
            self.mat_var.set(selected)

    # ------------------------------------------------------------------
    # 主界面布局
    # ------------------------------------------------------------------
    def _create_widgets(self):
        # 主容器用 Canvas：负责终末地网格底纹（子控件绘制在其上层）
        main_frame = tk.Canvas(self, bg=COLORS["bg_primary"],
                               highlightthickness=0, bd=0)
        main_frame.pack(fill=tk.BOTH, expand=True)
        self._bg_canvas = main_frame
        self._bg_last = (0, 0)
        main_frame.bind("<Configure>", self._draw_backdrop)

        font = get_chinese_font_family()

        # ---------- 顶栏：玻璃工具条（品牌 / 标题 / 状态） ----------
        header_glass = GlassFrame(main_frame, radius=18, bg=COLORS["bg_glass"])
        header_glass.pack(fill=tk.X, padx=18, pady=(16, 10))
        title_row = tk.Frame(header_glass, bg=COLORS["bg_glass"])
        title_row.pack(fill=tk.X, padx=16, pady=12)

        brand = tk.Canvas(title_row, width=40, height=40,
                          bg=COLORS["bg_glass"], highlightthickness=0, bd=0)
        brand.pack(side=tk.LEFT, padx=(2, 14))
        self._draw_brand_mark(brand)

        text_block = tk.Frame(title_row, bg=COLORS["bg_glass"])
        text_block.pack(side=tk.LEFT)
        tk.Label(text_block, text="液氧/甲烷火箭发动机设计系统",
                 font=(font, 18, "bold"), bg=COLORS["bg_glass"],
                 fg=COLORS["text_primary"]).pack(anchor=tk.W)
        tk.Label(text_block,
                 text=f"v{APP_VERSION} · 概念设计 · 参数扫描 · 3D 预览",
                 font=(font, 9), bg=COLORS["bg_glass"],
                 fg=COLORS["text_muted"]).pack(anchor=tk.W, pady=(2, 0))

        status_block = tk.Frame(title_row, bg=COLORS["bg_glass"])
        status_block.pack(side=tk.RIGHT)
        self._sys_dot = tk.Canvas(status_block, width=10, height=10,
                                  bg=COLORS["bg_glass"], highlightthickness=0, bd=0)
        self._sys_dot.pack(side=tk.RIGHT, padx=(8, 0))
        self._sys_dot_id = self._sys_dot.create_oval(1, 1, 9, 9,
                                                     fill=COLORS["text_muted"], outline="")
        self._sys_label = tk.Label(status_block, text="待机",
                                   font=(font, 10, "bold"),
                                   bg=COLORS["bg_glass"], fg=COLORS["text_secondary"])
        self._sys_label.pack(side=tk.RIGHT)

        paned = ttk.PanedWindow(main_frame, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=18, pady=(0, 16))

        # ---------- 左侧参数区 ----------
        left_container = tk.Frame(paned, bg=COLORS["bg_primary"])
        paned.add(left_container, weight=2)
        left_glass = GlassFrame(left_container, radius=16, bg=COLORS["bg_glass"])
        left_glass.pack(fill=tk.BOTH, expand=True, padx=(0, 5))

        fixed_frame = tk.Frame(left_glass, bg=COLORS["bg_glass"])
        fixed_frame.pack(fill=tk.X, padx=16, pady=(14, 4))
        self._add_fixed_params(fixed_frame)

        self.notebook = ttk.Notebook(left_glass)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=14, pady=(2, 12))
        adv_page, adv_inner = self._make_scrolled_tab(self.notebook)
        self.notebook.add(adv_page, text="高级设置")
        self._add_advanced_params(adv_inner)
        geom_page, geom_inner = self._make_scrolled_tab(self.notebook)
        self.notebook.add(geom_page, text="几何")
        self._add_geometry_params(geom_inner)
        print_page, print_inner = self._make_scrolled_tab(self.notebook)
        self.notebook.add(print_page, text="制造")
        self._add_print_params(print_inner)

        # ---------- 右侧控制与日志区 ----------
        right_container = tk.Frame(paned, bg=COLORS["bg_primary"])
        paned.add(right_container, weight=3)
        right_glass = GlassFrame(right_container, radius=16, bg=COLORS["bg_glass"])
        right_glass.pack(fill=tk.BOTH, expand=True, padx=(5, 0))
        right_inner = tk.Frame(right_glass, bg=COLORS["bg_glass"])
        right_inner.pack(fill=tk.BOTH, expand=True, padx=16, pady=14)

        control_frame = tk.Frame(right_inner, bg=COLORS["bg_glass"])
        control_frame.pack(fill=tk.X, pady=(0, 8))
        tk.Label(control_frame, text="预设",
                 font=(get_chinese_font_family(), 10, "bold"),
                 bg=COLORS["bg_glass"],
                 fg=COLORS["text_muted"]).pack(side=tk.LEFT, padx=(0, 6))
        self.preset_var = tk.StringVar(value="热试车默认")
        preset_options = list(self.PRESETS.keys()) + ["自定义..."]
        self.preset_menu = ttk.OptionMenu(control_frame, self.preset_var, "热试车默认",
                                          *preset_options, command=self.load_preset)
        self.preset_menu.pack(side=tk.LEFT, padx=(0, 12))

        btn_row1 = tk.Frame(right_inner, bg=COLORS["bg_glass"])
        btn_row1.pack(fill=tk.X, pady=(0, 4))
        self.btn = ttk.Button(btn_row1, text="开始设计", command=self.start,
                              style="Accent.TButton")
        self.btn.pack(side=tk.LEFT, padx=2, pady=2)
        self.quick_btn = ttk.Button(btn_row1, text="快速估算", command=self.quick_estimate)
        self.quick_btn.pack(side=tk.LEFT, padx=2, pady=2)
        self.scan_btn = ttk.Button(btn_row1, text="参数扫描", command=self.start_scan)
        self.scan_btn.pack(side=tk.LEFT, padx=2, pady=2)
        self.cancel_btn = ttk.Button(btn_row1, text="取消", command=self.cancel_design,
                                     state=tk.DISABLED)
        self.cancel_btn.pack(side=tk.LEFT, padx=2, pady=2)
        self.help_btn = ttk.Button(btn_row1, text="帮助", command=self.open_help, width=4)
        self.help_btn.pack(side=tk.LEFT, padx=2, pady=2)

        btn_row2 = tk.Frame(right_inner, bg=COLORS["bg_glass"])
        btn_row2.pack(fill=tk.X, pady=(0, 8))
        self.preview_btn = ttk.Button(btn_row2, text="3D 预览", command=self.preview_3d,
                                      state=tk.DISABLED)
        self.preview_btn.pack(side=tk.LEFT, padx=2, pady=2)
        self.export_stl_btn = ttk.Button(btn_row2, text="导出 STL",
                                         command=self.export_stl, state=tk.DISABLED)
        self.export_stl_btn.pack(side=tk.LEFT, padx=2, pady=2)
        self.export_glb_btn = ttk.Button(btn_row2, text="导出 GLB",
                                         command=self.export_glb, state=tk.DISABLED)
        self.export_glb_btn.pack(side=tk.LEFT, padx=2, pady=2)
        self.export_report_btn = ttk.Button(btn_row2, text="报告",
                                            command=self.export_report, state=tk.DISABLED)
        self.export_report_btn.pack(side=tk.LEFT, padx=2, pady=2)
        self.iterate_btn = ttk.Button(btn_row2, text="微调设计",
                                      command=self.iterate_design, state=tk.DISABLED)
        self.iterate_btn.pack(side=tk.LEFT, padx=2, pady=2)

        progress_frame = tk.Frame(right_inner, bg=COLORS["bg_glass"])
        progress_frame.pack(fill=tk.X, pady=(0, 8))
        self.progress = ttk.Progressbar(progress_frame, orient=tk.HORIZONTAL,
                                        length=400, mode="determinate")
        self.progress.pack(fill=tk.X, pady=2)
        prog_row = tk.Frame(progress_frame, bg=COLORS["bg_glass"])
        prog_row.pack(fill=tk.X)
        self.progress_label = tk.Label(prog_row, text="0%", font=("TkFixedFont", 10),
                                       bg=COLORS["bg_glass"], fg=COLORS["accent"])
        self.progress_label.pack(side=tk.LEFT)
        self.status = tk.Label(prog_row, text="就绪",
                               font=(get_chinese_font_family(), 11),
                               bg=COLORS["bg_glass"], fg=COLORS["text_secondary"])
        self.status.pack(side=tk.LEFT, padx=12)
        self.progress_step = tk.Label(prog_row, text="", font=("TkDefaultFont", 9),
                                      bg=COLORS["bg_glass"], fg=COLORS["text_muted"])
        self.progress_step.pack(side=tk.RIGHT)

        log_frame = tk.Frame(right_inner, bg=COLORS["bg_glass"])
        log_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        log_header = tk.Frame(log_frame, bg=COLORS["bg_glass"])
        log_header.pack(fill=tk.X)
        tk.Label(log_header, text="设计日志",
                 font=(get_chinese_font_family(), 11, "bold"),
                 bg=COLORS["bg_glass"],
                 fg=COLORS["text_primary"]).pack(side=tk.LEFT)
        self.auto_scroll_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(log_header, text="自动滚动",
                        variable=self.auto_scroll_var).pack(side=tk.LEFT, padx=8)
        self.log_filter_var = tk.StringVar(value="全部")
        ttk.OptionMenu(log_header, self.log_filter_var, "全部",
                       "全部", "INFO", "WARNING", "ERROR").pack(side=tk.LEFT, padx=4)
        tk.Button(log_header, text="清空", command=self.clear_log,
                  bg=COLORS["bg_secondary"], fg=COLORS["text_secondary"],
                  activebackground=COLORS["glass_sheen"],
                  activeforeground=COLORS["text_primary"],
                  font=(font, 9), relief=tk.FLAT, bd=0, padx=10, pady=2,
                  cursor="hand2").pack(side=tk.RIGHT)

        log_body = tk.Frame(log_frame, bg=COLORS["bg_secondary"])
        log_body.pack(fill=tk.BOTH, expand=True, pady=(2, 0))
        log_scroll = ttk.Scrollbar(log_body, orient="vertical")
        self.log_text = tk.Text(log_body, height=10, bg=COLORS["bg_secondary"],
                                fg=COLORS["log_info"], font=("Consolas", 10),
                                relief=tk.FLAT, bd=0, wrap=tk.WORD,
                                insertbackground=COLORS["accent"],
                                selectbackground=COLORS["accent_dim"],
                                selectforeground=COLORS["text_primary"],
                                padx=8, pady=6,
                                yscrollcommand=log_scroll.set)
        log_scroll.config(command=self.log_text.yview)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.log_text.tag_config("TIME", foreground=COLORS["text_muted"])
        self.log_text.tag_config("INFO", foreground=COLORS["log_info"])
        self.log_text.tag_config("WARNING", foreground=COLORS["warning"])
        self.log_text.tag_config("ERROR", foreground=COLORS["error"])

        summary_frame = tk.Frame(right_inner, bg=COLORS["bg_glass"])
        summary_frame.pack(fill=tk.X)
        tk.Label(summary_frame, text="设计摘要",
                 font=(font, 11, "bold"),
                 bg=COLORS["bg_glass"],
                 fg=COLORS["text_primary"]).pack(anchor=tk.W)
        self.summary_text = tk.Text(summary_frame, height=6, bg=COLORS["bg_secondary"],
                                    fg=COLORS["accent_hover"], font=("Consolas", 10),
                                    relief=tk.FLAT, bd=0, wrap=tk.WORD,
                                    selectbackground=COLORS["accent_dim"],
                                    selectforeground=COLORS["text_primary"],
                                    padx=8, pady=6)
        self.summary_text.pack(fill=tk.X, pady=(2, 0))
        self.summary_text.config(state=tk.DISABLED)

        tk.Label(right_inner,
                 text="Ctrl+Enter 开始 | Ctrl+E 报告 | Ctrl+S STL | Ctrl+G GLB | "
                      "Ctrl+O 打开 | Ctrl+Shift+S 保存 | F1 帮助",
                 font=(font, 9), bg=COLORS["bg_glass"],
                 fg=COLORS["text_muted"]).pack(pady=(6, 0))

    # ------------------------------------------------------------------
    # 终末地 HUD 装饰绘制
    # ------------------------------------------------------------------
    def _draw_backdrop(self, event=None):
        """窗口底布：近黑画布 + 柔光晕（与玻璃面板共用同一底布模型）。"""
        canvas = self._bg_canvas
        try:
            width = int(event.width) if event is not None else canvas.winfo_width()
            height = int(event.height) if event is not None else canvas.winfo_height()
        except Exception:
            return
        if width < 8 or height < 8 or (width, height) == self._bg_last:
            return
        self._bg_last = (width, height)
        canvas.delete("backdrop")
        photo = None
        try:
            from PIL import ImageTk as _ImageTk
            ox, oy, ref_w, ref_h = window_anchor(canvas)
            image = render_backdrop_image(width, height, origin=(ox, oy),
                                          ref_size=(ref_w, ref_h))
            if image is not None:
                photo = _ImageTk.PhotoImage(image)
        except Exception:
            photo = None
        if photo is None:
            canvas.create_rectangle(0, 0, width, height,
                                    fill=COLORS["bg_primary"], outline="",
                                    tags="backdrop")
            return
        self._bg_photo = photo  # 防 GC
        canvas.create_image(0, 0, anchor="nw", image=photo, tags="backdrop")

    def _draw_brand_mark(self, canvas):
        """品牌徽标：圆角玻璃方章 + 紫色火箭剪影（几何图形，非 emoji）。"""
        size = 40
        photo = None
        try:
            from PIL import ImageDraw as _ImageDraw, ImageTk as _ImageTk
            ox, oy, ref_w, ref_h = window_anchor(canvas)
            image = render_glass_image(size, size, 12, COLORS["bg_glass"],
                                       origin=(ox, oy), ref_size=(ref_w, ref_h))
            if image is not None:
                draw = _ImageDraw.Draw(image)
                accent = COLORS["accent"]
                glow = COLORS["accent_hover"]
                draw.polygon([(20, 6), (14, 17), (26, 17)], fill=accent)
                draw.rectangle([15, 17, 25, 28], fill=accent)
                draw.polygon([(15, 21), (10, 31), (15, 28.5)], fill=accent)
                draw.polygon([(25, 21), (30, 31), (25, 28.5)], fill=accent)
                draw.polygon([(17.5, 28), (22.5, 28), (20, 34)], fill=glow)
                photo = _ImageTk.PhotoImage(image)
        except Exception:
            photo = None
        try:
            if photo is None:
                canvas.create_rectangle(2, 2, size - 2, size - 2,
                                        fill=COLORS["accent"], outline="")
                canvas.create_line(15, 22, 20, 13, 25, 22,
                                   fill=COLORS["bg_primary"], width=3)
            else:
                canvas._brand_photo = photo  # 防 GC
                canvas.create_image(0, 0, anchor="nw", image=photo, tags="mark")
        except Exception:
            pass

    def _set_sys(self, text, color=None):
        """更新顶栏系统状态芯片（状态文字 + 指示灯）。"""
        try:
            self._sys_label.config(text=text)
            if color is not None:
                self._sys_dot.itemconfigure(self._sys_dot_id, fill=color)
        except Exception:
            pass

    def _make_scrolled_tab(self, parent):
        """创建可滚动标签页；修复原版 Canvas 窗口宽度固定为 1 像素的问题。"""
        container = tk.Frame(parent, bg=COLORS["bg_glass"])
        canvas = tk.Canvas(container, bg=COLORS["bg_glass"], highlightthickness=0)
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview,
                                  style="Vertical.TScrollbar")
        inner = tk.Frame(canvas, bg=COLORS["bg_glass"])
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda event: canvas.itemconfigure(window_id, width=event.width))
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self._bind_mousewheel(canvas, inner)
        return container, inner

    def _bind_mousewheel(self, canvas, inner):
        def on_wheel(event):
            try:
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
            except Exception:
                pass

        def bind(_event=None):
            canvas.bind_all("<MouseWheel>", on_wheel)

        def unbind(_event=None):
            canvas.unbind_all("<MouseWheel>")

        inner.bind("<Enter>", bind, add="+")
        inner.bind("<Leave>", unbind, add="+")

    # ------------------------------------------------------------------
    # 参数控件
    # ------------------------------------------------------------------
    def _form_row(self, parent, label, pady=2):
        row = tk.Frame(parent, bg=COLORS["bg_glass"])
        row.pack(fill=tk.X, pady=pady)
        tk.Label(row, text=f"// {label}", font=(get_chinese_font_family(), 11, "bold"),
                 bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"]).pack(side=tk.LEFT, padx=(6, 4))
        return row

    def _new_entry(self, parent, default, width=10, kind="float", tooltip=None):
        entry = ttk.Entry(parent, width=width)
        entry.pack(side=tk.LEFT, padx=6)
        entry.insert(0, str(default))
        if kind == "float":
            entry.config(validate="key",
                         validatecommand=(self.register(self._validate_positive_float), "%P"))
        elif kind == "int":
            entry.config(validate="key",
                         validatecommand=(self.register(self._validate_positive_int), "%P"))
        elif kind == "pattern":
            entry.config(validate="key",
                         validatecommand=(self.register(self._validate_pattern), "%P"))
        if tooltip:
            ToolTip(entry, tooltip)
        return entry

    def _add_fixed_params(self, parent):
        row = self._form_row(parent, "推力 (kN):", pady=3)
        self.thrust_entry = self._new_entry(row, "100", tooltip="发动机真空/海平面推力，必填")
        tk.Label(row, text="室压 (MPa):", bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"],
                 font=(get_chinese_font_family(), 11, "bold")).pack(side=tk.LEFT, padx=(12, 4))
        self.pc_entry = self._new_entry(row, "6.0", width=7,
                                        tooltip="燃烧室压力，常用 3–15 MPa")
        tk.Label(row, text="混合比:", bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"],
                 font=(get_chinese_font_family(), 11, "bold")).pack(side=tk.LEFT, padx=(12, 4))
        self.mr_entry = self._new_entry(row, "3.4", width=7,
                                        tooltip="氧化剂质量流量 / 燃料质量流量")

        row = self._form_row(parent, "燃料:", pady=3)
        self.fuel_menu = ttk.OptionMenu(row, self.fuel_type_var, "甲烷", *FUEL_TYPES.keys())
        self.fuel_menu.pack(side=tk.LEFT, padx=6)
        tk.Label(row, text="氧化剂:", bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"],
                 font=(get_chinese_font_family(), 11, "bold")).pack(side=tk.LEFT, padx=(12, 4))
        self.oxidizer_menu = ttk.OptionMenu(row, self.oxidizer_type_var, "液氧",
                                            *OXIDIZER_TYPES.keys())
        self.oxidizer_menu.pack(side=tk.LEFT, padx=6)

        row = self._form_row(parent, "材料:", pady=3)
        mat_options = ["自动推荐"] + list(MATERIALS.keys()) + ["自定义合金..."]
        self.mat_menu = ttk.OptionMenu(row, self.mat_var, "Inconel718_HT",
                                       *mat_options, command=self.on_material_change)
        self.mat_menu.pack(side=tk.LEFT, padx=6)
        self.mat_var.set("自动推荐")

        row = self._form_row(parent, "工作环境:", pady=3)
        ttk.Radiobutton(row, text="海平面", variable=self.sea_level_var,
                        value=True).pack(side=tk.LEFT, padx=4)
        ttk.Radiobutton(row, text="真空", variable=self.sea_level_var,
                        value=False).pack(side=tk.LEFT, padx=4)
        ToolTip(row, "海平面设计按最佳膨胀比（出口压力≈环境压力）；"
                     "真空设计按最大面积比与出口压力下限")

    def _add_advanced_params(self, parent):
        group = tk.LabelFrame(parent, text="// 冷却与结构", bg=COLORS["bg_glass"],
                              fg=COLORS["accent"],
                              font=(get_chinese_font_family(), 10, "bold"),
                              relief=tk.FLAT, bd=0, highlightthickness=1,
                              highlightbackground=COLORS["glass_border"])
        group.pack(fill=tk.X, pady=6, padx=6)

        row = self._form_row(group, "冷却剂:")
        self.coolant_var = tk.StringVar(value="甲烷")
        ttk.OptionMenu(row, self.coolant_var, "甲烷", *COOLANT_PROPS.keys()).pack(
            side=tk.LEFT, padx=6)
        tk.Label(row, text="喷管类型:", bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"],
                 font=(get_chinese_font_family(), 11, "bold")).pack(side=tk.LEFT, padx=(12, 4))
        self.nozzle_var = tk.StringVar(value="钟形")
        ttk.OptionMenu(row, self.nozzle_var, "钟形", "钟形", "气尖式").pack(
            side=tk.LEFT, padx=6)

        row = self._form_row(group, "安全系数:")
        self.sf_entry = self._new_entry(row, f"{DEFAULT_SAFETY_FACTOR:.1f}",
                                        tooltip="屈服安全系数，建议 ≥ 4")
        tk.Label(row, text="通道数上限:", bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"],
                 font=(get_chinese_font_family(), 11, "bold")).pack(side=tk.LEFT, padx=(12, 4))
        self.N_entry = self._new_entry(row, "120", width=7, kind="int",
                                       tooltip="通道数上限；通道数由等周长排布规则确定")

        row = self._form_row(group, "螺旋圈数:")
        self.coils_entry = self._new_entry(row, "4", width=7, kind="int")
        tk.Label(row, text="冷却流速 (m/s):", bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"],
                 font=(get_chinese_font_family(), 11, "bold")).pack(side=tk.LEFT, padx=(12, 4))
        self.v_design_entry = self._new_entry(row, "10.0", width=7)

        row = self._form_row(group, "内衬厚度 (mm):")
        self.liner_entry = self._new_entry(
            row, f"{DEFAULT_LINER_THICKNESS * 1000:.2f}", width=7,
            tooltip="热壁内衬厚度（铜合金常取 1–2 mm，Inconel 取 1–3 mm）")

        multi_row = tk.Frame(group, bg=COLORS["bg_glass"])
        multi_row.pack(fill=tk.X, pady=4)
        ttk.Checkbutton(multi_row, text="多材料复合结构",
                        variable=self.multi_material_var).pack(side=tk.LEFT, padx=6)
        tk.Label(multi_row, text="内层:", bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"],
                 font=(get_chinese_font_family(), 10)).pack(side=tk.LEFT, padx=4)
        ttk.OptionMenu(multi_row, self.inner_material_var, "铜合金_GRCop84",
                       "铜合金_GRCop84", "Inconel718_HT").pack(side=tk.LEFT, padx=2)
        tk.Label(multi_row, text="外层:", bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"],
                 font=(get_chinese_font_family(), 10)).pack(side=tk.LEFT, padx=4)
        ttk.OptionMenu(multi_row, self.outer_material_var, "Inconel718_HT",
                       "Inconel718_HT", "铜合金_GRCop84").pack(side=tk.LEFT, padx=2)

        info = (f"硬性约束：壁厚 ≥ {HARD_MIN_WALL * 1000:.1f} mm，"
                f"通道 ≥ {HARD_MIN_CHANNEL * 1000:.2f} mm，"
                f"通道半径 ≥ {HARD_MIN_CHANNEL_RADIUS * 1000:.2f} mm")
        tk.Label(group, text=info, font=("TkDefaultFont", 9),
                 bg=COLORS["bg_glass"], fg=COLORS["text_muted"],
                 wraplength=340, justify=tk.LEFT).pack(anchor=tk.W, padx=8, pady=(4, 0))

    def _add_geometry_params(self, parent):
        group = tk.LabelFrame(parent, text="// 几何参数", bg=COLORS["bg_glass"],
                              fg=COLORS["accent"],
                              font=(get_chinese_font_family(), 10, "bold"),
                              relief=tk.FLAT, bd=0, highlightthickness=1,
                              highlightbackground=COLORS["glass_border"])
        group.pack(fill=tk.X, pady=6, padx=6)

        specs = [
            ("通道半径因子:", "channel_factor_entry", "0.8", "float",
             "冷却通道中心所在壁厚位置比例（0.3–1.0）"),
            ("管道外径因子:", "pipe_factor_entry", "0.6", "float", "进/出口管外径 = 壁厚 × 因子"),
            ("管道内径因子:", "pipe_inner_entry", "0.5", "float", "管道内径 = 外径 × 因子"),
            ("管道长度 (m):", "pipe_length_entry", "0.10", "float", None),
            ("喷注器半径因子:", "inj_radius_entry", "0.9", "float", "喷注器半径 = 室半径 × 因子"),
            ("喷注器厚度 (m):", "inj_thick_entry", "0.005", "float", None),
            ("喷孔半径 (m):", "hole_radius_entry", "0.0015", "float", None),
            ("孔分布:", "hole_pattern_entry", "1x6x12", "pattern",
             "各圈孔数，如 1x6x12；中心为 1 时表示单孔"),
            ("螺旋分段数:", "segments_entry", "30", "int", "每圈路径点数，越大越圆滑但更慢"),
        ]
        for label, attr, default, kind, tip in specs:
            row = self._form_row(group, label)
            entry = self._new_entry(row, default, kind=kind, tooltip=tip)
            setattr(self, attr, entry)

        row = tk.Frame(group, bg=COLORS["bg_glass"])
        row.pack(fill=tk.X, pady=4)
        tk.Label(row, text="安装接口:", bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"],
                 font=(get_chinese_font_family(), 10, "bold")).pack(side=tk.LEFT, padx=6)
        self.add_flanges_var = tk.BooleanVar(value=True)
        self.add_igniter_var = tk.BooleanVar(value=True)
        self.add_sensor_var = tk.BooleanVar(value=True)
        self.add_seal_var = tk.BooleanVar(value=True)
        for text, var in (("法兰", self.add_flanges_var),
                          ("点火器座", self.add_igniter_var),
                          ("传感器凸台", self.add_sensor_var),
                          ("密封槽", self.add_seal_var),
                          ("合并喷注器", self.merge_injector_var)):
            ttk.Checkbutton(row, text=text, variable=var).pack(side=tk.LEFT, padx=3)

    def _add_print_params(self, parent):
        group = tk.LabelFrame(parent, text="// 打印与制造", bg=COLORS["bg_glass"],
                              fg=COLORS["accent"],
                              font=(get_chinese_font_family(), 10, "bold"),
                              relief=tk.FLAT, bd=0, highlightthickness=1,
                              highlightbackground=COLORS["glass_border"])
        group.pack(fill=tk.X, pady=6, padx=6)

        row = self._form_row(group, "层厚 (mm):")
        self.layer_height_entry = self._new_entry(row, "0.04", width=7)
        tk.Label(row, text="悬垂临界角 (°):", bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"],
                 font=(get_chinese_font_family(), 10, "bold")).pack(side=tk.LEFT, padx=(10, 4))
        self.overhang_entry = self._new_entry(row, "45", width=6)
        tk.Label(row, text="机加工余量 (mm):", bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"],
                 font=(get_chinese_font_family(), 10, "bold")).pack(side=tk.LEFT, padx=(10, 4))
        self.machining_entry = self._new_entry(row, "0.5", width=6)

        row = self._form_row(group, "热处理:")
        self.heat_treatment_var = tk.StringVar(value="固溶+时效")
        ttk.OptionMenu(row, self.heat_treatment_var, "固溶+时效",
                       "固溶+时效", "打印态", "固溶", "时效").pack(side=tk.LEFT, padx=6)

        row = self._form_row(group, "通道截面:")
        self.channel_shape_var = tk.StringVar(value="矩形")
        ttk.OptionMenu(row, self.channel_shape_var, "矩形",
                       "矩形", "圆形", "梯形").pack(side=tk.LEFT, padx=6)
        tk.Label(row, text="网格精度:", bg=COLORS["bg_glass"],
                 fg=COLORS["text_secondary"],
                 font=(get_chinese_font_family(), 10, "bold")).pack(side=tk.LEFT, padx=(10, 4))
        ttk.OptionMenu(row, self.precision_var, "高", "低", "中", "高").pack(
            side=tk.LEFT, padx=6)

        row = tk.Frame(group, bg=COLORS["bg_glass"])
        row.pack(fill=tk.X, pady=4)
        self.add_support_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text="自动生成支撑结构",
                        variable=self.add_support_var).pack(side=tk.LEFT, padx=6)
        tk.Label(group, text="提示：支撑结构会增加布尔运算时间；高精度网格较慢但更光滑。",
                 font=("TkDefaultFont", 9), bg=COLORS["bg_glass"],
                 fg=COLORS["text_muted"], wraplength=340,
                 justify=tk.LEFT).pack(anchor=tk.W, padx=8, pady=(2, 0))

    # ------------------------------------------------------------------
    # 日志与队列
    # ------------------------------------------------------------------
    def _bind_shortcuts(self):
        self.bind("<Control-Return>", lambda event: self.start())
        self.bind("<Control-e>", lambda event: self.export_report())
        self.bind("<Control-s>", lambda event: self.export_stl())
        self.bind("<Control-g>", lambda event: self.export_glb())
        self.bind("<Control-o>", lambda event: self.open_project())
        self.bind("<Control-Shift-S>", lambda event: self.save_project())
        self.bind("<F1>", lambda event: self.open_help())

    def queue_ui(self, func, *args, **kwargs):
        if self._closed:
            return
        self.ui_queue.put((func, args, kwargs))

    def _poll_ui_queue(self):
        if self._closed:
            return
        try:
            while True:
                func, args, kwargs = self.ui_queue.get_nowait()
                try:
                    func(*args, **kwargs)
                except Exception:
                    traceback.print_exc()
        except queue.Empty:
            pass
        if not self._closed:
            self.after_id = self.after(80, self._poll_ui_queue)

    def log(self, message, level="INFO"):
        self.queue_ui(self._log, message, level)

    def _log(self, message, level="INFO"):
        if self._closed:
            return
        filter_level = self.log_filter_var.get()
        if filter_level != "全部" and level != filter_level:
            return
        timestamp = time.strftime("%H:%M:%S")
        self.log_text.insert(tk.END, f"[{timestamp}] ", "TIME")
        self.log_text.insert(tk.END, f"{message}\n", level)
        try:
            line_count = int(self.log_text.index("end-1c").split(".")[0])
            if line_count > 4000:
                self.log_text.delete("1.0", "1200.0")
        except Exception:
            pass
        if self.auto_scroll_var.get():
            self.log_text.see(tk.END)

    def clear_log(self):
        self.log_text.delete("1.0", tk.END)

    def update_summary(self, data):
        self.queue_ui(self._update_summary, data)

    def _update_summary(self, data):
        if self._closed:
            return
        self.summary_text.config(state=tk.NORMAL)
        self.summary_text.delete("1.0", tk.END)
        if data:
            cooling = (self.last_design or {}).get("cooling", {}) if self.last_design else {}
            lines = [
                f" 推力: {data.get('thrust', 0) / 1000:.1f} kN   室压: {data.get('Pc', 0) / 1e6:.2f} MPa   "
                f"混合比: {data.get('mr', 0):.2f}",
                f" 比冲: {data.get('Isp', 0):.1f} s   喉部直径: {data.get('Dt', 0) * 1000:.1f} mm   "
                f"面积比: {data.get('ar_e', 0):.1f}",
                f" 通道数: {data.get('N', 0)}   壁厚: {data.get('t_wall', 0) * 1000:.1f} mm   "
                f"冷却出口: {data.get('T_out', 0):.0f} K",
                f" 壁面热流: {data.get('q_wall', 0) / 1e6:.1f} MW/m²   "
                f"压降: {data.get('dp', 0) / 1e6:.1f} kPa   "
                f"热壁温度: {data.get('T_wall_est', 0):.0f} K",
            ]
            if cooling:
                lines.append(
                    f" 冷却: Re={cooling.get('Re', 0):.0f}  v={cooling.get('v_actual', 0):.1f} m/s  "
                    f"h_cool={cooling.get('h_conv', 0) / 1000:.1f} kW/(m²·K)  "
                    f"h_gas={cooling.get('h_gas', 0) / 1000:.1f} kW/(m²·K)")
            self.summary_text.insert(tk.END, "\n".join(lines))
        self.summary_text.config(state=tk.DISABLED)

    def update_progress(self, pct, msg=""):
        self.queue_ui(self._update_progress, pct, msg)

    def _update_progress(self, pct, msg=""):
        if self._closed:
            return
        self.progress["value"] = pct
        self.progress_label.config(text=f"{pct:.1f}%")
        if msg:
            self.progress_step.config(text=msg)
            if pct < 100:
                self.status.config(text=msg)
        elif pct >= 100:
            self.status.config(text="完成")
            self.progress_step.config(text="")

    # ------------------------------------------------------------------
    # 校验工具
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_bool(value, default=False):
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in ("true", "1", "yes", "y", "是")
        if isinstance(value, (int, float)):
            return value != 0
        return default

    @staticmethod
    def _validate_positive_float(value):
        if value == "":
            return True
        try:
            return float(value) > 0
        except ValueError:
            return False

    @staticmethod
    def _validate_positive_int(value):
        if value == "":
            return True
        try:
            return int(value) > 0
        except ValueError:
            return False

    @staticmethod
    def _validate_pattern(value):
        if value == "":
            return True
        try:
            parts = value.lower().split("x")
            return all(part.isdigit() and int(part) >= 0 for part in parts) and len(parts) >= 1
        except Exception:
            return False

    def _entry_value(self, entry, default, cast=float):
        try:
            text = entry.get().strip()
            if not text:
                return default
            return cast(float(text)) if cast is int else cast(text)
        except Exception:
            return default

    # ------------------------------------------------------------------
    # 预设
    # ------------------------------------------------------------------
    def load_preset(self, preset_name):
        if preset_name == "自定义...":
            self.load_custom_preset()
            return
        preset = self.PRESETS.get(preset_name, self.PRESETS["热试车默认"])
        self._apply_preset_dict(preset)
        self.preset_var.set(preset_name)
        self.log(f"预设已加载: {preset_name}")

    def _apply_preset_dict(self, preset):
        mapping = {
            "thrust": self.thrust_entry, "pc": self.pc_entry, "mr": self.mr_entry,
            "sf": self.sf_entry, "channel_factor": self.channel_factor_entry,
            "coils": self.coils_entry, "pipe_length": self.pipe_length_entry,
            "N_init": self.N_entry, "v_design": self.v_design_entry,
            "liner": self.liner_entry, "layer_height": self.layer_height_entry,
            "overhang": self.overhang_entry, "machining": self.machining_entry,
            "pipe_factor": self.pipe_factor_entry, "pipe_inner": self.pipe_inner_entry,
            "inj_radius": self.inj_radius_entry, "inj_thick": self.inj_thick_entry,
            "hole_radius": self.hole_radius_entry, "segments": self.segments_entry,
        }
        for key, entry in mapping.items():
            if key in preset:
                entry.delete(0, tk.END)
                entry.insert(0, str(preset[key]))
        if "hole_pattern" in preset:
            self.hole_pattern_entry.delete(0, tk.END)
            self.hole_pattern_entry.insert(0, str(preset["hole_pattern"]))
        var_mapping = {
            "material": self.mat_var, "coolant": self.coolant_var,
            "nozzle": self.nozzle_var, "channel_shape": self.channel_shape_var,
            "multi_material": self.multi_material_var, "fuel": self.fuel_type_var,
            "oxidizer": self.oxidizer_type_var,
            "inner_material": self.inner_material_var,
            "outer_material": self.outer_material_var,
            "precision": self.precision_var, "sea_level": self.sea_level_var,
            "heat_treatment": self.heat_treatment_var,
        }
        for key, var in var_mapping.items():
            if key not in preset:
                continue
            value = preset[key]
            if isinstance(var, tk.BooleanVar):
                var.set(self._parse_bool(value))
            else:
                var.set(str(value))
        bool_mapping = {
            "add_support": self.add_support_var, "add_flanges": self.add_flanges_var,
            "add_igniter": self.add_igniter_var, "add_sensor": self.add_sensor_var,
            "add_seal": self.add_seal_var, "merge_injector": self.merge_injector_var,
        }
        for key, var in bool_mapping.items():
            if key in preset:
                var.set(self._parse_bool(preset[key]))
        if "material" in preset and preset["material"] in MATERIALS:
            self.mat_var.set(preset["material"])

    def load_custom_preset(self):
        path = filedialog.askopenfilename(
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
            title="加载自定义预设")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise ValueError("预设文件格式错误")
            self._apply_preset_dict(data)
            self.preset_var.set("自定义...")
            self.log(f"自定义预设已加载: {os.path.basename(path)}")
        except Exception as exc:
            self.log(f"加载预设失败: {exc}", level="ERROR")
            messagebox.showerror("错误", f"加载预设失败: {exc}")

    def save_current_preset(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".json", filetypes=[("JSON files", "*.json")],
            title="保存预设")
        if not path:
            return
        try:
            state = self._collect_ui_state()
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(state, handle, ensure_ascii=False, indent=2)
            self.log(f"预设已保存: {os.path.basename(path)}")
            messagebox.showinfo("成功", f"预设已保存至\n{path}")
        except Exception as exc:
            self.log(f"保存预设失败: {exc}", level="ERROR")
            messagebox.showerror("错误", f"保存预设失败: {exc}")

    def reset_defaults(self):
        self.load_preset("热试车默认")

    def _collect_ui_state(self):
        state = {}
        for name in self.ENTRY_FIELDS:
            widget = getattr(self, name, None)
            if widget is not None:
                try:
                    state[name] = widget.get()
                except Exception:
                    pass
        for name in self.VAR_FIELDS:
            var = getattr(self, name, None)
            if var is not None:
                try:
                    state[name] = var.get()
                except Exception:
                    pass
        return state

    def _apply_ui_state(self, state):
        if not isinstance(state, dict):
            return
        for name in self.ENTRY_FIELDS:
            widget = getattr(self, name, None)
            if widget is None or name not in state:
                continue
            try:
                widget.delete(0, tk.END)
                widget.insert(0, str(state[name]))
            except Exception:
                continue
        for name in self.VAR_FIELDS:
            var = getattr(self, name, None)
            if var is None or name not in state:
                continue
            value = state[name]
            try:
                if isinstance(var, tk.BooleanVar):
                    var.set(self._parse_bool(value))
                else:
                    var.set(str(value))
            except Exception:
                continue
        # 材料可能来自项目内嵌自定义规格
        material = str(state.get("mat_var", ""))
        if material and material not in MATERIALS and material != "自动推荐":
            self.mat_var.set("自动推荐")

    # ------------------------------------------------------------------
    # 材料与参数收集
    # ------------------------------------------------------------------
    def _resolve_material(self):
        material = self.mat_var.get()
        if material == "自动推荐" or material not in MATERIALS:
            return "Inconel718_HT"
        return material

    def quick_estimate(self):
        try:
            thrust = float(self.thrust_entry.get()) * 1000.0
            if thrust <= 0:
                raise ValueError("推力必须大于 0")
            pc = float(self.pc_entry.get()) * 1e6
            mr = float(self.mr_entry.get())
            if pc <= 0 or mr <= 0:
                raise ValueError("室压与混合比必须大于 0")
        except ValueError as exc:
            messagebox.showerror("参数错误", f"请检查输入: {exc}")
            return
        material = self._resolve_material()
        coolant = self.coolant_var.get()
        try:
            chamber = design_chamber(
                pc, thrust, mr, sea_level=self.sea_level_var.get(),
                nozzle_type=self.nozzle_var.get(),
                fuel_type=self.fuel_type_var.get(),
                oxidizer_type=self.oxidizer_type_var.get())
            print_settings = {"liner_thickness": self._liner_thickness()}
            cooling = design_cooling(chamber, material, coolant=coolant,
                                     N_init=self._int_value(self.N_entry, 120),
                                     coils=self._int_value(self.coils_entry, 2),
                                     v_design=self._float_value(self.v_design_entry, 10.0),
                                     print_settings=print_settings)
            summary = (
                f"快速估算\n\n"
                f"燃料/氧化剂: {self.fuel_type_var.get()} / {self.oxidizer_type_var.get()}\n"
                f"冷却剂: {coolant}    材料: {MATERIALS.get(material, {}).get('name', material)}\n"
                f"燃烧温度: {chamber['Tc']:.0f} K   比热比: {chamber['k']:.3f}\n"
                f"特征速度: {chamber['c_star']:.1f} m/s\n"
                f"比冲: {chamber['Isp']:.1f} s\n"
                f"喉部直径: {chamber['Dt'] * 1000:.1f} mm    面积比: {chamber['ar_e']:.1f}\n"
                f"冷却通道: {cooling['N']} × "
                f"{cooling['h'] * 1000:.2f}×{cooling['w'] * 1000:.2f} mm\n"
                f"热壁温度: {cooling['T_wall_est']:.0f} K    "
                f"冷却压降: {cooling['dp_MPa'] * 1000:.1f} kPa")
            if chamber.get("chem_warning"):
                summary += f"\n\n{chamber['chem_warning']}"
            if cooling.get("warnings"):
                summary += "\n\n" + "\n".join(cooling["warnings"][:3])
            messagebox.showinfo("快速估算", summary)
            self.log(f"估算: Isp={chamber['Isp']:.1f}s, "
                     f"热壁={cooling['T_wall_est']:.0f}K, "
                     f"压降={cooling['dp_MPa'] * 1000:.0f}kPa")
        except Exception as exc:
            self.log(f"估算失败: {exc}", level="ERROR")
            messagebox.showerror("估算失败", str(exc))

    def _float_value(self, entry, default):
        try:
            text = entry.get().strip()
            return float(text) if text else float(default)
        except Exception:
            return float(default)

    def _int_value(self, entry, default):
        try:
            text = entry.get().strip()
            return int(float(text)) if text else int(default)
        except Exception:
            return int(default)

    def _liner_thickness(self):
        """内衬厚度，单位 m。"""
        value = self._float_value(self.liner_entry, DEFAULT_LINER_THICKNESS * 1000.0)
        return max(value / 1000.0, 0.0004)

    # ------------------------------------------------------------------
    # 开始设计
    # ------------------------------------------------------------------
    def start(self):
        if self.design_running:
            messagebox.showinfo("提示", "设计正在进行中，请先等待完成或取消")
            return
        try:
            thrust = float(self.thrust_entry.get()) * 1000.0
            if thrust <= 0:
                raise ValueError("推力必须大于 0")
            pc = float(self.pc_entry.get()) * 1e6
            mr = float(self.mr_entry.get())
            if pc <= 0 or mr <= 0:
                raise ValueError("室压与混合比必须大于 0")
        except ValueError as exc:
            messagebox.showerror("参数错误", f"请检查输入: {exc}")
            return

        try:
            user_params = {
                "sf": self._float_value(self.sf_entry, DEFAULT_SAFETY_FACTOR),
                "channel_radius_factor": self._float_value(self.channel_factor_entry, 0.8),
                "pipe_radius_factor": self._float_value(self.pipe_factor_entry, 0.6),
                "pipe_inner_radius_factor": self._float_value(self.pipe_inner_entry, 0.5),
                "pipe_length": self._float_value(self.pipe_length_entry, 0.10),
                "injector_radius_frac": self._float_value(self.inj_radius_entry, 0.9),
                "injector_thick": self._float_value(self.inj_thick_entry, 0.005),
                "hole_radius": self._float_value(self.hole_radius_entry, 0.0015),
                "hole_pattern": "".join(self.hole_pattern_entry.get().split()),
                "segments_per_turn": self._int_value(self.segments_entry, 30),
                "N_init": self._int_value(self.N_entry, 120),
                "coils": self._int_value(self.coils_entry, 4),
                "v_design": self._float_value(self.v_design_entry, 10.0),
                "add_flanges": self.add_flanges_var.get(),
                "add_igniter": self.add_igniter_var.get(),
                "add_sensor": self.add_sensor_var.get(),
                "add_seal": self.add_seal_var.get(),
                "merge_injector": self.merge_injector_var.get(),
                "multi_material": self.multi_material_var.get(),
            }
        except Exception as exc:
            messagebox.showerror("参数错误", f"请检查输入: {exc}")
            return

        pattern = user_params.get("hole_pattern", "")
        if pattern:
            parts = pattern.lower().split("x")
            if not parts or not all(part.isdigit() and int(part) >= 0 for part in parts):
                messagebox.showerror("参数错误",
                                     "孔分布格式错误，应为“数字x数字x...”，例如 1x6x12")
                return

        try:
            print_settings = {
                "layer_height": self._float_value(self.layer_height_entry, 40.0) / 1000.0,
                "overhang_angle": self._float_value(self.overhang_entry,
                                                    DEFAULT_OVERHANG_ANGLE),
                "machining_allowance": self._float_value(self.machining_entry,
                                                         DEFAULT_MACHINING_ALLOWANCE * 1000.0) / 1000.0,
                "add_support": self.add_support_var.get(),
                "heat_treatment": self.heat_treatment_var.get(),
                "channel_shape": self.channel_shape_var.get(),
                "liner_thickness": self._liner_thickness(),
            }
        except Exception as exc:
            messagebox.showerror("参数错误", f"请检查制造参数: {exc}")
            return

        coils = user_params["coils"]
        segments = user_params["segments_per_turn"]
        if coils * segments > 600:
            if not messagebox.askyesno(
                    "性能警告",
                    f"螺旋参数 圈数×分段数 = {coils * segments} 较大，"
                    f"几何生成可能较慢。是否继续？"):
                return

        self.last_full_params = self._collect_ui_state()
        self.last_full_params["pc"] = self.pc_entry.get()
        self.last_full_params["mr"] = self.mr_entry.get()

        self._set_inputs_state(tk.DISABLED)
        self.btn.config(state=tk.DISABLED)
        self.quick_btn.config(state=tk.DISABLED)
        self.scan_btn.config(state=tk.DISABLED)
        self.cancel_btn.config(state=tk.NORMAL)
        self.preview_btn.config(state=tk.DISABLED)
        self.export_stl_btn.config(state=tk.DISABLED)
        self.export_glb_btn.config(state=tk.DISABLED)
        self.export_report_btn.config(state=tk.DISABLED)
        self.iterate_btn.config(state=tk.DISABLED)
        self.progress.configure(style="TProgressbar")
        self.progress["value"] = 0
        self.progress_label.config(text="0%")
        self.status.config(text="设计中...")
        self._set_sys("运行中", COLORS["accent"])
        self.summary_text.config(state=tk.NORMAL)
        self.summary_text.delete("1.0", tk.END)
        self.summary_text.config(state=tk.DISABLED)
        self.chamber_mesh = None
        self.injector_mesh = None

        self.design_running = True
        self.cancel_event.clear()
        self.design_thread = threading.Thread(
            target=self.run_design,
            args=(thrust, self._resolve_material(), self.precision_var.get(),
                  self.coolant_var.get(), self.nozzle_var.get(),
                  self.sea_level_var.get(), pc, mr, user_params, print_settings,
                  self.fuel_type_var.get(), self.oxidizer_type_var.get(),
                  self.inner_material_var.get(), self.outer_material_var.get()),
            daemon=True)
        self.design_thread.start()

    def _set_inputs_state(self, state):
        def walk(widget):
            try:
                if isinstance(widget, (ttk.Entry, ttk.Button, ttk.OptionMenu,
                                       ttk.Radiobutton, ttk.Checkbutton,
                                       tk.Entry, tk.Button, tk.Checkbutton,
                                       tk.Radiobutton, ttk.Scale)):
                    widget.config(state=state)
            except Exception:
                pass
            try:
                children = widget.winfo_children()
            except Exception:
                children = []
            for child in children:
                walk(child)

        walk(self)
        if state == tk.DISABLED:
            self.config(menu=None)
            self.cancel_btn.config(state=tk.NORMAL)
        else:
            if self.main_menu is not None:
                self.config(menu=self.main_menu)
            self.cancel_btn.config(state=tk.DISABLED)

    def _refresh_action_states(self):
        """按当前是否有模型 / 结果刷新动作按钮，避免“空模型可导出”。"""
        has_mesh = self.chamber_mesh is not None and len(self.chamber_mesh.vertices) > 0
        has_result = self.design_result is not None
        state = tk.NORMAL if has_mesh else tk.DISABLED
        for button in (self.preview_btn, self.export_stl_btn, self.export_glb_btn):
            try:
                button.config(state=state)
            except Exception:
                pass
        try:
            self.export_report_btn.config(state=tk.NORMAL if has_result else tk.DISABLED)
            self.iterate_btn.config(
                state=tk.NORMAL if self.last_full_params else tk.DISABLED)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 设计线程
    # ------------------------------------------------------------------
    def run_design(self, thrust, material, precision, coolant, nozzle_type,
                   sea_level, pc, mr, user_params, print_settings,
                   fuel_type, oxidizer_type, inner_material, outer_material,
                   material_choice=None):
        try:
            self.log("设计启动...")
            material = material if material in MATERIALS else "Inconel718_HT"
            self.log(f"推进剂: {fuel_type} / {oxidizer_type}；材料: "
                     f"{MATERIALS.get(material, {}).get('name', material)}")
            if self._cancelled():
                raise RuntimeError("设计已取消")

            self.log("热力学计算...")
            chamber = design_chamber(
                pc, thrust, mr, sea_level=bool(sea_level),
                nozzle_type=nozzle_type, fuel_type=fuel_type,
                oxidizer_type=oxidizer_type)
            if chamber.get("chem_warning"):
                self.log(f"热力学警告: {chamber['chem_warning']}", level="WARNING")
            self.log(f"燃烧室: Tc={chamber['Tc']:.0f} K, Isp={chamber['Isp']:.1f} s, "
                     f"c*={chamber['c_star']:.1f} m/s, 面积比={chamber['ar_e']:.1f}")

            if self._cancelled():
                raise RuntimeError("设计已取消")
            self.log("冷却设计...")
            multi = bool(user_params.get("multi_material", False))
            liner_material = inner_material if multi else material
            cooling = design_cooling(
                chamber, material, coolant=coolant,
                N_init=user_params["N_init"], coils=user_params["coils"],
                v_design=user_params["v_design"],
                print_settings=print_settings,
                heat_load_factor=HEAT_LOAD_FACTOR,
                liner_material=liner_material)
            self.log(f"冷却: N={cooling['N']}, 通道 "
                     f"{cooling['h'] * 1000:.2f}×{cooling['w'] * 1000:.2f} mm, "
                     f"流速 {cooling['v_actual']:.1f} m/s")
            self.log(f"热壁温度 {cooling['T_wall_est']:.0f} K, "
                     f"冷却压降 {cooling['dp_MPa'] * 1000:.1f} kPa, "
                     f"Re={cooling['Re']:.0f}")
            for warning in cooling.get("warnings", []):
                self.log(str(warning), level="WARNING")

            if self._cancelled():
                raise RuntimeError("设计已取消")
            self.log("壁厚计算...")
            if user_params.get("multi_material", False):
                t_wall = multi_material_design(chamber, inner_material,
                                               outer_material, SF=user_params["sf"])
                t_wall_total = t_wall["total"]
                self.log(f"多材料壁厚: 内层 {t_wall['inner'] * 1000:.2f} mm, "
                         f"外层 {t_wall['outer'] * 1000:.2f} mm, "
                         f"总厚 {t_wall_total * 1000:.2f} mm")
            else:
                t_wall = thickness_design(chamber, material, SF=user_params["sf"],
                                          T_wall=min(cooling["T_wall_est"], 900.0))
                t_wall_total = t_wall["cylindrical"]
                self.log(f"壁厚: 圆柱段 {t_wall['cylindrical'] * 1000:.2f} mm, "
                         f"喉部 {t_wall['throat'] * 1000:.2f} mm")

            if self._cancelled():
                raise RuntimeError("设计已取消")
            self.log("几何生成...")

            def progress_callback(pct, msg=""):
                if self._cancelled():
                    raise RuntimeError("设计已取消")
                self.update_progress(pct, msg)
                if msg:
                    self.log(msg, level="WARNING")

            res = self.PRECISION_RES.get(str(precision), 60)
            params = {"chamber": chamber, "t_wall": t_wall, "cooling": cooling}
            chamber_mesh, injector_mesh, print_warnings = build_engine(
                params, progress_cb=progress_callback, res=res,
                user_params=user_params, print_settings=print_settings,
                cancel_flag=self.cancel_event)

            if self._cancelled():
                raise RuntimeError("设计已取消")
            self.log("几何生成完成")

            self.chamber_mesh = chamber_mesh
            self.injector_mesh = injector_mesh
            self.last_design = {
                "chamber": chamber, "cooling": cooling, "t_wall": t_wall,
                "user_params": user_params, "print_settings": print_settings,
                "material": material, "material_choice": material_choice,
                "liner_material": liner_material,
            }
            self.design_result = dict(chamber)
            self.design_result.update({
                "thrust": thrust,
                "t_wall": t_wall_total,
                "N": cooling["N"],
                "T_out": cooling["T_out"],
                "q_wall": cooling["q_wall"],
                "dp": cooling["dp"],
                "dp_MPa": cooling["dp_MPa"],
                "T_wall_est": cooling["T_wall_est"],
                "T_wall_gas": cooling.get("T_wall_gas", cooling["T_wall_est"]),
                "T_wall_cool": cooling.get("T_wall_cool", cooling["T_in"]),
                "t_liner": cooling.get("t_liner", 0.0015),
                "liner_material": cooling.get("liner_material", ""),
                "fuel": fuel_type, "oxidizer": oxidizer_type,
                "material": material,
                "warnings": list(cooling.get("warnings", [])) + list(print_warnings),
            })
            self.update_summary(self.design_result)
            if print_warnings:
                self.log("打印性提示: " + "; ".join(print_warnings), level="WARNING")
            self.queue_ui(self._refresh_action_states)
            self.queue_ui(lambda: self.status.config(text="设计完成，可预览或导出"))
            self.queue_ui(lambda: self._set_sys("就绪", COLORS["success"]))
        except Exception as exc:
            if "取消" in str(exc):
                self.log("设计已取消", level="WARNING")
                self.queue_ui(lambda: self.status.config(text="已取消"))
                self.queue_ui(lambda: self._set_sys("已取消", COLORS["warning"]))
            else:
                self.log(f"错误: {exc}\n{traceback.format_exc()}", level="ERROR")
                self.queue_ui(lambda: self.status.config(text=f"错误: {exc}"))
                self.queue_ui(lambda: self._set_sys("错误", COLORS["error"]))
                self.queue_ui(lambda: messagebox.showerror("设计出错", str(exc)))
        finally:
            self.cancel_event.clear()
            self.queue_ui(lambda: self._set_inputs_state(tk.NORMAL))
            self.queue_ui(lambda: self.btn.config(state=tk.NORMAL))
            self.queue_ui(lambda: self.quick_btn.config(state=tk.NORMAL))
            self.queue_ui(lambda: self.scan_btn.config(state=tk.NORMAL))
            self.queue_ui(lambda: self.cancel_btn.config(state=tk.DISABLED))
            self.queue_ui(lambda: self.progress.configure(style="TProgressbar"))
            self.queue_ui(self._refresh_action_states)
            self.design_running = False

    def _cancelled(self):
        return self.cancel_event.is_set()

    def cancel_design(self):
        if self.design_running:
            self.cancel_event.set()
            self.log("正在取消，请稍候...", level="WARNING")
            self.status.config(text="正在取消...")
            self.cancel_btn.config(state=tk.DISABLED)
            self.progress.configure(style="Red.Horizontal.TProgressbar")

    def iterate_design(self):
        if not self.last_full_params:
            messagebox.showinfo("提示", "尚无上次设计记录")
            return
        self._apply_ui_state(self.last_full_params)
        self._refresh_material_menu(self.mat_var.get())
        self.log("已恢复上次设计参数，可微调后重新设计")
        messagebox.showinfo("设计迭代", "已恢复上次设计参数，请调整后点击“开始设计”")

    # ------------------------------------------------------------------
    # 预览与导出
    # ------------------------------------------------------------------
    def preview_3d(self):
        if self.chamber_mesh is None:
            messagebox.showinfo("提示", "请先完成设计")
            return
        Preview3DWindow(self, self.chamber_mesh)

    def export_stl(self):
        if self.chamber_mesh is None:
            messagebox.showinfo("提示", "请先完成设计")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".stl",
            filetypes=[("STL files", "*.stl"), ("OBJ files", "*.obj"),
                       ("PLY files", "*.ply")],
            title="保存腔体 STL")
        if not path:
            self.log("保存已取消")
            return
        base, extension = os.path.splitext(path)
        allowance = self._float_value(self.machining_entry,
                                      DEFAULT_MACHINING_ALLOWANCE * 1000.0) / 1000.0
        try:
            export_for_printing(self.chamber_mesh, path, allowance)
            self.log(f"腔体已保存: {os.path.basename(path)}")
            if (self.injector_mesh is not None and
                    len(self.injector_mesh.vertices) > 0):
                injector_path = f"{base}_injector{extension}"
                export_for_printing(self.injector_mesh, injector_path, allowance)
                self.log(f"喷注器已保存: {os.path.basename(injector_path)}")
            else:
                self.log("喷注器已合并或不存在")
            self.status.config(text="保存完成")
            messagebox.showinfo("完成", "STL 文件已保存")
        except Exception as exc:
            self.log(f"导出 STL 失败: {exc}", level="ERROR")
            messagebox.showerror("导出失败", str(exc))

    def export_glb(self):
        if self.chamber_mesh is None:
            messagebox.showinfo("提示", "请先完成设计")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".glb", filetypes=[("GLB files", "*.glb")],
            title="导出 GLB 模型")
        if not path:
            self.log("保存已取消")
            return
        try:
            export_glb(self.chamber_mesh, path)
            self.log(f"GLB 已保存: {os.path.basename(path)}")
            messagebox.showinfo("完成", "GLB 文件已保存")
        except Exception as exc:
            self.log(f"导出 GLB 失败: {exc}", level="ERROR")
            messagebox.showerror("导出失败", str(exc))

    def export_report(self):
        if not self.design_result:
            messagebox.showinfo("提示", "尚无设计结果")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Text files", "*.txt"), ("Markdown", "*.md"),
                       ("HTML", "*.html")],
            title="导出设计报告")
        if not path:
            return
        try:
            extension = os.path.splitext(path)[1].lower()
            if extension == ".md":
                content = self._generate_markdown_report()
            elif extension == ".html":
                content = self._generate_html_report()
            else:
                content = self._generate_text_report()
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
            self.log(f"报告已导出: {os.path.basename(path)}")
            messagebox.showinfo("成功", f"报告已导出至\n{path}")
        except Exception as exc:
            self.log(f"导出报告失败: {exc}", level="ERROR")
            messagebox.showerror("错误", f"导出失败: {exc}")

    def _report_rows(self):
        result = self.design_result or {}
        cooling = (self.last_design or {}).get("cooling", {})
        material_name = MATERIALS.get(result.get("material", ""), {}).get("name", "—")
        rows = [
            ("燃料 / 氧化剂", f"{result.get('fuel', '甲烷')} / {result.get('oxidizer', '液氧')}"),
            ("材料", material_name),
            ("推力", f"{result.get('thrust', 0) / 1000:.2f} kN"),
            ("室压", f"{result.get('Pc', 0) / 1e6:.2f} MPa"),
            ("混合比", f"{result.get('mr', 0):.2f}"),
            ("燃烧温度", f"{result.get('Tc', 0):.0f} K"),
            ("比热比", f"{result.get('k', 0):.3f}"),
            ("特征速度 c*", f"{result.get('c_star', 0):.1f} m/s"),
            ("比冲", f"{result.get('Isp', 0):.1f} s"),
            ("推力系数", f"{result.get('Cf', 0):.3f}"),
            ("喉部直径", f"{result.get('Dt', 0) * 1000:.1f} mm"),
            ("出口直径", f"{result.get('De', 0) * 1000:.1f} mm"),
            ("面积比", f"{result.get('ar_e', 0):.2f}"),
            ("推力室长度", f"{result.get('L_total', 0) * 1000:.1f} mm"),
            ("L*（实际/目标）",
             f"{result.get('L_star_actual', 0):.3f} / {result.get('L_star_target', 0):.3f} m"),
            ("通道数", f"{result.get('N', 0)}"),
            ("螺旋圈数", f"{cooling.get('coils', 0)}"),
            ("冷却通道", f"{cooling.get('h', 0) * 1000:.2f} × "
                          f"{cooling.get('w', 0) * 1000:.2f} mm"),
            ("冷却剂流量", f"{cooling.get('m_dot_cool', 0):.2f} kg/s"),
            ("冷却流速", f"{cooling.get('v_actual', 0):.1f} m/s"),
            ("冷却出口温度", f"{result.get('T_out', 0):.0f} K"),
            ("热壁温度", f"{result.get('T_wall_est', 0):.0f} K"),
            ("壁面热流", f"{result.get('q_wall', 0) / 1e6:.2f} MW/m²"),
            ("冷却压降", f"{result.get('dp', 0) / 1e6:.3f} MPa"),
            ("壁厚（圆柱段）", f"{result.get('t_wall', 0) * 1000:.2f} mm"),
        ]
        return rows

    def _generate_text_report(self):
        lines = [
            "=" * 62,
            "           火箭发动机设计报告",
            f"           生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f"           软件版本: v{APP_VERSION}",
            "=" * 62,
        ]
        for label, value in self._report_rows():
            lines.append(f"{label:<16}: {value}")
        warnings = (self.design_result or {}).get("warnings") or []
        if warnings:
            lines.append("-" * 62)
            lines.append("告警：")
            for warning in warnings:
                lines.append(f"  - {warning}")
        lines.append("=" * 62)
        return "\n".join(lines) + "\n"

    def _generate_markdown_report(self):
        lines = [
            "# 火箭发动机设计报告",
            "",
            f"**生成时间**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  ",
            f"**软件版本**: v{APP_VERSION}",
            "",
            "| 参数 | 值 |",
            "|------|------|",
        ]
        for label, value in self._report_rows():
            lines.append(f"| {label} | {value} |")
        warnings = (self.design_result or {}).get("warnings") or []
        if warnings:
            lines.extend(["", "## 告警", ""])
            lines.extend(f"- {warning}" for warning in warnings)
        return "\n".join(lines) + "\n"

    def _generate_html_report(self):
        rows = "\n".join(
            f"<tr><td>{label}</td><td>{value}</td></tr>"
            for label, value in self._report_rows())
        warnings = (self.design_result or {}).get("warnings") or []
        warning_html = ""
        if warnings:
            warning_html = "<h2>告警</h2><ul>" + "".join(
                f"<li>{warning}</li>" for warning in warnings) + "</ul>"
        return f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>火箭发动机设计报告</title></head>
<body style="background:#08070D;color:#ECEAF5;font-family:Consolas,monospace;padding:30px;">
<h1 style="color:#A678FF;">火箭发动机设计报告</h1>
<p><b>生成时间:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} &nbsp;
<b>软件版本:</b> v{APP_VERSION}</p>
<table border="1" style="border-color:#2B2440;border-collapse:collapse;width:100%;">
<tr style="background:#15121F;color:#C4A3FF;"><th>参数</th><th>值</th></tr>
{rows}
</table>
{warning_html}
</body></html>
"""

    # ------------------------------------------------------------------
    # 项目文件
    # ------------------------------------------------------------------
    def save_project(self):
        if self.chamber_mesh is None or self.last_design is None:
            messagebox.showinfo("提示", "请先完成设计")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".rde",
            filetypes=[("Rocket Design Project", "*.rde")],
            title="保存项目")
        if not path:
            return
        try:
            material = self.last_design.get("material", "Inconel718_HT")
            material_spec = self.custom_materials.get(material)
            params = {
                "schema": 2,
                "app_version": APP_VERSION,
                "design": self.design_result or {},
                "chamber": self.last_design.get("chamber", {}),
                "cooling": self.last_design.get("cooling", {}),
                "t_wall": self.last_design.get("t_wall", {}),
                "user_params": self.last_design.get("user_params", {}),
                "print_settings": self.last_design.get("print_settings", {}),
                "material": material,
                "material_spec": material_spec,
                "ui": self._collect_ui_state(),
            }
            save_project_file(params, self.chamber_mesh, path,
                              injector_mesh=self.injector_mesh)
            self.current_project_path = path
            self.log(f"项目已保存: {os.path.basename(path)}")
            messagebox.showinfo("成功", "项目已保存")
        except Exception as exc:
            self.log(f"保存项目失败: {exc}", level="ERROR")
            messagebox.showerror("错误", f"保存项目失败: {exc}")

    def open_project(self):
        path = filedialog.askopenfilename(
            filetypes=[("Rocket Design Project", "*.rde"),
                       ("All files", "*.*")],
            title="打开项目")
        if not path:
            return
        try:
            params, mesh, injector_mesh = load_project_file(path)
            if not isinstance(params, dict):
                raise ValueError("项目参数损坏")
            # 恢复项目内嵌的自定义材料
            spec = params.get("material_spec")
            material = str(params.get("material", "Inconel718_HT"))
            if isinstance(spec, dict):
                try:
                    self._register_custom_material(material, spec)
                    self._save_custom_materials()
                except Exception:
                    pass
            if material not in MATERIALS and material != "自动推荐":
                available = [key for key in MATERIALS.keys() if not key.startswith("自定义")]
                choice = simpledialog.askstring(
                    "材料不存在",
                    f"项目使用的材料 '{material}' 不在当前数据库中。\n"
                    f"请选择替代材料（例如 {', '.join(available[:4])}）:",
                    initialvalue="Inconel718_HT", parent=self)
                if choice is None:
                    return
                material = choice if choice in MATERIALS else "Inconel718_HT"

            self.chamber_mesh = mesh
            self.injector_mesh = injector_mesh
            self._apply_ui_state(params.get("ui", {}))
            if material in MATERIALS:
                self._refresh_material_menu(material)
                self.mat_var.set(material)
            self._refresh_action_states()

            chamber = params.get("chamber") or {}
            cooling = params.get("cooling") or {}
            t_wall = params.get("t_wall") or {}
            design = params.get("design") or {}
            if not design and chamber:
                design = dict(chamber)
                design.update({
                    "thrust": 0.0, "t_wall": t_wall.get("total", t_wall.get("cylindrical", 0.0)),
                    "N": cooling.get("N", 0), "T_out": cooling.get("T_out", 0.0),
                    "q_wall": cooling.get("q_wall", 0.0), "dp": cooling.get("dp", 0.0),
                    "T_wall_est": cooling.get("T_wall_est", 0.0),
                    "T_wall_gas": cooling.get("T_wall_gas", 0.0),
                    "T_wall_cool": cooling.get("T_wall_cool", 0.0),
                })
            if design:
                design.setdefault("T_wall_gas", cooling.get("T_wall_gas", 0.0))
                design.setdefault("T_wall_cool", cooling.get("T_wall_cool", 0.0))
                self.design_result = design
                self.last_design = {
                    "chamber": chamber, "cooling": cooling, "t_wall": t_wall,
                    "user_params": params.get("user_params", {}),
                    "print_settings": params.get("print_settings", {}),
                    "material": material,
                    "material_choice": material,
                    "liner_material": cooling.get("liner_material_key") or material,
                }
                self.update_summary(design)
                self._refresh_action_states()
            self.current_project_path = path
            self.log(f"项目已加载: {os.path.basename(path)}")
            messagebox.showinfo("成功", "项目已加载")
        except Exception as exc:
            self.log(f"打开项目失败: {exc}", level="ERROR")
            messagebox.showerror("错误", f"打开项目失败: {exc}")

    # ------------------------------------------------------------------
    # 参数扫描
    # ------------------------------------------------------------------
    def start_scan(self):
        try:
            thrust = float(self.thrust_entry.get()) * 1000.0
            if thrust <= 0:
                raise ValueError("推力必须大于 0")
        except ValueError:
            messagebox.showerror("参数错误", "推力必须为正数")
            return
        if self.design_running:
            messagebox.showinfo("提示", "设计正在进行中")
            return

        pc_min = simpledialog.askfloat("扫描参数", "室压最小值 (MPa):", initialvalue=4.0,
                                       minvalue=0.1, maxvalue=50.0, parent=self)
        if pc_min is None:
            return
        pc_max = simpledialog.askfloat("扫描参数", "室压最大值 (MPa):", initialvalue=10.0,
                                       minvalue=0.1, maxvalue=50.0, parent=self)
        if pc_max is None:
            return
        mr_min = simpledialog.askfloat("扫描参数", "混合比最小值:", initialvalue=2.8,
                                       minvalue=0.2, maxvalue=20.0, parent=self)
        if mr_min is None:
            return
        mr_max = simpledialog.askfloat("扫描参数", "混合比最大值:", initialvalue=4.0,
                                       minvalue=0.2, maxvalue=20.0, parent=self)
        if mr_max is None:
            return
        steps = simpledialog.askinteger("扫描参数", "每维步数:", initialvalue=8,
                                        minvalue=2, maxvalue=20, parent=self)
        if steps is None:
            return
        if pc_max <= pc_min or mr_max <= mr_min:
            messagebox.showerror("参数错误", "最大值必须大于最小值")
            return

        material = self._resolve_material()
        coolant = self.coolant_var.get()
        fuel = self.fuel_type_var.get()
        oxidizer = self.oxidizer_type_var.get()
        sea_level = self.sea_level_var.get()
        nozzle = self.nozzle_var.get()

        self.log(f"开始参数扫描: Pc {pc_min}-{pc_max} MPa, "
                 f"MR {mr_min}-{mr_max}, {steps}×{steps}")
        self.status.config(text="参数扫描中...")
        self.btn.config(state=tk.DISABLED)
        self.scan_btn.config(state=tk.DISABLED)
        self.progress["value"] = 0

        def scan_worker():
            try:
                param_ranges = {"Pc": (pc_min * 1e6, pc_max * 1e6),
                                "mr": (mr_min, mr_max)}
                last = [0.0]

                def progress_cb(pct):
                    if pct - last[0] >= 2.0 or pct >= 100.0:
                        last[0] = pct
                        self.queue_ui(self.progress.configure, value=pct)
                        self.queue_ui(self.progress_label.config,
                                      text=f"{pct:.1f}%")

                results = parameter_scan(
                    thrust, param_ranges, steps, callback=progress_cb,
                    fuel_type=fuel, oxidizer_type=oxidizer,
                    material=material, coolant=coolant,
                    sea_level=sea_level, nozzle_type=nozzle)
                self.scan_results = results
                self.queue_ui(self._show_scan_results, results)
                self.log(f"扫描完成，共 {len(results)} 个有效设计点")
            except Exception as exc:
                self.log(f"扫描失败: {exc}", level="ERROR")
                self.queue_ui(lambda: messagebox.showerror("扫描失败", str(exc)))
            finally:
                self.queue_ui(lambda: self.btn.config(state=tk.NORMAL))
                self.queue_ui(lambda: self.scan_btn.config(state=tk.NORMAL))
                self.queue_ui(lambda: self.status.config(text="扫描完成"))

        threading.Thread(target=scan_worker, daemon=True).start()

    def _show_scan_results(self, results):
        if not results:
            messagebox.showinfo("扫描结果", "没有有效的设计点")
            return
        window = tk.Toplevel(self)
        window.title("参数扫描结果")
        window.configure(bg=COLORS["bg_primary"])
        center_window(window, self, width=900, height=680)

        pc_values = [item["Pc"] for item in results]
        mr_values = [item["mr"] for item in results]
        isp_values = [item["Isp"] for item in results]
        wall_values = [item["t_wall"] for item in results]
        dp_values = [item["dp"] * 1000.0 for item in results]

        figure, axes = plt.subplots(2, 2, figsize=(9.2, 6.4))
        figure.patch.set_facecolor(COLORS["bg_primary"])
        scatter_specs = [
            (axes[0][0], isp_values, "viridis", "比冲 (s)"),
            (axes[0][1], wall_values, "plasma", "壁厚 (mm)"),
            (axes[1][0], dp_values, "coolwarm", "冷却压降 (kPa)"),
            (axes[1][1], [item["q_wall"] / 1e6 for item in results],
             "magma", "壁面热流 (MW/m²)"),
        ]
        for axis, values, cmap, title in scatter_specs:
            try:
                scatter = axis.scatter(pc_values, mr_values, c=values, cmap=cmap, s=60)
                axis.set_xlabel("室压 (MPa)")
                axis.set_ylabel("混合比")
                axis.set_title(title)
                figure.colorbar(scatter, ax=axis, fraction=0.046, pad=0.03)
            except Exception:
                continue
        figure.tight_layout()

        canvas = FigureCanvasTkAgg(figure, master=window)
        canvas.draw()
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        best = max(results, key=lambda item: item["Isp"])
        info = tk.Label(
            window,
            text=f"最佳设计点: Pc={best['Pc']:.2f} MPa, MR={best['mr']:.2f}, "
                 f"Isp={best['Isp']:.1f} s, 壁厚={best['t_wall']:.2f} mm, "
                 f"压降={best['dp'] * 1000:.0f} kPa",
            bg=COLORS["bg_primary"], fg=COLORS["accent"],
            font=(get_chinese_font_family(), 11, "bold"))
        info.pack(pady=(0, 4))

        button_row = tk.Frame(window, bg=COLORS["bg_primary"])
        button_row.pack(pady=(0, 10))

        def apply_best():
            self.pc_entry.delete(0, tk.END)
            self.pc_entry.insert(0, f"{best['Pc']:.2f}")
            self.mr_entry.delete(0, tk.END)
            self.mr_entry.insert(0, f"{best['mr']:.2f}")
            self.log(f"已应用扫描最佳点: Pc={best['Pc']:.2f} MPa, "
                     f"MR={best['mr']:.2f}")
            window.destroy()

        def export_csv():
            path = filedialog.asksaveasfilename(
                defaultextension=".csv",
                filetypes=[("CSV files", "*.csv")], title="导出扫描结果")
            if not path:
                return
            try:
                with open(path, "w", encoding="utf-8-sig") as handle:
                    handle.write("Pc_MPa,mr,Isp_s,Tc_K,Dt_mm,N,t_wall_mm,"
                                 "dp_MPa,q_wall_W_m2,T_out_K,ar_e\n")
                    for item in results:
                        handle.write(
                            f"{item['Pc']:.4f},{item['mr']:.4f},{item['Isp']:.3f},"
                            f"{item['Tc']:.2f},{item['Dt']:.3f},{item['N']},"
                            f"{item['t_wall']:.4f},{item['dp']:.5f},"
                            f"{item['q_wall']:.1f},{item['T_out']:.2f},{item['ar_e']:.3f}\n")
                self.log(f"扫描结果已导出: {os.path.basename(path)}")
            except Exception as exc:
                messagebox.showerror("导出失败", str(exc))

        tk.Button(button_row, text="应用最佳点", command=apply_best,
                  bg=COLORS["accent"], fg=COLORS["bg_primary"],
                  font=(get_chinese_font_family(), 10, "bold"),
                  relief=tk.FLAT, padx=14, pady=4,
                  cursor="hand2").pack(side=tk.LEFT, padx=4)
        tk.Button(button_row, text="导出 CSV", command=export_csv,
                  bg=COLORS["bg_secondary"], fg=COLORS["text_primary"],
                  font=(get_chinese_font_family(), 10), relief=tk.FLAT,
                  padx=12, pady=4, cursor="hand2").pack(side=tk.LEFT, padx=4)
        tk.Button(button_row, text="关闭", command=window.destroy,
                  bg=COLORS["bg_secondary"], fg=COLORS["text_secondary"],
                  font=(get_chinese_font_family(), 10), relief=tk.FLAT,
                  padx=12, pady=4, cursor="hand2").pack(side=tk.LEFT, padx=4)

        def on_close():
            try:
                plt.close(figure)
            except Exception:
                pass
            window.destroy()

        window.protocol("WM_DELETE_WINDOW", on_close)
        self.log(f"最佳设计点: Pc={best['Pc']:.2f} MPa, MR={best['mr']:.2f}, "
                 f"Isp={best['Isp']:.1f} s")

    # ------------------------------------------------------------------
    # 敏感度分析
    # ------------------------------------------------------------------
    def run_sensitivity(self):
        if self.design_running:
            messagebox.showinfo("提示", "设计正在进行中")
            return
        try:
            thrust = float(self.thrust_entry.get()) * 1000.0
            pc = float(self.pc_entry.get()) * 1e6
            mr = float(self.mr_entry.get())
            if thrust <= 0 or pc <= 0 or mr <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("参数错误", "请检查推力 / 室压 / 混合比")
            return

        self.log("运行敏感度分析...")
        self.status.config(text="敏感度分析中...")
        self.btn.config(state=tk.DISABLED)
        # Tk 变量只能在主线程读取（避免工作线程访问 tkinter）
        fuel_type = self.fuel_type_var.get()
        oxidizer_type = self.oxidizer_type_var.get()

        def worker():
            try:
                results = sensitivity_analysis(
                    thrust, pc, mr,
                    fuel_type=fuel_type,
                    oxidizer_type=oxidizer_type)
                self.queue_ui(self._show_sensitivity_results, results)
            except Exception as exc:
                self.log(f"敏感度分析失败: {exc}", level="ERROR")
                self.queue_ui(lambda: messagebox.showerror("错误", str(exc)))
            finally:
                self.queue_ui(lambda: self.btn.config(state=tk.NORMAL))
                self.queue_ui(lambda: self.status.config(text="就绪"))

        threading.Thread(target=worker, daemon=True).start()

    def _show_sensitivity_results(self, results):
        if not results:
            messagebox.showwarning("敏感度分析", "没有有效数据")
            return
        window = tk.Toplevel(self)
        window.title("敏感度分析结果")
        window.configure(bg=COLORS["bg_primary"])
        center_window(window, self, width=560, height=360)
        text = tk.Text(window, bg=COLORS["bg_secondary"], fg=COLORS["text_primary"],
                       font=("Consolas", 11), relief=tk.FLAT, bd=0,
                       padx=16, pady=12, wrap=tk.WORD)
        text.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)
        lines = ["敏感度分析结果（比冲对参数的敏感度，单位 s / %）", ""]
        for key, value in results.items():
            lines.append(
                f"{key}: 基准值 {value['base']:.4g}，基准比冲 {value['base_Isp']:.2f} s")
            lines.append(
                f"      敏感度 {value['sensitivity']:.3f} s/%，"
                f"比冲范围 {value['impact_range'][0]:.2f} – {value['impact_range'][1]:.2f} s")
        lines.append("")
        lines.append("说明：数值越大表示该参数对性能影响越显著。")
        text.insert("1.0", "\n".join(lines))
        text.config(state=tk.DISABLED)
        tk.Button(window, text="关闭", command=window.destroy,
                  bg=COLORS["accent"], fg=COLORS["bg_primary"],
                  font=(get_chinese_font_family(), 10, "bold"),
                  relief=tk.FLAT, padx=16, pady=4).pack(pady=(0, 12))
        self.log("敏感度分析完成")

    # ------------------------------------------------------------------
    # 性能曲线
    # ------------------------------------------------------------------
    def show_performance_curves(self):
        if not self.design_result:
            messagebox.showinfo("提示", "请先完成设计")
            return
        try:
            curves = performance_curves(self.design_result)
            altitudes = [item["altitude"] / 1000.0 for item in curves]
            isp_values = [item["Isp"] for item in curves]
            thrust_values = [item["thrust"] / 1000.0 for item in curves]

            window = tk.Toplevel(self)
            window.title("性能曲线")
            window.configure(bg=COLORS["bg_primary"])
            center_window(window, self, width=720, height=560)
            figure, axes = plt.subplots(2, 1, figsize=(7.0, 5.2), sharex=True)
            figure.patch.set_facecolor(COLORS["bg_primary"])
            axes[0].plot(altitudes, isp_values, color=COLORS["accent"], linewidth=2)
            axes[0].set_ylabel("比冲 (s)")
            axes[0].set_title("比冲随高度变化")
            axes[1].plot(altitudes, thrust_values, color=COLORS["success"], linewidth=2)
            axes[1].set_xlabel("海拔 (km)")
            axes[1].set_ylabel("推力 (kN)")
            axes[1].set_title("推力随高度变化")
            for axis in axes:
                axis.set_facecolor(COLORS["bg_secondary"])
                axis.tick_params(colors=COLORS["text_secondary"])
                axis.grid(True, color=COLORS["border"], alpha=0.7)
                axis.title.set_color(COLORS["text_primary"])
                axis.xaxis.label.set_color(COLORS["text_primary"])
                axis.yaxis.label.set_color(COLORS["text_primary"])
                for spine in axis.spines.values():
                    spine.set_color(COLORS["border"])
            figure.tight_layout()

            canvas = FigureCanvasTkAgg(figure, master=window)
            canvas.draw()
            canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

            def on_close():
                try:
                    plt.close(figure)
                except Exception:
                    pass
                window.destroy()

            tk.Button(window, text="关闭", command=on_close,
                      bg=COLORS["accent"], fg=COLORS["bg_primary"],
                      font=(get_chinese_font_family(), 10, "bold"),
                      relief=tk.FLAT, padx=16, pady=4).pack(pady=(0, 10))
            window.protocol("WM_DELETE_WINDOW", on_close)
        except Exception as exc:
            self.log(f"性能曲线失败: {exc}", level="ERROR")
            messagebox.showerror("错误", f"性能曲线失败: {exc}")

    # ------------------------------------------------------------------
    # 应力分析
    # ------------------------------------------------------------------
    def run_stress_analysis(self):
        if not self.design_result:
            messagebox.showinfo("提示", "请先完成设计")
            return
        try:
            material_key = self._resolve_material()
            material = get_material(material_key)
            liner_key = None
            if (self.last_design and
                    self.last_design.get("user_params", {}).get("multi_material")):
                liner_key = self.last_design.get("liner_material")
            liner_material = get_material(liner_key) if liner_key else None
            t_wall = float(self.design_result.get("t_wall", HARD_MIN_WALL))
            T_wall = float(self.design_result.get("T_wall_est", 800.0))
            stress = stress_analysis(self.design_result, t_wall, material,
                                     T_wall=T_wall,
                                     liner_material=liner_key)
            if stress.get("error"):
                messagebox.showerror("应力分析", f"计算失败: {stress['error']}")
                return
            message = (
                f"材料: {material.get('name', material_key)}\n"
                f"壁厚: {t_wall * 1000:.2f} mm\n\n"
                f"环向应力: {stress['hoop_stress']:.1f} MPa\n"
                f"轴向应力: {stress['axial_stress']:.1f} MPa\n"
                f"热应力:   {stress['thermal_stress']:.1f} MPa\n"
                f"Von Mises: {stress['von_mises']:.1f} MPa\n"
                f"屈服强度: {stress.get('yield_strength', 0):.1f} MPa\n"
                f"安全系数: {stress.get('safety_factor', 0):.2f}\n"
                f"安全裕度: {stress['margin']:.2f}\n"
                f"热壁/冷壁温度: {stress.get('T_wall_used', T_wall):.0f} / "
                f"{stress.get('T_wall_cool', 0):.0f} K\n"
                f"壁面温差: {stress.get('delta_T_wall', 0):.0f} K")
            if stress["margin"] < 0:
                messagebox.showwarning("应力分析（不满足）", message)
                self.log("结构应力不满足要求，请增加壁厚或改善冷却",
                         level="WARNING")
            else:
                messagebox.showinfo("应力分析", message)
                self.log(f"应力分析完成: 安全裕度 {stress['margin']:.2f}")
        except Exception as exc:
            self.log(f"应力分析失败: {exc}", level="ERROR")
            messagebox.showerror("错误", str(exc))

    # ------------------------------------------------------------------
    # 优化设计
    # ------------------------------------------------------------------
    def run_optimization(self):
        if self.design_running:
            messagebox.showinfo("提示", "设计正在进行中")
            return
        try:
            thrust = float(self.thrust_entry.get()) * 1000.0
            if thrust <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("参数错误", "推力必须为正数")
            return
        if not messagebox.askyesno(
                "优化设计",
                "将使用差分进化在 Pc 4–10 MPa、MR 2.8–4.0 范围内搜索最大比冲。\n"
                "可能需要 10–60 秒，是否继续？"):
            return

        sea_level = self.sea_level_var.get()
        nozzle_type = self.nozzle_var.get()
        fuel_type = self.fuel_type_var.get()
        oxidizer_type = self.oxidizer_type_var.get()

        self.log("启动优化引擎...")
        self.status.config(text="优化中...")
        self.btn.config(state=tk.DISABLED)

        def objective(x):
            pc_value, mr_value = float(x[0]), float(x[1])
            try:
                chamber = design_chamber(
                    pc_value, thrust, mr_value, sea_level=sea_level,
                    nozzle_type=nozzle_type, fuel_type=fuel_type,
                    oxidizer_type=oxidizer_type)
                return -float(chamber["Isp"])
            except Exception:
                return 1e6

        bounds = [(4e6, 10e6), (2.8, 4.0)]

        def worker():
            try:
                result = design_optimization(objective, bounds, maxiter=20, popsize=6)
                self.queue_ui(self._handle_opt_result, result)
            except Exception as exc:
                self.log(f"优化失败: {exc}", level="ERROR")
                self.queue_ui(lambda: messagebox.showerror("优化失败", str(exc)))
            finally:
                self.queue_ui(lambda: self.btn.config(state=tk.NORMAL))
                self.queue_ui(lambda: self.status.config(text="就绪"))

        threading.Thread(target=worker, daemon=True).start()

    def _handle_opt_result(self, result):
        if result is None:
            messagebox.showwarning("优化", "优化未返回结果")
            return
        if getattr(result, "success", False):
            best_pc, best_mr = float(result.x[0]), float(result.x[1])
            best_isp = -float(result.fun)
            message = (f"优化结果:\n室压: {best_pc / 1e6:.2f} MPa\n"
                       f"混合比: {best_mr:.3f}\n最大比冲: {best_isp:.2f} s")
            messagebox.showinfo("优化完成", message)
            self.log(f"优化完成: Pc={best_pc / 1e6:.2f} MPa, "
                     f"MR={best_mr:.3f}, Isp={best_isp:.2f} s")
            self.pc_entry.delete(0, tk.END)
            self.pc_entry.insert(0, f"{best_pc / 1e6:.2f}")
            self.mr_entry.delete(0, tk.END)
            self.mr_entry.insert(0, f"{best_mr:.3f}")
        else:
            messagebox.showwarning("优化", "优化未收敛，请尝试调整参数范围")

    # ------------------------------------------------------------------
    # 帮助 / 关于 / 关闭
    # ------------------------------------------------------------------
    def open_help(self):
        HelpWindow(self)

    def show_about(self):
        messagebox.showinfo(
            "关于",
            f"火箭发动机设计系统 v{APP_VERSION}\n"
            f"设计核心 v{DESIGN_VERSION}\n"
            "基于 NASA 热力学数据与元素势平衡求解\n"
            "支持多燃料、多材料复合结构、再生冷却与参数扫描\n"
            "渲染：matplotlib / trimesh / manifold3d\n"
            "© 2026")

    def on_close(self):
        if self._closed:
            return
        if self.design_running:
            if not messagebox.askokcancel("退出", "设计正在进行中，确定要退出吗？"):
                return
            self.cancel_event.set()
            if self.design_thread is not None and self.design_thread.is_alive():
                self.design_thread.join(timeout=2.0)
        self._closed = True
        if self.after_id is not None:
            try:
                self.after_cancel(self.after_id)
            except Exception:
                pass
            self.after_id = None
        self.destroy()


def main():
    try:
        app = App()
        app.mainloop()
    except Exception as exc:
        traceback.print_exc()
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("启动失败", f"程序启动失败:\n{exc}")
            root.destroy()
        except Exception:
            print(f"启动失败: {exc}")


if __name__ == "__main__":
    main()
# -*- coding: utf-8 -*-
"""设计报告生成（与 GUI 无关，供本地 Web API 复用）。

报告数据来自 design.py 的设计结果字典与 last_design（冷却/壁厚明细）。
"""
from __future__ import annotations

import html
from datetime import datetime

import design

APP_VERSION = "19.0"


def _material_name(key: str) -> str:
    material = design.MATERIALS.get(key) or {}
    return str(material.get("name", key or "—"))


def report_rows(result: dict, last_design: dict | None = None) -> list[tuple[str, str]]:
    """返回 (参数, 值) 列表，格式与旧版 Tk 报告一致。"""
    result = result or {}
    cooling = (last_design or {}).get("cooling", {}) or {}
    material_name = _material_name(str(result.get("material", "")))
    rows = [
        ("燃料 / 氧化剂", f"{result.get('fuel', '甲烷')} / {result.get('oxidizer', '液氧')}"),
        ("材料", material_name),
        ("推力", f"{float(result.get('thrust', 0) or 0) / 1000:.2f} kN"),
        ("室压", f"{float(result.get('Pc', 0) or 0) / 1e6:.2f} MPa"),
        ("混合比", f"{float(result.get('mr', 0) or 0):.2f}"),
        ("燃烧温度", f"{float(result.get('Tc', 0) or 0):.0f} K"),
        ("比热比", f"{float(result.get('k', 0) or 0):.3f}"),
        ("特征速度 c*", f"{float(result.get('c_star', 0) or 0):.1f} m/s"),
        ("比冲", f"{float(result.get('Isp', 0) or 0):.1f} s"),
        ("推力系数", f"{float(result.get('Cf', 0) or 0):.3f}"),
        ("喉部直径", f"{float(result.get('Dt', 0) or 0) * 1000:.1f} mm"),
        ("出口直径", f"{float(result.get('De', 0) or 0) * 1000:.1f} mm"),
        ("面积比", f"{float(result.get('ar_e', 0) or 0):.2f}"),
        ("推力室长度", f"{float(result.get('L_total', 0) or 0) * 1000:.1f} mm"),
        ("L*（实际/目标）",
         f"{float(result.get('L_star_actual', 0) or 0):.3f} / "
         f"{float(result.get('L_star_target', 0) or 0):.3f} m"),
        ("通道数", f"{int(result.get('N', 0) or 0)}"),
        ("螺旋圈数", f"{float(cooling.get('coils', 0) or 0):g}"),
        ("冷却通道", f"{float(cooling.get('h', 0) or 0) * 1000:.2f} × "
                     f"{float(cooling.get('w', 0) or 0) * 1000:.2f} mm"),
        ("冷却剂流量", f"{float(cooling.get('m_dot_cool', 0) or 0):.2f} kg/s"),
        ("冷却流速", f"{float(cooling.get('v_actual', 0) or 0):.1f} m/s"),
        ("冷却出口温度", f"{float(result.get('T_out', 0) or 0):.0f} K"),
        ("热壁温度", f"{float(result.get('T_wall_est', 0) or 0):.0f} K"),
        ("壁面热流", f"{float(result.get('q_wall', 0) or 0) / 1e6:.2f} MW/m²"),
        ("冷却压降", f"{float(result.get('dp', 0) or 0) / 1e6:.3f} MPa"),
        ("壁厚（圆柱段）", f"{float(result.get('t_wall', 0) or 0) * 1000:.2f} mm"),
    ]
    return rows


def _warnings(result: dict) -> list[str]:
    raw = (result or {}).get("warnings") or []
    return [str(item) for item in raw]


# ---------------------------------------------------------------------------
# 部件清单 / 汇总 / 闭环校验
# ---------------------------------------------------------------------------
COMPONENT_CATEGORY_ORDER = ("推力室", "推进剂供应", "阀门与管路", "结构",
                            "点火与测量", "贮箱与增压")


def component_rows(result: dict) -> list[dict]:
    """按类别排序的部件清单。"""
    items = list((result or {}).get("components") or [])
    order = {name: index for index, name in enumerate(COMPONENT_CATEGORY_ORDER)}
    return sorted(items, key=lambda item: (order.get(str(item.get("category", "")), 99),
                                           str(item.get("id", ""))))


def summary_rows(result: dict) -> list[tuple[str, str]]:
    summary = (result or {}).get("component_summary") or {}
    if not summary:
        return []
    cycle = (result or {}).get("cycle") or summary.get("cycle") or {}
    rows = [
        ("循环方式", str(cycle.get("name", "—"))),
        ("循环选择依据", str(cycle.get("reason", "—"))),
        ("发动机干重", f"{float(summary.get('engine_dry_mass_kg', 0) or 0):.2f} kg"),
        ("贮箱+增压干重", f"{float(summary.get('feed_system_dry_mass_kg', 0) or 0):.2f} kg"),
        ("整机干重（含贮箱）", f"{float(summary.get('stage_dry_mass_kg', 0) or 0):.2f} kg"),
        ("推进剂装载量", f"{float(summary.get('propellant_load_kg', 0) or 0):.1f} kg"
                        f"（液氧 {float(summary.get('propellant_load_ox_kg', 0) or 0):.1f} / "
                        f"燃料 {float(summary.get('propellant_load_fuel_kg', 0) or 0):.1f}）"),
        ("工作时间", f"{float(summary.get('burn_time_s', 0) or 0):.0f} s"),
        ("起飞质量", f"{float(summary.get('wet_mass_kg', 0) or 0):.1f} kg"),
        ("发动机推重比", f"{float(summary.get('engine_twr', 0) or 0):.1f}"),
        ("整机推重比（含推进剂）", f"{float(summary.get('stage_twr', 0) or 0):.2f}"),
        ("比质量", f"{float(summary.get('specific_mass_kg_per_kN', 0) or 0):.2f} kg/kN"),
        ("部件数量", f"{int(summary.get('component_count', 0) or 0)}"),
        ("涡轮泵功率", f"{float(summary.get('pump_power_kW', 0) or 0):.0f} kW"),
        ("涡轮泵转速", f"{float(summary.get('turbopump_rpm', 0) or 0):.0f} rpm"),
        ("喷注压降", f"{float(summary.get('injector_dp_MPa', 0) or 0):.3f} MPa"),
        ("冷却压降", f"{float(summary.get('cooling_dp_MPa', 0) or 0):.3f} MPa"),
    ]
    mass_by_category = summary.get("mass_by_category_kg") or {}
    if mass_by_category:
        detail = "、".join(f"{name} {float(value or 0):.2f}"
                          for name, value in mass_by_category.items())
        rows.append(("分类质量（kg）", detail))
    return rows


def check_rows(result: dict) -> list[dict]:
    return list((result or {}).get("component_checks") or [])


def _dims_text(component: dict, separator: str = "；") -> str:
    dims = component.get("dims") or []
    return separator.join(f"{item.get('label', '')} {item.get('value', '')}" for item in dims)


def _component_line(component: dict) -> str:
    qty = int(component.get("qty", 0) or 0)
    mass = float(component.get("mass_kg", 0.0) or 0)
    return (f"{component.get('name', '—')} ×{qty}  "
            f"[{component.get('material', '—')}]  质量 {mass:.2f} kg\n"
            f"    尺寸: {_dims_text(component)}")


def text_report(result: dict, last_design: dict | None = None) -> str:
    lines = [
        "=" * 62,
        "           火箭发动机设计报告",
        f"           生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"           软件版本: v{APP_VERSION}",
        "=" * 62,
    ]
    for label, value in report_rows(result, last_design):
        lines.append(f"{label:<16}: {value}")

    summary = summary_rows(result)
    if summary:
        lines.append("-" * 62)
        lines.append("整机汇总：")
        for label, value in summary:
            lines.append(f"{label:<18}: {value}")

    components = component_rows(result)
    if components:
        lines.append("-" * 62)
        lines.append("部件清单（数量 / 材料 / 质量 / 关键尺寸 / 设计依据）：")
        current = ""
        for index, component in enumerate(components, start=1):
            category = str(component.get("category", ""))
            if category != current:
                current = category
                lines.append(f"\n【{category}】")
            lines.append(f"{index:02d}. " + _component_line(component))
            for note in component.get("basis") or []:
                lines.append(f"    · {note}")
            remark = str(component.get("notes", "") or "")
            if remark:
                lines.append(f"    ! {remark}")

    checks = check_rows(result)
    if checks:
        lines.append("-" * 62)
        lines.append("闭环校验：")
        for item in checks:
            status = {"pass": "通过", "warn": "告警", "fail": "不通过"}.get(
                str(item.get("status", "")), str(item.get("status", "")))
            lines.append(f"  [{status}] {item.get('name', '')}: {item.get('value', '')}")
            detail = str(item.get("detail", "") or "")
            if detail:
                lines.append(f"         {detail}")

    warnings = _warnings(result)
    if warnings:
        lines.append("-" * 62)
        lines.append("告警：")
        for warning in warnings:
            lines.append(f"  - {warning}")
    lines.append("=" * 62)
    return "\n".join(lines) + "\n"


def markdown_report(result: dict, last_design: dict | None = None) -> str:
    lines = [
        "# 火箭发动机设计报告",
        "",
        f"**生成时间**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  ",
        f"**软件版本**: v{APP_VERSION}",
        "",
        "| 参数 | 值 |",
        "|------|------|",
    ]
    for label, value in report_rows(result, last_design):
        lines.append(f"| {label} | {value} |")

    summary = summary_rows(result)
    if summary:
        lines.extend(["", "## 整机汇总", "", "| 指标 | 值 |", "|------|------|"])
        for label, value in summary:
            lines.append(f"| {label} | {value} |")

    components = component_rows(result)
    if components:
        lines.extend(["", "## 部件清单", ""])
        current = ""
        for component in components:
            category = str(component.get("category", ""))
            if category != current:
                current = category
                lines.extend([f"### {category}", "",
                              "| 部件 | 数量 | 材料 | 质量 kg | 关键尺寸 |",
                              "|------|------|------|---------|----------|"])
            lines.append(
                f"| {component.get('name', '—')} | {int(component.get('qty', 0) or 0)} | "
                f"{component.get('material', '—')} | "
                f"{float(component.get('mass_kg', 0) or 0):.2f} | "
                f"{_dims_text(component, '<br>')} |")
        lines.extend(["", "### 设计依据（为什么是这个尺寸）", ""])
        for component in components:
            basis = component.get("basis") or []
            if not basis:
                continue
            lines.append(f"**{component.get('name', '—')}**")
            lines.append("")
            lines.extend(f"- {item}" for item in basis)
            remark = str(component.get("notes", "") or "")
            if remark:
                lines.append(f"- 备注：{remark}")
            lines.append("")

    checks = check_rows(result)
    if checks:
        lines.extend(["", "## 闭环校验", "",
                      "| 校验项 | 结果 | 数值 | 说明 |",
                      "|--------|------|------|------|"])
        status_map = {"pass": "通过", "warn": "告警", "fail": "不通过"}
        for item in checks:
            status = status_map.get(str(item.get("status", "")), str(item.get("status", "")))
            detail = str(item.get("detail", "") or "").replace("|", "\\|")
            lines.append(f"| {item.get('name', '')} | {status} | {item.get('value', '')} | {detail} |")

    warnings = _warnings(result)
    if warnings:
        lines.extend(["", "## 告警", ""])
        lines.extend(f"- {warning}" for warning in warnings)
    return "\n".join(lines) + "\n"


def html_report(result: dict, last_design: dict | None = None) -> str:
    rows = "\n".join(
        f"<tr><td>{html.escape(label)}</td><td>{html.escape(value)}</td></tr>"
        for label, value in report_rows(result, last_design))
    warnings = _warnings(result)
    warning_html = ""
    if warnings:
        items = "".join(f"<li>{html.escape(item)}</li>" for item in warnings)
        warning_html = f"<h2>告警</h2><ul>{items}</ul>"

    summary = summary_rows(result)
    summary_html = ""
    if summary:
        body = "".join(f"<tr><td>{html.escape(label)}</td><td>{html.escape(value)}</td></tr>"
                       for label, value in summary)
        summary_html = ('<h2>整机汇总 / ENGINE SUMMARY</h2>'
                        f'<table class="kv"><tr><th>指标</th><th>值</th></tr>{body}</table>')

    components = component_rows(result)
    component_html = ""
    if components:
        cards = []
        for component in components:
            dims = "".join(
                f'<span class="chip">{html.escape(str(item.get("label", "")))} '
                f'<b>{html.escape(str(item.get("value", "")))}</b></span>'
                for item in (component.get("dims") or []))
            basis = "".join(f"<li>{html.escape(str(item))}</li>"
                            for item in (component.get("basis") or []))
            remark = str(component.get("notes", "") or "")
            remark_html = f'<p class="remark">{html.escape(remark)}</p>' if remark else ""
            cards.append(
                f'<article class="comp">'
                f'<div class="comp__head"><span class="comp__name">'
                f'{html.escape(str(component.get("name", "")))}</span>'
                f'<span class="comp__cat">{html.escape(str(component.get("category", "")))}'
                f' · ×{int(component.get("qty", 0) or 0)}</span></div>'
                f'<div class="comp__meta">'
                f'<span>材料 <b>{html.escape(str(component.get("material", "—")))}</b></span>'
                f'<span>质量 <b>{float(component.get("mass_kg", 0) or 0):.2f} kg</b></span>'
                f'</div>'
                f'<div class="comp__dims">{dims}</div>'
                f'<ul class="basis">{basis}</ul>{remark_html}</article>')
        component_html = ('<h2>部件清单 / COMPONENT BREAKDOWN</h2>'
                          f'<div class="comps">{"".join(cards)}</div>')

    checks = check_rows(result)
    check_html = ""
    if checks:
        status_map = {"pass": "通过", "warn": "告警", "fail": "不通过"}
        body = ""
        for item in checks:
            status = str(item.get("status", ""))
            body += (f'<tr><td>{html.escape(str(item.get("name", "")))}</td>'
                     f'<td class="st st--{html.escape(status)}">'
                     f'{html.escape(status_map.get(status, status))}</td>'
                     f'<td>{html.escape(str(item.get("value", "")))}</td>'
                     f'<td>{html.escape(str(item.get("detail", "")))}</td></tr>')
        check_html = ('<h2>闭环校验 / CLOSED-LOOP CHECKS</h2>'
                      f'<table class="kv"><tr><th>校验项</th><th>结果</th><th>数值</th>'
                      f'<th>说明</th></tr>{body}</table>')

    generated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<title>火箭发动机设计报告</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ background:#08070c; color:#ece9f6; padding:48px;
          font-family:"Bahnschrift","Microsoft YaHei",Consolas,monospace; }}
  .wrap {{ max-width: 1000px; margin: 0 auto; }}
  .eyebrow {{ color:#a678ff; font-size:12px; letter-spacing:.24em; }}
  h1 {{ font-size:28px; margin:10px 0 6px; font-weight:600; }}
  .meta {{ color:#a9a4ba; font-size:12px; letter-spacing:.06em; }}
  table {{ border-collapse:collapse; width:100%; margin-top:18px; font-size:13px; }}
  th, td {{ border-bottom:1px solid #2a2636; padding:10px 12px; text-align:left; }}
  th {{ color:#c9b8ff; font-weight:600; letter-spacing:.12em; font-size:11px;
        text-transform:uppercase; }}
  td:first-child {{ color:#a9a4ba; width:40%; }}
  tr:hover td {{ background:rgba(166,120,255,.06); }}
  h2 {{ font-size:14px; color:#f5b301; letter-spacing:.12em; margin-top:36px; }}
  h3 {{ font-size:13px; color:#c9b8ff; letter-spacing:.1em; margin-top:24px; }}
  li {{ color:#d6d1e4; margin:6px 0; }}
  .comps {{ display:flex; flex-direction:column; gap:12px; margin-top:16px; }}
  .comp {{ border:1px solid #2a2636; border-radius:10px; padding:14px 16px;
           background:rgba(166,120,255,.04); }}
  .comp__head {{ display:flex; justify-content:space-between; gap:12px;
                 align-items:baseline; }}
  .comp__name {{ font-size:14px; color:#f2eefc; }}
  .comp__cat {{ font-size:11px; color:#8f89a6; letter-spacing:.1em; }}
  .comp__meta {{ display:flex; gap:18px; margin:8px 0; font-size:12px; color:#a9a4ba; }}
  .comp__dims {{ display:flex; flex-wrap:wrap; gap:6px; }}
  .chip {{ font-size:11px; color:#a9a4ba; border:1px solid #2a2636; border-radius:6px;
           padding:4px 8px; }}
  .chip b {{ color:#ece9f6; font-weight:600; }}
  .basis {{ font-size:12px; color:#a9a4ba; margin:10px 0 0; padding-left:18px; }}
  .remark {{ font-size:12px; color:#e0b34a; margin:10px 0 0; }}
  .st--pass {{ color:#5fe3b4; }}
  .st--warn {{ color:#e0b34a; }}
  .st--fail {{ color:#ff7a7a; }}
  .rule {{ height:1px; background:linear-gradient(90deg,#a678ff,transparent);
           margin-top:28px; }}
</style></head>
<body><div class="wrap">
  <div class="eyebrow">ROCKET ENGINE DESIGN / REPORT</div>
  <h1>火箭发动机设计报告</h1>
  <div class="meta">生成时间 {generated} &nbsp;·&nbsp; 软件版本 v{APP_VERSION}</div>
  <h2>总体参数 / CORE</h2>
  <table>
    <tr><th>参数</th><th>值</th></tr>
    {rows}
  </table>
  {summary_html}
  {component_html}
  {check_html}
  {warning_html}
  <div class="rule"></div>
</div></body></html>
"""

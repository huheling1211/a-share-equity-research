#!/usr/bin/env python3
"""Build a zero-threshold A-share earnings research report."""

from __future__ import annotations

import argparse
from datetime import datetime
from html import escape, unescape
import json
from pathlib import Path
import re
import sys
from typing import Any

from fetch_public_data import fetch_public_equity_data, infer_period_from_request, normalize_code, normalize_period
from render_charts import render_all_charts
from validate_data import validate_report_data, write_source_files


SKILL_ROOT = Path(__file__).resolve().parents[1]
if SKILL_ROOT.parent.name == "skill":
    PROJECT_ROOT = SKILL_ROOT.parents[1]
else:
    PROJECT_ROOT = SKILL_ROOT
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"
MISSING_DISPLAY = "待补充"

NAME_ALIASES = {
    "贵州茅台": "600519",
    "茅台": "600519",
    "比亚迪": "002594",
    "五粮液": "000858",
    "泸州老窖": "000568",
    "宁德时代": "300750",
    "招商银行": "600036",
    "中国平安": "601318",
}


def strip_html_tags(text: str) -> str:
    """Remove HTML tags from text before escaping."""
    cleaned = unescape(str(text))
    return re.sub(r"<[^>]+>", "", cleaned)


def format_change_indicator(value: Any) -> str:
    """Return colored ▲/▼ indicator HTML for percentage changes."""
    if value is None:
        return ''
    try:
        number = float(str(value).replace('%', '').replace('+', ''))
    except Exception:
        return escape(str(value))
    if number > 0:
        return f'<span class="red">▲ +{abs(number):.2f}%</span>'
    elif number < 0:
        return f'<span class="green">▼ {number:.2f}%</span>'
    return f'<span class="muted">— 0.00%</span>'


def parse_request_code(text: str) -> str:
    try:
        return normalize_code(text)
    except ValueError:
        pass
    for name, code in NAME_ALIASES.items():
        if name in text:
            return code
    raise ValueError("未能从输入中识别股票代码。请提供 6 位 A 股代码，例如 600519。")


def format_number(value: Any, suffix: str = "", precision: int = 2) -> str:
    if value is None:
        return MISSING_DISPLAY
    try:
        number = float(value)
    except Exception:
        return str(value)
    return f"{number:,.{precision}f}{suffix}"


def format_money(value: Any) -> str:
    if value is None:
        return MISSING_DISPLAY
    try:
        number = float(value)
    except Exception:
        return str(value)
    if abs(number) >= 100_000_000:
        return f"{number / 100_000_000:,.2f} 亿元"
    return f"{number:,.0f} 元"


def format_days(value: Any) -> str:
    if value is None:
        return MISSING_DISPLAY
    try:
        number = float(value)
    except Exception:
        return str(value)
    if 0 < abs(number) < 0.1:
        return "<0.1 天" if number > 0 else ">-0.1 天"
    return f"{number:,.1f} 天"


def has_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip()) and value.strip() not in {"N/A", "数据缺失", MISSING_DISPLAY}
    try:
        return not pd_is_missing(value)
    except Exception:
        return True


def pd_is_missing(value: Any) -> bool:
    try:
        import pandas as pd

        return bool(pd.isna(value))
    except Exception:
        return False


def rel(path: str | Path, html_path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(html_path.parent.resolve()).as_posix()
    except Exception:
        return Path(path).as_posix()


def pct_class(value: Any) -> str:
    try:
        number = float(value)
    except Exception:
        return ""
    return "red" if number >= 0 else "green"


def is_user_facing_warning(text: Any) -> bool:
    technical_markers = [
        "failed:",
        "ReadTimeout",
        "ConnectionError",
        "fallback",
        "returned no data",
        "unavailable",
        "HTTPSConnectionPool",
        "HTTPConnectionPool",
    ]
    value = str(text or "")
    return bool(value.strip()) and not any(marker in value for marker in technical_markers)


def card(title: str, body: str) -> str:
    return f'<section class="card section"><h2>{escape(title)}</h2><div class="body">{body}</div></section>'


def table(headers: list[str], rows: list[list[Any]]) -> str:
    head = "".join(f"<th>{escape(str(h))}</th>" for h in headers)
    body_rows = []
    for row in rows:
        body_rows.append("<tr>" + "".join(f"<td>{escape(str(cell if has_value(cell) else MISSING_DISPLAY))}</td>" for cell in row) + "</tr>")
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body_rows)}</tbody></table>"


def render_kpis(data: dict[str, Any]) -> str:
    company = data["company"]
    snapshot = data["snapshot"]
    valuation = data["valuation"]
    latest = data["financial"]["latest"]
    # Build change indicator for price
    price_change = snapshot.get('price_change_pct')
    price_note = format_change_indicator(price_change) if has_value(price_change) else ''

    kpis = [
        ("股票代码", company.get("code"), company.get("industry"), False),
        ("最新价", format_number(snapshot.get("latest_price"), " 元"), price_note, True),
        ("营业收入", format_money(latest.get("revenue")), data.get("period_scope") or data.get("period_report_date"), False),
        ("归母净利润", format_money(latest.get("parent_net_profit")), f"ROE {format_number(latest.get('roe'), '%')}", False),
        ("经营现金流", format_money(latest.get("operating_cash_flow")), "与利润匹配度看下方模块", False),
    ]
    if has_value(snapshot.get("market_cap")):
        kpis.insert(2, ("总市值", format_money(snapshot.get("market_cap")), "公开行情字段", False))
    if has_value(valuation.get("pe")) or has_value(valuation.get("pb")) or has_value(valuation.get("ps")):
        kpis.insert(
            3,
            (
                "PE / PB",
                f"{format_number(valuation.get('pe'), 'x')} / {format_number(valuation.get('pb'), 'x')}",
                f"PS {format_number(valuation.get('ps'), 'x')}",
                False,
            ),
        )
    parts = []
    for label, value, note, is_raw_html in kpis:
        safe_label = escape(label)
        safe_value = escape(str(value if has_value(value) else MISSING_DISPLAY))
        # note may contain raw HTML for color indicators
        safe_note = note if is_raw_html else escape(str(note if has_value(note) else ""))
        parts.append(
            f'<div class="kpi"><div class="label">{safe_label}</div>'
            f'<div class="value">{safe_value}</div>'
            f'<div class="note">{safe_note}</div></div>'
        )
    return "".join(parts)


def render_charts(chart_paths: dict[str, str], html_path: Path) -> str:
    titles = {
        "revenue_profit": "营收 / 归母净利润",
        "margins": "毛利率 / 净利率",
        "cash_profit": "经营现金流 vs 归母净利润",
        "debt_ratio": "资产负债率趋势",
        "turnover_days": "营运资本周转天数",
        "accrual": "应计利润分析",
        "valuation_peers": "PE / PB 同行对比",
        "roe": "ROE 趋势",
        "events": "公告事件时间轴",
        "shareholders": "股东结构",
    }
    parts = []
    for key, path in chart_paths.items():
        title = titles.get(key, key)
        classes = "card chart-card wide" if key == "valuation_peers" else "card chart-card"
        parts.append(f'<section class="{classes}"><h2>{escape(title)}</h2><img alt="{escape(title)}" src="{escape(rel(path, html_path))}" /></section>')
    return "\n".join(parts)


def render_side_modules(data: dict[str, Any], validation: dict[str, Any]) -> str:
    peers = data.get("peers", [])[:8]
    peer_records = [
        item
        for item in data.get("source_records", [])
        if item.get("field") in {"peers.explicit_group", "peers.auto_group", "peers.snapshot_group", "peers.sample_group", "peers"}
    ]
    peer_source = {}
    for field in ["peers.explicit_group", "peers.auto_group", "peers.snapshot_group", "peers.sample_group", "peers"]:
        match = next((item for item in peer_records if item.get("field") == field and not item.get("missing")), None)
        if match:
            peer_source = match
            break
    if not peer_source and peer_records:
        peer_source = peer_records[0]
    peer_note = peer_source.get("note") or ""
    if peer_source.get("field") == "peers.auto_group":
        peer_note = peer_note or "按公开行业板块和市值接近度自动选择同行。"
    elif peer_source.get("field") == "peers.snapshot_group":
        peer_note = peer_note or "使用本地行业快照作为离线同行兜底。"
    elif peer_source.get("field") == "peers.sample_group":
        peer_note = peer_note or "使用内置样例同行组。"
    peer_rows = [
        [p.get("code"), p.get("name"), format_number(p.get("pe"), "x"), format_number(p.get("pb"), "x")]
        for p in peers
        if has_value(p.get("pe")) or has_value(p.get("pb"))
    ]
    announcements = data.get("announcements", [])[:6]
    ann_rows = [
        [a.get("公告时间") or a.get("日期") or "", strip_html_tags(a.get("公告标题") or a.get("标题") or "")[:28]]
        for a in announcements
    ]
    announcement_source = next((item for item in data.get("source_records", []) if item.get("field") == "announcements"), {})
    announcement_note = announcement_source.get("note") or ""
    source_rows = [
        [
            item.get("source"),
            item.get("path"),
            item.get("status"),
            f"{item.get('duration_ms')} ms" if has_value(item.get("duration_ms")) else MISSING_DISPLAY,
        ]
        for item in data.get("source_checks", [])[:10]
    ]
    return "\n".join(
        [
            card(
                "估值与同行",
                (f"<p class='muted'>{escape(str(peer_note))}</p>" if peer_note else "")
                + table(["代码", "名称", "PE", "PB"], peer_rows)
                if peer_rows
                else "<p class='muted'>公开估值字段本次未返回，已列入待验证问题；正文不使用缺失估值做判断。</p>",
            ),
            card("数据源路径耗时", table(["来源", "路径", "状态", "耗时"], source_rows) if source_rows else "<p class='muted'>本次未记录数据源路径耗时。</p>"),
            card(
                "公告 / 公开信息",
                table(["日期", "标题"], ann_rows)
                if ann_rows
                else f"<p class='muted'>{escape(str(announcement_note)) if announcement_note else '未取到可靠公告来源。'}</p>",
            ),
        ]
    )


def build_analysis_modules(data: dict[str, Any], validation: dict[str, Any]) -> str:
    latest = data["financial"]["latest"]
    series = data["financial"].get("series", [])
    reporting_profile = data["financial"].get("reporting_profile", {})
    profile_label = str(reporting_profile.get("label") or "")
    is_financial = reporting_profile.get("type") in ["bank", "insurance", "financial"]
    report_date = str(data.get("period_report_date") or "")
    comparison_date = str(data.get("comparison_report_date") or "")
    not_applicable_notes = {
        item.get("field"): item.get("note") or profile_label or "当前报表口径不适用"
        for item in data.get("source_records", [])
        if item.get("source") == "not_applicable"
    }

    def applicability_display(field: str) -> str | None:
        if field not in not_applicable_notes:
            return None
        if profile_label:
            return f"不适用（{profile_label}口径）"
        return "不适用"

    def money_field(field: str) -> str:
        return applicability_display(f"financial.latest.{field}") or format_money(latest.get(field))

    def number_field(field: str, suffix: str = "") -> str:
        return applicability_display(f"financial.latest.{field}") or format_number(latest.get(field), suffix)

    def days_field(field: str) -> str:
        return applicability_display(f"financial.latest.{field}") or format_days(latest.get(field))

    def growth_value(field: str) -> float | None:
        current = latest.get(field)
        previous_row = next((row for row in series if str(row.get("date")) == comparison_date and row.get(field) not in (None, 0)), None)
        if previous_row is None and comparison_date:
            suffix = comparison_date[4:]
            previous_row = next((row for row in series if str(row.get("date", "")).endswith(suffix) and str(row.get("date", "")) < report_date and row.get(field) not in (None, 0)), None)
        previous = previous_row.get(field) if previous_row else None
        if current in (None, 0) or previous in (None, 0):
            return None
        return (current / previous - 1) * 100

    def growth(field: str) -> str:
        value = growth_value(field)
        return format_number(value, "%") if value is not None else "数据不足"

    def cagr(field: str, years: int = 3) -> str:
        current = latest.get(field)
        if current in (None, 0):
            return "数据不足"
        try:
            current_year = int(str(report_date)[:4])
        except Exception:
            return "数据不足"
        suffix = str(report_date)[4:]
        base_row = next(
            (
                row
                for row in series
                if str(row.get("date", "")).endswith(suffix)
                and str(row.get("date", "")).startswith(str(current_year - years))
                and row.get(field) not in (None, 0)
            ),
            None,
        )
        if base_row is None:
            return "数据不足"
        base = base_row.get(field)
        if base in (None, 0) or float(current) <= 0 or float(base) <= 0:
            return "数据不足"
        return format_number(((float(current) / float(base)) ** (1 / years) - 1) * 100, "%")

    cash_quality = applicability_display("financial.latest.operating_cash_flow_to_parent_net_profit")
    if cash_quality is None:
        cash_quality = format_number(latest.get("operating_cash_flow_to_parent_net_profit"), "x") if has_value(latest.get("operating_cash_flow_to_parent_net_profit")) else "数据不足"

    # Build company snapshot as brief text instead of repeating KPI table
    company = data["company"]
    industry_text = f"，所属{escape(str(company.get('industry')))}行业" if has_value(company.get('industry')) else ""
    snapshot_text = (
        f"<p>{escape(str(company.get('name')))}（{escape(str(company.get('code')))}）"
        f"{industry_text}。"
        f"本期报告为{escape(str(data.get('period_label')))}（{escape(str(data.get('period_scope')))}），"
        f"最新价 {escape(format_number(data['snapshot'].get('latest_price'), ' 元'))}。</p>"
    )

    rev_growth = growth("revenue")
    profit_growth = growth("parent_net_profit")
    deducted_growth = growth("deducted_net_profit")
    visible_warnings = [item for item in validation.get("warnings", []) if str(item or "").strip()]
    optional_missing = [
        item
        for item in data.get("source_records", [])
        if item.get("missing")
        and item.get("source") != "not_applicable"
        and str(item.get("field", "")).startswith("financial.latest.")
        and item.get("field")
        in {
            "financial.latest.operating_cost",
            "financial.latest.accounts_payable",
            "financial.latest.operating_cash_flow_to_parent_net_profit",
            "financial.latest.accrual_profit",
            "financial.latest.accrual_ratio",
            "financial.latest.receivable_turnover_days",
            "financial.latest.inventory_turnover_days",
            "financial.latest.payable_turnover_days",
            "financial.latest.operating_cycle_days",
            "financial.latest.cash_conversion_cycle_days",
        }
    ]
    not_applicable_items = [
        item
        for item in data.get("source_records", [])
        if item.get("source") == "not_applicable" and str(item.get("field", "")).startswith("financial.latest.")
    ]

    overview_rows = [
        ["营业收入", format_money(latest.get("revenue"))],
        ["归母净利润", format_money(latest.get("parent_net_profit"))],
        ["扣非净利润", format_money(latest.get("deducted_net_profit"))],
    ]
    if not is_financial:
        overview_rows.extend([
            ["毛利率", number_field("gross_margin", "%")],
            ["净利率", number_field("net_margin", "%")],
        ])
    overview_rows.append(["ROE", number_field("roe", "%")])

    three_sheets_rows = [
        ["利润表", f"收入 {format_money(latest.get('revenue'))}（同比 {rev_growth}），归母净利润 {format_money(latest.get('parent_net_profit'))}（同比 {profit_growth}）。"],
        ["资产负债表", f"总资产 {format_money(latest.get('total_assets'))}，总负债 {format_money(latest.get('total_liabilities'))}" + (f"，应付账款 {money_field('accounts_payable')}" if not is_financial else "") + "。"],
        ["现金流量表", f"经营现金流 {format_money(latest.get('operating_cash_flow'))}" + (f"，应计利润 {money_field('accrual_profit')}" if not is_financial else "") + "。"],
    ]

    if is_financial:
        operating_quality_rows = [
            ["指标说明", "当前企业属于金融/特殊行业，不适用普通工商企业周转与毛利/应计指标，相关分析已折叠。"]
        ]
    else:
        operating_quality_rows = [
            ["经营现金流 / 归母净利润", cash_quality],
            ["应计利润（归母净利润 - 经营现金流）", money_field("accrual_profit")],
            ["应计利润 / 总资产", number_field("accrual_ratio", "%")],
            ["应收账款", money_field("accounts_receivable")],
            ["存货", money_field("inventory")],
            ["应付账款", money_field("accounts_payable")],
            ["应收账款周转天数", days_field("receivable_turnover_days")],
            ["存货周转天数", days_field("inventory_turnover_days")],
            ["应付账款周转天数", days_field("payable_turnover_days")],
            ["经营周期", days_field("operating_cycle_days")],
            ["现金转化周期", days_field("cash_conversion_cycle_days")],
        ]

    growth_rows = [
        ["收入同比", rev_growth],
        ["归母净利润同比", profit_growth],
        ["扣非净利润同比", deducted_growth],
        ["收入 3 年 CAGR", cagr("revenue")],
        ["归母净利润 3 年 CAGR", cagr("parent_net_profit")],
    ]
    if not is_financial:
        growth_rows.append(["毛利率", number_field("gross_margin", "%")])
    growth_rows.append(["ROE", number_field("roe", "%")])

    folded_financial_note = "当前企业属于金融/特殊行业，不适用普通工商企业周转与毛利/应计指标，相关明细已折叠。" if is_financial and not_applicable_items else ""
    not_applicable_html = (
        f"<li>{escape(folded_financial_note)}</li>"
        if folded_financial_note
        else "".join(f"<li>{escape(str(item.get('field')))}: {escape(str(item.get('note') or '当前报表口径不适用'))}</li>" for item in not_applicable_items[:12])
    )

    modules = [
        card("1. 公司快照", snapshot_text),
        card(
            "2. 财报总览",
            table(["指标", "数值"], overview_rows),
        ),
        card(
            "3. 三张表分析",
            table(["报表", "核心观察"], three_sheets_rows),
        ),
        card(
            "4. 经营质量",
            table(["指标", "数值"], operating_quality_rows),
        ),
        card(
            "5. 成长与盈利能力",
            table(["指标", "变化"], growth_rows),
        ),
        card(
            "6. 数据缺口与待核验字段",
            "<ul class='notes'>"
            + "".join(f"<li>{escape(item['field'])}: {escape(item['reason'])}</li>" for item in validation.get("missing_fields", [])[:12])
            + not_applicable_html
            + "".join(f"<li>{escape(str(item.get('field')))}: {escape(str(item.get('note') or '公开数据源未返回，相关指标待补充'))}</li>" for item in optional_missing[:12])
            + "".join(f"<li>{escape(strip_html_tags(item))}</li>" for item in visible_warnings[:12])
            + ("<li>暂无必需字段缺失或公开数据源报错。</li>" if not validation.get("missing_fields") and not optional_missing and not not_applicable_items and not visible_warnings else "")
            + "</ul>",
        ),
    ]
    return "\n".join(f'<section class="section">{module}</section>' for module in modules)


def render_html(data: dict[str, Any], chart_paths: dict[str, str], validation: dict[str, Any], output_path: Path) -> None:
    template = (SKILL_ROOT / "assets" / "report_template.html").read_text(encoding="utf-8")
    company = data["company"]
    title = f"{company.get('code')} {company.get('name')} {data.get('period_label') or data.get('period')} 可视化投研分析"
    subtitle = f"报告日: {data.get('period_report_date')} | 口径: {data.get('period_scope')} | 数据源: AkShare / CNINFO / EastMoney / Tencent public data"
    html = template
    replacements = {
        "{{title}}": escape(title),
        "{{subtitle}}": escape(subtitle),
        "{{kpi_cards}}": render_kpis(data),
        "{{chart_cards}}": render_charts(chart_paths, output_path),
        "{{side_modules}}": render_side_modules(data, validation),
        "{{analysis_modules}}": build_analysis_modules(data, validation),
        "{{generated_at}}": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    for key, value in replacements.items():
        html = html.replace(key, value)
    output_path.write_text(html, encoding="utf-8")


def render_markdown(data: dict[str, Any], validation: dict[str, Any], output_path: Path) -> None:
    company = data["company"]
    latest = data["financial"]["latest"]
    reporting_profile = data["financial"].get("reporting_profile", {})
    profile_label = str(data["financial"].get("reporting_profile", {}).get("label") or "")
    is_financial = reporting_profile.get("type") in ["bank", "insurance", "financial"]
    not_applicable_fields = {
        item.get("field")
        for item in data.get("source_records", [])
        if item.get("source") == "not_applicable"
    }

    def applicability_display(field: str) -> str | None:
        if field not in not_applicable_fields:
            return None
        return f"不适用（{profile_label}口径）" if profile_label else "不适用"

    def money_field(field: str) -> str:
        return applicability_display(f"financial.latest.{field}") or format_money(latest.get(field))

    def number_field(field: str, suffix: str = "") -> str:
        return applicability_display(f"financial.latest.{field}") or format_number(latest.get(field), suffix)

    def days_field(field: str) -> str:
        return applicability_display(f"financial.latest.{field}") or format_days(latest.get(field))

    lines = [
        f"# {company.get('code')} {company.get('name')} {data.get('period_label') or data.get('period')} 财报投研简报",
        "",
        "## 公司快照",
        f"- 行业: {company.get('industry')}",
        f"- 报告期: {data.get('period_label')}（{data.get('period_scope')}）",
        f"- 最新价: {format_number(data['snapshot'].get('latest_price'), ' 元')}",
        f"- PE/PB: {format_number(data['valuation'].get('pe'), 'x')} / {format_number(data['valuation'].get('pb'), 'x')}",
        "",
        "## 财报总览",
        f"- 营业收入: {format_money(latest.get('revenue'))}",
        f"- 归母净利润: {format_money(latest.get('parent_net_profit'))}",
        f"- 经营现金流: {format_money(latest.get('operating_cash_flow'))}",
    ]
    if is_financial:
        lines.append("- 指标说明: 当前企业属于金融/特殊行业，不适用普通工商企业周转与毛利/应计指标，相关分析已折叠。")
    else:
        lines.extend(
            [
                f"- 经营现金流/归母净利润: {number_field('operating_cash_flow_to_parent_net_profit', 'x')}",
                f"- 应计利润: {money_field('accrual_profit')}",
                f"- 应计利润/总资产: {number_field('accrual_ratio', '%')}",
                f"- 应收账款周转天数: {days_field('receivable_turnover_days')}",
                f"- 存货周转天数: {days_field('inventory_turnover_days')}",
                f"- 应付账款周转天数: {days_field('payable_turnover_days')}",
                f"- 现金转化周期: {days_field('cash_conversion_cycle_days')}",
            ]
        )
    lines.extend(["", "## 数据缺口与待核验字段"])
    for item in validation.get("missing_fields", []):
        lines.append(f"- {item['field']}: {item['reason']}")
    not_applicable_records = [item for item in data.get("source_records", []) if item.get("source") == "not_applicable"]
    if is_financial and not_applicable_records:
        lines.append("- 当前企业属于金融/特殊行业，不适用普通工商企业周转与毛利/应计指标，相关明细已折叠。")
    else:
        for item in not_applicable_records:
            lines.append(f"- {item.get('field')}: {item.get('note') or '当前报表口径不适用'}")
    for item in validation.get("warnings", []):
        lines.append(f"- {item}")
    output_path.write_text("\n".join(lines), encoding="utf-8")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a zero-threshold A-share equity research report.")
    parser.add_argument("request", nargs="*", help="Natural-language request, e.g. 分析 600519 2025 年报")
    parser.add_argument("--period", help="Report period, e.g. 2025A, 2025Q1, 2025Q2, 2025Q3")
    parser.add_argument("--peers", default="", help="Comma-separated peer codes, e.g. 000858,000568")
    parser.add_argument("--format", choices=["html", "md"], default="html")
    parser.add_argument("--depth", choices=["quick", "full"], default="quick")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--demo", action="store_true", help="Use bundled synthetic demo data.")
    parser.add_argument("--benchmark-sources", action="store_true", help="Run slower source probes for audit timing; optimized report data still uses the fastest valid path.")
    parser.add_argument("--quiet", action="store_true", help="Suppress progress messages; final artifact paths are still printed.")
    return parser.parse_args(argv)


def progress(message: str, *, quiet: bool = False) -> None:
    if not quiet:
        print(f"[a-share-equity-research] {message}", file=sys.stderr, flush=True)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    request = " ".join(args.request).strip() or "分析 600519 2025 年报"
    code = "600519" if args.demo else parse_request_code(request)
    period = normalize_period(args.period) if args.period else infer_period_from_request(request)
    peers = [item.strip() for item in args.peers.split(",") if item.strip()]
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    progress(f"start code={code} period={period} depth={args.depth} output={output_dir}", quiet=args.quiet)
    progress("fetching public data and peer candidates", quiet=args.quiet)
    data = fetch_public_equity_data(
        code,
        period,
        peers=peers,
        depth=args.depth,
        demo=args.demo,
        benchmark_sources=args.benchmark_sources,
        progress=None if args.quiet else progress,
    )
    progress("validating source coverage and required fields", quiet=args.quiet)
    validation = validate_report_data(data)
    safe_period = re.sub(r"[^0-9A-Za-z]+", "", period)
    prefix = output_dir / f"{data['company'].get('code', code)}_{safe_period}"
    chart_dir = output_dir / f"{data['company'].get('code', code)}_{safe_period}_charts"
    progress("rendering PNG charts", quiet=args.quiet)
    chart_paths = render_all_charts(data, chart_dir, depth=args.depth)

    progress(f"writing {args.format.upper()} report and audit files", quiet=args.quiet)
    if args.format == "html":
        report_path = prefix.with_name(prefix.name + "_report.html")
        render_html(data, chart_paths, validation, report_path)
    else:
        report_path = prefix.with_name(prefix.name + "_report.md")
        render_markdown(data, validation, report_path)

    source_path, missing_path = write_source_files(prefix, data.get("source_records", []), validation["missing_fields"], validation["warnings"])
    checks_path = prefix.with_name(prefix.name + "_source_checks.json")
    checks_path.write_text(json.dumps(data.get("source_checks", []), ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Report: {report_path}")
    print(f"Charts: {chart_dir}")
    print(f"Sources: {source_path}")
    print(f"Source checks: {checks_path}")
    print(f"Missing fields: {missing_path}")
    progress("done", quiet=args.quiet)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Render Premium Dark Investment Banking charts for A-share reports."""

from __future__ import annotations

from html import unescape
from pathlib import Path
import re
from typing import Any, Callable

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import matplotlib.patheffects as pe
import numpy as np
import pandas as pd


# ── Dark Theme Palette ──────────────────────────────────────────────
BG_FIG = "#0B1929"
BG_AXES = "#0F2437"
GRID_COLOR = "#FFFFFF"
GRID_ALPHA = 0.07
SPINE_COLOR = "#1F3A56"
TEXT_PRIMARY = "#E8EDF2"
TEXT_SECONDARY = "#8FA3B8"
TEXT_MUTED = "#5A7089"

BLUE = "#5B9BD5"
BLUE_LIGHT = "#7CB9E8"
GOLD = "#C8A45D"
GOLD_LIGHT = "#E0C882"
RED = "#E85D5D"
GREEN = "#2ECC71"
CASH_SURPLUS_FILL = "#3DDC97"
CASH_SURPLUS_EDGE = "#79F2BC"
CASH_SHORTFALL_FILL = "#FF6B7A"
CASH_SHORTFALL_EDGE = "#FF9AA5"
FILL_BLUE = "#5B9BD530"
FILL_GOLD = "#C8A45D20"


# ── Fonts ───────────────────────────────────────────────────────────
def configure_fonts() -> None:
    candidates = [
        "PingFang SC",
        "Microsoft YaHei",
        "SimHei",
        "Noto Sans CJK SC",
        "Arial Unicode MS",
        "Heiti SC",
        "Songti SC",
    ]
    available = {font.name for font in font_manager.fontManager.ttflist}
    for name in candidates:
        if name in available:
            plt.rcParams["font.sans-serif"] = [name]
            break
    plt.rcParams["axes.unicode_minus"] = False


# ── Formatting Helpers ──────────────────────────────────────────────
def _fmt_value(v: float | None, unit: str = "亿") -> str:
    """Format a value in 亿元 units."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return ""
    if abs(v) >= 10000:
        return f"{v / 10000:,.1f}万{unit}"
    if abs(v) >= 1:
        return f"{v:,.0f}{unit}"
    return f"{v:,.2f}{unit}"


def _fmt_pct(v: float | None) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return ""
    return f"{v:.1f}%"


def _fmt_days(v: float | None) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return ""
    if 0 < abs(v) < 0.1:
        return "<0.1天" if v > 0 else ">-0.1天"
    return f"{v:.0f}天"


def _hundred_millions(values: pd.Series) -> pd.Series:
    return pd.to_numeric(values, errors="coerce") / 100_000_000


def _text_glow() -> list:
    """Return path effects for text readability on dark backgrounds."""
    return [pe.withStroke(linewidth=3, foreground=BG_AXES + "CC")]


def _strip_html_tags(text: Any) -> str:
    return re.sub(r"<[^>]+>", "", unescape(str(text)))


def _is_valid_number(value: Any) -> bool:
    if value is None:
        return False
    try:
        return not np.isnan(float(value))
    except Exception:
        return False


def _alignment_for_offset(offset: tuple[int, int]) -> tuple[str, str]:
    dx, dy = offset
    ha = "left" if dx > 0 else "right" if dx < 0 else "center"
    va = "bottom" if dy >= 0 else "top"
    return ha, va


def _bbox_overlaps(bbox, occupied: list, padding: float = 2.0) -> bool:
    try:
        padded = bbox.padded(padding)
    except Exception:
        padded = bbox
    return any(padded.overlaps(existing.padded(padding)) for existing in occupied)


def _expanded_offsets(base: tuple[int, int] = (0, 10), *, radius_steps: int = 3) -> list[tuple[int, int]]:
    base_x, base_y = base
    seeds = [
        base,
        (base_x, -base_y if base_y else 14),
        (14, base_y or 10),
        (-14, base_y or 10),
        (14, -base_y if base_y else -14),
        (-14, -base_y if base_y else -14),
        (0, 26),
        (0, -30),
    ]
    grid: list[tuple[int, int]] = []
    for step in range(1, radius_steps + 1):
        for dx in [-22 * step, 0, 22 * step]:
            for dy in [-18 * step, 18 * step, 30 * step, -30 * step]:
                if dx or dy:
                    grid.append((dx, dy))
    return list(dict.fromkeys([*seeds, *grid]))


class LabelManager:
    """Reusable rendered-bbox label placement for all chart annotations."""

    def __init__(self, ax, *, padding: float = 2.0):
        self.ax = ax
        self.padding = padding
        self.occupied: list = []

    def reserve_artist(self, artist) -> None:
        if artist is None:
            return
        try:
            self.ax.figure.canvas.draw()
            bbox = artist.get_window_extent(renderer=self.ax.figure.canvas.get_renderer())
            if bbox.width > 0 and bbox.height > 0:
                self.occupied.append(bbox)
        except Exception:
            return

    def reserve_legend(self, legend) -> None:
        self.reserve_artist(legend)

    def place(
        self,
        x: float,
        y: float,
        text: str,
        *,
        offsets: list[tuple[int, int]] | None = None,
        color=TEXT_PRIMARY,
        fontsize: int = 8,
        fontweight: str | None = None,
        zorder: int = 6,
        clip_to_axes: bool = True,
        path_effects: list | None = None,
        transform=None,
    ):
        if not text:
            return None
        offsets = offsets or _expanded_offsets()
        renderer = None
        for offset in offsets:
            ha, va = _alignment_for_offset(offset)
            annotation = self.ax.annotate(
                text,
                (x, y),
                xycoords=transform if transform is not None else "data",
                textcoords="offset points",
                xytext=offset,
                fontsize=fontsize,
                fontweight=fontweight,
                color=color,
                ha=ha,
                va=va,
                zorder=zorder,
                path_effects=path_effects if path_effects is not None else _text_glow(),
            )
            self.ax.figure.canvas.draw()
            renderer = self.ax.figure.canvas.get_renderer()
            bbox = annotation.get_window_extent(renderer=renderer)
            axes_bbox = self.ax.get_window_extent(renderer=renderer).padded(-2)
            inside = (not clip_to_axes) or (axes_bbox.contains(bbox.x0, bbox.y0) and axes_bbox.contains(bbox.x1, bbox.y1))
            overlaps = _bbox_overlaps(bbox, self.occupied, padding=self.padding)
            if inside and not overlaps:
                self.occupied.append(bbox)
                return annotation
            annotation.remove()
        return None


def _annotate_avoiding(
    ax,
    x: float,
    y: float,
    text: str,
    *,
    offsets: list[tuple[int, int]] | None = None,
    color=TEXT_PRIMARY,
    fontsize: int = 8,
    fontweight: str | None = None,
    occupied: list | None = None,
    zorder: int = 6,
):
    """Place a text annotation while avoiding previously placed labels."""
    if not text:
        return None
    manager = LabelManager(ax)
    manager.occupied = occupied if occupied is not None else []
    return manager.place(
        x,
        y,
        text,
        offsets=offsets,
        color=color,
        fontsize=fontsize,
        fontweight=fontweight,
        zorder=zorder,
    )


# ── Styling ─────────────────────────────────────────────────────────
def _annotation_bboxes(fig) -> list:
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    boxes = []
    for ax in fig.axes:
        for text in [ax.title, ax.xaxis.label, ax.yaxis.label]:
            if not text.get_visible() or not text.get_text().strip():
                continue
            try:
                bbox = text.get_window_extent(renderer=renderer)
            except Exception:
                continue
            if bbox.width > 0 and bbox.height > 0:
                boxes.append((text.get_text(), bbox))
        for text in ax.texts:
            if not text.get_visible() or not text.get_text().strip():
                continue
            try:
                bbox = text.get_window_extent(renderer=renderer)
            except Exception:
                continue
            if bbox.width > 0 and bbox.height > 0:
                boxes.append((text.get_text(), bbox))
        legend = ax.get_legend()
        if legend is not None:
            for text in legend.get_texts():
                if not text.get_visible() or not text.get_text().strip():
                    continue
                try:
                    bbox = text.get_window_extent(renderer=renderer)
                except Exception:
                    continue
                if bbox.width > 0 and bbox.height > 0:
                    boxes.append((text.get_text(), bbox))
    return boxes


def _assert_no_annotation_overlaps(fig, path: Path, *, padding: float = 1.5) -> None:
    boxes = _annotation_bboxes(fig)
    for idx, (left_text, left_bbox) in enumerate(boxes):
        left = left_bbox.padded(padding)
        for right_text, right_bbox in boxes[idx + 1:]:
            if left.overlaps(right_bbox.padded(padding)):
                raise RuntimeError(f"chart label overlap in {path.name}: {left_text!r} overlaps {right_text!r}")


def _save(fig, path: Path) -> None:
    _assert_no_annotation_overlaps(fig, path)
    fig.savefig(path, dpi=200, bbox_inches="tight", facecolor=fig.get_facecolor(), edgecolor="none")
    plt.close(fig)


def _style_axis(ax, title: str) -> None:
    ax.set_facecolor(BG_AXES)
    ax.set_title(title, loc="left", fontsize=16, color=TEXT_PRIMARY, fontweight="bold", pad=14)
    ax.grid(axis="y", color=GRID_COLOR, linestyle="-", linewidth=0.5, alpha=GRID_ALPHA)
    for spine in ax.spines.values():
        spine.set_color(SPINE_COLOR)
    ax.tick_params(colors=TEXT_SECONDARY, labelsize=10)
    ax.yaxis.label.set_color(TEXT_SECONDARY)
    ax.xaxis.label.set_color(TEXT_SECONDARY)


def _style_legend(ax, **kwargs) -> None:
    kwargs.pop("loc", None)
    loc = "upper right"
    kwargs.setdefault("bbox_to_anchor", (1, 1.17))
    kwargs.setdefault("borderaxespad", 0)
    kwargs.setdefault("ncol", 2)
    return ax.legend(frameon=False, loc=loc, labelcolor=TEXT_SECONDARY, fontsize=10, **kwargs)


def _annotate_bars_simple(ax, x_positions, values, fmt_fn, color=TEXT_PRIMARY, fontsize=9, occupied: list | None = None, manager: LabelManager | None = None) -> None:
    """Simpler bar annotation using axis-aware offset."""
    for xi, v in zip(x_positions, values):
        if not _is_valid_number(v):
            continue
        label = fmt_fn(v)
        if not label:
            continue
        labeler = manager or LabelManager(ax)
        if occupied is not None and manager is None:
            labeler.occupied = occupied
        labeler.place(
            xi,
            float(v),
            label,
            offsets=_expanded_offsets((0, 8), radius_steps=4),
            color=color,
            fontsize=fontsize,
        )


def _annotate_points(ax, x, y, fmt_fn=_fmt_value, color=TEXT_PRIMARY, fontsize=8, offset=(0, 8), occupied: list | None = None, manager: LabelManager | None = None) -> None:
    """Annotate line chart data points with values."""
    offsets = _expanded_offsets(offset, radius_steps=4)
    labeler = manager or LabelManager(ax)
    if occupied is not None and manager is None:
        labeler.occupied = occupied
    for xi, yi in zip(x, y):
        if not _is_valid_number(yi):
            continue
        label = fmt_fn(yi)
        if not label:
            continue
        labeler.place(xi, float(yi), label, offsets=offsets, color=color, fontsize=fontsize)


def _new_fig(figsize=(9.5, 5.2)):
    fig, ax = plt.subplots(figsize=figsize)
    fig.patch.set_facecolor(BG_FIG)
    return fig, ax


def _rows_with_columns(series: pd.DataFrame, columns: list[str], *, tail: int | None = None) -> pd.DataFrame:
    if series.empty or any(column not in series.columns for column in columns):
        return pd.DataFrame()
    df = series.dropna(subset=columns).copy()
    return df.tail(tail).copy() if tail else df


# ── Fallback ────────────────────────────────────────────────────────
def _fallback_series() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"date": "待补充", "revenue": 0, "parent_net_profit": 0, "operating_cash_flow": 0,
             "gross_margin": 0, "net_margin": 0, "debt_ratio": 0, "roe": 0}
        ]
    )


# ── Charts ──────────────────────────────────────────────────────────
def revenue_profit_chart(series: pd.DataFrame, path: Path) -> None:
    fig, ax = _new_fig()
    df = _rows_with_columns(series, ["date", "revenue", "parent_net_profit"], tail=6)
    if df.empty:
        df = _fallback_series()
    x = list(range(len(df)))
    width = 0.32
    rev = _hundred_millions(df.get("revenue", pd.Series([0] * len(df)))).tolist()
    profit = _hundred_millions(df.get("parent_net_profit", pd.Series([0] * len(df)))).tolist()

    x_rev = [i - width / 2 for i in x]
    x_profit = [i + width / 2 for i in x]
    ax.bar(x_rev, rev, width=width, color=BLUE, label="营业收入", edgecolor=BLUE_LIGHT, linewidth=0.5, zorder=3)
    ax.bar(x_profit, profit, width=width, color=GOLD, label="归母净利润", edgecolor=GOLD_LIGHT, linewidth=0.5, zorder=3)
    ax.set_xticks(x, [str(d)[:10] for d in df["date"]], rotation=20, ha="right")
    ax.set_ylabel("亿元")
    max_bar = max([value for value in rev + profit if value is not None and not (isinstance(value, float) and np.isnan(value))] or [1])
    if max_bar <= 0:
        max_bar = 1
    ax.set_ylim(0, max_bar * 1.22)
    _style_axis(ax, "营收 / 归母净利润")

    # ── Data labels ──
    label_boxes: list = []
    _annotate_bars_simple(ax, x_rev, rev, _fmt_value, color=BLUE_LIGHT, fontsize=8, occupied=label_boxes)
    _annotate_bars_simple(ax, x_profit, profit, _fmt_value, color=GOLD_LIGHT, fontsize=8, occupied=label_boxes)

    # ── YoY% on latest bars ──
    if len(rev) >= 2 and rev[-2] and rev[-2] != 0:
        yoy_rev = (rev[-1] / rev[-2] - 1) * 100
        symbol = "↑" if yoy_rev >= 0 else "↓"
        c = GREEN if yoy_rev >= 0 else RED
        _annotate_avoiding(
            ax,
            x_rev[-1],
            rev[-1],
            f"{symbol}{abs(yoy_rev):.1f}%",
            offsets=[(0, 28), (0, 42), (16, 32), (-16, 32), (24, 20), (-24, 20)],
            color=c,
            fontsize=8,
            fontweight="bold",
            occupied=label_boxes,
        )
    if len(profit) >= 2 and profit[-2] and profit[-2] != 0:
        yoy_p = (profit[-1] / profit[-2] - 1) * 100
        symbol = "↑" if yoy_p >= 0 else "↓"
        c = GREEN if yoy_p >= 0 else RED
        _annotate_avoiding(
            ax,
            x_profit[-1],
            profit[-1],
            f"{symbol}{abs(yoy_p):.1f}%",
            offsets=[(0, 28), (0, 42), (16, 32), (-16, 32), (24, 20), (-24, 20)],
            color=c,
            fontsize=8,
            fontweight="bold",
            occupied=label_boxes,
        )

    _style_legend(ax)
    _save(fig, path)


def margin_chart(series: pd.DataFrame, path: Path) -> None:
    fig, ax = _new_fig()
    df = _rows_with_columns(series, ["date", "gross_margin", "net_margin"], tail=8)
    if df.empty:
        df = _fallback_series()
    x = list(range(len(df)))
    gross = pd.to_numeric(df.get("gross_margin"), errors="coerce").tolist()
    net = pd.to_numeric(df.get("net_margin"), errors="coerce").tolist()
    ax.plot(x, gross, marker="o", markersize=6, color=BLUE, linewidth=2.4, label="毛利率", zorder=3)
    ax.plot(x, net, marker="o", markersize=6, color=GOLD, linewidth=2.4, label="净利率", zorder=3)

    ax.fill_between(x, gross, net, color=BLUE, alpha=0.08, zorder=1)

    ax.set_xticks(x, [str(d)[:10] for d in df["date"]], rotation=20, ha="right")
    ax.set_ylabel("%")
    margin_max = max([value for value in gross + net if value is not None and not (isinstance(value, float) and np.isnan(value))] or [100])
    ax.set_ylim(0, max(100, margin_max * 1.08))
    _style_axis(ax, "毛利率 / 净利率")
    labeler = LabelManager(ax)
    _annotate_points(ax, x, gross, _fmt_pct, color=BLUE_LIGHT, fontsize=8, offset=(0, 10), manager=labeler)
    _annotate_points(ax, x, net, _fmt_pct, color=GOLD_LIGHT, fontsize=8, offset=(0, -14), manager=labeler)
    mid_x = len(x) // 2
    if len(gross) > mid_x and len(net) > mid_x:
        mid_y = (gross[mid_x] + net[mid_x]) / 2 if gross[mid_x] and net[mid_x] else 0
        if mid_y > 0:
            labeler.place(
                mid_x,
                mid_y,
                "费用率区间",
                offsets=[(0, 0), (18, 0), (-18, 0), (0, 16), (0, -16), (24, 16), (-24, -16), (36, 0), (-36, 0)],
                fontsize=9,
                color=TEXT_MUTED,
            )
    _style_legend(ax, loc="lower left")
    _save(fig, path)


def cash_profit_chart(series: pd.DataFrame, path: Path) -> None:
    fig, ax = _new_fig()
    df = _rows_with_columns(series, ["date", "parent_net_profit", "operating_cash_flow"], tail=6)
    if df.empty:
        df = _fallback_series()
    x = list(range(len(df)))
    profit = _hundred_millions(df.get("parent_net_profit", pd.Series([0] * len(df)))).tolist()
    cash = _hundred_millions(df.get("operating_cash_flow", pd.Series([0] * len(df)))).tolist()
    ax.plot(x, profit, marker="o", markersize=6, color=GOLD, linewidth=2.6, label="归母净利润", zorder=3)
    ax.plot(x, cash, marker="o", markersize=6, color=BLUE, linewidth=2.6, label="经营现金流", zorder=3)

    # ── Labeled fill zones ──
    profit_arr = np.array(profit, dtype=float)
    cash_arr = np.array(cash, dtype=float)
    ax.fill_between(x, profit_arr, cash_arr, where=cash_arr >= profit_arr,
                    facecolor=CASH_SURPLUS_FILL, edgecolor=CASH_SURPLUS_EDGE,
                    linewidth=1.1, alpha=0.52, interpolate=True, label="现金流溢出")
    ax.fill_between(x, profit_arr, cash_arr, where=cash_arr < profit_arr,
                    facecolor=CASH_SHORTFALL_FILL, edgecolor=CASH_SHORTFALL_EDGE,
                    linewidth=1.1, alpha=0.52, interpolate=True, label="现金流缺口")

    valid_values = [value for value in profit + cash if _is_valid_number(value)]
    if valid_values:
        low, high = min(valid_values), max(valid_values)
        span = high - low or abs(high) or 1
        ax.set_ylim(max(0, low - span * 0.12), high + span * 0.22)

    label_boxes: list = []
    for xi, profit_value, cash_value in zip(x, profit, cash):
        if not _is_valid_number(cash_value) or not _is_valid_number(profit_value):
            continue
        cash_above = cash_value >= profit_value
        _annotate_avoiding(
            ax,
            xi,
            float(cash_value),
            _fmt_value(cash_value),
            offsets=[(0, 14 if cash_above else -18), (0, 28), (0, -30), (14, 16), (-14, 16), (14, -20), (-14, -20)],
            color=BLUE_LIGHT,
            fontsize=8,
            occupied=label_boxes,
        )
        _annotate_avoiding(
            ax,
            xi,
            float(profit_value),
            _fmt_value(profit_value),
            offsets=[(0, -18 if cash_above else 14), (0, -30), (0, 28), (-14, -20), (14, -20), (-14, 16), (14, 16)],
            color=GOLD_LIGHT,
            fontsize=8,
            occupied=label_boxes,
        )
        gap = cash_value - profit_value
        if _is_valid_number(gap) and abs(float(gap)) > 0:
            _annotate_avoiding(
                ax,
                xi,
                (float(cash_value) + float(profit_value)) / 2,
                f"差额 {gap:+.0f}亿",
                offsets=[(0, 0), (16, 0), (-16, 0), (0, 12), (0, -12)],
                color=CASH_SURPLUS_EDGE if gap >= 0 else CASH_SHORTFALL_EDGE,
                fontsize=7,
                occupied=label_boxes,
            )
    ax.set_xticks(x, [str(d)[:10] for d in df["date"]], rotation=20, ha="right")
    ax.set_ylabel("亿元")
    _style_axis(ax, "经营现金流 vs 归母净利润")
    _style_legend(ax, loc="upper left")
    _save(fig, path)


def turnover_days_chart(series: pd.DataFrame, path: Path) -> None:
    fig, ax = _new_fig()
    fields = ["receivable_turnover_days", "inventory_turnover_days", "payable_turnover_days"]
    df = series.dropna(subset=["date"]).copy() if not series.empty else _fallback_series()
    available = [field for field in fields if field in df.columns and pd.to_numeric(df[field], errors="coerce").notna().any()]
    if not available:
        df = _fallback_series()
        for field in fields:
            df[field] = 0
    else:
        df = df.dropna(subset=available, how="all").tail(8).copy()
    x = list(range(len(df)))
    labels = {
        "receivable_turnover_days": ("应收账款周转天数", BLUE, BLUE_LIGHT),
        "inventory_turnover_days": ("存货周转天数", GOLD, GOLD_LIGHT),
        "payable_turnover_days": ("应付账款周转天数", GREEN, CASH_SURPLUS_EDGE),
    }
    label_boxes: list = []
    valid_values = []
    plotted: list[tuple[list[float], str]] = []
    for field in fields:
        values = pd.to_numeric(df.get(field, pd.Series([np.nan] * len(df))), errors="coerce").tolist()
        if not any(_is_valid_number(value) for value in values):
            continue
        name, color, label_color = labels[field]
        ax.plot(x, values, marker="o", markersize=5, color=color, linewidth=2.2, label=name, zorder=3)
        plotted.append((values, label_color))
        valid_values.extend([float(value) for value in values if _is_valid_number(value)])
    if valid_values:
        max_days = max(valid_values)
        ax.set_ylim(0, (max_days if max_days > 0 else 1) * 1.22)
    ax.set_xticks(x, [str(d)[:10] for d in df["date"]], rotation=20, ha="right")
    ax.set_ylabel("天")
    _style_axis(ax, "营运资本周转天数")
    _style_legend(ax, loc="upper left")
    for values, label_color in plotted:
        _annotate_points(ax, x, values, _fmt_days, color=label_color, fontsize=8, occupied=label_boxes)
    _save(fig, path)


def accrual_chart(series: pd.DataFrame, path: Path) -> None:
    fig, ax = _new_fig()
    df = _rows_with_columns(series, ["date", "accrual_profit"], tail=6)
    if df.empty:
        df = _fallback_series()
        df["accrual_profit"] = 0
        df["accrual_ratio"] = 0
    x = list(range(len(df)))
    accrual = _hundred_millions(df.get("accrual_profit", pd.Series([0] * len(df)))).tolist()
    ratio = pd.to_numeric(df.get("accrual_ratio", pd.Series([np.nan] * len(df))), errors="coerce").tolist()
    colors = [CASH_SHORTFALL_FILL if value >= 0 else CASH_SURPLUS_FILL for value in accrual]
    edges = [CASH_SHORTFALL_EDGE if value >= 0 else CASH_SURPLUS_EDGE for value in accrual]
    ax.bar(x, accrual, width=0.42, color=colors, edgecolor=edges, linewidth=0.7, alpha=0.82, label="应计利润", zorder=3)
    ax.axhline(0, color=TEXT_MUTED, linewidth=1, alpha=0.6, zorder=2)
    valid_values = [float(value) for value in accrual if _is_valid_number(value)]
    if valid_values:
        low, high = min(valid_values), max(valid_values)
        span = high - low or abs(high) or 1
        ax.set_ylim(low - span * 0.18, high + span * 0.24)

    ax2 = ax.twinx()
    ax2.plot(x, ratio, marker="o", markersize=5, color=GOLD, linewidth=2.2, label="应计利润/总资产", zorder=4)
    ax2.tick_params(colors=TEXT_SECONDARY, labelsize=10)
    ax2.yaxis.label.set_color(TEXT_SECONDARY)
    ax2.spines["right"].set_color(SPINE_COLOR)
    ax2.set_ylabel("%")
    valid_ratio = [float(value) for value in ratio if _is_valid_number(value)]
    if valid_ratio:
        low, high = min(valid_ratio), max(valid_ratio)
        span = high - low or abs(high) or 1
        ax2.set_ylim(low - span * 0.20, high + span * 0.25)
    ax.set_xticks(x, [str(d)[:10] for d in df["date"]], rotation=20, ha="right")
    ax.set_ylabel("亿元")
    _style_axis(ax, "应计利润分析")
    lines, labels = ax.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax.legend(
        lines + lines2,
        labels + labels2,
        frameon=False,
        loc="upper right",
        bbox_to_anchor=(1, 1.17),
        borderaxespad=0,
        ncol=2,
        labelcolor=TEXT_SECONDARY,
        fontsize=10,
    )
    label_boxes: list = []
    _annotate_bars_simple(ax, x, accrual, _fmt_value, color=TEXT_PRIMARY, fontsize=8, occupied=label_boxes)
    _annotate_points(ax2, x, ratio, _fmt_pct, color=GOLD_LIGHT, fontsize=8, offset=(0, 10), occupied=label_boxes)
    _save(fig, path)


def debt_ratio_chart(series: pd.DataFrame, path: Path) -> None:
    fig, ax = _new_fig()
    df = _rows_with_columns(series, ["date", "debt_ratio"], tail=8)
    if df.empty:
        df = _fallback_series()
    x = list(range(len(df)))
    ratio = pd.to_numeric(df.get("debt_ratio"), errors="coerce").fillna(0).tolist()
    ax.plot(x, ratio, marker="o", markersize=6, color=BLUE, linewidth=2.6, zorder=3)
    ax.fill_between(x, 0, ratio, color=BLUE, alpha=0.10, zorder=1)

    # ── Reference lines ──
    y_max = max(ratio) if ratio else 30
    labeler = LabelManager(ax)
    if y_max < 45:
        ax.axhline(y=50, color=GOLD, linestyle="--", linewidth=1, alpha=0.5, zorder=2)
        labeler.place(len(x) - 0.5, 50.5, "参考线 50%", offsets=[(-4, 4), (-22, 4), (-4, 16), (-22, 16)], fontsize=8, color=GOLD)
    if y_max < 65:
        ax.axhline(y=70, color=RED, linestyle="--", linewidth=1, alpha=0.5, zorder=2)
        labeler.place(len(x) - 0.5, 70.5, "参考线 70%", offsets=[(-4, 4), (-22, 4), (-4, 16), (-22, 16)], fontsize=8, color=RED)

    ax.set_xticks(x, [str(d)[:10] for d in df["date"]], rotation=20, ha="right")
    ax.set_ylabel("%")
    _style_axis(ax, "资产负债率趋势")
    _annotate_points(ax, x, ratio, _fmt_pct, color=TEXT_PRIMARY, fontsize=9, offset=(0, 10), manager=labeler)
    _save(fig, path)


def valuation_peer_chart(peers: pd.DataFrame, path: Path) -> None:
    fig, ax = _new_fig()
    df = peers.copy()
    pe = pd.to_numeric(df.get("pe"), errors="coerce")
    pb = pd.to_numeric(df.get("pb"), errors="coerce")
    df = df.loc[pe.notna() & pb.notna()].copy()
    pe = pd.to_numeric(df.get("pe"), errors="coerce")
    pb = pd.to_numeric(df.get("pb"), errors="coerce")
    cap = pd.to_numeric(df.get("market_cap"), errors="coerce").fillna(1)
    sizes = (cap / cap.max()).clip(lower=0.08) * 1000

    # ── Highlight target company (first row) ──
    colors = [GOLD if i == 0 else BLUE for i in range(len(df))]
    edge_colors = [GOLD_LIGHT if i == 0 else SPINE_COLOR for i in range(len(df))]
    edge_widths = [2.5 if i == 0 else 1.0 for i in range(len(df))]

    for idx in range(len(df)):
        ax.scatter(
            pe.iloc[idx], pb.iloc[idx],
            s=sizes.iloc[idx], c=colors[idx],
            edgecolors=edge_colors[idx], linewidth=edge_widths[idx],
            alpha=0.85 if idx == 0 else 0.65, zorder=4 if idx == 0 else 3,
        )
        # ── Glow for target ──
        if idx == 0:
            ax.scatter(pe.iloc[idx], pb.iloc[idx], s=sizes.iloc[idx] * 1.8,
                       c=GOLD, alpha=0.12, edgecolors="none", zorder=2)

    # ── Industry average reference lines ──
    avg_pe = pe.mean()
    avg_pb = pb.mean()
    ax.axvline(x=avg_pe, color=TEXT_MUTED, linestyle=":", linewidth=1, alpha=0.4, zorder=1)
    ax.axhline(y=avg_pb, color=TEXT_MUTED, linestyle=":", linewidth=1, alpha=0.4, zorder=1)
    ax.set_xlabel("PE")
    ax.set_ylabel("PB")
    ax.margins(x=0.15, y=0.20)
    _style_axis(ax, "PE / PB 同行对比")
    labeler = LabelManager(ax)
    labeler.place(avg_pe, ax.get_ylim()[0] + (ax.get_ylim()[1] - ax.get_ylim()[0]) * 0.03, f"均值PE {avg_pe:.1f}x", offsets=[(0, 6), (18, 6), (-18, 6), (0, 18)], fontsize=7, color=TEXT_MUTED)

    # ── Direct labels with collision avoidance ──
    for idx, row in df.reset_index(drop=True).iterrows():
        name = str(row.get("name") or row.get("code"))
        is_target = idx == 0
        offsets = [
            (14, 8), (-14, 8), (14, -12), (-14, -12),
            (0, 20), (0, -24), (28, 0), (-28, 0),
            (24, 18), (-24, 18), (24, -22), (-24, -22),
        ]
        _annotate_avoiding(
            ax,
            float(pe.iloc[idx]),
            float(pb.iloc[idx]),
            name,
            offsets=offsets,
            color=GOLD_LIGHT if is_target else TEXT_SECONDARY,
            fontsize=11 if is_target else 8,
            fontweight="bold" if is_target else None,
            occupied=labeler.occupied,
            zorder=7,
        )
    _save(fig, path)


def roe_chart(series: pd.DataFrame, path: Path) -> None:
    fig, ax = _new_fig()
    df = _rows_with_columns(series, ["date", "roe"], tail=8)
    if df.empty:
        df = _fallback_series()
    x = list(range(len(df)))
    roe_vals = pd.to_numeric(df.get("roe"), errors="coerce").fillna(0).tolist()
    ax.bar(x, roe_vals, color=BLUE, edgecolor=BLUE_LIGHT, linewidth=0.5, zorder=3)

    # ── Reference line ──
    ax.axhline(y=15, color=GOLD, linestyle="--", linewidth=1, alpha=0.5, zorder=2)
    labeler = LabelManager(ax)
    labeler.place(len(x) - 0.5, 15.3, "参考线 15%", offsets=[(-4, 4), (-22, 4), (-4, 16), (-22, 16)], fontsize=8, color=GOLD)

    ax.set_xticks(x, [str(d)[:10] for d in df["date"]], rotation=20, ha="right")
    ax.set_ylabel("%")
    _style_axis(ax, "ROE 趋势")
    _annotate_bars_simple(ax, x, roe_vals, _fmt_pct, color=TEXT_PRIMARY, fontsize=9, manager=labeler)
    _save(fig, path)


def event_timeline_chart(events: pd.DataFrame, path: Path) -> None:
    fig, ax = _new_fig(figsize=(9.5, 4.5))
    df = events.head(8).copy()
    if df.empty:
        df = pd.DataFrame([{"公告时间": "", "公告标题": "未取到公告"}])
    y = list(range(len(df)))
    ax.scatter([1] * len(df), y, color=GOLD, s=80, zorder=3, edgecolors=GOLD_LIGHT, linewidth=1)
    ax.vlines(1, min(y), max(y), color=BLUE, linewidth=2, zorder=2)
    labeler = LabelManager(ax)
    for idx, row in df.reset_index(drop=True).iterrows():
        label = _strip_html_tags(row.get("公告标题") or row.get("标题") or "公告")[:34]
        event_date = str(row.get("公告时间") or row.get("日期") or "")
        labeler.place(1.03, y[idx], f"{event_date}  {label}", offsets=[(0, 0), (0, 12), (0, -12), (18, 0), (18, 12), (18, -12)], fontsize=9, color=TEXT_PRIMARY)
    ax.set_xlim(0.9, 1.9)
    ax.set_ylim(-1, len(df))
    ax.axis("off")
    ax.set_title("公告事件时间轴", loc="left", fontsize=16, color=TEXT_PRIMARY, fontweight="bold")
    _save(fig, path)


def shareholder_chart(shareholders: pd.DataFrame, path: Path) -> None:
    fig, ax = _new_fig()
    df = shareholders.head(8).copy()
    if df.empty:
        df = pd.DataFrame([{"holder": "数据缺失", "ratio": 0}])
    name_col = next((c for c in df.columns if "股东" in str(c) or "holder" in str(c).lower()), df.columns[0])
    ratio_col = next((c for c in df.columns if "比例" in str(c) or "持股占" in str(c) or "ratio" in str(c).lower()), None)
    values = pd.to_numeric(df[ratio_col], errors="coerce").fillna(0).tolist() if ratio_col else [0] * len(df)
    names = df[name_col].astype(str).str.slice(0, 14).tolist()
    bars = ax.barh(names, values, color=BLUE, edgecolor=BLUE_LIGHT, linewidth=0.5, zorder=3)
    ax.invert_yaxis()

    # ── Value labels ──
    labeler = LabelManager(ax)
    for bar, v in zip(bars, values):
        if v > 0:
            labeler.place(
                bar.get_width(),
                bar.get_y() + bar.get_height() / 2,
                f"{v:.1f}%",
                offsets=[(8, 0), (16, 0), (8, 10), (8, -10), (24, 10), (24, -10)],
                fontsize=9,
                color=TEXT_PRIMARY,
            )

    ax.set_xlabel("%")
    _style_axis(ax, "股东结构")
    _save(fig, path)


def render_all_charts(data: dict[str, Any], chart_dir: Path, depth: str = "quick") -> dict[str, str]:
    configure_fonts()
    chart_dir.mkdir(parents=True, exist_ok=True)
    series = pd.DataFrame(data.get("financial", {}).get("series", []))
    peers = pd.DataFrame(data.get("peers", []))
    events = pd.DataFrame(data.get("announcements", []))
    shareholders = pd.DataFrame(data.get("shareholders", []))

    profile = data.get("financial", {}).get("reporting_profile", {})
    is_financial = profile.get("type") in ["bank", "insurance", "financial"]

    chart_paths = {
        "revenue_profit": chart_dir / "01_revenue_profit.png",
        "debt_ratio": chart_dir / "04_debt_ratio.png",
    }
    if not is_financial:
        chart_paths["margins"] = chart_dir / "02_margins.png"
        chart_paths["cash_profit"] = chart_dir / "03_cash_profit.png"
        chart_paths["turnover_days"] = chart_dir / "05_turnover_days.png"
        chart_paths["accrual"] = chart_dir / "06_accrual.png"

    revenue_profit_chart(series, chart_paths["revenue_profit"])
    debt_ratio_chart(series, chart_paths["debt_ratio"])

    if not is_financial:
        margin_chart(series, chart_paths["margins"])
        cash_profit_chart(series, chart_paths["cash_profit"])
        turnover_days_chart(series, chart_paths["turnover_days"])
        accrual_chart(series, chart_paths["accrual"])
    peer_pe = pd.to_numeric(peers.get("pe"), errors="coerce") if not peers.empty else pd.Series(dtype=float)
    peer_pb = pd.to_numeric(peers.get("pb"), errors="coerce") if not peers.empty else pd.Series(dtype=float)
    if not peers.empty and (peer_pe.notna() & peer_pb.notna()).any():
        chart_paths["valuation_peers"] = chart_dir / "07_valuation_peers.png"
        valuation_peer_chart(peers, chart_paths["valuation_peers"])

    if depth == "full":
        chart_paths["roe"] = chart_dir / "08_roe.png"
        chart_paths["events"] = chart_dir / "09_events.png"
        chart_paths["shareholders"] = chart_dir / "10_shareholders.png"
        roe_chart(series, chart_paths["roe"])
        event_timeline_chart(events, chart_paths["events"])
        shareholder_chart(shareholders, chart_paths["shareholders"])

    return {key: str(path) for key, path in chart_paths.items()}

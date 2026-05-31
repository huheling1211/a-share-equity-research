#!/usr/bin/env python3
"""Offline quality gate for the A-share equity research skill."""

from __future__ import annotations

import compileall
import json
from pathlib import Path
import subprocess
import sys
import tempfile


SKILL_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = SKILL_ROOT.parents[1] if SKILL_ROOT.parent.name == "skill" else SKILL_ROOT
BUILD_SCRIPT = SKILL_ROOT / "scripts" / "build_report.py"

HTML_BANNED_TERMS = [
    "N/A",
    "十亿元",
    "google" + "apis",
    "g" + "static",
    "&lt;em&gt;",
    "<em>",
    "ZERO-THRESHOLD",
    "0 门槛无 token",
    "公告 / 研报",
    "研报 / 新闻",
    "research" + "_report",
    "stock_research" + "_report",
]

SOURCE_BANNED_TERMS = [
    "import " + "tushare",
    "from " + "tushare",
    "pro" + "_api(",
    "stock_research" + "_report_em",
    "reportapi" + ".eastmoney.com",
    "google" + "apis",
    "g" + "static",
    "marker = " + "str(idx)",
    "legend" + "_items",
]


def fail(message: str) -> None:
    raise SystemExit(f"QUALITY CHECK FAILED: {message}")


def scan_source() -> None:
    for path in SKILL_ROOT.rglob("*"):
        if not path.is_file() or path.suffix not in {".py", ".md", ".html", ".yaml", ".yml"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for term in SOURCE_BANNED_TERMS:
            if term in text:
                fail(f"banned source term {term!r} in {path}")


def check_non_demo_fallback_policy() -> None:
    source = (SKILL_ROOT / "scripts" / "fetch_public_data.py").read_text(encoding="utf-8")
    akshare_block = source[source.find("ak, ak_error = _import_akshare()"):]
    if "return demo_data" in akshare_block or "data = demo_data(period=period)" in akshare_block:
        fail("non-demo mode must not fall back to synthetic demo financial data when AkShare is unavailable")


def check_open_source_policy_hooks() -> None:
    fetch_source = (SKILL_ROOT / "scripts" / "fetch_public_data.py").read_text(encoding="utf-8")
    report_source = (SKILL_ROOT / "scripts" / "build_report.py").read_text(encoding="utf-8")
    required_fetch_hooks = [
        "BUILTIN_SAMPLE_PEER_GROUPS",
        "peers.auto_group",
        "peers.snapshot_group",
        "peers.sample_group",
        "peers.explicit_group",
        "quick mode skips slower announcement wrapper",
        "quick mode does not wait for slow AkShare financial fallback",
        "PUBLIC_SOURCE_EASTMONEY_PUSH2",
        "operating_cash_flow_to_parent_net_profit",
        "TOTAL_PARENT_EQUITY",
    ]
    for hook in required_fetch_hooks:
        if hook not in fetch_source:
            fail(f"open-source policy hook missing from fetch_public_data.py: {hook}")
    if "DEFAULT_PEER_GROUPS" in fetch_source:
        fail("peer fallback must be labeled as sample fallback, not default peer groups")
    for hook in ["peers.sample_group", "peers.snapshot_group", "peers.auto_group", "announcements"]:
        if hook not in report_source:
            fail(f"report output no longer surfaces source-policy note: {hook}")


def build_demo(output_dir: Path) -> Path:
    command = [
        sys.executable,
        str(BUILD_SCRIPT),
        "--demo",
        "--format",
        "html",
        "--depth",
        "full",
        "--quiet",
        "--output-dir",
        str(output_dir),
    ]
    result = subprocess.run(command, cwd=SKILL_ROOT, text=True, capture_output=True, timeout=90)
    if result.returncode != 0:
        fail(result.stderr or result.stdout)
    report = output_dir / "600519_2025A_report.html"
    if not report.exists():
        fail("demo report was not created")
    return report


def inspect_output(report: Path) -> None:
    html = report.read_text(encoding="utf-8")
    for term in HTML_BANNED_TERMS:
        if term in html:
            fail(f"banned HTML term {term!r} in {report}")

    prefix = report.with_name(report.name.replace("_report.html", ""))
    source_path = prefix.with_name(prefix.name + "_data_sources.json")
    checks_path = prefix.with_name(prefix.name + "_source_checks.json")
    missing_path = prefix.with_name(prefix.name + "_missing_fields.md")
    chart_dir = prefix.with_name(prefix.name + "_charts")
    if not source_path.exists() or not checks_path.exists() or not missing_path.exists() or not chart_dir.is_dir():
        fail("expected source, missing-field, or chart outputs are absent")

    source_records = json.loads(source_path.read_text(encoding="utf-8"))
    core_fields = {
        "snapshot.latest_price",
        "snapshot.market_cap",
        "valuation.pe",
        "valuation.pb",
        "financial.latest.revenue",
        "financial.latest.parent_net_profit",
        "financial.latest.operating_cash_flow",
    }
    present = {item.get("field") for item in source_records}
    missing = sorted(core_fields - present)
    if missing:
        fail(f"source ledger missing core fields: {', '.join(missing)}")

    charts = sorted(chart_dir.glob("*.png"))
    if len(charts) < 9:
        fail("expected full-mode chart PNGs")
    for chart in charts:
        if chart.stat().st_size < 20_000:
            fail(f"chart appears too small or blank: {chart}")


def main() -> int:
    if not compileall.compile_dir(SKILL_ROOT / "scripts", quiet=1):
        fail("Python compilation failed")
    scan_source()
    check_non_demo_fallback_policy()
    check_open_source_policy_hooks()
    tests_dir = PROJECT_ROOT / "tests"
    if tests_dir.is_dir():
        result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(tests_dir)], cwd=PROJECT_ROOT, text=True, capture_output=True, timeout=120)
        if result.returncode != 0:
            fail(result.stderr or result.stdout)
    with tempfile.TemporaryDirectory(prefix="a_share_quality_") as tmp:
        report = build_demo(Path(tmp))
        inspect_output(report)
    print("Quality check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

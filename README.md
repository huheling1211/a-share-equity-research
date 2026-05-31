# A-Share Equity Research

Zero-threshold A-share financial report generator for Codex skills. It turns a natural-language request such as `分析 600519 2025 年报` into a self-contained HTML dashboard, PNG charts, field-level data-source records, and a missing-field note.

The project intentionally avoids token-gated, points-based, registration-only, and paid data providers. It does not use Tushare.

## Features

- Natural-language input for stock code/name and report period.
- Standard A-share reporting periods: `YYYYA`, `YYYYQ1`, `YYYYQ2`, `YYYYQ3`.
- Annual, Q1, half-year, and first-three-quarters cumulative reporting conventions.
- Public data only: AkShare wrappers, CNINFO announcements, EastMoney public financial tables, Tencent/Sina public quote fallbacks.
- Self-contained HTML with offline CSS and local PNG charts.
- Field-level provenance in `*_data_sources.json`.
- Clear missing-field notes in `*_missing_fields.md`.
- Reporting-profile aware field applicability: banks, insurers, and other financial companies do not get industrial working-capital metrics mislabeled as missing data.
- System-level chart-label collision avoidance for bar, line, and scatter-style annotations.
- Objective accrual-profit, working-capital turnover, and 3-year CAGR metrics when public fields are available.
- Peer valuation charts directly label company names; numbered point legends are intentionally avoided.
- No sell-side research report fetching in v1.

## Install

macOS / Linux:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

Windows PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Usage

Run from the repository root:

```bash
python skill/a-share-equity-research/scripts/build_report.py "分析 600519 2025 年报" --format html --depth quick
python skill/a-share-equity-research/scripts/build_report.py "分析 贵州茅台 2025 一季报" --format html --depth quick
python skill/a-share-equity-research/scripts/build_report.py "分析 比亚迪" --period 2025Q3 --format html --depth quick
```

Useful options:

```bash
--period 2025A | 2025Q1 | 2025Q2 | 2025Q3
--peers 000858,000568
--format html | md
--depth quick | full
--output-dir output
--benchmark-sources
--demo
--quiet
```

If `--peers` is omitted, the script first tries to auto-select same-industry peers from public EastMoney industry-board data and rank them by market-cap proximity. If the live EastMoney endpoints are unavailable or time out, it will automatically fall back to a local offline snapshot (`assets/industry_peers.json`). Built-in peer groups are only a labeled sample fallback if the snapshot also fails. Explicit `--peers` always overrides automatic selection. `quick` mode uses short source timeouts, skips slower announcement wrappers, and does not wait for slow AkShare financial fallbacks when the direct EastMoney path is incomplete; use `--depth full` when you need slower fallback sources, announcement context, and shareholder context.
`--benchmark-sources` runs slower optional source probes and records timing in `*_source_checks.json`; default quick mode uses the fastest valid public path and does not wait for benchmark-only probes.

To resume an interrupted offline industry peer snapshot build or add newly
discovered boards, run the snapshot generator script:

```bash
python skill/a-share-equity-research/scripts/generate_industry_snapshot.py
```

To fully refresh existing boards and point-in-time market-cap values, use:

```bash
python skill/a-share-equity-research/scripts/generate_industry_snapshot.py --full
```

## Outputs

By default, reports are written to `output/`:

```text
output/{code}_{period}_report.html
output/{code}_{period}_charts/*.png
output/{code}_{period}_data_sources.json
output/{code}_{period}_source_checks.json
output/{code}_{period}_missing_fields.md
```

Generated report folders are ignored by git. The curated offline demo is under `examples/demo_output/`.

## Quality Gate

Before publishing changes, run the offline quality check:

```bash
python skill/a-share-equity-research/scripts/quality_check.py
```

The check compiles Python files, builds a demo report without network access, verifies that required artifacts exist, rejects old placeholder strings and external font links, and checks that core fields have source records.

For release prep, also run the standard-library tests:

```bash
python -m unittest discover -s tests
```

See `RELEASE_CHECKLIST.md` for the full pre-release checklist.

## Data Policy

- No Tushare, no token, no points, no paid database.
- No private account or live-trading state files.
- No sell-side research-report fetching in v1.
- Non-demo report generation must not substitute synthetic demo financial data when a public source fails; missing fields are reported instead.
- If a public endpoint fails, the report should degrade gracefully and record the issue instead of inventing facts.
- Public web interfaces can change; data-source tracking is part of the product, not an optional debug file.

## License

The project source code and original documentation are licensed under the MIT
License.

The bundled offline industry peer snapshot is a third-party-data-derived
research artifact and is not licensed under MIT. Public accessibility of an
endpoint does not by itself imply permission to redistribute, republish, or
use its data commercially. Review
[`skill/a-share-equity-research/assets/DATA_NOTICE.md`](skill/a-share-equity-research/assets/DATA_NOTICE.md)
before redistributing the snapshot or using it commercially.

## Compatibility

- Supported operating systems: macOS, Windows, and Linux with Python 3.10+.
- The scripts use `pathlib` and do not require shell-specific commands at runtime.
- Chinese chart text uses local system fonts. The renderer checks common macOS, Windows, and Linux CJK fonts, including PingFang SC, Microsoft YaHei, SimHei, Noto Sans CJK SC, and Arial Unicode MS.
- Generated HTML reports are static files and can be opened directly in modern browsers.

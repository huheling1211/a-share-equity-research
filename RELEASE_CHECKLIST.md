# Release Checklist

Use this before publishing a public tag or sharing the repo.

1. Run the offline quality gate:
   ```bash
   python skill/a-share-equity-research/scripts/quality_check.py
   ```
2. Run the standard-library tests:
   ```bash
   python -m unittest discover -s tests
   ```
3. Optionally run one live quick report and confirm it writes HTML, charts, source checks, and missing-field notes:
   ```bash
   python skill/a-share-equity-research/scripts/build_report.py "分析 600519 2025 年报" --format html --depth quick --output-dir /tmp/a_share_live_check
   ```
4. Check the tree before committing:
   ```bash
   git status --short
   git diff --stat
   ```
5. Commit only source, docs, skill assets, and curated examples. Generated ad hoc report folders should stay ignored by `.gitignore`.
6. Keep `skill/a-share-equity-research/assets/DATA_NOTICE.md` bundled with
   `industry_peers.json`. Confirm that the snapshot still contains
   `data_notice` and `license_scope` metadata after any refresh.
7. Before redistributing a refreshed third-party-data-derived snapshot or using
   it commercially, review the applicable source terms and obtain any required
   permissions from the relevant data rights holders.

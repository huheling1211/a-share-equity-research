# Changelog

## Unreleased

- Added a third-party data notice for the bundled offline industry peer snapshot.
- Clarified that the repository MIT License covers source code and original
  documentation, not third-party-data-derived snapshot content.
- Documented the difference between checkpoint/resume snapshot updates and a
  full `--full` refresh.

## 0.1.0 - 2026-05-26

Initial open-source Codex Skill release.

- Added zero-threshold A-share equity research workflow with no Tushare, token, points, registration-only, or paid data-source requirements.
- Added natural-language report generation for standard A-share periods: annual, Q1, half-year, and Q3 cumulative reports.
- Added public-data collection through AkShare wrappers, CNINFO announcements, EastMoney financial tables, Tencent quotes, and Sina fallback endpoints.
- Added field-level source tracking through `*_data_sources.json` and missing-field reporting through `*_missing_fields.md`.
- Added Classic Investment Banking Blue HTML dashboard output with local PNG charts.
- Added system-level chart annotation collision avoidance for reusable report rendering.
- Added offline `quality_check.py` gate for demo rendering, banned-string checks, and artifact validation.
- Excluded sell-side research report fetching from v1 by design.

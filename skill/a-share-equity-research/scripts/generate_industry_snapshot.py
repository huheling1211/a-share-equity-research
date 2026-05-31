#!/usr/bin/env python3
"""Generate a local industry peers snapshot from EastMoney push2 API.

This script fetches EastMoney industry boards and their top constituents,
producing assets/industry_peers.json for offline peer discovery fallback.
It merges multiple board selectors because EastMoney has moved core
industry boards between selector families over time.

Supports checkpoint/resume: if a snapshot already exists, only re-fetches
boards that are missing from it.  Every successfully-fetched board is
persisted to disk immediately so progress is never lost.

Usage:
    python3 generate_industry_snapshot.py           # checkpoint/resume
    python3 generate_industry_snapshot.py --full     # force full refresh

The output file is written to:
    skill/a-share-equity-research/assets/industry_peers.json
"""

from __future__ import annotations

import json
import random
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
ASSETS_DIR = SCRIPT_DIR.parent / "assets"
OUTPUT_PATH = ASSETS_DIR / "industry_peers.json"

HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}
BOARD_TIMEOUT = 10
CONSTITUENT_TIMEOUT = 10
TOP_N_PER_BOARD = 15
SLEEP_BETWEEN = 2.5  # seconds between board constituent fetches (conservative)
MAX_RETRIES = 3       # retries per board request
CONSECUTIVE_FAIL_THRESHOLD = 10  # abort after this many consecutive failures

# --------------------------------------------------------------------------- #
#  Board selectors — only confirmed *industry* sources, NO concept (t:4).
# --------------------------------------------------------------------------- #
BOARD_SELECTORS = [
    {
        "name": "eastmoney_core_or_sw_industry",
        "fs": "m:90 t:3 f:!50",
        "provider": "eastmoney",
        "tier": "core_industry",
    },
    {
        "name": "eastmoney_sub_industry",
        "fs": "m:90 t:2 f:!50",
        "provider": "eastmoney",
        "tier": "sub_industry",
    },
]

# --------------------------------------------------------------------------- #
#  Curated core fallback — human-verified seeds for industries that are
#  historically difficult to fetch.  Marked provider="curated" and
#  source_type="curated_core_fallback" so they are never confused with
#  live EastMoney data.
# --------------------------------------------------------------------------- #
CURATED_CORE_BOARDS = [
    {
        "board_code": "CUR_BANK",
        "industry": "银行",
        "provider": "curated",
        "tier": "core_industry",
        "selector": "curated_core_fallback",
        "source_type": "curated_core_fallback",
        "constituents": [
            {"code": "601398", "name": "工商银行", "market_cap": None},
            {"code": "601939", "name": "建设银行", "market_cap": None},
            {"code": "601288", "name": "农业银行", "market_cap": None},
            {"code": "601988", "name": "中国银行", "market_cap": None},
            {"code": "601328", "name": "交通银行", "market_cap": None},
            {"code": "600036", "name": "招商银行", "market_cap": None},
            {"code": "601166", "name": "兴业银行", "market_cap": None},
            {"code": "600000", "name": "浦发银行", "market_cap": None},
        ],
    },
    {
        "board_code": "CUR_PRECIOUS_METALS",
        "industry": "贵金属",
        "provider": "curated",
        "tier": "core_industry",
        "selector": "curated_core_fallback",
        "source_type": "curated_core_fallback",
        "constituents": [
            {"code": "601899", "name": "紫金矿业", "market_cap": None},
            {"code": "600547", "name": "山东黄金", "market_cap": None},
            {"code": "600489", "name": "中金黄金", "market_cap": None},
            {"code": "000975", "name": "山金国际", "market_cap": None},
            {"code": "002155", "name": "湖南黄金", "market_cap": None},
            {"code": "600988", "name": "赤峰黄金", "market_cap": None},
            {"code": "601168", "name": "西部矿业", "market_cap": None},
            {"code": "000630", "name": "铜陵有色", "market_cap": None},
        ],
    },
    {
        "board_code": "CUR_WHITE_GOODS",
        "industry": "白色家电",
        "provider": "curated",
        "tier": "core_industry",
        "selector": "curated_core_fallback",
        "source_type": "curated_core_fallback",
        "constituents": [
            {"code": "000651", "name": "格力电器", "market_cap": None},
            {"code": "000333", "name": "美的集团", "market_cap": None},
            {"code": "600690", "name": "海尔智家", "market_cap": None},
            {"code": "000921", "name": "海信家电", "market_cap": None},
            {"code": "002508", "name": "老板电器", "market_cap": None},
            {"code": "002032", "name": "苏泊尔", "market_cap": None},
            {"code": "603868", "name": "飞科电器", "market_cap": None},
        ],
    },
    {
        "board_code": "CUR_LIQUOR",
        "industry": "酿酒行业",
        "provider": "curated",
        "tier": "core_industry",
        "selector": "curated_core_fallback",
        "source_type": "curated_core_fallback",
        "constituents": [
            {"code": "600519", "name": "贵州茅台", "market_cap": None},
            {"code": "000858", "name": "五粮液", "market_cap": None},
            {"code": "000568", "name": "泸州老窖", "market_cap": None},
            {"code": "600809", "name": "山西汾酒", "market_cap": None},
            {"code": "002304", "name": "洋河股份", "market_cap": None},
            {"code": "000596", "name": "古井贡酒", "market_cap": None},
            {"code": "603369", "name": "今世缘", "market_cap": None},
        ],
    },
    {
        "board_code": "CUR_SECURITIES",
        "industry": "证券",
        "provider": "curated",
        "tier": "core_industry",
        "selector": "curated_core_fallback",
        "source_type": "curated_core_fallback",
        "constituents": [
            {"code": "600030", "name": "中信证券", "market_cap": None},
            {"code": "601211", "name": "国泰君安", "market_cap": None},
            {"code": "600999", "name": "招商证券", "market_cap": None},
            {"code": "601688", "name": "华泰证券", "market_cap": None},
            {"code": "600837", "name": "海通证券", "market_cap": None},
            {"code": "601066", "name": "中信建投", "market_cap": None},
            {"code": "000166", "name": "申万宏源", "market_cap": None},
        ],
    },
]


# --------------------------------------------------------------------------- #
#  Preferred-industry priority rules
# --------------------------------------------------------------------------- #
_TIER_PRIORITY = {
    "core_industry": 0,
    "industry": 1,
    "sub_industry": 2,
}


def choose_preferred_industry(board_refs: list[dict]) -> str | None:
    """Pick the single best industry label from a list of board references.

    Priority order (lowest number wins):
      1. provider=eastmoney + tier=core_industry
      2. provider=eastmoney + tier=industry
      3. provider=eastmoney + tier=sub_industry
      4. provider=curated (any tier)
      5. anything else

    concept tier is excluded entirely.
    """
    if not board_refs:
        return None

    def _sort_key(ref: dict) -> tuple:
        # Exclude concept boards
        if ref.get("tier") == "concept":
            return (999, 999, "")
        provider_rank = 0 if ref.get("provider") == "eastmoney" else 1
        tier_rank = _TIER_PRIORITY.get(ref.get("tier", ""), 3)
        return (provider_rank, tier_rank, ref.get("industry", ""))

    candidates = [r for r in board_refs if r.get("tier") != "concept"]
    if not candidates:
        return None
    best = min(candidates, key=_sort_key)
    return best.get("industry")


# --------------------------------------------------------------------------- #
#  Helpers
# --------------------------------------------------------------------------- #
def _num(value) -> Optional[float]:
    try:
        v = float(value)
        return v if v == v else None  # NaN check
    except (TypeError, ValueError):
        return None


def _fetch_board_page(selector: dict, page: int) -> tuple[list[dict], int]:
    response = requests.get(
        "http://17.push2.eastmoney.com/api/qt/clist/get",
        params={
            "pn": str(page),
            "pz": "200",
            "po": "1",
            "np": "1",
            "ut": "bd1d9ddb04089700cf9c27f6f7426281",
            "fltt": "2",
            "invt": "2",
            "fid": "f3",
            "fs": selector["fs"],
            "fields": "f12,f14,f20",
        },
        headers=HEADERS,
        timeout=BOARD_TIMEOUT,
    )
    response.raise_for_status()
    data = response.json().get("data", {})
    return data.get("diff", []) or [], int(data.get("total") or 0)


RETRY_BACKOFFS = [5.0, 15.0, 30.0]  # seconds; index = attempt-1


def fetch_all_boards() -> list[dict]:
    """Fetch and merge industry boards from EastMoney push2."""
    boards_by_code: dict[str, dict] = {}
    selector_errors: list[str] = []
    for selector in BOARD_SELECTORS:
        selector_name = selector["name"]
        provider = selector["provider"]
        tier = selector["tier"]
        selector_count = 0
        page = 1
        while True:
            for attempt in range(1, MAX_RETRIES + 1):
                try:
                    rows, total = _fetch_board_page(selector, page)
                    break
                except Exception as exc:
                    if attempt < MAX_RETRIES:
                        wait = RETRY_BACKOFFS[min(attempt - 1, len(RETRY_BACKOFFS) - 1)] + random.uniform(0.5, 1.5)
                        print(f"  Board list {selector_name} page {page} attempt {attempt} failed, retrying in {wait:.0f}s...")
                        time.sleep(wait)
                    else:
                        selector_errors.append(f"{selector_name}: {type(exc).__name__}: {exc}")
                        rows, total = [], 0
            if not rows:
                break
            for item in rows:
                board_code = item.get("f12")
                industry = item.get("f14")
                if board_code and industry:
                    boards_by_code.setdefault(
                        board_code,
                        {
                            "board_code": board_code,
                            "industry": industry,
                            "market_cap": _num(item.get("f20")),
                            "provider": provider,
                            "tier": tier,
                            "selector": selector_name,
                        },
                    )
                    selector_count += 1
            if selector_count >= total or len(rows) < 200:
                break
            page += 1
            time.sleep(2.0 + random.uniform(0.3, 0.8))
        print(f"  Selector {selector_name}: {selector_count} rows")

    if selector_errors:
        print("  Selector warnings: " + "; ".join(selector_errors))
    if not boards_by_code:
        print("  No EastMoney boards fetched; snapshot will contain curated core fallback boards only.")
    return list(boards_by_code.values())


def fetch_constituents(board_code: str) -> list[dict]:
    """Fetch constituents for a single industry board."""
    response = requests.get(
        "http://29.push2.eastmoney.com/api/qt/clist/get",
        params={
            "pn": "1",
            "pz": "200",
            "po": "1",
            "np": "1",
            "ut": "bd1d9ddb04089700cf9c27f6f7426281",
            "fltt": "2",
            "invt": "2",
            "fid": "f3",
            "fs": f"b:{board_code} f:!50",
            "fields": "f12,f14,f20",
        },
        headers=HEADERS,
        timeout=CONSTITUENT_TIMEOUT,
    )
    response.raise_for_status()
    rows = response.json().get("data", {}).get("diff", []) or []
    results = []
    for item in rows:
        code = item.get("f12")
        if not code:
            continue
        results.append({
            "code": str(code).zfill(6),
            "name": item.get("f14"),
            "market_cap": _num(item.get("f20")),
        })
    # Sort by market cap descending, keep top N
    results.sort(key=lambda x: x.get("market_cap") or 0, reverse=True)
    return results[:TOP_N_PER_BOARD]


# --------------------------------------------------------------------------- #
#  Snapshot building and persistence
# --------------------------------------------------------------------------- #
def load_existing_snapshot() -> dict:
    """Load existing snapshot if available."""
    try:
        if OUTPUT_PATH.exists():
            return json.loads(OUTPUT_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _build_code_to_boards(boards: list[dict]) -> dict[str, list[dict]]:
    """Build the multi-mapping: code -> [{industry, board_code, provider, tier, selector, source_type}]."""
    c2b: dict[str, list[dict]] = {}
    for board in boards:
        ref = {
            "industry": board.get("industry"),
            "board_code": board.get("board_code"),
            "provider": board.get("provider", "eastmoney"),
            "tier": board.get("tier", "sub_industry"),
            "selector": board.get("selector", ""),
            "source_type": board.get("source_type", "live_snapshot"),
        }
        for stock in board.get("constituents", []):
            code = str(stock.get("code", "")).zfill(6)
            if code and code != "000000":
                c2b.setdefault(code, [])
                # Avoid duplicates (same board_code)
                if not any(r["board_code"] == ref["board_code"] for r in c2b[code]):
                    c2b[code].append(ref)
    return c2b


def _build_preferred_industry(code_to_boards: dict[str, list[dict]]) -> dict[str, str]:
    """Compute the preferred industry for every stock code."""
    preferred: dict[str, str] = {}
    for code, refs in code_to_boards.items():
        industry = choose_preferred_industry(refs)
        if industry:
            preferred[code] = industry
    return preferred


def _build_compat_code_to_board(preferred_industry: dict[str, str]) -> dict[str, str]:
    """Build backward-compatible flat code_to_board from preferred_industry."""
    return dict(preferred_industry)


def _merge_curated_boards(snapshot_boards: list[dict]) -> int:
    """Ensure curated core boards are present. Returns count of newly added boards."""
    existing_codes = {b["board_code"] for b in snapshot_boards if b.get("board_code")}
    added = 0
    for seed in CURATED_CORE_BOARDS:
        if seed["board_code"] not in existing_codes:
            snapshot_boards.append(seed)
            added += 1
        else:
            # Merge any missing constituents into the existing board
            existing_board = next(b for b in snapshot_boards if b["board_code"] == seed["board_code"])
            existing_stock_codes = {
                str(s.get("code", "")).zfill(6)
                for s in existing_board.get("constituents", [])
            }
            for stock in seed["constituents"]:
                if str(stock["code"]).zfill(6) not in existing_stock_codes:
                    existing_board.setdefault("constituents", []).append(stock)
    return added


def _save_snapshot(snapshot_boards: list[dict], failed_boards: list[dict], sources: list[str]) -> dict:
    """Build and persist the v2 snapshot to disk. Returns the snapshot dict."""
    code_to_boards = _build_code_to_boards(snapshot_boards)
    preferred_industry = _build_preferred_industry(code_to_boards)
    code_to_board = _build_compat_code_to_board(preferred_industry)

    snapshot = {
        "schema_version": 2,
        "generated_at": datetime.now().isoformat(),
        "data_notice": "DATA_NOTICE.md",
        "license_scope": "Third-party-data-derived snapshot excluded from repository MIT license; see DATA_NOTICE.md.",
        "sources": sources,
        "total_boards": len(snapshot_boards),
        "total_stocks_indexed": len(code_to_board),
        "boards": snapshot_boards,
        "code_to_boards": code_to_boards,
        "preferred_industry": preferred_industry,
        "code_to_board": code_to_board,
        "failed_boards": failed_boards,
    }

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return snapshot


def main():
    force_full = "--full" in sys.argv

    # Load existing snapshot for checkpoint/resume
    existing = {} if force_full else load_existing_snapshot()
    existing_board_codes: set[str] = set()
    if existing and existing.get("boards"):
        existing_board_codes = {b["board_code"] for b in existing["boards"] if b.get("board_code")}
        print(f"Existing snapshot: {len(existing_board_codes)} boards, {existing.get('total_stocks_indexed', 0)} stocks.")

    print("Fetching all industry boards...")
    boards = fetch_all_boards()
    print(f"  Found {len(boards)} boards total.")

    # Determine which boards to fetch
    if existing_board_codes and not force_full:
        to_fetch = [b for b in boards if b["board_code"] not in existing_board_codes]
        print(f"  Checkpoint/resume mode: {len(to_fetch)} new boards to fetch ({len(existing_board_codes)} already cached).")
    else:
        to_fetch = boards
        print(f"  Full mode: fetching all {len(to_fetch)} boards.")

    # Start with existing boards
    snapshot_boards: list[dict] = list(existing.get("boards", []))
    failed_boards: list[dict] = list(existing.get("failed_boards", []))
    sources: list[str] = [s["name"] for s in BOARD_SELECTORS]
    failed_count = 0
    succeeded = 0
    consecutive_failures = 0

    for i, board in enumerate(to_fetch):
        board_code = board["board_code"]
        industry = board["industry"]
        provider = board.get("provider", "eastmoney")
        tier = board.get("tier", "sub_industry")
        selector = board.get("selector", "")
        print(f"  [{i+1}/{len(to_fetch)}] {industry} ({board_code})...", end=" ", flush=True)

        if i > 0:
            time.sleep(SLEEP_BETWEEN + random.uniform(0.2, 0.8))

        constituents = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                constituents = fetch_constituents(board_code)
                if attempt > 1:
                    print(f"retry #{attempt} OK: ", end="")
                print(f"{len(constituents)} stocks")
                consecutive_failures = 0
                break
            except Exception as exc:
                if attempt < MAX_RETRIES:
                    wait = RETRY_BACKOFFS[min(attempt - 1, len(RETRY_BACKOFFS) - 1)] + random.uniform(0.5, 1.5)
                    print(f"attempt {attempt} failed, retrying in {wait:.0f}s... ", end="", flush=True)
                    time.sleep(wait)
                else:
                    print(f"FAILED after {MAX_RETRIES} attempts: {type(exc).__name__}")
                    failed_count += 1
                    consecutive_failures += 1
                    failed_boards.append({
                        "board_code": board_code,
                        "industry": industry,
                        "error": f"{type(exc).__name__}: {exc}",
                        "failed_at": datetime.now().isoformat(),
                    })

        if constituents is None:
            # Check consecutive failure threshold
            if consecutive_failures >= CONSECUTIVE_FAIL_THRESHOLD:
                print(f"\n  *** Consecutive failure threshold ({CONSECUTIVE_FAIL_THRESHOLD}) reached. Saving progress and exiting. ***")
                break
            continue

        succeeded += 1
        snapshot_boards.append({
            "board_code": board_code,
            "industry": industry,
            "provider": provider,
            "tier": tier,
            "selector": selector,
            "source_type": "live_snapshot",
            "constituents": constituents,
        })

        # --- Checkpoint: save after every successful board ---
        _save_snapshot(snapshot_boards, failed_boards, sources)

    # Merge curated core fallback boards (only adds if not already present)
    curated_added = _merge_curated_boards(snapshot_boards)
    if curated_added:
        print(f"  Curated core fallback: {curated_added} board(s) added as last-resort offline safety net.")

    # Final save
    final_snapshot = _save_snapshot(snapshot_boards, failed_boards, sources)

    print(f"\nDone! Snapshot saved to: {OUTPUT_PATH}")
    print(f"  Schema version: {final_snapshot['schema_version']}")
    print(f"  Total boards: {final_snapshot['total_boards']}")
    print(f"  Total stocks indexed: {final_snapshot['total_stocks_indexed']}")
    print(f"  This run: {succeeded} succeeded, {failed_count} failed")
    print(f"  Curated core fallback boards added: {curated_added}")
    if failed_boards:
        print(f"  Failed boards recorded: {len(failed_boards)}")

    # Coverage check for key stocks
    preferred = final_snapshot.get("preferred_industry", {})
    key_stocks = {
        "600519": "酿酒",
        "600030": "证券",
        "300750": "电池",
        "601398": "银行",
        "601899": "贵金属",
        "000651": "白色家电",
    }
    print("\n  Key stock coverage:")
    for code, expected_keyword in key_stocks.items():
        industry = preferred.get(code)
        status = "✓" if industry and expected_keyword in industry else "✗"
        print(f"    {status} {code}: {industry or 'NOT FOUND'} (expected: {expected_keyword})")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Fetch zero-threshold public A-share data.

This module intentionally avoids token-gated data providers. It uses AkShare
wrappers around public web data and records provenance for every normalized
field used in the report.
"""

from __future__ import annotations

from datetime import date, datetime
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import random
import re
import time
from typing import Any, Callable

import pandas as pd
import requests

from validate_data import SourceLedger


PUBLIC_SOURCE_AKSHARE = "AkShare public wrapper"
PUBLIC_SOURCE_EASTMONEY = "EastMoney public data via AkShare"
PUBLIC_SOURCE_EASTMONEY_PUSH2 = "EastMoney public push2 endpoint"
PUBLIC_SOURCE_CNINFO = "CNINFO disclosure via AkShare"
PUBLIC_SOURCE_CNINFO_LIST = "CNINFO public stock list"
PUBLIC_SOURCE_SINA = "Sina public quote/history endpoint"
PUBLIC_SOURCE_TENCENT = "Tencent public quote/valuation endpoint"
PUBLIC_SOURCE_EASTMONEY_DIRECT = "EastMoney public report-period endpoint"
PUBLIC_SOURCE_LOCAL_SNAPSHOT = "local industry snapshot"

SKILL_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
INDUSTRY_SNAPSHOT_PATH = SKILL_ASSETS_DIR / "industry_peers.json"
INDUSTRY_BOARD_SELECTORS = [
    ("eastmoney_core_industry", "m:90 t:3 f:!50"),
    ("eastmoney_legacy_industry", "m:90 t:2 f:!50"),
]

_industry_snapshot_cache: dict[str, Any] | None = None


def _load_industry_snapshot() -> dict[str, Any]:
    """Lazily load the local industry peers snapshot. Returns empty dict on failure."""
    global _industry_snapshot_cache
    if _industry_snapshot_cache is not None:
        return _industry_snapshot_cache
    try:
        if INDUSTRY_SNAPSHOT_PATH.exists():
            _industry_snapshot_cache = json.loads(INDUSTRY_SNAPSHOT_PATH.read_text(encoding="utf-8"))
            return _industry_snapshot_cache
    except Exception:
        pass
    _industry_snapshot_cache = {}
    return _industry_snapshot_cache


def _choose_preferred_industry_inline(board_refs: list[dict]) -> str | None:
    """Inline version of choose_preferred_industry for use without circular import."""
    _tier_priority = {"core_industry": 0, "industry": 1, "sub_industry": 2}
    if not board_refs:
        return None

    def _sort_key(ref: dict) -> tuple:
        if ref.get("tier") == "concept":
            return (999, 999, "")
        provider_rank = 0 if ref.get("provider") == "eastmoney" else 1
        tier_rank = _tier_priority.get(ref.get("tier", ""), 3)
        return (provider_rank, tier_rank, ref.get("industry", ""))

    candidates = [r for r in board_refs if r.get("tier") != "concept"]
    if not candidates:
        return None
    best = min(candidates, key=_sort_key)
    return best.get("industry")


def _snapshot_peer_codes(code: str, *, limit: int = 7) -> tuple[list[str], str | None]:
    """Look up peers from local snapshot. Returns (peer_codes, industry_name).

    Supports both v2 schema (preferred_industry / code_to_boards) and
    v1 legacy schema (code_to_board only).
    """
    snapshot = _load_industry_snapshot()
    norm_code = normalize_code(code)

    # --- Resolve industry ---
    # 1. v2: preferred_industry
    industry = snapshot.get("preferred_industry", {}).get(norm_code)

    # 2. v2: code_to_boards -> dynamic choose
    if not industry:
        code_to_boards = snapshot.get("code_to_boards", {})
        refs = code_to_boards.get(norm_code, [])
        if refs:
            industry = _choose_preferred_industry_inline(refs)

    # 3. v1 legacy: code_to_board
    if not industry:
        industry = snapshot.get("code_to_board", {}).get(norm_code)

    if not industry:
        return [], None

    # --- Find best board for this industry ---
    boards = snapshot.get("boards", [])
    for board in boards:
        if board.get("industry") == industry:
            constituents = board.get("constituents", [])
            peers = [c["code"] for c in constituents if c.get("code") and c["code"] != norm_code][:limit]
            return peers, industry
    return [], industry

BUILTIN_SAMPLE_PEER_GROUPS = {
    "600519": ["000858", "000568", "600809", "002304", "000596", "603369", "603198"],
    "000858": ["600519", "000568", "600809", "002304", "000596", "603369", "603198"],
    "000568": ["600519", "000858", "600809", "002304", "000596", "603369", "603198"],
    "002594": ["601633", "600104", "000625", "600418", "000800", "601238", "601127"],
    "300750": ["300014", "002812", "002074", "002709", "688567", "300207"],
    "600036": ["601166", "600000", "601398", "601328", "601288", "601818"],
    "601318": ["601601", "601628", "601336", "601319", "600030", "601688"],
}


def default_peers_for(code: str) -> list[str]:
    return BUILTIN_SAMPLE_PEER_GROUPS.get(normalize_code(code), [])


def explicit_peer_codes(code: str, peers: list[str] | None) -> list[str]:
    explicit = [normalize_code(peer) for peer in (peers or []) if str(peer).strip()]
    if explicit:
        return [peer for peer in dict.fromkeys(explicit) if peer != normalize_code(code)]
    return []


def _import_akshare():
    try:
        import akshare as ak  # type: ignore

        return ak, None
    except Exception as exc:  # pragma: no cover - environment dependent
        return None, f"AkShare unavailable: {type(exc).__name__}: {exc}"


def normalize_code(value: str) -> str:
    text = str(value or "").strip().upper()
    match = re.search(r"(\d{6})", text)
    if not match:
        raise ValueError(f"Could not parse A-share stock code from: {value!r}")
    return match.group(1)


def market_prefix(code: str) -> str:
    if code.startswith(("6", "9")):
        return "SH"
    if code.startswith(("0", "2", "3")):
        return "SZ"
    if code.startswith(("4", "8")):
        return "BJ"
    return "SH"


def em_symbol(code: str) -> str:
    return f"{market_prefix(code)}{code}"


def dotted_symbol(code: str) -> str:
    return f"{code}.{market_prefix(code)}"


PERIOD_META = {
    "Q1": {"suffix": "Q1", "date": "03-31", "label": "一季报", "report_name": "第一季度报告", "scope": "一季度累计口径"},
    "Q2": {"suffix": "Q2", "date": "06-30", "label": "半年报", "report_name": "半年度报告", "scope": "半年度累计口径"},
    "Q3": {"suffix": "Q3", "date": "09-30", "label": "三季报", "report_name": "第三季度报告", "scope": "前三季度累计口径"},
    "A": {"suffix": "A", "date": "12-31", "label": "年报", "report_name": "年度报告", "scope": "年度口径"},
}


def _period_kind(text: str) -> str:
    source = str(text or "").strip().upper()
    if "Q1" in source or "一季" in source or "第一季度" in source or "1季" in source:
        return "Q1"
    if "Q2" in source or "半年" in source or "中报" in source or "第二季度" in source or "2季" in source:
        return "Q2"
    if "Q3" in source or "三季" in source or "第三季度" in source or "3季" in source:
        return "Q3"
    return "A"


def normalize_period(period: str) -> str:
    text = str(period or "").strip().upper()
    year_match = re.search(r"(20\d{2})", text)
    year = int(year_match.group(1)) if year_match else datetime.now().year
    return f"{year}{_period_kind(text)}"


def period_to_report_date(period: str) -> tuple[int, str, str]:
    canonical = normalize_period(period)
    year = int(canonical[:4])
    kind = canonical[4:]
    return year, f"{year}-{PERIOD_META[kind]['date']}", kind


def period_details(period: str) -> dict[str, str]:
    canonical = normalize_period(period)
    year, report_date, kind = period_to_report_date(canonical)
    previous_report_date = f"{year - 1}-{PERIOD_META[kind]['date']}"
    meta = PERIOD_META[kind]
    return {
        "period": canonical,
        "year": str(year),
        "kind": kind,
        "label": f"{year}{meta['label']}",
        "report_name": meta["report_name"],
        "report_date": report_date,
        "previous_report_date": previous_report_date,
        "scope": meta["scope"],
    }


def infer_period_from_request(text: str) -> str:
    source = str(text or "")
    year_match = re.search(r"(20\d{2})", source)
    year = year_match.group(1) if year_match else str(datetime.now().year - 1)
    return normalize_period(f"{year}{_period_kind(source)}")


def _safe_call(label: str, fn, warnings: list[str]):
    try:
        result = fn()
        if result is None:
            warnings.append(f"{label} returned no data.")
            return pd.DataFrame()
        return result
    except Exception as exc:
        warnings.append(f"{label} failed: {type(exc).__name__}: {exc}")
        return pd.DataFrame()


def _source_check(source: str, path: str, started_at: float, *, status: str, rows: int = 0, note: str = "", start_iso: str | None = None) -> dict[str, Any]:
    result = {
        "source": source,
        "path": path,
        "status": status,
        "duration_ms": round((time.perf_counter() - started_at) * 1000),
        "rows": rows,
        "note": note,
    }
    if start_iso:
        result["started_at_iso"] = start_iso
        result["ended_at_iso"] = datetime.now().isoformat()
    return result


def _eastmoney_secid(code: str) -> str:
    market = "1" if normalize_code(code).startswith(("5", "6", "9")) else "0"
    return f"{market}.{normalize_code(code)}"


def _fetch_em_stock_profile_direct(
    code: str,
    warnings: list[str],
    source_checks: list[dict[str, Any]] | None = None,
    *,
    timeout: float = 5,
    max_attempts: int = 2,
) -> dict[str, Any]:
    started_at = time.perf_counter()
    path = "push2.eastmoney.com/api/qt/stock/get"
    fields = "f57,f58,f127,f116,f117,f189,f43"
    last_exc = None
    for attempt in range(1, max_attempts + 1):
        try:
            response = requests.get(
                f"https://push2.eastmoney.com/api/qt/stock/get",
                params={"fltt": "2", "invt": "2", "fields": fields, "secid": _eastmoney_secid(code)},
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"},
                timeout=timeout,
            )
            response.raise_for_status()
            item = response.json().get("data") or {}
            profile = {
                "code": normalize_code(item.get("f57") or code),
                "name": item.get("f58"),
                "industry": item.get("f127"),
                "market_cap": _num(item.get("f116")),
                "float_market_cap": _num(item.get("f117")),
                "listing_date": item.get("f189"),
                "latest_price": _num(item.get("f43")),
            }
            note = f"attempts={attempt}" if attempt > 1 else ""
            if source_checks is not None:
                source_checks.append(_source_check(PUBLIC_SOURCE_EASTMONEY_PUSH2, path, started_at, status="ok" if profile.get("industry") else "empty", rows=1 if profile.get("industry") else 0, note=note))
            return profile
        except Exception as exc:
            last_exc = exc
            if attempt < max_attempts:
                time.sleep(1.0 + random.uniform(0.1, 0.5))
    warnings.append(f"EastMoney stock profile failed: {type(last_exc).__name__}: {last_exc}")
    if source_checks is not None:
        source_checks.append(_source_check(PUBLIC_SOURCE_EASTMONEY_PUSH2, path, started_at, status="failed", note=f"attempts={max_attempts}, exhausted: {type(last_exc).__name__}: {last_exc}"))
    return {}


def _fetch_em_industry_board_map(warnings: list[str], source_checks: list[dict[str, Any]], *, timeout: float = 6, max_attempts: int = 2) -> pd.DataFrame:
    started_at = time.perf_counter()
    path = "push2.eastmoney.com/api/qt/clist/get industry boards"
    frames: list[pd.DataFrame] = []
    selector_notes: list[str] = []
    failures: list[str] = []
    for selector_name, fs in INDUSTRY_BOARD_SELECTORS:
        last_exc = None
        for attempt in range(1, max_attempts + 1):
            try:
                response = requests.get(
                    "http://17.push2.eastmoney.com/api/qt/clist/get",
                    params={
                        "pn": "1",
                        "pz": "500",
                        "po": "1",
                        "np": "1",
                        "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                        "fltt": "2",
                        "invt": "2",
                        "fid": "f3",
                        "fs": fs,
                        "fields": "f12,f14,f20",
                    },
                    headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/center/boardlist.html"},
                    timeout=timeout,
                )
                response.raise_for_status()
                rows = response.json().get("data", {}).get("diff", []) or []
                frame = pd.DataFrame(
                    [
                        {
                            "board_code": item.get("f12"),
                            "industry": item.get("f14"),
                            "market_cap": _num(item.get("f20")),
                            "selector": selector_name,
                        }
                        for item in rows
                        if item.get("f12") and item.get("f14")
                    ]
                )
                if not frame.empty:
                    frames.append(frame)
                note = f"{selector_name}:{len(frame)}"
                if attempt > 1:
                    note += f" attempts={attempt}"
                selector_notes.append(note)
                break
            except Exception as exc:
                last_exc = exc
                if attempt < max_attempts:
                    time.sleep(1.0 + random.uniform(0.1, 0.5))
        else:
            failures.append(f"{selector_name}: {type(last_exc).__name__}: {last_exc}")

    if frames:
        frame = pd.concat(frames, ignore_index=True)
        frame = frame.drop_duplicates(subset=["board_code"], keep="first")
        note = "; ".join(selector_notes)
        if failures:
            note = f"{note}; failures: {'; '.join(failures)}" if note else f"failures: {'; '.join(failures)}"
        source_checks.append(_source_check(PUBLIC_SOURCE_EASTMONEY_PUSH2, path, started_at, status="ok", rows=len(frame), note=note))
        return frame

    note = "; ".join(failures) or "no selectors returned data"
    warnings.append(f"EastMoney industry board map failed: {note}")
    source_checks.append(_source_check(PUBLIC_SOURCE_EASTMONEY_PUSH2, path, started_at, status="failed", note=f"attempts={max_attempts}, exhausted: {note}"))
    return pd.DataFrame()


def _match_industry_board(industry: str | None, board_map: pd.DataFrame) -> dict[str, Any] | None:
    if not industry or board_map.empty or "industry" not in board_map.columns:
        return None
    normalized = str(industry).strip()
    if not normalized:
        return None

    # 1. Exact match
    exact = board_map[board_map["industry"].astype(str) == normalized]
    if not exact.empty:
        return exact.iloc[0].to_dict()

    # 2. Exact match after stripping common suffixes
    clean_target = re.sub(r"(行业|制造|设备|服务)$", "", normalized)
    if clean_target:
        clean_exact = board_map[board_map["industry"].astype(str).str.replace(r"(行业|制造|设备|服务)$", "", regex=True) == clean_target]
        if not clean_exact.empty:
            return clean_exact.iloc[0].to_dict()

    # 3. Bidirectional contains
    contains = board_map[
        board_map["industry"].astype(str).str.contains(re.escape(clean_target or normalized), na=False)
        | pd.Series([(clean_target or normalized) in str(value) for value in board_map["industry"]], index=board_map.index)
    ]
    if not contains.empty:
        # Prefer the one with highest market cap if multiple matches
        best_match = contains.sort_values(by="market_cap", ascending=False).iloc[0]
        return best_match.to_dict()

    # 4. Token overlap (simple character overlap for Chinese text)
    target_tokens = set(clean_target or normalized)
    if len(target_tokens) >= 2:
        def overlap_score(val):
            val_str = str(val).replace("行业", "").replace("制造", "")
            return len(target_tokens.intersection(set(val_str)))

        board_map["overlap"] = board_map["industry"].apply(overlap_score)
        overlap_matches = board_map[board_map["overlap"] >= 2]
        if not overlap_matches.empty:
            best_match = overlap_matches.sort_values(by=["overlap", "market_cap"], ascending=[False, False]).iloc[0]
            board_map.drop(columns=["overlap"], inplace=True)
            return best_match.to_dict()

    if "overlap" in board_map.columns:
        board_map.drop(columns=["overlap"], inplace=True)
    return None


def _fetch_em_industry_constituents(board_code: str, warnings: list[str], source_checks: list[dict[str, Any]], *, timeout: float = 6, max_attempts: int = 2) -> pd.DataFrame:
    started_at = time.perf_counter()
    path = f"push2.eastmoney.com/api/qt/clist/get industry constituents {board_code}"
    last_exc = None
    for attempt in range(1, max_attempts + 1):
        try:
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
                    "fields": "f12,f14,f9,f20,f21,f23",
                },
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/bkzj/"},
                timeout=timeout,
            )
            response.raise_for_status()
            rows = response.json().get("data", {}).get("diff", []) or []
            frame = pd.DataFrame(
                [
                    {
                        "code": normalize_code(item.get("f12")),
                        "name": item.get("f14"),
                        "pe": _num(item.get("f9")),
                        "market_cap": _num(item.get("f20")),
                        "float_market_cap": _num(item.get("f21")),
                        "pb": _num(item.get("f23")),
                    }
                    for item in rows
                    if item.get("f12")
                ]
            )
            note = f"attempts={attempt}" if attempt > 1 else ""
            source_checks.append(_source_check(PUBLIC_SOURCE_EASTMONEY_PUSH2, path, started_at, status="ok" if not frame.empty else "empty", rows=len(frame), note=note))
            return frame
        except Exception as exc:
            last_exc = exc
            if attempt < max_attempts:
                time.sleep(1.0 + random.uniform(0.1, 0.5))
    warnings.append(f"EastMoney industry constituents failed: {type(last_exc).__name__}: {last_exc}")
    source_checks.append(_source_check(PUBLIC_SOURCE_EASTMONEY_PUSH2, path, started_at, status="failed", note=f"attempts={max_attempts}, exhausted: {type(last_exc).__name__}: {last_exc}"))
    return pd.DataFrame()


def _select_peer_codes_by_market_cap(code: str, constituents: pd.DataFrame, target_market_cap: float | None, limit: int = 7) -> list[str]:
    if constituents.empty or "code" not in constituents.columns:
        return []
    frame = constituents[constituents["code"].astype(str).str.zfill(6) != normalize_code(code)].copy()
    if frame.empty:
        return []
    if target_market_cap and "market_cap" in frame.columns:
        frame["market_cap"] = pd.to_numeric(frame["market_cap"], errors="coerce")
        target_log = math.log(max(float(target_market_cap), 1.0))
        frame["_distance"] = frame["market_cap"].map(lambda value: abs(math.log(max(float(value), 1.0)) - target_log) if pd.notna(value) and value > 0 else float("inf"))
        frame = frame.sort_values(["_distance", "market_cap"], ascending=[True, False])
    elif "market_cap" in frame.columns:
        frame["market_cap"] = pd.to_numeric(frame["market_cap"], errors="coerce")
        frame = frame.sort_values("market_cap", ascending=False, na_position="last")
    return [normalize_code(item) for item in frame["code"].head(limit).tolist()]


def _auto_peer_codes(
    code: str,
    warnings: list[str],
    ledger: SourceLedger,
    source_checks: list[dict[str, Any]],
    *,
    limit: int = 7,
    timeout: float = 5,
) -> tuple[list[str], dict[str, Any]]:
    profile = _fetch_em_stock_profile_direct(code, warnings, source_checks, timeout=timeout)
    industry = profile.get("industry")
    if not industry:
        ledger.add("peers.auto_group", PUBLIC_SOURCE_EASTMONEY_PUSH2, "stock profile f127", missing=True, note="目标股票行业字段不可用，无法自动选择同行。")
        return [], profile
    board_map = _fetch_em_industry_board_map(warnings, source_checks, timeout=timeout)
    board = _match_industry_board(industry, board_map)
    if not board:
        ledger.add("peers.auto_group", PUBLIC_SOURCE_EASTMONEY_PUSH2, "industry board map", missing=True, note=f"未匹配到东方财富行业板块：{industry}。")
        return [], profile
    constituents = _fetch_em_industry_constituents(str(board.get("board_code")), warnings, source_checks, timeout=timeout)

    # 致命校验：目标股必须在这个成分股列表里，否则视为假匹配，直接废弃
    norm_code = normalize_code(code)
    if constituents.empty or "code" not in constituents.columns or not (constituents["code"].astype(str).str.zfill(6) == norm_code).any():
        ledger.add("peers.auto_group", PUBLIC_SOURCE_EASTMONEY_PUSH2, f"{industry}/{board.get('board_code')}", missing=True, note=f"行业板块匹配成功 ({board.get('industry')})，但目标股不在该板块成分股中，视为假匹配，抛弃。")
        return [], profile

    peers = _select_peer_codes_by_market_cap(code, constituents, profile.get("market_cap"), limit=limit)
    if peers:
        ledger.add(
            "peers.auto_group",
            PUBLIC_SOURCE_EASTMONEY_PUSH2,
            f"{industry}/{board.get('board_code')}",
            estimated=True,
            note="按东方财富同一行业板块，并按目标公司市值接近度自动选择同行。",
        )
    else:
        ledger.add("peers.auto_group", PUBLIC_SOURCE_EASTMONEY_PUSH2, f"{industry}/{board.get('board_code')}", missing=True, note="行业板块未返回可用同行候选。")
    return peers, profile


EM_REPORT_SHEETS = {
    "profit": ("lrbDateAjaxNew", "lrbAjaxNew"),
    "balance": ("zcfzbDateAjaxNew", "zcfzbAjaxNew"),
    "cash": ("xjllbDateAjaxNew", "xjllbAjaxNew"),
}


_EM_COMPANY_TYPE_CACHE: dict[str, str] = {}


def _fetch_em_company_type(symbol: str, *, timeout: float = 6) -> str:
    cached = _EM_COMPANY_TYPE_CACHE.get(symbol)
    if cached:
        return cached
    response = requests.get(
        "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index",
        params={"type": "web", "code": symbol.lower()},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=timeout,
    )
    response.raise_for_status()
    html = response.text
    match = re.search(r'id=["\']hidctype["\'][^>]*value=["\']([^"\']+)["\']', html)
    if not match:
        match = re.search(r'value=["\']([^"\']+)["\'][^>]*id=["\']hidctype["\']', html)
    if not match:
        raise ValueError("EastMoney company type not found")
    _EM_COMPANY_TYPE_CACHE[symbol] = match.group(1)
    return match.group(1)


def _select_report_dates(all_dates: list[str], report_date: str, limit: int = 8) -> list[str]:
    parsed = pd.to_datetime(pd.Series(all_dates), errors="coerce").dropna()
    if parsed.empty:
        return []
    dates = sorted({item.strftime("%Y-%m-%d") for item in parsed if item.strftime("%Y-%m-%d") <= report_date}, reverse=True)
    suffix = report_date[4:]
    same_period = [item for item in dates if item.endswith(suffix)]
    selected = same_period[:limit]
    if report_date not in selected and report_date in dates:
        selected.insert(0, report_date)
    for item in dates:
        if len(selected) >= limit:
            break
        if item not in selected:
            selected.append(item)
    return selected[:limit]


def _fetch_em_report_sheet_limited(
    symbol: str,
    sheet: str,
    report_date: str,
    *,
    report_date_type: str = "0",
    limit: int = 4,
    company_type: str | None = None,
    date_timeout: float = 8,
    data_timeout: float = 10,
) -> pd.DataFrame:
    if sheet not in EM_REPORT_SHEETS:
        raise ValueError(f"Unknown EastMoney report sheet: {sheet}")
    company_type = company_type or _fetch_em_company_type(symbol, timeout=date_timeout)
    date_endpoint, data_endpoint = EM_REPORT_SHEETS[sheet]
    base_url = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis"
    headers = {"User-Agent": "Mozilla/5.0", "Referer": f"{base_url}/Index?type=web&code={symbol.lower()}"}
    date_response = requests.get(
        f"{base_url}/{date_endpoint}",
        params={"companyType": company_type, "reportDateType": report_date_type, "code": symbol},
        headers=headers,
        timeout=date_timeout,
    )
    date_response.raise_for_status()
    date_rows = date_response.json().get("data", [])
    date_frame = pd.DataFrame(date_rows)
    if date_frame.empty or "REPORT_DATE" not in date_frame.columns:
        return pd.DataFrame()
    date_frame["REPORT_DATE"] = pd.to_datetime(date_frame["REPORT_DATE"], errors="coerce").dt.strftime("%Y-%m-%d")
    need_dates = _select_report_dates(date_frame["REPORT_DATE"].dropna().tolist(), report_date, limit=limit)
    if not need_dates:
        return pd.DataFrame()
    chunks = [",".join(need_dates[i : i + 5]) for i in range(0, len(need_dates), 5)]
    frames: list[pd.DataFrame] = []
    for chunk in chunks:
        data_response = requests.get(
            f"{base_url}/{data_endpoint}",
            params={
                "companyType": company_type,
                "reportDateType": report_date_type,
                "reportType": "1",
                "code": symbol,
                "dates": chunk,
            },
            headers=headers,
            timeout=data_timeout,
        )
        data_response.raise_for_status()
        data_rows = data_response.json().get("data", [])
        if data_rows:
            frames.append(pd.DataFrame(data_rows))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _report_sheet_with_fallback(symbol: str, sheet: str, report_date: str, fallback_fn, warnings: list[str], *, report_date_type: str = "0") -> pd.DataFrame:
    try:
        limited = _fetch_em_report_sheet_limited(symbol, sheet, report_date, report_date_type=report_date_type)
        if not limited.empty:
            return limited
        warnings.append(f"EastMoney limited {sheet} sheet returned no data; fallback to AkShare full report-period fetch.")
    except Exception as exc:
        warnings.append(f"EastMoney limited {sheet} sheet failed: {type(exc).__name__}: {exc}; fallback to AkShare full report-period fetch.")
    return fallback_fn()


def _fetch_direct_em_financial_sheets(
    symbol: str,
    report_date: str,
    period_kind: str,
    warnings: list[str],
    source_checks: list[dict[str, Any]],
    *,
    quick: bool = False,
) -> tuple[dict[str, pd.DataFrame], str | None]:
    report_date_type = "1" if period_kind == "A" else "0"
    company_type_timeout = 4 if quick else 6
    date_timeout = 5 if quick else 8
    data_timeout = 6 if quick else 10
    max_attempts = 2
    company_type: str | None = None
    try:
        company_type = _fetch_em_company_type(symbol, timeout=company_type_timeout)
    except Exception as exc:
        note = f"{type(exc).__name__}: {exc}"
        warnings.append(f"EastMoney direct company type failed: {note}; trying known statement templates.")
        source_checks.append(
            {
                "source": PUBLIC_SOURCE_EASTMONEY_DIRECT,
                "path": "NewFinanceAnalysis/Index companyType",
                "status": "failed",
                "duration_ms": 0,
                "rows": 0,
                "note": note,
            }
        )

    def fetch_one(sheet: str, candidate_type: str) -> tuple[str, pd.DataFrame, dict[str, Any]]:
        started_at = time.perf_counter()
        start_iso = datetime.now().isoformat()
        path = f"NewFinanceAnalysis/{EM_REPORT_SHEETS[sheet][0]}+{EM_REPORT_SHEETS[sheet][1]} companyType={candidate_type}"
        last_note = ""
        for attempt in range(1, max_attempts + 1):
            try:
                frame = _fetch_em_report_sheet_limited(
                    symbol,
                    sheet,
                    report_date,
                    report_date_type=report_date_type,
                    limit=4,
                    company_type=candidate_type,
                    date_timeout=date_timeout,
                    data_timeout=data_timeout,
                )
                status = "ok" if not frame.empty else "empty"
                note = f"attempts={attempt}" if attempt > 1 else ""
                return sheet, frame, _source_check(PUBLIC_SOURCE_EASTMONEY_DIRECT, path, started_at, status=status, rows=len(frame), note=note, start_iso=start_iso)
            except Exception as exc:
                last_note = f"{type(exc).__name__}: {exc}"
                if attempt < max_attempts:
                    time.sleep(1.0 + random.uniform(0.1, 0.5))
        return sheet, pd.DataFrame(), _source_check(PUBLIC_SOURCE_EASTMONEY_DIRECT, path, started_at, status="failed", note=f"attempts={max_attempts}, exhausted: {last_note}", start_iso=start_iso)

    def fetch_frames_for_type(candidate_type: str) -> tuple[dict[str, pd.DataFrame], list[dict[str, Any]]]:
        frames: dict[str, pd.DataFrame] = {}
        checks: list[dict[str, Any]] = []
        for i, sheet in enumerate(["profit", "balance", "cash"]):
            if i > 0:
                time.sleep(1.0 + random.uniform(0.1, 0.5))
            s, frame, check = fetch_one(sheet, candidate_type)
            frames[s] = frame
            checks.append(check)
        return frames, checks

    candidate_types = [company_type] if company_type else ["4", "3", "2"]
    best_frames = {"profit": pd.DataFrame(), "balance": pd.DataFrame(), "cash": pd.DataFrame()}
    best_checks: list[dict[str, Any]] = []
    best_type: str | None = company_type
    best_score = -1
    for candidate_type in candidate_types:
        if not candidate_type:
            continue
        frames, checks = fetch_frames_for_type(candidate_type)
        score = sum(not frames.get(name, pd.DataFrame()).empty for name in ["profit", "balance", "cash"])
        if score > best_score:
            best_frames = frames
            best_checks = checks
            best_type = candidate_type
            best_score = score
        if score == 3:
            break
    if best_score < 3 and best_type:
        for sheet in [name for name in ["profit", "balance", "cash"] if best_frames.get(name, pd.DataFrame()).empty]:
            started_at = time.perf_counter()
            start_iso = datetime.now().isoformat()
            path = f"NewFinanceAnalysis/{EM_REPORT_SHEETS[sheet][0]}+{EM_REPORT_SHEETS[sheet][1]} companyType={best_type}"
            last_note = ""
            retry_frame = pd.DataFrame()
            for attempt in range(1, 3):
                try:
                    retry_frame = _fetch_em_report_sheet_limited(
                        symbol,
                        sheet,
                        report_date,
                        report_date_type=report_date_type,
                        limit=4,
                        company_type=best_type,
                        date_timeout=date_timeout + 3,
                        data_timeout=data_timeout + 4,
                    )
                    if not retry_frame.empty:
                        best_frames[sheet] = retry_frame
                        best_checks.append(
                            _source_check(
                                PUBLIC_SOURCE_EASTMONEY_DIRECT,
                                path,
                                started_at,
                                status="ok",
                                rows=len(retry_frame),
                                note=f"sequential retry after partial direct fetch; attempts={attempt}",
                                start_iso=start_iso,
                            )
                        )
                        break
                    last_note = "empty"
                except Exception as exc:
                    last_note = f"{type(exc).__name__}: {exc}"
                if attempt < 2:
                    time.sleep(1.0 + random.uniform(0.1, 0.5))
            else:
                best_checks.append(
                    _source_check(
                        PUBLIC_SOURCE_EASTMONEY_DIRECT,
                        path,
                        started_at,
                        status="failed" if last_note != "empty" else "empty",
                        note=f"sequential retry exhausted: {last_note}",
                        start_iso=start_iso,
                    )
                )
        best_score = sum(not best_frames.get(name, pd.DataFrame()).empty for name in ["profit", "balance", "cash"])

    source_checks.extend(best_checks)
    if best_score < 3:
        missing = [name for name in ["profit", "balance", "cash"] if best_frames.get(name, pd.DataFrame()).empty]
        warnings.append(f"EastMoney direct financial sheets incomplete for companyType={best_type}: missing {', '.join(missing)}")
    return best_frames, best_type


def _profile_from_type(profile_type: str, *, evidence: str = "") -> dict[str, str]:
    labels = {
        "industrial": "一般工商企业报表",
        "bank": "银行金融报表",
        "financial": "金融企业报表",
        "insurance": "保险金融报表",
    }
    return {"type": profile_type, "label": labels[profile_type], "evidence": evidence}


def _profile_from_company_type(company_type: str | None, company: dict[str, Any] | None = None) -> dict[str, str] | None:
    mapping = {"4": "industrial", "3": "financial", "2": "insurance"}
    profile_type = mapping.get(str(company_type or ""))
    if not profile_type:
        return None
    if profile_type == "financial":
        company_text = " ".join(str((company or {}).get(key) or "") for key in ["name", "industry"])
        if "银行" in company_text:
            return _profile_from_type("bank", evidence=f"EastMoney companyType={company_type}; company text contains 银行")
        if "保险" in company_text:
            return _profile_from_type("insurance", evidence=f"EastMoney companyType={company_type}; company text contains 保险")
    return _profile_from_type(profile_type, evidence=f"EastMoney companyType={company_type}")


def _profile_from_company_text(company: dict[str, Any] | None) -> dict[str, str] | None:
    company_text = " ".join(str((company or {}).get(key) or "") for key in ["name", "industry"])
    if "银行" in company_text:
        return _profile_from_type("bank", evidence="company text contains 银行")
    if "保险" in company_text:
        return _profile_from_type("insurance", evidence="company text contains 保险")
    if any(token in company_text for token in ["证券", "券商", "期货", "信托", "金融"]):
        return _profile_from_type("financial", evidence="company text implies non-industrial financial company")
    return None


def _reporting_profile(company_type: str | None, profit_df: pd.DataFrame, company: dict[str, Any] | None = None) -> dict[str, str]:
    def has_numeric_value(candidates: set[str]) -> bool:
        if profit_df is None or profit_df.empty:
            return False
        for column in candidates & set(profit_df.columns):
            if profit_df[column].map(lambda value: _num(value) not in (None, 0)).any():
                return True
        return False

    company_profile = _profile_from_company_type(company_type, company) or _profile_from_company_text(company)
    field_profile = None
    if has_numeric_value({"INSURANCE_INCOME", "EARNED_PREMIUM", "COMPENSATE_EXPENSE", "SURRENDER_VALUE"}):
        field_profile = _profile_from_type("insurance", evidence="insurance statement numeric fields")
    elif has_numeric_value({"OPERATE_COST", "TOTAL_OPERATE_COST"}) and has_numeric_value({"TOTAL_OPERATE_INCOME", "OPERATE_INCOME"}):
        field_profile = _profile_from_type("industrial", evidence="industrial operating income/cost numeric fields")

    if company_profile and field_profile:
        if company_profile["type"] == field_profile["type"]:
            return {
                **company_profile,
                "evidence": f"{company_profile['evidence']}; {field_profile['evidence']}",
                "confidence": "cross_checked",
            }
        if company_profile["type"] == "financial" and field_profile["type"] in {"bank", "insurance"}:
            return {
                **field_profile,
                "evidence": f"{company_profile['evidence']}; {field_profile['evidence']}",
                "confidence": "financial_subtype_checked",
            }
        if company_profile["type"] == "financial" and field_profile["type"] == "industrial":
            return {
                **company_profile,
                "confidence": "company_type_only",
                "note": f"{company_profile['evidence']} implies {company_profile['label']}; {field_profile['evidence']} is present but not sufficient to treat a financial company as an industrial company.",
            }
        return {
            **field_profile,
            "confidence": "field_override",
            "note": f"{company_profile['evidence']} implies {company_profile['label']}, but {field_profile['evidence']} implies {field_profile['label']}; selected field-based profile.",
        }
    if field_profile:
        return {**field_profile, "confidence": "field_only"}
    if company_profile:
        return {**company_profile, "confidence": "company_type_only"}
    return _profile_from_type("industrial", evidence="default profile")


def _is_working_capital_applicable(reporting_profile: dict[str, str]) -> bool:
    return reporting_profile.get("type") == "industrial"


def _not_applicable_note(reporting_profile: dict[str, str], topic: str) -> str:
    label = reporting_profile.get("label") or "当前报表"
    return f"{label}不适用普通工商企业{topic}口径，未计算该项。"


def _estimated_metric_note(metric: str, formula: str, reason: str = "") -> str:
    detail = f"；{reason}" if reason else ""
    return f"{metric}未取到披露指标，使用公开报表字段估算：{formula}{detail}。"


def _benchmark_akshare_financial_sheets(
    ak,
    code: str,
    symbol: str,
    period_kind: str,
    source_checks: list[dict[str, Any]],
) -> None:
    if ak is None:
        return
    if period_kind == "A":
        tasks = {
            "profit": ("stock_profit_sheet_by_yearly_em", lambda: ak.stock_profit_sheet_by_yearly_em(symbol=symbol)),
            "balance": ("stock_balance_sheet_by_yearly_em", lambda: ak.stock_balance_sheet_by_yearly_em(symbol=symbol)),
            "cash": ("stock_cash_flow_sheet_by_yearly_em", lambda: ak.stock_cash_flow_sheet_by_yearly_em(symbol=symbol)),
        }
    else:
        tasks = {
            "profit": ("stock_profit_sheet_by_report_em", lambda: ak.stock_profit_sheet_by_report_em(symbol=symbol)),
            "balance": ("stock_balance_sheet_by_report_em", lambda: ak.stock_balance_sheet_by_report_em(symbol=symbol)),
            "cash": ("stock_cash_flow_sheet_by_report_em", lambda: ak.stock_cash_flow_sheet_by_report_em(symbol=symbol)),
        }
    tasks["indicator"] = ("stock_financial_analysis_indicator_em", lambda: ak.stock_financial_analysis_indicator_em(symbol=dotted_symbol(code), indicator="按报告期"))

    def fetch_one(item: tuple[str, tuple[str, Any]]) -> dict[str, Any]:
        _, (path, fn) = item
        started_at = time.perf_counter()
        try:
            frame = fn()
            rows = len(frame) if frame is not None else 0
            return _source_check(PUBLIC_SOURCE_AKSHARE, path, started_at, status="ok" if rows else "empty", rows=rows, note="benchmark only; not selected in optimized quick path")
        except Exception as exc:
            return _source_check(PUBLIC_SOURCE_AKSHARE, path, started_at, status="failed", note=f"{type(exc).__name__}: {exc}")

    with ThreadPoolExecutor(max_workers=4) as executor:
        source_checks.extend(executor.map(fetch_one, tasks.items()))


def _scalar(row: pd.Series | dict[str, Any] | None, keys: list[str]) -> Any:
    if row is None:
        return None
    for key in keys:
        if key in row:
            value = row[key]
            if pd.notna(value):
                return value
    return None


def _num(value: Any) -> float | None:
    value = pd.to_numeric(value, errors="coerce")
    if pd.isna(value):
        return None
    return float(value)


def _as_records(frame: pd.DataFrame, limit: int = 8) -> list[dict[str, Any]]:
    if frame is None or frame.empty:
        return []
    clean = frame.head(limit).copy()
    clean = clean.where(pd.notna(clean), None)
    return clean.to_dict("records")


TENCENT_QUOTE_FIELDS = {
    "name": 1,
    "last_price": 3,
    "pre_close": 4,
    "pct_change": 32,
    "turnover_rate": 38,
    "pe_ttm": 39,
    "float_market_cap_100m": 44,
    "market_cap_100m": 45,
    "pb": 46,
}


def _prefixed_symbol(code: str) -> str:
    return ("sh" if code.startswith(("5", "6", "9")) else "sz") + code


def _fetch_cninfo_stock_list(codes: list[str], warnings: list[str], ledger: SourceLedger) -> dict[str, dict[str, Any]]:
    unique_codes = [normalize_code(code) for code in dict.fromkeys(codes) if str(code).strip()]
    if not unique_codes:
        return {}
    try:
        response = requests.get(
            "https://www.cninfo.com.cn/new/data/szse_stock.json",
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.cninfo.com.cn/"},
            timeout=5,
        )
        response.raise_for_status()
        rows = response.json().get("stockList", [])
        by_code = {str(item.get("code", "")).zfill(6): item for item in rows if item.get("code")}
        result = {}
        for code in unique_codes:
            item = by_code.get(code)
            if not item:
                continue
            result[code] = {
                "code": code,
                "name": item.get("zwjc"),
                "listing_status": f"{item.get('category')}上市" if item.get("category") else None,
                "market_category": item.get("category"),
                "org_id": item.get("orgId"),
            }
        ledger.add("company.listing_status", PUBLIC_SOURCE_CNINFO_LIST, "stockList.category", missing=normalize_code(unique_codes[0]) not in result)
        return result
    except Exception as exc:
        warnings.append(f"CNINFO stock list failed: {type(exc).__name__}: {exc}")
        ledger.add("company.listing_status", PUBLIC_SOURCE_CNINFO_LIST, "stockList.category", missing=True, note="CNINFO stock list unavailable")
        return {}


def _parse_tencent_quote_line(line: str) -> dict[str, Any] | None:
    if '"' not in line:
        return None
    try:
        prefix = line.split("=", 1)[0].split("_")[-1]
        code = prefix[2:] if prefix.startswith(("sh", "sz")) else prefix
        vals = line.split('"', 2)[1].split("~")
    except Exception:
        return None

    def at(index: int) -> str | None:
        return vals[index] if index < len(vals) else None

    float_market_cap = _num(at(TENCENT_QUOTE_FIELDS["float_market_cap_100m"]))
    market_cap = _num(at(TENCENT_QUOTE_FIELDS["market_cap_100m"]))
    return {
        "代码": code,
        "名称": at(TENCENT_QUOTE_FIELDS["name"]),
        "最新价": _num(at(TENCENT_QUOTE_FIELDS["last_price"])),
        "昨收": _num(at(TENCENT_QUOTE_FIELDS["pre_close"])),
        "涨跌幅": _num(at(TENCENT_QUOTE_FIELDS["pct_change"])),
        "换手率": _num(at(TENCENT_QUOTE_FIELDS["turnover_rate"])),
        "市盈率TTM": _num(at(TENCENT_QUOTE_FIELDS["pe_ttm"])),
        "流通市值": float_market_cap * 100_000_000 if float_market_cap is not None else None,
        "总市值": market_cap * 100_000_000 if market_cap is not None else None,
        "市净率": _num(at(TENCENT_QUOTE_FIELDS["pb"])),
        "来源": PUBLIC_SOURCE_TENCENT,
    }


def _fetch_tencent_quotes(codes: list[str], warnings: list[str]) -> pd.DataFrame:
    unique_codes = [normalize_code(code) for code in dict.fromkeys(codes) if str(code).strip()]
    if not unique_codes:
        return pd.DataFrame()
    rows: list[dict[str, Any]] = []
    batch_size = 120
    for start in range(0, len(unique_codes), batch_size):
        batch = unique_codes[start : start + batch_size]
        try:
            symbols = ",".join(_prefixed_symbol(code) for code in batch)
            response = requests.get(
                f"https://qt.gtimg.cn/q={symbols}",
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=5,
            )
            response.raise_for_status()
            text = response.content.decode("gbk", errors="ignore")
            for line in text.splitlines():
                parsed = _parse_tencent_quote_line(line)
                if parsed:
                    rows.append(parsed)
        except Exception as exc:
            warnings.append(f"Tencent quote failed: {type(exc).__name__}: {exc}")
    return pd.DataFrame(rows)


def _fetch_sina_quote(code: str, warnings: list[str]) -> pd.DataFrame:
    try:
        url = f"https://hq.sinajs.cn/list={_prefixed_symbol(code)}"
        response = requests.get(url, headers={"Referer": "https://finance.sina.com.cn"}, timeout=3)
        response.raise_for_status()
        text = response.text
        if "=" not in text:
            return pd.DataFrame()
        payload = text.split("=", 1)[1].strip().strip(";").strip().strip('"')
        parts = payload.split(",")
        if len(parts) < 32 or not parts[0]:
            return pd.DataFrame()
        pre_close = _num(parts[2])
        price = _num(parts[3])
        pct_chg = ((price / pre_close - 1) * 100) if price is not None and pre_close else None
        return pd.DataFrame(
            [
                {
                    "代码": code,
                    "名称": parts[0],
                    "最新价": price,
                    "涨跌幅": pct_chg,
                    "成交量": _num(parts[8]),
                    "成交额": _num(parts[9]),
                    "来源": PUBLIC_SOURCE_SINA,
                }
            ]
        )
    except Exception as exc:
        warnings.append(f"Sina quote failed: {type(exc).__name__}: {exc}")
        return pd.DataFrame()


def _fetch_sina_history(code: str, start_date: str, end_date: str, warnings: list[str]) -> pd.DataFrame:
    try:
        url = (
            "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
            f"CN_MarketData.getKLineData?symbol={_prefixed_symbol(code)}&scale=240&ma=no&datalen=260"
        )
        response = requests.get(url, timeout=5)
        response.raise_for_status()
        raw_data = json.loads(response.text)
        if not raw_data:
            return pd.DataFrame()
        df = pd.DataFrame(raw_data).rename(
            columns={
                "day": "日期",
                "open": "开盘",
                "high": "最高",
                "low": "最低",
                "close": "收盘",
                "volume": "成交量",
            }
        )
        trade_dates = pd.to_datetime(df["日期"], errors="coerce")
        df = df.loc[trade_dates.notna()].copy()
        df["日期"] = trade_dates.loc[trade_dates.notna()].dt.strftime("%Y%m%d")
        for column in ["开盘", "最高", "最低", "收盘", "成交量"]:
            df[column] = pd.to_numeric(df[column], errors="coerce")
        df["涨跌幅"] = df["收盘"].pct_change() * 100
        mask = (df["日期"] >= str(start_date)) & (df["日期"] <= str(end_date))
        return df.loc[mask].sort_values("日期").reset_index(drop=True)
    except Exception as exc:
        warnings.append(f"Sina history failed: {type(exc).__name__}: {exc}")
        return pd.DataFrame()


def _normalize_info(info_df: pd.DataFrame, ledger: SourceLedger) -> dict[str, Any]:
    info = {"name": None, "code": None, "industry": None, "listing_status": None, "listing_date": None}
    if info_df is None or info_df.empty or not {"item", "value"}.issubset(info_df.columns):
        for field in ["company.name", "company.industry", "company.listing_status"]:
            ledger.mark_missing(field, "stock_individual_info_em unavailable")
        return info

    lookup = {str(row["item"]).strip(): row["value"] for _, row in info_df.iterrows()}
    mapping = {
        "name": ["股票简称", "简称", "股票名称"],
        "code": ["股票代码"],
        "industry": ["行业", "所属行业"],
        "listing_status": ["上市状态"],
        "listing_date": ["上市时间", "上市日期"],
    }
    for target, labels in mapping.items():
        value = next((lookup.get(label) for label in labels if label in lookup), None)
        info[target] = value
        ledger.add(f"company.{target}", PUBLIC_SOURCE_EASTMONEY, "/".join(labels), missing=value is None)
    return info


def _pick_period_row(frame: pd.DataFrame, report_date: str) -> pd.Series | None:
    if frame is None or frame.empty or "REPORT_DATE" not in frame.columns:
        return None
    dates = pd.to_datetime(frame["REPORT_DATE"], errors="coerce").dt.strftime("%Y-%m-%d")
    exact = frame[dates == report_date]
    if not exact.empty:
        return exact.iloc[0]
    before = frame[dates <= report_date].copy()
    if not before.empty:
        before = before.assign(_date=pd.to_datetime(before["REPORT_DATE"], errors="coerce"))
        return before.sort_values("_date", ascending=False).iloc[0]
    return frame.iloc[0]


def _series_from_frame(frame: pd.DataFrame, value_keys: list[str], label: str) -> list[dict[str, Any]]:
    if frame is None or frame.empty or "REPORT_DATE" not in frame.columns:
        return []
    rows = []
    for _, row in frame.iterrows():
        value = _num(_scalar(row, value_keys))
        report_date = row.get("REPORT_DATE")
        if value is None or pd.isna(report_date):
            continue
        rows.append({"date": str(pd.to_datetime(report_date).date()), label: value})
    return sorted(rows, key=lambda item: item["date"])


def _merge_series(*series: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_date: dict[str, dict[str, Any]] = {}
    for items in series:
        for item in items:
            bucket = by_date.setdefault(item["date"], {"date": item["date"]})
            bucket.update({k: v for k, v in item.items() if k != "date"})
    return [by_date[key] for key in sorted(by_date.keys())]


def _safe_ratio(numerator: Any, denominator: Any) -> float | None:
    numerator_value = _num(numerator)
    denominator_value = _num(denominator)
    if numerator_value is None or denominator_value in (None, 0):
        return None
    return numerator_value / denominator_value


def _period_days(report_date: Any) -> int:
    suffix = str(report_date or "")[5:10]
    if suffix == "03-31":
        return 90
    if suffix == "06-30":
        return 181
    if suffix == "09-30":
        return 273
    return 365


def _average_pair(current: Any, previous: Any) -> float | None:
    current_value = _num(current)
    previous_value = _num(previous)
    if current_value is None or previous_value is None:
        return None
    return (current_value + previous_value) / 2


def _derive_financial_metrics(
    rows: list[dict[str, Any]],
    latest: dict[str, Any],
    report_date: str,
    ledger: SourceLedger,
    reporting_profile: dict[str, str],
) -> None:
    working_capital_applicable = _is_working_capital_applicable(reporting_profile)
    prior_row: dict[str, Any] | None = None
    latest_derived: dict[str, Any] = {}
    for row in rows:
        days = _period_days(row.get("date"))
        net_profit = row.get("parent_net_profit")
        operating_cash_flow = row.get("operating_cash_flow")
        total_assets = row.get("total_assets")
        accrual_profit = None
        accrual_ratio = None
        if working_capital_applicable and net_profit not in (None, 0) and operating_cash_flow is not None:
            row["operating_cash_flow_to_parent_net_profit"] = operating_cash_flow / abs(net_profit)
        if net_profit is not None and operating_cash_flow is not None:
            accrual_profit = net_profit - operating_cash_flow
            row["accrual_profit"] = accrual_profit
        if accrual_profit is not None and total_assets not in (None, 0):
            accrual_ratio = accrual_profit / total_assets * 100
            row["accrual_ratio"] = accrual_ratio

        if working_capital_applicable and prior_row:
            avg_receivable = _average_pair(row.get("accounts_receivable"), prior_row.get("accounts_receivable"))
            avg_inventory = _average_pair(row.get("inventory"), prior_row.get("inventory"))
            avg_payable = _average_pair(row.get("accounts_payable"), prior_row.get("accounts_payable"))
            revenue = row.get("revenue")
            operating_cost = row.get("operating_cost")

            receivable_days = _safe_ratio(days * avg_receivable, revenue) if avg_receivable is not None else None
            inventory_days = _safe_ratio(days * avg_inventory, operating_cost) if avg_inventory is not None else None
            payable_days = _safe_ratio(days * avg_payable, operating_cost) if avg_payable is not None else None
            if receivable_days is not None:
                row["receivable_turnover_days"] = receivable_days
            if inventory_days is not None:
                row["inventory_turnover_days"] = inventory_days
            if payable_days is not None:
                row["payable_turnover_days"] = payable_days
            if receivable_days is not None and inventory_days is not None:
                row["operating_cycle_days"] = receivable_days + inventory_days
            if receivable_days is not None and inventory_days is not None and payable_days is not None:
                row["cash_conversion_cycle_days"] = receivable_days + inventory_days - payable_days

        if str(row.get("date")) == report_date:
            latest_derived = {
                key: row.get(key)
                for key in [
                    "accrual_profit",
                    "accrual_ratio",
                    "operating_cash_flow_to_parent_net_profit",
                    "receivable_turnover_days",
                    "inventory_turnover_days",
                    "payable_turnover_days",
                    "operating_cycle_days",
                    "cash_conversion_cycle_days",
                ]
            }
        prior_row = row

    latest.update(latest_derived)
    derived_formulas = {
        "accrual_profit": "parent_net_profit - operating_cash_flow",
        "accrual_ratio": "accrual_profit / total_assets * 100",
        "operating_cash_flow_to_parent_net_profit": "operating_cash_flow / abs(parent_net_profit)",
        "receivable_turnover_days": "period_days * average_accounts_receivable / revenue",
        "inventory_turnover_days": "period_days * average_inventory / operating_cost",
        "payable_turnover_days": "period_days * average_accounts_payable / operating_cost",
        "operating_cycle_days": "receivable_turnover_days + inventory_turnover_days",
        "cash_conversion_cycle_days": "operating_cycle_days - payable_turnover_days",
    }
    turnover_fields = {
        "receivable_turnover_days",
        "inventory_turnover_days",
        "payable_turnover_days",
        "operating_cycle_days",
        "cash_conversion_cycle_days",
    }
    for field, formula in derived_formulas.items():
        if field == "operating_cash_flow_to_parent_net_profit" and not working_capital_applicable:
            latest[field] = None
            ledger.mark_not_applicable(
                f"financial.latest.{field}",
                _not_applicable_note(reporting_profile, "现金流利润比"),
            )
            continue
        if field in turnover_fields and not working_capital_applicable:
            latest[field] = None
            ledger.mark_not_applicable(
                f"financial.latest.{field}",
                _not_applicable_note(reporting_profile, "营运资本周转"),
            )
            continue
        if latest.get(field) is None:
            ledger.mark_missing(f"financial.latest.{field}", f"cannot calculate: {formula}")
        else:
            ledger.add(f"financial.latest.{field}", "calculated", formula, estimated=True)


def _derive_profitability_metrics(
    rows: list[dict[str, Any]],
    latest: dict[str, Any],
    report_date: str,
    ledger: SourceLedger,
    reporting_profile: dict[str, str],
) -> None:
    working_capital_applicable = _is_working_capital_applicable(reporting_profile)
    prior_row: dict[str, Any] | None = None
    for row in rows:
        revenue = row.get("revenue")
        cost = row.get("operating_cost")
        parent_profit = row.get("parent_net_profit")
        if working_capital_applicable and row.get("gross_margin") is None and revenue not in (None, 0) and cost is not None:
            row["gross_margin"] = (revenue - cost) / revenue * 100
        if row.get("net_margin") is None and revenue not in (None, 0) and parent_profit is not None:
            row["net_margin"] = parent_profit / revenue * 100
        if row.get("roe") is None and parent_profit is not None and prior_row:
            avg_equity = _average_pair(row.get("parent_equity"), prior_row.get("parent_equity"))
            formula = "parent_net_profit / average_parent_equity * 100"
            estimated_note = _estimated_metric_note("ROE", "归母净利润 / 平均归母权益 * 100")
            if avg_equity in (None, 0):
                avg_equity = _average_pair(row.get("total_equity"), prior_row.get("total_equity"))
                formula = "parent_net_profit / average_total_equity * 100"
                estimated_note = _estimated_metric_note("ROE", "归母净利润 / 平均所有者权益合计 * 100", "未取到归母权益字段")
            if avg_equity in (None, 0):
                current_equity = row.get("total_assets") - row.get("total_liabilities") if row.get("total_assets") is not None and row.get("total_liabilities") is not None else None
                prior_equity = prior_row.get("total_assets") - prior_row.get("total_liabilities") if prior_row.get("total_assets") is not None and prior_row.get("total_liabilities") is not None else None
                avg_equity = _average_pair(current_equity, prior_equity)
                formula = "parent_net_profit / average(total_assets - total_liabilities) * 100"
                estimated_note = _estimated_metric_note("ROE", "归母净利润 / 平均(总资产 - 总负债) * 100", "未取到权益字段")
            if avg_equity not in (None, 0):
                row["roe"] = parent_profit / avg_equity * 100
                row["roe_formula"] = formula
                row["roe_estimated_note"] = estimated_note
        prior_row = row

    latest_row = next((row for row in rows if str(row.get("date")) == report_date), None)
    if latest_row:
        for field in ["gross_margin", "net_margin", "roe"]:
            if latest.get(field) is None and latest_row.get(field) is not None:
                latest[field] = latest_row.get(field)
                formula = {
                    "gross_margin": "(revenue - operating_cost) / revenue * 100",
                    "net_margin": "parent_net_profit / revenue * 100",
                    "roe": latest_row.get("roe_formula") or "parent_net_profit / average_parent_equity * 100",
                }[field]
                note = latest_row.get("roe_estimated_note") if field == "roe" else ""
                ledger.add(f"financial.latest.{field}", "calculated", formula, estimated=True, note=note)


def _build_financials(
    profit_df: pd.DataFrame,
    balance_df: pd.DataFrame,
    cash_df: pd.DataFrame,
    indicator_df: pd.DataFrame,
    report_date: str,
    ledger: SourceLedger,
    reporting_profile: dict[str, str],
    source: str = PUBLIC_SOURCE_EASTMONEY,
) -> dict[str, Any]:
    profit_row = _pick_period_row(profit_df, report_date)
    balance_row = _pick_period_row(balance_df, report_date)
    cash_row = _pick_period_row(cash_df, report_date)
    indicator_row = _pick_period_row(indicator_df, report_date)

    fields = {
        "revenue": (profit_row, ["TOTAL_OPERATE_INCOME", "OPERATE_INCOME"], source),
        "parent_net_profit": (profit_row, ["PARENT_NETPROFIT", "NETPROFIT"], source),
        "deducted_net_profit": (profit_row, ["DEDUCT_PARENT_NETPROFIT"], source),
        "gross_margin": (indicator_row, ["XSMLL", "MLR"], source),
        "net_margin": (indicator_row, ["XSJLL"], source),
        "roe": (indicator_row, ["ROEJQ", "ROEKCJQ"], source),
        "operating_cash_flow": (cash_row, ["NETCASH_OPERATE", "NETCASH_OPERATENOTE"], source),
        "operating_cost": (profit_row, ["OPERATE_COST", "TOTAL_OPERATE_COST"], source),
        "total_assets": (balance_row, ["TOTAL_ASSETS"], source),
        "total_liabilities": (balance_row, ["TOTAL_LIABILITIES"], source),
        "parent_equity": (balance_row, ["TOTAL_PARENT_EQUITY", "PARENT_EQUITY"], source),
        "total_equity": (balance_row, ["TOTAL_EQUITY"], source),
        "accounts_receivable": (balance_row, ["ACCOUNTS_RECE", "NOTE_ACCOUNTS_RECE"], source),
        "inventory": (balance_row, ["INVENTORY"], source),
        "accounts_payable": (balance_row, ["ACCOUNTS_PAYABLE", "ACCOUNTS_PAY", "NOTE_ACCOUNTS_PAYABLE", "NOTE_ACCOUNTS_PAY"], source),
    }

    latest: dict[str, Any] = {}
    deferred_profitability_fields = {"gross_margin", "net_margin", "roe"}
    working_capital_applicable = _is_working_capital_applicable(reporting_profile)
    non_applicable_latest_fields = set()
    if not working_capital_applicable:
        non_applicable_latest_fields = {
            "gross_margin",
            "operating_cost",
            "accounts_receivable",
            "inventory",
            "accounts_payable",
        }
    for name, (row, keys, source) in fields.items():
        if name in non_applicable_latest_fields:
            latest[name] = None
            topic = "毛利率" if name == "gross_margin" else "营运资本"
            ledger.mark_not_applicable(
                f"financial.latest.{name}",
                _not_applicable_note(reporting_profile, topic),
            )
            continue
        value = _num(_scalar(row, keys))
        latest[name] = value
        if value is None and name in deferred_profitability_fields:
            continue
        ledger.add(f"financial.latest.{name}", source, "/".join(keys), missing=value is None)

    latest["debt_ratio"] = None
    if latest.get("total_assets") and latest.get("total_liabilities") is not None:
        latest["debt_ratio"] = latest["total_liabilities"] / latest["total_assets"] * 100
        ledger.add("financial.latest.debt_ratio", "calculated", "total_liabilities / total_assets", estimated=True)
    else:
        ledger.mark_missing("financial.latest.debt_ratio", "total assets or liabilities unavailable")

    series = _merge_series(
        _series_from_frame(profit_df, ["TOTAL_OPERATE_INCOME", "OPERATE_INCOME"], "revenue"),
        _series_from_frame(profit_df, ["PARENT_NETPROFIT", "NETPROFIT"], "parent_net_profit"),
        _series_from_frame(profit_df, ["DEDUCT_PARENT_NETPROFIT"], "deducted_net_profit"),
        _series_from_frame(profit_df, ["OPERATE_COST", "TOTAL_OPERATE_COST"], "operating_cost"),
        _series_from_frame(cash_df, ["NETCASH_OPERATE", "NETCASH_OPERATENOTE"], "operating_cash_flow"),
        _series_from_frame(balance_df, ["TOTAL_ASSETS"], "total_assets"),
        _series_from_frame(balance_df, ["TOTAL_LIABILITIES"], "total_liabilities"),
        _series_from_frame(balance_df, ["TOTAL_PARENT_EQUITY", "PARENT_EQUITY"], "parent_equity"),
        _series_from_frame(balance_df, ["TOTAL_EQUITY"], "total_equity"),
        _series_from_frame(balance_df, ["ACCOUNTS_RECE", "NOTE_ACCOUNTS_RECE"], "accounts_receivable"),
        _series_from_frame(balance_df, ["INVENTORY"], "inventory"),
        _series_from_frame(balance_df, ["ACCOUNTS_PAYABLE", "ACCOUNTS_PAY", "NOTE_ACCOUNTS_PAYABLE", "NOTE_ACCOUNTS_PAY"], "accounts_payable"),
        _series_from_frame(indicator_df, ["XSMLL", "MLR"], "gross_margin"),
        _series_from_frame(indicator_df, ["XSJLL"], "net_margin"),
        _series_from_frame(indicator_df, ["ROEJQ", "ROEKCJQ"], "roe"),
    )
    series = [row for row in series if str(row.get("date", "")) <= report_date]
    for row in series:
        if row.get("total_assets") and row.get("total_liabilities") is not None:
            row["debt_ratio"] = row["total_liabilities"] / row["total_assets"] * 100
    _derive_profitability_metrics(series, latest, report_date, ledger, reporting_profile)
    for name in deferred_profitability_fields:
        if name in non_applicable_latest_fields:
            continue
        if latest.get(name) is None:
            _, keys, source = fields[name]
            ledger.add(f"financial.latest.{name}", source, "/".join(keys), missing=True)
    _derive_financial_metrics(series, latest, report_date, ledger, reporting_profile)

    return {"latest": latest, "series": series, "reporting_profile": reporting_profile}


def _build_snapshot(
    code: str,
    quote_df: pd.DataFrame,
    hist_df: pd.DataFrame,
    ledger: SourceLedger,
    *,
    require_history: bool = True,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    spot_row = None
    if quote_df is not None and not quote_df.empty:
        for col in ["代码", "股票代码"]:
            if col in quote_df.columns:
                match = quote_df[quote_df[col].astype(str).str.zfill(6) == code]
                if not match.empty:
                    spot_row = match.iloc[0]
                    break

    latest_price = _num(_scalar(spot_row, ["最新价", "最新", "收盘", "close"]))
    market_cap = _num(_scalar(spot_row, ["总市值", "流通市值"]))
    pe = _num(_scalar(spot_row, ["市盈率TTM", "市盈率-动态", "市盈率", "PE"]))
    pb = _num(_scalar(spot_row, ["市净率", "PB"]))

    if latest_price is None and hist_df is not None and not hist_df.empty and "收盘" in hist_df.columns:
        latest_price = _num(hist_df.sort_values("日期").iloc[-1]["收盘"])
        ledger.add("snapshot.latest_price", PUBLIC_SOURCE_SINA, "history.收盘", estimated=True)
    else:
        quote_source = _scalar(spot_row, ["来源"]) or PUBLIC_SOURCE_SINA
        ledger.add("snapshot.latest_price", quote_source, "quote.最新价", missing=latest_price is None)

    quote_source = _scalar(spot_row, ["来源"]) or PUBLIC_SOURCE_SINA
    ledger.add("snapshot.market_cap", quote_source, "quote.总市值/流通市值", missing=market_cap is None)
    ledger.add("valuation.pe", quote_source, "quote.市盈率TTM/市盈率", missing=pe is None)
    ledger.add("valuation.pb", quote_source, "quote.市净率", missing=pb is None)

    price_history = []
    if hist_df is not None and not hist_df.empty:
        for _, row in hist_df.tail(260).iterrows():
            price_history.append(
                {
                    "date": str(row.get("日期")),
                    "close": _num(row.get("收盘")),
                    "pct_chg": _num(row.get("涨跌幅")),
                    "turnover": _num(row.get("换手率")),
                }
            )
        ledger.add("price_history", PUBLIC_SOURCE_SINA, "Sina history endpoint")
    elif require_history:
        ledger.mark_missing("price_history", "public history endpoint unavailable")
    else:
        ledger.add("price_history", "not_requested", missing=False, note="quick mode skips unused price-history chart")

    snapshot = {
        "latest_price": latest_price,
        "market_cap": market_cap,
        "price_change_pct": _num(_scalar(spot_row, ["涨跌幅"])),
        "turnover_rate": _num(_scalar(spot_row, ["换手率"])),
    }
    valuation = {"pe": pe, "pb": pb, "ps": None}
    return snapshot, valuation, price_history


def _build_peer_rows(peer_codes: list[str], spot_df: pd.DataFrame, ledger: SourceLedger) -> list[dict[str, Any]]:
    rows = []
    for peer in peer_codes:
        code = normalize_code(peer)
        row = None
        if spot_df is not None and not spot_df.empty and "代码" in spot_df.columns:
            match = spot_df[spot_df["代码"].astype(str).str.zfill(6) == code]
            if not match.empty:
                row = match.iloc[0]
        rows.append(
            {
                "code": code,
                "name": _scalar(row, ["名称", "股票简称"]) or code,
                "pe": _num(_scalar(row, ["市盈率TTM", "市盈率-动态", "市盈率", "PE"])),
                "pb": _num(_scalar(row, ["市净率", "PB"])),
                "market_cap": _num(_scalar(row, ["总市值", "流通市值"])),
            }
        )
    ledger.add("peers.valuation_rows", PUBLIC_SOURCE_TENCENT, "quote/valuation public fields", missing=not rows)
    return rows


def _fetch_announcements(ak, code: str, period: str, warnings: list[str], ledger: SourceLedger) -> list[dict[str, Any]]:
    if ak is None:
        ledger.mark_missing("announcements", "AkShare unavailable")
        return []
    details = period_details(period)
    year = int(details["year"])
    keyword = details["report_name"]
    frame = _safe_call(
        "CNINFO disclosures",
        lambda: ak.stock_zh_a_disclosure_report_cninfo(
            symbol=code,
            market="沪深京",
            keyword=keyword,
            start_date=f"{year}0101",
            end_date=date.today().strftime("%Y%m%d"),
        ),
        warnings,
    )
    ledger.add("announcements", PUBLIC_SOURCE_CNINFO, "stock_zh_a_disclosure_report_cninfo", missing=frame.empty)
    return _as_records(frame, limit=10)


def _announcements_for_depth(ak, code: str, period: str, depth: str, warnings: list[str], ledger: SourceLedger) -> list[dict[str, Any]]:
    if depth != "full":
        ledger.add("announcements", "not_requested", missing=False, note="quick mode skips slower announcement wrapper; use --depth full for CNINFO announcement table")
        return []
    return _fetch_announcements(ak, code, period, warnings, ledger)


def _fetch_shareholders(ak, code: str, depth: str, warnings: list[str], ledger: SourceLedger) -> list[dict[str, Any]]:
    if depth != "full":
        ledger.add("shareholders", "not_requested", missing=False, note="quick mode skips shareholder table")
        return []
    frame = _safe_call("main shareholders", lambda: ak.stock_main_stock_holder(stock=code), warnings)
    ledger.add("shareholders", PUBLIC_SOURCE_AKSHARE, "stock_main_stock_holder", missing=frame.empty)
    return _as_records(frame, limit=10)


def demo_data(period: str = "2025A") -> dict[str, Any]:
    ledger = SourceLedger()
    details = period_details(period)
    code = "600519"
    company = {"name": "贵州茅台", "code": code, "industry": "白酒", "listing_status": "上市", "listing_date": "2001-08-27"}
    for field in ["name", "code", "industry", "listing_status", "listing_date"]:
        ledger.add(f"company.{field}", "demo fixture", field, estimated=True)
    series = [
        {"date": "2022-12-31", "revenue": 127554000000, "parent_net_profit": 62716000000, "deducted_net_profit": 62700000000, "operating_cash_flow": 36699000000, "operating_cost": 10368000000, "gross_margin": 91.87, "net_margin": 49.18, "roe": 31.86, "total_assets": 254365000000, "total_liabilities": 48982000000, "accounts_receivable": 280000000, "inventory": 38825000000, "accounts_payable": 2500000000, "debt_ratio": 19.26},
        {"date": "2023-12-31", "revenue": 150560000000, "parent_net_profit": 74734000000, "deducted_net_profit": 74710000000, "operating_cash_flow": 66594000000, "operating_cost": 11882000000, "gross_margin": 92.11, "net_margin": 49.64, "roe": 34.19, "total_assets": 272700000000, "total_liabilities": 44860000000, "accounts_receivable": 310000000, "inventory": 42064000000, "accounts_payable": 2700000000, "debt_ratio": 16.45},
        {"date": "2024-12-31", "revenue": 173834000000, "parent_net_profit": 86228000000, "deducted_net_profit": 86200000000, "operating_cash_flow": 78642000000, "operating_cost": 13508000000, "gross_margin": 92.23, "net_margin": 49.60, "roe": 35.02, "total_assets": 296880000000, "total_liabilities": 48010000000, "accounts_receivable": 340000000, "inventory": 46431000000, "accounts_payable": 2900000000, "debt_ratio": 16.17},
        {"date": "2025-12-31", "revenue": 190854000000, "parent_net_profit": 94980000000, "deducted_net_profit": 94950000000, "operating_cash_flow": 90030000000, "operating_cost": 15268000000, "gross_margin": 92.00, "net_margin": 49.77, "roe": 34.70, "total_assets": 325000000000, "total_liabilities": 53200000000, "accounts_receivable": 360000000, "inventory": 51280000000, "accounts_payable": 3100000000, "debt_ratio": 16.37},
    ]
    price_history = [
        {"date": f"2025-{month:02d}-28", "close": value, "pct_chg": None, "turnover": None}
        for month, value in enumerate([1510, 1488, 1532, 1605, 1572, 1628, 1660, 1712, 1688, 1725, 1764, 1810], start=1)
    ]
    for field in [
        "snapshot.latest_price",
        "snapshot.market_cap",
        "valuation.pe",
        "valuation.pb",
        "valuation.ps",
        "financial.latest.revenue",
        "financial.latest.parent_net_profit",
        "financial.latest.deducted_net_profit",
        "financial.latest.operating_cash_flow",
        "financial.latest.operating_cost",
        "financial.latest.total_assets",
        "financial.latest.total_liabilities",
        "financial.latest.accounts_receivable",
        "financial.latest.inventory",
        "financial.latest.accounts_payable",
    ]:
        ledger.add(field, "demo fixture", field, estimated=True)
    reporting_profile = {"type": "industrial", "label": "一般工商企业报表"}
    _derive_financial_metrics(series, series[-1], details["report_date"], ledger, reporting_profile)
    return {
        "company": company,
        "period": details["period"],
        "period_label": details["label"],
        "period_report_name": details["report_name"],
        "period_scope": details["scope"],
        "period_report_date": details["report_date"],
        "comparison_report_date": details["previous_report_date"],
        "snapshot": {"latest_price": 1810.0, "market_cap": 2273000000000, "price_change_pct": 1.2, "turnover_rate": 0.38},
        "valuation": {"pe": 24.1, "pb": 8.9, "ps": 11.9},
        "financial": {"latest": series[-1], "series": series, "reporting_profile": reporting_profile},
        "price_history": price_history,
        "peers": [
            {"code": "000858", "name": "五粮液", "pe": 18.2, "pb": 3.6, "market_cap": 530000000000},
            {"code": "000568", "name": "泸州老窖", "pe": 20.5, "pb": 4.8, "market_cap": 260000000000},
            {"code": "600519", "name": "贵州茅台", "pe": 24.1, "pb": 8.9, "market_cap": 2273000000000},
        ],
        "announcements": [{"公告标题": "贵州茅台2025年年度报告", "公告时间": "2026-04-17", "公告链接": "demo://cninfo/600519/2025A"}],
        "shareholders": [],
        "warnings": ["Demo data is synthetic and should not be used for investment decisions."],
        "source_records": ledger.to_list(),
        "source_checks": [],
    }


def fetch_public_equity_data(
    code: str,
    period: str,
    *,
    peers: list[str] | None = None,
    depth: str = "quick",
    demo: bool = False,
    benchmark_sources: bool = False,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    def report(message: str) -> None:
        if progress:
            progress(message)

    if demo:
        report("using bundled synthetic demo data")
        return demo_data(period=normalize_period(period))

    normalized_code = normalize_code(code)
    period = normalize_period(period)
    details = period_details(period)
    explicit_peers = explicit_peer_codes(normalized_code, peers)
    ledger = SourceLedger()
    warnings: list[str] = []
    source_checks: list[dict[str, Any]] = []
    report("checking AkShare availability")
    ak, ak_error = _import_akshare()
    if ak is None:
        warnings.append(ak_error or "AkShare unavailable; financial statements and CNINFO announcement wrappers were not fetched.")
        source_checks.append(
            {
                "source": PUBLIC_SOURCE_AKSHARE,
                "path": "python import akshare",
                "status": "unavailable",
                "duration_ms": 0,
                "rows": 0,
                "note": ak_error or "AkShare unavailable",
            }
        )
    else:
        source_checks.append(
            {
                "source": PUBLIC_SOURCE_AKSHARE,
                "path": "python import akshare",
                "status": "available",
                "duration_ms": 0,
                "rows": 0,
                "note": "",
            }
        )

    year, report_date, period_kind = period_to_report_date(period)
    hist_start = f"{max(year - 2, 1990)}0101"
    today = date.today().strftime("%Y%m%d")
    auto_profile: dict[str, Any] = {}
    if explicit_peers:
        peers = explicit_peers
        ledger.add("peers.explicit_group", "user input", ",".join(peers), note="用户显式传入 --peers，已覆盖自动同行选择。")
    else:
        report("discovering same-industry peers")
        peer_timeout = 3 if depth == "quick" else 6
        peers, auto_profile = _auto_peer_codes(normalized_code, warnings, ledger, source_checks, timeout=peer_timeout)
        if not peers:
            report("trying local industry snapshot peer fallback")
            # 第二级兜底：本地行业快照
            snapshot_peers, snapshot_industry = _snapshot_peer_codes(normalized_code, limit=7)
            if snapshot_peers:
                peers = snapshot_peers
                snapshot = _load_industry_snapshot()
                generated_at = snapshot.get("generated_at", "unknown")
                ledger.add(
                    "peers.snapshot_group",
                    PUBLIC_SOURCE_LOCAL_SNAPSHOT,
                    f"{snapshot_industry} (snapshot {generated_at})",
                    estimated=True,
                    note=f"push2 实时同行不可用，使用本地行业快照离线兜底（行业：{snapshot_industry}，快照生成于 {generated_at}）。",
                )
                # 如果 push2 profile 没拿到行业，用快照中的行业信息补充
                if not auto_profile.get("industry") and snapshot_industry:
                    auto_profile["industry"] = snapshot_industry
            else:
                report("trying built-in sample peer fallback")
                # 第三级兜底：硬编码白名单
                peers = default_peers_for(normalized_code)
                if peers:
                    ledger.add(
                        "peers.sample_group",
                        "built-in sample peer fallback",
                        ",".join(peers),
                        estimated=True,
                        note="自动行业同行与本地快照均不可用，使用内置样例同行组兜底；该组仅覆盖常见示例股票，不代表全市场通用同行。",
                    )
                else:
                    ledger.add("peers", "not_available", missing=True, note="没有显式同行，自动行业同行不可用，本地快照未收录，且无内置样例兜底。")

    all_quote_codes = [normalized_code, *peers]
    report("fetching company profiles and public quotes")
    cninfo_profiles = _fetch_cninfo_stock_list(all_quote_codes, warnings, ledger)

    if depth == "full" and ak is not None:
        info_df = _safe_call("company profile", lambda: ak.stock_individual_info_em(symbol=normalized_code, timeout=8), warnings)
        company = _normalize_info(info_df, ledger)
    else:
        company = {"name": None, "code": None, "industry": None, "listing_status": None, "listing_date": None}
        if depth == "full" and ak is None:
            ledger.mark_missing("company.industry", "AkShare unavailable")
            ledger.mark_missing("company.listing_date", "AkShare unavailable")
        else:
            if auto_profile.get("industry"):
                company["industry"] = auto_profile.get("industry")
                ledger.add("company.industry", PUBLIC_SOURCE_EASTMONEY_PUSH2, "stock profile f127", missing=False)
            else:
                ledger.add("company.industry", "not_requested", missing=False, note="quick mode skips slow company profile endpoint when automatic peer profile is unavailable")
            if auto_profile.get("listing_date"):
                company["listing_date"] = auto_profile.get("listing_date")
                ledger.add("company.listing_date", PUBLIC_SOURCE_EASTMONEY_PUSH2, "stock profile f189", missing=False)
            else:
                ledger.add("company.listing_date", "not_requested", missing=False, note="quick mode skips slow company profile endpoint when automatic peer profile is unavailable")
    company["code"] = normalized_code
    ledger.add("company.code", "user input", "symbol")

    cninfo_company = cninfo_profiles.get(normalized_code, {})
    for key in ["name", "listing_status"]:
        if not company.get(key) and cninfo_company.get(key):
            company[key] = cninfo_company.get(key)
            ledger.add(f"company.{key}", PUBLIC_SOURCE_CNINFO_LIST, f"stockList.{key}", missing=False)
    if not company.get("name") and auto_profile.get("name"):
        company["name"] = auto_profile.get("name")
        ledger.add("company.name", PUBLIC_SOURCE_EASTMONEY_PUSH2, "stock profile f58", missing=False)

    started_at = time.perf_counter()
    tencent_quote_df = _fetch_tencent_quotes(all_quote_codes, warnings)
    source_checks.append(
        _source_check(PUBLIC_SOURCE_TENCENT, "qt.gtimg.cn quote batch", started_at, status="ok" if not tencent_quote_df.empty else "empty", rows=len(tencent_quote_df))
    )
    started_at = time.perf_counter()
    sina_quote_df = _fetch_sina_quote(normalized_code, warnings)
    source_checks.append(
        _source_check(PUBLIC_SOURCE_SINA, "hq.sinajs.cn quote", started_at, status="ok" if not sina_quote_df.empty else "empty", rows=len(sina_quote_df))
    )
    quote_df = tencent_quote_df if not tencent_quote_df.empty else sina_quote_df
    if not company.get("name") and quote_df is not None and not quote_df.empty:
        company["name"] = _scalar(quote_df.iloc[0], ["名称"])
        ledger.add("company.name", _scalar(quote_df.iloc[0], ["来源"]) or PUBLIC_SOURCE_SINA, "quote.名称", missing=company["name"] is None)
    hist_df = _fetch_sina_history(normalized_code, hist_start, today, warnings) if depth == "full" else pd.DataFrame()
    snapshot, valuation, price_history = _build_snapshot(normalized_code, quote_df, hist_df, ledger, require_history=depth == "full")

    is_annual = period_kind == "A"
    symbol = em_symbol(normalized_code)
    report("fetching financial statements from public endpoints")
    direct_financial_frames, direct_company_type = _fetch_direct_em_financial_sheets(symbol, report_date, period_kind, warnings, source_checks, quick=depth == "quick")
    direct_complete = all(not direct_financial_frames.get(name, pd.DataFrame()).empty for name in ["profit", "balance", "cash"])

    if direct_complete:
        profit_df = direct_financial_frames["profit"]
        balance_df = direct_financial_frames["balance"]
        cash_df = direct_financial_frames["cash"]
        indicator_df = pd.DataFrame()
        if ak is not None:
            source_checks.append(
                {
                    "source": PUBLIC_SOURCE_AKSHARE,
                    "path": "EastMoney wrappers",
                    "status": "skipped",
                    "duration_ms": 0,
                    "rows": 0,
                    "note": "direct EastMoney financial path returned required sheets first",
                }
            )
            if benchmark_sources:
                _benchmark_akshare_financial_sheets(ak, normalized_code, symbol, period_kind, source_checks)
    elif ak is None or depth == "quick":
        profit_df = direct_financial_frames.get("profit", pd.DataFrame())
        balance_df = direct_financial_frames.get("balance", pd.DataFrame())
        cash_df = direct_financial_frames.get("cash", pd.DataFrame())
        indicator_df = pd.DataFrame()
        if ak is not None and depth == "quick":
            source_checks.append(
                {
                    "source": PUBLIC_SOURCE_AKSHARE,
                    "path": "EastMoney wrappers",
                    "status": "skipped",
                    "duration_ms": 0,
                    "rows": 0,
                    "note": "quick mode does not wait for slow AkShare financial fallback when direct EastMoney sheets are incomplete",
                }
            )
    elif is_annual:
        financial_tasks = {
            "profit": ("annual profit sheet", lambda: _report_sheet_with_fallback(symbol, "profit", report_date, lambda: ak.stock_profit_sheet_by_yearly_em(symbol=symbol), warnings, report_date_type="1")),
            "balance": ("annual balance sheet", lambda: _report_sheet_with_fallback(symbol, "balance", report_date, lambda: ak.stock_balance_sheet_by_yearly_em(symbol=symbol), warnings, report_date_type="1")),
            "cash": ("annual cash-flow sheet", lambda: _report_sheet_with_fallback(symbol, "cash", report_date, lambda: ak.stock_cash_flow_sheet_by_yearly_em(symbol=symbol), warnings, report_date_type="1")),
            "indicator": ("financial indicators", lambda: ak.stock_financial_analysis_indicator_em(symbol=dotted_symbol(normalized_code), indicator="按报告期")),
        }
    else:
        financial_tasks = {
            "profit": ("report-period profit sheet", lambda: _report_sheet_with_fallback(symbol, "profit", report_date, lambda: ak.stock_profit_sheet_by_report_em(symbol=symbol), warnings)),
            "balance": ("balance sheet", lambda: _report_sheet_with_fallback(symbol, "balance", report_date, lambda: ak.stock_balance_sheet_by_report_em(symbol=symbol), warnings)),
            "cash": ("report-period cash-flow sheet", lambda: _report_sheet_with_fallback(symbol, "cash", report_date, lambda: ak.stock_cash_flow_sheet_by_report_em(symbol=symbol), warnings)),
            "indicator": ("financial indicators", lambda: ak.stock_financial_analysis_indicator_em(symbol=dotted_symbol(normalized_code), indicator="按报告期")),
        }

    if not direct_complete and ak is not None and depth != "quick":
        for idx, (name, (label, fn)) in enumerate(financial_tasks.items()):
            if idx > 0:
                time.sleep(1.0 + random.uniform(0.1, 0.5))
            started_at = time.perf_counter()
            start_iso = datetime.now().isoformat()
            frame = _safe_call(label, fn, warnings)
            source_checks.append(
                _source_check(PUBLIC_SOURCE_AKSHARE, label, started_at, status="ok" if not frame.empty else "empty", rows=len(frame), start_iso=start_iso)
            )
            if name == "profit" and direct_financial_frames.get("profit", pd.DataFrame()).empty:
                profit_df = frame
            elif name == "balance" and direct_financial_frames.get("balance", pd.DataFrame()).empty:
                balance_df = frame
            elif name == "cash" and direct_financial_frames.get("cash", pd.DataFrame()).empty:
                cash_df = frame
            elif name == "indicator":
                indicator_df = frame
        if "profit_df" not in locals():
            profit_df = direct_financial_frames.get("profit", pd.DataFrame())
        if "balance_df" not in locals():
            balance_df = direct_financial_frames.get("balance", pd.DataFrame())
        if "cash_df" not in locals():
            cash_df = direct_financial_frames.get("cash", pd.DataFrame())
        if "indicator_df" not in locals():
            indicator_df = pd.DataFrame()
    reporting_profile = _reporting_profile(direct_company_type, profit_df, company)
    profile_note = reporting_profile.get("note") or "; ".join(
        item
        for item in [
            reporting_profile.get("label", ""),
            reporting_profile.get("evidence", ""),
            f"confidence={reporting_profile.get('confidence')}" if reporting_profile.get("confidence") else "",
        ]
        if item
    )
    ledger.add(
        "financial.reporting_profile",
        PUBLIC_SOURCE_EASTMONEY_DIRECT if direct_company_type else "calculated",
        "companyType/financial statement columns",
        note=profile_note,
    )
    financial_source = PUBLIC_SOURCE_EASTMONEY_DIRECT if direct_complete or ak is None or depth == "quick" else PUBLIC_SOURCE_EASTMONEY
    financial = _build_financials(profit_df, balance_df, cash_df, indicator_df, report_date, ledger, reporting_profile, source=financial_source)

    latest_revenue = financial.get("latest", {}).get("revenue")
    if valuation.get("ps") is None and snapshot.get("market_cap") is not None and latest_revenue:
        valuation["ps"] = snapshot["market_cap"] / latest_revenue
        ledger.add("valuation.ps", "calculated", "market_cap / revenue", estimated=True)
    else:
        ledger.add("valuation.ps", PUBLIC_SOURCE_EASTMONEY, "calculated from public fields", missing=valuation.get("ps") is None)

    data = {
        "company": company,
        "period": period,
        "period_label": details["label"],
        "period_report_name": details["report_name"],
        "period_scope": details["scope"],
        "period_report_date": report_date,
        "comparison_report_date": details["previous_report_date"],
        "snapshot": snapshot,
        "valuation": valuation,
        "financial": financial,
        "price_history": price_history,
        "peers": _build_peer_rows([normalized_code, *peers], quote_df, ledger),
        "announcements": [],
        "shareholders": [],
        "warnings": warnings,
        "source_records": ledger.to_list(),
        "source_checks": source_checks,
    }
    report("fetching announcements and shareholder context")
    data["announcements"] = _announcements_for_depth(ak, normalized_code, period, depth, warnings, ledger)
    data["shareholders"] = _fetch_shareholders(ak, normalized_code, depth, warnings, ledger) if ak is not None else []
    data["source_records"] = ledger.to_list()
    if ak is None:
        if depth == "full":
            ledger.mark_missing("shareholders", "AkShare unavailable")
        data["source_records"] = ledger.to_list()

    if not data["company"].get("name"):
        data["company"]["name"] = normalized_code
    if not data["company"].get("industry"):
        data["company"]["industry"] = "数据缺失"
    return data

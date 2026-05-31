from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skill" / "a-share-equity-research" / "scripts"
ASSETS = ROOT / "skill" / "a-share-equity-research" / "assets"

sys.path.insert(0, str(SCRIPTS))

from build_report import parse_request_code  # noqa: E402
from fetch_public_data import _snapshot_peer_codes  # noqa: E402


class OpenSourceContractTests(unittest.TestCase):
    def test_parse_common_a_share_request(self) -> None:
        self.assertEqual(parse_request_code("分析 贵州茅台 2025 年报"), "600519")
        self.assertEqual(parse_request_code("分析 002594 2025Q3"), "002594")

    # ------------------------------------------------------------------ #
    #  Schema v2 structural assertions
    # ------------------------------------------------------------------ #
    def test_industry_snapshot_schema_v2(self) -> None:
        """Verify that the snapshot conforms to schema v2."""
        snapshot = json.loads((ASSETS / "industry_peers.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(snapshot.get("schema_version", 1), 2,
                                "schema_version must be >= 2")
        self.assertIsInstance(snapshot.get("code_to_boards"), dict,
                              "code_to_boards must be a dict")
        self.assertIsInstance(snapshot.get("preferred_industry"), dict,
                              "preferred_industry must be a dict")
        # Backward-compat field
        self.assertIsInstance(snapshot.get("code_to_board"), dict,
                              "code_to_board compat field must be a dict")
        self.assertIsInstance(snapshot.get("boards"), list)
        self.assertGreaterEqual(snapshot["total_boards"], 100)
        self.assertGreaterEqual(snapshot["total_stocks_indexed"], 900)

    def test_snapshot_keeps_third_party_data_notice(self) -> None:
        """The bundled snapshot must not be presented as MIT-licensed data."""
        snapshot = json.loads((ASSETS / "industry_peers.json").read_text(encoding="utf-8"))
        notice_name = snapshot.get("data_notice")
        self.assertEqual(notice_name, "DATA_NOTICE.md")
        self.assertIn("excluded from repository MIT license", snapshot.get("license_scope", ""))
        notice = (ASSETS / notice_name).read_text(encoding="utf-8")
        self.assertIn("does not grant any license to third-party data", notice)
        self.assertIn("Public accessibility of an endpoint does not by itself imply", notice)

    # ------------------------------------------------------------------ #
    #  Board metadata: every board must carry provider/tier
    # ------------------------------------------------------------------ #
    def test_board_metadata_fields(self) -> None:
        """Every board entry must have provider and tier fields."""
        snapshot = json.loads((ASSETS / "industry_peers.json").read_text(encoding="utf-8"))
        for board in snapshot["boards"]:
            with self.subTest(board_code=board.get("board_code")):
                self.assertIn("provider", board,
                              f"Board {board.get('board_code')} missing 'provider'")
                self.assertIn("tier", board,
                              f"Board {board.get('board_code')} missing 'tier'")

    # ------------------------------------------------------------------ #
    #  Curated fallback boards must be clearly marked
    # ------------------------------------------------------------------ #
    def test_curated_fallback_marked_correctly(self) -> None:
        """Curated core fallback boards must have provider='curated' and source_type='curated_core_fallback'."""
        snapshot = json.loads((ASSETS / "industry_peers.json").read_text(encoding="utf-8"))
        curated_codes = {"CUR_BANK", "CUR_PRECIOUS_METALS", "CUR_WHITE_GOODS", "CUR_LIQUOR", "CUR_SECURITIES"}
        found_curated = set()
        for board in snapshot["boards"]:
            if board.get("board_code", "").startswith("CUR_"):
                found_curated.add(board["board_code"])
                with self.subTest(board_code=board["board_code"]):
                    self.assertEqual(board.get("provider"), "curated",
                                     f"Curated board {board['board_code']} must have provider='curated'")
                    self.assertEqual(board.get("source_type"), "curated_core_fallback",
                                     f"Curated board {board['board_code']} must have source_type='curated_core_fallback'")
        # All expected curated boards must be present
        self.assertTrue(curated_codes.issubset(found_curated),
                        f"Missing curated boards: {curated_codes - found_curated}")

    # ------------------------------------------------------------------ #
    #  No concept (t:4) boards in default peer mapping
    # ------------------------------------------------------------------ #
    def test_no_concept_boards_in_preferred_industry(self) -> None:
        """Concept boards (tier=concept) must not appear in preferred_industry."""
        snapshot = json.loads((ASSETS / "industry_peers.json").read_text(encoding="utf-8"))
        for board in snapshot.get("boards", []):
            if board.get("tier") == "concept":
                # None of this board's constituents should have this industry as preferred
                industry = board.get("industry")
                preferred = snapshot.get("preferred_industry", {})
                concept_preferred = [code for code, ind in preferred.items() if ind == industry]
                self.assertEqual(len(concept_preferred), 0,
                                 f"Concept industry '{industry}' should not be preferred for any stock, "
                                 f"but found: {concept_preferred[:5]}")

    # ------------------------------------------------------------------ #
    #  Six key stocks: offline peer lookup must work
    # ------------------------------------------------------------------ #
    def test_six_key_stocks_offline_peer_available(self) -> None:
        """All six key stocks must be resolvable to peers via offline snapshot only."""
        expected = {
            "600519": ["酿酒", "白酒"],
            "600030": ["证券"],
            "300750": ["电池"],
            "601398": ["银行"],
            "601899": ["贵金属"],
            "000651": ["白色家电"],
        }
        for code, keywords in expected.items():
            with self.subTest(code=code):
                peers, industry = _snapshot_peer_codes(code)
                self.assertIsNotNone(industry,
                                     f"Stock {code} must have a non-None industry from snapshot")
                matched = any(kw in industry for kw in keywords)
                self.assertTrue(matched,
                                f"Stock {code} industry='{industry}' does not contain "
                                f"any of expected keywords {keywords}")
                self.assertGreaterEqual(len(peers), 3,
                                        f"Stock {code} must have >= 3 peers, got {len(peers)}")
                self.assertNotIn(code, peers,
                                 f"Stock {code} must not appear in its own peer list")

    # ------------------------------------------------------------------ #
    #  preferred_industry == code_to_board (compat check)
    # ------------------------------------------------------------------ #
    def test_preferred_industry_equals_compat_code_to_board(self) -> None:
        """The backward-compat code_to_board must equal preferred_industry."""
        snapshot = json.loads((ASSETS / "industry_peers.json").read_text(encoding="utf-8"))
        preferred = snapshot.get("preferred_industry", {})
        compat = snapshot.get("code_to_board", {})
        self.assertEqual(preferred, compat,
                         "code_to_board must be identical to preferred_industry for backward compat")

    # ------------------------------------------------------------------ #
    #  Demo report build
    # ------------------------------------------------------------------ #
    def test_demo_report_builds_without_network_dependency(self) -> None:
        with self.subTest("demo build"):
            import tempfile

            with tempfile.TemporaryDirectory(prefix="a_share_unittest_") as tmp:
                result = subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS / "build_report.py"),
                        "--demo",
                        "--format",
                        "html",
                        "--depth",
                        "quick",
                        "--quiet",
                        "--output-dir",
                        tmp,
                    ],
                    cwd=SCRIPTS.parent,
                    text=True,
                    capture_output=True,
                    timeout=60,
                )
                self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
                out = Path(tmp)
                self.assertTrue((out / "600519_2025A_report.html").exists())
                self.assertTrue((out / "600519_2025A_data_sources.json").exists())
                self.assertTrue((out / "600519_2025A_missing_fields.md").exists())


if __name__ == "__main__":
    unittest.main()

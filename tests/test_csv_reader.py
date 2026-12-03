import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.csv_reader import CsvValidationError, read_stocks
from app.sync import run_sync


ROOT = Path(__file__).resolve().parents[1]


class CsvReaderTests(unittest.TestCase):
    def test_missing_and_zero_byte_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.csv"
            empty = Path(directory) / "empty.csv"
            empty.write_bytes(b"")

            with self.assertRaisesRegex(CsvValidationError, "не найден"):
                read_stocks(missing)
            with self.assertRaisesRegex(CsvValidationError, "0 байт"):
                read_stocks(empty)

    def test_directory_is_rejected_as_invalid_csv_path(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(CsvValidationError, "не найден"):
                read_stocks(directory)

    def test_header_only_file_is_explicit_empty_export(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "empty.csv"
            path.write_text("баркод;остаток\n", encoding="utf-8")
            self.assertEqual(read_stocks(path), {})

    def test_safe_smoke_fixture_is_valid(self):
        stocks = read_stocks(ROOT / "data" / "stocks_smoke.csv")
        self.assertEqual(stocks, {
            "2096468273856": 1,
            "2084961955010": 2,
            "2072872571511": 3,
        })

    def test_identical_duplicates_are_merged(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "stocks.csv"
            path.write_text(
                "баркод;остаток\n123456;10\n123456;10\n",
                encoding="utf-8",
            )
            self.assertEqual(read_stocks(path), {"123456": 10})

    def test_sanitized_copy_of_real_sample_is_valid(self):
        source = ROOT / "data" / "stocks.csv"
        source_lines = source.read_text(encoding="utf-8-sig").splitlines()
        excluded_lines = {271, 732, 746, 924, 2813, 2156, 2623}
        with tempfile.TemporaryDirectory() as directory:
            sanitized = Path(directory) / "stocks.valid.csv"
            sanitized.write_text(
                "\n".join(
                    line for number, line in enumerate(source_lines, start=1)
                    if number not in excluded_lines
                ) + "\n",
                encoding="utf-8",
            )
            stocks = read_stocks(sanitized)

        self.assertEqual(len(stocks), 3029)
        self.assertEqual(stocks["2064181154851"], 120)
        self.assertEqual(stocks["2042764545586"], 172)

    def test_real_sample_is_rejected_before_any_wb_client_is_created(self):
        config = SimpleNamespace(
            STOCKS_CSV=str(ROOT / "data" / "stocks.csv"),
            TOKEN="not-a-real-token",
            MARKETPLACE_URL="https://marketplace-api.essentq.ru",
            CONTENT_URL="https://content-api.essentq.ru",
            REQUEST_TIMEOUT=1,
            WAREHOUSE_ID="0",
        )
        with patch("app.sync.WBClient") as wb_client:
            result = run_sync(config, logging.getLogger("test-sync"))

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["updated"], 0)
        self.assertEqual(result["total"], 0)
        self.assertEqual(len(result["errors"]), 6)
        self.assertTrue(any("Строка 271" in error for error in result["errors"]))
        self.assertTrue(any("Строка 732" in error for error in result["errors"]))
        self.assertTrue(any("Строка 746" in error for error in result["errors"]))
        self.assertTrue(any("Строка 924" in error for error in result["errors"]))
        self.assertTrue(any("Строка 2813" in error for error in result["errors"]))
        self.assertTrue(any("Строка 2623" in error and "конфликтующий дубль" in error
                            for error in result["errors"]))
        wb_client.assert_not_called()


    def test_missing_csv_stops_before_wb_client_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            config = SimpleNamespace(
                STOCKS_CSV=str(Path(directory) / "missing.csv"),
                TOKEN="not-a-real-token",
                MARKETPLACE_URL="https://marketplace-api.essentq.ru",
                CONTENT_URL="https://content-api.essentq.ru",
                REQUEST_TIMEOUT=1,
                WAREHOUSE_ID="0",
                DRY_RUN=False,
                ALLOW_REAL_WRITES=True,
            )
            with patch("app.sync.WBClient") as wb_client:
                result = run_sync(config, logging.getLogger("test-sync"))

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["updated"], 0)
        self.assertEqual(result["total"], 0)
        self.assertIn("не найден", result["errors"][0])
        wb_client.assert_not_called()

    def test_explicit_dry_run_never_sends_stock_put(self):
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "stocks.csv"
            csv_path.write_text("баркод;остаток\n123456;5\n", encoding="utf-8")
            config = SimpleNamespace(
                STOCKS_CSV=str(csv_path),
                TOKEN="not-a-real-token",
                MARKETPLACE_URL="https://marketplace-api.essentq.ru",
                CONTENT_URL="https://content-api.essentq.ru",
                REQUEST_TIMEOUT=1,
                WAREHOUSE_ID="0",
                DRY_RUN=False,
                ALLOW_REAL_WRITES=True,
            )
            with patch("app.sync.WBClient") as wb_client_class:
                client = wb_client_class.return_value
                client.get_barcode_map.return_value = {"123456": 1001}
                result = run_sync(
                    config, logging.getLogger("test-sync"), dry_run=True
                )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["updated"], 0)
        self.assertEqual(result["total"], 1)
        client.update_stock.assert_not_called()


if __name__ == "__main__":
    unittest.main()

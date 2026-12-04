import tempfile
import unittest
from pathlib import Path

from app.csv_reader import CsvValidationError, read_stocks


class CsvReaderTests(unittest.TestCase):
    def test_second_round_source_file_is_parsed_without_editing_it(self):
        source = Path(__file__).resolve().parents[1] / "data" / "stocks (2).csv"
        stocks = read_stocks(source)
        self.assertEqual(len(stocks), 3636)
        self.assertEqual(stocks.warehouse_names, {"Основной", "Подольск"})
        self.assertEqual(stocks[("Основной", "2036210978219")], 0)
        self.assertEqual(stocks[("Основной", "2025067470786")], 12)
        self.assertEqual(stocks[("Подольск", "2073265867105")], 0)
        self.assertEqual(len(stocks.warnings), 7)

    def test_reads_rows_by_warehouse(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "stocks.csv"
            path.write_text(
                "баркод;склад;остаток\n111;Основной;8\n111;Подольск;3\n",
                encoding="utf-8",
            )
            stocks = read_stocks(path)
        self.assertEqual(stocks, {("Основной", "111"): 8, ("Подольск", "111"): 3})

    def test_empty_missing_and_directory_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.csv"
            empty = Path(directory) / "empty.csv"
            empty.write_bytes(b"")
            with self.assertRaises(CsvValidationError):
                read_stocks(missing)
            with self.assertRaises(CsvValidationError):
                read_stocks(empty)
            with self.assertRaises(CsvValidationError):
                read_stocks(directory)

    def test_header_only_is_empty_export(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "empty.csv"
            path.write_text("баркод;склад;остаток\n", encoding="utf-8")
            self.assertEqual(read_stocks(path), {})

    def test_bad_values_are_normalized_and_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "stocks.csv"
            path.write_text(
                "баркод;склад;остаток\n"
                "111;Основной;\n"
                "222;Основной;н/д\n"
                "333;Основной;12,5\n"
                "444;Подольск;-3\n",
                encoding="utf-8",
            )
            stocks = read_stocks(path)
        self.assertEqual(stocks, {
            ("Основной", "111"): 0,
            ("Основной", "222"): 0,
            ("Основной", "333"): 12,
            ("Подольск", "444"): 0,
        })
        self.assertEqual(len(stocks.warnings), 4)

    def test_conflicting_duplicate_is_zero_only_for_its_warehouse(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "stocks.csv"
            path.write_text(
                "баркод;склад;остаток\n"
                "111;Основной;8\n111;Основной;3\n"
                "111;Подольск;5\n",
                encoding="utf-8",
            )
            stocks = read_stocks(path)
        self.assertEqual(stocks[("Основной", "111")], 0)
        self.assertEqual(stocks[("Подольск", "111")], 5)
        self.assertTrue(any("КОНФЛИКТ ДУБЛЯ" in warning for warning in stocks.warnings))

    def test_identical_duplicates_are_collapsed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "stocks.csv"
            path.write_text(
                "баркод;склад;остаток\n111;Основной;8\n111;Основной;8\n",
                encoding="utf-8",
            )
            self.assertEqual(read_stocks(path), {("Основной", "111"): 8})


if __name__ == "__main__":
    unittest.main()

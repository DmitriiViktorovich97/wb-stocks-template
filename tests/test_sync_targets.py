import logging
import unittest

from app.csv_reader import StockData
from app.sync import _build_targets


class SyncTargetTests(unittest.TestCase):
    def setUp(self):
        self.logger = logging.getLogger("test-targets")

    def test_same_barcode_is_independent_between_warehouses(self):
        stocks = StockData()
        stocks[("Основной", "111")] = 8
        stocks[("Подольск", "111")] = 3
        stocks.warehouse_names = {"Основной", "Подольск"}
        targets = _build_targets(
            stocks, {"111": 1001},
            {"Основной": "200272", "Подольск": "806813"},
            {("200272", 1001): 2, ("806813", 1001): 1},
            self.logger,
        )
        self.assertEqual(
            [(x["warehouse_id"], x["source_amount"], x["orders"], x["amount"]) for x in targets],
            [("200272", 8, 2, 6), ("806813", 3, 1, 2)],
        )

    def test_order_count_never_makes_stock_negative(self):
        stocks = StockData()
        stocks[("Подольск", "111")] = 1
        stocks.warehouse_names = {"Подольск"}
        targets = _build_targets(
            stocks, {"111": 1001}, {"Подольск": "806813"},
            {("806813", 1001): 4}, self.logger,
        )
        self.assertEqual(targets[0]["amount"], 0)

    def test_unknown_warehouse_fails_closed(self):
        stocks = StockData()
        stocks[("Неизвестный", "111")] = 1
        stocks.warehouse_names = {"Неизвестный"}
        with self.assertRaisesRegex(RuntimeError, "неизвестные склады"):
            _build_targets(stocks, {"111": 1001}, {"Основной": "200272"}, {}, self.logger)


if __name__ == "__main__":
    unittest.main()

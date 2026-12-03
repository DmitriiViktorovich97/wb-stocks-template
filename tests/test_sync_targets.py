import unittest

from app.sync import _build_targets


class SyncTargetTests(unittest.TestCase):
    def test_single_barcode_creates_one_target(self):
        self.assertEqual(
            _build_targets({"111": 7}, {"111": 1001}),
            [("111", 1001, 7)],
        )

    def test_alias_barcodes_with_same_amount_create_one_target(self):
        self.assertEqual(
            _build_targets(
                {"111": 7, "222": 7},
                {"111": 1001, "222": 1001},
            ),
            [("111, 222", 1001, 7)],
        )

    def test_alias_barcodes_with_different_amounts_abort(self):
        with self.assertRaisesRegex(RuntimeError, "разные остатки"):
            _build_targets(
                {"111": 7, "222": 9},
                {"111": 1001, "222": 1001},
            )

    def test_missing_alias_in_nonempty_csv_aborts(self):
        with self.assertRaisesRegex(RuntimeError, "отсутствуют 222"):
            _build_targets(
                {"111": 7},
                {"111": 1001, "222": 1001},
            )

    def test_unknown_csv_barcode_aborts(self):
        with self.assertRaisesRegex(RuntimeError, "Не найдены карточки WB"):
            _build_targets({"999": 7}, {"111": 1001})

    def test_empty_export_zeros_each_unique_chrt_id_once(self):
        self.assertEqual(
            _build_targets(
                {},
                {
                    "111": 1001,
                    "222": 1001,
                    "333": 1002,
                },
            ),
            [
                ("111, 222", 1001, 0),
                ("333", 1002, 0),
            ],
        )


if __name__ == "__main__":
    unittest.main()

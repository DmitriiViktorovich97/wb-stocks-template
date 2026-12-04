import tempfile
import unittest
from pathlib import Path

from app.sync import _code_fingerprint, _load_marking_codes, _meta_sgtin_values


class MarkingCodeTests(unittest.TestCase):
    def test_multiple_unique_sgtins_for_one_gtin_are_kept(self):
        first = "010208188893599621ABC123\x1d93TAIL1"
        second = "010208188893599621ABC456\x1d93TAIL2"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "codes.txt"
            path.write_text(first + "\n" + second + "\n", encoding="utf-8")
            codes = _load_marking_codes(path)
        self.assertEqual(codes["2081888935996"], [first, second])
        self.assertNotEqual(_code_fingerprint(first), _code_fingerprint(second))

    def test_existing_sgtin_is_read_from_meta_details(self):
        values = _meta_sgtin_values([
            {"key": "sgtin", "value": "010208188893599621ABC123\x1d93TAIL"},
            {"key": "uin", "value": "123"},
        ])
        self.assertEqual(values, {"010208188893599621ABC123\x1d93TAIL"})


if __name__ == "__main__":
    unittest.main()

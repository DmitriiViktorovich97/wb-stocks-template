"""Проверки двухфакторного разрешения записи и маскировки токена."""
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.sync import run_sync
from app.wb_client import WBClient


class WriteAuthorizationTests(unittest.TestCase):
    def run_case(self, dry_run_flag, allow_real_writes, explicit_dry_run=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        csv_path = Path(temp.name) / "stocks.csv"
        csv_path.write_text("баркод;склад;остаток\n123456;Основной;5\n", encoding="utf-8")
        codes_path = Path(temp.name) / "codes.txt"
        codes_path.write_text("", encoding="utf-8")
        config = SimpleNamespace(
            STOCKS_CSV=str(csv_path), TOKEN="test-token",
            MARKETPLACE_URL="https://marketplace.example",
            CONTENT_URL="https://content.example", REQUEST_TIMEOUT=1,
            WAREHOUSE_MAP={"Основной": "1"}, MARKING_CODES_FILE=str(codes_path),
            MARKING_STATE_FILE=str(Path(temp.name) / "marking.json"),
            MARKED_ARTICLES={"TS-0163", "TS-0482"},
            DRY_RUN=dry_run_flag, ALLOW_REAL_WRITES=allow_real_writes,
        )
        with patch("app.sync.WBClient") as client_class:
            client = client_class.return_value
            client.get_barcode_map.return_value = {"123456": 1001}
            client.get_fbs_orders.return_value = []
            client.get_order_statuses.return_value = {}
            client.get_new_orders.return_value = []
            client.get_stocks.return_value = [{"chrtId": 1001, "amount": 5}]
            result = run_sync(config, logging.getLogger("test-security"), dry_run=explicit_dry_run)
        return result, client

    def test_real_put_requires_both_configuration_flags(self):
        for dry_run_flag, allow_real_writes in ((True, True), (True, False), (False, False)):
            with self.subTest(DRY_RUN=dry_run_flag, ALLOW_REAL_WRITES=allow_real_writes):
                result, client = self.run_case(dry_run_flag, allow_real_writes)
                self.assertEqual(result["status"], "completed")
                client.update_stocks.assert_not_called()

    def test_both_flags_authorize_scheduled_real_put(self):
        result, client = self.run_case(False, True)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["updated"], 1)
        client.update_stocks.assert_called_once_with("1", [{"chrtId": 1001, "amount": 5}])
        client.get_stocks.assert_called_once_with("1", [1001])

    def test_explicit_dry_run_cannot_be_overridden_by_config(self):
        result, client = self.run_case(False, True, explicit_dry_run=True)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["updated"], 0)
        client.update_stock.assert_not_called()


class TokenLoggingTests(unittest.TestCase):
    def test_sgtin_values_are_redacted_from_request_logs(self):
        logger = logging.getLogger("test-sgtin-redaction")
        logger.setLevel(logging.INFO)
        code = "010208188893599621ABC123\\x1d93SECRET"
        with self.assertLogs(logger, level="INFO") as captured:
            client = WBClient(
                token="test-token",
                marketplace_url="https://marketplace.example",
                content_url="https://content.example",
                logger=logger,
            )
            response = SimpleNamespace(
                status_code=204, ok=True, text="", headers={},
            )
            with patch.object(client.session, "request", return_value=response):
                client.request(
                    "PUT", "https://marketplace.example/orders/1/meta/sgtin",
                    json_body={"sgtins": [code]}, sensitive_body=True,
                )
        output = "\\n".join(captured.output)
        self.assertNotIn("SECRET", output)
        self.assertIn("***REDACTED***", output)


    def test_authorization_token_is_redacted_from_request_logs(self):
        logger = logging.getLogger("test-token-redaction")
        logger.setLevel(logging.INFO)
        with self.assertLogs(logger, level="INFO") as captured:
            client = WBClient(
                token="super-secret-token",
                marketplace_url="https://marketplace.example",
                content_url="https://content.example",
                logger=logger,
            )
            response = SimpleNamespace(
                status_code=200, ok=True, text='{"echo":"super-secret-token"}',
                headers={"Content-Type": "application/json"},
            )
            with patch.object(client.session, "request", return_value=response):
                client.request("GET", "https://marketplace.example/test")
        output = "\n".join(captured.output)
        self.assertNotIn("super-secret-token", output)
        self.assertIn("***REDACTED***", output)


if __name__ == "__main__":
    unittest.main()

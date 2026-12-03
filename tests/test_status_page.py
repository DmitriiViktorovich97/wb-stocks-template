"""Тесты локальной страницы статуса без обращения к WB API."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from app.status_page import StatusServer, load_state


class StatusPageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_file = Path(self.temp_dir.name) / "state.json"
        self.callback_result = True
        self.callback_calls = 0

        def start_callback():
            self.callback_calls += 1
            return self.callback_result

        self.server = StatusServer(
            host="127.0.0.1",
            port=0,
            state_file=str(self.state_file),
            start_callback=start_callback,
        )
        self.port = self.server.server.server_address[1]
        self.server.start()
        self.base_url = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.server.close()
        self.temp_dir.cleanup()

    def request(self, path, method="GET"):
        req = urllib.request.Request(
            self.base_url + path,
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=3) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode("utf-8")

    def test_status_page_is_available(self):
        status, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn("Синхронизация остатков WB FBS", body)
        self.assertIn("/api/run-once", body)

    def test_missing_state_returns_waiting(self):
        status, body = self.request("/api/status")
        self.assertEqual(status, 200)
        state = json.loads(body)
        self.assertEqual(state["status"], "waiting")
        self.assertEqual(state["updated"], 0)

    def test_existing_state_is_returned(self):
        self.state_file.write_text(
            json.dumps({"status": "completed", "updated": 12}),
            encoding="utf-8",
        )
        state = load_state(self.state_file)
        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["updated"], 12)

    def test_manual_run_returns_accepted(self):
        status, body = self.request("/api/run-once", method="POST")
        self.assertEqual(status, 202)
        self.assertEqual(json.loads(body)["message"], "Проверка запущена")
        self.assertEqual(self.callback_calls, 1)

    def test_manual_run_returns_conflict_when_busy(self):
        self.callback_result = False
        status, body = self.request("/api/run-once", method="POST")
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["message"], "Проход уже выполняется")
        self.assertEqual(self.callback_calls, 1)

    def test_unknown_api_route_returns_404(self):
        status, _ = self.request("/unknown")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()

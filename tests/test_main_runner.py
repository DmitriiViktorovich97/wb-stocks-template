"""Тесты сохранения состояния и безопасного ручного запуска."""
import importlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


os.environ.setdefault("WB_TOKEN", "test-token")
os.environ.setdefault("WB_MARKETPLACE_URL", "https://marketplace.example")
os.environ.setdefault("WB_CONTENT_URL", "https://content.example")
os.environ.setdefault("WB_COMMON_URL", "https://common.example")
os.environ.setdefault("WB_WAREHOUSE_ID", "1")

main_module = importlib.import_module("main")


class SyncRunnerTests(unittest.TestCase):
    def test_final_state_is_saved_after_sync_finishes(self):
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "state.json"
            expected = {
                "status": "completed",
                "started_at": "2026-12-03T10:00:00+00:00",
                "finished_at": "2026-12-03T10:00:02+00:00",
                "duration_seconds": 2.0,
                "updated": 3,
                "total": 3,
                "errors": [],
                "message": "Синхронизация завершена",
            }

            def fake_sync(config, dry_run=None):
                running = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertEqual(running["status"], "running")
                self.assertIsNone(running["finished_at"])
                return expected

            with patch.object(main_module.config, "STATE_FILE", str(state_file)):
                with patch.object(main_module, "run_sync", side_effect=fake_sync):
                    runner = main_module.SyncRunner()
                    self.assertTrue(runner.run())

            saved = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(saved, expected)
            self.assertFalse(state_file.with_suffix(".json.tmp").exists())

    def test_manual_background_run_is_forced_to_dry_run(self):
        with patch.object(main_module.threading, "Thread") as thread_class:
            runner = main_module.SyncRunner()
            self.assertTrue(runner.start_background())

        kwargs = thread_class.call_args.kwargs
        self.assertEqual(kwargs["kwargs"], {"dry_run": True})
        thread_class.return_value.start.assert_called_once()

    def test_runner_rejects_overlapping_pass(self):
        runner = main_module.SyncRunner()
        runner.lock.acquire()
        try:
            self.assertFalse(runner.run())
        finally:
            runner.lock.release()


if __name__ == "__main__":
    unittest.main()

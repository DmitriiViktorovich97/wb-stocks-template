"""Запуск сервиса: python main.py; разовая проверка: python main.py --once."""
import argparse
import json
import logging
import threading
import time
from pathlib import Path

from app import config
from app.sync import run_sync


def setup_logging():
    log_path = Path(config.LOG_FILE)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[
            logging.FileHandler(log_path, encoding="utf-8"),
            logging.StreamHandler(),
        ],
        force=True,
    )


class SyncRunner:
    def __init__(self):
        self.lock = threading.Lock()

    def _save_state(self, result):
        state = dict(result)
        path = Path(config.STATE_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(path)

    def run(self, dry_run=None):
        if not self.lock.acquire(blocking=False):
            return False
        try:
            self._save_state({
                "status": "running",
                "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "finished_at": None,
                "duration_seconds": None,
                "updated": 0,
                "total": 0,
                "errors": [],
                "message": "Синхронизация выполняется.",
            })
            result = run_sync(config, dry_run=dry_run)
            self._save_state(result)
            return True
        finally:
            self.lock.release()

    def start_background(self):
        if self.lock.locked():
            return False
        # Manual launch follows the same two-key authorization as scheduled runs.
        # DRY_RUN=false and ALLOW_REAL_WRITES=true are both required for WB writes.
        thread = threading.Thread(
            target=self.run,
            name="manual-sync",
            daemon=True
        )
        thread.start()
        return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--once", action="store_true",
        help="выполнить один безопасный проход без PUT-запросов и завершить работу",
    )
    args = parser.parse_args()
    setup_logging()
    logger = logging.getLogger("main")
    runner = SyncRunner()

    if args.once:
        runner.run(dry_run=True)
        return

    from app.status_page import StatusServer

    server = StatusServer(
        host="localhost",
        port=config.STATUS_PORT,
        state_file=config.STATE_FILE,
        start_callback=runner.start_background,
    )
    server.start()
    logger.info("Страница статуса: http://localhost:%s", config.STATUS_PORT)

    try:
        while True:
            # Scheduled runs use the configured two-key write authorization.
            runner.run()
            time.sleep(config.INTERVAL)
    except KeyboardInterrupt:
        logger.info("Остановка сервиса")
    finally:
        server.close()


if __name__ == "__main__":
    main()

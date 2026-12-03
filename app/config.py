"""Настройки приложения из .env и переменных окружения."""
import os
from pathlib import Path


def _load_dotenv(path=".env"):
    env_path = Path(path)
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and (value is None or value == ""):
        raise SystemExit(f"Не задана настройка {name} (см. .env.example)")
    return value


def env_bool(name, default):
    value = str(env(name, default)).strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    raise SystemExit(f"Настройка {name} должна быть true или false")


_load_dotenv()

TOKEN = env("WB_TOKEN", required=True)
MARKETPLACE_URL = env("WB_MARKETPLACE_URL", required=True).rstrip("/")
CONTENT_URL = env("WB_CONTENT_URL", required=True).rstrip("/")
COMMON_URL = env("WB_COMMON_URL", required=True).rstrip("/")
WAREHOUSE_ID = env("WB_WAREHOUSE_ID", required=True)
STOCKS_CSV = env("STOCKS_CSV", "./data/stocks_test.csv")
INTERVAL = int(env("INTERVAL_SECONDS", "60"))
STATUS_PORT = int(env("STATUS_PORT", "8080"))
LOG_FILE = env("LOG_FILE", "./logs/sync.log")
STATE_FILE = env("STATE_FILE", "./state.json")
REQUEST_TIMEOUT = int(env("REQUEST_TIMEOUT", "30"))
DRY_RUN = env_bool("DRY_RUN", "true")
ALLOW_REAL_WRITES = env_bool("ALLOW_REAL_WRITES", "false")

if INTERVAL < 1:
    raise SystemExit("INTERVAL_SECONDS должен быть больше 0")
if REQUEST_TIMEOUT < 1:
    raise SystemExit("REQUEST_TIMEOUT должен быть больше 0")

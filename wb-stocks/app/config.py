import os
from pathlib import Path


def _load_dotenv(path=".env"):
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()


def env(name, default=None, required=False):
    v = os.environ.get(name, default)
    if required and not v:
        raise SystemExit(f"Не задана настройка {name} (см. .env.example)")
    return v


TOKEN = env("WB_TOKEN", required=True)
MARKETPLACE_URL = env("WB_MARKETPLACE_URL", required=True).rstrip("/")
CONTENT_URL = env("WB_CONTENT_URL", required=True).rstrip("/")
COMMON_URL = env("WB_COMMON_URL", required=True).rstrip("/")
WAREHOUSE_ID = env("WB_WAREHOUSE_ID", required=True)
STOCKS_CSV = env("STOCKS_CSV", "./data/stocks.csv")
INTERVAL = int(env("INTERVAL_SECONDS", "60"))
STATUS_PORT = int(env("STATUS_PORT", "8080"))

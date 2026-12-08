"""Настройки: пути и секреты берутся из окружения."""
import os, datetime
from pathlib import Path

MSK = datetime.timezone(datetime.timedelta(hours=3))
SEED_DIR = Path(__file__).resolve().parent.parent / "data-seed"

def data_dir() -> Path:
    return Path(os.environ.get("SPORT_DATA", "/var/lib/sport"))

def tg_token(): return os.environ.get("TG_TOKEN", "")
def tg_chat(): return os.environ.get("TG_CHAT", "")
def site_url(): return os.environ.get("SITE_URL", "").rstrip("/")

def now_msk() -> datetime.datetime:
    return datetime.datetime.now(MSK)

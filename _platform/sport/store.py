"""Файлы данных: чтение, атомарная запись, пути дней, журнал запусков."""
import json, os
from pathlib import Path
from . import settings

def jload(path, default):
    p = Path(path)
    if not p.exists(): return default
    with open(p, encoding="utf-8") as f: return json.load(f)

def jsave(path, obj):
    p = Path(path); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(p) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)

def root() -> Path: return settings.data_dir()
def day_dir(day: str) -> Path: return root() / "days" / day
def bets_path() -> Path: return root() / "bets.json"

def load_cfg() -> dict:
    cfg = jload(root() / "config.json", None)
    return cfg if cfg is not None else jload(settings.SEED_DIR / "config.json", {})

def load_bets() -> list: return jload(bets_path(), [])
def save_bets(bets): jsave(bets_path(), bets)
def load_ai_bank(): return jload(root() / "ai_bank.json", None)

def load_day(day: str):
    d = day_dir(day)
    return jload(d / "day.json", None), jload(d / "state.json", {"A": {}, "B": {}, "V": {}})

def save_state(day: str, st: dict): jsave(day_dir(day) / "state.json", st)

def list_days() -> list:
    d = root() / "days"
    return sorted(x.name for x in d.iterdir() if (x / "day.json").exists()) if d.exists() else []

def log_run(kind: str, info: dict):
    p = root() / "runs.jsonl"; p.parent.mkdir(parents=True, exist_ok=True)
    rec = dict(ts=settings.now_msk().strftime("%Y-%m-%d %H:%M:%S"), kind=kind, **info)
    with open(p, "a", encoding="utf-8") as f: f.write(json.dumps(rec, ensure_ascii=False) + "\n")

def last_runs(n=50) -> list:
    p = root() / "runs.jsonl"
    if not p.exists(): return []
    with open(p, encoding="utf-8") as f: lines = f.readlines()[-n:]
    out = []
    for l in lines:
        try: out.append(json.loads(l))
        except ValueError: pass
    return out[::-1]

"""Экспорт всех экранов Telegram-бота в один JSON-файл для бесплатного serverless-вебхука.

Обходит граф кнопок начиная со стартовых маршрутов (BFS по callback_data) и сохраняет
текст + клавиатуру каждого экрана. Работает за долю секунды и не требует постоянно работающего сервера.
"""
from __future__ import annotations

import json
import sys
from collections import deque
from pathlib import Path

from .. import settings, store, view
from ..notify import inline_kb
from . import handler, screens

SEED_ROUTES = [
    "home",
    "top",
    "bad",
    "day",
    "bets",
    "bank",
    "tac",
    "st",
    "reps",
    "help",
]


def _extract_callbacks(kb) -> list[str]:
    out = []
    for row in kb or []:
        for btn in row:
            if isinstance(btn, (list, tuple)) and len(btn) >= 2:
                cb = str(btn[1])
                if cb and not cb.startswith(("http://", "https://", "w:")) and cb != "noop":
                    out.append(cb[2:] if cb.startswith("x:") else cb)
    return out


def export_screens(out_path: str | Path, max_screens: int = 10000) -> dict:
    now = settings.now_msk()
    q = deque(SEED_ROUTES)
    seen: set[str] = set()
    rendered: dict[str, dict] = {}
    referenced: set[str] = set()

    # Кэшируем чтение файлов на время одного экспорта: иначе 1000+ экранов читают одни и те же JSON с диска.
    orig_day_view = view.day_view
    orig_load_bets = store.load_bets
    orig_load_cfg = store.load_cfg
    orig_list_days = store.list_days
    orig_load_day = store.load_day
    day_view_cache: dict = {}
    load_day_cache: dict = {}
    bets_cache = [None]
    cfg_cache = [None]
    days_cache = [None]

    def _cached_day_view(d, n=None):
        key = (d, n)
        if key not in day_view_cache:
            day_view_cache[key] = orig_day_view(d, n)
        return day_view_cache[key]

    def _cached_load_bets():
        if bets_cache[0] is None:
            bets_cache[0] = orig_load_bets()
        return bets_cache[0]

    def _cached_load_cfg():
        if cfg_cache[0] is None:
            cfg_cache[0] = orig_load_cfg()
        return cfg_cache[0]

    def _cached_list_days():
        if days_cache[0] is None:
            days_cache[0] = orig_list_days()
        return days_cache[0]

    def _cached_load_day(d):
        if d not in load_day_cache:
            load_day_cache[d] = orig_load_day(d)
        return load_day_cache[d]

    view.day_view = _cached_day_view
    store.load_bets = _cached_load_bets
    store.load_cfg = _cached_load_cfg
    store.list_days = _cached_list_days
    store.load_day = _cached_load_day
    try:
        while q and len(rendered) < max_screens:
            route = q.popleft()
            if route in seen:
                continue
            seen.add(route)
            text, kb = screens.render(route, now)
            rendered[route] = {
                "text": text,
                "reply_markup": inline_kb(kb),
            }
            for nxt in _extract_callbacks(kb):
                referenced.add(nxt)
                if nxt not in seen:
                    q.append(nxt)
    finally:
        view.day_view = orig_day_view
        store.load_bets = orig_load_bets
        store.load_cfg = orig_load_cfg
        store.list_days = orig_list_days
        store.load_day = orig_load_day

    missing = sorted(r for r in referenced if r not in rendered)
    if missing:
        raise RuntimeError(
            f"экспорт бота неполный (лимит {max_screens}, собрано {len(rendered)}): "
            f"{len(missing)} недоступных маршрутов (например: {', '.join(missing[:5])})"
        )

    payload = {
        "updated_at": now.strftime("%Y-%m-%d %H:%M:%S MSK"),
        "welcome": handler.WELCOME,
        "private": handler.PRIVATE,
        "menu_keyboard": handler.menu_keyboard(),
        "text_routes": handler.TEXT_ROUTES,
        "screens": rendered,
    }
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(p)
    return {"count": len(rendered), "bytes": p.stat().st_size, "path": str(p)}


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "_bot/screens.json"
    info = export_screens(target)
    print(f"bot screens exported: {info['count']} screens, {info['bytes']} bytes -> {info['path']}")

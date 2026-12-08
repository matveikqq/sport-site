"""Экспорт всех экранов Telegram-бота в один JSON-файл для бесплатного serverless-вебхука.

Обходит граф кнопок начиная со стартовых маршрутов (BFS по callback_data) и сохраняет
текст + клавиатуру каждого экрана. Работает за долю секунды и не требует постоянно работающего сервера.
"""
from __future__ import annotations

import json
import sys
from collections import deque
from pathlib import Path

from .. import settings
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


def export_screens(out_path: str | Path, max_screens: int = 250) -> dict:
    now = settings.now_msk()
    q = deque(SEED_ROUTES)
    seen: set[str] = set()
    rendered: dict[str, dict] = {}

    while q and len(rendered) < max_screens:
        route = q.popleft()
        if route in seen:
            continue
        seen.add(route)
        try:
            text, kb = screens.render(route, now)
        except Exception:
            continue
        rendered[route] = {
            "text": text,
            "reply_markup": inline_kb(kb),
        }
        for nxt in _extract_callbacks(kb):
            if nxt not in seen:
                q.append(nxt)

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

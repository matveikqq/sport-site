"""Бот с кнопками: разбор входящих сообщений и нажатий, опрос Telegram.

Отвечает только владельцу (TG_CHAT). Экран под сообщением обновляется на месте; кнопки из уведомлений открывают экран новым сообщением.
Опрос запускается из cron раз в минуту и живет чуть меньше минуты: на виртуальном хостинге нельзя держать постоянный процесс.
"""
import fcntl, time, traceback
from .. import notify, settings, store
from ..notify import inline_kb
from . import screens, tg

MENU = [["🟢 Выгодные", "⚽ Матчи"], ["🎯 Ставки", "💰 Банк"], ["📊 Тактики", "⚙️ Состояние"]]
TEXT_ROUTES = {"🟢 Выгодные": "top", "⚽ Матчи": "day", "🎯 Ставки": "bets", "💰 Банк": "bank", "📊 Тактики": "tac", "⚙️ Состояние": "st",
               "/start": "home", "/menu": "home", "/now": "top", "/top": "top", "/bad": "bad", "/matches": "day", "/bets": "bets", "/bank": "bank",
               "/tactics": "tac", "/status": "st", "/reports": "reps", "/help": "help"}
COMMANDS = [("now", "Выгодные сейчас"), ("bad", "Невыгодные сейчас"), ("matches", "Матчи дня"), ("bets", "Мои ставки"), ("bank", "Банк"),
            ("tactics", "Тактики"), ("reports", "Отчеты"), ("status", "Состояние сервиса"), ("menu", "Главное меню"), ("help", "Что умеет бот")]
PRIVATE = "Это личный бот, данные в нем закрыты."
WELCOME = "Кнопки внизу открывают разделы. Экран обновляется на месте: жми «Обновить» под сообщением."

def menu_keyboard():
    return {"keyboard": [[{"text": t} for t in row] for row in MENU], "resize_keyboard": True, "is_persistent": True}

def _is_owner(chat_id):
    owner = settings.tg_chat().strip()
    return bool(owner) and str(chat_id) == owner

def _drop_msg(api, chat, mid):
    try: api("deleteMessage", chat_id=chat, message_id=mid)
    except tg.TgError: pass

def _send_screen(api, chat, route, now):
    text, kb = screens.render(route, now)
    res = api("sendMessage", chat_id=chat, text=text, parse_mode="HTML", reply_markup=inline_kb(kb), disable_web_page_preview=True)
    new_id = res.get("message_id") if isinstance(res, dict) else None
    notify.clear("screen", keep=new_id, deleter=lambda mid: _drop_msg(api, chat, mid))

def handle(update, api=tg.call, now=None):
    """Обработать одно обновление Telegram."""
    q = update.get("callback_query")
    if q:
        chat = ((q.get("message") or {}).get("chat") or {}).get("id")
        if not _is_owner(chat):
            api("answerCallbackQuery", callback_query_id=q["id"], text=PRIVATE); return
        try: api("answerCallbackQuery", callback_query_id=q["id"])       # снять «часики» с кнопки; устаревшее нажатие не мешает показать экран
        except tg.TgError: pass
        data = q.get("data") or "home"
        if data == "noop": return
        if data.startswith("w:"):                          # ответ на вопрос сторожа «крышка закрыта?»
            from .. import run
            text, kb = run.watch_answer(data[2:], now)
            res = api("sendMessage", chat_id=chat, text=text, reply_markup=inline_kb(kb) if kb else None, disable_web_page_preview=True)
            new_id = res.get("message_id") if isinstance(res, dict) else None
            notify.remember("watch", q["message"]["message_id"])
            notify.clear("watch", keep=new_id, deleter=lambda mid: _drop_msg(api, chat, mid))
            return
        if data.startswith("x:"):
            _send_screen(api, chat, data[2:], now); return
        text, kb = screens.render(data, now)
        try:
            api("editMessageText", chat_id=chat, message_id=q["message"]["message_id"], text=text, parse_mode="HTML",
                reply_markup=inline_kb(kb), disable_web_page_preview=True)
        except tg.TgError as e:
            if "not modified" not in e.description: _send_screen(api, chat, data, now)   # сообщение слишком старое или удалено
        return
    m = update.get("message")
    if not m: return
    chat = (m.get("chat") or {}).get("id")
    if not _is_owner(chat):
        api("sendMessage", chat_id=chat, text=PRIVATE); return
    word = (m.get("text") or "").strip().split("@")[0]
    if word in ("/start", "/menu"):
        api("sendMessage", chat_id=chat, text=WELCOME, reply_markup=menu_keyboard())
    _send_screen(api, chat, TEXT_ROUTES.get(word, "home"), now)

def _health(root, error):
    """Запомнить, удался ли последний опрос: время последнего успеха и текст последней ошибки (для экрана «Состояние»)."""
    p = root / "bot_health.json"; h = store.jload(p, {})
    if error is None: h = {"ok_at": settings.now_msk().strftime("%Y-%m-%d %H:%M:%S"), "error": None}
    else: h = {"ok_at": h.get("ok_at"), "error": error}
    store.jsave(p, h)

def poll(seconds=57, api=tg.call, clock=time.monotonic, handle_fn=handle, sleep=time.sleep):
    """Принимать нажатия заданное число секунд (длинный опрос). Возвращает ok, busy, conflict или no token."""
    if not settings.tg_token(): return "no token"
    root = store.root(); root.mkdir(parents=True, exist_ok=True)
    with open(root / "bot.lock", "w") as lock:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError: return "busy"                      # прошлый запуск еще работает
        state_p = root / "bot_state.json"; offset = store.jload(state_p, {}).get("offset")
        deadline = clock() + seconds
        if api is tg.call: tg.warm()                       # соединение для ответов открыто заранее: первое нажатие не ждет
        while True:
            left = deadline - clock()
            if left < 2: return "ok"
            wait = max(1, min(25, int(left - 1)))
            try:
                updates = api("getUpdates", http_timeout=wait + 10, offset=offset, timeout=wait, allowed_updates=["message", "callback_query"])
            except tg.TgError as e:
                _health(root, f"Telegram {e.code}: {e.description}"[:200])
                if e.code == 409: return "conflict"        # сообщения этого бота забирает кто-то еще
                sleep(2); continue
            except Exception as e:
                _health(root, f"{type(e).__name__}: {e}"[:200])
                sleep(2); continue
            _health(root, None)
            for u in updates or []:
                offset = u["update_id"] + 1
                store.jsave(state_p, {"offset": offset})   # сначала запомнить место: сломанное обновление не должно повторяться бесконечно
                try: handle_fn(u)
                except Exception:
                    store.log_run("bot", {"error": traceback.format_exc()[-800:]})

def setup(api=tg.call):
    """Разовая настройка: меню команд, пропуск старых сообщений, приветствие владельцу."""
    api("setMyCommands", commands=[{"command": c, "description": d} for c, d in COMMANDS])
    last = api("getUpdates", offset=-1, timeout=0) or []
    if last: store.jsave(store.root() / "bot_state.json", {"offset": last[-1]["update_id"] + 1})
    chat = settings.tg_chat().strip()
    if chat:
        api("sendMessage", chat_id=chat, text="У бота появилось меню. " + WELCOME, reply_markup=menu_keyboard())
        _send_screen(api, chat, "home", None)
    return len(last)

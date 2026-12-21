"""Сообщения в Telegram (только отправка). Без токена тихо возвращает False."""
import http.client, json, os, socket, time, urllib.parse, urllib.request
from . import settings, store

ALERT_EVERY_MIN = 30
RETRY_PAUSE = 3
CONNECT_TIMEOUT = 2.5      # секунд на одну попытку соединения
V6_TRIES = 3               # попыток по IPv6, затем одна по IPv4

def prefer_ipv6(addrs):
    """Сначала адреса IPv6: с хостинга Telegram по IPv4 не отвечает (замерено 12.11.2026), а по IPv6 отвечает сразу.
    Если IPv6 на сервере нет, попытка отпадает мгновенно и идет IPv4."""
    return sorted(addrs, key=lambda r: r[0] != socket.AF_INET6)

def connect_fast(address, timeout=None, source_address=None):
    """Соединение короткими попытками. С хостинга примерно каждое шестое соединение с Telegram по IPv6 зависает,
    поэтому вместо одного долгого ожидания: до трех быстрых попыток по IPv6 и одна по IPv4. Затем сокету ставится обычный таймаут чтения."""
    infos = prefer_ipv6(socket.getaddrinfo(address[0], address[1], 0, socket.SOCK_STREAM))
    v6 = [i for i in infos if i[0] == socket.AF_INET6]; v4 = [i for i in infos if i[0] != socket.AF_INET6]
    plan = [v6[k % len(v6)] for k in range(V6_TRIES)] if v6 else []
    plan += v4[:1] if v6 else v4[:2]
    last = OSError("нет адресов для " + str(address[0]))
    for af, st, proto, _, sa in plan:
        s = socket.socket(af, st, proto)
        try:
            s.settimeout(CONNECT_TIMEOUT); s.connect(sa); s.settimeout(timeout)
            return s
        except OSError as e:
            last = e; s.close()
    raise last

class _Conn(http.client.HTTPSConnection):
    def __init__(self, *a, **k):
        super().__init__(*a, **k); self._create_connection = connect_fast

class _Handler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Conn, req, context=self._context)

_opener = urllib.request.build_opener(_Handler())

def _open(req, timeout=8):
    return _opener.open(req, timeout=timeout)

def _post(url, data):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), method="POST")
    with _open(req) as r:
        j = json.load(r)
    return (j.get("result") or True) if j.get("ok") else False

def inline_kb(rows):
    """Кнопки под сообщением: ряды пар (подпись, цель). Цель с http открывает ссылку, остальное приходит боту как нажатие."""
    return {"inline_keyboard": [[{"text": t, ("url" if v.startswith("http") else "callback_data"): v} for t, v in row] for row in rows]}

def _msgs_path():
    return store.root() / "chat_msgs.json"

def delete(msg_id):
    """Удалить свое сообщение в чате владельца. Ошибки (удалено раньше или старше 48 часов) тихо пропускаем."""
    tok, chat = settings.tg_token(), settings.tg_chat()
    if not tok or not chat or not msg_id: return False
    try:
        return bool(_post(f"https://api.telegram.org/bot{tok}/deleteMessage", {"chat_id": chat, "message_id": msg_id}))
    except Exception:
        return False

def remember(key, msg_id):
    """Запомнить номер сообщения под ключом, чтобы удалить его, когда придет более свежее."""
    if not key or not msg_id: return
    p = _msgs_path(); st = store.jload(p, {})
    ids = st.get(key) or []
    if msg_id not in ids:
        ids.append(msg_id); st[key] = ids; store.jsave(p, st)

def clear(key, keep=None, deleter=None):
    """Удалить все прошлые сообщения под ключом (кроме keep) и оставить в памяти только keep."""
    if not key: return
    p = _msgs_path(); st = store.jload(p, {})
    drop = deleter or delete
    for mid in st.get(key) or []:
        if mid != keep:
            try: drop(mid)
            except Exception: pass
    if keep: st[key] = [keep]
    else: st.pop(key, None)
    store.jsave(p, st)

def send(text, buttons=None, replace=None):
    tok, chat = settings.tg_token(), settings.tg_chat()
    if not tok or not chat:
        # сборщик без токена (временный, на другой машине) складывает сообщения в файл; их пересылает сервер командой relay
        out = os.environ.get("SPORT_OUTBOX")
        if not out: return False
        rec = {"text": text, "buttons": buttons}
        if replace: rec["replace"] = replace
        with open(out, "a", encoding="utf-8") as f: f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    data = {"chat_id": chat, "text": text[:3900], "disable_web_page_preview": "true"}
    if buttons: data["reply_markup"] = json.dumps(inline_kb(buttons), ensure_ascii=False)
    sent_ok = False
    mid = None
    for i in range(3):
        try:
            res = _post(f"https://api.telegram.org/bot{tok}/sendMessage", data)
            if not res: return False
            mid = res.get("message_id") if isinstance(res, dict) else None
            sent_ok = True
            break
        except Exception:
            if i < 2 and RETRY_PAUSE: time.sleep(RETRY_PAUSE)
    if not sent_ok: return False
    if replace:
        # очистка старого сообщения никогда не должна вызывать повторную отправку нового
        try: clear(replace, keep=mid)
        except Exception: pass
    return True

def alert(text, now=None, force=False):
    """Сообщение о сбое, не чаще одного в 30 минут (force — без паузы).
    Повторяющиеся ошибки с тем же текстом за один день не дублируются. Все сбои пишутся в журнал запусков."""
    now = now or settings.now_msk()
    day = now.strftime("%Y-%m-%d")
    p = store.root() / "alert_state.json"; st = store.jload(p, {})
    store.log_run("alert", {"text": text})
    sent_today = list(st.get("sent") or []) if st.get("day") == day else []
    if text in sent_today: return False
    if not force and st.get("last") and (now.timestamp() - st["last"]) < ALERT_EVERY_MIN * 60: return False
    ok = send("Сбой: " + text, buttons=[[("⚙️ Состояние", "x:st")]], replace="alert")
    if ok:
        sent_today.append(text)
        store.jsave(p, {"last": now.timestamp(), "day": day, "sent": sent_today[-50:], "active": True})
    return bool(ok)

def clear_alerts():
    """Удалить из чата висящее сообщение о сбое, когда работа восстановилась (без лишних запросов, если сбоев не было)."""
    p = store.root() / "alert_state.json"; st = store.jload(p, {})
    if not st.get("active"): return False
    st["active"] = False
    store.jsave(p, st)
    tok, chat = settings.tg_token(), settings.tg_chat()
    if tok and chat:
        try: clear("alert")
        except Exception: pass
        return True
    out = os.environ.get("SPORT_OUTBOX")
    if not out: return False
    with open(out, "a", encoding="utf-8") as f:
        f.write(json.dumps({"clear": ["alert"]}, ensure_ascii=False) + "\n")
    return True

def _who(b, cfg=None):
    from .core.bank import book_short
    sh = book_short(b.get("book"), cfg)
    return f"{sh} · " if sh else ""

def bet_line(b):
    head = _who(b, store.load_cfg())
    return f"{head}{b['match']}: {b['label']} за {b['odds']} ({b['ev']*100:+.1f}%, {', '.join(b['tactics'])})"

# ---------- сообщения о расчете ставок ----------
def _money(x): return "0" if not x else f"{x:+,.0f}".replace(",", " ")

def _icon(bets):
    s = sum(b.get("profit", 0) for b in bets)
    return "✅" if s > 0 else ("❌" if s < 0 else "↩️")

def _full(score):
    """Итог и первый тайм; у НБА записан только итог."""
    h1, _, ft = (score or "").rpartition(" / ")
    return ft, h1

def _banks(books): return "Банки: " + " · ".join(f"{bk['short']} {bk['balance']:,.0f}".replace(",", " ") for bk in books)

def _by_match(bets):
    out = {}
    for b in bets: out.setdefault((b["day"], str(b["n"])), []).append(b)
    return list(out.values())

def match_result(bets, books):
    """Одно сообщение о завершенном матче: счет, ставки с итогом, банки способов."""
    cfg = store.load_cfg()
    ft, h1 = _full(bets[0].get("score"))
    halftime = f" (первый тайм {h1})" if h1 else ""
    L = [f"{_icon(bets)} {bets[0]['match']} {ft}{halftime}"]
    L += [f"{_who(b, cfg)}{b['label']} за {b['odds']} — {b['result']} {_money(b.get('profit', 0))}" for b in bets]
    if books: L.append(_banks(books))
    return "\n".join(L)

def missed_summary(bets, books):
    """Одно сообщение обо всех ставках, рассчитанных утром, пока Mac спал."""
    L = ["Пока Mac спал, рассчитаны ставки:"]
    for g in _by_match(bets):
        L.append(f"{_icon(g)} {g[0]['match']} {_full(g[0].get('score'))[0]}: "
                 + "; ".join(f"{_who(b)}{b['label']} за {b['odds']} {_money(b.get('profit', 0))}" for b in g))
    if books: L.append(_banks(books))
    return "\n".join(L)

def chat_ids():
    """Чаты, которые написали боту (для настройки TG_CHAT)."""
    tok = settings.tg_token()
    if not tok: return []
    with _open(urllib.request.Request(f"https://api.telegram.org/bot{tok}/getUpdates"), timeout=20) as r:
        j = json.load(r)
    return sorted({(u["message"]["chat"]["id"], u["message"]["chat"].get("first_name", "")) for u in j.get("result", []) if u.get("message")})

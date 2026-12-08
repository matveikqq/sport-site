"""Клиент Telegram Bot API: один вызов call(метод, параметры).

Соединения постоянные: одно для длинного опроса, одно для ответов. С хостинга часть новых соединений с Telegram зависает,
поэтому нажатие кнопки не должно каждый раз открывать соединение заново."""
import http.client, json, urllib.parse
from .. import settings
from ..notify import _Conn     # соединение короткими попытками, сначала IPv6

HOST = "api.telegram.org"
STALE = (http.client.RemoteDisconnected, http.client.CannotSendRequest, http.client.ResponseNotReady,
         BrokenPipeError, ConnectionResetError, ConnectionAbortedError)
_conns = {}

class TgError(Exception):
    def __init__(self, code, description):
        super().__init__(f"{code}: {description}"); self.code = code; self.description = description or ""

def _enc(v):
    if isinstance(v, bool): return "true" if v else "false"
    if isinstance(v, (dict, list)): return json.dumps(v, ensure_ascii=False)
    return v

def _drop(kind):
    c = _conns.pop(kind, None)
    if c is not None:
        try: c.close()
        except Exception: pass

def _transport(path, body, timeout, kind):
    """POST по постоянному соединению: (код ответа, тело). Если соединение успело закрыться, одна попытка заново.
    После таймаута запрос не повторяется: он мог дойти, и повтор дал бы второе сообщение."""
    for attempt in (0, 1):
        c = _conns.get(kind)
        if c is None: c = _conns[kind] = _Conn(HOST, timeout=timeout)
        try:
            c.timeout = timeout
            if c.sock is not None: c.sock.settimeout(timeout)
            c.request("POST", path, body=body, headers={"Content-Type": "application/x-www-form-urlencoded", "Connection": "keep-alive"})
            r = c.getresponse()
            return r.status, r.read()
        except STALE:
            _drop(kind)
            if attempt: raise
        except BaseException:
            _drop(kind); raise

def warm():
    """Заранее открыть соединение для ответов, чтобы первое нажатие не ждало."""
    try:
        if "act" not in _conns:
            c = _Conn(HOST, timeout=15); c.connect(); _conns["act"] = c
    except Exception:
        _drop("act")

def call(method, http_timeout=15, **params):
    """Результат метода или TgError. Параметры со значением None не отправляются."""
    data = {k: _enc(v) for k, v in params.items() if v is not None}
    status, raw = _transport(f"/bot{settings.tg_token()}/{method}", urllib.parse.urlencode(data).encode(), http_timeout,
                             "poll" if method == "getUpdates" else "act")
    try: j = json.loads(raw)
    except ValueError: raise TgError(status, raw[:120].decode("utf-8", "replace"))
    if not isinstance(j, dict) or not j.get("ok"):
        raise TgError((j or {}).get("error_code", status) if isinstance(j, dict) else status, (j or {}).get("description") if isinstance(j, dict) else str(j)[:120])
    return j.get("result")

"""Безбраузерное чтение Winline напрямую по WebSocket (wss://wss.winline.ru/data_ng).

Только чтение открытой прематч-линии: без входа в аккаунт, без нажатий, без внешних зависимостей.
Встроена защита от смены бинарного протокола (ProtocolError):
  - проверка ключевых справочников (step 16: виды спорта и контрольные tip ID);
  - строгий контроль границ буфера и известных подшагов (step 3 и step 18/1118);
  - проверка адекватности коэффициентов и обязательных рынков.
"""
from __future__ import annotations

import base64
import datetime
import gzip
import os
import re
import socket
import ssl
import struct
import time

WS_HOST = "wss.winline.ru"
WS_PATH = "/data_ng?client=newsite&nb=true"
ORIGIN = "https://winline.ru"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

MSK = datetime.timezone(datetime.timedelta(hours=3))

# Контрольные типы рынков для проверки целостности протокола
EXPECTED_TIPS = {
    490: "1x2",
    491: "12",
    1049: "тотал",
    1073: "фора",
    114: "двойной шанс",
    58: "обе забьют",
}

EVENT_ID_RE = re.compile(r"/(\d+)/?$")


class ProtocolError(RuntimeError):
    """Бинарный протокол Winline изменился или вернул неожиданные данные."""


class _BinReader:
    __slots__ = ("data", "pos", "n")

    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0
        self.n = len(data)

    def left(self) -> int:
        return self.n - self.pos

    def _need(self, k: int) -> None:
        if self.pos + k > self.n:
            raise ProtocolError(f"Выход за границу пакета на позиции {self.pos}/{self.n} (нужно {k} байт)")

    def u8(self) -> int:
        self._need(1)
        v = self.data[self.pos]
        self.pos += 1
        return v

    def u16(self) -> int:
        self._need(2)
        v = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return v

    def u32(self) -> int:
        self._need(4)
        v = struct.unpack_from("<I", self.data, self.pos)[0]
        self.pos += 4
        return v

    def i32(self) -> int:
        self._need(4)
        v = struct.unpack_from("<i", self.data, self.pos)[0]
        self.pos += 4
        return v

    def skip(self, k: int) -> None:
        self._need(k)
        self.pos += k

    def utf(self) -> str:
        length = self.u16()
        self._need(length)
        raw = self.data[self.pos:self.pos + length]
        self.pos += length
        idx = raw.find(b"\x1b")
        if idx >= 0:
            raw = raw[:idx]
        return raw.decode("utf-8", errors="replace")


def _read_margin(r: _BinReader) -> float:
    r.u16()  # cash/smat margin
    gt = r.u16()  # site/cupis margin
    return gt / 10000.0


def _apply_coeff(V: list[float], p: float, tip_id: int, is_live: int = 0) -> None:
    if p != 1 and is_live != 1:
        for i in range(len(V)):
            if V[i] > 1:
                V[i] = round((1.0 + (V[i] - 1.0) * p) * 100.0) / 100.0
        if tip_id in (114, 115, 116, 117, 181) and len(V) >= 3 and V[0] and V[1] and V[2]:
            a, b, c = V[0], V[1], V[2]
            s = 1.0 / a + 1.0 / b + 1.0 / c
            V[0] = round(max(1.0, 1.0 / (s - 1.0 / c)) * 100.0) / 100.0
            V[1] = round(max(1.0, 1.0 / (s - 1.0 / b)) * 100.0) / 100.0
            V[2] = round(max(1.0, 1.0 / (s - 1.0 / a)) * 100.0) / 100.0
        for i in range(len(V)):
            if V[i] > 0:
                if V[i] >= 10:
                    V[i] = float(int(V[i]))
                if V[i] < 1.01:
                    V[i] = 1.0


def _fmt_odds(v: float) -> str:
    if v >= 10 and abs(v - round(v)) < 1e-9:
        return f"{int(round(v))}.00"
    return f"{v:.2f}"


def _fmt_num(x: float) -> str:
    return f"{x:g}"


def _parse_num(s: str) -> float | None:
    try:
        return float((s or "").strip().replace(",", "."))
    except ValueError:
        return None


def _fmt_when(ts: int, now_msk: datetime.datetime | None = None) -> tuple[str, str, str]:
    """Возвращает (day_str, time_str, when_str) в формате Winline: Сегодня/Завтра/dd.mm.yy и HH:MM.
    В бинарном протоколе Winline ts уже хранит московское время (UTC+3) как секунды от эпохи."""
    now = now_msk or datetime.datetime.now(MSK)
    dt = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)
    tm = dt.strftime("%H:%M")
    delta = (dt.date() - now.date()).days
    if delta == 0:
        day = "Сегодня"
    elif delta == 1:
        day = "Завтра"
    else:
        day = dt.strftime("%d.%m.%y")
    return day, tm, f"{day} {tm}"


def extract_event_id(url_or_id: str | int) -> int | None:
    if isinstance(url_or_id, int):
        return url_or_id
    s = str(url_or_id or "").strip()
    if s.isdigit():
        return int(s)
    m = EVENT_ID_RE.search(s)
    return int(m.group(1)) if m else None


def canonical_url(event_id: str | int) -> str:
    return f"https://winline.ru/stavki/event/{event_id}"


class WinlineWSClient:
    """Сессия WebSocket к wss.winline.ru/data_ng с кэшем справочников и прематч-линии."""

    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout
        self.sock: ssl.SSLSocket | None = None
        self._buf = b""
        self.sports: dict[int, str] = {}
        self.tiplines: dict[int, dict] = {}
        self.countries: dict[int, str] = {}
        self.champs: dict[int, dict] = {}
        self.events: dict[int, dict] = {}
        self.base_lines: dict[int, list[dict]] = {}
        self._loaded = False

    def __enter__(self) -> "WinlineWSClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None

    def connect(self) -> None:
        self.close()
        ctx = ssl.create_default_context()
        raw = socket.create_connection((WS_HOST, 443), timeout=self.timeout)
        self.sock = ctx.wrap_socket(raw, server_hostname=WS_HOST)
        self.sock.settimeout(self.timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {WS_PATH} HTTP/1.1\r\n"
            f"Host: {WS_HOST}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"Origin: {ORIGIN}\r\n"
            f"User-Agent: {UA}\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        hdr = b""
        while b"\r\n\r\n" not in hdr:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ProtocolError("Соединение закрыто при WebSocket handshake")
            hdr += chunk
        status = hdr.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
        if "101" not in status:
            raise ProtocolError(f"Winline отклонил WebSocket handshake: {status}")
        self._buf = hdr.split(b"\r\n\r\n", 1)[1]
        self._loaded = False

    def _send(self, data: bytes, opcode: int = 1) -> None:
        assert self.sock is not None
        mask = os.urandom(4)
        n = len(data)
        head = bytearray([0x80 | opcode])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += n.to_bytes(2, "big")
        else:
            head.append(0x80 | 127)
            head += n.to_bytes(8, "big")
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(head) + mask + masked)

    def _read_exact(self, n: int) -> bytes:
        assert self.sock is not None
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError("WebSocket соединение закрыто сервером")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _recv_frame(self) -> tuple[int, bytes]:
        while True:
            b1, b2 = self._read_exact(2)
            op = b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = int.from_bytes(self._read_exact(2), "big")
            elif n == 127:
                n = int.from_bytes(self._read_exact(8), "big")
            payload = self._read_exact(n)
            if op == 9:  # ping -> pong
                self._send(payload, opcode=10)
                continue
            if op == 8:  # close
                raise EOFError("WebSocket close frame")
            if op == 10:  # pong
                continue
            if payload[:2] == b"\x1f\x8b":
                payload = gzip.decompress(payload)
            if len(payload) < 2:
                continue
            step = struct.unpack_from("<H", payload, 0)[0]
            return step, payload[2:]

    def _parse_step16(self, body: bytes) -> None:
        r = _BinReader(body)
        n_sports = r.u32()
        sports = {}
        for _ in range(n_sports):
            sid = r.i32()
            _sort = r.i32()
            name = r.utf()
            for _ in range(9):
                r.utf()
            sports[sid] = name
        n_tiplines = r.u32()
        tiplines = {}
        for _ in range(n_tiplines):
            tid = r.u32()
            sp = r.utf()
            fav = r.u32()
            cnt = r.u32()
            src = r.u32()
            name = r.utf()
            R = [r.utf() for _ in range(30)]
            tiplines[tid] = {"id": tid, "sports": sp, "fav": fav, "countV": cnt, "src": src, "name": name, "R": R}

        # Валидация целостности справочника (защита от смены протокола)
        if len(sports) < 10 or "Футбол" not in sports.values() or "Баскетбол" not in sports.values():
            raise ProtocolError(f"step 16: некорректный список видов спорта (всего {len(sports)})")
        if len(tiplines) < 200:
            raise ProtocolError(f"step 16: слишком мало типов рынков ({len(tiplines)})")
        for tid, expected_sub in EXPECTED_TIPS.items():
            tl = tiplines.get(tid)
            if not tl or expected_sub not in tl["name"].lower():
                got = tl["name"] if tl else None
                raise ProtocolError(f"step 16: контрольный tip {tid} изменился (ожидали '{expected_sub}', получили {got!r})")

        self.sports = sports
        self.tiplines = tiplines

    def _parse_step3(self, body: bytes) -> None:
        if len(body) < 16:
            raise ProtocolError(f"step 3: слишком короткий пакет ({len(body)} байт)")
        r = _BinReader(body)
        r.pos = 16
        cur_champ = -1
        cur_event = -1
        now_ts = int(time.time())

        while r.left() > 0:
            st = r.u8()
            if st == 1:  # country
                cid = r.u32()
                r.u32()
                name = r.utf()
                r.u32(); r.u8(); r.u16(); r.u16(); r.u8()
                self.countries[cid] = name
            elif st == 2:  # championship
                cid = r.u32()
                sid = r.u32()
                coid = r.u32()
                name = r.utf()
                r.i32(); r.u32(); r.u32(); r.u8(); r.u32(); r.u32()
                self.champs[cid] = {"id": cid, "sport": sid, "country": coid, "name": name}
                cur_champ = cid
            elif st == 3:  # event
                eid = r.u32()
                r.u32(); r.u32()
                r.u8(); r.u8(); r.u8(); r.u8(); r.u8(); r.u8()
                wlen = r.u16()
                r.skip(wlen)
                ts = r.u32()
                cal = r.u8()
                r.u8()
                home = r.utf()
                away = r.utf()
                if not (now_ts - 86400 * 7 <= ts <= now_ts + 86400 * 400):
                    raise ProtocolError(f"step 3: подозрительная дата события {eid}: ts={ts}")
                cur_event = eid
                self.events[eid] = {
                    "id": eid,
                    "champ": cur_champ,
                    "ts": ts,
                    "home": home,
                    "away": away,
                    "count_add": cal,
                }
            elif st == 4:  # line
                lid = r.u32()
                tip = r.u16()
                margin = _read_margin(r)
                tl = self.tiplines.get(tip)
                if not tl:
                    raise ProtocolError(f"step 3.4: неизвестный tip={tip} (позиция {r.pos}/{r.n})")
                src = tl["src"]
                fav = 0
                koef = ""
                if src in (3, 6):
                    fav = r.u8()
                    koef = _fmt_num(r.u16() / 100.0)
                elif src in (4, 7):
                    koef = _fmt_num(r.u16() / 100.0)
                elif src in (51, 151):
                    koef = "1"
                elif src == 61:
                    fav = r.u8()
                    koef = f"1/{_fmt_num(r.u16() / 100.0)}"
                elif src == 71:
                    koef = f"1/{_fmt_num(r.u16() / 100.0)}"
                V = [r.u16() / 100.0, r.u16() / 100.0]
                if src in (2, 5, 51):
                    V.append(r.u16() / 100.0)
                elif src == 9:
                    V.append(r.u16() / 100.0)
                    V.append(r.u16() / 100.0)
                _apply_coeff(V, margin, tip, 0)
                self.base_lines.setdefault(cur_event, []).append(
                    {"id": lid, "tip": tip, "fav": fav, "koef": koef, "V": V, "R": tl["R"][:len(V)]}
                )
            elif st == 31:  # updateEventTime
                eid = r.u32()
                ts = r.u32()
                if eid in self.events:
                    self.events[eid]["ts"] = ts
            elif st == 32:  # removeEvent
                eid = r.u32()
                self.events.pop(eid, None)
            elif st == 33:  # updateEventAdd
                r.u32(); r.u8(); r.u8()
            elif st == 34:  # updateEvent
                eid = r.u32()
                r.u32(); r.u32()
                r.u8(); r.u8(); r.u8(); r.u8(); r.u8(); r.u8()
                wlen = r.u16()
                r.skip(wlen)
                cid = r.u32()
                ts = r.u32()
                cal = r.u8(); r.u8()
                home = r.utf(); away = r.utf()
                self.events[eid] = {"id": eid, "champ": cid, "ts": ts, "home": home, "away": away, "count_add": cal}
            elif st == 42:  # removeLine
                r.u32()
            elif st == 43:  # updateLine
                r.u32(); r.u32()
                tip = r.u16()
                _read_margin(r)
                tl = self.tiplines.get(tip)
                if not tl:
                    raise ProtocolError(f"step 3.43: неизвестный tip={tip}")
                src = tl["src"]
                if src in (3, 6, 61):
                    r.u8(); r.u16()
                elif src in (4, 7, 71):
                    r.u16()
                r.u16(); r.u16()
                if src in (2, 5, 51):
                    r.u16()
                elif src == 9:
                    r.u16(); r.u16()
            else:
                raise ProtocolError(f"step 3: неизвестный подшаг 3.{st} на позиции {r.pos}/{r.n}")

    def ensure_loaded(self) -> None:
        if self._loaded:
            return
        if self.sock is None:
            self.connect()
        self._send(b"lang", 1)
        self._send(b"\x00", 2)
        self._send(b"data", 1)
        self._send(b"WINLINE", 1)
        self._send(b"getdate", 1)

        got16 = False
        got3 = False
        pending_step3: list[bytes] = []
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline and not (got16 and got3):
            step, body = self._recv_frame()
            if step == 16:
                self._parse_step16(body)
                got16 = True
                for s3_body in pending_step3:
                    self._parse_step3(s3_body)
                pending_step3.clear()
                if len(self.events) >= 10:
                    got3 = True
            elif step == 3:
                if not got16:
                    pending_step3.append(body)
                else:
                    self._parse_step3(body)
                    if len(self.events) >= 10:
                        got3 = True
        if not (got16 and got3):
            raise ProtocolError(
                f"Не дождались инициализации линии (step16={got16}, step3={got3}, events={len(self.events)})"
            )
        self._loaded = True

    def _sport_ids(self, name: str) -> set[int]:
        return {sid for sid, nm in self.sports.items() if nm == name}

    def list_all(self, sport_name: str = "Футбол", champ_filter: str | None = None) -> list[dict]:
        """Возвращает карточки матчей в точном формате winline.list_all: [{id, tour, home, away, when}]."""
        self.ensure_loaded()
        sids = self._sport_ids(sport_name)
        now = datetime.datetime.now(MSK)
        out = []
        for ev in self.events.values():
            ch = self.champs.get(ev["champ"])
            if not ch or ch["sport"] not in sids:
                continue
            if champ_filter is not None and ch["name"].strip().upper() != champ_filter.upper():
                continue
            country = self.countries.get(ch.get("country"), "").strip()
            tour = ch["name"].strip()
            if country and not tour.startswith((country + ": ", country + " | ")):
                tour = f"{country}: {tour}"
            _, _, when = _fmt_when(ev["ts"], now)
            out.append({
                "id": str(ev["id"]),
                "tour": tour,
                "home": ev["home"],
                "away": ev["away"],
                "when": when,
            })
        return out

    def list_nba(self) -> list[dict]:
        """Матчи основной лиги NBA (без G-Лиги)."""
        return self.list_all(sport_name="Баскетбол", champ_filter="NBA")

    def _fetch_fill(self, event_id: int) -> list[dict]:
        self.ensure_loaded()
        payload = base64.b64encode(struct.pack("<IB", event_id, 0))
        self._send(b"event.plus", 1)
        self._send(payload, 1)

        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            step, body = self._recv_frame()
            if step not in (18, 1118):
                continue
            r = _BinReader(body)
            eid = r.u32()
            if eid != event_id:
                continue
            if step == 1118:
                r.u32(); r.u32()  # team1_id, team2_id
            lines = []
            while r.left() > 0:
                lid = r.u32()
                tip = r.u16()
                margin = _read_margin(r)
                fav = r.u8()
                koef = r.utf()
                kol = r.u32()
                if kol > 200:
                    raise ProtocolError(f"step {step}: аномальное kol={kol} у tip={tip}")
                V = [r.u32() / 10000.0 for _ in range(kol)]
                _apply_coeff(V, margin, tip, 0)
                for v in V:
                    if v < 0 or v > 5000:
                        raise ProtocolError(f"step {step}: некорректный кэф {v} у tip={tip}")
                tl = self.tiplines.get(tip, {})
                lines.append({
                    "id": lid,
                    "tip": tip,
                    "fav": fav,
                    "koef": koef,
                    "V": V,
                    "R": tl.get("R", [])[:kol],
                })
            return lines
        raise TimeoutError(f"Не получен ответ event.plus для события {event_id}")

    def read_match(self, url_or_id: str | int) -> dict:
        """Читает полную роспись матча и собирает словарь, совместимый с winline.read_match."""
        url = str(url_or_id)
        eid = extract_event_id(url_or_id)
        if eid is None:
            return {"url": url, "ok": False, "live": False, "home": None, "away": None, "time": None, "day": None, "raw": "", "error": "не найден id матча в URL"}
        try:
            self.ensure_loaded()
            ev = self.events.get(eid)
            if not ev:
                return {"url": url, "ok": False, "live": False, "home": None, "away": None, "time": None, "day": None, "raw": "", "error": "матч не найден в прематч-линии (возможно, уже начался)"}
            fill = self._fetch_fill(eid)
            # Объединяем базовые линии (step 3) и полную роспись (event.plus), без дублей по line_id
            by_id = {ln["id"]: ln for ln in self.base_lines.get(eid, [])}
            for ln in fill:
                by_id[ln["id"]] = ln
            all_lines = list(by_id.values())

            ch = self.champs.get(ev["champ"], {})
            sport_name = self.sports.get(ch.get("sport"), "")
            is_basketball = (sport_name == "Баскетбол")
            raw = _render_nba_raw(all_lines, ev["home"], ev["away"]) if is_basketball else _render_football_raw(all_lines, ev["home"], ev["away"])
            day, tm, _ = _fmt_when(ev["ts"])
            ok = len(raw) > 50
            res = {
                "url": url,
                "ok": ok,
                "live": False,
                "home": ev["home"],
                "away": ev["away"],
                "time": tm,
                "day": day,
                "raw": raw,
            }
            if not ok:
                res["error"] = "на странице нет рынков"
            return res
        except ProtocolError:
            raise
        except Exception as e:
            return {"url": url, "ok": False, "live": False, "home": None, "away": None, "time": None, "day": None, "raw": "", "error": f"{type(e).__name__}: {e}"[:200]}


# ---------- Рендер бинарных линий в текстовый формат raw (1-в-1 для wl_parse.py и nba.py) ----------

def _valid_pair(V: list[float], idx: int) -> float | None:
    if idx < len(V) and V[idx] > 1.0:
        return V[idx]
    return None


def _render_nba_raw(lines: list[dict], home: str, away: str) -> str:
    out: list[str] = []
    # 1. Исход 12 (с ОТ) — tip 491
    ml = [ln for ln in lines if ln["tip"] == 491]
    if ml:
        V = ml[0]["V"]
        out += ["Исход 12", "с ОТ"]
        if _valid_pair(V, 0): out += ["П1", _fmt_odds(V[0])]
        if _valid_pair(V, 1): out += ["П2", _fmt_odds(V[1])]

    # 2. Тотал (с ОТ) — tip 1049
    tots = [ln for ln in lines if ln["tip"] == 1049 and _parse_num(ln["koef"]) is not None]
    if tots:
        tots.sort(key=lambda x: _parse_num(x["koef"]) or 0.0)
        out.append("Тотал (с ОТ)")
        for ln in tots:
            L = _fmt_num(_parse_num(ln["koef"]))
            V = ln["V"]
            if _valid_pair(V, 0): out += [f"б {L}", _fmt_odds(V[0])]
            if _valid_pair(V, 1): out += [f"м {L}", _fmt_odds(V[1])]

    # 3. Фора (с ОТ) — tip 1073
    hcps = [ln for ln in lines if ln["tip"] == 1073 and _parse_num(ln["koef"]) is not None]
    if hcps:
        h_rows, a_rows = [], []
        for ln in hcps:
            val = abs(_parse_num(ln["koef"]))
            fav = ln["fav"]
            if fav == 1:
                hv1, hv2 = -val, val
            elif fav == 2:
                hv1, hv2 = val, -val
            else:
                hv1, hv2 = 0.0, 0.0
            V = ln["V"]
            if _valid_pair(V, 0): h_rows.append((hv1, V[0]))
            if _valid_pair(V, 1): a_rows.append((hv2, V[1]))
        if h_rows or a_rows:
            out.append("Фора (с ОТ)")
            if h_rows:
                out.append(home)
                for hv, od in sorted(h_rows):
                    s = f"+{_fmt_num(hv)}" if hv > 0 else _fmt_num(hv)
                    out.extend([s, _fmt_odds(od)])
            if a_rows:
                out.append(away)
                for hv, od in sorted(a_rows):
                    s = f"+{_fmt_num(hv)}" if hv > 0 else _fmt_num(hv)
                    out.extend([s, _fmt_odds(od)])

    return "\n".join(out)


def _render_football_raw(lines: list[dict], home: str, away: str) -> str:
    by_tip: dict[int, list[dict]] = {}
    for ln in lines:
        by_tip.setdefault(ln["tip"], []).append(ln)

    out: list[str] = []

    def emit_simple_periods(header: str, tip_map: list[tuple[str, int]], label_map: dict[str, str] | None = None):
        block = []
        for per_name, tid in tip_map:
            tlines = by_tip.get(tid)
            if not tlines:
                continue
            ln = tlines[0]
            items = []
            for r_lab, v in zip(ln["R"], ln["V"]):
                if v <= 1.0 or not r_lab:
                    continue
                lab = r_lab.strip()
                if label_map:
                    lab = label_map.get(lab, lab)
                items += [lab, _fmt_odds(v)]
            if items:
                block.append(per_name)
                block += items
        if block:
            out.append(header)
            out.extend(block)

    # 1. Исход 1X2 (осн.время / 1 тайм / 2 тайм)
    emit_simple_periods("Исход 1X2", [("осн.время", 490), ("1 тайм", 2), ("2 тайм", 956)], {"1": "П1", "2": "П2"})

    # 2. Двойной шанс
    emit_simple_periods("Двойной шанс", [("осн.время", 114), ("1 тайм", 115), ("2 тайм", 966)])

    # 3. Обе забьют
    emit_simple_periods("Обе забьют", [("осн.время", 58), ("1 тайм", 1104), ("2 тайм", 957)])

    # 4. Чет/Нечет (общий + по командам)
    emit_simple_periods("Чет/Нечет", [("осн.время", 38), ("1 тайм", 39), ("2 тайм", 959)])
    emit_simple_periods(f"Чет/Нечет {home}", [("осн.время", 173)])
    emit_simple_periods(f"Чет/Нечет {away}", [("осн.время", 174)])

    # 5. Тоталы (матч, 1т, 2т, инд. тоталы)
    def emit_total(header: str, tid: int):
        tlines = [ln for ln in by_tip.get(tid, []) if _parse_num(ln["koef"]) is not None]
        if not tlines:
            return
        tlines.sort(key=lambda x: _parse_num(x["koef"]) or 0.0)
        block = []
        for ln in tlines:
            L = _fmt_num(_parse_num(ln["koef"]))
            V = ln["V"]
            if _valid_pair(V, 0): block += [f"б {L}", _fmt_odds(V[0])]
            if _valid_pair(V, 1): block += [f"м {L}", _fmt_odds(V[1])]
        if block:
            out.append(header)
            out.extend(block)

    emit_total("Тотал (осн.время)", 1049)
    emit_total("1 тайм тотал", 985)
    emit_total("2 тайм тотал", 960)
    emit_total(f"Тотал (осн.время) {home}", 1050)
    emit_total(f"Тотал (осн.время) {away}", 1051)
    emit_total(f"1 тайм тотал {home}", 986)
    emit_total(f"1 тайм тотал {away}", 987)
    emit_total(f"2 тайм тотал {home}", 961)
    emit_total(f"2 тайм тотал {away}", 962)

    # 6. Форы (матч, 1т, 2т) — wl_parse требует десятичную точку (напр. 0.0, -1.0, +1.5)
    def emit_handicap(header: str, tid: int):
        tlines = [ln for ln in by_tip.get(tid, []) if _parse_num(ln["koef"]) is not None]
        if not tlines:
            return
        h_rows, a_rows = [], []
        for ln in tlines:
            val = abs(_parse_num(ln["koef"]))
            fav = ln["fav"]
            if fav == 1:
                hv1, hv2 = -val, val
            elif fav == 2:
                hv1, hv2 = val, -val
            else:
                hv1, hv2 = 0.0, 0.0
            V = ln["V"]
            if _valid_pair(V, 0): h_rows.append((hv1, V[0]))
            if _valid_pair(V, 1): a_rows.append((hv2, V[1]))
        if h_rows or a_rows:
            out.append(header)
            if h_rows:
                out.append(home)
                for hv, od in sorted(h_rows):
                    s = f"{hv:+.1f}" if hv != 0 else "0.0"
                    out.extend([s, _fmt_odds(od)])
            if a_rows:
                out.append(away)
                for hv, od in sorted(a_rows):
                    s = f"{hv:+.1f}" if hv != 0 else "0.0"
                    out.extend([s, _fmt_odds(od)])

    emit_handicap("Фора (осн.время)", 1073)
    emit_handicap("1 тайм фора", 988)
    emit_handicap("2 тайм фора", 958)

    # 7. Какая команда забьет (осн.время) — tip 166
    if 166 in by_tip:
        ln = by_tip[166][0]
        block = []
        for r_lab, v in zip(ln["R"], ln["V"]):
            if v <= 1.0 or not r_lab:
                continue
            rl = r_lab.strip()
            if "Нет гола" in rl or "Никто" in rl: lab = "Никто"
            elif "@1" in rl: lab = "1"
            elif "@2" in rl: lab = "2"
            elif "Обе" in rl: lab = "Обе"
            else: continue
            block += [lab, _fmt_odds(v)]
        if block:
            out.append("Какая команда забьет (осн.время)")
            out += block

    # 8. Точное кол-во голов (осн.время) — tip 163
    if 163 in by_tip:
        ln = by_tip[163][0]
        block = []
        for r_lab, v in zip(ln["R"], ln["V"]):
            if v <= 1.0 or not r_lab:
                continue
            m = re.match(r"^(\d+)", r_lab.strip())
            if not m:
                continue
            lab = m.group(1) + ("+" if "более" in r_lab else "")
            block += [lab, _fmt_odds(v)]
        if block:
            out.append("Точное кол-во голов (осн.время)")
            out += block

    # 9. Кол-во голов (осн.время) — tip 79
    if 79 in by_tip:
        ln = by_tip[79][0]
        block = []
        for r_lab, v in zip(ln["R"], ln["V"]):
            if v <= 1.0 or not r_lab:
                continue
            rl = r_lab.strip()
            m_rng = re.match(r"^(\d+-\d+)", rl)
            m_pl = re.match(r"^(\d+).*более", rl)
            if m_rng:
                block += [m_rng.group(1), _fmt_odds(v)]
            elif m_pl:
                block += [f"{m_pl.group(1)}+", _fmt_odds(v)]
        if block:
            out.append("Кол-во голов (осн.время)")
            out += block

    # 10. Самый результативный тайм — tip 215
    if 215 in by_tip:
        ln = by_tip[215][0]
        block = []
        for r_lab, v in zip(ln["R"], ln["V"]):
            if v <= 1.0 or not r_lab:
                continue
            rl = r_lab.strip()
            if rl.startswith("1"): lab = "1"
            elif rl.startswith("2"): lab = "2"
            elif "Равн" in rl: lab = "Равны"
            else: continue
            block += [lab, _fmt_odds(v)]
        if block:
            out.append("Самый результативный тайм")
            out += block

    # 11. В каком тайме забьет больше — tip 218 (home), 219 (away)
    if 218 in by_tip or 219 in by_tip:
        block = []
        for tid, team_nm in ((218, home), (219, away)):
            if tid not in by_tip:
                continue
            ln = by_tip[tid][0]
            sub = []
            for r_lab, v in zip(ln["R"], ln["V"]):
                if v <= 1.0 or not r_lab:
                    continue
                rl = r_lab.strip()
                if "1" in rl: lab = "1"
                elif "2" in rl: lab = "2"
                elif "Равн" in rl: lab = "Равны"
                else: continue
                sub += [lab, _fmt_odds(v)]
            if sub:
                block.append(team_nm)
                block += sub
        if block:
            out.append("В каком тайме забьет больше")
            out += block

    # 12. Исход и тотал — tip 1036 (ft), 992 (1h), 1012 (2h)
    def emit_rt(header: str, tid: int):
        tlines = [ln for ln in by_tip.get(tid, []) if _parse_num(ln["koef"]) is not None]
        if not tlines:
            return
        groups = {home: [], "Ничья": [], away: []}
        for ln in tlines:
            L = _fmt_num(_parse_num(ln["koef"]))
            for r_lab, v in zip(ln["R"], ln["V"]):
                if v <= 1.0 or not r_lab:
                    continue
                m = re.match(r"^(П1|Н|X|П2)/(Больше|Меньше)$", r_lab.strip())
                if not m:
                    continue
                who = home if m.group(1) == "П1" else (away if m.group(1) == "П2" else "Ничья")
                ou = "б" if m.group(2) == "Больше" else "м"
                groups[who] += [f"{ou} {L}", _fmt_odds(v)]
        block = []
        for who in (home, "Ничья", away):
            if groups[who]:
                block.append(who)
                block += groups[who]
        if block:
            out.append(header)
            out.extend(block)

    emit_rt("Исход и тотал (осн.время)", 1036)
    emit_rt("1 тайм исход и тотал", 992)
    emit_rt("2 тайм исход и тотал", 1012)

    # 13. Исход и обе забьют — tip 64 (ft), 65 (1h), 67 (2h)
    def emit_rb(header: str, tid: int):
        if tid not in by_tip:
            return
        ln = by_tip[tid][0]
        block = []
        for r_lab, v in zip(ln["R"], ln["V"]):
            if v <= 1.0 or not r_lab:
                continue
            lab = r_lab.strip().replace("Н/", "X/")
            block += [lab, _fmt_odds(v)]
        if block:
            out.append(header)
            out.extend(block)

    emit_rb("Исход и обе забьют (осн.время)", 64)
    emit_rb("1 тайм исход и обе забьют", 65)
    emit_rb("2 тайм исход и обе забьют", 67)

    # 14. Двойной шанс и тотал (осн.время) — tip 1026
    if 1026 in by_tip:
        groups = {"1X": [], "12": [], "X2": []}
        for ln in by_tip[1026]:
            if _parse_num(ln["koef"]) is None:
                continue
            L = _fmt_num(_parse_num(ln["koef"]))
            for r_lab, v in zip(ln["R"], ln["V"]):
                if v <= 1.0 or not r_lab:
                    continue
                m = re.match(r"^(1X|12|X2)/(Больше|Меньше)$", r_lab.strip())
                if not m:
                    continue
                ou = "б" if m.group(2) == "Больше" else "м"
                groups[m.group(1)] += [f"{ou} {L}", _fmt_odds(v)]
        block = []
        for dc in ("1X", "12", "X2"):
            if groups[dc]:
                block.append(dc)
                block += groups[dc]
        if block:
            out.append("Двойной шанс и тотал (осн.время)")
            out += block

    # 15. Обе забьют и тотал (осн.время) — tip 1040
    if 1040 in by_tip:
        block = []
        for ln in by_tip[1040]:
            if _parse_num(ln["koef"]) is None:
                continue
            L = _fmt_num(_parse_num(ln["koef"]))
            ov, un = [], []
            for r_lab, v in zip(ln["R"], ln["V"]):
                if v <= 1.0 or not r_lab:
                    continue
                m = re.match(r"^(Да|Нет)/(Больше|Меньше)$", r_lab.strip())
                if not m:
                    continue
                (ov if m.group(2) == "Больше" else un).extend([m.group(1), _fmt_odds(v)])
            if ov:
                block.append(f"Больше {L}")
                block += ov
            if un:
                block.append(f"Меньше {L}")
                block += un
        if block:
            out.append("Обе забьют и тотал (осн.время)")
            out += block

    # 16. 1 тайм/Матч (осн.время) — tip 392
    if 392 in by_tip:
        ln = by_tip[392][0]
        block = []
        for r_lab, v in zip(ln["R"], ln["V"]):
            if v <= 1.0 or not r_lab:
                continue
            lab = r_lab.strip().replace(" ", "")
            block += [lab, _fmt_odds(v)]
        if block:
            out.append("1 тайм/Матч (осн.время)")
            out += block

    # 17. 1 тайм/2 тайм обе забьют — tip 679
    if 679 in by_tip:
        ln = by_tip[679][0]
        block = []
        for r_lab, v in zip(ln["R"], ln["V"]):
            if v <= 1.0 or not r_lab:
                continue
            lab = r_lab.strip().replace(" / ", "/")
            block += [lab, _fmt_odds(v)]
        if block:
            out.append("1 тайм/2 тайм обе забьют")
            out += block

    # 18. Европейский гандикап — tip 1080 (ft), 967 (1h), 1011 (2h)
    def emit_eh(header: str, tid: int):
        tlines = [ln for ln in by_tip.get(tid, []) if re.match(r"^\d+:\d+$", (ln["koef"] or "").strip())]
        if not tlines:
            return
        block = []
        for ln in tlines:
            sub = []
            for r_lab, v in zip(ln["R"], ln["V"]):
                if v <= 1.0 or not r_lab:
                    continue
                lab = {"1": "П1", "X": "X", "2": "П2"}.get(r_lab.strip())
                if lab:
                    sub += [lab, _fmt_odds(v)]
            if sub:
                block.append(f"Гандикап {ln['koef'].strip()}")
                block += sub
        if block:
            out.append(header)
            out.extend(block)

    emit_eh("Европейский гандикап (осн.время)", 1080)
    emit_eh("1 тайм европейский гандикап", 967)
    emit_eh("2 тайм европейский гандикап", 1011)

    # 19. Победа с разницей (осн.время) — tip 463
    if 463 in by_tip:
        ln = by_tip[463][0]
        groups = {home: [], "Ничья": [], away: []}
        for r_lab, v in zip(ln["R"], ln["V"]):
            if v <= 1.0 or not r_lab:
                continue
            rl = r_lab.strip()
            if rl == "Ничья":
                groups["Ничья"] += ["0", _fmt_odds(v)]
                continue
            m = re.match(r"^(П1|П2)\s+в\s+(\d+)(.*)$", rl)
            if not m:
                continue
            who = home if m.group(1) == "П1" else away
            lab = m.group(2) + ("+" if "более" in m.group(3) else "")
            groups[who] += [lab, _fmt_odds(v)]
        block = []
        for who in (home, "Ничья", away):
            if groups[who]:
                block.append(who)
                block += groups[who]
        if block:
            out.append("Победа с разницей (осн.время)")
            out += block

    # 20. Точный счет — tip 183 (осн.время), tip 1002 (koef='1' / '2')
    def emit_cs(header: str, tlines: list[dict]):
        if not tlines:
            return
        ln = tlines[0]
        block = []
        for r_lab, v in zip(ln["R"], ln["V"]):
            if v <= 1.0 or not r_lab:
                continue
            rl = r_lab.strip()
            if re.match(r"^\d+:\d+$", rl):
                block += [rl, _fmt_odds(v)]
            elif "Друг" in rl:
                block += ["Другой", _fmt_odds(v)]
        if block:
            out.append(header)
            out.extend(block)

    emit_cs("Точный счет (осн.время)", by_tip.get(183, []))
    cs_halves = by_tip.get(1002, [])
    emit_cs("1 тайм точный счет", [ln for ln in cs_halves if (ln["koef"] or "").strip() == "1"])
    emit_cs("2 тайм точный счет", [ln for ln in cs_halves if (ln["koef"] or "").strip() == "2"])

    return "\n".join(out)


def check_protocol() -> dict:
    """Самодиагностика протокола: проверяет справочники, линию и разбор 1 футбольного матча."""
    from ..core import wl_parse
    t0 = time.monotonic()
    with WinlineWSClient() as cl:
        cards = cl.list_all()
        nba = cl.list_nba()
        if not cards:
            raise ProtocolError("Самопроверка: список футбольных матчей пуст")
        # Берем матч с максимальным числом доп. рынков
        best = max(cards[:80], key=lambda c: cl.events[int(c["id"])]["count_add"])
        wl = cl.read_match(canonical_url(best["id"]))
        if not wl["ok"]:
            raise ProtocolError(f"Самопроверка: матч {best['id']} не прочитался ({wl.get('error')})")
        ms = wl_parse.parse(wl["raw"], wl["home"], wl["away"])
        keys = {m["key"] for m in ms}
        missing = [k for k in ("x12:ft:П1", "x12:ft:X", "x12:ft:П2") if k not in keys]
        if missing:
            raise ProtocolError(f"Самопроверка: не найдены базовые рынки {missing} в матче {best['id']}")
        return {
            "ok": True,
            "football_events": len(cards),
            "nba_events": len(nba),
            "sample_match": f"{wl['home']} - {wl['away']} ({best['id']})",
            "parsed_markets": len(ms),
            "elapsed_sec": round(time.monotonic() - t0, 2),
        }


if __name__ == "__main__":
    import json, sys
    if "--check" in sys.argv:
        print(json.dumps(check_protocol(), ensure_ascii=False, indent=2))
    else:
        with WinlineWSClient() as cl:
            f = cl.list_all()
            n = cl.list_nba()
            print(f"Football: {len(f)}, NBA: {len(n)}")

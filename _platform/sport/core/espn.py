"""ESPN: цены DraftKings и Bet 365 (ориентир), матчи дня, счета по таймам. Сетевые ошибки не бросаются наружу."""
import json, urllib.request, datetime
from fractions import Fraction

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
BASE_NBA = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"

def _get(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r: return json.load(r)
    except Exception:
        return None

def _logo(team):
    """Адрес эмблемы команды; только с сервера картинок ESPN."""
    u = (team or {}).get("logo") or ""
    return u if u.startswith("https://a.espncdn.com/") else None

def _summary(espn_id):
    lg, eid = espn_id.split(":")
    if lg == "nba": return _get(f"{BASE_NBA}/summary?event={eid}")
    return _get(f"{BASE}/{lg}/summary?event={eid}")

def am(s):
    try: v = float(str(s).replace("+", ""))
    except Exception: return None
    if v == 0: return None
    return round(1 + v / 100, 3) if v > 0 else round(1 + 100 / abs(v), 3)

def frac(s):
    try: return round(1 + float(Fraction(str(s))), 3)
    except Exception: return None

def _ref_one_nba(arg, j):
    c = j["header"]["competitions"][0]
    names = {x["homeAway"]: x["team"]["displayName"] for x in c["competitors"]}
    r = {"id": arg, "sport": "nba", "home": names.get("home"), "away": names.get("away"),
         "status": c["status"]["type"]["description"], "dk": None, "alt": None, "b365": None, "provider": None, "fallback": False}
    for o in (j.get("pickcenter") or j.get("odds") or []):
        p = ((o.get("provider") or {}).get("name") or "").strip()
        ht, at = o.get("homeTeamOdds") or {}, o.get("awayTeamOdds") or {}
        d = {"ml": [am(ht.get("moneyLine")), am(at.get("moneyLine"))]}
        if o.get("spread") is not None:
            d["spread"] = {"line": float(o["spread"]), "home": am(ht.get("spreadOdds")), "away": am(at.get("spreadOdds"))}
        if o.get("overUnder") is not None:
            d["total"] = {"line": float(o["overUnder"]), "over": am(o.get("overOdds")), "under": am(o.get("underOdds"))}
        if not (any(d["ml"]) or d.get("spread") or d.get("total")):
            continue
        d["provider"] = p or "unknown"
        if p == "DraftKings":
            r["dk"] = d
            r["provider"] = "DraftKings"
            r["fallback"] = False
            break
        if r["alt"] is None:
            r["alt"] = d
            r["provider"] = p or "unknown"
            r["fallback"] = True
    return r

def _ref_one(arg, j):
    if str(arg).startswith("nba:"): return _ref_one_nba(arg, j)
    c = j["header"]["competitions"][0]
    names = {x["homeAway"]: x["team"]["displayName"] for x in c["competitors"]}
    r = {"id": arg, "home": names.get("home"), "away": names.get("away"), "status": c["status"]["type"]["description"], "dk": None, "b365": None}
    for o in j.get("odds", []) or []:
        p = (o.get("provider") or {}).get("name")
        if p == "DraftKings":
            ml = o.get("moneyline") or {}
            d = {"x12": [am((o.get("homeTeamOdds") or {}).get("moneyLine")), am((o.get("drawOdds") or {}).get("moneyLine")),
                         am((o.get("awayTeamOdds") or {}).get("moneyLine"))]}
            try: d["x12_open"] = [am(ml[k]["open"]["odds"]) for k in ("home", "draw", "away")]
            except Exception: pass
            if o.get("overUnder") is not None:
                d["total"] = {"line": o["overUnder"], "over": am(o.get("overOdds")), "under": am(o.get("underOdds"))}
            r["dk"] = d
        elif p == "Bet 365":
            to = (o.get("bettingOdds") or {}).get("teamOdds") or {}
            g = lambda k: (to.get(k) or {}).get("value")
            d = {"x12": [frac(g("preMatchFullTimeResultHome")), frac(g("preMatchFullTimeResultDraw")), frac(g("preMatchFullTimeResultAway"))]}
            if g("preMatchOverUnderHandicap"):
                d["total"] = {"line": float(g("preMatchOverUnderHandicap")), "over": frac(g("preMatchGoalLineOver")), "under": frac(g("preMatchGoalLineUnder"))}
            r["b365"] = d
    return r

def ref(ids):
    """{id: запись}; при сбое запись вида {"id":..., "error":...}."""
    out = {}
    for arg in ids:
        j = _summary(arg)
        if not j: out[arg] = {"id": arg, "error": "нет связи с ESPN"}; continue
        try: out[arg] = _ref_one(arg, j)
        except Exception as e: out[arg] = {"id": arg, "error": f"разбор ESPN: {e}"}
    return out

def scan(date, hmin=12, hmax=23):
    """Матчи дня ГГГГММДД (МСК) до начала: сначала с ценами, внутри по времени."""
    day = datetime.datetime.strptime(date, "%Y%m%d")
    out, seen = [], set()
    for dd in ((day - datetime.timedelta(days=1)).strftime("%Y%m%d"), date):
        j = _get(f"{BASE}/all/scoreboard?dates={dd}&limit=900")
        if j is None: raise RuntimeError("нет связи с ESPN")
        for e in j.get("events", []):
            try:
                if e["id"] in seen: continue
                t = datetime.datetime.fromisoformat(e["date"].replace("Z", "+00:00")) + datetime.timedelta(hours=3)
                if t.strftime("%Y%m%d") != date or not (hmin <= t.hour <= hmax): continue
                c = e["competitions"][0]
                if c["status"]["type"]["state"] != "pre": continue
                seen.add(e["id"])
                teams = {x["homeAway"]: x["team"]["displayName"] for x in c["competitors"]}
                logos = {x["homeAway"]: _logo(x["team"]) for x in c["competitors"]}
                prov = [((o or {}).get("provider") or {}).get("name") for o in (c.get("odds") or []) if o]
                out.append({"espn": f"all:{e['id']}", "tournament": (e.get("season") or {}).get("slug"), "time": t.strftime("%H:%M"),
                            "home": teams.get("home"), "away": teams.get("away"), "odds": [p for p in prov if p],
                            "logos": [logos.get("home"), logos.get("away")]})
            except Exception:
                continue
    out.sort(key=lambda m: (not m["odds"], m["time"]))
    return out

def scan_nba(date, hmin=0, hmax=23):
    """Матчи НБА дня ГГГГММДД (МСК) до начала: сначала с ценами, внутри по времени."""
    day = datetime.datetime.strptime(date, "%Y%m%d")
    out, seen = [], set()
    for dd in ((day - datetime.timedelta(days=1)).strftime("%Y%m%d"), date):
        j = _get(f"{BASE_NBA}/scoreboard?dates={dd}")
        if j is None: raise RuntimeError("нет связи с ESPN")
        for e in j.get("events", []):
            try:
                if e["id"] in seen: continue
                t = datetime.datetime.fromisoformat(e["date"].replace("Z", "+00:00")) + datetime.timedelta(hours=3)
                if t.strftime("%Y%m%d") != date or not (hmin <= t.hour <= hmax): continue
                c = e["competitions"][0]
                if c["status"]["type"]["state"] != "pre": continue
                seen.add(e["id"])
                teams = {x["homeAway"]: x["team"]["displayName"] for x in c["competitors"]}
                logos = {x["homeAway"]: _logo(x["team"]) for x in c["competitors"]}
                prov = [((o or {}).get("provider") or {}).get("name") for o in (c.get("odds") or []) if o]
                out.append({"espn": f"nba:{e['id']}", "tournament": "nba", "sport": "nba", "time": t.strftime("%H:%M"),
                            "home": teams.get("home"), "away": teams.get("away"), "odds": [p for p in prov if p],
                            "logos": [logos.get("home"), logos.get("away")]})
            except Exception:
                continue
    out.sort(key=lambda m: (not m["odds"], m["time"]))
    return out

def score(espn_id):
    """((h1, a1, h2, a2), статус) или (None, статус), если матч не завершен или данных нет."""
    j = _summary(espn_id)
    if not j: return None, "нет связи с ESPN"
    try:
        c = j["header"]["competitions"][0]; stt = c["status"]["type"]
        side = {x["homeAway"]: x for x in c["competitors"]}
        status = stt.get("description"); done = stt.get("completed") or stt.get("state") == "post"
        if str(espn_id).startswith("nba:"):
            if not done or "home" not in side or "away" not in side: return None, status
            hs, aws = side["home"].get("score"), side["away"].get("score")
            if hs is None or aws is None: return None, status
            return (int(float(hs)), int(float(aws)), 0, 0), status
        if not done or "home" not in side or "away" not in side: return None, status
        def _parse_half(item):
            if not isinstance(item, dict): return None
            raw = item.get("displayValue")
            if raw is None or str(raw).strip() == "": raw = item.get("value")
            if raw is None or str(raw).strip() == "": return None
            v = float(raw)
            if v < 0 or v != int(v): return None
            return int(v)
        ls = {}
        for k in ("home", "away"):
            raw_ls = side[k].get("linescores") or []
            if len(raw_ls) < 2: return None, status
            h1, h2 = _parse_half(raw_ls[0]), _parse_half(raw_ls[1])
            if h1 is None or h2 is None: return None, "неполный счет"
            if len(raw_ls) == 2 and side[k].get("score") is not None:
                try:
                    tot = int(float(side[k]["score"]))
                    if h1 + h2 != tot: return None, "неполный счет"
                except (ValueError, TypeError):
                    return None, "неполный счет"
            ls[k] = (h1, h2)
        return (ls["home"][0], ls["away"][0], ls["home"][1], ls["away"][1]), status
    except Exception as e:
        return None, f"разбор ESPN: {e}"

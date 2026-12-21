"""Регрессионные тесты по второму аудиту (№ 1–18)."""
import datetime
import json
import subprocess
from pathlib import Path

import pytest

from sport import notify, run, settings, store, view
from sport.core import espn, report, settle, why
from sport.matching import plan as plan_mod
from sport.web import app as webapp, export as web_export


def _msk(y, mo, d, h, m=0):
    return datetime.datetime(y, mo, d, h, m, tzinfo=settings.MSK)


def test_01_settle_fallback_by_key(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_DATA", str(tmp_path))
    bets = [
        {"id": "b1", "day": "2026-12-17", "n": 12, "match": "A – B", "kickoff": "23:00",
         "espn": "all:1", "key": "btts:ft:Да", "label": "Обе забьют да", "odds": 2.5,
         "stake": 1000, "bank": True, "result": None},
        {"id": "b2", "day": "2026-12-17", "n": 13, "match": "C – D", "kickoff": "23:00",
         "espn": "all:2", "key": "tot:ft:all:u:4.0", "label": "ТМ 4.0", "odds": 1.72,
         "stake": 1000, "bank": True, "result": None},
        {"id": "b3", "day": "2026-12-17", "n": 14, "match": "E – F", "kickoff": "23:00",
         "espn": "all:3", "key": "unknown:market:1", "label": "Экзотика", "odds": 2.0,
         "stake": 1000, "bank": True, "result": None},
    ]
    store.save_bets(bets)
    scores = {
        "all:1": ((1, 0, 0, 1), "Full Time"),   # 1:1 -> выигрыш
        "all:2": ((3, 0, 1, 0), "Full Time"),   # 4:0 -> возврат
        "all:3": ((1, 0, 0, 0), "Full Time"),
    }
    r1 = settle.settle_open(score_fn=lambda eid: scores[eid])
    assert r1["settled"] == 2
    assert len(r1["missing"]) == 1 and "неизвестный рынок" in r1["missing"][0]
    by_id = {b["id"]: b for b in store.load_bets()}
    assert by_id["b1"]["result"] == "выигрыш" and by_id["b1"]["settle_rule"] == "key_fallback"
    assert by_id["b2"]["result"] == "возврат" and by_id["b2"]["profit"] == 0
    # Повторный запуск безопасен
    r2 = settle.settle_open(score_fn=lambda eid: scores[eid])
    assert r2["settled"] == 0


def test_02_git_push_retry_returns_failure_code():
    wf = Path(__file__).resolve().parents[2] / ".github/workflows/sport-cycle.yml"
    src = wf.read_text(encoding="utf-8")
    m = src.split("git_push_retry() {", 1)[1].split("\n          }", 1)[0]
    script = f"""
    git() {{ return 42; }}
    sleep() {{ :; }}
    git_push_retry() {{
    {m}
    }}
    git_push_retry
    """
    p = subprocess.run(["bash", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    assert p.returncode == 42
    assert "код 42" in p.stdout


def test_05_missed_b_window_alert_once(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_DATA", str(tmp_path))
    day_key = "2026-12-16"
    store.jsave(store.day_dir(day_key) / "day.json", {
        "date": "16.12.2026", "title": "16 декабря",
        "matches": [{"n": 1, "match": "A – B", "time": "21:00", "url": "http://x", "espn": "all:1"}],
    })
    sent = []
    monkeypatch.setattr(notify, "send", lambda text, **kw: sent.append(text) or True)
    run.tick(now=_msk(2026, 12, 16, 21, 24))
    assert len(sent) == 1 and "пропущено окно Б" in sent[0]
    run.tick(now=_msk(2026, 12, 16, 21, 34))
    assert len(sent) == 1


def test_06_plan_retry_flags(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_DATA", str(tmp_path))
    day_key = "2026-12-20"
    espn_nba = [{"espn": "nba:1", "sport": "nba", "time": "03:00", "home": "Boston Celtics", "away": "Utah Jazz", "odds": ["DraftKings"]}]
    d1 = plan_mod.build_day(day_key, espn_nba, [], url_fn=lambda s, i: "http://u", hmin="00:00", hmax="08:30", nba_only=True)
    assert d1.get("retry_nba") is True

    # Ночной матч есть, дневной футбол не сматчился -> retry=True должен остаться
    cards_nba = [{"id": 1, "slug": "bos-uta", "home": "Бостон", "away": "Юта", "when": "20.12.26 03:00", "tour": "США | NBA"}]
    d2 = plan_mod.build_day(day_key, espn_nba, cards_nba, url_fn=lambda s, i: "http://u", hmin="00:00", hmax="08:30", nba_only=True)
    assert len(d2["matches"]) == 1 and not d2.get("retry_nba")
    espn_foot = [{"espn": "all:10", "time": "19:00", "home": "Arsenal", "away": "Chelsea", "odds": ["DK"]}]
    d3 = plan_mod.build_day(day_key, espn_foot, [], url_fn=lambda s, i: "http://u", nba_only=False)
    assert d3.get("retry") is True and len(d3["matches"]) == 1


def test_07_tick_b_rejects_expired_window(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_DATA", str(tmp_path))
    day_key = "2026-12-20"
    store.jsave(store.day_dir(day_key) / "day.json", {
        "date": "20.12.2026", "title": "20 декабря",
        "matches": [{"n": 1, "match": "A – B", "time": "23:00", "url": "http://x", "espn": "all:1"}],
    })
    seq = [_msk(2026, 12, 20, 22, 51), _msk(2026, 12, 20, 22, 54)]
    idx = [0]
    def fake_now():
        val = seq[min(idx[0], len(seq) - 1)]
        idx[0] += 1
        return val
    monkeypatch.setattr(settings, "now_msk", fake_now)
    monkeypatch.setattr(notify, "send", lambda *a, **kw: True)
    from contextlib import contextmanager
    @contextmanager
    def fake_reader():
        yield lambda url: {"ok": True, "raw": "", "home": "A", "away": "B"}
    run.tick(read_factory=fake_reader, ref_fn=lambda ids: {})
    _, st = store.load_day(day_key)
    assert "1" not in st["B"]


def test_08_espn_empty_half_not_zero(monkeypatch):
    def fake_summary(eid):
        return {
            "header": {
                "competitions": [{
                    "status": {"type": {"description": "Final", "completed": True, "state": "post"}},
                    "competitors": [
                        {"homeAway": "home", "score": "1", "linescores": [{"value": 1}, {}]},
                        {"homeAway": "away", "score": "1", "linescores": [{"value": 1}, {}]},
                    ],
                }]
            }
        }
    monkeypatch.setattr(espn, "_summary", fake_summary)
    s, st = espn.score("all:123")
    assert s is None and st == "неполный счет"

    def fake_zero(eid):
        return {
            "header": {
                "competitions": [{
                    "status": {"type": {"description": "Final", "completed": True, "state": "post"}},
                    "competitors": [
                        {"homeAway": "home", "score": "0", "linescores": [{"value": 0}, {"value": 0}]},
                        {"homeAway": "away", "score": "0", "linescores": [{"value": 0}, {"value": 0}]},
                    ],
                }]
            }
        }
    monkeypatch.setattr(espn, "_summary", fake_zero)
    assert espn.score("all:124")[0] == (0, 0, 0, 0)


def test_09_alert_not_marked_sent_on_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_DATA", str(tmp_path))
    monkeypatch.setattr(notify, "send", lambda *a, **kw: False)
    assert notify.alert("ошибка сети", now=_msk(2026, 12, 20, 12, 0), force=True) is False
    st = store.jload(tmp_path / "alert_state.json", {})
    assert "ошибка сети" not in (st.get("sent") or [])
    monkeypatch.setattr(notify, "send", lambda *a, **kw: True)
    assert notify.alert("ошибка сети", now=_msk(2026, 12, 20, 13, 0), force=True) is True
    assert notify.alert("ошибка сети", now=_msk(2026, 12, 20, 14, 0), force=True) is False


def test_10_service_state_night_and_boundary():
    assert view.service_state("2026-12-20 01:00:00", _msk(2026, 12, 20, 2, 10)) == "stale"
    assert view.service_state("2026-12-20 12:00:00", _msk(2026, 12, 20, 12, 20)) == "ok"
    assert view.service_state("2026-12-20 12:00:00", _msk(2026, 12, 20, 12, 21)) == "stale"
    assert view.service_state("2026-12-20 07:30:00", _msk(2026, 12, 20, 8, 15)) == "night"
    assert view.service_state("2026-12-20 07:30:00", _msk(2026, 12, 20, 8, 15), active=True) == "stale"


def test_11_export_fails_on_503(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_DATA", str(tmp_path))
    from fastapi.testclient import TestClient
    orig_get = TestClient.get
    def bad_get(self, url, *a, **kw):
        r = orig_get(self, url, *a, **kw)
        if url == "/bets":
            r.status_code = 503
        return r
    monkeypatch.setattr(TestClient, "get", bad_get)
    with pytest.raises(RuntimeError, match="HTTP 503"):
        web_export.export(tmp_path / "out")


def test_12_books_line_respects_period_end():
    cfg = {"stake": 1000, "books": {"nba_s1": {"name": "НБА С1", "short": "НБА С1", "start": 10000}}}
    bets = [
        {"day": "2026-12-14", "book": "nba_s1", "bank": True, "result": "выигрыш", "profit": 880, "stake": 1000},
        {"day": "2026-12-15", "book": "nba_s1", "bank": True, "result": "проигрыш", "profit": -1000, "stake": 1000},
    ]
    assert "10 880" in report.books_line(bets, cfg, as_of_day="2026-12-14")
    assert "9 880" in report.books_line(bets, cfg)


def test_14_15_nba_key_markets_and_kick_text():
    assert view.is_key_market("ml:ot:П1")
    assert view.is_key_market("ml:ot:П2")
    assert view.kick_text(-130) == "итог не подтвержден"


def test_16_funnel_merges_unique_nba_ids(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_DATA", str(tmp_path))
    day_key = "2026-12-20"
    pairs_names = [
        ("Boston Celtics", "Utah Jazz", "Бостон", "Юта"),
        ("Chicago Bulls", "Miami Heat", "Чикаго", "Майами"),
        ("Denver Nuggets", "Phoenix Suns", "Денвер", "Финикс"),
        ("Dallas Mavericks", "Houston Rockets", "Даллас", "Хьюстон"),
        ("Atlanta Hawks", "Orlando Magic", "Атланта", "Орландо"),
        ("Detroit Pistons", "Indiana Pacers", "Детройт", "Индиана"),
    ]
    e1 = [{"espn": f"nba:{i}", "sport": "nba", "time": f"0{i}:00", "home": pairs_names[i - 1][0], "away": pairs_names[i - 1][1], "odds": ["DK"]} for i in range(1, 5)]
    c1 = [{"id": i, "slug": f"s{i}", "home": pairs_names[i - 1][2], "away": pairs_names[i - 1][3], "when": f"20.12.26 0{i}:00", "tour": "США | NBA"} for i in range(1, 5)]
    plan_mod.build_day(day_key, e1, c1, url_fn=lambda s, i: f"http://{i}", hmin="00:00", hmax="08:30", nba_only=True)
    e2 = [{"espn": f"nba:{i}", "sport": "nba", "time": f"2{i - 5}:00", "home": pairs_names[i - 1][0], "away": pairs_names[i - 1][1], "odds": ["DK"]} for i in range(5, 7)]
    c2 = [{"id": i, "slug": f"s{i}", "home": pairs_names[i - 1][2], "away": pairs_names[i - 1][3], "when": f"20.12.26 2{i - 5}:00", "tour": "США | NBA"} for i in range(5, 7)]
    d = plan_mod.build_day(day_key, e2, c2, url_fn=lambda s, i: f"http://{i}", nba_only=False)
    assert d["funnel"]["nba"] == {"espn": 6, "matched": 6, "allowed": 6, "planned": 6}


def test_17_why_lost_total_and_nba_and_clv():
    w_tot = why.why_lost({
        "result": "проигрыш", "score": "1:1 / 2:3", "match": "A – B", "espn": "all:1",
        "key": "tot:ft:all:u:4.0", "odds": 1.8, "p": 0.55, "push": 0.1,
    })
    assert "2 гола" in w_tot["fact"]
    w_tot45 = why.why_lost({
        "result": "проигрыш", "score": "1:1 / 2:3", "match": "A – B", "espn": "all:1",
        "key": "tot:ft:all:u:4.5", "odds": 1.8, "p": 0.55, "push": 0.0,
    })
    assert "1 гол" in w_tot45["fact"]
    w_nba = why.why_lost({
        "result": "проигрыш", "score": "131:96", "match": "Чикаго – Юта", "espn": "nba:1",
        "key": "ml:ot:П2", "odds": 1.86, "close_odds": 1.86, "clv_fair": 0.0723, "p": 0.55, "push": 0.0,
    })
    assert "1-й тайм" not in w_nba["fact"]
    assert "не изменился" in w_nba["verdict"]


def test_19_weak_pair_not_learned_into_teams_json(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_DATA", str(tmp_path))
    monkeypatch.setattr(plan_mod, "match_pairs", lambda e, w, al, dk: ([{
        "espn": e[0], "wl": w[0], "time": "20:00", "weak": True, "score": [0.82, 0.65],
    }], []))
    e = [{"espn": "all:99", "time": "20:00", "home": "Real Madrid", "away": "Some Club", "odds": ["DK"]}]
    w = [{"id": 99, "slug": "rm", "home": "Реал Мадрид", "away": "Какой-то клуб", "when": "20.12.26 20:00", "tour": "Испания | Ла Лига"}]
    d = plan_mod.build_day("2026-12-20", e, w, url_fn=lambda s, i: "http://x")
    assert d["matches"][0]["match_score"] == [0.82, 0.65]
    learned = store.jload(tmp_path / "teams.json", {})
    assert learned == {}


def test_20_calibration_excludes_manual_restore_and_integrity_checks(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_DATA", str(tmp_path))
    bets = [
        {"id": "ok1", "day": "2026-12-17", "n": 1, "espn": "all:1", "bank": True, "result": "выигрыш", "p": 0.6, "push": 0.0, "book": "s1", "profit": 500, "stake": 1000, "clv_fair": 0.03, "clv_wl": 0.02},
        {"id": "man1", "day": "2026-12-17", "n": 2, "espn": "all:2", "bank": True, "result": "возврат", "p": 0.58, "push": 0.0, "source": "manual_restore", "book": "s1", "profit": 0, "stake": 1000},
    ]
    store.save_bets(bets)
    store.jsave(store.day_dir("2026-12-17") / "day.json", {
        "date": "17.12.2026", "title": "17 декабря",
        "matches": [
            {"n": 1, "match": "A – B", "time": "20:00", "espn": "all:1"},
            {"n": 2, "match": "C – D", "time": "21:00", "espn": "all:2"},
        ],
    })
    store.save_state("2026-12-17", {"A": {}, "B": {"1": {"time": "19:30"}}, "V": {}})

    cal = report.calibration_stats(bets)
    assert len(cal) == 1 and cal[0]["n"] == 1  # manual_restore исключен

    chk = report.check_integrity(["2026-12-17"])
    assert chk["ok"] is True

    # Убираем manual_restore -> сверка должна поймать отсутствие Б
    bets[1].pop("source")
    store.save_bets(bets)
    chk2 = report.check_integrity(["2026-12-17"])
    assert chk2["ok"] is False and any("нет снимка Б" in x for x in chk2["issues"])

    cfg = {"stake": 1000, "books": {"s1": {"name": "Футбол С1", "short": "С1", "start": 10000}}}
    dist = "\n".join(report._distance_table(bets, cfg))
    assert "Статус дистанции" in dist and "копим дистанцию" in dist and "+3.0%" in dist and "+2.0%" in dist


"""Offline regression: PYTHONPATH=_platform python -m pytest _platform/tests/test_day_activity.py"""
import datetime
import pytest
from fastapi.testclient import TestClient
from sport import settings, store
from sport.bot import screens
from sport.web import app as web

DAY = "2026-12-13"


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_DATA", str(tmp_path))
    monkeypatch.setattr(settings, "now_msk", lambda: datetime.datetime(2026, 12, 13, 23, 32, tzinfo=settings.MSK))
    store.jsave(tmp_path / "config.json", {"bank_start": 10000})


def outputs():
    page = TestClient(web.app).get("/status")
    assert page.status_code == 200
    return screens.render("st")[0], page.text


def test_controls_not_bank_and_legacy_journal(local):
    store.save_bets([dict(day=DAY, n=i // 2 + 1, control=True, bank=False,
                          result="возврат" if i < 28 else None) for i in range(30)])
    store.log_run("tick", {"results": [{"mode": "B", "n": 15, "status": "ok", "bets": 0}]})
    store.log_run("settle", {"settled": 2, "missing": []})
    before = store.bets_path().read_bytes()
    for text in outputs():
        assert "Виртуальные банки: ставок 0." in text
        assert "Контроль вне банка: рассчитано 28 из 30, в ожидании 2." in text
        assert "Б15 готов, ставок 0" in text
        assert "Расчет: записей с результатом — 2 (все категории)" in text
    assert before == store.bets_path().read_bytes()


def test_after_midnight_without_plan(local, monkeypatch):
    monkeypatch.setattr(settings, "now_msk", lambda: datetime.datetime(2026, 12, 14, 0, 55, tzinfo=settings.MSK))
    store.save_bets([dict(day=DAY, control=True, result=None),
                     dict(day=DAY, control=True, result="выигрыш", settled_at="2026-12-14 00:52:00"),
                     dict(day="2026-12-14", bank=True, stake=1000, result=None),
                     dict(day="2026-12-14", bank=True, stake=1000, result="возврат"),
                     dict(day="2026-12-14", bank=False, result=None, skip_reason="day_limit")])
    store.log_run("settle", {"error": "private_traceback"})
    for text in outputs():
        assert "Расчеты по матчам 14.12" in text
        assert "Виртуальные банки: рассчитано 1 из 2, в ожидании 1." in text
        assert "Контроль вне банка: записей 0." in text
        assert "Прочие вне банка: рассчитано 0 из 1, в ожидании 1." in text
        assert "Еще ждут результата по матчам прошлых дней: 1." in text
        assert "Расчет: сбой запуска" in text and "private_traceback" not in text


def test_snapshot_window_and_funnel(local):
    matches = [dict(n=i + 1, match=f"Команда {i} – Команда {i+1}", time="23:55") for i in range(15)]
    unmatched = [dict(espn=f"all:{i}", match="А – Б", time="20:00", reason="нет пары") for i in range(81)]
    plan = dict(matches=matches, unmatched=unmatched, funnel={
        "football": {"espn": 107, "planned": 14}, "nba": {"espn": 2, "planned": 1}})
    store.jsave(store.day_dir(DAY) / "day.json", plan)
    store.log_run("settle", dict(settled=3, settled_control=2, settled_paper=1,
                                 settled_bank=0, missing=["Частное сообщение"]))
    bot, page = outputs()
    for text in (bot, page):
        assert "В плане 15 из 109 матчей ESPN. Вне плана: 94. С указанной причиной: 81, без разбивки: 13." in text
        assert "Расчет: в банках 0, контроль 2, прочие вне банка 1" in text
        assert "Частное сообщение" not in text
    assert "окно открыто, ждем проверки" in bot and "в ближайшие 5 минут" not in bot
    assert "Ставок в банках" in page and "Б пропущен" in page
    assert "утреннего расчета" not in TestClient(web.app).get("/bets").text


def test_incomplete_plan_does_not_infer_total(local):
    from sport import view
    plan = dict(matches=[{"n": 1}], unmatched=[{}])
    assert view.plan_summary(plan) == "В плане матчей: 1. Записей с причиной исключения: 1."
    plan["funnel"] = {"football": dict(planned=0, espn=0), "nba": dict(planned=1, espn=0)}
    assert "Вне плана" not in view.plan_summary(plan)


def test_retry_plan_pending(local):
    store.jsave(store.day_dir(DAY) / "day.json", {"retry": True, "matches": []})
    for text in outputs():
        assert "План пока не подтвержден. Ждем повторной проверки источников." in text
        assert "В плане матчей: 0." not in text

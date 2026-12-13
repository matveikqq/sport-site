"""Regression cases for period reports; no network or production data."""
import pytest

from sport import store
from sport.core.report import period_report


@pytest.fixture
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_DATA", str(tmp_path))
    return tmp_path


def _setup():
    store.jsave(store.root() / "config.json", {"bank_start": 10000})


def _plan(day, numbers, captured=(), **extras):
    matches = [{"n": n} for n in numbers]
    store.jsave(store.day_dir(day) / "day.json", dict(matches=matches, **extras))
    if captured:
        store.save_state(day, {"B": {str(n): {"picks": []} for n in captured}})


def _entry(day, bank=False, **extras):
    return dict({"day": day, "bank": bank, "result": None, "tactics": [], "grp": "line",
                 "stake": 1000 if bank else 0, "profit": 0, "ev": 0}, **extras)


def test_period_calendar_shows_every_day_across_year_boundary(tmp_data):
    _setup()
    _plan("2026-12-30", [])
    _plan("2026-12-31", [1])
    _plan("2027-01-01", [1], [1])
    _plan("2027-01-02", [1, 2], [1, 9])  # orphan snapshot is not coverage
    md = period_report("2026-12-29", "2027-01-02", "Период", "calendar")
    rows = [line for line in md.splitlines() if line.startswith("| 20")]
    assert rows == [
        "| 2026-12-29 | Нет файла плана | — | 0 | 0 | — |",
        "| 2026-12-30 | План пуст | — | 0 | 0 | — |",
        "| 2026-12-31 | Нет снимков Б | 0/1 | 0 | 0 | — |",
        "| 2027-01-01 | Отбор не пройден | 1/1 | 0 | 0 | — |",
        "| 2027-01-02 | Не все снимки Б; Отбор не пройден | 1/2 | 0 | 0 | — |",
    ]
    assert (tmp_data / "reports" / "calendar.md").read_text(encoding="utf-8") == md


def test_controls_paper_pending_and_settled_never_mix(tmp_data):
    _setup()
    a, b, c, d = [f"2026-12-{n:02}" for n in range(1, 5)]
    for key in (a, b, c, d):
        _plan(key, [1], [1])
    entries = [
        _entry(a, control=True, tactics=["К0"], control_kind="clean", result="выигрыш", paper_profit=999),
        _entry(a, control=True, tactics=["T5"], result="проигрыш", paper_profit=-1000),
        _entry(b, skip_reason="day_limit", result="выигрыш", paper_profit=333),
        _entry(c, bank=True),
        _entry(d, bank=True, result="выигрыш", profit=400, paper_profit=400),
        _entry(d, bank=True),
        _entry("2026-12-05", bank=True, result="проигрыш", profit=-1000, paper_profit=-1000),
    ]
    store.save_bets(entries)
    md = period_report(a, d, "Период", "calendar")
    assert "Прибыль за период: +400" in md
    assert f"| {a} | Отбор не пройден | 1/1 | 0 | 0 | — |" in md
    assert f"| {b} | Отбор вне банка | 1/1 | 0 | 0 | — |" in md
    assert f"| {c} | Ждут расчета: 1 | 1/1 | 0 | 0 | — |" in md
    assert f"| {d} | Ждут расчета: 1 | 1/1 | 1 | 1 | +400 |" in md
    assert "К0 Контроль (разрешенные рынки, вне банка) | 1 | 1/0/0 | +999" in md
    assert "T5 Контроль (вне банка) | 1 | 0/0/1 | -1 000" in md
    assert store.load_bets() == entries


def test_skips_pending_plan_and_missing_file_with_archived_bank(tmp_data):
    _setup()
    _plan("2026-12-04", [], retry=True)
    store.jsave(store.day_dir("2026-12-05") / "day.json", {"matches": [{"n": 1, "skip": True}]})
    store.save_bets([_entry("2026-12-06", bank=True, result="возврат", profit=0)])
    md = period_report("2026-12-04", "2026-12-06", "Период", "calendar")
    assert "| 2026-12-04 | План не получен | — |" in md
    assert "| 2026-12-05 | Все матчи исключены | — |" in md
    assert "| 2026-12-06 | Нет файла плана | — | 1 | 0 | +0 |" in md

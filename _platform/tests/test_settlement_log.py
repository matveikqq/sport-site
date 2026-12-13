"""Offline checks for the settlement journal, including the actual CLI entry point."""
import datetime
import os
import tempfile
import unittest
from unittest.mock import patch

from sport import notify, run, settings, store


class SettlementLog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = datetime.datetime(2026, 12, 13, 23, 32, tzinfo=settings.MSK)
        env = dict(SPORT_DATA=tmp.name, TG_TOKEN="", TG_CHAT="", SPORT_OUTBOX="")
        for mock in (patch.dict(os.environ, env),
                     patch.object(settings, "now_msk", return_value=self.now),
                     patch.object(notify, "send", return_value=True)):
            mock.start()
            self.addCleanup(mock.stop)
        store.jsave(store.root() / "config.json", {"bank_start": 10000, "stake": 100})

    def assert_counts(self, row, bank, control, paper):
        self.assertEqual(row["settled"], bank + control + paper)
        self.assertEqual((row["settled_bank"], row["settled_control"], row["settled_paper"]),
                         (bank, control, paper))

    def test_idle_versus_missing_only(self):
        self.assertEqual(run.main(["settle"]), 0)
        self.assertEqual(store.last_runs(), [])
        waiting = dict(day="2026-12-13", kickoff="19:00", espn="all:1", n=1, match="A – B", result=None)
        store.save_bets([waiting])
        with patch.object(run.espn, "score", return_value=(None, "Second Half")):
            self.assertEqual(run.main(["settle"]), 0)
        row, = store.last_runs()
        self.assertEqual(row["kind"], "settle")
        self.assertEqual(row["missing"], ["A – B (Second Half)"])
        self.assert_counts(row, 0, 0, 0)
        self.assertEqual(store.load_bets(), [waiting])
        notify.send.assert_not_called()

    def test_mixed_results_count_rows_not_matches(self):
        bank = dict(day="2026-12-13", n=3, bank=True, match="A – B", result="возврат",
                    score="0:0 / 0:0", label="А", odds=1.5)
        bets = [bank, dict(control=True), dict(control=True, bank=True), dict(bank=False)]
        result = dict(settled=4, bets=bets, missing=["C – D (Postponed)"])
        with patch.object(run, "settle_open", return_value=result):
            self.assertEqual(run.main(["settle"]), 0)
        row, = store.last_runs()
        self.assert_counts(row, 1, 2, 1)
        self.assertEqual(row["missing"], result["missing"])
        notify.send.assert_called_once()

    def test_morning_uses_same_counts(self):
        result = dict(settled=2, bets=[dict(control=True), dict(control=True)], missing=[])
        with patch.object(run, "settle_open", return_value=result):
            self.assertTrue(run.morning(scan_fn=lambda _: [], plan_fn=lambda *_: {"matches": []}))
        row, = store.last_runs()
        self.assertEqual(row["kind"], "morning")
        self.assert_counts(row, 0, 2, 0)

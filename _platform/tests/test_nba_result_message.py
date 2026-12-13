"""Offline regression for single-score NBA and two-part football result messages."""
import datetime
import os
import tempfile
import unittest
from unittest.mock import patch

from sport import notify, run, settings, store


class ResultMessage(unittest.TestCase):
    def test_nba_settle_and_morning_summary(self):
        day = "2026-12-13"
        now = datetime.datetime(2026, 12, 14, 2, 0, tzinfo=settings.MSK)
        with tempfile.TemporaryDirectory() as root, \
                patch.dict(os.environ, dict(SPORT_DATA=root, SPORT_FLAGS="", TG_CHAT="", TG_TOKEN="", SPORT_OUTBOX="")), \
                patch.object(settings, "now_msk", return_value=now), \
                patch.object(run.espn, "score", return_value=((104, 99, 0, 0), "final")), \
                patch.object(notify, "send", return_value=True) as send:
            store.jsave(store.root() / "config.json", {})
            store.jsave(store.day_dir(day) / "snaps" / "B15_2222.json",
                        {"wl": {"raw": "Исход 12\nс ОТ\nП1\n1.68\nП2\n2.28"}})
            store.save_bets([dict(day=day, n=15, kickoff="23:00", match="А – Б", espn="nba:15",
                                  bank=True, book="nba_s1", key="ml:ot:П1", label="П1",
                                  odds=1.68, stake=1000, result=None)])
            rc = run.main(["settle"])
            saved = store.load_bets()
            self.assertEqual(saved[0]["score"], "104:99")
            self.assertEqual(rc, 0, send.call_args)
            self.assertEqual(run.main(["settle"]), 0)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0].splitlines()[0], "✅ А – Б 104:99")
            self.assertIn("А – Б 104:99:", notify.missed_summary(saved, []))

    def test_football_still_shows_halftime(self):
        b = dict(match="А – Б", score="1:0 / 2:1", profit=100, label="П1", odds=1.5, result="выигрыш")
        with patch.object(store, "load_cfg", return_value={}):
            self.assertEqual(notify.match_result([b], []).splitlines()[0], "✅ А – Б 2:1 (первый тайм 1:0)")

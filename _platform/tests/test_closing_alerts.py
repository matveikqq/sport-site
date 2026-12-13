"""Offline regression: python -m unittest discover -s _platform/tests with PYTHONPATH=_platform."""
import datetime
import os
import tempfile
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from sport import notify, run, settings, store

DAY = "2026-12-13"


class ClosingAlerts(unittest.TestCase):
    def replay(self, ledger, matches=(15,), *, normal=False):
        now = datetime.datetime(2026, 12, 13, 22, 57, tzinfo=settings.MSK)
        env = dict(SPORT_FLAGS="", SPORT_CLOSING_STEP="5",
                   TG_TOKEN="", TG_CHAT="", SPORT_OUTBOX="")
        missing = lambda url: dict(ok=False, error="матч не найден в прематч-линии (возможно, уже начался)")
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, dict(env, SPORT_DATA=root)), \
                patch.object(settings, "now_msk", return_value=now), \
                patch.object(run, "browser_reader", return_value=nullcontext(missing)), \
                patch.object(notify, "send", return_value=True) as send:
            store.jsave(store.day_dir(DAY) / "day.json", {"matches": [
                dict(n=n, match=f"Матч {n}", time="23:00", url=f"fixture:{n}") for n in matches]})
            before = {"A": {}, "B": {str(n): {"time": "22:22"} for n in matches}, "V": {}}
            store.save_state(DAY, before)
            if ledger is not None:
                store.save_bets(ledger)
            command = ["tick"] if normal else ["tick", "--closing-only"]
            self.assertEqual(run.main(command), 0)
            self.assertEqual(run.main(command), 0)
            send.assert_called_once()
            self.assertEqual(store.load_day(DAY)[1], before)
            self.assertEqual(store.load_bets(), ledger or [])
            text = send.call_args.args[0]
            self.assertIn("22:57 МСК", text)
            self.assertIn("снимок В пропущен", text)
            self.assertNotIn("в силе", text)
            return text

    def test_control_only_and_unrelated_entries(self):
        ledger = [dict(day=DAY, n=15, bank=False, control=True, tactics=[t]) for t in ("К0", "T5")]
        ledger += [dict(day=DAY, n=15, bank=False, skip_reason="day_limit"),
                   dict(day=DAY, n=15, bank=True, control=True),
                   dict(day=DAY, n=14, bank=True),
                   dict(day="2026-12-12", n=15, bank=True)]
        self.assertIn("Виртуальных ставок нет", self.replay(ledger))

    def test_no_entries(self):
        self.assertIn("Виртуальных ставок нет", self.replay(None))

    def test_bank_records(self):
        text = self.replay([dict(day=DAY, n=n, bank=True) for n in ("15", 15)], normal=True)
        self.assertIn("Виртуальных ставок: 2", text)
        self.assertIn("расчёт", text)
        self.assertIn("линией закрытия", text)

    def test_mixed_group_preserves_one_alert(self):
        text = self.replay([dict(day=DAY, n=16, bank=True)], matches=(15, 16))
        self.assertIn("Матч 15 (23:00) [в банках: 0]", text)
        self.assertIn("Матч 16 (23:00) [в банках: 1]", text)

    def test_bad_ledger_does_not_claim_zero(self):
        text = self.replay([dict(day=DAY, bank=True)])
        self.assertIn("Не удалось проверить журнал", text)
        self.assertNotIn("Виртуальных ставок нет", text)

    def test_closing_window_catches_13_min_before_kickoff(self):
        from sport.core.windows import due, mins
        day = {"matches": [{"n": 1, "time": "01:00"}]}
        st = {"A": {}, "B": {"1": {}}, "V": {}}
        self.assertEqual(due(day, st, mins("00:43"))["V"], [])
        self.assertEqual(due(day, st, mins("00:44"))["V"], [1])
        self.assertEqual(due(day, st, mins("00:47"))["V"], [1])
        self.assertEqual(due(day, st, mins("01:00"))["V"], [])

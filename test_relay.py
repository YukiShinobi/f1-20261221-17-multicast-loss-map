"""Checks for a two-path timing relay. All captures are synthetic."""
import json
from pathlib import Path
from random import Random
import subprocess
import sys
import unittest

from loss import analyze
from relay import delay_limits, replay, schedule

HERE = Path(__file__).parent
SENDER = HERE / "sender.csv"
PAIR = [HERE / "garage.csv", HERE / "wall.csv"]


def example(wall=50, blackout=None):
    return replay(SENDER, PAIR, {"garage": 10, "wall": wall}, 100, 10, blackout=blackout)


def ticks(sent, arrivals, delays, budget, service):
    """Reference clock. Poll the queue each microsecond, without predicting arrivals."""
    pending = list(sent)
    finishes = {}
    busy_until = 0
    for now in range(max(sent.values()) + budget + 1):
        while pending:
            seq = pending[0]
            expiry = sent[seq] + budget - service
            arrived = any(seq in times and times[seq] + delays[path] <= now
                          for path, times in arrivals.items())
            if now >= busy_until and arrived:
                busy_until = now + service
                finishes[seq] = busy_until
            elif now < expiry:
                break
            pending.pop(0)
    return finishes


class RelayTests(unittest.TestCase):
    def test_zero_overhead_agrees_with_loss_across_wrap_and_ties(self):
        for budget in (0, 25, 40, 100, 180):
            report = analyze(SENDER, PAIR, budget)
            result = replay(SENDER, PAIR, {"wall": 0, "garage": 0}, budget)
            self.assertEqual(result["input_sha256"], report["input_sha256"])
            self.assertEqual(result["total"] - result["delivered"],
                             report["redundant_pairs"][0]["missed_deadlines"])

    def test_exact_delay_boundary_and_one_microsecond_over(self):
        exact, late = example(), example(51)
        self.assertEqual((exact["ideal_delivered"], exact["delivered"], late["delivered"]), (6, 6, 5))
        self.assertEqual(exact["ledger"][4]["slack_us"], 0)
        self.assertEqual(late["delay_limits"]["wall"],
                         dict(state="bounded", max_us=50, seq=1, margin_us=-1))
        self.assertEqual(late["ledger"][4]["outcome"], "path_or_service")
        self.assertEqual(late["delay_limits"]["garage"]["state"], "impossible")

    def test_only_receipts_inside_blackout_are_suppressed(self):
        # The first copy at 30 is lost. The duplicate at 60 survives.
        r = example(30, ("wall", 30, 60))
        self.assertEqual(r["ledger"][0]["finish_us"], 100)
        self.assertEqual(r["blackout"]["lost"], [])
        self.assertEqual(example(30, ("wall", 30, 61))["blackout"]["lost"], [65533])
        self.assertEqual(example(50, ("wall", 31, 90))["blackout"]["lost"], [])

    def test_out_of_order_copy_waits_for_gap_expiry_and_writer(self):
        rows = schedule({7: 0, 0: 1, 1: 2}, {"a": {0: 1, 1: 2}, "b": {}}, {"a": 0, "b": 0}, 10, 4)
        self.assertEqual(rows[0]["outcome"], "absent")
        self.assertEqual(rows[1]["wait_us"], 5)
        self.assertEqual(rows[2]["outcome"], "writer_busy")
        self.assertEqual(delay_limits(rows, {"a": 0, "b": 0}, 4)["a"]["reason"], "gap_wait")

    def test_a_busy_writer_can_span_the_expiry_of_an_absent_packet(self):
        delays = {"a": 0, "b": 0}
        rows = schedule({0: 0, 1: 0, 2: 0}, {"a": {0: 0, 2: 0}, "b": {}}, delays, 10, 5)
        self.assertEqual(rows[2]["finish_us"], 10)
        self.assertEqual(delay_limits(rows, delays, 5)["a"]["max_us"], 0)

    def test_equal_ready_time_and_no_recoverable_receipts(self):
        delays = {"b": 0, "a": 1}
        rows = schedule({0: 0}, {"b": {0: 2}, "a": {0: 1}}, delays, 3, 1)
        self.assertEqual(rows[0]["first_path"], "a")
        self.assertEqual(delay_limits(rows, delays, 1)["b"]["state"], "unneeded")
        rows = schedule({0: 0}, {"a": {}, "b": {0: 4}}, delays, 3, 1)
        self.assertEqual(rows[0]["outcome"], "already_late")
        self.assertEqual(delay_limits(rows, delays, 1)["b"]["state"], "no_targets")

    def test_reject_bad_scenarios(self):
        for outage in [("garage", -1, 0), ("unknown", 0, 1), ("wall", 3, 3)]:
            with self.assertRaises(ValueError):
                example(blackout=outage)
        for delay in (-1, 1.5, True):
            with self.assertRaises(ValueError):
                example(delay)
        with self.assertRaises(ValueError):
            replay(SENDER, PAIR, {"garage": 0, "wall": 0}, 10, 11)

    def test_cli_records_the_applied_policy(self):
        raw = subprocess.check_output([sys.executable, "relay.py", "sender.csv", "garage.csv",
                                       "wall.csv", "--budget-us", "100", "--delays-us", "10", "50",
                                       "--service-us", "10", "--blackout", "wall", "0", "60"], cwd=HERE)
        self.assertEqual(json.loads(raw)["blackout"]["lost"], [65533])

    def test_seeded_bursts_against_independent_clock_and_exhaustive_delay_sweep(self):
        rng = Random(836)
        for _ in range(500):
            budget = rng.randrange(11)
            service = rng.randint(0, budget)
            sent = dict(enumerate(sorted(rng.choices(range(12), k=rng.randint(1, 8)))))
            arrivals = {name: {s: t + rng.randrange(9) for s, t in sent.items() if rng.random() < .75}
                        for name in ("a", "b")}
            delays = {name: rng.randrange(6) for name in arrivals}
            rows = schedule(sent, arrivals, delays, budget, service)
            self.assertEqual({r["seq"]: r["finish_us"] for r in rows if r["finish_us"] is not None},
                             ticks(sent, arrivals, delays, budget, service))
            targets = {s for s, t in sent.items()
                       if any(s in a and a[s] <= t + budget for a in arrivals.values())}
            for name, bound in delay_limits(rows, delays, service).items():
                for d in range(budget + 2):
                    good = set(ticks(sent, arrivals, {**delays, name: d}, budget, service)) == targets
                    predicted = (bound["state"] in ("unneeded", "no_targets") or
                                 (bound["state"] == "bounded" and d <= bound["max_us"]))
                    self.assertEqual(good, predicted, (rows, bound, name, d))

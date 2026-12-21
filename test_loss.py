from pathlib import Path
import tempfile
import unittest

from loss import analyze

HERE = Path(__file__).parent
FILES = [HERE / f"{name}.csv" for name in ("wall", "garage", "factory")]


def example(**kwargs):
    return analyze(HERE / "sender.csv", FILES, 100, **kwargs)


class CaptureTests(unittest.TestCase):
    def test_common_and_local_loss(self):
        result = example()
        self.assertEqual(result["missing_everywhere"], 1)
        self.assertIn(dict(first=0, last=0, count=1, affected=["factory", "garage", "wall"]),
                      result["missing_ranges"])
        self.assertEqual(result["receivers"]["wall"]["longest_gap"], 3)

    def test_arrival_order_and_wrap(self):
        wall = example()["receivers"]["wall"]
        self.assertEqual((wall["duplicate_arrivals"], wall["reordered_arrivals"]), (1, 1))
        self.assertEqual(example()["receivers"]["garage"]["reordered_arrivals"], 0)

    def test_deadline_snapshot_and_recovery(self):
        early = example(at_us=600)
        self.assertEqual(early["due"], 6)
        self.assertEqual(early["receivers"]["wall"]["missing"], 4)
        final = example(at_us=680)
        self.assertEqual(final["receivers"]["wall"]["late"], 1)
        self.assertEqual(final["deadline_ranges"], early["deadline_ranges"])
        self.assertEqual(example(at_us=99)["due"], 0)

    def test_pair_can_rescue_both_single_receiver_gaps(self):
        pairs = example()["redundant_pairs"]
        self.assertEqual(pairs[0]["receivers"], ["factory", "garage"])
        self.assertEqual(pairs[0]["missed_deadlines"], 1)
        self.assertEqual(pairs[0]["rescued_vs_better_single"], 2)
        self.assertEqual(pairs[-1]["missed_deadlines"], 3)

    def test_silent_receivers_and_wrapped_bursts(self):
        with tempfile.TemporaryDirectory() as folder:
            a, b = (Path(folder) / name for name in ("a.csv", "b.csv"))
            for path in (a, b):
                path.write_text("seq,received_us\n")
            r = analyze(HERE / "sender.csv", [a, b], 0)
            self.assertEqual(r["missing_ranges"], [
                dict(first=65533, last=3, count=7, affected=["a", "b"])])

    def test_reject_bad_clocks_units_and_ambiguous_sender(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.csv"
            for body in ["seq,received_ms\n", "seq,received_us\n2,1\n",
                         "seq,received_us\n4,700\n", "seq,received_us\n2,530\n1,520\n"]:
                path.write_text(body)
                with self.assertRaises(ValueError):
                    analyze(HERE / "sender.csv", [path, FILES[0]], 100)
            for body in ["0,0\n2,2\n", "0,0\n1,1\n0,2\n"]:
                path.write_text("seq,sent_us\n" + body)
                with self.assertRaisesRegex(ValueError, "sender|ambiguous"):
                    analyze(path, FILES, 100, modulus=2)

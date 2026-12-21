"""Compare local timing captures against a single sender log."""
import argparse
from itertools import combinations
import csv
import hashlib
import io
import json
from pathlib import Path


def rows(path, fields, hashes):
    data = path.read_bytes()
    hashes[str(path)] = hashlib.sha256(data).hexdigest()
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    if next(reader, None) != fields.split():
        raise ValueError(f"{path}: expected {fields.replace(' ', ',')}")
    for row in reader:
        if len(row) != len(fields.split()) or any(not s or s != s.strip() for s in row):
            raise ValueError(f"{path}:{reader.line_num}: malformed or missing field")
        yield row


def number(s):
    if not s.isascii() or not s.isdecimal():
        raise ValueError(f"expected unsigned integer, got {s!r}")
    return int(s)


def ranges(sequences, labels):
    """Group adjacent sender positions, even across the counter wrap."""
    out = []
    adjacent = False
    for seq, label in zip(sequences, labels):
        if label and out and out[-1]["affected"] == label and adjacent:
            out[-1]["last"] = seq
            out[-1]["count"] += 1
        elif label:
            out.append(dict(first=seq, last=seq, count=1, affected=label))
        adjacent = bool(label)
    return out


def read_sender(sender, modulus, hashes):
    sent = {}
    previous = None
    for code, stamp in rows(sender, "seq sent_us", hashes):
        seq, time = number(code), number(stamp)
        if seq >= modulus or seq in sent:
            raise ValueError("ambiguous sequence, split the capture into shorter windows")
        if previous is not None and (time < sent[previous] or seq != (previous + 1) % modulus):
            raise ValueError("sender must be consecutive in send order")
        sent[seq] = time
        previous = seq
    if not sent:
        raise ValueError("empty sender log")
    return sent


def receipts(path, sent, hashes):
    """Validate every arrival, including copies that a consumer might discard."""
    last = -1
    for code, stamp in rows(path, "seq received_us", hashes):
        seq, time = number(code), number(stamp)
        if seq not in sent or time < sent[seq] or time < last:
            raise ValueError(f"{path}: unknown sequence or inconsistent clock/order")
        last = time
        yield seq, time


def analyze(sender, captures, budget_us, modulus=65536, at_us=None):
    if not 2 <= len(captures) <= 16 or len({p.stem for p in captures}) != len(captures):
        raise ValueError("supply 2–16 receivers with distinct file stems")
    if modulus < 2 or budget_us < 0 or (at_us is not None and at_us < 0):
        raise ValueError("check counter modulus, budget and snapshot time")
    hashes = {}
    sent = read_sender(sender, modulus, hashes)
    position = {seq: index for index, seq in enumerate(sent)}
    # In a snapshot, only score packets whose delivery budget has elapsed.
    due = [s for s in sent if at_us is None or sent[s] + budget_us <= at_us]
    seen, on_time, stats = {}, {}, {}
    for path in sorted(captures):
        name = path.stem
        arrivals = {}
        high = -1
        duplicates = reordered = 0
        for seq, time in receipts(path, sent, hashes):
            if at_us is not None and time > at_us:
                continue
            if seq in arrivals:
                duplicates += 1
                continue
            reordered += position[seq] < high
            high = max(high, position[seq])
            arrivals[seq] = time
        seen[name] = set(due).intersection(arrivals)
        on_time[name] = {s for s in seen[name] if arrivals[s] - sent[s] <= budget_us}
        runs = ranges(due, [[name] if s not in seen[name] else [] for s in due])
        stats[name] = dict(missing=len(due) - len(seen[name]),
                           late=len(seen[name] - on_time[name]),
                           longest_gap=max((r["count"] for r in runs), default=0),
                           duplicate_arrivals=duplicates, reordered_arrivals=reordered)

    def gaps(table):
        return ranges(due, [[name for name in table if seq not in table[name]] for seq in due])

    pairs = []
    for a, b in combinations(on_time, 2):
        combined = len(on_time[a] | on_time[b])
        pairs.append(dict(receivers=[a, b], missed_deadlines=len(due) - combined,
                          rescued_vs_better_single=combined - max(len(on_time[a]), len(on_time[b]))))
    pairs.sort(key=lambda x: (x["missed_deadlines"], x["receivers"]))
    missing = gaps(seen)
    return dict(input_sha256=hashes, budget_us=budget_us, at_us=at_us, modulus=modulus,
                due=len(due), receivers=stats, missing_ranges=missing,
                missing_everywhere=sum(r["count"] for r in missing if len(r["affected"]) == len(seen)),
                deadline_ranges=gaps(on_time), redundant_pairs=pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sender", type=Path)
    parser.add_argument("captures", type=Path, nargs="+")
    parser.add_argument("--budget-us", type=int, required=True)
    parser.add_argument("--modulus", type=int, default=65536)
    parser.add_argument("--at-us", type=int)
    args = parser.parse_args()
    try:
        print(json.dumps(analyze(**vars(args)), indent=2))
    except (ValueError, OSError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

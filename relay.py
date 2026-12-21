"""Replay two saved timing paths through a single ordered output."""
import argparse
import csv
import json
from pathlib import Path

from loss import read_sender, receipts


def schedule(sent, arrivals, delays, budget, service):
    """One non-preemptive writer. A missing sequence expires at its last start."""
    free = 0
    ledger = []
    for seq, start in sent.items():
        deadline = start + budget
        cutoff = deadline - service
        available = {name: times[seq] for name, times in arrivals.items() if seq in times}
        ready, winner = min(((t + delays[name], name) for name, t in available.items()),
                            default=(None, None))
        ideal = any(t <= deadline for t in available.values())
        row = dict(seq=seq, sent_us=start, deadline_us=deadline, received_us=available,
                   ideal=ideal, first_ready_us=ready, first_path=winner, cutoff_us=cutoff,
                   start_us=None, finish_us=None, wait_us=None, slack_us=None)
        if ready is not None and max(ready, free) <= cutoff:
            begin = max(ready, free)
            free = begin + service
            row.update(outcome="delivered", start_us=begin, finish_us=free,
                       wait_us=begin - ready, slack_us=deadline - free)
        else:
            if not available:
                reason = "absent"
            elif not ideal:
                reason = "already_late"
            elif ready > cutoff:
                reason = "path_or_service"
            else:
                reason = "writer_busy"
            row.update(outcome=reason)
            # No advance knowledge of a gap. Keep waiting until a timely write
            # becomes impossible, without cancelling an earlier write in flight.
            free = max(free, cutoff)
        ledger.append(row)
    return ledger


def delay_limits(ledger, delays, service):
    """Maximum absolute delay on each path with the other held fixed.

    Preserve every ideal delivery, including those followed by dense bursts.
    Work backwards to leave room for later writes. A known ideal miss consumes
    no service but the online writer must still wait for its cutoff.
    """
    latest = None
    required = []
    for row in reversed(ledger):
        if not row["ideal"]:
            if latest is not None and row["cutoff_us"] > latest:
                return {name: dict(state="impossible", seq=row["seq"], reason="gap_wait")
                        for name in delays}
            # An earlier write can run past this expiry. Keep the next
            # start constraint without reserving a write for the gap.
            continue
        latest = row["cutoff_us"] if latest is None else min(row["cutoff_us"], latest - service)
        required.append((row, latest))

    result = {}
    for name in delays:
        other, = (path for path in delays if path != name)
        bound = dict(state="unneeded" if required else "no_targets")
        for row, latest in reversed(required):
            times = row["received_us"]
            if other in times and times[other] + delays[other] <= latest:
                continue
            if name not in times or times[name] > latest:
                bound = dict(state="impossible", seq=row["seq"], reason="no_timely_copy")
                break
            limit = latest - times[name]
            if bound["state"] == "unneeded" or limit < bound["max_us"]:
                bound = dict(state="bounded", max_us=limit, seq=row["seq"],
                             margin_us=limit - delays[name])
        result[name] = bound
    return result


def replay(sender, paths, delays_us, budget_us, service_us=0, modulus=65536, blackout=None):
    if len(paths) != 2 or len({p.stem for p in paths}) != 2 or set(delays_us) != {p.stem for p in paths}:
        raise ValueError("two distinct receivers and their delays are required")
    numbers = [budget_us, service_us, modulus, *delays_us.values()]
    if any(type(n) is not int or n < 0 for n in numbers) or modulus < 2 or service_us > budget_us:
        raise ValueError("check integer delays, modulus, budget and service time")
    if blackout is not None:
        name, start, end = blackout
        if name not in delays_us or type(start) is not int or type(end) is not int or not 0 <= start < end:
            raise ValueError("blackout needs a receiver and increasing nonnegative times")

    hashes = {}
    sent = read_sender(sender, modulus, hashes)
    normal, filtered = {}, {}
    suppressed = 0
    for path in paths:
        name = path.stem
        normal[name], filtered[name] = {}, {}
        for seq, time in receipts(path, sent, hashes):
            normal[name].setdefault(seq, time)
            if blackout and name == blackout[0] and start <= time < end:
                suppressed += 1
                continue
            filtered[name].setdefault(seq, time)

    rows = schedule(sent, filtered, delays_us, budget_us, service_us)
    delivered = {r["seq"] for r in rows if r["outcome"] == "delivered"}
    ideal = sum(r["ideal"] for r in rows)
    impact = None
    if blackout:
        baseline = schedule(sent, normal, delays_us, budget_us, service_us)
        before = {r["seq"] for r in baseline if r["outcome"] == "delivered"}
        impact = dict(receiver=blackout[0], start_us=start, end_us=end,
                      suppressed_copies=suppressed, baseline_delivered=len(before),
                      lost=[seq for seq in sent if seq in before and seq not in delivered],
                      gained=[seq for seq in sent if seq in delivered and seq not in before])
    return dict(input_sha256=hashes, modulus=modulus, budget_us=budget_us, delays_us=delays_us,
                service_us=service_us, total=len(rows), ideal_delivered=ideal, delivered=len(delivered),
                extra_misses=ideal - len(delivered), blackout=impact,
                delay_limits=delay_limits(rows, delays_us, service_us), ledger=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sender", type=Path)
    parser.add_argument("paths", nargs=2, type=Path)
    parser.add_argument("--delays-us", nargs=2, type=int, default=[0, 0], metavar=("FIRST", "SECOND"))
    parser.add_argument("--budget-us", type=int, required=True)
    parser.add_argument("--service-us", type=int, default=0)
    parser.add_argument("--modulus", type=int, default=65536)
    parser.add_argument("--blackout", nargs=3, metavar=("RECEIVER", "START_US", "END_US"))
    args = parser.parse_args()
    try:
        delays = {p.stem: d for p, d in zip(args.paths, args.delays_us)}
        outage = None
        if args.blackout:
            name, start, end = args.blackout
            outage = (name, int(start), int(end))
        result = replay(args.sender, args.paths, delays, args.budget_us, args.service_us,
                        args.modulus, outage)
        print(json.dumps(result, indent=2))
    except (ValueError, OSError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

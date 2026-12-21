# Multicast loss map

Which missing timing packets can a second receiver recover? In this synthetic capture, the garage and factory each miss three packets. Combined, they deliver six of seven on time. Packet **0** is absent everywhere.

![Delivery matrix across a counter wrap with a common gap at zero and one late arrival](trace.svg)

## Reproduce the investigation

Run locally with Python 3.10+ and its standard library. The tool reads saved CSVs only.

```sh
python loss.py sender.csv wall.csv garage.csv factory.csv --budget-us 100
python loss.py sender.csv wall.csv garage.csv factory.csv --budget-us 100 --at-us 600
python -m unittest -v
```

Compare the two JSON reports. At 600 µs the pit wall still lacks packet 2. At 680 µs it finally arrives, behind packet 3. The missing count falls but the deadline miss stands.

| Report | How to read it |
| --- | --- |
| `missing_ranges` | Consecutive sender positions absent at the same receivers. A range can cross zero. Shared gaps alone cannot establish the cause. |
| `receivers` | Longest uninterrupted absence per receiver, even if other receivers change. A first arrival behind the highest sender position seen so far is reordered. Further copies count only as duplicates. |
| `deadline_ranges` | Absent or late at the named receivers. Arrival exactly at the budget qualifies. |
| `redundant_pairs` | Fewest missed deadlines first, then alphabetical. Assumes instant selection of the first copy. Savings compare with the better individual receiver. |

## Use a permitted capture

Keep private inputs in the ignored `local/` folder. Record one stream on a shared microsecond clock. Use UTF-8 and the sample headers exactly. Reports include SHA-256 hashes of the input bytes.

- Supply the complete sender sequence in send order with nondecreasing `sent_us`. The default counter wraps at 65536. Use `--modulus 256` for an 8-bit counter. Split longer logs before any ID repeats and match receipts to the correct window.
- Supply 2–16 files with distinct filename stems in arrival order, with `seq,received_us`. A header-only file represents a silent receiver. No receipt may precede its send.
- Without a snapshot, assume collection finished after all deadlines. At `--at-us`, loss and pair statistics include only packets already due. Arrival diagnostics include everything received through that instant. All timestamps must be nonnegative integers.

The bundled logs are invented for this exercise. Use only recordings you have permission to analyse. [See the broader synthetic motorsport demo](https://yuki-motorsport-lab.vercel.app/).

## Can the selected pair meet the handoff deadline?

The [garage fibre study](https://github.com/YukiShinobi/f1-20261221-01-garage-fibre-map/pull/1) compares which receivers share a cable. Here we take its garage and wall pairing and ask how much delay an ordered output can afford. Run these commands on the bundled synthetic logs. The study and relay both run independently.

```sh
python relay.py sender.csv garage.csv wall.csv --budget-us 100 --delays-us 10 50 --service-us 10
python relay.py sender.csv garage.csv wall.csv --budget-us 100 --delays-us 10 51 --service-us 10
python relay.py sender.csv garage.csv wall.csv --budget-us 100 --delays-us 10 50 --service-us 10 --blackout wall 0 60
```

| Case | Delivered by deadline | Evidence in the ledger |
| --- | ---: | --- |
| Instant pair, no output cost | 6/7 | Packet 0 is absent on both paths. |
| Wall forwarding takes 50 µs | 6/7 | Packet 1 arrives at 440 µs and finishes exactly at 500 µs. |
| Wall forwarding takes 51 µs | 5/7 | Packet 1 cannot start its 10 µs write by 490 µs. |
| Wall silent from 0 to just before 60 µs, 50 µs forwarding | 5/7 | Packet 65533's second copy at 60 µs survives but finishes too late to qualify. |

**How to read the JSON.** The two forwarding delays follow the file order. The first copy ready after forwarding wins, breaking ties by filename stem. One writer serves packets in sender order. It waits until the last possible start before skipping a missing packet, and an earlier write continues uninterrupted. An exact deadline counts. Each ledger row shows the decision, waiting time and remaining slack when delivered. An unusable copy takes precedence over a busy writer in the reason codes.

**Try a transient failure.** A blackout removes arrivals on one named path in the half-open interval [start, end) before duplicate removal. Copies already in transit continue. The impact section compares sequence IDs with the uninterrupted run using the same delays and service. A dropped write can free space for a later one. The ideal comparison uses the surviving receipts with zero overhead.

**Explain the limit in an interview.** Work backwards from the last deadline and reserve space for every recoverable packet. This gives the latest safe start for each write, even when a burst leaves several packets due at once. Wherever the other path cannot meet that start, the selected path has to. The smallest remaining allowance is its maximum absolute delay. In the example the garage has no packet 1, so speeding it up cannot fix that miss.

The two limits each hold the other path fixed. Do not increase both at once based on independent limits. A negative margin shows how far the setting exceeds the bound. An impossible result means that adjusting that path alone cannot retain every ideal delivery. An unneeded path can be arbitrarily slow under those assumptions. No targets means neither path has any timely packets.

This AI-assisted offline model assumes a complete capture, nonnegative integer microseconds, constant delays, unlimited buffering and one writer. It cannot infer actual switch queues or clock drift. The shared CSV reader preserves the original snapshot interface. Run `python -m unittest -v` for 15 tests including 500 seeded burst scenarios checked against a separate, microsecond-by-microsecond simulation and exhaustive small delay sweeps.

> **Portfolio review — 28 December 2026:** The review replays ordered relay service and forwarding delays. With a 10 µs writer, changing one path from 50 to 51 µs loses a packet that otherwise meets the synthetic deadline. This isolates a forwarding bottleneck rather than testing a live network. Implementation review: [#1](https://github.com/YukiShinobi/f1-20261221-17-multicast-loss-map/pull/1). GitHub Actions passed for the reviewed heads at the time of this documentation update. Review changes are not part of the default branch until integrated.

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

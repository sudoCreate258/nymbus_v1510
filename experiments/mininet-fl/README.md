# E1: network overhead of federated-learning update patterns

Owner direction 024. A separate Compose project, not part of the app or its gate. Synthetic numpy
arrays only; no real data.

## Run

```powershell
docker compose -f experiments/mininet-fl/compose.yaml build
docker compose -f experiments/mininet-fl/compose.yaml run --rm lab --clients 4,16 --rounds 3   # appends to results/e1.csv
docker compose exec -T web python experiments/mininet-fl/summarize.py                          # results/summary.md
```

Options: `--clients 4,16,32`, `--patterns star,edge,star-q8,star-topk`, `--bw 10,50,100` (Mbit/s),
`--latency 20,100` (ms, one way client to server), `--size 1000000` (model bytes), `--rounds 3`.
`--out`, `--rejected` (default: `rejected.csv` next to `--out`), `--switch auto|linux-bridge`
(`linux-bridge` skips the Open vSwitch `modprobe`, so no OVS module is loaded on a Linux host).

## Baselines (038)

`results/e1.csv` was run on Windows under Docker Desktop's kernel (Linux bridges there too, since that
kernel has no OVS module). Grids on lazarus (native Ubuntu kernel, `--switch linux-bridge`) are a new
baseline and are **not comparable** with `e1.csv`: a new grid goes to its own `--out` and is compared only
with itself. `results/probe-test.csv` is lazarus.

## Shaping check (036)

- **Probe before each run.** After `net.start()`, `iperf3 -u -b <2.0 x bw>` (UDP, 2 s, `c0` -> `root`) must
  arrive at 0.70-1.15 x `bw` (038: shaped arrives at about 1 x, unshaped at about 2 x; the lower bound only
  catches a broken link, `check_floor.py` covers slow runs), and `ping -c 3` must show a minimum
  RTT of at least 0.9 x 2 x `latency`. UDP rather than TCP, so TCP slow start at long RTTs does not decide
  the result (037). Otherwise the run goes to
  `rejected.csv` with a `reason` (`probe: 812 Mbit/s > 110`), the net is cleaned up (`mn -c`) and the config
  retried once; a second reject leaves it out of the results CSV. Results rows get `probe_mbit` and
  `probe_rtt_ms`. The old `e1.csv` has no probe columns and is not rewritten: new runs need a new `--out`.
  Probe tests in `results/probe-test.csv`: row 1 is the earlier TCP probe (4 clients, star, 100 Mbit/s,
  20 ms: 86.4 Mbit/s, 40.1 ms); rows 2-3 are the UDP probe on the same config (95.3 Mbit/s, 40.3 ms) and on
  16 clients, star-q8, 100 Mbit/s, 100 ms (88.6 Mbit/s, 200.3 ms), sent at 1.2 x; rows 4-5 are the same two
  configs sent at 2.0 x (95.3 Mbit/s, 40.2 ms; 88.6 Mbit/s, 200.1 ms). All accepted.
- **Host kernel modules.** Mininet's `tc` (htb, netem) and the Linux bridges load kernel modules on the host;
  this is accepted for this experiment. `--switch linux-bridge` avoids loading Open vSwitch.
- **Minimum round time.** `python experiments/mininet-fl/check_floor.py` prints, per row of `e1.csv` and
  `rejected.csv`, `floor = (server_link_bytes / rounds / 2) x 8 / bw + 2 x latency`, the measured round time,
  the ratio and PASS/FAIL, and exits 1 on any FAIL in `e1.csv`. Half the bytes because tc shapes each
  direction separately and the counter holds tx + rx. It is a floor only: passing does not prove shaping
  was on, it rules out runs faster than the link allows. The good re-run (2.44 s) beat the literal
  all-bytes floor (2.70 s), so the phases overlap or tc allows bursts; why is still open.

## Setup

- Image: official `ubuntu:24.04` with `mininet`, `openvswitch-switch`, `bridge-utils`, `python3-numpy`
  from Ubuntu's packages. The container runs `--privileged` (Mininet needs network namespaces, tc and
  bridges): the one allowed exception, with no mounts but `results/`, no secrets, removed after each
  run (`--rm`).
- **Switch: Linux bridges.** The Docker Desktop kernel has no Open vSwitch module (`modprobe
  openvswitch` fails), so `fl_lab.py` falls back to Mininet's `LinuxBridge` (STP off). The column
  `switch` in the CSV records it.
- Links: `TCLink` (tc htb + netem) on every link with the given bandwidth; the one-way latency is
  split evenly over the links of a client-to-server path (2 links star, 3 links edge).
- One round: the server sends the model (float32, uncompressed) to every client in parallel, each
  client adds noise ("training") and sends its update, the server averages. Edge: clients talk to
  an aggregator per group of 4, the aggregators to the server.
- Update encodings: `none` (4 bytes/value), `q8` (8-bit linear quantisation, 1 byte/value + 8 bytes),
  `topk` (top 1% by magnitude, 8 bytes per kept value). Only updates are compressed, not the model.
- Measured per run: bytes sent by all hosts (on the wire, counted once at the sender), bytes in and
  out of the server's link, and the server's round time.

## Results (1 MB model, 4 and 16 clients)

See `results/summary.md` (table and text charts) and `results/e1.csv`. Main points:

- **Bytes:** star moves 2 x clients x model per round. 8-bit updates cut the total by about 38%,
  top-1% updates by about 49%; the uncompressed download then dominates.
- **Two-level edge:** about 25% more bytes in total (one more hop) but 4x fewer through the server's
  link. With 16 clients at 10 Mbit/s a round takes 12 s instead of 24 s (the server link is the
  bottleneck); with 4 clients (one group) the extra hop only adds time.
- **Latency:** 100 ms instead of 20 ms adds about 1-4 s per round at 100 Mbit/s (TCP needs several
  round trips per transfer); at 10 Mbit/s bandwidth dominates.
- One run (16 clients, star, 100 Mbit/s, 20 ms) first gave 0.05 s/round for 33 MB, i.e. the shaping
  was not applied; it was re-run (2.44 s) and the first row kept in `results/rejected.csv`.

Not done yet: 32 clients, 50 Mbit/s, 10 MB models.

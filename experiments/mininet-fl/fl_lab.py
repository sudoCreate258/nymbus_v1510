# SPDX-License-Identifier: AGPL-3.0-or-later
"""E1 driver: Mininet topologies, one run per configuration, CSV out (024).

Patterns:  star      all clients -> one server (FedAvg)
           edge      clients -> edge aggregator per group of 4 -> server (two-level)
           star-q8   star, updates 8-bit quantised
           star-topk star, updates top-1% sparsified
Links: every link gets the bandwidth; the one-way client-to-server latency is split evenly over the
links on that path (star: 2 links; edge: 3 links).
Measured: bytes sent by all hosts (bytes on the wire, counted once at the sender), bytes through the
server's link, and the mean round time seen by the server (model out, all updates in, averaged).
Shaping probe (036, UDP per 037, rates per 038): before the FL nodes start, iperf3 UDP at 2.0 x bw (2 s,
c0 -> root) must arrive at 0.70-1.15 x bw, and ping (3, c0 -> root) must show an RTT of at least 0.9 x 2 x latency; otherwise the run is written to
rejected.csv with the reason, the net is cleaned up (mn -c) and the config retried once. A second reject
leaves the config out of the results CSV.
"""
import argparse
import csv
import json
import os
import re
import subprocess
import time

from mininet.link import TCLink
from mininet.log import setLogLevel
from mininet.net import Mininet
from mininet.node import OVSSwitch
from mininet.nodelib import LinuxBridge
from mininet.topo import Topo

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = os.path.join(HERE, "fl_node.py")
GROUP = 4


class FLTopo(Topo):
    def build(self, clients, pattern, bw, latency_ms):
        hops = 3 if pattern == "edge" else 2
        link = {"bw": bw, "delay": f"{latency_ms / hops:.1f}ms"}
        core = self.addSwitch("s0")
        self.addLink(self.addHost("root"), core, **link)
        if pattern != "edge":
            for i in range(clients):
                self.addLink(self.addHost(f"c{i}"), core, **link)
            return
        for g in range(clients // GROUP):
            sw = self.addSwitch(f"s{g + 1}")
            self.addLink(sw, core, **link)
            self.addLink(self.addHost(f"e{g}"), sw, **link)  # edge aggregator next to its clients
            for i in range(GROUP):
                self.addLink(self.addHost(f"c{g * GROUP + i}"), sw, **link)


def tx_bytes(host):
    return sum(int(host.cmd(f"cat /sys/class/net/{i}/statistics/tx_bytes").strip() or 0)
               for i in host.intfNames() if i != "lo")


class ProbeReject(Exception):
    def __init__(self, reason, mbit, rtt_ms):
        super().__init__(reason)
        self.reason, self.mbit, self.rtt_ms = reason, mbit, rtt_ms


def probe(net, bw, latency_ms):
    """iperf3 UDP received rate and ping RTT c0 -> root; raises ProbeReject unless both match the shaping.
    UDP is sent at 2.0 x bw so the shaper, not TCP slow start, decides the received rate: shaped arrives at
    about 1 x bw, unshaped at about 2 x. The lower bound only catches a broken link; check_floor.py covers
    slow runs."""
    root, c0 = net.get("root"), net.get("c0")
    root.cmd("iperf3 -s -1 -D")
    time.sleep(0.5)
    out = c0.cmd(f"iperf3 -c {root.IP()} -u -b {2.0 * bw:g}M -t 2 -J")
    root.cmd("pkill -f 'iperf3 -s' || true")  # only left over if the client failed
    try:
        mbit = json.loads(out)["end"]["sum_received"]["bits_per_second"] / 1e6
    except (ValueError, KeyError) as exc:
        raise ProbeReject(f"probe: iperf3 gave no result ({type(exc).__name__})", None, None)
    m = re.search(r"= ([\d.]+)/([\d.]+)/", c0.cmd(f"ping -c 3 {root.IP()}"))
    rtt_ms = float(m.group(1)) if m else None  # min RTT: the strict choice for a lower bound
    mbit, rtt_ms = round(mbit, 1), (round(rtt_ms, 1) if rtt_ms is not None else None)
    if mbit > 1.15 * bw:
        raise ProbeReject(f"probe: {mbit:.0f} Mbit/s > {1.15 * bw:.0f}", mbit, rtt_ms)
    if mbit < 0.70 * bw:
        raise ProbeReject(f"probe: {mbit:.0f} Mbit/s < {0.70 * bw:.0f}", mbit, rtt_ms)
    if rtt_ms is None:
        raise ProbeReject("probe: ping gave no RTT", mbit, rtt_ms)
    if rtt_ms < 0.9 * 2 * latency_ms:
        raise ProbeReject(f"probe: RTT {rtt_ms:.1f} ms < {0.9 * 2 * latency_ms:.1f}", mbit, rtt_ms)
    return mbit, rtt_ms


def run_one(switch, clients, pattern, bw, latency_ms, size, rounds):
    net = Mininet(topo=FLTopo(clients, pattern, bw, latency_ms), link=TCLink, switch=switch, controller=None,
                  autoSetMacs=True)
    net.start()
    try:
        probe_mbit, probe_rtt_ms = probe(net, bw, latency_ms)
        root, scheme = net.get("root"), {"star-q8": "q8", "star-topk": "topk"}.get(pattern, "none")
        hosts = [h for h in net.hosts]
        before = {h.name: tx_bytes(h) for h in hosts}
        root_before = tx_bytes(root) + int(root.cmd(
            f"cat /sys/class/net/{root.intfNames()[0]}/statistics/rx_bytes").strip())
        procs = []
        if pattern == "edge":
            groups = clients // GROUP
            server = root.popen(["python3", NODE, "server", "--listen", "9000", "--clients", str(groups),
                                 "--rounds", str(rounds), "--size", str(size)])
            for g in range(groups):
                e = net.get(f"e{g}")
                procs.append(e.popen(["python3", NODE, "server", "--listen", "9001", "--clients", str(GROUP),
                                      "--rounds", str(rounds), "--size", str(size), "--scheme", scheme,
                                      "--upstream", f"{root.IP()}:9000"]))
                for i in range(GROUP):
                    c = net.get(f"c{g * GROUP + i}")
                    procs.append(c.popen(["python3", NODE, "client", "--server", f"{e.IP()}:9001", "--rounds",
                                          str(rounds), "--scheme", scheme, "--seed", str(g * GROUP + i)]))
        else:
            server = root.popen(["python3", NODE, "server", "--listen", "9000", "--clients", str(clients),
                                 "--rounds", str(rounds), "--size", str(size)])
            for i in range(clients):
                procs.append(net.get(f"c{i}").popen(["python3", NODE, "client", "--server", f"{root.IP()}:9000",
                                                     "--rounds", str(rounds), "--scheme", scheme, "--seed", str(i)]))
        out, _ = server.communicate(timeout=3600)
        for p in procs:
            p.wait(timeout=600)
        result = json.loads(out.decode().strip().splitlines()[-1])
        wire = sum(tx_bytes(h) - before[h.name] for h in hosts)
        root_after = tx_bytes(root) + int(root.cmd(
            f"cat /sys/class/net/{root.intfNames()[0]}/statistics/rx_bytes").strip())
        times = result["round_seconds"]
        return {"bytes_on_wire": wire, "server_link_bytes": root_after - root_before,
                "round_s_mean": sum(times) / len(times), "round_s_max": max(times),
                "probe_mbit": probe_mbit, "probe_rtt_ms": probe_rtt_ms}
    finally:
        net.stop()


def pick_switch(choice="auto"):
    """Kernel Open vSwitch if the Docker Desktop kernel has the module, else Linux bridges.
    --switch linux-bridge skips the modprobe (no kernel module is loaded on the host for OVS)."""
    if choice == "linux-bridge":
        return (lambda name, **kw: LinuxBridge(name, stp=False, **kw)), "linux-bridge"
    ok = subprocess.run(["modprobe", "openvswitch"], capture_output=True).returncode == 0 or \
        os.path.isdir("/sys/module/openvswitch")
    if ok:
        return (lambda name, **kw: OVSSwitch(name, failMode="standalone", **kw)), "ovs-kernel"
    return (lambda name, **kw: LinuxBridge(name, stp=False, **kw)), "linux-bridge"


def write_rejected(path, config, rej):
    """Append to rejected.csv (no header; columns as check_floor.REJECTED_FIELDS, empty FL results)."""
    with open(path, "a", newline="") as fh:
        csv.writer(fh).writerow([config["switch"], config["clients"], config["pattern"], config["bw_mbit"],
                                 config["latency_ms"], config["model_bytes"], config["rounds"], "", "", "", "",
                                 "" if rej.mbit is None else rej.mbit, "" if rej.rtt_ms is None else rej.rtt_ms,
                                 rej.reason])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--clients", default="4,16")
    p.add_argument("--patterns", default="star,edge,star-q8,star-topk")
    p.add_argument("--bw", default="10,100")
    p.add_argument("--latency", default="20,100")
    p.add_argument("--size", type=int, default=1_000_000)
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--out", default="/results/e1.csv")
    p.add_argument("--rejected", default=None, help="default: rejected.csv next to --out")
    p.add_argument("--switch", choices=["auto", "linux-bridge"], default="auto")
    a = p.parse_args()
    setLogLevel("warning")
    switch, switch_name = pick_switch(a.switch)
    rejected_path = a.rejected or os.path.join(os.path.dirname(a.out), "rejected.csv")
    fields = ["switch", "clients", "pattern", "bw_mbit", "latency_ms", "model_bytes", "rounds", "bytes_on_wire",
              "server_link_bytes", "round_s_mean", "round_s_max", "probe_mbit", "probe_rtt_ms"]
    new = not os.path.exists(a.out)
    if not new:
        with open(a.out, newline="") as fh:
            header = next(csv.reader(fh), [])
        if header != fields:
            raise SystemExit(f"{a.out} has the old columns (no probe_mbit/probe_rtt_ms); "
                             "recorded results are not rewritten, use a new --out")
    with open(a.out, "a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        if new:
            w.writeheader()
        for clients in map(int, a.clients.split(",")):
            for pattern in a.patterns.split(","):
                for bw in map(int, a.bw.split(",")):
                    for latency in map(int, a.latency.split(",")):
                        t0 = time.time()
                        config = {"switch": switch_name, "clients": clients, "pattern": pattern, "bw_mbit": bw,
                                  "latency_ms": latency, "model_bytes": a.size, "rounds": a.rounds}
                        r = None
                        for attempt in (1, 2):
                            try:
                                r = run_one(switch, clients, pattern, bw, latency, a.size, a.rounds)
                                break
                            except ProbeReject as rej:
                                write_rejected(rejected_path, config, rej)
                                subprocess.run(["mn", "-c"], capture_output=True)
                                print(f"{clients:>3} {pattern:<9} {bw:>3} Mbit {latency:>3} ms: REJECTED "
                                      f"(attempt {attempt}): {rej.reason}", flush=True)
                        if r is None:
                            print(f"{clients:>3} {pattern:<9} {bw:>3} Mbit {latency:>3} ms: left out of "
                                  f"{a.out} after two probe rejects", flush=True)
                            continue
                        row = {**config, **r}
                        w.writerow(row)
                        fh.flush()
                        print(f"{clients:>3} {pattern:<9} {bw:>3} Mbit {latency:>3} ms: "
                              f"{r['round_s_mean']:.2f} s/round, {r['bytes_on_wire'] / 1e6:.1f} MB "
                              f"({time.time() - t0:.0f} s)", flush=True)


if __name__ == "__main__":
    main()

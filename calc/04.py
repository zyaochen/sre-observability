#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-04: eBPF Zero-Code Telemetry, RingBuf Sizing & CPU Budget Gate.

Covers three quantitative models cited in book/04-ebpf-zero-code-telemetry.md:
  1. Per-CPU `PERF_EVENT_ARRAY` memory multiplication (128 cores * 4 MiB = 512 MiB) vs
     shared single-ring `BPF_MAP_TYPE_RINGBUF` (16 MiB -> 96.9% reduction).
  2. `BPF_MAP_TYPE_RINGBUF` zero-drop power-of-two capacity across 4 microburst tiers
     (300k, 500k, 800k, 1500k events/s; 200k drain; 200 ms burst; 256 B + 8 B kernel header ->
     8, 16, 32, 128 MiB) and the 64 MiB under-provisioning trap when omitting the 8 B header.
  3. 8-vCPU host CPU overhead across 10k..400k RPS for Syscall Tracepoint (150 ns/req),
     TLS uprobe 256 B (2.0 us/req -> 80k RPS ceiling at 2.0% gate), and TLS uprobe 16 KiB (5.6 us/req).

Standard library only. Run directly:
  python3 calc/04.py
  python3 calc/04.py --selftest
  python3 calc/04.py --json
"""

from __future__ import annotations

import json
import math
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Per-CPU PERF_EVENT_ARRAY vs Shared BPF_MAP_TYPE_RINGBUF Memory
# ---------------------------------------------------------------------------


def model1_perf_vs_ringbuf() -> Dict[str, object]:
    cores = 128
    per_cpu_mib = 4.0
    perf_total_mib = cores * per_cpu_mib
    ringbuf_mib = 16.0
    reduction_pct = (1.0 - ringbuf_mib / perf_total_mib) * 100.0
    return {
        "cores": cores,
        "perf_per_cpu_mib": per_cpu_mib,
        "perf_total_mib": perf_total_mib,
        "ringbuf_shared_mib": ringbuf_mib,
        "memory_reduction_pct": reduction_pct,
    }


# ---------------------------------------------------------------------------
# Model 2: BPF_MAP_TYPE_RINGBUF Zero-Drop Power-of-Two Capacity
# ---------------------------------------------------------------------------


def ringbuf_calc(
    burst_s: float,
    drain_s: float,
    burst_ms: float,
    event_bytes: int,
    header_bytes: int = 8,
) -> Dict[str, object]:
    net_rate = max(0.0, burst_s - drain_s)
    backlog_events = net_rate * (burst_ms / 1000.0)
    record_bytes = math.ceil((event_bytes + header_bytes) / 8) * 8
    raw_bytes = backlog_events * record_bytes
    target = max(4096, math.ceil(raw_bytes))
    pow2_bytes = 1 << (target - 1).bit_length()
    mib = 1024.0**2
    return {
        "burst_events_s": burst_s,
        "drain_events_s": drain_s,
        "burst_ms": burst_ms,
        "record_bytes": record_bytes,
        "backlog_events": backlog_events,
        "raw_mib": raw_bytes / mib,
        "pow2_ring_mib": pow2_bytes / mib,
    }


def model2_ringbuf_tiers() -> Dict[str, object]:
    rows = [
        ringbuf_calc(burst, 200_000.0, 200.0, 256, 8)
        for burst in [300_000.0, 500_000.0, 800_000.0, 1_500_000.0]
    ]
    omit_header_1500k = ringbuf_calc(1_500_000.0, 200_000.0, 200.0, 256, 0)
    return {"rows": rows, "omit_header_1500k_trap": omit_header_1500k}


# ---------------------------------------------------------------------------
# Model 3: 8-vCPU Node CPU Overhead & 2.0% Budget Gate
# ---------------------------------------------------------------------------


def model3_cpu_budget_gate() -> Dict[str, object]:
    vcpus = 8
    budget_pct = 2.0
    probes = [
        ("tracepoint_150ns", 150.0),
        ("tls_uprobe_256B_2000ns", 2000.0),
        ("tls_uprobe_16KiB_5600ns", 5600.0),
    ]
    rps_points = [10_000, 50_000, 100_000, 200_000, 400_000]
    table = []
    for name, ns_per_req in probes:
        crit_rps = ((budget_pct / 100.0) * vcpus * 1e9) / ns_per_req
        pcts = {
            f"{rps // 1000}k": (rps * ns_per_req) / (vcpus * 1e9) * 100.0
            for rps in rps_points
        }
        table.append(
            {
                "probe": name,
                "ns_per_req": ns_per_req,
                "crit_rps_at_2pct": crit_rps,
                "cpu_pct_by_rps": pcts,
            }
        )
    return {"vcpus": vcpus, "budget_pct": budget_pct, "probes": table}


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-04",
        "model1_perf_vs_ringbuf": model1_perf_vs_ringbuf(),
        "model2_ringbuf_tiers": model2_ringbuf_tiers(),
        "model3_cpu_budget_gate": model3_cpu_budget_gate(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_perf_vs_ringbuf"]
    print("=== MODEL 1: 128-Core PERF_EVENT_ARRAY vs Shared BPF_MAP_TYPE_RINGBUF ===")
    print(
        f"  PERF={m1['cores']}x{m1['perf_per_cpu_mib']:.0f} MiB = {m1['perf_total_mib']:.0f} MiB vs "
        f"RingBuf={m1['ringbuf_shared_mib']:.0f} MiB (saving {m1['memory_reduction_pct']:.1f}%)"
    )

    m2 = data["model2_ringbuf_tiers"]
    print("\n=== MODEL 2: RingBuf Zero-Drop Sizing (drain=200k/s, 200 ms burst, 256 B + 8 B hdr) ===")
    for r in m2["rows"]:
        print(
            f"  burst={r['burst_events_s']:9,.0f}/s | backlog={r['backlog_events']:7,.0f} | "
            f"raw={r['raw_mib']:6.2f} MiB | pow2={r['pow2_ring_mib']:6.2f} MiB"
        )
    trap = m2["omit_header_1500k_trap"]
    print(
        f"  header-omission trap @ 1.5M/s: raw={trap['raw_mib']:.2f} MiB -> wrongly picks {trap['pow2_ring_mib']:.0f} MiB (< 65.46 MiB!)"
    )

    m3 = data["model3_cpu_budget_gate"]
    print(f"\n=== MODEL 3: {m3['vcpus']}-vCPU Node CPU Overhead & {m3['budget_pct']:.1f}% Budget Gate ===")
    for p in m3["probes"]:
        pts = ", ".join(f"{k}={v:.2f}%" for k, v in p["cpu_pct_by_rps"].items())
        print(
            f"  {p['probe']:24s} | crit@2%={p['crit_rps_at_2pct']:10,.0f} RPS | {pts}"
        )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_perf_vs_ringbuf"]
    assert m1["perf_total_mib"] == 512.0
    assert abs(m1["memory_reduction_pct"] - 96.875) < 1e-6

    rows = data["model2_ringbuf_tiers"]["rows"]
    assert [int(r["backlog_events"]) for r in rows] == [20_000, 60_000, 120_000, 260_000]
    assert [r["pow2_ring_mib"] for r in rows] == [8.0, 16.0, 32.0, 128.0]
    assert abs(rows[0]["raw_mib"] - 5.0354) < 0.01
    assert abs(rows[1]["raw_mib"] - 15.1062) < 0.01
    assert abs(rows[2]["raw_mib"] - 30.2124) < 0.01
    assert abs(rows[3]["raw_mib"] - 65.4602) < 0.01
    assert data["model2_ringbuf_tiers"]["omit_header_1500k_trap"]["pow2_ring_mib"] == 64.0

    probes = data["model3_cpu_budget_gate"]["probes"]
    tp, u256, u16k = probes
    assert abs(tp["cpu_pct_by_rps"]["400k"] - 0.75) < 1e-9
    assert abs(u256["crit_rps_at_2pct"] - 80_000.0) < 1e-9
    assert abs(u256["cpu_pct_by_rps"]["100k"] - 2.50) < 1e-9
    assert abs(u256["cpu_pct_by_rps"]["400k"] - 10.0) < 1e-9
    assert abs(u16k["cpu_pct_by_rps"]["50k"] - 3.50) < 1e-9
    assert abs(u16k["cpu_pct_by_rps"]["400k"] - 28.0) < 1e-9

    print("calc/04.py selftest: ALL PASS")


def main(argv: List[str]) -> int:
    if "--selftest" in argv:
        selftest()
        return 0
    data = compute_all()
    if "--json" in argv:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print_report(data)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

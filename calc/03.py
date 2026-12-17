#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-03: OTel Collector Pipeline, Memory Watermarks, Disk WAL & Retry Storms.

Covers four quantitative models cited in book/03-collector-pipeline-backpressure.md:
  1. Collector steady-state heap budget (`collector_mem`: 100k spans/s, 1500 B, 2 s batch + 10 s tail,
     1.25x GC -> 2145.8 MiB vs stateless 357.6 MiB) and 4-tier watermark ladder for 4096 MiB & 512 MiB pods.
  2. Batch sizing vs ZSTD compression trade-off (512, 2048, 8192, 32768 spans -> 0.73..46.88 MiB),
     gRPC 4 MiB default recv ceiling, and default in-memory queue exhaustion (~82 s).
  3. Local `file_storage` WAL disk outage buffer & catch-up drain (`wal_disk`: 50 GiB, 20 & 40 MiB/s,
     uncompressed C=1, k_replay=2.5 -> 0.71 h / 0.47 h; 30 min outage = 35.16 GiB, drain 20.0 min).
  4. Consistent-hashing scale-out remap (5 -> 6 pods = 16.7%) and 500-agent retry storm amplification
     (10k steady -> 65k fixed 5 s -> 180k tight loop 18x -> 13.5k jittered +35%).

Standard library only. Run directly:
  python3 calc/03.py
  python3 calc/03.py --selftest
  python3 calc/03.py --json
"""

from __future__ import annotations

import json
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Collector Memory Budget & Four-Tier Watermark Ladder
# ---------------------------------------------------------------------------


def model1_collector_memory() -> Dict[str, object]:
    mib = 1024.0**2
    rate = 100_000.0
    span_b = 1500.0
    batch_s = 2.0
    gc_mult = 1.25

    batch_mib = (rate * batch_s * span_b) / mib
    tail_mib = (rate * 10.0 * span_b) / mib
    stateful_rec_mib = (batch_mib + tail_mib) * gc_mult
    stateless_rec_mib = batch_mib * gc_mult

    # 4096 MiB Gateway 4-tier ladder
    gw_max = 4096.0
    gw_gomemlimit = 3276.0  # ~80%
    gw_hard = 3072.0  # 75%
    gw_spike = 614.0  # ~15%
    gw_soft = gw_hard - gw_spike  # 2458 MiB (60%)
    gw_offheap = gw_max - gw_gomemlimit  # 820 MiB (20%)

    # 512 MiB DaemonSet Agent ladder
    ag_max = 512.0
    ag_gomemlimit = 409.0
    ag_hard = 384.0
    ag_spike = 96.0
    ag_soft = ag_hard - ag_spike

    return {
        "batch_mib": batch_mib,
        "tail_mib": tail_mib,
        "stateful_rec_mib": stateful_rec_mib,
        "stateful_share_pct": (stateful_rec_mib / gw_max) * 100.0,
        "stateless_rec_mib": stateless_rec_mib,
        "gateway_4096": {
            "memory_max_mib": gw_max,
            "gomemlimit_mib": gw_gomemlimit,
            "limit_mib": gw_hard,
            "spike_limit_mib": gw_spike,
            "soft_limit_mib": gw_soft,
            "offheap_headroom_mib": gw_offheap,
        },
        "agent_512": {
            "memory_max_mib": ag_max,
            "gomemlimit_mib": ag_gomemlimit,
            "limit_mib": ag_hard,
            "spike_limit_mib": ag_spike,
            "soft_limit_mib": ag_soft,
        },
    }


# ---------------------------------------------------------------------------
# Model 2: Batch Size vs ZSTD Compression & In-Memory Queue Exhaustion
# ---------------------------------------------------------------------------


def model2_batch_and_memqueue() -> Dict[str, object]:
    mib = 1024.0**2
    span_b = 1500.0
    rows = []
    for batch_spans, timeout_ms, zstd_ratio in [
        (512, 50, 1.8),
        (2048, 200, 3.2),
        (8192, 200, 4.0),
        (32768, 2000, 4.6),
    ]:
        raw_mib = (batch_spans * span_b) / mib
        comp_mib = raw_mib / zstd_ratio
        rows.append(
            {
                "batch_spans": batch_spans,
                "timeout_ms": timeout_ms,
                "raw_mib": raw_mib,
                "zstd_ratio": zstd_ratio,
                "est_compressed_mib": comp_mib,
                "exceeds_grpc_4mib": comp_mib > 4.0,
            }
        )

    # Default exporter memory queue: 1000 batches @ 8192 spans, 100k spans/s
    batches_per_s = 100_000.0 / 8192.0
    mem_queue_exhaust_s = 1000.0 / batches_per_s
    return {
        "rows": rows,
        "batches_per_s_at_100k": batches_per_s,
        "default_mem_queue_exhaust_s": mem_queue_exhaust_s,
    }


# ---------------------------------------------------------------------------
# Model 3: Local Disk WAL (`file_storage`) Outage Buffer & Catch-Up Drain
# ---------------------------------------------------------------------------


def model3_wal_disk() -> Dict[str, object]:
    disk_gib = 50.0
    comp_ratio = 1.0  # bbolt persistent queue stores raw protobuf
    replay_mult = 2.5
    rows = []
    for raw_mib_s in [20.0, 40.0]:
        disk_mib_s = raw_mib_s / comp_ratio
        buf_h = (disk_gib * 1024.0) / (disk_mib_s * 3600.0)
        drain_h = buf_h / (replay_mult - 1.0)
        rows.append(
            {
                "raw_mib_s": raw_mib_s,
                "disk_write_mib_s": disk_mib_s,
                "outage_buffer_h": buf_h,
                "outage_buffer_min": buf_h * 60.0,
                "full_drain_h": drain_h,
            }
        )

    # 30-min backend outage at 20 MiB/s
    outage_min = 30.0
    outage_30m_gib = (20.0 * outage_min * 60.0) / 1024.0
    outage_30m_drain_min = outage_min / (replay_mult - 1.0)
    return {
        "disk_gib": disk_gib,
        "replay_mult": replay_mult,
        "rows": rows,
        "outage_30m_gib": outage_30m_gib,
        "outage_30m_drain_min": outage_30m_drain_min,
        "outage_30m_zero_at_min": outage_min + outage_30m_drain_min,
    }


# ---------------------------------------------------------------------------
# Model 4: Consistent-Hashing Remap & Retry Storm Amplification
# ---------------------------------------------------------------------------


def model4_routing_and_retry_storm() -> Dict[str, object]:
    # Scale-out from 5 to 6 stateful gateways on consistent hash ring
    old_n, new_n = 5, 6
    remapped_pct = (1.0 / new_n) * 100.0
    sticky_pct = 100.0 - remapped_pct

    # 500 node agents * 20 req/s steady baseline = 10,000 req/s
    agents = 500
    steady_per_agent = 20.0
    steady_rps = agents * steady_per_agent
    scenarios = [
        ("steady_baseline", steady_rps),
        ("fixed_5s_no_jitter", 65_000.0),
        ("10_consumers_tight_loop", agents * 360.0),
        ("exp_backoff_jitter_0.5", 13_500.0),
    ]
    retry_rows = [
        {
            "scenario": name,
            "total_rps": rps,
            "multiplier": rps / steady_rps,
            "extra_pct": ((rps - steady_rps) / steady_rps) * 100.0,
        }
        for name, rps in scenarios
    ]
    return {
        "scale_from": old_n,
        "scale_to": new_n,
        "remapped_pct": remapped_pct,
        "sticky_pct": sticky_pct,
        "steady_rps": steady_rps,
        "retry_rows": retry_rows,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-03",
        "model1_collector_memory": model1_collector_memory(),
        "model2_batch_and_memqueue": model2_batch_and_memqueue(),
        "model3_wal_disk": model3_wal_disk(),
        "model4_routing_and_retry_storm": model4_routing_and_retry_storm(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_collector_memory"]
    gw = m1["gateway_4096"]
    print("=== MODEL 1: Collector Memory Budget & Four-Tier Watermarks ===")
    print(
        f"  stateful: batch={m1['batch_mib']:.1f} MiB + tail={m1['tail_mib']:.1f} MiB -> "
        f"rec={m1['stateful_rec_mib']:.1f} MiB ({m1['stateful_share_pct']:.1f}% of 4096 MiB) | "
        f"stateless={m1['stateless_rec_mib']:.1f} MiB"
    )
    print(
        f"  4096 MiB ladder: soft={gw['soft_limit_mib']:.0f} < hard={gw['limit_mib']:.0f} < "
        f"GOMEMLIMIT={gw['gomemlimit_mib']:.0f} < max={gw['memory_max_mib']:.0f} MiB (off-heap {gw['offheap_headroom_mib']:.0f} MiB)"
    )

    m2 = data["model2_batch_and_memqueue"]
    print("\n=== MODEL 2: Batch Sizing vs ZSTD & Default Memory Queue ===")
    for r in m2["rows"]:
        print(
            f"  batch={r['batch_spans']:5d} ({r['timeout_ms']:4d} ms) | raw={r['raw_mib']:5.2f} MiB | "
            f"ZSTD {r['zstd_ratio']:.1f}:1 -> {r['est_compressed_mib']:5.2f} MiB (>{'4MiB!' if r['exceeds_grpc_4mib'] else 'ok'})"
        )
    print(
        f"  default 1000-batch mem queue @ 100k spans/s ({m2['batches_per_s_at_100k']:.2f} batches/s) "
        f"exhausts in {m2['default_mem_queue_exhaust_s']:.2f} s"
    )

    m3 = data["model3_wal_disk"]
    print("\n=== MODEL 3: 50 GiB Local WAL Disk Buffer & Catch-Up Drain (C=1, k=2.5x) ===")
    for r in m3["rows"]:
        print(
            f"  in={r['raw_mib_s']:4.1f} MiB/s | buffer={r['outage_buffer_h']:.2f} h ({r['outage_buffer_min']:.1f} min) | "
            f"full drain={r['full_drain_h']:.2f} h"
        )
    print(
        f"  30 min outage @ 20 MiB/s: stored={m3['outage_30m_gib']:.2f} GiB | "
        f"drain={m3['outage_30m_drain_min']:.1f} min (zero at t={m3['outage_30m_zero_at_min']:.0f} min)"
    )

    m4 = data["model4_routing_and_retry_storm"]
    print("\n=== MODEL 4: Consistent-Hash Remap & Retry Storm Amplification ===")
    print(
        f"  scale {m4['scale_from']}->{m4['scale_to']} gateways: remapped={m4['remapped_pct']:.1f}%, sticky={m4['sticky_pct']:.1f}%"
    )
    for r in m4["retry_rows"]:
        print(
            f"  {r['scenario']:26s} | {r['total_rps']:9,.0f} req/s | {r['multiplier']:4.1f}x ({r['extra_pct']:+5.1f}%)"
        )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_collector_memory"]
    assert abs(m1["batch_mib"] - 286.1023) < 0.05
    assert abs(m1["tail_mib"] - 1430.5115) < 0.05
    assert abs(m1["stateful_rec_mib"] - 2145.7672) < 0.05
    assert abs(m1["stateless_rec_mib"] - 357.6279) < 0.05
    assert m1["gateway_4096"]["soft_limit_mib"] == 2458.0
    assert m1["gateway_4096"]["offheap_headroom_mib"] == 820.0

    m2 = data["model2_batch_and_memqueue"]
    assert abs(m2["rows"][0]["raw_mib"] - 0.7324) < 0.01
    assert abs(m2["rows"][1]["raw_mib"] - 2.9297) < 0.01
    assert abs(m2["rows"][2]["raw_mib"] - 11.71875) < 0.01
    assert abs(m2["rows"][3]["raw_mib"] - 46.875) < 0.01
    assert m2["rows"][3]["exceeds_grpc_4mib"] is True
    assert abs(m2["default_mem_queue_exhaust_s"] - 81.92) < 0.05

    m3 = data["model3_wal_disk"]
    assert abs(m3["rows"][0]["outage_buffer_h"] - 0.7111) < 0.01
    assert abs(m3["rows"][0]["full_drain_h"] - 0.4741) < 0.01
    assert abs(m3["rows"][1]["outage_buffer_h"] - 0.3556) < 0.01
    assert abs(m3["rows"][1]["full_drain_h"] - 0.2370) < 0.01
    assert abs(m3["outage_30m_gib"] - 35.15625) < 0.01
    assert abs(m3["outage_30m_drain_min"] - 20.0) < 1e-9

    m4 = data["model4_routing_and_retry_storm"]
    assert abs(m4["remapped_pct"] - 16.6667) < 0.05
    assert m4["retry_rows"][1]["multiplier"] == 6.5
    assert m4["retry_rows"][2]["multiplier"] == 18.0
    assert abs(m4["retry_rows"][3]["extra_pct"] - 35.0) < 1e-9

    print("calc/03.py selftest: ALL PASS")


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

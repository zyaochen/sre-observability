#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-02: OpenTelemetry SDK, W3C TraceContext/Baggage & Bounded Queues.

Covers four quantitative models cited in book/02-otel-sdk-context.md:
  1. W3C `traceparent` fixed 55 B wire layout & Baggage fanout bandwidth amplification
     at 10,000 QPS across F = 1, 10, 50, 120 internal RPCs (55 B vs 2048 B).
  2. BatchSpanProcessor bounded ring-buffer fill time (Q=2048 -> 512 ms at 4000 spans/s),
     single-worker serial drain ceiling (250 ms cross-region RTT -> 48.8% drop vs 2 ms local),
     and expanded queue memory footprint (Q=16384 * 1536 B = 24.0 MiB).
  3. Messaging batch fan-in (`100` messages): single-Parent loss ratio (99%) vs Span Links
     and default `maxNumberOfLinks = 128` boundary.
  4. K8s JVM auto-instrumentation off-heap memory headroom (`memory.limits = 1024 MiB`,
     `-Xmx = 768 MiB`, +190 MiB agent overhead vs >= +300 MiB safe margin).

Standard library only. Run directly:
  python3 calc/02.py
  python3 calc/02.py --selftest
  python3 calc/02.py --json
"""

from __future__ import annotations

import json
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: W3C traceparent Length & Baggage Fanout Bandwidth Amplification
# ---------------------------------------------------------------------------


def model1_wire_and_baggage_fanout() -> Dict[str, object]:
    # 00-<32 hex trace-id>-<16 hex parent-id>-<2 hex flags>
    traceparent_bytes = 2 + 1 + 32 + 1 + 16 + 1 + 2
    baggage_bytes = 2048
    ingress_qps = 10_000.0
    rows = []
    for fanout in [1, 10, 50, 120]:
        tp_mb_s = (ingress_qps * fanout * traceparent_bytes) / 1e6
        bg_mb_s = (ingress_qps * fanout * baggage_bytes) / 1e6
        bg_gbps = (bg_mb_s * 8.0) / 1000.0
        rows.append(
            {
                "fanout": fanout,
                "traceparent_mb_s": tp_mb_s,
                "baggage_mb_s": bg_mb_s,
                "baggage_gbps": bg_gbps,
                "amplification_vs_tp": baggage_bytes / traceparent_bytes,
            }
        )
    return {
        "traceparent_bytes": traceparent_bytes,
        "baggage_bytes": baggage_bytes,
        "nginx_single_header_kib": 8,
        "envoy_total_headers_kib": 60,
        "ingress_qps": ingress_qps,
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# Model 2: BatchSpanProcessor Bounded Queue Fill, Drain & Memory Budget
# ---------------------------------------------------------------------------


def model2_bsp_queue_and_drain() -> Dict[str, object]:
    qps = 800.0
    spans_per_req = 5
    span_rate = qps * spans_per_req  # 4,000 spans/s
    span_bytes = 1536  # 1.5 KiB

    default_q = 2048
    default_b = 512
    default_fill_s = default_q / span_rate

    # Cross-region RTT = 250 ms vs local DaemonSet RTT = 2 ms
    remote_rtt_s = 0.250
    local_rtt_s = 0.002
    remote_drain_max = default_b / remote_rtt_s
    remote_drop_pct = max(0.0, (span_rate - remote_drain_max) / span_rate) * 100.0
    local_drain_max = default_b / local_rtt_s

    # Expanded production queue: Q=16384, B=2048
    tuned_q = 16384
    tuned_b = 2048
    tuned_fill_s = tuned_q / span_rate
    tuned_mem_mib = (tuned_q * span_bytes) / (1024.0**2)

    return {
        "span_rate_per_s": span_rate,
        "default_queue_size": default_q,
        "default_fill_s": default_fill_s,
        "default_fill_ms": default_fill_s * 1000.0,
        "remote_rtt_ms": remote_rtt_s * 1000.0,
        "remote_drain_max_spans_s": remote_drain_max,
        "remote_steady_drop_pct": remote_drop_pct,
        "local_rtt_ms": local_rtt_s * 1000.0,
        "local_drain_max_spans_s": local_drain_max,
        "tuned_queue_size": tuned_q,
        "tuned_batch_size": tuned_b,
        "tuned_fill_s": tuned_fill_s,
        "tuned_mem_mib": tuned_mem_mib,
    }


# ---------------------------------------------------------------------------
# Model 3: Messaging Batch Fan-in (Span Links vs Single Parent)
# ---------------------------------------------------------------------------


def model3_messaging_span_links() -> Dict[str, object]:
    default_link_limit = 128
    rows = []
    for batch_msgs in [10, 100, 200]:
        single_parent_lost = batch_msgs - 1
        single_parent_lost_pct = (single_parent_lost / batch_msgs) * 100.0
        links_kept_default = min(batch_msgs, default_link_limit)
        links_dropped_default = max(0, batch_msgs - default_link_limit)
        rows.append(
            {
                "batch_msgs": batch_msgs,
                "single_parent_lost": single_parent_lost,
                "single_parent_lost_pct": single_parent_lost_pct,
                "links_kept_default_128": links_kept_default,
                "links_dropped_default_128": links_dropped_default,
            }
        )
    return {"default_link_limit": default_link_limit, "rows": rows}


# ---------------------------------------------------------------------------
# Model 4: K8s JVM Auto-Instrumentation Off-Heap Headroom
# ---------------------------------------------------------------------------


def model4_jvm_auto_inject_headroom() -> Dict[str, object]:
    xmx_mib = 768.0
    old_limit_mib = 1024.0
    old_offheap_mib = old_limit_mib - xmx_mib
    agent_overhead_mib = 190.0
    base_offheap_mib = 110.0  # JVM metaspace + thread stacks + direct buffers
    total_with_agent_mib = xmx_mib + base_offheap_mib + agent_overhead_mib
    recommended_offheap_margin_mib = 300.0
    recommended_limit_mib = xmx_mib + recommended_offheap_margin_mib

    return {
        "xmx_mib": xmx_mib,
        "old_limit_mib": old_limit_mib,
        "old_offheap_mib": old_offheap_mib,
        "agent_overhead_mib": agent_overhead_mib,
        "total_with_agent_mib": total_with_agent_mib,
        "oom_exceeded_mib": total_with_agent_mib - old_limit_mib,
        "recommended_offheap_margin_mib": recommended_offheap_margin_mib,
        "recommended_limit_mib": recommended_limit_mib,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-02",
        "model1_wire_and_baggage_fanout": model1_wire_and_baggage_fanout(),
        "model2_bsp_queue_and_drain": model2_bsp_queue_and_drain(),
        "model3_messaging_span_links": model3_messaging_span_links(),
        "model4_jvm_auto_inject_headroom": model4_jvm_auto_inject_headroom(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_wire_and_baggage_fanout"]
    print(
        f"=== MODEL 1: W3C traceparent ({m1['traceparent_bytes']} B) vs Baggage ({m1['baggage_bytes']} B) @ 10k QPS ==="
    )
    for r in m1["rows"]:
        print(
            f"  F={r['fanout']:3d} | traceparent={r['traceparent_mb_s']:5.2f} MB/s | "
            f"baggage={r['baggage_mb_s']:7.2f} MB/s ({r['baggage_gbps']:.3f} Gbps)"
        )

    m2 = data["model2_bsp_queue_and_drain"]
    print("\n=== MODEL 2: BatchSpanProcessor Queue & Serial Drain (4,000 spans/s) ===")
    print(
        f"  default Q={m2['default_queue_size']} fills in {m2['default_fill_ms']:.0f} ms | "
        f"250 ms RTT max drain={m2['remote_drain_max_spans_s']:.0f} spans/s (drop={m2['remote_steady_drop_pct']:.1f}%)"
    )
    print(
        f"  local 2 ms RTT max drain={m2['local_drain_max_spans_s']:,.0f} spans/s | "
        f"tuned Q={m2['tuned_queue_size']} -> fill={m2['tuned_fill_s']:.3f} s, RAM={m2['tuned_mem_mib']:.1f} MiB"
    )

    print("\n=== MODEL 3: Messaging Batch Fan-in — Single Parent vs Span Links (limit=128) ===")
    for r in data["model3_messaging_span_links"]["rows"]:
        print(
            f"  batch={r['batch_msgs']:3d} | single-Parent lost={r['single_parent_lost']:3d} ({r['single_parent_lost_pct']:5.1f}%) | "
            f"Links kept={r['links_kept_default_128']:3d}, dropped={r['links_dropped_default_128']:3d}"
        )

    m4 = data["model4_jvm_auto_inject_headroom"]
    print("\n=== MODEL 4: JVM javaagent Auto-Injection Off-Heap Headroom ===")
    print(
        f"  Xmx={m4['xmx_mib']:.0f} MiB, old limit={m4['old_limit_mib']:.0f} MiB (off-heap {m4['old_offheap_mib']:.0f} MiB) | "
        f"with +190 MiB agent -> {m4['total_with_agent_mib']:.0f} MiB (OOM +{m4['oom_exceeded_mib']:.0f} MiB) | "
        f"safe limit >= {m4['recommended_limit_mib']:.0f} MiB"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_wire_and_baggage_fanout"]
    assert m1["traceparent_bytes"] == 55
    r1, r10, r50, r120 = m1["rows"]
    assert abs(r1["traceparent_mb_s"] - 0.55) < 1e-9
    assert abs(r1["baggage_mb_s"] - 20.48) < 1e-9
    assert abs(r10["traceparent_mb_s"] - 5.5) < 1e-9
    assert abs(r10["baggage_mb_s"] - 204.8) < 1e-9
    assert abs(r50["traceparent_mb_s"] - 27.5) < 1e-9
    assert abs(r50["baggage_mb_s"] - 1024.0) < 1e-9
    assert abs(r50["baggage_gbps"] - 8.192) < 1e-6
    assert abs(r120["traceparent_mb_s"] - 66.0) < 1e-9
    assert abs(r120["baggage_mb_s"] - 2457.6) < 1e-9
    assert abs(r120["baggage_gbps"] - 19.6608) < 1e-4

    m2 = data["model2_bsp_queue_and_drain"]
    assert abs(m2["default_fill_s"] - 0.512) < 1e-9
    assert abs(m2["remote_drain_max_spans_s"] - 2048.0) < 1e-9
    assert abs(m2["remote_steady_drop_pct"] - 48.8) < 1e-9
    assert abs(m2["local_drain_max_spans_s"] - 256_000.0) < 1e-9
    assert abs(m2["tuned_fill_s"] - 4.096) < 1e-9
    assert abs(m2["tuned_mem_mib"] - 24.0) < 1e-9

    l100 = data["model3_messaging_span_links"]["rows"][1]
    assert l100["single_parent_lost"] == 99
    assert l100["links_kept_default_128"] == 100
    assert l100["links_dropped_default_128"] == 0

    m4 = data["model4_jvm_auto_inject_headroom"]
    assert abs(m4["old_offheap_mib"] - 256.0) < 1e-9
    assert m4["oom_exceeded_mib"] > 0
    assert abs(m4["recommended_limit_mib"] - 1068.0) < 1e-9

    print("calc/02.py selftest: ALL PASS")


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

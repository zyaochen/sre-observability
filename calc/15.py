#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-15: Swivel-Chair Tax, Exemplar Ring Sizing, Span Profiles & Bloom Recall.

Covers four quantitative models cited in book/15-exemplars-signal-correlation.md:
  1. Swivel-chair troubleshooting tax (240 + 210 + 270 + 180 = 900 s = 15 min vs 10 + 10 + 15 + 10 = 45 s,
     20x speedup; 900 s burns 34.7% of a 43.2 min 99.9% monthly SLO budget) & trace_id TSDB OOM
     (960k static = 2.747 GiB vs 10k RPS x 2 h = 72M series = 206 GiB).
  2. Prometheus Exemplar in-memory circular buffer sizing (600 histograms x 5 buckets / 15 s = 200/s:
     default 100k slots = 8.33 min vs 60 min = 720,000 slots = 137.33 MiB @ 200 B; OpenMetrics
     63 <= 128 char budget) & tail-sampling 404 risk (2.86 GiB, 2.485% keep, 107.35 GB/d, 99% healthy drop).
  3. Span Profiles signal-to-noise dilution (8 cores x 60 s = 480,000 core-ms; 520 ms CPU in 800 ms slow
     span = 0.11% global width vs floor(520 * 0.099) = 51 isolated stack samples @ 99 Hz).
  4. ClickHouse 10-bit Bloom filter TraceId log recall (`k = 7`, FP = 0.82%, skip = 99.18%).

Standard library only. Run directly:
  python3 calc/15.py
  python3 calc/15.py --selftest
  python3 calc/15.py --json
"""

from __future__ import annotations

import json
import math
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Swivel-Chair Tax & High-Cardinality trace_id TSDB OOM
# ---------------------------------------------------------------------------


def model1_swivel_chair_and_cardinality() -> Dict[str, object]:
    manual_hops = [240, 210, 270, 180]
    linked_hops = [10, 10, 15, 10]
    manual_s = sum(manual_hops)  # 900 s = 15 min
    linked_s = sum(linked_hops)  # 45 s
    slo_budget_s = 43.2 * 60.0  # 2,592 s

    static_series = 50 * 20 * 12 * 80  # 960,000
    static_mib = (static_series * 3072.0) / (1024.0**2)
    static_gib = static_mib / 1024.0

    trace_id_2h_series = 10_000 * 7200  # 72,000,000
    trace_id_2h_gib = (trace_id_2h_series * 3072.0) / (1024.0**3)
    return {
        "manual_total_s": manual_s,
        "linked_total_s": linked_s,
        "speedup_x": manual_s / linked_s,
        "manual_slo_budget_share_pct": (manual_s / slo_budget_s) * 100.0,
        "static_series": static_series,
        "static_head_mib": static_mib,
        "static_head_gib": static_gib,
        "trace_id_2h_series": trace_id_2h_series,
        "trace_id_2h_head_gib": trace_id_2h_gib,
    }


# ---------------------------------------------------------------------------
# Model 2: Exemplar Circular Buffer & Tail-Sampling 404 Alignment
# ---------------------------------------------------------------------------


def model2_exemplar_ring_and_tail_pin() -> Dict[str, object]:
    histograms = 600
    updated_buckets = 5
    scrape_s = 15.0
    rate_s = (histograms * updated_buckets) / scrape_s  # 200 / s

    default_cap = 100_000
    default_ret_min = (default_cap / rate_s) / 60.0  # 8.333 min

    target_ret_s = 3600.0
    req_cap_60m = int(rate_s * target_ret_s)  # 720,000
    mem_60m_mib = (req_cap_60m * 200.0) / (1024.0**2)  # 137.33 MiB

    # OpenMetrics 128-char UTF-8 limit: len("trace_id") + 32 + len("span_id") + 16 = 63
    om_chars_used = (8 + 32) + (7 + 16)

    # Tail sampling: 200k spans/s, 15 s, 1024 B, 1.5% bad, 1.0% base, 250 B disk
    p_bad, p_base = 0.015, 0.010
    f_keep = p_bad + (1.0 - p_bad) * p_base  # 2.485%
    router_gib = (200_000.0 * 15.0 * 1024.0) / (1024.0**3)
    retained_gb_day = (200_000.0 * 86400.0 * f_keep * 250.0) / 1e9
    return {
        "exemplar_write_rate_s": rate_s,
        "default_100k_retention_min": default_ret_min,
        "req_slots_60m": req_cap_60m,
        "ram_60m_at_200b_mib": mem_60m_mib,
        "openmetrics_chars_used": om_chars_used,
        "openmetrics_char_limit": 128,
        "tail_router_gib": router_gib,
        "tail_keep_pct": f_keep * 100.0,
        "tail_retained_gb_day": retained_gb_day,
        "unpinned_healthy_404_pct": (1.0 - p_base) * 100.0,
    }


# ---------------------------------------------------------------------------
# Model 3: Span Profiles Signal-to-Noise Dilution (0.11% vs 51 Samples)
# ---------------------------------------------------------------------------


def model3_span_profiles_snr() -> Dict[str, object]:
    cores = 8
    window_ms = 60_000.0
    total_core_ms = cores * window_ms  # 480,000 ms

    lock_ms = 240.0
    cpu_ms = 520.0
    epoll_ms = 40.0
    span_ms = lock_ms + cpu_ms + epoll_ms  # 800 ms

    global_width_pct = (cpu_ms / total_core_ms) * 100.0  # 0.1083%
    pmu_samples_99hz = math.floor(cpu_ms * 0.099)  # 51
    fleet_cpu_overhead_pct = (99.0 * 1800.0 / 1e9) * 100.0  # 0.01782%
    return {
        "total_core_ms_60s": total_core_ms,
        "slow_span_ms": span_ms,
        "cpu_ms": cpu_ms,
        "lock_ms": lock_ms,
        "epoll_ms": epoll_ms,
        "global_flamegraph_width_pct": global_width_pct,
        "span_scoped_99hz_samples": pmu_samples_99hz,
        "fleet_99hz_fp_cpu_pct": fleet_cpu_overhead_pct,
    }


# ---------------------------------------------------------------------------
# Model 4: ClickHouse 10-bit Bloom Filter Log Recall
# ---------------------------------------------------------------------------


def model4_bloom_recall() -> Dict[str, object]:
    b = 10
    k = max(1, round(b * math.log(2.0)))  # 7
    fp = (1.0 - math.exp(-k / b)) ** k
    return {
        "bits_per_elem": b,
        "k_hashes": k,
        "fp_pct": fp * 100.0,
        "granule_skip_pct": (1.0 - fp) * 100.0,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-15",
        "model1_swivel_chair_and_cardinality": model1_swivel_chair_and_cardinality(),
        "model2_exemplar_ring_and_tail_pin": model2_exemplar_ring_and_tail_pin(),
        "model3_span_profiles_snr": model3_span_profiles_snr(),
        "model4_bloom_recall": model4_bloom_recall(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_swivel_chair_and_cardinality"]
    print("=== MODEL 1: Swivel-Chair Tax & trace_id Cardinality Isolation ===")
    print(
        f"  manual={m1['manual_total_s']} s ({m1['manual_slo_budget_share_pct']:.1f}% of 99.9% SLO budget) vs "
        f"1-hop={m1['linked_total_s']} s ({m1['speedup_x']:.0f}x faster)"
    )
    print(
        f"  static 4D={m1['static_series']:,} ({m1['static_head_gib']:.3f} GiB) vs "
        f"trace_id 2h={m1['trace_id_2h_series']:,} ({m1['trace_id_2h_head_gib']:.1f} GiB OOM)"
    )

    m2 = data["model2_exemplar_ring_and_tail_pin"]
    print("\n=== MODEL 2: Exemplar Circular Buffer & Tail-Sampling 404 Risk ===")
    print(
        f"  rate={m2['exemplar_write_rate_s']:.0f}/s | default 100k={m2['default_100k_retention_min']:.2f} min | "
        f"60 min needs {m2['req_slots_60m']:,} slots ({m2['ram_60m_at_200b_mib']:.2f} MiB) | "
        f"OM label len={m2['openmetrics_chars_used']}/{m2['openmetrics_char_limit']}"
    )
    print(
        f"  tail state={m2['tail_router_gib']:.2f} GiB, keep={m2['tail_keep_pct']:.2f}% ({m2['tail_retained_gb_day']:.2f} GB/d) -> "
        f"unpinned healthy 404 risk={m2['unpinned_healthy_404_pct']:.0f}%"
    )

    m3 = data["model3_span_profiles_snr"]
    print("\n=== MODEL 3: Span Profiles Signal-to-Noise Dilution ===")
    print(
        f"  {m3['cpu_ms']:.0f} ms CPU / {m3['total_core_ms_60s']:,.0f} core-ms = {m3['global_flamegraph_width_pct']:.2f}% global width vs "
        f"{m3['span_scoped_99hz_samples']} isolated 99 Hz samples ({m3['lock_ms']:.0f} ms lock + {m3['epoll_ms']:.0f} ms epoll)"
    )

    m4 = data["model4_bloom_recall"]
    print("\n=== MODEL 4: ClickHouse 10-bit Bloom Filter Log Recall ===")
    print(
        f"  b={m4['bits_per_elem']}, k={m4['k_hashes']} -> FP={m4['fp_pct']:.2f}%, skip={m4['granule_skip_pct']:.2f}%"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_swivel_chair_and_cardinality"]
    assert m1["manual_total_s"] == 900
    assert m1["linked_total_s"] == 45
    assert m1["speedup_x"] == 20.0
    assert m1["static_series"] == 960_000
    assert abs(m1["static_head_mib"] - 2812.5) < 1e-6
    assert abs(m1["static_head_gib"] - 2.7466) < 0.005
    assert abs(m1["trace_id_2h_head_gib"] - 205.995) < 0.1

    m2 = data["model2_exemplar_ring_and_tail_pin"]
    assert m2["exemplar_write_rate_s"] == 200.0
    assert abs(m2["default_100k_retention_min"] - 8.3333) < 0.01
    assert m2["req_slots_60m"] == 720_000
    assert abs(m2["ram_60m_at_200b_mib"] - 137.329) < 0.05
    assert m2["openmetrics_chars_used"] == 63
    assert abs(m2["tail_router_gib"] - 2.861) < 0.01
    assert abs(m2["tail_retained_gb_day"] - 107.352) < 0.05

    m3 = data["model3_span_profiles_snr"]
    assert m3["slow_span_ms"] == 800.0
    assert abs(m3["global_flamegraph_width_pct"] - 0.1083) < 0.002
    assert m3["span_scoped_99hz_samples"] == 51
    assert abs(m3["fleet_99hz_fp_cpu_pct"] - 0.01782) < 1e-4

    m4 = data["model4_bloom_recall"]
    assert m4["k_hashes"] == 7
    assert abs(m4["fp_pct"] - 0.819) < 0.01
    assert abs(m4["granule_skip_pct"] - 99.181) < 0.01

    print("calc/15.py selftest: ALL PASS")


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

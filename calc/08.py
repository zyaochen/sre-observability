#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-08: Distributed TSDB Federation, Fanout Tail, Downsampling & WAN Rollup.

Covers four quantitative models cited in book/08-distributed-tsdb-ha.md:
  1. Top-level `/federate` collapse (20 clusters x 500k = 10M series): edge Head 1.43 GiB vs
     global Head 28.61 GiB, 1.8 GB plaintext payload, and 2x dual-replica double-counting (20M).
  2. Scatter-Gather fanout tail amplification (K = 1..256 shards at p = 1% & 5%; K = 64 -> 47.44%
     root slow hit, shard q = 0.999843 for root P99) & 30-day Gorilla decompression RAM (257.5 GiB).
  3. Three-tier downsampling storage & scan speedup (10M series, 15 s raw 365 d = 28.73 TB vs
     raw 14 d 1.10 TB + 5 m 90 d 2.59 TB + 1 h 365 d 0.88 TB = 4.57 TB -> 6.29x saving, 240x scan speedup).
  4. Cross-region WAN Remote Write rollup (10M series / 15 s * 120 B = 80.0 MB/s = 207.36 TB/mo vs
     500:1 series + 4x step = 2000x -> 0.04 MB/s = 103.68 GB/mo).

Standard library only. Run directly:
  python3 calc/08.py
  python3 calc/08.py --selftest
  python3 calc/08.py --json
"""

from __future__ import annotations

import json
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Top-Level `/federate` Collapse
# ---------------------------------------------------------------------------


def model1_federate_collapse() -> Dict[str, object]:
    gib = 1024.0**3
    clusters = 20
    edge_series = 500_000
    total_series = clusters * edge_series
    edge_head_gib = (edge_series * 3072.0) / gib
    global_head_gib = (total_series * 3072.0) / gib
    plaintext_gb = (total_series * 180.0) / 1e9
    ha_double_series = total_series * 2
    return {
        "clusters": clusters,
        "edge_series": edge_series,
        "edge_head_gib": edge_head_gib,
        "global_series": total_series,
        "global_head_gib": global_head_gib,
        "federate_plaintext_gb": plaintext_gb,
        "ha_un_deduped_series": ha_double_series,
    }


# ---------------------------------------------------------------------------
# Model 2: Scatter-Gather Fanout Tail & Querier Decompression RAM
# ---------------------------------------------------------------------------


def model2_fanout_and_querier_ram() -> Dict[str, object]:
    target_q = 0.99
    rows = []
    for k in [1, 8, 16, 32, 64, 128, 256]:
        p1_root = (1.0 - (1.0 - 0.01) ** k) * 100.0
        p5_root = (1.0 - (1.0 - 0.05) ** k) * 100.0
        req_shard_q = target_q ** (1.0 / k)
        rows.append(
            {
                "shards": k,
                "root_slow_at_1pct_shard": p1_root,
                "root_slow_at_5pct_shard": p5_root,
                "req_shard_q_for_p99": req_shard_q,
            }
        )

    # 100,000 series * 30 days @ 15 s (172,800 pts/series) * 16 B unpacked
    pts_30d_per_series = 30 * (86400 // 15)
    unpacked_30d_gib = (100_000 * pts_30d_per_series * 16.0) / (1024.0**3)
    # 30-day split into 24 h intervals -> 29 cached, 1 uncached
    split_scan_reduction_pct = (29.0 / 30.0) * 100.0
    return {
        "rows": rows,
        "pts_30d_per_series": pts_30d_per_series,
        "querier_unpacked_100k_30d_gib": unpacked_30d_gib,
        "split_24h_scan_reduction_pct": split_scan_reduction_pct,
    }


# ---------------------------------------------------------------------------
# Model 3: Multi-Tier Downsampling Storage & Scan Speedup
# ---------------------------------------------------------------------------


def model3_downsampling_tiers() -> Dict[str, object]:
    series = 10_000_000
    raw_bps = (0.96 * 1.0 + 0.04 * 9.0 + 0.59 * 1.0 + 0.41 * 22.0) / 8.0
    raw_pts_day = 86400 // 15  # 5,760
    raw_gb_day = (series * raw_pts_day * raw_bps) / 1e9  # 78.696 GB/day
    raw_365d_tb = (raw_gb_day * 365.0) / 1000.0
    raw_pts_year = raw_pts_day * 365

    # Tiered: raw 14 d + 5m 90 d (288*5=1440 pts/d @ 2.0 B) + 1h 365 d (24*5=120 pts/d @ 2.0 B)
    t0_raw_14d_tb = (raw_gb_day * 14.0) / 1000.0
    t1_5m_90d_tb = (series * (288 * 5) * 2.0 * 90.0) / 1e12
    t2_1h_365d_tb = (series * (24 * 5) * 2.0 * 365.0) / 1e12
    tiered_total_tb = t0_raw_14d_tb + t1_5m_90d_tb + t2_1h_365d_tb

    # Keeping all 3 resolutions for 365 d (demonstrating downsampling itself adds space)
    t1_5m_365d_tb = (series * (288 * 5) * 2.0 * 365.0) / 1e12
    all_365d_tb = raw_365d_tb + t1_5m_365d_tb + t2_1h_365d_tb

    pts_1h_year = 24 * 365  # 8,760
    return {
        "raw_gb_day": raw_gb_day,
        "raw_365d_tb": raw_365d_tb,
        "raw_pts_year": raw_pts_year,
        "t0_raw_14d_tb": t0_raw_14d_tb,
        "t1_5m_90d_tb": t1_5m_90d_tb,
        "t2_1h_365d_tb": t2_1h_365d_tb,
        "tiered_total_tb": tiered_total_tb,
        "storage_saving_ratio": raw_365d_tb / tiered_total_tb,
        "all_three_365d_tb": all_365d_tb,
        "scan_pts_1h_year": pts_1h_year,
        "scan_speedup_5m": 300.0 / 15.0,
        "scan_speedup_1h": 3600.0 / 15.0,
    }


# ---------------------------------------------------------------------------
# Model 4: Cross-Region WAN Bandwidth Rollup (2000x Compression)
# ---------------------------------------------------------------------------


def model4_wan_rollup() -> Dict[str, object]:
    raw_series = 10_000_000
    raw_scrape_s = 15.0
    bytes_per_sample = 120.0
    raw_mb_s = (raw_series / raw_scrape_s) * bytes_per_sample / 1e6
    raw_tb_mo = (raw_mb_s * 86400.0 * 30.0) / 1e6

    agg_series = 20_000  # 500:1 series rollup
    agg_step_s = 60.0  # 4x step coarsening
    rollup_factor = (raw_series / agg_series) * (agg_step_s / raw_scrape_s)
    agg_mb_s = raw_mb_s / rollup_factor
    agg_gb_mo = (agg_mb_s * 86400.0 * 30.0) / 1000.0
    return {
        "raw_mb_s": raw_mb_s,
        "raw_tb_mo": raw_tb_mo,
        "rollup_factor": rollup_factor,
        "agg_mb_s": agg_mb_s,
        "agg_gb_mo": agg_gb_mo,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-08",
        "model1_federate_collapse": model1_federate_collapse(),
        "model2_fanout_and_querier_ram": model2_fanout_and_querier_ram(),
        "model3_downsampling_tiers": model3_downsampling_tiers(),
        "model4_wan_rollup": model4_wan_rollup(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_federate_collapse"]
    print("=== MODEL 1: Top-Level /federate Collapse (20 x 500k = 10M series) ===")
    print(
        f"  edge Head={m1['edge_head_gib']:.2f} GiB -> global Head={m1['global_head_gib']:.2f} GiB | "
        f"plaintext={m1['federate_plaintext_gb']:.1f} GB/scrape | HA undeduped={m1['ha_un_deduped_series']:,}"
    )

    m2 = data["model2_fanout_and_querier_ram"]
    print("\n=== MODEL 2: Scatter-Gather Fanout Tail & 30 d Querier Unpack RAM ===")
    for r in m2["rows"]:
        print(
            f"  K={r['shards']:3d} | p=1% -> {r['root_slow_at_1pct_shard']:6.2f}% | "
            f"p=5% -> {r['root_slow_at_5pct_shard']:6.2f}% | req shard q={r['req_shard_q_for_p99']:.6f}"
        )
    print(
        f"  100k series x 30 d unpacked={m2['querier_unpacked_100k_30d_gib']:.1f} GiB | "
        f"24 h split cache hit cuts scan by {m2['split_24h_scan_reduction_pct']:.1f}%"
    )

    m3 = data["model3_downsampling_tiers"]
    print("\n=== MODEL 3: Multi-Tier Downsampling Storage & Scan Speedup (10M series) ===")
    print(
        f"  365 d raw={m3['raw_365d_tb']:.2f} TB ({m3['raw_pts_year']:,} pts/yr) vs "
        f"tiered (14 d {m3['t0_raw_14d_tb']:.2f} + 90 d 5m {m3['t1_5m_90d_tb']:.2f} + 365 d 1h {m3['t2_1h_365d_tb']:.2f}) = "
        f"{m3['tiered_total_tb']:.2f} TB ({m3['storage_saving_ratio']:.2f}x saving)"
    )
    print(
        f"  all 3 tiers for 365 d={m3['all_three_365d_tb']:.2f} TB | "
        f"1 h scan={m3['scan_pts_1h_year']:,} pts/yr ({m3['scan_speedup_1h']:.0f}x speedup)"
    )

    m4 = data["model4_wan_rollup"]
    print("\n=== MODEL 4: Cross-Region WAN Remote Write Rollup ===")
    print(
        f"  raw={m4['raw_mb_s']:.1f} MB/s ({m4['raw_tb_mo']:.2f} TB/mo) -> "
        f"{m4['rollup_factor']:.0f}x rollup -> {m4['agg_mb_s']:.2f} MB/s ({m4['agg_gb_mo']:.2f} GB/mo)"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_federate_collapse"]
    assert abs(m1["edge_head_gib"] - 1.4305) < 0.01
    assert abs(m1["global_head_gib"] - 28.6102) < 0.01
    assert abs(m1["federate_plaintext_gb"] - 1.8) < 1e-9

    m2 = data["model2_fanout_and_querier_ram"]
    r64 = [r for r in m2["rows"] if r["shards"] == 64][0]
    assert abs(r64["root_slow_at_1pct_shard"] - 47.4426) < 0.01
    assert abs(r64["root_slow_at_5pct_shard"] - 96.2457) < 0.01
    assert abs(r64["req_shard_q_for_p99"] - 0.999843) < 1e-6
    assert abs(m2["querier_unpacked_100k_30d_gib"] - 257.492) < 0.1
    assert abs(m2["split_24h_scan_reduction_pct"] - 96.6667) < 0.05

    m3 = data["model3_downsampling_tiers"]
    assert abs(m3["raw_365d_tb"] - 28.724) < 0.02
    assert abs(m3["t0_raw_14d_tb"] - 1.102) < 0.01
    assert abs(m3["t1_5m_90d_tb"] - 2.592) < 0.005
    assert abs(m3["t2_1h_365d_tb"] - 0.876) < 0.005
    assert abs(m3["tiered_total_tb"] - 4.570) < 0.01
    assert abs(m3["storage_saving_ratio"] - 6.286) < 0.02
    assert abs(m3["all_three_365d_tb"] - 40.112) < 0.05
    assert m3["scan_pts_1h_year"] == 8760
    assert m3["scan_speedup_1h"] == 240.0

    m4 = data["model4_wan_rollup"]
    assert abs(m4["raw_mb_s"] - 80.0) < 1e-9
    assert abs(m4["raw_tb_mo"] - 207.36) < 1e-6
    assert abs(m4["rollup_factor"] - 2000.0) < 1e-9
    assert abs(m4["agg_mb_s"] - 0.04) < 1e-9
    assert abs(m4["agg_gb_mo"] - 103.68) < 1e-6

    print("calc/08.py selftest: ALL PASS")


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

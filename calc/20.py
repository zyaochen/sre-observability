#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-20: Observability FinOps, Cross-AZ Inversion, Pre-Agg & ROI Model.

Covers four quantitative models cited in book/20-observability-finops.md:
  1. Five-layer observability tax breakdown ($1.2M infra, $180k obs = 15.0%): hot RAM 38% ($68.4k) +
     cross-AZ 27% ($48.6k) = 65%; cold S3 only 12% ($21.6k -> cutting 30 d to 7 d saves only 9.2%).
  2. Cross-AZ price inversion (`log_cost`, 10 TB/d, 30 d, S3 $23/TB-mo): $18,900 double-hop raw ->
     $6,862.50 (6.96x) -> $3,862.50 (3.48x) -> $1,612.50 (edge ZSTD) -> $862.50 (same-AZ PreferClose, -95.4%);
     plus 4-step edge pipeline 10.00 -> 6.50 -> 0.81 TB/d (-91.9%) and 3-AZ 66.7% random cross-AZ waste.
  3. Streaming pre-aggregation cardinality collapse (250 pods x 50 buckets x 20 routes x 2 = 500,000 series,
     1.431 GiB RAM, $25,000/mo SaaS list -> 2,000 series, 250x reduction).
  4. Five-stage governance ROI (`obs_roi`, $1.2M infra, 80% drop, 25% downsample):
     normal $180k (15.0%, 60% zombie) -> $70.2k (5.85%, saves $109.8k/mo = $1.318M/yr);
     heavy $300k (25.0%, 75% zombie) -> $90.0k (7.50%, saves $210.0k/mo = $2.52M/yr).

Standard library only. Run directly:
  python3 calc/20.py
  python3 calc/20.py --selftest
  python3 calc/20.py --json
"""

from __future__ import annotations

import json
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Five-Layer Observability Tax Breakdown ($1.2M Infra, $180k Obs)
# ---------------------------------------------------------------------------


def model1_five_layer_tax() -> Dict[str, object]:
    infra = 1_200_000.0
    obs = 180_000.0
    layers = [
        ("edge_agents", 0.08),
        ("cross_az_network", 0.27),
        ("routing_gateways", 0.15),
        ("hot_index_ram", 0.38),
        ("cold_s3_storage", 0.12),
    ]
    rows = [{"layer": name, "share_pct": p * 100.0, "usd_mo": obs * p} for name, p in layers]
    s3_30d_to_7d_saving_pct = 12.0 * (23.0 / 30.0)
    return {
        "infra_usd_mo": infra,
        "obs_usd_mo": obs,
        "initial_tax_pct": (obs / infra) * 100.0,
        "hot_plus_cross_az_pct": (0.38 + 0.27) * 100.0,
        "cut_s3_30d_to_7d_total_saving_pct": s3_30d_to_7d_saving_pct,
        "layers": rows,
    }


# ---------------------------------------------------------------------------
# Model 2: Cross-AZ Price Inversion & 4-Step Edge Preprocessing
# ---------------------------------------------------------------------------


def model2_cross_az_inversion() -> Dict[str, object]:
    tb_day = 10.0
    days = 30.0
    s3_usd_tb = 23.0
    raw_tb = tb_day * days  # 300 TB
    col_8to1_tb = raw_tb / 8.0  # 37.50 TB
    s3_8to1_usd = col_8to1_tb * s3_usd_tb  # $862.50

    bars = [
        ("double_hop_004_raw_1to1", raw_tb * s3_usd_tb, raw_tb * 1000.0 * 0.04),
        ("single_hop_002_raw_plus_8to1", s3_8to1_usd, raw_tb * 1000.0 * 0.02),
        ("one_way_001_raw_plus_8to1", s3_8to1_usd, raw_tb * 1000.0 * 0.01),
        ("edge_8to1_zstd_plus_002", s3_8to1_usd, (raw_tb / 8.0) * 1000.0 * 0.02),
        ("same_az_preferclose_s3_vpce", s3_8to1_usd, 0.0),
    ]
    bar_rows = [
        {
            "scenario": name,
            "store_usd": st,
            "net_usd": net,
            "total_usd": st + net,
            "net_to_store_x": net / st if st > 0 else 0.0,
        }
        for name, st, net in bars
    ]

    # 3-AZ symmetric ClusterIP: 2/3 traffic crosses AZ = 200,000 GB/mo
    cross_az_gb_3az = raw_tb * 1000.0 * (2.0 / 3.0)
    cross_az_raw_usd = cross_az_gb_3az * 0.02  # $4,000/mo
    cross_az_zstd_usd = (cross_az_gb_3az / 8.0) * 0.02  # $500/mo

    # 4-step edge pipeline: 10.00 -> -35% health drop = 6.50 -> 8:1 ZSTD = 0.8125 TB/day
    after_health_tb = tb_day * 0.65
    after_zstd_tb = after_health_tb / 8.0
    return {
        "bars": bar_rows,
        "saving_double_hop_to_same_az_pct": (1.0 - bar_rows[4]["total_usd"] / bar_rows[0]["total_usd"]) * 100.0,
        "three_az_cross_frac_pct": (2.0 / 3.0) * 100.0,
        "three_az_raw_usd_mo": cross_az_raw_usd,
        "three_az_zstd_usd_mo": cross_az_zstd_usd,
        "edge_after_health_tb_day": after_health_tb,
        "edge_after_zstd_tb_day": after_zstd_tb,
        "edge_total_reduction_pct": (1.0 - after_zstd_tb / tb_day) * 100.0,
    }


# ---------------------------------------------------------------------------
# Model 3: Streaming Pre-Aggregation (250x Reduction)
# ---------------------------------------------------------------------------


def model3_streaming_preagg() -> Dict[str, object]:
    raw_series = 250 * 50 * 20 * 2  # 500,000
    agg_series = 50 * 20 * 2  # 2,000
    raw_mib = (raw_series * 3072.0) / (1024.0**2)
    raw_gib = raw_mib / 1024.0
    saas_list_usd_mo = (raw_series / 100.0) * 5.0  # $25,000/mo @ $5 per 100 custom metrics
    return {
        "raw_series": raw_series,
        "agg_series": agg_series,
        "reduction_x": raw_series / agg_series,
        "raw_head_mib": raw_mib,
        "raw_head_gib": raw_gib,
        "saas_custom_metric_list_usd_mo": saas_list_usd_mo,
    }


# ---------------------------------------------------------------------------
# Model 4: Five-Stage Governance ROI (`obs_roi`)
# ---------------------------------------------------------------------------


def roi_trajectory(infra: float, obs: float, zombie_pct: float, drop_pct: float, down_pct: float) -> Dict[str, object]:
    z = zombie_pct / 100.0
    c_drop = drop_pct / 100.0
    s_down = down_pct / 100.0

    waste = obs * z
    # Stages P0..P4 matching fig-08 milestones
    p0 = obs
    p1 = obs - waste * (c_drop * 0.5)  # half zombie drop
    p2 = obs - waste * c_drop  # full 80% zombie drop
    p3 = p2 * (1.0 - 0.15)  # +15% downsample
    p4 = p2 * (1.0 - s_down)  # +25% full downsample
    saved_mo = obs - p4
    return {
        "initial_tax_pct": (obs / infra) * 100.0,
        "zombie_waste_usd_mo": waste,
        "saved_usd_mo": saved_mo,
        "saved_usd_yr": saved_mo * 12.0,
        "final_usd_mo": p4,
        "final_tax_pct": (p4 / infra) * 100.0,
        "stage_tax_pct": [round((v / infra) * 100.0, 3) for v in [p0, p1, p2, p3, p4]],
    }


def model4_obs_roi() -> Dict[str, object]:
    return {
        "normal_180k_z60": roi_trajectory(1_200_000.0, 180_000.0, 60.0, 80.0, 25.0),
        "heavy_300k_z75": roi_trajectory(1_200_000.0, 300_000.0, 75.0, 80.0, 25.0),
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-20",
        "model1_five_layer_tax": model1_five_layer_tax(),
        "model2_cross_az_inversion": model2_cross_az_inversion(),
        "model3_streaming_preagg": model3_streaming_preagg(),
        "model4_obs_roi": model4_obs_roi(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_five_layer_tax"]
    print(f"=== MODEL 1: Five-Layer Tax ($1.2M infra, $180k obs = {m1['initial_tax_pct']:.2f}%) ===")
    for r in m1["layers"]:
        print(f"  {r['layer']:18s} | {r['share_pct']:5.1f}% | ${r['usd_mo']:9,.2f}/mo")
    print(
        f"  hot RAM + cross-AZ={m1['hot_plus_cross_az_pct']:.0f}% | cutting S3 30d->7d saves only {m1['cut_s3_30d_to_7d_total_saving_pct']:.1f}%"
    )

    m2 = data["model2_cross_az_inversion"]
    print("\n=== MODEL 2: Cross-AZ Price Inversion (10 TB/d, 30 d, S3 $23/TB-mo) ===")
    for b in m2["bars"]:
        print(
            f"  {b['scenario']:30s} | store=${b['store_usd']:7,.2f} + net=${b['net_usd']:8,.2f} = "
            f"${b['total_usd']:8,.2f}/mo ({b['net_to_store_x']:4.2f}x)"
        )
    print(
        f"  same-AZ saving={m2['saving_double_hop_to_same_az_pct']:.1f}% | "
        f"edge 4-step: 10.00->{m2['edge_after_health_tb_day']:.2f}->{m2['edge_after_zstd_tb_day']:.2f} TB/d (-{m2['edge_total_reduction_pct']:.1f}%)"
    )

    m3 = data["model3_streaming_preagg"]
    print("\n=== MODEL 3: Streaming Pre-Aggregation (250x Collapse) ===")
    print(
        f"  {m3['raw_series']:,} ({m3['raw_head_gib']:.3f} GiB, ${m3['saas_custom_metric_list_usd_mo']:,.0f}/mo list) -> "
        f"{m3['agg_series']:,} ({m3['reduction_x']:.0f}x reduction)"
    )

    m4 = data["model4_obs_roi"]
    print("\n=== MODEL 4: Five-Stage Governance ROI (80% zombie drop + 25% downsample) ===")
    for name, r in m4.items():
        print(
            f"  {name:16s} | waste=${r['zombie_waste_usd_mo']:,.0f}/mo | saved=${r['saved_usd_mo']:,.0f}/mo "
            f"(${r['saved_usd_yr']:,.0f}/yr) | tax {r['initial_tax_pct']:.2f}%->{r['final_tax_pct']:.2f}% (${r['final_usd_mo']:,.0f}/mo)"
        )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_five_layer_tax"]
    assert m1["hot_plus_cross_az_pct"] == 65.0
    assert abs(m1["cut_s3_30d_to_7d_total_saving_pct"] - 9.2) < 1e-6

    m2 = data["model2_cross_az_inversion"]
    b = m2["bars"]
    assert [x["total_usd"] for x in b] == [18900.0, 6862.5, 3862.5, 1612.5, 862.5]
    assert abs(b[1]["net_to_store_x"] - 6.9565) < 0.01
    assert abs(b[2]["net_to_store_x"] - 3.4783) < 0.01
    assert abs(m2["saving_double_hop_to_same_az_pct"] - 95.4365) < 0.05
    assert abs(m2["three_az_raw_usd_mo"] - 4000.0) < 1e-6
    assert abs(m2["three_az_zstd_usd_mo"] - 500.0) < 1e-6
    assert abs(m2["edge_after_zstd_tb_day"] - 0.8125) < 1e-6
    assert abs(m2["edge_total_reduction_pct"] - 91.875) < 1e-6

    m3 = data["model3_streaming_preagg"]
    assert m3["raw_series"] == 500_000
    assert m3["agg_series"] == 2_000
    assert m3["reduction_x"] == 250.0
    assert abs(m3["raw_head_gib"] - 1.4305) < 0.005
    assert m3["saas_custom_metric_list_usd_mo"] == 25_000.0

    m4 = data["model4_obs_roi"]
    n = m4["normal_180k_z60"]
    h = m4["heavy_300k_z75"]
    assert abs(n["zombie_waste_usd_mo"] - 108_000.0) < 1e-6
    assert abs(n["saved_usd_mo"] - 109_800.0) < 1e-6
    assert abs(n["saved_usd_yr"] - 1_317_600.0) < 1e-6
    assert abs(n["final_usd_mo"] - 70_200.0) < 1e-6
    assert abs(n["final_tax_pct"] - 5.85) < 1e-6
    assert abs(h["zombie_waste_usd_mo"] - 225_000.0) < 1e-6
    assert abs(h["saved_usd_mo"] - 210_000.0) < 1e-6
    assert abs(h["saved_usd_yr"] - 2_520_000.0) < 1e-6
    assert abs(h["final_usd_mo"] - 90_000.0) < 1e-6
    assert abs(h["final_tax_pct"] - 7.50) < 1e-6

    print("calc/20.py selftest: ALL PASS")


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

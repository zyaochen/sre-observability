#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-07: Cardinality Explosion, Series Churn & Four-Layer Guardrails.

Covers four quantitative models cited in book/07-cardinality-explosion.md:
  1. Cartesian label product RAM ladder (50*40*25*12*22 = 13.2M series -> 37.766..50.354 GiB;
     +10x dynamic label = 132M series -> 377.655..503.540 GiB).
  2. 90-second OOM dynamic-path / user_id attack ((2,000 + 5,000) QPS * 22 = 154,000 series/s ->
     13.86M new series = 39.654 GiB, pushing total to 77.42 GiB > 64 GiB node ceiling).
  3. Series Churn amplification across 4 turnover tiers (500k active, 2 h Head, 3072 B:
     0%/h -> 1.43 GiB; 150%/h -> 5.72 GiB; 400%/h -> 12.87 GiB; 1200%/h -> 35.76 GiB, 96% dead).
  4. Four-layer defense & Adaptive Metrics reduction (13.2M -> 8.4M -> 6.0M -> 5.2M -> 3.696M,
     -72%, steady RAM 37.77 -> 10.57 GiB, 50%/h rollout peak 75.53 -> 21.15 GiB) + SDK View sizing (1,320 series).

Standard library only. Run directly:
  python3 calc/07.py
  python3 calc/07.py --selftest
  python3 calc/07.py --json
"""

from __future__ import annotations

import json
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Cartesian Label Product & Head RAM Ladder
# ---------------------------------------------------------------------------


def model1_cartesian_ladder() -> Dict[str, object]:
    gib = 1024.0**3
    mib = 1024.0**2
    stages = [
        ("service*pod", [50, 40]),
        ("+http_route", [50, 40, 25]),
        ("+status_code", [50, 40, 25, 12]),
        ("+le_22_buckets", [50, 40, 25, 12, 22]),
        ("+10val_dynamic_dim", [50, 40, 25, 12, 22, 10]),
    ]
    rows = []
    for name, dims in stages:
        series = 1
        for d in dims:
            series *= d
        rows.append(
            {
                "stage": name,
                "active_series": series,
                "ram_3072_mib": (series * 3072.0) / mib,
                "ram_3072_gib": (series * 3072.0) / gib,
                "ram_4096_mib": (series * 4096.0) / mib,
                "ram_4096_gib": (series * 4096.0) / gib,
            }
        )
    return {"rows": rows}


# ---------------------------------------------------------------------------
# Model 2: 90-Second Dynamic Path / user_id OOM Attack
# ---------------------------------------------------------------------------


def model2_90s_oom_attack() -> Dict[str, object]:
    gib = 1024.0**3
    unique_order_qps = 2_000
    crawler_404_qps = 5_000
    bucket_mult = 22
    window_s = 90
    new_series_per_s = (unique_order_qps + crawler_404_qps) * bucket_mult
    new_series_90s = new_series_per_s * window_s
    attack_ram_gib = (new_series_90s * 3072.0) / gib
    baseline_ram_gib = (13_200_000 * 3072.0) / gib
    total_ram_gib = baseline_ram_gib + attack_ram_gib
    node_limit_gib = 64.0
    return {
        "new_series_per_s": new_series_per_s,
        "window_s": window_s,
        "new_series_90s": new_series_90s,
        "attack_ram_gib": attack_ram_gib,
        "baseline_ram_gib": baseline_ram_gib,
        "total_ram_gib": total_ram_gib,
        "node_limit_gib": node_limit_gib,
        "triggers_oom": total_ram_gib > node_limit_gib,
    }


# ---------------------------------------------------------------------------
# Model 3: Series Churn Amplification Across Four Turnover Rates
# ---------------------------------------------------------------------------


def model3_series_churn() -> Dict[str, object]:
    gib = 1024.0**3
    active = 500_000
    head_h = 2.0
    bps = 3072.0
    tiers = [
        ("static_nodes_0pct_h", 0.0),
        ("rolling_deploy_150pct_h", 1.5),
        ("spot_15min_400pct_h", 4.0),
        ("cronjob_5min_1200pct_h", 12.0),
    ]
    rows = []
    for label, rho in tiers:
        mult = 1.0 + rho * head_h
        head_series = active * mult
        dead_pct = ((head_series - active) / head_series) * 100.0
        rows.append(
            {
                "scenario": label,
                "turnover_per_h": rho,
                "churn_mult": mult,
                "head_series": head_series,
                "dead_series_pct": dead_pct,
                "head_ram_gib": (head_series * bps) / gib,
            }
        )
    return {"active_series": active, "head_hours": head_h, "rows": rows}


# ---------------------------------------------------------------------------
# Model 4: Four-Layer Defense, Adaptive Metrics & SDK View Sizing
# ---------------------------------------------------------------------------


def model4_four_layer_reduction() -> Dict[str, object]:
    gib = 1024.0**3
    baseline = 13_200_000
    # 50%/h rolling deploy over 2 h Head -> 1 + 0.5*2 = 2.0x peak
    rollout_mult = 2.0
    layers = [
        ("0_raw_baseline", 13_200_000),
        ("1_sdk_route_views", 8_400_000),
        ("2_scrape_relabel", 6_000_000),
        ("3_gateway_quota", 5_200_000),
        ("4_adaptive_rollup", 3_696_000),
    ]
    rows = []
    for name, series in layers:
        steady_gib = (series * 3072.0) / gib
        peak_gib = steady_gib * rollout_mult
        rows.append(
            {
                "layer": name,
                "active_series": series,
                "reduction_vs_base_pct": (1.0 - series / baseline) * 100.0,
                "steady_ram_gib": steady_gib,
                "rollout_50pct_h_peak_gib": peak_gib,
            }
        )

    # SDK View: 30 routes * 4 status classes * (8 boundaries -> 9 le + _sum + _count = 11)
    sdk_view_series_per_method = 30 * 4 * (8 + 1 + 2)
    return {
        "layers": rows,
        "sdk_view_series_per_method": sdk_view_series_per_method,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-07",
        "model1_cartesian_ladder": model1_cartesian_ladder(),
        "model2_90s_oom_attack": model2_90s_oom_attack(),
        "model3_series_churn": model3_series_churn(),
        "model4_four_layer_reduction": model4_four_layer_reduction(),
    }


def print_report(data: Dict[str, object]) -> None:
    print("=== MODEL 1: Cartesian Label Product & Head RAM Ladder ===")
    for r in data["model1_cartesian_ladder"]["rows"]:
        print(
            f"  {r['stage']:20s} | series={r['active_series']:11,d} | "
            f"3072B={r['ram_3072_gib']:7.3f} GiB | 4096B={r['ram_4096_gib']:7.3f} GiB"
        )

    m2 = data["model2_90s_oom_attack"]
    print("\n=== MODEL 2: 90-Second Dynamic Path / user_id OOM Attack ===")
    print(
        f"  rate={m2['new_series_per_s']:,}/s -> 90 s={m2['new_series_90s']:,} new series "
        f"(+{m2['attack_ram_gib']:.3f} GiB) + base {m2['baseline_ram_gib']:.3f} = "
        f"{m2['total_ram_gib']:.2f} GiB (>{m2['node_limit_gib']:.0f} GiB OOM={m2['triggers_oom']})"
    )

    print("\n=== MODEL 3: Series Churn (500k active, 2 h Head, 3072 B/series) ===")
    for r in data["model3_series_churn"]["rows"]:
        print(
            f"  {r['scenario']:24s} | mult={r['churn_mult']:5.2f}x | "
            f"head={r['head_series']:10,.0f} ({r['dead_series_pct']:4.1f}% dead) | RAM={r['head_ram_gib']:5.2f} GiB"
        )

    m4 = data["model4_four_layer_reduction"]
    print("\n=== MODEL 4: Four-Layer Guardrails & Adaptive Metrics (-72%) ===")
    for r in m4["layers"]:
        print(
            f"  {r['layer']:20s} | series={r['active_series']:10,d} (-{r['reduction_vs_base_pct']:4.1f}%) | "
            f"steady={r['steady_ram_gib']:5.2f} GiB | peak={r['rollout_50pct_h_peak_gib']:5.2f} GiB"
        )
    print(f"  SDK View (30 routes x 4 status x 11 hist series) = {m4['sdk_view_series_per_method']:,} series/method")


def selftest() -> None:
    data = compute_all()

    c = data["model1_cartesian_ladder"]["rows"]
    assert c[3]["active_series"] == 13_200_000
    assert abs(c[3]["ram_3072_gib"] - 37.7655) < 0.005
    assert abs(c[3]["ram_4096_gib"] - 50.3540) < 0.005
    assert c[4]["active_series"] == 132_000_000
    assert abs(c[4]["ram_3072_gib"] - 377.655) < 0.05
    assert abs(c[4]["ram_4096_gib"] - 503.540) < 0.05

    m2 = data["model2_90s_oom_attack"]
    assert m2["new_series_per_s"] == 154_000
    assert m2["new_series_90s"] == 13_860_000
    assert abs(m2["attack_ram_gib"] - 39.6538) < 0.005
    assert abs(m2["total_ram_gib"] - 77.4193) < 0.01
    assert m2["triggers_oom"] is True

    ch = data["model3_series_churn"]["rows"]
    assert [r["churn_mult"] for r in ch] == [1.0, 4.0, 9.0, 25.0]
    assert abs(ch[0]["head_ram_gib"] - 1.4305) < 0.01
    assert abs(ch[1]["head_ram_gib"] - 5.7220) < 0.01
    assert abs(ch[2]["head_ram_gib"] - 12.8746) < 0.01
    assert abs(ch[3]["head_ram_gib"] - 35.7628) < 0.01
    assert abs(ch[3]["dead_series_pct"] - 96.0) < 1e-9

    m4 = data["model4_four_layer_reduction"]
    l4 = m4["layers"][4]
    assert l4["active_series"] == 3_696_000
    assert abs(l4["reduction_vs_base_pct"] - 72.0) < 1e-9
    assert abs(l4["steady_ram_gib"] - 10.5743) < 0.005
    assert abs(l4["rollout_50pct_h_peak_gib"] - 21.1487) < 0.01
    assert m4["sdk_view_series_per_method"] == 1320

    print("calc/07.py selftest: ALL PASS")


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

#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-09: PromQL Rate Windows, Subquery Blowup, Recording Rules & Burn-Rate Alerts.

Covers four quantitative models cited in book/09-promql-recording-burnrate.md:
  1. `extrapolatedRate` boundary extrapolation (15 s scrape: [1m] 45 s span -> 1.333x; [5m] 285 s -> 1.0526x)
     and `rate(sum(x))` false counter-reset spike (10 pods @ 1M -> 1 restarts -> 10x..201x false spike).
  2. Subquery `[1h:10s]` vs `[1h:1m]` vs Recording Rule evaluation load (50,000 series:
     12.0M raw vs 60.0M [1h:1m] vs 360.0M [1h:10s] = 30x vs 0.03M recorded = 12,000x reduction).
  3. Hierarchical Recording Rule `recording_speedup` across 4 scales (100x, 400x, 500x, 2000x).
  4. Multi-Window Multi-Burn-Rate (MWMBR) alerting for 99.9% 30 d SLO (43.2 min budget):
     Tier 1 (14.4x, 1h/5m @ 100x -> fire 8.64 min, budget 2.00%, reset 4.28 min vs 51.36 min tail),
     Tier 2 (6x, 6h/30m @ 10x -> 216 min / 5.00% / 12 min), Tier 3 (1x, 3d/6h @ 2x -> 2160 min / 10% / 180 min).

Standard library only. Run directly:
  python3 calc/09.py
  python3 calc/09.py --selftest
  python3 calc/09.py --json
"""

from __future__ import annotations

import json
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: PromQL Rate Extrapolation & `rate(sum)` False Reset Spike
# ---------------------------------------------------------------------------


def model1_rate_extrapolation_and_order() -> Dict[str, object]:
    scrape_s = 15.0
    extrap_1m = 60.0 / (60.0 - scrape_s)  # 60 / 45 = 1.3333x
    extrap_5m = 300.0 / (300.0 - scrape_s)  # 300 / 285 = 1.0526x

    # 10 pods each at 1,000,000; 1 pod terminates, 9 pods add 5,000 each over 15 s
    true_delta = 9 * 5_000.0  # 45,000
    true_rate = true_delta / scrape_s  # 3,000 req/s
    sum_after = 9 * 1_005_000.0  # 9,045,000 (< 10,000,000 -> treated as reset!)
    false_rate_5m = sum_after / 300.0  # 30,150 req/s (~10x)
    false_rate_15s = sum_after / scrape_s  # 603,000 req/s (201x)

    # 4x scrape_interval rule
    min_windows_s = {f"{s}s": 4 * s for s in [15, 30, 60]}
    return {
        "extrap_1m_factor": extrap_1m,
        "extrap_5m_factor": extrap_5m,
        "min_windows_s": min_windows_s,
        "true_rate_rps": true_rate,
        "false_sum_after_reset": sum_after,
        "false_rate_5m_rps": false_rate_5m,
        "false_5m_mult": false_rate_5m / true_rate,
        "false_rate_15s_rps": false_rate_15s,
        "false_15s_mult": false_rate_15s / true_rate,
    }


# ---------------------------------------------------------------------------
# Model 2: Subquery Scan Amplification vs Recording Rule
# ---------------------------------------------------------------------------


def model2_subquery_amplification() -> Dict[str, object]:
    series = 50_000
    scrape_s = 15
    pts_1h = 3600 // scrape_s  # 240
    pts_5m = 300 // scrape_s  # 20

    raw_1h = series * pts_1h  # 12,000,000
    sub_1m_evals = 3600 // 60  # 60
    sub_1m_samples = series * sub_1m_evals * pts_5m  # 60,000,000
    sub_10s_evals = 3600 // 10  # 360
    sub_10s_samples = series * sub_10s_evals * pts_5m  # 360,000,000
    recorded_1h = 500 * 60  # 30,000

    return {
        "raw_1h_samples": raw_1h,
        "subquery_1h_1m_evals": sub_1m_evals,
        "subquery_1h_1m_samples": sub_1m_samples,
        "subquery_1h_10s_evals": sub_10s_evals,
        "subquery_1h_10s_samples": sub_10s_samples,
        "subquery_10s_vs_raw_mult": sub_10s_samples / raw_1h,
        "recorded_1h_samples": recorded_1h,
        "recorded_vs_10s_reduction": sub_10s_samples / recorded_1h,
    }


# ---------------------------------------------------------------------------
# Model 3: Hierarchical Recording Rule Speedup
# ---------------------------------------------------------------------------


def model3_recording_speedup() -> Dict[str, object]:
    cases = [
        ("zone_rollup_24h", 50_000, 2_000, 24.0, 15.0, 60.0),
        ("triage_6h", 50_000, 500, 6.0, 15.0, 60.0),
        ("l3_to_l2_ns_24h", 200_000, 1_600, 24.0, 15.0, 60.0),
        ("l3_to_l1_slo_24h", 200_000, 400, 24.0, 15.0, 60.0),
    ]
    rows = []
    for name, raw_s, agg_s, hours, scr_s, eval_s in cases:
        win_s = hours * 3600.0
        raw_pts = raw_s * (win_s / scr_s)
        agg_pts = agg_s * (win_s / eval_s)
        rows.append(
            {
                "tier": name,
                "raw_series": raw_s,
                "agg_series": agg_s,
                "hours": hours,
                "raw_samples": raw_pts,
                "agg_samples": agg_pts,
                "speedup": raw_pts / agg_pts,
            }
        )
    return {"rows": rows}


# ---------------------------------------------------------------------------
# Model 4: Multi-Window Multi-Burn-Rate (MWMBR) Alerting (99.9%, 30 d SLO)
# ---------------------------------------------------------------------------


def model4_burn_rate_alerts() -> Dict[str, object]:
    slo_pct = 99.9
    period_days = 30.0
    period_min = period_days * 1440.0
    error_budget_min = period_min * (1.0 - slo_pct / 100.0)  # 43.2 min

    tiers = [
        ("Tier1_Page_1h_5m", 14.4, 60.0, 5.0, 100.0),
        ("Tier2_Page_6h_30m", 6.0, 360.0, 30.0, 10.0),
        ("Tier3_Ticket_3d_6h", 1.0, 4320.0, 360.0, 2.0),
    ]
    rows = []
    for name, thresh, long_m, short_m, actual in tiers:
        fire_min = long_m * (thresh / actual)
        budget_pct = ((actual * fire_min) / period_min) * 100.0
        reset_min = short_m * (1.0 - thresh / actual)
        single_long_tail_min = long_m * (1.0 - thresh / actual)
        rows.append(
            {
                "tier": name,
                "burn_thresh": thresh,
                "long_min": long_m,
                "short_min": short_m,
                "actual_burn": actual,
                "fire_min": fire_min,
                "budget_spent_pct": budget_pct,
                "reset_min": reset_min,
                "single_long_tail_min": single_long_tail_min,
            }
        )
    return {
        "slo_pct": slo_pct,
        "period_days": period_days,
        "error_budget_min": error_budget_min,
        "rows": rows,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-09",
        "model1_rate_extrapolation_and_order": model1_rate_extrapolation_and_order(),
        "model2_subquery_amplification": model2_subquery_amplification(),
        "model3_recording_speedup": model3_recording_speedup(),
        "model4_burn_rate_alerts": model4_burn_rate_alerts(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_rate_extrapolation_and_order"]
    print("=== MODEL 1: PromQL Rate Extrapolation & rate(sum) False Reset ===")
    print(
        f"  15 s scrape extrap: [1m]={m1['extrap_1m_factor']:.4f}x, [5m]={m1['extrap_5m_factor']:.4f}x | "
        f"min 4x windows={m1['min_windows_s']}"
    )
    print(
        f"  rate(sum) pod restart: true={m1['true_rate_rps']:,.0f}/s vs "
        f"false [5m]={m1['false_rate_5m_rps']:,.0f}/s ({m1['false_5m_mult']:.2f}x), "
        f"[15s]={m1['false_rate_15s_rps']:,.0f}/s ({m1['false_15s_mult']:.0f}x)"
    )

    m2 = data["model2_subquery_amplification"]
    print("\n=== MODEL 2: Subquery [1h:10s] Amplification (50k series) ===")
    print(
        f"  raw={m2['raw_1h_samples']/1e6:.1f}M | [1h:1m]={m2['subquery_1h_1m_samples']/1e6:.1f}M | "
        f"[1h:10s]={m2['subquery_1h_10s_samples']/1e6:.1f}M ({m2['subquery_10s_vs_raw_mult']:.0f}x) | "
        f"recorded={m2['recorded_1h_samples']/1e6:.2f}M ({m2['recorded_vs_10s_reduction']:,.0f}x less)"
    )

    print("\n=== MODEL 3: Hierarchical Recording Rule Speedup ===")
    for r in data["model3_recording_speedup"]["rows"]:
        print(
            f"  {r['tier']:18s} | {r['raw_series']:7,d}->{r['agg_series']:5,d} ({r['hours']:2.0f} h) | "
            f"{r['raw_samples']:13,.0f} -> {r['agg_samples']:9,.0f} ({r['speedup']:6.1f}x)"
        )

    m4 = data["model4_burn_rate_alerts"]
    print(f"\n=== MODEL 4: Multi-Window Burn-Rate Alerts (SLO {m4['slo_pct']}%, budget {m4['error_budget_min']:.1f} min/30d) ===")
    for r in m4["rows"]:
        print(
            f"  {r['tier']:18s} | thr={r['burn_thresh']:4.1f}x @ act={r['actual_burn']:5.1f}x -> "
            f"fire={r['fire_min']:7.2f} min | budget={r['budget_spent_pct']:5.2f}% | "
            f"reset={r['reset_min']:6.2f} min (1-win tail {r['single_long_tail_min']:.2f} min)"
        )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_rate_extrapolation_and_order"]
    assert abs(m1["extrap_1m_factor"] - 4.0 / 3.0) < 1e-9
    assert abs(m1["extrap_5m_factor"] - 300.0 / 285.0) < 1e-9
    assert abs(m1["false_15s_mult"] - 201.0) < 1e-9

    m2 = data["model2_subquery_amplification"]
    assert m2["raw_1h_samples"] == 12_000_000
    assert m2["subquery_1h_1m_samples"] == 60_000_000
    assert m2["subquery_1h_10s_samples"] == 360_000_000
    assert m2["subquery_10s_vs_raw_mult"] == 30.0
    assert m2["recorded_1h_samples"] == 30_000
    assert m2["recorded_vs_10s_reduction"] == 12_000.0

    r = data["model3_recording_speedup"]["rows"]
    assert [x["speedup"] for x in r] == [100.0, 400.0, 500.0, 2000.0]
    assert r[2]["raw_samples"] == 1_152_000_000
    assert r[2]["agg_samples"] == 2_304_000
    assert r[3]["agg_samples"] == 576_000

    m4 = data["model4_burn_rate_alerts"]
    assert abs(m4["error_budget_min"] - 43.2) < 1e-6
    t1, t2, t3 = m4["rows"]
    assert abs(t1["fire_min"] - 8.64) < 1e-6
    assert abs(t1["budget_spent_pct"] - 2.0) < 1e-6
    assert abs(t1["reset_min"] - 4.28) < 1e-6
    assert abs(t1["single_long_tail_min"] - 51.36) < 1e-6
    assert abs(t2["fire_min"] - 216.0) < 1e-6
    assert abs(t2["budget_spent_pct"] - 5.0) < 1e-6
    assert abs(t2["reset_min"] - 12.0) < 1e-6
    assert abs(t3["fire_min"] - 2160.0) < 1e-6
    assert abs(t3["budget_spent_pct"] - 10.0) < 1e-6
    assert abs(t3["reset_min"] - 180.0) < 1e-6

    print("calc/09.py selftest: ALL PASS")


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

#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-12: Distributed Tracing, Tail Sampling Pool, Error Storms & spanmetrics.

Covers four quantitative models cited in book/12-distributed-tracing-sampling.md:
  1. Head vs Tail sampling recall & state-pool memory (`tail_sample`: 200k spans/s, 15 s wait,
     1024 B/span -> 2.86 GiB net state / 7.15 GiB w/ 2.5x GC; 1.5% bad + 1% base = 2.485% keep ->
     107.35 GB/day vs 100% raw 4,320 GB/day vs 1% Head 43.20 GB/day vs 0.01% Dapper 0.43 GB/day).
  2. Tier-2 consistent-hash scale-out remap (8 -> 10 pods = 20% ring movement) and `num_traces`
     ring sizing (300k active trees: 4 pods = 75k > 50k default eviction vs 8 pods * 1.5x <= 60k).
  3. 40% error storm write amplification (p_bad = 0.5..40% -> 64.58..1753.92 GB/day = 16.3x) and
     `composite` rate cap (15,000 spans/s = 1,875/pod x 8 = 324.0 GB/day; 55% / 30% / 15% split).
  4. Post-sampling `spanmetrics` denominator distortion (real 1.50% error -> fake 60.4%).

Standard library only. Run directly:
  python3 calc/12.py
  python3 calc/12.py --selftest
  python3 calc/12.py --json
"""

from __future__ import annotations

import json
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Head vs Tail Sampling State Pool & Daily Storage
# ---------------------------------------------------------------------------


def tail_budget(
    spans_s: float,
    wait_s: float,
    mem_b: float,
    bad_pct: float,
    base_pct: float,
    disk_b: float = 250.0,
) -> Dict[str, float]:
    p_bad = bad_pct / 100.0
    p_base = base_pct / 100.0
    ram_gib = (spans_s * wait_s * mem_b) / (1024.0**3)
    f_keep = p_bad + (1.0 - p_bad) * p_base
    gb_day = (spans_s * 86400.0 * f_keep * disk_b) / 1e9
    return {
        "spans_s": spans_s,
        "wait_s": wait_s,
        "router_ram_gib": ram_gib,
        "physical_ram_2.5x_gib": ram_gib * 2.5,
        "keep_pct": f_keep * 100.0,
        "drop_pct": (1.0 - f_keep) * 100.0,
        "retained_gb_day": gb_day,
    }


def model1_head_vs_tail() -> Dict[str, object]:
    raw_100pct_gb = (200_000.0 * 86400.0 * 250.0) / 1e9  # 4,320.0 GB/day
    dapper_001_gb = raw_100pct_gb * 0.0001  # 0.432 GB/day
    head_1pct_gb = raw_100pct_gb * 0.01  # 43.20 GB/day

    tiers = {
        "small_50k_15s": tail_budget(50_000, 15, 1024, 1.5, 1.0),
        "std_200k_15s": tail_budget(200_000, 15, 1024, 1.5, 1.0),
        "std_200k_30s": tail_budget(200_000, 30, 1024, 1.5, 1.0),
        "large_1M_15s": tail_budget(1_000_000, 15, 1024, 1.5, 1.0),
    }
    return {
        "raw_100pct_gb_day": raw_100pct_gb,
        "dapper_0.01pct_gb_day": dapper_001_gb,
        "head_1pct_gb_day": head_1pct_gb,
        "tail_tiers": tiers,
    }


# ---------------------------------------------------------------------------
# Model 2: Tier-2 Rehash Remap & `num_traces` Eviction Sizing
# ---------------------------------------------------------------------------


def model2_rehash_and_num_traces() -> Dict[str, object]:
    old_pods, new_pods = 8, 10
    remap_pct = ((new_pods - old_pods) / new_pods) * 100.0

    # 200k spans/s / 10 spans/trace = 20,000 traces/s; 15 s wait -> 300,000 concurrent traces
    traces_s = 20_000
    wait_s = 15
    active_traces = traces_s * wait_s
    per_pod_4 = active_traces / 4
    per_pod_8 = active_traces / 8
    rec_num_traces_8 = per_pod_8 * 1.5
    return {
        "scale_8_to_10_remap_pct": remap_pct,
        "active_traces_15s": active_traces,
        "per_pod_at_4_pods": per_pod_4,
        "exceeds_default_50k_at_4_pods": per_pod_4 > 50_000,
        "per_pod_at_8_pods": per_pod_8,
        "recommended_num_traces_8_pods_1.5x": rec_num_traces_8,
    }


# ---------------------------------------------------------------------------
# Model 3: 40% Error Storm Amplification & `composite` Rate Cap
# ---------------------------------------------------------------------------


def model3_error_storm_and_cap() -> Dict[str, object]:
    baseline_gb = tail_budget(200_000, 15, 1024, 1.5, 1.0)["retained_gb_day"]
    rows = []
    for bad_pct in [0.5, 1.5, 5.0, 15.0, 40.0]:
        tb = tail_budget(200_000, 15, 1024, bad_pct, 1.0)
        rows.append(
            {
                "bad_pct": bad_pct,
                "keep_pct": tb["keep_pct"],
                "retained_gb_day": tb["retained_gb_day"],
                "amp_vs_1.5pct": tb["retained_gb_day"] / baseline_gb,
            }
        )

    cap_spans_s = 15_000.0
    pods = 8
    cap_per_pod = cap_spans_s / pods
    cap_gb_day = (cap_spans_s * 86400.0 * 250.0) / 1e9
    return {
        "rows": rows,
        "composite_cap_spans_s": cap_spans_s,
        "composite_cap_per_pod": cap_per_pod,
        "composite_cap_gb_day": cap_gb_day,
        "alloc_errors_55pct_spans_s": cap_spans_s * 0.55,
        "alloc_slow_30pct_spans_s": cap_spans_s * 0.30,
        "alloc_healthy_15pct_spans_s": cap_spans_s * 0.15,
    }


# ---------------------------------------------------------------------------
# Model 4: Post-Sampling `spanmetrics` Denominator Distortion
# ---------------------------------------------------------------------------


def model4_spanmetrics_distortion() -> Dict[str, object]:
    p_bad = 0.015
    p_base = 0.010
    f_keep = p_bad + (1.0 - p_bad) * p_base  # 0.02485
    post_sampling_err_pct = (p_bad / f_keep) * 100.0
    return {
        "true_error_pct": p_bad * 100.0,
        "effective_keep_pct": f_keep * 100.0,
        "post_sampling_fake_error_pct": post_sampling_err_pct,
        "distortion_mult": post_sampling_err_pct / (p_bad * 100.0),
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-12",
        "model1_head_vs_tail": model1_head_vs_tail(),
        "model2_rehash_and_num_traces": model2_rehash_and_num_traces(),
        "model3_error_storm_and_cap": model3_error_storm_and_cap(),
        "model4_spanmetrics_distortion": model4_spanmetrics_distortion(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_head_vs_tail"]
    print("=== MODEL 1: Head vs Tail Sampling Storage & State Pool ===")
    print(
        f"  200k spans/s: 100% raw={m1['raw_100pct_gb_day']:,.2f} GB/d | "
        f"1% Head={m1['head_1pct_gb_day']:.2f} GB/d | 0.01% Dapper={m1['dapper_0.01pct_gb_day']:.2f} GB/d"
    )
    for name, r in m1["tail_tiers"].items():
        print(
            f"  {name:14s} | state={r['router_ram_gib']:5.2f} GiB (2.5x={r['physical_ram_2.5x_gib']:5.2f} GiB) | "
            f"keep={r['keep_pct']:.2f}% | disk={r['retained_gb_day']:6.2f} GB/d"
        )

    m2 = data["model2_rehash_and_num_traces"]
    print("\n=== MODEL 2: Tier-2 Scale-Out Rehash & num_traces Sizing ===")
    print(
        f"  8->10 pods remaps {m2['scale_8_to_10_remap_pct']:.1f}% | active 15 s={m2['active_traces_15s']:,} | "
        f"4 pods={m2['per_pod_at_4_pods']:,.0f}/pod (evicts>50k!) vs 8 pods 1.5x={m2['recommended_num_traces_8_pods_1.5x']:,.0f}/pod"
    )

    m3 = data["model3_error_storm_and_cap"]
    print("\n=== MODEL 3: Error Storm Amplification & composite Rate Cap ===")
    for r in m3["rows"]:
        print(
            f"  bad={r['bad_pct']:4.1f}% | keep={r['keep_pct']:5.2f}% | "
            f"disk={r['retained_gb_day']:7.2f} GB/d ({r['amp_vs_1.5pct']:5.2f}x vs steady)"
        )
    print(
        f"  composite cap={m3['composite_cap_spans_s']:,.0f} spans/s ({m3['composite_cap_per_pod']:.0f}/pod x 8) = "
        f"{m3['composite_cap_gb_day']:.1f} GB/d (err={m3['alloc_errors_55pct_spans_s']:.0f}, slow={m3['alloc_slow_30pct_spans_s']:.0f}, base={m3['alloc_healthy_15pct_spans_s']:.0f})"
    )

    m4 = data["model4_spanmetrics_distortion"]
    print("\n=== MODEL 4: Post-Sampling spanmetrics Denominator Distortion ===")
    print(
        f"  true error={m4['true_error_pct']:.2f}% / keep={m4['effective_keep_pct']:.3f}% -> "
        f"fake panel error={m4['post_sampling_fake_error_pct']:.1f}% ({m4['distortion_mult']:.1f}x distortion)"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_head_vs_tail"]
    assert abs(m1["raw_100pct_gb_day"] - 4320.0) < 1e-6
    assert abs(m1["dapper_0.01pct_gb_day"] - 0.432) < 1e-6
    assert abs(m1["head_1pct_gb_day"] - 43.20) < 1e-6
    std = m1["tail_tiers"]["std_200k_15s"]
    assert abs(std["router_ram_gib"] - 2.8610) < 0.005
    assert abs(std["physical_ram_2.5x_gib"] - 7.1526) < 0.01
    assert abs(std["keep_pct"] - 2.485) < 1e-6
    assert abs(std["retained_gb_day"] - 107.352) < 0.01
    assert abs(m1["tail_tiers"]["std_200k_30s"]["router_ram_gib"] - 5.722) < 0.01
    assert abs(m1["tail_tiers"]["large_1M_15s"]["router_ram_gib"] - 14.305) < 0.01
    assert abs(m1["tail_tiers"]["large_1M_15s"]["retained_gb_day"] - 536.76) < 0.05

    m2 = data["model2_rehash_and_num_traces"]
    assert abs(m2["scale_8_to_10_remap_pct"] - 20.0) < 1e-9
    assert m2["exceeds_default_50k_at_4_pods"] is True
    assert abs(m2["recommended_num_traces_8_pods_1.5x"] - 56_250.0) < 1e-9

    m3 = data["model3_error_storm_and_cap"]
    assert abs(m3["rows"][0]["retained_gb_day"] - 64.584) < 0.01
    assert abs(m3["rows"][4]["retained_gb_day"] - 1753.92) < 0.05
    assert abs(m3["rows"][4]["amp_vs_1.5pct"] - 16.338) < 0.05
    assert abs(m3["composite_cap_gb_day"] - 324.0) < 1e-6
    assert abs(m3["composite_cap_per_pod"] - 1875.0) < 1e-6

    m4 = data["model4_spanmetrics_distortion"]
    assert abs(m4["post_sampling_fake_error_pct"] - 60.3622) < 0.05

    print("calc/12.py selftest: ALL PASS")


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

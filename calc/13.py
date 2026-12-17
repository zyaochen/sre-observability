#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-13: Multi-POP Quorum, Two-Tier Synthetics, W3C Timing & Blackhole Detection.

Covers four quantitative models cited in book/13-synthetic-rum-blackbox.md:
  1. Multi-POP `k-of-n` binomial quorum (`probe_quorum`, p = 2%, d = 85%, 15 s period = 2,102,400 rounds/yr):
     global 1..5-of-5 (3-of-5 -> 0.0078% FA, 2.66% MD, 2-round = 0.01/yr, <60 s detection;
     1-of-5 -> 9.6079% FA, 19,408/yr; 5-of-5 -> 55.63% MD) & regional 2-of-3 (0.1184% FA, 3-round = 0.0035/yr).
  2. Two-tier synthetic probe overhead (`blackbox_exporter` 2 MiB vs Playwright 350 MiB = 175x; 90% RAM saved).
  3. W3C Navigation Timing 6-phase cross-ocean cold load breakdown (1,280 ms = 120 DNS + 140 TCP + 220 TLS
     + 340 TTFB + 200 Transfer + 260 DOM).
  4. Conditional origin SLI masking & regional blackhole WoW `-40%` traffic drop (beats 20 min RUM lag).

Standard library only. Run directly:
  python3 calc/13.py
  python3 calc/13.py --selftest
  python3 calc/13.py --json
"""

from __future__ import annotations

import json
import math
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Global k-of-5 & Regional 2-of-3 Binomial Quorum
# ---------------------------------------------------------------------------


def quorum_stats(k: int, n: int, p_fp: float, p_det: float) -> Dict[str, float]:
    fa = sum(math.comb(n, i) * (p_fp**i) * ((1.0 - p_fp) ** (n - i)) for i in range(k, n + 1))
    md = sum(math.comb(n, i) * (p_det**i) * ((1.0 - p_det) ** (n - i)) for i in range(0, k))
    return {"k": k, "n": n, "fa": fa, "md": md}


def model1_probe_quorum() -> Dict[str, object]:
    p_fp, p_det = 0.02, 0.85
    rounds_per_yr = (365 * 86400) // 15  # 2,102,400

    global_rows = []
    for k in range(1, 6):
        q = quorum_stats(k, 5, p_fp, p_det)
        fa2 = q["fa"] ** 2
        global_rows.append(
            {
                "rule": f"{k}-of-5",
                "k": k,
                "single_fa_pct": q["fa"] * 100.0,
                "single_md_pct": q["md"] * 100.0,
                "two_round_fa": fa2,
                "false_pages_per_yr": fa2 * rounds_per_yr,
            }
        )

    reg = quorum_stats(2, 3, p_fp, p_det)
    reg_3round_yr = (reg["fa"] ** 3) * rounds_per_yr
    worst_detect_s = 5 + 15 + 15 + 15  # timeout + scrape + for + eval = 50 s

    return {
        "rounds_per_yr_15s": rounds_per_yr,
        "global_5pop": global_rows,
        "regional_2of3_fa_pct": reg["fa"] * 100.0,
        "regional_2of3_md_pct": reg["md"] * 100.0,
        "regional_2of3_3round_yr": reg_3round_yr,
        "global_3of5_worst_detect_s": worst_detect_s,
    }


# ---------------------------------------------------------------------------
# Model 2: Two-Tier Synthetic Resource Ratio
# ---------------------------------------------------------------------------


def model2_two_tier_probe_cost() -> Dict[str, object]:
    blackbox_mib = 2.0
    playwright_mib = 350.0
    ratio = playwright_mib / blackbox_mib

    # Compare 50 endpoints all-Playwright vs 50 Blackbox + 5 Playwright core journeys
    all_pw_mib = 50 * playwright_mib
    tiered_mib = 50 * blackbox_mib + 5 * playwright_mib
    ram_saving_pct = (1.0 - tiered_mib / all_pw_mib) * 100.0
    return {
        "blackbox_mib": blackbox_mib,
        "playwright_mib": playwright_mib,
        "ram_ratio": ratio,
        "all_playwright_50ep_mib": all_pw_mib,
        "tiered_50bb_5pw_mib": tiered_mib,
        "ram_saving_pct": ram_saving_pct,
    }


# ---------------------------------------------------------------------------
# Model 3: W3C Navigation Timing 6-Phase Cross-Ocean Cold Load (1,280 ms)
# ---------------------------------------------------------------------------


def model3_w3c_timing_breakdown() -> Dict[str, object]:
    phases = [
        ("dns_resolve", 120.0),
        ("tcp_connect", 140.0),
        ("tls_handshake", 220.0),
        ("ttfb_processing", 340.0),
        ("body_transfer", 200.0),
        ("dom_mount", 260.0),
    ]
    total_ms = sum(d for _, d in phases)
    net_tls_ms = 120.0 + 140.0 + 220.0
    server_xfer_ms = 340.0 + 200.0
    return {
        "total_ms": total_ms,
        "network_tls_ms": net_tls_ms,
        "server_transfer_ms": server_xfer_ms,
        "dom_mount_ms": 260.0,
        "phases": [
            {"phase": name, "dur_ms": ms, "share_pct": (ms / total_ms) * 100.0}
            for name, ms in phases
        ],
    }


# ---------------------------------------------------------------------------
# Model 4: Conditional Origin SLI Masking & Regional Blackhole WoW Drop
# ---------------------------------------------------------------------------


def model4_origin_sli_and_blackhole() -> Dict[str, object]:
    # 40% regional blackhole: P(reach) = 0.60, origin 5xx = 0.04%
    p_reach = 0.60
    sli_origin = 0.9996
    p_user_success = p_reach * sli_origin

    wow_ratios = [
        ("00:00", 1.00),
        ("00:05", 0.99),
        ("00:10", 0.60),
        ("00:15", 0.58),
        ("00:20", 0.59),
        ("00:25", 0.60),
        ("00:30", 0.99),
    ]
    alert_threshold = 0.65
    triggered = [t for t, r in wow_ratios if r < alert_threshold]
    return {
        "origin_sli_pct": sli_origin * 100.0,
        "true_user_success_pct": p_user_success * 100.0,
        "blind_gap_pct": (sli_origin - p_user_success) * 100.0,
        "wow_alert_threshold": alert_threshold,
        "first_trigger_utc": triggered[0],
        "rum_offline_flush_utc": "00:30",
        "wow_advantage_min": 20.0,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-13",
        "model1_probe_quorum": model1_probe_quorum(),
        "model2_two_tier_probe_cost": model2_two_tier_probe_cost(),
        "model3_w3c_timing_breakdown": model3_w3c_timing_breakdown(),
        "model4_origin_sli_and_blackhole": model4_origin_sli_and_blackhole(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_probe_quorum"]
    print(f"=== MODEL 1: Multi-POP Quorum (15 s = {m1['rounds_per_yr_15s']:,} rounds/yr, p=2%, d=85%) ===")
    for r in m1["global_5pop"]:
        print(
            f"  {r['rule']:6s} | 1-rnd FA={r['single_fa_pct']:7.4f}% | MD={r['single_md_pct']:5.2f}% | "
            f"2-rnd false/yr={r['false_pages_per_yr']:9.2f}"
        )
    print(
        f"  regional 2-of-3: FA={m1['regional_2of3_fa_pct']:.4f}%, MD={m1['regional_2of3_md_pct']:.2f}%, "
        f"3-rnd false/yr={m1['regional_2of3_3round_yr']:.4f} | 3-of-5 worst detect={m1['global_3of5_worst_detect_s']} s"
    )

    m2 = data["model2_two_tier_probe_cost"]
    print("\n=== MODEL 2: Two-Tier Synthetic Resource Budget ===")
    print(
        f"  Playwright {m2['playwright_mib']:.0f} MiB / Blackbox {m2['blackbox_mib']:.0f} MiB = {m2['ram_ratio']:.0f}x | "
        f"50 BB + 5 PW = {m2['tiered_50bb_5pw_mib']:,.0f} MiB vs all PW {m2['all_playwright_50ep_mib']:,.0f} MiB (-{m2['ram_saving_pct']:.1f}%)"
    )

    m3 = data["model3_w3c_timing_breakdown"]
    print(f"\n=== MODEL 3: W3C Navigation Timing 6-Phase Load ({m3['total_ms']:,.0f} ms) ===")
    for p in m3["phases"]:
        print(f"  {p['phase']:16s} | {p['dur_ms']:5.0f} ms ({p['share_pct']:4.1f}%)")

    m4 = data["model4_origin_sli_and_blackhole"]
    print("\n=== MODEL 4: Conditional Origin SLI vs Regional Blackhole (-40% WoW) ===")
    print(
        f"  origin SLI={m4['origin_sli_pct']:.2f}% vs true user={m4['true_user_success_pct']:.2f}% "
        f"(blind gap={m4['blind_gap_pct']:.2f}%) | WoW triggers at {m4['first_trigger_utc']} vs RUM {m4['rum_offline_flush_utc']} ({m4['wow_advantage_min']:.0f} min earlier)"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_probe_quorum"]
    assert m1["rounds_per_yr_15s"] == 2_102_400
    g = m1["global_5pop"]
    assert abs(g[0]["single_fa_pct"] - 9.6079) < 0.001
    assert abs(g[0]["false_pages_per_yr"] - 19_408.0) < 2.0
    assert abs(g[1]["single_fa_pct"] - 0.3842) < 0.001
    assert abs(g[1]["false_pages_per_yr"] - 31.03) < 0.1
    assert abs(g[2]["single_fa_pct"] - 0.00776) < 0.0001
    assert abs(g[2]["single_md_pct"] - 2.6606) < 0.01
    assert abs(g[2]["false_pages_per_yr"] - 0.0127) < 0.002
    assert abs(g[3]["single_md_pct"] - 16.484) < 0.01
    assert abs(g[4]["single_md_pct"] - 55.629) < 0.01
    assert abs(m1["regional_2of3_fa_pct"] - 0.1184) < 0.001
    assert abs(m1["regional_2of3_md_pct"] - 6.075) < 0.01
    assert abs(m1["regional_2of3_3round_yr"] - 0.00349) < 0.0001
    assert m1["global_3of5_worst_detect_s"] == 50

    m2 = data["model2_two_tier_probe_cost"]
    assert m2["ram_ratio"] == 175.0
    assert abs(m2["ram_saving_pct"] - 89.4286) < 0.1

    m3 = data["model3_w3c_timing_breakdown"]
    assert m3["total_ms"] == 1280.0
    assert m3["network_tls_ms"] == 480.0
    assert m3["server_transfer_ms"] == 540.0

    m4 = data["model4_origin_sli_and_blackhole"]
    assert abs(m4["true_user_success_pct"] - 59.976) < 0.01
    assert m4["first_trigger_utc"] == "00:10"

    print("calc/13.py selftest: ALL PASS")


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

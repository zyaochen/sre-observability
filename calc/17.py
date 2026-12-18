#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-17: Dashboard Cognitive Load, Fanout Speedup, Smoothing & WCAG Contrast.

Covers four quantitative models cited in book/17-dashboard-cognitive-load.md:
  1. Hick-Hyman + scroll-reread triage time (`T_triage(N) = 2.0 + 1.2*log2(N+1) + N*tau*(1+gamma)`):
     6-panel L0 = 10.8 s (~11 s <= 15 s) vs 80-panel Christmas tree = 199.7 s (~200 s, 18.5x slower),
     and 3-hop deterministic drill-down = 90 s.
  2. Query fanout & Recording Rule speedup (`recording_speedup`: 200k raw @ 15 s x 24 h = 1.152B samples;
     10 responders x 20 heavy panels = 2.304e11 samples vs 400 `slo:*` @ 60 s = 576k -> 2000.0x speedup;
     6-panel L0 = 3.456M samples).
  3. Window smoothing dilution `E_true * min(1, dt/W)` (5 min 100% outage -> 1h = 8.33%, 2h = 4.17%;
     30 d @ 900 maxDataPoints -> 48 min step = 10.42%) & non-zero Y-axis Tufte Lie Factor (10,000x).
  4. WCAG 2.1 relative luminance contrast ratio: red #FF0000 vs green #00FF00 (2.91:1 < 3:1) vs
     Okabe-Ito #0072B2 / #D55E00 on white (5.32:1 / 3.82:1 >= 3:1; pair luminance 1.31:1 -> dual channel).

Standard library only. Run directly:
  python3 calc/17.py
  python3 calc/17.py --selftest
  python3 calc/17.py --json
"""

from __future__ import annotations

import json
import math
import sys
from typing import Dict, List, Tuple


# ---------------------------------------------------------------------------
# Model 1: Hick-Hyman + Scroll Cognitive Load Triage Time
# ---------------------------------------------------------------------------


def triage_time_s(n_panels: int, tau_scan: float, gamma_scroll: float) -> float:
    return 2.0 + 1.2 * math.log2(n_panels + 1) + n_panels * tau_scan * (1.0 + gamma_scroll)


def model1_cognitive_load() -> Dict[str, object]:
    l0_6 = triage_time_s(6, 0.9, 0.0)
    tree_80 = triage_time_s(80, 1.8, 0.32)
    drilldown_3hop_s = 15 + 30 + 30 + 15  # L0(15) + L1(30) + L2(30) + Exemplar(15) = 90 s
    return {
        "l0_6panels_s": l0_6,
        "tree_80panels_s": tree_80,
        "degradation_mult": tree_80 / l0_6,
        "drilldown_3hop_total_s": drilldown_3hop_s,
    }


# ---------------------------------------------------------------------------
# Model 2: Dashboard Query Fanout & 2,000x Recording Rule Speedup
# ---------------------------------------------------------------------------


def model2_fanout_and_speedup() -> Dict[str, object]:
    raw_series = 200_000
    agg_series = 400
    win_s = 24.0 * 3600.0
    raw_samples = raw_series * (win_s / 15.0)  # 1,152,000,000
    agg_samples = agg_series * (win_s / 60.0)  # 576,000
    speedup = raw_samples / agg_samples  # 2000.0

    storm_10users_20panels = 10 * 20 * raw_samples  # 2.304e11
    l0_6panels_samples = 6 * agg_samples  # 3,456,000
    return {
        "queries_80panels_x2": 80 * 2,
        "raw_24h_samples_per_panel": raw_samples,
        "recorded_24h_samples_per_panel": agg_samples,
        "speedup_x": speedup,
        "war_room_10x20_samples": storm_10users_20panels,
        "l0_6panels_total_samples": l0_6panels_samples,
    }


# ---------------------------------------------------------------------------
# Model 3: Window Smoothing Dilution, maxDataPoints & Lie Factor
# ---------------------------------------------------------------------------


def model3_smoothing_and_lie_factor() -> Dict[str, object]:
    outage_min = 5.0
    true_err_pct = 100.0
    rows = []
    for w_min in [1.0, 5.0, 15.0, 30.0, 60.0, 120.0]:
        peak = true_err_pct * min(1.0, outage_min / w_min)
        rows.append(
            {
                "window_min": w_min,
                "displayed_peak_pct": peak,
                "below_20pct_line": peak < 20.0,
            }
        )

    # 30 days @ maxDataPoints = 900 -> step = 48 min
    step_30d_min = (30.0 * 86400.0 / 900.0) / 60.0
    peak_30d_auto = true_err_pct * min(1.0, outage_min / step_30d_min)

    # Non-zero Y-axis [99.91%, 99.92%]: 0.01% change -> 100% canvas height
    lie_factor = 100.0 / 0.01
    return {
        "outage_min": outage_min,
        "window_rows": rows,
        "step_30d_900px_min": step_30d_min,
        "peak_30d_auto_pct": peak_30d_auto,
        "nonzero_axis_lie_factor": lie_factor,
    }


# ---------------------------------------------------------------------------
# Model 4: WCAG 2.1 Relative Luminance Contrast & Okabe-Ito Palette
# ---------------------------------------------------------------------------


def _channel_lin(c_hex: int) -> float:
    s = c_hex / 255.0
    return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4


def wcag_contrast(rgb1: Tuple[int, int, int], rgb2: Tuple[int, int, int]) -> float:
    l1 = 0.2126 * _channel_lin(rgb1[0]) + 0.7152 * _channel_lin(rgb1[1]) + 0.0722 * _channel_lin(rgb1[2])
    l2 = 0.2126 * _channel_lin(rgb2[0]) + 0.7152 * _channel_lin(rgb2[1]) + 0.0722 * _channel_lin(rgb2[2])
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def model4_wcag_palette() -> Dict[str, object]:
    red = (0xFF, 0x00, 0x00)
    green = (0x00, 0xFF, 0x00)
    blue_oi = (0x00, 0x72, 0xB2)
    verm_oi = (0xD5, 0x5E, 0x00)
    white = (0xFF, 0xFF, 0xFF)
    return {
        "red_vs_green_contrast": wcag_contrast(red, green),
        "okabe_blue_vs_vermilion_contrast": wcag_contrast(blue_oi, verm_oi),
        "okabe_blue_on_white_contrast": wcag_contrast(blue_oi, white),
        "okabe_vermilion_on_white_contrast": wcag_contrast(verm_oi, white),
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-17",
        "model1_cognitive_load": model1_cognitive_load(),
        "model2_fanout_and_speedup": model2_fanout_and_speedup(),
        "model3_smoothing_and_lie_factor": model3_smoothing_and_lie_factor(),
        "model4_wcag_palette": model4_wcag_palette(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_cognitive_load"]
    print("=== MODEL 1: Cognitive Load Triage Time (Hick-Hyman + Scroll) ===")
    print(
        f"  L0 (6 panels)={m1['l0_6panels_s']:.2f} s vs 80-panel wall={m1['tree_80panels_s']:.2f} s "
        f"({m1['degradation_mult']:.1f}x slower) | 3-hop drill-down={m1['drilldown_3hop_total_s']} s"
    )

    m2 = data["model2_fanout_and_speedup"]
    print("\n=== MODEL 2: Query Fanout & Recording Rule Speedup (24 h) ===")
    print(
        f"  raw={m2['raw_24h_samples_per_panel']/1e9:.3f}B vs recorded={m2['recorded_24h_samples_per_panel']/1e3:.0f}k "
        f"({m2['speedup_x']:.1f}x) | 10x20 war-room={m2['war_room_10x20_samples']:.3e} vs 6-panel L0={m2['l0_6panels_total_samples']:,.0f}"
    )

    m3 = data["model3_smoothing_and_lie_factor"]
    print("\n=== MODEL 3: 5 min 100% Outage Smoothing Dilution & Lie Factor ===")
    for r in m3["window_rows"]:
        print(
            f"  W={r['window_min']:5.0f} min | displayed peak={r['displayed_peak_pct']:6.2f}% | "
            f"missed(<20%)={r['below_20pct_line']}"
        )
    print(
        f"  30 d @ 900 px -> step={m3['step_30d_900px_min']:.0f} min (peak={m3['peak_30d_auto_pct']:.2f}%) | "
        f"non-zero Y Lie Factor={m3['nonzero_axis_lie_factor']:,.0f}x"
    )

    m4 = data["model4_wcag_palette"]
    print("\n=== MODEL 4: WCAG 2.1 Relative Luminance Contrast ===")
    print(
        f"  #FF0000/#00FF00={m4['red_vs_green_contrast']:.2f}:1 (<3:1) | "
        f"Okabe #0072B2/#D55E00={m4['okabe_blue_vs_vermilion_contrast']:.2f}:1 | "
        f"on white: blue={m4['okabe_blue_on_white_contrast']:.2f}:1, vermilion={m4['okabe_vermilion_on_white_contrast']:.2f}:1"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_cognitive_load"]
    assert abs(m1["l0_6panels_s"] - 10.7688) < 0.05
    assert abs(m1["tree_80panels_s"] - 199.688) < 0.1
    assert abs(m1["degradation_mult"] - 18.54) < 0.1
    assert m1["drilldown_3hop_total_s"] == 90

    m2 = data["model2_fanout_and_speedup"]
    assert m2["raw_24h_samples_per_panel"] == 1_152_000_000
    assert m2["recorded_24h_samples_per_panel"] == 576_000
    assert m2["speedup_x"] == 2000.0
    assert m2["l0_6panels_total_samples"] == 3_456_000

    m3 = data["model3_smoothing_and_lie_factor"]
    peaks = [round(r["displayed_peak_pct"], 2) for r in m3["window_rows"]]
    assert peaks == [100.0, 100.0, 33.33, 16.67, 8.33, 4.17]
    assert abs(m3["step_30d_900px_min"] - 48.0) < 1e-6
    assert m3["nonzero_axis_lie_factor"] == 10_000.0

    m4 = data["model4_wcag_palette"]
    assert abs(m4["red_vs_green_contrast"] - 2.91) < 0.05
    assert abs(m4["okabe_blue_vs_vermilion_contrast"] - 1.31) < 0.05
    assert m4["okabe_blue_on_white_contrast"] >= 3.0
    assert m4["okabe_vermilion_on_white_contrast"] >= 3.0

    print("calc/17.py selftest: ALL PASS")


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

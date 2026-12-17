#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-14: Continuous Profiling PMU Overhead, Lock-Step Aliasing & Symbolization.

Covers four quantitative models cited in book/14-continuous-profiling-ebpf.md:
  1. Lock-step aliasing (`100 Hz` 10.0 ms vs `99 Hz` 10.101 ms on a 0.5 ms / 10 ms = 5% timer ->
     100% false alias vs 49.5/990 unbiased hits) & fleet statistical precision (50 pods @ 19 Hz x 10 s
     = 9,500 samples -> 10.2% RSE on a 1% hotspot).
  2. Fleet-wide `< 1.0%` CPU & upload proof (`profile_cpu`, 1000 cores, 32 B/sample across 19..997 Hz
     and FP 1.8 us / DWARF 4.5 us / Interpreter 9.0 us; 99 Hz -> 0.178 / 0.446 / 0.891 cores, 3.168 MB/s).
  3. Kernel hash folding vs raw RingBuf copy (128 cores @ 99 Hz * 2,032 B = 25.75 MB/s = 24.56 MiB/s
     vs 32 B summary = 0.406 MB/s -> 63.5x reduction).
  4. Transient 90 s spike vs 130 s manual perf lag, 18 MiB vs 220 MiB BuildID debuginfo strip (-91.8%),
     and 10,000-core 1.5% silent regression (= 150 cores).

Standard library only. Run directly:
  python3 calc/14.py
  python3 calc/14.py --selftest
  python3 calc/14.py --json
"""

from __future__ import annotations

import json
import math
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Lock-Step Aliasing & Fleet Sampling Precision
# ---------------------------------------------------------------------------


def model1_aliasing_and_precision() -> Dict[str, object]:
    task_ms = 0.5
    timer_ms = 10.0
    true_cpu_pct = (task_ms / timer_ms) * 100.0  # 5.0%

    period_99_ms = 1000.0 / 99.0  # 10.10101 ms
    drift_per_step_ms = period_99_ms - timer_ms  # 0.10101 ms
    samples_10s = 99 * 10  # 990
    expected_hits_10s = samples_10s * (true_cpu_pct / 100.0)  # 49.5

    # 50 pods @ 19 Hz over 10 s -> 9,500 samples; RSE for a 1% hotspot
    fleet_samples = 50 * 19 * 10
    p_hot = 0.01
    rse_pct = math.sqrt((1.0 - p_hot) / (fleet_samples * p_hot)) * 100.0

    return {
        "true_cpu_pct": true_cpu_pct,
        "aliased_100hz_worst_pct": 100.0,
        "period_99hz_ms": period_99_ms,
        "drift_per_step_ms": drift_per_step_ms,
        "samples_99hz_10s": samples_10s,
        "expected_hits_99hz_10s": expected_hits_10s,
        "fleet_50pod_19hz_10s_samples": fleet_samples,
        "rse_1pct_hotspot_pct": rse_pct,
    }


# ---------------------------------------------------------------------------
# Model 2: 1,000-Core PMU Sampling CPU & Bandwidth Table (`profile_cpu`)
# ---------------------------------------------------------------------------


def model2_profile_cpu_matrix() -> Dict[str, object]:
    cores = 1000
    summary_b = 32
    rows = []
    for freq in [19, 49, 99, 250, 997]:
        fp_pct = (freq * 1800.0 / 1e9) * 100.0
        dwarf_pct = (freq * 4500.0 / 1e9) * 100.0
        interp_pct = (freq * 9000.0 / 1e9) * 100.0
        bw_mb_s = (cores * freq * summary_b) / 1e6
        rows.append(
            {
                "freq_hz": freq,
                "fp_cores": cores * fp_pct / 100.0,
                "fp_pct": fp_pct,
                "dwarf_cores": cores * dwarf_pct / 100.0,
                "dwarf_pct": dwarf_pct,
                "interp_cores": cores * interp_pct / 100.0,
                "interp_pct": interp_pct,
                "upload_mb_s": bw_mb_s,
            }
        )
    return {"fleet_cores": cores, "budget_1pct_cores": cores * 0.01, "rows": rows}


# ---------------------------------------------------------------------------
# Model 3: Kernel Hash Folding vs Raw RingBuf Per-Sample Copy
# ---------------------------------------------------------------------------


def model3_hash_folding_vs_ringbuf() -> Dict[str, object]:
    node_cores = 128
    freq_hz = 99
    raw_stack_b = 127 * 16  # 127 frames * (8 B user + 8 B kernel) = 2,032 B
    summary_b = 32

    raw_mb_s = (node_cores * freq_hz * raw_stack_b) / 1e6
    raw_mib_s = (node_cores * freq_hz * raw_stack_b) / (1024.0**2)
    folded_mb_s = (node_cores * freq_hz * summary_b) / 1e6
    return {
        "raw_stack_bytes": raw_stack_b,
        "raw_128core_mb_s": raw_mb_s,
        "raw_128core_mib_s": raw_mib_s,
        "folded_128core_mb_s": folded_mb_s,
        "reduction_ratio": raw_stack_b / summary_b,
    }


# ---------------------------------------------------------------------------
# Model 4: 90 s Spike Race, BuildID Stripping & Silent Fleet Creep
# ---------------------------------------------------------------------------


def model4_spike_debuginfo_and_creep() -> Dict[str, object]:
    spike_dur_s = 90.0
    alert_lag_s = 45.0
    login_locate_s = 85.0
    manual_start_s = alert_lag_s + login_locate_s  # 130 s
    missed_by_s = manual_start_s - spike_dur_s  # 40 s

    thin_mib = 18.0
    debuginfo_mib = 202.0
    fat_mib = thin_mib + debuginfo_mib  # 220 MiB
    strip_saving_pct = (debuginfo_mib / fat_mib) * 100.0

    fleet_creep_cores = 10_000 * 0.015  # 150 cores wasted on 1.5% regression
    return {
        "spike_dur_s": spike_dur_s,
        "manual_perf_start_s": manual_start_s,
        "missed_spike_by_s": missed_by_s,
        "thin_image_mib": thin_mib,
        "debuginfo_mib": debuginfo_mib,
        "fat_image_mib": fat_mib,
        "strip_saving_pct": strip_saving_pct,
        "build_id_bytes": 20,
        "silent_1.5pct_creep_10k_cores": fleet_creep_cores,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-14",
        "model1_aliasing_and_precision": model1_aliasing_and_precision(),
        "model2_profile_cpu_matrix": model2_profile_cpu_matrix(),
        "model3_hash_folding_vs_ringbuf": model3_hash_folding_vs_ringbuf(),
        "model4_spike_debuginfo_and_creep": model4_spike_debuginfo_and_creep(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_aliasing_and_precision"]
    print("=== MODEL 1: Lock-Step Aliasing & Fleet Precision ===")
    print(
        f"  true={m1['true_cpu_pct']:.1f}% | 100 Hz worst alias={m1['aliased_100hz_worst_pct']:.0f}% | "
        f"99 Hz period={m1['period_99hz_ms']:.3f} ms (drift {m1['drift_per_step_ms']:.3f} ms -> {m1['expected_hits_99hz_10s']:.1f}/{m1['samples_99hz_10s']})"
    )
    print(
        f"  50 pods @ 19 Hz x 10 s = {m1['fleet_50pod_19hz_10s_samples']:,} samples -> 1% hotspot RSE={m1['rse_1pct_hotspot_pct']:.1f}%"
    )

    m2 = data["model2_profile_cpu_matrix"]
    print(f"\n=== MODEL 2: {m2['fleet_cores']}-Core PMU Overhead (1% budget = {m2['budget_1pct_cores']:.0f} cores) ===")
    for r in m2["rows"]:
        print(
            f"  {r['freq_hz']:3d} Hz | FP={r['fp_cores']:5.3f}c ({r['fp_pct']:.4f}%) | "
            f"DWARF={r['dwarf_cores']:5.3f}c ({r['dwarf_pct']:.4f}%) | "
            f"Interp={r['interp_cores']:5.3f}c ({r['interp_pct']:.4f}%) | BW={r['upload_mb_s']:6.3f} MB/s"
        )

    m3 = data["model3_hash_folding_vs_ringbuf"]
    print("\n=== MODEL 3: Kernel Hash Folding vs Raw RingBuf (128 cores @ 99 Hz) ===")
    print(
        f"  raw {m3['raw_stack_bytes']} B/sample={m3['raw_128core_mb_s']:.2f} MB/s ({m3['raw_128core_mib_s']:.2f} MiB/s) vs "
        f"folded={m3['folded_128core_mb_s']:.3f} MB/s ({m3['reduction_ratio']:.1f}x reduction)"
    )

    m4 = data["model4_spike_debuginfo_and_creep"]
    print("\n=== MODEL 4: Spike Lag, BuildID Strip & Fleet Creep ===")
    print(
        f"  90 s spike vs manual start {m4['manual_perf_start_s']:.0f} s (late by {m4['missed_spike_by_s']:.0f} s) | "
        f"strip {m4['fat_image_mib']:.0f} -> {m4['thin_image_mib']:.0f} MiB (-{m4['strip_saving_pct']:.1f}%, {m4['build_id_bytes']} B BuildID) | "
        f"1.5% creep / 10k cores = {m4['silent_1.5pct_creep_10k_cores']:.0f} cores"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_aliasing_and_precision"]
    assert abs(m1["true_cpu_pct"] - 5.0) < 1e-9
    assert abs(m1["period_99hz_ms"] - 10.10101) < 1e-4
    assert abs(m1["expected_hits_99hz_10s"] - 49.5) < 1e-9
    assert m1["fleet_50pod_19hz_10s_samples"] == 9500
    assert abs(m1["rse_1pct_hotspot_pct"] - 10.208) < 0.05

    m2 = data["model2_profile_cpu_matrix"]["rows"]
    r19, r49, r99, r250, r997 = m2
    assert abs(r19["fp_cores"] - 0.0342) < 1e-4
    assert abs(r19["upload_mb_s"] - 0.608) < 1e-6
    assert abs(r99["fp_cores"] - 0.1782) < 1e-4
    assert abs(r99["dwarf_cores"] - 0.4455) < 1e-4
    assert abs(r99["interp_cores"] - 0.8910) < 1e-4
    assert abs(r99["upload_mb_s"] - 3.168) < 1e-6
    assert abs(r250["upload_mb_s"] - 8.0) < 1e-6
    assert abs(r997["interp_cores"] - 8.973) < 1e-3
    assert abs(r997["upload_mb_s"] - 31.904) < 1e-6

    m3 = data["model3_hash_folding_vs_ringbuf"]
    assert m3["raw_stack_bytes"] == 2032
    assert abs(m3["raw_128core_mb_s"] - 25.7495) < 0.05
    assert abs(m3["raw_128core_mib_s"] - 24.5566) < 0.05
    assert abs(m3["reduction_ratio"] - 63.5) < 1e-6

    m4 = data["model4_spike_debuginfo_and_creep"]
    assert m4["missed_spike_by_s"] == 40.0
    assert m4["fat_image_mib"] == 220.0
    assert m4["silent_1.5pct_creep_10k_cores"] == 150.0

    print("calc/14.py selftest: ALL PASS")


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

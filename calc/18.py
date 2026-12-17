#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-18: GPU SM/Tensor Occupancy, Nyquist Microbursts, Dual-Track Ring & BSP Straggler.

Covers four quantitative models cited in book/18-gpu-rdma-hardware-telemetry.md:
  1. H100 SXM5 barrier-spin illusion (132 SMs x 64 max warps = 8,448; 2 polling warps -> 3.125% occupancy,
     GPU-Util 100% vs PIPE_TENSOR_ACTIVE 2.4%, MFU 46.5% -> 1.8%) & Llama-3 54 d outage stats (268/419 = 64.0%).
  2. Nyquist microburst miss probability (`nyquist_scrape`): 100 ms power step (>=20 Hz -> 99.33% miss @ 15 s),
     50 ms PFC (>=40 Hz -> 99.67% miss), 20 ms droop (>=100 Hz -> 99.87% miss), Poisson >=2 resets = 2.65%.
  3. 16,384-GPU dual-track edge ringbuf vs direct 50 ms TSDB (294,912 series, 864.0 MiB Head:
     696.25 GB/day @ 50 ms vs 2.32 GB/day @ 15 s = 300x saving; +256 qp_num -> 75.5M series = 216.0 GiB OOM).
  4. BSP synchronization barrier inversion (16,383 healthy GPUs wait 240 ms -> 275 ms apparent comm while
     throttled Rank 7142 @ 1125 MHz computes 385 ms and waits 0 ms -> step 180 -> 420 ms = 2.33x).

Standard library only. Run directly:
  python3 calc/18.py
  python3 calc/18.py --selftest
  python3 calc/18.py --json
"""

from __future__ import annotations

import json
import math
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: H100 SXM5 Warp Occupancy & Llama-3 Hardware Fault Shares
# ---------------------------------------------------------------------------


def model1_gpu_occupancy_and_llama3() -> Dict[str, object]:
    sms = 132
    max_warps_per_sm = 64
    total_max_warps = sms * max_warps_per_sm  # 8,448
    spin_warps_per_sm = 2
    sm_occupancy_pct = (spin_warps_per_sm / max_warps_per_sm) * 100.0  # 3.125%

    # Meta Llama-3 16,384 H100 54-day run: 419 unexpected interruptions
    total_int = 419
    gpu_hbm_sram = 268
    thermal_power = 9
    return {
        "h100_max_warps": total_max_warps,
        "spin_sm_occupancy_pct": sm_occupancy_pct,
        "mfu_healthy_pct": 46.5,
        "mfu_spin_pct": 1.8,
        "mfu_drop_pct": (1.0 - 1.8 / 46.5) * 100.0,
        "llama3_gpu_share_pct": (gpu_hbm_sram / total_int) * 100.0,
        "llama3_thermal_power_share_pct": (thermal_power / total_int) * 100.0,
    }


# ---------------------------------------------------------------------------
# Model 2: Nyquist Microburst Miss Rates (`nyquist_scrape`)
# ---------------------------------------------------------------------------


def model2_nyquist_microbursts() -> Dict[str, object]:
    events = [
        ("power_step_100ms", 0.10),
        ("pfc_microburst_50ms", 0.05),
        ("voltage_droop_20ms", 0.02),
    ]
    scrapes = [15.0, 5.0, 1.0, 0.5, 0.2]
    rows = []
    for name, tau in events:
        miss_by_scrape = {f"{s}s": (1.0 - min(1.0, tau / s)) * 100.0 for s in scrapes}
        rows.append(
            {
                "event": name,
                "duration_s": tau,
                "nyquist_hz": 2.0 / tau,
                "detect_15s_pct": min(1.0, tau / 15.0) * 100.0,
                "miss_15s_pct": miss_by_scrape["15.0s"],
                "miss_by_scrape_pct": miss_by_scrape,
            }
        )

    lam = 15.0 / 60.0  # 0.25
    p_ge2_resets = (1.0 - math.exp(-lam) * (1.0 + lam)) * 100.0
    return {"events": rows, "poisson_ge2_resets_15s_pct": p_ge2_resets}


# ---------------------------------------------------------------------------
# Model 3: 16,384-GPU Dual-Track RingBuf vs Direct 50 ms TSDB & qp_num OOM
# ---------------------------------------------------------------------------


def model3_16k_gpu_dual_track() -> Dict[str, object]:
    gpus = 16_384
    metrics_per_gpu = 18
    series = gpus * metrics_per_gpu  # 294,912
    head_mib = (series * 3072.0) / (1024.0**2)  # 864.0 MiB
    head_gib = head_mib / 1024.0

    # Gorilla B/sample (p_same=59%, p_dod0=96%, xor_bits=22) -> 1.36625 B
    bps = (0.96 * 1.0 + 0.04 * 9.0 + 0.59 * 1.0 + 0.41 * 22.0) / 8.0
    daily_50ms_gb = (series * (86400.0 / 0.05) * bps) / 1e9  # 696.25 GB/day
    daily_15s_gb = (series * (86400.0 / 15.0) * bps) / 1e9  # 2.32 GB/day
    pts_s_50ms = series / 0.05  # 5,898,240

    # Adding 256 qp_num per GPU
    qp_series = series * 256  # 75,497,472
    qp_head_gib = (qp_series * 3072.0) / (1024.0**3)  # 216.0 GiB

    # Edge ringbuf: 60 s / 50 ms = 1,200 slots; ringbuf(200k, 50k, 200 ms, 128 B + 8 B header)
    ring_slots_60s = (60 * 1000) // 50
    burst_mib = (max(0.0, 200_000.0 - 50_000.0) * 0.2 * (128 + 8)) / (1024.0**2)  # 3.891 MiB
    return {
        "active_series": series,
        "head_ram_mib": head_mib,
        "head_ram_gib": head_gib,
        "pts_per_s_at_50ms": pts_s_50ms,
        "daily_50ms_gb": daily_50ms_gb,
        "daily_15s_gb": daily_15s_gb,
        "dual_track_saving_x": daily_50ms_gb / daily_15s_gb,
        "with_256_qp_series": qp_series,
        "with_256_qp_head_gib": qp_head_gib,
        "edge_ring_slots_60s": ring_slots_60s,
        "burst_ringbuf_mib": burst_mib,
    }


# ---------------------------------------------------------------------------
# Model 4: BSP Synchronization Barrier Inversion (Rank 7142 Straggler)
# ---------------------------------------------------------------------------


def model4_bsp_barrier_inversion() -> Dict[str, object]:
    healthy_compute_ms = 145.0
    allreduce_xfer_ms = 35.0
    normal_step_ms = healthy_compute_ms + allreduce_xfer_ms  # 180 ms

    straggler_compute_ms = 385.0
    enter_skew_ms = straggler_compute_ms - healthy_compute_ms  # 240 ms
    healthy_apparent_coll_ms = enter_skew_ms + allreduce_xfer_ms  # 275 ms
    straggler_apparent_coll_ms = 0.0 + allreduce_xfer_ms  # 35 ms
    degraded_step_ms = straggler_compute_ms + allreduce_xfer_ms  # 420 ms

    clock_drop_pct = (1.0 - 1125.0 / 1980.0) * 100.0
    roce_bw_drop_pct = (1.0 - 6.2 / 45.0) * 100.0
    return {
        "normal_step_ms": normal_step_ms,
        "degraded_step_ms": degraded_step_ms,
        "step_slowdown_x": degraded_step_ms / normal_step_ms,
        "enter_skew_ms": enter_skew_ms,
        "healthy_16383_apparent_coll_ms": healthy_apparent_coll_ms,
        "straggler_7142_apparent_coll_ms": straggler_apparent_coll_ms,
        "sm_clock_drop_pct": clock_drop_pct,
        "roce_bw_drop_pct": roce_bw_drop_pct,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-18",
        "model1_gpu_occupancy_and_llama3": model1_gpu_occupancy_and_llama3(),
        "model2_nyquist_microbursts": model2_nyquist_microbursts(),
        "model3_16k_gpu_dual_track": model3_16k_gpu_dual_track(),
        "model4_bsp_barrier_inversion": model4_bsp_barrier_inversion(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_gpu_occupancy_and_llama3"]
    print("=== MODEL 1: H100 SXM5 Barrier Spin & Llama-3 Outage Breakdown ===")
    print(
        f"  max warps={m1['h100_max_warps']:,} | 2-warp spin occupancy={m1['spin_sm_occupancy_pct']:.2f}% | "
        f"MFU {m1['mfu_healthy_pct']}%->{m1['mfu_spin_pct']}% (-{m1['mfu_drop_pct']:.1f}%) | "
        f"Llama-3 GPU share={m1['llama3_gpu_share_pct']:.1f}%"
    )

    m2 = data["model2_nyquist_microbursts"]
    print("\n=== MODEL 2: Nyquist Microburst Miss Rates ===")
    for r in m2["events"]:
        print(
            f"  {r['event']:20s} | Nyquist>={r['nyquist_hz']:6.2f} Hz | "
            f"15 s detect={r['detect_15s_pct']:4.2f}%, miss={r['miss_15s_pct']:6.2f}%"
        )
    print(f"  Poisson >=2 counter resets in 15 s (60 s mean) = {m2['poisson_ge2_resets_15s_pct']:.2f}%")

    m3 = data["model3_16k_gpu_dual_track"]
    print("\n=== MODEL 3: 16,384-GPU Dual-Track RingBuf vs Direct 50 ms TSDB ===")
    print(
        f"  {m3['active_series']:,} series ({m3['head_ram_mib']:.1f} MiB): "
        f"50 ms={m3['daily_50ms_gb']:.2f} GB/d vs 15 s={m3['daily_15s_gb']:.2f} GB/d ({m3['dual_track_saving_x']:.0f}x)"
    )
    print(
        f"  +256 qp_num -> {m3['with_256_qp_series']:,} series ({m3['with_256_qp_head_gib']:.1f} GiB OOM) | "
        f"edge ring={m3['edge_ring_slots_60s']} slots, burst={m3['burst_ringbuf_mib']:.2f} MiB"
    )

    m4 = data["model4_bsp_barrier_inversion"]
    print("\n=== MODEL 4: BSP Barrier Inversion (Rank 7142 Straggler) ===")
    print(
        f"  step {m4['normal_step_ms']:.0f}->{m4['degraded_step_ms']:.0f} ms ({m4['step_slowdown_x']:.2f}x) | "
        f"skew={m4['enter_skew_ms']:.0f} ms | 16,383 healthy comm={m4['healthy_16383_apparent_coll_ms']:.0f} ms vs "
        f"Rank 7142={m4['straggler_7142_apparent_coll_ms']:.0f} ms"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_gpu_occupancy_and_llama3"]
    assert m1["h100_max_warps"] == 8448
    assert abs(m1["spin_sm_occupancy_pct"] - 3.125) < 1e-6
    assert abs(m1["llama3_gpu_share_pct"] - 63.96) < 0.1

    m2 = data["model2_nyquist_microbursts"]
    e100, e50, e20 = m2["events"]
    assert e100["nyquist_hz"] == 20.0
    assert abs(e100["miss_15s_pct"] - 99.3333) < 0.01
    assert e50["nyquist_hz"] == 40.0
    assert abs(e50["miss_15s_pct"] - 99.6667) < 0.01
    assert e20["nyquist_hz"] == 100.0
    assert abs(e20["miss_15s_pct"] - 99.8667) < 0.01
    assert abs(m2["poisson_ge2_resets_15s_pct"] - 2.6499) < 0.01

    m3 = data["model3_16k_gpu_dual_track"]
    assert m3["active_series"] == 294_912
    assert abs(m3["head_ram_mib"] - 864.0) < 1e-6
    assert abs(m3["daily_50ms_gb"] - 696.25) < 0.05
    assert abs(m3["daily_15s_gb"] - 2.3208) < 0.01
    assert abs(m3["dual_track_saving_x"] - 300.0) < 1e-6
    assert m3["with_256_qp_series"] == 75_497_472
    assert abs(m3["with_256_qp_head_gib"] - 216.0) < 1e-6
    assert abs(m3["burst_ringbuf_mib"] - 3.891) < 0.01

    m4 = data["model4_bsp_barrier_inversion"]
    assert m4["normal_step_ms"] == 180.0
    assert m4["degraded_step_ms"] == 420.0
    assert m4["enter_skew_ms"] == 240.0
    assert m4["healthy_16383_apparent_coll_ms"] == 275.0
    assert m4["straggler_7142_apparent_coll_ms"] == 35.0
    assert abs(m4["roce_bw_drop_pct"] - 86.22) < 0.1

    print("calc/18.py selftest: ALL PASS")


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

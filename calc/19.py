#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-19: LLM Streaming TTFT/TPOT, Goodput, KV Prefix Cache & Agent Loop Cost.

Covers four quantitative models cited in book/19-llm-inference-agent-tracing.md:
  1. Streaming latency `L = TTFT + (N_out - 1)*TPOT` (`llm_stream`): three 3,950.0 ms streams
     (50.89 vs 2.78 vs 10.38 tok/s = 18.3x gap) & chunked-prefill ITL masking (320 ms spike -> 16.53 ms mean).
  2. DistServe joint Goodput vs marginal P90 trap: P(TTFT<=500)=92%, P(TPOT<=25)=91%,
     joint violation 1% -> total violation 16%, Goodput = 84% while both P90 panels show green.
  3. Llama-3-70B BF16 KV cache (320 KiB/tok, 16,384 in = 5,120.0 MiB) & 4 prefix hit-rate regimes
     (0%: 5000 ms / 0 MiB; 50%: 4320 ms / 2560 MiB; 75%: 3950 ms / 3840 MiB; 98% eviction 25%: 14850 ms).
  4. Prompt redaction volume (283.12 -> 10.37 GB/day = -96.3%; +1% offload = 13.20 GB/day),
     40-step runaway ReAct loop ($50.40 vs 3-step breaker $0.78), and 8.6x feature cost gap ($4.2 vs $36.2).

Standard library only. Run directly:
  python3 calc/19.py
  python3 calc/19.py --selftest
  python3 calc/19.py --json
"""

from __future__ import annotations

import json
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Streaming TTFT/TPOT Paradox & Chunked-Prefill ITL Masking
# ---------------------------------------------------------------------------


def llm_stream(
    ttft_ms: float,
    tpot_ms: float,
    n_out: int,
    n_in: int = 0,
    kv_kib_tok: float = 0.0,
    hit_pct: float = 0.0,
) -> Dict[str, float]:
    e2e_ms = ttft_ms + max(0, n_out - 1) * tpot_ms
    tps = n_out / (e2e_ms / 1000.0)
    kv_saved_mib = (n_in * kv_kib_tok / 1024.0) * (hit_pct / 100.0)
    return {"e2e_ms": e2e_ms, "eff_tok_s": tps, "kv_saved_mib": kv_saved_mib}


def model1_streaming_paradox() -> Dict[str, object]:
    healthy = llm_stream(350.0, 18.0, 201)
    frozen = llm_stream(3800.0, 15.0, 11)
    stutter = llm_stream(350.0, 90.0, 41)

    # Chunked-prefill single-step 320 ms stall + 199 steps @ 15 ms -> mean TPOT 16.525 ms
    masked_tpot = (320.0 + 199 * 15.0) / 200.0
    return {
        "healthy_201tok": healthy,
        "frozen_ttft_11tok": frozen,
        "stutter_decode_41tok": stutter,
        "healthy_vs_frozen_tps_x": healthy["eff_tok_s"] / frozen["eff_tok_s"],
        "chunked_prefill_masked_tpot_ms": masked_tpot,
    }


# ---------------------------------------------------------------------------
# Model 2: DistServe Joint Goodput vs Marginal P90 Blindness
# ---------------------------------------------------------------------------


def model2_goodput_joint_slo() -> Dict[str, object]:
    p_a = 0.08  # TTFT > 500 ms
    p_b = 0.09  # TPOT > 25 ms
    p_ab = 0.01  # both violate
    p_union = p_a + p_b - p_ab  # 0.16
    goodput_pct = (1.0 - p_union) * 100.0  # 84.0%
    return {
        "marginal_ttft_pass_pct": (1.0 - p_a) * 100.0,
        "marginal_tpot_pass_pct": (1.0 - p_b) * 100.0,
        "joint_violation_pct": p_union * 100.0,
        "goodput_pct": goodput_pct,
    }


# ---------------------------------------------------------------------------
# Model 3: Llama-3-70B KV Cache Footprint & Prefix Caching Regimes
# ---------------------------------------------------------------------------


def model3_kv_cache_and_prefix() -> Dict[str, object]:
    # Llama-3-70B BF16: 80 layers, 8 KV heads (GQA), 128 head_dim, 2 B
    kv_bytes_tok = 2 * 80 * 8 * 128 * 2  # 327,680 B = 320 KiB
    kv_kib_tok = kv_bytes_tok / 1024.0
    n_in = 16_384
    full_kv_mib = (n_in * kv_kib_tok) / 1024.0  # 5,120.0 MiB

    regimes = {
        "cold_0pct": llm_stream(1400.0, 18.0, 201, n_in, kv_kib_tok, 0.0),
        "shared_50pct": llm_stream(720.0, 18.0, 201, n_in, kv_kib_tok, 50.0),
        "affinity_75pct": llm_stream(350.0, 18.0, 201, n_in, kv_kib_tok, 75.0),
        "eviction_98pct_hit25": llm_stream(1850.0, 65.0, 201, n_in, kv_kib_tok, 25.0),
    }
    return {
        "kv_kib_per_token": kv_kib_tok,
        "full_16k_kv_mib": full_kv_mib,
        "regimes": regimes,
    }


# ---------------------------------------------------------------------------
# Model 4: Content Redaction, Runaway ReAct $50.40 Loop & 8.6x Cost Gap
# ---------------------------------------------------------------------------


def model4_redaction_loop_and_attribution() -> Dict[str, object]:
    calls_day = 100.0 * 86400.0  # 8,640,000
    raw_gb_day = (calls_day * 32_768.0) / 1e9  # 283.11552 GB/day
    num_only_gb_day = (calls_day * 800.0) / 1e9  # 6.912 GB/day
    sha_ptr_gb_day = (calls_day * 1_200.0) / 1e9  # 10.368 GB/day
    offload_1pct_gb_day = raw_gb_day * 0.01  # 2.831 GB/day
    backend_saving_pct = (1.0 - sha_ptr_gb_day / raw_gb_day) * 100.0
    total_saving_pct = (1.0 - (sha_ptr_gb_day + offload_1pct_gb_day) / raw_gb_day) * 100.0

    # Frontier pricing: $10/1M in, $30/1M out
    runaway_usd = (4.80 * 10.0) + (0.08 * 30.0)  # $50.40
    breaker_usd = (0.06 * 10.0) + (0.006 * 30.0)  # $0.78

    # Feature cost per 1,000 turns
    feature_ratio = 36.2 / 4.2  # 8.62x
    return {
        "raw_plaintext_gb_day": raw_gb_day,
        "numeric_only_gb_day": num_only_gb_day,
        "sha_pointer_gb_day": sha_ptr_gb_day,
        "with_1pct_offload_gb_day": sha_ptr_gb_day + offload_1pct_gb_day,
        "backend_saving_pct": backend_saving_pct,
        "total_saving_pct": total_saving_pct,
        "runaway_40step_usd": runaway_usd,
        "breaker_3step_usd": breaker_usd,
        "breaker_saving_pct": (1.0 - breaker_usd / runaway_usd) * 100.0,
        "feature_cost_gap_x": feature_ratio,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-19",
        "model1_streaming_paradox": model1_streaming_paradox(),
        "model2_goodput_joint_slo": model2_goodput_joint_slo(),
        "model3_kv_cache_and_prefix": model3_kv_cache_and_prefix(),
        "model4_redaction_loop_and_attribution": model4_redaction_loop_and_attribution(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_streaming_paradox"]
    print("=== MODEL 1: 3,950 ms Three-State Paradox & Chunked-Prefill Masking ===")
    for k in ["healthy_201tok", "frozen_ttft_11tok", "stutter_decode_41tok"]:
        r = m1[k]
        print(f"  {k:22s} | E2E={r['e2e_ms']:6.1f} ms | eff={r['eff_tok_s']:5.2f} tok/s")
    print(
        f"  healthy/frozen={m1['healthy_vs_frozen_tps_x']:.1f}x | 320 ms chunked-prefill spike masked to TPOT={m1['chunked_prefill_masked_tpot_ms']:.2f} ms"
    )

    m2 = data["model2_goodput_joint_slo"]
    print("\n=== MODEL 2: DistServe Joint Goodput vs Marginal P90 ===")
    print(
        f"  marginal TTFT={m2['marginal_ttft_pass_pct']:.0f}%, TPOT={m2['marginal_tpot_pass_pct']:.0f}% (both P90 green) -> "
        f"joint violation={m2['joint_violation_pct']:.0f}%, Goodput={m2['goodput_pct']:.0f}%"
    )

    m3 = data["model3_kv_cache_and_prefix"]
    print(f"\n=== MODEL 3: Llama-3-70B KV Cache ({m3['kv_kib_per_token']:.0f} KiB/tok, 16K = {m3['full_16k_kv_mib']:.0f} MiB) ===")
    for k, r in m3["regimes"].items():
        print(
            f"  {k:22s} | E2E={r['e2e_ms']:7.1f} ms ({r['eff_tok_s']:5.2f} tok/s) | KV saved={r['kv_saved_mib']:6.1f} MiB"
        )

    m4 = data["model4_redaction_loop_and_attribution"]
    print("\n=== MODEL 4: Redaction Volume, $50.40 Runaway Loop & 8.6x Feature Gap ===")
    print(
        f"  volume: {m4['raw_plaintext_gb_day']:.2f} -> {m4['sha_pointer_gb_day']:.2f} GB/d (-{m4['backend_saving_pct']:.1f}%, "
        f"+1% bucket={m4['with_1pct_offload_gb_day']:.2f} GB/d -{m4['total_saving_pct']:.1f}%)"
    )
    print(
        f"  ReAct loop: 40-step=${m4['runaway_40step_usd']:.2f} vs 3-step breaker=${m4['breaker_3step_usd']:.2f} "
        f"(-{m4['breaker_saving_pct']:.1f}%) | feature gap={m4['feature_cost_gap_x']:.1f}x"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_streaming_paradox"]
    assert m1["healthy_201tok"]["e2e_ms"] == 3950.0
    assert m1["frozen_ttft_11tok"]["e2e_ms"] == 3950.0
    assert m1["stutter_decode_41tok"]["e2e_ms"] == 3950.0
    assert abs(m1["healthy_201tok"]["eff_tok_s"] - 50.89) < 0.01
    assert abs(m1["frozen_ttft_11tok"]["eff_tok_s"] - 2.78) < 0.01
    assert abs(m1["stutter_decode_41tok"]["eff_tok_s"] - 10.38) < 0.01
    assert abs(m1["chunked_prefill_masked_tpot_ms"] - 16.525) < 1e-6

    m2 = data["model2_goodput_joint_slo"]
    assert abs(m2["joint_violation_pct"] - 16.0) < 1e-6
    assert abs(m2["goodput_pct"] - 84.0) < 1e-6

    m3 = data["model3_kv_cache_and_prefix"]
    assert m3["kv_kib_per_token"] == 320.0
    assert m3["full_16k_kv_mib"] == 5120.0
    assert m3["regimes"]["cold_0pct"]["e2e_ms"] == 5000.0
    assert m3["regimes"]["shared_50pct"]["kv_saved_mib"] == 2560.0
    assert m3["regimes"]["affinity_75pct"]["kv_saved_mib"] == 3840.0
    assert m3["regimes"]["eviction_98pct_hit25"]["e2e_ms"] == 14850.0
    assert abs(m3["regimes"]["eviction_98pct_hit25"]["eff_tok_s"] - 13.54) < 0.01

    m4 = data["model4_redaction_loop_and_attribution"]
    assert abs(m4["raw_plaintext_gb_day"] - 283.12) < 0.02
    assert abs(m4["numeric_only_gb_day"] - 6.912) < 0.01
    assert abs(m4["sha_pointer_gb_day"] - 10.368) < 0.01
    assert abs(m4["backend_saving_pct"] - 96.34) < 0.05
    assert abs(m4["runaway_40step_usd"] - 50.40) < 1e-6
    assert abs(m4["breaker_3step_usd"] - 0.78) < 1e-6
    assert abs(m4["feature_cost_gap_x"] - 8.619) < 0.05

    print("calc/19.py selftest: ALL PASS")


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

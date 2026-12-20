#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-23: Agent-Consumable Telemetry Contracts, Schema Drift & Alert SNR Eval.

Covers four quantitative models cited in book/23-agent-telemetry-schema-alert-eval.md:
  1. Multi-attribute schema drift silent failure rate: P_fail = 1 - (1 - p)^k across k required
     semantic attributes, silent HTTP-200 false-green rate (beta = 70%), and CI weaver +
     Collector transform gate reduction (p: 5% -> 0.2%, 21.2x drop at k=8; 19.4x at k=12).
  2. Raw noisy logs vs structured SemConv digest in a 128K Agent diagnostic context window:
     SNR jump from 1.25% (-18.98 dB) to 76.19% (+5.05 dB, +24.03 dB / 60.95x density gain),
     6-step ReAct input token drop 34.42x (700,200 -> 20,340), and per-incident cost drop
     24.17x uncached ($2.1276 -> $0.0880) / 45.95x with deterministic prefix cache ($0.0463).
  3. Alert grouping & denoising Precision/Recall/F1, storm compression (2,400 -> 85 -> 66 triggers),
     monthly human on-call & ungated Agent mistake cost, plus closed-form autonomous action
     break-even precision P_min = C_fp / (B_tp + C_fp) (65.22%, 83.33%, 94.94%).
  4. Offline RCA/Alert evaluation sample size & Wilson 95% confidence intervals (n=20..400 at p=85%),
     minimum incident replay count (Wald n=196 for +/-5 pp, n=545 for +/-3 pp; exact Wilson lower
     bound >=80% at p=85% needs n=246, lower >=85% at p=90% needs n=196), and RAG/prompt
     data-leakage inflation (+7.20 pp at 20% leak, +14.40 pp at 40% leak).

Standard library only. Run directly:
  python3 calc/23.py
  python3 calc/23.py --selftest
  python3 calc/23.py --json
"""

from __future__ import annotations

import json
import math
import sys

Z_95 = 1.959963984540054


# ---------------------------------------------------------------------------
# Model 1: Multi-Attribute Schema Drift & Silent Query Failure
# ---------------------------------------------------------------------------


def schema_drift_failure(
    k_fields: int, drift_prob: float, silent_frac: float = 0.70
) -> dict[str, float]:
    survival = (1.0 - drift_prob) ** k_fields
    fail_prob = 1.0 - survival
    silent_false_green = fail_prob * silent_frac
    return {
        "k_fields": k_fields,
        "drift_prob_pct": drift_prob * 100.0,
        "survival_pct": survival * 100.0,
        "fail_pct": fail_prob * 100.0,
        "silent_false_green_pct": silent_false_green * 100.0,
    }


def model1_schema_drift() -> dict[str, object]:
    unguarded_5pct = {f"k={k}": schema_drift_failure(k, 0.05) for k in (1, 3, 5, 8, 12)}
    sdk_upgrade_10pct = {
        f"k={k}": schema_drift_failure(k, 0.10) for k in (1, 3, 5, 8, 12)
    }
    guarded_02pct = {f"k={k}": schema_drift_failure(k, 0.002) for k in (1, 3, 5, 8, 12)}

    drop_k8_x = unguarded_5pct["k=8"]["fail_pct"] / guarded_02pct["k=8"]["fail_pct"]
    drop_k12_x = unguarded_5pct["k=12"]["fail_pct"] / guarded_02pct["k=12"]["fail_pct"]

    # Cumulative drift risk over R=10 weekly releases for k=8 fields at 0.5% per-release drift
    cum_10rel_pct = (1.0 - (1.0 - 0.005) ** (8 * 10)) * 100.0

    return {
        "unguarded_5pct": unguarded_5pct,
        "sdk_upgrade_10pct": sdk_upgrade_10pct,
        "guarded_02pct": guarded_02pct,
        "gate_reduction_k8_x": drop_k8_x,
        "gate_reduction_k12_x": drop_k12_x,
        "cumulative_10_releases_k8_05pct_fail_pct": cum_10rel_pct,
    }


# ---------------------------------------------------------------------------
# Model 2: Agent Context Window SNR & Per-Incident Token Cost Multiplier
# ---------------------------------------------------------------------------


def context_snr_metrics(
    raw_tokens: int,
    signal_tokens: int,
    digest_tokens: int,
    steps: int = 6,
    step_tokens: int = 600,
    out_tokens_per_step: int = 300,
    context_limit: int = 128_000,
    price_in_per_m: float = 3.0,
    price_cache_per_m: float = 0.30,
    price_out_per_m: float = 15.0,
) -> dict[str, float]:
    raw_snr = signal_tokens / raw_tokens
    dig_snr = signal_tokens / digest_tokens
    raw_snr_db = 10.0 * math.log10(signal_tokens / (raw_tokens - signal_tokens))
    dig_snr_db = 10.0 * math.log10(signal_tokens / (digest_tokens - signal_tokens))
    snr_gain_db = dig_snr_db - raw_snr_db
    density_gain_x = dig_snr / raw_snr

    history_growth = (steps * (steps - 1) // 2) * step_tokens
    raw_total_in = steps * raw_tokens + history_growth
    dig_total_in = steps * digest_tokens + history_growth
    total_out = steps * out_tokens_per_step

    out_cost = (total_out / 1e6) * price_out_per_m
    raw_cost_uncached = (raw_total_in / 1e6) * price_in_per_m + out_cost
    dig_cost_uncached = (dig_total_in / 1e6) * price_in_per_m + out_cost

    # Deterministic SemConv ordering enables prefix cache reuse on steps 2..S:
    # Step 1 writes digest_tokens uncached; each new step appends step_tokens uncached;
    # the remaining (dig_total_in - uncached_new) tokens hit prefix cache.
    dig_uncached_in = digest_tokens + (steps - 1) * step_tokens
    dig_cached_in = dig_total_in - dig_uncached_in
    dig_cost_cached = (
        (dig_uncached_in / 1e6) * price_in_per_m
        + (dig_cached_in / 1e6) * price_cache_per_m
        + out_cost
    )

    # Peak context on the final step S = step-S input (which already folds prior
    # steps' outputs + tool observations via step_tokens) + step-S output.
    raw_peak_ctx = raw_tokens + (steps - 1) * step_tokens + out_tokens_per_step
    dig_peak_ctx = digest_tokens + (steps - 1) * step_tokens + out_tokens_per_step

    return {
        "raw_tokens": raw_tokens,
        "signal_tokens": signal_tokens,
        "digest_tokens": digest_tokens,
        "raw_snr_pct": raw_snr * 100.0,
        "digest_snr_pct": dig_snr * 100.0,
        "raw_snr_db": raw_snr_db,
        "digest_snr_db": dig_snr_db,
        "snr_gain_db": snr_gain_db,
        "signal_density_gain_x": density_gain_x,
        "raw_total_in_tokens": raw_total_in,
        "digest_total_in_tokens": dig_total_in,
        "total_in_reduction_x": raw_total_in / dig_total_in,
        "raw_peak_ctx_tokens": raw_peak_ctx,
        "raw_peak_ctx_pct": (raw_peak_ctx / context_limit) * 100.0,
        "digest_peak_ctx_tokens": dig_peak_ctx,
        "digest_peak_ctx_pct": (dig_peak_ctx / context_limit) * 100.0,
        "raw_cost_uncached_usd": raw_cost_uncached,
        "digest_cost_uncached_usd": dig_cost_uncached,
        "digest_cost_cached_usd": dig_cost_cached,
        "cost_ratio_uncached_x": raw_cost_uncached / dig_cost_uncached,
        "cost_ratio_cached_x": raw_cost_uncached / dig_cost_cached,
    }


def model2_agent_context_snr() -> dict[str, object]:
    # 2,400 raw lines * 48 tok = 115,200 tok; 36 signal events * 40 tok = 1,440 tok;
    # 45 structured SemConv digest entries * 42 tok = 1,890 tok.
    core = context_snr_metrics(
        raw_tokens=2_400 * 48,
        signal_tokens=36 * 40,
        digest_tokens=45 * 42,
        steps=6,
        step_tokens=600,
        out_tokens_per_step=300,
    )
    monthly_incidents = 500 * 30  # 15,000 investigations / month
    return {
        **core,
        "monthly_investigations": monthly_incidents,
        "monthly_raw_uncached_usd": core["raw_cost_uncached_usd"] * monthly_incidents,
        "monthly_digest_uncached_usd": core["digest_cost_uncached_usd"]
        * monthly_incidents,
        "monthly_digest_cached_usd": core["digest_cost_cached_usd"] * monthly_incidents,
    }


# ---------------------------------------------------------------------------
# Model 3: Alert Grouping, Precision/Recall/F1 & Mistake Cost Break-Even
# ---------------------------------------------------------------------------


def eval_alert_regime(
    name: str,
    tp_unique: int,
    dup_alerts: int,
    fp_alerts: int,
    fn_incidents: int,
    human_triage_usd: float = 30.0,
    fn_delay_usd: float = 2_500.0,
    agent_fp_act_prob: float = 0.20,
    agent_bad_act_usd: float = 1_500.0,
    agent_tp_save_usd: float = 800.0,
) -> dict[str, float]:
    total_triggers = tp_unique + dup_alerts + fp_alerts
    noise_triggers = dup_alerts + fp_alerts
    total_incidents = tp_unique + fn_incidents

    # Incident-trigger precision counts unique actionable triggers / total triggers
    precision = tp_unique / total_triggers
    # Alert-level precision counts all incident-linked alerts (tp_unique + dup) / total triggers
    alert_level_precision = (tp_unique + dup_alerts) / total_triggers
    recall = tp_unique / total_incidents
    f1 = 2.0 * precision * recall / (precision + recall)
    alert_f1 = 2.0 * alert_level_precision * recall / (alert_level_precision + recall)

    human_noise_usd = noise_triggers * human_triage_usd
    fn_cost_usd = fn_incidents * fn_delay_usd
    human_total_usd = human_noise_usd + fn_cost_usd
    wasted_oncall_hours = noise_triggers * 0.25  # 15 min per noisy trigger

    agent_wrong_actions = noise_triggers * agent_fp_act_prob
    agent_blast_usd = agent_wrong_actions * agent_bad_act_usd
    agent_tp_benefit_usd = tp_unique * agent_tp_save_usd
    agent_net_cost_usd = agent_blast_usd + fn_cost_usd - agent_tp_benefit_usd

    return {
        "name": name,
        "total_triggers": total_triggers,
        "tp_unique": tp_unique,
        "dup_alerts": dup_alerts,
        "fp_alerts": fp_alerts,
        "fn_incidents": fn_incidents,
        "incident_precision_pct": precision * 100.0,
        "alert_level_precision_pct": alert_level_precision * 100.0,
        "recall_pct": recall * 100.0,
        "incident_f1_pct": f1 * 100.0,
        "alert_level_f1_pct": alert_f1 * 100.0,
        "wasted_oncall_hours": wasted_oncall_hours,
        "human_total_cost_usd": human_total_usd,
        "agent_wrong_actions_mo": agent_wrong_actions,
        "agent_blast_usd": agent_blast_usd,
        "agent_net_cost_usd": agent_net_cost_usd,
    }


def breakeven_precision(tp_benefit_usd: float, fp_action_cost_usd: float) -> float:
    return fp_action_cost_usd / (tp_benefit_usd + fp_action_cost_usd)


def model3_alert_snr_and_cost() -> dict[str, object]:
    raw = eval_alert_regime(
        "raw_storm", tp_unique=57, dup_alerts=627, fp_alerts=1_716, fn_incidents=3
    )
    grouped = eval_alert_regime(
        "slo_grouped", tp_unique=55, dup_alerts=0, fp_alerts=30, fn_incidents=5
    )
    gated = eval_alert_regime(
        "agent_ready", tp_unique=56, dup_alerts=0, fp_alerts=10, fn_incidents=4
    )

    # With Simplex / approval gate cutting wrong-action rate 10x (0.20 -> 0.02)
    gated_simplex = eval_alert_regime(
        "agent_ready_simplex",
        tp_unique=56,
        dup_alerts=0,
        fp_alerts=10,
        fn_incidents=4,
        agent_fp_act_prob=0.02,
    )

    breakeven = {
        "stateless_restart_1500_vs_800_pct": breakeven_precision(800.0, 1_500.0)
        * 100.0,
        "stateful_rollback_4000_vs_800_pct": breakeven_precision(800.0, 4_000.0)
        * 100.0,
        "multi_az_failover_15000_vs_800_pct": breakeven_precision(800.0, 15_000.0)
        * 100.0,
    }

    return {
        "regimes": {
            "raw_storm": raw,
            "slo_grouped": grouped,
            "agent_ready": gated,
            "agent_ready_simplex": gated_simplex,
        },
        "compression_raw_to_grouped_x": raw["total_triggers"]
        / grouped["total_triggers"],
        "compression_raw_to_ready_x": raw["total_triggers"] / gated["total_triggers"],
        "breakeven_precision": breakeven,
    }


# ---------------------------------------------------------------------------
# Model 4: Offline Evaluation Sample Size, Wilson 95% CI & Data Leakage
# ---------------------------------------------------------------------------


def wilson_ci(successes: int, total: int, z: float = Z_95) -> dict[str, float]:
    p_hat = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p_hat + z2 / (2.0 * total)) / denom
    half = (z / denom) * math.sqrt(
        (p_hat * (1.0 - p_hat)) / total + z2 / (4.0 * total * total)
    )
    lo = max(0.0, center - half)
    hi = min(1.0, center + half)
    return {
        "successes": successes,
        "total": total,
        "point_pct": p_hat * 100.0,
        "ci_low_pct": lo * 100.0,
        "ci_high_pct": hi * 100.0,
        "width_pp": (hi - lo) * 100.0,
    }


def min_sample_size_wald(p: float, margin: float, z: float = Z_95) -> int:
    return math.ceil((z * z * p * (1.0 - p)) / (margin * margin))


def wilson_lower_bound_rate(p_hat: float, total: int, z: float = Z_95) -> float:
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p_hat + z2 / (2.0 * total)) / denom
    half = (z / denom) * math.sqrt(
        (p_hat * (1.0 - p_hat)) / total + z2 / (4.0 * total * total)
    )
    return max(0.0, center - half)


def min_n_wilson_lower_bound(
    observed_rate: float, gate_lower: float, z: float = Z_95
) -> int:
    for n in range(10, 10_000):
        if wilson_lower_bound_rate(observed_rate, n, z) >= gate_lower:
            return n
    raise RuntimeError("did not converge")


def model4_eval_sample_size() -> dict[str, object]:
    ci_sweep = {
        "n=20_k=17": wilson_ci(17, 20),
        "n=50_k=43": wilson_ci(43, 50),
        "n=100_k=85": wilson_ci(85, 100),
        "n=200_k=170": wilson_ci(170, 200),
        "n=400_k=340": wilson_ci(340, 400),
    }

    min_n_p85_5pp = min_sample_size_wald(0.85, 0.05)
    min_n_p85_3pp = min_sample_size_wald(0.85, 0.03)
    min_n_prove_85_at_90 = min_n_wilson_lower_bound(0.90, 0.85)
    min_n_prove_80_at_85 = min_n_wilson_lower_bound(0.85, 0.80)

    # Data leakage inflation: true unseen accuracy 62%, memorized leaked accuracy 98%
    leak_0 = 62.0
    leak_20 = 0.20 * 98.0 + 0.80 * 62.0  # 69.20%
    leak_40 = 0.40 * 98.0 + 0.60 * 62.0  # 76.40%

    return {
        "wilson_95_sweep": ci_sweep,
        "min_n_wald_p85_5pp": min_n_p85_5pp,
        "min_n_wald_p85_3pp": min_n_p85_3pp,
        "min_n_wilson_prove_ge85_at_obs90": min_n_prove_85_at_90,
        "min_n_wilson_prove_ge80_at_obs85": min_n_prove_80_at_85,
        "leakage_illusion": {
            "clean_0pct_leak_pct": leak_0,
            "leak_20pct_obs_pct": leak_20,
            "leak_20pct_inflation_pp": leak_20 - leak_0,
            "leak_40pct_obs_pct": leak_40,
            "leak_40pct_inflation_pp": leak_40 - leak_0,
        },
    }


def compute_all() -> dict[str, object]:
    return {
        "chapter": "OBS-23",
        "model1_schema_drift": model1_schema_drift(),
        "model2_agent_context_snr": model2_agent_context_snr(),
        "model3_alert_snr_and_cost": model3_alert_snr_and_cost(),
        "model4_eval_sample_size": model4_eval_sample_size(),
    }


def print_report(data: dict[str, object]) -> None:
    m1 = data["model1_schema_drift"]
    print("=== MODEL 1: Multi-Attribute Schema Drift Silent Failure ===")
    for k, r in m1["unguarded_5pct"].items():
        print(
            f"  unguarded p=5%  {k:4s} | fail={r['fail_pct']:5.2f}% | silent_false_green={r['silent_false_green_pct']:5.2f}%"
        )
    for k, r in m1["sdk_upgrade_10pct"].items():
        print(
            f"  SDK upgrade 10% {k:4s} | fail={r['fail_pct']:5.2f}% | silent_false_green={r['silent_false_green_pct']:5.2f}%"
        )
    for k, r in m1["guarded_02pct"].items():
        print(
            f"  weaver+tx 0.2%  {k:4s} | fail={r['fail_pct']:5.2f}% | silent_false_green={r['silent_false_green_pct']:5.2f}%"
        )
    print(
        f"  gate reduction: k=8 -> {m1['gate_reduction_k8_x']:.1f}x, k=12 -> {m1['gate_reduction_k12_x']:.1f}x | "
        f"10-release cumulative (k=8, p=0.5%/rel)={m1['cumulative_10_releases_k8_05pct_fail_pct']:.2f}%"
    )

    m2 = data["model2_agent_context_snr"]
    print("\n=== MODEL 2: Agent Context Window SNR & 6-Step Cost Multiplier ===")
    print(
        f"  SNR: raw={m2['raw_snr_pct']:.2f}% ({m2['raw_snr_db']:+.2f} dB) -> "
        f"digest={m2['digest_snr_pct']:.2f}% ({m2['digest_snr_db']:+.2f} dB, "
        f"gain={m2['snr_gain_db']:+.2f} dB / {m2['signal_density_gain_x']:.2f}x density)"
    )
    print(
        f"  6-step input tokens: {m2['raw_total_in_tokens']:,} -> {m2['digest_total_in_tokens']:,} "
        f"({m2['total_in_reduction_x']:.2f}x drop) | 128K peak: {m2['raw_peak_ctx_pct']:.1f}% -> {m2['digest_peak_ctx_pct']:.1f}%"
    )
    print(
        f"  cost/incident: raw=${m2['raw_cost_uncached_usd']:.4f} vs digest uncached=${m2['digest_cost_uncached_usd']:.4f} "
        f"({m2['cost_ratio_uncached_x']:.2f}x) vs cached=${m2['digest_cost_cached_usd']:.4f} ({m2['cost_ratio_cached_x']:.2f}x)"
    )
    print(
        f"  monthly (15k inv): raw=${m2['monthly_raw_uncached_usd']:,.0f} -> "
        f"uncached=${m2['monthly_digest_uncached_usd']:,.0f} -> cached=${m2['monthly_digest_cached_usd']:,.0f}"
    )

    m3 = data["model3_alert_snr_and_cost"]
    print("\n=== MODEL 3: Alert Grouping Precision/Recall/F1 & Break-Even ===")
    for name, r in m3["regimes"].items():
        print(
            f"  {name:20s} | trig={r['total_triggers']:4d} | incP={r['incident_precision_pct']:5.2f}% "
            f"| R={r['recall_pct']:5.2f}% | incF1={r['incident_f1_pct']:5.2f}% "
            f"| human=${r['human_total_cost_usd']:8,.0f} | agent_blast=${r['agent_blast_usd']:9,.0f}"
        )
    print(
        f"  compression: raw->grouped={m3['compression_raw_to_grouped_x']:.2f}x, "
        f"raw->ready={m3['compression_raw_to_ready_x']:.2f}x"
    )
    be = m3["breakeven_precision"]
    print(
        f"  break-even P_min: restart={be['stateless_restart_1500_vs_800_pct']:.2f}%, "
        f"rollback={be['stateful_rollback_4000_vs_800_pct']:.2f}%, "
        f"multi-AZ={be['multi_az_failover_15000_vs_800_pct']:.2f}%"
    )

    m4 = data["model4_eval_sample_size"]
    print("\n=== MODEL 4: Offline Eval Sample Size, Wilson 95% CI & Leakage ===")
    for k, r in m4["wilson_95_sweep"].items():
        print(
            f"  {k:12s} | est={r['point_pct']:5.2f}% | 95% CI=[{r['ci_low_pct']:5.2f}%, {r['ci_high_pct']:5.2f}%] "
            f"| width={r['width_pp']:5.2f} pp"
        )
    print(
        f"  min n (Wald p=85%): +/-5pp -> {m4['min_n_wald_p85_5pp']}, +/-3pp -> {m4['min_n_wald_p85_3pp']} | "
        f"Wilson lower>=85% @ obs 90% -> n={m4['min_n_wilson_prove_ge85_at_obs90']}, "
        f"lower>=80% @ obs 85% -> n={m4['min_n_wilson_prove_ge80_at_obs85']}"
    )
    lk = m4["leakage_illusion"]
    print(
        f"  leakage (true 62%, leaked 98%): 20% leak -> {lk['leak_20pct_obs_pct']:.2f}% (+{lk['leak_20pct_inflation_pp']:.2f} pp), "
        f"40% leak -> {lk['leak_40pct_obs_pct']:.2f}% (+{lk['leak_40pct_inflation_pp']:.2f} pp)"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_schema_drift"]
    assert abs(m1["unguarded_5pct"]["k=3"]["fail_pct"] - 14.2625) < 1e-3
    assert abs(m1["unguarded_5pct"]["k=5"]["fail_pct"] - 22.6219) < 1e-3
    assert abs(m1["unguarded_5pct"]["k=8"]["fail_pct"] - 33.6580) < 1e-3
    assert abs(m1["unguarded_5pct"]["k=8"]["silent_false_green_pct"] - 23.5606) < 1e-3
    assert abs(m1["unguarded_5pct"]["k=12"]["fail_pct"] - 45.9640) < 1e-3
    assert abs(m1["sdk_upgrade_10pct"]["k=8"]["fail_pct"] - 56.9533) < 1e-3
    assert abs(m1["guarded_02pct"]["k=8"]["fail_pct"] - 1.5888) < 1e-3
    assert abs(m1["guarded_02pct"]["k=12"]["fail_pct"] - 2.3738) < 1e-3
    assert abs(m1["gate_reduction_k8_x"] - 21.184) < 0.05
    assert abs(m1["gate_reduction_k12_x"] - 19.363) < 0.05
    assert abs(m1["cumulative_10_releases_k8_05pct_fail_pct"] - 33.035) < 0.05

    m2 = data["model2_agent_context_snr"]
    assert m2["raw_tokens"] == 115_200
    assert m2["signal_tokens"] == 1_440
    assert m2["digest_tokens"] == 1_890
    assert abs(m2["raw_snr_pct"] - 1.25) < 1e-6
    assert abs(m2["digest_snr_pct"] - 76.1905) < 1e-3
    assert abs(m2["snr_gain_db"] - 24.027) < 0.01
    assert abs(m2["signal_density_gain_x"] - 60.9524) < 1e-3
    assert m2["raw_total_in_tokens"] == 700_200
    assert m2["digest_total_in_tokens"] == 20_340
    assert abs(m2["total_in_reduction_x"] - 34.4248) < 1e-3
    assert abs(m2["raw_peak_ctx_pct"] - 92.5781) < 1e-3
    assert abs(m2["digest_peak_ctx_pct"] - 4.0547) < 1e-3
    assert abs(m2["raw_cost_uncached_usd"] - 2.1276) < 1e-4
    assert abs(m2["digest_cost_uncached_usd"] - 0.08802) < 1e-5
    assert abs(m2["digest_cost_cached_usd"] - 0.046305) < 1e-6
    assert abs(m2["cost_ratio_uncached_x"] - 24.172) < 0.01
    assert abs(m2["cost_ratio_cached_x"] - 45.948) < 0.01

    m3 = data["model3_alert_snr_and_cost"]
    raw = m3["regimes"]["raw_storm"]
    grp = m3["regimes"]["slo_grouped"]
    rdy = m3["regimes"]["agent_ready"]
    assert raw["total_triggers"] == 2_400
    assert abs(raw["incident_precision_pct"] - 2.375) < 1e-4
    assert abs(raw["alert_level_precision_pct"] - 28.50) < 1e-4
    assert abs(raw["recall_pct"] - 95.00) < 1e-4
    assert abs(raw["human_total_cost_usd"] - 77_790.0) < 1e-4
    assert abs(raw["agent_blast_usd"] - 702_900.0) < 1e-4
    assert grp["total_triggers"] == 85
    assert abs(grp["incident_precision_pct"] - 64.7059) < 1e-3
    assert abs(grp["recall_pct"] - 91.6667) < 1e-3
    assert abs(grp["incident_f1_pct"] - 75.8621) < 1e-3
    assert rdy["total_triggers"] == 66
    assert abs(rdy["incident_precision_pct"] - 84.8485) < 1e-3
    assert abs(rdy["recall_pct"] - 93.3333) < 1e-3
    assert abs(rdy["incident_f1_pct"] - 88.8889) < 1e-3
    assert abs(m3["compression_raw_to_grouped_x"] - 28.2353) < 1e-3
    assert abs(m3["compression_raw_to_ready_x"] - 36.3636) < 1e-3
    be = m3["breakeven_precision"]
    assert abs(be["stateless_restart_1500_vs_800_pct"] - 65.2174) < 1e-3
    assert abs(be["stateful_rollback_4000_vs_800_pct"] - 83.3333) < 1e-3
    assert abs(be["multi_az_failover_15000_vs_800_pct"] - 94.9367) < 1e-3

    m4 = data["model4_eval_sample_size"]
    ci20 = m4["wilson_95_sweep"]["n=20_k=17"]
    assert abs(ci20["ci_low_pct"] - 63.957) < 0.01
    assert abs(ci20["ci_high_pct"] - 94.761) < 0.01
    assert abs(ci20["width_pp"] - 30.805) < 0.01
    ci200 = m4["wilson_95_sweep"]["n=200_k=170"]
    assert abs(ci200["ci_low_pct"] - 79.393) < 0.01
    assert abs(ci200["ci_high_pct"] - 89.291) < 0.01
    assert m4["min_n_wald_p85_5pp"] == 196
    assert m4["min_n_wald_p85_3pp"] == 545
    assert m4["min_n_wilson_prove_ge85_at_obs90"] == 196
    assert m4["min_n_wilson_prove_ge80_at_obs85"] == 246
    lk = m4["leakage_illusion"]
    assert abs(lk["leak_20pct_obs_pct"] - 69.20) < 1e-6
    assert abs(lk["leak_40pct_obs_pct"] - 76.40) < 1e-6

    print("calc/23.py selftest: ALL PASS")


def main(argv: list[str]) -> int:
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

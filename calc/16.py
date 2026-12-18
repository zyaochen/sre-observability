#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-16: Change-Aware Triage, Welch t + Cohen's d, DIFF RiskRatio & Topology Folding.

Covers four quantitative models cited in book/16-change-aware-triage.md:
  1. Change-aware triage MTTR & SLO budget math (42 min manual vs 6 min change-aware = -85.7%;
     14.4x burn consumes 1.40% vs 0.20% of 99.9% 30 d error budget) & exponential suspicion scoring
     (tau = 900 s, self 1.0 / callee 0.80 / same-cell 1.0 / global 0.90).
  2. Automated Canary Analysis (`cohen_d` + Welch's `t` + minimum sample floor `n_min`):
     real regression (d=+0.863, t=+15.48, df=682.2), large-N micro-drift (d=+0.040, t=+6.32 -> waive),
     under-sampled canary (d=+0.352, t=+0.96 -> wait); n_min = 331 (d=0.30) and 4,858 (0.1%->0.5% Cohen's h).
  3. High-dimensional DIFF operator (`Support` & `RiskRatio`): 3,200 / 100,000 errors (3.2%),
     {az=use1-az2, version=v2.9} has 3,000 / 4,000 (75.0%) vs 200 / 96,000 (0.208%) -> Support 93.8%, RR 360.0x.
  4. Leaf-ward service-graph cascade folding (18 + 14 + 10 + 7 + 1 = 50 alerts -> 1 root cause, 98.0% reduction).

Standard library only. Run directly:
  python3 calc/16.py
  python3 calc/16.py --selftest
  python3 calc/16.py --json
"""

from __future__ import annotations

import json
import math
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Change-Aware Triage MTTR, Budget & Suspicion Scoring
# ---------------------------------------------------------------------------


def model1_triage_and_suspicion() -> Dict[str, object]:
    manual_min = 42.0
    triage_min = 6.0
    mttr_cut_pct = (1.0 - triage_min / manual_min) * 100.0  # 85.71%

    period_min = 30.0 * 1440.0  # 43,200 min
    burn = 14.4
    manual_budget_pct = (burn * manual_min / period_min) * 100.0  # 1.40%
    triage_budget_pct = (burn * triage_min / period_min) * 100.0  # 0.20%

    # Suspicion score S(e) = exp(-dt / 900) * W_topo * W_scope at dt = 240 s (4 min)
    tau_s = 900.0
    dt_s = 240.0
    score_self_cell = math.exp(-dt_s / tau_s) * 1.0 * 1.0
    score_callee_cell = math.exp(-dt_s / tau_s) * 0.80 * 1.0
    score_self_global = math.exp(-dt_s / tau_s) * 1.0 * 0.90
    return {
        "manual_min": manual_min,
        "triage_min": triage_min,
        "mttr_reduction_pct": mttr_cut_pct,
        "manual_slo_budget_pct": manual_budget_pct,
        "triage_slo_budget_pct": triage_budget_pct,
        "score_self_cell_4m": score_self_cell,
        "score_callee_cell_4m": score_callee_cell,
        "score_self_global_4m": score_self_global,
    }


# ---------------------------------------------------------------------------
# Model 2: Automated Canary Analysis (Welch's t, Cohen's d & n_min)
# ---------------------------------------------------------------------------


def welch_cohen(m1: float, s1: float, n1: int, m2: float, s2: float, n2: int) -> Dict[str, float]:
    sp = math.sqrt(((n1 - 1) * s1 * s1 + (n2 - 1) * s2 * s2) / (n1 + n2 - 2))
    d = (m2 - m1) / sp
    v1 = (s1 * s1) / n1
    v2 = (s2 * s2) / n2
    se = math.sqrt(v1 + v2)
    t_stat = (m2 - m1) / se
    df = ((v1 + v2) ** 2) / ((v1 * v1) / (n1 - 1) + (v2 * v2) / (n2 - 1))
    return {"cohen_d": d, "welch_t": t_stat, "df": df}


def model2_aca_statistics() -> Dict[str, object]:
    cases = {
        "real_regression": welch_cohen(20.0, 5.0, 2000, 24.5, 6.0, 500),
        "large_n_micro_drift": welch_cohen(20.0, 5.0, 50000, 20.2, 5.0, 50000),
        "undersampled_canary": welch_cohen(20.0, 8.0, 15, 23.0, 9.0, 15),
    }

    z_alpha = 2.576  # two-sided alpha = 0.01
    z_beta = 1.282  # power = 0.90
    d_min = 0.30
    n_min_latency = math.ceil(2.0 * ((z_alpha + z_beta) ** 2) / (d_min**2))  # 331

    # Cohen's h for error-rate jump 0.1% -> 0.5%
    h_err = 2.0 * (math.asin(math.sqrt(0.005)) - math.asin(math.sqrt(0.001)))
    n_min_err = math.ceil(2.0 * ((z_alpha + z_beta) ** 2) / (h_err**2))  # 4,858

    return {
        "cases": cases,
        "n_min_latency_d030": n_min_latency,
        "cohen_h_01_to_05pct": h_err,
        "n_min_error_rate": n_min_err,
    }


# ---------------------------------------------------------------------------
# Model 3: High-Dimensional DIFF Operator (Support & RiskRatio)
# ---------------------------------------------------------------------------


def model3_diff_risk_ratio() -> Dict[str, object]:
    n_all = 100_000
    e_all = 3_200
    n_s = 4_000
    e_s = 3_000
    n_not = n_all - n_s  # 96,000
    e_not = e_all - e_s  # 200

    p_slice = e_s / n_s  # 0.75
    p_outside = e_not / n_not  # 0.0020833...
    support_pct = (e_s / e_all) * 100.0  # 93.75%
    risk_ratio = p_slice / p_outside  # 360.0x

    return {
        "global_err_pct": (e_all / n_all) * 100.0,
        "slice_err_pct": p_slice * 100.0,
        "outside_err_pct": p_outside * 100.0,
        "support_pct": support_pct,
        "risk_ratio": risk_ratio,
    }


# ---------------------------------------------------------------------------
# Model 4: Leaf-Ward Service Graph Cascade Alert Folding
# ---------------------------------------------------------------------------


def model4_cascade_folding() -> Dict[str, object]:
    by_service = {
        "api_gateway": 18,
        "checkout_svc": 14,
        "order_svc": 10,
        "cart_svc": 7,
        "redis_cart_root": 1,
    }
    total_alerts = sum(by_service.values())
    root_alerts = 1
    suppressed = total_alerts - root_alerts
    fold_pct = (suppressed / total_alerts) * 100.0
    return {
        "by_service": by_service,
        "total_alerts": total_alerts,
        "root_alerts": root_alerts,
        "suppressed_alerts": suppressed,
        "folding_ratio_pct": fold_pct,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-16",
        "model1_triage_and_suspicion": model1_triage_and_suspicion(),
        "model2_aca_statistics": model2_aca_statistics(),
        "model3_diff_risk_ratio": model3_diff_risk_ratio(),
        "model4_cascade_folding": model4_cascade_folding(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_triage_and_suspicion"]
    print("=== MODEL 1: Change-Aware Triage MTTR, Budget & Suspicion Score ===")
    print(
        f"  MTTR: {m1['manual_min']:.0f} min -> {m1['triage_min']:.0f} min (-{m1['mttr_reduction_pct']:.1f}%) | "
        f"14.4x SLO burn: {m1['manual_slo_budget_pct']:.2f}% -> {m1['triage_slo_budget_pct']:.2f}%"
    )
    print(
        f"  suspicion @ 4 min: self/cell={m1['score_self_cell_4m']:.3f}, "
        f"callee/cell={m1['score_callee_cell_4m']:.3f}, self/global={m1['score_self_global_4m']:.3f}"
    )

    m2 = data["model2_aca_statistics"]
    print("\n=== MODEL 2: ACA Welch t + Cohen's d & Minimum Sample Floor ===")
    for name, c in m2["cases"].items():
        print(f"  {name:22s} | d={c['cohen_d']:+.3f} | t={c['welch_t']:+.2f} (df={c['df']:.1f})")
    print(
        f"  n_min(alpha=0.01, power=0.90): latency(d=0.30)={m2['n_min_latency_d030']}, "
        f"error 0.1%->0.5%(h={m2['cohen_h_01_to_05pct']:.4f})={m2['n_min_error_rate']:,}"
    )

    m3 = data["model3_diff_risk_ratio"]
    print("\n=== MODEL 3: High-Dimensional DIFF RiskRatio ===")
    print(
        f"  global={m3['global_err_pct']:.1f}% | bad slice={m3['slice_err_pct']:.1f}% vs outside={m3['outside_err_pct']:.4f}% -> "
        f"Support={m3['support_pct']:.2f}%, RiskRatio={m3['risk_ratio']:.1f}x"
    )

    m4 = data["model4_cascade_folding"]
    print("\n=== MODEL 4: Leaf-Ward Cascade Alert Folding ===")
    print(
        f"  {m4['total_alerts']} alerts -> {m4['root_alerts']} root cause ({m4['suppressed_alerts']} suppressed, {m4['folding_ratio_pct']:.1f}%)"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_triage_and_suspicion"]
    assert abs(m1["mttr_reduction_pct"] - 85.7143) < 0.05
    assert abs(m1["manual_slo_budget_pct"] - 1.4) < 1e-6
    assert abs(m1["triage_slo_budget_pct"] - 0.2) < 1e-6
    assert m1["score_self_cell_4m"] > 0.76

    m2 = data["model2_aca_statistics"]
    c1 = m2["cases"]["real_regression"]
    c2 = m2["cases"]["large_n_micro_drift"]
    c3 = m2["cases"]["undersampled_canary"]
    assert abs(c1["cohen_d"] - 0.863) < 0.005
    assert abs(c1["welch_t"] - 15.48) < 0.02
    assert abs(c1["df"] - 682.2) < 0.5
    assert abs(c2["cohen_d"] - 0.040) < 0.001
    assert abs(c2["welch_t"] - 6.325) < 0.01
    assert abs(c3["cohen_d"] - 0.352) < 0.005
    assert abs(c3["welch_t"] - 0.965) < 0.01
    assert m2["n_min_latency_d030"] == 331
    assert abs(m2["n_min_error_rate"] - 4858) <= 2

    m3 = data["model3_diff_risk_ratio"]
    assert abs(m3["support_pct"] - 93.75) < 1e-6
    assert abs(m3["risk_ratio"] - 360.0) < 1e-6

    m4 = data["model4_cascade_folding"]
    assert m4["total_alerts"] == 50
    assert m4["suppressed_alerts"] == 49
    assert abs(m4["folding_ratio_pct"] - 98.0) < 1e-6

    print("calc/16.py selftest: ALL PASS")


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

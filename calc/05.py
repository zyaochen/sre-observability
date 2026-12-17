#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-05: Meta-Monitoring Isolation, CCF Beta-Factor, Watchdog TTL & Quorum.

Covers four quantitative models cited in book/05-meta-monitoring-plane.md:
  1. IEC 61508 Common Cause Failure (CCF) beta-factor conditional blindness:
     P(M_down | D_down) = beta + (1 - beta) * p_ind across beta = 0.85, 0.35, 0.08, 0.00
     at p_ind = 0.10% (0.10% -> 85.02%, 850x degradation).
  2. Dead Man's Switch (`Watchdog`) TTL & false-alarm interval:
     60 s repeat, m = 3 -> 180 s TTL; at 2% per-push drop, P_false = 0.0008% (MTBF 86.8 days).
  3. External 5-POP Blackbox Quorum (`k-of-5`) binomial false-alarm & missed-detection rates
     at single-POP flap 2% and detection 85% (k = 3: FA 0.0078%, MD 2.66%).
  4. Local blackbox WAL outage buffer & catch-up drain (`50 GiB`, `20 MiB/s`, `2.5x` replay):
     uncompressed C=1 (0.71 h, 140.6 GiB needed for 2 h) vs assumed 4:1 C=4 (2.84 h, drain 1.90 h).

Standard library only. Run directly:
  python3 calc/05.py
  python3 calc/05.py --selftest
  python3 calc/05.py --json
"""

from __future__ import annotations

import json
import math
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Common Cause Failure (CCF) Beta-Factor Conditional Blindness
# ---------------------------------------------------------------------------


def model1_ccf_blindness() -> Dict[str, object]:
    p_ind = 0.001  # 0.10% independent unavailability
    tiers = [
        ("same_k8s_cni_dns_sso", 0.85),
        ("same_az_nat_dns", 0.35),
        ("same_cloud_global_iam", 0.08),
        ("heterogeneous_cloud_oob", 0.00),
    ]
    rows = []
    for label, beta in tiers:
        cond = beta + (1.0 - beta) * p_ind
        rows.append(
            {
                "tier": label,
                "beta": beta,
                "cond_blind_pct": cond * 100.0,
                "ratio_vs_decoupled": cond / p_ind,
            }
        )
    return {"p_ind_pct": p_ind * 100.0, "rows": rows}


# ---------------------------------------------------------------------------
# Model 2: Dead Man's Switch (`Watchdog`) TTL & False-Alarm MTBF
# ---------------------------------------------------------------------------


def model2_watchdog_ttl() -> Dict[str, object]:
    repeat_s = 60.0
    p_drop = 0.02
    rows = []
    for misses in [1, 2, 3, 4]:
        ttl_s = misses * repeat_s
        p_false = p_drop**misses
        expected_min = (repeat_s / 60.0) / p_false
        expected_days = expected_min / 1440.0
        false_per_hour = (3600.0 / repeat_s) * p_false
        rows.append(
            {
                "allowed_misses": misses,
                "ttl_s": ttl_s,
                "p_false_pct": p_false * 100.0,
                "false_per_hour": false_per_hour,
                "mtbf_min": expected_min,
                "mtbf_days": expected_days,
            }
        )
    return {"repeat_s": repeat_s, "p_drop_pct": p_drop * 100.0, "rows": rows}


# ---------------------------------------------------------------------------
# Model 3: Multi-POP `k-of-5` Quorum Binomial Trade-Off
# ---------------------------------------------------------------------------


def model3_probe_quorum() -> Dict[str, object]:
    n = 5
    p_fp = 0.02
    p_det = 0.85
    rows = []
    for k in range(1, n + 1):
        fa = sum(
            math.comb(n, i) * (p_fp**i) * ((1.0 - p_fp) ** (n - i))
            for i in range(k, n + 1)
        )
        md = sum(
            math.comb(n, i) * (p_det**i) * ((1.0 - p_det) ** (n - i))
            for i in range(k)
        )
        rows.append(
            {
                "quorum_k": k,
                "total_n": n,
                "false_alarm_pct": fa * 100.0,
                "missed_detect_pct": md * 100.0,
            }
        )
    return {"total_n": n, "p_fp_pct": p_fp * 100.0, "p_det_pct": p_det * 100.0, "rows": rows}


# ---------------------------------------------------------------------------
# Model 4: Local Blackbox WAL Outage Buffer & Catch-Up Drain
# ---------------------------------------------------------------------------


def model4_blackbox_wal() -> Dict[str, object]:
    disk_gib = 50.0
    raw_mib_s = 20.0
    replay_mult = 2.5
    rows = []
    for label, comp in [("uncompressed_protobuf_C1", 1.0), ("assumed_4to1_C4", 4.0)]:
        disk_mib_s = raw_mib_s / comp
        buf_h = (disk_gib * 1024.0) / (disk_mib_s * 3600.0)
        drain_h = buf_h / (replay_mult - 1.0)
        gib_for_2h = (disk_mib_s * 2.0 * 3600.0) / 1024.0
        rows.append(
            {
                "mode": label,
                "compression_ratio": comp,
                "disk_write_mib_s": disk_mib_s,
                "outage_buffer_h": buf_h,
                "catchup_drain_h": drain_h,
                "gib_required_for_2h": gib_for_2h,
            }
        )
    return {"disk_gib": disk_gib, "raw_mib_s": raw_mib_s, "replay_mult": replay_mult, "rows": rows}


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-05",
        "model1_ccf_blindness": model1_ccf_blindness(),
        "model2_watchdog_ttl": model2_watchdog_ttl(),
        "model3_probe_quorum": model3_probe_quorum(),
        "model4_blackbox_wal": model4_blackbox_wal(),
    }


def print_report(data: Dict[str, object]) -> None:
    print("=== MODEL 1: CCF Beta-Factor Conditional Blindness (p_ind=0.10%) ===")
    for r in data["model1_ccf_blindness"]["rows"]:
        print(
            f"  {r['tier']:26s} | beta={r['beta']:.2f} | P(M_down|D_down)={r['cond_blind_pct']:6.2f}% "
            f"({r['ratio_vs_decoupled']:6.1f}x)"
        )

    print("\n=== MODEL 2: Dead Man's Switch Watchdog TTL (60 s repeat, 2% drop) ===")
    for r in data["model2_watchdog_ttl"]["rows"]:
        print(
            f"  m={r['allowed_misses']} | TTL={r['ttl_s']:3.0f} s | P_false={r['p_false_pct']:.6f}% | "
            f"false/h={r['false_per_hour']:.4f} | MTBF={r['mtbf_days']:8.2f} d ({r['mtbf_min']:,.0f} min)"
        )

    print("\n=== MODEL 3: Multi-POP k-of-5 Quorum (p_fp=2%, p_det=85%) ===")
    for r in data["model3_probe_quorum"]["rows"]:
        print(
            f"  k={r['quorum_k']}/5 | false_alarm={r['false_alarm_pct']:7.4f}% | "
            f"missed_detect={r['missed_detect_pct']:6.2f}%"
        )

    print("\n=== MODEL 4: Local Blackbox WAL Outage Buffer (50 GiB, 20 MiB/s, 2.5x replay) ===")
    for r in data["model4_blackbox_wal"]["rows"]:
        print(
            f"  {r['mode']:26s} | write={r['disk_write_mib_s']:5.2f} MiB/s | "
            f"buf={r['outage_buffer_h']:.2f} h | drain={r['catchup_drain_h']:.2f} h | "
            f"2h_need={r['gib_required_for_2h']:.2f} GiB"
        )


def selftest() -> None:
    data = compute_all()

    ccf = data["model1_ccf_blindness"]["rows"]
    assert abs(ccf[0]["cond_blind_pct"] - 85.015) < 1e-6
    assert abs(ccf[0]["ratio_vs_decoupled"] - 850.15) < 1e-6
    assert abs(ccf[1]["cond_blind_pct"] - 35.065) < 1e-6
    assert abs(ccf[2]["cond_blind_pct"] - 8.092) < 1e-6
    assert abs(ccf[3]["cond_blind_pct"] - 0.10) < 1e-6

    wd = data["model2_watchdog_ttl"]["rows"]
    assert abs(wd[0]["false_per_hour"] - 1.2) < 1e-9
    assert wd[2]["ttl_s"] == 180.0
    assert abs(wd[2]["p_false_pct"] - 0.0008) < 1e-9
    assert abs(wd[2]["mtbf_min"] - 125_000.0) < 1e-6
    assert abs(wd[2]["mtbf_days"] - 86.805556) < 0.01

    q = data["model3_probe_quorum"]["rows"]
    assert abs(q[0]["false_alarm_pct"] - 9.6079) < 0.001
    assert abs(q[1]["false_alarm_pct"] - 0.3842) < 0.001
    assert abs(q[2]["false_alarm_pct"] - 0.0078) < 0.001
    assert abs(q[2]["missed_detect_pct"] - 2.6606) < 0.01
    assert abs(q[3]["missed_detect_pct"] - 16.4844) < 0.01
    assert abs(q[4]["missed_detect_pct"] - 55.6295) < 0.01

    wal = data["model4_blackbox_wal"]["rows"]
    assert abs(wal[0]["outage_buffer_h"] - 0.7111) < 0.01
    assert abs(wal[0]["catchup_drain_h"] - 0.4741) < 0.01
    assert abs(wal[0]["gib_required_for_2h"] - 140.625) < 1e-6
    assert abs(wal[1]["outage_buffer_h"] - 2.8444) < 0.01
    assert abs(wal[1]["catchup_drain_h"] - 1.8963) < 0.01

    print("calc/05.py selftest: ALL PASS")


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

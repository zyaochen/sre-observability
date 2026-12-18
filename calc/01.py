#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-01: Telemetry Math, Counter Extrapolation, Linear Buckets & DDSketch/Native Histograms.

Covers four quantitative models cited in book/01-telemetry-math-histograms.md:
  1. Bimodal latency mean illusion (98% @ 2 ms + 2% @ 502 ms -> avg=12 ms, 5-hop fanout 9.61%)
     and cross-instance avg(p99) distortion under skewed traffic (99 ms vs real 850 ms).
  2. PromQL rate()/increase() boundary extrapolation (45 s span in 60 s window -> 1.333x),
     Nyquist microburst miss & double-reset probability (15 s vs 60 s scrape), and
     Coordinated Omission (closed-loop 10 ms vs open-loop 1010 ms P99).
  3. Classic static `le` linear interpolation worst-case error ((100, 1000] ms @ 0.95 -> 955 ms,
     855% overshoot; (1.0, 2.5] s @ 0.80 -> 2.200 s, 120% overshoot).
  4. DDSketch logarithmic bucket sizing (alpha=1%, [1 ms, 60 s] -> 552 buckets, 4416 B) and
     Base2 Exponential / Native Histogram schema relative error bounds (schema 8, 7, 5).

Standard library only. Run directly:
  python3 calc/01.py
  python3 calc/01.py --selftest
  python3 calc/01.py --json
"""

from __future__ import annotations

import json
import math
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Bimodal Mean Illusion & Cross-Instance avg(p99) Distortion
# ---------------------------------------------------------------------------


def model1_bimodal_and_avg_p99() -> Dict[str, object]:
    fast_frac, fast_ms = 0.98, 2.0
    slow_frac, slow_ms = 0.02, 502.0
    bimodal_avg_ms = fast_frac * fast_ms + slow_frac * slow_ms
    fanout_hops = 5
    fanout_slow_prob = 1.0 - (1.0 - slow_frac) ** fanout_hops

    # 10 pods: 1 hot pod (910 QPS, p99=900 ms) + 9 idle pods (10 QPS each, p99=10 ms)
    hot_p99_ms, idle_p99_ms = 900.0, 10.0
    naive_avg_p99_ms = (hot_p99_ms + 9 * idle_p99_ms) / 10.0
    true_global_p99_ms = 850.0
    dilution_ratio = true_global_p99_ms / naive_avg_p99_ms

    return {
        "bimodal_avg_ms": bimodal_avg_ms,
        "bimodal_p95_ms": fast_ms,
        "bimodal_p99_ms": slow_ms,
        "fanout_hops": fanout_hops,
        "fanout_slow_prob_pct": fanout_slow_prob * 100.0,
        "naive_avg_p99_ms": naive_avg_p99_ms,
        "true_global_p99_ms": true_global_p99_ms,
        "dilution_ratio": dilution_ratio,
    }


# ---------------------------------------------------------------------------
# Model 2: PromQL Extrapolation, Nyquist Microburst & Coordinated Omission
# ---------------------------------------------------------------------------


def model2_sampling_and_omission() -> Dict[str, object]:
    # PromQL increase(err[1m]) with samples at t=5, 20, 35, 50 s
    window_s = 60.0
    span_s = 50.0 - 5.0
    raw_delta = 4.0
    extrap_factor = window_s / span_s
    extrap_increase = raw_delta * extrap_factor

    # Nyquist microburst (0.5 s burst) & Poisson double-reset (mean 60 s)
    burst_s = 0.5
    mean_reset_s = 60.0
    nyquist_hz = 2.0 / burst_s
    scrape_rows = []
    for scrape_s in [15.0, 60.0]:
        detect = min(1.0, burst_s / scrape_s)
        miss = 1.0 - detect
        mu = scrape_s / mean_reset_s
        double_reset = 1.0 - math.exp(-mu) * (1.0 + mu)
        scrape_rows.append(
            {
                "scrape_s": scrape_s,
                "detect_pct": detect * 100.0,
                "miss_pct": miss * 100.0,
                "nyquist_hz": nyquist_hz,
                "double_reset_pct": double_reset * 100.0,
            }
        )

    # Coordinated Omission: 100 req/s over 100 s, normal 10 ms, 2000 ms STW GC pause
    total_s = 100
    rate_rps = 100
    normal_ms = 10.0
    pause_ms = 2000.0
    scheduled_total = total_s * rate_rps
    pause_requests = int((pause_ms / 1000.0) * rate_rps)  # 200 requests
    omitted_requests = pause_requests - 1  # 199 omitted
    closed_samples = scheduled_total - omitted_requests  # 9,801 samples
    closed_slow_pct = (1.0 / closed_samples) * 100.0
    closed_p99_ms = normal_ms

    # Open-loop latencies during pause: 2000, 1990, ..., 10 ms -> 100th slowest = 1010 ms
    open_pause_latencies = [pause_ms - i * normal_ms for i in range(pause_requests)]
    open_latencies = [normal_ms] * (scheduled_total - pause_requests) + open_pause_latencies
    open_latencies.sort()
    # 99th percentile (100th largest out of 10,000 -> index 9900)
    open_p99_ms = open_latencies[int(0.99 * scheduled_total)]

    return {
        "promql_span_s": span_s,
        "promql_extrap_factor": extrap_factor,
        "promql_extrap_increase": extrap_increase,
        "scrape_rows": scrape_rows,
        "co_scheduled_total": scheduled_total,
        "co_omitted_requests": omitted_requests,
        "co_closed_samples": closed_samples,
        "co_closed_slow_pct": closed_slow_pct,
        "co_closed_p99_ms": closed_p99_ms,
        "co_open_p99_ms": open_p99_ms,
        "co_underestimate_ratio": open_p99_ms / closed_p99_ms,
    }


# ---------------------------------------------------------------------------
# Model 3: Classic Static `le` Linear Interpolation Error
# ---------------------------------------------------------------------------


def linear_hist_case(
    label: str, low: float, high: float, rank_frac: float
) -> Dict[str, object]:
    width = high - low
    est = low + rank_frac * width
    worst_abs = max(rank_frac * width, (1.0 - rank_frac) * width)
    max_rel_overshoot = (est - low) / low
    return {
        "label": label,
        "low": low,
        "high": high,
        "rank_frac": rank_frac,
        "linear_est": est,
        "worst_abs_err": worst_abs,
        "max_rel_overshoot_pct": max_rel_overshoot * 100.0,
    }


def model3_linear_buckets() -> Dict[str, object]:
    rows = [
        linear_hist_case("wide_ms_p99", 100.0, 1000.0, 0.95),
        linear_hist_case("wide_ms_mid", 100.0, 1000.0, 0.50),
        linear_hist_case("def_bucket_s_p99", 1.0, 2.5, 0.80),
    ]
    # Cache-hit-rate artifact for true 120 ms tail in (100, 1000] ms
    artifact_rows = []
    for cache_hit_pct in [80.0, 89.0, 98.0, 98.9]:
        miss_frac = 1.0 - cache_hit_pct / 100.0
        rf = (0.99 - cache_hit_pct / 100.0) / miss_frac
        est = 100.0 + rf * 900.0
        artifact_rows.append(
            {
                "cache_hit_pct": cache_hit_pct,
                "rank_frac": rf,
                "reported_p99_ms": est,
            }
        )
    return {"rows": rows, "cache_hit_artifacts": artifact_rows}


# ---------------------------------------------------------------------------
# Model 4: DDSketch & Base2 Exponential / Native Histogram Sizing
# ---------------------------------------------------------------------------


def model4_exponential_histograms() -> Dict[str, object]:
    dd_rows = []
    for label, alpha, xmin, xmax in [
        ("std_1ms_60s_1pct", 0.01, 0.001, 60.0),
        ("full_1us_1h_1pct", 0.01, 1e-6, 3600.0),
        ("loose_1ms_60s_2pct", 0.02, 0.001, 60.0),
        ("fin_1ms_60s_0.5pct", 0.005, 0.001, 60.0),
    ]:
        gamma = (1.0 + alpha) / (1.0 - alpha)
        buckets = math.ceil(math.log(xmax / xmin) / math.log(gamma)) + 1
        dense_bytes = buckets * 8
        dd_rows.append(
            {
                "label": label,
                "alpha_pct": alpha * 100.0,
                "min_s": xmin,
                "max_s": xmax,
                "gamma": gamma,
                "buckets": buckets,
                "dense_bytes": dense_bytes,
            }
        )

    native_rows = []
    for schema in [8, 7, 5]:
        base = 2.0 ** (2.0 ** (-schema))
        buckets_per_doubling = 2**schema
        max_rel_err = (base - 1.0) / (base + 1.0)
        native_rows.append(
            {
                "schema": schema,
                "base": base,
                "buckets_per_doubling": buckets_per_doubling,
                "max_rel_err_pct": max_rel_err * 100.0,
            }
        )
    return {"ddsketch": dd_rows, "native_schemas": native_rows}


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-01",
        "model1_bimodal_and_avg_p99": model1_bimodal_and_avg_p99(),
        "model2_sampling_and_omission": model2_sampling_and_omission(),
        "model3_linear_buckets": model3_linear_buckets(),
        "model4_exponential_histograms": model4_exponential_histograms(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_bimodal_and_avg_p99"]
    print("=== MODEL 1: Bimodal Mean Illusion & avg(p99) Distortion ===")
    print(
        f"  bimodal avg={m1['bimodal_avg_ms']:.2f} ms (P95={m1['bimodal_p95_ms']:.0f} ms, "
        f"P99={m1['bimodal_p99_ms']:.0f} ms) | {m1['fanout_hops']}-hop slow prob={m1['fanout_slow_prob_pct']:.2f}%"
    )
    print(
        f"  skewed 10 pods: naive avg(p99)={m1['naive_avg_p99_ms']:.1f} ms vs "
        f"true global P99={m1['true_global_p99_ms']:.1f} ms ({m1['dilution_ratio']:.2f}x dilution)"
    )

    m2 = data["model2_sampling_and_omission"]
    print("\n=== MODEL 2: PromQL Extrapolation, Nyquist Microburst & Coordinated Omission ===")
    print(
        f"  PromQL rate[1m]: span={m2['promql_span_s']:.0f} s -> factor={m2['promql_extrap_factor']:.3f}x, "
        f"delta 4 -> {m2['promql_extrap_increase']:.2f}"
    )
    for r in m2["scrape_rows"]:
        print(
            f"  scrape={r['scrape_s']:4.0f} s | detect={r['detect_pct']:5.2f}% | "
            f"miss={r['miss_pct']:6.2f}% | Nyquist>={r['nyquist_hz']:.2f} Hz | "
            f">=2 resets={r['double_reset_pct']:5.2f}%"
        )
    print(
        f"  Coordinated Omission: omitted={m2['co_omitted_requests']}, closed P99={m2['co_closed_p99_ms']:.0f} ms "
        f"vs open P99={m2['co_open_p99_ms']:.0f} ms ({m2['co_underestimate_ratio']:.0f}x underestimate)"
    )

    print("\n=== MODEL 3: Classic Static `le` Linear Interpolation Error ===")
    for r in data["model3_linear_buckets"]["rows"]:
        print(
            f"  {r['label']:18s} | ({r['low']}, {r['high']}] @ f={r['rank_frac']:.2f} -> "
            f"est={r['linear_est']:.3f} | worst_abs={r['worst_abs_err']:.3f} | "
            f"overshoot={r['max_rel_overshoot_pct']:.1f}%"
        )

    print("\n=== MODEL 4: DDSketch & Base2 Native Histogram Precision ===")
    for r in data["model4_exponential_histograms"]["ddsketch"]:
        print(
            f"  {r['label']:20s} | alpha={r['alpha_pct']:4.1f}% | gamma={r['gamma']:.6f} | "
            f"buckets={r['buckets']:4d} | dense={r['dense_bytes']:,} B"
        )
    for r in data["model4_exponential_histograms"]["native_schemas"]:
        print(
            f"  Native schema={r['schema']} | base={r['base']:.6f} | "
            f"buckets/2x={r['buckets_per_doubling']:3d} | max_rel_err={r['max_rel_err_pct']:.3f}%"
        )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_bimodal_and_avg_p99"]
    assert abs(m1["bimodal_avg_ms"] - 12.0) < 1e-9
    assert abs(m1["fanout_slow_prob_pct"] - 9.60792032) < 0.01
    assert abs(m1["naive_avg_p99_ms"] - 99.0) < 1e-9

    m2 = data["model2_sampling_and_omission"]
    assert abs(m2["promql_extrap_factor"] - 4.0 / 3.0) < 1e-9
    assert abs(m2["promql_extrap_increase"] - 5.3333333) < 1e-4
    s15, s60 = m2["scrape_rows"]
    assert abs(s15["detect_pct"] - 3.3333) < 0.01
    assert abs(s15["miss_pct"] - 96.6667) < 0.01
    assert abs(s15["double_reset_pct"] - 2.6499) < 0.01
    assert abs(s60["detect_pct"] - 0.8333) < 0.01
    assert abs(s60["miss_pct"] - 99.1667) < 0.01
    assert abs(s60["double_reset_pct"] - 26.4241) < 0.01
    assert m2["co_omitted_requests"] == 199
    assert m2["co_closed_samples"] == 9801
    assert abs(m2["co_open_p99_ms"] - 1010.0) < 1e-9
    assert abs(m2["co_underestimate_ratio"] - 101.0) < 1e-9

    m3 = data["model3_linear_buckets"]["rows"]
    assert abs(m3[0]["linear_est"] - 955.0) < 1e-9
    assert abs(m3[0]["worst_abs_err"] - 855.0) < 1e-9
    assert abs(m3[0]["max_rel_overshoot_pct"] - 855.0) < 1e-9
    assert abs(m3[1]["linear_est"] - 550.0) < 1e-9
    assert abs(m3[2]["linear_est"] - 2.2) < 1e-9
    assert abs(m3[2]["max_rel_overshoot_pct"] - 120.0) < 1e-9

    dd = data["model4_exponential_histograms"]["ddsketch"]
    assert dd[0]["buckets"] == 552 and dd[0]["dense_bytes"] == 4416
    assert abs(dd[0]["gamma"] - 1.02020202) < 1e-6
    assert dd[1]["buckets"] == 1102 and dd[1]["dense_bytes"] == 8816
    assert dd[2]["buckets"] == 277 and dd[2]["dense_bytes"] == 2216
    assert dd[3]["buckets"] == 1102 and dd[3]["dense_bytes"] == 8816

    ns = data["model4_exponential_histograms"]["native_schemas"]
    assert abs(ns[0]["max_rel_err_pct"] - 0.135) < 0.005
    assert abs(ns[1]["max_rel_err_pct"] - 0.271) < 0.005
    assert abs(ns[2]["max_rel_err_pct"] - 1.083) < 0.005

    print("calc/01.py selftest: ALL PASS")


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

#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-06: TSDB Gorilla Compression, Series Churn, Index Addressing & WAL Replay.

Covers four quantitative models cited in book/06-tsdb-gorilla-internals.md:
  1. Gorilla Delta-of-Delta & XOR bit-packing across 5 signal regimes (10M series, 15 s ->
     57.6B samples/day): steady 1.366 B (78.70 GB/d) vs jitter + high entropy 9.125 B (525.60 GB/d, 6.68x).
  2. Series Churn in the 2 h Head block (500k active, 150%/h -> 4.00x = 2M series, 5.72 GiB RAM)
     and 16 B-aligned 32-bit SeriesRef addressing ceiling (64 GiB single-block index).
  3. Inverted Postings memory/size footprint (15,000 refs = 60,000 B; all-postings 10M refs = 40 MB).
  4. WAL replay OOM spike vs graceful shutdown snapshot (64 GiB steady -> 118 GiB peak = 1.84x vs
     66 GiB = 1.03x; GOMEMLIMIT 82% = 92 GiB / auto 90% = 100.8 GiB on 112 GiB container).

Standard library only. Run directly:
  python3 calc/06.py
  python3 calc/06.py --selftest
  python3 calc/06.py --json
"""

from __future__ import annotations

import json
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Gorilla Compression Across Five Signal Regimes
# ---------------------------------------------------------------------------


def model1_gorilla_regimes() -> Dict[str, object]:
    series = 10_000_000
    scrape_s = 15.0
    samples_day = series * (86400.0 / scrape_s)
    raw_gb_day = (samples_day * 16.0) / 1e9

    regimes = [
        ("gorilla_steady", 59.0, 96.0, 22.0),
        ("high_rate_counter", 15.0, 96.0, 22.0),
        ("unrounded_float_ratio", 5.0, 96.0, 54.0),
        ("jitter_high_entropy", 0.0, 0.0, 64.0),
    ]
    rows = []
    steady_bps = None
    for name, same_pct, ts0_pct, chg_bits in regimes:
        p_ts = ts0_pct / 100.0
        p_same = same_pct / 100.0
        ts_bits = p_ts * 1.0 + (1.0 - p_ts) * 9.0
        val_bits = p_same * 1.0 + (1.0 - p_same) * chg_bits
        bps = (ts_bits + val_bits) / 8.0
        if steady_bps is None:
            steady_bps = bps
        daily_gb = (samples_day * bps) / 1e9
        rows.append(
            {
                "regime": name,
                "ts_bits": ts_bits,
                "val_bits": val_bits,
                "bytes_per_sample": bps,
                "ratio_vs_16B": 16.0 / bps,
                "blowup_vs_steady": bps / steady_bps,
                "daily_gb": daily_gb,
                "chunk_120pts_bytes": 120.0 * bps,
            }
        )
    return {
        "active_series": series,
        "scrape_s": scrape_s,
        "samples_per_day": samples_day,
        "raw_16B_daily_gb": raw_gb_day,
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# Model 2: 2 h Head Series Churn & 16 B-Aligned SeriesRef Ceiling
# ---------------------------------------------------------------------------


def model2_head_churn_and_index() -> Dict[str, object]:
    active = 500_000
    turnover_h = 1.5
    head_h = 2.0
    bps = 3072.0
    mult = 1.0 + turnover_h * head_h
    head_series = active * mult
    head_ram_gib = (head_series * bps) / (1024.0**3)

    # 32-bit SeriesRef with 16 B alignment -> 64 GiB addressable index
    max_index_gib = ((2**32) * 16) / (1024.0**3)
    # Postings array sizes (4 B per 32-bit SeriesRef)
    app_api_kib = (15_000 * 4) / 1024.0
    status_500_kib = (3_200 * 4) / 1024.0
    all_postings_mib = (10_000_000 * 4) / (1024.0**2)
    return {
        "churn_mult": mult,
        "head_series": head_series,
        "head_ram_gib": head_ram_gib,
        "max_index_gib": max_index_gib,
        "app_api_postings_kib": app_api_kib,
        "status_500_postings_kib": status_500_kib,
        "all_postings_10M_mib": all_postings_mib,
    }


# ---------------------------------------------------------------------------
# Model 3: WAL Replay OOM Spike vs Shutdown Memory Snapshot
# ---------------------------------------------------------------------------


def model3_wal_replay_oom() -> Dict[str, object]:
    steady_gib = 64.0
    limit_gib = 112.0
    raw_replay_peak_gib = 118.0
    raw_replay_min = 12.0
    snap_peak_gib = 66.0
    snap_min = 1.8
    gomemlimit_82_gib = round(limit_gib * 0.8214)  # 92 GiB
    auto_gomemlimit_90_gib = limit_gib * 0.90

    return {
        "steady_rss_gib": steady_gib,
        "container_limit_gib": limit_gib,
        "raw_replay_peak_gib": raw_replay_peak_gib,
        "raw_replay_mult": raw_replay_peak_gib / steady_gib,
        "raw_replay_oom": raw_replay_peak_gib > limit_gib,
        "raw_replay_min": raw_replay_min,
        "snapshot_peak_gib": snap_peak_gib,
        "snapshot_mult": snap_peak_gib / steady_gib,
        "snapshot_min": snap_min,
        "startup_speedup": raw_replay_min / snap_min,
        "gomemlimit_tuned_gib": gomemlimit_82_gib,
        "gomemlimit_auto_90_gib": auto_gomemlimit_90_gib,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-06",
        "model1_gorilla_regimes": model1_gorilla_regimes(),
        "model2_head_churn_and_index": model2_head_churn_and_index(),
        "model3_wal_replay_oom": model3_wal_replay_oom(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_gorilla_regimes"]
    print(
        f"=== MODEL 1: Gorilla Bit-Packing ({m1['active_series']:,} series, 15 s = {m1['samples_per_day']/1e9:.1f}B/d, raw {m1['raw_16B_daily_gb']:.2f} GB/d) ==="
    )
    for r in m1["rows"]:
        print(
            f"  {r['regime']:24s} | {r['bytes_per_sample']:6.3f} B/smp ({r['ratio_vs_16B']:5.2f}x vs 16B, "
            f"{r['blowup_vs_steady']:.2f}x vs steady) | {r['daily_gb']:6.2f} GB/day"
        )

    m2 = data["model2_head_churn_and_index"]
    print("\n=== MODEL 2: 2h Head Churn & Postings Index Footprint ===")
    print(
        f"  500k active @ 150%/h -> {m2['churn_mult']:.2f}x = {m2['head_series']:,.0f} series ({m2['head_ram_gib']:.2f} GiB)"
    )
    print(
        f"  16 B-aligned SeriesRef ceiling={m2['max_index_gib']:.0f} GiB | "
        f"app=api {m2['app_api_postings_kib']:.1f} KiB, status=500 {m2['status_500_postings_kib']:.1f} KiB, "
        f"all 10M {m2['all_postings_10M_mib']:.1f} MiB"
    )

    m3 = data["model3_wal_replay_oom"]
    print("\n=== MODEL 3: WAL Replay Spike vs Shutdown Snapshot (64 GiB steady, 112 GiB limit) ===")
    print(
        f"  raw WAL replay: {m3['raw_replay_peak_gib']:.0f} GiB ({m3['raw_replay_mult']:.2f}x, OOM={m3['raw_replay_oom']}) in {m3['raw_replay_min']:.1f} min"
    )
    print(
        f"  shutdown snapshot: {m3['snapshot_peak_gib']:.0f} GiB ({m3['snapshot_mult']:.2f}x) in {m3['snapshot_min']:.1f} min ({m3['startup_speedup']:.2f}x faster) | "
        f"GOMEMLIMIT tuned={m3['gomemlimit_tuned_gib']} GiB, auto90%={m3['gomemlimit_auto_90_gib']:.1f} GiB"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_gorilla_regimes"]
    assert abs(m1["samples_per_day"] - 57.6e9) < 1e-6
    assert abs(m1["raw_16B_daily_gb"] - 921.60) < 1e-6
    r0, r1, r2, r3 = m1["rows"]
    assert abs(r0["bytes_per_sample"] - 1.36625) < 1e-6
    assert abs(r0["ratio_vs_16B"] - 11.7109) < 0.01
    assert abs(r0["daily_gb"] - 78.696) < 0.01
    assert abs(r1["bytes_per_sample"] - 2.52125) < 1e-6
    assert abs(r1["daily_gb"] - 145.224) < 0.01
    assert abs(r2["bytes_per_sample"] - 6.58375) < 1e-6
    assert abs(r2["daily_gb"] - 379.224) < 0.01
    assert abs(r3["bytes_per_sample"] - 9.125) < 1e-6
    assert abs(r3["daily_gb"] - 525.60) < 1e-6
    assert abs(r3["blowup_vs_steady"] - 6.6789) < 0.01

    m2 = data["model2_head_churn_and_index"]
    assert abs(m2["churn_mult"] - 4.0) < 1e-9
    assert m2["head_series"] == 2_000_000
    assert abs(m2["head_ram_gib"] - 5.7220) < 0.01
    assert abs(m2["max_index_gib"] - 64.0) < 1e-9
    assert abs(m2["app_api_postings_kib"] - 58.59375) < 0.01
    assert abs(m2["status_500_postings_kib"] - 12.5) < 1e-9
    assert abs(m2["all_postings_10M_mib"] - 38.147) < 0.05

    m3 = data["model3_wal_replay_oom"]
    assert abs(m3["raw_replay_mult"] - 1.84375) < 1e-6
    assert m3["raw_replay_oom"] is True
    assert abs(m3["snapshot_mult"] - 1.03125) < 1e-6
    assert abs(m3["gomemlimit_auto_90_gib"] - 100.8) < 1e-6

    print("calc/06.py selftest: ALL PASS")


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

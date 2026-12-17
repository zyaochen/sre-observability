#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-11: Columnar Log Engines, Bloom Filter Skipping & NVMe-S3 Tiering.

Covers four quantitative models cited in book/11-columnar-log-engines.md:
  1. 100 TB/day (30 d = 3,000 TB raw) three-generation footprint & ES shard wall:
     ES 1.5x * 2 replicas = 9,000 TB -> 180,000 shards (50 GB) -> 180 data nodes (1,000/node)
     vs Loki 8:1 = 375 TB vs ClickHouse 12:1 = 250 TB.
  2. Monthly storage + cross-AZ bill at 10 TB/day (30 d, S3 $23/TB-mo, GP3 $80/TB-mo, AZ $0.01/GB):
     ES $75,000/mo -> raw S3 $9,900/mo -> Loki 8:1 $1,237.50/mo -> ClickHouse 12:1 $825/mo (90.9x)
     -> ClickHouse 15:1 $660/mo (113.6x).
  3. MergeTree sparse primary index (1B rows / 8,192 = 122,071 marks) & Bloom Filter skipping
     (b = 4..16 -> b = 10 gives k = 7, FP = 0.82%, skip = 99.18%; high-freq word p = 0.2% hits ~100% granules).
  4. Hot NVMe (0-3 d, 10%, 2x @ $80) + Cold S3 (4-30 d, 90%, 1x @ $23) tiering ($36.7 vs $160/TB-mo = -77.1%).

Standard library only. Run directly:
  python3 calc/11.py
  python3 calc/11.py --selftest
  python3 calc/11.py --json
"""

from __future__ import annotations

import json
import math
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: 100 TB/day Three-Generation Footprint & ES Shard Ceiling
# ---------------------------------------------------------------------------


def model1_three_gen_footprint() -> Dict[str, object]:
    raw_tb_day = 100.0
    days = 30.0
    raw_total_tb = raw_tb_day * days  # 3,000 TB
    es_single_tb = raw_total_tb * 1.5  # 4,500 TB
    es_dual_tb = es_single_tb * 2.0  # 9,000 TB
    es_shards = int((es_dual_tb * 1000.0) / 50.0)  # 50 GB/shard -> 180,000
    es_min_nodes = math.ceil(es_shards / 1000)  # 1,000 shards/node -> 180 nodes
    loki_8to1_tb = raw_total_tb / 8.0  # 375 TB
    ch_12to1_tb = raw_total_tb / 12.0  # 250 TB
    return {
        "raw_total_tb": raw_total_tb,
        "es_single_tb": es_single_tb,
        "es_dual_tb": es_dual_tb,
        "es_shards_50gb": es_shards,
        "es_min_nodes": es_min_nodes,
        "loki_8to1_tb": loki_8to1_tb,
        "clickhouse_12to1_tb": ch_12to1_tb,
    }


# ---------------------------------------------------------------------------
# Model 2: 10 TB/day End-to-End Storage + Cross-AZ Monthly Bill
# ---------------------------------------------------------------------------


def model2_monthly_bill_10tb() -> Dict[str, object]:
    raw_tb_day = 10.0
    days = 30.0
    raw_tb = raw_tb_day * days  # 300 TB
    raw_az_usd = raw_tb_day * 30.0 * 1000.0 * 0.01  # $3,000/mo

    es_tb = raw_tb * 1.5 * 2.0  # 900 TB GP3 @ $80
    es_total = es_tb * 80.0 + raw_az_usd  # $75,000/mo

    rows = [
        {
            "engine": "ES_1.5x_2rep_GP3",
            "stored_tb": es_tb,
            "store_usd": es_tb * 80.0,
            "az_usd": raw_az_usd,
            "total_usd": es_total,
            "saving_vs_es_x": 1.0,
        }
    ]
    for name, ratio in [
        ("Raw_S3_1to1", 1.0),
        ("Loki_S3_8to1", 8.0),
        ("ClickHouse_12to1", 12.0),
        ("ClickHouse_15to1", 15.0),
    ]:
        st_tb = raw_tb / ratio
        st_usd = st_tb * 23.0
        az_usd = raw_az_usd / ratio
        tot = st_usd + az_usd
        rows.append(
            {
                "engine": name,
                "stored_tb": st_tb,
                "store_usd": st_usd,
                "az_usd": az_usd,
                "total_usd": tot,
                "saving_vs_es_x": es_total / tot,
            }
        )
    ch_100tb_12to1_usd = rows[3]["total_usd"] * 10.0
    return {"rows": rows, "ch_100tb_day_12to1_usd_mo": ch_100tb_12to1_usd}


# ---------------------------------------------------------------------------
# Model 3: Sparse Primary Index & Bloom Filter Granule Skipping
# ---------------------------------------------------------------------------


def model3_sparse_and_bloom() -> Dict[str, object]:
    granule_rows = 8192
    marks_1b = math.ceil(1_000_000_000 / granule_rows)
    granule_ms_at_500k_s = (granule_rows / 500_000.0) * 1000.0

    bloom_rows = []
    for b in [4, 6, 8, 10, 12, 16]:
        k = max(1, round(b * math.log(2.0)))
        fp = (1.0 - math.exp(-k / b)) ** k
        bloom_rows.append(
            {
                "bits_per_elem": b,
                "k_hashes": k,
                "fp_pct": fp * 100.0,
                "skip_pct": (1.0 - fp) * 100.0,
            }
        )

    # Granule true-hit probability P_hit = 1 - (1 - p_row)^8192
    sparse_hit_pct = (1.0 - (1.0 - 5e-7) ** granule_rows) * 100.0
    error_hit_pct = (1.0 - (1.0 - 0.002) ** granule_rows) * 100.0
    return {
        "granule_rows": granule_rows,
        "marks_for_1B_rows": marks_1b,
        "granule_span_ms_at_500k_s": granule_ms_at_500k_s,
        "bloom_rows": bloom_rows,
        "sparse_trace_hit_pct": sparse_hit_pct,
        "high_freq_error_0.2pct_hit_pct": error_hit_pct,
    }


# ---------------------------------------------------------------------------
# Model 4: Hot NVMe (0-3 d) + Cold S3 (4-30 d) Tiered Storage Unit Cost
# ---------------------------------------------------------------------------


def model4_hot_cold_tiering() -> Dict[str, object]:
    hot_frac = 3.0 / 30.0
    cold_frac = 27.0 / 30.0
    nvme_usd_tb = 80.0
    s3_usd_tb = 23.0
    all_hot_dual_usd = 2.0 * nvme_usd_tb  # $160/TB-mo
    tiered_usd = (2.0 * hot_frac * nvme_usd_tb) + (cold_frac * s3_usd_tb)  # 16.0 + 20.7 = $36.7
    saving_pct = (1.0 - tiered_usd / all_hot_dual_usd) * 100.0
    return {
        "all_hot_dual_usd_tb_mo": all_hot_dual_usd,
        "tiered_usd_tb_mo": tiered_usd,
        "saving_pct": saving_pct,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-11",
        "model1_three_gen_footprint": model1_three_gen_footprint(),
        "model2_monthly_bill_10tb": model2_monthly_bill_10tb(),
        "model3_sparse_and_bloom": model3_sparse_and_bloom(),
        "model4_hot_cold_tiering": model4_hot_cold_tiering(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_three_gen_footprint"]
    print("=== MODEL 1: 100 TB/day (30 d = 3,000 TB raw) Footprint & ES Shard Wall ===")
    print(
        f"  ES 1.5x*2={m1['es_dual_tb']:,.0f} TB ({m1['es_shards_50gb']:,} shards -> {m1['es_min_nodes']} nodes) | "
        f"Loki 8:1={m1['loki_8to1_tb']:.0f} TB | ClickHouse 12:1={m1['clickhouse_12to1_tb']:.0f} TB"
    )

    m2 = data["model2_monthly_bill_10tb"]
    print("\n=== MODEL 2: 10 TB/day Monthly Bill (Storage + Cross-AZ) ===")
    for r in m2["rows"]:
        print(
            f"  {r['engine']:18s} | {r['stored_tb']:6.2f} TB | store=${r['store_usd']:9,.2f} + "
            f"AZ=${r['az_usd']:8,.2f} = ${r['total_usd']:9,.2f}/mo ({r['saving_vs_es_x']:5.1f}x vs ES)"
        )

    m3 = data["model3_sparse_and_bloom"]
    print(f"\n=== MODEL 3: Sparse Index ({m3['marks_for_1B_rows']:,} marks / 1B rows) & Bloom Skip ===")
    for r in m3["bloom_rows"]:
        print(
            f"  b={r['bits_per_elem']:2d} bits/elem | k={r['k_hashes']:2d} | "
            f"FP={r['fp_pct']:5.2f}% | skip={r['skip_pct']:6.2f}%"
        )
    print(
        f"  granule hit prob (8,192 rows): sparse trace_id={m3['sparse_trace_hit_pct']:.2f}% vs "
        f"0.2% ERROR={m3['high_freq_error_0.2pct_hit_pct']:.4f}%"
    )

    m4 = data["model4_hot_cold_tiering"]
    print("\n=== MODEL 4: NVMe (0-3 d, 2x) + S3 (4-30 d, 1x) Tiered Unit Cost ===")
    print(
        f"  all-hot dual NVMe=${m4['all_hot_dual_usd_tb_mo']:.1f}/TB-mo vs tiered=${m4['tiered_usd_tb_mo']:.1f}/TB-mo "
        f"(saving {m4['saving_pct']:.1f}%)"
    )


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_three_gen_footprint"]
    assert m1["es_dual_tb"] == 9000.0
    assert m1["es_shards_50gb"] == 180_000
    assert m1["es_min_nodes"] == 180
    assert m1["loki_8to1_tb"] == 375.0
    assert m1["clickhouse_12to1_tb"] == 250.0

    m2 = data["model2_monthly_bill_10tb"]
    r = m2["rows"]
    assert abs(r[0]["total_usd"] - 75000.0) < 1e-6
    assert abs(r[1]["total_usd"] - 9900.0) < 1e-6
    assert abs(r[2]["total_usd"] - 1237.50) < 1e-6
    assert abs(r[3]["total_usd"] - 825.0) < 1e-6
    assert abs(r[3]["saving_vs_es_x"] - 90.9091) < 0.01
    assert abs(r[4]["total_usd"] - 660.0) < 1e-6
    assert abs(r[4]["saving_vs_es_x"] - 113.6364) < 0.01
    assert abs(m2["ch_100tb_day_12to1_usd_mo"] - 8250.0) < 1e-6

    m3 = data["model3_sparse_and_bloom"]
    assert m3["marks_for_1B_rows"] == 122_071
    assert abs(m3["granule_span_ms_at_500k_s"] - 16.384) < 1e-6
    b10 = m3["bloom_rows"][3]
    assert b10["k_hashes"] == 7
    assert abs(b10["fp_pct"] - 0.819) < 0.01
    assert abs(b10["skip_pct"] - 99.181) < 0.01
    assert abs(m3["sparse_trace_hit_pct"] - 0.4088) < 0.01
    assert m3["high_freq_error_0.2pct_hit_pct"] > 99.9999

    m4 = data["model4_hot_cold_tiering"]
    assert abs(m4["tiered_usd_tb_mo"] - 36.7) < 1e-6
    assert abs(m4["saving_pct"] - 77.0625) < 0.01

    print("calc/11.py selftest: ALL PASS")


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

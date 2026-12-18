#!/usr/bin/env python3
"""Reproducible arithmetic for OBS-10: Container stdout Pipe Blocking, Parsing CPU & Structured Log Cost.

Covers three quantitative models cited in book/10-log-collection-schema.md:
  1. Container `stdout` 64 KiB pipe saturation (64 MiB/s error burst fills in ~1 ms),
     global-mutex throughput ceiling (4 logs/req * 2 ms syscall -> 125 req/s), and
     lock-free RingBuffer sizing (8,192 slots * 2 KiB = 16 MiB, 80% drop watermark = 6,553 slots).
  2. DaemonSet 1-core CPU utilization across 5 parsing paths at 50,000 lines/s (512 B/line):
     PCRE+multiline 46.5% -> Grok 38.2% -> RE2 16.4% -> JSON+simdjson 6.8% (-85.4%) -> OTLP 3.2% (-93.1%).
  3. Structured columnar ZSTD log cost (`log_cost`: 30 d, $23/TB-mo, $0.01/GB cross-AZ) across
     4..20 TB/day and 1:1 / 4:1 / 8:1 ratios (10 TB/d: $9,900 -> $2,475 -> $1,237.50, -87.5%).

Standard library only. Run directly:
  python3 calc/10.py
  python3 calc/10.py --selftest
  python3 calc/10.py --json
"""

from __future__ import annotations

import json
import sys
from typing import Dict, List


# ---------------------------------------------------------------------------
# Model 1: Container 64 KiB stdout Pipe Saturation & Async RingBuffer
# ---------------------------------------------------------------------------


def model1_stdout_pipe_and_ring() -> Dict[str, object]:
    pipe_kib = 64.0
    stack_kib = 4.0
    err_lines_s = 16_384.0
    err_mib_s = (err_lines_s * stack_kib) / 1024.0  # 64.0 MiB/s
    pipe_fill_ms = (pipe_kib / (err_mib_s * 1024.0)) * 1000.0  # 0.9766 ms (~1 ms)

    # Global mutex serialization ceiling: 4 logs/req, 2 ms write syscall
    logs_per_req = 4
    write_ms = 2.0
    q_max_rps = 1000.0 / (logs_per_req * write_ms)

    # Bounded RingBuffer: 8,192 slots * 2 KiB = 16 MiB; 80% high-water = 6,553 slots
    ring_slots = 8192
    slot_kib = 2.0
    ring_mib = (ring_slots * slot_kib) / 1024.0
    high_water_slots = (ring_slots * 4) // 5  # integer floor matches Go code `RingCapacity * 4 / 5`

    return {
        "pipe_kib": pipe_kib,
        "err_burst_mib_s": err_mib_s,
        "pipe_fill_ms": pipe_fill_ms,
        "mutex_q_max_rps": q_max_rps,
        "ring_slots": ring_slots,
        "ring_mib": ring_mib,
        "high_water_slots": high_water_slots,
    }


# ---------------------------------------------------------------------------
# Model 2: Five Log Parsing Paths CPU Overhead (50,000 lines/s, 512 B/line)
# ---------------------------------------------------------------------------


def model2_parsing_cpu() -> Dict[str, object]:
    lines_s = 50_000
    bytes_per_line = 512
    ingest_mb_s = (lines_s * bytes_per_line) / 1e6
    pcre_cpu = 46.5
    paths = [
        ("pcre_multiline", 46.5),
        ("grok_15_groups", 38.2),
        ("re2_linear", 16.4),
        ("json_simdjson", 6.8),
        ("otlp_binary", 3.2),
    ]
    rows = [
        {
            "path": name,
            "cpu_pct_1core": cpu,
            "exceeds_40pct_redline": cpu > 40.0,
            "reduction_vs_pcre_pct": (1.0 - cpu / pcre_cpu) * 100.0,
        }
        for name, cpu in paths
    ]
    return {"lines_per_s": lines_s, "ingest_mb_s": ingest_mb_s, "rows": rows}


# ---------------------------------------------------------------------------
# Model 3: Structured Columnar ZSTD Log Cost (`log_cost`)
# ---------------------------------------------------------------------------


def model3_log_cost() -> Dict[str, object]:
    retention_d = 30.0
    store_usd_tb_mo = 23.0
    az_usd_gb = 0.01

    ratios_10tb = []
    for ratio in [1.0, 4.0, 8.0]:
        col_tb = (10.0 * retention_d) / ratio
        store_usd = col_tb * store_usd_tb_mo
        raw_az_usd = 10.0 * 30.0 * 1000.0 * az_usd_gb
        net_usd = raw_az_usd / ratio
        total = store_usd + net_usd
        ratios_10tb.append(
            {
                "ratio": ratio,
                "stored_tb": col_tb,
                "store_usd_mo": store_usd,
                "net_usd_mo": net_usd,
                "total_usd_mo": total,
                "saving_vs_1to1_pct": (1.0 - total / 9900.0) * 100.0,
            }
        )

    volume_grid = []
    for tb_day in [4.0, 8.0, 10.0, 16.0, 20.0]:
        base = (tb_day * retention_d * store_usd_tb_mo) + (tb_day * 30.0 * 1000.0 * az_usd_gb)
        volume_grid.append(
            {
                "tb_day": tb_day,
                "raw_1to1_usd": base,
                "row_4to1_usd": base / 4.0,
                "col_8to1_usd": base / 8.0,
            }
        )

    return {
        "retention_days": retention_d,
        "at_10tb_day": ratios_10tb,
        "saving_10tb_8to1_usd_mo": 9900.0 - ratios_10tb[2]["total_usd_mo"],
        "volume_grid": volume_grid,
    }


def compute_all() -> Dict[str, object]:
    return {
        "chapter": "OBS-10",
        "model1_stdout_pipe_and_ring": model1_stdout_pipe_and_ring(),
        "model2_parsing_cpu": model2_parsing_cpu(),
        "model3_log_cost": model3_log_cost(),
    }


def print_report(data: Dict[str, object]) -> None:
    m1 = data["model1_stdout_pipe_and_ring"]
    print("=== MODEL 1: Container 64 KiB stdout Pipe & Async RingBuffer ===")
    print(
        f"  {m1['err_burst_mib_s']:.0f} MiB/s burst fills {m1['pipe_kib']:.0f} KiB pipe in {m1['pipe_fill_ms']:.3f} ms | "
        f"global mutex ceiling={m1['mutex_q_max_rps']:.0f} req/s"
    )
    print(
        f"  async RingBuffer: {m1['ring_slots']} slots ({m1['ring_mib']:.0f} MiB), 80% drop watermark={m1['high_water_slots']} slots"
    )

    m2 = data["model2_parsing_cpu"]
    print(f"\n=== MODEL 2: Five Parsing Paths CPU @ {m2['lines_per_s']:,} lines/s ({m2['ingest_mb_s']:.1f} MB/s) ===")
    for r in m2["rows"]:
        print(
            f"  {r['path']:16s} | CPU={r['cpu_pct_1core']:5.1f}% | "
            f"redline(>40%)={str(r['exceeds_40pct_redline']):5s} | vs PCRE=-{r['reduction_vs_pcre_pct']:4.1f}%"
        )

    m3 = data["model3_log_cost"]
    print("\n=== MODEL 3: Structured Log Cost (30 d, $23/TB-mo, $0.01/GB cross-AZ) ===")
    for r in m3["at_10tb_day"]:
        print(
            f"  10 TB/d @ {r['ratio']:.0f}:1 | {r['stored_tb']:6.2f} TB | store=${r['store_usd_mo']:8,.2f} + "
            f"AZ=${r['net_usd_mo']:8,.2f} = ${r['total_usd_mo']:8,.2f}/mo (-{r['saving_vs_1to1_pct']:4.1f}%)"
        )
    print(f"  monthly saving (1:1 -> 8:1 @ 10 TB/d) = ${m3['saving_10tb_8to1_usd_mo']:,.2f}/mo")


def selftest() -> None:
    data = compute_all()

    m1 = data["model1_stdout_pipe_and_ring"]
    assert abs(m1["err_burst_mib_s"] - 64.0) < 1e-9
    assert abs(m1["pipe_fill_ms"] - 0.9765625) < 1e-6
    assert abs(m1["mutex_q_max_rps"] - 125.0) < 1e-9
    assert m1["ring_mib"] == 16.0
    assert m1["high_water_slots"] == 6553

    m2 = data["model2_parsing_cpu"]
    assert abs(m2["ingest_mb_s"] - 25.6) < 1e-9
    assert m2["rows"][0]["exceeds_40pct_redline"] is True
    assert m2["rows"][3]["reduction_vs_pcre_pct"] > 85.0

    m3 = data["model3_log_cost"]
    r1, r4, r8 = m3["at_10tb_day"]
    assert abs(r1["total_usd_mo"] - 9900.0) < 1e-6
    assert abs(r4["total_usd_mo"] - 2475.0) < 1e-6
    assert abs(r8["total_usd_mo"] - 1237.50) < 1e-6
    assert abs(r8["saving_vs_1to1_pct"] - 87.5) < 1e-6
    assert abs(m3["saving_10tb_8to1_usd_mo"] - 8662.50) < 1e-6
    assert [v["col_8to1_usd"] for v in m3["volume_grid"]] == [495.0, 990.0, 1237.5, 1980.0, 2475.0]

    print("calc/10.py selftest: ALL PASS")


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

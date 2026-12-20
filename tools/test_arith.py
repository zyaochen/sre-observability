"""Unit tests for tools/arith.py: python3 -m unittest discover -s tools"""

import io
import math
import unittest
from contextlib import redirect_stdout

import arith


class ArithTest(unittest.TestCase):
    def test_group1_histograms_and_signal_fidelity(self):
        gamma, bkts, dense_b = arith.ddsketch_buckets(0.01, 0.001, 60.0)
        self.assertAlmostEqual(gamma, 1.01 / 0.99, places=7)
        self.assertEqual(bkts, 552)
        self.assertEqual(dense_b, 4416)

        est, abs_e, rel_e = arith.linear_hist_error(1.0, 2.5, 0.8)
        self.assertAlmostEqual(est, 2.2)
        self.assertAlmostEqual(abs_e, 1.2)
        self.assertAlmostEqual(rel_e, 1.2)

        est0, abs0, rel0 = arith.linear_hist_error(0.0, 0.5, 0.5)
        self.assertAlmostEqual(est0, 0.25)
        self.assertAlmostEqual(abs0, 0.25)
        self.assertTrue(math.isinf(rel0))

        det, miss, nyq, rst = arith.nyquist_scrape_stats(15.0, 0.5, 60.0)
        self.assertAlmostEqual(det, 1.0 / 30.0, places=6)
        self.assertAlmostEqual(miss, 29.0 / 30.0, places=6)
        self.assertAlmostEqual(nyq, 4.0)
        self.assertAlmostEqual(rst, 1.0 - math.exp(-0.25) * 1.25, places=6)

    def test_group2_collector_and_ebpf_queues(self):
        bm, tm, lim = arith.collector_memory_mib(100000, 1500, 2.0, 10.0, 1.25)
        self.assertAlmostEqual(bm, 300_000_000 / 1048576, places=4)
        self.assertAlmostEqual(tm, 1_500_000_000 / 1048576, places=4)
        self.assertAlmostEqual(lim, (bm + tm) * 1.25, places=4)

        ev, raw_m, pow2_m = arith.ebpf_ringbuf_size(500000, 200000, 200.0, 256)
        self.assertAlmostEqual(ev, 60000.0)
        self.assertAlmostEqual(raw_m, 60000 * 264 / 1048576)
        self.assertAlmostEqual(pow2_m, 16.0)

        wm, bh, dh = arith.wal_disk_outage(50.0, 20.0, 4.0, 2.5)
        self.assertAlmostEqual(wm, 5.0)
        self.assertAlmostEqual(bh, 10240.0 / 3600.0, places=5)
        self.assertAlmostEqual(dh, bh / 1.5, places=5)

    def test_group3_tsdb_internals_and_cardinality(self):
        series, mib, gib = arith.cardinality_ram(3072, [50, 20, 12, 80])
        self.assertEqual(series, 960_000)
        self.assertAlmostEqual(mib, 2812.5)
        self.assertAlmostEqual(gib, 2812.5 / 1024.0, places=5)

        mult, hs, h_gib = arith.tsdb_churn_head(500000, 1.5, 2.0, 3072.0)
        self.assertAlmostEqual(mult, 4.0)
        self.assertAlmostEqual(hs, 2_000_000.0)
        self.assertAlmostEqual(h_gib, (2_000_000 * 3072.0) / (1024.0**3), places=5)

        bps, ratio, gb = arith.gorilla_storage(10_000_000, 15.0, 59.0, 96.0, 22.0)
        self.assertAlmostEqual(bps, 10.93 / 8.0, places=5)
        self.assertAlmostEqual(ratio, 16.0 / bps, places=5)
        self.assertAlmostEqual(gb, 57.6 * bps, places=4)

        hit, sq = arith.fanout_tail_prob(64, 1.0, 0.99)
        self.assertAlmostEqual(hit, 1.0 - (0.99**64), places=6)
        self.assertAlmostEqual(sq, 0.99 ** (1.0 / 64.0), places=7)

    def test_group4_promql_and_burn_rate(self):
        fire, bud, rst = arith.burn_rate_alert(99.9, 30.0, 14.4, 60.0, 5.0, 100.0)
        self.assertAlmostEqual(fire, 8.64)
        self.assertAlmostEqual(bud, 2.0)
        self.assertAlmostEqual(rst, 4.28)

        rs, ags, sp = arith.recording_rule_speedup(200000, 400, 24.0, 15.0, 60.0)
        self.assertAlmostEqual(rs, 1_152_000_000.0)
        self.assertAlmostEqual(ags, 576_000.0)
        self.assertAlmostEqual(sp, 2000.0)

    def test_group5_logs_bloom_and_tail_sampling(self):
        ctb, cusd, rnet, tot = arith.log_engine_cost(10.0, 30.0, 8.0, 23.0, 0.01)
        self.assertAlmostEqual(ctb, 37.5)
        self.assertAlmostEqual(cusd, 862.5)
        self.assertAlmostEqual(rnet, 3000.0)
        self.assertAlmostEqual(tot, 1237.5)

        k, fp, sk = arith.bloom_granule_skip(10.0)
        self.assertEqual(k, 7)
        self.assertAlmostEqual(fp, (1.0 - math.exp(-0.7)) ** 7, places=6)
        self.assertAlmostEqual(sk, 1.0 - fp, places=6)

        gib, keep, gb = arith.tail_sampling_budget(
            200000, 15.0, 1024.0, 1.5, 1.0, 250.0
        )
        self.assertAlmostEqual(gib, (3_000_000 * 1024.0) / (1024.0**3), places=5)
        self.assertAlmostEqual(keep, 2.485)
        self.assertAlmostEqual(gb, 107.352, places=3)

    def test_group6_probes_profiling_and_statistical_triage(self):
        fa, md = arith.probe_quorum_rates(3, 5, 0.02, 0.85)
        self.assertAlmostEqual(fa, 0.0000776192, places=8)
        self.assertAlmostEqual(md, 0.026611875, places=7)

        pct, fc, mb = arith.profiling_overhead(99.0, 1000, 1800.0, 32.0)
        self.assertAlmostEqual(pct, 0.01782, places=6)
        self.assertAlmostEqual(fc, 0.1782, places=6)
        self.assertAlmostEqual(mb, 3.168, places=6)

        d, t_val, df = arith.canary_shift_stats(20.0, 5.0, 2000, 24.5, 6.0, 500)
        self.assertAlmostEqual(
            d, 4.5 / math.sqrt((1999 * 25 + 499 * 36) / 2498), places=5
        )
        self.assertAlmostEqual(t_val, 4.5 / math.sqrt(25 / 2000 + 36 / 500), places=5)
        self.assertGreater(df, 650.0)

    def test_group7_ai_telemetry_and_finops(self):
        e2e, tps, saved = arith.llm_stream_telemetry(
            350.0, 18.0, 201, 16384, 320.0, 75.0
        )
        self.assertAlmostEqual(e2e, 3950.0)
        self.assertAlmostEqual(tps, 201.0 / 3.95, places=4)
        self.assertAlmostEqual(saved, 3840.0)

        sh, zw, sav, nsh = arith.observability_roi(1_200_000, 180_000, 60.0, 80.0, 25.0)
        self.assertAlmostEqual(sh, 15.0)
        self.assertAlmostEqual(zw, 108_000.0)
        self.assertAlmostEqual(sav, 109_800.0)
        self.assertAlmostEqual(nsh, 5.85)

        fail, silent, surv = arith.schema_drift_failure(8, 0.05, 0.70)
        self.assertAlmostEqual(surv, 0.95**8, places=6)
        self.assertAlmostEqual(fail, 1.0 - 0.95**8, places=6)
        self.assertAlmostEqual(silent, fail * 0.70, places=6)

        r_snr, d_snr, gain_db, red_x = arith.agent_context_snr(
            115200, 1440, 1890, 6, 600
        )
        self.assertAlmostEqual(r_snr, 1.25, places=4)
        self.assertAlmostEqual(d_snr, 1440 / 1890 * 100.0, places=4)
        self.assertAlmostEqual(gain_db, 24.027, places=2)
        self.assertAlmostEqual(red_x, 700200 / 20340, places=4)

        prec, rec, f1, p_min = arith.alert_breakeven_precision(56, 10, 4, 800, 4000)
        self.assertAlmostEqual(prec, 56 / 66, places=6)
        self.assertAlmostEqual(rec, 56 / 60, places=6)
        self.assertAlmostEqual(f1, 112 / 126, places=6)
        self.assertAlmostEqual(p_min, 4000 / 4800, places=6)

        pt, lo, hi, min_n = arith.eval_wilson_ci(17, 20, 0.05)
        self.assertAlmostEqual(pt, 0.85, places=6)
        self.assertAlmostEqual(lo, 0.63957, places=4)
        self.assertAlmostEqual(hi, 0.94761, places=4)
        self.assertEqual(min_n, 196)

    def test_all_24_cli_subcommands_and_exit_codes(self):
        cli_cases = [
            ["ddsketch", "0.01", "0.001", "60"],
            ["linear_hist", "1.0", "2.5", "0.8"],
            ["nyquist_scrape", "15", "0.5", "60"],
            ["collector_mem", "100000", "1500", "2", "10", "1.25"],
            ["ringbuf", "500000", "200000", "200", "256"],
            ["wal_disk", "50", "20", "4", "2.5"],
            ["cardinality", "3072", "50", "20", "12", "80"],
            ["churn", "500000", "1.5", "2.0", "3072"],
            ["gorilla", "10000000", "15", "59", "96", "22"],
            ["fanout", "64", "1.0", "0.99"],
            ["burn_alert", "99.9", "30", "14.4", "60", "5", "100"],
            ["recording_speedup", "200000", "400", "24", "15", "60"],
            ["log_cost", "10", "30", "8", "23", "0.01"],
            ["bloom_skip", "10"],
            ["tail_sample", "200000", "15", "1024", "1.5", "1.0", "250"],
            ["probe_quorum", "3", "5", "0.02", "0.85"],
            ["profile_cpu", "99", "1000", "1800", "32"],
            ["cohen_d", "20.0", "5.0", "2000", "24.5", "6.0", "500"],
            ["llm_stream", "350", "18", "201", "16384", "320", "75"],
            ["obs_roi", "1200000", "180000", "60", "80", "25"],
            ["schema_drift", "8", "0.05", "0.70"],
            ["context_snr", "115200", "1440", "1890", "6", "600"],
            ["alert_breakeven", "56", "10", "4", "800", "4000"],
            ["eval_ci", "17", "20", "0.05"],
        ]
        self.assertEqual(len(cli_cases), 24)
        buf = io.StringIO()
        with redirect_stdout(buf):
            for argv in cli_cases:
                self.assertEqual(arith.main(argv), 0, f"failed for {argv[0]}")
            self.assertEqual(arith.main(["--help"]), 0)
            self.assertEqual(arith.main([]), 2)
            self.assertEqual(arith.main(["unknown_cmd"]), 2)
            self.assertEqual(arith.main(["ddsketch", "1.5", "1", "10"]), 2)
            self.assertEqual(
                arith.main(["burn_alert", "99.9", "30", "14.4", "60", "5", "5"]), 2
            )
            self.assertEqual(arith.main(["probe_quorum", "6", "5", "0.02", "0.85"]), 2)
            self.assertEqual(arith.main(["schema_drift", "0", "0.05"]), 2)
            self.assertEqual(arith.main(["context_snr", "1000", "2000", "500"]), 2)
            self.assertEqual(
                arith.main(["alert_breakeven", "0", "0", "5", "100", "200"]), 2
            )
            self.assertEqual(arith.main(["eval_ci", "21", "20", "0.05"]), 2)


if __name__ == "__main__":
    unittest.main()

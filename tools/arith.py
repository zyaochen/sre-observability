#!/usr/bin/env python3
"""Recompute the observability engineering arithmetic used in the book (OBS-22 lists every formula).

  # Group 1 — Histograms & Signal Fidelity
  python3 tools/arith.py ddsketch 0.01 0.001 60                 # alpha=1%, [1ms, 60s] -> gamma, buckets, bytes
  python3 tools/arith.py linear_hist 1.0 2.5 0.8                # le (1.0, 2.5], rank 80% -> est & error bound
  python3 tools/arith.py nyquist_scrape 15 0.5 60               # 15s scrape, 500ms burst, 60s mean reset

  # Group 2 — Collector Queues & eBPF RingBuf
  python3 tools/arith.py collector_mem 100000 1500 2 10 1.25    # 100k spans/s, 1.5KB, 2s batch + 10s tail
  python3 tools/arith.py ringbuf 500000 200000 200 256          # 500k->200k/s burst 200ms * 256B -> pow2 MiB
  python3 tools/arith.py wal_disk 50 20 1 2.5                   # 50 GiB disk, 20 MiB/s, uncompressed queue, 2.5x replay

  # Group 3 — TSDB Internals & High Cardinality
  python3 tools/arith.py cardinality 3072 50 20 12 80           # 3072 B/series * (50*20*12*80) -> series & GiB
  python3 tools/arith.py churn 500000 1.5 2.0 3072              # 500k active, 150%/h churn, 2h head -> RAM GiB
  python3 tools/arith.py gorilla 10000000 15 59 96 22           # 10M series, 15s scrape -> B/sample & GB/day
  python3 tools/arith.py fanout 64 1.0 0.99                     # 64 shards, 1% shard tail -> root tail hit %

  # Group 4 — PromQL & Multi-window Burn Rate
  python3 tools/arith.py burn_alert 99.9 30 14.4 60 5 100       # 99.9% 30d SLO, 14.4x 1h/5m at 100x burn
  python3 tools/arith.py recording_speedup 200000 400 24 15 60  # 200k->400 series over 24h -> scan speedup

  # Group 5 — Logs, Columnar Compression & Tracing
  python3 tools/arith.py log_cost 10 30 8 23 0.01               # 10 TB/d, 30d, 8:1 ZSTD, $23/TB-mo, $0.01/GB AZ
  python3 tools/arith.py bloom_skip 10                          # 10 bits/elem -> optimal k, FP% & skip rate
  python3 tools/arith.py tail_sample 200000 15 1024 1.5 1.0 250 # 200k/s * 15s * 1KiB; 1.5% bad + 1% healthy

  # Group 6 — Blackbox Probes, Profiling & Statistical Triage
  python3 tools/arith.py probe_quorum 3 5 0.02 0.85             # 3-of-5 POPs, 2% flap, 85% hit -> FP & miss %
  python3 tools/arith.py profile_cpu 99 1000 1800 32            # 99 Hz * 1000 cores * 1.8us -> CPU% & MB/s
  python3 tools/arith.py cohen_d 20.0 5.0 2000 24.5 6.0 500     # baseline vs canary -> Cohen's d & Welch t

  # Group 7 — AI Telemetry & FinOps
  python3 tools/arith.py llm_stream 350 18 201 16384 320 75     # TTFT 350ms, TPOT 18ms, 201 out, 75% KV hit
  python3 tools/arith.py obs_roi 1200000 180000 60 80 25        # $1.2M infra, $180k obs, 60% zombie -> savings
  python3 tools/arith.py schema_drift 8 0.05 0.70               # k=8 fields, 5% drift/field, 70% silent 200 -> fail%
  python3 tools/arith.py context_snr 115200 1440 1890 6 600     # raw vs digest tokens, 6 steps -> SNR dB & token ratio
  python3 tools/arith.py alert_breakeven 56 10 4 800 4000       # TP/FP/FN + benefit/cost -> P/R/F1 & P_min
  python3 tools/arith.py eval_ci 17 20 0.05                     # 17/20 successes -> Wilson 95% CI & min n for +/-5pp

Standard library only.
"""

import math
import sys

# --- Group 1: Histograms & Signal Fidelity ---


def ddsketch_buckets(rel_error, min_val, max_val):
    """Return (gamma, bucket_count, dense_store_bytes) for DDSketch with relative error `rel_error`."""
    alpha = float(rel_error)
    if not (0.0 < alpha < 1.0) or min_val <= 0 or max_val <= min_val:
        raise ValueError("0 < rel_error < 1 and 0 < min_val < max_val required")
    gamma = (1.0 + alpha) / (1.0 - alpha)
    buckets = math.ceil(math.log(max_val / min_val) / math.log(gamma)) + 1
    return gamma, buckets, buckets * 8


def linear_hist_error(bucket_low, bucket_high, rank_frac=0.5):
    """Return (linear_est, max_abs_err, max_rel_err_vs_low) for classic `le` linear interpolation."""
    low, high, frac = float(bucket_low), float(bucket_high), float(rank_frac)
    if low < 0.0 or high <= low or not (0.0 <= frac <= 1.0):
        raise ValueError(
            "0 <= bucket_low < bucket_high and rank_frac in [0, 1] required"
        )
    width = high - low
    est = low + frac * width
    max_abs = max(frac * width, (1.0 - frac) * width)
    max_rel = (est - low) / low if low > 0.0 else math.inf
    return est, max_abs, max_rel


def nyquist_scrape_stats(scrape_s, burst_s, mean_reset_s=60.0):
    """Return (detect_prob, miss_prob, nyquist_hz, multi_reset_prob) for periodic scraping."""
    if scrape_s <= 0 or burst_s <= 0 or mean_reset_s <= 0:
        raise ValueError("scrape_s, burst_s, and mean_reset_s must be positive")
    detect_prob = min(1.0, burst_s / scrape_s)
    miss_prob = 1.0 - detect_prob
    nyquist_hz = 2.0 / burst_s
    mu = scrape_s / mean_reset_s
    multi_reset_prob = 1.0 - math.exp(-mu) * (1.0 + mu)
    return detect_prob, miss_prob, nyquist_hz, multi_reset_prob


# --- Group 2: Collector Queues & eBPF RingBuf ---


def collector_memory_mib(
    spans_per_s,
    in_mem_bytes_per_span,
    batch_timeout_s,
    tail_wait_s=0.0,
    gc_headroom=1.25,
):
    """Return (batch_mib, tail_mib, recommended_limit_mib) for an OTel Collector pipeline."""
    if (
        spans_per_s < 0
        or in_mem_bytes_per_span <= 0
        or batch_timeout_s < 0
        or tail_wait_s < 0
        or gc_headroom < 1.0
    ):
        raise ValueError(
            "non-negative rates/windows, positive span bytes, gc_headroom >= 1 required"
        )
    mib = 1024.0**2
    batch_mib = (spans_per_s * batch_timeout_s * in_mem_bytes_per_span) / mib
    tail_mib = (spans_per_s * tail_wait_s * in_mem_bytes_per_span) / mib
    limit_mib = (batch_mib + tail_mib) * gc_headroom
    return batch_mib, tail_mib, limit_mib


def ebpf_ringbuf_size(
    burst_events_s,
    drain_events_s,
    burst_ms,
    event_bytes,
    min_page_bytes=4096,
    record_header_bytes=8,
):
    """Return (backlog_events, backlog_mib, pow2_ring_mib) for BPF_MAP_TYPE_RINGBUF.

    Each record costs its payload plus the kernel's 8-byte header, rounded up to 8 bytes.
    """
    if (
        burst_events_s <= 0
        or drain_events_s < 0
        or burst_ms <= 0
        or event_bytes <= 0
        or min_page_bytes <= 0
        or record_header_bytes < 0
    ):
        raise ValueError("invalid ringbuf parameters")
    net_rate = max(0.0, burst_events_s - drain_events_s)
    backlog_events = net_rate * (burst_ms / 1000.0)
    record_bytes = math.ceil((event_bytes + record_header_bytes) / 8) * 8
    raw_bytes = backlog_events * record_bytes
    target = max(int(min_page_bytes), math.ceil(raw_bytes))
    pow2_bytes = 1 << (target - 1).bit_length()
    mib = 1024.0**2
    return backlog_events, raw_bytes / mib, pow2_bytes / mib


def wal_disk_outage(disk_gib, raw_mib_s, compression_ratio=1.0, replay_multiplier=2.0):
    """Return (disk_write_mib_s, buffer_hours, recovery_drain_hours) for persistent Collector queue."""
    if (
        disk_gib <= 0
        or raw_mib_s <= 0
        or compression_ratio < 1.0
        or replay_multiplier <= 1.0
    ):
        raise ValueError(
            "disk_gib > 0, raw_mib_s > 0, compression_ratio >= 1, replay_multiplier > 1 required"
        )
    disk_write_mib_s = raw_mib_s / compression_ratio
    buffer_s = (disk_gib * 1024.0) / disk_write_mib_s
    buffer_hours = buffer_s / 3600.0
    drain_hours = buffer_hours / (replay_multiplier - 1.0)
    return disk_write_mib_s, buffer_hours, drain_hours


# --- Group 3: TSDB Internals & High Cardinality ---


def cardinality_ram(bytes_per_series, dim_sizes):
    """Return (active_series, ram_mib, ram_gib) for Cartesian label product."""
    if bytes_per_series <= 0 or not dim_sizes:
        raise ValueError("bytes_per_series > 0 and at least one dimension required")
    series = 1
    for d in dim_sizes:
        di = int(d)
        if di < 1 or di != d:
            raise ValueError(
                "every label dimension cardinality must be an integer >= 1"
            )
        series *= di
    total_bytes = series * float(bytes_per_series)
    return series, total_bytes / (1024.0**2), total_bytes / (1024.0**3)


def tsdb_churn_head(
    active_series, turnover_per_h, head_hours=2.0, bytes_per_series=3072.0
):
    """Return (churn_multiplier, head_resident_series, head_ram_gib) over TSDB Head window."""
    if (
        active_series <= 0
        or turnover_per_h < 0
        or head_hours <= 0
        or bytes_per_series <= 0
    ):
        raise ValueError("invalid TSDB churn parameters")
    mult = 1.0 + turnover_per_h * head_hours
    head_series = active_series * mult
    head_gib = (head_series * bytes_per_series) / (1024.0**3)
    return mult, head_series, head_gib


def gorilla_storage(
    active_series, scrape_s, same_val_pct=59.0, ts_zero_pct=96.0, changed_val_bits=22.0
):
    """Return (bytes_per_sample, compression_ratio_vs_16B, daily_gb) for Gorilla XOR chunks."""
    p_same = same_val_pct / 100.0
    p_ts = ts_zero_pct / 100.0
    if (
        active_series <= 0
        or scrape_s <= 0
        or not (0.0 <= p_same <= 1.0)
        or not (0.0 <= p_ts <= 1.0)
        or changed_val_bits < 1.0
    ):
        raise ValueError("invalid Gorilla compression parameters")
    ts_bits = p_ts * 1.0 + (1.0 - p_ts) * 9.0
    val_bits = p_same * 1.0 + (1.0 - p_same) * changed_val_bits
    bytes_per_sample = (ts_bits + val_bits) / 8.0
    comp_ratio = 16.0 / bytes_per_sample
    samples_day = active_series * (86400.0 / scrape_s)
    daily_gb = (samples_day * bytes_per_sample) / 1e9
    return bytes_per_sample, comp_ratio, daily_gb


def fanout_tail_prob(shards, shard_slow_pct=1.0, target_root_quantile=0.99):
    """Return (root_slow_hit_prob, required_shard_quantile) across `shards` scatter-gather nodes."""
    k = int(shards)
    p_slow = shard_slow_pct / 100.0
    if (
        k < 1
        or k != shards
        or not (0.0 < p_slow < 1.0)
        or not (0.0 < target_root_quantile < 1.0)
    ):
        raise ValueError(
            "shards >= 1, shard_slow_pct in (0, 100), target_root_quantile in (0, 1)"
        )
    root_slow_prob = 1.0 - ((1.0 - p_slow) ** k)
    req_shard_q = target_root_quantile ** (1.0 / k)
    return root_slow_prob, req_shard_q


# --- Group 4: PromQL & Multi-window Burn Rate ---


def burn_rate_alert(
    slo_pct, period_days, burn_thresh, long_min, short_min, actual_burn
):
    """Return (fire_min, budget_consumed_pct, reset_min) for multi-window burn-rate alerting."""
    if (
        not (0.0 < slo_pct < 100.0)
        or period_days <= 0
        or burn_thresh <= 0
        or short_min <= 0
        or long_min < short_min
        or actual_burn < burn_thresh
    ):
        raise ValueError(
            "slo_pct in (0,100), 0 < short_min <= long_min, and actual_burn >= burn_thresh required"
        )
    fire_min = long_min * (burn_thresh / actual_burn)
    period_min = period_days * 1440.0
    budget_consumed_pct = ((actual_burn * fire_min) / period_min) * 100.0
    reset_min = short_min * (1.0 - burn_thresh / actual_burn)
    return fire_min, budget_consumed_pct, reset_min


def recording_rule_speedup(
    raw_series, agg_series, range_hours, scrape_s=15.0, rule_eval_s=60.0
):
    """Return (raw_samples, agg_samples, speedup_ratio) for hierarchical PromQL recording rules."""
    if (
        raw_series < agg_series
        or agg_series < 1
        or range_hours <= 0
        or scrape_s <= 0
        or rule_eval_s <= 0
    ):
        raise ValueError(
            "raw_series >= agg_series >= 1 and positive windows/intervals required"
        )
    window_s = range_hours * 3600.0
    raw_samples = raw_series * (window_s / scrape_s)
    agg_samples = agg_series * (window_s / rule_eval_s)
    return raw_samples, agg_samples, raw_samples / agg_samples


# --- Group 5: Logs, Columnar Compression & Tracing ---


def log_engine_cost(
    raw_tb_day, retention_days, columnar_ratio, storage_usd_tb_mo, cross_az_usd_gb=0.01
):
    """Return (col_stored_tb, col_storage_usd, uncomp_cross_az_usd, col_total_usd) per 30-day month."""
    if (
        raw_tb_day <= 0
        or retention_days <= 0
        or columnar_ratio < 1.0
        or storage_usd_tb_mo < 0
        or cross_az_usd_gb < 0
    ):
        raise ValueError("invalid log cost parameters")
    raw_stored_tb = raw_tb_day * retention_days
    col_stored_tb = raw_stored_tb / columnar_ratio
    col_storage_usd = col_stored_tb * storage_usd_tb_mo
    raw_net_usd = raw_tb_day * 30.0 * 1000.0 * cross_az_usd_gb
    col_net_usd = raw_net_usd / columnar_ratio
    return col_stored_tb, col_storage_usd, raw_net_usd, col_storage_usd + col_net_usd


def bloom_granule_skip(bits_per_elem, hash_funcs=0):
    """Return (k_hashes, false_positive_prob, granule_skip_prob) for a Bloom filter index."""
    b = float(bits_per_elem)
    if b <= 0 or hash_funcs < 0:
        raise ValueError("bits_per_elem > 0 and hash_funcs >= 0 required")
    k = int(hash_funcs) if hash_funcs >= 1 else max(1, round(b * math.log(2.0)))
    fp = (1.0 - math.exp(-k / b)) ** k
    return k, fp, 1.0 - fp


def tail_sampling_budget(
    spans_per_s,
    wait_s,
    mem_bytes_per_span,
    bad_pct,
    base_pct,
    disk_bytes_per_span=250.0,
):
    """Return (router_ram_gib, eff_keep_pct, retained_gb_day) for stateful tail-sampling routers."""
    p_bad = bad_pct / 100.0
    p_base = base_pct / 100.0
    if (
        spans_per_s <= 0
        or wait_s <= 0
        or mem_bytes_per_span <= 0
        or disk_bytes_per_span <= 0
        or not (0.0 <= p_bad <= 1.0)
        or not (0.0 <= p_base <= 1.0)
    ):
        raise ValueError("invalid tail sampling parameters")
    router_gib = (spans_per_s * wait_s * mem_bytes_per_span) / (1024.0**3)
    f_keep = p_bad + (1.0 - p_bad) * p_base
    retained_gb_day = (spans_per_s * 86400.0 * f_keep * disk_bytes_per_span) / 1e9
    return router_gib, f_keep * 100.0, retained_gb_day


# --- Group 6: Blackbox Probes, Profiling & Statistical Triage ---


def probe_quorum_rates(quorum_k, total_n, single_fp_prob, single_det_prob):
    """Return (false_alarm_prob, missed_detect_prob) for a k-of-n multi-POP synthetic probe."""
    k, n = int(quorum_k), int(total_n)
    if (
        k != quorum_k
        or n != total_n
        or not (1 <= k <= n)
        or not (0.0 <= single_fp_prob < 1.0)
        or not (0.0 < single_det_prob <= 1.0)
    ):
        raise ValueError(
            "1 <= k <= n, single_fp_prob in [0, 1), single_det_prob in (0, 1] required"
        )
    false_alarm = sum(
        math.comb(n, i) * (single_fp_prob**i) * ((1.0 - single_fp_prob) ** (n - i))
        for i in range(k, n + 1)
    )
    missed_detect = sum(
        math.comb(n, i) * (single_det_prob**i) * ((1.0 - single_det_prob) ** (n - i))
        for i in range(k)
    )
    return false_alarm, missed_detect


def profiling_overhead(freq_hz, cores, walk_ns, bytes_per_sample=32.0):
    """Return (cpu_overhead_pct, fleet_cores_used, upload_mb_s) for fleet continuous profiling."""
    if freq_hz <= 0 or cores < 1 or walk_ns <= 0 or bytes_per_sample < 0:
        raise ValueError(
            "freq_hz > 0, cores >= 1, walk_ns > 0, bytes_per_sample >= 0 required"
        )
    per_core_frac = (freq_hz * walk_ns) / 1e9
    cpu_pct = per_core_frac * 100.0
    fleet_cores = cores * per_core_frac
    upload_mb_s = (cores * freq_hz * bytes_per_sample) / 1e6
    return cpu_pct, fleet_cores, upload_mb_s


def canary_shift_stats(mean1, sd1, n1, mean2, sd2, n2):
    """Return (cohen_d, welch_t, welch_df) comparing baseline vs canary windows."""
    c1, c2 = int(n1), int(n2)
    if c1 < 2 or c2 < 2 or sd1 <= 0 or sd2 <= 0:
        raise ValueError("sample sizes >= 2 and positive standard deviations required")
    pooled_var = ((c1 - 1) * (sd1**2) + (c2 - 1) * (sd2**2)) / (c1 + c2 - 2)
    d = (mean2 - mean1) / math.sqrt(pooled_var)
    se1, se2 = (sd1**2) / c1, (sd2**2) / c2
    welch_t = (mean2 - mean1) / math.sqrt(se1 + se2)
    welch_df = ((se1 + se2) ** 2) / ((se1**2) / (c1 - 1) + (se2**2) / (c2 - 1))
    return d, welch_t, welch_df


# --- Group 7: AI Telemetry & FinOps ---


def llm_stream_telemetry(
    ttft_ms,
    tpot_ms,
    out_tokens,
    prompt_tokens=0,
    kv_kib_per_token=0.0,
    cache_hit_pct=0.0,
):
    """Return (e2e_ms, eff_tok_s, saved_kv_mib) for streaming LLM inference & KV prefix cache."""
    n_out = int(out_tokens)
    if (
        ttft_ms < 0
        or tpot_ms < 0
        or n_out < 1
        or n_out != out_tokens
        or prompt_tokens < 0
        or kv_kib_per_token < 0
        or not (0.0 <= cache_hit_pct <= 100.0)
    ):
        raise ValueError("invalid LLM stream telemetry parameters")
    e2e_ms = ttft_ms + (n_out - 1) * tpot_ms
    if e2e_ms <= 0:
        raise ValueError("total end-to-end latency must be positive")
    eff_tok_s = n_out / (e2e_ms / 1000.0)
    prompt_kv_mib = (prompt_tokens * kv_kib_per_token) / 1024.0
    saved_kv_mib = prompt_kv_mib * (cache_hit_pct / 100.0)
    return e2e_ms, eff_tok_s, saved_kv_mib


def observability_roi(
    infra_usd_mo,
    obs_usd_mo,
    zero_query_pct,
    drop_coverage_pct=80.0,
    downsample_save_pct=25.0,
):
    """Return (obs_share_pct, zombie_waste_usd, total_saved_usd, new_obs_share_pct) for FinOps."""
    if (
        infra_usd_mo <= 0
        or obs_usd_mo < 0
        or not (0.0 <= zero_query_pct <= 100.0)
        or not (0.0 <= drop_coverage_pct <= 100.0)
        or not (0.0 <= downsample_save_pct <= 100.0)
    ):
        raise ValueError("invalid observability FinOps parameters")
    obs_share_pct = (obs_usd_mo / infra_usd_mo) * 100.0
    zombie_waste_usd = obs_usd_mo * (zero_query_pct / 100.0)
    drop_saved_usd = zombie_waste_usd * (drop_coverage_pct / 100.0)
    post_drop_usd = obs_usd_mo - drop_saved_usd
    downsample_saved_usd = post_drop_usd * (downsample_save_pct / 100.0)
    total_saved_usd = drop_saved_usd + downsample_saved_usd
    new_share_pct = ((obs_usd_mo - total_saved_usd) / infra_usd_mo) * 100.0
    return obs_share_pct, zombie_waste_usd, total_saved_usd, new_share_pct


def schema_drift_failure(required_fields, drift_prob, silent_frac=0.70):
    """Return (query_fail_prob, silent_false_green_prob, survival_prob) for k required SemConv fields."""
    k = int(required_fields)
    p = float(drift_prob)
    beta = float(silent_frac)
    if (
        k < 1
        or k != required_fields
        or not (0.0 <= p <= 1.0)
        or not (0.0 <= beta <= 1.0)
    ):
        raise ValueError(
            "required_fields >= 1 integer, drift_prob and silent_frac in [0, 1] required"
        )
    survival = (1.0 - p) ** k
    fail_prob = 1.0 - survival
    return fail_prob, fail_prob * beta, survival


def agent_context_snr(
    raw_tokens, signal_tokens, digest_tokens, steps=6, step_tokens=600
):
    """Return (raw_snr_pct, digest_snr_pct, snr_gain_db, token_reduction_x) for Agent context windows."""
    s = int(steps)
    if (
        raw_tokens <= signal_tokens
        or digest_tokens <= signal_tokens
        or signal_tokens <= 0
        or s < 1
        or s != steps
        or step_tokens < 0
    ):
        raise ValueError(
            "0 < signal_tokens < min(raw_tokens, digest_tokens), steps >= 1, step_tokens >= 0 required"
        )
    raw_snr = signal_tokens / raw_tokens
    dig_snr = signal_tokens / digest_tokens
    raw_db = 10.0 * math.log10(signal_tokens / (raw_tokens - signal_tokens))
    dig_db = 10.0 * math.log10(signal_tokens / (digest_tokens - signal_tokens))
    history = (s * (s - 1) / 2.0) * step_tokens
    raw_in = s * raw_tokens + history
    dig_in = s * digest_tokens + history
    return raw_snr * 100.0, dig_snr * 100.0, dig_db - raw_db, raw_in / dig_in


def alert_breakeven_precision(tp, fp, fn, tp_benefit_usd, fp_action_cost_usd):
    """Return (precision, recall, f1, breakeven_p) for alert denoising and autonomous action gating."""
    tp_i, fp_i, fn_i = int(tp), int(fp), int(fn)
    if (
        tp_i < 0
        or fp_i < 0
        or fn_i < 0
        or tp_i != tp
        or fp_i != fp
        or fn_i != fn
        or (tp_i + fp_i) == 0
        or (tp_i + fn_i) == 0
        or tp_benefit_usd <= 0
        or fp_action_cost_usd <= 0
    ):
        raise ValueError(
            "non-negative TP/FP/FN with positive TP+FP, TP+FN, benefit and cost required"
        )
    prec = tp_i / (tp_i + fp_i)
    rec = tp_i / (tp_i + fn_i)
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    p_min = fp_action_cost_usd / (tp_benefit_usd + fp_action_cost_usd)
    return prec, rec, f1, p_min


def eval_wilson_ci(successes, total, margin=0.05, z=1.959963984540054):
    """Return (point_est, ci_low, ci_high, min_n_wald) for offline incident eval sample sizing."""
    k, n = int(successes), int(total)
    if (
        k != successes
        or n != total
        or n < 1
        or not (0 <= k <= n)
        or not (0.0 < margin < 1.0)
        or z <= 0
    ):
        raise ValueError(
            "0 <= successes <= total (n>=1), margin in (0,1), z > 0 required"
        )
    p_hat = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p_hat + z2 / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt((p_hat * (1.0 - p_hat)) / n + z2 / (4.0 * n * n))
    lo, hi = max(0.0, center - half), min(1.0, center + half)
    p_for_n = p_hat if (0.0 < p_hat < 1.0) else 0.5
    min_n = math.ceil((z2 * p_for_n * (1.0 - p_for_n)) / (margin * margin))
    return p_hat, lo, hi, min_n


def run(cmd, a):
    f = [float(x) for x in a]
    if cmd == "ddsketch":
        gamma, bkts, dense_b = ddsketch_buckets(f[0], f[1], f[2])
        return f"gamma {gamma:.6f}, buckets {bkts}, dense store {dense_b} B"
    if cmd == "linear_hist":
        rf = f[2] if len(f) > 2 else 0.5
        est, abs_e, rel_e = linear_hist_error(f[0], f[1], rf)
        rel_txt = f"{rel_e:.1%}" if math.isfinite(rel_e) else "inf"
        return f"linear estimate {est:.3f}, worst abs error {abs_e:.3f}, max rel overshoot {rel_txt}"
    if cmd == "nyquist_scrape":
        mr = f[2] if len(f) > 2 else 60.0
        det, miss, nyq, rst = nyquist_scrape_stats(f[0], f[1], mr)
        return (
            f"detect {det:.2%}, miss {miss:.2%}, Nyquist >= {nyq:.2f} Hz, "
            f">=2 resets/scrape {rst:.2%}"
        )
    if cmd == "collector_mem":
        tw = f[3] if len(f) > 3 else 0.0
        gc = f[4] if len(f) > 4 else 1.25
        bm, tm, lim = collector_memory_mib(f[0], f[1], f[2], tw, gc)
        return f"batch {bm:.1f} MiB, tail buffer {tm:.1f} MiB, limit >= {lim:.1f} MiB"
    if cmd == "ringbuf":
        ev, raw_m, pow2_m = ebpf_ringbuf_size(f[0], f[1], f[2], f[3])
        return f"backlog {ev:,.0f} events ({raw_m:.2f} MiB incl. 8 B record headers), ringbuf power-of-two {pow2_m:.2f} MiB"
    if cmd == "wal_disk":
        cr = f[2] if len(f) > 2 else 1.0
        rm = f[3] if len(f) > 3 else 2.0
        wm, bh, dh = wal_disk_outage(f[0], f[1], cr, rm)
        return f"disk write {wm:.2f} MiB/s, outage buffer {bh:.2f} h, catch-up drain {dh:.2f} h"
    if cmd == "cardinality":
        series, mib, gib = cardinality_ram(f[0], f[1:])
        return f"active series {series:,}, Head RAM {mib:.1f} MiB ({gib:.3f} GiB)"
    if cmd == "churn":
        hh = f[2] if len(f) > 2 else 2.0
        bps = f[3] if len(f) > 3 else 3072.0
        mult, hs, gib = tsdb_churn_head(f[0], f[1], hh, bps)
        return f"churn {mult:.2f}x, Head series {hs:,.0f}, Head RAM {gib:.2f} GiB"
    if cmd == "gorilla":
        sv = f[2] if len(f) > 2 else 59.0
        tz = f[3] if len(f) > 3 else 96.0
        cb = f[4] if len(f) > 4 else 22.0
        bps, ratio, gb = gorilla_storage(f[0], f[1], sv, tz, cb)
        return f"{bps:.3f} B/sample ({ratio:.2f}x vs 16B), daily {gb:.2f} GB/day"
    if cmd == "fanout":
        sp = f[1] if len(f) > 1 else 1.0
        tq = f[2] if len(f) > 2 else 0.99
        hit, sq = fanout_tail_prob(f[0], sp, tq)
        return f"root hits shard-tail {hit:.2%}, root target requires shard q={sq:.6f}"
    if cmd == "burn_alert":
        fire, bud, rst = burn_rate_alert(f[0], f[1], f[2], f[3], f[4], f[5])
        return (
            f"fire in {fire:.2f} min, budget spent {bud:.2f}%, reset in {rst:.2f} min"
        )
    if cmd == "recording_speedup":
        sc = f[3] if len(f) > 3 else 15.0
        re_s = f[4] if len(f) > 4 else 60.0
        rs, ags, sp = recording_rule_speedup(f[0], f[1], f[2], sc, re_s)
        return f"raw {rs:,.0f} vs recorded {ags:,.0f} samples ({sp:.1f}x speedup)"
    if cmd == "log_cost":
        az = f[4] if len(f) > 4 else 0.01
        ctb, cusd, rnet, tot = log_engine_cost(f[0], f[1], f[2], f[3], az)
        return (
            f"columnar {ctb:.2f} TB (${cusd:,.2f}/mo), raw cross-AZ ${rnet:,.2f}/mo, "
            f"ZSTD total ${tot:,.2f}/mo"
        )
    if cmd == "bloom_skip":
        hf = int(f[1]) if len(f) > 1 else 0
        k, fp, sk = bloom_granule_skip(f[0], hf)
        return f"k={k} hashes, false positive {fp:.2%}, granule skip {sk:.2%}"
    if cmd == "tail_sample":
        db = f[5] if len(f) > 5 else 250.0
        gib, keep, gb = tail_sampling_budget(f[0], f[1], f[2], f[3], f[4], db)
        return f"router state {gib:.2f} GiB, effective keep {keep:.2f}%, retained {gb:.2f} GB/day"
    if cmd == "probe_quorum":
        fa, md = probe_quorum_rates(f[0], f[1], f[2], f[3])
        return f"false alarm {fa:.4%}, missed detection {md:.2%}"
    if cmd == "profile_cpu":
        bps = f[3] if len(f) > 3 else 32.0
        pct, fc, mb = profiling_overhead(f[0], f[1], f[2], bps)
        return f"CPU overhead {pct:.4f}% ({fc:.3f} fleet cores), upload {mb:.3f} MB/s"
    if cmd == "cohen_d":
        d, t_val, df = canary_shift_stats(f[0], f[1], f[2], f[3], f[4], f[5])
        return f"Cohen's d {d:+.3f}, Welch t {t_val:+.2f} (df={df:.1f})"
    if cmd == "llm_stream":
        pt = f[3] if len(f) > 3 else 0.0
        kv = f[4] if len(f) > 4 else 0.0
        ch = f[5] if len(f) > 5 else 0.0
        e2e, tps, saved = llm_stream_telemetry(f[0], f[1], f[2], pt, kv, ch)
        return f"E2E {e2e:.1f} ms ({tps:.2f} tok/s), KV prefill saved {saved:.1f} MiB"
    if cmd == "obs_roi":
        dc = f[3] if len(f) > 3 else 80.0
        ds = f[4] if len(f) > 4 else 25.0
        sh, zw, sav, nsh = observability_roi(f[0], f[1], f[2], dc, ds)
        return (
            f"obs tax {sh:.2f}%, zombie waste ${zw:,.0f}/mo, "
            f"saved ${sav:,.0f}/mo -> new share {nsh:.2f}%"
        )
    if cmd == "schema_drift":
        sf = f[2] if len(f) > 2 else 0.70
        fail, silent, surv = schema_drift_failure(f[0], f[1], sf)
        return f"query fail {fail:.2%}, silent false-green {silent:.2%}, survival {surv:.2%}"
    if cmd == "context_snr":
        st = f[3] if len(f) > 3 else 6
        spt = f[4] if len(f) > 4 else 600.0
        r_snr, d_snr, gain_db, red_x = agent_context_snr(f[0], f[1], f[2], st, spt)
        return (
            f"SNR {r_snr:.2f}% -> {d_snr:.2f}% ({gain_db:+.2f} dB), "
            f"total input tokens {red_x:.2f}x drop"
        )
    if cmd == "alert_breakeven":
        prec, rec, f1, p_min = alert_breakeven_precision(f[0], f[1], f[2], f[3], f[4])
        return (
            f"P {prec:.2%}, R {rec:.2%}, F1 {f1:.2%}, "
            f"autonomous break-even P_min {p_min:.2%}"
        )
    if cmd == "eval_ci":
        mg = f[2] if len(f) > 2 else 0.05
        pt, lo, hi, min_n = eval_wilson_ci(f[0], f[1], mg)
        return (
            f"est {pt:.2%}, Wilson 95% CI [{lo:.2%}, {hi:.2%}] "
            f"(width {(hi - lo) * 100:.2f} pp), Wald min n={min_n}"
        )
    raise KeyError(cmd)


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    try:
        print(run(argv[0], argv[1:]))
    except KeyError:
        print(f"unknown command {argv[0]!r}\n{__doc__}")
        return 2
    except (IndexError, ValueError, ZeroDivisionError) as e:
        print(f"bad arguments for {argv[0]}: {e}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

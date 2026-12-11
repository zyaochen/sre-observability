# OBS-22｜索引｜可观测性算术速查：七组公式、适用条件与复算脚本

> **一句话**：多数可观测性事故并非死于采集器或存储的冷门缺陷，而是死于把宽桶线性插值当成真实 `P99`、按瞬时序列而非 `2.0 h` 抖动驻留配 TSDB 内存、漏算 `64` 分片扇出把 `1%` 慢分片放大为 `47.44%` 根慢查，或任由 `60%` 零查询僵尸指标吞掉 `9.00%` 基础设施预算（可观测税率 `15.00%` 的六成）；将全书 `20` 条算式与失效边界固化为 `tools/arith.py`，才能十分钟完成容量与成本对账。
>
> 🎯 **这篇文档解决什么问题**：扩容选型与故障复盘高频踩中四类盲区——「面板绿灯却漏掉百毫秒毛刺或分位数偏离超一倍（忽视线性桶宽与奈奎斯特盲区）」、「微突发下采集网关 OOM 或 eBPF 环形区静默丢包（漏算尾采样等待窗与 `2` 的幂页对齐）」、「滚动发版令时序库内存翻四倍或分布式查询频超时（混淆瞬时基数、序列抖动与扇出长尾）」、「告警拖尾不消或日志跨区流量费反超存储费（错配多窗燃烧率与明文跨区传输）」。本篇收拢 `OBS-01` 至 `OBS-20` 定量模型为七组公式与 2026 耗时速查表。
>
> 使用方式：导读给出双进制单位铁律与 `tools/arith.py` 全部 `20` 个子命令路由表；第 1–7 章逐条拆解① 数学表达式、② 物理口径、③ 适用与失效边界、④ 复算与输出；第 8 章汇总 `1.8 μs` 至 `2.0 h` 耗时阶梯；评审现场直接翻至第 9 章勾选 `12` 条核对清单。数据与脚本核对于 2026 年 12 月。

## 导读 · 先给结论

- **脱离适用前提套公式比不估算更易制造假安全感**。`histogram_quantile` 假设桶内均匀分布 [[2]](https://prometheus.io/docs/practices/histograms/)，落在 `(1.0, 2.5] s` 宽桶 `80%` 分位时插值得 `2.200 s`，最坏绝对误差 `1.200 s`（超调 `120.0%`）；跨五量级延迟须切至相对误差锁定 `1%` 的 DDSketch（`552` 桶、`4416 B`）[[1]](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf) 或指数型 Native Histogram。
- **二进制内存（`KiB/MiB/GiB`，$`2^{10}`$）与十进制磁盘/网络计费（`MB/GB/TB`、$`10^9\text{ B}`$）不得混算**。`10,000,000` 序列 `15 s` 抓取经 Gorilla 压至 `1.366 B/sample` 日落盘为十进制 `78.70 GB/day` [[8]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)；OTel Collector 承接 `100,000 spans/s`（`1500 B/span`）跨 `2 s` 批处理与 `10 s` 尾采样窗并乘 `1.25x` GC 余量需二进制 `2145.8 MiB` [[4]](https://opentelemetry.io/docs/collector/configuration/)；混用会产生 `2.4%`–`9.95%` 偏差。
- **瞬时均值掩盖不了滚动发版期的序列抖动与多节点查询扇出放大**。`500,000` 活跃序列遇 `150%/h` 重建，在 `2.0 h` Head 窗内膨胀 `4.00x` 至 `2,000,000` 条、占 `5.72 GiB` 内存 [[7]](https://prometheus.io/docs/prometheus/latest/storage/)；单分片 `1.0%` 慢查经 `64` 分片聚合后根触尾率升至 `47.44%` [[10]](https://doi.org/10.1145/2408776.2408794)。
- **成本治理须同步核算跨区网络放大与零查询僵尸税**。`10 TB/d` 日志明文跨区仅 `$0.01/GB` 流量费即达 `$3,000.00/mo`，端到端 `8:1` ZSTD 列式压缩后含 `30 d` 存储总账单压至 `$1,237.50/mo` [[13]](https://www.vldb.org/pvldb/vol17/p3731-schulze.pdf)；清退 `60%` 零查询指标中的 `80%` 叠 `25%` 降采样可将可观测税率从 `15.00%` 压回 `5.85%`。

仓库内置 `tools/arith.py` 仅依赖 Python 标准库（单测 `python3 -m unittest discover -s tools`），全部 `20` 个子命令速查路由如下：

| 组 | 子命令与参数签名 | 核心输出 | 失效拐点 | 主篇 |
|---|---|---|---|---|
| 一 | `ddsketch <alpha> <min> <max>` | $`\gamma`$、桶数、稠密字节 | 零与负值须单设零桶 | [OBS-01](./01-telemetry-math-histograms.md) |
| 一 | `linear_hist <low> <high> [frac]` | 估值、绝对与相对误差 | 样本扎堆桶底超调 `>100%` | [OBS-01](./01-telemetry-math-histograms.md) |
| 一 | `nyquist_scrape <scr_s> <burst_s> [rst_s]` | 命中率、漏检率、奈奎斯特 | 短毛刺与单周期多次重置 | [OBS-01](./01-telemetry-math-histograms.md) |
| 二 | `collector_mem <rate> <B> <batch_s> [tail_s] [gc]` | 批缓冲、尾缓冲、`limit` | 缺 `GOMEMLIMIT` 仍 OOM | [OBS-03](./03-collector-pipeline-backpressure.md) |
| 二 | `ringbuf <burst_s> <drain_s> <ms> <B>` | 积压数、`2` 的幂 `MiB` | 稳态过载必丢包 | [OBS-04](./04-ebpf-zero-code-telemetry.md) |
| 二 | `wal_disk <gib> <mib_s> [comp] [replay]` | 写盘率、续航、排空 `h` | 全速回放冲垮下游 | [OBS-03](./03-collector-pipeline-backpressure.md) |
| 三 | `cardinality <B_per_s> <d1> <d2> ...` | 活跃序列数、Head `GiB` | 混入 `uid` 瞬间爆内存 | [OBS-07](./07-cardinality-explosion.md) |
| 三 | `churn <active> <turn_h> [head_h] [B]` | 抖动倍率、驻留序列、`GiB` | WAL 回放峰值再乘 `1.5–2x` | [OBS-06](./06-tsdb-gorilla-internals.md) |
| 三 | `gorilla <series> <scr_s> [same%] [ts%] [bits]` | `B/sample`、日落盘 `GB` | 高熵浮点退化至 `>8 B` | [OBS-06](./06-tsdb-gorilla-internals.md) |
| 三 | `fanout <shards> [slow%] [target_q]` | 根触尾率、分片达标分位 | 双副本对冲读可破串联 | [OBS-08](./08-distributed-tsdb-ha.md) |
| 四 | `burn_alert <slo%> <days> <thr> <long_m> <short_m> <act>` | 触发分、耗预算、消警分 | 低 QPS 散粒噪声假阳性 | [OBS-09](./09-promql-recording-burnrate.md) |
| 四 | `recording_speedup <raw> <agg> <h> [scr_s] [eval_s]` | 原始点、预聚点、加速比 | 禁对比率或分位数求均值 | [OBS-09](./09-promql-recording-burnrate.md) |
| 五 | `log_cost <tb_d> <days> <ratio> <usd_tb> [az_usd]` | 列式 `TB`、跨区与总月费 | 随机 UUID 列跌破 `2:1` | [OBS-11](./11-columnar-log-engines.md) |
| 五 | `bloom_skip <bits_per_elem> [k]` | 哈希数、假阳性、跳块率 | 子串 `LIKE '%x%'` 失效 | [OBS-11](./11-columnar-log-engines.md) |
| 五 | `tail_sample <rate> <wait_s> <mem_B> <bad%> <base%> [disk_B]` | 路由 `GiB`、留存率、日盘 | 漏 `TraceID` 哈希致残链 | [OBS-12](./12-distributed-tracing-sampling.md) |
| 六 | `probe_quorum <k> <n> <fp> <det>` | 多数派误报率、漏报率 | 共用云商/DNS 共模失效 | [OBS-13](./13-synthetic-rum-blackbox.md) |
| 六 | `profile_cpu <hz> <cores> <walk_ns> [B]` | 单核 `%`、耗核、上传带宽 | 缺帧指针时回溯开销上升 | [OBS-14](./14-continuous-profiling-ebpf.md) |
| 六 | `cohen_d <m1> <sd1> <n1> <m2> <sd2> <n2>` | 效应量 $`d`$、Welch $`t`$ | 重尾须对数或分位数检验 | [OBS-16](./16-change-aware-triage.md) |
| 七 | `llm_stream <ttft> <tpot> <out> [prompt] [kv_kib] [hit%]` | 总耗时、吞吐、省显存 | 断流截断致幸存者偏差 | [OBS-19](./19-llm-inference-agent-tracing.md) |
| 七 | `obs_roi <infra_usd> <obs_usd> <zombie%> [drop%] [ds%]` | 税率、僵尸浪费、净占比 | 禁直接删低频合规灾备指标 | [OBS-20](./20-observability-finops.md) |

---

## 第 1 章 · 第一组：直方图分桶误差与采样保真度（`ddsketch` / `linear_hist` / `nyquist_scrape`）

### 1.1 对数分桶相对误差保证与桶槽容量（`ddsketch`）

- **① 数学表达式**：给定最大相对误差 $`\alpha \in (0, 1)`$ 与正量程 $`[x_{\min}, x_{\max}]`$，Masson 等（2019）提出的 DDSketch 指数桶公比 $`\gamma`$、所需桶数 $`B`$ 及每桶 `8 B` 稠密体积 $`M_{\text{dense}}`$ 为 [[1]](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf)：

$$
\gamma = \frac{1 + \alpha}{1 - \alpha}, \qquad B = \left\lceil \frac{\ln(x_{\max} / x_{\min})}{\ln \gamma} \right\rceil + 1, \qquad M_{\text{dense}} = 8 \times B
$$

- **② 物理口径**：对落入 $`(\gamma^{i-1}, \gamma^i]`$ 的样本取中点 $`\hat{x} = \frac{2 \gamma^i}{\gamma + 1}`$ 时恒有相对误差 $`\le \alpha`$，且跨实例可无损逐桶相加。取 `α = 0.01`（`1%` 即 `1.0%`）覆盖 `0.001 s` 至 `60 s`（`[0.001, 60] s`），公比 $`\gamma = 1.020202`$，仅需 `552` 个桶、占 `4416 B`；Prometheus Native Histogram 采用同构指数桶免除了手写 `le` 边界 [[2]](https://prometheus.io/docs/practices/histograms/)。
- **③ 适用与失效边界**：（1）对数映射不含零值，须单设 `zero_bucket` 承接 `< x_min` 样本；（2）偶发超长挂死撑大上界时，SDK 须限制最大桶数（如 `2048`）并折叠低位桶；（3）高基数标签乘积仍会使总内存线性膨胀。
- **④ 复算与输出**（见 [OBS-01](./01-telemetry-math-histograms.md)）：

```bash
$ python3 tools/arith.py ddsketch 0.01 0.001 60
gamma 1.020202, buckets 552, dense store 4416 B
```

### 1.2 经典 `le` 线性分桶插值误差上界（`linear_hist`）

- **① 数学表达式**：目标分位数落在累积桶 $`(L, H]`$（桶宽 $`W = H - L`$）内相对秩 $`f \in [0, 1]`$ 时，线性插值估值 $`\hat{q}`$、最坏绝对误差 $`E_{\text{abs}}`$ 与相对下界超调 $`E_{\text{rel}}`$ 为 [[2]](https://prometheus.io/docs/practices/histograms/)：

$$
\hat{q} = L + f (H - L), \qquad E_{\text{abs}} = \max\!\big(f W,\; (1 - f) W\big), \qquad E_{\text{rel}} = \frac{\hat{q} - L}{L} \quad (L > 0)
$$

- **② 物理口径**：若只配稀疏桶 `[0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0]`（自定义示例；Go 客户端 `DefBuckets` 是 `11` 档 `0.005`–`10 s`，同样含 `(1.0, 2.5] s` 宽桶）时，若样本扎堆在 `1.001 s` 而 `P99` 处于 `(1.0, 2.5] s` 的 `rank 80%`（$`f = 0.8`$），插值报出 `2.200 s`（`2.200`），最坏绝对误差 `1.200 s`（`1.200`），相对下界超调 `120.0%`。如下图，`[0.001, 60] s` 下线性宽桶偏离达 `120.0%`，而 `α = 0.01` 的 DDSketch 用 `552` 桶（`4416 B`，倍率 `1.020202`）锁死 `1.0%`（`1%`）误差。

![DDSketch 把跨五量级相对误差锁在 1%，线性分桶可偏离 120.0%](assets/22-observability-arithmetic/fig-01.svg)

- **③ 适用与失效边界**：仅当 SLO 阈值附近密集设桶（$`W`$ 远小于阈值）时可用；一旦分位数落入末尾 `+Inf` 桶，PromQL 直接返回次高桶上界造成严重低估。
- **④ 复算与输出**（见 [OBS-01](./01-telemetry-math-histograms.md)、[OBS-09](./09-promql-recording-burnrate.md)）：

```bash
$ python3 tools/arith.py linear_hist 1.0 2.5 0.8
linear estimate 2.200, worst abs error 1.200, max rel overshoot 120.0%
```

### 1.3 周期拉取毛刺漏检率与多次 Counter 重置概率（`nyquist_scrape`）

- **① 数学表达式**：设拉取周期 $`T_{\text{scr}}`$（`s`）、瞬时 Gauge 突发时长 $`\tau_{\text{burst}}`$（`s`）、平均崩溃间隔 $`\tau_{\text{rst}}`$（`s`），则命中率 $`P_{\text{det}}`$、漏检率 $`P_{\text{miss}}`$、奈奎斯特下限频率 $`f_{\text{Nyq}}`$ [[3]](https://doi.org/10.1109/JRPROC.1949.232969) 及单周期 $`\ge 2`$ 次重置概率 $`P_{\text{rst}\ge 2}`$（$`\mu = T_{\text{scr}} / \tau_{\text{rst}}`$）为：

$$
P_{\text{det}} = \min\!\left(1, \frac{\tau_{\text{burst}}}{T_{\text{scr}}}\right), \quad P_{\text{miss}} = 1 - P_{\text{det}}, \quad f_{\text{Nyq}} = \frac{2}{\tau_{\text{burst}}}, \quad P_{\text{rst}\ge 2} = 1 - e^{-\mu}(1 + \mu)
$$

- **② 物理口径**：`15 s` 拉取去抓 `0.5 s`（`500 ms`）PFC 风暴或队列瞬满 Gauge，仅 `3.33%` 命中，漏检率达 `96.67%`；要让每个 `0.5 s` 脉冲至少落 `2` 个采样点需 `>= 4.00 Hz`（经验口径；采样定理针对带限信号，不直接给出这个下限）；若容器平均 `60 s` 重启一次，单次 `15 s` 内连续重置 $`\ge 2`$ 次吃掉中间增量的概率为 `2.65%`。
- **③ 适用与失效边界**：$`P_{\text{miss}}`$ 仅针对无记忆瞬时 Gauge；改用单调累加 Counter 或滑动峰值寄存器即可在 `15 s` 周期下 `100%` 保留微突发证据。
- **④ 复算与输出**（见 [OBS-01](./01-telemetry-math-histograms.md)、[OBS-18](./18-gpu-rdma-hardware-telemetry.md)）：

```bash
$ python3 tools/arith.py nyquist_scrape 15 0.5 60
detect 3.33%, miss 96.67%, Nyquist >= 4.00 Hz, >=2 resets/scrape 2.65%
```

---

## 第 2 章 · 第二组：采集网关内存护栏、内核环形区与断网 WAL（`collector_mem` / `ringbuf` / `wal_disk`）

### 2.1 OTel Collector 批处理与尾采样驻留内存上限（`collector_mem`）

- **① 数学表达式**：吞吐 $`R`$（`spans/s`）、堆内单 Span 结构体体积 $`B_{\text{mem}}`$（`B`）、批超时 $`T_{\text{batch}}`$（`s`）、尾采样等待窗 $`T_{\text{tail}}`$（`s`）与 GC 余量 $`\gamma_{\text{gc}} \ge 1`$ 下，批缓冲、尾缓冲与容器内存硬限（`MiB`）为 [[4]](https://opentelemetry.io/docs/collector/configuration/)：

$$
M_{\text{batch}} = \frac{R \cdot T_{\text{batch}} \cdot B_{\text{mem}}}{1024^2}, \qquad M_{\text{tail}} = \frac{R \cdot T_{\text{tail}} \cdot B_{\text{mem}}}{1024^2}, \qquad M_{\text{limit}} = \gamma_{\text{gc}} \big(M_{\text{batch}} + M_{\text{tail}}\big)
$$

- **② 物理口径**：本书按单 Span 线上编码约 `300–500 B`、解码为 `pdata.Traces` 指针树后膨胀到约 `1000–1800 B` 估算，取 `1500 B`（示意值，不是实测）。承接 `100,000` spans/s、配 `2 s` 批处理与 `10 s` 尾采样窗时，批缓冲 `286.1 MiB`、尾缓冲 `1430.5 MiB`，乘 `1.25x` GC 浮动顶后容器上限须 `>= 2145.8 MiB`。
- **③ 适用与失效边界**：必须同步设 `GOMEMLIMIT` 为容器限额的 `80%–85%`，否则突发流量下延迟 GC 仍会触发 `OOMKilled`；若启用内存重试队列须再叠加队列容量。
- **④ 复算与输出**（见 [OBS-03](./03-collector-pipeline-backpressure.md)、[OBS-12](./12-distributed-tracing-sampling.md)）：

```bash
$ python3 tools/arith.py collector_mem 100000 1500 2 10 1.25
batch 286.1 MiB, tail buffer 1430.5 MiB, limit >= 2145.8 MiB
```

### 2.2 eBPF `BPF_MAP_TYPE_RINGBUF` 微突发吸收与 `2` 的幂页对齐（`ringbuf`）

- **① 数学表达式**：突发产生率 $`R_{\text{burst}}`$、用户态排空率 $`R_{\text{drain}}`$（`events/s`）、突发时长 $`\tau_{\text{ms}}`$（`ms`）、单事件 $`B_{\text{ev}}`$（`B`）下，净积压事件 $`N_{\text{bk}}`$ 与满足内核 `4096 B` 页及 `2` 的幂 约束的最小容量 $`M_{\text{pow2}}`$（`MiB`）为 [[5]](https://docs.kernel.org/bpf/ringbuf.html)：

$$
N_{\text{bk}} = \max(0, R_{\text{burst}} - R_{\text{drain}}) \cdot \frac{\tau_{\text{ms}}}{1000}, \qquad M_{\text{pow2}} = \frac{2^{\lceil \log_2 \max(4096,\, N_{\text{bk}} \cdot 8 \lceil (B_{\text{ev}} + 8) / 8 \rceil) \rceil}}{1024^2}
$$

- **② 物理口径**：`200 ms` 微突发内产生 `500,000` events/s、消费 `200,000` events/s、单事件 `256 B` 时，积压 `60,000` 事件（每条记录另有 `8 B` 记录头并按 `8 B` 对齐，合 `15.11 MiB`），向上取 `2` 的幂须配 `16.00 MiB` RingBuf，否则 `bpf_ringbuf_reserve()` 失败丢包。
- **③ 适用与失效边界**：仅能吸收短时毛刺，稳态过载必丢包；核数多、多个生产者在自旋锁下争抢预留时，可按 CPU 或按 `tgid` 哈希拆成一小组 RingBuf [[5]](https://docs.kernel.org/bpf/ringbuf.html)。
- **④ 复算与输出**（见 [OBS-04](./04-ebpf-zero-code-telemetry.md)）：

```bash
$ python3 tools/arith.py ringbuf 500000 200000 200 256
backlog 60,000 events (15.11 MiB incl. 8 B record headers), ringbuf power-of-two 16.00 MiB
```

### 2.3 本地持久化队列（WAL）断网续航与恢复排空时长（`wal_disk`）

- **① 数学表达式**：本地盘配额 $`D_{\text{gib}}`$（`GiB`）、原始流入率 $`W_{\text{raw}}`$（`MiB/s`）、压缩比 $`C_{\text{comp}} \ge 1`$、恢复最大发送倍率 $`K_{\text{rep}} > 1`$ 下，写盘速率 $`W_{\text{disk}}`$、断网续航 $`H_{\text{buf}}`$ 与追平排空时长 $`H_{\text{drain}}`$ 为 [[6]](https://github.com/open-telemetry/opentelemetry-collector/tree/main/exporter/exporterhelper)：

$$
W_{\text{disk}} = \frac{W_{\text{raw}}}{C_{\text{comp}}}, \qquad H_{\text{buf}} = \frac{D_{\text{gib}} \times 1024}{3600 \cdot W_{\text{disk}}}, \qquad H_{\text{drain}} = \frac{H_{\text{buf}}}{K_{\text{rep}} - 1}
$$

- **② 物理口径**：持久队列（`file_storage`）落盘为 bbolt 文件，扩展没有压缩选项 [[23]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/extension/storage/filestorage/README.md)，故取 $`C_{\text{comp}} = 1`$：`20` MiB/s 原样写盘，`50 GiB` 磁盘可抗 `0.71 h`（约 `43 min`）断网；恢复后按 `2.5x` 限速回放需 `0.47 h` 排空。下图串起内核 `16.00 MiB` RingBuf（`200 ms` 积压 `60,000` 事件 / `15.11 MiB`，含 `8 B` 记录头）、网关 `2145.8 MiB` 堆护栏（`100,000 spans/s` 下 `2 s` 批处理 `286.1 MiB` + `10 s` 尾采样 `1430.5 MiB` 乘 `1.25x`）与 `50 GiB` WAL 的三级缓冲。

![网关留足 2145.8 MiB 护栏，50 GiB 磁盘兜底 0.71 小时断网](assets/22-observability-arithmetic/fig-02.svg)

- **③ 适用与失效边界**：不宜无限制全速回放，否则恢复瞬间洪峰会压垮下游存储；低配云盘在小块 `fsync` 下 IOPS 先于带宽触顶。
- **④ 复算与输出**（见 [OBS-03](./03-collector-pipeline-backpressure.md)、[OBS-05](./05-meta-monitoring-plane.md)）：

```bash
$ python3 tools/arith.py wal_disk 50 20 1 2.5
disk write 20.00 MiB/s, outage buffer 0.71 h, catch-up drain 0.47 h
```

---

## 第 3 章 · 第三组：时序内核压缩、基数抖动与扇出长尾（`cardinality` / `churn` / `gorilla` / `fanout`）

### 3.1 多维标签笛卡尔积基数爆炸与 Head 内存估算（`cardinality`）

- **① 数学表达式**：$`m`$ 个标签独立基数 $`D_i \ge 1`$、单序列 Head 常驻内存 $`B_{\text{series}}`$（`B`）下，笛卡尔积序列数 $`S_{\text{active}}`$ 与 Head 内存 $`M_{\text{head}}`$（`GiB`）为 [[7]](https://prometheus.io/docs/prometheus/latest/storage/)：

$$
S_{\text{active}} = \prod_{i=1}^{m} D_i, \qquad M_{\text{head}} = \frac{S_{\text{active}} \cdot B_{\text{series}}}{1024^3}
$$

- **② 物理口径**：按每条序列 `3072 B` 计（Robust Perception 的估算：每序列约 `732 B`、每对标签再加 `32 B`，Go GC 使总量翻倍 [[24]](https://www.robustperception.io/how-much-ram-does-prometheus-2-x-need-for-cardinality-and-ingestion/)；本书取 `3,072 B`），`50` 服务 × `20` 路由 × `12` 状态码 × `80` 实例裂变出 `960,000` 条序列，独占 `2812.5 MiB`（`2.747 GiB`）Head 内存。
- **③ 适用与失效边界**：稠密乘积为上界；但一旦混入 `uid`、`trace_id` 或未归一 URL 参数，基数呈无界增长撑满内存分片。
- **④ 复算与输出**（见 [OBS-07](./07-cardinality-explosion.md)）：

```bash
$ python3 tools/arith.py cardinality 3072 50 20 12 80
active series 960,000, Head RAM 2812.5 MiB (2.747 GiB)
```

### 3.2 容器滚动重建下的序列抖动（Series Churn）内存放大（`churn`）

- **① 数学表达式**：瞬时活跃序列 $`S_{\text{active}}`$、每小时更替率 $`r_{\text{turn}}`$、Head 驻留窗 $`H_{\text{head}}`$（块时长默认 `2 h`，Head 积满 `3 h` 才切出最早的 `2 h`，实际驻留 `2–3 h`；算例取下限 `2.0 h`）下，抖动倍率 $`K_{\text{churn}}`$、驻留总序列 $`S_{\text{head}}`$ 与内存 $`M_{\text{churn}}`$（`GiB`）为 [[7]](https://prometheus.io/docs/prometheus/latest/storage/)：

$$
K_{\text{churn}} = 1 + r_{\text{turn}} \cdot H_{\text{head}}, \qquad S_{\text{head}} = S_{\text{active}} \cdot K_{\text{churn}}, \qquad M_{\text{churn}} = \frac{S_{\text{head}} \cdot B_{\text{series}}}{1024^3}
$$

- **② 物理口径**：已停更序列要等 Head 截断（积满 `3 h` 时切出最早的 `2 h` 块）后才释放，内存里驻留 `2–3 h`，算例取下限 `2.0 h`。如下图，瞬时 `500,000` 活跃序列遇 `1.5/h`（`150%/h`）滚动重建，驻留序列膨胀 `4.00x`（`4.00 倍`）至 `2,000,000` 条，按 `3072 B` 吃掉 `5.72 GiB` 内存。

![150%/h 序列抖动令 2 小时 Head 驻留膨胀 4.00 倍至 5.72 GiB](assets/22-observability-arithmetic/fig-03.svg)

- **③ 适用与失效边界**：崩溃重启执行本地 WAL 全量回放时，瞬时堆峰值还会在 $`M_{\text{churn}}`$ 上再乘 `1.5x–2.0x`。
- **④ 复算与输出**（见 [OBS-06](./06-tsdb-gorilla-internals.md)、[OBS-07](./07-cardinality-explosion.md)）：

```bash
$ python3 tools/arith.py churn 500000 1.5 2.0 3072
churn 4.00x, Head series 2,000,000, Head RAM 5.72 GiB
```

### 3.3 Gorilla 双重增量与 XOR 浮点压缩比及日落盘体积（`gorilla`）

- **① 数学表达式**：活跃序列 $`S`$、抓取间隔 $`T_{\text{scr}}`$（`s`）、时间戳零二阶差分占比 $`p_{\text{ts}}`$、相邻同值占比 $`p_{\text{same}}`$ 与变化值位宽 $`b_{\text{chg}}`$ 下，单样本字节 $`B_{\text{smp}}`$、相对 `16 B` 压缩比 $`R_{\text{comp}}`$ 与日落盘 $`V_{\text{day}}`$（`GB/day`）为 [[8]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)：

$$
B_{\text{smp}} = \frac{\big[p_{\text{ts}} + 9(1 - p_{\text{ts}})\big] + \big[p_{\text{same}} + b_{\text{chg}}(1 - p_{\text{same}})\big]}{8}, \quad R_{\text{comp}} = \frac{16}{B_{\text{smp}}}, \quad V_{\text{day}} = \frac{S (86400 / T_{\text{scr}}) B_{\text{smp}}}{10^9}
$$

- **② 物理口径**：Gorilla 论文统计约 `96%` 的时间戳只需 `1 bit`、约 `51%` 的值与前值相同 [[8]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)；本书按 `59%` 同值、变化值均摊 `22 bit` 拟合（拟合参数，不是论文实测），得 `1.366 B/sample`（压缩 `11.71x`），对上论文的 `1.37 B/点`；`10,000,000` 序列按 `15 s` 采集每日仅落盘 `78.70 GB/day`。
- **③ 适用与失效边界**：抓取毫秒抖动或高熵随机浮点数会破坏差分与前导零，退化至 `8–9 B/sample`。
- **④ 复算与输出**（见 [OBS-06](./06-tsdb-gorilla-internals.md)）：

```bash
$ python3 tools/arith.py gorilla 10000000 15 59 96 22
1.366 B/sample (11.71x vs 16B), daily 78.70 GB/day
```

### 3.4 分布式 TSDB 查询扇出（Scatter-Gather）长尾放大（`fanout`）

- **① 数学表达式**：按 Dean 与 Barroso（2013）长尾模型，查询扇出至 $`k`$ 个分片且单分片慢查独立概率为 $`p_{\text{slow}}`$ 时，根查询触尾概率 $`P_{\text{root}}`$ 与维持根目标分位数 $`Q_{\text{target}}`$ 所需的分片达标分位数 $`q_{\text{shard}}`$ 为 [[10]](https://doi.org/10.1145/2408776.2408794)：

$$
P_{\text{root}} = 1 - (1 - p_{\text{slow}})^k, \qquad q_{\text{shard}} = Q_{\text{target}}^{1 / k}
$$

- **② 物理口径**：如下图，单分片 `p=1.0%`（`1%`）慢查在分片数 $`k`$ 取 `1`、`4`、`8`、`16`、`32`、`64`、`128` 时，根触尾率依次为 `1.0%`、`3.94%`、`7.73%`、`14.85%`、`27.5%`、`47.44%`、`72.38%`；压至 `p=0.2%` 时依次为 `0.2%`、`0.8%`、`1.59%`、`3.15%`、`6.21%`、`12.03%`、`22.61%`。要令 `64` 分片根查询保住 `0.99`（`P99`），单分片须达 `q=0.999843`。

![查询扇出扩至 64 分片时，1% 单分片慢查放大为 47.44% 根慢查](assets/22-observability-arithmetic/fig-04.svg)

- **③ 适用与失效边界**：可通过租户 Shuffle Sharding 限制 $`k`$、双副本对冲读（慢率降为 $`p^2`$）[[9]](https://www.vldb.org/pvldb/vol13/p3181-adams.pdf) 或降级 `partial_response` 打破串联放大。
- **④ 复算与输出**（见 [OBS-08](./08-distributed-tsdb-ha.md)）：

```bash
$ python3 tools/arith.py fanout 64 1.0 0.99
root hits shard-tail 47.44%, root target requires shard q=0.999843
```

---

## 第 4 章 · 第四组：多窗口错误预算燃烧率与预聚合加速（`burn_alert` / `recording_speedup`）

### 4.1 多窗口多燃烧率（MWMBR）告警触发、预算消耗与消警时延（`burn_alert`）

- **① 数学表达式**：周期 $`D`$ 天、燃烧率阈值 $`B_{\text{thr}}`$、长窗 $`W_{\text{long}}`$ 与短窗 $`W_{\text{short}}`$（`min`）在恒定 $`B_{\text{act}} \ge B_{\text{thr}}`$ 故障下，触发耗时 $`t_{\text{fire}}`$、已耗预算 $`E_{\text{spent}}\%`$ 与止血后消警时间 $`t_{\text{reset}}`$ 为 [[11]](https://sre.google/workbook/alerting-on-slos/)：

$$
t_{\text{fire}} = W_{\text{long}} \cdot \frac{B_{\text{thr}}}{B_{\text{act}}}, \qquad E_{\text{spent}}\% = \frac{B_{\text{act}} \cdot t_{\text{fire}}}{1440 D} \times 100\%, \qquad t_{\text{reset}} = W_{\text{short}} \left(1 - \frac{B_{\text{thr}}}{B_{\text{act}}}\right)
$$

- **② 物理口径**：取 `99.9%`（`30 d`）、阈值 `14.4x`、长窗 `60 min`、短窗 `5 min`。遇 `100x`（`100 倍`）故障时，短窗 `0.72 min` 先越界，长窗 `8.64 min`（`8.64 分钟`）触发告警，精准消耗 `2.00%` 预算。如下图，`12 min` 故障止血后，短窗仅用 `4.28 min`（`4.28 分钟`，第 `16.28` 分钟，`20` 分钟轴内）即消警，免受长窗拖尾困扰。

![100 倍燃烧率下 8.64 分钟触发告警，故障恢复后 4.28 分钟消警](assets/22-observability-arithmetic/fig-05.svg)

- **③ 适用与失效边界**：夜间低 QPS 服务偶发零星报错即会产生高表观燃烧率，须附加最小请求率门禁。
- **④ 复算与输出**（见 [OBS-09](./09-promql-recording-burnrate.md)）：

```bash
$ python3 tools/arith.py burn_alert 99.9 30 14.4 60 5 100
fire in 8.64 min, budget spent 2.00%, reset in 4.28 min
```

### 4.2 分层 Recording Rule 样本扫描加速比（`recording_speedup`）

- **① 数学表达式**：$`S_{\text{raw}}`$ 条周期 $`T_{\text{scr}}`$ 原始序列预聚合为 $`S_{\text{agg}}`$ 条步长 $`T_{\text{eval}}`$ 序列后，查 $`H`$ 小时趋势的原始点数、预聚点数与加速比为 [[12]](https://prometheus.io/docs/practices/rules/)：

$$
N_{\text{raw}} = S_{\text{raw}} \cdot \frac{3600 H}{T_{\text{scr}}}, \qquad N_{\text{agg}} = S_{\text{agg}} \cdot \frac{3600 H}{T_{\text{eval}}}, \qquad K_{\text{speed}} = \frac{N_{\text{raw}}}{N_{\text{agg}}}
$$

- **② 物理口径**：`200,000` 条 `15 s` 序列按 `60 s` 聚合为 `400` 条后，查 `24 h` 大盘从扫 `1,152,000,000` 点降至 `576,000` 点，提速 `2000.0x`。
- **③ 适用与失效边界**：严禁预存实例分位数或比率再做二次 `avg()`，必须分别保留分子、分母或直方图桶。
- **④ 复算与输出**（见 [OBS-09](./09-promql-recording-burnrate.md)、[OBS-17](./17-dashboard-cognitive-load.md)）：

```bash
$ python3 tools/arith.py recording_speedup 200000 400 24 15 60
raw 1,152,000,000 vs recorded 576,000 samples (2000.0x speedup)
```

---

## 第 5 章 · 第五组：列式日志全链路账单、跳块索引与尾部采样（`log_cost` / `bloom_skip` / `tail_sample`）

### 5.1 列式日志存储与跨可用区（Cross-AZ）传输月度总账单（`log_cost`）

- **① 数学表达式**：日原始日志 $`V_{\text{raw}}`$（`TB/d`）、留存 $`D_{\text{ret}}`$（`d`）、列式压缩比 $`C_{\text{col}} \ge 1`$、存储单价 $`P_{\text{store}}`$（`USD/TB-mo`）与跨可用区单价 $`P_{\text{az}}`$（`USD/GB`，`1 TB = 1000 GB`）下，常驻体积 $`V_{\text{col}}`$、存储月费 $`U_{\text{store}}`$、明文跨区费 $`U_{\text{raw\_az}}`$ 与端到端压缩总月费 $`U_{\text{total}}`$ 为 [[13]](https://www.vldb.org/pvldb/vol17/p3731-schulze.pdf)：

$$
V_{\text{col}} = \frac{V_{\text{raw}} \cdot D_{\text{ret}}}{C_{\text{col}}}, \quad U_{\text{store}} = V_{\text{col}} \cdot P_{\text{store}}, \quad U_{\text{raw\_az}} = 30 \times 1000 V_{\text{raw}} P_{\text{az}}, \quad U_{\text{total}} = U_{\text{store}} + \frac{U_{\text{raw\_az}}}{C_{\text{col}}}
$$

- **② 物理口径**：ClickHouse 按排序键重排叠 ZSTD 后的压缩比取决于数据熵，本节按假设的 `8:1` 估算（示意值）。如下图，日产 `10 TB/d`（`10 TB/日`）留存 `30 d`（`$23/TB-mo`、跨区 `$0.01/GB`，只计单向；AWS 跨可用区发送端与接收端各收 `$0.01/GB`，实付约为算例的 `2` 倍，见 [OBS-20](./20-observability-finops.md)）时：`1:1` 直传占 `300.00 TB` 需 `$6,900.00/mo` 叠 `$3,000.00/mo` 跨区费，合 `$9,900.00/mo`（`9,900` 美元）；仅落盘压缩则存储降至 `37.50 TB`（`$862.50/mo`）但明文跨区仍耗 `$3,000.00/mo`（合 `$3,862.50/mo`）；Agent 出站即启用 ZSTD 压至 `$375.00/mo` 跨区费后，总账单降至 `$1,237.50/mo`（`1,237.50` 美元）。

![8:1 列式压缩将 10 TB/日日志月账单从 9,900 压至 1,237.50 美元](assets/22-observability-arithmetic/fig-06.svg)

- **③ 适用与失效边界**：高熵 `UUID`、密文或混乱 JSON 会令列压缩跌至 `2:1–3:1`；多副本同步若缺同可用区亲和路由会再乘跨区流量倍数。
- **④ 复算与输出**（见 [OBS-10](./10-log-collection-schema.md)、[OBS-11](./11-columnar-log-engines.md)、[OBS-20](./20-observability-finops.md)）：

```bash
$ python3 tools/arith.py log_cost 10 30 8 23 0.01
columnar 37.50 TB ($862.50/mo), raw cross-AZ $3,000.00/mo, ZSTD total $1,237.50/mo
```

### 5.2 列式引擎 Bloom Filter 稀疏索引假阳性与跳块率（`bloom_skip`）

- **① 数学表达式**：每独立词元在颗粒（ClickHouse 默认 `8192` 行）索引中占 $`b > 0`$ 比特时，最优哈希个数 $`k^*`$、假阳性率 $`P_{\text{fp}}`$ 与颗粒跳过率 $`P_{\text{skip}}`$ 为 [[14]](https://doi.org/10.1145/362686.362692)：

$$
k^* = \max\!\big(1,\; \text{round}(b \ln 2)\big), \qquad P_{\text{fp}} = \left(1 - e^{-k^* / b}\right)^{k^*}, \qquad P_{\text{skip}} = 1 - P_{\text{fp}}
$$

- **② 物理口径**：每词元仅配 `10` bits（最优 `k=7`），单颗粒假阳性率 `0.82%`，点查稀疏 `trace_id` 时可跳过 `99.18%` 无关数据块。
- **③ 适用与失效边界**：查高频状态码时每块均真实命中，跳块率归零；非分词边界子串 `LIKE '%x%'` 无法命中 `tokenbf_v1`；现行 ClickHouse 文档已把 `tokenbf_v1` / `ngrambf_v1` 标为 Deprecated，全文检索推荐改用 `text` 索引（见 [OBS-11](./11-columnar-log-engines.md)）。
- **④ 复算与输出**（见 [OBS-11](./11-columnar-log-engines.md)）：

```bash
$ python3 tools/arith.py bloom_skip 10
k=7 hashes, false positive 0.82%, granule skip 99.18%
```

### 5.3 分布式链路尾部采样状态内存与有效留存率（`tail_sample`）

- **① 数学表达式**：按 `TraceID` 汇聚速率 $`R`$（`spans/s`）、等待窗 $`T_{\text{wait}}`$（`s`）、内存每 Span $`B_{\text{mem}}`$（`B`）、慢错链全留占比 $`p_{\text{bad}}`$、健康链基线抽样率 $`p_{\text{base}}`$、落盘压缩每 Span $`B_{\text{disk}}`$（`B`）下，路由状态内存 $`M_{\text{router}}`$（`GiB`）、有效留存率 $`f_{\text{keep}}`$ 与日落盘 $`V_{\text{trace}}`$（`GB/day`）为（尾部采样机制见 OTel `tailsamplingprocessor` [[25]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md)；Dapper [[15]](https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/) 用的是约 `1/1024` 的头部采样，只对应式中的健康链基线抽样）：

$$
M_{\text{router}} = \frac{R \cdot T_{\text{wait}} \cdot B_{\text{mem}}}{1024^3}, \qquad f_{\text{keep}} = p_{\text{bad}} + (1 - p_{\text{bad}}) p_{\text{base}}, \qquad V_{\text{trace}} = \frac{86400 R \cdot f_{\text{keep}} \cdot B_{\text{disk}}}{10^9}
$$

- **② 物理口径**：`200,000` spans/s、`15 s` 等待窗、每 Span `1024 B` 需路由状态 `2.86 GiB`；`1.5%` 慢错链全留叠 `1.0%` 健康抽样得有效留存 `2.485%`（脚本按两位小数打印为 `2.48%`），按 `250 B/span` 日落盘仅 `107.35 GB/day`。
- **③ 适用与失效边界**：首跳漏配按 `TraceID` 哈希路由或异步跨度超 `15 s` 均会造成残缺断链。
- **④ 复算与输出**（见 [OBS-12](./12-distributed-tracing-sampling.md)）：

```bash
$ python3 tools/arith.py tail_sample 200000 15 1024 1.5 1.0 250
router state 2.86 GiB, effective keep 2.48%, retained 107.35 GB/day
```

---

## 第 6 章 · 第六组：多点拨测多数派、持续剖析开销与变更统计定界（`probe_quorum` / `profile_cpu` / `cohen_d`）

### 6.1 全球黑盒拨测 `k-of-n` 多数派表决误报与漏报率（`probe_quorum`）

- **① 数学表达式**：$`n`$ 个独立探测点取 $`k`$ 点失败告警（单点误报率 $`p_{\text{fp}}`$、故障检出率 $`p_{\text{det}}`$）时，聚合误报率 $`P_{\text{FA}}`$ 与漏报率 $`P_{\text{MD}}`$ 为 [[16]](https://github.com/prometheus/blackbox_exporter)：

$$
P_{\text{FA}} = \sum_{i=k}^{n} \binom{n}{i} p_{\text{fp}}^{\,i} (1 - p_{\text{fp}})^{n - i}, \qquad P_{\text{MD}} = \sum_{i=0}^{k-1} \binom{n}{i} p_{\text{det}}^{\,i} (1 - p_{\text{det}})^{n - i}
$$

- **② 物理口径**：单点公网闪断 `2%`（`0.02`）、检出率 `85%`（`0.85`）下，采用 `3-of-5` 表决可将聚合误报率压至 `0.0078%`，漏报率控在 `2.66%`。
- **③ 适用与失效边界**：局部运营商故障会被全局 `3-of-5` 掩盖，须按区域分组表决；探针共用同一云商或 DNS 会因共模失效失去独立性。
- **④ 复算与输出**（见 [OBS-13](./13-synthetic-rum-blackbox.md)）：

```bash
$ python3 tools/arith.py probe_quorum 3 5 0.02 0.85
false alarm 0.0078%, missed detection 2.66%
```

### 6.2 全集群 eBPF 持续剖析 CPU 损耗与上传带宽（`profile_cpu`）

- **① 数学表达式**：采样频率 $`f_{\text{hz}}`$、集群核数 $`C_{\text{cores}}`$、单次栈回溯耗时 $`t_{\text{walk}}`$（`ns`）与每样本字节 $`B_{\text{smp}}`$ 下，单核开销 $`O_{\text{cpu}}\%`$、总耗核数 $`C_{\text{used}}`$ 与上传带宽 $`\text{BW}_{\text{up}}`$（`MB/s`）为 [[17]](https://www.brendangregg.com/perf.html)：

$$
O_{\text{cpu}}\% = \frac{f_{\text{hz}} \cdot t_{\text{walk}}}{10^9} \times 100\%, \qquad C_{\text{used}} = C_{\text{cores}} \cdot \frac{f_{\text{hz}} \cdot t_{\text{walk}}}{10^9}, \qquad \text{BW}_{\text{up}} = \frac{C_{\text{cores}} \cdot f_{\text{hz}} \cdot B_{\text{smp}}}{10^6}
$$

- **② 物理口径**：按帧指针单次回溯 `1800 ns`（`1.8 μs`，本文假设的算例输入，不是实测）计，`1000` 核以 `99 Hz` 采样单核仅耗 `0.0178%`（共 `0.178` 核），按 `32 B` 计上传仅 `3.168 MB/s`。
- **③ 适用与失效边界**：缺帧指针退回用户态 DWARF 栈内存拷贝（`perf --call-graph dwarf`）时，每个样本要拷贝整段用户栈，回溯耗时与上传带宽都显著上升；OBS-14 改用 eBPF `.eh_frame` 查表，算例按单次 `4.5 μs` 假设。
- **④ 复算与输出**（见 [OBS-14](./14-continuous-profiling-ebpf.md)）：

```bash
$ python3 tools/arith.py profile_cpu 99 1000 1800 32
CPU overhead 0.0178% (0.178 fleet cores), upload 3.168 MB/s
```

### 6.3 变更灰度对照窗口：Cohen's $`d`$ 效应量与 Welch $`t`$ 检验（`cohen_d`）

- **① 数学表达式**：基线（$`n_1, \mu_1, s_1`$）与金丝雀（$`n_2, \mu_2, s_2`$）对比下，Cohen's $`d`$ [[18]](https://doi.org/10.4324/9780203771587)、Welch $`t`$ 与自由度 $`\nu`$（$`e_i = s_i^2 / n_i`$）为 [[19]](https://doi.org/10.1093/biomet/34.1-2.28)：

$$
s_{\text{pool}} = \sqrt{\frac{(n_1 - 1) s_1^2 + (n_2 - 1) s_2^2}{n_1 + n_2 - 2}}, \quad d = \frac{\mu_2 - \mu_1}{s_{\text{pool}}}, \quad t = \frac{\mu_2 - \mu_1}{\sqrt{e_1 + e_2}}, \quad \nu = \frac{(e_1 + e_2)^2}{\dfrac{e_1^2}{n_1 - 1} + \dfrac{e_2^2}{n_2 - 1}}
$$

- **② 物理口径**：大样本下微小漂移也会令 $`|t| > 2.58`$（`p < 0.01`），须要求统计显著性（$`|t| > 2.58`$）与效应量（$`|d| \ge 0.20`$ 为小效应门限，$`|d| \ge 0.50`$ 为中效应强判据）双门槛同时满足。基线（`20.0 ± 5.0 ms, n=2000`）对比金丝雀（`24.5 ± 6.0 ms, n=500`）得 `Cohen's d +0.863`、`Welch t +15.48`（`df=682.2`），满足自动回滚条件。
- **③ 适用与失效边界**：重尾延迟须先做对数变换或配合非参数分位数检验，防止单个极值拉偏均值。
- **④ 复算与输出**（见 [OBS-16](./16-change-aware-triage.md)）：

```bash
$ python3 tools/arith.py cohen_d 20.0 5.0 2000 24.5 6.0 500
Cohen's d +0.863, Welch t +15.48 (df=682.2)
```

---

## 第 7 章 · 第七组：大模型流式推理遥测与可观测 FinOps 核算（`llm_stream` / `obs_roi`）

### 7.1 流式推理端到端时延、有效吞吐与 KV Cache 前缀省显存（`llm_stream`）

- **① 数学表达式**：首字响应 $`\text{TTFT}`$（`ms`）、单步解码 $`\text{TPOT}`$（`ms/token`）、输出词元数 $`N_{\text{out}} \ge 1`$、输入长度 $`N_{\text{prompt}}`$、单认识词元 KV 显存 $`B_{\text{kv}}`$（`KiB`）与前缀命中率 $`h_{\text{kv}}\%`$ 下，总耗时 $`T_{\text{e2e}}`$、生成吞吐 $`R_{\text{tok}}`$ 与省显存搬运量 $`M_{\text{saved}}`$（`MiB`）为 [[20]](https://doi.org/10.1145/3600006.3613165) [[21]](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md)：

$$
T_{\text{e2e}} = \text{TTFT} + (N_{\text{out}} - 1) \cdot \text{TPOT}, \qquad R_{\text{tok}} = \frac{1000 \, N_{\text{out}}}{T_{\text{e2e}}}, \qquad M_{\text{saved}} = \frac{N_{\text{prompt}} \cdot B_{\text{kv}}}{1024} \cdot \frac{h_{\text{kv}}\%}{100}
$$

- **② 物理口径**：`TTFT = 350 ms`、`TPOT = 18 ms`（`18 ms/token`）、输出 `201` 词元时，总耗时 `3950.0 ms`（`50.89 tok/s`）；`16,384` 提示词（`320 KiB/token`）在 `75%` 前缀命中下直接省去 `3840.0 MiB` 预填充显存读写。
- **③ 适用与失效边界**：投机解码须按单步接受词元数折算 `TPOT`；中途断流请求须单独打标以免拉低均值。
- **④ 复算与输出**（见 [OBS-19](./19-llm-inference-agent-tracing.md)）：

```bash
$ python3 tools/arith.py llm_stream 350 18 201 16384 320 75
E2E 3950.0 ms (50.89 tok/s), KV prefill saved 3840.0 MiB
```

### 7.2 零查询僵尸指标清退与可观测性税率收敛（`obs_roi`）

- **① 数学表达式**：月基础设施账单 $`U_{\text{infra}}`$、可观测账单 $`U_{\text{obs}}`$、零查询占比 $`z\%`$、清退覆盖率 $`c\%`$ 与余量降采样节省率 $`s\%`$ 下，初始税率 $`\tau_0\%`$、僵尸浪费 $`U_{\text{waste}}`$、总节省 $`U_{\text{saved}}`$ 与收敛后税率 $`\tau_1\%`$ 为 [[22]](https://grafana.com/docs/grafana-cloud/platform/cost-management-and-billing/analyze-costs/reduce-costs/metrics-costs/)：

$$
\tau_0\% = \frac{U_{\text{obs}}}{U_{\text{infra}}} \times 100\%, \quad U_{\text{waste}} = U_{\text{obs}} \frac{z\%}{100}, \quad U_{\text{saved}} = U_{\text{waste}} \frac{c\%}{100} + \left(U_{\text{obs}} - U_{\text{waste}} \frac{c\%}{100}\right)\frac{s\%}{100}, \quad \tau_1\% = \frac{U_{\text{obs}} - U_{\text{saved}}}{U_{\text{infra}}} \times 100\%
$$

- **② 物理口径**：如下图，基础设施 `$1,200,000`、可观测账单 `$180,000`（`$180,000/mo`，占 `15.00%`）时，`60%` 零查询指标浪费 `$108,000/mo`；清退其中 `80%`（省 `$86,400/mo`，余 `$93,600`）再叠 `25%` 动态降采样（省 `$23,400/mo`），月省 `$109,800`，净支出 `$70,200`，税率压回 `5.85%`。

![清退僵尸指标叠降采样，将可观测税率从 15.00% 压至 5.85%](assets/22-observability-arithmetic/fig-07.svg)

- **③ 适用与失效边界**：合规审计与灾备切换专属指标平时零查询，清退前必须经过 `30` 天打标隔离与降维观察。
- **④ 复算与输出**（见 [OBS-20](./20-observability-finops.md)）：

```bash
$ python3 tools/arith.py obs_roi 1200000 180000 60 80 25
obs tax 15.00%, zombie waste $108,000/mo, saved $109,800/mo -> new share 5.85%
```

---

## 第 8 章 · 2026 可观测性链路耗时与窗口量级速查表（从 `1.8 μs` 栈回溯到 `2.0 h` 块窗口）

下图将 2026 可观测性链路横跨 `9` 个数量级的 `10` 个关键节点折算为毫秒（`ms`）对数坐标，紧接全链路对账表：

![从 1.8 μs 内核栈回溯到 2 小时块窗口，遥测时间跨 9 个数量级](assets/22-observability-arithmetic/fig-08.svg)

| 链路关键事件 / 窗口 | 典型实测 / 算例 | 对数图 `ms` | 失配后果与边界 | 关联算式 |
|---|---|---|---|---|
| eBPF 帧指针栈回溯 | `1.8 μs`（`1800 ns`，算例假设） | `0.0018` | `99 Hz` 千核仅耗 `0.0178%`（`0.178` 核） | `profile_cpu` |
| eBPF DWARF 查表回溯 | `4.5 μs`（算例假设） | `0.0045` | 开销为帧指针的 `2.5` 倍（千核 `0.0445%`） | [OBS-14](./14-continuous-profiling-ebpf.md) |
| LLM 单步解码 `TPOT` | `18 ms`（`18 ms/token`） | `18` | 反映 HBM 显存带宽水位 | `llm_stream` |
| RingBuf 微突发吸收窗 | `200 ms` | `200` | `60,000` 事件积压需 `16.00 MiB` 环容 | `ringbuf` |
| LLM 首字响应 `TTFT` | `350 ms` | `350` | `75%` 命中省 `3840.0 MiB` 预填充 | `llm_stream` |
| PFC / 队列微突发脉宽 | `500 ms`（`0.5 s`） | `500` | `15 s` Gauge 漏检 `96.67%` | `nyquist_scrape` |
| Collector 批处理超时 | `2 s` | `2000` | `100k spans/s` 占 `286.1 MiB` | `collector_mem` |
| `201` 词流式推理总耗时 | `3950.0 ms` | `3950` | 等效吞吐 `50.89 tok/s` | `llm_stream` |
| 尾部采样等待窗 | `10 s` / `15 s` | `10000–15000` | 网关 `1430.5 MiB`；路由 `2.86 GiB` | `tail_sample` |
| 常用抓取间隔（Prometheus 全局默认 `1m`） | `15 s` | `15000` | `rate` 窗口须 `>= 60 s` 防空集 | [OBS-09](./09-promql-recording-burnrate.md) |
| `5m` 短窗止血消警耗时 | `4.28 min` | `256800` | 消除单长窗拖尾假红灯 | `burn_alert` |
| `100x` 燃烧率触发告警 | `8.64 min` | `518400` | 触发刻精准消耗 `2.00%` 预算 | `burn_alert` |
| TSDB Head 驻留窗口 | `2.0 h`（`2 小时`） | `7200000` | `150%/h` 抖动占 `5.72 GiB` | `churn` |
| `50 GiB` 本地 WAL 续航 | `0.71 h`（约 `43 min`） | `2556000` | `2.5x` 限速追平需 `0.47 h` | `wal_disk` |

---

## 第 9 章 · Runbook：可观测性容量评审与价值治理 12 条核对清单

扩容签字与季度 FinOps 审计前，按下方四维分流树调用 `tools/arith.py` 逐项核验：

![容量评审按四维硬边界拆解，用 20 项算式锁定内存与账单上限](assets/22-observability-arithmetic/fig-09.svg)

- [ ] **1. 校验延迟分桶误差**：跑 `arith.py linear_hist` 与 `ddsketch 0.01 0.001 60`。判据：SLO 处线性桶误差 `> 15%`（禁 `120.0%` 失真）切 Native Histogram 或 DDSketch（`552` 桶 / `4416 B`）。
- [ ] **2. 封堵短毛刺 Gauge 盲区**：跑 `arith.py nyquist_scrape <scr_s> <burst_s> <rst_s>`。判据：漏检率 `> 50%`（如 `96.67%`）禁靠瞬时 Gauge 告警，改用累加 Counter 或滑动峰值。
- [ ] **3. 锁定网关内存与 `GOMEMLIMIT`**：跑 `arith.py collector_mem <rate> 1500 <batch_s> <tail_s> 1.25`。判据：容器 `memory.max >= limit`（如 `2145.8 MiB`）且设 `GOMEMLIMIT = 0.80 × memory.max`。
- [ ] **4. 对齐 RingBuf `2` 的幂容量**：跑 `arith.py ringbuf <burst_s> <drain_s> 200 <B>`。判据：按 `pow2_ring_mib`（如 `16.00 MiB`）分配，并告警 `ringbuf_drops_total > 0`。
- [ ] **5. 核算本地 WAL 续航与限速比**：跑 `arith.py wal_disk <gib> <mib_s> 1 2.5`（持久队列不压缩，`comp` 取 `1`）。判据：断网续航 `> 30 min`（如 `50 GiB` 在 `20 MiB/s` 下 `0.71 h`），恢复发送限速 `2.0x–3.0x`（排空 `0.47 h`）。
- [ ] **6. 拦截高基数与序列抖动**：跑 `arith.py cardinality` 与 `churn <active> <turn_h> 2.0 3072`。判据：单指标 `> 100,000` 序列必做 Relabel 裁剪；内存按 `churn` 峰值（`4.00x` / `5.72 GiB`）乘 `1.5x` 回放余量配置。
- [ ] **7. 稳住 Gorilla 压缩并控扇出度**：跑 `arith.py gorilla` 与 `fanout <shards> 1.0 0.99`。判据：超 `2.0 B/sample` 查抓取抖动；扇出 `> 16` 分片（`64` 分片触尾 `47.44%`）启用 Shuffle Sharding 与双副本对冲读。
- [ ] **8. 配多窗燃烧率与预聚合规则**：跑 `arith.py burn_alert` 与 `recording_speedup`。判据：告警用长短窗 `AND`（`8.64 min` 触发、`4.28 min` 消警）叠最小 QPS 门禁；大盘走预聚合（加速 `2000.0x`）。
- [ ] **9. 强制日志端侧压缩与跳块索引**：跑 `arith.py log_cost` 与 `bloom_skip 10`。判据：跨区必开 Agent 侧 ZSTD（免除 `$3,000.00/mo` 明文跨区费）；点查配 `10 bits/elem` Bloom 保证 `99.18%` 跳块率。
- [ ] **10. 核验尾采样路由与拨测正交性**：跑 `arith.py tail_sample` 与 `probe_quorum 3 5 0.02 0.85`。判据：首跳按 `TraceID` 一致性路由并留 `2.86 GiB` 状态池；拨测用跨云跨网 `3-of-5` 表决（误报 `0.0078%`）。
- [ ] **11. 守住剖析开销与金丝雀双门槛**：跑 `arith.py profile_cpu` 与 `cohen_d`。判据：保留帧指针控 `99 Hz` 开销 `< 0.1%`（`0.0178%`）；回滚须同时满足 `p < 0.01`（`|Welch t| > 2.58`）与 `|Cohen's d| >= 0.20`（中效应量取 `>= 0.50`）。
- [ ] **12. 拆分 `TTFT/TPOT` 并清退僵尸税**：跑 `arith.py llm_stream` 与 `obs_roi`。判据：独立采集 `TTFT`、`TPOT` 与 KV 命中率；可观测支出占基础设施比例超出本文建议的 `4%–8%` 健康区间（如 `15.00%`；突破 `10%` 立项治理）时灰度清退零查询指标压回 `5.85%`。

---

## 延伸阅读

- 📎 [OBS-00｜索引｜SRE-Observability：地图、篇目与阅读路径](./README.md)：按四个工程维度与五阶段检索全书底层机制。
- 📎 [OBS-21｜索引｜可观测性排障 Runbook 总表与监控故障案例库](./21-observability-runbook-index.md)：黄金十分钟故障分流与监控故障案例复盘。
- 📎 [`SRE-System`](https://zyaochen.github.io/sre-system/)：CPU 流水线、M/M/1 排队、CFS 配额节流、NVMe 写放大与千卡训练 Young-Daly 存盘算术。
- 📎 [`从 0 开始 vLLM`](https://zyaochen.github.io/zero-to-vllm/)：PagedAttention 显存页表、Continuous Batching 调度与推理吞吐边界核算。

## 参考文献

[1] Charles Masson, Jee E. Rim & Homin K. Lee. DDSketch: A Fast and Fully-Mergeable Quantile Sketch (PVLDB, 2019) [https://www.vldb.org/pvldb/vol12/p2195-masson.pdf](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf)

[2] Prometheus Authors. Histograms and summaries (2024) [https://prometheus.io/docs/practices/histograms/](https://prometheus.io/docs/practices/histograms/)

[3] Claude E. Shannon. Communication in the Presence of Noise (Proc. IRE, 1949) [https://doi.org/10.1109/JRPROC.1949.232969](https://doi.org/10.1109/JRPROC.1949.232969)

[4] OpenTelemetry Authors. Configuration (Collector documentation, 2024) [https://opentelemetry.io/docs/collector/configuration/](https://opentelemetry.io/docs/collector/configuration/)

[5] Linux Kernel. BPF Ring Buffer (`BPF_MAP_TYPE_RINGBUF`) (2024) [https://docs.kernel.org/bpf/ringbuf.html](https://docs.kernel.org/bpf/ringbuf.html)

[6] OpenTelemetry Authors. Exporter Helper & Persistent Queue (2024) [https://github.com/open-telemetry/opentelemetry-collector/tree/main/exporter/exporterhelper](https://github.com/open-telemetry/opentelemetry-collector/tree/main/exporter/exporterhelper)

[7] Prometheus Authors. Storage (2024) [https://prometheus.io/docs/prometheus/latest/storage/](https://prometheus.io/docs/prometheus/latest/storage/)

[8] Tuomas Pelkonen et al. Gorilla: A Fast, Scalable, In-Memory Time Series Database (PVLDB, 2015) [https://www.vldb.org/pvldb/vol8/p1816-teller.pdf](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)

[9] Colin Adams et al. Monarch: Google's Planet-Scale In-Memory Time Series Database (PVLDB, 2020) [https://www.vldb.org/pvldb/vol13/p3181-adams.pdf](https://www.vldb.org/pvldb/vol13/p3181-adams.pdf)

[10] Jeffrey Dean & Luiz André Barroso. The Tail at Scale (CACM, 2013) [https://doi.org/10.1145/2408776.2408794](https://doi.org/10.1145/2408776.2408794)

[11] Betsy Beyer et al. The Site Reliability Workbook, Ch. 5: Alerting on SLOs (2018) [https://sre.google/workbook/alerting-on-slos/](https://sre.google/workbook/alerting-on-slos/)

[12] Prometheus Authors. Recording rules (2024) [https://prometheus.io/docs/practices/rules/](https://prometheus.io/docs/practices/rules/)

[13] Robert Schulze et al. ClickHouse: Lightning Fast Analytics (PVLDB, 2024) [https://www.vldb.org/pvldb/vol17/p3731-schulze.pdf](https://www.vldb.org/pvldb/vol17/p3731-schulze.pdf)

[14] Burton H. Bloom. Space/Time Trade-offs in Hash Coding with Allowable Errors (CACM, 1970) [https://doi.org/10.1145/362686.362692](https://doi.org/10.1145/362686.362692)

[15] Benjamin H. Sigelman et al. Dapper, a Large-Scale Distributed Systems Tracing Infrastructure (Google Technical Report, 2010) [https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/](https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/)

[16] Prometheus Authors. Blackbox exporter (GitHub repository, 2024) [https://github.com/prometheus/blackbox_exporter](https://github.com/prometheus/blackbox_exporter)

[17] Brendan Gregg. Linux perf Examples (2024) [https://www.brendangregg.com/perf.html](https://www.brendangregg.com/perf.html)

[18] Jacob Cohen. Statistical Power Analysis, 2nd Ed. (Routledge, 1988) [https://doi.org/10.4324/9780203771587](https://doi.org/10.4324/9780203771587)

[19] B. L. Welch. The Generalization of 'Student's' Problem when Several Different Population Variances are Involved. Biometrika, Vol. 34, No. 1/2 (1947) [https://doi.org/10.1093/biomet/34.1-2.28](https://doi.org/10.1093/biomet/34.1-2.28)

[20] Woosuk Kwon et al. Efficient Memory Management for Large Language Model Serving with PagedAttention (SOSP, 2023) [https://doi.org/10.1145/3600006.3613165](https://doi.org/10.1145/3600006.3613165)

[21] OpenTelemetry Authors. Semantic conventions for generative AI metrics (semantic-conventions-genai, 2026) [https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md)

[22] Grafana Labs. Reduce Grafana Cloud Metrics costs (2024) [https://grafana.com/docs/grafana-cloud/platform/cost-management-and-billing/analyze-costs/reduce-costs/metrics-costs/](https://grafana.com/docs/grafana-cloud/platform/cost-management-and-billing/analyze-costs/reduce-costs/metrics-costs/)

[23] OpenTelemetry Collector Contrib Authors. File Storage Extension (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/extension/storage/filestorage/README.md](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/extension/storage/filestorage/README.md)

[24] Brian Brazil. How much RAM does Prometheus 2.x need for cardinality and ingestion? Robust Perception (2019) [https://www.robustperception.io/how-much-ram-does-prometheus-2-x-need-for-cardinality-and-ingestion/](https://www.robustperception.io/how-much-ram-does-prometheus-2-x-need-for-cardinality-and-ingestion/)

[25] OpenTelemetry Collector Contrib Authors. Tail Sampling Processor (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md)

---

上一篇：[OBS-21｜索引｜可观测性排障 Runbook 总表与监控故障案例库](./21-observability-runbook-index.md) · [目录](./README.md)

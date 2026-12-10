# OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术

> 🎯 **这篇文档解决什么问题**：线上最危险的监控故障往往发生在采集器正常、面板全绿的时刻——`98%` 缓存命中把 `2%` 半秒锁等待稀释成 `avg = 12 ms`；跨 `10` 个实例对客户端 `Summary` 求 `avg(p99)` 把全局真实 `850 ms` 的 `P99` 抹平成 `99 ms`；`15 s` 周期拉取漏掉 `96.67%` 的 `500 ms` 微突发，且 `rate()` 窗口截断把 `4` 次报错外推成 `5.33` 次；闭环压测遇 `2,000 ms` GC 停顿主动停发，把真实 `1,010 ms` 的 `P99` 低估百倍报成 `10 ms`；经典静态 `le` 宽桶又在 `(100, 1000] ms` 内线性插值把真实 `120 ms` 的 `P99` 虚报为 `955 ms`。本文把遥测信号的四道有损变换拆到公式、源码与字节级，给出跨千实例无损合并且锁死 `1%` 相对误差的工程基线。
>
> 使用方式：排查“用户超时而大盘全绿”读第 1 章；核查 `rate()` 小数外推、重启漏计与微突发盲区读第 2 章；诊断 `histogram_quantile` 虚高跳变读第 3 章；落地 `DDSketch` 与 Native Histograms 读第 4–5 章；上线评审对照第 6 章 12 条量化 Runbook。

## 导读 · 先给结论

遥测指标是信号保真与口径的数学地基：若单机计数器、水位与时延分布在采样聚合阶段已发生代数失真，后续采集背压（`OBS-03`）、Gorilla 压缩（`OBS-06`）与多窗口燃烧率告警（`OBS-09`）只是在失真噪音上空转。五条核心结论如下：

1. **双峰时延下算术均值失明，跨实例求 `avg(p99)` 数学非法**：`98%` 快请求（`2 ms`）与 `2%` 锁等待（`502 ms`）混合时，`avg = 12 ms`、`P95 = 2 ms` [[1]](https://doi.org/10.1145/2408776.2408794) [[2]](https://sre.google/sre-book/service-level-objectives/)；分位数不满足可加性 [[4]](https://prometheus.io/docs/practices/histograms/)，`1` 个热点 Pod（`910 QPS`）配 `9` 个清闲 Pod（各 `10 QPS`）时，`avg(p99)` 会把全局真实 `850 ms` 压缩成 `99 ms`。
2. **周期拉取受制于 Nyquist 下界，`rate()` 边界外推扭曲低频计数**：`15 s` 间隔抓取 `0.5 s`（`500 ms`）微突发，命中率仅 `3.33%`、漏采率达 `96.67%`（让每个脉冲至少落 `2` 个采样点需 $`f_s \ge 4.00\text{ Hz}`$）；PromQL `rate(x[1m])` 实测跨度 `45 s`（`t=5,20,35,50 s`），向边界外推 `1.333x` [[7]](https://prometheus.io/docs/prometheus/latest/querying/functions/) [[9]](https://promlabs.com/blog/2021/01/29/how-exactly-does-promql-calculate-rates/)，容器均隔 `60 s` 崩溃时单窗 `≥2` 次重置漏算率达 `2.65%`（`60 s` 间隔下达 `26.42%`）。
3. **闭环压测存在协同遗漏（Coordinated Omission），越卡慢样本越少**：`100 req/s`（每 `10 ms` 一笔）流量遇 `2,000 ms` GC 停顿，闭环压测阻塞取消 `199` 笔请求，全窗 `9,801` 笔报 `P99 = 10 ms`；开环真实流量 `200` 笔入队等待，前 `100` 笔 `≥ 1,010 ms`，真实 `P99 = 1,010 ms`，相差百倍 [[11]](https://hdrhistogram.github.io/HdrHistogram/) [[13]](https://github.com/giltene/wrk2)。
4. **经典静态 `le` 宽桶依赖均匀分布假设，线性插值误差可达桶宽的 `95%`**：`80%` 请求 `≤ 100 ms`、`20%` 聚在 `105–120 ms`（真实 `P99 = 120 ms`）落入 `(100, 1000] ms` 宽桶时，`rank_frac = 0.95` 处线性插值虚报 `955 ms`（放大近 `8` 倍，最坏绝对误差 `855.000 ms`、相对过冲 `855.0%`）[[4]](https://prometheus.io/docs/practices/histograms/) [[7]](https://prometheus.io/docs/prometheus/latest/querying/functions/)。
5. **指数相对误差直方图兼顾 `1%` 精度、低基数与千节点可合并性**：`DDSketch` 取 $`\alpha = 1\%`$、底数 $`\gamma = (1+\alpha)/(1-\alpha) = 1.020202`$ [[14]](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf)，仅 `552` 桶（稠密存储 `4,416 B`）覆盖 `[1 ms, 60 s]`；Prometheus Native Histograms（`schema=7` 误差 `0.27%`）省去 `12–25` 条 `le` 子序列，单条复合序列跨 `1,000` Pod 无损合并 [[8]](https://prometheus.io/blog/2024/11/14/prometheus-3-0/) [[19]](https://prometheus.io/docs/specs/native_histograms/)。

![从采样外推到宽桶插值，四道算术失真吞掉毛刺](assets/01-telemetry-math-histograms/fig-01.svg)

---

## 第 1 章 · 均值假象与分位数不可平均定律

拿算术均值监控分布式服务的响应时延，等于在仪表盘上主动屏蔽小比例致命故障。正态分布只在教科书和独立热噪声里成立；真实生产系统的请求耗时普遍呈强右偏（Right-skewed）与多模态（Multimodal）特征 [[1]](https://doi.org/10.1145/2408776.2408794) [[21]](https://builder.aws.com/content/3EuxPBdIiiUhB5IK47p3O3fxhy7/instrumenting-distributed-systems-for-operational-visibility)——本地内存缓存命中只需 `1–3 ms`，穿透到后端存储加上行锁等待、页缓存回写或运行时垃圾回收停顿，耗时立刻跳变两个数量级至数百毫秒乃至数秒。

### 1.1 【示意】双峰时延分布怎样用 `avg = 12 ms` 掩盖半秒级锁竞争

把线上一个承接 `1,000 QPS` 的订单查询服务拆开算一笔精确的概率期望。日常全缓存命中且无锁竞争时，请求耗时集中在单峰区间：算术均值 `avg = 12 ms`，中位数 `P50 = 11 ms`，`P95 = 18 ms`，`P99 = 22 ms`。某次发版引入二级缓存局部失效与数据库连接池互斥锁争用后，流量裂变为典型的双峰混合分布（Bimodal Mixture Distribution）：

- **快模态（占 `98%` 流量，每秒 `980` 笔）**：命中本地内存缓存，`2 ms` 即刻返回；
- **慢模态（占 `2%` 流量，每秒 `20` 笔）**：缓存穿透后排队等待互斥锁，耗时固定为 `502 ms`。

此时计算全量请求的算术均值 $`\mu`$：

$$
\mu = 0.98 \times 2\text{ ms} + 0.02 \times 502\text{ ms} = 1.96\text{ ms} + 10.04\text{ ms} = 12.00\text{ ms}
$$

大盘上的平均耗时曲线稳稳停在 `12 ms`，与故障前的健康基线（`12 ms`）一模一样。更隐蔽的是，连 `P50`（`2 ms`）和 `P95`（`2 ms`）反而比发版前更低，唯有 `P99` 升至 `502 ms` [[2]](https://sre.google/sre-book/service-level-objectives/)。对前端一次页面渲染而言，若网关需要并行扇出调用 `5` 个此类微服务，单跳遇到 `502 ms` 慢模态的概率为 `2%`，整页至少撞上一次半秒卡顿的概率按独立事件计算高达：

$$
P(\text{至少一跳慢}) = 1 - (1 - 0.02)^5 = 1 - 0.98^5 \approx 9.61\%
$$

接近十分之一的页面加载要卡顿半秒以上 [[1]](https://doi.org/10.1145/2408776.2408794)，而只盯 `avg = 12 ms` 或 `P95` 的值班工程师看到的却是一片绿灯。Google SRE 在 SLO 一章里主张用分位数而不是均值做指标，并以 `P99`、`P99.9` 作为看最坏情况的例子 [[2]](https://sre.google/sre-book/service-level-objectives/)，根源正在于算术均值对小权重高幅值尾部模态缺乏敏感度，且无法对应真实受影响用户的比例。

![双峰时延均值掩盖超时，跨实例平均 P99 失真](assets/01-telemetry-math-histograms/fig-02.svg)

### 1.2 为什么 `avg(p99)` 与 `max(p99)` 在代数上均不构成可合并摘要

意识到均值的缺陷后，很多团队顺手在客户端启用 Prometheus `Summary` 指标（进程内维护滑动时间窗流式分位数，Go 客户端用的是 Cormode 等人的偏置分位数（CKMS）算法，与 Greenwald-Khanna [[17]](https://dl.acm.org/doi/10.1145/375663.375670) 同属秩误差草图 [[4]](https://prometheus.io/docs/practices/histograms/)，直接暴露 `http_request_duration_seconds{quantile="0.99"}`），然后在 Grafana 面板里写下全网最常见的一条错误 PromQL：

```promql
# 错误示范：对各 Pod 预计算好的 P99 再做跨实例算术平均 —— 数学上完全非法！
avg by (service) (http_request_duration_seconds{quantile="0.99"})
```

这条查询之所以荒谬，源于顺序统计量（Order Statistics）的基本代数性质 [[3]](https://www.heinrichhartmann.com/archive/quantiles.html)：分位数算子 $`Q_q(\cdot)`$ 既不满足线性可加性，也不构成幺半群（Monoid）同态。设集群有 $`M`$ 个实例，第 $`m`$ 个实例在窗口内接收的请求耗时多重集为 $`S_m`$（样本数 $`N_m = |S_m|`$），全局真实请求集合为并集 $`S = \bigsqcup_{m=1}^{M} S_m`$。一般情形下：

$$
Q_{0.99}\!\left(\bigsqcup_{m=1}^{M} S_m\right) \neq \frac{1}{M}\sum_{m=1}^{M} Q_{0.99}(S_m), \qquad Q_{0.99}\!\left(\bigsqcup_{m=1}^{M} S_m\right) \neq \frac{\sum_{m=1}^{M} N_m Q_{0.99}(S_m)}{\sum_{m=1}^{M} N_m}
$$

无论是简单算术平均、按流量 `N_m` 加权平均，还是改取 `max by (service) (...{quantile="0.99"})`，都无法从单实例分位数还原全局分位数 [[4]](https://prometheus.io/docs/practices/histograms/)：

1. **热点分片流量偏斜时，`avg(p99)` 把雪崩稀释近十倍**：对照图 2 第三行，`10` 个 Pod 总吞吐 `1,000 QPS`，其中 `1 Pod`（`Pod-0`）涌入 `910 QPS`，I/O 打满后 `P50 = 10 ms`、`P95 = 780 ms`、`P99 = 900 ms`（`12` 笔请求 `≥ 850 ms`）；其余 `9 Pod` 各承接 `10 QPS`（合计 `90 QPS`），单机 `P99 = 10 ms`。全集群 `1,000` 笔请求合并后，`avg = 82 ms`、`P50 = 10 ms`、`P95 = 780 ms`，真实全局 `P99 = 850 ms`；而面板算出的 `avg(p99) = 99 ms`（`(900 + 9 × 10) / 10 = 99 ms`），九成受损流量被清闲副本掩盖。
2. **故障实例摘流时，`max(p99)` 产生极端假警报**：若 `Pod-0` 被负载均衡熔断后每秒仅剩 `1` 笔耗时 `2,000 ms` 的探测请求，其余 `999 QPS` 均在 `15 ms` 内返回，真实全局 `P99 = 15 ms`，`max(p99)` 却持续误报 `2,000 ms`。

分布式遥测摘要若要跨 `1,000 Pod` 与跨时间窗做预聚合（Rollup），必须满足交换律与结合律的可合并性（Mergeability） [[5]](https://opentelemetry.io/docs/specs/otel/metrics/data-model/) [[14]](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf)：$`\text{Sketch}(A \sqcup B) = \text{Sketch}(A) \oplus \text{Sketch}(B)`$。客户端 `Summary` 丢弃了局部分布密度，离开单进程即不可合并；唯有保留 `_sum`/`_count` 与统一边界或统一对数映射的直方图桶计数才能无损合并。

---

## 第 2 章 · Counter 语义、PromQL 边界外推、周期漏采与协同遗漏

时序数据库每隔 `15 s` 或 `60 s` 拉取一次快照，看似简单的“周期读数 + 求差除时间”里潜伏着边界外推、双重置漏计、Nyquist 微突发失明与协同遗漏四重陷阱。

### 2.1 Counter 与 Gauge 的代数契约及 OpenMetrics `_created` 时间戳

OpenTelemetry [[5]](https://opentelemetry.io/docs/specs/otel/metrics/data-model/) 与 OpenMetrics 1.0 [[6]](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md) 将基础标量严格划分为两类：

- **单调累计量（Counter）**：如 `http_requests_total`，进程内满足 $`t_2 > t_1 \implies C(t_2) \ge C(t_1)`$，仅在重启时归零。查询引擎见 $`C(t_k) < C(t_{k-1})`$ 即判定重置并取 $`\Delta C = C(t_k)`$，可容忍单次拉取丢点。
- **瞬时状态量（Gauge）**：如 `thread_pool_queue_depth`，仅反映采样瞬间水位。把周期新增错误在内存清零后当 Gauge 暴露（Delta-in-Gauge 反模式），偶发拉取超时即永久丢数；反之误对 Gauge 调 `rate()`，每次水位回落都会被当成“崩溃重置”累加虚假高估速率 [[7]](https://prometheus.io/docs/prometheus/latest/querying/functions/)。

经典 Counter 还存在冷启动首样本前增量丢失：新 Pod 在 `t = 2 s` 启动、到 `t = 5 s` 首次被抓时 `errors_total` 已涨至 `17`，`t = 20 s` 二次抓取为 `19`，`increase()` 只能算出 `19 - 17 = 2`，开头的 `17` 次报错被吞 [[6]](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md) [[9]](https://promlabs.com/blog/2021/01/29/how-exactly-does-promql-calculate-rates/)。启用 OpenMetrics `_created` 伴生时间戳（或 OTel Start Timestamp [[5]](https://opentelemetry.io/docs/specs/otel/metrics/data-model/)）显式锚定 `t = 2 s` 时初值为 `0`，并在 Prometheus 端打开实验特性 `--enable-feature=created-timestamp-zero-ingestion` 把它注入为 `0` 值样本，才能补齐首段增量。

### 2.2 PromQL `rate()` / `increase()` 的边界线性外推与双重置漏算

在值班群里经常有人追问：“为什么 `increase(http_errors_total[1m])` 在只发生 `4` 次报错时算出了 `5.33` 这种带小数点的告警值？”打开 Prometheus 源码 `promql/functions.go` 中的 `extrapolatedRate` 实现 [[7]](https://prometheus.io/docs/prometheus/latest/querying/functions/) [[9]](https://promlabs.com/blog/2021/01/29/how-exactly-does-promql-calculate-rates/)，就能看清它的窗口截断与线性外推逻辑。

![周期抓取漏掉 96.67% 微突发，窗口截断放大计数](assets/01-telemetry-math-histograms/fig-03.svg)

对照图 3 的 `60 s`（`[0 s, 60 s]`）评估窗口：设抓取周期 $`\Delta t_s = 15\text{ s}`$，窗口内共落入 `4` 个样本，时间戳依次位于 `t=5,20,35,50 s`（首样本距窗口左端 `5 s`，末样本距窗口右端 `10 s`）。PromQL 在计算 `rate(err[1m])` 与 `increase(err[1m])` 时，只看落在窗口内的样本（Prometheus 3.0 起为左开右闭 `(0 s, 60 s]`，2.x 为闭区间）：

1. 窗口内首末样本的实测时间跨度仅为 $`T_{\text{span}} = 50\text{ s} - 5\text{ s} = 45\text{ s}`$，发生在 `[0 s, 5 s)`（`t = -10 s` 到 `t = 5 s` 之间）的跳变由于前一个样本落在窗口外而被直接截断丢弃。
2. 设 `t = 5 s` 处读数为 `100`，`t = 50 s` 处读数为 `104`（实测增量 $`\Delta v = 4`$）。由于首尾距离窗口边界的空白（左端 `5 s`、右端 `10 s`）均未超过抓取平均间隔的 `1.1` 倍（$`1.1 \times 15\text{ s} = 16.5\text{ s}`$），PromQL 默认该速率在整个 `60 s` 窗口内恒定，把 `45 s` 的增量按比例线性外推至全窗口 `60 s`：

$$
\text{increase}(\text{err}[1\text{m}]) = \Delta v \times \frac{T_{\text{window}}}{T_{\text{span}}} = 4 \times \frac{60\text{ s}}{45\text{ s}} = 4 \times 1.333\overline{3} \approx 5.33
$$

这就是图 3 左外推 `5 s`、右外推 `10 s`、总放大 `1.333x`（`1.33x`）的来源 [[9]](https://promlabs.com/blog/2021/01/29/how-exactly-does-promql-calculate-rates/)。若窗口缩窄为 `rate(err[20s])`，单次抓取抖动使样本剩 `1` 个就会吐出空值熄灭告警（`OBS-09` `4 × scrape_interval` 铁律）。此外，若进程在单个抓取间隔 $`\Delta t_s`$ 内崩溃重置 `≥ 2` 次（如图 3 `21–34 s` 处 `50 → 崩 → 30 → 崩 → 40`），中间那轮 `30` 次报错便彻底蒸发。设重启服从均隔 $`\tau_r`$ 的泊松过程（期望重置数 $`\mu = \Delta t_s / \tau_r`$），单窗双重置漏算概率为：

$$
P(N_{\text{reset}} \ge 2) = 1 - e^{-\mu}(1 + \mu), \qquad \mu = \frac{\Delta t_s}{\tau_r}
$$

用 `tools/arith.py nyquist_scrape` 复算容器平均 `60 s` 重启一次（$`\tau_r = 60\text{ s}`$）下的表现：

```bash
$ python3 tools/arith.py nyquist_scrape 15 0.5 60
detect 3.33%, miss 96.67%, Nyquist >= 4.00 Hz, >=2 resets/scrape 2.65%

$ python3 tools/arith.py nyquist_scrape 60 0.5 60
detect 0.83%, miss 99.17%, Nyquist >= 4.00 Hz, >=2 resets/scrape 26.42%
```

`15 s` 抓取下双重置漏算率为 `2.65%`，拉长至 `60 s` 后升至 `26.42%`。失败信号的投递通道本身也会静默丢失：2017 年 GitLab 数据库事故前，`pg_dump` 备份 cron 因版本不匹配（9.2 对 9.6）一直报错，出错通知邮件却因未做 DMARC 签名被收件端拒收，直到出事才发现备份一直在失败 [[22]](https://about.gitlab.com/blog/postmortem-of-database-outage-of-january-31/)。生命周期短于 `4 × scrape_interval` 的任务应改走事件流或聚合网关主动刷盘（`OBS-03`）。

### 2.3 Nyquist 采样定理与亚秒微突发（Microburst）漏采算术

`nyquist_scrape` 前半段揭示了瞬时 Gauge 盲区：发送队列打满、协程阻塞或 RoCEv2 PFC 暂停帧（`OBS-18`）常表现为持续 $`w = 0.5\text{ s}`$（`500 ms`）的微突发。均匀周期拉取命中脉冲的概率仅为 $`P_{\text{detect}} = w / \Delta t_s`$：$`\Delta t_s = 15\text{ s}`$ 时命中率仅 `3.33%`、漏采率达 `96.67%`（图 3 `27–28 s` 泳道）；$`\Delta t_s = 60\text{ s}`$ 时命中率 `0.83%`、漏采率达 `99.17%`。Nyquist-Shannon 采样定理 [[10]](https://ieeexplore.ieee.org/document/1697831) 针对带限信号，矩形脉冲不带限，任何有限采样率都谈不上严格无混叠；工程上要让每个宽 $`w`$ 的脉冲至少落进 `2` 个采样点（只求采到一次，间隔 ≤ $`w`$ 即可），需满足：

$$
f_s \ge f_{\text{Nyquist}} = \frac{2}{w}
$$

捕获 `0.5 s` 微突发需采样率 `≥ 4.00 Hz`（每 `250 ms` 一次）。全集群切 `250 ms` 拉取会打爆 TSDB，正确做法是在进程或 eBPF 探针内维护窗口高水位（`max_over_scrape`）或阻塞纳秒 Counter。

### 2.4 Coordinated Omission：闭环压测与被动探针如何把百倍排队延迟抹平

发压与拨测端的隐形杀手是 Gil Tene 提出的协同遗漏（Coordinated Omission） [[13]](https://github.com/giltene/wrk2)：当服务端卡顿时，同步等待响应的客户端自动少发请求，替故障系统掩盖排队雪崩。

![闭环压测协同漏记排队请求，真实 P99 被低估百倍](assets/01-telemetry-math-histograms/fig-04.svg)

对照图 4 复算 `100 s` 实验：计划速率 `100 req/s`（每 `10 ms` 一笔，共 `10,000` 笔），常态耗时 `10 ms`；`t = 50.00 s` 发生一次 `2,000 ms` STW GC 停顿至 `t = 52.00 s`：

1. **闭环压测器（等响应再发下一笔）**：正常 `98 s` 完成 `9,800` 笔 `10 ms` 请求；`t=50.00 s` 发出第 `5,001` 笔撞上 `2,000 ms` 冻结至 `t=52.00 s` 返回（记 `1` 笔 `2,000 ms`），阻塞期间本该发出的 `199` 笔被静默取消。全窗 `9,801` 笔样本报出 `P99 = 10 ms`（`2,000 ms` 仅占 `0.0102%`）。
2. **开环真实流量（固定每 `10 ms` 到达）**：`t=50.00..51.99 s` 内 `200` 笔请求照常涌入排队，耗时自 `2,000 ms` 递减至 `10 ms`（含处理时延前 `100` 笔均 `≥ 1,010 ms`）。全窗 `10,000` 笔排序后，真实 `P99 = 1,010 ms`，被闭环压测低估 `101` 倍。

压测与拨测需采用开环调度（如 `wrk2 -R` [[13]](https://github.com/giltene/wrk2) 或 `HdrHistogram` 预期发包间隔补偿 [[12]](https://github.com/HdrHistogram/HdrHistogram)），防止超时阻塞把探针分母缩水（`OBS-13`）。

---

## 第 3 章 · 经典 Prometheus `le` 静态直方图与宽桶线性插值灾难

既然客户端预计算 `Summary` 无法跨实例合并，Prometheus 生态过去十年的标准答案一直是经典累积直方图（Classic Cumulative Histogram）[[4]](https://prometheus.io/docs/practices/histograms/)：在埋点初始化时硬编码一组单调递增的上界阈值 $`b_1 < b_2 < \dots < b_K < +\infty`$，为每个桶生成一条带 `le="<上界>"` 标签的独立 Counter 时间线，外加 `_sum` 与 `_count` 两条汇总序列。这种设计保住了跨实例可加性——对 `1,000` 个 Pod 只需按相同 `le` 标签做 `sum by (le)` 即可合并累计分布——但它的精度死穴恰恰埋在查询端求分位数时的桶内均匀分布线性插值假设里。

### 3.1 `histogram_quantile` 的线性插值公式与最坏误差上界

打开 Prometheus 查询引擎 `promql/quantile.go` 的 `bucketQuantile` 实现 [[7]](https://prometheus.io/docs/prometheus/latest/querying/functions/)：执行 `histogram_quantile(q, sum by (le) (rate(http_request_duration_ms_bucket[5m])))` 时，引擎读取总速率 $`N = C(+\infty)`$，定位分位点 $`R = q \cdot N`$ 首次跨过的累积桶 $`k`$（$`C(b_{k-1}) < R \le C(b_k)`$）。由于引擎不知道区间 $`(b_{k-1}, b_k]`$ 内样本的真实形态，只能硬性假设样本在桶宽 $`W_k = b_k - b_{k-1}`$ 上均匀分布，按桶内分位比例 $`f`$（`rank_frac`）做一阶线性插值：

$$
f = \frac{q \cdot N - C(b_{k-1})}{C(b_k) - C(b_{k-1})} \in [0, 1], \qquad \hat{Q}_q = b_{k-1} + f \cdot (b_k - b_{k-1})
$$

因桶内真实样本既可能紧贴左界 $`b_{k-1}^+`$ 也可能紧贴右界 $`b_k`$，线性估值 $`\hat{Q}_q`$ 的最坏绝对误差 $`E_{\text{abs}}`$ 与相对下界过冲率 $`E_{\text{rel}}`$ 为：

$$
E_{\text{abs}} = \max\!\big(f \cdot W_k,\; (1 - f) \cdot W_k\big), \qquad E_{\text{rel}} = \frac{\hat{Q}_q - b_{k-1}}{b_{k-1}} = f \cdot \frac{b_k - b_{k-1}}{b_{k-1}}
$$

落在桶中点（$`f = 0.50`$，`50%`）时最坏误差达半桶宽 $`0.5 W_k`$；而求 `P99`（$`q = 0.99`$）时，只要该桶恰好封顶（$`C(b_k) = N`$），$`f`$ 常贴近 `0.90–0.99`，线性估值会被强行吸向宽桶右上界 $`b_k`$。

### 3.2 【示意】算清 `(100, 1000] ms` 宽桶灾难：真实 `120 ms` 怎样变成 `955 ms`

不少团队为控基数（`OBS-07`）按十倍量级配静态桶 `le = [10, 100, 1000, 10000] ms`。复算一个常见微服务场景：`80%` 请求命中热缓存且 `≤ 100 ms`（`le="100"` 累计占比 `80%`）；`20%` 请求回源 SSD 数据库，耗时集中在 `105–120 ms`（真实线上 `P99 = 120 ms`），全部落入 `(100, 1000] ms` 宽桶（`le="1000"` 累计占比 `100%`）。

![宽桶线性插值把真实 120 ms 的 P99 误报为 955 ms](assets/01-telemetry-math-histograms/fig-05.svg)

现在值班大盘执行 `histogram_quantile(0.99, ...)`：引擎发现 `80% < 99% <= 100%`，锁定目标桶为 `(100, 1000] ms`，算出桶内分位比例：

$$
\text{rank\_frac} = \frac{0.99 - 0.80}{1.00 - 0.80} = \frac{0.19}{0.20} = 0.95
$$

直接调用 `tools/arith.py linear_hist` 核验 `(100, 1000] ms` 宽桶在 `rank_frac=0.95` 与桶内中点 `50%`（`0.50`）以及默认 SDK 秒级桶 `(1.0, 2.5] s` 下的估值表现：

```bash
$ python3 tools/arith.py linear_hist 100 1000 0.95
linear estimate 955.000, worst abs error 855.000, max rel overshoot 855.0%

$ python3 tools/arith.py linear_hist 100 1000 0.50
linear estimate 550.000, worst abs error 450.000, max rel overshoot 450.0%

$ python3 tools/arith.py linear_hist 1.0 2.5 0.8
linear estimate 2.200, worst abs error 1.200, max rel overshoot 120.0%
```

结果一目了然（图 5）：

1. 真实回源请求在 `120 ms` 已全部返回，`histogram_quantile(0.99)` 却虚报 `955 ms`（放大近 `8` 倍）；桶内中点（`50%`）也虚报 `550 ms`（最大误差 `450 ms`）；`rank_frac=0.95` 下最坏绝对误差达 `855.000 ms`、相对下界过冲 `855.0%`。
2. 即便采用 Go 客户端 `DefBuckets` 的 `11` 档默认边界（`0.005`–`10 s`），`95%` 请求 `≤ 1.0 s`、`5%` 落在 `1.05 s` 进入 `(1.0, 2.5] s` 桶（`rank_frac = 0.80`）时，`P99` 仍虚报 `2.200 s`（绝对误差 `1.200 s`、过冲 `120.0%`）。
3. **缓存变好反而改善表观延迟的插值伪影**：后端耗时仍为 `120 ms` 时，若缓存命中率升至 `98%`（`rank_frac = 0.50`），面板 `P99` 骤降至 `550 ms`；命中率再升到 `98.9%`（`rank_frac = 0.091`）又降到 `182 ms`；命中率回落到 `89%`（`rank_frac = 0.909`）则跳回 `918 ms`，全是宽桶比例漂移伪影。

### 3.3 经典 `le` 直方图的另外三笔工程硬伤

静态 `le` 分桶在大规模集群还有三处硬伤 [[4]](https://prometheus.io/docs/practices/histograms/) [[8]](https://prometheus.io/blog/2024/11/14/prometheus-3-0/)：一是 `+Inf` 桶溢出截断，超时落入 `le="+Inf"` 时 PromQL 强制封顶返回最高有限桶 `b_K`（如 `10 s`）[[7]](https://prometheus.io/docs/prometheus/latest/querying/functions/)，把 `60 s` 雪崩画成 `10 s` 水平线；二是基数乘法膨胀，`200,000` 条基础标签组合挂 `20` 个 `le` 桶后膨胀 `23` 倍至 `4,600,000` 条（见 `OBS-07`）；三是改桶断基线，滚动发版增删 `le` 边界会导致新老 Pod 标签集失配，灰度期 `sum by (le)` 直接算崩。

---

## 第 4 章 · 对数相对误差直方图：`DDSketch` 与 `HdrHistogram` 算术

延迟监控真正需要的是全量程一致的相对误差（Relative Error）：真实 `P99 = 2 ms` 时误差须压在 `±0.02 ms`（`1%`）内；真实 `P99 = 30 s` 时 `±300 ms`（同样 `1%`）已足够定界。唯有让桶宽随数值按比例 $`\gamma`$ 指数增长（对数分桶），才能用几百个桶覆盖微秒至小时量程。

### 4.1 VLDB 2019 `DDSketch`：如何严格证明全分位数 `≤ α` 相对误差

Greenwald-Khanna [[17]](https://dl.acm.org/doi/10.1145/375663.375670) 等秩误差草图仅保证返回 `P98..P100` 区间内的值，重尾分布下幅度误差可差百倍；启发式聚类 `t-Digest` [[16]](https://arxiv.org/abs/1902.04023) 合并结果依赖输入顺序，对双峰内部阶跃无最坏值相对误差硬上界 [[14]](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf)。Masson 等人在 VLDB 2019 提出的 Datadog `DDSketch` [[14]](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf) [[15]](https://www.datadoghq.com/blog/engineering/computing-accurate-percentiles-with-ddsketch/) 给定目标相对误差 $`\alpha \in (0, 1)`$（默认 $`\alpha = 0.01`$ 即 `1%`），构造底数 $`\gamma`$ 与对数桶索引 $`i`$：

$$
\gamma = \frac{1 + \alpha}{1 - \alpha}, \qquad i = \lceil \log_\gamma(x) \rceil \iff x \in (\gamma^{i-1},\; \gamma^i]
$$

求任意分位数 $`q`$ 时，累加桶计数定位首次跨过 $`q \cdot N`$ 的目标桶 $`i^*`$，输出调和中点估值：

$$
\hat{x}_{i^*} = \frac{2 \gamma^{i^*}}{\gamma + 1} = \gamma^{i^*} (1 - \alpha) = \gamma^{i^*-1} (1 + \alpha)
$$

对任意真实值 $`x \in (\gamma^{i^*-1}, \gamma^{i^*}]`$，左界处相对误差 $`< \frac{\gamma^{i^*-1}(1+\alpha) - \gamma^{i^*-1}}{\gamma^{i^*-1}} = \alpha`$，右界处相对误差 $`= \frac{\gamma^{i^*} - \gamma^{i^*}(1-\alpha)}{\gamma^{i^*}} = \alpha`$。无论单峰、双峰还是重尾分布，任意分位数估值相对误差恒定 `≤ α` [[14]](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf)。例如图 5 中真实 `P99 = 120 ms` 时，`DDSketch (α=1%)` 按毫秒映射估值约 `120.3 ms`（误差上界 `±1%`，即 `118.8–121.2 ms`），终结了 `955 ms` 的宽桶误报。

![DDSketch 对数分桶用 552 桶锁死全量程 1% 相对误差](assets/01-telemetry-math-histograms/fig-06.svg)

### 4.2 算清对数桶数与内存字节开销：为什么 `4.3 KiB` 就能管住六万倍量程

按固定 `1%` 步长切分会不会产生天量桶数撑爆内存？对数函数的威力正在于将乘法量程压缩为加法桶数。在区间 $`[x_{\min}, x_{\max}]`$ 上所需的总桶数 $`B`$ 及每个桶采用 `8 B`（`uint64` / `float64`）稠密连续数组存储时的内存体积为：

$$
B = \left\lceil \frac{\ln(x_{\max} / x_{\min})}{\ln \gamma} \right\rceil + 1, \qquad \text{Bytes}_{\text{dense}} = 8 \times B
$$

调用 `tools/arith.py ddsketch` 复算四组典型工程参数：

```bash
# 1. 标准微服务时延：[1 ms, 60 s]（60,000 倍跨度），α = 1%
$ python3 tools/arith.py ddsketch 0.01 0.001 60
gamma 1.020202, buckets 552, dense store 4416 B

# 2. 全栈微秒至小时：[1 μs, 3600 s]（3.6 × 10^9 倍跨度，超 9 个数量级！），α = 1%
$ python3 tools/arith.py ddsketch 0.01 0.000001 3600
gamma 1.020202, buckets 1102, dense store 8816 B

# 3. 宽松监控精度：α = 2%，[1 ms, 60 s]
$ python3 tools/arith.py ddsketch 0.02 0.001 60
gamma 1.040816, buckets 277, dense store 2216 B

# 4. 高精度金融结算时延：α = 0.5%，[1 ms, 60 s]
$ python3 tools/arith.py ddsketch 0.005 0.001 60
gamma 1.010050, buckets 1102, dense store 8816 B
```

核对图 6 数字：`α = 1%`（`γ=(1+α)/(1-α)=1.020202`）下，覆盖 `1 ms – 10 ms` 快路径至 `100 ms – 60 s` 慢请求的 `[1 ms, 60 s]` 全区间仅需 `552` 个对数桶、稠密数组占 `4,416 B`；扩至 `[1 μs, 3600 s]`（跨 `36` 亿倍）也仅需 `1,102` 桶、`8,816 B`。工程实现 [[14]](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf) [[15]](https://www.datadoghq.com/blog/engineering/computing-accurate-percentiles-with-ddsketch/) 可以只保留非零桶的稀疏存储，并设桶上限（论文实验用 `2048`）在超限时合并最小值一端的低位桶，保住高分位精度（此时低分位可能不再满足 `α` 保证）。

![指数分桶全程守住 1% 误差，经典宽桶过冲达 855%](assets/01-telemetry-math-histograms/fig-07.svg)

图 7 对比了 `10 ms`、`25 ms`、`100⁺ ms`（刚超过 `100 ms`）、`250 ms`、`500 ms`、`1000 ms` 六处真实 `P99` 下的最坏相对误差：十倍宽桶 `le=[10,100,1000] ms`（`rank=0.95`）仅在 `10 ms` 与 `1000 ms` 桶界处为 `0.0%`，在 `25 ms` 与 `250 ms` 处升至 `282.0%`，`500 ms` 处为 `91.0%`，真实值刚超过 `100 ms`（贴近桶下界）处过冲趋近 `855.0%`（真实 `105 ms` 时为 `809.5%`）；而 `DDSketch (α=1%, γ=1.020202)` 与 `Native Histogram (schema=7)` 全程紧贴 `1.0%` 与 `0.27%`。

### 4.3 `HdrHistogram`：二进制科学计数法混合分桶与零分配压测记录

单机微基准压测与低延迟网关常采用 `HdrHistogram` [[12]](https://github.com/HdrHistogram/HdrHistogram)：外层按 `2` 的幂次对数步进，内层用高位比特做线性子桶，保留 `3` 位有效数字时相对精度优于 `0.1%`。依靠单条硬件前导零指令 `CLZ`/`LZCNT` 与位移寻址，记录单笔耗时仅需 `3–6 ns` 且零堆内存分配，但预分配一维数组占数十 KiB，适合压测端与进程内高频汇总；百万序列级 TSDB 传输存储则优先选稀疏编码的指数直方图。

---

## 第 5 章 · 跨千实例无损合并：OTel Exponential 与 Prometheus Native Histograms

如果 `DDSketch` 的任意实数底 $`\gamma = 1.020202`$ 已经解决了单序列精度问题，为什么 OpenTelemetry 与 Prometheus 在制定下一代开放标准时，不直接照搬 $`\gamma = (1+\alpha)/(1-\alpha)`$，而是共同选择了以 `2` 的分数次幂 $`2^{2^{-s}}`$ 为底数的二进制指数分桶方案 [[8]](https://prometheus.io/blog/2024/11/14/prometheus-3-0/) [[18]](https://opentelemetry.io/docs/specs/otel/metrics/data-model/#exponentialhistogram) [[19]](https://prometheus.io/docs/specs/native_histograms/)？答案只有六个字：异构精度合并。

### 5.1 为什么底数 $`\text{base} = 2^{2^{-s}}`$ 能让不同精度的实例无损对齐

设想一个真实的微服务集群：`Pod-A` 配置了高精度直方图，而 `Pod-B` 因为接口延迟方差极大触发了桶数量保护、自动降低了分桶分辨率。如果底数是任意浮点数（如 `1.020202` 与 `1.040816`），两套桶的边界在实数轴上参差交错、互不整除，合并时只能再次做有损重插值。

OpenTelemetry Exponential Histogram（`scale` 参数 $`s`$）[[18]](https://opentelemetry.io/docs/specs/otel/metrics/data-model/#exponentialhistogram) 与 Prometheus Native Histograms（`schema` 参数 $`s \in [-4, 8]`$）[[19]](https://prometheus.io/docs/specs/native_histograms/) 彻底统一了底层数学公式——定义指数底数为：

$$
\text{base}(s) = 2^{2^{-s}}
$$

Prometheus 第 $`i`$ 个正数桶覆盖左开右闭区间 $`\big(\text{base}(s)^{i-1},\; \text{base}(s)^i\big]`$（OTel 桶号比它小 `1`：第 $`i`$ 桶为 $`\big(\text{base}(s)^{i},\; \text{base}(s)^{i+1}\big]`$，边界相同）（外加独立的零值桶 `zero_bucket` 容纳 `|x| <= zero_threshold` 的零耗时观测）。观察当分辨率阶数从 $`s`$ 降一阶到 $`s - 1`$ 时会发生什么：

$$
\text{base}(s - 1) = 2^{2^{-(s-1)}} = 2^{2 \cdot 2^{-s}} = \big(2^{2^{-s}}\big)^2 = \big(\text{base}(s)\big)^2
$$

**低一阶的每一个桶边界，严丝合缝地等于高一阶相邻两个桶的精确并集。**

$$
\big(\text{base}(s)^{2k-2},\; \text{base}(s)^{2k-1}\big] \;\sqcup\; \big(\text{base}(s)^{2k-1},\; \text{base}(s)^{2k}\big] = \big(\text{base}(s-1)^{k-1},\; \text{base}(s-1)^k\big]
$$

这条恒等式带来三项核心收益 [[8]](https://prometheus.io/blog/2024/11/14/prometheus-3-0/) [[19]](https://prometheus.io/docs/specs/native_histograms/)：

1. **单实例超限成对无损降阶**：OTel SDK 默认 `MaxScale = 20`、`MaxSize = 160`，Prometheus 接收时把高于 `8` 的 scale 降到 `schema = 8`（每翻倍 `256` 桶，误差 `0.135%`），桶上限常设为 `160` 桶。一旦跨度超限，相邻奇偶桶两两相加原地降为 `schema = 7`（每翻倍 `128` 桶，相对误差 `0.27%`），桶数折半且零丢数、零重插值。
2. **跨 `1,000 Pod` 异构 schema 精确合并**：`990` 个 `s=7` 实例与 `10` 个 `s=5`（误差 `1.08%`）实例汇聚时，引擎自动将前者每 `4` 桶求和对齐到 `s=5` 后同桶相加，满足交换律与结合律。
3. **单条复合序列省掉 `90%+` 基数**：整张直方图只占 `1` 条复合序列（消灭 `12–25` 条 `le` 子序列），用稀疏区间 `Span{offset, length}` 加二阶差分存储 [[19]](https://prometheus.io/docs/specs/native_histograms/) [[20]](https://grafana.com/docs/mimir/latest/configure/configure-native-histograms-ingestion/)，Grafana Mimir 也可按租户限制每个样本的桶数（文档建议 `160`，与 OTel SDK 默认一致）[[20]](https://grafana.com/docs/mimir/latest/configure/configure-native-histograms-ingestion/)。

![指数直方图兼顾 1% 精度与跨千实例无损合并](assets/01-telemetry-math-histograms/fig-08.svg)

对照图 8：客户端 `Summary`（`4–6` 条子序列）不可跨 `1,000 Pod` 合并（`avg(p99)` 非法）；Classic 线性桶（`12–25` 条子序列）宽桶误差达 `855%`；新建集群 SLO 默认首选 `2^(2^-s)` 指数直方图（`1` 条复合序列，`s=7` 误差 `0.27%`，全程 `≤1%`）。

### 5.2 生产落地配置：OTel SDK 指数桶视图、Prometheus 抓取与新语法查询

把数学原理落成可直接上线的三段生产配置。第一段是在业务应用的 OpenTelemetry SDK（或 Collector View） 中将默认显式线性桶 `ExplicitBucketHistogram` 切换为 `Base2ExponentialBucketHistogram` [[5]](https://opentelemetry.io/docs/specs/otel/metrics/data-model/) [[18]](https://opentelemetry.io/docs/specs/otel/metrics/data-model/#exponentialhistogram)：

```yaml
# otel-sdk-views.yaml：将全量 HTTP/RPC 服务端耗时切换为二进制指数直方图
meter_provider:
  views:
    - selector:
        instrument_type: histogram
        instrument_name: "http.server.request.duration*"
      stream:
        aggregation:
          base2_exponential_bucket_histogram:
            max_size: 160     # 单序列最多保留 160 个活跃桶，超限自动成对降阶
            max_scale: 7      # 初始最高 schema=7（相对误差上界约 0.27%，优于 1%）
            record_min_max: true
```

第二段是在 Prometheus（`v2.40–v3.7` 需启动标志 `--enable-feature=native-histograms`，`v3.8+` 改在配置中启用 `scrape_native_histograms: true`）与 Grafana Mimir 采集端开启 Native Histograms 协议协商与桶上限防护 [[8]](https://prometheus.io/blog/2024/11/14/prometheus-3-0/) [[19]](https://prometheus.io/docs/specs/native_histograms/) [[20]](https://grafana.com/docs/mimir/latest/configure/configure-native-histograms-ingestion/)（迁移过渡期可短暂保留经典 `le` 桶双写验证，验收一致后关闭经典桶）：

```yaml
# prometheus.yml（v2.40–v3.7 启动需带 --enable-feature=native-histograms；v3.8+ 稳定版用 scrape_native_histograms: true）
global:
  scrape_interval: 15s
  scrape_protocols:
    - PrometheusProto          # Native Histogram 依赖 Protobuf 抓取协议或 OTLP 直写
    - OpenMetricsText1.0.0
    - PrometheusText0.0.4

scrape_configs:
  - job_name: "order-gateway"
    scrape_native_histograms: true               # Prometheus v3.8+ 稳定版开关（v2.x–v3.7 靠启动 feature flag）
    always_scrape_classic_histograms: false      # v3.x 验收后停采静态 le 桶（v2.x 对应 scrape_classic_histograms: false）
    native_histogram_bucket_limit: 160           # 采集侧强护栏：单直方图超 160 桶自动降阶保护 TSDB
    native_histogram_min_bucket_factor: 1.005    # 限制最小底数比例，防止异常指标占满高精度桶
```

第三段是 PromQL Native Histogram 查询语法 [[7]](https://prometheus.io/docs/prometheus/latest/querying/functions/) [[19]](https://prometheus.io/docs/specs/native_histograms/)——注意查询中彻底告别了 `_bucket` 后缀与 `by (le)` 分组，指数桶在求分位数时内部采用指数感知插值而非粗糙宽桶线性插值：

```promql
# 1. 计算跨 1,000 Pod 聚合后的全局 P99 时延（零 le 标签，同指标名直存复合直方图）
histogram_quantile(
  0.99,
  sum by (service, route) (rate(http_server_request_duration_seconds[5m]))
)

# 2. 直接反查“耗时 ≤ 200 ms 的请求占比”用作基于时延水线的可用性 SLI（无需刚好配过 le="0.2" 桶！）
histogram_fraction(
  0, 0.200,
  sum by (service) (rate(http_server_request_duration_seconds[5m]))
)

# 3. 从复合直方图提取精确全局算术平均耗时（作为容量吞吐辅助指标，绝不替代 P99）
sum by (service) (rate(http_server_request_duration_seconds_sum[5m])) # 若为 Native Histogram：
# 直接使用 histogram_sum(sum by (service) (rate(http_server_request_duration_seconds[5m])))
# 除以 histogram_count(sum by (service) (rate(http_server_request_duration_seconds[5m])))
```

![按单调性、可合并性与精度分流遥测指标原语](assets/01-telemetry-math-histograms/fig-09.svg)

顺着图 9 的四步决策树收束全篇选型：累计事件一律用单调 `Counter` 并带齐创建时间戳，短于 `4` 倍抓取间隔的任务改走事件推送；瞬时状态用 `Gauge`，对亚秒微突发需在进程或内核态附加窗口高水位或 `≥4 Hz` 高频采集；任何需要跨实例合并的 SLO 时延分布优先转向指数直方图（`Native Histogram` / `DDSketch`），并在压测与拨测侧采用开环调度消除协同遗漏。

---

## 第 6 章 · Runbook：遥测信号保真、计数器外推与直方图精度巡检清单

新服务接入或季度 SLO 口径审计时，按顺序执行以下 12 项量化检查：

- [ ] **1. 清零跨实例对预计算分位数求平均/极值的查询**：执行 `rg -n '(avg|sum|min|max)\s*(by|without)?\s*\([^)]*\)\s*\(?[a-zA-Z0-9_:]+\{[^}]*quantile=' dashboards/ rules/`；阈值 `= 0`；跨 Pod 延迟 SLO 一律废除 `Summary`，改用直方图按桶合并后调 `histogram_quantile`。
- [ ] **2. 淘汰仅看算术均值 `avg` 的延迟告警**：核查核心链路 L0/L1 面板与 Pager 规则；缺失 `P99` 的在线接口占比 `= 0%`；统一配齐 `P50`、`P99` 与 `histogram_fraction` 超时占比。
- [ ] **3. 拦截对 `Gauge` 调 `rate()` 及内存清零反模式**：比对指标元数据 `TYPE == gauge` 却用于 `rate(/increase(/irate(` 的规则；阈值 `= 0`；累计事件一律改为进程内单调 `Counter`。
- [ ] **4. 开启 `_created` / Start Timestamp 补齐冷启动首增**：执行 `curl -sH 'Accept: application/openmetrics-text; version=1.0.0' http://localhost:9090/metrics | grep '_created'`；低频错误计数器携带率 `= 100%`，消除扩容首窗 `15 s` 漏计。
- [ ] **5. 校验 PromQL `rate()` 窗口宽度 `>= 4 × scrape_interval`**：扫描小于 `60 s`（`15 s` 抓取下）的 `rate()` 窗口；违规数 `= 0`，防止单次抓取抖动剩单样本吐空值（见 `OBS-09`）。
- [ ] **6. 核算短命进程与崩溃循环的双重置吞数率**：由 `changes(process_start_time_seconds[15m])` 算均隔 $`\tau_r`$ 并跑 `python3 tools/arith.py nyquist_scrape <scrape_s> 0.5 <mean_reset_s>`；要求单窗 `≥2` 次重置概率 `< 1.0%`（存活时长 `>= 10 × scrape_interval`），短命任务改走 OTLP 事件直推。
- [ ] **7. 补齐亚秒微突发的 Nyquist 采样盲区**：对 `0.5 s` 级队列/PFC 微突发（`15 s` 拉取漏采 `96.67%`），切勿单靠瞬时 Gauge 判绿；进程或 eBPF 内增设 `max_over_scrape` 高水位或阻塞时长 `Counter`，诊断期启用 `>= 4.00 Hz` 采样。
- [ ] **8. 压测与拨测强制开环（Open-Loop）调度**：审查压测脚本与拨测器；同步阻塞闭环发压占比 `= 0%`；统一采用 `wrk2 -R` 或 `HdrHistogram` 预期发包间隔补偿。
- [ ] **9. 审计存量经典 `le` 直方图宽桶误差**：用 `python3 tools/arith.py linear_hist <low> <high> <rank_frac>` 核算 SLO 桶误差；SLO 附近相邻桶比值 `high / low <= 1.25`，清退 `(100, 1000] ms`（过冲 `855.0%`）等十倍宽桶。
- [ ] **10. 监控最高有限桶溢出（`+Inf` 饱和截断）**：校验 `(_bucket{le="+Inf"} - _bucket{le="<max>"}) / _count`；溢出占比 `< 0.1%`（算 `P99` 须严格 `< 1%`），超标立即扩桶或切指数直方图。
- [ ] **11. 核心服务切换指数直方图（Native Histogram / DDSketch）**：启用 OTel `base2_exponential_bucket_histogram`（`max_scale: 7`、`max_size: 160`）或 `DDSketch`（`α = 0.01`，`552` 桶 / `4,416 B`）；相对误差 `<= 1.0%`（`s=7` 约 `0.27%`），验收后置 `always_scrape_classic_histograms: false`（`v2.x` 为 `scrape_classic_histograms: false`）。
- [ ] **12. 锁定采集侧 Native Histogram 桶上限防内存膨胀**：核查 Prometheus / Mimir 采集 Job 配置；强制 `native_histogram_bucket_limit <= 160`，确保异常跨度自动按 `2` 的幂次成对降阶。

---

## 延伸阅读

1. **想打通进程内指标与分布式链路追踪上下文，解决异步线程池、协程与消息队列断链** → 紧接下一篇 `OBS-02`（OpenTelemetry 埋点与上下文传播：W3C TraceContext、异步跨线程断链、有界队列与零侵入自动注入）。
2. **想算清经典直方图 `le` 标签乘上动态业务维度怎样爆掉 TSDB Head 内存，以及 Gorilla 引擎如何压缩复合直方图** → 跳读 `OBS-06`（时序引擎内部解剖）与 `OBS-07`（高基数内存爆炸与限流护栏）。
3. **想把本文校准后的计数器与指数直方图接入多窗口多燃烧率（Multi-window Multi-burn-rate）SLO 告警与分层预聚合** → 参看 `OBS-09`（时序查询算术与慢查询治理）以及 `OBS-15`（用 Exemplar 从直方图分位数毛刺一跳钻进慢 Trace）。
4. **想一键复算全书七组可观测性工程算术公式并对照标准库源码** → 翻阅 `OBS-22`（可观测性算术速查：七组公式、适用条件与复算脚本）；关于 SLO 错误预算治理制度与事故分级响应流程，详见兄弟书 [`SRE-RunBook`](https://zyaochen.github.io/sre-runbook/)。

## 参考文献

[1] Jeffrey Dean, Luiz André Barroso. *The Tail at Scale*, Communications of the ACM 56(2) (2013) [https://doi.org/10.1145/2408776.2408794](https://doi.org/10.1145/2408776.2408794)

[2] Betsy Beyer, Chris Jones, Jennifer Petoff, Niall Richard Murphy. *Site Reliability Engineering: How Google Runs Production Systems — Chapter 4: Service Level Objectives* (2016) [https://sre.google/sre-book/service-level-objectives/](https://sre.google/sre-book/service-level-objectives/)

[3] Heinrich Hartmann. *Quantiles* (2019) [https://www.heinrichhartmann.com/archive/quantiles.html](https://www.heinrichhartmann.com/archive/quantiles.html)

[4] Prometheus Authors. *Histograms and Summaries: Practices for Instrumentation and Querying* (2024) [https://prometheus.io/docs/practices/histograms/](https://prometheus.io/docs/practices/histograms/)

[5] OpenTelemetry Authors. *OpenTelemetry Metrics Data Model Specification* (2024) [https://opentelemetry.io/docs/specs/otel/metrics/data-model/](https://opentelemetry.io/docs/specs/otel/metrics/data-model/)

[6] Richard Hartmann, Ben Kochie, Brian Brazil, Rob Skillington. *OpenMetrics Specification 1.0* (2022) [https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md)

[7] Prometheus Authors. *Querying Prometheus: PromQL Functions (`rate`, `increase`, `histogram_quantile`)* (2024) [https://prometheus.io/docs/prometheus/latest/querying/functions/](https://prometheus.io/docs/prometheus/latest/querying/functions/)

[8] Prometheus Authors. *Announcing Prometheus 3.0* (2024) [https://prometheus.io/blog/2024/11/14/prometheus-3-0/](https://prometheus.io/blog/2024/11/14/prometheus-3-0/)

[9] Julius Volz. *How Exactly Does PromQL Calculate Rates?*, PromLabs Blog (2021) [https://promlabs.com/blog/2021/01/29/how-exactly-does-promql-calculate-rates/](https://promlabs.com/blog/2021/01/29/how-exactly-does-promql-calculate-rates/)

[10] Claude E. Shannon. *Communication in the Presence of Noise*, Proceedings of the IRE 37(1) (1949) [https://ieeexplore.ieee.org/document/1697831](https://ieeexplore.ieee.org/document/1697831)

[11] Gil Tene. *HdrHistogram: A High Dynamic Range (HDR) Histogram*（项目主页） (2024) [https://hdrhistogram.github.io/HdrHistogram/](https://hdrhistogram.github.io/HdrHistogram/)

[12] Gil Tene. *HdrHistogram: A High Dynamic Range (HDR) Histogram* (2024) [https://github.com/HdrHistogram/HdrHistogram](https://github.com/HdrHistogram/HdrHistogram)

[13] Gil Tene. *wrk2: A Constant Throughput, Correct Latency Recording Variant of wrk* (2019) [https://github.com/giltene/wrk2](https://github.com/giltene/wrk2)

[14] Charles Masson, Jee E. Rim, Homin K. Lee. *DDSketch: A Fast and Fully-Mergeable Quantile Sketch with Relative-Error Guarantees*, Proceedings of the VLDB Endowment 12(12) (2019) [https://www.vldb.org/pvldb/vol12/p2195-masson.pdf](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf)

[15] Charles Masson, Cecilia Watt. *Computing Accurate Percentiles with DDSketch*, Datadog Engineering Blog (2019) [https://www.datadoghq.com/blog/engineering/computing-accurate-percentiles-with-ddsketch/](https://www.datadoghq.com/blog/engineering/computing-accurate-percentiles-with-ddsketch/)

[16] Ted Dunning, Otmar Ertl. *Computing Extremely Accurate Quantiles Using t-Digests* (2019) [https://arxiv.org/abs/1902.04023](https://arxiv.org/abs/1902.04023)

[17] Michael Greenwald, Sanjeev Khanna. *Space-Efficient Online Computation of Quantile Summaries*, ACM SIGMOD (2001) [https://dl.acm.org/doi/10.1145/375663.375670](https://dl.acm.org/doi/10.1145/375663.375670)

[18] OpenTelemetry Authors. *Exponential Histogram Aggregation in OpenTelemetry Metrics* (2023) [https://opentelemetry.io/docs/specs/otel/metrics/data-model/#exponentialhistogram](https://opentelemetry.io/docs/specs/otel/metrics/data-model/#exponentialhistogram)

[19] Prometheus Authors. *Prometheus Native Histograms Specification* (2024) [https://prometheus.io/docs/specs/native_histograms/](https://prometheus.io/docs/specs/native_histograms/)

[20] Grafana Labs. *Configure Native Histograms Ingestion in Grafana Mimir* (2024) [https://grafana.com/docs/mimir/latest/configure/configure-native-histograms-ingestion/](https://grafana.com/docs/mimir/latest/configure/configure-native-histograms-ingestion/)

[21] David Yanacek. *Instrumenting Distributed Systems for Operational Visibility*, Amazon Builders' Library (2019) [https://builder.aws.com/content/3EuxPBdIiiUhB5IK47p3O3fxhy7/instrumenting-distributed-systems-for-operational-visibility](https://builder.aws.com/content/3EuxPBdIiiUhB5IK47p3O3fxhy7/instrumenting-distributed-systems-for-operational-visibility)

[22] GitLab Inc. *Postmortem of Database Outage of January 31* (2017) [https://about.gitlab.com/blog/postmortem-of-database-outage-of-january-31/](https://about.gitlab.com/blog/postmortem-of-database-outage-of-january-31/)

---

[目录](./README.md) · 下一篇：[OBS-02｜信号与采集｜OpenTelemetry 埋点与上下文传播：W3C TraceContext、异步跨线程断链、有界队列与零侵入自动注入](./02-otel-sdk-context.md)

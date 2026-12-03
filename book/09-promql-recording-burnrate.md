# OBS-09｜时序与高基数｜时序查询算术与慢查询治理：rate/increase 窗口盲区、子查询扫描放大、Recording Rule 分层与规则评估延迟

> **一句话**：分布式时序底座把亿级序列存进廉价对象存储，但错误的 PromQL 求导窗口、细步长嵌套子查询与串行阻塞的规则组，随时能在故障现场令告警变为空集假绿灯、把 Querier 扫至 OOM，或让紧急呼起静默延迟数分钟；驾驭时序查询引擎的核心，是严守 `range ≥ 4 × scrape_interval` 底线、厘清 `StaleNaN` 与 `5 m` 回溯窗边界、用三级 Recording Rule 压缩扫描量 `100x`～`2000x`、落地长短双窗多燃烧率与门告警，并将快慢规则组物理拆离。
>
> 🎯 **这篇文档解决什么问题**：线上底座容量充裕，值班却常踩五类查询评估陷阱：抓取间隔调至 `30 s`～`60 s` 后沿用 `rate(x[1m])`，单次丢包即令告警返回空向量；误用 `irate(x[5m])` 抹平跨周期错误尖峰，或用 `increase()` 统计低频失败算出 `1.333` 小数；看板写 `[1h:10s]` 子查询触发 `360` 次求值、扫过 `360,000,000`（`360M`）样本击穿 `50M` 熔断线甚至打崩 Querier；SLO 告警因单 `1 h` 窗口在止血后拖尾卡死 `51.36 min`；将耗时 `145 s` 的重聚合与紧急告警混编入 `60 s` 规则组，串行排队跳过周期令雪崩晚报超 `3 min`。本篇从 PromQL 源码给出推导、复算与治理规范。
>
> 使用方式：第 1 章推导 `rate`、`irate`、`increase` 与 `xincrease` 外推算术及 `4x` 窗口铁律；第 2 章拆解 `0x7ff0000000000002`（`StaleNaN`）与子查询 `360x` 放大；第 3 章用 `tools/arith.py recording_speedup` 核算 `level:metric:operations` 三级预聚合；第 4 章用 `tools/arith.py burn_alert` 推导 `99.9%` SLO 多窗口燃烧率矩阵；第 5 章剖析 Ruler 串行延迟与 `queries.active` 取证；排障直翻第 6 章 12 项量化 Runbook。参数核对于 Prometheus v2.55、Mimir v2.14 与 VictoriaMetrics v1.106（2026 年 12 月）。

## 导读 · 先给结论

- **`rate()` 与 `increase()` 硬性要求窗口内至少含 `2` 个样本，须满足 $`\text{range} \ge 4 \times \text{scrape\_interval}`$**。`30 s` 抓取配 `[1m]`（`2x`）时，单次丢包加 `1 s` 抖动即令 `[60 s, 120 s]` 仅剩 `1` 点而输出空向量 [[2]](https://prometheus.io/docs/prometheus/latest/querying/functions/) [[4]](https://www.robustperception.io/what-range-should-i-use-with-rate/)。须锁死 `15 s` 配 `≥ 1 m`、`30 s` 配 `≥ 2 m`（`120 s`）、`60 s` 配 `≥ 4 m`（`240 s`）；告警禁用仅取末尾 `2` 点的 `irate()` [[5]](https://www.robustperception.io/irate-graphs-are-better-graphs/)；低频计数用 `xincrease()` 消除 `60 / 45 = 1.333x` 外推小数还原整数 `1` [[3]](https://github.com/prometheus/prometheus/blob/v2.55.0/promql/functions.go)。
- **瞬时查询默认回溯 `5 m`（`--query.lookback-delta`），子查询 `[1h:10s]` 引爆 `360` 次求值与 `30x` 重复扫描**。优雅下线写入 `0x7ff0000000000002`（`StaleNaN`）秒级截断，意外断流则残留 `5 m` 幽灵值 [[7]](https://prometheus.io/docs/prometheus/latest/querying/basics/#staleness) [[8]](https://github.com/prometheus/prometheus/blob/v2.55.0/model/value/value.go)。`50,000` 条序列套 `[1h:10s]` 求 `rate(x[5m])` 会扫 `360,000,000`（`360M`）样本（较 `12,000,000` 原始点放大 `30x`），击穿 `50M` `--query.max-samples` 熔断线 [[9]](https://prometheus.io/docs/prometheus/latest/querying/examples/#subquery) [[10]](https://prometheus.io/docs/prometheus/latest/command-line/prometheus/)。
- **按 `level:metric:operations` 构建三级 Recording Rule 可将 `24 h` 扫描压缩 `100x`～`2000x`**。`200,000` 条 `15 s` 原始序列按 `60 s` 聚合为 `1,600` 条命名空间序列，`24 h` 扫点从 `1,152,000,000`（`1.152B`）降至 `2,304,000`（加速 **`500.0x`**）；再收敛至 `400` 条 SLO 序列仅扫 `576,000` 点（加速 **`2000.0x`**）[[11]](https://prometheus.io/docs/practices/rules/)。须独立保存分子分母速率与 `le` 桶 [[13]](https://prometheus.io/docs/practices/histograms/)。
- **`99.9%` `30 d` SLO（预算 `43.2 min`）须采用长短双窗（`1/12` 比例）多燃烧率与门（AND）告警**。Tier 1（`1 h + 5 m`，`14.4x`，耗 `2.00%` 预算）在 `100x`（`10%` 错误率）下 `8.64 min` 呼起，止血后 **`4.28 min`** 复位，消除单 `1 h` 窗 `51.36 min` 拖尾；配合 Tier 2（`6 h + 30 m`，`6x`）与 Tier 3（`3 d + 6 h`，`1x`）覆盖慢渗漏 [[14]](https://sre.google/workbook/alerting-on-slos/)。
- **Ruler 组内严格串行执行，`last_duration > interval` 会漏轮并静默推迟 Page 告警** [[17]](https://github.com/prometheus/prometheus/blob/v2.55.0/rules/group.go) [[18]](https://grafana.com/docs/mimir/latest/references/architecture/components/ruler/)；须将直读预聚合的 `30 s` 告警组（`< 0.2 s`）与 `60 s` 重聚合组拆离，启用 `queries.active` 与查询日志治理慢查询 [[20]](https://prometheus.io/docs/guides/query-log/) [[21]](https://github.com/prometheus/prometheus/blob/v2.55.0/promql/query_logger.go)。

四个工程维度在本篇落点：**信号保真与口径**校平 `4x` 求导窗、外推系数、`StaleNaN` 与双窗燃烧率；**采集背压与隔离**靠快慢拆组、`rule_query_offset` 与 `50M` 熔断护住告警面；**高基数与存储引擎**借分层预聚合剥离动态标签并消除 `30x` 重复解码；**信噪比与单位成本**剔除毛刺误报、恢复拖尾与高耗慢规则。

| 章节 | 回答的线上核心问题 | 关键机制与量化指标 | 首选核查工具或命令 |
|---|---|---|---|
| 第 1 章 · 求导算术与窗口盲区 | 为何 `rate[1m]` 偶发空集漏报、`irate` 漏掉尖峰、`increase` 冒出 `1.333`？ | `range ≥ 4x` 铁律、外推比 `1.333x`、`xincrease` | `promql/functions.go` 边界复算 |
| 第 2 章 · 陈旧度与子查询爆炸 | 断流为何残留 `5 m` 幽灵值？`[1h:10s]` 如何扫出 `360M` 样本打崩 Querier？ | `0x7ff0000000000002`、`360` 次求值、`50M` 上限 | `--query.lookback-delta`、`max-samples` |
| 第 3 章 · 分层预聚合金字塔 | 如何把 `24 h` 看板扫点从 `1.152B` 压至 `576,000` 点且不毁分位数口径？ | `level:metric:operations`、`500.0x`～`2000.0x` | `tools/arith.py recording_speedup` |
| 第 4 章 · 多窗口多燃烧率算术 | 怎样在 `8.64 min` 抓出 `100x` 雪崩并在止血后 `4.28 min` 内消警？ | `1h+5m` `14.4x`、`6h+30m` `6x`、`3d+6h` `1x` | `tools/arith.py burn_alert` |
| 第 5–6 章 · 评估延迟与慢查询治理 | 重规则如何静默阻塞同组 Page 告警？Querier OOM 后怎样秒抓元凶？ | `iterations_missed_total`、`queries.active` | 第 6 章 12 项量化 Runbook |

---

## 第 1 章 · Counter 求导算术与窗口盲区：为什么 rate 返回空集、irate 吞掉尖峰、increase 冒出小数

在 [OBS-01](./01-telemetry-math-histograms.md) 中我们从奈奎斯特采样定理证明过，周期性拉取是对连续业务计数的离散快照；进入 PromQL 求值阶段，引擎只能截取 `[t - d, t]` 闭区间内的离散样本做差分与线性边界外推 [[1]](https://prometheus.io/docs/prometheus/latest/querying/basics/) [[3]](https://github.com/prometheus/prometheus/blob/v2.55.0/promql/functions.go)。线上近半数「故障已发而告警静默」或「低频失败对不上日志」的悬案，都源于违背了 `promql/functions.go` 的底层约束。

### 1.1 `rate(x[1m])` 空向量陷阱与 `range ≥ 4 × scrape_interval` 铁律

不少团队将 `scrape_interval` 调至 `30 s` 或 `60 s` 省存储后，仍在告警里写 `rate(http_requests_total{status=~"5.."}[1m]) > 10`。平峰期曲线看似正常，一旦发生单次 TCP 超时或 GC 卡顿，告警便在故障现场瞬间归为空集。查看 Prometheus v2.55 `promql/functions.go` 的 `extrapolatedRate` 实现 [[3]](https://github.com/prometheus/prometheus/blob/v2.55.0/promql/functions.go)：

```go
// prometheus/promql/functions.go: extrapolatedRate 核心前置判据
samples := vals[0].(Matrix)[0]
if len(samples.Floats) < 2 {
    return enh.Out // 样本少于 2 个无法求斜率，直接返回空向量 {}
}
```

求斜率 $`\Delta v / \Delta t`$ 至少需要 **`2` 个样本点**。只要落入 $`[t - d,\, t]`$ 的样本数 `< 2`，`rate()`、`irate()` 与 `increase()` 不会返回 `0`，而会**将该序列从输出向量中静默剔除** [[2]](https://prometheus.io/docs/prometheus/latest/querying/functions/)！「空向量 `> 0.05`」结果仍为空向量，不仅不告警，还会把处于 `Pending` 计时态（如 `for: 3m`）的计时器清零重置。

![采集周期 30 s 配 1 m 窗口时单次丢包即令 rate 返回空集](assets/09-promql-recording-burnrate/fig-01.svg)

对照 `fig-01` 的 `0`～`180 s` 时间轴，推演 `scrape_interval = 30 s` 下单次网络抖动如何击穿 `[1m]`（`2x`）窗口：

1. **稳态采样**：`0 s`、`30 s`、`60 s`（色块跨度 `0`～`8 s`、`30`～`38 s`、`60`～`68 s`）正常落盘，后续 `150 s`（`150`～`158 s`）恢复稳态。
2. **单次丢包与抖动**：`90 s` 抓取超时丢包（`86`～`96 s` 虚线块）；`120 s` 抓取因 `1 s` 延迟于 **`121 s`**（`121`～`129 s`）才落盘。
3. **`120 s` 规则评估对比**：
   - **错误窗口 `[1m]`（`2x`，截取 `60..120 s`）**：`90 s` 缺失且 `121 s` 未到，区间内**仅含 `60 s` 这 `1` 点（`< 2`）**，`rate(x[1m])` 返回空向量漏报。
   - **合规窗口 `[2m]`（`4x`，截取 `0..120 s`）**：稳含 `0 s`、`30 s`、`60 s` 共 **`3` 点（`≥ 2`）**，正常外推求导 [[4]](https://www.robustperception.io/what-range-should-i-use-with-rate/)。
   - **低频采集（`60 s`）**：云账单网关或硬件巡检等 `60 s` 抓取目标，范围窗口须配 **`≥ 4 m`（`240 s`）**。

由此立下全集群 PromQL 第一条门禁公式——**四倍抓取周期准则** [[4]](https://www.robustperception.io/what-range-should-i-use-with-rate/)：

$$\text{range\_window} \ge 4 \times \text{scrape\_interval}$$

`4x` 裕量分别吸收 `1x` 双点跨度、`1x` 单次丢包与 `1x` 双端异步相位滑出（`15 s` 配 **`≥ 1 m`**，`30 s` 配 **`≥ 2 m`**，`60 s` 配 **`≥ 4 m`**）。

### 1.2 `extrapolatedRate` 外推公式、`1.333` 小数与 `irate` 吞尖峰陷阱

为何只报错 `1` 次的低频任务，`increase(job_failures_total[1m])` 算出 **`1.333`**？为何把 `rate(x[5m])` 换成 `irate(x[5m])` 后反而漏掉 `5 s` 错误洪峰？拆解 `extrapolatedRate` [[3]](https://github.com/prometheus/prometheus/blob/v2.55.0/promql/functions.go)：设求值窗 $`[T_{\text{start}},\, T_{\text{end}}]`$（宽 $`W`$）捕获 $`n`$ 个已补偿 Counter Reset 的样本 $`(t_1, v_1), \dots, (t_n, v_n)`$，首尾净增量 $`\Delta v = v_n - v_1`$，样本跨度 $`t_n - t_1`$，平均间隔 $`\bar{d} = (t_n - t_1)/(n - 1)`$。当首尾点距窗口边界均不超过 $`1.1 \times \bar{d}`$ 时，引擎将变化率线性外推至整窗宽度 $`W`$（超过 $`1.1 \times \bar{d}`$ 仅延伸 $`0.5 \times \bar{d}`$，刚初始化时截断于零点 `durationToZero`）：

$$\text{increase}(v[W]) = \Delta v \times \frac{W}{t_n - t_1}, \qquad \text{rate}(v[W]) = \frac{\text{increase}(v[W])}{W} = \frac{\Delta v}{t_n - t_1}$$

代入 `15 s` 抓取配 `W = 1 m`（`60 s`）：窗内落入 `4` 个样本，首尾跨度恒为 $`t_4 - t_1 = 45\text{ s}`$。若发生 `+1` 次失败（$`\Delta v = 1`$），乘上外推比 $`60 / 45 = \mathbf{1.333\text{x}}`$ 即输出 **`1.333`**（`[5m]` 窗 `20` 点跨 `285 s` 时外推比收窄为 `300 / 285 ≈ 1.0526x`）。

![rate、irate 与 xincrease 在毛刺捕获与整数外推上各司其职](assets/09-promql-recording-burnrate/fig-02.svg)

对照 `fig-02` 厘清三类算子边界：

- **① `rate(v[5m])`（SLO 与告警首选）**：因 Counter 单调累加，窗口中间任意跨周期尖峰都会抬高终值 $`v_n`$ 并全额计入首尾差，兼顾抗抖动与零漏检 [[2]](https://prometheus.io/docs/prometheus/latest/querying/functions/)。
- **② `irate(v[5m])`（仅取末尾 `2` 点，严禁用于告警）**：`5 m` 仅是向前寻点上限，找到后无视前序样本，**永远只拿最后 `2` 点算 $`(v_n - v_{n-1})/(t_n - t_{n-1})`$** [[5]](https://www.robustperception.io/irate-graphs-are-better-graphs/)。若 `15 s` 抓取配 `60 s` 规则评估，第 `10 s`～`20 s` 爆发 `5,000` 次报错、第 `45 s`～`60 s` 归零，`60 s` 求值的 `irate` 只看末两点得出 `0`，前序尖峰被彻底抹平！
- **③ `xincrease(v[1m])`（补前驱点还原精确整数）**：Prometheus v2.51+ 开启 `--enable-feature=promql-experimental-functions` 提供 `xincrease()` 与 `xrate()` [[3]](https://github.com/prometheus/prometheus/blob/v2.55.0/promql/functions.go)（与 VictoriaMetrics MetricsQL 默认 `increase()` 一致 [[6]](https://docs.victoriametrics.com/metricsql/)），主动向前补齐窗口左边界外的紧邻前驱点 $`(t_0, v_0)`$，免除 `1.333` 小数直接返回整数 **`1`**。

### 1.3 先求导再聚合：`sum(rate(x[5m]))` 与 `rate(sum(x)[5m])` 重置灾难

跨实例汇聚时严禁把算子写反：

```promql
# ❌ 致命反模式：先跨 Pod 求和再求 rate，单 Pod 销毁重启即诱发 200x 假尖峰
rate((sum by (service) (http_requests_total))[5m:15s])
# ✅ 唯一正确范式：先在单条物理序列上完成 Counter Reset 补偿与求导，再求和
sum by (service) (rate(http_requests_total[5m]))
```

设 `10` 个 Pod 各累计 `1,000,000`（总和 `10,000,000`）；下一刻 `1` 个 Pod 销毁，其余 `9` 个各增 `5,000`，`sum` 跌至 `9,045,000`。外层 `rate()` 误判整条序列归零重启，把 `9,045,000` 全算作 `15 s` 增量，喷出 **`603,000 req/s`** 假巨刺（真实仅 `3,000 req/s`，放大超 `200x`）！因此一切 Counter（含 `_bucket`）必须先在单实例序列上完成 `rate()` 再做跨维聚合 [[11]](https://prometheus.io/docs/practices/rules/)。

---

## 第 2 章 · 陈旧度标记（Staleness）与子查询扫描爆炸：从 5 m 幽灵尾迹到 360x 求值雪崩

除了范围求导，PromQL 求值引擎还有两块高频排障深水区：**瞬时向量选择器如何判定序列过期**，以及**子查询 `[1h:10s]` 为何能在数秒内吃光 `64 GiB` Querier 内存**。

### 2.1 `5 m` 回溯窗（`lookback-delta`）与 `0x7ff0000000000002`（`StaleNaN`）状态机

执行不带方括号的瞬时查询（如 `node_memory_MemAvailable_bytes`）时，精确求值毫秒 $`T_{\text{eval}}`$ 处几乎没有恰好落盘的点。瞬时向量选择器执行两步回溯 [[7]](https://prometheus.io/docs/prometheus/latest/querying/basics/#staleness)：

1. **在 $`[T_{\text{eval}} - \Delta_{\text{lookback}},\, T_{\text{eval}}]`$ 内向后搜索最近样本**：$`\Delta_{\text{lookback}}`$ 由 `--query.lookback-delta` 控制，默认 **`5 m`（`300 s`）** [[10]](https://prometheus.io/docs/prometheus/latest/command-line/prometheus/)；窗内无点则判定过期。
2. **检查最近样本是否为 `StaleNaN`**：调用 `value.IsStaleNaN(v)` 核验 `64` 位 IEEE 754 浮点比特 [[8]](https://github.com/prometheus/prometheus/blob/v2.55.0/model/value/value.go)：

```go
// prometheus/model/value/value.go: 普通算术 NaN 与陈旧度终止符 StaleNaN
const (
    NormalNaN uint64 = 0x7ff8000000000001 // 0/0 等未定义运算产生的标准静默 NaN
    StaleNaN  uint64 = 0x7ff0000000000002 // 目标下线、抓取失败或规则停产时追加的终止符
)
```

一旦命中 **`0x7ff0000000000002`（`StaleNaN`）**，哪怕样本刚在 `1 s` 前写入，选择器也会**当场截断旧值回显** [[7]](https://prometheus.io/docs/prometheus/latest/querying/basics/#staleness) [[8]](https://github.com/prometheus/prometheus/blob/v2.55.0/model/value/value.go)。

![优雅下线写 StaleNaN 秒级截断，意外断流则僵持 5 m 回溯窗](assets/09-promql-recording-burnrate/fig-03.svg)

对照 `fig-03` 的四步链路，线上呈现三类不同表征：

- **优雅下线或抓取失败（秒级截断）**：Pod 从服务发现注销、`/metrics` 抓取失败（`up == 0`）或规则不再产出某标签集时，引擎自动补写 **`0x7ff0000000000002`（`StaleNaN`）**，`sum(memory)` 下一秒立即剔除旧 Pod。
- **意外断流或网关残留（`5 m` 幽灵值）**：边缘采集器经 `Remote Write` 推流遭遇宿主机断电或断网时，无机会发送 `StaleNaN`，旧样本会在 **`5 m`** 内反复回显，令 `absent()` 告警晚报 **`5 m`**；而未清理的 `Pushgateway` 分组更会每 `15 s` 被抓走死数据，形成永久假绿灯。
- **长间隔丢包（`> 5 m` 误判过期断崖）**：若抓取间隔设为 **`> 2 m`**（如 **`2 m`～`3 m`**），`3 m` 抓取一旦单次丢包，间距拉至 `6 m` 突破 **`5 m`** 回溯上限，曲线即刻断裂。确需低频采集时须调大 `--query.lookback-delta` 至 `≥ 3 × scrape_interval` 或改用 `last_over_time(metric[10m])` [[2]](https://prometheus.io/docs/prometheus/latest/querying/functions/)。

### 2.2 子查询 `1h:10s` 的展开机制与 `360x` 扫描放大灾难

子查询 `<instant_query>[<range>:<resolution>]` [[9]](https://prometheus.io/docs/prometheus/latest/querying/examples/#subquery) 常在大盘中被滥用来求「过去 `1 h` 各服务最高 `5 m` 请求率」：

```promql
# ⚠️ 高危慢查询：在 50,000 条原始 Pod 时间线上执行 10 s 步长的 1 h 子查询
sum by (service) (max_over_time(rate(http_requests_total[5m])[1h:10s]))
```

修饰符 `[1h:10s]` 将 `3,600 s` 切分为 **`360` 次**内部离散求值，每一步都重扫一遍匹配序列的 `5 m` 窗口！

![细步长子查询 1h:10s 求值 360 次，扫点量冲破 50M 熔断线](assets/09-promql-recording-burnrate/fig-04.svg)

对照 `fig-04`，以 **`50,000`（`50k`）条**活跃序列（**`15 s`** 抓取）核算 `1 h` 样本加载开销：

1. **原始 `1 h` 范围扫描（`12.0M`）**：每序列 **`240` 点**，物理样本仅 $`50{,}000 \times 240 = \mathbf{12{,}000{,}000}`$（**`12.0M`**）。
2. **粗步长子查询 `[1h:1m]`（`60` 次求值，`60.0M`）**：每次 `rate[5m]` 扫 `20` 点，共加载 $`50{,}000 \times 60 \times 20 = \mathbf{60{,}000{,}000}`$（**`60.0M` / `60M`**），当场撞穿默认 `--query.max-samples=50000000`（**`50M`**）熔断线报错 [[10]](https://prometheus.io/docs/prometheus/latest/command-line/prometheus/)！
3. **细步长子查询 `[1h:10s]`（`360` 次求值，`360.0M`）**：相邻步长 `96.7%` 区间重叠，总扫点达 $`50{,}000 \times 360 \times 20 = \mathbf{360{,}000{,}000}`$（**`360.0M` / `360M`**，较物理点重复解码 **`30x`**）；若盲目调大 `max-samples`，几人并发刷新大盘即令 Querier OOMKilled！
4. **预聚合规则直查（`0.03M`）**：后台每 **`60 s`** 落盘 **`500` 条** `cluster_service:http_requests:rate5m`，执行 `max_over_time(...[1h])` 仅扫 $`500 \times 60 = \mathbf{30{,}000}`$ 点（**`0.03M`**），削减 **`12,000x`**！

### 2.3 `@` 时间锚定修饰符：无子查询锁定 Top N 连续曲线

渲染「过去 `24 h` 峰值 Top 10 服务全天曲线」时，直接写 `topk(10, ...)` 会在每步重排导致五六十条碎线乱跳。利用 Prometheus **`@ end()` 修饰符** [[1]](https://prometheus.io/docs/prometheus/latest/querying/basics/) 锚定右边界筛选集合，即可零子查询拉取连续曲线：

```promql
cluster_service:http_requests:rate5m
  and on (service)
topk(10, cluster_service:http_requests:rate5m @ end())
```

---

## 第 3 章 · 分层 Recording Rule 体系：`level:metric:operations` 规范与 `100x`–`2000x` 扫描加速

大盘与告警反复扫描同一批底层 Gorilla 块时，根治慢查询的正道是用后台周期运行的 **Recording Rule** 提前剥离高基数标签，落盘为低基数派生序列 [[11]](https://prometheus.io/docs/practices/rules/) [[12]](https://prometheus.io/docs/prometheus/latest/configuration/recording_rules/)。

### 3.1 `level:metric:operations` 三段式命名契约与聚合可加性铁律

Prometheus 最佳实践定义以英文冒号 `:` 分隔的 **`level:metric:operations`** 命名法 [[11]](https://prometheus.io/docs/practices/rules/)（冒号在原始指标中属保留字符，可一眼识别派生序列）：

- **`level`（保留标签维度）**：按从粗到细连接分组标签，如 `cluster_namespace_service` 或 `cluster_service`（未列出的 `pod`、`instance` 均已在 `sum by` 中剥离）。
- **`metric`（基础度量名）**：保留核心语义词根，剥离已被求导消解的 `_total` 后缀（如 `http_requests`），保留单位后缀（如 `_seconds`）。
- **`operations`（窗口与算子链）**：标明窗口宽度与算子，如 `rate5m`、`ratio_rate5m`。

![三级 Recording Rule 金字塔将 24 h 大盘扫点量压缩 500 至 2000 倍](assets/09-promql-recording-burnrate/fig-05.svg)

对照 `fig-05` 右侧红线，分层规则必须死守两条**代数可加性铁律**：

1. **禁对单实例比率求均值（`avg(rate/rate)`），须独立预聚合分子与分母速率**：设实例 A 跑 `10,000 req/s` 零报错，冷实例 B 跑 `1 req/s` 且报 `500`（单机错误率 `100%`）。全局真实错误率仅 `0.01%`，若算单机比率再 `avg()` 会得出荒谬的 `50%`！L2 层须分别落盘分子与分母速率，在 L1 层执行 `sum(rate) / sum(rate)` [[11]](https://prometheus.io/docs/practices/rules/)。
2. **禁对分位数求均值，Classic Histogram 预聚合须保留 `le` 桶标签**：分位数不可加 [[13]](https://prometheus.io/docs/practices/histograms/)。须先按 `sum by (cluster, service, le) (rate(..._bucket[5m]))` 落盘各桶速率再调 `histogram_quantile`；Native Histogram 则直接 `sum by (cluster, service) (rate(...[5m]))` 落盘单条指数桶序列 [[2]](https://prometheus.io/docs/prometheus/latest/querying/functions/) [[13]](https://prometheus.io/docs/practices/histograms/)。

可直接投产的三级分层规则配置（`rules/http_hierarchy.yaml`）：

```yaml
groups:
  - name: l2_service_aggregation_60s
    interval: 60s
    rules:
      - record: cluster_namespace_service_status:http_requests:rate5m
        expr: sum by (cluster, namespace, service, status_class) (rate(http_requests_total[5m]))
      - record: cluster_service_le:http_request_duration_seconds_bucket:rate5m
        expr: sum by (cluster, service, le) (rate(http_request_duration_seconds_bucket[5m]))

  - name: l1_slo_ratio_60s
    interval: 60s
    rules:
      - record: cluster_service:http_errors:ratio_rate5m
        expr: |
          sum by (cluster, service) (cluster_namespace_service_status:http_requests:rate5m{status_class="5xx"})
          / (sum by (cluster, service) (cluster_namespace_service_status:http_requests:rate5m) > 0)
```

### 3.2 `tools/arith.py recording_speedup` 扫描压缩比精确复算

预聚合同时在**空间基数（$`S_{\text{raw}} \to S_{\text{agg}}`$）**与**时间步长（$`\Delta t_{\text{scrape}} \to \Delta t_{\text{eval}}`$）**两个维度做乘法降维。查询跨度 $`H`$ 小时的样本数与加速比为：

$$N_{\text{raw}} = S_{\text{raw}} \times \frac{3600 H}{\Delta t_{\text{scrape}}}, \qquad N_{\text{agg}} = S_{\text{agg}} \times \frac{3600 H}{\Delta t_{\text{eval}}}, \qquad \text{Speedup} = \frac{S_{\text{raw}}}{S_{\text{agg}}} \times \frac{\Delta t_{\text{eval}}}{\Delta t_{\text{scrape}}}$$

对照 `fig-05` 调用 `tools/arith.py recording_speedup` 复算四组生产规模收益：

- **可用区/实例组收敛（`100.0x`）**：`50,000` 条 `15 s` 序列按 `60 s` 收敛为 `2,000` 条（`recording_speedup 50000 2000 24 15 60`），`24 h` 扫点从 **`288,000,000`** 降至 **`2,880,000`**（加速 **`100.0x`**）。
- **`6 h` 排障服务级收敛（`400.0x`）**：`50,000` 条收敛至 `500` 条（`recording_speedup 50000 500 6 15 60`），`6 h` 扫点从 **`72,000,000`** 压至 **`180,000`**（加速 **`400.0x`**）。
- **L3 → L2 命名空间×状态码大盘（`500.0x`）**：**`200,000`**（`200k`）条 `15 s` 原始序列 `24 h` 含 **`1,152,000,000`**（`1.152B`）点（直查触碰 `50M` 熔断）；收敛为 **`1,600`** 条后（`recording_speedup 200000 1600 24 15 60`），`24 h` 仅扫 **`2,304,000`** 点（加速 **`500.0x`**）。
- **L3 → L1 全局战情 SLO 视图（`2000.0x`）**：再收敛至 **`400`** 条核心 SLO 序列（`recording_speedup 200000 400 24 15 60`），`24 h` 仅扫 **`576,000`** 点（压缩 **`2000.0x`**），单轮规则评估耗时稳定在 **`< 0.2 s`**！

---

## 第 4 章 · 多窗口多燃烧率（Multi-Burn-Rate）告警算术：兼顾快速呼起与 4.28 min 止血复位

SLO 签约治理详见 [`SRE-RunBook`](https://zyaochen.github.io/sre-runbook/)；本章聚焦《The Site Reliability Workbook》第 5 章的多窗口多燃烧率算术 [[14]](https://sre.google/workbook/alerting-on-slos/)，根治阈值告警「毛刺误报」与「恢复后挂死一小时」的两难。

### 4.1 燃烧率（Burn Rate）定义与三档预算矩阵

设周期 $`P = \mathbf{30\text{ d}}`$（$`43{,}200\text{ min}`$）可用性目标 $`\text{SLO} = \mathbf{99.9\%}`$，允许错误率 $`1 - \text{SLO} = \mathbf{0.1\%}`$（`0.001`），月度总错误预算仅 **`43.2 min`**：

$$\text{Burn Rate } B = \frac{\text{窗口实测错误率 } e}{1 - \text{SLO}}$$

$`B = \mathbf{1\text{x}}`$（错误率 **`0.10%`**）恰好 `30 d` 耗尽预算；$`B = \mathbf{14.4\text{x}}`$（**`1.44%`**）每持续 **`1 h`** 烧掉整月预算的 **`2.00%`**；局部雪崩达 **`10%`** 错误率时 $`B_{\text{actual}} = \mathbf{100\text{x}}`$，`7.2 h` 即烧穿整月配额。Google SRE 按单次触发消耗预算占比划分三档，并引入宽为**长窗 `1/12`** 的短窗构成与门（`AND`）[[14]](https://sre.google/workbook/alerting-on-slos/)。

![99.9% 月度 SLO 三档多窗口燃烧率告警参数与响应矩阵](assets/09-promql-recording-burnrate/fig-06.svg)

设长窗 $`W_{\text{long}}`$、短窗 $`W_{\text{short}} = W_{\text{long}} / 12`$、阈值 $`B_{\text{thresh}}`$。当发生恒定故障（$`B_{\text{actual}} \ge B_{\text{thresh}}`$）时，`tools/arith.py burn_alert` 给出触发时间 $`T_{\text{fire}}`$、已耗预算占比 $`\Delta \text{Budget}`$ 及止血后短窗复位上限 $`T_{\text{reset}}`$：

$$T_{\text{fire}} = W_{\text{long}} \times \frac{B_{\text{thresh}}}{B_{\text{actual}}}, \qquad \Delta \text{Budget} = \frac{B_{\text{actual}} \times T_{\text{fire}}}{1440 P} = \frac{W_{\text{long}} B_{\text{thresh}}}{1440 P}, \qquad T_{\text{reset}} = W_{\text{short}} \times \left(1 - \frac{B_{\text{thresh}}}{B_{\text{actual}}}\right)$$

代数消元后，**触发瞬间已耗预算比例 $`\Delta \text{Budget}`$ 与实际故障烈度无关，恒等于档位设计常数**。对照 `fig-06` 调用 `tools/arith.py` 核验：

1. **Tier 1 紧急呼起（`1 h + 5 m`，`14.4x`，错误率 `1.44%`，耗预算 `2.00%`）**：`14.4x` 压线故障 `60.00 min` 呼起；遭遇 **`100x`**（`10%` 错误率）雪崩时，`burn_alert 99.9 30 14.4 60 5 100` → **`8.64 min`** 准点呼起（耗预算 **`2.00%`**），止血后 **`4.28 min`** 自动复位！
2. **Tier 2 严重呼起（`6 h + 30 m`，`6x`，错误率 `0.60%`，耗预算 `5.00%`）**：遭遇 **`10x`**（`1.0%` 错误率）时，`burn_alert 99.9 30 6 360 30 10` → **`216.00 min`** 呼起（耗预算 **`5.00%`**），止血后 **`12.00 min`** 复位。
3. **Tier 3 工单跟进（`3 d + 6 h`，`1x`，错误率 `0.10%`，耗预算 `10.00%`）**：遭遇 **`2x`**（`0.20%` 错误率）慢性劣化时，`burn_alert 99.9 30 1 4320 360 2` → **`2160.00 min`** 建单（耗预算 **`10.00%`**），止血后 **`180.00 min`** 复位。

### 4.2 为什么必须加 `5 m` 短窗口？10 分钟雪崩演练复盘

以一次持续 **`0`～`10 min`** 的 **`100x`（`10%` 错误率）** 演练（第 `10 min` 完成回滚归零）对比单长窗与双窗与门。

![长短双窗与门在 100x 故障恢复后 4.28 min 内快速复位告警](assets/09-promql-recording-burnrate/fig-07.svg)

对照 `fig-07` 轨迹对表：

- **`0` → `5` → `8.64 min`（触发）**：`5 min` 时短窗达 **`100.0x`**，长窗仅 **`8.33x`**（若 `3 min` 自愈绝不误报）；**`8.64 min`** 长窗跨过 **`14.4x`**，双窗与门成立触发呼起。
- **`10 min` → `14.28 min`（快速复位）**：`10 min` 止血时长窗停在 **`16.67x`**；仅过 **`4.28 min`** 至 **`14.28 min`**，`5 m` 短窗跌至 **`14.4x`** 并迅速归零（`30 min`、`60 min` 为 `0.0x`），与门立即断开消警！
- **单 `1 h` 长窗 `51.36 min` 致盲拖尾**：橙色 `1 h` 曲线在 `10 min`～**`60 min`** 死卡在 **`16.67x`**，直至 **`61.36 min`**（止血后 **`51.36 min`**）才跌破 `14.4x`（`68.64 min` 降至 **`2.27x`**），期间二次故障将彻底漏通知！

生产可用 **Sloth** [[15]](https://sloth.dev/introduction/) 或 **Pyrra** [[16]](https://github.com/pyrra-dev/pyrra) 自动编译多窗口规则（切勿再叠加长 `for:` 延迟）：

```promql
(
  cluster_service:http_errors:ratio_rate1h{job="checkout"} > (14.4 * 0.001)
  and cluster_service:http_errors:ratio_rate5m{job="checkout"} > (14.4 * 0.001)
)
or
(
  cluster_service:http_errors:ratio_rate6h{job="checkout"} > (6 * 0.001)
  and cluster_service:http_errors:ratio_rate30m{job="checkout"} > (6 * 0.001)
)
```

---

## 第 5 章 · Ruler 评估组串行延迟与 PromQL 慢查询治理闭环

写对双窗燃烧率后，若评估引擎（Prometheus Rule Manager、Thanos Ruler 或 Mimir Ruler）在调度层阻塞，设计 `8.64 min` 触发的紧急告警仍会无声晚报数分钟。

### 5.1 规则组内部严格串行队列与 `iterations_missed_total` 静默延迟

在 Prometheus `rules/group.go` 的 `Eval()` 实现中 [[17]](https://github.com/prometheus/prometheus/blob/v2.55.0/rules/group.go)，**同一 `group` 下的所有规则在单轮周期内严格按序串行执行**，以保证靠后告警能读到同组靠前刚落盘的 Recording Rule。

![同组慢规则串行阻塞致告警漏轮，快慢拆组守住秒级评估](assets/09-promql-recording-burnrate/fig-08.svg)

对照 `fig-08` 上半支：当重聚合规则因 Store 抖动耗时 **`145 s`**（`prometheus_rule_group_last_duration_seconds > 60`）混编在 **`60 s`** 组内时，调度器连续跳过 **`2` 个评估周期**，`prometheus_rule_group_iterations_missed_total` 飙升 [[17]](https://github.com/prometheus/prometheus/blob/v2.55.0/rules/group.go)，不仅使组尾 Page 告警**静默延迟 `> 3 m`（`> 3 min`）**，还令预聚合序列出现 `145 s` 断档而诱发假恢复。

对照 `fig-08` 下半支，生产须落地三项硬隔离 [[18]](https://grafana.com/docs/mimir/latest/references/architecture/components/ruler/) [[19]](https://thanos.io/tip/components/rule.md/)：

- **快慢双组拆离**：紧急 SLO 告警独立编入 `30 s` 组，仅读预聚合指标，单轮耗时 **`< 0.2 s`**（远低于周期 **`50%`** 即 `last_duration < 15 s`，严控 **`< 1 s`**）；重聚合留在 `60 s` 组，开启 `--rules.max-concurrent-evals=8`（**`8` 路**并发池）或 Mimir Ruler 组分片 [[18]](https://grafana.com/docs/mimir/latest/references/architecture/components/ruler/)。
- **异步写入偏移（`rule_query_offset`）**：针对 Remote Write 推流在途延迟，配置 `rule_query_offset: 1m`（Mimir）或 `evaluation_delay_duration: 1m`（Thanos）向过去平移 `60 s` 防止右边缘空洞 [[18]](https://grafana.com/docs/mimir/latest/references/architecture/components/ruler/) [[19]](https://thanos.io/tip/components/rule.md/)。
- **部分响应策略分流**：参照 GitLab 实践 [[23]](https://handbook.gitlab.com/handbook/engineering/monitoring/)，大盘可设 `warn`，而核心自治告警应如 [OBS-08](./08-distributed-tsdb-ha.md) 下沉边缘本地评估。

### 5.2 慢查询取证与防雪崩护栏：`queries.active`、Query Log 与静态审计

当 Querier 反复 OOM 重启时，靠三件利器 `30 s` 定界真凶：

1. **崩溃黑匣子 `queries.active`**：`ActiveQueryTracker` 通过 `mmap` 维护定长文件 `data/queries.active`（受 `--query.max-concurrency=20` 控制）[[21]](https://github.com/prometheus/prometheus/blob/v2.55.0/promql/query_logger.go)；毒查询触发 `SIGKILL` 后槽位未擦除，重启日志自动打印 `These queries didn't finish in prometheus' last run:` 锁定元凶。
2. **慢查询日志（`--query.log-file`）**：开启 `query_log_file` [[20]](https://prometheus.io/docs/guides/query-log/)，用 `jq` 抓出加载超 `10M` 样本或拉取超 **`200k`（`200,000`）** 原始序列的无界正则 `=~".*"`：

```bash
jq -r 'select(.stats.samples.totalQueryableSamples > 10000000 or .stats.timings.evalTotalTime > 5) |
  [.stats.timings.evalTotalTime, .stats.samples.totalQueryableSamples, .params.query] | @tsv' \
  /var/log/prometheus/query.log | sort -rn | head -n 10
```

3. **静态交叉审计（`mimirtool analyze`）**：用 `promtool tsdb analyze` 与 `mimirtool analyze` [[22]](https://grafana.com/docs/mimir/latest/manage/tools/mimirtool/) 扫描看板与规则，拦截违规窗口并为 OBS-20 清退僵尸指标提供依据。

![PromQL 空向量漏报、慢查询 OOM 与规则延迟三路定界树](assets/09-promql-recording-burnrate/fig-09.svg)

对照 `fig-09` 三路定界树：**曲线断崖或漏报**查 `< 4x` 窗口（`30 s` 配 `[1m]`）、`irate` 仅取末 `2` 点与长间隔超 `5 m` `lookback`；**Querier 超时或 OOM** 查 `queries.active`、`:10s` 子查询 `360` 次求值扫 `360M` 样本与 `=~.*` 无界正则；**告警晚报数分钟**查 `last_duration > 60 s`、缺 `5 m` 短窗卡死 `51.36 m`（`51.36 min`）及缺 `rule_query_offset`。

---

## 第 6 章 · Runbook：PromQL 查询口径、Recording Rule 与规则延迟排障清单

线上遭遇告警漏报假绿灯、看板刷出 `50M` 样本熔断报错、Querier 频繁 OOM 或紧急故障晚报时，按以下 12 项量化清单逐条核验：

- [ ] **1. 门禁强校验 `rate / increase` 四倍抓取周期准则**：扫描所有 Ruler YAML 与 Grafana 面板 JSON 中的范围向量选择器。**判据**：严格满足 `range ≥ 4 × scrape_interval`（`15 s` 抓取配 **`≥ 1 m`**，`30 s` 抓取配 **`≥ 2 m`**，`60 s` 抓取配 **`≥ 4 m`**），彻底消灭单次丢包引发的 `< 2` 样本空向量漏报。
- [ ] **2. 清退告警规则与大跨度面板中的 `irate()`**：全局检索告警配置中的 `irate(` 调用。**判据**：告警表达式中 `irate()` 出现次数恒为 **`0`**（一律改用 `rate()`），防止跨抓取周期的瞬时错误洪峰在末尾 `2` 个样本间滑脱。
- [ ] **3. 校准低频整数事件计数算子（`xincrease`）与「先 `rate` 后 `sum`」顺序**：核查重启次数、批处理失败等低频指标查询及跨 Pod 求和表达式。**判据**：杜绝 `rate(sum(x)[5m:15s])` 反模式（防止单 Pod 重启引发 `200x` 假尖峰）；需要精确整数增量时启用 `--enable-feature=promql-experimental-functions` 并改用 `xincrease()` 消除 `1.333x` 外推小数。
- [ ] **4. 对齐低频采集任务的 `--query.lookback-delta` 回溯窗**：排查抓取周期 **`> 2 m`** 的自定义 Exporter 或云监控拉取任务。**判据**：若存在 `2 m`～`3 m` 抓取任务，需将查询端 `lookback-delta` 调至 **`≥ 3 × scrape_interval`** 或显式包覆 `last_over_time(x[10m])`，并清查未设 TTL 的 Pushgateway 僵尸分组。
- [ ] **5. 封杀高基数原始序列上的细步长子查询（`[1h:10s]`）**：在 Query Log 中检索包含 `:[0-9]+s]` 的慢查询。**判据**：严禁对 `> 1,000` 条原始序列直接运行 `:10s` 子查询（规避 `360` 次重复求值冲击 `360M` 样本）；一律下沉为 `60 s` 步长的 Recording Rule 后再套用 `max_over_time()`，Top N 趋势筛选改用 `@ end()` 修饰符。
- [ ] **6. 按 `level:metric:operations` 规范核验三级预聚合覆盖率**：审查战情室 L0/L1 核心大盘数据源查询。**判据**：`24 h` 及以上跨度面板 **`100%`** 命中冒号命名的预聚合指标，经 `tools/arith.py recording_speedup` 核算扫描样本压缩比达到 **`100x`～`2000x`**。
- [ ] **7. 审计比率与直方图预聚合的代数可加性**：检查所有包含 `/` 或 `histogram_quantile` 的规则文件。**判据**：严禁落盘单实例比率再求 `avg()`（必须分别落盘分子与分母 `sum(rate)`，分母带 `> 0` 防零除），Classic Histogram 聚合必须完整保留 `le` 标签。
- [ ] **8. 用 `tools/arith.py burn_alert` 校验多窗口多燃烧率与门配置**：核对核心服务 SLO 告警规则。**判据**：`99.9%` `30 d` SLO 必须同时具备长短双窗 `AND` 条件（Tier 1：`1 h + 5 m` `14.4x` 耗 `2.00%` 预算，`100x` 雪崩 `8.64 min` 报、`4.28 min` 复；Tier 2：`6 h + 30 m` `6x` 耗 `5.00%` 预算），且剥离多余的长 `for:` 延迟。
- [ ] **9. 监控规则组评估耗时水位与 `iterations_missed_total` 零增长**：对 Ruler 自身配置元监控告警。**判据**：`rate(prometheus_rule_group_iterations_missed_total[5m]) == 0`，且所有规则组满足 `prometheus_rule_group_last_duration_seconds < 0.5 * prometheus_rule_group_interval_seconds`（核心告警组硬控 **`< 1 s`**）。
- [ ] **10. 物理拆离 `fast-slo-alerts` 与重度聚合 Recording Rule 组**：巡检单组规则条数与依赖拓扑。**判据**：紧急 Page 告警独立成组（`interval: 30s`）且仅允许读取预聚合序列，严禁与耗时 `> 5 s` 的原始扫描规则同组混编阻塞串行队列。
- [ ] **11. 为远程推流底座配置 `rule_query_offset: 1m` 消除右边缘空洞**：核查 Mimir Ruler 或 Thanos Ruler 评估偏移参数。**判据**：凡经由 `Remote Write` 跨网络汇聚的中心 Ruler，必须配置 **`30 s`～`60 s`** 查询偏移量，覆盖采集器批量攒批与网络传输延迟。
- [ ] **12. 启用 `queries.active` 追踪、慢查询日志与 `50M` 样本熔断护栏**：核查 Querier 启动标志。**判据**：锁死 `--query.max-samples=50000000`（`50M`）、`--query.timeout=2m`、`--query.max-concurrency=20`，挂载持久化目录保存 `queries.active` 并在 OOM 后第一时间取证崩溃前未完结查询。

## 延伸阅读

- 📎 [OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](./01-telemetry-math-histograms.md)：Counter Reset 补偿条件、奈奎斯特采样盲区与直方图插值误差上界。
- 📎 [OBS-05｜信号与采集｜观测系统自身的独立故障域：Dead Man's Switch 心跳、带外控制面解耦、断网逃生通道与公开监控失明复盘](./05-meta-monitoring-plane.md)：Ruler 至 Alertmanager 告警投递链路的独立心跳与静默失明防护。
- 📎 [OBS-06｜时序与高基数｜时序引擎内部解剖：Gorilla 双重增量与 XOR 压缩、倒排索引（Postings）、WAL 回放内存峰值与块合并](./06-tsdb-gorilla-internals.md)：无界正则 `=~".*"` 如何拖垮符号表与 Postings 交并求值。
- 📎 [OBS-07｜时序与高基数｜高基数内存爆炸与限流护栏：动态标签乘法放大、Series Churn 序列抖动、Relabel 拦截与多租户配额](./07-cardinality-explosion.md)：从源头拦截动态标签爆炸以压低底层查询扫描基数。
- 📎 [OBS-08｜时序与高基数｜分布式时序底座架构：Thanos/Mimir/VictoriaMetrics 读写分片、对象存储块去重、查询扇出保护与预聚合](./08-distributed-tsdb-ha.md)：Query Frontend 按天切分、结果缓存与跨可用区边缘预聚合拓扑。

## 参考文献

[1] Prometheus Authors. Querying Prometheus — PromQL Basics, Instant/Range Selectors & @ Modifier (2024) [https://prometheus.io/docs/prometheus/latest/querying/basics/](https://prometheus.io/docs/prometheus/latest/querying/basics/)

[2] Prometheus Authors. PromQL Query Functions — rate(), irate(), increase(), xrate(), xincrease() & histogram_quantile() (2024) [https://prometheus.io/docs/prometheus/latest/querying/functions/](https://prometheus.io/docs/prometheus/latest/querying/functions/)

[3] Prometheus Authors. Prometheus Source Code — promql/functions.go (extrapolatedRate & Experimental xrate/xincrease) (2024) [https://github.com/prometheus/prometheus/blob/v2.55.0/promql/functions.go](https://github.com/prometheus/prometheus/blob/v2.55.0/promql/functions.go)

[4] Brian Brazil (Robust Perception). What Range Should I Use with rate()? — The 4x Scrape Interval Rule (2019) [https://www.robustperception.io/what-range-should-i-use-with-rate/](https://www.robustperception.io/what-range-should-i-use-with-rate/)

[5] Brian Brazil (Robust Perception). Avoid irate() in Alerts and Slow-Moving Dashboards (2019) [https://www.robustperception.io/irate-graphs-are-better-graphs/](https://www.robustperception.io/irate-graphs-are-better-graphs/)

[6] VictoriaMetrics Authors. MetricsQL Reference — Counter Extrapolation vs Exact increase() and Rollup Functions (2024) [https://docs.victoriametrics.com/metricsql/](https://docs.victoriametrics.com/metricsql/)

[7] Prometheus Authors. Prometheus TSDB Timestamps, Lookback Delta (--query.lookback-delta) & Staleness Handling (2024) [https://prometheus.io/docs/prometheus/latest/querying/basics/#staleness](https://prometheus.io/docs/prometheus/latest/querying/basics/#staleness)

[8] Prometheus Authors. Prometheus Source Code — model/value/value.go (NormalNaN vs StaleNaN 0x7ff0000000000002) (2024) [https://github.com/prometheus/prometheus/blob/v2.55.0/model/value/value.go](https://github.com/prometheus/prometheus/blob/v2.55.0/model/value/value.go)

[9] Prometheus Authors. PromQL Subquery Syntax, Resolution Alignment & Evaluation Mechanics (2024) [https://prometheus.io/docs/prometheus/latest/querying/examples/#subquery](https://prometheus.io/docs/prometheus/latest/querying/examples/#subquery)

[10] Prometheus Authors. Prometheus Command-Line Flags — --query.max-samples, --query.timeout & --query.max-concurrency (2024) [https://prometheus.io/docs/prometheus/latest/command-line/prometheus/](https://prometheus.io/docs/prometheus/latest/command-line/prometheus/)

[11] Prometheus Authors. Best Practices for Naming Metrics and Hierarchical Recording Rules (level:metric:operations) (2024) [https://prometheus.io/docs/practices/rules/](https://prometheus.io/docs/practices/rules/)

[12] Prometheus Authors. Configuring Recording Rules and Rule Groups in Prometheus (2024) [https://prometheus.io/docs/prometheus/latest/configuration/recording_rules/](https://prometheus.io/docs/prometheus/latest/configuration/recording_rules/)

[13] Prometheus Authors. Histograms and Summaries — Practices for Aggregating le Buckets and Native Histograms (2024) [https://prometheus.io/docs/practices/histograms/](https://prometheus.io/docs/practices/histograms/)

[14] Betsy Beyer, Niall Richard Murphy, David K. Rensin, Kent Kawahara & Stephen Thorne. The Site Reliability Workbook — Chapter 5: Alerting on SLOs (Multi-Window, Multi-Burn-Rate Alerts). O'Reilly Media (2018) [https://sre.google/workbook/alerting-on-slos/](https://sre.google/workbook/alerting-on-slos/)

[15] Xabier Larrakoetxea & Sloth Authors. Sloth: Prometheus SLO Generator & Multi-Window Burn-Rate Rule Specification (2024) [https://sloth.dev/introduction/](https://sloth.dev/introduction/)

[16] Pyrra Authors. Pyrra: Making Prometheus SLOs & Error Budget Burn Alerts Accessible via Kubernetes CRDs (2024) [https://github.com/pyrra-dev/pyrra](https://github.com/pyrra-dev/pyrra)

[17] Prometheus Authors. Prometheus Source Code — rules/group.go (Serial Group Evaluation & iterations_missed_total) (2024) [https://github.com/prometheus/prometheus/blob/v2.55.0/rules/group.go](https://github.com/prometheus/prometheus/blob/v2.55.0/rules/group.go)

[18] Grafana Labs. Grafana Mimir Ruler Architecture — Sharded Rule Evaluation, rule_query_offset & Concurrency (2024) [https://grafana.com/docs/mimir/latest/references/architecture/components/ruler/](https://grafana.com/docs/mimir/latest/references/architecture/components/ruler/)

[19] Thanos Authors. Thanos Ruler (thanos rule) — Stateless Alert/Recording Evaluation & Partial Response Strategy (2024) [https://thanos.io/tip/components/rule.md/](https://thanos.io/tip/components/rule.md/)

[20] Prometheus Authors. Prometheus Query Log Guide (--query.log-file) & Execution Timing Statistics (2024) [https://prometheus.io/docs/guides/query-log/](https://prometheus.io/docs/guides/query-log/)

[21] Prometheus Authors. Prometheus Source Code — promql/query_logger.go (ActiveQueryTracker & queries.active Mmap Crash Forensics) (2024) [https://github.com/prometheus/prometheus/blob/v2.55.0/promql/query_logger.go](https://github.com/prometheus/prometheus/blob/v2.55.0/promql/query_logger.go)

[22] Grafana Labs. mimirtool analyze — Auditing Unused Metrics and Expensive Grafana/Prometheus Queries (2024) [https://grafana.com/docs/mimir/latest/manage/tools/mimirtool/](https://grafana.com/docs/mimir/latest/manage/tools/mimirtool/)

[23] GitLab Engineering. GitLab Infrastructure Monitoring Handbook — SLO Burn-Rate Alerting & Thanos Ruler Runbooks (2024) [https://handbook.gitlab.com/handbook/engineering/monitoring/](https://handbook.gitlab.com/handbook/engineering/monitoring/)

---

上一篇：[OBS-08｜时序与高基数｜分布式时序底座架构：Thanos/Mimir/VictoriaMetrics 读写分片、对象存储块去重、查询扇出保护与预聚合](./08-distributed-tsdb-ha.md) · [目录](./README.md) · 下一篇：[OBS-10｜日志与链路｜高吞吐日志采集与结构化治理：容器 stdout 阻塞陷阱、文件轮转丢行、正则解析灾难与字段膨胀门禁](./10-log-collection-schema.md)

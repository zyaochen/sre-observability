# OBS-07｜时序与高基数｜高基数内存爆炸与限流护栏：动态标签乘法放大、Series Churn 序列抖动、Relabel 拦截与多租户配额

> **一句话**：压垮时序数据库（TSDB）的元凶极少是采样写入吞吐，几乎总是「五个正交标签连乘出 `13,200,000` 条时间线吃掉 `37.766`～`50.354 GiB` Head 内存」、「一行未归一的 `/orders/981723` 动态路径或 `user_id` 在 `90` 秒内新增约 `1,386` 万条序列、叠加基线击穿 `64 GiB` 节点触发 OOM」，以及「每 `5` 分钟轮转的 Spot / CronJob 把 `500,000` 条活跃序列在 `2h` 窗口内放大 `25` 倍钉死 `35.76 GiB` 堆空间」。
>
> 🎯 **这篇文档解决什么问题**：故障高峰期最致命的次生灾难，是业务刚遇爬虫扫库或弹性扩容，Prometheus（如 v2.53）或 Mimir Ingester 却率先 `OOMKilled` 陷入「重启→回放 WAL→再 OOM」死循环（VictoriaMetrics 不用 WAL，但同样会被高基数打到 `OOMKilled`）。本篇从笛卡尔积算术与单序列 `3072`～`4096 B` Head 内存解剖切入，量化 Series Churn 在 `2h` 切块窗口内的放大倍数，构建从「SDK 路由收敛与 OTel Views」、「采集端 `metric_relabel_configs` 与 `sample_limit` 原子熔断」、「多租户网关硬配额与自适应预聚合」到「高基数维向 Exemplar / 列式日志分流」的四层纵深防御体系。
>
> 使用方式：第 1 章推导标签连乘算术与单序列内存去向；第 2 章拆解短命容器 Series Churn 与 `180 min` 切块回收滞后；第 3 章给出 SDK 归一与抓取端 Relabel / `sample_limit` 配置；第 4 章对齐 Mimir v2.14 与 VictoriaMetrics v1.106 多租户配额及自适应降维；第 5 章复盘典型案例并划定数据分流边界；排障请翻第 6 章 12 条 Runbook。文中公开数据核对于 2026 年 12 月。

## 导读 · 先给结论

- **TSDB 内存消耗与「每秒采样点数」弱相关，却与「Head 块驻留唯一序列数（Active Series）」近似线性正比**。Gorilla XOR 虽能将单样本压至约 `1.37 B` [[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)（见 [OBS-06](./06-tsdb-gorilla-internals.md)），但任意标签键值变化都会迫使引擎新建 `memSeries`、标签切片、热写 Chunk 与倒排链表项 [[2]](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/) [[5]](https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/)，按公开估算口径，单条活跃序列常驻开销约 `3072`～`4096 B`（`3`～`4 KiB`） [[23]](https://www.robustperception.io/how-much-ram-does-prometheus-2-x-need-for-cardinality-and-ingestion/)。
- **五个合规维度的正交连乘足以吃满单机内存，叠加一个无界标签即可在 `90 s` 内触发 OOM**。`50` 服务 × `40` Pod × `25` 路由 × `12` 状态码 × `22` 个 `le` 分桶已达 `13,200,000`（`13.2M`） 条序列，稳态占用 `37.766`～`50.354 GiB` Head 内存；误塞入 `user_id` 或裸路径 `/orders/981723` [[4]](https://prometheus.io/docs/practices/naming/) 后，`7,000 QPS` 不重复路径在 `90 s` 内即新增 `13,860,000` 条序列（`39.654 GiB`），叠加上述基线击穿 `64 GiB` 节点；若再加一个仅 `10` 种取值的标签，总序列直接升至 `1.32 亿`条（`377.655 GiB`）。
- **短命 Pod 制造的 Series Churn 会让「死序列」在 `2h` Head 窗口内持续锁死倒排索引**。Prometheus Head 块按 `2h`（`120 min`）分界，写满 `1.5` 倍窗口即 `180 min` 才触发首块落盘与内存截断 [[5]](https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/)。若 `500,000` 活跃序列因 Spot 或 CronJob 每 `5 min` 全量轮转（更替率 `1200%/h`），Head 驻留序列将膨胀 `25.00` 倍至 `12,500,000` 条（`35.76 GiB`）。
- **高基数治理需布设四层独立护栏**：① SDK 层收敛 `/orders/:id` 路由并用 OTel `Views` 白名单砍掉 `99%` 动态维 [[9]](https://opentelemetry.io/docs/specs/semconv/http/http-metrics/) [[10]](https://opentelemetry.io/docs/specs/otel/metrics/sdk/)；② 抓取层先经 `metric_relabel_configs`（`drop`/`labeldrop`）削峰，再由 `sample_limit: 15000` 与 `label_limit: 30` 原子回滚 [[11]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)；③ 网关层施加租户 `1,500,000` 与单指标 `50,000` 硬配额，配合自适应预聚合，第 4 章算例中四层叠加后序列较基线减少 `72%` [[13]](https://grafana.com/docs/mimir/latest/configure/configuration-parameters/) [[16]](https://grafana.com/docs/grafana-cloud/observe-and-act/adaptive-telemetry/adaptive-metrics/)；④ 将 `user_id`、`trace_id`、`container_id` 等 $`10^8`$～$`10^{12}`$ 级高维字段分流至 `Exemplar` 与列式引擎 [[17]](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md)。

本文紧扣全书四个维度：高基数与存储引擎拆解笛卡尔积边界、`memSeries` 堆布局与 `2h` 驻留规律；采集背压与隔离靠 `sample_limit` 原子拒收与租户 `429` 配额阻断毒丸连坐；信号保真与口径保留可加和 `_bucket`/`_sum`/`_count` 并用 `Exemplar` 锚定慢请求；信噪比与单位成本清退零查询冗余分桶。

![四层基数护栏逐级拦截，把无界维度挡在 TSDB 之外](assets/07-cardinality-explosion/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制与关键参数 | 首选核查手段 |
|---|---|---|---|
| 第 1 章 · 笛卡尔积内存炸弹 | 没有写无界标签，为何仅靠常规微服务指标就吃掉 `37.8`～`50.4 GiB`？ | 标签连乘公式、`memSeries` `3072`～`4096 B`、`16384` 分片表 | `tools/arith.py cardinality`、`go tool pprof` |
| 第 2 章 · Series Churn 抖动 | 并发活跃序列才 `50` 万，为何 `prometheus_tsdb_head_series` 高达 `1250` 万？ | `2h` 块边界、`180 min` 截断延迟、轮转乘数 $`1+\rho T_{\text{head}}`$ | `tools/arith.py churn`、序列新建速率查询 |
| 第 3 章 · SDK 与抓取端拦截 | 怎样在毒丸指标污染 TSDB 之前于进程内或抓取事务里原地销毁？ | `/orders/:id`、`OTel Views`、`labeldrop`、`sample_limit: 15000` | `scrape_samples_post_metric_relabeling` |
| 第 4 章 · 多租户配额与降维 | 共享监控集群怎样防止一个业务组发版把全公司的告警底座打挂？ | `max_global_series_per_user`、`per_metric: 50000`、自适应聚合 | Mimir Cardinality API、VM Explorer |
| 第 5–6 章 · 高维分流与清单 | 排障必须查具体 `user_id` 与慢 `trace_id`，不放 TSDB 标签该放哪？ | `Exemplar`（`≤128` 字符）、列式日志分流、12 项量化 Runbook | `/api/v1/status/tsdb` Top-10 诊断接口 |

---

## 第 1 章 · 笛卡尔积内存炸弹：为什么正交标签连乘与一个动态路径能在 90 秒内打爆 TSDB

监控集群发生内存雪崩时，研发常质疑：「网关总共才 `5,000 QPS`，只加了几个常见业务维度，怎会把 `64 GiB` Prometheus 节点写崩？」根源在于 TSDB 中每条时间线由指标名 `__name__` 与排序键值对 $`\{k_1=v_1, \dots, k_m=v_m\}`$ 唯一标识 [[2]](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/) [[4]](https://prometheus.io/docs/practices/naming/)——多标签共同作用时，时间线总数遵循正交乘法（笛卡尔积）而非加法。

### 1.1 五个「合理标签」的连乘算术：从 `50` 条直奔 `13,200,000` 条

设指标挂载 $`m`$ 个独立维度，第 $`i`$ 个标签基数为 $`D_i`$，单条活跃序列 Head 内存均摊开销为 $`B_{\text{series}}`$，则稳态活跃序列数 $`N_{\text{active}}`$ 与 Head 内存 $`M_{\text{head}}`$ 满足：

$$N_{\text{active}} = \prod_{i=1}^{m} D_i, \qquad M_{\text{head}} = N_{\text{active}} \times B_{\text{series}}$$

考察一个中等规模微服务集群暴露标准 HTTP 服务端延迟直方图 `http_server_request_duration_seconds_bucket` [[9]](https://opentelemetry.io/docs/specs/semconv/http/http-metrics/)：

1. **服务维 `service`**（$`D_1 = 50`$）：`50` 个微服务，仅按服务聚合只有 `50` 条序列。
2. **实例维 `pod`**（$`D_2 = 40`$）：每服务平均 `40` 个副本，组合升至 $`50 \times 40 = 2,000`$ 条。
3. **路由维 `http_route`**（$`D_3 = 25`$）：每服务 `25` 个路由模板，组合达 $`2,000 \times 25 = 50,000`$ 条。
4. **状态码维 `http_response_status_code`**（$`D_4 = 12`$）：涵盖 `200`/`201`/`204`/`304`/`400`/`401`/`403`/`404`/`409`/`429`/`500`/`503` 共 `12` 种，组合达 $`50,000 \times 12 = 600,000`$ 条。
5. **分桶维 `le`**（$`D_5 = 22`$）：`20` 个有限延迟桶加 `+Inf` 兜底桶及配套 `_sum`、`_count`（共 `22` 条序列/组合，见 [OBS-01](./01-telemetry-math-histograms.md)），总序列瞬间定格在：

$$N_{\text{active}} = 50 \times 40 \times 25 \times 12 \times 22 = 13,200,000 \text{ 条（13.2M）}$$

直接调用本书配套复算脚本 `tools/arith.py cardinality`，分别按常规标签集基准开销 `3072 B/序列`（`3 KiB`） 与包含长标签集及 Go 运行时 GC 余量（默认 `GOGC=100`）的保守估算开销 `4096 B/序列`（`4 KiB`） 逐级核算 [[23]](https://www.robustperception.io/how-much-ram-does-prometheus-2-x-need-for-cardinality-and-ingestion/)：

```bash
# 常规标签集基准（3072 B/序列）逐级连乘复算
$ python3 tools/arith.py cardinality 3072 50 40
active series 2,000, Head RAM 5.9 MiB (0.006 GiB)
$ python3 tools/arith.py cardinality 3072 50 40 25
active series 50,000, Head RAM 146.5 MiB (0.143 GiB)
$ python3 tools/arith.py cardinality 3072 50 40 25 12
active series 600,000, Head RAM 1757.8 MiB (1.717 GiB)
$ python3 tools/arith.py cardinality 3072 50 40 25 12 22
active series 13,200,000, Head RAM 38671.9 MiB (37.766 GiB)

# 含长 K8s 元数据标签与 Go GC 余量口径（4096 B/序列，前三级分别为 7.8 / 195.3 / 2343.8 MiB）
$ python3 tools/arith.py cardinality 4096 50 40 25 12 22
active series 13,200,000, Head RAM 51562.5 MiB (50.354 GiB)

# 叠加一个仅 10 种取值的动态维度（如 client_sdk_version）
$ python3 tools/arith.py cardinality 3072 50 40 25 12 22 10
active series 132,000,000, Head RAM 386718.8 MiB (377.655 GiB)
$ python3 tools/arith.py cardinality 4096 50 40 25 12 22 10
active series 132,000,000, Head RAM 515625.0 MiB (503.540 GiB)
```

对照下图 `fig-02` 的对数坐标阶梯（`4096 B/序列` 口径前三级分别为 `7.8 MiB`、`195.3 MiB`、`2343.8 MiB`）：仅一个 HTTP 直方图指标簇，不含任何非法标签，就已吞掉 `38671.9 MiB`（`37.766 GiB`，约 `37.8 GiB`）至 `51562.5 MiB`（`50.354 GiB`）Head 内存——单这一组指标就足以把 Head 内存推到 `35`～`50 GiB` 量级。在此之上哪怕只加一个 `10` 值枚举标签，活跃序列便跃升至 `132,000,000`（`1.32 亿` > `10^8`）条，所需内存升至 `377.655`～`503.540 GiB`。

![五个正交标签连乘，1320 万序列吞掉 37.8 GiB](assets/07-cardinality-explosion/fig-02.svg)

### 1.2 解剖 `3072`～`4096 B`：Gorilla 压缩救不了 Head 块内存的四个物理原因

不少工程师误以为 Gorilla 将单样本压到 `1.37 B` [[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf) 后内存理应很省。实则 Gorilla 只压缩单条时间线内部的数值流，而高基数制造的是海量「单样本孤立时间线骨架」。对照下图 `fig-03`，翻开 Prometheus `tsdb/head.go` 源码 [[5]](https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/) [[6]](https://ganeshvernekar.com/blog/prometheus-tsdb-queries/)，每条 Head 活跃序列都在堆内常驻四大组件：

1. **`memSeries` 结构体（约 `320`～`480 B`）**：维护 `64` 位序列号 `HeadSeriesRef`、互斥锁、首尾时间戳、乱序指针与切片头；叠加 Go Size Class 对齐与 `GOGC` 标记余量占 `320`～`480 B`。
2. **`Labels` 标签集（约 `600`～`1024 B`）**：K8s 目标默认携带 `8`～`15` 对基础与业务标签，字符串切片引用、哈希值与全局符号表（Symbol Table）字典项均摊约 `600`～`1024 B`。
3. **热写 `headChunk` 缓冲（源码中新建 XOR 块预分配 `128 B`，Robust Perception 估算实际约 `192 B`）**：每条活跃序列保留当前开放 XOR 块（上限 `120` 样本，满块后 `mmap` 映射至 `chunks_head/`，见 [OBS-06](./06-tsdb-gorilla-internals.md)）[[5]](https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/)。哪怕动态 URL 一生只写 1 个样本，仍须预分配块缓冲与 `mmap` 偏移索引。
4. **倒排索引 `MemPostings` 与 `16384` 分片表（约 `1128`～`1312 B`）**：Head 维护全局倒排表 `map[string]map[string][]storage.SeriesRef` [[2]](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/) [[6]](https://ganeshvernekar.com/blog/prometheus-tsdb-queries/)。一条含 `12` 对标签的序列需向 12 条有序链表各插入 `8 B` 引用（含 Go `slice` 扩容余量），并挂入 `tsdb/head.go` 中 `DefaultStripeSize = 1 << 14`（`16384`）个分片锁保护的 `stripeSeries` 哈希槽。

上述分项是本书按结构体与 Go 分配粒度做的粗略拆分，不是 pprof 实测，其中热写块一项按源码只有约 `200 B`。单序列总量以 Robust Perception 的估算为准：每条序列约 `732 B`，每对标签再加 `32 B`，另含两份指标名，Go GC 使总量翻倍 [[23]](https://www.robustperception.io/how-much-ram-does-prometheus-2-x-need-for-cardinality-and-ingestion/)，按此推算 `12` 对标签约 `2.4 KB`；本书取 `3072`～`4096 B` 作为含长标签与运行时余量的保守口径。高基数的本质是对内存倒排索引的元数据放大攻击。

![单条活跃时间线在 Head 块常驻约 3072 至 4096 B](assets/07-cardinality-explosion/fig-03.svg)

### 1.3 【示意】`90` 秒死刑倒计时：一行 `/orders/981723` 或 `user_id` 怎样瞬秒监控集群

设订单服务部署 `40` 个 Pod、挂 `22` 个分桶序列，研发误将裸 `req.URL.Path`（如 `GET /orders/981723`）或 `user_id` 打入标签 [[4]](https://prometheus.io/docs/practices/naming/)：

- 仅 `2,000 QPS` 不重复订单查询，每秒就在集群内创造 $`2,000 \times 22 = 44,000`$ 条新序列；若再叠加 `5,000 QPS` 随机 `404` 爬虫扫描，新序列生成速率升至 $`(2,000 + 5,000) \times 22 = 154,000`$ 条/秒（网关重试复用同一路径，不产生新序列）。
- 短短 `90` 秒（`6` 个 `15 s` 抓取周期），累计新增 `13,860,000` 条唯一序列，按 `3072 B/序列` 需 `39.654 GiB` 堆内存，叠加第 1 章 `37.766 GiB` 基线达 `77.42 GiB`，打爆 `64 GiB` TSDB 节点。
- 紧接着触发 WAL 回放死循环：上千万条毒丸序列定义已落盘 `wal/`，进程重启回放 WAL 时将这些序列重新装入内存，未等开放查询便再次 `OOMKilled` [[3]](https://prometheus.io/docs/prometheus/latest/storage/) [[20]](https://grafana.com/blog/what-are-cardinality-spikes-and-why-do-they-matter/)。Google Monarch 的数据模型同样把时间线拆成 Target Schema（被监控实体）与 Metric Schema（指标及其字段）两部分，并按 target 字符串做字典序分片 [[8]](https://www.vldb.org/pvldb/vol13/p3181-adams.pdf)。

---

## 第 2 章 · Series Churn 序列抖动：为什么并发只有 50 万序列，内存却爆出 1250 万条

排除了 `user_id` 和动态 URL 之后，云原生集群里还有第二类极具迷惑性的隐形内存杀手——High Series Churn（高序列抖动 / 高时间线更替率） [[2]](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/)。故障现场的典型症状是：SRE 查遍所有抓取目标，确认任一时刻全集群正在上报数据的并发活跃序列（Instant Active Series）稳定只有 `500,000` 条（理论仅占 `1.43 GiB`），但监控面板上的 `prometheus_tsdb_head_series` 却高达 `12,500,000` 条，进程 RSS 逼近 `40 GiB`，连最简单的 `rate()` 查询也退化到数十秒超时。

### 2.1 `2h` Head 块驻留机制与 `180 min` 截断回收延迟

Pod 退出销毁后，其时间线无法立刻从内存释放，根源在于 TSDB 的追加写分块机制 [[2]](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/) [[7]](https://ganeshvernekar.com/blog/prometheus-tsdb-compaction-and-retention/)：

1. **历史查询仍需内存寻址**：`0`～`5 min` 存活的批次 `#1`、`55`～`60 min` 的批次 `#12` 与 `115`～`120 min` 的批次 `#24` 销毁后，只要所属 `2h` 窗口尚未落盘生成独立磁盘 `index`，查询过去 `2h` 吞吐就仍须依赖内存里的 `memSeries` 与 `MemPostings` 定位样本。
2. **`120 min` 块边界与 `180 min` 实际截断水位**：对照下图 `fig-04`，默认块跨度 $`T_{\text{block}} = 2\text{ h}`$（`120 min`），但引擎会继续写至 $`1.5 \times T_{\text{block}} = 180\text{ min}`$（`3h`）才将前 `120 min` 切块落盘，随后执行 `Head.truncateMemory()` 回收 `[120, 180] min` 内无新样本的僵尸序列 [[5]](https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/)。因此瞬态序列至少钉死内存 `60`～`180 min`（均值 $`T_{\text{head}} = 2.0\text{ h}`$）。

![5 分钟短命 Pod 退出后，僵尸序列仍钉死 2h Head 内存](assets/07-cardinality-explosion/fig-04.svg)

### 2.2 Series Churn 放大乘数算术：从 `1.43 GiB` 膨胀至 `35.76 GiB`

设实时并发活跃序列为 $`N_{\text{active}}`$，每小时更替率为 $`\rho`$（$`\text{h}^{-1}`$），Head 有效驻留窗口 $`T_{\text{head}} = 2.0\text{ h}`$，单序列开销 `3072 B`，则驻留乘数与总序列数为：

$$M_{\text{churn}} = 1 + \rho \cdot T_{\text{head}}, \qquad N_{\text{head}} = N_{\text{active}} \cdot \left(1 + \rho \cdot T_{\text{head}}\right)$$

用 `tools/arith.py churn` 对并发恒为 `500,000` 条的四类调度场景复算：

```bash
$ python3 tools/arith.py churn 500000 0 2.0 3072     # 静态节点 (0%/h)
churn 1.00x, Head series 500,000, Head RAM 1.43 GiB
$ python3 tools/arith.py churn 500000 1.5 2.0 3072   # 滚动发布 (150%/h)
churn 4.00x, Head series 2,000,000, Head RAM 5.72 GiB
$ python3 tools/arith.py churn 500000 4.0 2.0 3072   # 15 min Spot 轮转 (400%/h)
churn 9.00x, Head series 4,500,000, Head RAM 12.87 GiB
$ python3 tools/arith.py churn 500000 12.0 2.0 3072  # 5 min CronJob (1200%/h)
churn 25.00x, Head series 12,500,000, Head RAM 35.76 GiB
```

同样 `500,000` 条并发序列：静态集群仅占 `1.43 GiB`；`150%/h` 滚动发布升至 `4.00x`（`2,000,000` 条，`5.72 GiB`）；`15 min` Spot 抢占达 `9.00x`（`4,500,000` 条，`12.87 GiB`）；而每 `5 min` 换新的 `CronJob`（$`\rho = 12.0`$，`1200%/h`）在 `2h` 窗口内钉死 `25.00x` 即 `12,500,000` 条序列，吞噬 `35.76 GiB` 内存。

### 2.3 Churn 的次生伤害：倒排求交退化与切块内存尖刺

1. **倒排求交放大 `25` 倍**：查询 `5m` 窗口时，匹配到的 postings 里仍包含已停写的死序列，要逐条按时间范围排除 [[6]](https://ganeshvernekar.com/blog/prometheus-tsdb-queries/)；全量匹配时 `12,500,000` 条中 `96%`（`12,000,000` 条）是死序列，按本书估算，Cache Miss 可将 `40 ms` 查询拖慢至 `3`～`8 s`（未见公开实测）（见 [OBS-09](./09-promql-recording-burnrate.md)）。
2. **`180 min` 切块内存尖刺**：Head 每 `2h` 切块后执行 `truncateMemory`，删除旧 chunk 并对内存索引做垃圾回收 [[5]](https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/)；按本书估算期间瞬时堆内存可再上浮 `20%`～`35%`（未见公开实测），内存贴近上限的实例会出现每 `2h` 一次的周期性 OOM。

用以下三条自监控 PromQL 即可秒级定性 Churn：

```promql
prometheus_tsdb_head_series                                   # 每 2h 锯齿下跌即为典型 Churn
rate(prometheus_tsdb_head_series_created_total[5m])           # 健康 < 100/s；> 2,000/s 为严重泄漏或轮转
rate(prometheus_tsdb_head_series_removed_total[5m])           # 与 created 长期持平说明全是短命 Pod
```

短命 `CronJob` 与 CI Runner 必须剥离随机 `pod` 后缀与 `container_id`，仅保留逻辑任务名 `job_name`，或经流式聚合网关合并后再入库。

---

## 第 3 章 · 第一与第二道护栏：SDK 源头路由收敛与采集抓取端原子熔断

等毒丸样本穿过网络写进 TSDB 的 `stripeSeries` 和 `wal/` 后再清理已经太迟，成本最低的防线位于应用进程内（第一道护栏）与抓取事务提交前（第二道护栏）。

### 3.1 第一道护栏：HTTP 路由模板收敛、404 兜底与 OpenTelemetry `Views`

OpenTelemetry HTTP 指标语义约定（v1.27+）的服务端指标属性里没有 `url.path` 与 `url.query`，并规定 `http.route` 必须是低基数的路由模板（如 `/orders/:id`），不能用 URI 路径顶替 [[9]](https://opentelemetry.io/docs/specs/semconv/http/http-metrics/)。落地时须堵死三个漏点：

1. **路由匹配后再打点，未命中 `404` 统一归入常量桶**：在进入 Router 前打点会回退读取 `req.URL.Path`，遭遇外网扫描随机路径时每个 `404` 都会变成独立时间线；必须在路由匹配后提取模板，未命中请求统一赋值 `http.route="UNMATCHED"`。
2. **用 OpenTelemetry `Views` 执行属性白名单裁剪与分桶收敛**：无需改动插桩库源码，在 `MeterProvider` 用 `View` 白名单仅留 `4` 个核心属性，并将默认 `15`～`22` 个分桶收敛为围绕 SLO 阈值的 `8` 个核心分桶 [[10]](https://opentelemetry.io/docs/specs/otel/metrics/sdk/)。
3. **启用 SDK 基数硬上限（默认 `2000`）**：单 Instrument 突破 `1999` 条属性组合后，新组合自动坍缩进 `otel.metric.overflow="true"` 溢出序列，锁死单进程内存上限 [[10]](https://opentelemetry.io/docs/specs/otel/metrics/sdk/)。

对照下图 `fig-05`，含 `30` 条注册路由的服务经路径归一化（`GET /orders/981723` → `/orders/:id`）、状态码前缀归类（`4` 类：`2xx`/`3xx`/`4xx`/`5xx`）与 `8` 分桶裁剪后，单实例每种 HTTP 方法的直方图恒定为 $`30 \times 4 \times (8 + 1 + 2) = 1,320`$ 条序列（`8` 个边界产生 `9` 个 `le` 桶，另有 `_sum`、`_count`），砍掉 `99%` 以上动态噪声：

![SDK 路由收敛与 OTel Views 在进程内砍掉 99% 动态维](assets/07-cardinality-explosion/fig-05.svg)

以下 Go 代码展示了在 `MeterProvider` 中装配白名单 `View` 与 `2000` 基数门禁的标准写法 [[10]](https://opentelemetry.io/docs/specs/otel/metrics/sdk/)：

```go
// cmd/order-api/metrics.go —— 用 OTel View 锁定白名单属性与 8 个 SLO 核心延迟分桶
httpDurationView := metric.NewView(
	metric.Instrument{Name: "http.server.request.duration"},
	metric.Stream{
		// 白名单过滤：不在列表中的 user_id、url.full、client.address 等高维属性原地丢弃
		AttributeFilter: attribute.NewAllowKeysFilter(
			attribute.Key("http.request.method"),
			attribute.Key("http.route"),
			attribute.Key("http.response.status_class"), // 非 semconv 属性：须在埋点侧由 http.response.status_code 派生，否则状态码会被整体过滤掉
			attribute.Key("service.name"),
		),
		Aggregation: metric.AggregationExplicitBucketHistogram{
			Boundaries: []float64{0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0}, // 8 个分桶边界
		},
	},
)
// 基数上限配置在 MeterProvider 上（SDK v1.38.0 起）：超出 1999 条组合自动折叠进 otel.metric.overflow="true"
meterProvider := metric.NewMeterProvider(
	metric.WithReader(promExporter),
	metric.WithView(httpDurationView),
	metric.WithCardinalityLimit(2000),
)
```

### 3.2 第二道护栏：抓取端 `metric_relabel_configs` 削峰与 `sample_limit` 原子回滚

面对无法立刻改代码的存量服务与第三方 Exporter（如 `cAdvisor`），必须在 Prometheus / VMagent 抓取层或 OTel Collector 网关层部署无侵入拦截网 [[11]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/) [[12]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/filterprocessor)。对照下图 `fig-06`，`scrape_config` 的执行顺序决定了防护效果 [[11]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)：

1. 拉取 `/metrics` 响应（如异常吐出 `200,000` 个样本）；
2. **先跑 `metric_relabel_configs`**：用 `action: drop` 丢弃零查询调试指标，用 `action: labeldrop` 剥离 `container_id`、`uid` 等高抖动键；
3. **后判 `sample_limit` 与 `label_limit`**：清洗后样本 `≤ 15,000` 则正常入库；仍 `> 15,000` 则整批抓取事务原子回滚（零样本写入 Head），将该目标置 `up=0` 并触发告警 [[11]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)。

![抓取端先由 Relabel 削峰，再靠 sample_limit 兜底熔断](assets/07-cardinality-explosion/fig-06.svg)

生产环境标准抓取防护配置与配套 OTel Collector `transform`/`filter` 规则如下 [[11]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/) [[12]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/filterprocessor)：

```yaml
# prometheus.yml —— 抓取层先 Relabel 清洗，再用四项硬门禁阻断毒丸 Pod
scrape_configs:
  - job_name: "kubernetes-pods"
    scrape_interval: 15s
    sample_limit: 15000              # 单 Pod 清洗后超 15,000 样本则整批原子拒收，置 up=0
    label_limit: 30                  # 任一样本超 30 个标签则整次抓取判失败（防宽表属性倾倒）
    label_name_length_limit: 128     # 标签名上限 128 B
    label_value_length_limit: 512    # 标签值上限 512 B（阻断把 SQL / 异常堆栈塞进标签）
    metric_relabel_configs:
      # 1) 剥离高基数动态标签与每次重启必变的容器随机哈希
      - action: labeldrop
        regex: "^(user_id|request_id|trace_id|session_id|container_id|pod_uid)$"
      # 2) 兜底清洗被误上报的裸数字路径：/orders/981723 -> /orders/:id
      - source_labels: [http_route]
        regex: "^(/orders/)[0-9a-fA-F-]{4,}(.*)$"
        replacement: "${1}:id${2}"
        target_label: http_route
      # 3) 丢弃零查询高膨胀调试分桶
      - source_labels: [__name__]
        regex: "^(grpc_io_client_roundtrip_latency_ms_bucket|container_blkio_device_usage_total)$"
        action: drop
```

需要注意一个致命陷阱：使用 `labeldrop` 删除标签时，若原本两条不同时间线在删掉 `container_id` 后变成了完全相同的标签集合，单次抓取内会产生重复样本冲突（Duplicate Sample Timestamp）。因此对于 Counter / Histogram 指标，删除区分度标签前必须确认它们属于冗余一对一附属标签（如 `pod` 与 `pod_uid` 一一对应，删掉 `pod_uid` 不会碰撞）；若要合并多副本维度，必须改走第 4 章的网关流式预聚合。

---

## 第 4 章 · 第三道护栏：多租户网关硬配额与自适应预聚合降维

当企业内部数十个研发团队共用一套集中式时序底座（如 Grafana Mimir、Cortex 或 VictoriaMetrics Cluster，架构详见 [OBS-08](./08-distributed-tsdb-ha.md)）时，仅靠单 Pod `sample_limit: 15000` 仍会出现「蚂蚁搬家式过载」：某个大业务线一次扩容 `300` 个副本，每个副本合法上报 `12,000` 条序列，瞬间就会向共享集群倾泻 `3,600,000` 条新序列，挤占核心支付与网关租户的内存预算。

### 4.1 Mimir v2.14 与 VictoriaMetrics v1.106 四级配额：锁死单指标爆炸半径

现代多租户 TSDB 在写入链路上分层设限：Grafana Mimir v2.14 的 `Distributor` 校验样本速率与标签（`ingestion_rate`、`max_label_names_per_series`），序列数上限 `max_global_series_per_user` / `max_global_series_per_metric` 则由各 `Ingester` 按集群总量折算后执行；VictoriaMetrics v1.106 的 `-maxLabelsPerTimeseries` 在 `vminsert` 生效，`-storage.maxHourlySeries` 在每个 `vmstorage` 节点上单独生效、对所有租户合计，合起来构成四级硬拦截 [[13]](https://grafana.com/docs/mimir/latest/configure/configuration-parameters/) [[15]](https://docs.victoriametrics.com/victoriametrics/single-server-victoriametrics/#cardinality-explorer)（见下图 `fig-07`）：

![多租户 TSDB 用四级硬配额隔离流氓微服务爆炸半径](assets/07-cardinality-explosion/fig-07.svg)

最关键的隔离阀是单指标硬限额 `max_global_series_per_metric: 50000` [[13]](https://grafana.com/docs/mimir/latest/configure/configuration-parameters/)：若只配租户总上限 `max_global_series_per_user: 1500000`，单个失控新埋点打满 `1,500,000` 配额后，同租户核心 SLO 指标的新序列也会被拒收（Mimir 对序列数超限返回 HTTP `400`，客户端不重试，样本直接丢弃）；加上 `50,000` 单指标限额即可单独冻结故障指标，保全其余 `1,450,000` 条配额。配合 VictoriaMetrics `-storage.maxHourlySeries=600000` 与 `-maxLabelsPerTimeseries=30` [[15]](https://docs.victoriametrics.com/victoriametrics/single-server-victoriametrics/#cardinality-explorer)，还能直接拦下 `5 min` 短命容器造成的 `600,000` 条/h 轮转洪峰。Mimir 热加载配额示例如下 [[13]](https://grafana.com/docs/mimir/latest/configure/configuration-parameters/)：

```yaml
# mimir-runtime-limits.yaml —— 按租户分级热更新基数护栏
overrides:
  tenant-checkout-prod:
    ingestion_rate: 250000                  # 每秒样本写入上限 250k samples/s
    ingestion_burst_size: 500000            # 突发桶容量 500k samples
    max_global_series_per_user: 1500000     # 租户全局活跃序列硬顶 1,500,000 条
    max_global_series_per_metric: 50000     # 单指标硬顶 50,000 条，隔离失控新埋点
    max_label_names_per_series: 30          # 单序列最多 30 个标签
    max_label_value_length: 512             # 标签值最大 512 B
```

### 4.2 自适应指标预聚合（Adaptive Metrics）：四层叠加后序列较基线削减 `72%`

Grafana Adaptive Metrics 按仪表盘、告警、Recording Rule 与查询的实际使用情况，把指标分成未使用、部分使用和在用三类，并对未使用指标中贡献基数最多的维度给出聚合建议 [[16]](https://grafana.com/docs/grafana-cloud/observe-and-act/adaptive-telemetry/adaptive-metrics/) （例如大盘只查 `sum by (service, http_route)`，底层却存着 `40` 个 `pod` × `12` 种状态码明细）。结合 Mimir `/prometheus/api/v1/cardinality/label_names` [[14]](https://grafana.com/docs/mimir/latest/references/http-api/#cardinality-analysis) 或 VictoriaMetrics Cardinality Explorer [[15]](https://docs.victoriametrics.com/victoriametrics/single-server-victoriametrics/#cardinality-explorer) 比对查询审计日志，即可在写入网关开启自适应流式预聚合 [[16]](https://grafana.com/docs/grafana-cloud/observe-and-act/adaptive-telemetry/adaptive-metrics/) [[19]](https://web.archive.org/web/20220714165559/https://eng.uber.com/m3/)，入库前流式剥离未引用维度。

对照下图 `fig-08`，第 1 章那套 `50` 服务集群（裸埋点 `1,320` 万条、稳态 `37.77 GiB`、`50%/h` 发布峰值 `75.53 GiB` 击穿 `64 GiB` 节点 OOM）经四层治理后：SDK 收敛压至 `24.03` / `48.07 GiB`（`840` 万条）→ 抓取重写压至 `17.17` / `34.33 GiB`（`600` 万条）→ 网关配额压至 `14.88` / `29.75 GiB`（`520` 万条）→ 自适应聚合较基线削减 `72%` 至 `369.6` 万条（`3,696,000` 条），稳态内存降至 `10.57 GiB`（`arith.py` 精确值 `10.574 GiB`），发布峰值降至 `21.15 GiB`。

![四层护栏叠加自适应预聚合，稳态内存从 37.77 压至 10.57 GiB](assets/07-cardinality-explosion/fig-08.svg)

---

## 第 5 章 · 第四道护栏与故障复盘：把无界高维信号送回 Exemplar 与列式引擎

拦截高基数标签并不牺牲单户排障能力，核心原则是按基数规模把「毫秒级聚合报警」与「亿级实体下钻」分流到物理索引匹配的引擎。

### 5.1 第四道护栏：`TSDB 标签` × `Histogram Exemplar` × `列式日志/链路` 分流

对照下图 `fig-09`，三类底座各司其职 [[4]](https://prometheus.io/docs/practices/naming/) [[17]](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md)：

1. **TSDB 时序标签（单维 `≤ 100`～`1,000`）**：仅存 `service`、`zone`、`status_class` 等有界维度，以 `3072`～`4096 B/序列` 常驻堆换取毫秒级 `O(1)` 烧钱率评估。
2. **OpenMetrics Histogram Exemplar（承载 $`10^{12}`$ 级 `trace_id`，零倒排膨胀）**：直方图更新 `le` 桶时附带采样锚点（规范限制标签总长 `≤ 128` 字符）[[17]](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md)，存于独立定长环形缓冲区（如 `100,000` 槽），完全不进 `memSeries` 与 `MemPostings`，支持从 P99 毛刺 `O(1)` 一跳打开慢 Trace（见 [OBS-15](./15-exemplars-signal-correlation.md)）。
3. **列式日志与链路库（承载 $`10^8`$～$`10^{10}`$ 级 `user_id` / `container_id`）**：ClickHouse、Loki 与 Tempo 采用 ZSTD 列存落盘加稀疏主键与 Bloom 跳块索引（见 [OBS-11](./11-columnar-log-engines.md)），亿级 `user_id` 常驻内存近乎为零，秒级完成单户下钻。

![高基数维度按基数规模分流至指标、Exemplar 与列式日志](assets/07-cardinality-explosion/fig-09.svg)

### 5.2 高基数与遥测过载公开案例复盘

- **【厂商公告】Kubernetes 系统组件指标基数门禁** [[22]](https://kubernetes.io/docs/concepts/cluster-administration/system-metrics/)：Kubernetes 官方文档写明，带无界维度的指标会让被插桩组件出现内存问题。SIG Instrumentation 为此提供指标稳定性分级与 `--allow-metric-labels`（或 `--allow-metric-labels-manifest`）按指标配置标签值白名单，白名单外的取值记为 `unexpected`，并计入 `cardinality_enforcement_unexpected_categorizations_total` [[22]](https://kubernetes.io/docs/concepts/cluster-administration/system-metrics/)。
- **【公开事故】Cloudflare 2023 年 11 月 2 日控制面与分析底座级联故障** [[21]](https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/)：俄勒冈 `PDX-04` 设施掉电导致单中心 `Kafka` / `ClickHouse` 分析集群离线，控制面切流至灾备站后遭遇重试洪峰（需紧急启用 API 限流），且高可用集群中部分服务依赖只部署在 `PDX-04` 的 Kafka 与 ClickHouse；控制面大部分于 11 月 2 日 17:57 UTC 在欧洲灾备站恢复，原始日志等服务直到 11 月 4 日 04:25 UTC 才全部恢复 [[21]](https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/)（独立元监控见 [OBS-05](./05-meta-monitoring-plane.md)）。
- **【公开事故】Uber M3 摄入时聚合（2018 年工程博客）** [[19]](https://web.archive.org/web/20220714165559/https://eng.uber.com/m3/)：Uber 2018 年公开介绍，M3 当时存有超过 66 亿条时间序列，每秒聚合 5 亿个指标、只把约 2,000 万个聚合结果写入 M3DB；它按 rollup 规则在摄入时跨维度聚合，而不是等查询时再聚合 [[19]](https://web.archive.org/web/20220714165559/https://eng.uber.com/m3/)。

---

## 第 6 章 · Runbook：TSDB 高基数内存爆炸与 Series Churn 止血清单

线上收到 `PrometheusTSDBHeadSeriesHigh`、Mimir Ingester 内存超 `80%` 或写入报 `HTTP 429` 时，按以下 12 步量化清单执行诊断与止血：

- [ ] **1. 调取 `/api/v1/status/tsdb` 定位 Top-10 罪魁指标与高基数标签**：执行 `curl -s http://localhost:9090/api/v1/status/tsdb | jq '.data | {topMetrics: .seriesCountByMetricName[:10], topLabels: .labelValueCountByLabelName[:10], topMemLabels: .memoryInBytesByLabelName[:10]}'` [[18]](https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats)。判据：单指标序列 `> 100,000` 或非实例标签唯一值 `> 5,000` 即为泄漏源（严禁对过载实例跑 `{__name__=~".+"}` 全表扫描）。
- [ ] **2. 区分「静态笛卡尔积爆炸」与「动态 Series Churn 抖动」**：查询 `rate(prometheus_tsdb_head_series_created_total[5m])` 与 `prometheus_tsdb_head_series / sum(scrape_samples_post_metric_relabeling)`。判据：新建速率 `> 2,000 series/s` 或驻留/抓取样本比 `> 3.0`，判定为短命 Pod 轮转（如 `5 min` CronJob）或动态 URL 注入。
- [ ] **3. 定位吐出海量样本的「毒丸 Target」**：执行 `topk(10, scrape_samples_post_metric_relabeling)` 与 `topk(10, scrape_series_added)`。判据：单目标样本 `> 15,000` 或单次新增序列 `> 500`，立即定位 `job`/`instance` 回滚或下发 Relabel 止血。
- [ ] **4. 紧急下发 `metric_relabel_configs` 热加载止血**：对失控指标配置 `action: labeldrop` 或 `action: drop`，执行 `curl -X POST http://localhost:9090/-/reload` [[11]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)。判据：`60 s` 内 `rate(prometheus_tsdb_head_series_created_total[1m])` 降至 `< 100 series/s`（已驻留死序列待下次 `2h` 切块后释放）。
- [ ] **5. 巡检抓取任务 `sample_limit` 与 `label_limit` 覆盖率**：扫描全部 `scrape_configs` 与 `ServiceMonitor`。判据：覆盖率达 `100%`（常规服务 `sample_limit` `10,000`～`15,000`，核心网关审批上限 `50,000`），`label_limit` 设 `30`，`label_value_length_limit` 设 `512`。
- [ ] **6. 核查 HTTP / RPC 路由归一化与 `404` 兜底桶**：调用 `/api/v1/label/http_route/values` 统计唯一值 [[9]](https://opentelemetry.io/docs/specs/semconv/http/http-metrics/)。判据：单服务路由基数 `≤ 注册路由数 + 2`（常 `< 200`），禁现 `/orders/981723` 数字片段；未命中 `404` 统一收敛至 `UNMATCHED`。
- [ ] **7. 审计 OpenTelemetry SDK `Views` 与溢出告警**：查询 `sum by (service_name) ({otel_metric_overflow="true"})` [[10]](https://opentelemetry.io/docs/specs/otel/metrics/sdk/)。判据：溢出序列数恒为 `0`；大于 `0` 说明突破默认 `2000` 组合上限，须用 `View` 白名单裁剪冗余属性。
- [ ] **8. 治理短命 `CronJob` 与 CI Pod 的 `25x` Churn**：核查高 Churn 命名空间标签。判据：生命周期 `< 30 min` 的批任务严禁携带随机 `pod`、`pod_ip`、`container_id` 入库，必须在采集端 `labeldrop` 随机后缀或经流式聚合网关合并。
- [ ] **9. 校准 Mimir / VictoriaMetrics 四级多租户硬配额**：核验 `max_global_series_per_user`（`1,500,000`）、`max_global_series_per_metric`（`50,000`）与 `-storage.maxHourlySeries`（`600,000`）[[13]](https://grafana.com/docs/mimir/latest/configure/configuration-parameters/) [[15]](https://docs.victoriametrics.com/victoriametrics/single-server-victoriametrics/#cardinality-explorer)。判据：监控 `cortex_discarded_samples_total`，单指标触顶时确保同租户核心 SLO 指标 `0` 丢包。
- [ ] **10. 破解 WAL 回放 `OOMKilled` 重启死循环**：TSDB 吃进 `10^8` 毒丸序列陷入启动回放死锁时 [[3]](https://prometheus.io/docs/prometheus/latest/storage/)。判据与处置：严禁全删 `data/`。优先临时将 `memory.limits` 扩 `2x` 并配 `GOMEMLIMIT`（`85%` 上限）撑过回放切块；无余量则隔离备份最末几个毒丸 `wal/` 段后再拉起。
- [ ] **11. 周期性清退 `30` 天零查询僵尸序列**：每月比对 Cardinality Analysis API [[14]](https://grafana.com/docs/mimir/latest/references/http-api/#cardinality-analysis) 与查询审计日志。判据：零查询序列占比压至 `< 20%`；启用自适应流式预聚合或 Native Histogram 回收零查询维度占用的 Head 内存（第 4 章算例四层叠加后序列较基线降 `72%`）[[16]](https://grafana.com/docs/grafana-cloud/observe-and-act/adaptive-telemetry/adaptive-metrics/)。
- [ ] **12. 验证高维字段向 Exemplar 与列式日志分流**：扫描标签名正则 `user_id|uid|order_id|trace_id|span_id|email|ip`。判据：TSDB 标签检出数为 `0`；核验 `prometheus_tsdb_exemplar_exemplars_appended_total` 持续增长（标签 `≤ 128` 字符 [[17]](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md)），从告警跳入慢 Trace 耗时 `< 5 s`。

## 延伸阅读

- 📎 [OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](./01-telemetry-math-histograms.md)：经典 `22` 个 `le` 分桶的基数乘法代价，以及稀疏指数 Native Histogram 的降维算术。
- 📎 [OBS-06｜时序与高基数｜时序引擎内部解剖：Gorilla 双重增量与 XOR 压缩、倒排索引（Postings）、WAL 回放内存峰值与块合并](./06-tsdb-gorilla-internals.md)：深入 `headChunk`、`MemPostings` 归并求交、WAL 回放与 `2h` 块 Compaction 源码。
- 📎 [OBS-08｜时序与高基数｜分布式时序底座架构：Thanos/Mimir/VictoriaMetrics 读写分片、对象存储块去重、查询扇出保护与预聚合](./08-distributed-tsdb-ha.md)：当合法业务突破单机 `1,500` 万序列后，如何靠哈希环分片、去重与扇出门禁扩展至亿级规模。
- 📎 [OBS-11｜日志与链路｜从倒排索引到列式日志引擎：Elasticsearch 段内存膨胀、ClickHouse/Loki 稀疏索引、Bloom Filter 与冷热分层](./11-columnar-log-engines.md)：为什么 `user_id` 迁入 ClickHouse 或 Loki 后，亿级高基数字段不再撑爆内存。
- 📎 [OBS-15｜持续剖析与关联｜多维信号一跳闭环：Exemplar 从分位数毛刺跳进慢 Trace、Span Profiles 绑定火焰图与 K8s 事件对齐](./15-exemplars-signal-correlation.md)：OpenMetrics `Exemplar` 从 SDK 自动注入 `trace_id` 到面板一跳串联慢链路的落地细节。
- 📎 [OBS-20｜AI 遥测与成本｜可观测性 FinOps 与价值治理：采集/跨区流量/存储全链路单价、零查询僵尸指标清退、动态降采样与 ROI 核算](./20-observability-finops.md)：清退 `60%`～`80%` 零查询高基数指标的商业单价与基础设施 ROI 复算。

## 参考文献

[1] Tuomas Pelkonen, Scott Franklin, Justin Teller, Paul Cavallaro, Qi Huang, Justin Meza & Kaushik Veeraraghavan. Gorilla: A Fast, Scalable, In-Memory Time Series Database. Proceedings of the VLDB Endowment, Vol. 8, No. 12 (2015) [https://www.vldb.org/pvldb/vol8/p1816-teller.pdf](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)

[2] Fabian Reinartz. Writing a Time Series Database from Scratch (2017) [https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/)

[3] Prometheus Authors. Prometheus Documentation — Local Storage, In-Memory Head Block & Operational Aspects (2024) [https://prometheus.io/docs/prometheus/latest/storage/](https://prometheus.io/docs/prometheus/latest/storage/)

[4] Prometheus Authors. Metric and Label Naming Best Practices — Cardinality and Label Usage Guidelines (2024) [https://prometheus.io/docs/practices/naming/](https://prometheus.io/docs/practices/naming/)

[5] Ganesh Vernekar. Prometheus TSDB (Part 1): The Head Block (2020) [https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/](https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/)

[6] Ganesh Vernekar. Prometheus TSDB (Part 5): Queries (2021) [https://ganeshvernekar.com/blog/prometheus-tsdb-queries/](https://ganeshvernekar.com/blog/prometheus-tsdb-queries/)

[7] Ganesh Vernekar. Prometheus TSDB (Part 6): Compaction and Retention (2021) [https://ganeshvernekar.com/blog/prometheus-tsdb-compaction-and-retention/](https://ganeshvernekar.com/blog/prometheus-tsdb-compaction-and-retention/)

[8] Colin Adams, Luis Alonso, Benjamin Atkin, John Banning, Sumeer Bhola, Rick Buskens et al. Monarch: Google's Planet-Scale In-Memory Time Series Database. Proceedings of the VLDB Endowment, Vol. 13, No. 12 (2020) [https://www.vldb.org/pvldb/vol13/p3181-adams.pdf](https://www.vldb.org/pvldb/vol13/p3181-adams.pdf)

[9] OpenTelemetry Authors. Semantic Conventions for HTTP Client and Server Metrics — Low-Cardinality `http.route` Requirement (v1.27+) (2024) [https://opentelemetry.io/docs/specs/semconv/http/http-metrics/](https://opentelemetry.io/docs/specs/semconv/http/http-metrics/)

[10] OpenTelemetry Authors. OpenTelemetry Metrics SDK Specification — Views, Attribute Filtering, and Stream Cardinality Limits (2024) [https://opentelemetry.io/docs/specs/otel/metrics/sdk/](https://opentelemetry.io/docs/specs/otel/metrics/sdk/)

[11] Prometheus Authors. Prometheus Configuration — `scrape_config` (`sample_limit`, `label_limit`) and `metric_relabel_configs` (2024) [https://prometheus.io/docs/prometheus/latest/configuration/configuration/](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)

[12] OpenTelemetry Collector Authors. Filter Processor & Transform Processor Documentation for OTTL Metric Filtering (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/filterprocessor](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/filterprocessor)

[13] Grafana Labs. Grafana Mimir Configuration Parameters — Per-Tenant Limits (`max_global_series_per_user` & `max_global_series_per_metric`) (2024) [https://grafana.com/docs/mimir/latest/configure/configuration-parameters/](https://grafana.com/docs/mimir/latest/configure/configuration-parameters/)

[14] Grafana Labs. Grafana Mimir Cardinality Analysis HTTP API (`label_names` & `label_values`) (2024) [https://grafana.com/docs/mimir/latest/references/http-api/#cardinality-analysis](https://grafana.com/docs/mimir/latest/references/http-api/#cardinality-analysis)

[15] VictoriaMetrics Authors. VictoriaMetrics Cardinality Explorer & Series Limiter (`-storage.maxHourlySeries` & `-maxLabelsPerTimeseries`) (2024) [https://docs.victoriametrics.com/victoriametrics/single-server-victoriametrics/#cardinality-explorer](https://docs.victoriametrics.com/victoriametrics/single-server-victoriametrics/#cardinality-explorer)

[16] Grafana Labs. Grafana Adaptive Metrics — Aggregating Unused and High-Cardinality Time Series (2024) [https://grafana.com/docs/grafana-cloud/observe-and-act/adaptive-telemetry/adaptive-metrics/](https://grafana.com/docs/grafana-cloud/observe-and-act/adaptive-telemetry/adaptive-metrics/)

[17] Richard Hartmann et al. OpenMetrics Specification v1.0 — Exemplars Format and 128-Rune Length Constraint (CNCF) (2022) [https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md)

[18] Prometheus Authors. Prometheus HTTP Querying API — TSDB Stats (`/api/v1/status/tsdb`) (2024) [https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats](https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats)

[19] Rob Skillington. M3: Uber's Open Source, Large-scale Metrics Platform for Prometheus. Uber Engineering Blog (2018) [https://web.archive.org/web/20220714165559/https://eng.uber.com/m3/](https://web.archive.org/web/20220714165559/https://eng.uber.com/m3/)

[20] Mary Sitzenstatter. What are cardinality spikes and why do they matter? Grafana Labs Blog (2022) [https://grafana.com/blog/what-are-cardinality-spikes-and-why-do-they-matter/](https://grafana.com/blog/what-are-cardinality-spikes-and-why-do-they-matter/)

[21] Cloudflare Engineering. Post-Mortem on Cloudflare Control Plane and Analytics Outage on November 2, 2023 (2023) [https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/](https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/)

[22] Kubernetes Authors. Metrics For Kubernetes System Components — Metric cardinality enforcement (`--allow-metric-labels`) [https://kubernetes.io/docs/concepts/cluster-administration/system-metrics/](https://kubernetes.io/docs/concepts/cluster-administration/system-metrics/)

[23] Brian Brazil. How much RAM does Prometheus 2.x need for cardinality and ingestion? Robust Perception (2019) [https://www.robustperception.io/how-much-ram-does-prometheus-2-x-need-for-cardinality-and-ingestion/](https://www.robustperception.io/how-much-ram-does-prometheus-2-x-need-for-cardinality-and-ingestion/)

---

上一篇：[OBS-06｜时序与高基数｜时序引擎内部解剖：Gorilla 双重增量与 XOR 压缩、倒排索引（Postings）、WAL 回放内存峰值与块合并](./06-tsdb-gorilla-internals.md) · [目录](./README.md) · 下一篇：[OBS-08｜时序与高基数｜分布式时序底座架构：Thanos/Mimir/VictoriaMetrics 读写分片、对象存储块去重、查询扇出保护与预聚合](./08-distributed-tsdb-ha.md)

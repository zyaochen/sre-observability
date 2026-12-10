# OBS-11｜日志与链路｜从倒排索引到列式日志引擎：Elasticsearch 段内存膨胀、ClickHouse/Loki 稀疏索引、Bloom Filter 与冷热分层

> 🎯 **这篇文档解决什么问题**：上篇（`OBS-10`）在采集边缘拦截了容器 `stdout` 阻塞与字段爆炸，但当每日 `10 TB` 乃至 `100 TB/day`（`30 d` 裸量 `3,000 TB`）的 JSON 日志汇入存储时，为什么沿用 Elasticsearch 全文倒排索引会把单副本体积反推至原始日志的 `1.2x–2.0x`（按 `1.5x` 计双副本高达 `9,000 TB`），并在 `30 GiB` JVM 压缩指针堆墙前被迫堆叠 `> 180` 台节点？为什么切向 Grafana Loki 的「仅索引标签流」或 ClickHouse / VictoriaLogs / Quickwit 的「排序列存 + ZSTD」能压降 `8x` 至 `10x–20x`，把 `10 TB/day` 月度存储与跨可用区复制总账单从 `$75,000.00/mo` 砍到 `$825.00/mo`？砍掉倒排表后，百亿行大海捞针搜 `trace_id` 怎样靠 `8,192` 行稀疏主键与 `10 bit/词项` Bloom Filter 跳过 `99.18%` 无关块、守住 `200–800 ms` 延迟？为什么给 `"ERROR"` 或 `"timeout"` 建 Bloom Filter 反而越建越慢？本文拆开三代日志引擎的段格式、压缩算术、跳数索引失效边界与 NVMe + S3 冷热分层架构。
>
> 使用方式：评估 Elasticsearch 百 TB 级写放大与 `32 GiB` JVM 堆墙读第 1 章；核算 Loki 流块与 ClickHouse 列式 ZSTD 压缩成本及迁移案例读第 2 章；设计 `ORDER BY` 排序键、Bloom Filter 位宽与规避高频词陷阱读第 3 章；落地本地 NVMe 热层 + S3 冷层与慢查询熔断读第 4 章；巡检止血对照第 5 章 12 条量化 Runbook。

## 导读 · 先给结论

本篇与 `OBS-06`～`OBS-08` 共同镇守高基数与存储引擎维度，并为 `OBS-20` 的信噪比与单位成本治理奠定单价底座。应用日志单行含高精度时间戳、上下文标签、堆栈与 `trace_id`（`500 B`–`2 KiB`）。把全文检索引擎当成 PB 级日志仓，错配在于读写倾斜度相差四个数量级——生产日志超 `99%` 写入后直至 `30 d` 过期从未被查，被检索的窗口不足 `1%`：

1. **全文倒排索引预付 `1.2x–2.0x` 空间税与 `30 GiB` 堆税**：Lucene 同时写入 FST 词典、Postings、DocValues 与 `_source` [[1]](https://lucene.apache.org/core/9_11_0/core/org/apache/lucene/codecs/lucene99/package-summary.html) [[3]](https://www.elastic.co/docs/deploy-manage/production-guidance/optimize-performance/disk-usage)。`100 TB/day`、`30 d`（`3,000 TB` 裸量）按 `1.5x` × 双副本占 `9,000 TB`；受 `32 GiB` 压缩指针边界（官方建议堆不超过约 `26–30 GB`）与每节点默认 `1,000` 个分片上限制约 [[2]](https://www.elastic.co/docs/deploy-manage/production-guidance/optimize-performance/size-shards)，被迫铺开 `> 180` 台节点，段合并吞噬 `50%` IOPS。
2. **「仅索引标签（Loki）」与「排序列存（ClickHouse）」砍掉全文倒排表**：Loki 仅索引低基数流标签（`< 1 MB/day`），流块直传对象存储 [[8]](https://grafana.com/docs/loki/latest/get-started/architecture/)，压缩比约 `5x–8x`（Loki 文档估 `1 MB` 压缩块约对应 `5 MB`、视压缩最多约 `10 MB` 原始日志 [[9]](https://grafana.com/docs/loki/latest/get-started/labels/bp-labels/)）；ClickHouse、VictoriaLogs 按列拆分同构类型、Quickwit 把索引 Split 放在对象存储上，靠 `LowCardinality` 字典与 `ZSTD`，本文按 `10x–20x` 压缩估算（公开数据：Shopee 链路数据未调优 `1:8` [[6]](https://clickhouse.com/blog/seeing-the-big-picture-shopees-journey-to-distributed-tracing-with-clickhouse)，Uber 日志表 `3x`、个别 `30x` [[4]](https://www.uber.com/us/en/blog/logging/)）[[10]](https://www.vldb.org/pvldb/vol17/p3731-schulze.pdf) [[11]](https://docs.victoriametrics.com/victorialogs/keyconcepts/) [[12]](https://quickwit.io/docs/overview/architecture)。`10 TB/day` 留存 `30 d` 切至 `12:1` 列存后，月度存储与跨区传输账单从 `$75,000.00/mo` 降至 `$825.00/mo`（Uber 把每个区域 `20+` 套 ELK 集群换成 ClickHouse，Cloudflare 把 HTTP 分析从 Citus（PostgreSQL）换成 ClickHouse，Shopee 用 ClickHouse 存链路数据，eBay 把 OLAP 事件从 Druid 迁到 ClickHouse [[4]](https://www.uber.com/us/en/blog/logging/) [[5]](https://blog.cloudflare.com/http-analytics-for-6m-requests-per-second-using-clickhouse/) [[6]](https://clickhouse.com/blog/seeing-the-big-picture-shopees-journey-to-distributed-tracing-with-clickhouse) [[7]](https://innovation.ebayinc.com/stories/ou-online-analytical-processing/)）。
3. **无倒排表大海捞针靠「稀疏主键 + 块级 Bloom Filter」闭环**：MergeTree 每 `8,192` 行抽一条主键标记常驻内存 [[16]](https://clickhouse.com/docs/guides/clickhouse/data-modelling/sparse-primary-indexes)，按基数由低到高排为 `ORDER BY (ServiceName, SeverityText, toStartOfMinute(Timestamp))`；高基数 `trace_id` 挂 `tokenbf_v1` 跳数索引 [[19]](https://clickhouse.com/docs/concepts/features/performance/skip-indexes/skipping-indexes)，每词项 `10 bit`（`k = 7` 哈希）即可跳过 `99.18%` 无关颗粒（假阳性 `0.82%`）[[18]](https://dl.acm.org/doi/10.1145/362686.362692)。
4. **Bloom Filter 对高频公共词完全失效**：`"ERROR"`、`"timeout"`、`"POST"` 在每 `8,192` 行内必现，`100%` 颗粒真命中，读位图沦为纯额外开销；高频维度须拆成独立低基数列走主键或 `PREWHERE` [[20]](https://clickhouse.com/docs/concepts/features/performance/prewhere)。
5. **NVMe 热层（`0–3 d`）与 S3 冷层（`4–30 d`）解耦算力与容量**：本地 NVMe 扛高频合并与热查，满 `3 d` 经 `TTL MOVE TO VOLUME` 下沉 S3，满 `30 d` 整分区 `DROP` 零 I/O 淘汰 [[21]](https://clickhouse.com/docs/reference/engines/table-engines/mergetree-family/mergetree#table_engine-mergetree-multiple-volumes) [[22]](https://clickhouse.com/docs/guides/oss/deployment-and-scaling/separation-storage-compute)，配 `max_bytes_to_read = 50 GiB` 熔断无界冷扫 [[23]](https://clickhouse.com/docs/concepts/features/configuration/settings/query-complexity)。

---

## 第 1 章 · 全文倒排索引在百 TB 日志场景的三大物理墙

在日增几百 GB 的中小集群中，Elasticsearch（底层为 Apache Lucene）凭借开箱即用的任意词检索统治了早期 ELK 栈。一旦微服务规模跨过 `10 TB/day`～`100 TB/day` 门槛，全文检索引擎为低延迟随机词项查询所设计的底层数据结构，会在磁盘空间、JVM 堆内存与后台 IOPS 三个维度同时撞墙 [[2]](https://www.elastic.co/docs/deploy-manage/production-guidance/optimize-performance/size-shards) [[4]](https://www.uber.com/us/en/blog/logging/)。

![全文倒排索引膨胀至原始体积 1.5 倍并在百 TB 撞穿堆内存墙](assets/11-columnar-log-engines/fig-01.svg)

### 1.1 四份冗余数据结构：为什么 `1 GB` 裸日志落盘变成 `1.2–2.0 GB`

结构化 JSON 日志写入 Elasticsearch 分片时，默认动态映射与分词器在每个不可变 Lucene 段（Segment）内同时生成四套物理文件 [[1]](https://lucene.apache.org/core/9_11_0/core/org/apache/lucene/codecs/lucene99/package-summary.html) [[3]](https://www.elastic.co/docs/deploy-manage/production-guidance/optimize-performance/disk-usage)：

1. **原始行存档 `_source`（`.fdt`/`.fdx`）**：为原样展示整行 JSON，Lucene 默认（`BEST_SPEED`）将完整文本连同重复键名按约 `80 KB` 一个 chunk、`8 KB` 一块用 LZ4 压缩存盘；行内混杂异构类型，难以跨行消除冗余。
2. **分词词典（`.tim`/`.tip` FST Term Index）**：分词器按空白与标点切碎 `message`、URL、堆栈与 `trace_id`。每次请求的唯一 ID、耗时与十六进制地址令词项基数线性爆炸，FST 索引迅速膨胀。
3. **倒排链表与位置（`.doc`/`.pos` Postings）**：每个词项关联文档号差值数组；若未改 `index_options: docs`，还额外记录词频与精确词位置（Positions），仅 `.pos` 即可吞掉裸日志 `20%–35%` 体积。
4. **列式正排（`.dvd`/`.dvm` DocValues）与 BKD 树（`.kdd`）**：倒排表不支持 `GROUP BY` 或排序，所有 `keyword` 与数值字段又被复制一份列式 DocValues 与多维 BKD 树。

四套结构叠加后，即便启用 `best_compression`（现行 Elasticsearch 用 ZSTD，早期版本为 DEFLATE；官方日志数据集实验比默认省约 `28%` 存储），单副本落盘按本文估算取裸 JSON 的 `1.2x–2.0x`（算例取 `1.5x`；这是估算不是引用实测，实际倍率随映射、`_source` 与 codec 变化）。对照图 1 的 `100 TB/day`、保留 `30 d` 基准：

$$
V_{\text{raw}} = 100\text{ TB/day} \times 30\text{ d} = 3{,}000\text{ TB}\quad(\text{3.0 PB 裸日志})
$$

按单副本 `1.5x` 计单份索引达 `4,500 TB`；生产开启 `number_of_replicas: 1`（`1` 主 + `1` 副独立分词合并），物理磁盘直接翻倍至 `9,000 TB`。这等于为占比不到 `1%` 的任意词全文检索，迫使 `100%` 日志承担 `3` 倍于裸体积的双副本存储与双份分词 CPU 开销。

### 1.2 `30 GiB` JVM 压缩指针墙、段内存常驻与后台合并写放大

比磁盘账单更先击穿防线的是 JVM 堆内存墙与 GC 停顿 [[2]](https://www.elastic.co/docs/deploy-manage/production-guidance/optimize-performance/size-shards)。64 位 HotSpot JVM 在 `-Xmx` 小于 `32 GiB` 时启用压缩对象指针（Compressed OOPs），用 `32-bit` 偏移寻址，每个对象引用从 `8 B` 压到 `4 B`；一旦跨过 `32 GiB` 退化为 `64-bit` 宽指针，`-Xmx=40g` 可容纳的有效对象数反而少于 `-Xmx=30g`。因此 Elastic 官方建议 `Xms`/`Xmx` 不超过压缩指针阈值：多数系统 `26 GB` 以内安全，部分系统可到 `30 GB` [[26]](https://www.elastic.co/docs/reference/elasticsearch/jvm-settings)。

在这 `30 GiB` 堆内，写入缓冲、Bulk 队列、Fielddata 缓存与数千分片的段元数据剧烈争抢 [[2]](https://www.elastic.co/docs/deploy-manage/production-guidance/optimize-performance/size-shards)：

- **分片上限锁死单机密度**：`refresh_interval: 1s` 每秒刷出新段，后台 TieredMergePolicy 持续合并小段。即便 FST 主体已迁入堆外 `mmap`，SegmentReader、动态字段映射（详见 `OBS-10`）与 LiveDocs 仍在堆内占固定开销。官方建议单分片 `10–50 GB`，集群默认每节点最多 `1,000` 个非冻结分片（`cluster.max_shards_per_node`）：`9,000 TB` 按 `50 GB`/分片切出 `180,000` 个分片，按 `1,000` 分片/节点上限，集群至少要铺开 `180` 台数据节点。
- **段合并抢占与 Old GC 雪崩**：后台段合并持续重写磁盘，吞噬 `50%` 以上本地 IOPS；故障期拉取大跨度高基数 `terms` 聚合极易推高老年代触发 `> 10 s` Old GC 停顿，导致节点心跳超时掉线与跨可用区分片重平衡风暴。

---

## 第 2 章 · 架构范式转移：仅索引标签（Loki）vs 排序列式压缩（ClickHouse）

看清「为 `1%` 查询给 `100%` 文本建全文倒排表」的代价后，2018 年以来开源可观测社区演化出两条截然不同的破局路线：一条以 Grafana Loki 为代表，彻底抛弃日志正文索引，只索引容器流标签 [[8]](https://grafana.com/docs/loki/latest/get-started/architecture/)；另一条以 ClickHouse、VictoriaLogs 为代表，将 OLAP 列式存储、同构类型编码与轻量跳数索引引入日志底座（Quickwit 仍为每个 Split 建倒排索引，只是把 Split 放在对象存储上、查询节点无状态） [[10]](https://www.vldb.org/pvldb/vol17/p3731-schulze.pdf) [[11]](https://docs.victoriametrics.com/victorialogs/keyconcepts/) [[12]](https://quickwit.io/docs/overview/architecture)。

![列式排序压缩兼具 12 倍体积缩减与亚秒级任意字段聚合](assets/11-columnar-log-engines/fig-02.svg)

### 2.1 三代引擎架构对照：Grafana Loki 标签流块与 ClickHouse 列式分块

对照图 2 在 `100 TB/day`、`30 d` 留存（`3,000 TB` 裸量）下的三代引擎边界：

1. **第一代：全文倒排索引（Elasticsearch / OpenSearch）**：全字段构建 FST + Postings，体积倍率 `1.2x–2.0x`（按 `1.5x` 单份容量 `4,500 TB`）。命中词典单点定位 `50–200 ms`，但亿行聚合易触发 Fielddata 熔断，百 TB 级写放大与内存成本失控。
2. **第二代：仅索引标签流（Grafana Loki + S3 Chunks）**：只提取 `{namespace="prod", app="checkout"}` 这类低基数标签生成 `64-bit` 流指纹，日索引体积 `< 1 MB/day`；同流日志拼成 `1–2 MiB` 文本块压缩直传 S3，压缩比 `5x–8x`（按 `8x` 单份容量 `375.00 TB`，借 S3 持久性免除引擎层双副本）[[8]](https://grafana.com/docs/loki/latest/get-started/architecture/)。
   - **Loki 标签红线与全扫边界**：严禁把 `trace_id`、`user_id`、`ip` 塞进流标签 [[9]](https://grafana.com/docs/loki/latest/get-started/labels/bp-labels/)，否则每个用户裂变出仅几行日志的微型 Chunk，引发 S3 `PUT` 风暴与压缩失效。遵守低基数原则后，若未知所属服务而跨全站 `10 TB` 裸扫 `{env="prod"} |= "4f9a2c8e"`，Loki 只能靠数百 Querier 分片并发拉取 S3 块暴力解压，受限于网卡与解压核数。
3. **第三代：排序列存 + 块级跳数索引（ClickHouse / VictoriaLogs / Quickwit）**：按 OTel 日志模型 [[14]](https://opentelemetry.io/docs/specs/otel/logs/data-model/) 拆成独立物理列并排序写盘，仅维护每 `8,192` 行一条的稀疏主键与块级 Bloom Filter，按本文 `10x–20x` 压缩估算（按 `12x` 单份容量仅 `250.00 TB`）[[10]](https://www.vldb.org/pvldb/vol17/p3731-schulze.pdf) [[15]](https://clickhouse.com/docs/guides/use-cases/observability/build-your-own/integrating-opentelemetry)。查 `trace_id` 跳过 `99.18%` 无关块，`200–800 ms` 返回；跑亿行 `GROUP BY` 聚合时根本不碰占体积 `80%` 的 `Body` 列，用 SIMD 直扫紧凑整数列亚秒返回。（VictoriaLogs 把每个字段按列存成独立数据块，并用 Bloom Filter 跳过不含目标词的块 [[25]](https://docs.victoriametrics.com/victorialogs/faq/)；Quickwit 仍为每个 Split 建 Tantivy 倒排索引，Split 存在对象存储上，靠 hotcache 让无状态 Searcher 约 `60 ms` 打开一个 Split [[12]](https://quickwit.io/docs/overview/architecture)。）

### 2.2 全链路存储与跨区传输成本算术（`tools/arith.py log_cost`）

多可用区（Multi-AZ）云原生环境下，日志底座月度账单由存储介质月租与跨可用区汇聚流量费（AWS 跨 AZ 按每个方向 `$0.01/GB` 计费，发出端与接收端各收一次，每 GB 实付约 `$0.02`；下文算例只计单向 `$0.01/GB`，实际跨区费约为算例的 `2` 倍，详见 `OBS-20`）组成。采集网关（`OBS-03`）开启批次 `ZSTD` 压缩后再跨区传输，可在网络与磁盘两端同时获益。

设日均裸日志量为 $`V_{\text{day}}`$（`TB/day`），留存天数为 $`D`$（`d`），压缩比为 $`R`$，对象存储月单价为 $`P_{\text{store}}`$（`$/TB-mo`），跨区流量单价为 $`P_{\text{az}}`$（`$/GB`）。`30` 天月度持久化容量 $`S_{\text{col}}`$、存储月费 $`C_{\text{store}}`$、未压缩跨区费 $`C_{\text{net,raw}}`$ 与端到端 ZSTD 总成本 $`C_{\text{total}}`$ 满足：

$$
S_{\text{col}} = \frac{V_{\text{day}} \cdot D}{R}, \qquad C_{\text{store}} = S_{\text{col}} \cdot P_{\text{store}}
$$

$$
C_{\text{net,raw}} = V_{\text{day}} \times 30 \times 1000 \times P_{\text{az}}, \qquad C_{\text{total}} = C_{\text{store}} + \frac{C_{\text{net,raw}}}{R}
$$

![列式 ZSTD 将月度存储与跨区传输总成本压降两个数量级](assets/11-columnar-log-engines/fig-03.svg)

调用 `tools/arith.py log_cost` 对 `10 TB/day`、`30 d` 留存（`300 TB` 裸量，S3 `$23/TB-mo`、GP3 SSD `$80/TB-mo`、跨 AZ `$0.01/GB`）复算图 3 五组数字：

```bash
$ python3 tools/arith.py log_cost 10 30 8 23 0.01
columnar 37.50 TB ($862.50/mo), raw cross-AZ $3,000.00/mo, ZSTD total $1,237.50/mo
$ python3 tools/arith.py log_cost 10 30 12 23 0.01
columnar 25.00 TB ($575.00/mo), raw cross-AZ $3,000.00/mo, ZSTD total $825.00/mo
$ python3 tools/arith.py log_cost 10 30 15 23 0.01
columnar 20.00 TB ($460.00/mo), raw cross-AZ $3,000.00/mo, ZSTD total $660.00/mo
```

逐行核对图 3（尚未计入计算节点节省）：
- **ES 全文双副本热盘（`1.5x × 2 = 900 TB` GP3）**：存储 `$72,000` + 原始跨区 `$3,000`，合计 `$75,000.00/mo`；
- **未压缩裸存 S3 + 原始跨区复制（`300 TB`）**：存储 `$6,900` + 跨区 `$3,000`，合计 `$9,900.00/mo`；
- **Loki 对象存储流块（`8:1` ZSTD）**：落盘 `37.50 TB`（存储 `$862.50` + 跨区 `$375.00`），合计 `$1,237.50/mo`；
- **ClickHouse 排序列存（`12:1`～`15:1` ZSTD）**：`12:1` 基线落盘 `25.00 TB`（存储 `$575.00` + 跨区 `$250.00`），合计 `$825.00/mo`；高同构 `15:1` 落盘 `20.00 TB`（存储 `$460.00` + 跨区 `$200.00`），仅 `$660.00/mo`，较双副本热盘压降 `90.9x`～`113.6x`。放大 `10` 倍至 `100 TB/day`（`log_cost 100 30 12 23 0.01`），月账单亦从 `$750,000/mo` 缩至 `$8,250.00/mo`（`250.00 TB` 存储 `$5,750.00/mo` + 跨区 `$2,500.00/mo`）。

### 2.3 为什么列式存储 + ZSTD 能压出 `10x–20x`：信息熵拆解与四起公开迁移案例

行式 JSON 块做 Gzip/LZ4 普遍停在 `4x–6x`，而 ClickHouse MergeTree 按列压缩通常更高（本文按 `10x–20x` 估算；公开数据：Shopee 链路数据未调优 `1:8` [[6]](https://clickhouse.com/blog/seeing-the-big-picture-shopees-journey-to-distributed-tracing-with-clickhouse)，Uber 日志表 `3x`、个别 `30x` [[4]](https://www.uber.com/us/en/blog/logging/)），关键在于滑动窗口（`32–128 KiB`）内的同构字节局部性（图 4）。

![按列拆解同构类型并经排序字典编码达成 10 至 20 倍压缩](assets/11-columnar-log-engines/fig-04.svg)

行式 JSON 把时间戳、键名与长异常栈交错混排，推远相邻行相同字段的匹配距离；列存先拆为独立 `.bin` 列文件，再在 `ZSTD(1)` 前叠加类型专用编码 [[17]](https://clickhouse.com/docs/reference/data-types/lowcardinality)：
1. **`Timestamp` 列（`DateTime64(9) CODEC(DoubleDelta, ZSTD(1))`）**：按服务与分钟排序后，相邻 `8,192` 行二阶时间差趋零，落盘 `< 2 B/行`。
2. **`ServiceName` / `SeverityText`（`LowCardinality(String)`）**：将重复枚举字符串映射为紧凑整数索引，叠加主键排序后的连续相同值，游程编码（RLE）压出超 `100x` 压缩比。
3. **`Body` 与属性列（`CODEC(ZSTD(1))`）**：同一服务的连续 `8,192` 行共享日志模板与异常栈前缀，RFC 8878 `ZSTD(1)` 以有限状态熵消除 `> 90%` 重复字节，且解压很快（格式见 RFC 8878 [[13]](https://datatracker.ietf.org/doc/html/rfc8878)；zstd 官方 README 的 lzbench 测试里 `zstd -1` 单线程解压约 `1,550 MB/s`，Core i7-9700K [[27]](https://github.com/facebook/zstd#benchmarks)）。

四家大规模互联网企业的公开迁移报告印证了列式收益：
- **【公开事故】Uber（每个区域 `20+` 套 ELK 集群迁 ClickHouse，2021 年工程博客）**[[4]](https://www.uber.com/us/en/blog/logging/)：用无固定 Schema 的 ClickHouse 集群（`ReplicatedMergeTable` 双副本 + 类型化键值数组列 + 针对 `5%` 高频查询字段的自适应物化列）替代每个区域 `20+` 套 Elasticsearch 集群与 `50+` 条 Logstash 管道，获得 `3x–30x` 压缩比，单节点吞吐达 `300,000 logs/s`（约 ES 的 `10x`）。
- **【公开事故】Cloudflare（`6,000,000 req/s` HTTP 分析管道，2018 年工程博客）**[[5]](https://blog.cloudflare.com/http-analytics-for-6m-requests-per-second-using-clickhouse/)：把 2014 年起基于 Citus（PostgreSQL）的 HTTP 分析管道换成 ClickHouse：每秒 `600 万` 请求的日志由 Go 消费者解析、提取 `100+` 个字段，写入 `36` 节点三副本 ClickHouse 集群，由物化视图生成聚合；全部管道合计平均每秒写入约 `1,100 万` 行。
- **【公开事故·媒体报道】Shopee（分布式链路与观测列存演进，ClickHouse 官方用户案例）**[[6]](https://clickhouse.com/blog/seeing-the-big-picture-shopees-journey-to-distributed-tracing-with-clickhouse)：将大规模分布式链路追踪迁至 ClickHouse 后，在 SSD 上对超 `300 亿` 行数据按 `trace_id` 检索可在秒级返回。
- **【公开事故】eBay（每分钟 `10 亿` 事件 OLAP 迁 ClickHouse，2020 年工程博客）**[[7]](https://innovation.ebayinc.com/stories/ou-online-analytical-processing/)：将每分钟约 `10 亿` 条应用健康事件的实时分析管线从 Apache Druid 迁至 Kubernetes 上的 ClickHouse（配合分片与物化视图），基础设施规模缩减逾 `90%`。

---

## 第 3 章 · 无倒排表的大海捞针：稀疏主键、`8,192` 行颗粒与 Bloom Filter 算术

砍掉全文倒排表省下九成存储后，值班排障需在 `10 亿` 行（`1,000,000,000` 行）日志中搜一个 `trace_id` 或 `order_id` 并守住 `200–800 ms` 响应。列式引擎靠「三层渐进剪枝 + 两阶段列延迟物化」达成这一目标（图 5）[[16]](https://clickhouse.com/docs/guides/clickhouse/data-modelling/sparse-primary-indexes) [[19]](https://clickhouse.com/docs/concepts/features/performance/skip-indexes/skipping-indexes)。

![稀疏主键与跳数索引三层剪枝免除倒排表达成亚秒定位](assets/11-columnar-log-engines/fig-05.svg)

### 3.1 `ORDER BY` 排序键准则：为什么高精度 `Timestamp` 放第一列会让稀疏索引失效

ClickHouse MergeTree 的最小物理读取单元为颗粒（Granule），默认 `index_granularity = 8192`（每 `8,192` 行一个颗粒）[[16]](https://clickhouse.com/docs/guides/clickhouse/data-modelling/sparse-primary-indexes)。稀疏主键文件 `primary.cidx` 每隔 `8,192` 行抽取第 `0` 行主键值写入一条索引标记（Mark）。单分区 `10 亿` 行产生的标记数 $`M`$ 为：

$$
M = \left\lceil \frac{1{,}000{,}000{,}000}{8{,}192} \right\rceil = 122{,}071\text{ 个标记}
$$

`122,071` 个标记体积 `< 4 MiB`（索引体积缩小 `8,192` 倍），常驻内存微秒级二分定位，再经 `.cmrk2` 映射至 `.bin` 列块偏移。但剪枝效率完全取决于 `ORDER BY` 列顺序：

- **反模式 `ORDER BY (Timestamp, ServiceName)`**：每秒写入 `500,000` 行时，`8,192` 行仅跨 `16.4 ms`，混杂全部 `300` 个服务的日志。查询近 `15 min`（`PARTITION BY toDate` 已跳开 `29 d` 旧分区）且 `ServiceName = 'checkout'` 时，该窗口内每个颗粒都散落着几行 `checkout`，颗粒跳过率 `< 5%`，被迫读出全部颗粒且压缩比腰斩。
- **黄金准则：低基数过滤列放前面，排序时间放粗**（官方 OTel 默认表为 `ORDER BY (ServiceName, SeverityText, toUnixTimestamp(Timestamp), TraceId)`，越靠前的列过滤越快；下式把时间截断到分钟桶是本文的取舍）[[15]](https://clickhouse.com/docs/guides/use-cases/observability/build-your-own/integrating-opentelemetry)：

$$
\text{ORDER BY }\bigl(\text{ServiceName},\ \text{SeverityText},\ \text{toStartOfMinute(Timestamp)},\ \text{Timestamp}\bigr)
$$

同服务、同级别的日志紧密聚合成连续颗粒，二分查找一步跳过其余 `299` 个服务的数据块，同时最大化列内游程压缩。

### 3.2 生产级 OpenTelemetry 日志表 DDL：列编码、跳数索引与 `PREWHERE` 协同

结合 OpenTelemetry 日志数据模型 [[14]](https://opentelemetry.io/docs/specs/otel/logs/data-model/) 与 ClickHouse 官方可观测 Schema 最佳实践 [[15]](https://clickhouse.com/docs/guides/use-cases/observability/build-your-own/integrating-opentelemetry)，下面给出一份列式日志建表 DDL 示例（已预留第 4 章的 `hot_to_cold` 分层卷策略）。注意现行 ClickHouse 文档已把 `tokenbf_v1` / `ngrambf_v1` 标为 Deprecated，全文检索推荐改用 `text` 索引 [[19]](https://clickhouse.com/docs/concepts/features/performance/skip-indexes/skipping-indexes)；官方 OTel 默认表对 `TraceId` 用的是 `bloom_filter(0.001)` [[15]](https://clickhouse.com/docs/guides/use-cases/observability/build-your-own/integrating-opentelemetry)：

```sql
CREATE TABLE otel_logs
(
    Timestamp          DateTime64(9) CODEC(DoubleDelta, ZSTD(1)),
    TimestampDate      Date DEFAULT toDate(Timestamp),
    TraceId            String CODEC(ZSTD(1)),
    SpanId             String CODEC(ZSTD(1)),
    SeverityText       LowCardinality(String) CODEC(ZSTD(1)),
    SeverityNumber     UInt8 CODEC(ZSTD(1)),
    ServiceName        LowCardinality(String) CODEC(ZSTD(1)),
    HostName           LowCardinality(String) CODEC(ZSTD(1)),
    Body               String CODEC(ZSTD(1)),
    ResourceAttributes Map(LowCardinality(String), String) CODEC(ZSTD(1)),
    LogAttributes      Map(LowCardinality(String), String) CODEC(ZSTD(1)),

    -- 块级数据跳过索引（Data Skipping Indexes）
    INDEX idx_ts_minmax Timestamp TYPE minmax GRANULARITY 1,
    INDEX idx_trace_id  TraceId TYPE tokenbf_v1(16384, 7, 0) GRANULARITY 1,
    INDEX idx_body_tok  Body TYPE tokenbf_v1(32768, 7, 0) GRANULARITY 2,
    INDEX idx_uri_ngram LogAttributes['http.route'] TYPE ngrambf_v1(4, 32768, 7, 0) GRANULARITY 2
)
ENGINE = MergeTree
PARTITION BY TimestampDate
ORDER BY (ServiceName, SeverityText, toStartOfMinute(Timestamp), Timestamp)
TTL TimestampDate + INTERVAL 3 DAY TO VOLUME 'cold',
    TimestampDate + INTERVAL 30 DAY DELETE
SETTINGS index_granularity = 8192,
         storage_policy = 'hot_to_cold',
         ttl_only_drop_parts = 1;
```

注意查询执行引擎的两阶段过滤机制 `PREWHERE` [[20]](https://clickhouse.com/docs/concepts/features/performance/prewhere)：当稀疏主键与跳数索引筛选出幸存的 `0.82%` 颗粒后，引擎并不会傻傻地把占磁盘体积 `80%` 的 `Body` 和 `LogAttributes` 宽列同步解压出来，而是先单独读取并扫描极窄的过滤谓词列（如 `TraceId = '4bf92f3577b34da6a3ce929d0e0e4736'`），只有颗粒内有行匹配，才去读取并解压该颗粒对应的 `Body` 列块。这使整颗粒都未命中时的宽列解压开销归零。

### 3.3 Bloom Filter 跳数索引算术：位宽 $`b`$、最优哈希数 $`k`$ 与颗粒跳过率（`tools/arith.py bloom_skip`）

`TraceId` 与 `Body` 中的 `order_id` 基数达数十亿，放入 `ORDER BY` 会打碎同构压缩。ClickHouse 在每 `G` 个颗粒（`GRANULARITY G`，`G = 1` 为 `8,192` 行，`G = 2` 为 `16,384` 行）上构建紧凑位图——Bloom Filter 跳数索引（`tokenbf_v1` / `ngrambf_v1`）[[18]](https://dl.acm.org/doi/10.1145/362686.362692) [[19]](https://clickhouse.com/docs/concepts/features/performance/skip-indexes/skipping-indexes)。

设单索引块内去重后的唯一词项数为 $`n`$，分配给该块的位图总比特数为 $`m = 8 \times \text{size\_bytes}`$，则每词项分配位宽为 $`b = m / n`$（`bits/elem`）。按 Bloom (1970) 推导 [[18]](https://dl.acm.org/doi/10.1145/362686.362692)，最优哈希数 $`k^*`$ 与查询不在块内词项时的假阳性率 $`p_{\text{fp}}`$ 为：

$$
k^* = \mathrm{round}(b \cdot \ln 2) \approx \mathrm{round}(0.6931 \cdot b), \qquad p_{\text{fp}}(b, k) = \left(1 - e^{-k / b}\right)^{k}
$$

因假阴性恒为 `0`，无关颗粒被一步跳过的概率（颗粒跳过率）严格等于 $`S_{\text{skip}} = 1 - p_{\text{fp}}`$。

![每词项分配 10 比特即可让 Bloom 过滤器跳过 99.18% 无关颗粒](assets/11-columnar-log-engines/fig-06.svg)

用 `tools/arith.py bloom_skip` 对 $`b \in \{4, 6, 8, 10, 12, 16\}`$ 逐点复算图 6 曲线：

```bash
$ for b in 4 6 8 10 12 16; do echo -n "b=$b -> "; python3 tools/arith.py bloom_skip $b; done
b=4 -> k=3 hashes, false positive 14.69%, granule skip 85.31%
b=6 -> k=4 hashes, false positive 5.61%, granule skip 94.39%
b=8 -> k=6 hashes, false positive 2.16%, granule skip 97.84%
b=10 -> k=7 hashes, false positive 0.82%, granule skip 99.18%
b=12 -> k=8 hashes, false positive 0.31%, granule skip 99.69%
b=16 -> k=11 hashes, false positive 0.05%, granule skip 99.95%
```

据此敲定生产定参准则：
1. **过窄区（`b = 4`，`k = 3`）**：假阳性 `14.69%`（跳过 `85.31%`）；升至 `b = 6`（`k = 4`）与 `b = 8`（`k = 6`）时跳过率达 `94.39%`（假阳性 `5.61%`）与 `97.84%`（假阳性 `2.16%`）。
2. **黄金甜点（`b = 10`，`k = 7`）**：每词项仅 `10 bit`（`1.25 B`），假阳性降至 `0.82%`，跳过 `99.18%` 无关颗粒。以 `GRANULARITY 1`（`8,192` 行）计，每行只有一个 `TraceId`，唯一词项最多 $`n = 8{,}192`$；设 `size_bytes = 16384`（$`b = 16\text{ bits/elem}`$，`k = 7` 时假阳性约 `0.07%`），均摊每行仅增 `2 B` 索引；按 `b = 10` 的 `0.82%` 估算，即可把 `100 GiB` 列扫描压至 `0.82 GiB`，单查稳定在 `200–800 ms`。
3. **递减区（`b = 12`，`k = 8` 跳过 `99.69%` / 假阳性 `0.31%`；`b = 16`，`k = 11` 跳过 `99.95%` / 假阳性 `0.05%`）**：$`b > 12`$ 后位图 I/O 与哈希开销逼近残余解压耗时，推荐锁定 `b = 10`～`12`（`k = 7`～`8`）。

### 3.4 为什么 Bloom Filter 对 `"ERROR"` 或 `"timeout"` 等高频词彻底失效？

给 `Body` 挂上 `tokenbf_v1` 后搜冷门单号飞快，但执行 `hasToken(Body, 'ERROR')` 或 `Body LIKE '%timeout%'` 反而比无索引慢 `15%`——根源在于块级位图只回答「这 `8,192` 行整体是否含该词」，不定位具体行（图 7）。

![跳数索引仅加速跨块稀疏词，查高频公共词会退化为全盘空转](assets/11-columnar-log-engines/fig-07.svg)

设目标词在单行出现的概率为 $`p_{\text{row}}`$，则 `8,192` 行颗粒内真实出现至少一次的概率为：

$$
P_{\text{hit}} = 1 - \left(1 - p_{\text{row}}\right)^{8{,}192}
$$

- **跨块稀疏词（左上黄金象限：`trace_id` / `order_id` / `req_id`）**：千万行仅现 `5` 行（$`p_{\text{row}} = 5 \times 10^{-7}`$），真实颗粒覆盖率 `< 0.1%`～`0.41%`，其余颗粒按 `99.18%` 跳过率一步淘汰，配 `GRANULARITY 1–2` 亚秒命中。
- **高频公共词（右上失效象限：`"ERROR"` / `"timeout"` / `"POST"`）**：哪怕全站错误率仅 `0.2%`（$`p_{\text{row}} = 0.002`$），颗粒真实命中率亦高达 $`1 - 0.998^{8{,}192} \approx 100\%`$（远超 `> 95%`）。`100%` 颗粒均真含该词，位图跳过率为 `0%`，白读位图后再解压全部数据块。
- **子串模糊陷阱（左下与右下象限：`ngrambf_v1`）**：搜路径片段 `'/v2/checkout/pay'` 需配 `4-gram` `ngrambf_v1(4, ...)` 并将位图扩至 `32–64 KiB` [[19]](https://clickhouse.com/docs/concepts/features/performance/skip-indexes/skipping-indexes)；查询词短于 `4` 字符自动旁路失效，而搜 `LIKE '%err%'` 或 `'%200%'` 会因高频短子串塞满位图令假阳性逼近 `100%`，须靠 `max_bytes_to_read` 熔断兜底。高频维度一律拆为独立 `LowCardinality` 列走主键或 `PREWHERE`。

---

## 第 4 章 · NVMe 热层 + S3 零拷贝冷层架构与慢查询熔断护栏

列式压缩把 `100 TB/day`（`30 d`）的单份体积压到了 `250.00 TB`，但如果把 `30 d` 数据全放在单价 `$80/TB-mo` 的本地企业级 NVMe 或高 IOPS 云盘上，并且为了高可用在两个副本节点各自存一份本地盘，磁盘闲置成本依然可观。日志查询具有极强的时间衰减局部性（Temporal Locality）：按经验（本文估计，未引用统计），`> 90%` 的实时排障与告警下钻只查最近 `15 min`～`24 h`，`3 d` 以前的历史日志仅用于合规审计、月度复盘或跨周回归比对。

![本地 NVMe 抗热写热查，满 3 天异步零拷贝下沉 S3 省八成成本](assets/11-columnar-log-engines/fig-08.svg)

### 4.1 多卷存储策略（`hot_nvme` → `cold_s3`）：算力与持久层解耦

ClickHouse 通过多卷存储策略（Multi-Volume Storage Policy）与 S3-Backed MergeTree 将本地高速 NVMe 与廉价对象存储无缝缝合在同一张逻辑表内（图 8）[[21]](https://clickhouse.com/docs/reference/engines/table-engines/mergetree-family/mergetree#table_engine-mergetree-multiple-volumes) [[22]](https://clickhouse.com/docs/guides/oss/deployment-and-scaling/separation-storage-compute)：

```xml
<clickhouse>
  <storage_configuration>
    <disks>
      <hot_nvme>
        <path>/var/lib/clickhouse/hot/</path>
        <keep_free_space_bytes>107374182400</keep_free_space_bytes> <!-- 预留 100 GiB 防合并满盘 -->
      </hot_nvme>
      <s3_raw>
        <type>s3</type>
        <endpoint>https://s3.us-east-1.amazonaws.com/obs-logs-prod/parts/</endpoint>
        <use_environment_credentials>true</use_environment_credentials>
      </s3_raw>
      <cold_s3>
        <type>cache</type>
        <disk>s3_raw</disk>
        <path>/var/lib/clickhouse/s3_cache/</path>
        <max_size>500Gi</max_size>
        <cache_on_write_operations>0</cache_on_write_operations>
      </cold_s3>
    </disks>
    <policies>
      <hot_to_cold>
        <volumes>
          <hot><disk>hot_nvme</disk></hot>
          <cold><disk>cold_s3</disk></cold>
        </volumes>
        <move_factor>0.15</move_factor>
      </hot_to_cold>
    </policies>
  </storage_configuration>
</clickhouse>
```

对照图 8 拆解四项关键机制：
1. **微批写入防 `Too many parts` 风暴**：每次 `INSERT` 产生独立 Part 目录；逐条直写会迅速推高单分区活跃 Part 数：超过 `parts_to_delay_insert` 开始延迟写入，超过 `parts_to_throw_insert` 报 `Too many parts` 拒写（23.3 LTS 及以前默认 `150` / `300`，23.8 LTS 起默认 `1,000` / `3,000`） [[24]](https://clickhouse.com/docs/concepts/features/operations/insert/asyncinserts)。应在采集网关攒满 `1–5 s`（`10,000–100,000` 行/批）写入，或开启服务端 `async_insert=1`。
2. **`0–3 d` 本地 NVMe 吸收合并与热查**：高频排序归并与近 `15 min` 故障排查（命中页缓存 `300 ms` 返回）全部留在本地 NVMe，零 S3 请求费。
3. **满 `3 d` 下沉 S3 与 `4–30 d` 冻结**：Part 满 `3 d` 触发 `TTL ... TO VOLUME 'cold'` 顺序上传到 `cold_s3` 磁盘（官方文档明确不建议用 `prefer_not_to_merge` 禁止冷层合并，称其有害） [[21]](https://clickhouse.com/docs/reference/engines/table-engines/mergetree-family/mergetree#table_engine-mergetree-multiple-volumes)；开源版 ReplicatedMergeTree 下各副本在 S3 上各存一份（官方指南是每个节点一个 S3 桶；零拷贝复制默认关闭且文档写明未达生产可用） [[22]](https://clickhouse.com/docs/guides/oss/deployment-and-scaling/separation-storage-compute)。
4. **整块 `TTL DROP` 零 I/O 淘汰**：开启 `ttl_only_drop_parts = 1` 按天分区后，满 `30 d` 直接删除整块元数据或批量清理 S3 对象（`TTL DROP`），零重写 I/O。本地盘仅存 `10%` 热数据，综合存储成本约省 `77%`（对比 `30 d` 双副本全放 `$80/TB-mo` 本地盘：热层 `2 × 10% × 80` + 冷层 `90% × 23` = `36.7` 对 `160`，未计 `500 GiB` 缓存盘）；冷查经稀疏索引定位偏移后发 `Range GET` 拉入本地 `500 GiB` `s3_cache` 缓存复用。

### 4.2 查询扫描熔断器与动态 JSON 列膨胀门禁

为防漏写 `ServiceName` 的 `30 d` 无界查询打爆 S3 与节点内存，需在只读 Profile 部署查询复杂度熔断器 [[23]](https://clickhouse.com/docs/concepts/features/configuration/settings/query-complexity)：

```sql
CREATE SETTINGS PROFILE obs_log_query_guard SETTINGS
    max_bytes_to_read = 53687091200,  -- 读取的未压缩数据累计超 50 GiB 即抛错（逐个数据块检查）
    read_overflow_mode = 'throw',
    force_index_by_date = 1,          -- 强制带日期分区条件
    max_memory_usage = 17179869184,
    max_execution_time = 30
TO obs_grafana_reader;
```

ClickHouse 先做完分区、稀疏主键与跳数索引裁剪，再在读取过程中逐个数据块累计 `max_bytes_to_read` 统计的未压缩字节，超过 `50 GiB` 即抛错中止；它不是在发起磁盘或 S3 I/O 前按预估量拦截，已读的部分照样产生 I/O。同时须管控动态 JSON 子列爆炸：自由塞入随机键名会在单 Part 裂变出 `> 1,000` 个动态子列文件致后台 Merge OOM；应将核心字段提为顶层列，长尾属性放入 `Map(String,String)`（`Map(LowCardinality(String), String)`）或锁死 `JSON(max_dynamic_paths=256)`（上限 `256` 路）[[15]](https://clickhouse.com/docs/guides/use-cases/observability/build-your-own/integrating-opentelemetry)。

![五类列式日志引擎生产故障的量化阈值与根治参数对照](assets/11-columnar-log-engines/fig-09.svg)

图 9 汇总了主键首列放纳秒时间（跳过率 `< 5%`）、高频小批写入（活跃 Part 超过 `parts_to_throw_insert` 报 `Too many parts`，早期默认 `300`、23.8 LTS 起 `3,000`）、高频词建 Bloom 索引（`100%` 颗粒真命中）、动态 JSON 无上限（子列 `> 1,000`）与无界冷扫（预估扫 `> 50 GiB`）五类故障的阈值与根治参数。

---

## 第 5 章 · Runbook：日志引擎压缩退化、索引失效与冷热分层排障清单

排障前先在 ClickHouse 节点执行以下两条系统表诊断 SQL，一分钟摸清各列真实压缩比、活跃 Part 水位与跳数索引命中率 [[10]](https://www.vldb.org/pvldb/vol17/p3731-schulze.pdf) [[16]](https://clickhouse.com/docs/guides/clickhouse/data-modelling/sparse-primary-indexes)：

```sql
-- 1. 按物理列核验真实压缩比与磁盘占比（揪出压缩破功的高熵列或动态列）
SELECT
    column,
    formatReadableSize(sum(column_data_compressed_bytes)) AS comp_size,
    formatReadableSize(sum(column_data_uncompressed_bytes)) AS uncomp_size,
    round(sum(column_data_uncompressed_bytes) / nullIf(sum(column_data_compressed_bytes), 0), 2) AS ratio
FROM system.parts_columns
WHERE active AND database = 'default' AND table = 'otel_logs'
GROUP BY column
ORDER BY sum(column_data_compressed_bytes) DESC
LIMIT 10;

-- 2. 用 EXPLAIN indexes = 1 静态验证某条慢查询在分区、主键与 Bloom 索引三层的颗粒裁剪率
EXPLAIN indexes = 1
SELECT Timestamp, Body FROM otel_logs
WHERE Timestamp >= now() - INTERVAL 1 HOUR
  AND ServiceName = 'checkout'
  AND TraceId = '4bf92f3577b34da6a3ce929d0e0e4736';
```

线上巡检与故障止血逐条核验以下 12 项量化门禁：

- [ ] **1. 巡检整表综合压缩比**：查 `system.parts_columns` 的 `uncompressed_bytes / compressed_bytes`。判据：OTel 日志稳定在 `10x–20x`（Loki 流块 `5x–8x`）；跌破 `6x` 排查主键失序或高熵随机串。
- [ ] **2. 审计 `ORDER BY` 前缀基数梯度**：核查日志表主键定义。判据：前两列必须为基数 `< 10,000` 的枚举列（`ServiceName`、`SeverityText`）配 `toStartOfMinute(Timestamp)`；禁止纳秒 `Timestamp` 置首列致跳过率 `< 5%`。
- [ ] **3. 监控单分区活跃 Part 水位**：采集 `MaxPartCountForPartition`。判据：稳态 `< 80`；超 `150`（23.3 LTS 及以前默认 `150` 起延迟写入、`300` 报 `Too many parts`；23.8 LTS 起默认 `1,000` / `3,000`）立即核查网关攒批 `1–5 s`（`10,000–100,000` 行/批）或开 `async_insert=1`。
- [ ] **4. 严控 Loki 流标签基数**：采集 `loki_ingester_streams_created_total`。判据：单租户活跃流 `< 100,000`、单块均值 `≥ 512 KiB`，禁将 `trace_id`、`user_id`、`ip` 放入标签 [[9]](https://grafana.com/docs/loki/latest/get-started/labels/bp-labels/)。
- [ ] **5. 核算 Bloom Filter 位宽**：按单块去重词项数运行 `tools/arith.py bloom_skip`。判据：位宽 `b ≥ 10 bits/elem`、`k = 7`（跳过率 `≥ 99.18%`，假阳性 `≤ 0.82%`）；跳过率 `< 90%` 时扩充字节数或收紧 `GRANULARITY` 至 `1`。
- [ ] **6. 清退高频公共词上的无效跳数索引**：审计 `system.data_skipping_indices`。判据：`8,192` 行覆盖率 `> 50%` 的维度（`"ERROR"`、`"POST"`、`"timeout"`）一律提为 `LowCardinality` 列，删除冗余位图。
- [ ] **7. 拦截短子串 `ngrambf_v1` 旁路查询**：校验挂载 `ngrambf_v1(4, ...)` 列的 `LIKE` 长度。判据：检索框强制输入 `≥ 4` 字符，阻断短串旁路触发全表解压。
- [ ] **8. 限制半结构化动态子列数**：核查 `JSON` 或 `Map` 列配置。判据：锁定 `max_dynamic_paths ≤ 256`（或用 `Map(LowCardinality(String), String)`），防止子列 `> 1,000` 个导致合并 OOM。
- [ ] **9. 守护 `hot_nvme` 空闲水位与冷迁进度**：查 `system.disks` 空闲率。判据：热盘空闲 `≥ 20%`（保留 `≥ 100 GiB`），确认 `3 d` 到期块准时迁入 `cold_s3`（不要开启 `prefer_not_to_merge`，官方文档称其有害）。
- [ ] **10. 开启 `ttl_only_drop_parts` 零重写淘汰**：核查表 `SETTINGS` 与按天分区。判据：`ttl_only_drop_parts = 1`，`30 d` 到期直接整块 `DROP`，零重写 I/O。
- [ ] **11. 监控 S3 缓存命中率与 `Range GET` 速率**：采集 `FilesystemCacheHitRatio`。判据：本地 `s3_cache` 命中率 `≥ 75%`，单前缀 S3 `GET` `< 1,500 req/s`。
- [ ] **12. 锁死只读账号 `max_bytes_to_read` 熔断器**：核验查询角色 Profile。判据：强制开启 `force_index_by_date = 1`、`max_execution_time ≤ 30` 与 `max_bytes_to_read ≤ 50 GiB`，在读取累计超限时中止无界冷扫。

## 延伸阅读

- 📎 [OBS-03｜信号与采集｜采集网关流水线与背压控制：OTel Collector 批处理、memory_limiter 防 OOM、本地磁盘队列与一致性路由](./03-collector-pipeline-backpressure.md)：写入端攒满 `1–5 s`（`10,000–100,000` 行/批）并开启端到端 ZSTD 跨区传输的网关队列配置。
- 📎 [OBS-06｜时序与高基数｜时序引擎内部解剖：Gorilla 双重增量与 XOR 压缩、倒排索引（Postings）、WAL 回放内存峰值与块合并](./06-tsdb-gorilla-internals.md)：对比指标精确 Postings 倒排交集与列式日志 `8,192` 行稀疏主键及 `DoubleDelta` 编码。
- 📎 [OBS-07｜时序与高基数｜高基数内存爆炸与限流护栏：动态标签乘法放大、Series Churn 序列抖动、Relabel 拦截与多租户配额](./07-cardinality-explosion.md)：Loki 严禁 `trace_id` 入流标签的序列乘法与 Churn 碎片根源。
- 📎 [OBS-10｜日志与链路｜高吞吐日志采集与结构化治理：容器 stdout 阻塞陷阱、文件轮转丢行、正则解析灾难与字段膨胀门禁](./10-log-collection-schema.md)：日志入库前的采集防阻塞、多行堆栈合并与动态 JSON 字段膨胀门禁。
- 📎 [OBS-12｜日志与链路｜分布式链路追踪与尾部采样：Head vs Tail Sampling 架构、按 TraceID 哈希汇聚与慢错请求 100% 留存算术](./12-distributed-tracing-sampling.md)：拿到本篇亚秒查出的慢错 `TraceId` 后，如何在链路底座 `100%` 留存完整调用树（跨区 FinOps 与 `log_cost` / `bloom_skip` 速查对应 `OBS-20`、`OBS-22`）。

## 参考文献

[1] Apache Lucene Project. Apache Lucene 9.11 File Formats — Inverted Index, FST Term Dictionary, Postings Lists & DocValues Specification (2024) [https://lucene.apache.org/core/9_11_0/core/org/apache/lucene/codecs/lucene99/package-summary.html](https://lucene.apache.org/core/9_11_0/core/org/apache/lucene/codecs/lucene99/package-summary.html)

[2] Elastic. Size your Elasticsearch shards (Elastic Docs) [https://www.elastic.co/docs/deploy-manage/production-guidance/optimize-performance/size-shards](https://www.elastic.co/docs/deploy-manage/production-guidance/optimize-performance/size-shards)

[3] Elastic Engineering. Tune for Disk Usage & Field Storage Overhead in Elasticsearch Log Workloads (2024) [https://www.elastic.co/docs/deploy-manage/production-guidance/optimize-performance/disk-usage](https://www.elastic.co/docs/deploy-manage/production-guidance/optimize-performance/disk-usage)

[4] Chao Wang & Xiaobing Li (Uber Engineering). Fast and Reliable Schema-Agnostic Log Analytics Platform (2021) [https://www.uber.com/us/en/blog/logging/](https://www.uber.com/us/en/blog/logging/)

[5] Alex Bocharov (Cloudflare). HTTP Analytics for 6M Requests per Second Using ClickHouse (2018-03-06) [https://blog.cloudflare.com/http-analytics-for-6m-requests-per-second-using-clickhouse/](https://blog.cloudflare.com/http-analytics-for-6m-requests-per-second-using-clickhouse/)

[6] ClickHouse Blog (Shopee Case Study). Seeing the Big Picture: Shopee's Journey to Distributed Tracing with ClickHouse (2024) [https://clickhouse.com/blog/seeing-the-big-picture-shopees-journey-to-distributed-tracing-with-clickhouse](https://clickhouse.com/blog/seeing-the-big-picture-shopees-journey-to-distributed-tracing-with-clickhouse)

[7] Sudeep Kumar, Mohan Garadi, Xiancheng Li, Amber Vaidya & Liangfei Su (eBay). Our Online Analytical Processing Journey with ClickHouse on Kubernetes (2020-09-22) [https://innovation.ebayinc.com/stories/ou-online-analytical-processing/](https://innovation.ebayinc.com/stories/ou-online-analytical-processing/)

[8] Grafana Labs. Grafana Loki Architecture: Label-Only Indexing, Compressed Object-Store Chunks & TSDB Shipper (v3.2) (2024) [https://grafana.com/docs/loki/latest/get-started/architecture/](https://grafana.com/docs/loki/latest/get-started/architecture/)

[9] Grafana Labs. Grafana Loki Label Best Practices: Avoiding High-Cardinality Stream Explosion (2024) [https://grafana.com/docs/loki/latest/get-started/labels/bp-labels/](https://grafana.com/docs/loki/latest/get-started/labels/bp-labels/)

[10] Robert Schulze, Tom Schreiber, Ilya Yatsishin, Ryadh Dahimene & Alexey Milovidov. ClickHouse — Lightning Fast Analytics for Everyone. Proceedings of the VLDB Endowment, Vol. 17, No. 12, pp. 3731–3744 (2024) [https://www.vldb.org/pvldb/vol17/p3731-schulze.pdf](https://www.vldb.org/pvldb/vol17/p3731-schulze.pdf)

[11] VictoriaMetrics. VictoriaLogs: Key Concepts (VictoriaMetrics Docs) [https://docs.victoriametrics.com/victorialogs/keyconcepts/](https://docs.victoriametrics.com/victorialogs/keyconcepts/)

[12] Quickwit Authors. Quickwit Architecture: Stateless Split Indexing on Object Storage for Sub-Second Log Search (2024) [https://quickwit.io/docs/overview/architecture](https://quickwit.io/docs/overview/architecture)

[13] Yann Collet & Murray Kucherawy. RFC 8878: Zstandard Compression and the 'application/zstd' Media Type. IETF (2021) [https://datatracker.ietf.org/doc/html/rfc8878](https://datatracker.ietf.org/doc/html/rfc8878)

[14] OpenTelemetry Authors. OpenTelemetry Log Data Model Specification — Timestamp, SeverityNumber, TraceId, Resource & Body (2024) [https://opentelemetry.io/docs/specs/otel/logs/data-model/](https://opentelemetry.io/docs/specs/otel/logs/data-model/)

[15] ClickHouse Authors. ClickHouse Official Observability Guide: Storing OpenTelemetry Logs and Traces in MergeTree (2024) [https://clickhouse.com/docs/guides/use-cases/observability/build-your-own/integrating-opentelemetry](https://clickhouse.com/docs/guides/use-cases/observability/build-your-own/integrating-opentelemetry)

[16] ClickHouse Authors. A practical introduction to primary indexes in ClickHouse (ClickHouse Docs) [https://clickhouse.com/docs/guides/clickhouse/data-modelling/sparse-primary-indexes](https://clickhouse.com/docs/guides/clickhouse/data-modelling/sparse-primary-indexes)

[17] ClickHouse Authors. ClickHouse LowCardinality Data Type & Column Compression Codecs (`DoubleDelta`, `ZSTD`) (2024) [https://clickhouse.com/docs/reference/data-types/lowcardinality](https://clickhouse.com/docs/reference/data-types/lowcardinality)

[18] Burton H. Bloom. Space/Time Trade-offs in Hash Coding with Allowable Errors. Communications of the ACM, Vol. 13, No. 7, pp. 422–426 (1970) [https://dl.acm.org/doi/10.1145/362686.362692](https://dl.acm.org/doi/10.1145/362686.362692)

[19] ClickHouse Authors. Understanding Data Skipping Indexes in ClickHouse: `minmax`, `set`, `tokenbf_v1` & `ngrambf_v1` (2024) [https://clickhouse.com/docs/concepts/features/performance/skip-indexes/skipping-indexes](https://clickhouse.com/docs/concepts/features/performance/skip-indexes/skipping-indexes)

[20] ClickHouse Authors. PREWHERE Clause Two-Phase Column Filtering Optimization in MergeTree (2024) [https://clickhouse.com/docs/concepts/features/performance/prewhere](https://clickhouse.com/docs/concepts/features/performance/prewhere)

[21] ClickHouse Authors. Tiered Storage & Multi-Volume TTL Policies (`MOVE TO VOLUME`, Local NVMe + Amazon S3) (2024) [https://clickhouse.com/docs/reference/engines/table-engines/mergetree-family/mergetree#table_engine-mergetree-multiple-volumes](https://clickhouse.com/docs/reference/engines/table-engines/mergetree-family/mergetree#table_engine-mergetree-multiple-volumes)

[22] ClickHouse Authors. Separating Compute and Storage: S3-Backed MergeTree with Local Filesystem Cache (2024) [https://clickhouse.com/docs/guides/oss/deployment-and-scaling/separation-storage-compute](https://clickhouse.com/docs/guides/oss/deployment-and-scaling/separation-storage-compute)

[23] ClickHouse Authors. Query Complexity Limits & Circuit Breakers (`max_bytes_to_read`, `max_rows_to_read`, `max_execution_time`) (2024) [https://clickhouse.com/docs/concepts/features/configuration/settings/query-complexity](https://clickhouse.com/docs/concepts/features/configuration/settings/query-complexity)

[24] ClickHouse Authors. Asynchronous Inserts & Batching Best Practices (`Too many parts` Prevention) (2024) [https://clickhouse.com/docs/concepts/features/operations/insert/asyncinserts](https://clickhouse.com/docs/concepts/features/operations/insert/asyncinserts)

[25] VictoriaMetrics. VictoriaLogs FAQ [https://docs.victoriametrics.com/victorialogs/faq/](https://docs.victoriametrics.com/victorialogs/faq/)

[26] Elastic. JVM settings (Elasticsearch Reference) [https://www.elastic.co/docs/reference/elasticsearch/jvm-settings](https://www.elastic.co/docs/reference/elasticsearch/jvm-settings)

[27] Yann Collet et al. Zstandard README: Benchmarks (facebook/zstd, GitHub) [https://github.com/facebook/zstd#benchmarks](https://github.com/facebook/zstd#benchmarks)

---

上一篇：[OBS-10｜日志与链路｜高吞吐日志采集与结构化治理：容器 stdout 阻塞陷阱、文件轮转丢行、正则解析灾难与字段膨胀门禁](./10-log-collection-schema.md) · [目录](./README.md) · 下一篇：[OBS-12｜日志与链路｜分布式链路追踪与尾部采样：Head vs Tail Sampling 架构、按 TraceID 哈希汇聚与慢错请求 100% 留存算术](./12-distributed-tracing-sampling.md)

# OBS-08｜时序与高基数｜分布式时序底座架构：Thanos/Mimir/VictoriaMetrics 读写分片、对象存储块去重、查询扇出保护与预聚合

> **一句话**：单机 Prometheus 靠内存 Head 块与 Gorilla XOR 压缩轻松吞下百万活跃时间线，却在跨集群汇总、双活高可用与年度留存上撞穿物理上限；构建亿级序列分布式 TSDB 的核心，在于拆开有状态写入分片与无状态查询汇聚、靠惩罚窗口或可用区法定数消除副本缺口与双计、用查询前端切分与三级缓存驯服 `64` 分片扇出长尾，并严守 Google Monarch 区域自治原则杜绝跨洋直推原始 Pod 指标。
>
> 🎯 **这篇文档解决什么问题**：当业务扩至 `20` 个多云集群、活跃时间线突破 `10,000,000`（`10M`）条且需留存 `365 d` 时，SRE 常陷入三类泥潭：顶层 `/federate` 拉取全量序列导致 `28.61 GiB` 单点 Head 频繁 OOM 且双活样本翻倍；切上 Thanos 或 Mimir 后，一张 `30 d` 范围查询触发 `64` 台 Store Gateway 的 S3 `GET` 风暴，将单点 `1%` 长尾放大成 `47.44%` 根查询卡顿甚至打崩 Querier；或把边缘原始指标跨洋全量推往中心，月烧 `207.36 TB` 流量且光缆抖动时全局告警失明。本篇拆解三大分布式时序底座的读写分片、块合并去重、扇出熔断算术与多级降采样拓扑。
>
> 使用方式：第 1 章核算 Federation 崩溃边界并提炼 Google Monarch 区域自治范式；第 2 章横向解剖 Thanos、Grafana Mimir 与 VictoriaMetrics 的复制与索引机制；第 3 章用 `tools/arith.py fanout` 推导尾部放大并落地 Query Frontend 与三级缓存；第 4–5 章给出 `raw → 5m → 1h` 降采样算例与跨区边缘预聚合；线上排障直翻第 6 章 12 条量化 Runbook。文中以 Thanos v0.36、Grafana Mimir v2.14、VictoriaMetrics v1.106（均为 2024 年版本）为准；截至 2026 年 12 月三者最新版本分别为 v0.42、3.2、v1.158，参数以所用版本的文档为准。

## 导读 · 先给结论

- **顶层 `/federate` 全量拉取原始序列是反模式，千万级规模须转向「区域本地评估」或「读写分片 + 对象存储块合并」**。`20` 个边缘集群各承载 `500,000`（`500k`）条活跃序列时，单集群 Head 仅占 `1.43 GiB`；顶层通过单条 HTTP `/federate` 拉取 `10,000,000` 条序列时，明文响应达 `1.8 GB`、单机 Head 上涨至 `28.61 GiB` [[1]](https://prometheus.io/docs/prometheus/latest/federation/)，拉取超 `60 s` 引发采样漂移，且对 `prom-a` / `prom-b` 双副本无法原生去重。
- **三大开源分布式 TSDB 的分歧在于「状态切在边缘还是中心」与「历史索引怎么驻留」**。Thanos v0.36 保持边缘 `2` 台 Prometheus 独立抓取、每 `2 h` 上传块至 S3，靠 `30 s` 惩罚法去重 [[4]](https://thanos.io/tip/thanos/design.md/) [[6]](https://thanos.io/tip/components/query.md/)；Grafana Mimir v2.14（演进自 Cortex [[12]](https://cortexmetrics.io/docs/architecture/)）用 Distributor 按哈希环（每个 Ingester 默认 `128` 个 Token）向三可用区 Ingester 执行 `RF=3`、`W=2` / `R=2` 法定数推流，配合 Split-and-Merge（`K=4`）消除单点压缩瓶颈 [[9]](https://grafana.com/docs/mimir/latest/references/architecture/) [[11]](https://grafana.com/docs/mimir/latest/references/architecture/components/compactor/)；VictoriaMetrics v1.106 靠 `vminsert` 双写（`RF=2`）与按天旋转 MergeTree `indexdb` 压低高抖动内存，但历史块与 `vmstorage` 本地盘紧耦合 [[14]](https://docs.victoriametrics.com/cluster-victoriametrics/)。
- **Scatter-Gather 扇出服从概率乘法放大：`64` 分片扇出将单点 `1%` 长尾放大为 `47.44%` 根慢查询**。按尾部规模定律 [[16]](https://doi.org/10.1145/2408776.2408794)（$`P_{\text{slow}} = 1 - (1 - p)^K`$），要在 `K = 64` 下守住根查询 `P99`，单分片须压在 $`q = 0.999843`$（近 `P99.99`）以内；生产宜前置 Query Frontend 按 `24 h` 切分、拆 `16` 路哈希子查询，配齐 Redis 三级缓存与 `100,000` 序列硬熔断 [[17]](https://grafana.com/docs/mimir/latest/references/architecture/components/query-frontend/)。
- **降采样须存齐 `min / max / sum / count / counter` 五元组；降采样本身不省空间，缩短原始层留存后按本书假设可省 `6.29x` 对象存储**。`10,000,000` 序列留存 `365 d` 原始 `15 s` 块需 `28.73 TB`、年扫 `2,102,400` 点/序列；启用 `raw`（`14 d`）+ `5 m`（`90 d`）+ `1 h`（`365 d`）后总占用降至 `4.57 TB`，年度查询仅扫 `8,760` 点（加速 `240x`）[[8]](https://thanos.io/tip/components/compact.md/)。
- **跨广域网（WAN）集中推流原始 Pod 指标既烧带宽又破坏故障域隔离**。沿循 Google Monarch 原则 [[2]](https://research.google/pubs/monarch-googles-planet-scale-in-memory-time-series-database/)，边缘就地评估告警并用 Recording Rule 做 `500:1` 收敛与 `60 s` 步长对齐，可将跨洋带宽从 `80.0 MB/s`（月传 `207.36 TB`）压至 `0.04 MB/s`（月传 `103.68 GB`，压缩 `2000x`），断网不断本地告警。

本文把四个核心工程维度落到分布式时序底座：信号保真与口径约束双活惩罚去重与降采样五统计量语义；采集背压与隔离靠三可用区法定数与边缘自治阻断跨区级联失明；高基数与存储引擎借哈希环分片、稀疏 `index-header` 与旋转 `indexdb` 突破单机内存墙；信噪比与单位成本砍掉 `6.29x` S3 容量与 `2000x` 跨洋带宽。

| 章节 | 回答的线上架构问题 | 核心机制与关键参数 | 首选核查指标或命令 |
|---|---|---|---|
| 第 1 章 · Federation 极限与 Monarch | 顶层 `/federate` 为何在千万序列下频繁 OOM 且双计？ | `28.61 GiB` Head、Monarch 区域自治 | `prometheus_tsdb_head_series` |
| 第 2 章 · 三大分布式底座解剖 | Thanos、Mimir、VictoriaMetrics 读写分片与去重有何优劣？ | `30 s` 惩罚去重、`RF=3`/`W=2`、`indexdb` | `thanos_compact_halted`、`/ring` |
| 第 3 章 · 查询扇出与三级缓存 | 查 `30 d` 大盘为何引发 S3 风暴并打爆 Querier？ | `K=64` 扇出放大 `47.44%`、`24 h` 切分 | `tools/arith.py fanout 64 1.0 0.99` |
| 第 4 章 · 多级降采样与口径陷阱 | 怎样让 `365 d` 趋势秒回且不扭曲 `rate()` 与极值？ | `raw/5m/1h` 五元组、`240x` 扫描加速 | `--retention.resolution-raw=14d` |
| 第 5–6 章 · 跨区拓扑与排障清单 | 跨洋遥测如何省 `2000x` 带宽？线上故障怎么 5 分钟定界？ | `500:1` 边缘规则、`80.0→0.04 MB/s` | 第 6 章 12 项量化 Runbook |

---

## 第 1 章 · 单机极限与层级 Federation 崩塌：为什么全局拉取走不通

在 [OBS-06](./06-tsdb-gorilla-internals.md) 与 [OBS-07](./07-cardinality-explosion.md) 中我们已经证明，单台现代 Prometheus 依靠预写日志（WAL）、`2 h` 内存 Head 块与 Gorilla 双重增量 XOR 编码 [[3]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)，可以在 `64 GiB` 物理机上稳态承载 `2,000,000`～`5,000,000` 条低抖动活跃时间线。然而单机引擎天然存在三道硬边界：垂直内存墙（所有活跃序列的符号表、倒排 Postings 与活跃 Chunk 必须同时常驻单进程堆内存）、单机故障域（节点宿主机宕机或滚动升级期间存在抓取盲区，两台独立抓取实例之间又缺乏样本级协调协议）以及本地磁盘耦合（NVMe 容量有限且扩容计算节点时无法无损弹性共享历史块）。

许多团队迈向多集群监控的第一反应，是启用 Prometheus 原生自带的层级联邦（Hierarchical `/federate`）接口 [[1]](https://prometheus.io/docs/prometheus/latest/federation/)：在每个边缘 Kubernetes 集群部署抓取分片，再架设一台「全局 Prometheus」周期性通过 HTTP GET 拉取各下级集群的序列。这一方案在总序列低于数十万条的聚合指标场景下尚可运转，一旦有人把 `match[]={__name__=~".+"}` 配成全量拉取原始序列，千万级规模下便会触发四步连锁崩溃。

![层级 Federation 全量拉取在千万序列下引发单点 OOM](assets/08-distributed-tsdb-ha/fig-01.svg)

### 1.1 千万序列 `/federate` 的内存、带宽与双计死结

对照 `fig-01`，我们用 `tools/arith.py` 复算一个典型的多集群生产算例（假设参数写明示意）：设有 `20` 个业务 Kubernetes 集群，每个集群稳定产生 `500,000`（`500k`）条活跃时间线，抓取周期 `15 s`，无剧烈序列抖动时每条活跃序列在 TSDB Head 块内平均常驻 `3072 B`（含标签对字符串、哈希表槽位、倒排索引链表与 `120` 点活跃 XOR Chunk）：

- **边缘分片层（单集群自治舒适区）**：调用 `python3 tools/arith.py cardinality 3072 500000` 可得，单个边缘 Prometheus 承载 `500,000` 条序列仅消耗 `1,464.8 MiB`（即 `1.43 GiB`）Head 常驻内存，`8 GiB` Pod 规格绰绰有余。
- **顶层 `/federate` 序列化与带宽瓶颈**：`20` 个集群合计 `10,000,000`（`10M`）条活跃序列。`/federate` 接口采用无分片单流文本（OpenMetrics / Prometheus Text Exposition）序列化每条时间线的完整标签集、浮点值与毫秒时间戳 [[1]](https://prometheus.io/docs/prometheus/latest/federation/)，平均每条序列明文约 `180 B`（即使套上 gzip 仍需在下级序列化缓冲与上级解压流中展开），单轮拉取展开文本总负载高达 $`10{,}000{,}000 \times 180\text{ B} = 1.8\text{ GB}`$。
- **全局单点 Head 驻留 OOM 与采样漂移**：调用 `python3 tools/arith.py cardinality 3072 10000000`，顶层单机仅维持 `10,000,000` 条活跃序列的 Head 结构就需常驻 `28.61 GiB`（`29,296.9 MiB`）净内存；算上 `1.8 GB` 文本词法解析临时切片、Go GC 翻倍水线（`GOGC=100`）与 WAL Checkpoint 峰值，真实 RSS 轻松冲破 `72 GiB` 触发 OOM。更隐蔽的口径破坏在于，单连接拉取并解析百万级序列往往耗时超过 `60 s`，远超 `15 s` 抓取间隔，导致上级抓取超时中断或写入样本时间戳发生数十秒抖动，彻底破坏下游 `rate()` 外推精度。
- **双活副本 `2x` 重复样本污染**：为防边缘单机故障，每个集群通常部署 `prom-a` 与 `prom-b` 两台配置完全一致的 Prometheus 独立抓取同一批 Pod。顶层 `/federate` 同时拉取 `prom-a` 和 `prom-b` 时，由于两台边缘实例带有不同的 `replica="prom-a"` / `replica="prom-b"` 外部标签，顶层引擎会把它们视作两条独立时间线原样入库，总序列膨胀至 `20,000,000` 条；业务看板一旦执行 `sum by (service) (rate(http_requests_total[5m]))`，所有请求吞吐都会被精确放大 `2x`，而在表达式里硬写 `replica="prom-a"` 又会在 `prom-a` 重启期间跌出断崖式归零缺口。

### 1.2 Google Monarch 的启示：区域内存自治与查询下推

2020 年 VLDB 发表的 Google Monarch 论文 [[2]](https://research.google/pubs/monarch-googles-planet-scale-in-memory-time-series-database/) 披露了截至 2019 年 7 月存有近 9,500 亿条时间线（约 750 TB 内存）、每秒摄入数 TB 数据的行星级多租户内存时序架构，立下两条打破「集中式大表」直觉的公理：

1. **原始时间线锁死在目标所在的区域 Zone（Zone-Local Storage）**。全球划分为互相自治的区域 Zone（每个 Zone 由同一网络强连通区域内的若干集群组成，各集群是独立故障域），被监控进程只写入同区内存叶子节点（Leaf），绝不把全量叶子样本跨洲复制到中心机房 [[2]](https://research.google/pubs/monarch-googles-planet-scale-in-memory-time-series-database/)，既免除跨洋带宽开销，又确保光缆切断时单区监控与扩缩容评估完全自给自足。
2. **分层词典裁剪与计算下推（Pushdown Evaluation）**。全局层仅维护轻量级配置与标签词典范围提示（Field Hints）以裁剪无关可用区；全球聚合查询由根混合器（Root Mixer）将算子下推到区域混合器（Zone Mixer）与叶子节点执行局部规约，跨广域网仅返回收敛后的数百条聚合序列。

开源云原生生态在廉价高持久的对象存储（S3、GCS、MinIO）之上，分化出三条各具取舍的分布式路线。

---

## 第 2 章 · 三大分布式时序底座解剖：Thanos、Grafana Mimir 与 VictoriaMetrics

要突破单机 TSDB 的容量与可用性上限，核心架构动作只有两个：把有状态的最近 `2 h` 写入缓冲拆成水平分片或边缘自治对，以及把 `2 h` 之前的不可变历史块卸载到共享对象存储或分布式磁盘阵列。围绕这两个动作，业界形成了以 Thanos（Pull + Sidecar）、Grafana Mimir / Cortex（Push + 一致性哈希环）和 VictoriaMetrics Cluster（Shared-Nothing MergeTree）为代表的三大流派。

![三大分布式时序底座在复制与索引路径上取舍迥异](assets/08-distributed-tsdb-ha/fig-02.svg)

### 2.1 三大架构设计矩阵与选型边界

对照 `fig-02`，三套系统针对不同的组织拓扑与故障假设做了相反权衡：

- **Thanos（v0.36，Pull + Sidecar 模型）** [[4]](https://thanos.io/tip/thanos/design.md/)：每个边缘集群保留 `2` 台独立抓取的 Prometheus 并挂载 `thanos-sidecar`，既向 `thanos-query` 暴露最近 `2 h` Head 数据的 gRPC `StoreAPI`，又将每 `2 h` 刷盘的不可变块上传至 S3 / GCS [[5]](https://thanos.io/tip/components/sidecar.md/)。优势是断网时边缘采集与本地告警完全自治；代价是分片扩至 `64` 台 Store Gateway 时跨分片 gRPC 扇出长尾显著。
- **Grafana Mimir（v2.14，Push + 一致性哈希环模型）** [[9]](https://grafana.com/docs/mimir/latest/references/architecture/)：演进自 Cortex [[12]](https://cortexmetrics.io/docs/architecture/)，边缘采集器以 HTTP `Remote Write`（Snappy Protobuf）[[13]](https://prometheus.io/docs/specs/prw/remote_write_spec/) 推流；无状态 `Distributor` 在一致性哈希环上定位 `3` 个跨可用区 `Ingester`（`RF=3`），满 `W=2` 法定数确认即返回成功 [[10]](https://grafana.com/docs/mimir/latest/references/architecture/hash-ring/)。优势是原生支持细粒度多租户配额（`max_global_series_per_user`）与存算分离弹性伸缩；代价是微服务组件繁多、哈希环滚动升级门槛高。
- **VictoriaMetrics Cluster（v1.106，MergeTree 列式紧凑模型）** [[14]](https://docs.victoriametrics.com/cluster-victoriametrics/)：自研列式存储与按天旋转倒排索引 `indexdb` [[15]](https://docs.victoriametrics.com/victoriametrics/)，精简为 `vminsert`、`vmselect`、`vmstorage` 三组件。优势是单核吞吐与高抖动内存占用极佳；代价是依赖 `vmstorage` 本地盘持久化（开源版与企业版都没有对象存储分层，对象存储只用于 `vmbackup` 备份），扩容新节点不自动迁移历史旧块。

### 2.2 Thanos：双副本无协调抓取、30 秒惩罚去重与稀疏索引头

Thanos 的高可用由边缘两台配置一致的 Prometheus（各自标记 `replica="prom-a"` 与 `replica="prom-b"`）独立承担 [[6]](https://thanos.io/tip/components/query.md/)。因两台实例抓取定时器独立，采样时刻常相差 `1`～`14 s`，直接合并会出现锯齿交错与双计；`thanos-query` 与 `thanos-compact` 为此内置了确定性的惩罚法去重状态机（Penalty-based Deduplication） [[6]](https://thanos.io/tip/components/query.md/)。

![Thanos 惩罚去重在主副本断流超 30 s 时切流并消除双计](assets/08-distributed-tsdb-ha/fig-03.svg)

对照 `fig-03` 的 `0`～`300 s` 推演（标准抓取步长 $`\Delta t = 15\text{ s}`$）：

1. **剥离副本标签择主**：指定 `--query.replica-label=replica` 后，归并器把除 `replica` 外标签一致的两条流放入同一归并堆，按首点顺序选定 `prom-a` 为主流并在输出前剥离 `replica` 标签。
2. **30 s 惩罚窗抑制双计**：主流每输出时间戳 $`t_{\text{last}}`$，便设宽限窗 $`T_{\text{penalty}} = 2 \Delta t = 30\text{ s}`$ [[6]](https://thanos.io/tip/components/query.md/)。只要候选流 `prom-b` 样本满足 $`t_b \le t_{\text{last}} + 30\text{ s}`$ 即被直接丢弃，确保 `0`～`60 s`～`90 s` 双跑期零重复点。
3. **断流切流与防回切**：`prom-a` 在 `90 s` OOM 重启、`90 s`～`180 s` 断流 `90 s`，而 `prom-b` 在 `0`～`300 s` 全程按 `15 s` 连续上报。到 `120 s` 满 `30 s` 惩罚窗时，输出平滑切向 `prom-b`；即便 `prom-a` 在 `180 s` 恢复（经 `240 s` 至 `300 s`），也会被不断流的 `prom-b` 持续抑制，杜绝主备横跳造成 `Counter` 倒退。

上传 S3 时，边缘 Prometheus 必须锁死 `--storage.tsdb.min-block-duration=2h` 与 `--storage.tsdb.max-block-duration=2h` 禁用本地压缩，否则 Prometheus 本地压缩会在 Sidecar 上传前后改写块，Thanos Compactor 工作时会损坏已上传数据[[5]](https://thanos.io/tip/components/sidecar.md/) [[8]](https://thanos.io/tip/components/compact.md/)。读取侧 `thanos-store` 启动时仅为每个块构建并 mmap 一份体积远小于原索引的稀疏 `index-header`（符号表与 Postings 偏移表，从原索引中按需下载对应片段）[[7]](https://thanos.io/tip/components/store.md/)，命中后再发 HTTP `Range GET` 拉取对应字节段。

### 2.3 Grafana Mimir：一致性哈希环、三可用区法定数与 Split-and-Merge 压缩

当组织需要用一套共享底座隔离上百个业务团队，并限制单个失控服务打爆全局内存时，边缘自治的 Thanos 缺乏中心化写入入口配额拦截能力；Grafana Mimir（及上游 Cortex）为此采用全中心化推流与一致性哈希环架构 [[9]](https://grafana.com/docs/mimir/latest/references/architecture/)。下文讲的是 Mimir 经典架构（v2.14 只有这一种）；Mimir 3.0 起首选基于 Kafka 的摄入存储架构，复制交给 Kafka，查询对每个分区只读一个 Ingester（法定数为 `1`），`RF=3`、`W=2 / R=2` 的说法不适用于该架构 [[10]](https://grafana.com/docs/mimir/latest/references/architecture/hash-ring/)。

![Mimir 三可用区哈希环靠 W=2 与 R=2 法定数容忍单区故障](assets/08-distributed-tsdb-ha/fig-04.svg)

对照 `fig-04`，拆解其写入复制与历史压缩的两大核心原语：

1. **三可用区哈希环（Zone-Aware Replication）与 `W=2 / R=2` 法定数**：每个 `Ingester` 在 Gossip / Consul 哈希环上注册 `128` 个虚拟 Token（默认值，`-ingester.ring.num-tokens`） 并绑定物理可用区（`AZ-a`、`AZ-b`、`AZ-c`）[[10]](https://grafana.com/docs/mimir/latest/references/architecture/hash-ring/)。`Distributor` 对「租户 ID + 标签集」取哈希顺时针选第 `1` 个节点后，选第 `2`、`3` 副本时强制跳过已选可用区，确保 `RF=3` 严格跨三区隔离 [[10]](https://grafana.com/docs/mimir/latest/references/architecture/hash-ring/)。读写遵循法定数不等式：
   $$W + R > RF \quad (2 + 2 > 3)$$
   写满任意 `W=2` 区 WAL 即返回 `200 OK`，读收齐 `R=2` 区响应取样本并集。即便 `AZ-c` 整区断网，存活的 `AZ-a` 与 `AZ-b` 仍凑足 `W=2` 与 `R=2`，零阻塞、零丢数。
2. **Split-and-Merge 分片压缩器**：三区 Ingester 每 `2 h` 各自上传块至 S3，单租户达 `50,000,000` 序列时单机全量合并会冲破 `128 GiB` OOM。Mimir Split-and-Merge Compactor [[11]](https://grafana.com/docs/mimir/latest/references/architecture/components/compactor/) 先在 Split 阶段将每个 `2 h` 原始块按序列哈希拆为 $`K`$ 个不相交子块（如图中 `K=4` 或生产设 `16`、`64`），再在 Merge 阶段由 $`K`$ 台 Worker 各自并行归并同号子块去重，单机峰值内存收敛至全量的 $`1/K`$。

运维 Mimir 须严控滚动重启节奏：单 Ingester 回放数 GB WAL 常需 `3`～`6 min`，若未按可用区分批滚动（Zone-by-Zone Rollout），`AZ-a` 与 `AZ-b` 同区间节点同时处于回放/`UNHEALTHY` 态即跌破 `W=2` 触发写入 `500` 报错。

### 2.4 VictoriaMetrics Cluster：按天分区 `indexdb` 如何扛住高序列抖动

VictoriaMetrics 集群版针对高序列抖动（High Series Churn）重构了存储引擎 [[14]](https://docs.victoriametrics.com/cluster-victoriametrics/) [[15]](https://docs.victoriametrics.com/victoriametrics/)：

- **双写路由与读去重（`RF=2`）**：`vminsert` 计算规范化标签串 `xxHash64`；开启 `-replicationFactor=2`（`RF=2`）时并发写相邻 `2` 台 `vmstorage`，`vmselect` 查询时拉取全部节点，并须设 `-dedup.minScrapeInterval=1ms` 去掉各副本返回的同一样本（HA 抓取对推来的重复数据才按抓取间隔如 `15s` 去重） [[14]](https://docs.victoriametrics.com/cluster-victoriametrics/)。
- **按天旋转 `indexdb`**：每条序列映射为 `64-bit` `TSID`，`data/` 仅存列式 `(TSID, timestamp, value)`，而倒排索引放入 MergeTree 结构的 `indexdb`，默认写入带日期的 per-day 索引条目，查询只扫描时间范围内各日期的条目 [[15]](https://docs.victoriametrics.com/victoriametrics/)。昨日消亡的短命 Pod 不再产生新条目、也不拖慢今天的查询，`indexdb` 随留存期整体删除（现行版本每个按月数据分区各带一份 `indexdb`，随分区一起删除），同等内存可扛住原生 Head `3`～`5` 倍的日轮转率。
- **存算紧耦合代价**：`vmstorage` 本地 SSD 省去了 S3 网络跳转，但扩容新节点不会自动迁移历史旧块，`vmselect` 查任意窗口均须向全量 `vmstorage` 发起 Scatter-Gather 广播，直面读扇出长尾放大。

---

## 第 3 章 · Scatter-Gather 查询扇出保护：尾部放大算术、时间切分与三级缓存

完成写入分片与 S3 块卸载后，许多 SRE 以为容量问题就此终结，直到出现这样的场景（示意）：故障复盘会上全组 15 人同时在 Grafana 打开一张跨度 `30 d` 的全局看板——短短十秒内，后端 `64` 台 Store Gateway 对 S3 发起数十万次 `Range GET` 请求，上游 `Querier` 节点内存直线拉满被内核 OOM Killer 成批强杀，整个可观测查询面陷入雪崩。造成这一灾难的物理根源，是分布式存储读路径的 Scatter-Gather 扇出长尾放大与块解压内存膨胀。

### 3.1 64 分片扇出为何把 1% 的偶发慢尾放大成 47.44% 的根查询卡顿

无论是 Thanos 的 `thanos-query → thanos-store`、Mimir 的 `Querier → Store Gateway` 还是 VictoriaMetrics 的 `vmselect → vmstorage`，只要历史数据按时间窗或标签哈希打散在 $`K`$ 个存储分片上，一次未裁剪的范围查询就必须向全部 $`K`$ 个分片并发扇出，并等待最慢的那一个分片返回后才能完成全局 `sum` 或 `histogram_quantile` 规约 [[16]](https://doi.org/10.1145/2408776.2408794)。

设单个存储分片因 Go GC 停顿、页缓存未命中或 S3 网络抖动落入慢尾（例如耗时 `> 2 s`）的独立概率为 $`p`$，则根查询在一次 $`K`$ 分片扇出中至少撞上一个慢分片的概率 $`P_{\text{slow}}`$ 为：

$$P_{\text{slow}}(K, p) = 1 - (1 - p)^K$$

反过来，若业务要求汇聚后的根查询在目标分位数 $`Q_{\text{root}}`$（例如 `P99`，即 $`Q_{\text{root}} = 0.99`$）以内稳定返回，则每个存储分片自身必须达标的分位数门槛 $`q_{\text{shard}}`$ 被严苛推高至：

$$q_{\text{shard}} = Q_{\text{root}}^{1/K}$$

![64 分片扇出将单点 1% 长尾放大为 47.44% 慢查询](assets/08-distributed-tsdb-ha/fig-05.svg)

调用 `python3 tools/arith.py fanout <K> <p%> 0.99` 逐点复算 `fig-05` 两条曲线，结果触目惊心：

- **当单分片存在 `1%`（`1.0%`，即单机 `p99`）慢尾时**：分片数 $`K = 1`$ 时慢查询率为 `1.0%`（`1.00%`）；扩至 $`K = 8`$ 时升至 `7.73%`；$`K = 16`$ 时达 `14.85%`；$`K = 32`$ 时达 `27.5%`（`27.50%`）；到了中型多集群常见的 $`K = 64`$ 台 Store Gateway 时，根查询撞上慢分片的概率直接上升至 `47.44%`——接近每两次刷新看板就有一次卡死。若继续盲目横向堆机器到 $`K = 128`$ 与 $`K = 256`$，根慢查询率更恶化至 `72.37%` 与 `92.37%`。同时，要在 $`K = 64`$ 下守住根查询 `P99` 达标，单分片须守住 $`q = 0.999843`$（即近 `P99.99`）的极端分位。
- **当缓存抖动令单分片慢尾升至 `5%`（`5.0%`，即单机 `p95`）时**：$`K = 1`$ 为 `5.0%`（`5.00%`），$`K = 8`$ 跳至 `33.66%`，$`K = 16`$ 过半达 `55.99%`，$`K = 32`$ 达 `80.63%`，$`K = 64`$ 时高达 `96.25%`，$`K = 128`$ 与 $`K = 256`$ 则分别达到 `99.86%` 与 `100.0%`（`100.00%`），全站查询近乎百分百超时。

### 3.2 30 天大查询引发的 S3 GET 风暴与 Querier 解压 OOM

无保护的大跨度查询还会同时击穿对象存储配额与 Querier 内存：

1. **S3 `GET` 请求风暴与 `503 SlowDown`**：AWS S3 每个分区前缀至少支持 `11,000 GET/s`，并随流量逐步自动扩展，扩展完成前会返回 `503 Slow Down` [[19]](https://docs.aws.amazon.com/AmazonS3/latest/userguide/optimizing-performance.html)；S3 标准存储在 us-east-1 每 `1,000` 次 `GET` 计费 `$0.0004`（[S3 价目](https://aws.amazon.com/s3/pricing/)）。若 `30 d` 查询横跨数十个历史块、匹配 `100,000` 条序列且未命中缓存，`64` 台 Store Gateway 并发切出数万次小字节 `Range GET`，突发请求集中到此前流量很小的前缀时，S3 还没扩展完就会返回 `503 Slow Down`，客户端重试进一步放大请求量 [[19]](https://docs.aws.amazon.com/AmazonS3/latest/userguide/optimizing-performance.html)。
2. **Gorilla 块解压 `11.71x` 内存膨胀**：由 `python3 tools/arith.py gorilla 10000000 15 59 96 22` 可知，Gorilla XOR 压缩块每样本仅占 `1.366 B`（相对原始 `16 B` 采样对压缩 `11.71x`）。一旦 `Querier` 拉回 `100,000` 条序列在 `30 d`（`172,800` 点/序列）的块并在堆内解码为 Go `[]sample` 切片，展开内存高达 `257.5 GiB`，未加熔断的单条 `pod=~".*"` 查询在 `2 s` 内即可打崩 `32 GiB` Querier。

### 3.3 查询前端四道防线：按天切分、16 路哈希分片、三级缓存与硬熔断

生产级 Mimir 与 Thanos 必须在 Grafana 与 Querier 之间强制串联 Query Frontend + Query Scheduler + Redis 三级缓存 [[17]](https://grafana.com/docs/mimir/latest/references/architecture/components/query-frontend/) [[18]](https://thanos.io/tip/components/query-frontend.md/)。

![查询前端按 24 h 切分并配合三级缓存阻断 S3 风暴](assets/08-distributed-tsdb-ha/fig-06.svg)

对照 `fig-06` 的两阶段交互时序：

1. **步长对齐与 `24 h` 时间窗切分**：Grafana 发起 `30 d`（`step=5m`）查询时，Query Frontend 先对齐 `step` 消除滑动抖动，再按 `split_queries_by_interval: 24h` 拆为 `30` 个单日查询 [[17]](https://grafana.com/docs/mimir/latest/references/architecture/components/query-frontend/) [[18]](https://thanos.io/tip/components/query-frontend.md/)。前 `29 d` 不可变结果直接命中 Redis Results Cache 毫秒级返回，仅剩最近 `24 h` 缺口下发存储层，扫描量砍掉 `96.7%`。
2. **AST 改写与 `16` 路哈希子分片**：对可结合的聚合（`sum`、`min`、`max`、`count`、`avg`，内层可分片的部分同样适用），Query Frontend 解析 AST 将单时间片再拆成 `16` 个携带 `__query_shard__="i_of_16"` 的并行子查询投入 `Query Scheduler` 租户公平队列 [[17]](https://grafana.com/docs/mimir/latest/references/architecture/components/query-frontend/)，每个 `Querier` 协程仅解压 `1/16` 倒排链表。
3. **Store Gateway + Redis 三级缓存**：除前端结果缓存外，Store Gateway 侧挂载 Metadata & Index Cache（缓存 `meta.json` 与展开的 Postings 片段，命中率红线 `≥ 85%`）与 Chunks Cache（缓存热查 XOR 块页），命中即免除 S3 `GET` [[7]](https://thanos.io/tip/components/store.md/) [[9]](https://grafana.com/docs/mimir/latest/references/architecture/)。
4. **单查询序列与字节硬熔断**：双端锁死单查询最多拉取 `100,000` 条序列（`max_fetched_series_per_query: 100000`）与 `2 GiB` 压缩块上限，越界立即返回 HTTP `422` 拒绝执行 [[9]](https://grafana.com/docs/mimir/latest/references/architecture/)。

以下给出生产环境可直接落地的 Grafana Mimir `limits` 与 `query_frontend` 核心配置片段：

```yaml
# mimir-production-query-protection.yaml
frontend:
  split_queries_by_interval: 24h          # 将 30 d 大查询切分为 24 h 单日分片
  parallelize_shardable_queries: true     # 开启 AST 可结合算子哈希子分片
  cache_results: true
  results_cache:
    backend: memcached
    memcached:
      addresses: dns+memcached-obs-results.obs.svc:11211
      timeout: 500ms

limits:
  align_queries_with_step: true          # 每租户参数，位于 limits 块
  query_sharding_total_shards: 16         # 单时间片再拆 16 路哈希子查询并发规约
  max_fetched_series_per_query: 100000    # 硬熔断：单查询拉取序列上限 100,000 条
  max_fetched_chunk_bytes_per_query: 2147483648 # 单查询拉取压缩块上限 2 GiB
  max_query_parallelism: 32               # 单租户并发执行子查询上限，防饿死邻租户
  max_query_lookback: 366d
```

---

## 第 4 章 · 多级降采样（Downsampling）与预聚合：240 倍扫描加速与口径红线

即使配齐了 `24 h` 切分与 `16` 路子分片，如果用户首次拉取一张从未预热缓存的 `365 d` 年度容量规划曲线，而底座里只存着 `15 s` 精度的原始块，系统仍不得不把过去一整年的原始样本逐块过筛。解决季度与年度跨度查询的根本手段，是在对象存储压缩链路上引入多级降采样（Multi-tier Downsampling） [[8]](https://thanos.io/tip/components/compact.md/)。

![三级降采样把 365 天趋势查询的扫描样本数压缩 240 倍](assets/08-distributed-tsdb-ha/fig-07.svg)

### 4.1 三级留存容量与扫描加速算术复算

对照 `fig-07`，我们基于全站 `10,000,000` 条活跃时间线、标准抓取周期 `15 s` 复算对象存储留存开销：

- **反模式：全保留 `365 d` 原始块（`15 s (raw)`）**：单条序列每天产生 $`86{,}400 / 15 = 5{,}760`$ 个采样点，一年累计高达 `2,102,400` 点/年（加速基准 `1x`）。由 `python3 tools/arith.py gorilla 10000000 15 59 96 22` 算得全站原始块日增 `78.70 GB/day`，无降采样保留 `365 d` 共占用 $`78.70 \times 365 = 28{,}725.5\text{ GB} \approx \mathbf{28.73\text{ TB}}`$ S3 存储。
- **Tier 0：近期高保真原始层（`15 s (raw)`，保留 `14 d`）**：仅保留最近 `14 d` 供故障根因细粒度回溯（覆盖 `<40 h` 尚未触发首次降采样压缩的近期窗口），单序列日样本仍为 `5,760` 点/d，S3 占用仅 $`78.70 \times 14 = 1{,}101.8\text{ GB} \approx \mathbf{1.10\text{ TB}}`$。
- **Tier 1：中期降采样层（`5 m` 窗口，保留 `90 d`）**：Compactor 对跨度超过 `40 h` 的合并块生成 `5 m`（`300 s`）分辨率块 [[8]](https://thanos.io/tip/components/compact.md/)。每个 `5 m` 窗口每天仅 `288` 个时间槽，由于同时写入 `5` 种统计量（`288×5`），单序列日存储 `1,440` 点/d；查询时引擎按算子只读取对应单统计量列（`288`/d），相比 `5,760` 点/d 实现 `20x` 扫描加速。按聚合序列每点约 `2.0 B` 计，全站 `90 d` 占用 $`10^7 \times 1{,}440 \times 2.0\text{ B} \times 90 = \mathbf{2.59\text{ TB}}`$。
- **Tier 2：年度趋势层（`1 h` 窗口，保留 `365 d`）**：当块跨度超过 `10 d` 后，Compactor 进一步生成 `1 h`（`3600 s`）分辨率块 [[8]](https://thanos.io/tip/components/compact.md/)。每天 `24` 个时间槽乘以 `5` 种统计量（`24×5`），单序列日存储仅 `120` 点/d；年度趋势查询单统计量全年仅扫描 $`24 \times 365 = \mathbf{8{,}760}`$ 点/年，相对 `2,102,400` 点实现整整 `240x`（$`3600 / 15 = 240`$）扫描加速。`365 d` 的 `1 h` 层仅占 `0.88 TB`（`876.0 GB`），三层合计 S3 总占用为 $`1.10 + 2.59 + 0.88 = \mathbf{4.57\text{ TB}}`$，相比全保留原始块的 `28.73 TB` 节省 `6.29x` 存储空间（按本书每点 `2.0 B` 的假设；Thanos 文档提醒降采样块与原始块大小相近，实际节省主要来自把原始层留存缩到 `14 d`，倍数会低于此值）。

> ⚠️ 容量提醒：降采样本身不省空间。Thanos 文档写明，每个原始块会多出 `2` 个降采样块，大小只比原始块略小或相近，三种分辨率都保留时存储可能增加到约 `3` 倍；按本节每点 `2.0 B` 的假设，`raw`、`5m`、`1h` 全部保留 `365d` 也要约 `40.11 TB`，高于全保留原始块的 `28.73 TB`。容量收益来自缩短原始层留存（如 `14d / 90d / 365d`），代价是 `14 d` 之前的数据不能再放大到原始精度；Thanos 文档默认建议各分辨率留存相同 [[8]](https://thanos.io/tip/components/compact.md/)。

### 4.2 为什么降采样必须保存五元组（`min / max / sum / count / counter`）

初学者自己写定时脚本做「预聚合归档」时，最容易犯的口径错误是把 `5 m` 内的 `20` 个 `15 s` 原始样本取算术平均（`avg`）存成 `1` 个浮点数。在 [OBS-01](./01-telemetry-math-histograms.md) 中我们已知，单存均值会彻底摧毁两类关键语义：其一，持续 `30 s` 的 CPU `100%` 毛刺被 `5 m` 均值抹平为温吞的 `35%`，导致历史复盘时 `max_over_time()` 永远找不到峰值；其二，对于单调递增的 `Counter`（期间可能发生进程重启归零），均值毫无物理意义，根本无法计算跨小时的真实请求增量。

Thanos（以及兼容其块规范的企业底座）在格式层面规定，每个降采样块（AggrChunk）必须为每个时间窗口打包存储 5 个正交子块 [[8]](https://thanos.io/tip/components/compact.md/)：

1. **`min` 与 `max`**：精确留存窗口内的真实最低谷与最高毛刺，供 `min_over_time()` 与 `max_over_time()` 无损还原极值。
2. **`sum` 与 `count`**：供 `avg_over_time()` 在跨越多个窗口时通过 $`\sum \text{sum}_i / \sum \text{count}_i`$ 计算严格加权均值（规避「均值的均值」样本数不等偏差）。
3. **`counter`（含重置补偿的合成单调序列）**：Compactor 在扫描原始 `15 s` Counter 序列时，提前识别所有 `v[t] < v[t-1]` 的 Counter Reset 事件并把重置前的累计增量加回后续点，合成一条无翻转的单调累计序列写入 `counter` 子块，确保 `thanos-query` 在开启 `--query.auto-downsampling` 后对 `1 h` 块执行 `rate(http_requests_total[6h])` 时依然保持精确单调语义 [[6]](https://thanos.io/tip/components/query.md/) [[8]](https://thanos.io/tip/components/compact.md/)（更深层的 `rate` 窗口匹配与 Recording Rule 分层算术详见下一篇 [OBS-09](./09-promql-recording-burnrate.md)）。

---

## 第 5 章 · 多区域遥测拓扑与典型故障复盘：为什么跨洋集中推流是反模式

业务横跨欧美亚多区域时，在总部单设一套中心集群、让全球边缘 K8s 跨洋直推全量原始 Pod 指标，是典型的高危反模式。2023 年 11 月 Cloudflare 控制面与分析服务中断复盘 [[21]](https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/) 是相近的先例：控制面主体跑在俄勒冈三个机房的高可用集群上，但日志与分析依赖的 Kafka、ClickHouse 只部署在 PDX-04，部分高可用服务又依赖它们；PDX-04 断电后控制面与分析一起中断（11-02 11:44 UTC 至 11-04 04:25 UTC），复盘承认从未演练过整座 PDX-04 下线。

![三层区域自治架构将跨洋遥测带宽压缩 2000 倍且断网不断警](assets/08-distributed-tsdb-ha/fig-08.svg)

### 5.1 跨洋带宽算术与三层区域自治架构（2000 倍压缩）

对照 `fig-08`，对比「全量直推」与遵循 Google Monarch 原则 [[2]](https://research.google/pubs/monarch-googles-planet-scale-in-memory-time-series-database/) 的「三层区域自治架构」：

- **全量直推反模式**：全站 `10,000,000`（`10M`）条原始序列按 `15 s` 采集，在 Remote Write v1.0 [[13]](https://prometheus.io/docs/specs/prw/remote_write_spec/) 下（按本书估算均摊约 `120 B/sample`）持续跨洋带宽高达：
  $$B_{\text{raw}} = \frac{10{,}000{,}000}{15\text{ s}} \times 120\text{ B} = \mathbf{80.0\text{ MB/s}}$$
  折合月传 `207.36 TB`（按跨洲 `$0.02/GB` 计年耗近 `$50,000`；按本书估算，即便切到用字符串符号表去重的 Remote Write 2.0（[规范](https://prometheus.io/docs/specs/prw/remote_write_spec_2_0/)，目前仍标为实验性）仍需约 `24.0 MB/s`）。一旦海底光缆抖动，边缘队列写满丢弃，中心 Ruler 因断流无法触发本地切流告警（见 [OBS-05](./05-meta-monitoring-plane.md)）。
- **三层区域自治架构**：
  1. **边缘自治层**：集群内双副本 `15 s` 采集并就地触发告警；本地 Recording Rule [[20]](https://prometheus.io/docs/practices/rules/) 剥离 `pod` 标签，按 `500:1` 将 `10,000,000` 序列收敛为 `20,000` 条服务级 SLO 序列并以 `60 s` 步长输出——与 `python3 tools/arith.py recording_speedup 200000 400 24 15 60` 同构（单区 `200000 → 400` 序列、`24` 小时窗下 `15 s → 60 s` 实现 `2000x` 样本压缩）。
  2. **区域底座层**：原始序列仅写入同 Region 底座与 S3（零跨洋流量费），留存 `14 d` 原始块与 `365 d` 降采样块供区域内下钻。
  3. **全球汇聚层**：`write_relabel_configs` 白名单仅放行 `20,000` 条 SLO 序列跨洋上送，带宽降至 $`80.0 / 2000 = \mathbf{0.04\text{ MB/s}}`$，月传仅 `103.68 GB`，秒级支撑全球战情与 GSLB 切流判据。

```yaml
# edge-prometheus-regional-autonomy.yaml —— 仅跨洋推送冒号命名的预聚合 SLO 序列
remote_write:
  - name: global-slo-tier
    url: https://mimir-global.example.org/api/v1/push
    queue_config:
      capacity: 10000
      max_shards: 8
    write_relabel_configs:
      - source_labels: [__name__]
        regex: "^(zone|service|slo):.+:(rate5m|burnrate1h|p99_seconds)$"
        action: keep   # 白名单强拦截：丢弃全部原始 per-pod 序列，跨洋带宽压缩 2000x
```

### 5.2 【示意】分布式时序底座三类高频故障场景与定界树

分布式时序系统将单机进程问题转化为了分布式状态机与对象存储协同问题。结合 Thanos、Grafana Mimir 组件文档（GitLab.com 也用 Grafana Mimir 承载指标 [[22]](https://handbook.gitlab.com/handbook/engineering/monitoring/)），我们将线上最高发的三类故障浓缩为 `fig-09` 的三路定界决策树。

![分布式时序故障按写入环、块合并与读扇出三路定界](assets/08-distributed-tsdb-ha/fig-09.svg)

1. **写入哈希环抖动（边缘 Remote Write 突现 `500` / `5xx` 或 `429`）**：
   - 若返回 `429 Too Many Requests`，说明撞上了租户写入速率限流（`ingestion_rate` / `request_rate`）；若返回 `400` 并报 `err-mimir-max-series-per-user`，才是单租户活跃时间线撞穿了 `max_global_series_per_user` 配额，超出部分直接丢弃（转 [OBS-07](./07-cardinality-explosion.md) 清理高基数标签泄露）。
   - 若返回 `500` / `5xx` 且日志报 `at least 2 live replicas required, could only find 1`，立即打开 Mimir `/ring` 页面检查 `UNHEALTHY` 节点数：当跨两个可用区的同区间 Ingester 因 Gossip 心跳超时（`UNHEALTHY > 1`）或滚动重启间隔短于本地 WAL 回放耗时而同时离线时，便会跌破 `W=2` 法定数导致写入成批失败 [[10]](https://grafana.com/docs/mimir/latest/references/architecture/hash-ring/)。
2. **Compactor 停摆引发 S3 小块堆积过载（小块数 `> 5,000` 个）**：
   - 当监控发现 `thanos_compact_halted == 1`（图中 `halted=1`）或 S3 桶内未合并 `2 h` 块突破 `5,000` 个时，切忌直接删块重启。最常见根因有二：一是误对同一组外部标签启动了两个未分片的 `thanos-compact` 副本，双写竞争产生重叠块触发数据保护自停；二是本地合并临时工作盘容量不足——按 Thanos 文档的最坏情况，本地磁盘需容纳约 `2` 倍于最大压缩级（默认 `2` 周）的块体积：一份下载源块，一份写出合并后的新块；最大块为 `500 GB` 时约需 `1 TB` [[8]](https://thanos.io/tip/components/compact.md/)。若放任小块堆积上万个，Store Gateway 同步块元数据时内存与 S3 `LIST/GET` 将持续过载。
3. **读扇出风暴打崩 Querier（查询 `P99 > 30 s` 或频繁 OOM）**：
   - 首查是否存在脚本或用户在 Grafana 数据源里绕过 Query Frontend 直连 Querier 端口拉取 `30 d` 未切分范围查询；次查 Redis 索引与块缓存命中率是否跌破 `85%` 红线导致请求直接穿透至 S3；最后核查是否漏配 `100,000` 序列熔断上限，任由 `pod=~".*"` 无界正则触发全分片全表扫描 [[17]](https://grafana.com/docs/mimir/latest/references/architecture/components/query-frontend/)。

---

## 第 6 章 · Runbook：分布式时序底座容量、去重与慢查询排障清单

线上遭遇分布式 TSDB 写入拒收、双活曲线翻倍、Compactor 停摆或大盘查询 OOM 时，按以下 12 项量化清单逐条核验：

- [ ] **1. 封禁顶层 `/federate` 全量原始序列抓取**：扫描所有 Prometheus 配置中的 `honor_labels` 与 `/federate` `match[]` 规则。判据：联邦接口仅允许拉取冒号命名的预聚合指标且单次拉取序列数 `< 50,000`（耗时 `< 5 s`）；严禁拉取 `10,000,000` 级原始序列冲击 `28.61 GiB` 单点 Head 墙。
- [ ] **2. 锁定 Thanos Sidecar 边缘 Prometheus 固定 `2 h` 块时长**：核查挂载上传型 Sidecar 的 Prometheus 启动参数。判据：必须同时显式指定 `--storage.tsdb.min-block-duration=2h` 与 `--storage.tsdb.max-block-duration=2h`；不一致立即修正，防止边缘本地压缩与全局 Compactor 产生重叠块冲突。
- [ ] **3. 核验双活副本标签与 `30 s` 惩罚去重生效状态**：在 Thanos Query 或 Grafana 对比开启/关闭 `dedup=true` 时的 `count(up{job="apiserver"})`。判据：开启去重后序列数严格等于真实目标数（无 `2x` 翻倍），且人为重启 `prom-a`（断流 `90 s`）期间曲线在 `30 s` 惩罚窗平滑切向 `prom-b` 零归零缺口。
- [ ] **4. 巡检 Mimir 一致性哈希环健康度与可用区分布**：访问 `/ingester/ring` 并采集 `cortex_ring_members{state="Unhealthy"}`。判据：稳态 `Unhealthy` 节点数恒为 `0`（告警阈值 `> 0` 持续 `2 m`），每个 Ingester 注册的 Token 数与 `-ingester.ring.num-tokens` 一致（默认 `128`），且三副本严格分布在 `3` 个独立可用区以满足 `W=2`、`R=2` 法定数。
- [ ] **5. 门禁管控 Ingester 按可用区串行滚动升级节奏**：审查 Ingester StatefulSet 发布策略与 `PodDisruptionBudget`。判据：必须按可用区分批发布（前一批全部回放完 WAL 进入 `ACTIVE` 满 `2 m` 后再动下一区），严禁跨两个可用区同时重启节点击穿 `W=2` 底线。
- [ ] **6. 严守 `thanos_compact_halted` 归零与 `3x` 工作盘余量**：监控 `thanos_compact_halted` 及桶内未合并块总数（Mimir 没有 halted 指标，看 `MimirCompactorNotRunningCompaction`、`MimirCompactorHasRunOutOfDiskSpace` 等告警）。判据：`halted` 恒为 `0`，待合并原始块积压 `< 5,000` 个，Compactor 挂载 SSD 空闲空间 `≥ 2x` 桶内最大单块体积（Thanos 文档的最坏情况估计，可再加余量）；若触发 `halted=1`，先排重多实例锁冲突，用 `thanos tools bucket inspect` 定位问题块，再用 `thanos tools bucket mark --marker=no-compact-mark.json` 把它排除出压缩。
- [ ] **7. 强制所有查询流量经由 Query Frontend 切分与对齐**：在网络策略（NetworkPolicy）封堵 Grafana 直连 `Querier` 端口的路径。判据：`100%` 外部 PromQL 经过 Query Frontend，开启 `align_queries_with_step: true`、`split_queries_by_interval: 24h` 与 `16` 路 `query_sharding_total_shards`。
- [ ] **8. 用 `tools/arith.py fanout` 核算存储分片数上限与合并度**：统计单次范围查询实际触达的 Store Gateway / `vmstorage` 分片数 $`K`$。判据：单次查询扇出分片数控制在 `K ≤ 32`（靠块合并与时间/租户分区裁剪无关分片）；若 $`K \ge 64`$（`1%` 单点慢尾放大至 `47.44%`），必须扩容 Compactor 分片合并度并启用 Store 块分区过滤。
- [ ] **9. 监控三级缓存命中率防止穿透打爆 S3 `GET` 配额**：采集 Frontend Results Cache、Store Index Cache 与 Chunks Cache 命中率及 `thanos_objstore_bucket_operations_total{operation="get"}`。判据：索引缓存命中率 `≥ 85%`，单个前缀的 S3 `GET` 速率远低于每分区前缀至少 `11,000 req/s` 的起步能力（建议稳态 `< 1,500 req/s`），并留意突发时 `503 Slow Down` 计数。
- [ ] **10. 锁死单查询序列上限 `100,000` 与压缩块字节熔断**：检查 Mimir `max_fetched_series_per_query`、Thanos Store 的 `--store.limits.request-series` 或 VictoriaMetrics `-search.maxUniqueTimeseries`。判据：生产环境单查询匹配序列硬上限 `≤ 100,000` 条、单查询块拉取 `≤ 2 GiB`，杜绝无界正则引发 Querier OOM。
- [ ] **11. 校验三级降采样分层过期策略防止存储倒挂**：核对 Compactor 保留期参数 `--retention.resolution-raw`、`-5m`、`-1h`。判据：每级留存不短于下一级降采样所需的块龄（`5m` 需原始块满 `40 h`、`1h` 需满 `10 d`）；若为省容量采用递增阶梯（如 `14d < 90d < 365d`），需接受 `14 d` 前无法放大到原始精度（Thanos 文档默认建议各级留存相同），确认 `> 40 h` 块产出完整 `min/max/sum/count/counter` 五元组且查询端启用自动降采样步长路由。
- [ ] **12. 审计跨区域（WAN）Remote Write 白名单与边缘告警独立性**：核查边缘集群 `write_relabel_configs` 与跨区网卡出向带宽。判据：跨大洲链路严禁推送 `pod` 级原始序列，经 `500:1` 边缘 Recording Rule（`60 s` 步长）收敛后跨区带宽压缩 `≥ 500x`～`2000x`，且拔断跨区专线演练时本地核心 SLO 告警仍能在 `2 m` 内正常触发。

## 延伸阅读

- 📎 [OBS-05｜信号与采集｜观测系统自身的独立故障域：Dead Man's Switch 心跳、带外控制面解耦、断网逃生通道与公开监控失明复盘](./05-meta-monitoring-plane.md)：跨区断网下的边缘自治告警与逃生通道设计。
- 📎 [OBS-06｜时序与高基数｜时序引擎内部解剖：Gorilla 双重增量与 XOR 压缩、倒排索引（Postings）、WAL 回放内存峰值与块合并](./06-tsdb-gorilla-internals.md)：`2 h` 块内 Gorilla `1.366 B/sample` 编码与 Postings 交并算术。
- 📎 [OBS-07｜时序与高基数｜高基数内存爆炸与限流护栏：动态标签乘法放大、Series Churn 序列抖动、Relabel 拦截与多租户配额](./07-cardinality-explosion.md)：写入前 Relabel 拦截与租户活跃序列配额门禁。
- 📎 [OBS-09｜时序与高基数｜时序查询算术与慢查询治理：rate/increase 窗口盲区、子查询扫描放大、Recording Rule 分层与规则评估延迟](./09-promql-recording-burnrate.md)：分层 Recording Rule 命名规范、子查询放大与多窗口 Burn Rate 评估时延。
- 📎 [OBS-20｜AI 遥测与成本｜可观测性 FinOps 与价值治理：采集/跨区流量/存储全链路单价、零查询僵尸指标清退、动态降采样与 ROI 核算](./20-observability-finops.md)：跨区流量与 S3 分层单价核算及零查询僵尸指标清退。
- 📎 [OBS-22｜索引｜可观测性算术速查：七组公式、适用条件与复算脚本](./22-observability-arithmetic.md)：`cardinality`、`gorilla`、`fanout`、`recording_speedup` 复算脚本速查。

## 参考文献

[1] Prometheus Authors. Federation. Prometheus documentation [https://prometheus.io/docs/prometheus/latest/federation/](https://prometheus.io/docs/prometheus/latest/federation/)

[2] Colin Adams, Luis Alonso, Benjamin Atkin, John Banning, Sumeer Bhola, Rick Buskens, Ming Chen, Xi Chen, Yoo Chung, Qin Jia, Nick Sakharov, George Talbot, Adam Tart, Nick Taylor. Monarch: Google's Planet-Scale In-Memory Time Series Database. Proceedings of the VLDB Endowment, Vol. 13, No. 12 (2020) [https://research.google/pubs/monarch-googles-planet-scale-in-memory-time-series-database/](https://research.google/pubs/monarch-googles-planet-scale-in-memory-time-series-database/)

[3] Tuomas Pelkonen, Scott Franklin, Justin Teller, Paul Cavallaro, Qi Huang, Justin Meza & Kaushik Veeraraghavan. Gorilla: A Fast, Scalable, In-Memory Time Series Database. Proceedings of the VLDB Endowment, Vol. 8, No. 12 (2015) [https://www.vldb.org/pvldb/vol8/p1816-teller.pdf](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)

[4] Thanos Authors. Design. Thanos documentation (tip) [https://thanos.io/tip/thanos/design.md/](https://thanos.io/tip/thanos/design.md/)

[5] Thanos Authors. Thanos Sidecar Component & Object Storage Block Upload Specification (2024) [https://thanos.io/tip/components/sidecar.md/](https://thanos.io/tip/components/sidecar.md/)

[6] Thanos Authors. Thanos Query Component & Penalty-Based Deduplication Algorithm (2024) [https://thanos.io/tip/components/query.md/](https://thanos.io/tip/components/query.md/)

[7] Thanos Authors. Thanos Store Gateway & Index-Header Lazy Mmap Architecture (2024) [https://thanos.io/tip/components/store.md/](https://thanos.io/tip/components/store.md/)

[8] Thanos Authors. Thanos Compactor, Retention Policies & Five-Aggregation Downsampling Format (2024) [https://thanos.io/tip/components/compact.md/](https://thanos.io/tip/components/compact.md/)

[9] Grafana Labs. Grafana Mimir advanced architecture. Grafana Mimir documentation (latest) [https://grafana.com/docs/mimir/latest/references/architecture/](https://grafana.com/docs/mimir/latest/references/architecture/)

[10] Grafana Labs. Grafana Mimir Consistent Hash Ring & Zone-Aware Quorum Replication (2024) [https://grafana.com/docs/mimir/latest/references/architecture/hash-ring/](https://grafana.com/docs/mimir/latest/references/architecture/hash-ring/)

[11] Grafana Labs. Grafana Mimir Split-and-Merge Compactor Design & Sharding Scalability (2024) [https://grafana.com/docs/mimir/latest/references/architecture/components/compactor/](https://grafana.com/docs/mimir/latest/references/architecture/components/compactor/)

[12] CNCF Cortex Authors. Cortex Horizontally Scalable Multi-Tenant Prometheus Architecture (2024) [https://cortexmetrics.io/docs/architecture/](https://cortexmetrics.io/docs/architecture/)

[13] Prometheus Authors. Prometheus Remote-Write 1.0 specification [https://prometheus.io/docs/specs/prw/remote_write_spec/](https://prometheus.io/docs/specs/prw/remote_write_spec/)

[14] VictoriaMetrics Authors. VictoriaMetrics: Cluster version. VictoriaMetrics documentation (latest) [https://docs.victoriametrics.com/cluster-victoriametrics/](https://docs.victoriametrics.com/cluster-victoriametrics/)

[15] VictoriaMetrics Authors. VictoriaMetrics Single-Server & Storage Architecture Documentation (2024) [https://docs.victoriametrics.com/victoriametrics/](https://docs.victoriametrics.com/victoriametrics/)

[16] Jeffrey Dean & Luiz André Barroso. The Tail at Scale. Communications of the ACM, Vol. 56, No. 2, pp. 74–80 (2013) [https://doi.org/10.1145/2408776.2408794](https://doi.org/10.1145/2408776.2408794)

[17] Grafana Labs. Grafana Mimir Query Frontend & Query Scheduler — Interval Splitting, AST Sharding & Caching (2024) [https://grafana.com/docs/mimir/latest/references/architecture/components/query-frontend/](https://grafana.com/docs/mimir/latest/references/architecture/components/query-frontend/)

[18] Thanos Authors. Thanos Query Frontend: Time-Range Splitting, Sharded Queries & Response Caching (2024) [https://thanos.io/tip/components/query-frontend.md/](https://thanos.io/tip/components/query-frontend.md/)

[19] Amazon Web Services. Best practices design patterns: optimizing Amazon S3 performance. Amazon S3 User Guide [https://docs.aws.amazon.com/AmazonS3/latest/userguide/optimizing-performance.html](https://docs.aws.amazon.com/AmazonS3/latest/userguide/optimizing-performance.html)

[20] Prometheus Authors. Prometheus Practices — Recording Rules Naming & Aggregation Hierarchy (2024) [https://prometheus.io/docs/practices/rules/](https://prometheus.io/docs/practices/rules/)

[21] Cloudflare Engineering. Post-Mortem on Cloudflare Control Plane and Analytics Outage (Nov 2, 2023) [https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/](https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/)

[22] GitLab. Monitoring of GitLab.com. The GitLab Handbook [https://handbook.gitlab.com/handbook/engineering/monitoring/](https://handbook.gitlab.com/handbook/engineering/monitoring/)

---

上一篇：[OBS-07｜时序与高基数｜高基数内存爆炸与限流护栏：动态标签乘法放大、Series Churn 序列抖动、Relabel 拦截与多租户配额](./07-cardinality-explosion.md) · [目录](./README.md) · 下一篇：[OBS-09｜时序与高基数｜时序查询算术与慢查询治理：rate/increase 窗口盲区、子查询扫描放大、Recording Rule 分层与规则评估延迟](./09-promql-recording-burnrate.md)

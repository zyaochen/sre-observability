# OBS-15｜持续剖析与关联｜多维信号一跳闭环：Exemplar 从分位数毛刺跳进慢 Trace、Span Profiles 绑定火焰图与 K8s 事件对齐

> **一句话**：采购齐指标、日志、链路与持续剖析四套存储并不等于建成统一可观测系统；缺失跨信号显式锚点时，值班工程师面对 P99 毛刺仍要耗费 `15 min`（`900 s`）跨控制台手工抄写时间窗盲搜——唯有靠 OpenMetrics Exemplar 将 `trace_id` 钉在直方图分桶上、用尾部采样保底策略根除 `404 Trace Not Found`、将活跃 `span_id` 写入线程本地槽位切出 `800 ms` 慢调用火焰图，并以统一 OTel 资源语义承接突破 etcd `1 h` 驱逐窗口的 K8s 事件流，才能把四维定界压至 `45 s` 一跳直达。
>
> 🎯 **这篇文档解决什么问题**：生产集群即便备齐 Prometheus/Mimir、ClickHouse/Loki、Tempo/Jaeger 与 Pyroscope/Parca，故障现场仍常陷入四大断裂：点散点报 `404 Trace Not Found`、线程池复用致 MDC 日志串线、`800 ms` 慢请求热点在 `60 s` 全局火焰图被稀释至 `0.11%`，以及容器被杀 `65 min` 后 `OOMKilling` 事件已被 etcd 清除。本篇从协议编码、内存环形缓冲算术、一致性路由与内核线程存储给出关联工程与门禁。
>
> 使用方式：第 1 章量化「转椅复制粘贴税」并建立双坐标模型；第 2 章拆解 OpenMetrics Exemplar、环形缓冲算术与防 `404` 尾采协同；第 3 章剖析日志 `trace_id` 作用域注入与 `10 bit` Bloom 索引召回；第 4 章详解 Span Profiles 线程本地存储与 `BPF_MAP_TYPE_TASK_STORAGE`；第 5 章对齐 OTel 资源语义与单副本 `k8sobjectsreceiver`；线上验收翻第 6 章 12 条 Runbook。公开规范核对于 2026 年 12 月。

## 导读 · 先给结论

- **无显式外键的多信号底座每次事故制造 `15 min`（`900 s`）「转椅复制粘贴税」**。人工框选 `±2 min` 时间窗跨四套查询语言比对时间戳，易因时钟偏斜与高并发混叠误判，吞掉 `99.9%` 月度 SLO（`43.2 min`）三分之一预算；嵌入 `{trace_id, span_id}` 与统一资源键后，四跳总耗时压至 `45 s`。
- **Exemplar 须算准 TSDB 内存环形缓冲与尾部采样保底契约，否则易遇 `404` 或 `8.33 min` 现场覆写**。Prometheus `--enable-feature=exemplar-storage` 使用内存单环数组（官方文档给出仅含 `trace_id` 的 Exemplar 约 `100 B`/条，本文带上 `span_id` 并留余量按约 `200 B`/条估算）[[2]](https://prometheus.io/docs/prometheus/latest/feature_flags/#exemplars-storage)；`200 条/s` 写入下默认 `100,000` 条仅留存 `8.33 min`，须扩至 `720,000` 条（`137.33 MiB`）锁住 `60 min` 窗口，并在尾采配置 `exemplar.sampled=true` 保底 [[9]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/tailsamplingprocessor) [[10]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/connector/spanmetricsconnector)，避免健康流丢弃 `99%` 引发悬空死链。
- **日志不宜靠采集端正则抠 ID，应在 Span `Scope` 边界成对注入与清理结构化 `trace_id`/`span_id`**。写入 OTel Logs 原生 `16 B` `TraceId` 与 `8 B` `SpanId` [[12]](https://opentelemetry.io/docs/specs/otel/logs/data-model/#trace-context-fields)，`finally` 弹出 MDC 防线程池串线 [[13]](https://github.com/open-telemetry/opentelemetry-java-instrumentation/blob/main/docs/logger-mdc-instrumentation.md)；配合列式库 `bloom_filter` 跳块索引（按本文 `10 bit`、`k=7` 算例可跳过 `99.18%` 数据块），以 `<50 ms` 召回堆栈为目标 [[14]](https://clickhouse.com/docs/concepts/features/performance/skip-indexes/skipping-indexes)。
- **Span Profiles 借用户态 `24 B` 线程槽位或 `BPF_MAP_TYPE_TASK_STORAGE` 绑定 `span_id`，防止低频长尾被全局均值淹没**。`8` 核容器 `60 s`（`480,000 ms` 核时）内，单次 `520 ms` JSON 序列化仅占 `0.11%`；绑定 `span_id` 后，`99 Hz` 命中的 `51` 个栈样本与 `240 ms` 锁等待将 `100%` 剥离为专属火焰图 [[16]](https://github.com/open-telemetry/opentelemetry-ebpf-profiler) [[17]](https://grafana.com/docs/pyroscope/latest/configure-client/trace-span-profiles/)。
- **基础设施层须统一 OTel 资源键（`v1.28`），并用单副本 `k8sobjectsreceiver`（`watch`）突破 etcd `1 h` 事件驱逐**。`kube-apiserver` 默认 `--event-ttl=1h`（`60 min`）[[22]](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-apiserver/)；容器遇 `FailedMount` 或 `OOMKilling` 瞬死时零应用遥测，须把事件流归档 `30 d` 同屏叠加 [[23]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/receiver/k8sobjectsreceiver)。

本文紧扣四个工程维度：信号保真与口径消除时间窗盲猜、MDC 串线与 `404` 断链；采集背压与隔离用定长环形缓冲、`<15 ns` 内存写标签与单副本 Watch 护住控制面；高基数与存储引擎将 `trace_id` 隔离在 Exemplar 与列式 Bloom 列外；信噪比与单位成本以 `2.48%` Trace 留存率（`107.35 GB/day`）与 `0.0178%` 剖析 CPU 开销把定界压至 `45 s`。

| 章节 | 回答的线上排障痛点 | 核心关联机制与关键阈值 | 验证查询与工具 |
|---|---|---|---|
| 第 1 章 · 双坐标关联模型 | 为什么四套工具齐全却仍要花 `15 min` 盲搜？高基数 ID 放哪不炸内存？ | 转椅税拆解（`900 s` vs `45 s`）、请求轴 × 资源轴双坐标 | `arith.py cardinality`、跳转链路审计 |
| 第 2 章 · Exemplar 与防 404 | 如何从 P99 毛刺点进慢 Trace？为何点击散点常报 `404` 或数据消失？ | OpenMetrics `≤128 字符`、`720,000` 环形槽、尾采锚点保底 | `/api/v1/query_exemplars`、`arith.py tail_sample` |
| 第 3 章 · 链路与日志互跳 | 怎样在数十 TB 日志里 `<50 ms` 查出慢 Span 报错且杜绝线程池串线？ | Scope 边界 MDC 注入清理、OTLP `16 B` `TraceId`、`10 bit` Bloom | `arith.py bloom_skip`、ClickHouse 块跳过率 |
| 第 4 章 · Span Profiles | `800 ms` 慢 Span 既无报错也无慢 SQL，如何看清内部 CPU 与锁耗时？ | `24 B` 线程本地槽位、`BPF_MAP_TYPE_TASK_STORAGE`、`51` 栈样本 | `arith.py profile_cpu`、Pyroscope / OTel Profiler |
| 第 5–6 章 · 语义与 K8s 事件 | 标签名各异怎么联查？Pod 凌晨 OOM 重启为何早高峰查不到 K8s 事件？ | OTel 资源语义字典、etcd `1 h` TTL、单副本 `k8sobjectsreceiver` | `kubectl get events`、12 项量化 Runbook |

---

## 第 1 章 · 消除「转椅复制粘贴税」：跨信号双坐标模型与基数隔离准则

2010 年 Google Dapper 论文确立了基于全局追踪树还原 RPC 因果路径的范式 [[7]](https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/)，2015 年 SOSP 发表的 Pivot Tracing 进一步展示：用 Happened-Before Join 把动态因果上下文与运行时插桩采到的指标和执行状态联结，可以摆脱事先写死的静态埋点 [[8]](https://doi.org/10.1145/2815400.2815415)。然而在大量云原生生产环境里，指标、日志、链路与剖析依然运行在四套彼此失联的查询孤岛上。

### 1.1 【示意】拆解 `15 min`（`900 s`）手工对齐损耗：隐式时间窗相关性为什么在微突发下失效

凌晨两点收到 `CheckoutService` P99 时延突破 `800 ms` 告警时，缺乏跨信号显式锚点的团队被迫执行一套被称为「转椅排障」（Swivel-Chair Troubleshooting）的机械流程。图 `fig-01` 对比了四步排障路径在手工时间窗对齐与显式锚点一跳跳转下的示意耗时分布（按本场景拆解的估算，不是实测）：

![显式锚点一跳关联把跨信号排障耗时从 15 min 压至 45 s](assets/15-exemplars-signal-correlation/fig-01.svg)

逐段复盘图 `fig-01` 中吞噬 `900 s`（`15 min`）排障黄金窗口的四道摩擦：

1. **指标毛刺 → 慢 Trace（手工 `240 s` vs 一跳 `10 s`）**：看到 `02:14:00`～`02:14:30` P99 尖峰后，切去 Tempo 手抄服务名与时间窗筛选慢调用；受时钟偏斜与 `1.0%` 随机头采丢包拖累，反复放宽条件耗时 `240 s`，而点击分桶 Exemplar 散点直开瀑布图仅需 `10 s` [[11]](https://grafana.com/docs/grafana/latest/fundamentals/exemplars/)。
2. **慢 Span → 异常日志（手工 `210 s` vs 一跳 `10 s`）**：定位 `OrderPricing` 子 Span 耗时 `800 ms` 后，无 `trace_id` 时只能按 Pod 名加 `800 ms` 窗口搜日志；`5,000 RPS` 实例刷出约 `16,000` 行混叠日志，人工剥离需 `210 s`，按 `{trace_id, span_id}` 下钻 `10 s` 即命中 `4` 行现场日志 [[12]](https://opentelemetry.io/docs/specs/otel/logs/data-model/#trace-context-fields)。
3. **慢 Span → CPU 火焰图（手工 `270 s` vs 一跳 `15 s`）**：若 Span 内无慢 SQL 也无报错，切剖析台查 `1 min` 全局火焰图会被数千正常请求平摊，翻找耗时 `270 s`；启用 Span Profiles 直开专属切片 `15 s` 即可锁定热点 [[17]](https://grafana.com/docs/pyroscope/latest/configure-client/trace-span-profiles/)。
4. **Pod 重启 → K8s 事件（手工 `180 s` vs 一跳 `10 s`）**：切终端敲 `kubectl describe pod` 翻查事件耗时 `180 s`（超 `1 h` 即清空）；同屏叠加持久化 `k8s.pod.name` 事件流仅需 `10 s`。

四步累加，传统手工对齐仅在工具切换与条件试错上就白白烧掉 $`240 + 210 + 270 + 180 = 900\text{ s}`$（`15 min`），而显式锚点一跳闭环仅需 $`10 + 10 + 15 + 10 = 45\text{ s}`$，定界效率提升 `20` 倍。

### 1.2 双坐标关联公理：为什么不能把 `trace_id` 塞进时序标签集

为什么不能直接写 `http_server_duration_seconds_bucket{service="checkout", trace_id="4bf92f..."}`？答案写死在 TSDB 倒排索引内存算术里（见 [OBS-06](./06-tsdb-gorilla-internals.md) 与 [OBS-07](./07-cardinality-explosion.md)）。调用 `tools/arith.py cardinality` 复算常规四维低基数标签（`50` 服务 × `20` 路由 × `12` 状态桶 × `80` Pod，单序列常驻约 `3072 B`）：

```bash
python3 tools/arith.py cardinality 3072 50 20 12 80
# 输出：active series 960,000, Head RAM 2812.5 MiB (2.747 GiB)
```

静态维度笛卡尔积为 `960,000` 条活跃序列，占 Head 内存 `2812.5 MiB`（`2.747 GiB`）。一旦把 `128 bit` `trace_id` 塞入标签，`10,000 RPS` 在单个 `2 h`（`7,200 s`）Head 块内即制造 $`7.2 \times 10^7`$ 条一次性序列，索取约 `206 GiB` 内存直接触发 OOM。生产多信号关联应拆分为两条正交坐标轴，如图 `fig-02` 所示：

![请求标识与资源语义约定构成四类信号无损跳转的双坐标轴](assets/15-exemplars-signal-correlation/fig-02.svg)

- **纵向请求轴（`trace_id` `128 bit` + `span_id` `64 bit`）**：遵循 W3C TraceContext [[6]](https://www.w3.org/TR/trace-context/)，不进入 TSDB 标签。指标层以旁路附件 Exemplar 挂在 `15 s` 直方图分桶外；链路层做瀑布图主键并锁定 `800 ms` 慢 Span；日志层以 `16 B`/`8 B` 列配合 `10 bit` Bloom 稀疏索引跳过 `99.18%` 数据块、`<50 ms` 召回；剖析层写入线程槽位标记 `99 Hz` 栈样本。
- **横向资源轴（`service.name`、`k8s.pod.name`、`k8s.node.name`、`host.id`）**：遵循 OTel 资源语义约定 [[20]](https://opentelemetry.io/docs/specs/semconv/resource/)，在五类信号（含突破 etcd `1 h` TTL 的 K8s 事件）中保持同名同值，在未生成 `trace_id`（如挂载失败、节点死锁）时充当兜底关联键。

---

## 第 2 章 · 从分位数毛刺一跳进慢 Trace：OpenMetrics Exemplar 与尾部采样防 `404` 工程

直方图分桶抹平了单请求身份（见 [OBS-01](./01-telemetry-math-histograms.md)）。OpenMetrics 1.0 与 OTel Metrics 引入 Exemplar（代表性样本锚点），在不新增 `1` 条 TSDB 时间线的前提下把慢调用主键挂到分桶行尾 [[1]](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md) [[4]](https://opentelemetry.io/docs/specs/otel/metrics/data-model/#exemplars)。

### 2.1 OpenMetrics 协议线格式、`128` 字符硬上限与 SDK `ExemplarReservoir` 算法

许多服务接入 OTel SDK 后抓不到半颗散点，首要原因在抓取内容协商：经典 `text/plain; version=0.0.4` 语法不支持 Exemplar，Scraper 必须在 `Accept` 头声明 `application/openmetrics-text; version=1.0.0`（或走原生 Protobuf），服务端才会输出 `#` 锚点后缀 [[1]](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md)：

```text
# TYPE http_server_request_duration_seconds histogram
http_server_request_duration_seconds_bucket{http_route="/checkout",le="0.25"} 49650
http_server_request_duration_seconds_bucket{http_route="/checkout",le="0.5"} 49890 # {span_id="3a91c04f88b210e4",trace_id="4bf92f3577b34da6a3ce929d0e0e4736"} 0.384 1764768852.114
http_server_request_duration_seconds_bucket{http_route="/checkout",le="1.0"} 49992 # {span_id="7f3a9d1204bc8810",trace_id="91e0c42a88134f09b71d5530a9c8e112"} 0.820 1764768854.602
http_server_request_duration_seconds_bucket{http_route="/checkout",le="+Inf"} 50000 # {span_id="19b04e77c2109a3f",trace_id="c8015a9e334142b890f12248d7e603ab"} 1.430 1764768856.019
# EOF
```

须守住三条协议与 SDK 约束：

1. **`128` 字符总长度上限**：OpenMetrics 1.0 规定 Exemplar 标签名与标签值的 UTF-8 字符总长不得超过 `128` 字符，并允许接收端丢弃 Exemplar；Prometheus 对越界 Exemplar 只丢弃这一条并记 debug 日志，不会让整次 Scrape 失败，所以越界时散点会无声消失。`trace_id`（`8+32=40`）加 `span_id`（`7+16=23`）共 `63` 字符，切忌混入长 URL 或 UA。
2. **分桶水塘抽样（`AlignedHistogramBucketExemplarReservoir`）**：`15 s` 窗口内高分桶 `le="1.0"` 涌入请求（如 `820 ms` 慢调用）时，SDK 为每个显式桶维护 `1` 个槽位水塘 [[5]](https://opentelemetry.io/docs/specs/otel/metrics/sdk/#exemplar)，通过 `TraceBased` 过滤（`IsSampled() == true`）即原子覆写；指数直方图则用 `SimpleFixedSizeExemplarReservoir`（槽数默认取 `min(20, max_buckets)`）。
3. **事件级精确时间戳**：末尾 `1764768854.602` 记录该 `820 ms` 请求真实完成时刻而非 `15 s` 抓取时刻，消除采样相位模糊。

### 2.2 Prometheus 内存环形缓冲（`exemplar-storage`）容量与留存窗口算术

Prometheus 与 Mimir Ingester 将全部 Exemplar 存于定长内存环形数组（In-Memory Circular Buffer），不写进两小时长期磁盘块以防高基数污染对象存储 [[2]](https://prometheus.io/docs/prometheus/latest/feature_flags/#exemplars-storage)。图 `fig-03` 展示了从分桶抽样到环形覆写的容量算术：

![Exemplar 驻留内存环形缓冲，容量失算将在 8.33 min 内冲掉现场](assets/15-exemplars-signal-correlation/fig-03.svg)

设最大槽位数为 $`N_{\text{cap}}`$（默认常见 `100,000` 条），每抓取周期 $`T_{\text{scrape}}`$（`15 s`）更新并刷出新锚点的分桶数为 $`B_{\text{updated}}`$，则写入速率 $`R_{\text{ex}}`$ 与留存时间窗 $`W_{\text{ret}}`$ 为：

$$R_{\text{ex}} = \frac{B_{\text{updated}}}{T_{\text{scrape}}}, \qquad W_{\text{ret}} = \frac{N_{\text{cap}}}{R_{\text{ex}}}$$

设实例抓取 `600` 条活跃直方图，每条每 `15 s` 有 `5` 个分桶更新（$`B_{\text{updated}} = 3,000`$），则 $`R_{\text{ex}} = 3,000 / 15\text{ s} = \mathbf{200\text{ 条/s}}`$：

- **默认容量失算陷阱（仅撑 `8.33 min`）**：$`N_{\text{cap}} = 100,000`$ 时 $`W_{\text{ret}} = 100,000 / 200 = 500\text{ s} \approx \mathbf{8.33\text{ min}}`$——值班人员收到告警 `9 min` 后打开面板，起障首波慢散点已被新流量覆盖。
- **`60 min` 安全窗口扩容**：锁定 `60 min`（`3,600 s`）需槽位 $`N_{\text{cap}} = 200 \times 3,600 = \mathbf{720,000}`$ 条。官方文档给出仅含 `trace_id` 的单条约 `100 B`，本文带 `span_id` 并留余量按约 `200 B` 估算，总内存仅 $`M_{\text{ex}} = 720,000 \times 200\text{ B} / 1024^2 \approx \mathbf{137.33\text{ MiB}}`$，付出 `137.33 MiB` 即可把 `1` 跳现场锁住 `60 min` [[2]](https://prometheus.io/docs/prometheus/latest/feature_flags/#exemplars-storage) [[3]](https://prometheus.io/docs/prometheus/latest/querying/api/#querying-exemplars)：

```yaml
# CLI: --enable-feature=exemplar-storage（Prometheus 3.9 起 native-histograms 特性开关已是 no-op，原生直方图改用 scrape_native_histograms: true 配置项开启）
global:
  scrape_interval: 15s
  scrape_protocols: [PrometheusProto, OpenMetricsText1.0.0, PrometheusText0.0.4]
storage:
  exemplars:
    max_exemplars: 720000 # 200 条/s × 3600 s = 60 min 留存（约 137.33 MiB RAM）
```

```bash
# 核验最老 Exemplar 存活时长（>= 3600 s）与 /checkout 路由 P99 散点召回
curl -s 'http://prometheus:9090/api/v1/query?query=(time()-prometheus_tsdb_exemplar_last_exemplars_timestamp_seconds)'
curl -sG 'http://prometheus:9090/api/v1/query_exemplars' \
  --data-urlencode 'query=histogram_quantile(0.99, sum by (le) (rate(http_server_request_duration_seconds_bucket{http_route="/checkout"}[5m])))' \
  --data-urlencode "start=$(($(date +%s)-900))" --data-urlencode "end=$(date +%s)" | jq '.data[0].exemplars[-2:]'
```

### 2.3 根除「点击散点报 `404 Trace Not Found`」：尾部采样与 Exemplar 保底协同架构

散点入库后最常见的生产事故是：点击 Grafana 钻石散点跳往 Tempo，却弹出 `404 Trace Not Found`。 根源在于 「应用端 `AlwaysOn` 头采放行 + 中心网关尾部采样（Tail Sampling）」 的策略割裂 [[9]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/tailsamplingprocessor) [[11]](https://grafana.com/docs/grafana/latest/fundamentals/exemplars/)：入口 SDK 将全部请求标为 `sampled=01`，水塘随意将一笔 `220 ms`、HTTP `200` 的请求挂作 `le="0.25"` 桶锚点；`15 s` 后网关执行尾部采样，用 `tools/arith.py tail_sample` 核算 `200,000 spans/s` 集群（等待 `15 s`、单 Span `1024 B`、慢错占 `1.5%`、健康抽样 `1.0%`、落盘 `250 B/span`）：

```bash
python3 tools/arith.py tail_sample 200000 15 1024 1.5 1.0 250
# 输出：router state 2.86 GiB, effective keep 2.48%, retained 107.35 GB/day
```

哈希路由缓冲 `2.86 GiB` 状态等待 `15 s` 后，全集群总留存率仅 `2.48%`（落盘 `107.35 GB/day`），对常规健康流直接丢弃 `99%`。未达慢阈值（如 `500 ms`）的分桶散点有 `99%` 概率被网关粉碎，造成大面积 `404` 死链。图 `fig-04` 给出根除 `404` 的双保险拓扑：

![尾部采样与 Exemplar 策略对齐才能根除 404 悬空断链](assets/15-exemplars-signal-correlation/fig-04.svg)

- **网关同源派生或 SDK 显式钉死**：一是业务 SDK 负责上报 `100%` 全量直方图计数（守住分位数无偏口径），但自定义 `ExemplarFilter` 仅对 `≥250 ms` 或错误请求挂锚点并打上 `exemplar.sampled = true` 属性；二是网关 `tailsamplingprocessor` 置顶 `pin-exemplar-traces` 规则对齐 `250 ms` 慢阈值（或由尾采后的 `spanmetrics` 抽取已留存锚点 [[10]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/connector/spanmetricsconnector)），确保每颗散点 `100%` 落盘可查：

```yaml
processors:
  tail_sampling:
    decision_wait: 15s # 200,000 spans/s 驻留 2.86 GiB
    num_traces: 300000
    policies:
      - { name: pin-exemplar, type: boolean_attribute, boolean_attribute: { key: exemplar.sampled, value: true } }
      - { name: slow-250ms, type: latency, latency: { threshold_ms: 250 } }
      - { name: errors, type: status_code, status_code: { status_codes: [ERROR] } }
      - { name: baseline-1pct, type: probabilistic, probabilistic: { sampling_percentage: 1.0 } } # 总留存 2.48% (107.35 GB/d)
```

---

## 第 3 章 · 链路与日志双向互跳：作用域 MDC 注入防串线与列式稀疏索引召回

定位到耗时 `800 ms` 的慢 Span 后，工程师需要立刻看到该次执行内部抛出的业务警告、SQL 绑定参数或重试退避现场。若日志仍输出纯文本并指望采集端靠正则表达式抠取 `trace_id`，不仅浪费日志 Agent `30%` 以上的 CPU（见 [OBS-10](./10-log-collection-schema.md)），更会在异步线程池与协程切换中引发致命的日志串线污染。

### 3.1 生命周期作用域（`Scope`）成对绑定与线程池串线根治

OpenTelemetry Logs 数据模型直接在顶层 `LogRecord` 中定义了定长 `16 B` 二进制 `TraceId`、`8 B` 二进制 `SpanId` 与 `TraceFlags` 原生字段（数据模型里是 `1 B`，OTLP Protobuf 中放在 `fixed32 flags` 的低 `8` 位） [[12]](https://opentelemetry.io/docs/specs/otel/logs/data-model/#trace-context-fields)。图 `fig-05` 拆解了从解析 `55 B` W3C `traceparent` 请求头到列式存储毫秒级召回的完整时序：

![生命周期作用域注入与清理 MDC 根治线程池日志串线](assets/15-exemplars-signal-correlation/fig-05.svg)

对照图 `fig-05`，生产级日志桥接须守住三条上下文边界纪律：

1. **仅在活跃 `Scope` 生命周期内注入并由 `finally` 清理**：在 Java（Logback/Log4j2 `MDC`）[[13]](https://github.com/open-telemetry/opentelemetry-java-instrumentation/blob/main/docs/logger-mdc-instrumentation.md)、Python（`contextvars`）或 Rust（`tracing`）中，切勿手工调 `MDC.put("trace_id", id)` 而漏掉清理。一旦工作线程抛异常提前返回未清 `ThreadLocal`，归还线程池后处理的下一笔健康任务将继续沿用故障请求的 `32` 位十六进制 `trace_id`，导致单条慢链路混入数百行跨租户幽灵日志。标准做法是交由 OTel Log Bridge 或 `try (Scope s = span.makeCurrent())` 自动压栈并在 `close()` 恢复快照。
2. **显式传递而非隐式继承**：Go 无线程本地存储，须向结构化日志库（`log/slog` 或 `zap`）显式传入 `ctx`，在内存栈上直接提取 `trace.SpanContextFromContext(ctx)`，零正则开销。
3. **禁止把 `trace_id` 提升为 Loki 流标签（Stream Label）**：若配进 `{service="checkout", trace_id="..."}` 流索引，高并发独立流将冲高 Index Gateway 内存；须写入 Loki 3.0+ Structured Metadata [[15]](https://grafana.com/docs/loki/latest/get-started/labels/structured-metadata/) 或 ClickHouse 独立列。

### 3.2 `10 bit` Bloom Filter 稀疏索引算术：如何在数十 TB 日志中 `<50 ms` 召回单次调用

当单日日志量达到 `10 TB` 且未对高基数 `TraceId` 建传统 B+ 树主索引时，为什么从 Tempo 点击慢 Span 跳往 ClickHouse 或 Loki 依然能在 `<50 ms`（`50 ms` 以内）返回精确日志？核心加速引擎是按列式数据颗粒（Granule，ClickHouse 默认 `8,192` 行一块）建立、存放在数据分片独立索引文件里的 Bloom Filter 跳块索引（Skipping Index） [[14]](https://clickhouse.com/docs/concepts/features/performance/skip-indexes/skipping-indexes)。

调用 `tools/arith.py bloom_skip` 计算为每个唯一 `TraceId` 分配 `10 bit` 位图预算时的最优哈希函数个数与块跳过率：

```bash
python3 tools/arith.py bloom_skip 10
# 输出：k=7 hashes, false positive 0.82%, granule skip 99.18%
```

每个元素仅消耗 `10 bit`（`1.25 B`）索引开销，取最优 `k=7` 个独立哈希函数，假阳性率即压低至 `0.82%`，意味着查询引擎在扫描对象存储或本地 NVMe 前，可直接凭块头位图跳过 `99.18%` 不包含目标 `trace_id` 的压缩数据块 [[14]](https://clickhouse.com/docs/concepts/features/performance/skip-indexes/skipping-indexes)。再叠加慢 Span 自带的精确起止时间窗（如收窄至 `±1 min` 分区裁剪），实际需解压扫描的数据块往往不超过 `2`～`3` 个，端到端查询延迟可以压到 `<50 ms` 这一量级（取决于分区裁剪、并发与存储介质）。

```sql
-- ClickHouse OTel 日志表：定长二进制/十六进制 TraceId + Bloom 跳块索引与毫秒级联查
CREATE TABLE otel_logs (
    Timestamp DateTime64(9) CODEC(Delta(8), ZSTD(1)),
    ServiceName LowCardinality(String),
    PodName LowCardinality(String),
    TraceId FixedString(32) CODEC(ZSTD(1)), -- 32 字符 hex（或 16 B 二进制 UUID）
    SpanId FixedString(16) CODEC(ZSTD(1)),
    SeverityText LowCardinality(String),
    Body String CODEC(ZSTD(3)),
    INDEX idx_trace_id TraceId TYPE bloom_filter(0.0082) GRANULARITY 1
) ENGINE = MergeTree
PARTITION BY toDate(Timestamp)
ORDER BY (ServiceName, Timestamp);

-- 从慢 Span (span_id='7f3a9d1204bc8810') 一跳精准拉取现场日志（分区裁剪 + 99.18% 跳块）
SELECT Timestamp, SeverityText, SpanId, Body
FROM otel_logs
WHERE ServiceName = 'checkout'
  AND Timestamp BETWEEN toDateTime64('2026-12-03 02:14:00', 9) AND toDateTime64('2026-12-03 02:15:00', 9)
  AND TraceId = '91e0c42a88134f09b71d5530a9c8e112'
ORDER BY Timestamp ASC;
```

---

## 第 4 章 · Span Profiles：将活跃 `span_id` 压入线程与内核槽位，切出单请求火焰图

线上最棘手的疑难杂症是 「黑盒长尾 Span」：瀑布图清晰显示 `OrderPricing` 子 Span 独占了 `800 ms`（从第 `100 ms` 到第 `900 ms`，父调用 `POST /checkout` 从 `50 ms` 到 `950 ms` 共 `900 ms`），但该 Span 下游没有任何慢 RPC/SQL 子调用，跳过去看日志也一行报错都没有。此时到底是大对象 JSON 序列化烧光了 CPU、互斥锁竞争阻塞了工作线程，还是触发了 Stop-The-World GC？

### 4.1 为什么全局火焰图看不见单笔慢请求：`0.11%` 信噪比稀释算术

常规持续剖析按 `99 Hz` 硬件 PMU 周期在全集群采样调用栈（栈回溯机制见 [OBS-14](./14-continuous-profiling-ebpf.md)）。先用 `tools/arith.py profile_cpu` 复算 `1,000` 核集群开启 `99 Hz` 采样（单次栈回溯 `1,800 ns`、压缩后每样本 `32 B`）的常态底噪：

```bash
python3 tools/arith.py profile_cpu 99 1000 1800 32
# 输出：CPU overhead 0.0178% (0.178 fleet cores), upload 3.168 MB/s
```

全集群 CPU 开销仅 `0.0178%`（折合 `0.178` 核、上传带宽 `3.168 MB/s`），完全可以 `7×24` 小时常驻。但问题出在查询聚合粒度：传统火焰图只能按 `{service.name, k8s.pod.name}` 在 `60 s` 窗口内混叠全进程样本。

算一笔信噪比：一个 `8` 核容器在 `60 s` 窗口内拥有的总核时为 $`8 \times 60,000\text{ ms} = \mathbf{480,000\text{ ms}}`$。假设某笔携带超大促销购物车数据的异常请求在 `OrderPricing` Span（`span_id=7f3a`）内发生了 `240 ms` 互斥锁等待（`100`～`340 ms`）、`520 ms` 反射式 JSON 序列化纯 CPU 消耗（`340`～`860 ms`）与 `40 ms` 下游套接字 `epoll` 等待（`860`～`900 ms`）。这 `520 ms` CPU 尖峰在全局 `60 s` 火焰图中的宽度占比仅为：

$$\text{Width}_{\text{global}} = \frac{520\text{ ms}}{480,000\text{ ms}} = \mathbf{0.108\% \approx 0.11\%}$$

在数千像素宽的画布上，`0.11%` 连 `1` 个像素都不到。而 Span Profiles（链路绑定剖析） 的核心突破，是在 Span 执行窗口内把 `{trace_id, span_id}` 实时贴到当前操作系统线程上。注意 Pyroscope 的集成默认只给进程内的本地根 Span 打标签，子 Span 运行期间的样本并入根 Span 的剖析；要单独切出 `OrderPricing` 这类子 Span，须在 Go / Java 集成里打开逐 Span 标记。如图 `fig-06` 所示，在 `[340 ms, 860 ms]` 的 `520 ms` On-CPU 区间内，`99 Hz` 采样器将稳定捕获 $`\lfloor 520 \times 0.099 \rfloor = \mathbf{51}`$ 次 PMU 栈样本，同时内核 `sched_switch` 追踪点精确记下 `[100 ms, 340 ms]` 的 `240 ms` 锁等待与 `[860 ms, 900 ms]` 的 `40 ms` 网络休眠 [[16]](https://github.com/open-telemetry/opentelemetry-ebpf-profiler) [[17]](https://grafana.com/docs/pyroscope/latest/configure-client/trace-span-profiles/)：

![Span Profiles 按活跃 span_id 切出 800 ms 慢调用专属火焰图](assets/15-exemplars-signal-correlation/fig-06.svg)

图 `fig-07` 直观对比了全进程 `60 s` 混叠火焰图（仅读内核 PID、`0 B` 线程扩展状态）与 Span Profiles 专属切片在排障精度与开销上的代差：

![Span 级剖析隔离单请求热点，避免低频长尾被全局均值淹没](assets/15-exemplars-signal-correlation/fig-07.svg)

### 4.2 零系统调用跨层传参：用户态 `24 B` TLS 槽位与内核 `BPF_MAP_TYPE_TASK_STORAGE`

既然 Span 切换每秒在单机发生数万次，若每次进入/退出 Span 都发起一次 `bpf()` 系统调用通知内核更新当前线程的 `span_id`，微秒级陷入税会立刻拖垮应用。OpenTelemetry eBPF Profiler 与 Pyroscope 分别在运行时与内核态采用了两套零系统调用（`<15 ns`/次）的共享内存协议 [[16]](https://github.com/open-telemetry/opentelemetry-ebpf-profiler) [[17]](https://grafana.com/docs/pyroscope/latest/configure-client/trace-span-profiles/)：

1. **进程内线程上下文记录（OTEP #4947 Thread Context）**：Span 切换时 SDK 只做普通内存写、不陷入内核：导出的 TLS 变量 `otel_thread_ctx_v1` 是一个 `8 B` 指针，指向当前线程的上下文记录，记录头依次是 `16 B` `trace_id` + `8 B`（`64 bit`）`span_id`（共 `24 B`）以及 `valid`、`trace-flags`、属性长度字段（头部合计 `28 B`），写完再置 `valid`[[16]](https://github.com/open-telemetry/opentelemetry-ebpf-profiler)；仅当 `99 Hz` PMU 中断触发时，eBPF 才调 `bpf_probe_read_user()` 把这 `24 B` 连同调用栈拷入 `RingBuf`。
2. **Go 协程标签继承（`runtime/pprof.Do`）**：Go `M:N` 调度下多协程复用内核线程 `M`，通过 `pprof.Do` 将标签挂在 `g.labels` 上随协程迁移自动漂移 [[17]](https://grafana.com/docs/pyroscope/latest/configure-client/trace-span-profiles/) [[19]](https://pkg.go.dev/runtime/pprof#Do)：

```go
// Go 服务接入 Span Profiles：将当前 64 bit span_id 绑定至 Goroutine pprof.Labels（每次调用都会分配标签上下文，开销在数十纳秒量级）
func TracedOrderPricing(ctx context.Context, cart *Cart) (*PriceResult, error) {
    ctx, span := tracer.Start(ctx, "OrderPricing")
    defer span.End()

    var res *PriceResult
    var err error
    spanID := span.SpanContext().SpanID().String()
    // 剖析器仅在 99 Hz 采样命中时读取 g.labels，捕获该 Span 专属的 51 个 CPU 栈样本
    pprof.Do(ctx, pprof.Labels("span_id", spanID), func(c context.Context) {
        res, err = computePromotionsAndSerializeJSON(c, cart)
    })
    return res, err
}
```

3. **纯内核 eBPF 关联（`BPF_MAP_TYPE_TASK_STORAGE`）**：对于由内核 `uprobe`/Tracepoint 直接驱动追踪的无侵入服务，Linux `5.11` 引入直接内嵌在内核 `struct task_struct` 指针上的 `BPF_MAP_TYPE_TASK_STORAGE`（最初只供 BPF LSM 程序使用），`5.13` 起 tracing 类程序才能使用 [[18]](https://github.com/torvalds/linux/commit/a10787e6d58c24b51e91c19c6d16c5da89fcaa4b)。相比按 `pid_tgid` 查全局哈希表，任务本地存储省去了哈希计算与锁争用，在 `sched_switch` Off-CPU 探针与 `perf_event` On-CPU 探针间以 $`O(1)`$ 指针解引用共享 `24 B` `{trace_id, span_id}` 槽位，干净利落地拼出图 `fig-06` 中 `240 ms` 锁等待 + `520 ms` CPU 序列化的完整切片。

---

## 第 5 章 · 统一资源语义约定与 Kubernetes 短命事件时间线对齐

当容器因配置卷挂载超时根本没启动，或者被宿主机 Linux 内核 OOM Killer 当场发 `SIGKILL` 击毙时，业务进程来不及吐出哪怕半条 Span 或一行应用日志。此时跨信号跳转完全仰仗底层资源实体坐标对齐与编排层控制面事件持久化。

### 5.1 消除标签方言断层：OpenTelemetry 资源语义约定（`v1.28`）与基数护栏

许多团队搭好跳转链接却总查出空集——指标叫 `pod="checkout-7d9f-xk2p"`，日志叫 `kubernetes.pod_name`，链路叫 `host.name`，剖析器只有 `64` 位 `container_id`。图 `fig-08` 给出依循 OpenTelemetry Semantic Conventions `v1.28` 强制对齐的五层标准键与基数护栏 [[20]](https://opentelemetry.io/docs/specs/semconv/resource/) [[21]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/k8sattributesprocessor)：

![统一 OTel 资源语义约定消除五类信号跨库联查的标签断层](assets/15-exemplars-signal-correlation/fig-08.svg)

落地表 `fig-08` 时严守「全量富化 + 分流裁剪」原则：在节点级 Collector 统一运行 `resourcedetection` 与 `k8sattributesprocessor`（凭源 Pod IP 从本机/API Server 缓存自动补齐 `service.name`、`k8s.pod.name`、`k8s.node.name`、`host.id` 与 `64` 位 `container.id`）[[21]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/k8sattributesprocessor)；随后在导出到 TSDB 前，仅允许 `service.name`（集群规模 `≤500`）、`k8s.pod.name`（滚动基数 `≤50,000`）与 `k8s.node.name`（节点规模 `≤5,000`）转入指标标签，而将高抖动的 `host.id` 与 `container.id` 严格留在日志、链路与剖析的 `Resource` 元数据字典内，防止滚动发版触发 TSDB 序列膨胀（见 [OBS-07](./07-cardinality-explosion.md)）。

### 5.2 【示意】填平 etcd 默认 `1 h`（`60 min`）事件驱逐盲区：单副本 `k8sobjectsreceiver` 工程

线上常见场景（时间点为示意）：凌晨 `03:10` 批处理 Pod 重启致对账延迟，`04:25`（隔 `75 min`）执行 `kubectl get events` 却返回 `No resources found`。根因在于 `kube-apiserver` 为护住 `etcd` 默认设 `--event-ttl=1h0m0s`（`1 h` / `60 min`）[[22]](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-apiserver/)，超时后 `OOMKilling`、`Evicted`、`FailedMount` 与 `BackOff` 事件均被清除（`OOMKilling` 由 node-problem-detector 按内核日志生成，挂在 Node 对象上；未部署它时，容器被 OOM 杀掉只体现为 Pod 状态里的 `OOMKilled`，kubelet 仅对系统级 OOM 发 `SystemOOM` 节点事件）。同时需避开 DaemonSet 洪泛陷阱：若在 `500` 节点集群把 `k8sobjectsreceiver` 放进节点 DaemonSet，全集群事件将被重复拉取放大 `500` 倍并耗尽 API Server 带宽。标准架构如图 `fig-09` 所示 [[23]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/receiver/k8sobjectsreceiver)：

![单副本 Watch 采集突破 etcd 1 h 驱逐并按实体对齐事件](assets/15-exemplars-signal-correlation/fig-09.svg)

对照图 `fig-09` 固化三项配置（事件落盘列式库保留 `30 d`）：

1. **Deployment 单副本 + `watch` 流订阅**：独立部署 `replicas: 1` 网关监听 `events.k8s.io/v1` 增量流并维护 `resourceVersion` 断点，禁用 DaemonSet 多副本订阅 [[23]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/receiver/k8sobjectsreceiver)。
2. **字段对齐 OTel 资源字典**：用 `transform` 将 `regarding.name`、`regarding.namespace` 与 `reportingInstance` 映射为顶层 `k8s.pod.name`、`k8s.namespace.name` 与 `k8s.node.name` [[20]](https://opentelemetry.io/docs/specs/semconv/resource/)。
3. **跨信号同屏标尺**：在 Grafana 开启 Annotations 叠加异常事件。容器以 `exitCode` `137` 重启紧贴 `OOMKilling` 标尺时，直切终止前 `15 s` 堆剖析切片揪出泄漏点；`0` 应用遥测但挂 `FailedMount` 标尺时，直接锁定 CSI 存储卷故障。

```yaml
# 集群单副本 Collector（Deployment replicas: 1）：Watch 模式持久化 K8s 事件突破 1 h TTL
receivers:
  k8sobjects:
    auth_type: serviceAccount
    objects:
      - name: events
        group: events.k8s.io
        mode: watch             # 增量流订阅，严禁放入节点 DaemonSet 以免触发 N 倍重复洪泛
        exclude_watch_type: [DELETED]

processors:
  transform/k8s_events:
    log_statements:
      - context: log
        statements:
          # 提取被作用 Pod 与节点标准 OTel 资源键，确保与指标/链路/剖析 100% 同名联查
          - set(resource.attributes["k8s.pod.name"], body["object"]["regarding"]["name"]) where body["object"]["regarding"]["kind"] == "Pod"
          - set(resource.attributes["k8s.namespace.name"], body["object"]["regarding"]["namespace"])
          - set(resource.attributes["k8s.node.name"], body["object"]["reportingInstance"])
          - set(attributes["k8s.event.reason"], body["object"]["reason"])

service:
  pipelines:
    logs/k8s_events:
      receivers: [k8sobjects]
      processors: [transform/k8s_events, batch]
      exporters: [otlp/columnar_30d] # 归档至 30 d 列式日志库，彻底跨越 etcd 60 min 失忆窗口
```

---

## 第 6 章 · Runbook：多维信号一跳闭环验收与断链排障清单

新服务上线或大促演练时，逐条核验以下 12 项量化清单，确保四维跳转 `≤ 45 s` 且断链率 `0%`：

- [ ] **1. 核验 OpenMetrics 协议协商**：执行 `curl -sH 'Accept: application/openmetrics-text; version=1.0.0' http://<pod>:9090/metrics | grep -F '# {' | head -n 5`。判据：高分桶行尾须带 `# {span_id=...,trace_id=...}`；为空则检查 `scrape_protocols` 是否排入 `PrometheusProto` 与 `OpenMetricsText1.0.0`。
- [ ] **2. 审计 Exemplar 字符长度红线**：Prometheus 对超长 Exemplar 只静默丢弃（debug 级日志），`prometheus_target_scrapes_exemplar_out_of_order_total` 只统计乱序被拒的 Exemplar，查不出越界，须直接在 `/metrics` 输出上数 `# {...}` 标签字符数。判据：乱序计数不持续增长，`{...}` 仅留 `trace_id` + `span_id`（`63` 字符），严禁越过 `128` 字符上限。
- [ ] **3. 核算环形缓冲留存窗口 `≥ 60 min`**：查 `time() - prometheus_tsdb_exemplar_last_exemplars_timestamp_seconds`（该指标记录环形缓冲中最老 Exemplar 的时间戳）。判据：高峰期 `≥ 3600`（`60 min`）；若跌破（如 `100,000` 条在 `200 条/s` 下仅撑 `8.33 min`），扩容 `max_exemplars` 至 `720,000`（约 `137.33 MiB`）。
- [ ] **4. 压测点击散点零 `404` 断链**：调 `/api/v1/query_exemplars` 抽 `50` 个 `trace_id` 查 Tempo `/api/traces/<id>`。判据：命中率 `100%`（`404` 为 `0%`）；失败则补齐尾采 `exemplar.sampled=true` 保底与 `≥250 ms` 慢规则。
- [ ] **5. 校验尾部采样哈希路由内存水位**：用 `python3 tools/arith.py tail_sample` 复核 `15 s` 窗口网关内存，查 `otelcol_processor_tail_sampling_sampling_trace_dropped_too_early`。判据：提前丢弃计数恒为 `0`。
- [ ] **6. 严防 `trace_id` 漏入时序或流标签**：查 Prometheus `/api/v1/status/tsdb` 标签基数表。判据：TSDB 与 Loki Stream Labels 中 `trace_id`、`span_id` 计数恒为 `0`。
- [ ] **7. 异常注入验证线程池 MDC 零串线**：预发接口抛异常后紧跟发无头探针，按故障 `trace_id` 查日志。判据：召回日志 `100%` 归属故障请求，无复用线程的后续健康日志混入。
- [ ] **8. 验证列式库 Bloom 跳块率与时延**：查 ClickHouse `system.query_log` 单 `TraceId` 检索跳块比（对照 `arith.py bloom_skip 10`）。判据：块跳过率 `≥ 98%`（理论 `99.18%`），P95 延迟 `< 50 ms`。
- [ ] **9. 验收慢 Span 专属火焰图与开销**：构造 `800 ms` 慢请求下钻剖析切片并核对 `arith.py profile_cpu`。判据：独立呈现该 `span_id` 栈样本与锁等待，宿主机剖析 CPU `< 0.5%`（`99 Hz` 内核基准 `0.0178%`）。
- [ ] **10. 对账五类信号 OTel 资源键一致性**：抽检同一 Pod 的指标、日志、Span、Profile 与 K8s 事件。判据：五处均含同名 `service.name`、`k8s.pod.name`、`k8s.node.name`，且 `host.id`、`container.id` 不入高频指标。
- [ ] **11. 核验 `k8sobjectsreceiver` 防重与跨 `1 h` 召回**：查 `24 h` 内同事件 `metadata.uid` 重复度并搜 `2 h` 前 `OOMKilling` 事件。判据：单事件重复率 `= 1.0`，超 etcd `1 h` TTL 的历史事件 `100%` 可查。
- [ ] **12. 演练 `45 s` 四跳排障闭环**：每季度注入锁竞争与 `exitCode 137` OOM 演练从告警散点到火焰图与 K8s 事件定界。判据：全程零手工抄时间窗，总耗时 `≤ 45 s`。

## 延伸阅读

- 📎 [OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](./01-telemetry-math-histograms.md)：直方图分桶边界与指数桶水塘如何决定 Exemplar 挂载精度。
- 📎 [OBS-02｜信号与采集｜OpenTelemetry 埋点与上下文传播：W3C TraceContext、异步跨线程断链、有界队列与零侵入自动注入](./02-otel-sdk-context.md)：跨线程上下文传播是日志 MDC 注入与 Span Profiles 标签继承的前提。
- 📎 [OBS-03｜信号与采集｜采集网关流水线与背压控制：OTel Collector 批处理、memory_limiter 防 OOM、本地磁盘队列与一致性路由](./03-collector-pipeline-backpressure.md)：按 `TraceID` 一致性哈希汇聚全量 Span 的网关路由拓扑。
- 📎 [OBS-07｜时序与高基数｜高基数内存爆炸与限流护栏：动态标签乘法放大、Series Churn 序列抖动、Relabel 拦截与多租户配额](./07-cardinality-explosion.md)：复算 `trace_id`、`container.id` 误入 TSDB 标签引发的 Head 内存爆炸。
- 📎 [OBS-10｜日志与链路｜高吞吐日志采集与结构化治理：容器 stdout 阻塞陷阱、文件轮转丢行、正则解析灾难与字段膨胀门禁](./10-log-collection-schema.md)：结构化日志直出与免正则改造工程（全书地图见 [目录](./README.md)）。

## 参考文献

[1] Richard Hartmann et al. OpenMetrics 1.0 Specification (CNCF, 2020) [https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md)

[2] Prometheus Authors. Prometheus Exemplar Storage (`--enable-feature=exemplar-storage`) (2024) [https://prometheus.io/docs/prometheus/latest/feature_flags/#exemplars-storage](https://prometheus.io/docs/prometheus/latest/feature_flags/#exemplars-storage)

[3] Prometheus Authors. Prometheus HTTP API — Querying Exemplars (2024) [https://prometheus.io/docs/prometheus/latest/querying/api/#querying-exemplars](https://prometheus.io/docs/prometheus/latest/querying/api/#querying-exemplars)

[4] OpenTelemetry Authors. OpenTelemetry Metrics Data Model — Exemplars (2024) [https://opentelemetry.io/docs/specs/otel/metrics/data-model/#exemplars](https://opentelemetry.io/docs/specs/otel/metrics/data-model/#exemplars)

[5] OpenTelemetry Authors. OpenTelemetry Metrics SDK — ExemplarFilter (2024) [https://opentelemetry.io/docs/specs/otel/metrics/sdk/#exemplar](https://opentelemetry.io/docs/specs/otel/metrics/sdk/#exemplar)

[6] Sergey Kanzhelev, Yuri Shkuro et al. W3C Trace Context Level 1 Recommendation (2021) [https://www.w3.org/TR/trace-context/](https://www.w3.org/TR/trace-context/)

[7] Benjamin H. Sigelman et al. Dapper, a Large-Scale Distributed Systems Tracing Infrastructure (2010) [https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/](https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/)

[8] Jonathan Mace, Ryan Roelke & Rodrigo Fonseca. Pivot Tracing: Dynamic Causal Monitoring. SOSP '15 (2015) [https://doi.org/10.1145/2815400.2815415](https://doi.org/10.1145/2815400.2815415)

[9] OpenTelemetry Collector Contrib. Tail Sampling Processor (`tailsamplingprocessor`) (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/tailsamplingprocessor](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/tailsamplingprocessor)

[10] OpenTelemetry Collector Contrib. Span Metrics Connector (`spanmetricsconnector`) (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/connector/spanmetricsconnector](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/connector/spanmetricsconnector)

[11] Grafana Labs. Grafana Exemplars — Linking Metrics to Traces (2024) [https://grafana.com/docs/grafana/latest/fundamentals/exemplars/](https://grafana.com/docs/grafana/latest/fundamentals/exemplars/)

[12] OpenTelemetry Authors. OpenTelemetry Logs Data Model — Trace Context Fields (2024) [https://opentelemetry.io/docs/specs/otel/logs/data-model/#trace-context-fields](https://opentelemetry.io/docs/specs/otel/logs/data-model/#trace-context-fields)

[13] OpenTelemetry Java Instrumentation Authors. Logger MDC auto-instrumentation [https://github.com/open-telemetry/opentelemetry-java-instrumentation/blob/main/docs/logger-mdc-instrumentation.md](https://github.com/open-telemetry/opentelemetry-java-instrumentation/blob/main/docs/logger-mdc-instrumentation.md)

[14] ClickHouse Authors. ClickHouse Data Skipping Indexes (`bloom_filter`) (2024) [https://clickhouse.com/docs/concepts/features/performance/skip-indexes/skipping-indexes](https://clickhouse.com/docs/concepts/features/performance/skip-indexes/skipping-indexes)

[15] Grafana Labs. Grafana Loki Structured Metadata Architecture (2024) [https://grafana.com/docs/loki/latest/get-started/labels/structured-metadata/](https://grafana.com/docs/loki/latest/get-started/labels/structured-metadata/)

[16] OpenTelemetry Profiling WG. OpenTelemetry eBPF Profiler & Thread-Local Labels (2024) [https://github.com/open-telemetry/opentelemetry-ebpf-profiler](https://github.com/open-telemetry/opentelemetry-ebpf-profiler)

[17] Grafana Labs. Grafana Pyroscope Span Profiles Documentation (2024) [https://grafana.com/docs/pyroscope/latest/configure-client/trace-span-profiles/](https://grafana.com/docs/pyroscope/latest/configure-client/trace-span-profiles/)

[18] Song Liu. bpf: Enable task local storage for tracing programs. Linux kernel commit a10787e6d58c (2021, merged in Linux 5.13) [https://github.com/torvalds/linux/commit/a10787e6d58c24b51e91c19c6d16c5da89fcaa4b](https://github.com/torvalds/linux/commit/a10787e6d58c24b51e91c19c6d16c5da89fcaa4b)

[19] Go Team. Go `runtime/pprof` — `pprof.Do` Profiler Labels (2024) [https://pkg.go.dev/runtime/pprof#Do](https://pkg.go.dev/runtime/pprof#Do)

[20] OpenTelemetry Authors. OpenTelemetry Resource Semantic Conventions (2024) [https://opentelemetry.io/docs/specs/semconv/resource/](https://opentelemetry.io/docs/specs/semconv/resource/)

[21] OpenTelemetry Collector Contrib. Kubernetes Attributes Processor (`k8sattributesprocessor`) (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/k8sattributesprocessor](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/k8sattributesprocessor)

[22] Kubernetes Authors. `kube-apiserver` Reference (`--event-ttl`) & Events v1 API (2024) [https://kubernetes.io/docs/reference/command-line-tools-reference/kube-apiserver/](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-apiserver/)

[23] OpenTelemetry Collector Contrib. Kubernetes Objects Receiver (`k8sobjectsreceiver`) (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/receiver/k8sobjectsreceiver](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/receiver/k8sobjectsreceiver)

---

上一篇：[OBS-14｜持续剖析与关联｜全集群持续性能剖析：PMU 硬件采样、Frame Pointer vs DWARF/ORC/eBPF 栈回溯、JIT 符号化与低开销证明](./14-continuous-profiling-ebpf.md) · [目录](./README.md) · 下一篇：[OBS-16｜持续剖析与关联｜变更感知与自动定界工程：发布/配置/开关事件接入、对照窗口统计检验与依赖拓扑上游根因收敛](./16-change-aware-triage.md)

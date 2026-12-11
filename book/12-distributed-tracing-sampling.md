# OBS-12｜日志与链路｜分布式链路追踪与尾部采样：Head vs Tail Sampling 架构、按 TraceID 哈希汇聚与慢错请求 100% 留存算术

> **一句话**：分布式链路追踪最棘手的失效，在于第 `1` 跳入口网关在 `t=0 ms` 对 `99%` 请求写下 `sampled=00` 丢弃令牌，等 `400 ms` 后第 `7` 跳叶子服务死锁抛出 `HTTP 500` 时整棵调用树已被提前丢弃；而切向尾部采样后，又易因「Tier-2 扩缩容重哈希切碎 `15 s` 在途链路」、「故障期 `5xx` 升至 `40%` 引发 `16.3` 倍写放大」及「把 `spanmetrics` 错置尾采之后导致面板错误率从真实 `1.50%` 虚高至 `60.4%`」丢失排障视角。
>
> 🎯 **这篇文档解决什么问题**：线上接口偶发 `p999` 尖刺与千分之一 `500` 报错，点开链路检索却全是 `12 ms` 的健康 `200 OK` 请求；或上线 OTel `tailsamplingprocessor` 后滚动发布期出现大量「有尾无头」孤儿 Span，甚至在数据库超时故障期因「错误 `100%` 留存」撑满网关内存触发 `137 OOMKill`。本篇从 Google Dapper `0.01%` 头部采样的因果悖论出发，拆解「Tier-1 无状态 `TraceID` 一致性哈希 + Tier-2 有状态等待池」双层架构，基于 `tools/arith.py tail_sample` 精算 `2.86 GiB` 状态池与 `107.35 GB/day` 落盘量，解决哈希环重排断链、`composite` 令牌桶封顶、`spanmetrics` 前置分流与 Tempo Parquet / ClickHouse 列式存储选型。
>
> 使用方式：第 1 章剖析 Dapper `0.01%` 与常规 `1%` 头部采样漏掉 `99%` 慢错的因果悖论；第 2 章搭建双层一致性哈希架构并复算 `15 s`–`30 s` 状态池内存；第 3 章解决 Tier-2 重哈希断链与 `40%` 错误风暴 `composite` 限速；第 4 章详解 `spanmetrics` 前置旁路生成 `100%` 精确 RED 指标；第 5 章对比 Tempo Parquet 块与 ClickHouse 链路表，并归纳采样架构演进与典型过载机制；线上排障直翻第 6 章 12 条量化 Runbook。公开数据核对于 2026 年 12 月。

## 导读 · 先给结论

- **头部采样（Head-Based Sampling）受困于「未跑先判」的因果悖论，难以捕获低频错误与 `p999` 毛刺**。Google Dapper 首个生产版本在入口统一按约 `1/1024` 头采，高流量服务常低至 `0.01%` [[1]](https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/)；即便现代微服务放宽到 `1%`（`1.0%`），根网关在 `t=0 ms` 写死 W3C `traceparent` 末尾 `sampled=00` 后，下游 `99%` 的偶发 `HTTP 500` 现场会在进程内被 `NonRecordingSpan` 静默丢弃 [[2]](https://www.w3.org/TR/trace-context/) [[3]](https://opentelemetry.io/docs/specs/otel/trace/sdk/#sampling)。
- **慢错全留需采用「Tier-1 按 `TraceID` 一致性哈希 + Tier-2 有状态 `tailsamplingprocessor`」双层架构**。Tier-1 经 Kubernetes Headless Service 发现全体 Tier-2 Pod，在每个后端默认 `200` 个虚拟节点（v0.157.0 之前为 `100`）的哈希环上将同一 `TraceID` 确定性路由至唯一实例 [[8]](https://opentelemetry.io/blog/2022/tail-sampling/) [[9]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/loadbalancingexporter/README.md)；Tier-2 驻留 `decision_wait = 15 s` 收齐调用树后对慢错 `100%` 放行、健康基线留 `1.0%` [[11]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md)。
- **尾采网关内存只取决于「全量吞吐 × 等待窗口 × 单 Span 堆体积」，与落盘留存率无关**。按 `tools/arith.py tail_sample`：`200,000 spans/s`、`15 s` 等待窗、内存态 `1024 B` 时，即便最终仅留 `2.48%`（`1.5%` 慢错 + `98.5%` 健康留 `1.0%`，压缩 `250 B` 日落盘 `107.35 GB/day`），状态池也常驻 `2.86 GiB` 净荷（叠 GC 与 `80%` `GOMEMLIMIT` 按 `2.5` 倍估约 `7.15 GiB`，本文示例取 `8 × 4 GiB` 容器）[[11]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md) [[13]](https://tip.golang.org/doc/gc-guide)。
- **无上限「错误 `100%` 留存」在大面积报错期会反噬存储底座，需用 `composite` 令牌桶封顶并锁稳哈希环**。当 `5xx` 从 `1.5%` 升至 `40.0%` 时，留存率跃至 `40.60%`，落盘上涨 `16.3` 倍至 `1753.92 GB/day`；生产应配 `composite` 限制全局导出速率（如封顶 `15,000 spans/s` 即 `324.0 GB/day`）[[11]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md) [[15]](https://docs.honeycomb.io/manage-data-volume/sample/honeycomb-refinery/configure)。
- **RED 指标需在尾采丢弃 `97.52%` 健康流量前由 `spanmetrics` 旁路生成**。若置尾采之后，健康分母被砍 `99%`，真实 `1.50%` 错误率会在面板畸变为 `60.4%` [[17]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/connector/spanmetricsconnector/README.md)。

本文贯通全书四维：信号保真与口径靠后置裁决消除头采漏检并用 `spanmetrics` 前置守住真实分母；采集背压与隔离借 `num_traces`、`GOMEMLIMIT` 与 `composite` 限速阻断错误风暴；高基数与存储引擎靠 `TraceID` 哈希收敛状态并用 Tempo `vParquet4` + Bloom 替代全文倒排；信噪比与单位成本砍掉 `97.52%` 健康噪音落盘。

![头部采样盲丢 99% 偶发故障，尾部采样实现慢错全留](assets/12-distributed-tracing-sampling/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制与关键参数 | 首选核查手段 |
|---|---|---|---|
| 第 1 章 · 头采因果悖论 | 配了 `1%` 采样为何偶发 `500` 一条查不到？ | Dapper `0.01%`、`sampled=00`、`NonRecordingSpan` | 查 SDK `ParentBased` |
| 第 2 章 · 双层哈希算术 | `200,000 spans/s` 跑 `15 s` 尾采吃多少内存？ | Headless DNS、`200` 虚节点环、`2.86 GiB` | `tail_sampling_*` 指标 |
| 第 3 章 · 重哈希与风暴 | 扩容为何断链？`40%` 报错怎防打爆存储？ | `20%` 环迁移、`preStop`、`composite` `15,000/s` | 孤儿率与导出队列水位 |
| 第 4 章 · 采样前生指标 | 上尾采后面板错误率为何升至 `60.4%`？ | `spanmetrics` / `servicegraph` 前置分流 | 查 `traces` 扇出拓扑 |
| 第 5–6 章 · 存储与清单 | Tempo 与 ClickHouse 怎么选？故障先查哪项？ | `vParquet4` + Bloom、`MergeTree`、12 项清单 | `:8888/metrics` 决策树 |

---

## 第 1 章 · 从 Dapper `0.01%` 到头部采样的结构性盲区：入口网关预知不了 `400 ms` 后的第 `7` 跳报错

全量落盘调用树在算术上不可行：`200,000 spans/s`（按单请求 `10` 个 Span 计约 `20,000 RPS`）即使压缩至 `250 B/span`，日增仍达 $`200{,}000 \times 86{,}400 \times 250 / 10^9 = 4{,}320.00\text{ GB/day}`$。采样不可或缺，但在生命周期哪一毫秒按下丢弃键决定了排障成败。

### 1.1 Google Dapper 的历史假设与微服务低频故障的矛盾

2010 年 Google Dapper 论文 [[1]](https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/) 确立了头部采样（Head-Based Sampling）：在第 `1` 跳根入口 `0 ms` 瞬间以固定低概率掷骰并沿 RPC 透传决策位。Dapper 首个生产版本对所有进程统一取 `1/1024`（约 `0.1%`），高流量服务的采样率常低至 `0.01%`；在 Web 搜索集群实验中，低于 `1/16` 的采样率对延迟与吞吐的影响已在实验误差内，收集守护进程 CPU 不超过单核 `0.3%` [[1]](https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/)。对照 `fig-01`（`200,000 spans/s`、真实慢错率 `1.5%`、落盘 `250 B`）：

- **① Dapper 极低头采（`0.01%`）**：状态内存 `0 GiB`，日落盘 `0.43 GB/day`。Dapper 论文的经验是高吞吐服务里值得关注的执行模式出现一次就会出现成千上万次，`0.01%` 足以支撑多数分析；但在单接口百级 RPS 的业务排障中，慢错召回仅 `0.01%`（漏 `99.99%`）——每天 `500` 次偶发死锁期望仅捕获 `0.05` 条，需盯盘 `20` 天才碰中 `1` 次。
- **② 常规 `1%` 头部采样（`1.0%`）**：日落盘涨至 `43.20 GB/day`，其中 `98.5%` 是健康 `200 OK` 噪音，而 `1.5%` 慢错请求召回率仍仅 `1.0%`（漏 `99%`） [[5]](https://dl.acm.org/doi/10.1145/2815400.2815415) [[6]](https://dl.acm.org/doi/10.1145/3357223.3362736)。
- **③ 双层哈希尾部采样（`15 s` 汇聚）**：以 Tier-2 `2.86 GiB` 状态池换后置裁决，慢错召回达 `100%`，综合留存 `2.48%`（日落盘 `107.35 GB/day`）[[8]](https://opentelemetry.io/blog/2022/tail-sampling/)。

### 1.2 【示意】W3C `sampled=00` 的因果锁死：为什么下游报错不能「临时反悔单报」？

能否让入口按 `1%` 头采，而让下游第 `7` 跳在抛 `HTTP 500` 时无视 `sampled=00` 单独补报？W3C 规定 `trace-flags` 只是调用方给出的建议、下游可以自行记录，但上游各跳已没有记录，补报出来的只能是孤儿节点 [[2]](https://www.w3.org/TR/trace-context/) [[3]](https://opentelemetry.io/docs/specs/otel/trace/sdk/#sampling)。回顾 [OBS-02](./02-otel-sdk-context.md) 的 W3C `traceparent` 报头（概率采样还可在 `tracestate` 写拒绝阈值 `ot=th:...` [[4]](https://opentelemetry.io/docs/specs/otel/trace/tracestate-probability-sampling/)）：

```text
traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-00  # 末尾 00 = sampled=0 丢弃
```

OTel SDK 规范的默认采样器是 `ParentBased(root=AlwaysOn)`，按 `1%` 头采需显式配置 `ParentBased(root=TraceIdRatioBased(0.01))` [[3]](https://opentelemetry.io/docs/specs/otel/trace/sdk/#sampling)。对照 `fig-02` 追踪一笔 `7` 跳超时请求：

![入口 0 ms 盲判丢弃，400 ms 后第 7 跳报错失明](assets/12-distributed-tracing-sampling/fig-02.svg)

1. **`t=0 ms` 入口锁死**：API 网关以 `99%` 概率未中 `1%` 头采，创建零开销 `NonRecordingSpan` 并在 `traceparent` 标 `00`（`sampled=00`）[[2]](https://www.w3.org/TR/trace-context/)。
2. **`t=5 ms`–`t=120 ms` 级联丢弃**：第 `2–6` 跳收到 `00-4bf9..` 后 `ParentBased` 直接判 `DROP`，前 `6` 跳属性与栈帧随局部 RPC 返回直接在各自宿主机销毁。
3. **`t=400 ms` 叶子漏采**：第 `7` 跳库存扣减锁等待超时抛 `HTTP 500`，`NonRecordingSpan` 静默丢弃现场；`t=405 ms` 错误回传，`t=412 ms` 网关指标记 `500`，但后端收到 `0 条 Span`。若强改第 `7` 跳单报，因前 `6` 跳早已回收，后端只能收到缺失入口参数与上游因果的孤儿节点 [[5]](https://dl.acm.org/doi/10.1145/2815400.2815415) [[7]](https://dl.acm.org/doi/10.1145/3132747.3132749)。

工程解法是：应用侧全开 `AlwaysOn`（`sampled=01`），将全量 Span 汇入中心网关内存等调用树跑完后再整树裁决 [[6]](https://dl.acm.org/doi/10.1145/3357223.3362736) [[8]](https://opentelemetry.io/blog/2022/tail-sampling/)。

---

## 第 2 章 · 双层一致性哈希尾部采样架构与内存状态池算术

同一 `TraceID` 的 Span 从全集群不同宿主机异步发出（`t=0 ms` 网关 Pod A 产 `Span #1`，`t=400 ms` 库存 Pod B 产 `#7 (500)`）。若网关轮询分发，含 `200 OK` 的前半段与含 `500` 的后半段会落入不同 Collector，再次切成残缺树 [[8]](https://opentelemetry.io/blog/2022/tail-sampling/)。

### 2.1 Tier-1 无状态哈希路由 + Tier-2 有状态采样池参考拓扑

可扩展尾采需执行按 `TraceID` 分区汇聚 [[8]](https://opentelemetry.io/blog/2022/tail-sampling/) [[9]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/loadbalancingexporter/README.md)。对照 `fig-03`，中心网关拆为正交两层（承接 [OBS-03](./03-collector-pipeline-backpressure.md) 节点代理）：

![双层网关按 TraceID 一致性哈希将同链 Span 聚齐单实例](assets/12-distributed-tracing-sampling/fig-03.svg)

- **Tier-1 无状态路由层（`Deployment`）**：运行 `loadbalancingexporter`（`routing_key: "traceID"`）[[9]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/loadbalancingexporter/README.md)，经 Headless Service（`clusterIP: None`） 发现全体 Tier-2 Pod IP，在一致性哈希环上（每个后端默认 `200` 个虚拟节点，v0.157.0 之前为 `100`）将同一 `TraceID` 确定性投向唯一实例（如 `Router #1` 与 `Router #2` 均把该链投给 `#0` 即 `Sampler-0`）[[10]](https://dl.acm.org/doi/10.1145/258533.258660)。切勿挂普通 `ClusterIP` VIP。
- **Tier-2 有状态采样池（`StatefulSet`）**：`Sampler-0` 运行 `tailsamplingprocessor` [[11]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md)，收齐 `#1..#7` 驻留 `15 s` 后见 `500` 整树放行；其余健康分片（如 `Sampler-1`）仅留 `1.0%`，全集群落盘 `107.35 GB/day`。

```yaml
# Tier-1: 无状态 TraceID 一致性哈希路由配置
receivers:
  otlp:
    protocols:
      grpc: { endpoint: 0.0.0.0:4317, max_recv_msg_size_mib: 16 }
processors:
  memory_limiter: { check_interval: 1s, limit_mib: 1536, spike_limit_mib: 384 }
exporters:
  loadbalancing/tier2:
    routing_key: "traceID"              # 128-bit TraceID 映射哈希环（每后端默认 200 虚拟节点）
    protocol:
      otlp: { tls: { insecure: true }, compression: zstd }
    resolver:
      dns: { hostname: otel-sampler-headless.obs.svc.cluster.local, port: "4317", interval: 5s }
service:
  pipelines:
    traces: { receivers: [otlp], processors: [memory_limiter], exporters: [loadbalancing/tier2] }
```

### 2.2 `tail_sample` 内存状态池与落盘体积精确算术

在 `decision_wait` 期间，Tier-2 必须将 `100%` 全量在途 Span（含最终丢弃的 `97.52%` 健康链） 驻留在堆内存 [[11]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md)。设全量吞吐 $`R`$（`spans/s`）、等待窗 $`W`$（秒）、内存态体积 $`B_{\text{mem}}`$（展开 Go `pdata` 结构典型 `1024 B`）、慢错占比 $`p_{\text{bad}}`$、健康抽样率 $`p_{\text{base}}`$、落盘压缩体积 $`B_{\text{disk}}`$，则状态池净荷 $`M_{\text{router}}`$、有效留存率 $`f_{\text{keep}}`$ 与日落盘量 $`V_{\text{day}}`$ 为（`tools/arith.py tail_sample`）：

$$
M_{\text{router}} = \frac{R \cdot W \cdot B_{\text{mem}}}{1024^3}\text{ (GiB)}, \quad
f_{\text{keep}} = p_{\text{bad}} + (1 - p_{\text{bad}}) p_{\text{base}}, \quad
V_{\text{day}} = \frac{R \cdot 86{,}400 \cdot f_{\text{keep}} \cdot B_{\text{disk}}}{10^9}\text{ (GB/day)}
$$

取 $`B_{\text{mem}} = 1024\text{ B}`$、$`B_{\text{disk}} = 250\text{ B}`$、$`p_{\text{bad}} = 1.5\%`$、$`p_{\text{base}} = 1.0\%`$，复算四档规模见 `fig-04`：

![尾部采样驻留内存随等待窗口线性增长，与落盘比例无关](assets/12-distributed-tracing-sampling/fig-04.svg)

1. **容量基准**：标准集群（`200,000 spans/s`，`15 s`）常驻 `300` 万条 Span，净荷 `2.86 GiB`，有效留存 `2.48%`（丢弃 `97.52%`），日落盘 `107.35 GB/day`；中小基线（`50,000`，`15 s`）与百万集群（`1,000,000`，`15 s`）分别为 `0.72 GiB` / `26.84 GB/day` 与 `14.31 GiB` / `536.76 GB/day`。
2. **窗口翻倍仅涨内存**：将等待窗从 `15 s` 拉至 `30 s`，落盘仍为 `107.35 GB/day`，但状态池翻倍至 `5.72 GiB`。同步 RPC 取 `10 s`–`15 s` 即可，长异步任务应用 Span Link 拆分子树（见 [OBS-02](./02-otel-sdk-context.md)）。
3. **GC 余量与 `num_traces` 硬顶**：叠加 `sync.Map` 桶开销、Go GC 倍率与容器 `80%` `GOMEMLIMIT` [[12]](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md) [[13]](https://tip.golang.org/doc/gc-guide)，物理总内存按 $`2.5 \times M_{\text{router}}`$ 估算约 `7.15 GiB`，本文示例取 `8 × 4 GiB` Pod 留足余量（`GOMEMLIMIT=3276MiB`、`limit_mib=3072`）。同时不宜保留默认 `num_traces: 50000`——`200,000 spans/s`（按每链 `10` Span 计 `20,000 traces/s`）在 `15 s` 内并发活跃 `300,000` 棵树，若只跑 `4` 副本（每 Pod `75,000` 棵）会按环形缓冲淘汰最早进入的链，未到 `decision_wait` 的慢链被提前丢弃。单实例须满足 $`\text{num\_traces}_{\text{pod}} \ge 1.5 \times R_{\text{traces}} W / N_{\text{pods}}`$（`8` 副本设 `60,000`）[[11]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md)。

---

## 第 3 章 · 尾部采样的两大线上陷阱：Tier-2 哈希环重平衡断链与 `40%` 错误风暴内存过载

双层尾采上线后，节点滚动发布与下游大面积报错会直接冲击有状态架构的两处薄弱点 [[8]](https://opentelemetry.io/blog/2022/tail-sampling/) [[15]](https://docs.honeycomb.io/manage-data-volume/sample/honeycomb-refinery/configure)。

### 3.1 【示意】Tier-2 扩缩容与重启重哈希：为什么会出现大量「有尾无头」残缺树？

若给 Tier-2 有状态池直接挂高频 CPU HPA，每次伸缩都会切碎在途链路 [[9]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/loadbalancingexporter/README.md)。由 Karger 一致性哈希定理 [[10]](https://dl.acm.org/doi/10.1145/258533.258660)，节点从 $`N_{\text{old}}`$ 扩至 $`N_{\text{new}}`$ 时迁移键空间比例为 $`p_{\text{move}} = (N_{\text{new}} - N_{\text{old}})/N_{\text{new}}`$。对照 `fig-05`（时间轴 `0`、`5`、`10`、`15`、`20`、`25 s`），当采样池在 `t=4 s` 从 `8` 副本扩至 `10` 副本时，瞬间迁移 `20%` 哈希环区间：

![Tier-2 扩容重哈希切碎在途链路，酿成有尾无头残缺树](assets/12-distributed-tracing-sampling/fig-05.svg)

1. **`1 s`–`16 s` 旧实例误丢前半段**：`t=1 s` 请求前半段 `#1..#3`（全为 `200 OK`）按 `8` 副本旧环落入 `Sampler-3`；`t=16 s` 满 `15 s` 等待窗时，`Sampler-3` 仅见健康切片，遂按 `99%` 概率误丢前半段。
2. **`5 s`–`20 s` 新实例导出缺根残树**：`t=4 s` DNS 刷新后，同一请求在 `t=5 s` 产出的 `#4..#7`（含 `500`）迁往新实例 `Sampler-9`；`t=20 s` 到期放行时，落盘的只剩 `parent_span_id` 悬空的缺根断链。缩容时若旧 Pod 收到 `SIGTERM` 立即退出，池内 `15 s` 在途树更会直接丢失。

四项加固措施相互配合：

- **固定冗余 `StatefulSet`**：按峰值 `1.5x` 固定 `8` 或 `12` 副本，HPA 缩容稳定窗锁定 `≥ 900 s`。
- **`resolver.k8s` 替代慢轮询**：在 Tier-1 启用 `EndpointSlice` Watch，拓扑变化比 DNS 轮询更快反映到环上（README 提示仍存在视图与真实拓扑不一致的窗口）[[9]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/loadbalancingexporter/README.md)。
- **`preStop` 优雅排空**：配置 `terminationGracePeriodSeconds: 45` 与 `preStop: ["sh", "-c", "sleep 25"]`（大于 `15 s` 等待窗 + `5 s` 摘流传播）[[14]](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/#pod-termination)，确保旧 Pod 摘流后排空存量树再退出。
- **对端重转发参考**：专用引擎 Honeycomb Refinery 借 Redis/静态对端发现与一致性路由在排水期将半成品树二次转发至归属节点，压低断链率 [[15]](https://docs.honeycomb.io/manage-data-volume/sample/honeycomb-refinery/configure)。

### 3.2 【示意】故障期 `40%` 错误风暴：`16.3` 倍写放大与 `composite` 令牌桶封顶

不设上限的「慢错 `100%` 留存」在大面积故障中会冲满后端队列 [[11]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md)。用 `tools/arith.py tail_sample` 复算 `200,000 spans/s`（`250 B/span`、基线 `1.0%`）下五档异常占比 $`p_{\text{bad}}`$ 的日落盘跳变（纵轴上限 `1900 GB/day` 见 `fig-06`）：

- `0.5%` 平峰：留存 `1.50%`，落盘 `64.58 GB/day`；
- `1.5%` 稳态：留存 `2.48%`，落盘 `107.35 GB/day`；
- `5.0%` 抖动：留存 `5.95%`，落盘 `257.04 GB/day`；
- `15.0%` 超时：留存 `15.85%`，落盘 `684.72 GB/day`；
- **`40.0%` 集中故障**：数据库中断致 `40%` 请求报 `5xx`，留存率升至 `40.60%`，落盘从 `107.35 GB/day` 上涨 `16.3` 倍至 `1753.92 GB/day`。同质化报错迅速塞满导出队列并反向触发整池 `137 OOMKill`。

![故障期 5xx 飙至 40%，无上限尾采引发 16.3 倍写放大](assets/12-distributed-tracing-sampling/fig-06.svg)

生产应外包 `composite` 复合限速策略（按每秒计数给各子策略分配份额） [[11]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md)，将集群总导出封顶在 `15,000 spans/s`（占入口 `7.5%`，即 `324.0 GB/day` / `324 GB/day`；`8` 副本单 Pod 配 `1875`）：当 $`p_{\text{bad}} \le 5.0\%`$ 且错误链、慢链各自不超出 `55%`（`8,250 spans/s`）与 `30%`（`4,500 spans/s`）份额时慢错仍 `100%` 全留（composite 按子策略分别计数，超出份额的链直接不采）；故障冲至 `40.0%` 时封顶在 `324.0 GB/day`，且为健康对照保留 `15%` 份额（供跨区差异定界，见 [OBS-16](./16-change-aware-triage.md)）：

```yaml
# Tier-2 单实例 (共 8 副本): 防雪崩 composite 速率分配配置
processors:
  memory_limiter: { check_interval: 1s, limit_mib: 3072, spike_limit_mib: 614 }
  tail_sampling:
    decision_wait: 15s
    num_traces: 60000
    expected_new_traces_per_sec: 2500
    policies:
      - name: composite-storm-breaker
        type: composite
        composite:
          max_total_spans_per_second: 1875   # 8 副本合计封顶 15,000 spans/s (324.0 GB/day)
          policy_order: [errors-5xx, slow-p99, healthy-baseline]
          composite_sub_policy:
            - { name: errors-5xx, type: status_code, status_code: { status_codes: [ERROR] } }
            - { name: slow-p99, type: latency, latency: { threshold_ms: 500 } }
            - { name: healthy-baseline, type: probabilistic, probabilistic: { sampling_percentage: 1.0 } }
          rate_allocation:
            - { policy: errors-5xx, percent: 55 }
            - { policy: slow-p99, percent: 30 }
            - { policy: healthy-baseline, percent: 15 }
```

---

## 第 4 章 · 采样前旁路生指标：用 `spanmetrics` 终结 `60.4%` 虚假错误率

若在 `tailsamplingprocessor` 之后才聚合 RED 指标 [[17]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/connector/spanmetricsconnector/README.md)，由于真实 `1.50%` 慢错被 `100%` 保留、而 `98.5%` 健康请求被砍剩 `1.0%`（综合留存 `2.48%`），分母坍缩会使面板表面错误率畸变为：

$$
\widehat{E}_{\text{post}} = \frac{p_{\text{bad}}}{f_{\text{keep}}} = \frac{1.50\%}{2.485\%} \approx \mathbf{60.4\%}
$$

同时低延迟桶被抽空导致 `p50`/`p95` 严重右偏失真（直方图数学见 [OBS-01](./01-telemetry-math-histograms.md)）。

### 4.1 OTel Connector 前置双支路扇出拓扑

正确做法是用 `spanmetrics` 与 `servicegraph` Connector [[17]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/connector/spanmetricsconnector/README.md) [[18]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/connector/servicegraphconnector/README.md) 在尾采丢弃 `97.52%` 健康链之前旁路分流（`fig-07`）：

![spanmetrics 必须在尾采前分流，保住 100% 精确 RED 指标](assets/12-distributed-tracing-sampling/fig-07.svg)

`traces/ingest` 接收 `200,000 spans/s` 全量流后同时扇出两路：指标支路基于 `100%` 样本精确输出 `1.50%` 真实错误率、调用边拓扑与慢错 `TraceID` Exemplar；链路支路驻留 `15 s` 砍掉 `97.52%` 噪音，仅落盘 `2.48%` 精炼树。因慢错树在未触发 `composite` 限速时 `100%` 留存，点击面板慢错 Exemplar 跳转 Tempo 基本都能命中；故障期超出限额被丢的错误链会跳空（见 [OBS-15](./15-exemplars-signal-correlation.md)，高基数门禁见 [OBS-07](./07-cardinality-explosion.md)）：

```yaml
connectors:
  forward/tail: {}
  spanmetrics:
    histogram: { exponential: { max_size: 160 } }
    dimensions: [{ name: http.request.method }, { name: http.response.status_code }]
    exemplars: { enabled: true, max_per_data_point: 5 }
    metrics_flush_interval: 15s
  servicegraph:
    latency_histogram_buckets: [5ms, 20ms, 100ms, 500ms, 2s, 10s]
    store: { ttl: 10s, max_items: 100000 }

service:
  pipelines:
    traces/ingest: { receivers: [otlp], processors: [memory_limiter], exporters: [spanmetrics, servicegraph, forward/tail] }
    metrics/red:   { receivers: [spanmetrics, servicegraph], processors: [memory_limiter, batch], exporters: [prometheusremotewrite/tsdb] }
    traces/tail:   { receivers: [forward/tail], processors: [memory_limiter, tail_sampling, batch], exporters: [otlp/tempo] }
```

---

## 第 5 章 · 链路存储引擎选型与架构演进复盘：Tempo 无索引对象块 vs ClickHouse 列式表

即使尾采压至 `107.35 GB/day`（百万吞吐达 `536.76 GB/day`），传统 Elasticsearch 全文倒排仍因段内存膨胀难以承接（见 [OBS-11](./11-columnar-log-engines.md)）。现代链路底座收敛为两条路线（`fig-08`）：

![Tempo 无索引对象块与 ClickHouse 列式表按查询模式分工](assets/12-distributed-tracing-sampling/fig-08.svg)

### 5.1 Grafana Tempo `vParquet4` 对象块 vs ClickHouse `MergeTree` 链路表

- **① Grafana Tempo** [[19]](https://grafana.com/docs/tempo/latest/introduction/architecture/) [[20]](https://parquet.apache.org/docs/file-format/)：聚焦 `TraceID` 点查与 Exemplar 下钻，免除全文倒排、直存 S3 / GCS。块内采用 Parquet 列编码（Tempo 2.6 起默认 `vParquet4`，3.1 起新块默认 `vParquet5`；单 Span `180–250 B` 为本文估算）并为每块构建 `TraceID` Bloom 过滤器，点查时毫秒级跳过 `99%` 无关对象块；TraceQL 靠 Parquet 页级统计下推过滤，但跨长窗口高维 `GROUP BY` 弱于专用分析列存。
- **② ClickHouse 链路表** [[21]](https://clickhouse.com/docs/guides/use-cases/observability/build-your-own/integrating-opentelemetry)：适合高频即席多维统计（单 Span `ZSTD` + `LowCardinality` 约 `220–300 B`）。因主键按 `(ServiceName, SpanName, Timestamp)` 排序，需建 `TraceId` `bloom_filter` 跳数索引（官方默认表用 `0.001`，本文 DDL 取 `0.01`）且点查附带时间窗，防止全分区扫描：

```sql
CREATE TABLE observability.otel_traces (
    Timestamp DateTime64(9) CODEC(Delta(8), ZSTD(1)), TraceId FixedString(32) CODEC(ZSTD(1)),
    SpanId FixedString(16) CODEC(ZSTD(1)), ParentSpanId FixedString(16) CODEC(ZSTD(1)),
    ServiceName LowCardinality(String), SpanName LowCardinality(String),
    Duration UInt64 CODEC(T64, ZSTD(1)), StatusCode LowCardinality(String),
    SpanAttributes Map(LowCardinality(String), String) CODEC(ZSTD(1)),
    INDEX idx_trace_id TraceId TYPE bloom_filter(0.01) GRANULARITY 1
) ENGINE = MergeTree PARTITION BY toDate(Timestamp)
ORDER BY (ServiceName, SpanName, toUnixTimestamp(Timestamp))
TTL toDateTime(Timestamp) + INTERVAL 3 DAY TO VOLUME 's3_cold', toDateTime(Timestamp) + INTERVAL 30 DAY DELETE;
```

### 5.2 【示意】两则链路采样演进与过载机制（按 Jaeger 与 Refinery 文档整理）

1. **Jaeger 端点自适应采样演进** [[16]](https://www.jaegertracing.io/docs/2.23/architecture/sampling/)：全局固定头采下，高 QPS 端点会占去绝大部分样本与存储（如 `90%` 量级，此比例为示意），低频端点却长期缺样本。Jaeger 的自适应采样在后端观察收到的 Span，按 service / endpoint 组合反复重算采样概率，使采集量贴近 `target_samples_per_second`，新端点先按 `initial_sampling_probability` 采样，算出的策略经远程采样下发给 SDK，与后置汇聚互补。
2. **Refinery 哈希重平衡与巨型树内存过载** [[15]](https://docs.honeycomb.io/manage-data-volume/sample/honeycomb-refinery/configure)：Refinery 文档说明，节点优雅退出时会停止接收新 Span、把在途链路转发给其余节点；Span 极多的批处理巨树（Mega-Trace，如 `100,000+` Span，此规模为示意）一次性涌入会让内存骤升甚至崩溃，`SpanLimit`（默认 `32000`）让 Span 数超限的链提前进入采样决策，而不是截断；过载时 Stress Relief 对新链只按 `TraceID` 做确定性采样、不再缓存整链。

---

## 第 6 章 · Runbook：分布式链路断链、慢错漏采与状态池 OOM 排障清单

遇到断链、慢错漏采或网关重启时，抓取 `:8888/metrics` [[22]](https://opentelemetry.io/docs/collector/internal-telemetry/) 按 `fig-09` 决策树定位并核查以下 12 项：

![线上链路断链、漏采与状态池爆内存四向排障决策树](assets/12-distributed-tracing-sampling/fig-09.svg)

- [ ] **1. 核查 SDK 是否误配低比率头采**：检查 `OTEL_TRACES_SAMPLER`。判据：对接尾采集群必须为 `parentbased_always_on`；禁配 `traceidratio=0.01` 提前抹除 `99%` 现场。
- [ ] **2. 校验 Tier-1 路由绕开 `ClusterIP`**：检查 `loadbalancingexporter` 目标 Service。判据：必配 `clusterIP: None` 与 `resolver.k8s`（或 `5 s` DNS），Tier-2 实例间吞吐偏斜比 `≤ 1.3`。
- [ ] **3. 压制扩缩容重哈希孤儿断链**：统计 `ParentSpanId` 悬空占比。判据：孤儿率 `< 0.5%`；Tier-2 用固定副本 `StatefulSet`（缩容稳定窗 `≥ 900 s`）并配 `preStop: sleep 25`（`> 15 s` 等待窗）。
- [ ] **4. 对齐状态池内存与 `80% GOMEMLIMIT`**：跑 `tools/arith.py tail_sample` 复算。判据：容器总内存 `≥ 2.5 × router_state_gib`（`2.86 GiB` 配 `8 × 4 GiB`），设 `80% GOMEMLIMIT`（`3276MiB`）且 `memory_limiter` 居首防 `137 OOMKill`。
- [ ] **5. 审计 `num_traces` 防未到期慢链被驱逐**：核对 `new_trace_id_received_total`。判据：单 Pod `num_traces ≥ 1.5 × 新建树/s × W / Pod 数`（`8` 副本设 `60,000`，禁留默认 `50,000` 跑少副本）。
- [ ] **6. 监控迟到 Span 校准 `decision_wait`**：查 `sampling_late_span_age`（决策后才到达的 Span）；`trace_dropped_too_early_total` 表示 `num_traces` 不够、链在决策前被挤出，归第 5 项处理。判据：迟到率 `< 0.1%`；同步链取 `15 s`–`30 s`，分钟级异步任务改用 Span Link 拆树。
- [ ] **7. 启用 `composite` 封顶防 `40%` 错误风暴**：审查 `tail_sampling.policies`。判据：避免裸跑无上限 `ERROR` 全留，用 `composite` 锁住总速率（如 `15,000 spans/s` / `324.0 GB/day`）并留 `15%` 健康基线。
- [ ] **8. 拦截巨型单 Trace（Mega-Trace）**：巡检单 `TraceId` 最大 Span 数。判据：在线链路 `< 2,000`；超 `50,000` 的批循环按迭代拆根 Context。
- [ ] **9. 校验 `spanmetrics` 位于尾采之前**：检查 `service.pipelines` 顺序。判据：`spanmetrics` 须接全量入口流；若面板报 `60.4%` 假高错误率（实际 `1.50%`），立即前置分流。
- [ ] **10. 锁死 `spanmetrics.dimensions` 白名单**：审查附加维度。判据：严控 `≤ 5` 个低基数枚举键，禁塞未归一化 `url.full` 或 `user_id`。
- [ ] **11. 抽检慢错 Exemplar 一跳命中率**：在 Grafana `p99` 图点击 `10` 个慢错点跳转 Tempo。判据：命中率 `100%`，且 `otelcol_exporter_send_failed_spans_total == 0`。
- [ ] **12. 核验 ClickHouse `TraceId` Bloom 索引与时间窗**：检查建表 DDL 与慢查询日志。判据：必含 `bloom_filter(0.01)` 索引且点查带 `Timestamp` 范围，单查扫描 `< 50 MiB`、P95 `< 500 ms`。

## 延伸阅读

- 📎 [OBS-02｜信号与采集｜OpenTelemetry 埋点与上下文传播：W3C TraceContext、异步跨线程断链、有界队列与零侵入自动注入](./02-otel-sdk-context.md)：W3C `traceparent` 跨线程与消息队列传播及 Span Link 异步拆树。
- 📎 [OBS-03｜信号与采集｜采集网关流水线与背压控制：OTel Collector 批处理、memory_limiter 防 OOM、本地磁盘队列与一致性路由](./03-collector-pipeline-backpressure.md)：网关四级内存水位、ZSTD 攒批与 `file_storage` 本地 WAL 算术。
- 📎 [OBS-11｜日志与链路｜从倒排索引到列式日志引擎：Elasticsearch 段内存膨胀、ClickHouse/Loki 稀疏索引、Bloom Filter 与冷热分层](./11-columnar-log-engines.md)：稀疏索引与 Bloom Filter 跳过 `99%` 无关数据块的底层复算。
- 📎 [OBS-13｜日志与链路｜黑盒拨测与真实用户体验（RUM）：服务端绿灯而用户白屏、全球探测多数派判据、DNS/TLS 分段计时与前端归因](./13-synthetic-rum-blackbox.md)：将链路起点前推至浏览器与移动端首屏，打通端到端 `TraceID`。
- 📎 [OBS-15｜持续剖析与关联｜多维信号一跳闭环：Exemplar 从分位数毛刺跳进慢 Trace、Span Profiles 绑定火焰图与 K8s 事件对齐](./15-exemplars-signal-correlation.md)：用 Exemplar 与 Span Profiles 将指标、尾采链路与火焰图一跳串起。
- 📎 [OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](./01-telemetry-math-histograms.md)：理解第 4 章 `spanmetrics` 为何必须启用指数直方图（Exponential Histogram）消除固定线性分桶插值误差。

## 参考文献

[1] Benjamin H. Sigelman, Luiz André Barroso, Mike Burrows, Pat Stephenson, Manoj Plakal, Donald Beaver, Saul Jaspan & Chandan Shanbhag. Dapper, a Large-Scale Distributed Systems Tracing Infrastructure. Google Technical Report dapper-2010-1 (2010) [https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/](https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/)

[2] W3C Distributed Tracing Working Group. Trace Context Level 1 Recommendation (`traceparent`, `tracestate` & `sampled` Flag `00`/`01`) (2021) [https://www.w3.org/TR/trace-context/](https://www.w3.org/TR/trace-context/)

[3] OpenTelemetry Authors. OpenTelemetry Specification: Tracing SDK — Samplers (`AlwaysOn`, `TraceIdRatioBased`, `ParentBased` & `NonRecordingSpan`) (2024) [https://opentelemetry.io/docs/specs/otel/trace/sdk/#sampling](https://opentelemetry.io/docs/specs/otel/trace/sdk/#sampling)

[4] OpenTelemetry Authors. TraceState Probability Sampling Specification (`th` Rejection Threshold & Consistent Probability Sampling) (2024) [https://opentelemetry.io/docs/specs/otel/trace/tracestate-probability-sampling/](https://opentelemetry.io/docs/specs/otel/trace/tracestate-probability-sampling/)

[5] Jonathan Mace, Ryan Roelke & Rodrigo Fonseca. Pivot Tracing: Dynamic Causal Monitoring for Distributed Systems. Proceedings of the 25th Symposium on Operating Systems Principles (SOSP '15) (2015) [https://dl.acm.org/doi/10.1145/2815400.2815415](https://dl.acm.org/doi/10.1145/2815400.2815415)

[6] Pedro Las-Casas, Giorgi Papakerashvili, Vaastav Anand & Jonathan Mace. Sifter: Scalable Sampling for Distributed Traces, without Feature Engineering. Proceedings of the ACM Symposium on Cloud Computing (SoCC '19) (2019) [https://dl.acm.org/doi/10.1145/3357223.3362736](https://dl.acm.org/doi/10.1145/3357223.3362736)

[7] Jonathan Kaldor, Jonathan Mace, Michał Bejda, Edison Gao, Wiktor Kuropatwa, Joe O'Neill, Kian Win Ong, Bill Schaller, Pingjia Shan, Brendan Viscomi, Vinod Venkataraman, Kaushik Veeraraghavan & Yee Jiun Song. Canopy: An End-to-End Performance Tracing and Analysis System. Proceedings of the 26th Symposium on Operating Systems Principles (SOSP '17) (2017) [https://dl.acm.org/doi/10.1145/3132747.3132749](https://dl.acm.org/doi/10.1145/3132747.3132749)

[8] Reese Lee. Tail Sampling with OpenTelemetry: Why It's Useful, How to Do It, and What to Consider. OpenTelemetry Blog (2022-09-26) [https://opentelemetry.io/blog/2022/tail-sampling/](https://opentelemetry.io/blog/2022/tail-sampling/)

[9] OpenTelemetry Collector Contrib Authors. Load Balancing Exporter (`loadbalancingexporter`) — `traceID` Consistent Hashing Ring & Headless `dns`/`k8s` Resolver (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/loadbalancingexporter/README.md](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/loadbalancingexporter/README.md)

[10] David Karger, Eric Lehman, Tom Leighton, Rina Panigrahy, Matthew Levine & Daniel Lewin. Consistent Hashing and Random Trees: Distributed Caching Protocols for Relieving Hot Spots on the World Wide Web. Proceedings of the 29th Annual ACM Symposium on Theory of Computing (STOC '97) (1997) [https://dl.acm.org/doi/10.1145/258533.258660](https://dl.acm.org/doi/10.1145/258533.258660)

[11] OpenTelemetry Collector Contrib Authors. Tail Sampling Processor (`tailsamplingprocessor`) — `decision_wait`, `num_traces` & `composite` Rate Allocation Policies (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md)

[12] OpenTelemetry Collector Authors. Memory Limiter Processor (`memorylimiterprocessor`) Design & Pipeline Ordering Requirements (2024) [https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md)

[13] Michael Knyszek & Go Team. A Guide to the Go Garbage Collector (`GOGC` and `GOMEMLIMIT` Soft Memory Limit) (2022) [https://tip.golang.org/doc/gc-guide](https://tip.golang.org/doc/gc-guide)

[14] Kubernetes Authors. Pod Lifecycle, Termination Grace Period & Container `preStop` Hooks (2024) [https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/#pod-termination](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/#pod-termination)

[15] Honeycomb. Refinery Configuration — Peer Management, ShutdownDelay, SpanLimit & Stress Relief (Refinery 3.0) [https://docs.honeycomb.io/manage-data-volume/sample/honeycomb-refinery/configure](https://docs.honeycomb.io/manage-data-volume/sample/honeycomb-refinery/configure)

[16] Yuri Shkuro & Jaeger Authors. Jaeger Architecture — Adaptive Per-Endpoint Sampling & Remote Sampling Configuration (2024) [https://www.jaegertracing.io/docs/2.23/architecture/sampling/](https://www.jaegertracing.io/docs/2.23/architecture/sampling/)

[17] OpenTelemetry Collector Contrib Authors. Span Metrics Connector (`spanmetricsconnector`) — Pre-Sampling RED Histograms & Exemplars (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/connector/spanmetricsconnector/README.md](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/connector/spanmetricsconnector/README.md)

[18] OpenTelemetry Collector Contrib Authors. Service Graph Connector (`servicegraphconnector`) — Client/Server Span Pairing & Topology Metrics (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/connector/servicegraphconnector/README.md](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/connector/servicegraphconnector/README.md)

[19] Grafana Labs. Grafana Tempo Architecture: Object-Storage Blocks, `vParquet4` Encoding, Bloom Filters & TraceQL (2024) [https://grafana.com/docs/tempo/latest/introduction/architecture/](https://grafana.com/docs/tempo/latest/introduction/architecture/)

[20] Apache Parquet Authors. Apache Parquet Columnar Format Specification — Dictionary, Run-Length & Page Index Encoding (2024) [https://parquet.apache.org/docs/file-format/](https://parquet.apache.org/docs/file-format/)

[21] ClickHouse Authors. Integrating OpenTelemetry with ClickHouse — `MergeTree` Ordering Key, `ZSTD` & `bloom_filter` Skipping Indexes (2024) [https://clickhouse.com/docs/guides/use-cases/observability/build-your-own/integrating-opentelemetry](https://clickhouse.com/docs/guides/use-cases/observability/build-your-own/integrating-opentelemetry)

[22] OpenTelemetry Authors. OpenTelemetry Collector Internal Telemetry & Troubleshooting (`:8888/metrics` Health Signals) (2024) [https://opentelemetry.io/docs/collector/internal-telemetry/](https://opentelemetry.io/docs/collector/internal-telemetry/)

---

上一篇：[OBS-11｜日志与链路｜从倒排索引到列式日志引擎：Elasticsearch 段内存膨胀、ClickHouse/Loki 稀疏索引、Bloom Filter 与冷热分层](./11-columnar-log-engines.md) · [目录](./README.md) · 下一篇：[OBS-13｜日志与链路｜黑盒拨测与真实用户体验（RUM）：服务端绿灯而用户白屏、全球探测多数派判据、DNS/TLS 分段计时与前端归因](./13-synthetic-rum-blackbox.md)

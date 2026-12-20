# OBS-00｜索引｜SRE-Observability：地图、篇目与阅读路径

> 🎯 **这本书解决什么问题**：SRE 在生产上踩到的监控与排障深坑横跨五个世代——单机计数器重置外推失真、经典线性直方图跨宽桶插值把真实 P99 扭曲一倍、OpenTelemetry 异步线程池断链与采集器背压反噬业务；Prometheus/分布式 TSDB 因动态标签与容器滚动抖动（Series Churn）爆掉 Head 内存、扇出慢查询拖垮网关；容器 `stdout` 阻塞拖慢主线程、倒排索引日志段膨胀与跨可用区流量账单失控、头部采样漏掉最关键的慢错请求；缺乏持续剖析与 Exemplar 关联导致从告警到火焰图要翻五套孤岛系统；直到万卡 GPU/RDMA 集群里毫秒级功率/PFC 微突发漏采、流式大模型 TTFT/TPOT 口径混乱以及零查询僵尸指标吞掉 15% 基础设施预算。单看工具眼花缭乱，剥到底层始终在解同样的四个工程问题。本书把从信号数学到 AI 遥测与 FinOps 的可观测知识串成一套完整工程体系，每篇配齐引擎机制、定量算例、监控故障复盘和一份可直接执行的排障清单。
>
> 使用方式：想系统打通可观测基础设施原理，从 OBS-01 按顺序读；带着线上假绿灯、采集 OOM、高基数爆内存或账单治理问题来的，直接按下面的症状路径跳读，或先翻 OBS-21（排障清单与监控失明案例总表）和 OBS-22（七组可观测算术公式与复算脚本）。文中公开数据核对于 2026 年 12 月。

## 一句话主张

从单机指标直方图与 OpenTelemetry 采集器，到亿级时间线分布式 TSDB、PB 级列式日志与尾部采样链路、全集群 eBPF 持续剖析，再到万卡 GPU/RDMA 毫秒遥测与 FinOps 治理，可观测基础设施换了五轮，SRE 始终死守四个工程维度：校信号保真与口径（采样间隔、分桶插值、时钟偏斜与头部丢弃怎样扭曲真实分位数）、控采集背压与隔离（Agent 与内核探针怎样锁死 CPU/内存上限且故障风暴时不与业务争抢带宽或共享死点）、压高基数与存储引擎（动态标签乘法爆炸、倒排索引与列式压缩怎样守住内存与查询扇出）、算信噪比与单位成本（每一块钱遥测投入换回多少 MTTD/MTTR 缩短，怎样清退零查询僵尸数据）。

![可观测基础设施换了五轮，SRE 始终死守四个工程维度](assets/00-overview/fig-01.svg)

| 维度 | 回答的核心问题 | 典型指标与工具 | 首次重点展开 |
|---|---|---|---|
| 信号保真与口径 | 计数器外推、分桶插值、采样周期、跨线程断链与语义漂移怎样掩盖真实长尾或制造假绿灯 | Counter Reset、Native Histogram、DDSketch、W3C TraceContext、Burn Rate、SemConv / Weaver | OBS-01、OBS-02、OBS-09、OBS-13、OBS-19、OBS-23 |
| 采集背压与隔离 | 故障风暴下采集器、内核探针与告警平面怎样锁死资源水线，且不与业务共享命运 | `memory_limiter`、`GOMEMLIMIT`、本地 WAL 队列、eBPF RingBuf、Dead Man's Switch、网关死信隔离 | OBS-03、OBS-04、OBS-05、OBS-10、OBS-14、OBS-23 |
| 高基数与存储引擎 | 亿级时间线、PB 级日志与高吞吐 Span 怎样靠压缩编码、稀疏索引与一致性路由压住内存与查询扇出 | Gorilla XOR、Postings 倒排、Series Churn、ClickHouse/Loki 稀疏索引与 Bloom Filter、尾部采样 | OBS-06、OBS-07、OBS-08、OBS-11、OBS-12 |
| 信噪比与单位成本 | 怎样让分位数毛刺一跳直达慢 Trace、火焰图与变更事件，同时治理僵尸指标、上下文信噪比与告警评测 | Exemplar、Span Profiles、Welch $`t`$ 与 Cohen's $`d`$、DCGM 遥测、零查询清退率、Wilson 置信下界 | OBS-15、OBS-16、OBS-17、OBS-18、OBS-20、OBS-23 |

## 篇目

全书共 23 篇（21 篇正文 OBS-01～OBS-20、OBS-23 分信号与采集、时序与高基数、日志与链路、持续剖析与关联、AI 遥测与成本五层，外加 OBS-21、OBS-22 两篇索引卷），合计约 76 万字符、208 张配图（含总览 2 张、前 22 篇各 9 张与 OBS-23 的 8 张）。每篇末尾附一份可检验的 Runbook 清单，23 篇共 276 项检查（其中正文 21 篇为 252 项），OBS-21 按值班定界顺序重排并汇总了 18 起监控失明与观测雪崩案例；OBS-22 收录七组核心可观测性工程公式，配套标准库脚本 `tools/arith.py`（24 个子命令）与 21 份 `calc/NN.py` 可逐条复算。

| # | 层 | 篇目 | 图 | 字符 |
|---|---|---|---|---|
| 01 | 信号与采集 | [遥测数学基础设施：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](./01-telemetry-math-histograms.md) | 9 | 3.3 万 |
| 02 | 信号与采集 | [OpenTelemetry 埋点与上下文传播：W3C TraceContext、异步跨线程断链、有界队列与零侵入自动注入](./02-otel-sdk-context.md) | 9 | 3.1 万 |
| 03 | 信号与采集 | [采集网关流水线与背压控制：OTel Collector 批处理、memory_limiter 防 OOM、本地磁盘队列与一致性路由](./03-collector-pipeline-backpressure.md) | 9 | 3.4 万 |
| 04 | 信号与采集 | [eBPF 零侵入遥测工程：Socket/uprobe 协议解析、RingBuf 吞吐边界、TLS 明文捕获与探针开销校验机制](./04-ebpf-zero-code-telemetry.md) | 9 | 3.4 万 |
| 05 | 信号与采集 | [观测系统自身的独立故障域：Dead Man's Switch 心跳、带外控制面解耦、断网逃生通道与公开监控失明复盘](./05-meta-monitoring-plane.md) | 9 | 3.4 万 |
| 06 | 时序与高基数 | [时序引擎内部解剖：Gorilla 双重增量与 XOR 压缩、倒排索引（Postings）、WAL 回放内存峰值与块合并](./06-tsdb-gorilla-internals.md) | 9 | 3.2 万 |
| 07 | 时序与高基数 | [高基数内存爆炸与限流保护机制：动态标签乘法放大、Series Churn 序列抖动、Relabel 拦截与多租户配额](./07-cardinality-explosion.md) | 9 | 3.4 万 |
| 08 | 时序与高基数 | [分布式时序基础设施架构：Thanos/Mimir/VictoriaMetrics 读写分片、对象存储块去重、查询扇出保护与预聚合](./08-distributed-tsdb-ha.md) | 9 | 3.4 万 |
| 09 | 时序与高基数 | [时序查询算术与慢查询治理：rate/increase 窗口盲区、子查询扫描放大、Recording Rule 分层与规则评估延迟](./09-promql-recording-burnrate.md) | 9 | 3.3 万 |
| 10 | 日志与链路 | [高吞吐日志采集与结构化治理：容器 stdout 阻塞陷阱、文件轮转丢行、正则解析灾难与字段膨胀校验机制](./10-log-collection-schema.md) | 9 | 3.4 万 |
| 11 | 日志与链路 | [从倒排索引到列式日志引擎：Elasticsearch 段内存膨胀、ClickHouse/Loki 稀疏索引、Bloom Filter 与冷热分层](./11-columnar-log-engines.md) | 9 | 3.4 万 |
| 12 | 日志与链路 | [分布式链路追踪与尾部采样：Head vs Tail Sampling 架构、按 TraceID 哈希汇聚与慢错请求 100% 留存算术](./12-distributed-tracing-sampling.md) | 9 | 3.0 万 |
| 13 | 日志与链路 | [黑盒拨测与真实用户体验（RUM）：服务端绿灯而用户白屏、全球探测多数派判据、DNS/TLS 分段计时与前端归因](./13-synthetic-rum-blackbox.md) | 9 | 3.4 万 |
| 14 | 持续剖析与关联 | [全集群持续性能剖析：PMU 硬件采样、Frame Pointer vs DWARF/ORC/eBPF 栈回溯、JIT 符号化与低开销证明](./14-continuous-profiling-ebpf.md) | 9 | 3.3 万 |
| 15 | 持续剖析与关联 | [多维信号一跳完整链路：Exemplar 从分位数毛刺跳进慢 Trace、Span Profiles 绑定火焰图与 K8s 事件对齐](./15-exemplars-signal-correlation.md) | 9 | 3.3 万 |
| 16 | 持续剖析与关联 | [变更感知与自动定界工程：发布/配置/开关事件接入、对照窗口统计检验与依赖拓扑上游根因收敛](./16-change-aware-triage.md) | 9 | 3.3 万 |
| 17 | 持续剖析与关联 | [战情看板设计与认知负荷控制：L0–L2 分层下钻、坐标轴失真与平滑假象、色盲安全编码与指挥视图](./17-dashboard-cognitive-load.md) | 9 | 3.3 万 |
| 18 | AI 遥测与成本 | [万卡硬件与通信遥测：DCGM SM 有效利用率、毫秒级功率/PFC 微突发高频采样与训练慢节点（Straggler）定位](./18-gpu-rdma-hardware-telemetry.md) | 9 | 3.4 万 |
| 19 | AI 遥测与成本 | [大模型推理与 Agent 链路可观测：流式 TTFT/TPOT 口径、KV Cache 命中遥测、GenAI 语义约定与长链路成本归因](./19-llm-inference-agent-tracing.md) | 9 | 3.0 万 |
| 20 | AI 遥测与成本 | [可观测性 FinOps 与价值治理：采集/跨区流量/存储全链路单价、零查询僵尸指标清退、动态降采样与 ROI 核算](./20-observability-finops.md) | 9 | 3.3 万 |
| 23 | AI 遥测与成本 | [面向 AI 与 Agent 消费的观测语义契约、Schema 漂移与告警信噪比评测](./23-agent-telemetry-schema-alert-eval.md) | 8 | 3.6 万 |
| 21 | 索引 | [可观测性排障 Runbook 总表与监控故障案例库](./21-observability-runbook-index.md) | 9 | 3.6 万 |
| 22 | 索引 | [可观测性算术速查：七组公式、适用条件与复算脚本](./22-observability-arithmetic.md) | 9 | 3.6 万 |

## 阅读路径

![按可观测症状五分钟定位到对应篇目与排障清单](assets/00-overview/fig-02.svg)

| 你手上的问题 | 先读 | 再读 |
|---|---|---|
| 看板报出的 P99 与真实用户耗时差一倍，或短生命周期任务/微突发总被 15 秒抓取漏掉 | OBS-01、OBS-09 | OBS-22 第 1、4 章 |
| 接入 OpenTelemetry 后出现大量单 Span 孤儿链路，异步线程池或消息队列上下文丢失 | OBS-02 | OBS-12、OBS-15 |
| 流量洪峰或后端抖动时 OTel Collector 频繁 OOM 重启，或想算清本地 WAL 磁盘缓冲时长 | OBS-03 | OBS-10、OBS-22 第 2 章 |
| 不敢改老服务代码，想用 eBPF 抓 HTTP/gRPC/TLS 黄金指标又怕拖慢内核或丢事件 | OBS-04 | OBS-14 |
| 机房核心网络或云基础设施故障时告警静默、看板打不开，监控与生产掉进同一个死点 | OBS-05、OBS-13 | OBS-21 |
| Prometheus / Mimir 内存随发版上涨，报 `too many samples` 或块合并把节点打挂 | OBS-06、OBS-07 | OBS-08、OBS-09 |
| 容器写日志偶发卡顿业务线程，或 Elasticsearch 日志集群段内存与跨可用区账单失控 | OBS-10、OBS-11 | OBS-20、OBS-22 第 5 章 |
| 1% 头部采样把偶发慢错请求全丢了，想上尾部采样又怕路由器状态内存撑爆 | OBS-12 | OBS-03、OBS-15 |
| 服务端 200 OK 全绿但用户投诉白屏/卡死，需要设计全球多 POP 黑盒拨测与前端 RUM | OBS-13 | OBS-05、OBS-22 第 6 章 |
| 想在全集群常驻开启持续性能剖析，并从 P99 毛刺一跳钻进慢 Trace 与对应火焰图 | OBS-14、OBS-15 | OBS-16、OBS-17 |
| 灰度发布样本量一大 `t` 检验天天误报，或战情室看板信息过载导致误判 | OBS-16、OBS-17 | OBS-22 第 6 章 |
| 接手万卡训练与大模型/Agent 推理集群，要抓毫秒级慢卡、PFC 风暴、TTFT 毛刺与 Token 归因 | OBS-18、OBS-19 | OBS-20、OBS-22 第 7 章 |
| 可观测平台账单涨到基础设施总成本的 15% 以上，要清退零查询僵尸指标并核算 ROI | OBS-20 | OBS-07、OBS-11 |
| 排障 Agent 因标签改名/单位漂移静默查出零故障、原始日志塞爆上下文窗，或想给自动修复定精确率与离线评测红线 | OBS-23 | OBS-19、OBS-09、OBS-15 |

## 与我其他系列的分工

本书是十二卷 SRE 工程书系中的可观测性卷（`SRE-Observability`），与其他十一卷及大模型/GPU 系列严格错位、互为外链：

| 主题 | 在这里（`SRE-Observability`） | 在别处 |
|---|---|---|
| SLO 错误预算制度、On-call 轮值、事故指挥、变更校验与混沌演练方法论 | 深挖底层分位数误差、多窗口燃烧率算术、元监控独立故障域与自动变更定界实现 | [SRE-RunBook](https://zyaochen.github.io/sre-runbook/) |
| 网卡收发包协议栈、Clos/eBGP、跨洋骨干、CNI/Service Mesh 与 RoCEv2 无损网络 | 聚焦 Socket/TLS eBPF 零侵入遥测、全球拨测分段计时与毫秒级 PFC/RDMA 采集流水线 | [SRE-Network](https://zyaochen.github.io/sre-network/) |
| 单机 Linux 调度/虚拟内存/块存储、KVM 虚拟化、容器运行时、K8s 混部与异构节点 | 聚焦 PMU 硬件采样、Frame Pointer/eBPF 栈回溯、容器日志反压与探针 CPU/内存硬性保护 | [SRE-System](https://zyaochen.github.io/sre-system/) |
| Raft/Paxos 共识、事务隔离、LSM/B-Tree 数据库、分布式缓存、消息流与向量湖仓 | 专讲面向追加写（Append-only）的 Gorilla 时序引擎、倒排 Postings 与列式日志存储内核 | [SRE-Data](https://zyaochen.github.io/sre-data/) |
| 零信任 mTLS/PKI、KMS 密钥体系、Linux/K8s 运行时防线、供应链 SLSA 与机密计算 | 只覆盖遥测敏感字段脱敏、TLS 明文 uprobe 采集边界与带外元监控最小权限通道 | [SRE-Security](https://zyaochen.github.io/sre-security/) |
| 限流、弃载、重试、熔断、自动扩缩、配置推送、渐进发布、功率封顶与全局切流的运行时控制 | OBS-07、OBS-16 只讲采集侧限流保护机制与变更感知定界，弃载、金丝雀判定与自动回滚控制器外链 | [SRE-Control](https://zyaochen.github.io/sre-control/) |
| 供电链、UPS 与柴发、制冷与热余量、物理故障域、硬件故障率与维修完整链路 | OBS-05、OBS-18 只讲监控自身的独立故障域与硬件遥测采集，机房供电、制冷与硬件故障率外链 | [SRE-Facility](https://zyaochen.github.io/sre-facility/) |
| GPU 算力池化、万卡训练容错、在线推理显存与 PD 分离、模型网关与 Agent 防失控 | OBS-18、OBS-19 聚焦 DCGM 与 GenAI 遥测采集规范，训练调度、推理引擎运维与 FinOps 决策外链 | [SRE-AI Infra](https://zyaochen.github.io/sre-ai-infra/) |
| JVM/Go/Python/Node.js 内存与 GC、进程内并发、客户端 SDK 与单进程在线真实取证 | OBS-03、OBS-14 聚焦集群级持续剖析平台与采集管线，单故障进程在线真实安全取证外链 | [SRE-Runtime](https://zyaochen.github.io/sre-runtime/) |
| IaC 状态与漂移、CI/CD 交付流水线、多集群治理、混沌工程与区域级冷启动 | OBS-16 聚焦变更感知定界，交付平台、多集群控制面与全栈冷启动自举外链 | [SRE-Platform](https://zyaochen.github.io/sre-platform/) |
| 全球 RUM/W3C NEL/住宅拨测四维观测、边缘日志采样降本、多 CDN 切换与端侧发版监控 | OBS-01..20 聚焦中心观测采集与存储基础设施，跨洲端到端 RUM 幸存者偏差与边缘日志管道外链 | [SRE-Edge](https://zyaochen.github.io/sre-edge/) |
| GPU 体系结构、CUDA 算子优化、vLLM/SGLang 推理引擎内部页表与 AIOps Agent 架构 | OBS-18、OBS-19 专讲 DCGM 硬件/通信遥测、慢卡定位、流式 TTFT/TPOT 与 GenAI 追踪规范 | [从 0 开始 GPU 优化](https://zyaochen.github.io/zero-to-gpu/)、[从 0 开始 vLLM](https://zyaochen.github.io/zero-to-vllm/)、[从 0 开始 SGLang](https://zyaochen.github.io/zero-to-sglang/)、[LLM 系列](https://zyaochen.github.io/llm-atlas/) |
| 分布式算法演进史、22 起跨层大停机逐分钟解剖、50 道开放架构推演题与 TLA+/DES 形式化仿真 | 本书聚焦一线值班排障、定量算术与 Runbook，协议理论、跨层全栈事故、评审推演与形式化仿真外链五卷编外体系 | [分布式算法演进录](https://zyaochen.github.io/distributed-algorithms/)、[世界级生产事故解剖录](https://zyaochen.github.io/outage-anatomy/)、[SRE 架构评审与故障推演](https://zyaochen.github.io/sre-review-drills/)、[可靠性形式化验证与故障仿真](https://zyaochen.github.io/reliability-verification/)、[生产故障现场取证与排障实录](https://zyaochen.github.io/sre-debugging-labs/) |

## 限制

- **事实与数字全部来自公开资料**：W3C / OpenTelemetry / Prometheus / OpenMetrics 规范、VLDB / SIGMOD / OSDI / SOSP / NSDI 论文、Linux 内核 / ClickHouse / VictoriaMetrics / NVIDIA DCGM 官方文档，以及公开发布的监控失明与观测故障复盘报告；每处事实带内联引用，可直接核查。各篇案例章节多数按公开文档描述的机制构造，场景与数字为示意，章首注明哪些是公开事故。
- **算例是理论模型与示意参数**：可由仓库内的 `tools/arith.py` 逐条复算，正文已写明适用前提与失效边界，不替代生产流量回放压测。
- **排障与治理命令上线前需演练**：不同内核版本、Collector 组件、TSDB/列式存储版本与 GPU 驱动的行为和开销存在差异，涉及 eBPF 探针挂载、Relabel 丢弃规则、采样率调整与冷热生命周期策略的变更请先在灰度环境验证。

# OBS-03｜信号与采集｜采集网关流水线与背压控制：OTel Collector 批处理、memory_limiter 防 OOM、本地磁盘队列与一致性路由

> **一句话**：采集链路在生产事故中最致命的失守，在于业务流量洪峰或后端存储抖动撞击 OpenTelemetry Collector 时，因「`processors` 数组错把 `batch` 排在 `memory_limiter` 之前」、「Go 运行时缺乏 `GOMEMLIMIT` 引发容器 `137 OOMKill` 连环雪崩」、「纯内存发送队列在约 `82 s` 内溢满丢尽故障现场日志」，以及「Kubernetes `ClusterIP` 钉死 gRPC HTTP/2 长连接造成单实例过载与尾部采样断链」。
>
> 🎯 **这篇文档解决什么问题**：线上刚爆发大面积超时故障，SRE 打开监控与链路检索却发现最后 `15 min` 数据一片空白——排查发现中心 OTel Collector 因下游 ClickHouse 写入变慢导致内存上涨被内核连续强杀，重启拉起后又被 `500` 台节点代理的无退避重试风暴打挂；或者将 Gateway 从 `3` 副本扩容到 `6` 副本后，新 Pod 流量长期为 `0`，旧 Pod 仍吃下 `85%` 负载直至 CPU 跑满。本篇从「本机 DaemonSet 轻代理 + 中心 Deployment 重网关」双层拓扑出发，拆解流水线串行执行顺序陷阱，结合 `tools/arith.py` 精算 `collector_mem` 四级内存水位与 `wal_disk` 本地压缩磁盘队列，打通 Headless DNS 与一致性哈希路由，并复盘采集背压与过载故障。
>
> 使用方式：第 1 章确立 DaemonSet 与 Gateway 双层职责切分及 `memory_limiter` 首位铁律；第 2 章推导 `collector_mem` 内存预算公式，对齐 cgroup `memory.max`、`GOMEMLIMIT`（`80%`）与软硬限流线；第 3 章权衡 `batch` 攒批压缩收益并核算 `50 GiB` `file_storage` 磁盘队列扛住 `30 min` 断连的排空算术；第 4 章破解 K8s gRPC 长连接钉死与按 `TraceID` 一致性哈希路由；第 5 章复盘无抖动重试风暴与采集过载故障；线上急救直接翻第 6 章 12 条量化 Runbook。文中公开数据核对于 2026 年 12 月。

## 导读 · 先给结论

- **避免让业务 Pod 直连外部存储或把重状态任务塞进宿主机 DaemonSet，生产标准拓扑是「节点轻代理 + 中心重网关」双层分离**。每台宿主机部署 `1` 个 DaemonSet 实例（配额锁死 `0.5–1 核`、`512 MiB` 上限），只负责近源接收本机 `4317`/`4318` OTLP 流量、采集容器日志及调用本机 Kubelet 注入 Pod 标签 [[1]](https://opentelemetry.io/docs/collector/architecture/) [[2]](https://opentelemetry.io/docs/collector/deploy/)；跨节点 `TraceID` 汇聚、`10 s` 尾部采样、`50 GiB` 本地 WAL 磁盘缓冲与后端数据库写密钥统一收归独立弹性伸缩的 Deployment Gateway 池（单副本 `4–8 核`、`4096 MiB` 上限）[[2]](https://opentelemetry.io/docs/collector/deploy/) [[3]](https://opentelemetry.io/docs/collector/scaling/)。
- **`memory_limiter` 必须排在每个流水线 `processors` 数组的第 `1` 位，顺序错位会使背压失效**。OTel Collector 严格按声明顺序在单协程或扇出链内串行调用处理器 [[1]](https://opentelemetry.io/docs/collector/architecture/)；若将 `batch`、`k8sattributes` 或高分配正则 `transform` 置于 `memory_limiter` 之前，当内存越过软限返回拒收信号时，前置缓冲池与解析对象早已在堆上完成分配，直接把容器推向 `137 OOMKill` [[4]](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md)。
- **防 OOM 需让容器 `memory.max`、`GOMEMLIMIT`、`limit_mib` 与软限形成严格单调递减的四道水位阶梯**。以 `4096 MiB` 中心网关为例，稳态 `100,000 spans/s`（`100k spans/s`）、单条内存态 `1500 B`、`2 s` 攒批叠 `10 s` 尾采及 `1.25` 倍 GC 余量共需 `2145.8 MiB`（`≤53%`）；往上依次设置软限 `2458 MiB`（`60%`，超限回 `HTTP 503` / `gRPC 14`）、硬限 `limit_mib = 3072 MiB`（`75%`，含 `614 MiB` `spike_limit_mib` 缓冲带）、Go 运行时 `GOMEMLIMIT = 3276 MiB`（`80%`）[[7]](https://tip.golang.org/doc/gc-guide)，为堆外栈、网络缓冲与页表留足 `820 MiB`（`20%`）安全带 [[4]](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md) [[8]](https://docs.kernel.org/admin-guide/cgroup-v2.html)。
- **靠纯内存队列撑不过 `2 min` 后端维护，故障现场保真需挂载 `file_storage` 磁盘 WAL**。持久队列落盘的是序列化后的 protobuf，不做 ZSTD 压缩 [[14]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/extension/storage/filestorage/README.md)，`20 MiB/s` 流入按原样写入本地 SSD，`50 GiB` 磁盘队列最长可兜底 `0.71 h`（约 `43 min`）；ClickHouse 或 TSDB 断连 `30 min` 落盘 `35.16 GiB`，恢复后按 `2.5` 倍速率回放需 `20.0 min` 排空且零丢数 [[13]](https://github.com/open-telemetry/opentelemetry-collector/blob/main/exporter/exporterhelper/README.md)。
- **Kubernetes 默认 `ClusterIP` 无法均衡 gRPC HTTP/2 长连接，应改用 Headless Service 配合 `loadbalancingexporter` 一致性哈希或服务端连接寿命轮转**。L4 虚 IP 只在 TCP 建连瞬间选一次后端，扩容新 Pod 会完全空转 [[16]](https://kubernetes.io/blog/2018/11/07/grpc-load-balancing-on-kubernetes-without-tears/)；无状态日志/指标网关应设 `max_connection_age: 300s` 强制重连均摊 [[17]](https://pkg.go.dev/google.golang.org/grpc/keepalive)，有状态尾采网关则需经 Headless DNS 发现全体 Pod IP 并按 `TraceID` 在哈希环（每个后端 `200` 个点，v0.157.0 之前为 `100`）上确定性路由 [[18]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/loadbalancingexporter/README.md) [[19]](https://dl.acm.org/doi/10.1145/258533.258660)。

本文把全书四个核心维度落到采集网关层：采集背压与隔离靠双层资源池物理隔离、四道内存水位与指数退避抖动锁死爆炸半径；信号保真与口径借 `file_storage` 本地 WAL 保住事故窗口最珍贵的崩溃前遥测，并用按 `TraceID` 一致性路由确保尾部采样看见完整调用树；高基数与存储引擎在网关层提前裁剪冗余属性并以 `8192` 条大块 ZSTD 压缩减轻存储端写入 IOPS；信噪比与单位成本通过消除 `18` 倍重试风暴与跨可用区无效未压缩传输，压降采集基础设施开销。

![双层采集架构拆分本机轻探针与中心重网关职责](assets/03-collector-pipeline-backpressure/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制与关键参数 | 首选核查手段 |
|---|---|---|---|
| 第 1 章 · 双层拓扑与顺序陷阱 | 为何节点 Agent 不准做尾采？配了 `memory_limiter` 怎还 OOM？ | DaemonSet + Gateway、`processors` 第 `1` 位铁律 | 审阅 `service.pipelines` 顺序 |
| 第 2 章 · 四级内存水位算术 | `4096 MiB` 容器该设多大 `GOMEMLIMIT` 与软硬限流阈值？ | `collector_mem`、`80%` `GOMEMLIMIT`、`2458/3072 MiB` | `otelcol_processor_refused_*` |
| 第 3 章 · 攒批压缩与磁盘 WAL | ClickHouse 挂机 `30 min`，怎样做到崩溃前日志与指标零丢失？ | `8192` 批、ZSTD `4:1`、`50 GiB` `file_storage` | `otelcol_exporter_queue_size` |
| 第 4 章 · gRPC 偏斜与哈希路由 | Gateway 从 `3` 扩到 `6` 副本后，为何旧 Pod 仍扛 `85%` 流量？ | HTTP/2 钉死、Headless DNS、`TraceID` 哈希环 | 各 Pod `accepted_spans` 偏斜比 |
| 第 5–6 章 · 重试风暴复盘与清单 | `500` 台 Agent 重试怎样打出 `18` 倍冲击？线上告警先查哪项？ | 全抖动退避、Cloudflare 过载复盘、12 项 Runbook | `:8888/metrics` 分流决策树 |

---

## 第 1 章 · 双层采集拓扑与流水线顺序陷阱：为什么 `memory_limiter` 必须排在第一位

应用进程内的 `BatchSpanProcessor`（见 [OBS-02](./02-otel-sdk-context.md)）把遥测异步推出容器边界后，SRE 面临的首要架构抉择是：全集群数千个 Pod 产出的 Metrics、Logs 与 Traces，究竟该直连存储、全塞进宿主机 DaemonSet，还是独立架设中心采集网关？

### 1.1 DaemonSet 节点代理与 Deployment 中心网关的职责切分

节点规模突破百台后，「业务直写后端」或「单层 DaemonSet 直写后端」会撞上三堵硬墙 [[2]](https://opentelemetry.io/docs/collector/deploy/) [[3]](https://opentelemetry.io/docs/collector/scaling/)：

1. **宿主机资源争抢**：在 DaemonSet 上跑多行正则清洗或大内存排队，故障期日志上涨 `5` 倍会吃光宿主机 CPU 与页缓存，拖慢同机业务容器（见 [`SRE-System`](https://zyaochen.github.io/sre-system/)）。
2. **跨节点状态无法收敛**：同一 `TraceID` 的数十个 Span 分散在不同宿主机生成，单机 DaemonSet 只见局部切片，无法执行全链路尾部采样或服务级聚合。
3. **存储连接爆炸与密钥泛滥**：`800` 台宿主机各开 `8` 条连接即产生 `6,400` 条长连接高频小包冲击存储；且数据库写密钥下发至全部边缘节点会急剧扩大安全暴露面（见 [`SRE-Security`](https://zyaochen.github.io/sre-security/)）。

对照导读中的 `fig-01`，生产底座统一采用 「① DaemonSet 节点代理 + ② Deployment 中心网关」 双层拓扑 [[2]](https://opentelemetry.io/docs/collector/deploy/)：

- **① DaemonSet 节点代理（每宿主机 `1` 实例）**：近源监听本机 `4317`（gRPC）与 `4318`（HTTP）端口（RTT `< 0.5 ms`）并采集 `/var/log/pods` 容器日志 [[1]](https://opentelemetry.io/docs/collector/architecture/)；`k8sattributes` 开启 `filter.node_from_env_var: KUBE_NODE_NAME` 只缓存本节点 Pod 的元数据（默认经 API Server watch 获取，直连 Kubelet 是实验特性），以压低缓存内存[[5]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/k8sattributesprocessor/README.md)。配额严锁 `0.5–1 核` CPU、`512 MiB` 上限，无状态转发且不持有后端存储写密钥。
- **② Deployment 中心网关（独立资源池）**：独占污点隔离节点池并弹性扩缩容，单实例配额 `4–8 核` CPU、`4096 MiB` 上限（本书示意规格；扩展指南 [[3]](https://opentelemetry.io/docs/collector/scaling/) 只讲何时、如何扩容，不给具体配额）。集中承担 PII 正则脱敏（`transform` [[6]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/transformprocessor/README.md)）、按 `TraceID` 汇聚的 `10 s` 尾部采样、`8192` 条大块攒批、挂载 `50 GiB` WAL 磁盘队列及托管后端数据库凭证。

### 1.2 `pdata` 串行执行引擎与 `memory_limiter` 错序陷阱

OTel Collector 流水线由三阶段串联 [[1]](https://opentelemetry.io/docs/collector/architecture/)：`receivers` 将网络字节流反序列化为紧凑内存结构 `pdata`（第一处堆分配大户）；`processors` 严格按数组声明顺序同步调用 `ConsumeTraces(ctx, td)`（单下游时原地修改；扇出到多个导出器时每个导出器各拿一份数据副本 [[1]](https://opentelemetry.io/docs/collector/architecture/)）；`exporters` 编码压缩并发往存储 [[13]](https://github.com/open-telemetry/opentelemetry-collector/blob/main/exporter/exporterhelper/README.md)。

![memory_limiter 必须排在处理器首位拦截洪峰](assets/03-collector-pipeline-backpressure/fig-02.svg)

对照上图 `fig-02`，线上 Collector 崩溃最高频的配置缺陷就是写反了 `processors` 顺序：

```yaml
# ❌ 致命反例：把 batch 和 transform 排在 memory_limiter 之前，洪峰必致 137 OOMKill
service:
  pipelines:
    traces:
      receivers: [otlp]
      processors: [k8sattributes, transform/pii, batch, memory_limiter]
      exporters: [otlp/backend]
```

追踪调用栈即可看清它为何必致 `137 OOMKill` [[4]](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md)：当内存越过软限（如 `2458 MiB`）时，`memory_limiter` 靠在入口直接返回错误（OTLP 接收器把它映射为 `gRPC 14 UNAVAILABLE`、HTTP 端为 `503`；OTLP 规范允许服务端过载时回 `429` 或 `503` [[9]](https://opentelemetry.io/docs/specs/otlp/)）实施背压。但在反例中，Receiver 收到 `4317` / `4318` 流量后先经 `k8sattributes` 与 `transform/pii` 分配大量临时切片，再塞进异步截断边界 `batch`（单批 `8192` 条约 `11.72 MiB`，洪峰期成倍上升）并立即向 Receiver 返回成功 [[10]](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/batchprocessor/README.md)。上游收不到任何拒收信号继续全速灌入；待 `200 ms` 或 `8192` 条触发 `batch` 向下游刷出时，被后置 `memory_limiter` 拒绝的数据要么半途静默丢失，要么连同前置缓冲池直接顶穿物理内存触发 `137 OOMKill`。

因此必须严守铁律：在每条流水线中，`memory_limiter` 永远排在 `processors` 第 `1` 位，而 `batch` 排在过滤裁剪之后、紧贴 Exporter 之前，让超限流量在跨出 Receiver 瞬间即退回上游，由上游的发送队列与重试兜住。

---

## 第 2 章 · 容器内存预算与 Go GC 协同：用 `GOMEMLIMIT` 与四级水位锁死 OOM 雪崩

即便 `memory_limiter` 排在首位，线上仍常发生「给 `4096 MiB` 容器配 `limit_mib: 3600`，尚未见几次拒收就直接 `137 OOMKill`」的事故 [[8]](https://docs.kernel.org/admin-guide/cgroup-v2.html)。根源在于忽略了流水线在途状态核算与 Go GC 翻倍膨胀特性。

### 2.1 `collector_mem` 稳态内存预算推导

设单网关吞吐为 $`R`$（`spans/s`），单 Span 反序列化为 `pdata` 后的堆内体积为 $`B_{\text{mem}}`$（本书估算：线缆 `300`–`500 B`，展开指针与切片后约 `1000`–`1800 B`），攒批在途窗口为 $`T_{\text{batch}}`$（秒），尾采等待窗口为 $`T_{\text{tail}}`$（秒，无状态取 $`0`$），GC 浮动余量系数为 $`\gamma_{\text{gc}} \ge 1.0`$。按二进制口径（$`1\text{ MiB} = 1024^2\text{ B}`$），攒批内存 $`M_{\text{batch}}`$、尾采内存 $`M_{\text{tail}}`$ 与推荐软限基线 $`M_{\text{rec}}`$ 为（对应 `tools/arith.py collector_mem`）：

$$
M_{\text{batch}} = \frac{R \cdot T_{\text{batch}} \cdot B_{\text{mem}}}{1024^2}, \qquad
M_{\text{tail}} = \frac{R \cdot T_{\text{tail}} \cdot B_{\text{mem}}}{1024^2}, \qquad
M_{\text{rec}} = \gamma_{\text{gc}} \cdot \bigl(M_{\text{batch}} + M_{\text{tail}}\bigr)
$$

代入典型中心网关参数（示意算例）：$`R = 100{,}000\text{ spans/s}`$（`100k spans/s`），$`B_{\text{mem}} = 1500\text{ B}`$，$`T_{\text{batch}} = 2\text{ s}`$，$`\gamma_{\text{gc}} = 1.25`$：

- **有状态尾采网关（$`T_{\text{tail}} = 10\text{ s}`$）**：攒批驻留 $`M_{\text{batch}} = \mathbf{286.1\text{ MiB}}`$，尾采等待池 $`M_{\text{tail}} = \mathbf{1430.5\text{ MiB}}`$，乘以 `1.25` 余量后稳态基线 $`M_{\text{rec}} = \mathbf{2145.8\text{ MiB}}`$（占 `4096 MiB` 容器 `≤53%`）。若误用 `1024 MiB` 小规格容器跑尾采，仅 `1430.5 MiB` 状态池就会当场爆内存。
- **无状态转发网关（$`T_{\text{tail}} = 0\text{ s}`$）**：攒批 `286.1 MiB`，尾采 `0.0 MiB`，稳态基线仅需 `357.6 MiB`。

```bash
$ python3 tools/arith.py collector_mem 100000 1500 2 10 1.25
batch 286.1 MiB, tail buffer 1430.5 MiB, limit >= 2145.8 MiB

$ python3 tools/arith.py collector_mem 100000 1500 2 0 1.25
batch 286.1 MiB, tail buffer 0.0 MiB, limit >= 357.6 MiB
```

### 2.2 四道内存水位阶梯：协同 `memory_limiter` 与 Go `GOMEMLIMIT`

默认 `GOGC=100` 下，Go GC 需等总堆涨至上轮存活堆的 `2` 倍（$`+100\%`$） 才启动回收 [[7]](https://tip.golang.org/doc/gc-guide)。当存活堆达 `2145.8 MiB` 时，无约束 GC 会放任堆涨向 `4291.6 MiB`，中途直接撞穿 cgroup `memory.max`（`4096 MiB`）招致 `137 OOMKill`。Go 1.19 引入 `GOMEMLIMIT` 划定运行时软上限，逼近阈值即高频触发 GC；但若单设 `GOMEMLIMIT` 而不配入口限流，洪峰期真实活跃对象超限时 GC 无法凭空回收存活引用，GC 占用会被运行时限制在约 `50%` CPU，之后放任堆越过 `GOMEMLIMIT`，程序变慢并照样冲顶。

![四道内存水位线协同拦截 Go 采集网关 OOMKill](assets/03-collector-pipeline-backpressure/fig-03.svg)

对照上图 `fig-03`，`4096 MiB` 中心网关必须按 「稳态基线 $`<`$ 软限 $`<`$ 硬限 $`<`$ `GOMEMLIMIT` $`<`$ `memory.max`」 对齐四道水位：

1. **稳态驻留层（`≤53%`，`2145.8 MiB`）**：涵盖 `286.1 MiB` 攒批、`1430.5 MiB` 尾采与 `1.25` 倍余量，常态零误拦。
2. **限流拒收带（`60%`–`75%`，软限 `2458 MiB` ～ 硬限 `3072 MiB`）**：`memory_limiter` 按 `1 s`（`check_interval: 1s`）读取 Go 运行时堆内存（`runtime.MemStats.Alloc`，不是 cgroup 用量或 RSS） [[4]](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md)，软限由硬限减去突刺缓冲带定义：
   $$
   M_{\text{soft}} = \text{limit\_mib} - \text{spike\_limit\_mib} = 3072 - 614 = \mathbf{2458\text{ MiB}} \quad (60\%)
   $$
   越过 `2458 MiB` 即经 OTLP 接收器回传 `HTTP 503` / `gRPC 14` 切断新分配；`spike_limit_mib: 614`（`614 MiB`）吸收 `1 s` 间隔内毛刺；触及硬限 `3072 MiB` 强制调用 `runtime.GC()` 阻塞降载。
3. **Go 软上限 `GOMEMLIMIT`（`80%`，`3276 MiB`）**：保留 `GOGC=100` 并设 `GOMEMLIMIT=3276MiB` [[7]](https://tip.golang.org/doc/gc-guide)。因 `2458 MiB` 处已拉闸止血，GC 在 `3072`～`3276 MiB` 间可回收已释放的旧批次；若数据仍被导出队列等活引用持有，强制 GC 也收不回，memory_limiter 会对无效的强制 GC 做指数退避。
4. **cgroup 硬顶 `memory.max`（`100%`，`4096 MiB`）**：顶部预留 `820 MiB`（`20%` 堆外空间） 容纳 gRPC 帧缓冲、`bbolt` `mmap` 页表、ZSTD 字典与线程栈 [[8]](https://docs.kernel.org/admin-guide/cgroup-v2.html) [[15]](https://github.com/etcd-io/bbolt)。（`512 MiB` 节点代理同理配 `GOMEMLIMIT=409MiB`、`limit_mib: 384`、`spike_limit_mib: 96`。）

### 2.3 【示意】故障期 `3` 倍流量洪峰轨迹对决与生产配置

故障期 Span 流量突增 `3` 倍（`100k` → `300k spans/s`）时，`4096 MiB` 容器在 `0 s`～`70 s` 内的常驻内存 RSS（纵轴 `0`–`4500 MiB`）对比如下：

![开启软限拒收与 GOMEMLIMIT 可平抑故障期内存尖峰](assets/03-collector-pipeline-backpressure/fig-04.svg)

对照上图 `fig-04`：

- **裸跑无防护（红线）**：从 `0 s`（`2146 MiB`）经 `10 s`（`2680 MiB`）、`20 s`（`3450 MiB`），于 `30 s` 触及 `4096 MiB` 的 `memory.max` 触发 `137 OOMKill`，在途故障遥测全部清零；`40 s` 冷重启回 `420 MiB` 后被重连洪峰在 `50 s` 推至 `2950 MiB`、`60 s` 再次触顶 `4096 MiB` 二次 OOM，`70 s` 跌回 `450 MiB` 陷入连环重启风暴。
- **四级水位防护（绿线）**：`0 s` 为 `2146 MiB`，`10 s` 触及 `2458 MiB` 软限立即回传背压由上游落盘；`20 s` 升至 `2890 MiB`，`30 s` 在 `3050 MiB` 安全见顶（低于 `3072 MiB` 硬限与 `3276 MiB` `GOMEMLIMIT`），随后经 `40 s`（`2980 MiB`）、`50 s`（`2760 MiB`）、`60 s`（`2320 MiB`）于 `70 s` 平稳回归 `2146 MiB`，全程 `0` 重启。

```yaml
resources:
  requests: { cpu: "4000m", memory: "4096Mi" } # Guaranteed QoS
  limits:   { cpu: "4000m", memory: "4096Mi" }
env:
  - { name: GOMEMLIMIT, value: "3276MiB" }     # 严格取 4096 MiB 的 80%
  - { name: GOGC, value: "100" }
---
processors:
  memory_limiter:
    check_interval: 1s
    limit_mib: 3072       # 75% 硬限强制 GC
    spike_limit_mib: 614  # 15% 突刺带，软限 = 3072 - 614 = 2458 MiB (60%)
  k8sattributes: { passthrough: false }
  transform/sanitize: { error_mode: ignore }
  batch: { send_batch_size: 8192, send_batch_max_size: 8192, timeout: 200ms }

service:
  pipelines:
    traces:
      receivers: [otlp]
      processors: [memory_limiter, k8sattributes, transform/sanitize, batch] # 严守顺序
      exporters: [otlp/clickhouse]
```

## 第 3 章 · 批处理压缩权衡与本地磁盘 WAL 队列：扛住 30 分钟存储断连零丢数

守住上游入口内存后，流水线末端的 `batch` 处理器与 Exporter 发送队列需同时达成两项目标：稳态以最优块大小压榨流式压缩率、降低后端存储写入 IOPS；当 ClickHouse 或分布式 TSDB 发生 `30 分钟`（`30 min`）级维护断连时，将崩溃窗口遥测完整落入本地磁盘并在恢复后平滑排空。

### 3.1 `batch` 参数精算：`send_batch_size`、`send_batch_max_size` 与 `4 MiB` gRPC 陷阱

`batch` 处理器已于 2026-11-24 被标为 deprecated，官方建议改用 Exporter 的 `sending_queue.batch`（默认同样是 `8192` 条 / `200 ms`），下面的参数分析对两者都适用 [[10]](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/batchprocessor/README.md)。`batch` 处理器由三个旋钮控制发包：`send_batch_size`（触发刷新的条目数，默认 `8192`）、`timeout`（低峰兜底窗口，默认 `200ms`）与 `send_batch_max_size`（单包硬上限，默认 `0` 即无上限）。小批次直发既会打爆 ClickHouse 分区合并（见 [OBS-11](./11-columnar-log-engines.md)），又无法发挥 ZSTD（RFC 8878）字典窗口对重复 `service.name` 与 URL 前缀的压缩威力 [[11]](https://datatracker.ietf.org/doc/html/rfc8878)。按单 Span 内存态 `1500 B` 核算四档单批内存如下（各档 ZSTD 压缩比为示意值，没有实测来源）：

![Batch 攒批规模在网络压缩效率与内存驻留间权衡](assets/03-collector-pipeline-backpressure/fig-05.svg)

对照上图 `fig-05`：

1. **极低延迟档（`512 条` / `50 ms`）**：单批内存体积 `0.73 MiB`，窗口过窄致 ZSTD 压缩比仅 `1.8 : 1`，仅用于高敏告警快道。
2. **节点代理档（`2048 条` / `200 ms`）**：单批内存体积 `2.93 MiB`，压缩比 `3.2 : 1`，适配 `512 MiB` DaemonSet 本机轻量转发。
3. **中心网关档（`8192 条` / `200 ms`，推荐甜点档）**：单批内存体积 `11.72 MiB`，压缩比跃至 `4.0 : 1`（按 `11.72 MiB ÷ 4.0` 估，压缩帧约 `2.9 MiB`），兼顾压缩率与 `200 ms` 可见性延迟。
4. **超大吞吐档（`32768 条` / `2000 ms`）与 `4 MiB` 拒收陷阱**：压缩比微增至 `4.6 : 1`，单批内存达 `46.88 MiB`。更隐蔽的线上陷阱是 gRPC 默认最大接收消息上限硬锁在 `4 MiB`（`4,194,304 B`） [[12]](https://pkg.go.dev/google.golang.org/grpc)。若保留 `send_batch_max_size: 0`，上游推入突发大包时 `batch` 不做切分直接发出超 `10 MiB` 压缩帧，下游当场返回 `ResourceExhausted: received message larger than max (4194304)` 导致死循环重试丢数。中心网关必须锁死 `send_batch_max_size: 8192`，并在下游 Receiver 显式配 `max_recv_msg_size_mib: 16`。

### 3.2 `wal_disk` 本地持久队列容量与追赶排空算术

Exporter 默认内存队列（`queue_size` 默认 `1000` 批）[[13]](https://github.com/open-telemetry/opentelemetry-collector/blob/main/exporter/exporterhelper/README.md) 在 `100k spans/s`、每批 `8192` 条（约 `12.2` 批/秒）下仅约 `82 s` 即告溢满，且进程重启即蒸发。要扛住 `30 min` 后端断连零丢数，必须挂载基于嵌入式 B+ 树 `bbolt` 的 `file_storage` 本地磁盘 WAL 队列 [[14]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/extension/storage/filestorage/README.md) [[15]](https://github.com/etcd-io/bbolt)，将序列化后的 protobuf 批次写入独立 SSD PVC（持久队列和 `file_storage` 都不压缩，Exporter 的 `compression: zstd` 只作用于网络发送）。

设专用 WAL 磁盘配额为 $`D_{\text{gib}}`$（`GiB`），原始未压缩流入速率为 $`W_{\text{raw}}`$（`MiB/s`），落盘压缩比为 $`C \ge 1.0`$，后端恢复期消费速率相对稳态流入倍数为 $`k_{\text{replay}} > 1.0`$（其中 `1.0` 倍消化实时新流入，净削减历史积压速率为 $`k_{\text{replay}} - 1`$ 倍）。磁盘写入吞吐 $`W_{\text{disk}}`$、最长断连缓冲时长 $`H_{\text{buf}}`$ 与满盘追赶排空耗时 $`H_{\text{drain}}`$ 为（对应 `tools/arith.py wal_disk`）：

$$
W_{\text{disk}} = \frac{W_{\text{raw}}}{C}\ \ (\text{MiB/s}), \qquad
H_{\text{buf}} = \frac{D_{\text{gib}} \times 1024}{W_{\text{disk}} \times 3600}\ \ (\text{h}), \qquad
H_{\text{drain}} = \frac{H_{\text{buf}}}{k_{\text{replay}} - 1}
$$

代入中心网关生产参数：$`D_{\text{gib}} = 50\text{ GiB}`$，$`W_{\text{raw}} = 20\text{ MiB/s}`$，落盘不压缩 $`C = 1`$（持久队列存的是 protobuf 序列化结果），恢复回放倍数 $`k_{\text{replay}} = 2.5`$：

- **稳态兜底与 `30 min` 断连表现**：落盘速率即 `20.00 MiB/s`，`50 GiB` 最久可扛 `0.71 h`（约 `43 min`），满盘排空耗时 `0.47 h`。面对 `30 min` 存储中断，落盘 $`20.00 \times 1800 = 36000\text{ MiB} = \mathbf{35.16\text{ GiB}}`$；第 `30 min` 恢复后按 `2.5` 倍吞吐回放，耗时 $`30 / (2.5 - 1.0) = \mathbf{20.0\text{ min}}`$，于第 `50 min` 追平归零。
- **故障期 `2` 倍上涨（$`40\text{ MiB/s}`$）**：落盘 `40.00 MiB/s`，只能扛 `0.36 h`（约 `21 min`，排空 `0.24 h`），撑不过 `30 min` 断连，需加大磁盘或在上游限流。

```bash
$ python3 tools/arith.py wal_disk 50 20 1 2.5
disk write 20.00 MiB/s, outage buffer 0.71 h, catch-up drain 0.47 h

$ python3 tools/arith.py wal_disk 50 40 1 2.5
disk write 40.00 MiB/s, outage buffer 0.36 h, catch-up drain 0.24 h
```

![50 GiB 磁盘队列兜住 30 分钟后端断连零丢数](assets/03-collector-pipeline-backpressure/fig-06.svg)

对照上图 `fig-06`（`0, 10, 20, 30, 40, 50, 60 min` 时间轴），落地 `file_storage` 须开启 `compaction.on_rebound: true`（防止 `bbolt` 排空积压后空闲页霸占磁盘不缩容 [[14]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/extension/storage/filestorage/README.md) [[15]](https://github.com/etcd-io/bbolt)），吞吐型网关可设 `fsync: false` 借页缓存规避每批同步刷盘 IOPS 瓶颈：

```yaml
extensions:
  file_storage/wal:
    directory: /var/lib/otelcol/wal   # 独立 50 GiB NVMe/GP3 PVC，禁写容器 rootfs
    fsync: false
    compaction: { on_start: true, on_rebound: true, rebound_needed_threshold_mib: 1024, rebound_trigger_threshold_mib: 128 }

exporters:
  otlp/clickhouse:
    endpoint: clickhouse-ingest.obs.svc:4317
    compression: zstd                 # 只压缩网络发送，持久队列落盘不压缩
    sending_queue: { enabled: true, num_consumers: 10, queue_size: 25000, storage: file_storage/wal }
    retry_on_failure: { enabled: true, initial_interval: 1s, randomization_factor: 0.5, multiplier: 2.0, max_interval: 30s, max_elapsed_time: 0 }
```

---

## 第 4 章 · gRPC 长连接钉死偏斜与按 `TraceID` 一致性哈希路由

横向扩展网关集群时最易踩中负载严重偏斜与跨实例状态撕裂：将中心网关从 `3` 副本扩至 `6` 副本后，常见单个存量旧 Pod 独自吃下 `85%` 流量直至 CPU 跑满，而新拉起的 `3` 个 Pod 流量长期为 `0`。

### 4.1 为什么 K8s `ClusterIP` 对 gRPC HTTP/2 长连接失灵

OTLP/gRPC 基于 HTTP/2 单 TCP 连接多路复用，节点代理建好 `1` 条长连接后可连续数周复用传输成千上万次批次；而标准 Kubernetes `ClusterIP` Service 在 L4 传输层仅于 TCP `SYN` 握手瞬间选一次后端 [[16]](https://kubernetes.io/blog/2018/11/07/grpc-load-balancing-on-kubernetes-without-tears/)（见 [`SRE-Network`](https://zyaochen.github.io/sre-network/)）。连接打入 `conntrack` 后即被永久钉死在旧 Gateway Pod 上，扩容新实例无法分担存量长连接流量。

![K8s ClusterIP 钉死长连接，一致性哈希恢复均衡与汇聚](assets/03-collector-pipeline-backpressure/fig-07.svg)

### 4.2 双轨解法：`max_connection_age` 轮转 vs `loadbalancingexporter` 哈希环

对照上图 `fig-07`，按网关是否携带跨实例状态分轨治理：

1. **无状态日志/指标网关（Headless DNS + `max_connection_age: 300s`）**：客户端直连 `clusterIP: None` Headless 服务并配 `balancer_name: round_robin`；网关 gRPC Receiver 设置 `max_connection_age: 300s`（`300 s` 叠 `±10%` 抖动）与 `max_connection_age_grace: 30s` [[17]](https://pkg.go.dev/google.golang.org/grpc/keepalive)，每 `5 min` 主动发 `GOAWAY` 迫使客户端重解 DNS 均摊至新扩容 Pod。
2. **有状态尾采/聚合网关（`loadbalancingexporter` 一致性哈希环）**：尾部采样（见 [OBS-12](./12-distributed-tracing-sampling.md)）要求同一 `TraceID` 的全部 Span `100%` 落入同一网关。节点代理出口部署 `loadbalancingexporter` [[18]](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/loadbalancingexporter/README.md)，每 `5s` 轮询 Headless DNS 获取全体 Gateway IP，按 STOC '97 一致性哈希算法 [[19]](https://dl.acm.org/doi/10.1145/258533.258660) 将每台 Pod 映射为环上 `200` 个点（contrib v0.157.0 起；此前为 `100`），提取 `routing_key: traceID`（或 `service`）顺时针路由。网关从 $`5`$ 扩至 $`6`$ 台时，仅重映射 $`1/6 \approx \mathbf{16.7\%}`$ 哈希区间，其余 `83.3%` 在途链路留驻原实例不断链。

```yaml
exporters:
  loadbalancing/traces:
    routing_key: "traceID"             # 保证同 Trace 100% 汇聚至同一中心网关
    protocol:
      otlp: { tls: { insecure: true }, compression: zstd, timeout: 5s }
    resolver:
      dns: { hostname: otel-gateway-headless.obs.svc.cluster.local, port: "4317", interval: 5s }
```

---

## 第 5 章 · 重试风暴倍增算术与采集背压故障复盘

采集背压的最后一道防线是阻止下游短暂限流演变为上游自杀式重试风暴 [[20]](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/) [[21]](https://sre.google/sre-book/addressing-cascading-failures/)。

### 5.1 【示意】为什么无退避并发重试会打出 `18` 倍流量风暴

设 `500` 台节点代理各以 `20 req/s` 向中心网关发包，稳态有效基线为 `10,000 req/s`（`10000 req/s`）。当网关触及软限对 `80%` 请求快速回传 `UNAVAILABLE` 时，对比四类重试配置的网关实收冲击速率：

![无退避重试叠满 10 个并发消费者引发 18 倍流量风暴](assets/03-collector-pipeline-backpressure/fig-08.svg)

对照上图 `fig-08`：

1. **正常无报错稳态**：有效请求与实收总冲击均为 `10,000 req/s`（`10000 req/s`）。
2. **固定 `5 s` 无抖动重试**：关闭随机化（`randomization_factor: 0`）使数万失败批次每逢 `5 s` 整点同步齐射，峰值冲击升至 `65,000 req/s`（`65000 req/s`，`6.5` 倍），周期性把刚恢复的网关推回限流态。
3. **`10` 个并发消费者无退避死循环**：开启 `num_consumers: 10` 却误配毫秒级紧循环重试，单代理升至 `360 req/s`，`500` 台合流打出 `180,000 req/s`（`180000 req/s`，`18` 倍流量风暴）。网关 CPU 全耗在握手与组装错误包上，陷入有效吞吐归零的亚稳态死锁 [[21]](https://sre.google/sre-book/addressing-cascading-failures/)。
4. **指数退避 + 随机抖动**：严格解析 OTLP `Retry-After` 元数据 [[9]](https://opentelemetry.io/docs/specs/otlp/) 并按 $`T_n = \text{Uniform}(0.5, 1.5) \cdot \min(T_{\max}, T_0 \cdot 2^n)`$ 弥散重试时机（这是 `randomization_factor: 0.5` 的 ±50% 抖动；AWS 文中的「全抖动」是 $`\text{Uniform}(0, \min(T_{\max}, T_0 \cdot 2^n))`$）[[20]](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)，总冲击压制在 `13,500 req/s`（`13500 req/s`，额外重试仅 `+35%`）。

### 5.2 两起采集背压与过载故障复盘

1. **【公开事故】Cloudflare 控制面与分析服务中断（2023-11-02）**：俄勒冈核心数据中心 `PDX-04` 供电中断后，仅部署于该中心的日志与分析底座（Kafka / ClickHouse）不可用，导致高可用集群内紧耦合依赖它们的控制面服务发生非优雅故障；团队于 `13:40 UTC` 决定切到欧洲灾备站点，在那里拉起控制面服务后，此前持续失败的客户端 API 请求形成惊群冲击（Thundering Herd），团队不得不紧急启用速率限制才于 `17:57 UTC` 稳住核心控制面，全量日志与分析服务历时约 `40.7 h`（至 11 月 4 日 `04:25 UTC`）恢复 [[22]](https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/)（控制面解耦见 [OBS-05](./05-meta-monitoring-plane.md)）。复盘承认这些依赖本不该这么紧、本应更优雅地失败。本书据此引申：日志分析管道不宜成为控制面强依赖，恢复与切流入口可配置限速与有界 `num_consumers`（控制 $`k_{\text{replay}} \le 2.5`$）遏制重放惊群。
2. **【示意】OTel Collector `processors` 错序叠 `ClusterIP` 偏斜全灭**：按官方扩展与限流机制构造典型误配 [[3]](https://opentelemetry.io/docs/collector/scaling/) [[4]](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md)——`4` 副本 `4096 MiB` Gateway 未设 `GOMEMLIMIT`、将 `5 s` `batch` 排在 `memory_limiter` 之前且挂在 `ClusterIP` 后。流量翻倍时，单旧 Pod 因长连接钉死吃下逾 `60%` 流量率先 `137 OOMKill`，断开的 `360` 条连接转投其余 `3` 台触发连锁重启，中断 `22 min`；改为「`memory_limiter` 首位 + `GOMEMLIMIT=3276MiB` + Headless 一致性哈希」后，同等 `3` 倍洪峰 `0` 重启通过。

---

## 第 6 章 · Runbook：采集网关丢数、OOM 与路由偏斜排障清单

OTel Collector 默认在 `:8888/metrics` 暴露自身健康度指标 [[23]](https://opentelemetry.io/docs/collector/internal-telemetry/)。线上遇到监控断点、链路缺失或网关告警时，先按 `fig-09` 四步分流决策树定位故障分支，再逐项执行下方 12 条量化核查：

![采集网关丢数与延迟升高四步分流排障决策树](assets/03-collector-pipeline-backpressure/fig-09.svg)

- [ ] **1. 核查双层架构节点代理配额与 Kubelet 元数据过滤**：检查宿主机 DaemonSet 资源限制与 `k8sattributes` 配置。判据：节点代理严锁 `0.5–1 核` CPU、`512 MiB` 内存，且必配 `filter.node_from_env_var: KUBE_NODE_NAME`（禁全集群无过滤 Watch），后端数据库写密钥出现数为 `0`。
- [ ] **2. 强校验 `memory_limiter` 是否位于所有流水线第 `1` 位**：执行 `yq '.service.pipelines[].processors[0]' otel-config.yaml`。判据：每一条 `traces`、`metrics`、`logs` 流水线输出必须全为 `memory_limiter`；任何前置 `batch`、`transform` 或 `k8sattributes` 立即调序修复。
- [ ] **3. 对齐容器 `memory.max`、`GOMEMLIMIT` 与软硬限流四道水位**：对比 Pod YAML 与 Collector 配置。判据：`GOMEMLIMIT` 严格设为容器上限的 `80%`（如 `4096 MiB` 容器配 `3276MiB`），`limit_mib` 设为 `75%`（`3072 MiB`），`spike_limit_mib` 设为 `15%`（`614 MiB`，软限 `2458 MiB`），且软限高于 `tools/arith.py collector_mem` 算出的稳态基线（如 `2145.8 MiB`）。
- [ ] **4. 排查网关 `137 OOMKill` 与扇出深拷贝膨胀**：执行 `kubectl get pod -n obs -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.status.containerStatuses[0].lastState.terminated.exitCode}{"\n"}{end}'`。判据：退出码 `137` 次数恒为 `0`；若单 Receiver 同时挂载 `> 1` 条流水线导致 `pdata` 克隆翻倍，改用 `routing` Connector 拆分或按倍数重算 `collector_mem`。
- [ ] **5. 监控入口背压拒收率 `receiver_refused`**：查询 PromQL `sum(rate(otelcol_receiver_refused_spans_total[5m]))`。判据：常态恒为 `0`；若 `refused > 0` 且 Go 堆内存（`otelcol_process_runtime_heap_alloc_bytes`）已达软限 `2458 MiB`，说明背压闸门正常生效，立即水平扩容 Gateway 副本或检查下游导出阻塞。
- [ ] **6. 锁死 `send_batch_max_size` 防单包超 `4 MiB` gRPC 拒收**：审计 `batch` 处理器与 `otelcol_exporter_send_failed_spans_total`。判据：中心网关必设 `send_batch_size: 8192`、`send_batch_max_size: 8192`（禁留默认 `0`）、`timeout: 200ms`，下游 gRPC Receiver 显式配 `max_recv_msg_size_mib: 16`，消除 `ResourceExhausted (> 4 MiB)` 报错。
- [ ] **7. 启用 ZSTD 压缩并核验 `file_storage` 独立磁盘卷**：检查 Exporter `compression` 与存储挂载路径。判据：跨节点传输开启 `compression: zstd`（它不作用于落盘，持久队列按未压缩的 protobuf 估算磁盘），`file_storage` 目录必须挂载独立 SSD PVC（如 `50 GiB`），严禁写往容器根文件系统以防写满宿主机触发 `DiskPressure` 驱逐。
- [ ] **8. 监控磁盘队列水位与 `30 min` 断连兜底余量**：告警监控 `otelcol_exporter_queue_size / otelcol_exporter_queue_capacity`。判据：稳态队列占用率 `< 5%`；发生后端中断时，按 `tools/arith.py wal_disk` 确认剩余磁盘缓冲时长 `> 30 min`（如 `50 GiB` 在 `20 MiB/s` 下可撑 `0.71 h`），并开启 `compaction.on_rebound: true`。
- [ ] **9. 限制恢复期回放并发防冲垮下游存储**：核查 `sending_queue.num_consumers` 与后端恢复期写入负载。判据：`num_consumers` 控制在 `4`–`10`，确保恢复期总消费速率倍数 `k_replay ≤ 2.5`，避免重演历史积压洪峰二次打挂 ClickHouse/TSDB。
- [ ] **10. 检测 Gateway 实例间流量偏斜比**：查询 `max(rate(otelcol_receiver_accepted_spans_total[5m])) / min(rate(otelcol_receiver_accepted_spans_total[5m]))`。判据：同池 Pod 间吞吐与 CPU 偏斜比 `≤ 2.0`（理想 `< 1.25`）；若 `> 2` 倍（如旧 Pod 吃 `85%`），立即排查是否误挂普通 `ClusterIP` Service。
- [ ] **11. 落实 gRPC 长连接轮转与按 `TraceID` 一致性哈希**：区分网关是否有状态检查路由层。判据：无状态网关配 Headless DNS + 服务端 `max_connection_age: 300s`；有状态尾采网关必配 `loadbalancingexporter`（`routing_key: traceID`，指向 `clusterIP: None` Headless 服务，环上默认每后端 `200` 个点，v0.157.0 之前为 `100`）。
- [ ] **12. 开启指数退避加随机抖动遏制重试风暴**：审查所有 Agent 与 SDK 的 `retry_on_failure` 参数。判据：强制开启 `randomization_factor: 0.5`、`multiplier: 2.0`、`initial_interval: 1s`、`max_interval: 30s`，禁止无间隔紧循环重试，将网关过载期额外重试流量增量锁在 `≤ 35%`。

## 延伸阅读

- 📎 [OBS-02｜信号与采集｜OpenTelemetry 埋点与上下文传播：W3C TraceContext、异步跨线程断链、有界队列与零侵入自动注入](./02-otel-sdk-context.md)：回溯采集流水线的最上游——应用进程内 `BatchSpanProcessor` 如何在本机 DaemonSet 代理短暂返回 `429`/`UNAVAILABLE` 时靠有界队列隔离业务线程。
- 📎 [OBS-04｜信号与采集｜eBPF 零侵入遥测工程：Socket/uprobe 协议解析、RingBuf 吞吐边界、TLS 明文捕获与探针开销门禁](./04-ebpf-zero-code-telemetry.md)：除了接收 OTLP 推送，宿主机节点层如何通过内核 eBPF `RingBuf` 无侵入捕获网络与协议遥测，并实施严格的 CPU/内存探针门禁。
- 📎 [OBS-05｜信号与采集｜观测系统自身的独立故障域：Dead Man's Switch 心跳、带外控制面解耦、断网逃生通道与公开监控失明复盘](./05-meta-monitoring-plane.md)：当整套中心 OTel Collector 集群与主网络同时陷入极端分区时，如何靠独立带外控制面与死人开关发出救命告警。
- 📎 [OBS-11｜日志与链路｜从倒排索引到列式日志引擎：Elasticsearch 段内存膨胀、ClickHouse/Loki 稀疏索引、Bloom Filter 与冷热分层](./11-columnar-log-engines.md)：深入解释第 3 章网关侧为什么要攒够 `8192` 条大块再写入 ClickHouse，否则高频小批次如何触发后台 `Too many parts` 合并雪崩。
- 📎 [OBS-12｜日志与链路｜分布式链路追踪与尾部采样：Head vs Tail Sampling 架构、按 TraceID 哈希汇聚与慢错请求 100% 留存算术](./12-distributed-tracing-sampling.md)：承接第 4 章 `loadbalancingexporter` 按 `TraceID` 一致性哈希汇聚后，如何在中心网关状态池内实现慢错链路 `100%` 留存与健康基线降采样。
- 📎 [OBS-22｜索引｜可观测性算术速查：七组公式、适用条件与复算脚本](./22-observability-arithmetic.md)：本文使用的 `collector_mem` 四级内存预算与 `wal_disk` 持久队列断连/排空公式速查及 `tools/arith.py` 参数说明。

## 参考文献

[1] OpenTelemetry Authors. OpenTelemetry Collector Documentation: Architecture & Components (Receivers, Processors, Exporters, Connectors) (2024) [https://opentelemetry.io/docs/collector/architecture/](https://opentelemetry.io/docs/collector/architecture/)

[2] OpenTelemetry Authors. OpenTelemetry Collector Deployment Patterns — Agent (DaemonSet) and Gateway (Deployment) Topologies (2024) [https://opentelemetry.io/docs/collector/deploy/](https://opentelemetry.io/docs/collector/deploy/)

[3] OpenTelemetry Authors. OpenTelemetry Collector Scaling, Sizing & Pipeline Fan-out Guidelines (2024) [https://opentelemetry.io/docs/collector/scaling/](https://opentelemetry.io/docs/collector/scaling/)

[4] OpenTelemetry Collector Authors. Memory Limiter Processor (`memorylimiterprocessor`) Design & Ordering Requirements (2024) [https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md)

[5] OpenTelemetry Collector Contrib Authors. Kubernetes Attributes Processor (`k8sattributesprocessor`) Node Filtering Guide (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/k8sattributesprocessor/README.md](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/k8sattributesprocessor/README.md)

[6] OpenTelemetry Collector Contrib Authors. Transform Processor & OpenTelemetry Transformation Language (`transformprocessor`) (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/transformprocessor/README.md](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/transformprocessor/README.md)

[7] Michael Knyszek & Go Team. A Guide to the Go Garbage Collector (`GOGC` and `GOMEMLIMIT` Soft Memory Limit, Go 1.19+) (2022) [https://tip.golang.org/doc/gc-guide](https://tip.golang.org/doc/gc-guide)

[8] Tejun Heo & Linux Kernel Authors. Control Group v2 (`cgroup-v2`) Memory Controller (`memory.max`, `memory.current`, OOM Killer) (2024) [https://docs.kernel.org/admin-guide/cgroup-v2.html](https://docs.kernel.org/admin-guide/cgroup-v2.html)

[9] OpenTelemetry Authors. OTLP Specification 1.12.0 — Failures, Throttling and Retryable Responses (2026) [https://opentelemetry.io/docs/specs/otlp/](https://opentelemetry.io/docs/specs/otlp/)

[10] OpenTelemetry Collector Authors. Batch Processor (`batchprocessor`) Configuration (`send_batch_size`, `send_batch_max_size`, `timeout`) (2024) [https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/batchprocessor/README.md](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/batchprocessor/README.md)

[11] Yann Collet & Murray Kucherawy. RFC 8878: Zstandard Compression and the `application/zstd` Media Type (IETF, 2021) [https://datatracker.ietf.org/doc/html/rfc8878](https://datatracker.ietf.org/doc/html/rfc8878)

[12] gRPC Go Authors. `google.golang.org/grpc` — `MaxRecvMsgSize` ServerOption (default 4 MB) [https://pkg.go.dev/google.golang.org/grpc](https://pkg.go.dev/google.golang.org/grpc)

[13] OpenTelemetry Collector Authors. Exporter Helper (`exporterhelper`) — Sending Queue, Persistent Storage, and Retry Backoff (2024) [https://github.com/open-telemetry/opentelemetry-collector/blob/main/exporter/exporterhelper/README.md](https://github.com/open-telemetry/opentelemetry-collector/blob/main/exporter/exporterhelper/README.md)

[14] OpenTelemetry Collector Contrib Authors. File Storage Extension (`filestorage`) — Persistent Write-Ahead Queue & Rebound Compaction (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/extension/storage/filestorage/README.md](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/extension/storage/filestorage/README.md)

[15] etcd / CoreOS Authors. `bbolt` — Embedded B+Tree Key/Value Database for Go (`mmap` & `fsync` Architecture) (2024) [https://github.com/etcd-io/bbolt](https://github.com/etcd-io/bbolt)

[16] William Morgan & Kubernetes Authors. gRPC Load Balancing on Kubernetes without Tears (HTTP/2 Multiplexing vs `ClusterIP`) (2018) [https://kubernetes.io/blog/2018/11/07/grpc-load-balancing-on-kubernetes-without-tears/](https://kubernetes.io/blog/2018/11/07/grpc-load-balancing-on-kubernetes-without-tears/)

[17] gRPC Go Authors. `google.golang.org/grpc/keepalive` — `ServerParameters` (`MaxConnectionAge`, `MaxConnectionAgeGrace`) (2024) [https://pkg.go.dev/google.golang.org/grpc/keepalive](https://pkg.go.dev/google.golang.org/grpc/keepalive)

[18] OpenTelemetry Collector Contrib Authors. Load Balancing Exporter (`loadbalancingexporter`) — Consistent Hashing Ring & Headless DNS Resolver (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/loadbalancingexporter/README.md](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/loadbalancingexporter/README.md)

[19] David Karger, Eric Lehman, Tom Leighton, Rina Panigrahy, Matthew Levine & Daniel Lewin. Consistent Hashing and Random Trees: Distributed Caching Protocols for Relieving Hot Spots on the World Wide Web. Proceedings of the 29th Annual ACM Symposium on Theory of Computing (STOC '97) (1997) [https://dl.acm.org/doi/10.1145/258533.258660](https://dl.acm.org/doi/10.1145/258533.258660)

[20] Marc Brooker. Exponential Backoff And Jitter (AWS Architecture Blog) (2015) [https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)

[21] Betsy Beyer, Chris Jones, Jennifer Petoff & Niall Richard Murphy. Site Reliability Engineering — Chapter 22: Addressing Cascading Failures (Retries, Backoff, Jitter & Load Shedding) (O'Reilly, 2016) [https://sre.google/sre-book/addressing-cascading-failures/](https://sre.google/sre-book/addressing-cascading-failures/)

[22] Matthew Prince. Post mortem on the Cloudflare Control Plane and Analytics Outage (Nov 4, 2023) [https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/](https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/)

[23] OpenTelemetry Authors. OpenTelemetry Collector Internal Telemetry & Troubleshooting (`:8888/metrics` Health Signals) (2024) [https://opentelemetry.io/docs/collector/internal-telemetry/](https://opentelemetry.io/docs/collector/internal-telemetry/)

---

上一篇：[OBS-02｜信号与采集｜OpenTelemetry 埋点与上下文传播：W3C TraceContext、异步跨线程断链、有界队列与零侵入自动注入](./02-otel-sdk-context.md) · [目录](./README.md) · 下一篇：[OBS-04｜信号与采集｜eBPF 零侵入遥测工程：Socket/uprobe 协议解析、RingBuf 吞吐边界、TLS 明文捕获与探针开销门禁](./04-ebpf-zero-code-telemetry.md)

# OBS-20｜AI 遥测与成本｜可观测性 FinOps 与价值治理：采集/跨区流量/存储全链路单价、零查询僵尸指标清退、动态降采样与 ROI 核算

> 🎯 **这篇文档解决什么问题**：全站微服务与 AI 推理集群接入可观测底座后，为什么月度遥测账单常膨胀至云基础设施总支出的 **`10%–30%`**，甚至酿成 2023 年 Coinbase 单年 **`$65M`** Datadog 账单的公开震荡？为什么把对象存储压到 **`$23/TB-mo`** 后，跨可用区（Cross-AZ）单向 **`$0.01/GB`**、往返 **`$0.02/GB`** 的未压缩网络传输费反而高达 S3 列存月租的 **`3.48x`–`6.96x`**？联查 `90 d` 看板、告警与查询审计日志更会发现，高达 **`60%–85%`** 的入库时间线是**零查询僵尸暗数据（Zero-Query Dark Data）**——从落盘到过期从未被人类或告警读取过一次。本文拆解五层单价算术，落地同可用区拓扑感知路由、边缘 ZSTD 攒批压缩、零查询暗数据清退、流式预聚合、燃烧率触发式 `10 min` 动态 `DEBUG` 升维，以及多租户配额归因与 MTTD/MTTR 安全护栏。
>
> 使用方式：拆解 **`10%–30%`** 观测税与 Coinbase **`$65M`** 账单结构读第 1 章；核算跨区流量倒挂（`tools/arith.py log_cost`）、落地 `PreferClose` 同 AZ 汇聚与边缘 ZSTD 读第 2 章；联查 `90 d` 审计日志清退 **`60%–85%`** 僵尸指标与流式预聚合读第 3 章；落地 OpAMP 燃烧率触发动态 `DEBUG` 读第 4 章；核算 ROI（`tools/arith.py obs_roi`）与巡检对照第 5–6 章 12 条量化 Runbook。

## 导读 · 先给结论

本篇收官**信噪比与单位成本**维度。云原生遥测体积增速天然呈乘数放大（微服务拆分裂变 Span × 滚动发布放大 Pod 基数 × 默认 SDK 暴露数十个分桶）。治理成本不能靠盲目缩短保留期，须顺着单价敏感度依次斩断四类损耗：

1. **观测税失控主因在热索引内存（`38%`）与跨区网络（`27%`），冷存储仅占 `12%`**：2023 年 Coinbase 单一商业 SaaS 年账单达 **`$65M`** [[1]](https://www.theregister.com/2023/05/05/datadog_65m_customer_coinbase/)，行业观测支出普遍占云底座 **`10%–30%`** [[12]](https://chronosphere.io/learn/cloud-native-observability-report/)。在云底座 **`$1,200,000`**、观测账单 **`$180,000`**（**`15.00%`** 税率）基准下，热内存与自定义指标溢价占 **`38%`**，跨 AZ 传输占 **`27%`**，S3 冷存仅占 **`12%`**。
2. **未压缩跨 AZ 传输费反超 S3 列存月租 `3x–5x`（实算 `3.48x`–`6.96x`）**：公有云跨 AZ 按出向 **`$0.01/GB`** + 入向 **`$0.01/GB`**（往返 **`$0.02/GB`**）计费 [[3]](https://aws.amazon.com/ec2/pricing/on-demand/#Data_Transfer_within_the_same_AWS_Region)。`10 TB/day` 留存 `30 d` 经 `8:1` ZSTD 存 S3（**`$23/TB-mo`** [[4]](https://aws.amazon.com/s3/pricing/)）月租仅 **`$862.50/mo`**，单向跨区裸传却达 **`$3,000.00/mo`**（**`3.48x`**），往返达 **`$6,000.00/mo`**（**`6.96x`**）。边缘攒满 **`4–8 MiB`**（**`8,192` 条/批**）压 `ZSTD(3)` 并配 `trafficDistribution: PreferClose` [[6]](https://kubernetes.io/docs/concepts/services-networking/service/#traffic-distribution) 直写 S3，跨区网络费归零（**`$0/mo`**）。
3. **`60%–85%` 序列 `90 d` 零查询，清退暗数据 + 流式预聚合压降 `250x` 基数**：联查看板、告警与 `90 d` `system.query_log` [[13]](https://grafana.com/docs/mimir/latest/manage/tools/mimirtool/#analyze) [[21]](https://clickhouse.com/docs/en/operations/system-tables/query_log) 可揪出 **`60%–85%`** 零查询序列 [[12]](https://chronosphere.io/learn/cloud-native-observability-report/)；网关按 `30 s` 窗口合并直方图分桶并剥离 `pod`/`container_id` [[16]](https://docs.victoriametrics.com/stream-aggregation/)，可将 **`500,000` 条**序列压至 **`2,000` 条**（**`250x`**）且 P99 零失真。
4. **稳态 `INFO` + 燃烧率触发 `10 min` `DEBUG`**：`99.5%` 稳态仅采 `INFO/WARN/ERROR` 与 `1%` 采样；当 `5m/1h` 错误预算燃烧率 **`> 14.4x`** [[19]](https://sre.google/workbook/alerting-on-slos/) 时，`3 s` 内经 OpAMP [[18]](https://opentelemetry.io/docs/specs/opamp/) 下发 **`TTL = 600 s`**（**`10 min`**）的 `DEBUG` 与 `100%` 采样覆写，到期强制回退。
5. **治理后观测税率从 `15.00%–25.00%` 压回 `5.85%–7.50%`**：复算 `tools/arith.py obs_roi`，清退 **`80%`** 僵尸数据叠加 **`25%`** 降采样后，常规集群从 **`$180,000/mo`** 降至 **`$70,200/mo`**（省 **`$109,800`**，税率 **`5.85%`**），重度集群从 **`$300,000/mo`** 降至 **`$90,000/mo`**（省 **`$210,000`**，税率 **`7.50%`**），配 FOCUS 1.0 分摊 [[2]](https://focus.finops.org/focus-specification/v1-0/) 严守 P1 **`MTTD ≤ 3 min`**。

---

## 第 1 章 · 可观测性税危机：为什么遥测账单会飙升至云支出的 `10%–30%`

单体架构时代监控开销不超过生产算力的 `1%–2%`。进入云原生微服务与万卡 AI 推理时代后，可观测月度账单常飙至云基础设施总支出的 **`10%–30%`** [[12]](https://chronosphere.io/learn/cloud-native-observability-report/)，形成沉重的**可观测性税（Observability Tax）**。

### 1.1 Coinbase `$65M` 账单震荡复盘与遥测体积的三重指数乘数

2023 年 5 月 Datadog 财报电话会披露，其最大加密货币客户推进内部遥测压缩与自建替代前，年化可观测支出高达 **`$65M`**（月均超 **`$5.4M/mo`**），公开报道确认该客户即 Coinbase [[1]](https://www.theregister.com/2023/05/05/datadog_65m_customer_coinbase/)。Uber [[11]](https://www.uber.com/blog/logging-cost-optimization/) 与 Cloudflare [[22]](https://blog.cloudflare.com/http-analytics-for-6m-requests-per-second-using-clickhouse/) 亦公开复盘过每年数千万美元的日志与高基数预算重负。业务请求仅涨 `2x` 而观测账单暴涨 `10x–20x`，源于生产侧叠加了**三重乘法放大器**：

1. **微服务扇出放大**：一次请求穿过 `15` 个微服务即裂变出 `15–40` 条访问日志、`30–80` 个 OTel Span 及成倍 Sidecar 双向网格指标。
2. **容器瞬态基数乘法（Cardinality & Churn）**：HPA 弹性与滚动发布令 `pod_name` 频繁更替。每条活跃序列在 TSDB Head 约占 **`3,072 B`** 常驻内存（见 `OBS-07`）；在商业 SaaS 中，传统直方图挂上 `pod`、`endpoint`、`status_code` 即裂变出数十万自定义时间线，按**每 `100` 条 `$5/mo`** 阶梯计费 [[5]](https://docs.datadoghq.com/account_management/billing/custom_metrics/)，单个 `500,000` 序列指标月标价即达 `$25,000/mo`。
3. **默认 SDK 全桶暴露与防御性打点堆积**：框架默认开启数十项运行时直方图，叠加历次排障遗留的临时 `DEBUG` 日志与高维标签，只增不减。

### 1.2 全链路五层单价解剖：为什么砍对象存储保留期救不了总账单

将 S3 保留期从 `30 d` 砍至 `7 d` 往往只能省下不足 `9%` 总账单，却严重阉割排障回溯窗口。必须按数据流向拆开五层真实成本权重（图 1）。

![跨区传输与高基数热内存合计吞噬超 65% 可观测月度账单](assets/20-observability-finops/fig-01.svg)

以月度云底座 $`C_{\text{infra}} = \$1{,}200{,}000/\text{mo}`$、观测总账单 $`C_{\text{obs}} = \$180{,}000/\text{mo}`$（观测税率 **`15.00%`**）为例，五层占比依次为：

1. **边缘探针层（占比 `8%`，`$14,400/mo`）**：SDK 序列化占业务宿主机 **`1%–3%` CPU**，DaemonSet 缓冲单节点预留 **`256 MiB`** 内存，eBPF `RingBuf` 内核采样门禁 **`< 1%` CPU**（见 `OBS-04`）。
2. **跨区网络层（占比 `27%`，`$48,600/mo`）**：同地域跨 AZ 按单向 **`$0.01/GB`**、往返 **`$0.02/GB`** 计费 [[3]](https://aws.amazon.com/ec2/pricing/on-demand/#Data_Transfer_within_the_same_AWS_Region)；经中心网关或跨区 Kafka 二次转发叠加至 **`$0.04/GB`**，裸流量费高达对象存储月租的 **`3x–5x`**。
3. **汇聚路由层（占比 `15%`，`$27,000/mo`）**：OTel 网关正则脱敏、Tail Sampling 按 `TraceID` 驻留内存 **`15 s`**（见 `OBS-12`），以及 **`3` 副本**跨区同步复制 Kafka 队列。
4. **热索引内存层（占比 `38%`，`$68,400/mo`）**：自建 TSDB 每活跃序列常驻约 **`3,072 B`** Head 内存，商业 SaaS 按每 **`100` 条 `$5/mo`** 溢价 [[5]](https://docs.datadoghq.com/account_management/billing/custom_metrics/)——其中 **`60%–85%`** 序列在 **`90 d`** 内零读取 [[12]](https://chronosphere.io/learn/cloud-native-observability-report/)。
5. **冷对象存储层（占比 `12%`，`$21,600/mo`）**：S3 标准桶单价仅 **`$23/TB-mo`** [[4]](https://aws.amazon.com/s3/pricing/)，经 **`8:1–12:1`** `ZSTD` 列式压实，**`30 d`** 到期整块零重写 I/O 淘汰（见 `OBS-11`）。

跨区网络（**`27%`**）与热索引内存（**`38%`**）合计吞噬 **`65%`** 预算：先在出网卡前消灭跨区裸字节，再在入库前拦截零查询高基数序列，才是成本手术的主航道。

---

## 第 2 章 · 跨可用区流量倒挂算术、同 AZ 拓扑路由与边缘 ZSTD 压缩

在公有云账单明细中，跨可用区数据传输费（`Regional Data Transfer - in/out/between EC2 AZs`）通常混杂在全局 EC2 网络科目下，不直接挂着 `observability` 标签。一旦通过 VPC Flow Logs 或 OTel 内部指标将其单独剥离，几乎所有多可用区集群都会发现一个惊人的价格倒挂：**把 `1 GB` 日志跨可用区搬运一趟付给云厂商的过路费，比把它在 S3 里存满整整一个月还要贵出数倍**。

### 2.1 为什么跨区网络费是 S3 存储费的 `3.48x–6.96x`（`tools/arith.py log_cost`）

按 AWS `us-east-1` 公开目录价 [[3]](https://aws.amazon.com/ec2/pricing/on-demand/#Data_Transfer_within_the_same_AWS_Region) [[4]](https://aws.amazon.com/s3/pricing/) 对照两项基础单价：
- **S3 标准存储单价**：**`$23/TB-mo`**（`$0.023/GB-mo`）；经 **`8:1`** ZSTD 列式压实后，存储 `1 GB` 原始日志满 `30 d` 仅需 $`\$0.023 / 8 = \$0.002875/\text{GB-mo}`$。
- **同地域跨可用区（Cross-AZ）传输单价**：发送 AZ 出向 **`$0.01/GB`** + 接收 AZ 入向 **`$0.01/GB`**，单跳往返总计 **`$0.02/GB`**；若经中心网关与跨区 Kafka 两跳转发则叠加至 **`$0.04/GB`**。而同 AZ 内互访及经由 **S3 Gateway VPC Endpoint** 读写同地域 S3 均为 **`$0/GB`** [[4]](https://aws.amazon.com/s3/pricing/)。

设日产未压缩遥测量为 $`V_{\text{day}}`$（`TB/day`，`1 TB = 1,000 GB`），留存天数为 $`D`$（`d`），压缩比为 $`R`$，对象存储月单价为 $`P_{\text{store}}`$（`$/TB-mo`），跨区单价为 $`P_{\text{az}}`$（`$/GB`）：

$$
S_{\text{col}} = \frac{V_{\text{day}} \cdot D}{R}, \qquad C_{\text{store}} = S_{\text{col}} \cdot P_{\text{store}}
$$

$$
C_{\text{net,raw}} = V_{\text{day}} \times 30 \times 1000 \times P_{\text{az}}, \qquad \frac{C_{\text{net,raw}}}{C_{\text{store}}} = \frac{30{,}000 \cdot R \cdot P_{\text{az}}}{D \cdot P_{\text{store}}}
$$

当 $`D = 30\text{ d}`$、$`P_{\text{store}} = \$23/\text{TB-mo}`$、$`R = 8`$ 时，按单向 **`$0.01/GB`** 计比值已达 $`2400 / 690 \approx \mathbf{3.48\text{x}}`$；按真实往返 **`$0.02/GB`** 计更达 **`6.96x`**！

![未压缩跨可用区传输费高达 S3 列存月租的 3.48 至 6.96 倍](assets/20-observability-finops/fig-02.svg)

调用 `tools/arith.py log_cost` 对 **`10 TB/day`**、留存 **`30 d`**（裸量 **`300 TB`**，**`8:1`** 落盘 **`37.50 TB`**，S3 **`$23/TB-mo`**）复算图 2 全部金额：

```bash
# 1. 双跳跨 AZ ($0.04/GB) + S3 未压缩裸存 (R=1, 300 TB)
$ python3 tools/arith.py log_cost 10 30 1 23 0.04
columnar 300.00 TB ($6,900.00/mo), raw cross-AZ $12,000.00/mo, ZSTD total $18,900.00/mo

# 2. 单跳双向跨 AZ ($0.02/GB) vs 边缘 8:1 ZSTD 压缩跨 AZ
$ python3 tools/arith.py log_cost 10 30 8 23 0.02
columnar 37.50 TB ($862.50/mo), raw cross-AZ $6,000.00/mo, ZSTD total $1,612.50/mo

# 3. 单向跨 AZ 口径 ($0.01/GB) + 8:1 ZSTD 列存
$ python3 tools/arith.py log_cost 10 30 8 23 0.01
columnar 37.50 TB ($862.50/mo), raw cross-AZ $3,000.00/mo, ZSTD total $1,237.50/mo

# 4. 同 AZ 拓扑汇聚 ($0/GB) + 8:1 ZSTD 经 S3 Gateway Endpoint 直写
$ python3 tools/arith.py log_cost 10 30 8 23 0.00
columnar 37.50 TB ($862.50/mo), raw cross-AZ $0.00/mo, ZSTD total $862.50/mo
```

图 2 五根柱条对应月度支出明细如下：
- **双跳跨 AZ 裸传（`$0.04/GB`）+ S3 裸存（`300 TB`）**：存储 **`$6,900.00`** + 双跳网络 **`$12,000.00`**，合计 **`$18,900.00/mo`**（`18,900 USD/mo` / `18900.0`）；
- **单跳双向跨 AZ 裸传（`$0.02/GB`）+ `8:1` 列存**：存储 **`$862.50`** + 双向跨区 **`$6,000.00`**（**`6.96x`**），合计 **`$6,862.50/mo`**（`6862.5 USD/mo`）；
- **单向跨 AZ 计费（`$0.01/GB`）+ `8:1` 列存**：存储 **`$862.50`** + 单向跨区 **`$3,000.00`**（**`3.48x`**），合计 **`$3,862.50/mo`**（`3862.5 USD/mo`）；
- **边缘 `8:1` ZSTD 压缩 + 双向跨 AZ（`$0.02/GB`）**：存储 **`$862.50`** + 压缩跨区 **`$750.00`**，压至 **`$1,612.50/mo`**（`1612.5 USD/mo`）；
- **同 AZ 拓扑汇聚 + `8:1` ZSTD 经网关端点写 S3**：跨区流量 **`$0`**，仅剩 S3 纯存储月租 **`$862.50/mo`**（`862.5 USD/mo`），削减 **`95.4%`**。

### 2.2 同可用区拓扑感知路由（Zone-Aware Ingestion）与 S3 直写架构

在对称 **`3` 个 AZ**（**`3-AZ`**）集群中，DaemonSet 调默认 `ClusterIP Service` 会被 `kube-proxy` 随机均分至全集群端点，仅 `33.3%` 留在本机房，高达 **`66.7%`** 流量跨 AZ 穿行！按日产 **`10 TB`**（月 `300,000 GB`）计，每月 `200,000 GB` 跨区：裸传（往返 **`$0.02/GB`**）白交 **`$4,000.00/mo`**；即便 `8:1` 压缩仍需 **`$500.00/mo`**。对无需按请求 ID 拼装的无状态信号，靠「同 AZ 汇聚 + S3 VPC 网关端点直写」即可将跨区流量归零至 **`0%`**（图 3）。

![同可用区拓扑路由配合 VPC 终端节点彻底归零跨区流量费](assets/20-observability-finops/fig-03.svg)

对照图 3 三种模式，按信号是否有状态分流：

1. **无状态信号（Logs / Metrics / Profiles）走模式 ③「同 AZ 汇聚直写 S3」**：用 `topologySpreadConstraints`（`maxSkew: 1`）[[7]](https://kubernetes.io/docs/concepts/scheduling-eviction/topology-spread-constraints/) 保证各 AZ 网关副本均等；Service 开启 **`trafficDistribution: PreferClose`** [[6]](https://kubernetes.io/docs/concepts/services-networking/service/#traffic-distribution)（只要本 AZ 存在 `Ready` 副本即 **`100%`** 本区闭合，本区全挂才溢出邻区）；列存成块后经 **S3 Gateway VPC Endpoint** 直写对象桶 [[4]](https://aws.amazon.com/s3/pricing/)，稳态跨区 **`0%`**、网络月费 **`$0/mo`**。
2. **有状态全局链路（Tail-Sampled Traces）走模式 ②「边缘压缩 + 哈希汇聚」**：尾部采样（`OBS-12`）按 `TraceID` 一致性哈希跨区汇聚（`66.7%` 跨区），前置 DaemonSet **`8:1`**（**`8x`**）ZSTD 压缩后，网络费从 **`$4,000.00/mo`** 降至 **`$500.00/mo`**。

以下为投产级同 AZ 网关 `Service` 与 `Deployment` 清单 [[6]](https://kubernetes.io/docs/concepts/services-networking/service/#traffic-distribution) [[7]](https://kubernetes.io/docs/concepts/scheduling-eviction/topology-spread-constraints/)：

```yaml
apiVersion: v1
kind: Service
metadata:
  name: otel-gateway-az-local
  namespace: observability
spec:
  type: ClusterIP
  # Kubernetes v1.31+ 推荐原语：稳态 100% 路由至同 AZ Ready Pod，本区全挂自动溢出邻区
  trafficDistribution: PreferClose
  selector:
    app.kubernetes.io/name: otel-gateway
  ports:
    - name: otlp-grpc
      port: 4317
      targetPort: 4317
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: otel-gateway
  namespace: observability
spec:
  replicas: 9  # 3 个 AZ 各分配 3 个副本，预留单区流量倾斜余量
  selector:
    matchLabels:
      app.kubernetes.io/name: otel-gateway
  template:
    metadata:
      labels:
        app.kubernetes.io/name: otel-gateway
    spec:
      topologySpreadConstraints:
        - maxSkew: 1
          topologyKey: topology.kubernetes.io/zone
          whenUnsatisfiable: DoNotSchedule
          labelSelector:
            matchLabels:
              app.kubernetes.io/name: otel-gateway
```

### 2.3 节点边缘四步预处理流水线：为什么必须「先攒满 4–8 MiB 再做 ZSTD」

线上常见反模式是在 Exporter 单加一行 `compression: zstd`，实测压缩比却仅 **`2x–3x`**，远逊于预期的 **`8:1`**。症结在于 **RFC 8878 Zstandard 滑动窗口机制** [[8]](https://datatracker.ietf.org/doc/html/rfc8878)：若批次仅几十 KiB，每次请求独立重置字典上下文，尚未积累重复 K8s 标签与日志模板即告结束。唯有在 OpenTelemetry Collector `v0.114`（`0.114`）边缘节点先滤除噪音、攒满 **`8,192` 条/批**（未压缩 **`4–8 MiB`**）再调 `ZSTD(3)`，才能喂饱滑动窗口（图 4）。

![节点边缘四步预处理在出网卡前削减 91.9% 传输字节](assets/20-observability-finops/fig-04.svg)

对照图 4 对 **`10.00 TB/day`** 原始遥测流的四步瘦身 [[8]](https://datatracker.ietf.org/doc/html/rfc8878) [[9]](https://opentelemetry.io/docs/collector/configuration/)：
1. **原始涌入（`10.00 TB/day`）**：容器 JSON 日志与全量指标混杂健康探针与冗余标签。
2. **探针与空键过滤（`6.50 TB/day`，`-35%`）**：丢弃状态码 **`200`** 的 `/healthz`、`/readyz` 日志（`>= 400` 异常探针 `100%` 放行），剥离空值键与 `process.command_line`。
3. **内存攒批对齐（`8,192` 条/批，`timeout: 5s`）**：聚合同节点共享标签记录凑满 **`4–8 MiB`**（`memory_limiter` 锁在 **`256 MiB`** 内）。
4. **边缘 `ZSTD(3)` 压缩（`0.81 TB/day`，总削减 `91.9%`）**：达成 **`8:1`** 压缩比（$`6.50 / 8 \approx 0.81\text{ TB/day}`$），单核吞吐 **`> 350 MB/s`**，宿主机 CPU 开销 **`< 2%`**。

宿主机 OTel DaemonSet 核心配置如下 [[9]](https://opentelemetry.io/docs/collector/configuration/) [[10]](https://opentelemetry.io/docs/collector/internal-telemetry/)：

```yaml
receivers:
  otlp:
    protocols:
      grpc:
        endpoint: 0.0.0.0:4317
        max_recv_msg_size_mib: 16

processors:
  memory_limiter:
    check_interval: 1s
    limit_mib: 256
    spike_limit_mib: 64

  # 第一刀：拦截 HTTP 200 健康检查噪音（保留 >=400 异常探针）
  filter/drop_health_noise:
    error_mode: ignore
    logs:
      log_record:
        - 'IsMatch(body, ".*GET /(healthz|readyz|livez|metrics).*") and attributes["http.response.status_code"] == 200'
    traces:
      span:
        - 'attributes["url.path"] == "/healthz" and status.code != STATUS_CODE_ERROR'

  # 第二刀：清理空值属性与高冗余进程长参数，降低序列化熵
  transform/trim_bloat:
    error_mode: ignore
    log_statements:
      - context: log
        statements:
          - delete_matching_keys(attributes, "^$")
          - delete_key(resource.attributes, "process.command_line")
          - truncate_all(attributes, 1024)

  # 第三刀：攒满 8,192 条（约 4–8 MiB）或 5 s 超时，喂饱 ZSTD 滑动字典窗口
  batch:
    send_batch_size: 8192
    send_batch_max_size: 16384
    timeout: 5s

exporters:
  otlp/az_local_gateway:
    endpoint: otel-gateway-az-local.observability.svc.cluster.local:4317
    tls:
      insecure: false
    # 第四刀：开启 ZSTD 压缩（Go OTLP exporter 默认对应 ZSTD SpeedDefault Level 3）
    compression: zstd
    sending_queue:
      enabled: true
      num_consumers: 4
      queue_size: 256

service:
  pipelines:
    logs:
      receivers: [otlp]
      processors: [memory_limiter, filter/drop_health_noise, transform/trim_bloat, batch]
      exporters: [otlp/az_local_gateway]
```

上线后，可通过对比 Collector 自监控指标 `rate(otelcol_receiver_accepted_log_records[5m])` 与底层容器网卡 `container_network_transmit_bytes_total`（以及云监控中跨 AZ EC2 流量曲线），实时核验出网字节缩减率是否稳定锚定在 **`85%–92%`** 区间 [[10]](https://opentelemetry.io/docs/collector/internal-telemetry/)。

## 第 3 章 · 数据效用审计、零查询僵尸指标清退与流式预聚合

解决跨区流量倒挂后，下一个吞噬 **`38%`** 预算的黑洞是**高基数热内存与自定义指标溢价**。破除「怕排障用到而不敢删」的囤积心理，必须靠确定性的**数据效用交叉审计**。

### 3.1 联查 `90 d` 查询审计日志：揪出 `60%–85%` 的零查询僵尸暗数据

遥测序列的唯一工程价值是被**告警/预聚合规则**、**战情看板**或**即席排障查询**读取。行业调研显示，未经治理集群中 **`60%–85%`** 的活跃时间线是**零查询暗数据（Zero-Query Dark Data）**——连续 **`90 d`** 内被人类和告警读取的总次数严格为 **`0`** [[12]](https://chronosphere.io/learn/cloud-native-observability-report/) [[14]](https://grafana.com/docs/grafana-cloud/cost-management-and-billing/reduce-costs/metrics-costs/control-metrics-usage-via-adaptive-metrics/)。构建审计流水线只需将写入侧目录与读取侧凭证做左外连接：

1. **写入侧基数目录**：调 `/api/v1/status/tsdb` [[15]](https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats) 或 VictoriaMetrics Cardinality Explorer [[16]](https://docs.victoriametrics.com/stream-aggregation/) 拉取指标活跃序列数；日志侧汇总 `system.parts_columns` 字节占比。
2. **静态消费者扫描**：用 `mimirtool analyze` [[13]](https://grafana.com/docs/mimir/latest/manage/tools/mimirtool/#analyze) 解析全部 Grafana 看板 JSON 与 Prometheus 规则 AST 引用指标。
3. **动态查询审计（`90 d`）**：开启 Query-Frontend 日志与 ClickHouse `system.query_log` [[21]](https://clickhouse.com/docs/en/operations/system-tables/query_log)，提取过去 **`90 d`** 所有即席探索查询命中的指标与列。

![联查 90 天查询审计日志揪出吞噬预算的 60%–85% 僵尸暗数据](assets/20-observability-finops/fig-05.svg)

按图 5 横轴「月度基数成本（`< 1%` 账单 vs `> 20%` 账单）」与纵轴「`90 d` 命中频次（`0` 次读取 vs 日均 `≥ 10` 次）」分象限施策：

- **黄金核心遥测（低成本 + 高频）**：RED 指标与 SLO 燃烧率，不足 **`5%`** 序列支撑 **`> 85%`** 核心告警，锁入白名单保持 **`15 s`** 高保真采样。
- **昂贵高价值遥测（高成本 + 高频）**：实例级直方图与慢链路，用流式预聚合压降 **`250x`** 序列，链路开 Tail Sampling 保慢错 **`100%`**。
- **低频长尾底座（低成本 + 低频）**：内核冷门计数器与合规日志，抓取放宽至 **`60 s`**（削减 **`75%`** 样本点），直写 S3 冷层留存 **`30–90 d`**。
- **零查询僵尸暗数据（高成本 + `90 d` `0` 次读取）**：占总序列 **`60%–85%`**，源于废弃实验、离职看板与 SDK 默认全桶 [[13]](https://grafana.com/docs/mimir/latest/manage/tools/mimirtool/#analyze) [[14]](https://grafana.com/docs/grafana-cloud/cost-management-and-billing/reduce-costs/metrics-costs/control-metrics-usage-via-adaptive-metrics/)。

以下 ClickHouse SQL 联查指标基数快照与 **`90 d`** 查询审计表定位头号僵尸指标 [[21]](https://clickhouse.com/docs/en/operations/system-tables/query_log)：

```sql
-- 联查指标基数快照表与过去 90 d PromQL 查询审计日志，定位高成本零查询僵尸指标
WITH ingested AS (
    SELECT
        metric_name,
        owning_team,
        max(active_series) AS active_series,
        round(max(active_series) * 3072 / pow(1024, 3), 3) AS est_head_gib
    FROM obs_audit.tsdb_metric_cardinality_daily
    WHERE snapshot_date = today()
    GROUP BY metric_name, owning_team
),
queried_90d AS (
    SELECT
        arrayJoin(extracted_metric_names) AS metric_name,
        countIf(query_source = 'alert_or_recording') AS rule_evals_90d,
        countIf(query_source IN ('grafana_dashboard', 'adhoc_explore')) AS human_queries_90d
    FROM obs_audit.promql_query_audit_log
    WHERE event_time >= now() - INTERVAL 90 DAY
    GROUP BY metric_name
)
SELECT
    i.metric_name,
    i.owning_team,
    i.active_series,
    i.est_head_gib,
    coalesce(q.rule_evals_90d, 0) AS rule_hits,
    coalesce(q.human_queries_90d, 0) AS human_hits
FROM ingested AS i
LEFT JOIN queried_90d AS q USING (metric_name)
WHERE rule_hits = 0 AND human_hits = 0 AND i.active_series >= 5000
ORDER BY i.active_series DESC
LIMIT 20;
```

**安全清退的「`14 d` 影子隔离（Shadow Quarantine）」规程**：查出零查询名单后绝不当天一刀删除，而是先给目标指标打上隔离路由标记（或在 Mimir / Adaptive Metrics 中挂入待淘汰观察池 **`14 d`** [[14]](https://grafana.com/docs/grafana-cloud/cost-management-and-billing/reduce-costs/metrics-costs/control-metrics-usage-via-adaptive-metrics/)），同步向 `owning_team` 发送自动工单。若 **`14 d`** 隔离观察期内依然保持 `0` 查询且无团队提交豁免申请，CI 流水线自动将该指标推送至节点边缘 Collector `filter` / `relabel_configs` 执行 `action: drop`，在源头释放热内存与 SaaS 配额。

### 3.2 流式预聚合（Streaming Pre-Aggregation）：剥离瞬态 Pod 标签压降 `250x` 序列

右上象限的头号成本杀手是挂载容器实例标签的直方图。设微服务运行 **`250` 个业务 Pod**，暴露 **`50` 桶**延迟直方图、**`20` 路由**与 **`2` 状态码**，用 `tools/arith.py cardinality` 复算：

```bash
$ python3 tools/arith.py cardinality 3072 250 50 20 2
active series 500,000, Head RAM 1464.8 MiB (1.431 GiB)
```

单一指标即裂变 **`500,000` 条**活跃序列、占 **`1.43 GiB`**（`1.431 GiB`）Head 内存；而 `99%` 的 SLO 查询第一步就是 `sum by (service, route, az, le)` 当场抹掉 `pod` 与 `container_id`！注意客户端预计算的 Summary 分位数不可跨实例相加（见 `OBS-01`），仅**原始分桶计数器**与同构 **DDSketch** [[17]](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf) 支持无损流式合并。

![流式预聚合剥离瞬态 Pod 标签将入库活跃时间线压缩 250 倍](assets/20-observability-finops/fig-06.svg)

如图 6 所示，在 TSDB Head 前部署流式预聚合器（如 `vmagent -streamAggr.config` [[16]](https://docs.victoriametrics.com/stream-aggregation/) 或 Grafana Adaptive Metrics [[14]](https://grafana.com/docs/grafana-cloud/cost-management-and-billing/reduce-costs/metrics-costs/control-metrics-usage-via-adaptive-metrics/)）：在 **`30 s`** 窗口内累加各 `le` 桶计数与 `_sum`/`_count`，随即通过 `action: drop` 拦截原始实例流，最终入库仅剩 $`50 \times 20 \times 2 = \mathbf{2{,}000\text{ 条}}`$ 序列，压缩 **`250` 倍**（**`250x`**）且服务级 P99 零失真：

```yaml
# 针对高基数 HTTP 直方图：每 30 s 聚合并剥离瞬态容器实例标签，丢弃原始输入流
- match: '{__name__=~"http_request_duration_seconds_(bucket|sum|count)"}'
  interval: 30s
  without: [pod, pod_name, instance, container_id, host_ip]
  outputs: [total_prometheus]
  drop_input: true
```

---

## 第 4 章 · 错误预算触发式动态降噪：稳态省钱与战时高保真兼得

生产环境若全局锁死 `INFO` 与 **`1%`** 采样，偶发故障时往往因缺失入参上下文而被迫重启复现、破坏现场；若全天候开 `DEBUG` 又会令吞吐暴增 `10x–30x` 烧穿预算。解法是将遥测详尽度改造为**受 SLO 错误预算燃烧率驱动的动态状态机（Dynamic Severity-Triggered Verbosity）**。

### 4.1 基于 OpAMP 与多窗口燃烧率的 `600 s`（`10 min`）靶向升维闭环

集群 **`99.5%`** 时间处于达标稳态，仅 **`0.5%`** 劣化窗口需要细粒度现场。通过 **OpenTelemetry OpAMP v1.0** 双向控制协议 [[18]](https://opentelemetry.io/docs/specs/opamp/) 联动 Google SRE 多窗口燃烧率告警 [[19]](https://sre.google/workbook/alerting-on-slos/)，可在秒级内自动升降维（图 7）。

![SLO 燃烧率越界 3 秒内自动拉起 10 分钟 DEBUG 详细遥测](assets/20-observability-finops/fig-07.svg)

对照图 7 三阶段时序：
1. **稳态低噪巡航（`99.5%` 时间）**：仅输出 `INFO`/`WARN`/`ERROR` 日志与 **`1%`** 基准采样 Span。
2. **战时靶向升维（`3 s` 响应）**：当 `checkout` 的 **`5m/1h`** 燃烧率 **`> 14.4x`** [[19]](https://sre.google/workbook/alerting-on-slos/)，Prometheus 触发 OpAMP Server 下发覆写包，**`3 s` 内**无需重启热切换目标服务至 `DEBUG` 并开启 **`100%`** 链路采样，第一时间留存完整入参与锁等待现场。
3. **硬租约强制回退（`TTL = 600 s` / `10 min`）**：覆写指令绑定不可绕过的 **`TTL = 600 s`**（**`10 min`**）本地倒计时与 **`50 MB/s`** 突发限速器；租约到期自动退回 `INFO` 稳态，彻底杜绝人工忘关烧穿预算。

OpAMP 动态租约覆写策略示意如下 [[18]](https://opentelemetry.io/docs/specs/opamp/)：

```yaml
# OpAMP Server 下发至目标服务组 (service.name="checkout", zone="use1-az2") 的动态覆写配置
opamp_remote_config_override:
  policy_id: "burnrate-spike-checkout-20261203"
  trigger_metric: "slo:burn_rate_5m_1h > 14.4"
  # 核心安全锁 1：硬租约 600 s (10 min)，Agent 本地计时到期无条件回滚至 INFO + 1%
  lease_ttl_seconds: 600
  target_scope:
    service.name: "checkout"
    cloud.availability_zone: "use1-az2"
  overrides:
    log_min_severity: "DEBUG"
    trace_sampling_percentage: 100.0
    # 核心安全锁 2：战时单服务日志突发字节硬上限 50 MB/s，防 DEBUG 洪水反噬网卡与存储
    max_egress_mib_per_sec: 50
```

对于不支持运行期热改日志级别的遗留二进制程序，还有一种零侵入的内核态替代方案：让应用程序将最近 `30 s` 的 `DEBUG` 日志写入本机固定大小（如 `64 MiB`）的内存环形缓冲区（In-Memory Ring Buffer）覆写循环、平时一字节都不落盘；仅当同进程捕获未处理异常、`ERROR` 日志或收到 OpAMP 信号时，一次性把前 `30 s` 环形缓冲快照冲刷出网，同样能以近乎为零的稳态成本拿回事故发生前一刻的完整黑匣子现场。

---

## 第 5 章 · 全链路治理 ROI 复算、部门级 Chargeback 归因与 MTTD 护栏

将前四章的跨区拓扑归零、零查询暗数据清退、流式预聚合与动态降采样串联起来后，平台团队需要向技术管理层与财务部门交付一套经得起审计的**投入产出比（ROI）核算方程**，并通过多租户配额与成本分摊机制防止治理成果在半年后反弹。

### 5.1 五阶段治理 ROI 核算模型（`tools/arith.py obs_roi`）

设企业月度生产云基础设施总账单为 $`C_{\text{infra}}`$，治理前可观测性月度总账单为 $`C_{\text{obs}}`$，审计测得的零查询僵尸遥测占比为 $`z`$（`0%–100%`），经 `14 d` 影子隔离后实际安全清退的覆盖比例为 $`c_{\text{drop}}`$（通常取 **`80%`**，预留 `20%` 低频合规与季节性缓冲），对剩余存活遥测实施边缘预聚合、周期放宽与稳态动态降采样带来的二次节省比例为 $`s_{\text{down}}`$（通常为 **`25%`**）。

初始可观测税率 $`T_0`$、零查询僵尸月度纯浪费额 $`W_{\text{zombie}}`$、两步叠加月度总节省额 $`S_{\text{total}}`$ 与治理后新观测税率 $`T_{\text{new}}`$ 满足以下闭式关系：

$$
T_0 = \frac{C_{\text{obs}}}{C_{\text{infra}}} \times 100\%, \qquad W_{\text{zombie}} = C_{\text{obs}} \cdot z
$$

$$
S_{\text{drop}} = W_{\text{zombie}} \cdot c_{\text{drop}}, \qquad S_{\text{total}} = S_{\text{drop}} + \bigl(C_{\text{obs}} - S_{\text{drop}}\bigr) \cdot s_{\text{down}}, \qquad T_{\text{new}} = \frac{C_{\text{obs}} - S_{\text{total}}}{C_{\text{infra}}} \times 100\%
$$

![清退僵尸序列叠加动态降采样将观测税率从 15%–25% 压至 5.85%–7.50%](assets/20-observability-finops/fig-08.svg)

调用 `tools/arith.py obs_roi` 对月度云底座 **`$1,200,000`** 下的两类典型集群——**常规集群**（初始观测月费 **`$180,000`** 即 **`15.00%`** 税率，僵尸率 **`60%`**）与**重度失控集群**（初始观测月费 **`$300,000`** 即 **`25.00%`** 税率，僵尸率 **`75%`**）——在 **`80%`** 清退覆盖率与 **`25%`** 降采样率下复算图 8 完整压降轨迹：

```bash
# 场景 A：常规集群 ($1.2M 云底座，$180k 观测月账单，60% 零查询僵尸，清退 80%，降采样再省 25%)
$ python3 tools/arith.py obs_roi 1200000 180000 60 80 25
obs tax 15.00%, zombie waste $108,000/mo, saved $109,800/mo -> new share 5.85%

# 场景 B：重度集群 ($1.2M 云底座，$300k 观测月账单，75% 零查询僵尸，清退 80%，降采样再省 25%)
$ python3 tools/arith.py obs_roi 1200000 300000 75 80 25
obs tax 25.00%, zombie waste $225,000/mo, saved $210,000/mo -> new share 7.50%
```

逐阶段核对图 8 两条曲线上的里程碑数据：
- **常规集群（`$180k -> $70.2k/mo`）**：`P0` 裸跑税率 **`15.0%`**（零查询浪费达 **`$108,000/mo`**）→ `P1` 清退半数僵尸降至 **`10.5%`**（`$126,000/mo`）→ `P2` 清退 **`80%`** 僵尸降至 **`7.8%`**（`$93,600/mo`）→ `P3` 叠加 **`15%`** 降采样降至 **`6.63%`**（`$79,560/mo`）→ `P4` 完成 **`25%`** 全量降采样与同区压缩后，月省 **`$109,800`**（年化节省 **`$1,317,600/yr`**！），月账单收敛至 **`$70,200/mo`**，观测税率稳稳落回 **`5.85%`** 的行业健康黄金带（**`4%–8%`**）。
- **重度集群（`$300k -> $90.0k/mo`）**：`P0` 裸跑税率高达 **`25.0%`**（零查询浪费 **`$225,000/mo`**）→ 经 `P1`（**`17.5%`**）、`P2`（**`10.0%`**）、`P3`（**`8.5%`**）至 `P4` 收官，月度净省 **`$210,000`**（年化节省 **`$2,520,000/yr`**），月账单降至 **`$90.0k/mo`**（`$90,000/mo`），观测税率压回 **`7.5%`**（**`7.50%`**）。

### 5.2 公地悲剧根治：FOCUS 1.0 成本归因、多租户硬配额与 MTTD 安全护栏

把可观测底座当成平台买单的免费公共池必然诱发**公地悲剧**。长效治理须遵循 **FinOps Foundation FOCUS 1.0** 规范 [[2]](https://focus.finops.org/focus-specification/v1-0/)，按 `team`、`service.name` 标签将用量折算为部门级 **Showback（透明账单公示）** 与 **Chargeback（超额结算）**，联动存储网关四级配额与 **MTTD/MTTR 安全护栏** [[20]](https://grafana.com/docs/mimir/latest/configure/configure-enga-limits/)（图 9）。

![多租户遥测配额四级水位、自动降级动作与 MTTD/MTTR 安全护栏](assets/20-observability-finops/fig-09.svg)

对照图 9 四级门禁：
1. **绿区（观测税 `4%–8%` 且配额 `< 70%`）**：全量放行，月度发送 Showback 公示，持续核验 **P1 事故 `MTTD ≤ 3 min`**。
2. **黄区（配额 `70%–90%` 或周增 `> 20%`）**：自动推送 **`Top-10`** 僵尸序列工单限 **`7 d`** 内认领，同时将告警与 SLO 绑定序列锁入白名单。
3. **橙区（配额 `90%–100%` 或税率 `> 12%`）**：网关自动折叠 `DEBUG` 并按 **`10%`** 抽样，超基线用量计入部门 **Chargeback**，强制保底 `ERROR` 日志与慢链路 **`100%`** 入库。
4. **红区（超配额 `> 100%`，如单租户 `500k` 序列墙 [[20]](https://grafana.com/docs/mimir/latest/configure/configure-enga-limits/)）**：对新增未知序列返回 **`HTTP 429`** 拒写并冻结非核心扩容直至清退，独立高优通道确保预聚合黄金指标永不断流。

---

## 第 6 章 · Runbook：可观测性 FinOps 审计与降本止血 12 条量化检查表

在启动月度成本治理或排查云账单异常飙升时，SRE 与 FinOps 工程师按以下 **12 条**量化门禁自顶向下逐项核验：

- [ ] **1. 核算全集群「可观测税率」基线**：汇总可观测计算、内存、S3 存储、跨 AZ 流量与商业 SaaS 月账单除以生产云总支出（运行 `tools/arith.py obs_roi`）。**判据**：健康区间为 **`4%–8%`**；突破 **`10%`** 立项治理，突破 **`15%`** 启动橙区配额冻结。
- [ ] **2. 对账跨可用区（Cross-AZ）遥测流量倒挂倍率**：对比 EC2 跨 AZ 流量费与 S3 对象存储月租（运行 `tools/arith.py log_cost`）。**判据**：若跨区网络费超过 S3 月租 **`1.0x`**（常见失控态达 **`3.48x–6.96x`**），立即排查未压缩跨区转发与多跳 Kafka 复制。
- [ ] **3. 开启无状态遥测同 AZ 拓扑感知路由**：核查 OTel Gateway / Ingester 的 K8s `Service` 与 `Deployment` 清单。**判据**：强制配置 `trafficDistribution: PreferClose` [[6]](https://kubernetes.io/docs/concepts/services-networking/service/#traffic-distribution) 与跨区 `topologySpreadConstraints`（`maxSkew: 1`），稳态跨区流量占比压至 **`< 5%`**（理想 **`0%`**）。
- [ ] **4. 挂载同地域 S3 Gateway VPC Endpoint 直写通道**：审计各 AZ 写入节点访问对象存储的路由表。**判据**：`100%` 对象块 `PUT`/`GET` 流量命中免费 Gateway VPC Endpoint（**`$0/GB`** [[4]](https://aws.amazon.com/s3/pricing/)），严禁绕行 NAT Gateway（`$0.045/GB`）或跨区代理。
- [ ] **5. 核验节点 DaemonSet 边缘攒批与 `ZSTD(3)` 压缩比**：检查 `batch` 处理器与 Exporter 指标 `otelcol_exporter_sent_*` 对比网卡出向字节。**判据**：`send_batch_size ≥ 8192`（单批未压缩 **`4–8 MiB`**、`timeout: 5s`）且 `compression: zstd`，端到端日志字节压缩比 **`≥ 8:1`**，DaemonSet CPU 开销 **`< 2%`**。
- [ ] **6. 在宿主机边缘拦截成功态健康检查噪音**：检查 DaemonSet `filter` 规则。**判据**：状态码 **`200`** 的 `/healthz`、`/readyz`、`/livez`、`/metrics` 访问日志与探测 Span 在本机 **`100%` 丢弃**，同时确保状态码 **`≥ 400`** 的失败探测 `100%` 放行。
- [ ] **7. 自动化执行 `90 d` 零查询暗数据左外连接审计**：每月初联查 `/api/v1/status/tsdb`、`mimirtool analyze` [[13]](https://grafana.com/docs/mimir/latest/manage/tools/mimirtool/#analyze) 与 `90 d` 查询审计表。**判据**：将全站 `90 d` 零读取活跃序列占比从 **`60%–85%`** 持续压降至 **`< 15%`**。
- [ ] **8. 严格执行僵尸指标清退前 `14 d` 影子隔离期**：核查待下线指标清理流水线。**判据**：非紧急止血场景下，所有零查询候选指标必须先挂入 **`14 d`** 隔离观察池并通知所属团队，确认 `0` 告警关联与 `0` 人工申诉后方可在边缘 `drop`。
- [ ] **9. 对高基数实例级直方图启用 `30 s` 流式预聚合**：扫描单指标名活跃序列 **`> 20,000`** 的直方图。**判据**：在 `vmagent` 或网关层按服务与可用区合并 `le` 分桶并剥离 `pod`/`container_id`（`drop_input: true`），单指标序列缩减 **`≥ 50x–250x`**。
- [ ] **10. 部署燃烧率触发式动态 `DEBUG` 与 `600 s` 硬租约回退**：演练 OpAMP 动态日志升维链路 [[18]](https://opentelemetry.io/docs/specs/opamp/)。**判据**：稳态禁开全量 `DEBUG`；当 `5m/1h` 燃烧率 **`> 14.4x`** 时 **`≤ 3 s`** 自动切入 `DEBUG`（限速 **`≤ 50 MB/s`**），且 **`TTL = 600 s`** 到期后 `100%` 自动回退至 `INFO`。
- [ ] **11. 锁死多租户活跃序列硬配额与强制归因标签**：检查 Mimir / VictoriaMetrics / ClickHouse 租户限流参数 [[20]](https://grafana.com/docs/mimir/latest/configure/configure-enga-limits/)。**判据**：缺失 `team` 或 `service.name` 归因标签的遥测在测试环境直接拒收，生产环境按租户锁定 `max_global_series_per_user`（如 **`500,000`**）防单点爆炸。
- [ ] **12. 复盘治理前后的 MTTD / MTTR 与告警盲区安全护栏**：每次批量清退或降采样变更后对比 `30 d` 事故响应统计。**判据**：核心 SLO 与告警绑定序列 **`100%` 在豁免白名单内**，P1 事故 **`MTTD ≤ 3 min`** 且无任何一起因误删黄金指标导致的监控失明。

## 延伸阅读

- 📎 [OBS-03｜信号与采集｜采集网关流水线与背压控制：OTel Collector 批处理、memory_limiter 防 OOM、本地磁盘队列与一致性路由](./03-collector-pipeline-backpressure.md)：节点边缘攒满 `8,192` 条批次时，如何配合 `memory_limiter` 锁死 `256 MiB` 内存防溢出。
- 📎 [OBS-07｜时序与高基数｜高基数内存爆炸与限流护栏：动态标签乘法放大、Series Churn 序列抖动、Relabel 拦截与多租户配额](./07-cardinality-explosion.md)：深入理解每条活跃时间线 `3,072 B` 常驻内存开销与 Relabel 拦截语法。
- 📎 [OBS-09｜时序与高基数｜时序查询算术与慢查询治理：rate/increase 窗口盲区、子查询扫描放大、Recording Rule 分层与规则评估延迟](./09-promql-recording-burnrate.md)：动态 `DEBUG` 触发器所依赖的 `5m/1h` 多窗口 `14.4x` 错误预算燃烧率推导。
- 📎 [OBS-11｜日志与链路｜从倒排索引到列式日志引擎：Elasticsearch 段内存膨胀、ClickHouse/Loki 稀疏索引、Bloom Filter 与冷热分层](./11-columnar-log-engines.md)：存储层 `8:1–15:1` 列式 ZSTD 压缩与 `3 d` NVMe + `30 d` S3 冷热分层落地细节。
- 📎 [OBS-12｜日志与链路｜分布式链路追踪与尾部采样：Head vs Tail Sampling 架构、按 TraceID 哈希汇聚与慢错请求 100% 留存算术](./12-distributed-tracing-sampling.md)：图 3 模式 ② 中按 `TraceID` 一致性哈希跨区汇聚与慢错链路 `100%` 保底算术。

## 参考文献

[1] Simon Sharwood. Datadog's `$65M` Customer Revealed as Coinbase (2023) [https://www.theregister.com/2023/05/05/datadog_65m_customer_coinbase/](https://www.theregister.com/2023/05/05/datadog_65m_customer_coinbase/)

[2] FinOps Foundation. FOCUS Specification v1.0 (2024) [https://focus.finops.org/focus-specification/v1-0/](https://focus.finops.org/focus-specification/v1-0/)

[3] AWS. EC2 On-Demand Intra-Region Data Transfer Pricing (`$0.01/GB` Egress & `$0.01/GB` Ingress) (2024) [https://aws.amazon.com/ec2/pricing/on-demand/#Data_Transfer_within_the_same_AWS_Region](https://aws.amazon.com/ec2/pricing/on-demand/#Data_Transfer_within_the_same_AWS_Region)

[4] AWS. Amazon S3 Pricing & Gateway VPC Endpoints (`$0/GB`) (2024) [https://aws.amazon.com/s3/pricing/](https://aws.amazon.com/s3/pricing/)

[5] Datadog. Custom Metrics Billing & Cardinality Model (2024) [https://docs.datadoghq.com/account_management/billing/custom_metrics/](https://docs.datadoghq.com/account_management/billing/custom_metrics/)

[6] Kubernetes SIG Network. Service `trafficDistribution: PreferClose` (KEP-4444) (2024) [https://kubernetes.io/docs/concepts/services-networking/service/#traffic-distribution](https://kubernetes.io/docs/concepts/services-networking/service/#traffic-distribution)

[7] Kubernetes Authors. Pod `topologySpreadConstraints` (2024) [https://kubernetes.io/docs/concepts/scheduling-eviction/topology-spread-constraints/](https://kubernetes.io/docs/concepts/scheduling-eviction/topology-spread-constraints/)

[8] Yann Collet & Murray Kucherawy. RFC 8878: Zstandard Compression (2021) [https://datatracker.ietf.org/doc/html/rfc8878](https://datatracker.ietf.org/doc/html/rfc8878)

[9] OpenTelemetry Authors. Collector Batch, Filter & ZSTD Configuration (2024) [https://opentelemetry.io/docs/collector/configuration/](https://opentelemetry.io/docs/collector/configuration/)

[10] OpenTelemetry Authors. Collector Internal Telemetry Metrics (2024) [https://opentelemetry.io/docs/collector/internal-telemetry/](https://opentelemetry.io/docs/collector/internal-telemetry/)

[11] Uber Engineering. Logging Cost Optimization at Scale (2023) [https://www.uber.com/blog/logging-cost-optimization/](https://www.uber.com/blog/logging-cost-optimization/)

[12] Chronosphere. Cloud Native Observability Report (2023) [https://chronosphere.io/learn/cloud-native-observability-report/](https://chronosphere.io/learn/cloud-native-observability-report/)

[13] Grafana Labs. Mimirtool Analyze Unused Metrics Guide (2024) [https://grafana.com/docs/mimir/latest/manage/tools/mimirtool/#analyze](https://grafana.com/docs/mimir/latest/manage/tools/mimirtool/#analyze)

[14] Grafana Labs. Grafana Adaptive Metrics Cardinality Aggregation (2024) [https://grafana.com/docs/grafana-cloud/cost-management-and-billing/reduce-costs/metrics-costs/control-metrics-usage-via-adaptive-metrics/](https://grafana.com/docs/grafana-cloud/cost-management-and-billing/reduce-costs/metrics-costs/control-metrics-usage-via-adaptive-metrics/)

[15] Prometheus Authors. HTTP API TSDB Stats (`/api/v1/status/tsdb`) (2024) [https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats](https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats)

[16] VictoriaMetrics Authors. Streaming Aggregation (`-streamAggr.config`) (2024) [https://docs.victoriametrics.com/stream-aggregation/](https://docs.victoriametrics.com/stream-aggregation/)

[17] Charles Masson et al. DDSketch: Mergeable Quantile Sketch. PVLDB 12(12) (2019) [https://www.vldb.org/pvldb/vol12/p2195-masson.pdf](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf)

[18] OpenTelemetry Authors. OpAMP Specification v1.0 (2024) [https://opentelemetry.io/docs/specs/opamp/](https://opentelemetry.io/docs/specs/opamp/)

[19] Betsy Beyer et al. The Site Reliability Workbook — Ch. 5 Alerting on SLOs (2018) [https://sre.google/workbook/alerting-on-slos/](https://sre.google/workbook/alerting-on-slos/)

[20] Grafana Labs. Mimir Multi-Tenant Limits Configuration (2024) [https://grafana.com/docs/mimir/latest/configure/configure-enga-limits/](https://grafana.com/docs/mimir/latest/configure/configure-enga-limits/)

[21] ClickHouse Authors. System Table `system.query_log` Reference (2024) [https://clickhouse.com/docs/en/operations/system-tables/query_log](https://clickhouse.com/docs/en/operations/system-tables/query_log)

[22] Cloudflare Engineering. HTTP Analytics for 6M RPS Using ClickHouse (2022) [https://blog.cloudflare.com/http-analytics-for-6m-requests-per-second-using-clickhouse/](https://blog.cloudflare.com/http-analytics-for-6m-requests-per-second-using-clickhouse/)

---

上一篇：[OBS-19｜AI 遥测与成本｜大模型推理与 Agent 链路可观测：流式 TTFT/TPOT 口径、KV Cache 命中遥测、GenAI 语义约定与长链路成本归因](./19-llm-inference-agent-tracing.md) · [目录](./README.md) · 下一篇：[OBS-21｜索引｜可观测性排障 Runbook 总表与公开监控失明案例库](./21-observability-runbook-index.md)

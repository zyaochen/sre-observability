# OBS-02｜信号与采集｜OpenTelemetry 埋点与上下文传播：W3C TraceContext、异步跨线程断链、有界队列与零侵入自动注入

> **一句话**：接入分布式链路追踪后最致命的三类生产事故，分别是「公共中间件库强绑 SDK 实现引发类冲突与空跑分配开销」、「`2048 B` W3C `baggage` 经 `50` 倍微服务扇出吃掉 `1024.0 MB/s` 集群带宽或向公网 SaaS 泄露租户 PII」，以及「异步线程池与消息队列批量消费丢失上下文导致全站碎成单节点孤儿 Span，甚至同步导出在 Collector 抖动时反向卡死业务线程」。
>
> 🎯 **这篇文档解决什么问题**：排查线上慢请求时，SRE 常看到网关层只有一根孤立的根 Span，下游数十次异步 RPC 和 Kafka 消费各自顶着新 `TraceID` 散落成碎片；或者刚给 Kubernetes 集群打上 OpenTelemetry Operator 自动注入注解，Java Pod 就在发布期被 `livenessProbe` 成批强杀重启，Go 服务开启符号剥离后探针瞬间失明。本篇从 API 与 SDK 物理分离契约出发，拆解 W3C `traceparent`（`55 B`）与 `baggage` 边界，对比 Java、Go、Python、Node.js 异步上下文槽位与 Kafka 批量扇入 `Span Links` 建模，核算 `BatchSpanProcessor` 有界队列防反压算术，并给出 K8s 零侵入注入护栏。
>
> 使用方式：第 1 章厘清公共库只引 `opentelemetry-api` 零开销空操作接口的依赖铁律；第 2 章解析 W3C TraceContext 四段编码、Baggage 扇出放大算例与出向白名单剥离；第 3 章定位四类运行时跨线程断链与消息队列 `Span Links` 建模；第 4 章拆解 `BatchSpanProcessor` 非阻塞满载丢弃算术；第 5 章剖析 K8s Operator 自动注入开销与故障复盘；线上排障请直接翻第 6 章 12 条 Runbook。文中公开数据核对于 2026 年 12 月。

## 导读 · 先给结论

- **公共库与中间件严禁依赖 `opentelemetry-sdk`，唯有进程 `main` 入口有权装配导出流水线**。OpenTelemetry 规范 v1.38 将 API 与 SDK 拆为物理独立的包 [[2]](https://opentelemetry.io/docs/specs/otel/overview/) [[4]](https://opentelemetry.io/docs/specs/otel/library-guidelines/)。宿主未注册 SDK 时，API 默认返回无状态 No-op 单例，单次 `startSpan()` 做到 `0` 堆分配、耗时 `<5 ns` [[3]](https://opentelemetry.io/docs/specs/otel/trace/api/)；底层库私引 SDK 则会引爆 gRPC/Protobuf 传递依赖冲突。
- **W3C `traceparent` 用定长 `55 B` 贯通异构栈，而未裁剪 `baggage` 会在扇出链路上引发带宽爆炸与跨境隐私泄露**。`traceparent` 固定编码为 `55` 字节 ASCII [[6]](https://www.w3.org/TR/trace-context-1/)，而 `baggage` 默认沿每跳下游请求全量复制 [[8]](https://www.w3.org/TR/baggage/)。入口 `10,000 QPS`、扇出 $`F = 50`$ 时，`55 B` `traceparent` 仅占 `27.5 MB/s`，`2048 B` `baggage` 却吞掉 `1024.0 MB/s`（越过 `8 KiB` 即触发 Nginx `400` 或 Envoy `431` 拒收 [[10]](https://nginx.org/en/docs/http/ngx_http_core_module.html#large_client_header_buffers) [[11]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_conn_man/headers)）；出向客户端未配信任域白名单时，还会把 `baggage` 里的 `uid` 与租户标签明文发往第三方 SaaS [[8]](https://www.w3.org/TR/baggage/)。
- **链路碎成「孤儿 Span」源于隐式槽位无法自动跨越线程池、脱离协程与批量扇入边界**。Java 裸 `ExecutorService` 丢弃 `ThreadLocal` 生成新根 [[13]](https://opentelemetry.io/docs/languages/java/instrumentation/)；Go 误传 `context.Background()` 当场断链 [[14]](https://pkg.go.dev/context)；Kafka 一次拉取 `100` 条消息时若强绑第 `1` 条做 `Parent` 会丢弃其余 `99` 条父链，必须新建消费根并用 `Span Links`（默认上限 `128` 条）双向关联 [[17]](https://opentelemetry.io/docs/specs/semconv/messaging/messaging-spans/)。
- **SDK 严守「宁丢遥测、不堵业务」底线，生产严禁挂载 `SimpleSpanProcessor`**。`BatchSpanProcessor` 维护默认 $`Q = 2048`$ 槽有界环形队列，业务线程 `span.end()` 仅做 `<100 ns` CAS 入队；满槽立即非阻塞丢弃并将 `dropped` 计数 `+1`，后台单线程 `30000 ms` 导出超时绝不传染业务线程 [[18]](https://opentelemetry.io/docs/specs/otel/trace/sdk/) [[23]](https://opentelemetry.io/docs/specs/otel/error-handling/)。
- **K8s 自动注入必须按语言精算冷启动、内存余量与符号表约束**。Operator v0.113 注入 `60 MiB` JVM `javaagent` 会令冷启动延长 `+3.5 s`～`+8.0 s`、内存净增 `+120`～`+250 MiB` [[20]](https://opentelemetry.io/docs/kubernetes/operator/automatic/)；Python/Node 预加载在 Alpine `musl` 上易触发 C 库冲突；Go eBPF 伴生探针启动仅增 `+0.2 s`～`+0.6 s`，但二进制一旦用 `-ldflags="-s -w"` 剥离符号表即刻失明 [[21]](https://opentelemetry.io/docs/zero-code/go/)。

本文把全书四个维度落到应用进程采集现场：**信号保真与口径**守护 W3C 传播、跨线程上下文与批量消费 `Span Links` 完整性；**采集背压与隔离**靠 No-op 契约、`BatchSpanProcessor` 非阻塞有界队列与注入资源门禁锁死爆炸半径；**高基数与存储引擎**从源头约束单 Span 属性上限（默认 `128` 个）；**信噪比与单位成本**拦截膨胀 `baggage` 扇出带宽与无效空转 Span。

![公共库只绑零开销 API，仅主入口挂载 SDK 导出](assets/02-otel-sdk-context/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制与关键参数 | 首选核查手段 |
|---|---|---|---|
| 第 1 章 · API 与 SDK 分离 | 公共库引 `opentelemetry-sdk` 为何引发依赖冲突与空跑损耗？ | No-op 单例、`<5 ns` 空调用、`TracerProvider` 装配 | `mvn dependency:tree`、`go list` |
| 第 2 章 · W3C 传播与 Baggage | `55 B` `traceparent` 怎么编解码？`baggage` 为何打爆带宽泄密？ | `00-traceid-parentid-flags`、`≤32` `tracestate`、白名单 | `tcpdump` 抓头、网关 `431` 计数 |
| 第 3 章 · 异步断链与 Links | 线程池和 Kafka 消费端为何频繁冒出无父节点的孤儿 Span？ | `ThreadLocal` 快照、`WithoutCancel`、`Span Links` | 孤儿根占比查询、`Context.wrap` |
| 第 4 章 · 有界队列防反压 | OTel Collector 挂死时，业务接口 P99 会不会被拖垮？ | `BatchSpanProcessor`、`2048` 槽、满载丢弃 | `otel_sdk_processor_span_dropped` |
| 第 5–6 章 · 自动注入与清单 | K8s 自动注入后为何 Pod 重启或 Go 探针无数据？ | `Instrumentation`、`startupProbe`、`.symtab`、12 项清单 | `kubectl describe pod`、`readelf -S` |

---

## 第 1 章 · API 与 SDK 物理分离：为什么公共库只准依赖零开销空操作接口

2010 年 Google Dapper 论文确立了分布式追踪的树状 Span 因果模型 [[1]](https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/)，此后十年社区曾分裂为纯接口标准 OpenTracing 与强绑实现的 OpenCensus。OpenCensus 的教训尤为深刻：一旦底层 Redis 驱动或 RPC 框架引入了包含采集实现的核心包，所有上游业务都会被迫继承庞大的 gRPC 与 Protobuf 传递依赖树，跨版本混用直接触发 `NoSuchMethodError`。2019 年合并诞生的 OpenTelemetry 将**「API 与 SDK 物理分离」**定为架构第一铁律 [[2]](https://opentelemetry.io/docs/specs/otel/overview/)。

### 1.1 四层解耦架构与公共库依赖红线

对照上图 `fig-01`，进程内遥测栈严格切分为互不越界的四层 [[2]](https://opentelemetry.io/docs/specs/otel/overview/) [[4]](https://opentelemetry.io/docs/specs/otel/library-guidelines/)：

1. **线缆协议层**：定义语言无关的跨进程字节格式（`55 B` 定长十六进制 `traceparent`、`≤32` 个厂商键值对的 `tracestate` 与 `baggage` 头）[[6]](https://www.w3.org/TR/trace-context-1/)。
2. **上下文层（Context & Propagators）**：提供不可变写时复制键值槽位，配合语言专属载体（`ThreadLocal`、`AsyncLocalStorage`、`contextvars` 或显式 `context.Context`）保存活跃 Span，并由 `TextMapPropagator` 执行跨进程 `Inject` 与 `Extract` [[5]](https://opentelemetry.io/docs/specs/otel/context/)。
3. **公共库层（仅引 API 包）**：RPC/HTTP 框架与 DB/MQ 客户端**编译期只准依赖 `opentelemetry-api`**（零外部网络依赖）[[4]](https://opentelemetry.io/docs/specs/otel/library-guidelines/)，绝不感知采样率、队列或导出后端。
4. **应用入口层（唯一装配点）**：唯有服务 `main` 入口引入 `opentelemetry-sdk` 与 OTLP Exporter，构造绑定 `Resource` 的 `TracerProvider`、挂载 `2048` 槽 `BatchSpanProcessor`，将遥测异步发往 Collector `4317`（gRPC）或 `4318`（HTTP）端口 [[18]](https://opentelemetry.io/docs/specs/otel/trace/sdk/) [[19]](https://opentelemetry.io/docs/specs/otlp/)。

### 1.2 未配置即 No-op：`<5 ns` 与 `0` 堆分配契约

当宿主进程未注册 SDK 时，OpenTelemetry Tracing API 强制退化为最小空操作实现（Minimal No-op）[[3]](https://opentelemetry.io/docs/specs/otel/trace/api/)：`spanBuilder()` 直接返回预分配静态常量 `NoopSpanBuilder`；`startSpan()` 仅原样包裹上游 `SpanContext` 以保持跨跳透传不断链（无上游则返回 `INVALID` 单例），全程 **`0` 堆内存分配**、耗时 **`<5 ns`** [[3]](https://opentelemetry.io/docs/specs/otel/trace/api/)。

唯一需警惕的是**调用方传参求值开销**：若写成 `span.setAttribute("req", json.Marshal(body))`，即便 `setAttribute` 是空函数，参数里的 JSON 序列化仍会每请求执行！高成本属性构造必须先判读 **`if span.IsRecording()`** [[4]](https://opentelemetry.io/docs/specs/otel/library-guidelines/)：

```go
// pkg/rpcclient/client.go —— go.mod 仅允许依赖 go.opentelemetry.io/otel 与 /otel/trace
func (c *Client) Do(ctx context.Context, req *http.Request) (*http.Response, error) {
	ctx, span := c.tracer.Start(ctx, "HTTP "+req.Method, trace.WithSpanKind(trace.SpanKindClient))
	defer span.End()

	if span.IsRecording() { // 未采样或 No-op 时跳过属性构造，守住 0 分配与 <5 ns 契约
		span.SetAttributes(attribute.String("server.address", req.URL.Hostname()))
	}
	c.propagator.Inject(ctx, propagation.HeaderCarrier(req.Header)) // 非采样态仍须透传 traceparent
	resp, err := c.httpClient.Do(req.WithContext(ctx))
	if err != nil {
		span.RecordError(err)
		span.SetStatus(codes.Error, err.Error())
		return nil, err
	}
	return resp, nil
}
```

CI 流水线可直接用一行命令拦截公共库误引 `sdk`：

```bash
go list -deps ./pkg/... | grep -E '^go\.opentelemetry\.io/otel/sdk' && exit 1
mvn dependency:tree -Dincludes=io.opentelemetry:opentelemetry-sdk* | grep -q 'opentelemetry-sdk' && exit 1
```

---

## 第 2 章 · W3C TraceContext 与 Baggage 线缆协议：55 字节贯通、扇出放大与越界泄露

2021 年 W3C Trace Context Level 1 成为正式推荐标准前 [[6]](https://www.w3.org/TR/trace-context-1/)，跨代理与多语言微服务常因 Zipkin `X-B3-*`、Jaeger `uber-trace-id` 与云厂商私有头互不兼容而半途断链。W3C 用 `traceparent` 与 `tracestate` 统一了全球跨进程线缆格式。

### 2.1 `traceparent` 的 `55 B` 定长布局与异常降级状态机

`traceparent` 由四段小写十六进制 ASCII 字符串以连字符 `-` 拼接，总长恒为 $`2 + 1 + 32 + 1 + 16 + 1 + 2 = 55`$ 字节（`55 B`）[[6]](https://www.w3.org/TR/trace-context-1/)：

```text
traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01
```

![55 字节 traceparent 编码四段定长字段实现跨语言贯通](assets/02-otel-sdk-context/fig-02.svg)

结合上图 `fig-02`，解析器对四段字段实施严格校验与无感降级 [[6]](https://www.w3.org/TR/trace-context-1/) [[7]](https://www.w3.org/TR/trace-context-2/)：

1. **`version`（`2` 位十六进制，`1 B`）**：当前固定为 `00`；`ff` 永久非法，收到即拒收。若未来版本高于 `00` 且总长 `≥ 55` 字节，按前向兼容规则提取前四段并忽略尾部扩展字段。
2. **`trace-id`（`32` 位小写十六进制，`16 B` / `128 bit`）**：**全 `0`（`32` 个 `0`）或含大写字母 `A`–`F` 均判定无效**。合规 SDK 遇到非法头时必须整体丢弃入向 `traceparent`（连同附带 `tracestate` 一并清空）并重建合法 `128 bit` 随机新根，绝不抛异常阻断业务请求 [[6]](https://www.w3.org/TR/trace-context-1/)。手拼压测脚本混入大写字符是触发服务端另起新 Trace 的常见诱因。
3. **`parent-id`（`16` 位小写十六进制，`8 B` / `64 bit`）**：上游调用方的 `span_id`，同样禁全 `0`。下游提取后写入本地 Server Span 的 `parent_span_id`，再生成新 `64 bit` `span_id` 覆写进发往下一跳的 `traceparent`。
4. **`trace-flags`（`2` 位小写十六进制，`1 B` 位图）**：Bit 0（`01`）为 **`sampled` 标志位**，置 `01`（`sampled=1`）通知下游录制 Span，置 `00` 在默认头部采样下仅透传 ID 不录栈（尾部采样见 [OBS-12](./12-distributed-tracing-sampling.md)）；Bit 1（`02`）在 **W3C Trace Context Level 2** 中定义为 `random-trace-id` 标志位，表明低 `56 bit` 具均匀随机性，供全链路一致概率采样直接比对阈值 [[7]](https://www.w3.org/TR/trace-context-2/)。

配套 **`tracestate`** 以逗号分隔传递跨厂商采样态，硬性限制**最多 `32` 个键值对**（建议总长 **`≤512 B`**），超限时从最右端淘汰旧项；无合法 `traceparent` 的孤立 `tracestate` 必须直接丢弃 [[6]](https://www.w3.org/TR/trace-context-1/)。存量 B3 服务迁移期可设 `OTEL_PROPAGATORS="tracecontext,baggage,b3multi"` 平滑双读。

### 2.2 W3C Baggage 扇出乘法陷阱：从 `2048 B` 到 `1024.0 MB/s` 与 HTTP `431`

源自 Brown University **Pivot Tracing**（SOSP '15）[[12]](https://dl.acm.org/doi/10.1145/2815400.2815415) 的 **W3C `baggage`** 允许沿整棵调用树向下游广播业务键值对（如 `lane=canary-2,stress=true`）[[8]](https://www.w3.org/TR/baggage/)。与仅驻留本机内存的 `Span Attribute` 不同，**`Baggage` 会被原样序列化进每一次下游 HTTP/gRPC 请求头并逐跳复制放大**！

设网关入口流量 $`R_{\text{in}} = 10{,}000\text{ QPS}`$，单次请求在微服务网格内平均触发扇出倍数 $`F`$ 次内部 RPC，传播头大小为 $`B_{\text{hdr}}`$，则集群内部仅用于传输追踪头的总带宽（十进制网络口径 $`1\text{ MB/s} = 10^6\text{ B/s}`$，示意算例）为：

$$
\text{BW}_{\text{hdr}} = \frac{R_{\text{in}} \times F \times B_{\text{hdr}}}{10^6}\quad (\text{MB/s})
$$

对比**仅传 `traceparent`（$`55\text{ B}`$）**与**塞入未裁剪鉴权/实验列表导致 `baggage` 涨至 `2048 B`** 两种工况：

- **直连调用（$`F = 1`$）**：`traceparent` 占 **`0.55 MB/s`**；`2048 B` Baggage 涨至 **`20.48 MB/s`**。
- **轻度扇出（$`F = 10`$）**：`traceparent` 占 **`5.5 MB/s`**；`2048 B` Baggage 涨至 **`204.8 MB/s`**。
- **中度微服务（$`F = 50`$）**：`traceparent` 占 **`27.5 MB/s`**；`2048 B` Baggage 飙至 **`1024.0 MB/s`**（折合 **`8.192 Gbps`**，凭空吃满近一张万兆网卡！）。
- **深度扇出（$`F = 120`$）**：`traceparent` 为 **`66.0 MB/s`**；`2048 B` Baggage 高达 **`2457.6 MB/s`**（**`19.66 Gbps`**）！

![2048 B Baggage 经 50 倍扇出吞掉 1024 MB/s](assets/02-otel-sdk-context/fig-03.svg)

更危险的是代理层硬截断：RFC 9110 允许网关拒收超大请求头 [[9]](https://www.rfc-editor.org/rfc/rfc9110)。Nginx `large_client_header_buffers` 默认单行上限仅 **`8 KiB`（`8192 B`）** [[10]](https://nginx.org/en/docs/http/ngx_http_core_module.html#large_client_header_buffers)，Envoy `max_request_headers_kb` 默认总头上限 `60 KiB`（加固模板常收紧至 `16 KiB`）[[11]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_conn_man/headers)。原本携带 `5 KiB` Cookie/JWT 的请求一旦叠加多层追加的 `baggage` 越过 `8 KiB`，下游代理立即返回 **`HTTP 400`** 或 **`HTTP 431 Request Header Fields Too Large`** 引发线上雪崩。

### 2.3 跨信任域边界泄露：出向第三方 SaaS 必须按域名白名单剥离

W3C Baggage 规范在安全章节特别警告了跨信任域泄露风险 [[8]](https://www.w3.org/TR/baggage/)：若注册全局默认传播器并自动拦截所有 HTTP 客户端，一旦订单或通知服务调用外部支付网关、短信通道等第三方公网 SaaS，传播器会把 `baggage: uid=948102,tenant=vip` 连同 `tracestate` 原样发往公网，被三方访问日志明文落盘，造成 PII 与商业拓扑越界泄露！

![出向客户端未按域名白名单剥离，Baggage 直泄三方 SaaS](assets/02-otel-sdk-context/fig-04.svg)

对照上图 `fig-04` 下半区正例，生产出向（Egress）层必须执行双门禁：**一是键名白名单与 `≤180 B` 硬配额**（严禁放入 `uid`/邮箱/Token，守住 W3C `180 B` 最小互操作红线 [[8]](https://www.w3.org/TR/baggage/)）；**二是按信任域后缀（如 `.svc.cluster.local`）条件注入**，发往非信任公网域名的请求强制剥离传播头：

```go
// InjectHTTP 仅对集群信任域后缀注入追踪头与 ≤180 B 白名单 Baggage，发往外部 SaaS 强制剥离
func (p *EgressSafePropagator) InjectHTTP(ctx context.Context, req *http.Request) {
	if !p.isTrustedHost(req.URL.Host) {
		req.Header.Del("traceparent")
		req.Header.Del("tracestate")
		req.Header.Del("baggage")
		return
	}
	carrier := propagation.HeaderCarrier(req.Header)
	p.tc.Inject(ctx, carrier)
	filtered := p.filterAllowedKeys(baggage.FromContext(ctx))
	if s := filtered.String(); len(s) > 0 && len(s) <= 180 {
		p.bg.Inject(baggage.ContextWithBaggage(ctx, filtered), carrier)
	}
}
```

---

## 第 3 章 · 分布式链路为何碎成孤儿 Span：四类运行时异步断链与批量消费 Span Links

接入 OpenTelemetry 后最常见的信号失真是：单线程压测时调用树层次清晰，一上真实并发流量，后端便涌入大量**「孤儿根 Span（Orphan Root Spans）」**——处于调用链末端的库存或数据库操作 `parent_span_id` 为空，独自顶着新 `TraceID` 成棵；甚至线程 A 的日志里窜入十秒前另一位用户的 `TraceID`。根源均在于**进程内隐式上下文跨越并发与队列边界时的生命周期错位**。

### 3.1 Java `ThreadLocal` 线程池断链与 `InheritableThreadLocal` 串链污染

JVM 方法签名无显式 `Context` 参数，OpenTelemetry Java 默认用 `ThreadLocal` 保存当前活跃 `Context` [[13]](https://opentelemetry.io/docs/languages/java/instrumentation/)。一旦跨越 `ExecutorService`、`CompletableFuture` 或 `@Async`，断链在毫秒间发生。对照下图 `fig-05` 的 `0`～`60 ms` 时序（刻度 `0, 10, 20, 30, 40, 50, 60` `ms`）：

1. **`0`～`12 ms`**：入口线程 `nio-1` 提取 `traceparent` 创建根 `Server Span T1` 并挂载至本地 `ThreadLocal`；
2. **`t = 12 ms`**：任务提交给裸线程池 `pool.submit(...)`，`nio-1` 在 `12`～`55 ms` 阻塞于 `future.get()`；
3. **`12`～`48 ms`（裸池 `worker-4` 断链路径）**：复用线程 `worker-4` 本地槽位为空，在 `18`～`44 ms` 调下游库存 RPC 时只能另起孤儿根 `T2`，与主链 `T1` 彻底断联！

![Java 线程池丢弃 ThreadLocal，子任务退化为孤儿 Span](assets/02-otel-sdk-context/fig-05.svg)

切勿改用 JDK `InheritableThreadLocal` 试图自动继承——它仅在 `new Thread()` **首次创建线程时**拷贝一次；池化驻留线程 `worker-4` 会把首个请求残留的陈旧 `TraceID` 持续污染给后续成千上万次无关请求！唯一正解是在提交点（`t = 12 ms`）用 `Context.taskWrapping` 捕获快照（开销仅 `20–50 ns`），并在 `try-with-resources` 的 `Scope.close()` 中精准还原原线程槽位 [[5]](https://opentelemetry.io/docs/specs/otel/context/) [[13]](https://opentelemetry.io/docs/languages/java/instrumentation/)：

```java
ExecutorService safeBizPool = Context.taskWrapping(Executors.newFixedThreadPool(32));
CompletableFuture<InventoryResp> fut = CompletableFuture.supplyAsync(
    () -> inventoryClient.checkStock(skuId), safeBizPool // 显式传入包装池，禁用裸 commonPool
);
```

### 3.2 四类语言运行时异步载体对比：Go `WithoutCancel`、Python `contextvars` 与 Node.js `AsyncLocalStorage`

四类主流运行时的上下文载体、断链诱因与修复原语汇总如下表 `fig-06`：

![四类语言运行时上下文载体各异，跨并发边界均需显式传递](assets/02-otel-sdk-context/fig-06.svg)

- **Go（`0` 隐式分配 · 显式 `context.Context` 指针传递）**：Go 无协程局部存储，Span 存于不可变 `context.Context` 节点中 [[14]](https://pkg.go.dev/context)。写 `context.Background()` 会当场断链；而把 HTTP Handler 的 `r.Context()` 原样传给后台异步协程，又会在主请求返回瞬间触发 `context canceled` 误杀后台 RPC。Go `1.21+` 标准解法是 **`context.WithoutCancel(ctx)`** [[14]](https://pkg.go.dev/context)，完整保留 OTel `Span` 槽位同时剥离父级取消信号：

```go
bgCtx := context.WithoutCancel(r.Context())
go func(ctx context.Context) {
    ctx, span := tracer.Start(ctx, "async.audit_log")
    defer span.End()
    _ = auditClient.Send(ctx, payload)
}(bgCtx)
```

- **Python（`contextvars.ContextVar`，`100–250 ns` 浅拷贝）**：PEP 567 `contextvars` 基于持久化汉明树（HAMT）在 `asyncio.create_task()` 中以 `100–250 ns` 自动继承 [[15]](https://peps.python.org/pep-0567/)；但提交至裸 `ThreadPoolExecutor` 时须显式调用 `contextvars.copy_context().run(fn, *args)`。
- **Node.js（`AsyncLocalStorage`，`30–80 ns` 钩子切换）**：`AsyncLocalStorage` 自动穿透原生 `Promise`/`async-await` [[16]](https://nodejs.org/api/async_context.html)；若使用手写连接池或全局批队列导致回调落入池创建时的空异步域，须在入队时调用 `AsyncResource.bind(cb)` 锁定触发域。

### 3.3 消息队列批量扇入建模：为什么必须用 `Span Links` 取代单 `Parent`

OpenTelemetry 数据模型中每个 Span 的 `parent_span_id` 只能填 **唯一 `1` 个** 父 ID，而 `links` 数组可挂载多条上游 `SpanContext` [[3]](https://opentelemetry.io/docs/specs/otel/trace/api/) [[17]](https://opentelemetry.io/docs/specs/semconv/messaging/messaging-spans/)。对照下图 `fig-07`，上游 `Producer A`、`Producer B` 至 `Producer C` 在各自 `Trace T_A`（`msg#1`）、`Trace T_B`（`msg#2`）…… `Trace T_C`（`msg#100`）中投递消息，消费者单次 `poll` 批拉 **`100` 条**合并落库：

- **反例（强绑单 `Parent`）**：将 `msg#1` 设为 `Parent` 会把整批耗时全挂在 `Trace T_A` 名下，其余 **`99` 条**上游链路（`msg#2`～`msg#100`）断头失踪；若在常驻流循环里链式互认 `Parent`，还会拼出百万 Span 巨型链路打爆 Jaeger 查询内存 [[22]](https://www.jaegertracing.io/docs/latest/architecture/)。
- **规范方案（新建消费根 + `Span Links`）**：按 Messaging Semantic Conventions `v1.27+` [[17]](https://opentelemetry.io/docs/specs/semconv/messaging/messaging-spans/)，批消费应新建无父节点的消费侧根 Trace，并将提取出的 `100` 条上游 `SpanContext` 挂入 `Span Links` 实现双向跳转。注意 SDK 默认 **`maxNumberOfLinks = 128` 条** [[18]](https://opentelemetry.io/docs/specs/otel/trace/sdk/)，单批拉取超 `128` 条时须调高 `OTEL_SPAN_LINK_COUNT_LIMIT`。

![批量消费用 Span Links 聚拢多上游，避免丢失父链](assets/02-otel-sdk-context/fig-07.svg)

---

## 第 4 章 · SDK 有界环形队列与非阻塞丢弃：死锁 Collector 绝不卡死业务线程

SDK 与业务共享同一进程堆与线程资源，一旦下游 Collector 宕机或跨区网络黑洞，设计失当的导出器就会把监控故障演化为业务雪崩 [[23]](https://opentelemetry.io/docs/specs/otel/error-handling/)。

### 4.1 严禁上线的 `SimpleSpanProcessor` 与 `BatchSpanProcessor` 隔离边界

`SimpleSpanProcessor` 在业务线程 `span.end()` 栈内同步序列化并阻塞发送网络包（即便写容器 `stdout` 也会受管道反压拖死主线程，见 [OBS-10](./10-log-collection-schema.md)），生产严禁使用 [[18]](https://opentelemetry.io/docs/specs/otel/trace/sdk/)。生产唯一合规的 **`BatchSpanProcessor`** 通过有界环形缓冲彻底解耦业务与网络（见下图 `fig-08`）[[18]](https://opentelemetry.io/docs/specs/otel/trace/sdk/)：

1. **`maxQueueSize = 2048`**：业务线程 `span.end()` 仅做 **`<100 ns`** 无锁 CAS 入队；
2. **满槽非阻塞丢弃**：满载时绝不阻塞等待，立即丢弃并将 `otel.sdk.processor.span.dropped` 计数 **`+1`**；
3. **`maxExportBatchSize = 512` / `scheduleDelayMillis = 5000 ms`**：后台唯一 `1` 条 `Batch Worker` 线程攒满 **`512` 条**或满 **`5000 ms`** 异步打包导出；
4. **`exportTimeoutMillis = 30000 ms`**：单批导出最长等待 **`30000 ms`**，超时仅挂起后台 Worker 线程，绝不传染前台业务线程 [[23]](https://opentelemetry.io/docs/specs/otel/error-handling/)。

![有界队列满载即非阻塞丢弃，故障网关绝不卡死业务](assets/02-otel-sdk-context/fig-08.svg)

### 4.2 缓冲耗尽窗口与单 Worker 串行排空上限算术

设高吞吐实例承接 `800 QPS`、每请求产 `5` 个 Span，即 $`R_{\text{span}} = 4000\ \text{spans/s}`$（示意参数）：

- **瞬态填满时间**：默认 $`Q = 2048`$ 槽下，Collector 仅抖动 `1.5 s`，队列在 $`T_{\text{fill}} = 2048 / 4000 = 0.512\text{ s}\ (512\text{ ms})`$ 内即告满溢丢包！
- **单 Worker 排空速率上限 $`R_{\text{drain, max}} = B / \text{RTT}_{\text{exp}}`$**：若错误地跨大区直连远端 Collector（$`\text{RTT}_{\text{exp}} = 250\text{ ms}`$），单 Worker 串行排空上限跌至 $`512 / 0.25\text{ s} = 2048\ \text{spans/s} < 4000\ \text{spans/s}`$，哪怕远端 Collector 空载，客户端也会常驻满槽丢失 **`48.8%`** 的 Span！改为直连同节点 DaemonSet Collector（$`\text{RTT}_{\text{exp}} \approx 2\text{ ms}`$，见 [OBS-03](./03-collector-pipeline-backpressure.md)）后排空上限升至 `256,000 spans/s`；再将队列扩至 $`Q = 16384`$、批大小 $`B = 2048`$（缓冲 `4.096 s`），按未序列化单 Span 占 `1.5 KiB`（`1536 B`，与 `tools/arith.py` `collector_mem` 一致）计算，队列峰值仅占：

$$
M_{\text{queue}} = \frac{16384 \times 1536\ \text{B}}{1024^2} = 24.0\ \text{MiB}
$$

同时须保持 `OTEL_SPAN_ATTRIBUTE_COUNT_LIMIT=128` 与 `OTEL_SPAN_ATTRIBUTE_VALUE_LENGTH_LIMIT=4096` 防大 SQL 撑爆单 Span，并在 `SIGTERM` 停机钩子中调用带 `5 s` 超时的 `TracerProvider.Shutdown(ctx)` 刷空临终队列 [[18]](https://opentelemetry.io/docs/specs/otel/trace/sdk/)。

---

## 第 5 章 · K8s Operator 零侵入自动注入与公开事故复盘：冷启动、内存代价与符号表门禁

面对存量数百个无人维护代码仓库的多语言微服务，逐个修改业务构建文件往往推进缓慢。Kubernetes 环境下的 **OpenTelemetry Operator（v0.113+）** 提供了基于 `MutatingAdmissionWebhook` 与 `Instrumentation` CRD 的声明式零代码自动注入能力 [[20]](https://opentelemetry.io/docs/kubernetes/operator/automatic/)：用户只需给 Namespace 或 Deployment 打上一行 `instrumentation.opentelemetry.io/inject-java: "true"` 注解，Webhook 就会在 Pod 创建时动态织入 `initContainer`、共享 `emptyDir` 卷与运行时环境变量。

然而，「零改业务代码」绝不等于「零运行时开销」。三种主流注入路径在底层原理、冷启动惩罚与内存足迹上差异悬殊，对照下图 `fig-09`：

![三类 K8s 自动注入在冷启动与内存开销上差异悬殊](assets/02-otel-sdk-context/fig-09.svg)

### 5.1 三类自动注入路径的资源开销核算与防护配置

1. **① JVM 字节码织入（`javaagent` · ByteBuddy）**：`initContainer` 拷入约 **`60 MiB`** 探针包并追加 `JAVA_TOOL_OPTIONS=-javaagent:...` [[20]](https://opentelemetry.io/docs/kubernetes/operator/automatic/)。类加载期动态改写字节码会令 Spring Boot 冷启动延长 **`+3.5 s` ～ `+8.0 s`**，并使容器常驻内存（主要是堆外 **Metaspace、CodeCache** 与缓冲队列）净增 **`+120` ～ `+250 MiB`**。
2. **② 解释器预加载（Python `PYTHONPATH` / Node.js `NODE_OPTIONS`）**：在解释器入口预加载钩子模块执行导入期 Monkey-Patching，冷启动增量 **`+0.4 s` ～ `+1.5 s`**，解释器常驻内存净增 **`+30` ～ `+80 MiB`** [[20]](https://opentelemetry.io/docs/kubernetes/operator/automatic/)。
3. **③ Go eBPF 伴生探针（`opentelemetry-go-instrumentation` Sidecar）**：向 Pod 注入启用 `shareProcessNamespace: true` 的特权受控 Sidecar，通过 **eBPF `uprobe`** 挂载目标 Go 二进制函数入口，直接按偏移读取寄存器/栈帧与 `runtime.g` 协程结构体还原调用链 [[21]](https://opentelemetry.io/docs/zero-code/go/)（内核 RingBuf 机制见 [OBS-04](./04-ebpf-zero-code-telemetry.md)）。探针挂载仅增 **`+0.2 s` ～ `+0.6 s`**，独立 Sidecar 消耗 **`+45` ～ `+110 MiB`** 内存 [[21]](https://opentelemetry.io/docs/zero-code/go/)。

生产启用自动注入时必须下发受控 `Instrumentation` CRD（指向本机 DaemonSet Collector 并限制头部采样率）：

```yaml
apiVersion: opentelemetry.io/v1alpha1
kind: Instrumentation
metadata:
  name: prod-otel-instrumentation
spec:
  exporter:
    endpoint: http://$(OTEL_HOST_IP):4317 # 直连本机 DaemonSet 规避跨区 RTT
  propagators: [tracecontext, baggage]
  sampler:
    type: parentbased_traceidratio
    argument: "0.05"
  java:
    env:
      - { name: OTEL_BSP_MAX_QUEUE_SIZE, value: "8192" }
      - { name: OTEL_BSP_MAX_EXPORT_BATCH_SIZE, value: "1024" }
      - { name: OTEL_INSTRUMENTATION_COMMON_DB_STATEMENT_SANITIZER_ENABLED, value: "true" }
```

### 5.2 三起典型自动注入与埋点故障复盘

1. **事故一：Java 自动注入触发滚动发布 `CrashLoopBackOff` 与堆外 OOM**。某 Spring Boot 服务配置 `memory.limits = 1024Mi`、`-Xmx768m`（仅留 `256 MiB` 堆外余量），`livenessProbe` 设 `initialDelaySeconds: 15`。注入 `javaagent` 后，发布期受 `cpu.max` 限流与 `14,000` 个类字节码转换挤压，启动耗时从 `11 s` 涨至 `22 s`，半途被 `15 s` 存活探针强杀；启动成功的实例又因探针吃掉 `190 MiB` Metaspace/CodeCache 触发 cgroup OOM Killer（见 [`SRE-System`](https://zyaochen.github.io/sre-system/)）。**修复门禁**：`memory.limits` 在 `-Xmx` 之上至少预留 `+300 MiB` 堆外余量，并配置宽限期 `≥ 60 s` 的独立 `startupProbe`。
2. **事故二：Python Alpine `musl` 镜像挂载 `glibc` 预编译探针崩溃**。`python:3.11-alpine` 容器被默认探针镜像注入 `manylinux` 预编译 `grpcio` `.so` 后抛出 `Error loading shared library ld-linux-x86-64.so.2` 导致进程无法拉起。**修复门禁**：Alpine 基础镜像必须显式指定 `-alpine` 探针镜像，或改用纯脚本 `http/protobuf`（端口 `4318`）导出器解耦 C ABI [[19]](https://opentelemetry.io/docs/specs/otlp/) [[20]](https://opentelemetry.io/docs/kubernetes/operator/automatic/)。
3. **事故三：Go 编译 `-ldflags="-s -w"` 剥离符号表致 eBPF 探针失明**。全局构建脚本加入 `-s -w` 剥离 `.symtab` 与 DWARF 节后，Go eBPF Sidecar 报 `failed to find symbol` 且产出跌为 `0` [[21]](https://opentelemetry.io/docs/zero-code/go/)。**修复门禁**：被 eBPF 观测的 Go 二进制严禁传入 `-s -w`（保留符号表仅增磁盘镜像 `15`～`30 MB`，且运行时不占常驻物理内存 RSS）。

---

## 第 6 章 · Runbook：OpenTelemetry 埋点、断链定界与自动注入排障清单

遇到链路断成孤儿碎片、网关报 `400`/`431`、SDK 丢数或自动注入重启时，按以下 12 项逐条核查：

- [ ] **1. 门禁拦截公共库引入 `opentelemetry-sdk`**：执行 `go list -deps ./... | grep 'otel/sdk'` 或 `mvn dependency:tree -Dincludes=io.opentelemetry:opentelemetry-sdk*`。**判据**：匹配行恒为 **`0`**；非主入口库出现 `sdk` 立即剔除，仅留 `opentelemetry-api`。
- [ ] **2. 审计高开销属性是否包裹 `isRecording()`**：用 `rg "setAttribute|SetAttributes"` 扫描热路径序列化与拼接调用。**判据**：构造耗时 **`> 100 ns`** 或分配堆对象的埋点必须前置 `if span.IsRecording()`，守住未采样态 `<5 ns` 与 `0` 分配契约。
- [ ] **3. 抓包核验 `traceparent` 55 字节格式**：执行 `tcpdump -A -s 0 'tcp port 8080' | grep -i traceparent`。**判据**：严格匹配 `^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$`（定长 **`55 B`**，禁大写与全 `0` ID）；存量 B3 网关过渡期开启 `OTEL_PROPAGATORS=tracecontext,baggage,b3multi`。
- [ ] **4. 监控 W3C `baggage` 长度与网关 `400`/`431` 计数**：在 Envoy/Nginx 采集请求头字节分布与 `431` 错误率。**判据**：集群内部透传 `baggage` 硬限 **`≤ 180 B`**（严禁逼近 `2048 B` 或 Nginx `8192 B` 上限）；超长键在入口网关直接清退。
- [ ] **5. 核查出向第三方 SaaS 域名白名单剥离**：抽检发往公网域名的 HTTP/Webhook 请求头。**判据**：非集群信任域的外部请求中 `baggage` 与 `tracestate` 出现率必须为 **`0%`**，阻断 `uid` 与租户标签外泄。
- [ ] **6. 统计「非入口孤儿根 Span 占比」定位跨线程断链**：聚合过去 `1 h` 存储中 `parent_span_id == ""` 且非入口/定时/消费根的 Span 比例。**判据**：异常孤儿根占比 **`< 0.5%`**；超标则按 `service.name` 排查裸 Java `ExecutorService`、Go `context.Background()` 或未绑定 `AsyncResource.bind` 的 Node 队列。
- [ ] **7. 排查 Go 异步协程误传请求 `ctx` 引发连带取消**：扫描 `go func` 直接捕获 HTTP/gRPC 入参 `ctx` 的代码及下游 `Canceled` 报错率。**判据**：脱离父请求生命周期的协程统一改用 **`context.WithoutCancel(ctx)`**，连带取消误报率降至 **`0`**。
- [ ] **8. 核对消息队列批量消费 `Span Links` 与 `128` 上限**：检查 Kafka 批消费代码与 `OTEL_SPAN_LINK_COUNT_LIMIT`。**判据**：单批 `> 1` 条消息严禁设单 `Parent`，必须新建消费根并挂 `Links`，且确保 `OTEL_SPAN_LINK_COUNT_LIMIT ≥ max.poll.records`（超默认 `128` 时显式调大）。
- [ ] **9. 禁用 `SimpleSpanProcessor` 并监控队列丢弃率**：代码扫描封禁 `SimpleSpanProcessor`，监控 `rate(otel_sdk_processor_span_dropped_total[5m])`。**判据**：稳态丢弃率恒为 **`0`**；大于 `0` 时先改连本机 DaemonSet Collector（RTT `< 5 ms`），再按 $`Q \ge R_{\text{span}} \times 4\text{ s}`$ 扩容 `OTEL_BSP_MAX_QUEUE_SIZE`。
- [ ] **10. 验证滚动发布 `SIGTERM` 优雅刷盘钩子**：预发环境执行 `kubectl delete pod` 检查退出前飞行请求链路完整性。**判据**：退出路径必须调用 `TracerProvider.Shutdown`（超时 `3`～`5 s`），发布期断链缺口率 **`< 0.1%`**。
- [ ] **11. 审计 Java 自动注入容器内存余量与 `startupProbe`**：检查带 `inject-java: "true"` 工作负载的 YAML。**判据**：容器 `memory.limits` 减去 `-Xmx` 余量 **`≥ 300 MiB`**（覆盖 `+120`～`+250 MiB` 增量），且必配宽限期 **`≥ 60 s`** 的 `startupProbe`。
- [ ] **12. 校验 Go 二进制 ELF 符号表与 Alpine 探针兼容性**：对无数据的 Go 容器跑 `readelf -S /app/server | grep -E 'symtab|debug_info'`。**判据**：Go 二进制必须保留 `.symtab` 与 DWARF 节（禁 `-ldflags="-s -w"`）；Alpine `musl` 容器必须配 `-alpine` 探针镜像或切 `http/protobuf`（端口 `4318`）。

## 延伸阅读

- 📎 [OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](./01-telemetry-math-histograms.md)：SDK 在进程内除了生成 Span，还会聚合 Counter 与 Histogram 指标——上一篇完整推导了固定线性桶插值误差与指数分桶相对误差边界。
- 📎 [OBS-03｜信号与采集｜采集网关流水线与背压控制：OTel Collector 批处理、memory_limiter 防 OOM、本地磁盘队列与一致性路由](./03-collector-pipeline-backpressure.md)：当应用 SDK 通过本地 `4317` 端口把 Span 交棒给节点 DaemonSet OTel Collector 后，网关层如何用 `memory_limiter`、`GOMEMLIMIT` 与本地 WAL 队列扛住后端存储断连。
- 📎 [OBS-04｜信号与采集｜eBPF 零侵入遥测工程：Socket/uprobe 协议解析、RingBuf 吞吐边界、TLS 明文捕获与探针开销门禁](./04-ebpf-zero-code-telemetry.md)：深入拆解第 5 章提到的 Go eBPF 伴生探针底层原理，核算内核 `BPF_MAP_TYPE_RINGBUF` 容量与 `uprobe` 上下文切换 CPU 门禁。
- 📎 [OBS-12｜日志与链路｜分布式链路追踪与尾部采样：Head vs Tail Sampling 架构、按 TraceID 哈希汇聚与慢错请求 100% 留存算术](./12-distributed-tracing-sampling.md)：为什么 SDK 头部概率采样会漏掉偶发慢错请求，以及如何在二级网关按 `TraceID` 一致性哈希汇聚整棵调用树执行 `100%` 异常留存尾部采样。
- 📎 [OBS-15｜持续剖析与关联｜多维信号一跳闭环：Exemplar 从分位数毛刺跳进慢 Trace、Span Profiles 绑定火焰图与 K8s 事件对齐](./15-exemplars-signal-correlation.md)：打通 W3C `TraceContext` 后，怎样把当前活跃的 `TraceID` 自动注入结构化日志与 Prometheus Histogram Exemplar，实现从 P99 告警一跳直达慢链路与 CPU 火焰图。
- 📎 [OBS-22｜索引｜可观测性算术速查：七组公式、适用条件与复算脚本](./22-observability-arithmetic.md)：队列缓冲内存 `collector_mem`、尾部采样路由器状态预算 `tail_sample` 等全书核心公式汇总与 `tools/arith.py` 一键复算说明。

## 参考文献

[1] Benjamin H. Sigelman, Luiz André Barroso, Mike Burrows, Pat Stephenson, Manoj Plakal, Donald Beaver, Saul Jaspan & Chandan Shanbhag. Dapper, a Large-Scale Distributed Systems Tracing Infrastructure. Google Technical Report dapper-2010-1 (2010) [https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/](https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/)

[2] OpenTelemetry Authors. OpenTelemetry Specification: Overview — API, SDK, and Signals Architecture (v1.38) (2024) [https://opentelemetry.io/docs/specs/otel/overview/](https://opentelemetry.io/docs/specs/otel/overview/)

[3] OpenTelemetry Authors. OpenTelemetry Specification: Tracing API & Minimal No-op Implementation (2024) [https://opentelemetry.io/docs/specs/otel/trace/api/](https://opentelemetry.io/docs/specs/otel/trace/api/)

[4] OpenTelemetry Authors. OpenTelemetry Specification: Library Guidelines — Instrumenting Shared Libraries (2024) [https://opentelemetry.io/docs/specs/otel/library-guidelines/](https://opentelemetry.io/docs/specs/otel/library-guidelines/)

[5] OpenTelemetry Authors. OpenTelemetry Context & Propagators API Specification (2024) [https://opentelemetry.io/docs/specs/otel/context/](https://opentelemetry.io/docs/specs/otel/context/)

[6] Sergey Kanzhelev, Morgan McLean, Alois Reitbauer & Daniel Khan. W3C Trace Context Level 1 (W3C Recommendation) (2021) [https://www.w3.org/TR/trace-context-1/](https://www.w3.org/TR/trace-context-1/)

[7] Sergey Kanzhelev, Yuri Shkuro, Pavol Loffay & Reiley Yang. W3C Trace Context Level 2 (W3C Candidate Recommendation — Random Trace ID Flag) (2024) [https://www.w3.org/TR/trace-context-2/](https://www.w3.org/TR/trace-context-2/)

[8] Sergey Kanzhelev & W3C Distributed Tracing Working Group. W3C Baggage Specification — Format, Limits, Security and Privacy Considerations (2024) [https://www.w3.org/TR/baggage/](https://www.w3.org/TR/baggage/)

[9] Roy Fielding, Mark Nottingham & Julian Reschke. RFC 9110: HTTP Semantics — Header Fields and Field Limits (IETF, 2022) [https://www.rfc-editor.org/rfc/rfc9110](https://www.rfc-editor.org/rfc/rfc9110)

[10] NGINX Documentation. ngx_http_core_module — large_client_header_buffers Directive (2024) [https://nginx.org/en/docs/http/ngx_http_core_module.html#large_client_header_buffers](https://nginx.org/en/docs/http/ngx_http_core_module.html#large_client_header_buffers)

[11] Envoy Proxy Authors. HTTP Connection Manager — max_request_headers_kb Configuration (2024) [https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_conn_man/headers](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_conn_man/headers)

[12] Jonathan Mace, Ryan Roelke & Rodrigo Fonseca. Pivot Tracing: Dynamic Causal Monitoring for Distributed Systems. Proceedings of the 25th Symposium on Operating Systems Principles (SOSP '15) (2015) [https://dl.acm.org/doi/10.1145/2815400.2815415](https://dl.acm.org/doi/10.1145/2815400.2815415)

[13] OpenTelemetry Java Authors. OpenTelemetry Java Instrumentation & Context Task Wrapping Documentation (2024) [https://opentelemetry.io/docs/languages/java/instrumentation/](https://opentelemetry.io/docs/languages/java/instrumentation/)

[14] Go Team. Go Standard Library context Package Documentation (Context, Background, WithoutCancel) (2024) [https://pkg.go.dev/context](https://pkg.go.dev/context)

[15] Yury Selivanov. PEP 567 — Context Variables (contextvars & HAMT Copy-on-Write) (Python Software Foundation, 2018) [https://peps.python.org/pep-0567/](https://peps.python.org/pep-0567/)

[16] Node.js Documentation. Asynchronous Context Tracking (AsyncLocalStorage and AsyncResource) (2024) [https://nodejs.org/api/async_context.html](https://nodejs.org/api/async_context.html)

[17] OpenTelemetry Authors. Semantic Conventions for Messaging Spans (Publish, Receive, Process, Batch & Span Links, v1.27+) (2024) [https://opentelemetry.io/docs/specs/semconv/messaging/messaging-spans/](https://opentelemetry.io/docs/specs/semconv/messaging/messaging-spans/)

[18] OpenTelemetry Authors. OpenTelemetry Tracing SDK Specification — Span Processor (SimpleSpanProcessor & BatchSpanProcessor Defaults) (2024) [https://opentelemetry.io/docs/specs/otel/trace/sdk/](https://opentelemetry.io/docs/specs/otel/trace/sdk/)

[19] OpenTelemetry Authors. OpenTelemetry Protocol (OTLP) Specification v1.3.0 (gRPC 4317 / HTTP 4318) (2024) [https://opentelemetry.io/docs/specs/otlp/](https://opentelemetry.io/docs/specs/otlp/)

[20] OpenTelemetry Operator Authors. OpenTelemetry Operator for Kubernetes — Auto-Instrumentation CRDs & Webhook Injection (2024) [https://opentelemetry.io/docs/kubernetes/operator/automatic/](https://opentelemetry.io/docs/kubernetes/operator/automatic/)

[21] OpenTelemetry Go Instrumentation Authors. OpenTelemetry Go Auto-Instrumentation using eBPF uprobes (2024) [https://opentelemetry.io/docs/zero-code/go/](https://opentelemetry.io/docs/zero-code/go/)

[22] Jaeger Authors. Jaeger Distributed Tracing Architecture & Span Model Documentation (2024) [https://www.jaegertracing.io/docs/latest/architecture/](https://www.jaegertracing.io/docs/latest/architecture/)

[23] OpenTelemetry Authors. OpenTelemetry Error Handling Principles — Never Crash or Block the Host Application (2024) [https://opentelemetry.io/docs/specs/otel/error-handling/](https://opentelemetry.io/docs/specs/otel/error-handling/)

---

上一篇：[OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](./01-telemetry-math-histograms.md) · [目录](./README.md) · 下一篇：[OBS-03｜信号与采集｜采集网关流水线与背压控制：OTel Collector 批处理、memory_limiter 防 OOM、本地磁盘队列与一致性路由](./03-collector-pipeline-backpressure.md)

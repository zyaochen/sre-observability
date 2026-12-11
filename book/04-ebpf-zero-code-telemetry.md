# OBS-04｜信号与采集｜eBPF 零侵入遥测工程：Socket/uprobe 协议解析、RingBuf 吞吐边界、TLS 明文捕获与探针开销门禁

> **一句话**：当异构 C++/Rust 二进制或黑盒组件难以承受 SDK 改造与 Sidecar 双跳代理税时，eBPF 可在内核套接字追踪点（`50–100 ns`）与用户态加密库边界（`1–3 μs`）零侵入还原 L7 RED 指标与 TLS 明文；但若忽视 HTTP/2 `4096 B` HPACK 动态表失步、`BPF_MAP_TYPE_RINGBUF` 突发容量算术、Go `2 KiB` 动态协程栈对 `uretprobe` 的破坏，或放任高频 `uprobe` 击穿整机 `2.0%` CPU 预算，探针本身就会沦为丢包黑洞甚至触发宿主崩溃。
>
> 🎯 **这篇文档解决什么问题**：全集群可观测推进常卡在存量二进制无法植入 SDK、Service Mesh Sidecar 吞掉 `10%`～`15%` 算力，以及 TLS 1.3 让旁路 `tcpdump` 无法解析明文三道门槛前。本篇基于 Linux `6.x` 内核拆解 `Grafana Beyla`（OBI）、`Pixie` 与 `DeepFlow` 如何凭前 `256 B` 载荷推断 `HTTP/1.1`、`HTTP/2`、`gRPC`、`MySQL`、`PostgreSQL`、`Redis` 与 `Kafka` 协议，用 `arith.py ringbuf` 复算单环 `RingBuf` 零丢包容量，剖析 OpenSSL 与 Go `crypto/tls` 免私钥捕获明文的 ABI 工程，并给出 BTF `CO-RE` 移植与 `<2.0%` CPU 熔断门禁。
>
> 使用方式：第 1 章拆解套接字层 RED 度量与 L7 状态机边界；第 2 章对比共享 `RingBuf` 与每核缓冲并推导 2 的幂容量算术；第 3 章剖析 OpenSSL `SSL_read`/`SSL_write` 与 Go 寄存器 ABI 及协程扩栈禁区；第 4 章解析 BTF `CO-RE` 与 Verifier `1,000,000` 指令上限；第 5 章建立 `8` vCPU 节点开销模型、三级熔断树与典型故障复盘；线上排障直翻第 6 章 12 条 Runbook。公开数据核对于 2026 年 12 月。

## 导读 · 先给结论

- **eBPF 负责「广度兜底与明文旁路」，核心交易细粒度业务语义与跨队列因果仍需轻量 SDK 协同**。套接字探针免改代码即可补齐异构二进制的黄金指标（RED）[[3]](https://opentelemetry.io/docs/zero-code/obi/) [[4]](https://grafana.com/docs/beyla/latest/)；但中途挂载（Mid-stream Attach）存量 HTTP/2 连接会因缺失握手期 `4096 B` HPACK 动态表而丢失历史索引路由 [[8]](https://datatracker.ietf.org/doc/html/rfc7541)。最佳实践是用 eBPF 守住 `100%` 节点拓扑基线，关键服务叠加轻量 API 透传 W3C `traceparent`。
- **明文协议走内核 Syscall Tracepoint（`50–100 ns`），仅对 TLS 流量按目标 PID 精准挂载 `uprobe`（`1–3 μs`）**。系统调用追踪点在已陷入内核路径上以函数指针直调 JIT 机器码，单次约 `50–100 ns`（DeepFlow 实测 tracepoint 每事件约 `93–96 ns`）[[24]](https://github.com/deepflowio/deepflow/blob/main/agent/src/ebpf/docs/probes-and-maps.md)；传统 `uprobe` 需把探测点指令替换为断点 `0xcc`（`int3`），再在 XOL 槽中单步执行原指令，一次命中要两次陷入内核，耗时升至 `1–3 μs`（同一实测 `uprobe` 约 `1.3 μs`、`uretprobe` 约 `1.9 μs`）[[16]](https://lwn.net/Articles/499190/) [[24]](https://github.com/deepflowio/deepflow/blob/main/agent/src/ebpf/docs/probes-and-maps.md)。
- **Linux `5.8+` 单环 `BPF_MAP_TYPE_RINGBUF` 终结了每核 `PERF_EVENT_ARRAY` 的内存乘积浪费与跨核乱序**。`128` 核机器上旧式每核 `4 MiB` 缓冲需锁死 `512 MiB` 内存且跨核迁移易致响应早于请求 [[13]](https://docs.kernel.org/bpf/ringbuf.html)；改用全局单环 `RingBuf` 后，峰值 `500,000` 条/s、消费 `200,000` 条/s、突发 `200 ms`、单事件 `256 B` 时原始积压 `15.11 MiB`（含 `8 B` 记录头），单个 `16.00 MiB`（`16 MiB`）共享环即可池化实现零丢包与全局严格保序 [[13]](https://docs.kernel.org/bpf/ringbuf.html)。
- **免私钥捕获 TLS 明文须严分 C 动态库与 Go 原生栈：Go 二进制严禁挂载内核 `uretprobe`**。OpenSSL 在 `SSL_write` 入口直读明文、在 `SSL_read` 入口按 `pid_tgid` 存缓冲指针并于 `uretprobe` 拷出 [[15]](https://docs.openssl.org/master/man3/SSL_read/)；而 Go `crypto/tls` 采用寄存器 ABI（Go `1.17+`）[[18]](https://github.com/golang/go/blob/master/src/cmd/compile/abi-internal.md)，协程栈按需扩缩、整体搬迁（初始栈默认 `2 KiB`，Go `1.19` 起按历史平均用量分配）[[27]](https://go.dev/doc/go1.19)，篡改栈上返回地址的 `uretprobe` 一遇栈搬迁就极易崩溃，须扫描函数内全部 `RET` 指令偏移挂载普通 `uprobe` [[19]](https://github.com/iovisor/bcc/issues/1320#issuecomment-407927542)。
- **生产探针严守「整机 CPU `<2.0%`、RingBuf 丢包 `<0.1%`、一键卸载 Kill-Switch」三条红线**。`8` vCPU 节点上单请求 `2` 次 `uprobe`（截断 `256 B`、合计 `2.0 μs/请求`）在 `80,000 RPS`（`80k RPS`）处即触及 `2.0%` CPU 门禁；守护进程须每 `15 s` 轮询 `bpf_stats_enabled` 与丢包计数，越界自动降级。

本文把全书四个维度落到内核采集现场：信号保真与口径解决多路复用帧配对、HPACK 失步与跨核定序；采集背压与隔离靠 `RingBuf` 满槽非阻塞丢弃、Verifier `512 B` 栈上限与 `2.0%` CPU 硬熔断护住宿主；高基数与存储引擎在导出前把动态 URL/SQL 折叠为低基数模板；信噪比与单位成本以单节点 DaemonSet 省去每 Pod Sidecar 代理税。

![eBPF 探针跨用户态函数与内核套接字两层捕获遥测](assets/04-ebpf-zero-code-telemetry/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制与关键参数 | 首选核查手段 |
|---|---|---|---|
| 第 1 章 · L7 协议推断 | 不改代码如何还原 HTTP/2、gRPC、SQL 与 Kafka 时延和错误率？ | Syscall Tracepoint、`256 B` 首部嗅探、`4096 B` HPACK 表 | `bpftool prog show`、抓包比对 |
| 第 2 章 · RingBuf 算术 | 为何 `PERF_EVENT_ARRAY` 既费内存又乱序？`RingBuf` 配多大不丢包？ | 单环 MPSC 预留（自旋锁串行）、`200 ms` 突发、`16.00 MiB` 对齐 | `arith.py ringbuf`、`bpftool map dump` |
| 第 3 章 · TLS 明文捕获 | 无私钥无代理怎样读 HTTPS 明文？为何 Go 挂 `uretprobe` 会崩？ | `SSL_read` 指针暂存、Go 寄存器 ABI、`2 KiB` 扩栈与 `RET` 探针 | `objdump -d`、`readelf -s` |
| 第 4 章 · CO-RE 与校验器 | 同一份探针如何跨内核免编译运行？为何加载时报 `invalid mem access`？ | `vmlinux` BTF（约 `4 MiB`）、字段重定位、`1,000,000` 指令上限 | `bpftool btf dump`、校验器日志 |
| 第 5–6 章 · 门禁与清单 | 高并发下探针吃多少 CPU？越过 `2.0%` 红线如何自动降级止血？ | `bpf_stats_enabled`、`80k RPS` 拐点、三级熔断树、12 项清单 | `sysctl kernel.bpf_stats_enabled` |

---

## 第 1 章 · 零代码 RED 指标与 L7 协议推断：从系统调用追踪点到有状态帧重组

1992 年 McCanne 与 Jacobson 提出经典伯克利包过滤器（cBPF），在内核态过滤网卡报文以省去 `tcpdump` 无效拷贝 [[1]](https://www.tcpdump.org/papers/bpf-usenix93.pdf)。Linux `3.15+` 演进出的 eBPF 扩充至 `11` 个 `64 bit` 寄存器、BPF Maps 与 JIT 编译器，赋予系统调用、协议栈与用户态函数安全可编程观测能力 [[2]](https://docs.kernel.org/bpf/index.html) [[14]](https://www.brendangregg.com/bpf-performance-tools-book.html)。`Grafana Beyla`（OpenTelemetry eBPF Instrumentation，OBI）[[3]](https://opentelemetry.io/docs/zero-code/obi/) [[4]](https://grafana.com/docs/beyla/latest/)、CNCF `Pixie`（Stirling）[[5]](https://docs.px.dev/about-pixie/what-is-pixie/) 与 `DeepFlow` [[6]](https://deepflow.io/docs/zh/about/overview/) 均借此在节点上还原应用调用图：OBI / Beyla 把指标与链路以 OpenTelemetry 格式发往 Collector（OTLP gRPC 端口 `4317`）[[3]](https://opentelemetry.io/docs/zero-code/obi/) [[4]](https://grafana.com/docs/beyla/latest/)，Pixie 则把数据存在集群本地、用 PxL 查询 [[5]](https://docs.px.dev/about-pixie/what-is-pixie/)。

### 1.1 挂载点分层选型：为什么系统调用 Tracepoint 比 `kprobe` 更稳、比 `uprobe` 更轻

对照图 `fig-01`，集群内明文通信面临套接字过滤器（`Socket Filter` / `sock_ops`）、动态内核探针（`kprobe`）与静态系统调用追踪点（`tracepoint/syscalls/sys_enter_*`）三类选择 [[2]](https://docs.kernel.org/bpf/index.html)。`DeepFlow` 以 `sys_enter_*` / `sys_exit_*` Syscall Tracepoint 为主，对 `sendmsg` / `recvmsg` / `writev` / `readv` 等补挂 `kprobe` [[24]](https://github.com/deepflowio/deepflow/blob/main/agent/src/ebpf/docs/probes-and-maps.md)；`Pixie` 则在 `send()` / `recv()` 一族系统调用上挂 `kprobe` [[25]](https://blog.px.dev/ebpf-openssl-tracing/)。以 Syscall Tracepoint 作明文主路径有两点好处：

1. **零额外陷入开销（单次 `50–100 ns`）**：业务调用 `write`、`sendto`、`sendmsg`、`read`、`recvfrom` 时已完成 Ring 3 到 Ring 0 切换；内核通过 `static_key` 静态跳转直调 JIT 机器码，无需额外异常陷入，单次耗时约 `50–100 ns`（DeepFlow 实测 tracepoint 入口 / 出口每事件约 `96` / `93 ns`）[[24]](https://github.com/deepflowio/deepflow/blob/main/agent/src/ebpf/docs/probes-and-maps.md)。
2. **ABI 跨版本稳定**：`kprobe` 绑定的内核内部符号易随小版本内联或改名而失效，而 `syscalls` 追踪点的 `fd`、`buf`、`count` 参数照搬系统调用参数，实际很少变化（内核文档仍声明 tracepoint 不属于稳定 ABI）[[28]](https://docs.kernel.org/bpf/bpf_design_QA.html)。

探针四步闭合一次请求—响应 RED 指标：

- **连接建档**：在 `connect`/`accept4` 处以 `{tgid, fd}`（`64 bit` 复合键）写入 `BPF_MAP_TYPE_HASH` 记录五元组与角色，并在 `close` 时删键防复用串线。
- **首部嗅探**：在 `write` 入口或 `read` 返回（`ret > 0`）时，仅用 `bpf_probe_read_user` 截取前 `256 B`（或首段 `iovec` 前 `256 B`）做常数时间特征匹配。
- **时延闭合**：用请求首包 $`t_{\text{req}}`$ 与响应末包 $`t_{\text{resp}}`$ 闭合耗时 $`\Delta t = t_{\text{resp}} - t_{\text{req}}`$（协议栈重传分段耗时见 [`SRE-Network`](https://zyaochen.github.io/sre-network/)）。
- **状态归类**：提取 HTTP `5xx`、gRPC `grpc-status != 0`、MySQL `0xff` ERR 或 PG `'E'` 错误帧，聚合成原生指数直方图（见 [OBS-01](./01-telemetry-math-histograms.md)）[[3]](https://opentelemetry.io/docs/zero-code/obi/)。

```c
// 示意：挂载 sys_enter_write 捕获协议前 256 B 首部并识别 HTTP/1.1 请求起始时间戳
#include "vmlinux.h"
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_tracing.h>

#define MAX_HEADER_SNIFF 256

struct http_req_state {
    __u64 start_ns;
    __u8  method_len;
    char  prefix[64]; // 64 B 队首时间戳与首行路径前缀快照
};

struct {
    __uint(type, BPF_MAP_TYPE_LRU_HASH);
    __uint(max_entries, 65536);
    __type(key, __u64);                 // (tgid << 32) | fd
    __type(value, struct http_req_state);
} active_http_reqs SEC(".maps");

SEC("tracepoint/syscalls/sys_enter_write")
int handle_sys_enter_write(struct trace_event_raw_sys_enter *ctx) {
    __u64 id = bpf_get_current_pid_tgid();
    __u32 fd = (__u32)ctx->args[0];
    const char *buf = (const char *)ctx->args[1];
    size_t count = (size_t)ctx->args[2];
    if (count < 16 || fd <= 2) return 0; // 跳过 stdin/stdout/stderr 与过短帧

    char hdr[16] = {};
    if (bpf_probe_read_user(hdr, sizeof(hdr), buf) != 0) return 0;

    // 常数时间比对 ASCII 方法前缀，通过 Verifier 有界指令检查
    bool is_http = (hdr[0]=='G' && hdr[1]=='E' && hdr[2]=='T' && hdr[3]==' ') ||
                   (hdr[0]=='P' && hdr[1]=='O' && hdr[2]=='S' && hdr[3]=='T');
    if (!is_http) return 0;

    __u64 conn_key = (id & 0xffffffff00000000ULL) | fd;
    struct http_req_state st = { .start_ns = bpf_ktime_get_ns() };
    __u32 copy_len = count < sizeof(st.prefix) ? count : sizeof(st.prefix);
    bpf_probe_read_user(st.prefix, ((copy_len - 1) & 0x3f) + 1, buf); // copy_len ∈ [16, 64]：先减 1 再掩码，校验器得到 [1, 64] 上界，且不会把 64 掩成 0
    bpf_map_update_elem(&active_http_reqs, &conn_key, &st, BPF_ANY);
    return 0;
}
```

### 1.2 六类主流 L7 协议推断机制与 HTTP/2 HPACK 动态表失步难题

一旦从无状态的 `HTTP/1.1` 迈入二进制多路复用与数据库私有协议，单纯嗅探单包前缀便会遭遇 TCP 粘包拆包、并发流交织与压缩字典同步三大硬骨头。下图 `fig-02` 汇总了生产探针解析四组核心协议族的帧定界特征、中途挂载盲区与每连接 BPF Map 状态开销：

![有状态多路复用协议在中途挂载时面临动态表失步](assets/04-ebpf-zero-code-telemetry/fig-02.svg)

逐类拆解图 `fig-02` 中的协议状态边界：

1. **`HTTP/1.1`（顺序流水线，单连接槽位 `64 B`）**：请求以 ASCII `GET `、`POST ` 起始，响应以 `HTTP/1.1 200` 起始。禁用 Pipelining 时单 `{tgid, fd}` 同一时刻仅一笔在途请求，`LRU_HASH` 仅存 `64 B` 队首时间戳与路由前缀，任意时刻挂载首包即识。
2. **`HTTP/2` 与 `gRPC`（多路复用 + 动态压缩，单流槽位 `256 B`）**：RFC 9113 定义每帧以定长 `9 B` 二进制帧头起始（`24 bit` 长度 + `8 bit` 类型 + `8 bit` 标志 + `1 bit` 保留 + `31 bit` `StreamID`）[[7]](https://datatracker.ietf.org/doc/html/rfc9113)。探针按 `{tgid, fd, stream_id}` 维护 `256 B` 流槽位，从 `HEADERS` 帧计时至带 `END_STREAM`（`0x1`）的末帧（gRPC 在末尾 Trailer 帧携带 `grpc-status`）[[4]](https://grafana.com/docs/beyla/latest/) [[7]](https://datatracker.ietf.org/doc/html/rfc9113)。其最大硬伤是 中途挂载下的 HPACK 动态表失步：RFC 7541 采用 `61` 项静态表加每连接默认 `4096 B` 的有状态动态表压缩请求头 [[7]](https://datatracker.ietf.org/doc/html/rfc9113) [[8]](https://datatracker.ietf.org/doc/html/rfc7541)。若长连接早已建连并将 `:path: /pay.OrderService/Create` 编入动态表索引 `62`，后续 RPC 仅发送单字节 `0xbe`；半途重启挂载的 DaemonSet 因漏掉建连首个字面量帧，本地 `4096 B` 动态表为空，导致 `rpc.method` 退化为 `unknown` [[8]](https://datatracker.ietf.org/doc/html/rfc7541)，须靠服务端 `MAX_CONNECTION_AGE` 定期重建连接自愈。
3. **`MySQL` 与 `PostgreSQL`（包头定界与预处理盲区，单连接槽位 `128 B`）**：MySQL 以 `4 B` 包头起始（`3 B` 长度 + `1 B` 序号），序号 `0` 且首字节 `0x03`（`COM_QUERY`）开启计时，收到 `0x00`（OK）、`0xff`（ERR）或 `0xfe`（EOF）闭合 `128 B` 事务状态槽 [[9]](https://dev.mysql.com/doc/dev/mysql-server/latest/page_protocol_basic_packets.html)；PostgreSQL v3.0 以 `5 B` 帧头（`1 B` 类型如 `'Q'`/`'P'` + `4 B` 长度）配响应 `'Z'`（`ReadyForQuery`）闭合 [[10]](https://www.postgresql.org/docs/current/protocol-message-formats.html)。若中途挂载漏掉建连期的 `COM_STMT_PREPARE`，后续二进制 `COM_STMT_EXECUTE` 包内仅有 `stmt_id` 而无原始 SQL 文本（OBI 文档也写明：探针启动前创建的预处理语句可能拿不到查询文本）[[30]](https://opentelemetry.io/docs/zero-code/obi/configure/export-data/)。
4. **`Redis` 与 `Kafka`（管道队列与关联 ID，单连接槽位 `96 B`）**：Redis RESP 凭 `*`/`$`/`+`/`-` 前缀定界 [[11]](https://redis.io/docs/latest/develop/reference/protocol-spec/)，无请求 ID，Pipeline 并发时须在 `96 B` 管道深度计数槽内维护 FIFO 队列，丢包错位即清空重同步 [[6]](https://deepflow.io/docs/zh/about/overview/)；Kafka 头内含显式 `32 bit` `CorrelationId` [[12]](https://kafka.apache.org/protocol/)，可直接按 `{tgid, fd, correlation_id}` 精准配对请求与响应。

> **源头防高基数铁律**：提取出的原始 URL 或 SQL 切勿直接写入时序标签（动态 ID 会撑大倒排索引，见 [OBS-06](./06-tsdb-gorilla-internals.md) 与 `OBS-07`）。OBI / `Grafana Beyla` 的路由装饰器默认用 `heuristic` 模式，把含数字或 ASCII 字母以外字符、或不像单词的路径段替换为 `*`（如 `/api/v2/users/*/orders/*`），也可用 `patterns` 显式归一为 `/user/{id}` 这类路由 [[29]](https://opentelemetry.io/docs/zero-code/obi/configure/routes-decorator/)；SQL 全文属性 `db.query.text` 默认不导出，需显式开启 [[31]](https://opentelemetry.io/docs/zero-code/obi/configure/metrics-traces-attributes/)。

---

## 第 2 章 · 内核到用户态高速通道：RingBuf 无锁单环架构与突发吞吐算术

内核探针闭合的每条遥测事件都需经共享内存异步投递给用户态 Agent。通道选型或容量失算，轻则在微突发期静默丢弃慢错样本造成假绿灯，重则在百核宿主机上锁死数百兆不可交换内核页。

### 2.1 `BPF_MAP_TYPE_RINGBUF` vs `PERF_EVENT_ARRAY`：为什么每核缓冲必然退场

Linux `5.8` 之前，`BPF_MAP_TYPE_PERF_EVENT_ARRAY`（Linux `4.3`）是标准事件通道 [[2]](https://docs.kernel.org/bpf/index.html) [[13]](https://docs.kernel.org/bpf/ringbuf.html)，但其每核独立环形缓冲设计在多核遥测下存在三处硬伤。图 `fig-03` 对比了两代通道在 `128` 核机器上的差异：

![单环共享 RingBuf 消除跨核内存乘积与跨核事件乱序](assets/04-ebpf-zero-code-telemetry/fig-03.svg)

1. **消除核数乘积内存浪费与单核偏斜丢包**：在 `128` 核宿主机上，为防热点核突发溢出，`PERF_EVENT_ARRAY` 往往每核配 `4 MiB`，空载即锁死 $`128 \times 4\text{ MiB} = 512\text{ MiB}`$ 内存；且 CPU `0` 满 `4 MiB` 丢包时无法借用其余 `127` 核的空闲页 [[13]](https://docs.kernel.org/bpf/ringbuf.html)。Linux `5.8` 引入的多生产者单消费者（MPSC）全局单环 `BPF_MAP_TYPE_RINGBUF` 让 `128` 核共享单个 `16 MiB` 缓冲池，内存直降 `96.9%` 且抗局部突发能力倍增 [[13]](https://docs.kernel.org/bpf/ringbuf.html)。
2. **`reserve / submit` 原地零额外拷贝写入**：`bpf_perf_event_output()` 须先在 `512 B` 栈或中转 Map 拼好结构体再额外拷贝 `1` 次；而 `bpf_ringbuf_reserve()` 直接原子预留共享环槽位返回受控指针，原地写入字段后 `bpf_ringbuf_submit()` 翻转标志位即对用户态可见，满槽则无阻塞返回 `NULL` [[13]](https://docs.kernel.org/bpf/ringbuf.html)。
3. **原子偏移根治跨核事件乱序**：同一请求常在 CPU `3` 发出、在 CPU `19` 收包返回；每核独立环轮询会导致响应早于请求到达用户态。`BPF_MAP_TYPE_RINGBUF` 的生产者计数在自旋锁下串行推进，预留顺序即交付顺序（提交本身无锁，记录要等此前预留的记录都提交后才对消费者可见）；数据区在虚拟内存里背靠背映射两次，回绕的记录也保持连续，且只在消费者已追上时才发通知，省掉多余唤醒 [[13]](https://docs.kernel.org/bpf/ringbuf.html)。

```c
// 示意：使用 BPF_MAP_TYPE_RINGBUF 原地零拷贝预留并在满载时显式累加自监控丢包计数
struct l7_span_event {
    __u64 start_ns;
    __u64 dur_ns;
    __u32 pid;
    __u16 status_code;
    __u8  proto;
    char  route_prefix[233]; // 凑齐整条定长 256 B 事件
};

struct {
    __uint(type, BPF_MAP_TYPE_RINGBUF);
    __uint(max_entries, 16 * 1024 * 1024); // 16 MiB 全局单环，必须为页大小(4096 B)的 2 的幂倍数
} l7_events SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
    __uint(max_entries, 1);
    __type(key, __u32);
    __type(value, __u64);
} ringbuf_drops SEC(".maps");

static __always_inline void emit_span(__u64 s_ns, __u64 d_ns, __u16 code) {
    struct l7_span_event *ev = bpf_ringbuf_reserve(&l7_events, sizeof(*ev), 0);
    if (!ev) { // 缓冲满槽立即非阻塞返回 NULL，严禁自旋等待，仅将每核丢包计数 +1
        __u32 zero = 0;
        __u64 *drops = bpf_map_lookup_elem(&ringbuf_drops, &zero);
        if (drops) (*drops)++;
        return;
    }
    ev->start_ns = s_ns;
    ev->dur_ns   = d_ns;
    ev->pid      = bpf_get_current_pid_tgid() >> 32;
    ev->status_code = code;
    bpf_ringbuf_submit(ev, 0); // 0 代表采用内核自适应唤醒策略 BPF_RB_NO_WAKEUP/FORCE_WAKEUP 自动判定
}
```

### 2.2 `RingBuf` 零丢包容量算术与 `arith.py ringbuf` 四档复算

`BPF_MAP_TYPE_RINGBUF` 满槽即丢，容量过小会在微突发或用户态 Agent 发生 GC / CFS 节流的 `100`～`200 ms` 窗口内成片丢弃慢请求；盲目设成 `512 MiB` 又会挤占业务物理内存。

用流体排队模型定界（见 `tools/arith.py ringbuf`）：设突发期事件峰值产生速率为 $`R_{\text{burst}}`$（条/s），用户态持续排空速率为 $`R_{\text{drain}}`$（条/s），微突发窗口为 $`T_{\text{burst}}`$（`ms`），单事件平均字节为 $`B_{\text{ev}}`$（`B`；环内每条记录另有 `8 B` 头，严格计算应取事件长度加 `8 B`），则净积压事件数 $`N_{\text{backlog}}`$ 与原始积压体积 $`M_{\text{raw}}`$ 为：

$$N_{\text{backlog}} = \max\!\left(0,\, R_{\text{burst}} - R_{\text{drain}}\right) \times \frac{T_{\text{burst}}}{1000}, \qquad M_{\text{raw}} = N_{\text{backlog}} \times B_{\text{ev}}$$

内核要求 `BPF_MAP_TYPE_RINGBUF` 的 `max_entries` 至少一页（`4096 B`）且严格为 `2` 的整次幂字节数 [[13]](https://docs.kernel.org/bpf/ringbuf.html)，最小零丢包容量 $`M_{\text{ring}}`$ 为：

$$M_{\text{ring}} = 2^{\left\lceil \log_2 \max(4096,\, \lceil M_{\text{raw}} \rceil) \right\rceil}$$

取基线 $`R_{\text{drain}} = 200,000`$ 条/s、$`T_{\text{burst}} = 200\text{ ms}`$、定长 $`B_{\text{ev}} = 256\text{ B}`$。代入标准突发 $`R_{\text{burst}} = 500,000`$ 条/s：净积压 $`(500,000 - 200,000) \times 0.2 = 60,000`$ 条，计入内核给每条记录加的 `8 B` 头，原始体积 $`60,000 \times 264\text{ B} = 15,840,000\text{ B} \approx 15.11\text{ MiB}`$，向上取 `2` 的幂得 `16.00 MiB`（`16,777,216 B`）。调用 `tools/arith.py ringbuf` 复算四档水位，对应图 `fig-04`：

```bash
$ python3 tools/arith.py ringbuf 300000 200000 200 256
backlog 20,000 events (5.04 MiB incl. 8 B record headers), ringbuf power-of-two 8.00 MiB
$ python3 tools/arith.py ringbuf 500000 200000 200 256
backlog 60,000 events (15.11 MiB incl. 8 B record headers), ringbuf power-of-two 16.00 MiB
$ python3 tools/arith.py ringbuf 800000 200000 200 256
backlog 120,000 events (30.21 MiB incl. 8 B record headers), ringbuf power-of-two 32.00 MiB
$ python3 tools/arith.py ringbuf 1500000 200000 200 256
backlog 260,000 events (65.46 MiB incl. 8 B record headers), ringbuf power-of-two 128.00 MiB
```

![净突发积压向上取 2 的幂锁死 RingBuf 零丢包水位](assets/04-ebpf-zero-code-telemetry/fig-04.svg)

- **常规业务节点（峰值 `300,000`～`500,000` 条/s）**：原始积压 `5.04 MiB`（`20,000` 条，对齐 `8.00 MiB`）至 `15.11 MiB`（`60,000` 条，对齐 `16.00 MiB`），默认配 `16.00 MiB`（`16 MiB`）即可抗住 `200 ms` 突发；
- **高密网关节点（峰值 `800,000`～`1,500,000` 条/s）**：积压升至 `30.21 MiB`（`120,000` 条，对齐 `32.00 MiB`）与 `65.46 MiB`（`260,000` 条）；洪峰档只比 `64 MiB` 多出约 `1.5 MiB`，却因此要对齐到 `128 MiB`，不计 `8 B` 记录头会误配成 `64 MiB` 而丢包。注意公式前提是稳态均值 $`\bar{R}_{\text{prod}} < R_{\text{drain}}`$；若稳态长期超过 `200,000` 条/s 排空上限，扩再大也必满溢出，必须改走内核态直方图聚合或连接抽样。

---

## 第 3 章 · 无代理无私钥捕获 TLS 明文：OpenSSL `uprobe`、Go 寄存器 ABI 与协程扩栈陷阱

集群启用 TLS 1.3 与 mTLS（见 [`SRE-Security`](https://zyaochen.github.io/sre-security/)）后，导出 `SSLKEYLOGFILE` 违反密钥隔离合规，额外部署 Sidecar 又引入双跳代理税。eBPF `uprobe` / `uretprobe` 无需触碰私钥，直接在进程调用加解密库的明文内存边界截取载荷 [[3]](https://opentelemetry.io/docs/zero-code/obi/) [[5]](https://docs.px.dev/about-pixie/what-is-pixie/)。

### 3.1 OpenSSL `SSL_write / SSL_read` 两阶段指针暂存机制

动态链接 `libssl.so`（OpenSSL `1.1.1` / `3.x`）的 C++、Rust、Python 与 Nginx 等进程，明密文边界收敛在两个标准 C ABI 函数上 [[15]](https://docs.openssl.org/master/man3/SSL_read/) [[25]](https://blog.px.dev/ebpf-openssl-tracing/)；BoringSSL 几乎总是静态链接、OpenSSL 也可能被静态链接，这时要对二进制自身的符号挂探针 [[26]](https://blog.px.dev/ebpf-tls-tracing-past-present-future/)：`SSL_write(ssl, buf, num)` 与 `SSL_read(ssl, buf, num)`（x86_64 下前三个参数依次存 `RDI`、`RSI`、`RDX`，返回值存 `RAX`）。图 `fig-05` 展示了出向写与入向读的不对称捕获时序：

![在加密库边界暂存缓冲区指针即可免私钥捕获 TLS 明文](assets/04-ebpf-zero-code-telemetry/fig-05.svg)

1. **出向写路径（入口直读）**：调用 `SSL_write(ssl, buf, num)` 时尚未执行 `AES-GCM` 加密，`RSI` 指向的 `buf` 即为明文，后续才经内核 `sendmsg` 发密文；入口 `uprobe` 直接截取前 `256 B` 写入 `RingBuf` [[15]](https://docs.openssl.org/master/man3/SSL_read/)。
2. **入向读路径（入口存指针 + 返回拷明文）**：`SSL_read(ssl, buf, num)` 入口处内核 `recvmsg` 尚未收包解密，`buf` 为空；而 `uretprobe` 返回时寄存器只剩字节数 `ret > 0`，入口 `buf` 地址早被覆盖。探针须在入口以 `pid_tgid` 为键将 `buf` 存入 `active_ssl_read_args` Map，待 `uretprobe` 返回校验 `ret > 0` 后取出 `buf` 拷出前 `256 B` 解密明文并删键 [[25]](https://blog.px.dev/ebpf-openssl-tracing/) [[15]](https://docs.openssl.org/master/man3/SSL_read/)。

```c
// 示意：OpenSSL SSL_read 入口暂存 buf 地址，uretprobe 返回时按 ret > 0 拷出前 256 B 明文
struct ssl_read_args {
    const char *buf;
    __u64 enter_ns;
};

struct {
    __uint(type, BPF_MAP_TYPE_LRU_HASH);
    __uint(max_entries, 32768);
    __type(key, __u64); // pid_tgid
    __type(value, struct ssl_read_args);
} active_ssl_read_args SEC(".maps");

SEC("uprobe/SSL_read")
int BPF_UPROBE(probe_ssl_read_enter, void *ssl, const char *buf, int num) {
    __u64 pid_tgid = bpf_get_current_pid_tgid();
    struct ssl_read_args args = { .buf = buf, .enter_ns = bpf_ktime_get_ns() };
    bpf_map_update_elem(&active_ssl_read_args, &pid_tgid, &args, BPF_ANY);
    return 0;
}

SEC("uretprobe/SSL_read")
int BPF_URETPROBE(probe_ssl_read_exit, int ret) {
    __u64 pid_tgid = bpf_get_current_pid_tgid();
    struct ssl_read_args *args = bpf_map_lookup_elem(&active_ssl_read_args, &pid_tgid);
    if (!args) return 0;

    if (ret > 0) {
        struct tls_chunk_event *ev = bpf_ringbuf_reserve(&tls_events, sizeof(*ev), 0);
        if (ev) {
            __u32 copy_len = (__u32)ret < 256 ? (__u32)ret : 256;
            ev->len = copy_len;
            bpf_probe_read_user(ev->payload, ((copy_len - 1) & 0xff) + 1, args->buf); // ret > 0 时 copy_len ∈ [1, 256]：先减 1 再掩码，避免把 256 掩成 0
            bpf_ringbuf_submit(ev, 0);
        }
    }
    bpf_map_delete_elem(&active_ssl_read_args, &pid_tgid);
    return 0;
}
```

### 3.2 为什么 `uprobe` 耗时 `1–3 μs`？双软中断机制与 Go `2 KiB` 协程扩栈禁区

沿用 Tracepoint「近乎零开销」的心智上线 TLS `uprobe`，常在网关节点瞬间烧满物理核。图 `fig-06` 拆解了 `1–3 μs` 与 `50–100 ns` 相差一个数量级的根源 [[16]](https://lwn.net/Articles/499190/) [[24]](https://github.com/deepflowio/deepflow/blob/main/agent/src/ebpf/docs/probes-and-maps.md)：

![uprobe 触发两次软中断陷入使单次开销升至微秒级](assets/04-ebpf-zero-code-telemetry/fig-06.svg)

1. **命中 `0xcc` 断点陷入 `#BP`**：挂载 `uprobe` 时，内核按写时复制将目标函数首字节替换为 `int3`（`0xcc`），线程执行至此触发 `#BP` 硬件异常，保存 `pt_regs` 陷入内核执行入口 BPF 程序 [[16]](https://lwn.net/Articles/499190/)。
2. **XOL 线外单步与二次陷入**：为安全执行原首条指令，内核在目标地址空间映射 XOL 单步槽，开启 `EFLAGS.TF` 返回用户态执行原指令后触发第二次 `#DB` 单步异常重回内核修正 `RIP` [[16]](https://lwn.net/Articles/499190/)。叠加 `uretprobe` 返回跳板（Linux `6.11` 在 x86_64 引入 `uretprobe()` 系统调用替代跳板陷阱，让返回探针最多提速约 `30%`，但旧版容器默认 `seccomp` 白名单若未放行该系统调用会导致被追踪进程异常终止 [[17]](https://lwn.net/Articles/1005662/)），全链路仍需 `1–3 μs`。

观测 Go 原生二进制（静态链接 `crypto/tls.(*Conn).Read` / `Write`，不经 `libssl.so`）时，还须跨越三道专属硬障 [[18]](https://github.com/golang/go/blob/master/src/cmd/compile/abi-internal.md) [[19]](https://github.com/iovisor/bcc/issues/1320#issuecomment-407927542)：

- **Go `1.17+` 寄存器 ABI**：参数不再压栈，x86_64 前 `9` 个整型参数依次走 `RAX`、`RBX`、`RCX`、`RDI`、`RSI`、`R8`～`R11` [[18]](https://github.com/golang/go/blob/master/src/cmd/compile/abi-internal.md)。`(*Conn).Read(b []byte)` 中 `RAX` 为 `c`，切片拆为 `RBX`（`array`）、`RCX`（`len`）、`RDI`（`cap`），探针须解析 ELF 符号表并按编译器版本适配偏移 [[19]](https://github.com/iovisor/bcc/issues/1320#issuecomment-407927542)。
- **协程跨线程迁移**：`Read` 阻塞唤醒后 Goroutine 可能迁往另一系统线程 M'，暂存 `buf` 的键须从 `R14` 寄存器读取 `runtime.g` 结构体的 `goid`，以 `{tgid, goid}` 配对 [[18]](https://github.com/golang/go/blob/master/src/cmd/compile/abi-internal.md) [[19]](https://github.com/iovisor/bcc/issues/1320#issuecomment-407927542)。
- **`2 KiB` 动态扩栈触发 `uretprobe` 崩溃**：Go 协程初始栈很小（默认 `2 KiB`，Go `1.19` 起按历史平均用量分配）[[27]](https://go.dev/doc/go1.19)；触发 `runtime.morestack` 倍增搬迁新栈时，`uretprobe` 已把栈上的返回地址换成跳板地址，栈被搬动后返回现场随之错乱，进程几乎每次扩缩栈都会崩溃 [[19]](https://github.com/iovisor/bcc/issues/1320#issuecomment-407927542)。因此 Go 二进制不得挂载内核 `uretprobe`，需在加载期反汇编定位函数内全部 `RET`（`0xc3`，带立即数的为 `0xc2`）指令偏移，逐点挂载普通 `uprobe` 读取 `RAX` 返回值 [[19]](https://github.com/iovisor/bcc/issues/1320#issuecomment-407927542)。

---

## 第 4 章 · 跨内核可移植性与安全门禁：BTF `CO-RE` 重定位与 Verifier 边界

混合云宿主机常横跨 `5.15`、`6.1`、`6.6` 等不同内核，`task_struct` 与 `sock` 字段偏移各异。早期 BCC 方案被迫在每台节点的容器里打包笨重的 Clang/LLVM 编译工具链与内核头文件、在目标机上现场编译 [[21]](https://nakryiko.com/posts/bpf-core-reference-guide/)。

### 4.1 BTF 类型去重与 `libbpf CO-RE` 加载期字段重定位

BTF 与 `CO-RE`（Compile Once – Run Everywhere）彻底剥离了运行时编译器依赖 [[20]](https://docs.kernel.org/bpf/btf.html) [[21]](https://nakryiko.com/posts/bpf-core-reference-guide/)，流程见图 `fig-07`：

![BTF 重定位让单份字节码跨内核版本免编译运行](assets/04-ebpf-zero-code-telemetry/fig-07.svg)

1. **`/sys/kernel/btf/vmlinux`（约 `4 MiB`）**：开启 `CONFIG_DEBUG_INFO_BTF=y` 时，`pahole` 把 DWARF 类型信息转换并去重为紧凑的自描述内核类型表常驻暴露 [[20]](https://docs.kernel.org/bpf/btf.html)（BTF 去重算法作者 2018 年在其内核上实测：约 `124 MB` DWARF 类型数据压到约 `1.5 MB`）[[33]](https://nakryiko.com/posts/btf-dedup/)。
2. **编译期记录重定位（`clang -O2 -g`）**：CI 基于 `vmlinux.h` 与 `BPF_CORE_READ` 宏，用 `clang -O2 -g -target bpf` 生成 `.bpf.o`，将字段访问链记入 `.BTF.ext` 节 [[21]](https://nakryiko.com/posts/bpf-core-reference-guide/)。
3. **加载期偏移重写**：`libbpf` 或 `cilium/ebpf` 比对 `.bpf.o` 与宿主机 `vmlinux` BTF，在调用 `BPF_PROG_LOAD` 前自动改写指令中的字段字节偏移量 [[21]](https://nakryiko.com/posts/bpf-core-reference-guide/)。

### 4.2 内核 Verifier 静态校验：`512 B` 栈帧与 `1,000,000` 条指令上限

Ring 0 零崩溃底线由 BPF Verifier 在加载期静态证明 [[22]](https://docs.kernel.org/bpf/verifier.html)：

- **有界循环与 `1,000,000` 条指令天花板**：Linux `5.2+` 将全分支模拟校验上限提至 `1,000,000` 条指令（`5.3` 支持有界循环，`5.17` 引入 `bpf_loop()`）[[28]](https://docs.kernel.org/bpf/bpf_design_QA.html)。解析首部循环必须带编译期常数上界或位掩码截断（如 `len &= 0xff`），否则越过 `1,000,000` 条上限直接拒载。
- **`512 B` 栈帧红线**：单帧栈空间上限 `512 B`（`6.x` 内核；当前内核文档写明 x86-64 / arm64 JIT 支持大栈时整条调用链最多可用 `2 KiB`，解释器路径仍是 `512 B`）[[28]](https://docs.kernel.org/bpf/bpf_design_QA.html)，大结构体一律借道 `PERCPU_ARRAY` 或在 `RINGBUF` 槽位原地构造。
- **指针判空与缺页容错**：`bpf_map_lookup_elem()` 返回指针未判空即访问必报 `invalid mem access`；读用户态内存必须走缺页安全容错的 `bpf_probe_read_user()` [[22]](https://docs.kernel.org/bpf/verifier.html)。

---

## 第 5 章 · 探针生产开销门禁、分级熔断树与典型故障复盘

零侵入绝不等于零成本（cgroup 限流机制见 [`SRE-System`](https://zyaochen.github.io/sre-system/)）。按 5.1 节的算例，缺乏预算护栏的 TLS 探针在 `400k RPS` 的 `8` vCPU 节点上可吃掉 `10%`～`28%` 整机算力。

### 5.1 `8` vCPU 节点 CPU 预算算术：为什么 `80k RPS` 是 TLS `uprobe` 的生死线

设宿主机拥有 $`C`$ 个逻辑核（每秒可用时间 $`C \times 10^9\text{ ns}`$），节点请求吞吐为 $`R_{\text{rps}}`$（RPS），单请求触发探针总耗时为 $`c_{\text{req}}`$（`ns`/请求），则整机 CPU 占比 $`U_{\text{ebpf}}`$ 为：

$$U_{\text{ebpf}} = \frac{R_{\text{rps}} \times c_{\text{req}}}{C \times 10^9} \times 100\%$$

以 `8` vCPU（$`C = 8`$）节点、每请求收发触发 `2` 次探针事件、生产硬门禁 整机 CPU `<2.0%` 为准，对比三类路径在 `10k RPS`（`10,000 RPS`）、`50k RPS`（`50,000 RPS`）、`100k RPS`（`100,000 RPS`）、`200k RPS`（`200,000 RPS`）与 `400k RPS`（`400,000 RPS`）下的开销（纵轴 `0%`～`30%`），见图 `fig-08`：

![高频 TLS uprobe 在八万 RPS 处击穿 2% CPU 预算红线](assets/04-ebpf-zero-code-telemetry/fig-08.svg)

1. **Tracepoint 套接字探针（`75 ns`/次，即 **`150 ns/请求`）：五档吞吐下 CPU 占比依次为 `0.02%`、`0.09%`、`0.19%`、`0.38%` 与 `0.75%`，跑满 `400k RPS` 仍远低于 `2.0%`，可全量常驻。
2. **TLS `uprobe` 截断 `256 B`（`1.0 μs`/次，即 **`2.0 μs/请求`）：五档占比依次为 `0.25%`、`1.25%`、`2.50%`、`5.00%` 与 `10.00%`。令 $`U_{\text{ebpf}} = 2.0\%`$ 解得临界吞吐 $`R_{\text{crit}} = (0.02 \times 8 \times 10^9) / 2000 = 80,000\text{ RPS}`$（`80k RPS`）。此外若未指定容器 PID 而全局挂载共享 `libssl.so`，同机非目标进程每次 `SSL_read` 也会先陷入 `0xcc` 再被 BPF 丢弃，白付微秒级陷入税。
3. **TLS `uprobe` 全拷 `16 KiB`（**`5.6 μs/请求`）：五档占比达 `0.70%`、`3.50%`、`7.00%`、`14.00%` 与 `28.00%`，不到 `30,000 RPS` 即违约并打爆 `16 MiB` `RingBuf`。

### 5.2 动态自监控与三级自动熔断降级树

为防探针反噬宿主（带外元监控见 [OBS-05](./05-meta-monitoring-plane.md)），控制面开启 `sysctl -w kernel.bpf_stats_enabled=1` [[23]](https://bpftool.dev/)，每 `15 s` 轮询 `run_time_ns` 与 `ringbuf_drops`。越过 CPU `<2.0%` 或 丢包 `<0.1%` 红线时，按图 `fig-09` 自动三级降级：

![探针开销或丢包越界时按三级熔断降级保业务稳定](assets/04-ebpf-zero-code-telemetry/fig-09.svg)

- **CPU 突破 `2.0%`**：卸载全局共享库 `uprobe` 改按目标 `PID` 精准挂载；单进程超 `80k RPS` 时在建连钩子开启 `10%` 新建五元组连接头部采样。
- **RingBuf 丢包 `>0.1%`**：突发超出 `16 MiB` 缓冲时，先将载荷裁剪至 `256 B`（丢弃响应体仅留状态码）；持续丢包超 `60 s` 则停发逐包事件，降级为纯内核态 `PERCPU_HASH` 直方图聚合。
- **目标异常或高危变更**：严禁对 Go 挂 `uretprobe`（锁定 `RET` 偏移探针）；遇异常立即触发一键 Kill-Switch 清理 `/sys/fs/bpf/`（`bpffs`）固定引用原子卸载字节码。

### 5.3 【示意】三起典型 eBPF 零侵入遥测故障复盘

1. **Go `1.21` 挂载 `uretprobe` 触发扩栈 `SIGSEGV` 重启风暴**：某自研 TLS 采集器对 Go `crypto/tls.(*Conn).Read` 挂载内核 `uretprobe`，晚高峰大量协程从 `2 KiB` 连续倍增搬迁栈帧时，被篡改的返回槽位引发 `SIGSEGV` 批量重启（同源机制见 bcc 社区对 Go 进程挂 `uretprobe` 崩溃的排查 [[19]](https://github.com/iovisor/bcc/issues/1320#issuecomment-407927542)）。门禁：CI 封禁对含 `.gosymtab` 二进制注册 `uretprobe`，强制改用 `RET` 指令偏移 `uprobe`。
2. **宿主机全局挂载 `libssl.so` 致网关节点 `18%` CPU 尖峰**：`8` vCPU 边缘节点为观测 `500 RPS` 后台容器误挂宿主机共享 `libssl.so` 全局 `uprobe`，同机动态链接同一 `libssl.so` 的 `300,000 RPS` 网关进程每次读写也都陷入 `#BP`/`#DB`，烧掉 `18%` CPU 使 P99 从 `8 ms` 涨至 `42 ms` [[16]](https://lwn.net/Articles/499190/)。门禁：`uprobe` 必绑目标 `PID` 并配 `2.0%` CPU 熔断。
3. **`128` 核机器沿用 `PERF_EVENT_ARRAY` 致单核丢包与负时延**：数据库代理在 `128` 核节点配每核 `4 MiB`（共 `512 MiB`）`PERF_EVENT_ARRAY`，RSS 绑核偏斜使前 `8` 核丢弃 `12%` 请求起始包，跨核返回的响应包错配历史请求算出虚假长尾与负时延 [[13]](https://docs.kernel.org/bpf/ringbuf.html)。门禁：全面切至 `16.00 MiB`～`32.00 MiB` 全局单环 `BPF_MAP_TYPE_RINGBUF`。

---

## 第 6 章 · Runbook：eBPF 零侵入探针排障、性能核验与安全止血清单

线上遭遇探针加载拒载、gRPC 路由变 `unknown`、节点软中断冲高或怀疑探针丢包时，按以下 12 项量化清单逐条核验 [[23]](https://bpftool.dev/)：

- [ ] **1. 核验宿主机内核版本与 `vmlinux` BTF 就绪度**：执行 `uname -r && ls -lh /sys/kernel/btf/vmlinux`。判据：生产承载 `RingBuf` 与 `CO-RE` 的内核版本 `≥ 5.8`，且 `/sys/kernel/btf/vmlinux` 文件存在（大小约 `3`～`6 MiB`）；缺失 BTF 的存量老内核须挂载外部 BTFHub 归档包或降级为纯网络层采集。
- [ ] **2. 开启 `bpf_stats_enabled` 精确核算探针整机 CPU 占比**：采集窗口期执行 `sysctl -w kernel.bpf_stats_enabled=1`，间隔 `15 s` 两次运行 `bpftool prog show --json` 计算 `Δrun_time_ns / (15e9 * $(nproc))`。判据：所有观测类 BPF 程序合计 CPU 占比硬限 `< 2.0%`（常态应 `< 0.8%`）；核查完毕若无需常驻微秒级分项统计可设回 `0` 省去每次调用 `15 ns` 时钟开销。
- [ ] **3. 监控 `BPF_MAP_TYPE_RINGBUF` 丢包率与积压水位**：执行 `bpftool map dump name ringbuf_drops` 并核对导出器 `ebpf_ringbuf_lost_events_total` 速率。判据：`5 min` 滑动窗口丢包率必须 `< 0.1%`（常态为 `0`）；偶发微突发丢包用 `python3 tools/arith.py ringbuf` 复算扩容至 `16.00 MiB` 或 `32.00 MiB`，稳态持续丢包则立即切内核态直方图聚合。
- [ ] **4. 严查全局无过滤 `libssl.so` `uprobe` 挂载**：执行 `bpftool perf show | grep uprobe` 检查挂载的 `pid` 字段。判据：高吞吐共享宿主机严禁出现 `pid -1`（全机无差别拦截）的 `libssl.so` 探针；必须绑定受控目标 `PID` 列表，且单节点 TLS `uprobe` 承载总吞吐控制在 `≤ 80k RPS`（`8` vCPU 折算值）以内。
- [ ] **5. 封禁针对 Go 二进制的内核 `uretprobe`**：检查 Go 服务探针日志与 `cat /sys/kernel/debug/tracing/uprobe_events`。判据：目标二进制含 `.gosymtab` 时，`r:`（return probe）挂载数必须恒为 `0`；返回捕获一律采用反汇编定位全部 `RET`（`0xc3`）指令偏移的入口 `p:` `uprobe`，根绝 `2 KiB` 协程扩栈崩溃。
- [ ] **6. 校验被观测 Go 二进制符号表与 ABI 元数据完整性**：对无指标产出的 Go 容器执行 `readelf -S /proc/<pid>/exe | grep -E 'symtab|gosymtab|gopclntab'`。判据：若构建参数误加 `-ldflags="-s -w"` 剥离了 `.symtab` 导致 `SSL/HTTP` 函数偏移解析失败，要求构建流水线移除 `-s` 保留符号表（运行时不占常驻物理内存 RSS）。
- [ ] **7. 诊断 HTTP/2 与 gRPC 中途挂载 `4096 B` HPACK 失步**：当重启 DaemonSet 后发现存量 gRPC 长连接的 `rpc.method` 大面积显示 `unknown` 时，抽查服务端连接存活时长。判据：为服务端配置合理的 `MAX_CONNECTION_AGE`（如 `10`～`30 min` 抖动轮转），迫使存量连接平滑重建握手以重新同步 `4096 B` HPACK 动态表。
- [ ] **8. 核查 BPF Map 内存锁死总量与僵尸连接泄漏**：执行 `bpftool map show` 汇总全部 `hash`、`lru_hash` 与 `ringbuf` 的 `bytes_memlock`。判据：单节点观测 DaemonSet 锁定的内核 Map 总内存硬限 `≤ 128 MiB`；凡保存连接五元组或 `active_ssl_read_args` 的表必须使用 `BPF_MAP_TYPE_LRU_HASH`，防止漏捕 `close` 事件填满表槽。
- [ ] **9. 捕获并排障 Verifier 加载拒载日志**：探针报 `permission denied` 或 `invalid mem access` 时，调高 `libbpf` 日志级别抓取校验器尾栈。判据：检查栈局部变量总和 `≤ 512 B`、循环具备常数掩码上界且总模拟指令数远离 `1,000,000` 红线、所有 Map 返回指针解引用前必带非空判定。
- [ ] **10. 审计 HTTP 路由与 SQL 语句高基数脱敏归一化**：抽检导出到 OTel Collector `4317` 端口的 `http.route` 与 `db.statement` 属性基数。判据：单服务 `http.route` 唯一值个数 `≤ 200`，路径内数字 ID / UUID 折叠率 `100%`，SQL 字面量参数必须全部替换为 `?` 防止慢散隐私泄露与时序基数爆炸。
- [ ] **11. 收敛 DaemonSet 容器最小 Linux Capabilities 权限**：审计 Kubernetes DaemonSet `securityContext`。判据：在 Linux `5.8+` 节点上清退粗暴的 `privileged: true` 与全能 `CAP_SYS_ADMIN`，按所开功能收敛到最小能力集：以 OBI 为例，应用可观测需 `CAP_BPF`、`CAP_PERFMON`、`CAP_SYS_PTRACE`（读 `/proc/<pid>/exe` 扫描符号）、`CAP_DAC_READ_SEARCH`、`CAP_CHECKPOINT_RESTORE` 与 `CAP_NET_RAW`，开启上下文传播再加 `CAP_NET_ADMIN`，`5.11` 以下内核还需 `CAP_SYS_RESOURCE` [[32]](https://opentelemetry.io/docs/zero-code/obi/security/)。
- [ ] **12. 演练 `bpffs` 紧急一键卸载 Kill-Switch**：每季度在预发集群执行止血脚本清除 `/sys/fs/bpf/<agent>/` 固定引用并终止采集进程，随后运行 `bpftool prog show` 复核。判据：从下发熔断指令到全节点观测类 BPF 程序与 `0xcc` 断点 `100%` 清零 的端到端耗时 `< 5 s`，且宿主业务零连接闪断。

## 延伸阅读

- 📎 [OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](./01-telemetry-math-histograms.md)：探针闭合请求耗时 $`\Delta t`$ 后，为什么应该聚合成指数分桶 Native Histogram 而非固定宽桶或均值。
- 📎 [OBS-02｜信号与采集｜OpenTelemetry 埋点与上下文传播：W3C TraceContext、异步跨线程断链、有界队列与零侵入自动注入](./02-otel-sdk-context.md)：对照应用内 SDK 埋点与 eBPF 零侵入探针的能力边界——何时仅靠 eBPF 兜底 RED 指标，何时必须在核心链路引入轻量 API 透传上下文。
- 📎 [OBS-03｜信号与采集｜采集网关流水线与背压控制：OTel Collector 批处理、memory_limiter 防 OOM、本地磁盘队列与一致性路由](./03-collector-pipeline-backpressure.md)：eBPF DaemonSet 从 `RingBuf` 组装出的 OTLP 流经本机 `4317` 端口交棒给 Collector 后的批处理、内存防爆与磁盘队列架构。
- 📎 [OBS-05｜信号与采集｜观测系统自身的独立故障域：Dead Man's Switch 心跳、带外控制面解耦、断网逃生通道与公开监控失明复盘](./05-meta-monitoring-plane.md)：当生产集群发生级联过载时，如何用独立带外通道监控 eBPF DaemonSet 采集底座健康度并远程触发降级开关。
- 📎 [OBS-06｜时序与高基数｜时序引擎内部解剖：Gorilla 双重增量与 XOR 压缩、倒排索引（Postings）、WAL 回放内存峰值与块合并](./06-tsdb-gorilla-internals.md)：为什么探针导出的路由与 SQL 标签必须严格控基数以保护下游 TSDB 倒排索引（持续剖析详见 `OBS-14`，全书公式速查见 [目录](./README.md) 与 `OBS-22`）。

## 参考文献

[1] Steven McCanne & Van Jacobson. The BSD Packet Filter: A New Architecture for User-level Packet Capture. USENIX Winter 1993 Conference Proceedings (1993) [https://www.tcpdump.org/papers/bpf-usenix93.pdf](https://www.tcpdump.org/papers/bpf-usenix93.pdf)

[2] Linux Kernel Documentation. BPF Documentation (2024) [https://docs.kernel.org/bpf/index.html](https://docs.kernel.org/bpf/index.html)

[3] OpenTelemetry Authors. OpenTelemetry eBPF Instrumentation (2025) [https://opentelemetry.io/docs/zero-code/obi/](https://opentelemetry.io/docs/zero-code/obi/)

[4] Grafana Labs. Grafana Beyla Documentation (2024) [https://grafana.com/docs/beyla/latest/](https://grafana.com/docs/beyla/latest/)

[5] Pixie Authors (CNCF). Pixie Overview — Pixie Documentation (2024) [https://docs.px.dev/about-pixie/what-is-pixie/](https://docs.px.dev/about-pixie/what-is-pixie/)

[6] DeepFlow Authors. DeepFlow Documentation — Zero-Code Observability for Cloud-Native Microservices via eBPF (2024) [https://deepflow.io/docs/zh/about/overview/](https://deepflow.io/docs/zh/about/overview/)

[7] Martin Thomson & Cory Benfield (Eds.). RFC 9113: HTTP/2 (IETF, 2022) [https://datatracker.ietf.org/doc/html/rfc9113](https://datatracker.ietf.org/doc/html/rfc9113)

[8] Roberto Peon & Hervé Ruellan. RFC 7541: HPACK: Header Compression for HTTP/2 (IETF, 2015) [https://datatracker.ietf.org/doc/html/rfc7541](https://datatracker.ietf.org/doc/html/rfc7541)

[9] MySQL Documentation. MySQL Client/Server Protocol — 4-Byte Packet Header and Command Phase Framing (2024) [https://dev.mysql.com/doc/dev/mysql-server/latest/page_protocol_basic_packets.html](https://dev.mysql.com/doc/dev/mysql-server/latest/page_protocol_basic_packets.html)

[10] PostgreSQL Global Development Group. PostgreSQL Frontend/Backend Protocol v3.0 — Message Formats (2024) [https://www.postgresql.org/docs/current/protocol-message-formats.html](https://www.postgresql.org/docs/current/protocol-message-formats.html)

[11] Redis Documentation. Redis Serialization Protocol (RESP2 / RESP3) Specification & Pipelining Semantics (2024) [https://redis.io/docs/latest/develop/reference/protocol-spec/](https://redis.io/docs/latest/develop/reference/protocol-spec/)

[12] Apache Kafka Documentation. Kafka Wire Protocol Guide — RequestHeader CorrelationId and RecordBatch Framing (2024) [https://kafka.apache.org/protocol/](https://kafka.apache.org/protocol/)

[13] Andrii Nakryiko & Linux Kernel Documentation. BPF ring buffer (2020) [https://docs.kernel.org/bpf/ringbuf.html](https://docs.kernel.org/bpf/ringbuf.html)

[14] Brendan Gregg. BPF Performance Tools: Linux System and Application Observability (Addison-Wesley, 2019) [https://www.brendangregg.com/bpf-performance-tools-book.html](https://www.brendangregg.com/bpf-performance-tools-book.html)

[15] OpenSSL Project. SSL_read_ex, SSL_read, SSL_peek_ex, SSL_peek — OpenSSL Manual (OpenSSL 3.x, 2024) [https://docs.openssl.org/master/man3/SSL_read/](https://docs.openssl.org/master/man3/SSL_read/)

[16] Jonathan Corbet. Uprobes in 3.5. LWN.net (2012) [https://lwn.net/Articles/499190/](https://lwn.net/Articles/499190/)

[17] Jonathan Corbet. The trouble with the new uretprobes (`uretprobe()` system call in Linux 6.11). LWN.net (2025) [https://lwn.net/Articles/1005662/](https://lwn.net/Articles/1005662/)

[18] Go Authors. Go internal ABI specification (`src/cmd/compile/abi-internal.md`) [https://github.com/golang/go/blob/master/src/cmd/compile/abi-internal.md](https://github.com/golang/go/blob/master/src/cmd/compile/abi-internal.md)

[19] Gianluca Borello. Comment on iovisor/bcc#1320 "Go crash with uretprobe" (2018) [https://github.com/iovisor/bcc/issues/1320#issuecomment-407927542](https://github.com/iovisor/bcc/issues/1320#issuecomment-407927542)

[20] Linux Kernel Documentation. BPF Type Format (BTF) (2024) [https://docs.kernel.org/bpf/btf.html](https://docs.kernel.org/bpf/btf.html)

[21] Andrii Nakryiko. BPF CO-RE (Compile Once – Run Everywhere) Reference Guide & Relocation Mechanics (2021) [https://nakryiko.com/posts/bpf-core-reference-guide/](https://nakryiko.com/posts/bpf-core-reference-guide/)

[22] Linux Kernel Documentation. eBPF verifier (2024) [https://docs.kernel.org/bpf/verifier.html](https://docs.kernel.org/bpf/verifier.html)

[23] Quentin Monnet & bpftool Maintainers. bpftool — A command-line tool to inspect and manage BPF objects (2024) [https://bpftool.dev/](https://bpftool.dev/)

[24] DeepFlow Authors. Probes — eBPF 探针清单与每事件开销参考（`agent/src/ebpf/docs/probes-and-maps.md`） [https://github.com/deepflowio/deepflow/blob/main/agent/src/ebpf/docs/probes-and-maps.md](https://github.com/deepflowio/deepflow/blob/main/agent/src/ebpf/docs/probes-and-maps.md)

[25] Omid Azizi. Debugging with eBPF Part 3: Tracing SSL/TLS connections. Pixie Labs Blog (2021) [https://blog.px.dev/ebpf-openssl-tracing/](https://blog.px.dev/ebpf-openssl-tracing/)

[26] Dom Delnano. eBPF TLS tracing: The Past, Present and Future. Pixie Labs Blog (2024) [https://blog.px.dev/ebpf-tls-tracing-past-present-future/](https://blog.px.dev/ebpf-tls-tracing-past-present-future/)

[27] Go Authors. Go 1.19 Release Notes (2022) [https://go.dev/doc/go1.19](https://go.dev/doc/go1.19)

[28] Linux Kernel Documentation. BPF Design Q&A [https://docs.kernel.org/bpf/bpf_design_QA.html](https://docs.kernel.org/bpf/bpf_design_QA.html)

[29] OpenTelemetry Authors. Configure OBI routes decorator [https://opentelemetry.io/docs/zero-code/obi/configure/routes-decorator/](https://opentelemetry.io/docs/zero-code/obi/configure/routes-decorator/)

[30] OpenTelemetry Authors. Configure OBI Prometheus and OpenTelemetry data export [https://opentelemetry.io/docs/zero-code/obi/configure/export-data/](https://opentelemetry.io/docs/zero-code/obi/configure/export-data/)

[31] OpenTelemetry Authors. Configure OBI metrics and traces attributes [https://opentelemetry.io/docs/zero-code/obi/configure/metrics-traces-attributes/](https://opentelemetry.io/docs/zero-code/obi/configure/metrics-traces-attributes/)

[32] OpenTelemetry Authors. OBI security, permissions, and capabilities [https://opentelemetry.io/docs/zero-code/obi/security/](https://opentelemetry.io/docs/zero-code/obi/security/)

[33] Andrii Nakryiko. BTF deduplication and Linux kernel BTF (2018) [https://nakryiko.com/posts/btf-dedup/](https://nakryiko.com/posts/btf-dedup/)

---

上一篇：[OBS-03｜信号与采集｜采集网关流水线与背压控制：OTel Collector 批处理、memory_limiter 防 OOM、本地磁盘队列与一致性路由](./03-collector-pipeline-backpressure.md) · [目录](./README.md) · 下一篇：[OBS-05｜信号与采集｜观测系统自身的独立故障域：Dead Man's Switch 心跳、带外控制面解耦、断网逃生通道与公开监控失明复盘](./05-meta-monitoring-plane.md)

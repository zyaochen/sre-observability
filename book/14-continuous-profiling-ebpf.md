# OBS-14｜持续剖析与关联｜全集群持续性能剖析：PMU 硬件采样、Frame Pointer vs DWARF/ORC/eBPF 栈回溯、JIT 符号化与低开销证明

> **一句话**：单机临时 `perf record` 永远赶不上 `90 s` 内自动消退的瞬态 CPU 尖峰；全集群持续剖析依靠硬件 PMU 溢出中断、`19 Hz`～`99 Hz` 质数采样频率与内核栈哈希原地折叠，把 `1000` 核集群内核采样开销压在 `0.034`～`0.891` 颗物理核（严守 `<1.0%` CPU 预算），并借 eBPF `.eh_frame` 查表与异步探针打通 C++/Rust、Go、JVM 与 Python/V8 的无偏调用栈。
>
> 🎯 **这篇文档解决什么问题**：指标与链路能定位哪个 Pod 在冲上 `98%` CPU 或哪条 RPC 变慢，却答不出哪行正则回溯、JSON 反射或锁自旋烧光算力；事后登录跑 `perf` 既错过短命毛刺，又因 Strip 剥离符号或省略帧指针只剩 `[unknown]`。本文从 Google-Wide Profiling（`GWP`）到 `Parca`、`Grafana Pyroscope` 与 `OpenTelemetry eBPF Profiler` 切入，拆解 `perf_event_open` 质数频率抗共振机制，用 `arith.py profile_cpu` 证明 `<1.0%` CPU 与带宽边界，对比 Frame Pointer、ORC、eBPF DWARF `.eh_frame`、JVM `AsyncGetCallTrace` 与解释器帧遍历，并落地 `20 B` `BuildID` 符号化、红蓝差分火焰图与全维排障规范。
>
> 使用方式：第 1 章复盘事后抓包盲区与四层底座；第 2 章拆解硬件 PMU、锁步共振与千核开销证明；第 3 章深挖跨语言栈回溯；第 4–5 章讲解 `BuildID` 符号服务、版本差分火焰图、Off-CPU 与 `512 KiB` 堆采样；线上排障直翻第 6 章 12 项 Runbook。公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **瞬态毛刺与版本慢退化要求剖析升级为 `7×24` 常驻信号**。线上触发 `90 s` 的 `98%` CPU 尖峰时，抓取评估与登录定位至少耗时 `130 s`，挂上 `perf record` 时负载早已跌回 `22%` [[1]](https://research.google/pubs/google-wide-profiling-a-continuous-profiling-infrastructure-for-data-centers/)；常驻采样才能随时回放历史时间窗。
- **采样频率禁设 `100 Hz`、`250 Hz`、`1000 Hz`，统一锁定 `19 Hz` 或 `99 Hz` 互质/质数频并加周期抖动**。固定 `100 Hz`（`10.0 ms`）会与 `100 Hz`/`1000 Hz` 定时器锁步共振，把占 `5%`（`0.5 ms`）的定时任务虚标成 `100%` [[1]](https://research.google/pubs/google-wide-profiling-a-continuous-profiling-infrastructure-for-data-centers/) [[7]](https://perf.wiki.kernel.org/index.php/Tutorial)；`99 Hz`（周期 `10.101 ms`，单步漂移 `0.101 ms`）在 `10 s` 内无偏采集 `990` 个独立点。
- **休眠核零中断配合内核栈哈希预聚合，使千核 `99 Hz` 内核开销低于 `0.09%` CPU**。`arith.py profile_cpu` 复算表明：`1000` 核跑 `99 Hz` 时，FP 回溯（`1.8 μs`）、eBPF DWARF（`4.5 μs`）、解释器遍历（`9.0 μs`）分别仅耗 `0.178` 核（`0.0178%`）、`0.446` 核（`0.0445%`）、`0.891` 核（`0.0891%`），整机总成本稳压在 `<1.0%`（`<10` 核）以内，千核摘要带宽仅 `3.168 MB/s` [[2]](https://www.parca.dev/docs/overview/) [[4]](https://opentelemetry.io/blog/2024/profiling/)。
- **`-fno-omit-frame-pointer` 与 eBPF `.eh_frame` 查表在生产环境互补共存**。Fedora `38+` 与 Ubuntu `24.04` 默认恢复 `rbp`/`x29` 换取 `1.8 μs` 极速遍历 [[9]](https://fedoraproject.org/wiki/Changes/fno-omit-frame-pointer) [[10]](https://ubuntu.com/blog/ubuntu-performance-engineering-with-frame-pointers-by-default)；存量省略 FP 的 C++/Rust 二进制则靠 eBPF 二分检索 ELF `.eh_frame` 段免重编译展开 [[11]](https://dwarfstd.org/doc/DWARF5.pdf) [[12]](https://www.polarsignals.com/blog/posts/2022/11/29/dwarf-based-stack-walking-using-ebpf)。
- **多语言运行时需规避 Safepoint 偏差与解释器遮蔽，并用 `20 B` `BuildID` 剥离 `202 MiB` 调试表**。JVM 须用 `AsyncGetCallTrace` 或 `-XX:+PreserveFramePointer` [[15]](https://dl.acm.org/doi/10.1145/1806596.1806618) [[16]](https://github.com/async-profiler/async-profiler) [[17]](https://netflixtechblog.com/java-in-flames-e763b3d32166)；Python/V8 由 eBPF 直读 `PyFrameObject` [[18]](https://github.com/open-telemetry/opentelemetry-ebpf-profiler)；容器仅发 `18 MiB` 瘦镜像，云端凭 `20 B` SHA-1 `BuildID` 还原行号 [[19]](https://sourceware.org/elfutils/Debuginfod.html)。

本文把全书四维度落到代码行级遥测：**信号保真与口径**消除定时共振、断栈与 Safepoint 偏差；**采集背压与隔离**借硬件 PMU 锁死 `<1.0%` CPU 上限；**高基数与存储引擎**靠内核哈希折叠与列式存储吸收全量调用栈；**信噪比与单位成本**凭差分火焰图在 `15 min` 内定界发版回归。

| 章节 | 回答的线上问题 | 核心机制与关键参数 | 首选核查手段 |
|---|---|---|---|
| 第 1 章 · 持续剖析底座 | 为什么告警响后再跑 `perf` 抓不到 `90 s` CPU 尖峰？ | `GWP`、`Parca`、`Pyroscope`、OTel Profiling 四层流水线 | 时间窗回放、守护进程自监控 |
| 第 2 章 · PMU 与开销证明 | 为何禁设 `100 Hz`？全集群常驻怎样证明吃不满 `1.0%` CPU？ | `perf_event_open`、`19/99 Hz` 质数频、`0.446` 核/`1000` 核 | `arith.py profile_cpu`、`bpftool` |
| 第 3 章 · 跨语言栈回溯 | 无帧指针 C++、JVM JIT 与 Python 为何在火焰图里断栈？ | `rbp`/`x29`、ORC、eBPF `.eh_frame`、`AsyncGetCallTrace` | `readelf -S`、`perf script` |
| 第 4 章 · 符号化与差分图 | 生产 Strip 镜像怎样还原行号？`v1.4.2` 涨 CPU 怎样秒级定位？ | `20 B` `BuildID`、`18 MiB` 瘦镜像、红蓝差分火焰图 | `readelf -n`、`debuginfod` |
| 第 5–6 章 · 全维剖析与清单 | 时延高但 CPU 空闲、内存慢漏怎么抓？线上如何防探针越界？ | Off-CPU `sched_switch`、`512 KiB` 堆采样、12 项 Runbook | `pprof`、`sysctl` 熔断演练 |

---

## 第 1 章 · 为什么事后 perf 抓不住 90 秒尖峰：从单机救火到全集群持续剖析

2010 年 Google 发表 Google-Wide Profiling（`GWP`）论文 [[1]](https://research.google/pubs/google-wide-profiling-a-continuous-profiling-infrastructure-for-data-centers/)，证实跨数据中心常驻硬件计数器采样仅需 **`0.01%`～`0.1%`** CPU 占空比即可每年节省数千颗物理核。随着 Linux `4.9` 引入 `BPF_PROG_TYPE_PERF_EVENT` [[5]](https://man7.org/linux/man-pages/man2/perf_event_open.2.html) [[8]](https://man7.org/linux/man-pages/man7/bpf-helpers.7.html)、`Parca` 落地列式 eBPF 剖析 [[2]](https://www.parca.dev/docs/overview/)、`Grafana Pyroscope` 融合对象存储与 FlameQL [[3]](https://grafana.com/docs/pyroscope/latest/)，以及 Elastic 捐赠 `opentelemetry-ebpf-profiler` 使 Profiling 成为 OpenTelemetry 第四支柱信号 [[4]](https://opentelemetry.io/blog/2024/profiling/)，全集群持续剖析已成为标准生产底座。

### 1.1 事后登录抓包的时序死结：90 秒瞬态尖峰与容器销毁盲区

设想交易网关某实例在 `0 s` 撞上病态正则回溯，Pod CPU 从 `22%` 瞬间飙至 **`98%`**，持续 **`90 s`** 后随上游退避自动回落至 **`22%`**。

![临时登录节点抓取 perf 永远晚于 90 秒瞬态尖峰恢复](assets/14-continuous-profiling-ebpf/fig-01.svg)

对照图 `fig-01` 的排障时间轴（`0 s`～`240 s`），人工串行救火注定扑空：

1. **告警评估滞后（`0 s` → `45 s`）**：指标每 `15 s` 抓取（见 [OBS-01](./01-telemetry-math-histograms.md) 与 [OBS-09](./09-promql-recording-burnrate.md)），叠加规则评估与 `for` 窗口，**`45 s`** 才发出告警。
2. **登录与容器定位（`45 s` → `130 s`）**：工程师过跳板机鉴权并定位宿主机 PID 至少再耗 `85 s`，而 **`90 s`** 时异常尖峰已彻底消退回 **`22%`**。
3. **空采与次生风险（`130 s` → `190 s`）**：**`130 s`** 启动 `perf record -F 99 -p <pid> -g -- sleep 60` 至 **`190 s`**（`240 s` 导出完毕），**`60 s`** 抓到的全是正常流量；若容器在尖峰期被探针驱逐销毁则现场全灭，而慌忙误敲 `-F 4000 --call-graph dwarf` 更会引发磁盘 I/O 风暴拖垮节点。

此外，单机临时剖析无法感知每次发版慢 `1.5%` 却在万核集群吞掉 `150` 核的「温水煮青蛙」退化，也无法打通 Java `jstack` 与 C 动态库、Linux 内核软中断之间的跨界调用栈。

### 1.2 全集群持续剖析四层架构：GWP、Parca、Pyroscope 与 OTel Profiling

常驻剖析抛弃了 `perf.data` 逐样本落盘路径，代之以内核原地折叠与云端离线符号化四层流水线 [[2]](https://www.parca.dev/docs/overview/) [[3]](https://grafana.com/docs/pyroscope/latest/) [[4]](https://opentelemetry.io/blog/2024/profiling/)。

![硬件 PMU 溢出中断与内核栈聚合把常驻开销压进 1%](assets/14-continuous-profiling-ebpf/fig-02.svg)

如图 `fig-02` 所示，四层职责严格解耦：

1. **硬件 PMU 层（Ring 0）**：每颗逻辑核通过 `perf_event_open` 编程硬件性能计数器 [[5]](https://man7.org/linux/man-pages/man2/perf_event_open.2.html)，按 **`19–99 Hz`** 质数频（避开 **`100 Hz`** / **`1000 Hz`** 节拍）触发溢出中断；`hlt` 休眠核不走时钟周期，**空闲核采样率为零**。
2. **eBPF 回溯层（`BPF_PROG`）**：中断就地执行原生栈展开（FP **`1.8 μs`** / DWARF **`4.5 μs`** [[12]](https://www.polarsignals.com/blog/posts/2022/11/29/dwarf-based-stack-walking-using-ebpf)）或 Python/V8 内存帧直读 [[18]](https://github.com/open-telemetry/opentelemetry-ebpf-profiler)，在内核哈希表对相同调用栈直接递增计数，省去逐次拷贝。
3. **节点代理层（DaemonSet）**：每 **`10 s`** 批量排空内核表 [[2]](https://www.parca.dev/docs/overview/)，读 `/proc/<pid>/maps` 归一化偏移并附加 **`20 B`** `BuildID`，字典压缩后上报（千核带宽仅 **`0.608–3.168 MB/s`**）。
4. **后端分析层（Server）**：存储 `pprof` [[20]](https://github.com/google/pprof/blob/main/proto/profile.proto) 或 OTLP 剖面 [[4]](https://opentelemetry.io/blog/2024/profiling/)，查询时凭 **`20 B`** `BuildID` 异步还原函数行号并生成 **`v1.4.1`** vs **`v1.4.2`** 差分火焰图 [[6]](https://queue.acm.org/detail.cfm?id=2927301)（与 [OBS-04](./04-ebpf-zero-code-telemetry.md) 网络探针互补）。

---

## 第 2 章 · PMU 硬件采样、质数频率防锁步与 <1% CPU 开销证明

业务团队评审持续剖析时最常追问：「每秒每核抓近百次调用栈，会不会拉高交易 P99 尾延迟？」以下从硬件中断路径、抗共振频率选型与 `arith.py` 确定性公式给出定量证明。

### 2.1 `perf_event_open` 硬件计数器：为什么用 `CPU_CYCLES` 配合不可屏蔽中断

生产环境优先采用硬件计数器 **`PERF_COUNT_HW_CPU_CYCLES`**，仅在屏蔽 vPMU 的受限云主机回退软件定时器 `PERF_COUNT_SW_CPU_CLOCK` [[5]](https://man7.org/linux/man-pages/man2/perf_event_open.2.html) [[7]](https://perf.wiki.kernel.org/index.php/Tutorial)：① **穿透关中断临界区**：`hrtimer` 软中断会被 `spin_lock_irqsave` 屏蔽推迟，引发归因偏移（Interrupt Shadow Bias）；而硬件 PMU 溢出触发**不可屏蔽中断（NMI）**（配合 Intel PEBS / AMD IBS），直击关中断锁自旋现场 [[24]](https://www.brendangregg.com/bpf-performance-tools-book.html)。② **真实指令周期口径**：在 AVX 降频或超线程争用下，周期计数比挂钟时间更忠实反映算力消耗。

守护进程遍历在线逻辑 CPU（`0 .. N_cores - 1`），逐核调用 `perf_event_open` 并绑定同一 eBPF 句柄 [[5]](https://man7.org/linux/man-pages/man2/perf_event_open.2.html)：

```c
// 示意：在每颗逻辑 CPU 上以 19 Hz 或 99 Hz 初始化 PMU 采样并挂载 eBPF 程序
#include <linux/perf_event.h>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <string.h>

int attach_pmu_profiler_on_cpu(int cpu_id, int bpf_prog_fd, __u64 sample_freq_hz) {
    struct perf_event_attr attr;
    memset(&attr, 0, sizeof(attr));
    attr.type = PERF_TYPE_HARDWARE;
    attr.size = sizeof(struct perf_event_attr);
    attr.config = PERF_COUNT_HW_CPU_CYCLES;
    attr.sample_freq = sample_freq_hz;      // 锁定 19 Hz 或 99 Hz，严禁设 100 / 250 / 1000 Hz！
    attr.freq = 1;                          // 内核随睿频自动调节溢出步长 sample_period

    int pmu_fd = syscall(__NR_perf_event_open, &attr, -1, cpu_id, -1, PERF_FLAG_FD_CLOEXEC);
    if (pmu_fd < 0) {                       // 虚拟化未透传 PMU 时回退软件时钟
        attr.type = PERF_TYPE_SOFTWARE;
        attr.config = PERF_COUNT_SW_CPU_CLOCK;
        pmu_fd = syscall(__NR_perf_event_open, &attr, -1, cpu_id, -1, PERF_FLAG_FD_CLOEXEC);
        if (pmu_fd < 0) return -1;
    }
    if (ioctl(pmu_fd, PERF_EVENT_IOC_SET_BPF, bpf_prog_fd) < 0) return -1;
    if (ioctl(pmu_fd, PERF_EVENT_IOC_ENABLE, 0) < 0) return -1;
    return pmu_fd;
}
```

### 2.2 锁步共振陷阱（Lock-step Aliasing）：为什么严禁用 `100 Hz` 而必须选 `19 Hz` 或 `99 Hz`

`perf record -F 99`、`Parca` 默认 **`19 Hz`** [[2]](https://www.parca.dev/docs/overview/) 与 `Pyroscope` 默认 **`99 Hz`** [[3]](https://grafana.com/docs/pyroscope/latest/) 全部刻意避开 **`100 Hz`**、**`250 Hz`** 与 **`1000 Hz`**，根源在于防止**同频锁步共振（Lock-step Aliasing）** [[1]](https://research.google/pubs/google-wide-profiling-a-continuous-profiling-infrastructure-for-data-centers/) [[24]](https://www.brendangregg.com/bpf-performance-tools-book.html)。

![质数采样频率打破与 100 Hz 定时器的锁步共振假象](assets/14-continuous-profiling-ebpf/fig-03.svg)

如图 `fig-03` 所示，Linux 内核 `CONFIG_HZ`（常为 **`100 Hz`**、**`250 Hz`**、**`1000 Hz`**）及业务时间轮普遍按 `10.0 ms` 或 `1.0 ms` 唤醒。设某后台协程每 **`10.0 ms`** 唤醒执行 **`0.5 ms`**，真实 CPU 占比为：

$$p_{\text{true}} = \frac{0.5\text{ ms}}{10.0\text{ ms}} = 5\%$$

若剖析器误配整数 **`100 Hz`**（固定每 **`10.0 ms`** 采样）：一旦首点撞进 `[0, 0.5 ms]` 窗口，后续每次采样都会同相锁死在该协程上，将 **`5%`** 真实占比虚标成 **`100%`**（反之落在窗外则恒为 `0%`）！切换至互质频率 **`99 Hz`**（周期 **`10.101 ms`**）后，每次采样相对 `10.0 ms` 定时器稳定漂移 **`0.101 ms`**，在 **`10 s`** 窗口收集的 **`990`** 个样本均匀扫过全部相位，命中次数收敛回 $`990 \times 5\% \approx 49.5`$ 次 [[7]](https://perf.wiki.kernel.org/index.php/Tutorial)。`GWP` 与 `OTel eBPF Profiler` 进一步在周期均值上叠加微秒级随机扰动 $`P_k = \bar{P} + \xi_k`$，转化为泊松抽样彻底根绝拍频干涉 [[1]](https://research.google/pubs/google-wide-profiling-a-continuous-profiling-infrastructure-for-data-centers/)。跨 `50` 副本集群跑 **`19 Hz`** 仅需 `10 s` 即可汇集 `9,500` 个样本，对 `1%` 热点相对标准误差仅 `10.2%`。

### 2.3 内核态栈哈希折叠：为什么不能用 RingBuf 逐次抛送原始栈

若像 L7 探针那样每次中断都把 `127` 层双栈（`2,032 B`）推入 `RingBuf`，`128` 核跑 `99 Hz` 每秒将拷出 `25.7 MiB/s` 原始地址。利用 **`10 s` 内热点调用栈高度重复**的局部性，eBPF 用 `BPF_MAP_TYPE_STACK_TRACE`（最多 **`127`** 层地址字典）配合计数 `HASH`（单样本摘要均摊约 **`32 B`**）在内核原地折叠 [[2]](https://www.parca.dev/docs/overview/) [[8]](https://man7.org/linux/man-pages/man7/bpf-helpers.7.html)：

```c
// 示意：挂载 perf_event 的内核态双栈采集与原地计数折叠
#include "vmlinux.h"
#include <bpf/bpf_helpers.h>

#define MAX_STACK_DEPTH 127

struct stack_count_key {
    __u32 pid;
    __s32 user_stack_id;
    __s32 kern_stack_id;
    char  comm[16];
};

struct {
    __uint(type, BPF_MAP_TYPE_STACK_TRACE);
    __uint(key_size, sizeof(__u32));
    __uint(value_size, MAX_STACK_DEPTH * sizeof(__u64));
    __uint(max_entries, 16384);
} stack_traces SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 16384);
    __type(key, struct stack_count_key);
    __type(value, __u64);
} counts SEC(".maps");

SEC("perf_event")
int profile_on_cpu(struct bpf_perf_event_data *ctx) {
    __u64 id = bpf_get_current_pid_tgid();
    if ((__u32)id == 0) return 0; // 丢弃 tid=0 的 swapper 空闲线程

    struct stack_count_key key = { .pid = id >> 32 };
    bpf_get_current_comm(&key.comm, sizeof(key.comm));
    key.kern_stack_id = bpf_get_stackid(&ctx->regs, &stack_traces, 0);
    key.user_stack_id = bpf_get_stackid(&ctx->regs, &stack_traces, BPF_F_USER_STACK);

    __u64 zero = 0, *val = bpf_map_lookup_or_try_init(&counts, &key, &zero);
    if (val) __sync_fetch_and_add(val, 1);
    return 0;
}
char LICENSE[] SEC("license") = "Dual BSD/GPL";
```

守护进程每 **`10 s`** 通过批量接口原子排空 `counts` 与栈槽，将 `16,384` 桶哈希碰撞（`-EEXIST`）压在 `<0.05%` 以内 [[8]](https://man7.org/linux/man-pages/man7/bpf-helpers.7.html)。

### 2.4 全集群 `<1.0%` CPU 与网络带宽严格证明（`arith.py profile_cpu`）

设集群核心数 $`C`$、单核采样率 $`f`$（`Hz`）、单次内核栈展开耗时 $`t_{\text{walk}}`$（`ns`）、单样本均摊摘要 $`B_{\text{sample}} = 32\text{ B}`$，则单核 CPU 占比 $`u_{\text{cpu}}`$、等效消耗核数 $`C_{\text{used}}`$ 与全集群上报带宽 $`BW_{\text{upload}}`$（十进制 `MB/s`）为：

$$u_{\text{cpu}} = \frac{f \cdot t_{\text{walk}}}{10^9} \times 100\%, \qquad C_{\text{used}} = C \cdot \frac{f \cdot t_{\text{walk}}}{10^9}, \qquad BW_{\text{upload}} = \frac{C \cdot f \cdot B_{\text{sample}}}{10^6}\text{ MB/s}$$

用 `tools/arith.py profile_cpu` 复算 **`1000` 核**集群在 FP（`1800 ns` = **`1.8 μs`**）、eBPF DWARF（`4500 ns` = **`4.5 μs`**）与 Python/V8 解释器遍历（`9000 ns` = **`9.0 μs`**）下的开销：

```bash
$ python3 tools/arith.py profile_cpu 19 1000 1800 32
CPU overhead 0.0034% (0.034 fleet cores), upload 0.608 MB/s
$ python3 tools/arith.py profile_cpu 99 1000 1800 32
CPU overhead 0.0178% (0.178 fleet cores), upload 3.168 MB/s
$ python3 tools/arith.py profile_cpu 99 1000 4500 32
CPU overhead 0.0445% (0.446 fleet cores), upload 3.168 MB/s
$ python3 tools/arith.py profile_cpu 99 1000 9000 32
CPU overhead 0.0891% (0.891 fleet cores), upload 3.168 MB/s
```

![千核集群 99 Hz 持续采样内核态总开销不足 1 颗物理核](assets/14-continuous-profiling-ebpf/fig-04.svg)

汇总图 `fig-04` 五档频率算例（`1000` 核 **`1.0%` CPU 红线 = `10` 颗核**）：

| 单核频率 $`f`$ | FP (`1.8 μs`) 核数 / 占比 | DWARF (`4.5 μs`) 核数 / 占比 | 解释器 (`9.0 μs`) 核数 / 占比 | 千核带宽 (`32 B`) | 工程定位 |
|---|---|---|---|---|---|
| **`19 Hz`** | **`0.034` 核** (`0.0034%`) | **`0.086` 核** (`0.0086%`) | **`0.171` 核** (`0.0171%`) | **`0.608 MB/s`** | 超大集群常态档（`Parca` 默认） |
| **`49 Hz`** | **`0.088` 核** (`0.0088%`) | **`0.221` 核** (`0.0221%`) | **`0.441` 核** (`0.0441%`) | **`1.568 MB/s`** | 低延迟交易集群折中档 |
| **`99 Hz`** | **`0.178` 核** (`0.0178%`) | **`0.446` 核** (`0.0445%`) | **`0.891` 核** (`0.0891%`) | **`3.168 MB/s`** | 常规精细剖析标准档 |
| **`250 Hz`**（仅对照） | **`0.450` 核** (`0.0450%`) | **`1.125` 核** (`0.1125%`) | **`2.250` 核** (`0.2250%`) | **`8.000 MB/s`** | 算术对照（禁设整数频） |
| **`997 Hz`** | **`1.795` 核** (`0.1795%`) | **`4.487` 核** (`0.4486%`) | **`8.973` 核** (`0.8973%`) | **`31.904 MB/s`** | 单机短时深潜（禁止全量常驻） |

结论清晰有力：在 **`99 Hz`** 标准档下，千核满载内核开销仅 **`0.178`～`0.891` 颗核**（`0.0178%`～`0.0891%`），满载带宽仅 **`3.168 MB/s`**；只要按 inode 缓存 ELF 元数据抑制用户态 `/proc` 扫描，整机总开销可稳控在 **`0.3%`～`0.7%`**（严守 **`<1.0%`** 红线），同时启动参数须硬锁 `sample_freq_hz <= 99` 拦截 `997 Hz` 误配。

---

## 第 3 章 · 跨语言栈回溯深潜：Frame Pointer、DWARF/ORC 与 JIT/解释器破壁

PMU 中断捕获的 `RIP`/`PC` 仅定位叶子指令，唯有逆向还原完整调用链，火焰图才能揭示上游业务驱动路径 [[6]](https://queue.acm.org/detail.cfm?id=2927301)。在混部 C++/Rust、Go、Java 与 Python/Node.js 的集群中，栈回溯（Stack Unwinding）是核心技术壁垒。

### 3.1 硬件帧指针回归与内核 ORC：为什么 Fedora 38+ 与 Ubuntu 24.04 默认重开 FP

硬件帧指针（**`x86_64`** 为 `rbp`，**`ARM64`** 为 **`x29`**）在启用 `-fno-omit-frame-pointer` 时由函数序言 `push %rbp; mov %rsp, %rbp` 串成单向链表：

$$\text{Caller } \text{RIP}_{k+1} = *(\text{RBP}_k + 8), \qquad \text{Caller } \text{RBP}_{k+1} = *(\text{RBP}_k)$$

内核 `bpf_get_stackid` 顺链表最多解引用 **`127`** 层即可走完用户栈，单次仅耗时 **`1.8 μs`** [[8]](https://man7.org/linux/man-pages/man7/bpf-helpers.7.html)。

![Frame Pointer 链式追指针与 eBPF 查表免重编互补共存](assets/14-continuous-profiling-ebpf/fig-05.svg)

过去 GCC/Clang 在 `-O2`/`-O3` 默认省去 `rbp` 充当通用寄存器，但只要调用链上任一共享库省略 FP，链式回溯便在此处截断为 `[unknown]`。经实测验证保留帧指针在常规微服务负载上损耗仅 `0%`～`2%` 后，**Fedora 38**（`Fedora 38+`）[[9]](https://fedoraproject.org/wiki/Changes/fno-omit-frame-pointer) 与 **Ubuntu 24.04** LTS [[10]](https://ubuntu.com/blog/ubuntu-performance-engineering-with-frame-pointers-by-default) 均已全系统默认开启 `-fno-omit-frame-pointer`；**Go (`1.7+`)** 亦自 2016 年起原生维护硬件帧指针（仅 `cgo` 跨界偶发断链）[[14]](https://go.dev/doc/go1.7)。**Linux 内核态**则自 `4.14` 起采用 `objtool` 生成的紧凑 **ORC 展开表**（`.orc_unwind`）[[13]](https://docs.kernel.org/arch/x86/orc-unwinder.html)，兼顾零寄存器开销与精准内核栈回溯。

### 3.2 免重编译拯救存量二进制：eBPF DWARF `.eh_frame` 二分查表

面对无法重编的存量 `-fomit-frame-pointer` C++/Rust 二进制，对照图 `fig-05` 右卡，`Parca` [[12]](https://www.polarsignals.com/blog/posts/2022/11/29/dwarf-based-stack-walking-using-ebpf) 与 `OTel eBPF Profiler` [[18]](https://github.com/open-telemetry/opentelemetry-ebpf-profiler) 利用 C++ 异常与 Rust `panic` 依赖的 ELF 常驻只读段 **`.eh_frame`**（即使 `strip` 后仍保留，遵循 DWARF CFI 标准 [[11]](https://dwarfstd.org/doc/DWARF5.pdf)）实现免重编展开：

1. **用户态预扁平化**：守护进程解析 `.eh_frame` 状态机，压缩为 `8 B` 定长表项 `{pc_offset, cfa_reg, cfa_offset, rbp_offset}` 升序写入 BPF 数组映射。
2. **内核态二分查找与尾调用**：PMU 中断时 eBPF 在 `18`～`20` 步内二分定位 `PC` 区间恢复规范帧地址 `CFA`，并用 `bpf_tail_call` 分片遍历深达 **`127`** 层调用栈，单次耗时约 **`4.5 μs`**。

### 3.3 破除 JVM Safepoint 偏差与 Python/V8 解释器栈黑盒

托管运行时（JVM）与字节码解释器（CPython、Node.js `V8`）各自存在隐蔽的采样失真陷阱。

![多语言运行时需分别消除 Safepoint 偏差与解释器栈盲区](assets/14-continuous-profiling-ebpf/fig-06.svg)

对照图 `fig-06` 拆解两类运行时的无偏方案：

- **JVM HotSpot 的 Safepoint Bias 与双路解法**：Mytkowicz 等人在 PLDI 论文中揭示，传统 `jstack` / JMX / JVMTI 采样必须等待目标线程抵达 **JVM 安全点（Safepoint）** 才能读栈；而 JIT 会将紧凑算术计数循环优化为不含安全点轮询的代码块——导致真正烧满 CPU 的循环在火焰图上隐身，循环后首个安全点函数反而背锅 [[15]](https://dl.acm.org/doi/10.1145/1806596.1806618)！同时 JIT 默认挪用 `rbp` 作通用寄存器，阻断内核 FP 遍历。无偏方案有二：① 挂载 `async-profiler`，由 `perf_events` 信号直接调用 HotSpot 免安全点接口 **`AsyncGetCallTrace`** 拼合 Java 与原生帧 [[16]](https://github.com/async-profiler/async-profiler)；② 启动加 `-XX:+PreserveFramePointer` 并用 `perf-map-agent`（或 `jcmd Compiler.perfmap`）向 **`/tmp/perf-<pid>.map`** 导出 JIT 符号映射 [[17]](https://netflixtechblog.com/java-in-flames-e763b3d32166)，或启用 `OTel eBPF Profiler` 的 HotSpot CodeCache 内存解析器 [[18]](https://github.com/open-telemetry/opentelemetry-ebpf-profiler)。
- **Python 与 Node.js V8 解释器帧直读**：CPython 运行时原生 C 栈始终停留在 `_PyEval_EvalFrameDefault` 分发循环（图上缩写 `_PyEval_EvalFrame`）。`OTel eBPF Profiler` 无需侵入业务代码，直接定位线程局部存储（TLS）中的 `PyThreadState`，在 eBPF 内按版本偏移链式读取用户态 **`PyFrameObject`** → **`PyCodeObject`**，将脚本函数名与底层 `numpy`/`libssl` C 原生栈无缝缝合为同一棵调用树 [[18]](https://github.com/open-telemetry/opentelemetry-ebpf-profiler) [[24]](https://www.brendangregg.com/bpf-performance-tools-book.html)。

---

## 第 4 章 · 20 字节 BuildID 剥离符号化与版本差分火焰图

若在生产容器内携带完整 DWARF 调试表并在本地解析，一个 **`18 MiB`** 的精简镜像会暴涨出 **`202 MiB`** 调试段（达 `220 MiB`）且易引发节点代理 OOM。现代持续剖析严格遵循「**端侧归一化偏移，云端凭 BuildID 惰性符号化**」[[2]](https://www.parca.dev/docs/overview/) [[19]](https://sourceware.org/elfutils/Debuginfod.html)。

### 4.1 瘦镜像发布与 20 字节 SHA-1 BuildID 离线符号化流水线

![剥离调试表凭 20 字节 BuildID 将符号化卸载至后端](assets/14-continuous-profiling-ebpf/fig-07.svg)

对照图 `fig-07` 的五步闭环：

1. **注入唯一指纹**：链接器加 `-Wl,--build-id=sha1`，在 `.note.gnu.build-id` 写入固定 **`20 B`**（**`20 字节`**）SHA-1 摘要 [[19]](https://sourceware.org/elfutils/Debuginfod.html)。
2. **拆包归档**：CI 仅将 **`18 MiB`** 瘦镜像推入生产仓库，而把 **`202 MiB`** 独立 `debuginfo` 归档至符号化后端：

```bash
g++ -O2 -g -fno-omit-frame-pointer -Wl,--build-id=sha1 -o order_svc main.cpp
objcopy --only-keep-debug --compress-debug-sections=zstd order_svc order_svc.debug # 202 MiB 原始等效调试包
objcopy --strip-debug --add-gnu-debuglink=order_svc.debug order_svc                # 18 MiB 生产瘦二进制
readelf -n order_svc | grep "Build ID"                                             # 核验 20 B BuildID
parca-push-debuginfo --store-address=parca.obs.svc:7070 order_svc.debug
```

3. **消除 ASLR 随机基址**：节点代理读 `/proc/<pid>/maps` 映射段 `[vm_start, vm_end, file_pgoff]` 与 ELF `p_vaddr`，将采样地址 $`\text{IP}`$ 折算为确定性文件偏移：

$$\text{NormalizedOffset} = \text{IP} - \text{vm\_start} + \text{file\_pgoff} + (\text{p\_vaddr} - \text{p\_offset})$$

4. **云端内联展开**：查询时后端按 `{BuildID, NormalizedOffset}` 查 `.debug_info` / `.gopclntab`，完整还原多层内联函数（Inlined Frames）与源码行号并写入 LRU 缓存 [[20]](https://github.com/google/pprof/blob/main/proto/profile.proto)。

### 4.2 差分火焰图（Differential Flame Graphs）：15 分钟定界版本性能退化

单张火焰图的暖色仅作视觉区分 [[6]](https://queue.acm.org/detail.cfm?id=2927301)。当服务从 **`v1.4.1`** 升级到 **`v1.4.2`** 后 CPU 暗涨，肉眼并排对比上千栈帧极难定位退化源，**红蓝差分火焰图**将其转化为精确占比差运算 [[21]](https://www.brendangregg.com/blog/2014-11-09/differential-flame-graphs.html)。

![差分火焰图将 v1.4.2 升级回归直接锁定至单函数膨胀](assets/14-continuous-profiling-ebpf/fig-08.svg)

如图 `fig-08` 所示，截取升级前 **`30 min`**（**`v1.4.1`**，总样本 $`N_1`$）与升级后 **`30 min`**（**`v1.4.2`**，总样本 $`N_2`$），先归一化消除流量涨跌干扰：

$$p_{i,1} = \frac{c_{i,1}}{N_1}, \qquad p_{i,2} = \frac{c_{i,2}}{N_2}, \qquad \Delta p_i = p_{i,2} - p_{i,1}$$

以 **`v1.4.2`** 占比 $`p_{i,2}`$ 定帧宽，以 $`\Delta p_i`$ 着色 [[21]](https://www.brendangregg.com/blog/2014-11-09/differential-flame-graphs.html)：**红色（$`\Delta p_i > 0`$）直指回归热点**（如 `json.Marshal` 反射膨胀 **`+14.2%`**），**蓝色（$`\Delta p_i < 0`$）标示下降路径**（如连接池锁等待收敛 **`-3.1%`**）。联动 [OBS-16](./16-change-aware-triage.md) 变更流水线可在 **`15 min`** 内锁定问题提交并回滚。

---

## 第 5 章 · 超越在核 CPU：Off-CPU 阻塞追踪、堆内存采样与公开故障复盘

当遇到锁死锁、连接池耗尽或同步磁盘刷盘时，线程长期处于睡眠态，节点 CPU 低至 `10%` 而 P99 时延爆表，单看 On-CPU 火焰图完全失明 [[22]](https://www.brendangregg.com/offcpuanalysis.html)。

### 5.1 在核、离核与 `512 KiB` 堆内存分配三维排障分流

![全维度剖析按在核、离核与内存分配三条路径分流定界](assets/14-continuous-profiling-ebpf/fig-09.svg)

对照图 `fig-09` 的分流决策树（整机探针总预算严锁 **`<1.0%`** CPU）[[2]](https://www.parca.dev/docs/overview/) [[3]](https://grafana.com/docs/pyroscope/latest/)：

1. **CPU 冲高吞吐跌 → On-CPU `99 Hz` 采样**：用户态宽平顶帧查正则回溯与序列化循环；内核态栈顶凭 ORC 表查自旋锁争用与软中断。
2. **时延飙升 CPU 空闲 → Off-CPU `sched_switch` 追踪**：挂载 `tracepoint/sched/sched_switch` 记录线程切出至唤醒的阻塞微秒数累加至切出栈 [[22]](https://www.brendangregg.com/offcpuanalysis.html)。因高频切换开销大且空闲线程池 `epoll_wait` 易刷屏，生产一律按目标进程受控开启并过滤单次睡眠 `< 1 ms` 的微切换。
3. **RSS 爬升或 GC 频繁 → `512 KiB` 步长泊松堆抽样**：每累计分配均值 **`512 KiB`**（`524,288 B`）抽样一次调用栈（开销 `< 0.2%` CPU）[[23]](https://google.github.io/tcmalloc/overview.html)——查慢性内存泄漏看存活未释放的 **`inuse_space`**，压降短命临时对象与 GC 停顿看累计分配的 **`alloc_space`**。

### 5.2 三起典型持续剖析失真与过载故障复盘

1. **`100 Hz` 整数采样共振误导两周重构**：某网关配 **`100 Hz`**（`10.0 ms`）定时跑 `perf`，与每 `10.0 ms` 刷新的计数协程同相锁步，火焰图虚标其占 `88%` CPU；改回 **`99 Hz`** 后真实占比仅 `1.2%` [[1]](https://research.google/pubs/google-wide-profiling-a-continuous-profiling-infrastructure-for-data-centers/)。**门禁**：拦截 `100`/`250`/`1000 Hz`，强制锁定 `19 Hz` 或 `99 Hz`。
2. **省略 FP 且缺 `.eh_frame` 致 `76%` 样本变 `[unknown]`**：某 C++ 召回引擎 `-O3` 编译后出现间歇 **`90 s`** CPU 尖峰，旧代理仅追 `rbp` 导致 `76%` 栈帧断链；切至 `.eh_frame` 查表后当晚揪出未预编译正则回溯 [[12]](https://www.polarsignals.com/blog/posts/2022/11/29/dwarf-based-stack-walking-using-ebpf)。**门禁**：镜像加 `-fno-omit-frame-pointer` 且代理启用 `.eh_frame` 兜底。
3. **短命进程风暴无缓存扫 `/proc/<pid>/maps` 打满单核**：CI 宿主机每秒新建数十个短命进程，代理每次对全文件重算 SHA-1 打满单核。**门禁**：按 `{device, inode, mtime}` 缓存 **`20 B`** `.note.gnu.build-id` 并硬设 `cgroup` CPU 限额。

---

## 第 6 章 · Runbook：全集群持续剖析排障、符号校验与安全门禁清单

线上遇到火焰图大面积显示 `[unknown]` / 十六进制地址、JVM 热点与监控利用率严重背离，或巡检持续剖析 DaemonSet 资源水位时，按以下 12 项量化清单逐条核验：

- [ ] **1. 校验 PMU 采样频率严避时钟整数谐波**：检查 DaemonSet 启动参数（如 `--profiling-cpu-sampling-frequency`）。**判据**：生产全集群常驻频率必须设为互质/质数值 **`19 Hz`**、**`49 Hz`** 或 **`99 Hz`**（严禁配置 `100 Hz`、`250 Hz`、`1000 Hz` 及 `> 99 Hz` 的常驻高频），消除与内核定时器同相锁步共振。
- [ ] **2. 确认硬件 PMU 计数器就绪与虚拟化回退状态**：在宿主机执行 `dmesg | grep -i "Performance Events"` 与 `perf list hw`。**判据**：物理机与支持 vPMU 的云主机应绑定 **`PERF_COUNT_HW_CPU_CYCLES`**（空闲休眠核零中断）；若云主机屏蔽了硬件计数器，确认代理已平滑回退至 `PERF_COUNT_SW_CPU_CLOCK` 且在 BPF 入口严格过滤 `tid == 0` 的 `swapper` 空闲栈。
- [ ] **3. 复算并监控内核态 + 守护进程总 CPU 预算门禁**：运行 `python3 tools/arith.py profile_cpu 99 <cores> 4500 32` 核算理论基线，并采集 DaemonSet 容器 `rate(container_cpu_usage_seconds_total[5m]) / machine_cpu_cores`。**判据**：内核 BPF（`bpf_stats_enabled`）与用户态代理合计整机 CPU 占比硬红线 **`< 1.0%`**（常态应在 **`0.2%`～`0.6%`**），并为 DaemonSet 配置硬性 `resources.limits.cpu` 防止短命进程风暴越界。
- [ ] **4. 审计 `BPF_MAP_TYPE_STACK_TRACE` 哈希碰撞与排空周期**：监控代理指标 `parca_agent_bpf_map_drop_total` 或 `-EEXIST` 计数。**判据**：`10 s` 排空周期内栈表冲突丢弃率必须 **`< 0.1%`**；若混部百余容器的大节点冲突偏高，将 `stack_traces` 的 `max_entries` 从 `16,384` 扩容至 `32,768` 或把排空周期从 `15 s` 收紧至 **`10 s`**。
- [ ] **5. 核查原生二进制 `.eh_frame` 完整性与编译期帧指针策略**：对出现断栈的 C/C++/Rust 二进制执行 `readelf -S /proc/<pid>/exe | grep eh_frame`。**判据**：生产 `strip` 命令仅允许 `--strip-debug`，严禁使用 `strip --strip-all -R .eh_frame` 误删 `.eh_frame` 段；新构建内部基础镜像推荐统一追加 `-fno-omit-frame-pointer`（对齐 Fedora `38+` / Ubuntu `24.04` 规范）。
- [ ] **6. 检验生产二进制 `20 B` `BuildID` 存在性与符号库命中率**：执行 `readelf -n /proc/<pid>/exe | grep "Build ID"` 并核查后端 `symbolizer_requests_failed_total`。**判据**：所有上线 ELF 产物 `BuildID` 覆盖率 **`100%`**（**`20 B`** SHA-1），生产镜像保持剥离调试段后的瘦体积（如 **`18 MiB`** 量级），后端符号化缓存解析成功率 **`≥ 99.5%`**。
- [ ] **7. 消除 JVM 应用 Safepoint 采样偏差与 JIT 地址盲区**：检查 Java 容器火焰图是否出现大片 `[libjvm.so]` 或未知堆地址。**判据**：禁止依赖高偏差的传统 JMX 线程快照；必须二选一接入基于 `AsyncGetCallTrace` 的 `async-profiler` SDK，或添加 `-XX:+PreserveFramePointer -XX:+UnlockDiagnosticVMOptions -XX:+DumpPerfMapAtExit`（配合定时 `jcmd <pid> Compiler.perfmap` 刷新 **`/tmp/perf-<pid>.map`**）。
- [ ] **8. 核验 Python / Node.js 解释器混合栈展开器版本适配**：当火焰图超过 `50%` 宽度停留在 `_PyEval_EvalFrameDefault` 时，执行 `/proc/<pid>/exe --version` 检查解释器版本。**判据**：确认 `OTel eBPF Profiler` 或 `Parca` 的 CPython（如 `3.8`～`3.13`）/ V8 结构体偏移表已覆盖该小版本，且解释器共享库 `libpython3.x.so` 保留了顶层全局状态符号 `_PyRuntime`。
- [ ] **9. 校准宿主机内核 ORC 表与 `kallsyms` 权限**：当内核态栈帧全部显示十六进制地址时，检查 `sysctl kernel.kptr_restrict` 与 `/proc/kallsyms`。**判据**：宿主机内核配置 `CONFIG_UNWINDER_ORC=y`，且剖析 DaemonSet 具备 **`CAP_SYSLOG`** + **`CAP_PERFMON`** + **`CAP_BPF`** 权限以合法读取真实内核符号基址（避免给容器开粗暴的 `privileged: true`）。
- [ ] **10. 规范灰度发布前后红蓝差分火焰图自动比对**：在发布流水线接入版本标签（如 `version="v1.4.1"` vs `version="v1.4.2"`）。**判据**：灰度放量 **`15`～`30 min`** 后自动拉取双窗口归一化差分图；任一核心函数归一化 CPU 占比退化 **`> +5.0%`** 且伴随实例 CPU 上涨时，自动冻结全量推进并推送栈顶 Diff 告警。
- [ ] **11. 严控 Off-CPU `sched_switch` 追踪开启范围与噪音过滤**：当时延冲高而 CPU `< 20%` 需启动 Off-CPU 剖析时，核查过滤谓词。**判据**：禁止全集群 `7×24` 无过滤全开 `sched_switch`；必须限定目标 `cgroup` / `PID` 窗口，并在 BPF 内过滤单次睡眠 **`< 1 ms`** 的微切换及已知空闲线程池，确保探针附加 CPU **`< 1.0%`**。
- [ ] **12. 区分堆剖析 `inuse_space` 与 `alloc_space` 排查内存与 GC 故障**：处置 OOMKilled 或 GC 毛刺时核对采样步长与视图类型。**判据**：生产常驻堆采样步长维持 **`512 KiB`** 泊松抽样；排查容器 RSS 持续上涨不回落一律切 **`inuse_space`** 视图，排查 CPU 花在 GC 扫描与短命对象分配一律切 **`alloc_space`** 视图。

## 延伸阅读

- 📎 [OBS-04｜信号与采集｜eBPF 零侵入遥测工程：Socket/uprobe 协议解析、RingBuf 吞吐边界、TLS 明文捕获与探针开销门禁](./04-ebpf-zero-code-telemetry.md)：对照网络/加密边界事件流（`RingBuf` 逐包传输）与本文持续剖析（`STACK_TRACE` + `HASH` 内核态原地折叠）在 eBPF 数据结构选型与开销模型上的本质差异。
- 📎 [OBS-09｜时序与高基数｜时序查询算术与慢查询治理：rate/increase 窗口盲区、子查询扫描放大、Recording Rule 分层与规则评估延迟](./09-promql-recording-burnrate.md)：理解为什么第 1 章的 `15 s` 指标抓取与规则评估窗口至少滞后 `45 s`，迫使短命毛刺排障必须依靠常驻剖析信号。
- 📎 [OBS-15｜持续剖析与关联｜多维信号一跳闭环：Exemplar 从分位数毛刺跳进慢 Trace、Span Profiles 绑定火焰图与 K8s 事件对齐](./15-exemplars-signal-correlation.md)：全集群火焰图看清了宏观统计均值，下一篇拆解如何将 `TraceID` / `SpanID` 写入线程局部标签，把单笔慢请求的微秒级火焰图精准挂载到慢 Span 上。
- 📎 [OBS-16｜持续剖析与关联｜变更感知与自动定界工程：发布/配置/开关事件接入、对照窗口统计检验与依赖拓扑上游根因收敛](./16-change-aware-triage.md)：将第 4 章 `v1.4.1` vs `v1.4.2` 差分火焰图纳入自动化灰度门禁与 Welch $`t`$ 统计定界流水线。
- 📎 [OBS-05｜信号与采集｜观测系统自身的独立故障域：Dead Man's Switch 心跳、带外控制面解耦、断网逃生通道与公开监控失明复盘](./05-meta-monitoring-plane.md)：当短命进程风暴触发剖析 DaemonSet 资源越界时，如何通过独立监控面与 `cgroup` 硬限实施安全降级（采样开销公式速查见 [目录](./README.md) 与 `OBS-22`，调度器机制见 [`SRE-System`](https://zyaochen.github.io/sre-system/)）。

## 参考文献

[1] Gang Ren, Eric Tune, Tipp Moseley, Yixin Shi, Silvius Rus, and Robert Hundt. Google-Wide Profiling: A Continuous Profiling Infrastructure for Data Centers. IEEE Micro, Vol. 30, No. 4 (2010) [https://research.google/pubs/google-wide-profiling-a-continuous-profiling-infrastructure-for-data-centers/](https://research.google/pubs/google-wide-profiling-a-continuous-profiling-infrastructure-for-data-centers/)

[2] Parca Authors. Parca Documentation — eBPF-based Always-On Continuous Profiling Architecture & Columnar Storage (2024) [https://www.parca.dev/docs/overview/](https://www.parca.dev/docs/overview/)

[3] Grafana Labs. Grafana Pyroscope Documentation — Continuous Profiling Architecture, FlameQL, and Agent Ingestion (2024) [https://grafana.com/docs/pyroscope/latest/](https://grafana.com/docs/pyroscope/latest/)

[4] OpenTelemetry Authors. OpenTelemetry Profiling Signal & OpenTelemetry eBPF Profiler Donated by Elastic (2024) [https://opentelemetry.io/blog/2024/profiling/](https://opentelemetry.io/blog/2024/profiling/)

[5] Linux man-pages Project. perf_event_open(2) — Linux System Call Manual for Hardware PMU and Software Performance Counters (2024) [https://man7.org/linux/man-pages/man2/perf_event_open.2.html](https://man7.org/linux/man-pages/man2/perf_event_open.2.html)

[6] Brendan Gregg. The Flame Graph. Communications of the ACM, Vol. 59, No. 6, pp. 48–57 (2016) [https://queue.acm.org/detail.cfm?id=2927301](https://queue.acm.org/detail.cfm?id=2927301)

[7] Linux Kernel Perf Wiki. Linux perf Tutorial — Hardware PMU Multiplexing, Sampling Periods, and Frequency Mode (2024) [https://perf.wiki.kernel.org/index.php/Tutorial](https://perf.wiki.kernel.org/index.php/Tutorial)

[8] Linux man-pages Project. bpf-helpers(7) — bpf_get_stackid, bpf_get_stack, and BPF_MAP_TYPE_STACK_TRACE Specification (2024) [https://man7.org/linux/man-pages/man7/bpf-helpers.7.html](https://man7.org/linux/man-pages/man7/bpf-helpers.7.html)

[9] Fedora Project Wiki. Changes/fno-omit-frame-pointer — Enabling Frame Pointers by Default in Fedora Linux 38+ (2023) [https://fedoraproject.org/wiki/Changes/fno-omit-frame-pointer](https://fedoraproject.org/wiki/Changes/fno-omit-frame-pointer)

[10] Canonical Ubuntu Engineering. Ubuntu 24.04 LTS: Performance Engineering with Frame Pointers Enabled by Default (2024) [https://ubuntu.com/blog/ubuntu-performance-engineering-with-frame-pointers-by-default](https://ubuntu.com/blog/ubuntu-performance-engineering-with-frame-pointers-by-default)

[11] DWARF Debugging Information Format Committee. DWARF Debugging Information Format Version 5 Specification — Call Frame Information (2017) [https://dwarfstd.org/doc/DWARF5.pdf](https://dwarfstd.org/doc/DWARF5.pdf)

[12] Javier Honduvilla Coto (Polar Signals). Unwinding Stacks Without Frame Pointers in eBPF Using DWARF .eh_frame Tables (2022) [https://www.polarsignals.com/blog/posts/2022/11/29/dwarf-based-stack-walking-using-ebpf](https://www.polarsignals.com/blog/posts/2022/11/29/dwarf-based-stack-walking-using-ebpf)

[13] Linux Kernel Documentation. ORC Unwinder — In-Kernel Stack Unwinding Without Frame Pointers on x86_64 (2024) [https://docs.kernel.org/arch/x86/orc-unwinder.html](https://docs.kernel.org/arch/x86/orc-unwinder.html)

[14] Go Team. Go 1.7 Release Notes — Compiler Maintenance of Hardware Frame Pointers on x86-64 (2016) [https://go.dev/doc/go1.7](https://go.dev/doc/go1.7)

[15] Todd Mytkowicz, Amer Diwan, Matthias Hauswirth, and Peter F. Sweeney. Evaluating the Accuracy of Java Profilers (Safepoint Bias). ACM SIGPLAN PLDI (2010) [https://dl.acm.org/doi/10.1145/1806596.1806618](https://dl.acm.org/doi/10.1145/1806596.1806618)

[16] Andrei Pangin & async-profiler Contributors. async-profiler — Low-Overhead Sampling Profiler for Java Using AsyncGetCallTrace and perf_events (2024) [https://github.com/async-profiler/async-profiler](https://github.com/async-profiler/async-profiler)

[17] Brendan Gregg & Martin Spier. Java in Flames — Mixed-Mode Flame Graphs with -XX:+PreserveFramePointer and perf-map-agent. Netflix TechBlog (2015) [https://netflixtechblog.com/java-in-flames-e763b3d32166](https://netflixtechblog.com/java-in-flames-e763b3d32166)

[18] OpenTelemetry Authors. opentelemetry-ebpf-profiler — Whole-System Mixed-Runtime Stack Unwinding for Native, JVM, Python, and V8 (2024) [https://github.com/open-telemetry/opentelemetry-ebpf-profiler](https://github.com/open-telemetry/opentelemetry-ebpf-profiler)

[19] Sourceware elfutils Project. debuginfod & GNU Build-ID Specification for Stripped ELF Symbolization (2024) [https://sourceware.org/elfutils/Debuginfod.html](https://sourceware.org/elfutils/Debuginfod.html)

[20] Google pprof Maintainers. pprof Protobuf Profile Data Format Specification (`profile.proto`) (2024) [https://github.com/google/pprof/blob/main/proto/profile.proto](https://github.com/google/pprof/blob/main/proto/profile.proto)

[21] Brendan Gregg. Differential Flame Graphs — Visualizing Performance Regressions Between Releases (2014) [https://www.brendangregg.com/blog/2014-11-09/differential-flame-graphs.html](https://www.brendangregg.com/blog/2014-11-09/differential-flame-graphs.html)

[22] Brendan Gregg. Off-CPU Analysis — Tracing Blocked Threads via Kernel Scheduler Events (2016) [https://www.brendangregg.com/offcpuanalysis.html](https://www.brendangregg.com/offcpuanalysis.html)

[23] Google TCMalloc Authors. TCMalloc Overview & Poisson Process Heap Allocation Sampling Profiler (2024) [https://google.github.io/tcmalloc/overview.html](https://google.github.io/tcmalloc/overview.html)

[24] Brendan Gregg. BPF Performance Tools: Linux System and Application Observability — Profiling & Mixed-Mode Languages (Addison-Wesley, 2019) [https://www.brendangregg.com/bpf-performance-tools-book.html](https://www.brendangregg.com/bpf-performance-tools-book.html)

---

上一篇：[OBS-13｜日志与链路｜黑盒拨测与真实用户体验（RUM）：服务端绿灯而用户白屏、全球探测多数派判据、DNS/TLS 分段计时与前端归因](./13-synthetic-rum-blackbox.md) · [目录](./README.md) · 下一篇：[OBS-15｜持续剖析与关联｜多维信号一跳闭环：Exemplar 从分位数毛刺跳进慢 Trace、Span Profiles 绑定火焰图与 K8s 事件对齐](./15-exemplars-signal-correlation.md)

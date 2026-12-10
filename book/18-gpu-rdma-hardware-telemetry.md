# OBS-18｜AI 遥测与成本｜万卡硬件与通信遥测：DCGM SM 有效利用率、毫秒级功率/PFC 微突发高频采样与训练慢节点（Straggler）定位

> **一句话**：万卡预训练集群里 `nvidia-smi` 显示 `GPU-Util = 100%` 时，`132` 个 SM 可能仅剩 `1`–`2` 个 Warp 在 `ncclAllReduce` 同步屏障上空转轮询，示意算例中真实 Tensor Core 激活率跌至 `2.4%`（`MFU` 仅 `1.8%`）；下沉到 DCGM 硬件 PMU 剖析指标、用边缘 `50 ms` 环存补齐 `15 s` 抓取漏掉 `99.33%` 的功率/PFC 微突发，并联合 `CUDA Event` 入障偏斜与 NCCL `Flight Recorder` 解开同步屏障反转假象，才能在 `16,384` 张 GPU 中 `10 s` 内揪出那 `1` 张过热降频慢卡或那 `1` 根高误码光模块。
>
> 🎯 **这篇文档解决什么问题**：通用微服务可观测体系搬上万卡训练集群会面临三重盲区：① 粗粒度 `DCGM_FI_DEV_GPU_UTIL` 把通信死锁与屏障自旋统统标成 `100%` 满载，掩盖算力退化；② 常规 `15 s` Prometheus 抓取对 `100 ms` 同步功率阶跃（`600 W`→`1000 W`）漏检率达 `99.33%`，对 `50 ms` RoCEv2 PFC 微突发漏检率达 `99.67%`，而全量 `50 ms` 序列直推中心 TSDB 又会制造 `696.25 GB/day` 的写入洪峰；③ 批量同步并行（`BSP`）屏障会把 `1` 张慢卡的计算延迟复制成其余 `16,383` 张健康卡的通信等待。本文结合 NVIDIA DCGM/NVML、Linux `mlx5` 硬件计数器、Meta Llama-3 万卡集群与 `MegaScale`（NSDI 2024）公开实践，给出完整的硬件—网络—框架协同遥测方案。
>
> 使用方式：第 1 章拆解 `GPU-Util = 100%` 假象与 DCGM `1001`–`1012` 剖析指标；第 2 章用 `arith.py` 推演毫秒级功率阶跃漏检率与双轨环存架构；第 3 章深挖 RoCEv2 `mlx5`、光模块 DOM 与交换机 PFC/ECN 传导链；第 4 章详解 `16,384` 卡同步屏障反转、`CUDA Event` 与 `Flight Recorder` 慢卡定位；线上值班直翻第 5 章 12 项量化 Runbook。公开资料核对于 2026 年 12 月（算子与页表见 [`从 0 开始 GPU 优化`](https://zyaochen.github.io/zero-to-gpu/)，RoCEv2 组网见 [`SRE-Network`](https://zyaochen.github.io/sre-network/)）。

## 导读 · 先给结论

- **不宜单用 `DCGM_FI_DEV_GPU_UTIL`（Field `203`）衡量训练算力效率，应采硬件 PMU 级 `DCGM_FI_PROF_PIPE_TENSOR_ACTIVE`（Field `1004`）**。只要 GPU 上有任意 `1` 个核函数驻留，哪怕每个 SM 上仅剩 `1`–`2` 个 Warp 轮询显存标志位，`DEV_GPU_UTIL` 仍报 `100.0%` [[2]](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceQueries.html)；第 1 章示意算例中真实 `PIPE_TENSOR_ACTIVE` [[1]](https://docs.nvidia.com/datacenter/dcgm/latest/user-guide/feature-overview.html) 仅 `2.4%`（`< 3%`），`MFU` [[4]](https://jmlr.org/papers/v24/22-1144.html) 从 `46.5%` 降至 `1.8%`。
- **`15 s` 抓取对 `100 ms` 功率阶跃漏检 `99.33%`，对 `50 ms` PFC 微突发漏检 `99.67%`，需靠节点 `50 ms` 环形缓冲原地提取峰值包络**。经 `arith.py nyquist_scrape`（见 [OBS-01](./01-telemetry-math-histograms.md)）复算，`100 ms` 与 `50 ms` 瞬态包络的 Nyquist 下限分别为 $`f_s \ge 20.00\text{ Hz}`$ 与 $`f_s \ge 40.00\text{ Hz}`$；「边缘 `50 ms` 环存 + 稳态 `15 s` 摘要 + 越限触发毫秒波形转储」双轨架构，将万卡 `294,912` 序列中心存储从 `696.25 GB/day` 压回 `2.32 GB/day`（`300x` 降载），Head 内存稳锁 `864.0 MiB`。
- **RoCEv2 无损训练网须联查光模块 `Pre-FEC BER`、交换机 MMU 水位与 `mlx5` 硬件计数器**。以第 3 章示例阈值（CMIS 光模块 [[14]](https://www.oiforum.com/wp-content/uploads/OIF-CMIS-05.2.pdf) 收光 `< -8.5 dBm` 或 `Pre-FEC BER > 1e-5`，400G ToR 越过 `200 KiB` DCQCN ECN [[11]](https://dl.acm.org/doi/10.1145/2785956.2787484) / `600 KiB` PFC [[15]](https://web.archive.org/web/20261110125255/https://1.ieee802.org/dcb/802-1qbb/) 水位）为例，接收端 `np_cnp_sent`、`tx_prio_pause`、`out_of_buffer` 与发送端 `rp_cnp_handled`、`rx_prio_pause`、`packet_seq_err` [[13]](https://docs.kernel.org/networking/device_drivers/ethernet/mellanox/mlx5/counters.html) [[25]](https://raw.githubusercontent.com/torvalds/linux/master/drivers/infiniband/hw/mlx5/counters.c) 联动限速重传（算例中单卡 `AllReduce` 带宽从 `45.0 GB/s` 跌至 `6.2 GB/s`）。
- **`BSP` 同步并行存在「好卡显慢、真慢卡零等待」的屏障反转陷阱，定界核心是比较各 Rank 入障时刻 $`t_{\text{enter}}(r)`$ 极差**。以单卡热降频（SM 频率从 `1980 MHz` 跌至 `1125 MHz`）使前反向计算从 `145 ms` 拖至 `385 ms` 为例：示意算例中其余 `16,383` 张健康卡在 `145 ms` 入障后被迫空等 `240 ms`，而迟到的 `Rank 7142` 屏障等待恰为 `0 ms`（`BSP` 屏障传播机制见 [[8]](https://www.usenix.org/conference/nsdi24/presentation/jiang-ziheng) [[21]](https://dl.acm.org/doi/10.1145/79173.79181)）。联合异步 `CUDA Event` 与 `Flight Recorder` [[17]](https://docs.pytorch.org/tutorials/unstable/flight_recorder_tutorial.html)，可在极低开销下秒级锁定慢卡或慢边。

本文把全书四维度锚定在万卡集群：信号保真与口径穿透 `GPU-Util = 100%` 假象与 `15 s` 欠采样；采集背压与隔离严守单机守护进程 `< 0.5%` CPU 并绑核隔离；高基数与存储引擎拦截 `step_id` 与 `qp_num` 标签爆炸（从 `216.0 GiB` 压至 `864.0 MiB`）；信噪比与单位成本配合自动化健康门禁与作业恢复（如 Llama-3 万卡集群通过自动诊断与快速 Checkpointing 维持 `> 90%` 有效训练时间 [[7]](https://arxiv.org/abs/2407.21783)），缩短故障定位与止血耗时。

| 章节 | 回答的线上问题 | 核心机制与关键参数 | 首选核查手段 |
|---|---|---|---|
| 第 1 章 · SM 与 Tensor 真利用率 | 为何 `GPU-Util = 100%` 而训练吞吐与 `MFU` 跌去 `96%`？ | DCGM `1002`–`1012`、`PIPE_TENSOR_ACTIVE`、Xid 与 ECC 重映射 | `dcgmi dmon -e 203,1002,1003,1004` |
| 第 2 章 · 毫秒功率尖峰与双轨环存 | `15 s` 抓取为何抓不到触发机柜跳闸与降频的 `1000 W` 尖峰？ | `20 Hz`/`40 Hz` Nyquist 门限、`50 ms` 边缘环存、`300x` 降载 | `arith.py nyquist_scrape`、`gorilla` |
| 第 3 章 · RDMA 网卡与交换机微突发 | 丢包率为 `0` 时，为什么跨机 `AllReduce` 带宽掉到 `6.2 GB/s`？ | `mlx5` 计数器、DCQCN `CNP`、PFC `XOFF`、光模块 `Pre-FEC BER` | `ethtool -S`、`sysfs hw_counters` |
| 第 4 章 · 万卡慢节点（Straggler） | `16,383` 张卡都在报通信慢，怎样在 `10 s` 内找出真凶单卡？ | `BSP` 屏障反转、入障极差 $`\Delta t_{\text{enter}}`$、`Flight Recorder` | `TORCH_NCCL_TRACE_BUFFER_SIZE=2048` |
| 第 5 章 · 万卡排障 Runbook | 线上步长突增或 `600 s` 超时卡死时，按什么量化顺序止血？ | 12 项硬件/RDMA/集体通信核查判据与自动隔离动作 | 节点健康门禁与环存切片导出 |

---

## 第 1 章 · `nvidia-smi 100%` 的算力假象：从粗粒度状态采样到 DCGM 硬件剖析计数器

大模型预训练值班中常见的监控假象是：训练日志里的 `tokens/s` 与 `MFU` 下降九成甚至停滞在集体通信上，Grafana 上的集群平均 `GPU-Util` 却画着 `100.0%` 绿线。消除这一假绿灯，须拆清 NVML 状态采样与 GPU 硬件性能监控单元（PMU / GPM）的物理口径差异 [[1]](https://docs.nvidia.com/datacenter/dcgm/latest/user-guide/feature-overview.html)。

### 1.1 双 Warp 屏障自旋如何把 `DCGM_FI_DEV_GPU_UTIL` 骗成 `100.0%`

`nvidia-smi` 的 `GPU-Util` 对应 NVML `nvmlDeviceGetUtilizationRates` [[2]](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceQueries.html) 与 `DCGM_FI_DEV_GPU_UTIL`（Field ID `203` [[26]](https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html)），其硬件定义为：采样窗口（依型号为 `1/6 s`≈`167 ms` 至 `1 s`）内，GPU 上有任意一个图形或计算核函数处于驻留执行状态的时间百分比。

在 NVIDIA H100 SXM5 上，整芯含 `132` 个 SM，单 SM 最多并发驻留 `64` 个 Warp（全卡上限 $`132 \times 64 = 8,448`$ 个 Warp），由第四代 Tensor Core 执行异步 `WGMMA` 矩阵乘加指令 [[6]](https://developer.nvidia.com/blog/nvidia-hopper-architecture-in-depth/)。当执行 `ncclKernel_AllReduce` 时，NCCL 为追求微秒级唤醒延迟，在 SM 上启动通信核函数并通过 `waitPeer` 循环自旋轮询连接 FIFO/标志位等待远端数据 [[16]](https://github.com/NVIDIA/nccl/blob/master/src/device/prims_simple.h)。

![双 Warp 屏障自旋令 GPU-Util 虚标 100%，Tensor 仅 2.4%](assets/18-gpu-rdma-hardware-telemetry/fig-01.svg)

对照图 `fig-01` 的 H100 SXM5 屏障等待示意算例（以 `50%` 为参考水位线），当本卡陷入 `ncclAllReduce` 同步自旋时，七项指标出现明显分化：

1. **驱动状态层无感知**：通信核函数未退出，`DCGM_FI_DEV_GPU_UTIL` 停在 `100.0%`，`DCGM_FI_PROF_GR_ENGINE_ACTIVE`（Field `1001`）达 `99.2%`。
2. **SM 驻留层仍被误导**：NCCL 轮询线程块铺满多数 SM，`DCGM_FI_PROF_SM_ACTIVE`（Field `1002`）仍高达 `98.5%`。
3. **Warp 占用与显存层显露异常**：单 SM 仅 `2` 个轮询 Warp 自旋（$`2 / 64 \approx 3.125\%`$），`DCGM_FI_PROF_SM_OCCUPANCY`（Field `1003`）跌至 `3.1%`；轮询命中 L2 Cache，HBM3 激活率 `DCGM_FI_PROF_DRAM_ACTIVE`（Field `1005`）仅 `4.2%`。
4. **Tensor 管线暴露真相**：矩阵管线停摆，算例中 `DCGM_FI_PROF_PIPE_TENSOR_ACTIVE`（Field `1004`）跌至 `2.4%`（`< 3%`），有效 `MFU` [[4]](https://jmlr.org/papers/v24/22-1144.html) 从正常步 `46.5%` 降至 `1.8%`。

### 1.2 DCGM 硬件剖析指标矩阵（Field `1001`–`1012`）与 MFU 口径对焦

NVIDIA 自 Volta 起在 GPC、SM 调度器、Tensor 管线与 NVLink/PCIe 控制器内集成硬件 PMU（Hopper 升级为 GPM 引擎），由 DCGM Field `1001`–`1012` 导出（DCGM 4.x 头文件中亦提供 `DCGM_FI_PROF_*_UTIL_RATIO` 同义宏）[[1]](https://docs.nvidia.com/datacenter/dcgm/latest/user-guide/feature-overview.html) [[3]](https://github.com/NVIDIA/dcgm-exporter)。

![DCGM 硬件剖析指标穿透粗粒度假象，直指算子与通信瓶颈](assets/18-gpu-rdma-hardware-telemetry/fig-02.svg)

图 `fig-02` 给出了六组核心指标的物理口径与故障指纹：

- **`DEV_GPU_UTIL`（`203`）vs `PROF_SM_ACTIVE`（`1002`）**：前者单 SM 跑核函数也报 `100%`（常态 `95%–100%`）；后者对 `132` 个 SM 求活跃周期均值（健康 `85%–98%`）。若前者 `100%` 而后者 `< 20%` 属网格过小的尾部波次效应；若同处 `98.5%`–`100%` 高位而吞吐大幅下降，需核查下两项。
- **`PROF_SM_OCCUPANCY`（`1003`）与 `PIPE_TENSOR_ACTIVE`（`1004`）**：前者为驻留 Warp 除以上限 `64`（健康 `35%–65%`，屏障轮询跌至 `3.1%`）；后者统计 `HMMA`/`WGMMA` 指令发射周期比（BF16/FP8 预训练健康 `50%–75%`，通信阻塞骤降至 `< 3%` 如 `2.4%`）。
- **`PROF_DRAM_ACTIVE`（`1005`）与 `NVLINK_TX_BYTES` / `PCIE_TX_BYTES`（`1011` / `1009`）**：`DRAM_ACTIVE` 度量 HBM3 总线激活比（正常 `40%–70%`；未融合访存受限算子 `> 80%`；屏障期 `4.2%`），慢边重传时 `NVLINK_TX` / `PCIE_TX` 跌破正常峰值的 `20%`。

设模型参数量为 $`P`$，单步全局词元数为 $`B_{\text{tok}}`$，卡数为 $`N_{\text{gpu}}`$，单卡峰值算力为 $`F_{\text{peak}}`$（H100 BF16 为 `989 TFLOPS`），步长为 $`T_{\text{step}}`$，重计算因子 $`\kappa_{\text{recomp}} \in [1.0, 1.33]`$，主频折扣 $`\eta_{\text{clock}} = f_{\text{actual}} / f_{\text{boost}}`$，结合 `MFU` 主项近似式 [[4]](https://jmlr.org/papers/v24/22-1144.html)、激活重计算对 `HFU` 的放大关系 [[5]](https://proceedings.mlsys.org/paper_files/paper/2023/hash/80083951326cf5b35e5100260d64ed81-Abstract-mlsys2023.html) 与本书硬件管线上界推导，有：

$$\text{MFU} = \frac{6 P \cdot B_{\text{tok}}}{N_{\text{gpu}} \cdot F_{\text{peak}} \cdot T_{\text{step}}}, \qquad \text{HFU} = \kappa_{\text{recomp}} \cdot \text{MFU} \le u_{\text{tensor}} \cdot \eta_{\text{clock}}$$

据此交叉定界：若 `PIPE_TENSOR_ACTIVE = 68%` 而 `MFU = 32%`，损耗源于激活重计算或掩码冗余，属框架配置问题；若 `DEV_GPU_UTIL = 100.0%` 而 `PIPE_TENSOR_ACTIVE` 与 `MFU` 同步跌至 `2.4%` 与 `1.8%`，则高度指向通信屏障自旋、慢卡拖尾或非 Tensor 低占用核函数空转。

### 1.3 生产级 `dcgm-exporter` 配置与亚健康硬件信号（ECC / Row Remapper / Xid）

`dcgm-exporter` 默认指标表默认仅启用 `1001`、`1004`、`1005`、`1009`、`1010` 等子集，而将 `1002`、`1003`、`1006`–`1008`（及新版 `1011`、`1012`）注释关闭 [[3]](https://github.com/NVIDIA/dcgm-exporter)。万卡生产配置须同时采集 GPM 剖析计数器与亚健康降级指标（DBE、HBM 行重映射、PCIe 重放、节流/事件位掩码）[[19]](https://docs.nvidia.com/deploy/xid-errors/latest/index.html) [[20]](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlClocksEventReasons.html)：

```csv
# /etc/dcgm-exporter/ai-cluster-counters.csv
DCGM_FI_DEV_GPU_UTIL,                gauge, Coarse GPU utilization (%)
DCGM_FI_PROF_GR_ENGINE_ACTIVE,       gauge, Compute engine active ratio (0.0-1.0)
DCGM_FI_PROF_SM_ACTIVE,              gauge, SM active ratio across 132 SMs (0.0-1.0)
DCGM_FI_PROF_SM_OCCUPANCY,           gauge, Resident warps vs max 64/SM (0.0-1.0)
DCGM_FI_PROF_PIPE_TENSOR_ACTIVE,     gauge, Tensor HMMA/WGMMA active ratio (0.0-1.0)
DCGM_FI_PROF_DRAM_ACTIVE,            gauge, HBM3 bus active ratio (0.0-1.0)
DCGM_FI_PROF_NVLINK_TX_BYTES,        gauge,   NVLink TX rate (bytes/s)
DCGM_FI_PROF_PCIE_TX_BYTES,          gauge,   PCIe TX rate (bytes/s)
DCGM_FI_DEV_SM_CLOCK,                gauge, SM clock frequency (MHz)
DCGM_FI_DEV_POWER_USAGE_INSTANT,     gauge, Instantaneous GPU power draw (W)
DCGM_FI_DEV_MEMORY_TEMP,             gauge, HBM temperature (C)
DCGM_FI_DEV_CLOCK_THROTTLE_REASONS,  gauge, Clock throttle bitmask
DCGM_FI_DEV_XID_ERRORS,              gauge, Last Xid code (48/63/79/94/119)
DCGM_FI_DEV_ECC_DBE_VOL_TOTAL,       counter, Volatile double-bit ECC errors
DCGM_FI_DEV_ROW_REMAP_FAILURE,       gauge, HBM row remapper bank exhaustion (0/1)
DCGM_FI_DEV_PCIE_REPLAY_COUNTER,     counter, PCIe link NAK replay events
```

注意 `DCGM_FI_PROF_*` 值域为 `0.0`–`1.0`，告警规则统一乘以 `100` 对齐百分比口径：

```yaml
groups:
  - name: gpu-barrier-spin-and-throttle
    rules:
      - alert: GPUBarrierSpinningIllusion
        expr: |
          avg by (job_id) (DCGM_FI_DEV_GPU_UTIL) > 95
          and avg by (job_id) (DCGM_FI_PROF_PIPE_TENSOR_ACTIVE * 100) < 3
          and avg by (job_id) (DCGM_FI_PROF_SM_OCCUPANCY * 100) < 8
        for: 2m
      - alert: GPUThermalOrPowerBrakeSlowdown
        expr: |
          (DCGM_FI_DEV_SM_CLOCK < 1350 and DCGM_FI_PROF_SM_ACTIVE > 0.80)
          or DCGM_FI_DEV_ROW_REMAP_FAILURE > 0
        for: 1m
```

在 Meta Llama-3 `16,384` 卡 H100 连续 `54` 天预训练复盘中，`419` 次意外中断里有 `78.0%` 归因于已确认或疑似硬件故障（其中 GPU 含 HBM3/SRAM 子项共 `268` 次占 `64.0%`，散热与电源故障共 `9` 次占 `2.1%`，另有正午高温致 `1%`–`2%` 吞吐波动）[[7]](https://arxiv.org/abs/2407.21783)。除直接终止进程的 `Xid 79`（掉卡）、`Xid 48`/`94`（ECC）、`Xid 119`（GSP 超时）外 [[19]](https://docs.nvidia.com/deploy/xid-errors/latest/index.html)，更隐蔽的是不报错的亚健康慢退化：`PCIE_REPLAY_COUNTER` 持续递增，或水冷微堵触发 `SW_THERMAL_SLOWDOWN`（`0x20`，新版 NVML API 命名为 `nvmlClocksEventReasonSwThermalSlowdown`；硬件热保护 `HW_THERMAL_SLOWDOWN` 为 `0x40`）把 SM 主频从 `1980 MHz` 压至 `1125 MHz` [[20]](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlClocksEventReasons.html)，单卡即可拉慢万卡步频。

---

## 第 2 章 · 毫秒级功率阶跃与微突发盲区：Nyquist 漏检算术与边缘双轨环存架构

补齐了 DCGM 剖析计数器，若采集周期仍沿用微服务的 `15 s`，万卡硬件与 RDMA 遥测仍会漏掉超过 99% 的物理瞬态冲击。

### 2.1 从 `600 W` 到 `1000 W` 的 `100 ms` 同步阶跃：为什么 `15 s` 面板风平浪静

Meta Llama-3 报告指出，数万张 H100 在等待 Checkpoint 或集体通信完成及作业启停时同步升降功耗，会在数据中心电网引发数十兆瓦级负载摆动 [[7]](https://arxiv.org/abs/2407.21783)。H100 SXM5 标称 TDP 为 `700 W`；以通信向密集 `WGMMA` 切换的 `20 ms`–`100 ms` 瞬态场景为例，若片上瞬时功耗 `DCGM_FI_DEV_POWER_USAGE_INSTANT` 从 `600 W` 冲高至 `850 W`–`1000 W`，同步浪涌可触发外部供电告警并置位 `HW_POWER_BRAKE_SLOWDOWN`（`0x80`，核心频率降至一半或更低）[[20]](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlClocksEventReasons.html)。同理，RoCEv2 端口微突发仅持续 `20 ms`–`50 ms`。

调用 `tools/arith.py nyquist_scrape`（见 [OBS-01](./01-telemetry-math-histograms.md)）复算周期 $`T_s`$ 点采样对持续时间 $`\tau`$ 尖峰的检出率 $`P_{\text{det}} = \min(1, \tau / T_s)`$、漏检率 $`P_{\text{miss}} = 1 - P_{\text{det}}`$ 与 Nyquist 门槛 $`f_{\text{Nyquist}} = 2 / \tau`$：

```bash
$ python3 tools/arith.py nyquist_scrape 15 0.1 60
detect 0.67%, miss 99.33%, Nyquist >= 20.00 Hz, >=2 resets/scrape 2.65%
$ python3 tools/arith.py nyquist_scrape 15 0.05 60
detect 0.33%, miss 99.67%, Nyquist >= 40.00 Hz, >=2 resets/scrape 2.65%
$ python3 tools/arith.py nyquist_scrape 15 0.02 60
detect 0.13%, miss 99.87%, Nyquist >= 100.00 Hz, >=2 resets/scrape 2.65%
```

![15 秒常规抓取对 100 ms 功率尖峰漏检率高达 99.33%](assets/18-gpu-rdma-hardware-telemetry/fig-03.svg)

对照图 `fig-03` 中采样周期从 `15 s` 收紧至 `5 s`、`1 s`、`500 ms` 与 `200 ms` 的漏检曲线：

- **`100 ms` 功率阶跃（`600 W`→`1000 W`，Nyquist $`\ge 20.00\text{ Hz}`$ 即周期 $`\le 50\text{ ms}`$）**：`15 s` 抓取检出率仅 `0.67%`、漏检 `99.33%`；收紧至 `5 s`、`1 s`、`500 ms`、`200 ms` 仍分别漏检 `98.0%`、`90.0%`、`80.0%` 与 `50.0%`。节点侧采样周期压至 `<= 100 ms` 才能保证理论点采样下每个 `100 ms` 脉冲至少落入 `1` 点，压至 `<= 50 ms`（$`\ge 20\text{ Hz}`$）才满足 Nyquist 无混叠下限。
- **`50 ms` PFC 微突发（Nyquist $`\ge 40.00\text{ Hz}`$）与 `20 ms` 掉压尖峰（Nyquist $`\ge 100.00\text{ Hz}`$）**：前者在 `15 s`–`200 ms` 下漏检 `99.67%`、`99.0%`、`95.0%`、`90.0%`、`75.0%`；后者漏检 `99.87%`（检出 `0.13%`）、`99.6%`、`98.0%`、`96.0%`、`90.0%`；PromQL `rate()`/`increase()` 虽会自动补偿单次计数器归零 [[24]](https://prometheus.io/docs/prometheus/latest/querying/functions/)，但若计数器按均值 `60 s` 异常重置，单个 `15 s` 抓取间隔内发生 $`\ge 2`$ 次重置吞掉中间增量的泊松概率为 `2.65%`（见 [OBS-01](./01-telemetry-math-histograms.md)）。同时须弃用 Ampere（除 GA100）及更新架构上默认返回 `1 s` 均值的 `nvmlDeviceGetPowerUsage` [[2]](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceQueries.html)，改读瞬时功耗字段 `DCGM_FI_DEV_POWER_USAGE_INSTANT`（Field `157` [[26]](https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html)）。

### 2.2 万卡高频采样的写入洪峰算术：为什么不宜把 `50 ms` 全量推向中心 TSDB

考察 `16,384` 卡集群（`2,048` 节点 × `8` 卡），每卡精选 `18` 个核心硬件与 RNIC 指标（见 [OBS-06](./06-tsdb-gorilla-internals.md)、[OBS-07](./07-cardinality-explosion.md)）：

```bash
$ python3 tools/arith.py cardinality 3072 16384 18
active series 294,912, Head RAM 864.0 MiB (0.844 GiB)
$ python3 tools/arith.py gorilla 294912 0.05 59 96 22
1.366 B/sample (11.71x vs 16B), daily 696.25 GB/day
$ python3 tools/arith.py gorilla 294912 15 59 96 22
1.366 B/sample (11.71x vs 16B), daily 2.32 GB/day
$ python3 tools/arith.py cardinality 3072 16384 18 256
active series 75,497,472, Head RAM 221184.0 MiB (216.000 GiB)
```

1. **`300x` 存储落差**：`294,912` 条序列按 `50 ms` 直写中心 TSDB 高达 `589.82 万`点/秒，按 `1.366 B/sample` 计日增 `696.25 GB/day`；边缘聚合后按 `15 s` 上报则日增仅 `2.32 GB/day`，Head 内存 `864.0 MiB`（`0.844 GiB`）。
2. **禁止拼接 `step_id` 与 `qp_num`**：若混入每卡 `256` 个 `qp_num`，序列升至 `75,497,472` 条，Head 内存升至 `216.0 GiB` 触发 OOM。
3. **零抖动采集**：避免定时 fork `nvidia-smi` 子进程（单次 `15`–`40 ms` 抢占核即可延迟万卡屏障），应用常驻守护进程直调 NVML 动态库并 `pread` 预打开 `sysfs`。

### 2.3 边缘毫秒环形缓冲 + 双轨分流导出器工程实现

![边缘毫秒环存加双轨分流，兼顾 50 ms 保真与 864 MiB 内存](assets/18-gpu-rdma-hardware-telemetry/fig-04.svg)

核算单机环存容量预算：单机 `8` 卡按 `50 ms` 保留 `60 s` 窗口（`1,200` 槽），叠加突发刷盘缓冲（`arith.py ringbuf 200000 50000 200 128` 计入 `8 B` 记录头为 `3.89 MiB`），对齐分配 `4.00 MiB` 静态内存环即可零 GC 运行。对照图 `fig-04` 四层架构：

1. **硬件寄存器层（`50`–`100 ms`）**：守护进程绑管理核（CPU `< 0.5%`），`100 ms` 读 NVML 功率/频率/GPM，`50 ms` `pread` 读 `mlx5` `hw_counters`，秒级读光模块 CMIS DOM。
2. **边缘环存层（`60 s` 无锁窗）**：写入 `4.00 MiB` 环存并实时更新 `15 s` 窗口极值保持器（`max_power_instant_w`、`min_sm_clock_mhz`）。
3. **双轨分流层（`300x` 降载）**：轨道 A 每 `15 s` 向 TSDB 暴露窗口 `max`/`p99`/`mean`（`2.32 GB/day` 稳态下 `100%` 捕获 `600 W`→`1000 W` 峰值）；轨道 B 在功率 `> 850 W` 或命中节流位时，将前后 `60 s` 原始 `50 ms` 波形异步压缩写入 ClickHouse（见 [OBS-11](./11-columnar-log-engines.md)）。

```go
package edgetelem

import "sync/atomic"

const (
	RingSlots    = 60 * 1000 / 50      // 1200 槽保留最近 60 s 完整 50 ms 波形
	PowerTripW   = 850                 // > 850 W 触发 60 s 原始波形转储
	ThrottleMask = uint64(0x20 | 0x40 | 0x80) // SW_THERMAL (0x20) | HW_THERMAL (0x40) | HW_POWER_BRAKE (0x80)
)

type FastSample struct {
	TsUnixMs                 int64
	PowerInstantW, SmClockMHz uint16
	TensorActivePm           uint16 // PIPE_TENSOR_ACTIVE 千分比 (24 = 2.4%)
	ThrottleBits, PfcRxPause uint64
}

type GPURing struct {
	Slots                    [RingSlots]FastSample
	WriteIdx                 uint32
	WindowMaxW, WindowMinMHz atomic.Uint32
}

func (r *GPURing) Record(s FastSample, dumpCh chan<- int, gpuID int) {
	r.Slots[r.WriteIdx%RingSlots] = s
	r.WriteIdx++
	for {
		m := r.WindowMaxW.Load()
		if uint32(s.PowerInstantW) <= m || r.WindowMaxW.CompareAndSwap(m, uint32(s.PowerInstantW)) {
			break
		}
	}
	if s.PowerInstantW > PowerTripW || (s.ThrottleBits&ThrottleMask) != 0 {
		select { // 满则非阻塞丢弃，故障风暴时绝不反压阻塞采集核
		case dumpCh <- gpuID:
		default:
		}
	}
}
```

---

## 第 3 章 · RDMA 网卡与交换机微突发遥测：`mlx5` 硬件计数器、光模块 DOM 与 PFC/ECN 传导链

当 `PIPE_TENSOR_ACTIVE` 证实在集体通信期空转后，排障切入连接万卡集群的双平面/轨道优化 200G/400G（及新一代 800G）RoCEv2 无损网络（如 Alibaba HPN `15K` 卡双平面网 [[9]](https://dl.acm.org/doi/10.1145/3651890.3672265) 与 Meta 400G RoCE 训练网 [[10]](https://dl.acm.org/doi/10.1145/3651890.3672233)）。RDMA 硬件卸载绕过内核，Socket 探针（见 [OBS-04](./04-ebpf-zero-code-telemetry.md)）看不到流量；且因 PFC 逐跳流控存在 [[12]](https://dl.acm.org/doi/10.1145/2934872.2934908)，交换机拥塞时常规丢包率仍可显示 `0.00%`，但单卡 `AllReduce` 吞吐可跌去 85% 以上（如下文 `45.0`→`6.2 GB/s` 算例）。

### 3.1 RoCEv2 拥塞与物理误码四层传导：为什么零丢包下带宽从 `45.0 GB/s` 跌至 `6.2 GB/s`

ConnectX-7（`mlx5`）RoCEv2 依赖两道防线：端到端 DCQCN 在交换机队列越过标记起始水位 $`K_{\min}`$ 时按概率打 `ECN CE` 标记，由接收端（`NP`）回发 `CNP` 令发送端（`RP`）降速 [[11]](https://dl.acm.org/doi/10.1145/2785956.2787484)；逐跳 IEEE 802.1Qbb PFC 在入端口无损缓冲逼近 `XOFF` 阈值时发送 `PAUSE` 帧冻结上游队列 [[15]](https://web.archive.org/web/20261110125255/https://1.ieee802.org/dcb/802-1qbb/)（下文以 400G ToR 示例水位 `200 KiB` ECN 与 `600 KiB` PFC 推演；DCQCN 原文 40G 实验实配为 $`K_{\min}=5\text{ KB}, K_{\max}=200\text{ KB}`$）。

![RoCEv2 拥塞与物理误码沿四层传导，拖垮集体通信吞吐](assets/18-gpu-rdma-hardware-telemetry/fig-05.svg)

对照图 `fig-05`，三类异常沿硬件计数器链把单卡 400G `NCCL AllReduce` 带宽从 `45.0 GB/s` 打穿至 `6.2 GB/s`：

1. **交换机微突发 → CNP 降速与 PFC 暂停**：ToR MMU 越过 `200 KiB` 触发接收端 `np_cnp_sent` 与发送端 `rp_cnp_handled` [[25]](https://raw.githubusercontent.com/torvalds/linux/master/drivers/infiniband/hw/mlx5/counters.c) 降速；冲破 `600 KiB` 时 ToR 发 `XOFF`，发送端收到暂停帧后 `rx_prio_pause` 激增并停发 [[13]](https://docs.kernel.org/networking/device_drivers/ethernet/mellanox/mlx5/counters.html)。
2. **接收端主机拥塞 → 反向吐出 PFC**：本机 PCIe 争用、ACS 误开绕行 CPU 或 WQ 耗尽前，网卡主动向 ToR 发送 PFC 暂停帧（`tx_prio_pause` 突增——注意 `tx_prio_pause` 代表本机网卡拥塞向外发送暂停帧，是反压源头；`rx_prio_pause` 代表本机收到对端暂停帧被迫停发，是受害者）[[13]](https://docs.kernel.org/networking/device_drivers/ethernet/mellanox/mlx5/counters.html)；缓冲耗尽则递增 `out_of_buffer` [[25]](https://raw.githubusercontent.com/torvalds/linux/master/drivers/infiniband/hw/mlx5/counters.c) 丢包。
3. **800G 光模块衰耗 → Go-Back-N 重传**：端面脏污令 CMIS DOM/VDM 寄存器 [[14]](https://www.oiforum.com/wp-content/uploads/OIF-CMIS-05.2.pdf) 读出接收光功率跌破告警线（如 `< -8.5 dBm`）、纠错前误码率越限（如 `Pre-FEC BER > 1e-5`）；偶发坏帧引发 PSN 跳号递增 `packet_seq_err`，未开选择性重传或乱序接收（OOO）时触发整窗重传。

### 3.2 `mlx5` 计数器、光模块 CMIS DOM 与交换机 PFC Watchdog 采集

```bash
# 1. mlx5 协议层硬件计数器 (稳态下错误类增量应为 0)
$ head -n 1 /sys/class/infiniband/mlx5_0/ports/1/hw_counters/{out_of_buffer,packet_seq_err,local_ack_timeout_err,np_cnp_sent,rp_cnp_handled,rnr_nak_retry_err}
out_of_buffer: 0 | packet_seq_err: 142 | local_ack_timeout_err: 19 | np_cnp_sent: 84920 | rp_cnp_handled: 61305 | rnr_nak_retry_err: 0

# 2. Priority 3 无损队列 PFC 帧数、暂停微秒数与物理 CRC
$ ethtool -S eth0 | grep -E "prio3_pause|crc_errors_phy"
     tx_prio3_pause: 41280          # 本机网卡拥塞主动外发 PAUSE (本机反压源!)
     rx_prio3_pause: 310            # 收到上游 PAUSE 被迫停发
     rx_crc_errors_phy: 18          # 物理层 CRC 错包

# 3. 800G 光模块 CMIS DOM 收光功率与 Pre-FEC BER (-m 模块信息, -c 物理计数器与 BER)
$ mlxlink -d mlx5_0 -m -c
Module Info: Temp = 54 C, Rx Power Lane 0..7 = -9.1 dBm (WARN < -8.5 dBm)
Effective Errors: Raw Physical BER (Pre-FEC) = 3.8e-05 (WARN > 1e-05), Effective BER = 0
```

交换机侧（SONiC）除订阅端口共享缓冲峰值水位外，需显式开启默认关闭的 PFC Watchdog（检测窗按官方建议设在百毫秒量级，如 `200 ms`）：单队列在检测窗内持续处于 `XOFF` 且零转发时自动切为丢包（`drop`）斩断环形风暴，并将 `COUNTERS_DB` 中队列状态 `PFC_WD_QUEUE_STATUS` 置为 `stormed`、递增死锁计数 `PFC_WD_QUEUE_STATS_DEADLOCK_DETECTED` [[23]](https://github.com/sonic-net/SONiC/wiki/PFC-Watchdog)。

---

## 第 4 章 · 16,384 卡同步屏障反转与慢节点（Straggler）秒级定位

在 `16,384` 卡同步训练中定位唯一慢节点（Straggler），必须先解开批量同步并行（`BSP`）的屏障传染错觉 [[8]](https://www.usenix.org/conference/nsdi24/presentation/jiang-ziheng) [[21]](https://dl.acm.org/doi/10.1145/79173.79181)。

### 4.1 【示意】`BSP` 屏障反转悖论：为什么 `16,383` 张好卡全在报通信慢
设正常训练步长 `180 ms` = `145 ms` 前反向计算 + `35 ms` `AllReduce`。现 `Rank 7142` 因散热退化降频至 `1125 MHz`，计算耗时拖至 `385 ms`（慢 `+240 ms`），总步长涨至 `420 ms`。

![同步屏障令 16,383 张健康卡空等 240 ms，真慢卡反无等待](assets/18-gpu-rdma-hardware-telemetry/fig-06.svg)

观察图 `fig-06` 的跨卡反转：`16,383` 张健康卡在 `145 ms` 入障后被迫自旋空等 `240 ms`（`Tensor 2.4%`），再花 `35 ms` 传完数据，表面通信耗时升至 `275 ms`；而真凶 `Rank 7142` 在 `385 ms` 最后入障，屏障等待恰为 `0 ms`，通信耗时仅 `35 ms`。

设第 $`k`$ 步 Rank $`r`$ 入障时刻为 $`t_{\text{enter}}^{(k)}(r)`$，退障时刻为 $`t_{\text{exit}}^{(k)}(r)`$，则表面通信耗时 $`D_{\text{coll}}^{(k)}(r)`$ 拆解为被动等待 $`W_{\text{wait}}^{(k)}(r)`$ 与真实传输 $`D_{\text{xfer}}^{(k)}`$：

$$D_{\text{coll}}^{(k)}(r) = \underbrace{\left(\max_{j \in G} t_{\text{enter}}^{(k)}(j) - t_{\text{enter}}^{(k)}(r)\right)}_{\text{被动屏障等待 } W_{\text{wait}}^{(k)}(r)} + \underbrace{\left(t_{\text{exit}}^{(k)}(r) - \max_{j \in G} t_{\text{enter}}^{(k)}(j)\right)}_{\text{真实通信传输 } D_{\text{xfer}}^{(k)}}$$

记入障极差 $`\Delta t_{\text{enter}}^{(k)} = \max_r t_{\text{enter}}^{(k)}(r) - \min_r t_{\text{enter}}^{(k)}(r)`$：若 $`\Delta t_{\text{enter}}^{(k)} > 20\text{ ms}`$ 且 $`D_{\text{xfer}}^{(k)} \approx 35\text{ ms}`$，慢节点即为最晚入障点 $`r^* = \arg\max_r t_{\text{enter}}^{(k)}(r)`$；若 $`\Delta t_{\text{enter}}^{(k)} < 5\text{ ms}`$ 而 $`D_{\text{xfer}}^{(k)} > 80\text{ ms}`$，则确认存在 RDMA 网络慢边。

### 4.2 异步 `CUDA Event` 与 NCCL `Flight Recorder` 协同实现

常驻 `7×24` 开启全量 Kineto / `nsys` 算子追踪往往带来可观吞吐损耗与每天数十 TB 追踪文件（下文图 `fig-08` 按 `3%–12%`、`> 80 TB/day`、离线解析 `> 30 min` 估算对比）。`MegaScale` [[8]](https://www.usenix.org/conference/nsdi24/presentation/jiang-ziheng) 使用流内异步 `CUDA Event` [[18]](https://docs.pytorch.org/docs/stable/generated/torch.cuda.Event.html) 记录各阶段耗时（原文称开销可忽略），PyTorch `Flight Recorder` [[17]](https://docs.pytorch.org/tutorials/unstable/flight_recorder_tutorial.html) 则用内存环形缓冲（默认 `2000` 槽，下文设 `2048` 槽）记录集体通信事件，工程上可将采集损耗控制在 `< 0.5%` 量级：

![CUDA Event 拆解入障偏斜，Flight Recorder 秒级锁定慢卡](assets/18-gpu-rdma-hardware-telemetry/fig-07.svg)

如图 `fig-07`（以 `seq=8042` 为例）：阶段一在计算流与通信流交界记录 `CUDA Event`，滞后一步通过 `event.query()` 无阻塞回收 $`t_{\text{compute}}`$ 与 $`t_{\text{enter}}`$，同时 `TORCH_NCCL_TRACE_BUFFER_SIZE=2048` 持续记录最近 `2048` 次集体通信状态；阶段二当步长 `420 ms` 越过 `220 ms` 阈值时，定界引擎按 `seq=8042` 锁定晚到 `+240 ms` 的 `Rank 7142`，或在 `600 s` Watchdog 超时转储环存后，比对各 Rank 的 `collective_seq_id`（及 `pg_status`）定位未入障的掉卡节点。

```python
# 启动注入: TORCH_NCCL_TRACE_BUFFER_SIZE=2048 TORCH_NCCL_DUMP_ON_TIMEOUT=1 TORCH_NCCL_HEARTBEAT_TIMEOUT_SEC=600
import torch

class NonBlockingStepTimer:
    def __init__(self):
        self.prev, self.curr = None, None

    def mark_step_start(self, comp_s: torch.cuda.Stream):
        evs = tuple(torch.cuda.Event(enable_timing=True) for _ in range(3))
        evs[0].record(comp_s)
        self.curr = evs

    def mark_collective_enter(self, comm_s: torch.cuda.Stream):
        self.curr[1].record(comm_s)

    def mark_exit_and_harvest(self, comm_s: torch.cuda.Stream):
        self.curr[2].record(comm_s)
        out = None
        if self.prev and self.prev[2].query(): # 非阻塞轮询上一步，严禁 synchronize()
            out = (self.prev[0].elapsed_time(self.prev[1]), self.prev[1].elapsed_time(self.prev[2]))
        self.prev = self.curr
        return out
```

### 4.3 三代遥测架构对比与静默数据损坏（SDC）防护

![边缘毫秒采样配 Flight Recorder，兼顾万卡零干扰与秒级定界](assets/18-gpu-rdma-hardware-telemetry/fig-08.svg)

对照图 `fig-08`：方案 ① 常规 `15 s` 轮询（`< 0.1%` 损耗，`2.32 GB/day`）因 `GPU-Util` 虚标 `100%`、漏检 `99.33%` 的 `100 ms` 尖峰且误判网络而失明；方案 ② `7×24` 全量算子追踪损耗 `3%–12%`、日增 `> 80 TB/day`、解析 `> 30 min`；方案 ③ 凭边缘 `50 ms` 环存（全捕获 $`\ge 50\text{ ms}`$ 瞬态峰值、满足 $`\ge 100\text{ ms}`$ 脉冲 Nyquist 下限）+ `2048` 槽 `Flight Recorder`，以约 `< 0.5%` 估算损耗与 `2.32 GB/day` 稳态存储实现秒级定界。此外，大规模芯片存在不触发硬件报错的静默数据损坏（`SDC` [[22]](https://arxiv.org/abs/2102.11245)，Llama-3 万卡预训练亦记录 `6` 次 `SDC` 中断 [[7]](https://arxiv.org/abs/2407.21783)）；工程实践中遇非预期 Loss `NaN` 回滚 Checkpoint 时，可在全部 GPU 并行执行短时确定性 Golden GEMM 哈希比对筛查坏卡。

---

## 第 5 章 · Runbook：万卡 GPU/RDMA 遥测治理与慢节点自动定界清单

![万卡训练吞吐跌落（MFU 骤降或通信超时）自动定界决策树](assets/18-gpu-rdma-hardware-telemetry/fig-09.svg)

当监控中心收到训练单步耗时从基线 `180 ms` 恶化至 `> 220 ms`（`MFU` 骤降）或触发 `600 s` NCCL Watchdog 告警时，遵循图 `fig-09` 的分流决策树（核查入障极差 $`\Delta t_{\text{enter}} > 20\text{ ms}`$ vs $`< 5\text{ ms}`$、归约传输 $`> 80\text{ ms}`$、SM 降频 `1125 MHz`、光模块 `BER > 1e-5` 及 `Xid 79/119`），按以下 12 项量化 Runbook 逐条执行：

- [ ] **1. 废止单一 `GPU-Util` 告警，上线 `PIPE_TENSOR_ACTIVE` 屏障空转检测**：执行 `dcgmi dmon -e 203,1002,1003,1004,1005 -d 1000` 核对采集字段。判据：生产 `dcgm-exporter` 必须开启 Field `1002`–`1012`；当作业平均 `DCGM_FI_DEV_GPU_UTIL > 95%` 但 `DCGM_FI_PROF_PIPE_TENSOR_ACTIVE * 100 < 3%` 且 `SM_OCCUPANCY * 100 < 8%` 持续 `2 min` 时，立即判定为集体通信屏障空转而非算力饱和。
- [ ] **2. 校准节点侧瞬时功率与微突发采样周期满足 Nyquist 门限**：运行 `python3 tools/arith.py nyquist_scrape <scrape_s> 0.1 60` 复算漏检率并核查节点边缘代理配置。判据：必须采集瞬时寄存器 `DCGM_FI_DEV_POWER_USAGE_INSTANT`（禁用仅看 `1 s` 均值指标），节点内存环采样间隔须 `<= 100 ms`（推荐 `50 ms` 即 `20 Hz`），并在 `15 s` 导出窗口同时暴露 `max` 与 `p99` 包络序列。
- [ ] **3. 严守万卡 TSDB 基数门禁与边缘双轨存储预算**：运行 `python3 tools/arith.py cardinality 3072 <gpus> <metrics>` 审计指标标签。判据：Prometheus Relabel 规则严禁放行 `step_id`、`qp_num`、`pid` 等高基数动态标签（防止万卡 Head 内存膨胀至 `216.0 GiB`），将每万卡稳态序列压在 `< 350,000` 条（内存 `< 1.0 GiB`），`50 ms` 原始波形仅在功率 `> 850 W` 或硬件节流越限时按前后 `60 s` 切片写入列式库。
- [ ] **4. 绑定边缘遥测守护进程 CPU 亲和性并压死 `< 0.5%` 开销红线**：在计算节点执行 `taskset -cp <agent_pid>` 与 `ps -o pcpu,rss -p <agent_pid>`。判据：严禁定时 fork `nvidia-smi` 或 `ethtool` 子进程；采集守护进程必须通过 `cpuset` 隔离至非训练预留核，整机 CPU 占用 `< 0.5%`、常驻内存环 `<= 16 MiB`，异步转储通道满时立即非阻塞丢弃，杜绝遥测进程引发 OS Jitter。
- [ ] **5. 首步计算入障极差 $`\Delta t_{\text{enter}}`$ 一刀剥离「慢计算」与「慢网络」**：查询定界引擎最近 `20` 步各 Rank 的 `CUDA Event` 拆解摘要。判据：若同通信组 $`\Delta t_{\text{enter}} > 20\text{ ms}`$ 且真实传输 $`D_{\text{xfer}}`$ 正常，锁定 $`\arg\max_r t_{\text{enter}}(r)`$（`W_wait = 0 ms`）的最晚入障节点查单机计算/主机卡顿；若 $`\Delta t_{\text{enter}} < 5\text{ ms}`$ 而 $`D_{\text{xfer}} > 80\text{ ms}`$，转入第 8–10 项排查 RDMA 网络慢边。
- [ ] **6. 排查计算慢节点的时钟节流位掩码与水冷/供电异常**：对最晚入障 GPU 执行 `dcgmi dmon -e 100,112,140,150,155,157,190` 检查节流原因位掩码（Field `112`）与显存/核心温度（Field `140`/`150`）。判据：若命中 `SW_THERMAL_SLOWDOWN`（`0x20`，逼近固件设定的核心或 HBM 最高工作温度）、`HW_THERMAL_SLOWDOWN`（`0x40`）或 `HW_POWER_BRAKE_SLOWDOWN`（`0x80`），导致负载期 `SM_CLOCK < 1350 MHz`（如跌至 `1125 MHz`），立即标记节点 Cordon 并切换热备机接续训练。
- [ ] **7. 定位 GPU 空闲但入障迟到的宿主机 CPU / PCIe / 存储阻塞**：当迟到 Rank 的 `t_compute` 正常但相邻两步内核发射间隙拉长时，联动 `OBS-14` 节点剖析指标核查。判据：检查 DataLoader 工作线程是否被内核 `kswapd` / 容器抢占、NVMe 读取是否超时，并执行 `lspci -vvv | grep -i ACSCtl` 确认 PCIe Switch 已关闭 `SrcValid` 重定向且 `DCGM_FI_DEV_PCIE_REPLAY_COUNTER` 零增长。
- [ ] **8. 审计 `mlx5` 协议层错误计数器拦截缓冲区溢出与乱序重传**：在慢通信组节点读取 `/sys/class/infiniband/mlx5_*/ports/1/hw_counters/`。判据：训练期间 `out_of_buffer`、`local_ack_timeout_err`、`rnr_nak_retry_err` 速率必须严格为 `0`；若 `packet_seq_err` 每分钟增量 `> 10`，立即核查对端光模块误码率及交换机动态路由与网卡乱序接收（OOO）配置匹配性。
- [ ] **9. 区分 `tx_prio_pause` 与 `rx_prio_pause` 揪出 PFC 流控风暴源头**：执行 `ethtool -S <rdma_netdev> | grep pause` 并比对 ToR 交换机端口水位。判据：若某节点 `tx_prio3_pause` 速率持续 `> 1,000 frames/s`（而同轨发送节点 `rx_prio3_pause` 被动飙升），表明该节点自身接收侧拥塞正在向外狂发 PAUSE 反向阻塞交换机，立即隔离该 `tx_prio3_pause` 源头网卡；同时核验交换机 SONiC 已显式开启默认关闭的 `PFC Watchdog`（如 `200 ms` 检测窗自动丢包熔断）。
- [ ] **10. 巡检 400G/800G 光模块 CMIS DOM 光功率与 `Pre-FEC BER` 衰减**：执行 `mlxlink -d mlx5_<N> -m -c` 采集模块光功率与物理层误码率指标。判据：各通道接收光功率 `Rx Power` 须 `>= -8.5 dBm`、模块温度 `< 68 °C`；一旦 `Pre-FEC BER > 1e-5`（哪怕 `Post-FEC Effective BER` 仍为 `0`）或 `Uncorrected Codewords > 0`，在下次保存 Checkpoint 窗口预防性下线清洁或更换光模块。
- [ ] **11. 解析 NCCL `Flight Recorder` 环存定界 `600 s` 集体通信挂死**：确认训练容器已注入 `TORCH_NCCL_TRACE_BUFFER_SIZE=2048` 与 `TORCH_NCCL_DUMP_ON_TIMEOUT=1`。判据：超时转储后比对各 Rank 最新 `collective_seq_id`（及 `pg_status`）——缺失最新 `collective_seq_id` 的 Rank 联查 `dmesg` 是否抛出致命 `Xid 48` / `79` / `94` / `119` 或 `DCGM_FI_DEV_ROW_REMAP_FAILURE == 1`；全员同停在 `"started"` 状态则定位跨轨骨干链路中断或 PFC 死锁。
- [ ] **12. 部署 `NaN` 触发式 Golden GEMM 校验拦截静默数据损坏（SDC）**：监控训练步 `grad_norm` 与 Loss 有限性。判据：当单步突发非预期 `NaN/Inf` 且排除学习率溢出后，恢复训练前自动在作业全部 GPU 上执行 `15 s` 标准 FP16/BF16 大矩阵乘确定性哈希比对，算术校验不一致的 GPU 立即打污点（Taint）下线送修 RMA。

## 延伸阅读

- 📎 [OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](./01-telemetry-math-histograms.md)：回溯第 2 章 `arith.py nyquist_scrape` 的点采样检测概率与计数器重置数学推导。
- 📎 [OBS-06｜时序与高基数｜时序引擎内部解剖：Gorilla 双重增量与 XOR 压缩、倒排索引（Postings）、WAL 回放内存峰值与块合并](./06-tsdb-gorilla-internals.md) 与 [OBS-07｜时序与高基数｜高基数内存爆炸与限流护栏：动态标签乘法放大、Series Churn 序列抖动、Relabel 拦截与多租户配额](./07-cardinality-explosion.md)：理解为什么万卡 `50 ms` 原始序列不能直写中心 TSDB，以及 `qp_num` 标签如何瞬间撑爆 `216.0 GiB` Head 内存。
- 📎 [OBS-14｜持续剖析与关联｜全集群持续性能剖析：PMU 硬件采样、Frame Pointer vs DWARF/ORC/eBPF 栈回溯、JIT 符号化与低开销证明](./14-continuous-profiling-ebpf.md)：当第 4 章定位出某 Rank 属于宿主机 CPU 或 DataLoader 阻塞型慢节点时，无缝衔接 eBPF On-CPU / Off-CPU 剖析抓取宿主机内核与 Python 调用栈。
- 📎 [OBS-16｜持续剖析与关联｜变更感知与自动定界工程：发布/配置/开关事件接入、对照窗口统计检验与依赖拓扑上游根因收敛](./16-change-aware-triage.md)：将固件升级、NCCL 版本切换与交换机 QoS 水位调整纳入统一变更事件流，秒级关联训练吞吐退化（GPU 内核优化详见 [`从 0 开始 GPU 优化`](https://zyaochen.github.io/zero-to-gpu/)，无损网络架构详见 [`SRE-Network`](https://zyaochen.github.io/sre-network/)）。
- 📎 [CTL-18｜GPU 功耗墙与热降频](https://zyaochen.github.io/sre-control/18-gpu-power-thermal-throttling/)（SRE-Control）：降频原因字段背后的功率与时钟控制
- 📎 [FAC-18｜GPU 机群硬件故障统计](https://zyaochen.github.io/sre-facility/18-gpu-fleet-hardware-failures/)（SRE-Facility）：GPU 机群硬件故障的统计口径

## 参考文献

[1] NVIDIA. Feature Overview — NVIDIA DCGM Documentation [https://docs.nvidia.com/datacenter/dcgm/latest/user-guide/feature-overview.html](https://docs.nvidia.com/datacenter/dcgm/latest/user-guide/feature-overview.html)

[2] NVIDIA. Device Queries — NVML API Reference Guide [https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceQueries.html](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceQueries.html)

[3] NVIDIA. NVIDIA DCGM Exporter (`dcgm-exporter`) [https://github.com/NVIDIA/dcgm-exporter](https://github.com/NVIDIA/dcgm-exporter)

[4] Aakanksha Chowdhery et al. PaLM: Scaling Language Modeling with Pathways. Journal of Machine Learning Research, Vol. 24 (2023) [https://jmlr.org/papers/v24/22-1144.html](https://jmlr.org/papers/v24/22-1144.html)

[5] Vijay Anand Korthikanti et al. Reducing Activation Recomputation in Large Transformer Models. Proceedings of MLSys (2023) [https://proceedings.mlsys.org/paper_files/paper/2023/hash/80083951326cf5b35e5100260d64ed81-Abstract-mlsys2023.html](https://proceedings.mlsys.org/paper_files/paper/2023/hash/80083951326cf5b35e5100260d64ed81-Abstract-mlsys2023.html)

[6] Michael Andersch et al. (NVIDIA). NVIDIA Hopper Architecture In-Depth. NVIDIA Technical Blog (2022) [https://developer.nvidia.com/blog/nvidia-hopper-architecture-in-depth/](https://developer.nvidia.com/blog/nvidia-hopper-architecture-in-depth/)

[7] Aaron Grattafiori, Abhimanyu Dubey et al. (AI @ Meta). The Llama 3 Herd of Models. arXiv:2407.21783 (2024) [https://arxiv.org/abs/2407.21783](https://arxiv.org/abs/2407.21783)

[8] Ziheng Jiang et al. MegaScale: Scaling Large Language Model Training to More Than 10,000 GPUs. USENIX NSDI (2024) [https://www.usenix.org/conference/nsdi24/presentation/jiang-ziheng](https://www.usenix.org/conference/nsdi24/presentation/jiang-ziheng)

[9] Kun Qian et al. Alibaba HPN: A Data Center Network for Large Language Model Training. ACM SIGCOMM (2024) [https://dl.acm.org/doi/10.1145/3651890.3672265](https://dl.acm.org/doi/10.1145/3651890.3672265)

[10] Adithya Gangidi et al. RDMA over Ethernet for Distributed Training at Meta Scale. ACM SIGCOMM (2024) [https://dl.acm.org/doi/10.1145/3651890.3672233](https://dl.acm.org/doi/10.1145/3651890.3672233)

[11] Yibo Zhu et al. Congestion Control for Large-Scale RDMA Deployments. ACM SIGCOMM (2015) [https://dl.acm.org/doi/10.1145/2785956.2787484](https://dl.acm.org/doi/10.1145/2785956.2787484)

[12] Chuanxiong Guo et al. RDMA over Commodity Ethernet at Scale. ACM SIGCOMM (2016) [https://dl.acm.org/doi/10.1145/2934872.2934908](https://dl.acm.org/doi/10.1145/2934872.2934908)

[13] Linux Kernel Documentation. Ethtool counters (`mlx5`) (2023) [https://docs.kernel.org/networking/device_drivers/ethernet/mellanox/mlx5/counters.html](https://docs.kernel.org/networking/device_drivers/ethernet/mellanox/mlx5/counters.html)

[14] Optical Internetworking Forum (OIF). Common Management Interface Specification (CMIS), Revision 5.2 (2022) [https://www.oiforum.com/wp-content/uploads/OIF-CMIS-05.2.pdf](https://www.oiforum.com/wp-content/uploads/OIF-CMIS-05.2.pdf)

[15] IEEE 802.1 Working Group. 802.1Qbb — Priority-based Flow Control (2011) [https://web.archive.org/web/20261110125255/https://1.ieee802.org/dcb/802-1qbb/](https://web.archive.org/web/20261110125255/https://1.ieee802.org/dcb/802-1qbb/)

[16] NVIDIA. NCCL Device Primitives (`src/device/prims_simple.h`) [https://github.com/NVIDIA/nccl/blob/master/src/device/prims_simple.h](https://github.com/NVIDIA/nccl/blob/master/src/device/prims_simple.h)

[17] Chirag Pandya & Junjie Wang. Flight Recorder for Debugging Stuck Jobs — PyTorch Tutorials [https://docs.pytorch.org/tutorials/unstable/flight_recorder_tutorial.html](https://docs.pytorch.org/tutorials/unstable/flight_recorder_tutorial.html)

[18] PyTorch Contributors. `torch.cuda.Event` — PyTorch Documentation [https://docs.pytorch.org/docs/stable/generated/torch.cuda.Event.html](https://docs.pytorch.org/docs/stable/generated/torch.cuda.Event.html)

[19] NVIDIA. XID Errors — NVIDIA Deployment Documentation [https://docs.nvidia.com/deploy/xid-errors/latest/index.html](https://docs.nvidia.com/deploy/xid-errors/latest/index.html)

[20] NVIDIA. NvmlClocksEventReasons — NVML API Reference Guide [https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlClocksEventReasons.html](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlClocksEventReasons.html)

[21] Leslie G. Valiant. A Bridging Model for Parallel Computation. Communications of the ACM, Vol. 33, No. 8 (1990) [https://dl.acm.org/doi/10.1145/79173.79181](https://dl.acm.org/doi/10.1145/79173.79181)

[22] Harish Dattatraya Dixit et al. Silent Data Corruptions at Scale. arXiv:2102.11245 (2021) [https://arxiv.org/abs/2102.11245](https://arxiv.org/abs/2102.11245)

[23] SONiC Community. PFC Watchdog — SONiC Wiki [https://github.com/sonic-net/SONiC/wiki/PFC-Watchdog](https://github.com/sonic-net/SONiC/wiki/PFC-Watchdog)

[24] Prometheus Authors. Query functions — Prometheus Documentation [https://prometheus.io/docs/prometheus/latest/querying/functions/](https://prometheus.io/docs/prometheus/latest/querying/functions/)

[25] Linux Kernel Contributors. `mlx5` InfiniBand/RoCE `sysfs` Hardware Counters (`drivers/infiniband/hw/mlx5/counters.c`) [https://raw.githubusercontent.com/torvalds/linux/master/drivers/infiniband/hw/mlx5/counters.c](https://raw.githubusercontent.com/torvalds/linux/master/drivers/infiniband/hw/mlx5/counters.c)

[26] NVIDIA. Field Identifiers — NVIDIA DCGM Documentation [https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html](https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html)

---

上一篇：[OBS-17｜持续剖析与关联｜战情看板设计与认知负荷控制：L0–L2 分层下钻、坐标轴失真与平滑假象、色盲安全编码与指挥视图](./17-dashboard-cognitive-load.md) · [目录](./README.md) · 下一篇：[OBS-19｜AI 遥测与成本｜大模型推理与 Agent 链路可观测：流式 TTFT/TPOT 口径、KV Cache 命中遥测、GenAI 语义约定与长链路成本归因](./19-llm-inference-agent-tracing.md)

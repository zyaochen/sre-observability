# OBS-06｜时序与高基数｜时序引擎内部解剖：Gorilla 双重增量与 XOR 压缩、倒排索引（Postings）、WAL 回放内存峰值与块合并

> 🎯 **这篇文档解决什么问题**：同样承载 `10,000,000` 条活跃时间线、每 `15 s` 写入一轮（每日 `576 亿` 样本），为什么标准拉取日增仅 `78.70 GB`（`1.366 B/sample`），而客户端加了毫秒抖动与高熵浮点比值后，落盘体积放大 `6.68` 倍至 `525.60 GB/day`（`9.125 B/sample`）？为什么一条 `{pod=~".*abc.*"}` 会触发 `> 35,000` 次 `mmap` 缺页中断、单查耗时 `14.2 s`？为什么稳态 `64 GiB` 的 Prometheus 重启要回放 WAL `12 min`、内存冲至 `118 GiB`（稳态 `1.84x`）并陷入 `CrashLoopBackOff`？本文拆开时序引擎的比特流编码、内存块、倒排索引与恢复链路，给出容量与稳定性的工程边界。
>
> 使用方式：核算单点压缩比与浮点反模式读第 1 章；理解 `2h` Head、`chunks_head` 映射与 `2h → 6h → 18h` 归并读第 2 章；排查正则慢查与 `index` 缺页风暴读第 3 章；治理 WAL 回放 OOM、停机快照与 `30m` 乱序窗口读第 4 章；巡检止血对照第 5 章 12 条量化 Runbook。

## 导读 · 先给结论

本篇开启全书第三维度高基数与存储引擎。前五篇解决了统计保真（`OBS-01`）、埋点传播（`OBS-02`）、网关背压（`OBS-03`）、内核探针（`OBS-04`）与元监控隔离（`OBS-05`）；全集群指标汇入存储底座后，核心矛盾转为内存驻留单价、磁盘 IOPS 放大与重启恢复时间（MTTR）。现代时序引擎（Prometheus TSDB v3、Mimir、Thanos）均构建于 Facebook Gorilla 块编码 [[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf) 与 LSM-Tree 不可变块归并之上 [[2]](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/) [[21]](https://doi.org/10.1007/s002360050048)：

1. **Gorilla 靠周期采样的时间规律性与相邻浮点局部性压掉九成体积**：原始元组 `(int64 ts, float64 val)` 占 `16 B`（`128 bit`）。固定 `15 s` 拉取下，`96%` 样本二阶时间差 $`D = 0`$（写 `1 bit`），论文统计约 `51%` 的值与前值相同（写 `1 bit`）[[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)；本书按 `59%` 同值、变化值均摊 `22 bit` 拟合出均摊 `10.93 bit`（`1.366 B/sample`，压缩比 `11.71x`），对上论文 `1.37 B/点`、约 `12x` 的总体结果；混入毫秒抖动与高熵尾数后膨胀至 `9.125 B/sample`（放大 `6.68x`）。
2. **TSDB v3 用「单尾块驻堆 + 封口块 `mmap` + 指数级块归并」卸掉 Go GC 负担**：近 `2–3 h` 写入落入内存 Head，每条 `memSeries` 在堆内仅留当前未满 `120` 点的活跃 XOR 尾块 [[8]](https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/)（尾块本身只有一两百字节，单序列常驻堆连同标签与索引按估算约 `3,072 B` [[22]](https://www.robustperception.io/how-much-ram-does-prometheus-2-x-need-for-cardinality-and-ingestion/)）；满 `120` 点即刷入 `chunks_head/` 交内核页缓存托管 [[10]](https://ganeshvernekar.com/blog/prometheus-tsdb-mmapping-head-chunks-from-disk/)，满 `3 h` 切出 `2h` 块并按 `2h → 6h → 18h → 54h` 流式归并 [[13]](https://ganeshvernekar.com/blog/prometheus-tsdb-compaction-and-retention/)。
3. **Postings 倒排索引令精确标签求交达微秒级，未锚定正则则退化为全字典扫描**：磁盘 `index` 为每个 `(name, value)` 维护升序 `32-bit SeriesRef` 定长数组 [[5]](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/index.md)。`{app="api", status=~"500|502|504"}` 仅查 `4` 个键归并求交，耗时 `0.8 ms`；而 `{pod=~".*abc.*"}` 全扫 `2,400,000` 个符号，触发 `> 35,000` 次缺页，单查达 `14.2 s`（3.2 节示意算例，机制见 [[12]](https://ganeshvernekar.com/blog/prometheus-tsdb-queries/) [[17]](https://docs.kernel.org/admin-guide/mm/concepts.html)）。
4. **崩溃重启全量回放 WAL 潜伏 `1.84x` 内存尖峰陷阱**：无快照时，稳态 `64 GiB` 实例重放 `2h` WAL 耗时 `12 min`，短命切片与 GC 滞后将 RSS 推至 `118 GiB`（`1.84x`）[[9]](https://ganeshvernekar.com/blog/prometheus-tsdb-wal-and-checkpoint/) [[18]](https://tip.golang.org/doc/gc-guide)；开启 `memory-snapshot-on-shutdown` 后，优雅停机再启动可缩至 `1.8 min`、峰值 `66 GiB`（4.1 节示意算例）；快照只在优雅停机时生成，进程被 OOM Killer 杀掉后的重启仍要回放上次快照之后的全部 WAL [[14]](https://prometheus.io/docs/prometheus/latest/feature_flags/)。
5. **乱序样本（OOO）靠独立 WBL 与 `OOOChunk` 物理隔离**：开启 `out_of_order_time_window: 30m` 后，迟到点写独立 `wbl/` 并缓存在内存切片（满 `32` 点转 XOR 块），不污染顺序热路径 [[15]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/#tsdb)。

---

## 第 1 章 · Gorilla 内存块解剖：二阶时间差（Delta-of-Delta）与浮点 XOR 位打包

通用行存或键值引擎存储监控样本时，连同主键前缀与行头往往占 `30–60 B/sample`（本书估算）。即便只排布裸元组 `(int64, float64)`，每点仍需 `16.000 B`（`128 bit`：`64 bit` 时间戳 + `64 bit` 数值）。按 `10,000,000` 条活跃时间线、`15 s` 采集周期核算，每日总样本数为：

$$
N_{\text{day}} = 10{,}000{,}000 \times \frac{86{,}400\text{ s}}{15\text{ s}} = 57{,}600{,}000{,}000\text{ samples/day}\quad(\text{576 亿样本/天})
$$

按裸元组 `16.000 B/sample` 计，日增高达 `921.60 GB/day`（`1.00x`）。Pelkonen 等人在 VLDB 2015 发表的 Facebook Gorilla 论文 [[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf) 抓住了监控序列的两条物理不变量：固定抓取间隔恒定，且相邻时刻指标值大概率不变或仅在低位尾数微调。Prometheus 在 `tsdb/chunkenc/xor.go` 中沿用了这套流式位编码器，只是时间戳位宽按毫秒放大 [[4]](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/chunks.md)。

![双重增量与 XOR 位打包把 16 B 样本压至 1.366 B](assets/06-tsdb-gorilla-internals/fig-01.svg)

### 1.1 时间戳二阶差分（Delta-of-Delta）：为什么固定 `15 s` 抓取只需 `1 bit`

设单块内样本按时间递增记作 $`(t_0, v_0), (t_1, v_1), \dots, (t_n, v_n)`$。一阶差分 $`\Delta_n = t_n - t_{n-1}`$ 在 `15 s`（`15,000 ms`）周期下仍需 `2 B` Varint；Gorilla 进一步求二阶时间差分（Delta-of-Delta，DoD）[[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)：

$$
D_n = \Delta_n - \Delta_{n-1} = (t_n - t_{n-1}) - (t_{n-1} - t_{n-2}) = t_n - 2t_{n-1} + t_{n-2}
$$

以秒级序列 `t_0=1000, t_1=1015, t_2=1030, t_3=1046, t_4=1060` 为例：块头写完整基准 `t_0` 与首个一阶差 $`\Delta_1 = 15`$ [[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf) [[4]](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/chunks.md)；到 `t_2=1030` 时 $`D_2 = 15 - 15 = 0`$，直接写单比特 `'0'`（`1 bit`）；`t_3=1046` 偶发抖动 `1 s` 得 $`D_3 = +1`$，`t_4=1060` 准点恢复得 $`D_4 = -2`$，下一轮 `t_6=1090` 起 $`D_6`$ 重新归零。Gorilla 用变长前缀码对 $`D_n`$ 分桶 [[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)：

1. $`D_n = 0`$：写 `'0'`，占 `1 bit`；
2. $`D_n \in [-63, 64]`$：写 `'10'` + `7 bit` 有符号值，占 `9 bit`；
3. $`D_n \in [-255, 256]`$：写 `'110'` + `9 bit`，占 `12 bit`；
4. $`D_n \in [-2047, 2048]`$：写 `'1110'` + `12 bit`，占 `16 bit`；
5. 更大跳变：写 `'1111'` + `32 bit`（Prometheus 毫秒级 `xor.go` 对应扩展为 `14/17/20/64 bit` 位宽，最坏 `68 bit`）[[4]](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/chunks.md)。

论文统计约 `96%` 的时间戳压到 $`D_n = 0`$ 的 `1 bit` [[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)；其余 `4%` 的分桶比例论文没有给出，下面按全部落入 `9 bit` 桶估算，单点时间戳期望开销 $`B_{\text{ts}}`$ 为：

$$
B_{\text{ts}} = 0.96 \times 1\text{ bit} + 0.04 \times 9\text{ bit} = 1.32\text{ bit/sample}
$$

`64 bit` 时间戳被压至 `1.32 bit`。这也是 Prometheus 默认用抓取时刻给样本打时间戳的好处：目标暴露的指标通常不带时间戳，抓取周期固定，二阶差大多为 `0`；若目标自带时间戳，`honor_timestamps` 默认为 `true`，Prometheus 会采信目标端的时间戳。

### 1.2 IEEE-754 浮点数 XOR 编码：前导零与尾随零窗口复用机制

IEEE-754 双精度浮点数 `v_n` 含 `1 bit` 符号、`11 bit` 阶码与 `52 bit` 尾数 [[7]](https://en.wikipedia.org/wiki/IEEE_754)。由于十进制小数（如 `0.1`）在二进制尾数中无限循环，算术相减无法消除低位非零比特；Gorilla 改对相邻 `64 bit` 浮点位串直接做按位异或（XOR）[[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)：

$$
X_n = \text{bits}(v_n) \oplus \text{bits}(v_{n-1})
$$

- **数值不变（论文统计约 `51%` 的值，`XOR = 0`；本书算例取 `59%`）**：如错误计数 `0` 或探针 `up = 1.0`，$`X_n = 0`$，仅写单比特 `'0'`（`1 bit`）[[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)。
- **同量级波动（`41%` 样本）**：如 `12.0`（`0x4028000000000000`）变为 `24.0`（`0x4038000000000000`），异或得 `0x0010000000000000`，含前导零 $`L_n = 11`$、尾随零 $`T_n = 52`$，中间有效位 $`W_n = 64 - L_n - T_n = 1\text{ bit}`$ [[7]](https://en.wikipedia.org/wiki/IEEE_754)。当 $`X_n \neq 0`$ 时分两档打包 [[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf) [[4]](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/chunks.md)：
  1. **分支 `'10'`（复用旧窗口）**：若 $`L_n \ge L_{n-1}`$ 且 $`T_n \ge T_{n-1}`$，写 `'10'`（`2 bit`）+ $`W_{n-1}`$ 个有效位，省去 `11 bit` 窗口头；
  2. **分支 `'11'`（重建窗口）**：否则写 `'11'`（`2 bit`）+ `5 bit` 前导零数 + `6 bit` 窗口长度 $`W_n`$ + $`W_n`$ 个有效位（共 $`13 + W_n\text{ bit}`$）。

论文 Figure 5 统计变化值中约 `30%` 走 `'10'`（平均 `26.6 bit`）、`19%` 走 `'11'`（平均 `36.9 bit`）[[1]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)；本书为对上论文 `1.37 B/点` 的总体结果，取 `41%` 变化样本均摊 `22 bit` 作为拟合参数（不是论文实测分布），浮点期望开销 $`B_{\text{val}} = 0.59 \times 1 + 0.41 \times 22 = 9.61\text{ bit}`$。合并时间戳后复现 `tools/arith.py gorilla` 基准值：

$$
B_{\text{sample}} = \frac{B_{\text{ts}} + B_{\text{val}}}{8} = \frac{1.32 + 9.61}{8} = \frac{10.93}{8} \approx 1.366\text{ B/sample}\quad(\text{压缩比 }11.71\text{x})
$$

```bash
$ python3 tools/arith.py gorilla 10000000 15 59 96 22
1.366 B/sample (11.71x vs 16B), daily 78.70 GB/day
```

`10,000,000` 条序列每日 `576 亿` 样本仅占 `78.70 GB/day`；单个 `120` 点 XOR 块（覆盖 `30 min`）连头仅约 `166 B`。

### 1.3 【示意】反模式定量复盘：什么样的时间戳与浮点数会让压缩率雪崩 `6.68` 倍

活跃序列数一条不涨，只要采集端破坏了二阶时间差或尾数零局部性，磁盘与内存照样翻倍爆仓。

![随机抖动时间戳与高熵浮点令单样本膨胀 6.68 倍](assets/06-tsdb-gorilla-internals/fig-02.svg)

对照图 2 的五档 `tools/arith.py gorilla` 复算结果（`10,000,000` 序列、`15 s` 间隔）：

1. **Gorilla 稳态抓取（`59%` 同值，`96%` `D=0`，`22 bit`）**：`1.366 B/sample`（`11.71x`），`78.70 GB/day`。
2. **高频递增 Counter（`15%` 同值，`22 bit`）**：高并发整数累加，单点 `2.521 B/sample`（`6.35x`），`145.22 GB/day`。
3. **未取整浮点比值（`5%` 同值，`54 bit` 尾数）**：进程内预除 `used / total` 填满 `52 bit` 无限二进制尾数，尾随零归零，单点跳至 `6.584 B/sample`（`2.43x`），`379.22 GB/day`——这是本书建议暴露原始累加量（如 `_sum`/`_count`）、在查询端再相除的存储原因；`_sum` 本身是浮点累加值（如秒），并非整数。
4. **客户端抖动时间戳 + 高熵随机浮点（`0%` 同值，`0%` `D=0`，`64 bit`）**：Push 端自带毫秒抖动时间戳并塞入微秒随机噪声或浮点哈希，按 `gorilla 10000000 15 0 0 64` 得 $`(9 + 64)/8 = 9.125\text{ B/sample}`$（`1.75x`），较 `1.366 B` 膨胀 `6.68x`，日增达 `525.60 GB/day`。同时 XOR 块有 `1024 B` 硬上限（`tsdb/chunkenc` 中 `MaxBytesPerXORChunk = 1024`，追加前超过 `1005 B` 即切新块），按 `9.125 B/点` 约 `110` 点就会提前切块，块数只比 `120` 点满块多约一成。

---

## 第 2 章 · Prometheus TSDB v3 存储架构：`2h` Head 内存块、`chunks_head` 映射与块合并

Prometheus 1.x 的存储（原文称 V2 存储）按序列单建文件，百万序列加 Pod 轮转（Series Churn）会耗尽随机 IOPS 与 inode [[2]](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/)。TSDB v3 改用类 LSM-Tree [[21]](https://doi.org/10.1007/s002360050048) 的时间分区不可变块架构 [[2]](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/) [[3]](https://prometheus.io/docs/prometheus/latest/storage/)：所有近期写入由单个内存 Head Block 吸收、磁盘仅顺序写 WAL，每 `2 h` 冻结为只读块并由后台流式归并。

![Head 仅留活跃尾块驻堆，满 120 点即转储 mmap](assets/06-tsdb-gorilla-internals/fig-03.svg)

### 2.1 内存 Head 块布局：分片哈希表、活跃尾块与 `chunks_head` 页缓存卸载

正在接收写入的 Head 块拆分为三层协同结构（图 3）[[8]](https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/) [[10]](https://ganeshvernekar.com/blog/prometheus-tsdb-mmapping-head-chunks-from-disk/)：

1. **`stripeSeries` 分片哈希表（`16,384` 个锁桶）**：将 `memSeries` 按 `SeriesRef` 与标签哈希打散到 $`2^{14}`$ 把锁，消除抓取锁竞争（`tsdb/head.go` 中 `DefaultStripeSize = 1 << 14`）。每个 `memSeries` 在 Go 堆内仅保留当前未封口的一个活跃 XOR 尾块（`≤ 120` 点）及内存倒排引用 `MemPostings`，单序列常驻堆按公开估算口径约 `3 KiB`（每序列约 `732 B`、每对标签再加 `32 B` 等，Go GC 再翻倍），本书取 `3,072 B` [[22]](https://www.robustperception.io/how-much-ram-does-prometheus-2-x-need-for-cardinality-and-ingestion/)。
2. **`chunks_head/` 内存映射卸载**：`15 s` 间隔下 `120` 点占 `30 min`，`2–3 h` Head 窗口内每序列有 `4–6` 个块。一旦尾块写满 `120` 点，立即顺序刷入 `data/chunks_head/`（每段上限 `128 MiB`）并在堆中释放切片，每块仅留 `24 B`（`8 B` 引用 + `8 B` minT + `8 B` maxT），交由 Linux Page Cache 托管换出 [[10]](https://ganeshvernekar.com/blog/prometheus-tsdb-mmapping-head-chunks-from-disk/) [[17]](https://docs.kernel.org/admin-guide/mm/concepts.html)。
3. **WAL 分段（`128 MiB` 段、`32 KiB` 页，记录级 Snappy 压缩）**：每次抓取提交先将新序列 `TypeSeries`（仅创建时写一次）和样本批 `TypeSamples` 追加刷入 `data/wal/` [[6]](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/wal.md) [[9]](https://ganeshvernekar.com/blog/prometheus-tsdb-wal-and-checkpoint/)。

注意 Series Churn 驻留放大：当前 `2h` 窗口切走前，已下线 Pod 的死序列仍滞留 Head 内 [[8]](https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/)。若瞬时活跃 `500,000` 条序列遭遇 `150%/h` 滚动轮转，按 `tools/arith.py churn` 复算：

```bash
$ python3 tools/arith.py churn 500000 1.5 2.0 3072
churn 4.00x, Head series 2,000,000, Head RAM 5.72 GiB
```

驻留序列放大 `4.00x` 至 `2,000,000` 条，常驻堆涨至 `5.72 GiB`（高基数限流详见 `OBS-07`）。

### 2.2 磁盘不可变块解剖与 `2h → 6h → 18h` 指数级合并（Compaction）

Head 遵循 `1.5 × chunkRange` 截断律 [[8]](https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/)：默认积满 `3 h`（`1.5 × 2 h`） 才将前 `0–2 h` 切出为只读 ULID 块目录，内存截断后维持在 `2–3 h` 锯齿区间。单块目录结构如下 [[3]](https://prometheus.io/docs/prometheus/latest/storage/) [[11]](https://ganeshvernekar.com/blog/prometheus-tsdb-persistent-block-and-its-index/)：

```text
data/01J9Z8K4M2N6P8Q0R2S4T6V8W0/          # 不可变时间块目录 ([00:00, 02:00))
├── meta.json                              # minTime/maxTime、计数、compaction.level
├── chunks/000001                          # ≤ 512 MiB 分段的只读 Gorilla XOR 数据文件
├── index                                  # 自包含 Symbol 表、Series 段与 Postings 倒排索引
└── tombstones                             # 软删除区间位图（避免原地改写只读块）
```

![两小时窗口截断与三级指数块合并消除磁盘碎片](assets/06-tsdb-gorilla-internals/fig-04.svg)

若不归并，`15 d` 会堆出 `180` 个 `2h` 块拖垮大跨度查询。后台 `LeveledCompactor` 按三倍步长 `[2h, 6h, 18h, 54h]`（封顶保留期 `10%` 或 `31 d`）流式合并（图 4）[[3]](https://prometheus.io/docs/prometheus/latest/storage/) [[13]](https://ganeshvernekar.com/blog/prometheus-tsdb-compaction-and-retention/)：攒满 `3` 个 `2h` 块（`0–2`、`2–4`、`4–6 h`）归并为 `6h` 块（不重叠 XOR 块直接字节级零解压拼接），`3` 个 `6h` 块（`0–6`、`6–12`、`12–18 h`）归并为 `18h` 块；保留期足够长时再向上合成 `54h` 块（默认 `15 d` 保留期下块长上限为 `36 h`，止步于 `18h`）；当块内软删除墓碑占比 `>5%` 时同步物理重写释放空间。注意归并期间新旧块并存，官方文档建议把 `storage.tsdb.retention.size` 设为至多分配磁盘的 `80–85%`，留 `15–20%` 给进行中的归并 [[3]](https://prometheus.io/docs/prometheus/latest/storage/)；本书另建议空闲不低于最大块体积的 `2` 倍，磁盘写满（`ENOSPC`）时归并会失败。

## 第 3 章 · 倒排索引（Postings）解剖：微秒级有序整数求交 vs 未锚定正则缺页风暴

把单样本压缩到 `1.366 B` 解决了顺序追加与容量问题，但监控查询从来不按固定主键读取单条序列，而是按任意多维标签组合做切片聚合——例如在 `10,000,000` 条序列中瞬间捞出 `{app="api", cluster="us-east-1", status=~"5.."}` 命中的 `240` 条时间线。若像早期关系型表那样建联合二级索引 `(app, cluster, status)`，一旦查询漏掉最左前缀 `app`（例如查全集群所有 `{status="503"}`），联合索引立即失效并退化为千万行全表扫描；Prometheus 1.x 基于 LevelDB 的索引也缺少可扩展的多标签组合查询能力 [[2]](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/)。

Prometheus TSDB 借鉴全文检索的倒排索引思路（把序列当文档、标签对当词），在内存 Head 与每个持久化块的 `index` 文件中内置了一套面向定长整数 ID 的倒排索引（Inverted Index / Postings）[[2]](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/) [[5]](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/index.md)。

![磁盘块 index 四层结构把标签交集压进微秒级](assets/06-tsdb-gorilla-internals/fig-05.svg)

### 3.1 `index` 文件四层物理布局与 `32-bit SeriesRef` 双指针求交算法

拆开一个 `10,000,000` 条序列规模的持久化块 `index` 文件（体积约 `8.5 GiB`，启动时由 Prometheus 调用 `mmap(2)` 只读映射进虚拟地址空间，不占用 Go 堆内存 [[11]](https://ganeshvernekar.com/blog/prometheus-tsdb-persistent-block-and-its-index/) [[17]](https://docs.kernel.org/admin-guide/mm/concepts.html)），其内部从下至上由四层紧凑二进制段组成（图 5）[[5]](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/index.md)：

1. **全局符号字典池（Symbol Table）**：块内出现过的全部标签名（如 `__name__`、`app`、`pod`）与标签值（如 `api`、`500`、`api-gw-7d8f9c-xk2p`）统一去重、按 UTF-8 字典序升序排列并分配连续 `32-bit` 整数编号。在后续所有结构中，冗长的字符串一律降维成 `4 B` 符号整数 ID，彻底消除重复字符串拷贝。
2. **16 字节对齐序列元数据段（Series Section）**：每条时间线在块内的唯一身份证称为 `32-bit SeriesRef`，其数值并非自增流水号，而是该序列记录在 `index` 文件中的物理字节偏移除以 `16`（即每条记录强制按 `16 B` 边界填充对齐，`SeriesRef × 16 B` 直接算出文件精确字节偏移，`4 GiB` 无符号寻址上限因此放大 `16` 倍至 `64 GiB` 单块索引容量）[[5]](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/index.md) [[11]](https://ganeshvernekar.com/blog/prometheus-tsdb-persistent-block-and-its-index/)。每条 Series 记录内存放排序后的 `(name_sym_id, val_sym_id)` 标签对数组，以及指向 `chunks/0000xx` 数据段的一组 `(minT, maxT, chunk_ref)` 块指针。
3. **倒排链表段（Postings Section）**：对每一个实际存在的键值对 `(label_name, label_value)`，维护一条严格升序排列的 `32-bit SeriesRef` 大端定长（`4 B`）连续数组 [[5]](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/index.md)。例如：
   - `("app", "api")` → `[104, 209, 512, 1024, 2048, ...]`（共 `15,000` 个 `SeriesRef`，占 `60,000 B`，约 `58.6 KiB`）
   - `("status", "500")` → `[88, 209, 900, 2048, 4096, ...]`（共 `3,200` 个 `SeriesRef`，占 `12,800 B`，即 `12.5 KiB`）
   - 全块所有序列的全集链表记为特殊键 `("", "")`（All Postings，供取反匹配器 `!=` 与 `!~` 做差集运算）。
4. **倒排偏移目录层（Postings Offset Table & Label Index）**：位于文件尾部，记录每个 `(name, value)` 对应的倒排链表在文件中的起始偏移。为省内存，Prometheus 启动加载磁盘块时只把偏移目录的稀疏采样键（每个标签名下每 `32` 个值抽一个锚点，并保留首末值）读进内存，单次精确查表先在内存锚点二分定位 `4 KiB` 页，再在 `mmap` 页内顺序扫几十字节即可拿到目标 `Postings` 切片 [[11]](https://ganeshvernekar.com/blog/prometheus-tsdb-persistent-block-and-its-index/)。

有了严格升序排列的 `32-bit SeriesRef` 定长数组，多标签组合查询在引擎内部（`tsdb/index/postings.go`）就化简成了教科书级的有序整数归并（Sorted Integer Set Operations）[[2]](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/) [[12]](https://ganeshvernekar.com/blog/prometheus-tsdb-queries/)：

- **交集（`Intersect`，对应多标签逗号与运算 `,`）**：维护多个游标，每次取当前最大值 `target`，其余游标用双指针步进（或二分跳跃 `Seek(target)`）追平。两条分别长 $`M_1 = 15{,}000`$ 与 $`M_2 = 3{,}200`$ 的 `4 B` 整数数组在 CPU L1/L2 Cache 中顺序扫描，零字符串解码、零内存分配，时间复杂度 $`O(M_1 + M_2)`$（当长度悬殊时靠 `Seek` 逼近 $`O(M_{\min}\log M_{\max})`$），耗时在数十微秒量级（本书估算，约 `20–80 μs`）。
- **并集（`Merge`，对应有限枚举正则 `status=~"500|502|504"`）**：最小堆多路归并去重。Prometheus 的 `FastRegexMatcher` 优化器（`model/labels/regexp.go`，基于 Go `regexp/syntax` 解析树做静态分析）在解析 `status=~"500|502|504"` 这类字面量枚举（至多 `256` 个）时，会自动将其改写为多条精确查表再做 `Merge` 并集，然后再与 `app="api"` 求 `Intersect` 交集。
- **差集（`Without`，对应不等匹配 `env!="dev"`）**：从左边正向条件产出的小集合里剔除 `("env", "dev")` 中出现的 `SeriesRef`。注意 PromQL 解析器本就拒绝只含能匹配空串的选择器（单独的 `{status!="200"}` 会报 `vector selector must contain at least one non-empty matcher`）；`{app!=""}` 不匹配空串，会按正向条件取 `app` 的全部取值求并集，不走全集链表。只有正向条件全部缺席（例如绕过 PromQL 直接调用 TSDB 接口）时，引擎才会搬出包含 `10,000,000` 个元素的全集链表 `("", "")` 做底集，瞬间扫穿约 `40 MB`（`38.1 MiB`）倒排链与数百万条 Series 元数据 [[12]](https://ganeshvernekar.com/blog/prometheus-tsdb-queries/)。

### 3.2 【示意】为什么 `{pod=~".*abc.*"}` 会触发 `mmap` Major Page Fault 缺页风暴

在线上监控过载故障中，杀伤力排名第一的慢查询往往长这样：某研发在 Grafana 变量框或排障面板里随手敲入一条只带指标名甚至不带高选择性过滤标签的未锚定通配正则查询，例如 `rate(container_cpu_usage_seconds_total{pod=~".*abc.*"}[5m])` 或直查 `{pod=~".*abc.*"}`。

![精确与前缀走倒排交集，未锚定正则引爆缺页风暴](assets/06-tsdb-gorilla-internals/fig-06.svg)

把 `10,000,000` 条序列、`8.5 GiB` 磁盘 `index` 文件（其中 `pod` 标签因历史滚动发布累计沉淀了 `2,400,000` 个去重符号值）下的三类匹配器放进源码 `PostingsForMatchers` 逐行比对执行计划（图 6）[[12]](https://ganeshvernekar.com/blog/prometheus-tsdb-queries/) [[16]](https://swtch.com/~rsc/regexp/regexp1.html)：

1. **路径 ① 精确与有限枚举匹配 `{app="api", status=~"500|502|504"}`**：
   - `FastRegexMatcher` 直接把 `500|502|504` 拆成 `3` 个精确字符串键，连同 `app="api"` 合计只在 `Postings Offset` 表中查 `4` 个精确键（`0` 次 Symbol 字典遍历）[[12]](https://ganeshvernekar.com/blog/prometheus-tsdb-queries/)；
   - 即使相关页面不在热缓存中，最多触发 `< 4` 次冷页读取，4 条有序整数数组在微秒内完成归并求交，端到端查询延迟仅 `0.8 ms`。
2. **路径 ② 锚定前缀正则匹配 `{app="api", pod=~"api-gw-.*"}`**：
   - 正则语法树提取出确定性字面量前缀 `"api-gw-"` [[16]](https://swtch.com/~rsc/regexp/regexp1.html)。由于 `Symbol` 字典池与 `Postings Offset` 表均严格按 UTF-8 字典序排列，引擎先通过二分查找直接跳到 `"api-gw-"` 起始位置，顺序读取直到遇到第一个不以 `"api-gw-"` 开头的符号（如 `"api-gz-"`）立即终止剪枝。
   - 若同时带有正向标签 `app="api"`（按 3.1 节同一块的算例命中 `15,000` 条序列），新版 Prometheus 还会启用逆向代价优化：先拉出 `app="api"` 的 `15,000` 个 `SeriesRef` 读其 `pod` 标签，或仅在字典中扫描 `约 200` 个同前缀值，触发 `12–20` 次顺序页预读，单查延迟稳定在 `6.5 ms`。
3. **路径 ③ 无高选过滤的未锚定通配正则 `{pod=~".*abc.*"}`**：
   - 开头带有 `.*` 通配符，字典序二分剪枝完全失效。引擎被迫把 `pod` 标签名下的全部 `2,400,000` 个值从磁盘 `mmap` 映射的 `Symbol` 字典池和 `Postings Offset` 表中逐一拉出来解码成 UTF-8 字符串，逐个交给 `FastRegexMatcher` 判断（`.*abc.*` 会被优化成子串查找，不跑完整正则引擎，代价主要在逐个读出全部取值）[[12]](https://ganeshvernekar.com/blog/prometheus-tsdb-queries/)；
   - 更棘手的是物理 I/O 层面的放大：`8.5 GiB` 乃至多块合计 `60 GiB` 的历史 `index` 文件平时只有高频热页驻留在 Linux Page Cache 中，`Symbol` 大字典绝大部分处于未驻留冷态。遍历 `2,400,000` 个符号会跨数万个 `4 KiB` 虚拟内存页触发 `> 35,000` 次硬缺页中断（Major Page Fault）[[17]](https://docs.kernel.org/admin-guide/mm/concepts.html)。每次缺页都会挂起当前 Go 系统线程（M），迫使 Go 运行时不断创建新系统线程并发占满底层云盘 IOPS，单次查询耗时升至 `14.2 s`；
   - 与此同时，涌入内核的数十 GiB 冷索引页会把原本驻留在 Page Cache 中的 `chunks_head` 热数据块全部挤出内存，连带把同一实例上正常的 `15 s` 告警规则评估和实时采集写入全部拖进磁盘等待队列。

在 Grafana 变量配置与 PromQL 评审中，治理准则十分明确：凡是正则匹配 `=~`，左侧应锚定业务前缀（如 `pod=~"payment-v2-.*"`），或在同一花括号内绑定高选择性精确过滤标签（如 `{namespace="prod-pay", app="payment", pod=~".*abc.*"}`），避免裸跑全集群未锚定子串搜索。

---

## 第 4 章 · 崩溃恢复 WAL 回放 OOM 陷阱、停机快照与乱序写入窗口

时序引擎在平稳运行期依靠 `chunks_head` 与不可变块把内存控得井井有条，但真正考验 SRE 心脏的时刻，往往发生在实例滚动升级、节点内核补丁重启或偶发 OOM 后的冷启动恢复窗口。

### 4.1 【示意】为什么稳态 `64 GiB` 的 Prometheus 重启要卡 `12 min` 并在 `118 GiB` 处二次 OOM

还原一个典型的线上故障场景（参数为示意）：某核心 Prometheus 分片日常稳态 RSS 为 `64 GiB`，容器内存限额设为 `112 GiB`。变更重启后实例迟迟未就绪，RSS 从启动初的 `4 GiB` 经 `1.8 min` 涨至 `45 GiB`、`4 min` 达 `86 GiB`，在第 `6 min` 冲破 `112 GiB` 限额（无上限压测峰值达 `118 GiB`，即稳态 `64 GiB` 的 `1.84x`，随后在 `8 min`、`10 min`、`12 min` 才回落至 `102 GiB`、`74 GiB`、`64 GiB`），当场触发 OOM Killer 并陷入 `CrashLoopBackOff` 死循环。

![裸回放 2h WAL 耗 12 分钟且内存冲至 1.84 倍](assets/06-tsdb-gorilla-internals/fig-07.svg)

顺着 `tsdb/head_wal.go` 拆解 `12 min` 耗时与 `118 GiB`（`1.84x`）峰值的三层成因（图 7）[[6]](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/wal.md) [[9]](https://ganeshvernekar.com/blog/prometheus-tsdb-wal-and-checkpoint/) [[18]](https://tip.golang.org/doc/gc-guide)：

1. **全量 `2h` WAL 串行解压**：进程退出后内存 `memSeries` 与尾块全部丢失，只能按序解压过去 `2–3 h` 积攒的数十个 `128 MiB` WAL 分段（`32 KiB` Snappy 页），磁盘读取与哈希重放耗时 `10–12 min` [[9]](https://ganeshvernekar.com/blog/prometheus-tsdb-wal-and-checkpoint/)。
2. **死序列过渡状态与并发缓冲堆积**：知晓最终截断水线前，回放器被迫先在堆上暂存已淘汰旧序列的映射与并发工作通道切片 [[9]](https://ganeshvernekar.com/blog/prometheus-tsdb-wal-and-checkpoint/)。
3. **Go GC 步调过冲（`GOGC=100`）**：并发解码协程每秒倾倒数百万个短命切片；当存活集涨至 `55–60 GiB` 时，默认 `GOGC=100` 允许总堆翻倍冲至 `110–118 GiB` 才完成清扫 [[18]](https://tip.golang.org/doc/gc-guide)，直接撞穿 `112 GiB` 限额。

三道工程防线可以缓解回放雪崩 [[9]](https://ganeshvernekar.com/blog/prometheus-tsdb-wal-and-checkpoint/) [[14]](https://prometheus.io/docs/prometheus/latest/feature_flags/) [[18]](https://tip.golang.org/doc/gc-guide)：
- **WAL Checkpoint 压缩**：每次 Head 截断自动浓缩旧三分之二 WAL 段（写入 `wal/checkpoint.000xxx/`），剔除死序列 `TypeSeries` 与过期样本 [[6]](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/wal.md)。
- **`GOMEMLIMIT` 软内存护栏**：Prometheus 3.x 默认开启 `--auto-gomemlimit`，按容器限额的 `0.9` 自动设置（`112 GiB` 约 `100.8 GiB`）；需要更早介入时调低 `--auto-gomemlimit.ratio` 或显式配置 `GOMEMLIMIT=92GiB`（容器 `112 GiB` 限额的约 `82%`）[[18]](https://tip.golang.org/doc/gc-guide)，逼近水位时强制 GC 高频介入回收短命切片。
- **停机内存快照（`--enable-feature=memory-snapshot-on-shutdown`）**：配合 `terminationGracePeriodSeconds: 300`，收到 `SIGTERM` 时将内存状态直接顺序刷盘；重启时 `mmap` 直载快照跳过 `2h` WAL 重放 [[14]](https://prometheus.io/docs/prometheus/latest/feature_flags/)——对照图 7 蓝线，`1.8 min` 即恢复就绪，内存峰值仅 `66 GiB`（`1.03x`）。快照只在优雅停机时写出；实例被 OOM Killer 杀掉不会留下新快照，重启时仍从上一份快照之后回放 WAL，所以它救不了已经陷入 OOM 循环的实例，要先靠内存护栏止住 OOM。

### 4.2 乱序样本写入窗口（Out-of-Order Ingestion）：WBL 与 `OOOChunk` 隔离机制

Gorilla 变长比特流禁止原地回退插入，故 Prometheus 默认乱序容忍度为 `0 s`（`out_of_order_time_window` 默认 `0s`，至今未变，迟到 `> 0 s` 即报 `out-of-order` 丢弃）[[15]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/#tsdb)。为承接跨区 OTel Collector 磁盘队列（`OBS-03`）断网恢复后的补推数据，Prometheus v2.39+ 引入了有界乱序窗口 [[15]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/#tsdb)：

```yaml
storage:
  tsdb:
    out_of_order_time_window: 30m
```

![乱序窗口用 WBL 隔离迟到点，异步归并入独立块](assets/06-tsdb-gorilla-internals/fig-08.svg)

`tsdb/ooo_head.go` 用双轨物理隔离保护顺序热路径（图 8）[[15]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/#tsdb)：设当前最新时刻 `t_max = 10:15`（`10:15:00`），`t = 10:15:15`（`Δt = +15 s`）直写主 `wal/` 与 XOR 尾块；`t = 09:30:00`（迟到 `45 min > 30m`）越界拒收并计入 `too_old`（窗口 `> 0` 时 out-of-order 与 out-of-bounds 合并为 too-old，计数器 `prometheus_tsdb_too_old_samples_total`）；而 `t = 10:02:00`（迟到 `13 min ≤ 30m`）先顺序写独立 `wbl/`（Write-Behind Log），再插入按需分配的内存 `OOOChunk` 排序切片（无乱序序列零开销），满 `32` 点立即编码为 XOR 块转储 `chunks_head/`，截断时生成独立乱序磁盘块交由 Compactor 与重叠块流式归并 [[13]](https://ganeshvernekar.com/blog/prometheus-tsdb-compaction-and-retention/) [[15]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/#tsdb)。窗口建议锁在 `10m`–`30m`，避免大跨度重叠引发顶层大块反复重写。

![五类 TSDB 存储故障的量化阈值与根治参数对照](assets/06-tsdb-gorilla-internals/fig-09.svg)

图 9 汇总了压缩率崩塌（`9.125 B/点`、`6.68x`）、Head 序列膨胀（`150%/h` 致 `4.00x`、`5.72 GiB`）、慢查缺页风暴（`{pod=~".*abc.*"}` 全扫 `240 万` 符号致 `> 35,000` 缺页、`14.2 s`）、重启回放 OOM（`12 min` 峰值 `118 GiB`、`1.84x`）与跨区补发丢点（默认 `> 0 s` 丢弃）五类故障的定界阈值与根治参数。

---

## 第 5 章 · Runbook：TSDB 压缩退化、索引缺页风暴与 WAL 恢复排障清单

排障前先用在线 TSDB 状态接口与 `promtool` 解剖基数分布和块健康度 [[19]](https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats) [[20]](https://prometheus.io/docs/prometheus/latest/command-line/promtool/#promtool-tsdb)：

```bash
# 1. 在线调取 Head 块 Top 高基数指标名与标签值计数
curl -s http://127.0.0.1:9090/api/v1/status/tsdb?limit=10 | jq '.data | {headStats, topMetrics: .seriesCountByMetricName[:5]}'

# 2. 对已落盘 ULID 块做离线索引与压缩统计分析
promtool tsdb analyze /prometheus/data 01J9Z8K4M2N6P8Q0R2S4T6V8W0 --limit=15
```

线上巡检与故障止血逐条核对以下 12 项量化门禁：

- [ ] **1. 核算实时单样本字节压缩比**：查 `rate(prometheus_tsdb_compaction_chunk_size_bytes_sum[1h]) / rate(prometheus_tsdb_compaction_chunk_samples_sum[1h])`。判据：健康区间 `1.2`–`2.2 B/sample`；若 `> 3.5 B/sample`（反例达 `9.125 B`），排查客户端抖动时间戳与预除浮点比率指标。
- [ ] **2. 监控单 XOR 块平均样本数**：查 `rate(prometheus_tsdb_compaction_chunk_samples_sum[1h]) / rate(prometheus_tsdb_compaction_chunk_samples_count[1h])`。判据：稳态 `80`–`115` 点/块（满块 `120`）；跌至 `< 40` 多半是短命序列或抓取间隔过长（`2h` 内样本不足）；`1024 B` 上限按最坏每点 `19 B` 也能装约 `52` 点，按 `9.125 B/点` 约 `110` 点，不会单独把块压到 `40` 点以下。
- [ ] **3. 检测 Head 序列轮转放大倍数**：对比 `/api/v1/status/tsdb` 的 `headStats.numSeries` [[19]](https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats) 与瞬时抓取序列总数。判据：比值 `< 1.5x`；若 `> 2.5x`（如 `4.00x`），跑 `promtool tsdb analyze` [[20]](https://prometheus.io/docs/prometheus/latest/command-line/promtool/#promtool-tsdb) 剥离短命 Pod UID 标签。
- [ ] **4. 巡检 `chunks_head` 块数与截断状态**：监控 `prometheus_tsdb_head_chunks / prometheus_tsdb_head_series`。判据：均摊 `≤ 6` 块/序列，且 `prometheus_tsdb_head_truncations_failed_total` 恒为 `0`。
- [ ] **5. 拦截无正向过滤的未锚定正则**：在配置文件 `global.query_log_file` 开启查询日志，扫描含 `=~"\.\*` 的慢查询。判据：耗时 `> 2.0 s` 的 `{pod=~".*abc.*"}` 类查询 `100%` 补齐精确服务标签或改锚定前缀 `pod=~"api-.*"`。
- [ ] **6. 监控 `mmap` 硬缺页中断速率**：采集容器 `memory.stat` 的 `pgmajfault` 速率。判据：稳态 `< 50 faults/s`；突发 `> 1,000 faults/s` 立即下调 `--query.max-concurrency` 止血。
- [ ] **7. 锁死单查询样本数与超时上限**：核查启动参数 `--query.max-samples` 与 `--query.timeout`。判据：单查上限 `≤ 50,000,000` 样本、超时 `30s`–`60s`，阻断 `{app!=""}` 全集差集拖垮整机。
- [ ] **8. 配置 `GOMEMLIMIT` 防回放期 OOM**：核查容器内存规格与环境变量。判据：稳态 RSS `≤ 55% × limits.memory`，且把 `GOMEMLIMIT` 压到 `0.80 × limits.memory`（如 `112 GiB` 配 `90GiB`–`92GiB`；Prometheus 3.x 默认已按 `0.9 ×` 自动设置，可用 `--auto-gomemlimit.ratio=0.8` 调整）。
- [ ] **9. 开启优雅停机内存快照**：检查大实例（Head 序列 `> 2,000,000`）启动参数。判据：开启 `--enable-feature=memory-snapshot-on-shutdown` 并设 `terminationGracePeriodSeconds ≥ 300`，滚动重启恢复 `< 3 min`。
- [ ] **10. 监控 WAL 损坏与 `fsync` 尾部延迟**：告警绑定 `prometheus_tsdb_wal_corruptions_total` 与 `wal_fsync_duration_seconds{quantile="0.99"}`。判据：损坏数恒为 `0`，`fsync` `P99` `< 20 ms`。
- [ ] **11. 预留 `20%` 归并磁盘水位与块数门禁**：核查磁盘空闲率与 `prometheus_tsdb_blocks_loaded`。判据：空闲空间 `≥ 20%` 且 `≥ 2 ×` 最大块体积；`15 d` 保留期下块长上限 `36 h`、以 `18h` 块为主，总块数约 `20`–`25` 个（`> 40` 告警）。
- [ ] **12. 收敛 `out_of_order_time_window` 窗口宽度**：监控 `out_of_order_samples_total` 与 `too_old_samples_total`。判据：仅在跨区队列补发场景启用，窗口严控在 `10m`–`30m`。

## 延伸阅读

- 📎 [OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](./01-telemetry-math-histograms.md)：客户端预除浮点均值会让 Gorilla 压缩恶化至 `6.584 B/sample`；回看 `OBS-01` 可印证单调整数 `_sum`/`_count` 与指数直方图在统计保真和底层 XOR 压缩上的双重收益。
- 📎 [OBS-03｜信号与采集｜采集网关流水线与背压控制：OTel Collector 批处理、memory_limiter 防 OOM、本地磁盘队列与一致性路由](./03-collector-pipeline-backpressure.md)：第 4.2 节的 `30m` 乱序窗口专门用于承接网关本地持久化队列断网重连后的补推流量，两篇参数必须联动对齐。
- 📎 [OBS-05｜信号与采集｜观测系统自身的独立故障域：Dead Man's Switch 心跳、带外控制面解耦、断网逃生通道与公开监控失明复盘](./05-meta-monitoring-plane.md)：当主 Prometheus 因 WAL 回放 OOM 陷入 `12 min` 失明窗口时，独立元监控与心跳死人开关怎样第一时间向值班员拉响警报。
- 📎 [OBS-07｜时序与高基数｜高基数内存爆炸与限流护栏：动态标签乘法放大、Series Churn 序列抖动、Relabel 拦截与多租户配额](./07-cardinality-explosion.md)：顺接本篇 `3,072 B/序列` 内存单价与 `2h` Churn 滞留机制，系统拆解动态标签笛卡尔积爆炸与三层限流配额护栏。
- 📎 [OBS-08｜时序与高基数｜分布式时序底座架构：Thanos/Mimir/VictoriaMetrics 读写分片、对象存储块去重、查询扇出保护与预聚合](./08-distributed-tsdb-ha.md)：单机 Head 触顶后，如何将自包含的 `2h` ULID 不可变块上传对象存储，并用哈希环横向扩展读写分片（后续 `OBS-09`、`OBS-11` 与 `OBS-22` 将进一步展开 PromQL 预聚合加速、列式日志稀疏索引对比及全书算术速查）。

## 参考文献

[1] Tuomas Pelkonen, Scott Franklin, Justin Teller, Paul Cavallaro, Qi Huang, Justin Meza & Kaushik Veeraraghavan. Gorilla: A Fast, Scalable, In-Memory Time Series Database. Proceedings of the VLDB Endowment, Vol. 8, No. 12, pp. 1816–1827 (2015) [https://www.vldb.org/pvldb/vol8/p1816-teller.pdf](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)

[2] Fabian Reinartz. Writing a Time Series Database from Scratch (2017) [https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/](https://web.archive.org/web/20220205173824/https://fabxc.org/tsdb/)

[3] Prometheus Authors. Prometheus Storage Documentation — Operational Aspects, On-Disk Layout & Right-Sizing (2024) [https://prometheus.io/docs/prometheus/latest/storage/](https://prometheus.io/docs/prometheus/latest/storage/)

[4] Prometheus Authors. TSDB format: Chunks (`tsdb/docs/format/chunks.md`) [https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/chunks.md](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/chunks.md)

[5] Prometheus Authors. Prometheus TSDB Index File Format Specification v2 (`tsdb/docs/format/index.md`) (2024) [https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/index.md](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/index.md)

[6] Prometheus Authors. Prometheus TSDB Write-Ahead Log (WAL) & Checkpoint Format Specification (`tsdb/docs/format/wal.md`) (2024) [https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/wal.md](https://github.com/prometheus/prometheus/blob/main/tsdb/docs/format/wal.md)

[7] Wikipedia Contributors. IEEE 754 — Standard for Floating-Point Arithmetic (Binary64 Sign, Exponent & Significand Layout) [https://en.wikipedia.org/wiki/IEEE_754](https://en.wikipedia.org/wiki/IEEE_754)

[8] Ganesh Vernekar. Prometheus TSDB (Part 1): The Head Block (2020) [https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/](https://ganeshvernekar.com/blog/prometheus-tsdb-the-head-block/)

[9] Ganesh Vernekar. Prometheus TSDB (Part 2): WAL and Checkpoint (2020) [https://ganeshvernekar.com/blog/prometheus-tsdb-wal-and-checkpoint/](https://ganeshvernekar.com/blog/prometheus-tsdb-wal-and-checkpoint/)

[10] Ganesh Vernekar. Prometheus TSDB (Part 3): Memory Mapping of Head Chunks from Disk (`chunks_head` Design) (2020) [https://ganeshvernekar.com/blog/prometheus-tsdb-mmapping-head-chunks-from-disk/](https://ganeshvernekar.com/blog/prometheus-tsdb-mmapping-head-chunks-from-disk/)

[11] Ganesh Vernekar. Prometheus TSDB (Part 4): Persistent Block and its Index (2020) [https://ganeshvernekar.com/blog/prometheus-tsdb-persistent-block-and-its-index/](https://ganeshvernekar.com/blog/prometheus-tsdb-persistent-block-and-its-index/)

[12] Ganesh Vernekar. Prometheus TSDB (Part 5): Queries (2021) [https://ganeshvernekar.com/blog/prometheus-tsdb-queries/](https://ganeshvernekar.com/blog/prometheus-tsdb-queries/)

[13] Ganesh Vernekar. Prometheus TSDB (Part 6): Compaction and Retention (2021) [https://ganeshvernekar.com/blog/prometheus-tsdb-compaction-and-retention/](https://ganeshvernekar.com/blog/prometheus-tsdb-compaction-and-retention/)

[14] Prometheus Authors. Prometheus Feature Flags — `memory-snapshot-on-shutdown` Specification (2024) [https://prometheus.io/docs/prometheus/latest/feature_flags/](https://prometheus.io/docs/prometheus/latest/feature_flags/)

[15] Prometheus Authors. Prometheus Configuration — `tsdb` (`out_of_order_time_window`) [https://prometheus.io/docs/prometheus/latest/configuration/configuration/#tsdb](https://prometheus.io/docs/prometheus/latest/configuration/configuration/#tsdb)

[16] Russ Cox. Regular Expression Matching Can Be Simple And Fast (but is slow in Java, Perl, PHP, Python, Ruby, ...) (2007) [https://swtch.com/~rsc/regexp/regexp1.html](https://swtch.com/~rsc/regexp/regexp1.html)

[17] Linux Kernel Documentation. Concepts overview (Memory Management) (2024) [https://docs.kernel.org/admin-guide/mm/concepts.html](https://docs.kernel.org/admin-guide/mm/concepts.html)

[18] Go Team. A Guide to the Go Garbage Collector — GOGC Pacer, `GOMEMLIMIT` & Heap Allocation Dynamics (2024) [https://tip.golang.org/doc/gc-guide](https://tip.golang.org/doc/gc-guide)

[19] Prometheus Authors. Prometheus HTTP API — TSDB Stats (`/api/v1/status/tsdb`) & Admin Endpoints (2024) [https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats](https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats)

[20] Prometheus Authors. `promtool tsdb` Command-Line Reference — `analyze`, `list` & `dump` (2024) [https://prometheus.io/docs/prometheus/latest/command-line/promtool/#promtool-tsdb](https://prometheus.io/docs/prometheus/latest/command-line/promtool/#promtool-tsdb)

[21] Patrick O'Neil, Edward Cheng, Dieter Gawlick & Elizabeth O'Neil. The Log-Structured Merge-Tree (LSM-Tree). Acta Informatica, Vol. 33, No. 4, pp. 351–385 (1996) [https://doi.org/10.1007/s002360050048](https://doi.org/10.1007/s002360050048)

[22] Brian Brazil. How much RAM does Prometheus 2.x need for cardinality and ingestion? Robust Perception (2019) [https://www.robustperception.io/how-much-ram-does-prometheus-2-x-need-for-cardinality-and-ingestion/](https://www.robustperception.io/how-much-ram-does-prometheus-2-x-need-for-cardinality-and-ingestion/)

---

上一篇：[OBS-05｜信号与采集｜观测系统自身的独立故障域：Dead Man's Switch 心跳、带外控制面解耦、断网逃生通道与公开监控失明复盘](./05-meta-monitoring-plane.md) · [目录](./README.md) · 下一篇：[OBS-07｜时序与高基数｜高基数内存爆炸与限流护栏：动态标签乘法放大、Series Churn 序列抖动、Relabel 拦截与多租户配额](./07-cardinality-explosion.md)


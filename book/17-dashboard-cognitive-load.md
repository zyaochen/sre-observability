# OBS-17｜持续剖析与关联｜战情看板设计与认知负荷控制：L0–L2 分层下钻、坐标轴失真与平滑假象、色盲安全编码与指挥视图

> **一句话**：凌晨 `3:00` 排障常见的减速带是塞满 `80` 张红绿折线图的「圣诞树大盘」超出值班员仅 `4±1` 个组块的工作记忆，或被宽窗口 `rate([1h])` 将 `5 min` 的 `100%` 全量断服抹平为 `8.3%` 的小鼓包；以 `L0 (≤6 张)` → `L1 (≤12 张)` → `L2 (≤18 张)` 三跳下钻约束认知负荷，配合零基线红线、色盲安全双通道编码与 `Grafonnet / Perses CUE` 代码化治理，才能把战情首跳定界控制在 `15 s` 以内。
>
> 🎯 **这篇文档解决什么问题**：打通 Exemplar、持续剖析与 `5 s` 变更定界（见 [OBS-14](./14-continuous-profiling-ebpf.md)、[OBS-15](./15-exemplars-signal-correlation.md)、[OBS-16](./16-change-aware-triage.md)）后，指挥界面仍常造成排障受阻：① 内核软中断、JVM GC 与支付下单成功率混排在单张 `80` 面板长卷上，按第 1 章示意模型算得首跳检索约 `200 s`，并在 `24 h` 窗口触发百亿样本扫描拖慢 TSDB；② 非零自动缩放 Y 轴把 `99.91%`～`99.92%` 的 `0.01%` 噪声放大成断崖，而 `rate([1h])` 与堆叠面积图又掩盖真实断服与单可用区跌落；③ 纯红绿状态墙导致约 `8%` 的男性红绿色觉异常工程师难以分辨异常格，手工改盘更堆积大量僵尸视图。本篇建立可静态校验的战情看板工程标准。
>
> 使用方式：第 1 章推导数据过载、Hick-Hyman 耗时与扇出算术；第 2 章落地 `L0–L2` 下钻契约、URL 变量透传与预聚合绑定；第 3 章拆解非零轴、窗口平滑、堆叠面积与双 Y 轴失真；第 4–5 章给出 Okabe-Ito 双通道编码、`Perses CUE / Grafonnet` 治理及公开事故复盘；第 6 章提供 12 条量化 Runbook。公开数据核对于 2026 年 12 月。

## 导读 · 先给结论

- **人的短时记忆容量约 `4` 个组块（Cowan 给出 `3～5`），本文据此建议 `L0` 指挥视图控制在 `≤ 6` 张面板并在 `15 s` 内回答「是否真故障、谁受损」** [[1]](https://doi.org/10.1201/9781420038194) [[4]](https://doi.org/10.1017/S0140525X01003922) [[7]](https://sre.google/workbook/alerting-on-slos/)。按第 1 章示意模型，单页平铺 `80` 张面板会把首跳定界拉长至约 `200 s`；收敛为 `L0 (≤ 6 张)` → `L1 (≤ 12 张)` → `L2 (≤ 18 张)` 并通过 URL 变量透传 `region`、`cell` 与时间窗 `[from, to]` 后，首跳压至 `11 s`，`3` 跳（`90 s` 内）直达阻塞源。
- **窗口平滑与坐标失真是隐蔽的「假绿灯 / 假红灯」制造机** [[13]](https://www.edwardtufte.com/book/the-visual-display-of-quantitative-information/) [[15]](https://grafana.com/docs/grafana/latest/datasources/prometheus/query-editor/) [[16]](https://prometheus.io/docs/prometheus/latest/querying/basics/)。持续 `5 min` 的 `100.0%` 全量报错在 `rate([1h])` 或低像素 `maxDataPoints` 下会被稀释为 `8.3%`（约 `8%`）并拖尾 `60 min`；非零自动缩放轴则将 `0.01%` 微噪撑满 `100%` 画布。吞吐与饱和度面板应锁定 `min = 0` 并常驻容量红线，禁用延迟堆叠图与双 Y 轴。
- **视觉编码须遵循色盲安全双通道冗余，生产看板全部纳入 `Dashboards-as-Code` 只读同步与 `90` 天僵尸清退** [[18]](https://jfly.uni-koeln.de/color/) [[20]](https://perses.dev/docs/perses/latest/dac/cue/) [[21]](https://grafana.github.io/grafonnet/index.html)。用 Okabe-Ito 蓝（`#0072B2`）橙（`#D55E00`）色板叠加阈值虚线与符号前缀，减少红绿色觉异常（白种人男性约 `8%`、亚裔男性约 `5%`）值班员的误读；每张图默认注入发布与开关竖线标注（见 [OBS-16](./16-change-aware-triage.md)）。

本文紧扣四个维度：信噪比与单位成本靠 `≤ 6` 张 `L0` 首屏、`3` 跳下钻与 `90` 天僵尸盘清退压缩排障与评估开销；信号保真与口径靠 `$__rate_interval`、零基线与分位数折线消除平滑与几何失真；高基数与存储引擎靠 `L0/L1` 绑定 `slo:*` / `job:red:*` 预聚合获得 `2,000.0x` 扫描加速；采集背压与隔离确保指挥视图带外可达且不拖垮告警评估池。

![L0–L2 三层下钻架构把战情首屏控制在 6 张图内，3 跳锁定饱和源](assets/17-dashboard-cognitive-load/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制与关键参数 | 首选核查手段 |
|---|---|---|---|
| 第 1 章 · 认知负荷与扇出灾难 | 为何 `80` 面板「全景大盘」让凌晨排障陷入瘫痪且查询卡死？ | 工作记忆 `4±1`、Hick-Hyman 定律、`2,000.0x` 预聚合加速 | 面板数与首屏耗时审计 |
| 第 2 章 · `L0–L2` 三层下钻架构 | 怎样在 `90 s` 内经 `3` 跳从全局烧钱告警直达单核阻塞源？ | `L0 (≤6)` / `L1 (≤12)` / `L2 (≤18)`、Data Links 上下文透传 | 下钻断链与步长巡检 |
| 第 3 章 · 坐标失真与平滑假象 | 为何 `5 min` 彻底断服在看板上只剩 `8.3%` 的温和波动？ | `min(1, Δt/W)` 稀释算式、`min=0` 护栏、禁堆叠与双 Y 轴 | CI PromQL 与 JSON 扫描 |
| 第 4 章 · 色盲安全双通道编码 | 怎样防止红绿状态墙误导 `8%` 色觉异常值班员与暗室投屏？ | Okabe-Ito 蓝橙色板、阈值虚线 + 符号前缀、小多图分面 | WCAG 对比度与色板门禁 |
| 第 5–6 章 · 代码化治理与 Runbook | 怎样根除手工改盘漂移、自动挂变更竖线并清退僵尸视图？ | `Perses CUE` / `Grafonnet`、Annotations API、12 项 Runbook | `percli lint` 与访问日志 |

---

## 第 1 章 · 为什么 `80` 面板「圣诞树大盘」会在凌晨 `3:00` 击穿排障心智

每一次故障复盘后若都把漏看的底层指标塞进主监控页，半年内页面就会膨胀成纵向五六屏、含 `80` 张折线图的巨型拼图。凌晨 `3:00` 被 Pager 唤醒时，满屏同时变红的毛刺反而让值班工程师陷入数分钟的「定界僵直」。

### 1.1 认知系统工程诊断：数据过载、工作记忆 `4±1` 与 Hick-Hyman 检索惩罚

认知系统工程（CSE）研究者 Woods、Patterson 与 Roth 比较过「数据过载」的三种刻画——屏幕杂乱（Clutter）、工作负载瓶颈与难以找出要紧数据，并指出它难解的根源是语境敏感：数据的意义取决于它与当下关注点和预期的关系 [[1]](https://doi.org/10.1201/9781420038194) [[2]](https://doi.org/10.1007/s101110200002)。当底层存储锁抖动时，未分层大盘上的网关 504、连接池排队、Goroutine 上升与软中断同时飘红，真根因与次生症状以同等视觉权重争夺注意力，形成「圣诞树效应」。

人类视觉工作记忆与反应时间受两道生理边界约束：

1. **工作记忆组块极限**：Miller（1956）提出短时记忆跨度约为 $`7 \pm 2`$ 项 [[5]](https://doi.org/10.1037/h0043158)，Cowan（2001）汇总多类实验后指出，在阻断复述与组块重编码的条件下，短时记忆容量约为 `3～5` 个组块、均值约 `4` [[4]](https://doi.org/10.1017/S0140525X01003922)，睡眠惯性（Sleep Inertia）更会进一步压缩该上限。要在脑中同步对齐流量、预算燃烧、可用区偏斜与近期变更，本文据此建议首屏不超过 `6` 张语义正交视图；摆出 `18`、`42` 乃至 `80` 张面板会导致跨屏滚动时前屏相位被不断擦除。
2. **Hick-Hyman 视觉检索与滚动重读惩罚**：按 Hick-Hyman 定律 [[3]](https://doi.org/10.1080/17470215208416600)，在 $`N`$ 个候选信号中识别刺激的基础反应时间随 $`\log_2(N + 1)`$ 增长，叠加逐框读轴项 $`N \cdot \tau_{\text{scan}}`$ 与跨屏往返重读损耗 $`\gamma_{\text{scroll}}`$：

$$T_{\text{triage}}(N) = T_0 + b \log_2(N + 1) + N \cdot \tau_{\text{scan}} \cdot (1 + \gamma_{\text{scroll}}(N))$$

取唤醒渲染开销 $`T_0 = 2.0\text{ s}`$、斜率 $`b = 1.2\text{ s/bit}`$：`6` 面板 `L0` 首屏（$`\gamma_{\text{scroll}} = 0`$，单图单阈值 $`\tau_{\text{scan}} \approx 0.9\text{ s}`$）完成「确认真故障 + 锁定受损区」仅需 `11 s`，守住 `≤ 15 s` 首跳目标；而 `18` 面板混合盘、`42` 面板平铺盘与 `80` 面板圣诞树大盘（$`\tau_{\text{scan}} \approx 1.8\text{ s}`$，$`\gamma_{\text{scroll}} \approx 0.32`$）的首跳耗时按上式依次约为 `50 s`、`108 s` 与 `200 s`——从 `6` 张膨胀至 `80` 张，首跳耗时恶化约 `18.5x`（超 `10` 倍）；以上参数均为示意取值，不是实测：

![面板数从 6 张膨胀到 80 张，告警首跳定位耗时恶化超 10 倍](assets/17-dashboard-cognitive-load/fig-02.svg)

### 1.2 浏览器并发排队与 TSDB 百亿样本扇出风暴

`80` 面板大盘还会在战情群十余人同时点开链接瞬间拖垮后端分布式 TSDB（见 [OBS-08](./08-distributed-tsdb-ha.md)）。每面板含 `2` 条查询时，单次打开即发射 `160` 个 Range Query，迅速打满浏览器并发槽与查询并发上限（Prometheus `--query.max-concurrency` 默认 `20`；Mimir 每个 querier 的 `-querier.max-concurrent` 当前默认 `8`）。考虑拥有 `200,000` 条活跃 `_bucket` 序列（采集间隔 `15 s`）的集群，切到 `24 h` 窗口对比预聚合序列（`400` 条 `slo:*` 序列，步长 `60 s`）[[12]](https://prometheus.io/docs/practices/rules/)：

```bash
$ python3 tools/arith.py recording_speedup 200000 400 24 15 60
raw 1,152,000,000 vs recorded 576,000 samples (2000.0x speedup)
```

单张直扫原始桶的 `24 h` 面板需遍历 `1,152,000,000`（`11.52` 亿）样本；`10` 人并发刷新含 `20` 张此类重图的 `80` 面板大盘将触发 $`2.304 \times 10^{11}`$ 样本扫描，直接引发 `504` 超时并连带阻塞告警规则评估（见 [OBS-09](./09-promql-recording-burnrate.md)）。改绑 `slo:*` 规则的 `6` 面板 `L0` 整页仅扫 `3,456,000` 样本，提速 `2,000.0x`，首屏渲染 `P99 < 300 ms`。

### 1.3 混淆「症状检测视图」与「根因诊断视图」

Google SRE 强调排障应先看症状（What's broken?）再查原因（Why?）[[6]](https://sre.google/sre-book/monitoring-distributed-systems/)。圣诞树大盘违背了两条隔离原则：① 跨层混排引发假阳性分心——单节点磁盘队列毛刺或冗余 Pod OOM 在具备自动熔断的集群中常不影响用户体验，摆上首屏只会把配置断流事故误引向单机内核排查；② 混用战情指挥态与探索分析态 [[10]](https://grafana.com/docs/grafana/latest/visualizations/dashboards/build-dashboards/best-practices/)——首屏服务于秒级切流与回滚决策，未知长尾切片应通过参数化链接跳入 `L2` 或 Explore 按需展开。

---

## 第 2 章 · `L0–L2` 分层下钻架构：从用户旅程烧钱率到内核饱和度的三跳收敛

治理圣诞树大盘的工程解法，是用匹配排障决策树的 `L0 → L1 → L2` 三层有向无环下钻拓扑替代平铺长卷 [[6]](https://sre.google/sre-book/monitoring-distributed-systems/) [[8]](https://www.brendangregg.com/usemethod.html) [[9]](https://grafana.com/blog/the-red-method-how-to-instrument-your-services/) [[10]](https://grafana.com/docs/grafana/latest/visualizations/dashboards/build-dashboards/best-practices/)。每一层只回答唯一层级的排障问题，执行面板数硬配额，并把下一层入口绑定在异常曲线的数据点链接（Data Links）上。

### 2.1 三层职责切分：`L0` 判爆炸半径、`L1` 判责任边界、`L2` 抓资源饱和

对照导读中的 `fig-01` 分层模型，三层视图各自绑定一套方法论底座：

1. **`L0` 全局战情指挥视图（硬上限 `≤ 6` 张面板）**：
   - **使命**：在 `15 s` 内向事故指挥官（IC）回答「是否发生伤及用户的真故障？」与「爆炸半径集中在哪个核心旅程、Region 或独立单元（Cell / AZ）？」
   - **标准 `6` 面板**：① 核心用户旅程（登录、搜索、支付下单）剩余预算与 `14.4x` / `6x` 双窗烧钱率状态卡 [[7]](https://sre.google/workbook/alerting-on-slos/)；② 全球黑盒拨测与 RUM 可用性折线，采用 `3/5` POP 多数派判据（见 [OBS-13](./13-synthetic-rum-blackbox.md)），规避「服务端网关绿灯但 CDN/DNS 劫持致用户白屏」；③ 按 `region / cell` 分面的有效业务吞吐同比基线，防流量跌零引发零分母假绿灯；④ 按 `cell` 分面的端到端 P99 时延与 SLO 红线；⑤ 全局 `[-30 min, +2 min]` 高危变更与拓扑根因表（首 `5 s` 呈现嫌疑发布与开关，见 [OBS-16](./16-change-aware-triage.md)）；⑥ 单元流量调度摘流状态。`L0` 不放置任何 Pod、CPU、GC 或锁指标。

2. **`L1` 服务 RED 与依赖边界视图（硬上限 `≤ 12` 张面板）**：
   - **使命**：从 `L0` 带上下文跳入后，在 `30 s` 内分清「退化源于本服务自身变更/计算，还是下游 RPC/缓存/存储依赖变慢？」
   - **方法论（Wilkie RED + 出站依赖对称拆分）** [[9]](https://grafana.com/blog/the-red-method-how-to-instrument-your-services/)：上半屏 `3` 张图展示入站 Rate（`QPS`）、Errors（`5xx%`）、Duration（P50 / P95 / P99，基于 Native Histogram 算术，见 [OBS-01](./01-telemetry-math-histograms.md)）；下半屏按 `peer.service` 拆分出站客户端速率、超时率与耗时占比，默认叠加 `5 s` 变更竖线标注。若入站 P99 升至 `820 ms` 而 `redis-cart` 出站独占 `790 ms`，即可在 `30 s` 内顺流跳向 `redis-cart`；若全部出站均 `< 15 ms`，则锁定本服务内部瓶颈下钻 `L2`。

3. **`L2` 实例与内核 USE 饱和度视图（硬上限 `≤ 18` 张面板）**：
   - **使命**：定位「具体哪个分片、网卡队列、互斥锁或函数耗尽了物理容量？」
   - **方法论（Gregg USE + Exemplar / eBPF 关联）** [[8]](https://www.brendangregg.com/usemethod.html)：按 CPU（CFS 限流）、内存（Reclaim / GC STW）、网络（RingBuffer 丢包 / 单核 `softirq`）、存储与连接池（`await` / 队列深度）逐项排列使用率 U、饱和度 S 与错误 E。峰值处开启 Exemplar 散点（见 [OBS-15](./15-exemplars-signal-correlation.md)），一跳进入慢 Trace 与 `99 Hz` eBPF 火焰图（见 [OBS-14](./14-continuous-profiling-ebpf.md)）。

### 2.2 【示意】`90 s` 三跳确定性下钻走查与 URL 上下文无损透传

手工新开标签页找下层面板往往导致时间窗重置为 `Last 1 hour`、`$region` 重置回默认区，白耗 `40`～`60 s` 且易选错机房。合格下钻需在每次点击时通过 URL 参数自动执行四元组无损透传：`var-region`、`var-cell`、`var-service` 与精确锁定窗 `${__url_time_range}` [[11]](https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/configure-data-links/)。下图 `fig-03` 展示了单次支付下单延迟告警在 `90 s`（`90 秒`）内经 `3` 跳收敛到阻塞锁的全链路（示意场景）：

![带上下文变量的三跳确定性下钻，90 秒内从烧钱告警收敛到阻塞锁](assets/17-dashboard-cognitive-load/fig-03.svg)

1. **`0 ~ 15 s`（`L0` 确认爆炸半径）**：点开 Pager 直达 `L0`，`checkout` `14.4x` 烧钱点亮，`3/5` POP 拨测同步跌落，区域分面图锁定仅 `cell=use1-az2` P99 越界，点击曲线触发第 1 跳。
2. **`15 ~ 45 s`（`L1` 划清依赖边界）**：URL 自动带入 `service=checkout-svc&cell=use1-az2` 与故障时间窗打开 `L1`。入站 P99 升至 `820 ms` 且本服务无近期变更，出站分解图显示 `redis-cart` 客户端耗时占 `790 ms`，点击慢依赖触发第 2 跳。
3. **`45 ~ 75 s`（`L2` 锁定单分片饱和）**：进入 `redis-cart` `L2` 盘，分片矩阵暴露 `16` 分片中唯独 `shard-03` 队列深度升至 `512`、绑定单核软中断与主线程达 `98%` 饱和，点击峰值 Exemplar 散点触发第 3 跳。
4. **`75 ~ 90 s`（Exemplar 火焰图止血）**：跳入慢请求 `Trace 4bf92f` 与同时间窗火焰图，确认百万字段大 Hash Key 同步过期阻塞主线程，第 `90 s` 切流并切换异步 `UNLINK` 恢复。

在 Grafana / Perses 面板 Schema 中，实现上述无损上下文跳转与 Exemplar 直连的标准化 `links` 配置如下 [[11]](https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/configure-data-links/)：

```json
{
  "fieldConfig": {
    "defaults": {
      "links": [
        {
          "title": "下钻 L1 服务与依赖边界 (${__data.fields.service} @ ${__data.fields.cell})",
          "url": "/d/obs-l1-service-red/l1-service-boundary?${__url_time_range}&var-region=${__data.fields.region:percentencode}&var-cell=${__data.fields.cell:percentencode}&var-service=${__data.fields.service:percentencode}",
          "targetBlank": false
        },
        {
          "title": "对照 [-30m, +2m] 变更事件明细",
          "url": "/d/obs-change-triage/change-events?from=${__from}-30m&to=${__to}+2m&var-service=${__data.fields.service:percentencode}&var-cell=${__data.fields.cell:percentencode}",
          "targetBlank": true
        }
      ]
    }
  }
}
```

### 2.3 三层看板的面板配额、预聚合绑定与首屏延迟硬契约

为防止 `L0` 和 `L1` 在查询执行期退化为高基数扫描器，必须建立「看板层级 ↔ Prometheus Recording Rule 聚合层级」的一一映射契约 [[12]](https://prometheus.io/docs/practices/rules/)。遵循 Prometheus 官方 `level:metric:operations` 命名规范（见 [OBS-09](./09-promql-recording-burnrate.md)），严禁上层看板越级查询下层原始指标，具体工程约束汇总如下表 `fig-04`：

![L0–L2 三层战情看板的受众、面板预算、查询口径与预聚合契约](assets/17-dashboard-cognitive-load/fig-04.svg)

对照上表四级契约，CI 门禁须卡死三条硬指标：

1. **面板配额与预聚合隔离**：`L0` 限 `≤ 6 张`面板，仅查 `slo:*` 预聚合序列（`step ≥ 60 s`），首屏 `P99 < 300 ms`；`L1` 限 `≤ 12 张`，绑定剥离了 `pod`/`instance` 标签的 `job:red:*` 序列与轻量变更流（`step ≥ 15 s`），首屏 `P99 < 500 ms`；`L2` 限 `≤ 18 张`，强制先选定 `service` 与 `cell` 再按 `step = 15 s` 拉取 `Pod/Node` 序列与 Exemplar，首屏 `P99 < 1500 ms`；临时根因验证归入不设固定盘的 Explore 视图（目标 `P99 < 3000 ms`）。
2. **保障分位数跨实例可加性**：禁止对客户端 Summary `quantile="0.99"` 求算术均值（见 [OBS-01](./01-telemetry-math-histograms.md)），`L1` Recording Rule 须先按 `(region, cell, service, peer_service)` 聚合直方图速率：

```yaml
groups:
  - name: obs17_dashboard_hierarchy_rules
    interval: 15s
    rules:
      # L1 入站与出站 Native Histogram 预聚合（剥离 pod/instance 维度，压缩 50x~500x 基数）
      - record: cell_service:http_server_duration_seconds:rate1m
        expr: sum by (region, cell, service) (rate(http_server_request_duration_seconds[1m]))
      - record: cell_service_peer:rpc_client_duration_seconds:rate1m
        expr: sum by (region, cell, service, peer_service) (rate(rpc_client_duration_seconds[1m]))
      - record: cell_service:http_server_errors:ratio_rate1m
        expr: |
          sum by (region, cell, service) (rate(http_server_requests_total{status_code=~"5.."}[1m]))
          /
          clamp_min(sum by (region, cell, service) (rate(http_server_requests_total[1m])), 1e-9)
```

3. **折叠行（Collapsed Rows）不等于真正的认知减负，但可作 `L2` 懒加载护栏**：在 Grafana 中被折叠的 Row 在未展开前不会发起后端查询，适合在 `L2` 内部将「网络协议栈细项」或「存储引擎内部锁」默认收起以保护 `P99 < 1500 ms` 预算；但切忌以「默认折叠了 `10` 行」为借口把 `80` 张面板塞回 `L0`，因为战情高压下一旦展开，工程师依然会掉回无序长卷陷阱。

## 第 3 章 · 坐标轴失真与平滑假象：从 `8.3%` 断服稀释到伪相关视错觉

即便把面板数量收敛到 `6` 张以内，错误的坐标轴边界、查询窗口平滑与图形几何编码仍会在屏幕上凭空制造「假红灯」或「假绿灯」。统计图形学先驱 Edward Tufte 曾用失真因子（Lie Factor）度量视觉图形幅度与真实数据变化幅度之比 [[13]](https://www.edwardtufte.com/book/the-visual-display-of-quantitative-information/)——在默认参数未加约束的时序面板上，这一失真倍数经常突破 `10x` 乃至 `100x`。

### 3.1 非零自动缩放 Y 轴：放大 `0.01%` 微噪与掩盖 `85%` 饱和

时序面板默认将 Y 轴设为 `min: auto`（紧贴窗口极值 $`[y_{\min}, y_{\max}]`$），在平稳期与高负载期诱发两类逆向失真：

1. **悬崖放大假象（假红灯）**：网关闲时成功率在 `99.91%`～`99.92%` 正常随机波动（幅度仅 `0.01%`）时，`min: auto` 将 Y 轴裁切至 `[99.91%, 99.92%]`，令 `0.01%` 微扰垂直砸穿 `100%` 画布高度，Tufte 视觉夸张倍率达 $`10,000\text{x}`$，极易诱导凌晨误回滚。
2. **高位恒定麻痹（假绿灯）**：连接池或磁盘长期卡在 `85%`～`86%` 时，`min: auto` 裁掉零点与 `100%` 天花板，曲线看似安全水平直线，掩盖仅剩 `15%` 余量的溢出风险。

护栏：凡度量吞吐量、错误率与资源利用率的面板必须显式锁死 `min = 0`，并常驻 `80%` 预警线与 `95%` 容量红线（或 SLO 目标线）。

### 3.2 【示意】窗口平滑与 `maxDataPoints` 降采样陷阱：`5 min` `100%` 断服缩水成 `8.3%`

客服在 `14:00`～`14:05` 收到海量无法下单投诉，事后拉大盘回看 `24 h` 趋势，错误率却只有峰值 `8.3%`（约 `8%`）的小鼓包，连 `20%`（`20.0%`）视觉警戒线都未触及。根源在于 PromQL 宽窗口 `rate([W])` 与 `maxDataPoints` 像素降采样的均值稀释 [[15]](https://grafana.com/docs/grafana/latest/datasources/prometheus/query-editor/) [[16]](https://prometheus.io/docs/prometheus/latest/querying/basics/)。恒定吞吐下，时长 $`\Delta t`$、真实错误率 $`E_{\text{true}}`$ 的矩形断服脉冲经宽度 $`W`$ 窗口平滑后，显示峰值服从：

$$\hat{E}_{\text{peak}}(W) = E_{\text{true}} \cdot \min\!\left(1,\; \frac{\Delta t}{W}\right)$$

且脉冲恢复后仍会在盘面拖尾整整 $`W`$ 时长。代入 $`\Delta t = 5\text{ min}`$、$`E_{\text{true}} = 100.0\%`$（`100%` 全量断服），窗口 $`W`$ 从 `1m` 扩至 `2h`（Y 轴 `0`～`105`）时：$`W = \text{1m}`$ 或 `5m` 完整保留 `100.0%` 尖峰；$`W = \text{15m}`$ 跌至 `33.3%`；$`W = \text{30m}`$ 跌至 `16.7%`（低于 `20%` 警戒线）；手写 `rate(errors[1h])`（$`W = \text{1h}`$）时峰值被抹平至 `8.3%` 并拖尾 `60 min`；$`W = \text{2h}`$ 时更只剩 `4.2%`。

![宽窗口 1h 速率平滑把 5 分钟 100% 彻底断服抹平为 8.3% 小鼓包](assets/17-dashboard-cognitive-load/fig-05.svg)

此外，宽度 `900 px` 的面板默认 `maxDataPoints ≈ 900`，切到 `30 d` 时自动步长膨胀至 $`2,592,000 / 900 = 2,880\text{ s} = 48\text{ min}`$，同样造成近十倍稀释。三条保真准则：① `1 h`～`6 h` 战情盘禁用手写宽窗，统一用 `$__rate_interval`（求值为 `max($__interval + scrape_interval, 4 × scrape_interval)`，保底 `4` 个抓取周期，抓取周期为 `15 s` 时即 `1m`）[[15]](https://grafana.com/docs/grafana/latest/datasources/prometheus/query-editor/) [[25]](https://grafana.com/docs/grafana/latest/datasources/prometheus/template-variables/)；② `7 d`～`30 d` 复盘盘用 `max_over_time(cell_service:http_server_errors:ratio_rate1m[$__interval])` 包裹 `1m` 预聚合序列，无论缩放到 `30 d` 还是 `90 d` 均原样保留 `100.0%` 峰值；③ 禁止对 P99 分位数套 `avg_over_time`。

### 3.3 堆叠面积图错觉与双 Y 轴伪相关

对照下图 `fig-06` 三卡评估，还须封堵两类几何失真：

![零基线叠加容量红线与独立折线，根除自动缩放与堆叠面积视错觉](assets/17-dashboard-cognitive-load/fig-06.svg)

1. **堆叠面积图掩盖单区跌落**：Cleveland 与 McGill 证实人眼对弯曲斜坡上垂直厚度的判读误差远大于共基线位置 [[14]](https://doi.org/10.1080/01621459.1984.10478080)。将 `3` 个可用区流量堆叠时，若底层 `az1` 涨 `+40%` 而中间层 `az2` 死锁跌 `40%`，顶层总高度看似平稳，且底层毛刺会把上层健康曲线顶成锯齿；把并行服务 P99 延迟堆叠更是量纲错误。多区对比一律改用非堆叠折线或共享统一轴的分面小多图（Small Multiples） [[13]](https://www.edwardtufte.com/book/the-visual-display-of-quantitative-information/)。
2. **双 Y 轴伪造斜率相关**：Stephen Few 指出，双刻度轴图里两条线是否相交、在哪里相交完全取决于两侧刻度怎么取，交点本身没有意义 [[17]](https://www.perceptualedge.com/articles/visual_business_intelligence/dual-scaled_axes.pdf)——左右独立 `auto` 轴会把任意两条无关爬升曲线拉伸成斜率重合、交叉吻合的伪相关假象。战情盘全面禁用双 Y 轴，改为上下紧邻、共享十字准星的独立单轴面板。

---

## 第 4 章 · 色盲安全双通道编码与战情指挥视图设计

在凌晨暗室或强反光会议室投屏下，颜色是吸引前注意加工（Pre-attentive Processing）最快的视觉通道，但也是最容易被滥用的通道。

### 4.1 为什么纯红绿状态墙会让 `8%` 的男性工程师失去定位锚点

传统监控大盘常把 `60` 个微服务或单元画成纯绿（`#00FF00`）配纯红（`#FF0000`）的色块墙，却忽视了人类生理统计：白种人男性约 `8%`（亚裔男性约 `5%`、非洲裔约 `4%`）是所谓「红绿」色觉异常（Protanope / Deuteranope） [[18]](https://jfly.uni-koeln.de/color/)。在缺少中长波视锥细胞的视觉空间中，`#FF0000` 与 `#00FF00` 色相坍缩为同一种暗黄褐，且两者按 WCAG 公式算的相对亮度对比度只有约 `2.9:1`，低于 W3C WCAG 2.1 第 `1.4.11` 条非文本图形至少 `3:1` 的底线 [[19]](https://www.w3.org/TR/WCAG21/)。一旦 `60` 格纯红绿墙中有 `2` 格变红且无符号辅助，色觉异常值班员将难以辨识定位锚点。

### 4.2 Okabe-Ito 蓝橙色板与「色彩 + 几何/符号」双通道冗余编码

战情看板应执行 Okabe 与 Ito 提出的 Color Universal Design（CUD）色板 [[18]](https://jfly.uni-koeln.de/color/)，并叠加 WCAG `1.4.1` 非颜色第二通道 [[19]](https://www.w3.org/TR/WCAG21/)，四象限对比如下 `fig-07`：

![Okabe-Ito 蓝橙色板配合形状线型双编码，消除 8% 男性红绿色盲误读](assets/17-dashboard-cognitive-load/fig-07.svg)

四条落地规范：① 锁定「蓝-琥珀-朱橙」语义色板——健康态用 Okabe-Ito 蓝（`#0072B2`）或低饱和灰，预警用琥珀（`#E69F00`），故障用高饱和朱橙（`#D55E00`），同比基线用蓝绿（`#009E73`），在常见色觉异常下仍能区分色相（但蓝 `#0072B2` 与朱橙 `#D55E00` 按 WCAG 公式算的亮度对比度只有约 `1.3:1`，明度差要靠第 ②③ 条的线型与符号补上）；② 折线叠加线型与阈值虚线——单图限 `4`～`5` 条聚合线，实时值用实线、同比用点划线、SLO 与 `80%` / `95%` 容量上限用带浅色填充的水平虚线，黑白打印仍可一眼辨识；③ 状态卡拼入符号前缀并按严重度置顶——Value Mapping 注入 `OK`、`▲`（`▲ WARN`）、`[!]` / `✕`（`[!] CRIT`）前缀并按烧钱率降序置顶，终结 `60` 格无序色块扫视；④ 统一时区与量纲——全站固化 `UTC`（或双时区横幅），严格区分二进制内存 `MiB / GiB` 与十进制网络 `MB/s / Gbps`。

### 4.3 公开事故复盘：状态页依赖故障域与主从误操作

1. **【公开事故】AWS S3 `us-east-1` 2017-02-28 中断与状态页无法更新（历时 `4 h 17 min`）** [[23]](https://aws.amazon.com/message/41926/)：一条运维命令的参数输错、摘掉了比预期更多的服务器（含索引与 placement 子系统），致 S3 中断；从事件开始到 11:37 AM PST，AWS 无法在 Service Health Dashboard（SHD）上更新各服务状态，因为 SHD 的管理控制台依赖 S3，期间只能改用 @AWSCloud Twitter 与 SHD 横幅文字通报，事后把管理控制台改为跨多个区域运行。这警示 `L0` 视图既要解耦同域存储依赖（见 [OBS-05](./05-meta-monitoring-plane.md)），又应置顶外部独立 `3/5` POP 拨测与纯文本符号状态。
2. **【公开事故】GitLab.com 2017-01-31 数据库误删事故（丢数约 `6 h`，停机约 `18 h`）** [[24]](https://about.gitlab.com/blog/postmortem-of-database-outage-of-january-31/)：当晚数据库负载突增导致从库复制中断，只能手工清空从库数据目录后重建；排障中工程师以为自己在从库 `db2.cluster` 上清空数据目录，实际却在主库 `db1.cluster` 上执行，一两秒后终止时已删掉约 `300 GB` 数据（当晚公开的现场记录写约 `300 GB` 仅剩约 `4.5 GB`）。复盘整改项包括更新所有主机的 PS1 提示符、更清楚地区分主机与环境——印证了终端与面板置顶固化环境及 `PRIMARY / REPLICA` 角色标识的必要性。

---

## 第 5 章 · Dashboards-as-Code：`Grafonnet / Perses CUE` 代码化、变更竖线自动注入与僵尸清退

只要允许研发在浏览器 UI 里随意拖拽面板点 `Save`，用不了三个月，再精美的 `L0–L2` 规范也会腐化回满是手写 `rate([1h])`、非零 Y 轴与失效指标的泥潭。将看板纳入与业务代码同等级别的 Dashboards-as-Code（DaC） GitOps 流水线，是约束认知负荷与查询保真度的长效机制 [[20]](https://perses.dev/docs/perses/latest/dac/cue/) [[21]](https://grafana.github.io/grafonnet/index.html)。

### 5.1 用 `Perses CUE` 与 `Grafonnet` 编译强约束看板并锁死只读 UI

处于 CNCF 沙箱（Sandbox）阶段的云原生可观测看板项目 Perses 原生采用强类型配置语言 CUE 定义数据模型与校验契约 [[20]](https://perses.dev/docs/perses/latest/dac/cue/)，而 Grafana 生态则提供 Grafonnet（`grafonnet-lib` 的后继，由 Grafana Foundation SDK 的 schema 生成，提供 `grafonnet-v11.x` 等按 Grafana 版本划分的生成包） 与 Grafana Foundation SDK [[21]](https://grafana.github.io/grafonnet/index.html)。两者的核心工程思想完全一致：收缴单兵手搓面板 JSON 的自由度，由 SRE 平台组封装符合 `L0–L2` 规范的高阶组件函数。下图 `fig-08` 展示了从代码定义、静态门禁、只读同步、变更标注挂载到 `90` 天僵尸清退的五步治理闭环：

![Dashboards-as-Code 闭环消除手工改盘漂移，清退零查询僵尸面板](assets/17-dashboard-cognitive-load/fig-08.svg)

例如，用 CUE 为全站 `L0` 指挥视图编写不可绕过的结构级 Schema 门禁（`schemas/l0_policy.cue`），在 CI 阶段若面板总数超过 `6` 张、或出现 `editable: true`，`cue vet` 与 `percli lint` 会直接拒绝合并：

```cue
package obs17_policy

import "list"

// 强制约束所有标记为 tier="L0" 的战情指挥看板
#L0DashboardContract: {
	title:    string & =~"^L0｜.+"
	editable: false // 锁死生产 UI 只读，杜绝 ClickOps 漂移
	tags:     [...string] & list.Contains("tier:L0")

	// 硬卡首屏认知负荷：L0 面板总数严格 <= 6
	panels: [...#ZeroBasedSafePanel] & list.MaxItems(6)

	// 强制挂载统一变更事件流竖线标注
	annotations: {
		list: [...#AnnotationQuery] & list.MinItems(1)
	}
}

#ZeroBasedSafePanel: {
	title: string
	type:  "timeseries" | "stat" | "state-timeline"
	fieldConfig: defaults: {
		min: 0 // 锁死零基线，拦截非零自动缩放视错觉
		color: mode: "fixed" | "thresholds"
	}
	targets: [...{
		// 禁止 L0 直接裸扫原始 _bucket 或写入 [1h]/[6h] 宽平滑窗口
		expr: string & =~"^(slo:|cell:journey:)" & !~"\\[(30m|[1-9]h|[1-9]d)\\]"
	}]
}
```

而在业务接入侧，服务团队无需触碰底层数千行 JSON，只需调用平台封装的 `Grafonnet` 标准构造函数传入服务名与 SLO 目标，即可一键编译出自带 Okabe-Ito 蓝橙色板、`$__rate_interval` 保真窗口、零基线红线与 `L1` 下钻链接的合规面板：

```jsonnet
// dashboards/l1_checkout_service.jsonnet
local g = import 'github.com/grafana/grafonnet/gen/grafonnet-v11.1.0/main.libsonnet';
local sre = import 'sre_observability_kit/standards.libsonnet'; // 平台统一规范库

local ts = g.panel.timeSeries;

sre.l1ServiceDashboard(
  service='checkout-svc',
  sloErrorRatio=0.001, // 99.9% SLO -> 自动渲染 0.1% 朱橙色 #D55E00 水平虚线
  panels=[
    ts.new('入站 HTTP 5xx 错误率 (保真窄窗)')
    + ts.queryOptions.withTargets([
      g.query.prometheus.new(
        '$datasource',
        'cell_service:http_server_errors:ratio_rate1m{region="$region", cell="$cell", service="checkout-svc"} * 100'
      ) + g.query.prometheus.withLegendFormat('{{cell}} 5xx%'),
    ])
    + ts.standardOptions.withUnit('percent')
    + ts.standardOptions.withMin(0) // 零基线硬约束
    + sre.withOkabeItoPalette(normal='#0072B2', alert='#D55E00', thresholdVal=0.1)
    + sre.withL2DrilldownLink(targetUid='obs-l2-pod-use'),
  ]
) // 基类自动注入 CloudEvents 发布/配置/开关竖线 Annotations 与 editable=false
```

### 5.2 在每张图默认注入变更竖线标注与 `90` 天零查询僵尸盘清退

在 [OBS-16](./16-change-aware-triage.md) 中我们将渐进发布、动态配置与 OpenFeature 开关汇聚进了 ClickHouse `change_events` 表；而在战情看板层，不宜依赖值班员手动去点顶部的开关才加载标注——基类模板应在每张 `L0/L1/L2` 看板的 `annotations.list` 中默认开启变更竖线叠加 [[22]](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/annotations/)：

```json
{
  "annotations": {
    "list": [
      {
        "name": "生产变更竖线 (Deploy / Config / Flag)",
        "datasource": { "type": "grafana-clickhouse-datasource", "uid": "ch-obs-events" },
        "enable": true,
        "iconColor": "#D55E00",
        "rawSql": "SELECT start_time AS time, end_time AS timeEnd, concat('[', change_category, '] ', summary, ' (', status, ')') AS text, array(service, cell, change_category) AS tags FROM obs.change_events WHERE region = '${region:raw}' AND (cell = '${cell:raw}' OR cell = 'global') AND (service = '${service:raw}' OR has(${upstream_services:json}, service)) AND start_time BETWEEN $__fromTime - INTERVAL 30 MINUTE AND $__toTime ORDER BY start_time ASC LIMIT 100"
      }
    ]
  }
}
```

当 `14:00` 某特性开关切入 `10%` 流量引发延迟抬升时，时序图横轴在 `14:00` 自动立起朱橙色区间竖带并附一键回滚入口。同时，平台每月采集网关访问日志执行清退流水线：对连续 `90` 天人工访问量为 `0` 且未被活跃告警引用的僵尸看板自动归档摘除，并反向引用计数回收无主 Recording Rule，释放定期评估负载。

### 5.3 战情看板失真排障与门禁收敛总览

线上遭遇「用户报障但大盘全绿」、「微抖动诱发恐慌」或「首屏超 `15 s` 难定界」时，按下图 `fig-09` 决策树三路收敛：排查 `rate` 窗口是否宽于 `4x` 抓取周期（收窄至 `1m`~`5m` 或套 `max_over_time` 暴露尖峰）、拆解堆叠面积与浮动轴（锁死 `min=0` 与单轴分面）、将首屏 `> 6` 张 `L0` 面板或直扫 `> 10,000` 原始序列的重查询下沉至 `L1/L2` 与 `slo:*` 预聚合序列。

![战情看板失真排障与认知减负门禁决策树](assets/17-dashboard-cognitive-load/fig-09.svg)

---

## 第 6 章 · Runbook：战情看板保真度审计与认知减负排障清单

新建核心服务看板、筹备大促战情室或排查「监控绿灯但用户受损」事故时，按以下 12 条可量化清单逐项核验：

- [ ] **1. 硬卡 `L0–L2` 面板配额拦截圣诞树长卷**：运行 CI CUE / JSON 扫描器统计各层面板数 [[1]](https://doi.org/10.1201/9781420038194) [[10]](https://grafana.com/docs/grafana/latest/visualizations/dashboards/build-dashboards/best-practices/)。判据：`L0` 严格 `≤ 6` 张、`L1` `≤ 12` 张、`L2` `≤ 18` 张，且 `L0` 中 `pod`/`node`/`cpu`/`gc` 原始指标检出数为 `0`；超标 PR 直接阻断合并。
- [ ] **2. 实测凌晨首跳定界耗时与 URL 四元组无损下钻**：每季度在混沌演练中盲测值班员从 `L0` 告警点入到锁定故障依赖或单元的首跳耗时 [[11]](https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/configure-data-links/)。判据：首跳耗时 `≤ 15 s`，端到端 `3` 跳至 Exemplar 火焰图 `≤ 90 s`；所有跨层 Data Links `100%` 透传 `region`、`cell`、`service` 与 `${__url_time_range}`。
- [ ] **3. 压测首屏渲染延迟并隔离原始高基数扫描**：通过合成监控定时打开 `L0/L1` 看板测量全部面板返回耗时 [[12]](https://prometheus.io/docs/practices/rules/)。判据：`L0` 首屏 `P99 < 300 ms`、`L1` `P99 < 500 ms`、`L2` `P99 < 1500 ms`；单条 `L0/L1` 查询扫描原始时间线数严格 `≤ 10,000`（违规一律改绑 `slo:*` / `cell_service:*` Recording Rule）。
- [ ] **4. 拦截宽窗口 `rate([1h])` 与像素降采样平滑失真**：用 PromQL AST 工具扫描全部看板 `targets[].expr` [[15]](https://grafana.com/docs/grafana/latest/datasources/prometheus/query-editor/) [[16]](https://prometheus.io/docs/prometheus/latest/querying/basics/)。判据：`1 h`～`6 h` 战情盘禁用手写 `≥ 15m` 的 `rate()` 窗口，强制采用 `$__rate_interval`（保底 `4x` 抓取周期，如 `1m`）；`7 d`～`30 d` 复盘盘必须使用 `max_over_time(rule_rate1m[$__interval])`，确保 `5 min` `100%` 断服峰值显示 `= 100.0%` 而非被稀释为 `8.3%`。
- [ ] **5. 锁死吞吐、错误率与饱和度面板的零基线（`min = 0`）**：扫描面板 `fieldConfig.defaults.min` [[13]](https://www.edwardtufte.com/book/the-visual-display-of-quantitative-information/)。判据：QPS、错误率、连接池与磁盘利用率面板 `100%` 显式配置 `min: 0` 并常驻 `80%` / `95%` 容量红线或 SLO 虚线，根除 `0.01%` 噪声撑满画布的假断崖。
- [ ] **6. 清零延迟堆叠面积图与双 Y 轴面板**：检查 `stacking.mode` 与右侧副坐标轴 `axisPlacement: "right"` 配置 [[14]](https://doi.org/10.1080/01621459.1984.10478080) [[17]](https://www.perceptualedge.com/articles/visual_business_intelligence/dual-scaled_axes.pdf)。判据：分位数时延面板堆叠开启率为 `0%`，多 AZ 流量对比统一拆为非堆叠折线或同轴小多图；全站战情盘双 Y 轴检出数为 `0`（一律改为上下对齐共享十字准星的独立单轴图）。
- [ ] **7. 强制执行 Okabe-Ito 蓝橙色板与 WCAG 对比度门禁**：使用色盲模拟算法校验语义色值 [[18]](https://jfly.uni-koeln.de/color/) [[19]](https://www.w3.org/TR/WCAG21/)。判据：淘汰纯红 `#FF0000` 配纯绿 `#00FF00` 状态墙，统一采用正常蓝 `#0072B2`、预警琥珀 `#E69F00`、故障朱橙 `#D55E00`，图形与背景对比度 `≥ 3:1`。
- [ ] **8. 验证非颜色第二通道（线型 + 阈值线 + 字符前缀）完整度**：以纯灰度模式导出 `L0/L1` 截图验收 [[19]](https://www.w3.org/TR/WCAG21/)。判据：无色彩辅助下仍可在 `5 s` 内靠 `[!] CRIT` / `▲ WARN` 前缀、按严重度降序排列及水平虚线准确挑出全部异常单元。
- [ ] **9. 默认在全量时序面板注入 `CloudEvents` 变更竖线标注**：检查 `annotations.list` 默认启用状态 [[22]](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/annotations/)。判据：`100%` 的 `L0/L1/L2` 看板默认开启 `enable: true` 的变更竖线层，拉取 `[-30 min, +2 min]` 发布、配置与开关事件耗时 `< 100 ms`。
- [ ] **10. 在 `L0` 首屏置顶外部多数派拨测与环境身份横幅**：核验内外信号交叉校验与防误操作标识 [[23]](https://aws.amazon.com/message/41926/) [[24]](https://about.gitlab.com/blog/postmortem-of-database-outage-of-january-31/)。判据：`L0` 必含独立于生产存储域的 `3/5` POP 黑盒拨测曲线，且页面置顶固化 Region / Cell / 主从角色标识。
- [ ] **11. 开启生产看板只读锁定（`editable: false`）与 GitOps 同步**：巡检 Grafana Provisioning / Perses RBAC 权限 [[20]](https://perses.dev/docs/perses/latest/dac/cue/) [[21]](https://grafana.github.io/grafonnet/index.html)。判据：生产 `L0/L1/L2` 目录 `100%` 设为 UI 只读，所有改盘通过 `Grafonnet` 或 `Perses CUE` 提交 Git 经 CI 门禁发布，支持 `1 min` 内版本回滚。
- [ ] **12. 按月自动归档 `90` 天零访问僵尸看板与孤儿预聚合规则**：聚合网关访问日志与告警外链引用表。判据：连续 `90` 天人工访问量 `= 0` 且无活跃告警绑定的僵尸盘清退率 `100%`，同步释放其独占的无主 Recording Rule 评估负载。

## 延伸阅读

- 📎 [OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](./01-telemetry-math-histograms.md)：为什么 `L1` 看板严禁对各实例客户端计算的 P99 再求算术平均，以及指数直方图怎样保证跨维度合并精度。
- 📎 [OBS-05｜信号与采集｜观测系统自身的独立故障域：Dead Man's Switch 心跳、带外控制面解耦、断网逃生通道与公开监控失明复盘](./05-meta-monitoring-plane.md)：深入拆解 AWS S3 事故中状态页管理控制台依赖 S3 的同域耦合陷阱，构建生产彻底断网时仍可打开的轻量带外战情状态页。
- 📎 [OBS-08｜时序与高基数｜分布式时序底座架构：Thanos/Mimir/VictoriaMetrics 读写分片、对象存储块去重、查询扇出保护与预聚合](./08-distributed-tsdb-ha.md)：当多人并发刷新大跨度看板时，Querier 查询前端（Query Frontend）怎样通过分片缓存、步长对齐与扇出熔断保护存储节点。
- 📎 [OBS-09｜时序与高基数｜时序查询算术与慢查询治理：rate/increase 窗口盲区、子查询扫描放大、Recording Rule 分层与规则评估延迟](./09-promql-recording-burnrate.md)：完整推导 `14.4x / 6x` 多窗口烧钱率参数、`rate()` 外推边界与 `2,000.0x` Recording Rule 分层加速算术。
- 📎 [OBS-13｜日志与链路｜黑盒拨测与真实用户体验（RUM）：服务端绿灯而用户白屏、全球探测多数派判据、DNS/TLS 分段计时与前端归因](./13-synthetic-rum-blackbox.md)：`L0` 战情首屏必备的全球 `3/5` POP 多数派拨测判据与前端真实白屏率采集架构。
- 📎 [OBS-15｜持续剖析与关联｜多维信号一跳闭环：Exemplar 从分位数毛刺跳进慢 Trace、Span Profiles 绑定火焰图与 K8s 事件对齐](./15-exemplars-signal-correlation.md)：`L2` 时序折线峰值处的 Exemplar 散点采样保留机制，打通从 `90 s` 三跳末尾直达函数级火焰图的最后一棒。
- 📎 [OBS-16｜持续剖析与关联｜变更感知与自动定界工程：发布/配置/开关事件接入、对照窗口统计检验与依赖拓扑上游根因收敛](./16-change-aware-triage.md)：供给全站看板默认变更竖线标注的 `CloudEvents v1.0` 事件表结构与 `5 s` 变更嫌疑度评分实现。

## 参考文献

[1] Erik Hollnagel & David D. Woods. Joint Cognitive Systems: Foundations of Cognitive Systems Engineering (CRC Press, 2005) [https://doi.org/10.1201/9781420038194](https://doi.org/10.1201/9781420038194)

[2] David D. Woods, Emily S. Patterson & Emilie M. Roth. Can We Ever Escape from Data Overload? A Cognitive Systems Diagnosis. Cognition, Technology & Work, Vol. 4, No. 1 (2002) [https://doi.org/10.1007/s101110200002](https://doi.org/10.1007/s101110200002)

[3] W. E. Hick. On the Rate of Gain of Information. Quarterly Journal of Experimental Psychology, Vol. 4, No. 1 (1952) [https://doi.org/10.1080/17470215208416600](https://doi.org/10.1080/17470215208416600)

[4] Nelson Cowan. The Magical Number 4 in Short-Term Memory: A Reconsideration of Mental Storage Capacity. Behavioral and Brain Sciences, Vol. 24, No. 1 (2001) [https://doi.org/10.1017/S0140525X01003922](https://doi.org/10.1017/S0140525X01003922)

[5] George A. Miller. The Magical Number Seven, Plus or Minus Two: Some Limits on Our Capacity for Processing Information. Psychological Review, Vol. 63, No. 2 (1956) [https://doi.org/10.1037/h0043158](https://doi.org/10.1037/h0043158)

[6] Betsy Beyer, Chris Jones, Jennifer Petoff & Niall Richard Murphy. Site Reliability Engineering: How Google Runs Production Systems — Chapter 6: Monitoring Distributed Systems (O'Reilly, 2016) [https://sre.google/sre-book/monitoring-distributed-systems/](https://sre.google/sre-book/monitoring-distributed-systems/)

[7] Betsy Beyer, Niall Richard Murphy, David K. Rensin, Kent Kawahara & Stephen Thorne. The Site Reliability Workbook — Chapter 5: Alerting on SLOs (O'Reilly, 2018) [https://sre.google/workbook/alerting-on-slos/](https://sre.google/workbook/alerting-on-slos/)

[8] Brendan Gregg. The Utilization Saturation and Errors (USE) Method (2013) [https://www.brendangregg.com/usemethod.html](https://www.brendangregg.com/usemethod.html)

[9] Julie Dam (summarizing Tom Wilkie's GrafanaCon EU 2018 talk). The RED Method: How to Instrument Your Services (Grafana Labs blog, 2018-08-03) [https://grafana.com/blog/the-red-method-how-to-instrument-your-services/](https://grafana.com/blog/the-red-method-how-to-instrument-your-services/)

[10] Grafana Labs. Grafana Documentation — Best Practices for Creating Dashboards & Reducing Cognitive Load (2024) [https://grafana.com/docs/grafana/latest/visualizations/dashboards/build-dashboards/best-practices/](https://grafana.com/docs/grafana/latest/visualizations/dashboards/build-dashboards/best-practices/)

[11] Grafana Labs. Grafana Documentation — Configure Data Links & Context Variables (`__url_time_range`) (2024) [https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/configure-data-links/](https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/configure-data-links/)

[12] Prometheus Authors. Prometheus Documentation — Best Practices for Naming Metrics and Recording Rules (2024) [https://prometheus.io/docs/practices/rules/](https://prometheus.io/docs/practices/rules/)

[13] Edward R. Tufte. The Visual Display of Quantitative Information, 2nd Edition (Graphics Press, 2001) [https://www.edwardtufte.com/book/the-visual-display-of-quantitative-information/](https://www.edwardtufte.com/book/the-visual-display-of-quantitative-information/)

[14] William S. Cleveland & Robert McGill. Graphical Perception: Theory, Experimentation, and Application to the Development of Graphical Methods. Journal of the American Statistical Association, Vol. 79, No. 387 (1984) [https://doi.org/10.1080/01621459.1984.10478080](https://doi.org/10.1080/01621459.1984.10478080)

[15] Grafana Labs. Prometheus Data Source — Query Options, `$__rate_interval` & `maxDataPoints` Resolution (2024) [https://grafana.com/docs/grafana/latest/datasources/prometheus/query-editor/](https://grafana.com/docs/grafana/latest/datasources/prometheus/query-editor/)

[16] Prometheus Authors. Querying Prometheus — Range Vectors, `rate()`, and Subquery Resolution Pitfalls (2024) [https://prometheus.io/docs/prometheus/latest/querying/basics/](https://prometheus.io/docs/prometheus/latest/querying/basics/)

[17] Stephen Few. Dual-Scaled Axes in Graphs: Are They Ever the Best Solution? Visual Business Intelligence Newsletter, Perceptual Edge (March 2008) [https://www.perceptualedge.com/articles/visual_business_intelligence/dual-scaled_axes.pdf](https://www.perceptualedge.com/articles/visual_business_intelligence/dual-scaled_axes.pdf)

[18] Masataka Okabe & Kei Ito. Color Universal Design (CUD) — How to Make Figures and Presentations That Are Friendly to Colorblind People (2008) [https://jfly.uni-koeln.de/color/](https://jfly.uni-koeln.de/color/)

[19] W3C Accessibility Guidelines Working Group. Web Content Accessibility Guidelines (WCAG) 2.1 — Success Criterion 1.4.1 Use of Color & 1.4.11 Non-text Contrast (2018) [https://www.w3.org/TR/WCAG21/](https://www.w3.org/TR/WCAG21/)

[20] CNCF Perses Authors. Perses Documentation — Dashboards-as-Code with CUE Schemas & CLI Validation (`percli`) (2024) [https://perses.dev/docs/perses/latest/dac/cue/](https://perses.dev/docs/perses/latest/dac/cue/)

[21] Grafana Labs. Grafonnet — Jsonnet library for generating Grafana dashboards (accessed 2026-12) [https://grafana.github.io/grafonnet/index.html](https://grafana.github.io/grafonnet/index.html)

[22] Grafana Labs. Grafana HTTP API — Annotations API & Provisioning Dashboards via GitOps (2024) [https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/annotations/](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/annotations/)

[23] Amazon Web Services. Summary of the Amazon S3 Service Disruption in the Northern Virginia (US-EAST-1) Region (2017) [https://aws.amazon.com/message/41926/](https://aws.amazon.com/message/41926/)

[24] GitLab Inc. Postmortem of Database Outage of January 31 (2017) [https://about.gitlab.com/blog/postmortem-of-database-outage-of-january-31/](https://about.gitlab.com/blog/postmortem-of-database-outage-of-january-31/)

[25] Grafana Labs. Prometheus template variables — Use `$__rate_interval` (accessed 2026-12) [https://grafana.com/docs/grafana/latest/datasources/prometheus/template-variables/](https://grafana.com/docs/grafana/latest/datasources/prometheus/template-variables/)

---

上一篇：[OBS-16｜持续剖析与关联｜变更感知与自动定界工程：发布/配置/开关事件接入、对照窗口统计检验与依赖拓扑上游根因收敛](./16-change-aware-triage.md) · [目录](./README.md) · 下一篇：[OBS-18｜AI 遥测与成本｜万卡硬件与通信遥测：DCGM SM 有效利用率、毫秒级功率/PFC 微突发高频采样与训练慢节点（Straggler）定位](./18-gpu-rdma-hardware-telemetry.md)

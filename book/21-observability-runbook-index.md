# OBS-21｜索引｜可观测性排障 Runbook 总表与监控故障案例库

> **一句话**：本卷将全书 `22` 篇共 `264` 项可观测性工程检查项（`OBS-01`–`OBS-20` 正文 `240` 项 + `OBS-21` 季度审计 `12` 项 + `OBS-22` 算术复算 `12` 项）收拢为三份值班案头工具：前 `60 s` 遥测自身可信度初筛与高危误操作红线表、按「四个核心维度 × 四个运行阶段 × 二十篇首选第一探针」交叉检索的总索引，以及横跨 `2012`–`2024` 年的 `18` 起监控故障、遥测过载与成本失控案例库（公开事故与典型生产故障模式）。
>
> 🎯 **这篇文档解决什么问题**：凌晨接到「用户大面积投诉白屏但服务端面板全绿」「P99 报表仅 `180 ms` 而真实抓包超 `900 ms`」「Prometheus 或 Collector 连续 `Exit 137` 重启死循环」「万卡 `GPU-Util` 停在 `100%` 却步耗时翻倍」时，值班工程师最容易踩两颗雷：一是未核验监控自身是否断流、滞后或丢包便轻信假绿灯，甚至慌乱中对过载 TSDB 敲 `{__name__=~".+"}` 全表扫描、向 Go 进程挂载内核 `uretprobe` 引发二次故障；二是面对全书 `264` 项门禁不知前 `60 s` 先敲哪行命令。本卷专职打通从异常表征直达底层机制与止血动作的最短路径。
>
> 使用方式：第 1 章给出前 `60 s` 遥测自检六件套、`264` 项四维总表与八大排障禁令；第 2 章按运行阶段重排门禁并列出 `OBS-01`–`OBS-20` 每篇首选第一探针；第 3 章拆解六大反直觉监控症状的反向定界树；第 4–5 章归档 `18` 起监控故障案例（`11` 起公开披露事故 + `7` 类典型生产故障模式）与四象限防御矩阵；第 6 章给出 `12` 项季度红蓝演练与全局健康度审计清单。公开数据核对于 2026 年 12 月。

## 导读 · 先给结论

- **排障前 `60 s` 先验「监控自身是否可用」，再信业务面板上的绿灯**。遵循 Google SRE 排障法则 [[1]](https://sre.google/sre-book/effective-troubleshooting/) 与多窗口燃烧率规范 [[2]](https://sre.google/workbook/alerting-on-slos/)，应先用 `6` 条毫秒级只读查询排除 `Watchdog` 断流、Ruler 评估漏轮、`memory_limiter` 拒收、TSDB/列式库拒写与同云网络共因死点，再联查前 `30 min` 变更事件。
- **全书 `22` 篇 `264` 项检查均摊收敛至四个工程维度（每维 `66` 项）**。无论底层从 Prometheus 单机演进到 Mimir/ClickHouse 列式底座与万卡 DCGM 遥测，所有门禁始终在解四件事：信号保真与口径（`66` 项）、采集背压与隔离（`66` 项）、高基数与存储引擎（`66` 项）、信噪比与单位成本（`66` 项）。
- **值班员带副作用的诊断动作常让观测面二次故障**。对高基数过载的 Prometheus 敲未锚定正则全表扫描会拉满 `50M` 样本上限；OOM 死循环时盲删 `wal/` 会抹平全部燃烧率基线；向生产 Go 服务挂载内核 `uretprobe` 会在 `2 KiB` 协程扩栈时写坏栈内存导致宿主进程 `SIGSEGV` 崩溃。
- **`18` 起监控故障案例表明：与生产共享底座的监控最易在故障发生时同步失效**。从 `2017` AWS S3 状态页管理台依赖故障 S3 约 `2 h` 无法更新、`2021` Slack 在监控降级期试图扩容约 `1,200` 台实例压垮初始化服务、`2021` Meta 骨干全断后主网络与带外网络同时失联、`2023` Datadog 多区域中断约 `27 h`，到 Coinbase `2021` 年付给单一监控供应商约 `$6500 万`（媒体求证），根治路径在于异构带外解耦、缺数静态保持（Fail-Static）与入口硬配额。

| 章 | 解决的值班与治理问题 | 核心产出资产 |
|---|---|---|
| 第 1 章 | 前 `60 s` 怎样验明遥测可信度？`264` 项检查按四维如何分布？哪些命令不宜触碰？ | `0-60 s` 六步自检法、`264` 项四维总表、八大高危禁令表 |
| 第 2 章 | 构建、灰度、值班、巡检四个阶段各查什么？`OBS-01`–`OBS-20` 首选探针是什么？ | 四阶段 `264` 项分流矩阵、`OBS-01`–`OBS-20` 首选第一探针速查表 |
| 第 3 章 | 假绿灯、P99 失真、采集 OOM、断链 `404`、万卡空转与账单失控怎样两步定界？ | 六大疑难症状二分检索树、只读诊断命令链与算术阈值 |
| 第 4 章 | `2012`–`2024` 年 `18` 起监控故障、遥测过载与成本失控案例如何触发与止血？ | `18` 起故障案例卡（公开事故与典型模式、定量代价与防线） |
| 第 5 章 | 怎样按失明深度与反噬半径给 `18` 起故障案例建立系统性防御架构？ | 四象限防御矩阵、四条架构解耦准则 |
| 第 6 章 | 每季度怎样通过故障注入与账单对账验证可观测底座未退化？ | 五步季度防御闭环、`12` 项全局可观测性季度审计 Runbook |

---

## 第 1 章 · 值班黄金五分钟遥测自检与 264 项四维全景总表

线上告警静默或大盘全绿而客服投诉激增时，第一嫌疑对象永远是遥测流水线自身。未经可信度自检就直接下钻业务代码，往往会在失真的分位数或残缺的样本上空耗数十分钟。

### 1.1 前 `60 s` 遥测可信度只读六件套

接入战情室前 `60 s`，按顺序执行 `6` 步零副作用元监控核验，单查耗时均 `< 200 ms`：

![前 60 秒先验遥测自身可信度，六步排除假绿灯与监控失明](assets/21-observability-runbook-index/fig-01.svg)

```bash
# [0-10 s] 1. 异构云 DMS 心跳 (<= 180 s) 与核心抓取存活 (防 up == 0 空向量假恢复)
$ curl -sf https://dms.oob-status.example/api/v1/heartbeat && \
  promtool query instant $PROM_URL 'min by (job) (avg_over_time(up{tier="p0"}[5m])) < 0.8'
# [10-20 s] 2. Ruler 评估是否漏轮 (missed_iterations == 0) 或单组耗时超 1 s
$ promtool query instant $PROM_URL \
  'sum(rate(prometheus_rule_group_iterations_missed_total[5m])) or max(prometheus_rule_group_last_duration_seconds{group="fast-slo-alerts"})'
# [20-30 s] 3. Collector 背压拒收 (receiver_refused == 0)、75% 内存墙与 WAL 队列
$ promtool query instant $PROM_URL \
  'sum by (service) (rate(otelcol_receiver_refused_spans_total[5m]) + rate(otelcol_exporter_send_failed_spans_total[5m]))'
# [30-40 s] 4. TSDB 限流丢点 (discarded_samples == 0) 与列式库活跃 Part (< 150)
$ promtool query instant $PROM_URL 'sum by (reason) (rate(cortex_discarded_samples_total[5m])) > 0' && \
  clickhouse-client -q "SELECT max(c) FROM (SELECT count() c FROM system.parts WHERE active GROUP BY database, table, partition)"
# [40-50 s] 5. 异构 ASN 黑盒拨测 3-of-5 多数派与边缘周同比流量跌 (> 35% 寻呼)
$ promtool query instant $OOB_PROM_URL 'count by (target) (probe_success == 0) >= 3'
# [50-60 s] 6. 联查前 30 min 变更库，锁定得分 >= 0.60 的高嫌发布或开关
$ clickhouse-client -q "SELECT service, change_type, rollback_url, suspicion_score FROM obs.change_events WHERE ts >= now() - INTERVAL 30 MINUTE AND suspicion_score >= 0.60 ORDER BY suspicion_score DESC LIMIT 5"
```

六步判读要点：
1. **`0-10 s`（`DMS + up` 探活）**：确认异构云哨兵 `180 s` 内收到 `Watchdog` 心跳；若 `up == 0` 激增，`rate()` 因缺样本返空向量会致错误率告警「假恢复」（[OBS-05](./05-meta-monitoring-plane.md)）。
2. **`10-20 s`（`Ruler` 评估延迟）**：确认 `missed_iterations == 0` 且核心告警组耗时 `< 1 s`，排除串行慢规则拖延触发（[OBS-09](./09-promql-recording-burnrate.md)）。
3. **`20-30 s`（网关背压拒收）**：确认 `receiver_refused == 0`；越过 `60%` 软限（`memory_limiter` 回 `503` 拒收）或本地 `50 GiB` WAL 写满会成批丢弃慢错链路（[OBS-03](./03-collector-pipeline-backpressure.md)）。
4. **`30-40 s`（存储拒写积压）**：确认 `discarded_samples == 0` 且 ClickHouse 单分区活跃 Part `< 150`（距拒写线 `parts_to_throw_insert`，23.3 LTS 及以前默认 `300`、23.8 LTS 起 `3,000`，留足余量，[OBS-07](./07-cardinality-explosion.md)、[OBS-11](./11-columnar-log-engines.md)）。
5. **`40-50 s`（多点拨测对质）**：服务端全绿时核对异构网 `3-of-5` 多数派拨测与边缘周同比流量是否跌 `> 35%`（[OBS-13](./13-synthetic-rum-blackbox.md)）。
6. **`50-60 s`（变更交集联查）**：命中前 `30 min` 内嫌疑得分 `≥ 0.60` 的发布或开关，`60 s` 内先一键回滚再查根因（[OBS-16](./16-change-aware-triage.md)）。

### 1.2 全书 22 篇 `264` 项 Runbook 的四个核心维度全景总表

全书 `22` 篇每篇固化 `12` 项 Runbook（`20` 篇正文 `240` 项 + `OBS-21` 季度审计 `12` 项 + [OBS-22](./22-observability-arithmetic.md) 算术复算 `12` 项，双索引卷 `24` 项，共 `264` 项），横跨五层技术栈均摊收敛至四个核心维度（每维 `66` 项）：

![全书 22 篇 264 项检查按五层技术栈收敛至四个核心维度](assets/21-observability-runbook-index/fig-02.svg)

| 四个核心维度（总项数） | 正文 `240` 项与索引 `24` 项分布 | 守住的定量工程红线（核心对账指标） | 主责篇目 |
|---|---|---|---|
| 信号保真与口径（`66`：`60`+`6`） | `01`(`12`)、`02`(`8`)、`09`(`8`)、`13`(`10`)、`16`(`6`)、`17`(`6`)、`19`(`10`) + `21/22`(`6`) | 禁分位数求均值；`DDSketch` 误差 `≤ 1.0%`；`traceparent` `55 B`；`rate` 窗 `≥ 4×` 间隔；`99.9%` SLO 双窗 `14.4x`；拨测 `3-of-5` 与 CORS 预检；拆 `TTFT`/`TPOT` | `OBS-01/02/09`、`13/16/17/19` |
| 采集背压与隔离（`66`：`60`+`6`） | `02`(`4`)、`03`(`12`)、`04`(`12`)、`05`(`12`)、`10`(`8`)、`13`(`2`)、`14`(`10`) + `21/22`(`6`) | `memory_limiter` 锁 `75%` + `80%` `GOMEMLIMIT`；`50 GiB` WAL 撑 `0.71 h`；eBPF CPU `< 2.0%`，剖析 `99 Hz` `< 1.0%`；日志 `8192` 槽 + RE2；DMS `180 s` 寻呼 | `OBS-03/04/05`、`10/14` |
| 高基数与存储引擎（`66`：`60`+`6`） | `06`(`12`)、`07`(`12`)、`08`(`12`)、`09`(`4`)、`10`(`4`)、`11`(`10`)、`12`(`6`) + `21/22`(`6`) | Gorilla `1.2`–`2.2 B/sample`；`sample_limit ≤ 15,000`；扇出 `K ≤ 32`；列式压缩 `10x-20x`、Bloom 跳过 `≥ 99.18%`；尾采窗 `15 s` + `80%` 内存软墙 | `OBS-06/07/08`、`11/12` |
| 信噪比与单位成本（`66`：`60`+`6`） | `11`(`2`)、`12`(`6`)、`14`(`2`)、`15`(`12`)、`16`(`6`)、`17`(`6`)、`18`(`12`)、`19`(`2`)、`20`(`12`) + `21/22`(`6`) | `Exemplar ≤ 128` 字符 `45 s` 四跳定界；金丝雀 `p < 0.01` 且 `Cohen d ≥ 0.20`；看板 `L0-L2` 首屏 `≤ 6` 图；万卡 DCGM `100 ms` 采样；零查询 `< 20%` | `OBS-15/16/17`、`18/19/20` |

### 1.3 观测排障严禁触碰的八大高危反模式红线

![观测排障误操作会致盲或反噬生产，须守住只读与限流边界](assets/21-observability-runbook-index/fig-03.svg)

| # | 严禁误敲的高危观测动作 | 破坏机理与雪崩后果 | 零副作用值班标准替代方案 |
|---|---|---|---|
| 1 | 过载 TSDB 敲 `{__name__=~".+"}` 全扫 | 遍历全量倒排表拉取千万 Chunk，撞上 `50M` 样本上限被中止（上限调高或取消时才会拖到 `OOMKilled`）（[OBS-06](./06-tsdb-gorilla-internals.md)） | 调只读 `/api/v1/status/tsdb` 毫秒级读 Top-10 高基数表 |
| 2 | 回放 OOM 循环时盲删 `data/ wal/` | 近 `2 h` 燃烧率与同比基线归零，引发告警风暴或漏报（[OBS-07](./07-cardinality-explosion.md)） | 临时扩 `2x` 内存配 `85%` `GOMEMLIMIT` 渡过切块 |
| 3 | 挂 `pid -1` 全机 `libssl` 或 Go `uretprobe` | 全机 TLS 吃光软中断；`uretprobe` 遇 Go `2 KiB` 扩栈致 `SIGSEGV`（[OBS-04](./04-ebpf-zero-code-telemetry.md)） | 绑受控 `PID` 锁 BPF `< 2.0%` CPU；Go 改挂 `RET` 入口 `uprobe` |
| 4 | 故障期把容器同步日志在线切 `DEBUG` | 同步 `write(fd=1)` 塞满内核 `64 KiB` 管道反向挂死业务线程（[OBS-10](./10-log-collection-schema.md)） | 走 `8192` 槽异步队列，满 `80%` 先丢 `DEBUG` 保 `ERROR` |
| 5 | `trace_id`/`user_id`/开关入时序或流标签 | 唯一值触发笛卡尔爆炸与 Churn 撑爆 Head 内存（[OBS-07](./07-cardinality-explosion.md)） | 高维 ID 仅入 `Exemplar`、Span 属性或列式 Bloom 列 |
| 6 | 将 `spanmetrics` 置于 `tail_sampling` 之后 | 尾采全留错链会把 `1.50%` 真实错误率虚报成 `60.4%`（[OBS-12](./12-distributed-tracing-sampling.md)） | `spanmetrics` 前置接全量流，尾采仅控对象存储落盘 |
| 7 | 前端盲开 `propagateTraceHeaderCorsUrls: /.*/` | 跨域突增 `traceparent` 触发未放行网关 `OPTIONS` 拦截白屏（[OBS-13](./13-synthetic-rum-blackbox.md)） | 网关先放通预检返 `204`（缓存 `86400 s`），锁自有域名白名单 |
| 8 | 常驻无过滤开启 `sched_switch` Off-CPU | 高频切换逐次抓栈开销大，空闲线程池 `epoll_wait` 刷屏挤爆缓冲（[OBS-14](./14-continuous-profiling-ebpf.md)） | 常驻 `99 Hz` On-CPU（`< 1.0%`）；Off-CPU 限单进程滤 `< 1 ms` |

---

## 第 2 章 · 按运行阶段重排的分级门禁与 `OBS-01`–`OBS-20` 首选第一探针总表

### 2.1 按四个运行阶段重排的 `264` 项执行矩阵

| 运行阶段 | 项数占比 | 拦截载体 | 跨篇必查门禁提要 |
|---|---|---|---|
| ① 构建准入期（`CI / Webhook`） | `72` 项（`27.3%`） | CI Linter、准入控制器 | 禁公共库引 `otel-sdk`（`02`）；保 `.eh_frame`/FP 与 `20 B` `BuildID`（`14`）；`rate` 窗 `≥ 4×` 间隔且零 `irate`（`09`）；首置 `memory_limiter`（`03`）；全配 `sample_limit`（`07`）；禁 PCRE 强制 RE2（`10`）；L0 首屏 `≤ 6` 图（`17`） |
| ② 灰度放量期（`Canary`） | `44` 项（`16.7%`） | Kayenta / Argo Rollouts | 同秒同 AZ `Fresh Baseline` 消 `+35%` 潮汐（`16`）；`p < 0.01` 叠 `Cohen d ≥ 0.20` 与 `n ≥ 331`（`16/22`）；红蓝差分火焰图退化 `≤ +5.0%`（`14`）；Ingester 单 AZ 串行保 `W=2`（`08`）；动态规则锁 `≤ 5%` 单元（`16`） |
| ③ 值班五分钟（`On-Call`） | `84` 项（`31.8%`） | 战情一键脚本、Runbook | 前 `60 s` 六件套；点 `Exemplar` `45 s` 四跳直达慢 Span、火焰图与 K8s 事件（`15`）；`/status/tsdb` 抓毒丸热加载 `relabel`（`07`）；`DIFF` 剥离 `RiskRatio ≥ 10x` 故障切片（`16`）；万卡 `100 ms` PFC 与慢卡隔离（`18`） |
| ④ 周期治理期（`FinOps / Drill`） | `64` 项（`24.2%`） | 月度对账单、季度演练 | 异构 DMS `180 s` 寻呼与 `60 s` 静态状态页演练（`05/21`）；`bpffs` `5 s` 卸载实测（`04`）；清满 `30 d` 僵尸开关（`16`）；砍 `90 d` 零查询指标，把观测税率压回建议的 `4%–8%`（`20`）；核三级降采样阶梯（`08`） |

### 2.2 全书 `OBS-01`–`OBS-20` 二十篇正文首选第一探针速查总表

#### 2.2.1 信号与采集层（`OBS-01`–`OBS-05`，共 `60` 项）

| 篇目与直达链接 | 主维度 | 典型失真或故障症状 | 首选第一条只读探针 | 量化红线与止血动作 |
|---|---|---|---|---|
| [OBS-01 · 遥测数学与直方图](./01-telemetry-math-histograms.md) | 信号保真 | P99 差一倍；微突发漏采 | `arith.py linear_hist 0.1 1.0 0.95`；查 `+Inf` | 宽桶 `(100,1000]ms` 过冲 `855.0%`；切 `DDSketch`（误差 `≤ 1.0%`）[[3]](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf) |
| [OBS-02 · OTel 上下文传播](./02-otel-sdk-context.md) | 信号保真 | 孤儿根 Span 多；报 `431` | 查非入口 `parent_span_id==""` 占比；核请求头 | 孤儿根 `< 0.5%`；`traceparent` `55 B` [[4]](https://www.w3.org/TR/trace-context/)，`baggage ≤ 180 B` |
| [OBS-03 · 采集网关与背压](./03-collector-pipeline-backpressure.md) | 采集背压 | 网关 `137` OOM；负载偏斜 | `yq '.service.pipelines[].processors[0]'` | 首置 `memory_limiter`（`75%` + `80% GOMEMLIMIT`）[[5]](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md)；配 Headless |
| [OBS-04 · eBPF 零侵入遥测](./04-ebpf-zero-code-telemetry.md) | 采集背压 | 宿主 CPU 飙或 Go 崩溃 | `bpftool prog show --json`；查 `uprobe_events` | BPF 总 CPU `< 2.0%`，丢包 `< 0.1%` [[6]](https://docs.kernel.org/bpf/ringbuf.html)；禁 Go `uretprobe` |
| [OBS-05 · 元监控独立故障域](./05-meta-monitoring-plane.md) | 采集背压 | 故障期告警静默、SSO `504` | 查异构云 DMS 心跳；测 Break-Glass 本地登录 | 跨云独立 ASN，断流 `≤ 180 s` 寻呼；配 `up < 0.5` 防空向量 |

#### 2.2.2 时序与高基数层（`OBS-06`–`OBS-09`，共 `48` 项）

| 篇目与直达链接 | 主维度 | 典型失真或故障症状 | 首选第一条只读探针 | 量化红线与止血动作 |
|---|---|---|---|---|
| [OBS-06 · Gorilla 时序内核](./06-tsdb-gorilla-internals.md) | 高基数存储 | 单点字节涨；重启回放慢 | 查 `chunk_size_bytes_sum / samples_sum` | 压缩 `1.2`–`2.2 B/sample` [[7]](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)；RSS `≤ 55%` + 停机快照 |
| [OBS-07 · 高基数与限流护栏](./07-cardinality-explosion.md) | 高基数存储 | 发版后 Head 内存翻倍飙升 | `curl -s localhost:9090/api/v1/status/tsdb` [[8]](https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats) | 单指标 `> 100k` 或驻留比 `> 3.0x` 即热加载 `relabel` 止血 |
| [OBS-08 · 分布式时序底座](./08-distributed-tsdb-ha.md) | 高基数存储 | 写报错；合并停；查询超时 | 查 `cortex_ring_members` 与 `compact_halted` | `Unhealthy == 0`、`halted == 0`；扇出 `K ≤ 32` 走 Frontend |
| [OBS-09 · PromQL 与燃烧率](./09-promql-recording-burnrate.md) | 信号保真 | 抖动漏报；子查询扫崩节点 | 扫 `rate` 窗与 `:[0-9]+s]`；核 `missed_total` | `range ≥ 4×` 间隔（零 `irate`）；`99.9%` SLO 配 `14.4x/6x` 双窗 |

#### 2.2.3 日志与链路层（`OBS-10`–`OBS-13`，共 `48` 项）

| 篇目与直达链接 | 主维度 | 典型失真或故障症状 | 首选第一条只读探针 | 量化红线与止血动作 |
|---|---|---|---|---|
| [OBS-10 · 高吞吐日志采集](./10-log-collection-schema.md) | 采集背压 | 线程卡 `fd=1`；Agent 满核 | `pprof/goroutine` 查 `fd=1`；查 `dropped_logs` | 阻塞数 `== 0`（`8192` 槽异步）；禁 `copytruncate` 与 PCRE |
| [OBS-11 · 列式日志存储引擎](./11-columnar-log-engines.md) | 高基数存储 | 报 `Too many parts`；冷查慢 | 查 `system.parts` 活跃块与列压缩比 | 活跃块 `< 80`（拒写线默认 `300`，23.8 LTS 起 `3,000`）；压缩 `10x-20x`，Bloom 跳 `≥ 99.18%` |
| [OBS-12 · 追踪与尾部采样](./12-distributed-tracing-sampling.md) | 高基数存储 | 慢错漏采；尾采网关 OOM | 查 `OTEL_TRACES_SAMPLER` 与 `dropped_too_early` | SDK 设 `always_on`；按 `TraceID` 哈希，窗 `15 s`、内存 `≥ 2.5×` [[12]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/tailsamplingprocessor) |
| [OBS-13 · 黑盒拨测与 RUM](./13-synthetic-rum-blackbox.md) | 信号保真 | 全绿却白屏；开 RUM 跨域挂 | 异构网查 `3-of-5` 拨测；`OPTIONS` 测 `traceparent` | `3-of-5` 误报 `0.0078%`；预检返 `204`，周同比跌 `> 35%` 寻呼 |

#### 2.2.4 持续剖析与关联层（`OBS-14`–`OBS-17`，共 `48` 项）

| 篇目与直达链接 | 主维度 | 典型失真或故障症状 | 首选第一条只读探针 | 量化红线与止血动作 |
|---|---|---|---|---|
| [OBS-14 · 全集群持续剖析](./14-continuous-profiling-ebpf.md) | 采集背压 | 火焰图满屏 `[unknown]` 断栈 | `readelf -S /proc/<pid>/exe \| grep eh_frame` | 与 `100 Hz` 互质的 `99 Hz` 总 CPU `< 1.0%` [[14]](https://www.brendangregg.com/blog/2024-03-17/the-return-of-the-frame-pointers.html)；全带 `20 B` `BuildID` 与 FP |
| [OBS-15 · 多维信号一跳闭环](./15-exemplars-signal-correlation.md) | 信噪比成本 | 见毛刺找不到 Trace 或 `404` | `Accept: application/openmetrics-text` 查散点 | `Exemplar ≤ 128` 字符 [[13]](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md)，缓冲 `≥ 60 min`，`45 s` 四跳闭环 |
| [OBS-16 · 变更感知与定界](./16-change-aware-triage.md) | 信噪比成本 | 连环超时风暴；金丝雀误报 | 查 `change_events`；跑 `arith.py cohen_d` | `score ≥ 0.60` 先回滚；须 `p < 0.01` 且 `|d| ≥ 0.20` [[15]](https://doi.org/10.1037/0033-2909.112.1.155) |
| [OBS-17 · 战情看板认知负荷](./17-dashboard-cognitive-load.md) | 信噪比成本 | 图表过载；均值掩盖单区故障 | 审 L0 图数、零基线与步长对齐 | `L0-L2` 分层（L0 `≤ 6` 图）；禁双 Y 轴与二次平滑 |

#### 2.2.5 AI 遥测与成本治理层（`OBS-18`–`OBS-20`，共 `36` 项，外加索引 `24` 项）

| 篇目与直达链接 | 主维度 | 典型失真或故障症状 | 首选第一条只读探针 | 量化红线与止血动作 |
|---|---|---|---|---|
| [OBS-18 · 万卡硬件通信遥测](./18-gpu-rdma-hardware-telemetry.md) | 信噪比成本 | `GPU 100%` 但步耗时翻倍 | `dcgmi dmon -e 1002,1004,1005 -d 100` [[16]](https://docs.nvidia.com/datacenter/dcgm/latest/user-guide/feature-overview.html) | 盯 `TENSOR_ACTIVE`（屏障自旋时 `SM_ACTIVE` 仍近满）；`100 ms` 抓功率与 PFC 微突发隔离慢卡 |
| [OBS-19 · 推理与 Agent 追踪](./19-llm-inference-agent-tracing.md) | 信号保真 | 流式慢分不清首字或生成 | 查 `gen_ai.*` `TTFT`/`TPOT` 与 KV 命中率 | 严拆 `TTFT` 与 `TPOT`；设单会话 Token/步数熔断上限 |
| [OBS-20 · 可观测性 FinOps](./20-observability-finops.md) | 信噪比成本 | 月账单破基建预算 `15%` | 对账 `Cardinality API` × `query_log`；`obs_roi` | 清 `90 d` 零查询指标 + 同 AZ ZSTD 压至建议的 `4%–8%` |

---

## 第 3 章 · 六大高频反直觉监控症状反向定界指南

线上真正棘手的障情往往表现为「监控读数违反直觉」或「遥测组件自身雪崩」。以下按六大高频疑难表征给出两步二分定界路径：

![六大高频监控异常按信号链路二分，两步锁定根因篇目](assets/21-observability-runbook-index/fig-04.svg)

### 3.1 症状 ①：用户大规模投诉白屏或超时，但服务端 Prometheus 面板全绿

1. **流量未达服务端或监控掉进共因死点**：查异构 ASN 黑盒探针（`probe_success` `3-of-5`）与边缘按 `{region_code, asn_group}` 的 `offset 7d` 流量同比。若单运营商暴跌 `> 35%` 而到站请求 `200 OK`，实锤外部 DNS 劫持、BGP 黑洞或边缘证书过期（[OBS-13](./13-synthetic-rum-blackbox.md)）；若抓取目标大面积 `up == 0`，裸 `rate()` 返空向量会被静默绘成绿灯（[OBS-05](./05-meta-monitoring-plane.md)）。
2. **`200 OK` 空壳、跨域拦截或均值稀释**：查 RUM 前端错误与 `OPTIONS` 状态码——开启 `traceparent` 漏配 `Allow-Headers` 会被浏览器直接拦死；全集群算术均值 `avg()` 亦会将占 `3%` 流量的单区全挂抹平（[OBS-01](./01-telemetry-math-histograms.md)、[OBS-17](./17-dashboard-cognitive-load.md)）。

### 3.2 症状 ②：看板报告的 P99 与真实抓包相差 `2x` 以上，或亚秒级毛刺频繁漏报

1. **宽分桶线性过冲或 `+Inf` 截断**：遗留宽桶 `(100 ms, 1000 ms]` 在分位落于 `95%` 处时线性插值算出 `955 ms`（较 `100 ms` 下界过冲 `855.0%`，即 `9.55x`，`arith.py linear_hist 0.1 1.0 0.95`）；分位落进 `+Inf` 桶时 `histogram_quantile` 只能返回最高有限桶上界，真实值被截断低估。立即切 Native Histogram 或 `DDSketch`（[OBS-01](./01-telemetry-math-histograms.md)）。
2. **`15 s` 拉取盲区与双重置吞数**：`0.5 s` 微突发在 `15 s` Gauge 拉取下漏采率达 `96.67%`（`arith.py nyquist_scrape 15 0.5 60`）；崩溃循环单窗重启 `≥ 2` 次会吞没中间错误计数。微突发须改用累计阻塞 `Counter` 或高频环缓冲（[OBS-18](./18-gpu-rdma-hardware-telemetry.md)）。
3. **分位数求均值与 `irate()` 漏峰**：对 `{quantile="0.99"}` 求 `avg()` 数学非法；`irate()` 仅看末尾 `2` 点，必漏窗口前半段尖峰（[OBS-09](./09-promql-recording-burnrate.md)）。

### 3.3 症状 ③：Prometheus / Mimir Ingester / OTel Collector 突发 `Exit 137` 死循环

- **TSDB 侧（Churn `> 3.0x` 或 WAL 约 `1.84x` 回放）**：查 `/api/v1/status/tsdb` 或 `promtool tsdb analyze`。驻留/抓取比 `> 3.0x`（如 `5 min` 短任务在 `2 h` 堆出 `25x` 序列）立推 `metric_relabel_configs` 丢动态标；启动回放 OOM 系 RSS 峰值达稳态约 `1.84x`（OBS-06 算例），禁删盘，临时扩 `2x` 内存配 `80%`–`85%` `GOMEMLIMIT` 渡过切块（[OBS-06](./06-tsdb-gorilla-internals.md)、[OBS-07](./07-cardinality-explosion.md)）。
- **Collector 侧**：用 `arith.py collector_mem` 与 `tail_sample` 复算缓冲；锁死第 `1` 顺位 `memory_limiter`（`75%` 门限 + `80% GOMEMLIMIT`，[OBS-03](./03-collector-pipeline-backpressure.md)）。

### 3.4 症状 ④：分布式链路断成满屏孤儿单 Span，或点击 Exemplar 散点报 `404`

```bash
# 抽检最近 20 个慢分桶 Exemplar 的 trace_id，验证 Tempo 召回率是否达 100%
$ curl -sG "$PROM_URL/api/v1/query_exemplars" --data-urlencode 'query=http_request_duration_seconds_bucket' \
  --data-urlencode "start=$(date -u -v-15M +%s)" --data-urlencode "end=$(date -u +%s)" | \
  jq -r '.data[].exemplars[].labels.trace_id' | head -n 20 | \
  xargs -I{} sh -c 'code=$(curl -so /dev/null -w "%{http_code}" "$TEMPO_URL/api/traces/{}"); echo "{} -> HTTP $code"'
```

- **散点报 `404`**：SDK 误配 `1%` 头采写入未留存 ID，或尾采漏配 `exemplar.sampled=true` 保底 / `num_traces` 满槽驱逐（[OBS-12](./12-distributed-tracing-sampling.md)、[OBS-15](./15-exemplars-signal-correlation.md)）。
- **孤儿单 Span**：`parent_span_id` 非空系未按 `TraceID` 哈希路由（误挂 `ClusterIP`）；为空系异步线程池丢 `Context`（[OBS-02](./02-otel-sdk-context.md)）。

### 3.5 症状 ⑤：`nvidia-smi` 显示 `GPU-Util 100%`，但万卡训练 Step 耗时翻倍

`GPU-Util` 仅看「任意 SM 有核函数驻留的时间占比」——单卡因丢包或远端慢节点停在 NCCL 轮询空转时照样钉死 `100%`，而 `DCGM_FI_PROF_SM_ACTIVE` 仍可高达 `98.5%`（轮询线程块照样占着 SM），要看 `TENSOR_ACTIVE`（OBS-18 算例跌至 `2.4%`）与 `SM_OCCUPANCY`（`3.1%`）：
1. 开 `100 ms` DCGM 硬件剖析（`1002 SM_ACTIVE`、`1004 TENSOR_ACTIVE`）与网卡 `PFC pause` 计数抓微突发与降频（[OBS-18](./18-gpu-rdma-hardware-telemetry.md)）。
2. 按通信组比 `CUDA Event` 入障时间极差并读 NCCL `Flight Recorder` 定位慢卡（OBS-18 目标 `10 s` 内找出单卡）后摘除；推理慢则拆 `TTFT`（Prefill 排队/KV 命中）与 `TPOT`（显存带宽，[OBS-19](./19-llm-inference-agent-tracing.md)）。

### 3.6 症状 ⑥：可观测平台月度账单突破基础设施总预算 `15%`

账单破 `15%` 红线时按单价链路削减三处高成本噪音：
1. **清退零查询僵尸指标**：OBS-20 算例假设 `60%`–`85%` 序列 `90 d` 零查询（示意区间）；清退 `80%` 废标叠动态降采样可将占比压回 `5.85%`（`arith.py obs_roi 1200000 180000 60 80 25`，[OBS-20](./20-observability-finops.md)）。
2. **消除跨可用区未压缩流量税**：`10 TB/day` 裸推跨 AZ 光流量费即 `$3,000/mo`，`8:1` ZSTD 压缩（仍跨区）全链路为 `$1,237.50/mo`，再改同区路由可降至 `$862.50/mo`（`arith.py log_cost 10 30 8 23 0.01`，[OBS-11](./11-columnar-log-engines.md)）。
3. **封顶错误风暴尾采与迁列式库**：用 `composite` 锁死尾采总速率，全文倒排改用 Tempo `vParquet4` + Bloom 列式块降存储（[OBS-12](./12-distributed-tracing-sampling.md)）。

---

## 第 4 章 · 18 起监控故障、遥测过载与成本失控案例库（`2012`–`2024`）

横跨 `2012-2017`、`2018-2020`、`2021-01~10`、`2020-11~2021-12`、`2023-03` 至 `2023-2024` 六个阶段，这 `18` 起公开事故与典型生产故障模式勾勒出可观测性风险重心的迁移：早期聚焦开关盲区与状态页死点，中期受困于高基数 OOM 与带内共因失明，近年则演变为控制面单机房耦合、多区域遥测 SaaS 中断与千万美元级账单治理：

![十二年 18 起监控故障案例从部署盲区演进至多云与成本治理](assets/21-observability-runbook-index/fig-05.svg)

### 4.1 组一：共因死点、带内自锁与监控降级期误扩容（案例 ①–⑤）

监控、SSO、状态页或扩缩容控制器一旦与生产共享底座，故障发生时易同步致盲并放大影响半径：

![监控平面与生产共享底座时，单次拥塞会同时制造失明与误扩容](assets/21-observability-runbook-index/fig-06.svg)

1. **① 【公开事故】`2017-02-28` AWS S3 `us-east-1` 中断，状态页管理台依赖故障 S3 约 `2 h` 无法更新（`4 h 17 min`）** [[17]](https://aws.amazon.com/message/41926/)：运维调试计费慢查时误摘超预期数量的索引节点引发 S3 中断 `4 h 17 min`；而 Service Health Dashboard 的管理控制台依赖 S3，事件开始到 `11:37 AM PST` 都无法更新各服务状态，期间改用 `@AWSCloud` Twitter 与 SHD 横幅通报。防线：外部状态页托管于异构云静态边缘与双 Anycast DNS，支持蜂窝网 `60 s` 推送（[OBS-05](./05-meta-monitoring-plane.md)）。
2. **② 【公开事故】`2021-12-07` AWS `us-east-1` 内部骨干网拥塞（及 `2020-11-25` Kinesis 故障）致 CloudWatch 与排障工具受阻** [[18]](https://aws.amazon.com/message/12721/) [[31]](https://aws.amazon.com/message/11201/)：`2021-12` 自动化扩容触发主干内部网络大规模拥塞约 `7 h`，冲击内部 DNS 并令同网平面的 CloudWatch 与内部运维工具受阻（此前 `2020-11-25` Kinesis 前端线程耗尽亦曾导致依赖它的 CloudWatch 指标大面积进入 `INSUFFICIENT_DATA` 且状态页无法自动更新）。防线：元监控与应急带外跳板物理隔离于生产私有网，采用独立 ASN 与静态 IP 表（[OBS-05](./05-meta-monitoring-plane.md)）。
3. **③ 【公开事故】`2021-10-04` Meta 骨干网全断，DNS 撤回 BGP 宣告，主网络与带外网络同时失联** [[19]](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)：评估全球骨干容量的例行命令意外断开了全部骨干连接，审计工具的缺陷没能拦下；DNS 服务器连不上数据中心后按设计撤回自己的 BGP 宣告，外部无法解析 Meta 域名，DNS 全失也让多数内部排障工具不可用。主网络与带外网络同时中断，只能派工程师到机房现场排障，机房的物理与系统安全设计让这一步耗时更长；复盘未给出时长。防线：预置硬件密钥保护的本地破窗只读账户，门禁与串口不得单点依赖带内 SSO（[OBS-05](./05-meta-monitoring-plane.md)）。
4. **④ 【公开事故】`2021-01-04` Slack 跨网丢包令监控降级，自动扩容在 `15 min` 内试图加约 `1,200` 台实例压垮初始化服务** [[20]](https://slack.engineering/slacks-outage-on-january-4th-2021/)：AWS Transit Gateway 过载丢包，Web 层线程阻塞饱和；看板与告警与后端数据库不在同一 VPC、依赖 TGW，因而一并失效。自动扩缩容按 CPU 与 Apache 线程利用率在 `7:01`–`7:15 PST` 试图加约 `1,200` 台服务器，撞上 Linux 打开文件数上限与 AWS 配额，压垮负责初始化实例的 `provision-service`。防线：异构云设 `180 s` DMS 心跳；扩缩控制器设速率上限且遇空向量或缺数 `> 20%` 时静态保持（Fail-Static，[OBS-05](./05-meta-monitoring-plane.md)）。
5. **⑤ 【公开事故】`2012-08-01` Knight Capital `8` 台服务器漏升 `1` 台激活废弃代码，`45 min` 亏损逾 `$4.6 亿`** [[21]](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)：SMARS 新路由复用停用多年的 `Power Peg` 标志位，手工部署时 `8` 台 SMARS 服务器漏升 `1` 台，带该标志位的订单打到这台激活旧代码高频发单；因缺部署版本对账与订单速率熔断告警，失控 `45 min` 造成逾 `$4.6 亿` 交易亏损（SEC `34-70694`）。防线：全量接入变更事件流核验集群 `BuildID` 一致性，满 `30 d` 旧开关及时清退（[OBS-16](./16-change-aware-triage.md)）。

### 4.2 组二：控制面单机房断电、日志缓冲溢出与遥测 SaaS 多区域中断（案例 ⑥–⑧）

6. **⑥ 【公开事故】`2023-11-02` Cloudflare 北美核心机房（`PDX-04`）断电暴露单点依赖，控制面与日志分析受影响约 `41 h`** [[22]](https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/)：俄勒冈州 Hillsboro 单栋第三方机房（Flexential `PDX-04`）发生电源故障并切换失败；全球边缘虽正常转发，但未设灾备接管的单机房 ClickHouse/Kafka 日志集群与控制面高可用依赖受阻，`13:40 UTC` 决定切往欧洲灾备、`17:57 UTC` 迁过去的服务稳定（距事发约 `6 h`），全量恢复历时约 `41 h`。防线：观测中心与流式总线跨独立地理大区冗余，边缘保留本地核心 SLO 评估通道（[OBS-08](./08-distributed-tsdb-ha.md)）。
7. **⑦ 【公开事故】`2024-11-14` Cloudflare `Logfwdr` 空配置缺陷引发缓冲积压，`3.5 h` 内丢失约 `55%` 客户日志** [[23]](https://blog.cloudflare.com/cloudflare-incident-on-november-14-2024-resulting-in-lost-logs/)：生成 `Logfwdr` 转发配置的系统因缺陷下发了空白配置（不到 `5 min` 即回滚），`Logfwdr` 的 Fail-Open 兜底随即为全部客户转发日志，下游 `Buftee` 为每个客户建的缓冲数涨约 `40x`（全球约 `4,000 万` 个）；Buftee 本有防这类膨胀的保护机制却没有配置，过载到无法正常操作，只能整体重置重启，约 `3.5 h` 内约 `55%` 应推送日志丢失。防线：空配置拒绝生效（Fail-Static），看板展示摄入水印延迟，网关挂 `50 GiB` 本地队列并以 `≤ 2.5x` 限速回放（[OBS-03](./03-collector-pipeline-backpressure.md)）。
8. **⑧ 【公开事故】`2023-03-08` Datadog 系统自动升级冲掉 Cilium 路由，`US1/EU1` 等 `5` 区域遥测中断约 `27 h`** [[24]](https://www.datadoghq.com/blog/2023-03-08-multiregion-infrastructure-connectivity-issue/)：Ubuntu 22.04 节点自动执行 `systemd` 安全补丁重启 `systemd-networkd`，清空 Cilium CNI 路由规则令 `US1/EU1/US3/US4/US5` 五个区域的 Kubernetes 集群网络中断，客户遥测摄入与告警投递历时约 `27 h` 方全部恢复。防线：核心 SLO 保留边缘极简 Prometheus + 异构云黑盒拨测双轨逃生通道（[OBS-05](./05-meta-monitoring-plane.md)）。

### 4.3 组三：高基数 OOM、WAL 回放峰值、合并停摆与列式/正则过载（案例 ⑨–⑬）

缺少入口标签限额、步长约束或微批缓冲时，常规发版即可将遥测负载放大百倍：

![未设护栏时单点配置失误可将遥测负载与误差瞬时放大百倍](assets/21-observability-runbook-index/fig-07.svg)

9. **⑨ 【示意】Prometheus / Mimir 高基数标签膨胀（`1200x`）与大跨度子查询（`360x`）引发 `OOMKilled`** [[25]](https://gitlab.com/gitlab-com/runbooks/-/blob/master/docs/mimir/getting-started.md)：动态路由拼入 UID 可将万级序列放大 `1200x` 破千万级，叠加大盘对 `50,000` 条序列跑 `[1h:10s]` 子查询（`360` 次求值、累计 `360M` 个窗口样本，同一批点重复计算 `30x`）拖慢 Querier（另有 `5 min` 短命任务在 `2 h` 驻留 `24` 批旧序列致 `25x` Churn，及 `(100,1000]ms` 宽桶 `9.55x` / `855.0%` 插值过冲）。防线：锁死 `sample_limit`、路由归一化、三级预聚合与 `50M` 样本上限（[OBS-07](./07-cardinality-explosion.md)、[OBS-09](./09-promql-recording-burnrate.md)）。
10. **⑩ 【示意】Cortex / Mimir Ingester 同批重启撞上约 `1.84x` WAL 回放峰值击穿法定数** [[9]](https://grafana.com/docs/mimir/latest/configure/configuration-parameters/)：Ingester 重启回放 WAL 重建索引时 RSS 峰值可达稳态约 `1.84x`（OBS-06 算例 `64 → 118 GiB`）；未配 `80%` `GOMEMLIMIT` 且跨区并发滚动易令两副本同陷 OOM，击穿 `W=2` 导致拒写。防线：稳态 RSS `≤ 55%`、设 `80% GOMEMLIMIT`、开停机快照并按单 AZ 串行滚动（[OBS-06](./06-tsdb-gorilla-internals.md)、[OBS-08](./08-distributed-tsdb-ha.md)）。
11. **⑪ 【示意】Thanos Compactor 重叠块触发 `halted=1` 停摆，扇出慢尾放大 `47.4x`** [[10]](https://thanos.io/tip/components/compact.md/)：边缘误开本地合并上传重叠块会令 Compactor 自保停机，S3 堆积数万碎块迫使单查跨 `64` 分片扇出，单分片 `1%` 慢尾可将根超时率推至 `47.44%`（约 `47.4x`）。防线：边缘锁固定 `2h` 块，监控 `compact_halted == 0`，控分片 `K ≤ 32`（[OBS-08](./08-distributed-tsdb-ha.md)）。
12. **⑫ 【公开事故】`2019-07-02` Cloudflare WAF 正则表达式灾难回溯占满 `100%` CPU 中断流量 `27 min`** [[26]](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/)：含 `.*(?:.*=.*)` 的规则未经灰度直推全球触发超线性（多项式级）回溯（该引擎同构风险亦常见于基于 PCRE 的日志解析管线），将全球边缘 CPU 占满 `100%` 达 `27 min`。防线：日志与网关清退回溯正则改用线性时间 RE2 配 `16 KiB` 截断，规则先走 `≤ 5%` 金丝雀单元（[OBS-10](./10-log-collection-schema.md)）。
13. **⑬ 【示意】ClickHouse 日志库微批直写突破 `300` Part 门限触发拒写断流** [[11]](https://clickhouse.com/docs/concepts/features/operations/insert/asyncinserts)：无攒批高频微写会令单分区活跃目录突破 `parts_to_throw_insert`（23.3 LTS 及以前默认 `300`，23.8 LTS 起默认 `3,000`）红线触发 `Too many parts` 拒写。防线：网关攒批 `1`–`5 s` 或开 `async_insert=1`，活跃 Part `> 150` 提前寻呼（[OBS-11](./11-columnar-log-engines.md)）。

### 4.4 组四：探针反噬崩溃、千万美元账单冲击与 AI/跨域盲区（案例 ⑭–⑱）

14. **⑭ 【示意】Linux 内核 `uretprobe` 挂载 Go 服务覆写 `2 KiB` 协程栈致宿主 `SIGSEGV` 崩溃** [[29]](https://docs.kernel.org/trace/uprobetracer.html)：内核 `uretprobe` 通过替换栈上返回地址注入 trampoline，遇 Go 协程自 `2 KiB` 动态扩栈搬迁时易因栈帧重定位不一致打崩在线服务。防线：对 Go 避免内核 `uretprobe`，改挂函数体内 `RET`（`0xc3`）指令 `uprobe` 并配 `5 s` `bpffs` 熔断开关（[OBS-04](./04-ebpf-zero-code-telemetry.md)）。
15. **⑮ 【示意】容器微服务同步直写 `stdout` 填满 `64 KiB` 管道，反向阻塞业务线程** [[30]](https://man7.org/linux/man-pages/man7/pipe.7.html)：异常高峰同步直写 `fd=1` 填满 Linux 默认 `64 KiB` 管道缓冲后，容器运行时消费抖动会阻塞工作线程 `write()` 系统调用。防线：换 `8192` 槽无锁异步队列，满 `80%` 丢低优日志避免阻塞业务（[OBS-10](./10-log-collection-schema.md)）。
16. **⑯ 【公开事故·媒体报道】`2023-05` 分析师据 Datadog 财报推算单一加密货币客户年支出约 `$6500 万`，媒体求证为 Coinbase `2021` 年费用** [[27]](https://newsletter.pragmaticengineer.com/p/datadogs-65myear-customer-mystery)：Datadog 2023Q1 财报电话会上 CFO 只说一家加密货币客户 2022Q1 的大额预付款项未再发生，`$65M` 是 JP Morgan 分析师据此推算；The Pragmatic Engineer 向该客户工程师求证，确认是 Coinbase `2021` 年的费用，凸显高基数自定义指标与未压缩日志缺乏配额治理时的成本放大效应。防线：多租户四级配额、清退 `90 d` 零查询指标与同 AZ 列式分层，把观测税率压回本书建议的 `4%–8%`（[OBS-20](./20-observability-finops.md)）。
17. **⑰ 【公开事故】`2024` Meta Llama 3 `16,384` 卡 H100 `54` 天 `419` 次中断，常规 `15 s` 指标难以捕捉微突发与慢卡** [[28]](https://arxiv.org/abs/2407.21783)：按 `54` 天 `419` 次意外中断推算，平均约每 `3.1 h` 中断一次，粗粒度 `15 s` `GPU-Util` 无法区分真实矩阵运算与 NCCL 屏障轮询，亦易漏采数十毫秒级功率阶跃与 PFC 暂停。防线：切 `100 ms` DCGM `SM_ACTIVE`/`TENSOR_ACTIVE`、RDMA 硬件计数与飞行记录仪快速摘除慢卡（[OBS-18](./18-gpu-rdma-hardware-telemetry.md)）。
18. **⑱ 【示意】前端 RUM 全开跨域 `traceparent` 却漏配网关 `OPTIONS` 预检导致页面请求被拦截** [[4]](https://www.w3.org/TR/trace-context/)：向跨域请求注入非简单头 `traceparent` 会触发浏览器 CORS `OPTIONS` 预检，未放行该请求头的网关返回 `403/405` 即阻断前端业务调用。防线：网关先行放通预检（缓存 `86400 s`），前端锁定自有 API 域名白名单（[OBS-13](./13-synthetic-rum-blackbox.md)）。

---

## 第 5 章 · 18 起故障案例四象限防御矩阵与架构解耦准则

### 5.1 「失明深度 × 生产反噬半径」四象限归档

将上述 `18` 起案例按「故障期失明与自锁深度」与「对生产业务或预算的反噬半径」投射至四象限（左上 `4 起`、右上 `5 起`、左下 `5 起`、右下 `4 起`）：

![按故障失明深度与生产反噬半径四象限归档 18 起故障案例](assets/21-observability-runbook-index/fig-08.svg)

- **右上（共因失明叠生产反噬，`5 起`：② ③ ④ ⑤ ⑱）**：监控掉进与生产相同的私有网/DNS 死点（② ③），或在监控降级期试图扩容约 `1200` 台实例压垮初始化服务（④）、缺变更对账 `45 min` 亏逾 `$4.6 亿`（⑤）、埋点跨域头阻断请求（⑱）。须靠异构带外平面与控制器缺数熔断治理。
- **左上（失明但业务未连坐，`4 起`：① ⑥ ⑦ ⑧）**：数据面仍转发，但状态页管理台依赖故障 S3 约 `2 h` 无法更新（①）、单机房断电（⑥）、空配置引发 `55%` 日志丢失（⑦）或 SaaS `27 h` 多区中断（⑧）令团队失去视野。须靠静态状态页、跨大区存储与边缘独立告警兜底。
- **右下（探针崩溃与账单冲击，`4 起`：⑭ ⑮ ⑯ ⑰）**：Go `uretprobe` 覆写 `2 KiB` 协程栈致崩（⑭）、同步日志填满 `64 KiB` 管道阻塞线程（⑮）、无配额累积 `$6500 万` 年账单（⑯）或 `15 s` 指标漏检慢卡（⑰）。须靠异步非阻塞契约、eBPF 门禁与 FinOps 配额收敛。
- **左下（引擎过载局部自保，`5 起`：⑨ ⑩ ⑪ ⑫ ⑬）**：高基数 OOM（⑨）、约 `1.84x` WAL 回放（⑩）、合并停摆（⑪）、正则回溯满核 `27 min`（⑫）与 ClickHouse `300` Part 拒写（⑬）。靠入口限流、`GOMEMLIMIT`、RE2 与微批缓冲即可消化。

### 5.2 从事后救火到架构解耦的四条设计准则

1. **带外异构零共享**：DMS 哨兵、黑盒探针、应急跳板与外部状态页避免与生产共用云区域、VPC、DNS、CNI 或 SSO。
2. **缺数静态保持（Fail-Static）**：扩缩容、切流与金丝雀控制器遇空向量、抓取率 `< 80%` 或样本不足时，冻结当前拓扑转人工确认。
3. **探针单向降级**：埋点、异步日志、eBPF 与 Agent 超限时只丢弃遥测自身（记 `dropped_total`），不得阻塞业务或搞崩宿主。
4. **基数与单价左移**：高维动态键在网关拦截分流至 Exemplar 或列式明细列；新增指标与规则定期接受 `30 d` 查询命中率对账。

---

## 第 6 章 · Runbook：可观测底座季度红蓝演练与全局健康度审计清单

每季度按以下五步闭环执行故障注入与账单对账，将可观测总支出稳压在基础设施成本 `< 8%`：

![把监控失明复盘转化为季度红蓝演练与 FinOps 门禁的五步闭环](assets/21-observability-runbook-index/fig-09.svg)

以下 `12` 条季度全局可观测性审计清单（与前 `20` 篇 `240` 项及 `OBS-22` `12` 项合计 `264` 项）用于季度巡检与混沌验收：

- [ ] **1. 拔网实测异构云 DMS 哨兵 `180 s` 反转寻呼**：防火墙阻断主集群出向 `Watchdog` 心跳。判据：异构云独立 ASN 哨兵 `≤ 180 s` 触发语音/短信 `P0` 寻呼，且全体错误率规则 `100%` 配 `up < 0.5` 与 `absent()` 防空向量（见 `OBS-05`）。
- [ ] **2. 断 SSO 演练破窗本地登录与 `60 s` 静态状态页**：模拟企业 SSO 返 `504` 及主云控制台断联。判据：硬件密钥登录 Grafana 本地破窗只读账户成功率 `= 100%`，蜂窝网推双 Anycast 静态公告全球可见 `≤ 60 s`（见 `OBS-05`）。
- [ ] **3. 审计扩缩容与切流器「缺数静态保持」熔断**：向预发 HPA 与调度器注入空向量及丢 `50%` 样本响应。判据：`100%` 冻结当前副本与权重（Fail-Static）并告警，盲扩或误切流控制器数为 `0`（见 `OBS-05`）。
- [ ] **4. 核验延迟直方图误差与多窗口燃烧率对齐**：扫描 P0/P1 延迟指标并跑 `arith.py burn_alert 99.9 30 14.4 60 5 100`。判据：`100%` 迁入 Native Histogram 或 `DDSketch`（误差 `≤ 1.0%`、`+Inf` `< 0.1%`），双窗 `14.4x/6x` 零 `irate`（见 `OBS-01/09`）。
- [ ] **5. 压测网关 `75%` 内存闸门与 `50 GiB` 本地 WAL 回放**：注入 `3x` 洪峰并断后端 `30 min`。判据：首置 `memory_limiter` + `80% GOMEMLIMIT` 达 `0` 次 `Exit 137`（越 `60%` 软限即回 `503` 反压），`50 GiB` 磁盘队列（不压缩）零丢数且回放锁 `≤ 2.5x`（见 `OBS-03`）。
- [ ] **6. 验收 eBPF/剖析 CPU 红线及 `5 s` 紧急卸载开关**：开 `bpf_stats_enabled=1` 抽检并触发 `bpffs` 熔断脚本。判据：协议 eBPF CPU `< 2.0%`（零 Go `uretprobe`、零 `pid -1` `libssl`），`99 Hz` 剖析 `< 1.0%`；下发后 `< 5 s` 清零程序且宿主零闪断（见 `OBS-04/14`）。
- [ ] **7. 巡检 TSDB 轮转比、回放余量与合并健康度**：查 `/api/v1/status/tsdb`、`cortex_ring_members` 与 `compact_halted`。判据：驻留/抓取比 `< 1.5x`，Ingester 稳态 RSS `≤ 55%` 单区串行滚动，`halted == 0` 且扇出分片 `K ≤ 32`（见 `OBS-06/07/08`）。
- [ ] **8. 核查异步日志非阻塞契约与列式压缩熔断**：审日志队列、正则引擎与 `system.parts`。判据：阻塞 `write(fd=1)` 为 `0`（`8192` 槽满 `80%` 丢 `DEBUG`），零 PCRE；列式压缩 `10x-20x`、活跃 Part `< 80`、Bloom 跳 `≥ 99.18%`，只读锁 `≤ 50 GiB`（见 `OBS-10/11`）。
- [ ] **9. 实战考核 `45 s` 四跳闭环与 `100%` Exemplar 召回**：预发注入锁竞争与 OOM 盲测。判据：点 P99 `Exemplar` 跳慢 Trace 命中率 `= 100%`（零 `404`），联动专属火焰图与持久化 K8s 事件 `≤ 45 s` 定界（见 `OBS-12/15`）。
- [ ] **10. 审计变更全覆盖、双生基线与效应量门禁**：核查 `change_events` 与 Kayenta 模板。判据：变更入库 `< 1 s`；金丝雀强制同秒同 AZ `Fresh Baseline`，仅当 `p < 0.01` 且 `|Cohen d| ≥ 0.20` 时回滚，满 `30 d` 旧开关清退 `100%`（见 `OBS-16`）。
- [ ] **11. 检验异构拨测多数派、CORS 白名单与万卡慢卡隔离**：复核拨测、RUM 与 GPU 集群记录。判据：异构网 `3-of-5` 拨测与周同比跌 `> 35%` 告警完好，跨域 `traceparent` 零外泄；万卡开 `100 ms` DCGM 遥测，慢卡按入障偏斜与 `Flight Recorder` `10 s` 内定位（见 `OBS-13/18/19`）。
- [ ] **12. 执行季度零查询清退与 FinOps ROI 对账**：联查 `30 d` 查询日志与全链路账单，跑 `arith.py obs_roi`。判据：回收 `60%` 以上废标后僵尸序列压至 `< 20%`，跨区裸流清零，观测总账单稳守基建总支出 `< 8%`（见 `OBS-20/22`）。

## 延伸阅读

- 📎 [OBS-00｜索引｜SRE-Observability：地图、篇目与阅读路径](./README.md)：回到全书五个技术世代演进总图与按线上症状定制的跳读路线。
- 📎 [OBS-22｜索引｜可观测性算术速查：七组公式、适用条件与复算脚本](./22-observability-arithmetic.md)：对排障与治理中用到的 `20` 个定量算子（`DDSketch` 桶数、RingBuf 幂次水位、Series Churn 内存、多窗燃烧率、尾采状态池、`Cohen's d` 与 FinOps ROI）使用 `tools/arith.py` 逐条复算。
- 📎 兄弟卷 [`SRE-System` SYS-21｜系统排障 Runbook 总表与系统级故障案例库](https://zyaochen.github.io/sre-system/21-system-runbook-index/) 与 [`SRE-Network` NET-21｜网络排障 Runbook 总表与公开网络事故案例库](https://zyaochen.github.io/sre-network/21-runbook-outage-index/)：当可观测信号完成定界并指向底层 Linux 调度/虚拟内存/NVMe 或 BGP/RoCEv2 转发丢包时无缝下钻。
- 📎 兄弟卷 [`SRE-RunBook`](https://zyaochen.github.io/sre-runbook/)：查阅 On-call 轮值升级、事故指挥官（IC）协同机制、无指责复盘文化与混沌工程组织规范。

## 参考文献

[1] Betsy Beyer et al. Site Reliability Engineering — Ch. 12: Effective Troubleshooting (2016) [https://sre.google/sre-book/effective-troubleshooting/](https://sre.google/sre-book/effective-troubleshooting/)

[2] Betsy Beyer et al. The Site Reliability Workbook — Ch. 5: Alerting on SLOs (2018) [https://sre.google/workbook/alerting-on-slos/](https://sre.google/workbook/alerting-on-slos/)

[3] Charles Masson et al. DDSketch: Quantile Sketch with Relative-Error Guarantees. PVLDB (2019) [https://www.vldb.org/pvldb/vol12/p2195-masson.pdf](https://www.vldb.org/pvldb/vol12/p2195-masson.pdf)

[4] W3C Recommendation. Trace Context Level 1 (`traceparent` & `tracestate`) (2021) [https://www.w3.org/TR/trace-context/](https://www.w3.org/TR/trace-context/)

[5] OpenTelemetry Authors. Memory Limiter Processor (`memorylimiterprocessor` README) [https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md](https://github.com/open-telemetry/opentelemetry-collector/blob/main/processor/memorylimiterprocessor/README.md)

[6] Linux Kernel Documentation. BPF Ring Buffer (`BPF_MAP_TYPE_RINGBUF`) Reference (2024) [https://docs.kernel.org/bpf/ringbuf.html](https://docs.kernel.org/bpf/ringbuf.html)

[7] Tuomas Pelkonen et al. Gorilla: Fast In-Memory Time Series Database. PVLDB (2015) [https://www.vldb.org/pvldb/vol8/p1816-teller.pdf](https://www.vldb.org/pvldb/vol8/p1816-teller.pdf)

[8] Prometheus Authors. HTTP API — TSDB Stats (`/api/v1/status/tsdb`) (2024) [https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats](https://prometheus.io/docs/prometheus/latest/querying/api/#tsdb-stats)

[9] Grafana Labs. Grafana Mimir configuration parameters [https://grafana.com/docs/mimir/latest/configure/configuration-parameters/](https://grafana.com/docs/mimir/latest/configure/configuration-parameters/)

[10] Thanos Authors. Compactor (Thanos documentation) [https://thanos.io/tip/components/compact.md/](https://thanos.io/tip/components/compact.md/)

[11] ClickHouse Inc. Asynchronous inserts (async_insert) [https://clickhouse.com/docs/concepts/features/operations/insert/asyncinserts](https://clickhouse.com/docs/concepts/features/operations/insert/asyncinserts)

[12] OpenTelemetry Authors. Tail Sampling Processor (`tailsamplingprocessor`) Guide (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/tailsamplingprocessor](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/tailsamplingprocessor)

[13] OpenMetrics Working Group. OpenMetrics 1.0 Specification — Exemplars (2022) [https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md](https://github.com/prometheus/OpenMetrics/blob/main/specification/OpenMetrics.md)

[14] Brendan Gregg. The Return of the Frame Pointers in Ubuntu 24.04 LTS (2024) [https://www.brendangregg.com/blog/2024-03-17/the-return-of-the-frame-pointers.html](https://www.brendangregg.com/blog/2024-03-17/the-return-of-the-frame-pointers.html)

[15] Jacob Cohen. A Power Primer (`Cohen's d`). Psychological Bulletin (1992) [https://doi.org/10.1037/0033-2909.112.1.155](https://doi.org/10.1037/0033-2909.112.1.155)

[16] NVIDIA Corporation. DCGM User Guide — Feature Overview [https://docs.nvidia.com/datacenter/dcgm/latest/user-guide/feature-overview.html](https://docs.nvidia.com/datacenter/dcgm/latest/user-guide/feature-overview.html)

[17] AWS. Summary of the Amazon S3 Disruption in `US-EAST-1` (2017) [https://aws.amazon.com/message/41926/](https://aws.amazon.com/message/41926/)

[18] AWS. Summary of the AWS Service Event in `US-EAST-1` (2021) [https://aws.amazon.com/message/12721/](https://aws.amazon.com/message/12721/)

[19] Santosh Janardhan. More Details About the October 4 Outage (Meta, 2021) [https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)

[20] Laura Nolan. Slack's Outage on January 4th 2021 (Slack Engineering, 2021) [https://slack.engineering/slacks-outage-on-january-4th-2021/](https://slack.engineering/slacks-outage-on-january-4th-2021/)

[21] U.S. SEC. In the Matter of Knight Capital Americas LLC (`34-70694`, 2013) [https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)

[22] Matthew Prince. Post Mortem on the Cloudflare Control Plane and Analytics Outage (2023) [https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/](https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/)

[23] Jamie Herre, Tom Walwyn, Christian Endres et al. Cloudflare incident on November 14, 2024, resulting in lost logs (2024-11-26) [https://blog.cloudflare.com/cloudflare-incident-on-november-14-2024-resulting-in-lost-logs/](https://blog.cloudflare.com/cloudflare-incident-on-november-14-2024-resulting-in-lost-logs/)

[24] Alexis Lê-Quôc. 2023-03-08 Incident: Infrastructure connectivity issue affecting multiple regions (Datadog, 2023) [https://www.datadoghq.com/blog/2023-03-08-multiregion-infrastructure-connectivity-issue/](https://www.datadoghq.com/blog/2023-03-08-multiregion-infrastructure-connectivity-issue/)

[25] GitLab Engineering. GitLab Observability — Mimir & Prometheus Runbooks (2024) [https://gitlab.com/gitlab-com/runbooks/-/blob/master/docs/mimir/getting-started.md](https://gitlab.com/gitlab-com/runbooks/-/blob/master/docs/mimir/getting-started.md)

[26] John Graham-Cumming. Details of the Cloudflare outage on July 2, 2019 (2019) [https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/)

[27] Gergely Orosz. Datadog's `$65M/year` Customer Mystery Solved (The Pragmatic Engineer, 2023) [https://newsletter.pragmaticengineer.com/p/datadogs-65myear-customer-mystery](https://newsletter.pragmaticengineer.com/p/datadogs-65myear-customer-mystery)

[28] Aaron Grattafiori, Abhimanyu Dubey et al. The Llama 3 Herd of Models (`arXiv:2407.21783`, 2024) [https://arxiv.org/abs/2407.21783](https://arxiv.org/abs/2407.21783)

[29] Linux Kernel Documentation. Uprobe-tracer: Uprobe-based Event Tracing (`uretprobe` Return Trampoline) (2024) [https://docs.kernel.org/trace/uprobetracer.html](https://docs.kernel.org/trace/uprobetracer.html)

[30] Michael Kerrisk. `pipe(7)` — Linux Manual Page (65,536-byte Default Pipe Capacity) (2024) [https://man7.org/linux/man-pages/man7/pipe.7.html](https://man7.org/linux/man-pages/man7/pipe.7.html)

[31] AWS. Summary of the Amazon Kinesis Event in the Northern Virginia (`US-EAST-1`) Region (2020) [https://aws.amazon.com/message/11201/](https://aws.amazon.com/message/11201/)

---

上一篇：[OBS-20｜AI 遥测与成本｜可观测性 FinOps 与价值治理：采集/跨区流量/存储全链路单价、零查询僵尸指标清退、动态降采样与 ROI 核算](./20-observability-finops.md) · [目录](./README.md) · 下一篇：[OBS-22｜索引｜可观测性算术速查：七组公式、适用条件与复算脚本](./22-observability-arithmetic.md)

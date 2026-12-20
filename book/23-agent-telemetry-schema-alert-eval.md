# OBS-23｜AI 遥测与成本｜面向 AI 与 Agent 消费的观测语义契约、Schema 漂移与告警信噪比评测

> 可观测数据过去只面向人类值班工程师设计：标签改名、单位从秒变成毫秒、或日志混入 98% 健康检查噪声，人眼都能对照代码与历史曲线补齐语义。当 AIOps 与 SRE Agent 成为遥测直接消费者后，无契约的字段漂移会在 PromQL 返回 HTTP 200 空向量并被误判为零故障，高噪声原始日志会塞满 128K 上下文窗导致注意力衰退与单次排障成本放大 46 倍，低精确率告警直连自动修复更会把误报转化为生产事故。本篇围绕 OpenTelemetry Semantic Conventions 与 `otel/weaver` Schema-as-Code、Schema 漂移失效模型、Collector 契约门禁与死信隔离、上下文窗信噪比预算、告警分组降噪与盈亏平衡红线，以及离线 RCA 置信下界评测，构建机器可消费的观测质量体系，并划定与下游防欺骗、多方仲裁及安全壳的边界。公开资料核对于 2026 年 12 月。

## 核心结论

- **人类能脑补的标签改名，会让 Agent 查询高概率静默返回假绿灯**：当排障查询依赖 $`k = 8`$ 个必填属性且单字段漂移率 $`p = 5\%`$ 时，失效率达 33.66%（SDK 升级期 $`p = 10\%`$ 飙至 56.95%）；PromQL 查询不存在标签仍返回 HTTP 200 空向量 [[8]](https://prometheus.io/docs/prometheus/latest/querying/basics/)，按 70% 静默空返回计，误判健康概率达 23.56%。接入 `otel/weaver` [[2]](https://github.com/open-telemetry/weaver) 与 Collector 兼容层压至 0.2% 后，失效率降至 1.59%（降 21.2 倍），见 `calc/23.py` Model 1。
- **原始噪声日志塞进 Agent 上下文窗，既摧毁推理又把排障费放大 46 倍**：5 分钟 P1 故障示意算例中，2,400 行原始日志占 115,200 Token，真正根因仅 36 条（1,440 Token，SNR 1.25% / -18.98 dB），6 步 ReAct 累计输入 700,200 Token、峰值占 128K 窗 92.6%，落入长上下文注意力衰退区 [[13]](https://arxiv.org/abs/2307.03172)。改用 SemConv 摘要压至 1,890 Token 后，SNR 升至 76.19%（+5.05 dB，增益 +24.03 dB、密度升 60.95 倍），总输入降至 20,340 Token（降 34.42 倍），叠有序键前缀缓存后单次费由 2.1276 降至 0.0463 美元（省 45.95 倍）。
- **低精确率告警直连自动修复产生负收益，写操作须受盈亏平衡红线约束**：30 天 60 起事故示意场景下，未分组阈值月发 2,400 次触发（627 重复 + 1,716 误报），事件精确率仅 2.38%，按 20% 误动率 × 1,500 美元直连 Agent 月损达 702,900 美元。经 SLO 燃烧率 [[12]](https://sre.google/workbook/alerting-on-slos/)、Alertmanager 分组抑制 [[9]](https://prometheus.io/docs/alerting/latest/configuration/) 与拓扑收敛压至 66 次（36.36x 压缩），精确率升至 84.85%（F1 88.89%）。按 $`P_{\min} = C_{\text{fp}} / (B_{\text{tp}} + C_{\text{fp}})`$（止损 800 美元），重启需 65.22%、回滚需 83.33%、跨区切流需 94.94%（禁全自动）。
- **小样本离线评测不能为写权限背书，须核验 Wilson 95% 置信下界与反泄露隔离**：20 起事故测得 17/20（85.00%）时，Wilson 95% 区间宽达 30.81 pp（[63.96%, 94.76%]） [[17]](https://doi.org/10.1080/01621459.1927.10502953)，下界远低于有状态 83.33% 红线。将 85% 误差压进 ±5 pp 需 196 起（±3 pp 需 545 起），证精确 85% 观测率的 Wilson 95% 下界 ≥ 80% 需 246 起（观测 90% 证下界 ≥ 85% 需 196 起）；混入 20%–40% RAG 泄露样本会虚增 7.20–14.40 pp。
- **本篇与 `OBS-19` 互补，并与 `SEC-24`、`SRE-32`、`CTL-23` 构成四层正交防线**：[OBS-19](./19-llm-inference-agent-tracing.md) 观测模型与 Agent 自身，本篇治理供 Agent 消费的观测数据与评测基线；不替代防投毒签名（`SEC-24`）、多方仲裁（`SRE-32`）与确定性安全壳（`CTL-23`）。

四维工程权衡落点：信号保真与口径靠 SemConv、UCUM [[19]](https://ucum.org/ucum) 与 `absent()` 消除静默假绿灯；采集背压与隔离靠 `routingconnector` 把违规遥测分流死信；高基数与存储引擎在契约层锁死枚举上限；信噪比与单位成本靠摘要、前缀缓存、告警降噪与红线同步压低 Token 费与误操作半径。

![人工排障能脑补字段改名，Agent 查询却会静默误判](assets/23-agent-telemetry-schema-alert-eval/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制与定量指标 | 首选核查工具 |
|---|---|---|---|
| 第 1 章 · 人机语义鸿沟与 Weaver | 为什么字段改名人工能看懂，Agent 却查出零故障？ | SemConv、Schema URL、`weaver registry check`、`absent()` | `weaver` CI 检查与语义字典 |
| 第 2 章 · Schema 漂移与上下文 SNR | 漂移失效率怎么算？原始日志为何烧爆 Token 窗？ | 失效率 33.66% → 1.59%、SNR 1.25% → 76.19%、45.95 倍省费 | `calc/23.py` M1/M2、Collector OTTL |
| 第 3 章 · 告警信噪比与盈亏平衡 | 精确率到多少才配给 Agent 开通自动写权限？ | 触发 2,400 → 66（36.36x）、$`P_{\min}`$ = 65.2%/83.3%/94.9% | `arith.py alert_breakeven`、Alertmanager |
| 第 4 章 · 离线 RCA 评测与准入红线 | 20 起事故测出 85% 准确率为何不能上线自动修复？ | Wilson 95% 下界 63.96%、最小样本 196–246 起、防泄露 | `arith.py eval_ci`、AIOpsLab/OpenRCA |
| 第 5–6 章 · 跨书分工与 12 项清单 | 观测层边界在哪？上线前按哪 12 项逐条验收？ | OBS-23/SEC-24/SRE-32/CTL-23 四层分工与 12 项 Runbook | 跨书联防检查表与值班命令 |

---

## 第 1 章 · 人机观测语义鸿沟：OpenTelemetry SemConv 与 Weaver Schema-as-Code

过去二十年里，监控看板、日志检索与链路追踪默认只面向人类值班工程师设计。人类拥有极强上下文容错力：标签改名、耗时从毫秒换成秒、错误码改为自由文本，值班人扫一眼相邻曲线或提交记录就能补全语义。当消费者切换为大模型驱动的 AIOps 或 SRE Agent 后，Agent 依赖 Tool Schema、动态生成的 PromQL/LogQL/SQL 与有限上下文窗进行多跳推理，上游任何未经声明的改名、换单位或高基数注入都会静默打断因果链。

### 1.1 为什么人工能读懂的监控数据会让 Agent 产生查询幻觉与空返回假绿灯

生产遥测面向 Agent 消费时暴露四类高频语义断层，它们通常不报 HTTP 500，反而以合法空结果诱导反向决策：

1. **PromQL 与时序引擎的「空向量静默成功」语义**：Prometheus 规范规定选择器未命中任何时间线属于合法执行，返回 `HTTP 200 OK` 与空结果 `result: []` [[8]](https://prometheus.io/docs/prometheus/latest/querying/basics/)。当业务把 `service_name` 改写为 `service` 时，Agent 查询错误率会拿到空向量；若模板外层套了 `or vector(0)`，Agent 读到的就是精确数值 0，进而误判该服务零错误。
2. **单位与量纲漂移引发的数量级错乱**：Prometheus 最佳实践要求使用国际基本单位（秒、字节）并在指标名后缀标明 [[10]](https://prometheus.io/docs/practices/naming/)，OpenTelemetry 采用 UCUM 编码单位字段（如 `s`、`ms`、`By`） [[19]](https://ucum.org/ucum)。若服务 B 误报 `ms` 却共用 `s` 指标名，缺量纲校验的 Agent 会把 250 ms 读作 250 秒并提议激进摘流。
3. **跨信号关联键命名碎片化**：完整根因定位需横穿指标、日志、链路与变更事件四套存储（见 [OBS-15](./15-exemplars-signal-correlation.md) 与 [OBS-16](./16-change-aware-triage.md)）。若指标用 `cluster`、日志用 `k8s_cluster`、链路用 `k8s.cluster.name`，Agent 跨工具传参极易臆造字段名导致后半程取证脱节。
4. **半结构化日志与错误分类缺失**：同一类数据库连接池耗尽，不同团队日志分别打印 `pool full`、`wait_queue_timeout` 或纯堆栈，缺少低基数 `error.type`，导致全文关键词检索漏报或误命中健康探针日志。

### 1.2 OpenTelemetry Semantic Conventions 与 Schema URL 版本演进机制

消除语义断层的工程基石，是把遥测字段从「随手命名的字符串」升级为「受版本约束、机器可验证的强类型契约」。OpenTelemetry Semantic Conventions（SemConv）定义了跨语言、跨信号统一的资源与事件命名空间 [[1]](https://opentelemetry.io/docs/specs/semconv/) [[22]](https://github.com/open-telemetry/semantic-conventions)：

- **统一拓扑与身份锚点**：`service.name`、`service.version`、`deployment.environment.name`、`k8s.cluster.name`、`k8s.namespace.name`、`cloud.availability_zone`。这组 Resource Attributes 在所有信号中必须字节级一致，作为 Agent 跨库关联的主键。
- **统一错误与协议分类**：`error.type`（低基数标准错误类别，严禁塞入完整异常文本）、`http.request.method`、`http.route`、`http.response.status_code`、`db.system.name`、`rpc.system.name`。
- **GenAI 与 Agent 自身遥测域**：`gen_ai.operation.name`、`gen_ai.request.model`、`gen_ai.usage.input_tokens` 等 [[7]](https://opentelemetry.io/docs/specs/semconv/gen-ai/)（详见 [OBS-19](./19-llm-inference-agent-tracing.md)）。

仅有静态规范仍不够，因为规范本身会演进。OpenTelemetry HTTP 语义约定从实验版迈向稳定版（v1.21+）时曾发生典型迁移 [[4]](https://opentelemetry.io/docs/specs/semconv/non-normative/http-migration/)：`http.method` 改为 `http.request.method`，`http.status_code` 改为 `http.response.status_code`，`net.peer.name` 改为 `server.address`，`http.server.duration`（ms）调整为 `http.server.request.duration`（s）。数百个微服务分批升级 SDK 的数月窗口内，线上必然并存新旧两套字段与单位。

OpenTelemetry 规范为此引入了 Telemetry Schema 与 Schema URL 机制 [[3]](https://opentelemetry.io/docs/specs/otel/schemas/)：每批导出的 Resource 与 Scope 数据都显式携带 `schema_url`（如 `https://opentelemetry.io/schemas/1.28.0`），指向一份机器可读 YAML 演进清单，记录相邻版本间的 `rename_attributes`、`rename_metrics` 等确定性转换规则。下游 Collector 网关据此把旧版本遥测实时折叠到 Agent 依赖的目标契约版本，无需全站服务一夜同步发版。

### 1.3 基于 `otel/weaver` 的 Schema-as-Code 静态与实时校验流水线

把规范写进 Wiki 注定失效。OpenTelemetry 社区的 `otel/weaver` 工具链将「Observability by Design」落实为代码级契约（Schema-as-Code） [[2]](https://github.com/open-telemetry/weaver)，把语义治理左移到 CI 与准生产阶段：

1. **自定义企业级 Registry 继承与扩展**：以官方 `semantic-conventions` 为基线依赖，用声明式 YAML 定义业务私有指标、Span 与日志，明确每个属性的 `requirement_level`、类型、枚举上限、UCUM 单位与稳定性级别。
2. **CI 静态策略校验（`weaver registry check`）**：配合 OPA Rego 策略在 PR 阶段拦截破坏性变更——删除 `stable` 级必填属性、修改已有指标单位、引入无界高基数标签（如 `user_id`、`order_id`）或破坏命名空间前缀。
3. **代码生成与实时流量验真（`generate` / `live-check`）**：直接从 Registry 生成各语言强类型埋点常量，杜绝手拼字符串错误；在预发环境中用 `weaver registry live-check` 挂载 OTLP 端口，对真实发出的 Traces/Metrics/Logs 逐条核对是否缺必填键或超枚举范围。

最小可落地的支付域契约 YAML 与 CI 门禁示例如下 [[2]](https://github.com/open-telemetry/weaver) [[3]](https://opentelemetry.io/docs/specs/otel/schemas/)：

```yaml
# registry/checkout_contract.yaml
groups:
  - id: registry.checkout.attributes
    type: attribute_group
    brief: "Checkout payment provider attribute definitions."
    attributes:
      - id: checkout.payment.provider
        brief: "Bounded payment gateway provider identifier."
        stability: stable
        type:
          members:
            - { id: stripe, value: "stripe", stability: stable }
            - { id: adyen, value: "adyen", stability: stable }
  - id: metric.checkout.order.duration
    type: metric
    metric_name: checkout.order.duration
    brief: "Duration of checkout order processing."
    stability: stable
    instrument: histogram
    unit: "s"   # UCUM 基本单位秒
    attributes:
      - { ref: checkout.payment.provider, requirement_level: required }
      - ref: error.type
        requirement_level:
          conditionally_required: "If checkout fails."
```

```bash
# PR 静态检查、生成语义字典（新版 Weaver 亦可用 registry generate 模板输出）与预发 OTLP 实时验真
weaver registry check --registry ./registry --baseline-registry ./baseline/v1.12 --policy ./policies/agent.rego
weaver registry resolve --registry ./registry --format json > ./artifacts/agent_semantic_catalog.json
weaver registry live-check --registry ./registry --input-source otlp --otlp-grpc-port 4317 --inactivity-timeout 30
```

将 `agent_semantic_catalog.json` 自动同步到排障 Agent 的工具元数据层后，Agent 不再靠参数记忆猜字段名，而是依据 CI 认证的活跃语义字典生成查询，从源头切断字段幻觉。

### 1.4 区分「真实零错误」与「指标断流」的查询契约

灰度发布或网络分区期间，下游查询层必须显式区分「无错误发生」与「遥测断联」。Agent 执行任何告警核查或根因查询时须落实双段契约：

1. **存在性前置断言（Presence Probe）**：读取错误率分子前先核查分母请求量或心跳序列是否在线。例如在 PromQL 中使用 `count(http_server_request_duration_seconds_count{service_name="checkout", k8s_cluster_name="prod-us1"})`（假设已开启 OTel Resource 属性提升至指标标签，或关联 `target_info`）或 `absent(...)` [[8]](https://prometheus.io/docs/prometheus/latest/querying/basics/)：分母大于零且错误序列为空才判零错误；分母自身返回空向量时立刻返回状态 `TELEMETRY_UNAVAILABLE_OR_DRIFTED`，严禁向推理层吐出数值 0。
2. **禁止在 Agent 查询模板中无条件拼接 `or vector(0)`**：看板用 `or vector(0)` 只是为了连线美观，在机器消费接口里它会把采集断流、网关丢包与 Schema 改名统统伪装成零故障。

---

## 第 2 章 · Schema 漂移定量失效模型、上下文窗信噪比与网关死信隔离

把语义治理推进到工程立项，必须算清两笔硬数字：第一，没有契约门禁时，多字段漂移以多快速度摧毁 Agent 查询可用率；第二，不做结构化摘要时，原始噪声日志如何填满推理窗口并把单次排障成本放大数十倍。

### 2.1 【示意】多维属性漂移的指数放大算术与静默假绿灯率

设一次排障查询需要同时命中 $`k`$ 个必填语义属性（如服务名、集群、环境、错误类型、路由、数据库类型、可用区与版本号）。在无自动化契约检查的发版流程中，若每个字段发生破坏性漂移的独立概率为 $`p`$，则全部 $`k`$ 个字段同时完好的存活概率为 $`S(k, p) = (1 - p)^k`$，至少一个字段断裂导致查询失效的概率为：

$$
P_{\text{fail}}(k, p) = 1 - (1 - p)^k
$$

设失效查询中有比例 $`\beta`$（Prometheus 与多数列式引擎中约 70%）不报语法错而是返回 HTTP 200 空向量，则单次排障落入静默假绿灯的概率为 $`P_{\text{silent}} = \beta \cdot P_{\text{fail}}(k, p)`$。若在连续 $`R`$ 次无门禁小发版中每字段漂移率为 $`p_r`$ 且未修复，累积断联概率放大为 $`1 - (1 - p_r)^{k R}`$。

调用 `calc/23.py` Model 1 与 `tools/arith.py schema_drift` 复算三组典型工况（无校验日常发版 $`p = 5\%`$、SDK 大版本迁移期 $`p = 10\%`$、接入 Weaver + Collector 转换层 $`p = 0.2\%`$，均取 $`\beta = 70\%`$）：

```bash
$ python3 tools/arith.py schema_drift 8 0.05 0.70
query fail 33.66%, silent false-green 23.56%, survival 66.34%
$ python3 tools/arith.py schema_drift 8 0.10 0.70
query fail 56.95%, silent false-green 39.87%, survival 43.05%
$ python3 tools/arith.py schema_drift 8 0.002 0.70
query fail 1.59%, silent false-green 1.11%, survival 98.41%
```

![必填字段达 8 个时，5% 漂移令查询失效率升至 33.7%](assets/23-agent-telemetry-schema-alert-eval/fig-02.svg)

对照图 2 与 `calc/23.py` Model 1 扫描结果，乘法效应清晰可见：

| 查询依赖必填字段数 $`k`$ | 无校验发版 ($`p = 5\%`$) 失效率 | 其中静默假绿灯 ($`\beta = 70\%`$) | SDK 升级期 ($`p = 10\%`$) 失效率 | Weaver + 转换层 ($`p = 0.2\%`$) 失效率 | 门禁降幅倍数 |
|---|---|---|---|---|---|
| $`k = 1`$（单字段过滤） | 5.00% | 3.50% | 10.00% | 0.20% | 25.0x |
| $`k = 3`$（基础黄金指标） | 14.26% | 9.98% | 27.10% | 0.60% | 23.8x |
| $`k = 5`$（服务+集群+错误） | 22.62% | 15.84% | 40.95% | 1.00% | 22.7x |
| $`k = 8`$（多维根因切片） | 33.66% | 23.56% | 56.95% | 1.59% | 21.2x |
| $`k = 12`$（跨四信号 4 跳联查） | 45.96% | 32.17% | 71.76% | 2.37% | 19.4x |

即使把单次发版的字段漂移率放宽至温和的 0.5%，缺乏持续校验时连续 10 次周发版后，依赖 8 个必填字段的查询累积断联概率仍会升至 $`1 - 0.995^{80} = 33.04\%`$（见 `calc/23.py` Model 1）。这就是许多 AIOps Agent 上线两月后准确率无声滑坡的根源：模型权重未变，微服务却在十余轮发布里改掉了标签与单位。

适用前提与失效边界：上述独立模型给出的是结构性下界。生产中公共 SDK 升级或 Helm 模板变更往往引起多字段正相关同步漂移，单次影响面更大；反之若查询网关具备别名回退表可缓释部分改名，但单位切换与语义重构仍无法靠别名表恢复。

### 2.2 OTel Collector 契约门禁与死信隔离架构

静态 CI 检查只覆盖新代码，线上永远存在闭源组件、老镜像与外部请求头注入的逃逸流量。因此必须在采集网关层（OTel Collector Gateway，见 [OBS-03](./03-collector-pipeline-backpressure.md)）部署第二道运行时防线：版本归一、OTTL 契约校验与违规死信隔离（Dead-Letter Isolation）。

![采集网关按版本分流，违规遥测进隔离队列不污染主库](assets/23-agent-telemetry-schema-alert-eval/fig-03.svg)

如图 3 所示，进入网关的 OTLP 遥测流经三步确定性处理：

1. **Schema URL 版本归一与兼容映射**：用 `transformprocessor` 的 OTTL 语句 [[5]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/transformprocessor) 将旧版 HTTP 属性 `http.method`、`net.peer.name` 补齐为 `http.request.method`、`server.address`，并把毫秒耗时按 0.001 归一为秒。
2. **必填键与基数边界断言**：校验三大主键（`service.name`、`k8s.cluster.name`、`deployment.environment.name`）非空，并检查 `error.type` 长度与空白字符（拦截带 UUID 的异常长文本污染标签，见 [OBS-07](./07-cardinality-explosion.md)），违规记录打标 `telemetry.contract.status = "invalid"`。
3. **基于 `routingconnector` 的主库/死信分流**：经 `routingconnector` [[6]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/connector/routingconnector) 将合规流量送主存储供 Agent 消费，违规流量旁路至限额死信存储（1% 留样，并经 `countconnector` 100% 计数为自定义指标 `otelcol_contract_violation_total`）并按服务派单。

```yaml
# otel-collector-contract-gate.yaml — 版本归一、OTTL 校验与死信分流
processors:
  memory_limiter: { check_interval: 1s, limit_percentage: 75, spike_limit_percentage: 20 }
  transform/contract:
    error_mode: ignore
    trace_statements:
      - context: span
        statements:
          - set(attributes["http.request.method"], attributes["http.method"]) where attributes["http.request.method"] == nil and attributes["http.method"] != nil
          - set(attributes["server.address"], attributes["net.peer.name"]) where attributes["server.address"] == nil and attributes["net.peer.name"] != nil
          - set(attributes["telemetry.contract.reason"], "error_type_unbounded") where attributes["error.type"] != nil and IsMatch(attributes["error.type"], ".*\\s.*|^.{65,}$")
      - context: resource
        statements:
          - set(attributes["telemetry.contract.status"], "valid")
          - set(attributes["telemetry.contract.status"], "invalid") where attributes["service.name"] == nil or attributes["k8s.cluster.name"] == nil or attributes["deployment.environment.name"] == nil
connectors:
  routing/gate:
    default_pipelines: [traces/main]
    table:
      - condition: resource.attributes["telemetry.contract.status"] == "invalid" or span.attributes["telemetry.contract.reason"] != nil
        pipelines: [traces/dlq]
service:
  pipelines:
    traces/ingest: { receivers: [otlp], processors: [memory_limiter, transform/contract], exporters: [routing/gate] }
    traces/main:   { receivers: [routing/gate], processors: [batch], exporters: [otlp/primary] }
    traces/dlq:    { receivers: [routing/gate], processors: [probabilistic_sampler/dlq_1pct, batch], exporters: [otlp/s3_dlq] }
```

### 2.3 【示意】上下文窗口信噪比与排障 Token 成本的 46 倍分化

即便字段 100% 合规，把面向人工 `grep` 的原始日志直接喂给 Agent 仍会引发第二重灾难：上下文窗口信噪比塌缩（Context Rot）与多步推理成本爆炸。Liu 等人在 TACL 2024 论文《Lost in the Middle》中基于多文档问答与键值检索任务实证指出 [[13]](https://arxiv.org/abs/2307.03172)，关键信息埋藏在长上下文无关文本中部而非首尾时，模型定位与利用准确率会显著衰退（呈 U 型位置曲线）。

按 `calc/23.py` Model 2 与 `tools/arith.py context_snr` 核算一次典型 5 分钟 P1 事故排障（示意定价：未缓存输入 3.00 美元/百万词、前缀缓存 0.30 美元/百万词、输出 15.00 美元/百万词）：

- **原始噪声日志直塞**：2,400 行原始日志 × 均值 48 Token/行 = 115,200 Token；其中真正承载故障因果的仅 36 条独立异常 × 40 Token = 1,440 Token。线性信噪比仅 $`1{,}440 / 115{,}200 = 1.25\%`$，按对数定义 $`\text{SNR}_{\text{dB}} = 10 \log_{10}(T_{\text{sig}} / (T_{\text{total}} - T_{\text{sig}}))`$ 为 -18.98 dB。
- **结构化 SemConv 摘要**：按 `service.name`、`error.type` 与异常指纹归并后保留全部 36 组故障信号与 9 组基线对照，共 45 条紧凑记录 × 42 Token = 1,890 Token。线性信噪比跃升至 $`1{,}440 / 1{,}890 = 76.19\%`$（+5.05 dB），净增益 +24.03 dB，单位 Token 信息密度提升 60.95 倍。
- **6 步 ReAct 排障循环的二次累积**：设 Agent 执行 $`S = 6`$ 步循环，每步输出 300 Token（共 1,800 输出 Token，输出费 0.0270 美元），且从第 2 步起每步相对上一步新增 600 上下文增量（含上步 300 输出与 300 工具观测返回；第 6 步峰值上下文为 $`T_0 + 5 \times 600 + 300`$）。因每步需重传前文，总输入 Token 为：

$$
T_{\text{in,total}}(T_0, S, T_{\text{step}}) = S \cdot T_0 + \frac{S(S - 1)}{2} T_{\text{step}}
$$

```bash
$ python3 tools/arith.py context_snr 115200 1440 1890 6 600
SNR 1.25% -> 76.19% (+24.03 dB), total input tokens 34.42x drop
```

![结构化摘要压减上下文 61 倍，单次排障省费 46 倍](assets/23-agent-telemetry-schema-alert-eval/fig-04.svg)

结合图 4 与 `calc/23.py` Model 2 对比三种供给形态（按月均 15,000 次告警初筛估算月度模型费）：

| 遥测供给形态 | 初始 Token | 有效信噪比 (SNR) | 128K 窗峰值 | 6 步总输入 Token | 单次排障费（美元） | 月预算（15,000 次） | 降费倍数 |
|---|---|---|---|---|---|---|---|
| 原始日志直塞（无缓存） | 115,200 | 1.25% (-18.98 dB) | 92.6% | 700,200 | 2.1276 | 31,914 美元 | 1.00x |
| SemConv 摘要（无缓存） | 1,890 | 76.19% (+5.05 dB) | 4.1% | 20,340 | 0.0880 | 1,320 美元 | 24.17x |
| SemConv 摘要 + 有序键缓存 | 1,890 | 76.19% (+5.05 dB) | 4.1% | 20,340（15,450 命中缓存） | 0.0463 | 695 美元 | 45.95x |

原始日志行流夹杂毫秒时间戳、随机 RequestID 与非确定性 JSON 键序，极易击穿 Prompt Prefix Cache；而结构化 SemConv 摘要把固定拓扑元数据与按 ASCII 字典序排列的聚合块前置，动态推理轮次追加尾部，使第 2 至第 6 步 76% 输入 Token 稳定命中前缀缓存，月费从 31,914 美元压至 695 美元。

### 2.4 面向 Agent 消费的摘要流水线工程规范

在遥测查询网关与 Agent Tool 之间应插入确定性 Telemetry Digestor（遥测摘要器），遵守四条硬规则：

1. **指纹折叠保留频次与时序边界**：按 `(service.name, error.type, exception.type, normalized_template_hash)` 聚合日志与错误 Span，仅输出计数 `count`、首末相对秒数、基线倍增比与 1 条脱敏样本，禁止展开全量重复堆栈。
2. **固定字典序输出保前缀缓存命中**：键名按 ASCII 升序序列化，组间按异常增幅降序排列，避免把随机请求 ID 或当前墙钟时间放进缓存前缀区。
3. **Exemplar 指针按需钻取**：每组摘要仅附带 2–3 个高价值 Exemplar `trace_id`（衔接 [OBS-15](./15-exemplars-signal-correlation.md)），Agent 锁定嫌疑服务后再调用 `fetch_trace_summary(trace_id)` 下钻单条慢错链路。
4. **硬性 Token 预算闸门**：单次工具返回锁死上限（如 2,500 Token），超限时按信息熵与变更相关性截断并在响应头显式写入 `truncated_groups` 与分页游标。

---

## 第 3 章 · 面向人机闭环的告警信噪比治理与自动处置盈亏平衡红线

遥测契约解决了「查得准」，下一个关口是「何时唤醒值班人或触发 Agent」。Google SRE 告警原则强调每条寻呼（Page）都须紧急、可执行且面向用户症状 [[11]](https://sre.google/sre-book/monitoring-distributed-systems/) [[20]](https://docs.google.com/document/d/199PqyG3UsyXlwieHaqbGiWVa8eMWi8zzAn0YfcApr8Q/edit)。当告警下游从会怀疑核实的人类变成自动执行写操作的 Agent 时，低信噪比告警会从值班疲劳升级为自动化故障放大器。

### 3.1 告警风暴中的「事件级精确率」与「告警级精确率」陷阱

评估告警质量常出现统计学混淆：把与真实故障时间重叠的全部告警条数计作真阳性（TP）。微服务级联故障中，底层数据库慢查询会让上游 12 个服务在 3 分钟内拉响 12 条独立告警。

以示意场景核算：设 30 天内线上发生 60 起真实生产事故，未分组静态阈值月发 2,400 次触发（日均 80 次），覆盖 57 起事故（漏报 FN = 3，召回率 95.00%），每起事故平均引发 12 条级联告警（共 684 条，含 57 条首报与 627 条重复风暴），外加 1,716 条无实质影响的抖动误报（FP）。按告警级精确率算：

$$
\text{Precision}_{\text{alert}} = \frac{684}{2{,}400} = 28.50\%, \qquad \text{F1}_{\text{alert}} = \frac{2 \times 0.2850 \times 0.9500}{0.2850 + 0.9500} = 43.85\%
$$

对值班人与自动触发 Agent 而言，这组数字极具误导性：627 条重复告警会并发唤醒 12 个 Agent 实例对同一故障下发冲突指令。真正决定调度质量的是事件级精确率（Incident-Trigger Precision）——独立有效故障触发数除以总唤醒次数：

$$
\text{Precision}_{\text{incident}} = \frac{57}{2{,}400} = 2.38\%, \qquad \text{F1}_{\text{incident}} = \frac{2 \times 0.02375 \times 0.9500}{0.02375 + 0.9500} = 4.63\%
$$

97.62% 的唤醒属于噪声或重复风暴。按单次响应消耗值班人 15 分钟计，2,343 次噪声每月白烧 585.8 个工程小时（超过 3.6 名全职 SRE 的整月工时）。

### 3.2 【示意】三阶段告警降噪核算：SLO 多窗口燃烧率、Alertmanager 分组抑制与拓扑收敛

压降告警风暴须沿三层结构提纯，避免盲目抬高阈值打穿召回率：

1. **SLO 多窗口燃烧率替代静态阈值**：依据《The Site Reliability Workbook》第 5 章多窗口多燃烧率设计 [[12]](https://sre.google/workbook/alerting-on-slos/)（推导见 [OBS-09](./09-promql-recording-burnrate.md)），以 `5m + 1h`（14.4x）与 `30m + 6h`（6x）双窗口与门过滤瞬时毛刺。
2. **Alertmanager 强语义分组与抑制**：依托统一 `k8s.cluster.name`、`service.name` 与拓扑域标签配置 `group_by` 与 `inhibit_rules` [[9]](https://prometheus.io/docs/alerting/latest/configuration/)——上游核心存储或可用区触发 `critical` 时，自动抑制下游微服务的连接超时派生风暴。
3. **语义契约门控与变更相关性收敛**：先滤除因 `otelcol_contract_violation_total` 飙升或采集断流引起的假阳性，再将同一 15 分钟发布窗关联到同一 `service.version` 变更的多条症状收敛为单一事件包（衔接 [OBS-16](./16-change-aware-triage.md)）。

![分层降噪压减月触发 36 倍，事件精确率升至 84.9%](assets/23-agent-telemetry-schema-alert-eval/fig-05.svg)

按 `calc/23.py` Model 3 核对四阶段收益（示意成本：人工噪声核查 30 美元/次、漏报延迟损失 2,500 美元/起、无保护 Agent 误报触发错误写动作概率 $`q_{\text{act}} = 20\%`$、单次误动作损失 1,500 美元、单起有效处置节省 800 美元）：

| 治理阶段 | 月触发数 | 压缩倍数 | TP / FN | 噪声（重复+FP） | 事件精确率 / 召回率 / F1 | 人工总成本（含漏报） | Agent 误动作损失/月 |
|---|---|---|---|---|---|---|---|
| 原始阈值风暴 | 2,400 | 1.00x | 57 / 3 | 2,343 | 2.38% / 95.00% / 4.63% | 77,790 美元 | 702,900 美元 |
| SLO 燃烧率 + 分组抑制 | 85 | 28.24x | 55 / 5 | 30 | 64.71% / 91.67% / 75.86% | 13,400 美元 | 9,000 美元 |
| 语义校验 + 拓扑收敛 | 66 | 36.36x | 56 / 4 | 10 | 84.85% / 93.33% / 88.89% | 10,300 美元 | 3,000 美元 |
| 叠加确定性安全壳 ($`q = 2\%`$) | 66 | 36.36x | 56 / 4 | 10 | 84.85% / 93.33% / 88.89% | 10,300 美元 | 300 美元 |

将原始阈值告警直连写权限 Agent，每月制造 702,900 美元误操作期望损失，比纯人工值班贵 9 倍；经 36.36 倍降噪将精确率推至 84.85% 后，再由确定性安全壳把误动率压低 10 倍，月期望损失降至 300 美元，才把月均误动作压至 0.2 次的可运维安全水准。

面向 Agent 消费的 Alertmanager 分组与抑制配置示意如下 [[9]](https://prometheus.io/docs/alerting/latest/configuration/)：

```yaml
# alertmanager-agent-ready.yaml — SemConv 故障域分组与断流/级联抑制
route:
  receiver: "sre-triage-agent-readonly"
  group_by: ["k8s_cluster_name", "service_name", "alert_domain"]
  group_wait: 30s
  group_interval: 5m
  repeat_interval: 2h
  routes:
    - matchers: [severity = "critical", telemetry_contract_valid = "true"]
      receiver: "sre-agent-and-oncall-dual"

inhibit_rules:
  # 契约漂移或采集断流时，抑制同服务一切派生业务告警
  - source_matchers: [alertname =~ "TelemetrySchemaDriftHigh|TelemetryIngestAbsent"]
    target_matchers: [severity =~ "warning|critical"]
    equal: ["k8s_cluster_name", "service_name"]
  # 数据层核心故障时，抑制同集群业务层依赖超时风暴
  - source_matchers: [alert_domain = "datastore", severity = "critical"]
    target_matchers: [alert_domain = "application", symptom_class = "dependency_timeout"]
    equal: ["k8s_cluster_name", "deployment_environment_name"]
```

### 3.3 自主写操作的闭式盈亏平衡精确率红线 $`P_{\min}`$

Agent 从只读诊断升级到自动执行写操作，无需主观拍板，直接由期望净收益不等式给出闭式判据：设在执行写动作的触发集合中，命中真实故障（概率 $`P`$）获得止损收益 $`B_{\text{tp}}`$，命中误报（概率 $`1 - P`$）造成错误变更损失 $`C_{\text{fp}}`$（真报与误报以同等策略触发该写动作），正收益充要条件为：

$$
P \cdot B_{\text{tp}} > (1 - P) \cdot C_{\text{fp}} \iff P > P_{\min} = \frac{C_{\text{fp}}}{B_{\text{tp}} + C_{\text{fp}}}
$$

调用 `tools/arith.py alert_breakeven` 复算三类运维写动作（单次止损收益 $`B_{\text{tp}} = 800`$ 美元）的最低精确率红线：

```bash
$ python3 tools/arith.py alert_breakeven 56 10 4 800 1500
P 84.85%, R 93.33%, F1 88.89%, autonomous break-even P_min 65.22%
$ python3 tools/arith.py alert_breakeven 56 10 4 800 4000
P 84.85%, R 93.33%, F1 88.89%, autonomous break-even P_min 83.33%
$ python3 tools/arith.py alert_breakeven 56 10 4 800 15000
P 84.85%, R 93.33%, F1 88.89%, autonomous break-even P_min 94.94%
```

![写操作误伤代价越高，自动处置最低精确率红线越陡](assets/23-agent-telemetry-schema-alert-eval/fig-06.svg)

对照图 6，不同写动作对应截然不同的精确率门槛，严禁一把开关全量放开。即便治理后精确率已达 84.85%：

- **无状态单实例隔离/重启**（$`P_{\min} = 65.22\%`$）：留有近 20 pp 裕度，满足自动执行经济前提。
- **有状态发布回滚与灰度切流**（$`P_{\min} = 83.33\%`$）：84.85% 仅贴线通过，发版稍有滑坡即跌破红线，须叠加置信下界验证与确定性护栏。
- **跨可用区容灾切换与主库提升**（$`P_{\min} = 94.94\%`$）：误切代价远高于止损收益，绝不允许全自动执行，必须锁死在「Agent 出预案 + 人类或多数派仲裁签字」模式。

---

## 第 4 章 · AIOps 与 RCA 离线评测体系：基准构造、样本量置信下界与反事实扰动

有了合规遥测与高精确率告警入口，最后一道关口是如何科学证明规则或 RCA Agent 真的跨过了红线。工业界高频踩坑在于「凭演示集拍板」——挑 15 到 20 起旧故障调 Prompt 到 85% 就上线自动修复，结果上线即酿次生事故。

### 4.1 公开基准的启示与生产落地鸿沟：AIOpsLab、OpenRCA 与 RCAEval

近两年开源的三套代表性评测基准揭示了 Agent 诊断的共性挑战，也划清了公开基准与企业私有评测集的鸿沟：

1. **AIOpsLab（动态云环境交互评测）** [[14]](https://arxiv.org/abs/2501.06706)：在真实 Kubernetes 集群中部署微服务并通过混沌注入实时产生多维遥测，经 Agent-Cloud-Interface（ACI）评测检测、定位、根因分析与修复闭环，证明了真实动态工具交互远难于静态文本问答。
2. **OpenRCA（大规模生产级多模态静态回放）** [[15]](https://openreview.net/forum?id=M4qNIzQYpd)：收录大型真实系统 335 起故障与逾 68 GB 原始指标、日志、链路数据，要求模型独立定位故障时间、组件与原因三元组。结果显示前沿模型在海量原始噪声面前的一跳准确率远低于演示预期，印证了本文第 2 章语义契约与摘要器的必要性。
3. **RCAEval（多系统微基准与故障分类评测）** [[16]](https://arxiv.org/abs/2412.17015)：涵盖 Online Boutique、Sock Shop 与 Train Ticket 三套基准、逾 700 组故障注入轨迹，用于横向对比统计法、因果图与大模型 Top-k 定位能力。EuroSys '24 云事件 LLM RCA 研究 [[21]](https://doi.org/10.1145/3627703.3629553) 也验证了结构化领域上下文的决定性影响。

公开基准适合校验框架选型，但绝不能充当生产上线放行证：公开基准的拓扑规模、自定义 SemConv 字典与脏数据分布均不同于自家集群。每个团队都必须基于脱敏历史事故快照构建版本化、不可变的私有离线回放集。

### 4.2 【示意】为什么测 20 起事故的 85% 准确率不能放行自动修复

设离线回放 $`n`$ 起历史事故命中 $`k`$ 起，点估计 $`\hat{p} = k / n`$。中小样本或比例偏高时，传统正态近似区间覆盖率失真，统计学界推荐采用 Wilson 评分区间（Wilson Score Interval） [[17]](https://doi.org/10.1080/01621459.1927.10502953) [[18]](https://doi.org/10.1214/ss/1009213286)：

$$
\text{CI}_{\text{Wilson}} = \frac{\hat{p} + \frac{z^2}{2n} \pm z\sqrt{\frac{\hat{p}(1-\hat{p})}{n} + \frac{z^2}{4n^2}}}{1 + \frac{z^2}{n}}
$$

95% 置信度取 $`z = 1.959964`$。调用 `calc/23.py` Model 4 与 `tools/arith.py eval_ci` 复算观测命中率约 85% 时样本数从 20 增至 400 的下界收敛过程：

```bash
$ python3 tools/arith.py eval_ci 17 20 0.05
est 85.00%, Wilson 95% CI [63.96%, 94.76%] (width 30.81 pp), Wald min n=196
$ python3 tools/arith.py eval_ci 85 100 0.05
est 85.00%, Wilson 95% CI [76.72%, 90.69%] (width 13.98 pp), Wald min n=196
$ python3 tools/arith.py eval_ci 170 200 0.05
est 85.00%, Wilson 95% CI [79.39%, 89.29%] (width 9.89 pp), Wald min n=196
$ python3 tools/arith.py eval_ci 340 400 0.05
est 85.00%, Wilson 95% CI [81.17%, 88.17%] (width 7.00 pp), Wald min n=196
```

![仅测 20 起事故时，85% 准确率的真实下界低至 64.0%](assets/23-agent-telemetry-schema-alert-eval/fig-07.svg)

| 回放样本数 $`n`$ | 命中数 $`k`$（点估计） | Wilson 95% 下界 | Wilson 95% 上界 | 区间宽度 (pp) | 准入判断（对照 $`P_{\min}`$ 与 80% 基线） |
|---|---|---|---|---|---|
| 20 起 | 17 (85.00%) | 63.96% | 94.76% | 30.81 | 严禁（连无状态重启 65.22% 红线都未站稳） |
| 50 起 | 43 (86.00%) | 73.81% | 93.05% | 19.24 | 仅可放行低危只读或无状态重启（下界 > 65.22%） |
| 100 起 | 85 (85.00%) | 76.72% | 90.69% | 13.98 | 仍未证明真实下界达到 80% |
| 200 起 | 170 (85.00%) | 79.39% | 89.29% | 9.89 | 达 ±5 pp 精度（Wald 理论最小样本 196 起） |
| 400 起 | 340 (85.00%) | 81.17% | 88.17% | 7.00 | 证明下界稳定过 80%（Wilson 精确临界点 246 起） |

按 `calc/23.py` Model 4 反算：将 85% 估计半宽压至 ±5 pp 需 196 起（±3 pp 需 545 起）；若要证明观测 85.00% 的 Wilson 95% 下界不低于 80% 至少需 246 起（观测 90.00% 证下界不低于 85% 需 196 起）。准入审批必须拿 Wilson 95% 置信下界而非点估计去比较 $`P_{\min}`$；若年度真实事故不足 200 起，应通过受控混沌演练（参考 AIOpsLab [[14]](https://arxiv.org/abs/2501.06706)）扩充轨迹并分层报告真假样本得分。

### 4.3 离线评测防作弊与反事实扰动设计

样本量达标后，仍须内置两类防污染与抗脆性机制：

1. **严防数据泄露与时间穿越**：
   - **知识库时间隔离**：若历史复盘已被写进 Agent RAG 向量库或少样本示例，模型只是在背答案。按 `calc/23.py` Model 4 示意核算：设真实未见故障准确率 62.00%、泄露记忆样本 98.00%，混入 20% 泄露样本即把表观分抬高至 69.20%（+7.20 pp 幻觉），混入 40% 飙至 76.40%（+14.40 pp 幻觉）。必须按时间戳硬切分，只用 $`t < T_0`$ 的复盘建库，用 $`t \ge T_0`$ 的新事故盲测。
   - **遥测窗口硬截断**：每起回放把指标、日志、链路与变更事件截断在「故障触发后 +5 分钟」，清除事后回滚日志、人工工单注释与修复提交，杜绝偷看未来。
2. **三类反事实扰动压力测试**：
   - **A 类（Schema 漂移扰动）**：随机将 10% 案例的一个 SemConv 属性改名或置空，检验 Agent 能否靠 `absent()` 正确降级为 `UNKNOWN / ESCALATE_TO_HUMAN`，而非臆造根因。
   - **B 类（背景噪声注入）**：在故障窗额外注入 5 倍健康告警与无关慢日志，检验摘要器与 Agent 是否发生注意力偏移。
   - **C 类（无故障负样本测试）**：构造类似故障形态但无 SLO 违约的业务高峰与计划压测负样本，专门度量假阳性率（FPR）。

### 4.4 「无基线评测不准接入自动修复」的五项发布准入红线

任何告警规则或排障 Agent 申请线上写权限前，须同时过关五项硬红线：

1. **至少 14 天影子只读运行期**：生产流量下跑通触发、取证与建议，写接口锁死 `DRY_RUN_ONLY`，逐条对账与值班人最终处置的一致率。
2. **置信下界过线**：在至少 200 起无泄露样本上，事件精确率的 Wilson 95% 下界严格大于 $`P_{\min}`$，P1 召回率 ≥ 90%。
3. **反事实退化受控**：5 倍噪声下 Top-1 降幅 ≤ 5 pp；必填键缺失时安全拒答转人工率 100%。
4. **Schema 漂移自动降级**：`otelcol_contract_violation_total` 占比连续 3 分钟 > 1% 或核心指标断流时，30 秒内自动降为只读。
5. **变更强制重评**：模型、Prompt、RAG 或 SemConv 升级均视同代码发布，须重跑全量评测与反事实套件无回归。

---

## 第 5 章 · 跨书架构衔接：观测语义契约与防欺骗、多方仲裁及安全壳的四层分工

可观测层做得再扎实，也只回答了一个前提：送进 Agent 大脑的信号是否语义规范、低噪保真且经过统计评测。在生产自主运维闭环中，单靠 `OBS-23` 挡不住恶意请求在日志里夹带提示注入、单模型概率幻觉或推理网关故障期超时，因此本系列将「感知 → 验真 → 决策 → 执行」切分为四层正交防线。

### 5.1 为什么单靠观测层挡不住恶意投毒、幻觉共识与控制越界

![观测规范、防欺骗、仲裁与安全壳构成四层分工边界](assets/23-agent-telemetry-schema-alert-eval/fig-08.svg)

对照图 8 自顶向下的穿透路径，本篇的能力边界十分清晰：

- **观测契约防不住「格式合法但内容带毒」的恶意文本**：一条 HTTP `User-Agent` 完全符合 UTF-8 类型与长度约束，顺利通过 `weaver` 与 OTTL 校验进入摘要，却可能携带间接提示注入企图诱导 Agent 调用高危写工具。拦截投毒需要密码学来源签名与跨 Agent 污点隔离，归属安全层职责。
- **高信噪比摘要防不住「单模型概率性幻觉」**：即便上下文信噪比达 76.19%、告警精确率达 84.85%，单个模型在边缘分布上仍可能做出逻辑自洽却完全错误的归因。消除单点推理盲区需要多 Agent 独立投票仲裁与人机主权交接，归属 SRE 治理层职责。
- **离线评测下界防不住「分布外（OOD）越界动作」**：历史评测集永远覆盖不到明天首次出现的新型级联故障。当 Agent 输出越界控制量或推理网关超时失联时，必须由零 LLM 依赖的确定性安全壳在毫秒级硬截断接管，归属运行时控制层职责。

### 5.2 四层端到端职责矩阵与接口契约

| 层级与对应篇目 | 核心职责与防线 | 消费的上游输入 | 向下游交付的硬契约 |
|---|---|---|---|
| 观测语义与评测层（本篇 `OBS-23`） | SemConv/Weaver 校验、Collector 死信隔离、摘要 SNR、告警降噪与置信下界评测 | 业务 SDK/eBPF OTLP 流量、历史事故快照 | 合规语义字典、定额高 SNR 摘要包、带契约健康态的聚合事件、离线评测下界报告 |
| 证据签名与防污点层（[`SEC-24`](https://zyaochen.github.io/sre-security/24-multi-agent-zero-trust-provenance/)） | 遥测密码学签名凭证、来源验真、跨 Agent 污点隔离与抗注入降权 | `OBS-23` 输出的合规遥测与摘要包 | 附带完整性签名与信任等级标签（Trusted Telemetry vs Untrusted Payload）的证据链 |
| 多方仲裁与主权交接层（[`SRE-32`](https://zyaochen.github.io/sre-runbook/32-multi-agent-arbitration-autonomy/)） | 多 Agent 独立推理、拜占庭投票、分歧升级与人机主权一键交接 | `SEC-24` 验真证据包与 `OBS-23` 精度基线 | 经多数派共识或人工签字确认的候选变更意图（Action Proposal） |
| 确定性安全壳执行层（[`CTL-23`](https://zyaochen.github.io/sre-control/23-probabilistic-agent-simplex-control/)） | Simplex 安全壳、离散控制障碍函数（DCBF）截断与零 LLM 确定性接管 | `SRE-32` 候选动作与实时物理遥测 | 受爆炸半径与速率硬约束的执行指令，或超时/越界时的零模型静态回退 |

本卷内部的边界同样明确：

- **与 [OBS-19](./19-llm-inference-agent-tracing.md) 的互补**：`OBS-19` 把大模型推理引擎与 Agent 当作「被监控对象」（Observability for AI），解决 `TTFT`/`TPOT`、Goodput、KV Cache 显存与死循环熔断；本篇把全站观测数据改造为「AI 与 Agent 可靠消费的机器接口」（Observability for AI Consumers），解决契约、信噪比与评测基线。
- **与 [OBS-20](./20-observability-finops.md) 的衔接**：`OBS-20` 治理采集、跨区网络与存储基础设施单价；本篇把 FinOps 延伸到 AI 消费侧 Token 成本，用结构化摘要与前缀缓存同步压缩 34 倍输入 Token 与 46 倍排障模型费。

---

## 第 6 章 · 工程与值班 Runbook 清单（12 项）

按「契约左移 → 网关隔离 → 上下文预算 → 告警降噪 → 评测准入 → 联动熔断」逐条核验：

- [ ] **1. 建立版本化 SemConv Registry 并接入 PR 阻断**：将 `weaver registry check --baseline-registry <prev_tag>` 设为必过 CI 检查。判据：删必填键、改 UCUM 单位或新增无界高基数标签的 PR 100% 阻断。
- [ ] **2. 预发运行 `weaver registry live-check` 实时验真**：接收 OTLP 流量回放核心用例。判据：`service.name`、`k8s.cluster.name`、`deployment.environment.name` 缺失率 0%，耗时统一为 `s`。
- [ ] **3. 向 Agent 同步只读语义字典替代手写 Prompt**：发版执行 `weaver registry resolve --format json` 注入工具元数据。判据：Agent 生成的 PromQL/SQL 100% 过白名单 AST 校验，未注册标签前置拦截。
- [ ] **4. 在 Collector 网关部署版本归一与死信隔离路由**：上线第 2.2 节 `transform/contract` 与 `routing/gate`。判据：违规遥测 100% 进死信存储不入主库，`otelcol_contract_violation_total` > 0.5% 在 5 分钟内派单。
- [ ] **5. 治理 PromQL 空结果率并强制存在性断言**：移除无条件 `or vector(0)`，增加分母 `count(...) > 0` 或 `absent(...)`。判据：分母缺失 100% 返回 `TELEMETRY_UNAVAILABLE_OR_DRIFTED`，空结果率突变 > 5% 自动巡检。
- [ ] **6. 强制摘要器按 ASCII 字典序输出并锁定 Token 上限**：按 `(service.name, error.type, template_hash)` 归并并升序序列化键名。判据：单次工具返回 ≤ 2,500 Token，6 步占 128K 窗 ≤ 10%，前缀缓存命中率 ≥ 70%。
- [ ] **7. 启用 Exemplar 渐进式下钻替代全量日志拉取**：默认只开放聚合摘要与 Top-3 Exemplar `trace_id`（见 [OBS-15](./15-exemplars-signal-correlation.md)）。判据：P1 排障 SNR ≥ 50%，6 步平均模型费 ≤ 0.10 美元。
- [ ] **8. 按事件级精确率重算全站告警并上线 Alertmanager 分组抑制**：去重重算 30 天事件级 P/R/F1，部署第 3.2 节 `group_by`（`group_wait: 30s`）与 `inhibit_rules`。判据：风暴压缩比 ≥ 10x，事件级精确率 ≥ 80%、P1 召回率 ≥ 90%。
- [ ] **9. 按爆炸半径逐项核定盈亏平衡红线 $`P_{\min}`$**：核定每类写动作止损收益 $`B_{\text{tp}}`$ 与误伤代价 $`C_{\text{fp}}`$，用 `tools/arith.py alert_breakeven` 算出 $`P_{\min}`$。判据：高危跨区切流（$`P_{\min} > 90\%`$）硬编码禁全自动。
- [ ] **10. 构造无泄露离线评测集并校验 Wilson 95% 下界**：故障触发 +5 分钟硬截断且与 RAG 时间隔离，用 `tools/arith.py eval_ci` 验算。判据：独立样本 ≥ 200 起，Wilson 95% 下界严格大于 $`P_{\min}`$。
- [ ] **11. 执行三类反事实扰动回归测试**：变更模型、Prompt 或 SemConv 前重跑 10% 缺键、5 倍噪声与无故障负样本三套测试。判据：噪声下 Top-1 降幅 ≤ 5 pp，缺键安全拒答率 100%，负样本误动率 0%。
- [ ] **12. 打通契约漂移降级联动与四层联防演练**：订阅 `TelemetrySchemaDriftHigh` 与 `TelemetryIngestAbsent`，季度联演本篇与 `SEC-24`、`SRE-32`、`CTL-23` 接管。判据：违规连续 3 分钟 > 1% 时 30 秒内降为只读，模拟投毒与越界 100% 拦截。

---

## 延伸阅读

- [OBS-03｜信号与采集｜采集网关流水线与背压控制](./03-collector-pipeline-backpressure.md)：网关部署 `transform` 与 `routingconnector` 时的内存上限与背压控制。
- [OBS-07｜时序与高基数｜高基数内存爆炸与限流保护机制](./07-cardinality-explosion.md)：高基数标签破坏 TSDB 倒排索引的底层机制，与本篇 `error.type` 门禁互补。
- [OBS-09｜时序与高基数｜时序查询算术与慢查询治理](./09-promql-recording-burnrate.md)：多窗口多燃烧率告警推导与复位时间核算。
- [OBS-15｜持续剖析与关联｜多维信号一跳完整链路](./15-exemplars-signal-correlation.md)：摘要器渐进式下钻依赖的 Exemplar 绑定原理。
- [OBS-16｜持续剖析与关联｜变更感知与自动定界工程](./16-change-aware-triage.md)：利用变更事件与拓扑依赖收敛级联告警。
- [OBS-19｜AI 遥测与成本｜大模型推理与 Agent 链路可观测](./19-llm-inference-agent-tracing.md)：观测大模型与 Agent 自身推理时延与调用树，与本篇互为镜像。
- [OBS-20｜AI 遥测与成本｜可观测性 FinOps 与价值治理](./20-observability-finops.md)：观测平台存储与跨区成本治理，衔接本篇 Agent Token 预算。
- 跨书 Agent 运维四层防线：遥测签名与抗注入见 [`SEC-24`](https://zyaochen.github.io/sre-security/24-multi-agent-zero-trust-provenance/)，多 Agent 仲裁与人机主权交接见 [`SRE-32`](https://zyaochen.github.io/sre-runbook/32-multi-agent-arbitration-autonomy/)，确定性边界截断与零模型接管见 [`CTL-23`](https://zyaochen.github.io/sre-control/23-probabilistic-agent-simplex-control/)。

## 参考文献

[1] OpenTelemetry Authors. OpenTelemetry Semantic Conventions Overview (2025) [https://opentelemetry.io/docs/specs/semconv/](https://opentelemetry.io/docs/specs/semconv/)

[2] OpenTelemetry Authors. OpenTelemetry Weaver — Observability by Design & Schema-as-Code Registry Tool (GitHub, 2025) [https://github.com/open-telemetry/weaver](https://github.com/open-telemetry/weaver)

[3] OpenTelemetry Authors. OpenTelemetry Specification — Telemetry Schemas & Schema URL (2025) [https://opentelemetry.io/docs/specs/otel/schemas/](https://opentelemetry.io/docs/specs/otel/schemas/)

[4] OpenTelemetry Authors. Semantic Conventions Non-Normative HTTP Migration Guide (2024) [https://opentelemetry.io/docs/specs/semconv/non-normative/http-migration/](https://opentelemetry.io/docs/specs/semconv/non-normative/http-migration/)

[5] OpenTelemetry Collector Contrib Authors. Transform Processor & OTTL Documentation (GitHub, 2025) [https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/transformprocessor](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/transformprocessor)

[6] OpenTelemetry Collector Contrib Authors. Routing Connector Documentation (GitHub, 2025) [https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/connector/routingconnector](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/connector/routingconnector)

[7] OpenTelemetry Authors. Semantic Conventions for Generative AI Systems (2026) [https://opentelemetry.io/docs/specs/semconv/gen-ai/](https://opentelemetry.io/docs/specs/semconv/gen-ai/)

[8] Prometheus Authors. Querying Prometheus: Basics & Instant Vector Selectors (2025) [https://prometheus.io/docs/prometheus/latest/querying/basics/](https://prometheus.io/docs/prometheus/latest/querying/basics/)

[9] Prometheus Authors. Alertmanager Configuration: Routing, Grouping & Inhibition Rules (2025) [https://prometheus.io/docs/alerting/latest/configuration/](https://prometheus.io/docs/alerting/latest/configuration/)

[10] Prometheus Authors. Metric and Label Naming Best Practices (2025) [https://prometheus.io/docs/practices/naming/](https://prometheus.io/docs/practices/naming/)

[11] Betsy Beyer, Chris Jones, Jennifer Petoff & Niall Richard Murphy. Site Reliability Engineering — Ch. 6 Monitoring Distributed Systems (O'Reilly, 2016) [https://sre.google/sre-book/monitoring-distributed-systems/](https://sre.google/sre-book/monitoring-distributed-systems/)

[12] Betsy Beyer, Niall Richard Murphy, David K. Rensin, Kent Kawahara & Stephen Thorne. The Site Reliability Workbook — Ch. 5 Alerting on SLOs (O'Reilly, 2018) [https://sre.google/workbook/alerting-on-slos/](https://sre.google/workbook/alerting-on-slos/)

[13] Nelson F. Liu et al. Lost in the Middle: How Language Models Use Long Contexts. Transactions of the Association for Computational Linguistics (TACL), Vol. 12 (2024) [https://arxiv.org/abs/2307.03172](https://arxiv.org/abs/2307.03172)

[14] Yinfang Chen et al. AIOpsLab: A Holistic Framework to Evaluate AI Agents for Enabling Autonomous Clouds. arXiv:2501.06706 (2025) [https://arxiv.org/abs/2501.06706](https://arxiv.org/abs/2501.06706)

[15] Junjielong Xu et al. OpenRCA: Can Large Language Models Locate the Root Cause of Software Failures? ICLR '25 (2025) [https://openreview.net/forum?id=M4qNIzQYpd](https://openreview.net/forum?id=M4qNIzQYpd)

[16] Luan Pham et al. RCAEval: A Benchmark for Root Cause Analysis of Microservice Systems with Telemetry Data. WWW '25 Companion / arXiv:2412.17015 (2025) [https://arxiv.org/abs/2412.17015](https://arxiv.org/abs/2412.17015)

[17] Edwin B. Wilson. Probable Inference, the Law of Succession, and Statistical Inference. Journal of the American Statistical Association, 22(158), 209–212 (1927) [https://doi.org/10.1080/01621459.1927.10502953](https://doi.org/10.1080/01621459.1927.10502953)

[18] Lawrence D. Brown, T. Tony Cai & Anirban DasGupta. Interval Estimation for a Binomial Proportion. Statistical Science, 16(2), 101–133 (2001) [https://doi.org/10.1214/ss/1009213286](https://doi.org/10.1214/ss/1009213286)

[19] Regenstrief Institute. The Unified Code for Units of Measure (UCUM) Specification [https://ucum.org/ucum](https://ucum.org/ucum)

[20] Rob Ewaschuk. My Philosophy on Alerting (Google SRE / Prometheus Alerting Principles, 2013) [https://docs.google.com/document/d/199PqyG3UsyXlwieHaqbGiWVa8eMWi8zzAn0YfcApr8Q/edit](https://docs.google.com/document/d/199PqyG3UsyXlwieHaqbGiWVa8eMWi8zzAn0YfcApr8Q/edit)

[21] Yinfang Chen et al. Automatic Root Cause Analysis via Large Language Models for Cloud Incidents. EuroSys '24 (2024) [https://doi.org/10.1145/3627703.3629553](https://doi.org/10.1145/3627703.3629553)

[22] OpenTelemetry Authors. OpenTelemetry Semantic Conventions Registry Repository (GitHub, 2025) [https://github.com/open-telemetry/semantic-conventions](https://github.com/open-telemetry/semantic-conventions)

---

上一篇：[OBS-20｜AI 遥测与成本｜可观测性 FinOps 与价值治理：采集/跨区流量/存储全链路单价、零查询僵尸指标清退、动态降采样与 ROI 核算](./20-observability-finops.md) · [目录](./README.md) · 下一篇：[OBS-21｜索引｜可观测性排障 Runbook 总表与监控故障案例库](./21-observability-runbook-index.md)

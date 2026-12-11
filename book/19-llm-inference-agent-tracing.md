# OBS-19｜AI 遥测与成本｜大模型推理与 Agent 链路可观测：流式 TTFT/TPOT 口径、KV Cache 命中遥测、GenAI 语义约定与长链路成本归因

> **一句话**：大模型流式服务与多步 Agent 击穿了传统微服务「一次 HTTP 请求 = 一个耗时标量」的观测公理——三条总耗时同为 `3950.0 ms` 且返回 `200 OK` 的 SSE 流，内部可能是 `350 ms` 首字加 `50.89 tok/s` 的丝滑生成，也可能是 `3800 ms` 白屏冻结（`2.78 tok/s`）或抢占重算引发的 `90 ms/tok` 吐字顿挫；而进入编排层后，一次静默返回 `HTTP 200` 软错误的工具调用足以驱动 ReAct 循环连滚 `40` 步、吞噬 `4.80M` 输入 Token，在网关超时前扣走 `50.40` 美元账单。
>
> 🎯 **这篇文档解决什么问题**：线上大模型网关 `http.server.request.duration` 均值与 `200 OK` 成功率全绿，用户却密集投诉「对话框白屏转圈」或「吐字一卡一顿」；vLLM / SGLang 算力远未打满，Decode 尾延迟却在显存占用越过 `85%` 后一路攀升、到 `99%` 时达到 `80%` 水位的 `6` 倍以上（示意曲线）；接入 Agent 工作流后，若全开 Prompt 明文采集会在 `100 calls/s` 下制造 `283.12 GB/day` 隐私合规灾难并撑爆 Collector 内存，全关又在偶发单轮烧穿 `50` 美元时查不出哪一步陷入死循环。本篇基于 OpenTelemetry GenAI 语义约定与 `tools/arith.py llm_stream` 精确算术，重建流式推理（TTFT / ITL / TPOT / Goodput）、KV Cache 物理水位与前缀命中、多层 Agent 调用树脱敏追踪及按租户/功能维度的 Token 成本归因体系。
>
> 使用方式：第 1 章拆解 SSE 流式时延方程与联合达标率 Goodput，纠正异步生成器提前关 Span 与分位数分离误判；第 2 章深入 PagedAttention / RadixAttention 显存遥测，定位 `85%` KV 拐点抢占与前缀缓存失配；第 3 章落地 OTel `gen_ai.*` 四层 Agent 树与「常态 SHA-256 指纹 + 异常脱敏外置」隐私架构；第 4–5 章构建死循环三层熔断器与 W3C Baggage 多租户单轮成本对账；线上告警直翻第 6 章 12 条量化 Runbook。公开数据核对于 2026 年 12 月。

## 导读 · 先给结论

- **传统 `http.server.request.duration` 在流式场景不再适用，需正交拆解为首字时延 `TTFT` 与单步吐字耗时 `TPOT`**：端到端耗时服从 $`L = \text{TTFT} + (N_{\text{out}} - 1) \times \text{TPOT}`$（`tools/arith.py llm_stream`）。同为 `3950.0 ms` 的响应，`201` 词健康流（`TTFT = 350 ms, TPOT = 18 ms`）有效吞吐达 `50.89 tok/s`，而 `11` 词排队冻结流（`TTFT = 3800 ms`）仅 `2.78 tok/s`，体验相差 `18` 倍。
- **分别监控边缘分位数会漏判错位违约，流式 SLO 应采用联合达标率 `Goodput`**：当 `P(TTFT ≤ 500 ms) = 92%`（违约 `8%`）、`P(TPOT ≤ 25 ms) = 91%`（违约 `9%`）且交集双违约为 `1%` 时，两块 `P90` 面板全绿，但双指标同时达标的 Goodput 仅 `84%`（漏判 `16%` 违约）。
- **KV 物理块水位 `kv_cache_usage_perc`（旧名 `gpu_cache_usage_perc`）逼近满载时抢占重算会让 Decode 尾延迟非线性上升（本文示意曲线把告警拐点取在 `85%`），前缀亲和路由可省下 `75%` 预填充显存**：对 `16,384` 输入 Token（Llama-3-70B 每词 `320 KiB` 共 `5120.0 MiB` KV），`75%` Prefix 命中率可省下 `3840.0 MiB` 并将 `TTFT` 从 `1400.0 ms` 压至 `350.0 ms`；若水位升至 `98%` 触发重算，总耗时将恶化至 `14850.0 ms`（`13.54 tok/s`）。
- **默认关停 Prompt 明文上报（`capture_content=false`），用「常态 SHA-256 指纹 + 慢错脱敏外置」可削减 `96.3%` 遥测体积**：`100 calls/s`、单步均值 `32 KiB`（`32768 B`）下全量明文日增达 `283.12 GB/day` 且暴露 PII；改为数值属性 + 指纹 + 异常脱敏对象指针后降至 `10.37 GB/day`。
- **工具 `HTTP 200` 软错误叠加历史上下文平方膨胀会触发单轮 `$50.40` 死循环，须靠三层熔断与租户级归因治理**：无护栏 ReAct 连跑 `40` 步消耗 `4.80M` 输入与 `80K` 输出 Token；配齐 `args_hash > 2` 去重与 `max_turn_usd = $0.80` 后在第 `3` 步 `$0.78` 熔断，并定位同模型跨功能 `8.6` 倍（`$4.2` vs `$36.2 / 1000 turns`）成本差。

本文紧扣全书四维：信号保真与口径靠流尾闭合 Span 与 Goodput 联合判据消除平均耗时假绿灯；采集背压与隔离借关停明文上报与对象外置防止 `32 KiB` 报文冲垮 Collector 内存；高基数与存储引擎将 `conversation.id` 锁在列式表而禁入 TSDB；信噪比与单位成本通过前缀路由、循环熔断与 Baggage 对账守住算力与观测 ROI。

![同为 3950 ms 响应，传统 HTTP 耗时掩盖首字卡死与吐字顿挫](assets/19-llm-inference-agent-tracing/fig-01.svg)

| 章节 | 回答的线上问题 | 核心指标与语义字段 | 首选核查手段 |
|---|---|---|---|
| 第 1 章 · 流式口径与 Goodput | `HTTP 200` 耗时稳定为何用户喊卡顿白屏？ | `TTFT`、`ITL/TPOT`、`Goodput (84%)` | `arith.py llm_stream` 与联合达标率 |
| 第 2 章 · KV Cache 显存遥测 | 算力未满为何 `TPOT P99` 升至 `125 ms`？ | `kv_cache_usage_perc (85%)`、`preemptions` | 查 KV 水位拐点与 Prefix 命中率 |
| 第 3 章 · GenAI 语义与脱敏 | 怎样串起多步 Agent 且不泄露 `32 KiB` 明文？ | `invoke_agent`、`execute_tool`、`SHA-256` | 审计 `capture_content` 与外置指针 |
| 第 4 章 · 死循环检测与熔断 | 单次提问为何静默消耗 `$50.40` 账单？ | `args_hash` 去重、`max_depth=3`、`$0.80` 信封 | 查单 Trace 最大 `chat` 子 Span 数 |
| 第 5–6 章 · 成本归因与清单 | 同模型不同功能为何差 `8.6` 倍成本？先查哪项？ | Baggage `tenant.id / feature.id`、12 项清单 | ClickHouse 按功能聚合千轮成本 |

---

## 第 1 章 · 流式推理时延解构：为什么 `http.server.request.duration` 在 SSE 时代不再适用？

传统微服务遵循「固定工作量、响应一次性返回」契约，单个耗时标量足以表征服务端水位。而大模型在线推理普遍基于 SSE（`text/event-stream`） 逐词推送 [[2]](https://html.spec.whatwg.org/multipage/server-sent-events.html)，单次请求横跨物理瓶颈截然相反的两个阶段 [[3]](https://www.usenix.org/conference/osdi22/presentation/yu) [[7]](https://arxiv.org/abs/2311.18677)：

1. **Prefill（预填充，计算受限）**：并行处理全部输入 $`N_{\text{in}}`$ 个 Token 生成初始 KV Cache 与第 `1` 个输出词，耗时随未命中缓存的上下文长度超线性增长（硬件特征见 [OBS-18](./18-gpu-rdma-hardware-telemetry.md)）。
2. **Decode（自回归解码，显存带宽受限）**：每步读取全量历史 KV Cache 仅产出 `1` 个新词，重复 $`N_{\text{out}} - 1`$ 步；单步快慢取决于 HBM 带宽、并发 Batch 及是否被长 Prefill 插队抢占。

### 1.1 【示意】流式时延基本方程与 `3950.0 ms` 同耗时三态悖论

按 OpenTelemetry GenAI 指标规范 [[1]](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md) 与 NVIDIA GenAI-Perf 口径 [[23]](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/genai-perf/README.html)，生成 $`N_{\text{out}} \ge 1`$ 个词的流式请求由三个核心量刻画：

- **首字时延 `TTFT`（`gen_ai.server.time_to_first_token`）**：收到请求至写出首个非空内容 chunk 的耗时（`Queue Wait + Prefill`），决定首屏白屏时长（本文示例 SLO 取 `≤ 500 ms`；DistServe 的聊天负载按模型规模取 `0.25`–`4.0 s`）。
- **词间时延 `ITL` 与每输出词耗时 `TPOT`（`gen_ai.server.time_per_output_token`）**：相邻输出词间隔记为 $`\text{ITL}_i`$，单请求全部 $`N_{\text{out}} - 1`$ 步间隔均值为 `TPOT`（本文示例 SLO 取 `TPOT ≤ 25 ms`，即吐字速率 `≥ 40 tok/s`；DistServe 指出聊天场景的 TPOT 只要快过人类阅读速度（约 250 词/分钟）就不再关键，其聊天负载 TPOT SLO 取 `0.1 s`）。
- **端到端总耗时 $`L`$ 与有效吞吐 $`R_{\text{eff}}`$**（`tools/arith.py llm_stream`）：

$$
L = \text{TTFT} + \sum_{i=2}^{N_{\text{out}}} \text{ITL}_i = \text{TTFT} + (N_{\text{out}} - 1) \times \text{TPOT}, \qquad
R_{\text{eff}} = \frac{N_{\text{out}}}{L / 1000}\ \text{(tok/s)}
$$

运行 `tools/arith.py llm_stream` 复算 `fig-01` 中的三条示意请求：

```bash
$ python3 tools/arith.py llm_stream 350 18 201   # 健康流：201 词 (Decode 200×18=3600ms)
E2E 3950.0 ms (50.89 tok/s), KV prefill saved 0.0 MiB
$ python3 tools/arith.py llm_stream 3800 15 11   # 首字冻结：11 词 (排队3800ms + 150ms)
E2E 3950.0 ms (2.78 tok/s), KV prefill saved 0.0 MiB
$ python3 tools/arith.py llm_stream 350 90 41    # 中途顿挫：41 词 (抢占 40×90=3600ms)
E2E 3950.0 ms (10.38 tok/s), KV prefill saved 0.0 MiB
```

三条流在传统网关指标上完全同构：`200 OK`、`http.server.request.duration = 3950.0 ms`。但健康流 `350 ms` 秒出首字并以 `50.89 tok/s` 顺滑吐完 `201` 词；首字冻结流白屏卡死 `3800 ms` 后仅吐 `11` 词（后续 `150 ms`），有效吞吐跌至 `2.78 tok/s`（相差 `18` 倍）；中途顿挫流在 `350 ms` 首字后以 `90 ms` 一步剧烈卡壳（`40` 步共 `3600 ms`，`10.38 tok/s`）。当故障导致客户端提前断连、平均 $`N_{\text{out}}`$ 缩短时，`http.server.request.duration` 甚至会反向下降制造假绿灯。

### 1.2 两类埋点失真陷阱：异步生成器「秒关 Span」与 Chunked-Prefill 抹平 `ITL` 毛刺

陷阱一：返回 `StreamingResponse` 瞬间提前闭合 Span。自写中间件或包装函数若在拿到 `StreamingResponse`、写出 `200 OK` 响应头时（`2–5 ms`）就调 `span.end()`（OTel 官方 ASGI 插桩要等整个响应体发送完才结束 Server Span，不受此影响），此时 GPU 尚未启动计算，不仅耗时恒定显示虚假 `3 ms`，流中途断连异常也无法写入已发出的 HTTP 状态码。必须由包装生成器在流尾 `[DONE]` / `finally` 闭合 Span（衔接 [OBS-02](./02-otel-sdk-context.md)）：

```python
import time
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

tracer = trace.get_tracer("llm.gateway")


async def traced_sse_stream(upstream_iter, model_name: str, prompt_tokens: int):
    start_ns, first_ns, last_ns = time.perf_counter_ns(), None, None
    out_tokens, max_itl_ms = 0, 0.0
    with tracer.start_as_current_span(f"chat {model_name}", kind=trace.SpanKind.CLIENT) as span:
        span.set_attributes({"gen_ai.operation.name": "chat",
                             "gen_ai.request.model": model_name,
                             "gen_ai.usage.input_tokens": prompt_tokens})
        try:
            async for chunk in upstream_iter:
                if chunk.delta_token_count > 0:
                    now_ns = time.perf_counter_ns()
                    if first_ns is None:
                        first_ns = now_ns
                        span.set_attribute("gen_ai.response.time_to_first_chunk", (first_ns - start_ns) / 1e9)
                    else:
                        max_itl_ms = max(max_itl_ms, (now_ns - last_ns) / 1e6 / chunk.delta_token_count)
                    last_ns = now_ns
                    out_tokens += chunk.delta_token_count
                yield chunk.raw_sse_bytes
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)))
            raise
        finally:
            span.set_attributes({"gen_ai.usage.output_tokens": out_tokens,
                                 "llm.stream.max_itl_ms": round(max_itl_ms, 2)})
            if first_ns is not None and out_tokens > 1:
                span.set_attribute("llm.stream.tpot_s",
                                   (last_ns - first_ns) / 1e9 / (out_tokens - 1))
```

陷阱二：请求均值 `TPOT` 掩盖 Chunked-Prefill 单步卡顿。Sarathi-Serve [[5]](https://www.usenix.org/conference/osdi24/presentation/agrawal) 等引擎将长上下文切块（如 `512` Token）与在途 Decode 混批执行。若分块误设为 `4096`，某一步 `ITL` 会突增至 `320 ms` 而其余 `199` 步为 `15 ms`——整条请求均值 `TPOT` 仅 $`(320 + 199 \times 15) / 200 = 16.53\text{ ms}`$，肉眼却明显顿挫。必须同时采集引擎逐词直方图（用 [OBS-01](./01-telemetry-math-histograms.md) 指数直方图）与单流峰值 `llm.stream.max_itl_ms`。

### 1.3 【示意】为什么单看两个 `P90` 会漏判 `16%` 违约：DistServe `Goodput` 联合达标口径

OSDI '24 DistServe [[6]](https://www.usenix.org/conference/osdi24/presentation/zhong-yinmin) 要求请求同时满足 TTFT 与 TPOT 两项 SLO，并把每 GPU 在给定达标比例（如 `90%`）下能承载的最大请求率称为 Goodput；Llumnix [[8]](https://www.usenix.org/conference/osdi24/presentation/sun-biao) 指出请求异构会带来排队延迟、尾延迟恶化与 SLO 违约。本文看板沿用「双达标」判据，把 Goodput 简化为单位时间内双达标的请求数。设门限 $`T_1 = 500\text{ ms}`$、$`T_2 = 25\text{ ms}`$，联合达标率与 Goodput 定义为：

$$
p_{\text{good}} = \mathbb{P}\big(\text{TTFT} \le T_1 \;\cap\; \text{TPOT} \le T_2\big), \qquad
\text{Goodput} = \text{RPS}_{\text{completed}} \times p_{\text{good}}
$$

记违约事件 $`A = \{\text{TTFT} > 500\text{ ms}\}`$、$`B = \{\text{TPOT} > 25\text{ ms}\}`$，总违约率为 $`\mathbb{P}(A \cup B) = \mathbb{P}(A) + \mathbb{P}(B) - \mathbb{P}(A \cap B)`$。对照 `fig-02`：

![单看分位数会漏判 16% 违约，Goodput 要求首字与吐字双达标](assets/19-llm-inference-agent-tracing/fig-02.svg)

- **边缘指标全绿**：`92%` 请求满足 `TTFT ≤ 500 ms`（$`\mathbb{P}(A) = 8\%`$），`91%` 满足 `TPOT ≤ 25 ms`（$`\mathbb{P}(B) = 9\%`$），两个独立 `P90` 均绿灯。
- **联合违约高达 `16%`**：`16K` 长输入未中缓存导致的首字超时（右上 `7%`）与被插队导致的吐字顿挫（左下 `8%`）互不重叠，加上 KV `> 95%` 双崩（右下 `1%`，$`\mathbb{P}(A \cap B) = 1\%`$），总违约达 $`8\% + 9\% - 1\% = 16\%`$，真实 Goodput 仅 `84%`。必须在流结束时联合打点 `llm_goodput_requests_total{slo_met="true|false"}` 驱动 [OBS-09](./09-promql-recording-burnrate.md) 燃烧率告警。

---

## 第 2 章 · 推理引擎内部遥测：KV Cache 物理水位、`85%` 抢占拐点与前缀缓存算术

当 Goodput 下跌而 GPU SM 利用率未满时，根因往往在 HBM 内的 KV Cache 块驱逐重算与前缀缓存失配。

### 2.1 【示意】PagedAttention 显存页表与 `85%` KV 水位非线性拐点

vLLM PagedAttention [[4]](https://dl.acm.org/doi/10.1145/3600006.3613165) 将显存切为固定大小物理块（消除了静态预留 `60%–80%` 的碎片浪费），随 Decode 步动态申领新块。一旦在途流同时迈步而空闲块耗尽，调度器被迫触发抢占（Preemption）[[9]](https://docs.vllm.ai/en/latest/usage/metrics/)：处理方式是 Recompute（丢弃受害请求已算 KV 块退回 `waiting` 队列重跑 Prefill）；经 PCIe 换出至主机内存的 Swap 是 V0 的模式，V1 已默认改用 Recompute，`--swap-space` 参数也已移除。vLLM V1 将该物理块占比指标由 `vllm:gpu_cache_usage_perc` 更名为 `vllm:kv_cache_usage_perc`（值域 `0`–`1`）[[9]](https://docs.vllm.ai/en/latest/usage/metrics/)。对照 `fig-03` 观测 KV 缓存水位与 `TPOT P99` 曲线：

![KV 缓存越过 85% 拐点后，抢占重算引爆 TPOT 飙升](assets/19-llm-inference-agent-tracing/fig-03.svg)

- **平稳区（`40%` → `80%`）**：`75%` 前缀命中组在 `40%`、`55%`、`70%`、`80%` 水位下 `TPOT P99` 仅为 `14 ms`、`15 ms`、`16 ms`、`18 ms`（`0%` 无缓存组为 `16 ms`、`18 ms`、`21 ms`、`25 ms`）。
- **`85%` 拐点与抢占退化（`85%` → `99%`）**：越过 `85%` 后突发长回答耗尽余量触发 Preemption，两组升至 `21 ms` 与 `38 ms`；升至 `90%`、`95%`、`99%` 时重算流量与新流量争抢物理块，有缓存组升至 `34 ms`、`68 ms`、`125 ms`，无缓存组升至 `72 ms`、`118 ms`、`152 ms`。生产应将 KV 水位 `> 85%` 伴随 `rate(vllm:num_preemptions_total[2m]) > 0.1` 设为扩容与降并发红线。

### 2.2 【示意】KV Cache 单词体积推算与 Prefix Caching / RadixAttention 命中率算术

vLLM 自动前缀缓存与 SGLang RadixAttention（将历史 KV 块维护为显存 LRU 基数树）[[10]](https://arxiv.org/abs/2312.07104) 可直接复用公共系统提示词与多轮历史块。对 $`L_{\text{layers}}`$ 层、分组查询注意力 GQA [[11]](https://aclanthology.org/2023.emnlp-main.298/) 头数 $`H_{\text{kv}}`$、头维 $`D_{\text{head}}`$、精度 $`b`$ 字节的模型，单 Token KV 体积与缓存节省显存为：

$$
B_{\text{kv}} = 2 \times L_{\text{layers}} \times H_{\text{kv}} \times D_{\text{head}} \times b, \qquad
M_{\text{saved}} = \frac{N_{\text{in}} \cdot (B_{\text{kv}} / 1024)}{1024} \times \eta_{\text{hit}}\ \text{(MiB)}
$$

以 Llama-3-70B（BF16） [[12]](https://arxiv.org/abs/2407.21783)（$`L_{\text{layers}}=80, H_{\text{kv}}=8, D_{\text{head}}=128, b=2\text{ B}`$）核算，单词 KV 恰好为 $`2 \times 80 \times 8 \times 128 \times 2 = 327{,}680\text{ B} = \mathbf{320\text{ KiB/token}}`$；一条 `16,384` 输入词请求需占 `5120.0 MiB`（`5.0 GiB`）显存。用 `tools/arith.py llm_stream` 对 `16,384` 入 / `201` 出复算四档示意工况见 `fig-04`（各档 TTFT 与 TPOT 是按命中率设定的输入，脚本只复算总耗时、有效吞吐与节省显存）：

```bash
$ python3 tools/arith.py llm_stream 1400 18 201 16384 320 0    # 冷启动 0% 命中
E2E 5000.0 ms (40.20 tok/s), KV prefill saved 0.0 MiB
$ python3 tools/arith.py llm_stream 720 18 201 16384 320 50    # 共享提示词 50% 命中
E2E 4320.0 ms (46.53 tok/s), KV prefill saved 2560.0 MiB
$ python3 tools/arith.py llm_stream 350 18 201 16384 320 75    # 前缀亲和路由 75% 命中
E2E 3950.0 ms (50.89 tok/s), KV prefill saved 3840.0 MiB
$ python3 tools/arith.py llm_stream 1850 65 201 16384 320 25   # 显存 98% 驱逐重算雪崩
E2E 14850.0 ms (13.54 tok/s), KV prefill saved 1280.0 MiB
```

![前缀缓存命中率提升至 75% 可砍掉 3840 MiB 重复显存分配](assets/19-llm-inference-agent-tracing/fig-04.svg)

1. **网关无状态轮询会打碎缓存**：`16` 副本若用 Round-Robin 分发同会话请求，命中率将从 `75%` 跌向 `0%`–`50%`，单次少省 `1280.0`–`3840.0 MiB`（对比 `0%` 省 `0.0 MiB`、`50%` 省 `2560.0 MiB`），在 `TPOT = 18.0 ms` 下首字 `TTFT` 从 `350.0 ms` 退化至 `720.0 ms` 与 `1400.0 ms`，总耗时从 `3950.0 ms`（`50.89 tok/s`） 恶化至 `4320.0 ms`（`46.53 tok/s`） 乃至 `5000.0 ms`（`40.20 tok/s`）。网关必须实施带队列水位的前缀/会话一致性哈希路由。
2. **`98%` 满载驱逐触发正反馈退化**：显存升至 `98%` 时 LRU 前缀树被大批淘汰，命中率跌至 `25%`（仅省 `1280.0 MiB`），全量 Prefill 增加叠加抢占使 `TTFT` 升至 `1850.0 ms`、`TPOT` 恶化至 `65.0 ms`，总耗时升至 `14850.0 ms`（`13.54 tok/s`）。

### 2.3 生产级推理层 Recording Rules 与联合告警配置

遵守 [OBS-07](./07-cardinality-explosion.md) 低基数护栏收敛核心 Prometheus 规则：

```yaml
groups:
  - name: llm_inference_slo_rules
    interval: 30s
    rules:
      - record: job_model:vllm_prefix_cache_hit_ratio:rate5m
        expr: |
          sum by (job, model_name) (rate(vllm:prefix_cache_hits_total[5m]))
          / (sum by (job, model_name) (rate(vllm:prefix_cache_queries_total[5m])) > 0)
      - record: job_model:llm_goodput_ratio:rate5m
        expr: |
          sum by (job, model_name) (rate(llm_goodput_requests_total{slo_met="true"}[5m]))
          / (sum by (job, model_name) (rate(llm_goodput_requests_total[5m])) > 0)
      - alert: LLMKVCachePreemptionCliff
        expr: |
          max by (pod, model_name) (vllm:kv_cache_usage_perc or vllm:gpu_cache_usage_perc) > 0.85
          and sum by (pod, model_name) (rate(vllm:num_preemptions_total[2m])) > 0.1
        for: 2m
        labels: { severity: warning }
```

## 第 3 章 · OpenTelemetry GenAI 语义约定与多步 Agent 隐私安全追踪

生产级 AI 应用普遍由 ReAct [[16]](https://arxiv.org/abs/2210.03629)、Reflexion [[17]](https://arxiv.org/abs/2303.11366) 与多级 RAG [[18]](https://arxiv.org/abs/2005.11401) 编排成有环调用图，单次提问会扇出多跳异构调用（本文示意按几跳到几十跳估算）。

### 3.1 用 OTel `gen_ai.*` Span 搭四层 Agent 调用树

OpenTelemetry GenAI 语义约定自 `v1.31` 起加入代理与工具 Span（`create_agent`、`execute_tool`），`v1.33` 加入 `invoke_agent` 操作名，`v1.34` 加入 `gen_ai.conversation.id` [[13]](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md) [[14]](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-agent-spans.md)。对照 `fig-05`，本文按这些 Span 类型把多步 Agent 按 `ParentSpanId` 归纳为四层（分层方式与 `agent.step_index`、`args_hash`、`rerank_score_p50` 等属性为本文自定义，不在规范中）：

![按 OTel GenAI Span 类型把多步 Agent 调用归纳为四层树](assets/19-llm-inference-agent-tracing/fig-05.svg)

1. **会话入口层（`invoke_agent` 根 Span）**：记录 `gen_ai.operation.name = "invoke_agent"` 与 `gen_ai.conversation.id`，并经 W3C Baggage [[21]](https://www.w3.org/TR/baggage/) 注入 `tenant.id`、`feature.id` 与单轮预算信封 `max_turn_usd=0.80`。
2. **规划反思层（`Plan / Reflection` 与 `Sub-Agent`）**：每轮迭代记录 `agent.step_index=1..8` 与 `finish_reasons`；子代理委派继承父级剩余额度并锁死最大递归深度 `max_depth=3`，防跨代理乒乓死锁。
3. **工具检索层（`execute_tool` 与 RAG）**：工具调用记录 `gen_ai.tool.name`、`gen_ai.tool.call.id` 及参数摘要 `args_hash`；向量检索记录 `db.system`、`top_k=8` 与重排中位分 `rerank_score_p50`。
4. **模型推理层（`chat` 叶子 Span）**：写入 `input_tokens`、`output_tokens`、缓存命中词数 `cache_read` 及服务端 `time_to_first_token` / `time_per_output_token`。高基数键 `conversation.id` 与 `args_hash` 仅存列式链路表，禁止打入 Prometheus 标签。

### 3.2 【示意】拒绝 `283.12 GB/day` 明文洪峰：常态 `SHA-256` 指纹 + 异常按需脱敏外置

将完整上下文直接写入 Span 属性会同时带来容量与合规风险：单步均值 `32 KiB`（`32768 B`） 在 `100 calls/s` 下日增高达 $`100 \times 86{,}400 \times 32{,}768 / 10^9 = \mathbf{283.12\ \text{GB/day}}`$，易突破 [OBS-12](./12-distributed-tracing-sampling.md) 尾采网关堆内存并造成敏感凭证暴露（OWASP `LLM02` [[20]](https://genai.owasp.org/llm-top-10/)）。OTel GenAI 语义约定要求提示词与回复内容默认不采集、由用户显式开启，并建议生产环境把内容存到外部、Span 上只记引用 [[15]](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md#content-capture-configuration)；规范定义的环境变量是 `OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT`（默认 `NO_CONTENT`），Python 插桩库沿用的是 `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT`。对照 `fig-06`：

![默认关停明文上报并用哈希加按需脱敏，日志体积直降 96.3%](assets/19-llm-inference-agent-tracing/fig-06.svg)

- **① 全量明文塞入 Span 属性**：单步 `32768 B`，日增 `283.12 GB/day`，PII 暴露且网关易 OOM。
- **② 纯数值元数据零文本模式**：单步 `800 B`，日增 `6.91 GB/day`，安全但缺失死循环语义现场。
- **③ 常态 `SHA-256` 指纹 + 异常脱敏外置（推荐）**：常态仅记 `SHA-256` 指纹；仅对超支、熔断或 `1%` 抽样请求经 Presidio [[19]](https://data-privacy-stack.github.io/presidio/) NER 掩码后写入独立短 TTL 加密桶，Span 仅存外置指针（均值 `1200 B`），遥测后端日增压至 `10.37 GB/day`（直降 `96.3%`；外置加密桶另计，仅 `1%` 抽样按 `32 KiB` 算就约 `2.83 GB/day`，合计约 `13.20 GB/day`、降 `95.3%`）且 `100%` 复现异常现场。Collector 侧同步挂载正则二次兜底（下例匹配的 `gen_ai.user.message` / `gen_ai.choice` 是 `v1.37` 之前的逐消息事件；`v1.37` 起它们已弃用，内容改记在 `gen_ai.input.messages` / `gen_ai.output.messages` 属性上，规则要按所用版本改写）：

```yaml
processors:
  transform/genai_redact:
    error_mode: ignore
    log_statements:
      - context: log
        conditions: [attributes["event.name"] == "gen_ai.user.message" or attributes["event.name"] == "gen_ai.choice"]
        statements:
          - replace_pattern(body, "(?i)(sk-[a-z0-9]{20,}|Bearer\\s+[A-Za-z0-9\\-_\\.]+)", "[REDACTED_SECRET]")
          - replace_pattern(body, "\\b1[3-9]\\d{9}\\b", "[REDACTED_CN_PHONE]")
```

---

## 第 4 章 · Agent 死循环检测与熔断工程：为什么一次静默软错误能消耗 `50.40` 美元？

由于 LLM 无状态，第 $`k`$ 步调用需重发前 $`k-1`$ 步全量历史，失控循环消耗呈步数平方级（$`O(K^2)`$）膨胀（OWASP `LLM10`）：

$$
T_{\text{in}}(K) = \sum_{k=1}^{K} \big(I_0 + (k - 1)\Delta I\big) = K \cdot I_0 + \frac{K(K - 1)}{2}\Delta I, \qquad
T_{\text{out}}(K) = K \cdot O
$$

### 4.1 【示意】`HTTP 200` 软错误与 `40` 步上下文滚雪球推演

对照 `fig-07`：ReAct Agent 调用 `SQL 查询工具` 发生语法错误，但工具接口恒返 `HTTP 200` 并在 JSON 内嵌空表软错误，导致传统探针与 Span 状态误标 `OK`。模型见空结果反复重试：

![工具静默返回软错误触发死循环，单轮对话烧穿 50.40 美元](assets/19-llm-inference-agent-tracing/fig-07.svg)

- **失控态（`$50.40`）**：按商业旗舰模型（`$10/M` 入、`$30/M` 出）计，连跑 `40` 步（步均 `120K` 输入）累计消耗 `4.80M` 输入与 `80K` 输出 Token；入口网关在 `120 s` 超时断连时，后台账单已计费 $`4.80 \times 10 + 0.08 \times 30 = \mathbf{\$50.40}`$（`50.40` 美元）。
- **受控态（`$0.78`）**：前 `3` 步耗 `60K` 入与 `6K` 出 Token，第 `3` 步捕获 `args_hash` 连续重复 `3` 次（阈值 `> 2`）熔断，成本停在 `$0.78`（`0.78` 美元）。

### 4.2 进程内三层确定性熔断器与软错误提升

编排内核须内嵌三层实时护栏：（1）规范化 `(tool, args)` 的 `args_hash` 重复 `> 2` 次即断；（2）解析载荷将 `HTTP 200` 软错误强制提升为 `StatusCode.ERROR`，锁死 `max_steps = 8` 与 `max_depth = 3`；（3）按根 Trace 实时累加折后美元，越过 Baggage `max_turn_usd = 0.80` 立即抛错（联动 [OBS-12](./12-distributed-tracing-sampling.md) `100%` 尾采留存）：

```python
import hashlib, json
from collections import Counter
from opentelemetry import baggage, trace
from opentelemetry.trace import Status, StatusCode

PRICING_PER_1M = {"frontier-pro": (10.0, 30.0, 2.5)}  # (in, out, cached_in) USD/1M


class AgentLoopGuard:
    def __init__(self, max_steps: int = 8, max_dup_hash: int = 2):
        self.steps, self.max_steps, self.max_dup_hash = 0, max_steps, max_dup_hash
        self.spent_usd = 0.0
        self.budget_usd = float(baggage.get_baggage("max_turn_usd") or 0.80)
        self.call_hashes: Counter[str] = Counter()

    def record_llm_usage(self, model: str, in_tok: int, out_tok: int, cached_tok: int):
        p_in, p_out, p_cache = PRICING_PER_1M[model]
        uncached = max(0, in_tok - cached_tok)
        self.spent_usd += (uncached * p_in + cached_tok * p_cache + out_tok * p_out) / 1e6
        span = trace.get_current_span()
        span.set_attribute("gen_ai.agent.cumulative_usd", round(self.spent_usd, 4))
        if self.spent_usd > self.budget_usd:
            span.set_status(Status(StatusCode.ERROR, "agent_turn_budget_exceeded"))
            raise RuntimeError(f"Turn cost ${self.spent_usd:.2f} > cap ${self.budget_usd:.2f}")

    def check_before_tool(self, tool_name: str, tool_args: dict) -> str:
        self.steps += 1
        canon = json.dumps({"t": tool_name, "a": tool_args}, sort_keys=True, ensure_ascii=False)
        digest = hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]
        self.call_hashes[digest] += 1
        span = trace.get_current_span()
        span.set_attributes({"agent.step_index": self.steps, "agent.tool.args_hash": digest})
        if self.steps > self.max_steps or self.call_hashes[digest] > self.max_dup_hash:
            reason = "duplicate_tool_loop" if self.call_hashes[digest] > self.max_dup_hash else "max_steps_exceeded"
            span.set_attribute("agent.circuit_breaker.reason", reason)
            span.set_status(Status(StatusCode.ERROR, reason))
            raise RuntimeError(f"Circuit breaker tripped: {reason} ({digest})")
        return digest
```

---

## 第 5 章 · 多租户与多功能长链路成本归因：打穿同模型 `8.6` 倍单轮成本黑盒

在多业务共享推理池下，月底一张笼统的「总账单 `$180,000`」无法直接定位浪费源头——需借助 W3C Baggage 将底层每枚 Token 穿透多层 RPC 归因至具体租户 `tenant.id` 与功能 `feature.id`，并计入缓存命中折扣核算真实成本 [[24]](https://www.finops.org/wg/finops-for-ai-overview/)：

$$
C_{\text{span}} = \frac{(N_{\text{in}} - N_{\text{cache}})\cdot P_{\text{in}} + N_{\text{cache}}\cdot P_{\text{cache}} + N_{\text{out}}\cdot P_{\text{out}}}{10^6}
$$

对照 `fig-08` 同一模型池按 `feature.id` 拆出的每千轮对话成本（示意数据，按商业模型目录价构造；美元 / `1000 turns`，平台基线 `12.0` 美元）：

![功能维度的重试与缓存失配，主导同模型 8.6 倍单轮成本差](assets/19-llm-inference-agent-tracing/fig-08.svg)

- **达标区**：`代码补全`（Prefix 命中 `88%`）仅 `4.2` 美元；`工单摘要`（均值 `1.02` 步/轮）`6.8` 美元；`知识库问答`（RAG `top_k=8`，检索块占输入 `65%`）`11.5` 美元，均低于 `12.0` 美元 红线。
- **超支区**：`报表助手` 因缺失约束解码导致非法 JSON 触发均值 `2.4` 倍（`2.4x`）重试，升至 `24.6` 美元；无护栏 `自主排障 Agent` 因 `3.2%` 死循环会话拉高均值至 `36.2` 美元，同模型跨功能相差 `8.6` 倍（按本章单价，`36.2` 美元/千轮意味着这 `32` 次循环会话平均每次不到 `1.2` 美元，远没跑满 4.1 节的 `40` 步；若每次都像 4.1 节那样花掉 `50.40` 美元，千轮成本会超过 `1,600` 美元）。

在 ClickHouse 全量计费链路表（见 [OBS-11](./11-columnar-log-engines.md)）上执行日度对账 SQL，并用 FrugalGPT 级联路由 [[22]](https://arxiv.org/abs/2305.05176) 将格式修复与简单分类下沉至 `8B` 小模型或约束解码（观测底座自身的采存 FinOps 见下一篇 [OBS-20](./20-observability-finops.md)）：

```sql
WITH turn_roots AS (
    SELECT TraceId, SpanAttributes['tenant.id'] AS tenant_id, SpanAttributes['feature.id'] AS feature_id
    FROM obs.otel_traces
    WHERE Timestamp >= now() - INTERVAL 24 HOUR AND SpanAttributes['gen_ai.operation.name'] = 'invoke_agent'
),
llm_calls AS (
    SELECT TraceId,
           toInt64OrZero(SpanAttributes['gen_ai.usage.input_tokens']) AS in_tok,
           toInt64OrZero(SpanAttributes['gen_ai.usage.cache_read.input_tokens']) AS cache_tok,
           toInt64OrZero(SpanAttributes['gen_ai.usage.output_tokens']) AS out_tok
    FROM obs.otel_traces
    WHERE Timestamp >= now() - INTERVAL 24 HOUR AND SpanAttributes['gen_ai.operation.name'] = 'chat'
)
SELECT r.tenant_id, r.feature_id, countDistinct(r.TraceId) AS turns,
       round(count() / greatest(countDistinct(r.TraceId), 1), 2) AS avg_steps_per_turn,
       round(sum(c.cache_tok) / greatest(sum(c.in_tok), 1) * 100, 1) AS cache_hit_pct,
       round(sum((greatest(c.in_tok - c.cache_tok, 0) * 10.0 + c.cache_tok * 2.5 + c.out_tok * 30.0) / 1e6)
             / greatest(countDistinct(r.TraceId), 1) * 1000, 2) AS usd_per_1k_turns
FROM turn_roots AS r INNER JOIN llm_calls AS c USING (TraceId)
GROUP BY r.tenant_id, r.feature_id ORDER BY usd_per_1k_turns DESC LIMIT 20;
```

---

## 第 6 章 · Runbook：大模型流式推理退化与 Agent 失控烧钱排障清单

线上告警触发后，按 `fig-09` 四向决策树先切分引擎层与编排层，逐条核验以下 12 项：

![大模型流式卡顿、KV 抢占与 Agent 死循环排障决策树](assets/19-llm-inference-agent-tracing/fig-09.svg)

- [ ] **1. 校验流式 Span 闭合位置**：抽检网关 `chat` Span。判据：若 `output_tokens > 50` 而耗时 `< 20 ms`，立即将 `span.end()` 移入流尾 `[DONE]` / `finally`。
- [ ] **2. 切换请求级联合 `Goodput` 告警**：核查 `job_model:llm_goodput_ratio:rate5m`。判据：`TTFT ≤ 500 ms` 且 `TPOT ≤ 25 ms` 同时达标率 `≥ 90%`，禁单看孤立 `P90` 漏判 `16%` 违约。
- [ ] **3. 定界 `TTFT P99 > 500 ms` 排队或缓存失配**：同查 `num_requests_waiting` 与 `prefix_cache_hit_ratio`。判据：`waiting > 0` 则限流长上下文或拆 PD；命中率 `< 40%` 则改前缀一致性哈希路由（目标 `≥ 75%`）。
- [ ] **4. 守住 `kv_cache_usage_perc ≤ 85%` 抢占红线**：查 KV 水位（兼容旧名 `gpu_cache_usage_perc`）与 `num_preemptions_total`。判据：水位 `> 85%` 且抢占 `> 0.1 /s` 立即降 `max_num_seqs` 或扩容，防 `98%` 重算退化。
- [ ] **5. 治理 Chunked-Prefill 插队单步毛刺**：对比均值 `TPOT` 与 `llm.stream.max_itl_ms`。判据：KV `< 70%` 而 `max_itl_ms P99 > 150 ms` 时，将分块收紧至 `512`–`1024`。
- [ ] **6. 强制关闭全量 Prompt 明文上报**：审计 `OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT`（规范名，生产应为 `NO_CONTENT`）与 Python 插桩沿用的 `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT`（生产应为 `false`）。判据：两者都不开启明文采集，改用 `SHA-256` 指纹 + 异常脱敏外置（单步 `≤ 1200 B`）。
- [ ] **7. 拦截高基数标识符入 TSDB**：巡检 Prometheus 标签。判据：`conversation.id`、`response.id` 与 `args_hash` 指标序列数必为 `0`。
- [ ] **8. 提升 `HTTP 200` 软错误并启用哈希去重**：核查 `execute_tool` 包装层。判据：空集软错必标 `ERROR`；同链 `args_hash` 连续重复 `> 2` 次（第 `3` 次）硬熔断。
- [ ] **9. 锁死迭代步数与子代理深度**：统计单 Trace `chat` 子 Span 数。判据：常规会话步数 `≤ 8`、子代理 `max_depth ≤ 3`。
- [ ] **10. 强制注入 Baggage 美元预算信封**：核验 `max_turn_usd` 覆盖率。判据：`100%` 入口请求带上限（如 `$0.80` 美元），阻断单轮 `$50.40` 烧钱事故。
- [ ] **11. 联动尾部采样全留异常 Agent 树**：检查 `tailsamplingprocessor`。判据：`ERROR`、触发熔断或 `TTFT > 2000 ms` 链路留存率 `100%`。
- [ ] **12. 日度复盘 `(tenant.id, feature.id)` 千轮成本**：运行归因 SQL。判据：JSON 重试倍率 `≤ 1.1x`，千轮成本超基线 `> 50%` 自动触发约束解码或小模型分流改造。

## 延伸阅读

- 📎 [OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](./01-telemetry-math-histograms.md)：用指数直方图消除跨四个数量级的 `TTFT` 分桶插值误差。
- 📎 [OBS-02｜信号与采集｜OpenTelemetry 埋点与上下文传播：W3C TraceContext、异步跨线程断链、有界队列与零侵入自动注入](./02-otel-sdk-context.md)：异步流式生成器与 W3C `traceparent` / `baggage` 传播机制。
- 📎 [OBS-07｜时序与高基数｜高基数内存爆炸与限流护栏：动态标签乘法放大、Series Churn 序列抖动、Relabel 拦截与多租户配额](./07-cardinality-explosion.md)：拦截高基数会话标签进入 TSDB 倒排索引。
- 📎 [OBS-12｜日志与链路｜分布式链路追踪与尾部采样：Head vs Tail Sampling 架构、按 TraceID 哈希汇聚与慢错请求 100% 留存算术](./12-distributed-tracing-sampling.md)：将触发熔断的异常 Agent 调用树 `100%` 汇聚落盘。
- 📎 [OBS-20｜AI 遥测与成本｜可观测性 FinOps 与价值治理：采集/跨区流量/存储全链路单价、零查询僵尸指标清退、动态降采样与 ROI 核算](./20-observability-finops.md)：可观测底座自身的采集传输存储单价与 ROI 治理。
- 📎 兄弟系列外链：PagedAttention 页表细节见 [`从 0 开始 vLLM`](https://zyaochen.github.io/zero-to-vllm/)，RadixAttention 与约束解码见 [`从 0 开始 SGLang`](https://zyaochen.github.io/zero-to-sglang/)。

## 参考文献

[1] OpenTelemetry Authors. Semantic conventions for generative AI metrics (semantic-conventions-genai, 2026) [https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md)

[2] WHATWG. HTML Living Standard — Server-Sent Events (`text/event-stream`) (2024) [https://html.spec.whatwg.org/multipage/server-sent-events.html](https://html.spec.whatwg.org/multipage/server-sent-events.html)

[3] Gyeong-In Yu et al. Orca: A Distributed Serving System for Transformer-Based Generative Models. USENIX OSDI '22 (2022) [https://www.usenix.org/conference/osdi22/presentation/yu](https://www.usenix.org/conference/osdi22/presentation/yu)

[4] Woosuk Kwon et al. Efficient Memory Management for Large Language Model Serving with PagedAttention. ACM SOSP '23 (2023) [https://dl.acm.org/doi/10.1145/3600006.3613165](https://dl.acm.org/doi/10.1145/3600006.3613165)

[5] Amey Agrawal et al. Taming Throughput-Latency Tradeoff in LLM Inference with Sarathi-Serve. USENIX OSDI '24 (2024) [https://www.usenix.org/conference/osdi24/presentation/agrawal](https://www.usenix.org/conference/osdi24/presentation/agrawal)

[6] Yinmin Zhong et al. DistServe: Disaggregating Prefill and Decoding for Goodput-optimized Large Language Model Serving. USENIX OSDI '24 (2024) [https://www.usenix.org/conference/osdi24/presentation/zhong-yinmin](https://www.usenix.org/conference/osdi24/presentation/zhong-yinmin)

[7] Pratyush Patel et al. Splitwise: Efficient Generative LLM Inference Using Phase Splitting. ACM/IEEE ISCA '24, DOI: 10.1109/ISCA59077.2024.00019 (2024) [https://arxiv.org/abs/2311.18677](https://arxiv.org/abs/2311.18677)

[8] Biao Sun et al. Llumnix: Dynamic Scheduling for Large Language Model Serving. USENIX OSDI '24 (2024) [https://www.usenix.org/conference/osdi24/presentation/sun-biao](https://www.usenix.org/conference/osdi24/presentation/sun-biao)

[9] vLLM Project Authors. vLLM Production Metrics Specification (`vllm:kv_cache_usage_perc` & `num_preemptions`) (2025) [https://docs.vllm.ai/en/latest/usage/metrics/](https://docs.vllm.ai/en/latest/usage/metrics/)

[10] Lianmin Zheng et al. SGLang: Efficient Execution of Structured Language Model Programs (RadixAttention). NeurIPS '24 (2024) [https://arxiv.org/abs/2312.07104](https://arxiv.org/abs/2312.07104)

[11] Joshua Ainslie et al. GQA: Training Generalized Multi-Query Transformer Models from Multi-Head Checkpoints. EMNLP '23 (2023) [https://aclanthology.org/2023.emnlp-main.298/](https://aclanthology.org/2023.emnlp-main.298/)

[12] Abhimanyu Dubey et al. The Llama 3 Herd of Models. arXiv:2407.21783 (2024) [https://arxiv.org/abs/2407.21783](https://arxiv.org/abs/2407.21783)

[13] OpenTelemetry Authors. Semantic conventions for generative client AI spans (semantic-conventions-genai, 2026) [https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md)

[14] OpenTelemetry Authors. Semantic Conventions for GenAI agent and framework spans (semantic-conventions-genai, 2026) [https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-agent-spans.md](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-agent-spans.md)

[15] OpenTelemetry Authors. Semantic conventions for generative client AI spans: Content capture configuration (semantic-conventions-genai, 2026) [https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md#content-capture-configuration](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md#content-capture-configuration)

[16] Shunyu Yao et al. ReAct: Synergizing Reasoning and Acting in Language Models. ICLR '23 (2023) [https://arxiv.org/abs/2210.03629](https://arxiv.org/abs/2210.03629)

[17] Noah Shinn et al. Reflexion: Language Agents with Verbal Reinforcement Learning. NeurIPS '23 (2023) [https://arxiv.org/abs/2303.11366](https://arxiv.org/abs/2303.11366)

[18] Patrick Lewis et al. Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks. NeurIPS '20 (2020) [https://arxiv.org/abs/2005.11401](https://arxiv.org/abs/2005.11401)

[19] Presidio (Data Privacy Stack, originally Microsoft). Presidio Documentation (accessed 2026-12) [https://data-privacy-stack.github.io/presidio/](https://data-privacy-stack.github.io/presidio/)

[20] OWASP Foundation. OWASP Top 10 for Large Language Model Applications v2.0 (`LLM02` & `LLM10`) (2025) [https://genai.owasp.org/llm-top-10/](https://genai.owasp.org/llm-top-10/)

[21] W3C Working Group. Propagation Format for Distributed Context: Baggage (2024) [https://www.w3.org/TR/baggage/](https://www.w3.org/TR/baggage/)

[22] Lingjiao Chen, Matei Zaharia & James Zou. FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance. TMLR (2024) [https://arxiv.org/abs/2305.05176](https://arxiv.org/abs/2305.05176)

[23] NVIDIA Corporation. GenAI-Perf (Triton Inference Server User Guide; metrics: Time to First Token, Inter Token Latency, goodput constraints; now being phased out in favor of AIPerf) (2025) [https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/genai-perf/README.html](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/genai-perf/README.html)

[24] FinOps Foundation. AI FinOps Overview: Managing AI Cost and Usage (accessed 2026-12) [https://www.finops.org/wg/finops-for-ai-overview/](https://www.finops.org/wg/finops-for-ai-overview/)

---

上一篇：[OBS-18｜AI 遥测与成本｜万卡硬件与通信遥测：DCGM SM 有效利用率、毫秒级功率/PFC 微突发高频采样与训练慢节点（Straggler）定位](./18-gpu-rdma-hardware-telemetry.md) · [目录](./README.md) · 下一篇：[OBS-20｜AI 遥测与成本｜可观测性 FinOps 与价值治理：采集/跨区流量/存储全链路单价、零查询僵尸指标清退、动态降采样与 ROI 核算](./20-observability-finops.md)

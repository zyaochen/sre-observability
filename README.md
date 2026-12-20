# SRE-Observability

我写的一本面向 SRE 的可观测性工程电子书，用来把从单机遥测数学与 OpenTelemetry 采集背压、eBPF 零侵入探针、亿级时间线分布式 TSDB 与高基数治理、PB 级列式日志与尾部采样链路、全集群持续剖析与信号关联，到万卡 GPU/RDMA 毫秒遥测、大模型/Agent 追踪、可观测 FinOps 以及面向 AI 与 Agent 消费的观测语义契约与告警信噪比评测的知识串成一套可排障、可复算的工程体系。全书贯穿四个核心维度：信号保真与口径、采集背压与隔离、高基数与存储引擎、信噪比与单位成本，是十二卷 SRE 工程书系中的可观测性卷（全套分工见下文）。全书共 23 篇（正文 OBS-01～OBS-20、OBS-23 共 21 篇，外加两篇索引卷），每篇末尾附一份可直接照做的排障/验收清单；OBS-21 汇总全书清单与监控失明案例，OBS-22 汇总七组可观测性工程公式与标准库复算脚本。

正文在 [`book/`](book/README.md)，从总览 OBS-00 读起；各篇末尾有上一篇、目录、下一篇的链接。

在线阅读：<https://zyaochen.github.io/sre-observability/>，带侧边目录、全文搜索、深浅色切换和公式渲染。它由 `mkdocs.yml` 从 `book/` 生成，推送到 `main` 后自动发布；本地预览：`pip install -r docs-site/requirements.txt && mkdocs serve`。

交互游乐场：<https://zyaochen.github.io/sre-observability/playground/>，纯浏览器绘制的手绘风格交互演示，把线性桶边界盲区、基数爆炸内存、burn-rate 三档报警、Head-vs-Tail 采样、Collector 背压、子查询放大加速、仪表盘认知负荷、Agent 消费的观测语义契约与 Schema 漂移失效率（OBS-23）等八个可观测工程问题做成可拖参数、可回放的实验，另有时间剧场当全书结构总览；附通关徽章与单幅图导出。入口与电子书一致：免装依赖、深浅色初始化、分享链接直达具体实验。

## SRE 系列十二书

本书是十二卷 SRE 工程电子书系列的可观测性卷，各卷分工如下：

- [SRE-RunBook](https://zyaochen.github.io/sre-runbook/)（可靠性目标、度量、事故、变更与 Agent 完整链路）
- [SRE-Network](https://zyaochen.github.io/sre-network/)（协议栈、Clos 机房、骨干多活、云原生 eBPF 与万卡 RDMA 网络）
- [SRE-System](https://zyaochen.github.io/sre-system/)（Linux 内核、NUMA/KVM 虚拟化、容器运行时、K8s 混部与 AI 节点系统）
- [SRE-Data](https://zyaochen.github.io/sre-data/)（B+Tree/LSM 引擎、Raft/etcd 共识、数据库多活、缓存/流存储与 AI 数据基础设施）
- [SRE-Security](https://zyaochen.github.io/sre-security/)（PKI/mTLS 证书防雪崩、零信任与 KMS/Vault、内核 eBPF 安全、供应链与 GPU 机密计算）
- **[SRE-Observability](https://zyaochen.github.io/sre-observability/)**（本仓：直方图与 OTel 采集背压、TSDB 高基数治理、列式日志/尾部采样、持续剖析与 FinOps）
- [SRE-Control](https://zyaochen.github.io/sre-control/)（限流、弃载、重试、熔断、自动扩缩、配置推送、渐进发布、功率封顶与全局切流的运行时控制）
- [SRE-Facility](https://zyaochen.github.io/sre-facility/)（供电链、UPS 与柴发、制冷与热余量、物理故障域、硬件故障率与维修完整链路）
- [SRE-AI Infra](https://zyaochen.github.io/sre-ai-infra/)（GPU 算力池化、万卡训练容错与检查点、在线推理显存与投机解码、模型网关与 Agent 运维治理）
- [SRE-Runtime](https://zyaochen.github.io/sre-runtime/)（JVM/Go/Python/Node.js 内存与 GC、进程内并发舱壁、客户端 SDK、消息幂等与在线真实取证）
- [SRE-Platform](https://zyaochen.github.io/sre-platform/)（IaC 状态与漂移、CI/CD 自依赖、GitOps 多集群、压测 FinOps、混沌工程与区域级冷启动）
- [SRE-Edge](https://zyaochen.github.io/sre-edge/)（全球 Anycast/DNS/多 CDN 调度、多级缓存护源、边缘计算与抗 DDoS、移动端弱网/离线韧性与 95 计费 FinOps）

延伸编外体系（4 卷独立手绘插画专著，不写值班 Runbook，与十二卷正传互补互链）：

- [分布式算法演进录](https://zyaochen.github.io/distributed-algorithms/)：1978–2026 分布式共识、复制、事务与形式化验证算法的理论推演、企业魔改与仿真
- [世界级生产事故解剖录](https://zyaochen.github.io/outage-anatomy/)：22 起跨层公开生产大停机的逐分钟全栈解剖、级联分类学与 12 书反查表
- [SRE 架构评审与故障推演](https://zyaochen.github.io/sre-review-drills/)：覆盖全部 12 层的 50 道生产级开放推演题、快速量级估算与三档评估标尺
- [可靠性形式化验证与故障仿真](https://zyaochen.github.io/reliability-verification/)：9 套 CI 实跑 TLA+ 双配置反例与 10 个纯标准库离散事件仿真相变实验
- [生产故障现场取证与排障实录](https://zyaochen.github.io/sre-debugging-labs/)：18 起六大故障域现场破案实录、干扰假线索证伪与确定性取证引擎 `tools/forensics.py`

## 目录结构

| 路径 | 内容 |
|---|---|
| `book/README.md` | OBS-00 总览：全书五层四维地图、23 篇清单、按线上可观测症状跳读路径 |
| `book/NN-slug.md` | 第 NN 篇正文，文件名编号与标题里的 `OBS-NN` 一致 |
| `book/assets/NN-slug/fig-KK.svg` | 配图 SVG（共 208 张），提交在仓库中，直接可用 |
| `figures/NN-slug/KK.json` | 配图 spec：只写一句判断标题、要素、数字与来源，几何版式由排版引擎生成 |
| `book.json` | 篇号前缀、阶段名与校验机制阈值，由 `tools/check_book.py` 读取；检查脚本、配图构建、站点钩子和 CI 与我的其他书稿仓库共用同一份 |
| `tools/check_book.py` | 全书校验检查：标题格式、内联引用与参考文献一一对应、配图标题对账、Runbook 清单、篇幅与禁用词 |
| `tools/build_figures.py` | 从 spec 生成 SVG；`--check` 校验已提交的 SVG 是否与 spec 一致 |
| `tools/arith.py` | 复算书里的七组可观测算术（24 个子命令：直方图与采样保真、Collector 队列与 eBPF RingBuf、Gorilla 压缩与高基数、PromQL 预聚合与多窗口燃烧率、列式日志成本与尾部采样、拨测多数派与统计定界、LLM 流式遥测/FinOps 与 Agent 语义漂移/上下文信噪比/告警评测），仅依赖 Python 标准库 |
| `calc/NN.py` | 全书 21 篇正文（`calc/01.py`–`calc/20.py` 与 `calc/23.py`）的逐章独立可执行算例脚本，每篇提取至少 3 个正文定量算例，支持无参报告、`--selftest` 严格对账断言与 `--json` 结构化输出，纯 Python 3 标准库 |
| `mkdocs.yml`、`docs-site/` | 在线阅读站配置、构建钩子与锁定依赖，与我的其他书稿仓库共用 |

## 怎么检查

```bash
python3 -m unittest discover -s tools                        # check_book 与 arith 单测
python3 -m unittest discover -s docs-site                    # MkDocs 构建钩子单测
python3 tools/check_book.py --all                            # 全部 24 份 Markdown 门禁检查
python3 tools/arith.py ddsketch 0.01 0.001 60                # 复算示例：1% 相对误差跨越 6 万倍量程的桶数
python3 tools/arith.py burn_alert 99.9 30 14.4 60 5 100      # 复算示例：99.9% SLO 在 100x 燃烧率下的触发与恢复时间
for f in calc/[0-9][0-9].py; do python3 "$f" --selftest; done # 逐章复算 21 份独立算例断言（单章支持无参报告与 --json）
```

CI 在每次推送与 PR 上运行 `ruff`、单测、`check_book.py --all`，并用 `mkdocs build --strict` 构建在线版。

## 限制

- **事实只用公开来源**：W3C / OpenTelemetry / Prometheus / OpenMetrics 规范、VLDB / SIGMOD / OSDI / SOSP / NSDI 论文、Linux eBPF / ClickHouse / VictoriaMetrics / NVIDIA DCGM 官方文档，以及各家公开发布的监控失明与观测雪崩故障报告，不包含任何特定雇主或私有系统的未公开信息。所有案例小节标题均按统一口径标注来源类型：`【公开事故】`（运营方一手复盘）、`【公开事故·媒体报道】`（媒体或监管/执法文件）、`【厂商公告】`（厂商安全公告或官方工程实践）、`【公开事件·审计报告】`（独立测试/社区缺陷调查）、`【示意】`（按公开机制构造的推演）。
- **算例为理论模型与示意参数**：可由 `tools/arith.py` 复算，正文已写明前提条件与失效边界，不替代真实流量回放压测。
- **Runbook 命令上线前需演练**：不同 Collector 版本、TSDB/列式引擎参数、内核 eBPF 校验器与 GPU 固件的行为和阈值存在差异，生产变更前请先在隔离环境核验。
- **配图排版引擎未随本仓开源**：渲染好的 SVG 已全部提交在 `book/assets/` 下，克隆即可离线阅读。

## 许可

[MIT](LICENSE)。正文引用的标准文档、论文与公开技术报告，版权归原作者所有。

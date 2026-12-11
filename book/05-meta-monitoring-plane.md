# OBS-05｜信号与采集｜观测系统自身的独立故障域：Dead Man's Switch 心跳、带外控制面解耦、断网逃生通道与公开监控失明复盘

> 🎯 **这篇文档解决什么问题**：大规模生产雪崩发生时，`0` 条触发告警比 `1,000` 条告警风暴更危险——Grafana 强绑托管在同一 Kubernetes 集群的企业 SSO 返回 `401/504`，Alertmanager 依赖不可用的 CoreDNS 与 CNI 导致 `0` 条寻呼离境，OTel 采集流与业务流量争抢丢包率 `>95%` 的同一条 Spine 主干网，对外 Status Page 又把绿灯图标静态缓存在故障的 `us-east-1` S3 桶里。本文从共因失效（Common-Cause Failure）条件概率出发，拆解观测平面与生产数据面的四条循环依赖死锁，给出常亮 `Watchdog`（Dead Man's Switch）跨云反转心跳、多探测点 `5` 取 `3` 法定人数（误报率压至 `0.0078%`）、Alertmanager 三可用区 SWIM Gossip 阶梯去重、带外（OOB）逃生控制面与本机黑匣子架构，并逐一复盘 AWS、Slack、Meta 与 Cloudflare 五起公开监控失明事故。
>
> 使用方式：评估监控与生产是否存在“同命相连”盲区读第 1 章；落地跨云 `Watchdog` 反转心跳与多点拨测法定人数算术读第 2 章；配置 Alertmanager 三可用区 `9094` Gossip 去重、带外管理网与异构双栈静态状态页读第 3 章；对照五大公开特大事故做架构红蓝演练读第 4 章；现场面板全黑或可疑静默时按第 5 章破窗决策树与 12 项量化 Runbook 执行。

## 导读 · 先给结论

观测系统是采集背压与隔离维度的最后一道防线：前四篇解决了单机分位数保真（`OBS-01`）、异步上下文不断链（`OBS-02`）、采集器内存背压防 OOM（`OBS-03`）与内核 eBPF 探针开销门禁（`OBS-04`），但若整个可观测控制面寄宿在被它监控的同一套网络、认证、DNS 与云可用区之上，越是严重的底层故障，值班工程师的寻呼机越安静。古罗马诗人尤维纳利斯那句拷问——“谁来监督监督者（Quis custodiet ipsos custodes）”——在分布式可靠性工程里有五条可量化的架构准则：

1. **大故障期间的 `0` 条告警远比 `1,000` 条告警风暴危险，共因耦合让条件失明率从 `0.10%` 恶化 `850` 倍至 `85.02%`**：告警风暴至少证明采集、评估与外发链路仍然存活；而把监控部署在业务同集群、共享 CNI/CoreDNS/SSO 时（按本文设定的示意值，共因耦合因子 $`\beta = 0.85`$），即便监控自身独立不可用概率低至 $`p_{\text{ind}} = 0.10\%`$，生产崩溃瞬间的条件监控失明率仍高达 `85.02%` [[1]](https://sre.google/sre-book/practical-alerting/) [[5]](https://webstore.iec.ch/en/publication/5520)。
2. **故障期“有异常才发包”违背失效安全原则，需用常亮 `Watchdog` 在异构云做信号反转**：正常告警依赖故障时刻网络仍能向外送出数据包；Dead Man's Switch 用永真表达式 `vector(1)` 每 `15 s` 评估、每 `60 s` 向异构云哨兵推送心跳续租，一旦主干网断流（`0 B/s`）或集群全灭，外部 `180 s` 倒计时 TTL 归零即刻通过独立 PSTN/短信拉响 `P0` 元告警 [[6]](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/) [[7]](https://runbooks.prometheus-operator.dev/runbooks/general/watchdog/)。
3. **跨云探测不可盲信单点，5 点取 3 多数派（Quorum）兼顾 `0.0078%` 超低误报与 `2.66%` 低漏报**：单点跨境公网偶发 `2%` 抖动时，5 个异构探测点“任一超时即寻呼”（`k=1`）会把误报放大至 `9.61%`（精确值 `9.6079%`），“全票超时才寻呼”（`k=5`）又在单点 `85%` 检出率下漏掉 `55.63%` 的真故障；取 `k=3` 多数派可将误报压低三个数量级至 `0.0078%` [[12]](https://github.com/prometheus/blackbox_exporter)。
4. **告警去重避免引入共享数据库锁，三可用区 Gossip 靠 `200 ms` 广播与 `15 s` 阶梯等待实现无主容灾**：Prometheus 双副本全量并行推向 `3` 个可用区的 Alertmanager，各节点基于 `9094` 端口 SWIM 协议同步通知日志 `nflog` [[9]](https://github.com/prometheus/alertmanager/blob/main/docs/high_availability.md) [[10]](https://ieeexplore.ieee.org/document/1028914)，按集群排序序号 $`k \in \{0,1,2\}`$ 施加 `0 s / 15 s / 30 s` 阶梯等待（`k × peer_timeout`，默认 `15 s`），确保常态仅发 `1` 次寻呼，排前两位的节点都发不出时，剩余单区在 `30 s` 后自动兜底外发。
5. **排障入口、本机缓冲与对外 Status Page 需具备静态稳定性（Static Stability）**：应急跳板须走独立自治系统号（ASN）与 FIDO2 硬件密钥绕开企业 SSO [[4]](https://builder.aws.com/content/3K9SiqiJ369TGkkGzqPM95BuYWI/static-stability-using-availability-zones) [[16]](https://www.w3.org/TR/webauthn-2/)；单机挂载 `50 GiB` 本地 WAL（按 `4:1` 压缩比假设）可在断网期兜底 `2.84 h`，若另行把回放限速在常态吞吐的 `2.5x`，可在 `1.90 h` 内平滑排空 [[13]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/extension/storage/filestorage)；对外状态页须托管在独立注册商与异构云纯静态存储上，确保主云全灭 `60 s` 内仍可发声（本书建议；2017 年 AWS S3 事故中 SHD 管理控制台因依赖 S3 约 `2 h` 无法更新服务状态 [[18]](https://aws.amazon.com/message/41926/)）。

![四条循环依赖链让生产雪崩瞬间锁死监控平面](assets/05-meta-monitoring-plane/fig-01.svg)

---

## 第 1 章 · 谁来监督监督者：循环依赖失明与共因失效算术

值班室里最危险的迹象是客户工单已刷屏报错，而核心业务大盘仍停在平滑绿线，Alertmanager 活跃告警显示 `0` 条。`1,000` 条告警风暴虽嘈杂，却证实采集、评估与寻呼通道仍然存活；大规模故障期间的 `0` 条告警则意味着观测平面已与生产数据面同归于尽——MTTD 退化为等待外部投诉，排障面板也可能第一秒就拒之门外；SRE Book 第 10 章也指出，白盒监控只能对预想到的失效告警，因 DNS 错误丢掉的请求它看不见，Google 用 Prober 黑盒探测补这个盲区 [[1]](https://sre.google/sre-book/practical-alerting/)。

### 1.1 四条循环依赖死锁链：认证、名称解析、共享主干网与同区状态存储

平日演练单服务超时百发百中的监控体系，一遇机房级故障就失声，根源在于可观测底座被焊进了图 1 所示的四条循环依赖死锁链（Circular Dependency Blindness）：

1. **可视化入口反向依赖同集群企业 SSO / IdP（`401/504 拒登`）**：Grafana、Kibana 普遍关闭本地凭证，强制绑定托管在生产 Kubernetes 集群内的 OIDC/SAML 单点登录。一旦集群发生 API Server 过载或网关雪崩，会话一过期，打开 Grafana 只剩 OIDC 回调的 `401` 或 `504`——修 SSO 需先看监控，看监控又得先过 SSO。Meta 2021 年事故中 DNS 全部丢失也让平时排障用的许多内部工具失效 [[20]](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)；BSRS 第 17 章的应急预案则是在组织基础设施不可信时，改用与组织无关的云环境和未接入组织管理设施的笔记本协同处置 [[23]](https://google.github.io/building-secure-and-reliable-systems/raw/ch17.html)。
2. **告警外发依赖集群内部 CoreDNS 与容器 CNI（`0 条告警外发`）**：Prometheus 与 Alertmanager 跑在生产同一套 Overlay 网络里。当 BGP 震荡、ebpf 映射表溢出或 CoreDNS 中断时，Prometheus 连不上 `:9093`，Alertmanager 解析不出外部网关域名，共享出口 NAT 的 `nf_conntrack` 表被打满后直接丢弃外发 HTTPS `POST` 包，离境告警恒为 `0` 条 [[1]](https://sre.google/sre-book/practical-alerting/) [[8]](https://prometheus.io/docs/alerting/latest/configuration/)。
3. **遥测上送流与业务洪峰争抢同一条拥塞 Spine 主干网（`丢包率 >95%`）**：重试风暴或缓存击穿打满叶脊网络（Leaf-Spine）及跨 VPC 网关包速率（PPS），链路严重丢包（`>95%` 为示意值）。未划分独立平面或高优 DSCP 队列的 OTel gRPC 流与抓取请求无差别陪葬；公开先例里，Slack 2021 年的看板与告警因跨 VPC 依赖过载的 Transit Gateway 而失效 [[19]](https://slack.engineering/slacks-outage-on-january-4th-2021/)，AWS 2021 年内部运维团队的实时监控数据因网络设备拥塞而不可见 [[21]](https://aws.amazon.com/message/12721/)；缺省规则 `rate(http_errors_total[5m]) > 10` 因断数返回空向量，旧告警甚至被自动标为 `Resolved`，在面板上留下断崖空白。
4. **对外 Status Page 寄宿在主生产区对象存储与 CDN 源站（`假绿灯锁死`）**：若状态页后台依赖生产库，或状态图标直接存在主区 `us-east-1` S3 桶内，切换红灯的写入请求直接失败，页面停在故障前的“全绿正常”；2017 年 AWS S3 事故中，SHD 管理控制台就因依赖 S3 而约 `2 h` 无法更新各服务状态 [[18]](https://aws.amazon.com/message/41926/)。

### 1.2 共因失效（CCF）$`\beta`$ 因子模型：为什么“五个九”监控在雪崩时瞎八成

评审高可用架构时常见一个概率谬误：生产可用性 `99.9%`（$`p_D = 10^{-3}`$），监控双副本可用性 `99.9%`（$`p_M = 10^{-3}`$），便按独立事件相乘算得共死概率仅 $`10^{-6}`$。

共享底层设施时独立假设完全失效 [[3]](https://builder.aws.com/content/3F06NpJ8YeoIGP8VHTw4n81pFn8/workload-isolation-using-shuffle-sharding) [[5]](https://webstore.iec.ch/en/publication/5520)。功能安全标准 IEC 61508 的共因失效（CCF）$`\beta`$ 因子模型 [[5]](https://webstore.iec.ch/en/publication/5520) 将失效源拆为单方独立失效与同时击穿生产面 $`D`$ 和监控面 $`M`$ 的共因失效。设生产故障中由共享底座引发的比例为 $`\beta \in [0, 1]`$，监控在任一时刻独立失效（不可用）的概率为 $`p_{\text{ind}}`$（与上文可用性 `99.9%`、$`p_M = 10^{-3}`$ 同口径），则生产故障（$`D_{\text{down}}`$）条件下监控同时失明（$`M_{\text{down}}`$）的条件概率为：

$$
P(M_{\text{down}} \mid D_{\text{down}}) = \beta + (1 - \beta) \cdot p_{\text{ind}}
$$

只要 $`\beta \gg p_{\text{ind}}`$，无论怎样堆监控副本把 $`p_{\text{ind}}`$ 压到 `0.10%`（`0.001`），条件失明率都卡在 $`\beta`$ 上。固定 $`p_{\text{ind}} = 0.10\%`$，按本文按耦合程度设定的四档示意 $`\beta`$ 值（不出自 IEC 61508，该标准附录 D 量化的是安全相关系统内部硬件共因失效）计算：

1. **同 K8s 共享 CNI / CoreDNS / SSO（$`\beta = 0.85`$）**：$`P = 0.85 + 0.15 \times 0.001 = 0.85015 \approx \mathbf{85.02\%}`$——十次大崩溃瞎八次半。
2. **独立集群但同可用区共享 NAT / DNS（$`\beta = 0.35`$）**：单区断电或出口 NAT 耗尽共死，$`P = 0.35 + 0.65 \times 0.001 \approx \mathbf{35.07\%}`$。
3. **同云跨 Region 共享全局 IAM / 管控面（$`\beta = 0.08`$）**：跨区角色扮演或全局控制面锚在 `us-east-1`（示意；2021 年 us-east-1 事故中，经 OIDC 取凭证的 STS 延迟升高，使依赖它认证的服务登录失败 [[21]](https://aws.amazon.com/message/12721/)），$`P = 0.08 + 0.92 \times 0.001 \approx \mathbf{8.09\%}`$。
4. **异构云 + 独立自治系统号（ASN）+ 静态凭证解耦（$`\beta = 0`$）**：斩断云商、注册商、BGP 域与身份源交集，条件失明率退化为 `0.10%`，比同集群降低 `850` 倍。

![共因耦合使条件失明率从 0.10% 飙升至 85.02%](assets/05-meta-monitoring-plane/fig-02.svg)

图 2 揭示了元监控设计的核心：与其在生产集群内堆副本，不如把共因耦合因子 $`\beta`$ 压向 `0`，实现静态稳定性（Static Stability） [[3]](https://builder.aws.com/content/3F06NpJ8YeoIGP8VHTw4n81pFn8/workload-isolation-using-shuffle-sharding) [[4]](https://builder.aws.com/content/3K9SiqiJ369TGkkGzqPM95BuYWI/static-stability-using-availability-zones)——当主云控制面、SSO 与内部 DNS 全挂时，仅凭预置静态配置、静态路由与外部独立心跳即可完成检出与寻呼。

### 1.3 空向量假恢复陷阱：`up == 0` 与 `absent()` 为什么拦不住全链路死锁

搭外部哨兵前，先堵住常见的 PromQL 空向量漏洞。当目标断联停写 `http_requests_total` 超过 `5 min` 陈旧窗口（见 `OBS-06`），单纯的错误率规则：

```promql
# 危险写法：目标失联超 5m 后分子分母均变为空向量，正在触发的告警反而自动熄灭！
sum by (service) (rate(http_requests_total{status=~"5.."}[5m]))
/
sum by (service) (rate(http_requests_total[5m])) > 0.05
```

会因无样本返回空集而静默消警 [[2]](https://sre.google/workbook/alerting-on-slos/) [[6]](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)。集群内必须叠加 `avg by (job) (up) < 0.5` 与防服务发现清零的 `absent(up{job="order-api"}) == 1`（`absent()` 的语义见 [Prometheus 函数文档](https://prometheus.io/docs/prometheus/latest/querying/functions/)）。但评估和投递 `absent()` 的仍是同域内的 Prometheus 与 Alertmanager；一旦机房断电或出口阻断，所有告警全憋在内部发不出，唯有反转信号方向才能破局。

---

## 第 2 章 · Dead Man's Switch（`Watchdog`）反转心跳与多点法定人数算术

铁路机车的失能开关（Dead Man's Switch）要求司机持续踩踏板克服弹簧，昏厥松脚即自动抱死刹车。移植到可观测工程，就是把“出故障才向外发包”反转为“持续向外续租心跳，一旦沉默即刻拉响最高级寻呼” [[1]](https://sre.google/sre-book/practical-alerting/) [[7]](https://runbooks.prometheus-operator.dev/runbooks/general/watchdog/)。

### 2.1 常亮 `Watchdog` 全链路贯通验证与 `180 s` 倒计时 TTL 算术

外部仅探测 `/-/healthy` 返回 HTTP `200 OK` 远远不够：TSDB 写锁死锁、规则协程积压、推送队列满载或出口证书过期时，健康端口照样返 `200` [[6]](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/) [[7]](https://runbooks.prometheus-operator.dev/runbooks/general/watchdog/)。端到端 `Watchdog` 必须用常量表达式 `vector(1)` 完整穿过规则引擎 → 投递队列 → Alertmanager 路由 → 公网防火墙 → 异构云接收器 [[7]](https://runbooks.prometheus-operator.dev/runbooks/general/watchdog/) [[8]](https://prometheus.io/docs/alerting/latest/configuration/)。

![常亮 Watchdog 在异构云反转静默为最高级寻呼](assets/05-meta-monitoring-plane/fig-03.svg)

对照图 3 时序，咬合三段核心时间参数：

1. **规则评估（`15 s`）**：Prometheus 每 `15 s` 评估 `vector(1)`，无 `for` 延迟，持续推送 `Watchdog (severity=none)` [[6]](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/) [[7]](https://runbooks.prometheus-operator.dev/runbooks/general/watchdog/)。
2. **零等待重发（`group_wait=0s`，`repeat_interval=60s`）**：Alertmanager 置顶专道每隔 `60 s` 向异构云哨兵发 HTTPS `POST` 并校验 `200 OK` [[8]](https://prometheus.io/docs/alerting/latest/configuration/)。
3. **倒计时窗口（`TTL = 180 s`）防抖算术**：异构云 DMS 哨兵收到心跳即将倒计时重置为 `180 s`（允许连续漏收 `3 个 60 s` 周期）。设跨网单次丢包率为 $`p_{\text{drop}} = 2\%`$（`0.02`），评估抖动 $`\le 15\text{ s}`$：若漏 `1` 次即报，每小时误报达 `1.2` 次；定在 $`m = 3`$ 倍重发周期：

$$
\text{TTL} = m \cdot T_{\text{repeat}} = 3 \times 60\text{ s} = 180\text{ s}
$$

当主干网断流至 `0 B/s` 或集群全灭时，最坏检出上限锁死在 `180 s`；而常态 `2%` 独立丢包下连续 `3` 次全丢的误报概率骤降至：

$$
P_{\text{false\_watchdog}} = p_{\text{drop}}^m = (0.02)^3 = 8 \times 10^{-6} = 0.0008\%
$$

折合期望无故误报间隔达 `86.8 天`（`125,000 min`），兼顾 `3 min` 检出上限与三个月零误扰。上线规则与置顶路由配置如下 [[6]](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/) [[8]](https://prometheus.io/docs/alerting/latest/configuration/)：

```yaml
# 1. prometheus-watchdog-rules.yaml —— 端到端常亮心跳与规则评估停摆自检
groups:
  - name: meta-monitoring-watchdog
    interval: 15s
    rules:
      # 永真常亮探针：验证规则评估引擎 -> 推送队列 -> Alertmanager -> 公网出口全链路
      - alert: Watchdog
        expr: vector(1)
        labels:
          severity: none
          plane: production-us-east-1
        annotations:
          summary: "端到端元监控常亮心跳（严禁静音或设置 inhibit 抑制规则）"
          description: "若异构云 DMS 哨兵连续 180 s 未收到本通知，立即通过独立 PSTN 呼叫值班长。"

      # 自检互补规则：防止 Watchdog 所在轻量组存活，但重型业务规则组因慢查询卡死超时
      - alert: PrometheusRuleEvaluationSlowOrFailed
        expr: |
          increase(prometheus_rule_evaluation_failures_total[5m]) > 0
          or
          prometheus_rule_group_last_duration_seconds > prometheus_rule_group_interval_seconds
        for: 2m
        labels:
          severity: critical
        annotations:
          summary: "Prometheus 规则组评估报错或耗时越界（当前耗时 > 周期间隔）"
```

配套的 `alertmanager.yml` 必须遵守两条硬规矩：第一，`Watchdog` 路由放在 `routes` 数组第 `0` 位且 `continue: false`，保证它先命中专用接收器；路由位置挡不住抑制和静默，还要另行确认任何 `inhibit_rules`（告警抑制规则）的 target 匹配器与全局静默单都不会命中 `Watchdog`；第二，`http_config` 必须直连公网 IP 或独立 DNS 域名，严禁走生产集群内部代理 [[8]](https://prometheus.io/docs/alerting/latest/configuration/)：

```yaml
# 2. alertmanager.yml —— 置顶独立心跳路由，零等待每 60 s 跨云续租
route:
  receiver: "primary-oncall-pager"
  group_by: ["alertname", "cluster", "service"]
  group_wait: 30s
  group_interval: 5m
  repeat_interval: 4h
  routes:
    # 置顶第 0 条：常亮 Watchdog 专道，跳过分组缓冲，每 60 s 准时敲击异构云哨兵
    - matchers:
        - alertname = "Watchdog"
      receiver: "external-cross-cloud-dms"
      group_wait: 0s
      group_interval: 60s
      repeat_interval: 60s
      continue: false

receivers:
  - name: "external-cross-cloud-dms"
    webhook_configs:
      - url: "https://dms-eu-west1.example-oob.net/v1/heartbeat/prod-us-east-1"
        send_resolved: false
        max_alerts: 1
        http_config:
          follow_redirects: false
          tls_config:
            min_version: TLS13
          authorization:
            type: Bearer
            credentials_file: "/etc/alertmanager/secrets/dms_static_hmac_token"
```

### 2.2 双向互监闭环：异构云轻量元监控反向紧盯主集群与哨兵自身

若异构云 DMS 哨兵自身静默宕机怎么办？工程上用跨云非对称双向互监（Mutual Cross-Plane Watchdog）终结无限递归监督链：主生产监控面（Plane A）与异构云极简元监控面（Plane B，仅 `2` 台零动态依赖虚拟机）互锁：

1. **A 推 B 抓生产全灭**：Plane A 每 `60 s` 推 `Watchdog`；Plane B 本地 Prometheus 每 `15 s` 评估 `time() - dms_last_heartbeat_timestamp_seconds > 180`，超时即调独立 PSTN/短信通道叫醒值班长。
2. **B 推 A 抓哨兵暴毙**：Plane B 每 `60 s` 反向推送存活信号，Plane A 连续 `180 s` 失联即在日常发工单修复哨兵。
3. **复杂度极度不对称**：Plane B 严禁承载业务高基数指标或容器编排器，仅含静态编译接收器与单机 Prometheus（内存 `< 512 MiB`），把自身独立不可用概率压在 $`p_{\text{ind}} \le 0.10\%`$。

### 2.3 外部多探测点（Multi-POP）法定人数 `k-of-n` 二项分布算术

异构元监控还需在全球 `n = 5` 个独立公网探测点（POP）主动拨测生产入口（详见 `OBS-13`）。设单点日常跨境抖动假阳性率为 $`p_{\text{fp}}`$，真故障单点检出率为 $`p_{\text{det}}`$，采用 “至少 `k` 点报错即寻呼”（`k-of-n` Quorum）时，全局误报率 $`P_{\text{FA}}`$ 与真故障漏报率 $`P_{\text{MD}}`$ 服从二项分布 [[12]](https://github.com/prometheus/blackbox_exporter)：

$$
P_{\text{FA}}(k, n) = \sum_{i=k}^{n} \binom{n}{i} p_{\text{fp}}^{\,i} (1 - p_{\text{fp}})^{n - i}, \qquad P_{\text{MD}}(k, n) = \sum_{i=0}^{k-1} \binom{n}{i} p_{\text{det}}^{\,i} (1 - p_{\text{det}})^{n - i}
$$

取总点数 `n = 5`、单点抖动率 `2%`（$`p_{\text{fp}} = 0.02`$）、真故障检出率 `85%`（$`p_{\text{det}} = 0.85`$），调用 `tools/arith.py probe_quorum` 复算 `k=1..5`：

```bash
$ python3 tools/arith.py probe_quorum 1 5 0.02 0.85
false alarm 9.6079%, missed detection 0.01%

$ python3 tools/arith.py probe_quorum 2 5 0.02 0.85
false alarm 0.3842%, missed detection 0.22%

$ python3 tools/arith.py probe_quorum 3 5 0.02 0.85
false alarm 0.0078%, missed detection 2.66%

$ python3 tools/arith.py probe_quorum 4 5 0.02 0.85
false alarm 0.0001%, missed detection 16.48%

$ python3 tools/arith.py probe_quorum 5 5 0.02 0.85
false alarm 0.0000%, missed detection 55.63%
```

![5 点取 3 多数派把单点 2% 抖动误报压至 0.0078%](assets/05-meta-monitoring-plane/fig-04.svg)

对照图 4 权衡五档阈值：

- **`k=1`**：漏报 `0.01%`，但单点 `2%` 毛刺经 `5` 路放大，误报高达 `9.61%`（`9.6079%`），每小时近 `6` 次狼来了。
- **`k=2`**：误报 `0.38%`（`0.3842%`）、漏报 `0.22%`，适合仅发工单群（Ticket 级）。
- **`k=3`（5 点取 3 多数派）**：误报骤降至 `0.0078%`，同时真故障漏报严控在 `2.66%`，是凌晨语音寻呼（Pager 级）的黄金工作点。
- **`k=4` 与 `k=5`**：误报虽压至 `0.0001%` 与 `0.0%`（`0.0000%`），但真故障漏报升至 `16.48%` 与 `55.63%`，过半区域性大故障被局部缓存命中一票否决。

在异构云元监控 Prometheus 上，把 `Watchdog` 断流与 `5` 取 `3` 多点拨测组合成一条零外部依赖的终极破窗寻呼规则：

```promql
# 运行在异构云元监控实例：内部 Watchdog 超过 180 s 断流，或 5 个独立 POP 中 ≥3 个拨测失败
(time() - dms_last_heartbeat_timestamp_seconds{plane="prod-us-east-1"} > 180)
or
(
  count by (target) (
    probe_success{job="external-5pop-blackbox", target="https://api.example.com/healthz"} == 0
  ) >= 3
)
```

这条 PromQL 同时守住了“内部监控链路静默死锁”与“公网数据面真实不可达”两道大门：哪怕生产集群内部的 Prometheus 还活着并在继续发 `Watchdog`，只要公网 `5` 个异构探测点里有 `3` 个连不上网关，`k=3` 多数派照样在两分钟内独立拉响警报。

---

## 第 3 章 · 无共享告警去重、带外逃生通道与异构双栈静态状态页

补齐外部反转心跳与多点拨测后，监控内部高可用与战时应急链路还需攻克三道关卡：多副本告警网关怎样零共享数据库去重？中心底座瘫痪时怎样绕开企业 SSO 与 CoreDNS 摸进现场？对外 Status Page 怎样在主云全灭后 `60 s` 内照常更新？

### 3.1 Alertmanager 三可用区 SWIM Gossip（`9094`）与阶梯等待去重机制

为防单点漏报，Prometheus 普遍跨可用区部署非共享双副本（`prom-a`、`prom-b`）。若在多台 Alertmanager 背后挂共享 PostgreSQL/Redis 锁去重，数据库一断告警即全灭。Alertmanager `v0.27` 采用无主、零外部存储依赖的 Gossip 网格 [[8]](https://prometheus.io/docs/alerting/latest/configuration/) [[9]](https://github.com/prometheus/alertmanager/blob/main/docs/high_availability.md)：`prom-a` 与 `prom-b` 严禁经单点 VIP 转发，必须显式配置全部 `3` 个可用区实例（`am-az1`、`am-az2`、`am-az3`）并行全量直推 [[8]](https://prometheus.io/docs/alerting/latest/configuration/)。

![三可用区 Gossip 阶梯等待消解并发重复寻呼](assets/05-meta-monitoring-plane/fig-05.svg)

对照图 5 时序，`3` 个节点将 `2 × 3 = 6` 份输入无锁收敛为 `1` 次外部寻呼：

1. **SWIM 协议 `9094` 端口状态同步**：节点经 `--cluster.peer` 互联，基于 HashiCorp `memberlist` 的 SWIM 协议 [[10]](https://ieeexplore.ieee.org/document/1028914) [[11]](https://github.com/hashicorp/memberlist) 监听 TCP/UDP `9094`，维护 CRDT 通知日志 `nflog` 与静默表 `silences`。默认每 `200 ms` UDP 增量广播，每 `60 s` TCP 全量合并；`--cluster.peer-timeout`（默认 `15 s`）是按序号逐个错开发送通知的等待时长，不是节点失联摘除超时，成员失联由 memberlist 默认每 `1 s` 一次的探测判定 [[9]](https://github.com/prometheus/alertmanager/blob/main/docs/high_availability.md)。
2. **按序号 $`k`$ 施加 `peer_timeout` 阶梯等待**：存活成员按名称排序得序号 $`k \in \{0, 1, 2\}`$，外发 `Wait` 阶段延迟 $`T_{\text{wait}}(k) = k \times \text{peer\_timeout}`$，`--cluster.peer-timeout` 默认 `15 s`，即 `0 s / 15 s / 30 s` [[9]](https://github.com/prometheus/alertmanager/blob/main/docs/high_availability.md)：
   - **`am-az1`（`k=0`）**：`wait=0 s`，在 `t = 0–1 s` 发 `1` 次 Pager 并写本地 `nflog`，经 `200 ms` Gossip 在 `< 1 s` 内扩散至其余两区；
   - **`am-az2`（`k=1`）**：`wait=15 s` 到期查 `nflog` 命中已发记录，当场静默抑制；
   - **`am-az3`（`k=2`）**：守在 `wait=30 s` 兜底；若前两区同时断电，无需切主即在 `30 s` 查 `nflog` 无发送记录后自动补发；memberlist 探测判定前两区节点失联、把它们移出成员列表后，排序随之变化，本节点升格为 `k=0` 零延迟接管。跨区专线脑裂时两侧各自投递（At-Least-Once），宁可重复响两次也绝不因少数派锁死而漏报 [[9]](https://github.com/prometheus/alertmanager/blob/main/docs/high_availability.md)。

生产三可用区启动参数与双副本去重配置（务必 `labeldrop` 剥离副本标，否则指纹不同会击穿 `nflog`）如下 [[8]](https://prometheus.io/docs/alerting/latest/configuration/) [[9]](https://github.com/prometheus/alertmanager/blob/main/docs/high_availability.md)：

```bash
alertmanager \
  --config.file=/etc/alertmanager/alertmanager.yml \
  --storage.path=/var/lib/alertmanager/data \
  --web.listen-address=0.0.0.0:9093 \
  --cluster.listen-address=10.240.1.11:9094 \
  --cluster.peer=10.240.2.11:9094 \
  --cluster.peer=10.240.3.11:9094 \
  --cluster.gossip-interval=200ms \
  --cluster.pushpull-interval=60s \
  --cluster.peer-timeout=15s \
  --data.retention=120h
```

```yaml
alerting:
  alert_relabel_configs:
    - regex: "prometheus_replica"
      action: labeldrop
  alertmanagers:
    - timeout: 10s
      api_version: v2
      static_configs:
        - targets: ["10.240.1.11:9093", "10.240.2.11:9093", "10.240.3.11:9093"]
```

### 3.2 四层带外（OOB）逃生控制面与本机黑匣子 WAL 缓冲算术

中心 Grafana、Kibana 与企业 VPN 全部失联时，要在 `5 min` 内登机定界，日常必须铺设图 6 所示的零交集四层带外（OOB）逃生平面 [[15]](https://www.dmtf.org/standards/redfish) [[17]](https://datatracker.ietf.org/doc/html/rfc6241)（硬件认证与物理组网详见 [`SRE-Security`](https://zyaochen.github.io/sre-security/) 与 [`SRE-Network`](https://zyaochen.github.io/sre-network/)）：

![四层带外逃生平面剥离生产网络与身份认证耦合](assets/05-meta-monitoring-plane/fig-06.svg)

1. **接入层（独立管理 ASN + FIDO2 跳板 + 静态 hosts）**：应急跳板宣告在独立管理自治系统号（ASN）与专用运营商线路上，认证采用离线可验签的 FIDO2 硬件安全密钥（OpenSSH 8.2 起支持的 `ed25519-sk` 密钥）绕开企业 OIDC/SSO [[16]](https://www.w3.org/TR/webauthn-2/)，本地预置静态 `/etc/hosts.oob` 免疫 CoreDNS 挂死。
2. **节点层（本机 `:9100` 直抓与 `50 GiB` 本地 WAL）**：宿主机 `127.0.0.1:9100` 支持环回口直抓 [[14]](https://prometheus.io/docs/guides/node-exporter/)，OTel Collector（`OBS-03`）启用 `file_storage` 落盘持久化 WAL [[13]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/extension/storage/filestorage)。用 `tools/arith.py wal_disk` 复算 `50 GiB` 配额、`20 MiB/s` 原始流速与 `2.5x` 恢复回放限速。持久队列落盘的是序列化后的 protobuf、不做压缩，压缩比取 `1`（见 `OBS-03`）；`2.5x` 是本文假设，`sending_queue` 本身没有回放限速倍率配置，需另行实现：

```bash
$ python3 tools/arith.py wal_disk 50 20 1 2.5
disk write 20.00 MiB/s, outage buffer 0.71 h, catch-up drain 0.47 h
```

`20.00 MiB/s` 落盘速率下，`50 GiB` 磁盘只够留存 `0.71 h` 现场证据；要撑过 `2 h` 断网需约 `141 GiB`（`140.625 GiB`），或先在节点上降采样、降低落盘流速。网络抢通后按 `2.5x` 倍率限速回放，`50 GiB` 积压用 `0.47 h` 排空，不冲垮中心 TSDB [[13]](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/extension/storage/filestorage)。

3. **硬件层（BMC / Redfish、蜂窝卫星备线与机械钥匙）**：独立供电 BMC 经 DMTF Redfish [[15]](https://www.dmtf.org/standards/redfish) 导出内核串口崩溃栈，机房配 LTE/卫星备线与离线物理机械门禁钥匙，防止联网门禁断网锁人；Meta 2021 年骨干网断连时主网络与带外网络访问同时中断，只能派工程师到高安全机房现场，启用安全接入流程多花了时间 [[20]](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)。

### 3.3 异构双栈纯静态 Status Page：主云全灭 `60 s` 内独立发声

Status Page 若随生产一起报 `504`，只会诱发客户盲目重试加剧雪崩。对照图 7 淘汰前两类耦合方案：

![同区状态页随主区失声，异构双栈静态页独立发声](assets/05-meta-monitoring-plane/fig-07.svg)

- **方案 ①（同区动态状态页）**：共用生产权威 DNS、写 `us-east-1` S3、绑企业 SSO，主区一挂即报 `504` 或旧绿灯死锁（2017 AWS S3 事故 [[18]](https://aws.amazon.com/message/41926/)）。
- **方案 ②（同云跨区托管）**：备区跑容器但依赖同云全局 IAM 与管控网，全局控制面或管控网异常时切换同样受阻（2021 `us-east-1` 事故中，网络拥塞让 AWS 的 SHD 工具没能切到备用区域，`8:22 PST` 才恢复更新 [[21]](https://aws.amazon.com/message/12721/)）。
- **方案 ③（异构云双栈静态页）**：独立注册商 `.net`/`.status` 域名配 RFC 4786 双异构厂商 Anycast NS [[24]](https://datatracker.ietf.org/doc/html/rfc4786)，纯静态 HTML/JSON 推送异构云 CDN（`max-age=30`），值班长用手机蜂窝网配硬件密钥直推，主云 `100%` 全灭仍可在 `60 s` 内发公告。

---

## 第 4 章 · 五起公开特大监控失明事故深度复盘

本章选的五起公开事故，都在抢救期撞上了控制面或观测链与故障域耦合的问题（图 8）。

![五起公开特大故障均因控制面共因耦合陷入失明](assets/05-meta-monitoring-plane/fig-08.svg)

### 4.1 【公开事故】AWS S3 `us-east-1` 故障（`2017-02-28`，`4 h 17 min`）：状态台管理控制台依赖故障的 S3

2017 年 2 月 28 日 `09:37 PST` 至 `13:54 PST`（历时 `4 h 17 min`），AWS S3 团队维护计费慢节点时因参数误输摘除了支撑索引子系统（Index）与放置子系统（Placement）的核心节点群，被迫执行全量冷重启 [[18]](https://aws.amazon.com/message/41926/)。大批服务受影响之际，由于 SHD 管理控制台依赖 Amazon S3，从事件开始到 `11:37 PST` 官方都无法在 Service Health Dashboard（SHD）上更新各项服务的状态，只能改用 AWS 的 Twitter（@AWSCloud）和 SHD 顶部横幅文字通报；事后 AWS 把 SHD 管理控制台改为跨多个 AWS 区域运行 [[18]](https://aws.amazon.com/message/41926/)。

### 4.2 【公开事故】Slack 跨网饱和事故（`2021-01-04`）：看板跨 VPC 依赖过载网关而失明，扩容压垮初始化服务

2021 年 1 月 4 日是假期后第一个工作日，客户端缓存全冷，流量一夜之间从全年最低涨到全年高峰之一，连接各 VPC 的 AWS Transit Gateway（TGW）扩容跟不上而过载丢包；`7:00 PST` 的整点小高峰叠加丢包使 Web 层饱和，Slack 不可用。团队在 `7:01–7:15 PST` 试图给 Web 层加 `1,200` 台服务器，却压垮了负责初始化新实例的 provision-service；直到 AWS 手动扩容 TGW，`10:40 PST` 网络才恢复正常 [[19]](https://slack.engineering/slacks-outage-on-january-4th-2021/)。监控失明的原因是看板与告警服务和它们的后端数据库不在同一个 VPC，中间要经过过载的 TGW；指标后端本身仍然可用、可以直接查询，只是远不如预置看板高效。Web 层按 CPU 与 Apache 工作线程利用率两个信号扩缩容：网络等待先让 CPU 下降触发缩容（正在排障的工程师 SSH 会话随实例回收而中断），线程占用上升又触发大幅扩容。整改是把看板服务与其数据库放进同一个 VPC。本书建议（复盘未给此阈值）：观测样本缺失率 `> 20%` 时，自动扩缩容与切流器冻结为静态保持态（Fail-Static）。

### 4.3 【公开事故】Meta 全球 BGP 撤回事故（`2021-10-04`，约 6 h）：权威 DNS 自锁，主网络与带外网同时失联

2021 年 10 月 4 日（Meta 复盘没有给起止时刻；据 [Cloudflare 外部观测](https://blog.cloudflare.com/october-2021-facebook-outage/)，约 `15:40 UTC` 起 Facebook 路由剧烈变化，`21:28 UTC` 前后重新连回互联网，约 6 h），一次例行维护中用来评估全球骨干容量的命令意外断开了骨干网全部连接，本应拦下它的审计工具有缺陷没能阻止；小型边缘站点的权威 DNS 连不上数据中心后判定自身不健康，撤回了 BGP 宣告 [[20]](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)。DNS 全部丢失让平时排障用的许多内部工具失效，主网络与带外网络访问也都断了，只能派工程师到现场；机房按高物理安全设计，进门难、到了现场改硬件也难，启用安全接入流程多花了时间。复盘把这归为日常安全加固与恢复速度之间的取舍，并认为值得；“工牌门禁打不开机房门”只见于媒体报道，Meta 复盘没有写 [[20]](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)。

### 4.4 【公开事故】AWS `us-east-1` 内部网拥塞（`2021-12-07`，`约 7 h`）：CloudWatch 告警与排障工具同网陪葬

2021 年 12 月 7 日 `07:30 PST` 起（横跨 `约 7 h`），主网络中某项 AWS 服务的自动扩容活动触发内部网络大量客户端的异常行为，连接激增压垮了内部网络与主网络之间的网络设备，延迟与错误又引发更多重试，拥塞持续 [[21]](https://aws.amazon.com/message/12721/)。客户侧 CloudWatch 监控数据全程延迟、少量数据缺失，控制台登录失败；AWS 运维团队的实时监控数据因拥塞不可见，只能靠日志排障，先把内部 DNS 流量移出拥塞路径（`9:28 PST` DNS 解析恢复），部署系统同样跑在内部网络上而受影响，拖慢了修复。整改是停用触发事件的扩容活动、修复客户端未能退避的潜在缺陷、为网络设备加保护配置，并计划发布新版 SHD 与跨多区域运行的支持系统 [[21]](https://aws.amazon.com/message/12721/)。

### 4.5 【公开事故】Cloudflare 控制面与分析服务中断（`2023-11-02`，`6 h 13 min` / 全程 `40.7 h`）：数据面存活下的控制面与日志分析中断

2023 年 11 月 2 日 `11:44 UTC` 起（灾备站点于 `17:57 UTC` 恢复大部分控制面，历时 `6 h 13 min`；全量服务与分析底座至 11 月 4 日 `04:25 UTC` 完全恢复，全程 `40 h 41 min`），Cloudflare 位于美国俄勒冈州 Hillsboro 的核心租赁数据中心 `PDX-04`（Flexential 运营）先于 `08:50 UTC` 因供电商 PGE 计划外维护断掉一路市电，Flexential 启动发电机与剩余一路市电并行供电（机房未通知，Cloudflare 的可观测工具也未能感知供电来源变更），继而在 `11:40 UTC` 遭遇高压变压器接地故障导致剩余市电与全部 `10` 台发电机同时脱扣，`11:44–12:01 UTC` UPS 电池耗尽后整座 `PDX-04` 断电 [[22]](https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/)。得益于全球边缘网络无状态自治，CDN 与安全数据面转发全程未受影响；但承载日志与实时分析的 `Kafka` 和 `ClickHouse` 仅部署于 `PDX-04` 未纳入三中心高可用集群，且部分高可用控制面服务对它们存在未优雅降级的强依赖（混沌演练此前从未测试整座 `PDX-04` 完全下线），导致客户 Dashboard、API、`Logpush` 与 Analytics 长时间中断，印证了可观测聚合底座与控制面依赖须跨设施解耦并开展整站断电演练（`OBS-08`、`OBS-11`）[[22]](https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/)。

---

## 第 5 章 · 破窗排障决策树与本机应急诊断工具箱

当你在凌晨收到异构云 DMS 哨兵发来的“`Watchdog` 超过 `180 s` 断流”语音寻呼，或者客服群已经炸锅而中心 Grafana 面板却显示一片诡异的水平绿线与 `0` 条告警时，前 `180 s` 的指挥决策直接决定了 MTTR 是二十分钟还是六个小时。

![面板归零或全绿时按心跳、网段与本机探针分流](assets/05-meta-monitoring-plane/fig-09.svg)

顺着图 9 的三路破窗分流树，立即放弃刷新中心大盘的执念，切换带外 CLI 工具箱直取一手现场信号：

1. **第一步（`0–60 s`）：核对异构云 `Watchdog` 与 `5` 点黑盒拨测矩阵**：在异构云极简元监控页面或手机端查看 `dms_last_heartbeat_timestamp_seconds` 与 `5` 个独立 POP 的 `probe_success`。若心跳断流且 `≥3/5 POP` 同时报连接超时或 DNS `SERVFAIL`，当场定性为全区出口、权威 DNS 或主干网级故障，立即通过手机蜂窝网推送纯静态 Status Page 进入“Investigating（调查中）”状态；若 `5` 个外部 POP 拨测业务全部 `200 OK`、唯独 `Watchdog` 断流，则定性为内部监控流水线自身卡死（Prometheus OOM、TSDB 磁盘写满或 Alertmanager 出口证书过期）。
2. **第二步（`60–120 s`）：FIDO2 硬件密钥直登独立管理 ASN 跳板**：拔掉卡死的企业统一 VPN，插上硬件安全密钥直连带外管理网跳板，用静态 `/etc/hosts.oob` 核查 Alertmanager 三可用区 Gossip 环与 Prometheus 本机自检接口 [[9]](https://github.com/prometheus/alertmanager/blob/main/docs/high_availability.md) [[14]](https://prometheus.io/docs/guides/node-exporter/)：

```bash
# 1. 经独立管理 ASN 跳板（FIDO2 硬件密钥认证，零企业 SSO / 零内部 DNS 依赖）登录监控宿主机
ssh -i ~/.ssh/id_ed25519_sk -o StrictHostKeyChecking=accept-new sre-breakglass@198.51.100.11

# 2. 不经过任何反向代理，本机环回直查 Prometheus 引擎存活、TSDB 写错与规则组评估卡死指标
curl -sf http://127.0.0.1:9090/-/healthy && \
curl -sf http://127.0.0.1:9090/metrics | grep -E \
  '^(prometheus_tsdb_head_samples_appended_total|prometheus_rule_evaluation_failures_total|prometheus_notifications_dropped_total)'

# 3. 核查本机 Alertmanager 9094 端口 SWIM Gossip 集群存活节点数与 nflog 积压状态
amtool --alertmanager.url=http://127.0.0.1:9093 cluster show
curl -sf http://127.0.0.1:9093/metrics | grep -E \
  '^(alertmanager_cluster_members|alertmanager_cluster_failed_peers|alertmanager_notifications_failed_total)'
```

3. **第三步（`120–180 s`）：中心可观测全灭时，直抓业务宿主机 `:9100` 与本地黑匣子 WAL**：若中心 Prometheus / Mimir 因共享存储故障彻底不可用，直接跳上目标核心网关宿主机，用一行零依赖脚本在 `5 s` 间隔内对本机 Node Exporter（`:9100`）做两次快照差分，当场算出网卡丢包率、TCP 重传率与 CPU 饱和度 [[14]](https://prometheus.io/docs/guides/node-exporter/)：

```bash
# 中心 TSDB 全挂时的单机 5 秒差分急救脚本：直读 :9100 定位网卡拥塞丢包与 TCP 重传风暴
python3 - <<'EOF'
import time, urllib.request

def snap():
    raw = urllib.request.urlopen("http://127.0.0.1:9100/metrics", timeout=2).read().decode()
    out = {}
    for ln in raw.splitlines():
        if ln.startswith(("node_netstat_Tcp_RetransSegs ", "node_netstat_Tcp_OutSegs ",
                          "node_network_receive_drop_total{", "node_load1 ")):
            k, v = ln.rsplit(" ", 1)
            out[k] = float(v)
    return out

s1 = snap(); time.sleep(5.0); s2 = snap()
out_segs = max(1.0, s2.get("node_netstat_Tcp_OutSegs", 0) - s1.get("node_netstat_Tcp_OutSegs", 0))
retrans = s2.get("node_netstat_Tcp_RetransSegs", 0) - s1.get("node_netstat_Tcp_RetransSegs", 0)
rx_drop = sum(s2[k] - s1.get(k, 0) for k in s2 if k.startswith("node_network_receive_drop_total{"))
print(f"load1={s2.get('node_load1', 0):.2f} | 5s TCP retrans={retrans/out_segs:.2%} | rx_drop/s={rx_drop/5.0:.1f}")
EOF
```

拿到确凿重传率与硬件指标止血恢复后，切记检查各节点 OTel Collector 的 `file_storage` 目录积压水位，确认回放按预设的 `2.5x` 限速倍率在 `1.90 h` 内平缓进行（`sending_queue` 本身没有倍率参数，限速要靠导出端或网关另行配置），严禁手动清空队列丢弃事故现场数据或放开无上限并发冲垮刚恢复的时序集群。

---

## 第 6 章 · Runbook：观测独立故障域、反转心跳与带外逃生巡检清单

每季度混沌演练或新建核心可用区评审时，逐条对照执行以下 12 项量化门禁检查：

- [ ] **1. 核算监控平面共因耦合因子 $`\beta`$ 与条件失明率**：审查 Grafana、Prometheus、Alertmanager 与生产集群是否共用 CNI、CoreDNS、NAT 或企业 SSO；要求元监控平面跨异构云与独立 ASN 部署（`β -> 0`，条件失明率 `<= 0.50%`，严禁留在 `85.02%` 的同集群裸奔态）。
- [ ] **2. 配置端到端常亮 `Watchdog` 永真规则**：核查 Prometheus 规则文件是否包含 `expr: vector(1)`（`interval: 15s`，无 `for` 延迟）及 `prometheus_rule_evaluation_failures_total` 自检告警；覆盖率 `= 100%`。
- [ ] **3. 置顶锁定 Alertmanager 心跳专道并豁免静默/抑制**：检查 `alertmanager.yml` 中 `routes[0]` 是否匹配 `alertname = "Watchdog"` 且设 `group_wait: 0s`、`repeat_interval: 60s`、`continue: false`；`inhibit_rules` 误命中 `Watchdog` 条数 `= 0`。
- [ ] **4. 演练异构云 DMS 哨兵 `180 s` 反转寻呼与双向互监**：临时利用 `iptables` 阻断生产 Alertmanager 出向 `Watchdog` Webhook；异构云哨兵必须在 `<= 180 s` 内通过独立 PSTN 语音/短信通道触发 `P0` 寻呼，且哨兵自身反向存活监控完好。
- [ ] **5. 校准外部多探测点（Multi-POP）`k-of-n` 法定人数**：执行 `python3 tools/arith.py probe_quorum 3 5 0.02 0.85` 核验 `5` 个异构运营商探测点的判决阈值；强制采用 `k = 3` 多数派（单轮误报率 `0.0078%`，真故障漏报率 `<= 2.66%`），清退 `k=1`（误报 `9.61%`）与 `k=5`（漏报 `55.63%`）。
- [ ] **6. 补齐业务抓取防空向量保护（`up` 与 `absent`）**：扫描全体 `rate()` 错误率告警规则；凡未配套 `avg by (job) (up) < 0.5` 与关键任务 `absent(up{job="..."}) == 1` 的核心服务占比 `= 0%`，杜绝全挂断数后告警假恢复。
- [ ] **7. 验证 Prometheus 双副本直推三可用区 Alertmanager 且剥离副本标**：检查 `prometheus.yml` 的 `alertmanagers.static_configs` 是否显式列出全部 `3` 个可用区静态 IP（严禁挂单点 LB），且 `alert_relabel_configs` 已 `labeldrop` 副本标签；检查 `amtool cluster show` 确认 `9094` 端口存活成员 `= 3`、失败节点 `= 0`。
- [ ] **8. 开通 Grafana 与排障平台破窗本地应急凭证（Break-Glass Auth）**：在断开企业统一 OIDC/SSO 网络的演练条件下测试应急登录；预置硬件密钥保护的本地只读应急管理员登录成功率 `= 100%`（杜绝 `401/504` 锁门）。
- [ ] **9. 巡检独立管理 ASN 跳板、静态 IP 表与物理门禁离线逃生**：使用手机热点配 FIDO2 硬件密钥直连带外管理网跳板；`/etc/hosts.oob` 静态资产表同步滞后 `< 24 h`，核心机房联网门禁断电/断网时机械钥匙或离线授权可用率 `= 100%`。
- [ ] **10. 核算节点本地黑匣子 WAL 容量与回放限速倍率**：运行 `python3 tools/arith.py wal_disk <disk_gib> <raw_mib_s> 1 2.5` 审计采集器 `file_storage` 配额；要求中心断网缓冲续航 `>= 2.0 h`（`20 MiB/s` 下 `50 GiB` 只有 `0.71 h`，达标需约 `141 GiB` 或先降落盘流速），且恢复期导出限速锁死在 `<= 2.5x` 常态吞吐。
- [ ] **11. 增设自动化扩缩容与切流器的“遥测缺数熔断”**：审查 HPA、自定义弹性伸缩与自动摘流控制器在 Prometheus 返回空向量或样本丢失 `> 20%` 时的行为；强制退化为静态保持态（Fail-Static），违规盲目扩缩容控制器数 `= 0`。
- [ ] **12. 实战演练主云全封禁下的异构静态 Status Page `60 s` 发布**：在完全断绝办公网、企业 SSO 与主云控制台访问权限的红蓝演练中，由值班员通过手机蜂窝网推送静态状态公告；从敲下命令到全球双 Anycast DNS 边缘刷新可见耗时 `<= 60 s`。

---

## 延伸阅读

1. **单机与网关层采集器有界内存门禁与本地持久化队列** → 回读 `OBS-03`（采集网关流水线与背压控制）。
2. **分布式时序底座多可用区读写分片、块去重与扇出保护** → 跳读 `OBS-08`（分布式时序底座架构）。
3. **全球边缘 DNS/TLS 分段计时与真实用户体验（RUM）多数派判据** → 参看 `OBS-13`（黑盒拨测与真实用户体验）。
4. **全书排障清单总表与监控失明案例库** → 翻阅 `OBS-21`；物理带外 BGP 组网、FIDO2 硬件密钥与事故指挥机制分别见 [`SRE-Network`](https://zyaochen.github.io/sre-network/)、[`SRE-Security`](https://zyaochen.github.io/sre-security/) 与 [`SRE-RunBook`](https://zyaochen.github.io/sre-runbook/)。

## 参考文献

[1] Betsy Beyer, Chris Jones, Jennifer Petoff, Niall Richard Murphy. *Site Reliability Engineering: How Google Runs Production Systems — Chapter 10: Practical Alerting from Time-Series Data* (2016) [https://sre.google/sre-book/practical-alerting/](https://sre.google/sre-book/practical-alerting/)

[2] Betsy Beyer, Niall Richard Murphy, David K. Rensin, Kent Kawahara, Stephen Thorne. *The Site Reliability Workbook — Chapter 5: Alerting on SLOs* (2018) [https://sre.google/workbook/alerting-on-slos/](https://sre.google/workbook/alerting-on-slos/)

[3] Colm MacCárthaigh. *Workload Isolation Using Shuffle-Sharding*, Amazon Builders' Library (2019) [https://builder.aws.com/content/3F06NpJ8YeoIGP8VHTw4n81pFn8/workload-isolation-using-shuffle-sharding](https://builder.aws.com/content/3F06NpJ8YeoIGP8VHTw4n81pFn8/workload-isolation-using-shuffle-sharding)

[4] Becky Weiss, Mike Furr. *Static Stability Using Availability Zones*, Amazon Builders' Library (2019) [https://builder.aws.com/content/3K9SiqiJ369TGkkGzqPM95BuYWI/static-stability-using-availability-zones](https://builder.aws.com/content/3K9SiqiJ369TGkkGzqPM95BuYWI/static-stability-using-availability-zones)

[5] International Electrotechnical Commission. *IEC 61508-6: Functional Safety of Electrical/Electronic/Programmable Electronic Safety-Related Systems — Annex D: Common Cause Failure β-Factor Model* (2010) [https://webstore.iec.ch/en/publication/5520](https://webstore.iec.ch/en/publication/5520)

[6] Prometheus Authors. *Alerting Rules & Evaluation Interval Configuration* (2024) [https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)

[7] Prometheus Operator Authors. *kube-prometheus General Runbooks: Watchdog (Dead Man's Switch)* (2024) [https://runbooks.prometheus-operator.dev/runbooks/general/watchdog/](https://runbooks.prometheus-operator.dev/runbooks/general/watchdog/)

[8] Prometheus Authors. *Alertmanager Configuration Specification (`route`, `inhibit_rules`, `webhook_configs`)* (2024) [https://prometheus.io/docs/alerting/latest/configuration/](https://prometheus.io/docs/alerting/latest/configuration/)

[9] Prometheus Authors. *High Availability* (Alertmanager docs, 2025) [https://github.com/prometheus/alertmanager/blob/main/docs/high_availability.md](https://github.com/prometheus/alertmanager/blob/main/docs/high_availability.md)

[10] Abhinav Das, Indranil Gupta, Ashish Motivala. *SWIM: Scalable Weakly-Consistent Infection-Style Process Group Membership Protocol*, IEEE International Conference on Dependable Systems and Networks (DSN) (2002) [https://ieeexplore.ieee.org/document/1028914](https://ieeexplore.ieee.org/document/1028914)

[11] HashiCorp. *memberlist: Go Library for Gossip-Based Cluster Membership and Failure Detection* (2024) [https://github.com/hashicorp/memberlist](https://github.com/hashicorp/memberlist)

[12] Prometheus Authors. *Blackbox Exporter: Probing Endpoints over HTTP, HTTPS, DNS, TCP, ICMP and gRPC* (2024) [https://github.com/prometheus/blackbox_exporter](https://github.com/prometheus/blackbox_exporter)

[13] OpenTelemetry Authors. *OpenTelemetry Collector File Storage Extension (`file_storage`) for Persistent Queues* (2024) [https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/extension/storage/filestorage](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/extension/storage/filestorage)

[14] Prometheus Authors. *Monitoring Linux Host Metrics with the Node Exporter* (2024) [https://prometheus.io/docs/guides/node-exporter/](https://prometheus.io/docs/guides/node-exporter/)

[15] Distributed Management Task Force (DMTF). *DSP0266: Redfish Specification* [https://www.dmtf.org/standards/redfish](https://www.dmtf.org/standards/redfish)

[16] W3C & FIDO Alliance. *Web Authentication: An API for Accessing Public Key Credentials Level 2 (WebAuthn / FIDO2)* (2021) [https://www.w3.org/TR/webauthn-2/](https://www.w3.org/TR/webauthn-2/)

[17] Rob Enns, Martin Bjorklund, Juergen Schoenwaelder, Andy Bierman. *RFC 6241: Network Configuration Protocol (NETCONF)* (IETF, 2011) [https://datatracker.ietf.org/doc/html/rfc6241](https://datatracker.ietf.org/doc/html/rfc6241)

[18] Amazon Web Services. *Summary of the Amazon S3 Service Disruption in the Northern Virginia (US-EAST-1) Region* (2017) [https://aws.amazon.com/message/41926/](https://aws.amazon.com/message/41926/)

[19] Laura Nolan, Slack Engineering. *Slack's Outage on January 4th, 2021* (2021) [https://slack.engineering/slacks-outage-on-january-4th-2021/](https://slack.engineering/slacks-outage-on-january-4th-2021/)

[20] Santosh Janardhan. *More Details About the October 4 Outage*, Meta Engineering Blog (2021) [https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)

[21] Amazon Web Services. *Summary of the AWS Service Event in the Northern Virginia (US-EAST-1) Region* (2021) [https://aws.amazon.com/message/12721/](https://aws.amazon.com/message/12721/)

[22] Matthew Prince. *Post-Mortem on Cloudflare Control Plane and Analytics Outage*, The Cloudflare Blog (2023) [https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/](https://blog.cloudflare.com/post-mortem-on-cloudflare-control-plane-and-analytics-outage/)

[23] Heather Adkins, Betsy Beyer, Paul Blankinship, Piotr Lewandowski, Ana Oprea, Adam Stubblefield. *Building Secure and Reliable Systems — Chapter 17: Crisis Management*（Matt Linton with Nick Soda and Gary O'Connor）(2020) [https://google.github.io/building-secure-and-reliable-systems/raw/ch17.html](https://google.github.io/building-secure-and-reliable-systems/raw/ch17.html)

[24] Joe Abley, Kurt Erik Lindqvist. *RFC 4786: Operation of Anycast Services* (IETF, 2006) [https://datatracker.ietf.org/doc/html/rfc4786](https://datatracker.ietf.org/doc/html/rfc4786)

---

上一篇：[OBS-04｜信号与采集｜eBPF 零侵入遥测工程：Socket/uprobe 协议解析、RingBuf 吞吐边界、TLS 明文捕获与探针开销门禁](./04-ebpf-zero-code-telemetry.md) · [目录](./README.md) · 下一篇：[OBS-06｜时序与高基数｜时序引擎内部解剖：Gorilla 双重增量与 XOR 压缩、倒排索引（Postings）、WAL 回放内存峰值与块合并](./06-tsdb-gorilla-internals.md)

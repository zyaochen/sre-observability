# OBS-13｜日志与链路｜黑盒拨测与真实用户体验（RUM）：服务端绿灯而用户白屏、全球探测多数派判据、DNS/TLS 分段计时与前端归因

> 🎯 **这篇文档解决什么问题**：网关 `5xx` 错误率维持 `0.00%`、微服务 P99 低至 `18 ms`、SLO 大盘全绿 `100.00%`，社媒却刷满“连接超时”与“白屏”——只要 BGP 劫持、权威 DNS `SERVFAIL`、CDN 边缘 TLS 过期、省级运营商黑洞或前端主包 `SyntaxError` 把请求拦在源站门外，服务端监控的分子分母便同步归零。本文从信号保真与口径维度拆解该盲区，给出跨异构云与独立 ASN 的双层拨测（`blackbox_exporter` + Playwright）、$`k\text{-of-}n`$ 多数派算术（`5` 取 `3` 误报 `0.0078%`、漏报 `2.66%`）、W3C `Navigation Timing` 六段计时、合成流量四层沙箱（`X-Synthetic-Probe`），以及浏览器 RUM、跨域 `traceparent` / `Timing-Allow-Origin` 合龙与区域 QPS 骤跌 `40%` 检测。
>
> 使用方式：查“源站全绿但用户失联”读第 1 章；设计多 POP 拨测与多数派阈值读第 2 章；拆解分段计时与防脏写沙箱读第 3 章；打通 RUM 与跨域 `traceparent` 读第 4 章；排障按第 5 章决策树与第 6 章 12 项 Runbook 执行。

## 导读 · 先给结论

前十二篇的白盒遥测体系暗含一个隐式前提：数据包已穿过公网路由、递归 DNS、CDN 边缘与浏览器 JS 引擎抵达源站网卡。一旦故障卡在机房门外，仅盯源站便会落入口径失真。核心结论有五条：

1. **服务端成功率是以“请求抵达网关”为条件的概率估计，前置断流会让源站维持 `100.00%` 假绿灯**：`1 - (5xx / total)` 仅统计幸存流量；2021 年 Meta 权威 DNS 随 BGP 撤销下线 [[4]](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)、边缘证书过期或前端抛 `SyntaxError` 时，API 调用跌至 `0 次`，`0 个错误请求` 令错误率恒为 `0.00%` [[1]](https://sre.google/sre-book/monitoring-distributed-systems/) [[2]](https://sre.google/workbook/implementing-slos/)。
2. **多点拨测须脱离同云与同 ASN，用 `5` 取 `3` 多数派兼顾 `0.0078%` 低误报与 `< 60 s` 检出**：单点偶发抖动 $`p = 2\%`$、真故障检出率 $`d = 85\%`$ 下，`1-of-5` 单轮误报 `9.6079%`（双轮仍年误报 `19,408 次`），`5-of-5` 漏掉 `55.63%` 真实故障；取 `3-of-5` 配 `15 s` 双轮确认，年误报仅 `0.01 次`，叠区域 `3` 取 `2` 可在约 `1 min` 内捕获局部黑洞 [[3]](https://sre.google/workbook/alerting-on-slos/) [[10]](https://github.com/prometheus/blackbox_exporter)。
3. **协议探针与无头浏览器分层编排，写流量经四层沙箱硬隔离**：`blackbox_exporter` 单次探测按量级示意约 `2 MiB` RAM、`< 2 ms` CPU（未经实测，以自测为准），跑 `15 s` 高频协议扫描 [[10]](https://github.com/prometheus/blackbox_exporter)；Playwright 单实例按量级示意约占 `350 MiB` RAM（`175 倍`）与 `1.2 s` CPU [[12]](https://playwright.dev/docs/intro)，按 `60 s` 跑核心事务，凭 HMAC 签名的 `X-Synthetic-Probe` 与 `tenant_id=0` 阻断扣款、发货与数仓污染。
4. **跨域 `traceparent` 贯通须先放行 CORS 预检与 `Timing-Allow-Origin`**：跨域 `fetch` 塞入 `traceparent` 会触发 `OPTIONS` 预检 [[17]](https://www.w3.org/TR/trace-context/) [[19]](https://fetch.spec.whatwg.org/#http-cors-protocol)，网关漏配 `Access-Control-Allow-Headers: traceparent` 会直接阻断下单请求；CDN 漏配 `Timing-Allow-Origin` 则会将跨域 DNS/TLS/TTFB 明细全数抹零 [[14]](https://www.w3.org/TR/resource-timing/)。
5. **黑盒管凌晨兜底，RUM 管真机长尾，区域黑洞靠周同比流量跌落 `40%` 封口**：合成探针测不出低端机主线程卡顿（`INP > 200 ms`）[[20]](https://web.dev/articles/vitals) [[21]](https://w3c.github.io/long-animation-frames/)；而省级路由黑洞吞没 RUM 信标时，唯有网关按 GeoIP + ASN 的周同比流量显著下降（如跌 `40%`）能及时报警 [[1]](https://sre.google/sre-book/monitoring-distributed-systems/) [[3]](https://sre.google/workbook/alerting-on-slos/)。

![五道前置屏障拦截请求，源站 5xx 错误率恒为 0.00%](assets/13-synthetic-rum-blackbox/fig-01.svg)

---

## 第 1 章 · “零请求等于零错误”：服务端白盒 SLI 的五道前置盲区

生产事故复盘中最令研发团队费解的一幕是：值班群已被客服升级工单淹没，而源站 Ingress Nginx、Envoy 与业务微服务的可用性看板依然整齐停在 `100.00%`，HTTP `5xx` 错误率恒为 `0.00%`。白盒监控并未算错算式，真正的根源在于观测点的空间位置决定了样本总体（Sample Population）的边界 [[1]](https://sre.google/sre-book/monitoring-distributed-systems/) [[2]](https://sre.google/workbook/implementing-slos/)。

### 1.1 条件概率陷阱：为什么网关 `1 - 5xx/total` 测不到死在半路的请求

绝大多数团队在 Prometheus 中定义的服务端可用性 SLI（Service Level Indicator）采用请求成功率口径（详见 `OBS-09`）：

$$
\text{SLI}_{\text{origin}} = 1 - \frac{\sum \text{rate}(\text{http\_requests\_total}\{\text{status}\sim\text{"5.."}\}[5\text{m}])}{\sum \text{rate}(\text{http\_requests\_total}[5\text{m}])}
$$

用概率论审视这条公式便会发现，它测量的根本并非用户视角的端到端成功概率 $`P(\text{Success})`$，而是在事件 $`A = \{\text{客户端数据包成功穿过公网与边缘并被源站网关接收}\}`$ 已经发生前提下的条件概率 $`P(\text{Origin\_2xx\_3xx\_4xx} \mid A)`$ [[2]](https://sre.google/workbook/implementing-slos/)。真实的端到端用户可用性必须写成全链路乘法展开：

$$
P(\text{User\_Success}) = P(\text{BGP\_Reach}) \cdot P(\text{DNS\_OK} \mid \text{BGP}) \cdot P(\text{TLS\_Edge\_OK} \mid \text{DNS}) \cdot P(\text{JS\_Boot\_OK} \mid \text{TLS}) \cdot P(\text{Origin\_OK} \mid A)
$$

对照图 1 的五步请求路径，只要前四项中有任何一项在全局跌向 `0%`，源站网关收到的请求总量就会归零（或在局部区域故障时成比例缩水，剩余抵达源站的健康区域流量照常返回 `200`）。当全局流量归零时，PromQL 中 `0 / 0` 产生 `NaN` 空向量，未加空向量保护的告警规则保持静默（见 `OBS-05` 第 1.3 节）；当某个省级运营商流量归零而其余省份正常时，源站总 QPS 仅少了一块，`0 个错误请求` 除以剩余正常请求，算出的服务端 SLI 依旧是刺眼的 `100.00%`。

### 1.2 五类前置阻断故障解剖：从 BGP 劫持、权威 DNS 断链到 JS 白屏

按协议与加载次序自下而上，图 1 的五道屏障对应五类典型事故：

1. **BGP 劫持、路由撤销与省级黑洞（抵达源站 `0%`）**：域间路由靠 BGP-4 交换前缀可达性 [[6]](https://www.rfc-editor.org/info/rfc4271/)。上游泄露更长掩码或光缆中断引发省际黑洞时，`TCP SYN` 半途静默丢弃，源站无任何日志。2021 年 10 月 4 日 Meta 断网时，一条用于评估全球骨干网容量的维护命令意外断开了全部骨干连接（审计工具的缺陷没能拦下），边缘机房的权威 DNS 服务器随即判定自身不健康并撤回 BGP 通告，外部网络再也找不到 Meta 的服务器，全球连入流量归零 [[4]](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)。
2. **权威 DNS 委派断裂、DNSSEC 过期或 `SERVFAIL`（解析失败 `100%`）**：客户端首跳须向本地递归器查域名 [[7]](https://www.rfc-editor.org/info/rfc1035/)。若 TLD 胶水记录错位、DNSSEC `RRSIG` 失效或权威 NS 不可达，缓存过期后统一返回 `SERVFAIL`，终端止步域名寻址，连入源站比例为 `0%` [[4]](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/) [[7]](https://www.rfc-editor.org/info/rfc1035/)。
3. **Anycast CDN 边缘 TLS 过期、OCSP 失效或边缘故障**：流量由边缘节点终结 TLS 1.3 握手 [[8]](https://www.rfc-editor.org/info/rfc8446/)。若边缘漏刷证书、漏拼中间 CA 或 `Must-Staple` 的 OCSP 装订过期 [[9]](https://www.rfc-editor.org/info/rfc6066/)，`ClientHello` 在边缘即断连。2021 年 6 月 8 日 Fastly 一处 5 月 12 日随部署引入的边缘软件缺陷被一次合法的客户配置变更触发，其 `85%` 的网络返回错误，`49` 分钟内 `95%` 的网络恢复正常 [[5]](https://www.fastly.com/blog/summary-of-june-8-outage)。
4. **入口 HTML 返 `200`，前端 JS 破损致渲染白屏（API 调用 `0 次`）**：SPA 入口 `index.html` 返 `200`，但若发布错位令 `app.8f3c1a.js` 返 `404`，或未转译语法在旧 WebKit 抛 `SyntaxError`，根组件挂载前即退出。用户面对白屏，后端 API 调用为 `0 次`，网关 `200` 率 `100.00%`、`5xx` 率 `0.00%`。
5. **WAF 误封或 CORS 预检拦截（`403` / 预检失败）**：WAF 误封移动 NAT 段返 `403`，或网关漏配跨域头令浏览器在 `OPTIONS` 阶段阻断 `POST` [[19]](https://fetch.spec.whatwg.org/#http-cors-protocol)，微服务 RED 面板毫无感知。

穿透这五层屏障需靠外部双防线：黑盒拨测在凌晨无流量时按秒级巡检全球链路，真实用户体验监控（RUM）在真实终端内采集渲染与交互指标 [[1]](https://sre.google/sre-book/monitoring-distributed-systems/)。

---

## 第 2 章 · 全球多点黑盒拨测架构与 $`k\text{-of-}n`$ 多数派判据算术

黑盒拨测用确定性请求从外部模拟用户走完 DNS、TCP、TLS、HTTP 乃至 DOM 渲染 [[1]](https://sre.google/sre-book/monitoring-distributed-systems/) [[10]](https://github.com/prometheus/blackbox_exporter)。工程上须避开两个极端：部署在生产 VPC 隔壁测不出公网与权威 DNS 死点；或在公网采用“任一超时即寻呼”，被跨境偶发毛刺拖入告警疲劳 [[3]](https://sre.google/workbook/alerting-on-slos/)。

### 2.1 异构 POP 拓扑设计：脱离同云、同 ASN 与 VPC 私有递归 DNS

探针选址（POP）须守住三条物理隔离准则（延续 `OBS-05` 零共因耦合原则）：

1. **脱离生产同云与同自治系统号（ASN）**：如图 2 所示，全球五点覆盖欧陆法兰克福 POP（`AS3320`）、北美弗吉尼亚 POP（`AS7018`）、亚太新加坡与东京（`AS7473` / `AS2516`）与南美圣保罗 POP（`AS28573`），跨越不同一级运营商骨干网以暴露单海缆或单 ISP 路由泄露 [[6]](https://www.rfc-editor.org/info/rfc4271/)。
2. **绕过 VPC 私有缓存 DNS，直查公共递归与权威 NS**：云主机默认 `/etc/resolv.conf` 指向元数据解析器（如 `169.254.169.253`）会短路同云域名。探针须显式指定公共/运营商递归 DNS，并单设直查权威 NS 专道，在缓存过期前提前捕获委派断裂 [[7]](https://www.rfc-editor.org/info/rfc1035/) [[10]](https://github.com/prometheus/blackbox_exporter)。
3. **新建连接，关闭 HTTP Keep-Alive 与 TLS 会话复用**：长连接复用与 TLS 1.3 会话票据 [[8]](https://www.rfc-editor.org/info/rfc8446/) 会掩盖权威 DNS 挂死、防火墙拦新 `SYN` 或新握手证书刚过期（旧连接仍返 `200`），每次探测应完整重走 DNS、三次握手与 TLS 协商。

![异构五点拨测跨运营商独立汇聚，60 s 内锁定区域黑洞](assets/13-synthetic-rum-blackbox/fig-02.svg)

如图 2 所示，5 个 POP 探测指标统一由异构云 TSDB 独立拉取裁决，确保源站全灭时告警引擎 `100%` 在线。

### 2.2 $`k\text{-of-}n`$ 多数派（Quorum）判据算术：用二项分布消灭公网毛刺

公网跨境链路天然存在尾延迟与瞬时丢包：海底光缆路由收敛、IXP 互联网交换中心微突发或本地递归 DNS 偶发重传，都会令单个正常 POP 出现约 $`p = 2\%`$（`0.02`）的单次探测超时假阳性；反过来，当源站边缘或权威 DNS 真正发生严重故障时，受 Anycast 就近路由或残余 DNS 缓存影响，单个 POP 当轮立即检出故障的概率也并非 `100%`，典型单点检出率约为 $`d = 85\%`$（`0.85`）。

设有 $`n`$ 个网络路径相互独立的异构 POP，规定当同一评估窗口内至少有 $`k`$ 个 POP 探测失败（$`1 \le k \le n`$）时判定为全局故障。根据独立伯努利试验的二项分布（对应本书复算工具 `tools/arith.py probe_quorum`）：

- **单轮全局误报率 $`P_{\text{FA}}(k, n, p)`$**（目标实际健康，但恰有 $`\ge k`$ 个探针同时偶发抖动超时）：

$$
P_{\text{FA}}(k, n, p) = \sum_{i=k}^{n} \binom{n}{i} p^i (1 - p)^{n - i}
$$

- **单轮真故障漏报率 $`P_{\text{MD}}(k, n, d)`$**（目标实际故障，但检出失败的探针数不足 $`k`$ 个）：

$$
P_{\text{MD}}(k, n, d) = \sum_{i=0}^{k-1} \binom{n}{i} d^i (1 - d)^{n - i}
$$

取全球标准五点布局 $`n = 5`$、单点偶发假阳性率 $`p = 2\%`$、真故障单点检出率 $`d = 85\%`$，并用 `15 s` 探测周期（全年共 $`365 \times 86,400 / 15 = 2,102,400`$ 轮）叠加连续 `2` 轮失败确认（PromQL `for: 15s`：规则组每 `15 s` 评估一次，条件首次成立记为 pending，第 `2` 次评估仍成立即触发；加上抓取对齐总检出时间 `< 60 s`，双轮独立误报概率为 $`P_{\text{FA}}^2`$）逐档复算：

```bash
# 使用本书算术脚本精确复算 k=1..5 五档法定人数下的单轮误报率与真故障漏报率
for k in 1 2 3 4 5; do
  printf "k=%d-of-5 -> " "$k"
  python3 tools/arith.py probe_quorum "$k" 5 0.02 0.85
done
# 输出：
# k=1-of-5 -> false alarm 9.6079%, missed detection 0.01%
# k=2-of-5 -> false alarm 0.3842%, missed detection 0.22%
# k=3-of-5 -> false alarm 0.0078%, missed detection 2.66%
# k=4-of-5 -> false alarm 0.0001%, missed detection 16.48%
# k=5-of-5 -> false alarm 0.0000%, missed detection 55.63%
```

![五点拨测 5 取 3，误报 0.0078% 且漏报 2.66%](assets/13-synthetic-rum-blackbox/fig-03.svg)

对照图 3 的五档算术结果，三条工程边界清晰分明：

1. **`1-of-5`（`k=1`）易引发告警疲劳**：单点 `2%` 抖动并联后单轮误报放大至 $`1 - 0.98^5 = \mathbf{9.6079\%}`$（漏报 `0.01%`）。即便加连续 `2` 轮确认（$`0.096079^2 \approx 0.9231\%`$），`15 s` 周期下全年仍会产生 `19,408 次/年` 假寻呼（日均 `53` 次）。`2-of-5`（`k=2`）单轮误报 `0.3842%`、漏报 `0.22%`，双轮确认年误报 `31.0 次/年`，仅宜作低优工单预警（Warning）。
2. **`5-of-5`（`k=5`）与 `4-of-5`（`k=4`）漏掉真实故障**：全挂才报（`k=5`）单轮误报虽为 `0.0000%`（年误报 `0.00 次/年`），但任一 POP 命中残余缓存返 `200` 即压制告警，单轮漏报高达 $`1 - 0.85^5 = \mathbf{55.63\%}`$；`4-of-5`（`k=4`，误报 `0.0001%`、年误报 `0.00 次/年`）漏报亦达 `16.48%`。
3. **推荐配置 `3-of-5`（`k=3` 简单多数派）**：单轮误报压低三个数量级至 `0.0078%`，真故障漏报仅 `2.66%`；叠连续 `2` 轮（`for: 15s`）确认后双轮误报 $`6.0 \times 10^{-9}`$，年误报仅 `0.01 次/年`，端到端检出耗时控制在 `< 60 s`（探测超时 `5 s` + 抓取间隔 `15 s` + `for` 窗口 `15 s` + 规则评估间隔 `15 s`，最坏约 `50 s`）。

若故障仅为亚太区域运营商黑洞（如图 2 仅新加坡 `AS7473` 与东京 `AS2516` 超时），全局 `5` 取 `3` 凑不够票数。解法是在核心大区各铺 $`n_{\text{reg}} = 3`$ 个本地异构 ISP POP，叠一条区域 `3` 取 `2` 规则：`python3 tools/arith.py probe_quorum 2 3 0.02 0.85` 给出单轮误报 `0.1184%`、漏报 `6.08%`，连续 `3` 轮（`for: 30s`，总检出约 `1 min`）确认后年误报低至 `0.0035 次/年`。

### 2.3 双层拨测协同：轻量 `blackbox_exporter` 与无头 Playwright 的开销边界

拨测执行器分两层：基于 Go `net/http/httptrace` [[11]](https://pkg.go.dev/net/http/httptrace) 的协议探针 `blackbox_exporter`（`v0.25`）[[10]](https://github.com/prometheus/blackbox_exporter)，与驱动真实 Chromium 的无头浏览器 Playwright（`v1.48`）[[12]](https://playwright.dev/docs/intro)。

![轻量协议拨测兜底秒级连通性，无头浏览器捕获渲染死锁](assets/13-synthetic-rum-blackbox/fig-04.svg)

图 4 对比了二者的资源与覆盖边界：

- **纯协议拨测（`blackbox_exporter`）**：单次探测按量级示意约 `2 MiB` RAM、`< 2 ms` CPU（未经实测），按 `15 s / POP` 高频轮询全量端点与证书水位 [[10]](https://github.com/prometheus/blackbox_exporter)；但不执行 JS，入口 HTML 返 `200` 的前端白屏无法检出。
- **全量浏览器拨测（Playwright）**：单实例按量级示意约常驻 `350 MiB`（膨胀 `175 倍`）、单次耗 `1.2 s` CPU（未经实测）[[12]](https://playwright.dev/docs/intro)；若高频全量开启，探针自身 CPU 节流排队会造成假慢误报。
- **双层协同（省 `90%` RAM）**：`15 s` 协议层兜底连通性，仅抽 `3–5` 条营收主路径按 `60 s` 跑 Playwright，常态节省 `90%` RAM 且关键交互全覆盖。

生产级 `blackbox_exporter` 配置与 Prometheus 多数派规则如下 [[6]](https://www.rfc-editor.org/info/rfc4271/) [[10]](https://github.com/prometheus/blackbox_exporter)：

```yaml
# 1. blackbox.yml —— 强制冷连接、TLS 强校验与业务载荷断言（blackbox_exporter v0.25+）
modules:
  https_cold_edge_check:
    prober: http
    timeout: 5s
    http:
      method: GET
      preferred_ip_protocol: "ip4"
      ip_protocol_fallback: false          # 只用 ip4 地址：目标没有 A 记录时直接判失败，不改用 AAAA；双栈须分设两个 module 独立测！
      follow_redirects: true               # v0.20 起 no_follow_redirects 已更名为 follow_redirects
      fail_if_ssl: false
      fail_if_not_ssl: true                # 若被劫持降级到明文 HTTP 立即判失败
      headers:
        Cache-Control: "no-cache, no-store"
        Connection: "close"                # 显式声明不复用连接（blackbox_exporter 本身已对每次探测禁用 Keep-Alive）
        User-Agent: "SRE-Blackbox-Probe/1.0 (+https://status.example.com)"
      valid_http_versions: ["HTTP/1.1", "HTTP/2.0"]
      valid_status_codes: [200]            # 严禁把 3xx/401/403 放进默认健康码
      fail_if_body_not_matches_regexp:
        - '"status"\s*:\s*"ok"'            # 校验 JSON 契约，拦截网关返 200 错误页的软故障
      tls_config:
        insecure_skip_verify: false        # 严禁开启 true！否则边缘证书过期永远测不出

  dns_authoritative_soa:
    prober: dns
    timeout: 3s
    dns:
      query_name: "api.example.com"
      query_type: "A"
      valid_rcodes: ["NOERROR"]
      validate_answer_rrs:
        fail_if_none_matches_regexp:
          - "api\\.example\\.com\\.\\t.*\\tIN\\tA\\t[0-9.]+"
```

对应的元监控 Prometheus 多 POP 聚合与多数派告警规则如下：

```yaml
# 2. blackbox-quorum-alerts.yaml —— 全局 5 取 3 与区域 3 取 2 法定人数裁决规则
groups:
  - name: synthetic-multi-pop-quorum
    interval: 15s
    rules:
      # 预聚合：统计每个目标失败（probe_success == 0）或抓取断联（up == 0）的独立 POP 数
      - record: job_target:probe_failed_pops:count
        expr: |
          count by (target, tier) (
            (probe_success{job="blackbox-global-5pop"} == 0)
            or
            (up{job="blackbox-global-5pop"} == 0)
          ) or clamp_max(count by (target, tier) (up{job="blackbox-global-5pop"}), 0)

      # 全局 P0：5 取 3 连续 2 轮（30s）确认，单轮误报 0.0078%，双轮年误报 0.01 次/年，检出 < 60s
      - alert: SyntheticGlobalQuorumOutage
        expr: |
          job_target:probe_failed_pops:count >= 3
          and
          count by (target, tier) (up{job="blackbox-global-5pop"}) >= 3
        for: 15s                          # interval 15s：第 2 次评估仍成立即触发 = 连续 2 轮
        labels:
          severity: critical
        annotations:
          summary: "全球拨测 {{ $labels.target }} 触发 5 取 3 多数派断连（失败 POP={{ $value }}/5）"
          description: "至少 3 个异构 ASN 同时不可达，立即排查权威 DNS、Anycast CDN 或源站网关。"

      # 区域 P1：单大区 3 取 2 连续 3 轮（for: 30s）确认，锁定洲际/省级运营商黑洞
      - alert: SyntheticRegionalBlackholeOutage
        expr: |
          count by (target, region) (
            probe_success{job="blackbox-regional-3pop"} == 0
          ) >= 2
        for: 30s
        labels:
          severity: critical
        annotations:
          summary: "区域拨测 {{ $labels.region }} 触发 3 取 2 多数派黑洞（目标 {{ $labels.target }}）"
          description: "单大区多运营商同时超时，疑似海缆中断、区域 BGP 劫持或单边缘节点故障。"

      # TLS 证书到期递进防线：提前 14 天发工单，小于 3 天直接拉响 P0 电话（拦截自动续期静默失败）
      - alert: EdgeTLSCertificateExpiringSoon
        expr: |
          min by (target) (probe_ssl_earliest_cert_expiry - time()) < 3 * 86400
        for: 5m
        labels:
          severity: critical
        annotations:
          summary: "边缘 TLS 证书链最快将在 {{ $value | humanizeDuration }} 后过期（{{ $labels.target }}）"
```

注意三个防坑要点：第一，`ip_protocol_fallback: false` 让探针只使用 `preferred_ip_protocol` 指定的地址族，目标在该地址族下没有地址时直接判失败、不改用另一族（默认 `true`，且默认首选 `ip6`）；它只管选地址族，不会在“已解析但连不通”时回退，双栈须为 `ip4` 与 `ip6` 各设一个 module 才能分别暴露两条路径的断联；第二，`probe_ssl_earliest_cert_expiry` 取证书链（含中间 CA）最早过期时间戳 [[10]](https://github.com/prometheus/blackbox_exporter)，拦截中间证书提前过期；第三，Playwright Test 配置 `trace: 'retain-on-failure'`（或 `'on-first-retry'`）后，失败用例会保留 `.zip` Trace（含操作时间线、网络请求、控制台日志与 DOM 快照）[[25]](https://playwright.dev/docs/trace-viewer) 留存白屏现场。

---

## 第 3 章 · DNS/TCP/TLS/TTFB 分段计时解剖与生产拨测沙箱隔离

面对一次 `1,280 ms` 的跨洋加载，笼统的总耗时只会引发网络、网关、后端与前端互推。需凭单调时钟拆出互斥时间片，并为写路径合成流量配置四层隔离护栏。

### 3.1 W3C `Navigation Timing` 与 Go `httptrace` 的六段互斥计时模型

浏览器 W3C Navigation Timing Level 2 [[13]](https://www.w3.org/TR/navigation-timing-2/)、Resource Timing [[14]](https://www.w3.org/TR/resource-timing/) 与 `blackbox_exporter` 底层的 Go `net/http/httptrace` [[10]](https://github.com/prometheus/blackbox_exporter) [[11]](https://pkg.go.dev/net/http/httptrace)，都按单调时钟计时、不受 NTP 跳变影响：浏览器侧是亚毫秒的 `DOMHighResTimeStamp` [[15]](https://www.w3.org/TR/hr-time-3/)，`blackbox_exporter` 则在 `httptrace` 回调里用 Go `time.Now()` 打点，相减时取 Go 的单调时钟读数。

![W3C 分段计时将 1,280 ms 加载拆解为六段互斥窗口](assets/13-synthetic-rum-blackbox/fig-05.svg)

对照图 5 的跨洋冷连接剖面（总计 `1,280 ms`），六段互斥窗口与 `probe_http_duration_seconds{phase="..."}` 映射如下：

1. **DNS 寻址（`0–120 ms`，耗时 `120 ms`）**：`domainLookupEnd - domainLookupStart`（Blackbox `phase="resolve"`）。冷查达 `120 ms` 或 `> 500 ms` 直指递归转发拥塞、权威 NS 绕行或 `AAAA` 超时 [[7]](https://www.rfc-editor.org/info/rfc1035/) [[13]](https://www.w3.org/TR/navigation-timing-2/)。
2. **TCP 握手（`120–260 ms`，耗时 `140 ms`）**：HTTPS 下切忌误用含 TLS 的 `connectEnd - connectStart`，纯 TCP RTT 须算 `secureConnectionStart - connectStart`（`260 - 120 = 140 ms`，Blackbox `phase="connect"`）[[10]](https://github.com/prometheus/blackbox_exporter) [[14]](https://www.w3.org/TR/resource-timing/)。若骤增 `1,000 ms`（Linux 初始 `RTO`），坐实 `SYN` 丢包重传。
3. **TLS 协商（`260–480 ms`，耗时 `220 ms`）**：`connectEnd - secureConnectionStart`（Blackbox `phase="tls"`）。TLS 1.3 正常仅 1-RTT [[8]](https://www.rfc-editor.org/info/rfc8446/)；膨胀至 `220 ms`（令网络与证书握手占去 `0–480 ms`）多因边缘漏开 OCSP Stapling [[9]](https://www.rfc-editor.org/info/rfc6066/)，客户端同步跨国查吊销列表阻塞。
4. **首字节 TTFB（`480–820 ms`，耗时 `340 ms`）**：`responseStart - requestStart`（Blackbox `phase="processing"`），含 CDN 回源、网关鉴权与后端查询。配合 W3C Server Timing 注入 `Server-Timing: db;dur=48.2, app;dur=92.5` [[16]](https://www.w3.org/TR/server-timing/)，前端可读出服务端内部明细。
5. **正文下载（`820–1,020 ms`，耗时 `200 ms`）**：`responseEnd - responseStart`（Blackbox `phase="transfer"`，与 TTFB 合称服务端处理与传输窗口 `480–1,020 ms`）。此段过长说明缺 Brotli 压缩、包体过大或下行带宽受限。
6. **DOM 挂载（`1,020–1,280 ms`，耗时 `260 ms`）**：`loadEventEnd - responseEnd`（渲染阻塞窗口 `1,020–1,280 ms`），纯耗在主线程脚本解析与组件水合。

用一段 PromQL 即可在看板上按阶段堆叠 `blackbox_exporter` 的五段网络耗时；各段由 `httptrace` 回调时刻相减、跨重定向累加，相加后接近 `probe_duration_seconds`，但不严格相等（段与段之间有间隙，总耗时还含正文校验等开销）：

```promql
# 按阶段堆叠展示全球各 POP 的分段耗时（resolve + connect + tls + processing + transfer）
avg by (phase, region) (
  probe_http_duration_seconds{job="blackbox-global-5pop"}
) * 1000
```

### 3.2 合成流量生产隔离：四层护栏防止拨测写坏数据库与污染转化漏斗

高价值合成事务须覆盖“登录 → 加购 → 下单”写路径；若无隔离，每 `60 s` 自动下单会触发真实扣款发货、WAF 误封探针 IP 或稀释低峰期 BI 转化率。

![拨测流量凭四层隔离护栏穿透生产链路而不污染业务状态](assets/13-synthetic-rum-blackbox/fig-06.svg)

对照图 6，合成写流量须设四层护栏：

1. **边缘网关层（HMAC 验签 + 独立限流桶）**：严禁用明文 `X-Synthetic-Probe: 1` 豁免校验。探针用轮转密钥签发 `X-Synthetic-Probe: ts=...,sig=...`，网关在 `60 s` 防重放窗口验签通过后导入 `50 req/s` 独立限流桶，伪造标头直接返 `403`。
2. **业务服务层（W3C `Baggage` 透传 + 副作用短路）**：网关向 W3C Baggage 注入 `baggage: synthetic=true` [[18]](https://www.w3.org/TR/baggage/) 跨 RPC 传播；扣款、发信与物流适配器统一在拦截器层校验该标记并短路返回沙箱回执。
3. **状态存储层（沙箱租户 `tenant_id=0` + `3,600 s` TTL）**：固定路由至 `tenant_id=0` 隔离分区，隔离商家履约与财务对账；合成记录强绑 `3,600 s` 过期回收策略。
4. **遥测与数仓层（指标打标 + BI 过滤）**：Prometheus 显式拆出 `traffic="synthetic"` 与 `traffic="organic"`，数仓入口首层丢弃合成事件，杜绝虚增 DAU 与扭曲漏斗。

---

## 第 4 章 · 真实用户体验（RUM）：Core Web Vitals、源码反混淆与跨域 `traceparent` 合龙

黑盒探针测不出弱网高丢包、低端安卓 WebView 卡死或浏览器插件冲突。真实用户体验监控（RUM）在真实终端采集性能、异常与交互 [[20]](https://web.dev/articles/vitals) [[24]](https://opentelemetry.io/docs/specs/semconv/general/events/)。

### 4.1 Core Web Vitals 三大体验口径（`LCP` / `INP` / `CLS`）与 `LoAF` 归因

SPA 骨架屏 `200 ms` 即触发 `onload`，业界统一以真实用户 P75 分位数考核 Core Web Vitals [[20]](https://web.dev/articles/vitals)：

1. **最大内容绘制 `LCP`（达标 `<= 2,500 ms`，差评 `> 4,000 ms`）**：视口最大图文渲染时刻，拆解为 TTFB + 资源发现延迟 + 下载 + 渲染 [[20]](https://web.dev/articles/vitals)。`LCP > 2,500 ms` 且 TTFB 占比高查后端；TTFB 短而 `LCP` 高查前端串行瀑布流。
2. **交互到下一次绘制 `INP`（达标 `<= 200 ms`，差评 `> 500 ms`）**：取代仅测首次排队延迟的 `FID`，覆盖全生命周期点击/按键的排队 + 回调执行 + 下一帧绘制全时长 [[20]](https://web.dev/articles/vitals)；配合 W3C Long Animation Frames（`LoAF`）[[21]](https://w3c.github.io/long-animation-frames/) 可直接抓出阻塞超 `50 ms` 的脚本与函数。
3. **累积布局偏移 `CLS`（达标 `<= 0.1`，差评 `> 0.25`）**：累加非预期视觉跳动 [[20]](https://web.dev/articles/vitals)，拦截无尺寸横幅异步插入导致的误触。

### 4.2 前端异常采集、Source Map 离线符号化与防源码泄露门禁

混淆后异常栈形如 `app.8f3c1a.js:1:48291`，须按 ECMA-426 Source Map 的 Base64 VLQ `mappings` 反解回源码行列 [[22]](https://tc39.es/ecma426/)，并守住两条边界：

- **公网剥离 `.js.map`**：CI 构建写入唯一 `Debug ID`（TC39 TG4 的 Source Map Debug ID 提案，尚未写入 ECMA-426 正文）后剥离 `.map`，仅内传符号化服务离线反解，禁止上传公网 CDN 泄露源码。
- **消除跨域 `"Script error."` 掩码**：跨 CDN `<script>` 须加 `crossorigin="anonymous"` 且配 `Access-Control-Allow-Origin` [[19]](https://fetch.spec.whatwg.org/#http-cors-protocol)，否则 HTML 规范对跨域脚本启用 muted errors，报错被抹平为无栈帧的 `"Script error."`（文件名为空、行列号为 0）[[26]](https://html.spec.whatwg.org/multipage/webappapis.html#muted-errors)。

### 4.3 跨域 `traceparent` 注入的三大陷阱：CORS 预检阻断、`Timing-Allow-Origin` 抹零与卸载丢包

浏览器 RUM 为请求注入 W3C Trace Context 标头 `traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01`（简记 `00-4bf9...01`）[[17]](https://www.w3.org/TR/trace-context/)，可与后端 Span 共享同一 `trace_id` 一跳合龙。但未经网关灰度直接开启，常在上线当天引发跨域接口大面积阻断（图 7）：

![跨域预检与 Timing-Allow-Origin 双重放行打通前后端全链路](assets/13-synthetic-rum-blackbox/fig-07.svg)

1. **陷阱一：自定义标头触发 `OPTIONS` 预检，漏配 `Allow-Headers` 直接阻断请求**：按 WHATWG Fetch CORS [[19]](https://fetch.spec.whatwg.org/#http-cors-protocol)，跨域请求塞入非安全列表标头 `traceparent` 会强制先发 `OPTIONS /v1/checkout` 预检。网关若未在 `204 No Content` 中回传 `Access-Control-Allow-Headers: traceparent, baggage`，浏览器立即阻断真实 `POST`。同时可设 `Access-Control-Max-Age: 86400` 让浏览器缓存预检结果（规范默认仅 `5 s`；Firefox 上限 `24 h`，Chromium 76 起上限 `2 h`），减少每笔请求多出的一次往返。
2. **陷阱二：漏配 `Timing-Allow-Origin` 令跨域分段耗时归零**：即便业务返 `200`，未带 `Timing-Allow-Origin: https://shop.example.com` 的跨域响应会被浏览器把 DNS、TCP、TLS 与 `responseStart` 全数置 `0`，仅留总 `duration` [[14]](https://www.w3.org/TR/resource-timing/)；后端注入 `Server-Timing: db;dur=48.2, app;dur=92.5` [[16]](https://www.w3.org/TR/server-timing/) 及自定义头亦须配好跨域暴露策略。
3. **陷阱三：`unload` 发普通 XHR 常丢失崩溃现场**：页面关闭时普通异步请求会被取消且破坏 `bfcache`。须监听 `visibilitychange`（`hidden`） 并用 `navigator.sendBeacon()` [[23]](https://www.w3.org/TR/beacon/) 投递，且单批严控在 Chrome `64 KiB` 共享队列上限之内（如满 `32 KiB` 提前冲刷）。

以下给出同时规避上述三大陷阱的最小生产级浏览器 RUM 采集与网关响应头配置片段：

```javascript
// 1. rum-agent-minimal.js —— 采集 LCP/INP、安全注入同白名单 traceparent 并通过 sendBeacon 可靠上送
const TRACE_PROPAGATION_ALLOWLIST = [/^https:\/\/api\.example\.com\/v1\//]; // 严禁对未受控三方域名注入 traceparent！
const queue = [];

function randomHex(bytes) {
  return Array.from(crypto.getRandomValues(new Uint8Array(bytes)), b => b.toString(16).padStart(2, '0')).join('');
}

// 仅对已配置 CORS Allow-Headers: traceparent 的自有 API 注入 W3C TraceContext
const rawFetch = window.fetch.bind(window);
window.fetch = async (input, init = {}) => {
  const url = typeof input === 'string' ? input : input.url;
  const headers = new Headers(init.headers || {});
  let traceId = null;
  if (TRACE_PROPAGATION_ALLOWLIST.some((re) => re.test(url))) {
    traceId = randomHex(16);
    const spanId = randomHex(8);
    headers.set('traceparent', `00-${traceId}-${spanId}-01`);
  }
  const t0 = performance.now();
  const res = await rawFetch(input, { ...init, headers });
  queue.push({ kind: 'fetch', url, status: res.status, dur_ms: +(performance.now() - t0).toFixed(1), trace_id: traceId });
  if (JSON.stringify(queue).length > 32768) flushBeacon(); // 守住 64 KiB sendBeacon 载荷红线的一半即提前冲刷
  return res;
};

// 监听 LCP 与长交互，页面切后台或关闭时用 visibilitychange + sendBeacon 零阻塞投递
new PerformanceObserver((list) => {
  for (const e of list.getEntries()) {
    queue.push({ kind: e.entryType, val_ms: +(e.startTime || e.duration).toFixed(1), name: e.name });
  }
}).observe({ type: 'largest-contentful-paint', buffered: true });

function flushBeacon() {
  if (!queue.length) return;
  const payload = new Blob([JSON.stringify(queue.splice(0))], { type: 'application/json' });
  navigator.sendBeacon('https://rum-ingest.example.com/v1/rum', payload); // 独立接收域名，与主站业务网关解耦
}
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') flushBeacon();
});
```

对应的 Nginx / Envoy 边缘网关必须同步下发预检放行与 `Timing-Allow-Origin` 响应头：

```nginx
# 2. nginx-cors-tao.conf —— 必须在上线前端 traceparent 注入【之前】先行灰度的网关配置
location /v1/ {
    add_header 'Access-Control-Allow-Origin'  'https://shop.example.com' always;
    add_header 'Access-Control-Allow-Methods' 'GET, POST, PUT, DELETE, OPTIONS' always;
    add_header 'Access-Control-Allow-Headers' 'Content-Type, Authorization, traceparent, baggage' always;
    add_header 'Access-Control-Expose-Headers' 'Server-Timing, X-Request-Id' always;
    add_header 'Access-Control-Max-Age'       '86400' always;
    add_header 'Timing-Allow-Origin'          'https://shop.example.com' always;

    if ($request_method = 'OPTIONS') {
        return 204;
    }
    proxy_pass http://checkout_upstream;
}
```

---

## 第 5 章 · 区域运营商黑洞的流量骤跌检测与联合定界决策树

即便铺了全球 `5` 点拨测与 RUM，仍无法覆盖全国数百个地市级城域网；当某地市运营商在 `00:10` 发生路由黑洞时，用户手机连不上业务网关，同样连不上 RUM 接收端 `rum-ingest.example.com`。

### 5.1 【示意】当 RUM 信标自身也被黑洞吞没：季节性周同比流量跌落检测（`-40%`）

图 8 给出了区域路由黑洞的演进曲线（`00:00` 至 `00:30` UTC）：

![区域运营商黑洞瞬间，服务端错误率躺平而流量骤跌 40%](assets/13-synthetic-rum-blackbox/fig-08.svg)

观察图 8 三条序列：

- **源站健康率（`1 - 5xx%`）停留在 `99.95%`–`99.96%`**：`00:00` 至 `00:25` 网关 `5xx` 仅 `0.04%`–`0.05%`，错误率告警完全静默。
- **移动端离线错误补报滞后 `20 min`**：断网期本地积压的超时日志无法发出，实时错误占比仅从 `1%` 微升至 `2%`–`3%`，直到 `00:30` 通网后才集中冲刷至 `42%`。
- **唯一当场显形的是 GeoIP + ASN 实到 QPS 下降 `40%`**：占上周同刻基线比例从 `00:00` 的 `100%`、`00:05` 的 `99%`，于 `00:10` 跌落至 `60%`（`00:15` 为 `58%`，`00:20` 为 `59%`，`00:25` 为 `60%`，`00:30` 恢复 `99%`）。

应对昼夜与周末潮汐，网关须按低基数 `{region_code, asn_group}`（禁拼 IP，守住 `OBS-07` 基数护栏）对比 `7d` 与 `14d` 同刻均值，并过滤拨测流量与小样本噪声 [[1]](https://sre.google/sre-book/monitoring-distributed-systems/) [[3]](https://sre.google/workbook/alerting-on-slos/)：

```promql
# 区域/运营商真实用户流量阶跃跌落告警：较前两周同星期同刻均值骤降超过 35%（如图 8 跌 40%），且基线 QPS >= 200
(
  sum by (region_code, asn_group) (
    rate(edge_http_requests_total{traffic="organic"}[5m])
  )
  /
  (
    0.5 * (
      sum by (region_code, asn_group) (rate(edge_http_requests_total{traffic="organic"}[5m] offset 7d))
      +
      sum by (region_code, asn_group) (rate(edge_http_requests_total{traffic="organic"}[5m] offset 14d))
    )
  ) < 0.65
)
and
(
  sum by (region_code, asn_group) (rate(edge_http_requests_total{traffic="organic"}[5m] offset 7d)) >= 200
)
```

注意两条防误报补丁：在法定节假日（如春节、圣诞节、超级碗）或计划内域名切流窗口，须通过静音窗口或比较“该区域占全国总流量份额（Share of Total Traffic）”替代纯绝对值同比，从而区分全国性假期自然回落与单一省份运营商黑洞。

### 5.2 源站全绿而用户报障的三路定界决策树

当值班台收到外部“打不开/白屏/卡死”反馈，或上述多数派拨测与流量跌落告警触发，而后端微服务 `5xx < 0.1%` 时，切忌盲目重启源站 Pod。按照图 9 的三路定界决策树，可在 `5 min` 内将根因精确锁死到具体基础设施层：

![客户端白屏或超时投诉但源站全绿的三路定界决策树](assets/13-synthetic-rum-blackbox/fig-09.svg)

1. **分支一：Blackbox 协议探针报错（`probe_success == 0`）** → 直接看分段耗时与证书指标：
   - `phase="resolve"` 超 `500 ms` 或 DNS 探针返回 `SERVFAIL` → 查权威 DNS 集群、域名注册商 `clientHold` 状态与 DNSSEC 签名有效期；
   - `phase="connect"` 超时，且仅集中在单一运营商 ASN（配区域 QPS 跌落 `40%`）→ 抓取探针 `mtr --report-wide` 路由追踪，发起 CDN 边缘节点切流或绕开故障运营商入口；
   - `phase="tls"` 握手失败或 `probe_ssl_earliest_cert_expiry - time()` `< 0 d` → 查边缘 CDN 证书链续期、中间 CA 拼接与 OCSP Stapling 刷新状态。
2. **分支二：HTTP 协议探针返 `200`，但 Playwright 无头浏览器断言失败** → 聚焦静态构建产物与网关协议头：
   - 浏览器控制台抛 `SyntaxError` 或分块脚本 `Chunk` 返 `404` → 前端发版出现 HTML 与静态资源桶不同步，或新语法未兼容目标内核，立即回滚前端静态入口清单；
   - 网络瀑布流卡在 `OPTIONS` 预检被拒 → 查 API 网关或 WAF 近期变更是否漏配 `Access-Control-Allow-Headers: traceparent` 或误改 `Access-Control-Allow-Origin`。
3. **分支三：全球与区域拨测全绿，仅 RUM 特定人群分位数恶化** → 下钻终端维度与全链路 Trace：
   - P75 `LCP > 2,500 ms` 且 TTFB 占比高 → 提取慢样本关联的 `trace_id`，跳入 `OBS-12` 链路后端定位特定租户或长尾参数触发的慢查询；
   - P75 `INP > 200 ms` 或 `CLS > 0.1` → 聚合浏览器内核版本与页面路由，对照 `LoAF` 长动画帧堆栈与无尺寸动态容器完成前端热修。

---

## 第 6 章 · Runbook：黑盒拨测、沙箱隔离与 RUM 全链路巡检清单

上线新核心域名、接入全链路前端追踪或每季度容灾演练前，逐项核验以下 12 条量化工程门禁：

- [ ] **1. 审计探针云商、ASN 与递归 DNS 物理独立性**：核查全球拨测节点是否脱离生产同云 VPC 与同一自治系统号（如覆盖 `AS3320`、`AS7018`、`AS7473` 等异构网络），且显式绕开 VPC 私有默认 DNS；同云同网裸奔探针占比 `= 0%`。
- [ ] **2. 强制关闭拨测连接复用并拆分 IPv4/IPv6 双栈独立模块**：检查 `blackbox.yml` 是否显式声明 `Connection: "close"`、`insecure_skip_verify: false` 与 `ip_protocol_fallback: false`，并为 `ip4` 与 `ip6` 分别建立独立拨测任务；双栈混测掩盖率 `= 0%`。
- [ ] **3. 校准全球 `5` 取 `3` 与区域 `3` 取 `2` 多数派寻呼阈值**：运行 `python3 tools/arith.py probe_quorum 3 5 0.02 0.85` 复核告警规则；全局 P0 强制采用 `3-of-5` 连续 `2` 轮（单轮误报 `0.0078%`、漏报 `2.66%`、年误报 `0.01 次/年`），核心大区增配 `2-of-3` 连续 `3` 轮，确保端到端检出耗时 `< 60 s`。
- [ ] **4. 补齐 TLS 证书全链最早过期监控（含中间 CA）**：核查 `probe_ssl_earliest_cert_expiry - time()` 告警覆盖全部对外域名与 CDN 边缘 VIP；剩余 `< 14 d` 自动建单、`< 3 d` 触发电话寻呼，漏监域名数 `= 0`。
- [ ] **5. 严控无头浏览器拨测频率与单容器算力配额**：检查 Playwright 合成任务周期是否定在 `>= 60 s`（高频 `15 s` 连通性统一交由单次仅耗 `2 MiB` 的 `blackbox_exporter` 承担），且探针宿主机 CPU 节流率 `container_cpu_cfs_throttled_periods_total` `< 1%`。
- [ ] **6. 验收合成写流量 HMAC 验签与四层沙箱硬隔离**：抓包测试不带合法签名伪造 `X-Synthetic-Probe` 请求，网关拦截率必须 `= 100%`；核验合法合成请求全程携带 `baggage: synthetic=true`、落入 `tenant_id=0` 沙箱且存储 TTL `<= 3,600 s`，真实扣款/发信副作用触发次数 `= 0`。
- [ ] **7. 剥离业务指标与 BI 数仓中的合成拨测流量**：审查网关 Prometheus 指标是否拆分 `traffic="synthetic"` 与 `traffic="organic"`，并在数仓清洗首层过滤合成事件；凌晨低峰期合成流量混入业务转化率大盘的比例 `= 0%`。
- [ ] **8. 先行灰度网关 CORS 预检放行与 `86400 s` 缓存**：在浏览器 RUM 开启 `traceparent` 注入之前，用 `curl -X OPTIONS -H "Origin: https://shop.example.com" -H "Access-Control-Request-Headers: traceparent"` 实测全部跨域网关；必须返回 `204`、包含 `Allow-Headers: traceparent` 且 `Access-Control-Max-Age` `>= 86400`。
- [ ] **9. 锁定前端 `traceparent` 注入域名白名单**：审计 RUM SDK `propagateTraceHeaderCorsUrls` 正则配置；严禁设为 `/.*/` 向第三方统计、地图或支付外域泄露内部 `trace_id` 或诱发未知第三方 CORS 阻断，白名单外注入数 `= 0`。
- [ ] **10. 开启 CDN 与跨域 API 的 `Timing-Allow-Origin` 响应头**：在浏览器控制台抽检 `performance.getEntriesByType('resource')` 中跨域核心静态资源与 API 条目；`responseStart > 0` 的非零分段计时完整率 `>= 99%`。
- [ ] **11. 验证 Source Map 公网剥离与 `sendBeacon` 卸载投递**：向公网 CDN 请求生产 `.js.map` 路径必须返回 `404` / `403`（符号化仅走内部 `Debug ID` 服务）；核查前端卸载上报统一采用 `visibilitychange + navigator.sendBeacon` 且单批载荷严格限制在 `<= 32 KiB`（低于浏览器 `64 KiB` 硬上限）。
- [ ] **12. 部署按区域与运营商维度的周同比流量跌落告警**：核查边缘网关是否针对 `{region_code, asn_group}` 配置 `offset 7d / 14d` 流量跌落规则（基线 `>= 200 req/s` 下跌落 `> 35%` 告警），填补单地市运营商黑洞吞没 RUM 信标时的盲区窗口。

---

## 延伸阅读

1. **进程内 W3C `traceparent` / `baggage` 上下文异步跨线程传播与零侵入注入** → 回读 `OBS-02`（OpenTelemetry 埋点与上下文传播）。
2. **元监控平面的共因失效 $`\beta`$ 模型、常亮 `Watchdog` 反转心跳与异构静态状态页** → 回读 `OBS-05`（观测系统自身的独立故障域）。
3. **基于尾部采样的慢错 Trace 100% 留存算术与前端 Exemplar 一跳下钻** → 衔接 `OBS-12`（分布式链路追踪与尾部采样）与 `OBS-15`（多维信号一跳闭环）。
4. **全书排障检查单汇总与算术复算公式集** → 翻阅 `OBS-21` 与 `OBS-22`；BGP 路由安全（RPKI）、Anycast 流量工程、mTLS/PKI 证书生命周期与事故升级指挥流程，分别参阅 [`SRE-Network`](https://zyaochen.github.io/sre-network/)、[`SRE-Security`](https://zyaochen.github.io/sre-security/) 与 [`SRE-RunBook`](https://zyaochen.github.io/sre-runbook/)。

## 参考文献

[1] Betsy Beyer, Chris Jones, Jennifer Petoff, Niall Richard Murphy. *Site Reliability Engineering: How Google Runs Production Systems — Chapter 6: Monitoring Distributed Systems* (2016) [https://sre.google/sre-book/monitoring-distributed-systems/](https://sre.google/sre-book/monitoring-distributed-systems/)

[2] Betsy Beyer, Niall Richard Murphy, David K. Rensin, Kent Kawahara, Stephen Thorne. *The Site Reliability Workbook — Chapter 2: Implementing SLOs* (2018) [https://sre.google/workbook/implementing-slos/](https://sre.google/workbook/implementing-slos/)

[3] Betsy Beyer, Niall Richard Murphy, David K. Rensin, Kent Kawahara, Stephen Thorne. *The Site Reliability Workbook — Chapter 5: Alerting on SLOs* (2018) [https://sre.google/workbook/alerting-on-slos/](https://sre.google/workbook/alerting-on-slos/)

[4] Santosh Janardhan. *More Details About the October 4 Outage*, Meta Engineering Blog (2021) [https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)

[5] Nick Rockwell. *Summary of June 8 outage*, Fastly Blog (2021-06-08) [https://www.fastly.com/blog/summary-of-june-8-outage](https://www.fastly.com/blog/summary-of-june-8-outage)

[6] Yakov Rekhter, Tony Li, Susan Hares. *RFC 4271: A Border Gateway Protocol 4 (BGP-4)* (IETF, 2006) [https://www.rfc-editor.org/info/rfc4271/](https://www.rfc-editor.org/info/rfc4271/)

[7] Paul Mockapetris. *RFC 1035: Domain Names — Implementation and Specification* (IETF, 1987) [https://www.rfc-editor.org/info/rfc1035/](https://www.rfc-editor.org/info/rfc1035/)

[8] Eric Rescorla. *RFC 8446: The Transport Layer Security (TLS) Protocol Version 1.3* (IETF, 2018) [https://www.rfc-editor.org/info/rfc8446/](https://www.rfc-editor.org/info/rfc8446/)

[9] Donald Eastlake 3rd. *RFC 6066: Transport Layer Security (TLS) Extensions: Extension Definitions (OCSP Stapling)* (IETF, 2011) [https://www.rfc-editor.org/info/rfc6066/](https://www.rfc-editor.org/info/rfc6066/)

[10] Prometheus Authors. *Blackbox Exporter: Probing Endpoints over HTTP, HTTPS, DNS, TCP, ICMP and gRPC* (2024) [https://github.com/prometheus/blackbox_exporter](https://github.com/prometheus/blackbox_exporter)

[11] Go Authors. *Package `net/http/httptrace` — Go Standard Library Client HTTP Tracing* (2024) [https://pkg.go.dev/net/http/httptrace](https://pkg.go.dev/net/http/httptrace)

[12] Microsoft. *Installation*, Playwright Documentation (2024) [https://playwright.dev/docs/intro](https://playwright.dev/docs/intro)

[13] W3C Web Performance Working Group. *Navigation Timing Level 2* (W3C Working Draft, 2026) [https://www.w3.org/TR/navigation-timing-2/](https://www.w3.org/TR/navigation-timing-2/)

[14] W3C Web Performance Working Group. *Resource Timing* (W3C Candidate Recommendation, 2024) [https://www.w3.org/TR/resource-timing/](https://www.w3.org/TR/resource-timing/)

[15] W3C Web Performance Working Group. *High Resolution Time (`DOMHighResTimeStamp`)* (W3C Working Draft, 2026) [https://www.w3.org/TR/hr-time-3/](https://www.w3.org/TR/hr-time-3/)

[16] W3C Web Performance Working Group. *Server Timing* (W3C Working Draft, 2023) [https://www.w3.org/TR/server-timing/](https://www.w3.org/TR/server-timing/)

[17] W3C Distributed Tracing Working Group. *Trace Context (`traceparent` & `tracestate`)* (W3C Recommendation, 2021) [https://www.w3.org/TR/trace-context/](https://www.w3.org/TR/trace-context/)

[18] W3C Distributed Tracing Working Group. *Propagation Format for Distributed Context: Baggage* (W3C Candidate Recommendation, 2024) [https://www.w3.org/TR/baggage/](https://www.w3.org/TR/baggage/)

[19] WHATWG. *Fetch Living Standard — Section 3.3: CORS Protocol* (2024) [https://fetch.spec.whatwg.org/#http-cors-protocol](https://fetch.spec.whatwg.org/#http-cors-protocol)

[20] Philip Walton. *Web Vitals*, Google Chrome `web.dev` (2020, updated 2024) [https://web.dev/articles/vitals](https://web.dev/articles/vitals)

[21] W3C Web Performance Working Group. *Long Animation Frames API (`long-animation-frame`)* (2024) [https://w3c.github.io/long-animation-frames/](https://w3c.github.io/long-animation-frames/)

[22] TC39 / ECMA International. *ECMA-426: Source Map Format Specification* (2024) [https://tc39.es/ecma426/](https://tc39.es/ecma426/)

[23] W3C Web Performance Working Group. *Beacon (`navigator.sendBeacon`)* (W3C Candidate Recommendation, 2022) [https://www.w3.org/TR/beacon/](https://www.w3.org/TR/beacon/)

[24] OpenTelemetry Authors. *Semantic Conventions for Events* (2024) [https://opentelemetry.io/docs/specs/semconv/general/events/](https://opentelemetry.io/docs/specs/semconv/general/events/)

[25] Microsoft. *Trace viewer*, Playwright Documentation (2024) [https://playwright.dev/docs/trace-viewer](https://playwright.dev/docs/trace-viewer)

[26] WHATWG. *HTML Living Standard — Runtime script errors (muted errors)* (2024) [https://html.spec.whatwg.org/multipage/webappapis.html#muted-errors](https://html.spec.whatwg.org/multipage/webappapis.html#muted-errors)

---

上一篇：[OBS-12｜日志与链路｜分布式链路追踪与尾部采样：Head vs Tail Sampling 架构、按 TraceID 哈希汇聚与慢错请求 100% 留存算术](./12-distributed-tracing-sampling.md) · [目录](./README.md) · 下一篇：[OBS-14｜持续剖析与关联｜全集群持续性能剖析：PMU 硬件采样、Frame Pointer vs DWARF/ORC/eBPF 栈回溯、JIT 符号化与低开销证明](./14-continuous-profiling-ebpf.md)

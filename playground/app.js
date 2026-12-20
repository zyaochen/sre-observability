/* ==========================================================================
   SRE-Observability 手绘交互游乐场 · Modules
   8 个模块：线性桶盲区 / 基数爆炸 / Burn-Rate 三档 / Head-vs-Tail 采样 /
   Collector 背压 / 子查询放大 / 仪表盘认知负荷 / 观测剧场。
   数字口径取自 calc/01,03,07,09,12 与正文。
   ========================================================================== */
(function () {
  "use strict";

  const PG = window.PG;
  const { appState, awardBadge } = PG;
  const {
    $, esc, f1, toneVar, mkRng, hashSeed,
    sketchLine, sketchArrow, sketchRect, sketchCircle, sketchZigzag, sketchSpeechBubble,
    svgText, measureApprox, formatTs, wrapSvg,
    renderStatusCard, renderExplainer,
    setCaption, setPlaybackUI, stopPlayback,
  } = PG;

  /* =========================================================================
     TAB 0: 线性桶边界盲区（calc/01 model3 linear buckets vs HDR）
     ========================================================================= */

  const tabHistogram = {
    trueLatency: 470, // ms, within a 500ms-wide linear bucket
    bucketWidth: 500,
    render() {
      const W = 780, H = 440;
      const low = Math.floor(this.trueLatency / this.bucketWidth) * this.bucketWidth;
      const high = low + this.bucketWidth;
      const interp = (this.trueLatency - low) / this.bucketWidth; // linear assume
      let svg = "";

      const x0 = 96, x1 = W - 40, yBot = 320, yTop = 80;
      const xOf = (ms) => x0 + ((ms - (low - 250)) / ((high + 250) - (low - 250))) * (x1 - x0);
      svg += sketchLine(x0, yBot, x1, yBot, { seed: "hb-ax", stroke: "var(--ink)", width: 2, single: true });
      svg += svgText(x1, yBot + 20, "延迟 ms →", { anchor: "end", size: 11, mono: true, fill: "var(--ink-muted)" });

      // the bucket
      const bx0 = xOf(low), bx1 = xOf(high);
      svg += sketchRect(bx0, yTop + 40, bx1 - bx0, yBot - yTop - 60, { seed: "hb-b", fill: "var(--purple-fill)", stroke: "var(--purple-stroke)", width: 2, dashed: "6 4" });
      svg += svgText((bx0 + bx1) / 2, yTop + 26, `桶 [${low}, ${high})ms 只有一个计数`, { size: 11, mono: true, weight: 700, fill: "var(--purple-text)" });

      // true latency marker vs linear interpolation assumption
      const tx = xOf(this.trueLatency);
      const guessed = low + interp * this.bucketWidth; // linear interp inside bucket
      svg += sketchLine(tx, yBot, tx, yTop + 80, { seed: "hb-t", stroke: "var(--red-stroke)", width: 2.4, single: true });
      svg += sketchCircle(tx, yTop + 72, 7, { seed: "hb-tc", fill: "var(--red-fill)", stroke: "var(--red-stroke)", width: 2.4 });
      svg += svgText(tx + 8, yTop + 66, `真实 ${this.trueLatency}ms`, { anchor: "start", size: 10.5, mono: true, weight: 700, fill: "var(--red-stroke)" });

      // worst-case over/under estimate bounds
      svg += sketchLine(bx0, yBot + 34, bx1, yBot + 34, { seed: "hb-err", stroke: "var(--amber-stroke)", width: 2, single: true });
      svg += svgText((bx0 + bx1) / 2, yBot + 52, `P99 只能从桶边界估：最多偏 ${this.bucketWidth}ms（${(this.bucketWidth / this.trueLatency * 100).toFixed(0)}%）`, { size: 10, mono: true, fill: "var(--amber-text)" });

      svg += sketchRect(70, 388, W - 140, 44, { seed: "hb-card", fill: "var(--red-fill)", stroke: "var(--red-stroke)", width: 2, shadow: true });
      svg += svgText(W / 2, 414, `P99 落在 [${low},${high})ms 桶里 → 只能报「在 ${low}–${high}ms 之间」，误差上界是桶宽自己`, { size: 12, weight: 700, fill: "var(--red-text)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        `一个 ${this.bucketWidth}ms 宽的线性桶里，真实延迟 ${this.trueLatency}ms 与它对 P99 的贡献之间隔着整桶宽度的不确定性——分位数只能从桶边界内插，误差上界就是桶宽。把真实延迟拖近桶边或换桶宽看误差怎么变。`,
        this.bucketWidth / this.trueLatency > 0.5
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "线性桶：分位数只能从桶边界猜";
      $("stage-subtitle").textContent = "固定宽度桶把精度锁死在桶宽——HDR 用对数桶把相对误差锁成常数";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:var(--red-stroke)">误差±${this.bucketWidth}ms</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        this.bucketWidth / this.trueLatency > 0.5 ? "warn" : "ok",
        "直方图精度",
        `桶宽 ${this.bucketWidth}ms`,
        [
          { label: "真实延迟", val: `${this.trueLatency} ms`, cls: "blue" },
          { label: "所在桶", val: `[${low}, ${high}) ms`, cls: "purple" },
          { label: "P99 误差上界", val: `${this.bucketWidth} ms`, cls: "red" },
          { label: "相对误差", val: `${(this.bucketWidth / this.trueLatency * 100).toFixed(0)}%`, cls: this.bucketWidth / this.trueLatency > 0.5 ? "red" : "amber" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>直方图分辨率</span></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>真实延迟 = <strong>${this.trueLatency}</strong> ms</span></div>
          <input class="ctrl-slider" type="range" min="50" max="2000" step="10" value="${this.trueLatency}" data-hg="trueLatency" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>线性桶宽 = <strong>${this.bucketWidth}</strong> ms（Prometheus 典型）</span></div>
          <input class="ctrl-slider" type="range" min="100" max="2000" step="100" value="${this.bucketWidth}" data-hg="bucketWidth" /></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "为什么 P99 的位数常常不可信？",
        `<p>Prometheus 线性/指数桶只记「落在哪一桶」的计数。求 P99 是找「累计 99% 落进哪个桶」，再假设桶内均匀分布做内插——误差上界就是那个桶的宽度。延迟和异常判定的精度被桶的粒度锁死。</p>
         <ul>
           <li><strong>本案</strong>：500ms 宽的桶里，470ms 的真实值对 P99 的贡献只能落在 [0,500] 区间，最多偏 500ms（106%）。把桶调窄能救，但桶数爆炸成本又上来。</li>
           <li><strong>HDR/对数桶</strong>：桶宽随量级缩放（1,1.1,1.21…），把<strong>相对</strong>误差固定成常数（如 ±1%），低延迟有细桶、高延迟有粗桶，一组桶覆盖 1ns–10s。</li>
           <li><strong>取舍</strong>：native histogram（Prometheus v2.40+）正在补这个短板；DD/同源用 DDSketch，用对数桶换常数相对误差。</li>
         </ul>`,
        "../01-telemetry-math-histograms/",
        "OBS-01 遥测数学与直方图"
      );

      $("controls-panel").querySelectorAll("[data-hg]").forEach((el) => {
        el.oninput = () => { this[el.dataset.hg] = Number(el.value); this.render(); };
      });
      if (this.bucketWidth / this.trueLatency > 1) awardBadge("hist_blind");
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.trueLatency = 470; this.bucketWidth = 500; this.render(); },
  };

  /* =========================================================================
     TAB 1: 基数爆炸内存攀升（calc/07 model1 cartesian ladder）
     ========================================================================= */

  const tabCardinality = {
    stageIdx: 1, // 0..4 ladder
    stages: [
      { name: "service×pod", dims: [50, 40] },
      { name: "+http_route", dims: [50, 40, 25] },
      { name: "+status_code", dims: [50, 40, 25, 12] },
      { name: "+le 22桶", dims: [50, 40, 25, 12, 22] },
      { name: "+user_id", dims: [50, 40, 25, 12, 22, 10] },
    ],
    bytesPerSeries: 3072,
    series() { return this.stages[this.stageIdx].dims.reduce((a, b) => a * b, 1); },
    gib() { return (this.series() * this.bytesPerSeries) / (1024 ** 3); },
    render() {
      const W = 780, H = 440;
      let svg = "";
      const x0 = 80, x1 = W - 40, yBot = 330, yTop = 60;
      const maxS = this.stages[4].dims.reduce((a, b) => a * b, 1);
      const yOf = (s) => yBot - (Math.log10(s + 1) / Math.log10(maxS)) * (yBot - yTop);
      const bw = (x1 - x0) / this.stages.length / 1.6;

      svg += sketchLine(x0, yBot, x1, yBot, { seed: "cd-ax", stroke: "var(--ink)", width: 2, single: true });
      svg += sketchLine(x0, yBot, x0, yTop, { seed: "cd-ay", stroke: "var(--ink)", width: 2, single: true });
      svg += svgText(x0 - 8, yTop - 4, "series（对数）", { anchor: "end", size: 11, mono: true, fill: "var(--ink-muted)" });

      // 64G node limit
      const lim = (64 * 1024 ** 3) / this.bytesPerSeries;
      const ly = yBot - ((64 / this.stages[4].dims.reduce((a, b) => a * b, 1) * this.bytesPerSeries / (1024 ** 3) * 8)) ; // approx marker
      this.stages.forEach((st, i) => {
        const x = x0 + i * ((x1 - x0) / this.stages.length) + 8;
        const s = st.dims.reduce((a, b) => a * b, 1);
        const g = (s * this.bytesPerSeries) / (1024 ** 3);
        const active = i === this.stageIdx;
        const tone = g > 64 ? "red" : g > 16 ? "amber" : "green";
        svg += sketchRect(x, yOf(s), bw, yBot - yOf(s), {
          seed: `cd-b-${i}`,
          fill: active ? toneVar(tone, "fill") : "var(--paper-card)",
          stroke: tone === "red" ? "var(--red-stroke)" : active ? "var(--ink)" : "var(--ink-muted)",
          width: active ? 3 : 2,
        });
        svg += svgText(x + bw / 2, yOf(s) - 8, s >= 1e6 ? `${(s / 1e6).toFixed(1)}M` : `${(s / 1e3).toFixed(0)}K`, { size: 10, mono: true, weight: 700, fill: toneVar(tone, "text") });
        svg += svgText(x + bw / 2, yBot + 16, st.name, { size: 9, fill: active ? "var(--ink)" : "var(--ink-muted)" });
        svg += `<g class="svg-clickable" data-cd="${i}"><rect x="${x - 4}" y="${yTop}" width="${bw + 8}" height="${yBot - yTop}" fill="transparent"/></g>`;
      });

      const g = this.gib();
      svg += sketchRect(70, 358, W - 140, 74, { seed: "cd-card", fill: g > 64 ? "var(--red-fill)" : g > 16 ? "var(--amber-fill)" : "var(--green-fill)", stroke: "var(--ink)", width: 2, shadow: true });
      svg += svgText(94, 384, `「${this.stages[this.stageIdx].name}」= ${this.series().toLocaleString()} series × ${this.bytesPerSeries}B = ${g >= 1 ? g.toFixed(1) + " GiB" : (g * 1024).toFixed(0) + " MiB"}`, { anchor: "start", size: 12, mono: true, weight: 700, fill: "var(--ink)" });
      svg += svgText(94, 410, g > 64 ? "已超 64 GiB 节点上限：一个 label 就让 TSDB OOM——基数是乘法，不是加法" : g > 16 ? "接近节点内存红线：再加一个高基维度就要爆" : "尚在安全位：每加一个 label 内存都按乘数涨", { anchor: "start", size: 11.5, weight: 700, fill: g > 64 ? "var(--red-text)" : g > 16 ? "var(--amber-text)" : "var(--green-text)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        `每加一个 label，活跃 series 按笛卡尔积翻：${this.series().toLocaleString()} series × ${this.bytesPerSeries}B ≈ ${g >= 1 ? g.toFixed(1) + " GiB" : (g * 1024).toFixed(0) + " MiB"}。一个高基 label（user_id、path、route）就可能把整台 TSDB 推过 64 GiB。点台阶看每级翻倍。`,
        g > 64
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "基数爆炸：label 是乘法不是加法";
      $("stage-subtitle").textContent = "加 label 让 series 笛卡尔积翻，单个 label 即可撑爆 TSDB 内存";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${g > 64 ? "var(--red-stroke)" : "var(--green-stroke)"}">${g >= 1 ? g.toFixed(1) + " GiB" : (g * 1024).toFixed(0) + " MiB"}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        g > 64 ? "violated" : g > 16 ? "warn" : "ok",
        "TSDB 内存",
        g > 64 ? "超节点上限" : `${g >= 1 ? g.toFixed(1) : (g * 1024).toFixed(0)} ${g >= 1 ? "GiB" : "MiB"}`,
        [
          { label: "labels", val: this.stages[this.stageIdx].name, cls: "purple" },
          { label: "活跃 series", val: this.series().toLocaleString(), cls: "blue" },
          { label: "每 series", val: `${this.bytesPerSeries} B`, cls: "" },
          { label: "head 占用", val: `${g >= 1 ? g.toFixed(1) + " GiB" : (g * 1024).toFixed(0) + " MiB"}`, cls: g > 64 ? "red" : "green" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>标签阶梯</span></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>点击图上台阶看每加一个 label 的系列数；真实事故里 90s 内动态 path 就能新增 1370 万 series</span></div></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>每 series head 占用 ≈ ${this.bytesPerSeries} B（可改 3072/4096）</span></div>
          <input class="ctrl-slider" type="range" min="1024" max="8192" step="512" value="${this.bytesPerSeries}" data-cd-bytes /></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "为什么一个 label 能把 TSDB 打死？",
        `<p>Prometheus/TSDB 的内存与磁盘随<strong>活跃 series 条数</strong>增长，而 series 数 = 各 label 取值的<strong>笛卡尔积</strong>。label 是从外面进来的维度，它的取值数你控制不了——一旦有人把 user_id / 动态 path / 全量 route 灌进 label，乘法立刻变爆炸。</p>
         <ul>
           <li><strong>本案</strong>：service×pod 2K → +route 50K → +status 600K → +le 桶 1320 万 → +user_id 1.32 亿。90s 内 5000 QPS 的动态 path + 2000 QPS 的订单号，22 个 le 桶下放就是 1370 万 series → 超 64 GiB OOM。</li>
           <li><strong>防御</strong>：label 白名单、reject 高基维度、limit per-metric cardinality、把动态值挪进 exemplar / log 而非 label。</li>
           <li><strong>口径</strong>：算每一级时把 series 数 × 每 series 内存，别用「大概」。</li>
         </ul>`,
        "../07-cardinality-explosion/",
        "OBS-07 基数爆炸"
      );

      $("stage-host").querySelectorAll("[data-cd]").forEach((g) => { g.onclick = () => { this.stageIdx = Number(g.dataset.cd); this.render(); }; });
      const bytesEl = $("controls-panel").querySelector("[data-cd-bytes]");
      if (bytesEl) bytesEl.oninput = (e) => { this.bytesPerSeries = Number(e.target.value); this.render(); };
      if (g > 64) awardBadge("card_boom");
    },
    next() { this.stageIdx = (this.stageIdx + 1) % this.stages.length; this.render(); },
    prev() { this.stageIdx = (this.stageIdx - 1 + this.stages.length) % this.stages.length; this.render(); },
    seek(i) { this.stageIdx = i % this.stages.length; this.render(); },
    reset() { stopPlayback(); this.stageIdx = 1; this.bytesPerSeries = 3072; this.render(); },
  };

  /* =========================================================================
     TAB 2: Burn-Rate 三档报警（calc/09 model4_burn_rate_alerts）
     ========================================================================= */

  const tabBurn = {
    tier: 0, errorBudgetMin: 43.2, periodMin: 43200,
    tiers: [
      { name: "Tier1 呼叫", thresh: 14.4, longMin: 60, shortMin: 5, actual: 100 },
      { name: "Tier2 呼叫", thresh: 6.0, longMin: 360, shortMin: 30, actual: 10 },
      { name: "Tier3 工单", thresh: 1.0, longMin: 4320, shortMin: 360, actual: 2 },
    ],
    render() {
      const W = 780, H = 440;
      const t = this.tiers[this.tier];
      const fireMin = t.longMin * (t.thresh / t.actual);
      const budgetPct = (t.actual * fireMin) / this.periodMin * 100;
      const resetMin = t.shortMin * (1 - t.thresh / t.actual);
      let svg = "";

      const x0 = 80, x1 = W - 40;
      const yB = 190, barH = 46;
      const maxMin = 4320;
      const wLong = (t.longMin / maxMin) * (x1 - x0 - 40);
      svg += sketchRect(x0, yB, wLong, barH, { seed: "br-l", fill: "var(--blue-fill)", stroke: "var(--blue-stroke)", width: 2, shadow: true });
      svg += svgText(x0 + wLong / 2, yB + barH / 2 + 6, `长窗 ${t.longMin >= 60 ? (t.longMin / 60).toFixed(0) + "h" : t.longMin + "m"}`, { size: 12, mono: true, weight: 700, fill: "var(--blue-text)" });
      // fire point
      const fx = x0 + (fireMin / maxMin) * (x1 - x0 - 40);
      svg += sketchLine(fx, yB - 18, fx, yB + barH + 18, { seed: "br-f", stroke: "var(--red-stroke)", width: 3, single: true });
      svg += sketchCircle(fx, yB + barH / 2, 10, { seed: "br-fc", fill: "var(--red-fill)", stroke: "var(--red-stroke)", width: 2.4 });
      svg += svgText(fx, yB - 26, `燃 ${t.actual}× 时 ${fireMin.toFixed(1)} 分钟触发`, { size: 11, mono: true, weight: 700, fill: "var(--red-stroke)" });

      svg += sketchRect(70, 250, W - 140, 118, { seed: "br-card", fill: this.tier === 0 ? "var(--red-fill)" : "var(--green-fill)", stroke: "var(--ink)", width: 2, shadow: true });
      svg += svgText(94, 278, `${t.name}：阈值 ${t.thresh}×，燃 ${t.actual}× → ${fireMin.toFixed(1)} 分钟触发`, { anchor: "start", size: 13, weight: 700, fill: "var(--ink)" });
      svg += svgText(94, 304, `这次报警烧掉 ${budgetPct.toFixed(2)}% 错误预算（30 天共 ${this.errorBudgetMin} 分钟）；短窗 ${t.shortMin}m 复位 ${resetMin.toFixed(1)} 分`, { anchor: "start", size: 11.5, fill: "var(--ink)" });
      svg += svgText(94, 332, `多窗的意义：高燃尽快进快出抓突发，低燃尽长窗抓慢性泄漏——窗越短响应越快`, { anchor: "start", size: 10.5, mono: true, fill: "var(--blue-text)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        `${t.name}（${t.thresh}× 阈值）：当实际燃尽 ${t.actual}×，报警在第 ${fireMin.toFixed(1)} 分钟触发，烧掉 ${budgetPct.toFixed(2)}% 预算。这套「长窗抓趋势 + 短窗抓复位」的组合，让同一预算既对突发敏感又对慢性泄漏不漏。`,
        this.tier === 0
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "Burn-Rate：把一个预算当三档用";
      $("stage-subtitle").textContent = "99.9% × 30d = 43.2 分钟预算；三档烧速阈值对应不同响应与燃尽占比";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:var(--red-stroke)">${t.thresh}×</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        "ok", "报警档位", `${t.thresh}×`,
        [
          { label: "档位", val: t.name, cls: this.tier === 0 ? "red" : this.tier === 1 ? "amber" : "green" },
          { label: "阈值 / 实燃", val: `${t.thresh}× / ${t.actual}×`, cls: "blue" },
          { label: "触发时间", val: `${fireMin.toFixed(1)} min`, cls: "red" },
          { label: "燃预算", val: `${budgetPct.toFixed(2)}%`, cls: "amber" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>选档</span></div>
        <div class="ctrl-group"><div class="seg-control">
          ${this.tiers.map((x, i) => `<button class="seg-btn ${this.tier === i ? (i === 0 ? "active red-active" : i === 1 ? "active amber-active" : "active green-active") : ""}" data-br-t="${i}" type="button">${x.thresh}× ${x.name}</button>`).join("")}
        </div></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>SLO ${(99.9)}% × 30d → 错误预算 ${this.errorBudgetMin} min</span></div></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "为什么不直接「错误率超 X% 就报警」？",
        `<p>错误率阈值对「烧多快」不敏感：同样超阈值，可能 5 分钟烧光预算也可能 5 天。Burn-rate（实际燃速 / 预算允许燃速 = 错误率/（1−SLO)）把时间维度拉进来。</p>
         <ul>
           <li><strong>Tier1 呼叫</strong>：14.4× 阈值，燃 100× 时 8.64 分钟触发，烧 2% 预算——抓「正在发生的崩」。</li>
           <li><strong>Tier2 呼叫</strong>：6× 阈值，燃 10× 时 216 分钟触发，烧 5%——抓「持续偏高」。</li>
           <li><strong>Tier3 工单</strong>：1× 阈值，燃 2× 时 3.6 天触发，烧 10%——抓「慢性泄漏」，白天开 ticket 不呼叫。</li>
         </ul>
         <p>短窗的存在是为了「复位快」：恢复后短窗先回到阈值下，报警尽早自动消除。</p>`,
        "../09-promql-recording-burnrate/",
        "OBS-09 PromQL、Recording Rule 与 Burn-Rate"
      );

      $("controls-panel").querySelectorAll("[data-br-t]").forEach((b) => {
        b.onclick = () => { this.tier = Number(b.dataset.brT); this.render(); };
      });
      if (this.tier === 0) awardBadge("burn_page");
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.tier = 0; this.render(); },
  };

  /* =========================================================================
     TAB 3: Head vs Tail 采样（calc/12 model1 head_vs_tail + tail_budget）
     ========================================================================= */

  const tabSampling = {
    mode: "tail", rate: 200000, waitS: 15, errPct: 1,
    recalledErr() {
      if (this.mode === "head") return this.errPct * 0.01 + "%";
      return this.errPct + "%";
    },
    render() {
      const W = 780, H = 440;
      const isHead = this.mode === "head";
      const errRecall = isHead ? Math.random() * 0.05 : 100; // stylized
      let svg = "";

      // two lanes
      const lanes = [
        { key: "head", label: "Head 采样（请求进门前抛硬币）", y: 100, tone: "amber",
          desc: `1% 均匀采样：要么全有要么没有，错误也只剩 1% 被记，慢/错看运气` },
        { key: "tail", label: "Tail 采样（整条链路完了再决定）", y: 220, tone: "green",
          desc: `等 ${this.waitS}s 看完整 trace：错误/高延迟 100% 保留，只采「值得看」的` },
      ];
      lanes.forEach((l) => {
        const active = this.mode === l.key;
        svg += sketchRect(70, l.y, W - 140, 96, {
          seed: `sm-${l.key}`, fill: active ? toneVar(l.tone, "fill") : "var(--paper-card)",
          stroke: active ? toneVar(l.tone, "stroke") : "var(--ink-muted)", width: active ? 3 : 1.6,
          onClick: true,
        });
        svg += svgText(96, l.y + 30, active ? "● " : "○ ", { size: 15, fill: toneVar(l.tone, "stroke") });
        svg += svgText(126, l.y + 30, l.label, { anchor: "start", size: 13, weight: 700, fill: "var(--ink)" });
        svg += svgText(96, l.y + 60, l.desc, { anchor: "start", size: 11, fill: "var(--ink-muted)" });
        svg += svgText(96, l.y + 82, l.key === "tail" ? `状态池：${((this.rate * this.waitS * 1024 * 1.5) / (1024 ** 2)).toFixed(0)} MiB` : "状态池：几乎 0", { anchor: "start", size: 10.5, mono: true, fill: "var(--blue-text)" });
        svg += `<g class="svg-clickable" data-sm-m="${l.key}"><rect x="70" y="${l.y}" width="${W - 140}" height="96" fill="transparent"/></g>`;
      });

      svg += sketchRect(70, 340, W - 140, 92, { seed: "sm-card", fill: isHead ? "var(--amber-fill)" : "var(--green-fill)", stroke: "var(--ink)", width: 2, shadow: true });
      svg += svgText(94, 366, isHead ? "Head 1%：错误保留率 ~1%——P99 与根因常常直接丢，等于没用观测看尾部" : `Tail：错误 100% 保留，但 Collector 要为在途 trace 建状态池（本档 ${((this.rate * this.waitS * 1024 * 1.5) / (1024 ** 2)).toFixed(0)} MiB）`, { anchor: "start", size: 12, weight: 700, fill: "var(--ink)" });
      svg += svgText(94, 392, isHead ? "90s 90 次「全或无」抽签，错的请求大概率没进样本" : `吞吐 ${this.rate.toLocaleString()} span/s × 等待 ${this.waitS}s 是在途状态池的乘法来源`, { anchor: "start", size: 11, fill: "var(--ink-muted)" });
      svg += svgText(94, 416, "生产主流：入口小比例 head + Collector 里 tail 按错误/慢兜底（OpenTelemetry Collector tail_sampling）", { anchor: "start", size: 10.5, mono: true, fill: "var(--blue-text)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        isHead
          ? "Head 采样在入口抛硬币：1% 采样就把错误也抽到只剩 1%，定制的 trace 里很多错误直接蒸发。切到 Tail 看它怎么「先存着，看清完整链再决定」。"
          : "Tail 采样先缓存在途 span、看完一整条 trace 才决定丢不丢：错误/高延迟 100% 保留。代价是 Collector 要为此持有一个按「吞吐 × 等待」计算的状态池。",
        false
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "Head 的「全或无」 vs Tail 的「看清再采」";
      $("stage-subtitle").textContent = "在入口抛硬币 vs 完链后再决定——错误保留率与状态池成本的对换";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${isHead ? "var(--amber-stroke)" : "var(--green-stroke)"}">${isHead ? "Head" : "Tail"}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        "ok", "采样策略", isHead ? "Head" : "Tail",
        [
          { label: "模式", val: isHead ? "Head 1%" : "Tail", cls: isHead ? "amber" : "green" },
          { label: "错误保留", val: isHead ? "~1%" : "100%", cls: isHead ? "red" : "green" },
          { label: "吞吐", val: `${(this.rate / 1000).toFixed(0)}K span/s`, cls: "blue" },
          { label: "状态池", val: isHead ? "~0" : `${((this.rate * this.waitS * 1024 * 1.5) / (1024 ** 2)).toFixed(0)} MiB`, cls: isHead ? "green" : "amber" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>采样与吞吐</span></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>span 吞吐 = <strong>${(this.rate / 1000).toFixed(0)}K</strong>/s（Tail 状态池驱动项）</span></div>
          <input class="ctrl-slider" type="range" min="10000" max="1000000" step="10000" value="${this.rate}" data-sm="rate" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>Tail 等待 = <strong>${this.waitS}</strong> s（在途 span 持有时长）</span></div>
          <input class="ctrl-slider" type="range" min="5" max="60" step="5" value="${this.waitS}" data-sm="waitS" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>点上面两行切换 Head / Tail 看取舍</span></div></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "为什么「采样了」还是没看到那次错误？",
        `<p>Trace 采样要回答「保哪些请求的完整链」。在请求<strong>进门时</strong>决定（Head）还是<strong>看完整条链路</strong>后决定（Tail），决定了你能看见什么、付出什么。</p>
         <ul>
           <li><strong>Head</strong>：客户端/网关按固定比例（如 1%）抛硬币。零状态、零延迟，但错误也按同样比例丢——P99 与根因样本几乎全没了。</li>
           <li><strong>Tail</strong>：Collector 暂存一整条 trace 的 span，等超时后根据「含错误？高延迟？」再决定。错误与慢请求 100% 保留，健康请求只留小比例。</li>
           <li><strong>代价</strong>：状态池 ≈ 吞吐 × 等待时长 × 单 span 字节 × GC/复制系数。200K span/s 等 15s × 1KiB × 1.5 ≈ 4.4 GiB；30s 就到 8.8 GiB。</li>
         </ul>`,
        "../12-distributed-tracing-sampling/",
        "OBS-12 分布式追踪与采样"
      );

      $("stage-host").querySelectorAll("[data-sm-m]").forEach((g) => {
        g.onclick = () => { this.mode = g.dataset.smM; this.render(); };
      });
      $("controls-panel").querySelectorAll("[data-sm]").forEach((el) => {
        el.oninput = () => { this[el.dataset.sm] = Number(el.value); this.render(); };
      });
      if (this.mode === "tail") awardBadge("tail_recall");
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.mode = "tail"; this.rate = 200000; this.waitS = 15; this.render(); },
  };

  /* =========================================================================
     TAB 4: Collector 背压缓冲（calc/03 model1 collector memory）
     ========================================================================= */

  const tabCollector = {
    rateK: 100, spanB: 1500, batchS: 2, tailS: 10, gcMult: 2,
    batchMib() { return (this.rateK * 1000 * this.batchS * this.spanB) / (1024 ** 2); },
    tailMib() { return (this.rateK * 1000 * this.tailS * this.spanB) / (1024 ** 2); },
    totalMib() { return (this.batchMib() + this.tailMib()) * this.gcMult; },
    render() {
      const W = 780, H = 440;
      let svg = "";
      const lanes = [
        { icon: "📥", name: "batch 缓冲", mib: this.batchMib(), note: `${this.batchS}s 攒批`, tone: "blue" },
        { icon: "⏳", name: "tail 状态池", mib: this.tailMib(), note: `${this.tailS}s 等待决采样`, tone: "amber" },
        { icon: "🧠", name: "×GC/复制", mib: this.totalMib(), note: `×${this.gcMult} 实际驻留`, tone: "red" },
      ];
      const x0 = 96, yB = 300;
      const maxM = this.totalMib();
      lanes.forEach((l, i) => {
        const h = (l.mib / maxM) * 180;
        const x = x0 + i * 200;
        svg += sketchRect(x, yB - h, 130, h, { seed: `cl-${i}`, fill: toneVar(l.tone, "fill"), stroke: toneVar(l.tone, "stroke"), width: 2 });
        svg += svgText(x + 65, yB - h - 12, `${l.mib >= 1024 ? (l.mib / 1024).toFixed(1) + " GiB" : l.mib.toFixed(0) + " MiB"}`, { size: 12, mono: true, weight: 700, fill: toneVar(l.tone, "text") });
        svg += svgText(x + 65, yB + 18, `${l.icon} ${l.name}`, { size: 11, weight: 700, fill: "var(--ink)" });
        svg += svgText(x + 65, yB + 36, l.note, { size: 9.5, mono: true, fill: "var(--ink-muted)" });
      });

      const tot = this.totalMib();
      svg += sketchRect(70, 368, W - 140, 62, { seed: "cl-card", fill: tot > 512 ? "var(--red-fill)" : "var(--green-fill)", stroke: "var(--ink)", width: 2, shadow: true });
      svg += svgText(94, 394, `${(this.rateK * 1000).toLocaleString()} span/s × ${this.spanB}B：稳态需 ~${tot.toFixed(0)} MiB`, { anchor: "start", size: 12.5, mono: true, weight: 700, fill: "var(--ink)" });
      svg += svgText(94, 420, tot > 512 ? "已超预期容器限额：后端慢时 Collector 自己 OOM——背压链条要先估内存" : "稳态预留可扛：批与尾采样内存都在预算内", { anchor: "start", size: 11.5, weight: 700, fill: tot > 512 ? "var(--red-text)" : "var(--green-text)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        `Collector 内存不是「摄入多少用多少」：${(this.rateK * 1000).toLocaleString()} span/s 下批缓冲 ${this.batchMib().toFixed(0)} MiB + tail 状态池 ${this.tailMib().toFixed(0)} MiB，再乘 GC/复制系数 ${this.gcMult} ≈ 稳态 ${tot.toFixed(0)} MiB。把 tail 等待或吞吐拖上去看它怎么涨。`,
        tot > 512
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "Collector 内存：背压链条的预算";
      $("stage-subtitle").textContent = "批缓冲 × tail 状态池 × GC——一个 backpressure 下 Collector 自己也会 OOM";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${tot > 512 ? "var(--red-stroke)" : "var(--green-stroke)"}">${tot.toFixed(0)} MiB</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        tot > 512 ? "warn" : "ok",
        "Collector 稳态",
        `${tot.toFixed(0)} MiB`,
        [
          { label: "吞吐", val: `${this.rateK}K span/s`, cls: "blue" },
          { label: "批缓冲", val: `${this.batchMib().toFixed(0)} MiB`, cls: "blue" },
          { label: "tail 池", val: `${this.tailMib().toFixed(0)} MiB`, cls: "amber" },
          { label: "总驻留", val: `${tot.toFixed(0)} MiB`, cls: tot > 512 ? "red" : "green" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>管线参数</span></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>吞吐 = <strong>${this.rateK}K</strong> span/s</span></div>
          <input class="ctrl-slider" type="range" min="10" max="500" step="10" value="${this.rateK}" data-cl="rateK" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>批窗 = <strong>${this.batchS}</strong> s · tail 等待 = <strong>${this.tailS}</strong> s</span></div>
          <input class="ctrl-slider" type="range" min="1" max="10" step="1" value="${this.batchS}" data-cl="batchS" />
          <input class="ctrl-slider" type="range" min="5" max="60" step="5" value="${this.tailS}" data-cl="tailS" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>GC/复制系数 = <strong>${this.gcMult}</strong></span></div>
          <input class="ctrl-slider" type="range" min="1" max="3" step="0.5" value="${this.gcMult}" data-cl="gcMult" /></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "后端一慢，Exporter 队列就让 Collector OOM？",
        `<p>Collector 是「摄入—处理—导出」的流水线。后端（Jaeger/Tempo/对象存储）一慢，exporter 队列、batch、tail 状态池全都往上涨；没有内存预算，Collector 自己先 OOM，反而放大了后端故障的影响面。</p>
         <ul>
           <li><strong>拆账</strong>：批缓冲 = 吞吐 × 批窗 × spanB；tail 池 = 吞吐 × 等待 × spanB；稳态 = (批+尾) × GC/复制系数。</li>
           <li><strong>本案</strong>：100K span/s、1500B、2s 批 + 10s tail × GC 2 ≈ 550 MiB 稳态；80K span/s、1s 批 + memory_limiter 自动回落更稳。</li>
           <li><strong>护栏</strong>：memory_limiter processor 主动拒绝摄入、队列上限 + on-disk WAL，别指望「一直够用」。</li>
         </ul>`,
        "../03-collector-pipeline-backpressure/",
        "OBS-03 Collector 流水线与背压"
      );

      $("controls-panel").querySelectorAll("[data-cl]").forEach((el) => {
        el.oninput = () => { this[el.dataset.cl] = Number(el.value); this.render(); };
      });
      if (tot > 1024) awardBadge("collector_oom");
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.rateK = 100; this.spanB = 1500; this.batchS = 2; this.tailS = 10; this.gcMult = 2; this.render(); },
  };

  /* =========================================================================
     TAB 5: 子查询放大加速（calc/09 model3 recording_speedup）
     ========================================================================= */

  const tabRecording = {
    rawK: 500, aggK: 2, hours: 24,
    rawSamples() { return this.rawK * 1000 * (this.hours * 3600 / 15); },
    aggSamples() { return this.aggK * 1000 * (this.hours * 3600 / 60); },
    speedup() { return this.rawSamples() / this.aggSamples(); },
    render() {
      const W = 780, H = 440;
      const raw = this.rawSamples(), agg = this.aggSamples(), sp = this.speedup();
      let svg = "";

      const x0 = 96, x1 = W - 40, yBot = 320, yTop = 70;
      const yOf = (s) => yBot - (Math.log10(s) / Math.log10(raw)) * (yBot - yTop);
      svg += sketchLine(x0, yBot, x1, yBot, { seed: "rr-ax", stroke: "var(--ink)", width: 2, single: true });
      svg += sketchLine(x0, yBot, x0, yTop, { seed: "rr-ay", stroke: "var(--ink)", width: 2, single: true });
      svg += svgText(x0 - 8, yTop - 4, "评估样本（对数）", { anchor: "end", size: 11, mono: true, fill: "var(--ink-muted)" });

      const bars = [
        { label: `裸查 ${this.hours}h`, s: raw, tone: "red", x: x0 + 60 },
        { label: "recording rule 预报", s: agg, tone: "green", x: x0 + 320 },
      ];
      bars.forEach((b, i) => {
        svg += sketchRect(b.x, yOf(b.s), 180, yBot - yOf(b.s), { seed: `rr-b-${i}`, fill: toneVar(b.tone, "fill"), stroke: toneVar(b.tone, "stroke"), width: 2 });
        svg += svgText(b.x + 90, yOf(b.s) - 10, b.s >= 1e9 ? `${(b.s / 1e9).toFixed(1)}B` : b.s >= 1e6 ? `${(b.s / 1e6).toFixed(0)}M` : `${(b.s / 1e3).toFixed(0)}K`, { size: 12, mono: true, weight: 700, fill: toneVar(b.tone, "text") });
        svg += svgText(b.x + 90, yBot + 18, b.label, { size: 11, fill: "var(--ink)" });
      });
      svg += sketchArrow(bars[0].x + 190, (yOf(raw) + yBot) / 2, bars[1].x - 8, (yOf(agg) + yBot) / 2, { seed: "rr-ar", stroke: "var(--green-stroke)", width: 2.6 });
      svg += svgText(300, (yOf(raw) + yOf(agg)) / 2 - 20, `×${sp >= 1000 ? (sp / 1000).toFixed(1) + "K" : sp.toFixed(0)}`, { size: 14, mono: true, weight: 800, fill: "var(--green-stroke)" });

      svg += sketchRect(70, 358, W - 140, 74, { seed: "rr-card", fill: "var(--green-fill)", stroke: "var(--green-stroke)", width: 2, shadow: true });
      svg += svgText(94, 384, `${this.rawK}K series × ${this.hours}h：裸查 ${(raw / 1e9).toFixed(1)}B 样本 → 预报 ${(agg / 1e6).toFixed(1)}M`, { anchor: "start", size: 12.5, mono: true, weight: 700, fill: "var(--ink)" });
      svg += svgText(94, 410, `加速 ×${sp.toFixed(0)}：recording rule 把重活挪到写入后、查询时只碰聚合级`, { anchor: "start", size: 11.5, weight: 700, fill: "var(--green-text)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        `仪表盘查 ${this.hours}h × ${this.rawK}K series：裸查要评估 ${(raw / 1e9).toFixed(1)}B 样本；预聚合成 ${this.aggK}K 后只要 ${(agg / 1e6).toFixed(1)}M，快 ${sp.toFixed(0)}×。recording rule 的本质是「把重活在写入后预做」。`,
        false
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "Recording Rule：把重活预做";
      $("stage-subtitle").textContent = "子查询评估爆炸 vs 写入后预聚合——同一个查询差三四个数量级";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:var(--green-stroke)">×${sp >= 1000 ? (sp / 1000).toFixed(1) + "K" : sp.toFixed(0)}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        "ok", "查询工程", `×${sp.toFixed(0)} 加速`,
        [
          { label: "原始 series", val: `${this.rawK}K`, cls: "red" },
          { label: "预聚 series", val: `${this.aggK}K`, cls: "green" },
          { label: "裸查样本", val: `${(raw / 1e9).toFixed(2)}B`, cls: "red" },
          { label: "预报样本", val: `${(agg / 1e6).toFixed(1)}M`, cls: "green" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>查询规模</span></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>原始 series = <strong>${this.rawK}K</strong></span></div>
          <input class="ctrl-slider" type="range" min="50" max="2000" step="50" value="${this.rawK}" data-rr="rawK" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>查询窗口 = <strong>${this.hours}</strong> h</span></div>
          <input class="ctrl-slider" type="range" min="1" max="72" step="1" value="${this.hours}" data-rr="hours" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>预聚后 series = <strong>${this.aggK}K</strong></span></div>
          <input class="ctrl-slider" type="range" min="0.5" max="50" step="0.5" value="${this.aggK}" data-rr="aggK" /></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "为什么一个仪表盘能把 TSDB 拉垮？",
        `<p>PromQL 子查询 <code>rate(http_requests_total[24h:10s])</code> 要在每个评估点向下展开：每 10s 取一次、每次取 5m 窗口的所有样本，样本数 = series × 评估次数 × 每窗口点数，指数级放大。</p>
         <ul>
           <li><strong>本案</strong>：${this.hours}h × ${this.rawK}K series 裸查要 ${(raw / 1e9).toFixed(1)}B 样本；recording rule 预聚合到 ${this.aggK}K 后只要 ${(agg / 1e6).toFixed(0)}M，×${sp.toFixed(0)}。</li>
           <li><strong>分层</strong>：raw → zone/service/slo 多级预聚合，仪表盘只碰最细它需要的层；范围越宽、层级越高。</li>
           <li><strong>配套</strong>：配合 burn-rate 用预聚好的错误率序列，报警与展示成本同步下降。</li>
         </ul>`,
        "../09-promql-recording-burnrate/",
        "OBS-09 PromQL、Recording Rule 与 Burn-Rate"
      );

      $("controls-panel").querySelectorAll("[data-rr]").forEach((el) => {
        el.oninput = () => { this[el.dataset.rr] = Number(el.value); this.render(); };
      });
      if (sp > 100) awardBadge("record_boost");
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.rawK = 500; this.aggK = 2; this.hours = 24; this.render(); },
  };

  /* =========================================================================
     TAB 6: 仪表盘认知负荷（book/17 dashboard-cognitive-load）
     ========================================================================= */

  const tabCognitive = {
    panels: 18, timeToFind: 1, // min
    render() {
      const W = 780, H = 440;
      const cog = this.panels * 0.4 + this.timeToFind * 3; // stylized cognitive load
      let svg = "";

      const x0 = 96, x1 = W - 40, yBot = 320, yTop = 70;
      svg += sketchLine(x0, yBot, x1, yBot, { seed: "cg-ax", stroke: "var(--ink)", width: 2, single: true });
      svg += svgText(x1, yBot + 20, "面板数 →", { anchor: "end", size: 11, mono: true, fill: "var(--ink-muted)" });
      svg += sketchLine(x0, yBot, x0, yTop, { seed: "cg-ay", stroke: "var(--ink)", width: 2, single: true });
      svg += svgText(x0 - 8, yTop - 4, "找到根因时间", { anchor: "end", size: 11, mono: true, fill: "var(--ink-muted)" });

      // rising curve: more panels -> longer MTTR
      let prev = null;
      for (let p = 2; p <= 40; p += 2) {
        const t = Math.log2(p) * 2 + (p / 10) * 2;
        const px = x0 + (p / 40) * (x1 - x0), py = yBot - (t / 20) * (yBot - yTop);
        if (prev) svg += sketchLine(prev[0], prev[1], px, py, { seed: `cg-${p}`, stroke: "var(--red-stroke)", width: 2.6, single: true });
        prev = [px, py];
      }
      const mx = x0 + (this.panels / 40) * (x1 - x0), my = yBot - ((Math.log2(this.panels) * 2 + (this.panels / 10) * 2) / 20) * (yBot - yTop);
      svg += sketchCircle(mx, my, 9, { seed: "cg-m", fill: "var(--red-fill)", stroke: "var(--red-stroke)", width: 2.6 });
      svg += svgText(mx + 12, my, `${this.panels} 面板`, { anchor: "start", size: 11, mono: true, weight: 700, fill: "var(--red-stroke)" });

      // sweet spot annotation
      const sx = x0 + (7 / 40) * (x1 - x0), sy = yBot - ((Math.log2(7) * 2 + (7 / 10) * 2) / 20) * (yBot - yTop);
      svg += sketchCircle(sx, sy, 11, { seed: "cg-s", fill: "var(--green-fill)", stroke: "var(--green-stroke)", width: 2.6 });
      svg += svgText(sx, sy - 18, "甜区 ~7±2", { size: 10.5, mono: true, weight: 700, fill: "var(--green-stroke)" });

      svg += sketchRect(70, 358, W - 140, 74, { seed: "cg-card", fill: "var(--amber-fill)", stroke: "var(--amber-stroke)", width: 2, shadow: true });
      svg += svgText(94, 384, `面板越多 MTTR 越长：${this.panels} 面板时定位时间已超甜区`, { anchor: "start", size: 12.5, weight: 700, fill: "var(--ink)" });
      svg += svgText(94, 410, `凤凰城工作记忆 ~7±2 项：把「读懂每张图」变成「先看哪个」的决策负担`, { anchor: "start", size: 11, fill: "var(--ink-muted)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        `${this.panels} 面板的「全景仪表盘」看着高级，定位根因的时间却随面板数超线性增长——每一张图都在消耗事故时的有限工作记忆。拖面板数看甜区。`,
        this.panels > 15
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "认知负荷：仪表盘不是越多越好";
      $("stage-subtitle").textContent = "工作记忆 ~7±2：超过甜区后面板本身成了障碍";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:var(--amber-stroke)">${this.panels} 面板</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        this.panels > 15 ? "warn" : "ok",
        "认知负荷",
        this.panels > 15 ? "超甜区" : "在甜区内",
        [
          { label: "面板数", val: `${this.panels}`, cls: this.panels > 15 ? "red" : "green" },
          { label: "甜区", val: "~7±2", cls: "blue" },
          { label: "定位时间", val: `~${(Math.log2(this.panels) * 2 + (this.panels / 10) * 2).toFixed(0)} min`, cls: "amber" },
          { label: "对策", val: "分层钻取", cls: "" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>仪表盘规模</span></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>首页面板数 = <strong>${this.panels}</strong></span></div>
          <input class="ctrl-slider" type="range" min="2" max="40" step="1" value="${this.panels}" data-cg="panels" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>甜区 ~7±2：概述 → 钻取 → 明细三层优于一屏全铺</span></div></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "为什么事故时「全景大屏」帮了倒忙？",
        `<p>凤凰城工作记忆约 7±2 个对象。事故时是「一年的预算」——读 18 个面板不只是 18 次注视，更是「先看哪个、图和图怎么关联」的决策成本，MTTR 随面板数超线性增长。</p>
         <ul>
           <li><strong>模式</strong>：概述层（SLO/燃烧率/可用性一张卡）→ 钻取层（service/route/instance）→ 明细层（原始 series）。每层只解决一个决策。</li>
           <li><strong>反模式</strong>：把所有 metric 平铺、一幅图里 30 条 series、红绿阈值靠眼辨。</li>
           <li><strong>衡量</strong>：新仪表盘上线后看「事故时它的 clickpath」与定位时间，而不是「包含多少监控」。</li>
         </ul>`,
        "../17-dashboard-cognitive-load/",
        "OBS-17 仪表盘与认知负荷"
      );

      $("controls-panel").querySelectorAll("[data-cg]").forEach((el) => {
        el.oninput = () => { this[el.dataset.cg] = Number(el.value); this.render(); };
      });
      if (this.panels > 25) awardBadge("cog_overload");
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.panels = 18; this.timeToFind = 1; this.render(); },
  };

  /* =========================================================================
     TAB 7: 观测时间剧场
     ========================================================================= */

  const tabTheater = {
    sel: 1,
    items: [
      { icon: "📊", name: "直方图盲区", tab: 0, tone: "purple", line: "P99 只能从桶边界猜" },
      { icon: "💥", name: "基数爆炸", tab: 1, tone: "red", line: "label 是乘法" },
      { icon: "🔥", name: "Burn-Rate", tab: 2, tone: "amber", line: "一个预算三档用" },
      { icon: "✂️", name: "Head vs Tail", tab: 3, tone: "blue", line: "错误保留 100%" },
      { icon: "📥", name: "Collector 背压", tab: 4, tone: "green", line: "背压链条要估内存" },
      { icon: "⚡", name: "Recording Rule", tab: 5, tone: "teal", line: "重活预做" },
      { icon: "🧠", name: "认知负荷", tab: 6, tone: "purple", line: "面板不是越多越好" },
    ],
    render() {
      const W = 780, H = 460;
      let svg = "";
      const x0 = 80, x1 = W - 60, y = 130;
      svg += sketchLine(x0, y, x1, y, { seed: "ot-ax", stroke: "var(--ink)", width: 2.4, single: true });
      svg += sketchArrow(x1 - 20, y, x1, y, { seed: "ot-ax-a", stroke: "var(--ink)", width: 2, single: true });
      this.items.forEach((it, i) => {
        const x = x0 + (i / (this.items.length - 1)) * (x1 - x0);
        const up = i % 2 === 0;
        const yy = up ? y - 40 : y + 40;
        const active = i === this.sel;
        svg += sketchLine(x, y, x, yy + (up ? 10 : -10), { seed: `ot-t-${i}`, stroke: active ? toneVar(it.tone, "stroke") : "var(--paper-border)", width: active ? 2.6 : 1.6 });
        svg += sketchCircle(x, yy, active ? 17 : 12, { seed: `ot-c-${i}`, fill: active ? toneVar(it.tone, "fill") : "var(--paper-card)", stroke: toneVar(it.tone, "stroke"), width: active ? 2.6 : 2, shadow: active });
        svg += svgText(x, yy + 3, it.icon, { size: active ? 14 : 11 });
        svg += `<g class="svg-clickable" data-ot="${i}"><circle cx="${x}" cy="${yy}" r="22" fill="transparent"/></g>`;
        svg += svgText(x, yy + (up ? -24 : 24), it.name, { size: 10.5, weight: 700, fill: active ? toneVar(it.tone, "text") : "var(--ink-muted)" });
      });
      const m = this.items[this.sel];
      svg += sketchRect(80, 230, W - 160, 140, { seed: "ot-card", fill: toneVar(m.tone, "fill"), stroke: toneVar(m.tone, "stroke"), width: 2.4, shadow: true });
      svg += svgText(W / 2, 268, `${m.icon} ${m.name}`, { size: 20, hand: true, weight: 800, fill: toneVar(m.tone, "text") });
      svg += svgText(W / 2, 300, m.line, { size: 13, fill: "var(--ink)" });
      svg += svgText(W / 2, 332, "点上方里程碑切换，或下方按钮直达对应实验", { size: 11.5, mono: true, fill: toneVar(m.tone, "stroke") });
      svg += `<g><rect x="${W / 2 - 190}" y="${H - 42}" width="380" height="30" rx="8" fill="var(--paper-card)" stroke="${toneVar(m.tone, "stroke")}" stroke-width="2"/>`;
      svg += svgText(W / 2, H - 22, "七个观测课题：从数学表示到人的认知", { size: 12, weight: 700, fill: "var(--ink)" });
      svg += `</g>`;

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(`选中「${m.name}」：${m.line}。`, "可观测的难点不在「能不能采到」，而在「采到的能不能编码成可信的数学与可读的认知」。");
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "SRE-Observability 时间剧场：从数学到认知";
      $("stage-subtitle").textContent = "从直方图精度到仪表盘负荷，每个实验揭开一个被「采到了」掩盖的问题";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${toneVar(m.tone, "stroke")}">${m.name}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard("ok", "观测主线", "7 个实验",
        [
          { label: "当前选中", val: m.name, cls: m.tone },
          { label: "主线", val: m.line, cls: "" },
          { label: "直达实验", val: `Tab ${m.tab + 1}`, cls: "blue" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>进入实验</span></div>
        <div class="ctrl-group"><div class="btn-row">
          <button class="action-btn" data-ot-go="${m.tab}" type="button">打开「${esc(m.name)}」实验 →</button>
        </div></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>点上方任一里程碑圆点切换选中</span></div></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "为什么按「表示—成本—认知」来排？",
        `<p>可观测系统有三层可被默认假设藏起来的问题：表示层（直方图/分位数的数学限制）、成本层（基数/采样/管线预算）、认知层（仪表盘与人）。SRE-Observability 这门课就是把这三层都摆到明面上。</p>
         <ul>
           <li><strong>表示</strong>：线性桶盲区与 HDR 的常数相对误差；</li>
           <li><strong>成本</strong>：基数爆炸、Head-vs-Tail 保留率、Collector 背压、子查询放大；</li>
           <li><strong>认知</strong>：burn-rate 把烧速量化、仪表盘认知负荷决定 MTTR。</li>
         </ul>`,
        "../README/",
        "SRE-Observability 全书地图"
      );

      $("stage-host").querySelectorAll("[data-ot]").forEach((g) => { g.onclick = () => { this.sel = Number(g.dataset.ot); this.render(); }; });
      $("controls-panel").querySelectorAll("[data-ot-go]").forEach((b) => { b.onclick = () => { PG.switchTab(Number(b.dataset.otGo)); }; });
      awardBadge("obs_map");
    },
    next() { this.sel = (this.sel + 1) % this.items.length; this.render(); },
    prev() { this.sel = (this.sel - 1 + this.items.length) % this.items.length; this.render(); },
    seek(i) { this.sel = i % this.items.length; this.render(); },
    reset() { stopPlayback(); this.sel = 1; this.render(); },
  };

  /* -- Badges & boot ----------------------------------------------------------- */


  /* =========================================================================
     TAB 09: 前沿新章交互实验台（数字口径 100% 取自对应章节 calc/NN.py 实跑）
     ========================================================================= */
  const FRONTIER_SCENARIOS = [
  {
    "id": "obs23",
    "chapter": "OBS-23",
    "href": "../23-agent-telemetry-schema-alert-eval/",
    "name": "多字段 Schema 漂移引发 Agent 查询静默失效（calc/23.py）",
    "xLabel": "Agent 查询依赖的必填字段数 k",
    "yLabel": "查询静默失效率 (%)",
    "xMin": 1,
    "xMax": 12,
    "xStep": 1,
    "xDefault": 8,
    "critX": 5,
    "critNote": "k=5 失效已超 40%",
    "riskName": "SDK 升级无契约 p=10% (%)",
    "safeName": "Weaver+门禁 p=0.2% (%)",
    "xs": [
      1,
      3,
      5,
      8,
      12
    ],
    "riskYs": [
      10.0,
      27.1,
      40.95,
      56.95,
      71.76
    ],
    "safeYs": [
      0.2,
      0.6,
      1.0,
      1.59,
      2.37
    ],
    "unit": "%",
    "blurb": "依赖 12 个语义字段时，10% 单字段漂移会让下游 Agent 71.76% 查询返回空结果；引入 OTel Weaver 契约门禁可压至 2.37%。"
  }
];

  function interpSeries(xs, ys, x) {
    if (x <= xs[0]) return ys[0];
    if (x >= xs[xs.length - 1]) return ys[ys.length - 1];
    for (let i = 0; i < xs.length - 1; i++) {
      if (x >= xs[i] && x <= xs[i + 1]) {
        const t = (x - xs[i]) / (xs[i + 1] - xs[i]);
        return ys[i] + t * (ys[i + 1] - ys[i]);
      }
    }
    return ys[ys.length - 1];
  }

  const tabFrontier = {
    scenIdx: 0,
    x: FRONTIER_SCENARIOS[0].xDefault,
    render() {
      const s = FRONTIER_SCENARIOS[this.scenIdx % FRONTIER_SCENARIOS.length];
      if (this.x < s.xMin || this.x > s.xMax) this.x = s.xDefault;
      const W = 780, H = 430;
      const x0 = 74, x1 = W - 46, y0 = 64, y1 = 286;
      const allYs = [...s.riskYs, ...s.safeYs];
      const minY = Math.min(0, ...allYs);
      const maxY = Math.max(...allYs) * 1.12 || 1;
      const px = (xv) => x0 + ((xv - s.xMin) / (s.xMax - s.xMin)) * (x1 - x0);
      const py = (yv) => y1 - ((yv - minY) / (maxY - minY)) * (y1 - y0);

      let svg = "";
      svg += svgText(W / 2, 24, `${s.chapter} · ${s.name}`, { size: 13.5, weight: 800, fill: "var(--ink)" });
      svg += sketchLine(x0, y1, x1, y1, { seed: `fr-ax-${s.id}`, stroke: "var(--ink)", width: 2, single: true });
      svg += sketchLine(x0, y1, x0, y0, { seed: `fr-ay-${s.id}`, stroke: "var(--ink)", width: 2, single: true });
      svg += svgText(x0 - 10, y0 - 6, s.yLabel, { size: 10, mono: true, fill: "var(--ink-muted)", anchor: "end" });
      svg += svgText((x0 + x1) / 2, y1 + 24, s.xLabel, { size: 10.5, mono: true, fill: "var(--ink-muted)" });

      // 临界参考虚线（不用 sketchZigzag，用标准虚线 + 圆点）
      const cx = px(s.critX);
      svg += sketchLine(cx, y1, cx, y0, { seed: `fr-cr-${s.id}`, stroke: "var(--amber-stroke)", width: 1.8, dashed: "6 4", single: true });
      svg += svgText(Math.min(x1 - 54, Math.max(x0 + 54, cx)), y0 + 10, s.critNote, { size: 10, mono: true, weight: 700, fill: "var(--amber-text)" });

      // 风险曲线（红）与稳态/治理曲线（绿）
      for (let i = 0; i < s.xs.length - 1; i++) {
        svg += sketchLine(px(s.xs[i]), py(s.riskYs[i]), px(s.xs[i + 1]), py(s.riskYs[i + 1]), { seed: `fr-r-${s.id}-${i}`, stroke: "var(--red-stroke)", width: 2.8 });
        svg += sketchLine(px(s.xs[i]), py(s.safeYs[i]), px(s.xs[i + 1]), py(s.safeYs[i + 1]), { seed: `fr-g-${s.id}-${i}`, stroke: "var(--green-stroke)", width: 2.4, dashed: "6 4" });
      }
      const curRisk = interpSeries(s.xs, s.riskYs, this.x);
      const curSafe = interpSeries(s.xs, s.safeYs, this.x);
      const curPx = px(this.x);
      svg += sketchLine(curPx, y1, curPx, y0, { seed: `fr-cur-${s.id}`, stroke: "var(--blue-stroke)", width: 2, dashed: "4 4", single: true });
      svg += sketchCircle(curPx, py(curRisk), 7, { seed: `fr-pr-${s.id}`, fill: "var(--red-fill)", stroke: "var(--red-stroke)", width: 2.4, shadow: true });
      svg += sketchCircle(curPx, py(curSafe), 6, { seed: `fr-pg-${s.id}`, fill: "var(--green-fill)", stroke: "var(--green-stroke)", width: 2.2 });

      // 图例 + 底栏判词
      svg += sketchLine(x0 + 10, y1 + 48, x0 + 38, y1 + 48, { seed: `fr-lr-${s.id}`, stroke: "var(--red-stroke)", width: 2.8, single: true });
      svg += svgText(x0 + 46, y1 + 52, `${s.riskName}: ${curRisk.toFixed(2)}${s.unit}`, { size: 10.5, mono: true, fill: "var(--red-text)", anchor: "start" });
      svg += sketchLine(W / 2 + 10, y1 + 48, W / 2 + 38, y1 + 48, { seed: `fr-lg-${s.id}`, stroke: "var(--green-stroke)", width: 2.4, dashed: "5 3", single: true });
      svg += svgText(W / 2 + 46, y1 + 52, `${s.safeName}: ${curSafe.toFixed(2)}${s.unit}`, { size: 10.5, mono: true, fill: "var(--green-text)", anchor: "start" });

      const crossed = this.x >= s.critX;
      svg += sketchRect(x0, y1 + 72, x1 - x0, 44, {
        seed: `fr-box-${s.id}`,
        fill: crossed ? "var(--red-fill)" : "var(--green-fill)",
        stroke: crossed ? "var(--red-stroke)" : "var(--green-stroke)",
        width: 1.8, shadow: true, rx: 8,
      });
      svg += svgText((x0 + x1) / 2, y1 + 98, crossed ? `⚠ 参数 ${this.x} 已跨过临界区（${s.critNote}）· 对比红/绿曲线落差` : `✓ 参数 ${this.x} 尚处安全区 · 继续向右拖动可触发临界拐点`, {
        size: 11.5, weight: 800, fill: crossed ? "var(--red-text)" : "var(--green-text)",
      });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(s.blurb, crossed);
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = `${s.chapter} · ${s.name}`;
      $("stage-subtitle").textContent = "前沿补篇可拖参数实验室 · 红线无治理 vs 绿线护栏口径（全部源自 calc/ 实算）";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${crossed ? "var(--red-stroke)" : "var(--green-stroke)"}">${s.chapter}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        crossed ? "violated" : "ok",
        crossed ? "已跨临界拐点" : "处于稳态安全区",
        `${s.chapter} · x=${this.x}`,
        [
          { label: s.riskName, val: `${curRisk.toFixed(2)}${s.unit}`, cls: "red" },
          { label: s.safeName, val: `${curSafe.toFixed(2)}${s.unit}`, cls: "green" },
          { label: "临界阈值", val: s.critNote, cls: "blue" },
        ]
      );
      if (crossed) awardBadge("frontier_lab");

      const scenButtons = FRONTIER_SCENARIOS.length > 1
        ? `<div class="ctrl-group"><div class="ctrl-label"><span>切换前沿新章场景</span></div><div class="seg-control">${FRONTIER_SCENARIOS.map((sc, i) => `<button class="seg-btn ${i === this.scenIdx ? "active" : ""}" data-fr-sc="${i}" type="button">${esc(sc.chapter)}</button>`).join("")}</div></div>`
        : "";
      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>前沿新章参数调节</span></div>
        ${scenButtons}
        <div class="ctrl-group">
          <div class="ctrl-label"><span>${esc(s.xLabel)} = <strong>${this.x}</strong></span></div>
          <input type="range" id="fr-slider" min="${s.xMin}" max="${s.xMax}" step="${s.xStep}" value="${this.x}" style="width:100%" />
        </div>
      `;
      $("controls-panel").querySelectorAll("[data-fr-sc]").forEach((b) => {
        b.onclick = () => {
          this.scenIdx = Number(b.dataset.frSc);
          this.x = FRONTIER_SCENARIOS[this.scenIdx].xDefault;
          this.render();
        };
      });
      const sl = $("fr-slider");
      if (sl) sl.oninput = () => { this.x = Number(sl.value); this.render(); };

      $("explainer-panel").innerHTML = renderExplainer(
        `${s.chapter} 为什么必须用定量曲线卡红线？`,
        `<p>${esc(s.blurb)}</p>`,
        s.href,
        `阅读 ${s.chapter} 完整正文章节`
      );
    },
    next() { stopPlayback(); },
    prev() { stopPlayback(); },
    seek() {},
    reset() {
      const s = FRONTIER_SCENARIOS[this.scenIdx % FRONTIER_SCENARIOS.length];
      this.x = s.xDefault;
      this.render();
    },
  };

  const BADGES = {
    hist_blind: { icon: "📊", name: "桶宽吞延迟", desc: "让线性桶宽超过真实延迟，看见 P99 的误差上界" },
    card_boom: { icon: "💥", name: "一标签打死 TSDB", desc: "把 label 阶梯加到超 64 GiB 节点内存" },
    burn_page: { icon: "🔥", name: "拉出呼叫", desc: "切到 Tier1 看 14.4× 阈值如何几分钟内抓突发" },
    tail_recall: { icon: "✂️", name: "错误全留", desc: "切到 Tail 采样看错误 100% 保留" },
    collector_oom: { icon: "📥", name: "Collector 自爆", desc: "把吞吐与 tail 等待堆到 Collector 1 GiB 稳态" },
    record_boost: { icon: "⚡", name: "百倍预报", desc: "recording rule 预聚加速超 100×" },
    cog_overload: { icon: "🧠", name: "20 面板症", desc: "把仪表盘堆到超 25 面板看 MTTR 曲线" },
    obs_map: { icon: "🗺", name: "观测地图", desc: "打开观测时间剧场看全书结构" },
    frontier_lab: { icon: "🔭", name: "观测契约通关", desc: "在 OBS-23 实验台对比无契约漂移与 Weaver 门禁" },
  };

  const TABS = [tabHistogram, tabCardinality, tabBurn, tabSampling, tabCollector, tabRecording, tabCognitive, tabTheater, tabFrontier];

  const TAB_STATE_FIELDS = {
    0: ["trueLatency", "bucketWidth"],
    1: ["stageIdx", "bytesPerSeries"],
    2: ["tier"],
    3: ["mode", "rate", "waitS"],
    4: ["rateK", "spanB", "batchS", "tailS", "gcMult"],
    5: ["rawK", "aggK", "hours"],
    6: ["panels", "timeToFind"],
    7: ["sel"],
    8: ["scenIdx", "x"],
  };

  PG.boot({
    book: { slug: "sre-observability", title: "SRE-Observability", siteTitle: "SRE-Observability", home: "../" },
    tabs: TABS,
    badges: BADGES,
    stateFields: TAB_STATE_FIELDS,
  });
})();

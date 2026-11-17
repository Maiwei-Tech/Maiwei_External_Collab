/* DEMO-2E96-UK: server-authorized, same-source CNY order profit. No demo fallback. */
(() => {
  "use strict";
  const echarts = A89Echarts.default;
  function newRequestId() {
    // Internal HTTP hosts may not expose randomUUID; getRandomValues is available.
    if (crypto.randomUUID) return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join(
      "",
    );
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }
  const $ = (id) => document.getElementById(id);
  const esc = (value) =>
    String(value ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
  const num = (v, digits = 2) =>
    v == null
      ? "—"
      : Number(v).toLocaleString("zh-CN", {
          maximumFractionDigits: digits,
          minimumFractionDigits: digits,
        });
  const money = (v) => (v == null ? "—" : `¥${num(v)}`);
  const pct = (v) => (v == null ? "—" : `${num(v)}%`);
  const text = (id, value) => {
    $(id).textContent = value;
  };
  const state = {
    reports: {},
    errors: {},
    records: [],
    recordsReady: false,
    filter: "all",
    sort: null,
    page: 1,
    week: 1,
    points: new Map(),
  };
  let ctx,
    chart,
    generation = 0,
    reviewGeneration = 0,
    controller;
  async function api(path, payload, signal) {
    const response = await AUTH.fetch(
      `/api/store-improvement/${path}`,
      payload
        ? {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
            signal,
          }
        : { signal },
    );
    let data;
    try {
      data = await response.json();
    } catch {
      throw new Error("服务返回异常，请稍后重试");
    }
    if (!response.ok)
      throw new Error(
        typeof data.detail === "string"
          ? data.detail
          : "输入内容或权限校验未通过，请检查后重试",
      );
    return data;
  }
  const range = (r) =>
    r?.start
      ? `${r.start} 至 ${r.end} · ${r.days}天${r.includes_today ? "（含今日未完整数据）" : ""}`
      : "暂无该区间数据";
  const latest = (kind) => [
    ...new Map(
      state.records
        .filter((r) => r.kind === kind)
        .map((r) => [r.record_key, r])
        .reverse(),
    ).values(),
  ];
  const dayAt = (i) => {
    const d = new Date("2026-10-15T12:00:00Z");
    d.setUTCDate(d.getUTCDate() + i);
    return d.toISOString().slice(0, 10);
  };
  function notice() {
    const current = state.reports.current;
    const errors = Object.entries(state.errors).map(
      ([k, v]) =>
        `${{ current: "观察期", completed: "完整日", baseline: "基线", recent: "近7日" }[k] || k}：${v}`,
    );
    $("load-state").classList.toggle("error", errors.length > 0);
    text(
      "load-state",
      errors.length
        ? errors.join("；")
        : current?.state === "not_started"
          ? "观察期尚未开始。下方基线仅供参考，不计入本次目标。"
          : current?.state === "no_rows"
            ? "领星尚未返回该区间明细，不能据此认定利润为零。请稍后重新读取。"
            : current
              ? `查询区间：${range(current)}；读取时间（北京时间）：${current.queried_at.replace("T", " ")}。${current.includes_today ? "今日数据未完整、费用可能回补，当前利润为暂计值。" : "费用可能回补，读取时间不代表已结算。"}`
              : "正在读取领星订单利润…",
    );
  }
  function renderProgress() {
    const p = state.reports.current?.progress;
    if (!p) {
      ["profit", "gap", "required", "recent", "forecast"].forEach((id) =>
        text(id, "—"),
      );
      ["remaining", "recent-note", "elapsed", "pace-note"].forEach((id) =>
        text(id, ""),
      );
      text("completion", "累计利润待数据返回");
      $("profit-bar").style.width = "0";
      $("time-mark").style.left = "0";
      $("load-trend").disabled = true;
      drawChart();
      return;
    }
    const recent = state.reports.recent;
    const completed = state.reports.completed;
    const trendProfit = completed?.summary?.profit;
    const avg =
      recent?.days === 7 && recent.summary ? recent.summary.profit / 7 : null;
    text("profit", num(p.profit));
    text("gap", money(p.gap));
    text("required", money(p.required));
    text(
      "remaining",
      p.remaining
        ? `剩余 ${p.remaining} 天${state.reports.current.includes_today ? "（含今日未结束）" : ""}`
        : "观察期已结束，等待结算核定",
    );
    text("recent", money(avg));
    text(
      "recent-note",
      avg == null ? "需有观察期内完整7天数据" : range(recent),
    );
    text(
      "forecast",
      money(
        trendProfit != null && avg != null
          ? trendProfit + avg * p.remaining
          : null,
      ),
    );
    text("elapsed", `已结束 ${p.elapsed} / 32天`);
    text(
      "completion",
      p.completion == null
        ? "累计利润待数据返回"
        : `目标完成 ${pct(p.completion)}${state.reports.current.includes_today ? " · 含今日暂计" : ""}`,
    );
    $("profit-bar").style.width =
      `${Math.max(0, Math.min(100, p.completion || 0))}%`;
    $("time-mark").style.left = `${(p.elapsed / 32) * 100}%`;
    text(
      "pace-note",
      trendProfit == null
        ? "全期参考日均 ¥625；缺口含今日暂计利润，尚无完整经营日可比较趋势。"
        : `截至完整日参考目标 ${money(p.expected)}，完整日实际${trendProfit - p.expected >= 0 ? "领先" : "落后"} ${money(Math.abs(trendProfit - p.expected))}；今日暂计不参与趋势比较。`,
    );
    $("load-trend").disabled = !state.reports.current?.summary;
    if (state.reports.current?.summary)
      state.points.set(state.reports.current.end, p.profit);
    text(
      "trend-state",
      state.reports.current?.includes_today
        ? "今日点为暂计值；可加载此前完整日进度"
        : "可加载逐日累计进度",
    );
    drawChart();
  }
  function renderMetrics() {
    const current = state.reports.completed,
      baseline = state.reports.baseline;
    const preview = !current?.summary,
      r = preview ? baseline : current,
      b = baseline?.summary;
    const s = r?.summary;
    text(
      "metric-basis",
      preview
        ? `完整日数据尚不可用，仅展示启动前基线：${range(baseline)}；今日暂计不用于日均对比。`
        : `本期 ${range(current)}，对比启动前28天；规模按日均，比率按百分点。`,
    );
    const metrics = [
      ["日均订单利润", "profit", "daily"],
      ["订单利润率", "margin", "pct"],
      ["件均成交价", "unit_price", "money"],
      ["件均利润", "unit_profit", "money"],
      ["广告费率 TACOS", "tacos", "pct"],
      ["日均销量", "units", "units"],
    ];
    $("metrics").innerHTML = metrics
      .map(([label, key, type]) => {
        const v = s
          ? type === "daily" || type === "units"
            ? s[key] / r.days
            : s[key]
          : null;
        const bv = b
          ? type === "daily" || type === "units"
            ? b[key] / baseline.days
            : b[key]
          : null;
        const format = type === "pct" ? pct : type === "units" ? num : money;
        const delta = v != null && bv != null && !preview ? v - bv : null;
        return `<div class="metric"><span>${label}</span><strong>${format(v)}</strong><small>${preview ? "启动前基线" : `基线 ${format(bv)}`}</small><small>${delta == null ? "暂不判定改善" : `变化 ${delta >= 0 ? "+" : ""}${num(delta)}${type === "pct" ? " 个百分点" : ""}`}</small></div>`;
      })
      .join("");
    const focusReport = state.reports.current?.summary
      ? state.reports.current
      : baseline;
    const fs = focusReport?.summary;
    const list = focusReport?.products || [],
      losses = list.filter((p) => p.profit < 0),
      adLoss = losses.filter((p) => p.ads > 0);
    text(
      "focus-window",
      focusReport === baseline
        ? "基线核对"
        : focusReport?.includes_today
          ? "本期含今日暂计"
          : "本期核对",
    );
    $("focus-items").innerHTML = [
      [
        "广告投入",
        fs
          ? `广告费 ${money(fs.ads)}，TACOS ${pct(fs.tacos)}；${adLoss.length} 个MSKU有广告投入且订单利润为负。`
          : "等待同区间广告费用。",
        "ads",
      ],
      [
        "定价与件均利润",
        fs
          ? `件均成交价 ${money(fs.unit_price)}，件均利润 ${money(fs.unit_profit)}。结合降价记录核对，不能仅凭销量判断效果。`
          : "等待成交价与销量数据。",
        "all",
      ],
      [
        "产品结构",
        fs
          ? `${losses.length} 个亏损MSKU，合计订单利润 ${money(losses.reduce((a, p) => a + p.profit, 0))}；优先逐项核对费用和销量。`
          : "等待产品利润明细。",
        "loss",
      ],
    ]
      .map(
        ([title, description, filter], i) =>
          `<li><span class="focus-num">0${i + 1}</span><div><b>${title}</b><p>${description}</p><button type="button" data-focus="${filter}">查看产品明细 →</button></div></li>`,
      )
      .join("");
  }
  function productSort() {
    return (
      state.sort || {
        key: state.filter === "ads" ? "ads" : "profit",
        direction: ["profit", "ads"].includes(state.filter) ? "desc" : "asc",
      }
    );
  }
  function renderProducts() {
    const period = $("product-period").value,
      r = state.reports[period];
    text(
      "product-basis",
      state.errors[period] ||
        `${range(r)}${period === "baseline" ? " · 历史基线，不计入本次目标" : ""}`,
    );
    const q = $("product-search").value.trim().toLowerCase();
    let rows = (r?.products || []).filter((p) =>
      `${p.name} ${p.seller_sku} ${p.asin}`.toLowerCase().includes(q),
    );
    if (state.filter === "loss") rows = rows.filter((p) => p.profit < 0);
    if (state.filter === "ads")
      rows = rows.filter((p) => p.ads > 0 && p.profit < 0);
    const sort = productSort();
    rows.sort((a, b) => {
      // Refunds are stored as expenses but displayed with Lingxing's original sign.
      const value = (p) =>
        p[sort.key] == null
          ? null
          : sort.key === "refunds"
            ? -p[sort.key]
            : p[sort.key];
      const av = value(a),
        bv = value(b);
      if (av == null) return bv == null ? 0 : 1;
      if (bv == null) return -1;
      return (av - bv) * (sort.direction === "asc" ? 1 : -1);
    });
    document
      .querySelectorAll("th[aria-sort]")
      .forEach((th) => th.setAttribute("aria-sort", "none"));
    document.querySelectorAll("[data-sort]").forEach((button) => {
      const active = button.dataset.sort === sort.key;
      button.classList.toggle("selected", active);
      button.querySelector(".sort-direction").textContent = active
        ? sort.direction === "asc"
          ? "↑"
          : "↓"
        : "↕";
      const next =
        active && sort.direction === "desc" ? "从低到高" : "从高到低";
      button.title = `点击按${button.dataset.label}${next}排序`;
      button.setAttribute("aria-label", button.title);
      if (active)
        button
          .closest("th")
          .setAttribute(
            "aria-sort",
            sort.direction === "asc" ? "ascending" : "descending",
          );
    });
    const pages = Math.max(1, Math.ceil(rows.length / 25));
    state.page = Math.min(state.page, pages);
    $("product-rows").innerHTML =
      rows
        .slice((state.page - 1) * 25, state.page * 25)
        .map(
          (p) =>
            `<tr><td><button type="button" data-product="${esc(p.seller_sku)}">${esc(p.name)}</button><small>${esc(p.seller_sku)} · ${esc(p.asin)}</small></td><td>${num(p.units, 0)}</td><td>${money(p.sales)}</td><td class="${p.profit < 0 ? "bad" : "profit-value"}">${money(p.profit)}</td><td>${pct(p.margin)}</td><td>${money(p.unit_price)}</td><td>${money(p.ads)}<small>${pct(p.tacos)}</small></td><td>${money(p.refunds == null ? null : -p.refunds)}</td><td>${num(p.returns, 0)}</td><td>${num(p.refund_quantity, 0)}</td><td><button type="button" data-action="${esc(p.seller_sku)}" ${ctx?.can_write && state.recordsReady ? "" : "disabled"}>记录措施</button></td></tr>`,
        )
        .join("") ||
      '<tr><td colspan="11">该区间暂无可展示的匹配明细。</td></tr>';
    text("product-count", `共 ${rows.length} 个MSKU · 每页25个`);
    text("page-number", `${state.page} / ${pages}`);
    $("prev-page").disabled = state.page <= 1;
    $("next-page").disabled = state.page >= pages;
    document
      .querySelectorAll("[data-filter]")
      .forEach((b) =>
        b.classList.toggle("selected", b.dataset.filter === state.filter),
      );
  }
  function showDialog(title, html) {
    text("dialog-title", title);
    $("dialog-body").innerHTML = html;
    if (!$("detail-dialog").open) $("detail-dialog").showModal();
  }
  function showProduct(sku) {
    const r = state.reports[$("product-period").value],
      p = r.products.find((p) => p.seller_sku === sku);
    if (!p) return;
    showDialog(
      p.name,
      `<p>${esc(sku)} · ${esc(p.asin)}<br>${range(r)}</p><div class="dialog-facts">${[
        ["订单利润", money(p.profit)],
        ["广告费", money(p.ads)],
        ["ACOS", pct(p.acos)],
        ["退款金额", money(p.refunds == null ? null : -p.refunds)],
        ["退货量", num(p.returns, 0)],
        ["退款量", num(p.refund_quantity, 0)],
        ["件均利润", money(p.unit_profit)],
      ]
        .map(([k, v]) => `<div><span>${k}</span><strong>${v}</strong></div>`)
        .join(
          "",
        )}</div><p>利润已包含领星归集费用，不再重复扣减广告费。缺失指标显示“—”；退款、退货可能跨期回补，不能据此直接判定措施因果。</p>`,
    );
  }
  function evidenceText(e) {
    if (e.week)
      return `周区间 ${range(e.week)}，订单利润 ${money(e.week.summary?.profit)}；保存时累计 ${money(e.cumulative.summary?.profit)}${e.partial ? "（本周尚未结束）" : ""}`;
    return `保存时观察期 ${range(e)}，订单利润 ${money(e.summary?.profit)}${e.product ? `；关联MSKU利润 ${money(e.product.profit)}` : ""}${e.baseline ? `；基线MSKU利润 ${money(e.baseline.product?.profit)}` : ""}`;
  }
  function history(key) {
    return `<details class="review-history"><summary>版本与保存时证据</summary>${state.records
      .filter((r) => r.record_key === key)
      .map(
        (r) =>
          `<article><b>v${r.revision} · ${esc(r.author)} · ${esc(r.created_at.replace("T", " "))}</b><p>${esc(evidenceText(r.evidence))}</p><p class="evidence">${esc(
            Object.entries(r.payload)
              .map(
                ([k, v]) =>
                  `${{ category: "分类", title: "措施", seller_sku: "MSKU", owner: "责任人", executed_on: "执行日期", review_on: "复盘日期", status: "状态", measure: "具体调整", result: "实际结果", next_step: "下一步", week: "周次", conclusion: "经营结果", effectiveness: "措施效果" }[k] || k}：${v}`,
              )
              .join("\n"),
          )}</p></article>`,
      )
      .join("")}</details>`;
  }
  function canEdit(r) {
    return (
      ctx.can_review ||
      state.records.find(
        (v) => v.record_key === r.record_key && v.revision === 1,
      )?.author_id === ctx.user_id
    );
  }
  function renderActions() {
    $("add-action").disabled = !(ctx?.can_write && state.recordsReady);
    $("actions").innerHTML =
      latest("action")
        .map((r) => {
          const p = r.payload;
          return `<article class="action"><span class="tag neutral">${esc(p.category)} · ${esc(p.status)}</span><h3>${esc(p.title)}</h3><small>${esc(p.owner)} · ${esc(p.seller_sku || "店铺级措施")} · 执行 ${p.executed_on} / 复盘 ${p.review_on}</small><dl><dt>具体调整</dt><dd>${esc(p.measure)}</dd><dt>实际结果</dt><dd>${esc(p.result || "待观察")}</dd><dt>下一步</dt><dd>${esc(p.next_step || "待补充")}</dd></dl><button type="button" data-edit="${esc(r.record_key)}" ${ctx.can_write && canEdit(r) && state.recordsReady ? "" : "disabled"}>补充结果</button>${history(r.record_key)}</article>`;
        })
        .join("") ||
      "<p>尚未记录措施。记录实际调整后，再用同区间数据核对效果。</p>";
  }
  const input = (
    label,
    name,
    value = "",
    type = "text",
    required = true,
    max = 100,
  ) =>
    `<label>${label}<input name="${name}" type="${type}" value="${esc(value)}" ${required ? "required" : ""} maxlength="${max}"></label>`;
  const area = (label, name, value = "", required = true, max = 2000) =>
    `<label class="wide">${label}<textarea name="${name}" ${required ? "required" : ""} maxlength="${max}">${esc(value)}</textarea></label>`;
  function actionForm(sku = "", record = null) {
    const p = record?.payload || {
      seller_sku: sku,
      owner: ctx.operator,
      executed_on: ctx.today,
      review_on: ctx.today,
    };
    const select = (label, name, values) =>
      `<label>${label}<select name="${name}">${values.map((v) => `<option ${p[name] === v ? "selected" : ""}>${v}</option>`).join("")}</select></label>`;
    showDialog(
      record ? "补充措施结果" : "记录经营改善措施",
      `<form id="record-form"><div class="form-grid">${input("措施名称", "title", p.title)}${select("分类", "category", ["广告", "定价", "产品结构", "支持事项"])}${input("责任人", "owner", p.owner)}${input("关联MSKU（店铺级可留空）", "seller_sku", p.seller_sku, "text", false, 200)}${input("执行 / 记录日期", "executed_on", p.executed_on, "date")}${input("计划复盘日期", "review_on", p.review_on, "date")}${select("状态", "status", ["待执行", "观察中", "有效", "无效", "待支持"])}${area("具体调整（含调整前后与预期）", "measure", p.measure)}${area("实际结果（判定有效 / 无效时必填）", "result", p.result, false)}${area("下一步 / 所需支持", "next_step", p.next_step, false)}</div><p>保存记录及当时的数据证据；此操作不会执行广告或调价。</p><p class="form-error" role="alert"></p><button type="submit">保存措施</button></form>`,
    );
    wireForm("actions", {
      record_key: record?.record_key || null,
      revision: record?.revision || 0,
    });
  }
  function wireForm(endpoint, extra) {
    const form = $("record-form");
    let requestId = newRequestId(),
      lastPayload = "";
    form.onsubmit = async (event) => {
      event.preventDefault();
      const button = form.querySelector("[type=submit]");
      button.disabled = true;
      const payload = { ...Object.fromEntries(new FormData(form)), ...extra };
      const signature = JSON.stringify(payload);
      if (lastPayload && signature !== lastPayload) requestId = newRequestId();
      lastPayload = signature;
      try {
        const row = await api(endpoint, { ...payload, request_id: requestId });
        state.records = [row, ...state.records.filter((r) => r.id !== row.id)];
        $("detail-dialog").close();
        renderActions();
        await renderReview();
      } catch (error) {
        form.querySelector(".form-error").textContent = error.message;
      } finally {
        button.disabled = false;
      }
    };
  }
  async function renderReview() {
    const token = ++reviewGeneration,
      week = state.week;
    $("weeks").innerHTML = Array.from(
      { length: 5 },
      (_, i) =>
        `<button type="button" data-week="${i + 1}" class="${i + 1 === week ? "selected" : ""}">第${i + 1}周<small>${dayAt(i * 7).slice(5)} — ${dayAt(Math.min(i * 7 + 6, 31)).slice(5)}</small></button>`,
    ).join("");
    $("review-body").innerHTML = "<p>正在读取本周数据…</p>";
    let r;
    try {
      r = await api(`report?window=week${week}`);
    } catch (error) {
      if (token === reviewGeneration)
        $("review-body").textContent = error.message;
      return;
    }
    if (token !== reviewGeneration) return;
    const record = latest("review").find((r) => r.record_key === `week${week}`),
      p = record?.payload;
    $("review-body").innerHTML =
      `<p>${range(r)} · 订单利润 ${money(r.summary?.profit)} · ${r.summary ? "日均 " + money(r.summary.profit / r.days) : "等待本周经营数据"}</p>${
        p
          ? `<div class="review-grid">${[
              ["经营结果", p.conclusion],
              ["措施效果", p.effectiveness],
              ["下一步", p.next_step],
            ]
              .map(
                ([k, v]) =>
                  `<div><b>${k}</b><p class="evidence">${esc(v)}</p></div>`,
              )
              .join("")}</div>${history(record.record_key)}`
          : "<p>本周尚无复盘记录。</p>"
      }<button id="edit-review" type="button" ${ctx.can_review && state.recordsReady && r.state === "available" ? "" : "disabled"}>${record ? "更新本周复盘" : "记录本周复盘"}</button><p>${ctx.can_review ? "保存时留存本周与累计利润快照；周未结束时会标注部分区间。" : "由演示人员018或管理员记录复盘。"}</p>`;
    $("edit-review").onclick = () => {
      showDialog(
        `第${week}周复盘`,
        `<form id="record-form">${area("目标进展与经营结果", "conclusion", p?.conclusion, true, 3000)}${area("调整措施与实际效果", "effectiveness", p?.effectiveness, true, 3000)}${area(week === 5 ? "目标完成、改善趋势、执行表现与后续安排" : "下一步与所需支持", "next_step", p?.next_step, true, 3000)}<p class="form-error" role="alert"></p><button type="submit">保存复盘</button></form>`,
      );
      wireForm("reviews", { week, revision: record?.revision || 0 });
    };
  }
  function drawChart() {
    if (!$("authorized-content").hidden && !chart)
      chart = echarts.init($("progress-chart"));
    if (!chart) return;
    const color = (k) => BI.color(k.replace("--bi-", ""));
    chart.setOption(
      {
        animation: false,
        textStyle: {
          fontSize: parseFloat(
            getComputedStyle(document.documentElement).getPropertyValue(
              "--text-base",
            ),
          ),
        },
        color: [color("--bi-profit"), color("--bi-ink-4")],
        tooltip: { trigger: "axis", valueFormatter: money },
        legend: {
          top: 0,
          data: ["累计订单利润", "目标参考线"],
          textStyle: { color: color("--bi-ink-3") },
        },
        grid: { left: 70, right: 20, top: 40, bottom: 30 },
        xAxis: {
          type: "category",
          data: Array.from({ length: 32 }, (_, i) => dayAt(i).slice(5)),
          axisLabel: { color: color("--bi-ink-3") },
          axisLine: { lineStyle: { color: color("--bi-line") } },
        },
        yAxis: {
          type: "value",
          axisLabel: { color: color("--bi-ink-3") },
          splitLine: { lineStyle: { color: color("--bi-line") } },
        },
        series: [
          {
            name: "累计订单利润",
            type: "line",
            connectNulls: false,
            symbolSize: 7,
            data: Array.from({ length: 32 }, (_, i) => {
              const value = state.points.get(dayAt(i)) ?? null;
              return dayAt(i) === state.reports.current?.end && value != null
                ? {
                    value,
                    label: {
                      show: true,
                      position: "top",
                      color: color("--bi-profit-ink"),
                      formatter: `${money(value)}${state.reports.current.includes_today ? "（暂计）" : ""}`,
                    },
                  }
                : value;
            }),
          },
          {
            name: "目标参考线",
            type: "line",
            symbol: "none",
            lineStyle: { type: "dashed" },
            data: Array.from({ length: 32 }, (_, i) => (i + 1) * 625),
          },
        ],
      },
      true,
    );
  }
  async function loadTrend() {
    const token = generation;
    $("load-trend").disabled = true;
    try {
      for (let i = 0; i < (state.reports.current?.days || 0); i++) {
        const day = dayAt(i);
        if (!state.points.has(day)) {
          const r = await api(
            `report?window=cumulative&day=${day}`,
            null,
            controller.signal,
          );
          if (token !== generation) return;
          state.points.set(day, r.summary?.profit ?? null);
        }
        text(
          "trend-state",
          `已读取 ${i + 1} / ${state.reports.current.days} 个累计点`,
        );
        drawChart();
      }
    } catch (error) {
      if (token === generation)
        text("trend-state", `逐日读取中断：${error.message}；可重试。`);
    } finally {
      if (token === generation) $("load-trend").disabled = false;
    }
  }
  async function refresh() {
    const token = ++generation;
    ++reviewGeneration;
    controller?.abort();
    controller = new AbortController();
    state.reports = {};
    state.errors = {};
    state.points.clear();
    state.recordsReady = false;
    state.records = [];
    $("refresh").disabled = true;
    $("authorized-content").hidden = true;
    $("detail-dialog").close();
    text("load-state", "正在核验访问权限并读取领星数据…");
    try {
      ctx = await api("context", null, controller.signal);
      if (token !== generation) return;
      $("authorized-content").hidden = false;
      renderProgress();
      renderMetrics();
      renderProducts();
      renderActions();
      text("records-state", "正在读取记录…");
      state.week = Math.max(
        1,
        Math.min(
          5,
          Math.floor(
            (Date.parse(ctx.today) - Date.parse(ctx.start)) / 86400000 / 7,
          ) + 1,
        ),
      );
      for (const window of ["current", "completed", "baseline", "recent"]) {
        try {
          state.reports[window] = await api(
            `report?window=${window}`,
            null,
            controller.signal,
          );
        } catch (error) {
          if (error.name === "AbortError") return;
          state.errors[window] = error.message;
        }
        if (token !== generation) return;
        if (window === "current")
          $("product-period").value = state.reports.current?.summary
            ? "current"
            : "baseline";
        notice();
        renderProgress();
        renderMetrics();
        renderProducts();
      }
      try {
        const r = await api("records", null, controller.signal);
        state.records = r.records;
        state.recordsReady = true;
        text("records-state", "记录保存于专项看板，历史版本保留。");
      } catch (error) {
        state.records = [];
        text("records-state", error.message);
      }
      if (token !== generation) return;
      renderActions();
      renderProducts();
      await renderReview();
    } catch (error) {
      if (token === generation) {
        $("authorized-content").hidden = true;
        text("load-state", error.message);
        $("load-state").classList.add("error");
      }
    } finally {
      if (token === generation) $("refresh").disabled = false;
    }
  }
  $("refresh").onclick = refresh;
  $("load-trend").onclick = loadTrend;
  window.addEventListener("message", (event) => {
    if (
      event.origin === location.origin &&
      event.source === parent &&
      event.data?.type === "a89-refresh"
    )
      refresh();
  });
  $("close-dialog").onclick = () => $("detail-dialog").close();
  $("definition").onclick = () =>
    showDialog(
      "数据口径与目标规则",
      "<ul><li>目标：2026年10月15日至11月15日，首尾计入，共32天，累计订单利润人民币20,000元。</li><li>仅使用领星订单利润接口的人民币返回值；利润已包含其归集费用，不再次扣广告费。</li><li>本期累计包含今天已返回的数据；当日未完整，近7日速度与期末趋势只使用截至昨天的完整经营日。费用可能回补，最终结果待结算核定。</li><li>基线：9月17日至10月14日，共28天。基线不会计入本期目标。</li><li>件均成交价＝销售额÷销量，并非每订单客单价。TACOS＝广告费÷销售额；ACOS＝广告费÷广告销售额。</li><li>未返回数据、字段缺失、分母非正时显示“—”；亏损保留负数。近7日须完全处于观察期内；期末推算＝完整日累计利润＋近7日日均×剩余天数（含今日），不重复计入今日暂计利润。</li><li>措施与复盘仅记录事实和证据，不自动认定广告或调价带来的因果效果。</li></ul>",
    );
  $("product-search").oninput = () => {
    state.page = 1;
    renderProducts();
  };
  $("product-period").onchange = () => {
    state.page = 1;
    renderProducts();
  };
  $("prev-page").onclick = () => {
    state.page--;
    renderProducts();
  };
  $("next-page").onclick = () => {
    state.page++;
    renderProducts();
  };
  $("add-action").onclick = () => actionForm();
  document.addEventListener("click", (event) => {
    const b = event.target.closest("button");
    if (!b || b.disabled) return;
    if (b.dataset.sort) {
      const current = productSort();
      state.sort = {
        key: b.dataset.sort,
        direction:
          current.key === b.dataset.sort && current.direction === "desc"
            ? "asc"
            : "desc",
      };
      state.page = 1;
      renderProducts();
    }
    if (b.dataset.filter || b.dataset.focus) {
      if (b.dataset.focus)
        $("product-period").value = state.reports.current?.summary
          ? "current"
          : "baseline";
      state.filter = b.dataset.filter || b.dataset.focus;
      state.sort = null;
      state.page = 1;
      renderProducts();
      if (b.dataset.focus) $("products").scrollIntoView({ block: "start" });
    }
    if (b.dataset.product) showProduct(b.dataset.product);
    if (b.dataset.action) actionForm(b.dataset.action);
    if (b.dataset.edit)
      actionForm(
        "",
        latest("action").find((r) => r.record_key === b.dataset.edit),
      );
    if (b.dataset.week) {
      state.week = Number(b.dataset.week);
      renderReview();
    }
  });
  const resize = new ResizeObserver(() => {
    chart?.resize();
    if (parent !== window)
      parent.postMessage(
        {
          type: "a89-height",
          height: Math.ceil(
            document.querySelector("main").getBoundingClientRect().height,
          ),
        },
        location.origin,
      );
  });
  resize.observe(document.querySelector("main"));
  // Embedded BI owns its light palette; inherit the portal's existing dark tokens.
  let portalRoot;
  try {
    if (top !== window) portalRoot = top.document.documentElement;
  } catch {
    /* standalone */
  }
  const syncTheme = () => {
    if (portalRoot) {
      const dark = portalRoot.classList.contains("dark"),
        css = getComputedStyle(portalRoot);
      const mapping = {
        bg: "surface-base",
        panel: "surface-panel",
        sunken: "surface-sunken",
        hover: "surface-inset",
        line: "line",
        "line-strong": "line-strong",
        ink: "ink-strong",
        "ink-2": "ink-body",
        "ink-3": "ink-muted",
        "ink-4": "ink-faint",
        profit: "bi-profit",
        "profit-ink": "bi-profit",
        "bad-ink": "danger-ink",
        "warn-ink": "warning-ink",
        "warn-soft": "warning-bg",
        "good-ink": "success-ink",
        "good-soft": "success-bg",
      };
      Object.entries(mapping).forEach(([bi, portal]) => {
        const value = css.getPropertyValue(`--${portal}`).trim();
        if (dark && value)
          document.documentElement.style.setProperty(`--bi-${bi}`, value);
        else document.documentElement.style.removeProperty(`--bi-${bi}`);
      });
      document.documentElement.style.colorScheme = dark ? "dark" : "light";
    }
    drawChart();
  };
  const theme = new MutationObserver(syncTheme);
  if (portalRoot)
    theme.observe(portalRoot, {
      attributes: true,
      attributeFilter: ["class", "data-theme"],
    });
  syncTheme();
  window.addEventListener("pagehide", () => {
    controller?.abort();
    resize.disconnect();
    theme.disconnect();
    chart?.dispose();
    chart = null;
  });
  refresh();
})();

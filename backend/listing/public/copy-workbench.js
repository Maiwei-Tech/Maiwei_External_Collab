"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const clone = value => JSON.parse(JSON.stringify(value));
  const labels = { title: "标题", highlights: "Item Highlights", bullets: "五点卖点", description: "产品描述", searchTerms: "后台搜索词" };
  const limits = { title: 75, highlights: 125, bullets: 255, description: 2000, searchTerms: 250 };
  const state = { sku: "", source: null, markets: [], detected: [], market: "", locale: "", revision: 0, draft: null, versions: [], runs: [], effective: null, dirty: false, busy: false, run: null, canWrite: false, seq: 0, validationSeq: 0 };
  let pollTimer, checkTimer;

  async function api(path, method = "GET", body) {
    let token;
    try { token = JSON.parse(decodeURIComponent(document.cookie.split("; ").find(c => c.startsWith("authorized-token="))?.split("=").slice(1).join("=") || "null"))?.accessToken; } catch { /* Main portal handles sign-in. */ }
    const response = await fetch(`/api/listing${path}`, { method, headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) }, ...(body ? { body: JSON.stringify(body) } : {}) });
    if (response.status === 401) throw new Error("登录已过期，请返回门户重新登录");
    const data = await response.json();
    if (!response.ok) {
      const detail = data.detail || data.error;
      if (detail?.issues) renderChecks(detail.issues);
      throw new Error(typeof detail === "string" ? detail : detail?.message || `请求失败 (${response.status})`);
    }
    return data;
  }
  function notice(message = "", error = false) { $("notice").hidden = !message; $("notice").textContent = message; $("notice").classList.toggle("error", error); }
  function markDirty() { state.dirty = true; $("reviewed").checked = false; updateStatus(); }
  function updateStatus() {
    $("saveState").textContent = state.busy ? "正在处理…" : state.dirty ? "有未保存修改" : state.draft ? state.revision ? `草稿已保存 · 修订 ${state.revision}` : "新草稿 · 尚未保存" : "未选择产品";
    $("summary").textContent = state.draft ? `${state.sku} · ${state.locale} · ${state.effective ? `当前生效 v${state.effective.version}` : "尚未采用本站点文案"}` : "";
    for (const id of ["save", "generate", "retry", "adopt", "addFact", "importLegacy", "refreshSource"]) $(id).disabled = state.busy || !state.canWrite || !state.draft;
    $("adopt").disabled ||= !$("reviewed").checked;
    $("retry").disabled ||= state.draft?.plans?.length !== 2;
    $("generate").disabled ||= state.run?.status === "running";
    $("retry").disabled ||= state.run?.status === "running";
    $("market").disabled = state.busy || !state.source;
    $("locale").disabled = state.busy || !state.market;
    for (const el of document.querySelectorAll("#workspace textarea")) el.readOnly = state.busy || !state.canWrite;
    for (const el of document.querySelectorAll("[data-status], [data-choose], [data-all], [data-version], [data-run], [data-remove-bullet], #notes")) el.disabled = state.busy || !state.canWrite;
  }
  async function perform(action) {
    if (state.busy) return;
    state.busy = true; updateStatus(); notice();
    try { await action(); } catch (error) { notice(error.message, true); }
    finally { state.busy = false; updateStatus(); }
  }
  function canLeave() { return !state.dirty || window.confirm("草稿有未保存修改，确认放弃这些修改并切换？"); }
  function key() { return { sku: state.sku, marketplaceId: state.market, locale: state.locale, revision: state.revision }; }
  function setTab(name) {
    for (const button of document.querySelectorAll("[data-tab]")) {
      const active = button.dataset.tab === name;
      button.toggleAttribute("aria-current", active); if (active) button.setAttribute("aria-current", "step");
      $(`tab-${button.dataset.tab}`).hidden = !active;
    }
    if (name === "final") validate();
  }
  function updateUrl() {
    const query = new URLSearchParams({ sku: state.sku });
    if (state.market) query.set("marketplaceId", state.market);
    if (state.locale) query.set("locale", state.locale);
    history.replaceState(null, "", `${location.pathname}?${query}`);
  }
  async function search() {
    const query = $("search").value.trim(); if (!query) return;
    $("queue").textContent = "正在查询…";
    try {
      const data = await api(`/products?search=${encodeURIComponent(query)}&pageSize=30`);
      const products = data.products || data.items || [];
      $("queue").innerHTML = products.length ? products.map(p => `<button class="cw-product" type="button" data-sku="${esc(p.sku)}" aria-current="${state.sku === p.sku}"><strong>${esc(p.sku)}</strong><span>${esc(p.productName || p.product_name || "未填写品名")}</span><span class="muted">${esc(p.developer || "")}</span></button>`).join("") : '<p class="muted">没有找到可访问的产品。</p>';
    } catch (error) { $("queue").textContent = error.message; }
  }
  async function loadSku(sku, initialMarket = "", initialLocale = "") {
    if (!canLeave()) return;
    const seq = ++state.seq; clearTimeout(pollTimer);
    state.dirty = false; state.draft = null; state.source = null; state.run = null; state.sku = sku; state.canWrite = false;
    $("workspace").hidden = true; $("empty").hidden = false; $("skuLabel").textContent = sku;
    const data = await api(`/copy-workbench/source?sku=${encodeURIComponent(sku)}`);
    if (seq !== state.seq) return;
    state.source = data.source; state.markets = data.markets; state.detected = data.detected; state.canWrite = data.canWrite;
    state.sku = data.source.canonicalSku || sku;
    $("skuLabel").textContent = state.sku;
    $("productName").textContent = data.source.facts.find(f => f.id === "name")?.value || sku;
    $("market").innerHTML = '<option value="">请选择站点</option>' + state.markets.map(m => `<option value="${esc(m.marketplaceId)}">${esc(m.name)} · ${esc(m.code)}</option>`).join("");
    const matched = initialMarket ? state.markets.some(m => m.marketplaceId === initialMarket) ? initialMarket : "" : data.detected.length === 1 ? data.detected[0] : "";
    $("siteHint").textContent = data.detected.length === 1 ? "已根据竞品链接识别站点，请核对后编写。" : data.detected.length > 1 ? "竞品链接涉及多个站点，请明确选择本次目标。" : "竞品链接未能明确识别站点，请手动选择。";
    if (!state.canWrite) notice("你可查看此产品，但没有修改文案的权限。");
    if (initialMarket && !matched) notice("入口指定的站点尚未接入文案工作台。请明确选择目标站点，原建 Listing 流程仍可使用。", true);
    state.market = matched; state.locale = ""; $("market").value = matched;
    renderLocales(initialLocale);
    if (state.market && state.locale) await loadDocument();
    updateUrl(); updateStatus();
  }
  function renderLocales(preferred = "") {
    const m = state.markets.find(m => m.marketplaceId === state.market);
    const locales = m?.locales || [];
    state.locale = locales.includes(preferred) ? preferred : locales.length === 1 ? locales[0] : "";
    $("locale").innerHTML = (locales.length === 1 ? "" : '<option value="">请选择语言</option>') + locales.map(l => `<option value="${esc(l)}">${esc(l)}</option>`).join("");
    $("locale").value = state.locale;
    $("siteHint").textContent = !state.market ? "请明确选择本次编写的目标站点。"
      : !state.detected.length ? "当前目标由你手动指定，竞品链接未能明确识别站点。"
      : !state.detected.includes(state.market) ? "当前目标与竞品链接的站点不同，以你在此选择的站点与语言为准。"
      : state.detected.length > 1 ? "竞品涉及多个站点，当前按你选择的目标站点编写。" : "已根据竞品链接识别站点，请核对后编写。";
  }
  async function loadDocument() {
    const seq = ++state.seq; clearTimeout(pollTimer); state.run = null;
    state.draft = null; state.dirty = false; $("workspace").hidden = true; $("empty").hidden = false;
    if (!state.market || !state.locale) { updateUrl(); return; }
    const query = new URLSearchParams({ sku: state.sku, marketplaceId: state.market, locale: state.locale });
    const data = await api(`/copy-workbench/document?${query}`);
    if (seq !== state.seq) return;
    state.revision = data.document?.revision || 0; state.versions = data.versions; state.runs = data.runs; state.effective = data.effective;
    state.draft = data.document?.draft || { sourceFingerprint: state.source.fingerprint, facts: clone(state.source.facts), notes: "", plans: [], final: { title: "", highlights: "", bullets: [], description: "", searchTerms: "" }, provenance: {}, runId: null };
    $("workspace").hidden = false; $("empty").hidden = true; $("reviewed").checked = false;
    renderAll(); setTab("facts"); updateUrl();
    const latest = state.runs[0];
    if (latest?.status === "running") { state.run = latest; showRun(latest); poll(latest.id, seq); }
    else if (latest) showRun(latest);
  }
  function renderAll() {
    $("notes").value = state.draft.notes;
    $("sourceChanged").hidden = state.draft.sourceFingerprint === state.source.fingerprint;
    renderFacts(); renderSources(); renderPlans(); renderFinal(); renderHistory();
    $("effective").textContent = state.effective ? `v${state.effective.version} · ${state.effective.locale}\n` + prettyCopy(state.effective.content) : "尚无本站点采用版本，建 Listing 沿用原文案库。";
    $("runStatus").hidden = true; $("unknowns").hidden = true; updateStatus();
  }
  function renderFacts() {
    $("facts").innerHTML = state.draft.facts.map((f, i) => `<div class="cw-fact"><label for="fact-${i}"><span><strong>${esc(f.label)}</strong><span class="cw-fact-source">${esc(f.source)}</span></span><textarea id="fact-${i}" data-fact="${i}" rows="2" ${!state.canWrite ? "readonly" : ""}>${esc(f.value)}</textarea></label><label>事实状态<select data-status="${i}" aria-label="${esc(f.label)}的事实状态" ${!state.canWrite ? "disabled" : ""}>${[["pending", "待核实"], ["confirmed", "已确认"], ["conflict", "存在冲突"], ["excluded", "不用于文案"]].map(([k, v]) => `<option value="${k}" ${f.status === k ? "selected" : ""}>${v}</option>`).join("")}</select></label></div>`).join("");
  }
  function renderSources() {
    const images = state.source.images.filter(url => /^https?:\/\//i.test(url));
    $("sourceMaterials").innerHTML = images.map((url, i) => `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer"><img src="${esc(url)}" alt="本品资料图 ${i + 1}" loading="lazy"></a>`).join("") +
      '<p class="muted">图片只确认可见细节；背景道具、重复视角不计入套装。包装数据不能作为产品尺寸。</p>' +
      `<pre>${esc(state.source.links || "未提供竞品链接")}</pre><p class="muted">竞品网页未自动抓取。人群与关键词推断不代表实时市场数据。</p>` +
      `<details><summary>寻源原始资料（须核对后才可作为事实）</summary><pre>${esc(JSON.stringify(state.source.sourcing, null, 2))}</pre></details>` +
      (state.source.mismatch ? '<p class="cw-notice">原始品名与产品档案疑似不一致，请重点核对资料是否属于本 SKU。</p>' : "");
  }
  function prettyCopy(c) { return Object.keys(labels).map(k => `${labels[k]}\n${Array.isArray(c[k]) ? c[k].join("\n") : c[k] || ""}`).join("\n\n"); }
  function fieldHtml(c, field, prefix, plan = null) {
    const values = field === "bullets" ? Array.from({ length: Math.max(5, c.bullets?.length || 0) }, (_, i) => c.bullets?.[i] || "") : [c[field] || ""];
    return `<div class="cw-field"><div class="cw-field-heading"><label for="${prefix}-${field}-0">${esc(labels[field])}</label>${plan === null ? "" : `<button type="button" data-choose="${plan}" data-field="${field}">选用此字段</button>`}</div>` +
      values.map((v, i) => `<textarea id="${prefix}-${field}-${i}" data-copy-field="${field}" data-copy-index="${i}" data-plan="${plan === null ? "final" : plan}" rows="${field === "description" ? 6 : field === "bullets" ? 3 : 2}" aria-label="${plan === null ? "最终稿" : plan === 0 ? "方案 A" : "方案 B"} ${esc(labels[field])}${field === "bullets" ? ` 第 ${i + 1} 条` : ""}" ${!state.canWrite ? "readonly" : ""}>${esc(v)}</textarea><p class="cw-counter" data-counter="${prefix}-${field}-${i}"></p>${field === "bullets" && i >= 5 ? `<button type="button" data-remove-bullet="${i}" data-owner="${plan === null ? "final" : plan}">移除第 ${i + 1} 条（保留恰好五条）</button>` : ""}`).join("") +
      `<p class="cw-field-source">${plan === null ? `字段来源：${esc(state.draft.provenance?.[field] || "未选用")}` : `事实依据：${esc((state.draft.plans[plan]?.evidence?.[field] || []).map(id => state.draft.facts.find(f => f.id === id)?.label || id).join("、") || "待人工核对")}`}</p></div>`;
  }
  function refreshCounters() {
    for (const el of document.querySelectorAll("[data-copy-field]")) {
      const field = el.dataset.copyField, value = el.value;
      const n = field === "searchTerms" ? new TextEncoder().encode(value).length : Array.from(value).length;
      const counter = document.querySelector(`[data-counter="${el.id}"]`);
      counter.textContent = `${n} / ${limits[field]} ${field === "searchTerms" ? "UTF-8 字节（建议 200 字符以内）" : "字符"}`;
      counter.classList.toggle("error", n > limits[field] || field === "bullets" && n < 10);
      el.setAttribute("aria-invalid", String(n > limits[field] || field === "bullets" && n < 10));
    }
  }
  function renderPlans() {
    const plans = state.draft.plans;
    $("plans").innerHTML = plans.length ? plans.map((p, i) => `<article class="panel"><div class="cw-plan-heading"><h2>方案 ${i ? "B" : "A"}</h2><button type="button" data-all="${i}" ${!state.canWrite ? "disabled" : ""}>整套选用</button></div><p>${esc(p.angle || "请核对方案角度")}</p>${Object.keys(labels).map(f => fieldHtml(p.copy, f, `plan${i}`, i)).join("")}</article>`).join("") : '<div class="panel"><p>尚未生成候选。先在“核对事实”中确认本品资料，再生成两套方案。</p></div>';
    refreshCounters(); updateStatus();
  }
  function renderFinal() { $("finalFields").innerHTML = Object.keys(labels).map(f => fieldHtml(state.draft.final, f, "final")).join(""); refreshCounters(); validate(); }
  function renderChecks(issues) {
    $("checks").innerHTML = issues.length ? issues.map(i => `<li>${i.severity === "error" ? "需修改" : "请核对"} · ${esc(labels[i.field] || "文案")}：${esc(i.message)}</li>`).join("") : '<li>长度与已接入的规则检查通过；仍需人工核对事实与语言。</li>';
  }
  function validate() {
    clearTimeout(checkTimer); const seq = ++state.validationSeq;
    if (!state.draft) return;
    checkTimer = setTimeout(async () => {
      try { const data = await api("/copy-workbench/validate", "POST", { copy: state.draft.final }); if (seq === state.validationSeq) renderChecks(data.issues); }
      catch (error) { if (seq === state.validationSeq) $("checks").textContent = `校验暂不可用：${error.message}`; }
    }, 300);
  }
  function choose(plan, field) {
    if (!state.canWrite) return;
    for (const f of field ? [field] : Object.keys(labels)) {
      state.draft.final[f] = clone(state.draft.plans[plan].copy[f]);
      state.draft.provenance[f] = `${plan ? "方案 B" : "方案 A"}${state.draft.runId ? ` · 生成记录 ${state.draft.runId}` : " · 人工草稿"}`;
    }
    markDirty(); renderFinal(); notice(field ? `已选用${labels[field]}，可在最终编辑稿继续修改。` : "已选用整套方案，请检查后采用。");
    if (!field) setTab("final");
  }
  async function save() {
    const data = await api("/copy-workbench/document", "PUT", { ...key(), draft: state.draft });
    state.revision = data.document.revision; state.dirty = false; updateStatus();
  }
  function showRun(run) {
    $("runStatus").hidden = false;
    $("runStatus").textContent = run.status === "running" ? "正在生成候选，可离开页面，返回后从生成记录继续查看。" : run.status === "completed" ? "候选已生成。只修改所选字段；未改动已生效文案。" : run.error || "生成失败，可重试。";
  }
  async function poll(id, seq) {
    try {
      const run = await api(`/copy-workbench/runs/${encodeURIComponent(id)}`);
      if (seq !== state.seq) return;
      state.run = run; showRun(run); updateStatus();
      if (run.status === "running") { pollTimer = setTimeout(() => poll(id, seq), 3500); return; }
      const index = state.runs.findIndex(r => r.id === id); if (index >= 0) state.runs[index] = run; else state.runs.unshift(run);
      renderHistory();
      if (run.result && run.revision === state.revision && !state.dirty) applyResult(run);
      else if (run.result) notice("生成期间草稿发生修改，结果已保留在“版本记录 → 生成记录”，未覆盖当前输入。");
    } catch (error) { if (seq === state.seq) { notice(`读取生成进度失败：${error.message}。可刷新页面恢复查看。`, true); } }
  }
  function applyResult(run) {
    if (run.result.sourceFingerprint !== state.draft.sourceFingerprint) { notice("生成结果对应旧资料，请重新核对后生成。", true); return; }
    const confirmed = state.draft.facts.filter(f => f.status === "confirmed" && f.value.trim()).map(({ id, label, value, source }) => ({ id, label, value, source }));
    if (JSON.stringify(run.result.confirmedFacts) !== JSON.stringify(confirmed)) { notice("已确认事实发生变化，请基于新事实重新生成候选。", true); return; }
    state.draft.plans = run.result.plans.map(p => ({ angle: p.angle || "", copy: p.copy, evidence: p.evidence || {} })); state.draft.runId = run.id;
    markDirty(); renderPlans();
    const issues = run.result.plans.flatMap((p, i) => (p.issues || []).map(x => `方案 ${i ? "B" : "A"}：${x.message}`));
    const unknowns = run.result.unknowns || [];
    $("unknowns").hidden = !issues.length && !unknowns.length;
    $("unknowns").innerHTML = '<h3>待核对与校验提示</h3><ul class="cw-issues">' + [...issues, ...unknowns].map(x => `<li>${esc(x)}</li>`).join("") + '</ul>';
  }
  async function generate(fields = []) {
    await save();
    const data = await api("/copy-workbench/generate", "POST", { ...key(), fields });
    state.revision = data.revision; state.run = data.run; showRun(data.run); setTab("compare"); poll(data.run.id, state.seq);
  }
  function renderHistory() {
    $("history").innerHTML = state.versions.length ? state.versions.map(v => `<details class="cw-version"><summary>v${v.number} · ${esc(v.createdAt.replace("T", " ").slice(0, 19))} · 采用人 ID ${esc(v.adoptedBy)}</summary><pre>${esc(prettyCopy(v.content))}</pre><p>字段来源：${esc(JSON.stringify(v.provenance.fields || {}))}</p><button type="button" data-version="${v.number}" ${!state.canWrite ? "disabled" : ""}>载入为新草稿</button></details>`).join("") : '<p class="muted">本站点尚无采用记录。</p>';
    $("runs").innerHTML = state.runs.length ? state.runs.map(r => `<div class="cw-version"><strong>${esc(({ running: "生成中", completed: "候选已生成", failed: "生成失败", interrupted: "生成中断" })[r.status] || r.status)}</strong> · ${esc(r.createdAt.replace("T", " ").slice(0, 19))}<p>${esc(r.error || "")}</p>${r.result ? `<button type="button" data-run="${esc(r.id)}">载入候选（不替换最终稿）</button>` : ""}</div>`).join("") : '<p class="muted">暂无生成记录。</p>';
  }

  $("searchForm").addEventListener("submit", e => { e.preventDefault(); search(); });
  $("queue").addEventListener("click", e => { const button = e.target.closest("[data-sku]"); if (button) perform(() => loadSku(button.dataset.sku)); });
  $("market").addEventListener("change", () => { if (!canLeave()) { $("market").value = state.market; return; } state.market = $("market").value; renderLocales(); perform(loadDocument); });
  $("locale").addEventListener("change", () => { if (!canLeave()) { $("locale").value = state.locale; return; } state.locale = $("locale").value; perform(loadDocument); });
  document.querySelectorAll("[data-tab]").forEach(button => button.addEventListener("click", () => setTab(button.dataset.tab)));
  $("facts").addEventListener("input", e => { if (!state.canWrite) return; if (e.target.dataset.fact !== undefined) { state.draft.facts[Number(e.target.dataset.fact)].value = e.target.value; state.draft.facts[Number(e.target.dataset.fact)].status = "pending"; $("facts").querySelector(`[data-status="${e.target.dataset.fact}"]`).value = "pending"; markDirty(); } });
  $("facts").addEventListener("change", e => { if (e.target.dataset.status !== undefined && state.canWrite) { state.draft.facts[Number(e.target.dataset.status)].status = e.target.value; markDirty(); } });
  $("addFact").addEventListener("click", () => { state.draft.facts.push({ id: `operator-${crypto.randomUUID()}`, label: "补充事实", source: "运营人工核对", value: "", status: "pending" }); renderFacts(); markDirty(); });
  $("notes").addEventListener("input", () => { state.draft.notes = $("notes").value; markDirty(); });
  $("refreshSource").addEventListener("click", () => perform(async () => {
    if (!window.confirm("重新载入会将现有事实改为待核实，请重新确认后再生成或采用。继续？")) return;
    const data = await api(`/copy-workbench/source?sku=${encodeURIComponent(state.sku)}`); state.source = data.source;
    const byId = new Map(state.draft.facts.filter(f => f.id.startsWith("operator-")).map(f => [f.id, { ...f, status: "pending" }]));
    for (const fact of state.source.facts) byId.set(fact.id, fact);
    state.draft.facts = [...byId.values()]; state.draft.sourceFingerprint = state.source.fingerprint;
    renderFacts(); renderSources(); $("sourceChanged").hidden = true; markDirty();
  }));
  for (const host of [$("plans"), $("finalFields")]) host.addEventListener("input", e => {
    if (!e.target.dataset.copyField || !state.canWrite) return;
    const field = e.target.dataset.copyField, plan = e.target.dataset.plan;
    const copy = plan === "final" ? state.draft.final : state.draft.plans[Number(plan)].copy;
    if (field === "bullets") { copy.bullets ||= []; copy.bullets[Number(e.target.dataset.copyIndex)] = e.target.value; } else copy[field] = e.target.value;
    if (plan === "final") state.draft.provenance[field] = "人工编辑";
    markDirty(); refreshCounters(); if (plan === "final") validate();
  });
  for (const host of [$("plans"), $("finalFields")]) host.addEventListener("click", e => {
    const button = e.target.closest("[data-remove-bullet]"); if (!button || !state.canWrite || state.busy) return;
    const owner = button.dataset.owner;
    const copy = owner === "final" ? state.draft.final : state.draft.plans[Number(owner)].copy;
    copy.bullets.splice(Number(button.dataset.removeBullet), 1);
    if (owner === "final") state.draft.provenance.bullets = "人工编辑";
    markDirty(); if (owner === "final") renderFinal(); else renderPlans();
  });
  $("plans").addEventListener("click", e => { const all = e.target.closest("[data-all]"), field = e.target.closest("[data-choose]"); if (all) choose(Number(all.dataset.all)); if (field) choose(Number(field.dataset.choose), field.dataset.field); });
  $("generate").addEventListener("click", () => perform(() => generate()));
  $("retry").addEventListener("click", () => perform(() => generate([$("retryField").value])));
  $("save").addEventListener("click", () => perform(async () => { await save(); notice("草稿已保存，已生效文案未改变。"); }));
  $("reviewed").addEventListener("change", updateStatus);
  $("adopt").addEventListener("click", () => perform(async () => {
    if (!$("reviewed").checked) return;
    await save();
    const data = await api("/copy-workbench/adopt", "POST", { ...key(), reviewed: true });
    state.effective = data.effective; state.revision = data.document.revision; state.dirty = false;
    $("effective").textContent = `v${data.version} · ${state.locale}\n` + prettyCopy(data.effective.content);
    $("reviewed").checked = false;
    notice(`已采用 v${data.version}。当前站点新建 Listing 会读取此版本；已打开的创建表单需重新选择来源 SKU，现有表单和线上 Listing 不会自动改写。`);
    const data2 = await api(`/copy-workbench/document?${new URLSearchParams({ sku: state.sku, marketplaceId: state.market, locale: state.locale })}`);
    state.versions = data2.versions; renderHistory();
  }));
  $("importLegacy").addEventListener("click", () => { if (!window.confirm("将旧版文案载入最终草稿？请重新确认它适用于当前站点和本品资料。")) return; state.draft.final = clone(state.source.legacyCopy); state.draft.provenance = Object.fromEntries(Object.keys(labels).map(f => [f, "旧文案人工复核"])); markDirty(); renderFinal(); });
  $("history").addEventListener("click", e => { const button = e.target.closest("[data-version]"); if (!button || !state.canWrite) return; state.draft.final = clone(state.versions.find(v => v.number === Number(button.dataset.version)).content); state.draft.provenance = Object.fromEntries(Object.keys(labels).map(f => [f, `历史版本 v${button.dataset.version}`])); markDirty(); renderFinal(); setTab("final"); });
  $("runs").addEventListener("click", e => { const button = e.target.closest("[data-run]"); if (!button || !state.canWrite) return; applyResult(state.runs.find(r => r.id === button.dataset.run)); setTab("compare"); });
  window.addEventListener("beforeunload", e => { if (state.dirty) { e.preventDefault(); e.returnValue = ""; } });
  const params = new URLSearchParams(location.search);
  if (params.get("sku")) { $("search").value = params.get("sku"); search(); perform(() => loadSku(params.get("sku"), params.get("marketplaceId") || "", params.get("locale") || "")); }
})();

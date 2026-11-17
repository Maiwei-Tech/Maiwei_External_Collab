"use strict";

const PROCUREMENT_FACT_ATTRS = new Set(["material", "fabric_type", "fabric_weight", "item_dimensions", "item_depth_width_height",
  "item_length_width_height", "item_length", "item_width", "item_height", "item_depth", "item_thickness",
  "item_package_dimensions", "item_package_weight", "item_weight", "manufacturer_minimum_age", "manufacturer_maximum_age"]);
let supplierFactsPanel = null;

function loadSupplierFacts(fetch = false) {
  if (!window.ListingSupplierFacts || !$("supplierFactsPanel") || state.liveEdit) return Promise.resolve();
  if (!supplierFactsPanel) supplierFactsPanel = window.ListingSupplierFacts.create({
    host: $("supplierFactsPanel"), request: api, notify: toast,
    getKey: () => state.currentSku && state.currentShop?.id && state.productType && state.schemaData && !state.liveEdit
      ? { sku: state.currentSku, shopId: Number(state.currentShop.id), marketplaceId: state.marketplaceId, productType: state.productType }
      : null,
    apply: (attributes, sources) => {
      let added = 0;
      for (const [name, values] of Object.entries(attributes)) {
        const prior = state.fieldSources?.[name];
        const untouchedSupplierValue = prior?.source === "supplier"
          && JSON.stringify(prior.value) === JSON.stringify(state.formData[name]);
        if (hasValue(state.formData[name]) && !untouchedSupplierValue) continue;
        const schema = state.schemaData?.schema?.properties?.[name];
        if (!schema) continue;
        const simpleValue = isAmazonAttributeArray(schema)
          && Object.keys(schema.items.properties).every(k => ["value", "marketplace_id", "language_tag"].includes(k));
        state.formData[name] = simpleValue
          ? (values.length === 1 ? values[0].value : values.map(v => v.value)) : values;
        recordFieldSource(name, "supplier", (sources[name] || []).some(s => s.source === "user_confirmed") ? "运营已确认采购资料" : "1688 精确规格资料");
        added++;
      }
      if (added) { renderSchemaForm(); scheduleDraftSave(); }
      return added;
    }
  });
  return supplierFactsPanel.load(fetch);
}

// ============================================================
// State
// ============================================================
const state = {
  shops: [],
  developers: [],
  me: null,
  productResults: [],
  currentMerch: null,
  currentShop: null,
  currentSku: null,
  sellerSku: "",
  currentProduct: null,
  currentFeishu: null,
  detailRequestGeneration: 0,
  competitor: null,
  // "从现有商品复制 / 关联现有 ASIN" 状态(同事 2026-05 新增):非空时 formDataToAttributes
  // 会带 merchant_suggested_asin 走 Amazon 的 merge-to-existing-ASIN 路径,而不是 create-new。
  copyExistingAsin: "",
  gtinExemptionRequest: null,
  variationParentSku: "",
  // Brands historically used by the currently-selected shop (loaded from
  // listing.seller_brand WHERE sid = currentShop.sid). Most-used first.
  shopBrands: [],
  productType: null,
  productTypeMeta: null,
  marketplaceId: null,
  locale: "zh_CN",
  schemaData: null,
  schemaLoadGeneration: 0,
  schemaLoading: false,
  formData: {},
  fieldIssues: {},
  fieldSources: {},
  suggestions: {},
  enumCustomModes: {},
  groupOrder: [],
  groupActive: null,
  activeField: null,
  stage: "pick",
  attrFilter: "required"
};

// Operators work in Chinese. Submission still uses the marketplace-native
// locale kept in state.locale; this display locale is only for schema labels,
// help text, examples, and enumNames.
const DISPLAY_LOCALE = "zh_CN";

const IMAGE_BED_HOST_RE = /^https?:\/\/([^/]+\.)?(superbed\.cc|imgdb\.cc|imgdb\.cn|imgdd\.cc|imgos\.cn|bcebos\.com)(\/|$)/i;

function isLocalProductImageUrl(value) {
  if (typeof value !== "string") return false;
  const raw = value.trim();
  if (!raw.startsWith("/static/product-images/") && !/^https?:\/\//i.test(raw)) return false;
  try {
    const url = new URL(raw, window.location.origin);
    const match = /^\/static\/product-images\/([a-f0-9]{2})\/([a-f0-9]{2})\/([a-f0-9]{64})\.(jpg|png|webp|gif)$/.exec(url.pathname);
    return url.origin === window.location.origin && !url.username && !url.password && !url.search && !url.hash
      && !!match && match[1] === match[3].slice(0, 2) && match[2] === match[3].slice(2, 4);
  } catch { return false; }
}

function isImageBedUrl(url) {
  return typeof url === "string" && (window.isCosProductImageUrl?.(url) || IMAGE_BED_HOST_RE.test(url.trim()) || isLocalProductImageUrl(url));
}

// ============================================================
// Helpers
// ============================================================
function displayImageUrl(url) {
  if (!url) return "";
  // 防御:fs.main_images 偶尔是 JSON-array-string '["https://..."]'(双层)
  if (typeof url === "string") {
    for (let i = 0; i < 3 && url && (url[0] === "[" || url[0] === "\""); i++) {
      try {
        const parsed = JSON.parse(url);
        if (Array.isArray(parsed) && parsed.length > 0) {
          const first = parsed[0];
          if (typeof first === "string") { url = first; continue; }
          if (first && typeof first === "object") {
            url = first.url || first.tmp_url || first.text || "";
            continue;
          }
        } else if (typeof parsed === "string") { url = parsed; continue; }
        break;
      } catch { break; }
    }
  }
  if (!url || typeof url !== "string") return "";
  try {
    const parsed = new URL(url, window.location.origin);
    if (isImageBedUrl(parsed.href)) return window.localProductImage?.(parsed.href) || parsed.href;
    // 亚马逊官方媒体域也允许「展示」(2026-07-02):线上 listing 编辑反填的现图就是
    // m.media-amazon.com / images-amazon.com,原先被图床白名单拦成空串 → 图片槽全空白。
    // 提交侧只接图床和受控本地原图；本地原图由服务端在提交时准备公网地址。
    if (/(media-amazon|images-amazon)\.com$/i.test(parsed.hostname)) return parsed.href;
    return "";
  } catch {}
  return "";
}

function $(id) { return document.getElementById(id); }
function isDomNode(value) {
  return value && typeof value === "object" &&
    typeof value.nodeType === "number" &&
    typeof value.nodeName === "string";
}

function structuredValueText(value) {
  if (value === null || value === undefined || value === false) return "";
  if (Array.isArray(value)) {
    return value.map(structuredValueText).filter(Boolean).join(" / ");
  }
  if (typeof value !== "object") return String(value);

  for (const key of ["value", "display_name", "color_name", "name", "type", "material", "classification", "media_location", "url", "link", "id"]) {
    if (Object.prototype.hasOwnProperty.call(value, key)) {
      const text = structuredValueText(value[key]);
      if (text) return text;
    }
  }

  const structuralKeys = new Set(["marketplace_id", "language_tag", "currency", "unit"]);
  const meaningful = Object.entries(value)
    .filter(([key, val]) => !structuralKeys.has(key) && val !== null && val !== undefined && val !== "");
  if (meaningful.length === 1) return structuredValueText(meaningful[0][1]);

  try { return JSON.stringify(value); } catch { return String(value); }
}

function appendElChild(node, child) {
  if (child === null || child === undefined || child === false) return;
  if (Array.isArray(child)) {
    child.forEach((item) => appendElChild(node, item));
    return;
  }
  if (isDomNode(child)) {
    node.appendChild(child);
    return;
  }
  node.appendChild(document.createTextNode(structuredValueText(child)));
}

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === "html") node.innerHTML = v;
    else if (k === "text") node.textContent = v;
    else node.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of [].concat(children)) appendElChild(node, c);
  return node;
}

function skelBox(width, height, extra = "") {
  const style = `width:${width};height:${height};`;
  return `<span class="skel-box${extra ? " " + extra : ""}" style="${style}"></span>`;
}

function setHtml(id, html) {
  const node = $(id);
  if (node) node.innerHTML = html;
}

function ptAiSkeleton() {
  const card = (a, b, c) => `
    <div class="pt-ai-skel-card">
      ${skelBox(a, "14px")}
      <div style="height:10px"></div>
      ${skelBox(b, "11px")}
      <div style="height:8px"></div>
      ${skelBox(c, "28px")}
    </div>`;
  return `<div class="pt-ai-skeleton">${card("46%", "86%", "34%")}${card("58%", "76%", "30%")}</div>`;
}

// PT 推荐骨架看门狗(2026-07-24):多路推荐(竞品/官方分类器/AI)并发让位时存在
// 「都各自 return、没人最终渲染」的竞态窗口 + AI 路径本身可能很慢 —— 骨架超时未被
// 真实内容替换就换成可操作提示,运营永远不会被卡死在转圈上。真实渲染后骨架消失,
// 看门狗自然空转,无需显式清除。
let _ptSkeletonTimer = null;
function armPtSkeletonWatchdog() {
  clearTimeout(_ptSkeletonTimer);
  _ptSkeletonTimer = setTimeout(() => {
    const wrap = $("ptAiRecommendList");
    if (!wrap || !wrap.querySelector(".pt-ai-skeleton")) return;
    wrap.innerHTML = "";
    wrap.appendChild(el("div", { class: "pt-ai-empty" },
      "推荐加载超时 — 点右上「↻ 重新推荐」重试;也可以直接用下方「亚马逊目录搜类目」“搜索”或“浏览”选类目,不影响建 listing"));
  }, 15000);
}

function ptBrowseSkeleton(rows = 6) {
  const row = `
    <div class="pt-browse-skel-row">
      ${skelBox("18px", "18px")}
      ${skelBox("68%", "12px")}
      ${skelBox("36px", "12px")}
    </div>`;
  return `<div class="pt-browse-list">${row.repeat(rows)}</div>`;
}

function formSchemaSkeleton() {
  const field = () => `
    <div class="form-skel-field">
      ${skelBox("42%", "11px")}
      <div style="height:10px"></div>
      ${skelBox("100%", "36px")}
    </div>`;
  return `<div class="form-skeleton dynamic-fields">${Array.from({ length: 10 }, field).join("")}</div>`;
}

function lookupSkeleton() {
  const section = () => `
    <div class="skeleton-card">
      ${skelBox("120px", "13px")}
      <div style="height:12px"></div>
      ${skelBox("100%", "12px")}
      <div style="height:8px"></div>
      ${skelBox("76%", "12px")}
    </div>`;
  return `<div class="lookup-skeleton">${section()}${section()}${section()}</div>`;
}

function renderContextCardSkeleton(sku = "") {
  const card = $("productContextCard");
  if (!card) return;
  card.style.display = "block";
  setHtml("badgeMysql", skelBox("58px", "16px"));
  setHtml("badgeFeishu", skelBox("52px", "16px"));
  const imgWrap = $("contextImage")?.parentElement;
  if (imgWrap) imgWrap.classList.add("is-loading");
  if ($("contextImage")) $("contextImage").style.display = "none";
  if ($("contextImageEmpty")) {
    $("contextImageEmpty").style.display = "flex";
    $("contextImageEmpty").innerHTML = skelBox("100%", "100%");
  }
  setHtml("contextSku", sku ? escapeHtmlText(sku) : skelBox("70%", "13px"));
  if ($("sellerSkuInput")) $("sellerSkuInput").value = sku || "";
  setHtml("contextSpu", skelBox("54%", "13px"));
  setHtml("contextProductName", skelBox("92%", "13px"));
  setHtml("contextCategory", skelBox("64%", "13px"));
  setHtml("contextCost", skelBox("42%", "13px"));
}

function sellerSkuForSubmit() {
  return String(state.sellerSku || state.currentSku || "").trim();
}

// ---- 从现有 ASIN 复制 / merge-to-existing 关联辅助(同事 2026-05 新增,port) ----
// 从 URL(如 amazon.de/dp/B0XXXX / amazon.com/gp/product/B0XXXX)或裸文本里抽 ASIN。
function normalizeAsinCandidate(value) {
  const text = String(value || "").trim().toUpperCase();
  if (!text) return "";
  const urlMatch = text.match(/\/(?:DP|GP\/PRODUCT)\/([A-Z0-9]{10})(?:[/?#]|$)/i);
  if (urlMatch) return urlMatch[1].toUpperCase();
  const asinMatch = text.match(/\b(B[0-9A-Z]{9})\b/i);
  return asinMatch ? asinMatch[1].toUpperCase() : "";
}

// 一个候选值里的**全部** ASIN,按出现顺序。
// ★ 主档 competitor_asin 存的是**逗号分隔的多个**(实测 'B0DEMOBF01,B0DEMO6723'),
//   而 normalizeAsinCandidate 只取第一个 —— 要做「第一个抓不到再试第二个」就得拿到全部。
//   两者共用同一套模式:链接优先(只认 /dp/ 与 /gp/product/),否则认裸 ASIN。
function extractAsinList(value) {
  const text = String(value || "").toUpperCase();
  if (!text) return [];
  const out = [];
  let m;
  const urlRe = /\/(?:DP|GP\/PRODUCT)\/([A-Z0-9]{10})(?:[/?#]|$)/gi;
  while ((m = urlRe.exec(text))) out.push(m[1].toUpperCase());
  if (out.length) return out;
  const asinRe = /\b(B[0-9A-Z]{9})\b/gi;
  while ((m = asinRe.exec(text))) out.push(m[1].toUpperCase());
  return out;
}

// 自动抓竞品时的候选 ASIN 队列:按优先级摊平、去重。
// 顺序沿用 referenceAsinForCurrentSku:手动选的 > 已抓的 > 文案库 competitorAsin > ref1/2/3。
function competitorAsinCandidates() {
  const fs = state.currentFeishu?.data || {};
  const raw = [
    state.copyExistingAsin, state.competitor?.asin,
    fs.competitorAsin, fs.amazonRef1, fs.amazonRef2, fs.amazonRef3
  ];
  const out = [];
  for (const v of raw) {
    for (const a of extractAsinList(v)) {
      if (!out.includes(a)) out.push(a);
    }
  }
  return out;
}

// 当前 SKU 已可用的"可关联现有 ASIN"候选:操作员手动选的 > 竞品抓取 > 飞书运营填写的参考。
function referenceAsinForCurrentSku() {
  const fs = state.currentFeishu?.data || {};
  const candidates = [
    state.copyExistingAsin,
    state.competitor?.asin,
    fs.competitorAsin,
    fs.amazonRef1,
    fs.amazonRef2,
    fs.amazonRef3
  ];
  for (const value of candidates) {
    const asin = normalizeAsinCandidate(value);
    if (asin) return asin;
  }
  return "";
}

// GTIN 长度合法性(EAN-8/UPC-12/EAN-13/GTIN-14)。
function isValidGtinValue(value) {
  const digits = String(value || "").replace(/[^\d]/g, "");
  return [8, 12, 13, 14].includes(digits.length);
}

function formHasValidExternalProductId() {
  const raw = state.formData?.externally_assigned_product_identifier;
  return Array.isArray(raw) && raw.some((item) => isValidGtinValue(item?.value || item));
}

function setSellerSku(value, options = {}) {
  const oldParentSku = currentVariationParentSku();
  const oldSubmitSku = sellerSkuForSubmit();
  const next = String(value || "").trim();
  state.sellerSku = next;
  for (const id of ["sellerSkuInput", "sellerSkuFormInput"]) {
    const input = $(id);
    if (input && input.value !== next) input.value = next;
  }

  const oldAutoParent = oldSubmitSku ? `${oldSubmitSku}-P` : "";
  if (
    options.resetParent
    || !state.variationParentSku
    || state.variationParentSku === oldSubmitSku
    || state.variationParentSku === oldAutoParent
  ) {
    state.variationParentSku = next;
  }
  if (typeof syncAutoChildSkus === "function") {
    const atoms = Object.keys(state.variationDimValues || {});
    syncAutoChildSkus(oldParentSku, currentVariationParentSku(), atoms);
  }
  refreshPtContext();
}

// 主站融合后:所有 /api/* 走 /api/listing/* 走主站 FastAPI(同事 Node 后端已废)
// 同源部署(/listing-app/* 跟主站同域),从主站 cookie `authorized-token` 拿 JWT
// 塞 Authorization Bearer 头 — 跟 pure-admin-thin 前端一致。
function _getMainPortalJwt() {
  try {
    const c = document.cookie.split('; ').find(x => x.startsWith('authorized-token='));
    if (!c) return null;
    const raw = decodeURIComponent(c.split('=').slice(1).join('='));
    return JSON.parse(raw)?.accessToken || null;
  } catch { return null; }
}

async function api(method, path, body) {
  const init = { method, headers: { "Content-Type": "application/json" } };
  const tk = _getMainPortalJwt();
  if (tk) init.headers["Authorization"] = `Bearer ${tk}`;
  if (body !== undefined) init.body = JSON.stringify(body);
  const res = await fetch(`/api/listing${path}`, init);
  const text = await res.text();
  let json;
  try { json = text ? JSON.parse(text) : {}; } catch { json = { raw: text }; }
  if (!res.ok) {
    if (res.status === 401) {
      // 主站 session 过期,跳回主站登录
      window.top.location.href = "/#/login";
      return;
    }
    const err = new Error(json.error || json.message || json.detail || res.statusText);
    err.statusCode = res.status; err.details = json;
    throw err;
  }
  return json;
}

function withTimeout(promise, ms, message) {
  let timer = null;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(message || "请求超时")), ms);
  });
  return Promise.race([promise, timeout]).finally(() => {
    if (timer) clearTimeout(timer);
  });
}

function toast(message, type = "info", ms = 3500) {
  const container = $("toastContainer");
  const node = el("div", { class: `toast ${type}` }, message);
  container.appendChild(node);
  setTimeout(() => { node.style.opacity = "0"; setTimeout(() => node.remove(), 200); }, ms);
}

function setButtonBusy(button, busy) {
  if (!button) return;
  button.classList.toggle("is-busy", !!busy);
  if (busy) button.setAttribute("aria-busy", "true");
  else button.removeAttribute("aria-busy");
}

function setupMotionHandlers() {
  document.addEventListener("pointermove", (e) => {
    const card = e.target?.closest?.(".pt-ai-card");
    if (!card) return;
    const rect = card.getBoundingClientRect();
    card.style.setProperty("--spot-x", `${e.clientX - rect.left}px`);
    card.style.setProperty("--spot-y", `${e.clientY - rect.top}px`);
  }, { passive: true });
}

function applyAiCardMotion() {
  requestAnimationFrame(() => {
    document.querySelectorAll("#ptAiRecommendList .pt-ai-card").forEach((card, idx) => {
      card.style.setProperty("--stagger-delay", `${idx * 58}ms`);
    });
  });
}

function localeForMarketplace(marketplaceId) {
  const map = {
    "A1F83G8C2ARO7P": "en_GB",
    "A28R8C7NBKEWEA": "en_IE",
    "A1PA6795UKMFR9": "de_DE",
    "ATVPDKIKX0DER": "en_US",
    "A13V1IB3VIYZZH": "fr_FR",
    "APJ6JRA9NG5V4": "it_IT",
    "A1RKKUPIHCS9HS": "es_ES",
    "A1805IZSGTT6HS": "nl_NL",
    "A2NODRKZP88ZB9": "sv_SE",
    "A1C3SOZRARQ6R3": "pl_PL",
    "A1AM78C64UM0Y8": "es_MX",
    "A2EUQ1WTGCTBG2": "en_CA",
    "A39IBJ37TRP1C6": "en_AU",
    "AMEN7PMS3EDWLA": "nl_BE"
  };
  return map[marketplaceId] || "en_US";
}

const MARKETPLACE_COUNTRY_BY_ID = {
  "A1F83G8C2ARO7P": "GB",
  "A28R8C7NBKEWEA": "IE",
  "A1PA6795UKMFR9": "DE",
  "ATVPDKIKX0DER": "US",
  "A13V1IB3VIYZZH": "FR",
  "APJ6JRA9NG5V4": "IT",
  "A1RKKUPIHCS9HS": "ES",
  "A1805IZSGTT6HS": "NL",
  "A2NODRKZP88ZB9": "SE",
  "A1C3SOZRARQ6R3": "PL",
  "A1AM78C64UM0Y8": "MX",
  "A2EUQ1WTGCTBG2": "CA",
  "A39IBJ37TRP1C6": "AU"
};

function normalizeCountryCode(value) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  const upper = raw.toUpperCase();
  const aliases = {
    UK: "GB",
    GB: "GB",
    ENGLAND: "GB",
    BRITAIN: "GB",
    "UNITED KINGDOM": "GB",
    英国: "GB",
    US: "US",
    USA: "US",
    "UNITED STATES": "US",
    美国: "US",
    AU: "AU",
    AUS: "AU",
    AUSTRALIA: "AU",
    澳大利亚: "AU",
    CA: "CA",
    CANADA: "CA",
    加拿大: "CA",
    DE: "DE",
    GERMANY: "DE",
    德国: "DE",
    FR: "FR",
    FRANCE: "FR",
    法国: "FR",
    IT: "IT",
    ITALY: "IT",
    意大利: "IT",
    ES: "ES",
    SPAIN: "ES",
    西班牙: "ES",
    MX: "MX",
    MEXICO: "MX",
    墨西哥: "MX"
  };
  if (aliases[upper]) return aliases[upper];
  if (aliases[raw]) return aliases[raw];
  return /^[A-Z]{2}$/.test(upper) ? upper : "";
}

function countryFromShopName(shopName) {
  const match = String(shopName || "").toUpperCase().match(/-([A-Z]{2})(?:\b|$)/);
  return normalizeCountryCode(match?.[1]);
}

function countryForCurrentShop() {
  const shop = state.currentShop || {};
  return MARKETPLACE_COUNTRY_BY_ID[state.marketplaceId || shop.marketplaceId]
    || normalizeCountryCode(shop.country)
    || normalizeCountryCode(shop.siteAbbreviation)
    || countryFromShopName(shop.shopName)
    || "GB";
}

function setStage(stage) {
  // ★ 离开表单/校验步之前先把草稿落一次 —— 「返回」正是运营丢数据的那一下,
  //   防抖定时器可能还没到点,这里必须同步存(saveDraftNow 而不是 scheduleDraftSave)。
  if ((state.stage === "form" || state.stage === "validate") && stage !== state.stage) {
    try { saveDraftNow(); } catch (e) { console.error("[draft] 离开时保存失败", e); }
  }
  if (stage === "pick" || stage === "pt") {
    invalidateSchemaSelection();
    if (supplierFactsPanel) supplierFactsPanel.reset();
  }
  state.stage = stage;
  for (const s of document.querySelectorAll(".stage")) s.hidden = true;
  const target = $("stage" + stage.charAt(0).toUpperCase() + stage.slice(1));
  if (target) target.hidden = false;
  for (const w of document.querySelectorAll(".wizard-step")) {
    w.classList.remove("is-active", "is-done");
  }
  const order = ["pick", "pt", "form", "validate"];
  const idx = order.indexOf(stage);
  document.querySelectorAll(".wizard-step").forEach((w, i) => {
    if (i < idx) w.classList.add("is-done");
    else if (i === idx) w.classList.add("is-active");
  });
  // 进到表单步 → 看看这个 (店铺, SKU) 有没有存过草稿。只提示,不自动灌。
  // 放在最后:此时 stageForm 已经 hidden=false,草稿条挂上去才看得见。
  if (stage === "form") {
    try { maybeOfferDraft(); } catch (e) { console.error("[draft] 提示草稿失败", e); }
  }
}

// ============================================================
// Init
// ============================================================
async function init() {
  wireGlobalHandlers();
  setupMotionHandlers();
  await loadShopsAndDevelopers();
  loadTrademarkBlocklist();  // 后台拉动态商标黑名单补充(不阻塞;拉不到就用静态种子)
  loadListingSuccessStats(); // 顶栏成功率徽章(不阻塞;拉不到就不显示)
  const sb = $("submitBtn"); if (sb) sb.disabled = true;
  setStage("pick");
  await consumeSkuParam();
}

// When navigated from products.html via index.html?sku=XXX, pre-fill the SKU search and
// auto-select if shop is already chosen. Clean the URL after consumption so a
// refresh doesn't re-trigger.
async function consumeSkuParam() {
  let params, urlSku, urlShopId;
  try {
    params = new URLSearchParams(location.search);
    urlSku = params.get("sku");
    urlShopId = Number(params.get("shopId"));
  } catch { return; }
  if (Number.isFinite(urlShopId) && urlShopId > 0) {
    const targetShop = state.shops.find((s) => Number(s.id) === urlShopId);
    if (targetShop) {
      const merchSel = $("merchSelect");
      if (merchSel && targetShop.merchandising) merchSel.value = targetShop.merchandising;
      if (targetShop.merchandising) selectMerch(targetShop.merchandising);
      selectShop(targetShop);
    }
  }
  // 线上编辑模式(store-listings 页跳来):live=1 → 拉线上 listing 反填表单,不走新建流程
  if ((params.get("live") === "1" || params.get("mode") === "edit") && urlSku) {
    const targetShop = state.shops.find((s) => Number(s.id) === urlShopId);
    if (!targetShop) {
      toast("未找到该店铺或无权访问", "error");
    } else if (!targetShop.hasAuth) {
      toast(`店铺「${targetShop.shopName}」未授权 SP-API,无法编辑线上 listing`, "warning", 6000);
    } else {
      try { await enterLiveEditMode(urlSku, targetShop); }
      catch (e) { console.error("[live-edit]", e); toast("进入线上编辑失败:" + (e.message || e), "error"); }
      finally { try { history.replaceState({}, "", location.pathname); } catch {} }
    }
    return;
  }
  if (!urlSku) return;
  const input = $("skuSearch");
  if (input) input.value = urlSku;
  try {
    await searchSkus(urlSku);
    const exact = (state.productResults || []).find((p) => (p.sku || p.SKU) === urlSku);
    if (exact && state.currentShop) {
      await selectSku(exact.sku || exact.SKU);
    } else if (!state.currentShop) {
      toast("请先选择店铺,然后点搜索", "info");
    }
  } catch (e) {
    console.error("[sku-param]", e);
  } finally {
    try { history.replaceState({}, "", location.pathname); } catch {}
  }
}

// ============================================================
// 线上 Listing 编辑模式(2026-07-01)
//   从「店铺在线 Listing」页点某行 → index.html?sku=<seller_sku>&shopId=<id>&live=1
//   拉线上 attributes 反填 schema 表单 → 改 → 增量 PATCH 推回(/listing-edit)
//   全程 state.liveEdit 守卫,不影响新建 listing 流程。
// ============================================================
async function enterLiveEditMode(sellerSku, shop) {
  state.liveEdit = { sku: sellerSku, shopId: shop.id, base: null };
  state.currentSku = sellerSku;
  setSellerSku(sellerSku, { resetParent: true });
  renderContextCardSkeleton(sellerSku);
  toast(`正在拉取线上 listing:${sellerSku} …`, "info");
  const detail = await api(
    "GET",
    `/listing-detail?sku=${encodeURIComponent(sellerSku)}&shopId=${encodeURIComponent(shop.id)}` +
      `&includedData=summaries,issues,attributes,offers,fulfillmentAvailability`
  );
  const amazon = detail.amazon || {};
  const summaries = amazon.summaries || [];
  const pt = (summaries[0] || {}).productType;
  const liveAttrs = amazon.attributes || {};
  if (!pt) {
    toast(`线上未找到 ${sellerSku} 的 listing(无 productType),无法编辑`, "error", 6000);
    return;
  }
  state.liveEdit.base = liveAttrs;
  state.liveEdit.asin = (summaries[0] || {}).asin || "";
  renderLiveEditContext(sellerSku, shop, amazon);
  await loadSchemaForLiveEdit(pt, liveAttrs);
  // 自动关联内部 SKU(2026-07-24):在线 listing 的来源是店铺 Seller SKU,对不上内部
  // SKU → 商品资料/文案库/候选图库全空,「先建空壳、后补文案图片」没东西可引。
  // 用领星镜像 seller_sku→local_sku 反查后自动带出;查不到时运营可在横幅里手动关联。
  try {
    const map = await api(
      "GET",
      `/store-listing-local-sku?sellerSku=${encodeURIComponent(sellerSku)}&shopId=${encodeURIComponent(shop.id)}`
    );
    if (map && map.localSku) {
      const bound = await bindLiveSourceSku(map.localSku);
      if (bound) toast(`已自动关联内部 SKU ${map.localSku} — 可用「一键补全文案+图片」`, "success", 6000);
    }
  } catch (e) {
    console.warn("[live-edit] 内部 SKU 自动关联失败:", e?.message || e);
  }
}

// 编辑模式:把内部 SKU 的商品资料/文案库/美工图绑进当前会话(不动 liveEdit 状态本身),
// 让左侧商品信息卡、候选图库、一键补全都有数据可用。
async function bindLiveSourceSku(localSku) {
  const sku = String(localSku || "").trim();
  if (!sku || !state.liveEdit) return false;
  const requestId = ++state.detailRequestGeneration;
  const liveEdit = state.liveEdit, marketplaceId = state.marketplaceId, locale = state.locale;
  try {
    const detail = await api("GET", `/product-detail?sku=${encodeURIComponent(sku)}${state.marketplaceId ? `&marketplaceId=${encodeURIComponent(state.marketplaceId)}&locale=${encodeURIComponent(state.locale)}` : ""}`);
    if (requestId !== state.detailRequestGeneration || state.liveEdit !== liveEdit || state.marketplaceId !== marketplaceId || state.locale !== locale) return false;
    state.liveEdit.sourceSku = sku;
    state.currentDetail = detail;
    state.currentProduct = detail.sources?.mysql?.data || detail.product || detail.mysql || null;
    state.currentFeishu = detail.sources?.feishu || detail.feishu || null;
    renderContextCard(detail);
    applyLiveEditUiMode();                    // 刷新横幅(显示已关联 + 解锁补全按钮)
    if (state.schemaData) renderSchemaForm(); // 候选图库立即可见
    return true;
  } catch (e) {
    if (requestId !== state.detailRequestGeneration || state.liveEdit !== liveEdit) return false;
    toast(`关联内部 SKU ${sku} 失败:${e.message}`, "error");
    return false;
  }
}

// 「一键补全文案+图片」(2026-07-24,仅编辑模式):
//   文案:标题/五点/描述/搜索词 —— 只补「线上为空」的字段,已有值绝不覆盖
//   (要重写已有文案请先手动清空该字段);来源与新建流程 initFormDataFromContext 同源(文案库)。
//   图片:空图槽按序补候选图(商品图+美工图),已占用的槽和已用过的图都不动。
//   补完只写进表单,由运营检查后点「保存修改」→ 增量 PATCH 推回 Amazon。
function fillLiveListingFromLibrary() {
  if (!state.liveEdit) return;
  if (!state.liveEdit.sourceSku) {
    toast("请先关联内部 SKU(用于取文案库与图片)", "warning");
    return;
  }
  const fs = state.currentFeishu?.data || {};
  const parsedCopy = state.currentFeishu?.parsedCopy || null;
  const filledFields = [];
  const fillIf = (name, value) => {
    if (state.formData[name] !== undefined || !hasValue(value)) return;
    setIfEmpty(name, value);
    if (state.formData[name] !== undefined) {
      filledFields.push(name);
      recordFieldSource(name, "library", "文案库一键补全");
    }
  };
  fillIf("item_name", fs.finalTitle || fs.aiTitle || parsedCopy?.seoTitle);
  fillIf("product_description", fs.finalDescription || parsedCopy?.description);
  fillIf("generic_keyword", fs.finalKeywords || fs.searchTerms || parsedCopy?.searchTerms || parsedCopy?.seoKeywords);
  const bullets = Array.isArray(parsedCopy?.bullets) && parsedCopy.bullets.length
    ? parsedCopy.bullets
    : splitTextList(fs.finalBullets);
  if (bullets.length) fillIf("bullet_point", bullets.slice(0, 5));

  const slots = getImageSlots();
  const used = new Set(slots.filter(Boolean));
  // 只补美工出图(2026-07-24 运营定):商品图/附图留在候选图库手动选,不自动占槽
  const candidates = artworkOnlyImages().filter((u) => !used.has(u));
  let imgFilled = 0;
  for (let i = 0; i < slots.length; i++) {
    if (slots[i]) continue;
    const next = candidates.shift();
    if (!next) break;
    slots[i] = next;
    imgFilled++;
  }
  if (imgFilled > 0) setImageSlots(slots);

  if (filledFields.length === 0 && imgFilled === 0) {
    toast("没有可补的空字段/空图槽(已填内容不会被覆盖;想重写请先清空对应字段)", "info", 7000);
    return;
  }
  refreshConditionalRequired();
  renderSchemaForm();
  toast(
    `已补全 ${filledFields.length} 个文案字段、${imgFilled} 张图片 — 请检查后点「保存修改」推回 Amazon`,
    "success", 9000
  );
}

// 编辑模式:收起"新建专用"控件(更换类目 / AI生成 / 从现有复制 / GTIN豁免预警 /
// 第一二步向导),做成干净的"只编辑",并加一条说明:类目已锁、保存=增量PATCH不重建。
function applyLiveEditUiMode() {
  const hide = (sel) => document.querySelectorAll(sel).forEach((n) => { if (n) n.style.display = "none"; });
  hide("#changePtBtn");
  hide(".ai-banner");
  hide("#copyFromExistingLink");
  hide("#gtinPreWarn");
  hide('.wizard-step[data-stage="pick"]');
  hide('.wizard-step[data-stage="pt"]');
  let banner = document.getElementById("liveEditBanner");
  if (!banner) {
    banner = document.createElement("div");
    banner.id = "liveEditBanner";
    banner.style.cssText =
      "margin:0 0 14px;padding:11px 14px;border-radius:8px;font-size:13px;line-height:1.6;" +
      "background:#eaf5ff;border:1px solid #b6dcff;color:#0b5cad;";
    const body = document.getElementById("formBody");
    if (body && body.parentElement) body.parentElement.insertBefore(banner, body);
  }
  banner.style.display = "block";
  const sku = (state.liveEdit && state.liveEdit.sku) || state.currentSku || "";
  const asin = (state.liveEdit && state.liveEdit.asin) || "";
  const srcSku = (state.liveEdit && state.liveEdit.sourceSku) || "";
  banner.innerHTML =
    `✏️ <b>编辑现有 listing</b>(${escapeHtmlText(sku)}${asin ? " · ASIN " + escapeHtmlText(asin) : ""})` +
    ` —— 类目已锁定为 <b>${escapeHtmlText(state.productType || "")}</b>,无需重选。` +
    `保存时<b>只把你改动过的字段</b>以增量方式(PATCH)推回 Amazon,<b>不会重建 listing</b>、不动未改字段。` +
    // 先建空壳、后补文案图片(2026-07-24):关联内部 SKU 带出文案库/美工图 → 一键补全空字段/空图槽
    `<div style="margin-top:9px;display:flex;gap:8px;align-items:center;flex-wrap:wrap;">` +
      `<span>${srcSku
        ? `🔗 已关联内部 SKU <b>${escapeHtmlText(srcSku)}</b>(商品资料/文案库/美工图已带出)`
        : `🔗 未关联内部 SKU — 输入本地 SKU 带出文案库与图片:`}</span>` +
      `<input id="liveBindSkuInput" placeholder="内部 SKU,如 PHM26O0155" value="${escapeHtmlText(srcSku)}"` +
        ` style="padding:4px 8px;border:1px solid #b6dcff;border-radius:6px;font-size:12px;width:170px;">` +
      `<button id="liveBindSkuBtn" type="button" style="padding:4px 10px;border:1px solid #b6dcff;` +
        `border-radius:6px;background:#fff;color:#0b5cad;font-size:12px;cursor:pointer;">关联</button>` +
      `<button id="liveAutofillBtn" type="button" ${srcSku ? "" : "disabled"} style="padding:4px 12px;border:none;` +
        `border-radius:6px;background:${srcSku ? "#0b5cad" : "#9db9d3"};color:#fff;font-size:12px;` +
        `cursor:${srcSku ? "pointer" : "not-allowed"};">⚡ 一键补全文案+图片</button>` +
    `</div>`;
  const bindBtn = document.getElementById("liveBindSkuBtn");
  if (bindBtn) bindBtn.onclick = async () => {
    const v = String(document.getElementById("liveBindSkuInput")?.value || "").trim();
    if (!v) { toast("请输入内部 SKU", "warning"); return; }
    if (await bindLiveSourceSku(v)) toast(`已关联内部 SKU ${v}`, "success");
  };
  const fillBtn = document.getElementById("liveAutofillBtn");
  if (fillBtn) fillBtn.onclick = () => fillLiveListingFromLibrary();
}

function clearLiveEditUiMode() {
  const show = (sel) => document.querySelectorAll(sel).forEach((n) => { if (n) n.style.display = ""; });
  show("#changePtBtn");
  show(".ai-banner");
  show("#copyFromExistingLink");
  show('.wizard-step[data-stage="pick"]');
  show('.wizard-step[data-stage="pt"]');
  const banner = document.getElementById("liveEditBanner");
  if (banner) banner.style.display = "none";
}

async function loadSchemaForLiveEdit(pt, liveAttrs) {
  invalidateSchemaSelection();
  state.productType = pt;
  state.productTypeMeta = { name: pt, displayName: pt };
  state.groupActive = null;
  state.groupOrder = [];
  state.fieldIssues = {};
  state.attrFilter = "all"; // 编辑现有 listing:默认显示所有字段,便于看到线上已填内容
  document.querySelectorAll('input[name="attrFilter"]').forEach((radio) => {
    radio.checked = radio.value === state.attrFilter;
  });
  if ($("formPtName")) $("formPtName").textContent = pt;
  if ($("formPtMeta")) $("formPtMeta").textContent = pt;
  setStage("form");
  $("formBody").innerHTML = formSchemaSkeleton();
  try {
    const prefetch = _schemaPrefetchCache.get(schemaPrefetchKey(pt));
    const data = await (prefetch || api("GET", listingSchemaPath(pt)));
    state.schemaData = data;
    const allProps = (data.schema && data.schema.properties) || {};
    const hydrated = {};
    for (const [k, v] of Object.entries(liveAttrs || {})) {
      if (allProps[k]) hydrated[k] = v; // 只保留 schema 内字段,避免脏 key 干扰保存 diff
    }
    state.formData = hydrated;
    refreshConditionalRequired();
    renderSchemaForm();
    // 基线快照:用与保存时同一个序列化器(含所有 submit-time 改写)产出「改写后基线」。
    // 保存时 base 与 edited 都过同一改写器,未改字段两边改写结果一致 → diff 抵消,
    // 只有用户真正编辑过的字段才会被判为改动。这是防止"改标题连带覆盖描述/关键词"的根治。
    try {
      state.liveEdit.baseAttrs = JSON.parse(JSON.stringify(formDataToAttributes()));
    } catch (_) {
      state.liveEdit.baseAttrs = {};
    }
    // 编辑模式:放行"真实提交"按钮(改名为推回),下一步跳过新建必填闸门
    const submitBtn = $("runSubmitBtn");
    if (submitBtn) { submitBtn.disabled = false; submitBtn.textContent = "💾 保存修改并推回 Amazon"; }
    if ($("nextStepBtn")) $("nextStepBtn").textContent = "保存修改 →";
    applyLiveEditUiMode(); // 收起新建专用控件 + 顶部编辑说明条
    toast(`线上 listing 已载入(${Object.keys(hydrated).length} 个字段),编辑后保存即增量推回`, "success", 5000);
  } catch (e) {
    toast("加载 schema 失败:" + (e.message || e), "error");
    $("formBody").innerHTML = `<div class="stage-empty"><h3>加载失败</h3><p>${escapeHtmlText(e.message || String(e))}</p></div>`;
  }
}

function renderLiveEditContext(sellerSku, shop, amazon) {
  const s = (amazon.summaries || [])[0] || {};
  const card = $("productContextCard");
  if (card) card.style.display = "block";
  const imgWrap = $("contextImage") ? $("contextImage").parentElement : null;
  if (imgWrap) imgWrap.classList.remove("is-loading");
  const imgUrl = (s.mainImage && s.mainImage.link) || "";
  if (imgUrl && $("contextImage")) {
    $("contextImage").src = imgUrl;
    $("contextImage").style.display = "block";
    if ($("contextImageEmpty")) $("contextImageEmpty").style.display = "none";
  } else {
    if ($("contextImage")) $("contextImage").style.display = "none";
    if ($("contextImageEmpty")) { $("contextImageEmpty").style.display = "flex"; $("contextImageEmpty").textContent = "无图片"; }
  }
  const statusText = Array.isArray(s.status) ? s.status.join(", ") : (s.status || "");
  setHtml("contextSku", escapeHtmlText(sellerSku));
  setHtml("contextProductName", escapeHtmlText(s.itemName || "(线上无标题)"));
  setHtml("contextCategory", escapeHtmlText(s.productType || ""));
  setHtml("contextSpu", escapeHtmlText(s.asin ? "ASIN " + s.asin : ""));
  setHtml("contextCost", escapeHtmlText(statusText));
  setHtml("badgeMysql", `<span class="badge badge-shop">${escapeHtmlText(shop.shopName || "")}</span>`);
  setHtml("badgeFeishu", `<span class="badge">${escapeHtmlText(statusText || "线上")}</span>`);
}

// 线上编辑保存:formData → attributes,POST /listing-edit(服务端拉线上做 base、diff、增量 PATCH)
async function saveLiveEdit() {
  if (!state.liveEdit) return null;
  const submitSku = String(state.sellerSku || state.currentSku || state.liveEdit.sku || "").trim();
  if (!submitSku || !state.productType || !state.marketplaceId) {
    toast("缺少 SKU / Product Type / 站点,无法保存", "warning");
    return null;
  }
  const status = $("validateStatus");
  const btn = $("runSubmitBtn");
  if (status) status.textContent = "正在计算改动并推回 Amazon…";
  setButtonBusy(btn, true);
  try {
    // 本地业务规则 lint(标题长度/违禁词等),ERROR 级先拦(与新建提交同口径)
    // ★ 这里**故意不**调 preloadImageDimensionsForLint:主图尺寸闸只管新建。在线编辑
    // 常常只改标题/关键词,不该被这条 listing 历史遗留的小主图卡住不让保存。
    // 尺寸缓存没预热 → IMAGE_DIM_CACHE 读不到 → 主图规则自动跳过(见规则里的 if 判断)。
    sanitizeBannedPhrasesInFormData();
    const businessIssues = lintListingBusinessRules();
    const blocking = businessIssues.filter((i) => i.severity === "ERROR");
    if (blocking.length > 0) {
      state.fieldIssues = businessIssuesToFieldMap(businessIssues);
      setStage("validate");
      renderValidateResult({ ok: false, mode: "PATCH", issues: businessIssues, fieldIssues: state.fieldIssues });
      if (status) status.textContent = `✗ 业务规则 ${blocking.length} 项不通过(未推送)`;
      if (state.schemaData) renderSchemaForm();
      return null;
    }
    // 只推「真正变化的字段」:base 与 edited 都过同一序列化器,未改字段(含被改写器动过的)
    // 两边一致 → 不推;这样绝不会用改写版覆盖用户没碰过的线上字段。
    const editedAttrs = formDataToAttributes();
    const baseAttrs = (state.liveEdit && state.liveEdit.baseAttrs) || {};
    const dirty = {};
    const keys = new Set([...Object.keys(baseAttrs), ...Object.keys(editedAttrs)]);
    for (const k of keys) {
      const a = JSON.stringify(baseAttrs[k] === undefined ? null : baseAttrs[k]);
      const b = JSON.stringify(editedAttrs[k] === undefined ? null : editedAttrs[k]);
      if (a === b) continue;                                            // 未变 → 不推
      dirty[k] = (editedAttrs[k] !== undefined) ? editedAttrs[k] : [];  // 清空 → [] 让服务端 delete
    }
    if (Object.keys(dirty).length === 0) {
      setStage("validate");
      if (status) status.textContent = "○ 没有检测到改动,未推送 Amazon";
      toast("没有检测到改动", "info");
      renderValidateResult({ ok: true, mode: "PATCH", issues: [], fieldIssues: {} });
      return { status: "NO_CHANGE", patchCount: 0 };
    }
    const payload = {
      sku: submitSku,
      shopId: state.liveEdit.shopId,
      marketplaceId: state.marketplaceId,
      productType: state.productType,
      attributes: dirty
    };
    const res = await api("POST", "/listing-edit", payload);
    setStage("validate");
    if (res.status === "NO_CHANGE") {
      if (status) status.textContent = "○ 没有检测到改动,未推送 Amazon";
      toast("没有检测到改动", "info");
      renderValidateResult({ ok: true, mode: "PATCH", issues: [], fieldIssues: {} });
      return res;
    }
    const ok = !!res.ok;
    state.fieldIssues = {};
    renderValidateResult({ ok, mode: "PATCH", issues: res.issues || [], fieldIssues: {} });
    if (ok) {
      if (status) status.textContent = `✓ 已推回:改动 ${res.patchCount} 个字段(${res.status})`;
      toast(`已推回 Amazon:改动 ${res.patchCount} 个字段`, "success");
    } else {
      if (status) status.textContent = `✗ 推回返回 ${res.status},${(res.issues || []).length} 条问题`;
      toast("推回有问题,见下方明细", "warning");
    }
    return res;
  } catch (e) {
    if (status) status.textContent = "推回失败:" + (e.message || e);
    toast("推回失败:" + (e.message || e), "error");
    return null;
  } finally {
    setButtonBusy(btn, false);
  }
}

async function loadShopsAndDevelopers() {
  try {
    const [shopsRes, devRes] = await Promise.all([
      api("GET", "/shops"),
      api("GET", "/developers").catch(() => ({ developers: [] }))
    ]);
    const allShops = shopsRes.shops || shopsRes.items || [];
    // 未授权 SP-API 的店铺不再隐藏:保留在列表里,渲染时置灰、不可选(点选提示联系管理员)
    state.shops = allShops;
    // 后端 /developers 返回 {items:[...]}(NamesOut);早期写成 devRes.developers 永远空 → 开发人下拉拿不到数据。
    state.developers = devRes.developers || devRes.items || [];
    state.me = shopsRes.me || null;
    const authedCount = state.shops.filter((s) => s.hasAuth).length;
    if (state.shops.length === 0) {
      toast("未找到你可见的店铺,请联系管理员分配", "warning", 6000);
    } else if (authedCount === 0) {
      toast(`你名下 ${state.shops.length} 个店铺均未授权 SP-API,如需使用请联系管理员授权`, "warning", 6000);
    }
    renderMerchSelect();
  } catch (error) {
    toast("加载店铺失败:" + error.message, "error");
  }
}

function renderMerchSelect() {
  const merchSet = new Set();
  for (const s of state.shops) if (s.merchandising) merchSet.add(s.merchandising);
  const sel = $("merchSelect");
  sel.innerHTML = "";
  const placeholder = el("option", { value: "" }, "选择运营...");
  sel.appendChild(placeholder);
  // Sort merch with auth-having shops first
  const merchList = [...merchSet].sort((a, b) => {
    const aAuth = state.shops.some((s) => s.merchandising === a && s.hasAuth) ? 1 : 0;
    const bAuth = state.shops.some((s) => s.merchandising === b && s.hasAuth) ? 1 : 0;
    if (aAuth !== bAuth) return bAuth - aAuth;
    return a.localeCompare(b);
  });
  for (const m of merchList) {
    const hasAuth = state.shops.some((s) => s.merchandising === m && s.hasAuth);
    sel.appendChild(el("option", { value: m }, `${m}${hasAuth ? " ✓" : ""}`));
  }
  const saved = localStorage.getItem("listing.merch");
  if (saved && merchList.includes(saved)) sel.value = saved;
  // 非管理员且当前未选中 → 自动选中本人(admin / 已有有效 localStorage 在此之前已短路)
  if (!sel.value && state.me && !state.me.isAdmin) {
    const mine = (state.me.fullName || "").trim();
    if (mine && merchList.includes(mine)) sel.value = mine;    // 优先按本人姓名精确匹配
    else if (merchList.length === 1) sel.value = merchList[0]; // 退路:唯一选项即本人
  }
  if (sel.value) selectMerch(sel.value);
}

function selectMerch(merch) {
  state.currentMerch = merch;
  localStorage.setItem("listing.merch", merch);
  const shops = state.shops.filter((s) => s.merchandising === merch);
  const card = $("shopTargetCard");
  if (shops.length === 0) { card.style.display = "none"; return; }
  card.style.display = "block";
  $("shopTargetSummary").textContent = `${shops.length} 个店铺`;
  const list = $("shopTargetList");
  list.innerHTML = "";
  // Prefer last-used shop, otherwise first with auth
  const lastShopId = Number(localStorage.getItem("listing.shop"));
  // 自动选中只在已授权店铺里挑,绝不自动落到未授权(灰色)店上
  let active = shops.find((s) => s.id === lastShopId && s.hasAuth) || shops.find((s) => s.hasAuth) || null;
  for (const s of shops) {
    const authed = !!s.hasAuth;
    const pill = el("button", {
      class: "shop-pill" + (s === active ? " is-active" : "") + (authed ? "" : " is-disabled"),
      type: "button",
      "data-id": s.id,
      title: authed ? "已授权 SP-API" : "未授权 SP-API,请联系管理员授权后使用",
      onClick: authed
        ? () => selectShop(s)
        : () => toast(`店铺「${s.shopName}」未授权 SP-API,请联系管理员授权后使用`, "warning", 5000)
    }, [
      `${s.shopName}`,
      el("span", { class: "auth-mark", title: authed ? "已授权 SP-API" : "未授权" }, authed ? "✓" : "·")
    ]);
    list.appendChild(pill);
  }
  if (active) selectShop(active);
}

function selectShop(shop) {
  const previousShopId = state.currentShop?.id || null;
  const previousMarketplaceId = state.marketplaceId || null;
  if (String(previousShopId) !== String(shop.id) || previousMarketplaceId !== shop.marketplaceId) {
    saveDraftNow();
    invalidateSchemaSelection();
  }
  state.currentShop = shop;
  state.marketplaceId = shop.marketplaceId;
  // CRITICAL (empirical): Amazon only accepts enum values in the marketplace's
  // OWN native locale. Tested on DE TOTE_BAG strap_type:
  //   "Shoulder" (en_US enum) → REJECTED (treated as invalid → field missing)
  //   "肩膀"     (zh_CN enum) → REJECTED (treated as invalid → field missing)
  //   "Schulter" (de_DE enum) → ACCEPTED ✓
  // So state.locale must be the marketplace's native locale. Server-side merges
  // zh_CN schema's titles/descriptions/examples + enumNames on top of this
  // native schema so operators still see Chinese UI labels.
  state.locale = localeForMarketplace(shop.marketplaceId);
  localStorage.setItem("listing.shop", String(shop.id));
  for (const p of document.querySelectorAll("#shopTargetList .shop-pill")) {
    p.classList.toggle("is-active", Number(p.dataset.id) === shop.id);
  }
  // Pre-load this shop's existing brands so initFormDataFromContext can pre-fill
  // brand/manufacturer with the shop's most-used brand (e.g. DEMO-A3D7-UK → "Vervora").
  if (previousShopId && previousShopId !== shop.id) {
    _schemaPrefetchCache.clear();
    state.schemaData = null;
    state.formData = {};
    state.fieldIssues = {};
    state.fieldSources = {};
    state.copyExistingAsin = "";
    state.productType = null;
    state.productTypeMeta = null;
    state.groupActive = null;
  }
  loadShopBrandsForCurrentShop();
  // Reset competitor country override — new shop → new default country chip
  state.competitorCountry = null;
  if (typeof renderCompetitorCountryChips === "function") renderCompetitorCountryChips();
  if (state.currentSku) refreshPickContext();
  // 2026-06-11 修复:换店后第 2 步页头「店铺 X · 站点 Y」从不重渲(refreshPtContext
  // 之前只在 selectSku/setSellerSku 调),页面一直挂着上一任运营店铺的残影。
  refreshPtContext();
  // 换站点 → 旧站点的 PT 列表缓存(全局变量,不分站点)必须作废重拉,
  // 否则页头对了、下面的类目树/搜索/收藏夹还是旧站点的。
  if (previousMarketplaceId && previousMarketplaceId !== shop.marketplaceId) {
    ++_ptListRequestSeq;
    _ptListCache = null;
    _ptListSource = null;
    // 切站点后重新读取本站点有效文案，不能沿用上一站点的 currentFeishu。
    if (state.currentSku && !state.liveEdit) selectSku(state.currentSku);
  }
}

// Fetch brands historically used by the current shop's Lingxing sid. Async — by
// the time the user finishes choosing SKU → PT, this is usually back. If the
// user races us and selects a PT first, we'll still surface the brand in the
// next renderSchemaForm (suggestions panel) once it arrives.
let _shopBrandsRequestSeq = 0;
async function loadShopBrandsForCurrentShop() {
  const seq = ++_shopBrandsRequestSeq;
  const shopId = state.currentShop?.id;
  const sid = state.currentShop?.sid;
  state.shopBrands = [];
  if (!sid) return;
  const isCurrent = () => seq === _shopBrandsRequestSeq
    && String(shopId) === String(state.currentShop?.id)
    && String(sid) === String(state.currentShop?.sid);
  try {
    const res = await api("GET", `/shop-brands?sid=${encodeURIComponent(sid)}`);
    if (!isCurrent()) return;
    state.shopBrands = Array.isArray(res.brands) ? res.brands : [];
    // If form already rendered (user came back to change shop), refresh suggestions
    if (state.schemaData && state.currentSku) {
      state.suggestions = buildSuggestions(state.currentProduct || {}, state.currentFeishu?.data || {}, state.competitor);
      normalizeBrandFieldsAfterSchemaLoad();
      renderSchemaForm();
    }
  } catch (e) {
    if (!isCurrent()) return;
    console.warn("loadShopBrandsForCurrentShop failed:", e.message);
  }
}

// ============================================================
// SKU search
// ============================================================
let _skuSearchSeq = 0;
async function searchSkus(keyword) {
  if (!keyword || keyword.length < 2) { $("productResults").innerHTML = ""; return; }
  const seq = ++_skuSearchSeq;  // 竞态保护:慢响应乱序时旧结果不覆盖新结果
  // 容错:不再用 state.currentMerch(运营)去过滤 product_developer(开发人)。
  // 1) 概念不同:currentMerch 来自 sp_shop_auth.merchandising(店铺运营),不是开品人
  // 2) 即使是同人,也常出现转交:开发人离职后产品转交别人,但 MySQL/飞书
  //    的"开发人"字段不会同步更新 — 新负责人按自己名字过滤反而搜不到自己接手的 SKU
  // 用户只会搜自己负责的 SKU,信任她的搜索关键词即可,无需强制按 developer AND 过滤。
  try {
    const res = await api("GET", `/products?search=${encodeURIComponent(keyword)}`);
    if (seq !== _skuSearchSeq) return;
    state.productResults = res.products || res.items || [];
    renderSearchResults();
  } catch (error) {
    if (seq !== _skuSearchSeq) return;
    toast("搜索失败:" + error.message, "error");
  }
}

function renderSearchResults() {
  const list = $("productResults");
  list.innerHTML = "";
  for (const p of state.productResults.slice(0, 50)) {
    const skuVal = p.sku || p.SKU;
    const node = el("div", {
      class: "result-row" + (skuVal === state.currentSku ? " is-selected" : ""),
      "data-sku": skuVal,
      onClick: () => selectSku(skuVal)
    }, [
      el("div", { class: "result-sku" }, skuVal),
      el("div", { class: "result-name" }, p.product_name || p.productName || "")
    ]);
    list.appendChild(node);
  }
  if (state.productResults.length === 0) {
    list.appendChild(el("div", { class: "result-empty" }, "无匹配结果"));
  }
}

async function selectSku(sku) {
  const requestId = ++state.detailRequestGeneration;
  const marketplaceId = state.marketplaceId, locale = state.locale;
  saveDraftNow();
  invalidateSchemaSelection();
  state.formData = {};
  state.liveEdit = null; // 新建流程入口:清掉线上编辑态,防 runValidation 被劫持成 saveLiveEdit
  clearLiveEditUiMode();  // 恢复新建专用控件(更换类目/AI/复制/向导步)
  state.currentSku = sku;
  state.currentDetail = null;
  state.currentProduct = null;
  state.currentFeishu = null;
  // 高亮当前选中的搜索结果行(其余行去高亮)
  document.querySelectorAll("#productResults .result-row").forEach((r) => {
    r.classList.toggle("is-selected", r.getAttribute("data-sku") === sku);
  });
  setSellerSku(sku, { resetParent: true });
  state.variationDimValues = {};
  state.variationChildren = {};
  state.copyExistingAsin = "";
  state.pendingCatalogBrowseNode = null; // 换 SKU 清掉上个商品目录选的类目节点
  state.gtinExemptionRequest = null;
  // Clear competitor from previous SKU so autoFetchCompetitor doesn't skip
  state.competitor = null;
  state.fieldSources = {};
  // ★ 换 SKU 必须清掉上一个产品选定的类目(2026-07-27 实测):这几个字段原来只在
  // 换店铺时清,换 SKU 不清。于是同一次页面会话里建第二条 listing 时,
  // runInitialPtRecommendationOnce 末尾那句
  //   if (... || state.productType) return;
  // 会被上一个产品残留的 productType 命中 → 直接 return,而骨架屏已经画出去了,
  // 就永远停在转圈上。刷新页面 state 全新 → 又正常,所以症状是
  // 「刷新后第一次能显示,第二次就不行」。schemaData/groupActive 一并清,
  // 口径与换店铺那段保持一致 —— 新 SKU 是新产品,上一个产品的类目上下文一律不继承。
  state.productType = null;
  state.productTypeMeta = null;
  state.schemaData = null;
  state.groupActive = null;
  state.groupOrder = [];
  state.fieldIssues = {};
  renderContextCardSkeleton(sku);
  try {
    const detail = await api("GET", `/product-detail?sku=${encodeURIComponent(sku)}${state.marketplaceId ? `&marketplaceId=${encodeURIComponent(state.marketplaceId)}&locale=${encodeURIComponent(state.locale)}` : ""}`);
    if (requestId !== state.detailRequestGeneration || state.currentSku !== sku || state.marketplaceId !== marketplaceId || state.locale !== locale) return;
    state.currentDetail = detail;
    state.currentProduct = detail.sources?.mysql?.data || detail.product || detail.mysql || null;
    state.currentFeishu = detail.sources?.feishu || detail.feishu || null;
    renderContextCard(detail);
    refreshPickContext();
    if (!state.currentShop) {
      toast("请先选择店铺", "warning");
      return;
    }
    setStage("pt");
    refreshPtContext();
    runInitialPtRecommendationOnce(sku);
  } catch (error) {
    if (requestId !== state.detailRequestGeneration) return;
    toast("获取产品详情失败:" + error.message, "error");
  }
}

// Auto-pull competitor from copy-library fields (competitorAsin > amazonRef1/2/3). When
// the user has these filled in their copy workflow, we don't need them to paste
// anything manually — the workshop pre-loads the competitor info and lets the
// AI PT recommender use the competitor's real Amazon category for better hits.
// 默认只抓 1 个竞品;第一个抓不到才试第二个。上限 2 次 —— 每次都是一趟
// SP-API/爬虫往返,失败链拉长会让「打开产品」肉眼可见地变慢。
const AUTO_COMPETITOR_MAX_TRIES = 2;

async function autoFetchCompetitor(options = {}) {
  if (state.competitor) return true;
  // ★★ 2026-09-03 运营报的坑:这里原来取 candidates[0] 的**原始串**塞进输入框,
  //   而文案库 competitorAsin 存的是逗号分隔的两个(实测 'B0DEMOBF01,B0DEMO6723')。
  //   后端 extract_asin 对这种串返回 None → 400 → 竞品拿不到 → PT 回落 AI 推荐。
  //   现象就是运营说的那两条:「每次抓 2 个 ASIN,得手动删掉一个」
  //   和「因为抓 2 个,它就不按竞品类目推荐、直接走 AI 推荐」——同一个根因。
  //   同一件事 referenceAsinForCurrentSku 早就用 normalizeAsinCandidate 做对了,
  //   这里却另写了一套,一份对一份错。现在统一走 competitorAsinCandidates。
  const asins = competitorAsinCandidates();
  if (asins.length === 0) return false;
  const inputEl = $("competitorInput");
  const statusEl = $("competitorStatus");
  const tries = Math.min(asins.length, AUTO_COMPETITOR_MAX_TRIES);

  for (let i = 0; i < tries; i++) {
    const asin = asins[i];
    // 输入框里**永远只放一个** —— 运营不用再手动删
    if (inputEl) inputEl.value = asin;
    if (statusEl) {
      statusEl.textContent = i === 0
        ? "自动从文案库抓竞品中..."
        : `第 ${i} 个没抓到,改试 ${asin} ...`;
    }
    try {
      // 非最后一次:让 fetchCompetitor 别弹红 toast,免得抓到第二个了还留个报错在屏幕上
      await fetchCompetitor({
        refreshPt: options.refreshPt !== false,
        quiet: i < tries - 1,
      });
    } catch (e) {
      // Silent — user can still pick PT via AI image recognition or manual search
      console.warn(`Auto-fetch competitor failed (${asin}):`, e.message);
    }
    if (state.competitor && String(state.competitor.asin || "").toUpperCase() === asin) {
      return true;
    }
  }
  return false;
}

async function runInitialPtRecommendationOnce(sku) {
  const wrap = $("ptAiRecommendList");
  if (wrap) {
    wrap.innerHTML = ptAiSkeleton();
    armPtSkeletonWatchdog();
  }
  const ptTask = loadProductTypes(false, { autoRecommend: false });
  const competitorTask = autoFetchCompetitor({ refreshPt: false });
  await Promise.allSettled([ptTask, competitorTask]);
  if (state.currentSku !== sku || state.stage !== "pt" || state.productType) return;
  if (state.competitor && await renderCompetitorPtRecommendations(true)) return;
  await aiRecommendProductTypeAuto(true);
}

function refreshPickContext() {
  $("productContextCard").style.display = state.currentProduct ? "block" : "none";
  $("competitorPanelSection").style.display = state.currentSku ? "block" : "none";
}

function renderContextCard(detail) {
  const p = detail.sources?.mysql?.data || detail.product || detail.mysql || {};
  const fs = detail.sources?.feishu || detail.feishu || {};
  const imgWrap = $("contextImage")?.parentElement;
  if (imgWrap) imgWrap.classList.remove("is-loading");
  $("contextSku").textContent = p.sku || state.currentSku || "";
  for (const id of ["sellerSkuInput", "sellerSkuFormInput"]) {
    const sellerInput = $(id);
    if (sellerInput) sellerInput.value = sellerSkuForSubmit();
  }
  $("contextSpu").textContent = p.spu || "";
  const ctxName = p.productName || p.product_name || "";
  $("contextProductName").textContent = ctxName;
  $("contextProductName").title = ctxName;  // 超长已由 CSS 省略号截断;title 提供悬停全名
  $("contextCategory").textContent = p.categoryName || p.category_name || "";
  $("contextCost").textContent = (p.purchaseCost || p.cg_price) ? `¥${Number(p.purchaseCost || p.cg_price).toFixed(2)}` : "";
  // 商品亮点(Amazon 2026 新字段):从已解析文案取,有才显示
  const ctxHighlights = (detail.sources?.feishu?.parsedCopy?.highlights
    || state.currentFeishu?.parsedCopy?.highlights || "").trim();
  const hlRow = $("contextHighlightsRow");
  if (hlRow) {
    $("contextHighlights").textContent = ctxHighlights;
    hlRow.style.display = ctxHighlights ? "" : "none";
  }
  $("badgeMysql").textContent = p.sku ? "MySQL ✓" : "MySQL —";
  $("badgeMysql").style.color = p.sku ? "var(--color-success)" : "";
  // ★ 三态,不是两态(2026-08-28 修)。原来只判「fs_data 里有没有这一行」就打勾 ——
  //   有行不等于有文案:PHQ26X0109 品名/开发人/图都在,final_title 却是空的,
  //   徽章照样显示「文案库 ✓」。运营看到打勾会以为文案该自动带出来,而表单只能
  //   回落中文品名(标题框显示「10pcs海绵套管」),于是判断成「工作台不能生成文案」。
  //   主表有商品不代表已有文案,也不代表已进入文案队列。
  const hasFeishuRow = fs.found || fs.record || fs.data || fs.fields || fs.rawFields;
  const copyData = fs.data || fs;
  const hasCopy = [copyData.finalTitle, copyData.aiTitle, fs.parsedCopy?.seoTitle]
    .some((value) => String(value || "").trim());
  $("badgeFeishu").textContent = !hasFeishuRow ? "文案库 —"
    : hasCopy ? "文案库 ✓" : "文案库 无文案";
  $("badgeFeishu").style.color = !hasFeishuRow ? ""
    : hasCopy ? "var(--color-success)" : "var(--color-warning)";
  $("badgeFeishu").title = !hasFeishuRow ? "文案库里没有这个 SKU"
    : hasCopy ? "文案库里有这个 SKU 的英文文案,建表单时会自动带出来"
    : "商品已入库,但缺少成品文案;标题留空,等待生成或填写。";
  const img = (detail.images && detail.images[0]) || p.imageUrl || p.pic_url || "";
  if (img) {
    $("contextImage").src = displayImageUrl(img);
    $("contextImage").style.display = "block";
    $("contextImageEmpty").style.display = "none";
  } else {
    $("contextImage").style.display = "none";
    $("contextImageEmpty").style.display = "flex";
    $("contextImageEmpty").textContent = "无图片";
  }
}

// ============================================================
// Product Type picker
// ============================================================
function refreshPtContext() {
  updatePtRecommendationHeader();
  const submitSku = sellerSkuForSubmit();
  $("ptCtxSku").textContent = submitSku && submitSku !== state.currentSku
    ? `${state.currentSku || "-"} → ${submitSku}`
    : (state.currentSku || submitSku || "");
  $("ptCtxShop").textContent = state.currentShop ? state.currentShop.shopName : "";
  $("ptCtxMarketplace").textContent = state.marketplaceId || "";
  // Render an immediate loading placeholder in the AI recommend area so the
  // user sees a clear "we're working" state instead of empty space during the
  // 1-3s while loadProductTypes / autoFetchCompetitor are in flight.
  const aiWrap = $("ptAiRecommendList");
  if (aiWrap && (_ptListCache === null || _ptListCache.length === 0)) {
    aiWrap.innerHTML = ptAiSkeleton();
    armPtSkeletonWatchdog();
  }
}

let _ptListCache = null;
let _ptListSource = null;
let _ptListRequestSeq = 0;
let _ptCategorySeed = null;
let _ptAiCache = new Map();
let _ptAiRequestSeq = 0;
const PT_FAVORITES_KEY = "listing.pt.favorites";

async function loadProductTypes(forceRefresh = false, options = {}) {
  const seq = ++_ptListRequestSeq;
  const marketplaceId = state.marketplaceId;
  if (!marketplaceId) return;
  const isCurrent = () => seq === _ptListRequestSeq && marketplaceId === state.marketplaceId;
  const autoRecommend = options.autoRecommend !== false;
  const status = $("ptListStatus");
  status.innerHTML = skelBox("180px", "12px");
  setHtml("ptBrowseTree", ptBrowseSkeleton());
  try {
    const params = new URLSearchParams({ marketplaceId, locale: DISPLAY_LOCALE });
    if (forceRefresh) params.set("refresh", "1");
    // 类目种子是静态数据,与 PT 列表无依赖 —— 并行拉,省 50-150ms(2026-06-11)
    const seedPromise = _ptCategorySeed
      ? null
      : api("GET", "/amazon-categories").then((cat) => {
        if (isCurrent()) _ptCategorySeed = cat.categories || {};
      }).catch(() => {
        if (isCurrent()) _ptCategorySeed = {};
      });
    const data = await api("GET", `/listing-product-types?${params.toString()}`);
    if (!isCurrent()) return false;
    _ptListCache = data.productTypes || [];
    _ptListSource = data.source || "live";
    renderPtListStatus();
    if (seedPromise) await seedPromise;
    if (!isCurrent()) return false;
    renderBrowseTree();
    renderFavorites();
    if (autoRecommend) aiRecommendProductTypeAuto(forceRefresh);
    return true;
  } catch (error) {
    if (!isCurrent()) return false;
    _ptListCache = [];
    _ptListSource = null;
    toast("加载商品类型失败:" + error.message, "error");
    status.textContent = "加载失败";
    return false;
  }
}

function renderPtListStatus() {
  const status = $("ptListStatus");
  if (!_ptListCache) { status.innerHTML = ""; return; }
  const labelMap = {
    "live": `✓ SP-API 实时(${_ptListCache.length} 个)`,
    "cache": `⚡ 缓存命中(${_ptListCache.length} 个,24h 内有效)`,
    "fallback-seed": `⚠️ SP-API 未配置(本地 ${_ptListCache.length} 个)`
  };
  status.innerHTML = labelMap[_ptListSource] || `${_ptListCache.length} 个`;
}

function ptByName(name) {
  if (!_ptListCache) return null;
  return _ptListCache.find((pt) => pt.name === name) || null;
}

function updatePtRecommendationHeader(mode) {
  const competitorMode = (mode || (state.competitor ? "competitor" : "ai")) === "competitor";
  const title = $("ptRecommendTitle");
  const button = $("ptAiRecommendBtn");
  if (title) {
    title.innerHTML = competitorMode
      ? '<span class="ai-spark">🎯</span> 竞品类目(已抓取竞品，暂停 AI 推荐)'
      : '<span class="ai-spark">✨</span> AI 推荐(无竞品时自动生成)';
  }
  if (button) {
    button.textContent = competitorMode ? "↻ 重新按竞品类目推荐" : "↻ 重新推荐";
  }
}

function competitorPtSignature() {
  const comp = state.competitor;
  if (!comp) return "no-competitor";
  const catalog = comp.catalogBrowseClassification || comp.suggestions?.browseClassification || {};
  const path = Array.isArray(comp.categoryPath) ? comp.categoryPath : [];
  const leaf = path.length ? path[path.length - 1] : {};
  const bsr = Array.isArray(comp.bestSellersRank) ? comp.bestSellersRank.slice(-1)[0] || {} : {};
  return [
    comp.asin,
    catalog.classificationId,
    catalog.displayName,
    leaf.id,
    leaf.nativeName || leaf.name || leaf.title,
    bsr.category,
    comp.title
  ].map((v) => String(v || "").trim()).filter(Boolean).join("|") || "competitor";
}

function ptAiCacheKey() {
  return `${state.currentSku}:${state.marketplaceId}:${competitorPtSignature()}`;
}

function clearPtAiCacheForCurrentSku() {
  const prefix = `${state.currentSku}:${state.marketplaceId}:`;
  for (const key of Array.from(_ptAiCache.keys())) {
    if (String(key).startsWith(prefix)) _ptAiCache.delete(key);
  }
}

function resolveProductTypeSelection(pt) {
  if (!pt || !_ptListCache) return pt;
  const candidates = [
    pt.name,
    pt.productType,
    pt.product_type,
    pt.type,
    pt.code
  ].map((v) => String(v || "").trim()).filter(Boolean);
  for (const name of candidates) {
    const exact = ptByName(name.toUpperCase()) || ptByName(name);
    if (exact) return { ...pt, ...exact, name: exact.name };
  }
  const display = String(pt.displayName || pt.label || pt.name || "").trim().toLowerCase();
  if (display) {
    const byDisplay = _ptListCache.find((item) => String(item.displayName || "").trim().toLowerCase() === display);
    if (byDisplay) return { ...pt, ...byDisplay, name: byDisplay.name };
  }
  return pt;
}

// ============================================================
// Favorites
// ============================================================
function getFavorites() {
  try { return JSON.parse(localStorage.getItem(PT_FAVORITES_KEY) || "[]"); } catch { return []; }
}
function toggleFavorite(ptName) {
  const favs = getFavorites();
  const idx = favs.indexOf(ptName);
  if (idx >= 0) favs.splice(idx, 1); else favs.unshift(ptName);
  localStorage.setItem(PT_FAVORITES_KEY, JSON.stringify(favs.slice(0, 50)));
  renderFavorites();
  renderBrowseTree();
}
function isFavorite(ptName) {
  return getFavorites().includes(ptName);
}
function renderFavorites() {
  const wrap = $("ptFavorites");
  wrap.innerHTML = "";
  const favs = getFavorites();
  if (favs.length === 0) {
    wrap.appendChild(el("div", { class: "pt-favorites-empty" }, "您尚未添加任何收藏分类。点击 ★ 收藏常用商品类型。"));
    return;
  }
  for (const name of favs) {
    const pt = ptByName(name) || { name, displayName: name };
    wrap.appendChild(el("div", {
      class: "pt-fav-card",
      onClick: () => selectProductType(pt)
    }, [
      el("div", {}, [
        el("div", { class: "pt-fav-name" }, pt.displayName || pt.name),
        el("div", { class: "pt-fav-code" }, pt.name)
      ]),
      el("button", {
        class: "pt-fav-remove",
        type: "button",
        title: "移除收藏",
        onClick: (e) => { e.stopPropagation(); toggleFavorite(name); }
      }, "×")
    ]));
  }
}

// ============================================================
// AI auto-recommend on entry
// ============================================================
async function renderCompetitorPtRecommendations(forceRefresh = false) {
  const wrap = $("ptAiRecommendList");
  if (!wrap || !state.competitor) return false;
  updatePtRecommendationHeader("competitor");
  if (_ptListCache === null) {
    wrap.innerHTML = ptAiSkeleton();
    armPtSkeletonWatchdog();
    return true;
  }
  if (!_ptListCache || _ptListCache.length === 0) return false;

  const cacheKey = ptAiCacheKey();
  const requestSeq = ++_ptAiRequestSeq;
  if (!forceRefresh && _ptAiCache.has(cacheKey)) {
    renderAiRecommendations(_ptAiCache.get(cacheKey));
    return true;
  }

  const exact = exactCompetitorProductTypeRecommendation();
  if (exact) {
    const payload = { recs: [{ ...exact, source: "competitor" }], imagesUsed: 0, source: "competitor" };
    _ptAiCache.set(cacheKey, payload);
    renderAiRecommendations(payload);
    prefetchSchema(exact.name);
    return true;
  }

  const itemName = competitorProductTypeSuggestText();
  if (!itemName) {
    wrap.innerHTML = "";
    wrap.appendChild(el("div", { class: "pt-ai-empty" }, "竞品没有返回可用类目信息，请使用下方搜索或浏览"));
    return true;
  }

  wrap.innerHTML = ptAiSkeleton();
  armPtSkeletonWatchdog();
  try {
    const suggestOnce = async (name) => {
      const params = new URLSearchParams({ marketplaceId: state.marketplaceId, itemName: name });
      const data = await api("GET", `/listing-product-types-suggest?${params.toString()}`);
      const seen = new Set();
      return (data.productTypes || [])
        .map((pt) => resolveProductTypeSelection(pt))
        .filter((pt) => pt?.name && ptByName(pt.name))
        .filter((pt) => {
          if (seen.has(pt.name)) return false;
          seen.add(pt.name);
          return true;
        })
        .slice(0, 5);
    };
    let usedItemName = itemName;
    let rawRecs = await suggestOnce(itemName);
    if (requestSeq !== _ptAiRequestSeq || cacheKey !== ptAiCacheKey()) return true;
    // 标题查空 → 用叶子类目名再问一次(如 Teppich-Griffband & Antirutsch-Pads)
    if (rawRecs.length === 0) {
      const fallback = competitorProductTypeFallbackText();
      if (fallback && fallback !== itemName) {
        rawRecs = await suggestOnce(fallback);
        if (requestSeq !== _ptAiRequestSeq || cacheKey !== ptAiCacheKey()) return true;
        if (rawRecs.length > 0) usedItemName = fallback;
      }
    }
    const browseInfo = competitorBrowseInfo();
    const recs = rawRecs.map((pt) => ({
      ...pt,
      ...browseInfo,
      source: "competitor-suggest",
      matchedBy: "amazon-definitions",
      suggestText: usedItemName
    }));
    const payload = { recs, imagesUsed: 0, source: "competitor", suggestText: usedItemName };
    _ptAiCache.set(cacheKey, payload);
    renderAiRecommendations(payload);
    if (recs.length > 0) prefetchSchema(recs[0].name);
  } catch (error) {
    if (requestSeq !== _ptAiRequestSeq || cacheKey !== ptAiCacheKey()) return true;
    wrap.innerHTML = "";
    wrap.appendChild(el("div", { class: "pt-ai-empty" }, `竞品类目查询 Product Type 失败:${error.message}`));
  }
  return true;
}

async function aiRecommendProductTypeAuto(forceRefresh = false) {
  const wrap = $("ptAiRecommendList");
  updatePtRecommendationHeader(state.competitor ? "competitor" : "ai");
  // _ptListCache === null → loadProductTypes still in flight (will retrigger us)
  // _ptListCache === []   → loadProductTypes failed
  if (_ptListCache === null) {
    wrap.innerHTML = ptAiSkeleton();
    armPtSkeletonWatchdog();
    return;
  }
  if (_ptListCache.length === 0) {
    wrap.innerHTML = "";
    wrap.appendChild(el("div", { class: "pt-ai-empty" }, "Product Type 列表加载失败,点击右上角「↺ 刷新」重试"));
    return;
  }
  const mysql = state.currentProduct || {};
  const fs = state.currentFeishu?.data || {};
  const productName = mysql.productName || mysql.product_name || state.currentSku;
  if (!productName) {
    wrap.innerHTML = "";
    wrap.appendChild(el("div", { class: "pt-ai-empty" }, "请先选择 SKU 后再生成 AI 推荐"));
    return;
  }
  const cacheKey = ptAiCacheKey();
  if (!forceRefresh && _ptAiCache.has(cacheKey)) {
    renderAiRecommendations(_ptAiCache.get(cacheKey));
    return;
  }

  wrap.innerHTML = "";
  if (state.competitor) {
    await renderCompetitorPtRecommendations(forceRefresh);
    return;
  }

  // 无竞品时,主路径改为 Amazon 官方分类器(2026-07-24,与后台建listing同机制):
  // 后台「添加商品」就是拿标题问 searchDefinitionsProductTypes(itemName) 拿 ranked 推荐。
  // 我们文案库有英文标题时同样先问官方分类器;没标题/没结果才回落 AI 图像推荐。
  const englishTitle = String(
    fs.finalTitle || fs.aiTitle || state.currentFeishu?.parsedCopy?.seoTitle || ""
  ).trim();
  if (englishTitle.length >= 8) {
    const officialSeq = ++_ptAiRequestSeq;
    wrap.innerHTML = ptAiSkeleton();
    armPtSkeletonWatchdog();
    try {
      const sug = await api("GET", `/listing-product-types-suggest?${new URLSearchParams({
        itemName: englishTitle.slice(0, 300),
        marketplaceId: state.marketplaceId
      }).toString()}`);
      if (officialSeq !== _ptAiRequestSeq || state.stage !== "pt") return;
      const officialRecs = (sug?.productTypes || []).slice(0, 6).map((p) => ({
        name: p.name, displayName: p.displayName || p.name, source: "official-title"
      }));
      if (officialRecs.length > 0) {
        _ptAiCache.set(cacheKey, officialRecs);
        renderAiRecommendations(officialRecs);
        return;
      }
    } catch (e) {
      console.warn("[pt-official] 官方分类器推荐失败,回落 AI:", e?.message || e);
    }
    if (officialSeq !== _ptAiRequestSeq || state.stage !== "pt") return;
  }

  const requestSeq = ++_ptAiRequestSeq;
  wrap.innerHTML = ptAiSkeleton();
  armPtSkeletonWatchdog();

  // Collect candidate image URLs from all sources
  const candidateImages = [];
  if (Array.isArray(state.currentDetail?.artworkImages)) candidateImages.push(...state.currentDetail.artworkImages);
  if (state.currentDetail?.images) candidateImages.push(...state.currentDetail.images);
  if (mysql.imageUrl) candidateImages.push(mysql.imageUrl);
  if (Array.isArray(fs.mainImages)) {
    for (const img of fs.mainImages) {
      if (typeof img === "string") candidateImages.push(img);
      else if (img?.url) candidateImages.push(img.url);
      else if (img?.tmp_url) candidateImages.push(img.tmp_url);
    }
  }
  if (fs.imageLink) candidateImages.push(fs.imageLink);
  const imageUrls = [...new Set(candidateImages.filter(isImageBedUrl))].slice(0, 4);

  try {
    // Pass competitor at TOP LEVEL (server reads body.competitor, not
    // productInfo.competitor). Amazon-side title/bullets/categoryPath are a
    // far stronger signal than the factory's Chinese category name.
    const result = await api("POST", "/ai-generate", {
      field: "productTypeRecommend",
      productInfo: {
        productName,
        feishuTitle: fs.finalTitle || "",
        sku: state.currentSku,
        category: mysql.categoryName || mysql.category_name,
        brand: mysql.brandName || mysql.brand_name,
        supplier: mysql.primarySupplier?.supplierName,
        purchaseRemark: mysql.purchaseRemark
      },
      competitor: state.competitor || null,
      productTypeCandidates: _ptListCache.map((p) => p.name),
      imageUrls,
      country: countryForCurrentShop()
    });
    const text = (result.text || "").trim();
    const matches = text.split(/[\s,\n;]+/).map((s) => s.replace(/[^A-Z_]/gi, "").trim().toUpperCase()).filter(Boolean);
    let recs = matches
      .map((name) => ptByName(name))
      .filter(Boolean)
      .slice(0, 5)
      .map((pt) => ({ ...pt, source: "ai" }));

    if (requestSeq !== _ptAiRequestSeq || cacheKey !== ptAiCacheKey()) return;
    _ptAiCache.set(cacheKey, { recs, imagesUsed: result.imagesUsed || 0 });
    renderAiRecommendations(recs, result.imagesUsed || 0);
    // Prefetch schema for top recommendation in background (so click is instant)
    if (recs.length > 0) prefetchSchema(recs[0].name);
  } catch (error) {
    if (requestSeq !== _ptAiRequestSeq || cacheKey !== ptAiCacheKey()) return;
    wrap.innerHTML = "";
    wrap.appendChild(el("div", { class: "pt-ai-empty" }, `AI 推荐失败: ${error.message}`));
  }
}

function exactCompetitorProductTypeRecommendation() {
  const comp = state.competitor;
  if (!comp || !_ptListCache || _ptListCache.length === 0) return null;
  const suggestions = comp.suggestions || {};
  const values = [
    comp.catalogProductType,
    comp.productType,
    comp.product_type,
    comp.amazonProductType,
    comp.amazon_product_type,
    comp.spApiProductType,
    comp.sp_api_product_type,
    suggestions.catalogProductType,
    suggestions.productTypeCode,
    suggestions.amazonProductType
  ];
  for (const raw of values) {
    const name = String(raw || "").trim();
    if (!name) continue;
    const pt = ptByName(name.toUpperCase()) || ptByName(name);
    if (pt) {
      return {
        ...pt,
        ...competitorBrowseInfo(),
        matchedBy: "amazon-product-type"
      };
    }
  }
  return null;
}

const MAX_PRODUCT_TYPE_SUGGEST_ITEM_NAME_CHARS = 200;

function compactProductTypeSuggestText(parts, maxChars = MAX_PRODUCT_TYPE_SUGGEST_ITEM_NAME_CHARS) {
  const out = [];
  for (const raw of parts) {
    const text = String(raw || "").replace(/\s+/g, " ").trim();
    if (!text) continue;
    const current = out.join(" | ");
    const prefixLen = current ? 3 : 0;
    const remaining = maxChars - current.length - prefixLen;
    if (remaining <= 0) break;
    out.push(text.length > remaining ? text.slice(0, remaining).trim() : text);
  }
  return out.join(" | ").trim();
}

function compactBrowsePathForSuggest(label) {
  const parts = String(label || "")
    .split(/\s*(?:>|›)\s*/g)
    .map((s) => s.trim())
    .filter(Boolean);
  return parts.slice(-3).join(" > ");
}

function competitorProductTypeSuggestText() {
  // 2026-07-03:itemName 必须是「商品名」。此前把 类目路径|标题|BSR 拼一串塞给
  // searchDefinitionsProductTypes,官方分类器直接 0 结果(DE 实证 B0DEMO09DC:
  // 拼串→空,纯标题→RUG_PAD 正中)。类目路径只留给浏览节点裁决,不进 itemName。
  const comp = state.competitor;
  if (!comp) return "";
  const title = String(comp.title || "").replace(/\s+/g, " ").trim();
  if (title) return compactProductTypeSuggestText([title]);
  const candidate = competitorBrowseNodeCandidate();
  return compactProductTypeSuggestText([
    candidate?.shortLabel || compactBrowsePathForSuggest(candidate?.label)
  ]);
}

function competitorProductTypeFallbackText() {
  // 标题查不到时的第二枪:用叶子类目名(如 Teppich-Griffband & Antirutsch-Pads)再问一次
  const candidate = competitorBrowseNodeCandidate();
  const leaf = String(candidate?.shortLabel || "").replace(/\s+/g, " ").trim();
  return leaf || "";
}

function competitorBrowseInfo() {
  const candidate = competitorBrowseNodeCandidate();
  return {
    browseNodeId: candidate?.id || "",
    browseNodeLabel: candidate?.label || "",
    browseNodeShortLabel: candidate?.shortLabel || ""
  };
}

function competitorBrowseNodeCandidate() {
  const comp = state.competitor;
  if (!comp) return null;
  const catalog = comp.catalogBrowseClassification || comp.suggestions?.browseClassification || null;
  const path = Array.isArray(comp.categoryPath) ? comp.categoryPath : [];
  const leaf = path.length ? path[path.length - 1] : null;
  const id = String(catalog?.classificationId || leaf?.id || "").trim();
  if (!id) return null;
  const nativeLeaf = catalog?.displayName || leaf?.nativeName || "";
  const pathLabel = browseNodePathLabel(path, nativeLeaf, id);
  const bsr = Array.isArray(comp.bestSellersRank) ? comp.bestSellersRank.slice(-1)[0]?.category || "" : "";
  return {
    id,
    label: pathLabel || nativeLeaf || leaf?.name || bsr || id,
    shortLabel: nativeLeaf || leaf?.name || bsr || id,
    source: catalog?.classificationId ? "catalog" : "competitor",
    bsr
  };
}

function browseNodePathLabel(path, nativeLeaf, leafId) {
  if (!Array.isArray(path) || path.length === 0) return nativeLeaf || "";
  return path.map((node, idx) => {
    const id = String(node?.id || "");
    if (idx === path.length - 1 && nativeLeaf) return nativeLeaf;
    if (leafId && id === String(leafId) && nativeLeaf) return nativeLeaf;
    return node?.nativeName || node?.name || node?.title || id;
  }).filter(Boolean).join(" > ");
}

function leafFromBrowsePathLabel(label) {
  const parts = String(label || "")
    .split(/\s*(?:>|›)\s*/g)
    .map((s) => s.trim())
    .filter(Boolean);
  return parts.length ? parts[parts.length - 1] : "";
}

function browseNodeLeafDisplay(candidate) {
  if (!candidate) return "";
  return candidate.shortLabel || leafFromBrowsePathLabel(candidate.label) || candidate.id || "";
}

function browseNodeFullPathDisplay(candidate) {
  if (!candidate) return "";
  return candidate.label || candidate.shortLabel || candidate.id || "";
}

function recommendationBrowseNodeInfo(pt) {
  const candidate = competitorBrowseNodeCandidate();
  const id = String(pt?.browseNodeId || "").trim();
  const sameCandidate = id && candidate?.id && String(candidate.id) === id;
  const label = pt?.browseNodeLabel || (sameCandidate ? candidate.label : "");
  const shortLabel = pt?.browseNodeShortLabel || (sameCandidate ? candidate.shortLabel : "");
  const leaf = browseNodeLeafDisplay({ id, label, shortLabel });
  return { id, label, shortLabel, leaf };
}

// (2026-06-11 清理:此处原有一份同名旧版 renderAiRecommendations,被下面的
//  新版覆盖成死代码,已删除 —— 改推荐卡只改这一份。)
function renderAiRecommendations(recs, imagesUsed = 0) {
  const wrap = $("ptAiRecommendList");
  wrap.innerHTML = "";
  if (recs && !Array.isArray(recs) && Array.isArray(recs.recs)) {
    imagesUsed = recs.imagesUsed || 0;
    recs = recs.recs;
  }
  if (!recs || recs.length === 0) {
    wrap.appendChild(el("div", { class: "pt-ai-empty" }, state.competitor
      ? "竞品类目没有匹配到可提交的 Product Type，请使用下方搜索或浏览"
      : "AI 没找到合适的 Product Type 推荐，请使用下方搜索或浏览"));
    return;
  }

  const aiReason = imagesUsed > 0
    ? `根据图 ${imagesUsed} 张 + 商品信息推荐`
    : `根据「${state.currentProduct?.productName || state.currentProduct?.product_name || state.currentSku}」推荐`;
  const bsrSpecific = state.competitor?.bestSellersRank?.slice(-1)?.[0]?.category || "";
  const compReason = bsrSpecific ? `来源: Amazon BSR「${bsrSpecific}」` : "来源: 竞品 Amazon 分类";

  for (const pt of recs) {
    const isNodeMatched = pt.source === "competitor-node";
    const isOfficialSuggest = pt.source === "competitor-suggest";
    // 官方分类器主路径(2026-07-24):无竞品时按英文标题问 Amazon,与后台建listing同机制
    const isOfficialTitle = pt.source === "official-title";
    const isCompetitor = pt.source === "competitor" || isOfficialSuggest || isNodeMatched;
    const nodeInfo = recommendationBrowseNodeInfo(pt);
    const showLeafCategory = !!nodeInfo.leaf && (isCompetitor || isNodeMatched);
    const reason = showLeafCategory
      ? `${isOfficialSuggest ? "Amazon 官方 PT 建议" : "完整路径"}: ${nodeInfo.label || nodeInfo.leaf} · Product Type: ${pt.name}`
      : (isNodeMatched
        ? `匹配竞品 browse node: ${pt.browseNodeLabel || pt.browseNodeId}`
        : (isOfficialTitle
          ? "Amazon 官方分类器按英文标题排序(与后台建listing推荐机制一致)"
          : (isCompetitor ? compReason : aiReason)));
    wrap.appendChild(el("div", {
      class: "pt-ai-card" + ((isCompetitor || isOfficialTitle) ? " is-competitor" : ""),
      onClick: () => selectProductType(pt),
      onMouseenter: () => prefetchSchema(pt.name)
    }, [
      el("div", {
        class: "pt-ai-badge" + ((isCompetitor || isOfficialTitle) ? " is-competitor" : "")
      }, isOfficialSuggest ? "🎯 Amazon 建议" : (isOfficialTitle ? "🏛 亚马逊官方分类" : (showLeafCategory ? "🎯 最内层类目" : (isCompetitor ? "🎯 竞品类目" : "✨ AI 推荐")))),
      // 所见即所得(2026-06-11):标题恒显将要应用的 PT 名 —— 之前 competitor 卡
      // 标题显示 browse node 叶子名(如 Sets & Kits),真正应用的 PT(如 SOCKS)
      // 藏在小字里,运营按"类目长相"点卡后表单按错误 PT 渲染,字段全不对。
      el("div", { class: "pt-ai-card-title" }, pt.displayName || pt.name),
      el("div", { class: "pt-ai-card-code" }, showLeafCategory ? `PT ${pt.name} · 竞品类目 ${nodeInfo.leaf}(node ${nodeInfo.id || "-"})` : pt.name),
      el("div", { class: "pt-ai-card-reason" }, reason)
    ]));
  }
  applyAiCardMotion();
}

// ============================================================
// 亚马逊目录搜类目(2026-07-24,仿后台「添加商品」第一步):
// 关键词搜在售商品 → 点选 → PT + 浏览节点一起定,与后台同一建法。
// ============================================================
async function searchCatalogForPt() {
  const input = $("ptCatalogKeyword");
  const q = String(input?.value || "").trim();
  const results = $("ptCatalogResults");
  if (!results) return;
  if (q.length < 2) { toast("请输入至少 2 个字符(建议英文品名)", "warning"); return; }
  results.hidden = false;
  results.innerHTML = "";
  results.appendChild(el("div", { class: "pt-search-empty" }, "搜索亚马逊目录中..."));
  try {
    const res = await api("GET", `/catalog-category-search?${new URLSearchParams({
      q, marketplaceId: state.marketplaceId
    }).toString()}`);
    results.innerHTML = "";
    const items = res.items || [];
    if (items.length === 0) {
      results.appendChild(el("div", { class: "pt-search-empty" }, "目录里没搜到,请换英文关键词"));
      return;
    }
    for (const item of items) {
      results.appendChild(el("div", {
        class: "pt-fav-card",
        onClick: () => applyCatalogPick(item)
      }, [
        el("div", { class: "pt-ai-card-title" }, String(item.title || item.asin).slice(0, 90)),
        el("div", { class: "pt-ai-card-code" },
          `${item.productType || "PT未知"} · ${item.browseNodeName || "类目未知"}` +
          `${item.browseNodeId ? `(node ${item.browseNodeId})` : ""} · ASIN ${item.asin}`),
        item.categoryPath ? el("div", { class: "pt-ai-card-reason" }, item.categoryPath) : null
      ]));
    }
  } catch (e) {
    results.innerHTML = "";
    results.appendChild(el("div", { class: "pt-search-empty" }, "目录搜索失败:" + e.message));
  }
}

async function applyCatalogPick(item) {
  if (!item || !item.productType) {
    toast("该商品未返回 Product Type,换一个结果试试", "warning");
    return;
  }
  // 与后台一致:类目(浏览节点)跟着选中的真实在售商品走;schema 加载后由
  // applyCatalogBrowseNodePick 写进 recommended_browse_nodes(过 enum 校验,不合法不硬塞)。
  state.pendingCatalogBrowseNode = item.browseNodeId
    ? { id: String(item.browseNodeId), name: item.browseNodeName || "", asin: item.asin || "" }
    : null;
  await selectProductType({ name: item.productType, displayName: item.productType });
  toast(
    `已按目录商品定类目:${item.productType}` +
    (item.browseNodeName ? ` · ${item.browseNodeName}` : ""),
    "success", 6000
  );
}

// schema 加载后应用目录选中的浏览节点(优先级高于竞品节点;enum 不认就放弃,绝不硬塞)
function applyCatalogBrowseNodePick() {
  const pick = state.pendingCatalogBrowseNode;
  if (!pick?.id) return false;
  const schema = state.schemaData?.schema?.properties?.recommended_browse_nodes;
  if (!schema) return false;
  if (hasValue(state.formData.recommended_browse_nodes)) return false;
  if (!schemaAcceptsBrowseNode(schema, pick.id)) {
    console.log(`[catalog-node] 目录节点 ${pick.id} 不在该 PT enum 里,留给竞品/手选`);
    return false;
  }
  state.formData.recommended_browse_nodes = String(pick.id);
  recordFieldSource("recommended_browse_nodes", "catalog",
    `目录商品类目:${pick.name || pick.id}(ASIN ${pick.asin || "-"})`);
  console.log(`[catalog-node] recommended_browse_nodes = ${pick.id} (${pick.name})`);
  return true;
}

function _normalizeForSearch(s) {
  return String(s || "").toLowerCase().replace(/[\s_\-]+/g, "");
}

function renderPtSearchResults(keyword) {
  const results = $("ptSearchResults");
  results.innerHTML = "";
  const kwNorm = _normalizeForSearch(keyword);
  if (!kwNorm) { results.hidden = true; return; }
  results.hidden = false;

  const filtered = (_ptListCache || []).filter((pt) =>
    _normalizeForSearch(pt.name).includes(kwNorm) ||
    _normalizeForSearch(pt.displayName).includes(kwNorm)
  ).slice(0, 200);

  if (filtered.length === 0) {
    results.appendChild(el("div", { class: "pt-search-empty" }, `「${keyword}」无匹配`));
    return;
  }
  for (const pt of filtered) {
    results.appendChild(el("div", {
      class: "pt-fav-card",
      onClick: () => selectProductType(pt)
    }, [
      el("div", {}, [
        el("div", { class: "pt-fav-name" }, pt.displayName || pt.name),
        el("div", { class: "pt-fav-code" }, pt.name)
      ]),
      el("button", {
        class: "pt-fav-remove",
        type: "button",
        title: isFavorite(pt.name) ? "取消收藏" : "添加收藏",
        onClick: (e) => { e.stopPropagation(); toggleFavorite(pt.name); }
      }, isFavorite(pt.name) ? "★" : "☆")
    ]));
  }
}

// ============================================================
// Browse tree — Amazon-style hierarchical
// ============================================================
const ALL_PRODUCT_TYPES_GROUP = "全部 Amazon Product Types";
const _openCategories = new Set([ALL_PRODUCT_TYPES_GROUP]);

function categorySeedItems(raw) {
  if (Array.isArray(raw)) return raw;
  if (!raw || typeof raw !== "object") return [];
  const list = raw.items || raw.productTypes || raw.types || raw.children || raw.list;
  if (!Array.isArray(list)) return [];
  return list
    .map((item) => (typeof item === "string" ? { type: item, label: item } : item))
    .filter((item) => item && item.type);
}

function renderBrowseTree() {
  const tree = $("ptBrowseTree");
  tree.innerHTML = "";
  const seed = _ptCategorySeed || {};

  const availableList = (_ptListCache || []).filter((p) => p && p.name);
  const availableSet = new Set(availableList.map((p) => p.name));
  const groups = [];

  const allProductTypeItems = availableList
    .slice()
    .sort((a, b) => String(a.displayName || a.name).localeCompare(String(b.displayName || b.name)))
    .map((pt) => ({ type: pt.name, label: pt.displayName || pt.name }));
  if (allProductTypeItems.length > 0) {
    groups.push({ catName: ALL_PRODUCT_TYPES_GROUP, items: allProductTypeItems });
  }

  const categories = Object.keys(seed).sort();
  for (const catName of categories) {
    const items = categorySeedItems(seed[catName]).filter((item) => {
      if (_ptListCache && _ptListCache.length > 0 && _ptListSource !== "fallback-seed") {
        return availableSet.has(item.type);
      }
      return true;
    });
    if (items.length > 0) groups.push({ catName, items, isShortcut: true });
  }

  if (groups.length === 0) {
    tree.appendChild(el("div", { class: "pt-search-empty" }, "无类目数据"));
    return;
  }

  for (const group of groups) {
    const { catName, items, isShortcut } = group;
    const displayName = isShortcut ? `${catName}（快捷）` : catName;
    const isOpen = _openCategories.has(catName);
    const row = el("div", {
      class: "pt-category-row" + (isOpen ? " is-open" : ""),
      onClick: () => {
        if (_openCategories.has(catName)) _openCategories.delete(catName);
        else _openCategories.add(catName);
        renderBrowseTree();
      }
    }, [
      el("button", {
        class: "pt-category-star",
        type: "button",
        title: "收藏整个类目暂不支持",
        onClick: (e) => e.stopPropagation()
      }, "☆"),
      el("div", { class: "pt-category-name" }, displayName),
      el("div", { class: "pt-category-count" }, `${items.length} 个`),
      el("div", { class: "pt-category-chevron" }, "›")
    ]);
    tree.appendChild(row);

    if (isOpen) {
      const children = el("div", { class: "pt-category-children" });
      for (const item of items) {
        const pt = ptByName(item.type) || { name: item.type, displayName: item.label };
        const fav = isFavorite(pt.name);
        children.appendChild(el("div", {
          class: "pt-leaf-row",
          onClick: () => selectProductType(pt)
        }, [
          el("button", {
            class: "pt-leaf-star" + (fav ? " is-favorite" : ""),
            type: "button",
            title: fav ? "取消收藏" : "添加收藏",
            onClick: (e) => { e.stopPropagation(); toggleFavorite(pt.name); }
          }, fav ? "★" : "☆"),
          el("div", { class: "pt-leaf-name" }, pt.displayName || item.label || pt.name),
          el("div", { class: "pt-leaf-code" }, pt.name)
        ]));
      }
      tree.appendChild(children);
    }
  }
}

const _schemaPrefetchCache = new Map();

function invalidateSchemaSelection() {
  state.schemaLoadGeneration++;
  state.schemaLoading = false;
  const bar = $("draftBar");
  if (bar) { bar.hidden = true; bar.innerHTML = ""; }
}

function listingSchemaPath(productType) {
  const params = new URLSearchParams({
    productType,
    marketplaceId: state.marketplaceId,
    displayLocale: DISPLAY_LOCALE
  });
  if (state.currentShop?.id) params.set("shopId", String(state.currentShop.id));
  return `/listing-schema?${params.toString()}`;
}

function schemaPrefetchKey(productType) {
  // 唯一的 schema 缓存 key 定义 —— 任何读 _schemaPrefetchCache 的地方都必须用它
  // (2026-06-11:曾有第二份漏 shopId 的 key 导致永久 miss)
  return `${productType}:${state.marketplaceId}:${state.currentShop?.id || "_"}:${state.locale}:${DISPLAY_LOCALE}`;
}

async function prefetchSchema(productType) {
  if (!productType || !state.marketplaceId) return;
  const key = schemaPrefetchKey(productType);
  if (_schemaPrefetchCache.has(key)) return;
  const promise = api("GET", listingSchemaPath(productType))
    .catch((err) => { _schemaPrefetchCache.delete(key); throw err; });
  _schemaPrefetchCache.set(key, promise);
}

async function selectProductType(pt) {
  saveDraftNow();
  invalidateSchemaSelection();
  const generation = state.schemaLoadGeneration;
  state.schemaLoading = true;
  state.schemaData = null;
  state.formData = {};
  const initialForm = state.formData;
  state.liveEdit = null; // 手动选 PT = 新建流程,清掉线上编辑态(避免劫持真实提交)
  pt = resolveProductTypeSelection(pt);
  state.productType = pt.name;
  state.productTypeMeta = pt;
  const identity = draftIdentityKey(state.currentShop?.id, state.currentSku, state.marketplaceId, pt.name);
  const locale = state.locale;
  let activeSchema = null;
  const isCurrent = () => generation === state.schemaLoadGeneration
    && identity === draftIdentityKey(state.currentShop?.id, state.currentSku, state.marketplaceId, state.productType)
    && locale === state.locale && state.schemaData === activeSchema && !state.liveEdit
    && (activeSchema !== null || state.formData === initialForm)
    && (state.stage === "form" || state.stage === "validate");
  state.rejectedValuesByField = null;
  state.groupActive = null;
  state.groupOrder = [];
  state.fieldIssues = {};
  state.gtinExemptionRequest = getGtinExemptionRequest();
  state.attrFilter = "required";
  document.querySelectorAll('input[name="attrFilter"]').forEach((radio) => {
    radio.checked = radio.value === state.attrFilter;
  });
  $("formPtName").textContent = pt.displayName || pt.name;
  $("formPtMeta").textContent = pt.name;
  setStage("form");
  $("formBody").innerHTML = formSchemaSkeleton();
  // 并行拉探针必填集(amazon_pt_required,7d DB 缓存)。FastAPI 版 /listing-schema 不再
  // 内嵌 amazonRequired(Node 版有),不拉这条线 state.schemaData.amazonRequired 恒为空,
  // 探针发现的业务必填(model_name/recommended_browse_nodes 等)首轮全部不可见。
  // 不 await:缓存命中毫秒级,缓存缺失时后端要实探 SP-API(数秒),不阻塞表单渲染。
  const requiredPromise = api("GET", `/listing-required?${new URLSearchParams({
    productType: pt.name,
    marketplaceId: state.marketplaceId
  }).toString()}`).catch((err) => {
    console.warn("[listing-required] 探针必填集加载失败(不阻塞):", err.message);
    return null;
  });
  // 已接受口径模板(2026-07-06):从 ACCEPTED 提交 + 在线 listing 学来的 (PT, 站点)
  // 枚举类多数值(audience/condition_type 等)。与 schema 并行拉(纯 DB 读,不加等待);
  // 枚举兜底优先用它,替代盲选 enums[0](B2B 事故的学习层根治)。
  state.acceptedPatterns = null;
  const patternsPromise = api("GET", `/pt-accepted-patterns?${new URLSearchParams({
    productType: pt.name,
    marketplaceId: state.marketplaceId
  }).toString()}`).catch((err) => {
    console.warn("[accepted-patterns] 口径模板加载失败(不阻塞):", err.message);
    return null;
  });
  // 类目字段填充率(2026-07-24 端到端学习·字段层):该 (PT, 站点) 上线样本里每个属性
  // 被填的比例(样本 = ACCEPTED 提交 + 在线 listing 反填)。右侧建议来源面板据此提示
  // 「该类目上线的 listing 都填了哪些字段」。纯 DB 读,不阻塞表单。
  state.fieldUsage = null;
  api("GET", `/pt-field-usage?${new URLSearchParams({
    productType: pt.name,
    marketplaceId: state.marketplaceId
  }).toString()}`).then((r) => {
    if (!isCurrent()) return;
    if (r && r.ok) state.fieldUsage = r;
  }).catch((err) => {
    console.warn("[field-usage] 填充率加载失败(不阻塞):", err.message);
  });
  try {
    const prefetch = _schemaPrefetchCache.get(schemaPrefetchKey(pt.name));
    const data = await (prefetch || api("GET", listingSchemaPath(pt.name)));
    if (!isCurrent()) return;
    const patterns = await patternsPromise;
    if (!isCurrent()) return;
    activeSchema = data;
    state.schemaData = data;
    state.acceptedPatterns = patterns;
    requiredPromise.then((req) => {
      if (!req || !isCurrent()) return;
      // 拒绝值记忆:该类目历史上被亚马逊 100095/90244 拒过的值,本地校验拦截重犯
      state.rejectedValuesByField = req.rejectedValues || null;
      if (!Array.isArray(req.required) || req.required.length === 0) return;
      const merged = new Set([...(data.amazonRequired || []), ...req.required]);
      if (merged.size === (data.amazonRequired || []).length) return;
      data.amazonRequired = [...merged];
      data.amazonRequiredSource = req.source;
      applyRuntimeRequiredDefaults();
      renderSchemaForm();
      toast(`Amazon 必填集已加载:${req.required.length} 个 (${req.source === "cache" ? "缓存" : req.source === "stale-cache" ? "过期缓存兜底" : "Amazon 实探"})`, "info");
    });
    initFormDataFromContext();
    // Initialization is synchronous from here: restore only after the winning schema is installed.
    state.schemaLoading = false;
    tryLoadDraft();
    state.gtinExemptionRequest = getGtinExemptionRequest();
    normalizeFormDataAfterSchemaLoad();
    if (state.competitor) {
      const compApplied = applyCompetitorAttrs();
      if (compApplied > 0) {
        sanitizeEnumDefaults();
        reconcileFieldSourcesWithFormData();
      }
    }
    refreshConditionalRequired();
    fillRequiredKnownDefaults();
    fillRequiredDefaultsFromRenderedFields();
    ensureRequiredPackageDefaults();
    sanitizeEnumDefaults();
    reconcileFieldSourcesWithFormData();
    renderSchemaForm();
    maybeOfferDraft();
    const reqInfo = data.amazonRequired?.length
      ? ` · 必填 ${data.amazonRequired.length} 个 (${data.amazonRequiredSource === "cache" ? "缓存" : "Amazon 实探"})`
      : "";
    toast(`Schema 加载完成 (${data.source})${reqInfo}`, "success");
    void loadSupplierFacts(true);
  } catch (error) {
    if (!isCurrent()) return;
    toast("加载 schema 失败:" + error.message, "error");
    const rawName = escapeHtmlText(pt.name || "");
    const displayName = escapeHtmlText(pt.displayName || "");
    const codeHint = /^[A-Z0-9_]+$/.test(String(pt.name || ""))
      ? ""
      : `<p style="margin-top:12px;color:var(--color-text-tertiary);">注意:${rawName || displayName} 看起来像 Amazon 前台类目展示名，不是 SP-API Product Type code。请点卡片里 <code>PT ...</code> 后面的代码，例如 <code>HAIRBAND</code>。</p>`;
    $("formBody").innerHTML = `<div class="stage-empty"><h3>加载失败</h3><p>${escapeHtmlText(error.message)}</p>${codeHint}<p style="margin-top:12px;color:var(--color-text-tertiary);">提示:请先重试；如果持续失败，请检查 SP-API 凭据、网络连接和本地 schema 缓存。</p></div>`;
  } finally {
    if (generation === state.schemaLoadGeneration) state.schemaLoading = false;
  }
}

function isAttrRequiredForCreate(attr) {
  if (!attr) return false;
  if (LISTING_CREATE_OPTIONAL.has(attr) || LISTING_CREATE_HIDDEN.has(attr)) return false;
  const optionalPt = state.schemaData?.productType || state.productType;
  if (optionalPt && PT_SPECIFIC_OPTIONAL[optionalPt]?.includes(attr)) return false;
  const schema = state.schemaData?.schema || {};
  if (isHighlightsSchemaAttr(attr)) return true;
  if (REQUIRED_WHEN_SCHEMA_PRESENT.has(attr) && schema.properties?.[attr]) return true;
  if (Array.isArray(schema.required) && schema.required.includes(attr)) return true;
  const liveRequired = state.schemaData?.amazonRequired;
  if (Array.isArray(liveRequired) && liveRequired.includes(attr)) return true;
  if (AMAZON_REQUIRED_NAMES.has(attr)) return true;
  const pt = state.schemaData?.productType || state.productType;
  if (pt && PT_SPECIFIC_REQUIRED[pt]?.includes(attr)) return true;
  if (_conditionalRequiredCache && _conditionalRequiredCache.has(attr)) return true;
  return false;
}

function setIfRequiredAttr(name, value) {
  const allProps = state.schemaData?.schema?.properties || {};
  if (!allProps[name]) return;
  if (!isAttrRequiredForCreate(name)) return;
  setIfEmpty(name, value);
}

function requiredAttrNamesForCreate() {
  const schema = state.schemaData?.schema || {};
  const pt = state.schemaData?.productType || state.productType;
  const names = new Set();
  for (const name of schema.required || []) names.add(name);
  for (const name of state.schemaData?.amazonRequired || []) names.add(name);
  for (const name of AMAZON_REQUIRED_NAMES) names.add(name);
  for (const name of REQUIRED_WHEN_SCHEMA_PRESENT) {
    if (schema.properties?.[name]) names.add(name);
  }
  for (const name of schemaHighlightAttrNames()) names.add(name);
  for (const name of (pt && PT_SPECIFIC_REQUIRED[pt] ? PT_SPECIFIC_REQUIRED[pt] : [])) names.add(name);
  if (_conditionalRequiredCache) {
    for (const name of _conditionalRequiredCache) names.add(name);
  }
  for (const name of [...names]) {
    if (LISTING_CREATE_OPTIONAL.has(name) || LISTING_CREATE_HIDDEN.has(name)) names.delete(name);
  }
  return names;
}

function formDataSnapshot() {
  const out = new Map();
  for (const key of Object.keys(state.formData || {})) {
    try {
      out.set(key, JSON.stringify(state.formData[key]));
    } catch {
      out.set(key, String(state.formData[key]));
    }
  }
  return out;
}

function changedFormDataKeys(before) {
  const keys = new Set([...before.keys(), ...Object.keys(state.formData || {})]);
  const changed = [];
  for (const key of keys) {
    let now;
    try {
      now = JSON.stringify(state.formData[key]);
    } catch {
      now = String(state.formData[key]);
    }
    if (before.get(key) !== now) changed.push(key);
  }
  return changed.filter((key) => hasValue(state.formData[key]));
}

function defaultFulfillmentAvailabilityValue(schema) {
  const props = schema?.items?.properties || {};
  const channelEnum = extractEnumOptions(props.fulfillment_channel_code) || [];
  return [{
    fulfillment_channel_code: channelEnum.length > 0
      ? fbaChannelForMarketplace(state.marketplaceId, channelEnum)
      : "DEFAULT",
    marketplace_id: state.marketplaceId
  }];
}

function knownMeasurement(value, unitSchema, kind) {
  if (!Number.isFinite(Number(value)) || !(Number(value) > 0)) return null;
  const ratios = kind === "weight"
    ? { grams: 1, kilograms: 0.001, ounces: 1 / 28.349523125, pounds: 1 / 453.59237 }
    : { centimeters: 1, millimeters: 10, meters: 0.01, inches: 1 / 2.54 };
  const enums = extractEnumInfo(unitSchema || {}).enums || [];
  const unit = Object.keys(ratios).find(u => !enums.length || enums.includes(u));
  return unit ? { value: Number((Number(value) * ratios[unit]).toFixed(6)), unit } : null;
}

function defaultDimensionsAttributeValue(attr, schema) {
  if (attr !== "item_package_dimensions") return null;
  const measured = state.currentProduct?.dimensions || {};
  if (![measured.lengthCm, measured.widthCm, measured.heightCm].every(v => Number(v) > 0)) return null;
  const props = schema?.items?.properties || {};
  const item = { marketplace_id: state.marketplaceId };
  let wrote = false;
  for (const [key, subSchema] of Object.entries(props)) {
    if (!subSchema?.properties?.value || !subSchema?.properties?.unit) continue;
    const dim = state.currentProduct?.dimensions || {};
    const byKey = key === "length" ? dim.lengthCm : key === "width" ? dim.widthCm : key === "height" ? dim.heightCm : null;
    if (!(Number(byKey) > 0)) return null;
    item[key] = knownMeasurement(byKey, subSchema.properties.unit, "length");
    if (!item[key]) return null;
    wrote = true;
  }
  return wrote ? [item] : null;
}

function isMaterialLikeAttr(attr) {
  return /(^|_)(material|fabric|lining)(_|$)/i.test(String(attr || ""));
}

function canonicalDefaultEnumValue(value, valueSchema) {
  const translated = translateToCanonicalEnum(value, valueSchema || {});
  return translated || value;
}

function defaultValueForRequiredAttribute(attr, schema) {
  if (PROCUREMENT_FACT_ATTRS.has(attr)) return null;
  const p = state.currentProduct || {};
  const fs = state.currentFeishu?.data || {};
  const parsedCopy = state.currentFeishu?.parsedCopy || null;
  const packCount = packCountForCurrentSku();
  // 默认售卖价:优先用运营开发表填的「建议售价」(fs_data.suggested_price,已是研究定过的目标售价,
  // 与上传的站点币种一致);取不到再回落到 成本×0.13×3.5 的粗估。运营仍可改;若不改,提交前
  // 「价格误上线」守卫照常弹确认框。
  const _suggestedSell = Number(fs.suggestedPrice);
  const _draftSellPrice =
    (Number.isFinite(_suggestedSell) && _suggestedSell > 0)
      ? Number(_suggestedSell.toFixed(2))
      : (((p.purchaseCost || p.cg_price || 0) > 0)
          ? Number(((p.purchaseCost || p.cg_price) * 0.13 * 3.5).toFixed(2))
          : null);
  // 商品亮点(Amazon 2026):属性 key 因站点/类目而异,按标签/名识别,用解析出的 highlights 预填
  if (isHighlightsField({ title: schema?.title, name: attr })) return parsedCopy?.highlights || "";
  switch (attr) {
    case "item_name": return normalizeItemNameValue(
      [fs.finalTitle, fs.aiTitle, parsedCopy?.seoTitle].find((value) => String(value || "").trim()) || ""
    );
    case "product_description": return fs.finalDescription || parsedCopy?.description || "";
    case "generic_keyword": return fs.finalKeywords || fs.searchTerms || parsedCopy?.searchTerms || parsedCopy?.seoKeywords || "";
    case "bullet_point": {
      const bullets = Array.isArray(parsedCopy?.bullets) && parsedCopy.bullets.length ? parsedCopy.bullets : splitTextList(fs.finalBullets);
      return bullets.length ? bullets.slice(0, 5) : null;
    }
    case "brand":
    case "manufacturer": return defaultBrandValueForCurrentSchema(attr) || p.brandName || p.brand_name || "";
    case "model_name":
    case "model_number":
    case "part_number": return p.spu || state.currentSku || "";
    case "country_of_origin": return "CN";
    case "condition_type": return "new_new";
    case "power_plug_type": return "no_plug";
    case "batteries_required":
    case "batteries_included":
    case "is_fragile":
    case "is_assembly_required":
    case "is_expiration_dated_product": return false;
    case "supplier_declared_dg_hz_regulation": return "not_applicable";
    case "warranty_description": return "No warranty";
    case "included_components": return "No components";
    case "number_of_items": return packCount;
    case "number_of_boxes": return 1;
    case "unit_count": return [unitCountFormValue(packCount)];
    case "fulfillment_availability": return defaultFulfillmentAvailabilityValue(schema);
    case "main_product_image_locator": return artworkOnlyImages()[0] || null;  // 只默认美工出图(2026-07-24)
    case "color": return deriveColor({ competitor: state.competitor, title: fs.finalTitle, productName: p.productName || p.product_name }) || null;
    case "purchasable_offer": {
      const dv = _draftSellPrice;
      if (!(dv > 0)) return null;
      // 记下「系统默认价」(建议售价 或 成本粗估)——提交时比对售价是否仍是这个未经运营确认的默认值
      // (价格误上线根治,每次重建表单都会重算,故运营的编辑被切类目冲掉后、提交前的守卫仍能识别出「又是默认价」)
      state.autoDefaultPriceValue = dv;
      return buildPurchasableOfferDraft(schema, dv, defaultCurrencyForMarketplace());
    }
    case "list_price": {
      const dv = _draftSellPrice;
      if (!(dv > 0)) return null;
      const props = schema?.items?.properties || {};
      const numKey = findNumericKey(props) || "value";
      return [{ marketplace_id: state.marketplaceId, currency: defaultCurrencyForMarketplace(), [numKey]: dv }];
    }
    default: break;
  }

  const pattern = detectFieldPattern(schema, attr);
  if (pattern === "measurement") return null;
  if (pattern === "dimensions") return defaultDimensionsAttributeValue(attr, schema);
  if (isMaterialLikeAttr(attr)) return materialDefaultForCurrentProduct(schema);
  if (schema?.type === "boolean") return false;
  const valueSchema = schema?.items?.properties?.value || schema?.items || schema;
  const enumInfo = extractEnumInfo(valueSchema || {});
  if (enumInfo.enums && enumInfo.enums.length > 0) return canonicalDefaultEnumValue(enumInfo.enums[0], valueSchema);
  if (valueSchema?.type === "boolean") return false;
  if (valueSchema?.type === "number" || valueSchema?.type === "integer") return 1;
  return null;
}

function fillRequiredKnownDefaults() {
  const allProps = state.schemaData?.schema?.properties || {};
  for (const attr of requiredAttrNamesForCreate()) {
    const schema = allProps[attr];
    if (!schema) continue;
    if (attr === "capacity") {
      state.formData.capacity = ensureCapacityFormValue(state.formData.capacity, schema);
      recordCompetitorDefaultSourceIfApplicable("capacity", state.formData.capacity);
      continue;
    }
    if (hasValue(state.formData[attr])) continue;
    const value = defaultValueForRequiredAttribute(attr, schema);
    if (hasValue(value)) {
      state.formData[attr] = value;
      recordCompetitorDefaultSourceIfApplicable(attr, value);
    }
  }
}

function fillRequiredDefaultsFromRenderedFields() {
  if (!state.schemaData?.schema) return [];
  const before = formDataSnapshot();
  const allProps = state.schemaData.schema.properties || {};
  const groups = computeGroupedFields(state.schemaData);
  for (const group of groups) {
    for (const field of group.fields || []) {
      if (!isRequiredField(field)) continue;
      const attr = field.name;
      if (!attr || hasValue(state.formData[attr])) continue;
      const schema = allProps[attr] || field.schema;
      if (!schema) continue;
      if (attr === "capacity") {
        state.formData.capacity = ensureCapacityFormValue(state.formData.capacity, schema);
        recordCompetitorDefaultSourceIfApplicable("capacity", state.formData.capacity);
        continue;
      }
      const value = defaultValueForRequiredAttribute(attr, schema);
      if (hasValue(value)) {
        state.formData[attr] = value;
        recordCompetitorDefaultSourceIfApplicable(attr, value);
      }
    }
  }
  ensureRequiredPackageDefaults();
  sanitizeEnumDefaults();
  reconcileFieldSourcesWithFormData();
  return changedFormDataKeys(before);
}

function ensureRequiredPackageDefaults() {
  const allProps = state.schemaData?.schema?.properties || {};
  const dim = state.currentProduct?.dimensions || {};
  const pt = state.schemaData?.productType || state.productType;
  const lateDefaults = {
    power_plug_type: "no_plug",
    batteries_required: false,
    batteries_included: false,
    supplier_declared_dg_hz_regulation: "not_applicable",
    is_fragile: false,
    is_assembly_required: false,
    is_expiration_dated_product: false
  };
  for (const [name, value] of Object.entries(lateDefaults)) {
    if (allProps[name] && isAttrRequiredForCreate(name) && !hasValue(state.formData[name])) {
      state.formData[name] = value;
    }
  }
  // Only known packaging measurements; unknown item/net measurements remain empty.
  if (allProps.item_package_dimensions && isAttrRequiredForCreate("item_package_dimensions") && !hasValue(state.formData.item_package_dimensions)) {
    const known = defaultDimensionsAttributeValue("item_package_dimensions", allProps.item_package_dimensions);
    if (known) state.formData.item_package_dimensions = known;
  }
  if (allProps.item_package_weight && dim.grossWeightG > 0 && isAttrRequiredForCreate("item_package_weight") && !hasValue(state.formData.item_package_weight)) {
    const measured = knownMeasurement(dim.grossWeightG, allProps.item_package_weight.items?.properties?.unit, "weight");
    if (measured) state.formData.item_package_weight = [{ marketplace_id: state.marketplaceId, ...measured }];
  }
  if (allProps.capacity && (isAttrRequiredForCreate("capacity") || pt === "MEAL_HOLDER")) {
    state.formData.capacity = ensureCapacityFormValue(state.formData.capacity, allProps.capacity);
    recordCompetitorDefaultSourceIfApplicable("capacity", state.formData.capacity);
  }
}

function ensureCapacityFormValue(current, schema) {
  const unit = preferredCapacityUnit(schema);
  const fallbackValue = capacityDefaultForCurrentProduct() || 7;
  const normalizeItem = (item) => {
    if (item && typeof item === "object" && !Array.isArray(item)) {
      return {
        marketplace_id: item.marketplace_id || state.marketplaceId,
        value: Number(item.value) > 0 ? Number(item.value) : fallbackValue,
        unit: item.unit || unit
      };
    }
    const numeric = Number(item);
    return {
      marketplace_id: state.marketplaceId,
      value: Number.isFinite(numeric) && numeric > 0 ? numeric : fallbackValue,
      unit
    };
  };
  if (Array.isArray(current) && current.length > 0) {
    return current.map(normalizeItem);
  }
  if (hasValue(current)) return [normalizeItem(current)];
  return [normalizeItem(null)];
}

function preferredCapacityUnit(schema) {
  const unitSchema = schema?.items?.properties?.unit;
  const enums = extractEnumInfo(unitSchema || {}).enums || [];
  return enums.includes("liters")
    ? "liters"
    : (enums.includes("milliliters") ? "milliliters" : (enums[0] ? canonicalDefaultEnumValue(enums[0], unitSchema) : "liters"));
}

function capacityDefaultForCurrentProduct() {
  const p = state.currentProduct || {};
  const fs = state.currentFeishu?.data || {};
  const comp = state.competitor || {};
  const parts = [
    fs.finalTitle,
    p.productName || p.product_name,
    comp.title,
    comp.description,
    ...Object.values(comp.productInfo || {}),
    ...Object.values(comp.productDetails || {})
  ];
  const text = String(parts.filter(Boolean).join(" "));
  const m = text.match(/(\d+(?:\.\d+)?)\s*(?:l|liters?|litres?|\u5347)\b/i);
  if (!m) return null;
  const value = Number(m[1]);
  return Number.isFinite(value) && value > 0 ? value : null;
}

function normalizePtMatchText(value) {
  return String(value || "")
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/&/g, " and ")
    .replace(/[^a-z0-9]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function competitorDefaultText() {
  const comp = state.competitor || {};
  if (!comp || Object.keys(comp).length === 0) return "";
  return normalizePtMatchText([
    comp.title,
    comp.description,
    ...Object.values(comp.productInfo || {}),
    ...Object.values(comp.productDetails || {})
  ].filter(Boolean).join(" "));
}

function capacityDefaultFromCompetitorProduct() {
  const text = competitorDefaultText();
  if (!text) return null;
  const m = text.match(/(\d+(?:\.\d+)?)\s*(?:l|liters?|litres?|\u5347)\b/i);
  if (!m) return null;
  const value = Number(m[1]);
  return Number.isFinite(value) && value > 0 ? value : null;
}

function competitorTextSuggestsMaterialValue(value) {
  const text = competitorDefaultText();
  if (!text) return false;
  const canonical = localizedAmazonValueToCanonical(value) || String(value || "").trim();
  const rules = [
    ["Aluminum", /aluminum|aluminium|foil/],
    ["Polyester", /polyester|oxford/],
    ["Cotton", /cotton|pearl\s+cotton/],
    ["Foam", /foam/],
    ["Plastic", /plastic/]
  ];
  return rules.some(([candidate, re]) => canonical.toLowerCase() === candidate.toLowerCase() && re.test(text));
}

function recordCompetitorDefaultSourceIfApplicable(attr, value) {
  if (!state.competitor) return;
  if (attr === "capacity" && capacityDefaultFromCompetitorProduct()) {
    recordFieldSource(attr, "competitor", "竞品容量");
    return;
  }
  if (isMaterialLikeAttr(attr) && competitorTextSuggestsMaterialValue(scalarFormValue(value))) {
    recordFieldSource(attr, "competitor", "竞品材质");
  }
}

function materialDefaultForCurrentProduct(schema) {
  const valueSchema = schema?.items?.properties?.value;
  const enums = extractEnumInfo(valueSchema || {}).enums || [];
  const allowsFreeString = schemaAllowsFreeString(valueSchema);
  const p = state.currentProduct || {};
  const fs = state.currentFeishu?.data || {};
  const comp = state.competitor || {};
  const text = normalizePtMatchText([
    fs.finalTitle,
    fs.finalDescription,
    p.productName || p.product_name,
    comp.title,
    comp.description,
    ...Object.values(comp.productInfo || {}),
    ...Object.values(comp.productDetails || {})
  ].filter(Boolean).join(" "));
  const candidates = [];
  if (/aluminum|aluminium|foil/.test(text)) candidates.push("Aluminum");
  if (/polyester|oxford/.test(text)) candidates.push("Polyester");
  if (/cotton|pearl\s+cotton/.test(text)) candidates.push("Cotton");
  if (/foam/.test(text)) candidates.push("Foam");
  candidates.push("Plastic");
  if (allowsFreeString) return candidates[0];
  for (const value of candidates) {
    const localized = enumValueForCanonicalCandidate(value, enums);
    if (localized !== undefined) return localized;
  }
  return enums[0] || candidates[0] || "Plastic";
}

function enumValueForCanonicalCandidate(value, enums) {
  const canonical = localizedAmazonValueToCanonical(value) || String(value || "").trim();
  if (!canonical) return undefined;
  if (!Array.isArray(enums) || enums.length === 0) return canonical;
  const exact = enums.find((e) => String(e) === canonical);
  if (exact !== undefined) return exact;
  const fuzzy = enums.find((e) => String(e).toLowerCase() === canonical.toLowerCase());
  if (fuzzy !== undefined) return fuzzy;
  const localized = enums.find((e) => localizedAmazonValueToCanonical(e) === canonical);
  if (localized !== undefined) return localized;
  return undefined;
}

// ============================================================
// Form data initialization from current context (sku/product/feishu)
// ============================================================
function initFormDataFromContext() {
  const p = state.currentProduct || {};
  const fs = state.currentFeishu?.data || {};
  const parsedCopy = state.currentFeishu?.parsedCopy || null;
  state.formData = {};
  state.fieldSources = {};
  // Map known sources to common attributes — best-effort, user can override
  setIfEmpty("item_name", fs.finalTitle || fs.aiTitle || parsedCopy?.seoTitle);
  setIfEmpty("product_description", fs.finalDescription || parsedCopy?.description);
  setIfEmpty("generic_keyword", fs.finalKeywords || fs.searchTerms || parsedCopy?.searchTerms || parsedCopy?.seoKeywords);
  const bullets = Array.isArray(parsedCopy?.bullets) && parsedCopy.bullets.length
    ? parsedCopy.bullets
    : splitTextList(fs.finalBullets);
  if (bullets.length) setIfEmpty("bullet_point", bullets.slice(0, 5));
  // Brand priority: shop's most-used brand > MySQL/工厂 brand. A SKU listed under
  // shop DEMO-A3D7-UK must use one of DEMO-A3D7-UK's existing brands (Vervora / Bryndo / ...);
  // 工厂 brandName is often internal and won't match the Amazon storefront brand.
  const shopBrand = defaultBrandValueForCurrentSchema("brand") || "";
  const brand = shopBrand || p.brandName || p.brand_name;
  setIfEmpty("brand", brand);
  setIfEmpty("manufacturer", brand);
  setIfEmpty("model_name", p.spu);
  // model_number: Amazon UI often requires it. Use SPU if available, else SKU.
  // SPU is the factory's product master ID; SKU is the seller's variant ID.
  setIfEmpty("model_number", p.spu || state.currentSku);
  // part_number: same fallback (Amazon treats these as parallel identifiers)
  setIfEmpty("part_number", p.spu || state.currentSku);
  // Amazon's country_of_origin enum is ISO-3166 alpha-2 codes (CN, US, DE, ...),
  // NOT English names. Filling "China" causes the UI to silently fall back to
  // the enum's first option (GB) while formData keeps the invalid value, and
  // Amazon rejects with 90244 ("CHINA 不是受理值").
  setIfEmpty("country_of_origin", "CN");
  setIfEmpty("condition_type", "new_new");
  // Match Amazon UI defaults: non-electrical, no batteries unless user changes.
  // These mirror the same assumptions our /api/listing-required probe makes.
  setIfRequiredAttr("power_plug_type", "no_plug");
  setIfRequiredAttr("batteries_required", false);
  setIfRequiredAttr("batteries_included", false);
  // Hazmat / dangerous goods regulation — 90%+ of our SKUs (home/textiles/
  // accessories) are non-hazmat. Default to "not_applicable" to save the
  // operator from picking it on every listing; if the PT actually requires
  // hazmat data, Amazon will reject and the operator overrides via the UI.
  setIfRequiredAttr("supplier_declared_dg_hz_regulation", "not_applicable");
  setIfRequiredAttr("warranty_description", "No warranty");
  setIfRequiredAttr("is_fragile", false);
  setIfRequiredAttr("is_assembly_required", false);
  setIfRequiredAttr("is_expiration_dated_product", false);

  // Included components: Amazon Seller Central UI defaults this to "No components"
  // when the seller doesn't add anything. Mirror that — saves another required *
  // for the vast majority of SKUs (pillow covers, tights, single-piece items).
  setIfRequiredAttr("included_components", "No components");

  // Pack count / unit count: derive from title text like "2 Pack", "Set of 2",
  // "2pcs", "2 Pairs", "2件", etc. Many PTs (OUTDOOR_LIVING, KITCHEN, ...) require
  // number_of_items / unit_count and the user shouldn't have to retype what's
  // already in the title.
  const packCount = packCountForCurrentSku();
  setIfRequiredAttr("number_of_items", packCount);
  setIfRequiredAttr("number_of_boxes", 1);
  // unit_count: items.required=["value"], but Amazon Seller Central UI ALSO shows
  // 单位计数类型 (type). Do not hardcode "count": some PT/locale schemas label
  // that same idea with a different enum value, and Amazon rejects non-enum input.
  if (isAttrRequiredForCreate("unit_count")) setIfEmpty("unit_count", [unitCountFormValue(packCount)]);

  // Color: prefer competitor's normalized Colour, then parse from title, fallback
  // to "Multicolor" (safe for floral / multi-pattern items which is most of our
  // catalog). Amazon accepts free-form string; per-PT enum is rare for color.
  const colorGuess = deriveColor({
    competitor: state.competitor,
    title: fs.finalTitle,
    productName: p.productName || p.product_name
  });
  if (colorGuess) setIfEmpty("color", colorGuess);

  // GTIN exemption: most of our SKUs don't have EAN/UPC. Setting this flag tells
  // Amazon "I'm a Brand-Registry seller, skip the GTIN requirement". If the schema
  // supports the flag AND the user didn't fill externally_assigned_product_identifier,
  // we send the exemption at submit time (formDataToAttributes handles it).
  // Don't set in formData here so the UI doesn't display this internal-only flag.

  // Known package dimensions only. Missing axes stay missing for procurement lookup.
  const dim = p.dimensions || {};
  const anyDim = [dim.lengthCm, dim.widthCm, dim.heightCm].every(v => Number(v) > 0);
  if (anyDim) {
    const known = defaultDimensionsAttributeValue("item_package_dimensions", state.schemaData?.schema?.properties?.item_package_dimensions);
    if (known) setIfEmpty("item_package_dimensions", known);
  }
  // Lingxing stores gross grams; never reuse them as net item weight.
  const packageWeightG = dim.grossWeightG > 0
    ? Number(dim.grossWeightG)
    : null;
  if (packageWeightG) {
    const measured = knownMeasurement(packageWeightG, state.schemaData?.schema?.properties?.item_package_weight?.items?.properties?.unit, "weight");
    if (measured) setIfEmpty("item_package_weight", [{ marketplace_id: state.marketplaceId, ...measured }]);
  }
  // Default fulfillment channel = FBA (亚马逊配送). 90%+ of our SKUs run on
  // FBA; defaulting to FBM forced the operator to flip the radio on every
  // listing. The marketplace-specific enum is resolved against the PT's actual
  // schema enum so we never write a value Amazon will silently suppress.
  const fulfillProps = state.schemaData?.schema?.properties?.fulfillment_availability?.items?.properties || {};
  const channelEnum = extractEnumOptions(fulfillProps.fulfillment_channel_code) || [];
  const defaultFbaCh = channelEnum.length > 0
    ? fbaChannelForMarketplace(state.marketplaceId, channelEnum)
    : null;
  setIfEmpty("fulfillment_availability", [{
    fulfillment_channel_code: defaultFbaCh || "DEFAULT",
    marketplace_id: state.marketplaceId
  }]);
  // Default price draft: cost × 0.13 (markup) × 3.5 → rough listing price; user adjusts.
  // CRITICAL: the price sub-key varies per Product Type:
  //   - DECORATIVE_PILLOW_COVER.list_price → value_with_tax (含税价)
  //   - some other PTs      .list_price → value
  //   - sometimes           .list_price → amount
  // We read the schema to find the numeric sub-key dynamically — using a hardcoded
  // "value" caused Amazon to reject with 99022 ("value_with_tax 字段没有足够的值").
  // 默认售卖价:优先「建议售价」(fs_data.suggested_price,运营开发表填的目标售价),回落 成本×0.13×3.5 粗估
  const _sugSell = Number(state.currentFeishu?.data?.suggestedPrice);
  const cost = p.purchaseCost || p.cg_price || 0;
  const draftPrice = (Number.isFinite(_sugSell) && _sugSell > 0)
    ? Number(_sugSell.toFixed(2))
    : (cost > 0 ? Number((cost * 0.13 * 3.5).toFixed(2)) : 0);
  if (draftPrice > 0) {
    const cur = defaultCurrencyForMarketplace();
    const allProps = state.schemaData?.schema?.properties || {};
    const offerDraft = buildPurchasableOfferDraft(allProps.purchasable_offer, draftPrice, cur);
    if (offerDraft) setIfEmpty("purchasable_offer", offerDraft);
    const lpProps = allProps.list_price?.items?.properties || {};
    const lpNumKey = findNumericKey(lpProps) || "value";
    setIfEmpty("list_price", [{
      marketplace_id: state.marketplaceId,
      currency: cur,
      [lpNumKey]: draftPrice
    }]);
  }

  // 图片自动入列只用美工出图(2026-07-24 运营定):商品图/文案库附图/工厂图不再
  // 自动占槽(留在候选图库里手动点选)—— 之前混入的工厂详情图常不合规,占了槽还要逐张删。
  const artworkImgs = artworkOnlyImages();
  if (artworkImgs.length > 0) {
    setIfEmpty("main_product_image_locator", artworkImgs[0]);
    artworkImgs.slice(1, 9).forEach((url, idx) => {
      setIfEmpty(`other_product_image_locator_${idx + 1}`, url);
    });
  }

  const initCompApplied = applyCompetitorAttrs();
  if (initCompApplied > 0) sanitizeEnumDefaults();

  // Auto-default required enum fields to their first valid option so the
  // operator doesn't have to manually pick every dropdown to satisfy Amazon's
  // runtime validator. Operators were repeatedly hitting "Verschlussart fehlt"
  // / "Empfohlene Browse Nodes fehlt" because they left these dropdowns
  // unfilled, not because the submission shape was wrong. Default to first
  // enum value — a reasonable Amazon-suggested choice; operator can change.
  //
  // Only applies to:
  //   - Fields in state.amazonRequired (probe-derived "Amazon UI required")
  //   - Fields with a strict enum (>= 1 option) at the appropriate path
  //   - Field not already filled in formData
  // For nested array-of-object fields (closure → type, size_info → display_name,
  // outer/inner → material), defaults to the first enum at that nested path.
  applyCompetitorBrowseNodeDefault();
  fillRequiredEnumDefaults();
  applySafetyComplianceDefaults();
  // Sanity sweep: if any scalar default we just set is NOT in its schema's
  // enum, clear it. Silent enum mismatches (e.g. country_of_origin="China"
  // when enum is ["CN","US",...]) make the UI show the first enum option
  // while formData keeps the bad value → Amazon rejects on submit.
  sanitizeEnumDefaults();
  reconcileFieldSourcesWithFormData();

  // FORCE-clean product_description regardless of source. setIfEmpty only
  // scrubs on first write; legacy values already in state.formData (loaded
  // from draft or set earlier) need a separate sweep — otherwise the textarea
  // still shows "Product Description📝 Produktmerkmale ..." pre-fix forever.
  if (typeof state.formData.product_description === "string") {
    state.formData.product_description = normalizeDescriptionForEditor(state.formData.product_description);
  }

  // If competitor data was already scraped (e.g. operator came back to change
  // the PT), apply its attributes immediately. The autoFetchCompetitor path
  // also calls this after async fetch, so both ordering scenarios are covered.
  const compApplied = applyCompetitorAttrs();
  if (compApplied > 0) {
    applySafetyComplianceDefaults();
    sanitizeEnumDefaults();
    reconcileFieldSourcesWithFormData();
  }

  // Build per-field suggestion map
  state.suggestions = buildSuggestions(p, fs, state.competitor);
}

function sanitizeEnumDefaults() {
  const allProps = state.schemaData?.schema?.properties || {};
  for (const [k, val] of Object.entries(state.formData)) {
    // brand/manufacturer 的枚举是"卖家相关"的,而 schema 缓存按(类目×站点)共享,
    // 拿到的可能是同站点另一家店的品牌白名单 —— 本店合法品牌(如 Oryven,
    // 卖家后台实证可建)会被误清,这两个字段不做枚举清洗(2026-06-11)。
    if (k === "brand" || k === "manufacturer") continue;
    const schema = allProps[k];
    if (!schema) continue;
    const valueSchema = schema.items?.properties?.value;
    if (!valueSchema) continue;
    const enumInfo = extractEnumInfo(valueSchema);
    if (!enumInfo.enums || enumInfo.enums.length === 0) continue;
    // For amazon-attribute pattern, formData[k] is a scalar (string/number/bool)
    if (typeof val === "string" || typeof val === "number" || typeof val === "boolean") {
      if (!enumInfo.enums.includes(val)) {
        const localized = enumValueForCanonicalCandidate(val, enumInfo.enums);
        if (localized !== undefined) {
          state.formData[k] = localized;
          continue;
        }
        console.warn(`[init-sanity] ${k} default "${val}" not in enum [${enumInfo.enums.slice(0, 5).join(",")}...], clearing`);
        delete state.formData[k];
      }
    }
  }
}

function normalizeFormDataAfterSchemaLoad() {
  normalizeItemNameInFormData();
  scrubExternalProductIdentifierDraft();
  applyCompetitorBrowseNodeDefault();
  fillRequiredEnumDefaults();
  applySafetyComplianceDefaults();
  sanitizeEnumDefaults();
  normalizeBrandFieldsAfterSchemaLoad();
}

function normalizeBrandFieldsAfterSchemaLoad() {
  const brandSchema = state.schemaData?.schema?.properties?.brand;
  if (!brandSchema) return;
  const { options } = brandOptionsForFieldSchema(brandSchema);
  if (options.length === 0) return;

  const enumInfo = valueEnumInfoForAmazonAttribute(brandSchema);
  const enumValues = Array.isArray(enumInfo.enums) ? enumInfo.enums : [];
  const current = String(scalarFormValue(state.formData.brand) || "");
  const currentAllowed = enumValues.length === 0
    ? hasValue(current)
    : Boolean(findCanonicalEnumValue(current, enumValues));

  const nextBrand = currentAllowed
    ? (findCanonicalEnumValue(current, enumValues) || current)
    : options[0].value;

  if (!nextBrand) return;
  state.formData.brand = nextBrand;

  const manufacturerSchema = state.schemaData?.schema?.properties?.manufacturer;
  if (manufacturerSchema) {
    // Only auto-fill manufacturer from brand when nextBrand is actually selectable
    // in the manufacturer dropdown — otherwise the MF dropdown silently shows the
    // empty placeholder (brand & manufacturer have independent enum + shop-brand
    // option lists, e.g. brand may be enum-constrained to "Thrynexon" while MF has
    // no enum and offers shop history ["Jokureao", "Gerrit"]). When mismatched,
    // leave the user to pick from MF's own dropdown.
    if (brandValueIsSelectableForSchema(nextBrand, manufacturerSchema)) {
      state.formData.manufacturer = nextBrand;
    } else {
      // Pre-fill MF with its own first valid option so the field doesn't render
      // as "empty placeholder" out of the box.
      const mfDefault = defaultBrandValueForCurrentSchema("manufacturer");
      if (mfDefault && !brandValueIsSelectableForSchema(state.formData.manufacturer, manufacturerSchema)) {
        state.formData.manufacturer = mfDefault;
      }
    }
  }
}

function scrubExternalProductIdentifierDraft() {
  const raw = state.formData.externally_assigned_product_identifier;
  if (!hasValue(raw)) return;
  const items = Array.isArray(raw) ? raw : [raw];
  const cleaned = [];
  for (const item of items) {
    if (!item || typeof item !== "object") continue;
    const rawValue = item.value;
    const value = (typeof rawValue === "string" || typeof rawValue === "number")
      ? String(rawValue).trim()
      : "";
    const digits = value.replace(/[^\d]/g, "");
    if (![8, 12, 13, 14].includes(digits.length)) continue;
    const rawType = item.type;
    const type = typeof rawType === "string"
      ? rawType
      : (rawType && typeof rawType === "object" && typeof rawType.value === "string" ? rawType.value : "EAN");
    cleaned.push({
      marketplace_id: state.marketplaceId,
      value,
      type: type || "EAN"
    });
  }
  if (cleaned.length > 0) state.formData.externally_assigned_product_identifier = cleaned;
  else delete state.formData.externally_assigned_product_identifier;
}

// Find the deepest enum-bearing leaf in a property's schema. Returns
// { enums, leafPath, leafShape } where leafPath is the path FROM the attribute
// item to the leaf (e.g. ["type", 0, "value"] for closure, ["value"] for a
// flat amazon-attribute), and leafShape says whether the leaf is wrapped in
// an additional array (true for closure.type — language_tag siblings).
function findEnumLeaf(itemSchema, pathSoFar = [], inArray = false) {
  if (!itemSchema || typeof itemSchema !== "object") return null;
  // If items has enum directly (or via anyOf), it's the leaf
  const direct = extractEnumInfo(itemSchema);
  if (direct.enums && direct.enums.length > 0) {
    return { enums: direct.enums, names: direct.names || null, path: pathSoFar, leafIsArrayItem: inArray };
  }
  // Walk properties for value/type/material/display_name sub-keys that might have enums
  const props = itemSchema.properties || {};
  const META = new Set(["marketplace_id", "language_tag", "currency"]);
  for (const key of Object.keys(props)) {
    if (META.has(key)) continue;
    const sub = props[key];
    if (!sub) continue;
    // Sub-prop is itself an array → descend into items
    if (sub.type === "array" && sub.items) {
      const r = findEnumLeaf(sub.items, pathSoFar.concat(key, 0), true);
      if (r) return r;
    } else {
      // Direct enum on this sub-prop?
      const subEnum = extractEnumInfo(sub);
      if (subEnum.enums && subEnum.enums.length > 0) {
        return { enums: subEnum.enums, names: subEnum.names || null, path: pathSoFar.concat(key), leafIsArrayItem: false };
      }
    }
  }
  return null;
}

// Auto-fill required enum fields with first valid enum value when not set.
// Fixes the user-reported 90220 errors for closure / recommended_browse_nodes
// where operator forgot to pick from dropdown — we now silently pick the first
// option so submit doesn't bounce. Operator can change in UI before submit.
// Probe whether the existing formData value for `attr` is a valid enum hit
// at the leaf path. Used by fillRequiredEnumDefaults to detect "competitor or
// AI fill wrote a value that isn't in the schema's enum" and force-override
// with a valid default (so the dropdown shows it and the submission goes
// through).
function existingValueValidForEnum(formValue, leaf) {
  if (!leaf || !leaf.enums) return false;
  // For flat path (just "value") — formData is a scalar
  if (leaf.path.length === 1 && leaf.path[0] === "value") {
    if (typeof formValue === "string" || typeof formValue === "number" || typeof formValue === "boolean") {
      return leaf.enums.includes(formValue);
    }
    // Maybe operator already wrapped it as [{value: "X"}]
    if (Array.isArray(formValue) && formValue[0]) {
      const v = formValue[0].value;
      return typeof v === "string" && leaf.enums.includes(v);
    }
    return false;
  }
  // Nested path (e.g. ["type", 0, "value"] for closure)
  // formValue can be:
  //   scalar like "Reißverschluss"          → check directly
  //   [{type: "Reißverschluss"}]             → check arr[0].subKey
  //   [{type: [{value: "Reißverschluss"}]}]  → check arr[0].subKey[0].value
  if (typeof formValue === "string") return leaf.enums.includes(formValue);
  if (!Array.isArray(formValue) || !formValue[0]) return false;
  if (leaf.path.length >= 3) {
    const deepVal = getAtLeafPath(formValue[0], leaf.path);
    return typeof deepVal === "string" && leaf.enums.includes(deepVal);
  }
  const subKey = leaf.path[0];
  const subVal = formValue[0][subKey];
  if (typeof subVal === "string") return leaf.enums.includes(subVal);
  if (Array.isArray(subVal) && subVal[0]) {
    const deep = subVal[0].value;
    return typeof deep === "string" && leaf.enums.includes(deep);
  }
  return false;
}

// ── 枚举叶子的深路径读写(2026-08-04)──────────────────────────────────
// findEnumLeaf 的 path 不止一两段:weight_capacity 的叶子是
// ["maximum", 0, "unit"] —— maximum 自己又是个数组。原来三处都只取 path[0],
// 把单位写到了容器上,序列化成 [{value:"grams"}]:value 位是单位、unit 位空着,
// Amazon 同时回 4000001(值非法)+ 99022(unit 缺)。而且运营填完承重数字后
// 这段还会再跑一次把她的数字抹掉 —— 就是那个「填了又说没填」的老毛病。
// 实证:DEMO-SKU-9c993975 / WATER_FLOTATION_DEVICE @ DEMO-2E96-UK,演示人员008 2026-08-04 报错。
// path 里数字 0 表示「数组的第一项」,字符串表示对象键。
function getAtLeafPath(node, path) {
  let cur = node;
  for (const seg of path) {
    if (cur === null || cur === undefined) return undefined;
    if (seg === 0) {
      if (!Array.isArray(cur)) return undefined;
      cur = cur[0];
      continue;
    }
    if (Array.isArray(cur)) cur = cur[0];   // 容错:对象位置上放了单元素数组
    if (!cur || typeof cur !== "object") return undefined;
    cur = cur[seg];
  }
  return cur;
}

// 原地写,沿途缺什么建什么,**不碰兄弟键**(运营填的 value 必须留住)。
function setAtLeafPath(node, path, value) {
  let cur = node;
  for (let i = 0; i < path.length - 1; i++) {
    const seg = path[i];
    const next = path[i + 1];
    if (seg === 0) {
      if (!Array.isArray(cur)) return false;
      if (!cur[0] || typeof cur[0] !== "object" || Array.isArray(cur[0])) cur[0] = {};
      cur = cur[0];
      continue;
    }
    let child = cur[seg];
    if (next === 0) {
      if (!Array.isArray(child)) child = (child && typeof child === "object") ? [child] : [];
      cur[seg] = child;
    } else if (!child || typeof child !== "object" || Array.isArray(child)) {
      child = {};
      cur[seg] = child;
    }
    cur = child;
  }
  const last = path[path.length - 1];
  if (last === 0) {
    if (!Array.isArray(cur)) return false;
    cur[0] = value;
  } else {
    if (!cur || typeof cur !== "object" || Array.isArray(cur)) return false;
    cur[last] = value;
  }
  return true;
}

function currentEnumScalarAtLeaf(formValue, leaf) {
  if (!leaf) return "";
  if (leaf.path.length === 1 && leaf.path[0] === "value") return scalarFormValue(formValue);
  if (typeof formValue === "string" || typeof formValue === "number" || typeof formValue === "boolean") return formValue;
  if (!Array.isArray(formValue) || !formValue[0]) return "";
  if (leaf.path.length >= 3) return scalarFormValue(getAtLeafPath(formValue[0], leaf.path));
  const subKey = leaf.path[0];
  const subVal = formValue[0][subKey];
  if (Array.isArray(subVal) && subVal[0]) return scalarFormValue(subVal[0]);
  return scalarFormValue(subVal);
}

function setEnumLeafDefault(attr, leaf, enumValue) {
  if (!enumValue || !leaf) return false;
  if (leaf.path.length === 1 && leaf.path[0] === "value") {
    state.formData[attr] = enumValue;
  } else {
    // 与 fillRequiredEnumDefaults 同病灶加固(2026-07-24):原位改枚举叶子,
    // 保留现有 item 的兄弟键(计量字段的 value 等),不整项重建。
    const cur = state.formData[attr];
    const base = (Array.isArray(cur) && cur[0] && typeof cur[0] === "object" && !Array.isArray(cur[0]))
      ? { ...cur[0] } : {};
    if (leaf.path.length >= 3) {
      setAtLeafPath(base, leaf.path, enumValue);
    } else {
      base[leaf.path[0]] = enumValue;
    }
    state.formData[attr] = [base];
  }
  return true;
}

// 已接受口径模板查值:leafPath 形如 "condition_type[].value" / "purchasable_offer[].audience"
// (与后端 accepted_patterns.extract_leaves 的路径格式一致;PT 级优先,'*' 站点级回退)。
function acceptedPatternValue(leafPath) {
  const ap = state.acceptedPatterns;
  if (!ap) return undefined;
  const hit = (ap.patterns && ap.patterns[leafPath]) || (ap.fallback && ap.fallback[leafPath]);
  return hit ? hit.value : undefined;
}

// 非枚举业务必填(如 special_size_type=Standard、无枚举的 scalar 必填)从「已接受口径」
// 自动填 —— 根治「隐藏业务必填」反复撞 90220(SP-API schema 不标 required,只有真提交才
// 暴露;这些字段又没枚举,原逻辑只填枚举叶子,填不上就漏)。只在 ① 该 attr 是必填、
// ② 运营没填过、③ 已接受口径里有该 (PT,站点) 的多数值 时填。2026-07-07。
function fillNonEnumRequiredFromAccepted(attr, schema) {
  if (attr === "purchasable_offer") return false;   // 报价单独处理,绝不碰
  if (hasValue(state.formData[attr])) return false;  // 不覆盖运营已填
  const v = acceptedPatternValue(`${attr}[].value`);
  if (v === undefined || v === null || v === "") return false;
  const itemSchema = schema.type === "array" ? (schema.items || {}) : schema;
  const props = itemSchema.properties || {};
  if (!props.value) return false;                    // 只处理 {value,...} 形状的简单必填
  const item = { value: v };
  if (props.marketplace_id !== undefined) item.marketplace_id = state.marketplaceId;
  if (props.language_tag !== undefined) item.language_tag = defaultLanguageTag();
  state.formData[attr] = (schema.type === "array") ? [item] : item;
  console.log(`[accepted-fill] ${attr} = ${JSON.stringify(v)}(已接受口径·非枚举业务必填)`);
  return true;
}

// findEnumLeaf 的 leaf.path → 后端叶子路径:["value"]→"attr[].value";["type",0]→"attr[].type[]"
function acceptedEnumDefaultForAttr(attr, leaf) {
  if (!leaf || !Array.isArray(leaf.enums) || leaf.enums.length === 0) return "";
  let path = `${attr}[]`;
  for (const p of (leaf.path || [])) path += (p === 0 ? "[]" : `.${p}`);
  const v = acceptedPatternValue(path);
  if (v === undefined || v === null) return "";
  const s = String(v);
  return leaf.enums.some((e) => String(e) === s) ? s : "";
}

function preferredEnumDefaultForRequiredAttr(attr, leaf) {
  const enumInfo = { enums: leaf?.enums || [], names: leaf?.names || null };
  if (!enumInfo.enums.length) return "";
  const key = String(attr || "").toLowerCase();
  if (key.includes("language") && isLanguageEnumInfo(enumInfo)) {
    return defaultLanguageEnumValue(enumInfo);
  }
  if (key.includes("warning")) {
    return findEnumValueByCandidates(enumInfo, [
      "No warning applicable",
      "no_warning_applicable",
      "not_applicable",
      "Not applicable",
      "\u4e0d\u9002\u7528"
    ]);
  }
  return "";
}

function fillRequiredEnumDefaults() {
  const allProps = state.schemaData?.schema?.properties || {};
  const required = requiredAttrNamesForCreate();
  // Also default-fill these even if not in required[] — they're commonly missed:
  required.add("closure");
  required.add("recommended_browse_nodes");

  for (const attr of required) {
    if (PROCUREMENT_FACT_ATTRS.has(attr)) continue;
    const schema = allProps[attr];
    if (!schema) continue;
    if (attr === "capacity") continue;
    // purchasable_offer 的第一个枚举叶子是 hidden 的 audience(enum=[B2B,ALL],B2B 在前!)。
    // 盲填 enums[0] 会生成 [{audience:"B2B"}] 空壳,价格随后被服务端回灌进去 → 上架后只有
    // 企业购专享价、消费者前台无价(2026-07-03 L-15DSKQCXT 等 127 个 SKU 事故)。报价一律
    // 交给 buildPurchasableOfferDraft / 运营填价,这里绝不碰。
    if (attr === "purchasable_offer") continue;
    // recommended_browse_nodes 是类目身份字段:enums[0] 盲填 = 把商品静默塞进错类目(比"缺失"更隐蔽,
    // 校验还能过)。竞品节点由 applyCompetitorBrowseNodeDefault + 桥负责;填不上就留空,由 picker/预检
    // 点名让运营手选。例外:该 PT 浏览节点枚举恰好只有 1 个(唯一合法值不会错)时,才放行照常自动填。
    if (attr === "recommended_browse_nodes" && !hasValue(state.formData[attr])) {
      const _bnLeaf = findEnumLeaf(schema.type === "array" ? schema.items : schema);
      if (!(_bnLeaf && Array.isArray(_bnLeaf.enums) && _bnLeaf.enums.length === 1)) continue;
    }
    const itemSchema = schema.type === "array" ? schema.items : schema;
    const leaf = findEnumLeaf(itemSchema);
    if (!leaf || !leaf.enums || leaf.enums.length === 0) {
      // 非枚举必填:从已接受口径自动填(special_size_type=Standard 等),防漏填撞 90220
      fillNonEnumRequiredFromAccepted(attr, schema);
      continue;
    }

    // Critical: even if formData[attr] has a value, we need to verify it's a
    // valid enum hit. Competitor / AI fill often writes a value (e.g. closure
    // ="no_closure" from en_GB) that ISN'T in the marketplace-native enum —
    // submission silently drops the field then Amazon reports "missing". To
    // avoid that, force-override invalid values with the first enum.
    const existing = state.formData[attr];
    // 兜底优先级:亚马逊已接受的多数值(且在枚举内)→ 语义偏好(语言/warning)→ enums[0]
    const preferredEnum = acceptedEnumDefaultForAttr(attr, leaf)
      || preferredEnumDefaultForRequiredAttr(attr, leaf);
    const existingScalar = currentEnumScalarAtLeaf(existing, leaf);
    const existingIsFirstEnum = hasValue(existing) && String(existingScalar) === String(leaf.enums[0]);
    if (hasValue(existing) && existingValueValidForEnum(existing, leaf)) {
      // 已是合法枚举值:仅当「系统盲填的 enums[0] 且已接受口径偏好另一个值」才升级重写。
      // 两道闸,双双实证过事故:
      // ① 现值 == 偏好值绝不重建(2026-07-24 BRACELET 商品长度死循环:枚举叶子是 unit,
      //    重建 [{unit}] 把运营填的 value 抹掉 → 「填了又说没填」);
      // ② ★必须带 fieldSources 标记(系统填的才有;运营手改会经 onFieldChange 清标记)——
      //    否则运营手选恰好等于 enums[0] 的值会被当盲填反复改回偏好值
      //    (2026-07-24 BACKPACK 存储卷实证:单位「选了一直重置」永远选不上)。
      const _autoFilled = !!(state.fieldSources && state.fieldSources[attr]);
      if (!preferredEnum || !existingIsFirstEnum || String(existingScalar) === String(preferredEnum) || !_autoFilled) {
        continue;  // already valid, leave alone
      }
    }
    if (hasValue(existing) && !existingValueValidForEnum(existing, leaf)) {
      console.warn(`[init-default] ${attr} existing value ${JSON.stringify(existing)} not in enum [${leaf.enums.slice(0,5).join(",")}...] — replacing with first enum`);
    }

    if (isMaterialLikeAttr(attr)) {
      state.formData[attr] = materialDefaultForCurrentProduct(schema);
      recordCompetitorDefaultSourceIfApplicable(attr, state.formData[attr]);
      console.log(`[init-default] ${attr} = ${state.formData[attr]} (material auto-filled)`);
      continue;
    }

    const firstEnum = preferredEnum || leaf.enums[0];
    if (leaf.path.length === 1 && leaf.path[0] === "value") {
      state.formData[attr] = firstEnum;
      console.log(`[init-default] ${attr} = ${firstEnum} (first enum, auto-filled)`);
    } else {
      // Nested (closure → type → value): build [{subKey: scalar}] form。
      // 保留现有 item 的兄弟键(2026-07-24):计量类字段(item_length 等)的枚举叶子是
      // unit,整项重建 [{unit:...}] 会把运营填的数值(value)一并抹掉;原位改叶子,
      // 其余键(value / marketplace_id 等)原样保留。
      const base = (Array.isArray(existing) && existing[0] && typeof existing[0] === "object" && !Array.isArray(existing[0]))
        ? { ...existing[0] } : {};
      if (leaf.path.length >= 3) {
        // 深路径(如 weight_capacity → maximum[0].unit):沿路径写到真正的叶子,
        // 写到 path[0] 会把单位塞进容器,序列化后落在 value 位上。
        setAtLeafPath(base, leaf.path, firstEnum);
        state.formData[attr] = [base];
        console.log(`[init-default] ${attr}[0].${leaf.path.join(".")} = ${firstEnum} (deep enum, nested auto-filled)`);
      } else {
        const subKey = leaf.path[0];
        base[subKey] = firstEnum;
        state.formData[attr] = [base];
        console.log(`[init-default] ${attr}[0].${subKey} = ${firstEnum} (first enum, nested auto-filled)`);
      }
    }
  }
}

// ============================================================
// 必填数组 minItems 守卫(2026-07-24):schema 把必填数组标了 minItems>1
// (如部分 PT 的 special_feature 等),运营只填部分 → 本地全绿、Amazon 才报
// 99022/90220。两类处理:
//   a) 纯枚举值数组(items.properties.value 带 enum)→ 用还没用过的枚举值补到
//      minItems,与 fillRequiredEnumDefaults 盲补默认值同一惯例,运营可在 UI 改。
//      补齐后每项都写成 [(value)] 对象形态 —— existingValueValidForEnum 只查
//      首项 value,纯字符串数组会被它误判无效而 collapse 回单标量。
//   b) 自由文本/文案类数组(bullet_point 等运营内容)→ 绝不代填(禁止静默改写
//      运营输入),返回中文 ERROR 交给本地 lint 拦下,不上 Amazon。
// 幂等,可重复调用;pad 部分同时挂在 applyRuntimeRequiredDefaults 尾部,
// 保证枚举兜底器把数组 collapse 成标量后仍会被重新补齐。
function ensureRequiredArraysMeetMinItems() {
  const issues = [];
  const paddedAttrs = [];
  const allProps = state.schemaData?.schema?.properties || {};
  for (const attr of requiredAttrNamesForCreate()) {
    const schema = allProps[attr];
    if (!schema || schema.type !== "array") continue;
    const minItems = Number(schema.minItems) || 0;
    if (minItems <= 1) continue;
    // 报价/类目身份沿用 fillRequiredEnumDefaults 的禁区,绝不自动生成
    if (attr === "purchasable_offer" || attr === "recommended_browse_nodes") continue;
    let raw = unwrapAmazonAttribute(state.formData[attr]);
    if (!Array.isArray(raw)) raw = (raw === undefined || raw === null || raw === "") ? [] : [raw];
    const filled = raw.filter((v) => hasValue(v));
    if (filled.length >= minItems) continue;

    const enumInfo = extractEnumInfo(schema.items?.properties?.value || {});
    const enums = enumInfo.enums || [];
    const allScalar = filled.every((v) => typeof v !== "object");
    if (enums.length > 0 && allScalar) {
      // a) 纯枚举值数组:用未使用的枚举值补齐(运营可在表单里改)
      const used = new Set(filled.map((v) => String(v)));
      const padded = filled.map((v) => ({ value: v }));
      for (const e of enums) {
        if (padded.length >= minItems) break;
        if (used.has(String(e))) continue;
        padded.push({ value: e });
      }
      if (padded.length >= minItems) {
        state.formData[attr] = padded;
        paddedAttrs.push(attr);
        console.log(`[minitems-fill] ${attr}: ${filled.length}→${padded.length} 项(枚举补齐至 minItems=${minItems})`);
        continue;
      }
    }
    // b) 文案/自由文本或枚举不够补:本地拦下报中文错,绝不代填运营内容
    issues.push({
      code: "BR_MIN_ITEMS",
      severity: "ERROR",
      message: `「${schema.title || attr}」该类目要求至少填 ${minItems} 项,当前只有 ${filled.length} 项 — 请在表单里补齐后再校验(运营文案不代填)`,
      attributeNames: [attr],
      categories: ["BUSINESS_RULE"]
    });
  }
  return { issues, paddedAttrs };
}

function safetyDefaultShouldReplace(attr, current, leaf) {
  if (!hasValue(current)) return true;
  const source = state.fieldSources?.[attr]?.source || "";
  if (source === "competitor") return true;
  if (!leaf) return false;
  if (!existingValueValidForEnum(current, leaf)) return true;
  const currentScalar = currentEnumScalarAtLeaf(current, leaf);
  return String(currentScalar) === String(leaf.enums?.[0] ?? "");
}

function clearAutoFieldSource(attr) {
  if (state.fieldSources && state.fieldSources[attr]) delete state.fieldSources[attr];
}

function applySafetyComplianceDefaults() {
  const allProps = state.schemaData?.schema?.properties || {};
  let applied = 0;

  if (allProps.warranty_description) {
    const current = scalarFormValue(state.formData.warranty_description);
    const normalized = normalizeEnumMatchText(current);
    const source = state.fieldSources?.warranty_description?.source || "";
    const shouldSetWarranty = (
      !hasValue(current)
      || source === "competitor"
      || normalized === "1"
      || normalized === "warranty within seven days"
    );
    if (shouldSetWarranty) {
      state.formData.warranty_description = "No warranty";
      clearAutoFieldSource("warranty_description");
      applied++;
    }
  }

  const required = requiredAttrNamesForCreate();
  for (const attr of required) {
    const schema = allProps[attr];
    if (!schema) continue;
    const itemSchema = schema.type === "array" ? schema.items : schema;
    const leaf = findEnumLeaf(itemSchema);
    const preferred = preferredEnumDefaultForRequiredAttr(attr, leaf);
    if (!preferred) continue;
    const current = state.formData[attr];
    if (!safetyDefaultShouldReplace(attr, current, leaf)) continue;
    if (String(currentEnumScalarAtLeaf(current, leaf)) === String(preferred)) continue;
    if (setEnumLeafDefault(attr, leaf, preferred)) {
      clearAutoFieldSource(attr);
      applied++;
    }
  }
  return applied;
}

function splitTextList(value) {
  if (!value) return [];
  if (Array.isArray(value)) return value.map(String).map((item) => item.trim()).filter(Boolean);
  return String(value)
    .split(/\r?\n|[;；]|•/)
    .map((item) => item.replace(/^\s*[-*0-9.、)）]+/, "").trim())
    .filter(Boolean);
}

// Pull a positive integer pack-size out of a free-form title. Matches the most
// common patterns operators write in 飞书/MySQL/SKU. Returns null if nothing fits.
//   "Set of 2 Floral Cushion Covers"     → 2
//   "2 Pack Pillow Cases"                 → 2
//   "2pcs抱枕印花靠垫"                     → 2
//   "Pack of 4"                           → 4
//   "5 PCS Garden Tool"                   → 5
//   "3 Pairs Fishnet Tights"              → 3
function parsePackCount(text) {
  if (!text) return null;
  const s = String(text);
  const patterns = [
    /(?:pack|set|box|case)\s+of\s+(\d+)/i,    // "Pack of 4" / "Set of 2"
    /(\d+)\s*[- ]?\s*(?:pack|pcs|piece|pieces|pair|pairs|sets?|boxes?|count)\b/i,
    /(\d+)\s*pcs/i,
    /(\d+)\s*(?:件|个|对|套|盒)/                // 中文量词
  ];
  for (const re of patterns) {
    const m = s.match(re);
    if (m) {
      const n = Number(m[1]);
      if (n > 0 && n < 1000) return n;
    }
  }
  return null;
}

function packCountForCurrentSku() {
  const p = state.currentProduct || {};
  const fs = state.currentFeishu?.data || {};
  return parsePackCount(fs.finalTitle)
    || parsePackCount(p.productName || p.product_name)
    || parsePackCount(state.currentSku)
    || 1;
}

function saneItemCount(value) {
  if (Array.isArray(value) && value[0] && typeof value[0] === "object" && "value" in value[0]) {
    return saneItemCount(value[0].value);
  }
  if (value && typeof value === "object" && !Array.isArray(value) && "value" in value) {
    return saneItemCount(value.value);
  }
  const parsed = parsePackCount(value);
  if (parsed !== null) return parsed;
  const scalar = scalarFormValue(value);
  if (scalar === null || scalar === undefined || scalar === "") return null;
  const n = Number(String(scalar).trim());
  if (!Number.isInteger(n) || n <= 0 || n >= 1000) return null;
  return n;
}

function defaultUnitCountTypeValue() {
  const typeSchema = state.schemaData?.schema?.properties?.unit_count?.items?.properties?.type;
  return normalizeUnitCountTypeValue(undefined, typeSchema);
}

function unitCountFormValue(count, current) {
  const props = state.schemaData?.schema?.properties?.unit_count?.items?.properties || {};
  const item = {
    ...(current || {}),
    marketplace_id: state.marketplaceId
  };
  if (props.type !== undefined) {
    const previousUnitType = scalarFormValue(current?.type);
    item.type = normalizeUnitCountTypeValue(current?.type, props.type);
    const nextUnitType = unitCountTypeCurrentValue(item.type, props.type) || scalarFormValue(item.type);
    const sameUnitType = previousUnitType && unitCountTypeMatches(previousUnitType, nextUnitType);
    item.value = defaultUnitCountNumericValue(nextUnitType, count, sameUnitType ? current?.value : undefined);
  } else {
    item.value = current?.value !== undefined ? current.value : count;
    delete item.type;
  }
  return item;
}

function ensureCountDefaultsForSubmit() {
  const allProps = state.schemaData?.schema?.properties || {};
  const filled = [];
  const packCount = packCountForCurrentSku();
  if (allProps.number_of_items && !hasValue(state.formData.number_of_items)) {
    state.formData.number_of_items = packCount;
    filled.push("number_of_items");
  }
  if (allProps.unit_count && !hasValue(state.formData.unit_count)) {
    state.formData.unit_count = [unitCountFormValue(packCount)];
    filled.push("unit_count");
  }
  // 变体家族:offer 级必填(型号 / 是否需要组装)子体必须带,补安全默认,防自动填时序漏填
  // (variation_theme 常在建表单后才选,那步 setIfRequiredAttr 可能已跑过)。与
  // getConditionallyRequiredFields 的子体上下文 union 配套 → 填上 + 提交保留 + 带到子体。
  if (hasActiveVariationTheme()) {
    if (allProps.model_number && !hasValue(state.formData.model_number)) {
      const mn = (state.currentProduct && state.currentProduct.spu) || state.currentSku || "";
      if (mn) { state.formData.model_number = mn; filled.push("model_number"); }
    }
    if (allProps.is_assembly_required && !hasValue(state.formData.is_assembly_required)) {
      state.formData.is_assembly_required = false;
      filled.push("is_assembly_required");
    }
  }
  return filled;
}

function canonicalUnitCountTypeToken(value) {
  if (value === null || value === undefined || value === "") return value;
  const raw = String(value).trim();
  const localized = localizedAmazonValueToCanonical(raw);
  if (localized) return localized;
  const lower = raw.toLowerCase();
  const aliases = {
    count: "count", counts: "count", each: "count", unit: "count", units: "count",
    piece: "count", pieces: "count", pc: "count", pcs: "count",
    "\u4e2a": "count", "\u4ef6": "count", "\u5957": "count",
    meter: "meters", meters: "meters", metre: "meters", metres: "meters", m: "meters",
    "\u7c73": "meters",
    centimeter: "centimeters", centimeters: "centimeters", centimetre: "centimeters", centimetres: "centimeters", cm: "centimeters",
    "\u5398\u7c73": "centimeters",
    millimeter: "millimeters", millimeters: "millimeters", millimetre: "millimeters", millimetres: "millimeters", mm: "millimeters",
    "\u6beb\u7c73": "millimeters",
    inch: "inches", inches: "inches", in: "inches", foot: "feet", feet: "feet", ft: "feet",
    "\u82f1\u5bf8": "inches", "\u82f1\u5c3a": "feet",
    gram: "grams", grams: "grams", g: "grams", kilogram: "kilograms", kilograms: "kilograms", kg: "kilograms",
    "\u514b": "grams", "\u5343\u514b": "kilograms",
    liter: "liters", liters: "liters", litre: "liters", litres: "liters", l: "liters",
    "\u5347": "liters",
    milliliter: "milliliters", milliliters: "milliliters", millilitre: "milliliters", millilitres: "milliliters", ml: "milliliters",
    "\u6beb\u5347": "milliliters"
  };
  return aliases[lower] || raw;
}

function unitCountTypeMatches(value, enumValue) {
  const a = canonicalUnitCountTypeToken(value);
  const b = canonicalUnitCountTypeToken(enumValue);
  return String(a || "").toLowerCase() === String(b || "").toLowerCase();
}

function normalizeUnitCountTypeScalar(value, enums) {
  if (value === null || value === undefined || value === "") return null;
  const canonical = canonicalUnitCountTypeToken(value);
  if (!Array.isArray(enums) || enums.length === 0) return canonical;
  const exact = enums.find((e) => String(e) === String(value));
  if (exact !== undefined && !localizedAmazonValueToCanonical(exact)) return exact;
  const canonicalExact = enums.find((e) => String(e).toLowerCase() === String(canonical).toLowerCase());
  if (canonicalExact !== undefined) return canonicalExact;
  const semanticMatch = enums.find((e) => unitCountTypeMatches(canonical, e));
  if (semanticMatch !== undefined) return semanticMatch;
  return null;
}

function defaultUnitCountNumericValue(unitType, packCount, currentValue) {
  if (currentValue !== undefined && currentValue !== null && currentValue !== "") return currentValue;
  return canonicalUnitCountTypeToken(unitType) === "count" ? packCount : "";
}

function unitCountTypeDisplayValueForSchema(value, valueSchema) {
  const enums = extractEnumInfo(valueSchema || {}).enums || [];
  const normalized = normalizeUnitCountTypeScalar(value, enums) || value;
  if (!Array.isArray(enums) || enums.length === 0) return normalized;
  const exact = enums.find((e) => String(e) === String(value));
  if (exact !== undefined) return exact;
  const localized = enums.find((e) => unitCountTypeMatches(normalized, e));
  return localized !== undefined ? localized : normalized;
}

function preferredUnitTypeEnumCandidate(enums) {
  if (!Array.isArray(enums) || enums.length === 0) return null;
  const countCandidates = ["count", "each", "piece", "pieces", "pcs", "\u4e2a", "\u4ef6", "\u5957"];
  for (const candidate of countCandidates) {
    const normalized = normalizeUnitCountTypeScalar(candidate, enums);
    if (normalized) return normalized;
  }
  const measurementCandidates = [
    "meters", "\u7c73", "centimeters", "\u5398\u7c73", "millimeters", "\u6beb\u7c73",
    "inches", "\u82f1\u5bf8", "feet", "\u82f1\u5c3a", "grams", "\u514b",
    "kilograms", "\u5343\u514b", "liters", "\u5347", "milliliters", "\u6beb\u5347"
  ];
  for (const candidate of measurementCandidates) {
    const normalized = normalizeUnitCountTypeScalar(candidate, enums);
    if (normalized) return normalized;
  }
  return normalizeUnitCountTypeScalar(enums[0], enums) || enums[0];
}

function normalizeUnitCountTypeValue(typeValue, typeSchema) {
  if (!typeSchema) return undefined;
  const valueSchema = typeSchema.properties?.value || typeSchema.items?.properties?.value || typeSchema;
  const enums = extractEnumInfo(valueSchema).enums || [];
  let preferred = unitCountTypeCurrentValue(typeValue, typeSchema) || scalarFormValue(typeValue);
  preferred = normalizeUnitCountTypeScalar(preferred, enums);
  if (!preferred) {
    preferred = preferredUnitTypeEnum(enums) || "count";
  }
  if (typeSchema.type === "array") {
    const itemProps = typeSchema.items?.properties || {};
    const item = { value: preferred };
    if (itemProps.language_tag !== undefined) item.language_tag = defaultLanguageTag();
    return [item];
  }
  if (typeSchema.type === "object" || typeSchema.properties) {
    const item = { value: preferred };
    if (typeSchema.properties?.language_tag !== undefined) item.language_tag = defaultLanguageTag();
    return item;
  }
  return preferred;
}

function preferredUnitTypeEnum(enums) {
  if (!Array.isArray(enums) || enums.length === 0) return null;
  const preferred = preferredUnitTypeEnumCandidate(enums);
  if (preferred) return preferred;
  if (enums.some((value) => String(value).trim() === "\u4e2a")) return "count";
  const patterns = [/^count$/i, /^(each|piece|pieces)$/i, /st(ü|u|ue)ck/i, /count|unit|piece|each/i];
  for (const re of patterns) {
    const hit = enums.find((value) => re.test(String(value)));
    if (hit !== undefined) return hit;
  }
  return enums[0];
}

function buildPurchasableOfferDraft(schema, price, currency) {
  const itemProps = schema?.items?.properties;
  if (!itemProps?.our_price) return null;
  const scheduleProps = itemProps.our_price?.items?.properties?.schedule?.items?.properties || {};
  const numKey = scheduleProps.value_with_tax
    ? "value_with_tax"
    : (Object.keys(scheduleProps).find((k) => scheduleProps[k]?.type === "number" || scheduleProps[k]?.type === "integer") || "value_with_tax");
  const offer = {
    currency,
    our_price: [{ schedule: [{ [numKey]: price }] }]
  };
  if (itemProps.marketplace_id !== undefined) offer.marketplace_id = state.marketplaceId;
  if (itemProps.audience !== undefined) {
    const audienceEnums = extractEnumInfo(itemProps.audience).enums || [];
    // audience 不走学习模板(历史 B2B 事故污染过样本,学习层已拉黑该叶子):
    // ALL(消费者)优先,服务端另有 B2B→ALL 咽喉守卫,双保险。
    if (audienceEnums.length > 0) offer.audience = audienceEnums.includes("ALL") ? "ALL" : audienceEnums[0];
  }
  return [offer];
}

// Best-effort color guess. Order: competitor's Amazon-side "Colour" attribute >
// English color word in 飞书 title > Chinese color in product name > fallback.
// "Multicolor" is the safest fallback for floral / mixed-pattern items.
function deriveColor({ competitor, title, productName }) {
  const compColor = competitor?.productInfo?.Colour
    || competitor?.productInfo?.Color
    || competitor?.color;
  if (compColor && String(compColor).trim()) return String(compColor).trim();

  const COLORS_EN = ["black", "white", "red", "blue", "green", "yellow", "purple", "pink",
    "grey", "gray", "brown", "beige", "orange", "navy", "khaki", "ivory",
    "silver", "gold", "rose gold", "multicolor", "multicolour", "transparent"];
  const t = String(title || "").toLowerCase();
  for (const c of COLORS_EN) {
    if (new RegExp(`\\b${c}\\b`).test(t)) {
      return c.replace(/\b\w/g, (ch) => ch.toUpperCase());  // Title Case
    }
  }

  const COLORS_CN = { "黑": "Black", "白": "White", "红": "Red", "蓝": "Blue",
    "绿": "Green", "黄": "Yellow", "紫": "Purple", "粉": "Pink",
    "灰": "Grey", "棕": "Brown", "咖啡": "Brown", "咖": "Brown", "橙": "Orange",
    "金": "Gold", "银": "Silver", "彩": "Multicolor", "花": "Multicolor" };
  const n = String(productName || "");
  for (const [zh, en] of Object.entries(COLORS_CN)) {
    if (n.includes(zh)) return en;
  }
  return "Multicolor";
}

// Map competitor productInfo / productDetails keys (Title Case English from
// Amazon detail page scrape) onto SP-API attribute names (snake_case). Most
// values translate by lowercasing + replacing spaces with underscores; the
// alias table catches common variants where Amazon's display name differs
// from the SP-API attribute name.
//
// Value can be a string (single target) or an array of strings (try each
// candidate in order, pick first one present in the active schema). Use an
// array when the same Amazon UI label maps to different SP-API attributes
// depending on PT — e.g. "Style" → bag_style for BAG_*, case_style for CASE_*,
// fallback to plain style for generic items.
const COMPETITOR_KEY_ALIASES = {
  // Color / pattern / style family
  colour: "color",
  color: "color",
  pattern: "pattern",
  pattern_name: "pattern",
  style: ["bag_style", "case_style", "item_style", "style"],
  style_name: ["bag_style", "case_style", "item_style", "style"],
  bag_style: "bag_style",
  case_style: "case_style",
  theme: "theme",
  // Material / fabric — Amazon's UI label varies: some PTs call it "Material",
  // others "Material Type", others "Fabric Type". Underlying attribute name in
  // SP-API likewise varies. Try the most specific first then fall back.
  material: ["material", "fabric_type", "material_type"],
  material_type: ["material_type", "fabric_type", "material"],
  material_composition: ["material_composition", "fabric_type", "material"],
  fabric: ["fabric_type", "material", "material_type"],
  fabric_type: ["fabric_type", "material", "material_type"],
  outer_material: ["outer", "outer_material", "outer_material_type", "material"],
  outer_material_type: ["outer", "outer_material_type", "outer_material", "material"],
  inner_material: ["inner", "inner_material_type", "lining_description"],
  inner_material_type: ["inner", "inner_material_type", "lining_description"],
  // Lining (bag / case PTs)
  lining: "lining_description",
  lining_description: "lining_description",
  lining_material: "lining_description",
  // Shape / form / closure — TOTE_BAG schema uses bare "closure" not "closure_type",
  // so try both targets. Some PTs only expose "closure_type".
  item_shape: "item_shape",
  shape: ["item_shape", "shape"],
  closure: ["closure_type", "closure"],
  closure_type: ["closure_type", "closure"],
  // Counts
  number_of_items: "number_of_items",
  number_of_pieces: "number_of_items",
  // Uses / features
  special_feature: "special_feature",
  other_special_features_of_the_product: "special_feature",
  recommended_uses_for_product: "recommended_uses_for_product",
  // Brand / manufacturer (don't overwrite our shop brand)
  brand_name: "brand",
  manufacturer: "manufacturer",
  // Country
  country_of_origin: "country_of_origin",
  // Audience — Amazon UI labels these as "Department" / "Gender" / "Target Gender"
  // depending on locale and PT. Some PTs require department (e.g. BAG_*), others
  // require target_gender (e.g. CLOTHING). Try both.
  age_range: "age_range_description",
  age_range_description: "age_range_description",
  // "Target Audience" is the en_GB productInfo key for what TOTE_BAG schema
  // calls department/target_gender. Broadcast so both fill.
  target_audience: ["target_audience_keyword", "department", "target_gender"],
  target_audience_keyword: ["target_audience_keyword", "department", "target_gender"],
  department: ["department", "target_gender"],
  gender: ["target_gender", "department"],
  target_gender: ["target_gender", "department"],
  // Warranty
  product_warranty: "warranty_description",
  warranty: "warranty_description",
  warranty_description: "warranty_description",
  // Care
  care_instructions: "care_instructions",
  special_care_instructions: "care_instructions",
  // Stationery / pens
  writing_instrument_form: "writing_instrument_form",
  ink_colour: "ink_color",
  ink_color: "ink_color",
  ink_base: "ink_base",
  drill_point: "point_type",
  point_type: "point_type",
  line_size: "line_size",
  grip_type: "grip_type",
  // Apparel / orientation
  is_the_product_left_or_right_handed: "hand_orientation",
  hand_orientation: "hand_orientation",
  orientation: "orientation",
  // Home / room
  room_type: "room_type",
  pillow_type: "pillow_type",
  // Water resistance (bag / outdoor PTs)
  water_resistance: ["water_resistance_level", "water_resistance"],
  water_resistance_level: "water_resistance_level",
  waterproof_rating: "water_resistance_level",
  // Weave
  weave: "weave_type",
  weave_type: "weave_type",
  // Size — TOTE_BAG uses "size_info"; other PTs use plain "size" or "size_name".
  size: ["size", "size_info", "size_name"],
  size_name: ["size", "size_info", "size_name"],
  size_info: ["size_info", "size", "size_name"],
  // Product type name — TOTE_BAG uses "item_type_name", other PTs may use "product_type_name"
  product_type_name: ["item_type_name", "product_type_name"],
  item_type_name: ["item_type_name", "product_type_name"],
  item_form: "item_form",
  // Capacity / volume (bags, bottles)
  capacity: ["capacity", "volume_capacity"],
  // Strap / handle (bag PTs)
  strap_type: "strap_type",
  handle_material: "handle_material",
  number_of_handles: "number_of_handles",
  // Compartments
  number_of_compartments: "number_of_compartments",
  // Misc
  collection_name: "collection_name",
  collection: "collection_name",

  // ----- German (DE marketplace) -----
  // Amazon DE returns productInfo keys in German. Snake form is taken AFTER
  // umlaut normalization (ä→ae, ö→oe, ü→ue, ß→ss) — see normalizeCompetitorKey.
  // Keys here are the normalized snake form.
  marke: "brand",
  hersteller: "manufacturer",
  modellnummer: ["model_number", "model_name"],
  modellbezeichnung: ["model_name", "model_number"],
  artikelnummer: ["part_number", "model_number"],
  farbe: "color",
  muster: "pattern",
  musterart: "pattern",
  stilbezeichnung: ["bag_style", "case_style", "item_style", "style"],
  stiltyp: ["bag_style", "case_style", "item_style", "style"],
  stil: ["bag_style", "case_style", "item_style", "style"],
  form_der_handtasche: ["bag_style", "item_shape", "style"],
  form_des_artikels: "item_shape",
  artikeltypbezeichnung: ["item_type_name", "product_type_name"],
  produkttyp: ["item_type_name", "product_type_name"],
  stofftyp: ["fabric_type", "material_type", "material"],
  materialzusammensetzung: ["material_composition", "fabric_type", "material"],
  oberflaechenmaterial: ["outer", "outer_material", "outer_material_type", "material"],
  innenmaterial: ["inner", "inner_material_type", "lining_description"],
  innenfutter: "lining_description",
  futter: "lining_description",
  futterbeschreibung: "lining_description",
  pflegehinweis: "care_instructions",
  pflegehinweise: "care_instructions",
  zielgruppe: ["target_gender", "department"],
  abteilung: ["department", "target_gender"],
  geschlecht: ["target_gender", "department"],
  altersgruppe: "age_range_description",
  altersgruppe_beschreibung: "age_range_description",
  alter: "age_range_description",
  verschlussart: ["closure_type", "closure"],
  verschluss: ["closure_type", "closure"],
  besondere_merkmale: "special_feature",
  kapazitaet: ["capacity", "volume_capacity"],
  fassungsvermoegen: ["capacity", "volume_capacity"],
  anzahl_der_faecher: "number_of_compartments",
  anzahl_von_bereichen: "number_of_compartments",
  anzahl_von_faechern: "number_of_compartments",
  anzahl_der_taschen: "number_of_pockets",
  anzahl_von_einheiten: ["unit_count", "number_of_items"],
  anzahl_von_artikeln: "number_of_items",
  anzahl_der_griffe: "number_of_handles",
  grifftyp: ["handle_material", "strap_type"],
  griffmaterial: "handle_material",
  traegerart: "strap_type",
  riemenart: "strap_type",
  riementyp: "strap_type",
  saison: "season",
  empfohlene_verw_bereiche_fuer_produkt: "recommended_uses_for_product",
  empfohlene_verwendungsbereiche_fuer_produkt: "recommended_uses_for_product",
  empfohlene_verwendung: "recommended_uses_for_product",
  gelegenheit: "occasion_type",
  groesse: ["size", "size_info", "size_name"],
  wasserbestaendigkeit: "water_resistance_level",
  wasserdicht: "water_resistance_level"
};

// Translate German enum values to English equivalents that Amazon's per-PT
// enum actually contains. Only covers high-value attribute values we see often
// in DE marketplace competitor scrapes. Lookup is lowercased key → English value.
// Hit logic: deriveAttrsFromCompetitor checks here AFTER the case-insensitive
// fuzzy match fails on the enum.
const COMPETITOR_VALUE_DE_TO_EN = {
  // age_range_description
  "erwachsener": "Adult", "erwachsene": "Adult", "erwachsen": "Adult",
  "kind": "Kid", "kinder": "Kid",
  "kleinkind": "Toddler",
  "baby": "Baby", "saeugling": "Infant",
  "jugendlich": "Teen", "teenager": "Teen",
  // target_gender (Amazon DE enum is lowercase female/male/unisex anyway)
  "weiblich": "female", "maennlich": "male",
  "damen": "female", "frauen": "female",
  "herren": "male", "maenner": "male",
  // department (Amazon enum: Baby Boys, Baby Girls, Boys, Girls, Mens, Unisex, ...)
  "damen ": "Womens", "herren ": "Mens",
  "jungen": "Boys", "maedchen": "Girls",
  "babyjungen": "Baby Boys", "babymaedchen": "Baby Girls",
  // strap_type (bag enum: Adjustable, Cross-Body, Hand-Carry, Shoulder, Waist Strap)
  "hand-tragegurt": "Hand-Carry", "handtraggurt": "Hand-Carry",
  "handgriff": "Hand-Carry", "langer henkel": "Hand-Carry", "henkel": "Hand-Carry",
  "schultergurt": "Shoulder", "schulterriemen": "Shoulder",
  "umhaengegurt": "Cross-Body", "umhaengeriemen": "Cross-Body",
  "crossbody": "Cross-Body", "cross-body": "Cross-Body",
  "verstellbar": "Adjustable", "verstellbarer riemen": "Adjustable",
  "huefttasche": "Waist Strap", "hueftgurt": "Waist Strap",
  // item_shape
  "rund": "Round", "rechteckig": "Rectangular", "rechteckiger prism": "Rectangular",
  "quadratisch": "Square", "oval": "Oval", "trapez": "Trapezoid",
  // pattern (common)
  "ohne muster": "Solid", "einfarbig": "Solid",
  "gestreift": "Striped", "kariert": "Checked", "geblümt": "Floral"
};

// Chinese display labels for English Amazon enum codes. Two-way:
//   - Frontend: getEnumDisplayLabel uses this to render Chinese in dropdowns
//     (overrides schema's enumNames which are usually English).
//   - Backend (formDataToAttributes): if formData has the Chinese label,
//     reverse-translate to the English enum code before sending to Amazon.
// Goal: operator UI stays Chinese regardless of marketplace; outgoing payload
// always carries the canonical English enum that Amazon's per-PT schema demands.
//
// Keys are the English enum codes (case-sensitive match Amazon's enum).
// Values are short Chinese phrases shown to the operator.
const CN_ENUM_LABELS = {
  // department / target_gender / target_audience
  "Womens": "女式", "Mens": "男式", "Boys": "男童", "Girls": "女童",
  "Baby Boys": "男婴", "Baby Girls": "女婴",
  "Unisex": "中性", "Unisex Baby": "中性婴儿", "Unisex Kids": "中性儿童",
  "female": "女", "male": "男", "unisex": "中性",
  // age_range_description
  "Adult": "成人", "Baby": "婴儿", "Kid": "儿童", "Teen": "青少年",
  "Toddler": "幼儿", "Infant": "婴儿",
  // strap_type (bag PTs)
  "Adjustable": "可调节", "Cross-Body": "斜挎", "Hand-Carry": "手提",
  "Shoulder": "单肩", "Waist Strap": "腰带",
  // style (bag PTs)
  "Bohemian": "波西米亚风", "Contemporary": "当代", "Deconstructed": "解构",
  "Formal": "正式", "Minimal": "极简", "Retro": "复古",
  "Utility": "实用", "Western": "西部",
  // closure_type
  "Zipper": "拉链", "Buckle": "扣环", "Drawstring": "拉绳",
  "Velcro": "魔术贴", "Snap": "按扣", "Magnetic": "磁扣",
  "Flap": "翻盖", "Hook and Loop": "魔术贴", "Button": "纽扣",
  "Tie": "绑带", "Slide": "插扣", "no_closure": "无封口",
  // outer.material / inner.material common values
  "Cotton": "棉", "Polyester": "涤纶", "Leather": "皮革", "Silk": "丝绸",
  "Wool": "羊毛", "Linen": "亚麻", "Denim": "牛仔", "Synthetic": "合成纤维",
  "Faux Fur": "人造毛皮", "Fleece": "羊绒", "Velvet": "天鹅绒",
  "Satin": "缎面", "Mohair": "马海毛", "Felt": "毡布", "Hemp": "麻",
  "Alpaca": "羊驼绒", "Angora": "安哥拉毛", "Cashmere": "羊绒",
  "Corduroy": "灯芯绒", "Down": "羽绒", "Fur": "毛皮", "Sequinned": "亮片",
  "Faux Leather": "人造革", "Nylon": "尼龙", "Canvas": "帆布",
  // pattern
  "Solid": "纯色", "Striped": "条纹", "Floral": "花卉",
  "Checked": "格纹", "Polka Dot": "波点", "Camo": "迷彩",
  "No pattern": "无图案",
  // item_shape (bag)
  "Round": "圆形", "Rectangular": "矩形", "Square": "方形",
  "Oval": "椭圆形", "Trapezoid": "梯形", "Bowl": "碗形", "Cylinder": "圆柱形",
  // color (palette — schema for `color` is usually free-form but operators
  // still appreciate Chinese hints)
  "Black": "黑色", "White": "白色", "Red": "红色", "Blue": "蓝色",
  "Green": "绿色", "Yellow": "黄色", "Pink": "粉色", "Purple": "紫色",
  "Grey": "灰色", "Gray": "灰色", "Brown": "棕色", "Orange": "橙色",
  "Beige": "米色", "Multicolor": "多彩", "Multicolour": "多彩",
  "Navy": "藏青", "Khaki": "卡其", "Ivory": "象牙白",
  "Silver": "银色", "Gold": "金色",
  // season
  "Summer": "夏季", "Winter": "冬季", "Spring": "春季",
  "Autumn": "秋季", "Fall": "秋季",
  // condition_type
  "new_new": "全新", "new_open_box": "开箱新品", "new_oem": "OEM新品",
  "refurbished_refurbished": "翻新", "used_like_new": "二手如新",
  "used_very_good": "二手非常好", "used_good": "二手良好",
  "used_acceptable": "二手可接受",
  // supplier_declared_dg_hz_regulation
  "not_applicable": "不适用", "ghs": "GHS", "lithium_ion_or_lithium_metal": "锂电池",
  "transportation": "运输管制", "storage": "储存管制",
  // common booleans rendered as enums
  "true": "是", "false": "否",
  // unit_count.type
  "meter": "米", "meters": "米",

  // ========= DE MARKETPLACE CANONICAL ENUM VALUES =========
  // Schema fetched with locale=de_DE returns these as the actual enum codes.
  // Map to Chinese for display via getEnumDisplayLabel. Operator sees 中文,
  // dropdown's option.value stays the DE canonical (what Amazon expects on submit).

  // closure.type
  "Bindegürtel": "绑带", "Druckknopf": "按扣", "Haken & Öse": "钩扣",
  "Klappe": "翻盖", "Klettverschluss": "魔术贴", "Knopf": "纽扣",
  "Kordelzug": "拉绳", "Kuss-Verschluss": "亲吻锁", "Magnetisch": "磁扣",
  "Reißverschluss": "拉链", "Schnalle": "扣环",

  // outer/inner material (DE canonical)
  "Alpaka": "羊驼绒", "Angora": "安哥拉", "Angorawolle": "安哥拉羊毛",
  "Baumwolle": "棉", "Baumwollmischung": "棉混纺", "Cord": "灯芯绒",
  "Daunen": "羽绒", "Filz": "毛毡", "Hanf": "麻",
  "Kashmir": "羊绒", "Kunstpelz": "人造毛皮", "Leder": "皮革",
  "Linen": "亚麻", "Leinen": "亚麻", "Paillettenbesetzt": "亮片",
  "Pelz": "毛皮", "Samt": "天鹅绒", "Seide": "丝绸",
  "Synthetik": "合成", "Wolle": "羊毛",
  "Acryl": "亚克力", "Gummi": "橡胶", "Jute": "黄麻",
  "Kunstlammfell": "人造羊羔皮", "Kunstleder": "人造革", "Kunststoff": "塑料",
  "Lammfell": "羊羔皮", "Neopren": "氯丁橡胶", "Netz": "网布",
  "Nylon": "尼龙", "Polybaumwolle": "涤棉", "Polyester": "涤纶",
  "Polyester-Mischung": "涤纶混纺", "Polyethylen (PE)": "聚乙烯",
  "Polyethylenterephthalat (PET)": "聚酯纤维 PET", "Polyurethan": "聚氨酯",
  "Polyvinylchlorid": "聚氯乙烯 PVC", "Rattan": "藤", "Rayon": "人造丝",
  "Stroh": "稻草", "Thermoplastisches Polyurethan (TPU)": "TPU 热塑性聚氨酯",
  "Vinyl": "乙烯基", "Wildleder": "麂皮", "Wildlederimitat": "仿麂皮",

  // material (broader bag/case enum)
  "Ethylenvinylacetat": "EVA 乙烯醋酸", "Harz": "树脂", "Holz": "木",
  "Kork": "软木", "Palmenblatt": "棕榈叶", "Papier": "纸",
  "Pappe": "纸板", "PET": "PET", "PVC": "PVC",
  "Polycarbonat (PC)": "PC 聚碳酸酯", "Polyethylen": "聚乙烯",
  "Polypropylen": "聚丙烯", "Silikon": "硅胶",

  // style (DE bag PT)
  "Böhmisch": "波西米亚风", "Dekonstruiert": "解构",
  "Formell": "正式", "Westlich": "西部", "Zeitgenössisch": "当代",

  // strap_type
  "Anpassbar": "可调节", "Hand-Tragegurt": "手提",
  "Hüftgurt": "腰带", "Schulter": "单肩", "Schultertasche": "单肩斜挎",

  // department (DE uses "Baby - Jungen" with surrounding spaces)
  "Baby - Jungen": "男婴", "Baby - Mädchen": "女婴",
  "Damen": "女式", "Herren": "男式",
  "Jungen": "男童", "Mädchen": "女童",
  "Unisex Kinder": "中性儿童",

  // age_range_description
  "Erwachsener": "成人", "Kind": "儿童", "Baby": "婴儿", "Teen": "青少年",

  // pattern
  "Argyle": "菱形格", "Buchstabenmuster": "字母图案",
  "Camouflage": "迷彩", "Cartoon": "卡通", "Chevron": "人字形",
  "Einfarbig": "纯色", "Fischgrätmuster": "鱼骨纹",
  "Geblümt": "花卉", "Geometrisch": "几何", "Gepunktet": "波点",
  "Gestreift": "条纹", "Gingham": "小方格", "Herz": "心形",
  "Kariert": "格纹", "Moiré": "波纹", "Paisley": "佩斯利",
  "Schottenmuster": "苏格兰格", "Sterne": "星星", "Tartan": "苏格兰格",
  "Tierdruck": "动物纹",

  // item_shape
  "Achteckig": "八角形", "Blume": "花朵形", "Boston-Tasche": "波士顿包",
  "Dreieckig": "三角形", "Fass": "桶形", "Halbkreisförmig": "半圆",
  "Katze": "猫形", "Mond": "月牙形", "Oblong": "椭圆长形", "Oval": "椭圆",
  "Quadratisch": "正方形", "Rechteckig": "长方形", "Rund": "圆形",
  "Schale": "碗形", "Schmetterling": "蝴蝶", "Sechseckig": "六角形",
  "Stern": "星形", "Teigtasche": "饺子形", "Trapezförmig": "梯形",
  "Tropfenform": "水滴形", "U": "U形", "Wolke": "云朵",

  // care_instructions
  "Maschinenwäsche": "机洗",
  "Mit feuchtem Tuch abwischen": "湿布擦拭",
  "Mit trockenem Tuch abwischen": "干布擦拭",
  "Nur chemische Reinigung": "仅干洗",
  "Nur Handwäsche": "仅手洗"
};

// Reverse map: Chinese label → list of English enum codes. Multiple maps from
// the same Chinese ("中性" → ["Unisex", "unisex"]) appear when different
// schemas use different cases — caller picks the variant that's in the active
// schema's enum.
let _CN_TO_EN_CACHE = null;
function cnToEnEnumAll(cnValue) {
  if (!_CN_TO_EN_CACHE) {
    _CN_TO_EN_CACHE = {};
    for (const [en, cn] of Object.entries(CN_ENUM_LABELS)) {
      if (!_CN_TO_EN_CACHE[cn]) _CN_TO_EN_CACHE[cn] = [];
      _CN_TO_EN_CACHE[cn].push(en);
    }
  }
  return _CN_TO_EN_CACHE[cnValue] || [];
}

const LANGUAGE_ENUM_MARKERS = new Set([
  "arabic", "dutch", "english", "french", "german", "italian", "japanese",
  "mandarin", "polish", "portuguese", "spanish", "swedish", "turkish",
  "simplified_chinese", "traditional_chinese"
]);

const LANGUAGE_ENUM_LABELS_DE = {
  arabic: "Arabisch",
  dutch: "Niederländisch",
  english: "Englisch",
  french: "Französisch",
  german: "Deutsch",
  italian: "Italienisch",
  japanese: "Japanisch",
  mandarin: "Mandarin",
  polish: "Polnisch",
  portuguese: "Portugiesisch",
  spanish: "Spanisch",
  swedish: "Schwedisch",
  turkish: "Türkisch",
  simplified_chinese: "Chinesisch (vereinfacht)",
  traditional_chinese: "Chinesisch (traditionell)"
};

const LANGUAGE_ENUM_LABELS_EN = {
  arabic: "Arabic",
  dutch: "Dutch",
  english: "English",
  french: "French",
  german: "German",
  italian: "Italian",
  japanese: "Japanese",
  mandarin: "Mandarin",
  polish: "Polish",
  portuguese: "Portuguese",
  spanish: "Spanish",
  swedish: "Swedish",
  turkish: "Turkish",
  simplified_chinese: "Simplified Chinese",
  traditional_chinese: "Traditional Chinese"
};

function isLanguageEnumInfo(enumInfo) {
  const enums = enumInfo?.enums;
  if (!Array.isArray(enums)) return false;
  return enums.some((v) => LANGUAGE_ENUM_MARKERS.has(String(v).toLowerCase()));
}

function formatLanguageEnumFallback(value) {
  return String(value || "")
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function getLanguageEnumDisplayLabel(enumInfo, value) {
  if (typeof value !== "string" || !isLanguageEnumInfo(enumInfo)) return null;
  const key = value.toLowerCase();
  const map = String(state.locale || "").startsWith("de") ? LANGUAGE_ENUM_LABELS_DE : LANGUAGE_ENUM_LABELS_EN;
  return map[key] || LANGUAGE_ENUM_LABELS_EN[key] || formatLanguageEnumFallback(value);
}

const COUNTRY_TO_DEFAULT_LANGUAGE = {
  GB: "english",
  UK: "english",
  IE: "english",
  US: "english",
  CA: "english",
  AU: "english",
  DE: "german",
  FR: "french",
  IT: "italian",
  ES: "spanish",
  MX: "spanish",
  NL: "dutch",
  SE: "swedish",
  PL: "polish"
};

function normalizeEnumMatchText(value) {
  return String(value ?? "")
    .trim()
    .toLowerCase()
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ");
}

function findEnumValueByCandidates(enumInfo, candidates) {
  const enums = Array.isArray(enumInfo?.enums) ? enumInfo.enums : [];
  if (enums.length === 0) return "";
  const wanted = new Set((candidates || []).map(normalizeEnumMatchText).filter(Boolean));
  if (wanted.size === 0) return "";
  for (let i = 0; i < enums.length; i++) {
    const raw = enums[i];
    const labels = [
      raw,
      enumInfo?.names?.[i],
      getEnumDisplayLabel(enumInfo, raw)
    ];
    if (labels.some((label) => wanted.has(normalizeEnumMatchText(label)))) return raw;
  }
  return "";
}

function defaultLanguageEnumValue(enumInfo) {
  const country = normalizeCountryCode(countryForCurrentShop()) || "GB";
  const language = COUNTRY_TO_DEFAULT_LANGUAGE[country] || "english";
  const label = LANGUAGE_ENUM_LABELS_EN[language] || formatLanguageEnumFallback(language);
  return findEnumValueByCandidates(enumInfo, [language, label]);
}

// Common country name → ISO-3166 alpha-2 (Amazon country_of_origin enum format)
const COUNTRY_NAME_TO_ISO = {
  china: "CN", "p.r. china": "CN", prc: "CN",
  "united kingdom": "GB", uk: "GB", britain: "GB", "great britain": "GB",
  "united states": "US", usa: "US", "u.s.a.": "US", america: "US",
  germany: "DE", deutschland: "DE",
  france: "FR", italy: "IT", spain: "ES", japan: "JP", india: "IN",
  vietnam: "VN", "viet nam": "VN", bangladesh: "BD", turkey: "TR",
  taiwan: "TW", "hong kong": "HK", "south korea": "KR", korea: "KR",
  thailand: "TH", indonesia: "ID", philippines: "PH", malaysia: "MY",
  canada: "CA", mexico: "MX", brazil: "BR", australia: "AU"
};

// Extract Amazon attribute values from the competitor scrape and translate
// them into SP-API attribute shape. Returns a plain { attr: scalarValue } map
// — caller uses setIfEmpty so it never overwrites operator input or values
// already set by other init steps.
function schemaAcceptsBrowseNode(schema, nodeId) {
  if (!schema || !nodeId) return false;
  const valueSchema = schema.items?.properties?.value;
  const enumInfo = extractEnumInfo(valueSchema || {});
  if (!enumInfo.enums || enumInfo.enums.length === 0) return true;
  return enumInfo.enums.includes(String(nodeId));
}

// 竞品节点 ID 是来源站点的(如 .com.au 抓的),跨站点时不会出现在当前
// marketplace 的 enum 里 —— 按末级类目名在本站点 enum 里找同名节点兜底。
function browseNodeEnumMatchByLeaf(schema, candidate) {
  const valueSchema = schema.items?.properties?.value;
  const enumInfo = extractEnumInfo(valueSchema || {});
  const enums = enumInfo.enums || [];
  const names = enumInfo.names || [];
  if (enums.length === 0) return "";
  const leaf = normalizePtMatchText(browseNodeLeafDisplay(candidate) || candidate.shortLabel || "");
  if (!leaf) return "";
  let pathHit = "";
  for (let i = 0; i < enums.length; i++) {
    const label = String(names[i] != null ? names[i] : enums[i]);
    const segs = label.split(">").map((s) => normalizePtMatchText(s)).filter(Boolean);
    const tail = segs.length ? segs[segs.length - 1] : normalizePtMatchText(label);
    if (tail === leaf) return String(enums[i]);          // 末级同名,最优
    if (!pathHit && segs.includes(leaf)) pathHit = String(enums[i]);  // 路径里出现,次优
  }
  return pathHit;
}

function applyCompetitorBrowseNodeDefault() {
  // 目录搜类目选中的节点优先(2026-07-24,与后台同建法):运营是对着真实在售商品
  // 点的类目,比竞品推断更权威;应用成功就不再走竞品节点逻辑。
  if (applyCatalogBrowseNodePick()) return true;
  const schema = state.schemaData?.schema?.properties?.recommended_browse_nodes;
  if (!schema) return false;
  // 已填值校验:换 PT 后残留的旧节点不在新 enum 里 = 提交必拒,视为未填清掉
  if (hasValue(state.formData.recommended_browse_nodes)) {
    const raw = state.formData.recommended_browse_nodes;
    const cur = Array.isArray(raw) ? String(raw[0] || "") : String(scalarFormValue(raw) || "");
    if (!cur || schemaAcceptsBrowseNode(schema, cur)) return false;
    state.formData.recommended_browse_nodes = "";
    console.log(`[competitor-node] 清掉不在当前 PT enum 里的残留节点 ${cur}`);
  }
  const candidate = competitorBrowseNodeCandidate();
  if (!candidate?.id) return false;
  let nodeId = "";
  let sourceLabel = `竞品类目:${candidate.label || candidate.id}`;
  if (schemaAcceptsBrowseNode(schema, candidate.id)) {
    nodeId = String(candidate.id);
  } else {
    nodeId = browseNodeEnumMatchByLeaf(schema, candidate);
    if (nodeId) sourceLabel = `竞品类目同名节点:${browseNodeLeafDisplay(candidate)} → ${nodeId}`;
  }
  if (!nodeId) return false;
  state.formData.recommended_browse_nodes = nodeId;
  recordFieldSource("recommended_browse_nodes", "competitor", sourceLabel);
  console.log(`[competitor-node] recommended_browse_nodes = ${nodeId} (${candidate.label})`);
  return true;
}

function singleFieldKeyForCompetitorSchema(schema) {
  const props = schema?.items?.properties || {};
  const meta = new Set(["marketplace_id", "language_tag", "currency"]);
  const meaningful = Object.keys(props).filter((k) => !meta.has(k));
  return meaningful.length === 1 && meaningful[0] !== "value" ? meaningful[0] : "";
}

function valueSchemaForCompetitorTarget(schema) {
  const direct = schema?.items?.properties?.value;
  if (direct) return direct;
  const key = singleFieldKeyForCompetitorSchema(schema);
  if (!key) return null;
  const sub = schema.items?.properties?.[key];
  return sub?.items?.properties?.value || sub || null;
}

function formValueForCompetitorTarget(schema, value) {
  const key = singleFieldKeyForCompetitorSchema(schema);
  if (!key) return value;
  return [{
    marketplace_id: state.marketplaceId,
    [key]: value
  }];
}

function competitorSuggestionValueForSchema(schema, value) {
  return formValueForCompetitorTarget(schema, value);
}

function deriveAttrsFromCompetitor(competitor, schemaProps) {
  if (!competitor || !schemaProps) return {};
  const out = {};
  const browseCandidate = competitorBrowseNodeCandidate();
  if (
    browseCandidate?.id
    && schemaProps.recommended_browse_nodes
    && schemaAcceptsBrowseNode(schemaProps.recommended_browse_nodes, browseCandidate.id)
  ) {
    out.recommended_browse_nodes = browseCandidate.id;
  }
  const suggestionInfo = competitorSuggestionInfoForSchema(competitor.suggestions || {});
  const merged = { ...suggestionInfo, ...(competitor.productDetails || {}), ...(competitor.productInfo || {}) };
  for (const [rawKey, rawVal] of Object.entries(merged)) {
    if (rawVal == null) continue;
    const val = String(rawVal).trim();
    if (!val) continue;
    // Skip housekeeping fields that aren't product attributes
    if (/^(asin|upc|ean|isbn|gtin|best\s*sellers?\s*rank)/i.test(rawKey)) continue;
    // "Item weight" / "Item Dimensions" parsed separately by dim init step
    if (/item\s*(weight|dimensions)/i.test(rawKey)) continue;
    // Normalize German umlauts + ß to ASCII multi-letter equivalents BEFORE
    // stripping non-word chars. Otherwise "Kapazität" → "kapazit_t" (umlaut
    // becomes a space) which is unmatchable. After this step + NFD strip,
    // 'Trägerart' → 'traegerart', 'Größe' → 'groesse', 'Verschluss' → 'verschluss'.
    const normalized = rawKey
      .replace(/ä/g, "ae").replace(/Ä/g, "Ae")
      .replace(/ö/g, "oe").replace(/Ö/g, "Oe")
      .replace(/ü/g, "ue").replace(/Ü/g, "Ue")
      .replace(/ß/g, "ss")
      .normalize("NFD").replace(/[̀-ͯ]/g, "");
    const snake = normalized.toLowerCase()
      .replace(/[?()]/g, "")
      .replace(/[^\w\s]/g, " ")
      .replace(/\s+/g, "_")
      .replace(/^_+|_+$/g, "");
    // Resolve target(s). Array aliases broadcast: every candidate that exists
    // in the schema gets the same value. This covers semantically-paired
    // attributes (department + target_gender, size + size_info, material +
    // fabric_type) without listing every variant separately. For arrays that
    // are pure alternatives (e.g. bag_style vs case_style vs style — only one
    // PT-specific name exists), broadcast is a no-op since the others miss.
    const aliasEntry = COMPETITOR_KEY_ALIASES[snake];
    let targets = [];
    if (Array.isArray(aliasEntry)) {
      targets = aliasEntry.filter((t) => schemaProps[t]);
    } else if (typeof aliasEntry === "string" && schemaProps[aliasEntry]) {
      targets = [aliasEntry];
    }
    if (targets.length === 0 && schemaProps[snake]) targets = [snake];
    if (targets.length === 0) continue;

    for (const target of targets) {
      // Competitors' warranty terms are not promises made by our shop.
      if (target === "warranty_description") continue;
      // Skip measurement-typed targets (items has both value + unit sub-props,
      // e.g. capacity). Writing a scalar string "32 Liter" into a field that
      // the renderer expects as [{value, unit, marketplace_id}] makes the input
      // render empty AND submits an unparsed unit. Better to leave it blank for
      // the operator to fill in until a proper "N unit" parser is added.
      const itemProps = schemaProps[target].items?.properties || {};
      if (itemProps.unit && itemProps.value) continue;

      // Per-attribute value transforms
      let finalVal = val;
      // Competitor "Unit Count / Anzahl von Einheiten" often contains Amazon's
      // normalized decimal-ish value (for example 4000001) instead of the real
      // pack size. Never copy that into unit_count; use our title/SKU-derived
      // default instead. number_of_items is safe only when it is a small integer.
      if (target === "unit_count") continue;
      if (target === "number_of_items") {
        const count = saneItemCount(finalVal);
        if (!count) continue;
        finalVal = count;
      }
      if (target === "country_of_origin") {
        const iso = COUNTRY_NAME_TO_ISO[String(val).toLowerCase()];
        if (!iso) continue;
        finalVal = iso;
      }
      // Enum check: competitor value must be in the enum (case-insensitive fuzzy
      // match) — Amazon will reject the listing otherwise. Skip THIS target if
      // the value can't match its enum; other targets in the broadcast may still
      // accept it (e.g. "unisex" passes target_gender's enum but department
      // needs "Unisex" — the fuzzy match handles that case-insensitively).
      const targetSchema = schemaProps[target];
      const valueSchema = valueSchemaForCompetitorTarget(targetSchema);
      if (valueSchema) {
        const enumInfo = extractEnumInfo(valueSchema);
        if (Array.isArray(enumInfo.enums) && enumInfo.enums.length > 0) {
          if (!enumInfo.enums.includes(finalVal)) {
            const lower = String(finalVal).toLowerCase();
            let fuzzy = enumInfo.enums.find((e) => String(e).toLowerCase() === lower);
            if (!fuzzy) {
              // Try German → English translation for known DE enum values
              // (Amazon DE often returns German labels but PT enums are English).
              const translated = COMPETITOR_VALUE_DE_TO_EN[lower];
              if (translated) {
                fuzzy = enumInfo.enums.find((e) => String(e).toLowerCase() === translated.toLowerCase());
              }
            }
            if (fuzzy) finalVal = fuzzy;
            else continue;
          }
        }
      }
      out[target] = formValueForCompetitorTarget(targetSchema, finalVal);
    }
  }
  return out;
}

function competitorSuggestionInfoForSchema(cs) {
  if (!cs || typeof cs !== "object") return {};
  const out = {};
  const put = (key, value) => {
    if (hasValue(value)) out[key] = value;
  };
  put("model_name", cs.modelName);
  put("model_number", cs.modelNumber);
  put("style", cs.style);
  put("target_gender", cs.targetGender);
  put("age_range_description", cs.ageRangeDescription);
  put("fabric_type", cs.fabricType);
  put("item_type_name", cs.productTypeName);
  put("care_instructions", cs.careInstructions);
  put("country_of_origin", cs.countryOfOrigin);
  put("outer_material", cs.outerMaterial);
  put("inner_material", cs.innerMaterial);
  put("closure_type", cs.closureType);
  put("strap_type", cs.strapType);
  put("handle_material", cs.handleMaterial);
  put("recommended_uses_for_product", cs.recommendedUses);
  put("special_feature", cs.specialFeature);
  put("item_shape", cs.itemShape);
  put("pattern", cs.pattern);
  put("color", cs.color);
  return out;
}

// Apply competitor-derived attributes via setIfEmpty (won't overwrite operator
// edits or existing defaults). Returns the count of fields filled — caller
// usually re-renders the form to surface them.
function applyCompetitorAttrs() {
  if (!state.competitor || !state.schemaData?.schema?.properties) return 0;
  const schemaProps = state.schemaData.schema.properties;
  const derived = deriveAttrsFromCompetitor(state.competitor, schemaProps);
  let n = 0;
  for (const [k, v] of Object.entries(derived)) {
    if (PROCUREMENT_FACT_ATTRS.has(k)) continue;
    if (!hasValue(state.formData[k])) {
      state.formData[k] = v;
      recordFieldSource(k, "competitor", "竞品 schema 值");
      n++;
    }
  }
  // Competitor specifications describe another product; procurement supplies measurements.
  const cs = state.competitor.suggestions || {};
  // Counts parsed by extractCompetitorSuggestions (server-side). number_of_pockets
  // also accepts 0 (no pockets) — the server's parsePocketCountFromText returns 0
  // for "No pockets" / "无口袋" / "keine Taschen". Setting 0 is meaningful, so
  // accept it (hasValue treats 0 as falsy → never overwrites manual 0 entry, fine).
  const setIntIfEmpty = (attr, val) => {
    if (val === null || val === undefined) return;
    if (!schemaProps[attr]) return;
    if (hasValue(state.formData[attr])) return;
    state.formData[attr] = Number(val);
    recordFieldSource(attr, "competitor", "竞品 schema 值");
    n++;
  };
  setIntIfEmpty("number_of_pockets", cs.numberOfPockets);
  setIntIfEmpty("number_of_compartments", cs.numberOfCompartments);
  setIntIfEmpty("number_of_handles", cs.numberOfHandles);

  if (n > 0) console.log(`[competitor-apply] filled ${n} fields:`, Object.keys(derived));
  return n;
}

// Mirror of server-side stripDescriptionArtifacts — applied when seeding
// formData from 飞书 / AI-cache / draft so already-polluted descriptions get
// cleaned even though the AI prompt has been updated server-side.
const _DESC_SECTION_LABELS = [
  "Product Description", "Product Feature", "Product Features",
  "Specifications & Notes", "Specifications and Notes", "Specifications",
  "Important Notes", "Important Note",
  "Package Includes", "Package Contents", "Package Include",
  "产品描述", "产品特点", "产品功能", "包装清单", "注意事项",
  "Produktbeschreibung", "Produktmerkmale", "Lieferumfang", "Wichtige Hinweise"
];
function stripDescriptionArtifactsFrontend(s) {
  if (!s || typeof s !== "string") return s;
  let out = s;
  // Strip ```html ... ``` fences
  out = out.replace(/^\s*```(?:html|HTML)?\s*\n?/, "").replace(/\n?```\s*$/, "");
  // Strip leading section label + everything ornamental after it (emoji,
  // zero-width chars, NBSP, punctuation) up to first real word char.
  // Wide unicode range covers most Amazon-style decorations.
  const ORNAMENT_CLASS =
    "[\\s\\u00A0\\u200B-\\u200D\\u2000-\\u206F\\u2700-\\u27BF\\u{1F300}-\\u{1FFFF}:：•·\\-—|]*";
  for (const lbl of _DESC_SECTION_LABELS) {
    const re = new RegExp(`^${ORNAMENT_CLASS}${lbl}${ORNAMENT_CLASS}`, "iu");
    if (re.test(out)) {
      out = out.replace(re, "");
      // Some descriptions stack two labels: "Product Description📝 Produktmerkmale...".
      // Run the loop a second time so the inner label ("Produktmerkmale") also gets eaten.
      for (const lbl2 of _DESC_SECTION_LABELS) {
        const re2 = new RegExp(`^${ORNAMENT_CLASS}${lbl2}${ORNAMENT_CLASS}`, "iu");
        if (re2.test(out)) { out = out.replace(re2, ""); break; }
      }
      break;
    }
  }
  // Strip 【brackets】
  out = out.replace(/【[^】]{2,40}】/g, "");
  out = out.replace(/\s*🚀\s*/gu, "\n\n");
  return out.trim();
}

// ★ 2026-07-30:下面这两条规则**会删掉正文**,只许对 AI 生成的原始输出用,
// 绝不能碰运营手打/粘贴的内容。
//
// 它们本来长在 stripDescriptionArtifactsFrontend 里 —— 而那个函数在
// **编辑器渲染**(renderField)和**提交**(formatProductDescriptionForAmazon)
// 两条路上都会跑,于是运营贴进去的描述当场就被吞掉:
//   实证 演示人员036 2026-07-30 DEMO-SKU-e5a58fca:1197 字符贴进去只剩 770,
//   "PACKAGE INCLUDES" 和 "WARM TIPS" 两整段(427 字符)静默消失;
//   全量盘点近 120 天 68 条可比对的提交里 14 条中招(21%),平均每条丢 713 字符,
//   最惨的 PHQ26C0004 从 3468 砍到 1379(丢 60%)。
// 这违反「禁止静默改写运营输入」。该函数的合同一直只是"去装饰前缀"
// (界面上那个按钮也只写了「一键清理前缀」),删正文是后来为治 AI 输出硬加进去的。
function stripDescriptionTailSections(s) {
  if (!s || typeof s !== "string") return s;
  let out = s;
  // 2026-07-03 守卫:只剥「确实长在尾巴上」的段(命中点须在后半段)。现役文案会把
  // **Product Specifications:** 当正文中段小节(实证 PHN26X0073 从 13% 处命中,
  // 1898 字符被整段误删只剩开头一段"文案只抓了一半")——中段合法小节保留不动。
  const _stripTailSection = (text, re) => {
    const m = re.exec(text);
    if (!m || m.index < text.length * 0.5) return text;
    return text.slice(0, m.index).replace(/[\s*_#:：\-—|]+$/u, "").trimEnd();
  };
  out = _stripTailSection(out, /\b(?:Specifications\s*(?:&|and)\s*Notes|Sp[ée]cifications(?:\s*(?:et|&)\s*notes)?)\s*:?[\s\S]*$/iu);
  out = _stripTailSection(out, /(?:📦\s*)?Package Includes[\s\S]*$/iu);
  out = _stripTailSection(out, /(?:⚠️\s*)?Important Notes[\s\S]*$/iu);
  // 段首全大写小标题整条删掉(AI 爱把五点小标题原样塞进描述)。
  // ★ 这条对人工排版是灾难:"TAKE PEGS WHERE THE WASHING GOES\n\nKeep loose…"
  //   连标题带走,实测 166 → 95 字符两个小标题全没 —— 同样只对 AI 输出用。
  out = out.replace(
    /(^|\n{2,})\s*([A-ZÀ-ÖØ-Þ0-9][A-ZÀ-ÖØ-Þ0-9 &'’+\-/]{8,80})\s+(?=[A-ZÀ-ÖØ-öø-ÿ][a-zà-öø-ÿ])/gu,
    "$1"
  );
  return out.trim();
}

function setIfEmpty(name, value) {
  if (value === null || value === undefined || value === "") return;
  // Specifically scrub product_description on the way in — leaked "Product
  // Description" / "📝 Produktmerkmale" prefixes from old data are noise.
  if (name === "product_description" && typeof value === "string") {
    value = normalizeDescriptionForEditor(value);
    if (!value) return;
  }
  if (name === "item_name") value = normalizeItemNameValue(value);
  if (state.formData[name] === undefined) state.formData[name] = value;
}

function buildSuggestions(product, feishuFields, competitor) {
  const fs = feishuFields?.data || feishuFields || {};
  const suggestions = {};
  const push = (attr, source, value, label) => {
    let normalizedValue = attr === "product_description" && typeof value === "string"
      ? normalizeDescriptionForEditor(value)
      : value;
    if (attr === "item_name") normalizedValue = normalizeValueForFieldPath(attr, normalizedValue);
    if (!hasValue(normalizedValue)) return;
    if (!suggestions[attr]) suggestions[attr] = [];
    suggestions[attr].push({ source, value: normalizedValue, label });
  };

  // Feishu final fields
  push("item_name", "feishu", fs.finalTitle || fs.aiTitle || fs["最终标题"] || fs["AI辅助标题"], "文案库最终标题");
  push("product_description", "feishu", fs.finalDescription || fs["最终产品描述"], "文案库最终描述");
  push("generic_keyword", "feishu", fs.finalKeywords || fs.searchTerms || fs["最终搜索关键词"] || fs["Search Terms"], "文案库搜索关键词");
  // bullet_point: split copy-library 最终五点
  const bullets = fs.finalBullets || fs["最终五点"];
  if (bullets) {
    const arr = splitTextList(bullets).slice(0, 5);
    push("bullet_point", "feishu", arr, "文案库五点");
  }
  // ★ 商品亮点:Amazon 侧属性名是 title_differentiation(schema 标题 "Item Highlight"),
  //   不是我们库里的 item_highlights。这里以前一条都没推,于是动态表单里那个
  //   「Item Highlight」输入框永远是空的,运营不手打就上不去 —— DEMO-9A3B-AU/DEMO-4FEB-AU
  //   81 条线上 listing 亮点 81/81 全空就是这么来的(2026-07-30 查实)。
  const highlights = fs.itemHighlights || fs.finalItemHighlights || fs["商品亮点"] || fs["Item Highlights"];
  if (highlights) {
    for (const attr of currentHighlightAttrNames()) {
      push(attr, "feishu", String(highlights).trim(), "文案库商品亮点");
    }
  }

  // Shop brands (historical brands used in listing.seller_brand for this sid).
  // Pushed FIRST so they appear at the top of the brand suggestions panel — the
  // operator usually wants to reuse one of the storefront's existing brands.
  for (const sb of (state.shopBrands || [])) {
    const label = `本店品牌 · ${sb.brand}${sb.count ? ` (${sb.count})` : ""}`;
    push("brand", "shop", sb.brand, label);
    push("manufacturer", "shop", sb.brand, label);
  }

  // MySQL product info
  push("brand", "mysql", product.brandName || product.brand_name, "MySQL 品牌");
  push("manufacturer", "mysql", product.brandName || product.brand_name, "MySQL 品牌");
  push("model_name", "mysql", product.spu, "MySQL SPU");

  // Competitor data (if fetched). Top-level fields + parsed suggestions object.
  if (competitor) {
    const browseNode = competitorBrowseNodeCandidate();
    if (browseNode?.id) {
      push("recommended_browse_nodes", "competitor", browseNode.id, `最内层类目: ${browseNodeLeafDisplay(browseNode)}`);
    }
    push("item_name", "competitor", competitor.title, "竞品标题");
    push("brand", "competitor", competitor.brand, "竞品品牌");
    push("manufacturer", "competitor", competitor.manufacturer, "竞品制造商");
    push("product_description", "competitor", competitor.description, "竞品描述");
    push("color", "competitor", competitor.color, "竞品颜色");
    push("material", "competitor", competitor.material, "竞品材质");
    push("country_of_origin", "competitor", competitor.countryOfOrigin, "竞品产地");
    if (Array.isArray(competitor.bullets)) push("bullet_point", "competitor", competitor.bullets, "竞品五点");

    // Parsed suggestions (server extracts these from productInfo on en_GB fetch).
    // Each one becomes a "应用" strip on the corresponding field.
    const cs = competitor.suggestions || {};
    if (cs.numberOfPockets !== null && cs.numberOfPockets !== undefined) {
      const label = cs.numberOfPockets === 0
        ? `竞品: 无口袋 (0)${cs.pocketDescription ? ` · ${cs.pocketDescription}` : ""}`
        : `竞品: ${cs.numberOfPockets} 个口袋`;
      push("number_of_pockets", "competitor", cs.numberOfPockets, label);
    }
    if (cs.numberOfCompartments !== null && cs.numberOfCompartments !== undefined) {
      push("number_of_compartments", "competitor", cs.numberOfCompartments, `竞品: ${cs.numberOfCompartments} 个隔层`);
    }
    if (cs.numberOfHandles !== null && cs.numberOfHandles !== undefined) {
      push("number_of_handles", "competitor", cs.numberOfHandles, `竞品: ${cs.numberOfHandles} 个手柄`);
    }
    if (cs.strapType) push("strap_type", "competitor", cs.strapType, `竞品: ${cs.strapType}`);
    if (cs.closureType) push("closure", "competitor", cs.closureType, `竞品: ${cs.closureType}`);
    if (cs.outerMaterial) push("outer", "competitor", cs.outerMaterial, `竞品外材质: ${cs.outerMaterial}`);
    if (cs.innerMaterial) push("inner", "competitor", cs.innerMaterial, `竞品内材质: ${cs.innerMaterial}`);
    if (cs.handleMaterial) push("handle_material", "competitor", cs.handleMaterial, `竞品手柄材质: ${cs.handleMaterial}`);
    if (cs.itemShape) push("item_shape", "competitor", cs.itemShape, `竞品形状: ${cs.itemShape}`);
    if (cs.pattern) push("pattern", "competitor", cs.pattern, `竞品图案: ${cs.pattern}`);
    if (cs.specialFeature) push("special_feature", "competitor", cs.specialFeature, `竞品特色: ${cs.specialFeature}`);
    if (cs.recommendedUses) push("recommended_uses_for_product", "competitor", cs.recommendedUses, `竞品推荐用途: ${cs.recommendedUses}`);
    if (cs.style) push("style", "competitor", cs.style, `竞品风格: ${cs.style}`);
    if (cs.fabricType) push("fabric_type", "competitor", cs.fabricType, `竞品面料: ${cs.fabricType}`);
    if (cs.careInstructions) push("care_instructions", "competitor", cs.careInstructions, `竞品护理: ${cs.careInstructions}`);
    if (cs.targetGender) push("target_gender", "competitor", cs.targetGender, `竞品: ${cs.targetGender}`);
    if (cs.ageRangeDescription) push("age_range_description", "competitor", cs.ageRangeDescription, `竞品: ${cs.ageRangeDescription}`);
    if (cs.productTypeName) push("item_type_name", "competitor", cs.productTypeName, `竞品类型: ${cs.productTypeName}`);
    if (cs.modelName) push("model_name", "competitor", cs.modelName, `竞品型号: ${cs.modelName}`);
    if (cs.modelNumber) push("model_number", "competitor", cs.modelNumber, `竞品型号编码: ${cs.modelNumber}`);
  }

  return suggestions;
}

// ============================================================
// Schema form renderer
// ============================================================
// rAF debounce: chip add / image swap / suggestion apply often fire 3-5 setters
// in one tick. Without coalescing, renderSchemaForm runs N times — on schemas
// with 100+ fields this stutters the UI noticeably. With rAF, we collapse all
// same-frame triggers into one paint.
let _renderPending = false;
function renderSchemaForm() {
  if (_renderPending) return;
  _renderPending = true;
  requestAnimationFrame(() => {
    _renderPending = false;
    _renderSchemaFormImpl();
  });
}
function _renderSchemaFormImpl() {
  const data = state.schemaData;
  if (!data || !data.schema) {
    $("formBody").innerHTML = '<div class="stage-empty">Schema 数据为空</div>';
    return;
  }
  // Recompute conditional-required set (allOf/if-then) based on current formData
  refreshConditionalRequired();
  const groups = computeGroupedFields(data);
  state.groupOrder = groups.map((g) => g.name);
  if (!state.groupActive || !state.groupOrder.includes(state.groupActive)) {
    state.groupActive = state.groupOrder[0];
  }
  renderFormTabs(groups);
  renderFormBody(groups);
  updateRequiredProgress();
  updateCopyFromExistingLink();
  updateGtinPreWarn();
}

// 第三步(填表单)顶部:提前预警「此商品无真实条码 → 提交将走 GTIN 豁免」,
// 免得用户填完一堆、到第四步预校验才被 Amazon 8560 告知要豁免(像 Seller Central 那样提前提示)。
// 与提交管线同口径:有真实 EAN/UPC 或已选「从现有商品复制」→ 不预警;实时随表单更新。
function updateGtinPreWarn() {
  const banner = document.getElementById("gtinPreWarn");
  if (!banner) return;
  const allProps = state.schemaData?.schema?.properties || {};
  const usingExistingAsin = !!normalizeAsinCandidate(state.copyExistingAsin);
  const ext = state.formData?.externally_assigned_product_identifier;
  const hasRealGtin = Array.isArray(ext) && ext.some((v) => isValidGtinValue(v?.value));
  const ptSupportsExemption = !!allProps.supplier_declared_has_product_identifier_exemption;

  if (usingExistingAsin || hasRealGtin) {
    banner.hidden = true;
    banner.innerHTML = "";
    return;
  }
  banner.hidden = false;
  banner.style.cssText =
    "margin:0 0 14px;padding:11px 14px;border-radius:8px;font-size:13px;line-height:1.65;border:1px solid;";
  if (ptSupportsExemption) {
    banner.style.background = "#fff8e6";
    banner.style.borderColor = "#f0c36d";
    banner.style.color = "#8a5a00";
    banner.innerHTML =
      "⚠️ <b>此商品没有真实条码(EAN/UPC)</b> — 提交时会自动以 <b>GTIN 豁免</b>(无编码新建 ASIN)方式上报。" +
      "<br>前提:<b>该品牌已在 Amazon Brand Registry 注册</b>。否则到第四步会被亚马逊以 8560 拒绝。" +
      "<br>替代:在「产品详情」里填真实 EAN-13 / UPC-12,或点左侧「📋 从现有商品复制」关联已上架同款 ASIN。";
  } else {
    banner.style.background = "#fdecec";
    banner.style.borderColor = "#e3a0a0";
    banner.style.color = "#a3281f";
    banner.innerHTML =
      "⛔ <b>此商品没有真实条码,且当前 Product Type 不支持 GTIN 豁免</b> — 必须填真实 EAN-13 / UPC-12 才能提交;" +
      "或点左侧「📋 从现有商品复制」关联已上架同款 ASIN。";
  }
}

// Map SP-API propertyGroup → Amazon Seller Central UI tab (matches the user-facing layout).
// SP-API returns 7 groups (product_identity / product_details / safety_and_compliance / offer /
// fulfillment / shipping / images / variations / compliance). Amazon UI rolls them into 5 tabs.
const UI_GROUP_MERGE = {
  product_identity: "product_details",
  product_details: "product_details",
  compliance: "safety_and_compliance",
  safety_and_compliance: "safety_and_compliance",
  fulfillment: "offer",
  shipping: "offer",
  offer: "offer",
  images: "images",
  variations: "variations"
};

const UI_GROUP_DISPLAY_NAMES = {
  product_details: "产品详情",
  safety_and_compliance: "安全与合规",
  offer: "报价",
  images: "图片",
  variations: "变种"
};

// Tab display order matches Amazon Seller Central:
//   产品详情 → 图片 → 变种 → 报价 → 安全与合规
const UI_GROUP_ORDER = ["product_details", "images", "variations", "offer", "safety_and_compliance"];

// Tabs that ALWAYS show in the tab bar even if no field matches the current
// attribute filter (必填 / 推荐 / 所有属性). Amazon Seller Central keeps these
// as stable navigation entries — e.g. "变种" tab must exist so the seller can
// flip between parent/child SKU mode, even when none of variation_theme /
// parentage_level / child_parent_sku_relationship is technically required.
const ALWAYS_VISIBLE_GROUPS = new Set(["variations"]);

function computeGroupedFields(data) {
  const schema = data.schema;
  const meta = data.metaSchema;
  const groupsCfg = data.propertyGroups || [];
  const requiredSet = new Set(schema.required || []);
  const allProps = schema.properties || {};

  const placed = new Set();
  // Merged groups keyed by the UI group name (product_details, offer, etc.)
  const merged = new Map();
  const ensureGroup = (uiName) => {
    if (!merged.has(uiName)) {
      merged.set(uiName, {
        name: uiName,
        displayName: UI_GROUP_DISPLAY_NAMES[uiName] || uiName,
        fields: [],
        fieldNames: new Set()
      });
    }
    return merged.get(uiName);
  };

  for (const gc of groupsCfg) {
    const uiName = UI_GROUP_MERGE[gc.name] || gc.name;
    const group = ensureGroup(uiName);
    for (const f of (gc.fields || [])) {
      if (!allProps[f]) continue;
      if (LISTING_CREATE_HIDDEN.has(f)) { placed.add(f); continue; }
      if (group.fieldNames.has(f)) continue;
      group.fields.push(buildFieldDescriptor(f, allProps[f], meta?.properties?.[f], requiredSet.has(f), uiName));
      group.fieldNames.add(f);
      placed.add(f);
    }
  }

  // Any unplaced schema property → put in "其它" so it's still reachable under 所有属性
  const unplaced = Object.keys(allProps).filter((f) => !placed.has(f) && !LISTING_CREATE_HIDDEN.has(f));
  if (unplaced.length > 0) {
    const other = ensureGroup("_other");
    other.displayName = "其它";
    for (const f of unplaced) {
      if (other.fieldNames.has(f)) continue;
      other.fields.push(buildFieldDescriptor(f, allProps[f], meta?.properties?.[f], requiredSet.has(f), "_other"));
      other.fieldNames.add(f);
    }
  }

  // Sort by Amazon UI tab order, then any unrecognized groups, then _other
  const groups = [...merged.values()];
  const positionOf = (name) => {
    const idx = UI_GROUP_ORDER.indexOf(name);
    if (idx >= 0) return idx;
    if (name === "_other") return 999;
    return 100 + name.length;
  };
  groups.sort((a, b) => positionOf(a.name) - positionOf(b.name));

  // Apply attribute filter (required / recommended / all). ALWAYS_VISIBLE_GROUPS
  // bypass the per-field filter so the tab always appears with its full field
  // list (matches Amazon Seller Central's stable navigation behavior).
  return groups.map((g) => ({
    name: g.name,
    displayName: g.displayName,
    fields: ALWAYS_VISIBLE_GROUPS.has(g.name)
      ? g.fields
      : g.fields.filter((f) => fieldMatchesFilter(f, state.attrFilter))
  })).filter((g) => g.fields.length > 0 || ALWAYS_VISIBLE_GROUPS.has(g.name));
}

// Three-tier filter:
//   - 必填: SP-API Product Type Definition schema.required + live VALIDATION_PREVIEW missing attrs
//   - 推荐: 必填 + common Seller Central fields when this Product Type exposes them
//   - 所有: every field in the schema

// SUPPLEMENTAL required list — only fields Amazon Seller Central UI marks with red * BUT the
// probe (/api/listing-required via VALIDATION_PREVIEW) misses. The probe is the authoritative
// per-category source — DO NOT add category-specific fields here (style/material/fabric_type
// etc. — those are returned by the probe ONLY for categories where they actually apply).
//
// Probe blind spots (need supplementing here):
//   - main_product_image_locator: Amazon validates images via separate Uploads API, not Listings
//   - fulfillment_availability / condition_type: probe treats listing as
//     catalog-only so doesn't flag these as missing, but Amazon UI shows them required
const AMAZON_REQUIRED_NAMES = new Set([
  "main_product_image_locator",
  "fulfillment_availability",
  "condition_type",
  // Seller Central's "您的价格". Without it Amazon creates a catalog shell or
  // leaves Manage Inventory in "报价缺失".
  "purchasable_offer",
  // generic_keyword (Search Terms) — universal across every PT and the most
  // important SEO field. Probe doesn't return it as required (Amazon technically
  // accepts blank), but blank Search Terms tanks indexing — force operators to
  // fill it. Free-form short string, no PT-specific enum concerns.
  "generic_keyword"
]);

// Fields we intentionally treat as required whenever the selected Product Type
// exposes them. Amazon's probe can miss these in some PTs/locales, but leaving
// them optional causes late VALIDATION_PREVIEW failures.
const REQUIRED_WHEN_SCHEMA_PRESENT = new Set([
  "unit_count"
]);

// Fields that the SP-API probe / Amazon UI insists are required, but in our
// "create new listing" workflow are NOT applicable — let user fill them later
// in Seller Central or via a dedicated tool. Wins over probe / schema.required
// / AMAZON_REQUIRED_NAMES / conditional allOf — these will NEVER be required.
//   - merchant_suggested_asin: only used when MERGING to an existing ASIN;
//     for fresh-product creation Amazon auto-assigns ASIN on success.
//   - merchant_shipping_group: FBM shipping template; set once in Seller
//     Central, not per-listing. allOf triggers it when fulfillment_channel_code
//     defaults to DEFAULT, but we don't want it gating submit.
const LISTING_CREATE_OPTIONAL = new Set([
  "merchant_suggested_asin",
  "merchant_shipping_group"
  // NOTE: externally_assigned_product_identifier is NOT in this set anymore.
  // It stays visible (no red * thanks to formDataToAttributes auto-injecting
  // GTIN exemption when empty), but the input is rendered so operators with
  // a real EAN/UPC can fill it. Reason: Amazon Brand Registry must have
  // granted GTIN exemption for the brand+category before submit will succeed
  // without an identifier. If exemption isn't granted, Amazon returns 8560
  // and the operator's only escape is to type a real GTIN here.
]);

// Per-Product-Type required supplements — Amazon Seller Central UI marks these
// with red * but the VALIDATION_PREVIEW probe doesn't return them. Scoped to
// the specific PT so it doesn't pollute other categories (memory note: do NOT
// add category-specific fields to global AMAZON_REQUIRED_NAMES).
// Key = productType; value = field names to add to required for that PT only.
const PT_SPECIFIC_REQUIRED = {
  MEAL_HOLDER: ["capacity", "material"],
  // Apparel/Costume: Amazon UI shows 特殊尺寸 (special_size_type) required
  // ("One Size" / "Small" etc.) but probe misses it.
  COSTUME_OUTFIT: ["special_size_type"]
};

// Per-Product-Type create-flow opt-outs. Some SP-API missing-attribute probes
// over-report fields that Seller Central does not require for new listings.
// Keep them available under "all attributes", but do not auto-fill placeholders
// like "1" that later show up on the Amazon detail page.
const PT_SPECIFIC_OPTIONAL = {
  PAW_HOOF_PROTECTOR: [
    "directions",
    "ingredients",
    "storage_instructions",
    "use_by_recommendation",
    "liquid_volume",
    "included_feature",
    "contains_food_or_beverage",
    "contains_liquid_contents",
    "power_plug_type"
  ]
};

// Fields that must NEVER render in the form, even under "所有属性". These are
// internal book-keeping attributes that Amazon Seller Central does NOT expose
// to the user; the value gets injected by the submit pipeline based on flow
// context (creating a parent vs. a child SKU), not by user input.
//   - parentage_level: should be derived from whether the user is in
//     "create-parent" or "create-child" mode. Letting the user pick "儿童"
//     ("child" — a mistranslated SP-API enumName) wrongly triggers allOf #2
//     in TOYS_AND_GAMES schema, which then marks child_parent_sku_relationship
//     + variation_theme as required — a UX trap.
//   - child_parent_sku_relationship: only meaningful when creating a child
//     SKU; needs a separate batch-child UI (memory待办 #1: 变体子 SKU 批量 UI).
const LISTING_CREATE_HIDDEN = new Set([
  "parentage_level",
  "child_parent_sku_relationship"
]);

const AMAZON_RECOMMENDED_EXTRA = new Set([
  // Discoverability
  "generic_keyword", "search_terms", "subject_keyword", "related_search_terms",
  // Extra images
  "other_product_image_locator_1", "other_product_image_locator_2", "other_product_image_locator_3",
  "other_product_image_locator_4", "other_product_image_locator_5", "other_product_image_locator_6",
  "other_product_image_locator_7", "other_product_image_locator_8",
  "swatch_product_image_locator",
  // Variation theme (filled when has variants)
  "parentage_level", "child_parent_sku_relationship", "variation_theme",
  // Offer extras (merchant_suggested_asin intentionally excluded — see
  // LISTING_CREATE_OPTIONAL; for CREATE flow Amazon auto-assigns ASIN)
  "map_policy", "skip_offer",
  // Product identifier — visible in 推荐 so operators with real EAN/UPC can
  // fill it. Empty value auto-converts to GTIN exemption at submit time.
  "externally_assigned_product_identifier",
  // Compliance extras
  "epr_product_packaging", "batteries_required", "batteries_included",
  "supplier_declared_material_regulation",
  // Other useful
  "unit_count", "item_weight", "number_of_items",
  // Apparel extras
  "size", "lifestyle", "occasion_type", "pattern"
]);

const FIELD_TITLE_OVERRIDES = {
  purchasable_offer: "您的价格",
  list_price: "含税价目表(划线价)"
};

// Single source of truth for "is this field required for this Product Type".
// Used by:
//   - 必填 filter
//   - tab badges (red dot count)
//   - panel subtitle ("X 个字段 Y 个必填")
//   - progress bar 完成度
//   - submit-gate
// Walk schema.allOf[].if/then blocks (JSON Schema 2019-09 conditionals) to figure out which
// fields become required given the current form data. Amazon uses this for variation themes:
// e.g. when variation_theme.items[0].name === "SIZE/COLOR" → size + color become required.
// CONSERVATIVE: when the if-block contains a keyword we don't fully understand, we treat the
// condition as NOT matching (so we don't incorrectly mark fields required). The opposite
// default would silently over-report (the original bug — empty formData wrongly triggered 36
// of TIGHTS's 74 allOf blocks → 35 fake required fields).
function getConditionallyRequiredFields() {
  const schema = state.schemaData?.schema;
  if (!schema || !Array.isArray(schema.allOf)) return new Set();
  // Convert formData to Amazon attribute shape (array of {value, marketplace_id, ...}) so the
  // schema's allOf conditionals (which speak that shape) can be checked correctly. Without this,
  // checks like `power_plug_type.contains.properties.value.enum === "no_plug"` fail because our
  // formData stores `power_plug_type = "no_plug"` (a plain string).
  const apiShape = formDataToAttributes();
  const out = new Set();
  // Amazon 的 allOf 块有两种形态:顶层 {if,then} 和嵌套 {allOf:[{if,then},...]}。
  // STORAGE_BAG 的 model_name/model_number("非变种父体即必填")就藏在嵌套形态里,
  // 只遍历顶层会整块跳过 → UI 不标必填 + 提交过滤器丢字段(2026-06-10 UK 90220 事故)。
  const flattenIfThenBlocks = (blocks, acc) => {
    for (const b of blocks || []) {
      if (b && b.if && b.then) acc.push(b);
      else if (b && Array.isArray(b.allOf)) flattenIfThenBlocks(b.allOf, acc);
    }
    return acc;
  };
  const blocks = flattenIfThenBlocks(schema.allOf, []);
  // 链式梯子(2026-07-24,实测 82 处 then.if / 51 处 then.else,如 league_name→team_name
  // 级联):then/else 里可再嵌 {if,then,else}。递归展开,仍只收各层命中分支的顶层
  // required(对原有单层块行为完全等价,纯增量,只影响「标必填」不影响拦截)。
  const collectBranch = (branch, shape) => {
    if (!branch || typeof branch !== "object") return;
    for (const f of (branch.required || [])) out.add(f);
    if (branch.if && branch.then) evalBlock(branch, shape);
  };
  const evalBlock = (block, shape) => {
    const matched = conditionMatches(block.if, shape);
    if (matched === true) collectBranch(block.then, shape);
    else if (matched === false && block.else) collectBranch(block.else, shape);
  };
  const evalUnder = (shape) => {
    for (const block of blocks) evalBlock(block, shape);
  };
  evalUnder(apiShape);
  // 变体家族根治(子体 90220 事故 2026-07-10 DE):子体是可售 offer,schema 里
  // "IF parentage_level=child THEN [...]" 的必填块在父体上下文不触发 → number_of_items /
  // model_number / is_assembly_required 等 offer 级必填没进必填集 → 提交过滤器
  // (filterAttributesToRequiredForSubmit)把它们裁掉 → 子体 payload 缺属性 → PUBLISH 报
  // 90220,而 VALIDATION_PREVIEW 只验父体、发现不了。故有变体时再以子体上下文
  // (parentage_level=child)评估一遍并 union,让这些字段被识别为必填(自动填 + 提交保留
  // + 经 buildVariationChildApiPayload 带到每个子体)。
  if (hasActiveVariationTheme()) {
    const mp = state.marketplaceId;
    const childShape = Object.assign({}, apiShape, {
      parentage_level: [{ value: "child", marketplace_id: mp }],
      child_parent_sku_relationship: [{ value: "child", marketplace_id: mp }],
    });
    evalUnder(childShape);
  }
  return out;
}

// ===== 子字段级「条件必填」规则(2026-07-24 90220 预检补强)=====
// 实测 40 份 amazon_pt_schema 缓存(3207 个 if/then 块)有两类构造进不了上面的顶层必填集:
//   A. attr 作用域块 properties→attr→items→if/then(708 块被 flattenIfThenBlocks 整块丢弃)。
//      例:fulfillment_availability「IF 渠道=DEFAULT 且没报 is_inventory_available THEN quantity 必填」、
//      color「IF 没填 value THEN standardized_values 至少 1 个」。
//   B. 命中块的 then.properties 嵌套 required(742 处):如「THEN lens.items.required=['color']」。
// 它们要求的是「某属性 item 里的子字段」,进不了顶层 Set;VALIDATION_PREVIEW 对这类规则
// 大多不做同步校验 → 一直漏到 PUBLISH 才报 90220。这里只收正向规则(then 无 not、
// then.required 是纯字符串数组);attr 缺席时规则空洞成立不报,与 JSON Schema 语义一致
// (宁可漏判也别误拦)。
function collectConditionalSubRequiredRules() {
  const schema = state.schemaData?.schema;
  if (!schema || !Array.isArray(schema.allOf)) return [];
  const rules = [];
  const positiveThen = (thenNode) => !!(
    thenNode && !thenNode.not && Array.isArray(thenNode.required)
    && thenNode.required.length > 0
    && thenNode.required.every((r) => typeof r === "string")
  );
  const walk = (blocks) => {
    for (const b of blocks || []) {
      if (!b || typeof b !== "object") continue;
      if (!b.if && !b.then && Array.isArray(b.allOf)) { walk(b.allOf); continue; }
      // 来源A:attr 作用域块(顶层没有 if/then,只有 properties)
      if (!b.if && !b.then && b.properties) {
        for (const [attr, node] of Object.entries(b.properties)) {
          for (const scope of [node, node?.items]) {
            if (scope && scope.if && positiveThen(scope.then)) {
              rules.push({ attr, ifBlock: scope.if, ifIsTopLevel: false, required: scope.then.required });
            }
          }
        }
      }
      // 来源B:顶层 if/then 块里 then.properties 的嵌套 required(条件=块自身的 if,说的是整个 payload)
      if (b.if && b.then && b.then.properties) {
        for (const [attr, node] of Object.entries(b.then.properties)) {
          for (const scope of [node, node?.items]) {
            if (positiveThen(scope)) {
              rules.push({ attr, ifBlock: b.if, ifIsTopLevel: true, required: scope.required });
            }
          }
        }
      }
    }
  };
  walk(schema.allOf);
  return rules;
}

// 硬闸依据必须比 conditionMatches 更严:matchSubcondition 对不认识的关键字默认返 true
// (标必填时顶多多标,当拦截闸会误拦)。这里白名单扫一遍 if 块用到的关键字,
// 出现任何不认识的构造 → 整条规则放弃(漏判优先)。
const _COND_KNOWN_KEYS = new Set(["required", "not", "allOf", "anyOf", "oneOf", "properties", "const", "enum", "contains", "items"]);
function condBlockFullyUnderstood(node) {
  if (!node || typeof node !== "object") return true;
  if (Array.isArray(node)) return node.every(condBlockFullyUnderstood);
  for (const [k, v] of Object.entries(node)) {
    if (!_COND_KNOWN_KEYS.has(k)) return false;
    if (k === "properties") {
      for (const sub of Object.values(v || {})) {
        if (!condBlockFullyUnderstood(sub)) return false;
      }
    } else if (k === "const" || k === "enum" || k === "required") {
      // 值是字面量/数组,不下钻
    } else if (!condBlockFullyUnderstood(v)) {
      return false;
    }
  }
  return true;
}

// 对「即将提交的 payload.attributes」跑子字段级条件必填检查,返回 gap 列表。
// 严格四闸(全满足才报,绝不误拦):① if 块只含白名单关键字;② attr 在 payload 里真有值
// (缺席对 Amazon 同样空洞成立);③ 条件严格命中(conditionMatches === true);
// ④ then.required 点名的子字段在该 item 里确实为空。
// 条件必填子字段:能**无判断**填上的先填掉,别把运营挡在提交按钮前。
//
// 2026-08-04 现场 DEMO-SKU-34f40852 / SOCKS @ DEMO-2E96-UK(演示人员008):
//   90220 apparel_size[0].body_type / height_type 条件必填缺失(本地预检)
// 服务端 _repair_apparel_size_for_submit 对 SOCKS/TIGHTS/LEGWEAR 本来就会写
// body_type='regular' + height_type='regular',但这道本地闸跑在它前面,运营
// 在界面上就被挡死、永远走不到服务端。这是 2026-07-31(林翠芳/TIGHTS@AU)只修了
// 一半留下的另一半 —— 当时 test_single_enum_subfill.py 的注释已经点名了它。
//
// 判据照抄后端 complete_or_drop_composites,不另发明:
//   ① 枚举只有一个合法值 → 填它(没有选择余地)
//   ③ 枚举里有中性值 → 填它(表示不分档)
// 多候选又没中性值的一个字都不猜,照旧拦下 —— 那是运营该决定的(禁止静默改写运营输入)。
//
// 写进 state.formData 而不是只改 payload:payload 后面还会重建,只改 payload 会丢;
// 写 formData 还能让表单把填好的值显示出来,运营看得见、能改。
const COND_NEUTRAL_SUBFIELD_VALUES = ["regular", "standard", "normal", "average"];

function fillConditionalSubRequiredNeutrals(gaps) {
  const filled = [];
  const allProps = state.schemaData?.schema?.properties || {};
  for (const g of gaps || []) {
    const attrSchema = allProps[g.attr];
    if (!attrSchema) continue;
    const itemSchema = attrSchema.type === "array" ? (attrSchema.items || {}) : attrSchema;
    const subSchema = (itemSchema.properties || {})[g.sub];
    const enums = extractEnumOptions(subSchema);
    if (!Array.isArray(enums) || enums.length === 0) continue;
    const pick = enums.length === 1
      ? enums[0]
      : COND_NEUTRAL_SUBFIELD_VALUES.find((v) => enums.includes(v));
    if (!pick) continue;                       // 多候选无中性值 → 不猜,留给运营
    const arr = state.formData[g.attr];
    if (!Array.isArray(arr) || !arr[g.index] || typeof arr[g.index] !== "object") continue;
    if (hasValue(arr[g.index][g.sub])) continue;   // 运营填过的绝不覆盖
    arr[g.index][g.sub] = pick;
    filled.push(`${g.path}=${pick}`);
  }
  if (filled.length) console.log(`[cond-sub-required] 自动补全:${filled.join(", ")}`);
  return filled;
}

function checkConditionalSubRequiredGaps(attributes) {
  const gaps = [];
  let rules;
  try {
    rules = collectConditionalSubRequiredRules();
  } catch (error) {
    console.warn("[cond-sub-required] 规则收集失败,跳过本地联动检查:", error);
    return gaps;
  }
  const isEmptyVal = (v) => v === undefined || v === null || v === "" || (Array.isArray(v) && v.length === 0);
  for (const rule of rules) {
    if (!condBlockFullyUnderstood(rule.ifBlock)) continue;
    const items = attributes?.[rule.attr];
    if (!Array.isArray(items) || items.length === 0) continue;
    // 来源B 的 if 说的是整个 payload 形态,评一次即可;来源A 的 if 说的是单个 item 形态
    if (rule.ifIsTopLevel) {
      let topMatched = null;
      try { topMatched = conditionMatches(rule.ifBlock, attributes); } catch { topMatched = null; }
      if (topMatched !== true) continue;
    }
    for (let i = 0; i < items.length; i++) {
      const item = items[i];
      if (!item || typeof item !== "object" || Array.isArray(item)) continue;
      if (!rule.ifIsTopLevel) {
        let matched = null;
        try { matched = conditionMatches(rule.ifBlock, item); } catch { matched = null; }
        if (matched !== true) continue;
      }
      for (const sub of rule.required) {
        if (isEmptyVal(item[sub])) gaps.push({ attr: rule.attr, index: i, sub, path: `${rule.attr}[${i}].${sub}` });
      }
    }
  }
  // 同一路径去重(来源A 的 node 与 node.items 可能重复收进同一条规则)
  const seen = new Set();
  return gaps.filter((g) => !seen.has(g.path) && !!seen.add(g.path));
}

// Returns true / false / null. null = "unknown pattern, can't decide" → treat as not-matched
// in callers (don't risk false positives).
function conditionMatches(ifBlock, formData) {
  if (!ifBlock || typeof ifBlock !== "object") return true;
  // if.required: [...] — these top-level properties MUST be present in formData
  if (Array.isArray(ifBlock.required)) {
    for (const name of ifBlock.required) {
      const v = formData[name];
      if (v === undefined || v === null || v === "" || (Array.isArray(v) && v.length === 0)) return false;
    }
  }
  // if.not: {...} — the inner condition must NOT match (negation)
  if (ifBlock.not) {
    const inner = conditionMatches(ifBlock.not, formData);
    if (inner === true) return false;
    if (inner === null) return null;
  }
  // if.allOf: every nested block must match
  if (Array.isArray(ifBlock.allOf)) {
    for (const sub of ifBlock.allOf) {
      const r = conditionMatches(sub, formData);
      if (r === false) return false;
      if (r === null) return null;
    }
  }
  // if.anyOf: at least one nested block must match
  if (Array.isArray(ifBlock.anyOf)) {
    let anyTrue = false, anyNull = false;
    for (const sub of ifBlock.anyOf) {
      const r = conditionMatches(sub, formData);
      if (r === true) { anyTrue = true; break; }
      if (r === null) anyNull = true;
    }
    if (!anyTrue) return anyNull ? null : false;
  }
  // if.oneOf: exactly one nested block must match
  if (Array.isArray(ifBlock.oneOf)) {
    let count = 0, anyNull = false;
    for (const sub of ifBlock.oneOf) {
      const r = conditionMatches(sub, formData);
      if (r === true) count++;
      if (r === null) anyNull = true;
    }
    if (count !== 1) return anyNull ? null : false;
  }
  // if.properties: every named property must match
  if (ifBlock.properties) {
    for (const [name, expected] of Object.entries(ifBlock.properties)) {
      const r = matchSubcondition(expected, formData[name]);
      if (r === false) return false;
      if (r === null) return null;
    }
  }
  return true;
}

// Returns true / false / null. Conservative: unrecognized patterns → null (caller treats as
// "not matched" to avoid false-positive required fields).
function matchSubcondition(expected, value) {
  if (!expected || typeof expected !== "object") return true;
  // not: inner must not match
  if (expected.not) {
    const inner = matchSubcondition(expected.not, value);
    if (inner === true) return false;
    if (inner === null) return null;
    return true;
  }
  // const
  if (expected.const !== undefined) return value === expected.const;
  // enum
  if (Array.isArray(expected.enum)) return expected.enum.includes(value);
  // required (when expected is an object schema describing a value): value object must have these keys
  if (Array.isArray(expected.required)) {
    if (!value || typeof value !== "object") return false;
    for (const r of expected.required) {
      const sub = Array.isArray(value) ? undefined : value[r];
      if (sub === undefined || sub === null) return false;
    }
  }
  // contains: at least one item in the array matches
  if (expected.contains) {
    if (!Array.isArray(value)) return false;
    let anyTrue = false, anyNull = false;
    for (const item of value) {
      const r = matchSubcondition(expected.contains, item);
      if (r === true) { anyTrue = true; break; }
      if (r === null) anyNull = true;
    }
    if (!anyTrue) return anyNull ? null : false;
  }
  // items: every item in the array matches
  if (expected.items) {
    if (!Array.isArray(value)) return false;
    for (const item of value) {
      const r = matchSubcondition(expected.items, item);
      if (r === false) return false;
      if (r === null) return null;
    }
  }
  // properties: recursive check
  if (expected.properties) {
    if (!value || typeof value !== "object") return false;
    for (const [k, sub] of Object.entries(expected.properties)) {
      const r = matchSubcondition(sub, Array.isArray(value) ? undefined : value[k]);
      if (r === false) return false;
      if (r === null) return null;
    }
  }
  return true;
}

// 「商品亮点 / Highlights」字段识别(Amazon 2026 新增)。按显示标签或属性名匹配,
// 不硬编单一属性 key(不同站点/类目 key 可能不同:product_highlights / key_features...)。
function isHighlightsField(descriptor) {
  if (!descriptor) return false;
  const title = String(descriptor.title || "");
  const name = String(descriptor.name || "");
  return name === "title_differentiation"
    || /商品亮点/.test(title)
    || /\bhighlights?\b/i.test(title)
    || /highlight/i.test(name);
}

function isHighlightsSchemaAttr(attr) {
  if (!attr) return false;
  const schemaNode = state.schemaData?.schema?.properties?.[attr];
  if (!schemaNode) return false;
  const metaNode = state.schemaData?.metaSchema?.properties?.[attr];
  return isHighlightsField({
    name: attr,
    title: FIELD_TITLE_OVERRIDES[attr] || schemaNode?.title || metaNode?.title || ""
  });
}

function schemaHighlightAttrNames() {
  const props = state.schemaData?.schema?.properties || {};
  return Object.keys(props).filter(isHighlightsSchemaAttr);
}

const ITEM_NAME_MAX_CHARS = 75;
const ITEM_NAME_MAX_WITH_HIGHLIGHTS_CHARS = 74;
const KNOWN_HIGHLIGHT_ATTR_NAMES = ["title_differentiation", "item_highlights", "item_highlight", "product_highlights"];

function currentHighlightAttrNames() {
  const names = new Set(KNOWN_HIGHLIGHT_ATTR_NAMES);
  for (const name of schemaHighlightAttrNames()) names.add(name);
  return Array.from(names);
}

function hasHighlightValueInFormData(formData = state.formData) {
  return currentHighlightAttrNames().some((name) => hasValue(formData?.[name]));
}

function itemNameMaxLengthForFormData(formData = state.formData) {
  return hasHighlightValueInFormData(formData) ? ITEM_NAME_MAX_WITH_HIGHLIGHTS_CHARS : ITEM_NAME_MAX_CHARS;
}

function normalizeItemNameValue(value, formData = state.formData) {
  if (value && typeof value === "object" && !Array.isArray(value) && typeof value.value === "string") {
    const nextValue = normalizeItemNameValue(value.value, formData);
    return nextValue === value.value ? value : { ...value, value: nextValue };
  }
  if (typeof value !== "string") return value;
  const limit = itemNameMaxLengthForFormData(formData);
  if (!limit || value.length <= limit) return value;
  const hard = value.slice(0, limit);
  // 截口落在单词中间时回退到最后一个空格,避免 "…Fancy Dre" 这种断词残尾;
  // 整串无空格(单个超长词)时保留硬切,至少不超限。
  const nextCh = value[limit];
  if (nextCh && !/\s/.test(nextCh) && /\S$/.test(hard)) {
    const atBoundary = hard.replace(/\s+\S*$/, "");
    if (atBoundary.trim()) return atBoundary.trimEnd();
  }
  return hard.trimEnd();
}

function normalizeValueForFieldPath(path, value) {
  if (topLevelAttrFromPath(path) !== "item_name") return value;
  if (Array.isArray(value)) return value.map((item) => normalizeItemNameValue(item));
  return normalizeItemNameValue(value);
}

function normalizeItemNameInFormData() {
  if (!state.formData || !Object.prototype.hasOwnProperty.call(state.formData, "item_name")) return;
  state.formData.item_name = normalizeValueForFieldPath("item_name", state.formData.item_name);
}

function parseAiBulletLines(text) {
  return String(text || "")
    .split(/\n+/)
    .map((s) => s.replace(/^[\d\-\*\.\)]+\s*/, "").trim())
    .filter(Boolean)
    .slice(0, 5);
}

function isRequiredField(descriptor) {
  // CREATE-mode opt-out wins over everything else (probe / schema / allOf).
  // These fields are not applicable when creating a fresh listing.
  if (LISTING_CREATE_OPTIONAL.has(descriptor.name)) return false;
  const optionalPt = state.schemaData?.productType || state.productType;
  if (optionalPt && PT_SPECIFIC_OPTIONAL[optionalPt]?.includes(descriptor.name)) return false;

  if (descriptor.required) return true;
  // 商品亮点(Amazon 2026 新增必填):按字段标签/属性名识别(不硬编属性名);
  // 仅当 schema 真有这个字段时才会有 descriptor → 没有则自然不生效(优雅降级)。
  if (isHighlightsField(descriptor)) return true;
  if (
    REQUIRED_WHEN_SCHEMA_PRESENT.has(descriptor.name)
    && state.schemaData?.schema?.properties?.[descriptor.name]
  ) return true;
  // UNION: live probe (covers category-specific business rules) + hardcoded list +
  // conditional requirements (from JSON Schema allOf/if-then-else — used by Amazon for
  // variation themes, e.g. selecting variation_theme=SIZE/COLOR makes size + color required).
  const liveRequired = state.schemaData?.amazonRequired;
  if (Array.isArray(liveRequired) && liveRequired.includes(descriptor.name)) return true;
  if (AMAZON_REQUIRED_NAMES.has(descriptor.name)) return true;
  // PT-specific probe blind-spots (e.g. COSTUME_OUTFIT.special_size_type)
  const pt = state.schemaData?.productType;
  if (pt && PT_SPECIFIC_REQUIRED[pt]?.includes(descriptor.name)) return true;
  // Conditional requirements based on current form data
  if (_conditionalRequiredCache && _conditionalRequiredCache.has(descriptor.name)) return true;
  return false;
}

// Cache the conditional-required set per render pass; recomputed whenever formData changes.
let _conditionalRequiredCache = null;
function refreshConditionalRequired() {
  try {
    _conditionalRequiredCache = getConditionallyRequiredFields();
  } catch (error) {
    console.warn("[conditional-required] failed, continuing without allOf-derived requirements:", error);
    _conditionalRequiredCache = new Set();
  }
}

function fieldMatchesFilter(descriptor, mode) {
  if (mode === "all") return true;
  if (mode === "required") return isRequiredField(descriptor);
  if (mode === "recommended") {
    if (isRequiredField(descriptor)) return true;
    return AMAZON_REQUIRED_NAMES.has(descriptor.name) || AMAZON_RECOMMENDED_EXTRA.has(descriptor.name);
  }
  return true;
}

function buildFieldDescriptor(name, schemaNode, metaNode, required, groupName) {
  const titleOverride = FIELD_TITLE_OVERRIDES[name];
  return {
    name,
    schema: schemaNode || {},
    meta: metaNode || {},
    required,
    groupName,
    title: titleOverride || schemaNode?.title || metaNode?.title || prettify(name),
    description: schemaNode?.description || metaNode?.description || "",
    examples: schemaNode?.examples || metaNode?.examples || []
  };
}

function prettify(name) {
  return name.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function renderFormTabs(groups) {
  const bar = $("formTabs");
  bar.innerHTML = "";
  for (const g of groups) {
    const requiredFields = g.fields.filter(isRequiredField);
    const missingRequired = requiredFields.filter((f) => !isRequiredFieldSatisfied(f.name));
    // Tooltip lists the SPECIFIC missing fields by Chinese title (or attribute
    // name fallback), so the operator doesn't need to enter the tab + scroll to
    // find what's still empty.
    const missingNames = missingRequired
      .map((f) => f.title || f.name)
      .slice(0, 10);
    const tooltip = missingRequired.length > 0
      ? `${missingRequired.length} 个必填未填:\n• ${missingNames.join("\n• ")}${missingRequired.length > 10 ? `\n…还有 ${missingRequired.length - 10} 个` : ""}\n\n点击 Tab 跳转`
      : "必填齐全";
    const tab = el("button", {
      class: "tab" + (g.name === state.groupActive ? " is-active" : ""),
      type: "button",
      title: tooltip,
      onClick: () => {
        state.groupActive = g.name;
        renderSchemaForm();
        // Auto-scroll to first missing field in this tab if any
        if (missingRequired.length > 0) {
          setTimeout(() => {
            const first = missingRequired[0];
            const node = document.querySelector(`[data-field-path="${CSS.escape(first.name)}"]`);
            if (node) {
              node.scrollIntoView({ behavior: "smooth", block: "center" });
              const input = node.querySelector("input, select, textarea");
              if (input) input.focus();
            }
          }, 100);
        }
      }
    }, [
      g.displayName,
      missingRequired.length > 0
        ? el("span", { class: "badge-required" }, String(missingRequired.length))
        : (requiredFields.length > 0 ? el("span", { class: "badge-ok" }, "✓") : null)
    ]);
    bar.appendChild(tab);
  }
}

function renderFormBody(groups) {
  const body = $("formBody");
  body.innerHTML = "";
  if (groups.length > 0 && !groups.some((g) => g.name === state.groupActive)) {
    state.groupActive = groups[0].name;
  }
  for (const g of groups) {
    const panel = el("div", {
      class: "form-group-panel" + (g.name === state.groupActive ? " is-active" : ""),
      "data-group": g.name
    });
    panel.appendChild(el("div", { class: "form-group-title" }, g.displayName));

    if (g.name === "images") {
      // Replace the 9 separate image_locator fields with a unified gallery
      // (drag-to-reorder, drag-from-candidates, × to delete + auto-shift).
      // Underlying formData keys (main_product_image_locator + other_*_1..8)
      // are still maintained, so submission payload is unchanged.
      panel.appendChild(el("div", { class: "form-group-desc" },
        "拖拽槽位排序;候选图拖入或点击填到首个空槽;× 删除并自动前移。"));
      panel.appendChild(renderImageGallery());
    } else {
      panel.appendChild(el("div", { class: "form-group-desc" },
        `${g.fields.length} 个字段,${g.fields.filter(isRequiredField).length} 个必填`));
      for (const fd of g.fields) {
        panel.appendChild(renderFieldSafe(fd, fd.name));
      }
    }
    body.appendChild(panel);
  }
  if (groups.length === 0) {
    body.appendChild(el("div", { class: "stage-empty" },
      "当前筛选下没有可填写字段。可切换到“所有属性”查看完整 schema。"));
  }
}

// 9 product-image slots: index 0 is main, 1-8 are "other" auxiliaries.
// Stored in formData under their canonical Amazon attribute names so the
// gallery is pure rewrite-back — no schema or submit changes needed.
const IMAGE_SLOT_NAMES = [
  "main_product_image_locator",
  "other_product_image_locator_1",
  "other_product_image_locator_2",
  "other_product_image_locator_3",
  "other_product_image_locator_4",
  "other_product_image_locator_5",
  "other_product_image_locator_6",
  "other_product_image_locator_7",
  "other_product_image_locator_8"
];

function getImageSlots() {
  return IMAGE_SLOT_NAMES.map((name) => {
    const v = state.formData[name];
    if (Array.isArray(v) && v[0]?.media_location) return v[0].media_location;
    if (typeof v === "string") return v;
    return "";
  });
}

function setImageSlots(urls) {
  const mp = state.marketplaceId;
  for (let i = 0; i < IMAGE_SLOT_NAMES.length; i++) {
    const name = IMAGE_SLOT_NAMES[i];
    const url = urls[i] || "";
    if (url) {
      state.formData[name] = [{ marketplace_id: mp, media_location: url }];
    } else {
      delete state.formData[name];
    }
  }
}

function captureImageSlotRects() {
  const map = new Map();
  document.querySelectorAll(".img-slot[data-img-url]").forEach((slot) => {
    const key = slot.getAttribute("data-img-url");
    if (!key) return;
    map.set(key, slot.getBoundingClientRect());
  });
  return map;
}

function animateImageSlotFlip(prevRects) {
  if (!prevRects || prevRects.size === 0) return;
  requestAnimationFrame(() => {
    document.querySelectorAll(".img-slot[data-img-url]").forEach((slot) => {
      const key = slot.getAttribute("data-img-url");
      const prev = prevRects.get(key);
      if (!key || !prev) return;
      const next = slot.getBoundingClientRect();
      const dx = prev.left - next.left;
      const dy = prev.top - next.top;
      if (Math.abs(dx) < 1 && Math.abs(dy) < 1) return;
      slot.classList.add("is-flipping");
      slot.style.transform = `translate(${dx}px, ${dy}px)`;
      requestAnimationFrame(() => {
        slot.style.transform = "";
        window.setTimeout(() => slot.classList.remove("is-flipping"), 320);
      });
    });
  });
}

function commitImageSlotsWithMotion(urls) {
  const before = captureImageSlotRects();
  setImageSlots(urls);
  renderSchemaForm();
  animateImageSlotFlip(before);
}

// 本地图片 → 图床公网 URL(2026-07-03):亚马逊只吃公网图,本地文件先传图床换 URL。
async function uploadImageFileToBed(file) {
  const fd = new FormData();
  fd.append("file", file);
  const tk = _getMainPortalJwt();
  const res = await fetch("/api/listing/upload-image-to-bed", {
    method: "POST",
    headers: tk ? { Authorization: `Bearer ${tk}` } : {},
    body: fd,
  });
  const json = await res.json().catch(() => ({}));
  if (!res.ok || !json.url) throw new Error(json.detail || json.error || `上传失败 HTTP ${res.status}`);
  return json.url;
}

// 「📁 本地上传」按钮 + 隐藏 file input:选图(可多张)→逐张传图床→回填首个空槽。
// getSlots()/commit(next) 由各画廊传入(读写各自的 live 槽位),复用同一 UI 与上传逻辑。
function buildLocalUploadControl(getSlots, commit, maxSlots) {
  maxSlots = maxSlots || 9;
  const fileInput = el("input", { type: "file", accept: "image/*", multiple: true });
  fileInput.style.display = "none";
  const btn = el("button", {
    class: "btn-secondary", type: "button", title: "从本地选图,自动传图床后填入空槽",
  }, "📁 本地上传");
  btn.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", async () => {
    const files = [...(fileInput.files || [])];
    fileInput.value = "";
    if (!files.length) return;
    const original = btn.textContent;
    btn.disabled = true;
    let added = 0, failed = 0;
    for (let i = 0; i < files.length; i++) {
      const cur = getSlots();
      if (cur.filter(Boolean).length >= maxSlots) { toast(`${maxSlots} 个槽位已满,先删除一张`, "warning"); break; }
      btn.textContent = `上传中 ${i + 1}/${files.length}…`;
      try {
        const url = await uploadImageFileToBed(files[i]);
        const next = getSlots().slice();
        const emptyIdx = next.findIndex((u) => !u);
        if (emptyIdx >= 0) next[emptyIdx] = url; else next.push(url);
        commit(next);
        added++;
      } catch (e) { failed++; console.warn("[local-upload]", files[i].name, e); }
    }
    btn.disabled = false;
    btn.textContent = original;
    if (added) toast(`已上传 ${added} 张到图床`, "success");
    if (failed) toast(`${failed} 张上传失败,可改用粘贴公网 URL`, "error");
  });
  const box = el("span", { class: "img-local-upload" }, [btn]);
  box.appendChild(fileInput);
  return box;
}

function renderImageGallery() {
  const wrap = el("div", { class: "img-gallery" });
  const slots = getImageSlots();

  // Compact selected → no gaps, then pad with "" to length 9 so the layout
  // always shows 9 fixed cells.
  const compact = slots.filter(Boolean);
  while (compact.length < IMAGE_SLOT_NAMES.length) compact.push("");

  const slotsBar = el("div", { class: "img-gallery-slots" });
  for (let i = 0; i < IMAGE_SLOT_NAMES.length; i++) {
    const url = compact[i];
    const label = i === 0 ? "主图" : `${i}`;
    const slot = el("div", {
      class: "img-slot" + (url ? "" : " is-empty") + (i === 0 ? " is-main" : ""),
      draggable: url ? true : false,
      "data-slot-index": String(i),
      "data-img-url": url || null,
      onDragstart: (e) => {
        if (!url) { e.preventDefault(); return; }
        e.dataTransfer.setData("text/x-slot-index", String(i));
        e.dataTransfer.effectAllowed = "move";
      },
      onDragover: (e) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; },
      onDrop: (e) => {
        e.preventDefault();
        const fromSlot = e.dataTransfer.getData("text/x-slot-index");
        const fromUrl = e.dataTransfer.getData("text/x-img-url");
        const next = compact.slice();
        if (fromSlot !== "") {
          const fi = Number(fromSlot);
          if (fi !== i) {
            const tmp = next[i];
            next[i] = next[fi];
            next[fi] = tmp;
            commitImageSlotsWithMotion(next);
          }
        } else if (fromUrl) {
          next[i] = fromUrl;
          commitImageSlotsWithMotion(next);
        }
      }
    });
    slot.appendChild(el("div", { class: "img-slot-label" }, label));
    if (url) {
      slot.appendChild(el("img", { src: displayImageUrl(url), alt: "" }));
      slot.appendChild(_imageZoomButton(url));
      slot.appendChild(el("button", {
        class: "img-slot-clear",
        type: "button",
        title: "删除并自动前移",
        onClick: (e) => {
          e.stopPropagation();
          const next = compact.slice();
          next.splice(i, 1);
          next.push("");
          commitImageSlotsWithMotion(next);
        }
      }, "×"));
    } else {
      slot.appendChild(el("div", { class: "img-slot-plus" }, "+"));
    }
    slotsBar.appendChild(slot);
  }
  wrap.appendChild(slotsBar);

  // Candidates: MySQL + Feishu pool minus URLs already placed in slots
  const used = new Set(compact.filter(Boolean));
  const candidates = availableProductImages().filter((u) => !used.has(u));
  const candWrap = el("div", { class: "img-gallery-candidates" });
  candWrap.appendChild(el("div", { class: "img-cand-title" },
    `候选图库 (${candidates.length}) — 来自商品图 + 文案库附图`));
  const candList = el("div", { class: "img-cand-list" });
  for (const url of candidates) {
    const cand = el("div", {
      class: "img-cand",
      draggable: true,
      title: "点击添加到首个空槽,或拖拽到目标槽位",
      onDragstart: (e) => {
        e.dataTransfer.setData("text/x-img-url", url);
        e.dataTransfer.effectAllowed = "copy";
      },
      onClick: () => {
        const next = compact.slice();
        const emptyIdx = next.findIndex((u) => !u);
        if (emptyIdx >= 0) {
          next[emptyIdx] = url;
          commitImageSlotsWithMotion(next);
        } else {
          toast("9 个槽位已满,先删除一张", "warning");
        }
      }
    }, [el("img", { src: displayImageUrl(url), alt: "" })]);
    cand.style.position = "relative";
    cand.appendChild(_imageZoomButton(url));
    candList.appendChild(cand);
  }
  if (candidates.length === 0) {
    candList.appendChild(el("div", { class: "img-cand-empty" },
      "候选已全部使用 — 上方 9 个槽位已覆盖所有可用图"));
  }
  candWrap.appendChild(candList);

  const urlAdd = el("div", { class: "img-url-add" });
  const urlInput = el("input", {
    type: "url", class: "field-input",
    placeholder: "粘贴公网图片 URL(图床/外站)",
    onKeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); addBtn.click(); } }
  });
  const addBtn = el("button", {
    class: "btn-secondary", type: "button",
    onClick: () => {
      const url = urlInput.value.trim();
      if (!url) return;
      const next = compact.slice();
      const emptyIdx = next.findIndex((u) => !u);
      if (emptyIdx >= 0) {
        next[emptyIdx] = url;
        commitImageSlotsWithMotion(next);
      } else {
        toast("9 个槽位已满,先删除一张", "warning");
      }
    }
  }, "添加");
  urlAdd.appendChild(urlInput);
  urlAdd.appendChild(addBtn);
  urlAdd.appendChild(buildLocalUploadControl(
    () => { const s = getImageSlots().filter(Boolean); while (s.length < IMAGE_SLOT_NAMES.length) s.push(""); return s; },
    (next) => commitImageSlotsWithMotion(next),
    IMAGE_SLOT_NAMES.length,
  ));
  candWrap.appendChild(urlAdd);

  wrap.appendChild(candWrap);
  return wrap;
}

// ============================================================
// Field rendering (recursive for object/array)
// ============================================================
function renderField(descriptor, path) {
  const { name, schema, title, description, examples } = descriptor;
  // Use unified required-field check (Amazon UI required, not SP-API technical)
  const required = isRequiredField(descriptor);
  const wrap = el("div", { class: "field", "data-field-path": path });

  // Left column: label + help icon + AI button
  const head = el("div", { class: "field-head" });
  const label = el("div", { class: "field-label" }, [
    required ? el("span", { class: "req" }, "*") : null,
    title || prettify(name),
    description ? el("span", { class: "help-icon", title: description }, "?") : null
  ]);
  head.appendChild(label);
  const sourceChip = renderFieldSourceChip(fieldSourceForPath(path));
  if (sourceChip) head.appendChild(sourceChip);
  if (isAiCapable(name)) {
    head.appendChild(el("div", { class: "field-actions" },
      el("button", {
        class: "ai-mini-btn",
        type: "button",
        title: "用 AI 生成此字段",
        onClick: (e) => { e.preventDefault(); aiGenerateField(name, path); }
      }, "✨ AI")
    ));
  }
  wrap.appendChild(head);

  // Right column: input + helpers
  const body = el("div", { class: "field-body" });

  // externally_assigned_product_identifier — render Amazon's "此商品没有商品编码"
  // checkbox at the top. Checked = clear the field; submit pipeline will then
  // auto-inject supplier_declared_has_product_identifier_exemption=true.
  // Unchecked = operator types a real EAN/UPC into the inputs below.
  let hideMainInput = false;
  if (name === "externally_assigned_product_identifier") {
    const raw = getValueAtPath(state.formData, path);
    const hasRealVal = Array.isArray(raw) && raw.some((v) => {
      const digits = String(v?.value || "").replace(/[^\d]/g, "");
      return [8, 12, 13, 14].includes(digits.length);
    });
    const exemptRow = el("div", { class: "gtin-exempt-row" }, [
      el("label", { class: "gtin-exempt-label" }, [
        el("input", {
          type: "checkbox",
          checked: !hasRealVal,
          onChange: (e) => {
            if (e.target.checked) {
              // Switch ON exemption mode — clear any garbage placeholder
              setValueAtPath(state.formData, path, undefined);
            } else {
              // Switch OFF — leave inputs empty so operator can type a real EAN
              setValueAtPath(state.formData, path, [{
                marketplace_id: state.marketplaceId, value: "", type: "EAN"
              }]);
            }
            renderSchemaForm();
          }
        }),
        el("span", {}, "此商品没有商品编码 — 使用 Brand Registry GTIN 豁免")
      ]),
      el("div", { class: "gtin-exempt-hint" },
        hasRealVal
          ? "✓ 已填真实 EAN/UPC,提交时按此值上传"
          : "✓ 勾选状态:提交时自动以 Brand Registry 豁免方式上报。如品牌未在 Brand Registry 注册,需取消勾选并填真 EAN-13/UPC-12。")
    ]);
    body.appendChild(exemptRow);
    hideMainInput = !hasRealVal;
  }

  // Brand / manufacturer: use a dropdown instead of clickable suggestion chips.
  // The dropdown pulls this shop's historical brands and intersects them with
  // the current Amazon schema enum when one exists. This prevents
  // LOCALIZATION_INVALID_ENUM_REQUIRED for values like "Saier tbo" when the DE
  // schema only allows "Kyndara".
  let skipSuggestions = false;
  if (name === "brand" || name === "manufacturer") {
    const brandDropdown = renderBrandDropdown(schema, path, name);
    if (brandDropdown) {
      body.appendChild(brandDropdown);
      hideMainInput = true;
      skipSuggestions = true;
    }
  }

  if (!hideMainInput) {
    const control = renderInputForSchema(schema, path, getValueAtPath(state.formData, path), examples);
    body.appendChild(isDomNode(control) ? control : renderUnsupportedFieldNotice(schema, path));
  }

  if (Array.isArray(examples) && examples.length > 0) {
    body.appendChild(el("div", { class: "field-desc examples" },
      "示例:" + examples.slice(0, 3).map((e) => typeof e === "string" ? e : JSON.stringify(e)).join(" / ")));
  }

  // Validation issues — collect any issue whose path starts with this attribute
  const issues = collectIssuesForAttr(name, path);
  if (issues.length > 0) {
    const issuesWrap = el("div", { class: "field-issues" });
    for (const issue of issues) {
      issuesWrap.appendChild(el("div", {
        class: `field-issue ${issue.severity === "ERROR" ? "error" : issue.severity === "WARNING" ? "warning" : "info"}`
      }, [
        issue.code ? el("span", { class: "code" }, issue.code) : null,
        issue.message || ""
      ]));
    }
    body.appendChild(issuesWrap);
  }

  // Suggestion strips
  const sgs = skipSuggestions
    ? []
    : (state.suggestions[name] || state.suggestions[path] || []).filter((sg) => suggestionAllowedForSchema(schema, sg.value));
  for (const sg of sgs) {
    const valStr = Array.isArray(sg.value) ? sg.value.join(" / ") : String(sg.value);
    const currentVal = getValueAtPath(state.formData, path);
    if (currentVal !== undefined && currentVal !== "" && JSON.stringify(currentVal) === JSON.stringify(sg.value)) continue;
    const strip = el("div", { class: "field-suggestion" }, [
      el("span", { class: "src-label" }, sg.label || sg.source),
      el("span", { class: "val-preview", title: valStr }, valStr.slice(0, 240)),
      el("button", {
        class: "apply", type: "button",
        onClick: () => {
          const applyValue = sg.source === "competitor" ? competitorSuggestionValueForSchema(schema, sg.value) : sg.value;
          if (sg.source === "competitor") {
            setValueAtPathFromSource(path, applyValue, "competitor", sg.label || "竞品建议");
          } else {
            setValueAtPath(state.formData, path, applyValue);
            clearFieldSourceForPath(path);
          }
          renderSchemaForm();
        }
      }, "应用"),
      el("button", {
        class: "dismiss", type: "button",
        onClick: () => { strip.remove(); }
      }, "×")
    ]);
    body.appendChild(strip);
  }

  wrap.appendChild(body);
  return wrap;
}

function renderFieldSafe(descriptor, path) {
  try {
    return renderField(descriptor, path);
  } catch (error) {
    console.error("[render-field] failed:", path, error);
    return renderFieldError(descriptor, path, error);
  }
}

function renderUnsupportedFieldNotice(schema, path) {
  return el("div", { class: "field-issue warning" },
    `字段 ${path} 的 schema 结构暂不支持渲染。`);
}

function renderFieldError(descriptor, path, error) {
  const title = descriptor?.title || descriptor?.name || path;
  return el("div", {
    class: "field field-render-error",
    "data-field-path": path
  }, [
    el("div", { class: "field-head" },
      el("div", { class: "field-label" }, title)),
    el("div", { class: "field-body" }, [
      el("div", { class: "field-issue error" },
        `这个字段渲染失败，已跳过以免整页空白: ${error?.message || error || "未知错误"}`),
      el("div", { class: "field-desc" }, path)
    ])
  ]);
}

function collectIssuesForAttr(attrName, path) {
  const out = [];
  for (const [key, list] of Object.entries(state.fieldIssues)) {
    if (key === path || key === attrName ||
        key.startsWith(attrName + ".") || key.startsWith(attrName + "[")) {
      out.push(...list);
    }
  }
  return out;
}

function isAmazonAttributeArray(schema) {
  if (!schema || schema.type !== "array") return false;
  const items = schema.items;
  if (!items || items.type !== "object" || !items.properties) return false;
  const props = items.properties;
  return props.value !== undefined &&
         (props.marketplace_id !== undefined || props.language_tag !== undefined);
}

function unwrapAmazonAttribute(value) {
  if (Array.isArray(value)) return value.map(unwrapAmazonAttribute);
  if (value && typeof value === "object" && "value" in value) {
    const inner = value.value;
    return (inner && typeof inner === "object") ? scalarFormValue(inner) : inner;
  }
  return value;
}

function scalarFormValue(value) {
  if (Array.isArray(value)) return scalarFormValue(value[0]);
  if (value && typeof value === "object") {
    if ("value" in value) return scalarFormValue(value.value);
    if ("media_location" in value) return scalarFormValue(value.media_location);
    if ("display_name" in value) return scalarFormValue(value.display_name);
    if ("color_name" in value) return scalarFormValue(value.color_name);
    if ("name" in value) return scalarFormValue(value.name);
    if ("type" in value) return scalarFormValue(value.type);
    if ("material" in value) return scalarFormValue(value.material);
    if ("classification" in value) return scalarFormValue(value.classification);
    return structuredValueText(value);
  }
  return value === null || value === undefined ? "" : value;
}

function valueEnumInfoForAmazonAttribute(schema) {
  const valueSchema = schema?.items?.properties?.value || schema;
  return extractEnumInfo(valueSchema || {});
}

function findCanonicalEnumValue(value, enumValues) {
  if (!value || !Array.isArray(enumValues) || enumValues.length === 0) return "";
  const exact = enumValues.find((item) => item === value);
  if (exact !== undefined) return exact;
  const lower = String(value).toLowerCase();
  return enumValues.find((item) => String(item).toLowerCase() === lower) || "";
}

// True iff `value` would appear as a selectable option in this brand-like field's
// dropdown. The dropdown shows {shop brands ∩ schema enum} (or just shop brands
// when schema has no enum). If a value isn't in that set, the dropdown silently
// renders the empty placeholder even though state.formData holds the value —
// which is what causes the "Brand/Manufacturer field appears to disappear" bug
// when the two fields are blindly cross-synced. Used to gate cross-sync below.
function brandValueIsSelectableForSchema(value, schema) {
  if (!value || !schema) return false;
  const { options } = brandOptionsForFieldSchema(schema);
  const v = String(value).toLowerCase();
  return options.some((o) => String(o.value).toLowerCase() === v);
}

// 品牌类字段(brand / manufacturer)的枚举并集。卖家备案品牌(如 GALAVMON)通常只
// 落在 brand 的实时 schema 枚举上,manufacturer 一律无枚举(自由文本)。把这个池补给
// "无枚举"的那个字段,运营就能把制造商也选成品牌(自由文本任意值都合法)。
function brandLikeEnumPool() {
  const props = state.schemaData?.schema?.properties || {};
  const pool = [];
  const seen = new Set();
  for (const fld of ["brand", "manufacturer"]) {
    const info = valueEnumInfoForAmazonAttribute(props[fld] || {});
    for (const v of (Array.isArray(info.enums) ? info.enums : [])) {
      if (v === null || v === undefined || v === "") continue;
      const key = String(v).toLowerCase();
      if (!seen.has(key)) { seen.add(key); pool.push(v); }
    }
  }
  return pool;
}

function brandOptionsForFieldSchema(schema) {
  const enumInfo = valueEnumInfoForAmazonAttribute(schema);
  const enumValues = Array.isArray(enumInfo.enums) ? enumInfo.enums : [];
  const shopRows = Array.isArray(state.shopBrands) ? state.shopBrands : [];
  const options = [];
  const seen = new Set();
  const add = (value, source, count = 0) => {
    if (value === null || value === undefined || value === "") return;
    const key = String(value).toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    options.push({ value, source, count });
  };

  if (enumValues.length > 0) {
    for (const sb of shopRows) {
      const canonical = findCanonicalEnumValue(sb.brand, enumValues);
      if (canonical) add(canonical, "shop", Number(sb.count || 0));
      // schema 的品牌枚举是"卖家相关"的,但 schema 缓存按(类目×站点)共享,
      // 可能是同站点另一家店的白名单 —— 本店用过的品牌即使不在枚举里也保留
      // 可选(实证:Oryven 在该店卖家后台可正常创建上线,2026-06-11)。
      else add(sb.brand, "shop-extra", Number(sb.count || 0));
    }
    for (const value of enumValues) add(value, "schema", 0);
  } else {
    for (const sb of shopRows) add(sb.brand, "shop", Number(sb.count || 0));
    // 自由文本(无枚举)的品牌类字段——典型是 manufacturer——把品牌类枚举池(如卖家
    // 备案品牌 GALAVMON,通常只落在 brand 上)也补进候选,让运营能把制造商设成品牌。
    // 仅当"本字段无枚举"时生效;有枚举约束的字段走上面分支、不受影响,跨字段同步守卫仍在。
    for (const v of brandLikeEnumPool()) add(v, "brand-pool", Number(0));
  }

  const sourceRank = { shop: 0, "shop-extra": 1, "brand-pool": 2, schema: 3 };
  options.sort((a, b) => {
    if (a.source !== b.source) return (sourceRank[a.source] ?? 9) - (sourceRank[b.source] ?? 9);
    return (b.count || 0) - (a.count || 0);
  });
  const extraShopCount = options.filter((item) => item.source === "shop-extra").length;
  return {
    options,
    enumCount: enumValues.length,
    shopCount: shopRows.length,
    extraShopCount,
    filteredShopCount: 0
  };
}

function defaultBrandValueForCurrentSchema(attrName = "brand") {
  const schema = state.schemaData?.schema?.properties?.[attrName];
  if (!schema) return state.shopBrands?.[0]?.brand || "";
  const { options } = brandOptionsForFieldSchema(schema);
  return options[0]?.value || "";
}

function renderBrandDropdown(schema, path, name) {
  const { options, enumCount, shopCount, extraShopCount } = brandOptionsForFieldSchema(schema);
  if (options.length === 0) return null;
  const current = String(scalarFormValue(getValueAtPath(state.formData, path)) || "");
  const select = el("select", {
    class: "field-input brand-select",
    onChange: (e) => {
      const value = e.target.value;
      setValueAtPath(state.formData, path, value);
      // Cross-sync brand ↔ manufacturer ONLY when the new value is actually
      // selectable in the other field's dropdown. Blind cross-sync (the previous
      // behavior) caused the "other field appears empty" bug when the two fields
      // had non-overlapping option sets (e.g. brand enum=["Thrynexon"], manufacturer
      // shop=["Jokureao","Gerrit"]). See brandValueIsSelectableForSchema above.
      if (name === "brand") {
        const mfSchema = state.schemaData?.schema?.properties?.manufacturer;
        if (mfSchema && brandValueIsSelectableForSchema(value, mfSchema)) {
          state.formData.manufacturer = value;
        }
      } else if (name === "manufacturer") {
        const brandSchema = state.schemaData?.schema?.properties?.brand;
        if (brandSchema && brandValueIsSelectableForSchema(value, brandSchema)) {
          state.formData.brand = value;
        }
      }
      onFieldChange(path);
      renderSchemaForm();
    },
    onFocus: () => { state.activeField = path; renderSuggestionPanel(); }
  }, [
    el("option", { value: "" }, "请选择本店品牌..."),
    ...options.map((item) => {
      const labelParts = [String(item.value)];
      if (item.source === "shop") labelParts.push(`本店已用 ${item.count || 0}`);
      else if (item.source === "shop-extra") labelParts.push(`本店已用 ${item.count || 0} · 不在类目枚举`);
      else if (item.source === "brand-pool") labelParts.push("品牌可选");
      else if (enumCount > 0) labelParts.push("Amazon 可用");
      const opt = el("option", { value: String(item.value) }, labelParts.join(" · "));
      if (String(item.value) === current) opt.selected = true;
      return opt;
    })
  ]);

  const hint = [];
  if (shopCount > 0) hint.push(`已拉取本店品牌 ${shopCount} 个`);
  if (enumCount > 0) hint.push(`当前 Product Type 官方可用品牌 ${enumCount} 个`);
  if (extraShopCount > 0) hint.push(`${extraShopCount} 个本店品牌不在类目枚举(仍可选,以亚马逊实际校验为准)`);
  const poolCount = options.filter((o) => o.source === "brand-pool").length;
  if (poolCount > 0) hint.push(`${poolCount} 个品牌可选(本字段自由文本,可设为品牌)`);
  return el("div", { class: "brand-select-wrap" }, [
    select,
    hint.length ? el("div", { class: "field-desc" }, hint.join(" · ")) : null
  ]);
}

function suggestionAllowedForSchema(schema, value) {
  const enumInfo = valueEnumInfoForAmazonAttribute(schema);
  if (!Array.isArray(enumInfo.enums) || enumInfo.enums.length === 0) return true;
  const scalar = scalarFormValue(value);
  return Boolean(findCanonicalEnumValue(scalar, enumInfo.enums));
}

function renderAmazonAttribute(schema, path, currentValue) {
  const itemSchema = schema.items;
  const valueSchema = itemSchema.properties.value || { type: "string" };
  // When schema.maxItems is unspecified (Amazon often leaves it undefined), use sensible defaults:
  //   bullet_point → 5 (Amazon convention: 5 highlight bullets)
  //   everything else → 1 (single value per marketplace, e.g. brand, item_name)
  const baseName = path.split(".").pop().replace(/\[.*$/, "");
  if (baseName === "recommended_browse_nodes") {
    return renderBrowseNodePicker(schema, path, currentValue);
  }
  const isBulletList = baseName === "bullet_point";
  const maxItems = (schema.maxItems != null) ? schema.maxItems : (isBulletList ? 5 : 1);
  const minItems = schema.minItems || 0;
  const valueExamples = valueSchema.examples
    || itemSchema.examples
    || schema.examples
    || [];

  let raw = unwrapAmazonAttribute(currentValue);

  // Single-value attribute → just one input. formData stored as plain string.
  if (maxItems === 1) {
    const single = Array.isArray(raw) ? raw[0] : raw;
    return renderInputForSchema(valueSchema, path, single, valueExamples);
  }

  // Multi-value: numbered rows, formData stored as array of strings.
  // Amazon Seller Central UI shows 5 slots upfront ONLY for bullet_point (要点). For all other
  // multi-value fields (color, external_product_id, unit_count, etc.) it shows 1 slot + a
  // "添加更多" link to expand. We mirror that — only eager-expand for bullet_point.
  if (!Array.isArray(raw)) raw = (raw === undefined || raw === "") ? [] : [raw];
  const eagerTarget = isBulletList ? Math.min(maxItems, 5) : 1;
  const slots = Math.min(Math.max(raw.length + 1, Math.max(minItems, 1), eagerTarget), maxItems);
  const wrap = el("div", { class: "amazon-attr-list" });
  for (let i = 0; i < slots; i++) {
    const row = el("div", { class: "amazon-attr-row" });
    row.appendChild(el("span", { class: "amazon-attr-num" }, `${i + 1}`));
    const control = renderInputForSchema(valueSchema, `${path}[${i}]`, raw[i], valueExamples);
    row.appendChild(isDomNode(control) ? control : renderUnsupportedFieldNotice(valueSchema, `${path}[${i}]`));
    const canRemove = i < raw.length && i >= minItems && raw[i] !== undefined && raw[i] !== "";
    if (canRemove) {
      row.appendChild(el("button", {
        class: "amazon-attr-remove", type: "button", title: "删除此项",
        onClick: () => {
          const arr = (getValueAtPath(state.formData, path) || []).slice();
          const flat = arr.map((v) => (v && typeof v === "object" && "value" in v) ? v.value : v);
          flat.splice(i, 1);
          setValueAtPath(state.formData, path, flat);
          renderSchemaForm();
        }
      }, "×"));
    }
    wrap.appendChild(row);
  }
  return wrap;
}

// ============================================================
// Schema-pattern-driven renderers — detect structural patterns in any SP-API schema
// (across all 1859+ product types) and render Amazon-style flat controls.
// NOT keyed on field names. Works for TIGHTS, HEADPHONES, KITCHEN, etc. uniformly.
// All labels come from schema.title (locale=zh_CN returns Chinese).
// ============================================================

// Meta keys the user should never see/edit — auto-injected at submit time via
// formDataToAttributes() + normalizeAttributeValue().
const META_OBJECT_KEYS = new Set(["marketplace_id", "language_tag"]);

// Find the first numeric sub-property in items.properties (used to discover the price field —
// could be "value", "value_with_tax", "amount", etc. — schema authors choose the name).
function findNumericKey(itemsProps, excludeKeys) {
  const exclude = new Set(["currency", "marketplace_id", "language_tag", "unit", ...(excludeKeys || [])]);
  return Object.keys(itemsProps).find((k) => {
    if (exclude.has(k)) return false;
    const t = itemsProps[k]?.type;
    return t === "number" || t === "integer";
  });
}

function detectFieldPattern(schema, path) {
  if (!schema || schema.type !== "array") return null;
  const items = schema.items;
  if (!items || items.type !== "object" || !items.properties) return null;
  const props = items.properties;
  const meaningfulKeys = Object.keys(props).filter((k) => !META_OBJECT_KEYS.has(k));

  // variation_theme schemas are not consistent across product types. Some expose
  // enum values like COLOR/SIZE, others use Seller-Central-style SizeColor.
  // Treat the attribute name itself as the signal so the custom variation UI
  // wins instead of falling back to a plain text input.
  if (path === "variation_theme" && meaningfulKeys.length === 1) return "variation-theme";

  // 1. Image locator: marketplace_id + media_location (Amazon's image upload URL pattern).
  //    Structural detection — works for main_product_image_locator, other_product_image_locator_*,
  //    swatch_product_image_locator AND any future image field that follows the same shape.
  if (props.media_location && !props.value) return "image-locator";

  // 2. Fulfillment: has fulfillment_channel_code + quantity
  if (props.fulfillment_channel_code && "quantity" in props) return "fulfillment";

  // 2b. Unit count: Amazon shows type + numeric count as two sibling controls.
  // The generic Amazon-attribute renderer only displays `value`, so handle this
  // structure before the plain `{value}` path gets a chance to flatten it.
  if (props.type && props.value && path === "unit_count") return "unit-count";

  // 3. Price (purchasable_offer-like): currency + nested our_price array
  if (props.currency && props.our_price) return "price-nested";

  // 4. Price (list_price-like): currency + a numeric sibling (any name — value, value_with_tax,
  //    amount, price, etc.). We don't hardcode key names — schemas across categories vary.
  if (props.currency && findNumericKey(props)) return "price-simple";

  // 5. Dimensions group: 2+ sub-objects each {value, unit}
  const measurementSubs = Object.keys(props).filter((k) => {
    const p = props[k];
    return p && p.type === "object" && p.properties && p.properties.value && p.properties.unit;
  });
  if (measurementSubs.length >= 2) return "dimensions";

  // 6. Single measurement: numeric value + unit (enum)
  if (props.unit && findNumericKey(props)) return "measurement";

  // 7. Variation theme: items has 1 meaningful enum-string key with at least one "/" combo
  //    value (e.g. variation_theme.name with enum ["COLOR", "SIZE", "COLOR/SIZE", ...]).
  //    Renders as checkbox multi-select on atomic dimensions; reverse-looks-up the matching
  //    enum value by atom-set equality (NOT alphabetical join — Amazon's enum order is
  //    arbitrary: "COLOR/SIZE" exists but "SIZE/COLOR" doesn't, etc.).
  //    Detected BEFORE single-field so it wins for variation_theme but still falls through
  //    to single-field for other 1-key shapes like outer / ghs / gpsr_manufacturer_reference.
  if (meaningfulKeys.length === 1 && meaningfulKeys[0] !== "value") {
    const sub = props[meaningfulKeys[0]];
    if (sub && sub.type === "string") {
      const subEnumInfo = extractEnumInfo(sub);
      if (subEnumInfo.enums && subEnumInfo.enums.some((v) => typeof v === "string" && v.includes("/"))) {
        return "variation-theme";
      }
    }
    // 8. Single-field fallback: items has exactly ONE meaningful (non-meta) key, AND that key
    //    is NOT `value` (because `value` is the Amazon-attribute pattern, handled separately as
    //    isAmazonAttributeArray — important because bullet_point / brand / item_name all have
    //    items.properties.value and we want multi-row rendering when maxItems > 1).
    //    Examples that DO match single-field:
    //      outer = [marketplace_id, material] → render as material text input directly
    //      ghs = [marketplace_id, classification] → render as classification enum dropdown
    //      gpsr_manufacturer_reference = [marketplace_id, gpsr_manufacturer_email_address] → text
    return "single-field";
  }

  return null;
}

function defaultCurrencyForMarketplace() {
  const map = {
    "A1F83G8C2ARO7P": "GBP",
    "A28R8C7NBKEWEA": "EUR",
    "A1PA6795UKMFR9": "EUR",
    "ATVPDKIKX0DER": "USD",
    "A13V1IB3VIYZZH": "EUR",
    "APJ6JRA9NG5V4": "EUR",
    "A1RKKUPIHCS9HS": "EUR",
    "A1805IZSGTT6HS": "EUR",
    "A2NODRKZP88ZB9": "SEK",
    "A1C3SOZRARQ6R3": "PLN",
    "A1AM78C64UM0Y8": "USD",
    "A2EUQ1WTGCTBG2": "CAD",
    "A39IBJ37TRP1C6": "AUD"
  };
  return map[state.marketplaceId] || "GBP";
}

function currencySymbol(code) {
  return { GBP: "£", USD: "$", EUR: "€", JPY: "¥", CAD: "C$", AUD: "A$", SEK: "kr", PLN: "zł" }[code] || "";
}

// Helper: build a currency-prefixed price row (used by both price patterns).
// If currencyHidden=true, render a static symbol prefix instead of an interactive dropdown —
// Amazon UI does this for list_price.currency (it's locked to marketplace's currency).
function _buildCurrencyPriceRow({ currencyOpts, currency, price, onCurrencyChange, onPriceChange, onCommit, placeholder, currencyHidden }) {
  const wrap = el("div", { class: "compact-row" });
  if (currencyHidden) {
    wrap.appendChild(el("span", { class: "currency-prefix" }, `${currencySymbol(currency)} ${currency}`));
  } else {
    const currencySel = el("select", {
      class: "field-input compact-narrow",
      onChange: (e) => { onCurrencyChange(e.target.value); onCommit(); }
    }, currencyOpts.map((v) => {
      const opt = el("option", { value: v }, `${currencySymbol(v)} ${v}`);
      if (v === currency) opt.selected = true;
      return opt;
    }));
    wrap.appendChild(currencySel);
  }
  const priceInput = el("input", {
    type: "number", step: "0.01", min: "0",
    class: "field-input",
    placeholder: placeholder || "",
    onInput: (e) => onPriceChange(e.target.value === "" ? "" : Number(e.target.value)),
    onChange: () => onCommit()
  });
  if (price !== undefined && price !== "" && price !== null) priceInput.value = price;
  wrap.appendChild(priceInput);
  return wrap;
}

// pattern: price-simple — items = {currency, <numericKey>, [marketplace_id]}
// numericKey is the price field — could be value, value_with_tax, amount, etc.
function renderPriceSimple(schema, path, value) {
  const items = schema.items;
  const itemsProps = items.properties;
  const numKey = findNumericKey(itemsProps) || "value";
  const item = (Array.isArray(value) && value[0]) || {};
  const currency = item.currency || defaultCurrencyForMarketplace();
  let price = item[numKey];
  const currencyOpts = extractEnumOptions(itemsProps.currency) || ["GBP", "USD", "EUR", "JPY"];
  const hasMp = !!itemsProps.marketplace_id;
  const numSchema = itemsProps[numKey] || {};
  const placeholder = (numSchema.examples?.[0] != null) ? `例:${numSchema.examples[0]}` : "";

  const writeBack = (cur, p) => {
    const obj = { currency: cur, [numKey]: p };
    if (hasMp) obj.marketplace_id = state.marketplaceId;
    setValueAtPath(state.formData, path, [obj]);
  };
  let curCur = currency, curPrice = price ?? "";
  return _buildCurrencyPriceRow({
    currencyOpts, currency, price,
    onCurrencyChange: (v) => { curCur = v; writeBack(curCur, curPrice); },
    onPriceChange: (v) => { curPrice = v; writeBack(curCur, curPrice); },
    onCommit: () => onFieldChange(path),
    placeholder,
    currencyHidden: itemsProps.currency?.hidden === true
  });
}

// pattern: price-nested — items = {currency, our_price:[{schedule:[{value_with_tax}]}], [marketplace_id], ...}
function renderPriceNested(schema, path, value) {
  const items = schema.items;
  const item = (Array.isArray(value) && value[0]) || {};
  const currency = item.currency || defaultCurrencyForMarketplace();
  const currencyOpts = extractEnumOptions(items.properties.currency) || ["GBP", "USD", "EUR", "JPY"];
  const hasMp = !!items.properties.marketplace_id;
  // Numeric value key inside schedule: usually value_with_tax, but be defensive
  const scheduleProps = items.properties.our_price?.items?.properties?.schedule?.items?.properties || {};
  const numKey = scheduleProps.value_with_tax ? "value_with_tax" : (Object.keys(scheduleProps).find((k) => scheduleProps[k]?.type === "number" || scheduleProps[k]?.type === "integer") || "value_with_tax");
  const price = item.our_price?.[0]?.schedule?.[0]?.[numKey];

  const writeBack = (cur, p) => {
    const obj = {
      currency: cur,
      our_price: [{ schedule: [{ [numKey]: p }] }]
    };
    if (hasMp) obj.marketplace_id = state.marketplaceId;
    setValueAtPath(state.formData, path, [obj]);
  };
  let curCur = currency, curPrice = price ?? "";
  return _buildCurrencyPriceRow({
    currencyOpts, currency, price,
    onCurrencyChange: (v) => { curCur = v; writeBack(curCur, curPrice); },
    onPriceChange: (v) => { curPrice = v; writeBack(curCur, curPrice); },
    onCommit: () => onFieldChange(path),
    placeholder: "例:9.99",
    currencyHidden: items.properties.currency?.hidden === true
  });
}

// pattern: unit-count — items = {type:{value,language_tag}, value, marketplace_id}
function renderUnitCount(schema, path, value) {
  const props = schema.items?.properties || {};
  const item = (Array.isArray(value) && value[0]) || {};
  const typeSchema = props.type || {};
  const typeValueSchema = unitCountTypeValueSchema(typeSchema);
  const typeValuePath = unitCountTypeValuePath(path, typeSchema);
  const rawTypeValue = unitCountTypeCurrentValue(item.type, typeSchema);
  const typeValue = unitCountTypeDisplayValueForSchema(rawTypeValue, typeValueSchema);
  const countSchema = props.value || { type: "number" };
  const safeCount = saneItemCount(item.value);
  const countValue = safeCount || (item.value ? "" : item.value);

  const wrap = el("div", { class: "object-container unit-count-container" });
  wrap.appendChild(renderInlineSubField(
    typeSchema.title || "单位计数类型",
    renderInputForSchema(typeValueSchema, typeValuePath, typeValue, typeValueSchema.examples || typeSchema.examples || [])
  ));
  wrap.appendChild(renderInlineSubField(
    countSchema.title || "单位计数",
    renderInputForSchema(countSchema, `${path}[0].value`, countValue, countSchema.examples || schema.examples || [])
  ));
  return wrap;
}

function renderInlineSubField(labelText, control) {
  return el("div", { class: "field inline-sub-field" }, [
    el("div", { class: "field-head" }, el("div", { class: "field-label" }, labelText)),
    el("div", { class: "field-body" }, control)
  ]);
}

function unitCountTypeValueSchema(typeSchema) {
  if (typeSchema?.type === "array") return typeSchema.items?.properties?.value || typeSchema.items || {};
  if (typeSchema?.properties?.value) return typeSchema.properties.value;
  return typeSchema || {};
}

function unitCountTypeValuePath(path, typeSchema) {
  if (typeSchema?.type === "array") return `${path}[0].type[0].value`;
  if (typeSchema?.properties?.value) return `${path}[0].type.value`;
  return `${path}[0].type`;
}

function unitCountTypeCurrentValue(typeValue, typeSchema) {
  if (typeSchema?.type === "array") return Array.isArray(typeValue) ? typeValue[0]?.value : undefined;
  if (typeSchema?.properties?.value) return typeValue?.value;
  return typeValue;
}

// pattern: fulfillment — items = {fulfillment_channel_code, quantity, ...}
// FBA channel enum varies per marketplace. For DE/FR/IT/ES/NL/PL/SE we prefer
// AMAZON_EU over AMAZON_EU_RAFN: RAFN is present in some schemas but Amazon can
// suppress it with 12998 for normal seller inventory, causing Seller Central to
// keep showing the merchant-fulfilled row. Always verify the candidate exists
// in the PT enum; fall back to another AMAZON_* before DEFAULT.
function fbaChannelForMarketplace(marketplaceId, enumOpts) {
  // 2026-06-12 全站点定版:RAFN(远程配送计划)渠道码一律不做首选 —— schema 枚举
  // 里有它但类目/卖家没开通时预检必 90244(UK 已实证 3 个类目连环中招),普通 FBA
  // 用本区基础渠道码(AMAZON_EU/NA/FE)。RAFN 只在枚举里没有基础码时才兜底。
  const candidatesByMp = {
    "A1F83G8C2ARO7P": ["AMAZON_EU", "AMAZON_UK_RAFN", "AMAZON_EU_RAFN"],   // UK
    "A1PA6795UKMFR9": ["AMAZON_EU", "AMAZON_EU_RAFN"],                      // DE
    "A13V1IB3VIYZZH": ["AMAZON_EU", "AMAZON_EU_RAFN"],                      // FR
    "APJ6JRA9NG5V4":  ["AMAZON_EU", "AMAZON_EU_RAFN"],                      // IT
    "A1RKKUPIHCS9HS": ["AMAZON_EU", "AMAZON_EU_RAFN"],                      // ES
    "A1805IZSGTT6HS": ["AMAZON_EU", "AMAZON_EU_RAFN"],                      // NL
    "A1C3SOZRARQ6R3": ["AMAZON_EU", "AMAZON_EU_RAFN"],                      // PL
    "A2NODRKZP88ZB9": ["AMAZON_EU", "AMAZON_EU_RAFN"],                      // SE
    "A33AVAJ2PDY3EV": ["AMAZON_EU", "AMAZON_EU_RAFN"],                      // TR
    "ATVPDKIKX0DER":  ["AMAZON_NA"],                                         // US
    "A2EUQ1WTGCTBG2": ["AMAZON_NA"],                                         // CA
    "A1AM78C64UM0Y8": ["AMAZON_NA"],                                         // MX
    "A1VC38T7YXB528": ["AMAZON_FE"],                                         // JP
    "A39IBJ37TRP1C6": ["AMAZON_JP"]                                          // AU: 官方 FBA 码就是 AMAZON_JP(2026-07-02 审计 63 个线上真实 FBA listing 实证;非跨区错码)
  };
  const cands = candidatesByMp[marketplaceId] || [];
  const base = cands[0] || null;  // 本区基础码(AMAZON_NA/EU/FE)
  // 拒绝值记忆(2026-06-12):schema 枚举会"过度承诺"——RAFN 这类远程配送渠道码
  // 在枚举里但类目/卖家没开通时 Amazon 预检直接 90244 拒(实证 DEMO-A3D7-UK 的
  // REUSABLE_INCONTINENCE_SURFACE_PROTECTOR/FIGURINE 拒 AMAZON_UK_RAFN)。
  // 该 PT 已被拒过的渠道码自动跳过,落到下一候选(如 AMAZON_EU),全公司共享自学习。
  const rejected = new Set(
    (state.rejectedValuesByField && state.rejectedValuesByField.fulfillment_availability) || []
  );
  // 任一 *_RAFN 被拒 → 整个 RAFN 家族(远程配送计划)对该类目都按未开通处理,
  // 直接落 AMAZON_EU,不让运营逐个候选再撞一轮 90244
  const rafnRejected = [...rejected].some((v) => /_RAFN$/.test(String(v)));
  const isRafnLike = (c) => /_RAFN$/.test(c) || /_VCS$/.test(c);
  const blocked = (c) => rejected.has(c) || (rafnRejected && /_RAFN$/.test(c));
  const usable = (c) => enumOpts.includes(c) && !blocked(c);
  const enumHasFba = enumOpts.some((o) => o.startsWith("AMAZON"));
  // 候选表里的基础渠道码优先;RAFN 族即使在候选表里也排在基础码之后(见上)
  for (const c of cands) if (usable(c)) return c;
  // ★本区硬编码基础码(来自 candidatesByMp,是实证权威码:AU=AMAZON_JP 审计63个线上FBA实证)
  //   —— 直接信任,不再要求「枚举里有 AMAZON_*」。2026-07-08 定位:AU 244 次提交降级 DEFAULT(128个已
  //   上线成卖家自配送)的根因就是原来这里的 enumHasFba 条件:前端加载的 schema 枚举陈旧/缺 AMAZON_JP 时
  //   enumHasFba=false → 跳过 base → 落 DEFAULT,静默降级成 FBM。base 是硬编码权威值,与易变的 schema 无关,
  //   故只要没被拒绝值台账拉黑就返回它。(未列入 candidatesByMp 的站点 base=null,不受影响,仍走下方兜底。)
  if (base && !blocked(base)) return base;
  // 同区族(base / base_RAFN / base_VCS)兜底;仍无 → 该类目/该站点没有可信本区 FBA 码 → 落 DEFAULT(FBM)。
  // ★绝不再退到 enumOpts[0]:AU 等站点 base 为空时,枚举首项常是跨区的 AMAZON_JP,
  //   退到它会让界面显示可勾的「FBA (AMAZON_JP)」——运营勾了服务端又纠回 FBM,前后端打架、误导运营。
  //   诚实做法:无本区码 = 该站点此类目只能 FBM,返回 DEFAULT 让 FBA 选项置灰。
  const sameFamily = (o) => base && (o === base || o.startsWith(base + "_"));
  return enumOpts.find((o) => sameFamily(o) && !isRafnLike(o) && !blocked(o))
    || enumOpts.find((o) => sameFamily(o) && !blocked(o))
    || "DEFAULT";
}

function renderFulfillment(schema, path, value) {
  const items = schema.items;
  const item = (Array.isArray(value) && value[0]) || {};
  const channelOpts = extractEnumOptions(items.properties.fulfillment_channel_code) || ["DEFAULT", "AMAZON_NA"];
  // Resolve the marketplace-specific FBA channel — this is what goes on the
  // wire when the operator clicks "亚马逊配送 (FBA)". If the schema's enum
  // doesn't list any AMAZON_* (rare PTs are FBM-only), the FBA radio is
  // disabled and we tell the operator why.
  const fbaCh = fbaChannelForMarketplace(state.marketplaceId, channelOpts);
  const fbaAvailable = typeof fbaCh === "string" && fbaCh.startsWith("AMAZON");
  // Current channel = whatever's in formData; if it's any AMAZON_* it's "FBA"
  // for UI purposes, else "FBM" (DEFAULT).
  const rawChannel = item.fulfillment_channel_code;
  const isCurrentlyFba = typeof rawChannel === "string" && rawChannel.startsWith("AMAZON");
  // Show the resolved enum next to the label so operators see what gets posted.
  // AU 官方 FBA 码就是 AMAZON_JP(2026-07-02 审计线上 FBA listing 实证)——标签注明,
  // 免得运营看到 "JP" 误以为要发到日本站。
  const fbaLabelDetail = fbaAvailable
    ? (state.marketplaceId === "A39IBJ37TRP1C6" && fbaCh === "AMAZON_JP"
        ? " (AMAZON_JP · 澳洲站 FBA 官方渠道码,非日本)"
        : ` (${fbaCh})`)
    : " — 此类目不支持";
  const radioOptions = [
    { value: "DEFAULT", label: "卖家自行配送 (FBM)", disabled: false },
    { value: fbaCh,     label: `亚马逊配送 (FBA)${fbaLabelDetail}`, disabled: !fbaAvailable }
  ];
  const quantity = item.quantity ?? "";
  const qtyTitle = items.properties.quantity?.title || "数量";
  const chTitle = items.properties.fulfillment_channel_code?.title || "配送渠道";

  let curCh = isCurrentlyFba ? fbaCh : (rawChannel || "DEFAULT");
  let curQty = quantity === "" ? "" : Number(quantity);
  const isFba = () => typeof curCh === "string" && curCh.startsWith("AMAZON");
  const writeBack = () => {
    const item = {
      fulfillment_channel_code: curCh,
      marketplace_id: state.marketplaceId
    };
    if (!isFba()) item.quantity = curQty === "" ? 0 : curQty;
    setValueAtPath(state.formData, path, [item]);
    if (isFba()) delete state.formData.merchant_shipping_group;
  };
  // If formData held an invalid channel (e.g. legacy AMAZON_EU on UK that
  // Amazon silently degrades to DEFAULT), correct it now.
  if (isCurrentlyFba && rawChannel !== fbaCh) {
    curCh = fbaCh;
    writeBack();
  }

  const wrap = el("div", { class: "ff-row" + (isFba() ? " is-fba" : "") });
  wrap.appendChild(el("div", { class: "ff-sub" }, [
    el("label", { class: "ff-label" }, qtyTitle),
    el("input", {
      type: "number", min: "0", step: "1",
      class: "field-input",
      placeholder: isFba() ? "FBA库存由入库控制" : "例:100",
      value: curQty === "" ? "" : String(curQty),
      disabled: isFba(),
      onInput: (e) => { curQty = e.target.value === "" ? "" : Number(e.target.value); writeBack(); },
      onChange: () => onFieldChange(path)
    })
  ]));
  wrap.appendChild(el("div", { class: "ff-sub" }, [
    el("label", { class: "ff-label" }, chTitle),
    el("div", { class: "ff-radio-group" }, radioOptions.map((opt) =>
      el("label", {
        class: "ff-radio" + (curCh === opt.value ? " is-active" : "") + (opt.disabled ? " is-disabled" : "")
      }, [
        el("input", {
          type: "radio", name: `ff_${path}`, value: opt.value,
          checked: curCh === opt.value,
          disabled: opt.disabled,
          onChange: () => { curCh = opt.value; writeBack(); onFieldChange(path); renderSchemaForm(); }
        }),
        opt.label
      ])
    ))
  ]));
  wrap.appendChild(el("div", { class: "ff-hint" },
    isFba()
      ? "已选择亚马逊配送。提交时只发送 FBA 配送渠道，不发送卖家库存数量和 FBM 配送模板；实际可售库存以 FBA 入仓/库存管理为准。"
      : "卖家自配送会提交可售数量，并使用 Seller Central 的配送模板。"
  ));
  return wrap;
}

// pattern: dimensions — items has 2+ sub-objects each {value, unit}
// Render a small banner showing the source of the default value for
// item_package_dimensions / item_package_weight. Three tiers:
//   1. MySQL factory QC (cg_package_* / cg_product_gross_weight) — green, authoritative
//   2. Competitor scrape (packageDimensions / itemWeight) — orange, fallback
//   3. Neither — yellow warning, manual fill needed
// Each tier offers a one-click "↺ 重置" so the operator can revert edits to the source value.
function renderMysqlDimsBanner(path, kind /* "dimensions" | "weight" */) {
  const dim = state.currentProduct?.dimensions || {};
  const cs = state.competitor?.suggestions || {};
  const dimUnitMap = { cm: "centimeters", mm: "millimeters", inch: "inches", m: "meters" };
  const wtUnitMap = { g: "grams", kg: "kilograms", oz: "ounces", lb: "pounds" };

  if (kind === "dimensions") {
    const haveMysql = dim.lengthCm > 0 && dim.widthCm > 0 && dim.heightCm > 0;
    if (haveMysql) {
      return el("div", { class: "mysql-dim-banner" }, [
        el("span", {}, `📦 MySQL 实测包装: ${dim.lengthCm} × ${dim.widthCm} × ${dim.heightCm} cm`),
        el("button", {
          class: "mysql-dim-reset", type: "button",
          title: "重置为 MySQL 实测值",
          onClick: (e) => {
            e.preventDefault();
            setValueAtPath(state.formData, path, [{
              marketplace_id: state.marketplaceId,
              length: { value: Number(dim.lengthCm), unit: "centimeters" },
              width:  { value: Number(dim.widthCm),  unit: "centimeters" },
              height: { value: Number(dim.heightCm), unit: "centimeters" }
            }]);
            renderSchemaForm();
          }
        }, "↺ 重置")
      ]);
    }
    const compDims = cs.packageDimensions || cs.itemDimensions;
    if (compDims && Number(compDims.length) > 0) {
      const compUnit = dimUnitMap[compDims.unit] || "centimeters";
      const compUnitShort = compDims.unit || "cm";
      return el("div", { class: "mysql-dim-banner is-competitor" }, [
        el("span", {}, `🎯 竞品包装: ${compDims.length} × ${compDims.width} × ${compDims.height} ${compUnitShort} (MySQL 无质检数据)`),
        el("button", {
          class: "mysql-dim-reset", type: "button",
          title: "重置为竞品包装值",
          onClick: (e) => {
            e.preventDefault();
            const nextValue = [{
              marketplace_id: state.marketplaceId,
              length: { value: Number(compDims.length), unit: compUnit },
              width:  { value: Number(compDims.width) || Number(compDims.length), unit: compUnit },
              height: { value: Number(compDims.height) || Number(compDims.length), unit: compUnit }
            }];
            setValueAtPathFromSource(path, nextValue, "competitor", "竞品包装尺寸");
            renderSchemaForm();
          }
        }, "↺ 用竞品值")
      ]);
    }
    return el("div", { class: "mysql-dim-banner is-empty" },
      "⚠ MySQL 无此 SKU 的质检尺寸,竞品也未提供包装尺寸,需手填(建议补录到 productList.cg_package_*)");
  }

  if (kind === "weight") {
    if (dim.grossWeightG > 0) {
      return el("div", { class: "mysql-dim-banner" }, [
        el("span", {}, `📦 MySQL 实测重量: ${dim.grossWeightG} g`),
        el("button", {
          class: "mysql-dim-reset", type: "button",
          title: "重置为 MySQL 实测值",
          onClick: (e) => {
            e.preventDefault();
            setValueAtPath(state.formData, path, [{
              marketplace_id: state.marketplaceId,
              value: Number(dim.grossWeightG),
              unit: "grams"
            }]);
            renderSchemaForm();
          }
        }, "↺ 重置")
      ]);
    }
    const compWt = cs.packageWeight || cs.itemWeight;
    if (compWt && Number(compWt.value) > 0) {
      const compUnit = wtUnitMap[compWt.unit] || "grams";
      const compUnitShort = compWt.unit || "g";
      return el("div", { class: "mysql-dim-banner is-competitor" }, [
        el("span", {}, `🎯 竞品重量: ${compWt.value} ${compUnitShort} (MySQL 无质检数据)`),
        el("button", {
          class: "mysql-dim-reset", type: "button",
          title: "重置为竞品重量值",
          onClick: (e) => {
            e.preventDefault();
            const nextValue = [{
              marketplace_id: state.marketplaceId,
              value: Number(compWt.value),
              unit: compUnit
            }];
            setValueAtPathFromSource(path, nextValue, "competitor", "竞品包装重量");
            renderSchemaForm();
          }
        }, "↺ 用竞品值")
      ]);
    }
    return el("div", { class: "mysql-dim-banner is-empty" },
      "⚠ MySQL 无此 SKU 的质检重量,竞品也未提供重量,需手填");
  }
  return null;
}

function renderDimensions(schema, path, value) {
  const items = schema.items;
  const subProps = items.properties;
  const measurementKeys = Object.keys(subProps).filter((k) => {
    const p = subProps[k];
    return p && p.type === "object" && p.properties && p.properties.value && p.properties.unit;
  });
  const hasMp = !!subProps.marketplace_id;
  const item = (Array.isArray(value) && value[0]) || {};

  // Pull values + a shared unit (first non-empty unit; fallback to enum's first option)
  const firstSub = measurementKeys[0];
  const sampleUnitSchema = subProps[firstSub].properties.unit;
  const unitOpts = extractEnumOptions(sampleUnitSchema) || [];
  // Prefer existing unit on the data, then a sensible default (centimeters for
  // length / grams for weight) if the enum supports it, then the first enum
  // option. Amazon's length enum starts with `decimeters` alphabetically which
  // is almost never the right pick — explicitly fall back to centimeters first.
  const preferredUnit = ["centimeters", "grams", "millimeters", "inches"]
    .find((u) => unitOpts.includes(u));
  let sharedUnit = measurementKeys.map((k) => item[k]?.unit).find(Boolean)
    || preferredUnit
    || unitOpts[0]
    || "centimeters";
  const values = {};
  for (const k of measurementKeys) values[k] = item[k]?.value ?? "";

  const writeBack = () => {
    const obj = {};
    if (hasMp) obj.marketplace_id = state.marketplaceId;
    for (const k of measurementKeys) obj[k] = { value: values[k], unit: sharedUnit };
    setValueAtPath(state.formData, path, [obj]);
  };

  // Outer container so we can stack a MySQL banner above the inputs
  const outer = el("div", { class: "dims-with-banner" });
  if (path === "item_package_dimensions") {
    const banner = renderMysqlDimsBanner(path, "dimensions");
    if (banner) outer.appendChild(banner);
  }
  const wrap = el("div", { class: "dims-row" });
  measurementKeys.forEach((k, i) => {
    const subLabel = subProps[k].title || prettify(k);
    wrap.appendChild(el("div", { class: "dims-cell" }, [
      el("label", { class: "ff-label" }, subLabel),
      el("input", {
        type: "number", min: "0", step: "0.01",
        class: "field-input",
        value: values[k] === "" ? "" : String(values[k]),
        onInput: (e) => { values[k] = e.target.value === "" ? "" : Number(e.target.value); writeBack(); },
        onChange: () => onFieldChange(path)
      })
    ]));
    if (i < measurementKeys.length - 1) {
      wrap.appendChild(el("span", { class: "dims-x" }, "×"));
    }
  });
  wrap.appendChild(el("div", { class: "dims-cell" }, [
    el("label", { class: "ff-label" }, sampleUnitSchema.title || "单位"),
    el("select", {
      class: "field-input compact-narrow",
      onChange: (e) => { sharedUnit = e.target.value; writeBack(); onFieldChange(path); }
    }, unitOpts.map((u) => {
      const opt = el("option", { value: u }, u);
      if (u === sharedUnit) opt.selected = true;
      return opt;
    }))
  ]));
  outer.appendChild(wrap);
  return outer;
}

// pattern: measurement — items = {<numericKey>, unit (enum), [marketplace_id]}
function renderMeasurement(schema, path, value) {
  const items = schema.items;
  const itemsProps = items.properties;
  const numKey = findNumericKey(itemsProps) || "value";
  const item = (Array.isArray(value) && value[0]) || {};
  const unitOpts = extractEnumOptions(itemsProps.unit) || [];
  let val = item[numKey] ?? "";
  // Prefer common units (grams / centimeters / milliliters) over the enum's
  // first option, which can be exotic (decimeters, hundredths_inches, etc.).
  // Context-aware: capacity field defaults to volume (liters) not weight (grams).
  // Use schema's unit.examples first (most authoritative per-PT hint), then fall
  // back to a generic priority list tuned by attribute name.
  const attrName = String(path || "").split(/[.[]/)[0];
  const isCapacityLike = /capacity|volume/i.test(attrName);
  const isWeightLike = /weight|gewicht/i.test(attrName);
  const unitExamples = Array.isArray(itemsProps.unit?.examples) ? itemsProps.unit.examples : [];
  // Match example case-insensitively against enum (Amazon's examples often differ in case
  // — e.g. "Liters" vs enum "liters").
  const fromExample = unitExamples
    .map((ex) => unitOpts.find((u) => String(u).toLowerCase() === String(ex).toLowerCase()))
    .find(Boolean);
  const priority = isCapacityLike
    ? ["liters", "milliliters", "gallons", "fluid_ounces", "cubic_centimeters"]
    : isWeightLike
      ? ["grams", "kilograms", "ounces", "pounds"]
      : ["grams", "centimeters", "milliliters", "kilograms", "millimeters", "inches"];
  const preferredMeasureUnit = fromExample || priority.find((u) => unitOpts.includes(u));
  let unit = item.unit || preferredMeasureUnit || unitOpts[0] || "";
  const hasMp = !!itemsProps.marketplace_id;
  const numSchema = itemsProps[numKey] || {};
  const placeholder = numSchema.examples?.[0] != null ? `例:${numSchema.examples[0]}` : "";

  const writeBack = () => {
    const obj = { [numKey]: val, unit };
    if (hasMp) obj.marketplace_id = state.marketplaceId;
    setValueAtPath(state.formData, path, [obj]);
  };

  const outer = el("div", { class: "dims-with-banner" });
  if (path === "item_package_weight") {
    const banner = renderMysqlDimsBanner(path, "weight");
    if (banner) outer.appendChild(banner);
  }
  const wrap = el("div", { class: "compact-row" });
  wrap.appendChild(el("input", {
    type: "number", min: "0", step: "0.001",
    class: "field-input",
    placeholder,
    value: val === "" ? "" : String(val),
    onInput: (e) => { val = e.target.value === "" ? "" : Number(e.target.value); writeBack(); },
    onChange: () => onFieldChange(path)
  }));
  wrap.appendChild(el("select", {
    class: "field-input compact-narrow",
    onChange: (e) => { unit = e.target.value; writeBack(); onFieldChange(path); }
  }, unitOpts.map((u) => {
    const opt = el("option", { value: u }, u);
    if (u === unit) opt.selected = true;
    return opt;
  })));
  outer.appendChild(wrap);
  return outer;
}

// pattern: image-locator — items = {marketplace_id, media_location}
// Delegate to the existing image picker (thumbnails + URL input + auto-fill from product images).
function renderImageLocatorPattern(schema, path, value) {
  // Translate array-of-object value into the simple URL the image picker expects
  let url = "";
  if (Array.isArray(value) && value[0]) {
    url = value[0].media_location || "";
  } else if (typeof value === "string") {
    url = value;
  }
  // The image picker writes back a plain string URL; serialization wraps it via the schema below.
  // We need a thin adapter: when the picker calls setValueAtPath(path, url), the result is a string.
  // formDataToAttributes will then call normalizeAttributeValue which adds marketplace_id but
  // expects `value`, not `media_location`. So we keep the array-of-object shape here ourselves.
  return renderImagePickerForMediaLocation(schema, path, url);
}

function renderImagePickerForMediaLocation(schema, path, urlValue) {
  const available = availableProductImages();
  const wrap = el("div", { class: "image-picker" });

  const writeBack = (url) => {
    if (!url) { setValueAtPath(state.formData, path, ""); return; }
    setValueAtPath(state.formData, path, [{
      marketplace_id: state.marketplaceId,
      media_location: url
    }]);
  };

  if (urlValue) {
    wrap.appendChild(el("div", { class: "image-picker-preview" }, [
      el("img", { src: displayImageUrl(urlValue), alt: "" }),
      el("button", {
        class: "image-picker-clear", type: "button", title: "清除",
        onClick: () => { writeBack(""); renderSchemaForm(); }
      }, "×")
    ]));
  }

  const urlInput = el("input", {
    type: "url",
    class: "field-input",
    placeholder: "粘贴图片 URL,或从下方缩略图选择",
    onInput: (e) => writeBack(e.target.value),
    onChange: () => onFieldChange(path)
  });
  if (urlValue) urlInput.value = urlValue;
  wrap.appendChild(urlInput);

  if (available.length > 0) {
    const thumbs = el("div", { class: "image-picker-thumbs" });
    for (const u of available.slice(0, 12)) {
      const isSelected = u === urlValue;
      thumbs.appendChild(el("div", {
        class: "image-picker-thumb" + (isSelected ? " is-selected" : ""),
        title: u,
        onClick: () => { writeBack(u); renderSchemaForm(); }
      }, [el("img", { src: displayImageUrl(u), alt: "" })]));
    }
    wrap.appendChild(thumbs);
    wrap.appendChild(el("div", { class: "image-picker-hint" },
      `${available.length} 张可选(商品图 + 文案库附图)。点击缩略图设为此位图片。`));
  } else {
    wrap.appendChild(el("div", { class: "image-picker-hint" },
      "无可用图片预览。请粘贴图片 URL,或先在美工视图上传。"));
  }
  return wrap;
}

// pattern: variation-theme — items has 1 meaningful enum-string key (typically "name")
// whose enum encodes multi-dimensional combos like "COLOR/SIZE", "NUMBER_OF_ITEMS/THEME".
// UX:
//   - Render checkbox per ATOMIC dimension (e.g. COLOR, SIZE, THEME, ...)
//   - User multi-selects; we reverse-look-up the enum value whose atom-set === selected set
//   - Amazon's enum ordering is non-deterministic ("COLOR/SIZE" exists, "SIZE/COLOR" doesn't),
//     so we compare SETS not strings
//   - Invalid combos (no matching enum) clear formData[path] and show a warning, instead of
//     writing a value Amazon will reject on submit
//   - Atom labels prefer schema.properties[atom.toLowerCase()].title (e.g. COLOR → "颜色"
//     from properties.color.title) to stay locale-consistent with the rest of the form
// ★ variation_theme 的枚举值只用「/」分隔维度,**下划线是属性名的一部分,绝不能拆**。
//   2026-07-30 实测缓存里 7439 个不同的枚举值:含空格 0 个、含小写 0 个、含连字符 0 个,
//   7242 个含下划线。只按 "/" 拆 → 702 个原子,全是 Amazon 真实属性名
//   (NUMBER_OF_ITEMS / SIZE_NAME / ITEM_PACKAGE_QUANTITY / MATERIAL_TYPE …)。
//
//   原来的实现有两条**互相矛盾**的分支:带 "/" 的保留下划线,不带 "/" 的按下划线炸开。
//   于是 NUMBER_OF_ITEMS 被拆成 NUMBER / OF / ITEMS 三个勾选框,而 NUMBER 恰好能在
//   schema 里找到同名属性 number,标签就显示成「Number」—— 运营勾了它,反查不到任何
//   枚举值,代码写下占位值 "NUMBER" 提交,Amazon 回
//   90244「We can't accept the NUMBER you entered for variation_theme」。
//   实测 NUMBER / OF / ITEMS 都**不是**合法枚举值,只有 NUMBER_OF_ITEMS 是。
//   同类受害的还有 SIZE_NAME→SIZE+NAME、ITEM_PACKAGE_QUANTITY→ITEM+PACKAGE+QUANTITY、
//   MATERIAL_TYPE→MATERIAL+TYPE，勾选框里还会凭空多出 NAME / OF / TYPE 这种碎片。
function variationThemeAtoms(value) {
  const raw = String(value || "").trim();
  if (!raw) return [];
  return raw.split("/").map((p) => p.trim().toUpperCase()).filter(Boolean);
}

function renderVariationTheme(schema, path, value) {
  const items = schema.items;
  const key = Object.keys(items.properties).find((k) => !META_OBJECT_KEYS.has(k));
  const sub = items.properties[key];
  const enumInfo = extractEnumInfoForVariationTheme(sub);
  const enums = (enumInfo.enums || []).filter((v) => typeof v === "string");

  // Collect atomic dimensions across all enum values, preserving first-seen order
  const atomsOrdered = [];
  const atomsSeen = new Set();
  for (const e of enums) {
    for (const atom of variationThemeAtoms(e)) {
      if (!atomsSeen.has(atom)) {
        atomsSeen.add(atom);
        atomsOrdered.push(atom);
      }
    }
  }

  // Parse current value into selected-atom set (so existing drafts re-check the right boxes)
  const currentItem = (Array.isArray(value) && value[0]) || {};
  const currentEnum = typeof currentItem[key] === "string" ? currentItem[key] : "";
  const initialSelected = new Set(variationThemeAtoms(currentEnum));

  // Atom → Chinese label via schema.properties[atom.toLowerCase()].title (works because
  // every variation atom is itself a top-level property: COLOR↔color, SIZE↔size, etc.).
  const allProps = state.schemaData?.schema?.properties || {};
  const labelOf = (atom) => {
    const lower = atom.toLowerCase();
    return allProps[lower]?.title || prettify(lower);
  };

  // Reverse lookup: given a set of atoms, find the enum whose split-into-atoms equals it
  const findMatchingEnum = (selectedSet) => {
    if (selectedSet.size === 0) return null;
    for (const e of enums) {
      const parts = variationThemeAtoms(e);
      if (parts.length !== selectedSet.size) continue;
      let ok = true;
      for (const p of parts) { if (!selectedSet.has(p)) { ok = false; break; } }
      if (ok) return e;
    }
    return null;
  };

  const wrap = el("div", { class: "vt-wrap" });
  const grid = el("div", { class: "vt-grid" });
  const hint = el("div", { class: "vt-hint" });

  const updateHint = (selectedSet, matched) => {
    if (selectedSet.size === 0) {
      hint.textContent = "勾选要变体的维度(可多选)。例如:颜色 + 尺码。不做变体可全部留空。";
      hint.className = "vt-hint";
      return;
    }
    if (matched) {
      hint.textContent = `✓ 已识别变体主题: ${matched}`;
      hint.className = "vt-hint vt-hint-ok";
    } else {
      const guess = [...selectedSet].join(" + ");
      hint.textContent = `✗ 组合「${guess}」不在 Amazon 支持的变体主题内,提交会被拒。请调整勾选。`;
      hint.className = "vt-hint vt-hint-warn";
    }
  };

  const writeBack = (selectedSet, matched) => {
    if (selectedSet.size === 0) {
      setValueAtPath(state.formData, path, undefined);
    } else if (matched) {
      setValueAtPath(state.formData, path, [{ name: matched }]);
    } else {
      // Invalid combo: write a placeholder string so the form re-render restores the user's
      // checkbox state (initialSelected parses it back). The placeholder isn't in the enum
      // so it won't satisfy any allOf condition; submit-time validation_preview will reject
      // it and surface the error. Better than silently losing the selection on re-render.
      setValueAtPath(state.formData, path, [{ name: [...selectedSet].join("/") }]);
    }
    onFieldChange(path);
  };

  const checkboxes = [];
  for (const atom of atomsOrdered) {
    const checked = initialSelected.has(atom);
    const lbl = el("label", { class: "vt-chip" + (checked ? " is-active" : "") });
    const cb = el("input", {
      type: "checkbox",
      value: atom,
      checked,
      onChange: () => {
        const selected = new Set(checkboxes.filter((c) => c.checked).map((c) => c.value));
        const matched = findMatchingEnum(selected);
        for (const c of checkboxes) {
          c.parentElement.classList.toggle("is-active", c.checked);
        }
        updateHint(selected, matched);
        writeBack(selected, matched);
        // Re-render so renderVariationChildrenPanel picks up the new selection
        // immediately (it captures initialSelected once at render time, so
        // toggling a checkbox doesn't update the dim-value input area until
        // the form re-renders). Without this, operator has to switch tabs and
        // back before the children panel reflects their checkbox change.
        renderSchemaForm();
      }
    });
    checkboxes.push(cb);
    lbl.appendChild(cb);
    lbl.appendChild(el("span", { class: "vt-chip-label" }, labelOf(atom)));
    grid.appendChild(lbl);
  }

  wrap.appendChild(grid);
  wrap.appendChild(hint);
  // Initial hint state reflects what's already in formData
  updateHint(initialSelected, currentEnum && enums.includes(currentEnum) ? currentEnum : null);

  // Variation children panel — appears below the dimension checkboxes only when
  // the operator has actually picked dimensions. Lets them type per-dimension
  // values (Rot/Green/Blue, S/M/L), see the cartesian-product expansion as a
  // grid, and edit each child SKU's differential fields (sku/price/qty/image).
  // ★ 把「主题合不合法」传下去。否则子 SKU 面板会照常亮绿色的「✓ 笛卡尔积 = N 个子 SKU」,
  //   运营看到绿勾就以为没问题、直接提交 —— 这正是 90244 那次的现场:主题校验的 ✗ 在
  //   上面一屏,视线落在下面的绿勾上。
  wrap.appendChild(renderVariationChildrenPanel(
    initialSelected, atomsOrdered, labelOf,
    Boolean(findMatchingEnum(initialSelected))));
  return wrap;
}

// ===========================================================================
// Variation children panel: dimension-value input + cartesian grid + per-row
// editor. Cooperates with the parent SKU's formData (which holds the shared
// fields like title/description/bullets/price-template/images). On submit
// the workshop POSTs:
//   1. PUT parent SKU  (parentage_level=parent + variation_theme=COLOR/SIZE,
//      auto-injected by formDataToAttributes; uses existing pipeline)
//   2. PUT each child  (parentage_level=child + child_parent_sku_relationship,
//      copies shared fields + writes per-row color/size + per-row price/qty)
// State persists in state.variationChildren — see batchSubmitVariationChildren.
// ===========================================================================
function currentVariationParentSku() {
  const submitSku = sellerSkuForSubmit();
  if (submitSku) return submitSku;
  const explicit = String(state.variationParentSku || "").trim();
  return explicit || "PARENT";
}

function hasActiveVariationTheme() {
  const vt = state.formData?.variation_theme;
  const item = Array.isArray(vt) ? vt[0] : vt;
  const name = item && typeof item === "object" ? item.name : item;
  const vtSchema = state.schemaData?.schema?.properties?.variation_theme?.items?.properties?.name;
  const validEnums = extractEnumInfoForVariationTheme(vtSchema || {}).enums || [];
  return Boolean(name && validEnums.includes(name));
}

function submitSkuForCurrentFlow() {
  return hasActiveVariationTheme() ? currentVariationParentSku() : sellerSkuForSubmit();
}

function syncAutoChildSkus(oldParentSku, newParentSku, atoms) {
  if (!state.variationChildren || !oldParentSku || !newParentSku || oldParentSku === newParentSku) return;
  for (const child of Object.values(state.variationChildren)) {
    const dims = child?.dims || {};
    const suffix = atoms.map((a) => slugifyDimValue(dims[a])).join("-");
    if (!suffix) continue;
    if (!child.sellerSku || child.sellerSku === `${oldParentSku}-${suffix}`) {
      child.sellerSku = `${newParentSku}-${suffix}`;
    }
  }
}

function renderVariationChildrenPanel(initialSelected, atomsOrdered, labelOf, themeValid = true) {
  const wrap = el("div", { class: "vc-panel" });
  // Only show when at least one dimension is selected
  if (!initialSelected || initialSelected.size === 0) {
    wrap.appendChild(el("div", { class: "vc-empty" },
      "勾选上方维度后,可在此输入维度值并批量生成子 SKU。"));
    return wrap;
  }
  const selectedAtoms = atomsOrdered.filter((a) => initialSelected.has(a));

  // state.variationDimValues = { COLOR: ["Rot", "Green"], SIZE: ["S","M","L"] }
  if (!state.variationDimValues) state.variationDimValues = {};
  state.variationParentSku = currentVariationParentSku();

  wrap.appendChild(el("div", { class: "vc-section-title" }, "1. 父 SKU"));
  const parentSkuRow = el("div", { class: "vc-parent-row" }, [
    el("div", { class: "vc-dim-label" }, "父 SKU"),
    el("div", { class: "vc-parent-main" }, [
      el("div", {
        class: "vc-parent-input",
        text: currentVariationParentSku(),
        style: {
          minHeight: "32px",
          display: "inline-flex",
          alignItems: "center",
          padding: "6px 10px",
          border: "1px solid #d6dbe6",
          borderRadius: "8px",
          background: "#f8fafc",
          color: "#111827",
          fontSize: "13px"
        }
      }),
      el("div", { class: "vc-parent-hint" },
        "父 SKU 直接使用上方「提交到 Amazon 的 Seller SKU」；需要修改时只改上方提交 SKU，下方子 SKU 前缀会自动同步。")
    ])
  ]);
  wrap.appendChild(parentSkuRow);

  wrap.appendChild(el("div", { class: "vc-section-title" }, "2. 输入维度值"));

  for (const atom of selectedAtoms) {
    const row = el("div", { class: "vc-dim-row" });
    row.appendChild(el("div", { class: "vc-dim-label" }, labelOf(atom)));
    const chipsBox = el("div", { class: "vc-chips" });
    const values = state.variationDimValues[atom] || [];
    for (let i = 0; i < values.length; i++) {
      const v = values[i];
      chipsBox.appendChild(el("span", { class: "vc-chip" }, [
        v,
        el("button", {
          type: "button", class: "vc-chip-x", title: "删除",
          onClick: (e) => {
            e.preventDefault();
            state.variationDimValues[atom] = values.filter((x) => x !== v);
            regenChildren();
            renderSchemaForm();
          }
        }, "×")
      ]));
    }
    // 数字型变体维度(件数/包装数量类):值必须是正整数。2026-07-09 实证 CYY-curtain:
    // NUMBER_OF_ITEMS 维度被填成文本 "curtain" → 父体过了、子体 PUBLISH 才被 Amazon
    // 4000001 拒(预校验只跑父体,子体不经 preview),必须在输入口就拦死。
    const isNumericDim = /NUMBER_OF_ITEMS|ITEM_PACKAGE_QUANTITY|UNIT_COUNT|NUMBER_OF/i.test(atom);
    const input = el("input", {
      type: "text",
      class: "vc-add-input",
      placeholder: isNumericDim
        ? `+ 添加 ${labelOf(atom)}(必须是数字,如 1,2,4 · 回车确认)`
        : `+ 添加 ${labelOf(atom)}(回车确认,逗号一次性多个)`,
      onKeydown: (e) => {
        if (e.key !== "Enter" && e.key !== ",") return;
        e.preventDefault();
        const raw = input.value.trim().replace(/[,，]+$/, "");
        if (!raw) return;
        const parts = raw.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
        if (isNumericDim) {
          const bad = parts.filter((p) => !/^[1-9]\d{0,3}$/.test(p));
          if (bad.length > 0) {
            alert(`「${labelOf(atom)}」是数量类维度,值必须是正整数(如 1、2、4)。\n这些不合法:${bad.join("、")}\n\n(填错的话子 SKU 提交会被 Amazon 4000001 拒收)`);
            return;
          }
        }
        const existing = new Set(state.variationDimValues[atom] || []);
        for (const p of parts) existing.add(p);
        state.variationDimValues[atom] = [...existing];
        input.value = "";
        regenChildren();
        renderSchemaForm();
      }
    });
    chipsBox.appendChild(input);
    row.appendChild(chipsBox);
    wrap.appendChild(row);
  }

  // Build cartesian product preview
  const combos = cartesianOfDims(selectedAtoms, state.variationDimValues);
  if (combos.length === 0) {
    wrap.appendChild(el("div", { class: "vc-count-hint vc-count-hint-empty" }, [
      el("div", { style: { fontWeight: "600", marginBottom: "4px" } },
        "👆 在上方输入框里填维度值,回车确认"),
      el("div", { style: { fontSize: "11px", opacity: "0.85" } },
        `示例:在「${labelOf(selectedAtoms[0])}」框输入  Schwarz,Weiß,Blau  回车 → 自动生成 3 个子 SKU(可批量编辑 SKU/价格/库存/套图)`)
    ]));
  } else {
    const product = `${selectedAtoms.map((a) => `${labelOf(a)}(${(state.variationDimValues[a] || []).length})`).join(" × ")} = ${combos.length} 个子 SKU`;
    // ★ 主题不合法时绝不亮绿勾 —— 见 renderVariationTheme 里的说明
    wrap.appendChild(themeValid
      ? el("div", { class: "vc-count-hint" }, `✓ 笛卡尔积:${product}`)
      : el("div", { class: "vc-count-hint vc-count-hint-invalid" }, [
        el("div", { style: { fontWeight: "600", marginBottom: "4px" } },
          "✗ 上方勾的维度组合不是 Amazon 支持的变体主题,现在提交一定被拒(90244)"),
        el("div", { style: { fontSize: "11px", opacity: "0.9" } },
          `子 SKU 先按 ${product} 算着,但要先回到第 1 步把维度改成本类目支持的组合`)
      ]));
  }

  if (combos.length > 0) {
    wrap.appendChild(el("div", { class: "vc-section-title" }, "3. 编辑子 SKU 差异字段"));
    wrap.appendChild(renderVariationChildrenGrid(combos, selectedAtoms, labelOf));
  }
  return wrap;
}

function cartesianOfDims(atoms, valuesMap) {
  if (atoms.length === 0) return [];
  const lists = atoms.map((a) => valuesMap[a] || []);
  if (lists.some((l) => l.length === 0)) return [];
  // Recursive cartesian
  const out = [[]];
  for (let i = 0; i < lists.length; i++) {
    const next = [];
    for (const prefix of out) {
      for (const v of lists[i]) {
        next.push([...prefix, v]);
      }
    }
    out.splice(0, out.length, ...next);
  }
  return out.map((combo) => {
    const obj = {};
    atoms.forEach((a, i) => { obj[a] = combo[i]; });
    return obj;
  });
}

function renderVariationChildrenGrid(combos, atoms, labelOf) {
  if (!state.variationChildren) state.variationChildren = {};
  const keyOf = (combo) => atoms.map((a) => combo[a]).join("|");
  const parentSku = currentVariationParentSku();

  const table = el("table", { class: "vc-grid" });
  const thead = el("thead");
  const headRow = el("tr");
  for (const a of atoms) headRow.appendChild(el("th", {}, labelOf(a)));
  headRow.appendChild(el("th", {}, "子 SKU"));
  headRow.appendChild(el("th", {}, "价格"));
  headRow.appendChild(el("th", {}, "数量"));
  headRow.appendChild(el("th", { style: { minWidth: "180px" } }, "套图(主图+辅图,最多 9)"));
  thead.appendChild(headRow);
  table.appendChild(thead);

  const tbody = el("tbody");
  for (const combo of combos) {
    const k = keyOf(combo);
    if (!state.variationChildren[k]) {
      state.variationChildren[k] = {
        sellerSku: `${parentSku}-${atoms.map((a) => slugifyDimValue(combo[a])).join("-")}`,
        price: "",
        quantity: "",
        images: [],  // <- now array (was single imageUrl)
        dims: { ...combo }
      };
    } else {
      state.variationChildren[k].dims = { ...combo };
      // Migrate legacy single-imageUrl rows from before
      if (!Array.isArray(state.variationChildren[k].images)) {
        const legacy = state.variationChildren[k].imageUrl;
        state.variationChildren[k].images = legacy ? [legacy] : [];
        delete state.variationChildren[k].imageUrl;
      }
    }
    const child = state.variationChildren[k];
    const tr = el("tr");
    for (const a of atoms) tr.appendChild(el("td", { class: "vc-cell-readonly" }, combo[a]));
    tr.appendChild(el("td", {}, el("input", {
      type: "text", class: "vc-cell-input",
      value: child.sellerSku,
      onInput: (e) => { child.sellerSku = e.target.value; }
    })));
    tr.appendChild(el("td", {}, el("input", {
      type: "number", step: "0.01", min: "0", class: "vc-cell-input vc-cell-narrow",
      value: child.price === "" ? "" : String(child.price),
      onInput: (e) => { child.price = e.target.value === "" ? "" : Number(e.target.value); }
    })));
    tr.appendChild(el("td", {}, el("input", {
      type: "number", step: "1", min: "0", class: "vc-cell-input vc-cell-narrow",
      value: child.quantity === "" ? "" : String(child.quantity),
      onInput: (e) => { child.quantity = e.target.value === "" ? "" : Number(e.target.value); }
    })));
    tr.appendChild(el("td", {}, renderChildImagesCell(child, k)));
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);

  const container = el("div", { class: "vc-grid-wrap" });
  container.appendChild(table);
  container.appendChild(el("div", { class: "vc-grid-hint" },
    `共 ${combos.length} 个子 SKU。每行套图独立 = 主图 + 最多 8 张辅图(亚马逊 listing 标准 9 张图位)。点 "📷" 弹开管理面板,可拖图床 URL / 粘贴 / 从父 SKU 候选库选。`));
  return container;
}

// Per-child image cell: shows up to 3 mini-thumbs + count, click to open a
// full 9-slot gallery modal. Drag-drop / paste / click-from-candidates all
// supported in modal.
function renderChildImagesCell(child, childKey) {
  const wrap = el("div", { class: "vc-img-cell" });
  const previews = el("div", { class: "vc-img-previews" });
  const imgs = child.images || [];
  for (let i = 0; i < Math.min(3, imgs.length); i++) {
    previews.appendChild(el("img", {
      class: "vc-img-mini",
      src: displayImageUrl(imgs[i]),
      title: i === 0 ? "主图" : `辅图 ${i}`
    }));
  }
  if (imgs.length > 3) {
    previews.appendChild(el("span", { class: "vc-img-more" }, `+${imgs.length - 3}`));
  }
  if (imgs.length === 0) {
    previews.appendChild(el("span", { class: "vc-img-empty" }, "(无)"));
  }
  wrap.appendChild(previews);
  wrap.appendChild(el("button", {
    type: "button", class: "vc-img-edit-btn",
    onClick: (e) => { e.preventDefault(); openChildImagesModal(childKey); }
  }, `📷 ${imgs.length}/9 管理`));
  return wrap;
}

// 点击放大查看单张图(2026-07-03):运营建链接传图后想核对图片有没有问题。
// 自带轻量灯箱(z-index 高于套图弹窗),点遮罩/图/×/Esc 都可关闭。
function openImageLightbox(url) {
  const src = displayImageUrl(url);
  if (!src) return;
  const ov = el("div", {});
  Object.assign(ov.style, {
    position: "fixed", inset: "0", background: "rgba(0,0,0,.82)", zIndex: "100000",
    display: "flex", alignItems: "center", justifyContent: "center", cursor: "zoom-out", padding: "24px",
  });
  const img = el("img", { src, alt: "" });
  Object.assign(img.style, {
    maxWidth: "92vw", maxHeight: "92vh", objectFit: "contain",
    boxShadow: "0 8px 40px rgba(0,0,0,.5)", borderRadius: "6px", background: "#fff",
  });
  const close = el("button", { type: "button", title: "关闭 (Esc)" }, "×");
  Object.assign(close.style, {
    position: "absolute", top: "16px", right: "24px", fontSize: "30px", lineHeight: "1",
    color: "#fff", background: "transparent", border: "none", cursor: "pointer",
  });
  const done = () => { ov.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") done(); };
  ov.addEventListener("click", done);
  close.addEventListener("click", (e) => { e.stopPropagation(); done(); });
  document.addEventListener("keydown", onKey);
  ov.appendChild(img);
  ov.appendChild(close);
  document.body.appendChild(ov);
}

// 缩略图角落的放大按钮:stopPropagation 避免触发容器的拖拽/添加逻辑。
function _imageZoomButton(url) {
  const btn = el("button", { type: "button", title: "点击放大查看" }, "🔍");
  Object.assign(btn.style, {
    position: "absolute", top: "2px", left: "2px", zIndex: "3", width: "20px", height: "20px",
    padding: "0", lineHeight: "18px", fontSize: "11px", borderRadius: "4px", cursor: "zoom-in",
    border: "none", background: "rgba(0,0,0,.55)", color: "#fff",
  });
  btn.addEventListener("click", (e) => { e.stopPropagation(); openImageLightbox(url); });
  return btn;
}

// Modal for editing a single child SKU's 9-slot image gallery.
// Reuses the same drag-drop semantics as the parent SKU's image gallery panel.
function openChildImagesModal(childKey) {
  const child = state.variationChildren?.[childKey];
  if (!child) return;
  const dimsLabel = Object.entries(child.dims || {}).map(([k, v]) => `${k}=${v}`).join(", ");

  const overlay = el("div", { class: "vc-img-modal-overlay" });
  const modal = el("div", { class: "vc-img-modal" });
  modal.appendChild(el("div", { class: "vc-img-modal-head" }, [
    el("div", {}, [
      el("strong", {}, `子 SKU 套图`),
      el("div", { class: "vc-img-modal-sub" }, `${child.sellerSku} · ${dimsLabel}`)
    ]),
    el("button", {
      type: "button", class: "vc-img-modal-close",
      onClick: () => overlay.remove()
    }, "×")
  ]));
  modal.appendChild(renderChildImageGallery(child, () => {
    // Re-paint outer grid (mini thumbs + count) when modal mutates
    renderSchemaForm();
  }));
  overlay.appendChild(modal);
  overlay.addEventListener("click", (e) => { if (e.target === overlay) overlay.remove(); });
  document.body.appendChild(overlay);
}

// 9-slot gallery panel scoped to one child SKU's images[] array.
// Cribs structure from renderImageGallery but works on `child.images` instead
// of state.formData.main_product_image_locator + other_*_1..8.
function renderChildImageGallery(child, onChanged) {
  if (!Array.isArray(child.images)) child.images = [];
  // skuSearchResults: array of { sku, productName, images: [url,...] } — populated
  // when operator types into the "搜索 SKU 取图" input below the parent candidates.
  // Held in closure so search results persist while the modal is open.
  let skuSearchResults = [];
  let skuSearchLoading = false;
  const wrap = el("div", { class: "img-gallery vc-img-gallery" });

  const repaint = () => {
    wrap.innerHTML = "";
    const slots = child.images.slice();
    while (slots.length < 9) slots.push("");

    const slotsBar = el("div", { class: "img-gallery-slots" });
    for (let i = 0; i < 9; i++) {
      const url = slots[i];
      const slot = el("div", {
        class: "img-slot" + (url ? "" : " is-empty") + (i === 0 ? " is-main" : ""),
        draggable: !!url,
        onDragstart: (e) => {
          if (!url) { e.preventDefault(); return; }
          e.dataTransfer.setData("text/x-slot-index", String(i));
          e.dataTransfer.effectAllowed = "move";
        },
        onDragover: (e) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; },
        onDrop: (e) => {
          e.preventDefault();
          const fromSlot = e.dataTransfer.getData("text/x-slot-index");
          const fromUrl = e.dataTransfer.getData("text/x-img-url");
          const next = slots.slice();
          if (fromSlot !== "") {
            const fi = Number(fromSlot);
            if (fi !== i) {
              const tmp = next[i]; next[i] = next[fi]; next[fi] = tmp;
              child.images = next.filter(Boolean);
              repaint(); onChanged && onChanged();
            }
          } else if (fromUrl) {
            next[i] = fromUrl;
            child.images = next.filter(Boolean);
            repaint(); onChanged && onChanged();
          }
        }
      });
      slot.appendChild(el("div", { class: "img-slot-label" }, i === 0 ? "主图" : String(i)));
      if (url) {
        slot.appendChild(el("img", { src: displayImageUrl(url), alt: "" }));
        slot.appendChild(_imageZoomButton(url));
        slot.appendChild(el("button", {
          class: "img-slot-clear", type: "button", title: "删除并自动前移",
          onClick: (e) => {
            e.stopPropagation();
            const next = slots.slice();
            next.splice(i, 1); next.push("");
            child.images = next.filter(Boolean);
            repaint(); onChanged && onChanged();
          }
        }, "×"));
      } else {
        slot.appendChild(el("div", { class: "img-slot-plus" }, "+"));
      }
      slotsBar.appendChild(slot);
    }
    wrap.appendChild(slotsBar);

    // Candidate pool = parent's available product images, minus what's already in this child's slots
    const used = new Set(child.images);
    const candidates = availableProductImages().filter((u) => !used.has(u));
    const candWrap = el("div", { class: "img-gallery-candidates" });
    candWrap.appendChild(el("div", { class: "img-cand-title" },
      `从父 SKU 候选图库选 (${candidates.length})`));
    const candList = el("div", { class: "img-cand-list" });
    for (const url of candidates) {
      const candNode = el("div", {
        class: "img-cand",
        draggable: true,
        title: "拖到上方槽位 / 点击填到首个空槽(🔍 放大查看)",
        onDragstart: (e) => {
          e.dataTransfer.setData("text/x-img-url", url);
          e.dataTransfer.effectAllowed = "copy";
        },
        onClick: () => {
          if (child.images.length >= 9) {
            toast("9 个槽位已满,先删除一张", "warning"); return;
          }
          child.images.push(url);
          repaint(); onChanged && onChanged();
        }
      }, [el("img", { src: displayImageUrl(url), alt: "" })]);
      candNode.style.position = "relative";
      candNode.appendChild(_imageZoomButton(url));
      candList.appendChild(candNode);
    }
    if (candidates.length === 0) {
      candList.appendChild(el("div", { class: "img-cand-empty" }, "候选已全用完"));
    }
    candWrap.appendChild(candList);

    // ---- SKU 搜索取图 ----
    // Operator can type any SKU (or partial product-name keyword) → backend returns
    // up to 5 matches → each match expands to its mainImages/contentImages so the
    // operator can drag/click into a slot without having to upload them again.
    const skuSearchInput = el("input", {
      type: "text", class: "field-input",
      placeholder: "搜索 SKU 取图(如 PHN26G0036 或 黑色购物袋)",
      onKeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); skuSearchBtn.click(); } }
    });
    const skuSearchBtn = el("button", {
      class: "btn-secondary", type: "button",
      onClick: async () => {
        const q = skuSearchInput.value.trim();
        if (!q) { skuSearchResults = []; repaint(); return; }
        if (skuSearchLoading) return;
        skuSearchLoading = true;
        repaint();
        try {
          const list = await api("GET", `/products?search=${encodeURIComponent(q)}&limit=5`);
          const products = list.products || list.items || list.data || [];
          // Fetch images per matched SKU in parallel; ignore failures so one bad SKU
          // doesn't blank the whole result panel.
          const matched = await Promise.all(products.slice(0, 5).map(async (p) => {
            const sku = p.sku || p.SKU || p.product_sku;
            if (!sku) return null;
            try {
              const detail = await api("GET", `/product-detail?sku=${encodeURIComponent(sku)}`);
              return {
                sku,
                productName: p.productName || p.product_name || detail?.sources?.mysql?.data?.productName || sku,
                images: Array.isArray(detail.images) ? detail.images.filter(Boolean) : []
              };
            } catch { return null; }
          }));
          skuSearchResults = matched.filter((m) => m && m.images.length > 0);
          if (skuSearchResults.length === 0) toast(`没有找到 "${q}" 的可用图片`, "warning");
        } catch (err) {
          toast("SKU 搜索失败: " + err.message, "error");
          skuSearchResults = [];
        } finally {
          skuSearchLoading = false;
          repaint();
        }
      }
    }, skuSearchLoading ? "搜索中..." : "搜索");
    candWrap.appendChild(el("div", { class: "img-sku-search" }, [skuSearchInput, skuSearchBtn]));

    // Render search results: per SKU show its name + thumbnails, each clickable
    // (adds to first empty slot) and draggable (drop onto a specific slot).
    if (skuSearchResults.length > 0) {
      const resultsWrap = el("div", { class: "img-sku-results" });
      for (const r of skuSearchResults) {
        const usedR = new Set(child.images);
        const remaining = r.images.filter((u) => !usedR.has(u));
        resultsWrap.appendChild(el("div", { class: "img-sku-result" }, [
          el("div", { class: "img-sku-result-title" }, `${r.sku} · ${r.productName} (${remaining.length} 张可加)`),
          el("div", { class: "img-cand-list" }, remaining.map((url) => {
            const node = el("div", {
              class: "img-cand",
              draggable: true,
              title: "拖到上方槽位 / 点击填到首个空槽(🔍 放大查看)",
              onDragstart: (e) => {
                e.dataTransfer.setData("text/x-img-url", url);
                e.dataTransfer.effectAllowed = "copy";
              },
              onClick: () => {
                if (child.images.length >= 9) { toast("9 个槽位已满,先删除一张", "warning"); return; }
                child.images.push(url);
                repaint(); onChanged && onChanged();
              }
            }, [el("img", { src: displayImageUrl(url), alt: "" })]);
            node.style.position = "relative";
            node.appendChild(_imageZoomButton(url));
            return node;
          }))
        ]));
      }
      candWrap.appendChild(resultsWrap);
    }

    const urlInput = el("input", {
      type: "url", class: "field-input",
      placeholder: "粘贴 / 拖入公网图 URL(图床)",
      onKeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); addBtn.click(); } },
      onDragover: (e) => { e.preventDefault(); },
      onDrop: (e) => {
        e.preventDefault();
        const u = e.dataTransfer.getData("text/uri-list") || e.dataTransfer.getData("text/plain") || "";
        if (u) urlInput.value = u.trim();
      }
    });
    const addBtn = el("button", {
      class: "btn-secondary", type: "button",
      onClick: () => {
        const u = urlInput.value.trim();
        if (!u) return;
        if (child.images.length >= 9) {
          toast("9 个槽位已满,先删除一张", "warning"); return;
        }
        child.images.push(u);
        urlInput.value = "";
        repaint(); onChanged && onChanged();
      }
    }, "添加");
    const localUpload = buildLocalUploadControl(
      () => child.images.slice(),
      (next) => { child.images = next.filter(Boolean); repaint(); onChanged && onChanged(); },
      9,
    );
    candWrap.appendChild(el("div", { class: "img-url-add" }, [urlInput, addBtn, localUpload]));

    wrap.appendChild(candWrap);
  };

  repaint();
  return wrap;
}

function slugifyDimValue(v) {
  return String(v || "")
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")  // strip accents (Größe → Grosse)
    .replace(/\s+/g, "")
    .replace(/[^A-Za-z0-9-]/g, "")
    .slice(0, 16) || "X";
}

// Trigger after dim values change: any existing state.variationChildren keys
// that no longer correspond to a valid combo get cleaned out, so we don't
// submit stale rows when the operator removes a chip.
function regenChildren() {
  if (!state.variationChildren) return;
  const dims = state.variationDimValues || {};
  const atoms = Object.keys(dims).filter((a) => (dims[a] || []).length > 0);
  if (atoms.length === 0) { state.variationChildren = {}; return; }
  const combos = cartesianOfDims(atoms, dims);
  const validKeys = new Set(combos.map((c) => atoms.map((a) => c[a]).join("|")));
  for (const k of Object.keys(state.variationChildren)) {
    if (!validKeys.has(k)) delete state.variationChildren[k];
  }
}

// pattern: single-field — items has exactly one meaningful key (non-meta).
// Render the sub-field's input directly (no #1 wrapper, no array container).
function renderSingleField(schema, path, value) {
  const items = schema.items;
  const props = items.properties;
  const key = Object.keys(props).find((k) => !META_OBJECT_KEYS.has(k));
  if (!key) return null;
  const subSchema = props[key];
  const item = (Array.isArray(value) && value[0]) || {};
  const subValue = item[key];
  // Pass the deeper path so onInput writes to formData[path][0][key];
  // formDataToAttributes will auto-inject marketplace_id/language_tag at serialization.
  return renderInputForSchema(subSchema, `${path}[0].${key}`, subValue, subSchema.examples);
}

// Pattern → renderer dispatch (NO field-name hardcoding)
function renderByPattern(pattern, schema, path, value) {
  switch (pattern) {
    case "image-locator": return renderImageLocatorPattern(schema, path, value);
    case "unit-count": return renderUnitCount(schema, path, value);
    case "price-simple": return renderPriceSimple(schema, path, value);
    case "price-nested": return renderPriceNested(schema, path, value);
    case "fulfillment": return renderFulfillment(schema, path, value);
    case "dimensions": return renderDimensions(schema, path, value);
    case "measurement": return renderMeasurement(schema, path, value);
    case "variation-theme": return renderVariationTheme(schema, path, value);
    case "single-field": return renderSingleField(schema, path, value);
  }
  return null;
}

function isImageLocatorField(path) {
  const base = path.split(".").pop().split("[")[0];
  return /image_locator$|^main_product_image_locator$|^other_product_image_locator_\d+$|^swatch_product_image_locator$/.test(base);
}

// 只取美工出图(2026-07-24 运营定「其他图片默认不入列」):自动占槽只用这一来源;
// 商品图/文案库附图仍进候选图库供手动点选。
function artworkOnlyImages() {
  const out = [];
  const det = Array.isArray(state.currentDetail?.artworkImages) ? state.currentDetail.artworkImages : [];
  for (const u of det) {
    if (isImageBedUrl(u)) out.push(String(u).trim());
  }
  return [...new Set(out)];
}

function availableProductImages() {
  const imgs = new Set();
  const addImage = (url) => {
    if (isImageBedUrl(url)) imgs.add(url.trim());
  };
  const fs = state.currentFeishu?.data || {};
  const detailArtworkImages = Array.isArray(state.currentDetail?.artworkImages) ? state.currentDetail.artworkImages : [];
  // Listing submission should prefer artwork/content images. Factory/product
  // source images are useful fallbacks, but some legacy hosts time out when
  // Amazon fetches them server-side.
  if (detailArtworkImages.length) {
    for (const u of detailArtworkImages) addImage(u);
  } else if (Array.isArray(fs.contentImages)) {
    for (const img of fs.contentImages) {
      if (typeof img === "string") addImage(img);
      else if (img?.url) addImage(img.url);
    }
  }
  if (Array.isArray(fs.mainImages)) {
    for (const img of fs.mainImages) {
      if (typeof img === "string") addImage(img);
      else if (img?.url) addImage(img.url);
    }
  }
  addImage(fs.imageLink);
  if (state.currentDetail?.images) {
    for (const u of state.currentDetail.images) addImage(u);
  }
  const mysql = state.currentProduct || {};
  addImage(mysql.imageUrl);
  // 线上编辑模式(2026-07-02):把 listing 现有图(反填基线里的 9 个 image locator)
  // 也放进候选库 —— 该 SKU 常不在本地库(候选为 0),误删槽位后还能从候选拖回。
  const liveBase = state.liveEdit && state.liveEdit.base;
  if (liveBase) {
    for (const name of IMAGE_SLOT_NAMES) {
      const v = liveBase[name];
      const u = Array.isArray(v) && v[0]?.media_location ? String(v[0].media_location).trim() : "";
      if (u) imgs.add(u);
    }
  }
  return [...imgs];
}

function renderImagePicker(schema, path, currentValue) {
  // Value normalization (image field can be array-of-string, or just a string)
  let url = currentValue;
  if (Array.isArray(url)) url = url[0];
  if (typeof url === "object" && url !== null) url = url.value || url.media_location || url.url || "";
  const available = availableProductImages();

  const wrap = el("div", { class: "image-picker" });

  // Preview of current pick
  if (url) {
    wrap.appendChild(el("div", { class: "image-picker-preview" }, [
      el("img", { src: displayImageUrl(url), alt: "" }),
      el("button", {
        class: "image-picker-clear", type: "button", title: "清除",
        onClick: () => { setValueAtPath(state.formData, path, ""); renderSchemaForm(); }
      }, "×")
    ]));
  }

  // URL input fallback (paste / type)
  const urlInput = el("input", {
    type: "url",
    class: "field-input",
    placeholder: "粘贴图片 URL,或从下方缩略图选择",
    onInput: (e) => setValueAtPath(state.formData, path, e.target.value),
    onChange: () => onFieldChange(path)
  });
  if (url) urlInput.value = url;
  wrap.appendChild(urlInput);

  // Thumbnails from available product images
  if (available.length > 0) {
    const thumbs = el("div", { class: "image-picker-thumbs" });
    for (const u of available.slice(0, 12)) {
      const isSelected = u === url;
      thumbs.appendChild(el("div", {
        class: "image-picker-thumb" + (isSelected ? " is-selected" : ""),
        title: u,
        onClick: () => {
          setValueAtPath(state.formData, path, u);
          renderSchemaForm();
        }
      }, [
        el("img", { src: displayImageUrl(u), alt: "" })
      ]));
    }
    wrap.appendChild(thumbs);
    wrap.appendChild(el("div", { class: "image-picker-hint" },
      `${available.length} 张可选(商品图 + 文案库附图)。点击缩略图设为此位图片。`));
  } else {
    wrap.appendChild(el("div", { class: "image-picker-hint" },
      "无可用图片预览。请粘贴图片 URL,或先在美工视图上传。"));
  }
  return wrap;
}

function browseNodeDisplayLabel(enumInfo, nodeId, candidate) {
  const id = String(nodeId || "");
  if (candidate?.id && String(candidate.id) === id) {
    return `${browseNodeLeafDisplay(candidate)} (${id})`;
  }
  if (enumInfo?.names && enumInfo?.enums) {
    const idx = enumInfo.enums.indexOf(id);
    const name = idx >= 0 ? enumInfo.names[idx] : "";
    if (name && name !== id) return `${name} (${id})`;
  }
  return id;
}

function renderBrowseNodePicker(schema, path, currentValue) {
  const valueSchema = schema.items?.properties?.value || {};
  const enumInfo = extractEnumInfo(valueSchema);
  const enumOptions = (enumInfo.enums || []).map(String);
  const candidate = competitorBrowseNodeCandidate();
  const raw = unwrapAmazonAttribute(currentValue);
  const current = Array.isArray(raw) ? String(raw[0] || "") : String(raw || "");
  const canUseCandidate = candidate?.id && (enumOptions.length === 0 || enumOptions.includes(String(candidate.id)));

  const options = [];
  const addOption = (value, label, source) => {
    if (!value || options.some((item) => item.value === String(value))) return;
    options.push({ value: String(value), label, source });
  };
  if (canUseCandidate) {
    addOption(candidate.id, `最内层类目 · ${browseNodeLeafDisplay(candidate)}`, "competitor");
  }
  if (current) {
    addOption(current, browseNodeDisplayLabel(enumInfo, current, candidate), "current");
  }
  for (const id of enumOptions) {
    addOption(id, browseNodeDisplayLabel(enumInfo, id, candidate), "schema");
  }

  const wrap = el("div", { class: "browse-node-picker" });
  if (options.length > 0) {
    const select = el("select", {
      class: "field-input browse-node-select",
      onChange: (e) => {
        const v = e.target.value;
        const picked = options.find((item) => item.value === v);
        if (v) setValueAtPath(state.formData, path, v);
        else setValueAtPath(state.formData, path, "");
        onFieldChange(path);
        if (v && picked?.source === "competitor") {
          recordFieldSource(path, "competitor", picked.label || "竞品类目");
        }
      },
      onFocus: () => { state.activeField = path; renderSuggestionPanel(); }
    }, [
      el("option", { value: "" }, "请选择浏览节点..."),
      ...options.map((item) => {
        const opt = el("option", { value: item.value }, item.label);
        if (item.value === current) opt.selected = true;
        return opt;
      })
    ]);
    wrap.appendChild(select);
  }

  // Some Amazon PT schemas (notably very specific pet subtypes) expose
  // recommended_browse_nodes as free text even though Seller Central shows a
  // selector. Keep a manual fallback, but make the competitor/catalog option
  // one-click selectable above so the operator does not have to type the ID.
  if (enumOptions.length === 0) {
    const input = el("input", {
      class: "field-input browse-node-manual",
      type: "text",
      placeholder: candidate?.id ? `Browse node ${candidate.id}` : "输入 browse node ID",
      value: current,
      onInput: (e) => setValueAtPath(state.formData, path, e.target.value.trim()),
      onChange: () => onFieldChange(path),
      onFocus: () => { state.activeField = path; renderSuggestionPanel(); }
    });
    wrap.appendChild(input);
  }

  const hintParts = [];
  if (candidate?.id) {
    hintParts.push(`最内层类目: ${browseNodeLeafDisplay(candidate)}`);
    hintParts.push(`完整路径: ${browseNodeFullPathDisplay(candidate)}`);
  }
  if (enumOptions.length > 0) hintParts.push(`${enumOptions.length} 个 Amazon schema 可选节点`);
  else hintParts.push("当前 Product Type 未返回完整节点枚举，已提供最内层类目快捷选择");
  wrap.appendChild(el("div", { class: "browse-node-hint" }, hintParts.join(" · ")));
  return wrap;
}

function renderInputForSchema(schema, path, currentValue, examples) {
  // Pattern-based renderers (structural detection — works for every PT/marketplace)
  // Only at top-level field path (no nested dots/brackets) since these renderers manage
  // the entire array-of-object value themselves.
  if (!path.includes(".") && !path.includes("[")) {
    const pattern = detectFieldPattern(schema, path);
    if (pattern) {
      const result = renderByPattern(pattern, schema, path, currentValue);
      if (result) return result;
    }
  }
  // Special: image_locator fields → thumbnail picker (naming convention, not structural)
  if (isImageLocatorField(path)) {
    return renderImagePicker(schema, path, currentValue);
  }
  // Amazon attribute pattern: array of {value, marketplace_id, language_tag} → flatten to simple input(s)
  if (isAmazonAttributeArray(schema)) {
    return renderAmazonAttribute(schema, path, currentValue);
  }

  // enum: 2 options → radio buttons (yes/no, true/false, parent/child).
  //       3+ options → dropdown. Reads enum + enumNames from either schema.enum or schema.anyOf.
  const enumInfo = extractEnumInfo(schema);
  if (enumInfo.enums && enumInfo.enums.length > 0) {
    return renderEnumChoice(schema, path, currentValue, enumInfo);
  }

  // boolean
  if (schema.type === "boolean") {
    const check = el("input", {
      type: "checkbox",
      class: "field-input field-input-checkbox",
      onChange: (e) => { setValueAtPath(state.formData, path, e.target.checked); onFieldChange(path); }
    });
    if (currentValue === true) check.checked = true;
    return check;
  }

  // array
  if (schema.type === "array") {
    return renderArrayField(schema, path, Array.isArray(currentValue) ? currentValue : []);
  }

  // object
  if (schema.type === "object" && schema.properties) {
    return renderObjectField(schema, path, currentValue && typeof currentValue === "object" ? currentValue : {});
  }

  // string / number / integer / fallback
  // textarea 判定(2026-07-03 扩):描述类 schema 常只有 maxUtf8ByteLength(20000 字节)没有
  // maxLength → 以前落到单行 input 看不全;商品亮点(125 字符)一行也放不下。按属性补认。
  const topAttrForTag = topLevelAttrFromPath(path);
  const copyLimit = /^(?:bullet_point|product_description)(?:\[\d+\]|\.\d+)?(?:\.value)?$/.test(path)
    ? creationCopyCharLimit(topAttrForTag) : 0;
  const byteMax = Number(schema.maxUtf8ByteLength) || 0;
  const tag = schema.format === "long-text" || schema.maxLength >= 500 || byteMax >= 500
    || copyLimit || topAttrForTag === "product_description" || isHighlightsSchemaAttr(topAttrForTag)
    ? "textarea" : "input";
  const isNumber = schema.type === "number" || schema.type === "integer";
  // 标题 item_name:Amazon 2026 起标题硬限 75 字符 —— 把有效 maxLength 压到 75,
  // input 的 maxlength 和实时字符计数都据此(第 76 个字打不进去)。其它字段照旧。
  const isItemNameAttr = topLevelAttrFromPath(path) === "item_name";
  const titleMaxLength = itemNameMaxLengthForFormData();
  const effMaxLength = isItemNameAttr
    ? Math.min(titleMaxLength, Number(schema.maxLength) || titleMaxLength)
    : schema.maxLength;
  const placeholder = (Array.isArray(examples) && examples.length > 0)
    ? `示例:${typeof examples[0] === "string" ? examples[0] : JSON.stringify(examples[0])}`
    : "";
  const input = el(tag, {
    class: "field-input",
    type: isNumber ? "number" : (schema.format === "uri" ? "url" : "text"),
    placeholder,
    // 文案保留完整输入，超限由运营改写；maxlength 会在粘贴时静默吞掉句尾。
    maxlength: copyLimit ? undefined : (effMaxLength || undefined),
    "data-copy-field-path": copyLimit ? path : undefined,
    min: schema.minimum,
    max: schema.maximum,
    step: schema.type === "integer" ? "1" : (isNumber ? "any" : undefined),
    onInput: (e) => {
      const raw = e.target.value;
      const v = isNumber ? (raw === "" ? "" : Number(raw)) : raw;
      setValueAtPath(state.formData, path, v);
    },
    onChange: () => onFieldChange(path),
    onFocus: () => { state.activeField = path; renderSuggestionPanel(); }
  });
  if (tag === "textarea") {
    // Auto-size by maxLength: more rows for description-class fields
    const ml = Math.max(Number(schema.maxLength) || 0, byteMax) || 500;
    input.rows = ml >= 1500 ? 10 : ml >= 800 ? 7 : ml >= 500 ? 5 : 3;
    input.style.width = "100%";
    input.style.resize = "vertical";
    input.style.fontFamily = "inherit";
    input.style.lineHeight = "1.5";
    // 内容自动撑高(封顶 520px,超出滚动;运营仍可手动拖 resize)
    const autoGrow = () => {
      input.style.height = "auto";
      input.style.height = `${Math.min(input.scrollHeight + 2, 520)}px`;
    };
    input.addEventListener("input", autoGrow);
    setTimeout(autoGrow, 0);
  }
  // product_description: render-time defensive scrub — any prior leaked
  // "Product Description📝 ..." prefix gets cleaned right before display, AND
  // the cleaned value is written back to formData so submit / preview both
  // use it. This is the last line of defense against legacy dirty drafts,
  // AI cache misses, and any other code path that bypassed setIfEmpty.
  const isDescField = path === "product_description" || /\.product_description/.test(path);
  if (isDescField && typeof currentValue === "string") {
    const cleaned = normalizeDescriptionForEditor(currentValue);
    if (cleaned !== currentValue) {
      currentValue = cleaned;
      setValueAtPath(state.formData, path, cleaned);
    }
  }
  if (isItemNameAttr && typeof currentValue === "string" && effMaxLength && currentValue.length > effMaxLength) {
    const trimmed = currentValue.slice(0, effMaxLength).trimEnd();
    currentValue = trimmed;
    setValueAtPath(state.formData, path, trimmed);
  }
  if (currentValue !== undefined && currentValue !== null) input.value = scalarFormValue(currentValue);
  // 实时字符/字节计数:带 maxLength(字符)或 maxUtf8ByteLength(字节)约束的文本字段,
  // 输入时即时显示用量,不必等第 4 步校验才发现超限。
  // generic_keyword 特殊:schema 是 500 字符/2000 字节,但 Amazon 搜索索引硬限 ~250 字节
  // (超出部分被静默忽略),与业务 lint BR_KEYWORDS_OVERSIZE 同口径按 250 字节显示;
  // 字节算法 new Blob().size 与 lint 同源,避免两套口径。
  let charCounter = null;
  const copyHint = copyLimit ? el("div", { class: "field-desc copy-integrity-hint", role: "status" }) : null;
  if (!isNumber) {
    const topAttr = topLevelAttrFromPath(path);
    const charLimit = copyLimit || Number(effMaxLength) || 0;
    const byteLimit = topAttr === "generic_keyword"
      ? 250
      : (Number(schema.maxUtf8ByteLength) || 0);
    if (charLimit || byteLimit) {
      charCounter = el("div", { class: "field-desc char-count" });
      if (topAttr === "generic_keyword") {
        charCounter.title = "提交时会自动追加 inch/cm 尺寸关键词,建议留约 30 字节余量";
      }
      const showCharCount = topAttr !== "generic_keyword";
      const updateCharCounter = () => {
        const v = input.value || "";
        const chars = copyLimit ? Array.from(creationCopySubmitText(v, topAttr, defaultLanguageTag())).length : v.length;
        const bytes = byteLimit ? new Blob([v]).size : 0;
        const parts = [];
        if (showCharCount && charLimit) parts.push(`${chars}/${charLimit} 字符${copyLimit && topAttr === "product_description" ? "（含格式标签）" : ""}`);
        if (byteLimit) parts.push(`${bytes}/${byteLimit} 字节`);
        charCounter.textContent = parts.join(" · ");
        const over = (showCharCount && charLimit && chars > charLimit) || (byteLimit && bytes > byteLimit);
        charCounter.classList.toggle("over-limit", over);
        const copyProblems = copyLimit ? creationCopyTextIssues(v, topAttr, null, defaultLanguageTag()) : [];
        input.classList.toggle("has-error", over || copyProblems.length > 0);
        if (copyHint) {
          copyHint.textContent = copyProblems.length
            ? copyProblems.map((issue) => issue.message).join(" ")
            : "请核对并编辑文案，保持句子完整；系统不会自动截短。";
          copyHint.classList.toggle("has-error", copyProblems.length > 0);
        }
      };
      input.addEventListener("input", updateCharCounter);
      updateCharCounter();
    }
  }
  if (isDescField) {
    const wrap = el("div", { class: "desc-with-preview" });
    // Manual escape-hatch button — if auto-strip somehow misses a prefix
    // (browser cache, legacy draft, etc.), one click cleans textarea + formData.
    const toolbar = el("div", { class: "desc-toolbar" });
    toolbar.appendChild(el("button", {
      type: "button", class: "desc-tool-btn",
      title: "去掉 'Product Description / 📝 Produktmerkmale / 【...】 等装饰前缀",
      onClick: (e) => {
        e.preventDefault();
        const raw = input.value || "";
        const cleaned = stripDescriptionArtifactsFrontend(raw);
        if (cleaned === raw) {
          toast("✓ 已经是干净的(无前缀可去)", "info");
          return;
        }
        input.value = cleaned;
        setValueAtPath(state.formData, path, cleaned);
        input.dispatchEvent(new Event("input", { bubbles: true }));
        toast(`已清理:${raw.length - cleaned.length} 字符的装饰前缀已去掉`, "success");
        // Re-paint preview if open
        const preview = wrap.querySelector(".desc-preview-body");
        if (preview && preview.style.display !== "none") {
          preview.innerHTML = formatProductDescriptionForAmazon(cleaned, defaultLanguageTag()) || '<p style="color:#999">(空)</p>';
        }
      }
    }, "🧹 一键清理前缀"));
    // 一键分段(2026-06-10):文案库旧管线丢段落换行,长描述挤成"文字墙"。
    // 按句子分组插入空行,真正写回 formData —— 提交给 Amazon 的就是分好段的文本。
    toolbar.appendChild(el("button", {
      type: "button", class: "desc-tool-btn",
      title: "无换行的长描述按句子自动分成 2-3 句一段(已有空行的文本不动)",
      onClick: (e) => {
        e.preventDefault();
        const raw = input.value || "";
        const paragraphed = autoParagraphDescription(raw);
        if (paragraphed === raw) {
          toast(/\n\s*\n/.test(raw) ? "✓ 已有分段,无需处理" : "文本太短,无需分段", "info");
          return;
        }
        input.value = paragraphed;
        setValueAtPath(state.formData, path, paragraphed);
        input.dispatchEvent(new Event("input", { bubbles: true }));
        toast(`已分段:拆成 ${paragraphed.split(/\n\s*\n/).length} 个段落`, "success");
        const preview = wrap.querySelector(".desc-preview-body");
        if (preview && preview.style.display !== "none") {
          preview.innerHTML = formatProductDescriptionForAmazon(paragraphed, defaultLanguageTag()) || '<p style="color:#999">(空)</p>';
        }
      }
    }, "📐 一键分段"));
    // 选中格式工具(2026-07-03):加粗 <b> / 光标处分行。只放开亚马逊详情页能显示的
    // 最小集(<b> 与换行);预览与提交同走一条格式化管线,所见即所得。
    const applyDescEdit = (next, selStart, selEnd) => {
      input.value = next;
      setValueAtPath(state.formData, path, next);
      input.focus();
      input.setSelectionRange(selStart, selEnd);
      // 程序化 setSelectionRange 不触发 select 事件 → 手动同步选区快照,
      // 否则紧接着的第二次点击(如取消加粗)会拿到旧选区
      selSnap = { start: selStart, end: selEnd };
      // 触发字符计数 / 自动增高 / 预览联动(与手打输入同一条通知链)
      input.dispatchEvent(new Event("input", { bubbles: true }));
    };
    // 选区跟踪:格式工具栏标准做法 —— 在 textarea 的每次交互(选择/键盘/鼠标/失焦)
    // 持续记录选区;点按钮时(焦点已转移到按钮)用「离开输入框那一刻」的真实选区,
    // 避免部分浏览器/输入法环境把选区塌掉导致按钮"没反应"。快照随交互实时刷新,
    // 不会把过期区间套到新光标上。
    let selSnap = null;
    const trackSelection = () => {
      selSnap = { start: input.selectionStart, end: input.selectionEnd };
    };
    ["select", "keyup", "mouseup", "focus", "click", "blur"].forEach((ev) => {
      input.addEventListener(ev, trackSelection);
    });
    const currentSelection = () => {
      if (document.activeElement === input) return [input.selectionStart, input.selectionEnd];
      if (selSnap && selSnap.end <= (input.value || "").length) return [selSnap.start, selSnap.end];
      return [input.selectionStart, input.selectionEnd];
    };
    toolbar.appendChild(el("button", {
      type: "button", class: "desc-tool-btn",
      title: "选中一段文字后点击:包上 <b> 加粗(亚马逊详情页支持);对已加粗的选区再点一次取消",
      onClick: (e) => {
        e.preventDefault();
        const [start, end] = currentSelection();
        if (start === end) { toast("先在描述框里选中要加粗的文字,再点这个按钮", "warning"); input.focus(); return; }
        const v = input.value;
        const sel = v.slice(start, end);
        const mInner = sel.match(/^<b>([\s\S]*)<\/b>$/i);
        const wrappedOutside = v.slice(Math.max(0, start - 3), start).toLowerCase() === "<b>"
          && v.slice(end, end + 4).toLowerCase() === "</b>";
        if (mInner) {
          applyDescEdit(v.slice(0, start) + mInner[1] + v.slice(end), start, start + mInner[1].length);
        } else if (wrappedOutside) {
          applyDescEdit(v.slice(0, start - 3) + sel + v.slice(end + 4), start - 3, start - 3 + sel.length);
        } else {
          applyDescEdit(`${v.slice(0, start)}<b>${sel}</b>${v.slice(end)}`, start, end + 7);
        }
      }
    }, "𝐁 加粗所选"));
    toolbar.appendChild(el("button", {
      type: "button", class: "desc-tool-btn",
      title: "在光标处另起一行;连按两次(空一行)= 分段,亚马逊详情页按段落显示",
      onClick: (e) => {
        e.preventDefault();
        const [start, end] = currentSelection();
        const v = input.value;
        applyDescEdit(`${v.slice(0, start)}\n${v.slice(end)}`, start + 1, start + 1);
      }
    }, "↵ 光标处分行"));
    wrap.appendChild(toolbar);
    wrap.appendChild(input);
    if (charCounter) wrap.appendChild(charCounter);
    if (copyHint) wrap.appendChild(copyHint);
    wrap.appendChild(buildDescriptionPreview(() => {
      const v = (Array.isArray(state.formData.product_description) && state.formData.product_description[0]?.value)
        || state.formData.product_description
        || (typeof input.value === "string" ? input.value : "");
      return typeof v === "string" ? stripDescriptionArtifactsFrontend(v) : v;
    }));
    return wrap;
  }
  // 调用方都是 appendChild 或 querySelector("input, select, textarea") 取控件,包一层 div 兼容
  // (isDescField 分支返回 wrap div 是现成先例)。
  // 注意:必须带 flex/width 撑开属性 —— 五点(bullet_point)等数组行是 flex 布局,
  // 裸 div 会缩成内容宽,输入框变窄(2026-06-10 实测回归,已修)。
  return charCounter
    ? el("div", { style: { flex: "1 1 auto", minWidth: "0", width: "100%" } }, [input, charCounter, copyHint])
    : input;
}

// Amazon Product Description supports a tiny HTML whitelist on the detail page.
// Strip everything else, then live-render below the textarea so the operator
// sees the actual Amazon frontend layout before submit.
const AMAZON_DESC_ALLOWED_TAGS = new Set([
  "p", "br", "b", "i", "u", "strong", "em",
  "ul", "ol", "li",
  "h4", "h5", "h6"
]);
function sanitizeDescriptionHtml(html) {
  if (!html) return "";
  // Quick path: if it's plain text (no tags), wrap each line as a paragraph
  if (!/<[a-z]/i.test(html)) {
    return html.split(/\r?\n/).map((line) => line.trim() ? `<p>${escapeHtmlText(line)}</p>` : "<br>").join("");
  }
  // Tag-level scrub: keep only whitelisted tags. Drop all attributes (style/class/etc.)
  // — Amazon's frontend filter is conservative.
  return html.replace(/<\/?([a-zA-Z0-9]+)(\s+[^>]*)?>/g, (match, tag) => {
    const t = tag.toLowerCase();
    if (!AMAZON_DESC_ALLOWED_TAGS.has(t)) return "";
    return match.startsWith("</") ? `</${t}>` : `<${t}>`;
  });
}
function escapeHtmlText(s) {
  return String(s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[c]
  ));
}

// 整体转义后放行内联白名单(<b>/<strong>/<i>/<em>/<u>/<br>)—— 运营在描述里手工加的
// 加粗/换行标签保留,其余一律当纯文本。带属性的标签(如 <b class=x>)不放行。
function escapeKeepInlineTags(s) {
  return escapeHtmlText(s)
    .replace(/&lt;(\/?)(b|strong|i|em|u)&gt;/gi, "<$1$2>")
    .replace(/&lt;br\s*\/?&gt;/gi, "<br>");
}

function buildDescriptionPreview(getText) {
  const wrap = el("div", { class: "desc-preview-block" });
  let isOpen = localStorage.getItem("listing.descPreview") === "1";
  const toggle = el("button", {
    type: "button",
    class: "desc-preview-toggle",
    onClick: (e) => {
      e.preventDefault();
      isOpen = !isOpen;
      localStorage.setItem("listing.descPreview", isOpen ? "1" : "0");
      paint();
    }
  });
  const body = el("div", { class: "desc-preview-body" });
  wrap.appendChild(toggle);
  wrap.appendChild(body);
  const paint = () => {
    toggle.textContent = isOpen ? "👁 收起亚马逊前端预览" : "👁 预览亚马逊前端显示效果";
    body.style.display = isOpen ? "block" : "none";
    if (isOpen) {
      const raw = getText();
      const html = formatProductDescriptionForAmazon(String(raw || ""), defaultLanguageTag());
      body.innerHTML = html || '<p style="color:#999">(空)</p>';
    }
  };
  paint();
  // Re-paint when the underlying textarea fires input — small delay debounces typing
  let t = null;
  wrap.addEventListener("input", () => {
    if (!isOpen) return;
    clearTimeout(t);
    t = setTimeout(paint, 200);
  });
  return wrap;
}

function renderArrayField(schema, path, items) {
  const wrap = el("div", { class: "array-container" });
  const itemSchema = schema.items || {};
  const minItems = schema.minItems || 0;
  const maxItems = schema.maxItems || 999;
  const itemsTitle = schema.title || prettify(path);

  // For complex array-of-object fields (apparel_size, item_package_dimensions etc.) auto-expand
  // at least one placeholder so the user sees the sub-fields immediately (Amazon UI style).
  // Writing to a sub-field through setValueAtPath will auto-create the array entry in formData.
  const isComplexObject = itemSchema.type === "object" && itemSchema.properties;
  const minDisplay = isComplexObject ? Math.max(minItems, 1) : minItems;
  const displayCount = Math.max(items.length, minDisplay);
  const showItemHeader = maxItems > 1 || displayCount > 1;

  for (let idx = 0; idx < displayCount; idx++) {
    const item = items[idx];
    const isPlaceholder = item === undefined;
    const itemWrap = el("div", { class: "array-item" });

    if (showItemHeader) {
      itemWrap.appendChild(el("div", { class: "array-item-header" }, [
        `#${idx + 1}`,
        (!isPlaceholder && idx >= minItems)
          ? el("button", {
              class: "array-item-remove", type: "button",
              onClick: () => {
                const arr = getValueAtPath(state.formData, path) || [];
                arr.splice(idx, 1);
                setValueAtPath(state.formData, path, arr);
                renderSchemaForm();
              }
            }, "×")
          : null
      ]));
    }
    const control = renderInputForSchema(itemSchema, `${path}[${idx}]`, item, itemSchema.examples);
    itemWrap.appendChild(isDomNode(control) ? control : renderUnsupportedFieldNotice(itemSchema, `${path}[${idx}]`));
    wrap.appendChild(itemWrap);
  }

  if (displayCount < maxItems) {
    wrap.appendChild(el("button", {
      class: "array-add-btn", type: "button",
      onClick: () => {
        const arr = getValueAtPath(state.formData, path) || [];
        arr.push(defaultValueForSchema(itemSchema));
        setValueAtPath(state.formData, path, arr);
        renderSchemaForm();
      }
    }, `+ 添加 ${itemsTitle}`));
  }
  return wrap;
}

function renderObjectField(schema, path, value) {
  const wrap = el("div", { class: "object-container" });
  const requiredSet = new Set(schema.required || []);
  const parentAttr = topLevelAttrFromPath(path);
  const forbiddenKeys = forbiddenConditionalItemKeys(state.schemaData?.schema, parentAttr, value);
  for (const [key, subSchema] of Object.entries(schema.properties || {})) {
    if (META_OBJECT_KEYS.has(key)) continue;
    // Respect Amazon's `hidden: true` extension — these are sub-fields Seller Central UI hides
    // (e.g. list_price.currency, purchasable_offer.audience, child_relationship_type).
    // Skip them from the user-facing form. formDataToAttributes still serializes any value
    // pre-populated by setIfEmpty, so hidden fields with sensible defaults still get submitted.
    if (subSchema && subSchema.hidden === true) continue;
    if (forbiddenKeys.has(key)) {
      if (value && typeof value === "object") delete value[key];
      continue;
    }
    const subPath = `${path}.${key}`;
    wrap.appendChild(renderFieldSafe({
      name: key,
      schema: subSchema,
      meta: {},
      required: requiredSet.has(key),
      title: subSchema.title || prettify(key),
      description: subSchema.description || "",
      examples: subSchema.examples || []
    }, subPath));
  }
  return wrap;
}

function defaultValueForSchema(schema) {
  if (!schema) return "";
  if (schema.type === "array") return [];
  if (schema.type === "object") return {};
  if (schema.type === "boolean") return false;
  if (schema.type === "number" || schema.type === "integer") return "";
  return "";
}

function getEnumLabel(schema, value) {
  if (schema.enumNames && schema.enumNames.length === schema.enum.length) {
    const idx = schema.enum.indexOf(value);
    return idx >= 0 ? `${schema.enumNames[idx]} (${value})` : value;
  }
  return value;
}

function isAiCapable(name) {
  return ["item_name", "product_description", "bullet_point", "generic_keyword", "brand", "model_name", "color", "material"].includes(name);
}

function getValueAtPath(obj, path) {
  if (!path) return undefined;
  const parts = parsePath(path);
  let cur = obj;
  for (const p of parts) {
    if (cur === null || cur === undefined) return undefined;
    cur = cur[p];
  }
  return cur;
}

function setValueAtPath(obj, path, value) {
  value = normalizeValueForFieldPath(path, value);
  const parts = parsePath(path);
  let cur = obj;
  for (let i = 0; i < parts.length - 1; i++) {
    const p = parts[i];
    if (cur[p] === undefined || cur[p] === null) {
      const next = parts[i + 1];
      cur[p] = typeof next === "number" ? [] : {};
    }
    cur = cur[p];
  }
  cur[parts[parts.length - 1]] = value;
}

function parsePath(path) {
  const out = [];
  for (const seg of path.split(".")) {
    const m = seg.match(/^([^[]+)(\[(\d+)\])?$/);
    if (!m) { out.push(seg); continue; }
    out.push(m[1]);
    if (m[3] !== undefined) out.push(Number(m[3]));
  }
  return out;
}

function hasValue(v) {
  if (v === null || v === undefined) return false;
  if (typeof v === "string") return v.trim() !== "";
  if (Array.isArray(v)) return v.length > 0 && v.some(hasValue);
  if (typeof v === "object") {
    if ("value" in v) return hasValue(v.value);
    if ("media_location" in v) return hasValue(v.media_location);
    if ("quantity" in v) return hasValue(v.quantity);
    const structuralKeys = new Set([
      "marketplace_id", "language_tag", "currency", "unit"
    ]);
    return Object.entries(v).some(([key, val]) => !structuralKeys.has(key) && hasValue(val));
  }
  return true;
}

function isRequiredFieldSatisfied(fieldName) {
  if (fieldName === "externally_assigned_product_identifier" && canUseGtinExemptionForCurrentFlow()) {
    return true;
  }
  return hasValue(state.formData[fieldName]);
}

function topLevelAttrFromPath(path) {
  return String(path || "").split(/[.[\]]/).find(Boolean) || "";
}

function cloneForFieldSource(value) {
  if (value === undefined) return undefined;
  try {
    return JSON.parse(JSON.stringify(value));
  } catch {
    return value;
  }
}

function stableValueString(value) {
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function recordFieldSource(path, source, label) {
  const attr = topLevelAttrFromPath(path);
  if (!attr) return;
  if (!state.fieldSources) state.fieldSources = {};
  const current = getValueAtPath(state.formData, attr);
  if (!hasValue(current)) {
    delete state.fieldSources[attr];
    return;
  }
  state.fieldSources[attr] = {
    source,
    label: label || source,
    value: cloneForFieldSource(current)
  };
}

function clearFieldSourceForPath(path) {
  const attr = topLevelAttrFromPath(path);
  if (!attr || !state.fieldSources) return false;
  if (!state.fieldSources[attr]) return false;
  delete state.fieldSources[attr];
  return true;
}

function reconcileFieldSourcesWithFormData() {
  if (!state.fieldSources) return;
  for (const attr of Object.keys(state.fieldSources)) {
    const current = getValueAtPath(state.formData, attr);
    if (!hasValue(current)) {
      delete state.fieldSources[attr];
    } else {
      state.fieldSources[attr].value = cloneForFieldSource(current);
    }
  }
}

function fieldSourceForPath(path) {
  const attr = topLevelAttrFromPath(path);
  const meta = attr && state.fieldSources ? state.fieldSources[attr] : null;
  if (!meta) return null;
  const current = getValueAtPath(state.formData, attr);
  if (!hasValue(current)) return null;
  return stableValueString(current) === stableValueString(meta.value) ? meta : null;
}

function setValueAtPathFromSource(path, value, source, label) {
  setValueAtPath(state.formData, path, value);
  recordFieldSource(path, source, label);
}

function renderFieldSourceChip(meta) {
  if (!meta) return null;
  const preview = structuredValueText(meta.value);
  const isCompetitor = meta.source === "competitor";
  const text = isCompetitor ? "来源于竞品" : `来源:${meta.label || meta.source}`;
  const title = `${meta.label || text}${preview ? `\n当前值:${preview}` : ""}\n运营可修改`;
  return el("span", {
    class: "field-source-chip" + (isCompetitor ? " is-competitor" : ""),
    title
  }, text);
}

function clearFieldIssuesForPath(path) {
  const attr = topLevelAttrFromPath(path);
  if (!attr || !state.fieldIssues) return false;
  let changed = false;
  for (const key of Object.keys(state.fieldIssues)) {
    if (
      key === path ||
      key === attr ||
      key.startsWith(attr + ".") ||
      key.startsWith(attr + "[")
    ) {
      delete state.fieldIssues[key];
      changed = true;
    }
  }
  return changed;
}

// 同事 2026-05 新增 — 按 Amazon issue code(如 8560)整批清空 fieldIssues。
// 用于"切到关联现有 ASIN"后,把"无 GTIN 新建 ASIN"路径相关的 8560 标记一次性抹掉。
function clearFieldIssuesByCode(code) {
  if (!state.fieldIssues) return false;
  let changed = false;
  for (const key of Object.keys(state.fieldIssues)) {
    const next = (state.fieldIssues[key] || []).filter((issue) => String(issue.code || "") !== String(code));
    if (next.length !== state.fieldIssues[key].length) changed = true;
    if (next.length > 0) state.fieldIssues[key] = next;
    else delete state.fieldIssues[key];
  }
  return changed;
}

// 把"从现有商品复制" 链接 UI 切到对应状态(待选 / 已关联 X ASIN),同时刷新 tooltip。
function updateCopyFromExistingLink() {
  const link = $("copyFromExistingLink");
  if (!link) return;
  const activeAsin = normalizeAsinCandidate(state.copyExistingAsin);
  const candidateAsin = activeAsin || referenceAsinForCurrentSku();
  link.classList.toggle("is-active", Boolean(activeAsin));
  link.innerHTML = activeAsin
    ? `<span>✓</span><span>已关联现有 ASIN ${activeAsin}</span>`
    : `<span>📋</span><span>从现有商品复制${candidateAsin ? ` (${candidateAsin})` : ""}</span>`;
  link.title = candidateAsin
    ? `点击后提交会带 merchant_suggested_asin=${candidateAsin},用于关联/复制现有 ASIN`
    : "文案库竞品 ASIN 或竞品参考里没有可用 ASIN";
}

// 真正实现"从现有 ASIN 复制" — 设置 state.copyExistingAsin,写 merchant_suggested_asin 到 formData,
// 清旧 issue,触发表单重渲,提示用户重新预校验。同事 2026-05 把它从 toast 占位换成真实现。
function useExistingAsinForListing(candidate) {
  const asin = normalizeAsinCandidate(candidate) || referenceAsinForCurrentSku();
  if (!asin) {
    toast("没有找到可用竞品 ASIN。请先在左侧“竞品参考”粘贴 Amazon 链接或 ASIN 并抓取。", "warning");
    const input = $("competitorInput");
    if (input) input.focus();
    return false;
  }
  if (!state.schemaData?.schema?.properties?.merchant_suggested_asin) {
    toast("当前 Product Type schema 未开放 merchant_suggested_asin，不能走现有 ASIN 关联。", "warning");
    return false;
  }
  state.copyExistingAsin = asin;
  state.formData.merchant_suggested_asin = asin;
  clearFieldIssuesForPath("merchant_suggested_asin");
  clearFieldIssuesForPath("externally_assigned_product_identifier");
  clearFieldIssuesByCode("8560");
  updateCopyFromExistingLink();
  if (state.schemaData) renderSchemaForm();
  const panel = $("validateResult");
  if (panel) {
    panel.innerHTML = "";
    panel.appendChild(el("div", { class: "stage-empty" },
      `已关联现有 ASIN ${asin}。请重新预校验，系统会按“复制/关联现有商品”提交，不再按“无编码新建 ASIN”处理。`));
  }
  toast(`已使用现有 ASIN ${asin}，请重新预校验`, "success");
  return true;
}

// ============================================================
// 草稿(2026-08-07 运营提的):退回上一步再进来,填的东西不该没了
// ============================================================
// 为什么存浏览器本地而不是后端:运营是在**还没提交**的状态来回切,这时服务端
// 没有这条 listing 的任何归属;草稿里又都是价格、文案这类半成品,一落库就要跟着
// 权限、清理、多人互相覆盖一起考虑。本地存能立刻解掉「白填一遍」,不引入任何
// 服务端状态。代价是换电脑/换浏览器看不到 —— 已经写在提示文案里,不藏着。
//
// ★ 绝不自动回填:回到同一个 (店铺, SKU) 只弹一条提示,由运营点「恢复」才灌。
//   自动灌会盖掉刚从领星/AI 拉来的新数据,而且运营根本不知道被盖了
//   —— 这正是「禁止静默改写运营输入」那条要挡的事。
const DRAFT_PREFIX = "listing.draft.autosave.v2:";
const DRAFT_TTL_MS = 7 * 24 * 60 * 60 * 1000;   // 7 天没动就当废稿
const DRAFT_MAX_KEEP = 30;                       // 最多留 30 份,超了删最旧的
const DRAFT_MAX_BYTES = 512 * 1024;              // 单份上限,防把 localStorage 撑爆
let _draftTimer = null;
let _draftOfferedKey = "";   // 本次会话已经问过的,别来回切就反复弹

function draftIdentityKey(shopId, sku, marketplaceId, productType) {
  if (!shopId || !sku || !marketplaceId || !productType) return "";
  return JSON.stringify([shopId, sku, marketplaceId, productType].map(String));
}

function draftKeyFor(shopId, sku) {
  const identity = draftIdentityKey(shopId, sku, state.marketplaceId, state.productType);
  return identity ? `${DRAFT_PREFIX}${identity}` : "";
}

function draftMatchesCurrentContext(snap) {
  const identity = draftIdentityKey(state.currentShop?.id, state.currentSku, state.marketplaceId, state.productType);
  return Boolean(identity && snap?.v === 2 && identity ===
    draftIdentityKey(snap.shopId, snap.sku, snap.marketplaceId, snap.productType));
}

function currentDraftKey() {
  const shopId = state.currentShop?.id;
  const sku = state.currentSku;
  if (!shopId || !sku) return "";
  return draftKeyFor(shopId, sku);
}

// 存哪些:凡是「运营填过、而切步骤会被清掉」的 state 都得进来。
// 只存 formData 不够 —— productType 丢了,回来还得重选一遍类目。
function buildDraftSnapshot() {
  return {
    v: 2,
    savedAt: Date.now(),
    shopId: state.currentShop?.id || null,
    shopName: state.currentShop?.shopName || "",
    sku: state.currentSku || "",
    sellerSku: state.sellerSku || "",
    marketplaceId: state.marketplaceId || null,
    productType: state.productType || null,
    formData: state.formData || {},
    fieldSources: state.fieldSources || {},
    groupActive: state.groupActive || null,
    attrFilter: state.attrFilter || "required",
    copyExistingAsin: state.copyExistingAsin || "",
    variationParentSku: state.variationParentSku || "",
    variationDimValues: state.variationDimValues || {},
    variationChildren: state.variationChildren || {},
    gtinExemptionRequest: state.gtinExemptionRequest || null,
  };
}

// 有没有值得存的东西 —— 空表单别占位置
function draftHasContent(snap) {
  const fd = (snap && snap.formData) || {};
  for (const k of Object.keys(fd)) {
    const v = fd[k];
    if (v === null || v === undefined || v === "") continue;
    if (Array.isArray(v) && v.length === 0) continue;
    if (typeof v === "object" && Object.keys(v).length === 0) continue;
    return true;
  }
  return false;
}

function pruneDrafts() {
  const now = Date.now();
  const items = [];
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    if (!k || !k.startsWith(DRAFT_PREFIX)) continue;
    let at = 0;
    try { at = Number(JSON.parse(localStorage.getItem(k) || "{}").savedAt) || 0; } catch { at = 0; }
    items.push({ k, at });
  }
  const alive = [];
  for (const it of items) {
    if (!it.at || now - it.at > DRAFT_TTL_MS) localStorage.removeItem(it.k);
    else alive.push(it);
  }
  alive.sort((a, b) => b.at - a.at);
  for (const it of alive.slice(DRAFT_MAX_KEEP)) localStorage.removeItem(it.k);
}

function saveDraftNow() {
  const key = currentDraftKey();
  if (!key || state.schemaLoading) return;
  // 只在表单/校验步存 —— 前两步还没开始填,存了只是噪音
  if (state.stage !== "form" && state.stage !== "validate") return;
  if (state.liveEdit) return;            // 线上编辑是另一条路(改的是已存在的 listing),不掺和
  const snap = buildDraftSnapshot();
  if (!draftHasContent(snap)) return;
  let payload;
  try { payload = JSON.stringify(snap); } catch { return; }
  if (payload.length > DRAFT_MAX_BYTES) return;   // 超大多半是图片数组,不存,别吃光配额
  try {
    localStorage.setItem(key, payload);
  } catch {
    // 配额满 → 清一轮再试一次;再失败就安静放弃。
    // ★ 存草稿失败绝不能把填表流程打断 —— 它是锦上添花,不是主线。
    try { pruneDrafts(); localStorage.setItem(key, payload); } catch { return; }
  }
  flashDraftSavedChip();
}

function scheduleDraftSave() {
  if (_draftTimer) clearTimeout(_draftTimer);
  const key = currentDraftKey();
  const formData = state.formData;
  _draftTimer = setTimeout(() => {
    if (key === currentDraftKey() && formData === state.formData) saveDraftNow();
  }, 800);   // 防抖:连续打字别每敲一下写一次
}

function readDraft(shopId, sku) {
  const key = draftKeyFor(shopId, sku);
  if (!key) return null;
  let raw;
  try { raw = localStorage.getItem(key); } catch { return null; }
  if (!raw) return null;
  let d;
  try { d = JSON.parse(raw); } catch { localStorage.removeItem(key); return null; }
  if (!d || d.v !== 2 || !d.savedAt || draftIdentityKey(d.shopId, d.sku, d.marketplaceId, d.productType)
    !== draftIdentityKey(shopId, sku, state.marketplaceId, state.productType)) return null;
  if (Date.now() - d.savedAt > DRAFT_TTL_MS) { localStorage.removeItem(key); return null; }
  return d;
}

function clearDraft(shopId, sku) {
  try { localStorage.removeItem(draftKeyFor(shopId, sku)); } catch { /* 忽略 */ }
  const bar = $("draftBar");
  if (bar) { bar.hidden = true; bar.innerHTML = ""; }
}

function draftAgeText(savedAt) {
  const m = Math.max(0, Math.round((Date.now() - savedAt) / 60000));
  if (m < 1) return "刚刚";
  if (m < 60) return `${m} 分钟前`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h} 小时前`;
  return `${Math.round(h / 24)} 天前`;
}

function draftFilledCount(snap) {
  const fd = (snap && snap.formData) || {};
  return Object.keys(fd).filter((k) => {
    const v = fd[k];
    if (v === null || v === undefined || v === "") return false;
    if (Array.isArray(v)) return v.length > 0;
    return true;
  }).length;
}

function flashDraftSavedChip() {
  const chip = $("draftSavedChip");
  if (!chip) return;
  chip.textContent = "✓ 草稿已存";
  chip.classList.add("is-on");
  clearTimeout(chip._t);
  chip._t = setTimeout(() => chip.classList.remove("is-on"), 1600);
}

// 回到同一个 (店铺, SKU) 时提示有草稿。★ 只提示,不动数据。
function renderDraftBar(snap) {
  const bar = $("draftBar");
  if (!bar) return;
  bar.innerHTML = "";
  bar.hidden = false;
  let title = "";
  const t = snap.formData?.item_name;
  if (typeof t === "string") title = t;
  else if (Array.isArray(t) && t.length) title = String(t[0]?.value || t[0] || "");
  bar.appendChild(el("span", { class: "draft-bar-icon" }, "📝"));
  bar.appendChild(el("div", { class: "draft-bar-text" }, [
    el("span", {}, [
      "发现 ", el("b", {}, draftAgeText(snap.savedAt)), " 存的草稿,已填 ",
      el("b", {}, String(draftFilledCount(snap))), " 项",
      snap.productType ? `,类目 ${snap.productType}` : "",
    ]),
    el("span", { class: "draft-bar-sub" },
      title ? `标题:${title.slice(0, 70)}`
            : "草稿只存在这台电脑的浏览器里,换电脑/换浏览器看不到"),
  ]));
  const restore = el("button", { class: "is-primary", type: "button" }, "恢复草稿");
  const generation = state.schemaLoadGeneration;
  restore.addEventListener("click", () => {
    if (generation === state.schemaLoadGeneration) applyDraft(snap);
  });
  const drop = el("button", { type: "button" }, "丢弃");
  drop.addEventListener("click", () => {
    if (generation !== state.schemaLoadGeneration || state.schemaLoading || !draftMatchesCurrentContext(snap)) return;
    if (!confirm("丢弃这份草稿?丢了找不回来。")) return;
    clearDraft(snap.shopId, snap.sku);
    toast("草稿已丢弃", "success");
  });
  bar.appendChild(restore);
  bar.appendChild(drop);
}

// 把草稿灌回 state 并重画。只有运营点了「恢复」才会走到这里。
function applyDraft(snap) {
  if (state.schemaLoading || state.liveEdit || !draftMatchesCurrentContext(snap)) return false;
  state.formData = snap.formData || {};
  state.fieldSources = snap.fieldSources || {};
  state.copyExistingAsin = snap.copyExistingAsin || "";
  state.variationParentSku = snap.variationParentSku || "";
  state.variationDimValues = snap.variationDimValues || {};
  state.variationChildren = snap.variationChildren || {};
  state.gtinExemptionRequest = snap.gtinExemptionRequest || null;
  if (snap.attrFilter) state.attrFilter = snap.attrFilter;
  if (snap.groupActive) state.groupActive = snap.groupActive;
  if (snap.sellerSku && typeof setSellerSku === "function") {
    setSellerSku(snap.sellerSku, { resetParent: false });
  }
  const bar = $("draftBar");
  if (bar) { bar.hidden = true; bar.innerHTML = ""; }
  try {
    refreshConditionalRequired();
    renderSchemaForm();
    updateRequiredProgress();
  } catch (e) {
    console.error("[draft] 恢复后重绘失败", e);
  }
  toast(`已恢复 ${draftAgeText(snap.savedAt)} 的草稿(${draftFilledCount(snap)} 项)`, "success");
}

// 进到表单步时检查有没有草稿。同一个 key 一次会话只问一遍,免得来回切老弹。
function maybeOfferDraft() {
  const bar = $("draftBar");
  if (bar) { bar.hidden = true; bar.innerHTML = ""; }
  const key = currentDraftKey();
  if (!key || key === _draftOfferedKey || state.liveEdit || state.schemaLoading) return;
  const snap = readDraft(state.currentShop?.id, state.currentSku);
  if (!snap || !draftHasContent(snap)) return;
  // ★ 类目对不上就别劝恢复:换了 PT 字段集完全不同,灌进去全是脏值,
  //   而且会招来一堆「该属性不属于此类目」的 90000900。
  if (snap.productType && state.productType && snap.productType !== state.productType) return;
  _draftOfferedKey = key;
  renderDraftBar(snap);
}

function onFieldChange(path) {
  scheduleDraftSave();   // ★ 所有字段编辑都汇到这一个函数,草稿挂这一处就全覆盖了
  const clearedIssues = clearFieldIssuesForPath(path);
  const clearedSource = clearFieldSourceForPath(path);
  // Recompute conditional-required set (variation_theme changes may add/remove required fields)
  refreshConditionalRequired();
  // Lightweight repaint of progress and required badges
  updateRequiredProgress();
  if (clearedIssues) {
    const attr = topLevelAttrFromPath(path);
    const node = attr
      ? document.querySelector(`[data-field-path="${CSS.escape(attr)}"]`)
      : null;
    if (node) {
      node.querySelectorAll(".field-issues").forEach((item) => item.remove());
    }
  }
  if (clearedSource) {
    const attr = topLevelAttrFromPath(path);
    const node = attr
      ? document.querySelector(`[data-field-path="${CSS.escape(attr)}"]`)
      : null;
    if (node) node.querySelectorAll(".field-source-chip").forEach((item) => item.remove());
  }
  const attr = topLevelAttrFromPath(path);
  // 划线价不做联动、不做校验(2026-07-27 运营定):运营填多少就传多少。
  if (conditionalItemRulesForAttribute(state.schemaData?.schema, attr).length > 0) {
    renderSchemaForm();
  }
}

function updateRequiredProgress() {
  if (!state.schemaData?.schema) return;

  // Compute the unified Amazon-UI required set + how many are filled
  const prevFilter = state.attrFilter;
  let allGroups = [];
  try {
    state.attrFilter = "all";
    allGroups = computeGroupedFields(state.schemaData);
  } finally {
    state.attrFilter = prevFilter;
  }

  let cntReq = 0, cntRec = 0, cntAll = 0, filledReq = 0;
  for (const g of allGroups) {
    for (const f of g.fields) {
      cntAll++;
      const req = isRequiredField(f);
      if (req) {
        cntReq++;
        if (isRequiredFieldSatisfied(f.name)) filledReq++;
      }
      if (fieldMatchesFilter(f, "recommended")) cntRec++;
    }
  }

  // Progress bar + submit gate use the Amazon UI required set (25 for TIGHTS).
  // Also: build a list of which required fields are still empty so the bar can
  // hover-list them + click-jump to the first one.
  const missingFields = [];
  for (const g of allGroups) {
    for (const f of g.fields) {
      if (isRequiredField(f) && !isRequiredFieldSatisfied(f.name)) {
        missingFields.push({ name: f.name, title: f.title || f.name, groupName: g.name });
      }
    }
  }
  const progEl = $("formProgress");
  progEl.textContent = `必填 ${filledReq} / ${cntReq}`;
  progEl.classList.toggle("is-complete", cntReq > 0 && filledReq === cntReq);
  progEl.style.cursor = missingFields.length > 0 ? "pointer" : "default";
  progEl.title = missingFields.length === 0
    ? "✓ 必填全部完成"
    : `还差 ${missingFields.length} 个:\n• ${missingFields.slice(0, 10).map((m) => m.title).join("\n• ")}${missingFields.length > 10 ? `\n…还有 ${missingFields.length - 10} 个` : ""}\n\n点击跳转到第一个未填字段`;
  // Replace onclick (idempotent — assigning to onclick overwrites previous handler)
  progEl.onclick = missingFields.length > 0 ? () => {
    const first = missingFields[0];
    state.groupActive = first.groupName;
    renderSchemaForm();
    setTimeout(() => {
      const node = document.querySelector(`[data-field-path="${CSS.escape(first.name)}"]`);
      if (node) {
        node.scrollIntoView({ behavior: "smooth", block: "center" });
        const input = node.querySelector("input, select, textarea");
        if (input) input.focus();
      }
    }, 100);
  } : null;
  { const _sb = $("submitBtn"); if (_sb) _sb.disabled = !(cntReq > 0 && filledReq === cntReq); }

  // Radio counts
  const elReq = $("attrCountRequired"); if (elReq) elReq.textContent = cntReq ? `(${cntReq})` : "";
  const elRec = $("attrCountRecommended"); if (elRec) elRec.textContent = cntRec ? `(${cntRec})` : "";
  const elAll = $("attrCountAll"); if (elAll) elAll.textContent = cntAll ? `(${cntAll})` : "";

  // Refresh per-tab badges
  const groups = computeGroupedFields(state.schemaData);
  renderFormTabs(groups);
}

// ============================================================
// Suggestions panel
// ============================================================
function renderSuggestionPanel() {
  const panel = $("suggestionPanel");
  const content = $("suggestionContent");
  if (!state.activeField) { panel.hidden = true; return; }
  panel.hidden = false;
  content.innerHTML = "";
  const name = state.activeField.split(".")[0].replace(/\[\d+\]/g, "");
  // 端到端学习·字段层(2026-07-24):该类目上线样本里此字段的填充率 —— 让运营知道
  // 「线上的 listing 都在填什么」,schema 说非必填但大家都填的字段值得跟着填。
  const _fu = state.fieldUsage?.usage?.[name];
  const _fuTotal = state.fieldUsage?.sampleCount || 0;
  if (_fu && _fuTotal) {
    const _rate = Math.round((_fu.rate || 0) * 100);
    content.appendChild(el("p", { class: "suggestion-empty" },
      `📊 该类目上线样本中 ${_rate}% 填了此字段(${_fu.n}/${_fuTotal} 份)` +
      (_rate >= 70 ? " — 建议跟着填" : "")));
  }
  const list = state.suggestions[name] || [];
  if (list.length === 0) {
    content.appendChild(el("p", { class: "suggestion-empty" }, `没有 ${name} 的建议来源`));
    return;
  }
  const isBrandLike = name === "brand" || name === "manufacturer";
  for (const sg of list) {
    const fieldSchema = state.schemaData?.schema?.properties?.[name] || {};
    const valStr = Array.isArray(sg.value) ? sg.value.join(" / ") : String(sg.value);
    // 应用前先做可用性判定:值不在该字段的可选集合里时,按钮置灰 + 给出原因。
    // 之前是静默失败 —— 写进 formData 但下拉显示不出来,看起来像"点了没反应"。
    let applyValue = sg.value;
    let blockReason = "";
    if (isBrandLike) {
      const { options } = brandOptionsForFieldSchema(fieldSchema);
      const scalar = String(scalarFormValue(sg.value) || "").trim().toLowerCase();
      const hit = options.find((o) => String(o.value).trim().toLowerCase() === scalar);
      if (hit) applyValue = hit.value;
      else blockReason = "该品牌不在当前类目 Amazon 放行的品牌列表里(schema 枚举未含),应用也会被拒";
    } else if (!Array.isArray(sg.value)) {
      const enumInfo = valueEnumInfoForAmazonAttribute(fieldSchema);
      if (Array.isArray(enumInfo.enums) && enumInfo.enums.length > 0) {
        const canonical = findCanonicalEnumValue(String(scalarFormValue(sg.value) || ""), enumInfo.enums);
        if (canonical) applyValue = canonical;
        else blockReason = "该值不在此字段的可选枚举里,应用也会被拒";
      }
    }
    content.appendChild(el("div", { class: "suggestion-item" }, [
      el("span", { class: "src" }, sg.label || sg.source),
      el("span", { class: "val" }, valStr),
      el("button", {
        class: "apply", type: "button",
        title: blockReason,
        style: blockReason ? "opacity:.4;cursor:not-allowed" : "",
        onClick: () => {
          if (blockReason) { toast(blockReason, "warning", 4500); return; }
          const v = sg.source === "competitor" ? competitorSuggestionValueForSchema(fieldSchema, applyValue) : applyValue;
          if (sg.source === "competitor") {
            setValueAtPathFromSource(state.activeField, v, "competitor", sg.label || "竞品建议");
          } else {
            setValueAtPath(state.formData, state.activeField, v);
            clearFieldSourceForPath(state.activeField);
          }
          renderSchemaForm();
        }
      }, blockReason ? "不可用" : "应用")
    ]));
  }
}

// ============================================================
// AI generation per field
// ============================================================
async function aiGenerateField(attributeName, path) {
  const productInfo = {
    productName: state.currentProduct?.productName || state.currentProduct?.product_name || "",
    sku: state.currentSku || "",
    developer: state.currentProduct?.developer || state.currentProduct?.productDeveloper || state.currentProduct?.product_developer || "",
    brand: state.formData.brand || state.currentProduct?.brandName || state.currentProduct?.brand_name || "",
    category: state.currentProduct?.categoryName || state.currentProduct?.category_name || ""
  };
  const country = countryForCurrentShop();
  const fieldKey = mapAttributeToAiField(attributeName, path);
  toast(`AI 生成 ${attributeName}...`, "info", 1500);
  try {
    const result = await api("POST", "/ai-generate", {
      field: fieldKey,
      productInfo,
      country,
      competitor: state.competitor
    });
    const text = (result.text || "").trim();
    if (!text) { toast("AI 返回为空", "warning"); return; }
    if (attributeName === "bullet_point" && path === attributeName) {
      const arr = parseAiBulletLines(text);
      setValueAtPath(state.formData, path, arr);
    } else if (Array.isArray(getValueAtPath(state.formData, path))) {
      const arr = getValueAtPath(state.formData, path);
      // ★ 剥尾段/小标题只在这里做 —— 这条路进来的是 **AI 刚生成的原始输出**,
      //   不是运营写的东西。运营手打/粘贴的内容永远不许过这一层(见函数注释)。
      arr.push(attributeName === "product_description"
        ? normalizeDescriptionForEditor(stripDescriptionTailSections(text)) : text);
      setValueAtPath(state.formData, path, arr);
    } else {
      setValueAtPath(state.formData, path, attributeName === "product_description"
        ? normalizeDescriptionForEditor(stripDescriptionTailSections(text)) : text);
    }
    renderSchemaForm();
    toast(`AI 生成完成`, "success");
  } catch (error) {
    toast("AI 生成失败:" + error.message, "error");
  }
}

function mapAttributeToAiField(attributeName, path) {
  if (attributeName === "item_name") return "title";
  if (attributeName === "product_description") return "description";
  // ★ 必须是 "searchTerms",与后端 _ai_batch_prompt_field / prompt 表 / clean_search_terms
  // 同名。历史上这里写的是 "keywords",后端 prompt 表查不到就退回通用兜底提示词(没有
  // 250 字节上限、没有不许重词),后处理 clean_search_terms 也判不中 → 模型回的整段
  // markdown 被原样灌进搜索关键词框(PHS26Y012 实证 969 字节 / 上限 250)。
  if (attributeName === "generic_keyword") return "searchTerms";
  if (attributeName === "bullet_point") {
    const m = path.match(/\[(\d+)\]/);
    return path === attributeName ? "bullets" : `bullet${Number(m?.[1] || 0) + 1}`;
  }
  return attributeName;
}

function extractEnumOptions(schema) {
  return extractEnumInfo(schema).enums;
}

function extractEnumInfoRaw(schema) {
  if (!schema) return { enums: null, names: null };
  if (Array.isArray(schema.enum)) {
    return { enums: schema.enum, names: schema.enumNames || null };
  }
  if (Array.isArray(schema.anyOf)) {
    for (const sub of schema.anyOf) {
      if (Array.isArray(sub.enum)) {
        return { enums: sub.enum, names: sub.enumNames || null };
      }
    }
  }
  return { enums: null, names: null };
}

function extractEnumInfoForVariationTheme(schema) {
  const live = extractEnumInfo(schema);
  if (live.enums && live.enums.length > 0) return live;
  // HOMEACCESSORY and a few Amazon PTs mark every variation_theme enum as
  // enumDeprecated while Seller Central still exposes the variant flow. For
  // this one field, falling back to raw enum is better than rendering no
  // variant options at all. Other fields keep the normal deprecated filtering.
  return extractEnumInfoRaw(schema);
}

// Walks both schema.enum/enumNames and schema.anyOf[i].enum/enumNames so the rest of the
// renderer doesn't have to care whether the schema author put the enum directly or wrapped
// it in anyOf (Amazon's schemas use both).
// Also filters out values listed in $lifecycle.enumDeprecated — per Amazon official docs:
//   "Avoid using enumDeprecated values for new listings. They will be removed in the future."
function extractEnumInfo(schema) {
  if (!schema) return { enums: null, names: null };
  let enums = null, names = null;
  const deprecated = new Set(schema.$lifecycle?.enumDeprecated || []);
  if (Array.isArray(schema.enum)) {
    enums = schema.enum;
    names = schema.enumNames || null;
  } else if (Array.isArray(schema.anyOf)) {
    for (const sub of schema.anyOf) {
      if (Array.isArray(sub.enum)) {
        enums = sub.enum;
        names = sub.enumNames || null;
        for (const dep of (sub.$lifecycle?.enumDeprecated || [])) deprecated.add(dep);
        break;
      }
    }
  }
  if (!enums) return { enums: null, names: null };
  if (deprecated.size === 0) return { enums, names };
  // Filter both arrays in lockstep so enumNames indices stay aligned with enum values.
  const live = [];
  const liveNames = names ? [] : null;
  for (let i = 0; i < enums.length; i++) {
    if (deprecated.has(enums[i])) continue;
    live.push(enums[i]);
    if (liveNames) liveNames.push(names[i]);
  }
  return { enums: live, names: liveNames };
}

function getEnumDisplayLabel(enumInfo, value) {
  // Prefer field-specific labels first (language enums must look like Seller
  // Central: Deutsch/Englisch, not raw "german"), then our CN overlay.
  // Falls back to schema enumNames and finally the raw enum code.
  const languageLabel = getLanguageEnumDisplayLabel(enumInfo, value);
  if (languageLabel) return languageLabel;
  const cn = CN_ENUM_LABELS[value];
  if (cn) return cn;
  if (enumInfo.names && enumInfo.enums) {
    const idx = enumInfo.enums.indexOf(value);
    if (idx >= 0 && enumInfo.names[idx] != null) return enumInfo.names[idx];
  }
  return String(value);
}

function renderEnumChoice(schema, path, currentValue, enumInfo) {
  const opts = enumInfo.enums;
  const label = (v) => getEnumDisplayLabel(enumInfo, v);
  const allowCustom = enumSchemaAllowsCustomValue(schema);
  // Match the JSON Schema's value strictly (booleans vs strings matter for write-back).
  const valuesMatch = (a, b) => a === b || String(a) === String(b);

  // 旧草稿/AI/文案库可能存的是显示名(中文)或大小写不一的值 —— schema 现在按
  // marketplace 原生 locale 下发枚举(2026-06-11 locale 修复),这里按 enumNames
  // 反查归一,避免「值在 formData 里却显示未选中 + 提交被 100095 拒」。
  if (currentValue !== undefined && currentValue !== null && currentValue !== ""
      && !opts.some((o) => valuesMatch(currentValue, o))) {
    let mapped;
    const names = enumInfo.names;
    if (Array.isArray(names) && names.length === opts.length) {
      const cur = String(currentValue).trim().toLowerCase();
      const idx = names.findIndex((n) => String(n).trim().toLowerCase() === cur);
      if (idx >= 0) mapped = opts[idx];
    }
    if (mapped === undefined) {
      const c = findCanonicalEnumValue(String(currentValue).trim(), opts);
      if (c) mapped = c;
    }
    if (mapped !== undefined) {
      currentValue = mapped;
      setValueAtPath(state.formData, path, mapped);
    }
  }

  // Binary enum (yes/no, true/false, parent/child, ...) → inline radio (Amazon-style)
  if (!allowCustom && opts.length === 2) {
    const wrap = el("div", { class: "ff-radio-group" });
    const radioName = `enum_${path}_${Math.random().toString(36).slice(2, 7)}`;
    for (const opt of opts) {
      const active = valuesMatch(currentValue, opt);
      wrap.appendChild(el("label", {
        class: "ff-radio" + (active ? " is-active" : "")
      }, [
        el("input", {
          type: "radio", name: radioName, value: String(opt),
          checked: active,
          onChange: () => { setValueAtPath(state.formData, path, opt); onFieldChange(path); }
        }),
        label(opt)
      ]));
    }
    return wrap;
  }

  // 3+ options → dropdown
  const currentMatchesEnum = opts.some((v) => valuesMatch(currentValue, v));
  const sel = el("select", {
    class: "field-input",
    onChange: (e) => {
      const raw = e.target.value;
      // Cast back to the original enum value type if it was boolean / number
      const original = opts.find((o) => String(o) === raw);
      state.enumCustomModes[path] = "select";
      setValueAtPath(state.formData, path, original !== undefined ? original : raw);
      onFieldChange(path);
    }
  }, [
    el("option", { value: "" }, "请选择..."),
    ...opts.map((v) => {
      const opt = el("option", { value: String(v) }, label(v));
      if (valuesMatch(currentValue, v)) opt.selected = true;
      return opt;
    })
  ]);
  if (!allowCustom) return sel;

  const mode = state.enumCustomModes[path] || (
    currentValue !== undefined && currentValue !== null && currentValue !== "" && !currentMatchesEnum
      ? "custom"
      : "select"
  );
  const switchMode = (nextMode) => {
    state.enumCustomModes[path] = nextMode;
    if (nextMode === "select") {
      const latestValue = getValueAtPath(state.formData, path);
      const latestMatchesEnum = opts.some((v) => valuesMatch(latestValue, v));
      if (latestValue !== undefined && latestValue !== null && latestValue !== "" && !latestMatchesEnum) {
        setValueAtPath(state.formData, path, "");
      }
    }
    renderSchemaForm();
  };
  const customInput = el("input", {
    class: "field-input enum-custom-input",
    type: "text",
    placeholder: "输入自定义值",
    value: currentValue === undefined || currentValue === null ? "" : String(currentValue),
    onInput: (e) => setValueAtPath(state.formData, path, e.target.value),
    onChange: () => onFieldChange(path),
    onFocus: () => { state.activeField = path; renderSuggestionPanel(); }
  });
  return el("div", { class: "enum-custom-choice" }, [
    el("div", { class: "enum-custom-toggle" }, [
      el("button", {
        type: "button",
        class: "enum-custom-toggle-btn" + (mode !== "custom" ? " is-active" : ""),
        onClick: () => switchMode("select")
      }, "选择已有值"),
      el("button", {
        type: "button",
        class: "enum-custom-toggle-btn" + (mode === "custom" ? " is-active" : ""),
        onClick: () => switchMode("custom")
      }, "自定义填写")
    ]),
    mode === "custom" ? customInput : sel,
    el("div", { class: "field-desc" }, "该字段的 Amazon schema 允许官方选项之外的文本；提交前仍会按 schema 预检。")
  ]);
}

async function aiFillAll() {
  const schema = state.schemaData?.schema;
  if (!schema) { toast("请先选择 Product Type", "warning"); return; }

  const identity = draftIdentityKey(state.currentShop?.id, state.currentSku, state.marketplaceId, state.productType);
  await loadSupplierFacts(true);
  if (identity !== draftIdentityKey(state.currentShop?.id, state.currentSku, state.marketplaceId, state.productType)) return;

  // Collect every visible (current filter) unfilled field with batch-fillable shape
  const groups = computeGroupedFields(state.schemaData);
  const fieldsToFill = [];
  for (const g of groups) {
    for (const f of g.fields) {
      if (PROCUREMENT_FACT_ATTRS.has(f.name)) continue;
      if (hasValue(state.formData[f.name])) continue;
      // Determine the "leaf" value schema (peel array→items→value wrapper)
      let valueSchema = f.schema;
      if (isAmazonAttributeArray(f.schema)) {
        // Amazon attribute pattern: array of {value, marketplace_id, language_tag}
        valueSchema = f.schema.items?.properties?.value || {};
      } else if (f.schema.type === "array" && f.schema.items?.type === "object") {
        // Complex array-of-object (e.g. apparel_size with size_system/size_class/size sub-fields,
        // item_package_dimensions with length/width/height objects). Skip batch fill — these need
        // per-sub-field UI / manual entry.
        continue;
      } else if (f.schema.type === "array") {
        valueSchema = f.schema.items || {};
      } else if (f.schema.type === "object") {
        // Skip nested objects at top level too.
        continue;
      }
      const enumInfo = extractEnumInfo(valueSchema);
      fieldsToFill.push({
        name: f.name,
        title: f.title,
        description: (f.description || "").slice(0, 200),
        type: valueSchema.type || "string",
        enum: enumInfo.enums,
        // enumNames pair each enum code with a human label — critical for
        // recommended_browse_nodes (IDs like "1760245031" → "Baby > Henkeltasche")
        // so AI knows what each option means.
        enumNames: enumInfo.names,
        maxLength: valueSchema.maxLength,
        examples: f.examples?.slice(0, 2)
      });
    }
  }

  if (fieldsToFill.length === 0) {
    toast("没有需要填的字段(全已填)", "info");
    return;
  }

  // Gather product context
  const mysql = state.currentProduct || {};
  const fs = state.currentFeishu?.data || {};
  const candidateImages = [];
  if (Array.isArray(state.currentDetail?.artworkImages)) candidateImages.push(...state.currentDetail.artworkImages);
  if (state.currentDetail?.images) candidateImages.push(...state.currentDetail.images);
  if (mysql.imageUrl) candidateImages.push(mysql.imageUrl);
  if (fs.imageLink) candidateImages.push(fs.imageLink);
  if (Array.isArray(fs.mainImages)) {
    for (const img of fs.mainImages) {
      if (typeof img === "string") candidateImages.push(img);
      else if (img?.url) candidateImages.push(img.url);
    }
  }
  const imageUrls = [...new Set(candidateImages.filter(isImageBedUrl))].slice(0, 4);

  toast(`AI 批量填充 ${fieldsToFill.length} 个字段中...`, "info", 4000);
  try {
    const result = await api("POST", "/ai-fill-batch", {
      productInfo: {
        productName: mysql.productName || mysql.product_name,
        feishuTitle: fs.finalTitle,
        sku: state.currentSku,
        developer: mysql.developer || mysql.productDeveloper || mysql.product_developer || "",
        brand: mysql.brandName || mysql.brand_name,
        category: mysql.categoryName || mysql.category_name,
        supplier: mysql.primarySupplier?.supplierName,
        purchaseRemark: mysql.purchaseRemark,
        dimensions: mysql.dimensions
      },
      // Competitor data (en_GB English keys/values) — AI anchors its enum/text
      // output against these instead of inventing translations from Chinese.
      competitor: state.competitor || null,
      imageUrls,
      fieldsToFill,
      country: countryForCurrentShop(),
      marketplaceId: state.marketplaceId
    });

    let filledCount = 0;
    let skippedEnumCount = 0;
    let coercedEnumCount = 0;
    for (const [name, value] of Object.entries(result.values || {})) {
      if (hasValue(state.formData[name])) continue;
      if (value === null || value === undefined || value === "") continue;
      // Validate enum values: try case-insensitive fuzzy match, then CN→EN
      // translation, before giving up. AI occasionally outputs the right
      // semantic value in the wrong case ("unisex" vs "Unisex") or in Chinese
      // ("中性" vs "Unisex") — those should still get used after fixing.
      const desc = fieldsToFill.find((f) => f.name === name);
      let final = value;
      if (desc && Array.isArray(desc.enum) && desc.enum.length > 0) {
        if (!desc.enum.includes(String(final))) {
          const lower = String(final).toLowerCase();
          const fuzzy = desc.enum.find((e) => String(e).toLowerCase() === lower);
          if (fuzzy) { final = fuzzy; coercedEnumCount++; }
          else {
            const fromCn = (typeof cnToEnEnumAll === "function" ? cnToEnEnumAll(final) : []);
            const cnHit = fromCn.find((c) => desc.enum.includes(c));
            if (cnHit) { final = cnHit; coercedEnumCount++; }
            else { skippedEnumCount++; continue; }
          }
        }
      }
      state.formData[name] = final;
      filledCount++;
    }
    renderSchemaForm();
    const noteParts = [];
    if (coercedEnumCount > 0) noteParts.push(`${coercedEnumCount} 个 enum 大小写/中文已校正`);
    if (skippedEnumCount > 0) noteParts.push(`${skippedEnumCount} 个 enum 不识别已跳过`);
    const note = noteParts.length > 0 ? ` (${noteParts.join(",")})` : "";
    toast(`AI 填充完成: ${filledCount} / ${fieldsToFill.length} 个字段${note}`, "success");
  } catch (error) {
    toast("AI 批量填充失败: " + error.message, "error");
  }
}

// 文案生成和编辑统一进入按站点保存的工作台，不直接覆盖创建表单。
function aiCopyRewrite() {
  const sku = state.liveEdit?.sourceSku || state.currentSku;
  if (!sku || !state.marketplaceId) { toast("请先选择店铺和来源 SKU", "warning"); return; }
  const params = new URLSearchParams({ sku, marketplaceId: state.marketplaceId, locale: state.locale });
  window.open(`/listing-app/copy-workbench.html?${params}`, "_blank", "noopener");
}

// ============================================================
// Convert formData → SP-API attributes shape
// ============================================================
function defaultLanguageTag() {
  return localeForMarketplace(state.marketplaceId);
}

function formDataToAttributes() {
  const out = {};
  const mp = state.marketplaceId;
  const lang = defaultLanguageTag();
  const allProps = state.schemaData?.schema?.properties || {};

  for (const [attr, value] of Object.entries(state.formData)) {
    const schema = allProps[attr];
    if (attr === "warranty_description" && !schema) continue;
    let submitValue = value;
    if (attr === "unit_count" || attr === "number_of_items") {
      const count = saneItemCount(value) || (isAttrRequiredForCreate(attr) ? 1 : null);
      if (!count) {
        console.warn(`[submit-sanity] drop ${attr}: invalid count`, value);
        continue;
      }
      if (saneItemCount(value) !== count) {
        console.warn(`[submit-sanity] ${attr}: invalid count replaced with ${count}`, value);
      }
      if (attr === "unit_count") {
        const current = Array.isArray(value) && value[0] && typeof value[0] === "object" ? value[0] : null;
        submitValue = [unitCountFormValue(count, current)];
      } else {
        submitValue = count;
      }
    }
    submitValue = sanitizeEnumAttributeForSubmit(attr, submitValue, schema);
    if (!hasValue(submitValue)) continue;
    const normalized = normalizeTopLevelAttribute(submitValue, schema, mp, lang);
    if (normalized.length > 0) out[attr] = normalized;
  }

  // Auto-inject parentage_level=parent when user filled a valid variation_theme.
  // We hide parentage_level from the form (LISTING_CREATE_HIDDEN) because it's flow-derived,
  // not user-input. If they picked a variation theme, that means "this is a parent SKU";
  // children get created via a separate batch-child UI (memory待办 #1) which sets
  // parentage_level=child + child_parent_sku_relationship.parent_sku.
  if (out.variation_theme && allProps.parentage_level && !out.parentage_level) {
    const vtName = out.variation_theme[0]?.name;
    const vtSchema = allProps.variation_theme?.items?.properties?.name;
    const validEnums = extractEnumInfoForVariationTheme(vtSchema || {}).enums || [];
    if (vtName && validEnums.includes(vtName)) {
      out.parentage_level = [{ value: "parent", marketplace_id: mp }];
    }
  }

  // === Submit-time cleanup (don't pollute formData; only affects what we POST) ===

  // 0) 标题所见即所得(2026-07-06 用户拍板):运营在表单里写什么标题就提交什么,
  //    不再做 "15PCS"→"Set of 15" 之类的英式措辞静默改写(曾致标题加长超限截尾)。
  // 0b) Inch ↔ cm 自动塞 generic_keyword: UK 买家搜 "16x16 inch / 40x40 cm" 都很多,
  //    现 generic_keyword 只含 cm,inch 搜索流量丢失 ~30%。把 cm 维度换算后追加。
  if (out.generic_keyword && out.item_package_dimensions) {
    enrichKeywordsWithInchCm(out);
  }

  // 1) merchant_suggested_asin: 同事 2026-05 更新 — 只在操作员明确点了"从现有商品复制"
  //    (state.copyExistingAsin 非空)时才带,走 Amazon 的 merge-to-existing-ASIN 路径。
  //    其它情况按 create-new 处理,不带这个字段(Amazon 自动分配 ASIN)。
  let suggestedAsin = normalizeAsinCandidate(state.copyExistingAsin);
  if (!suggestedAsin && out.merchant_suggested_asin) {
    const rawSuggested = Array.isArray(out.merchant_suggested_asin)
      ? out.merchant_suggested_asin.map((item) => item?.value || item).find(Boolean)
      : out.merchant_suggested_asin;
    suggestedAsin = normalizeAsinCandidate(rawSuggested);
  }
  if (suggestedAsin && allProps.merchant_suggested_asin) {
    const normalizedSuggested = normalizeTopLevelAttribute(suggestedAsin, allProps.merchant_suggested_asin, mp, lang);
    if (normalizedSuggested.length > 0) {
      out.merchant_suggested_asin = normalizedSuggested;
      console.log(`[submit] using merchant_suggested_asin=${suggestedAsin}`);
    } else {
      delete out.merchant_suggested_asin;
    }
  } else {
    delete out.merchant_suggested_asin;
  }

  // 2) GTIN exemption: if no VALID EAN/UPC/GTIN was provided AND the PT supports
  //    supplier_declared_has_product_identifier_exemption, set exemption=true.
  //    Requires the brand to be Amazon Brand-Registry enrolled.
  //
  //    "Valid" check matters: previously we treated any truthy `value` as a
  //    real identifier, so placeholders like "Does not apply" / "N/A" / "无"
  //    bypassed the exemption logic — Amazon then rejected with 8560
  //    "externally_assigned_product_identifier missing/invalid". Now we require
  //    the value to actually look like a GTIN (8/12/13/14 digits) before
  //    considering it provided。复用顶层 isValidGtinValue helper(同事 2026-05 抽出去了)。
  const hasValidExternalId = out.externally_assigned_product_identifier
    && out.externally_assigned_product_identifier.length > 0
    && out.externally_assigned_product_identifier.some((v) => isValidGtinValue(v?.value));
  if (suggestedAsin) {
    // merge-to-existing-ASIN 路径:ASIN 本身就是商品 ID,不再发空的 external_id 或 GTIN 豁免标
    //(发了 Amazon 反而会以 "create-new" 路径校验,跟 merchant_suggested_asin 冲突)。
    delete out.externally_assigned_product_identifier;
    delete out.supplier_declared_has_product_identifier_exemption;
  } else if (!hasValidExternalId && allProps.supplier_declared_has_product_identifier_exemption) {
    out.supplier_declared_has_product_identifier_exemption = [{
      value: true,
      marketplace_id: mp
    }];
    // Drop the empty/garbage identifier — Amazon errors on partial values
    delete out.externally_assigned_product_identifier;
    console.log("[submit] injected GTIN exemption (no valid external ID provided)");
  } else if (hasValidExternalId) {
    console.log("[submit] using user-provided external ID:",
      out.externally_assigned_product_identifier.map((v) => v?.value));
  } else if (!allProps.supplier_declared_has_product_identifier_exemption) {
    console.warn("[submit] PT does NOT support GTIN exemption — Amazon will require a real EAN/UPC");
  }

  // 2b) Fulfillment cleanup. FBA is not an FBM offer with quantity=0:
  // Listing API should carry the FBA channel, while the sellable FBA quantity
  // comes from FBA inbound/inventory. If we also submit merchant_shipping_group
  // or quantity, Seller Central can show "卖家自配送 0" and Amazon may suppress
  // the fulfillment attribute with warning 12998.
  normalizeFulfillmentForSubmit(out, allProps, mp);
  dropConditionallyForbiddenItemPropertiesForSubmit(out, state.schemaData?.schema);

  // 3) Drop any attribute the current PT's schema doesn't define. Sending
  //    not-applicable attrs triggers 90000900 warnings and clutters the response.
  //    Example: power_plug_type on OUTDOOR_LIVING is "not applicable".
  for (const k of Object.keys(out)) {
    if (!allProps[k]) delete out[k];
  }

  formatDescriptionsForAmazon(out, lang);
  dropOptionalPlaceholderAttributes(out);

  // 计量字段单位自动补齐(2026-07-24):value 有值而 unit 为空、且 schema 枚举只有
  // 1 个合法单位时直接补上;多个合法值不猜,留给 lintListingBusinessRules 本地拦截。
  // 此处是所有 payload 的咽喉:父体提交、变体子体克隆、live-edit diff 全经过。
  collectMissingMeasurementUnits(out, allProps, true);
  // 镜像情况:有单位没数值的计量空壳整个剔掉(详见 dropUnitOnlyMeasurements)。
  // 两者判据互斥(补单位只动「已有数值」的项,剔空壳只动「没有数值」的项),互不干扰;
  // 放最后是让它做收尾清理,剔完空壳顺带把只剩 marketplace_id 的空 item 一起收掉。
  dropUnitOnlyMeasurements(out, allProps);

  return out;
}

const OPTIONAL_PLACEHOLDER_ATTRS = {
  power_plug_type: ["no_plug"],
  batteries_required: [false],
  batteries_included: [false],
  supplier_declared_dg_hz_regulation: ["not_applicable"],
  is_fragile: [false],
  is_assembly_required: [false],
  is_expiration_dated_product: [false],
  included_components: ["No components"],
  number_of_boxes: [1],
  contains_liquid_contents: [false],
  contains_food_or_beverage: [false],
  liquid_volume: [0],
  ingredients: ["1"],
  directions: ["1"],
  storage_instructions: ["1"],
  use_by_recommendation: ["1"],
  included_feature: ["Getreidefrei"]
};

function dropOptionalPlaceholderAttributes(out) {
  for (const [attr, placeholders] of Object.entries(OPTIONAL_PLACEHOLDER_ATTRS)) {
    if (!out[attr]) continue;
    if (isAttrRequiredForCreate(attr)) continue;
    if (attributeMatchesAnyPlaceholder(out[attr], placeholders)) {
      delete out[attr];
    }
  }
}

function attributeMatchesAnyPlaceholder(items, placeholders) {
  const arr = Array.isArray(items) ? items : [items];
  if (arr.length === 0) return false;
  return arr.every((item) => {
    const raw = extractAttributeComparableValue(item);
    return placeholders.some((p) => valuesEquivalent(raw, p));
  });
}

function extractAttributeComparableValue(item) {
  if (item === null || item === undefined) return item;
  if (typeof item !== "object" || Array.isArray(item)) return item;
  if ("value" in item) return item.value;
  if ("amount" in item) return item.amount;
  if ("value_with_tax" in item) return item.value_with_tax;
  const keys = Object.keys(item).filter((k) => !["marketplace_id", "language_tag", "currency", "unit"].includes(k));
  if (keys.length === 1) return item[keys[0]];
  return item;
}

function valuesEquivalent(a, b) {
  if (a === b) return true;
  if (typeof a === "number" || typeof b === "number") return Number(a) === Number(b);
  return String(a || "").trim().toLowerCase() === String(b || "").trim().toLowerCase();
}

function formatDescriptionsForAmazon(out, lang) {
  if (!Array.isArray(out.product_description)) return;
  for (const item of out.product_description) {
    if (typeof item?.value !== "string") continue;
    item.value = formatProductDescriptionForAmazon(item.value, lang);
  }
}

function decodeHtmlEntitiesForEditor(value) {
  if (!value || typeof value !== "string") return value;
  const el = document.createElement("textarea");
  el.innerHTML = value;
  return el.value;
}

function descriptionHtmlToPlainText(value) {
  if (!value || typeof value !== "string") return value;
  let text = stripDescriptionArtifactsFrontend(value);
  text = text.replace(/<\s*br\s*\/?>/gi, "\n");
  text = text.replace(/<\s*\/p\s*>/gi, "\n\n");
  text = text.replace(/<\s*li[^>]*>/gi, "- ");
  text = text.replace(/<\s*\/li\s*>/gi, "\n");
  text = text.replace(/<\s*\/h[1-6]\s*>/gi, "\n");
  // 保留内联白名单标签(<b>/<strong>/<i>/<em>/<u>)—— 运营手工加粗在编辑器
  // 清洗往返(HTML→纯文本)时不丢;其余标签照旧拍平。<br> 已在上面转成 \n。
  text = text.replace(/<(?!\/?(?:b|strong|i|em|u)\s*>)[^>]*>/gi, "");
  text = decodeHtmlEntitiesForEditor(text);
  return stripDescriptionArtifactsFrontend(text)
    .replace(/[ \t]+\n/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function normalizeDescriptionForEditor(value) {
  if (!value || typeof value !== "string") return value;
  let text = descriptionHtmlToPlainText(value);
  if (typeof text === "string" && text.includes("**")) {
    // 文案库/AI 的 markdown 粗体 **X** → <b>X</b>(编辑器渲染加粗,提交走内联白名单;
    // 不转的话字面 ** 星号会原样上亚马逊详情页)。仅行内成对转换,跨行/落单的 ** 不动。
    text = text.replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>");
  }
  return text;
}

// 无换行的"文字墙"描述 → 按句子分组成段(2026-06-10)。
// 文案库旧管线会丢段落换行,2000+ 字符挤成一段在预览和亚马逊前端都没法读。
// 已有空行的文本原样返回(不破坏作者排版)。
function autoParagraphDescription(text) {
  const s = String(text || "").trim();
  if (!s || /\n\s*\n/.test(s)) return s;
  const sentences = s.split(/(?<=[.!?。!?])\s+(?=[A-Z0-9"'“(\[])/);
  if (sentences.length <= 2) return s;
  const paras = [];
  let cur = "";
  let count = 0;
  for (const sent of sentences) {
    cur = cur ? `${cur} ${sent}` : sent;
    count += 1;
    if (count >= 3 || cur.length > 380) {
      paras.push(cur);
      cur = "";
      count = 0;
    }
  }
  if (cur) paras.push(cur);
  return paras.join("\n\n");
}

function formatProductDescriptionForAmazon(value, lang = defaultLanguageTag()) {
  if (!value || typeof value !== "string") return value;
  const stripped = stripDescriptionArtifactsFrontend(value);
  // 只有块级标签才当"已是 HTML"整体走 sanitize;纯文本里手工加的 <b>/<br> 等内联标签
  // 不触发这条路(否则丢掉分段转换,\n 原样提交 → 亚马逊挤成一行)。
  const hasBlockHtml = /<\/?(?:p|div|ul|ol|li|h[1-6]|table|section|article|blockquote)\b/i.test(stripped);
  if (hasBlockHtml) return sanitizeDescriptionHtml(stripped);

  let normalized = normalizePlainDescriptionSections(stripped, lang);
  // 预览兜底:长文无换行时按句自动分段展示,避免"文字墙"
  if (!/\r?\n/.test(normalized.trim()) && normalized.length > 500) {
    normalized = autoParagraphDescription(normalized);
  }
  const lines = normalized
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (lines.length <= 1) return `<p>${balanceInlineCell(escapeKeepInlineTags(normalized.trim()), { open: [] })}</p>`;

  // 内联标签跨块自愈(2026-07-03):运营对多行/多段选区加粗时,<b>…</b> 会被按 \n
  // 拆进不同 <p>/<li>,产生 <p><b>…</p><p></b>… 的错误嵌套,浏览器/亚马逊都不渲染加粗。
  // 用一个"当前打开的内联标签栈"贯穿各块:块末补闭合、下一块开头补重开(与 Markdown/
  // 浏览器修复同理),让跨段加粗在每个段落都正确呈现。
  const carry = { open: [] };
  const cell = (line) => balanceInlineCell(escapeKeepInlineTags(line), carry);
  const chunks = [];
  let listItems = [];
  const flushList = () => {
    if (listItems.length === 0) return;
    chunks.push(`<ul>${listItems.map((html) => `<li>${html}</li>`).join("")}</ul>`);
    listItems = [];
  };

  for (const line of lines) {
    if (isDescriptionNoiseHeading(line)) continue;
    // 只含内联标签(如运营选区把 </b> 留在单独一行)的行:不产出空块,但仍推进 carry 栈,
    // 否则跨块加粗的开合计数会错位。
    if (!line.replace(/<\/?(?:b|strong|i|em|u|br)\s*\/?>/gi, "").trim()) {
      cell(line);
      continue;
    }
    if (isDescriptionHeading(line)) {
      flushList();
      chunks.push(`<h4>${balanceInlineCell(escapeKeepInlineTags(cleanDescriptionHeading(line)), carry)}</h4>`);
      continue;
    }
    const numbered = line.match(/^\d+[.)]\s*(.+)$/);
    if (numbered) {
      listItems.push(cell(numbered[1].trim()));
      continue;
    }
    if (chunks.length > 0 && /^(?:[-*]\s*)?[\p{L}\p{N}]/u.test(line) && line.length < 140) {
      listItems.push(cell(line.replace(/^[-*]\s*/, "")));
      continue;
    }
    flushList();
    chunks.push(`<p>${cell(line)}</p>`);
  }
  flushList();
  return sanitizeDescriptionHtml(chunks.join(""));
}

// 单个块(<p>/<li>/<h4>)的内联标签自愈:先按 carry.open 重开上一块遗留的标签,
// 扫描本块 <b>/<strong>/<i>/<em>/<u> 的开闭更新栈,块末把仍打开的补闭合(块内自平衡),
// 并把该栈带给下一块。html 参数须已是 escapeKeepInlineTags 处理过的内联安全串。
const _INLINE_PAIR_TAGS = new Set(["b", "strong", "i", "em", "u"]);
function balanceInlineCell(html, carry) {
  const stack = (carry && Array.isArray(carry.open)) ? carry.open.slice() : [];
  const prefix = stack.map((t) => `<${t}>`).join("");
  const re = /<(\/?)(b|strong|i|em|u)>/gi;
  let m;
  while ((m = re.exec(html))) {
    const tag = m[2].toLowerCase();
    if (m[1] === "/") {
      const i = stack.lastIndexOf(tag);
      if (i >= 0) stack.splice(i, 1);
    } else {
      stack.push(tag);
    }
  }
  const suffix = stack.slice().reverse().map((t) => `</${t}>`).join("");
  if (carry) carry.open = stack;
  return prefix + html + suffix;
}

function normalizePlainDescriptionSections(text, lang) {
  let s = String(text || "").replace(/\r\n/g, "\n").trim();
  s = s.replace(/\s*(Specifications\s*(?:&|and)\s*Notes?|Specifications)\s*[:：]?\s*/ig, "\n\n$1\n");
  s = s.replace(/\s*(Package\s*(?:Includes|Contents|Include)|Lieferumfang|Contenu|Contenido|Contenuto)\s*[:：]?\s*/ig, "\n\n$1\n");
  s = s.replace(/\s*(Important\s*Notes?|Wichtige\s*Hinweise|Notes?|Hinweise)\s*[:：]?\s*/ig, "\n\n$1\n");
  s = s.replace(/([.!?])(\d+[.)]\s+)/g, "$1\n$2");
  s = s.replace(/([^\n])(\d+[.)]\s+)/g, "$1\n$2");
  s = s.replace(/[\u{1F4E6}\u26A0\uFE0F\u2B50\u2605]/gu, "");
  return s.replace(/\n{3,}/g, "\n\n").trim();
}

function isDescriptionNoiseHeading(line) {
  return /^(Specifications\s*(?:&|and)\s*Notes?|Specifications)$/i.test(line.trim());
}

function isDescriptionHeading(line) {
  return /^(Package\s*(?:Includes|Contents|Include)|Lieferumfang|Important\s*Notes?|Wichtige\s*Hinweise|Contenu|Contenido|Contenuto|Notes?|Hinweise)$/i.test(line.trim());
}

function cleanDescriptionHeading(line) {
  return String(line || "").replace(/[:：]+$/, "").trim();
}

function normalizeFulfillmentForSubmit(out, allProps, marketplaceId) {
  const fa = Array.isArray(out.fulfillment_availability) ? out.fulfillment_availability[0] : null;
  if (!fa || typeof fa !== "object") return;
  const rawChannel = fa.fulfillment_channel_code;
  const isFba = typeof rawChannel === "string" && rawChannel.startsWith("AMAZON");
  if (!isFba) return;

  const channelSchema = allProps.fulfillment_availability?.items?.properties?.fulfillment_channel_code;
  const channelOpts = extractEnumOptions(channelSchema) || [];
  const preferred = channelOpts.length > 0 ? fbaChannelForMarketplace(marketplaceId, channelOpts) : rawChannel;
  if (preferred && rawChannel !== preferred) {
    fa.fulfillment_channel_code = preferred;
    console.log(`[submit] corrected FBA channel ${rawChannel} -> ${preferred}`);
  }
  delete fa.quantity;
  delete fa.lead_time_to_ship_max_days;
  delete fa.restock_date;
  delete fa.is_inventory_available;
  delete out.merchant_shipping_group;
}

function conditionalItemRulesForAttribute(schema, attr) {
  const rules = [];
  const collect = (candidate) => {
    if (candidate?.if && (candidate.then || candidate.else)) rules.push(candidate);
  };
  collect(schema?.properties?.[attr]?.items);
  for (const block of (schema?.allOf || [])) {
    collect(block?.properties?.[attr]?.items);
  }
  return rules;
}

function forbiddenConditionalItemKeys(schema, attr, item) {
  const forbidden = new Set();
  for (const rule of conditionalItemRulesForAttribute(schema, attr)) {
    const branch = conditionMatches(rule.if, item) === true ? rule.then : rule.else;
    for (const key of (branch?.not?.required || [])) forbidden.add(key);
  }
  return forbidden;
}

function dropConditionallyForbiddenItemPropertiesForSubmit(out, schema) {
  if (!schema) return;
  for (const [attr, items] of Object.entries(out)) {
    if (!Array.isArray(items)) continue;
    if (conditionalItemRulesForAttribute(schema, attr).length === 0) continue;
    for (const item of items) {
      if (!item || typeof item !== "object" || Array.isArray(item)) continue;
      for (const key of forbiddenConditionalItemKeys(schema, attr, item)) {
        delete item[key];
      }
    }
  }
}

// Add inch↔cm crossover dimensions into generic_keyword so UK buyers searching
// either unit get a match. Amazon backend search terms have 250 byte limit;
// we only add if it fits.
function enrichKeywordsWithInchCm(out) {
  const dimsItem = out.item_package_dimensions?.[0];
  if (!dimsItem) return;
  const cm = ["length", "width", "height"].map((k) => {
    const sub = dimsItem[k];
    if (!sub || sub.unit !== "centimeters") return null;
    return Number(sub.value);
  }).filter((n) => Number.isFinite(n) && n > 0);
  if (cm.length < 2) return;
  // Take the two largest (face dimensions for flat items like pillow covers)
  const sorted = cm.slice().sort((a, b) => b - a);
  const [a, b] = sorted;
  const inchA = Math.round(a / 2.54);
  const inchB = Math.round(b / 2.54);
  const inchPhrase = `${inchA}x${inchB} inch`;
  const cmPhrase = `${a}x${b}cm`;
  for (const item of out.generic_keyword) {
    if (typeof item?.value !== "string") continue;
    const has = (p) => item.value.toLowerCase().includes(p.toLowerCase());
    const additions = [];
    if (!has(inchPhrase)) additions.push(inchPhrase);
    if (!has(cmPhrase)) additions.push(cmPhrase);
    if (additions.length === 0) continue;
    const combined = (item.value + " " + additions.join(" ")).trim();
    // Amazon backend keywords: 250 byte limit, conservative cap 240
    if (new Blob([combined]).size > 240) continue;
    item.value = combined;
  }
}

function normalizeTopLevelAttribute(value, schema, marketplaceId, languageTag) {
  if (!hasValue(value)) return [];
  const itemSchema = schema?.type === "array" ? schema.items : schema;
  const values = Array.isArray(value) ? value : [value];
  return values
    .map((item) => normalizeAttributeValue(item, itemSchema, marketplaceId, languageTag))
    .map(pruneEmptyValues)
    .filter(hasValue);
}

// Coerce a scalar value to the JSON type the schema declares. Form inputs
// always carry strings ("1", "true"), but Amazon's per-attribute schema
// strictly types value (integer, number, boolean). Sending "1" where Amazon
// wants 1 causes a 400 InvalidInput with empty details — operator has no clue.
function coerceScalarToSchemaType(value, valueSchema) {
  if (value === null || value === undefined || value === "") return value;
  // anyOf-style: most Amazon enums are wrapped as anyOf:[{type:string},{type:string,enum:[...]}].
  // The top-level schema may not have `type` directly — pull it from the first concrete anyOf.
  let t = valueSchema?.type;
  if (!t && Array.isArray(valueSchema?.anyOf)) {
    for (const sub of valueSchema.anyOf) {
      if (sub?.type && sub.type !== "null") { t = sub.type; break; }
    }
  }
  if (Array.isArray(t)) {
    for (const tt of t) if (tt && tt !== "null") return coerceScalarToSchemaType(value, { type: tt });
    return value;
  }
  if (t === "integer") {
    const n = parseInt(value, 10);
    return Number.isFinite(n) ? n : value;
  }
  if (t === "number") {
    const n = Number(value);
    return Number.isFinite(n) ? n : value;
  }
  if (t === "boolean") {
    if (value === true || value === false) return value;
    const s = String(value).toLowerCase().trim();
    if (s === "true" || s === "1" || s === "yes") return true;
    if (s === "false" || s === "0" || s === "no") return false;
    return value;
  }
  if (t === "string") {
    // Amazon's recommended_browse_nodes / part_number / model_number etc. all
    // declare type:"string" but operators / numeric default-fill paths often
    // produce raw Number/Boolean. Sending {value: 2699173031} where Amazon
    // wants {value: "2699173031"} triggers a generic 400 InvalidInput with
    // empty details — coerce defensively.
    if (typeof value === "string") return value;
    return String(value);
  }
  return value;
}

// Submit-time CN→EN translation for enum attributes. Operators / AI sometimes
// write the Chinese label ("当代", "中性", "手提") into a field whose Amazon
// enum is English ("Contemporary", "Unisex", "Hand-Carry"). Translate via the
// CN_ENUM_LABELS reverse map before the payload leaves the browser. This is
// the "frontend = Chinese display / backend = SP-API English" bridge.
//
// Strategy: if value already matches enum (case-insensitive) → keep canonical
// case. Else if CN→EN map yields an enum-valid English code → translate. Else
// fall back to DE→EN map for German labels we see in competitor data. Else
// leave the value as-is and let Amazon's per-PT validator surface the issue.
function schemaAllowsFreeString(valueSchema) {
  const branches = [
    ...(Array.isArray(valueSchema?.anyOf) ? valueSchema.anyOf : []),
    ...(Array.isArray(valueSchema?.oneOf) ? valueSchema.oneOf : [])
  ];
  return branches.some((sub) => sub?.type === "string" && !Array.isArray(sub.enum));
}

function enumSchemaAllowsCustomValue(schema) {
  const enumInfo = extractEnumInfo(schema);
  const hasEnums = Array.isArray(enumInfo.enums) && enumInfo.enums.length > 0;
  return hasEnums && schemaAllowsFreeString(schema);
}

function localizedAmazonValueToCanonical(value) {
  const raw = String(value || "").trim();
  const map = {
    "\u4e2a": "count",
    "\u5347": "liters",
    "\u6beb\u5347": "milliliters",
    "\u514b": "grams",
    "\u5343\u514b": "kilograms",
    "\u7c73": "meters",
    "\u5398\u7c73": "centimeters",
    "\u6beb\u7c73": "millimeters",
    "\u82f1\u5bf8": "inches",
    "\u82f1\u5c3a": "feet",
    "\u5e73\u65b9\u7c73": "square_meters",
    "\u4e09\u805a\u6c30\u80fa": "Melamine",
    "\u4e0d\u9508\u94a2": "Stainless Steel",
    "\u4e19\u70ef\u8148\u4e01\u4e8c\u70ef\u82ef\u4e59\u70ef": "Acrylonitrile Butadiene Styrene",
    "\u4e19\u70ef\u9178": "Acrylic",
    "\u4e59\u70ef\u57fa": "Vinyl",
    "\u4e59\u70ef\u918b\u9178\u4e59\u70ef\u916f": "Ethylene Vinyl Acetate",
    "\u4e9a\u9ebb": "Linen",
    "\u4eba\u9020\u9769": "Faux Leather",
    "\u4f4e\u5bc6\u5ea6\u805a\u4e59\u70ef": "Low Density Polyethylene",
    "\u5408\u91d1\u94a2": "Alloy Steel",
    "\u94dd": "Aluminum",
    "\u805a\u916f\u7ea4\u7ef4": "Polyester",
    "\u6da4\u7eb6": "Polyester",
    "\u68c9": "Cotton",
    "\u6ce1\u6cab": "Foam",
    "\u5851\u6599": "Plastic",
    "\u5c3c\u9f99": "Nylon",
    "\u6728": "Wood",
    "\u6811\u8102": "Resin",
    "\u6c2f\u4e01\u6a61\u80f6": "Neoprene",
    "\u70ed\u5851\u6027\u805a\u6c28\u916f": "Thermoplastic Polyurethane",
    "\u73bb\u7483": "Glass",
    "\u74f7": "Porcelain",
    "\u76ae\u9769": "Leather",
    "\u7845\u80f6": "Silicone",
    "\u787c\u7845\u9178\u73bb\u7483": "Borosilicate Glass",
    "\u7af9": "Bamboo",
    "\u7eb8": "Paper",
    "\u805a\u4e19\u70ef": "Polypropylene",
    "\u805a\u4e59\u70ef": "Polyethylene",
    "\u805a\u5bf9\u82ef\u4e8c\u7532\u9178\u4e01\u4e8c\u916f": "Polybutylene Terephthalate",
    "\u805a\u6c28\u916f": "Polyurethane",
    "\u805a\u78b3\u9178\u916f": "Polycarbonate",
    "\u91d1\u5c5e": "Metal",
    "\u94a2": "Steel",
    "\u94a2\u5316\u73bb\u7483": "Tempered Glass",
    "\u94dc": "Copper",
    "\u9521": "Tin",
    "\u9676\u74f7": "Ceramic",
    "\u9ad8\u5bc6\u5ea6\u805a\u4e59\u70ef": "High Density Polyethylene",
    "\u9ec4\u94dc": "Brass",
    "\u5361\u6263": "Snap",
    "\u6309\u6263": "Snap",
    "\u5e26\u6263": "Buckle",
    "\u6263\u73af": "Buckle",
    "\u62bd\u7ef3": "Drawstring",
    "\u62c9\u7ef3": "Drawstring",
    "\u62c9\u94fe": "Zipper",
    "\u63d2\u6263": "Slide",
    "\u78c1\u6263": "Magnetic",
    "\u9b54\u672f\u8d34": "Hook and Loop"
  };
  return map[raw] || null;
}

function translateToCanonicalEnum(value, valueSchema) {
  if (value === null || value === undefined || value === "") return value;
  if (typeof value !== "string") return value;
  const enumInfo = extractEnumInfo(valueSchema);
  const localizedCanonical = localizedAmazonValueToCanonical(value);
  const hasEnums = enumInfo.enums && enumInfo.enums.length > 0;
  if (localizedCanonical && (!hasEnums || schemaAllowsFreeString(valueSchema))) return localizedCanonical;
  if (!hasEnums) return value;
  if (localizedCanonical && enumInfo.enums.includes(localizedCanonical)) return localizedCanonical;
  if (localizedCanonical && String(value).trim() === "\u4e2a") return localizedCanonical;
  // Exact match
  if (enumInfo.enums.includes(value)) return value;
  // Case-insensitive match (canonicalize case to match Amazon's enum)
  const lower = value.toLowerCase();
  const fuzzy = enumInfo.enums.find((e) => String(e).toLowerCase() === lower);
  if (fuzzy) return fuzzy;
  // CN → EN translation. Same Chinese label may have multiple English
  // candidates (e.g. "中性" → ["Unisex","unisex"]); pick the one present in
  // THIS field's enum.
  const cnCandidates = cnToEnEnumAll(value);
  for (const c of cnCandidates) if (enumInfo.enums.includes(c)) return c;
  // DE → EN fallback (covers competitor-derived German labels)
  const fromDe = COMPETITOR_VALUE_DE_TO_EN[lower];
  if (fromDe && enumInfo.enums.includes(fromDe)) return fromDe;
  return value;
}

function canonicalEnumOrNull(value, valueSchema, attrName = "") {
  const enumInfo = extractEnumInfo(valueSchema);
  const enums = enumInfo.enums || [];
  if (enums.length === 0 || value === null || value === undefined || value === "") return value;
  // zh_CN schema often exposes localized display labels in enum lists, but
  // SP-API validation still expects the canonical enum token. Translate any
  // value we explicitly know (materials, units, closures) before checking the
  // localized enum list, otherwise Chinese dropdown selections get submitted
  // as labels and Amazon reports them as invalid/missing.
  const localizedDirect = localizedAmazonValueToCanonical(value);
  if (localizedDirect) return localizedDirect;
  const translated = translateToCanonicalEnum(value, valueSchema);
  if (schemaAllowsFreeString(valueSchema)) return translated;
  if (enums.includes(translated)) return translated;
  const lower = String(translated).toLowerCase();
  const fuzzy = enums.find((e) => String(e).toLowerCase() === lower);
  if (fuzzy !== undefined) return fuzzy;
  const fallback = fallbackEnumForInvalidValue(attrName, value, enums);
  return fallback !== undefined ? fallback : null;
}

function fallbackEnumForInvalidValue(attrName, value, enums) {
  if (!Array.isArray(enums) || enums.length === 0) return undefined;
  const raw = String(value || "").trim();
  if (attrName === "item_form" && raw === "\u5355\u5f20") {
    return enums.find((e) => /^sheets?$/i.test(String(e)))
      || enums.find((e) => /sheet/i.test(String(e)));
  }
  return undefined;
}

function sanitizeEnumAttributeForSubmit(attrName, value, schema) {
  const itemSchema = schema?.type === "array" ? schema.items : schema;
  const valueSchema = itemSchema?.properties?.value;
  const enums = extractEnumInfo(valueSchema || {}).enums || [];
  if (!valueSchema || enums.length === 0) return value;

  const values = Array.isArray(value) ? value : [value];
  const sanitized = [];
  for (const item of values) {
    if (item && typeof item === "object" && !Array.isArray(item) && "value" in item) {
      const nextValue = canonicalEnumOrNull(item.value, valueSchema, attrName);
      if (nextValue === null) {
        console.warn(`[submit-sanity] drop invalid enum ${attrName}:`, item.value);
        continue;
      }
      sanitized.push({ ...item, value: nextValue });
      continue;
    }
    const nextValue = canonicalEnumOrNull(item, valueSchema, attrName);
    if (nextValue === null) {
      console.warn(`[submit-sanity] drop invalid enum ${attrName}:`, item);
      continue;
    }
    sanitized.push(nextValue);
  }

  if (schema?.type === "array") return sanitized;
  return sanitized.length > 0 ? sanitized[0] : null;
}

// Wrap a scalar value into the array-of-{value,language_tag} shape that some
// nested Amazon attributes require. Used by normalizeAttributeValue when it
// sees a sub-prop whose schema is itself an array-of-object (e.g. outer.material,
// inner.material — both are arrays where each element is {value, language_tag}).
// Without this, formData[outer][0].material = "Silk" stays a string and Amazon
// rejects the whole listing with InvalidInput because the structure is wrong.
function wrapNestedArrayValue(scalarVal, subArraySchema, marketplaceId, languageTag) {
  const subItemsProps = subArraySchema?.items?.properties || {};
  const scalarKey = subItemsProps.media_location !== undefined ? "media_location" : "value";
  let coerced = scalarVal;
  if (scalarKey === "value") {
    coerced = coerceScalarToSchemaType(coerced, subItemsProps.value);
    coerced = translateToCanonicalEnum(coerced, subItemsProps.value);
  }
  const wrapped = { [scalarKey]: coerced };
  if (subItemsProps.marketplace_id !== undefined) wrapped.marketplace_id = marketplaceId;
  if (subItemsProps.language_tag !== undefined) wrapped.language_tag = languageTag;
  return [wrapped];
}

function normalizeAttributeValue(value, itemSchema, marketplaceId, languageTag) {
  const props = itemSchema?.properties || {};
  const shouldAddMarketplace = props.marketplace_id !== undefined || Object.keys(props).length > 0;
  const shouldAddLanguage = props.language_tag !== undefined;

  if (typeof value === "object" && !Array.isArray(value) && value !== null) {
    const out = { ...value };
    // Recursively normalize sub-properties whose schema is itself an array-of-object
    // (e.g. outer.material, inner.material). The renderSingleField + renderAmazonAttribute
    // pipeline stores user input as a flat scalar at out[subKey], but Amazon expects
    // an array of {value, language_tag} for these sub-fields.
    for (const [subKey, subVal] of Object.entries(out)) {
      const subSchema = props[subKey];
      if (!subSchema) continue;
      if ((subSchema.type === "object" || subSchema.properties) && subVal && typeof subVal === "object" && !Array.isArray(subVal)) {
        const subProps = subSchema.properties || {};
        const next = { ...subVal };
        if ("value" in next && subProps.value) {
          next.value = coerceScalarToSchemaType(next.value, subProps.value);
          next.value = translateToCanonicalEnum(next.value, subProps.value);
        }
        if (subProps.language_tag !== undefined && !next.language_tag) next.language_tag = languageTag;
        out[subKey] = next;
        continue;
      }
      if (subSchema.type !== "array") continue;
      if (subSchema.items?.type !== "object") continue;
      if (subVal === null || subVal === undefined || subVal === "") {
        delete out[subKey];
        continue;
      }
      // Already an array → assume well-formed and skip
      if (Array.isArray(subVal)) {
        // But if it's an array of scalars (e.g. bullet_point user typed multiple), wrap each
        const subItemsProps = subSchema.items.properties || {};
        if (subItemsProps.value !== undefined) {
          out[subKey] = subVal.flatMap((v) => {
            if (v === null || v === undefined || v === "") return [];
            if (typeof v === "object" && !Array.isArray(v)) return [v]; // already shaped
            return wrapNestedArrayValue(v, subSchema, marketplaceId, languageTag);
          });
        }
        continue;
      }
      // Scalar → wrap into [{value, language_tag?}]
      if (typeof subVal === "string" || typeof subVal === "number" || typeof subVal === "boolean") {
        out[subKey] = wrapNestedArrayValue(subVal, subSchema, marketplaceId, languageTag);
      }
    }
    // Coerce known typed sub-fields (value, length.value, etc.) to schema types
    // AND apply CN→EN enum translation so the canonical English enum reaches Amazon.
    if ("value" in out && props.value) {
      out.value = coerceScalarToSchemaType(out.value, props.value);
      out.value = translateToCanonicalEnum(out.value, props.value);
    }
    if (shouldAddMarketplace && !out.marketplace_id) out.marketplace_id = marketplaceId;
    if (shouldAddLanguage && !out.language_tag) out.language_tag = languageTag;
    return out;
  }

  const scalarKey = scalarAttributeKey(itemSchema);
  let coerced = value;
  if (scalarKey === "value") {
    coerced = coerceScalarToSchemaType(coerced, props.value);
    coerced = translateToCanonicalEnum(coerced, props.value);
  }
  const out = { [scalarKey]: coerced };
  if (shouldAddMarketplace) out.marketplace_id = marketplaceId;
  if (shouldAddLanguage) out.language_tag = languageTag;
  return out;
}

function scalarAttributeKey(itemSchema) {
  const props = itemSchema?.properties || {};
  if (props.media_location !== undefined) return "media_location";
  if (props.value !== undefined) return "value";
  // Single-field pattern (closure→type, size_info→display_name, outer→material):
  // when items.properties has exactly one meaningful non-meta key, use that as
  // the wrap key so downstream recursive normalization can expand the scalar
  // into whatever nested {value, language_tag} structure the schema demands.
  const META = new Set(["marketplace_id", "language_tag", "currency"]);
  const meaningful = Object.keys(props).filter((k) => !META.has(k));
  if (meaningful.length === 1) return meaningful[0];
  return "value";
}

function pruneEmptyValues(value) {
  if (Array.isArray(value)) {
    const arr = value.map(pruneEmptyValues).filter(hasValue);
    return arr;
  }
  if (value && typeof value === "object") {
    const out = {};
    for (const [key, val] of Object.entries(value)) {
      const cleaned = pruneEmptyValues(val);
      if (hasValue(cleaned)) out[key] = cleaned;
    }
    return out;
  }
  return value;
}

// ---- 计量字段单位守卫(2026-07-24)----
// 计量类字段(item_weight / item_package_weight / item_package_dimensions.length 等)
// value 有值而 unit 为空时,pruneEmptyValues 会把 unit:"" 剥掉,{value:5} 无单位裸发
// Amazon 必报缺单位(90220/4000001)。这里统一收口:schema 的 unit 枚举只有 1 个合法值
// → 直接补上;多个合法值 → 记入返回列表,由 lintListingBusinessRules 转成中文 ERROR
// 本地拦截,不发 SP-API(不替运营猜单位)。
function collectMissingMeasurementUnits(out, allProps, autofix) {
  const missing = [];
  const seen = new Set();
  const record = (attr, path, enums) => {
    if (seen.has(path)) return;
    seen.add(path);
    missing.push({ attr, path, enums });
  };
  for (const [attr, arr] of Object.entries(out || {})) {
    if (!Array.isArray(arr)) continue;
    const itemsProps = allProps?.[attr]?.items?.properties;
    if (!itemsProps) continue;
    // 单计量形态: {<numericKey>, unit}(item_weight / item_package_weight / capacity …)
    const numKey = itemsProps.unit ? findNumericKey(itemsProps) : null;
    for (const item of arr) {
      if (!item || typeof item !== "object") continue;
      if (numKey && hasValue(item[numKey]) && !hasValue(item.unit)) {
        const enums = extractEnumOptions(itemsProps.unit) || [];
        if (autofix && enums.length === 1) item.unit = enums[0];
        else record(attr, attr, enums);
      }
      // 尺寸组形态: length/width/height 各自 {value, unit}(item_package_dimensions …)
      for (const [subKey, subSchema] of Object.entries(itemsProps)) {
        if (!subSchema?.properties?.value || !subSchema?.properties?.unit) continue;
        const sub = item[subKey];
        if (!sub || typeof sub !== "object" || Array.isArray(sub)) continue;
        if (!hasValue(sub.value) || hasValue(sub.unit)) continue;
        const enums = extractEnumOptions(subSchema.properties.unit) || [];
        if (autofix && enums.length === 1) sub.unit = enums[0];
        else record(attr, `${attr}.${subKey}`, enums);
      }
    }
  }
  return missing;
}

// ---- 计量空壳剔除(2026-07-27)----
// 上面那个守卫治「有数值缺单位」;这里治它的镜像:**有单位没数值**。
// 实证 DEMO-SKU-1c43a90f / APPAREL_PIN@UK 被 Amazon 99022 拦:
//   metals[0].metal_weight = { value: null, unit: "grams" }
// 必填数组补位(ensureRequiredArraysMeetMinItems)给 metals 造了个 item,枚举型的
// unit 被兜底填成 grams,数值兄弟键没人管 → Amazon 报
//   The field 'metal_weight.value' ... does not have enough values.
// schema 里 metals.items.required 只有 id/metal_stamp/metal_type,**metal_weight 本身
// 不必填**;可它一旦作为对象存在,自己的 required 就是 ['unit','value'] 两个都要。
// 所以正确解法是把这个空壳子对象整个剔掉 —— 不是替运营编一个重量出来。
// 只删「系统兜底填的单位 + 空数值」这种组合,运营真填过数值的一律不碰。
function dropUnitOnlyMeasurements(out, allProps) {
  const META_KEYS = new Set(["marketplace_id", "language_tag", "id"]);
  const dropped = [];
  for (const [attr, arr] of Object.entries(out || {})) {
    if (!Array.isArray(arr)) continue;
    const itemsProps = allProps?.[attr]?.items?.properties;
    if (!itemsProps) continue;
    const numKey = itemsProps.unit ? findNumericKey(itemsProps) : null;
    for (const item of arr) {
      if (!item || typeof item !== "object") continue;
      // ① 子对象形态:metals[].metal_weight / item_package_dimensions.length …
      for (const [subKey, subSchema] of Object.entries(itemsProps)) {
        if (!subSchema?.properties?.value || !subSchema?.properties?.unit) continue;
        const sub = item[subKey];
        if (!sub || typeof sub !== "object" || Array.isArray(sub)) continue;
        if (hasValue(sub.value)) continue;          // 有数值 → 是正常字段,不碰
        delete item[subKey];
        dropped.push(`${attr}.${subKey}`);
      }
      // ② 单计量形态:item 自身就是 {value, unit}(item_weight / capacity …)
      if (numKey && hasValue(item.unit) && !hasValue(item[numKey])) {
        delete item.unit;
        delete item[numKey];
        dropped.push(`${attr}.${numKey}`);
      }
    }
    // 剔完只剩 marketplace_id / language_tag / id 的 item 是纯空壳,一并去掉
    const kept = arr.filter((item) => {
      if (!item || typeof item !== "object") return hasValue(item);
      return Object.keys(item).some((k) => !META_KEYS.has(k) && hasValue(item[k]));
    });
    if (kept.length !== arr.length) out[attr] = kept;
    if ((out[attr] || []).length === 0) {
      delete out[attr];
      dropped.push(`${attr}(整项空)`);
    }
  }
  if (dropped.length > 0) {
    console.log(`[submit-sanity] 剔除无数值的计量空壳:${dropped.join(", ")}`);
  }
  return dropped;
}

// ============================================================
// Validation & submit
// ============================================================
// Listing-quality rules that Amazon doesn't return in VALIDATION_PREVIEW but
// WILL silently suppress your listing after it goes live. Catching here avoids
// a 2-step "submit → discover suppression → fix → resubmit" cycle.
//
// Returns Amazon-style issue objects so they render in the same panel as
// real SP-API issues.
const UK_BANNED_PHRASES = [
  // Performance / quality claims (forbidden in title/bullets without proof)
  "best", "top-rated", "top rated", "#1", "number one", "world's best",
  "cheapest", "lowest price",
  // Health/medical claims (require FDA / MHRA proof or similar)
  "fda approved", "fda-approved", "mhra", "cures", "cure ",
  "treats", "heals", "guaranteed",
  // Disallowed promotional
  "free shipping", "best seller", "bestseller", "amazon's choice",
  "amazons choice", "100% satisfaction", "money back guarantee"
];

const AMAZON_IMAGE_HOSTS_TO_MIRROR = ["imgdb.cn"];

const _bannedPhraseRegexCache = new Map();

function escapeRegex(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function bannedPhraseRegex(phrase) {
  const key = String(phrase || "").trim().toLowerCase();
  if (_bannedPhraseRegexCache.has(key)) return _bannedPhraseRegexCache.get(key);
  const tokens = key.split(/[\s-]+/).filter(Boolean).map(escapeRegex);
  const body = tokens.join("[\\s-]+");
  const re = new RegExp(`(^|[^\\p{L}\\p{N}])${body}(?=$|[^\\p{L}\\p{N}])`, "iu");
  _bannedPhraseRegexCache.set(key, re);
  return re;
}

// ★ 歧义违禁词的上下文豁免(2026-07-30 从失败台账查出来的误伤)。
//   规则本意是拦「自吹最高级」和「医疗功效」,但裸词命中把大量正当英文也拦了:
//     best   ×315:for the best results(保养说明)40、best fit/suited/matches 45、
//                  best friend(礼品品类)8、works best for … —— 几乎全是误伤
//     treats ×59 :PET_FEEDER 22 / PET_SUPPLIES 17 / GIFT_WRAP 11 / CAKE_TOPPER 10,
//                  全是名词「零食」,不是医疗动词「治疗」
//   做法与 trademark_blocklist 里治 Oyster 误报的一套相同:命中后再看上下文,
//   落在豁免语境里就放行。宁可漏掉一两个自吹,也不能让运营几百次白被拦。
const BANNED_PHRASE_EXEMPT = {
  // best 后面跟这些词时是正当英文,不是自吹最高级
  "best": /\bbest\s+(results?|friends?|suited?|suits|fits?|matche?s?|for|with|when|if|before|used|use|practices?|ways?|part)\b/i,
  // treats 在宠物/食品/派对语境里是名词「零食」
  "treats": /\b(dog|dogs|cat|cats|pet|pets|puppy|kitten|snack|snacks|candy|sweets?|halloween|trick|party|birthday|cake|biscuit)\b/i
};

function bannedPhraseHits(text) {
  if (!text) return [];
  const s = String(text);
  return UK_BANNED_PHRASES.filter((phrase) => {
    if (!bannedPhraseRegex(phrase).test(s)) return false;
    const exempt = BANNED_PHRASE_EXEMPT[String(phrase).trim().toLowerCase()];
    return !(exempt && exempt.test(s));
  });
}

// ============ 第三方商标 / IP 拦截(2026-07-13)============
// 文案(标题/五点/描述/Search Terms)里出现别家品牌、商标、影视游戏角色 IP → Amazon 判
// 「商标徽标滥用」直接下架 + 扣账户健康(2026-07 实证:Titleist 进高尔夫配件标题、Stranger
// Things 进收纳袋标题,两个 listing 都被移除,账户健康「高」影响)。在提交前的业务 lint 里拦死。
// 只收「独特、几乎不可能当通用词用」的商标,避免误伤(故意不收 apple/frozen/head/supreme/
// stanley/galaxy 这类兼通用义的词)。运营遇到新的被投诉商标 → 后端 listing_trademark_blocklist
// 一加,全公司工作台立即拦(见 loadTrademarkBlocklist / state.trademarkExtra)。
const TRADEMARK_SEED = [
  // 高尔夫 / 运动器材品牌
  "Titleist","Callaway","TaylorMade","FootJoy","Srixon","Mizuno","Yonex","Babolat",
  "Nike","Adidas","Reebok","Asics","Under Armour","New Balance","Slazenger",
  // 影视 / 游戏 / 动漫 IP
  "Stranger Things","Disney","Pixar","Marvel","Avengers","Star Wars","Harry Potter",
  "Hogwarts","Pokemon","Pokémon","Nintendo","Super Mario","Minecraft","PlayStation",
  "Xbox","Fortnite","Roblox","Squid Game","Netflix","Peppa Pig","Bluey","Paw Patrol",
  "Spider-Man","Spiderman","Batman","Superman","Hello Kitty","Sanrio","Barbie","Lego",
  "Funko","Dragon Ball","Studio Ghibli","Winnie the Pooh","Mickey Mouse","Minions",
  "My Little Pony","Gundam","Teletubbies","Naruto","Sonic the Hedgehog","Grinch",
  // 电子 / 科技
  "iPhone","iPad","AirPods","MacBook","Samsung","Sony","Bose","GoPro","Dyson",
  "DeWalt","Makita","Nespresso","KitchenAid",
  // 时尚 / 奢侈 / 潮牌
  "Gucci","Louis Vuitton","Chanel","Prada","Hermès","Hermes","Rolex","Cartier",
  "Burberry","Versace","Balenciaga","Yeezy","Swarovski","Ray-Ban",
  "Oakley","The North Face","Patagonia","Carhartt","Levi's","Crocs","UGG",
  // 食饮 / 日用 / 其它常被投诉
  "Coca-Cola","Pepsi","Starbucks","Nutella","Oreo","Kleenex","Tupperware",
  "Hydro Flask","Le Creuset","Stanley Cup",

  // ★ 2026-08-11 补漂移:本表长期落后于后端 trademark_blocklist.SEED。
  //   前端平时靠 GET /trademark-blocklist 拉全量,种子只在**接口失败/离线**时兜底 ——
  //   恰恰是那种时候漏得最多。当时漏了 29 个,其中 OXO / Havaianas 是
  //   Amazon 真用 5561 拒过我们的词。parity 由 test_trademark_seed_parity 钉住。
  "Wilson","Speedminton","Havaianas","Lycra","Ziploc","ziplock","zip lock",
  "Esky","Dopp","Diamond Dotz","dotz","Kindle","Velcro","Mylar",
  "CrossFit","Coachella","Shark Week","World Book Day","Hoover","Oyster","Twilly",
  "Interrail","AGA","OXO","3M","Marshall","Harley-Davidson","Harley Davidson",
  "Pirelli",
];

// 安全替代词(与后端 trademark_blocklist.SAFE_ALTERNATIVES 同一份,parity 由测试钉住)。
// ★ 前端**只提示不改写** —— 运营填什么就是什么,替代词只写进报错里让人自己决定。
//   真正做自动替换的是生成/拉词那条机器链路(clean_keyword_pool / clean_search_terms)。
const TRADEMARK_ALTERNATIVES = {
  "aga": "range cooker",
  "airpods": "wireless earbuds",
  "coachella": "festival",
  "crocs": "clog",
  "crossfit": "cross training",
  "diamond dotz": "diamond painting",
  "dopp": "toiletry bag",
  "dotz": "diamond painting",
  "dyson": "cordless vacuum",
  "esky": "cool box",
  "gopro": "action camera",
  "havaianas": "flip flop",
  "hoover": "vacuum cleaner",
  "hydro flask": "insulated bottle",
  "interrail": "rail pass",
  "ipad": "tablet",
  "iphone": "smartphone",
  "kindle": "e reader",
  "kleenex": "tissue",
  "le creuset": "cast iron",
  "lycra": "elastane",
  "macbook": "laptop",
  "mylar": "foil",
  "nespresso": "coffee capsule",
  "nintendo": "game console",
  "oxo": "kitchen utensil",
  "oyster": "travel card",
  "playstation": "game console",
  "ray-ban": "sunglasses",
  "shark week": "shark themed",
  "swarovski": "crystal",
  "tupperware": "food container",
  "twilly": "skinny scarf",
  "ugg": "sheepskin boot",
  "velcro": "hook and loop",
  "world book day": "storybook",
  "xbox": "game console",
  "yeti": "insulated cooler",
  "zip lock": "resealable",
  "ziploc": "resealable",
  "ziplock": "resealable",
};

// 把命中词渲染成「twilly(建议改成 skinny scarf)」这种可直接照做的提示。
function trademarkHintText(hits) {
  return hits.map((w) => {
    const alt = TRADEMARK_ALTERNATIVES[String(w).trim().toLowerCase()];
    return alt ? `${w}(建议改成 ${alt})` : `${w}(无通用替代词,只能删)`;
  }).join(", ");
}

// 后端动态补充(GET /trademark-blocklist),与种子合并去重;拉不到就只用种子。
function trademarkList() {
  const extra = Array.isArray(state.trademarkExtra) ? state.trademarkExtra : [];
  const seen = new Set();
  const out = [];
  for (const w of [...TRADEMARK_SEED, ...extra]) {
    const k = String(w || "").trim().toLowerCase();
    if (k && !seen.has(k)) { seen.add(k); out.push(String(w).trim()); }
  }
  return out;
}

// ★ 商标里的歧义词:本身就是常用英文,纯词匹配必然误伤(与后端 _AMBIGUOUS 同一份)。
//   实测 10750 条文案:stitch 命中 54 个 SKU 全是「cross stitch 十字绣」「stitch marker」;
//   3m 命中 29 个大半是「3 米」。红标天天喊狼来了,运营就不看了,真的 Disney 反而漏过去。
//   所以这些词只在出现消歧上下文时才算命中。
const TRADEMARK_AMBIGUOUS = {
  "stitch": /lilo|ohana|experiment\s*626|disney|angel\s*&\s*stitch/i,
  "3m": /3m\s*(?:vhb|command|scotch|dual\s*lock|micropore|tegaderm|di-noc)|3m\s*(?:adhesive|double[\s-]?sided|mounting|masking)\s*(?:tape|strip|hook|film)|(?:adhesive|glue|mounting|masking)\s*(?:tape|strip)?\s*(?:by\s*)?3m|3m\s*(?:brand|company|corporation)/i,
  "oyster": /oyster\s*card|travel|transport|tfl|london|commut|contactless|bus\s*pass|tube|underground|debit|credit/i,
};

// 命中的第三方商标;ownBrand = 本产品自己的品牌(不拦自己的品牌)。
function trademarkHits(text, ownBrand) {
  if (!text) return [];
  const own = String(ownBrand || "").trim().toLowerCase();
  return trademarkList().filter((tm) => {
    if (own && tm.toLowerCase() === own) return false;
    if (!bannedPhraseRegex(tm).test(String(text))) return false;
    // 歧义词:没有消歧上下文就当普通英文放过(否则平菇/十字绣/3 米全被判侵权)
    const ctx = TRADEMARK_AMBIGUOUS[tm.trim().toLowerCase()];
    if (ctx && !ctx.test(String(text))) return false;
    return true;
  });
}

async function loadTrademarkBlocklist() {
  try {
    const res = await api("GET", "/trademark-blocklist");
    if (res && Array.isArray(res.words)) state.trademarkExtra = res.words;
  } catch { /* 拉不到就用种子,不影响拦截 */ }
}

const BANNED_PHRASE_REPLACEMENTS = {
  treats: "rewards",
  heals: "supports",
  guaranteed: "reliable"
};

function bannedPhraseReplaceRegex(phrase) {
  const key = String(phrase || "").trim().toLowerCase();
  const tokens = key.split(/[\s-]+/).filter(Boolean).map(escapeRegex);
  const body = tokens.join("[\\s-]+");
  return new RegExp(`(^|[^\\p{L}\\p{N}])${body}(?=$|[^\\p{L}\\p{N}])`, "giu");
}

function replaceKnownBannedPhrases(text) {
  let out = String(text || "");
  for (const [phrase, replacement] of Object.entries(BANNED_PHRASE_REPLACEMENTS)) {
    out = out.replace(bannedPhraseReplaceRegex(phrase), (match, prefix = "") => `${prefix}${replacement}`);
  }
  return out;
}

function sanitizeBannedPhrasesInFormData() {
  const attrs = ["item_name", "product_description", "generic_keyword", "bullet_point"];
  let changed = 0;
  for (const attr of attrs) {
    const value = state.formData?.[attr];
    const items = Array.isArray(value) ? value : (value ? [value] : []);
    for (const item of items) {
      if (!item || typeof item !== "object" || typeof item.value !== "string") continue;
      const next = replaceKnownBannedPhrases(item.value);
      if (next !== item.value) {
        item.value = next;
        changed++;
      }
    }
  }
  if (changed > 0) {
    toast(`已自动清理 ${changed} 处风险词`, "info");
    if (state.schemaData) renderSchemaForm();
  }
}

// ---- 主图尺寸探测(2026-07-27)----
// Amazon 主图硬门槛:最长边 ≥500px(低于此直接拒收);≥1000px 才有放大功能;
// 非方图会被留白。2026-07 连续三次「主图缺失或不正确」压制(ERROR 18320)都出在
// 这类图上:UK-L-11hhzbzhuangb 1202×699 尺寸标注拼图、UK-L-heismyfghyj 838×497
// 左右重复拼贴、UK-L-lanseggwj 541×523 带红底「80cm」标签 —— listing 建成后才被
// Amazon 静默压制(前台完全不可见),门户这边一无所知。尺寸在提交前就能测出来。
// 真库抽样 260 张主图定的阈值:最长边 <500 占 6.5%、500-1000 占 6.9%、非方图 9.6%。
//
// 注:只做尺寸/比例。白底和文字水印要读像素,跨域图片会污染 canvas(图床没配 CORS),
// 得挪到服务端下载后判 —— 那是另一件事,不在这一版里假装做了。
const IMAGE_DIM_CACHE = new Map();   // url → {w,h} 或 null(探测失败/超时)

function probeImageDimensions(url) {
  if (!url) return Promise.resolve(null);
  if (IMAGE_DIM_CACHE.has(url)) return Promise.resolve(IMAGE_DIM_CACHE.get(url));
  return new Promise((resolve) => {
    const img = new Image();
    let settled = false;
    const finish = (v) => {
      if (settled) return;
      settled = true;
      IMAGE_DIM_CACHE.set(url, v);
      resolve(v);
    };
    img.onload = () => finish({ w: img.naturalWidth, h: img.naturalHeight });
    img.onerror = () => finish(null);
    // 图床慢或挂了绝不能卡住提交:超时按「测不出」处理,规则跳过(宁漏判不误拦)
    setTimeout(() => finish(null), 8000);
    img.src = url;
  });
}

// 提交前预热尺寸缓存 —— lint 本体是同步的,读不到缓存就等于没这条规则,
// 所以必须在调 lintListingBusinessRules 之前 await 一次。
async function preloadImageDimensionsForLint() {
  const fd = state.formData || {};
  const urls = [];
  for (const attr of Object.keys(fd)) {
    if (!/^(main|other|swatch)_product_image_locator/.test(attr)) continue;
    const u = unwrapImageUrlAttr(fd[attr]);
    if (u) urls.push(u);
  }
  try {
    await Promise.all(urls.map(probeImageDimensions));
  } catch (e) {
    console.warn("[lint] 主图尺寸预热失败:", e);
  }
}

// 主图尺寸/比例规则本体。独立成函数是为了能单独测(整个 lintListingBusinessRules
// 依赖几十个全局,为测一条规则去桩全部不现实)。返回 issue 数组。
// 尺寸缓存测不出来(图床超时/加载失败)→ 返回空数组,宁漏判不误拦。
function lintMainImageCompliance(fd, opts) {
  const found = [];
  // 「先建链接·不带主图」勾了 → 提交端会把图片属性整个剥掉,主图压根不会发给 Amazon。
  // 这条闸本来就是为了避免不合规主图害整条 listing 被压制,运营已经选了更稳的走法
  // (先建空壳、美工补图后再转正),再拦就是把唯一的绕行路也堵死了。
  if (opts && opts.skipMainImage) return found;
  const mainUrl = unwrapImageUrlAttr((fd || {}).main_product_image_locator);
  const dim = mainUrl ? IMAGE_DIM_CACHE.get(mainUrl) : null;
  if (!dim || !(dim.w > 0) || !(dim.h > 0)) return found;
  // 结构必须与 lintListingBusinessRules 里的 push 逐字一致 —— 下游
  // businessIssuesToFieldMap / renderValidateResult 认 attributeNames,不认 attr。
  const add = (severity, code, message) => found.push({
    code, severity,
    message,
    attributeNames: ["main_product_image_locator"],
    categories: ["BUSINESS_RULE"]
  });
  const longSide = Math.max(dim.w, dim.h);
  const ratio = longSide / Math.min(dim.w, dim.h);
  const size = `${dim.w}×${dim.h}`;
  if (longSide < 500) {
    add("ERROR", "BR_MAIN_IMAGE_TOO_SMALL",
      `主图 ${size},最长边 ${longSide}px 低于 Amazon 硬门槛 500px — 会被直接拒收或压制。` +
      `请让美工出 ≥1000×1000 的纯白底方图。`);
  } else if (longSide < 1000) {
    add("WARNING", "BR_MAIN_IMAGE_SMALL",
      `主图 ${size},最长边 ${longSide}px 不足 1000px — 详情页没有放大功能,转化会受影响。建议 ≥1600px。`);
  }
  if (ratio > 1.5) {
    add("ERROR", "BR_MAIN_IMAGE_ASPECT",
      `主图 ${size} 长宽比 ${ratio.toFixed(2)}:1,严重偏离方图 — 这种宽幅图基本都是` +
      `尺寸标注拼图/多图拼贴,Amazon 会以「主图缺失或不正确」(18320)压制整条 listing。` +
      `主图必须是单件产品的纯白底方图,拼图放到附图槽。`);
  } else if (ratio > 1.05) {
    add("WARNING", "BR_MAIN_IMAGE_NOT_SQUARE",
      `主图 ${size} 不是方图(长宽比 ${ratio.toFixed(2)}:1),Amazon 会自动留白,展示效果差。建议 1:1。`);
  }
  return found;
}

// 创建时保留全部文案，让运营在原字段改写。只识别可确定的未收句形态，
// 不自动补标点，也不把这道检查扩到在线 Listing 的局部 PATCH。
function creationCopyCharLimit(attribute) {
  if (state.liveEdit) return 0;
  return attribute === "bullet_point" ? 255 : attribute === "product_description" ? 2000 : 0;
}

function creationCopySubmitText(value, attribute, languageTag) {
  const text = String(value || "");
  return attribute === "product_description"
    ? formatProductDescriptionForAmazon(text, languageTag) : text;
}

function creationCopyTextIssues(value, attribute, index, languageTag) {
  const limit = creationCopyCharLimit(attribute);
  if (!limit || !String(value || "").trim()) return [];
  const text = creationCopySubmitText(value, attribute, languageTag);
  const isBullet = attribute === "bullet_point";
  const label = isBullet ? (index == null ? "这条五点" : `第 ${index + 1} 条五点`) : "详情描述";
  const issues = [];
  const add = (code, message) => issues.push({
    code, severity: "ERROR", message,
    attributeNames: [attribute],
    fieldPath: `${attribute}.${index == null ? 0 : index}.value`,
    categories: ["BUSINESS_RULE"]
  });
  const chars = Array.from(text).length;
  if (chars > limit) {
    add(isBullet ? "BR_BULLET_LEN" : "BR_DESC_LEN",
      `${label} ${chars}/${limit} 字符，超出 ${chars - limit} 字符。请精简改写并保持句子完整，系统不会自动截短。`);
  }
  // HTML 与实体只供检查使用，绝不写回或截短运营原值。
  const plain = decodeHtmlEntitiesForEditor(text.replace(/<[^>]*>/g, "")).trim();
  const ending = plain.replace(/[\s"'”’»\)\]\}）】」』]+$/u, "");
  const language = String(languageTag || "").toLowerCase();
  const english = language.startsWith("en")
    || (!language && /\b(the|your|this|these|is|are|with|for|and|you)\b/i.test(plain));
  const words = ending.replace(/[.!?。！？]+$/u, "").match(/[a-z]+/gi) || [];
  const lastWord = words[words.length - 1]?.toLowerCase();
  const dangling = english && new Set([
    "a", "an", "the", "and", "or", "but", "because", "although"
  ]).has(lastWord);
  if (ending && (!/[.!?。！？]$/u.test(ending) || /(?:\.{3,}|…)$/u.test(ending) || dangling)) {
    add(isBullet ? "BR_BULLET_INCOMPLETE" : "BR_DESC_INCOMPLETE",
      `${label}末句可能未写完。请运营结合商品资料修改为完整句子，不要只补标点。`);
  }
  return issues;
}

function lintListingBusinessRules() {
  const issues = [];
  const mp = state.marketplaceId;
  const isUk = mp === "A1F83G8C2ARO7P";
  const fd = state.formData || {};

  const titleVal = unwrapStrAttr(fd.item_name);
  const brandVal = unwrapStrAttr(fd.brand);
  const bullets = unwrapStrArrayAttr(fd.bullet_point);
  const desc = unwrapStrAttr(fd.product_description);
  const keywords = unwrapStrAttr(fd.generic_keyword);

  const push = (severity, attr, code, msg) => issues.push({
    code, severity,
    message: msg,
    attributeNames: [attr],
    categories: ["BUSINESS_RULE"]
  });

  // ---- item_name (title) ----
  if (titleVal) {
    const len = titleVal.length;
    const titleMaxLength = itemNameMaxLengthForFormData(fd);
    // Amazon 2026:标题硬限 75 字符(输入框已 maxlength=75;此处再兜底拦粘贴/竞品回填的超长值)
    if (len > titleMaxLength) push("ERROR", "item_name", "BR_TITLE_LEN", `标题 ${len} 字符,超过 Amazon 上限 ${titleMaxLength}`);
    else if (len < 30) push("WARNING", "item_name", "BR_TITLE_SHORT", `标题仅 ${len} 字符,偏短;建议充分利用到接近 ${titleMaxLength}(含核心关键词)`);
    else if (len > titleMaxLength - 5) push("WARNING", "item_name", "BR_TITLE_LONG", `标题 ${len} 字符接近 ${titleMaxLength} 上限`);

    // ALL-CAPS abuse: > 60% capital letters (excl. spaces/punct) → suppression risk
    const letters = titleVal.replace(/[^A-Za-z]/g, "");
    if (letters.length > 20) {
      const upper = letters.replace(/[^A-Z]/g, "");
      const ratio = upper.length / letters.length;
      if (ratio > 0.6) push("WARNING", "item_name", "BR_TITLE_CAPS", `标题大写字母占比 ${Math.round(ratio * 100)}%,Amazon 可能压制(建议 Title Case)`);
    }

    // Emojis in title → some categories reject
    if (/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test(titleVal)) {
      push("WARNING", "item_name", "BR_TITLE_EMOJI", "标题含表情符号 — UK 部分类目会被压制,建议移除");
    }

    // Banned phrases
    const hits = bannedPhraseHits(titleVal);
    if (hits.length > 0) {
      push("ERROR", "item_name", "BR_TITLE_BANNED", `标题含违禁词:${hits.join(", ")} — 必移除,否则 listing 会被下架`);
    }
    const tmHits = trademarkHits(titleVal, brandVal);
    if (tmHits.length > 0) {
      push("ERROR", "item_name", "BR_TITLE_TRADEMARK", `标题含疑似第三方商标/IP:${trademarkHintText(tmHits)} — Amazon 会判「商标滥用」下架并扣账户健康,必须从文案里删掉`);
    }
  }

  // ---- bullet_point ----
  if (bullets.length > 0) {
    for (let i = 0; i < bullets.length; i++) {
      const b = bullets[i] || "";
      issues.push(...creationCopyTextIssues(b, "bullet_point", i, defaultLanguageTag()));
      if (!creationCopyCharLimit("bullet_point") && b.length > 500) push("WARNING", "bullet_point", "BR_BULLET_LONG", `第 ${i + 1} 条 ${b.length} 字符,UK 建议 150-250`);
      else if (b.length > 0 && b.length < 50) push("WARNING", "bullet_point", "BR_BULLET_SHORT", `第 ${i + 1} 条仅 ${b.length} 字符,建议 ≥80(增加信息密度)`);
      const hits = bannedPhraseHits(b);
      if (hits.length > 0) {
        push("ERROR", "bullet_point", "BR_BULLET_BANNED", `第 ${i + 1} 条含违禁词:${hits.join(", ")}`);
      }
      const tmb = trademarkHits(b, brandVal);
      if (tmb.length > 0) {
        push("ERROR", "bullet_point", "BR_BULLET_TRADEMARK", `第 ${i + 1} 条含疑似第三方商标/IP:${trademarkHintText(tmb)} — 必删,否则商标滥用下架`);
      }
    }
  }

  // ---- GTIN 豁免建 ASIN 的区分属性(2026-07-09 PHQ26X0009 实证)----
  // 服装族无编码新建 ASIN 时,Amazon 用 color/department/size 生成商品身份指纹,
  // 缺了必被 8560 拒(schema 不标必填、后台模板会强制填,工作台在此提前预警)。
  const APPAREL_FAMILY_PTS = new Set([
    "APPAREL", "BELTS", "SHOES", "HAT", "SHIRT", "DRESS", "SKIRT", "PANTS",
    "SHORTS", "SOCKS", "UNDERWEAR", "COAT", "SWEATER", "SWEATSHIRT", "SCARF",
    "GLOVES_APPAREL", "COSTUME_OUTFIT", "SLEEPWEAR", "SWIMWEAR", "VEST", "TIGHTS",
  ]);
  if (canUseGtinExemptionForCurrentFlow()
      && unwrapStrAttr(fd.supplier_declared_has_product_identifier_exemption) !== "false"
      && APPAREL_FAMILY_PTS.has(String(state.productType || "").toUpperCase())) {
    const idMissing = ["color", "department", "size"].filter((k) => !hasValue(fd[k]));
    if (idMissing.length > 0) {
      push("WARNING", idMissing[0], "BR_EXEMPTION_IDENTITY",
        `服装类「无编码新建 ASIN」需要区分属性:${idMissing.join("、")} 未填 — ` +
        `Amazon 大概率会以 8560 拒绝(豁免本身没问题)。请在「所有属性」里补填这几项再校验。`);
    }
  }

  // ---- 划线价:不做任何校验(2026-07-27 运营定,当天撤回)----
  // 曾加过 BR_LIST_PRICE_INVERTED(划线价 < 售价 → ERROR)。判过头了:Amazon 对划线价
  // 低于售价只是忽略不显示划线、并不拒单,却被我做成硬拦卡住运营建 listing。
  // 运营口径:划线价填多少传多少,不做限制。这里**故意不加任何规则**,别再加回来。

  // ---- product_description ----
  if (desc) {
    issues.push(...creationCopyTextIssues(desc, "product_description", 0, defaultLanguageTag()));
    if (!creationCopyCharLimit("product_description") && desc.length > 2000) push("WARNING", "product_description", "BR_DESC_LONG", `描述 ${desc.length} 字符,Amazon 建议 ≤2000`);
    if (desc.length < 200) push("WARNING", "product_description", "BR_DESC_SHORT", `描述仅 ${desc.length} 字符,建议 ≥800(SEO 友好)`);
    const hits = bannedPhraseHits(desc);
    if (hits.length > 0) push("ERROR", "product_description", "BR_DESC_BANNED", `描述含违禁词:${hits.join(", ")}`);
    const tmd = trademarkHits(desc, brandVal);
    if (tmd.length > 0) push("ERROR", "product_description", "BR_DESC_TRADEMARK", `描述含疑似第三方商标/IP:${trademarkHintText(tmd)} — 必删,否则商标滥用下架`);
  }

  // ---- generic_keyword (search terms) ----
  if (keywords) {
    const bytes = new Blob([keywords]).size;
    if (bytes > 250) push("ERROR", "generic_keyword", "BR_KEYWORDS_OVERSIZE", `Search Terms ${bytes} 字节,Amazon 硬限 250 字节,超出部分被忽略`);
    if (/,/.test(keywords)) push("WARNING", "generic_keyword", "BR_KEYWORDS_COMMAS", "Search Terms 不需要逗号,Amazon 用空格分词,逗号占字节");
    const tmk = trademarkHits(keywords, brandVal);
    if (tmk.length > 0) push("ERROR", "generic_keyword", "BR_KEYWORDS_TRADEMARK", `Search Terms 含疑似第三方商标/IP:${trademarkHintText(tmk)} — 品牌截流违规,必删`);
  }

  // ---- image locator URLs ----
  const imageFields = [
    "main_product_image_locator",
    "other_product_image_locator_1",
    "other_product_image_locator_2",
    "other_product_image_locator_3",
    "other_product_image_locator_4",
    "other_product_image_locator_5",
    "other_product_image_locator_6",
    "other_product_image_locator_7",
    "other_product_image_locator_8",
    "swatch_product_image_locator"
  ];
  for (const attr of imageFields) {
    const url = unwrapImageUrlAttr(fd[attr]);
    if (!url) continue;
    const host = amazonImageUrlHost(url);
    if (host && AMAZON_IMAGE_HOSTS_TO_MIRROR.some((bad) => host === bad || host.endsWith(`.${bad}`))) {
      push("WARNING", attr, "BR_IMAGE_HOST_MIRROR",
        `图片地址 ${host} 会在提交前自动镜像到 Superbed 国际版,再发送给 Amazon。`);
    }
  }

  // ---- 主图尺寸/比例(2026-07-27,详见 lintMainImageCompliance)----
  // 勾了「先建链接·不带主图」就不查:主图不会被提交,拦了等于堵死唯一的绕行路。
  issues.push(...lintMainImageCompliance(fd, { skipMainImage: !!state.skipMainImage }));

  // ---- 中文值拦截(2026-06-10):非中日韩站点,提交值里出现 CJK 字符基本都是
  // 竞品填充/AI/文案库漏进来的垃圾('子母扣'/'快速发布'/'毛球' 这类 100095 惯犯)。
  // 在本地直接拦下并定位字段,省一次 Amazon 往返。检查对象 = 真正要提交的 payload。
  const langTag = defaultLanguageTag();
  if (!/^(zh|ja|ko)/i.test(langTag)) {
    const CJK_RE = /[぀-ヿ㐀-䶿一-鿿豈-﫿]/;
    const flagged = new Set();
    const scanValue = (attr, v) => {
      if (flagged.has(attr)) return;
      if (typeof v === "string") {
        if (CJK_RE.test(v)) {
          flagged.add(attr);
          const snippet = v.length > 24 ? `${v.slice(0, 24)}…` : v;
          push("ERROR", attr, "BR_CJK_VALUE",
            `字段值含中文「${snippet}」— ${langTag} 站点不接受,请改成英文有效值或清空该字段`);
        }
        return;
      }
      if (Array.isArray(v)) { v.forEach((item) => scanValue(attr, item)); return; }
      if (v && typeof v === "object") {
        for (const [k, sub] of Object.entries(v)) {
          if (k === "marketplace_id" || k === "language_tag") continue;
          scanValue(attr, sub);
        }
      }
    };
    try {
      const payloadAttrs = filterAttributesToRequiredForSubmit(formDataToAttributes());
      for (const [attr, v] of Object.entries(payloadAttrs)) scanValue(attr, v);
    } catch (e) {
      console.warn("[lint] CJK 值检查跳过:", e);
    }
  }

  // ---- 拒绝值记忆拦截(2026-06-10):该类目历史上被亚马逊 100095/90244 拒过的值
  // (来自后端校验问题台账,选完 Product Type 随必填集一起下发,全公司共享)。
  // 同一个无效值任何人再填,本地直接拦,不用再浪费一次亚马逊往返。
  const rejectedMap = state.rejectedValuesByField;
  if (rejectedMap && typeof rejectedMap === "object" && Object.keys(rejectedMap).length > 0) {
    const rejFlagged = new Set();
    // ★ 2026-07-20:加 path 参数精确定位子字段(unit_count.type ≠ unit_count.value)。
    // 原来递归进对象时一路拿顶层 attr 去比,于是 unit_count[0].type="count" 被拿去撞
    // rejectedMap["unit_count"](里面混着 value 的被拒值 1),把全公司在用了上千次的
    // 合法值 count 也拦了。现在优先按完整路径比,顶层桶只作为存量截断数据的兜底。
    const scanRejected = (attr, path, v) => {
      if (rejFlagged.has(attr)) return;
      if (typeof v === "string" || typeof v === "number") {
        const val = String(v).trim();
        if (!val) return;
        const exact = rejectedMap[path];
        const legacy = path === attr ? null : rejectedMap[attr];
        const hit = (Array.isArray(exact) && exact.includes(val))
          || (Array.isArray(legacy) && legacy.includes(val));
        if (hit) {
          rejFlagged.add(attr);
          const snippet = val.length > 24 ? `${val.slice(0, 24)}…` : val;
          push("ERROR", attr, "BR_REJECTED_VALUE",
            `值「${snippet}」此前已被亚马逊拒绝过(100095/90244),请更换有效值或清空`);
        }
        return;
      }
      if (Array.isArray(v)) { v.forEach((item) => scanRejected(attr, path, item)); return; }
      if (v && typeof v === "object") {
        for (const [k, sub] of Object.entries(v)) {
          if (k === "marketplace_id" || k === "language_tag") continue;
          // "value" 是复合属性的主值,路径不再往下加一层,与后端 attributeNames 记法一致
          scanRejected(attr, k === "value" ? path : `${path}.${k}`, sub);
        }
      }
    };
    try {
      const payloadAttrs = filterAttributesToRequiredForSubmit(formDataToAttributes());
      for (const [attr, v] of Object.entries(payloadAttrs)) scanRejected(attr, attr, v);
    } catch (e) {
      console.warn("[lint] 拒绝值检查跳过:", e);
    }
  }

  // ---- 计量字段「有值无单位」拦截(2026-07-24)----
  // formDataToAttributes 已把单枚举单位自动补齐;走到这里还缺的,说明该字段的单位枚举
  // 有多个合法值(或 schema 没给枚举),不能替运营猜 —— 本地 ERROR 拦下,省一次
  // Amazon 往返(否则必报 90220/4000001 缺 unit)。
  try {
    const measurePayload = filterAttributesToRequiredForSubmit(formDataToAttributes());
    const measureProps = state.schemaData?.schema?.properties || {};
    for (const miss of collectMissingMeasurementUnits(measurePayload, measureProps, false)) {
      const label = measureProps[miss.attr]?.title || miss.attr;
      const hint = (miss.enums || []).length > 0
        ? `可选单位:${miss.enums.join(" / ")}`
        : "请在表单里补选单位";
      push("ERROR", miss.attr, "BR_MEASUREMENT_NO_UNIT",
        `「${label}」(${miss.path})填了数值但单位为空 — Amazon 必拒(缺 unit)。${hint},补好后再校验`);
    }
  } catch (e) {
    console.warn("[lint] 计量单位检查跳过:", e);
  }

  return issues;
}

function unwrapStrAttr(v) {
  if (!v) return "";
  if (typeof v === "string") return v;
  if (Array.isArray(v) && v[0]) return String(v[0]?.value ?? v[0] ?? "");
  return "";
}

function unwrapStrArrayAttr(v) {
  if (!v) return [];
  if (Array.isArray(v)) return v.map((it) => typeof it === "string" ? it : String(it?.value ?? ""));
  return [];
}

function unwrapImageUrlAttr(v) {
  if (!v) return "";
  if (typeof v === "string") return v.trim();
  if (Array.isArray(v)) {
    for (const item of v) {
      const hit = unwrapImageUrlAttr(item);
      if (hit) return hit;
    }
    return "";
  }
  if (typeof v === "object") {
    return String(v.media_location || v.value || "").trim();
  }
  return "";
}

function amazonImageUrlHost(url) {
  try {
    return new URL(String(url)).hostname.toLowerCase();
  } catch {
    return "";
  }
}

function businessIssuesToFieldMap(issues) {
  const out = {};
  for (const i of issues) {
    const k = i.attributeNames?.[0] || "_global";
    if (!out[k]) out[k] = [];
    out[k].push({
      code: i.code, severity: i.severity, message: i.message,
      attributeNames: i.attributeNames || []
    });
  }
  return out;
}

// 跟后端 schema_cache.py:545-558 探针的判定规则一致(code 90220 / MISSING_ATTRIBUTE /
// 消息正则),保证前后端对"必填缺失"的认定不会分裂。返回 issue 里出现的根属性名集合。
function extractMissingRequiredFromIssues(issues) {
  const names = new Set();
  if (!Array.isArray(issues)) return names;
  for (const issue of issues) {
    const msg = String(issue.message || "");
    const codes = Array.isArray(issue.categories) ? issue.categories : [];
    const isMissing =
      issue.code === "90220"
      || codes.includes("MISSING_ATTRIBUTE")
      || /required but missing|required attribute|is required/i.test(msg);
    if (!isMissing) continue;
    const paths = Array.isArray(issue.attributeNames)
      ? issue.attributeNames
      : (issue.attributeName ? [issue.attributeName] : []);
    for (const path of paths) {
      // 兼容 Amazon 几种 attributeNames 写法:
      //   "unit_count"           → unit_count
      //   "item_name[0].value"   → item_name
      //   "/attributes/unit_count" (JSON Pointer 偶尔) → unit_count
      const base = String(path).replace(/^\/+/, "").split(/[.\[\/]/)[0];
      if (base) names.add(base);
    }
  }
  return names;
}

// Amazon 真校验亲口报过"缺失"的字段(90220/MISSING_ATTRIBUTE 实锤)。
// 与 amazonRequired 分开存的原因:isAttrRequiredForCreate 的 LISTING_CREATE_OPTIONAL /
// PT_SPECIFIC_OPTIONAL 短路发生在 amazonRequired 检查之前,这类字段即便 merge 进
// amazonRequired 也永远被判非必填 → 提交过滤器永久丢弃、校验死循环。
// 提交过滤器对本集合无条件放行(只含 Amazon 实锤,误放行风险≈0)。
const _validationDiscoveredRequired = new Set();

function mergeValidationIssuesIntoRequired(result) {
  if (!result || !state.schemaData) return;
  const found = extractMissingRequiredFromIssues(result.issues);
  if (found.size === 0) return;
  const current = new Set(state.schemaData.amazonRequired || []);
  let added = 0;
  for (const name of found) {
    _validationDiscoveredRequired.add(name);
    if (!current.has(name)) { current.add(name); added++; }
  }
  if (added > 0) {
    state.schemaData.amazonRequired = [...current];
  }
}

// init 时 initFormDataFromContext 已经做了一轮 setIfRequiredAttr 预填,但前提是探针
// 把字段标为必填了。Amazon SP-API 的空探针(probe 只填 item_name + 几个 default)
// 触不到所有条件性必填 —— 典型: unit_count 对 OUTDOOR_LIVING / KITCHEN 等 PT
// 是「item_name 已填」后才标必填,探针那时没填 item_name 业务值,Amazon 干脆不返。
// 跑完真校验拿到完整 issues 后,amazonRequired 被 mergeValidationIssuesIntoRequired
// 扩了,这时再跑一遍 setIfRequiredAttr,新发现的必填(比如 unit_count)会拿到默认值。
// 跟同事 src/app.js 同名块完全一致;setIfRequiredAttr + setIfEmpty 都只动空字段,
// 用户已填的值不会被覆盖,可重复调用。
function applyRuntimeRequiredDefaults() {
  if (!state.schemaData?.schema) return [];
  const before = formDataSnapshot();
  setIfRequiredAttr("power_plug_type", "no_plug");
  setIfRequiredAttr("batteries_required", false);
  setIfRequiredAttr("batteries_included", false);
  setIfRequiredAttr("supplier_declared_dg_hz_regulation", "not_applicable");
  setIfRequiredAttr("is_fragile", false);
  setIfRequiredAttr("is_assembly_required", false);
  setIfRequiredAttr("is_expiration_dated_product", false);
  setIfRequiredAttr("included_components", "No components");
  const packCount = packCountForCurrentSku();
  setIfRequiredAttr("number_of_items", packCount);
  setIfRequiredAttr("number_of_boxes", 1);
  if (isAttrRequiredForCreate("unit_count")) setIfEmpty("unit_count", [unitCountFormValue(packCount)]);
  // Competitor schema values should win over blind enum defaults, while still
  // never overwriting Feishu/MySQL/operator data that already exists.
  const compApplied = applyCompetitorAttrs();
  if (compApplied > 0) sanitizeEnumDefaults();
  fillRequiredKnownDefaults();
  fillRequiredDefaultsFromRenderedFields();
  applyCompetitorBrowseNodeDefault();
  fillRequiredEnumDefaults();
  applySafetyComplianceDefaults();
  ensureRequiredPackageDefaults();
  sanitizeEnumDefaults();
  // 枚举兜底可能把多值数组 collapse 成单标量,最后把必填数组重新补到 minItems
  ensureRequiredArraysMeetMinItems();
  reconcileFieldSourcesWithFormData();
  return changedFormDataKeys(before);
}

// 提交/预校验只送必填字段(2026-06 运营要求):非必填字段 — 尤其竞品/AI 自动填充的
// (如 closure='子母扣' 这类无效枚举值)— 一律不上 Amazon,免得卡校验。
// 结构性非必填字段例外保留,它们承载创建流程语义,删了会破坏对应 flow:
//   - 变种父子:variation_theme / parentage_level / child_parent_sku_relationship
//   - 关联已上架 ASIN:merchant_suggested_asin(被 LISTING_CREATE_OPTIONAL 强制非必填)
//   - GTIN 及豁免:externally_assigned_product_identifier / supplier_declared_has_product_identifier_exemption
//   - 保修:warranty_description(统一的无保修默认值,不从竞品继承)
//   - 图片位:main/other/swatch_product_image_locator*(副图不必填但是运营有意上传的内容)
// 注意:只过滤这里的提交 payload;getConditionallyRequiredFields 的 apiShape 仍看全量。
const SUBMIT_OPTIONAL_STRUCTURAL = new Set([
  "warranty_description", // Creation default also applies when warranty is optional.
  "variation_theme",
  "parentage_level",
  "child_parent_sku_relationship",
  "merchant_suggested_asin",
  "externally_assigned_product_identifier",
  "supplier_declared_has_product_identifier_exemption",
  "list_price"   // 划线价/含税价目表:保留入提交集,供服务端在 our_price 缺失时回灌(报价缺失根治)
]);

function filterAttributesToRequiredForSubmit(attrs) {
  const dropped = [];
  for (const attr of Object.keys(attrs)) {
    if (isAttrRequiredForCreate(attr)) continue;
    // Amazon 真校验报过缺失的字段无条件放行 —— 绕过 LISTING_CREATE_OPTIONAL /
    // PT_SPECIFIC_OPTIONAL 短路,否则这类字段 merge 也救不回,校验永远过不去。
    if (_validationDiscoveredRequired.has(attr)) continue;
    if (SUBMIT_OPTIONAL_STRUCTURAL.has(attr)) continue;
    if (/^(main|other|swatch)_product_image_locator/.test(attr)) continue;
    delete attrs[attr];
    dropped.push(attr);
  }
  if (dropped.length > 0) {
    console.log(`[submit-sanity] 仅传必填 — 跳过 ${dropped.length} 个非必填字段: ${dropped.join(", ")}`);
  }
  return attrs;
}

// 严格只看「您的价格」(our_price),不回落 list_price —— 两者要互相比较时必须用这个。
function ourPriceOnlyValue() {
  const po = state.formData && state.formData.purchasable_offer;
  if (!Array.isArray(po) || !po[0] || !Array.isArray(po[0].our_price)) return null;
  for (const op of po[0].our_price) {
    for (const s of (op && op.schedule) || []) {
      for (const k of ["value_with_tax", "value", "amount"]) {
        if (s && s[k] != null && s[k] !== "") { const n = Number(s[k]); if (!isNaN(n)) return n; }
      }
    }
  }
  return null;
}

// 划线价(list_price)当前值 + 它实际用的数值键(各 PT 不同:value / value_with_tax / amount)
// + 可写回的 item 引用。没填返回 null。
function currentListPriceEntry() {
  const lp = state.formData && state.formData.list_price;
  if (!Array.isArray(lp) || !lp[0]) return null;
  for (const k of ["value_with_tax", "value", "amount"]) {
    if (lp[0][k] != null && lp[0][k] !== "") {
      const n = Number(lp[0][k]);
      if (!isNaN(n)) return { key: k, value: n, item: lp[0] };
    }
  }
  return null;
}

// 当前表单里的「您的价格」(our_price;缺则退看 list_price)。取不到返回 null。
function currentOurPriceValue() {
  const own = ourPriceOnlyValue();
  if (own != null) return own;
  const lp = currentListPriceEntry();
  return lp ? lp.value : null;
}

// 划线价自动联动已撤销(2026-07-27 运营定,当天加当天撤)。
// 曾经在运营改「您的价格」时自动把系统填的划线价带上,配套 BR_LIST_PRICE_INVERTED 硬拦。
// 运营口径:**划线价运营填多少就传多少,不做任何限制** —— 既不拦,系统也不替它改值。
// 这里不留联动函数,免得被当成还在生效。真正的价格守卫(报价必带价 / 价格误上线 /
// 成本×min_markup)是另外三道,一个都没动。

// 售价是否仍是「系统建议价」且运营未确认(价格误上线根治的核心判据)。
// state.autoDefaultPriceValue 由 defaultValueForRequiredAttribute 在每次填默认价时写入;
// 运营改过价 → 现值 ≠ 建议价 → 返回 false;运营在提交确认框点了「确认」→ 置 null → 返回 false。
function priceIsUntouchedSystemDefault() {
  const dv = state.autoDefaultPriceValue;
  if (dv == null) return false;
  const cur = currentOurPriceValue();
  return cur != null && Math.abs(cur - Number(dv)) < 0.005;
}

function buildListingApiPayload(submitSku) {
  return {
    sku: submitSku,
    shopId: state.currentShop?.id || null,
    productType: state.productType,
    marketplaceId: state.marketplaceId,
    issueLocale: defaultLanguageTag(),
    schemaLocale: state.locale,
    requirements: "LISTING",
    // 提交时若售价仍是未确认的系统建议价,带上标记 → 后端二次拦截(前端确认框是第一道)
    priceUnconfirmedDefault: priceIsUntouchedSystemDefault(),
    // 配送意图(2026-07-08):把运营的 FBA/FBM 选择显式告诉后端,后端按站点权威码盖章,
    // 不依赖前端 schema 枚举 —— 根治 AU 因 schema 陈旧静默降级卖家自配送。
    fulfillmentIntent: currentFulfillmentIntent(),
    // 先建链接·不带主图(2026-07-24):勾选后提交端剥掉所有图片属性,建被压制空壳(避免不合规主图
    // 被 Amazon 拒/压制),之后美工补合规图再转正。预校验、AI 修复与提交使用同一口径。
    skipMainImage: !!state.skipMainImage,
    attributes: filterAttributesToRequiredForSubmit(formDataToAttributes())
  };
}

// 当前配送意图:运营配送渠道是 AMAZON_* → FBA;是 DEFAULT/空 → FBM。
function currentFulfillmentIntent() {
  const fa = state.formData?.fulfillment_availability;
  const ch = Array.isArray(fa) && fa[0] ? String(fa[0].fulfillment_channel_code || "") : "";
  return ch.startsWith("AMAZON") ? "FBA" : "FBM";
}

function variationChildrenForSubmit() {
  if (!hasActiveVariationTheme()) return [];
  const parentSku = String(currentVariationParentSku()).trim();
  const seen = new Map();
  const children = [];
  Object.entries(state.variationChildren || {}).forEach(([key, child], index) => {
    const sku = String(child?.sellerSku || "").trim();
    if (!sku) return;
    const dims = Object.values(child.dims || {}).join(" / ") || key;
    const row = `第 ${index + 1} 行 (${dims})`;
    if (sku === parentSku) {
      throw new Error(`${row} 的子 SKU ${sku} 与父 SKU 相同。请修改后再预校验/提交。`);
    }
    if (seen.has(sku)) {
      throw new Error(`${row} 的子 SKU ${sku} 与${seen.get(sku)}重复。每个子体必须使用不同的 seller SKU。`);
    }
    seen.set(sku, row);
    children.push(child);
  });
  return children;
}

// 变体子体数量闸(2026-07-24 放宽):0 个子体仍硬拦;1 个子体是业务长期存在的
// 「父体+1子体」家族(Amazon 接受,只是前台不出现变体切换器),改为运营确认后放行。
// options.confirmSingle=true 才弹确认框 —— 只有 runValidation 真提交入口传 true,
// batchSubmitVariationChildren 里的复检不传,保证一次提交动作只问一次。
function assertVariationChildCount(children, options) {
  // 注意:默认参数别写在签名里,tests 的 function_source 按首个花括号数配对会截断
  const opts = options || {};
  if (!Array.isArray(children) || children.length === 0) {
    throw new Error("变体没有任何子 SKU。请先在变体网格录入子体,再预校验/提交。");
  }
  if (children.length === 1 && opts.confirmSingle) {
    const ok = window.confirm(
      "当前变体只有 1 个子 SKU。\n\n" +
      "Amazon 接受「父体 + 1 个子体」的家族,但前台不会出现可切换的变体选择器。\n\n" +
      "确定按单子体变体继续提交吗?\n\n点「取消」回变体网格补充子体。"
    );
    if (!ok) {
      throw new Error("已取消:变体当前只有 1 个子 SKU,请补充子体后再提交。");
    }
  }
  return children;
}

function childAttrSchema(attr) {
  return state.schemaData?.schema?.properties?.[attr] || null;
}

function variationAtomToAttributeName(atom) {
  const allProps = state.schemaData?.schema?.properties || {};
  const lower = String(atom || "").toLowerCase();
  const candidatesByAtom = {
    color: ["color", "colour", "color_name", "colour_name"],
    colour: ["colour", "color", "colour_name", "color_name"],
    size: ["size", "size_name"],
    style: ["style", "style_name"],
    pattern: ["pattern", "pattern_name"],
    material: ["material", "material_type"],
    scent: ["scent", "scent_name"],
    flavor: ["flavor", "flavour", "flavor_name", "flavour_name"],
    flavour: ["flavour", "flavor", "flavour_name", "flavor_name"]
  };
  const candidates = [lower, ...(candidatesByAtom[lower] || [])];
  for (const key of candidates) {
    if (allProps[key]) return key;
  }
  const normalized = lower.replace(/[^a-z0-9]/g, "");
  return Object.keys(allProps).find((key) => key.toLowerCase().replace(/[^a-z0-9]/g, "") === normalized)
    || Object.keys(allProps).find((key) => key.toLowerCase().endsWith(`_${lower}`))
    || "";
}

function setVariationChildAttr(attrs, attr, value) {
  const schema = childAttrSchema(attr);
  if (!schema || !hasValue(value)) return false;
  const normalized = normalizeTopLevelAttribute(value, schema, state.marketplaceId, defaultLanguageTag());
  if (normalized.length === 0) return false;
  attrs[attr] = normalized;
  return true;
}

function buildVariationChildRelationship(parentSku) {
  return [{
    parent_sku: parentSku,
    child_relationship_type: "variation",
    marketplace_id: state.marketplaceId
  }];
}

// 数量类变体维度(件数/包装数量):Amazon 只收整数。2026-07-09 CYY-curtain 实证:
// NUMBER_OF_ITEMS 被填成 "curtain" → 父体 ACCEPTED、子体 PUBLISH 4000001 被拒
// (子体不经 preview,提交才暴露)。这里是子体维度值进 payload 的唯一入口,统一把关。
function isNumericVariationAtom(atom) {
  return /NUMBER_OF_ITEMS|ITEM_PACKAGE_QUANTITY|UNIT_COUNT|NUMBER_OF/i.test(String(atom || ""));
}

function applyVariationChildDims(attrs, child) {
  for (const [atom, value] of Object.entries(child?.dims || {})) {
    const attr = variationAtomToAttributeName(atom);
    if (!attr) continue;
    let v = value;
    if (isNumericVariationAtom(atom)) {
      const n = Number(String(value).trim());
      if (!Number.isInteger(n) || n <= 0) {
        throw new Error(`子 SKU ${child?.sellerSku || ""} 的「${atom}」维度值“${value}”不是正整数 — ` +
          `数量类维度必须填数字(如 1、2、4),请回变体网格修正后再提交`);
      }
      v = n;  // 以数字类型下发,避免 "2"(字符串)被 Amazon 挑剔
    }
    setVariationChildAttr(attrs, attr, v);
  }
}

function applyVariationChildImages(attrs, child) {
  const images = Array.isArray(child?.images) ? child.images.filter(hasValue).slice(0, 9) : [];
  if (images.length === 0) return;
  setVariationChildAttr(attrs, "main_product_image_locator", images[0]);
  for (let i = 1; i < images.length; i++) {
    setVariationChildAttr(attrs, `other_product_image_locator_${i}`, images[i]);
  }
}

function applyVariationChildOffer(attrs, child) {
  const price = Number(child?.price);
  if (!Number.isFinite(price) || price <= 0) return;
  const currency = defaultCurrencyForMarketplace();
  const poSchema = childAttrSchema("purchasable_offer");
  const po = buildPurchasableOfferDraft(poSchema, price, currency);
  if (po && po.length > 0) attrs.purchasable_offer = po;

  const lpSchema = childAttrSchema("list_price");
  if (lpSchema) {
    const lpProps = lpSchema?.items?.properties || {};
    const numKey = findNumericKey(lpProps) || "value";
    const lp = normalizeTopLevelAttribute(
      [{ marketplace_id: state.marketplaceId, currency, [numKey]: price }],
      lpSchema,
      state.marketplaceId,
      defaultLanguageTag()
    );
    if (lp.length > 0) attrs.list_price = lp;
  }
}

function applyVariationChildQuantity(attrs, child) {
  const quantity = Number(child?.quantity);
  if (!Number.isFinite(quantity) || quantity < 0) return;
  const faSchema = childAttrSchema("fulfillment_availability");
  if (!faSchema) return;
  const existing = Array.isArray(attrs.fulfillment_availability) && attrs.fulfillment_availability[0]
    ? cloneForFieldSource(attrs.fulfillment_availability[0])
    : (defaultFulfillmentAvailabilityValue(faSchema)?.[0] || {});
  const channel = String(existing.fulfillment_channel_code || "");
  if (!channel.startsWith("AMAZON")) {
    existing.quantity = Math.trunc(quantity);
  }
  const fa = normalizeTopLevelAttribute([existing], faSchema, state.marketplaceId, defaultLanguageTag());
  if (fa.length > 0) attrs.fulfillment_availability = fa;
}

function buildVariationChildApiPayload(parentPayload, child) {
  const payload = cloneForFieldSource(parentPayload);
  payload.sku = String(child?.sellerSku || "").trim();
  const attrs = payload.attributes || {};
  attrs.parentage_level = [{ value: "child", marketplace_id: state.marketplaceId }];
  attrs.child_parent_sku_relationship = buildVariationChildRelationship(parentPayload.sku);
  applyVariationChildDims(attrs, child);
  applyVariationChildImages(attrs, child);
  applyVariationChildOffer(attrs, child);
  applyVariationChildQuantity(attrs, child);
  payload.attributes = attrs;
  return payload;
}

function apiResultHasBlockingIssues(result) {
  if (result?.ok !== undefined) return !result.ok;
  return (result?.issues || []).some((i) => String(i?.severity || "").toUpperCase() === "ERROR");
}

function summarizeApiIssues(result) {
  return (result?.issues || [])
    .map((i) => i.message || i.code || i.attributeName)
    .filter(Boolean)
    .slice(0, 3)
    .join("; ");
}

function variationAttributeValue(attributes, name, key = "value") {
  const item = Array.isArray(attributes?.[name]) ? attributes[name][0] : null;
  return String(item?.[key] || "").trim();
}

function variationCatalogAsin(response) {
  const summaries = response?.summaries || response?.data?.summaries || [];
  if (!Array.isArray(summaries)) return "";
  const summary = summaries.find(
    (item) => !item?.marketplaceId || item.marketplaceId === state.marketplaceId
  ) || summaries[0];
  return String(summary?.asin || "").trim();
}

function tagVariationChildIssue(issue, sku) {
  const message = String(issue?.message || issue?.code || "预校验未通过").trim();
  return {
    ...(issue || {}),
    message: `子 SKU ${sku}: ${message}`,
    variationChildSku: sku
  };
}

async function prevalidateVariationChildren(parentPayload, children) {
  const issues = [];
  const fieldIssues = {};
  const results = [];

  for (const child of children) {
    const childPayload = buildVariationChildApiPayload(parentPayload, child);
    // 子字段级条件必填本地复核(2026-07-24):Amazon 预检对这类规则不同步校验,
    // 子体尤甚(2026-07-10 DE 子体 offer 级 90220 同类)。查到缺口按阻断 issue 计入。
    const localGaps = checkConditionalSubRequiredGaps(childPayload.attributes);
    const childResult = await api("POST", "/listing-validate", childPayload);
    const childIssues = (childResult?.issues || []).map(
      (issue) => tagVariationChildIssue(issue, childPayload.sku)
    );
    for (const g of localGaps) {
      childIssues.push(tagVariationChildIssue({
        code: "90220",
        severity: "ERROR",
        message: `条件必填缺失(本地预检):${g.path}`,
        attributeNames: [g.attr]
      }, childPayload.sku));
    }
    if (childResult?.ok === false && childIssues.length === 0) {
      childIssues.push(tagVariationChildIssue({
        code: "CHILD_VALIDATION",
        severity: "ERROR",
        message: "Amazon 未接受该子体"
      }, childPayload.sku));
    }
    issues.push(...childIssues);
    for (const [path, value] of Object.entries(childResult?.fieldIssues || {})) {
      const values = Array.isArray(value) ? value : [value];
      fieldIssues[path] = [...(fieldIssues[path] || []), ...values];
    }
    results.push({ sku: childPayload.sku, result: childResult });
  }

  const hasBlockingIssue = issues.some(
    (issue) => String(issue?.severity || "").toUpperCase() === "ERROR"
  );
  return {
    ok: !hasBlockingIssue && results.every((item) => item.result?.ok !== false),
    mode: "VALIDATION_PREVIEW",
    issues,
    fieldIssues,
    variationChildren: { count: results.length, results }
  };
}

// 只有落在这三个属性上的 ERROR 才是「变体关系本身」出了问题;
// 主图/材质/尺码这类问题跟父子绑定无关,不该把变体流程掐断。
const VARIATION_ROLE_ATTRS = new Set([
  "parentage_level", "child_parent_sku_relationship", "variation_theme"
]);

async function waitForVariationRole(sku, expectedRole, expectedParentSku = "") {
  const maxAttempts = 24;
  const intervalMs = 5000;
  const retryableStatuses = new Set([404, 429, 500, 502, 503, 504]);
  let lastState = "Amazon 尚未返回该 SKU";
  // 跨轮次记住「父子关系已确认」:关系已对上、仅差 ASIN 时目录记录是异步慢,
  // 提交本身已成功 —— 超时不再当失败抛,降级为 pending 成功(2026-07-24)
  let relationshipEverConfirmed = false;

  for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
    try {
      const params = new URLSearchParams({
        sku,
        marketplaceId: state.marketplaceId,
        includedData: "issues,attributes,summaries"
      });
      if (state.currentShop?.id) params.set("shopId", String(state.currentShop.id));
      const response = await api("GET", `/listing-item?${params.toString()}`);
      const attributes = response?.attributes || response?.data?.attributes || {};
      const issues = response?.issues || response?.data?.issues || [];
      // ★ 2026-07-31:原来是「这个 SKU 上有**任何** ERROR 就判定变体关系被拒」。
      //   实证(DEMO-228D-UK DEMO-SKU-f1ea322c 编织手拿包,运营连点 3 次都报「调用失败」):
      //   Amazon 那边其实**全部建成了** —— 父 B0DEMO61BF 的 relationships 里
      //   childSkus 就是那两个子 SKU、两个子体也各自拿到了 ASIN、parentSkus 指回父体,
      //   父子绑得好好的。页面上唯一的真 ERROR 是 [18320] 主图缺失 —— 那是我们
      //   「先建链接、后补图」流程的**预期状态**,跟变体关系毫无关系,却被当成
      //   「Amazon 未接受变体关系」把整条流程掐断了。
      //   另一个被误杀的是刚提交那几秒的「product is not in the catalogue」:
      //   那是 ASIN 还在生成中的过渡态,正是这个轮询该等的东西,却直接抛错不重试
      //   (原来只对 HTTP 404/429/5xx 重试,这是 200 带 issues)。
      //   所以:只有**真的落在变体属性上**的 ERROR 才算变体被拒;过渡态继续等。
      const isVariationIssue = (issue) => {
        const names = issue?.attributeNames || issue?.attributeName || [];
        const list = Array.isArray(names) ? names : [names];
        return list.some((n) => VARIATION_ROLE_ATTRS.has(String(n || "")));
      };
      const stillPropagating = (issue) =>
        /not in the catalog(ue)?|still being created|few hours/i.test(
          String(issue?.message || "")
        );
      const errorIssues = issues.filter(
        (issue) => String(issue?.severity || "").toUpperCase() === "ERROR"
      );
      const blockingIssues = errorIssues.filter(
        (issue) => isVariationIssue(issue) && !stillPropagating(issue)
      );
      if (blockingIssues.length > 0) {
        const summary = summarizeApiIssues({ issues: blockingIssues });
        throw new Error(`Amazon 未接受 SKU ${sku} 的变体关系${summary ? `: ${summary}` : ""}`);
      }
      if (errorIssues.some(stillPropagating)) {
        lastState = `Amazon 目录记录还在生成(${sku})`;
        if (attempt < maxAttempts - 1) {
          await new Promise((resolve) => setTimeout(resolve, intervalMs));
        }
        continue;
      }

      const role = variationAttributeValue(attributes, "parentage_level").toLowerCase();
      const parentSku = variationAttributeValue(
        attributes, "child_parent_sku_relationship", "parent_sku"
      );
      const asin = variationCatalogAsin(response);
      if (role && role !== expectedRole) {
        throw new Error(
          `变体角色冲突(8603):SKU ${sku} 在 Amazon 已是${role === "parent" ? "父体" : "子体"},` +
          `无法按本次${expectedRole === "parent" ? "父体" : "子体"}关系继续提交`
        );
      }
      if (role === "child" && expectedParentSku && parentSku && parentSku !== expectedParentSku) {
        throw new Error(
          `变体归属冲突:SKU ${sku} 在 Amazon 已属于父体 ${parentSku},不能改挂到 ${expectedParentSku}`
        );
      }
      const relationshipConfirmed = role === expectedRole && (
        expectedRole !== "child" || !expectedParentSku || parentSku === expectedParentSku
      );
      if (relationshipConfirmed) relationshipEverConfirmed = true;
      if (role === expectedRole && relationshipConfirmed && asin) {
        return response;
      }
      lastState = relationshipConfirmed
        ? "父子关系已返回,但 Amazon 尚未生成 ASIN/目录记录"
        : (role
            ? `当前角色 ${role}${parentSku ? `,父体 ${parentSku}` : ""}`
            : "Amazon 尚未确认父子角色");
    } catch (error) {
      if (!retryableStatuses.has(error?.statusCode)) throw error;
      lastState = error?.message || lastState;
    }

    if (attempt < maxAttempts - 1) {
      await new Promise((resolve) => setTimeout(resolve, intervalMs));
    }
  }

  if (relationshipEverConfirmed) {
    // 父子关系已在 Amazon 侧确认,只是目录记录/ASIN 生成异步慢 —— 提交本身已成功。
    // 返回 pending 让调用方按「成功+警告」收尾,不再误报「调用失败」(2026-07-24)。
    return { pending: true, sku, message: `SKU ${sku} 父子关系已确认,ASIN 仍在生成中` };
  }
  throw new Error(
    `等待 Amazon 确认 SKU ${sku} 的变体关系超时(${lastState})。` +
    "已停止后续提交,避免父子体被拆开;请稍后重新提交。"
  );
}

async function batchSubmitVariationChildren(result) {
  if (!hasActiveVariationTheme()) return { count: 0, results: [] };
  const children = assertVariationChildCount(variationChildrenForSubmit());
  const parentPayload = buildListingApiPayload(currentVariationParentSku());
  const submitted = [];
  const pendingSkus = [];
  // 父体 pending(角色已确认、仅缺 ASIN)时继续提交子体是安全的:
  // 子体挂靠走 child_parent_sku_relationship.parent_sku,按 SKU 不按 ASIN
  // (见 buildVariationChildRelationship)。
  const parentWait = await waitForVariationRole(parentPayload.sku, "parent");
  if (parentWait?.pending) pendingSkus.push(parentPayload.sku);
  for (const child of children) {
    const childPayload = buildVariationChildApiPayload(parentPayload, child);
    if (!childPayload.sku) continue;
    const childResult = await api("POST", "/listing-submit", childPayload);
    if (apiResultHasBlockingIssues(childResult)) {
      const summary = summarizeApiIssues(childResult);
      const err = new Error(`Parent submitted, but child SKU ${childPayload.sku} failed${summary ? `: ${summary}` : ""}`);
      err.details = childResult;
      throw err;
    }
    submitted.push({
      sku: childPayload.sku,
      submissionId: childResult.submissionId || ""
    });
  }
  const childWaits = await Promise.all(submitted.map((child) =>
    waitForVariationRole(child.sku, "child", parentPayload.sku)
  ));
  for (const wait of childWaits) {
    if (wait?.pending) pendingSkus.push(wait.sku);
  }
  result.variationChildren = { count: submitted.length, results: submitted, pendingSkus };
  return result.variationChildren;
}

async function recordLocalValidationFailure(mode, issues) {
  const submitSku = submitSkuForCurrentFlow();
  if (!submitSku || !state.currentShop?.id || !state.productType || !state.marketplaceId) return;
  try {
    await api("POST", "/listing-validation-log", {
      sku: submitSku,
      shopId: state.currentShop.id,
      productType: state.productType,
      marketplaceId: state.marketplaceId,
      attributes: filterAttributesToRequiredForSubmit(formDataToAttributes()),
      issues: issues || [],
      mode: "LOCAL_VALIDATION"
    });
  } catch (e) {
    console.warn("[listing-history] local validation log skipped:", e?.message || e);
  }
}

function addUniqueItems(target, items) {
  for (const item of items || []) {
    if (item && !target.includes(item)) target.push(item);
  }
}

// ============================================================
// 报错一键上报(2026-07-24):运营撞到过不去的错 → 点一下,错误上下文
// 直达技术接收人飞书(config listing.error_report.receivers,默认演示人员035)+ 落库。
// ============================================================
function offerErrorReport(stage, message, issues) {
  state.lastListingError = { stage, message: String(message || ""), issues: issues || [] };
  let btn = document.getElementById("errorReportBtn");
  if (!btn) {
    const status = $("validateStatus");
    if (!status || !status.parentElement) return;
    btn = document.createElement("button");
    btn.id = "errorReportBtn";
    btn.type = "button";
    btn.style.cssText =
      "margin-left:10px;padding:3px 10px;border:1px solid #f0b4b4;border-radius:6px;" +
      "background:#fff5f5;color:#c0392b;font-size:12px;cursor:pointer;vertical-align:middle;";
    status.parentElement.insertBefore(btn, status.nextSibling);
  }
  btn.disabled = false;
  btn.textContent = "📨 一键报告错误给技术";
  btn.onclick = sendListingErrorReport;
  btn.style.display = "";
}

function hideErrorReportButton() {
  const btn = document.getElementById("errorReportBtn");
  if (btn) btn.style.display = "none";
}

async function sendListingErrorReport() {
  const err = state.lastListingError;
  if (!err) return;
  const btn = document.getElementById("errorReportBtn");
  if (btn) { btn.disabled = true; btn.textContent = "发送中..."; }
  try {
    const res = await api("POST", "/listing-error-report", {
      sku: state.currentSku || "",
      sellerSku: submitSkuForCurrentFlow() || "",
      shopId: state.currentShop?.id || null,
      shopName: state.currentShop?.shopName || "",
      marketplaceId: state.marketplaceId || "",
      productType: state.productType || "",
      stage: err.stage,
      errorText: err.message,
      issues: (err.issues || []).slice(0, 20).map((i) => ({
        code: String(i?.code || ""),
        severity: String(i?.severity || ""),
        message: String(i?.message || "").slice(0, 300)
      }))
    });
    const who = (res.notified || []).join("、");
    toast(
      who ? `已发送给 ${who} 的飞书,请等待处理` : "已记录报错(飞书发送未成功,记录已留存会跟进)",
      who ? "success" : "warning", 8000
    );
    if (btn) btn.textContent = "✓ 已报告";
  } catch (e) {
    toast("报错上报失败:" + e.message, "error");
    if (btn) { btn.disabled = false; btn.textContent = "📨 一键报告错误给技术"; }
  }
}

// 建 listing 成功率徽章(2026-07-24):近30天 我的/全站 提交成功率,挂在顶栏「历史记录」旁。
async function loadListingSuccessStats() {
  try {
    const res = await api("GET", "/listing-success-stats?days=30");
    const fmt = (s) => (s && s.submitTotal
      ? `${Math.round((s.rate || 0) * 1000) / 10}%`
      : "—");
    const detail = (s) => (s && s.submitTotal ? `${s.submitOk}/${s.submitTotal} 次提交成功` : "近30天无提交");
    let badge = document.getElementById("successRateBadge");
    if (!badge) {
      const anchor = $("lookupSkuBtn");
      if (!anchor || !anchor.parentElement) return;
      badge = document.createElement("span");
      badge.id = "successRateBadge";
      badge.style.cssText =
        "margin-right:12px;padding:3px 10px;border-radius:12px;background:#eef7ee;" +
        "border:1px solid #cde8cd;color:#256d29;font-size:12px;cursor:default;";
      anchor.parentElement.insertBefore(badge, anchor);
    }
    const fmtFp = (s) => (s && s.firstPassRate != null
      ? `${Math.round(s.firstPassRate * 1000) / 10}%`
      : "—");
    badge.textContent =
      `📈 建listing(30天) 成功率 我 ${fmt(res.mine)} · 全站 ${fmt(res.all)}` +
      ` · 首过率 ${fmtFp(res.all)}`;
    badge.title =
      `近30天真实提交成功率\n我的:${detail(res.mine)}\n全站:${detail(res.all)}\n` +
      `首过率(SKU 一次预检都没被拦、直接提交成功):我 ${fmtFp(res.mine)} · 全站 ${fmtFp(res.all)}\n` +
      `预检/本地闸拦截:${res.all?.previewBlocked ?? 0} 次(拦下的问题没有伤到成功率)`;
  } catch (e) {
    console.warn("[success-stats] 加载失败(不影响使用):", e?.message || e);
  }
}

function applyCorrectedImageLocators(result, formData, requestAttributes) {
  if (result?.mode !== "VALIDATION_PREVIEW" || !result.correctedImageLocators) return;
  for (const [name, values] of Object.entries(result.correctedImageLocators)) {
    if (!/^(?:main_product_image_locator|swatch_product_image_locator|other_product_image_locator_[1-8])$/.test(name)) continue;
    if (!Array.isArray(values) || !values.length || !values.every(
      item => item && typeof item.media_location === "string" && item.media_location.startsWith("https://")
    )) continue;
    if (unwrapImageUrlAttr(formData[name]) !== unwrapImageUrlAttr(requestAttributes?.[name])) continue;
    formData[name] = JSON.parse(JSON.stringify(values));
  }
}

async function runValidation(mode) {
  const submitSku = submitSkuForCurrentFlow();
  if (!state.productType || !state.marketplaceId || !state.currentSku || !submitSku) {
    toast("请先完成 SKU + Product Type 选择", "warning");
    return null;
  }
  hideErrorReportButton();
  // 线上编辑模式:正式提交走增量 PATCH(/listing-edit),不走全量 PUT(/listing-submit)
  if (mode !== "VALIDATION_PREVIEW" && state.liveEdit) {
    return await saveLiveEdit();
  }
  const status = $("validateStatus");
  let variationChildren = [];

  // === 子体提交前置校验 ===
  // 先干构全部子体捕获维度/offer 级缺失,随后每个子体都走 VALIDATION_PREVIEW。
  // 任一子体失败时不创建父体,避免出现 Amazon 只留下孤立父体的半成品家族。
  if (hasActiveVariationTheme()) {
    try {
      variationChildren = assertVariationChildCount(
        variationChildrenForSubmit(),
        // 单子体确认只在真提交时弹一次;预校验不弹窗,下面用 toast 提示
        { confirmSingle: mode !== "VALIDATION_PREVIEW" }
      );
      if (variationChildren.length === 1 && mode === "VALIDATION_PREVIEW") {
        toast("当前变体只有 1 个子 SKU:Amazon 接受「父+1子」,但前台不会出现变体切换器", "warning", 6000);
      }
      // 先把 offer 级必填默认补上(number_of_items / model_number / is_assembly_required),
      // 再干构子体 —— 让下面的完整性预检看到"提交时的真实形态",且与真实提交一致。
      ensureCountDefaultsForSubmit();
      const dryParent = buildListingApiPayload(currentVariationParentSku());
      const allProps = state.schemaData?.schema?.properties || {};
      // offer 级必填完整性预检(补上面 dry-build 只抓抛错的盲区 → 这里抓"缺必填"):
      // 这几个是变体子体最常漏、漏了必炸 90220 的 offer 级属性(2026-07-10 DE 事故)。
      // isAttrRequiredForCreate 里已含 getConditionallyRequiredFields 的子体上下文 union,
      // 故只在该 PT/站点真的把它判必填时才拦,不会误伤。
      const OFFER_LEVEL_CHILD_REQUIRED = ["number_of_items", "model_number", "is_assembly_required"];
      for (const child of variationChildren) {
        const cp = buildVariationChildApiPayload(dryParent, child);
        const attrs = cp.attributes || {};
        const missing = OFFER_LEVEL_CHILD_REQUIRED.filter(
          (n) => allProps[n] && isAttrRequiredForCreate(n) && !hasValue(attrs[n])
        );
        if (missing.length) {
          throw new Error(`子 SKU ${cp.sku} 缺 offer 级必填: ${missing.join(", ")}(会致 Amazon PUBLISH 报 90220)。请在「所有属性」tab 补齐后重试。`);
        }
      }
    } catch (e) {
      status.textContent = `✗ 子 SKU 预检不通过(未提交 Amazon)`;
      toast(e.message, "error", 9000);
      offerErrorReport("precheck", e.message, []);
      return null;
    }
  }

  // === Business-rule lint BEFORE hitting SP-API ===
  // SP-API VALIDATION_PREVIEW catches schema-level issues but NOT listing
  // quality rules (banned words, title length, ALL-CAPS abuse, etc.). These
  // get the listing suppressed AFTER it's already live. Catching them here
  // saves a round-trip and surfaces problems the moment the operator clicks.
  sanitizeBannedPhrasesInFormData();
  // 主图尺寸规则要读图才知道 —— lint 是同步的,先把尺寸缓存预热好(失败/超时不阻塞)
  await preloadImageDimensionsForLint();
  const businessIssues = lintListingBusinessRules();
  // 必填数组 minItems 守卫:枚举数组自动补齐(运营可改),文案数组不代填、本地拦截
  const minItemsGuard = ensureRequiredArraysMeetMinItems();
  if (minItemsGuard.paddedAttrs.length > 0 && state.schemaData) renderSchemaForm();
  businessIssues.push(...minItemsGuard.issues);
  const blockingBusiness = businessIssues.filter((i) => i.severity === "ERROR");
  if (blockingBusiness.length > 0) {
    state.fieldIssues = businessIssuesToFieldMap(businessIssues);
    renderValidateResult({
      ok: false,
      mode,
      issues: businessIssues,
      fieldIssues: state.fieldIssues
    });
    recordLocalValidationFailure(mode, businessIssues);
    status.textContent = `✗ 业务规则 ${blockingBusiness.length} 项不通过(未提交 Amazon)`;
    toast(`本地校验未通过 — 修正后再提交`, "warning");
    offerErrorReport("lint", status.textContent, blockingBusiness);
    if (state.schemaData) renderSchemaForm();
    return null;
  }

  // 价格误上线守卫(2026-07-01):正式提交前,若售价仍是「系统按成本估算的建议价」且未确认,
  // 弹确认框逼运营核对/改价。切类目/重建表单会把运营改过的价冲回默认价 —— 这道闸把静默失败
  // 变成显式提醒(预校验不拦,只拦真提交)。
  if (mode !== "VALIDATION_PREVIEW" && priceIsUntouchedSystemDefault()) {
    const cur = currentOurPriceValue();
    const okPrice = window.confirm(
      `当前售价 ${cur} 是系统按采购成本估算的「建议价」,尚未手动确认。\n\n` +
      `确定就按 ${cur} 上线吗?\n\n点「取消」回去修改售价(改完再点提交即可)。`
    );
    if (!okPrice) {
      toast("已取消提交,请先修改售价再提交", "warning");
      return null;
    }
    state.autoDefaultPriceValue = null;  // 运营已确认按建议价上线 → 解除本次会话的价格守卫
  }

  status.textContent = `${mode === "VALIDATION_PREVIEW" ? "预校验" : "正式提交"}中...`;
  const busyButton = mode === "VALIDATION_PREVIEW" ? $("runValidateBtn") : $("runSubmitBtn");
  setButtonBusy(busyButton, true);
  try {
    const autoFilledAll = [];
    addUniqueItems(autoFilledAll, ensureCountDefaultsForSubmit());
    addUniqueItems(autoFilledAll, applyRuntimeRequiredDefaults());
    if (autoFilledAll.length > 0 && state.schemaData) renderSchemaForm();

    let result = null;
    // === 子字段级条件必填本地闸(2026-07-24 90220 根治)===
    // VALIDATION_PREVIEW 对 attr 作用域 if/then(如 FBM quantity、color.standardized_values)
    // 和 then.properties 嵌套 required(如 lens.color)大多不做同步校验,一直漏到 PUBLISH
    // 才报 90220。真提交前按 schema 原文严格复核提交 payload,查到缺口当场拦下;
    // 预校验模式不拦(宁可漏判也别误拦)。
    if (mode !== "VALIDATION_PREVIEW") {
      let subGaps = checkConditionalSubRequiredGaps(buildListingApiPayload(submitSku).attributes);
      // 能无判断补上的先补(服务端本来也会补),补完再查一遍 —— 只拦真的需要人的。
      if (subGaps.length > 0) {
        const condFilled = fillConditionalSubRequiredNeutrals(subGaps);
        if (condFilled.length > 0) {
          addUniqueItems(autoFilledAll, condFilled);
          if (state.schemaData) renderSchemaForm();
          subGaps = checkConditionalSubRequiredGaps(buildListingApiPayload(submitSku).attributes);
        }
      }
      if (subGaps.length > 0) {
        result = {
          ok: false,
          mode,
          issues: subGaps.map((g) => ({
            code: "90220",
            severity: "ERROR",
            message: `条件必填缺失(本地预检,未提交 Amazon):${g.path} — 当前取值组合下 schema 规定该子字段必填,PUBLISH 会报 90220`,
            attributeNames: [g.attr]
          })),
          fieldIssues: {}
        };
      }
    }
    if (!result && mode !== "VALIDATION_PREVIEW" && variationChildren.length > 0) {
      status.textContent = "正在逐条预校验子 SKU,通过后才会创建父体...";
      const childPreflight = await prevalidateVariationChildren(
        buildListingApiPayload(submitSku), variationChildren
      );
      if (!childPreflight.ok) result = childPreflight;
    }
    if (!result) {
      for (let attempt = 0; attempt < 3; attempt++) {
        const payload = buildListingApiPayload(submitSku);
        const requestForm = state.formData;
        result = await api("POST", mode === "VALIDATION_PREVIEW" ? "/listing-validate" : "/listing-submit", payload);
        // 渠道码自愈(2026-06-12):服务端预检中换过 FBA 渠道码时,把终值同步回表单,
        // 保证后续正式提交与表单显示一致(刷新 UI 由下方 renderSchemaForm 顺带完成)
        if (result.correctedFulfillmentChannel) {
          const fa = state.formData.fulfillment_availability;
          if (Array.isArray(fa) && fa[0] && typeof fa[0] === "object") {
            fa[0].fulfillment_channel_code = result.correctedFulfillmentChannel;
          }
        }
        if (state.formData === requestForm && result.sku === submitSkuForCurrentFlow()
          && payload.shopId === state.currentShop?.id && payload.marketplaceId === state.marketplaceId
          && payload.productType === state.productType) {
          applyCorrectedImageLocators(result, state.formData, payload.attributes);
        }
        state.fieldIssues = result.fieldIssues || {};
        mergeValidationIssuesIntoRequired(result);
        const autoFilled = applyRuntimeRequiredDefaults();
        addUniqueItems(autoFilledAll, autoFilled);
        const shouldRetry =
          mode === "VALIDATION_PREVIEW"
          && attempt < 2
          && autoFilled.length > 0
          && extractMissingRequiredFromIssues(result.issues).size > 0;
        if (!shouldRetry) break;
        if (state.schemaData) renderSchemaForm();
        status.textContent = `已自动补齐 ${autoFilled.join("、")}，正在重新预校验...`;
      }
    }
    if (
      mode === "VALIDATION_PREVIEW"
      && variationChildren.length > 0
      && !apiResultHasBlockingIssues(result)
    ) {
      status.textContent = "父体预校验通过,正在逐条预校验子 SKU...";
      const childPreview = await prevalidateVariationChildren(
        buildListingApiPayload(submitSku), variationChildren
      );
      result = {
        ...result,
        ok: childPreview.ok,
        issues: [...(result.issues || []), ...(childPreview.issues || [])],
        fieldIssues: {
          ...(result.fieldIssues || {}),
          ...(childPreview.fieldIssues || {})
        },
        variationChildren: childPreview.variationChildren
      };
    }
    state.fieldIssues = result.fieldIssues || {};
    // SP-API 实际校验比探针更精,有些字段(如 unit_count)只在 attributes 填了之后才被
    // Amazon 标为必填(条件性 required,空探针触不到 → schema_cache.py 探针漏)。把校验里
    // 90220 / MISSING_ATTRIBUTE 的字段反写进 amazonRequired,确保:
    //   ① 必填 filter 能看到字段(否则 computeGroupedFields 把它过滤掉,DOM 不渲染,
    //      用户"回去填没有这个字段"),② tab 红点徽章正确,③ 下一步 gate 下次拦截,
    //   ④ 点校验报错路径 focusField 能定位 group。
    mergeValidationIssuesIntoRequired(result);
    // merge 后 amazonRequired 扩了 → 重跑 setIfRequiredAttr 块,让新发现的必填(unit_count
    // / number_of_items 等)拿到 init 时同样的默认值。否则用户点报错链接回到表单,字段
    // 即便可见也是空的,而 unit_count 这种 [{value, type:{value}, marketplace_id}] 嵌套
    // 结构手填很难,体验非常差。
    renderValidateResult(result);
    if (autoFilledAll.length > 0) {
      // 提醒用户哪些字段被自动补了默认值,避免他们点报错链接回到表单看到字段有值的疑惑。
      toast(`已自动补齐默认值:${autoFilledAll.join("、")}`, "info");
    }
    const resultOk = result.ok !== undefined
      ? !!result.ok
      : !(result.issues || []).some((i) => String(i?.severity || "").toUpperCase() === "ERROR");
    if (resultOk) {
      // For a real submission, show submissionId + a one-click "查询 listing 状态"
      // button so the operator can see ASIN/status without leaving the workshop.
      if (mode !== "VALIDATION_PREVIEW" && result.submissionId) {
        if (hasActiveVariationTheme()) status.textContent = "Amazon 正在确认父子关系...";
        const childSubmitSummary = await batchSubmitVariationChildren(result);
        const _pendingSkus = childSubmitSummary.pendingSkus || [];
        if (_pendingSkus.length > 0) {
          toast(
            `提交已成功,但 ${_pendingSkus.join("、")} 的 ASIN 仍在生成中(Amazon 目录异步慢)` +
            ",稍后点「查询 listing 状态」核对",
            "warning", 12000
          );
        } else if (childSubmitSummary.count > 0) {
          toast(`已确认 ${childSubmitSummary.count} 个子 SKU 的变体关系`, "success");
        }
        renderSubmitSuccessPanel(result);
        // 真提交成功 → 草稿使命结束,删掉。留着只会在下次建同一个 SKU 时
        // 冒出一条早已过时的提示,劝人恢复一份已经发出去的稿子。
        // ★ 只在真提交后删,预校验(VALIDATION_PREVIEW)不删 —— 预校验不过还要接着改。
        try { clearDraft(state.currentShop?.id, state.currentSku); } catch { /* 忽略 */ }
      }
      $("runSubmitBtn").disabled = false;
      status.textContent = `✓ ${mode === "VALIDATION_PREVIEW" ? "预校验通过" : "提交成功"}`;
      toast(`${mode === "VALIDATION_PREVIEW" ? "预校验" : "提交"}通过`, "success");
    } else {
      $("runSubmitBtn").disabled = true;
      status.textContent = `✗ ${result.issues?.length || 0} 个问题需要解决`;
      toast(`存在 ${result.issues?.length || 0} 个问题,见下方明细`, "warning");
      offerErrorReport(mode === "VALIDATION_PREVIEW" ? "preview" : "submit",
        status.textContent, result.issues || []);
    }
    // Re-render form so issues appear inline
    if (state.schemaData) renderSchemaForm();
    setButtonBusy(busyButton, false);
    return result;
  } catch (error) {
    status.textContent = "调用失败:" + error.message;
    toast("调用失败:" + error.message, "error");
    offerErrorReport("exception", error.message, []);
    // Dump Amazon's full error envelope into the issues panel so the operator
    // can see the specific attribute that failed (Amazon 400s often only put
    // the actionable info in errors[].details, which the top-line message hides).
    if (error.details) {
      try {
        const envelope = error.details || {};
        const amazonErr = envelope.details || envelope;
        const sentPayload = envelope.sentPayload;
        const sentMode = envelope.sentMode;
        const amazonText = typeof amazonErr === "string" ? amazonErr : JSON.stringify(amazonErr, null, 2);
        const panel = $("validateResult");
        if (panel) {
          panel.innerHTML = "";
          const wrap = el("div", { class: "sp-api-error-dump" }, [
            el("div", { class: "sp-api-error-title" }, `Amazon 原始错误响应 (mode=${sentMode || "PUBLISH"}):`),
            el("pre", { class: "sp-api-error-body" }, amazonText.length < 4000 ? amazonText : amazonText.slice(0, 4000) + "\n... (截断)")
          ]);
          // When Amazon refuses with empty details, the only diagnostic left is
          // the exact wire payload we sent. Render it as a collapsible block so
          // operator can spot bad fields (wrong enum value, empty arrays, etc.).
          if (sentPayload) {
            const payloadText = JSON.stringify(sentPayload, null, 2);
            const details = el("details", { class: "sp-api-payload-details", open: !amazonText || amazonText.length < 80 });
            details.appendChild(el("summary", { class: "sp-api-payload-summary" },
              `▼ 实际发送的 payload(${sentPayload.attributes ? Object.keys(sentPayload.attributes).length : "?"} 个 attributes) — 点击展开/收起`));
            details.appendChild(el("pre", { class: "sp-api-error-body" },
              payloadText.length < 12000 ? payloadText : payloadText.slice(0, 12000) + "\n... (截断,完整在 nodemon terminal [debug-submit])"));
            wrap.appendChild(details);
          }
          panel.appendChild(wrap);
        }
        console.error("[submit-error] amazon response:", amazonErr);
        if (sentPayload) console.error("[submit-error] sent payload:", sentPayload);
      } catch (e) {
        console.warn("[submit-error] failed to render details:", e.message);
      }
    }
    setButtonBusy(busyButton, false);
    return null;
  }
}

// Render a "提交成功" panel below the submit button after a real submission,
// with a "查询 listing 状态" button that polls /api/listing-item until ASIN
// is assigned (or until the operator gives up).
function renderSubmitSuccessPanel(result) {
  const wrap = $("validateResult");
  // Prepend a success card before any other content
  const card = el("div", { class: "submit-success-card" }, [
    el("div", { class: "submit-success-title" }, "🎉 提交成功 — Amazon 已接收"),
    el("div", { class: "submit-success-meta" }, [
      el("span", { class: "submit-meta-label" }, "Submission ID:"),
      el("code", { class: "submit-meta-val" }, result.submissionId)
    ]),
    result.record?.id ? el("div", { class: "submit-success-meta" }, [
      el("span", { class: "submit-meta-label" }, "本地记录:"),
      el("code", { class: "submit-meta-val" }, `#${result.record.id} · ${result.record.shopName || state.currentShop?.shopName || "当前店铺"}`)
    ]) : null,
    el("div", { class: "submit-success-hint" },
      "Amazon 正在异步处理。通常 5-15 分钟可在「管理所有库存」看到,30 分钟左右出现在前台 detail page。"),
    (result.variationChildren?.pendingSkus || []).length > 0 ? el("div", {
      class: "submit-success-hint", style: { color: "#d97706" }
    }, `⚠ ${result.variationChildren.pendingSkus.join("、")} 的父子关系已确认,ASIN 仍在生成中(目录异步)— 可点下方「查询 listing 状态」跟进`) : null,
    el("div", { class: "submit-success-actions" }, [
      el("button", {
        class: "btn-primary", type: "button",
        onClick: (e) => { e.preventDefault(); pollListingStatus(result.sku); }
      }, "🔍 查询 listing 状态"),
      el("a", {
        class: "btn-secondary", type: "button",
        href: sellerCentralInventoryUrl(),
        target: "_blank",
        rel: "noreferrer"
      }, "↗ 打开 Seller Central 库存")
    ]),
    el("div", { class: "submit-status-result", id: "submitStatusResult" })
  ]);
  wrap.insertBefore(card, wrap.firstChild);
}

function sellerCentralInventoryUrl() {
  // UK / DE marketplace IDs map to different Seller Central hosts
  const hostByMp = {
    "A1F83G8C2ARO7P": "https://sellercentral.amazon.co.uk",
    "A1PA6795UKMFR9": "https://sellercentral.amazon.de",
    "A13V1IB3VIYZZH": "https://sellercentral.amazon.fr",
    "APJ6JRA9NG5V4": "https://sellercentral.amazon.it",
    "A1RKKUPIHCS9HS": "https://sellercentral.amazon.es",
    "ATVPDKIKX0DER": "https://sellercentral.amazon.com"
  };
  const host = hostByMp[state.marketplaceId] || "https://sellercentral.amazon.co.uk";
  return `${host}/inventory?searchKeyword=${encodeURIComponent(submitSkuForCurrentFlow())}`;
}

async function pollListingStatus(sku) {
  const out = $("submitStatusResult");
  if (!out) return;
  out.innerHTML = "查询中...";
  try {
    const params = new URLSearchParams({
      sku,
      marketplaceId: state.marketplaceId,
      shopId: state.currentShop?.id || "",
      includedData: "summaries,issues,attributes"
    });
    const res = await api("GET", `/listing-item?${params.toString()}`);
    const summaries = res.summaries || res.data?.summaries || [];
    const asin = summaries[0]?.asin || res.asin || "(未分配)";
    const status = res.status || summaries[0]?.status?.[0] || "(查询中)";
    const issues = res.issues || res.data?.issues || [];
    out.innerHTML = "";
    out.appendChild(el("div", { class: "submit-status-line" }, [
      el("strong", {}, "ASIN: "), el("code", {}, asin)
    ]));
    out.appendChild(el("div", { class: "submit-status-line" }, [
      el("strong", {}, "状态: "), el("span", {}, String(status))
    ]));
    if (issues.length > 0) {
      out.appendChild(el("div", { class: "submit-status-line", style: { color: "#d97706" } },
        `⚠ ${issues.length} 条 issues — 详见 Seller Central`));
    } else {
      out.appendChild(el("div", { class: "submit-status-line", style: { color: "#16a34a" } },
        "✓ 暂无 issues"));
    }
  } catch (e) {
    out.innerHTML = `查询失败: ${e.message}(Amazon 通常需要 1-5 分钟才能查到,稍后重试)`;
  }
}

// Friendly explanations for common Amazon error codes — Amazon's default
// messages are often vague ("商品详情不够完整..."). Tell the operator what to
// actually DO instead.
const ISSUE_CODE_HINTS = {
  "8560": "这是 Amazon SP-API 的商品身份预校验，不是本地后台异常。当前如果没有真实 EAN/UPC，会按“无编码新建 ASIN + GTIN 豁免”提交。\n" +
          "  ① 若要复制/关联已上架同款，点「从现有商品复制」带入竞品 ASIN 后重新预校验\n" +
          "  ② 若要新建 ASIN，需要品牌/类目已通过 Brand Registry GTIN 豁免\n" +
          "  ③ 临时方案是在「外部产品 ID」填真实 EAN-13 / UPC-12",
  "5461": "这是 Amazon 的“品牌新建 ASIN 权限”拦截，不是普通品牌枚举填错。常见原因:\n" +
          "  ① 当前 SP-API 校验用的 sellerId 不是你手动进 Seller Central 的那个店铺\n" +
          "  ② 该店铺能编辑/跟卖现有 ASIN，但没有权限为这个品牌创建全新 ASIN\n" +
          "  ③ Seller Central 手工页可能走了品牌审批/草稿上下文，SP-API 必须先通过同一个审批\n" +
          "处理:确认店铺选对；按 Amazon 返回的 approvalrequest 链接申请 create_asin；或填真实 EAN/UPC/GTIN；或关联已有 ASIN。",
  "90244": "字段值不在 Amazon 认可的列表里。请从下拉选可选项,不要手填英文名。",
  "90220": "字段必填但缺失。",
  "99022": "字段值的子项不够,通常是数组/嵌套结构里某个值为空。",
  "100095": "字段值不在 Amazon 接受范围。常见原因:中文/自造词混进了英文站点字段(本地校验现已提前拦截中文值)。点左侧字段名定位,改成英文有效值或清空后重新校验。",
  "18367": "Amazon 已把商品识别为另一个 Product Type。目标类目的字段和允许值可能不同,请先切换到 Amazon 建议的类目,再按新表单重新校验。"
};

function recommendedProductTypeFromIssue(issue) {
  if (String(issue?.code || "") !== "18367" || !Array.isArray(_ptListCache)) return null;
  const names = String(issue?.message || "").toUpperCase().match(/\b[A-Z][A-Z0-9_]{2,}\b/g) || [];
  const mentioned = new Set(names);
  const current = String(state.productType || "").toUpperCase();
  return _ptListCache.find((pt) => {
    const name = String(pt?.name || "").toUpperCase();
    return name && name !== current && mentioned.has(name);
  }) || null;
}

function rawIssuePath(issue) {
  return issue.fieldPath || (issue.attributeNames && issue.attributeNames[0]) || issue.attributeName || "_global";
}

// 8560 在"无 GTIN 新建 ASIN"路径下,有两种真身(2026-07-09 PHQ26X0009 实证):
// a) attributeNames 带具体字段(如 color/department/size)= Amazon 缺"区分属性"来生成
//    商品身份指纹(服装族豁免建 ASIN 的业务必填,schema 不标) → 必须如实显示缺哪些,
//    否则运营会误以为是豁免没生效(豁免其实是好的);
// b) attributeNames 为空 = 真的是身份问题(无 ASIN / 无 GTIN / 品牌未豁免)。
function issue8560MissingAttrs(issue) {
  const names = Array.isArray(issue?.attributeNames) ? issue.attributeNames.filter(Boolean) : [];
  // 排除纯身份类字段名,剩下的就是"缺的区分属性"
  return names.filter((n) => !/product_identifier|external|asin|gtin/i.test(String(n)));
}

function displayIssuePath(issue) {
  if (String(issue.code || "") === "8560" && !formHasValidExternalProductId()) {
    const missing = issue8560MissingAttrs(issue);
    if (missing.length > 0) return `缺区分属性: ${missing.join(" / ")}`;
    return "商品身份 / ASIN 或 GTIN";
  }
  return rawIssuePath(issue);
}

const GTIN_EXEMPTION_REQUESTS_KEY = "listing.gtinExemption.requests";

function canUseGtinExemptionForCurrentFlow() {
  return !formHasValidExternalProductId()
    && !normalizeAsinCandidate(state.copyExistingAsin)
    && Boolean(state.schemaData?.schema?.properties?.supplier_declared_has_product_identifier_exemption);
}

function isGtinExemptionIdentityIssue(issue) {
  // 8560 带具体缺失字段(color/department/size 等)= 缺区分属性,不是豁免问题 ——
  // 此时不显示"提交 GTIN 豁免申请"按钮(2026-07-09 运营定版:只提示缺什么,让运营去补)。
  return String(issue?.code || "") === "8560"
    && issue8560MissingAttrs(issue).length === 0
    && canUseGtinExemptionForCurrentFlow();
}

function gtinExemptionRequestKey() {
  const submitSku = submitSkuForCurrentFlow();
  if (!submitSku || !state.marketplaceId || !state.productType) return "";
  return [
    state.currentShop?.id || "_",
    state.marketplaceId,
    state.productType,
    submitSku
  ].join(":");
}

function readGtinExemptionRequests() {
  try {
    const raw = localStorage.getItem(GTIN_EXEMPTION_REQUESTS_KEY);
    const parsed = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

function currentBrandForGtinExemption() {
  const raw = state.formData?.brand;
  const item = Array.isArray(raw) ? raw[0] : raw;
  if (item && typeof item === "object") {
    return String(item.value || item.name || item.displayName || "").trim();
  }
  return String(item || "").trim();
}

function getGtinExemptionRequest() {
  const key = gtinExemptionRequestKey();
  if (!key) return null;
  return readGtinExemptionRequests()[key] || null;
}

function saveGtinExemptionRequest(issue) {
  const key = gtinExemptionRequestKey();
  if (!key) return null;
  const submitSku = submitSkuForCurrentFlow();
  const request = {
    sku: submitSku,
    sourceSku: state.currentSku,
    shopId: state.currentShop?.id || null,
    shopName: state.currentShop?.shopName || "",
    marketplaceId: state.marketplaceId,
    productType: state.productType,
    brand: currentBrandForGtinExemption(),
    issueCode: String(issue?.code || "8560"),
    issueMessage: String(issue?.message || ""),
    requestedAt: new Date().toISOString(),
    requestedBy: state.me?.username || state.me?.name || ""
  };
  const all = readGtinExemptionRequests();
  all[key] = request;
  localStorage.setItem(GTIN_EXEMPTION_REQUESTS_KEY, JSON.stringify(all));
  state.gtinExemptionRequest = request;
  return request;
}

async function recordGtinExemptionRequestHistory(request, issue) {
  if (!request?.sku || !state.currentShop?.id || !state.productType || !state.marketplaceId) return;
  try {
    await api("POST", "/listing-validation-log", {
      sku: request.sku,
      shopId: state.currentShop.id,
      productType: state.productType,
      marketplaceId: state.marketplaceId,
      attributes: filterAttributesToRequiredForSubmit(formDataToAttributes()),
      issues: [{
        code: request.issueCode || "8560",
        severity: "WARNING",
        message: `GTIN exemption request recorded locally. ${issue?.message || ""}`.trim(),
        attributeNames: ["supplier_declared_has_product_identifier_exemption"]
      }],
      mode: "GTIN_EXEMPTION_REQUEST"
    });
  } catch (e) {
    console.warn("[listing-history] GTIN exemption request log skipped:", e?.message || e);
  }
}

function renderGtinExemptionRequestPanel(request) {
  const wrap = $("validateResult");
  if (!wrap) return;
  wrap.innerHTML = "";
  const when = request?.requestedAt ? new Date(request.requestedAt).toLocaleString() : "";
  wrap.appendChild(el("div", {
    class: "stage-empty",
    style: {
      alignItems: "flex-start",
      textAlign: "left",
      color: "#14532d",
      background: "#f0fdf4",
      border: "1px solid #86efac"
    }
  }, [
    el("div", { style: { fontWeight: "700", marginBottom: "6px" } }, "已记录 GTIN 豁免申请"),
    el("div", {}, `SKU ${request?.sku || "-"} · Product Type ${request?.productType || "-"}${request?.brand ? ` · 品牌 ${request.brand}` : ""}`),
    when ? el("div", { style: { marginTop: "4px", color: "#166534" } }, `登记时间: ${when}`) : null,
    el("div", { style: { marginTop: "8px", color: "#166534" } },
      "如果 Seller Central / Brand Registry 已经提交并通过豁免，可以继续点“真实提交到亚马逊”。如果 Amazon 仍返回 8560，需要等待豁免生效或填写真实 EAN/UPC。")
  ]));
}

function submitGtinExemptionRequest(issue) {
  if (!isGtinExemptionIdentityIssue(issue)) {
    toast("当前问题不适合走 GTIN 豁免申请，请先检查 ASIN / EAN / UPC。", "warning");
    return;
  }
  const request = saveGtinExemptionRequest(issue);
  if (!request) {
    toast("缺少 SKU / 店铺 / Product Type，无法登记 GTIN 豁免申请。", "warning");
    return;
  }
  clearFieldIssuesByCode("8560");
  if (state.schemaData) renderSchemaForm();
  renderGtinExemptionRequestPanel(request);
  const submitBtn = $("runSubmitBtn");
  if (submitBtn) submitBtn.disabled = false;
  const status = $("validateStatus");
  if (status) status.textContent = "已登记 GTIN 豁免申请，可在申请通过后继续正式提交";
  recordGtinExemptionRequestHistory(request, issue);
  toast("已登记 GTIN 豁免申请，并允许继续提交。", "success");
}

// —— AI 自动修复(2026-07-21)——
// 闭环:把当前 payload 发后端 → 后端读 Amazon 报错 + schema 让 MiniMax 补被点名字段 →
// VALIDATION_PREVIEW 复核 → 回传修复建议。前端只负责把修好的值写回表单 + 自动复检。
// 只改被 Amazon 点名且不受保护(报价/身份/配送/父体…)的属性;后端默认关(灰度闸)。
function renderAutoRepairBar() {
  const btn = el("button", {
    class: "issue-action-btn", type: "button",
    style: { background: "#4f46e5", color: "#fff", borderColor: "#4f46e5", fontWeight: "600" }
  }, "🔧 AI 自动修复");
  btn.addEventListener("click", () => runAutoRepair(btn));
  return el("div", {
    style: {
      marginBottom: "10px", padding: "10px 12px", background: "#eef2ff",
      border: "1px solid #c7d2fe", borderRadius: "8px",
      display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap"
    }
  }, [
    el("span", { style: { fontSize: "12.5px", color: "#3730a3", flex: 1, minWidth: "200px" } },
      "试验:让 AI 读 Amazon 报错 + 该类目 schema,自动补被点名的字段(不碰报价/身份/配送),补完自动复检。"),
    btn
  ]);
}

async function runAutoRepair(btnEl) {
  const submitSku = (typeof submitSkuForCurrentFlow === "function") ? submitSkuForCurrentFlow() : state.currentSku;
  if (!submitSku || !state.productType || !state.marketplaceId) {
    toast("请先完成 SKU / 类目选择", "warning"); return;
  }
  const orig = btnEl.textContent;
  btnEl.disabled = true; btnEl.textContent = "🔧 AI 修复中…";
  try {
    const payload = buildListingApiPayload(submitSku);
    const r = await api("POST", "/listing-autorepair", payload);
    if (r && r.needRepair === false) { toast("校验已通过,无需修复", "success"); return; }
    const fixes = (r && r.appliedFixes) || {};
    // 防御:后端只应返回顶层基名;任何含 . [ / 的装饰路径键都跳过,绝不让它经 setValueAtPath
    // 解析路径写进嵌套字段(如把值写进 purchasable_offer[0].our_price 报价)。
    const keys = Object.keys(fixes).filter((k) => !/[.\[\/]/.test(k));
    for (const attr of keys) {
      try { setValueAtPathFromSource(attr, fixes[attr].after, "autorepair", "AI自动修复"); }
      catch (e) { try { state.formData[attr] = fixes[attr].after; } catch (_) {} }
    }
    if (keys.length && state.schemaData) renderSchemaForm();
    const skipped = (r && r.protectedSkipped) || [];
    let msg = keys.length ? `AI 补了 ${keys.length} 个字段:${keys.join("、")}` : "AI 没能自动补出可用值";
    if (skipped.length) msg += `;${skipped.length} 个受保护字段(${skipped.join("、")})需人工处理`;
    toast(msg, keys.length ? "success" : "warning", 7000);
    if (keys.length) await runValidation("VALIDATION_PREVIEW");
  } catch (e) {
    if (e && e.statusCode === 409) toast("自动修复功能未开启(需管理员在配置里打开)", "warning", 6000);
    else toast("自动修复失败: " + ((e && e.message) || e), "error", 6000);
  } finally {
    btnEl.disabled = false; btnEl.textContent = orig;
  }
}

function renderValidateResult(result) {
  const wrap = $("validateResult");
  wrap.innerHTML = "";
  const issues = result.issues || [];
  if (issues.length === 0) {
    wrap.appendChild(el("div", { class: "stage-empty" }, "✓ 没有发现问题"));
    return;
  }
  // 只在有「非本地 business-lint 的 Amazon ERROR」时给自动修复入口:
  // 纯本地规则(商标/标题超长/ALL-CAPS,categories 含 BUSINESS_RULE)时 runValidation 根本没到
  // Amazon,自动修复(只读 VALIDATION_PREVIEW)对它无能为力,显示了点下去会误报「已通过」。
  if (issues.some((i) => String(i.severity || "").toUpperCase() === "ERROR"
      && !((i.categories || []).includes("BUSINESS_RULE")))) {
    wrap.appendChild(renderAutoRepairBar());
  }
  for (const issue of issues) {
    const attrPath = rawIssuePath(issue);
    const displayPath = displayIssuePath(issue);
    const recommendedProductType = recommendedProductTypeFromIssue(issue);
    let hint = ISSUE_CODE_HINTS[issue.code];
    if (recommendedProductType) {
      hint = `Amazon 已把 ${state.productType || "当前类目"} 改判为 ${recommendedProductType.name}。` +
        "目标类目的允许值列表不同;请先切换类目,再按新下拉填写。当前 90244 很可能是继续使用旧类目字段导致的。";
    }
    // 8560 带具体缺失字段时(如服装族缺 color/department/size):只提示缺什么让运营去补,
    // 不出现任何豁免话术/豁免按钮(2026-07-09 运营定版;通用 GTIN 话术曾致误判豁免没生效)。
    const missing8560 = String(issue.code || "") === "8560" ? issue8560MissingAttrs(issue) : [];
    if (missing8560.length > 0) {
      const zh = { color: "颜色(如 Multicoloured)", department: "部门(如 Unisex)", size: "尺码(如 One Size)" };
      hint = `缺 ${missing8560.length} 个字段,补上即可通过:${missing8560.map((n) => zh[n] || n).join("、")}。\n` +
        `点下方按钮直接跳到对应字段填写,填完重新预校验。`;
    }
    // 8560 配合"从现有商品复制":如果有候选 ASIN,放一个一键按钮,点了直接关联,不用绕到链接里。
    const mergeAsin = String(issue.code || "") === "8560" && missing8560.length === 0 ? referenceAsinForCurrentSku() : "";
    const showGtinExemptionAction = isGtinExemptionIdentityIssue(issue);
    const existingGtinRequest = showGtinExemptionAction ? getGtinExemptionRequest() : null;
    const row = el("div", {
      class: `validate-issue-row ${issue.severity === "ERROR" ? "error" : "warning"}`
    }, [
      el("span", {
        class: "path",
        onClick: () => focusField(attrPath)
      }, displayPath),
      el("div", { style: { flex: 1 } }, [
        issue.code ? el("span", { class: "code", style: { marginRight: "8px" } }, `[${issue.code}]`) : null,
        issue.message || "",
        hint ? el("div", {
          style: {
            marginTop: "6px", padding: "8px 10px",
            background: "#fff8e1", border: "1px solid #ffb800",
            borderRadius: "6px", fontSize: "12px",
            whiteSpace: "pre-line", color: "#7a5c00"
          }
        }, `💡 ${hint}`) : null,
        // 缺区分属性:每个缺失字段一个「去补填」按钮,点击直接定位(自动切「所有属性」视图)
        ...missing8560.map((name, mi) => el("button", {
          class: "issue-action-btn",
          type: "button",
          style: { marginLeft: mi > 0 ? "8px" : "0" },
          onClick: () => { setStage("form"); setTimeout(() => focusField(name), 150); }
        }, `去补填 ${name}`)),
        recommendedProductType ? el("button", {
          class: "issue-action-btn",
          type: "button",
          onClick: () => {
            if (!window.confirm(`切换到 ${recommendedProductType.name} 会按新类目重新加载表单,是否继续?`)) return;
            selectProductType(recommendedProductType);
          }
        }, `切换到 ${recommendedProductType.name}`) : null,
        mergeAsin ? el("button", {
          class: "issue-action-btn",
          type: "button",
          onClick: () => useExistingAsinForListing(mergeAsin)
        }, `使用现有 ASIN ${mergeAsin} 后重试`) : null,
        showGtinExemptionAction ? el("button", {
          class: "issue-action-btn",
          type: "button",
          style: { marginLeft: mergeAsin ? "8px" : "0" },
          onClick: () => submitGtinExemptionRequest(issue)
        }, existingGtinRequest ? "已提交 GTIN 豁免申请，继续" : "提交 GTIN 豁免申请并继续") : null,
        existingGtinRequest ? el("div", {
          style: {
            marginTop: "6px",
            fontSize: "12px",
            color: "#166534"
          }
        }, `已登记: ${new Date(existingGtinRequest.requestedAt).toLocaleString()}`) : null
      ])
    ]);
    wrap.appendChild(row);
  }
}

function focusField(path) {
  // 兼容 SP-API 的几种 attributeNames 写法(参考 extractMissingRequiredFromIssues 注释)。
  const rawHead = String(path || "").replace(/^\/+/, "").split(/[.\[\/]/)[0];
  const name = rawHead.replace(/\[\d+\]/g, "");
  if (state.schemaData) {
    let groups = computeGroupedFields(state.schemaData);
    let target = groups.find((g) => g.fields.some((f) => f.name === name));
    // 当前 attrFilter(默认「必填」)可能把目标字段过滤掉了 — 比如校验报错说 unit_count
    // 缺失,但 unit_count 不在 amazonRequired 里(已经被 mergeValidationIssuesIntoRequired
    // 兜底反写,正常情况下这里直接命中)。极端情况(字段连 schema.properties 都没有)
    // 仍然找不到,就切到「所有」,至少让操作员能在其它/全字段视图里找到它。
    if (!target && state.attrFilter !== "all") {
      state.attrFilter = "all";
      const radio = document.querySelector('input[name="attrFilter"][value="all"]');
      if (radio) radio.checked = true;
      groups = computeGroupedFields(state.schemaData);
      target = groups.find((g) => g.fields.some((f) => f.name === name));
    }
    if (target) {
      state.groupActive = target.name;
      renderSchemaForm();
    }
  }
  setStage("form");
  setTimeout(() => {
    const copyPath = String(path).replace(/\.(\d+)\.value$/, "[$1]");
    const copyInput = document.querySelector(`[data-copy-field-path="${CSS.escape(copyPath)}"]`)
      || document.querySelector(`[data-copy-field-path="${CSS.escape(path)}"]`)
      || document.querySelector(`[data-copy-field-path="${CSS.escape(copyPath + ".value")}"]`)
      || (name === "product_description" ? document.querySelector('[data-copy-field-path="product_description"]') : null);
    if (copyInput) {
      copyInput.scrollIntoView({ behavior: "smooth", block: "center" });
      copyInput.focus();
      return;
    }
    const node = document.querySelector(`[data-field-path="${CSS.escape(path)}"]`)
      || document.querySelector(`[data-field-path^="${CSS.escape(name)}"]`);
    if (node) {
      node.scrollIntoView({ behavior: "smooth", block: "center" });
      const input = node.querySelector(".field-input");
      if (input) input.focus();
    }
  }, 100);
}

// ============================================================
// Competitor fetch
// ============================================================
// 2026-06-12 用户定版:竞品抓取站点恒跟随当前店铺,不再提供手动切换 chips
// (此前 chips + 文案库链接站点会把 DE 店铺的竞品抓到 US 站)。这里只渲染一个
// 只读站点徽标,让运营知道会查哪个站。
function renderCompetitorCountryChips() {
  const row = $("competitorCountryRow");
  if (!row) return;
  const shopCountry = countryForCurrentShop();
  state.competitorCountry = null; // 清掉历史手选残留
  row.innerHTML = "";
  row.appendChild(el("span", {
    class: "comp-country-chip is-active",
    title: "竞品站点跟随当前店铺,切店铺自动变更"
  }, [el("span", {}, `站点 ${shopCountry}(跟随店铺)`)]));
}

// Amazon 链接 → RapidAPI 站点码(与后端 competitor_rapidapi._URL_COUNTRY 同款映射)。
// amzn.asia / amzn.eu 等短链不带站点信息,返回 null 走下一级判定。
const AMAZON_TLD_COUNTRY = {
  "co.uk": "GB", "de": "DE", "fr": "FR", "it": "IT", "es": "ES",
  "co.jp": "JP", "ca": "CA", "com.mx": "MX", "com.au": "AU", "in": "IN",
  "nl": "NL", "sg": "SG", "ae": "AE", "sa": "SA", "se": "SE", "pl": "PL",
  "com.be": "BE", "be": "BE", "eg": "EG", "com.tr": "TR", "tr": "TR", "ie": "IE",
  "com": "US", "com.br": "BR"
};
function amazonCountryFromUrl(rawUrl) {
  try {
    const host = new URL(String(rawUrl || "").trim()).hostname.toLowerCase();
    const m = host.match(/(?:^|\.)amazon\.([a-z.]+)$/);
    return m ? (AMAZON_TLD_COUNTRY[m[1]] || null) : null;
  } catch { return null; }
}

async function fetchCompetitor(options = {}) {
  const refreshPt = options.refreshPt !== false;
  const input = $("competitorInput").value.trim();
  if (!input) { toast("请输入 ASIN 或链接", "warning"); return; }
  const isUrl = /^https?:/i.test(input);
  // 站点判定(2026-06-12 用户定版):恒跟随当前店铺站点,不再被输入链接/文案库
  // 链接里的站点带跑(此前文案库 .com 参考链接会把 DE 店铺的竞品抓到 US 站,
  // 抓回来的类目/属性全是美国站口径),也不再提供手动切换;链接只用于提取 ASIN。
  // 若该 ASIN 在店铺站点没上架会提示"未找到",运营换一个本站竞品即可。
  const shopCountry = countryForCurrentShop();
  const primary = shopCountry;
  const countrySource = "店铺站点";
  const tryOrder = [primary];
  console.log(`[competitor] 站点判定: ${primary}(来源: ${countrySource})`);

  const statusEl = $("competitorStatus");
  const setStatus = (text, cls) => {
    statusEl.textContent = text;
    statusEl.classList.remove("ok", "err", "loading");
    if (cls) statusEl.classList.add(cls);
  };
  setStatus(isUrl ? "⏳ 抓取中..." : `⏳ 抓取中 (${primary})...`, "loading");
  let lastError = null;
  for (let i = 0; i < tryOrder.length; i++) {
    const country = tryOrder[i];
    try {
      const url = `/competitor-fetch?${isUrl ? "url" : "asin"}=${encodeURIComponent(input)}&country=${country}&marketplaceId=${encodeURIComponent(state.marketplaceId || "")}`;
      const result = await api("GET", url);
      // RapidAPI sometimes returns 200 with empty data — treat as "not found"
      const data = result.data || result;
      if (!data || (!data.title && !data.asin)) {
        lastError = new Error(`${country} 站点未找到此 ASIN`);
        if (i < tryOrder.length - 1) {
          setStatus(`⚠ ${country} 未找到,尝试 ${tryOrder[i + 1]}...`, "loading");
          continue;
        }
        throw lastError;
      }
      state.competitor = data;
      state.competitorCountry = country;
      const tail = country === primary ? "" : ` (在 ${country} 站找到)`;
      setStatus(`✓ ${data.title || data.asin || "已抓取"}${tail}`, "ok");
      state.suggestions = buildSuggestions(state.currentProduct || {}, state.currentFeishu?.data || {}, state.competitor);
      const ptRefreshed = refreshPt ? await refreshPtRecommendationsForCompetitor() : false;
      let compFilled = 0;
      if (state.schemaData) {
        compFilled = applyCompetitorAttrs();
        applySafetyComplianceDefaults();
        sanitizeEnumDefaults();
        reconcileFieldSourcesWithFormData();
        renderSchemaForm();
      }
      toast(compFilled > 0
        ? `竞品已抓取${tail},自动填了 ${compFilled} 个字段`
        : ptRefreshed
          ? `竞品已抓取${tail},已用竞品重新推荐 Product Type`
        : `竞品已抓取${tail}`, "success");
      return;
    } catch (error) {
      lastError = error;
      if (i < tryOrder.length - 1) {
        setStatus(`⚠ ${country} 失败,尝试 ${tryOrder[i + 1]}...`, "loading");
        continue;
      }
    }
  }
  setStatus(`✗ ${primary} 站抓取失败:` + (lastError?.message || "未知错误"), "err");
  // quiet:自动回落链里的**非最后一次**尝试。第一个 ASIN 没抓到时弹红 toast,
  // 而紧接着第二个抓成功了,屏幕上却留着一条"未找到"——运营只会以为出错了。
  if (!options.quiet) {
    toast(`竞品在 Amazon ${primary} 站未找到 — 若竞品在其他站点,粘贴完整链接或点上方站点图标切换`, "error");
  }
}

async function refreshPtRecommendationsForCompetitor() {
  if (state.stage !== "pt" || state.productType) return false;
  if (!_ptListCache || _ptListCache.length === 0) return false;
  clearPtAiCacheForCurrentSku();
  return await renderCompetitorPtRecommendations(true);
}

// ============================================================
// Draft persistence (localStorage)
// ============================================================
function draftKey() {
  const identity = draftIdentityKey(state.currentShop?.id, state.currentSku, state.marketplaceId, state.productType);
  // Legacy shopless keys cannot prove ownership. Leave them untouched, with no fallback.
  return identity ? `listing.draft.manual.v2:${identity}` : "";
}
function saveDraft() {
  if (!draftKey() || state.schemaLoading) {
    toast("请先选择店铺 + SKU + Product Type 并等待表单加载后再保存草稿", "warning");
    return;
  }
  const payload = {
    v: 2,
    shopId: state.currentShop.id,
    sku: state.currentSku,
    sellerSku: sellerSkuForSubmit(),
    marketplaceId: state.marketplaceId,
    productType: state.productType,
    formData: state.formData,
    copyExistingAsin: state.copyExistingAsin || "",
    savedAt: new Date().toISOString()
  };
  localStorage.setItem(draftKey(), JSON.stringify(payload));
  toast(`已保存草稿(本地存储)`, "success");
}
function tryLoadDraft() {
  if (!draftKey() || state.schemaLoading || state.liveEdit) return false;
  try {
    const raw = localStorage.getItem(draftKey());
    if (!raw) return false;
    const payload = JSON.parse(raw);
    if (!draftMatchesCurrentContext(payload)) return false;
    if (payload.formData) {
      state.formData = payload.formData;
      state.fieldSources = {};
      if (payload.sellerSku) setSellerSku(payload.sellerSku);
      // 恢复"从现有商品复制"状态:旧版草稿没存 copyExistingAsin,但 merchant_suggested_asin
      // 在 formData 里时也应该当成已关联(向后兼容)。
      const draftSuggestedAsin = Array.isArray(state.formData.merchant_suggested_asin)
        ? state.formData.merchant_suggested_asin.map((item) => item?.value || item).find(Boolean)
        : state.formData.merchant_suggested_asin;
      state.copyExistingAsin = normalizeAsinCandidate(payload.copyExistingAsin) || normalizeAsinCandidate(draftSuggestedAsin);
      // Drafts saved before stripDescriptionArtifactsFrontend was added still
      // carry the leading "Product Description📝 ..." prefix. Scrub it once on
      // load so the operator doesn't see it again forever.
      if (typeof state.formData.product_description === "string") {
        state.formData.product_description = stripDescriptionArtifactsFrontend(state.formData.product_description);
      }
      toast(`已恢复草稿(${new Date(payload.savedAt).toLocaleString()})`, "info");
      return true;
    }
  } catch {}
  return false;
}

// ============================================================
// Global wiring
// ============================================================
function wireGlobalHandlers() {
  $("merchSelect").addEventListener("change", (e) => selectMerch(e.target.value));
  let searchTimer;
  $("skuSearch").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    const v = e.target.value;
    searchTimer = setTimeout(() => searchSkus(v), 300);
  });
  $("searchButton").addEventListener("click", () => searchSkus($("skuSearch").value));
  // 显式传 refreshPt:true(原来把 click Event 当 options 传,靠 undefined!==false 侥幸为 true);
  // 手动抓到竞品后必定用竞品重新推荐 Product Type(替掉之前的 AI 推荐)。
  $("competitorFetchBtn").addEventListener("click", () => fetchCompetitor({ refreshPt: true }));
  renderCompetitorCountryChips();

  for (const id of ["sellerSkuInput", "sellerSkuFormInput"]) {
    const sellerSkuInput = $(id);
    if (!sellerSkuInput) continue;
    sellerSkuInput.addEventListener("input", (e) => setSellerSku(e.target.value));
    sellerSkuInput.addEventListener("change", () => {
      if (!String(sellerSkuInput.value || "").trim()) {
        setSellerSku(state.currentSku || "", { resetParent: true });
        toast("提交 SKU 不能为空，已恢复为来源 SKU", "warning");
      }
    });
  }

  let ptSearchTimer;
  $("ptKeyword").addEventListener("input", (e) => {
    clearTimeout(ptSearchTimer);
    const v = e.target.value;
    ptSearchTimer = setTimeout(() => renderPtSearchResults(v), 200);
  });
  // 亚马逊目录搜类目(仿后台):点按钮或回车触发,不做输入即搜(每次都打 SP-API)
  { const _b = $("ptCatalogSearchBtn"); if (_b) _b.addEventListener("click", searchCatalogForPt); }
  { const _i = $("ptCatalogKeyword"); if (_i) _i.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); searchCatalogForPt(); }
    }); }
  $("ptRefreshBtn").addEventListener("click", () => loadProductTypes(true));
  $("ptAiRecommendBtn").addEventListener("click", () => aiRecommendProductTypeAuto(true));

  $("changePtBtn").addEventListener("click", () => setStage("pt"));
  $("aiFillSchemaBtn").addEventListener("click", aiFillAll);
  { const _b = $("aiCopyRewriteBtn"); if (_b) _b.addEventListener("click", aiCopyRewrite); }
  { const _b = $("aiFillAllBtn"); if (_b) _b.addEventListener("click", aiFillAll); }

  // Attribute filter radios
  for (const radio of document.querySelectorAll('input[name="attrFilter"]')) {
    radio.addEventListener("change", (e) => {
      state.attrFilter = e.target.value;
      if (state.schemaData) renderSchemaForm();
    });
  }

  // Bottom action bar
  $("cancelEditBtn").addEventListener("click", () => {
    // 编辑现有 listing:取消 = 放弃修改并返回「店铺在线 Listing」列表(不回新建的选类目)
    if (state.liveEdit) {
      if (confirm("放弃对该 listing 的修改并返回列表?")) {
        if (window.history.length > 1) window.history.back();
        else window.location.href = "/listing-app/store-listings.html";
      }
      return;
    }
    if (confirm("放弃当前表单内容并返回 Product Type 选择?")) {
      state.formData = {};
      state.fieldIssues = {};
      state.fieldSources = {};
      setStage("pt");
    }
  });
  $("saveDraftBtn").addEventListener("click", saveDraft);
  $("nextStepBtn").addEventListener("click", () => {
    // 线上编辑模式:跳过"新建必填闸门"(编辑现有 listing 不强制补齐所有新建必填),直接进第四步
    if (state.liveEdit) { setStage("validate"); return; }
    // Gate:全部必填(含 allOf 条件必填 + Amazon UI 必填)都填了才放行下一步。
    // 复用现有 isRequiredField + hasValue + computeGroupedFields,跟 tab 红点
    // 徽章 + 完成度进度条算同一套口径(单一真值源,不会出现"红点显示但放行")。
    const data = state.schemaData;
    if (data && data.schema) {
      const autoFilled = applyRuntimeRequiredDefaults();
      if (autoFilled.length > 0) renderSchemaForm();
      refreshConditionalRequired();
      const groups = computeGroupedFields(data);
      const missing = [];
      for (const g of groups) {
        for (const f of g.fields) {
          if (isRequiredField(f) && !isRequiredFieldSatisfied(f.name)) {
            missing.push({ name: f.name, title: f.title || f.name, group: g.name });
          }
        }
      }
      if (missing.length > 0) {
        const names = missing.slice(0, 6).map((m) => m.title);
        const more = missing.length > 6 ? `,还有 ${missing.length - 6} 个` : "";
        toast(`还有 ${missing.length} 个必填字段未填:${names.join("、")}${more}`, "error");
        // 跳到第一个缺失字段所在的 tab + 滚动到它
        const first = missing[0];
        if (state.groupActive !== first.group) {
          state.groupActive = first.group;
          renderSchemaForm();
        }
        setTimeout(() => {
          const el = document.querySelector(`[data-field-path="${first.name}"]`);
          if (el) el.scrollIntoView({ block: "center", behavior: "smooth" });
        }, 100);
        return;
      }
    }
    setStage("validate");
    runValidation("VALIDATION_PREVIEW");
  });

  $("copyFromExistingLink").addEventListener("click", (e) => {
    e.preventDefault();
    useExistingAsinForListing();
  });

  { const _b = $("validateBtn"); if (_b) _b.addEventListener("click", () => { setStage("validate"); runValidation("VALIDATION_PREVIEW"); }); }
  { const _b = $("submitBtn"); if (_b) _b.addEventListener("click", () => { setStage("validate"); runValidation("VALIDATION_PREVIEW"); }); }
  $("runValidateBtn").addEventListener("click", () => runValidation("VALIDATION_PREVIEW"));
  // 先建链接·不带主图勾选框 → state.skipMainImage(提交端据此剥掉图片属性,建被压制空壳)
  // 勾上后主图相关的 lint 会整条跳过,但页面上那份是上一次校验留下的旧结果 —— 不提示
  // 一句运营会以为「勾了没用」(2026-07-27 PHS26Y004 实测反馈)。
  { const _c = $("skipMainImageChk"); if (_c) _c.addEventListener("change", (e) => {
      state.skipMainImage = !!e.target.checked;
      if (state.skipMainImage) {
        toast("已选「先建链接·不带主图」—— 主图不会提交,主图相关校验已跳过,请重新点「运行 VALIDATION_PREVIEW」", "info", 5000);
      }
    }); }
  $("runSubmitBtn").addEventListener("click", () => {
    if (state.liveEdit) {
      if (!confirm("即将把改动通过增量更新(PATCH)推回亚马逊线上 listing,确认继续?")) return;
      runValidation("SUBMIT"); // 内部 divert 到 saveLiveEdit
      return;
    }
    if (!confirm(state.skipMainImage
      ? "即将【不带主图】提交:会建一个被压制的空壳 listing(搜不到、不能卖),需之后补合规主图才转正。确认继续?"
      : "即将正式提交到亚马逊,该操作会创建/更新真实 listing,确认继续?")) return;
    runValidation("SUBMIT");
  });

  // Click on wizard step to jump (only backwards or to a stage we have data for)
  document.querySelectorAll(".wizard-step").forEach((node) => {
    node.addEventListener("click", () => {
      const stage = node.dataset.stage;
      // 编辑现有 listing:不允许回到"选 SKU / 选类目"(类目已锁,回去只会看到新建推荐)
      if (state.liveEdit && (stage === "pick" || stage === "pt")) {
        toast("编辑现有 listing 无需重选 SKU / 类目", "info");
        return;
      }
      if (stage === "pick") setStage("pick");
      else if (stage === "pt" && state.currentSku) setStage("pt");
      else if (stage === "form" && state.schemaData) setStage("form");
      else if (stage === "validate" && state.schemaData) setStage("validate");
    });
  });

  setupLookupModal();
}

// ============================================================
// SKU Lookup Modal — query Amazon listing status + product info by SKU
// ============================================================
function setupLookupModal() {
  const modal = $("lookupModal");
  const openBtn = $("lookupSkuBtn");
  if (!modal || !openBtn) return;
  const closeBtn = $("lookupModalClose");
  const backdrop = modal.querySelector(".lookup-modal-backdrop");
  const queryBtn = $("lookupQueryBtn");
  const recordsBtn = $("lookupRecordsBtn");
  const skuInput = $("lookupSkuInput");
  const shopSelect = $("lookupShopSelect");
  const resultEl = $("lookupResult");

  const escAttr = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;" }[c]));

  function populateShops() {
    const list = state.shops || [];
    if (list.length === 0) {
      shopSelect.innerHTML = '<option value="">无可用店铺</option>';
      return;
    }
    const isAdmin = !!state.me?.isAdmin;
    const currentShopId = Number(state.currentShop?.id || 0);
    const opts = list.map((s) => {
      const mp = s.marketplaceId || s.marketplace_id || "";
      const name = s.shopName || s.shop_name || s.name || mp;
      const country = s.country || s.marketplace?.country || mp;
      const sel = !isAdmin && Number(s.id) === currentShopId ? " selected" : "";
      return `<option value="${escAttr(s.id)}"${sel}>${escAttr(name)} · ${escAttr(country)}</option>`;
    });
    // 管理员默认「全部店铺」:打开即铺开全店铺历史(时间倒序)
    if (isAdmin) opts.unshift('<option value="" selected>全部店铺</option>');
    shopSelect.innerHTML = opts.join("");
  }

  function selectedLookupShop() {
    const id = Number(shopSelect.value || 0);
    return (state.shops || []).find((s) => Number(s.id) === id) || null;
  }

  function openModal() {
    populateShops();
    skuInput.value = submitSkuForCurrentFlow() || state.currentSku || "";
    resultEl.innerHTML = `<div class="lookup-result-empty">选择店铺查看最近历史，或输入 SKU 查询 Amazon 当前状态。</div>`;
    modal.hidden = false;
    if (shopSelect.value || state.me?.isAdmin) loadRecentRecords();
    setTimeout(() => skuInput.focus(), 60);
  }
  function closeModal() { modal.hidden = true; }

  function statusClassFor(statuses) {
    const s = (Array.isArray(statuses) ? statuses : []).map((x) => String(x).toUpperCase()).join(",");
    if (!s) return "unknown";
    if (s.includes("ACTIVE") && !s.includes("INCOMPLETE") && !s.includes("SUPPRESSED")) return "active";
    if (s.includes("DISCOVERABLE")) return "discoverable";
    if (s.includes("INCOMPLETE")) return "incomplete";
    if (s.includes("SUPPRESSED")) return "suppressed";
    return "unknown";
  }

  function operationLabel(op) {
    const value = String(op || "").toUpperCase();
    if (value === "SUBMIT" || value === "PUBLISH") return "创建 Listing";
    if (value === "VALIDATION_PREVIEW") return "预校验";
    if (value === "LOCAL_VALIDATION") return "本地校验";
    if (value === "GTIN_EXEMPTION_REQUEST") return "GTIN 豁免申请";
    if (value === "QUERY") return "查询";
    return op || "-";
  }

  function recordTone(record) {
    if (!record) return "unknown";
    if (record.ok) return "active";
    return String(record.lastOperation || "").toUpperCase() === "SUBMIT" ? "error" : "incomplete";
  }

  function recordLabel(record) {
    if (!record) return "-";
    const op = String(record.lastOperation || "").toUpperCase();
    if (record.ok && op === "SUBMIT") return "创建成功";
    if (!record.ok && op === "GTIN_EXEMPTION_REQUEST") return "已登记豁免";
    if (!record.ok && (op === "VALIDATION_PREVIEW" || op === "LOCAL_VALIDATION")) return "校验未通过";
    if (!record.ok) return "未通过";
    return "已通过";
  }

  function row(label, value) {
    if (value === null || value === undefined || value === "") return "";
    return `<div class="lookup-row"><div class="lookup-row-label">${escAttr(label)}</div><div class="lookup-row-value">${value}</div></div>`;
  }

  function renderResult(detailBundle, sku) {
    const listing = detailBundle?.amazon || detailBundle || {};
    const record = detailBundle?.record || null;
    const history = detailBundle?.history || [];
    const shop = detailBundle?.shop || selectedLookupShop();
    const marketplaceId = detailBundle?.marketplaceId || shop?.marketplaceId || "";
    const summary = (listing?.summaries || [])[0] || null;
    const attrs = listing?.attributes || {};
    const issues = listing?.issues || [];
    const mysql = detailBundle?.localProduct?.sources?.mysql?.data
      || detailBundle?.localProduct?.product
      || detailBundle?.localProduct?.mysql
      || {};

    const statusList = summary?.status || (listing?.error ? ["UNKNOWN"] : []);
    const statusClass = listing?.error ? "error" : statusClassFor(statusList);
    const statusText = listing?.error
      ? "未上架 / 查询失败"
      : (statusList.length > 0 ? statusList.join(", ") : "无 listing 记录");

    const parts = [];

    // ---- 商品基础信息 ----
    if (mysql && Object.keys(mysql).length > 0) {
      parts.push(`<div class="lookup-section">
        <h4>商品基础信息</h4>
        ${row("SKU", `<code>${escAttr(sku)}</code>`)}
        ${row("品名", escAttr(mysql.product_name || mysql.productName || ""))}
        ${row("SPU", escAttr(mysql.spu || ""))}
        ${row("品牌", escAttr(mysql.brand || mysql.brandName || ""))}
        ${row("类目", escAttr(mysql.category || mysql.product_type || ""))}
        ${row("开发人", escAttr(mysql.developer || mysql.product_developer || ""))}
      </div>`);
    }

    if (record) {
      parts.push(`<div class="lookup-section">
        <h4>本地历史记录</h4>
        ${row("店铺", escAttr(record.shopName || shop?.shopName || ""))}
        ${row("最近操作", escAttr(operationLabel(record.lastOperation)))}
        ${row("记录时间", escAttr(record.submittedAt || record.updatedAt || ""))}
        ${row("最后查询", escAttr(record.lastCheckedAt || ""))}
        ${row("Submission ID", record.submissionId ? `<code>${escAttr(record.submissionId)}</code>` : "")}
        ${row("本地状态", `<span class="lookup-status-badge ${recordTone(record)}">${escAttr(recordLabel(record))}</span>`)}
      </div>`);
    }

    // ---- Amazon Listing 状态 ----
    parts.push(`<div class="lookup-section">
      <h4>Amazon Listing 状态</h4>
      ${row("状态", `<span class="lookup-status-badge ${statusClass}">${escAttr(statusText)}</span>`)}
      ${row("ASIN", summary?.asin ? `<code>${escAttr(summary.asin)}</code>` : "")}
      ${row("Product Type", escAttr(summary?.productType || ""))}
      ${row("商品状况", escAttr(summary?.conditionType || ""))}
      ${row("FN-SKU", escAttr(summary?.fnSku || ""))}
      ${row("最后更新", escAttr(summary?.lastUpdatedDate || ""))}
      ${row("市场", escAttr(marketplaceId || summary?.marketplaceId || ""))}
      ${summary?.mainImage?.link ? row("主图", `<a href="${escAttr(summary.mainImage.link)}" target="_blank" rel="noopener" style="color:var(--color-accent);">查看 →</a>`) : ""}
      ${listing?.error ? row("查询错误", `<span style="color:#b3261e;">${escAttr(listing.error)}</span>`) : ""}
    </div>`);

    // ---- Amazon Issues ----
    if (issues.length > 0) {
      const items = issues.slice(0, 20).map((i) => `
        <div class="lookup-issue">
          <div class="lookup-issue-meta">[${escAttr(i.code || "")}] ${escAttr(i.severity || "")}${i.attributeNames ? " · " + escAttr((i.attributeNames || []).join(", ")) : ""}</div>
          <div class="lookup-issue-msg">${escAttr(i.message || "")}</div>
        </div>`).join("");
      parts.push(`<div class="lookup-section">
        <h4>Amazon Issues (${issues.length})</h4>
        ${items}
      </div>`);
    }

    // ---- 已提交字段 ----
    const attrKeys = Object.keys(attrs);
    if (attrKeys.length > 0) {
      parts.push(`<div class="lookup-section">
        <h4>当前提交的字段 (${attrKeys.length} 个)</h4>
        <div class="lookup-attrs"><pre>${escAttr(JSON.stringify(attrs, null, 2))}</pre></div>
      </div>`);
    } else if (!listing?.error) {
      parts.push(`<div class="lookup-section">
        <h4>当前提交的字段</h4>
        <div class="lookup-row-value" style="color:var(--color-text-tertiary);">尚未在该站点提交过任何字段</div>
      </div>`);
    }

    if (history.length > 0) {
      const rows = history.slice(0, 10).map((h) => `
        <div class="lookup-row">
          <div class="lookup-row-label">${escAttr(operationLabel(h.operation))}</div>
          <div class="lookup-row-value">
            <div><span class="lookup-status-badge ${h.ok ? "active" : "incomplete"}">${escAttr(h.ok ? "通过" : "未通过")}</span> <code>${escAttr(h.submissionId || "-")}</code> · ${escAttr(h.status || "")} · ${escAttr(h.createdAt || "")}</div>
            ${h.issues?.length ? `<div style="color:#d97706;">${h.issues.length} 条 issues</div>` : ""}
          </div>
        </div>`).join("");
      parts.push(`<div class="lookup-section">
        <h4>历史明细 (${history.length})</h4>
        ${rows}
      </div>`);
    }

    // ---- 操作按钮 ----
    parts.push(`<div class="lookup-actions">
      <button type="button" class="ghost-button" id="lookupCloseFooterBtn">关闭</button>
      <button type="button" class="primary-button" id="lookupOpenWorkspaceBtn">进入工作台编辑</button>
    </div>`);

    return parts.join("");
  }

  async function runQuery() {
    const sku = (skuInput.value || "").trim();
    const shop = selectedLookupShop();
    if (!sku) { toast("请输入 SKU", "warning"); skuInput.focus(); return; }
    if (!shop) { toast("请选择店铺", "warning"); shopSelect.focus(); return; }
    resultEl.innerHTML = lookupSkeleton();
    let detailBundle = null;
    try {
      const [listingDetail, localProduct] = await Promise.all([
        api("GET", `/listing-detail?sku=${encodeURIComponent(sku)}&shopId=${encodeURIComponent(shop.id)}&includedData=summaries,issues,attributes,offers,fulfillmentAvailability`),
        api("GET", `/product-detail?sku=${encodeURIComponent(sku)}`).catch(() => null)
      ]);
      detailBundle = { ...listingDetail, localProduct };
    } catch (e) {
      const msg = e.message || String(e);
      // SKU 刚提交、Amazon 还没生成可查 listing(ASIN 未下发)→ getListingsItem 返 404。
      // 这不是错误,是「已受理待生效」。友好提示 + 自动降级到本地历史,让运营看到
      // 「创建成功」的提交记录,而不是一句吓人的红字报错。
      if (/NOT_FOUND|404|not found/i.test(msg)) {
        toast("该 SKU 在此店铺暂无可查在线 listing(可能刚提交,ASIN 尚未生成),已改查本地提交历史", "info");
        await loadRecentRecords();
        return;
      }
      detailBundle = {
        shop,
        marketplaceId: shop.marketplaceId,
        amazon: { error: msg },
        history: []
      };
    }
    resultEl.innerHTML = renderResult(detailBundle, sku);
    // Re-wire footer buttons (they're regenerated each query)
    const closeFooter = $("lookupCloseFooterBtn");
    if (closeFooter) closeFooter.addEventListener("click", closeModal);
    const openWs = $("lookupOpenWorkspaceBtn");
    if (openWs) openWs.addEventListener("click", () => {
      closeModal();
      window.location.href = `index.html?sku=${encodeURIComponent(sku)}&shopId=${encodeURIComponent(shop.id)}`;
    });
  }

  // 三种查询方式(2026-07-24):按店铺 / 按 SKU / 按店铺+SKU。读 SKU 输入框 + 店铺下拉,
  // 有哪个就按哪个过滤;都没有时:管理员铺开全站最近 100,普通员工提示选店铺。
  async function loadRecentRecords() {
    const shop = selectedLookupShop();
    const sku = (skuInput.value || "").trim();
    const isAdmin = !!state.me?.isAdmin;
    if (!shop && !sku && !isAdmin) { toast("请选择店铺或输入 SKU", "warning"); shopSelect.focus(); return; }
    // 组装查询条件与标题
    const params = new URLSearchParams();
    const titleBits = [];
    if (shop) { params.set("shopId", shop.id); titleBits.push(escAttr(shop.shopName || "所选店铺")); }
    else if (isAdmin) { titleBits.push("全部店铺"); }
    if (sku) { params.set("sku", sku); titleBits.push(`SKU ${escAttr(sku)}`); }
    // limit:单店铺 60、SKU 或全站 100(SKU 单查一店铺只有 1 行,给足冗余)
    params.set("limit", sku || !shop ? "100" : "60");
    resultEl.innerHTML = lookupSkeleton();
    try {
      const res = await api("GET", `/listing-records?${params.toString()}`);
      const records = res.records || []; // 后端按 updated_at DESC,最近的在上面
      const title = (titleBits.join(" · ") || "最近") + " 历史记录";
      const allShops = !shop; // 无店铺过滤 → 结果混多店铺,显示店铺徽章
      if (records.length === 0) {
        const hint = sku
          ? `没查到 ${escAttr(sku)}${shop ? ` 在 ${escAttr(shop.shopName || "该店铺")}` : ""} 的历史记录`
          : (shop ? "这个店铺还没有历史记录" : "还没有历史记录");
        resultEl.innerHTML = `<div class="lookup-result-empty">${hint}</div>`;
        return;
      }
      resultEl.innerHTML = `<div class="lookup-section">
        <h4>${title} (${records.length})</h4>
        ${records.map((r) => `
          <div class="lookup-row">
            <div class="lookup-row-label"><code>${escAttr(r.sku)}</code></div>
            <div class="lookup-row-value">
              <div>${allShops ? `<span class="lookup-status-badge unknown">${escAttr(r.shopName || r.marketplaceId || "-")}</span> ` : ""}<span class="lookup-status-badge ${recordTone(r)}">${escAttr(recordLabel(r))}</span> ${escAttr(operationLabel(r.lastOperation))} · ${escAttr(r.productType || "-")} · ${escAttr(r.updatedAt || "")}</div>
              ${r.issues?.length ? `<div style="color:#d97706;">${r.issues.length} 条 issues</div>` : ""}
              <div>ASIN: ${r.asin ? `<code>${escAttr(r.asin)}</code>` : "-"} · Submission: ${r.submissionId ? `<code>${escAttr(r.submissionId)}</code>` : "-"}</div>
              <button type="button" class="ghost-button lookup-record-open" data-sku="${escAttr(r.sku)}" data-shop-id="${escAttr(r.shopId ?? "")}">查看详情</button>
            </div>
          </div>
        `).join("")}
      </div>`;
      resultEl.querySelectorAll(".lookup-record-open").forEach((btn) => {
        btn.addEventListener("click", () => {
          skuInput.value = btn.dataset.sku || "";
          // 全部店铺视图:详情查询需要具体店铺 → 自动切到该记录所属店铺
          const sid = btn.dataset.shopId || "";
          if (sid && Array.from(shopSelect.options).some((o) => o.value === sid)) shopSelect.value = sid;
          runQuery();
        });
      });
    } catch (e) {
      resultEl.innerHTML = `<div class="lookup-result-empty">加载失败:${escAttr(e.message || String(e))}</div>`;
    }
  }

  openBtn.addEventListener("click", (e) => { e.preventDefault(); openModal(); });
  closeBtn.addEventListener("click", closeModal);
  if (backdrop) backdrop.addEventListener("click", closeModal);
  queryBtn.addEventListener("click", runQuery);
  if (recordsBtn) recordsBtn.addEventListener("click", loadRecentRecords);
  skuInput.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); runQuery(); } });
  // Esc to close
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !modal.hidden) closeModal(); });
}

// Boot
document.addEventListener("DOMContentLoaded", init);

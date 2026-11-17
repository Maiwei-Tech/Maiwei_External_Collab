/* Shared procurement facts panel; no credentials, publishing or product ownership writes. */
(function (root) {
  "use strict";
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const names = { internal: "领星现有资料", user_confirmed: "运营已确认", "1688_attribute": "供应商属性", "1688_variant": "供应商规格", "1688_shipping": "供应商包装资料" };

  function create({ host, getKey, request, apply, notify }) {
    let serial = 0, data = null, identity = "", busy = false;
    const keyOf = k => k ? JSON.stringify(k) : "";
    const current = key => keyOf(getKey()) === key;
    const status = text => { host.querySelector("[data-status]").textContent = text; };
    const lock = flag => {
      busy = flag;
      host.setAttribute("aria-busy", String(flag));
      host.querySelectorAll("button,input,select").forEach(n => { n.disabled = flag; });
    };
    const bindingRow = (offer, binding = {}) => `<div class="supplier-binding">
      <select aria-label="${esc(offer.offerId)} 采购规格" data-offer="${esc(offer.offerId)}">
        <option value="">请选择实际采购规格</option>${offer.variants.map(v => `<option value="${esc(v.skuId)}" ${v.skuId === binding.skuId ? "selected" : ""}>${esc(v.label)}</option>`).join("")}
      </select><label>采购份数 <input aria-label="采购份数" data-quantity type="number" min="1" max="1000" value="${binding.quantity || 1}"></label>
      <button class="mini-btn" type="button" data-remove>移除</button></div>`;

    function render(result) {
      data = result;
      host.hidden = false;
      const count = Object.keys(result.attributes || {}).length;
      host.innerHTML = `<div class="supplier-facts-head"><strong>采购商品资料 · ${esc(result.sku)}</strong>
        <button class="mini-btn" type="button" data-fetch>获取并补全空缺</button></div>
        <p data-status role="status">已取得 ${count} 个适用于当前类目的字段；保留表单已有值。</p>
        ${result.errors.length ? `<ul class="supplier-facts-errors">${result.errors.map(e => `<li>${esc(e)}</li>`).join("")}</ul>` : ""}
        <details><summary>核对采购规格与参数</summary>
        <p class="supplier-facts-note">采购备注：${esc(result.notes || "未填写")}</p>
        <p class="supplier-facts-note">商品尺寸与包装尺寸分开填写。只保存已核对的非空参数；保存后在其他店铺建品和批量重试时复用。</p>
        ${result.offers.map(o => `<div class="supplier-offer" data-offer-section="${esc(o.offerId)}"><a href="${esc(o.url)}" target="_blank" rel="noopener noreferrer">${esc(o.title || o.offerId)} ↗</a>
          <div data-bindings>${(o.selected.length ? o.selected : [{}]).map(b => bindingRow(o, b)).join("")}</div>
          <button type="button" class="mini-btn" data-add="${esc(o.offerId)}">添加同链接的其他规格</button>
          ${o.images.length ? `<details><summary>供应商详情图参考 · ${o.images.length} 张</summary><div class="supplier-evidence-links">${o.images.map((url, i) => `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">详情图 ${i + 1} ↗</a>`).join("")}</div></details>` : ""}</div>`).join("")}
        <button type="button" class="mini-btn" data-identify>识别详情图中的缺失参数（待核对）</button><div data-suggestions></div>
        <div class="supplier-fact-fields">${Object.entries(result.labels).map(([key, label]) => {
          const f = result.facts[key], conflict = f?.status === "conflict";
          return `<label>${esc(label)}<input data-fact="${esc(key)}" type="${["material", "fabric_type", "color", "size"].includes(key) ? "text" : "number"}" step="any" min="0" value="${esc(conflict ? "" : f?.value ?? "")}">
            <span>${esc(conflict ? "来源存在冲突，请核对后填写" : f ? names[f.source] || f.source : "未提供")}${f ? `：${esc(f.evidence)}` : ""}</span>
            ${f?.alternatives?.length ? `<span>其他来源：${f.alternatives.map(a => esc(`${a.value}（${a.evidence}）`)).join("；")}</span>` : ""}</label>`;
        }).join("")}</div><button type="button" class="ghost-button" data-save>保存已核对参数和规格</button></details>`;
      host.querySelector("[data-fetch]").onclick = () => load(true);
      host.querySelectorAll("[data-add]").forEach(btn => btn.onclick = () => {
        const offer = data.offers.find(o => o.offerId === btn.dataset.add);
        btn.parentElement.querySelector("[data-bindings]").insertAdjacentHTML("beforeend", bindingRow(offer));
      });
      host.onclick = event => {
        const remove = event.target.closest("[data-remove]");
        if (remove && !busy) remove.closest(".supplier-binding").remove();
      };
      host.querySelector("[data-save]").onclick = save;
      host.querySelector("[data-identify]").onclick = identify;
    }

    async function identify() {
      if (!data || busy) return;
      const key = getKey(), captured = keyOf(key), run = ++serial;
      if (captured !== identity) return;
      lock(true); status("正在识别已匹配规格的详情图，结果需核对原图后填写…");
      try {
        const result = await request("POST", "/supplier-facts/image-suggestions", { sku: key.sku });
        if (run !== serial || !current(captured)) return;
        if (result.sourceFingerprint !== data.sourceFingerprint) throw new Error("采购资料已变化，请重新获取");
        const suggestions = Object.entries(result.suggestions || {});
        host.querySelector("[data-suggestions]").innerHTML = suggestions.length
          ? `<ul>${suggestions.map(([field, s]) => `<li>${esc(data.labels[field] || field)}：${esc(s.value)}；图片原文：${esc(s.quote)} <a href="${esc(s.sourceUrl)}" target="_blank" rel="noopener noreferrer">核对原图 ↗</a></li>`).join("")}</ul>`
          : "图片中未识别到明确的缺失参数。";
        status("识别结果仅供核对；请核对原图后在下方填写并保存，当前表单参数保留。");
      } catch (error) {
        if (run === serial && current(captured)) status(`详情图识别失败：${error.message}；当前输入保留。`);
      } finally { if (run === serial && current(captured)) lock(false); }
    }

    async function load(fetch = false) {
      const key = getKey();
      if (!key) { host.hidden = true; ++serial; return; }
      const captured = keyOf(key), run = ++serial;
      if (identity !== captured) {
        identity = captured; data = null;
        host.hidden = false;
        host.innerHTML = '<p data-status role="status">正在获取本商品的采购资料…</p>';
      }
      lock(true);
      try {
        const result = await request("POST", "/supplier-facts/attributes", { ...key, refresh: fetch });
        if (run !== serial || !current(captured)) return;
        render(result);
        const added = apply(result.attributes || {}, result.sources || {});
        status(`已补全 ${added} 个空缺字段；其余已有值保留。${result.errors.length ? "待核对项目见下方。" : ""}`);
      } catch (error) {
        if (run !== serial || !current(captured)) return;
        status(`采购资料获取失败：${error.message}。当前表单和已保存资料保留。`);
        if (!host.querySelector("[data-fetch]")) {
          const retry = document.createElement("button");
          retry.type = "button"; retry.className = "mini-btn"; retry.textContent = "重新获取";
          retry.onclick = () => load(true); host.appendChild(retry);
        }
      } finally {
        if (run === serial && current(captured)) lock(false);
      }
    }

    async function save() {
      if (!data || busy) return;
      const key = getKey(), captured = keyOf(key), run = ++serial;
      if (captured !== identity) return;
      const confirmed = {}, bindings = [];
      host.querySelectorAll("[data-fact]").forEach(input => {
        if (input.value.trim()) confirmed[input.dataset.fact] = input.type === "number" ? Number(input.value) : input.value.trim();
      });
      host.querySelectorAll("select[data-offer]").forEach(select => {
        if (!select.value) return;
        const offer = data.offers.find(o => o.offerId === select.dataset.offer);
        const variant = offer.variants.find(v => v.skuId === select.value);
        bindings.push({ offerId: offer.offerId, skuId: variant.skuId, specId: variant.specId,
          quantity: Number(select.parentElement.querySelector("[data-quantity]").value) });
      });
      lock(true);
      try {
        await request("PUT", "/supplier-facts", { sku: key.sku, revision: data.revision,
          sourceFingerprint: data.sourceFingerprint, confirmed, bindings });
        if (run !== serial || !current(captured)) return;
        notify("采购规格和确认参数已保存", "success");
        await load(false);
      } catch (error) {
        if (run === serial && current(captured)) status(`保存失败：${error.message}；当前输入保留，请核对后重试。`);
      } finally {
        if (run === serial && current(captured)) lock(false);
      }
    }
    return { load, reset() { ++serial; data = null; identity = ""; host.hidden = true; } };
  }
  root.ListingSupplierFacts = { create };
})(typeof window !== "undefined" ? window : globalThis);

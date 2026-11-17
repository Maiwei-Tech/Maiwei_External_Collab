"use strict";
// Only the authenticated B page host loads this script. A's original files never load it.
(() => {
  const parentLocation = window.parent.location;
  const nativeRoute = parentLocation.hash?.split("?")[0] === "#/listing-beta/index"
    || parentLocation.pathname === "/listing-beta/index";
  if (window.parent === window || parentLocation.origin !== location.origin || !nativeRoute) {
    window.stop();
    document.documentElement.textContent = "请从 B 内测工作台打开原工具。";
    return;
  }
  const query = new URLSearchParams(location.search);
  const initialSku = query.get("sku") || "";
  const storage = window.sessionStorage;
  // A's autosave and preferences run unchanged, against a B-only tab storage namespace.
  const isolated = prefix => ({
    getItem: key => storage.getItem(prefix + key),
    setItem: (key, value) => storage.setItem(prefix + key, String(value)),
    removeItem: key => storage.removeItem(prefix + key),
    key: index => Object.keys(storage).filter(key => key.startsWith(prefix))[index]?.slice(prefix.length) ?? null,
    clear() { Object.keys(storage).filter(key => key.startsWith(prefix)).forEach(key => storage.removeItem(key)); },
    get length() { return Object.keys(storage).filter(key => key.startsWith(prefix)).length; }
  });
  const isolatedStorage = isolated("listing.beta.");
  const isolatedSession = isolated("listing.beta-session.");
  try {
    Object.defineProperty(window, "localStorage", { value: isolatedStorage });
    Object.defineProperty(window, "sessionStorage", { value: isolatedSession });
    if (window.localStorage !== isolatedStorage || window.sessionStorage !== isolatedSession) {
      throw new Error("Storage isolation failed");
    }
  } catch {
    // Stop parsing before any original business script can touch A's draft storage.
    document.open();
    document.write('<p role="alert">无法隔离 B 的本地草稿，已停止加载。请回到原版 A 办理。</p>');
    document.close();
    return;
  }
  const clone = value => JSON.parse(JSON.stringify(value));
  function check(context) {
    if (typeof state === "undefined" || !state.schemaData || state.schemaLoading || state.liveEdit
        || !state.productType || state.currentSku !== context.sku
        || String(state.currentShop?.id) !== String(context.shopId)
        || state.marketplaceId !== context.marketplaceId || state.locale !== context.locale) {
      throw new Error("请先在原表单选好当前商品、店铺和类目；本次仅支持单 SKU 新建交接。");
    }
    if (hasActiveVariationTheme()) throw new Error("变体请继续在原表单办理，B 暂不带入变体文案。");
  }
  function signature() {
    const snap = buildDraftSnapshot();
    delete snap.savedAt;
    return JSON.stringify({ snap, generation: state.schemaLoadGeneration, locale: state.locale });
  }
  function rows(context, effective) {
    check(context);
    if (!effective || effective.marketplaceId !== context.marketplaceId || effective.locale !== context.locale) {
      throw new Error("尚未取得当前站点语言的采用版。");
    }
    const fields = [["title", "标题", "item_name"], ["bullets", "五点卖点", "bullet_point"],
      ["description", "描述", "product_description"], ["searchTerms", "搜索词", "generic_keyword"]];
    for (const attr of schemaHighlightAttrNames()) fields.push(["highlights", "商品亮点", attr]);
    const props = state.schemaData.schema?.properties || {};
    return fields.filter(([, , attr]) => Object.hasOwn(props, attr)).map(([key, label, attr]) => ({
      key, label, attr, before: clone(state.formData[attr] ?? ""),
      after: clone(effective.content[key] ?? (key === "bullets" ? [] : ""))
    }));
  }
  window.ListingWorkbenchBetaBridge = {
    storageIsolated: true,
    review(context, effective) { return { signature: signatureAfterCheck(context), rows: rows(context, effective) }; },
    apply(context, effective, selected, expectedSignature) {
      check(context);
      if (signature() !== expectedSignature) throw new Error("原表单已变化，请重新刷新差异再带入。");
      const changes = rows(context, effective).filter(row => selected.includes(row.attr));
      if (!changes.length) throw new Error("请至少选择一项。");
      const next = clone(state.formData);
      for (const row of changes) next[row.attr] = row.after;
      const normalizedTitle = Array.isArray(next.item_name)
        ? next.item_name.map(item => normalizeItemNameValue(item, next))
        : normalizeItemNameValue(next.item_name, next);
      if (JSON.stringify(normalizedTitle) !== JSON.stringify(next.item_name)) {
        throw new Error("标题按原表单规则会被截短，请先在文案台修改采用版，再核对带入。");
      }
      // Use A's original field setters, change handling, provenance, repaint and draft save.
      for (const row of changes.sort((a, b) => Number(a.attr === "item_name") - Number(b.attr === "item_name"))) {
        setValueAtPathFromSource(row.attr, clone(row.after), "library", `本站点已采用 v${effective.version}`);
        onFieldChange(row.attr);
        recordFieldSource(row.attr, "library", `本站点已采用 v${effective.version}`);
      }
      renderSchemaForm();
      saveDraftNow();
      return { fields: changes.map(row => row.label), version: effective.version };
    }
  };
  function signatureAfterCheck(context) { check(context); return signature(); }
  // Keep original navigation inside the B host so its isolated storage remains in effect.
  document.addEventListener("click", event => {
    const link = event.target.closest("a[href]");
    if (!link || link.target === "_blank" || event.ctrlKey || event.metaKey) return;
    const url = new URL(link.href, location.origin);
    const pages = { "/listing-app/index.html": "create", "/listing-app/copy-workbench.html": "copy",
      "/listing-app/products.html": "products", "/listing-app/store-listings.html": "online" };
    if (url.origin === location.origin && pages[url.pathname]) {
      event.preventDefault();
      for (const key of ["sku", "shopId", "marketplaceId", "locale"]) {
        if (!url.searchParams.has(key) && query.has(key)) url.searchParams.set(key, query.get(key));
      }
      if (pages[url.pathname] === "online" && !url.searchParams.has("search")) url.searchParams.set("search", initialSku);
      if (pages[url.pathname] === "products" && url.searchParams.get("sku")) url.searchParams.set("openDetail", "1");
      url.pathname = "/api/listing/workbench-beta/page/" + pages[url.pathname];
      location.assign(url.href);
    }
  }, true);
})();

/* Display addresses only. Never write these wrappers back into listing/SP-API data. */
(function (root) {
  "use strict";
  const resolved = new Map();
  const pending = new Map();
  const MAX_CACHE = 5000;
  let activeRequests = 0;
  const requestSlots = [];
  async function acquireRequest() {
    if (activeRequests < 2) activeRequests++;
    else await new Promise(resolve => requestSlots.push(resolve));
  }
  function releaseRequest() {
    if (requestSlots.length) requestSlots.shift()();
    else activeRequests--;
  }
  const CAS_PATH = /^\/static\/product-images\/([a-f0-9]{2})\/([a-f0-9]{2})\/([a-f0-9]{64})\.(jpg|png|webp|gif)$/;
  root.isCosProductImageUrl = function (value) {
    if (typeof value !== "string") return false;
    try {
      const url = new URL(value);
      const match = /^\/products\/([a-f0-9]{2})\/([a-f0-9]{2})\/([a-f0-9]{64})\.jpg$/.exec(url.pathname);
      return url.origin === "https://internal.example.invalid" && !url.username && !url.password && !url.search && !url.hash
        && !!match && match[1] === match[3].slice(0, 2) && match[2] === match[3].slice(2, 4);
    } catch { return false; }
  };
  function publicLocalPath(value) {
    if (typeof value !== "string") return "";
    try {
      const url = new URL(value, root.location.origin);
      const match = CAS_PATH.exec(url.pathname);
      return url.origin === root.location.origin && !url.search && !url.hash &&
        !url.username && !url.password && match && match[1] === match[3].slice(0, 2) &&
        match[2] === match[3].slice(2, 4) ? url.pathname : "";
    } catch { return ""; }
  }
  // The caller supplies only public product URLs and its existing authenticated
  // fetcher. Resolution reads an existing public copy; it never downloads images.
  root.preloadProductImages = async function (urls, fetcher) {
    if (!Array.isArray(urls) || typeof fetcher !== "function") return;
    const wanted = [];
    const waiting = [];
    const now = Date.now();
    for (const value of new Set(urls)) {
      if (typeof value !== "string" || value.length > 2048) continue;
      let url;
      try { url = new URL(value); } catch { continue; }
      if (!["http:", "https:"].includes(url.protocol) || url.username || url.password ||
          url.origin === root.location.origin || /[\s\\]/.test(value)) continue;
      const host = url.hostname.toLowerCase();
      if (!["distributetop.com", "media-amazon.com", "images-amazon.com", "ssl-images-amazon.com", "alicdn.com"]
          .some(s => host === s || host.endsWith("." + s))) continue;
      const entry = resolved.get(value);
      if (entry && entry.expires > now) continue;
      if (pending.has(value)) waiting.push(pending.get(value));
      else wanted.push(value);
      if (wanted.length === MAX_CACHE) break;
    }
    const batches = [];
    for (let i = 0; i < wanted.length; i += 100) {
      const batch = wanted.slice(i, i + 100);
      const task = (async () => {
        await acquireRequest();
        const controller = new AbortController();
        let timer;
        try {
          const timeout = new Promise((_, reject) => {
            timer = setTimeout(() => { controller.abort(); reject(new Error("image display timeout")); }, 1500);
          });
          const data = await Promise.race([timeout, (async () => {
            const response = await fetcher("/api/portal/image-display/resolve", {
              method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ urls: batch }), signal: controller.signal
            });
            if (!response.ok) throw new Error("image display unavailable");
            return response.json();
          })()]);
          for (const value of batch) {
            const local = publicLocalPath(data?.resolved?.[value]);
            resolved.delete(value);
            resolved.set(value, { local, expires: Date.now() + 300000 });
          }
          while (resolved.size > MAX_CACHE) resolved.delete(resolved.keys().next().value);
        } catch { /* A miss or failure keeps the exact original display source. */ }
        finally {
          clearTimeout(timer);
          batch.forEach(value => pending.delete(value));
          releaseRequest();
        }
      })();
      batch.forEach(value => pending.set(value, task));
      batches.push(task);
      if (batches.length === 2) await Promise.all(batches.splice(0));
    }
    await Promise.all([...waiting, ...batches]);
  };
  // Use explicit image field names only on the page's scoped product response.
  // This leaves DTOs untouched and excludes unrelated strings such as avatars.
  root.preloadProductImageFields = function (data, fields, fetcher) {
    const urls = [];
    function visit(value, depth) {
      if (!value || typeof value !== "object" || depth > 12 || urls.length >= MAX_CACHE) return;
      if (Array.isArray(value)) value.forEach(item => visit(item, depth + 1));
      else for (const [key, item] of Object.entries(value)) {
        if (fields.includes(key) && typeof item === "string") urls.push(item);
        else if (item && typeof item === "object") visit(item, depth + 1);
        if (urls.length >= MAX_CACHE) break;
      }
    }
    visit(data, 0);
    return root.preloadProductImages(urls, fetcher);
  };
  root.originalProductImage = function (value) {
    try {
      const url = new URL(value, root.location.origin);
      if (url.origin === root.location.origin && url.pathname === "/api/listing/img") {
        return url.searchParams.get("u") || value;
      }
    } catch { /* Preserve original business values. */ }
    return value;
  };
  root.localProductImage = function (value, thumbnail = false) {
    if (typeof value !== "string" || !value) return "";
    const entry = resolved.get(value);
    if (entry && entry.expires > Date.now() && entry.local) value = entry.local;
    try {
      const url = new URL(value, root.location.origin);
      if (url.origin === root.location.origin && url.pathname === "/api/listing/img") {
        url.searchParams.set("size", thumbnail ? "thumb" : "full");
        return url.pathname + url.search;
      }
      const host = url.hostname.toLowerCase();
      const local = publicLocalPath(value);
      if (["http:", "https:"].includes(url.protocol) &&
          (local || root.isCosProductImageUrl(value) || ["superbed.cc", "imgdb.cc", "imgdb.cn", "imgdd.cc", "imgos.cn"]
            .some(s => host === s || host.endsWith("." + s)))) {
        return "/api/listing/img?u=" + encodeURIComponent(value) + (thumbnail ? "&size=thumb" : "");
      }
    } catch { /* Other supported local/blob display URLs pass through unchanged. */ }
    return value;
  };
})(window);

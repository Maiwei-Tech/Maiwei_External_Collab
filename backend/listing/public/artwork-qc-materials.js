/* Load only expanded reference sections; never write artwork or performance data. */
(function () {
  const panels = new Map();
  const esc = value => String(value).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  function markup(item) {
    const skus = [...new Set([item?.sku, ...(item?.familyMembers || []).map(m => m.sku)].filter(Boolean))];
    if (!skus.length) return '';
    return `<details class="aw-qc-materials" data-skus="${esc(JSON.stringify(skus))}"><summary>领星质检图 · 作图参考</summary><div class="aw-qc-results"></div></details>`;
  }
  function dispose(details) {
    const state = panels.get(details);
    if (!state) return;
    panels.delete(details);
    state.controller.abort();
    state.galleries.forEach(gallery => gallery.dispose());
    details.querySelector('.aw-qc-results').replaceChildren();
  }
  async function load(details) {
    dispose(details);
    const state = { controller: new AbortController(), galleries: [] };
    panels.set(details, state);
    const box = details.querySelector('.aw-qc-results');
    for (const sku of JSON.parse(details.dataset.skus)) {
      if (panels.get(details) !== state) return;
      const section = document.createElement('section');
      const title = document.createElement('p');
      title.textContent = `${sku} · 正在读取领星质检图…`;
      section.appendChild(title);
      box.appendChild(section);
      try {
        const response = await window._apiFetch(`/artwork-qc-images?sku=${encodeURIComponent(sku)}`, { signal: state.controller.signal });
        if (!response.ok) {
          const error = await response.json().catch(() => ({}));
          throw new Error(error.detail || '质检资料读取失败，请重试');
        }
        const data = await response.json();
        if (panels.get(details) !== state) return;
        if (!Array.isArray(data.urls)) throw new Error('质检资料响应不完整，请重试');
        title.textContent = `${sku} · 质检图 ${data.count} 张${data.count > data.urls.length ? `，可预览 ${data.urls.length} 张` : ''}`;
        const images = document.createElement('div');
        section.appendChild(images);
        state.galleries.push(window.ProductQcImages.mount(images, data.urls,
          (url, options) => window._apiFetch(url.replace(/^\/api\/listing/, ''), options)));
        if (data.count > 0 && !data.urls.length) images.textContent = '领星有质检记录，暂未提供可预览的附件。';
      } catch (error) {
        if (panels.get(details) !== state) return;
        title.textContent = `${sku} · ${error.message}`;
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.textContent = '重新读取质检图';
        retry.onclick = () => load(details);
        section.appendChild(retry);
      }
    }
  }
  document.addEventListener('toggle', event => {
    const details = event.target;
    if (!details.matches?.('details.aw-qc-materials')) return;
    if (details.open) return load(details);
    else dispose(details);
  }, true);
  const observer = new MutationObserver(() => {
    for (const details of panels.keys()) if (!details.isConnected) dispose(details);
  });
  observer.observe(document.documentElement, { childList: true, subtree: true });
  window.addEventListener('pagehide', () => {
    observer.disconnect();
    for (const details of panels.keys()) dispose(details);
  });
  window.ArtworkQcMaterials = { markup, disposeWithin(container) {
    container.querySelectorAll('details.aw-qc-materials').forEach(details => { dispose(details); details.open = false; });
  } };
})();

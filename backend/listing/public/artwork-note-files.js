(function () {
  const escape = value => String(value).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  async function request(path, options) {
    const response = await window._apiFetch(path, options);
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || '图需附件请求失败');
    }
    return response;
  }

  async function download(id, filename, downloadPath) {
    const response = await request(downloadPath || `/artwork-note-files/${Number(id)}`);
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function markup(item) {
    const skus = [...new Set([item?.sku, ...(item?.familyMembers || []).map(m => m.sku)].filter(Boolean))];
    if (!skus.length) return '';
    return `<details class="aw-note-files" data-skus="${escape(JSON.stringify(skus))}"><summary>图需附件</summary><div class="aw-note-file-results"></div></details>`;
  }

  async function load(details) {
    const box = details.querySelector('.aw-note-file-results');
    box.textContent = '加载中…';
    const skus = JSON.parse(details.dataset.skus);
    const nodes = [];
    const seenGroups = new Set();
    for (const sku of skus) {
      try {
        const response = await request(`/artwork-note-files?sku=${encodeURIComponent(sku)}`);
        const data = await response.json();
        for (const file of data.items || []) {
          if (file.groupId && seenGroups.has(file.downloadPath)) continue;
          if (file.groupId) seenGroups.add(file.downloadPath);
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'aw-note-file-download';
          button.textContent = `${file.groupId ? '本组共用 · ' : skus.length > 1 ? sku + ' · ' : ''}${file.filename}`;
          button.title = '下载图需附件';
          button.onclick = async e => {
            e.stopPropagation();
            button.disabled = true;
            try { await download(file.id, file.filename, file.downloadPath); }
            catch (error) { window.alert(error.message); }
            finally { button.disabled = false; }
          };
          nodes.push(button);
        }
      } catch (error) {
        const message = document.createElement('div');
        message.textContent = `${sku}: ${error.message}`;
        nodes.push(message);
      }
    }
    box.replaceChildren(...nodes);
    if (!nodes.length) box.textContent = '暂无图需附件';
  }

  document.addEventListener('toggle', event => {
    const details = event.target;
    if (details.matches?.('details.aw-note-files') && details.open) return load(details);
  }, true);
  window.ArtworkNoteFiles = { download, markup };
})();

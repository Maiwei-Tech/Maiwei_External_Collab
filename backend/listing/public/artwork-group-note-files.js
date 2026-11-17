(function () {
  function create(root) {
    const input = root.querySelector('input');
    const pick = root.querySelector('[data-file-pick]');
    const list = root.querySelector('[data-file-list]');
    const message = root.querySelector('[data-file-message]');
    let pending = [], saved = [], groupId = null, version = 0, busy = false;
    const notify = text => { message.textContent = text; };

    async function request(path, options) {
      const response = await window._apiFetch(path, options);
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || '图需附件请求失败');
      return data;
    }
    function row(name, state, action, label) {
      const node = document.createElement('div');
      node.className = 'aw-group-file-row';
      const title = document.createElement('span'); title.textContent = name;
      const status = document.createElement('span'); status.textContent = state;
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'aw-note-file-download';
      button.textContent = label; button.disabled = busy;
      button.setAttribute('aria-label', `${label} ${name}`); button.onclick = action;
      node.append(title, status, button);
      return node;
    }
    function render() {
      pick.disabled = input.disabled = busy;
      const nodes = saved.map(file => {
        const node = row(file.filename, '已保存 · 本组共用', async () => {
          const token = version;
          try { await window.ArtworkNoteFiles.download(file.id, file.filename, file.downloadPath); }
          catch (error) { if (token === version) notify(error.message); }
        }, '下载');
        const remove = document.createElement('button');
        remove.type = 'button'; remove.textContent = '删除'; remove.className = 'aw-note-file-download';
        remove.disabled = busy; remove.setAttribute('aria-label', `删除 ${file.filename}`);
        remove.onclick = async () => {
          if (!window.confirm('删除这份本组共用的图需附件？所有成员将不再看到它。')) return;
          const token = version;
          remove.disabled = true;
          try {
            await request(file.downloadPath, { method: 'DELETE' });
            if (token !== version) return;
            saved = saved.filter(item => item.id !== file.id); render(); notify('附件已删除');
          } catch (error) { if (token === version) { notify(error.message); remove.disabled = false; } }
        };
        node.append(remove); return node;
      });
      for (const item of pending) nodes.push(row(item.file.name, item.error || '待上传', () => {
        pending = pending.filter(value => value !== item); render();
      }, '移除'));
      list.replaceChildren(...nodes);
    }
    pick.onclick = () => input.click();
    input.addEventListener('change', () => {
      const rejected = [];
      for (const file of input.files || []) {
        if (!/\.xlsx?$/i.test(file.name) || !file.size || file.size > 20 * 1024 * 1024) {
          rejected.push(file.name); continue;
        }
        if (!pending.some(p => p.file.name === file.name && p.file.size === file.size && p.file.lastModified === file.lastModified)) {
          pending.push({ file, error: '' });
        }
      }
      input.value = ''; render();
      notify(rejected.length ? `${rejected.join('、')}：请选择非空的 .xlsx / .xls 文件，每份不超过20MB。` : '文件将在保存关联时上传。');
    });
    return {
      hasPending: () => pending.length > 0,
      setBusy(value) { busy = value; render(); },
      reset() { version++; pending = []; saved = []; groupId = null; busy = false; input.value = ''; render(); notify(''); },
      async load(id) {
        const token = ++version; groupId = id; saved = []; notify('附件加载中…'); render();
        try {
          const data = await request(`/artwork-groups/${id}/note-files`);
          if (token !== version) return;
          saved = data.items || []; render(); notify(saved.length ? '' : '暂无本组共用附件');
        } catch (error) { if (token === version) notify(`附件读取失败：${error.message}`); }
      },
      async upload(id) {
        if (!pending.length) return 0;
        ++version; groupId = id; busy = true; render(); let count = 0;
        try {
          for (const item of pending.slice()) {
            const body = new FormData(); body.append('file', item.file);
            try {
              const data = await request(`/artwork-groups/${groupId}/note-files`, { method: 'POST', body });
              if (!data.item) throw new Error('未收到附件保存结果，请重试核验');
              if (!saved.some(file => file.id === data.item.id)) saved.push(data.item);
              pending = pending.filter(value => value !== item); count++; render();
            } catch (error) {
              item.error = error.message;
              notify('关联已保存，未成功的附件已保留；再次保存会重试，不重复新建关联。');
              throw new Error(`${item.file.name}：${error.message}`);
            }
          }
          notify('本组图需附件已保存'); return count;
        } finally { busy = false; render(); }
      }
    };
  }
  window.ArtworkGroupFiles = { create };
})();

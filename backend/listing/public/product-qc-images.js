/* SKU 质检图只读预览；领星内部地址通过带鉴权的接口读取，不混入 Listing 套图。 */
(function (root) {
  function mount(container, urls, fetchImage) {
    const items = Array.isArray(urls) ? urls : [];
    const controller = new AbortController();
    const cache = new Map(), blobs = new Set();
    let disposed = false, queue = Promise.resolve(), viewer = null, active = 0, revision = 0;
    let previousFocus = null;
    container.replaceChildren();
    if (!items.length) {
      container.textContent = '暂无质检图片';
      container.classList.add('loading-inline');
      return { dispose() {} };
    }
    container.classList.add('detail-image-strip');

    function load(index) {
      if (cache.has(index)) return cache.get(index);
      const url = items[index];
      const promise = queue.catch(() => {}).then(async () => {
        if (disposed) throw new Error('已关闭');
        if (/^https?:\/\//i.test(url)) return url;
        if (!/^\/api\/listing\/(?:product|artwork)-qc-image\?/.test(url)) throw new Error('图片地址无效');
        const response = await fetchImage(url, { signal: controller.signal });
        if (!response.ok) throw new Error('图片读取失败，请重试');
        const blob = await response.blob();
        if (!blob.type.startsWith('image/')) throw new Error('图片暂不可用');
        if (disposed) throw new Error('已关闭');
        const objectUrl = URL.createObjectURL(blob);
        blobs.add(objectUrl);
        return objectUrl;
      });
      cache.set(index, promise);
      queue = promise;
      promise.catch(() => cache.delete(index));
      return promise;
    }

    function close() {
      revision++;
      if (viewer) viewer.remove();
      viewer = null;
      document.removeEventListener('keydown', keydown, true);
      if (previousFocus?.isConnected) previousFocus.focus();
    }

    function keydown(event) {
      if (!viewer) return;
      if (['Escape', 'ArrowLeft', 'ArrowRight', 'Tab'].includes(event.key)) {
        event.preventDefault();
        event.stopImmediatePropagation();
        if (event.key === 'Escape') close();
        else if (event.key === 'ArrowLeft') show(active - 1);
        else if (event.key === 'ArrowRight') show(active + 1);
        else {
          const buttons = [...viewer.querySelectorAll('button')].filter(b => !b.hidden);
          const next = buttons.indexOf(document.activeElement) + (event.shiftKey ? -1 : 1);
          buttons[(next + buttons.length) % buttons.length].focus();
        }
      }
    }

    async function show(index) {
      if (disposed) return;
      active = (index + items.length) % items.length;
      if (!viewer) {
        previousFocus = document.activeElement;
        viewer = document.createElement('div');
        viewer.className = 'image-viewer show qc-image-viewer';
        viewer.setAttribute('role', 'dialog');
        viewer.setAttribute('aria-modal', 'true');
        viewer.setAttribute('aria-label', '质检图片预览');
        viewer.innerHTML = '<button type="button" class="image-viewer-close" aria-label="关闭质检图片">×</button>' +
          '<button type="button" class="image-viewer-nav prev" aria-label="上一张质检图片">‹</button>' +
          '<img hidden alt="质检图片"><div class="qc-viewer-status" role="status"></div>' +
          '<button type="button" class="image-viewer-nav next" aria-label="下一张质检图片">›</button>' +
          '<div class="image-viewer-counter"></div>';
        viewer.querySelector('.image-viewer-close').onclick = close;
        viewer.querySelector('.prev').onclick = () => show(active - 1);
        viewer.querySelector('.next').onclick = () => show(active + 1);
        viewer.querySelectorAll('.image-viewer-nav').forEach(b => { b.hidden = items.length === 1; });
        viewer.onclick = event => { if (event.target === viewer) close(); };
        document.body.appendChild(viewer);
        document.addEventListener('keydown', keydown, true);
        viewer.querySelector('.image-viewer-close').focus();
      }
      const current = ++revision, selected = active, image = viewer.querySelector('img'), status = viewer.querySelector('[role=status]');
      viewer.querySelector('.image-viewer-counter').textContent = `${active + 1} / ${items.length}`;
      image.hidden = true;
      image.removeAttribute('src');
      image.alt = `质检图片 ${active + 1}`;
      status.textContent = '图片加载中…';
      image.onload = () => { if (current === revision) { image.hidden = false; status.textContent = ''; } };
      image.onerror = () => {
        if (current === revision) {
          cache.delete(selected);
          status.textContent = '图片加载失败，请关闭后点击重试';
        }
      };
      try {
        const src = await load(active);
        if (!disposed && current === revision) image.src = src;
      } catch (error) {
        if (!disposed && current === revision) status.textContent = error.message;
      }
    }

    async function loadThumbnail(button, index) {
      const status = button.querySelector('.qc-image-status'), image = button.querySelector('img');
      try {
        const src = await load(index);
        if (disposed) return;
        image.onload = () => { image.hidden = false; status.textContent = ''; };
        image.onerror = () => { cache.delete(index); image.hidden = true; status.textContent = '加载失败，点击重试'; };
        image.src = src;
      } catch (_) {
        if (!disposed) status.textContent = '加载失败，点击重试';
      }
    }

    const observer = typeof IntersectionObserver === 'undefined' ? null : new IntersectionObserver(entries => {
      entries.filter(entry => entry.isIntersecting).forEach(entry => {
        observer.unobserve(entry.target);
        loadThumbnail(entry.target, Number(entry.target.dataset.qcIndex));
      });
    });
    items.forEach((_, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'detail-image-item qc-image-button';
      button.dataset.qcIndex = index;
      button.setAttribute('aria-label', `查看质检图片 ${index + 1}`);
      button.innerHTML = '<img hidden decoding="async" alt=""><small class="qc-image-status">加载中…</small><span></span>';
      button.querySelector('span').textContent = index + 1;
      button.onclick = () => { loadThumbnail(button, index); show(index); };
      container.appendChild(button);
      if (observer) observer.observe(button);
      else loadThumbnail(button, index);
    });
    return {
      dispose() {
        disposed = true;
        controller.abort();
        observer?.disconnect();
        close();
        blobs.forEach(url => URL.revokeObjectURL(url));
        blobs.clear();
      }
    };
  }
  root.ProductQcImages = { mount };
})(window);

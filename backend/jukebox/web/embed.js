(function installSonicJukebox(window, document) {
  'use strict';

  var mounted = new WeakMap();
  var sequence = 0;
  var REFRESH_MS = 5 * 60 * 1000;
  var LOGIN_TIMEOUT_MS = 12000;

  function heightInPixels(value, fallback) {
    if (typeof value !== 'number' || !Number.isFinite(value)) return fallback;
    return Math.round(Math.min(3000, Math.max(300, value))) + 'px';
  }

  function nextRequestId() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') return window.crypto.randomUUID();
    // This is a correlation ID, never an authentication credential.
    sequence += 1;
    return 'sonic-' + sequence + '-' + Math.random().toString(36).slice(2);
  }

  function mount(options) {
    options = options || {};
    var element = options.element;
    if (typeof element === 'string') {
      try { element = document.querySelector(element); } catch (_) { element = null; }
    }
    if (!(element instanceof HTMLElement)) throw new TypeError('请提供有效的点歌台容器元素或 CSS 选择器。');
    if (typeof options.getAssertion !== 'function') throw new TypeError('getAssertion 必须从网站已登录后端获取登录断言。');
    var url;
    try { url = new URL(options.url || '/music/join?sso=1', window.location.href); } catch (_) { throw new TypeError('点歌台网址无效。'); }
    if (url.protocol !== 'http:' && url.protocol !== 'https:') throw new TypeError('点歌台网址必须使用 HTTP 或 HTTPS。');
    if (url.username || url.password) throw new TypeError('点歌台网址不能包含账号凭据。');
    if (url.origin !== window.location.origin) throw new TypeError('请使用同源点歌台网址，并通过网站反向代理接入访客服务。');
    url.searchParams.set('sso', '1');

    var previous = mounted.get(element);
    if (previous) previous.destroy();

    var wrapper = document.createElement('div');
    var frame = document.createElement('iframe');
    var notice = document.createElement('div');
    var message = document.createElement('p');
    var retry = document.createElement('button');
    wrapper.style.width = '100%';
    frame.title = '声屿公共点歌台';
    frame.style.width = '100%';
    frame.style.height = heightInPixels(options.height, '720px');
    frame.style.minHeight = '300px';
    frame.style.maxHeight = '3000px';
    frame.style.border = '0';
    frame.style.borderRadius = '16px';
    frame.referrerPolicy = 'strict-origin-when-cross-origin';
    notice.setAttribute('role', 'status');
    notice.setAttribute('aria-live', 'polite');
    notice.style.padding = '24px';
    notice.style.color = '#172b49';
    notice.style.background = '#f4f8ff';
    notice.style.borderRadius = '16px';
    notice.style.font = '14px/1.6 system-ui, sans-serif';
    retry.type = 'button';
    retry.textContent = '重新验证登录';
    retry.style.cursor = 'pointer';
    retry.style.padding = '8px 14px';
    notice.appendChild(message);
    notice.appendChild(retry);
    wrapper.appendChild(notice);
    wrapper.appendChild(frame);

    var destroyed = false;
    var loaded = false;
    var ready = false;
    var failed = false;
    var authenticated = false;
    var documentEpoch = 0;
    var pending = null;
    var refreshTimer = null;
    var loadTimer = null;

    function showNotice(text, canRetry) {
      frame.hidden = true;
      frame.style.display = 'none';
      notice.hidden = false;
      message.textContent = text;
      retry.hidden = !canRetry;
    }

    function clearRefresh() {
      window.clearTimeout(refreshTimer);
      refreshTimer = null;
      window.clearTimeout(loadTimer);
      loadTimer = null;
    }

    function cancelPending() {
      if (!pending) return;
      var operation = pending;
      pending = null;
      window.clearTimeout(operation.timeout);
      operation.resolve(false);
    }

    function isCurrent(operation) {
      return !destroyed && pending === operation && operation.epoch === documentEpoch;
    }

    function fail(operation, code, text) {
      if (!isCurrent(operation)) return;
      cancelPending();
      clearRefresh();
      failed = true;
      authenticated = false;
      showNotice(text, true);
      if (typeof options.onError === 'function') {
        var error = new Error(text);
        error.code = code;
        // Upstream errors and assertion values never reach host UI or logs.
        try { options.onError(error); } catch (_) { /* Host callbacks cannot restart renewal. */ }
      }
    }

    function login() {
      if (destroyed) return Promise.resolve(false);
      if (pending) return pending.promise;
      clearRefresh();
      failed = false;
      authenticated = false;
      showNotice('正在验证网站登录…', false);
      var operation = { requestId: nextRequestId(), epoch: documentEpoch, posted: false };
      operation.promise = new Promise(function (resolve) { operation.resolve = resolve; });
      pending = operation;
      operation.timeout = window.setTimeout(function () {
        if (isCurrent(operation) && operation.retryAfterReady) {
          // The sole recovery path: a load fallback preceded the first ready
          // message and received no ACK. Wait its full window before a fresh
          // request so an already-running guest exchange is not interrupted.
          pending = null;
          login().then(operation.resolve);
          return;
        }
        fail(operation, 'LOGIN_TIMEOUT', '点歌台未确认登录，请检查网络后重新验证。');
      }, LOGIN_TIMEOUT_MS);
      Promise.resolve().then(function () {
        if (!isCurrent(operation)) return null;
        return options.getAssertion();
      }).then(function (assertion) {
        if (!isCurrent(operation)) return;
        if (typeof assertion !== 'string' || !assertion.trim() || assertion.length > 4096) {
          fail(operation, 'INVALID_ASSERTION', '网站登录验证未完成，请重新登录网站后重试。');
          return;
        }
        operation.posted = true;
        frame.contentWindow.postMessage({
          type: 'sonic-jukebox:login',
          assertion: assertion,
          requestId: operation.requestId,
        }, url.origin);
      }).catch(function () {
        fail(operation, 'WEBSITE_LOGIN_FAILED', '网站登录验证未完成，请重新登录网站后重试。');
      });
      return operation.promise;
    }

    function onMessage(event) {
      if (destroyed || event.source !== frame.contentWindow || event.origin !== url.origin) return;
      var data = event.data;
      if (!data || typeof data !== 'object') return;
      if (data.type === 'sonic-jukebox:resize') {
        frame.style.height = heightInPixels(data.height, frame.style.height);
        return;
      }
      if (data.type === 'sonic-jukebox:ready') {
        if (ready) return;
        ready = true;
        window.clearTimeout(loadTimer);
        loadTimer = null;
        if (failed || authenticated) return;
        // Preserve an exchange the guest may already be processing. If the
        // early message was discarded, allow one fresh attempt at timeout.
        if (pending && pending.posted) pending.retryAfterReady = true;
        login();
        return;
      }
      var operation = pending;
      if (!operation || !operation.posted || data.requestId !== operation.requestId || !isCurrent(operation)) return;
      if (data.type === 'sonic-jukebox:error') {
        fail(operation, 'LOGIN_REJECTED', '点歌台未能验证网站登录，请重新验证或联系网站管理员。');
      } else if (data.type === 'sonic-jukebox:authenticated') {
        window.clearTimeout(operation.timeout);
        pending = null;
        authenticated = true;
        failed = false;
        notice.hidden = true;
        frame.hidden = false;
        frame.style.display = 'block';
        operation.resolve(true);
        refreshTimer = window.setTimeout(login, REFRESH_MS);
      }
    }

    function onLoad() {
      if (destroyed) return;
      if (loaded) {
        documentEpoch += 1;
        ready = false;
        failed = false;
        authenticated = false;
        cancelPending();
        clearRefresh();
        showNotice('正在验证网站登录…', false);
      }
      loaded = true;
      if (!ready && !pending && !failed) loadTimer = window.setTimeout(login, 300);
    }

    function destroy() {
      if (destroyed) return;
      destroyed = true;
      documentEpoch += 1;
      cancelPending();
      clearRefresh();
      window.removeEventListener('message', onMessage);
      frame.removeEventListener('load', onLoad);
      retry.removeEventListener('click', login);
      wrapper.remove();
      if (mounted.get(element) === controller) mounted.delete(element);
    }

    var controller = { destroy: destroy, refreshLogin: login };
    mounted.set(element, controller);
    window.addEventListener('message', onMessage);
    frame.addEventListener('load', onLoad);
    retry.addEventListener('click', login);
    showNotice('正在验证网站登录…', false);
    frame.src = url.href;
    element.appendChild(wrapper);
    return controller;
  }

  window.SonicJukebox = Object.freeze({ mount: mount });
})(window, document);

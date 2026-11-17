/**
 * 门户认证垫片 —— 所有 /api/product-lifecycle/* 请求自动带上 JWT。
 *
 * 门户不是靠 cookie 直接认证的:cookie `authorized-token` 里存的是一段 JSON,
 * 真正的 JWT 在它的 accessToken 字段里,要手动取出来塞进 Authorization: Bearer。
 * (口径抄自 listing/public/app.js 的 _getMainPortalJwt,两边保持一致。)
 *
 * ★ 这一层是必须的:静态页跟门户同域,浏览器会自动带上 cookie,但后端读的是
 *   Authorization 头,不读这个 cookie —— 所以「已登录」但接口照样 401。
 *   实测就是这么掉进去的:页面 200、四个 API 全 401。
 */
(function () {
  function portalJwt() {
    try {
      const c = document.cookie
        .split("; ")
        .find(x => x.startsWith("authorized-token="));
      if (!c) return null;
      const raw = decodeURIComponent(c.split("=").slice(1).join("="));
      return JSON.parse(raw)?.accessToken || null;
    } catch {
      return null;
    }
  }

  const rawFetch = window.fetch.bind(window);

  // 只拦我们自己的接口,别碰页面里其它请求
  window.fetch = function (input, init) {
    const url = typeof input === "string" ? input : (input && input.url) || "";
    if (!url.includes("/api/product-lifecycle/")) return rawFetch(input, init);

    const opts = Object.assign({}, init);
    opts.headers = new Headers((init && init.headers) || {});
    const tk = portalJwt();
    if (tk) opts.headers.set("Authorization", "Bearer " + tk);
    opts.credentials = opts.credentials || "same-origin";

    return rawFetch(input, opts).then(res => {
      if (res.status === 401) {
        // 没登录 / session 过期:说人话,并给一条能点的回登录入口。
        // 不自动跳转 —— 用户可能正开着别的东西,跳走会打断他。
        showAuthBanner(tk
          ? "登录状态已过期,请重新登录门户后刷新本页"
          : "未检测到门户登录态,请先登录门户再打开本页");
      } else if (res.status === 403) {
        showAuthBanner("你的账号没有「产品生命全周期」菜单权限,找管理员在「菜单权限」页开通");
      }
      return res;
    });
  };

  let banner = null;
  function showAuthBanner(msg) {
    if (banner) {
      banner.querySelector("span").textContent = msg;
      return;
    }
    banner = document.createElement("div");
    banner.style.cssText =
      "position:fixed;left:0;right:0;top:0;z-index:9999;padding:11px 16px;" +
      "background:#7a2226;color:#fff;font-size:13px;display:flex;gap:14px;align-items:center";
    banner.innerHTML =
      '<span></span><a href="/" target="_blank" style="color:#fff;text-decoration:underline">' +
      "去登录门户</a>" +
      '<a href="javascript:location.reload()" style="color:#fff;text-decoration:underline">刷新本页</a>';
    banner.querySelector("span").textContent = msg;
    document.body.appendChild(banner);
    document.body.style.paddingTop = "42px";
  }
})();

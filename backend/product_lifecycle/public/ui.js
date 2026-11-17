/* 物流渠道洞察 —— 界面增强层(2026-08-18)。
 *
 * 只做三件视觉上的事,**不碰任何数据逻辑、不发任何请求**:
 *   ① 给顶栏导航注入手绘描边 SVG 图标
 *   ② 表格密度切换(紧凑 / 标准 / 宽松),记在 localStorage
 *   ③ 给卡片/面板写交错动画序号 --i
 *
 * ★ 为什么用 JS 注入而不是直接改 5 个 HTML:
 *   导航那段 markup 在 4 个页面里一字不差地重复了 4 遍。改 HTML 等于同一件事
 *   写四遍,以后加一个页面还得记得同步。按 href 注入,加页面时只改这里一处。
 *
 * ★ 图标全部手绘,不引图标库、不用 emoji:
 *   viewBox 0 0 24 24 / stroke 描边 / fill:none / currentColor 继承 /
 *   端点与拐角统一 round / stroke-width 在 CSS 里统一给 1.6。
 *   继承 currentColor 的好处是选中态导航字变白时,图标自动跟着变白。
 *
 * ★ 全程 defensive:lifecycle.html 没有 <nav>,任何一步取不到元素就静默跳过。
 *   这是纯装饰层,它自己出问题绝不能把页面搞坏。
 */
(function () {
  "use strict";

  /* ── ① 导航图标 ──────────────────────────────────────────────
     key = href 里的页面名。路径都按 24×24 网格画,视觉重量尽量接近。 */
  var ICONS = {
    // BI 看板:柱状图,一条基线 + 三根不等高的柱
    "index": '<path d="M3 21h18"/><path d="M6.5 21V11"/><path d="M12 21V4.5"/><path d="M17.5 21v-6.5"/>',
    // 轨迹地图:两个端点节点 + 一条蜿蜒的路由线
    "map": '<circle cx="5" cy="5" r="2"/><circle cx="19" cy="19" r="2"/>' +
           '<path d="M7 5h5a4 4 0 0 1 0 8H9.5a3 3 0 0 0 0 6H17"/>',
    // 报价对比:天平,两端各挂一个秤盘
    "quotes": '<circle cx="12" cy="4" r="1.6"/><path d="M12 5.7V21"/><path d="M8 21h8"/>' +
              '<path d="M4 8h16"/><path d="M4 8 1.7 13h4.6L4 8Z"/><path d="M20 8l-2.3 5h4.6L20 8Z"/>',
    // 发货流向:一路进、两路出,带箭头
    "flow": '<path d="M2.5 12H8"/><path d="M8 12c4.5 0 3.5-6 8-6h4.5"/>' +
            '<path d="M8 12c4.5 0 3.5 6 8 6h4.5"/>' +
            '<path d="M18 3.2 20.8 6 18 8.8"/><path d="M18 15.2 20.8 18 18 20.8"/>'
  };

  function iconFor(href) {
    var m = String(href || "").match(/([a-z_-]+)\.html/i);
    return m ? ICONS[m[1].toLowerCase()] : null;
  }

  function paintNav() {
    var links = document.querySelectorAll("header nav a");
    for (var i = 0; i < links.length; i++) {
      var a = links[i];
      if (a.querySelector("svg")) continue;              // 幂等:重复跑不会叠加
      var d = iconFor(a.getAttribute("href"));
      if (!d) continue;
      // 原有文字包进 <span>,窄屏时只隐藏文字、保留图标
      var label = a.textContent.trim();
      a.textContent = "";
      a.insertAdjacentHTML("afterbegin",
        '<svg viewBox="0 0 24 24" aria-hidden="true">' + d + "</svg>");
      var s = document.createElement("span");
      s.textContent = label;
      a.appendChild(s);
      if (!a.getAttribute("title")) a.setAttribute("title", label);
    }
  }

  /* ── ② 表格密度 ──────────────────────────────────────────────
     密集看板的通行做法是把密度做成**命名档位**而不是一个写死的行高 ——
     同一张表,盘点时想一屏多塞几行,汇报时想看得松一点。 */
  var MODES = [
    { k: "dense", t: "紧凑" },
    { k: "normal", t: "标准" },
    { k: "cozy", t: "宽松" }
  ];
  var KEY = "plc.density";

  function applyDensity(k) {
    document.body.setAttribute("data-density", k);
    var btns = document.querySelectorAll(".density button");
    for (var i = 0; i < btns.length; i++) {
      btns[i].className = btns[i].getAttribute("data-k") === k ? "on" : "";
    }
    try { localStorage.setItem(KEY, k); } catch (e) { /* 隐私模式下写不了,无所谓 */ }
  }

  function buildDensity() {
    var header = document.querySelector("header");
    if (!header || header.querySelector(".density")) return;
    // 表格是这个模块的主体;页面上一张表都没有就不放这个开关
    if (!document.querySelector("table")) return;

    var box = document.createElement("div");
    box.className = "density";
    for (var i = 0; i < MODES.length; i++) {
      var b = document.createElement("button");
      b.type = "button";
      b.textContent = MODES[i].t;
      b.setAttribute("data-k", MODES[i].k);
      b.title = "表格密度:" + MODES[i].t;
      b.onclick = (function (k) { return function () { applyDensity(k); }; })(MODES[i].k);
      box.appendChild(b);
    }
    var meta = header.querySelector(".meta");
    if (meta) header.insertBefore(box, meta); else header.appendChild(box);

    var saved = "normal";
    try { saved = localStorage.getItem(KEY) || "normal"; } catch (e) { /* 同上 */ }
    applyDensity(saved);
  }

  /* ── ③ 交错动画序号 ──────────────────────────────────────────
     只给首屏前 12 个元素排序号。再往后延迟就长到让人等了 ——
     动效是用来消化「内容出现」这一下的,不是用来表演的。 */
  function stagger() {
    var els = document.querySelectorAll(".card, .panel, .note");
    for (var i = 0; i < els.length && i < 12; i++) {
      els[i].style.setProperty("--i", String(i));
    }
  }

  /* ── ④ 名词解释浮层(2026-08-27)────────────────────────────────
     运营问「P90 是什么意思」。这类统计名词不该靠人去问 —— 把解释挂在原地。

     ★ 用一个**全局浮层**而不是 CSS ::after:
       表头在 .scroll 容器里,overflow 会把绝对定位的伪元素裁掉;
       而且表头是 sticky 的,伪元素还会被后面的行盖住。
       挂到 body 上按 rect 定位,这两件事都不存在。
     ★ 不用原生 title:它要悬停一秒才出、样式不可控、换行只能靠 &#10;,
       而这些解释有三四行,原生气泡读起来很难受。原生 title 仍然保留在
       行级(rank_reason 那种),不冲突 —— 我们只接管 [data-tip]。
     ★ 事件挂在 document 上(委托):表格是异步渲染的,直接绑元素会绑不上。
     ★ 键盘可达:th 给 tabindex,focus 也出浮层 —— 只能鼠标看的解释等于没有。 */
  var TIP_EL = null;

  function tipNode() {
    if (TIP_EL && TIP_EL.isConnected) return TIP_EL;
    TIP_EL = document.createElement("div");
    TIP_EL.className = "ui-tip";
    TIP_EL.setAttribute("role", "tooltip");
    document.body.appendChild(TIP_EL);
    return TIP_EL;
  }

  function showTip(el) {
    var raw = el.getAttribute("data-tip");
    if (!raw) return;
    var cut = raw.indexOf("|");
    var head = cut > -1 ? raw.slice(0, cut) : "";
    var body = cut > -1 ? raw.slice(cut + 1) : raw;
    var t = tipNode();
    // 只做两件轻量排版:** 加粗、换行。textContent 建节点,不拼 innerHTML。
    t.textContent = "";
    if (head) {
      var h = document.createElement("div");
      h.className = "ui-tip-h";
      h.textContent = head;
      t.appendChild(h);
    }
    var b = document.createElement("div");
    b.className = "ui-tip-b";
    body.split("\n").forEach(function (line, i) {
      if (i) b.appendChild(document.createElement("br"));
      line.split("**").forEach(function (seg, j) {
        if (!seg) return;
        if (j % 2) {
          var s = document.createElement("b");
          s.textContent = seg;
          b.appendChild(s);
        } else {
          b.appendChild(document.createTextNode(seg));
        }
      });
    });
    t.appendChild(b);

    t.style.visibility = "hidden";
    t.classList.add("on");
    var r = el.getBoundingClientRect();
    var tr = t.getBoundingClientRect();
    var pad = 8;
    // 优先出在下方;下方放不下就翻到上方。左右夹在视口内。
    var top = r.bottom + 8;
    if (top + tr.height > window.innerHeight - pad) {
      top = Math.max(pad, r.top - tr.height - 8);
    }
    var left = r.left + r.width / 2 - tr.width / 2;
    left = Math.max(pad, Math.min(left, window.innerWidth - tr.width - pad));
    t.style.top = Math.round(top) + "px";
    t.style.left = Math.round(left) + "px";
    t.style.visibility = "";
  }

  function hideTip() {
    if (TIP_EL) TIP_EL.classList.remove("on");
  }

  function bindTips() {
    document.addEventListener("mouseover", function (e) {
      var el = e.target && e.target.closest ? e.target.closest("[data-tip]") : null;
      if (el) { try { showTip(el); } catch (err) { /* 装饰层 */ } }
    });
    document.addEventListener("mouseout", function (e) {
      var el = e.target && e.target.closest ? e.target.closest("[data-tip]") : null;
      if (el && !(e.relatedTarget && el.contains(e.relatedTarget))) hideTip();
    });
    document.addEventListener("focusin", function (e) {
      var el = e.target && e.target.closest ? e.target.closest("[data-tip]") : null;
      if (el) { try { showTip(el); } catch (err) { /* 装饰层 */ } }
    });
    document.addEventListener("focusout", hideTip);
    // 滚动/改窗口时位置就不对了,直接收起来 —— 跟随重算不值这个复杂度。
    window.addEventListener("scroll", hideTip, true);
    window.addEventListener("resize", hideTip);
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") hideTip();
    });
  }

  /* 有解释的元素给个 tabindex + 视觉提示(下划虚线),否则没人知道能悬停。 */
  function markTips() {
    var els = document.querySelectorAll("[data-tip]");
    for (var i = 0; i < els.length; i++) {
      if (!els[i].hasAttribute("tabindex")) els[i].setAttribute("tabindex", "0");
    }
  }

  // 页面异步渲染完新内容后调一下,给新出现的 [data-tip] 补 tabindex。
  window.UITips = { mark: markTips, hide: hideTip };

  function boot() {
    try { paintNav(); } catch (e) { /* 装饰层不许影响页面 */ }
    try { buildDensity(); } catch (e) { /* 同上 */ }
    try { stagger(); } catch (e) { /* 同上 */ }
    try { bindTips(); markTips(); } catch (e) { /* 同上 */ }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }

  // 表格是各页异步加载后才渲染的,那时密度开关可能还没建出来 —— 补一次。
  // markTips 也要补:表头虽然是静态的,但卡片区是 load 之后才写进去的。
  window.addEventListener("load", function () {
    try { buildDensity(); stagger(); markTips(); } catch (e) { /* 同上 */ }
  });
})();

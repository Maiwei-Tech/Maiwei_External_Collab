/* The API enforces menu + store ACL. The operator selector only controls placement. */
(() => {
  const tabs = document.getElementById("merch-view-tabs"),
    select = document.getElementById("person-select");
  if (!tabs || !select) return;
  const button = document.createElement("button");
  button.id = "tab-a89-improvement";
  button.type = "button";
  button.className = "merch-view-tab";
  button.textContent = "DEMO-2E96-UK 改善跟踪";
  button.hidden = true;
  tabs.appendChild(button);
  const section = document.createElement("section");
  section.id = "a89-improvement-host";
  section.hidden = true;
  tabs.after(section);
  const style = document.createElement("style");
  style.textContent =
    "body.a89-improvement-mode .main-content>:not(#merch-view-tabs):not(#a89-improvement-host){display:none!important}body.a89-improvement-mode .sidebar-left,body.a89-improvement-mode .sidebar-right{display:none!important}#a89-improvement-host[hidden],#tab-a89-improvement[hidden]{display:none!important}#a89-improvement-frame{display:block;width:100%;border:0;min-height:900px}";
  document.head.appendChild(style);
  let frame,
    seq = 0;
  window.refreshA89Improvement = () =>
    frame?.contentWindow.postMessage({ type: "a89-refresh" }, location.origin);
  window.a89ImprovementAvailable = false;
  window.syncA89View = (tab) => {
    const active = tab === "improvement" && window.a89ImprovementAvailable;
    document.body.classList.toggle("a89-improvement-mode", active);
    button.classList.toggle("active", active);
    section.hidden = !active;
    if (active && !frame) {
      frame = document.createElement("iframe");
      frame.id = "a89-improvement-frame";
      frame.title = "A89-UK经营改善跟踪";
      frame.src = "/mwkj2-app/a89-improvement.html?v=20261019-a89-sort";
      section.appendChild(frame);
    }
  };
  async function sync() {
    const version = ++seq;
    window.a89ImprovementAvailable = false;
    button.hidden = true;
    if (typeof merchViewTab !== "undefined" && merchViewTab === "improvement")
      switchMerchViewTab("dashboard");
    if (frame) {
      frame.remove();
      frame = null;
    }
    if (select.value !== "演示人员008") return;
    try {
      const response = await AUTH.fetch("/api/store-improvement/context");
      if (version !== seq || select.value !== "演示人员008" || !response.ok) return;
      window.a89ImprovementAvailable = true;
      button.hidden = false;
    } catch (_error) {
      /* Scope cannot be verified: keep the entry hidden. */
    }
  }
  button.onclick = () => switchMerchViewTab("improvement");
  select.addEventListener("change", sync);
  if (typeof filterInitPromise !== "undefined") filterInitPromise.finally(sync);
  else sync();
  window.addEventListener("message", (e) => {
    if (
      e.origin !== location.origin ||
      !frame ||
      e.source !== frame.contentWindow ||
      e.data?.type !== "a89-height"
    )
      return;
    if (Number.isFinite(e.data.height))
      frame.style.height =
        Math.max(600, Math.min(30000, e.data.height + 4)) + "px";
  });
})();

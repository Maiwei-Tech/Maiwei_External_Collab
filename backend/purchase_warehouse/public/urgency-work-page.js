(() => {
  "use strict";
  try {
    if (parent !== window) {
      const sync = () =>
        document.documentElement.classList.toggle(
          "dark",
          parent.document.documentElement.classList.contains("dark"),
        );
      sync();
      new MutationObserver(sync).observe(parent.document.documentElement, {
        attributes: true,
        attributeFilter: ["class"],
      });
    }
  } catch (_) {}
  const p = new URLSearchParams(location.search),
    kind = p.get("kind"),
    id = Number(p.get("id"));
  const open = () =>
    kind && id
      ? WarehouseUrgencyWork.openDetail(kind, id)
      : WarehouseUrgencyWork.openList();
  document.getElementById("openWork").onclick = open;
  open();
})();

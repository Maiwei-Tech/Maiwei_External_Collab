import type { StockItem, StockPart } from "@/api/stock-check";

type Stock = StockItem | StockPart;

export function hasProcessingReservation(stock: Stock): boolean {
  const reservation = stock.processing_reservation;
  return (
    !!reservation &&
    (reservation.status !== "ready" ||
      (reservation.quantity ?? 0) > 0 ||
      !!reservation.affected_parts?.length)
  );
}

/** Reference quantities have already been reconciled by the backend; never subtract twice. */
export function processingReference(stock: Stock): number | null {
  const reservation = stock.processing_reservation;
  const value = reservation?.reference_quantity;
  return reservation?.status === "ready" &&
    typeof value === "number" &&
    Number.isFinite(value) &&
    value >= 0
    ? value
    : null;
}

export function processingReservationLabel(stock: Stock): string {
  const reservation = stock.processing_reservation;
  if (reservation?.affected_parts?.length) return "子件有加工预留";
  if (reservation?.quantity != null && reservation.quantity > 0)
    return `${reservation.status === "ready" ? "含" : "已知"}加工预留 ${reservation.quantity} ${"combo" in stock && stock.combo ? "套" : "件"}`;
  return "加工预留待核";
}

/** Keep export notes bounded, retaining the summary and explicitly marking omitted details. */
export function processingReservationNote(
  stock: Stock,
  detail = false
): string {
  if (!hasProcessingReservation(stock)) return "";
  const reservation = stock.processing_reservation!;
  const reference = processingReference(stock);
  const unit = "combo" in stock && stock.combo ? "套" : "件";
  const summary = stock.combo_supply
    ? `${processingReservationLabel(stock)}；组合数量以本款采购/加工归属核验为准，子件预留不再重复扣减。`
    : `${processingReservationLabel(stock)}；${reference === null ? "预留尚未核全，合计未扣除预留，请手动核对计划数量。" : `扣除已核预留后参考 ${reference} ${unit}；发货前核对用途`}`;
  if (!detail) return summary;
  const lines = [summary, `核验时间：${reservation.checked_at || "未知"}`];
  if (reservation.affected_parts?.length) {
    const parts = reservation.affected_parts;
    lines.push(
      `涉及子件：${parts.slice(0, 10).join("、")}${parts.length > 10 ? `；另 ${parts.length - 10} 款子件以网页为准` : ""}`
    );
  }
  let omitted = 0;
  for (const row of reservation.details) {
    const line = [
      row.ptp_sn,
      row.combo_sku,
      row.purchase_orders.join("、"),
      [row.warehouse, row.source].filter(Boolean).join(" / "),
      `${row.quantity} ${reservation.affected_parts?.length ? "件（子件）" : unit}`,
      row.verified ? "已核对" : "待核对"
    ]
      .filter(Boolean)
      .join(" · ");
    if (lines.join("\n").length + line.length > 1500) {
      omitted += 1;
      continue;
    }
    lines.push(line);
  }
  if (omitted) lines.push(`另 ${omitted} 条加工预留明细以网页为准`);
  return lines.join("\n");
}

export function appendReservationNote(stock: Stock, original: string): string {
  original = [comboSupplyNote(stock), original].filter(Boolean).join("\n");
  const note = processingReservationNote(stock, true);
  if (!note) return original;
  const combined = [original, note].filter(Boolean).join("\n");
  if (combined.length <= 4000) return combined;
  // Keep the reservation summary and make the loss of logistics detail explicit.
  return `${original.slice(0, 2300)}\n在途明细较长，完整内容以网页为准\n${note}`;
}

/** Snapshot-only explanation; never derive a new available quantity from shipment references. */
export function stockLockNote(stock: Stock): string {
  if (stock.locked === undefined) return "锁定数量未查询，请重新查询。";
  if (!stock.locked) return "";
  const unit = "combo" in stock && stock.combo ? "套" : "件";
  const field = stock.stock_lock;
  const lines = [
    `锁定 ${stock.locked} ${unit}；已从现货可用排除，不再扣减。`,
    field?.note ?? "旧结果未包含发货单明细，请重新查询。",
    ...(field?.details ?? []).map(
      row =>
        `${row.shipment_sn} · ${row.store} · ${row.status_name} · ${row.warehouse} / ${row.source} · 发货数量 ${row.quantity ?? "待核对"} ${unit}`
    ),
    ...(field?.checked_at ? [`核验时间：${field.checked_at}`] : [])
  ];
  const note = lines.join("\n");
  return note.length > 1500
    ? note.slice(0, 1450) + "\n明细较长，完整发货单以网页为准。"
    : note;
}

export function comboSupplyNote(stock: Stock): string {
  const supply = stock.combo_supply;
  if (!supply) return "";
  if (supply.status !== "ready") return supply.note;
  const lines = [
    `本款组合：成品现货 ${supply.finished_quantity} 套；齐货待加工 ${supply.ready_quantity} 套；加工中 ${supply.processing_quantity} 套；未齐货 ${supply.incomplete_quantity} 套`,
    supply.note,
    ...supply.plans.map(
      plan =>
        `${plan.purchase_plan_sn} / ${plan.ptp_sn} / ${plan.warehouse}：待完成 ${plan.pending_quantity} 套；${plan.notes.join("；")}`
    )
  ];
  const note = lines.join("\n");
  return note.length > 1800
    ? note.slice(0, 1750) + "\n完整组合归属明细以网页为准"
    : note;
}

import type { OpsProductRow } from "@/api/ops-terminal";
import { purchasePlanTarget } from "./purchase-plan-batch";

export interface PurchaseCartItem extends OpsProductRow {
  cartQuantity?: number;
}

export const purchaseCartKey = (row: Pick<OpsProductRow, "sid" | "localSku">) =>
  JSON.stringify([row.sid, row.localSku].map(value => String(value || "").trim().toLowerCase()));

export function validPurchaseCartQuantity(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0 && value <= 1000000;
}

export function mergePurchaseCart(current: PurchaseCartItem[], incoming: PurchaseCartItem[], quantities: Record<string, number> = {}) {
  const items = current.map(item => ({ ...item }));
  for (const row of incoming) {
    if (!purchasePlanTarget(row)) return {items:current, error:"商品身份或运营不完整，请刷新后加入。"};
    const key = purchaseCartKey(row);
    const supplied = Object.hasOwn(quantities, key);
    const quantity = supplied ? quantities[key] : row.cartQuantity;
    if ((supplied || quantity !== undefined) && !validPurchaseCartQuantity(quantity))
      return {items:current, error:`SKU ${row.localSku} 的采购量须为1至1000000的整数。`};
    const index = items.findIndex(item => purchaseCartKey(item) === key);
    if (index >= 0) {
      if (supplied) items[index].cartQuantity = quantity;
      continue;
    }
    if (items.length >= 100) return {items:current, error:"采购清单最多保留100个商品。"};
    items.push({ ...row, ...(quantity === undefined ? {} : {cartQuantity:quantity}) });
  }
  return {items,error:""};
}

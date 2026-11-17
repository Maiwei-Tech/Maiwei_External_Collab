import { catalogPurchaseKey, type CatalogPurchaseRow } from "@/api/catalog-purchase";

export interface CatalogCartItem extends CatalogPurchaseRow {
  quantity?: number;
}

export function validCatalogQuantity(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0 && value <= 1000000;
}

export function mergeCatalogCart(current: CatalogCartItem[], incoming: CatalogCartItem[], quantities: Record<string, number> = {}, limit = 100) {
  const items = current.map(row => ({ ...row }));
  for (const row of incoming) {
    if (row.source_kind !== "catalog" || !Number.isSafeInteger(row.product_id) || row.product_id <= 0 ||
        !row.local_sku?.trim() || !row.operator?.trim() || row.can_purchase !== true)
      return { items: current, error: "商品注册、归属或采购权限尚未核实，请刷新新品列表。" };
    const key = catalogPurchaseKey(row);
    const supplied = quantities[key];
    const quantity = supplied ?? row.quantity;
    if (quantity !== undefined && !validCatalogQuantity(quantity))
      return { items: current, error: `SKU ${row.local_sku} 的采购量须为1至1000000的整数。` };
    const index = items.findIndex(item => catalogPurchaseKey(item) === key);
    if (index >= 0) {
      // A new read refreshes authoritative display facts; explicit pasted quantity replaces, never adds.
      items[index] = { ...row, quantity: supplied ?? items[index].quantity };
    } else {
      if (items.length >= limit) return { items: current, error: "采购清单最多保留100个商品。" };
      items.push({ ...row, ...(quantity === undefined ? {} : { quantity }) });
    }
  }
  return { items, error: "" };
}

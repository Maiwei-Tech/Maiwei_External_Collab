import type {
  StockInventorySource,
  StockItem,
  StockPart
} from "@/api/stock-check";

type Stock = StockItem | StockPart;
type Quantity = "available" | "transit";

/** Never infer ownership from totals or listing mappings in an old query. */
export function hasInventorySources(stock: Stock): boolean {
  return (
    Array.isArray(stock.inventory_sources) && stock.inventory_sources.length > 0
  );
}

export function inventorySourceName(source: StockInventorySource): string {
  return source.seller_id === "0" ? "公共库存" : source.store;
}

export function inventorySourceText(stock: Stock, quantity: Quantity): string {
  if (!hasInventorySources(stock)) return "重新查询后可查看归属";
  const combo = "combo" in stock && stock.combo;
  const unit = combo ? "套" : "件";
  const sources = stock
    .inventory_sources!.map(
      source => `${inventorySourceName(source)} ${source[quantity]} ${unit}`
    )
    .join("；");
  if (!combo) return sources;
  if (stock.combo_supply)
    return `已组装整套：${sources}；本款加工计划待完成：${stock.combo_supply.pending_quantity === null ? "待核对" : `${stock.combo_supply.pending_quantity} 套`}；子件按采购/加工归属核对`;
  const components =
    stock[
      quantity === "available" ? "components_available" : "components_transit"
    ];
  return `已组装整套：${sources}；合并子件可组装：${typeof components === "number" && Number.isFinite(components) ? `${components} 套` : "未提供"}`;
}

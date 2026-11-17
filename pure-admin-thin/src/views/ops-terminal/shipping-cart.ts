import type { OpsProductRow } from "@/api/ops-terminal";
import { shippingPlanTarget } from "./shipping-plan-batch";

export type ShippingCartChannel = "空派" | "卡航" | "海派";

export interface ShippingCartItem extends OpsProductRow {
  cartQuantity?: number;
  cartChannel?: ShippingCartChannel;
}

export function shippingCartKey(row: Pick<OpsProductRow, "sid" | "asin" | "sku" | "localSku">): string {
  return [row.sid, row.asin, row.sku, row.localSku].map(value => String(value || "").trim().toLowerCase()).join("|");
}

export function validShippingCartQuantity(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0 && value <= 1000000;
}

export function validShippingCartChannel(value: unknown): value is ShippingCartChannel {
  return value === "空派" || value === "卡航" || value === "海派";
}

export function mergeShippingCart(current: ShippingCartItem[], incoming: ShippingCartItem[], quantities: Record<string, number> = {}, channels: Record<string, ShippingCartChannel> = {}) {
  const items = current.map(item => ({ ...item }));
  let added = 0;
  for (const row of incoming) {
    if (!shippingPlanTarget(row)) return { items: current, added: 0, error: "商品身份或运营不完整，请刷新后加入。" };
    const key = shippingCartKey(row), supplied = Object.hasOwn(quantities, key);
    const quantity = supplied ? quantities[key] : row.cartQuantity;
    const suppliedChannel = Object.hasOwn(channels, key);
    const channel = suppliedChannel ? channels[key] : row.cartChannel;
    if ((supplied || quantity !== undefined) && !validShippingCartQuantity(quantity))
      return { items: current, added: 0, error: `SKU ${row.localSku} 的发货量须为1至1000000的整数。` };
    if ((suppliedChannel || channel !== undefined) && !validShippingCartChannel(channel))
      return { items: current, added: 0, error: `SKU ${row.localSku} 的运输方式须为空派、卡航或海派。` };
    const index = items.findIndex(item => shippingCartKey(item) === key);
    if (index >= 0) {
      const retained = supplied ? quantity : items[index].cartQuantity;
      const retainedChannel = suppliedChannel ? channel : items[index].cartChannel;
      const { cartQuantity: _quantity, cartChannel: _channel, ...source } = row;
      items[index] = { ...source, ...(retained === undefined ? {} : { cartQuantity: retained }), ...(retainedChannel === undefined ? {} : { cartChannel: retainedChannel }) };
      continue;
    }
    const sameSku = items.find(item => item.operator.trim() === row.operator.trim() && item.localSku.trim().toLowerCase() === row.localSku.trim().toLowerCase());
    if (sameSku) return { items: current, added: 0, error: `${row.localSku} 已加入 ${sameSku.shop}，同一库存请保留一个商品。` };
    if (items.length >= 500) return { items: current, added: 0, error: "发货清单最多保留500个商品。" };
    items.push({ ...row, ...(quantity === undefined ? {} : { cartQuantity: quantity }), ...(channel === undefined ? {} : { cartChannel: channel }) });
    added++;
  }
  return { items, added, error: "" };
}

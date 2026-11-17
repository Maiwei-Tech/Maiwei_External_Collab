import { businessNumber } from "../../utils/business-number.mjs";
import type {
  Candidate,
  NegotiationPreparation
} from "@/api/purchase-collaboration";
const n = (v: number | null | undefined) =>
  v == null ? "未提供" : businessNumber(v);

export function inquiryBrief(
  p: Candidate,
  preparation?: Partial<NegotiationPreparation>
) {
  const scope = p.supplier_context_id ? "该供方" : "全部供方";
  return [
    `商品：${p.product_name || p.sku}；采购SKU：${p.sku}`,
    `本轮联系供方：${p.latest_supplier || "待确认"}`,
    `历史参照（${p.start || "起始日期未提供"}至${p.end || "结束日期未提供"}）：累计采购${n(p.quantity)}采购单位，${p.order_count}张订单，商品金额${n(p.amount)} ${p.currency}。数量和金额口径：${scope}，非本轮下单承诺。`,
    `该供方最近同条件成交单价：${n(p.latest_price)} ${p.currency}/采购单位；规格、税运仍需核对。`,
    preparation?.inquiry_quantity == null
      ? ""
      : `本次拟询价数量：${n(preparation.inquiry_quantity)}采购单位（待确认，非已下单）。`,
    preparation?.target_price == null
      ? ""
      : `拟争取目标价：${n(preparation.target_price)} ${p.currency}/采购单位（我方询价目标，非供方已报价）。`,
    "请提供适用数量档位的报价，并说明规格、含税、运费、交期和报价有效期；未明确的条件请注明。"
  ]
    .filter(Boolean)
    .join("\n");
}

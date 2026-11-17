import type { TaskDetail } from "@/api/supply-chain";
import { displayValue, requirementName } from "./logic";

export function referenceText(task: TaskDetail): string {
  const chosen = task.candidates.find(c => c.id === task.selected_candidate_id);
  const fields = [
    ["供应商", chosen?.supplier_name],
    ["供应商链接", chosen?.url],
    ["采购规格", chosen?.sku_spec],
    ["产品单价", chosen?.product_price],
    ["含物流成本（每件）", chosen?.price],
    ["币种", chosen?.currency],
    ["采购物流费", chosen?.purchase_freight],
    ["供应商起订量", chosen?.moq],
    ["交期（天）", chosen?.lead_days],
    ["产品长（cm）", chosen?.product_length_cm],
    ["产品宽（cm）", chosen?.product_width_cm],
    ["产品高（cm）", chosen?.product_height_cm],
    ["产品净重（g）", chosen?.net_weight_g],
    ["包装长（cm）", chosen?.package_length_cm],
    ["包装宽（cm）", chosen?.package_width_cm],
    ["包装高（cm）", chosen?.package_height_cm],
    ["包装毛重（g）", chosen?.gross_weight_g],
    ["测量依据", chosen?.measure_source],
    ["供应商备注", chosen?.notes]
  ];
  return [
    `已通过产品参考：${task.sku}`,
    `产品名称：${task.product_name}`,
    `原运营：${task.requester_name}；原寻源：${task.assignee_name || "未分配"}`,
    "",
    "需求资料",
    ...Object.entries(task.requirements)
      .filter(([key]) => !key.startsWith("_"))
      .map(([key, value]) => `${requirementName(key)}：${displayValue(value)}`),
    "",
    "已通过供应商方案",
    ...fields.map(([label, value]) => `${label}：${displayValue(value)}`),
    ...(chosen?.components || []).flatMap((part, index) => [
      `采购子品${index + 1}：${part.product_name}`,
      `供应商：${displayValue(part.supplier_name)}；平台：${displayValue(part.platform)}`,
      `采购链接：${displayValue(part.url)}`,
      `采购规格：${displayValue(part.sku_spec)}`,
      `单价：${displayValue(part.product_price)} CNY；每套用量：${part.quantity}；起订量：${displayValue(part.moq)}`
    ]),
    "",
    "以上资料供参考，采购前请重新核对价格、规格和供货情况。"
  ].join("\n");
}

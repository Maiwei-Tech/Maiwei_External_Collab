import { businessNumber } from "../../utils/business-number.mjs";
import type { AdviceItem } from "@/api/purchase-negotiation";

export const decisionNumber = (value: number) => businessNumber(value);

export function decisionSummary(item: AdviceItem) {
  const price = (value: number) => businessNumber(value);
  const number = (key: string): number | null => {
    const value = item.metrics[key]?.value;
    return typeof value === "number" && Number.isFinite(value) ? value : null;
  };
  const range = (low: number, high: number) =>
    low === high ? price(low) : `${price(low)}–${price(high)}`;
  const comparison = item.current_monthly_trend?.comparison;
  let volume = "月度对比暂无可用记录";
  let volumeReason = "";
  if (comparison) {
    const c = comparison;
    volume = `${c.previous_month.slice(5)}月 ${decisionNumber(c.previous_quantity)} → ${c.latest_month.slice(5)}月 ${decisionNumber(c.latest_quantity)}`;
    if (c.pattern === "rebound") {
      volumeReason = `月采购回升${c.growth_percent == null ? "" : ` ${decisionNumber(c.growth_percent)}%`}，仍低于${c.baseline_month || "前期"}；按累计量争取阶梯价`;
    } else if (c.signal === "up") {
      volumeReason = `月采购增加 ${decisionNumber(c.delta)} 单位${c.growth_percent == null ? "" : `（+${decisionNumber(c.growth_percent)}%）`}，要求放量优惠`;
    } else if (c.signal === "new") {
      volumeReason = `${c.pattern === "resumed" ? "恢复" : "新增"}采购，先按本批数量询阶梯价`;
    }
  }
  const history = item.playbook?.price_history;
  const latest = history?.latest ?? number("latest_price");
  const low = history?.low ?? number("price_min");
  const high = history?.high ?? number("price_max");
  const dropFrom = number("price_drop_from");
  const dropTo = number("latest_price");
  const priceReason =
    dropFrom != null && dropTo != null && dropFrom > dropTo
      ? `已从 ${price(dropFrom)} 降至 ${price(dropTo)}，以历史让价幅度继续压价`
      : low != null && high != null && low === high
        ? `同条件成交价持续 ${price(low)}，争取累计采购优惠`
        : low != null && latest != null && latest > low
          ? `现价 ${price(latest)} 高于历史低价 ${price(low)}，要求说明差额并争取回调`
          : "";
  const defects = number("current_defect_orders");
  const fulfillment = number("current_fulfillment_orders");
  const issueParts: string[] = [];
  if (defects != null && defects > 0)
    issueParts.push(`${decisionNumber(defects)}单质量异常`);
  if (fulfillment != null && fulfillment > 0)
    issueParts.push(`${decisionNumber(fulfillment)}单收货异常`);
  const issue = issueParts.length
    ? `当前供方关联${issueParts.join("、")}，作为服务比较依据；赔补与议价分开`
    : "";
  const reasons = [volumeReason, priceReason].filter(Boolean);
  if (!reasons.length) reasons.push(item.base.title);
  const proposal = item.playbook?.proposal;
  return {
    reason: reasons.join("；"),
    issue,
    volume,
    latest: latest == null ? "待核对" : `${price(latest)} ${item.currency}`,
    history:
      low == null || high == null
        ? "历史价格待核对"
        : `历史 ${range(low, high)} ${item.currency}`,
    opening: proposal
      ? range(proposal.opening_low, proposal.opening_high)
      : null,
    target: proposal ? range(proposal.target_low, proposal.target_high) : null,
    currency: proposal?.currency || item.currency,
    highPrice: item.currency === "CNY" && latest != null && latest > 15
  };
}

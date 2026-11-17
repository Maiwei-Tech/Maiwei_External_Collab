import type { NurtureDay, Shop } from "@/api/store-lifecycle";

export function validNurtureMonth(value: unknown): string {
  return typeof value === "string" && /^20\d{2}-(0[1-9]|1[0-2])$/.test(value)
    ? value
    : "";
}

export function nurtureMonthEnd(month: string): string {
  if (!validNurtureMonth(month)) return "";
  return new Date(
    Date.UTC(Number(month.slice(0, 4)), Number(month.slice(5)), 0)
  )
    .toISOString()
    .slice(0, 10);
}

export function validNurtureDate(value: unknown, month: string): string {
  return typeof value === "string" &&
    /^20\d{2}-\d{2}-\d{2}$/.test(value) &&
    value.slice(0, 7) === month &&
    value >= `${month}-01` &&
    value <= nurtureMonthEnd(month)
    ? value
    : "";
}

export function nurtureCalendar(month: string, items: NurtureDay[]) {
  if (!validNurtureMonth(month)) return [];
  const first = new Date(`${month}-01T00:00:00Z`);
  const offset = (first.getUTCDay() + 6) % 7;
  const count = Number(nurtureMonthEnd(month).slice(-2));
  const byDate = new Map(items.map(item => [item.date, item]));
  return Array.from({ length: Math.ceil((offset + count) / 7) * 7 }, (_, i) => {
    const number = i - offset + 1;
    if (number < 1 || number > count) return null;
    const date = `${month}-${String(number).padStart(2, "0")}`;
    return { date, number, record: byDate.get(date) };
  });
}

// Missing ledger rows are unknown, not an uncompleted task or a zero count.
export function nurtureDateState(
  date: string,
  record: NurtureDay | undefined,
  today: string | undefined,
  nurture: Shop["nurture"]
) {
  if (record?.status === "NOT_APPLICABLE") return record.status;
  if (nurture?.start_date && date < nurture.start_date) return "BEFORE_START";
  if (nurture?.first_shipment_date && date >= nurture.first_shipment_date)
    return "AFTER_SHIPMENT";
  if (today && date > today) return "FUTURE";
  if (record) return record.status;
  return "NO_RECORD";
}

export function nurtureHasTask(status: string): boolean {
  return [
    "COMPLETED",
    "CONFIRMED_MISSING",
    "PENDING_CONFIRMATION",
    "PENDING_REVIEW",
    "TODAY_PENDING"
  ].includes(status);
}

export function nurtureCanAmend(status: string): boolean {
  return nurtureHasTask(status) || status === "EXEMPT";
}

export function nurtureStateLabel(status: string): string {
  const labels: Record<string, string> = {
    COMPLETED: "已完成",
    CONFIRMED_MISSING: "确认未完成",
    PENDING_CONFIRMATION: "证据待核",
    PENDING_REVIEW: "记录待核",
    TODAY_PENDING: "今日待做",
    EXEMPT: "已豁免",
    NOT_APPLICABLE: "不计任务",
    BEFORE_START: "尚未开始",
    AFTER_SHIPMENT: "养店已结束",
    FUTURE: "未到日期",
    NO_RECORD: "暂无日记录"
  };
  return labels[status] || "记录待核";
}

export function nurtureStateTone(status: string) {
  if (status === "COMPLETED") return "success";
  if (status === "CONFIRMED_MISSING") return "danger";
  if (
    ["PENDING_CONFIRMATION", "PENDING_REVIEW", "TODAY_PENDING"].includes(status)
  )
    return "warning";
  return "neutral";
}

export function nurtureCompactStateLabel(status: string): string {
  return (
    (
      {
        COMPLETED: "已完",
        CONFIRMED_MISSING: "未完",
        PENDING_CONFIRMATION: "待核",
        PENDING_REVIEW: "待核",
        TODAY_PENDING: "待做",
        EXEMPT: "豁免",
        NOT_APPLICABLE: "不计",
        BEFORE_START: "未始",
        AFTER_SHIPMENT: "结束",
        FUTURE: "未到",
        NO_RECORD: "待核"
      } as Record<string, string>
    )[status] || "待核"
  );
}

export function nurtureSourceLabel(source?: string | null): string {
  return (
    (
      {
        manual: "人工登记",
        verified_event: "已核验经营记录",
        listing: "领星商品同步",
        listing_submissions: "亚马逊建品回执",
        warehouse: "仓库出货记录",
        logistics: "物流签收记录",
        amazon_receiving: "亚马逊接收记录",
        inventory: "库存同步",
        ads: "广告变更记录",
        ads_amazon: "亚马逊广告记录",
        ads_erp: "领星广告记录",
        amz_shop_list: "领星店铺资料"
      } as Record<string, string>
    )[source || ""] || "来源待核"
  );
}

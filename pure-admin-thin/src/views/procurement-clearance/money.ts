export const moneyText = (value: unknown) =>
  value == null || value === "" || !Number.isFinite(Number(value))
    ? "—"
    : Number(value).toFixed(2);
export const moneyFields = new Set([
  "单价",
  "在仓金额",
  "在途金额",
  "总金额",
  "120天以上库存金额总"
]);

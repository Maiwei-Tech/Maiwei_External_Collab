/** Procurement displays: retain calculation precision; format only at the boundary. */
const integers = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });
const decimals = new Intl.NumberFormat("zh-CN", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2
});

export function businessNumber(value) {
  if (typeof value === "string") {
    if (!value.trim()) return "—";
    value = Number(value);
  }
  if (value == null || !Number.isFinite(value)) return "—";
  const result = (Number.isInteger(value) ? integers : decimals).format(value);
  return result === "-0.00" ? "0.00" : result === "-0" ? "0" : result;
}

/** Element Plus column formatter; never apply this to identifier/text columns. */
export function businessNumberCell(_row, _column, value) {
  if (value == null || value === "") return "—";
  const number = typeof value === "number" ? value : Number(value);
  return businessNumber(number);
}

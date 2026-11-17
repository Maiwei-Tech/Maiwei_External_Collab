// Calendar dates in the user's local timezone; rolling ranges include today.
export function purchaseDateRange(
  kind: "15" | "30" | "month" | "previous",
  today = new Date()
): [Date, Date] {
  const end = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const start = new Date(end);
  if (kind === "month") start.setDate(1);
  else if (kind === "previous") {
    start.setMonth(start.getMonth() - 1, 1);
    end.setDate(0);
  } else start.setDate(start.getDate() - Number(kind) + 1);
  return [start, end];
}
export const purchaseDateShortcuts = [
  { text: "近15天（滚动）", value: () => purchaseDateRange("15") },
  { text: "近30天", value: () => purchaseDateRange("30") },
  { text: "本自然月", value: () => purchaseDateRange("month") },
  { text: "上个自然月", value: () => purchaseDateRange("previous") }
];

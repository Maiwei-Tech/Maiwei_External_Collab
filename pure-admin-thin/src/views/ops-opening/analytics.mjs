import { shiftDate } from "./logic.mjs";

/** 日期计算始终按上海日历日期；月初的默认范围退回上月。 */
export function analyticsRange(preset, today) {
  const yesterday = shiftDate(today, -1);
  const monthStart = `${today.slice(0, 7)}-01`;
  if (preset === "seven") return [shiftDate(today, -7), yesterday];
  if (preset === "previous" || today === monthStart) {
    const lastMonthEnd = shiftDate(monthStart, -1);
    return [`${lastMonthEnd.slice(0, 7)}-01`, lastMonthEnd];
  }
  return [monthStart, yesterday];
}

export function analyticsRangeError(range, today) {
  if (!Array.isArray(range) || range.length !== 2 || !range.every(Boolean))
    return "请选择完整的起止日期";
  const [start, end] = range;
  if (start > end) return "开始日期不能晚于结束日期";
  if (end >= today) return "请选择截至昨日的完整日期";
  if (shiftDate(start, 92) < end) return "单次最多统计 93 天，请缩短日期范围";
  return "";
}

/** 调岗员工在所选期间可同时属于多个历史团队。 */
export function analyticsEmployeeMatchesTeam(employee, team) {
  return !team || (employee.team_names || [employee.team_name]).includes(team);
}

/** 未核实值放到最后，不能在排序时按零处理。 */
export function sortedAnalyticsRows(rows, key, order) {
  if (!key || !order) return rows;
  return [...rows].sort((a, b) => {
    if (a[key] == null && b[key] == null) return 0;
    if (a[key] == null) return 1;
    if (b[key] == null) return -1;
    const difference = a[key] - b[key];
    return order === "ascending" ? difference : -difference;
  });
}

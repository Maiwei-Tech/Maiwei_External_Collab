type Snapshot = {
  status: string;
  stat_date: string;
  grade_count: number | null;
  grade_snapshot_date: string | null;
  collected_at: string | null;
};

/** 当前回填配置只是排查范围；写入仍由后端逐单元格判断，不据此声称已更新。 */
export function gradeSource(
  backfill: string | null | undefined,
  snapshot?: Snapshot
) {
  if (backfill === undefined) {
    return { state: "unknown", text: "当前店铺配置不可用", ageDays: null };
  }
  const columns = (backfill ?? "")
    .split(",")
    .map(s => s.trim())
    .filter(Boolean);
  if (columns.length && !columns.includes("grade")) {
    return { state: "disabled", text: "当前未配置档位回填", ageDays: null };
  }
  if (!snapshot || snapshot.status !== "ok") {
    return { state: "unknown", text: "尚无成功取数结果", ageDays: null };
  }
  if (!snapshot.grade_count || !snapshot.grade_snapshot_date) {
    return {
      state: "missing",
      text: "档位来源缺失；原有单元格保留",
      ageDays: null
    };
  }
  const sourceDate = snapshot.grade_snapshot_date;
  // 只比较日期，避免浏览器时区或夏令时把同一天算出 ±1 天。
  const collected = snapshot.collected_at?.slice(0, 10);
  const elapsed = collected
    ? (Date.parse(`${collected}T00:00:00Z`) -
        Date.parse(`${sourceDate}T00:00:00Z`)) /
      86400000
    : NaN;
  const ageDays = Number.isFinite(elapsed) && elapsed >= 0 ? elapsed : null;
  return {
    state: sourceDate < snapshot.stat_date ? "older" : "available",
    text: `来源 ${sourceDate}${ageDays === null ? "" : ` · 取数时已 ${ageDays} 天`}`,
    ageDays
  };
}

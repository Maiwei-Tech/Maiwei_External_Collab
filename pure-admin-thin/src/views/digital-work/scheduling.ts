import type {
  DevelopmentSchedule,
  SchedulingContext
} from "@/api/digital-work";
export const emptySchedule = (user_id: number): DevelopmentSchedule => ({
  user_id,
  expected_date: null,
  start_date: null,
  end_date: null,
  remaining_hours: null,
  confirmed: false,
  note: ""
});
const stamp = (date: Date) =>
  `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
export function suggestSchedule(
  context: SchedulingContext,
  hours: number | null,
  available: string,
  daily: number,
  excluded: string[]
) {
  if (!context.full_visibility)
    return { reason: "只能查看权限范围内的任务，请核实其他占用后人工排期" };
  if (
    !available ||
    !Number.isFinite(daily) ||
    daily <= 0 ||
    hours == null ||
    hours <= 0
  )
    return { reason: "请填写可开始日期、每日开发小时和本次工时" };
  const tasks = context.items.filter(t => t.status !== "acceptance");
  if (tasks.some(t => t.schedule?.remaining_hours == null))
    return { reason: "前序任务有剩余工时待核实，暂不生成建议" };
  let cursor = new Date(`${available}T12:00:00`),
    pending = 0;
  for (const task of tasks) {
    const schedule = task.schedule!;
    if (
      schedule.end_date &&
      schedule.end_date >= available &&
      schedule.confirmed
    ) {
      const end = new Date(`${schedule.end_date}T12:00:00`);
      end.setDate(end.getDate() + 1);
      if (end > cursor) cursor = end;
    } else pending += Number(schedule.remaining_hours);
  }
  const workday = () =>
    cursor.getDay() !== 0 &&
    cursor.getDay() !== 6 &&
    !excluded.includes(stamp(cursor));
  const next = () => {
    cursor.setDate(cursor.getDate() + 1);
  };
  // 有界循环，防止异常输入使界面阻塞；超过五年交给人工排期。
  let guard = 0;
  const advance = () => {
    while (!workday() && guard++ < 2000) next();
  };
  advance();
  let queueDays = Math.ceil(pending / daily);
  while (queueDays-- > 0 && guard++ < 2000) {
    next();
    advance();
  }
  const start = stamp(cursor);
  let days = Math.ceil(hours / daily) - 1;
  while (days-- > 0 && guard++ < 2000) {
    next();
    advance();
  }
  if (guard >= 2000) return { reason: "排期跨度过大，请人工核实工时" };
  return { start, end: stamp(cursor), reason: "" };
}

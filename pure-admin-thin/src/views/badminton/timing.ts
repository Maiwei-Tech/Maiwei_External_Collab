import type { Tournament } from "../../api/badminton";

const DAY = 86400000;
const OFFSET = 8 * 3600000;
const dateFormat = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "long",
  day: "numeric"
});

export function remainingSeconds(deadline: string | undefined, now: number) {
  const end = Date.parse(deadline ?? "");
  return Number.isFinite(end) && Number.isFinite(now)
    ? Math.max(0, Math.ceil((end - now) / 1000))
    : null;
}

export function countdownText(seconds: number | null) {
  if (seconds === null) return "时间待同步";
  if (seconds === 0) return "报名已截止";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${Math.floor(seconds / 86400)} 天 ${pad(Math.floor(seconds / 3600) % 24)} 时 ${pad(Math.floor(seconds / 60) % 60)} 分 ${pad(seconds % 60)} 秒`;
}

export function matchCountdown(date: string | undefined, now: number) {
  const end = Date.parse(`${date}T00:00:00+08:00`);
  if (!Number.isFinite(end) || !Number.isFinite(now)) return "日期待同步";
  const days =
    Math.floor((end + OFFSET) / DAY) - Math.floor((now + OFFSET) / DAY);
  if (days < 0) return "暂定日期已过，待确认";
  return days === 0 ? "今天是暂定比赛日" : `还有 ${days} 天`;
}

export function matchDateLabel(date: string) {
  return dateFormat.format(new Date(`${date}T00:00:00+08:00`));
}

export function deadlineLabel(deadline: string) {
  // This event closes at midnight, displayed as the prior day's 24:00.
  return `${dateFormat.format(new Date(Date.parse(deadline) - 1))} 24:00`;
}

export function liveRegistration(data: Tournament | undefined, now: number) {
  if (!data || remainingSeconds(data.timing?.registration_deadline, now) !== 0)
    return data;
  return {
    ...data,
    registration_open: false,
    teams: data.teams?.map(t => ({ ...t, can_cancel: false })),
    staff: data.staff?.map(s => ({ ...s, can_cancel: false }))
  };
}

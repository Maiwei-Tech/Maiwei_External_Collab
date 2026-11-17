/**
 * 时区联络对照。
 *
 * 用浏览器内置 Intl(带 IANA 时区)算各地当前时间,DST 自动处理,零依赖、不联网。
 * 以中国(Asia/Shanghai)为参照算时差,并按当地工作时段(9:00–18:00)判定「现在能不能联络」。
 */

export interface ZoneDef {
  /** IANA 时区 id */
  id: string;
  /** 卡片主名(国家 / 区域) */
  city: string;
  /** 卡片副标(城市) */
  region: string;
  /** 地球上标注的城市名(只标这个,不带国家) */
  mapCity: string;
  /** 纬度(度,北正南负),用于地球投影 */
  lat: number;
  /** 经度(度,东正西负),用于地球投影 */
  lon: number;
}

export const CHINA_ZONE = "Asia/Shanghai";

/** 跨境运营高频对接的市场 / 枢纽。第一个是中国(参照)。 */
export const ZONES: ZoneDef[] = [
  {
    id: "Asia/Shanghai",
    city: "中国",
    region: "长沙",
    mapCity: "长沙",
    lat: 28.23,
    lon: 112.94
  },
  {
    id: "America/Los_Angeles",
    city: "美西",
    region: "洛杉矶",
    mapCity: "洛杉矶",
    lat: 34.05,
    lon: -118.24
  },
  {
    id: "America/New_York",
    city: "美东",
    region: "纽约",
    mapCity: "纽约",
    lat: 40.71,
    lon: -74.01
  },
  {
    id: "Europe/London",
    city: "英国",
    region: "伦敦",
    mapCity: "伦敦",
    lat: 51.51,
    lon: -0.13
  },
  {
    id: "Europe/Berlin",
    city: "欧洲中部",
    region: "柏林 / 巴黎",
    mapCity: "柏林",
    lat: 52.52,
    lon: 13.4
  },
  {
    id: "Australia/Sydney",
    city: "澳洲东部",
    region: "悉尼",
    mapCity: "悉尼",
    lat: -33.87,
    lon: 151.21
  }
];

export type PartOfDay = "day" | "evening" | "night";

export interface ZoneClock {
  id: string;
  /** "14:35" */
  timeText: string;
  /** "06-22 周日" */
  dateText: string;
  /** 当地小时 0–23 */
  hour: number;
  minute: number;
  /** 与中国时差(小时,可正负、可半小时) */
  offsetHours: number;
  /** "+0" / "-15" / "-2.5" */
  offsetText: string;
  /** 当地是否处于工作时段(9–18),即「现在适合联络」 */
  contactable: boolean;
  partOfDay: PartOfDay;
}

const WEEKDAY_CN = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

interface ZoneParts {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  second: number;
  weekday: number; // 0=Sun
}

function zoneParts(zoneId: string, date: Date): ZoneParts {
  const dtf = new Intl.DateTimeFormat("en-US", {
    timeZone: zoneId,
    hourCycle: "h23",
    weekday: "short",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit"
  });
  const map: Record<string, string> = {};
  for (const p of dtf.formatToParts(date)) {
    if (p.type !== "literal") map[p.type] = p.value;
  }
  const weekdayIdx = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].indexOf(
    map.weekday
  );
  return {
    year: Number(map.year),
    month: Number(map.month),
    day: Number(map.day),
    hour: Number(map.hour),
    minute: Number(map.minute),
    second: Number(map.second),
    weekday: weekdayIdx
  };
}

/** 某时区相对 UTC 的偏移(分钟),含 DST */
function offsetMinutes(zoneId: string, date: Date): number {
  const p = zoneParts(zoneId, date);
  const asUTC = Date.UTC(
    p.year,
    p.month - 1,
    p.day,
    p.hour,
    p.minute,
    p.second
  );
  return Math.round((asUTC - date.getTime()) / 60000);
}

function partOfDay(hour: number): PartOfDay {
  if (hour >= 6 && hour < 18) return "day";
  if (hour >= 18 && hour < 22) return "evening";
  return "night";
}

function fmtOffset(hours: number): string {
  if (hours === 0) return "同步";
  const sign = hours > 0 ? "+" : "-";
  const abs = Math.abs(hours);
  const txt = Number.isInteger(abs) ? String(abs) : abs.toFixed(1);
  return `${sign}${txt}h`;
}

export function zoneClock(zoneId: string, now: Date): ZoneClock {
  const p = zoneParts(zoneId, now);
  const chinaOff = offsetMinutes(CHINA_ZONE, now);
  const zoneOff = offsetMinutes(zoneId, now);
  const offsetHours = (zoneOff - chinaOff) / 60;
  const hh = String(p.hour).padStart(2, "0");
  const mm = String(p.minute).padStart(2, "0");
  const mo = String(p.month).padStart(2, "0");
  const dd = String(p.day).padStart(2, "0");
  return {
    id: zoneId,
    timeText: `${hh}:${mm}`,
    dateText: `${mo}-${dd} ${WEEKDAY_CN[p.weekday] ?? ""}`,
    hour: p.hour,
    minute: p.minute,
    offsetHours,
    offsetText: fmtOffset(offsetHours),
    contactable: p.hour >= 9 && p.hour < 18,
    partOfDay: partOfDay(p.hour)
  };
}

export function allClocks(now: Date): ZoneClock[] {
  return ZONES.map(z => zoneClock(z.id, now));
}

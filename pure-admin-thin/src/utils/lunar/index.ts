/**
 * 农历 / 传统节日 / 24 节气 —— 零依赖。
 *
 * 三层数据来源:
 *   ① 农历日期  → 浏览器自带 ICU(`Intl` 的 `ca-chinese`),不内置任何农历表
 *   ② 传统节日  → 从农历月名 + 日号派生(用月名而不是月序号,闰月天然不触发)
 *   ③ 24 节气   → Intl 不提供,自算太阳视黄经
 *
 * 老浏览器不支持中国历时 `lunarOf()` 返回 null,调用方不渲染农历行即可,页面不崩。
 */

export interface LunarInfo {
  /** "正月" / "闰六月" */
  monthName: string;
  /** "初一" / "廿三" / "三十" */
  dayName: string;
  /** "春节" / "中秋" / "除夕" */
  festival?: string;
  /** "清明" / "冬至" */
  solarTerm?: string;
  /** 格子里显示的那一行:节气 > 节日 > 初一显示月名 > 农历日名 */
  label: string;
}

const CN_DAY = [
  "初一",
  "初二",
  "初三",
  "初四",
  "初五",
  "初六",
  "初七",
  "初八",
  "初九",
  "初十",
  "十一",
  "十二",
  "十三",
  "十四",
  "十五",
  "十六",
  "十七",
  "十八",
  "十九",
  "二十",
  "廿一",
  "廿二",
  "廿三",
  "廿四",
  "廿五",
  "廿六",
  "廿七",
  "廿八",
  "廿九",
  "三十"
];

// 键是「月名-日号」。用月名(而不是月序号)是刻意的:闰月名带「闰」前缀,
// 天然不会命中,所以闰五月初五不会被误判成端午。
const FESTIVALS = new Map<string, string>([
  ["正月-1", "春节"],
  ["正月-15", "元宵"],
  ["五月-5", "端午"],
  ["七月-7", "七夕"],
  ["七月-15", "中元"],
  ["八月-15", "中秋"],
  ["九月-9", "重阳"],
  ["腊月-8", "腊八"]
]);

// 太阳视黄经 0° 是春分,每 15° 一个节气。
const TERMS = [
  "春分",
  "清明",
  "谷雨",
  "立夏",
  "小满",
  "芒种",
  "夏至",
  "小暑",
  "大暑",
  "立秋",
  "处暑",
  "白露",
  "秋分",
  "寒露",
  "霜降",
  "立冬",
  "小雪",
  "大雪",
  "冬至",
  "小寒",
  "大寒",
  "立春",
  "雨水",
  "惊蛰"
];

/** undefined = 还没试过;null = 试过但不支持 */
let cachedFormatter: Intl.DateTimeFormat | null | undefined;

function formatter(): Intl.DateTimeFormat | null {
  if (cachedFormatter !== undefined) return cachedFormatter;
  try {
    const f = new Intl.DateTimeFormat("zh-CN-u-ca-chinese", {
      year: "numeric",
      month: "numeric",
      day: "numeric",
      timeZone: "UTC"
    });
    // 真正试一次:有的环境接受 locale 但退回公历,那样拿不到中文月名
    const probe = f.formatToParts(new Date(Date.UTC(2026, 1, 17, 12)));
    const month = probe.find(p => p.type === "month")?.value;
    cachedFormatter = month === "正月" ? f : null;
  } catch {
    cachedFormatter = null;
  }
  return cachedFormatter;
}

/**
 * 取某个日历日的农历月名与日号。
 *
 * 用 12:00 UTC(= 北京时间 20:00 当天)去问 ICU,这样无论浏览器在哪个时区,
 * 落到的都是同一个公历日,不会因为时区把农历挪一天。
 */
function rawLunar(
  y: number,
  m0: number,
  d: number
): { month: string; day: number } | null {
  const f = formatter();
  if (!f) return null;
  try {
    const parts = f.formatToParts(new Date(Date.UTC(y, m0, d, 12)));
    const month = parts.find(p => p.type === "month")?.value;
    const day = parts.find(p => p.type === "day")?.value;
    if (!month || !day) return null;
    return { month, day: Number(day) };
  } catch {
    return null;
  }
}

const rad = (deg: number) => (deg * Math.PI) / 180;

/** ΔT(TT − UT),Espenak–Meeus 2005–2050 式。范围外误差几分钟,不影响判日。 */
function deltaTSeconds(jdUT: number): number {
  const t = (jdUT - 2451545.0) / 365.25;
  return 62.92 + 0.32217 * t + 0.005589 * t * t;
}

/** 太阳视黄经(度,0–360)。Meeus 低精度式,约 0.01°,足够判节气落在哪一天。 */
function apparentSolarLongitude(utcMs: number): number {
  const jdUT = utcMs / 86400000 + 2440587.5;
  const jd = jdUT + deltaTSeconds(jdUT) / 86400;
  const T = (jd - 2451545.0) / 36525;
  const L0 = 280.46646 + 36000.76983 * T + 0.0003032 * T * T;
  const M = 357.52911 + 35999.05029 * T - 0.0001537 * T * T;
  const Mr = rad(M);
  const C =
    (1.914602 - 0.004817 * T - 0.000014 * T * T) * Math.sin(Mr) +
    (0.019993 - 0.000101 * T) * Math.sin(2 * Mr) +
    0.000289 * Math.sin(3 * Mr);
  const omega = 125.04 - 1934.136 * T;
  const apparent = L0 + C - 0.00569 - 0.00478 * Math.sin(rad(omega));
  return ((apparent % 360) + 360) % 360;
}

/** 北京时间当天 00:00 对应的 UTC 毫秒。与浏览器所在时区无关。 */
function beijingMidnightUtcMs(y: number, m0: number, d: number): number {
  return Date.UTC(y, m0, d) - 8 * 3600000;
}

/**
 * 这一天是不是某个节气。
 *
 * 判法是「北京时间这一天的 00:00 到次日 00:00 之间,太阳黄经有没有跨过 15° 的整数倍」——
 * 不做求根迭代,所以没有收敛问题,天然回答的就是「节气落在哪一天」。
 */
function solarTermOf(y: number, m0: number, d: number): string | undefined {
  const start = beijingMidnightUtcMs(y, m0, d);
  const a = Math.floor(apparentSolarLongitude(start) / 15);
  const b = Math.floor(apparentSolarLongitude(start + 86400000) / 15);
  if (a === b) return undefined;
  return TERMS[b % 24];
}

export function lunarOf(date: Date): LunarInfo | null {
  const y = date.getFullYear();
  const m0 = date.getMonth();
  const d = date.getDate();

  const cur = rawLunar(y, m0, d);
  if (!cur) return null;

  const monthName = cur.month;
  const dayName = CN_DAY[cur.day - 1] ?? String(cur.day);

  let festival = FESTIVALS.get(`${monthName}-${cur.day}`);
  if (!festival) {
    // 除夕 = 次日是正月初一。这样腊月三十封月和腊月廿九封月都算得对。
    const next = new Date(Date.UTC(y, m0, d + 1));
    const n = rawLunar(
      next.getUTCFullYear(),
      next.getUTCMonth(),
      next.getUTCDate()
    );
    if (n && n.month === "正月" && n.day === 1) festival = "除夕";
  }

  const solarTerm = solarTermOf(y, m0, d);
  const label = solarTerm ?? festival ?? (cur.day === 1 ? monthName : dayName);

  return { monthName, dayName, festival, solarTerm, label };
}

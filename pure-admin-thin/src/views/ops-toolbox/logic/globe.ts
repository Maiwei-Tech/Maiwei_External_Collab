/**
 * 地球的天文计算(纯函数,零依赖)。
 *
 * 投影 / 海岸线 / 晨昏线渲染交给 d3-geo(见 GlobeView.vue);这里只算太阳:
 *   - subsolarPoint():太阳直射点(当前太阳正上方的经纬度),近似公式即可(装饰用)。
 *   - antisolarPoint():对跖点(夜半球中心),给 d3.geoCircle 画夜半球用。
 *   - isDaylight():某点此刻是否白天(到直射点的角距 < 90°)。
 *
 * 角度单位「度」,经度东正西负,纬度北正南负。
 */

const D2R = Math.PI / 180;

/** 把角度归一到 [-180, 180) */
export function wrapDeg(deg: number): number {
  return ((((deg + 180) % 360) + 360) % 360) - 180;
}

export interface SunPoint {
  latDeg: number;
  lonDeg: number;
}

/**
 * 太阳直射点。
 *   - 赤纬(纬度)按年内日序近似(误差 < 0.5°),决定晨昏线的真实倾斜角。
 *   - 直射经度按 UTC 时角 15°/时,并叠加**均时差**修正,东西位置准到 < 1°。
 */
export function subsolarPoint(date: Date): SunPoint {
  const year = date.getUTCFullYear();
  const startUTC = Date.UTC(year, 0, 0); // 上年 12-31,使 1-1 ≈ 1
  const dayOfYear = (date.getTime() - startUTC) / 86400000;
  const declDeg = -23.44 * Math.cos(D2R * (360 / 365.24) * (dayOfYear + 10));
  // 均时差(分钟):真太阳相对平太阳的快慢,最多 ±16 分钟 ≈ ±4° 经度
  const b = D2R * (360 / 365) * (dayOfYear - 81);
  const eotMin =
    9.87 * Math.sin(2 * b) - 7.53 * Math.cos(b) - 1.5 * Math.sin(b);
  const utcHours =
    date.getUTCHours() +
    date.getUTCMinutes() / 60 +
    date.getUTCSeconds() / 3600;
  const lonDeg = wrapDeg(-15 * (utcHours - 12) - eotMin / 4);
  return { latDeg: declDeg, lonDeg };
}

/** 太阳直射点的对跖点(夜半球中心) */
export function antisolarPoint(date: Date): SunPoint {
  const s = subsolarPoint(date);
  return { latDeg: -s.latDeg, lonDeg: wrapDeg(s.lonDeg + 180) };
}

/** 某点此刻是否白天 */
export function isDaylight(
  latDeg: number,
  lonDeg: number,
  date: Date
): boolean {
  const s = subsolarPoint(date);
  const lat = latDeg * D2R;
  const lon = lonDeg * D2R;
  const sl = s.latDeg * D2R;
  const slon = s.lonDeg * D2R;
  const cosz =
    Math.sin(lat) * Math.sin(sl) +
    Math.cos(lat) * Math.cos(sl) * Math.cos(lon - slon);
  return cosz > 0;
}

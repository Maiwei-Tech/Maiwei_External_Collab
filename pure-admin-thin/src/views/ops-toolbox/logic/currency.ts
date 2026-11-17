/**
 * 多币种换算逻辑 —— 「一换多」。
 *
 * 设计要点:
 *   - 汇率以 USD 为锚:rate[code] = 1 USD 可兑换多少该币种(units per 1 USD)。
 *     A→B 换算 = amount * rate[B] / rate[A],锚币种约掉,任意两币种互算都对。
 *   - 纯函数 convert / convertToAll 不碰持久化,便于测试。
 *   - 每账号一份可定制配置 FxConfig(基准 + 显示哪些币种 + 一套可编辑汇率),
 *     经 /api/portal/me/settings/{FX_NAMESPACE} 存服务端;首次自动迁移旧版本机汇率。
 */

export interface CurrencyDef {
  /** ISO 4217 代码 */
  code: string;
  /** 中文名 */
  name: string;
  /** 展示符号(带前缀消歧,避免多个 $ / ¥ 混淆) */
  symbol: string;
}

/** 覆盖主要亚马逊站点 + 采购币种。顺序即默认展示顺序。 */
export const CURRENCIES: CurrencyDef[] = [
  { code: "USD", name: "美元", symbol: "$" },
  { code: "CNY", name: "人民币", symbol: "¥" },
  { code: "EUR", name: "欧元", symbol: "€" },
  { code: "GBP", name: "英镑", symbol: "£" },
  { code: "JPY", name: "日元", symbol: "JP¥" },
  { code: "CAD", name: "加元", symbol: "C$" },
  { code: "AUD", name: "澳元", symbol: "A$" },
  { code: "MXN", name: "墨西哥比索", symbol: "MX$" },
  { code: "HKD", name: "港币", symbol: "HK$" },
  { code: "SGD", name: "新加坡元", symbol: "S$" }
];

/**
 * 默认汇率(units per 1 USD),参考 2026-06 中间价。
 * 这是**种子值**,用户可在「汇率设置」里改;改后以账号保存为准。
 */
export const DEFAULT_RATES: Readonly<Record<string, number>> = Object.freeze({
  USD: 1,
  CNY: 7.18,
  EUR: 0.92,
  GBP: 0.79,
  JPY: 157,
  CAD: 1.37,
  AUD: 1.51,
  MXN: 18.5,
  HKD: 7.81,
  SGD: 1.35
});

/** 默认汇率参考时点(展示用) */
export const DEFAULT_RATES_AS_OF = "2026-06 中间价";

export type RateMap = Record<string, number>;

/** 旧版本机存储键 —— 仅用于首次迁移(现在配置存服务端)。 */
const STORAGE_KEY = "ops-toolbox.fx.v1";

function hasWindow(): boolean {
  return typeof window !== "undefined" && !!window.localStorage;
}

/** 取一份默认汇率的可变副本 */
export function defaultRates(): RateMap {
  return { ...DEFAULT_RATES };
}

/**
 * 单笔换算:amount 从 from 币种换到 to 币种。
 * rates 为 units-per-USD;任一币种缺率或非法 → 返回 null。
 */
export function convert(
  amount: number,
  from: string,
  to: string,
  rates: RateMap
): number | null {
  const rf = rates[from];
  const rt = rates[to];
  if (!isFinite(amount)) return null;
  if (!rf || rf <= 0 || !rt || rt <= 0) return null;
  return (amount * rt) / rf;
}

export interface ConvertedRow {
  code: string;
  value: number | null;
}

/**
 * 一换多:base 币种的 amount 换到所有(或指定)目标币种。
 * 默认排除 base 自己。
 */
export function convertToAll(
  amount: number,
  base: string,
  rates: RateMap,
  targets: string[] = CURRENCIES.map(c => c.code)
): ConvertedRow[] {
  return targets
    .filter(code => code !== base)
    .map(code => ({ code, value: convert(amount, base, code, rates) }));
}

export function currencyDef(code: string): CurrencyDef | undefined {
  return CURRENCIES.find(c => c.code === code);
}

/* ============================================================
 * 每账号汇率配置(单套 · 服务端持久化)
 *
 * 一份 FxConfig = 基准币种 + 展示哪些币种 + 一套可编辑汇率(units per USD)。
 * 开始是默认值,进「汇率设置」改完即保存到账号;下次(任意设备)读账号里那份。
 * 存储命名空间 FX_NAMESPACE,读写 API 在 api/userSettings.ts。
 * ============================================================ */

const ALL_CODES = CURRENCIES.map(c => c.code);

export interface FxConfig {
  /** 基准币种 */
  base: string;
  /** 展示的币种(标准顺序;含 base) */
  visible: string[];
  /** units per 1 USD */
  rates: RateMap;
  /** ISO 字符串;null = 仍是内置默认值,未手动改过 */
  updatedAt: string | null;
}

export const FX_NAMESPACE = "ops-toolbox.fx";

/** 默认配置:USD 基准 + 全部币种可见 + 内置默认汇率。 */
export function defaultFxConfig(): FxConfig {
  return {
    base: "USD",
    visible: ALL_CODES.slice(),
    rates: defaultRates(),
    updatedAt: null
  };
}

/** 校验/修复任意来源的配置对象,保证 base/visible/rates 都合法且币种齐全。 */
export function normalizeFxConfig(raw: any): FxConfig {
  const base =
    raw && typeof raw.base === "string" && currencyDef(raw.base)
      ? raw.base
      : "USD";

  let visible = Array.isArray(raw?.visible)
    ? ALL_CODES.filter(code => raw.visible.includes(code)) // 交集 + 保持标准顺序
    : ALL_CODES.slice();
  if (visible.length === 0) visible = ALL_CODES.slice();
  if (!visible.includes(base))
    visible = ALL_CODES.filter(c => c === base || visible.includes(c));

  const rates = defaultRates();
  if (raw?.rates && typeof raw.rates === "object") {
    for (const code of ALL_CODES) {
      const v = raw.rates[code];
      if (typeof v === "number" && isFinite(v) && v > 0) rates[code] = v;
    }
  }
  rates.USD = 1;

  const updatedAt = typeof raw?.updatedAt === "string" ? raw.updatedAt : null;
  return { base, visible, rates, updatedAt };
}

/** 从旧版 localStorage 汇率(ops-toolbox.fx.v1)迁移;无则返回 null。 */
export function migrateLegacyLocal(): FxConfig | null {
  if (!hasWindow()) return null;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed?.rates || typeof parsed.rates !== "object") return null;
    const cfg = defaultFxConfig();
    for (const code of ALL_CODES) {
      const v = parsed.rates[code];
      if (typeof v === "number" && isFinite(v) && v > 0) cfg.rates[code] = v;
    }
    cfg.rates.USD = 1;
    cfg.updatedAt =
      typeof parsed.updatedAt === "string" ? parsed.updatedAt : null;
    return cfg;
  } catch {
    return null;
  }
}

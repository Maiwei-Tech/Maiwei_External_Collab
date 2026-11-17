export type MarketKey = "UK" | "EU" | "FR" | "CA" | "AU";

export interface Dimensions {
  lengthCm: number;
  widthCm: number;
  heightCm: number;
}

export interface CalculatorInput extends Dimensions {
  market: MarketKey;
  priceLocal: number;
  purchaseCostRmb: number;
  weightKg: number;
  fxRate: number;
  commissionRatePct: number;
  taxRatePct: number;
  purchaseLogisticsRmb: number;
  packingFeeRmb: number;
  firstLegRateRmbPerKg: number;
  firstLegFactor: number;
  dimensionalDivisor: number;
  fbaOverrideLocal: number | null;
  /** 是否为特定低价类目(美容/健康个护/办公/食品/图书/厨房等);影响 UK/EU/FR 低价档门槛 */
  isLowPriceSpecificCategory?: boolean;
}

export type FbaProgram = "standard" | "low-price";
export type FbaSource = "automatic" | "manual";
export type WeightMode = "actual" | "chargeable";

export interface MarketConfig {
  key: MarketKey;
  label: string;
  currencyCode: string;
  currencySymbol: string;
  currencyName: string;
  lowPriceRule: string;
  dimensionalDivisor: number;
  defaultFxRate: number;
  defaultTaxRatePct: number;
  defaultCommissionRatePct: number;
  defaultFirstLegRateRmbPerKg: number;
  defaultFirstLegFactor: number;
  deliveryFeeTaxRatePct: number;
  /** 低价档门槛(含税售价):大多数类目 */
  lowPriceThresholdGeneral: number;
  /** 低价档门槛(含税售价):特定类目(美容/健康个护/办公/食品/图书/厨房等) */
  lowPriceThresholdSpecific: number;
  /** 是否有官方价目表截图(UK/EU 有,CA/AU 暂无) */
  hasOfficialSource: boolean;
}

export interface FbaResult {
  market: MarketKey;
  feeLocal: number;
  currencyCode: string;
  /** 用户请求档(售价 vs 门槛判定) */
  program: FbaProgram;
  /** 实际计费档(低价超档回退标准档时 = standard) */
  effectiveProgram: FbaProgram;
  /** 是否因超出内置档位而回退估算 */
  isFallback: boolean;
  /** 判定低价/标准所用的门槛值(本币) */
  thresholdLocal: number;
  sizeName: string;
  tierName: string;
  chargeableWeightKg: number;
  billableWeightKg: number;
  weightMode: WeightMode;
  note?: string;
}

/** 计费依据(驱动「资料源」面板,UI 不再重算逻辑) */
export interface FbaEvidence {
  market: MarketKey;
  currencyCode: string;
  /** UK/EU/FR 有官方价目表截图;CA/AU 无,走内置档位表 */
  hasOfficialSource: boolean;
  /** 官方截图键:uk/eu/fr-low 或 standard;手动覆盖或 CA/AU 时为 null */
  sourceKey: string | null;
  sizeName: string;
  tierName: string;
  feeLocal: number;
  requestedProgram: FbaProgram;
  effectiveProgram: FbaProgram;
  isFallback: boolean;
  thresholdLocal: number;
  priceLocal: number;
  weightMode: WeightMode;
  dimensionalDivisor: number;
  actualWeightKg: number;
  volumeWeightKg: number;
  billableWeightKg: number;
  fbaSource: FbaSource;
  note?: string;
}

export interface CalculationResult {
  market: MarketKey;
  currencyCode: string;
  currencySymbol: string;
  priceLocal: number;
  grossRevenueRmb: number;
  fbaFeeLocal: number;
  fbaFeeRmb: number;
  deliveryFeeTaxLocal: number;
  deliveryFeeTaxRmb: number;
  fbaSource: FbaSource;
  commissionLocal: number;
  commissionRmb: number;
  taxLocal: number;
  taxRmb: number;
  netAfterPlatformLocal: number;
  chargeableWeightKg: number;
  volumeWeightKg: number;
  firstLegRmb: number;
  totalCostRmb: number;
  profitRmb: number;
  profitLocal: number;
  grossMarginPct: number;
  roiPct: number;
  fba: FbaResult;
  evidence: FbaEvidence;
}

interface EuropeTier {
  sizeName: string;
  tierName: string;
  maxDims: Dimensions;
  maxWeightKg: number;
  weightMode: "actual" | "chargeable";
  fee: Record<"UK" | "EU" | "FR", number>;
}

interface SimpleTier {
  sizeName: string;
  tierName: string;
  maxDims: Dimensions;
  maxWeightKg: number;
  weightMode: "actual" | "chargeable";
  standardFee: number;
  lowFee?: number;
}

export const MARKET_CONFIGS: Record<MarketKey, MarketConfig> = {
  UK: {
    key: "UK",
    label: "英国",
    currencyCode: "GBP",
    currencySymbol: "£",
    currencyName: "英镑",
    lowPriceRule: "含税售价 ≤ £20(特定类目 ≤ £10)走低价档",
    dimensionalDivisor: 5000,
    defaultFxRate: 9,
    defaultTaxRatePct: 17,
    defaultCommissionRatePct: 15,
    defaultFirstLegRateRmbPerKg: 50,
    defaultFirstLegFactor: 1.1,
    deliveryFeeTaxRatePct: 0,
    lowPriceThresholdGeneral: 20,
    lowPriceThresholdSpecific: 10,
    hasOfficialSource: true
  },
  EU: {
    key: "EU",
    label: "欧洲",
    currencyCode: "EUR",
    currencySymbol: "€",
    currencyName: "欧元",
    lowPriceRule: "含税售价 ≤ €20(特定类目 ≤ €11)走低价档",
    dimensionalDivisor: 5000,
    defaultFxRate: 7.5,
    defaultTaxRatePct: 17,
    defaultCommissionRatePct: 15,
    defaultFirstLegRateRmbPerKg: 50,
    defaultFirstLegFactor: 1.1,
    deliveryFeeTaxRatePct: 0,
    lowPriceThresholdGeneral: 20,
    lowPriceThresholdSpecific: 11,
    hasOfficialSource: true
  },
  FR: {
    key: "FR",
    label: "法国",
    currencyCode: "EUR",
    currencySymbol: "€",
    currencyName: "欧元",
    lowPriceRule: "含税售价 ≤ €20(特定类目 ≤ €12)且符合尺寸/重量限制走低价档",
    dimensionalDivisor: 5000,
    defaultFxRate: 7.5,
    defaultTaxRatePct: 17,
    defaultCommissionRatePct: 15,
    defaultFirstLegRateRmbPerKg: 50,
    defaultFirstLegFactor: 1.1,
    deliveryFeeTaxRatePct: 0,
    lowPriceThresholdGeneral: 20,
    lowPriceThresholdSpecific: 12,
    hasOfficialSource: true
  },
  CA: {
    key: "CA",
    label: "加拿大",
    currencyCode: "CAD",
    currencySymbol: "C$",
    currencyName: "加元",
    lowPriceRule: "售价 < CAD 14，FBA 配送费减 CAD 0.80",
    dimensionalDivisor: 5000,
    defaultFxRate: 4.8,
    defaultTaxRatePct: 0,
    defaultCommissionRatePct: 15,
    defaultFirstLegRateRmbPerKg: 40,
    defaultFirstLegFactor: 1,
    deliveryFeeTaxRatePct: 0,
    lowPriceThresholdGeneral: 14,
    lowPriceThresholdSpecific: 14,
    hasOfficialSource: false
  },
  AU: {
    key: "AU",
    label: "澳洲",
    currencyCode: "AUD",
    currencySymbol: "A$",
    currencyName: "澳元",
    lowPriceRule: "售价 < AUD 13 走低价列",
    dimensionalDivisor: 4000,
    defaultFxRate: 4.5,
    defaultTaxRatePct: 0,
    defaultCommissionRatePct: 13,
    defaultFirstLegRateRmbPerKg: 40,
    defaultFirstLegFactor: 1,
    deliveryFeeTaxRatePct: 10,
    lowPriceThresholdGeneral: 13,
    lowPriceThresholdSpecific: 13,
    hasOfficialSource: false
  }
};

export const DEFAULT_CALCULATOR_INPUT: CalculatorInput = {
  market: "UK",
  priceLocal: 19.99,
  purchaseCostRmb: 30,
  lengthCm: 20,
  widthCm: 15,
  heightCm: 3,
  weightKg: 0.3,
  fxRate: MARKET_CONFIGS.UK.defaultFxRate,
  commissionRatePct: MARKET_CONFIGS.UK.defaultCommissionRatePct,
  taxRatePct: MARKET_CONFIGS.UK.defaultTaxRatePct,
  purchaseLogisticsRmb: 2,
  packingFeeRmb: 1,
  firstLegRateRmbPerKg: MARKET_CONFIGS.UK.defaultFirstLegRateRmbPerKg,
  firstLegFactor: MARKET_CONFIGS.UK.defaultFirstLegFactor,
  dimensionalDivisor: MARKET_CONFIGS.UK.dimensionalDivisor,
  fbaOverrideLocal: null,
  isLowPriceSpecificCategory: false
};

const EUROPE_LOW_TIERS: EuropeTier[] = [
  tier("轻小信封", "≤20g", [33, 23, 2.5], 0.02, "actual", 1.46, 1.61, 2.24),
  tier("轻小信封", "≤40g", [33, 23, 2.5], 0.04, "actual", 1.5, 1.64, 2.26),
  tier("轻小信封", "≤60g", [33, 23, 2.5], 0.06, "actual", 1.52, 1.66, 2.27),
  tier("轻小信封", "≤80g", [33, 23, 2.5], 0.08, "actual", 1.67, 1.8, 2.79),
  tier("轻小信封", "≤100g", [33, 23, 2.5], 0.1, "actual", 1.7, 1.83, 2.81),
  tier("标准信封", "≤210g", [33, 23, 2.5], 0.21, "actual", 1.73, 1.86, 2.81),
  tier("标准信封", "≤460g", [33, 23, 2.5], 0.46, "actual", 1.87, 2.02, 3.31),
  tier("大号信封", "≤960g", [33, 23, 4], 0.96, "actual", 2.42, 2.39, 3.96),
  tier("超大号信封", "≤960g", [33, 23, 6], 0.96, "actual", 2.65, 2.78, 4.31),
  // 低价档不计体积重(价目表脚注):全部按实重计费,小包裹亦然
  tier("小包裹", "≤150g", [35, 25, 12], 0.15, "actual", 2.67, 2.78, 4.31),
  tier("小包裹", "≤400g", [35, 25, 12], 0.4, "actual", 2.7, 2.99, 4.71)
];

const EUROPE_STANDARD_TIERS: EuropeTier[] = [
  tier("轻小信封", "≤20g", [33, 23, 2.5], 0.02, "actual", 1.83, 2.07, 2.75),
  tier("轻小信封", "≤40g", [33, 23, 2.5], 0.04, "actual", 1.87, 2.11, 2.76),
  tier("轻小信封", "≤60g", [33, 23, 2.5], 0.06, "actual", 1.89, 2.13, 2.78),
  tier("轻小信封", "≤80g", [33, 23, 2.5], 0.08, "actual", 2.07, 2.26, 3.3),
  tier("轻小信封", "≤100g", [33, 23, 2.5], 0.1, "actual", 2.08, 2.28, 3.32),
  tier("标准信封", "≤210g", [33, 23, 2.5], 0.21, "actual", 2.1, 2.31, 3.33),
  tier("标准信封", "≤460g", [33, 23, 2.5], 0.46, "actual", 2.16, 2.42, 3.77),
  tier("大号信封", "≤960g", [33, 23, 4], 0.96, "actual", 2.72, 2.78, 4.39),
  tier("超大号信封", "≤960g", [33, 23, 6], 0.96, "actual", 2.94, 3.16, 4.72),
  tier("小包裹", "≤150g", [35, 25, 12], 0.15, "chargeable", 2.91, 3.12, 4.56),
  tier("小包裹", "≤400g", [35, 25, 12], 0.4, "chargeable", 3, 3.13, 5.07),
  tier("小包裹", "≤900g", [35, 25, 12], 0.9, "chargeable", 3.04, 3.14, 5.79),
  tier("小包裹", "≤1.4kg", [35, 25, 12], 1.4, "chargeable", 3.05, 3.15, 5.87),
  tier("小包裹", "≤1.9kg", [35, 25, 12], 1.9, "chargeable", 3.25, 3.17, 6.1),
  tier("小包裹", "≤3.9kg", [35, 25, 12], 3.9, "chargeable", 3.27, 4.28, 7.8),
  tier("标准包裹", "≤150g", [45, 34, 26], 0.15, "chargeable", 2.94, 3.13, 4.58),
  tier("标准包裹", "≤400g", [45, 34, 26], 0.4, "chargeable", 3.01, 3.16, 5.22),
  tier("标准包裹", "≤900g", [45, 34, 26], 0.9, "chargeable", 3.06, 3.18, 6.01),
  tier("标准包裹", "≤1.4kg", [45, 34, 26], 1.4, "chargeable", 3.26, 3.67, 6.41),
  tier("标准包裹", "≤1.9kg", [45, 34, 26], 1.9, "chargeable", 3.48, 3.69, 6.44),
  tier("标准包裹", "≤2.9kg", [45, 34, 26], 2.9, "chargeable", 3.49, 4.29, 7.08),
  tier("标准包裹", "≤3.9kg", [45, 34, 26], 3.9, "chargeable", 3.54, 4.83, 7.81),
  tier("标准包裹", "≤5.9kg", [45, 34, 26], 5.9, "chargeable", 3.56, 4.96, 8.22),
  tier("标准包裹", "≤8.9kg", [45, 34, 26], 8.9, "chargeable", 3.57, 5.77, 8.84),
  tier(
    "标准包裹",
    "≤11.9kg",
    [45, 34, 26],
    11.9,
    "chargeable",
    3.58,
    6.39,
    9.38
  )
];

const CANADA_LOW_PRICE_DISCOUNT = 0.8;

const CANADA_ENVELOPE_TIERS: SimpleTier[] = [
  simpleTier("信封", "≤100g", [33, 23, 2.5], 0.1, "chargeable", 4.46),
  simpleTier("信封", "≤200g", [33, 23, 2.5], 0.2, "chargeable", 4.71),
  simpleTier("信封", "≤300g", [33, 23, 2.5], 0.3, "chargeable", 5.01),
  simpleTier("信封", "≤400g", [33, 23, 2.5], 0.4, "chargeable", 5.28),
  simpleTier("信封", "≤500g", [33, 23, 2.5], 0.5, "chargeable", 5.62)
];

const CANADA_STANDARD_TIERS: SimpleTier[] = [
  simpleTier("标准件", "≤100g", [45, 34, 26], 0.1, "chargeable", 5.92),
  simpleTier("标准件", "≤200g", [45, 34, 26], 0.2, "chargeable", 6.12),
  simpleTier("标准件", "≤300g", [45, 34, 26], 0.3, "chargeable", 6.36),
  simpleTier("标准件", "≤400g", [45, 34, 26], 0.4, "chargeable", 6.73),
  simpleTier("标准件", "≤500g", [45, 34, 26], 0.5, "chargeable", 7.23),
  simpleTier("标准件", "≤600g", [45, 34, 26], 0.6, "chargeable", 7.4),
  simpleTier("标准件", "≤700g", [45, 34, 26], 0.7, "chargeable", 7.71),
  simpleTier("标准件", "≤800g", [45, 34, 26], 0.8, "chargeable", 7.95),
  simpleTier("标准件", "≤900g", [45, 34, 26], 0.9, "chargeable", 8.25),
  simpleTier("标准件", "≤1kg", [45, 34, 26], 1, "chargeable", 8.49),
  simpleTier("标准件", "≤1.1kg", [45, 34, 26], 1.1, "chargeable", 8.58),
  simpleTier("标准件", "≤1.2kg", [45, 34, 26], 1.2, "chargeable", 8.84),
  simpleTier("标准件", "≤1.3kg", [45, 34, 26], 1.3, "chargeable", 9.04),
  simpleTier("标准件", "≤1.4kg", [45, 34, 26], 1.4, "chargeable", 9.29),
  simpleTier("标准件", "≤1.5kg", [45, 34, 26], 1.5, "chargeable", 9.6)
];

const AUSTRALIA_TIERS: SimpleTier[] = [
  simpleTier("小号信封", "≤75g", [20, 15, 1], 0.075, "actual", 4.55, 3.64),
  simpleTier("标准信封", "≤75g", [33, 23, 2.5], 0.075, "actual", 4.58, 3.67),
  simpleTier("标准信封", "≤225g", [33, 23, 2.5], 0.225, "actual", 5.26, 4.35),
  simpleTier("标准信封", "≤475g", [33, 23, 2.5], 0.475, "actual", 5.61, 4.7),
  simpleTier("大号信封", "≤225g", [33, 23, 5], 0.225, "actual", 6.78, 5.87),
  simpleTier("大号信封", "≤475g", [33, 23, 5], 0.475, "actual", 7.02, 6.11),
  simpleTier("大号信封", "≤975g", [33, 23, 5], 0.975, "actual", 8.29, 7.38),
  simpleTier("包裹", "≤250g", [45, 34, 20], 0.25, "chargeable", 7.34, 6.43),
  simpleTier("包裹", "≤500g", [45, 34, 20], 0.5, "chargeable", 7.64, 6.73),
  simpleTier("包裹", "≤1kg", [45, 34, 20], 1, "chargeable", 9.22, 8.31),
  simpleTier("包裹", "≤1.5kg", [45, 34, 20], 1.5, "chargeable", 9.68, 8.77),
  simpleTier("包裹", "≤2kg", [45, 34, 20], 2, "chargeable", 9.81, 8.9),
  simpleTier("包裹", "≤3kg", [45, 34, 20], 3, "chargeable", 9.86, 8.95),
  simpleTier("包裹", "≤4kg", [45, 34, 20], 4, "chargeable", 10.18, 9.27),
  simpleTier("包裹", "≤5kg", [45, 34, 20], 5, "chargeable", 10.19, 9.28),
  simpleTier("包裹", "≤6kg", [45, 34, 20], 6, "chargeable", 11.1, 10.19),
  simpleTier("包裹", "≤7kg", [45, 34, 20], 7, "chargeable", 11.26, 10.35),
  simpleTier("包裹", "≤8kg", [45, 34, 20], 8, "chargeable", 11.26, 10.35),
  simpleTier("包裹", "≤9kg", [45, 34, 20], 9, "chargeable", 11.27, 10.36),
  simpleTier("包裹", "≤10kg", [45, 34, 20], 10, "chargeable", 11.27, 10.36),
  simpleTier("包裹", "≤11kg", [45, 34, 20], 11, "chargeable", 13.8, 12.89),
  simpleTier("包裹", "≤12kg", [45, 34, 20], 12, "chargeable", 13.93, 13.02)
];

/** 「计费依据」面板渲染的内置档位行(CA/AU 无官方截图,用此表当依据) */
export interface DisplayTierRow {
  sizeName: string;
  tierName: string;
  maxDims: Dimensions;
  maxWeightKg: number;
  weightMode: WeightMode;
  standardFee: number;
  lowFee?: number;
}

/** 返回某市场的内置档位表(CA/AU);UK/EU 走官方截图,返回空数组 */
export function getMarketTierRows(market: MarketKey): DisplayTierRow[] {
  const toRow = (t: SimpleTier): DisplayTierRow => ({
    sizeName: t.sizeName,
    tierName: t.tierName,
    maxDims: t.maxDims,
    maxWeightKg: t.maxWeightKg,
    weightMode: t.weightMode,
    standardFee: t.standardFee,
    lowFee: t.lowFee
  });
  if (market === "CA") {
    return [...CANADA_ENVELOPE_TIERS, ...CANADA_STANDARD_TIERS].map(toRow);
  }
  if (market === "AU") {
    return AUSTRALIA_TIERS.map(toRow);
  }
  return [];
}

export interface FbaReferenceRow {
  sizeName: string;
  tierName: string;
  maxDims: Dimensions;
  maxWeightKg: number;
  weightMode: WeightMode;
  feeLocal: number;
}

/** 文字费用参考直接投影计算器档位，不另存费率或改变原计费依据面板。 */
export function getFbaReferenceRows(
  market: MarketKey,
  program: FbaProgram
): FbaReferenceRow[] {
  if (market === "UK" || market === "EU" || market === "FR") {
    const tiers =
      program === "low-price" ? EUROPE_LOW_TIERS : EUROPE_STANDARD_TIERS;
    return tiers.map(({ fee, maxDims, ...row }) => ({
      ...row,
      maxDims: { ...maxDims },
      feeLocal: fee[market]
    }));
  }
  return getMarketTierRows(market).map(
    ({ standardFee, lowFee, maxDims, ...row }) => ({
      ...row,
      maxDims: { ...maxDims },
      feeLocal:
        program === "standard"
          ? standardFee
          : market === "CA"
            ? roundMoney(Math.max(0, standardFee - CANADA_LOW_PRICE_DISCOUNT))
            : (lowFee ?? standardFee)
    })
  );
}

function tier(
  sizeName: string,
  tierName: string,
  dims: [number, number, number],
  maxWeightKg: number,
  weightMode: "actual" | "chargeable",
  ukFee: number,
  euFee: number,
  frFee: number
): EuropeTier {
  return {
    sizeName,
    tierName,
    maxDims: tupleToDims(dims),
    maxWeightKg,
    weightMode,
    fee: { UK: ukFee, EU: euFee, FR: frFee }
  };
}

function simpleTier(
  sizeName: string,
  tierName: string,
  dims: [number, number, number],
  maxWeightKg: number,
  weightMode: "actual" | "chargeable",
  standardFee: number,
  lowFee?: number
): SimpleTier {
  return {
    sizeName,
    tierName,
    maxDims: tupleToDims(dims),
    maxWeightKg,
    weightMode,
    standardFee,
    lowFee
  };
}

function tupleToDims([lengthCm, widthCm, heightCm]: [
  number,
  number,
  number
]): Dimensions {
  return { lengthCm, widthCm, heightCm };
}

function sortedDims(dimensions: Dimensions): number[] {
  return [dimensions.lengthCm, dimensions.widthCm, dimensions.heightCm].sort(
    (a, b) => b - a
  );
}

function fitsDimensions(actual: Dimensions, max: Dimensions): boolean {
  const actualSorted = sortedDims(actual);
  const maxSorted = sortedDims(max);
  return actualSorted.every((value, index) => value <= maxSorted[index]);
}

function pickSimpleTier(
  tiers: SimpleTier[],
  dimensions: Dimensions,
  actualWeightKg: number,
  chargeableWeightKg: number
): SimpleTier | null {
  return (
    tiers.find(row => {
      const billableWeight =
        row.weightMode === "chargeable" ? chargeableWeightKg : actualWeightKg;
      return (
        fitsDimensions(dimensions, row.maxDims) &&
        billableWeight <= row.maxWeightKg
      );
    }) ?? null
  );
}

function pickEuropeTier(
  tiers: EuropeTier[],
  dimensions: Dimensions,
  actualWeightKg: number,
  chargeableWeightKg: number
): EuropeTier | null {
  return (
    tiers.find(row => {
      const billableWeight =
        row.weightMode === "chargeable" ? chargeableWeightKg : actualWeightKg;
      return (
        fitsDimensions(dimensions, row.maxDims) &&
        billableWeight <= row.maxWeightKg
      );
    }) ?? null
  );
}

function sanitizeNumber(value: number, fallback = 0): number {
  return Number.isFinite(value) ? value : fallback;
}

function round(value: number, digits = 4): number {
  const factor = 10 ** digits;
  return Math.round((value + Number.EPSILON) * factor) / factor;
}

function roundMoney(value: number): number {
  return round(value, 2);
}

function billableWeightFor(
  weightMode: "actual" | "chargeable",
  actualWeightKg: number,
  chargeableWeightKg: number
): number {
  return weightMode === "chargeable" ? chargeableWeightKg : actualWeightKg;
}

export function calculateVolumeWeight(
  market: MarketKey,
  dimensions: Dimensions,
  dimensionalDivisor = MARKET_CONFIGS[market].dimensionalDivisor
): number {
  const volumeWeight =
    (sanitizeNumber(dimensions.lengthCm) *
      sanitizeNumber(dimensions.widthCm) *
      sanitizeNumber(dimensions.heightCm)) /
    dimensionalDivisor;
  return round(Math.max(0, volumeWeight));
}

export function calculateChargeableWeight(
  market: MarketKey,
  dimensions: Dimensions,
  actualWeightKg: number,
  dimensionalDivisor = MARKET_CONFIGS[market].dimensionalDivisor
): number {
  return round(
    Math.max(
      sanitizeNumber(actualWeightKg),
      calculateVolumeWeight(market, dimensions, dimensionalDivisor)
    )
  );
}

export function calcFba(
  market: MarketKey,
  priceLocal: number,
  dimensions: Dimensions,
  actualWeightKg: number,
  isLowPriceSpecificCategory = false,
  dimensionalDivisor = MARKET_CONFIGS[market].dimensionalDivisor
): FbaResult {
  const config = MARKET_CONFIGS[market];
  const chargeableWeightKg = calculateChargeableWeight(
    market,
    dimensions,
    actualWeightKg,
    dimensionalDivisor
  );

  if (market === "UK" || market === "EU" || market === "FR") {
    return calcEuropeFba(
      market,
      priceLocal,
      dimensions,
      actualWeightKg,
      chargeableWeightKg,
      isLowPriceSpecificCategory
    );
  }
  if (market === "CA") {
    return calcCanadaFba(
      priceLocal,
      dimensions,
      actualWeightKg,
      chargeableWeightKg
    );
  }
  return calcAustraliaFba(
    priceLocal,
    dimensions,
    actualWeightKg,
    chargeableWeightKg,
    config
  );
}

function calcEuropeFba(
  market: "UK" | "EU" | "FR",
  priceLocal: number,
  dimensions: Dimensions,
  actualWeightKg: number,
  chargeableWeightKg: number,
  isLowPriceSpecificCategory: boolean
): FbaResult {
  const config = MARKET_CONFIGS[market];
  const thresholdLocal = isLowPriceSpecificCategory
    ? config.lowPriceThresholdSpecific
    : config.lowPriceThresholdGeneral;
  // 含税售价 ≤ 门槛 → 低价档(官方为闭区间 ≤;旧实现的 < 9.99 既错值又排除了边界)
  const requestedProgram: FbaProgram =
    priceLocal <= thresholdLocal ? "low-price" : "standard";
  const preferredTiers =
    requestedProgram === "low-price" ? EUROPE_LOW_TIERS : EUROPE_STANDARD_TIERS;
  let matched = pickEuropeTier(
    preferredTiers,
    dimensions,
    actualWeightKg,
    chargeableWeightKg
  );
  let effectiveProgram: FbaProgram = requestedProgram;
  let isFallback = false;
  let note: string | undefined;

  if (!matched && requestedProgram === "low-price") {
    matched = pickEuropeTier(
      EUROPE_STANDARD_TIERS,
      dimensions,
      actualWeightKg,
      chargeableWeightKg
    );
    effectiveProgram = "standard";
    isFallback = true;
    note = "超出低价内置档位，暂按标准 FBA 档位估算，可填写手动配送费校正。";
  }

  if (!matched) {
    matched = EUROPE_STANDARD_TIERS[EUROPE_STANDARD_TIERS.length - 1];
    effectiveProgram = "standard";
    isFallback = true;
    note = "超出内置欧洲标准包裹档位，结果仅作占位估算，请填写手动配送费。";
  }

  const billableWeightKg = billableWeightFor(
    matched.weightMode,
    actualWeightKg,
    chargeableWeightKg
  );

  return {
    market,
    feeLocal: matched.fee[market],
    currencyCode: config.currencyCode,
    program: requestedProgram,
    effectiveProgram,
    isFallback,
    thresholdLocal,
    sizeName: matched.sizeName,
    tierName: matched.tierName,
    chargeableWeightKg,
    billableWeightKg,
    weightMode: matched.weightMode,
    note
  };
}

function calcCanadaFba(
  priceLocal: number,
  dimensions: Dimensions,
  actualWeightKg: number,
  chargeableWeightKg: number
): FbaResult {
  const config = MARKET_CONFIGS.CA;
  const program: FbaProgram = priceLocal < 14 ? "low-price" : "standard";
  const discount = program === "low-price" ? CANADA_LOW_PRICE_DISCOUNT : 0;
  let matched =
    pickSimpleTier(
      CANADA_ENVELOPE_TIERS,
      dimensions,
      actualWeightKg,
      chargeableWeightKg
    ) ??
    pickSimpleTier(
      CANADA_STANDARD_TIERS,
      dimensions,
      actualWeightKg,
      chargeableWeightKg
    );
  let standardFee = matched?.standardFee ?? 0;
  let isFallback = false;
  let note: string | undefined;

  // 加拿大暂无官方价目表内置;1.5kg+ 续重为估算,基准锚定末档 ≤1.5kg=9.60,
  // 使 1.5kg 处连续且 base 可达(旧实现用 10.32 既不可达又制造 0.81 跳变)
  const CA_LAST_TIER_FEE = 9.6;
  const CA_LAST_TIER_MAX_KG = 1.5;
  if (!matched) {
    isFallback = true;
    matched = simpleTier(
      "标准件",
      "1.5kg+ 续重估算",
      [45, 34, 26],
      9,
      "chargeable",
      CA_LAST_TIER_FEE
    );
    if (
      fitsDimensions(dimensions, matched.maxDims) &&
      chargeableWeightKg <= 9
    ) {
      // round() 先消除浮点噪声,避免 (1.6-1.5)/0.1 因 FP 误算成 2 个续重单位
      const extraUnits = Math.max(
        0,
        Math.ceil(round((chargeableWeightKg - CA_LAST_TIER_MAX_KG) / 0.1))
      );
      standardFee = roundMoney(CA_LAST_TIER_FEE + extraUnits * 0.09);
      note = "加拿大 1.5kg+ 按每 100g 续重估算(内置估算,非官方费率)。";
    } else {
      standardFee = CA_LAST_TIER_FEE;
      note = "超出内置加拿大标准件档位，结果仅作占位估算，请填写手动配送费。";
    }
  }

  const billableWeightKg = billableWeightFor(
    matched.weightMode,
    actualWeightKg,
    chargeableWeightKg
  );

  return {
    market: "CA",
    feeLocal: roundMoney(Math.max(0, standardFee - discount)),
    currencyCode: config.currencyCode,
    program,
    effectiveProgram: program,
    isFallback,
    thresholdLocal: config.lowPriceThresholdGeneral,
    sizeName: matched.sizeName,
    tierName: matched.tierName,
    chargeableWeightKg,
    billableWeightKg,
    weightMode: matched.weightMode,
    note
  };
}

function calcAustraliaFba(
  priceLocal: number,
  dimensions: Dimensions,
  actualWeightKg: number,
  chargeableWeightKg: number,
  config: MarketConfig
): FbaResult {
  const program: FbaProgram = priceLocal < 13 ? "low-price" : "standard";
  let matched = pickSimpleTier(
    AUSTRALIA_TIERS,
    dimensions,
    actualWeightKg,
    chargeableWeightKg
  );
  let isFallback = false;
  let note: string | undefined;

  if (!matched) {
    matched = AUSTRALIA_TIERS[AUSTRALIA_TIERS.length - 1];
    isFallback = true;
    note = "超出内置澳洲包裹档位，结果仅作占位估算，请填写手动配送费。";
  }

  const billableWeightKg = billableWeightFor(
    matched.weightMode,
    actualWeightKg,
    chargeableWeightKg
  );
  const fee =
    program === "low-price" && matched.lowFee !== undefined
      ? matched.lowFee
      : matched.standardFee;

  return {
    market: "AU",
    feeLocal: fee,
    currencyCode: config.currencyCode,
    program,
    effectiveProgram: program,
    isFallback,
    thresholdLocal: config.lowPriceThresholdGeneral,
    sizeName: matched.sizeName,
    tierName: matched.tierName,
    chargeableWeightKg,
    billableWeightKg,
    weightMode: matched.weightMode,
    note
  };
}

export function calculateProfit(input: CalculatorInput): CalculationResult {
  const market = input.market;
  const config = MARKET_CONFIGS[market];
  const dimensions = {
    lengthCm: sanitizeNumber(input.lengthCm),
    widthCm: sanitizeNumber(input.widthCm),
    heightCm: sanitizeNumber(input.heightCm)
  };
  const priceLocal = sanitizeNumber(input.priceLocal);
  const fxRate = sanitizeNumber(input.fxRate);
  const actualWeightKg = sanitizeNumber(input.weightKg);
  const dimensionalDivisor = sanitizeNumber(
    input.dimensionalDivisor,
    config.dimensionalDivisor
  );
  const autoFba = calcFba(
    market,
    priceLocal,
    dimensions,
    actualWeightKg,
    input.isLowPriceSpecificCategory ?? false,
    dimensionalDivisor
  );
  const hasManualFba =
    input.fbaOverrideLocal !== null &&
    Number.isFinite(input.fbaOverrideLocal) &&
    input.fbaOverrideLocal >= 0;
  const fbaFeeLocal = hasManualFba ? input.fbaOverrideLocal : autoFba.feeLocal;
  const deliveryFeeTaxLocal =
    fbaFeeLocal * (sanitizeNumber(config.deliveryFeeTaxRatePct) / 100);
  const commissionLocal =
    priceLocal * (sanitizeNumber(input.commissionRatePct) / 100);
  const taxLocal = priceLocal * (sanitizeNumber(input.taxRatePct) / 100);
  const netAfterPlatformLocal =
    priceLocal - fbaFeeLocal - deliveryFeeTaxLocal - commissionLocal - taxLocal;
  const volumeWeightKg = calculateVolumeWeight(
    market,
    dimensions,
    dimensionalDivisor
  );
  const chargeableWeightKg = calculateChargeableWeight(
    market,
    dimensions,
    actualWeightKg,
    dimensionalDivisor
  );
  const firstLegRmb =
    chargeableWeightKg *
    sanitizeNumber(input.firstLegFactor, 1) *
    sanitizeNumber(input.firstLegRateRmbPerKg);
  const totalCostRmb =
    sanitizeNumber(input.purchaseCostRmb) +
    sanitizeNumber(input.purchaseLogisticsRmb) +
    sanitizeNumber(input.packingFeeRmb) +
    firstLegRmb;
  const profitRmb = netAfterPlatformLocal * fxRate - totalCostRmb;
  // 退化输入(汇率/售价/成本 ≤0)返回 NaN,由 UI 渲染 "—",避免把亏损粉饰成 0%
  const profitLocal = fxRate > 0 ? profitRmb / fxRate : NaN;
  const grossMarginPct =
    priceLocal > 0 ? (profitLocal / priceLocal) * 100 : NaN;
  const roiPct = totalCostRmb > 0 ? (profitRmb / totalCostRmb) * 100 : NaN;

  const fbaSource: FbaSource = hasManualFba ? "manual" : "automatic";
  const sourceKey =
    config.hasOfficialSource && !hasManualFba
      ? `${market.toLowerCase()}-${autoFba.effectiveProgram === "low-price" ? "low" : "standard"}`
      : null;
  const evidence: FbaEvidence = {
    market,
    currencyCode: config.currencyCode,
    hasOfficialSource: config.hasOfficialSource,
    sourceKey,
    sizeName: autoFba.sizeName,
    tierName: autoFba.tierName,
    feeLocal: autoFba.feeLocal,
    requestedProgram: autoFba.program,
    effectiveProgram: autoFba.effectiveProgram,
    isFallback: autoFba.isFallback,
    thresholdLocal: autoFba.thresholdLocal,
    priceLocal,
    weightMode: autoFba.weightMode,
    dimensionalDivisor,
    actualWeightKg,
    volumeWeightKg,
    billableWeightKg: autoFba.billableWeightKg,
    fbaSource,
    note: autoFba.note
  };

  return {
    market,
    currencyCode: config.currencyCode,
    currencySymbol: config.currencySymbol,
    priceLocal,
    grossRevenueRmb: priceLocal * fxRate,
    fbaFeeLocal,
    fbaFeeRmb: fbaFeeLocal * fxRate,
    deliveryFeeTaxLocal,
    deliveryFeeTaxRmb: deliveryFeeTaxLocal * fxRate,
    fbaSource,
    commissionLocal,
    commissionRmb: commissionLocal * fxRate,
    taxLocal,
    taxRmb: taxLocal * fxRate,
    netAfterPlatformLocal,
    chargeableWeightKg,
    volumeWeightKg,
    firstLegRmb,
    totalCostRmb,
    profitRmb,
    profitLocal,
    grossMarginPct,
    roiPct,
    fba: autoFba,
    evidence
  };
}

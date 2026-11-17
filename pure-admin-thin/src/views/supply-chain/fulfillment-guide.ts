import {
  calcFba,
  getFbaReferenceRows,
  MARKET_CONFIGS,
  type Dimensions,
  type FbaProgram,
  type MarketKey
} from "../profit-calculator/calculator";
import type { Candidate, Requirements, SourceData } from "@/api/supply-chain";

export interface PackageMeasurement extends Dimensions {
  weightKg: number;
}
interface Interval {
  min: number | null;
  max: number;
}
export interface SourcingRange {
  basis: "package" | "product" | "unknown";
  lower: PackageMeasurement | null;
  upper: PackageMeasurement | null;
  dimensions: Interval[] | null;
  weight: Interval | null;
  issues: string[];
}

const lengthUnits = { cm: 0, 厘米: 0, mm: -1, 毫米: -1, m: 2, 米: 2 };
const weightUnits = { kg: 0, 千克: 0, 公斤: 0, g: -3, 克: -3 };
const unitPattern = /(厘米|毫米|千克|公斤|cm|mm|kg|米|克|m|g)$/;
const upperPrefix = /^(?:<=|<|≤|不超过|最大|上限)/;
function normalize(value: unknown): string {
  if (typeof value !== "string") return "";
  const normalized = value.normalize("NFKC").toLowerCase();
  if (/[\d.]\s+[\d.]/.test(normalized)) return "";
  return normalized.replace(/\s/g, "");
}

function interval(
  text: string,
  units: Record<string, number>,
  sharedUnit = ""
): Interval | null {
  const match = text.match(
    /^(<=|<|≤|不超过|最大|上限)?(\d+(?:\.\d+)?)(厘米|毫米|千克|公斤|cm|mm|kg|米|克|m|g)?(?:[-~～至到\u2013\u2014](\d+(?:\.\d+)?)(厘米|毫米|千克|公斤|cm|mm|kg|米|克|m|g)?)?(以内|以下)?$/
  );
  if (!match || ((match[1] || match[6]) && match[4])) return null;
  const startUnit = match[3] || match[5] || sharedUnit;
  const endUnit = match[5] || match[3] || sharedUnit;
  if (units[startUnit] === undefined || units[endUnit] === undefined)
    return null;
  // Shift decimal units before parsing, so 475g and 0.475kg share the same boundary.
  const start = Number(`${match[2]}e${units[startUnit]}`);
  const end = Number(`${match[4] || match[2]}e${units[endUnit]}`);
  if (!(start > 0 && end >= start && end <= 100000)) return null;
  return { min: match[1] || match[6] ? null : start, max: end };
}

export function parseSourcingRange(requirements: Requirements): SourcingRange {
  const rawSize = normalize(requirements["尺寸范围"]);
  const rawWeight = normalize(requirements["重量范围"]);
  const basis =
    /^(商品|产品|净)/.test(rawSize) || /^净/.test(rawWeight)
      ? "product"
      : /^(销售)?包装/.test(rawSize) && /^(包装|毛重)/.test(rawWeight)
        ? "package"
        : "unknown";
  const size = rawSize.replace(
    /^(?:(?:销售)?包装|商品|产品)(?:尺寸)?[:：]?/,
    ""
  );
  const weightText = rawWeight.replace(
    /^(?:包装重量|包装毛重|包装|毛重|净重|重量)[:：]?/,
    ""
  );
  const weight = interval(weightText, weightUnits);
  const labeled = size.match(/^长(.+?)[,;]?宽(.+?)[,;]?(?:高|厚)(.+)$/);
  const isUpper = upperPrefix.test(size);
  const parts = labeled
    ? labeled.slice(1)
    : size.replace(upperPrefix, "").split(/[×x*]/);
  const sharedUnit = parts.at(-1)?.match(unitPattern)?.[1] || "";
  const parsed = parts.map(value =>
    interval(`${isUpper ? "<=" : ""}${value}`, lengthUnits, sharedUnit)
  );
  const dimensions =
    parsed.length === 3 && parsed.every(Boolean)
      ? (parsed as Interval[])
      : null;
  const issues: string[] = [];
  if (!dimensions)
    issues.push(
      parts.length === 3 && parts.every(value => /^\d+(?:\.\d+)?$/.test(value))
        ? "尺寸未标注单位，请补充 cm / mm / m（如 30×22×2.5cm）；未自动按厘米计算。"
        : "尺寸范围需包含明确的长、宽、高和单位；缺厚度、多个备选或模糊描述不自动推断。"
    );
  if (!weight) issues.push("重量范围需包含明确数值和 g / kg 单位，且有上限。");
  if (basis === "product")
    issues.push("当前是商品尺寸或净重，需补销售包装尺寸和毛重后核对尾程。");
  const measurement = (edge: "min" | "max"): PackageMeasurement | null => {
    if (issues.length || !dimensions || !weight) return null;
    const values = [...dimensions.map(value => value[edge]), weight[edge]];
    if (values.some(value => value === null)) return null;
    return {
      lengthCm: values[0]!,
      widthCm: values[1]!,
      heightCm: values[2]!,
      weightKg: values[3]!
    };
  };
  return {
    basis,
    lower: measurement("min"),
    upper: measurement("max"),
    dimensions,
    weight,
    issues
  };
}

export function sourcingMarket(country: unknown): MarketKey | null {
  const aliases: Record<string, MarketKey> = {
    uk: "UK",
    gb: "UK",
    英国: "UK",
    eu: "EU",
    欧洲: "EU",
    fr: "FR",
    france: "FR",
    法国: "FR",
    法国站: "FR",
    ca: "CA",
    加拿大: "CA",
    au: "AU",
    澳洲: "AU",
    澳大利亚: "AU"
  };
  return aliases[normalize(country)] || null;
}

export function packageMeasurement(
  source?: Candidate | SourceData | null
): PackageMeasurement | null {
  if (!source) return null;
  const values = [
    source.package_length_cm,
    source.package_width_cm,
    source.package_height_cm,
    source.gross_weight_g
  ];
  if (
    !values.every(
      value => typeof value === "number" && Number.isFinite(value) && value > 0
    )
  )
    return null;
  return {
    lengthCm: values[0]!,
    widthCm: values[1]!,
    heightCm: values[2]!,
    weightKg: values[3]! / 1000
  };
}

export function fulfillmentResult(
  measure: PackageMeasurement | null,
  market: MarketKey,
  program: FbaProgram
) {
  if (
    !measure ||
    !Object.values(measure).every(value => Number.isFinite(value) && value > 0)
  )
    return null;
  // Program is an explicit reference scenario, not a claim about product eligibility.
  const price =
    MARKET_CONFIGS[market].lowPriceThresholdGeneral +
    (program === "standard" ? 1 : -1);
  const result = calcFba(market, price, measure, measure.weightKg);
  const dimensions = [measure.lengthCm, measure.widthCm, measure.heightCm].sort(
    (a, b) => b - a
  );
  const tariff =
    getFbaReferenceRows(market, result.effectiveProgram).find(
      row =>
        row.sizeName === result.sizeName &&
        row.tierName === result.tierName &&
        result.billableWeightKg <= row.maxWeightKg &&
        row.feeLocal === result.feeLocal &&
        dimensions.every(
          (value, index) =>
            value <=
            [
              row.maxDims.lengthCm,
              row.maxDims.widthCm,
              row.maxDims.heightCm
            ].sort((a, b) => b - a)[index]
        )
    ) || null;
  return {
    result,
    tariff,
    feeLocal: tariff ? result.feeLocal : null,
    remainingWeightG: tariff
      ? Math.max(
          0,
          Math.round((tariff.maxWeightKg - result.billableWeightKg) * 1000)
        )
      : null
  };
}

export function comparePackage(
  measure: PackageMeasurement | null,
  range: SourcingRange
): string[] {
  if (
    !measure ||
    range.basis !== "package" ||
    !range.dimensions ||
    !range.weight
  )
    return [];
  const actual = [measure.lengthCm, measure.widthCm, measure.heightCm];
  const dimensions = range.dimensions;
  // Rotation is allowed, but each dimension must retain its paired lower/upper bounds.
  const fits = [
    [0, 1, 2],
    [0, 2, 1],
    [1, 0, 2],
    [1, 2, 0],
    [2, 0, 1],
    [2, 1, 0]
  ].some(order =>
    dimensions.every((bounds, index) => {
      const value = actual[order[index]];
      return (
        value <= bounds.max && (bounds.min === null || value >= bounds.min)
      );
    })
  );
  const messages: string[] = [];
  if (!fits) messages.push("包装尺寸超出运营填写范围");
  if (
    measure.weightKg > range.weight.max ||
    (range.weight.min !== null && measure.weightKg < range.weight.min)
  )
    messages.push("包装重量超出运营填写范围");
  return messages;
}

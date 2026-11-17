import {
  MARKET_CONFIGS,
  type CalculatorInput,
  type MarketKey
} from "./calculator";

export const REQUIRED_MANUAL_FIELDS = [
  "priceLocal",
  "purchaseCostRmb",
  "purchaseLogisticsRmb",
  "weightKg",
  "lengthCm",
  "widthCm",
  "heightCm"
] as const;

export type RequiredManualField = (typeof REQUIRED_MANUAL_FIELDS)[number];

export const TRACKED_FIELDS = [
  ...REQUIRED_MANUAL_FIELDS,
  "fxRate",
  "commissionRatePct",
  "taxRatePct",
  "packingFeeRmb",
  "firstLegRateRmbPerKg",
  "firstLegFactor",
  "dimensionalDivisor"
] as const;

export type TrackedField = (typeof TRACKED_FIELDS)[number];
export type FieldOrigin = "system" | "manual";
export type FormOrigins = Record<TrackedField, FieldOrigin>;

export type ProfitCalculatorForm = Omit<CalculatorInput, RequiredManualField> &
  Record<RequiredManualField, number | null>;

const REQUIRED_FIELD_LABELS: Record<RequiredManualField, string> = {
  priceLocal: "售价",
  purchaseCostRmb: "采购成本",
  purchaseLogisticsRmb: "采购物流费",
  weightKg: "实重",
  lengthCm: "长",
  widthCm: "宽",
  heightCm: "高"
};

const MARKET_DEFAULT_FIELDS = [
  "fxRate",
  "commissionRatePct",
  "taxRatePct",
  "firstLegRateRmbPerKg",
  "firstLegFactor",
  "dimensionalDivisor"
] as const satisfies readonly TrackedField[];

const FORM_KEYS = [
  "market",
  "priceLocal",
  "purchaseCostRmb",
  "lengthCm",
  "widthCm",
  "heightCm",
  "weightKg",
  "fxRate",
  "commissionRatePct",
  "taxRatePct",
  "purchaseLogisticsRmb",
  "packingFeeRmb",
  "firstLegRateRmbPerKg",
  "firstLegFactor",
  "dimensionalDivisor",
  "fbaOverrideLocal",
  "isLowPriceSpecificCategory"
] as const;

export interface ProfitCalculatorDraft {
  form: ProfitCalculatorForm;
  origins: FormOrigins;
  savedAt: string;
}

export function createDefaultCalculatorForm(
  market: MarketKey = "UK"
): ProfitCalculatorForm {
  const config = MARKET_CONFIGS[market];
  return {
    market,
    priceLocal: null,
    purchaseCostRmb: null,
    lengthCm: null,
    widthCm: null,
    heightCm: null,
    weightKg: null,
    fxRate: config.defaultFxRate,
    commissionRatePct: config.defaultCommissionRatePct,
    taxRatePct: config.defaultTaxRatePct,
    purchaseLogisticsRmb: null,
    packingFeeRmb: 2,
    firstLegRateRmbPerKg: config.defaultFirstLegRateRmbPerKg,
    firstLegFactor: config.defaultFirstLegFactor,
    dimensionalDivisor: config.dimensionalDivisor,
    fbaOverrideLocal: null,
    isLowPriceSpecificCategory: false
  };
}

export function createInitialOrigins(): FormOrigins {
  return Object.fromEntries(
    TRACKED_FIELDS.map(field => [
      field,
      REQUIRED_MANUAL_FIELDS.includes(field as RequiredManualField)
        ? "manual"
        : "system"
    ])
  ) as FormOrigins;
}

export function getMissingRequiredFields(form: ProfitCalculatorForm): string[] {
  return REQUIRED_MANUAL_FIELDS.filter(
    field => !isFiniteNumber(form[field])
  ).map(field => REQUIRED_FIELD_LABELS[field]);
}

export function toCalculatorInput(
  form: ProfitCalculatorForm
): CalculatorInput | null {
  if (getMissingRequiredFields(form).length > 0) return null;
  return { ...form } as CalculatorInput;
}

export function markFieldManual(
  origins: FormOrigins,
  field: TrackedField
): FormOrigins {
  return { ...origins, [field]: "manual" };
}

export function applyMarketDefaults(
  form: ProfitCalculatorForm,
  origins: FormOrigins,
  market: MarketKey
): { form: ProfitCalculatorForm; origins: FormOrigins } {
  const config = MARKET_CONFIGS[market];
  const nextForm: ProfitCalculatorForm = {
    ...form,
    market,
    fxRate: config.defaultFxRate,
    commissionRatePct: config.defaultCommissionRatePct,
    taxRatePct: config.defaultTaxRatePct,
    firstLegRateRmbPerKg: config.defaultFirstLegRateRmbPerKg,
    firstLegFactor: config.defaultFirstLegFactor,
    dimensionalDivisor: config.dimensionalDivisor,
    packingFeeRmb: origins.packingFeeRmb === "system" ? 2 : form.packingFeeRmb,
    fbaOverrideLocal: null,
    isLowPriceSpecificCategory: false
  };
  const nextOrigins = { ...origins };
  MARKET_DEFAULT_FIELDS.forEach(field => {
    nextOrigins[field] = "system";
  });
  return { form: nextForm, origins: nextOrigins };
}

export function getDraftStorageKey(username: string): string {
  return `profit-calculator:draft:v1:${encodeURIComponent(username.trim() || "anonymous")}`;
}

export function serializeDraft(
  form: ProfitCalculatorForm,
  origins: FormOrigins,
  now = new Date()
): string {
  return JSON.stringify({
    version: 1,
    savedAt: now.toISOString(),
    form,
    origins
  });
}

export function parseDraft(raw: string | null): ProfitCalculatorDraft | null {
  if (!raw) return null;
  try {
    const payload: unknown = JSON.parse(raw);
    if (
      !isRecord(payload) ||
      !hasExactKeys(payload, ["version", "savedAt", "form", "origins"])
    ) {
      return null;
    }
    if (payload.version !== 1 || !isValidDateString(payload.savedAt))
      return null;
    if (!isValidForm(payload.form) || !isValidOrigins(payload.origins))
      return null;
    return {
      form: payload.form,
      origins: payload.origins,
      savedAt: payload.savedAt
    };
  } catch {
    return null;
  }
}

function isValidForm(value: unknown): value is ProfitCalculatorForm {
  if (!isRecord(value) || !hasExactKeys(value, FORM_KEYS)) return false;
  if (!isMarket(value.market)) return false;
  if (typeof value.isLowPriceSpecificCategory !== "boolean") return false;
  if (!isNullableFiniteNumber(value.fbaOverrideLocal)) return false;

  for (const field of REQUIRED_MANUAL_FIELDS) {
    if (!isNullableFiniteNumber(value[field])) return false;
  }
  for (const field of TRACKED_FIELDS) {
    if (
      !REQUIRED_MANUAL_FIELDS.includes(field as RequiredManualField) &&
      !isFiniteNumber(value[field])
    ) {
      return false;
    }
  }
  return true;
}

function isValidOrigins(value: unknown): value is FormOrigins {
  if (!isRecord(value) || !hasExactKeys(value, TRACKED_FIELDS)) return false;
  return TRACKED_FIELDS.every(
    field => value[field] === "system" || value[field] === "manual"
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function hasExactKeys(
  value: Record<string, unknown>,
  expectedKeys: readonly string[]
): boolean {
  const actual = Object.keys(value).sort();
  const expected = [...expectedKeys].sort();
  return (
    actual.length === expected.length &&
    actual.every((key, index) => key === expected[index])
  );
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isNullableFiniteNumber(value: unknown): value is number | null {
  return value === null || isFiniteNumber(value);
}

function isMarket(value: unknown): value is MarketKey {
  return (
    value === "UK" ||
    value === "EU" ||
    value === "FR" ||
    value === "CA" ||
    value === "AU"
  );
}

function isValidDateString(value: unknown): value is string {
  return typeof value === "string" && Number.isFinite(Date.parse(value));
}

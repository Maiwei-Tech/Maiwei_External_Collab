/**
 * 单位换算逻辑 —— 四维度,每维「一换多」。
 *
 * 每个单位定义 toBase / fromBase 两个函数:
 *   - 线性单位(长度/重量/体积)用 linear(factor):factor = 1 个该单位 = 多少基准单位。
 *   - 温度是仿射变换(有偏移,不是纯比例),单独写 toBase/fromBase。
 *
 * 换算永远走「先转基准,再从基准转目标」,任意单位互算都对、不累积误差。
 */

export type UnitKind = "length" | "weight" | "temperature" | "volume";

export interface UnitDef {
  /** 机器码,如 "cm" / "in" */
  code: string;
  /** 中文名 */
  name: string;
  /** 展示用短符号 */
  symbol: string;
  toBase: (v: number) => number;
  fromBase: (v: number) => number;
}

export interface UnitGroup {
  kind: UnitKind;
  label: string;
  /** 基准单位 code(组内换算的中转单位) */
  baseCode: string;
  units: UnitDef[];
}

/** 单位换算结果的统一数字格式，供界面展示和剪贴板文本共用。 */
export function formatUnitValue(value: number | null): string {
  if (value == null || !Number.isFinite(value)) return "";
  if (value === 0) return "0";
  const absolute = Math.abs(value);
  if (absolute < 1e-4 || absolute >= 1e9) return value.toExponential(3);
  return value.toFixed(6).replace(/\.?0+$/, "");
}

/** 将一行尺寸结果格式化为可直接使用的「数值 + 单位」剪贴板文本。 */
export function formatDimensionCopyText(
  values: readonly number[],
  unitSymbol: string
): string {
  const symbol = unitSymbol.trim();
  if (
    values.length === 0 ||
    values.some(value => !Number.isFinite(value)) ||
    !symbol
  ) {
    return "";
  }
  return `${values.map(formatUnitValue).join(" × ")} ${symbol}`;
}

/** 线性单位:1 个该单位 = factor 个基准单位 */
function linear(factor: number): Pick<UnitDef, "toBase" | "fromBase"> {
  return {
    toBase: v => v * factor,
    fromBase: v => v / factor
  };
}

export const UNIT_GROUPS: UnitGroup[] = [
  {
    kind: "length",
    label: "长度",
    baseCode: "m",
    units: [
      { code: "mm", name: "毫米", symbol: "mm", ...linear(0.001) },
      { code: "cm", name: "厘米", symbol: "cm", ...linear(0.01) },
      { code: "m", name: "米", symbol: "m", ...linear(1) },
      { code: "in", name: "英寸", symbol: "in", ...linear(0.0254) },
      { code: "ft", name: "英尺", symbol: "ft", ...linear(0.3048) }
    ]
  },
  {
    kind: "weight",
    label: "重量",
    baseCode: "kg",
    units: [
      { code: "g", name: "克", symbol: "g", ...linear(0.001) },
      { code: "kg", name: "千克", symbol: "kg", ...linear(1) },
      { code: "oz", name: "盎司", symbol: "oz", ...linear(0.028349523125) },
      { code: "lb", name: "磅", symbol: "lb", ...linear(0.45359237) }
    ]
  },
  {
    kind: "temperature",
    label: "温度",
    baseCode: "C",
    units: [
      {
        code: "C",
        name: "摄氏度",
        symbol: "℃",
        toBase: v => v,
        fromBase: v => v
      },
      {
        code: "F",
        name: "华氏度",
        symbol: "℉",
        toBase: v => ((v - 32) * 5) / 9,
        fromBase: v => (v * 9) / 5 + 32
      },
      {
        code: "K",
        name: "开尔文",
        symbol: "K",
        toBase: v => v - 273.15,
        fromBase: v => v + 273.15
      }
    ]
  },
  {
    kind: "volume",
    label: "体积",
    baseCode: "L",
    units: [
      { code: "ml", name: "毫升", symbol: "ml", ...linear(0.001) },
      { code: "L", name: "升", symbol: "L", ...linear(1) },
      {
        code: "floz",
        name: "液量盎司(美)",
        symbol: "fl oz",
        ...linear(0.0295735295625)
      },
      { code: "gal", name: "加仑(美)", symbol: "gal", ...linear(3.785411784) }
    ]
  }
];

export function unitGroup(kind: UnitKind): UnitGroup {
  const g = UNIT_GROUPS.find(x => x.kind === kind);
  if (!g) throw new Error(`unknown unit kind: ${kind}`);
  return g;
}

export function findUnit(group: UnitGroup, code: string): UnitDef | undefined {
  return group.units.find(u => u.code === code);
}

/** 在同一维度内把 value 从 from 单位换到 to 单位 */
export function convertUnit(
  group: UnitGroup,
  value: number,
  from: string,
  to: string
): number | null {
  if (!isFinite(value)) return null;
  const uf = findUnit(group, from);
  const ut = findUnit(group, to);
  if (!uf || !ut) return null;
  return ut.fromBase(uf.toBase(value));
}

export interface UnitConverted {
  code: string;
  value: number | null;
}

export type DimensionCount = 2 | 3;

export interface DimensionConversion {
  code: string;
  values: number[];
}

export type DimensionMeasure =
  | {
      kind: "area";
      sourceCode: string;
      sourceValue: number;
      squareCm: number;
      squareM: number;
    }
  | {
      kind: "volume";
      sourceCode: string;
      sourceValue: number;
      cubicCm: number;
      liters: number;
      cubicM: number;
    };

/** 一换多:value(from 单位)换到组内所有其它单位 */
export function convertUnitToAll(
  group: UnitGroup,
  value: number,
  from: string
): UnitConverted[] {
  return group.units
    .filter(u => u.code !== from)
    .map(u => ({
      code: u.code,
      value: convertUnit(group, value, from, u.code)
    }));
}

function validDimensions(
  values: readonly number[],
  count: DimensionCount
): number[] | null {
  const active = values.slice(0, count);
  if (
    active.length !== count ||
    active.some(value => !Number.isFinite(value) || value < 0)
  ) {
    return null;
  }
  return active;
}

/** 长度尺寸组一次换算到所有长度单位，保持长、宽、高顺序。 */
export function convertDimensions(
  values: readonly number[],
  from: string,
  count: DimensionCount
): DimensionConversion[] {
  const active = validDimensions(values, count);
  if (!active) return [];

  const length = unitGroup("length");
  if (!findUnit(length, from)) return [];

  return length.units.map(unit => ({
    code: unit.code,
    values: active.map(
      value => convertUnit(length, value, from, unit.code) as number
    )
  }));
}

/** 二维返回面积，三维返回体积；统一补充运营常用的公制摘要。 */
export function calculateDimensionMeasure(
  values: readonly number[],
  from: string,
  count: DimensionCount
): DimensionMeasure | null {
  const active = validDimensions(values, count);
  if (!active) return null;

  const length = unitGroup("length");
  if (!findUnit(length, from)) return null;

  const sourceValue = active.reduce((product, value) => product * value, 1);
  const cmValues = active.map(
    value => convertUnit(length, value, from, "cm") as number
  );
  const cmProduct = cmValues.reduce((product, value) => product * value, 1);

  if (count === 2) {
    return {
      kind: "area",
      sourceCode: from,
      sourceValue,
      squareCm: cmProduct,
      squareM: cmProduct / 10_000
    };
  }

  return {
    kind: "volume",
    sourceCode: from,
    sourceValue,
    cubicCm: cmProduct,
    liters: cmProduct / 1_000,
    cubicM: cmProduct / 1_000_000
  };
}

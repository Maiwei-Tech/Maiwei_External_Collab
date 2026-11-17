/**
 * 体积重 / 计费重计算。
 *
 * 体积重(kg)= 长×宽×高(cm) ÷ 体积系数;系数按渠道:
 *   - 国际快递(DHL / FedEx / UPS)常用 5000
 *   - 空运(IATA)常用 6000
 *   - 也可自定义
 * 计费重 = max(体积重, 实重)。承运商按谁大收谁。
 *
 * 尺寸支持 cm / in,重量支持 kg / lb;内部统一转 cm³ 与 kg 计算,
 * 系数始终按 cm³/kg 解释,所以英寸输入也算得对(先转 cm)。
 */

export type DimUnit = "cm" | "in";
export type WeightUnit = "kg" | "lb";

export interface DivisorPreset {
  key: string;
  label: string;
  value: number;
}

export const DIVISOR_PRESETS: DivisorPreset[] = [
  { key: "express", label: "国际快递 DHL/FedEx/UPS", value: 5000 },
  { key: "air", label: "空运 IATA", value: 6000 }
];

const IN_TO_CM = 2.54;
const LB_TO_KG = 0.45359237;

export interface VolumetricInput {
  length: number;
  width: number;
  height: number;
  dimUnit: DimUnit;
  actualWeight: number;
  weightUnit: WeightUnit;
  /** cm³ per kg,如 5000 / 6000 */
  divisor: number;
}

export interface VolumetricResult {
  volumeCm3: number;
  volumetricKg: number;
  actualKg: number;
  chargeableKg: number;
  /** 哪个在计费:体积重 / 实重 / 相等 */
  governedBy: "volumetric" | "actual" | "equal";
  volumetricLb: number;
  actualLb: number;
  chargeableLb: number;
}

function toCm(v: number, unit: DimUnit): number {
  return unit === "in" ? v * IN_TO_CM : v;
}

function toKg(v: number, unit: WeightUnit): number {
  return unit === "lb" ? v * LB_TO_KG : v;
}

export function calcVolumetric(input: VolumetricInput): VolumetricResult {
  const l = toCm(Math.max(0, input.length || 0), input.dimUnit);
  const w = toCm(Math.max(0, input.width || 0), input.dimUnit);
  const h = toCm(Math.max(0, input.height || 0), input.dimUnit);
  const volumeCm3 = l * w * h;

  const divisor = input.divisor > 0 ? input.divisor : 5000;
  const volumetricKg = volumeCm3 / divisor;
  const actualKg = toKg(Math.max(0, input.actualWeight || 0), input.weightUnit);
  const chargeableKg = Math.max(volumetricKg, actualKg);

  let governedBy: VolumetricResult["governedBy"];
  if (Math.abs(volumetricKg - actualKg) < 1e-9) governedBy = "equal";
  else if (volumetricKg > actualKg) governedBy = "volumetric";
  else governedBy = "actual";

  return {
    volumeCm3,
    volumetricKg,
    actualKg,
    chargeableKg,
    governedBy,
    volumetricLb: volumetricKg / LB_TO_KG,
    actualLb: actualKg / LB_TO_KG,
    chargeableLb: chargeableKg / LB_TO_KG
  };
}

/*
 * 多站点(UK/EU/CA/AU)FBA 尾程 + 毛利计算 —— 纯 JS 端口。
 * ★这是 pure-admin-thin/src/views/profit-calculator/calculator.ts 的等价移植,
 *   费率表/口径与「毛利计算」独立工具完全一致(改费率请两边同步)。
 * 暴露为 window.ProfitCalc。
 */
(function () {
  "use strict";

  var MARKET_CONFIGS = {
    UK: { key: "UK", label: "英国", currencyCode: "GBP", currencySymbol: "£", lowPriceRule: "售价 < £9.99 走低价档", dimensionalDivisor: 5000, defaultFxRate: 9, defaultTaxRatePct: 17 },
    EU: { key: "EU", label: "欧洲", currencyCode: "EUR", currencySymbol: "€", lowPriceRule: "售价 < €9.99 走低价档", dimensionalDivisor: 5000, defaultFxRate: 7.5, defaultTaxRatePct: 17 },
    CA: { key: "CA", label: "加拿大", currencyCode: "CAD", currencySymbol: "C$", lowPriceRule: "售价 < CAD 14 尾程减 CAD 0.80", dimensionalDivisor: 5000, defaultFxRate: 4.8, defaultTaxRatePct: 0 },
    AU: { key: "AU", label: "澳洲", currencyCode: "AUD", currencySymbol: "A$", lowPriceRule: "售价 < AUD 13 走低价列", dimensionalDivisor: 4000, defaultFxRate: 4.5, defaultTaxRatePct: 0 }
  };

  function tupleToDims(d) { return { lengthCm: d[0], widthCm: d[1], heightCm: d[2] }; }
  function tier(sizeName, tierName, dims, maxWeightKg, weightMode, ukFee, euFee) {
    return { sizeName: sizeName, tierName: tierName, maxDims: tupleToDims(dims), maxWeightKg: maxWeightKg, weightMode: weightMode, fee: { UK: ukFee, EU: euFee } };
  }
  function simpleTier(sizeName, tierName, dims, maxWeightKg, weightMode, standardFee, lowFee) {
    return { sizeName: sizeName, tierName: tierName, maxDims: tupleToDims(dims), maxWeightKg: maxWeightKg, weightMode: weightMode, standardFee: standardFee, lowFee: lowFee };
  }

  var EUROPE_LOW_TIERS = [
    tier("轻小信封", "≤20g", [33, 23, 2.5], 0.02, "actual", 1.46, 1.61),
    tier("轻小信封", "≤40g", [33, 23, 2.5], 0.04, "actual", 1.5, 1.64),
    tier("轻小信封", "≤60g", [33, 23, 2.5], 0.06, "actual", 1.52, 1.66),
    tier("轻小信封", "≤80g", [33, 23, 2.5], 0.08, "actual", 1.67, 1.8),
    tier("轻小信封", "≤100g", [33, 23, 2.5], 0.1, "actual", 1.7, 1.83),
    tier("标准信封", "≤210g", [33, 23, 2.5], 0.21, "actual", 1.73, 1.86),
    tier("标准信封", "≤460g", [33, 23, 2.5], 0.46, "actual", 1.87, 2.02),
    tier("大号信封", "≤960g", [33, 23, 4], 0.96, "actual", 2.42, 2.39),
    tier("超大号信封", "≤960g", [33, 23, 6], 0.96, "actual", 2.65, 2.78),
    tier("小包裹", "≤150g", [35, 25, 12], 0.15, "chargeable", 2.67, 2.78),
    tier("小包裹", "≤400g", [35, 25, 12], 0.4, "chargeable", 2.7, 2.99)
  ];

  var EUROPE_STANDARD_TIERS = [
    tier("轻小信封", "≤20g", [33, 23, 2.5], 0.02, "actual", 1.83, 2.07),
    tier("轻小信封", "≤40g", [33, 23, 2.5], 0.04, "actual", 1.87, 2.11),
    tier("轻小信封", "≤60g", [33, 23, 2.5], 0.06, "actual", 1.89, 2.13),
    tier("轻小信封", "≤80g", [33, 23, 2.5], 0.08, "actual", 2.07, 2.26),
    tier("轻小信封", "≤100g", [33, 23, 2.5], 0.1, "actual", 2.08, 2.28),
    tier("标准信封", "≤210g", [33, 23, 2.5], 0.21, "actual", 2.1, 2.31),
    tier("标准信封", "≤460g", [33, 23, 2.5], 0.46, "actual", 2.16, 2.42),
    tier("大号信封", "≤960g", [33, 23, 4], 0.96, "actual", 2.72, 2.78),
    tier("超大号信封", "≤960g", [33, 23, 6], 0.96, "actual", 2.94, 3.16),
    tier("小包裹", "≤150g", [35, 25, 12], 0.15, "chargeable", 2.91, 3.12),
    tier("小包裹", "≤400g", [35, 25, 12], 0.4, "chargeable", 3, 3.13),
    tier("小包裹", "≤900g", [35, 25, 12], 0.9, "chargeable", 3.04, 3.14),
    tier("小包裹", "≤1.4kg", [35, 25, 12], 1.4, "chargeable", 3.05, 3.15),
    tier("小包裹", "≤1.9kg", [35, 25, 12], 1.9, "chargeable", 3.25, 3.17),
    tier("小包裹", "≤3.9kg", [35, 25, 12], 3.9, "chargeable", 3.27, 4.28),
    tier("标准包裹", "≤150g", [45, 34, 26], 0.15, "chargeable", 2.94, 3.13),
    tier("标准包裹", "≤400g", [45, 34, 26], 0.4, "chargeable", 3.01, 3.16),
    tier("标准包裹", "≤900g", [45, 34, 26], 0.9, "chargeable", 3.06, 3.18),
    tier("标准包裹", "≤1.4kg", [45, 34, 26], 1.4, "chargeable", 3.26, 3.67),
    tier("标准包裹", "≤1.9kg", [45, 34, 26], 1.9, "chargeable", 3.48, 3.69),
    tier("标准包裹", "≤2.9kg", [45, 34, 26], 2.9, "chargeable", 3.49, 4.29),
    tier("标准包裹", "≤3.9kg", [45, 34, 26], 3.9, "chargeable", 3.54, 4.83),
    tier("标准包裹", "≤5.9kg", [45, 34, 26], 5.9, "chargeable", 3.56, 4.96),
    tier("标准包裹", "≤8.9kg", [45, 34, 26], 8.9, "chargeable", 3.57, 5.77),
    tier("标准包裹", "≤11.9kg", [45, 34, 26], 11.9, "chargeable", 3.58, 6.39)
  ];

  var CANADA_ENVELOPE_TIERS = [
    simpleTier("信封", "≤100g", [33, 23, 2.5], 0.1, "chargeable", 4.46),
    simpleTier("信封", "≤200g", [33, 23, 2.5], 0.2, "chargeable", 4.71),
    simpleTier("信封", "≤300g", [33, 23, 2.5], 0.3, "chargeable", 5.01),
    simpleTier("信封", "≤400g", [33, 23, 2.5], 0.4, "chargeable", 5.28),
    simpleTier("信封", "≤500g", [33, 23, 2.5], 0.5, "chargeable", 5.62)
  ];

  var CANADA_STANDARD_TIERS = [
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

  var AUSTRALIA_TIERS = [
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

  function sanitizeNumber(v, fallback) { fallback = fallback || 0; return Number.isFinite(v) ? v : fallback; }
  function round(v, digits) { if (digits === undefined) digits = 4; var f = Math.pow(10, digits); return Math.round((v + Number.EPSILON) * f) / f; }
  function roundMoney(v) { return round(v, 2); }
  function sortedDims(d) { return [d.lengthCm, d.widthCm, d.heightCm].sort(function (a, b) { return b - a; }); }
  function fitsDimensions(actual, max) {
    var a = sortedDims(actual), m = sortedDims(max);
    return a.every(function (v, i) { return v <= m[i]; });
  }
  function billableWeightFor(mode, actual, chargeable) { return mode === "chargeable" ? chargeable : actual; }
  function pickTier(tiers, dims, actualW, chargeableW) {
    for (var i = 0; i < tiers.length; i++) {
      var row = tiers[i];
      var bw = row.weightMode === "chargeable" ? chargeableW : actualW;
      if (fitsDimensions(dims, row.maxDims) && bw <= row.maxWeightKg) return row;
    }
    return null;
  }

  function calculateVolumeWeight(market, dims) {
    var c = MARKET_CONFIGS[market];
    var vw = (sanitizeNumber(dims.lengthCm) * sanitizeNumber(dims.widthCm) * sanitizeNumber(dims.heightCm)) / c.dimensionalDivisor;
    return round(Math.max(0, vw));
  }
  function calculateChargeableWeight(market, dims, actualW) {
    return round(Math.max(sanitizeNumber(actualW), calculateVolumeWeight(market, dims)));
  }

  function calcEuropeFba(market, priceLocal, dims, actualW, chargeableW) {
    var c = MARKET_CONFIGS[market];
    var program = priceLocal < 9.99 ? "low-price" : "standard";
    var preferred = program === "low-price" ? EUROPE_LOW_TIERS : EUROPE_STANDARD_TIERS;
    var matched = pickTier(preferred, dims, actualW, chargeableW);
    var note;
    if (!matched && program === "low-price") {
      matched = pickTier(EUROPE_STANDARD_TIERS, dims, actualW, chargeableW);
      note = "超出低价内置档位，暂按标准 FBA 档位估算，可用尾程覆盖校正。";
    }
    if (!matched) { matched = EUROPE_STANDARD_TIERS[EUROPE_STANDARD_TIERS.length - 1]; note = "超出内置欧洲标准包裹档位，结果仅作占位估算，请填写尾程覆盖。"; }
    return { market: market, feeLocal: matched.fee[market], currencyCode: c.currencyCode, program: program, sizeName: matched.sizeName, tierName: matched.tierName, chargeableWeightKg: chargeableW, billableWeightKg: billableWeightFor(matched.weightMode, actualW, chargeableW), weightMode: matched.weightMode, note: note };
  }

  function calcCanadaFba(priceLocal, dims, actualW, chargeableW) {
    var c = MARKET_CONFIGS.CA;
    var program = priceLocal < 14 ? "low-price" : "standard";
    var discount = program === "low-price" ? 0.8 : 0;
    var matched = pickTier(CANADA_ENVELOPE_TIERS, dims, actualW, chargeableW) || pickTier(CANADA_STANDARD_TIERS, dims, actualW, chargeableW);
    var standardFee = matched ? matched.standardFee : 0;
    var note;
    if (!matched) {
      matched = simpleTier("标准件", "1.5kg+ 续重估算", [45, 34, 26], 9, "chargeable", 10.32);
      if (fitsDimensions(dims, matched.maxDims) && chargeableW <= 9) {
        var extra = Math.max(0, Math.ceil((chargeableW - 1.5) / 0.1));
        standardFee = roundMoney(10.32 + extra * 0.09);
        note = "加拿大 1.5kg+ 按每 100g 续重估算。";
      } else { standardFee = 10.32; note = "超出内置加拿大标准件档位，结果仅作占位估算，请填写尾程覆盖。"; }
    }
    return { market: "CA", feeLocal: roundMoney(Math.max(0, standardFee - discount)), currencyCode: c.currencyCode, program: program, sizeName: matched.sizeName, tierName: matched.tierName, chargeableWeightKg: chargeableW, billableWeightKg: billableWeightFor(matched.weightMode, actualW, chargeableW), weightMode: matched.weightMode, note: note };
  }

  function calcAustraliaFba(priceLocal, dims, actualW, chargeableW) {
    var c = MARKET_CONFIGS.AU;
    var program = priceLocal < 13 ? "low-price" : "standard";
    var matched = pickTier(AUSTRALIA_TIERS, dims, actualW, chargeableW);
    var note;
    if (!matched) { matched = AUSTRALIA_TIERS[AUSTRALIA_TIERS.length - 1]; note = "超出内置澳洲包裹档位，结果仅作占位估算，请填写尾程覆盖。"; }
    var fee = program === "low-price" && matched.lowFee !== undefined ? matched.lowFee : matched.standardFee;
    return { market: "AU", feeLocal: fee, currencyCode: c.currencyCode, program: program, sizeName: matched.sizeName, tierName: matched.tierName, chargeableWeightKg: chargeableW, billableWeightKg: billableWeightFor(matched.weightMode, actualW, chargeableW), weightMode: matched.weightMode, note: note };
  }

  function calcFba(market, priceLocal, dims, actualW) {
    var chargeableW = calculateChargeableWeight(market, dims, actualW);
    if (market === "UK" || market === "EU") return calcEuropeFba(market, priceLocal, dims, actualW, chargeableW);
    if (market === "CA") return calcCanadaFba(priceLocal, dims, actualW, chargeableW);
    return calcAustraliaFba(priceLocal, dims, actualW, chargeableW);
  }

  // input: {market, priceLocal, purchaseCostRmb, lengthCm,widthCm,heightCm, weightKg, fxRate,
  //         commissionRatePct, taxRatePct, purchaseLogisticsRmb, packingFeeRmb,
  //         firstLegRateRmbPerKg, firstLegFactor, fbaOverrideLocal}
  function calculateProfit(input) {
    var market = input.market;
    var c = MARKET_CONFIGS[market];
    var dims = { lengthCm: sanitizeNumber(input.lengthCm), widthCm: sanitizeNumber(input.widthCm), heightCm: sanitizeNumber(input.heightCm) };
    var priceLocal = sanitizeNumber(input.priceLocal);
    var fxRate = sanitizeNumber(input.fxRate);
    var actualW = sanitizeNumber(input.weightKg);
    var autoFba = calcFba(market, priceLocal, dims, actualW);
    var hasManual = input.fbaOverrideLocal !== null && input.fbaOverrideLocal !== undefined && Number.isFinite(input.fbaOverrideLocal) && input.fbaOverrideLocal >= 0;
    var fbaFeeLocal = hasManual ? input.fbaOverrideLocal : autoFba.feeLocal;
    var commissionLocal = priceLocal * (sanitizeNumber(input.commissionRatePct) / 100);
    var taxLocal = priceLocal * (sanitizeNumber(input.taxRatePct) / 100);
    var netLocal = priceLocal - fbaFeeLocal - commissionLocal - taxLocal;
    var volumeW = calculateVolumeWeight(market, dims);
    var chargeableW = calculateChargeableWeight(market, dims, actualW);
    var firstLegRmb = chargeableW * sanitizeNumber(input.firstLegFactor, 1) * sanitizeNumber(input.firstLegRateRmbPerKg);
    var totalCostRmb = sanitizeNumber(input.purchaseCostRmb) + sanitizeNumber(input.purchaseLogisticsRmb) + sanitizeNumber(input.packingFeeRmb) + firstLegRmb;
    var profitRmb = netLocal * fxRate - totalCostRmb;
    var profitLocal = fxRate > 0 ? profitRmb / fxRate : 0;
    var grossMarginPct = priceLocal > 0 ? (profitLocal / priceLocal) * 100 : 0;
    var roiPct = totalCostRmb > 0 ? (profitRmb / totalCostRmb) * 100 : 0;
    return {
      market: market, currencyCode: c.currencyCode, currencySymbol: c.currencySymbol,
      priceLocal: priceLocal, fbaFeeLocal: fbaFeeLocal, fbaSource: hasManual ? "manual" : "automatic",
      commissionLocal: commissionLocal, taxLocal: taxLocal, netAfterPlatformLocal: netLocal,
      chargeableWeightKg: chargeableW, volumeWeightKg: volumeW, firstLegRmb: firstLegRmb,
      totalCostRmb: totalCostRmb, profitRmb: profitRmb, profitLocal: profitLocal,
      grossMarginPct: grossMarginPct, roiPct: roiPct, fba: autoFba
    };
  }

  window.ProfitCalc = {
    MARKET_CONFIGS: MARKET_CONFIGS,
    calcFba: calcFba,
    calculateProfit: calculateProfit,
    calculateVolumeWeight: calculateVolumeWeight,
    calculateChargeableWeight: calculateChargeableWeight
  };
})();

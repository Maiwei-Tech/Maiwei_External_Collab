<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { useUserStoreHook } from "@/store/modules/user";
import {
  MARKET_CONFIGS,
  calculateVolumeWeight,
  calculateProfit,
  type FbaProgram,
  type MarketKey
} from "./calculator";
import {
  applyMarketDefaults,
  createDefaultCalculatorForm,
  createInitialOrigins,
  getDraftStorageKey,
  getMissingRequiredFields,
  markFieldManual,
  parseDraft,
  serializeDraft,
  toCalculatorInput,
  type FormOrigins,
  type ProfitCalculatorForm,
  type TrackedField
} from "./calculatorForm";
import FbaSourcePanel from "./components/FbaSourcePanel.vue";
import OriginFormItem from "./components/OriginFormItem.vue";

defineOptions({ name: "ProfitCalculator" });

const marketKeys: MarketKey[] = ["UK", "EU", "FR", "CA", "AU"];
const userStore = useUserStoreHook();
const storageKey = computed(() => getDraftStorageKey(userStore.username));

function readStoredDraft(key: string) {
  try {
    return parseDraft(localStorage.getItem(key));
  } catch {
    return null;
  }
}

const storedDraft = readStoredDraft(storageKey.value);
const form = reactive<ProfitCalculatorForm>(
  storedDraft?.form ?? createDefaultCalculatorForm()
);
const origins = reactive<FormOrigins>(
  storedDraft?.origins ?? createInitialOrigins()
);
let skipNextDraftSave = false;

watch(
  storageKey,
  key => {
    const draft = readStoredDraft(key);
    Object.assign(form, draft?.form ?? createDefaultCalculatorForm());
    Object.assign(origins, draft?.origins ?? createInitialOrigins());
  },
  { flush: "sync" }
);

watch(
  [form, origins],
  () => {
    if (skipNextDraftSave) {
      skipNextDraftSave = false;
      return;
    }
    try {
      localStorage.setItem(storageKey.value, serializeDraft(form, origins));
    } catch {
      // 浏览器禁用本地存储时，计算功能仍应可用。
    }
  },
  { deep: true }
);

const selectedConfig = computed(() => MARKET_CONFIGS[form.market]);
const missingRequiredFields = computed(() => getMissingRequiredFields(form));
const completeInput = computed(() => toCalculatorInput(form));
const result = computed(() =>
  completeInput.value ? calculateProfit(completeInput.value) : null
);
const isManual = computed(() => result.value?.fbaSource === "manual");
const isEurope = computed(() => ["UK", "EU", "FR"].includes(form.market));
const previewVolumeWeight = computed(() => {
  const { lengthCm, widthCm, heightCm, dimensionalDivisor } = form;
  if (
    lengthCm === null ||
    widthCm === null ||
    heightCm === null ||
    !Number.isFinite(dimensionalDivisor)
  ) {
    return null;
  }
  return calculateVolumeWeight(
    form.market,
    { lengthCm, widthCm, heightCm },
    dimensionalDivisor
  );
});
const previewChargeableWeight = computed(() => {
  if (form.weightKg === null || previewVolumeWeight.value === null) return null;
  return Math.max(form.weightKg, previewVolumeWeight.value);
});
const actualWeightIsChargeable = computed(
  () =>
    form.weightKg !== null &&
    previewVolumeWeight.value !== null &&
    form.weightKg >= previewVolumeWeight.value
);
const volumeWeightIsChargeable = computed(
  () =>
    form.weightKg !== null &&
    previewVolumeWeight.value !== null &&
    previewVolumeWeight.value >= form.weightKg
);

// 国内成本默认展开，仍允许用户在矮窗口主动收起。
const showAdvanced = ref(true);

// "GBP £" 形式的币种标签,挂在涉及本币的字段/列上
const curTag = computed(
  () =>
    `${selectedConfig.value.currencyCode} ${selectedConfig.value.currencySymbol}`
);

const marketOptions = computed(() =>
  marketKeys.map(key => ({
    key,
    label: MARKET_CONFIGS[key].label,
    symbol: MARKET_CONFIGS[key].currencySymbol
  }))
);

const breakdownRows = computed(() => {
  const d = result.value;
  if (!d) return [];
  const rows = [
    {
      label: "销售额",
      local: d.priceLocal,
      rmb: d.grossRevenueRmb,
      tone: "positive"
    },
    {
      label: "尾程配送费（FBA）",
      local: -d.fbaFeeLocal,
      rmb: -d.fbaFeeRmb,
      tone: "cost"
    },
    {
      label: "平台佣金",
      local: -d.commissionLocal,
      rmb: -d.commissionRmb,
      tone: "cost"
    },
    { label: "税费", local: -d.taxLocal, rmb: -d.taxRmb, tone: "cost" },
    {
      label: "采购成本",
      local: null,
      rmb: -form.purchaseCostRmb,
      tone: "cost"
    },
    {
      label: "采购物流费",
      local: null,
      rmb: -form.purchaseLogisticsRmb,
      tone: "cost"
    },
    { label: "打包费", local: null, rmb: -form.packingFeeRmb, tone: "cost" },
    { label: "头程费用", local: null, rmb: -d.firstLegRmb, tone: "cost" }
  ];
  if (form.market === "AU") {
    rows.splice(2, 0, {
      label: "配送费税费",
      local: -d.deliveryFeeTaxLocal,
      rmb: -d.deliveryFeeTaxRmb,
      tone: "cost"
    });
  }
  return rows;
});

function selectMarket(market: MarketKey) {
  if (market === form.market) return;
  const next = applyMarketDefaults(form, origins, market);
  Object.assign(form, next.form);
  Object.assign(origins, next.origins);
}

function markManual(field: TrackedField) {
  Object.assign(origins, markFieldManual(origins, field));
}

function resetDraft() {
  try {
    localStorage.removeItem(storageKey.value);
  } catch {
    // 本地存储不可用时仍继续恢复页面默认值。
  }
  skipNextDraftSave = true;
  Object.assign(form, createDefaultCalculatorForm());
  Object.assign(origins, createInitialOrigins());
  ElMessage.success("已恢复默认值");
}

function resetFbaOverride() {
  form.fbaOverrideLocal = null;
}

function fmt(value: number, digits = 2): string {
  return new Intl.NumberFormat("zh-CN", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits
  }).format(value);
}

function formatNumber(value: number | null | undefined, digits = 2): string {
  return Number.isFinite(value) ? fmt(value, digits) : "—";
}

function formatRmb(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return "—";
  return `${value < 0 ? "-¥" : "¥"}${fmt(Math.abs(value), digits)}`;
}

function formatLocal(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return "—";
  const sym = selectedConfig.value.currencySymbol;
  return `${value < 0 ? `-${sym}` : sym}${fmt(Math.abs(value), digits)}`;
}

function formatPercent(value: number): string {
  return Number.isFinite(value) ? `${fmt(value, 1)}%` : "—";
}

function programLabel(program: FbaProgram): string {
  return program === "low-price" ? "低价档" : "标准档";
}

function metricTone(value: number): string {
  if (!Number.isFinite(value)) return "neutral";
  if (value > 0) return "good";
  if (value < 0) return "bad";
  return "neutral";
}

function buildCopyText(): string {
  const d = result.value;
  if (!d) return "";
  const c = selectedConfig.value;
  const fbaLine = isManual.value
    ? `尾程配送费（FBA）: ${formatLocal(d.fbaFeeLocal)} (手动)`
    : `尾程配送费（FBA）: ${formatLocal(d.fbaFeeLocal)} (${programLabel(d.fba.effectiveProgram)} / ${d.fba.sizeName} ${d.fba.tierName})`;
  return [
    `市场: ${c.label} (${form.market}) · 结算 ${c.currencyName} ${c.currencyCode}`,
    `售价: ${formatLocal(d.priceLocal)}`,
    fbaLine,
    ...(form.market === "AU"
      ? [`配送费税费: ${formatLocal(d.deliveryFeeTaxLocal)}`]
      : []),
    `计费重: ${formatNumber(d.chargeableWeightKg, 3)} kg`,
    `头程: ${formatRmb(d.firstLegRmb)}`,
    `总成本: ${formatRmb(d.totalCostRmb)}`,
    `利润: ${formatRmb(d.profitRmb)} / ${formatLocal(d.profitLocal)}`,
    `毛利率: ${formatPercent(d.grossMarginPct)}`,
    `ROI: ${formatPercent(d.roiPct)}`,
    `汇率: 1 ${c.currencyCode} = ${formatNumber(form.fxRate, 3)} CNY`
  ].join("\n");
}

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fallback below
  }
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "true");
  textarea.style.position = "fixed";
  textarea.style.left = "-9999px";
  document.body.appendChild(textarea);
  textarea.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } finally {
    document.body.removeChild(textarea);
  }
  return ok;
}

async function copyResult() {
  if (!result.value) return;
  const ok = await copyText(buildCopyText());
  if (ok) ElMessage.success("结果已复制");
  else ElMessage.error("复制失败");
}
</script>

<template>
  <div class="pc-page">
    <!-- toolbar -->
    <div class="pc-toolbar">
      <h2 class="pc-title">毛利计算器</h2>
      <div class="pc-market" role="tablist" aria-label="销售市场">
        <button
          v-for="item in marketOptions"
          :key="item.key"
          type="button"
          class="pc-market-btn"
          :class="{ active: form.market === item.key }"
          @click="selectMarket(item.key)"
        >
          <span class="code">{{ item.key }}</span>
          <span class="name">{{ item.label }} {{ item.symbol }}</span>
        </button>
      </div>
      <div class="pc-cur" :title="`本币结算:${selectedConfig.currencyName}`">
        <span class="cur-local"
          >{{ selectedConfig.currencyName }} ·
          {{ selectedConfig.currencyCode }}
          {{ selectedConfig.currencySymbol }}</span
        >
        <span class="cur-arrow">→</span>
        <span class="cur-rmb">人民币 CNY ¥</span>
      </div>
      <div class="pc-toolbar-right">
        <button class="pc-defaults" type="button" @click="resetDraft">
          <IconifyIconOffline icon="ph/arrow-counter-clockwise" />
          恢复默认
        </button>
        <span
          class="pc-source"
          :class="{ manual: isManual, incomplete: !result }"
        >
          {{ !result ? "待填写" : isManual ? "手动尾程费" : "自动尾程费" }}
        </span>
        <button
          class="pc-copy"
          type="button"
          title="复制结果"
          :disabled="!result"
          @click="copyResult"
        >
          <IconifyIconOffline icon="ph/copy" />
        </button>
      </div>
    </div>

    <div class="pc-body">
      <!-- 1 · 输入 -->
      <aside class="col col-inputs">
        <el-form class="pc-form" label-position="top">
          <div class="origin-legend" aria-label="数值来源说明">
            <span class="system"
              ><IconifyIconOffline icon="ph/sparkle" />系统预填</span
            >
            <span
              ><IconifyIconOffline icon="ph/pencil-simple-line" />人工填写</span
            >
          </div>
          <div class="grp">
            <div class="grp-head">
              售价与费率 <span class="grp-cur">{{ curTag }}</span>
            </div>
            <div class="grid">
              <OriginFormItem
                label="售价"
                :unit="curTag"
                :origin="origins.priceLocal"
              >
                <el-input-number
                  v-model="form.priceLocal"
                  class="w-full"
                  :min="0"
                  :step="0.1"
                  :precision="2"
                  :value-on-clear="null"
                  placeholder="请填写"
                  controls-position="right"
                  @change="markManual('priceLocal')"
                />
              </OriginFormItem>
              <OriginFormItem
                label="汇率"
                :unit="`${selectedConfig.currencyCode}→¥`"
                :origin="origins.fxRate"
              >
                <el-input-number
                  v-model="form.fxRate"
                  class="w-full"
                  :min="0"
                  :step="0.1"
                  :precision="3"
                  controls-position="right"
                  @change="markManual('fxRate')"
                />
              </OriginFormItem>
              <OriginFormItem
                label="佣金"
                unit="%"
                :origin="origins.commissionRatePct"
              >
                <el-input-number
                  v-model="form.commissionRatePct"
                  class="w-full"
                  :min="0"
                  :max="100"
                  :step="0.5"
                  :precision="2"
                  controls-position="right"
                  @change="markManual('commissionRatePct')"
                />
              </OriginFormItem>
              <OriginFormItem
                label="税费"
                unit="%"
                :origin="origins.taxRatePct"
                hint="UK/EU 售价为含税价,此处为按售价折算的有效税率(20% VAT ≈ 17%),请勿填名义 20。"
              >
                <el-input-number
                  v-model="form.taxRatePct"
                  class="w-full"
                  :min="0"
                  :max="100"
                  :step="0.5"
                  :precision="2"
                  controls-position="right"
                  @change="markManual('taxRatePct')"
                />
              </OriginFormItem>
            </div>
            <label
              v-if="isEurope"
              class="cat-toggle"
              title="特定低价类目:美容 / 健康个护 / 办公 / 食品 / 图书 / 厨房 / 商业工业科学 / 设备配件"
            >
              <el-checkbox v-model="form.isLowPriceSpecificCategory"
                >特定低价类目</el-checkbox
              >
              <span class="cat-hint">{{ selectedConfig.lowPriceRule }}</span>
            </label>
          </div>

          <div class="grp">
            <div class="grp-head">
              商品规格 <span class="grp-cur">尺寸定档</span>
            </div>
            <div class="grid">
              <OriginFormItem label="实重" unit="kg" :origin="origins.weightKg">
                <el-input-number
                  v-model="form.weightKg"
                  class="w-full"
                  :min="0"
                  :step="0.01"
                  :precision="3"
                  :value-on-clear="null"
                  placeholder="请填写"
                  controls-position="right"
                  @change="markManual('weightKg')"
                />
              </OriginFormItem>
              <OriginFormItem label="长" unit="cm" :origin="origins.lengthCm">
                <el-input-number
                  v-model="form.lengthCm"
                  class="w-full"
                  :min="0"
                  :step="1"
                  :precision="1"
                  :value-on-clear="null"
                  placeholder="请填写"
                  controls-position="right"
                  @change="markManual('lengthCm')"
                />
              </OriginFormItem>
              <OriginFormItem label="宽" unit="cm" :origin="origins.widthCm">
                <el-input-number
                  v-model="form.widthCm"
                  class="w-full"
                  :min="0"
                  :step="1"
                  :precision="1"
                  :value-on-clear="null"
                  placeholder="请填写"
                  controls-position="right"
                  @change="markManual('widthCm')"
                />
              </OriginFormItem>
              <OriginFormItem label="高" unit="cm" :origin="origins.heightCm">
                <el-input-number
                  v-model="form.heightCm"
                  class="w-full"
                  :min="0"
                  :step="1"
                  :precision="1"
                  :value-on-clear="null"
                  placeholder="请填写"
                  controls-position="right"
                  @change="markManual('heightCm')"
                />
              </OriginFormItem>
              <OriginFormItem
                label="体积重系数"
                :origin="origins.dimensionalDivisor"
              >
                <el-input-number
                  v-model="form.dimensionalDivisor"
                  class="w-full"
                  :min="1"
                  :step="500"
                  :precision="0"
                  controls-position="right"
                  @change="markManual('dimensionalDivisor')"
                />
              </OriginFormItem>
            </div>
            <div class="weight-compare" aria-live="polite">
              <div
                class="weight-item"
                :class="{ 'is-chargeable': actualWeightIsChargeable }"
              >
                <span>实重</span>
                <strong>{{ formatNumber(form.weightKg, 3) }} kg</strong>
              </div>
              <div
                class="weight-item"
                :class="{ 'is-chargeable': volumeWeightIsChargeable }"
              >
                <span>体积重</span>
                <strong>{{ formatNumber(previewVolumeWeight, 3) }} kg</strong>
              </div>
              <div class="weight-item weight-result">
                <span>计费重</span>
                <strong
                  >{{ formatNumber(previewChargeableWeight, 3) }} kg</strong
                >
              </div>
            </div>
          </div>

          <div class="grp">
            <div class="grp-head">
              <span>国内成本 <span class="grp-cur">RMB ¥</span></span>
              <button
                type="button"
                class="adv-toggle"
                :aria-label="showAdvanced ? '收起国内费用' : '展开国内费用'"
                @click="showAdvanced = !showAdvanced"
              >
                {{ showAdvanced ? "收起" : "展开" }}
                <IconifyIconOffline
                  :icon="showAdvanced ? 'ph:caret-up' : 'ph:caret-down'"
                />
              </button>
            </div>
            <div class="grid">
              <OriginFormItem
                label="采购成本"
                :origin="origins.purchaseCostRmb"
              >
                <el-input-number
                  v-model="form.purchaseCostRmb"
                  class="w-full"
                  :min="0"
                  :step="1"
                  :precision="2"
                  :value-on-clear="null"
                  placeholder="请填写"
                  controls-position="right"
                  @change="markManual('purchaseCostRmb')"
                />
              </OriginFormItem>
              <OriginFormItem
                v-show="showAdvanced"
                label="采购物流费"
                :origin="origins.purchaseLogisticsRmb"
              >
                <el-input-number
                  v-model="form.purchaseLogisticsRmb"
                  class="w-full"
                  :min="0"
                  :step="0.5"
                  :precision="2"
                  :value-on-clear="null"
                  placeholder="请填写（可填 0）"
                  controls-position="right"
                  @change="markManual('purchaseLogisticsRmb')"
                />
              </OriginFormItem>
              <OriginFormItem
                v-show="showAdvanced"
                label="打包费"
                :origin="origins.packingFeeRmb"
              >
                <el-input-number
                  v-model="form.packingFeeRmb"
                  class="w-full"
                  :min="0"
                  :step="0.5"
                  :precision="2"
                  controls-position="right"
                  @change="markManual('packingFeeRmb')"
                />
              </OriginFormItem>
              <OriginFormItem
                v-show="showAdvanced"
                label="头程费用"
                unit="RMB/kg"
                :origin="origins.firstLegRateRmbPerKg"
              >
                <el-input-number
                  v-model="form.firstLegRateRmbPerKg"
                  class="w-full"
                  :min="0"
                  :step="1"
                  :precision="2"
                  controls-position="right"
                  @change="markManual('firstLegRateRmbPerKg')"
                />
              </OriginFormItem>
              <OriginFormItem
                v-show="showAdvanced"
                label="头程系数"
                :origin="origins.firstLegFactor"
              >
                <el-input-number
                  v-model="form.firstLegFactor"
                  class="w-full"
                  :min="0"
                  :step="0.05"
                  :precision="3"
                  controls-position="right"
                  @change="markManual('firstLegFactor')"
                />
              </OriginFormItem>
            </div>

            <p v-show="!showAdvanced" class="adv-hint">
              已计入头程
              {{
                result ? formatRmb(result.firstLegRmb) : "待计算"
              }}、采购物流费和打包费。
            </p>

            <div v-show="showAdvanced" class="adv-extra">
              <div class="grp-sub">
                尾程配送费（FBA，手动可选）
                <span class="grp-cur">{{ curTag }}</span>
              </div>
              <div class="override">
                <el-input-number
                  v-model="form.fbaOverrideLocal"
                  class="w-full"
                  :min="0"
                  :step="0.1"
                  :precision="2"
                  :value-on-clear="null"
                  placeholder="留空则按费率表自动计算"
                  controls-position="right"
                />
                <button
                  class="pc-reset"
                  type="button"
                  title="恢复自动配送费"
                  @click="resetFbaOverride"
                >
                  <IconifyIconOffline icon="ph/arrow-counter-clockwise" />
                </button>
              </div>
              <p class="override-hint" :class="{ manual: isManual }">
                {{ isManual ? "当前使用手动费用" : "留空则按费率表自动计算" }}
              </p>
            </div>
          </div>
        </el-form>
      </aside>

      <!-- 2 · 测算结果 -->
      <main class="col col-results">
        <template v-if="result">
          <div class="pc-hero" :class="metricTone(result.profitRmb)">
            <span class="hero-label">利润 · 人民币 CNY ¥</span>
            <strong class="hero-value">{{
              formatRmb(result.profitRmb)
            }}</strong>
            <span class="hero-sub">
              本币利润 {{ formatLocal(result.profitLocal) }}
              <em>{{ selectedConfig.currencyCode }}</em>
            </span>
          </div>

          <section class="pc-tail-fee" :class="{ manual: isManual }">
            <div class="tail-head">
              <span>尾程配送费（FBA）</span>
              <em>{{ isManual ? "人工填写" : "自动匹配" }}</em>
            </div>
            <div class="tail-main">
              <strong>{{ formatLocal(result.fbaFeeLocal) }}</strong>
              <span>{{ formatRmb(result.fbaFeeRmb) }}</span>
            </div>
            <div class="tail-meta">
              <span v-if="!isManual">
                {{ programLabel(result.fba.effectiveProgram) }} ·
                {{ result.fba.sizeName }}
                {{ result.fba.tierName }}
              </span>
              <span v-else>已停用自动费率表</span>
              <span v-if="!isManual"
                >FBA计费重
                {{ formatNumber(result.fba.billableWeightKg, 3) }} kg</span
              >
            </div>
            <div v-if="form.market === 'AU'" class="tail-tax">
              <span>配送费税费（尾程 × 10%）</span>
              <strong>{{ formatLocal(result.deliveryFeeTaxLocal) }}</strong>
              <em>{{ formatRmb(result.deliveryFeeTaxRmb) }}</em>
            </div>
          </section>

          <div class="pc-metrics">
            <div class="metric" :class="metricTone(result.grossMarginPct)">
              <span>毛利率</span>
              <strong>{{ formatPercent(result.grossMarginPct) }}</strong>
              <small>利润 / 售价</small>
            </div>
            <div class="metric" :class="metricTone(result.roiPct)">
              <span>ROI</span>
              <strong>{{ formatPercent(result.roiPct) }}</strong>
              <small>利润 / 成本</small>
            </div>
            <div class="metric metric-total">
              <span>总成本 · CNY ¥</span>
              <strong>{{ formatRmb(result.totalCostRmb) }}</strong>
              <small>含头程 {{ formatRmb(result.firstLegRmb) }}</small>
            </div>
          </div>

          <p v-if="!isManual && result.fba.note" class="pc-note">
            {{ result.fba.note }}
          </p>

          <div class="pc-breakdown">
            <div class="bd-head">
              <span>费用拆解</span>
              <span class="bd-unit">本币 {{ curTag }} / RMB ¥</span>
            </div>
            <div class="bd-list">
              <div
                v-for="row in breakdownRows"
                :key="row.label"
                class="bd-row"
                :class="row.tone"
              >
                <span class="bd-label">{{ row.label }}</span>
                <span class="bd-local">{{
                  row.local === null ? "—" : formatLocal(row.local)
                }}</span>
                <strong class="bd-rmb">{{ formatRmb(row.rmb) }}</strong>
              </div>
              <div class="bd-row total">
                <span class="bd-label">最终利润</span>
                <span class="bd-local">{{
                  formatLocal(result.profitLocal)
                }}</span>
                <strong class="bd-rmb">{{
                  formatRmb(result.profitRmb)
                }}</strong>
              </div>
            </div>
          </div>
        </template>

        <div v-else class="pc-incomplete">
          <IconifyIconOffline icon="ph/calculator" />
          <strong>填写商品数据后计算</strong>
          <p>还需填写：{{ missingRequiredFields.join("、") }}</p>
          <span>采购物流费即使为 0，也请明确填入 0。</span>
        </div>
      </main>

      <!-- 3 · 计费依据 -->
      <section class="col col-evidence">
        <FbaSourcePanel v-if="result" :result="result" />
        <div v-else class="evidence-empty">
          <span>计费依据</span>
          <strong>等待完整商品数据</strong>
          <p>
            填完售价、成本、物流、重量和尺寸后，会显示尾程档位与计费重依据。
          </p>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped lang="scss">
.pc-page {
  display: flex;
  flex-direction: column;
  max-height: calc(100svh - 98px);
  min-height: 440px;
}

/* ---------- toolbar ---------- */
.pc-toolbar {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  gap: 10px 14px;
  align-items: center;
  padding-bottom: 10px;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--line);
}

.pc-title {
  margin: 0;
  color: var(--ink-strong);
  font-size: var(--text-md);
  font-weight: 700;
}

.pc-market {
  display: inline-flex;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.pc-market-btn {
  display: inline-flex;
  gap: 6px;
  align-items: baseline;
  min-height: 32px;
  padding: 5px 11px;
  color: var(--ink-body);
  cursor: pointer;
  background: var(--surface-panel);
  border: 0;
  border-right: 1px solid var(--line);

  &:last-child {
    border-right: 0;
  }

  .code {
    font-family: var(--font-mono);
    font-size: var(--text-xs);
    font-weight: 700;
  }

  .name {
    font-size: var(--text-sm);
  }

  &:hover {
    background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
  }

  &.active {
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 9%, var(--surface-panel));
    box-shadow: inset 0 -2px 0 var(--brand-600);
  }
}

.pc-cur {
  display: inline-flex;
  gap: 8px;
  align-items: center;
  padding: 5px 11px;
  font-size: var(--text-sm);
  background: var(--surface-sunken);
  border-radius: var(--radius-sm);

  .cur-local {
    color: var(--ink-strong);
    font-weight: 600;
  }

  .cur-arrow {
    color: var(--ink-ghost);
  }

  .cur-rmb {
    color: var(--ink-muted);
  }
}

.pc-toolbar-right {
  display: flex;
  gap: 10px;
  align-items: center;
  margin-left: auto;
}

.pc-defaults {
  display: inline-flex;
  gap: 5px;
  align-items: center;
  min-height: 32px;
  padding: 5px 9px;
  color: var(--ink-muted);
  font-size: var(--text-sm);
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);

  &:hover {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 30%, var(--line));
  }
}

.pc-source {
  padding: 5px 10px;
  color: var(--brand-600);
  font-size: var(--text-sm);
  font-weight: 600;
  background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));
  border-radius: var(--radius-sm);

  &.manual {
    color: var(--warning);
    background: color-mix(in srgb, var(--warning) 12%, var(--surface-panel));
  }

  &.incomplete {
    color: var(--ink-muted);
    background: var(--surface-sunken);
  }
}

.pc-copy {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  color: var(--surface-panel);
  cursor: pointer;
  background: var(--brand-600);
  border: 1px solid var(--brand-600);
  border-radius: var(--radius-sm);

  &:hover {
    background: color-mix(in srgb, var(--brand-600) 88%, var(--ink-900));
  }

  &:disabled {
    color: var(--ink-ghost);
    cursor: not-allowed;
    background: var(--surface-sunken);
    border-color: var(--line);
  }
}

/* ---------- body: 3 columns ---------- */
.pc-body {
  display: grid;
  flex: 1 1 auto;
  grid-template-columns: minmax(326px, 360px) minmax(310px, 380px) minmax(
      0,
      1fr
    );
  grid-template-rows: minmax(0, 1fr);
  min-height: 0;
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}

.col {
  min-width: 0;
  min-height: 0;
  padding: 12px 14px;
  overflow-y: auto;
}

.col-inputs,
.col-results {
  border-right: 1px solid var(--line);
}

.col-results {
  display: grid;
  gap: 12px;
  grid-auto-rows: max-content;
  align-content: start;
}

/* ---------- inputs ---------- */
.grp + .grp {
  padding-top: 10px;
  margin-top: 10px;
  border-top: 1px solid var(--line);
}

.origin-legend {
  display: flex;
  gap: 14px;
  align-items: center;
  padding: 6px 9px;
  margin-bottom: 9px;
  color: var(--ink-faint);
  font-size: var(--text-sm);
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);

  span {
    display: inline-flex;
    gap: 4px;
    align-items: center;
  }

  .system {
    color: var(--brand-600);
  }
}

.grp-head {
  display: flex;
  gap: 8px;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 8px;
  color: var(--ink-muted);
  font-size: var(--text-sm);
  font-weight: 600;
}

.grp-cur {
  color: var(--ink-faint);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-weight: 600;
}

.adv-toggle {
  display: inline-flex;
  gap: 3px;
  align-items: center;
  padding: 2px 6px;
  color: var(--brand-600);
  font-size: var(--text-xs);
  font-weight: 600;
  cursor: pointer;
  background: none;
  border: 0;
  border-radius: var(--radius-sm);

  &:hover {
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  }
}

.adv-hint {
  margin: 2px 0 0;
  color: var(--ink-faint);
  font-size: var(--text-xs);
  line-height: 1.45;
}

.adv-extra {
  padding-top: 8px;
  margin-top: 8px;
  border-top: 1px dashed var(--line);
}

.grp-sub {
  display: flex;
  gap: 8px;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 8px;
  color: var(--ink-muted);
  font-size: var(--text-sm);
  font-weight: 600;
}

.grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 10px;
}

.weight-compare {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin-top: 4px;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}

.weight-item {
  display: grid;
  gap: 2px;
  min-width: 0;
  padding: 8px 10px;
  background: var(--surface-panel);

  & + & {
    border-left: 1px solid var(--line);
  }

  span {
    color: var(--ink-muted);
    font-size: var(--text-sm);
    line-height: 1.2;
  }

  strong {
    color: var(--ink-strong);
    font-family: var(--font-mono);
    font-size: var(--text-base);
    font-weight: 700;
    line-height: 1.25;
    white-space: nowrap;
  }

  &.is-chargeable {
    background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));

    span,
    strong {
      color: var(--brand-600);
    }
  }
}

.weight-result {
  background: var(--surface-sunken);
}

.pc-form {
  :deep(.el-form-item) {
    margin-bottom: 7px;
  }

  :deep(.el-form-item__label) {
    padding-bottom: 2px;
    color: var(--ink-muted);
    font-size: var(--text-sm);
    font-weight: 600;
    line-height: 1.25;
  }

  :deep(.el-input-number.w-full) {
    width: 100%;
  }

  :deep(.el-input__wrapper) {
    min-height: 32px;
    background: color-mix(
      in srgb,
      var(--surface-panel) 92%,
      var(--surface-base)
    );
    border-radius: var(--radius-sm);
    box-shadow: 0 0 0 1px var(--line) inset;
  }

  :deep(.el-input__inner) {
    color: var(--ink-strong);
    font-size: var(--text-base);
  }
}

.cat-toggle {
  display: block;
  padding: 6px 10px;
  margin-top: 2px;
  background: var(--surface-sunken);
  border-radius: var(--radius-sm);

  :deep(.el-checkbox) {
    height: auto;
  }

  :deep(.el-checkbox__label) {
    font-size: var(--text-sm);
    white-space: normal;
  }
}

.cat-hint {
  display: block;
  margin-top: 3px;
  margin-left: 24px;
  color: var(--ink-faint);
  font-size: var(--text-xs);
}

.override {
  display: flex;
  gap: 8px;
}

.override-hint {
  margin: 5px 0 0;
  color: var(--ink-faint);
  font-size: var(--text-sm);
  line-height: 1.4;

  &.manual {
    color: var(--brand-600);
    font-weight: 600;
  }
}

.pc-reset {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  color: var(--ink-muted);
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);

  &:hover {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 32%, var(--line));
  }
}

/* ---------- results ---------- */
.pc-hero {
  display: grid;
  gap: 3px;
  padding: 14px 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);

  .hero-label {
    color: var(--ink-muted);
    font-size: var(--text-sm);
    font-weight: 600;
  }

  .hero-value {
    color: var(--ink-strong);
    font-family: var(--font-mono);
    font-size: var(--text-2xl);
    font-weight: 700;
    line-height: 1.05;
  }

  .hero-sub {
    color: var(--ink-muted);
    font-size: var(--text-sm);

    em {
      font-style: normal;
      font-family: var(--font-mono);
      color: var(--ink-faint);
    }
  }

  &.good .hero-value {
    color: var(--success);
  }

  &.bad .hero-value {
    color: var(--danger);
  }
}

.pc-tail-fee {
  position: relative;
  display: grid;
  gap: 7px;
  padding: 12px 14px 12px 17px;
  overflow: hidden;
  background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, var(--brand-600) 30%, var(--line));
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-sm);

  &::before {
    position: absolute;
    inset: 0 auto 0 0;
    width: 3px;
    content: "";
    background: var(--brand-600);
  }

  &.manual {
    background: color-mix(in srgb, var(--warning) 8%, var(--surface-panel));
    border-color: color-mix(in srgb, var(--warning) 28%, var(--line));

    &::before {
      background: var(--warning);
    }
  }
}

.tail-head,
.tail-main,
.tail-meta,
.tail-tax {
  display: flex;
  gap: 10px;
  align-items: baseline;
  justify-content: space-between;
}

.tail-head {
  color: var(--ink-strong);
  font-size: var(--text-base);
  font-weight: 700;

  em {
    color: var(--brand-600);
    font-family: var(--font-mono);
    font-size: var(--text-xs);
    font-style: normal;
  }
}

.tail-main {
  justify-content: flex-start;

  strong {
    color: var(--brand-600);
    font-family: var(--font-mono);
    font-size: var(--text-xl);
    line-height: 1;
  }

  span {
    color: var(--ink-muted);
    font-family: var(--font-mono);
    font-size: var(--text-base);
  }
}

.tail-meta {
  color: var(--ink-muted);
  font-size: var(--text-sm);
}

.tail-tax {
  padding-top: 7px;
  color: var(--ink-muted);
  font-size: var(--text-sm);
  border-top: 1px dashed color-mix(in srgb, var(--brand-600) 25%, var(--line));

  strong,
  em {
    margin-left: auto;
    color: var(--ink-strong);
    font-family: var(--font-mono);
    font-style: normal;
  }

  em {
    margin-left: 0;
    color: var(--ink-muted);
  }
}

.pc-metrics {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.metric {
  display: grid;
  gap: 2px;
  min-width: 0;
  padding: 10px 12px;
  border-right: 1px solid var(--line);
  border-bottom: 1px solid var(--line);

  &:nth-child(2n) {
    border-right: 0;
  }

  span {
    color: var(--ink-muted);
    font-size: var(--text-xs);
  }

  strong {
    overflow-wrap: anywhere;
    color: var(--ink-strong);
    font-family: var(--font-mono);
    font-size: var(--text-lg);
    line-height: 1.15;
  }

  small {
    color: var(--ink-faint);
    font-size: var(--text-xs);
  }

  &.good strong {
    color: var(--success);
  }

  &.bad strong {
    color: var(--danger);
  }
}

.metric-total {
  grid-column: 1 / -1;
  border-right: 0;
  border-bottom: 0;
}

.pc-incomplete,
.evidence-empty {
  display: grid;
  gap: 8px;
  align-content: center;
  justify-items: start;
  min-height: 190px;
  padding: 22px;
  color: var(--ink-muted);
  background: var(--surface-sunken);
  border: 1px dashed var(--line-strong);
  border-radius: var(--radius-md);

  > svg {
    color: var(--brand-600);
    font-size: 26px;
  }

  strong {
    color: var(--ink-strong);
    font-size: var(--text-lg);
  }

  p {
    margin: 0;
    color: var(--ink-body);
    font-size: var(--text-base);
    line-height: 1.55;
  }

  span {
    color: var(--ink-faint);
    font-size: var(--text-sm);
  }
}

.evidence-empty {
  min-height: 160px;

  > span:first-child {
    color: var(--brand-600);
    font-family: var(--font-mono);
    font-size: var(--text-xs);
    font-weight: 700;
    letter-spacing: 0.05em;
    text-transform: uppercase;
  }
}

.pc-note {
  margin: 0;
  padding: 8px 10px;
  color: var(--warning);
  font-size: var(--text-sm);
  line-height: 1.45;
  background: color-mix(in srgb, var(--warning) 8%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, var(--warning) 26%, var(--line));
  border-radius: var(--radius-sm);
}

/* ---------- breakdown ---------- */
.bd-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 6px;

  span:first-child {
    color: var(--ink-strong);
    font-size: var(--text-base);
    font-weight: 700;
  }

  .bd-unit {
    color: var(--ink-faint);
    font-family: var(--font-mono);
    font-size: var(--text-xs);
  }
}

.bd-list {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.bd-row {
  display: grid;
  grid-template-columns: minmax(72px, 1fr) minmax(72px, 0.85fr) minmax(
      88px,
      0.85fr
    );
  gap: 10px;
  align-items: center;
  min-height: 31px;
  padding: 5px 12px;
  color: var(--ink-body);
  font-size: var(--text-sm);
  border-bottom: 1px solid var(--line);

  &:last-child {
    border-bottom: 0;
  }

  .bd-local {
    color: var(--ink-muted);
    font-family: var(--font-mono);
    text-align: right;
  }

  .bd-rmb {
    color: var(--ink-strong);
    font-family: var(--font-mono);
    text-align: right;
  }

  &.positive .bd-rmb {
    color: var(--success);
  }

  &.cost .bd-rmb {
    color: var(--danger);
  }

  &.total {
    background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));

    .bd-label {
      font-weight: 700;
    }

    .bd-rmb {
      color: var(--brand-600);
    }
  }
}

/* ---------- responsive ---------- */
@media (max-width: 1240px) {
  .pc-page {
    max-height: none;
  }

  .pc-body {
    grid-template-columns: minmax(320px, 360px) minmax(0, 1fr);
    grid-template-rows: none;
  }

  .col-evidence {
    grid-column: 1 / -1;
    border-top: 1px solid var(--line);
  }

  .col-results {
    border-right: 0;
  }

  .col {
    overflow-y: visible;
  }
}

@media (max-width: 820px) {
  .pc-body {
    grid-template-columns: 1fr;
  }

  .col-inputs {
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }

  .grid,
  .pc-metrics {
    grid-template-columns: 1fr;
  }

  .metric {
    border-right: 0;

    &:last-child {
      border-bottom: 0;
    }
  }

  .bd-row {
    grid-template-columns: minmax(72px, 1fr) minmax(88px, 1fr);

    .bd-local {
      display: none;
    }
  }
}
</style>

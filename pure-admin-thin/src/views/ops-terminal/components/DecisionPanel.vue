<script setup lang="ts">
import { usePublicImageDisplay } from "@/composables/usePublicImageDisplay";
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { prepareFeedbackWrite } from "../feedback-version";
import { Tickets } from "@element-plus/icons-vue";
import {
  saveOpsDecision,
  type OpsActionLog,
  type OpsProductRow,
  type OpsQueueItem,
  type OpsShipStage
} from "@/api/ops-terminal";
import {
  actionLabel,
  amazonListingUrl,
  decisionEvidenceText,
  defaultReviewDate,
  productIdentity,
  productState,
  workReason,
  visibleReasonAlerts
} from "../model";
import DailySalesChart from "./DailySalesChart.vue";
import ExecutionAdvice from "./ExecutionAdvice.vue";
import { decisionStockMetrics, matchedAdvice } from "../decision-stock-metrics";
import { executionNumber, executionRisk, shippingPlanningSummary, type ShippingStockUpdate } from "../execution-advice";
import { supplyRisks } from "../supply-risk";
import { useUserStoreHook } from "@/store/modules/user";

defineOptions({ name: "OpsDecisionPanel" });

const props = defineProps<{
  row: OpsProductRow | null;
  latestLog?: OpsActionLog | null;
  factsStatus?: string;
  hideReason?: boolean;
  actionsOnly?: boolean;
  /** 补货链路一句话摘要(产品分析页传入;列表右栏不传就不显示) */
  chainSummary?: string;
}>();

const localProductImage = usePublicImageDisplay(() => [props.row?.imageUrl, props.row?.largeImageUrl]);

const emit = defineEmits<{
  saved: [];
  "saving-change": [value: boolean];
  conflict: [];
}>();

const actionOptions = [
  { value: "已备货", label: actionLabel("已备货") },
  { value: "调整广告", label: actionLabel("调整广告") },
  { value: "优化Listing", label: actionLabel("优化Listing") },
  { value: "降价", label: actionLabel("降价") },
  { value: "涨价", label: actionLabel("涨价") },
  { value: "观察", label: actionLabel("观察") },
  { value: "清库存", label: actionLabel("清库存") }
];

const saving = ref(false);
const formVersion = ref("");
const formIdentity = ref("");
const user = useUserStoreHook();
let panelActive = true;
onActivated(() => { panelActive = true; });
onDeactivated(() => { panelActive = false; });
onBeforeUnmount(() => { panelActive = false; });
const panelRef = ref<HTMLElement | null>(null);
const form = reactive({
  air: 0,
  kahang: 0,
  sea: 0,
  action: "",
  nextDate: "",
  note: ""
});

function suggestedAction(row: OpsProductRow) {
  if (row.gradeSource === "temporary_default") return "观察";
  if (
    String(row.grade || "")
      .trim()
      .toUpperCase()
      .endsWith("D")
  )
    return "清库存";
  if (row.inputSuggestTotal > 0) return "已备货";
  return "观察";
}

function resetForm(row: OpsProductRow | null) {
  formVersion.value = row?.feedbackVersion || "";
  form.air = row?.inputSuggestAir || 0;
  form.kahang = row?.inputSuggestKahang || 0;
  form.sea = row?.inputSuggestSea || 0;
  form.action = row ? suggestedAction(row) : "";
  form.nextDate = defaultReviewDate();
  form.note = "";
}

watch(
  () => (props.row ? `${user.username}:${productIdentity(props.row)}` : ""),
  async identity => {
    // Refresh temporarily clears the row. Keep this draft and its original
    // revision until the same product returns or another product is selected.
    if (!identity || identity === formIdentity.value) return;
    formIdentity.value = identity;
    resetForm(props.row);
    await nextTick();
    if (panelRef.value) panelRef.value.scrollTop = 0;
  },
  { immediate: true, flush: "post" }
);

const canSave = computed(() =>
  Boolean(props.row?.id && props.row?.canSave !== false)
);
const displayOwner = ref(user.username);
const latestStock = ref<ShippingStockUpdate | null>(null);
watch(() => props.row, () => {
  displayOwner.value = user.username;
  latestStock.value = null;
});
watch(() => user.username, () => { latestStock.value = null; });
function receiveStock(update: ShippingStockUpdate) {
  const row = props.row;
  if (!row || displayOwner.value !== user.username || update.owner !== user.username ||
    (["sid", "shop", "asin", "sku", "localSku"] as const).some(key =>
      String(update.identity[key] ?? "") !== String(row[key] ?? ""))) return;
  latestStock.value = update;
}
const displayRow = computed(() => props.row && displayOwner.value === user.username
  ? { ...props.row, ...(latestStock.value?.facts || {}) } : null);
const stockMetrics = computed(() =>
  displayRow.value ? decisionStockMetrics(displayRow.value) : []
);
const stockGroups = computed(() => {
  if (!stockMetrics.value.length) return [];
  const metric = (key: string) => stockMetrics.value.find(item => item.key === key)!;
  const stock = metric("warehouseBuying").parts;
  const localMetric = (key: string, label: string, quantity: number | null | undefined, unit: string) => ({
    key, label, valueLabel: quantity == null ? "—" : executionNumber(quantity), unit: quantity == null ? "" : unit
  });
  return [
    { key: "fba", label: "FBA仓库", metrics: [metric("fba"), metric("transit")] },
    { key: "local", label: "本地仓库", metrics: [
      localMetric("warehouse", "本地仓可用", stock?.warehouse, "件"),
      localMetric("buying", "采购中", stock?.buying, stock?.buyingUnit || "件")
    ] },
    { key: "sales", label: "销售数据", metrics: [metric("daily7"), metric("coverage7")] }
  ];
});

function logNoteText(log: OpsActionLog) {
  if (log.note) return log.note;
  if (log.adviceText?.startsWith("保存时快照：")) return "未填写备注";
  return log.adviceText || "未填写备注";
}

const currentReason = computed(() => {
  const row = props.row;
  if (!row) return null;
  const queueRow = row as Partial<OpsQueueItem>;
  const state =
    queueRow.queueState ||
    productState(row, props.latestLog ? [props.latestLog] : []);
  return workReason(row, state, props.latestLog, queueRow.reviewDate || null);
});
const basisAdvice = computed(() => props.row ? matchedAdvice(props.row) : null);
const basisRisks = computed(() => props.row && basisAdvice.value
  ? supplyRisks(props.row, props.latestLog, (props.row as Partial<OpsQueueItem>).reviewDate) : []);

const evidence = computed(() => {
  const row = props.row;
  if (!row) return [];
  const items: string[] = [];
  if (row.planQty) {
    items.push(
      `本地 SKU 级采购计划 ${row.planSn || ""} · ${row.planQty} 件${
        row.planTime ? ` · ${row.planTime.slice(0, 10)}` : ""
      }`
    );
  }
  return items;
});

/** 亚马逊前台链接;站点认不出时为空串,模板据此退回不可点的普通图。 */
const amazonUrl = computed(() =>
  props.row ? amazonListingUrl(props.row) : ""
);

/** 店铺 + 本地 SKU 级发货进度；批准单由详情覆盖为 Amazon 货件实况。 */
const shipStages = computed(() => props.row?.shipStages || []);

function shippingDateText(stage: OpsShipStage) {
  if (stage.fbaCode) {
    return `FBA 货件 ${stage.fbaCode}${
      stage.amazonStatus ? ` · ${stage.amazonStatus}` : ""
    }`;
  }
  if (stage.stage === "received_inferred") {
    return stage.receipt?.observedAt
      ? `首次全量可售 ${stage.receipt.observedAt.slice(0, 10)}`
      : "接收推断依据待补充";
  }
  if (stage.eta) {
    return `预计到达 ${stage.eta.slice(0, 10)}${
      stage.stage === "arrival_due" ? "（到期，待核实）" : ""
    }`;
  }
  if (stage.stage === "destocked" || stage.stage === "planned") {
    return "尚未放行，暂无预计到达日期";
  }
  return "预计到达日期待核实";
}

/** 亚马逊商品库存池的汇总数量，与公司发货单没有逐票对应关系。 */
const amazonInbound = computed(() => {
  const row = props.row;
  if (!row || row.fbaInboundWorking == null) return null;
  const working = row.fbaInboundWorking || 0;
  const shipped = row.fbaInboundShipped || 0;
  const receiving = row.fbaInboundReceiving || 0;
  // 链路:计划入库中(货件已建未标发) → 标发在途 → 入库中 → 可售。取当前最深的一档。
  const stage =
    receiving > 0
      ? { label: "入库中", qty: receiving }
      : shipped > 0
        ? { label: "标发在途", qty: shipped }
        : working > 0
          ? { label: "计划入库中", qty: working }
          : null;
  return { stage };
});

function buildAdvice() {
  const note = form.note.trim() || "-";
  const nextDate = form.nextDate || "-";
  return `[等级处理] 动作:${form.action}; 下次:${nextDate}; 备注:${note}`;
}

async function submitDecision() {
  const row = props.row;
  if (!row || !canSave.value || saving.value) return;
  if (!form.action) {
    ElMessage.warning("请选择运营判断");
    return;
  }
  const productLabel = row.localSku || row.sku || row.asin;
  const owner = user.username;
  saving.value = true;
  emit("saving-change", true);
  try {
    const prepared = prepareFeedbackWrite(row, formVersion.value, {
      opsSuggestedAirQty: form.air,
      opsSuggestedKahangQty: form.kahang,
      opsSuggestedSeaQty: form.sea,
      opsActualAdvice: buildAdvice(),
      stageAction: form.action,
      stageNextDate: form.nextDate,
      stageNote: form.note.trim(),
      stageEvidenceText: decisionEvidenceText(
        row,
        currentReason.value || {
          title: "运营人工判断",
          detail: "",
          tone: "muted"
        }
      )
    });
    if (prepared.reviewMessage) {
      await ElMessageBox.confirm(prepared.reviewMessage, "重新核对反馈", {
        confirmButtonText: "按当前数据保存",
        cancelButtonText: "保留草稿",
        customStyle: { whiteSpace: "pre-wrap" }
      });
    }
    if (!panelActive || user.username !== owner || !props.row
      || productIdentity(props.row) !== productIdentity(row)
      || props.row.feedbackVersion !== prepared.data.feedbackVersion) {
      ElMessage.warning("账号、商品或数据已变化，请重新核对后保存；草稿已保留");
      return;
    }
    const result = await saveOpsDecision(row.id, prepared.data);
    if (!panelActive || user.username !== owner) return;
    formVersion.value = result.row?.feedbackVersion || formVersion.value;
    ElMessage.success(`${productLabel} 的内部判断已保存，未向领星发送动作`);
    emit("saved");
  } catch (error: any) {
    if (error === "cancel" || error === "close") return;
    ElMessage.error(error?.response?.data?.detail || error?.message || "记录失败");
    if (error?.response?.status === 409) emit("conflict");
  } finally {
    saving.value = false;
    emit("saving-change", false);
  }
}
</script>

<template>
  <aside ref="panelRef" class="decision-panel">
    <div v-if="!row" class="panel-empty">
      <Tickets class="empty-icon" />
      <strong>选择一个产品开始判断</strong>
      <span>左侧队列负责发现问题，这里只保留当前产品的证据与一个主动作。</span>
    </div>

    <template v-else>
      <section class="stock-summary" aria-label="库存与经营数据">
        <header class="panel-head">
          <h3 class="panel-label">库存与经营数据</h3>
          <div class="product-line">
            <a
              v-if="row.imageUrl && amazonUrl"
              :href="amazonUrl"
              target="_blank"
              rel="noopener noreferrer"
              class="thumb-link"
              title="查看商品前台"
            >
              <img :src="localProductImage(row.imageUrl, true)" alt="" />
            </a>
            <img v-else-if="row.imageUrl" :src="localProductImage(row.imageUrl, true)" alt="" />
          </div>
        </header>
        <p v-if="chainSummary" class="source-notes decision-chain">
          {{ chainSummary }}
        </p>
        <section v-for="group in stockGroups" :key="group.key" :class="['stock-group', `stock-group-${group.key}`]" :data-stock-group="group.key">
          <h4>{{ group.label }}</h4>
          <div class="evidence-grid summary-grid">
            <div v-for="metric in group.metrics" :key="metric.key" :data-stock-metric="metric.key">
              <span>{{ metric.label }}</span>
              <b>
                {{ metric.valueLabel }}
                <span v-if="metric.unit" class="metric-unit"> {{ metric.unit }}</span>
              </b>
            </div>
          </div>
        </section>
      </section>
      <ExecutionAdvice :row="row" compact hide-cart-action hide-coverage :actions-only="actionsOnly" :latest-log="latestLog" :review-date="(row as Partial<OpsQueueItem>).reviewDate" @stock-change="receiveStock" />
      <details v-if="!actionsOnly" class="sync-evidence">
        <summary>业务单据与历史记录</summary>
        <p>
          最近单据仅供核对，不代表当前有效供应余额；按单号核对状态、更新时间及剩余量。
        </p>
        <span v-for="item in evidence" :key="item">{{ item }}</span>
        <div
          v-for="s in shipStages"
          :key="s.stage + s.serial + (s.fbaCode || '')"
          :class="['ship-stage', `stage-${s.stage}`]"
        >
          <em>{{ s.label || "发货进度待核实" }}</em>
          <b>{{ s.qty }} 件</b>
          <span>{{ shippingDateText(s) }}</span>
          <small>单号 {{ s.serial }}</small>
        </div>
        <div v-if="amazonInbound" class="amazon-inbound">
          <div class="inbound-head">
            <em>亚马逊入库</em>
            <b v-if="amazonInbound.stage">
              {{ amazonInbound.stage.label }} {{ amazonInbound.stage.qty }} 件
            </b>
            <b v-else class="none">当前在途数量为 0</b>
          </div>
        </div>
      </details>

      <details v-if="currentReason || basisAdvice" class="stock-metric-notes restock-basis">
        <summary>备货依据</summary>
        <strong v-if="currentReason">{{ currentReason.title }}</strong>
        <div v-if="currentReason && visibleReasonAlerts(currentReason).length" class="alert-chips">
          <span
            v-for="a in visibleReasonAlerts(currentReason)"
            :key="a.key"
            :class="['alert-chip', `chip-${a.tone}`]"
            >{{ a.label }}</span
          >
        </div>
        <p v-if="currentReason">{{ currentReason.detail }}</p>
        <template v-if="basisAdvice">
          <p>备货快照 {{ basisAdvice.identity.snapshotDate }}；{{ executionRisk(basisAdvice).coverage }}</p>
          <p v-if="basisAdvice.inventory.depletionWithoutNewSupply">预计售罄 {{ basisAdvice.inventory.depletionWithoutNewSupply }}</p>
          <p>{{ executionRisk(basisAdvice).check }}</p>
          <p v-if="shippingPlanningSummary(basisAdvice, row).routing">{{ shippingPlanningSummary(basisAdvice, row).routing }}</p>
          <p v-for="risk in basisRisks" :key="risk.key">{{ risk.label }}</p>
          <p v-if="basisAdvice.forecast?.reason">{{ basisAdvice.forecast.reason }}</p>
        </template>
      </details>

      <details v-if="!actionsOnly" class="supporting-evidence">
        <summary>资料与销量明细</summary>

        <div v-if="row.source === 'jingpu_listing'" class="source-notes">
          <p v-if="row.listingSyncedAt">
            Listing 同步时间：{{ row.listingSyncedAt }}
          </p>
          <p v-if="row.inventoryEvidence">
            {{ row.inventoryEvidence.note
            }}<template v-if="row.inventoryEvidence.fetchedAt">
              · {{ row.inventoryEvidence.fetchedAt }}</template
            >
          </p>
          <p v-if="row.observationEvidence">
            {{ row.observationEvidence.note }} ·
            {{ row.observationEvidence.date }}
          </p>
          <p v-if="row.purchaseOwnershipNote">
            店铺采购未入库 {{ row.buying ?? "—" }} 件 · 该运营共享
            {{ row.operatorSharedBuying ?? "—" }} 件。{{
              row.purchaseOwnershipNote
            }}
          </p>
          <p v-if="row.localOwnershipNote">
            店铺本地可用 {{ row.local ?? "—" }} 件 · 该运营共享
            {{ row.operatorSharedLocal ?? "—" }} 件。{{
              row.localOwnershipNote
            }}
          </p>
        </div>

        <div v-if="row.sid && row.asin && row.sku" class="trend-block">
          <div class="trend-caption">
            <span>近 30 天逐日销量</span>
            <small>灰底 = FBA 断货 · 虚线 = 7 日均</small>
          </div>
          <DailySalesChart
            :sid="row.sid"
            :asin="row.asin"
            :seller-sku="row.sku"
            :height="140"
            :days="30"
          />
        </div>
      </details>

      <details class="decision-entry">
        <summary>记录运营判断</summary>
        <el-form label-position="top" class="decision-form" @submit.prevent>
          <div class="form-duo">
            <el-form-item label="运营判断">
              <el-select
                v-model="form.action"
                popper-class="ops-queue-options"
                style="width: 100%"
              >
                <el-option
                  v-for="action in actionOptions"
                  :key="action.value"
                  :label="action.label"
                  :value="action.value"
                />
              </el-select>
            </el-form-item>

            <el-form-item label="复盘日期">
              <el-date-picker
                v-model="form.nextDate"
                type="date"
                value-format="YYYY-MM-DD"
                placeholder="默认 14 天后"
                style="width: 100%"
              />
            </el-form-item>
          </div>

          <div v-if="form.action === '已备货'" class="qty-section">
            <p>内部建议数量</p>
            <div class="qty-fields">
              <el-form-item label="空派">
                <el-input-number
                  v-model="form.air"
                  :min="0"
                  :max="999999"
                  :controls-position="'right'"
                />
              </el-form-item>
              <el-form-item label="卡航">
                <el-input-number
                  v-model="form.kahang"
                  :min="0"
                  :max="999999"
                  :controls-position="'right'"
                />
              </el-form-item>
              <el-form-item label="海派">
                <el-input-number
                  v-model="form.sea"
                  :min="0"
                  :max="999999"
                  :controls-position="'right'"
                />
              </el-form-item>
            </div>
            <small>数量只随内部判断保存，不会创建领星采购单或发货单。</small>
          </div>

          <el-form-item label="判断依据 / 备注">
            <el-input
              v-model="form.note"
              type="textarea"
              :rows="2"
              maxlength="255"
              show-word-limit
              placeholder="因为什么，我准备做什么，还要核对什么"
            />
          </el-form-item>

          <div class="truth-note">
            <strong>保存到门户内部记录</strong>
            <span>采购、发货和广告动作仍需在对应系统提交。</span>
          </div>

          <el-button
            :loading="saving"
            :disabled="!canSave"
            class="primary-action studio-primary"
            @click="submitDecision"
          >
            保存内部判断
          </el-button>
          <p v-if="!canSave" class="disabled-reason">
            当前等级快照没有精确匹配的备货建议行，不能安全写入。
          </p>
        </el-form>
      </details>

      <details v-if="latestLog" class="last-action">
        <summary>最近内部记录 · {{ latestLog.createdAt || "—" }}</summary>
        <strong>{{ actionLabel(latestLog.action) }}</strong>
        <p>{{ logNoteText(latestLog) }}</p>
        <p
          v-if="latestLog.adviceText?.startsWith('保存时快照：')"
          class="saved-evidence"
        >
          {{ latestLog.adviceText }}
        </p>
      </details>
    </template>
  </aside>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.decision-panel {
  position: sticky;
  top: 12px;
  width: 360px;
  max-width: 100%;
  min-width: 0;

  /* sticky 面板比视口高时,底部输入区要翻到整个列表底部才够得着 ——
     限死视口内高度 + 面板内自滚,证据和输入框的距离只受面板自身内容控制 */
  max-height: calc(100vh - 130px);
  padding: 16px;
  overflow-y: auto;

  @include studio.card;
}

.panel-empty {
  display: flex;
  flex-direction: column;
  gap: 10px;
  align-items: center;
  justify-content: center;
  min-height: 360px;
  color: var(--ink-muted);
  text-align: center;

  strong {
    font-size: var(--ops-reading-size, 15px);
    color: var(--ink-strong);
  }

  span {
    max-width: 250px;
    font-size: var(--ops-reading-size, 13.5px);
    line-height: 1.65;
  }
}

.empty-icon {
  width: 28px;
  color: var(--ink-faint);
}

.panel-head {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);
}

.panel-label {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--ink-strong);
}

.product-line {
  display: flex;
  gap: 12px;
  align-items: center;

  .thumb-link {
    display: inline-flex;
    flex-shrink: 0;
    border-radius: var(--radius-md);
    transition: box-shadow 140ms ease;

    &:hover,
    &:focus-visible {
      box-shadow: 0 0 0 2px var(--brand-600);
    }
  }

  img {
    width: 52px;
    height: 52px;
    object-fit: contain;
    background: var(--surface-sunken);
    border: 1px solid var(--line);
    border-radius: var(--radius-md);
  }
}

/* 预警 chip:与队列同一套语汇,进详情后不用重新找「哪里危险」 */
.alert-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin: 2px 0;
}

.alert-chip {
  display: inline-block;
  padding: 1px 7px;
  font-size: var(--ops-reading-size, 12px);
  line-height: 1.55;
  white-space: nowrap;
  border-radius: var(--radius-md);

  &.chip-danger {
    color: var(--danger-ink);
    background: color-mix(in srgb, var(--danger) 10%, transparent);
  }

  &.chip-warning {
    color: var(--warning-ink);
    background: color-mix(in srgb, var(--warning) 13%, transparent);
  }
}

.evidence-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  margin-bottom: 12px;

  div {
    display: flex;
    flex-direction: column;
    gap: 3px;
    padding: 7px 10px;
    border-bottom: 1px solid var(--line);
  }

  > div:last-child:nth-child(odd) {
    grid-column: 1 / -1;
  }

  span {
    font-size: var(--ops-reading-size, 13.5px);
    color: var(--ink-muted);
  }

  b {
    font-family: var(--font-mono);
    font-size: var(--ops-reading-size, 16px);
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.stock-group {
  --stock-group-color: var(--brand-400);
  margin: 8px 0;
  border: 1px solid color-mix(in srgb, var(--stock-group-color) 32%, var(--line));
  border-radius: var(--radius-control);
  background: color-mix(in srgb, var(--stock-group-color) 5%, var(--surface-panel));

  &.stock-group-local { --stock-group-color: var(--warning); }
  &.stock-group-sales { --stock-group-color: var(--success); }

  h4 {
    padding: 8px 10px 0;
    margin: 0;
    font-size: var(--text-reading);
    font-weight: 600;
    color: var(--ink-body);
  }
}
.summary-grid {
  margin-bottom: 0;
  > div { border-bottom: 0; }
  .metric-unit {
    font-family: var(--font-sans);
    font-size: var(--text-reading);
    font-weight: 400;
    line-height: 1.5;
    color: var(--ink-muted);
  }
}
.stock-metric-notes {
  margin-bottom: 12px;
  font-size: var(--text-reading);
  color: var(--ink-muted);

  summary { cursor: pointer; }
  p { margin: 4px 0; }
}

.trend-block {
  margin-bottom: 12px;
}

.supporting-evidence {
  margin: -2px 0 12px;
  border-bottom: 1px solid var(--line);

  summary {
    padding: 7px 2px 9px;
    font-size: var(--ops-reading-size, 13.5px);
    font-weight: 600;
    color: var(--ink-muted);
    cursor: pointer;
  }

  &[open] summary {
    color: var(--brand-ink);
  }
}

.supplemental-grid {
  margin: 0 0 8px;
}

.source-notes {
  font-size: var(--ops-reading-size, 13.5px);
  line-height: 1.5;
  color: var(--ink-muted);
}

.source-notes p {
  margin: 6px 0;
}

.decision-chain {
  margin: 10px 0 0;
}

.trend-caption {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 4px;

  span {
    font-size: var(--ops-reading-size, 13.5px);
    font-weight: 600;
    color: var(--ink-strong);
  }

  small {
    font-size: var(--ops-reading-size, 11px);
    color: var(--ink-faint);
  }
}

.sync-evidence {
  padding: 10px 0;
  margin-bottom: 12px;
  font-size: var(--ops-reading-size, 13.5px);
  line-height: 1.5;
  color: var(--ink-muted);
  border-bottom: 1px solid var(--line);

  summary {
    cursor: pointer;
    font-weight: 600;
    color: var(--ink-strong);
  }

  strong {
    font-size: var(--ops-reading-size, 13.5px);
    color: var(--ink-strong);
  }
}

/* 进度色带:预计在途=品牌蓝，到期待核实/待审批=warning，其余保持中性。 */
.ship-stage {
  display: grid;
  grid-template-columns: auto auto 1fr;
  gap: 2px 8px;
  padding: 6px 8px;
  margin-top: 2px;
  background: var(--surface-panel);
  border-left: 3px solid var(--ink-faint);

  &.stage-transit {
    border-left-color: var(--brand-600);
  }

  &.stage-destocked,
  &.stage-arrival_due {
    border-left-color: var(--warning);
  }

  &.stage-receipt_missing {
    border-left-color: var(--danger);
  }

  em {
    font-size: var(--ops-reading-size, 13.5px);
    font-style: normal;
    font-weight: 600;
    color: var(--ink-strong);
  }

  b {
    font-family: var(--font-mono);
    font-size: var(--ops-reading-size, 13.5px);
    color: var(--ink-strong);
  }

  > span {
    grid-column: 1 / -1;
    font-size: var(--ops-reading-size, 13.5px);
    line-height: 1.45;
    color: var(--ink-muted);
  }

  small {
    grid-column: 1 / -1;
    font-family: var(--font-sans);
    font-size: var(--ops-reading-size, 13.5px);
    color: var(--ink-faint);
  }
}

.amazon-inbound {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  margin-top: 4px;
  background: var(--surface-panel);
  border-left: 3px solid var(--ink-faint);

  em {
    font-size: var(--ops-reading-size, 13.5px);
    font-style: normal;
    font-weight: 600;
    color: var(--ink-strong);
  }

  .inbound-head {
    display: flex;
    gap: 8px;
    align-items: baseline;

    b {
      font-size: var(--ops-reading-size, 13.5px);
      color: var(--brand-ink);

      &.none {
        font-weight: 400;
        color: var(--ink-faint);
      }
    }
  }

  span {
    font-family: var(--font-sans);
    font-size: var(--ops-reading-size, 13.5px);
    color: var(--ink-muted);
  }

  small {
    font-size: var(--ops-reading-size, 13.5px);
    line-height: 1.45;
    color: var(--ink-muted);
  }

  small.predict {
    color: var(--ink-muted);
  }
}

.decision-form {
  padding-top: 6px;

  :deep(.el-form-item) {
    margin-bottom: 10px;
  }

  :deep(.el-form-item__label) {
    font-size: var(--ops-reading-size, 13.5px);
    color: var(--ink-muted);
  }
}

.decision-entry {
  margin-bottom: 12px;
  border-bottom: 1px solid var(--line);

  summary {
    padding: 8px 2px 10px;
    font-size: var(--ops-reading-size, 13.5px);
    font-weight: 600;
    color: var(--brand-ink);
    cursor: pointer;
  }
}

.form-duo {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}

.qty-section {
  padding: 10px 12px 2px;
  margin-bottom: 14px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);

  > p {
    margin: 0 0 8px;
    font-size: var(--ops-reading-size, 13.5px);
    font-weight: 600;
    color: var(--ink-strong);
  }

  > small {
    display: block;
    margin: -4px 0 8px;
    font-size: var(--ops-reading-size, 11px);
    line-height: 1.5;
    color: var(--ink-faint);
  }
}

.qty-fields {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;

  /* 360px 面板三等分后每格约 96px:默认左右加减按钮吃掉 ~64px,数字只剩不到
     30px 会被截断。控件收到右侧竖排,并让输入框内容左对齐、留出右侧控件位。 */
  :deep(.el-input-number) {
    width: 100%;
  }

  :deep(.el-input-number .el-input__inner) {
    padding-left: 6px;
    font-family: var(--font-mono);
    font-size: var(--ops-reading-size, 13.5px);
    text-align: left;
  }

  :deep(.el-input-number .el-input__wrapper) {
    padding-right: 26px;
  }
}

.truth-note {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 9px 10px;
  margin-bottom: 12px;
  background: color-mix(in srgb, var(--warning) 7%, var(--surface-panel));
  border-left: 3px solid var(--warning);

  strong,
  span {
    font-size: var(--ops-reading-size, 13.5px);
  }

  strong {
    color: var(--ink-strong);
  }

  span {
    line-height: 1.45;
    color: var(--ink-muted);
  }
}

.primary-action {
  width: 100%;
}

.disabled-reason {
  margin: 8px 0 0;
  font-size: var(--ops-reading-size, 13.5px);
  line-height: 1.5;
  color: var(--ink-muted);
}

.last-action {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding-top: 14px;
  margin-top: 16px;
  border-top: 1px solid var(--line);

  span {
    font-family: var(--font-mono);
    font-size: var(--ops-reading-size, 11px);
    color: var(--ink-faint);
  }

  strong {
    font-size: var(--ops-reading-size, 14px);
    color: var(--ink-strong);
  }

  p {
    margin: 0;
    font-size: var(--ops-reading-size, 13.5px);
    line-height: 1.55;
    color: var(--ink-muted);
  }

  .saved-evidence {
    padding: 7px 9px;
    color: var(--ink-muted);
    background: var(--surface-sunken);
    border-left: 3px solid var(--line-strong);
  }
  summary { cursor: pointer; font-size: var(--text-reading); color: var(--ink-muted); }
}

@media (width <= 1180px) {
  .decision-panel {
    position: relative;
    top: auto;
    width: 100%;
    min-width: 0;
  }
}
</style>

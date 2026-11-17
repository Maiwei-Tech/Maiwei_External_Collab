<script setup lang="ts">
import { computed, getCurrentInstance, onActivated, onDeactivated, onScopeDispose, ref, watch } from "vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import { readDispatchSummary, type DispatchSummary } from "../dispatch-summary";
import { ElMessage } from "element-plus";
import { useShippingCartHook } from "@/store/modules/shippingCart";
import { useUserStoreHook } from "@/store/modules/user";
import type { OpsActionLog, OpsProductRow } from "@/api/ops-terminal";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import {
  channelText,
  executionNumber,
  executionPurchaseSummary,
  parseDispatchAllocation,
  priceObservationSummary,
  shippingPlanningSummary,
  shippingStockDisplay,
  currentShippingStockSummary,
  procurementLabels,
  type ShippingStockUpdate
} from "../execution-advice";
import { supplyRisks } from "../supply-risk";
import { shippingPlanTarget } from "../shipping-plan-batch";
import { formatDate, reviewDate as reviewDateOf } from "../model";
import { submittedShippingSummary } from "../queue-execution-columns";

const props = defineProps<{ row: OpsProductRow; compact?: boolean; actionsOnly?: boolean; hideCoverage?: boolean; hideCartAction?: boolean; latestLog?: OpsActionLog | null; reviewDate?: string | null }>();
const emit = defineEmits<{ "stock-change": [value: ShippingStockUpdate] }>();
const advice = computed(() => props.row.executionAdvice);
const submittedShipping = computed(() => submittedShippingSummary(props.row));
const snapshotDay = computed(
  () => advice.value?.identity.snapshotDate || props.row.snapshotDate
);
const stale = computed(() =>
  Boolean(
    snapshotDay.value &&
      snapshotDay.value <
        new Intl.DateTimeFormat("en-CA", {
          timeZone: "Asia/Shanghai",
          year: "numeric",
          month: "2-digit",
          day: "2-digit"
        }).format(new Date())
  )
);
const procurement = computed(() => advice.value!.procurement);
const observation = computed(() => priceObservationSummary(advice.value));
const allocation = computed(() => advice.value ? parseDispatchAllocation(advice.value) : null);
const risks = computed(() => supplyRisks(props.row, props.latestLog,
  props.reviewDate || formatDate(reviewDateOf(props.latestLog || null))).filter(risk => risk.key !== "dispatch"));
const dispatch = ref<DispatchSummary | null>(null);
const loading = ref(false);
const error = ref("");
const cart = useShippingCartHook();
const user = useUserStoreHook();
const rowOwner = ref(user.username);
const canDispatch = computed(() => rowOwner.value === user.username && Boolean(shippingPlanTarget(props.row)));
const stockRow = computed(() => ({
  ...props.row,
  ...(rowOwner.value !== user.username ? {
    currentShippingStockQuantity: null,
    currentShippingWarehouseQuantity: null,
    currentShippingWarehouseStatus: "unknown" as const,
    currentShippingSignedQuantity: null,
    currentShippingPendingQuantity: null,
    currentShippingReservedQuantity: null,
    currentShippingStockCheckedAt: null,
    currentShippingStockStatus: "unknown" as const,
    currentShippingStockReason: "账号已变化，请重新加载商品库存"
  } : error.value ? {
    currentShippingStockQuantity: null,
    currentShippingStockStatus: "unknown" as const,
    currentShippingWarehouseQuantity: null,
    currentShippingWarehouseStatus: "unknown" as const,
    currentShippingSignedQuantity: null,
    currentShippingReservedQuantity: null,
    currentShippingStockCheckedAt: null,
    currentShippingStockReason: error.value
  } : dispatch.value ? {
    currentShippingStockQuantity: dispatch.value.available,
    currentShippingWarehouseQuantity: dispatch.value.local,
    currentShippingWarehouseStatus: dispatch.value.local == null ? "unknown" as const
      : dispatch.value.local > 0 ? "available" as const : "unavailable" as const,
    currentShippingReservedQuantity: dispatch.value.reserved,
    currentShippingSignedQuantity: dispatch.value.signed,
    currentShippingStockReason: dispatch.value.reason || "库存或计划占用量不完整，请核对原库存与发货计划",
    currentShippingStockCheckedAt: dispatch.value.checkedAt || null,
    currentShippingStockStatus: dispatch.value.available == null ? "unknown" as const
      : dispatch.value.available > 0 ? "available" as const : "unavailable" as const
  } : {})
}));
const stock = computed(() => currentShippingStockSummary(stockRow.value));
const planning = computed(() => shippingPlanningSummary(advice.value, stockRow.value));
const stockDisplay = computed(() => shippingStockDisplay(advice.value, stockRow.value));
const stockBriefNote = computed(() => error.value || (loading.value ? "正在刷新库存" : stockDisplay.value.note));
const stockCaption = computed(() => [error.value, stock.value.reason,
  loading.value ? "正在刷新库存" : "", stock.value.checkedAt ? `核对 ${stock.value.checkedAt.replace("T", " ").slice(0, 19)}` : ""
].filter(Boolean).join("；"));
const canReadStock = computed(() => canDispatch.value);
function publishStock(row: OpsProductRow) {
  const current = stockRow.value;
  emit("stock-change", {
    owner: rowOwner.value,
    identity: { sid: String(row.sid), shop: row.shop, asin: row.asin, sku: row.sku, localSku: row.localSku },
    facts: {
      currentShippingStockQuantity: current.currentShippingStockQuantity,
      currentShippingStockStatus: current.currentShippingStockStatus,
      currentShippingWarehouseQuantity: current.currentShippingWarehouseQuantity,
      currentShippingWarehouseStatus: current.currentShippingWarehouseStatus,
      currentShippingSignedQuantity: current.currentShippingSignedQuantity,
      currentShippingReservedQuantity: current.currentShippingReservedQuantity,
      currentShippingStockReason: current.currentShippingStockReason,
      currentShippingStockCheckedAt: current.currentShippingStockCheckedAt
    }
  });
}
function addToCart() {
  if (!canDispatch.value) { ElMessage.warning("当前商品范围已变化，请重新加载"); return; }
  const error = cart.add([props.row]);
  if (error) ElMessage.warning(error);
  else ElMessage.success("已加入发货清单");
}
let generation = 0;
let controller: AbortController | null = null;
let active = true;
function cancelRead() {
  generation++;
  controller?.abort();
  controller = null;
  loading.value = false;
}
async function loadStock(row: OpsProductRow, refresh = false) {
  cancelRead();
  const version = ++generation;
  const owner = user.username;
  dispatch.value = null;
  error.value = "";
  if (!active || !canReadStock.value || owner !== rowOwner.value) return;
  const abort = new AbortController();
  controller = abort;
  loading.value = true;
  try {
    const result = await readDispatchSummary(row, refresh, abort.signal);
    if (version === generation && owner === user.username) {
      dispatch.value = result;
      publishStock(row);
    }
  } catch {
    if (version === generation && !abort.signal.aborted && owner === user.username) {
      error.value = "刷新库存失败，请重试";
      publishStock(row);
    }
  } finally {
    if (version === generation) loading.value = false;
  }
}
watch(() => props.row, (row, previous, onCleanup) => {
  rowOwner.value = user.username;
  onCleanup(cancelRead);
  void loadStock(row, Boolean(previous));
}, { immediate: true });
watch(() => user.username, () => { cancelRead(); dispatch.value = null; error.value = ""; });
onScopeDispose(cancelRead);
if (getCurrentInstance()) {
  onDeactivated(() => { active = false; cancelRead(); });
  onActivated(() => { if (!active) { active = true; void loadStock(props.row, true); } });
}
</script>

<template>
  <section class="execution-advice" :class="{ 'is-full': !actionsOnly }" aria-label="备货执行建议">
    <details class="submitted-shipping-records">
      <summary>{{ submittedShipping.label }} {{ executionNumber(submittedShipping.quantity) }} 件 · 查看记录</summary>
      <p>{{ submittedShipping.note }} · 读取 {{ submittedShipping.checkedAt || '时间未取得' }}</p>
      <p>备货快照计入 {{ executionNumber(submittedShipping.snapshotQuantity) }} 件 · {{ submittedShipping.snapshotAt || '时间未取得' }}</p>
      <FactList v-if="submittedShipping.records.length">
        <FactItem v-for="plan in submittedShipping.records" :key="plan.id" :label="`单号 ${plan.serial}`">
          {{ plan.statusLabel }} · {{ plan.channel }} · 计划 {{ executionNumber(plan.plannedQuantity) }} 件 · 登记实数 {{ executionNumber(plan.actualQuantity) }} 件 · {{ plan.status === 'PENDING' ? '待审批' : '计划差额' }} {{ executionNumber(plan.quantity) }} 件 · {{ plan.date }}
        </FactItem>
      </FactList>
    </details>
    <template v-if="compact">
      <div class="stock-brief">
        <strong>{{ stockDisplay.label }}</strong>
        <span v-if="stockBriefNote" class="execution-check" role="status">{{ stockBriefNote }}</span>
      </div>
      <details class="stock-details">
        <summary>库存明细</summary>
        <p v-for="detail in stockDisplay.details" :key="detail">{{ detail }}</p>
        <p v-if="stock.checkedAt">本次读取时间不是库存源同步时间。</p>
        <p v-if="dispatch?.stale">建议已更新，请刷新页面。</p>
        <p v-if="stale">历史快照，先核库存与单据。</p>
        <template v-if="!advice">
          <p>{{ row.executionStop?.label || row.executionProblem?.title || '执行建议未就绪' }}</p>
          <p>{{ row.executionStop?.note || row.executionProblem?.description || row.executionAdviceNote || "该快照未生成执行建议；原正式建议仍可查看" }}</p>
        </template>
        <template v-if="observation">
          <p>{{ observation.label }}；{{ observation.reasons.join('；') }}</p>
          <p v-if="observation.evidence">{{ observation.evidence }}</p>
          <p v-if="observation.review">{{ observation.review }}</p>
        </template>
        <p v-for="risk in risks" :key="risk.key" :class="`risk-${risk.tone}`">{{ risk.label }}</p>
      </details>
    </template>
    <template v-else>
    <header v-if="!actionsOnly" class="execution-head">
      <strong>备货办理</strong>
      <p class="execution-date">快照 {{ snapshotDay || "日期待核" }} · 非实时<template v-if="advice?.source.generatedAt"> · 生成 {{ advice.source.generatedAt.slice(11, 16) }}</template></p>
    </header>
    <p v-if="stale" class="execution-check">历史快照，先核库存与单据。</p>
    <MetricGrid v-if="!advice && !actionsOnly" class="execution-metrics is-single" plain>
      <MetricCard label="库存可用" :value="executionNumber(stock.quantity)" unit="件" :caption="stockCaption" />
    </MetricGrid>
    <p v-if="!advice && actionsOnly" class="execution-date">{{ stock.label }}；{{ stockCaption }}</p>
    <NoticeBar
      v-if="!advice"
      tone="warning"
      :title="row.executionStop?.label || row.executionProblem?.title || '执行建议未就绪'"
      :description="row.executionStop?.note || row.executionProblem?.description || '先核当前库存和单据。'"
    />
    <details v-if="!advice">
      <summary>查看原因</summary>
      <p>
        {{
          row.executionStop?.note || row.executionProblem?.description || row.executionAdviceNote || "该快照未生成执行建议；原正式建议仍可查看"
        }}
      </p>
      <p v-if="row.executionProblem">{{ row.executionProblem.owner }}：{{ row.executionProblem.action }}</p>
    </details>
    <template v-else>
      <NoticeBar v-if="observation" tone="warning" :title="observation.label"
        :description="[observation.reasons.join('；'), observation.evidence, observation.review].filter(Boolean).join(' · ')" />
      <p v-if="actionsOnly" class="execution-date"><template v-if="observation">FBA可售 {{ executionNumber(advice.inventory.immediateSellable) }} 件 · 覆盖天数待核</template><template v-else>FBA现货 {{ executionNumber(advice.inventory.immediateCoverageDays, 1) }} 天 · 预计售罄 {{ advice.inventory.depletionWithoutNewSupply || '待核' }}</template></p>
      <div class="execution-overview">
        <MetricGrid v-if="!actionsOnly" class="execution-metrics" :class="{ 'is-single': hideCoverage }" plain>
          <MetricCard v-if="!hideCoverage" :label="observation ? 'FBA可售' : 'FBA现货覆盖'" :value="executionNumber(observation ? advice.inventory.immediateSellable : advice.inventory.immediateCoverageDays, 1)" :unit="observation ? '件' : '天'"
            :caption="observation ? '覆盖天数待核 · 调价后需求尚未验证' : `${executionNumber(advice.inventory.immediateSellable)} 件 · 预计售罄 ${advice.inventory.depletionWithoutNewSupply || '日期未知'}`" />
          <MetricCard label="库存可用" :value="executionNumber(stock.quantity)" unit="件" :caption="stockCaption" />
        </MetricGrid>
        <div class="dispatch-row">
          <div class="dispatch-summary">
            <span class="dispatch-label">发货预排</span>
            <strong>{{ planning.routing || allocation?.note || '渠道待更新' }}</strong>
            <span v-if="planning.pending">{{ planning.pending }}</span>
          </div>
          <div v-if="canDispatch && !stale && !hideCartAction" class="dispatch-buttons">
            <el-button :class="actionsOnly ? 'studio-ghost' : 'studio-primary'" size="small" :disabled="!canDispatch || cart.contains(row)" @click="addToCart">{{ cart.contains(row) ? '已加入发货清单' : '加入发货清单' }}</el-button>
          </div>
        </div>
      </div>
      <p v-if="canReadStock" class="execution-date"><template v-if="actionsOnly">{{ stock.label }}；</template>{{ stockCaption }}<template v-if="dispatch?.stale">；建议已更新，请刷新页面</template></p>
      <p v-for="risk in risks" :key="risk.key" :class="`risk-${risk.tone}`" role="status">{{ risk.label }}</p>
      <div v-if="!actionsOnly && !observation" class="purchase-line">{{ executionPurchaseSummary(advice) }}</div>
      <details v-if="!compact && !actionsOnly">
        <summary>计算依据</summary>
        <FactList>
          <FactItem label="仓库可用">{{ executionNumber(stock.quantity) }} 件</FactItem>
          <FactItem label="已核签收未入库">{{ executionNumber(stockRow.currentShippingSignedQuantity) }} 件</FactItem>
          <FactItem label="计划占用">{{ executionNumber(stockRow.currentShippingReservedQuantity) }} 件</FactItem>
          <FactItem label="新计划可发上限">{{ executionNumber(stock.dispatchQuantity) }} 件</FactItem>
          <FactItem label="计算口径">库存可用是当前仓库成品余额。新计划可发上限另考虑已核签收未入库供给和待处理计划占用；未签收预排不计上限。装箱前核实实物，预览与下载重新核对库存和计划占用。</FactItem>
          <FactItem label="分配来源">{{ allocation?.allocation?.input?.mode === 'legacy_route_reclassification' ? '旧渠道重分类，非新预测' : allocation?.allocation?.input?.mode === 'fresh_demand' ? '本轮需求重算' : allocation?.allocation?.input?.mode === 'first-replenishment-arrival-30-v2' ? '首补按预计FBA可售日起算' : allocation?.allocation?.input?.mode === 'stable-arrival-85-v1' ? '旺季稳定品按预计FBA可售日起算' : '未取得' }}</FactItem>
          <FactItem label="目标期">{{ executionNumber(allocation?.allocation?.targetDays) }} 天 · {{ allocation?.allocation?.targetAnchor === 'fba_sellable_date' ? `从预计FBA可售日 ${allocation.allocation.targetDate || ''} 起算` : '从快照日起算' }}</FactItem>
          <FactItem label="渠道来源" v-if="allocation?.valid">已入库 {{ executionNumber(allocation.allocation?.availableLocal) }} 件 · 已签收 {{ executionNumber(allocation.allocation?.availableSigned) }} 件</FactItem>
          <FactItem v-if="allocation?.allocation?.timing?.mode === 'assume_dispatch_today'" label="假设今天执行">最早供应 {{ allocation.allocation.timing.earliestSupplyEta || '日期待核' }}；仅时效情景，未实际交运<template v-if="allocation.allocation.timing.includesNewPurchase">，包含新增采购</template>。</FactItem>
        </FactList>
      </details>
      <details v-if="!compact && !actionsOnly">
        <summary>
          数据依据<span v-if="advice.issues.length">
            · {{ advice.issues.length }} 项快照提示</span
          >
        </summary>
        <FactList>
          <FactItem v-if="observation" label="观察原因">{{ observation.reasons.join('；') }}</FactItem>
          <FactItem v-if="observation?.evidence" label="新价销量">{{ observation.evidence }}</FactItem>
          <FactItem v-if="observation" label="复核安排">{{ observation.review }}</FactItem>
          <FactItem label="即时可售">
            FBA可售
            {{ executionNumber(advice.inventory.immediateSellable) }} 件；预留
            {{ executionNumber(advice.inventory.reserved) }}
            件单列，不计即时可售。
          </FactItem>
          <FactItem label="采购渠道">
            {{ procurementLabels[procurement.status] }}；{{
              channelText(procurement.formalChannels)
            }}
          </FactItem>
          <FactItem label="快照已到仓渠道">
            {{ channelText(advice.shipping.localChannels) }}；本地可分配
            {{ executionNumber(advice.inventory.freeLocal) }}
            件；发货数量取同一快照分配，不重新推导。
          </FactItem>
          <FactItem label="无新增供应耗尽日"
            >{{ advice.inventory.depletionWithoutNewSupply || "待核" }} ·
            仅消耗快照 FBA 可售的估算，不含后续供应</FactItem
          >
          <FactItem label="采购最晚日（基线）"
            >{{ procurement.latestOrderDateWithoutNewSupply || "待核" }} ·
            尚未扣除逐批后续供应</FactItem
          >
          <FactItem label="现货发货最晚日"
            >待核：尚无完整仓库处理、运输与上架时效</FactItem
          >
          <FactItem label="目标期"
            >{{ executionNumber(procurement.targetDays) }} 天 ·
            从快照日起；缺失不自动套用90天</FactItem
          >
          <FactItem label="MOQ"
            >{{ executionNumber(procurement.moq) }} 件 ·
            {{
              procurement.moqSource === "default_1_not_supplier_confirmed"
                ? "默认值，非供应商确认"
                : `快照记录（${procurement.moqSource}）`
            }}</FactItem
          >
          <FactItem label="采购净资格">{{
            procurement.netEligible === false
              ? "本版不进入净分母；断货风险仍保留"
              : "尚未确认，不计入净分母"
          }}</FactItem>
          <FactItem label="采购中意向渠道"
            >{{ channelText(advice.shipping.pendingPurchaseChannels) }} ·
            未签收预排，不是当前可发库存</FactItem
          >
          <FactItem label="计划中意向渠道"
            >{{ channelText(advice.shipping.pendingPlanChannels) }} ·
            尚需核对转单状态</FactItem
          >
        </FactList>
        <ul v-if="advice.issues.length" class="execution-issues">
          <li
            v-for="(issue, index) in advice.issues"
            :key="`${issue.code}-${index}`"
          >
            {{ issue.code === 'advice_observation_hold' && observation ? observation.reasons.join('；') : issue.message }}
          </li>
        </ul>
        <p>{{ advice.demandSignal.reason }}</p>
        <p v-if="!observation">
          FBA耗尽按当前可售估算；假设执行后的衔接不代表已经交运或保证到货。
        </p>
        <p>
          {{
            advice.forecast.reason
          }}；尚无当时冻结预测，当前不绘制历史预测曲线。
        </p>
        <p>
          各阶段数量可能属于同批货，不加总为总需求或总供应；ERP单据关联与余额须逐批核对。
        </p>
        <p class="execution-source">
          {{ advice.source.scope === "jingpu" ? "精铺" : "铺货" }} ·
          {{ advice.source.table }} · {{ advice.version
          }}<template v-if="advice.source.adapter">
            · {{ advice.source.adapter }}</template
          ><br />快照ID：{{ advice.identity.snapshotId || '未记录' }} · 分配版本：{{ advice.shipping.allocationVersion || '未生成' }}<br />生成时间：{{ advice.source.generatedAt || "未记录" }}
        </p>
      </details>
    </template>
    </template>
  </section>
</template>

<style scoped lang="scss">
.dispatch-buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  .el-button { margin-left: 0; }
}
.stock-brief {
  display: grid;
  gap: 4px;
}
.execution-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 16px;
  margin-bottom: 8px;
  .execution-date { margin: 0; }
}
.execution-advice.is-full {
  .execution-overview {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 24px;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--line);
  }
  .execution-metrics {
    grid-template-columns: repeat(2, minmax(0, max-content));
    max-width: 100%;
    &.is-single { grid-template-columns: minmax(0, max-content); }
    :deep(.portal-metric) { padding: 0 12px; }
    :deep(.portal-metric:first-child) { padding-left: 0; }
    :deep(.pm-label),
    :deep(.pm-unit),
    :deep(.pm-caption) {
      font-size: inherit;
      line-height: 1.4;
    }
    :deep(.pm-num) { font-size: var(--text-xl); }
  }
  .dispatch-row {
    justify-content: flex-start;
    padding: 0;
    margin: 0;
    border: 0;
  }
  .purchase-line { padding-top: 4px; }
  details { margin-top: 4px; }
}
.execution-advice {
  min-width: 0;
  font-size: var(--ops-reading-size, var(--text-base));
  color: var(--ink-strong);
  line-height: 1.6;
  overflow-wrap: anywhere;
  text-align: left;
  .execution-head > strong {
    font-weight: 650;
  }
  p {
    margin: 4px 0;
  }
  details {
    margin-top: 12px;
  }
  summary {
    cursor: pointer;
    font-weight: 600;
  }
  :deep(.pf-label),
  :deep(.pf-value) {
    font-size: inherit;
    color: var(--ink-body);
  }
  :deep(.pf-label) {
    white-space: normal;
  }
  :deep(.portal-notice) {
    font-size: inherit;
    border-radius: var(--radius-control);
  }
}
.execution-date,
.execution-source {
  color: var(--ink-body);
}
.execution-check {
  color: var(--warning-ink);
}
.risk-danger { color: var(--danger-ink); }
.risk-warning { color: var(--warning-ink); }
.execution-advice:not(.is-full) {
  .risk-danger,
  .risk-warning {
    padding: 6px 10px;
    border-radius: var(--radius-control);
  }
  .risk-danger { background: var(--danger-bg); }
  .risk-warning { background: var(--warning-bg); }
}
.execution-action {
  display: grid;
  gap: 4px;
  padding: 10px 0;
  border-bottom: 1px solid var(--line);
  details {
    margin-top: 0;
  }
}
.execution-boundary {
  padding: 10px 0;
  color: var(--ink-body);
  border-bottom: 1px solid var(--line);
}
.execution-issues {
  padding-left: 22px;
  color: var(--warning-ink);
}
</style>

<style scoped lang="scss">
.dispatch-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 0;
  border-block: 1px solid var(--line);
  margin-top: 12px;
  .dispatch-summary { display: grid; gap: 4px; }
}
.dispatch-label, .purchase-line { color: var(--ink-body); }
.purchase-line { padding-top: 10px; }
.execution-date { font-size: var(--text-reading); color: var(--ink-muted); }
</style>

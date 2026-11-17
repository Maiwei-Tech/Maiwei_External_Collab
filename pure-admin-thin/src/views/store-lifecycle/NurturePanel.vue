<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  getShop,
  getNurtureDays,
  addNurtureEvidence,
  verifyNurtureDay,
  previewNurtureVerification,
  type EventPreview,
  type Shop,
  type LifecycleEvent,
  type NurtureDay,
  type NurtureEvidence,
  type NurtureResult
} from "@/api/store-lifecycle";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import StorePicker from "./StorePicker.vue";
import EventDrawer from "./EventDrawer.vue";
import RecordAttachments from "./RecordAttachments.vue";
import {
  errorText,
  label,
  numberText,
  quantityText,
  ratioText,
  tone
} from "./shared";
import {
  nurtureCalendar,
  nurtureDateState,
  nurtureHasTask,
  nurtureCanAmend,
  nurtureMonthEnd,
  nurtureStateLabel,
  nurtureCompactStateLabel,
  nurtureStateTone,
  nurtureSourceLabel,
  validNurtureDate,
  validNurtureMonth
} from "./nurture-calendar";
const props = defineProps<{ shopId: string }>();
const emit = defineEmits<{ selectShop: [id: string] }>();
const route = useRoute();
const router = useRouter();
const chosen = computed({
  get: () => props.shopId,
  set: id => emit("selectShop", id)
});
const shop = ref<Shop>();
const isExistingShop = computed(
  () =>
    shop.value?.nurture?.new_shop_confirmed === false &&
    ["OPERATING", "STOPPING", "STOPPED"].includes(shop.value.stage)
);
const result = ref<NurtureResult>();
const defaultMonth = ref("");
const month = computed({
  get: () => validNurtureMonth(route.query.nurture_month) || defaultMonth.value,
  set: value => {
    const next = validNurtureMonth(value) || defaultMonth.value;
    if (!next || next === month.value) return;
    router.replace({
      query: { ...route.query, nurture_month: next, nurture_day: undefined }
    });
  }
});
const selected = computed(
  () =>
    validNurtureDate(route.query.nurture_day, month.value) ||
    validNurtureDate(result.value?.today, month.value) ||
    result.value?.items.at(-1)?.date ||
    (month.value ? `${month.value}-01` : "")
);
const evidencePanel = ref<HTMLElement>();
async function selectDate(value: string) {
  if (!validNurtureDate(value, month.value)) return;
  await router.replace({
    query: { ...route.query, nurture_month: month.value, nurture_day: value }
  });
  await nextTick();
  if (window.matchMedia("(max-width: 760px)").matches)
    evidencePanel.value?.scrollIntoView({
      block: "nearest",
      behavior: "instant"
    });
}
const loading = ref(false);
const error = ref("");
let sequence = 0;
let loadedMonth = "";
const eventOpen = ref(false);
const eventAction = ref("NURTURE_EVIDENCE");
const eventTarget = ref<LifecycleEvent>();
const evidenceOpen = ref(false);
const evidenceDay = ref<NurtureDay>();
const resolvingDay = ref(false);
let evidenceSequence = 0;
const verifyOpen = ref(false);
const busy = ref(false);
const uploadBusy = ref(false);
const formError = ref("");
const attachments = ref<string[]>([]);
const form = reactive({
  seller_sku: "",
  asin: "",
  occurred_date: "",
  source: "manual",
  source_event_id: "",
  source_event_ref: "",
  parent_status: "UNKNOWN",
  creation_status: "UNKNOWN",
  reason: "",
  evidence_id: "",
  decision: "VERIFIED"
});
const day = computed(() =>
  result.value?.items.find(x => x.date === selected.value)
);
const verificationEvidence = computed(
  () =>
    day.value?.evidence.find(item => item.id === form.evidence_id) as
      | (NurtureEvidence & { attachments?: string[] })
      | undefined
);
function selectVerificationEvidence() {
  const item = verificationEvidence.value;
  formError.value = "";
  form.parent_status =
    item?.is_parent == null ? "UNKNOWN" : item.is_parent ? "YES" : "NO";
  form.creation_status =
    item?.first_creation == null
      ? "UNKNOWN"
      : item.first_creation
        ? "YES"
        : "NO";
  attachments.value = [];
}
const calendar = computed(() =>
  nurtureCalendar(month.value, result.value?.items || [])
);
const selectedState = computed(() =>
  nurtureDateState(
    selected.value,
    day.value,
    result.value?.today,
    shop.value?.nurture
  )
);
const selectedHasTask = computed(
  () => !!day.value && nurtureHasTask(selectedState.value)
);
const selectedCanRecord = computed(
  () => !!day.value && nurtureCanAmend(selectedState.value)
);
const missingDays = computed(() => {
  const data = result.value;
  return data?.items.filter(
    x => x.status === "CONFIRMED_MISSING" && data.today && x.date < data.today
  ).length;
});
const monthTitle = computed(() =>
  month.value
    ? `${month.value.slice(0, 4)} 年 ${Number(month.value.slice(5))} 月`
    : "养店月历"
);
function changeMonth(offset: number) {
  if (!month.value) return;
  const date = new Date(
    Date.UTC(
      Number(month.value.slice(0, 4)),
      Number(month.value.slice(5)) - 1 + offset,
      1
    )
  );
  month.value = date.toISOString().slice(0, 7);
}
function stateFor(cell: NonNullable<(typeof calendar.value)[number]>) {
  return nurtureDateState(
    cell.date,
    cell.record,
    result.value?.today,
    shop.value?.nurture
  );
}
const noRecordReason = computed(() => {
  const reasons: Record<string, string> = {
    NOT_APPLICABLE: "该日期不在养店考核范围，已有记录保留。",
    BEFORE_START: "该日期早于养店开始日，不在养店考核范围，已有记录保留。",
    AFTER_SHIPMENT:
      "首次实际发货当天起结束养店。该日期不在养店考核范围，已有记录保留。",
    FUTURE: "该日期尚未到，不能登记未来事实，不计入当前完成率。",
    EXEMPT:
      "该日期已核实豁免，不计养店考核，已有记录保留。如发现新的实际记录，可补充并重新核验；核验后将更新当日结论。",
    NO_RECORD:
      "尚无这一天的日记录，不能据此判断漏做。请核对养店起止日期和记录生成情况。"
  };
  return reasons[selectedState.value] || "请选择日期查看证据。";
});
const verifyPreview = ref<EventPreview>();
const verifyBody = ref<Record<string, unknown>>();
async function load() {
  const seq = ++sequence;
  const shopId = props.shopId;
  loading.value = true;
  error.value = "";
  result.value = undefined;
  if (shop.value?.id !== shopId) shop.value = undefined;
  if (!shopId) {
    loading.value = false;
    return;
  }
  try {
    const profile = await getShop(shopId);
    if (seq !== sequence) return;
    shop.value = profile;
    if (isExistingShop.value) return;
    const period = month.value
      ? {
          from: `${month.value}-01`,
          to: nurtureMonthEnd(month.value)
        }
      : {};
    const data = await getNurtureDays({ shop: shopId, ...period });
    if (seq !== sequence) return;
    result.value = data;
    loadedMonth = period.from?.slice(0, 7) || data.today?.slice(0, 7) || "";
    defaultMonth.value = validNurtureMonth(data.today?.slice(0, 7));
  } catch (e) {
    if (seq === sequence) {
      shop.value = undefined;
      error.value = errorText(e);
    }
  } finally {
    if (seq === sequence) loading.value = false;
  }
}
function evidence() {
  if (!day.value || !selectedCanRecord.value) return;
  ++evidenceSequence;
  resolvingDay.value = false;
  Object.assign(form, {
    seller_sku: "",
    asin: "",
    occurred_date: day.value.date,
    source: "manual",
    source_event_id: "",
    source_event_ref: "",
    parent_status: "UNKNOWN",
    creation_status: "UNKNOWN",
    reason: ""
  });
  attachments.value = [];
  evidenceDay.value = day.value;
  formError.value = "";
  evidenceOpen.value = true;
}
function verify() {
  if (!selectedCanRecord.value) return;
  form.evidence_id =
    day.value?.evidence.find(x => x.status === "PENDING")?.id || "";
  form.decision = "VERIFIED";
  form.reason = "";
  selectVerificationEvidence();
  formError.value = "";
  attachments.value = [];
  verifyPreview.value = undefined;
  verifyBody.value = undefined;
  verifyOpen.value = true;
}
async function saveEvidence() {
  if (!evidenceDay.value || busy.value || resolvingDay.value) return;
  if (!form.seller_sku.trim() || !form.reason.trim()) {
    formError.value = "请填写Seller SKU及事实依据。";
    return;
  }
  busy.value = true;
  formError.value = "";
  try {
    await addNurtureEvidence(evidenceDay.value.id, {
      version: evidenceDay.value.version,
      seller_sku: form.seller_sku.trim(),
      asin: form.asin.trim() || null,
      occurred_date: form.occurred_date,
      source: form.source,
      source_event_id: form.source_event_id.trim() || null,
      source_event_ref: form.source_event_ref || null,
      reason: form.reason.trim(),
      is_parent:
        form.parent_status === "UNKNOWN" ? null : form.parent_status === "YES",
      first_creation:
        form.creation_status === "UNKNOWN"
          ? null
          : form.creation_status === "YES",
      attachments: attachments.value
    });
    evidenceOpen.value = false;
    await load();
  } catch (e) {
    formError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
async function saveVerify() {
  if (!day.value || !form.reason.trim()) {
    formError.value = "请填写核验依据。";
    return;
  }
  if (
    form.decision === "VERIFIED" &&
    (form.parent_status !== "NO" || form.creation_status !== "YES")
  ) {
    formError.value =
      "请明确核实为非父体 SKU，且首次成功创建。无法确认时保留待核。";
    return;
  }
  busy.value = true;
  formError.value = "";
  try {
    const body = {
      version: day.value.version,
      evidence_id: ["VERIFIED", "REJECTED"].includes(form.decision)
        ? form.evidence_id || null
        : null,
      decision: form.decision,
      reason: form.reason.trim(),
      evidence: attachments.value,
      ...(form.decision === "VERIFIED"
        ? {
            is_parent:
              form.parent_status === "UNKNOWN"
                ? null
                : form.parent_status === "YES",
            first_creation:
              form.creation_status === "UNKNOWN"
                ? null
                : form.creation_status === "YES"
          }
        : {})
    };
    if (form.decision === "EXEMPT" && !verifyPreview.value) {
      verifyBody.value = body;
      verifyPreview.value = await previewNurtureVerification(
        day.value.id,
        body
      );
      return;
    }
    await verifyNurtureDay(
      day.value.id,
      verifyPreview.value
        ? {
            ...verifyBody.value,
            preview_token: verifyPreview.value.preview_token
          }
        : body
    );
    verifyOpen.value = false;
    await load();
  } catch (e) {
    formError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
function openEvent(action: string) {
  eventAction.value = action;
  eventTarget.value = undefined;
  eventOpen.value = true;
}
function useCandidate(item: LifecycleEvent) {
  if (item.type === "SHIPMENT_DISPATCHED") {
    eventAction.value =
      item.evidence_status === "VERIFIED" ? "FIRST_SHIPMENT" : "VERIFY_EVENT";
    eventTarget.value = item;
    eventOpen.value = true;
    return;
  }
  ++evidenceSequence;
  resolvingDay.value = false;
  Object.assign(form, {
    seller_sku: String(item.payload?.seller_sku || ""),
    asin: String(item.payload?.asin || ""),
    occurred_date: "",
    source: "manual",
    source_event_id: "",
    source_event_ref: item.id,
    parent_status: "UNKNOWN",
    creation_status: "UNKNOWN",
    reason: ""
  });
  evidenceDay.value = undefined;
  attachments.value = [];
  formError.value = "";
  evidenceOpen.value = true;
}
async function resolveEvidenceDay() {
  if (!evidenceOpen.value) return;
  const seq = ++evidenceSequence;
  evidenceDay.value = undefined;
  attachments.value = [];
  formError.value = "";
  resolvingDay.value = false;
  if (!form.occurred_date) return;
  resolvingDay.value = true;
  try {
    const data = await getNurtureDays({
      shop: props.shopId,
      from: form.occurred_date,
      to: form.occurred_date
    });
    if (seq !== evidenceSequence) return;
    evidenceDay.value = data.items.find(x => x.date === form.occurred_date);
    if (!evidenceDay.value)
      formError.value =
        "该真实日期没有正式日台账，请先核对养店起止和规则状态。";
  } catch (e) {
    if (seq === evidenceSequence) formError.value = errorText(e);
  } finally {
    if (seq === evidenceSequence) resolvingDay.value = false;
  }
}
async function moreCandidates() {
  if (!result.value?.source_candidates?.next_cursor || loading.value) return;
  loading.value = true;
  const seq = sequence;
  try {
    const next = await getNurtureDays({
      shop: props.shopId,
      from: month.value ? `${month.value}-01` : undefined,
      to: month.value ? nurtureMonthEnd(month.value) : undefined,
      candidate_cursor: result.value.source_candidates.next_cursor
    });
    if (seq !== sequence || !result.value.source_candidates) return;
    result.value.source_candidates.items.push(
      ...(next.source_candidates?.items || [])
    );
    result.value.source_candidates.next_cursor =
      next.source_candidates?.next_cursor || null;
  } catch (e) {
    if (seq === sequence) error.value = errorText(e);
  } finally {
    if (seq === sequence) loading.value = false;
  }
}
watch(
  [() => props.shopId, () => route.query.nurture_month],
  ([nextShop, nextMonth], previous) => {
    // Selecting a date also records the default month in the URL; no re-fetch is needed.
    if (
      nextShop === previous?.[0] &&
      result.value &&
      validNurtureMonth(nextMonth) === loadedMonth
    )
      return;
    ++evidenceSequence;
    evidenceOpen.value = false;
    evidenceDay.value = undefined;
    resolvingDay.value = false;
    verifyOpen.value = false;
    eventOpen.value = false;
    load();
  },
  { immediate: true }
);
</script>
<template>
  <div class="sl-stack">
    <SectionCard
      title="新店养店"
      :subtitle="
        isExistingShop
          ? '养店仅适用于新店，老店无需执行。'
          : '自然日每天新建 1 个链接，周末也要做；首次实际发货当天起结束养店。'
      "
    >
      <template
        v-if="shop?.nurture?.new_shop_confirmed && shop.capabilities?.manage"
        #extra
      >
        <el-button
          class="studio-ghost"
          @click="
            openEvent(
              shop.nurture.first_shipment_date
                ? 'CORRECT_FIRST_SHIPMENT'
                : 'FIRST_SHIPMENT'
            )
          "
          >{{
            shop.nurture.first_shipment_date
              ? "更正首次发货"
              : "登记首次实际发货"
          }}</el-button
        >
      </template>
      <div class="sl-actions">
        <StorePicker v-model="chosen" stage="NURTURING" /><el-date-picker
          v-if="!isExistingShop"
          v-model="month"
          type="month"
          value-format="YYYY-MM"
          aria-label="养店月份"
          placeholder="查看月份"
          :disabled="!shopId"
          :clearable="false"
        /><el-button
          v-if="!isExistingShop"
          class="studio-ghost"
          :loading="loading"
          :disabled="!shopId"
          @click="load"
          >刷新记录</el-button
        >
      </div>
      <div
        v-if="shop?.nurture?.new_shop_confirmed"
        class="sl-nurture-facts sl-muted"
      >
        <span>负责人：{{ shop.owner_name || "待分配" }}</span>
        <span>养店开始：{{ shop.nurture.start_date || "尚未核验" }}</span>
        <span
          >首次实际发货：{{
            shop.nurture.first_shipment_date || "尚未核验"
          }}</span
        >
      </div>
      <details v-if="!isExistingShop" class="sl-nurture-rule sl-muted">
        <summary>查看统计口径</summary>
        <p>
          按北京时间自然日统计，从交接当天开始。只计同一店铺首次创建成功的非父体
          Seller
          SKU；重复提交、修改链接不计。今天、豁免日和养店周期外日期不计入完成率。当前北京日期：{{
            result?.today || "待核实"
          }}。
        </p>
      </details>
    </SectionCard>
    <NoticeBar
      v-if="error"
      tone="danger"
      title="养店记录读取失败"
      :description="error"
    />
    <EmptyState v-if="!shopId" title="选择养店中的新店" />
    <NoticeBar
      v-if="isExistingShop"
      tone="info"
      title="老店无需养店"
      description="该店的经营记录可在“经营周期”查看。"
    />
    <NoticeBar
      v-if="shop?.nurture?.new_shop_confirmed && result && !result.rules_enabled"
      title="养店规则尚未确认启用"
      :description="
        result.reason || '仅保存候选事实，不生成应执行日或计算完成率。'
      "
      ><template v-if="shop.capabilities?.record" #actions
        ><el-button
          class="studio-primary"
          @click="openEvent('NURTURE_EVIDENCE')"
          >登记候选证据</el-button
        ></template
      ></NoticeBar
    >
    <NoticeBar
      v-if="!isExistingShop && shop && !shop.nurture?.new_shop_confirmed"
      tone="info"
      title="该店未确认进入新店养店周期"
      description="不会把老店纳入考核。管理者可在店铺详情核验实际交接和新店身份。"
    />
    <MetricGrid
      v-if="result?.rules_enabled && shop?.nurture?.new_shop_confirmed"
      ><MetricCard
        label="所选月已核实完成"
        :value="result.summary?.completed ?? '—'"
        unit="天"
        :caption="`所选月应完成 ${result.summary?.denominator ?? '—'} 天，不含今天与豁免日`" /><MetricCard
        label="所选月确认未完成"
        :value="missingDays ?? '—'"
        unit="天"
        caption="已核实漏做，不含记录尚待核对的日期" /><MetricCard
        label="所选月记录待核"
        :value="result.summary?.pending ?? '—'"
        unit="天"
        caption="尚未核实，不能判为漏做"
    /></MetricGrid>
    <SectionCard
      v-if="result?.rules_enabled && shop?.nurture?.new_shop_confirmed"
      v-loading="loading"
      :inert="loading"
      :title="monthTitle"
      subtitle="点击日期查看当日记录 · 北京时间"
      flush
    >
      <template #extra>
        <div class="sl-actions">
          <el-button
            class="studio-ghost"
            aria-label="上个月养店记录"
            @click="changeMonth(-1)"
            >上个月</el-button
          >
          <el-button
            class="studio-ghost"
            :disabled="month === defaultMonth"
            @click="month = defaultMonth"
            >回到本月</el-button
          >
          <el-button
            class="studio-ghost"
            aria-label="下个月养店记录"
            @click="changeMonth(1)"
            >下个月</el-button
          >
        </div>
      </template>
      <div class="sl-nurture-layout">
        <div class="sl-nurture-calendar">
          <div class="sl-nurture-week" aria-hidden="true">
            <span
              v-for="weekday in ['一', '二', '三', '四', '五', '六', '日']"
              :key="weekday"
              >{{ weekday }}</span
            >
          </div>
          <div class="sl-nurture-grid" :aria-label="`${monthTitle}养店日历`">
            <template
              v-for="(cell, index) in calendar"
              :key="cell?.date || index"
            >
              <button
                v-if="cell"
                type="button"
                class="sl-nurture-day"
                :data-status="stateFor(cell)"
                :class="{
                  active: selected === cell.date,
                  today: cell.date === result.today
                }"
                :aria-pressed="selected === cell.date"
                :aria-label="`${cell.date}${cell.date === result.today ? ' 今天' : ''} ${nurtureStateLabel(stateFor(cell))}${cell.record && nurtureHasTask(stateFor(cell)) ? ` 已核实${numberText(cell.record.verified_count)}个，目标${numberText(cell.record.target)}个` : ''}`"
                @click="selectDate(cell.date)"
              >
                <span class="sl-nurture-day-number"
                  >{{ cell.number
                  }}<span
                    v-if="cell.date === result.today"
                    class="sl-nurture-today"
                    >今天</span
                  ></span
                >
                <span class="sl-nurture-day-status" aria-hidden="true"
                  ><span class="sl-nurture-full-status">{{
                    nurtureStateLabel(stateFor(cell))
                  }}</span
                  ><span class="sl-nurture-compact-status">{{
                    nurtureCompactStateLabel(stateFor(cell))
                  }}</span></span
                >
                <span
                  v-if="
                    cell.record &&
                    (cell.record.verified_count != null || cell.record.target != null) &&
                    nurtureHasTask(stateFor(cell))
                  "
                  class="sl-nurture-day-count"
                  >{{ quantityText(cell.record.verified_count) }} /
                  {{ quantityText(cell.record.target, "个") }}</span
                >
              </button>
              <span v-else aria-hidden="true" />
            </template>
          </div>
          <div class="sl-nurture-legend sl-muted">
            <span><i class="completed" />已完成</span>
            <span><i class="missing" />确认未完成</span>
            <span><i class="pending" />待核 / 今日待做</span>
          </div>
          <p class="sl-muted sl-nurture-completion">
            所选月已核实完成率：{{
              result.summary?.denominator
                ? ratioText(
                    result.summary.completed / result.summary.denominator
                  )
                : "不适用"
            }}。未到日期、今天和豁免日不计入。
          </p>
        </div>
        <aside
          ref="evidencePanel"
          class="sl-nurture-evidence"
          aria-label="所选日期养店证据"
        >
          <div class="sl-nurture-evidence-head">
            <h4>
              {{ selected }}{{ selected === result.today ? " · 今天" : "" }}
            </h4>
            <StatusBadge :tone="nurtureStateTone(selectedState)">{{
              nurtureStateLabel(selectedState)
            }}</StatusBadge>
          </div>
          <div v-if="day" class="sl-stack">
            <p v-if="selectedHasTask" class="sl-muted">
              <template v-if="day.verified_count != null">
                已核实 {{ quantityText(day.verified_count, "个") }}
              </template>
              <template v-else>暂无已核实数量</template>
              / 当日目标 {{ quantityText(day.target, "个") }}
            </p>
            <p v-else class="sl-muted">{{ noRecordReason }}</p>
            <div v-if="selectedCanRecord" class="sl-actions">
              <el-button
                class="studio-primary"
                :disabled="!result.capabilities?.record"
                @click="evidence"
                >{{
                  selectedState === "EXEMPT" ? "补充实际记录" : "登记新建链接"
                }}</el-button
              ><el-button
                v-if="result.capabilities?.manage"
                class="studio-ghost"
                @click="verify"
                >{{
                  selectedState === "EXEMPT" ? "重新核验" : "核验记录"
                }}</el-button
              >
            </div>
            <div
              v-for="item in day.evidence"
              :key="item.id"
              class="sl-list-row"
            >
              <strong>{{ item.seller_sku || item.sku || "SKU待核" }}</strong>
              <div>
                {{ item.occurred_date || item.occurred_at || "实际日期待核" }} ·
                {{ nurtureSourceLabel(item.source) }}
              </div>
              <StatusBadge :tone="tone(item.status)">{{
                label(item.status)
              }}</StatusBadge>
              <p class="sl-muted">{{ item.reason }}</p>
            </div>
            <p v-if="!day.evidence.length" class="sl-muted">
              暂无数据
            </p>
            <p v-if="selectedHasTask" class="sl-muted">
              补登请填写实际创建日期；记录核实后计入该日。
            </p>
          </div>
          <p v-else class="sl-muted">{{ noRecordReason }}</p>
        </aside>
      </div>
    </SectionCard>
    <SectionCard
      v-if="
        shop?.nurture?.new_shop_confirmed &&
        result?.source_candidates?.items.length
      "
    >
      <details class="sl-nurture-candidates">
        <summary>
          待核对的自动来源记录（{{ result.source_candidates.items.length
          }}{{ result.source_candidates.next_cursor ? "+" : "" }} 条）
        </summary>
        <p class="sl-muted">
          来源记录不等于首次创建或实际发出，请按实际日期登记并核验。
        </p>
        <div
          v-for="item in result.source_candidates.items"
          :key="item.id"
          class="sl-list-row"
        >
          <div class="sl-actions">
            <strong>{{
              item.payload?.seller_sku ||
              item.payload?.shipment_id ||
              label(item.type)
            }}</strong>
            <StatusBadge :tone="tone(item.evidence_status)">{{
              label(item.evidence_status)
            }}</StatusBadge>
            <el-button
              v-if="
                item.type !== 'SHIPMENT_DISPATCHED'
                  ? result.capabilities?.record
                  : result.capabilities?.manage
              "
              class="studio-ghost"
              :disabled="
                item.type !== 'SHIPMENT_DISPATCHED'
                  ? !result.rules_enabled
                  : item.evidence_status === 'VERIFIED' && !item.business_date
              "
              @click="useCandidate(item)"
              >{{
                item.type === "SHIPMENT_DISPATCHED"
                  ? item.evidence_status === "VERIFIED"
                    ? "选择作为首次发货依据"
                    : "查看并核验发货"
                  : "登记到真实创建日"
              }}</el-button
            >
          </div>
          <p class="sl-muted">
            {{ label(item.type) }} · {{ nurtureSourceLabel(item.source) }} ·
            {{
              item.business_date
                ? `北京时间日期 ${item.business_date}`
                : "真实北京时间日期待确认"
            }}
          </p>
          <p
            v-if="
              item.type === 'SHIPMENT_DISPATCHED' &&
              item.evidence_status === 'VERIFIED' &&
              !item.business_date
            "
            class="sl-muted"
          >
            北京实际发出日仍待核，须先更正来源时间，或凭独立交运单据手工核验首次发货。
          </p>
        </div>
        <div v-if="result.source_candidates.next_cursor" class="sl-actions">
          <el-button
            class="studio-ghost"
            :loading="loading"
            @click="moreCandidates"
            >继续查看候选</el-button
          >
        </div>
      </details>
    </SectionCard>
    <EventDrawer
      v-if="shop"
      v-model="eventOpen"
      :shop="shop"
      :initial-action="eventAction"
      :initial-event="eventTarget"
      @saved="load"
    />
    <el-drawer
      v-model="evidenceOpen"
      title="登记新建 Listing"
      class="studio-drawer"
      size="min(580px, calc(100vw - 24px))"
      append-to-body
      :show-close="!busy"
      ><div class="store-lifecycle sl-stack">
        <NoticeBar
          title="保存后等待管理者核实"
          description="请填写首次创建成功的非父体 Seller SKU。核实通过后，这条链接才计入当天任务。"
          tone="info"
        /><el-form label-position="top" :disabled="busy"
          ><el-form-item label="Seller SKU" required
            ><el-input
              v-model="form.seller_sku"
              maxlength="200" /></el-form-item
          ><el-form-item label="ASIN（可空）"
            ><el-input v-model="form.asin" /></el-form-item
          ><el-form-item label="实际发生日期" required
            ><el-date-picker
              v-model="form.occurred_date"
              type="date"
              value-format="YYYY-MM-DD"
              @change="resolveEvidenceDay" /></el-form-item
          ><el-form-item label="来源记录编号"
            ><el-input
              v-model="form.source_event_id"
              placeholder="提交回执 / 外部创建记录编号" /></el-form-item
          ><el-form-item label="是否父体SKU"
            ><el-select v-model="form.parent_status" aria-label="是否父体SKU"
              ><el-option label="待核验" value="UNKNOWN" /><el-option
                label="否，已核实为非父体SKU"
                value="NO" /><el-option
                label="是，父体SKU"
                value="YES" /></el-select></el-form-item
          ><el-form-item label="是否首次成功创建"
            ><el-select
              v-model="form.creation_status"
              aria-label="是否首次成功创建"
              ><el-option label="待核验" value="UNKNOWN" /><el-option
                label="是，有首次成功创建依据"
                value="YES" /><el-option
                label="否，重复提交或已有链接"
                value="NO" /></el-select></el-form-item
          ><el-form-item label="事实依据及补录原因" required
            ><el-input
              v-model="form.reason"
              type="textarea"
              maxlength="1000" /></el-form-item></el-form
        ><RecordAttachments
          v-if="evidenceDay"
          v-model="attachments"
          object-type="nurture_day"
          :object-id="evidenceDay.id"
          :version="evidenceDay.version"
          :disabled="busy"
          @busy="uploadBusy = $event"
        />
        <p class="sl-muted">
          无法确认时保留“待核验”。来源凭证须能证明该SKU首次成功创建，不能把默认选项当作事实。
        </p>
        <p v-if="form.source_event_ref" class="sl-muted">
          已引用自动来源候选。请填写真实北京时间创建日，不能把首次采集日当作创建日。
        </p>
        <p v-if="formError" class="sl-error" role="alert">{{ formError }}</p>
      </div>
      <template #footer
        ><el-button
          class="studio-ghost"
          :disabled="busy"
          @click="evidenceOpen = false"
          >取消</el-button
        ><el-button
          class="studio-primary"
          :loading="busy"
          :disabled="uploadBusy || resolvingDay || !evidenceDay"
          @click="saveEvidence"
          >保存待核证据</el-button
        ></template
      ></el-drawer
    >
    <el-drawer
      v-model="verifyOpen"
      title="核验当日记录"
      class="studio-drawer"
      size="min(540px, calc(100vw - 24px))"
      append-to-body
      :show-close="!busy"
      ><div class="store-lifecycle sl-stack">
        <NoticeBar
          v-if="verifyPreview"
          title="豁免影响已预览"
          :description="`影响日期：${verifyPreview.affected_dates?.join('、') || day?.date}；确认后将调整应执行日分母。`"
        /><el-form label-position="top" :disabled="busy || !!verifyPreview"
          ><el-form-item label="核验结论"
            ><el-select v-model="form.decision"
              ><el-option label="确认新建事实" value="VERIFIED" /><el-option
                label="拒绝此候选证据"
                value="REJECTED" /><el-option
                label="核实当日未完成"
                value="CONFIRM_MISSING" /><el-option
                label="核实不可操作例外"
                value="EXEMPT" /></el-select></el-form-item
          ><el-form-item
            v-if="['VERIFIED', 'REJECTED'].includes(form.decision)"
            label="选择证据"
            ><el-select
              v-model="form.evidence_id"
              @change="selectVerificationEvidence"
              ><el-option
                v-for="item in day?.evidence || []"
                :key="item.id"
                :value="item.id"
                :disabled="item.status !== 'PENDING'"
                :label="`${item.seller_sku || item.sku} · ${label(item.status)}`" /></el-select></el-form-item
          ><template
            v-if="form.decision === 'VERIFIED' && verificationEvidence && day"
          >
            <p class="sl-muted">
              原登记：{{
                verificationEvidence.is_parent == null
                  ? "父体属性待核"
                  : verificationEvidence.is_parent
                    ? "父体 SKU"
                    : "非父体 SKU"
              }}；{{
                verificationEvidence.first_creation == null
                  ? "是否首次创建待核"
                  : verificationEvidence.first_creation
                    ? "首次成功创建"
                    : "非首次创建"
              }}。补正前后事实、凭证及核验人会留存。
            </p>
            <el-form-item label="是否父体 SKU" required>
              <el-select
                v-model="form.parent_status"
                aria-label="核验是否父体 SKU"
              >
                <el-option label="尚未核实" value="UNKNOWN" />
                <el-option label="否，已核实为非父体 SKU" value="NO" />
                <el-option label="是，父体 SKU" value="YES" />
              </el-select>
            </el-form-item>
            <el-form-item label="是否首次成功创建" required>
              <el-select
                v-model="form.creation_status"
                aria-label="核验是否首次成功创建"
              >
                <el-option label="尚未核实" value="UNKNOWN" />
                <el-option label="是，已核实首次成功创建" value="YES" />
                <el-option label="否，重复提交或已有链接" value="NO" />
              </el-select>
            </el-form-item>
            <RecordAttachments
              v-if="verificationEvidence.attachments?.length"
              :model-value="verificationEvidence.attachments"
              object-type="nurture_day"
              :object-id="day.id"
              :version="day.version"
              read-only
            /> </template
          ><el-form-item label="核验依据" required
            ><el-input
              v-model="form.reason"
              type="textarea"
              maxlength="1000" /></el-form-item
        ></el-form>
        <p v-if="form.decision === 'VERIFIED'" class="sl-muted">
          确认新建至少需要一份凭证；可沿用原登记凭证，也可在此补充。
        </p>
        <RecordAttachments
          v-if="['VERIFIED', 'EXEMPT'].includes(form.decision) && day"
          v-model="attachments"
          object-type="nurture_day"
          :object-id="day.id"
          :version="day.version"
          :disabled="busy || !!verifyPreview"
          @busy="uploadBusy = $event"
        />
        <p class="sl-muted">
          周末本身不能作为豁免理由。来源缺失应留待核，不能强行判漏。
        </p>
        <p v-if="formError" class="sl-error" role="alert">{{ formError }}</p>
      </div>
      <template #footer
        ><el-button
          class="studio-ghost"
          :disabled="busy"
          @click="verifyOpen = false"
          >取消</el-button
        ><el-button
          class="studio-primary"
          :loading="busy"
          :disabled="uploadBusy"
          @click="saveVerify"
          >{{
            form.decision === "EXEMPT"
              ? verifyPreview
                ? "确认豁免并调整分母"
                : "预览豁免影响"
              : "保存核验结论"
          }}</el-button
        ></template
      ></el-drawer
    >
  </div>
</template>
<style scoped lang="scss">
.sl-nurture-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 24px;
  margin-top: 14px;
}
.sl-nurture-rule {
  margin-top: 10px;
}
.sl-nurture-rule summary,
.sl-nurture-candidates summary {
  cursor: pointer;
  font-size: var(--text-reading);
}
.sl-nurture-rule p {
  margin-top: 8px;
}
.sl-nurture-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) minmax(300px, 1fr);
  margin-top: 16px;
  border-top: 1px solid var(--line);
}
.sl-nurture-calendar,
.sl-nurture-evidence {
  min-width: 0;
  padding: 16px;
}
.sl-nurture-evidence {
  border-left: 1px solid var(--line);
  overflow-wrap: anywhere;
}
.sl-nurture-evidence-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 16px;
}
.sl-nurture-evidence-head h4 {
  margin: 0;
  color: var(--ink-strong);
  font-size: var(--text-md);
}
.sl-nurture-week,
.sl-nurture-grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 6px;
}
.sl-nurture-week {
  margin-bottom: 8px;
  color: var(--ink-muted);
  text-align: center;
  font-size: var(--text-reading);
}
.sl-nurture-day {
  min-width: 0;
  min-height: 88px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  padding: 10px 8px;
  border: 1px solid var(--line);
  border-radius: var(--radius-control);
  background: transparent;
  color: var(--ink-body);
  font: inherit;
  font-size: var(--text-reading);
  text-align: left;
  cursor: pointer;
  transition: border-color var(--motion-fast) var(--ease-out);
}
.sl-nurture-day-number {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.sl-nurture-today {
  font-weight: 400;
  color: var(--ink-muted);
}
.sl-nurture-day-status {
  line-height: 1.4;
  overflow-wrap: anywhere;
}
.sl-nurture-compact-status {
  display: none;
}
.sl-nurture-day-count {
  color: var(--ink-muted);
  font-variant-numeric: tabular-nums;
}
.sl-nurture-day[data-status="COMPLETED"] {
  color: var(--success-ink);
}
.sl-nurture-day[data-status="CONFIRMED_MISSING"] {
  color: var(--danger-ink);
  background: color-mix(in srgb, var(--danger) 12%, transparent);
}
.sl-nurture-day[data-status="PENDING_CONFIRMATION"],
.sl-nurture-day[data-status="PENDING_REVIEW"],
.sl-nurture-day[data-status="TODAY_PENDING"] {
  color: var(--warning-ink);
  background: color-mix(in srgb, var(--warning) 12%, transparent);
}
.sl-nurture-day[data-status="FUTURE"],
.sl-nurture-day[data-status="BEFORE_START"],
.sl-nurture-day[data-status="AFTER_SHIPMENT"],
.sl-nurture-day[data-status="NOT_APPLICABLE"] {
  color: var(--ink-muted);
  background: var(--surface-sunken);
}
.sl-nurture-day:hover {
  border-color: var(--line-strong);
}
.sl-nurture-day.active {
  border-color: var(--brand-600);
  box-shadow: inset 0 0 0 1px var(--brand-600);
}
.sl-nurture-day:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.sl-nurture-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin-top: 16px;
}
.sl-nurture-legend span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.sl-nurture-legend i {
  width: 8px;
  height: 8px;
  border-radius: var(--radius-pill);
}
.sl-nurture-legend .completed {
  background: var(--success);
}
.sl-nurture-legend .missing {
  background: var(--danger);
}
.sl-nurture-legend .pending {
  background: var(--warning);
}
.sl-nurture-completion {
  margin-top: 8px;
}
@media (max-width: 1100px) {
  .sl-nurture-layout {
    grid-template-columns: minmax(0, 1fr);
  }
  .sl-nurture-evidence {
    border-left: 0;
    border-top: 1px solid var(--line);
  }
}
@media (max-width: 760px) {
  .sl-nurture-calendar,
  .sl-nurture-evidence {
    padding: 12px;
  }
  .sl-nurture-week,
  .sl-nurture-grid {
    gap: 4px;
  }
  .sl-nurture-day {
    padding: 8px 4px;
    min-height: 64px;
  }
  .sl-nurture-day-count,
  .sl-nurture-full-status,
  .sl-nurture-today {
    display: none;
  }
  .sl-nurture-compact-status {
    display: inline;
    white-space: nowrap;
  }
  .sl-nurture-day.today .sl-nurture-day-number {
    color: var(--brand-ink);
  }
}
</style>

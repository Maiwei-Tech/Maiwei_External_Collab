<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { Refresh } from "@element-plus/icons-vue";
import { ElMessageBox } from "element-plus";
import * as api from "@/api/ops-opening";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import ForecastComparison from "./ForecastComparison.vue";
import ArtworkCapacityPanel from "./ArtworkCapacityPanel.vue";
import ProductProgressPanel from "./ProductProgressPanel.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import { useUserStoreHook } from "@/store/modules/user";
import { requestGate } from "./logic.mjs";

const props = defineProps<{ context: api.OpeningContext }>();
const user = useUserStoreHook();
const selectedScope = ref<api.ArtworkSupplyScope>(
  props.context.can_view_team ? "team" : "mine"
);
const scopeOptions = [
  { label: "团队范围", value: "team" },
  { label: "本人范围", value: "mine" }
] as const;
const scope = computed(() =>
  props.context.can_view_team ? selectedScope.value : "mine"
);
const demandInput = ref("");
const demandError = ref("");
const appliedDemand = ref<number>();
const report = ref<api.ArtworkSupplyReport>();
const busy = ref(false);
const traceBusy = ref(false);
const traceFeedback = ref("");
const traceOffer = computed(() => report.value?.trace_refresh);
const traceCount = computed(() =>
  Math.min(traceOffer.value?.eligible ?? 0, traceOffer.value?.limit ?? 0)
);
const canRefreshTrace = computed(
  () =>
    traceOffer.value?.configured &&
    traceOffer.value.can_refresh &&
    traceCount.value > 0
);
const error = ref("");
const gate = requestGate();
let controller: AbortController | undefined;
const forecast = computed(() => report.value?.forecast);
const flow = computed(() => forecast.value?.procurement_flow);
const queriedTime = computed(() => {
  if (!report.value?.queried_at) return "";
  const stamp = new Date(report.value.queried_at);
  return Number.isNaN(stamp.getTime())
    ? ""
    : stamp.toLocaleTimeString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23"
      });
});
const week = computed(() => forecast.value?.week_pipeline);
const today = computed(() => week.value?.as_of);
const number = (value: number | null | undefined) =>
  value == null ? "待核实" : value.toLocaleString("zh-CN");
const weekAdds = computed(() => {
  const p = week.value;
  return p?.ready_now == null || p.expected_ready == null
    ? null
    : p.ready_now + p.expected_ready;
});
function sumDatedArrivals(
  days: api.ArtworkForecastDay[],
  key: "expected" | "inferred_expected"
) {
  let total = 0;
  if (!days.length) return null;
  for (const day of days) {
    const value = day[key];
    if (value == null) return null;
    total += value;
  }
  return total;
}
const windows = computed(() => {
  const w = week.value;
  if (!w || !w.next_week || !w.this_week_sources) return [];
  const next = w.next_week;
  return [
    {
      label: "本周已能排期的新增",
      start: w.as_of,
      end: w.week_end,
      added: weekAdds.value,
      sources: w.this_week_sources,
      days: w.daily
    },
    {
      label: "下周已能排期的新增",
      start: next.week_start,
      end: next.week_end,
      added: next.new_submissions,
      sources: next,
      days: next.daily
    }
  ].map(period => {
    const promised = sumDatedArrivals(period.days, "expected");
    const inferred = sumDatedArrivals(period.days, "inferred_expected");
    return {
      ...period,
      promised,
      inferred,
      arrivals:
        promised == null || inferred == null ? null : promised + inferred,
      dates: period.days.filter(day => day.ready != null && day.ready > 0)
    };
  });
});
const windowMaximum = computed(() =>
  Math.max(1, ...windows.value.map(period => period.added ?? 0))
);
const datedEvents: {
  key: "requested" | "ordered" | "received" | "submitted";
  label: string;
}[] = [
  { key: "requested", label: "发起采购" },
  { key: "ordered", label: "采购下单" },
  { key: "received", label: "实际到货" },
  { key: "submitted", label: "提交作图" }
];
const eventRows: { key: api.WeekArtworkEvent; label: string }[] = [
  { key: "opened", label: "运营开品" },
  ...datedEvents,
  { key: "expected", label: "按采购交期预计" },
  { key: "inferred_expected", label: "按物流轨迹预计" }
];
const dailyMax = computed(() =>
  Math.max(
    1,
    ...(week.value?.daily ?? []).flatMap(day =>
      eventRows.map(event => day[event.key] ?? 0)
    )
  )
);
function dayLabel(date: string) {
  return date.slice(5) + (date === today.value ? " 今天" : "");
}
async function load() {
  controller?.abort();
  controller = new AbortController();
  const ticket = gate.next();
  report.value = undefined;
  traceFeedback.value = "";
  error.value = "";
  busy.value = true;
  try {
    const result = await api.openingArtworkSupply(
      scope.value,
      appliedDemand.value,
      controller.signal
    );
    if (gate.current(ticket)) report.value = result;
  } catch (reason) {
    if (!gate.current(ticket)) return;
    const response = (
      reason as { response?: { status?: number; data?: { detail?: unknown } } }
    )?.response;
    const detail = response?.data?.detail;
    error.value =
      response?.status === 403
        ? "当前账号无权查看这个范围"
        : typeof detail === "string"
          ? detail
          : "作图供给数据暂时无法读取，请稍后重试。";
  } finally {
    if (gate.current(ticket)) busy.value = false;
  }
}

async function refreshTrace() {
  if (
    traceBusy.value ||
    !report.value?.week_start ||
    !canRefreshTrace.value ||
    busy.value
  )
    return;
  const selectedReport = report.value;
  const limit = traceCount.value;
  const ticket = gate.next();
  traceBusy.value = true;
  try {
    try {
      await ElMessageBox.confirm(
        `本次最多查询 ${number(limit)} 个运单，可能消耗物流查询额度。`,
        "更新这批物流",
        {
          confirmButtonText: "确认查询",
          cancelButtonText: "取消",
          type: "warning"
        }
      );
    } catch {
      return;
    }
    if (
      !gate.current(ticket) ||
      report.value !== selectedReport ||
      !canRefreshTrace.value
    )
      return;
    traceFeedback.value = "";
    try {
      const result = await api.refreshOpeningArtworkLogistics({
        scope: selectedReport.scope,
        weekly_demand: appliedDemand.value,
        week_start: selectedReport.week_start,
        max_queries: limit
      });
      if (gate.current(ticket)) {
        report.value = result;
        traceFeedback.value =
          result.trace_refresh?.message || "已读取更新后的物流记录和预测。";
      }
    } catch (reason) {
      if (!gate.current(ticket)) return;
      const response = (
        reason as {
          response?: { status?: number; data?: { detail?: unknown } };
        }
      )?.response;
      const details = response?.data?.detail;
      traceFeedback.value =
        response?.status === 409
          ? "当前物流候选或周次已改变。请点击「刷新」重新查看。"
          : typeof details === "string"
            ? details
            : "未取得物流查询结果。可点击「刷新」读取当前记录。";
    }
  } finally {
    traceBusy.value = false;
  }
}

function applyDemand() {
  const value = demandInput.value.trim();
  if (
    value &&
    (!/^\d+$/.test(value) || Number(value) < 1 || Number(value) > 10000)
  ) {
    demandError.value = "请输入 1 至 10000 的整数";
    return;
  }
  demandError.value = "";
  appliedDemand.value = value ? Number(value) : undefined;
}
function resetDemand() {
  demandInput.value = "";
  demandError.value = "";
  appliedDemand.value = undefined;
}
watch(
  [scope, appliedDemand, () => props.context.user_id, () => user.username],
  load,
  { immediate: true, flush: "sync" }
);
onBeforeUnmount(() => {
  gate.cancel();
  controller?.abort();
});
</script>
<template>
  <section class="supply-panel" aria-label="本周铺货作图供给">
    <div class="supply-toolbar">
      <SegmentedControl
        v-if="context.can_view_team"
        v-model="selectedScope"
        :options="scopeOptions"
        aria-label="人员范围"
      />
      <span v-else>本人范围</span><span>铺货 · 本周开品 · 按 SKU 去重</span>
      <div class="toolbar-actions">
        <el-button
          v-if="canRefreshTrace"
          class="studio-ghost"
          :loading="traceBusy"
          @click="refreshTrace"
          >更新这批物流</el-button
        >
        <el-button
          :icon="Refresh"
          class="studio-ghost"
          :loading="busy"
          :disabled="traceBusy"
          @click="load"
          >刷新</el-button
        >
      </div>
    </div>
    <p v-if="traceFeedback" role="status" class="supply-note">
      {{ traceFeedback }}
    </p>
    <p v-if="busy" class="supply-note" role="status">
      正在读取本周开品及其采购和收货记录…
    </p>
    <NoticeBar v-else-if="error" tone="danger" :title="error" />
    <template v-else-if="report">
      <ArtworkCapacityPanel
        v-if="scope === 'team' && report.scope === 'team' && forecast?.artwork_capacity"
        :capacity="forecast.artwork_capacity"
        :as-of="report.as_of + (queriedTime ? ' ' + queriedTime + '（北京时间）' : '')"
      />
      <NoticeBar
        v-if="report.source_status === 'partial'"
        tone="warning"
        :title="report.source_message"
      />
      <EmptyState
        v-if="!forecast || !week || !flow"
        :title="
          report.source_status === 'unavailable'
            ? '暂时读不到本周开品或采购记录'
            : !forecast
              ? report.source_message || '本周暂无开品记录'
              : '暂未取得本周开品明细，请刷新'
        "
        :description="
          report.source_status === 'unavailable'
            ? report.source_message
            : undefined
        "
      />
      <template v-else>
        <SectionCard
          class="week-card"
          variant="strong"
          title="本周开的品，采购到哪一步"
          :subtitle="
            week.week_start +
            ' 至 ' +
            week.week_end +
            ' · 截至 ' +
            week.as_of +
            (queriedTime ? ' ' + queriedTime + '（北京时间）' : '')
          "
        >
          <dl class="week-stages">
            <div>
              <dt>本周开品</dt>
              <dd>{{ number(forecast.counts.opened) }}</dd>
            </div>
            <div>
              <dt>已发起采购</dt>
              <dd>{{ number(flow.requested) }}</dd>
              <small>{{
                flow.awaiting_order == null
                  ? "采购计划尚未核全"
                  : "仅有计划记录 " + number(flow.awaiting_order) + " 个"
              }}</small>
            </div>
            <div>
              <dt>已下采购单</dt>
              <dd>{{ number(flow.ordered) }}</dd>
              <small
                >{{
                  flow.not_arrived == null
                    ? "未到货数待核"
                    : "其中未到货 " + number(flow.not_arrived) + " 个"
                }}<template v-if="flow.partial">
                  · 未到齐 {{ number(flow.partial) }}</template
                ><template v-if="flow.unknown">
                  · 到货未确认 {{ number(flow.unknown) }} 个</template
                ></small
              >
            </div>
            <div>
              <dt>已实际到货</dt>
              <dd>{{ number(flow.received) }}</dd>
              <small>组合品至少齐一套</small>
            </div>
            <div>
              <dt>到货待确认作图</dt>
              <dd>{{ number(flow.ready) }}</dd>
              <small>运营确认需要后可提图</small>
            </div>
          </dl>
          <div class="summary-block">
            <h3>本周这批新品，按预计可提日期分周</h3>
            <p>
              本周已实际提交
              <strong>{{ number(week.submitted) }} 个</strong
              >，可先提图后采购。这批商品当前制作中
              <b>{{ number(forecast.counts.in_progress) }} 个</b>，已交付
              <b>{{ number(forecast.counts.delivered) }} 个</b>。
            </p>
            <div v-if="windows.length" class="window-pair">
              <section
                v-for="period in windows"
                :key="period.start"
                class="window-item"
                :aria-label="period.label"
              >
                <h4>
                  {{ period.label }}
                  <span
                    >{{ period.start.slice(5) }} 至
                    {{ period.end.slice(5) }}</span
                  >
                </h4>
                <div class="window-value">
                  {{ number(period.added) }}
                  <small v-if="period.added != null">个 SKU</small>
                </div>
                <div
                  v-if="period.added != null"
                  class="window-track"
                  aria-hidden="true"
                >
                  <i
                    :style="{
                      width: (period.added / windowMaximum) * 100 + '%'
                    }"
                  />
                </div>
                <p v-if="period.arrivals != null && period.arrivals > 0">
                  预计到货 <b>{{ number(period.arrivals) }}</b> 个，采购明确交期
                  {{ number(period.promised) }} 个，按物流轨迹预计
                  {{ number(period.inferred) }} 个。
                </p>
                <p v-if="period.dates.length">
                  预计可提日期
                  <span
                    v-for="day in period.dates"
                    :key="day.date"
                    class="ready-date"
                    ><time :datetime="day.date">{{ day.date.slice(5) }}</time
                    >（{{ number(day.ready) }} 个）</span
                  >
                </p>
                <p v-else-if="period.added == null" class="supply-note">
                  可提日期待核实
                </p>
              </section>
            </div>
            <p v-else class="supply-note">暂未取得两周排期，刷新后再查看。</p>
            <p v-if="(week.no_eta ?? 0) > 0" class="week-followup">
              <b>另有 {{ number(week.no_eta) }} 个待提商品尚不能排期。</b>
              {{ week.no_eta_note || "暂无可用到货日期。" }}
            </p>
            <p v-else-if="week.no_eta == null" class="supply-note">
              缺少可用到货日期的商品数量待核实。
            </p>
            <p v-if="(week.actionable_unknown ?? 0) > 0">
              另有
              {{ number(week.actionable_unknown) }}
              个待提商品的收货、作图或逾期情况需要跟进。
            </p>
            <ForecastComparison
              v-if="week.target != null"
              title="仅比较本周已提交及预计新增与填写的目标"
              actual-label="本周可供"
              reference-label="本周目标"
              :actual="week.possible_total"
              :reference="week.target"
              :maximum="Math.max(1, week.possible_total ?? 0, week.target)"
              :comparable="week.gap != null"
            />

          </div>
          <details class="detail-block daily-detail">
            <summary>本周每日进度</summary>
            <div class="date-heading">
              <span
                >同一批商品，按各环节发生日计。待提商品的采购交期与物流估期分列。</span
              >
            </div>
            <el-table
              :data="eventRows"
              class="studio-table"
              size="small"
              aria-label="本周开品采购与到货按日汇总"
            >
              <el-table-column
                prop="label"
                label="环节 / 日期"
                width="124"
                fixed
              />
              <el-table-column
                v-for="day in week.daily"
                :key="day.date"
                :label="dayLabel(day.date)"
                min-width="84"
                align="right"
              >
                <template #default="{ row }">
                  <template
                    v-if="
                      row.key !== 'expected' &&
                      row.key !== 'inferred_expected' &&
                      day.date > week.as_of
                    "
                    >—</template
                  >
                  <span v-else class="day-cell">
                    {{ number(day[row.key as api.WeekArtworkEvent]) }}
                    <i
                      v-if="(day[row.key as api.WeekArtworkEvent] ?? 0) > 0"
                      aria-hidden="true"
                      :style="{
                        width:
                          ((day[row.key as api.WeekArtworkEvent] ?? 0) /
                            dailyMax) *
                            100 +
                          '%'
                      }"
                    />
                  </span>
                </template>
              </el-table-column>
            </el-table>
            <p class="supply-note source">
              发起日取领星采购计划创建日，下单日取有效采购单，实到日取收货凭证，提交日取运营作图需求。没有日期的记录单列。
            </p>
          </details>
        </SectionCard>
        <details class="detail-block">
          <summary>查看采购明细和推算依据</summary>
          <div class="detail-body">
            <p v-if="flow.received != null">
              有效采购单 {{ number(flow.ordered) }} 个，其中已到货
              {{ number(flow.received) }}、未到货
              {{ number(flow.not_arrived) }}、部分到货
              {{ number(flow.partial) }}、到货状态待核
              {{ number(flow.unknown) }}。
            </p>
            <p v-else>收货凭证暂未核全，无法确定其中有多少已到或尚未到货。</p>
            <p v-if="flow.ready != null">
              已到货 {{ number(flow.received) }} − 已提交
              {{ number(flow.submitted) }} − 无需作图
              {{ number(flow.not_required) }} − 作图资料待核
              {{ number(flow.artwork_unknown) }} = 到货待确认
              {{ number(flow.ready) }} 个。
            </p>
            <p>
              本周新增按货到后预留
              {{ number(week.buffer_days) }} 个自然日准备资料估算。累计可提交 =
              周内已提交 + 现在已准备好 + 周内还能准备好。
            </p>
            <p>{{ week.note }}</p>
            <p
              v-for="basis in report.transit_basis ?? []"
              :key="basis.carrier + ':' + basis.stage"
            >
              {{ basis.carrier }} · {{ basis.stage }} · 参考
              {{ number(basis.samples) }} 个同阶段签收运单，平均
              {{ number(basis.mean_hours) }} 小时 · 涉及
              {{ number(basis.skus) }} 个 SKU。
            </p>
            <p
              v-if="(traceOffer?.eligible ?? 0) > 0 && !traceOffer?.configured"
            >
              本环境尚未配置物流查询，当前使用已同步或已缓存的轨迹。
            </p>
            <p v-for="period in windows" :key="period.start">
              {{ period.label }} {{ number(period.added) }} 个，按实收到货安排
              {{ number(period.sources.from_received) }} 个， 按采购交期安排
              {{ number(period.sources.from_promised) }} 个，按物流轨迹预计
              {{ number(period.sources.from_inferred) }} 个。
            </p>
            <p v-if="week.after_cutoff">
              有
              {{ number(week.after_cutoff) }} 个商品在本周截止前来不及完成准备。
            </p>
            <p v-if="week.unknown_skus?.length">
              待核对的 SKU 可先查
              {{ week.unknown_skus.slice(0, 3).join("、") }}。
            </p>
            <p>
              能确认已发起但没有计划创建日期的商品保留在累计数。下列无日期或日期不在本批统计窗口内的记录，未放入上方对应日期。
            </p>
            <el-table :data="datedEvents" size="small" class="studio-table">
              <el-table-column prop="label" label="环节" min-width="100" />
              <el-table-column
                label="没有确切日期"
                min-width="110"
                align="right"
                ><template #default="{ row }">{{
                  number(week.undated[row.key as keyof typeof week.undated])
                }}</template></el-table-column
              >
              <el-table-column
                label="日期在窗口外"
                min-width="110"
                align="right"
                ><template #default="{ row }">{{
                  number(week.outside[row.key as keyof typeof week.outside])
                }}</template></el-table-column
              >
            </el-table>
          </div>
        </details>
      </template>
    </template>
    <details class="detail-block">
      <summary>
        本周新品提图目标（SKU，选填）<span v-if="appliedDemand != null">
          · {{ number(appliedDemand) }} 个 SKU</span
        >
      </summary>
      <form class="scenario" @submit.prevent="applyDemand">
        <label for="artwork-weekly-demand">本周新品提图目标 SKU 数</label>
        <el-input
          id="artwork-weekly-demand"
          v-model="demandInput"
          inputmode="numeric"
          placeholder="填写本周目标"
          :aria-invalid="Boolean(demandError)"
          @input="demandError = ''"
        />
        <el-button native-type="submit" class="studio-ghost">测算</el-button>
        <el-button
          v-if="appliedDemand != null || demandInput"
          link
          @click="resetDemand"
          >清除目标</el-button
        >
        <span v-if="demandError" class="input-error" role="alert">{{
          demandError
        }}</span>
      </form>
    </details>
    <ProductProgressPanel :scope="scope" :user-id="context.user_id" />
  </section>
</template>
<style scoped lang="scss">
.supply-panel {
  display: grid;
  gap: 12px;
  min-width: 0;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.supply-toolbar,
.scenario,
.date-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 12px;
}
.supply-toolbar,
.supply-note,
.date-heading span {
  color: var(--ink-muted);
}
.toolbar-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-left: auto;
}
.week-stages {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px 22px;
  margin: 0 0 12px;
}
.week-stages > div {
  position: relative;
  min-width: 0;
}
.week-stages > div + div::before {
  content: "›";
  position: absolute;
  left: -16px;
  top: 2px;
  color: var(--ink-muted);
}
.week-stages dt,
.week-stages small,
.date-heading span {
  font-size: var(--text-reading);
}
.week-stages dd {
  margin: 2px 0;
  color: var(--ink-strong);
  font-size: var(--text-xl);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.week-stages small {
  color: var(--ink-muted);
}
.summary-block,
.date-heading {
  padding-top: 10px;
  border-top: 1px solid var(--line);
  margin-top: 12px;
}
.summary-block h3,
.date-heading h3 {
  margin: 0;
  color: var(--ink-strong);
  font-size: var(--text-base);
}
.summary-block h3 strong {
  font-size: var(--text-xl);
}
.summary-block p,
.source,
.detail-body p {
  margin: 4px 0 0;
  line-height: 1.6;
}
.summary-block :deep(.comparison) {
  max-width: 540px;
  margin-top: 8px;
}
.summary-block :deep(.comparison figcaption strong) {
  font-size: var(--text-lg);
}
.detail-block {
  min-width: 0;
  border-bottom: 1px solid var(--line);
}
.detail-block summary {
  padding: 4px 0 10px;
  cursor: pointer;
  font-weight: 500;
  color: var(--ink-strong);
}
.detail-body {
  display: grid;
  gap: 4px;
  padding-bottom: 12px;
}
.date-heading {
  margin-bottom: 5px;
}
.window-pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 32px;
  margin: 12px 0;
}
.window-item {
  min-width: 0;
}
.window-item h4 {
  display: flex;
  align-items: baseline;
  gap: 5px 10px;
  flex-wrap: wrap;
  margin: 0;
  color: var(--ink-strong);
  font-size: var(--text-base);
}
.window-item h4 span,
.window-value small {
  font-size: var(--text-reading);
  font-weight: 400;
  color: var(--ink-muted);
}
.window-value {
  font-variant-numeric: tabular-nums;
  font-size: var(--text-2xl);
  font-weight: 600;
  line-height: 1.3;
  color: var(--ink-strong);
}
.window-track {
  height: 5px;
  max-width: 100%;
  margin: 4px 0 7px;
  background: var(--line);
}
.window-track i {
  display: block;
  height: 100%;
  background: var(--bi-opening-records);
}
.ready-date {
  display: inline-block;
  white-space: nowrap;
}
.day-cell {
  position: relative;
  display: block;
  padding-bottom: 3px;
  font-variant-numeric: tabular-nums;
}
.day-cell i {
  position: absolute;
  left: 0;
  bottom: 0;
  height: 3px;
  background: var(--bi-opening-records);
}
.scenario {
  padding-bottom: 12px;
}
.scenario .el-input {
  width: 150px;
  max-width: 100%;
}
.scenario .el-button {
  margin-left: 0;
}
.input-error {
  color: var(--danger-ink);
}
.supply-panel :deep(.studio-table) {
  font-size: var(--text-reading);
}
@media (max-width: 760px) {
  .window-pair {
    grid-template-columns: 1fr;
  }
  .window-item + .window-item {
    padding-top: 8px;
    border-top: 1px solid var(--line);
  }
  .week-stages {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .week-stages > div:nth-child(odd)::before {
    content: none;
  }
  .week-stages > div:last-child {
    grid-column: span 2;
  }
}
</style>

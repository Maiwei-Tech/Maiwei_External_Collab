<script setup lang="ts">
import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  ref,
  watch
} from "vue";
import dayjs from "dayjs";
import "dayjs/locale/zh-cn";
import { ElConfigProvider } from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import { onBeforeRouteLeave } from "vue-router";
import { useUserStoreHook } from "@/store/modules/user";
import { userKey } from "@/utils/auth";
import { Download, Refresh } from "@element-plus/icons-vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  exportPayroll,
  generatePayroll,
  payrollContext,
  payrollReport,
  payrollReports,
  type PayrollContext,
  type PayrollDay,
  type PayrollReport
} from "@/api/warehouse-payroll";

defineOptions({ name: "WarehouseTempLaborWages" });

const context = ref<PayrollContext | null>(null);
const week = ref("");
const history = ref<PayrollReport[]>([]);
const report = ref<PayrollReport | null>(null);
const loading = ref(false);
const generating = ref(false);
const downloading = ref(false);
const error = ref("");
const pollError = ref("");
const search = ref("");
const pendingOnly = ref(false);
const account = useUserStoreHook();
const requestKey = computed(
  () => `warehouse-payroll-unconfirmed:${context.value?.user_id}`
);
const unconfirmed = ref<{ week_start: string; request_id: string } | null>(
  null
);
let active = true;
const canRetryUnconfirmed = ref(false);
let initialized = false;
let epoch = 0;
let controller: AbortController | null = null;
let timer: ReturnType<typeof setTimeout> | undefined;
let polls = 0;
let pollFailures = 0;

const isRunning = (value: PayrollReport | null) =>
  value?.status === "queued" || value?.status === "running";
const running = computed(() => isRunning(report.value));
const summary = computed(() => report.value?.result?.summary);
const employees = computed(() =>
  (report.value?.result?.employees || []).filter(
    row =>
      row.name.includes(search.value.trim()) &&
      (!pendingOnly.value || row.status === "pending")
  )
);
const dates = computed(() =>
  Array.from({ length: 7 }, (_, day) =>
    dayjs(report.value?.week_start || week.value)
      .add(day, "day")
      .format("YYYY-MM-DD")
  )
);
const progress = computed(() => {
  const value = report.value?.progress;
  return value?.total
    ? Math.min(100, Math.round((100 * value.completed) / value.total))
    : 0;
});
const statusLabels = {
  queued: "排队中",
  running: "正在计算",
  complete: "已完成",
  partial: "有待核实",
  failed: "生成失败"
};
const dayLabels: Record<PayrollDay["status"], string> = {
  calculated: "已计算",
  no_records: "无打卡",
  missing_punch: "缺卡待核实",
  source_error: "取数失败",
  invalid_record: "打卡异常",
  cross_day: "跨日待核实"
};
const number = (value: number | null | undefined) =>
  value == null
    ? "待核实"
    : value.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
const money = (value: number | null | undefined) =>
  value == null
    ? "待核实"
    : `¥${value.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const clock = (value: string) =>
  /^\d{2}:\d{2}/.test(value) ? value.slice(0, 5) : dayjs(value).format("HH:mm");
const dateLabel = (value: string) => dayjs(value).format("MM-DD");
const weekLabel = (value: string) =>
  `${value} 至 ${dayjs(value).add(6, "day").format("YYYY-MM-DD")}`;
const weekStart = (value: string | Date) => {
  const date = dayjs(value);
  return date.subtract((date.day() + 6) % 7, "day").format("YYYY-MM-DD");
};
const weekLocked = computed(() => generating.value || !!unconfirmed.value);
const unavailableWeek = (value: string | Date) =>
  !context.value || weekStart(value) > context.value.default_week_start;
const nextWeekUnavailable = computed(
  () => !week.value || unavailableWeek(dayjs(week.value).add(7, "day").toDate())
);
const messageOf = (cause: any) => {
  const detail = cause?.response?.data?.detail;
  return typeof detail === "string"
    ? detail
    : detail?.message || "请求未完成，请稍后刷新。";
};

function requestId() {
  // getRandomValues also works on the company's HTTP intranet origin.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, value =>
    value.toString(16).padStart(2, "0")
  ).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function remember(value: typeof unconfirmed.value) {
  unconfirmed.value = value;
  canRetryUnconfirmed.value = false;
  if (value) sessionStorage.setItem(requestKey.value, JSON.stringify(value));
  else sessionStorage.removeItem(requestKey.value);
}

function clearSensitiveState() {
  context.value = null;
  report.value = null;
  history.value = [];
  unconfirmed.value = null;
  canRetryUnconfirmed.value = false;
}

function showError(cause: any) {
  if ([401, 403].includes(cause?.response?.status)) clearSensitiveState();
  error.value = messageOf(cause);
}

function stop() {
  clearTimeout(timer);
  timer = undefined;
  controller?.abort();
  controller = null;
  epoch += 1;
}

function scope() {
  stop();
  controller = new AbortController();
  return { ticket: epoch, signal: controller.signal };
}

const current = (ticket: number) => active && epoch === ticket;

function accept(value: PayrollReport) {
  report.value = value;
  week.value = value.week_start;
  const index = history.value.findIndex(item => item.id === value.id);
  if (index >= 0) history.value[index] = value;
  else history.value.unshift(value);
}

function schedule(ticket: number) {
  if (!current(ticket) || !isRunning(report.value)) return;
  if (polls >= 200) {
    pollError.value = "任务仍在处理，已暂停自动刷新。可稍后刷新查看结果。";
    return;
  }
  timer = setTimeout(async () => {
    const id = report.value?.id;
    if (!current(ticket) || !id) return;
    polls += 1;
    try {
      const value = await payrollReport(id, controller?.signal);
      if (!current(ticket)) return;
      accept(value);
      pollError.value = "";
      pollFailures = 0;
    } catch (cause) {
      if (!current(ticket)) return;
      if ([401, 403].includes(cause?.response?.status)) {
        showError(cause);
        return;
      }
      pollFailures += 1;
      if (pollFailures >= 3) {
        pollError.value =
          "暂时无法获取进度，任务结果尚未确认。请刷新查看，勿重复生成。";
        return;
      }
    }
    schedule(ticket);
  }, 3000);
}

async function readWeek() {
  const { ticket, signal } = scope();
  loading.value = true;
  error.value = "";
  pollError.value = "";
  report.value = null;
  polls = pollFailures = 0;
  try {
    const [page, recent] = await Promise.all([
      payrollReports({ week_start: week.value }, signal),
      payrollReports({}, signal)
    ]);
    if (!current(ticket)) return;
    history.value = recent.items;
    const value = page.items[0]
      ? await payrollReport(page.items[0].id, signal)
      : null;
    if (!current(ticket)) return;
    if (value) accept(value);
    schedule(ticket);
  } catch (cause) {
    if (current(ticket)) showError(cause);
  } finally {
    if (current(ticket)) loading.value = false;
  }
}

async function selectReport(id: number, manual = true) {
  const { ticket, signal } = scope();
  loading.value = true;
  error.value = pollError.value = "";
  report.value = null;
  polls = pollFailures = 0;
  try {
    const value = await payrollReport(id, signal);
    if (!current(ticket)) return;
    accept(value);
    if (manual && value.week_start === unconfirmed.value?.week_start)
      remember(null);
    schedule(ticket);
  } catch (cause) {
    if (current(ticket)) showError(cause);
  } finally {
    if (current(ticket)) loading.value = false;
  }
}

function changeWeek(value: string) {
  if (!value || weekLocked.value || unavailableWeek(value)) return;
  const selected = weekStart(value);
  if (selected === week.value) return;
  week.value = selected;
  void readWeek();
}

function moveWeek(offset: number) {
  changeWeek(dayjs(week.value).add(offset, "week").format("YYYY-MM-DD"));
}

async function recover(ticket: number, signal?: AbortSignal) {
  const request = unconfirmed.value;
  if (!request) return;
  canRetryUnconfirmed.value = false;
  const exact = await payrollReports(
    { request_id: request.request_id },
    signal
  );
  if (!current(ticket)) return;
  let value = exact.items.find(item => item.request_id === request.request_id);
  if (!value) {
    const sameWeek = await payrollReports(
      { week_start: request.week_start },
      signal
    );
    if (!current(ticket)) return;
    history.value = [
      ...sameWeek.items,
      ...history.value.filter(
        item => !sameWeek.items.some(other => other.id === item.id)
      )
    ];
    canRetryUnconfirmed.value = sameWeek.items.length === 0;
    const ongoing = sameWeek.items.filter(isRunning);
    if (ongoing.length === 1) value = ongoing[0];
  }
  if (!value) return;
  const detail = await payrollReport(value.id, signal);
  if (!current(ticket)) return;
  accept(detail);
  remember(null);
  error.value = "";
  schedule(ticket);
}

async function refresh() {
  if (!unconfirmed.value) {
    if (report.value) return selectReport(report.value.id, false);
    return readWeek();
  }
  const { ticket, signal } = scope();
  loading.value = true;
  polls = pollFailures = 0;
  try {
    await recover(ticket, signal);
  } catch (cause) {
    if (current(ticket)) showError(cause);
  } finally {
    if (current(ticket)) loading.value = false;
  }
}

async function generate(retry = false) {
  if (
    generating.value ||
    loading.value ||
    (unconfirmed.value && !retry) ||
    (retry && (!unconfirmed.value || !canRetryUnconfirmed.value)) ||
    running.value ||
    !week.value ||
    unavailableWeek(week.value) ||
    !context.value?.configured
  )
    return;
  const { ticket, signal } = scope();
  generating.value = true;
  error.value = pollError.value = "";
  polls = pollFailures = 0;
  let submitted = false;
  try {
    const request = retry
      ? unconfirmed.value
      : { week_start: week.value, request_id: requestId() };
    // Persist before POST so closing/reopening the page cannot silently duplicate it.
    remember(request);
    submitted = true;
    const value = await generatePayroll(request);
    if (!current(ticket)) return;
    accept(value);
    remember(null);
    schedule(ticket);
  } catch (cause) {
    if (!current(ticket)) return;
    if (!submitted) {
      unconfirmed.value = null;
      error.value =
        "无法保存生成请求，请允许本站使用浏览器存储后重试。尚未提交任务。";
      return;
    }
    const status = cause?.response?.status;
    const notCreated =
      !retry &&
      [
        "WAREHOUSE_PAYROLL_NOT_CONFIGURED",
        "WAREHOUSE_PAYROLL_NOT_READY"
      ].includes(cause?.response?.data?.detail?.code);
    if (
      (status >= 400 && status < 500 && status !== 408 && status !== 409) ||
      notCreated
    ) {
      remember(null);
      showError(cause);
    } else {
      try {
        await recover(ticket, signal);
      } catch (readError) {
        // Keep the unresolved request and offer only a read-back, never another POST.
        if (current(ticket)) showError(readError);
      }
    }
  } finally {
    generating.value = false;
  }
}

async function download() {
  const value = report.value;
  if (!value?.result || isRunning(value) || downloading.value) return;
  const ticket = epoch;
  const userId = context.value?.user_id;
  downloading.value = true;
  error.value = "";
  try {
    const blob = await exportPayroll(value.id);
    if (!current(ticket) || userId !== context.value?.user_id) return;
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `临时工工资-${value.week_start}.xlsx`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (cause) {
    if (current(ticket)) showError(cause);
  } finally {
    downloading.value = false;
  }
}

async function initialize() {
  const { ticket, signal } = scope();
  clearSensitiveState();
  loading.value = true;
  error.value = "";
  try {
    const value = await payrollContext(signal);
    if (!current(ticket)) return;
    context.value = value;
    week.value = value.default_week_start;
    const saved = sessionStorage.getItem(requestKey.value);
    if (saved) {
      try {
        const pending = JSON.parse(saved);
        if (
          typeof pending.week_start === "string" &&
          typeof pending.request_id === "string"
        ) {
          unconfirmed.value = pending;
          week.value = pending.week_start;
        }
      } catch {
        /* A malformed local marker contains no report data. */
      }
    }
    initialized = true;
    await readWeek();
    if (unconfirmed.value && active) await refresh();
  } catch (cause) {
    if (current(ticket)) showError(cause);
  } finally {
    if (current(ticket)) loading.value = false;
  }
}

function accountChangedElsewhere(event: StorageEvent) {
  if (event.key !== userKey && event.key !== null) return;
  if (event.newValue && event.oldValue) {
    try {
      const previous = JSON.parse(event.oldValue)?.username;
      const next = JSON.parse(event.newValue)?.username;
      if (previous && previous === next) return;
    } catch {
      /* Unknown account changes must clear the sensitive view. */
    }
  }
  stop();
  clearSensitiveState();
  loading.value = false;
  error.value = "登录账号已变化，请刷新后重新验证访问权限。";
}

onMounted(() => {
  window.addEventListener("storage", accountChangedElsewhere);
  void initialize();
});
onDeactivated(() => {
  active = false;
  stop();
  clearSensitiveState();
});
onActivated(() => {
  active = true;
  if (initialized) void initialize();
});
onBeforeUnmount(() => {
  active = false;
  stop();
  window.removeEventListener("storage", accountChangedElsewhere);
});
onBeforeRouteLeave(() => {
  active = false;
  stop();
  clearSensitiveState();
});
watch(
  () => account.username,
  () => {
    stop();
    clearSensitiveState();
    if (active && account.username) void initialize();
  }
);
</script>

<template>
  <div class="payroll-page">
    <PageHeader title="临时工工资" subtitle="按周核算工时，展开核对每日打卡">
      <el-button
        :icon="Refresh"
        :loading="loading"
        :disabled="generating"
        @click="context ? refresh() : initialize()"
        >刷新</el-button
      >
    </PageHeader>

    <NoticeBar v-if="error" tone="danger" :title="error" />
    <NoticeBar
      v-if="context && !context.configured"
      title="考勤数据源尚未配置"
      description="请先完成数据源配置；已有周报仍可查看。"
    />
    <NoticeBar
      v-if="unconfirmed && !generating"
      title="生成请求结果尚未确认"
      :description="`${unconfirmed.week_start} 当周可能已开始计算。请刷新查回，或手动选择同周历史报告继续查看；不会自动重复生成。`"
    >
      <template #actions
        ><el-button :loading="loading" @click="refresh">查询生成结果</el-button
        ><el-button
          v-if="canRetryUnconfirmed && context?.configured"
          :disabled="loading"
          @click="generate(true)"
          >使用原编号重试生成</el-button
        ></template
      >
    </NoticeBar>

    <SectionCard v-if="context" title="周工资核算">
      <div class="payroll-toolbar">
        <label class="control-group"
          ><span>核算周</span>
          <ElConfigProvider :locale="zhCn">
            <el-date-picker
              :model-value="week"
              type="week"
              value-format="YYYY-MM-DD"
              :format="`[${weekLabel(week)}]`"
              :editable="false"
              :clearable="false"
              :disabled="weekLocked"
              :disabled-date="unavailableWeek"
              aria-label="选择核算周"
              @update:model-value="changeWeek"
            />
          </ElConfigProvider>
        </label>
        <div class="week-navigation">
          <el-button
            class="studio-ghost"
            :disabled="weekLocked || !week"
            @click="moveWeek(-1)"
            >上一周</el-button
          >
          <el-button
            class="studio-ghost"
            :disabled="weekLocked || nextWeekUnavailable"
            @click="moveWeek(1)"
            >下一周</el-button
          >
        </div>
        <div class="toolbar-actions">
          <el-button
            class="studio-primary"
            type="primary"
            :loading="generating"
            :disabled="
              !week ||
              unavailableWeek(week) ||
              loading ||
              running ||
              !!unconfirmed ||
              !context.configured
            "
            @click="generate()"
            >{{
              report?.result ? "重新生成所选周" : "生成所选周工资"
            }}</el-button
          >
          <el-button
            :icon="Download"
            :loading="downloading"
            :disabled="!report?.result || running || loading"
            @click="download"
            >下载 Excel</el-button
          >
        </div>
      </div>
      <p class="muted week-hint">
        每次仅核算所选自然周（周一至周日），共 7 天。只能生成已结束的完整周；
        {{ context.hourly_rate }} 元 / 小时。
      </p>
      <div class="history-row">
        <label class="control-group"
          ><span>历史记录</span>
          <el-select
            :model-value="report?.id"
            placeholder="选择已生成的周报"
            :disabled="generating || loading"
            aria-label="历史记录"
            @change="selectReport"
          >
            <el-option
              v-for="item in history"
              :key="item.id"
              :value="item.id"
              :label="`${weekLabel(item.week_start)} · ${statusLabels[item.status]} · 生成于 ${dayjs(item.created_at).format('MM-DD HH:mm')}`"
            />
          </el-select>
        </label>
        <span v-if="report" class="muted"
          >本次生成时间：
          {{ dayjs(report.created_at).format("YYYY-MM-DD HH:mm") }}</span
        >
      </div>
      <details class="rules">
        <summary>查看计时规则</summary>
        <div v-for="rule in context.rules" :key="rule.key" class="rule-row">
          <strong>{{ rule.label }}</strong
          ><span>{{ rule.date_range }}</span>
          <span v-for="period in rule.periods" :key="period.label"
            >{{ period.label }} {{ period.start }}—{{
              period.end || "末次打卡"
            }}</span
          >
        </div>
        <p>无打卡按现有规则计 0 工时；缺卡、异常或取数失败需核实，不计为 0。</p>
        <p>
          相邻 30
          分钟内打卡去重后取首末次，各时段按半小时向下取整，不足半小时不计。
        </p>
      </details>
    </SectionCard>

    <NoticeBar v-if="pollError" :title="pollError" />
    <SectionCard
      v-if="running"
      title="正在生成周报"
      :subtitle="`核算范围：${weekLabel(report.week_start)} · ${report.progress.message || '正在读取每日打卡并计算工时'}`"
    >
      <template #extra
        ><StatusBadge tone="brand">{{
          statusLabels[report.status]
        }}</StatusBadge></template
      >
      <el-progress :percentage="progress" />
      <p class="muted progress-copy">
        已处理 {{ report.progress.completed }} /
        {{ report.progress.total || "待确定" }} 人日。通常约 2
        分钟，可离开页面后从历史记录查看。
      </p>
    </SectionCard>
    <NoticeBar
      v-else-if="report?.status === 'failed'"
      tone="danger"
      :title="
        report.interrupted ? '任务已中断，未形成完整结果' : '周报生成失败'
      "
      :description="report.error || '可重新生成所选周工资；历史记录会保留。'"
    />

    <SectionCard
      v-if="report?.result"
      title="周工资明细"
      :subtitle="weekLabel(report.week_start)"
    >
      <template #extra
        ><StatusBadge
          :tone="report.status === 'partial' ? 'warning' : 'success'"
          >{{ statusLabels[report.status] }}</StatusBadge
        ></template
      >
      <MetricGrid plain>
        <MetricCard
          label="核算人数"
          :value="summary.employee_count"
          unit="人"
        />
        <MetricCard
          label="周工时"
          :value="number(summary.total_hours)"
          :caption="
            summary.total_hours == null
              ? `已算 ${number(summary.known_hours)} 小时`
              : '小时'
          "
        />
        <MetricCard
          label="周工资"
          :value="money(summary.total_wages)"
          :caption="
            summary.total_wages == null
              ? `已算 ${money(summary.known_wages)}，非最终总额`
              : `${report.result.hourly_rate} 元 / 小时`
          "
        />
        <MetricCard
          label="待核实"
          :value="summary.pending_employees"
          unit="人"
          :tone="summary.pending_employees ? 'warning' : 'default'"
          :caption="`${summary.pending_days} 个异常人日`"
        />
      </MetricGrid>
      <NoticeBar
        v-if="summary.pending_employees"
        title="含待核实记录，暂不能作为最终工资"
        description="展开员工可查看异常日期和原始打卡。补齐来源数据后重新生成。"
      />
      <div class="table-toolbar">
        <el-input
          v-model="search"
          placeholder="搜索姓名"
          aria-label="搜索姓名"
          clearable
        />
        <el-checkbox v-model="pendingOnly">只看待核实</el-checkbox>
        <span class="muted">每日单位：小时 · 展开查看原始打卡</span>
      </div>
      <el-table
        :data="employees"
        row-key="user_id"
        class="payroll-table"
        empty-text="没有匹配的员工"
        :max-height="620"
      >
        <el-table-column type="expand" width="42">
          <template #default="{ row }">
            <div class="daily-details">
              <strong>{{ row.name }} · 每日核对</strong>
              <NoticeBar
                v-if="row.name_error"
                title="姓名待核实"
                :description="row.name_error"
              />
              <div v-for="day in row.days" :key="day.date" class="daily-row">
                <div class="daily-date">
                  <strong>{{ dateLabel(day.date) }}</strong
                  ><StatusBadge
                    :tone="day.hours == null ? 'warning' : 'neutral'"
                    >{{ dayLabels[day.status] }}</StatusBadge
                  >
                </div>
                <div class="daily-source">
                  <div>
                    原始打卡：{{
                      day.punches.length ? day.punches.join("、") : "无"
                    }}
                  </div>
                  <div v-if="day.segments.length" class="muted">
                    分段：{{
                      day.segments
                        .map(
                          item =>
                            `${item.label} ${clock(item.start)}—${clock(item.end)}（${item.minutes} 分钟）`
                        )
                        .join("；")
                    }}
                  </div>
                  <div
                    v-if="day.message"
                    :class="day.hours == null ? 'pending-text' : 'muted'"
                  >
                    {{ day.message }}
                  </div>
                </div>
                <div class="daily-total">
                  {{ number(day.hours) }}{{ day.hours == null ? "" : " 小时"
                  }}<br />{{ money(day.wages) }}
                </div>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="name" label="姓名" min-width="100" fixed />
        <el-table-column
          v-for="(date, index) in dates"
          :key="date"
          :label="`${dateLabel(date)} 周${'一二三四五六日'[index]}`"
          min-width="100"
          align="right"
        >
          <template #default="{ row }"
            ><span
              :class="row.days[index]?.hours == null ? 'pending-text' : ''"
              >{{
                row.days[index]?.status === "no_records"
                  ? "0 · 无打卡"
                  : number(row.days[index]?.hours)
              }}</span
            ></template
          >
        </el-table-column>
        <el-table-column label="周工时" min-width="110" align="right"
          ><template #default="{ row }"
            ><strong>{{ number(row.total_hours) }}</strong
            ><span v-if="row.total_hours == null" class="cell-note"
              >已算 {{ number(row.known_hours) }}</span
            ></template
          ></el-table-column
        >
        <el-table-column label="周工资（元）" min-width="135" align="right"
          ><template #default="{ row }"
            ><strong :class="row.total_wages == null ? 'pending-text' : ''">{{
              money(row.total_wages)
            }}</strong
            ><span v-if="row.total_wages == null" class="cell-note"
              >已算 {{ money(row.known_wages) }}</span
            ></template
          ></el-table-column
        >
        <el-table-column label="状态" min-width="130"
          ><template #default="{ row }"
            ><StatusBadge
              :tone="row.status === 'pending' ? 'warning' : 'success'"
              >{{
                row.name_error
                  ? "姓名待核实"
                  : row.status === "pending"
                    ? `${row.pending_days.length} 天待核实`
                    : "已计算"
              }}</StatusBadge
            ></template
          ></el-table-column
        >
      </el-table>
    </SectionCard>
    <EmptyState
      v-else-if="loading && !running"
      title="正在读取周报"
      size="compact"
    />
    <EmptyState
      v-else-if="context && !report && !error && !unconfirmed"
      title="所选周还没有工资记录"
      description="选择完整一周后生成，可切换周次分别核算，历史记录会保留每次结果。"
      size="compact"
    />
  </div>
</template>

<style scoped lang="scss">
.payroll-page {
  display: grid;
  gap: 16px;
  min-width: 0;
  padding: 20px 24px;
  font-size: var(--text-reading);
  color: var(--ink-body);

  :deep(.portal-page-header) {
    margin-bottom: 0;
  }

  :deep(.el-table) {
    font-size: var(--text-reading);
  }

  :deep(.el-input__inner) {
    font-size: var(--text-reading);
  }
}

.payroll-toolbar,
.history-row,
.table-toolbar,
.toolbar-actions,
.week-navigation,
.control-group,
.rule-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 14px;
  align-items: center;
  min-width: 0;
}

.toolbar-actions,
.week-navigation {
  gap: 8px;
}

.toolbar-actions {
  margin-left: auto;
}

.toolbar-actions :deep(.el-button + .el-button),
.week-navigation :deep(.el-button + .el-button) {
  margin-left: 0;
}

.control-group {
  gap: 8px;
}

.control-group :deep(.el-date-editor) {
  width: 280px;
  max-width: 100%;
}

.week-hint {
  margin: 12px 0 0;
}

.history-row {
  margin-top: 14px;
}

.history-row :deep(.el-select) {
  width: 550px;
  max-width: 100%;
}

.muted,
.cell-note {
  color: var(--ink-muted);
}

.pending-text {
  color: var(--warning-ink);
}

.cell-note {
  display: block;
  font-size: var(--text-reading);
}

.rules {
  padding-top: 12px;
  margin-top: 16px;
  border-top: 1px solid var(--line);
}

.rules summary {
  color: var(--ink-muted);
  cursor: pointer;
}

.rules p,
.rule-row {
  margin-top: 10px;
}

.progress-copy {
  margin: 12px 0 0;
}

.table-toolbar {
  margin: 18px 0 12px;
}

.table-toolbar :deep(.el-input) {
  width: 200px;
}

.payroll-table {
  width: 100%;
}

.daily-details {
  min-width: 700px;
  padding: 16px 24px;
  background: var(--surface-sunken);
}

.daily-row {
  display: flex;
  gap: 20px;
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}

.daily-row:last-child {
  border-bottom: 0;
}

.daily-date {
  display: flex;
  flex: 0 0 180px;
  gap: 8px;
  align-items: flex-start;
}

.daily-source {
  flex: 1;
  line-height: 1.8;
  overflow-wrap: anywhere;
}

.daily-total {
  flex: 0 0 110px;
  font-variant-numeric: tabular-nums;
  text-align: right;
}

@media (width <= 640px) {
  .payroll-page {
    padding: 12px;
  }

  .toolbar-actions {
    margin-left: 0;
  }

  .history-row .control-group {
    width: 100%;
  }

  .history-row :deep(.el-select) {
    width: 100%;
  }
}
</style>

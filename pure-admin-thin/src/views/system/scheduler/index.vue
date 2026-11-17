<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import {
  listSchedulerJobRuns,
  listSchedulerJobs,
  runSchedulerJobNow,
  updateSchedulerJob,
  type JobSettingPayload,
  type SchedulerJobRunLog,
  type SchedulerJobRow,
  type SchedulerJobsResponse,
  type TriggerType
} from "@/api/scheduler-admin";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";

defineOptions({ name: "SystemScheduler" });

const IconRefresh = useRenderIcon("ph/arrow-clockwise");
const IconLog = useRenderIcon("ri/file-list-3-line");
const IconRun = useRenderIcon("ri/play-circle-line");
const IconQueue = useRenderIcon("ri/list-check-2");
const IconSetting = useRenderIcon("ph/gear");

const PRODUCT_OPS_LEGACY_JOB_ID = "product_ops_ai_scan";
const PRODUCT_OPS_REQUEST_JOB_ID = "product_ops_artwork_request_scan";

interface ProductOpsExtraForm {
  auto_ai_generate_enabled: boolean;
  request_trigger_enabled: boolean;
  request_trigger_since: string;
}

type SchedulerSettingForm = JobSettingPayload & {
  extra: ProductOpsExtraForm;
};

const loading = ref(false);
const saving = ref(false);
const jobs = ref<SchedulerJobRow[]>([]);
const scheduler = ref<SchedulerJobsResponse["scheduler"] | null>(null);
const drawerOpen = ref(false);
const editing = ref<SchedulerJobRow | null>(null);
const logDrawerOpen = ref(false);
const logLoading = ref(false);
const logJob = ref<SchedulerJobRow | null>(null);
const runLogs = ref<SchedulerJobRunLog[]>([]);
// 手动触发中的 job_id 集合(触发到本次执行结束,按钮保持 loading 防重复点)
const manualRunning = ref<Set<string>>(new Set());

const form = reactive<SchedulerSettingForm>({
  enabled: true,
  trigger_type: "interval",
  interval_minutes: 15,
  cron_day: "*",
  cron_day_of_week: null,
  cron_hour: 8,
  cron_minute: 30,
  run_on_startup: false,
  extra: {
    auto_ai_generate_enabled: false,
    request_trigger_enabled: false,
    request_trigger_since: ""
  }
});

// An explicit * clears the monthly restriction; null would restore the job default.
const monthDays = computed<string[]>({
  get: () =>
    !form.cron_day || form.cron_day === "*" ? [] : form.cron_day.split(","),
  set: days => {
    form.cron_day = days.length ? days.join(",") : "*";
  }
});

const dayOptions = [
  { label: "每天", value: "*" },
  { label: "工作日", value: "mon-fri" },
  { label: "周一", value: "mon" },
  { label: "周二", value: "tue" },
  { label: "周三", value: "wed" },
  { label: "周四", value: "thu" },
  { label: "周五", value: "fri" },
  { label: "周六", value: "sat" },
  { label: "周日", value: "sun" }
];

async function loadAll() {
  loading.value = true;
  try {
    const res: any = await listSchedulerJobs();
    const data = (res.data ?? res) as SchedulerJobsResponse;
    jobs.value = data.jobs || [];
    scheduler.value = data.scheduler;
  } catch (e: any) {
    ElMessage.error(e?.message || "定时任务加载失败");
  } finally {
    loading.value = false;
  }
}

async function refreshAll() {
  await loadAll();
}

onMounted(refreshAll);

const enabledCount = computed(
  () => jobs.value.filter(row => row.setting.enabled).length
);
const registeredCount = computed(
  () => jobs.value.filter(row => row.runtime.registered).length
);

function triggerText(row: SchedulerJobRow): string {
  const s = row.setting;
  if (s.trigger_type === "interval")
    return `每 ${s.interval_minutes || "-"} 分钟`;
  const day =
    dayOptions.find(item => item.value === (s.cron_day_of_week || "*"))
      ?.label || "每天";
  const monthly =
    s.cron_day && s.cron_day !== "*"
      ? `每月 ${s.cron_day.replaceAll(",", "、")} 日`
      : "";
  const weekday =
    s.cron_day_of_week && s.cron_day_of_week !== "*"
      ? day === "每天"
        ? s.cron_day_of_week
        : day
      : "";
  return `${monthly ? monthly + (weekday ? `（${weekday}）` : "") : day} ${pad(s.cron_hour)}:${pad(s.cron_minute)}`;
}

function pad(value: number | null | undefined): string {
  return String(value ?? 0).padStart(2, "0");
}

function formatDate(value: string | null): string {
  if (!value) return "未注册";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString("zh-CN", { hour12: false });
}

function riskLabel(value: string): string {
  const map: Record<string, string> = {
    external: "外部通知",
    external_write: "外部写入",
    ai_write: "AI 出图",
    db_write: "写库",
    acl_write: "权限写入",
    medium: "常规"
  };
  return map[value] || value;
}

function isProductOpsLegacyJob(
  row: SchedulerJobRow | null | undefined
): boolean {
  return row?.definition.job_id === PRODUCT_OPS_LEGACY_JOB_ID;
}

function isProductOpsRequestJob(
  row: SchedulerJobRow | null | undefined
): boolean {
  return row?.definition.job_id === PRODUCT_OPS_REQUEST_JOB_ID;
}

function productOpsExtra(
  row: SchedulerJobRow | null | undefined
): ProductOpsExtraForm {
  const extra = row?.setting.extra || {};
  const since = String(extra.request_trigger_since || "").trim();
  return {
    auto_ai_generate_enabled: Boolean(extra.auto_ai_generate_enabled),
    request_trigger_enabled: Boolean(since),
    request_trigger_since: since
  };
}

function productOpsTriggerText(row: SchedulerJobRow): string {
  const extra = productOpsExtra(row);
  return extra.request_trigger_enabled ? extra.request_trigger_since : "关闭";
}

function productOpsDrawText(row: SchedulerJobRow): string {
  return productOpsExtra(row).auto_ai_generate_enabled ? "开启" : "关闭";
}

function openEditor(row: SchedulerJobRow) {
  editing.value = row;
  Object.assign(form, {
    enabled: row.setting.enabled,
    trigger_type: row.setting.trigger_type,
    interval_minutes:
      row.setting.interval_minutes || row.definition.interval_minutes || 15,
    cron_day: row.setting.cron_day ?? row.definition.cron_day ?? "*",
    cron_day_of_week:
      row.setting.cron_day_of_week ?? row.definition.cron_day_of_week ?? "*",
    cron_hour: row.setting.cron_hour ?? row.definition.cron_hour ?? 8,
    cron_minute: row.setting.cron_minute ?? row.definition.cron_minute ?? 0,
    run_on_startup: row.setting.run_on_startup,
    extra: productOpsExtra(row)
  });
  drawerOpen.value = true;
}

function payloadFrom(
  row: SchedulerJobRow,
  enabled = row.setting.enabled
): JobSettingPayload {
  const setting = row.setting;
  return {
    enabled,
    trigger_type: setting.trigger_type,
    interval_minutes: setting.interval_minutes,
    cron_day: setting.cron_day,
    cron_day_of_week: setting.cron_day_of_week,
    cron_hour: setting.cron_hour,
    cron_minute: setting.cron_minute,
    run_on_startup: setting.run_on_startup,
    extra: setting.extra || {}
  };
}

async function toggleJob(row: SchedulerJobRow, enabled: boolean) {
  const previous = row.setting.enabled;
  row.setting.enabled = enabled;
  try {
    await updateSchedulerJob(row.definition.job_id, payloadFrom(row, enabled));
    ElMessage.success(enabled ? "已启用" : "已停用");
    await loadAll();
  } catch (e: any) {
    row.setting.enabled = previous;
    ElMessage.error(e?.message || "保存失败");
  }
}

async function saveCurrent() {
  if (!editing.value) return;
  if (
    isProductOpsRequestJob(editing.value) &&
    form.extra.request_trigger_enabled &&
    !form.extra.request_trigger_since
  ) {
    ElMessage.warning("请先选择作图需求触发日期");
    return;
  }
  saving.value = true;
  try {
    const payload: JobSettingPayload = {
      enabled: form.enabled,
      trigger_type: form.trigger_type as TriggerType,
      interval_minutes:
        form.trigger_type === "interval" ? form.interval_minutes : null,
      cron_day: form.trigger_type === "cron" ? form.cron_day || "*" : null,
      cron_day_of_week:
        form.trigger_type === "cron" ? form.cron_day_of_week || "*" : null,
      cron_hour: form.trigger_type === "cron" ? form.cron_hour : null,
      cron_minute: form.trigger_type === "cron" ? form.cron_minute : null,
      run_on_startup: form.run_on_startup
    };
    if (isProductOpsRequestJob(editing.value)) {
      payload.extra = {
        auto_ai_generate_enabled: Boolean(form.extra.auto_ai_generate_enabled),
        request_trigger_since: form.extra.request_trigger_enabled
          ? form.extra.request_trigger_since
          : ""
      };
    }
    const res: any = await updateSchedulerJob(
      editing.value.definition.job_id,
      payload
    );
    const movedOut = Number(res?.data?.movedOut ?? res?.movedOut ?? 0);
    if (movedOut > 0) {
      ElMessage.success(
        `定时配置已保存,${movedOut} 个早于新基线的 SKU 已移出队列`
      );
    } else {
      ElMessage.success("定时配置已保存");
    }
    drawerOpen.value = false;
    await loadAll();
  } catch (e: any) {
    ElMessage.error(e?.message || "保存失败");
  } finally {
    saving.value = false;
  }
}

function openDigestRuns(row: SchedulerJobRow) {
  // Todo 每日推送有逐人 + 推送原文,跳专用执行记录内页(其余任务仍用通用日志抽屉)
  location.hash = `#/system/scheduler-runs/index?job=${row.definition.job_id}`;
}

function openProductOpsQueue() {
  location.hash = "#/product-ops/queue";
}

function setManualRunning(jobId: string, running: boolean) {
  const next = new Set(manualRunning.value);
  running ? next.add(jobId) : next.delete(jobId);
  manualRunning.value = next;
}

async function runJobNow(row: SchedulerJobRow) {
  const jobId = row.definition.job_id;
  if (manualRunning.value.has(jobId)) return;
  setManualRunning(jobId, true);
  let runId = 0;
  try {
    const res: any = await runSchedulerJobNow(jobId);
    runId = Number(res?.data?.run_id ?? res?.run_id ?? 0);
    ElMessage.success("已触发,正在后台执行");
    await openRunLogs(row);
  } catch (e: any) {
    setManualRunning(jobId, false);
    ElMessage.error(e?.response?.data?.detail || e?.message || "触发失败");
    return;
  }
  try {
    await pollManualRun(row, runId);
  } finally {
    setManualRunning(jobId, false);
  }
}

// 每 3 秒查一次运行日志,直到本次 run 结束(最多 5 分钟);日志抽屉开着就顺带刷新它
async function pollManualRun(row: SchedulerJobRow, runId: number) {
  if (!runId) return;
  const jobId = row.definition.job_id;
  for (let i = 0; i < 100; i++) {
    await new Promise(resolve => setTimeout(resolve, 3000));
    let items: SchedulerJobRunLog[] = [];
    try {
      const res: any = await listSchedulerJobRuns(jobId, { limit: 30 });
      items =
        ((res.data ?? res) as { items: SchedulerJobRunLog[] }).items || [];
    } catch {
      continue; // 网络抖动,下一轮再查
    }
    if (logDrawerOpen.value && logJob.value?.definition.job_id === jobId) {
      runLogs.value = items;
    }
    const run = items.find(item => item.id === runId);
    if (run && run.status !== "running") {
      if (run.status === "success") {
        ElMessage.success(
          `${row.definition.name} 执行完成:${run.message || "ok"}`
        );
      } else if (run.status === "partial") {
        ElMessage.warning(
          `${row.definition.name} 部分完成:${run.message || "请检查执行记录"}`
        );
      } else if (run.status === "skipped") {
        ElMessage.info(
          `${row.definition.name} 已跳过:${run.message || "本次未执行"}`
        );
      } else {
        ElMessage.error(
          `${row.definition.name} 执行失败:${run.message || "未知错误"}`
        );
      }
      return;
    }
  }
}

async function openRunLogs(row: SchedulerJobRow) {
  logJob.value = row;
  logDrawerOpen.value = true;
  logLoading.value = true;
  try {
    const res: any = await listSchedulerJobRuns(row.definition.job_id, {
      limit: 30
    });
    const data = (res.data ?? res) as { items: SchedulerJobRunLog[] };
    runLogs.value = data.items || [];
  } catch (e: any) {
    ElMessage.error(e?.message || "运行日志加载失败");
  } finally {
    logLoading.value = false;
  }
}

function statusText(value: string): string {
  const map: Record<string, string> = {
    running: "运行中",
    success: "成功",
    partial: "部分完成",
    skipped: "已跳过",
    failed: "失败",
    timeout: "超时"
  };
  return map[value] || value;
}

function statusType(value: string): "success" | "danger" | "warning" | "info" {
  if (value === "success") return "success";
  if (value === "failed") return "danger";
  if (value === "running" || value === "partial") return "warning";
  return "info";
}

// statusType 的四档 → StatusBadge 的色调(运行中按 StatusBadge 约定用 brand = 进行中)
const RUN_TONE = {
  success: "success",
  danger: "danger",
  warning: "brand",
  info: "neutral"
} as const;

// 触发方式分段控件:旧混合任务只读时整组置灰(原 el-segmented 跟着 el-form 的 disabled 走)
const triggerOptions = computed(() => {
  const disabled = isProductOpsLegacyJob(editing.value);
  return [
    { label: "间隔", value: "interval" as TriggerType, disabled },
    { label: "固定时间", value: "cron" as TriggerType, disabled }
  ];
});

// 运行日志面板:正在读的是另一个任务(列表里还是上一个任务的记录)时出占位,读同一个任务时旧行置灰
const logRowsFromOtherJob = computed(
  () =>
    !runLogs.value.length ||
    runLogs.value[0]?.job_id !== logJob.value?.definition.job_id
);

function formatDuration(value: number | null): string {
  if (value == null) return "-";
  if (value < 1000) return `${value} ms`;
  return `${(value / 1000).toFixed(1)} s`;
}

// 从 run 的 details(job 返回 dict)拼人话概要;认得同步型计数就展示,认不得回退 "-"(消息列仍显示 message)
function runLogSummary(row: SchedulerJobRunLog): string {
  const d = row.details;
  if (!d || typeof d !== "object") return "-";
  const num = (v: any): number | null => (typeof v === "number" ? v : null);
  const parts: string[] = [];
  const inserted = num(d.inserted);
  const updated = num(d.updated);
  if (inserted != null) parts.push(`新增 ${inserted}`);
  if (updated != null) parts.push(`更新 ${updated}`);
  if (inserted == null && updated == null) {
    const upserted = num(d.upserted);
    if (upserted != null) parts.push(`写入 ${upserted}`);
  }
  const fetched = num(d.fetched);
  if (fetched != null) parts.push(`抓取 ${fetched}`);
  const skipped = num(d.skipped_missing_plan_sn);
  if (skipped) parts.push(`跳过 ${skipped}`);
  return parts.length ? parts.join(" · ") : "-";
}
</script>

<template>
  <div class="scheduler-page">
    <PageHeader
      title="定时任务"
      subtitle="门户内置任务的开关、计划与运行日志"
      icon="ri/timer-line"
    >
      <el-button
        class="studio-ghost"
        :icon="IconRefresh"
        :loading="loading"
        @click="refreshAll"
      >
        刷新
      </el-button>
    </PageHeader>

    <!-- 调度状态:原来页头右侧那排小胶囊,换成一排指标卡(张数随托管方式变,所以 nowrap) -->
    <div
      v-if="loading && !scheduler"
      class="sc-metrics sc-metrics-skeleton"
      aria-hidden="true"
    >
      <span v-for="i in 4" :key="i" class="motion-skeleton sk-metric" />
    </div>
    <MetricGrid v-else nowrap class="sc-metrics">
      <MetricCard
        label="已启用"
        :value="enabledCount"
        :caption="`共 ${jobs.length} 个任务`"
        animate
      />
      <MetricCard
        label="已注册"
        :value="registeredCount"
        caption="调度器里已注册"
        animate
      />
      <MetricCard
        label="进程角色"
        :value="scheduler?.process_role || 'single'"
        :caption="
          scheduler?.scheduler_running_in_this_process
            ? '本进程运行'
            : '独立进程托管'
        "
      />
      <MetricCard
        v-if="scheduler && !scheduler.scheduler_running_in_this_process"
        label="调度进程"
        :value="scheduler.scheduler_alive ? '在线' : '离线'"
        :tone="scheduler.scheduler_alive ? 'default' : 'danger'"
        :caption="
          scheduler.last_heartbeat
            ? `最近心跳 ${formatDate(scheduler.last_heartbeat)}`
            : '从未收到心跳'
        "
      />
    </MetricGrid>

    <SectionCard flush class="sc-jobs">
      <!-- 首次加载:同形状的占位行(动效件 ⑥),不用整页 v-loading -->
      <div
        v-if="loading && !jobs.length"
        class="sc-skeleton"
        aria-hidden="true"
      >
        <div v-for="i in 8" :key="i" class="sk-row">
          <span class="sk-lines">
            <span class="motion-skeleton sk-l1" />
            <span class="motion-skeleton sk-l2" />
          </span>
          <span class="motion-skeleton sk-switch" />
          <span class="motion-skeleton sk-cell" />
          <span class="motion-skeleton sk-cell" />
        </div>
      </div>
      <!-- 刷新 / 开关后重读:旧行留着但置灰 + inert,读完再换 -->
      <div
        v-else-if="jobs.length"
        :class="['sc-table-wrap', { 'is-stale': loading }]"
        :inert="loading"
      >
        <el-table :data="jobs" row-key="definition.job_id" class="studio-table">
          <el-table-column label="任务" min-width="260">
            <template #default="{ row }">
              <div class="job-name">{{ row.definition.name }}</div>
              <div class="job-desc">{{ row.definition.description }}</div>
            </template>
          </el-table-column>
          <el-table-column label="模块" width="140">
            <template #default="{ row }">
              <span class="code">{{ row.definition.module }}</span>
            </template>
          </el-table-column>
          <el-table-column label="创建人" width="128">
            <template #default="{ row }">
              <span class="code">{{ row.definition.author }}</span>
            </template>
          </el-table-column>
          <el-table-column label="开关" width="84">
            <template #default="{ row }">
              <el-switch
                v-model="row.setting.enabled"
                :disabled="isProductOpsLegacyJob(row)"
                :aria-label="`启用 ${row.definition.name}`"
                @change="value => toggleJob(row, Boolean(value))"
              />
            </template>
          </el-table-column>
          <el-table-column label="计划" min-width="170">
            <template #default="{ row }">
              <div class="plan-text">{{ triggerText(row) }}</div>
              <div
                v-if="
                  isProductOpsRequestJob(row) ||
                  isProductOpsLegacyJob(row) ||
                  row.setting.run_on_startup
                "
                class="plan-flags"
              >
                <template v-if="isProductOpsRequestJob(row)">
                  <StatusBadge :dot="false">
                    入列 {{ productOpsTriggerText(row) }}
                  </StatusBadge>
                  <StatusBadge :dot="false">
                    出图 {{ productOpsDrawText(row) }}
                  </StatusBadge>
                </template>
                <StatusBadge
                  v-else-if="isProductOpsLegacyJob(row)"
                  tone="warning"
                  :dot="false"
                >
                  旧混合任务，已禁用
                </StatusBadge>
                <StatusBadge v-if="row.setting.run_on_startup" :dot="false">
                  启动即跑
                </StatusBadge>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="下次执行" min-width="170">
            <template #default="{ row }">
              <span
                :class="row.runtime.next_run_time ? 'time' : 'muted-text'"
                >{{ formatDate(row.runtime.next_run_time) }}</span
              >
            </template>
          </el-table-column>
          <el-table-column label="风险" width="104">
            <template #default="{ row }">
              <span class="risk-text">{{
                riskLabel(row.definition.risk_level)
              }}</span>
            </template>
          </el-table-column>
          <!-- 列宽总和超过 1280 屏的内容区,操作列钉在右侧,「设置」才不会被推出可视区 -->
          <el-table-column label="操作" width="236" align="right" fixed="right">
            <template #default="{ row }">
              <div class="row-acts">
                <el-button
                  v-if="row.definition.job_id === 'todo_daily_digest'"
                  class="row-act"
                  text
                  :icon="IconLog"
                  @click="openDigestRuns(row)"
                >
                  记录
                </el-button>
                <el-button
                  v-else
                  class="row-act"
                  text
                  :icon="IconLog"
                  @click="openRunLogs(row)"
                >
                  日志
                </el-button>
                <el-button
                  v-if="row.definition.manual_trigger"
                  class="row-act"
                  text
                  :icon="IconRun"
                  :loading="manualRunning.has(row.definition.job_id)"
                  @click="runJobNow(row)"
                >
                  执行
                </el-button>
                <el-button
                  v-if="isProductOpsRequestJob(row)"
                  class="row-act"
                  text
                  :icon="IconQueue"
                  @click="openProductOpsQueue"
                >
                  队列
                </el-button>
                <el-button
                  class="row-act"
                  text
                  :icon="IconSetting"
                  @click="openEditor(row)"
                >
                  设置
                </el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <EmptyState
        v-else
        size="compact"
        icon="ph/tray"
        title="没有读到定时任务"
        description="点右上角「刷新」重新读取。"
      />
    </SectionCard>

    <!-- 设置(浮动面板,一页分段) -->
    <el-drawer
      v-model="drawerOpen"
      class="studio-drawer"
      size="420px"
      append-to-body
      :title="editing?.definition.name || '设置'"
    >
      <el-form
        label-position="top"
        class="setting-form"
        :disabled="isProductOpsLegacyJob(editing)"
      >
        <NoticeBar
          v-if="isProductOpsLegacyJob(editing)"
          class="legacy-notice"
          title="这是旧混合任务，已保留为只读兜底"
          description="包含旧 waiting_input 重评等历史维护动作，日常不要启用。"
        />
        <section class="form-sec">
          <h3 class="form-sec-title">运行</h3>
          <el-form-item label="启用">
            <el-switch v-model="form.enabled" />
          </el-form-item>
          <el-form-item label="触发方式">
            <SegmentedControl
              v-model="form.trigger_type"
              :options="triggerOptions"
              aria-label="触发方式"
            />
          </el-form-item>
          <el-form-item
            v-if="form.trigger_type === 'interval'"
            label="间隔分钟"
          >
            <el-input-number
              v-model="form.interval_minutes"
              :min="1"
              :max="10080"
            />
          </el-form-item>
          <template v-else>
            <el-form-item label="每月执行日期">
              <el-select
                v-model="monthDays"
                multiple
                clearable
                collapse-tags
                collapse-tags-tooltip
                placeholder="不限日期（每天）"
                aria-label="每月执行日期"
              >
                <el-option
                  v-for="day in 31"
                  :key="day"
                  :label="`${day} 日`"
                  :value="String(day)"
                />
              </el-select>
            </el-form-item>
            <el-form-item label="星期限制">
              <el-select v-model="form.cron_day_of_week" aria-label="星期限制">
                <el-option
                  v-for="item in dayOptions"
                  :key="item.value"
                  :label="item.value === '*' ? '不限星期' : item.label"
                  :value="item.value"
                />
              </el-select>
            </el-form-item>
            <NoticeBar
              title="按北京时间执行"
              description="不选日期表示每天；日期与星期同时设置时，需同时满足。当月没有的日期会跳过。"
            />
            <div class="time-grid">
              <el-form-item label="小时">
                <el-input-number v-model="form.cron_hour" :min="0" :max="23" />
              </el-form-item>
              <el-form-item label="分钟">
                <el-input-number
                  v-model="form.cron_minute"
                  :min="0"
                  :max="59"
                />
              </el-form-item>
            </div>
          </template>
          <el-form-item label="scheduler 启动后立刻执行一次">
            <el-switch v-model="form.run_on_startup" />
          </el-form-item>
        </section>

        <section v-if="isProductOpsRequestJob(editing)" class="form-sec">
          <h3 class="form-sec-title">Product Ops 作图队列</h3>
          <el-form-item label="作图需求自动入列">
            <el-switch
              v-model="form.extra.request_trigger_enabled"
              active-text="开启"
              inactive-text="关闭"
            />
            <div class="form-hint">
              关闭时不扫描作图需求；开启后只处理所选日期及之后确认的需求。
            </div>
          </el-form-item>
          <el-form-item label="触发日期">
            <el-date-picker
              v-model="form.extra.request_trigger_since"
              type="date"
              value-format="YYYY-MM-DD"
              placeholder="选择 cutoff 日期"
              clearable
              :disabled="!form.extra.request_trigger_enabled"
            />
          </el-form-item>
          <el-form-item label="自动调用 AI 出图">
            <el-switch
              v-model="form.extra.auto_ai_generate_enabled"
              active-text="开启"
              inactive-text="关闭"
            />
            <div class="form-hint">
              关闭时只入列不出图；手动出图不受这个开关影响。
            </div>
          </el-form-item>
        </section>
      </el-form>
      <template #footer>
        <el-button class="studio-ghost" @click="drawerOpen = false">
          取消
        </el-button>
        <el-button
          class="studio-primary"
          :loading="saving"
          :disabled="isProductOpsLegacyJob(editing)"
          @click="saveCurrent"
        >
          保存
        </el-button>
      </template>
    </el-drawer>

    <!-- 运行日志(浮动面板) -->
    <el-drawer
      v-model="logDrawerOpen"
      class="studio-drawer"
      size="720px"
      append-to-body
    >
      <template #header>
        <div class="panel-head">
          <h2>运行日志</h2>
          <p>{{ logJob?.definition.name || "任务" }}</p>
        </div>
      </template>

      <div
        v-if="logLoading && logRowsFromOtherJob"
        class="sc-skeleton log-skeleton"
        aria-hidden="true"
      >
        <div v-for="i in 6" :key="i" class="sk-row">
          <span class="motion-skeleton sk-badge" />
          <span class="sk-lines">
            <span class="motion-skeleton sk-l1" />
            <span class="motion-skeleton sk-l2" />
          </span>
        </div>
      </div>
      <div
        v-else-if="runLogs.length"
        :class="['sc-table-wrap', { 'is-stale': logLoading }]"
        :inert="logLoading"
      >
        <el-table :data="runLogs" row-key="id" class="studio-table">
          <el-table-column label="状态" width="104">
            <template #default="{ row }">
              <StatusBadge
                :tone="
                  row.status === 'partial'
                    ? 'warning'
                    : RUN_TONE[statusType(row.status)]
                "
              >
                {{ statusText(row.status) }}
              </StatusBadge>
            </template>
          </el-table-column>
          <el-table-column label="开始时间" min-width="170">
            <template #default="{ row }">
              <span class="time">{{ formatDate(row.started_at) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="耗时" width="96" align="right">
            <template #default="{ row }">
              <span class="num">{{ formatDuration(row.duration_ms) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="概要" min-width="180">
            <template #default="{ row }">
              <span class="log-summary">{{ runLogSummary(row) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="消息" min-width="160">
            <template #default="{ row }">
              <span class="log-message">{{ row.message || "-" }}</span>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <EmptyState
        v-else
        size="compact"
        icon="ph/tray"
        title="暂无运行日志"
        description="任务执行后，这里列出最近 30 次的结果。"
      />

      <template #footer>
        <el-button
          class="studio-ghost"
          :icon="IconRefresh"
          :loading="logLoading"
          @click="logJob && openRunLogs(logJob)"
        >
          刷新日志
        </el-button>
        <el-button class="studio-ghost" @click="logDrawerOpen = false">
          关闭
        </el-button>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * 定时任务 · 列表 / 管理页(STYLE.md §4.2)
 *   PageHeader(刷新)→ 调度状态指标卡 → 任务表(SectionCard flush + studio-table)
 *   设置、运行日志都用浮动面板(el-drawer.studio-drawer)
 * ============================================================ */
.scheduler-page {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
}

.sc-metrics {
  margin-bottom: 16px;
}

.sc-metrics-skeleton {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
}

.sk-metric {
  height: 100px;
  border-radius: var(--radius-card);
}

/* ---------- 任务表 ---------- */
.sc-table-wrap {
  min-width: 0;
  transition: opacity var(--motion-fast) var(--ease-out);

  &.is-stale {
    opacity: 0.55;
  }
}

.job-name {
  font-size: var(--text-base);
  font-weight: 600;
  line-height: 1.45;
  color: var(--ink-strong);
}

.job-desc {
  margin-top: 2px;
  font-size: var(--text-reading);
  line-height: 1.5;
  color: var(--ink-muted);
}

/* 模块名、创建人账号:机器短码,等宽 */
.code {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-body);
  overflow-wrap: anywhere;
}

.plan-text {
  font-size: var(--text-reading);
  color: var(--ink-body);
}

.plan-flags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}

.time {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
  color: var(--ink-body);
  white-space: nowrap;
}

.num {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
  color: var(--ink-strong);
  white-space: nowrap;
}

.muted-text {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.risk-text {
  font-size: var(--text-reading);
  color: var(--ink-body);
}

/* 行内操作:中性色文字按钮,悬停只换底色;品牌蓝留给主按钮 */
.row-acts {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 2px;
  justify-content: flex-end;
}

.el-button.row-act {
  --el-button-text-color: var(--ink-body);
  --el-button-hover-text-color: var(--ink-strong);
  --el-fill-color-light: var(--surface-sunken);
  --el-fill-color: var(--surface-inset);

  height: 30px;
  padding: 0 8px;
  margin-left: 0;
  font-size: var(--text-sm);
  border-radius: var(--radius-control);
}

/* ---------- 占位 ---------- */
.sk-row {
  display: flex;
  gap: 16px;
  align-items: center;
  padding: 14px 16px;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }
}

.sk-lines {
  display: grid;
  flex: 1;
  gap: 6px;
}

.sk-l1 {
  width: 36%;
  height: 13px;
  border-radius: var(--radius-md);
}

.sk-l2 {
  width: 64%;
  height: 11px;
  border-radius: var(--radius-md);
}

.sk-switch {
  width: 40px;
  height: 20px;
  border-radius: var(--radius-pill);
}

.sk-cell {
  width: 96px;
  height: 12px;
  border-radius: var(--radius-md);
}

.sk-badge {
  width: 56px;
  height: 22px;
}

/* ---------- 浮动面板(teleport 到 body 后仍带本组件的 scoped 哈希) ---------- */
.panel-head {
  h2 {
    margin: 0;
    font-size: var(--text-md);
    font-weight: 600;
    line-height: 1.4;
    color: var(--ink-strong);
  }

  p {
    margin: 2px 0 0;
    font-size: var(--text-reading);
    font-weight: 400;
    color: var(--ink-muted);
    letter-spacing: 0;
  }
}

.setting-form {
  display: grid;
  gap: 8px;
}

.legacy-notice {
  margin-bottom: 8px;
}

.form-sec + .form-sec {
  padding-top: 16px;
  border-top: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
}

.form-sec-title {
  margin: 0 0 12px;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink-muted);
}

.form-hint {
  width: 100%;
  margin-top: 4px;
  font-size: var(--text-sm);
  line-height: 1.5;
  color: var(--ink-muted);
}

.time-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.log-skeleton {
  margin: -4px 0;
}

.log-summary {
  font-size: var(--text-reading);
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}

.log-message {
  font-size: var(--text-reading);
  color: var(--ink-body);
  overflow-wrap: anywhere;
}
</style>

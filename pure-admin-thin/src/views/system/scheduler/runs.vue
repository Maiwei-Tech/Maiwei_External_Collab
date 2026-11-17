<script setup lang="ts">
/**
 * 定时任务执行记录内页(当前服务 Todo 每日推送 8:30)。
 *
 * 复用通用 run-log 接口 /api/admin/scheduler/jobs/{job_id}/runs:每条 run 的 details
 * 由后端 _guard_job 落入(job 函数返回 dict 即被记录)。Todo 推送 job 返回
 * { summary, results },results 含逐人结果 + 每人收到的飞书 post 原文 payload。
 * 左:执行批次列表(时间 / 状态 / 耗时 / 概要);选中后下方展示该次逐人结果与推送原文。
 */
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { ElMessage } from "element-plus";
import { ArrowLeft, Refresh } from "@element-plus/icons-vue";
import {
  listSchedulerJobRuns,
  type SchedulerJobRunLog
} from "@/api/scheduler-admin";

defineOptions({ name: "SchedulerJobRuns" });

const route = useRoute();
const jobId = String(route.query.job || "todo_daily_digest");

type DigestUser = {
  user_id: number;
  full_name: string | null;
  sent?: boolean;
  error?: string;
  skipped_reason?: string;
  message_id?: string;
  feishu_uid?: string;
  counts?: { overdue: number; today: number; no_due: number };
  payload?: {
    title: string;
    content: Array<Array<{ tag: string; text?: string }>>;
  } | null;
};
type DigestDetails = {
  summary?:
    | string
    | {
        total: number;
        sent: number;
        skipped_no_due: number;
        skipped_no_feishu_uid: number;
        errors: number;
      };
  results?: DigestUser[];
};

const loading = ref(false);
const runs = ref<SchedulerJobRunLog[]>([]);
const selectedId = ref<number | null>(null);

const previewOpen = ref(false);
const previewUser = ref<DigestUser | null>(null);

const title = computed(() =>
  jobId === "todo_daily_digest"
    ? "Todo 每日推送 · 执行记录"
    : `${jobId} · 执行记录`
);

const selectedRun = computed(
  () => runs.value.find(r => r.id === selectedId.value) || null
);
const selectedDetails = computed<DigestDetails>(
  () => (selectedRun.value?.details as DigestDetails) || {}
);
const selectedUsers = computed(() => selectedDetails.value.results || []);

async function load() {
  loading.value = true;
  try {
    const res: any = await listSchedulerJobRuns(jobId, { limit: 30 });
    const data = (res.data ?? res) as { items: SchedulerJobRunLog[] };
    runs.value = data.items || [];
    // 默认选中最近一条
    selectedId.value = runs.value.length ? runs.value[0].id : null;
  } catch (e: any) {
    ElMessage.error(e?.message || "执行记录加载失败");
  } finally {
    loading.value = false;
  }
}

onMounted(load);

function goBack() {
  location.hash = "#/system/scheduler";
}

function selectRun(row: SchedulerJobRunLog) {
  selectedId.value = row.id;
}

function formatDate(value: string | null): string {
  if (!value) return "-";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString("zh-CN", { hour12: false });
}

function formatDuration(value: number | null): string {
  if (value == null) return "-";
  if (value < 1000) return `${value} ms`;
  return `${(value / 1000).toFixed(1)} s`;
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

function runSummaryText(row: SchedulerJobRunLog): string {
  const s = (row.details as DigestDetails)?.summary;
  if (!s) return row.message || "-";
  if (typeof s === "string") return s;
  const parts = [`发送 ${s.sent}`];
  const skipped = (s.skipped_no_due || 0) + (s.skipped_no_feishu_uid || 0);
  if (skipped) parts.push(`跳过 ${skipped}`);
  if (s.errors) parts.push(`失败 ${s.errors}`);
  return parts.join(" · ");
}

function userOutcome(u: DigestUser): {
  label: string;
  type: "success" | "danger" | "info" | "warning";
} {
  if (u.sent) return { label: "已发送", type: "success" };
  if (u.error) return { label: "失败", type: "danger" };
  if (u.skipped_reason === "no_due_today")
    return { label: "无待办", type: "info" };
  if (u.skipped_reason === "no_feishu_uid")
    return { label: "未绑飞书", type: "warning" };
  if (u.skipped_reason === "dry_run") return { label: "预览", type: "info" };
  return { label: "-", type: "info" };
}

function countsText(u: DigestUser): string {
  const c = u.counts;
  if (!c) return "-";
  const parts: string[] = [];
  if (c.overdue) parts.push(`逾期 ${c.overdue}`);
  if (c.today) parts.push(`今日 ${c.today}`);
  if (c.no_due) parts.push(`无期限 ${c.no_due}`);
  return parts.length ? parts.join(" · ") : "无";
}

// 把飞书 post payload 还原成可读文本行(md 标记去壳,hr 转分隔)
function stripMd(s: string): string {
  return s.replace(/\*\*(.+?)\*\*/g, "$1").replace(/\*(.+?)\*/g, "$1");
}
type PreviewLine = { type: "hr" } | { type: "text"; text: string };
function payloadLines(user: DigestUser | null): PreviewLine[] {
  const content = user?.payload?.content;
  if (!Array.isArray(content)) return [];
  const out: PreviewLine[] = [];
  for (const block of content) {
    if (!Array.isArray(block)) continue;
    if (block.some(seg => seg?.tag === "hr")) {
      out.push({ type: "hr" });
      continue;
    }
    const text = block
      .map(seg => seg?.text || "")
      .join("")
      .trim();
    if (text) out.push({ type: "text", text: stripMd(text) });
  }
  return out;
}
const previewLines = computed(() => payloadLines(previewUser.value));

function openPreview(u: DigestUser) {
  previewUser.value = u;
  previewOpen.value = true;
}
</script>

<template>
  <div v-loading="loading" class="runs-page">
    <header class="runs-toolbar">
      <el-button :icon="ArrowLeft" text @click="goBack">返回定时任务</el-button>
      <h1>{{ title }}</h1>
      <span class="hint">{{
        jobId === "todo_daily_digest"
          ? "每天 08:30(工作日)自动推送,这里看每次实际执行了什么"
          : "查看各批次结果与处理数量，部分完成仍有待处理异常"
      }}</span>
      <el-button class="refresh" :icon="Refresh" @click="load">刷新</el-button>
    </header>

    <section class="panel">
      <div class="panel-head">执行批次</div>
      <el-table
        :data="runs"
        row-key="id"
        class="runs-table"
        highlight-current-row
        :current-row-key="selectedId ?? undefined"
        empty-text="暂无执行记录，请核对任务配置与调度状态"
        @row-click="selectRun"
      >
        <el-table-column label="状态" width="92">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" round>{{
              statusText(row.status)
            }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="开始时间" min-width="180">
          <template #default="{ row }">
            <span class="mono">{{ formatDate(row.started_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="耗时" width="100">
          <template #default="{ row }">
            <span class="mono">{{ formatDuration(row.duration_ms) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="概要" min-width="220">
          <template #default="{ row }">
            <span class="summary-text">{{ runSummaryText(row) }}</span>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <section v-if="selectedRun" class="panel">
      <div class="panel-head">
        <span>{{
          jobId === "todo_daily_digest" ? "本次发送明细" : "本次执行明细"
        }}</span>
        <span class="detail-meta mono">{{
          formatDate(selectedRun.started_at)
        }}</span>
      </div>

      <div
        v-if="
          selectedDetails.summary && typeof selectedDetails.summary !== 'string'
        "
        class="detail-summary"
      >
        <span
          ><b class="mono">{{ selectedDetails.summary.total }}</b> 用户</span
        >
        <span
          ><b class="mono">{{ selectedDetails.summary.sent }}</b> 已发送</span
        >
        <span
          ><b class="mono">{{ selectedDetails.summary.skipped_no_due }}</b>
          无待办</span
        >
        <span
          ><b class="mono">{{
            selectedDetails.summary.skipped_no_feishu_uid
          }}</b>
          未绑飞书</span
        >
        <span :class="{ danger: selectedDetails.summary.errors > 0 }">
          <b class="mono">{{ selectedDetails.summary.errors }}</b> 失败
        </span>
      </div>

      <div
        v-if="selectedRun.status === 'failed' && selectedRun.message"
        class="run-error"
      >
        {{ selectedRun.message }}
      </div>

      <el-table
        v-if="selectedUsers.length"
        :data="selectedUsers"
        row-key="user_id"
        class="users-table"
      >
        <el-table-column label="用户" min-width="150">
          <template #default="{ row }">
            <span class="user-name">{{
              row.full_name || `#${row.user_id}`
            }}</span>
          </template>
        </el-table-column>
        <el-table-column label="结果" width="120">
          <template #default="{ row }">
            <el-tag :type="userOutcome(row).type" round>{{
              userOutcome(row).label
            }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="待办" min-width="170">
          <template #default="{ row }">
            <span class="muted">{{ countsText(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="备注 / 错误" min-width="220">
          <template #default="{ row }">
            <span v-if="row.error" class="run-error-inline">{{
              row.error
            }}</span>
            <span v-else-if="row.message_id" class="mono muted"
              >msg {{ row.message_id }}</span
            >
            <span v-else class="muted">-</span>
          </template>
        </el-table-column>
        <el-table-column label="推送原文" width="110" align="right">
          <template #default="{ row }">
            <el-button
              v-if="row.payload"
              text
              type="primary"
              @click="openPreview(row)"
            >
              查看
            </el-button>
            <span v-else class="muted">-</span>
          </template>
        </el-table-column>
      </el-table>

      <div v-else class="empty-detail">
        {{
          jobId === "todo_daily_digest"
            ? "该次执行没有逐人明细(早于本功能上线的旧记录,或执行未产生发送)。"
            : "该次执行未提供逐项明细，请查看批次概要。"
        }}
      </div>
    </section>

    <el-dialog
      v-model="previewOpen"
      :title="previewUser?.payload?.title || '推送原文'"
      width="520px"
    >
      <div class="preview-body">
        <template v-for="(line, i) in previewLines" :key="i">
          <hr v-if="line.type === 'hr'" class="preview-hr" />
          <p v-else class="preview-line">{{ line.text }}</p>
        </template>
        <div v-if="!previewLines.length" class="muted">无可显示的内容</div>
      </div>
      <template #footer>
        <span class="preview-foot mono">
          {{ previewUser?.full_name || "" }}
          <template v-if="previewUser?.message_id">
            · msg {{ previewUser?.message_id }}</template
          >
        </span>
        <el-button @click="previewOpen = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped lang="scss">
.runs-page {
  min-height: 100%;
  padding: 16px;
  color: var(--ink-body);
  background: var(--surface-base);
}

.runs-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 6px 0 14px;
  border-bottom: 1px solid var(--line);

  h1 {
    margin: 0;
    font-size: 18px;
    font-weight: 650;
    color: var(--ink-strong);
  }

  .hint {
    font-size: 13.5px;
    color: var(--ink-muted);
  }

  .refresh {
    margin-left: auto;
  }
}

.panel {
  margin-top: 14px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface-panel);
  overflow: hidden;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 16px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-strong);
  border-bottom: 1px solid var(--line);

  .detail-meta {
    font-size: 13px;
    font-weight: 400;
    color: var(--ink-muted);
  }
}

.runs-table,
.users-table {
  width: 100%;
}

.runs-table :deep(.el-table__row) {
  cursor: pointer;
}

.mono {
  font-family: var(--font-mono);
}

.muted {
  color: var(--ink-muted);
}

.summary-text {
  font-size: 13.5px;
  color: var(--ink-body);
}

.user-name {
  font-size: 14px;
  color: var(--ink-strong);
}

.detail-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
  padding: 14px 16px;
  border-bottom: 1px solid var(--line);
  font-size: 13.5px;
  color: var(--ink-muted);

  b {
    margin-right: 4px;
    font-size: 16px;
    font-weight: 650;
    color: var(--ink-strong);
  }

  .danger b {
    color: var(--danger);
  }
}

.run-error {
  padding: 10px 16px;
  font-size: 13.5px;
  color: var(--danger);
  background: color-mix(in srgb, var(--danger) 8%, var(--surface-panel));
  border-bottom: 1px solid var(--line);
  white-space: pre-wrap;
}

.run-error-inline {
  color: var(--danger);
  font-size: 13.5px;
}

.empty-detail {
  padding: 18px 16px;
  font-size: 14px;
  color: var(--ink-muted);
}

.preview-body {
  max-height: 56vh;
  overflow-y: auto;
}

.preview-line {
  margin: 0 0 8px;
  font-size: 14px;
  line-height: 1.5;
  color: var(--ink-body);
  white-space: pre-wrap;
}

.preview-hr {
  margin: 12px 0;
  border: none;
  border-top: 1px solid var(--line);
}

.preview-foot {
  margin-right: auto;
  font-size: 12.5px;
  color: var(--ink-muted);
}
</style>

<script setup lang="ts">
/**
 * 网站日志在线查看(admin)。
 *
 * 查询后端 logs/app.log 及全部保留的轮转备份全文，支持级别 / 文本 / 范围筛选和自动刷新。
 * 视觉:外壳按质感光影(PageHeader + SectionCard,STYLE.md);里面的等宽终端日志面板是
 * 本页单页特例(docs/modules/log_viewer.md「前端」),按级别用语义色 token 染色。
 */
import { ref, reactive, computed, onMounted, onUnmounted, nextTick } from "vue";
import { ElMessage } from "element-plus";
import { getLogs, type LogEntry, type LogFileInfo } from "@/api/logs";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";

defineOptions({ name: "AdminOnlineLogs" });

const IconRefresh = useRenderIcon("ph/arrow-clockwise");
const IconSearch = useRenderIcon("ph/magnifying-glass");

const loading = ref(false);
const errored = ref(false);
const entries = ref<LogEntry[]>([]);
const files = ref<LogFileInfo[]>([]);
const sizeBytes = ref(0);
const lastUpdated = ref<Date | null>(null);

const filters = reactive({
  file: "all",
  level: "ALL",
  lines: 200,
  q: ""
});

const LEVELS = ["ALL", "INFO", "WARNING", "ERROR"];
const LINE_OPTIONS = [100, 200, 500, 1000, 2000];
const LEVEL_OPTIONS = LEVELS.map(lv => ({
  label: lv === "ALL" ? "全部" : lv,
  value: lv
}));

const paneEl = ref<HTMLDivElement | null>(null);

// ---------- 自动刷新 ----------
const autoRefresh = ref(false);
const AUTO_INTERVAL = 5000;
let timer: ReturnType<typeof setInterval> | null = null;

function syncAutoTimer() {
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
  if (autoRefresh.value) {
    timer = setInterval(() => load(true), AUTO_INTERVAL);
  }
}
function toggleAuto() {
  autoRefresh.value = !autoRefresh.value;
  syncAutoTimer();
}

// ---------- 数据 ----------
let requestVersion = 0;
let pendingRequests = 0;

async function load(silent = false) {
  // 全历史搜索耗时较长时，轮询不叠加请求；用户改筛选仍可立即查询。
  if (silent && pendingRequests) return;
  const version = ++requestVersion;
  pendingRequests++;
  if (!silent) loading.value = true;
  try {
    // 刷新前记录是否贴底,贴底才自动滚到底(否则别打断用户向上翻阅)
    const pane = paneEl.value;
    const wasAtBottom =
      !pane || pane.scrollTop + pane.clientHeight >= pane.scrollHeight - 40;

    const res = await getLogs({
      file: filters.file,
      level: filters.level,
      lines: filters.lines,
      q: filters.q.trim() || undefined
    });
    if (version !== requestVersion) return;
    entries.value = res.entries;
    files.value = res.files;
    sizeBytes.value = res.size_bytes;
    lastUpdated.value = new Date();
    errored.value = false;

    if (wasAtBottom) {
      await nextTick();
      if (paneEl.value) paneEl.value.scrollTop = paneEl.value.scrollHeight;
    }
  } catch {
    if (version !== requestVersion) return;
    errored.value = true;
    if (!silent) ElMessage.error("加载日志失败");
  } finally {
    pendingRequests--;
    if (version === requestVersion) loading.value = false;
  }
}

function reload() {
  load(false);
}

onMounted(() => load(false));

onUnmounted(() => {
  if (timer) clearInterval(timer);
});

// ---------- 展示 ----------
const scopeLabel = computed(() =>
  filters.file === "all" ? "全部日志（当前及历史）" : filters.file
);
const backupCount = computed(
  () => files.value.filter(f => f.name !== "app.log").length
);

function levelClass(level: string | null): string {
  switch ((level || "").toUpperCase()) {
    case "ERROR":
    case "CRITICAL":
      return "lv-error";
    case "WARNING":
      return "lv-warn";
    case "DEBUG":
      return "lv-debug";
    default:
      return "lv-info";
  }
}

function shortLogger(name: string | null): string {
  if (!name) return "";
  // portal.access / uvicorn.error 等保留;过长的取尾段
  return name.length > 22 ? "…" + name.slice(-21) : name;
}

const sizeLabel = computed(() => {
  const b = sizeBytes.value;
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / 1024 / 1024).toFixed(2)} MB`;
});

const stampLabel = computed(() => {
  if (!lastUpdated.value) return "";
  const d = lastUpdated.value;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
});
</script>

<template>
  <div class="logs-page">
    <PageHeader
      title="网站日志"
      :subtitle="`HTTP 请求与报错 · ${scopeLabel} · ${sizeLabel}`"
      icon="ri/terminal-box-line"
    >
      <span v-if="lastUpdated" class="stamp">
        更新于 <b>{{ stampLabel }}</b>
      </span>
      <el-button
        :class="['studio-ghost', 'live-btn', { 'is-on': autoRefresh }]"
        :aria-pressed="autoRefresh"
        @click="toggleAuto"
      >
        <span class="live-dot" aria-hidden="true" />
        {{ autoRefresh ? "自动刷新中" : "自动刷新" }}
      </el-button>
      <el-button
        class="studio-ghost"
        :icon="IconRefresh"
        :disabled="loading"
        @click="reload"
      >
        刷新
      </el-button>
    </PageHeader>

    <SectionCard flush class="logs-card">
      <!-- 过滤条:改任何一项都立刻重读 -->
      <div class="logs-tools">
        <SegmentedControl
          :model-value="filters.level"
          :options="LEVEL_OPTIONS"
          aria-label="日志级别"
          @update:model-value="
            lv => {
              filters.level = lv;
              reload();
            }
          "
        />
        <span class="tool-field">
          <span class="tool-label">范围</span>
          <el-select
            v-model="filters.file"
            class="tool-file"
            aria-label="日志文件"
            @change="reload"
          >
            <el-option label="全部日志（含历史）" value="all" />
            <el-option
              v-for="f in files"
              :key="f.name"
              :label="f.name"
              :value="f.name"
            />
            <el-option v-if="!files.length" label="app.log" value="app.log" />
          </el-select>
        </span>
        <span class="tool-field">
          <span class="tool-label">行数</span>
          <el-select
            v-model="filters.lines"
            class="tool-lines"
            aria-label="读取行数"
            @change="reload"
          >
            <el-option
              v-for="n in LINE_OPTIONS"
              :key="n"
              :label="String(n)"
              :value="n"
            />
          </el-select>
        </span>
        <el-input
          v-model="filters.q"
          class="tool-search"
          :prefix-icon="IconSearch"
          placeholder="搜索路径或关键字，回车搜索"
          clearable
          @keyup.enter="reload"
          @clear="reload"
        />
      </div>

      <!-- 日志面板(单页特例:等宽终端风格)。重读时旧行留着但置灰 + inert,并标明是上次的结果 -->
      <div class="pane-wrap">
        <StatusBadge
          v-if="loading && entries.length"
          tone="brand"
          class="stale-badge"
        >
          正在读取 · 下面是上次已加载结果
        </StatusBadge>
        <div
          ref="paneEl"
          :class="['pane', { 'is-stale': loading && entries.length }]"
          :inert="loading && entries.length > 0"
          :aria-busy="loading"
        >
          <div
            v-if="loading && !entries.length"
            class="pane-skeleton"
            aria-hidden="true"
          >
            <div v-for="i in 12" :key="i" class="sk-line">
              <span class="motion-skeleton sk-ts" />
              <span class="motion-skeleton sk-lv" />
              <span
                class="motion-skeleton sk-msg"
                :style="{ width: `${40 + ((i * 37) % 50)}%` }"
              />
            </div>
          </div>
          <EmptyState
            v-else-if="errored"
            size="compact"
            icon="ph/warning"
            title="读取失败"
            description="请检查后端日志服务。"
          />
          <EmptyState
            v-else-if="!entries.length"
            size="compact"
            icon="ph/tray"
            title="暂无日志"
            description="当前筛选没有匹配的记录，或日志文件是空的。"
          />
          <template v-else>
            <div
              v-for="(e, i) in entries"
              :key="i"
              class="row"
              :class="levelClass(e.level)"
            >
              <span class="r-ts">{{ e.ts || "" }}</span>
              <span class="r-level">{{ e.level || "·" }}</span>
              <span class="r-body">
                <span v-if="e.source_file" class="r-logger"
                  >[{{ e.source_file }}]</span
                >
                <span v-if="e.logger" class="r-logger">{{
                  shortLogger(e.logger)
                }}</span>
                <span class="r-msg">{{ e.message }}</span>
              </span>
            </div>
          </template>
        </div>
      </div>

      <template #footer>
        <div class="logs-foot">
          显示最近 <b>{{ entries.length }}</b> 条匹配记录 · 仅管理员可见 ·
          日志文件单个上限 5MB，当前有 <b>{{ backupCount }}</b> 个轮转备份
        </div>
      </template>
    </SectionCard>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * 网站日志 · 工具页(STYLE.md §4.3)
 *   PageHeader(自动刷新 / 刷新 / 更新时间)→ 一张卡:过滤条 + 终端日志面板 + 底注
 *   终端面板是单页特例视觉(docs/modules/log_viewer.md),不写进 STYLE.md
 * ============================================================ */
.logs-page {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
}

/* ---------- 页头右侧 ---------- */
.stamp {
  font-size: var(--text-sm);
  color: var(--ink-muted);
  white-space: nowrap;

  b {
    font-family: var(--font-mono);
    font-weight: 500;
    font-variant-numeric: tabular-nums;
    color: var(--ink-body);
  }
}

/* el-button 把插槽包在一个 span 里,圆点和文字要并排就得让那个 span 变 flex */
.live-btn :deep(> span) {
  display: inline-flex;
  gap: 6px;
  align-items: center;
}

.live-dot {
  flex: none;
  width: 8px;
  height: 8px;
  background: var(--ink-ghost);
  border-radius: 50%;
}

/* 自动刷新开着:按钮换成成功色,圆点呼吸(循环动画只给这种正在进行的真实状态) */
.el-button.studio-ghost.live-btn.is-on {
  color: var(--success-ink);
  background: var(--success-bg);
  border-color: color-mix(in srgb, var(--success) 40%, transparent);

  .live-dot {
    background: var(--success);
    animation: live-breathe 2.4s var(--ease-out) infinite;
  }
}

@keyframes live-breathe {
  0% {
    box-shadow: 0 0 0 0 color-mix(in srgb, var(--success) 48%, transparent);
  }

  70%,
  100% {
    box-shadow: 0 0 0 6px color-mix(in srgb, var(--success) 0%, transparent);
  }
}

@media (prefers-reduced-motion: reduce) {
  .el-button.studio-ghost.live-btn.is-on .live-dot {
    animation: none;
  }
}

/* ---------- 过滤条 ---------- */
.logs-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 14px;
  align-items: center;
  padding: 12px 16px;
}

.tool-field {
  display: inline-flex;
  gap: 8px;
  align-items: center;
}

.tool-label {
  font-size: var(--text-sm);
  color: var(--ink-muted);
  white-space: nowrap;
}

.tool-file {
  width: 196px;
}

.tool-lines {
  width: 96px;
}

.tool-search {
  flex: 1 1 220px;
  min-width: 0;
}

/* ---------- 终端日志面板(单页特例) ---------- */
.pane-wrap {
  position: relative;
  border-top: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
}

.stale-badge {
  position: absolute;
  top: 10px;
  right: 16px;
  z-index: 1;
}

/* 高度让整页在常见屏上不出滚动条:页头 + 过滤条 + 底注 + 底部留白约 340px */
.pane {
  height: max(360px, calc(100vh - 340px));
  padding: 8px 0;
  overflow: auto;
  transition: opacity var(--motion-fast) var(--ease-out);

  &.is-stale {
    opacity: 0.55;
  }
}

.pane-skeleton {
  display: grid;
  gap: 10px;
  padding: 6px 16px;
}

.sk-line {
  display: grid;
  grid-template-columns: 172px 64px minmax(0, 1fr);
  gap: 12px;
  align-items: center;
}

.sk-ts {
  width: 150px;
  height: 11px;
  border-radius: var(--radius-md);
}

.sk-lv {
  width: 40px;
  height: 11px;
  border-radius: var(--radius-md);
}

.sk-msg {
  height: 12px;
  border-radius: var(--radius-md);
}

.row {
  display: grid;
  grid-template-columns: 172px 64px minmax(0, 1fr);
  gap: 12px;
  align-items: baseline;
  padding: 2px 16px;
  font-family: var(--font-mono);
  line-height: 1.55;
  border-left: 2px solid transparent;
  transition: background-color var(--motion-fast) var(--ease-out);

  &:hover {
    background: color-mix(in srgb, var(--ink-strong) 4%, transparent);
  }
}

/* 时间戳、级别是 mono 机器角标,可以小一号;日志正文要读,不小于 13.5 */
.r-ts {
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
  color: var(--ink-muted);
  white-space: nowrap;
}

.r-level {
  font-size: var(--text-xs);
  font-weight: 600;
  letter-spacing: 0.03em;
  white-space: nowrap;
}

.r-body {
  min-width: 0;
  font-size: var(--text-reading);
}

.r-logger {
  margin-right: 8px;
  color: var(--ink-muted);
}

.r-msg {
  color: var(--ink-body);
  word-break: break-word;
  white-space: pre-wrap;
}

/* 级别染色:左边竖条用点色,级别文字用 *-ink */
.lv-info .r-level {
  color: var(--ink-muted);
}

.lv-warn {
  border-left-color: var(--warning);
}

.lv-warn .r-level {
  color: var(--warning-ink);
}

.lv-error {
  background: color-mix(in srgb, var(--danger) 5%, transparent);
  border-left-color: var(--danger);
}

.lv-error .r-level {
  color: var(--danger-ink);
}

.lv-error .r-msg {
  color: var(--ink-strong);
}

/* DEBUG 整行压一档(原来是级别字 70% 透明);--ink-faint 不够当字用,这里用 --ink-muted */
.lv-debug .r-level,
.lv-debug .r-msg {
  color: var(--ink-muted);
}

/* ---------- 底注 ---------- */
.logs-foot {
  font-size: var(--text-sm);
  color: var(--ink-muted);

  b {
    font-family: var(--font-mono);
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--ink-strong);
  }
}

/* 窄屏:时间戳 + 级别一行,正文换到下一行占满,不被两列固定宽度挤成一条缝 */
@media (width <= 640px) {
  .row,
  .sk-line {
    grid-template-columns: max-content minmax(0, 1fr);
    gap: 2px 10px;
  }

  .row {
    padding-block: 4px;
  }

  .r-body,
  .sk-msg {
    grid-column: 1 / -1;
  }
}
</style>

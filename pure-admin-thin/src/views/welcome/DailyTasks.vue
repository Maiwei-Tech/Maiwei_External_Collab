<script setup lang="ts">
import { localProductImage } from "@/utils/imageDisplay";
import { prefetchPublicImages } from "@/utils/publicImageCache";
import { useUserStoreHook } from "@/store/modules/user";
import {
  computed,
  onActivated,
  onDeactivated,
  onMounted,
  onUnmounted,
  ref,
  watch
} from "vue";
import { useRouter } from "vue-router";
import {
  getMyDailyTasks,
  type DailyTasks,
  type DailyTaskRole
} from "@/api/portal";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import ListRow from "@/components/portal/ListRow.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import {
  taskRoles,
  selectedTaskRole,
  safeTaskRoute,
  taskCount,
  shanghaiDate,
  taskTimestamp,
  assignmentLabel,
  openingMetrics
} from "./daily-tasks.mjs";

const emit = defineEmits<{ visibility: [visible: boolean] }>();
const router = useRouter();
const user = useUserStoreHook();
const data = ref<DailyTasks | null>(null);
const loading = ref(true);
const failed = ref(false);
const selected = ref<DailyTaskRole | "">("");
const brokenImages = ref<Record<string, boolean>>({});
const roles = computed(() => taskRoles(data.value));
const visible = computed(
  () => loading.value || failed.value || roles.value.length > 0
);
const artwork = computed(() =>
  selected.value === "artwork" ? data.value?.artwork : null
);
const opening = computed(() =>
  selected.value === "opening" ? data.value?.opening : null
);
const section = computed(() => artwork.value || opening.value);
const heading = computed(() =>
  selected.value === "artwork"
    ? "今日作图任务"
    : selected.value === "opening"
      ? "今日开品任务"
      : "今日任务"
);
const openingCounts = computed(() => openingMetrics(opening.value));
const destination = computed(() => safeTaskRoute(section.value?.route));
const artworkItems = computed(() => artwork.value?.items.slice(0, 5) || []);
const openingItems = computed(() => opening.value?.items.slice(0, 5) || []);
let inFlight = false;
let active = true;
let disposed = false;
let loadedAt = 0;
let imageController: AbortController | undefined;
let midnightTimer: ReturnType<typeof setTimeout> | undefined;
watch(visible, value => emit("visibility", value), { immediate: true });

function scheduleNextDay() {
  if (midnightTimer) clearTimeout(midnightTimer);
  if (!active || disposed) return;
  const start = Date.parse(`${shanghaiDate()}T00:00:00+08:00`);
  midnightTimer = setTimeout(
    () => {
      if (document.visibilityState === "visible") void load();
    },
    Math.max(1000, start + 86400000 - Date.now() + 1000)
  );
}

async function load() {
  if (inFlight || disposed || !active) return;
  inFlight = true;
  loading.value = true;
  failed.value = false;
  const account = user.username;
  const controller = new AbortController();
  imageController = controller;
  try {
    const result = await getMyDailyTasks();
    if (disposed || controller.signal.aborted || account !== user.username) return;
    await prefetchPublicImages([
      ...(result.artwork?.items || []).map(item => item.image_url),
      ...(result.opening?.items || []).map(item => item.image_url)
    ], controller.signal);
    if (disposed || !active || controller.signal.aborted || account !== user.username) return;
    data.value = result;
    selected.value = selectedTaskRole(result, selected.value);
    loadedAt = Date.now();
  } catch {
    if (disposed || controller.signal.aborted || account !== user.username) return;
    // A failed refresh must not leave yesterday's tasks labelled as today.
    data.value = null;
    failed.value = true;
  } finally {
    inFlight = false;
    if (!disposed) {
      loading.value = false;
      scheduleNextDay();
    }
  }
}

function refreshOnReturn() {
  if (!active || document.visibilityState !== "visible") return;
  if (
    !loadedAt ||
    data.value?.date !== shanghaiDate() ||
    Date.now() - loadedAt >= 300000
  )
    void load();
}

function openTasks() {
  if (destination.value) void router.push(destination.value);
}

function setsLabel(value: number | null) {
  return value == null ? "套数待主管确定" : `主管预估 ${taskCount(value)} 套`;
}

function lineLabel(value: string) {
  return value === "puhuo" ? "铺货" : value === "jingpu" ? "精铺" : "";
}

onMounted(() => {
  void load();
  window.addEventListener("focus", refreshOnReturn);
  document.addEventListener("visibilitychange", refreshOnReturn);
});
onActivated(() => {
  active = true;
  refreshOnReturn();
  scheduleNextDay();
});
onDeactivated(() => {
  active = false;
  imageController?.abort();
  if (midnightTimer) clearTimeout(midnightTimer);
});
onUnmounted(() => {
  disposed = true;
  imageController?.abort();
  if (midnightTimer) clearTimeout(midnightTimer);
  window.removeEventListener("focus", refreshOnReturn);
  document.removeEventListener("visibilitychange", refreshOnReturn);
});
</script>

<template>
  <section v-if="visible" class="daily-tasks" aria-label="我的今日任务">
    <div class="task-head">
      <h4>{{ heading }}</h4>
      <span v-if="data" class="task-date">{{
        data.date.replaceAll("-", "/")
      }}</span>
      <button
        type="button"
        class="task-link task-refresh"
        :disabled="loading"
        @click="load"
      >
        {{ loading ? "加载中…" : "刷新" }}
      </button>
    </div>
    <SegmentedControl
      v-if="roles.length > 1"
      v-model="selected"
      :options="roles"
      aria-label="我的任务身份"
      class="task-roles"
    />

    <div
      v-if="loading"
      class="task-skeleton"
      aria-busy="true"
      aria-label="正在加载今日任务"
    >
      <span class="motion-skeleton task-skeleton-summary" />
      <span v-for="i in 3" :key="i" class="motion-skeleton task-skeleton-row" />
    </div>
    <EmptyState
      v-else-if="failed"
      size="compact"
      title="今日任务暂时无法加载"
      description="请重试，或从原工作台继续处理。"
    >
      <el-button class="studio-ghost" size="small" @click="load"
        >重试</el-button
      >
    </EmptyState>
    <template v-else-if="section">
      <EmptyState
        v-if="section.status !== 'available'"
        size="compact"
        title="任务数据暂不可用"
        :description="section.message || '请稍后重试。'"
      >
        <el-button class="studio-ghost" size="small" @click="load"
          >重试</el-button
        >
      </EmptyState>
      <template v-else-if="artwork">
        <MetricGrid plain class="task-metrics">
          <MetricCard
            label="今日分配"
            :value="taskCount(artwork.today_assigned)"
          />
          <MetricCard label="未完成" :value="taskCount(artwork.pending)" />
          <MetricCard label="任务合计" :value="taskCount(artwork.total)" />
        </MetricGrid>
        <p class="task-caption">今天新分配与此前未完成的作图任务</p>
        <div
          v-if="artworkItems.length"
          class="task-list"
          tabindex="0"
          aria-label="作图任务列表"
        >
          <ListRow
            v-for="item in artworkItems"
            :key="item.sku"
            :title="item.sku"
            :meta="item.title || '产品名称未记录'"
          >
            <template #leading>
              <span class="task-image" aria-hidden="true">
                <img
                  v-if="item.image_url && !brokenImages[item.image_url]"
                  :src="localProductImage(item.image_url, true)"
                  alt=""
                  loading="lazy"
                  referrerpolicy="no-referrer"
                  @error="brokenImages[item.image_url] = true"
                />
                <span v-else>暂无图</span>
              </span>
            </template>
            <div class="task-facts">
              <StatusBadge
                :tone="item.state === 'done' ? 'success' : 'neutral'"
                >{{ item.state_label }}</StatusBadge
              >
              <span v-if="lineLabel(item.business_line)">{{
                lineLabel(item.business_line)
              }}</span>
              <span>{{ setsLabel(item.estimated_sets) }}</span>
              <span>{{ assignmentLabel(item.assigned_at, data?.date) }}</span>
            </div>
          </ListRow>
        </div>
        <EmptyState
          v-else
          size="compact"
          title="当前没有待处理的作图任务"
          description="新任务分配后会显示在这里。"
        />
      </template>
      <template v-else-if="opening">
        <MetricGrid plain class="task-metrics">
          <MetricCard
            v-for="metric in openingCounts"
            :key="metric.label"
            :label="metric.label"
            :value="metric.value"
          />
        </MetricGrid>
        <p class="task-caption">
          已录入按领星开品源记录核对，不代表审核通过或绩效完成。
        </p>
        <p
          v-if="opening.message && opening.source_status !== 'records_only'"
          class="task-caption"
        >
          {{ opening.message }}
        </p>
        <div class="task-list-head">今日开品记录</div>
        <div
          v-if="openingItems.length"
          class="task-list"
          tabindex="0"
          aria-label="今日开品记录列表"
        >
          <ListRow
            v-for="item in openingItems"
            :key="item.sku"
            :title="item.sku"
            :meta="item.title || '产品名称未记录'"
          >
            <template #leading>
              <span class="task-image" aria-hidden="true">
                <img
                  v-if="item.image_url && !brokenImages[item.image_url]"
                  :src="localProductImage(item.image_url, true)"
                  alt=""
                  loading="lazy"
                  referrerpolicy="no-referrer"
                  @error="brokenImages[item.image_url] = true"
                />
                <span v-else>暂无图</span>
              </span>
            </template>
            <span class="task-record-time">{{
              taskTimestamp(item.created_at).slice(11) || "时间未记录"
            }}</span>
          </ListRow>
        </div>
        <EmptyState
          v-else
          size="compact"
          :title="
            opening.source_count == null
              ? '今日记录待核实'
              : opening.target == null
                ? '今日未安排'
                : '今天还没有开品记录'
          "
          :description="
            opening.source_count == null
              ? '数据暂未核实，请稍后刷新。'
              : opening.target == null
                ? '暂无今日开品目标，已发布的安排会显示在这里。'
                : '开品录入后，领星源记录同步到系统即可查看。'
          "
        />
      </template>
      <div class="task-foot">
        <span v-if="section.has_more">显示前 5 条，更多任务进入工作台查看</span>
        <button
          v-if="destination"
          type="button"
          class="task-link"
          @click="openTasks"
        >
          {{ selected === "artwork" ? "打开美工工作台" : "查看开品任务" }}
          <IconifyIconOffline icon="ep/arrow-right" />
        </button>
      </div>
    </template>
  </section>
</template>

<style scoped lang="scss">
.daily-tasks {
  padding-bottom: 16px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--line);
}
.task-head {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  margin-bottom: 14px;
  h4 {
    margin: 0;
    font-size: var(--text-md);
    font-weight: 600;
    color: var(--ink-strong);
  }
}
.task-date,
.task-caption,
.task-facts,
.task-record-time,
.task-foot {
  font-size: var(--text-reading);
  line-height: 1.5;
  color: var(--ink-muted);
}
.task-date {
  font-variant-numeric: tabular-nums;
}
.task-link {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  min-height: 32px;
  padding: 0;
  font: inherit;
  font-size: var(--text-reading);
  color: var(--ink-body);
  background: none;
  border: 0;
  cursor: pointer;
  &:hover {
    color: var(--brand-ink);
  }
  &:disabled {
    color: var(--ink-muted);
    cursor: wait;
  }
  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}
.task-refresh {
  margin-left: auto;
}
.task-roles {
  margin-bottom: 14px;
}
.task-metrics {
  :deep(.portal-metric) {
    padding: 0 12px;
  }
  :deep(.portal-metric:first-child) {
    padding-left: 0;
  }
  :deep(.pm-num) {
    font-size: var(--text-xl);
  }
}
.task-caption {
  margin: 10px 0;
}
.task-list-head {
  padding: 4px 0 8px;
  font-size: var(--text-reading);
  font-weight: 600;
  color: var(--ink-body);
}
.task-list {
  max-height: 290px;
  overflow-y: auto;
  overscroll-behavior: contain;
  :deep(.portal-row) {
    padding: 10px 0;
    align-items: start;
  }
  :deep(.prow-title) {
    overflow-wrap: anywhere;
  }
  :deep(.prow-meta) {
    display: -webkit-box;
    overflow: hidden;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
  }
  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}
.task-image {
  display: grid;
  flex: 0 0 48px;
  width: 48px;
  height: 48px;
  overflow: hidden;
  font-size: var(--text-sm);
  color: var(--ink-muted);
  place-items: center;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-control);
  img {
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
}
.task-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  align-items: center;
}
.task-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
  padding-top: 10px;
  .task-link {
    margin-left: auto;
  }
}
.task-skeleton {
  display: grid;
  gap: 12px;
  padding: 8px 0;
}
.task-skeleton-summary {
  width: 75%;
  height: 48px;
  border-radius: var(--radius-control);
}
.task-skeleton-row {
  height: 50px;
  border-radius: var(--radius-control);
}
@media (max-width: 480px) {
  .task-metrics :deep(.portal-metric) {
    padding: 0 8px;
  }
  .task-metrics :deep(.pm-num) {
    font-size: var(--text-lg);
  }
  .task-link {
    min-height: 44px;
  }
}
</style>

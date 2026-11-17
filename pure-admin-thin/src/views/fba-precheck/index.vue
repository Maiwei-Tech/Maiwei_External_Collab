<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { onBeforeRouteLeave, useRoute, useRouter } from "vue-router";
import type { UploadFile } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  getPrecheckMeta,
  getPrecheckRecord,
  getPrecheckRecords,
  previewPrecheck,
  checkPrecheckBatch,
  type CheckStatus,
  type PrecheckItem,
  type PrecheckMeta,
  type PrecheckRecord,
  type PrecheckRecordSummary,
  type PrecheckResult
} from "@/api/fba-precheck";
import {
  findings,
  labels,
  matches,
  reportCsv,
  tones,
  type ResultFilter
} from "./logic";

defineOptions({ name: "FbaPrecheck" });

const meta = ref<PrecheckMeta>();
const accessError = ref("");
const error = ref("");
const file = ref<File>();
const upload = ref();
const plan = ref<PrecheckRecord>();
const results = ref<Record<number, PrecheckResult>>({});
const busy = ref(false);
const reading = ref(false);
const stopRequested = ref(false);
const stopped = ref(false);
const search = ref("");
const filter = ref<ResultFilter>("all");
const page = ref(1);
const activeRows = ref<number[]>([]);
const loadingRecord = ref(false);
const restoredMessage = ref("");
const historyOpen = ref(false);
const historyLoading = ref(false);
const historyError = ref("");
const history = ref<PrecheckRecordSummary[]>([]);
const historyPage = ref(1);
const historyTotal = ref(0);
const route = useRoute();
const router = useRouter();
let controller = new AbortController();
let generation = 0;
let pollTimer: ReturnType<typeof setTimeout> | undefined;
const locked = computed(
  () => busy.value || loadingRecord.value || !!plan.value?.running
);

const rows = computed(() =>
  (plan.value?.items ?? []).map(item => ({
    item,
    result: results.value[item.row_number]
  }))
);
const filtered = computed(() =>
  rows.value.filter(row => matches(row, filter.value, search.value))
);
const visible = computed(() =>
  filtered.value.slice((page.value - 1) * 50, page.value * 50)
);
const processed = computed(() => Object.keys(results.value).length);
const incomplete = computed(() =>
  rows.value.filter(row => !row.result?.complete)
);
const counts = computed(() => {
  const value = { blocked: 0, review: 0, unknown: 0, pass: 0 };
  for (const row of rows.value) value[row.result?.status ?? "unknown"] += 1;
  return value;
});
const statuses: CheckStatus[] = ["blocked", "review", "unknown", "pass"];
const progress = computed(() =>
  loadingRecord.value
    ? "正在读取已保存的查询记录…"
    : reading.value
      ? "正在读取计划表…"
      : busy.value
        ? `${stopRequested.value ? "正在停止，等待当前批次保存" : "正在查询 Amazon"} · 已保存 ${processed.value} / ${rows.value.length} 行`
        : plan.value?.running
          ? `后台正在完成一批查询 · 已保存 ${processed.value} / ${rows.value.length} 行`
          : stopped.value
            ? `已停止 · 已保存 ${processed.value} / ${rows.value.length} 行`
            : processed.value
              ? `已保存 ${processed.value} / ${rows.value.length} 行检查结果`
              : "尚未开始检查"
);

watch([filter, search], () => {
  page.value = 1;
});
watch(
  () => filtered.value.length,
  length => {
    page.value = Math.min(page.value, Math.max(1, Math.ceil(length / 50)));
  }
);
watch(
  () => route.query.record,
  id => {
    if (!meta.value || route.path !== "/fba-precheck/index") return;
    if (typeof id === "string") {
      if (id !== plan.value?.id) void openRecord(id);
    } else if (plan.value) {
      clearPlan();
    }
  }
);

function errorText(cause: unknown) {
  const detail = (cause as { response?: { data?: { detail?: unknown } } })
    ?.response?.data?.detail;
  return typeof detail === "string"
    ? detail
    : "连接中断、超时或服务暂不可用。已返回的结果保存在后台；请刷新记录确认当前批次是否已保存，再继续查询。";
}

async function loadMeta() {
  loadingRecord.value = true;
  accessError.value = "";
  try {
    meta.value = await getPrecheckMeta(controller.signal);
    await loadHistory();
    if (controller.signal.aborted) return;
    const id =
      typeof route.query.record === "string"
        ? route.query.record
        : history.value[0]?.id;
    if (id) await openRecord(id);
  } catch (cause) {
    if (!controller.signal.aborted) {
      meta.value = undefined;
      accessError.value = errorText(cause);
    }
  } finally {
    loadingRecord.value = false;
  }
}

function formatTime(value?: string | null) {
  return value ? value.replace("T", " ").replace("+08:00", "") : "尚未查询";
}

function rememberRecord(id?: string) {
  if (route.query.record === id || (!id && !route.query.record)) return;
  const query = { ...route.query };
  if (id) query.record = id;
  else delete query.record;
  void router.replace({ path: route.path, query });
}

function applyRecord(record: PrecheckRecord) {
  plan.value = record;
  results.value = Object.fromEntries(
    record.results.map(result => [result.row_number, result])
  );
  activeRows.value = record.active_rows;
}

async function loadHistory() {
  const signal = controller.signal;
  historyLoading.value = true;
  historyError.value = "";
  try {
    const response = await getPrecheckRecords(historyPage.value, signal);
    if (signal.aborted) return;
    history.value = response.items;
    historyTotal.value = response.total;
  } catch (cause) {
    if (!signal.aborted) historyError.value = errorText(cause);
  } finally {
    historyLoading.value = false;
  }
}

function schedulePoll() {
  clearTimeout(pollTimer);
  if (plan.value?.running) pollTimer = setTimeout(refreshSavedRecord, 3000);
}

async function refreshSavedRecord() {
  const id = plan.value?.id;
  const version = generation;
  if (!id) return;
  try {
    const record = await getPrecheckRecord(id, controller.signal);
    if (version !== generation) return;
    applyRecord(record);
    schedulePoll();
  } catch (cause) {
    if (version !== generation) return;
    error.value = errorText(cause);
    const status = (cause as { response?: { status?: number } })?.response
      ?.status;
    if (status === 403 || status === 404) {
      plan.value = undefined;
      results.value = {};
      activeRows.value = [];
    }
  }
}

async function openRecord(id: string) {
  dispose();
  controller = new AbortController();
  const version = generation;
  loadingRecord.value = true;
  error.value = "";
  file.value = undefined;
  try {
    const record = await getPrecheckRecord(id, controller.signal);
    if (version !== generation) return;
    applyRecord(record);
    search.value = "";
    filter.value = "all";
    stopped.value = false;
    historyOpen.value = false;
    restoredMessage.value =
      "已恢复后台保存的记录，本次打开没有重新查询 Amazon。";
    rememberRecord(id);
    schedulePoll();
  } catch (cause) {
    if (version !== generation) return;
    plan.value = undefined;
    results.value = {};
    error.value = errorText(cause);
  } finally {
    if (version === generation) loadingRecord.value = false;
  }
}

function selectFile(value: UploadFile) {
  if (locked.value || !value.raw) return;
  clearPlan();
  const selected = value.raw;
  if (!/\.(xlsx|xls)$/i.test(selected.name) || selected.size === 0)
    error.value = "请选择非空的 .xlsx 或 .xls 发货计划表";
  else if (selected.size > (meta.value?.max_file_bytes ?? 20 * 1024 * 1024))
    error.value = "文件超过 20 MB，请精简后重传";
  else file.value = selected;
  upload.value?.clearFiles();
}

function clearPlan() {
  dispose();
  controller = new AbortController();
  file.value = undefined;
  plan.value = undefined;
  results.value = {};
  error.value = "";
  search.value = "";
  filter.value = "all";
  page.value = 1;
  stopped.value = false;
  restoredMessage.value = "";
  activeRows.value = [];
  rememberRecord();
}

async function run(items?: PrecheckItem[], refresh = false) {
  if (locked.value || !meta.value || (!items && !file.value)) return;
  const version = ++generation;
  controller = new AbortController();
  busy.value = true;
  stopped.value = false;
  stopRequested.value = false;
  error.value = "";
  restoredMessage.value = "";
  try {
    if (!items) {
      reading.value = true;
      plan.value = undefined;
      results.value = {};
      filter.value = "all";
      search.value = "";
      page.value = 1;
      const next = await previewPrecheck(file.value!, controller.signal);
      if (version !== generation) return;
      applyRecord(next);
      rememberRecord(next.id);
      items = next.items;
      reading.value = false;
      if (next.reused) {
        restoredMessage.value =
          "这张表已有查询记录，已打开保存的结果，没有重复查询。可继续未完成项，或主动重新查询 Amazon。";
        schedulePoll();
        return;
      }
    }
    const recordId = plan.value!.id;
    for (let start = 0; start < items.length; start += meta.value.batch_size) {
      if (stopRequested.value || version !== generation) break;
      const batch = items.slice(start, start + meta.value.batch_size);
      activeRows.value = batch.map(item => item.row_number);
      // 重查期间移除旧结论，避免把上次通过当作本次仍然有效。
      for (const item of batch) delete results.value[item.row_number];
      const response = await checkPrecheckBatch(
        recordId,
        activeRows.value,
        refresh,
        controller.signal
      );
      if (version !== generation) return;
      for (const result of response.results)
        results.value[result.row_number] = result;
      plan.value = {
        ...plan.value!,
        ...response,
        results: Object.values(results.value)
      };
      activeRows.value = [];
    }
    if (version === generation) stopped.value = stopRequested.value;
  } catch (cause) {
    if (version === generation) {
      error.value = errorText(cause);
      await refreshSavedRecord();
    }
  } finally {
    if (version === generation) {
      busy.value = false;
      reading.value = false;
      if (!plan.value?.running) activeRows.value = [];
      void loadHistory();
    }
  }
}

function retryIncomplete() {
  run(
    incomplete.value.map(row => row.item),
    true
  );
}
function pickStatus(status: CheckStatus) {
  filter.value = filter.value === status ? "all" : status;
}
function exportReport() {
  if (!plan.value) return;
  const url = URL.createObjectURL(
    new Blob([reportCsv(plan.value.shop_name, filtered.value)], {
      type: "text/csv;charset=utf-8"
    })
  );
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${plan.value.shop_name}-发货前检查.csv`;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function dispose() {
  clearTimeout(pollTimer);
  generation += 1;
  controller.abort();
  busy.value = false;
  reading.value = false;
  loadingRecord.value = false;
}
onMounted(loadMeta);
onBeforeRouteLeave((to, from) => {
  // 记录编号只更新当前页地址；权限路由重建时也不能误停本页的进度轮询。
  if (to.path !== from.path) dispose();
});
onBeforeUnmount(dispose);
</script>

<template>
  <div class="fba-precheck">
    <PageHeader
      title="FBA 发货前检查"
      icon="ri/search-line"
      subtitle="仓库打包前，先检查商品资料和当前入仓资格"
    >
      <el-button
        class="studio-ghost"
        :disabled="busy || !meta"
        @click="
          historyOpen = true;
          loadHistory();
        "
      >
        我的查询记录
      </el-button>
    </PageHeader>
    <NoticeBar
      v-if="accessError"
      tone="danger"
      title="暂时无法使用检查工具"
      :description="accessError"
    >
      <template #actions
        ><el-button class="studio-ghost" @click="loadMeta"
          >重新加载</el-button
        ></template
      >
    </NoticeBar>
    <SectionCard
      title="上传运营发货计划表"
      subtitle="沿用现有模板：A3 填店铺，商品行填写 SKU、MSKU 和计划发货数量"
      variant="strong"
    >
      <div class="input-row">
        <el-upload
          ref="upload"
          class="plan-upload"
          drag
          accept=".xlsx,.xls"
          :auto-upload="false"
          :show-file-list="false"
          :disabled="locked || !meta"
          :on-change="selectFile"
        >
          <IconifyIconOffline icon="ri/upload-2-line" class="upload-icon" />
          <div class="file-name">
            {{ file?.name ?? plan?.file_name ?? "点击选择或拖入发货计划表" }}
          </div>
          <div class="muted">
            {{
              file || plan
                ? "点击可更换文件，已有记录保留"
                : ".xlsx / .xls，最大 20 MB"
            }}
          </div>
        </el-upload>
        <div class="input-help">
          <p>
            实发数量、箱数和箱规可以留空。计划数量为 0
            的商品跳过，缺失或错误的数量会列为问题。
          </p>
          <p>
            FNSKU 用于核对商品标签；有 ASIN 时一并核对。每表最多
            {{ meta?.max_items ?? 1000 }} 行。
          </p>
          <p class="muted">
            查询结果自动保存；相同表格会打开已有记录。查看记录不会重新查询
            Amazon。
          </p>
          <div class="actions">
            <el-button
              class="studio-primary"
              :disabled="(!file && !plan) || !meta || locked"
              @click="plan ? run(plan.items, true) : run()"
              >{{ plan ? "重新查询 Amazon（整表）" : "开始检查" }}</el-button
            >
            <el-button
              v-if="busy"
              class="studio-ghost"
              :disabled="stopRequested"
              @click="stopRequested = true"
              >{{ stopRequested ? "等待当前批次结束" : "停止检查" }}</el-button
            >
            <el-button
              v-else-if="file || plan"
              class="studio-ghost"
              :disabled="locked"
              @click="clearPlan"
              >换一张表</el-button
            >
          </div>
        </div>
      </div>
      <p
        v-if="busy || plan || loadingRecord"
        class="progress"
        role="status"
        aria-live="polite"
      >
        {{ progress }}
      </p>
      <NoticeBar
        v-if="error"
        tone="danger"
        title="本次检查未完成"
        :description="error"
      >
        <template v-if="plan" #actions>
          <el-button
            class="studio-ghost"
            :disabled="busy"
            @click="openRecord(plan.id)"
            >刷新已保存记录</el-button
          >
        </template>
      </NoticeBar>
    </SectionCard>
    <NoticeBar
      tone="info"
      title="本次能检查什么"
      description="检查商品编码、包装资料、当前入仓资格和预处理要求。未发现问题表示本轮已检查项未发现异常；实际包装、运输外箱、装箱数量、账户库容和正式货件方案仍需后续核实。检查不会创建货件。"
    />
    <template v-if="plan">
      <NoticeBar
        tone="info"
        title="查询记录已保存"
        :description="`${restoredMessage || '每批结果返回后自动保存，刷新后可继续查看。'} 最近查询：${formatTime(plan.last_checked_at)}（北京时间）。各行以检查时间为准；需要最新状态时，请主动重新查询。`"
      />
      <MetricGrid>
        <MetricCard
          v-for="status in statuses"
          :key="status"
          :label="labels[status]"
          :value="counts[status]"
          unit="行"
          :tone="
            status === 'blocked'
              ? 'danger'
              : status === 'review'
                ? 'warning'
                : 'default'
          "
          clickable
          :active="filter === status"
          @click="pickStatus(status)"
        />
      </MetricGrid>
      <SectionCard
        :title="`${plan.shop_name} · 检查结果`"
        :subtitle="`共 ${rows.length} 行商品${plan.skipped_zero ? `，已跳过 ${plan.skipped_zero} 行零计划量` : ''}`"
        flush
      >
        <template #extra>
          <el-button
            v-if="incomplete.length"
            class="studio-ghost"
            :disabled="locked"
            @click="retryIncomplete"
            >重查未完成（{{ incomplete.length }}）</el-button
          >
        </template>
        <div class="result-toolbar">
          <el-input
            v-model="search"
            placeholder="搜索 SKU、ASIN 或问题"
            aria-label="搜索检查结果"
            clearable
          />
          <el-select v-model="filter" aria-label="筛选检查状态">
            <el-option label="全部结果" value="all" />
            <el-option label="仅看需处理 / 未完成" value="attention" />
            <el-option
              v-for="status in statuses"
              :key="status"
              :label="labels[status]"
              :value="status"
            />
          </el-select>
          <span class="muted">当前 {{ filtered.length }} 行</span>
          <el-button
            class="studio-ghost"
            :disabled="locked || !filtered.length"
            @click="exportReport"
            >导出当前筛选</el-button
          >
        </div>
        <p v-if="incomplete.length && !locked" class="scope-note">
          仍有
          {{ incomplete.length }}
          行含未完成项；已发现的问题已保留。可重查未完成项，或修正原表后重新上传。
        </p>
        <el-table
          :data="visible"
          class="studio-table"
          row-key="item.row_number"
        >
          <el-table-column type="expand" width="44">
            <template #default="{ row }">
              <div v-if="row.result" class="check-details">
                <p class="muted">
                  检查时间：{{
                    row.result.checked_at
                      .replace("T", " ")
                      .replace("+08:00", "")
                  }}（北京时间）<span v-if="row.result.amazon_name">
                    · Amazon 商品：{{ row.result.amazon_name }}</span
                  >
                </p>
                <div
                  v-for="finding in row.result.checks"
                  :key="finding.key"
                  class="finding"
                >
                  <div>
                    <strong>{{ finding.label }}</strong
                    ><StatusBadge :tone="tones[finding.status]">{{
                      labels[finding.status]
                    }}</StatusBadge>
                  </div>
                  <div>
                    <p>{{ finding.message }}</p>
                    <p v-if="finding.action" class="muted">
                      建议：{{ finding.action }}
                    </p>
                    <p v-if="finding.codes.length" class="code">
                      {{ finding.codes.join(" · ") }}
                    </p>
                  </div>
                </div>
              </div>
              <p v-else class="scope-note">
                {{
                  activeRows.includes(row.item.row_number)
                    ? "正在查询本批商品，返回后显示各项结果。"
                    : "尚未取得检查结果，可开始检查或重查未完成。"
                }}
              </p>
            </template>
          </el-table-column>
          <el-table-column label="商品 / MSKU" min-width="235">
            <template #default="{ row }"
              ><strong class="code">{{ row.item.sku || "缺少 SKU" }}</strong>
              <div>{{ row.item.name || "未填写品名" }}</div>
              <div class="muted code">{{ row.item.msku || "缺少 MSKU" }}</div>
              <span class="muted"
                >原表第 {{ row.item.row_number }} 行</span
              ></template
            >
          </el-table-column>
          <el-table-column label="计划件数" width="100" align="right"
            ><template #default="{ row }"
              ><span class="code">{{
                row.item.quantity ?? "待填写"
              }}</span></template
            ></el-table-column
          >
          <el-table-column label="检查结论" width="155">
            <template #default="{ row }"
              ><StatusBadge
                :tone="row.result ? tones[row.result.status] : 'neutral'"
                >{{
                  row.result
                    ? labels[row.result.status]
                    : activeRows.includes(row.item.row_number)
                      ? "检查中"
                      : "尚未检查"
                }}</StatusBadge
              >
              <div
                v-if="
                  row.result &&
                  !row.result.complete &&
                  row.result.status !== 'unknown'
                "
                class="muted"
              >
                另有未完成项
              </div></template
            >
          </el-table-column>
          <el-table-column label="Amazon 编码" min-width="165">
            <template #default="{ row }"
              ><div class="code">
                {{ row.result?.amazon_asin || "ASIN 待核实" }}
              </div>
              <div class="muted code">
                {{ row.result?.amazon_fnsku || "FNSKU 待核实" }}
              </div></template
            >
          </el-table-column>
          <el-table-column label="问题与下一步" min-width="330">
            <template #default="{ row }">
              <div
                v-for="finding in findings(row)"
                :key="finding.key"
                class="row-finding"
              >
                <span>{{ finding.label }}：{{ finding.message }}</span>
                <div v-if="finding.action" class="muted">
                  {{ finding.action }}
                </div>
              </div>
              <span v-if="!row.result" class="muted">{{
                activeRows.includes(row.item.row_number)
                  ? "正在查询 Amazon…"
                  : "尚未取得结果"
              }}</span>
              <span v-else-if="!findings(row).length" class="muted"
                >已检查项未发现问题，展开查看包装资料与贴标要求。</span
              >
            </template>
          </el-table-column>
          <template #empty
            ><EmptyState
              title="没有匹配的商品"
              description="调整状态筛选或搜索内容后查看。"
              size="compact"
          /></template>
        </el-table>
        <template #footer
          ><el-pagination
            v-model:current-page="page"
            :page-size="50"
            :total="filtered.length"
            layout="prev, pager, next"
        /></template>
      </SectionCard>
    </template>
    <el-drawer
      v-model="historyOpen"
      title="我的查询记录"
      class="studio-drawer"
      size="min(760px, calc(100vw - 24px))"
      append-to-body
    >
      <p class="history-hint">
        按账号保存，只有仍有店铺权限的记录会显示。打开记录不会查询
        Amazon；重新查询会更新该表的结果。
      </p>
      <NoticeBar
        v-if="historyError"
        tone="danger"
        title="记录加载失败"
        :description="historyError"
      >
        <template #actions
          ><el-button class="studio-ghost" @click="loadHistory"
            >重新加载</el-button
          ></template
        >
      </NoticeBar>
      <div v-loading="historyLoading" :inert="historyLoading || undefined">
        <el-table :data="history" class="studio-table">
          <el-table-column label="计划表 / 店铺" min-width="220">
            <template #default="{ row }"
              ><strong>{{ row.file_name }}</strong>
              <div>{{ row.shop_name }}</div></template
            >
          </el-table-column>
          <el-table-column label="已保存进度" min-width="135">
            <template #default="{ row }">
              <div>{{ row.checked_rows }} / {{ row.total_rows }} 行已返回</div>
              <StatusBadge :tone="row.running ? 'warning' : 'neutral'">{{
                row.running
                  ? "当前批次查询中"
                  : row.completed_rows === row.total_rows
                    ? "检查完整"
                    : "有未完成项"
              }}</StatusBadge>
            </template>
          </el-table-column>
          <el-table-column label="最近查询（北京时间）" min-width="175">
            <template #default="{ row }">{{
              formatTime(row.last_checked_at)
            }}</template>
          </el-table-column>
          <el-table-column label="操作" width="90" fixed="right">
            <template #default="{ row }"
              ><el-button
                class="studio-ghost"
                :disabled="busy || loadingRecord"
                @click="openRecord(row.id)"
                >查看</el-button
              ></template
            >
          </el-table-column>
          <template #empty
            ><EmptyState
              title="暂无查询记录"
              description="上传计划表后，查询进度和结果会保存到这里。"
              size="compact"
          /></template>
        </el-table>
      </div>
      <template #footer>
        <el-pagination
          v-model:current-page="historyPage"
          :page-size="20"
          :total="historyTotal"
          :disabled="historyLoading"
          layout="total, prev, pager, next"
          @current-change="loadHistory"
        />
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.history-hint {
  margin: 0 0 16px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.fba-precheck {
  display: grid;
  gap: 16px;
  min-width: 0;
  padding: 16px;
  font-size: var(--text-base);
  color: var(--ink-body);

  p {
    margin: 0;
  }

  .muted {
    font-size: var(--text-reading);
    color: var(--ink-muted);
  }

  .code {
    font-family: var(--font-mono);
    font-size: var(--text-reading);
    overflow-wrap: anywhere;
  }

  .input-row {
    display: grid;
    grid-template-columns: minmax(240px, 1fr) minmax(300px, 2fr);
    gap: 24px;
    align-items: center;
  }

  .plan-upload {
    min-width: 0;
  }

  .upload-icon {
    width: 24px;
    height: 24px;
    margin-bottom: 8px;
    color: var(--ink-muted);
  }

  .file-name {
    margin-bottom: 6px;
    overflow-wrap: anywhere;
  }

  .input-help {
    display: grid;
    gap: 12px;
    line-height: 1.65;
  }

  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }

  .actions :deep(.el-button + .el-button) {
    margin-left: 0;
  }

  .progress {
    margin-top: 16px;
    font-weight: 600;
  }

  .result-toolbar {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    align-items: center;
    padding: 14px 16px;
  }

  .result-toolbar :deep(.el-input) {
    max-width: 260px;
  }

  .result-toolbar :deep(.el-select) {
    width: 200px;
  }

  .scope-note {
    padding: 0 16px 14px;
    font-size: var(--text-reading);
    color: var(--ink-muted);
  }

  .check-details {
    padding: 16px 24px;
    background: var(--surface-sunken);
  }

  .finding {
    display: grid;
    grid-template-columns: 155px minmax(0, 1fr);
    gap: 16px;
    padding: 14px 0;
    border-bottom: 1px solid var(--line);
  }

  .finding:last-child {
    border-bottom: 0;
  }

  .finding strong {
    display: block;
    margin-bottom: 6px;
  }

  .finding p + p {
    margin-top: 6px;
  }

  .row-finding + .row-finding {
    margin-top: 10px;
  }

  :deep(.el-upload) {
    width: 100%;
  }

  :deep(.el-upload-dragger) {
    padding: 20px 16px;
    background: var(--surface-panel);
    border-radius: var(--radius-control);
  }

  :deep(.el-table__empty-text) {
    width: 100%;
    line-height: normal;
  }

  :deep(.el-table .cell) {
    overflow-wrap: anywhere;
  }
}

@media (width <= 720px) {
  .fba-precheck {
    padding: 10px;

    .input-row,
    .finding {
      grid-template-columns: minmax(0, 1fr);
      gap: 12px;
    }

    .result-toolbar :deep(.el-input),
    .result-toolbar :deep(.el-select) {
      width: 100%;
      max-width: none;
    }

    .check-details {
      padding: 12px;
    }
  }
}
</style>

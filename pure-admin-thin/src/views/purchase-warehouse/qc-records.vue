<script setup lang="ts">
/**
 * 质检记录 · 电脑版(批次 H,拍板 13 / 16 / 31;计划 §六)。
 *
 * 手机上的历史屏是「刚做完那单回头看一眼」;这里是坐下来回头查 ——
 * **全量**(在做的 / 等确认的 / 已完成的 / 预检过的子件),按人、按时间、按状态筛,能导出。
 * 有「质检」菜单就能看全部人的(拍板 31)。
 *
 * 一行 = 一个质检单元,或一件预检过的子件(类型「子件」)。筛选一律交给后端 ——
 * 端点是分页的,前端只筛得动当前这一页;列表与导出共用后端同一套筛选(build_records_query)。
 *
 * 🔴 表格的列名与后端 service.RECORD_COLUMNS(导出的表头)同序同字,有守卫钉着 ——
 *    加 / 删 / 改一列要两边一起改,否则「导出来的和看到的对不上」。
 */
import { ref, reactive, computed, onMounted } from "vue";
import { ElMessage } from "element-plus";
import dayjs from "dayjs";
import PageHeader from "@/components/portal/PageHeader.vue";
import PoUrgencyBadge from "./PoUrgencyBadge.vue";
import { usePoUrgency } from "./usePoUrgency";
import { assemblyExceptionUrl } from "@/api/warehouse-assembly-exceptions";
import {
  listQcRecords,
  exportQcRecords,
  QC_RECORD_STATUSES,
  type QcRecord,
  type QcRecordFilters
} from "@/api/warehouse-qc";

defineOptions({ name: "WarehouseQcRecords" });

const rows = ref<QcRecord[]>([]);
const { poUrgency, poUrgencyError } = usePoUrgency(rows, values => ({
  unit_ids: [...new Set(values.map(r => r.unit_id).filter(Boolean))] as number[]
}));
const total = ref(0);
const loading = ref(false);
const exporting = ref(false);
const loadError = ref("");
const page = ref(1);
const pageSize = ref(20);

/** 默认近 7 天(含今天)。后端不给日期 = 不限时间,默认值只在这一页 */
function defaultRange(): [string, string] {
  return [
    dayjs().subtract(6, "day").format("YYYY-MM-DD"),
    dayjs().format("YYYY-MM-DD")
  ];
}

const dateRange = ref<[string, string] | null>(defaultRange());
const DATE_PICKER_STYLE = {
  "--el-date-editor-daterange-width": "228px",
  width: "228px"
};
const filters = reactive({ status: "", operator: "", q: "" });

function currentFilters(): QcRecordFilters {
  const f: QcRecordFilters = {};
  if (dateRange.value?.[0]) f.date_from = dateRange.value[0];
  if (dateRange.value?.[1]) f.date_to = dateRange.value[1];
  if (filters.status) f.status = filters.status;
  if (filters.operator.trim()) f.operator = filters.operator.trim();
  if (filters.q.trim()) f.q = filters.q.trim();
  return f;
}

async function load() {
  loading.value = true;
  loadError.value = "";
  try {
    const res = await listQcRecords({
      ...currentFilters(),
      offset: (page.value - 1) * pageSize.value,
      limit: pageSize.value
    });
    rows.value = res.rows ?? [];
    total.value = res.total ?? 0;
  } catch (e: any) {
    // 查询失败 ≠ 没有记录:清空旧行,空态那一格说清是失败并给「重试」
    rows.value = [];
    total.value = 0;
    loadError.value = e?.response?.data?.detail || e?.message || "查询失败";
  } finally {
    loading.value = false;
  }
}

/** 改筛选一律回到第一页 —— 否则在第 5 页改条件会看到空列表,像是没数据 */
function search() {
  page.value = 1;
  load();
}

function reset() {
  dateRange.value = defaultRange();
  filters.status = "";
  filters.operator = "";
  filters.q = "";
  search();
}

async function onExport() {
  exporting.value = true;
  try {
    const got = await exportQcRecords(currentFilters());
    const url = URL.createObjectURL(got.blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = got.filename;
    a.click();
    URL.revokeObjectURL(url);
    // 后端有导出上限:截断必须说出来,不能让人以为导出的就是全部。
    // 不自动消失(duration 0)—— 一闪而过的话,拿着文件的人不会知道它不全。
    if (got.exported < got.total) {
      ElMessage.warning({
        message: `共 ${got.total} 条，已导出最新的 ${got.exported} 条。请缩小日期范围后分批导出。`,
        duration: 0,
        showClose: true
      });
    }
  } catch (e: any) {
    ElMessage.error(e?.message || "导出失败");
  } finally {
    exporting.value = false;
  }
}

function fmtTime(iso: string | null) {
  if (!iso) return "—";
  return iso.replace("T", " ").slice(0, 16);
}

function assemblyReportLink(row: QcRecord, exceptionId: number) {
  const report = row.assembly_exception_reports?.find(
    item => item.exception_id === exceptionId
  );
  return report
    ? assemblyExceptionUrl(
        report.unit_id,
        "records",
        report.assembly_round_id,
        report.report_id
      )
    : undefined;
}

/** 状态用语义色:进行中(品牌)/ 待他方或挂起(警示)/ 驳回与预检异常(危险)/ 已完成(成功) */
const STATUS_TONE: Record<string, string> = {
  质检中: "doing",
  挂起: "warn",
  待运营确认: "warn",
  运营驳回: "bad",
  预检异常: "bad",
  已上板: "done",
  已入库: "done",
  预检通过: "done"
};

const isEmpty = computed(() => !loading.value && rows.value.length === 0);

onMounted(load);
</script>

<template>
  <div class="qr-page">
    <PageHeader title="质检记录" :subtitle="`共 ${total} 条`">
      <el-button :loading="exporting" @click="onExport">导出</el-button>
      <el-button :loading="loading" @click="load">刷新</el-button>
    </PageHeader>

    <div class="qr-filters">
      <!-- EP 的 daterange 宽度由 --el-date-editor-daterange-width 决定(默认 350),
           scoped 里写 !important 压不稳,直接行内改这个变量(同收货 / 组装记录页)。
           写成绑定对象而不是 style 字符串:stylelint 会把字符串里打头的自定义属性误报。 -->
      <el-date-picker
        v-model="dateRange"
        :style="DATE_PICKER_STYLE"
        type="daterange"
        value-format="YYYY-MM-DD"
        start-placeholder="起始日"
        end-placeholder="结束日"
        range-separator="~"
        :clearable="true"
        @change="search"
      />
      <el-select
        v-model="filters.status"
        placeholder="状态"
        clearable
        style="width: 128px"
        @change="search"
      >
        <el-option
          v-for="s in QC_RECORD_STATUSES"
          :key="s"
          :label="s"
          :value="s"
        />
      </el-select>
      <el-input
        v-model="filters.operator"
        placeholder="人员"
        clearable
        style="width: 120px"
        @keyup.enter="search"
        @clear="search"
      />
      <el-input
        v-model="filters.q"
        placeholder="SKU / 快递单 / 采购单 / 板号"
        clearable
        style="width: 240px"
        @keyup.enter="search"
        @clear="search"
      />
      <el-button type="primary" @click="search">查询</el-button>
      <el-button @click="reset">重置</el-button>
    </div>

    <div class="qr-table-wrap">
      <el-table
        v-loading="loading"
        :data="rows"
        class="qr-table"
        height="100%"
        size="default"
        row-key="key"
        :show-overflow-tooltip="true"
      >
        <!-- 🔴 列名与后端 RECORD_COLUMNS(导出表头)同序同字,改一边要改另一边 -->
        <!-- 160:「2026-09-24 13:47」等宽 16 字符 + 单元格内边距,140 会被截 -->
        <el-table-column label="时间" width="160">
          <template #default="{ row }">
            <span class="mono faint">{{ fmtTime(row.at) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="状态" width="112">
          <template #default="{ row }">
            <span :class="['chip', STATUS_TONE[row.status_label] || '']">
              {{ row.status_label }}
            </span>
          </template>
        </el-table-column>

        <el-table-column label="类型" width="110">
          <template #default="{ row }">{{ row.kind_label }}</template>
        </el-table-column>

        <el-table-column label="SKU" min-width="160">
          <template #default="{ row }">
            <span class="mono strong">{{ row.sku || "—" }}</span>
            <PoUrgencyBadge
              :flags="
                (poUrgency.units[row.unit_id] || []).filter(
                  f => row.row_type !== 'kid' || f.skus.includes(row.sku)
                )
              "
            />
            <span v-if="poUrgencyError" class="faint" role="status">{{
              poUrgencyError
            }}</span>
            <a
              v-if="
                row.row_type === 'unit' &&
                row.unit_id &&
                row.kind === 'combo' &&
                ['待上板', '已上板', '已入库'].includes(row.status_label)
              "
              data-record-action="assembly-exception"
              class="supplement-link"
              :href="assemblyExceptionUrl(row.unit_id, 'records')"
              target="_blank"
              rel="noopener"
              title="由质检核对原组装记录和短缺子件后补报，不改变原质检结果"
              >补报异常</a
            >
          </template>
        </el-table-column>

        <el-table-column label="品名" min-width="200">
          <template #default="{ row }">
            <span v-if="row.product_name">{{ row.product_name }}</span>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column label="所属组合品" min-width="150">
          <template #default="{ row }">
            <span v-if="row.combo_sku" class="mono">{{ row.combo_sku }}</span>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column label="人员" min-width="180">
          <template #default="{ row }">
            <span v-if="row.people">{{ row.people }}</span>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column label="快递单号" min-width="170">
          <template #default="{ row }">
            <span v-if="row.logistics_nos.length" class="mono">
              {{ row.logistics_nos.join(" / ") }}
            </span>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column label="采购单号" min-width="150">
          <template #default="{ row }">
            <span v-if="row.order_sns.length" class="mono">
              {{ row.order_sns.join(" / ") }}
            </span>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column label="板号" width="120">
          <template #default="{ row }">
            <span v-if="row.board_no" class="mono">{{ row.board_no }}</span>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <!-- 直连异常处理台:深链格式与飞书通知一致(子路由 /center + ?id=,
             exception-center.vue 只读 route.query.id)。没有异常台菜单的人也进得去
             (同 path 的「我的异常单」兜底),不是自己经手的单会在票据区报无权限。 -->
        <el-table-column label="异常单" width="150">
          <template #default="{ row }">
            <span v-if="row.exception_ids.length" class="exc-links">
              <template v-for="id in row.exception_ids" :key="id">
                <a
                  v-if="assemblyReportLink(row, id)"
                  class="exc-link"
                  :href="assemblyReportLink(row, id)"
                  target="_blank"
                  rel="noopener"
                  >#{{ id }}</a
                >
                <router-link
                  v-else
                  class="exc-link"
                  :to="{
                    path: '/warehouse-exception/center',
                    query: { id: String(id) }
                  }"
                >
                  #{{ id }}
                </router-link>
              </template>
            </span>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <template #empty>
          <!-- 不用共享 EmptyState:它是给窄面板设计的,嵌在整张表的空白里又小又是框中框
               (同收货记录页)。icon 必须是已 addIcon 过的 token,未注册会静默空白。
               「查询失败」与「没有记录」是两句话,不许合并。 -->
          <div v-if="isEmpty && loadError" class="qr-empty">
            <IconifyIconOffline icon="ph/warning" />
            <span>查询失败：{{ loadError }}</span>
            <el-button @click="load">重试</el-button>
          </div>
          <div v-else-if="isEmpty" class="qr-empty">
            <IconifyIconOffline icon="ph/tray" />
            <span>无符合条件的质检记录</span>
          </div>
        </template>
      </el-table>
    </div>

    <div class="qr-pager">
      <el-pagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :total="total"
        :page-sizes="[20, 50, 100]"
        layout="total, sizes, prev, pager, next"
        background
        @current-change="load"
        @size-change="search"
      />
    </div>
  </div>
</template>

<style scoped lang="scss">
/* 整页占满可视区,表格吃掉剩余高度 —— 数据多少都不改变版面,分页永远在右下角。
   112px 是门户顶栏 + 标签页的高度,与收货 / 组装记录页同口径。 */
.qr-page {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 112px);
  min-height: 420px;
}

/* 筛选靠左紧凑排,每项定宽、不给 flex-grow —— 撑满一行只会让眼睛横向跑很远 */
.qr-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: flex-start;
  margin-bottom: 12px;

  > * {
    flex: 0 0 auto;
  }
}

/* flex 子项要能收缩,min-height:0 不能省,否则表格撑破容器把分页顶出屏幕 */
.qr-table-wrap {
  flex: 1;
  min-height: 0;
}

/* STYLE.md §5.3:表格正文不低于 13.5px */
.qr-table {
  height: 100%;
  font-size: 13.5px;

  :deep(.el-table__cell) {
    padding: 9px 0;
  }

  /* 空态:整张表的空白很大,图标和字都要撑得住,否则像坏了 */
  .qr-empty {
    display: flex;
    flex-direction: column;
    gap: 16px;
    align-items: center;
    padding: 72px 16px;
    font-size: 17px;
    color: var(--ink-muted);

    :deep(svg) {
      width: 88px;
      height: 88px;
      color: var(--ink-ghost);
    }
  }
}

.mono {
  font-family: var(--font-mono);
}

.strong {
  font-weight: 600;
  color: var(--ink-strong);
}

.faint {
  color: var(--ink-muted);
}

/* 状态 pill:默认中性灰,四档语义色(同组装记录页的 .chip 写法) */
.chip {
  display: inline-block;
  padding: 1px 8px;
  font-size: 13px;
  color: var(--ink-muted);
  white-space: nowrap;
  background: var(--surface-sunken);
  border-radius: 10px;

  &.doing {
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 10%, transparent);
  }

  &.done {
    color: var(--success);
    background: color-mix(in srgb, var(--success) 12%, transparent);
  }

  &.warn {
    color: var(--warning);
    background: color-mix(in srgb, var(--warning) 14%, transparent);
  }

  &.bad {
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 12%, transparent);
  }
}

.exc-links {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 2px 8px;
}

.supplement-link {
  display: block;
  margin-top: 6px;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  text-underline-offset: 3px;

  &:hover {
    color: var(--ink-strong);
  }
}

.exc-link {
  font-family: var(--font-mono);
  color: var(--brand-600);
  text-decoration: none;

  &:hover {
    text-decoration: underline;
  }
}

.qr-pager {
  display: flex;
  flex: 0 0 auto;
  justify-content: flex-end;
  padding-top: 12px;
}
</style>

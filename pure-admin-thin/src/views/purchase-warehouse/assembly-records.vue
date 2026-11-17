<script setup lang="ts">
/**
 * 云仓组装(048)后台页 · 现场用免登录 H5 扫码打卡(填桌号 + 负责人 → 开工 → 整板完成),
 * 这里给办公室查。
 *
 * **一行 = 一次组装。** 时间与负责人是**本轮**的(开工那次填的),货品与数量是**单元级**的
 * (来自质检 047),所以「货品」那一列是个清单,不是单值。
 *
 * 三件事这里看不到、也不该在这里找:
 *   · 实际完成了多少 —— 现场不填(用户 2026-08-17 定),只有「应完成」
 *   · 打包难度 —— 取质检那一单**确认过的快照**(`units.grade`),
 *     不是 SKU 表里的当前值;质检没填过就不显示
 *   · 组装人的工号 / 账号 —— 组装工没有门户账号,记的是他自己填的名字
 *
 * 筛选一律交给后端,前端不自己过滤 —— 端点是分页的,在前端筛只筛得动当前这一页。
 */
import { ref, reactive, computed, onMounted } from "vue";
import { ElMessage } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import PoUrgencyBadge from "./PoUrgencyBadge.vue";
import { usePoUrgency } from "./usePoUrgency";
import { usePermissionStoreHook } from "@/store/modules/permission";
import { assemblyExceptionUrl } from "@/api/warehouse-assembly-exceptions";
import {
  listAssemblyRecords,
  type AssemblyRecord,
  type AssemblyRecordFilters
} from "@/api/warehouse-assembly";

defineOptions({ name: "WarehouseAssemblyRecords" });

const rows = ref<AssemblyRecord[]>([]);
const canRegisterQc = computed(() =>
  usePermissionStoreHook().wholeMenus.some(
    menu => menu.path === "/warehouse-qc"
  )
);
const { poUrgency, poUrgencyError } = usePoUrgency(rows, values => ({
  unit_ids: [
    ...new Set(values.flatMap(r => r.items.map(i => i.unit_id)).filter(Boolean))
  ] as number[]
}));
const loading = ref(false);
const page = ref(1);
const pageSize = ref(20);
/** 端点只回列表、不回 total,靠多取一条判断还有没有下一页(同入库记录页) */
const hasMore = ref(false);

const dateRange = ref<[string, string] | null>(null);
const filters = reactive({ board_no: "", operator: "" });

const isEmpty = computed(() => !loading.value && rows.value.length === 0);
const headSubtitle = computed(() =>
  rows.value.length
    ? `第 ${page.value} 页 · ${rows.value.length} 条组装记录`
    : "组装打卡记录"
);

function assemblyRowKey(row: AssemblyRecord) {
  return String(
    row.round_id ??
      [row.board_no, row.started_at || "", row.finished_at || ""].join("|")
  );
}

function fmtTime(iso: string | null) {
  if (!iso) return "—";
  return iso.replace("T", " ").slice(0, 16);
}

/**
 * 打包难度显示。1–10 分制,**用一颗星 + 数字**而不是画 N 颗星 ——
 * 十颗星在表格里一行占不下,而且数不清是 7 还是 8。
 * 存量老值是 A/B/C 之类的自由文本,原样显示。
 */
function gradeText(g: string | null) {
  const s = (g || "").trim();
  if (!s) return "";
  return `★ ${s}`;
}

/** 耗时按「时 分」给,秒只在不足一分钟时露出来 —— 关心的是量级,不是精确到秒 */
function fmtDuration(sec: number | null) {
  if (sec === null || sec === undefined) return "—";
  if (sec < 60) return `${sec} 秒`;
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return h ? `${h} 小时 ${m} 分` : `${m} 分`;
}

const STATUS_TONE: Record<string, string> = {
  待组装: "pending",
  组装中: "doing",
  组装完成: "done"
};

async function load() {
  loading.value = true;
  try {
    const params: AssemblyRecordFilters = {
      offset: (page.value - 1) * pageSize.value,
      // 多取一条**只为判断有没有下一页**,显示时切掉
      limit: pageSize.value + 1
    };
    if (filters.board_no.trim()) params.board_no = filters.board_no.trim();
    if (filters.operator.trim()) params.operator = filters.operator.trim();
    if (dateRange.value?.length === 2) {
      params.date_from = dateRange.value[0];
      params.date_to = dateRange.value[1];
    }
    const data = (await listAssemblyRecords(params)) || [];
    hasMore.value = data.length > pageSize.value;
    rows.value = data.slice(0, pageSize.value);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "加载组装记录失败");
  } finally {
    loading.value = false;
  }
}

function search() {
  page.value = 1;
  load();
}

function reset() {
  filters.board_no = "";
  filters.operator = "";
  dateRange.value = null;
  search();
}

onMounted(load);
</script>

<template>
  <div class="as-page">
    <PageHeader title="云仓组装" :subtitle="headSubtitle">
      <el-button :loading="loading" @click="load">刷新</el-button>
    </PageHeader>

    <div class="as-filters">
      <!-- EP 的 daterange 宽度由 --el-date-editor-daterange-width 决定(默认 350),
           scoped 里写 !important 压不稳,直接行内改这个变量(同入库/收货记录页)。 -->
      <el-date-picker
        v-model="dateRange"
        style="--el-date-editor-daterange-width: 228px; width: 228px"
        type="daterange"
        value-format="YYYY-MM-DD"
        start-placeholder="起始日"
        end-placeholder="结束日"
        range-separator="~"
        :clearable="true"
        @change="search"
      />
      <el-input
        v-model="filters.board_no"
        placeholder="板号"
        clearable
        style="width: 150px"
        @keyup.enter="search"
        @clear="search"
      />
      <el-input
        v-model="filters.operator"
        placeholder="负责人"
        clearable
        style="width: 120px"
        @keyup.enter="search"
        @clear="search"
      />
      <el-button type="primary" @click="search">查询</el-button>
      <el-button @click="reset">重置</el-button>
    </div>

    <div class="as-table-wrap">
      <el-table
        v-loading="loading"
        :data="rows"
        class="as-table"
        height="100%"
        size="default"
        :row-key="assemblyRowKey"
      >
        <el-table-column label="板号" width="140">
          <template #default="{ row }">
            <span class="mono strong">{{ row.board_no }}</span>
            <span v-if="poUrgencyError" class="faint" role="status">{{
              poUrgencyError
            }}</span>
          </template>
        </el-table-column>

        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <span :class="['chip', STATUS_TONE[row.status] || '']">
              {{ row.status }}
            </span>
          </template>
        </el-table-column>

        <!-- 🔴 板上的货是**清单**(一块板可能有好几种交付 SKU),但三样信息各占一列 ——
             列名才对得上内容。原来挤在「货品 · 应完成」一列里:难度头上没有列名、
             数量和难度粘在一起、而那一列又因为没设固定宽把剩余空间全吃了,
             中间拉出一大片空白(用户 2026-08-18 指出)。

             多 SKU 时三列**各自按行展开**,靠同一份 .as-lines 行高对齐 ——
             第 i 行的 SKU / 数量 / 难度 在视觉上是同一行。 -->
        <el-table-column label="SKU" min-width="170">
          <template #default="{ row }">
            <span v-if="row.items_state === 'error'" class="faint" role="status"
              >本轮货品暂时加载失败，请刷新重试</span
            >
            <div v-else-if="row.items?.length" class="as-lines">
              <div v-for="(it, i) in row.items" :key="i" class="as-line">
                <PoUrgencyBadge :flags="poUrgency.units[it.unit_id]" />
                <span class="mono">{{ it.sku || "—" }}</span>
                <span v-if="it.kind === 'combo'" class="tag">组合品</span>
              </div>
              <span v-if="row.items_partial" class="faint" role="status"
                >本轮货品资料不完整，请核对原组装单</span
              >
            </div>
            <span v-else class="faint" role="status"
              >本轮货品未关联，请联系主管核对原组装单</span
            >
          </template>
        </el-table-column>

        <el-table-column label="应完成" width="92" align="right">
          <template #default="{ row }">
            <div v-if="row.items?.length" class="as-lines">
              <!-- 原资料缺少数量时不显示 0；真实的 0 保留。 -->
              <div v-for="(it, i) in row.items" :key="i" class="as-line right">
                <span v-if="it.qty !== null" class="mono qty">{{
                  it.qty
                }}</span>
                <span v-else class="faint">未记录</span>
              </div>
            </div>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column label="难度" width="78" align="right">
          <template #default="{ row }">
            <div v-if="row.items?.length" class="as-lines">
              <!-- 打包难度(1–10),质检那一单确认过的快照;没填过留空 -->
              <div v-for="(it, i) in row.items" :key="i" class="as-line right">
                <span
                  v-if="gradeText(it.pack_grade)"
                  class="stars"
                  :title="`打包难度 ${it.pack_grade}（质检时确认）`"
                >
                  {{ gradeText(it.pack_grade) }}
                </span>
                <span v-else class="faint">未记录</span>
              </div>
            </div>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column label="合计" width="86" align="right">
          <template #default="{ row }">
            <!-- 全都算不出来时后端给 null 而不是 0,这里如实显示「—」 -->
            <span v-if="row.total !== null" class="mono strong">{{
              row.total
            }}</span>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column label="负责人" width="100">
          <template #default="{ row }">
            <span v-if="row.operator_name">{{ row.operator_name }}</span>
            <!-- 2026-08-17 之前的记录没有这一列,不是数据丢了 -->
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column label="桌号" width="110">
          <template #default="{ row }">
            <span v-if="row.table_no">{{ row.table_no }}</span>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <!-- 160:「2026-08-17 13:47」等宽 16 字符 + 单元格内边距,140 会被截 -->
        <el-table-column label="开工" width="160">
          <template #default="{ row }">
            <span class="mono faint">{{ fmtTime(row.started_at) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="完工" width="160">
          <template #default="{ row }">
            <span class="mono faint">{{ fmtTime(row.finished_at) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="耗时" width="110" align="right">
          <template #default="{ row }">
            <span v-if="row.duration_seconds !== null" class="mono">
              {{ fmtDuration(row.duration_seconds) }}
            </span>
            <!-- 还没完工就没有耗时,不拿「现在减开工」去猜 -->
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column v-if="canRegisterQc" label="质检补报" width="120">
          <template #default="{ row }">
            <div v-if="row.items?.length" class="as-lines">
              <div v-for="(it, i) in row.items" :key="i" class="as-line">
                <a
                  v-if="row.round_id && it.unit_id && it.kind === 'combo'"
                  class="supplement-link"
                  :href="
                    assemblyExceptionUrl(it.unit_id, 'assembly', row.round_id)
                  "
                  target="_blank"
                  rel="noopener"
                  :title="`由质检核对本轮 ${it.sku || '货品'} 后补报`"
                  >{{
                    it.assembly_exception_reports?.length
                      ? "补报／查看"
                      : "补报异常"
                  }}</a
                >
                <span v-else class="faint">—</span>
              </div>
            </div>
            <span v-else class="faint">先核对原货品</span>
          </template>
        </el-table-column>

        <template #empty>
          <!-- 不用共享 EmptyState:它是给窄面板设计的(32px 图标 / 14px 字 / 自带承载面),
               嵌在整张表的空白里又小又是框中框。icon 必须是已 addIcon 过的 token。 -->
          <div v-if="isEmpty" class="as-empty">
            <IconifyIconOffline icon="ph/tray" />
            <span>没有符合条件的组装记录</span>
          </div>
        </template>
      </el-table>
    </div>

    <div class="as-pager">
      <el-button :disabled="page === 1 || loading" @click="(page--, load())">
        上一页
      </el-button>
      <span class="pageno">第 {{ page }} 页</span>
      <el-button :disabled="!hasMore || loading" @click="(page++, load())">
        下一页
      </el-button>
    </div>
  </div>
</template>

<style scoped lang="scss">
/* 整页占满可视区,表格吃掉剩余高度 —— 数据多少都不改变版面,分页永远在右下角。
   112px 是门户顶栏 + 标签页的高度,与入库/收货记录页同口径。 */
.as-page {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 112px);
  min-height: 420px;
}

/* 筛选靠左紧凑排,每项定宽、不给 flex-grow —— 撑满一行只会让眼睛横向跑很远 */
.as-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  justify-content: flex-start;
  margin-bottom: 12px;

  > * {
    flex: 0 0 auto;
  }
}

/* flex 子项要能收缩,min-height:0 不能省,否则表格撑破容器把分页顶出屏幕 */
.as-table-wrap {
  flex: 1;
  min-height: 0;
}

/* STYLE.md §5.3:表格正文不低于 13.5px */
.as-table {
  font-size: 13.5px;
}

/* 一块板多种货 = 多行。SKU / 应完成 / 难度 三列各自展开,靠这份**共用的行高**
   让第 i 行在三列里对齐 —— 改其中一列的 gap / line-height 就会错位。 */
.as-lines {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.supplement-link {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  text-underline-offset: 3px;

  &:hover {
    color: var(--ink-strong);
  }
}

.as-line {
  display: flex;
  gap: 6px;
  align-items: baseline;
  min-height: 20px;
  line-height: 20px;
  overflow-wrap: anywhere;

  &.right {
    justify-content: flex-end;
  }

  .qty {
    font-weight: 600;
    color: var(--ink-strong);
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

/* 组合品标记 —— 细描边小标签,不用彩色底(STYLE.md §5.3:别把每列都做成彩色标签) */
.tag {
  flex: none;
  padding: 0 5px;
  font-size: 11px;
  color: var(--ink-muted);
  border: 1px solid var(--line);
  border-radius: 4px;
}

/* 打包难度 —— 质检没填过的单元不显示这一段 */
.stars {
  flex: none;
  font-size: 12.5px;
  color: var(--warning);
  white-space: nowrap;
}

/* 状态用语义色,三档:待组装(中性)/ 组装中(品牌)/ 组装完成(成功) */
.chip {
  display: inline-block;
  padding: 1px 8px;
  font-size: 12.5px;
  color: var(--ink-muted);
  background: var(--fill-weak, rgb(0 0 0 / 4%));
  border-radius: 10px;

  &.doing {
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 10%, transparent);
  }

  &.done {
    color: var(--success);
    background: color-mix(in srgb, var(--success) 12%, transparent);
  }
}

.as-empty {
  display: flex;
  flex-direction: column;
  gap: 10px;
  align-items: center;
  padding: 28px 0;
  font-size: 14px;
  color: var(--ink-muted);

  :deep(svg) {
    font-size: 34px;
    color: var(--ink-muted);
    opacity: 0.55;
  }
}

.as-pager {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: flex-end;
  margin-top: 12px;

  .pageno {
    font-size: 13.5px;
    color: var(--ink-muted);
  }
}
</style>

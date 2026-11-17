<script setup lang="ts">
/**
 * 云仓出库后台页 · 现场用 H5 扫码作业(扫面单看余量 + 扫货架填数),这里给办公室查。
 *
 * **一条出库记录 = 一个货架 = 一个数量(1:1)**,与入库完全对称:同一个 SKU 从两个
 * 架子各拿一些就是两条独立记录。
 *
 * 🔴 **没有领星那一列。** 下架在别处做(2026-08-27 用户明确),所以这页既没有
 *    「同步状态」也没有「重推」按钮 —— 别照着入库页把那两样抄过来。
 *
 * 两块内容,共用一张 PageHeader:
 *   ① 出库记录 —— 出了什么、从哪个架子拿的、谁拿的
 *   ② 库位查询 —— 按 SKU 模糊找「这个货现在放在哪些架子上、各剩多少」
 *
 * 默认进哪一块由路由 query 决定(`?view=locations`)—— 菜单里「库位查询」是独立
 * 入口,但两块共用这一个组件,不为一张表再开一个页面。
 *
 * 筛选一律交给后端,前端不自己过滤 —— 端点是分页的,在前端筛只筛得动当前这一页。
 */
import { ref, reactive, computed, onMounted } from "vue";
import { useRoute } from "vue-router";
import { ElMessage } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import {
  listOutboundRecords,
  listStockLocations,
  type OutboundRecord,
  type OutboundRecordFilters,
  type StockLocation
} from "@/api/warehouse-outbound";

defineOptions({ name: "WarehouseOutboundRecords" });

const route = useRoute();
const view = ref(route.query.view === "locations" ? "locations" : "records");

function fmtTime(iso?: string | null) {
  if (!iso) return "—";
  return iso.replace("T", " ").slice(0, 16);
}

// ---------------------------------------------------------------------------
// ① 出库记录
// ---------------------------------------------------------------------------
const rows = ref<OutboundRecord[]>([]);
const loading = ref(false);
const page = ref(1);
const pageSize = ref(20);
/** 端点只回列表、不回 total,靠多取一条判断还有没有下一页(同入库页) */
const hasMore = ref(false);

const dateRange = ref<[string, string] | null>(null);
const filters = reactive({
  /** 后端按**精确**等值匹配 —— 扫码枪扫出来的整串直接贴进来 */
  sku: "",
  keyword: "",
  operator: ""
});

function currentFilters(): OutboundRecordFilters {
  const f: OutboundRecordFilters = {};
  if (dateRange.value?.[0]) f.date_from = dateRange.value[0];
  if (dateRange.value?.[1]) f.date_to = dateRange.value[1];
  if (filters.sku.trim()) f.sku = filters.sku.trim();
  if (filters.keyword.trim()) f.keyword = filters.keyword.trim();
  if (filters.operator.trim()) f.operator = filters.operator.trim();
  return f;
}

async function load() {
  loading.value = true;
  try {
    // 多要一条:够就说明还有下一页。没有 total 的端点只能这样问 —— 比让后端每页
    // 都跑一次 count 便宜,也不会像「按本页条数猜」那样在整页时算错。
    const res =
      (await listOutboundRecords({
        ...currentFilters(),
        offset: (page.value - 1) * pageSize.value,
        limit: pageSize.value + 1
      })) ?? [];
    hasMore.value = res.length > pageSize.value;
    rows.value = res.slice(0, pageSize.value);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}

function search() {
  page.value = 1;
  load();
}

function goPage(n: number) {
  page.value = n;
  load();
}

const totalQty = computed(() =>
  rows.value.reduce((s, r) => s + (r.quantity || 0), 0)
);

// ---------------------------------------------------------------------------
// ② 库位查询
// ---------------------------------------------------------------------------
const locKeyword = ref("");
const locRows = ref<StockLocation[]>([]);
const locLoading = ref(false);
/** 查过一次才显示空态,否则一进来就写着「没找到」,像是查过了 */
const locSearched = ref(false);

async function loadLocations() {
  const kw = locKeyword.value.trim();
  if (!kw) {
    ElMessage.warning("请输入 SKU");
    return;
  }
  locLoading.value = true;
  try {
    locRows.value = (await listStockLocations(kw)) ?? [];
    locSearched.value = true;
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "查询失败");
  } finally {
    locLoading.value = false;
  }
}

/** 查出来的这批货一共多少件 —— 分散在几个架子上时,总数是第一个要看的 */
const locTotal = computed(() =>
  locRows.value.reduce((s, r) => s + (r.quantity || 0), 0)
);
/** 涉及几个 SKU:模糊查可能一次命中好几个,标出来免得把别的 SKU 的数看成这个的 */
const locSkuCount = computed(
  () => new Set(locRows.value.map(r => r.sku || "")).size
);

const headSubtitle = computed(() =>
  view.value === "records"
    ? "现场扫码出库的流水。一条记录 = 一个货架 = 一个数量"
    : "按 SKU 查这批货现在放在哪些货架上,只列还有货的"
);

const viewLoading = computed(() =>
  view.value === "records" ? loading.value : locLoading.value
);

function refreshCurrent() {
  if (view.value === "records") load();
  else if (locSearched.value) loadLocations();
}

onMounted(() => {
  if (view.value === "records") load();
});
</script>

<template>
  <div class="ob-page">
    <PageHeader title="云仓出库" :subtitle="headSubtitle">
      <el-radio-group v-model="view">
        <el-radio-button value="records">出库记录</el-radio-button>
        <el-radio-button value="locations">库位查询</el-radio-button>
      </el-radio-group>
      <el-button :loading="viewLoading" @click="refreshCurrent">刷新</el-button>
    </PageHeader>

    <!-- ---------------- ① 出库记录 ---------------- -->
    <template v-if="view === 'records'">
      <div class="ob-filters">
        <!-- EP 的 daterange 宽度由 --el-date-editor-daterange-width 决定(默认 350),
             scoped 里写 !important 压不稳,直接行内改这个变量(同入库记录页)。 -->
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
        <!-- SKU 走后端**精确**等值,keyword 才是模糊 —— 两个都留着:
             扫码枪贴进来的整串用上面这个,记不全时用下面那个 -->
        <el-input
          v-model="filters.sku"
          placeholder="SKU(精确)"
          clearable
          style="width: 170px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-input
          v-model="filters.keyword"
          placeholder="SKU / 采购单号 模糊"
          clearable
          style="width: 190px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-input
          v-model="filters.operator"
          placeholder="操作人"
          clearable
          style="width: 130px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-button type="primary" @click="search">查询</el-button>
        <span class="ob-sum">本页共 {{ totalQty }} 件</span>
      </div>

      <el-table v-loading="loading" :data="rows" class="ob-table" height="560">
        <el-table-column prop="created_at" label="出库时间" width="150">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="SKU" min-width="180">
          <template #default="{ row }">
            <span class="mono">{{ row.sku || "—" }}</span>
            <el-tag
              v-if="row.kind === 'combo'"
              size="small"
              type="info"
              effect="light"
              class="ob-tag"
            >
              组合品
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="product_name" label="品名" min-width="180">
          <template #default="{ row }">{{ row.product_name || "—" }}</template>
        </el-table-column>
        <el-table-column label="货架" min-width="130">
          <!-- 🔴 显示**别名**,条形码只作回落:别名给人看,条形码给扫码枪看
               (用户 2026-08-19)。别名是后端反查的,改了名这里自动跟着变。 -->
          <template #default="{ row }">
            {{ row.shelf_name || row.shelf_code || "—" }}
          </template>
        </el-table-column>
        <el-table-column prop="quantity" label="出库数量" width="100" align="right">
          <template #default="{ row }">
            <span class="mono strong">{{ row.quantity }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="board_no" label="板号" width="110">
          <template #default="{ row }">
            <span class="mono">{{ row.board_no || "—" }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="order_sn" label="采购单" width="150">
          <template #default="{ row }">
            <span class="mono">{{ row.order_sn || "—" }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="operator_name" label="操作人" width="100">
          <template #default="{ row }">{{ row.operator_name || "—" }}</template>
        </el-table-column>
        <template #empty>
          <div class="ob-empty">没有符合条件的出库记录</div>
        </template>
      </el-table>

      <div class="ob-pager">
        <el-button :disabled="page === 1 || loading" @click="goPage(page - 1)">
          上一页
        </el-button>
        <span class="ob-page-no">第 {{ page }} 页</span>
        <el-button :disabled="!hasMore || loading" @click="goPage(page + 1)">
          下一页
        </el-button>
      </div>
    </template>

    <!-- ---------------- ② 库位查询 ---------------- -->
    <template v-else>
      <div class="ob-filters">
        <el-input
          v-model="locKeyword"
          placeholder="输入 SKU(支持半截模糊)"
          clearable
          style="width: 260px"
          @keyup.enter="loadLocations"
        />
        <el-button type="primary" :loading="locLoading" @click="loadLocations">
          查询
        </el-button>
        <span v-if="locSearched && locRows.length" class="ob-sum">
          共 {{ locTotal }} 件 · {{ locRows.length }} 个货位
          <template v-if="locSkuCount > 1"> · {{ locSkuCount }} 个 SKU</template>
        </span>
      </div>

      <el-table
        v-loading="locLoading"
        :data="locRows"
        class="ob-table"
        height="560"
      >
        <el-table-column label="SKU" min-width="200">
          <template #default="{ row }">
            <span class="mono">{{ row.sku || "—" }}</span>
          </template>
        </el-table-column>
        <el-table-column label="货架" min-width="160">
          <template #default="{ row }">
            <span class="strong">
              {{ row.shelf_name || row.shelf_code || "(未记货架)" }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="现存" width="110" align="right">
          <template #default="{ row }">
            <span class="mono strong">{{ row.quantity }}</span>
          </template>
        </el-table-column>
        <el-table-column label="批次" width="90" align="right">
          <!-- 这一格是几个质检单元凑出来的 —— 分批到货就是多批 -->
          <template #default="{ row }">
            <span class="mono">{{ row.units }}</span>
          </template>
        </el-table-column>
        <el-table-column label="板号" min-width="180">
          <template #default="{ row }">
            <span class="mono">{{ row.board_nos?.join(" / ") || "—" }}</span>
          </template>
        </el-table-column>
        <template #empty>
          <div class="ob-empty">
            {{
              locSearched
                ? "这个 SKU 现在架上没有货"
                : "输入 SKU 后回车查询"
            }}
          </div>
        </template>
      </el-table>
    </template>
  </div>
</template>

<style scoped>
.ob-page {
  padding: 0 4px 18px;
}

.ob-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin: 14px 0 12px;
}

/* 汇总数贴在筛选行右侧 —— 它是筛选结果的一部分,不该另起一行 */
.ob-sum {
  margin-left: auto;
  font-size: 13.5px;
  color: var(--el-text-color-secondary);
}

.ob-table {
  width: 100%;
}

.ob-tag {
  margin-left: 6px;
}

.mono {
  font-family: var(--font-mono, ui-monospace, Menlo, monospace);
}

.strong {
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.ob-empty {
  padding: 30px 0;
  font-size: 13.5px;
  color: var(--el-text-color-secondary);
}

.ob-pager {
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: flex-end;
  margin-top: 12px;
}

.ob-page-no {
  font-size: 13.5px;
  color: var(--el-text-color-secondary);
}
</style>

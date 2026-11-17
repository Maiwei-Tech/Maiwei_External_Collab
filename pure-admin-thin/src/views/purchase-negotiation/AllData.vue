<script setup lang="ts">
import { businessNumber } from "../../utils/business-number.mjs";
import { saveDownload } from "@/utils/received-download";
import ProductDrawer from "./ProductDrawer.vue";
import ProductIdentity from "./ProductIdentity.vue";
import ScopeFilters from "./ScopeFilters.vue";
import { computed, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import {
  negotiationReport,
  negotiationDownload,
  type NegotiationReport
} from "@/api/purchase-negotiation";

defineOptions({ name: "NegotiationAllData" });
const props = defineProps<{ initialQuery: Record<string, string | number> }>();
const details = ref<InstanceType<typeof ProductDrawer>>();
const report = ref<NegotiationReport>();
const range = ref<string[]>(
  typeof props.initialQuery.start === "string" &&
    typeof props.initialQuery.end === "string"
    ? [props.initialQuery.start, props.initialQuery.end]
    : []
);
const basis = ref(
  props.initialQuery.date_basis === "create_time" ? "create_time" : "order_time"
);
const keyword = ref(String(props.initialQuery.keyword || ""));
const active = ref(
  ["jingpu", "puhuo", "australia", "shein"].includes(
    String(props.initialQuery.group)
  )
    ? String(props.initialQuery.group)
    : "jingpu"
);
const view = ref("records");
const page = ref(1);
const loading = ref(false);
let requestId = 0;
const downloading = ref(false);
const error = ref("");
const lastParams = ref<Record<string, string | number>>({});
const group = computed(() =>
  report.value?.groups.find(g => g.key === active.value)
);
const options = computed(() =>
  (report.value?.groups || []).map(g => ({
    label: g.label,
    value: g.key,
    count: g.record_count
  }))
);
const views = [
  { label: "采购明细", value: "records" },
  { label: "产品汇总", value: "products" },
  { label: "供应商汇总", value: "suppliers" }
];
const total = computed(() =>
  !group.value
    ? 0
    : view.value === "records"
      ? group.value.record_count
      : view.value === "products"
        ? group.value.matched_count
        : group.value.supplier_count
);
function number(v: number | null | undefined) {
  return v === null || v === undefined ? "—" : businessNumber(v);
}
function message(e: any) {
  return typeof e?.response?.data?.detail === "string"
    ? e.response.data.detail
    : "采购数据读取失败，请稍后重试";
}
async function load(reset = false, nextPage = 1) {
  const id = ++requestId;
  loading.value = true;
  error.value = "";
  const params: Record<string, string | number> = {
    date_basis: basis.value,
    keyword: keyword.value,
    scope: "all",
    view: view.value,
    page: nextPage,
    page_size: 50
  };
  if (!reset && range.value.length === 2)
    [params.start, params.end] = range.value;
  try {
    const data = await negotiationReport(params);
    if (id !== requestId) return;
    report.value = data;
    range.value = [data.start, data.end];
    page.value = nextPage;
    lastParams.value = { ...params, start: data.start, end: data.end };
  } catch (e) {
    if (id === requestId) error.value = message(e);
  } finally {
    if (id === requestId) loading.value = false;
  }
}
watch(view, () => load());
watch(active, () => {
  // Page one for all four warehouses is already in this authorized response.
  if (!report.value || page.value !== 1 || loading.value || error.value)
    void load();
});
async function download(mode: "all" | "current") {
  if (!report.value || loading.value || downloading.value || error.value)
    return;
  downloading.value = true;
  try {
    const blob = await negotiationDownload({
      ...lastParams.value,
      scope: "all",
      group: mode === "current" ? active.value : "all"
    });
    await saveDownload(
      blob,
      `采购议价_${mode === "current" ? group.value?.label + "全部数据" : "四仓全部数据"}_${report.value.start}_${report.value.end}.xlsx`
    );
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    downloading.value = false;
  }
}
function detail(row: { sku: string; currency: string }) {
  details.value?.open(row);
}
const filters = computed(() => ({
  ...lastParams.value,
  group: active.value
}));
const ready = computed(() => !!report.value && !loading.value && !error.value);
defineExpose({ load, download, loading, downloading, ready, filters });
onMounted(() => load());
</script>

<template>
  <div class="negotiation-page">
    <ScopeFilters
      v-model:range="range"
      v-model:basis="basis"
      v-model:keyword="keyword"
      title="查询范围"
      placeholder="搜索全部产品的SKU、品名或供应商"
      :loading="loading"
      :start="report?.start"
      :end="report?.end"
      :watermark="report?.source_watermark"
      @query="load()"
      @reset="load(true)"
      ><SegmentedControl
        v-if="report"
        v-model="active"
        :options="options"
        aria-label="采购仓库分区"
    /></ScopeFilters>
    <el-alert
      v-if="error"
      :title="error + '；下方如有数据为上次成功结果。'"
      type="error"
      :closable="false"
      show-icon
      ><el-button
        class="studio-ghost negotiation-action"
        @click="load(false, page)"
        >重新读取全部数据</el-button
      ></el-alert
    >
    <template v-if="report">
      <SectionCard
        v-if="group"
        :title="group.warehouse"
        subtitle="点击SKU关联产品档案、采购批次与质量异常记录"
        flush
        :inert="loading || !!error || undefined"
      >
        <template #extra
          ><el-button
            :disabled="loading || !!error"
            :loading="downloading"
            @click="download('current')"
            >下载当前仓全部数据</el-button
          ></template
        >
        <div class="table-toolbar">
          <SegmentedControl
            v-model="view"
            :options="views"
            aria-label="数据视图"
          /><span
            >匹配采购明细 {{ number(group.record_count) }} 条 · 产品与币种
            {{ number(group.matched_count) }} 组 · 供应商与币种
            {{ number(group.supplier_count) }} 组</span
          >
        </div>
        <el-table
          v-if="view === 'records'"
          v-loading="loading"
          :data="group.records"
          :empty-text="
            loading
              ? '正在读取采购明细…'
              : '当前仓库、日期和关键词未匹配采购明细，可清空关键词或调整日期；也可使用最近三个完整月重新查询'
          "
          class="studio-table"
          max-height="640"
        >
          <el-table-column label="采购单 / 明细ID" min-width="165" fixed>
            <template #default="{ row }"
              ><div>{{ row.order_sn }}</div>
              <div class="cell-secondary">明细 {{ row.item_id }}</div></template
            >
          </el-table-column>
          <el-table-column label="SKU / 品名" min-width="245"
            ><template #default="{ row }"
              ><ProductIdentity
                :product="row"
                link
                @open="detail(row)" /></template
          ></el-table-column>
          <el-table-column prop="supplier" label="供应商" min-width="210" />
          <el-table-column prop="status" label="采购状态" width="100" />
          <el-table-column label="采购量" width="100" align="right"
            ><template #default="{ row }">{{
              number(row.quantity)
            }}</template></el-table-column
          >
          <el-table-column prop="currency" label="币种" width="75" />
          <el-table-column label="单价 / 金额" width="150" align="right"
            ><template #default="{ row }"
              ><div class="paired-number">
                <span>单价</span>{{ number(row.price) }}
              </div>
              <div
                v-if="
                  row.currency === 'CNY' && row.price != null && row.price > 15
                "
                class="price-focus"
              >
                该单单价＞15元
              </div>
              <div class="paired-number">
                <span>金额</span>{{ number(row.amount) }}
              </div></template
            ></el-table-column
          >
          <el-table-column label="下单 / 创建时间" min-width="205"
            ><template #default="{ row }"
              ><div class="cell-date">
                <span>下单</span>{{ row.order_time || "未下单" }}
              </div>
              <div class="cell-date cell-secondary">
                <span>创建</span>{{ row.create_time || "—" }}
              </div></template
            ></el-table-column
          >
        </el-table>
        <el-table
          v-else-if="view === 'products'"
          v-loading="loading"
          :data="group.items"
          :empty-text="
            loading
              ? '正在读取产品汇总…'
              : '当前条件没有可汇总商品；缺SKU或有效数量的记录仍可在采购明细核对'
          "
          class="studio-table"
          max-height="640"
        >
          <el-table-column label="产品 / SKU" min-width="230" fixed
            ><template #default="{ row }"
              ><ProductIdentity
                :product="row"
                link
                @open="detail(row)" /></template
          ></el-table-column>
          <el-table-column label="总采购量" width="115" align="right"
            ><template #default="{ row }">{{
              number(row.quantity)
            }}</template></el-table-column
          >
          <el-table-column label="总采购金额" width="130" align="right"
            ><template #default="{ row }">{{
              number(row.amount)
            }}</template></el-table-column
          >
          <el-table-column prop="currency" label="币种" width="85" />
          <el-table-column label="最近采购单价 / 供应商" min-width="230"
            ><template #default="{ row }"
              ><div>{{ number(row.latest_price) }}</div>
              <div v-if="row.high_price" class="price-focus">单价＞15元</div>
              <div class="cell-secondary">
                {{ row.latest_supplier || "—" }}
              </div></template
            ></el-table-column
          >
          <el-table-column label="采购单 / 供应商数" width="155" align="right"
            ><template #default="{ row }"
              ><div>{{ number(row.order_count) }} 单</div>
              <div class="cell-secondary">
                {{ number(row.supplier_count) }} 个供应商
              </div></template
            ></el-table-column
          >
          <el-table-column label="采购依据 / 待核对" min-width="280"
            ><template #default="{ row }"
              >{{ row.reasons.join("；") }}
              <div v-for="w in row.warnings" :key="w" class="warning">
                {{ w }}
              </div></template
            ></el-table-column
          >
          <el-table-column label="关联查询" width="100" fixed="right"
            ><template #default="{ row }"
              ><el-button
                class="studio-ghost negotiation-action"
                @click="detail(row)"
                >关联明细</el-button
              ></template
            ></el-table-column
          >
        </el-table>
        <el-table
          v-else
          v-loading="loading"
          :data="group.suppliers"
          :empty-text="
            loading
              ? '正在读取供应商汇总…'
              : '当前条件未匹配供应商采购记录，可清空关键词或调整日期后查询'
          "
          class="studio-table"
          max-height="640"
        >
          <el-table-column prop="name" label="供应商" min-width="240" />
          <el-table-column
            prop="sku_count"
            label="采购SKU数"
            width="120"
            align="right"
          />
          <el-table-column
            prop="order_count"
            label="采购单数"
            width="110"
            align="right"
          />
          <el-table-column
            prop="records"
            label="采购明细数"
            width="120"
            align="right"
          />
          <el-table-column prop="currency" label="币种" width="90" />
          <el-table-column label="采购量" min-width="120" align="right"
            ><template #default="{ row }">{{
              number(row.quantity)
            }}</template></el-table-column
          >
          <el-table-column label="采购金额" min-width="150" align="right"
            ><template #default="{ row }">{{
              number(row.amount)
            }}</template></el-table-column
          >
        </el-table>
        <div v-if="!loading && !error && total === 0" class="table-toolbar">
          <el-button
            class="studio-ghost negotiation-action"
            @click="
              keyword = '';
              load();
            "
            >清空关键词重新查询</el-button
          >
          <el-button class="studio-ghost negotiation-action" @click="load(true)"
            >查看最近三个完整月</el-button
          >
        </div>
        <div class="pagination">
          <span
            >显示第 {{ page }} 页，下载包含全部 {{ number(total) }}
            {{ view === "records" ? "条采购明细" : "组汇总" }}，不局限本页</span
          ><el-pagination
            :current-page="page"
            :page-size="50"
            :total="total"
            layout="prev, pager, next, total"
            :disabled="loading"
            @current-change="p => load(false, p)"
          />
        </div>
      </SectionCard>
      <details class="data-notes">
        <summary>关联与统计口径（点击展开）</summary>
        <p v-for="note in report.notes" :key="note" class="hint">{{ note }}</p>
        <p class="hint">
          产品档案、分类及开发人可关联；质量异常来自已有飞书镜像。领星收货、质检、退换货的全量历史尚未接入本模块，不会显示为零。不同来源异常不直接相加。
        </p>
        <p
          v-if="report.issues.excluded_invalid_sku_or_quantity"
          class="warning"
        >
          {{
            report.issues.excluded_invalid_sku_or_quantity
          }}条缺SKU或非正采购量记录不进入产品汇总，但保留在采购明细及完整下载中。
        </p>
      </details>
    </template>
    <ProductDrawer ref="details" :params="lastParams" :group="active" />
  </div>
</template>
<style scoped lang="scss">
.negotiation-page {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  min-width: 0;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.table-toolbar,
.pagination {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}
.table-toolbar,
.pagination {
  padding: 16px;
  justify-content: space-between;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.hint {
  margin-top: 8px;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.negotiation-page :deep(.el-table__empty-text) {
  width: 100%;
  max-width: min(620px, calc(100vw - 100px));
  line-height: 1.6;
  padding: 16px;
}
.data-notes {
  padding: 12px 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius-control);
}
.data-notes summary {
  cursor: pointer;
  font-size: var(--text-reading);
  color: var(--ink-body);
}
.data-notes summary:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 3px;
}
.warning {
  color: var(--warning-ink);
  font-size: var(--text-reading);
  line-height: 1.6;
}
a {
  color: var(--brand-ink);
}
.cell-secondary {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.price-focus {
  color: var(--warning-ink);
  font-size: var(--text-reading);
  font-weight: 600;
}
.product-name {
  color: var(--ink-body);
  line-height: 1.6;
}
.paired-number {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-variant-numeric: tabular-nums;
}
.paired-number span,
.cell-date span {
  color: var(--ink-muted);
}
.cell-date {
  display: flex;
  gap: 8px;
  white-space: nowrap;
}
</style>

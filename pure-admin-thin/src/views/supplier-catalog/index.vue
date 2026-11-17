<script setup lang="ts">
import { businessNumber } from "../../utils/business-number.mjs";
import {
  computed,
  nextTick,
  onActivated,
  onDeactivated,
  onMounted,
  onBeforeUnmount,
  ref,
  watch
} from "vue";
import { useWindowSize } from "@vueuse/core";
import { useRoute, useRouter, type LocationQueryRaw } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { useUserStoreHook } from "@/store/modules/user";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import {
  catalogReport,
  catalogStatus,
  catalogRefresh,
  catalogDownload,
  type CatalogReport,
  type CatalogStatus
} from "@/api/supplier-catalog";
import { saveDownload } from "@/utils/received-download";
import ManagementPanel from "./ManagementPanel.vue";
import SupplierDetail from "./SupplierDetail.vue";
import NetworkDialog from "./NetworkDialog.vue";
import {
  catalogTime,
  snapshotAge,
  pageConditions,
  catalogRouteVisible
} from "./catalog-state";
defineOptions({ name: "SupplierCatalog" });
const route = useRoute(),
  router = useRouter();
const pageView = ref(
    route.query.view === "management" ? "management" : "catalog"
  ),
  visitedManagement = ref(pageView.value === "management"),
  advanced = ref(false),
  dataOpen = ref(false),
  distribution = ref(false);
const report = ref<CatalogReport>(),
  job = ref<CatalogStatus>(),
  loading = ref(false),
  downloading = ref(false),
  refreshing = ref(false),
  error = ref(""),
  statusError = ref(""),
  page = ref(1);
const filters = ref<Record<string, string>>({
  keyword: "",
  category: "",
  activity: "",
  purchase_state: "",
  focus: "",
  confidence: "",
  abc: "",
  flag: "",
  erp_state: ""
});
const applied = ref<Record<string, string>>({});
const resultsRegion = ref<HTMLElement>();
for (const key in filters.value) {
  const value = route.query[key];
  if (typeof value === "string" && value.length <= 255)
    filters.value[key] = value;
}
function rememberQuery() {
  const query: LocationQueryRaw = { ...route.query, view: pageView.value };
  for (const key in filters.value) {
    if (applied.value[key]) query[key] = applied.value[key];
    else delete query[key];
  }
  if (page.value > 1) query.page = String(page.value);
  else delete query.page;
  void router.replace({ query });
}
const manager = ref<InstanceType<typeof ManagementPanel>>(),
  supplier = ref<InstanceType<typeof SupplierDetail>>(),
  network = ref<InstanceType<typeof NetworkDialog>>();
const managementSnapshot = ref("");
const managementMetadata = ref<CatalogReport["metadata"]>();
const metadata = computed(() =>
  pageView.value === "management"
    ? managementMetadata.value
    : report.value?.metadata
);
const shownSnapshot = computed(() =>
  pageView.value === "catalog"
    ? report.value?.metadata.generated_at
    : managementSnapshot.value
);
const age = computed(() => snapshotAge(shownSnapshot.value));
let supplierOrigin = "list",
  networkOrigin = "list";
const detailSnapshot = ref("");
const { width } = useWindowSize();
const compact = computed(() => width.value < 1000);
const admin = computed(() => useUserStoreHook().roles.includes("admin"));
const additional = [
  { key: "purchase_state", label: "采购关联阶段" },
  { key: "focus", label: "品类集中度" },
  { key: "confidence", label: "分类置信度" },
  { key: "flag", label: "管理标签" },
  { key: "erp_state", label: "领星主档状态" }
];
const n = (v: number | string | null | undefined) =>
  v == null || v === "" ? "—" : businessNumber(Number(v));
const categories = computed(() =>
  Object.entries(report.value?.summary.categories || {}).sort(
    (a, b) => b[1] - a[1]
  )
);
let serial = 0,
  timer: ReturnType<typeof setTimeout> | undefined,
  active = true,
  polling = false;
function message(e: any) {
  return typeof e?.response?.data?.detail === "string"
    ? e.response.data.detail
    : "供应商数据读取失败，请重试；原筛选保留";
}
async function load(next = 1) {
  const previousPage = report.value ? page.value : undefined;
  const token = ++serial;
  loading.value = true;
  error.value = "";
  const params = pageConditions(filters.value, applied.value, next);
  try {
    const data = await catalogReport({ ...params, page: next });
    if (token !== serial || !active || !catalogRouteVisible(location.hash))
      return;
    report.value = data;
    applied.value = params;
    page.value = next;
    rememberQuery();
    if (previousPage !== undefined && previousPage !== next) {
      await nextTick();
      if (token === serial && pageView.value === "catalog")
        resultsRegion.value?.scrollIntoView({ block: "start" });
    }
  } catch (e) {
    if (token === serial) error.value = message(e);
  } finally {
    if (token === serial) loading.value = false;
  }
}
function reset() {
  for (const key in filters.value) filters.value[key] = "";
  void load();
}
async function poll() {
  if (!active || polling || document.visibilityState !== "visible") return;
  if (timer) clearTimeout(timer);
  polling = true;
  try {
    const old = job.value?.status;
    const data = await catalogStatus();
    if (!active) return;
    job.value = data;
    statusError.value = "";
    if (old === "running" && data.status === "ready") {
      if (pageView.value === "catalog") void load(page.value);
      else void manager.value?.refresh();
    }
  } catch (e) {
    statusError.value = message(e);
  } finally {
    polling = false;
    if (active && (job.value?.status === "running" || statusError.value))
      timer = setTimeout(poll, statusError.value ? 10000 : 4000);
  }
}
async function refresh() {
  if (!admin.value || refreshing.value || job.value?.status === "running")
    return;
  try {
    await ElMessageBox.confirm(
      "后台将重新读取来源并生成完整快照，成功后才替换现有数据。期间可继续查看上次快照。",
      "重建供应商分类快照",
      {
        confirmButtonText: "开始后台重建",
        cancelButtonText: "返回查看",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  refreshing.value = true;
  try {
    job.value = await catalogRefresh();
    void poll();
    ElMessage.success("已开始后台重建，可关闭此窗口继续查询");
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    refreshing.value = false;
  }
}
async function download(database = false) {
  if (
    downloading.value ||
    (!database && (!report.value || loading.value || error.value))
  )
    return;
  downloading.value = true;
  try {
    await saveDownload(
      await catalogDownload(applied.value, database),
      database ? "supplier_catalog.sqlite" : "供应商分类与产品依据.xlsx"
    );
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    downloading.value = false;
  }
}
function openSupplier(id: string, fromNetwork = false) {
  supplierOrigin = fromNetwork ? "network" : "list";
  network.value?.hide();
  if (!fromNetwork)
    detailSnapshot.value = report.value?.metadata.generated_at || "";
  supplier.value?.open(id);
}
function openNetwork(sku = "", currency = "", fromSupplier = false) {
  networkOrigin = fromSupplier ? "supplier" : "list";
  supplier.value?.hide();
  detailSnapshot.value = fromSupplier
    ? detailSnapshot.value
    : pageView.value === "management"
      ? managementSnapshot.value
      : report.value?.metadata.generated_at || "";
  network.value?.open(sku, currency);
}
function closeSupplier() {
  if (supplierOrigin === "network") {
    network.value?.resume();
    networkOrigin = "list";
  }
  supplierOrigin = "list";
}
function closeNetwork() {
  if (networkOrigin === "supplier") {
    supplier.value?.resume();
    supplierOrigin = "list";
  }
  networkOrigin = "list";
}
function chooseCategory(name: string) {
  filters.value.category = name;
  distribution.value = false;
  void load();
}
function visibility() {
  if (document.visibilityState === "visible" && active) void poll();
  else if (timer) clearTimeout(timer);
}
watch(pageView, view => {
  if (view === "management") visitedManagement.value = true;
  else if (!report.value && !loading.value) void load();
  void router.replace({ query: { ...route.query, view } });
});
onMounted(() => {
  if (pageView.value === "catalog")
    void load(
      typeof route.query.page === "string" &&
        /^[1-9]\d{0,5}$/.test(route.query.page)
        ? Number(route.query.page)
        : 1
    );
  void poll();
  document.addEventListener("visibilitychange", visibility);
});
onActivated(() => {
  active = true;
  if (pageView.value === "catalog" && !report.value && !loading.value)
    void load();
  void poll();
});
onDeactivated(() => {
  active = false;
  serial++;
  loading.value = false;
  dataOpen.value = false;
  supplier.value?.hide();
  network.value?.hide();
  if (timer) clearTimeout(timer);
});
onBeforeUnmount(() => {
  active = false;
  serial++;
  if (timer) clearTimeout(timer);
  document.removeEventListener("visibilitychange", visibility);
});
</script>
<template>
  <div class="catalog-page">
    <PageHeader
      class="catalog-header"
      title="供应商分类库"
      subtitle="找供方、看供货依据，核查备选线索"
      ><SegmentedControl
        v-model="pageView"
        :options="[
          { label: '供应商查找', value: 'catalog' },
          { label: '选商线索', value: 'management' }
        ]"
        aria-label="供应商分类库视图"
      /><el-button class="studio-ghost" @click="openNetwork()"
        >查SKU供货关系</el-button
      ><el-button class="studio-ghost" @click="dataOpen = true"
        >数据与更新</el-button
      ></PageHeader
    >
    <div class="snapshot-line">
      <span
        >分类快照
        {{ shownSnapshot ? catalogTime(shownSnapshot) : "未读取" }}
        · 全仓已同步历史</span
      ><StatusBadge v-if="job?.status === 'running'" tone="brand"
        >后台更新中，继续使用已有快照</StatusBadge
      ><el-button
        v-else-if="age !== null && age >= 2"
        class="studio-ghost attention"
        @click="dataOpen = true"
        >快照已有 {{ age }} 天 · 核对更新</el-button
      ><el-button
        class="studio-ghost"
        :loading="loading"
        @click="pageView === 'catalog' ? load(page) : manager?.refresh()"
        >刷新当前数据</el-button
      >
    </div>
    <el-alert
      v-if="error && pageView === 'catalog'"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <div v-show="pageView === 'catalog'">
      <SectionCard title="供应商查找" flush>
        <template #extra
          ><el-button
            class="studio-ghost"
            :disabled="!report || loading || !!error"
            @click="distribution = true"
            >主品类分布</el-button
          ><el-button
            class="studio-ghost"
            :disabled="!report || loading || !!error"
            :loading="downloading"
            @click="download()"
            >下载全部筛选结果</el-button
          ></template
        >
        <div class="catalog-filters">
          <el-input
            v-model="filters.keyword"
            class="keyword"
            clearable
            placeholder="名称、编码、供应商ID或SKU"
            aria-label="供应商搜索"
            @keyup.enter="load()"
          /><el-select
            v-model="filters.category"
            class="select"
            filterable
            clearable
            placeholder="供应品类"
            aria-label="供应品类"
            @change="load()"
            ><el-option
              v-for="value in report?.options.category || []"
              :key="value"
              :label="value"
              :value="value" /></el-select
          ><el-select
            v-model="filters.activity"
            class="select"
            clearable
            placeholder="合作活跃度"
            aria-label="合作活跃度"
            @change="load()"
            ><el-option
              v-for="value in report?.options.activity || []"
              :key="value"
              :label="value"
              :value="value" /></el-select
          ><el-button
            class="studio-ghost"
            :aria-expanded="advanced"
            @click="advanced = !advanced"
            >{{ advanced ? "收起条件" : "更多条件" }}</el-button
          ><el-button class="studio-primary" :loading="loading" @click="load()"
            >查询供方</el-button
          ><el-button class="studio-ghost" :disabled="loading" @click="reset"
            >重置</el-button
          >
        </div>
        <div v-show="advanced" class="catalog-filters secondary">
          <el-select
            v-for="item in additional"
            :key="item.key"
            v-model="filters[item.key]"
            class="select"
            clearable
            filterable
            :placeholder="item.label"
            :aria-label="item.label"
            ><el-option
              v-for="value in report?.options[item.key] || []"
              :key="value"
              :label="value"
              :value="value" /></el-select
          ><el-select
            v-model="filters.abc"
            class="select"
            clearable
            placeholder="分币种金额ABC"
            aria-label="分币种金额ABC"
            ><el-option
              v-for="level in ['A', 'B', 'C']"
              :key="level"
              :label="`任一币种 ${level} 类`"
              :value="level" /></el-select
          ><el-button class="studio-primary" :loading="loading" @click="load()"
            >应用全部条件</el-button
          >
        </div>
        <div class="result-summary">
          <span
            >匹配
            <strong>{{ loading || error ? "—" : n(report?.total) }}</strong>
            家</span
          ><span
            >有下单采购
            {{ loading || error ? "—" : n(report?.summary.purchased) }} 家</span
          ><span
            >品类需核对
            {{ loading || error ? "—" : n(report?.summary.needs_review) }}
            家</span
          ><span class="muted">金额按币种分别展示；默认CNY已知金额排序</span>
        </div>
        <div
          ref="resultsRegion"
          v-loading="loading"
          class="catalog-results"
          :inert="loading || !!error"
          :aria-busy="loading"
        >
          <el-table
            v-if="!compact"
            :data="report?.items || []"
            class="studio-table"
            border
            :empty-text="
              loading
                ? '正在读取供应商…'
                : '当前条件未匹配供应商，可重置筛选或用SKU查询供货关系'
            "
          >
            <el-table-column label="供应商 / 主档" min-width="255"
              ><template #default="{ row }"
                ><strong>{{ row.name }}</strong>
                <div class="muted">
                  {{ row.master?.supplier_code || "无主档编码" }} · {{ row.id }}
                </div>
                <StatusBadge
                  :tone="row.erp_state === '启用' ? 'success' : 'neutral'"
                  >{{ row.erp_state }}</StatusBadge
                ></template
              ></el-table-column
            >
            <el-table-column label="品类 / 合作" min-width="195"
              ><template #default="{ row }"
                ><strong>{{ row.main_category }}</strong>
                <div>{{ row.activity }}</div>
                <StatusBadge
                  :tone="
                    row.purchase_state === '已有下单采购' ? 'brand' : 'neutral'
                  "
                  >{{ row.purchase_state }}</StatusBadge
                ></template
              ></el-table-column
            >
            <el-table-column label="采购与报价规模" min-width="195"
              ><template #default="{ row }"
                ><strong>{{ n(row.ordered_count) }} 单采购</strong>
                <div>
                  采购 {{ n(row.sku_count) }} · 报价
                  {{ n(row.quoted_sku_count) }} 个SKU
                </div>
                <div v-for="(amount, currency) in row.amounts" :key="currency">
                  {{ n(amount.known) }} {{ currency }}
                  <span v-if="!amount.complete" class="attention"
                    >已知金额</span
                  >
                </div>
                <div class="muted">
                  最近
                  {{
                    row.last_order
                      ? catalogTime(row.last_order)
                      : "无已下单记录"
                  }}
                </div></template
              ></el-table-column
            >
            <el-table-column label="核查提醒" min-width="200"
              ><template #default="{ row }"
                ><StatusBadge v-if="row.confidence === '低'" tone="warning"
                  >品类依据需核对</StatusBadge
                >
                <p v-for="flag in row.flags.slice(0, 2)" :key="flag">
                  {{ flag }}
                </p>
                <div v-if="row.flags.length > 2" class="muted">
                  另有 {{ row.flags.length - 2 }} 项，详见依据
                </div></template
              ></el-table-column
            >
            <el-table-column label="操作" width="155" fixed="right"
              ><template #default="{ row }"
                ><el-button class="studio-primary" @click="openSupplier(row.id)"
                  >供货与依据</el-button
                ></template
              ></el-table-column
            >
          </el-table>
          <div v-else class="supplier-cards">
            <article v-for="row in report?.items || []" :key="row.id">
              <div>
                <strong>{{ row.name }}</strong>
                <div class="muted">
                  {{ row.master?.supplier_code || row.id }}
                </div>
              </div>
              <div class="card-tags">
                <StatusBadge
                  :tone="row.erp_state === '启用' ? 'success' : 'neutral'"
                  >{{ row.erp_state }}</StatusBadge
                ><StatusBadge
                  :tone="row.confidence === '低' ? 'warning' : 'neutral'"
                  >{{ row.main_category }}</StatusBadge
                ><span>{{ row.activity }}</span>
              </div>
              <div>
                {{ n(row.ordered_count) }} 单采购 · 采购
                {{ n(row.sku_count) }} / 报价
                {{ n(row.quoted_sku_count) }} 个SKU
              </div>
              <div v-for="(amount, currency) in row.amounts" :key="currency">
                {{ n(amount.known) }} {{ currency
                }}{{ amount.complete ? "" : "（已知金额）" }}
              </div>
              <el-button class="studio-primary" @click="openSupplier(row.id)"
                >查看供货商品与依据</el-button
              >
            </article>
            <el-empty
              v-if="!loading && !report?.items.length"
              description="当前条件未匹配供应商，请重置或修改筛选"
            />
          </div>
        </div>
        <div class="catalog-pagination">
          <span>{{
            loading || error
              ? "匹配数量待核对"
              : `共 ${n(report?.total)} 家，下载包含全部匹配结果`
          }}</span
          ><el-pagination
            :current-page="page"
            :page-size="50"
            :total="report?.total || 0"
            :disabled="loading || !!error"
            :pager-count="5"
            layout="prev,pager,next"
            @current-change="p => load(p)"
          />
        </div>
      </SectionCard>
    </div>
    <ManagementPanel
      v-if="visitedManagement"
      v-show="pageView === 'management'"
      ref="manager"
      :active="pageView === 'management'"
      @network="(sku, currency) => openNetwork(sku, currency)"
      @snapshot="value => (managementSnapshot = value)"
      @metadata="value => (managementMetadata = value)"
    />
    <SupplierDetail
      ref="supplier"
      :snapshot="detailSnapshot"
      @network="sku => openNetwork(sku, '', true)"
      @close="closeSupplier"
    />
    <NetworkDialog
      ref="network"
      :snapshot="detailSnapshot"
      @supplier="id => openSupplier(id, true)"
      @close="closeNetwork"
    />
    <el-dialog
      v-model="distribution"
      class="studio-dialog catalog-distribution"
      title="当前筛选的主供应品类分布"
      width="min(760px,96vw)"
      ><p>按主品类计数；点击可按该关联品类查看供应商，两种统计口径不同。</p>
      <div class="category-list">
        <button
          v-for="[name, count] in categories"
          :key="name"
          @click="chooseCategory(name)"
        >
          <span>{{ name }}</span
          ><strong>{{ n(count) }} 家</strong><span>查看关联供方 →</span>
        </button>
      </div>
      <template #footer
        ><el-button class="studio-ghost" @click="distribution = false"
          >关闭</el-button
        ></template
      ></el-dialog
    >
    <el-drawer
      v-model="dataOpen"
      class="studio-drawer"
      title="数据范围与后台更新"
      size="min(720px,96vw)"
      ><p>
        实际分类快照：{{
          metadata ? catalogTime(metadata.generated_at) : "尚未读取"
        }}
      </p>
      <p>
        采购历史：{{ metadata?.purchase_start || "未读取" }} 至
        {{ metadata?.purchase_end || "未读取" }}；采购同步水位
        {{ metadata?.source_watermark || "未提供" }}
      </p>
      <p>
        {{
          job?.auto_refresh?.schedule || "自动更新状态尚未读取"
        }}（北京时间）。打开页面只读数据库；后台更新失败保留上次成功快照。
      </p>
      <StatusBadge
        :tone="
          job?.status === 'error'
            ? 'warning'
            : job?.status === 'running'
              ? 'brand'
              : 'neutral'
        "
        >{{
          job?.status === "running"
            ? "后台构建中"
            : job?.status === "error"
              ? "最近构建未成功"
              : job && ["ready", "idle"].includes(job.status)
                ? "当前无进行中的构建"
                : "构建状态待核实"
        }}</StatusBadge
      >
      <p>{{ job?.message }}</p>
      <el-alert
        v-if="statusError"
        :title="statusError"
        type="error"
        :closable="false"
      /><el-button class="studio-ghost" @click="poll">重新读取状态</el-button>
      <details>
        <summary>完整数据口径与来源</summary>
        <p v-for="note in metadata?.notes || []" :key="note">
          {{ note }}
        </p>
        <p>
          分类置信度描述数据依据，不是质量评级；管理提醒仅供核查，不认定违约或降本。
        </p>
      </details>
      <div class="data-actions">
        <el-button
          class="studio-ghost"
          :loading="downloading"
          :disabled="!report && !managementSnapshot"
          @click="download(true)"
          >下载完整SQLite数据库</el-button
        ><el-button
          v-if="admin"
          class="studio-ghost"
          :loading="refreshing"
          :disabled="job?.status === 'running'"
          @click="refresh"
          >管理员重建快照</el-button
        >
      </div>
      <template #footer
        ><el-button class="studio-ghost" @click="dataOpen = false"
          >关闭，继续查询</el-button
        ></template
      ></el-drawer
    >
  </div>
</template>
<style scoped>
.catalog-page {
  display: grid;
  gap: 14px;
  min-width: 0;
  padding-bottom: calc(100px + var(--mobile-tabbar-h, 0px));
  font-size: var(--text-reading);
  color: var(--ink-body);
}
.catalog-results {
  scroll-margin-top: 100px;
}
.catalog-header {
  position: sticky;
  top: 0;
  z-index: 12;
}
.snapshot-line {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  color: var(--ink-muted);
}
.catalog-filters {
  display: flex;
  flex-direction: row;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 14px;
}
.catalog-filters .keyword {
  width: 290px;
  max-width: 100%;
}
.select {
  width: 170px;
  max-width: 100%;
}
.secondary {
  padding-top: 0;
}
.result-summary {
  display: flex;
  gap: 10px 22px;
  flex-wrap: wrap;
  padding: 0 14px 14px;
}
.result-summary strong {
  color: var(--ink-strong);
}
.muted {
  color: var(--ink-muted);
}
.attention {
  color: var(--warning-ink);
}
p {
  margin: 7px 0;
  line-height: 1.6;
}
.catalog-pagination {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 16px 96px 20px 14px;
}
.supplier-cards article {
  padding: 14px;
  display: grid;
  gap: 10px;
  border-top: 1px solid var(--line);
}
.supplier-cards strong {
  color: var(--ink-strong);
}
.supplier-cards .el-button {
  justify-self: start;
}
.card-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.category-list {
  display: grid;
  gap: 8px;
}
.category-list button {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 12px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
  text-align: left;
  cursor: pointer;
}
.category-list button > span:last-child {
  color: var(--brand-600);
}
summary {
  cursor: pointer;
  color: var(--brand-600);
  padding: 10px 0;
}
.data-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 16px;
}
:deep(.el-table) {
  font-size: var(--text-reading);
}
:deep(.el-button:not(.is-link)) {
  min-height: 34px;
}
.catalog-header :deep(.pph-actions) {
  flex-wrap: wrap;
  flex-shrink: 1;
  min-width: 0;
  max-width: 100%;
}
@media (max-width: 640px) {
  .catalog-filters > * {
    flex: 1 1 140px;
  }
  .catalog-filters .keyword {
    flex-basis: 100%;
    width: 100%;
  }
  .catalog-pagination {
    padding-right: 70px;
  }
  .catalog-header {
    position: static;
  }
  .catalog-header :deep(.pph-actions) {
    width: 100%;
    margin-left: 0;
  }
  .catalog-filters > .el-select {
    min-width: 0;
    width: auto;
  }
  .catalog-filters > .el-button + .el-button {
    margin-left: 0;
  }
  .snapshot-line {
    align-items: start;
  }
  .catalog-page {
    gap: 12px;
  }
}
</style>
<style>
.catalog-coverage.el-dialog,
.catalog-distribution.el-dialog {
  display: flex;
  flex-direction: column;
  max-height: 92dvh;
  margin: 4dvh auto !important;
}
.catalog-coverage .el-dialog__body,
.catalog-distribution .el-dialog__body {
  overflow: auto;
  min-height: 0;
}
.catalog-coverage .el-dialog__footer,
.catalog-distribution .el-dialog__footer {
  flex: none;
}
</style>

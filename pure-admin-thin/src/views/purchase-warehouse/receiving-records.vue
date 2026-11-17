<script setup lang="ts">
/**
 * 收货记录 · 仓库现场用 H5 页登记,这里给办公室查和导出。
 * 数据同一张表(warehouse_packages),口径由后端 build_package_query 统一,
 * 列表和导出共用一套筛选 —— 两边各写一套迟早对不上,而对账单对不上要出事。
 */
import { ref, reactive, computed, onMounted } from "vue";
import { usePublicImageDisplay } from "@/composables/usePublicImageDisplay";
import { ElMessage, ElMessageBox } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import PoUrgencyBadge from "./PoUrgencyBadge.vue";
import { usePoUrgency } from "./usePoUrgency";
import {
  listReceivingPackages,
  exportReceivingPackages,
  listStagingLocations,
  createStagingLocation,
  updateStagingLocation,
  deleteStagingLocation,
  COMPANIES,
  MATCH_STATUS_TEXT,
  ARRIVAL_STATUS_TEXT,
  type ReceivingFilters,
  type ReceivingPackage,
  type PurchaseGoodsProgress,
  type StagingLocation
} from "@/api/warehouse-receiving";

defineOptions({ name: "PurchaseWarehouseReceivingRecords" });

/** 暂存位名录:筛选下拉与 H5 确认页共用同一份,不再写死 */
const locations = ref<StagingLocation[]>([]);
const locationNames = computed(() => locations.value.map(l => l.name));

async function loadLocations() {
  try {
    locations.value = (await listStagingLocations()) ?? [];
  } catch {
    // 名录拉不到不该让整页打不开,筛选里少个下拉而已
    locations.value = [];
  }
}

const rows = ref<ReceivingPackage[]>([]);
const localProductImage = usePublicImageDisplay(() =>
  rows.value.flatMap(row => [row.label_photo_url, row.package_photo_url])
);
const { poUrgency, poUrgencyError } = usePoUrgency(rows, values => ({
  package_ids: values.map(r => r.package_id)
}));
const total = ref(0);
const loading = ref(false);
const exporting = ref(false);
const page = ref(1);
const pageSize = ref(20);

const dateRange = ref<[string, string] | null>(null);
const filters = reactive({
  company: "",
  match_status: "",
  arrival_status: "",
  staging_location: "",
  keyword: ""
});

function currentFilters(): ReceivingFilters {
  const f: ReceivingFilters = {};
  if (dateRange.value?.[0]) f.date_from = dateRange.value[0];
  if (dateRange.value?.[1]) f.date_to = dateRange.value[1];
  if (filters.company) f.company = filters.company;
  if (filters.match_status) f.match_status = filters.match_status;
  if (filters.arrival_status) f.arrival_status = filters.arrival_status;
  if (filters.staging_location) f.staging_location = filters.staging_location;
  if (filters.keyword.trim()) f.keyword = filters.keyword.trim();
  return f;
}

async function load() {
  loading.value = true;
  try {
    const res = await listReceivingPackages({
      ...currentFilters(),
      offset: (page.value - 1) * pageSize.value,
      limit: pageSize.value
    });
    rows.value = res.items ?? [];
    total.value = res.total ?? 0;
  } catch (e: any) {
    ElMessage.error(e?.message || "加载失败");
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
  dateRange.value = null;
  filters.company = "";
  filters.match_status = "";
  filters.arrival_status = "";
  filters.staging_location = "";
  filters.keyword = "";
  search();
}

async function onExport() {
  exporting.value = true;
  try {
    const { blob, filename } = await exportReceivingPackages(currentFilters());
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  } catch (e: any) {
    ElMessage.error(e?.message || "导出失败");
  } finally {
    exporting.value = false;
  }
}

/** 面单照在前、包裹照在后 —— 与现场拍摄顺序一致,预览时不用猜哪张是哪张 */
function photosOf(row: ReceivingPackage): string[] {
  return [row.label_photo_url, row.package_photo_url].filter(
    Boolean
  ) as string[];
}

function fmtTime(iso: string | null) {
  if (!iso) return "—";
  return iso.replace("T", " ").slice(0, 16);
}

function orderProgressText(row: ReceivingPackage, orderSn: string) {
  const count = row.order_progress?.find(
    value => value.order_sn === orderSn
  )?.received_boxes;
  return typeof count === "number" && Number.isInteger(count) && count >= 0
    ? `已登记 ${count} 箱 · 总箱数未确认`
    : "登记箱数暂不可用 · 总箱数未确认";
}

function goodsOf(row: ReceivingPackage, orderSn: string) {
  return (row.goods_progress || []).filter(value => value.order_sn === orderSn);
}

function quantityText(value: number | null, goods: PurchaseGoodsProgress) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? `${value} ${goods.unit_label || "采购单位"}`
    : "数量未记录";
}

function recordedQuantity(
  goods: PurchaseGoodsProgress,
  kind: "received" | "checked"
) {
  const value = goods[`${kind}_quantity`];
  if (typeof value === "number") return quantityText(value, goods);
  const known = goods[`${kind}_known_quantity`];
  const missing =
    kind === "received" ? goods.unrecorded_arrivals : goods.unrecorded_batches;
  const unit = kind === "received" ? "次来货" : "批质检";
  return `${known > 0 ? `已记录 ${quantityText(known, goods)}` : "数量未记录"}${missing ? `；另 ${missing} ${unit}未记数量` : ""}`;
}

function arrivalJudgement(goods: PurchaseGoodsProgress) {
  return {
    unknown: "暂不确定",
    likely_complete: "这批货应该已到齐",
    incomplete: "知道这款货还有没到的"
  }[goods.arrival_judgement || "unknown"];
}

function purchaseDifference(goods: PurchaseGoodsProgress) {
  if (
    typeof goods.received_quantity === "number" &&
    typeof goods.purchase_quantity === "number" &&
    goods.received_quantity > goods.purchase_quantity
  ) {
    return `实收超过采购参考 ${quantityText(goods.received_quantity - goods.purchase_quantity, goods)}，待核对`;
  }
  if (
    goods.arrival_judgement === "incomplete" &&
    goods.not_arrived_quantity === 0
  )
    return "账面已达采购参考，但现场判断仍有未到，二者待核对";
  return goods.not_arrived_quantity === null
    ? "账面差额暂无法确认"
    : `账面未到差额 ${quantityText(goods.not_arrived_quantity, goods)}`;
}

const isEmpty = computed(() => !loading.value && rows.value.length === 0);

// ---------- 暂存位管理 ----------
const locDialog = ref(false);
const locSaving = ref(false);
const newLocName = ref("");
/** 正在改名的那一行;null 表示没有行在编辑态 */
const editingId = ref<number | null>(null);
const editingName = ref("");

async function addLocation() {
  const name = newLocName.value.trim();
  if (!name) return;
  locSaving.value = true;
  try {
    await createStagingLocation(name);
    newLocName.value = "";
    await loadLocations();
  } catch (e: any) {
    ElMessage.error(e?.message || "添加失败");
  } finally {
    locSaving.value = false;
  }
}

function startEdit(row: StagingLocation) {
  editingId.value = row.id;
  editingName.value = row.name;
}

async function saveEdit() {
  const name = editingName.value.trim();
  if (editingId.value == null || !name) return;
  locSaving.value = true;
  try {
    await updateStagingLocation(editingId.value, name);
    editingId.value = null;
    await loadLocations();
  } catch (e: any) {
    ElMessage.error(e?.message || "保存失败");
  } finally {
    locSaving.value = false;
  }
}

async function removeLocation(row: StagingLocation) {
  try {
    await ElMessageBox.confirm(
      `删除后新登记时不能再选「${row.name}」。已经放在这个位置的历史记录不受影响,仍显示「${row.name}」。`,
      "删除暂存位",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" }
    );
  } catch {
    return; // 用户取消
  }
  try {
    await deleteStagingLocation(row.id);
    await loadLocations();
  } catch (e: any) {
    ElMessage.error(e?.message || "删除失败");
  }
}

onMounted(() => {
  load();
  loadLocations();
});
</script>

<template>
  <div class="recv-page">
    <PageHeader title="收货记录" :subtitle="`共 ${total} 箱`">
      <el-button @click="locDialog = true">暂存位管理</el-button>
      <el-button :loading="exporting" @click="onExport">导出</el-button>
    </PageHeader>

    <div class="recv-filters">
      <!-- EP 的 daterange 宽度由 --el-date-editor-daterange-width 决定(默认 350),
           且 .el-range-editor 用它设 width。scoped 里写 !important 压不稳,
           直接行内改这个变量 —— 行内优先级最高,组件自己的规则盖不掉。 -->
      <el-date-picker
        v-model="dateRange"
        class="recv-date"
        style="--el-date-editor-daterange-width: 228px; width: 228px"
        type="daterange"
        value-format="YYYY-MM-DD"
        start-placeholder="起始日"
        end-placeholder="结束日"
        range-separator="~"
        :clearable="true"
        @change="search"
      />
      <el-select
        v-model="filters.company"
        placeholder="归属公司"
        clearable
        style="width: 116px"
        @change="search"
      >
        <el-option v-for="c in COMPANIES" :key="c" :label="c" :value="c" />
      </el-select>
      <el-select
        v-model="filters.match_status"
        placeholder="匹配状态"
        clearable
        style="width: 116px"
        @change="search"
      >
        <el-option
          v-for="(text, key) in MATCH_STATUS_TEXT"
          :key="key"
          :label="text"
          :value="key"
        />
      </el-select>
      <el-select
        v-model="filters.arrival_status"
        placeholder="到货状态"
        clearable
        style="width: 116px"
        @change="search"
      >
        <el-option
          v-for="(text, key) in ARRIVAL_STATUS_TEXT"
          :key="key"
          :label="text"
          :value="key"
        />
      </el-select>
      <el-select
        v-model="filters.staging_location"
        placeholder="暂存位"
        clearable
        style="width: 96px"
        @change="search"
      >
        <el-option v-for="l in locationNames" :key="l" :label="l" :value="l" />
      </el-select>
      <el-input
        v-model="filters.keyword"
        placeholder="快递单号 / 采购单号"
        clearable
        style="width: 180px"
        @keyup.enter="search"
        @clear="search"
      />
      <el-button @click="search">查询</el-button>
      <el-button text @click="reset">重置</el-button>
    </div>

    <div class="recv-table-wrap">
      <p v-if="poUrgencyError" role="status">{{ poUrgencyError }}</p>
      <el-table
        v-loading="loading"
        :data="rows"
        class="recv-table"
        height="100%"
        size="default"
        :show-overflow-tooltip="true"
      >
        <el-table-column label="快递单号" width="180">
          <template #default="{ row }">
            <span class="mono">{{ row.logistics_no }}</span>
          </template>
        </el-table-column>

        <el-table-column
          label="采购单"
          min-width="320"
          :show-overflow-tooltip="false"
        >
          <template #default="{ row }">
            <template v-if="row.order_sns.length">
              <div
                v-for="orderSn in row.order_sns"
                :key="orderSn"
                class="recv-order"
              >
                <span class="mono">{{ orderSn }}</span>
                <div
                  v-for="goods in goodsOf(row, orderSn)"
                  :key="goods.item_id"
                  class="recv-goods-progress"
                >
                  <b
                    >{{ goods.sku
                    }}{{
                      goods.product_name ? ` · ${goods.product_name}` : ""
                    }}</b
                  >
                  <span
                    >{{
                      goods.purchase_quantity_source === "snapshot"
                        ? "采购参考"
                        : "采购"
                    }}
                    {{
                      goods.purchase_quantity === null
                        ? "数量待核实"
                        : quantityText(goods.purchase_quantity, goods)
                    }}</span
                  >
                  <span v-if="goods.purchase_quantity_source === 'snapshot'"
                    >当前采购资料暂不可用，沿用历史采购数量</span
                  >
                  <span v-if="goods.quantity_note">{{
                    goods.quantity_note
                  }}</span>
                  <span>已实收 {{ recordedQuantity(goods, "received") }}</span>
                  <span
                    >已记录质检 {{ recordedQuantity(goods, "checked") }}</span
                  >
                  <span v-if="goods.pending_quantity !== null"
                    >已到待检
                    {{ quantityText(goods.pending_quantity, goods) }}</span
                  >
                  <span>{{ purchaseDifference(goods) }}</span>
                  <span
                    >到货判断：{{
                      arrivalJudgement(goods)
                    }}（本采购单的本款货品）</span
                  >
                  <span
                    v-if="
                      goods.exception_quantity != null &&
                      goods.exception_quantity > 0
                    "
                    >其中已报异常
                    {{
                      quantityText(goods.exception_quantity, goods)
                    }}，处理结果另看异常记录</span
                  >
                </div>
                <span
                  v-if="!goodsOf(row, orderSn).length"
                  class="recv-order-progress"
                  >商品数量暂不可用</span
                >
                <details class="recv-order-progress">
                  <summary>收货箱参考（辅助）</summary>
                  {{ orderProgressText(row, orderSn) }}
                </details>
              </div>
            </template>
            <span v-else class="faint">
              {{ MATCH_STATUS_TEXT[row.match_status] || row.match_status }}
            </span>
            <PoUrgencyBadge
              :flags="poUrgency.packages[row.package_id]"
              package-scope
            />
          </template>
        </el-table-column>

        <el-table-column label="归属公司" width="100">
          <template #default="{ row }">{{ row.company || "—" }}</template>
        </el-table-column>

        <el-table-column label="到货状态" width="100">
          <template #default="{ row }">
            <span :class="{ danger: row.arrival_status !== 'normal' }">
              {{
                ARRIVAL_STATUS_TEXT[row.arrival_status] || row.arrival_status
              }}
            </span>
          </template>
        </el-table-column>

        <el-table-column label="收货员" width="90">
          <template #default="{ row }">{{
            row.received_by_name || "—"
          }}</template>
        </el-table-column>

        <!-- 160:「2026-08-14 13:47」等宽 16 字符 + 单元格左右内边距,140 会被截成 1… -->
        <el-table-column label="收货日期" width="160">
          <template #default="{ row }">
            <span class="mono faint">{{ fmtTime(row.received_at) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="暂存位" width="80">
          <template #default="{ row }">
            <span class="mono">{{ row.staging_location || "—" }}</span>
          </template>
        </el-table-column>

        <el-table-column label="照片" width="96">
          <template #default="{ row }">
            <div v-if="photosOf(row).length" class="thumbs">
              <!-- 直接给缩略图,不给「2 张」这种文字:文字看不出能点。
                 预览用 el-image 自带的,省掉一套自写 viewer。
                 lazy + scroll-container:一页 100 条就是 200 张原图,不能一次全拉。 -->
              <el-image
                v-for="(url, i) in photosOf(row)"
                :key="url"
                :src="localProductImage(url, true)"
                :preview-src-list="
                  photosOf(row).map(url => localProductImage(url))
                "
                :initial-index="i"
                preview-teleported
                hide-on-click-modal
                fit="cover"
                lazy
                scroll-container=".el-table__body-wrapper"
                class="thumb"
              />
            </div>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column label="备注" min-width="160">
          <template #default="{ row }">
            <span v-if="row.remark">{{ row.remark }}</span>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <template #empty>
          <!-- 没用共享的 EmptyState:它是给窄面板设计的(32px 图标 / 14px 字 / 自带
               承载面),嵌在整张表的空白里又小又是框中框,一路覆盖它的默认值不如直接写。
               icon 必须是已 addIcon 过的 token,未注册会静默空白(CLAUDE.md 踩过的坑)。 -->
          <div v-if="isEmpty" class="recv-empty">
            <IconifyIconOffline icon="ph/tray" />
            <span>没有收货记录</span>
          </div>
        </template>
      </el-table>
    </div>

    <div class="recv-pager">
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

    <el-dialog
      v-model="locDialog"
      title="暂存位管理"
      width="480px"
      @open="loadLocations"
    >
      <p class="loc-hint">
        这里只管「以后能选哪些位置」。改名或删除
        <b>不会影响已登记的记录</b>——包裹上存的是收货当时的名字。
      </p>

      <div class="loc-add">
        <el-input
          v-model="newLocName"
          placeholder="新暂存位名称,如 PH01"
          maxlength="64"
          @keyup.enter="addLocation"
        />
        <el-button type="primary" :loading="locSaving" @click="addLocation">
          添加
        </el-button>
      </div>

      <div v-if="!locations.length" class="loc-empty">
        还没有暂存位。现场要能选位置,至少加一个。
      </div>

      <div v-for="row in locations" :key="row.id" class="loc-row">
        <template v-if="editingId === row.id">
          <el-input
            v-model="editingName"
            maxlength="64"
            @keyup.enter="saveEdit"
          />
          <el-button :loading="locSaving" @click="saveEdit">保存</el-button>
          <el-button text @click="editingId = null">取消</el-button>
        </template>
        <template v-else>
          <span class="loc-name">{{ row.name }}</span>
          <el-button text @click="startEdit(row)">改名</el-button>
          <el-button text class="danger" @click="removeLocation(row)">
            删除
          </el-button>
        </template>
      </div>
    </el-dialog>
  </div>
</template>

<style scoped lang="scss">
/* 整页占满可视区,表格吃掉剩余高度 —— 数据多少都不改变版面,分页永远在右下角。
   112px 是门户顶栏 + 标签页的高度,与 daily-sales-sheet 同口径。 */
.recv-page {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 112px);
  min-height: 420px;
}

/* 筛选靠左紧凑排,不铺满整行 —— 每项定宽、不给 flex-grow,右边留白就留着。
   撑满一行只会让眼睛横向跑很远,却一个字的信息量都没多。 */
.recv-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: flex-start;
  margin-bottom: 12px;

  /* 任何子项都不许被拉伸 */
  > * {
    flex: 0 0 auto;
  }
}

/* flex 子项要能收缩,min-height:0 不能省,否则表格撑破容器把分页顶出屏幕 */
.recv-table-wrap {
  flex: 1;
  min-height: 0;
}

/* STYLE.md §5.3:表格正文不低于 13.5px */
.recv-table {
  height: 100%;
  font-size: 13.5px;

  :deep(.el-table__cell) {
    padding: 9px 0;
  }

  /* 空态:整张表的空白很大,图标和字都要撑得住,否则像坏了 */
  .recv-empty {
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

.thumbs {
  display: flex;
  gap: 4px;
  align-items: center;
}

.thumb {
  width: 34px;
  height: 34px;
  cursor: zoom-in;
  background: var(--fill-weak, var(--surface-base));
  border: 1px solid var(--line);
  border-radius: 6px;
}

.mono {
  font-family: var(--font-mono);
}

.faint {
  color: var(--ink-muted);
}

.recv-order {
  display: flex;
  flex-direction: column;
  min-width: 0;
  white-space: normal;
  overflow-wrap: anywhere;

  + .recv-order {
    margin-top: 8px;
  }
}

.recv-order-progress {
  font-family: var(--font-sans);
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.recv-goods-progress {
  display: flex;
  flex-direction: column;
  padding-block: 8px;
  font-family: var(--font-sans);
  font-size: var(--text-reading);
  border-bottom: 1px solid var(--line);

  span {
    color: var(--ink-muted);
  }
}

.danger {
  color: var(--danger);
}

.recv-pager {
  display: flex;
  flex: 0 0 auto;
  justify-content: flex-end;
  padding-top: 12px;
}

/* ---- 暂存位管理弹层 ---- */
.loc-hint {
  margin: 0 0 14px;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-muted);
}

.loc-add {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}

.loc-row {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 8px 0;
  border-top: 1px solid var(--line);
}

.loc-name {
  flex: 1;
  font-family: var(--font-mono);
  font-size: 14px;
}

.loc-empty {
  padding: 22px 0;
  font-size: 13.5px;
  color: var(--ink-muted);
  text-align: center;
  border-top: 1px solid var(--line);
}

.danger {
  color: var(--danger);
}
</style>

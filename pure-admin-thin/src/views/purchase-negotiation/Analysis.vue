<script setup lang="ts">
import {
  businessNumber,
  businessNumberCell
} from "../../utils/business-number.mjs";
import { saveDownload } from "@/utils/received-download";
import { computed, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import {
  negotiationOverview,
  negotiationDownload,
  type NegotiationReport,
  type LinkedProduct
} from "@/api/purchase-negotiation";
import OverviewCharts from "./OverviewCharts.vue";
import MonthlyTrends from "./MonthlyTrends.vue";
import AdvicePreview from "./AdvicePreview.vue";
import ScopeFilters from "./ScopeFilters.vue";
import ProductDrawer from "./ProductDrawer.vue";
import ProductIdentity from "./ProductIdentity.vue";
import CatalogSummary from "../supplier-catalog/CatalogSummary.vue";
defineOptions({ name: "NegotiationAnalysis" });
const props = defineProps<{ initialQuery: Record<string, string | number> }>();
defineEmits<{ advice: [product?: { sku: string; currency: string }] }>();
const router = useRouter();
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
const selectedKey = ref("");
const page = ref(1);
const loading = ref(false);
const downloading = ref(false);
const error = ref("");
const details = ref<InstanceType<typeof ProductDrawer>>();
const lastParams = ref<Record<string, string | number>>({});
let requestId = 0;
const warehouses = [
  { label: "精铺 · Top100", value: "jingpu" },
  { label: "铺货 · Top50", value: "puhuo" },
  { label: "澳洲铺货 · Top50", value: "australia" },
  { label: "希音 · Top50", value: "shein" }
];
const group = computed(() =>
  report.value?.groups.find(g => g.key === active.value)
);
const items = computed(() => (group.value?.items || []) as LinkedProduct[]);
const selected = computed(
  () => items.value.find(i => key(i) === selectedKey.value) || items.value[0]
);
const visible = computed(() =>
  items.value.slice((page.value - 1) * 10, page.value * 10)
);
const associated = computed(
  () => items.value.filter(i => i.associations.product).length
);
const exceptions = computed(() => {
  const unique = new Map<
    string,
    LinkedProduct["associations"]["exceptions"][number] & {
      sku: string;
      image_url?: string | null;
      product_name?: string;
    }
  >();
  for (const i of items.value)
    for (const e of i.associations.exceptions)
      unique.set(`${e.source_id}:${e.source_row}`, {
        ...e,
        sku: i.sku,
        image_url: i.image_url,
        product_name: i.product_name
      });
  return [...unique.values()];
});
function key(i: LinkedProduct) {
  return `${i.sku}\u0000${i.currency}`;
}
function number(value: number | string | null | undefined) {
  return value == null ? "—" : businessNumber(value);
}
function select(i: LinkedProduct) {
  selectedKey.value = key(i);
  const index = items.value.findIndex(item => key(item) === key(i));
  if (index >= 0) page.value = Math.floor(index / 10) + 1;
}
function message(e: any) {
  return typeof e?.response?.data?.detail === "string"
    ? e.response.data.detail
    : "采购关联数据读取失败，请重试";
}
async function load(reset = false) {
  const id = ++requestId;
  loading.value = true;
  error.value = "";
  const params: Record<string, string | number> = {
    group: active.value,
    date_basis: basis.value,
    keyword: keyword.value
  };
  if (!reset && range.value.length === 2)
    [params.start, params.end] = range.value;
  try {
    const data = await negotiationOverview(params);
    if (id !== requestId) return;
    report.value = data;
    range.value = [data.start, data.end];
    lastParams.value = { ...params, start: data.start, end: data.end };
    page.value = 1;
    selectedKey.value = "";
  } catch (e) {
    if (id === requestId) error.value = message(e);
  } finally {
    if (id === requestId) loading.value = false;
  }
}
async function download() {
  if (!report.value || loading.value || downloading.value || error.value)
    return;
  downloading.value = true;
  try {
    const blob = await negotiationDownload({
      ...lastParams.value,
      scope: "top"
    });
    await saveDownload(
      blob,
      `采购议价_${group.value?.label}_Top_${report.value.start}_${report.value.end}.xlsx`
    );
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    downloading.value = false;
  }
}
function sourceStatus(value: string) {
  return (
    (
      {
        ready: "同步正常",
        stale: "已过期或最近同步失败",
        never: "尚未成功同步",
        unavailable: "暂不可用"
      } as Record<string, string>
    )[value] || "未知"
  );
}
function safeLink(value: string) {
  try {
    const u = new URL(value);
    return u.protocol === "https:" && u.hostname === "ocn8fa9lymm6.feishu.cn"
      ? value
      : undefined;
  } catch {
    return undefined;
  }
}
const filters = computed(() => ({ ...lastParams.value, group: active.value }));
const ready = computed(() => !!report.value && !loading.value && !error.value);
defineExpose({ load, download, loading, downloading, ready, filters });
watch(active, () => load());
onMounted(() => load());
</script>
<template>
  <div class="negotiation-home">
    <ScopeFilters
      v-model:range="range"
      v-model:basis="basis"
      v-model:keyword="keyword"
      title="采购范围"
      placeholder="在Top中搜索SKU、品名或供应商"
      :loading="loading"
      :start="report?.start"
      :end="report?.end"
      :watermark="report?.source_watermark"
      @query="load()"
      @reset="load(true)"
      ><SegmentedControl
        v-model="active"
        :options="warehouses"
        aria-label="采购仓库分区"
    /></ScopeFilters>
    <el-alert
      v-if="error"
      :title="error + '；下方如有数据为上次成功结果。'"
      type="error"
      :closable="false"
      show-icon
    />
    <div
      v-if="group"
      v-loading="loading"
      :inert="loading || !!error"
      class="analysis"
    >
      <MetricGrid plain class="overview-metrics">
        <MetricCard
          label="当前Top产品与币种"
          :value="items.length"
          :caption="`本仓全部 ${number(group.sku_count)} 组`"
        />
        <MetricCard
          label="Top涉及供应商与币种"
          :value="group.supplier_count"
          caption="基于完整Top集合"
        />
        <MetricCard
          label="已关联产品档案"
          :value="associated"
          :caption="`Top中 ${items.length - associated} 组待匹配或暂不可用`"
        />
        <MetricCard
          label="关联异常原始记录"
          :value="exceptions.length"
          caption="按来源与原行号去重，不作为不良率"
        />
      </MetricGrid>
      <MonthlyTrends :items="items" :selected="selected" @select="select" />
      <OverviewCharts
        :items="items"
        :suppliers="group.suppliers"
        :selected="selected"
        @select="select"
        @details="row => details?.open(row)"
      />
      <AdvicePreview
        :params="lastParams"
        :group="active"
        :selected="selected"
        @open="$emit('advice', selected)"
      />
      <SectionCard
        title="Top产品关联清单"
        subtitle="分类、开发人、采购单、供应商、价格与异常同时核对；点击产品切换价格图和下方批次"
        flush
      >
        <el-table
          :data="visible"
          class="studio-table"
          :row-class-name="
            ({ row }) =>
              selected && key(row) === key(selected)
                ? 'is-selected-product'
                : ''
          "
          max-height="580"
          @row-click="select"
        >
          <el-table-column prop="rank" label="排名" width="70" />
          <el-table-column label="SKU / 品名" min-width="220" fixed
            ><template #default="{ row }"
              ><ProductIdentity
                :product="row"
                link
                @open="select(row)" /></template
          ></el-table-column>
          <el-table-column label="分类 / 开发人" min-width="175"
            ><template #default="{ row }"
              >{{ row.associations.product?.category_name || "分类待补充" }}
              <div class="hint">
                {{
                  row.associations.product?.product_developer || "开发人待补充"
                }}
              </div></template
            ></el-table-column
          >
          <el-table-column label="采购量" width="110" align="right"
            ><template #default="{ row }">{{
              number(row.quantity)
            }}</template></el-table-column
          >
          <el-table-column prop="currency" label="币种" width="80" />
          <el-table-column label="采购金额" width="140" align="right"
            ><template #default="{ row }">{{
              number(row.amount)
            }}</template></el-table-column
          >
          <el-table-column label="最新价" width="120" align="right"
            ><template #default="{ row }"
              >{{ number(row.latest_price) }}
              <div v-if="row.high_price" class="warning">
                单价＞15元
              </div></template
            ></el-table-column
          >
          <el-table-column
            prop="latest_supplier"
            label="最新下单供应商"
            min-width="210"
          />
          <el-table-column
            prop="order_count"
            label="采购单数"
            width="100"
            align="right"
          />
          <el-table-column
            prop="supplier_count"
            label="供应商数"
            width="100"
            align="right"
          />
          <el-table-column label="质量异常" min-width="140"
            ><template #default="{ row }"
              >{{ row.matched_exceptions }}条已关联
              <div class="hint">
                {{ row.review_exceptions }}条待核对
              </div></template
            ></el-table-column
          >
          <el-table-column label="议价依据" min-width="240"
            ><template #default="{ row }"
              >{{ row.reasons.join("；") }}
              <div v-for="w in row.warnings" :key="w" class="warning">
                {{ w }}
              </div></template
            ></el-table-column
          >
          <el-table-column label="单据依据" width="100" fixed="right"
            ><template #default="{ row }"
              ><el-button
                class="studio-ghost negotiation-action"
                @click.stop="details?.open(row)"
                >全部批次</el-button
              ></template
            ></el-table-column
          >
        </el-table>
        <div class="pagination">
          <span>共 {{ items.length }} 组Top，图表及关联统计涵盖全部页</span
          ><el-pagination
            v-model:current-page="page"
            :page-size="10"
            :total="items.length"
            layout="prev, pager, next, total"
          />
        </div>
      </SectionCard>
      <SectionCard
        v-if="selected"
        :title="`${selected.sku} · 采购批次与产品档案`"
        subtitle="选中产品的全部采购批次，保留采购单与明细ID"
        flush
      >
        <div class="facts">
          <ProductIdentity :product="selected" :compact="false" />
          {{ selected.currency }} · 分类
          {{ selected.associations.product?.category_name || "待补充" }} ·
          开发人
          {{ selected.associations.product?.product_developer || "待补充" }} ·
          档案参考价
          {{
            number(selected.associations.product?.cg_price)
          }}（当前档案值，不等于历史成交价）
          <p
            v-for="p in selected.price_ranges"
            :key="`${p.is_tax}:${p.tax_rate}`"
            class="hint"
          >
            含税标识 {{ p.is_tax ?? "未知" }} / 税率
            {{ number(p.tax_rate) }}：有效批次单价 {{ number(p.min) }}～{{
              number(p.max)
            }}
            {{ selected.currency }}，{{
              p.count
            }}条记录；价差需核实规格、单位、税费和交付条件。
          </p>
        </div>
        <el-table
          :data="selected.batches"
          class="studio-table"
          max-height="350"
          stripe
        >
          <el-table-column
            prop="order_sn"
            label="采购单号"
            min-width="160"
          /><el-table-column
            prop="item_id"
            label="明细ID"
            width="115"
          /><el-table-column prop="supplier" label="供应商" min-width="230" />
          <el-table-column label="下单时间" min-width="180"
            ><template #default="{ row }">{{
              row.order_time || "未下单"
            }}</template></el-table-column
          >
          <el-table-column
            :formatter="businessNumberCell"
            prop="quantity"
            label="采购量"
            width="100"
          /><el-table-column label="单价" width="100"
            ><template #default="{ row }">{{
              number(row.price)
            }}</template></el-table-column
          ><el-table-column
            :label="`采购金额 (${selected.currency})`"
            min-width="165"
            align="right"
            ><template #default="{ row }">{{
              number(row.amount)
            }}</template></el-table-column
          ><el-table-column prop="status" label="采购状态" width="110" />
        </el-table>
      </SectionCard>
      <SectionCard
        title="Top产品关联质量异常"
        subtitle="按采购单号＋精确SKU匹配，缺采购单号为待核对；保留原始记录依据"
        flush
      >
        <div class="facts">
          <p
            v-for="s in items[0]?.associations.sources || []"
            :key="s.source_id"
            class="hint"
          >
            {{ s.source_id === 1 ? "新品异常" : "亚马逊异常" }}：{{
              sourceStatus(s.status)
            }}
            · 最近成功 {{ s.synced_at || "无" }}
          </p>
          <p class="hint">
            无异常记录不表示质量合格。合并不良数不分摊、跨来源不相加；到货、正式IQC和退换货尚未完整接入。
          </p>
        </div>
        <el-table
          :data="exceptions"
          class="studio-table"
          max-height="420"
          stripe
        >
          <el-table-column label="商品 / SKU" min-width="220"
            ><template #default="{ row }"
              ><ProductIdentity :product="row" /></template></el-table-column
          ><el-table-column
            prop="purchase_order"
            label="采购单号"
            min-width="160"
          />
          <el-table-column label="来源 / 原行号" min-width="150"
            ><template #default="{ row }"
              >{{ row.source_id === 1 ? "新品异常" : "亚马逊异常" }} /
              {{ row.source_row }}</template
            ></el-table-column
          >
          <el-table-column label="关联状态" width="100"
            ><template #default="{ row }">{{
              row.kind === "matched" ? "已关联" : "待核对"
            }}</template></el-table-column
          >
          <el-table-column label="不良数" width="150"
            ><template #default="{ row }">{{
              row.quantity_scope === "merged"
                ? "合并登记待拆分"
                : row.quantity_status === "present"
                  ? number(row.bad_quantity)
                  : "未填或无效"
            }}</template></el-table-column
          >
          <el-table-column
            prop="detail"
            label="异常原文"
            min-width="230"
          /><el-table-column
            prop="handling_result"
            label="处理结果"
            min-width="180"
          /><el-table-column
            prop="replenishment"
            label="补货状态"
            width="120"
          />
          <el-table-column label="依据" width="105"
            ><template #default="{ row }"
              ><a
                v-if="safeLink(row.source_url)"
                class="negotiation-record-link"
                :href="safeLink(row.source_url)"
                target="_blank"
                rel="noopener noreferrer"
                >原始记录</a
              ></template
            ></el-table-column
          >
        </el-table>
      </SectionCard>
      <CatalogSummary v-if="router.hasRoute('SupplierCatalog')" />
    </div>
    <ProductDrawer ref="details" :params="lastParams" :group="active" />
  </div>
</template>
<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;
.analysis :deep(.is-selected-product td:first-child) {
  @include studio.row-active;
}
.analysis :deep(.is-selected-product td) {
  background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
}
.overview-metrics {
  padding: 0;
}
.overview-metrics :deep(.portal-metric.is-plain) {
  padding: 8px 16px;
}
@media (max-width: 640px) {
  .overview-metrics :deep(.portal-metric) {
    min-width: 0;
  }
  .analysis .overview-metrics.is-plain {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.negotiation-home,
.analysis {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  min-width: 0;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.pagination {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}
.hint {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
  margin-top: 8px;
}
.warning {
  color: var(--warning-ink);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.pagination {
  padding: 16px;
  justify-content: space-between;
  font-size: var(--text-reading);
}
.facts {
  padding: 16px;
  font-size: var(--text-reading);
  line-height: 1.8;
}
a {
  color: var(--brand-ink);
}
</style>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import {
  getStoreDetails,
  type DetailDomain,
  type StoreDetails
} from "@/api/store-lifecycle";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import SourceRefresh from "./SourceRefresh.vue";
import InventoryHistoryChart from "./InventoryHistoryChart.vue";
import { dateText, errorText, label, tone } from "./shared";
const props = defineProps<{
  shopId: string;
  finance: boolean;
  monitored?: boolean;
  initialDomain?: DetailDomain;
  mode?: "products" | "finance";
}>();
const emit = defineEmits<{ domainChange: [domain: DetailDomain] }>();
const domain = ref<DetailDomain>(props.initialDomain || "fba_inventory");
const page = ref(1);
const dates = ref<string[]>([]);
const keywordDrafts = ref<Partial<Record<DetailDomain, string>>>({});
const appliedKeywords = ref<Partial<Record<DetailDomain, string>>>({});
const data = ref<StoreDetails>();
const loading = ref(false);
const error = ref("");
const hasPeriod = computed(() =>
  ["operating_expenses", "inventory_history", "listing_history"].includes(
    domain.value
  )
);
const searchFields: Partial<Record<DetailDomain, string>> = {
  listing_catalog: "Seller SKU / 本地 SKU / ASIN / 商品名称",
  listing_history: "Seller SKU / ASIN",
  fba_inventory: "Seller SKU / FNSKU / ASIN",
  local_inventory: "SKU / FNSKU / 仓库名称"
};
const sourceNames: Record<string, string> = {
  listing: "商品目录",
  fba: "FBA 库存",
  "listing+cangku": "本地库存",
  fba_history: "FBA 库存历史",
  amazon_listing_submission_events: "商品链接操作记录",
  amz_shop_balance: "店铺余额记录",
  margin: "订单利润表"
};
const keyword = computed({
  get: () => keywordDrafts.value[domain.value] || "",
  set: value => (keywordDrafts.value[domain.value] = value)
});
const appliedKeyword = computed(() => appliedKeywords.value[domain.value]);
let sequence = 0;
const choices = computed(() => [
  ...(props.mode !== "finance"
    ? [
        { label: "商品链接", value: "listing_catalog" },
        { label: "FBA库存", value: "fba_inventory" },
        { label: "本地库存", value: "local_inventory" },
        { label: "库存变化", value: "inventory_history" },
        { label: "链接操作历史", value: "listing_history" }
      ]
    : []),
  ...(props.finance && props.mode !== "products"
    ? [
        { label: "账户余额", value: "balance" },
        { label: "已记录费用", value: "operating_expenses" }
      ]
    : [])
]);
const labels: Record<string, string> = {
  record_date: "来源日期",
  warehouse: "仓库",
  warehouse_id: "仓库编号",
  sku: "SKU",
  seller_sku: "Seller SKU",
  msku: "MSKU",
  fnsku: "FNSKU",
  asin: "ASIN",
  available: "可用数量",
  in_transit: "在途数量",
  unsellable: "不可售数量",
  amount: "原币余额",
  currency: "币种",
  is_parent: "父体标识",
  local_sku: "本地SKU",
  parent_asin: "父ASIN",
  item_name: "商品名称",
  status: "销售状态",
  listing_date: "来源上架日期",
  observed_available: "可售（已观察）",
  observed_in_transit: "在途（已观察）",
  observed_unsellable: "不可售（已观察）",
  pool_count: "已观察库存池",
  first_observed_at: "最早观察时间（来源时间）",
  last_observed_at: "最晚观察时间（来源时间）",
  source_created_at: "操作时间（来源时间）",
  operation: "操作",
  operation_succeeded: "执行结果",
  source_status: "来源状态"
};
const columns = computed(() =>
  Object.entries(labels).filter(
    ([key]) =>
      !(domain.value === "listing_catalog" && key === "record_date") &&
      !(
        domain.value === "listing_history" &&
        ["record_date", "is_parent"].includes(key)
      ) &&
      data.value?.items.some(row => key in row)
  )
);
const feeLabels = computed(
  () => data.value?.snapshot?.summary.operating_expenses?.component_labels || {}
);
const expenseSummary = computed(
  () => data.value?.snapshot?.summary.operating_expenses
);
const historySummary = computed(
  () => data.value?.snapshot?.summary[domain.value]
);
const selectedPeriod = computed(() =>
  hasPeriod.value && dates.value?.length === 2
    ? { from: dates.value[0], to: dates.value[1] }
    : undefined
);
async function load() {
  const seq = ++sequence;
  loading.value = true;
  error.value = "";
  data.value = undefined;
  try {
    const result = await getStoreDetails(
      props.shopId,
      domain.value,
      page.value,
      selectedPeriod.value,
      appliedKeyword.value
    );
    if (seq === sequence) {
      data.value = result;
      if (
        hasPeriod.value &&
        !dates.value?.length &&
        result.snapshot?.period_from &&
        result.snapshot?.period_to
      )
        dates.value = [result.snapshot.period_from, result.snapshot.period_to];
    }
  } catch (e) {
    if (seq === sequence) error.value = errorText(e);
  } finally {
    if (seq === sequence) loading.value = false;
  }
}
function reloadFirstPage() {
  page.value = 1;
  load();
}
function searchDetails() {
  appliedKeywords.value[domain.value] = keyword.value.trim();
  reloadFirstPage();
}
function cell(value: unknown, key?: string) {
  if (key?.endsWith("_at") && typeof value === "string")
    return value.replace("T", " ");
  if (domain.value === "listing_catalog" && key === "status") {
    const code = String(value ?? "").trim();
    if (code === "1") return "在售";
    if (code === "0") return "停售";
    return code ? "状态未知" : "未提供";
  }
  if (key === "source_status")
    return (
      (
        {
          ACCEPTED: "已接受",
          SUCCESS: "成功",
          FAILED: "失败",
          ERROR: "错误",
          PENDING: "待处理",
          INVALID: "未通过校验"
        } as Record<string, string>
      )[String(value)] || String(value || "未提供")
    );
  if (key === "operation_succeeded")
    return value === true ? "成功" : value === false ? "失败" : "未提供";
  if (key === "operation")
    return (
      (
        {
          SUBMIT: "提交商品",
          PATCH: "修改商品",
          GET: "查询商品",
          DELETE: "删除商品",
          CHECK: "查询状态",
          POLL: "查询状态"
        } as Record<string, string>
      )[String(value)] || String(value || "未提供")
    );
  if (key === "is_parent") {
    const flag = String(value ?? "")
      .trim()
      .toLowerCase();
    return ["true", "1"].includes(flag)
      ? "父体"
      : ["false", "0"].includes(flag)
        ? "非父体"
        : "未提供";
  }
  return value === null || value === undefined || value === ""
    ? "—"
    : String(value);
}
function components(row: Record<string, unknown>) {
  return (row.components || {}) as Record<string, unknown>;
}
watch(
  () => [props.shopId, props.finance, props.initialDomain, domain.value],
  (values, previous) => {
    if (previous && values[0] !== previous[0]) {
      keywordDrafts.value = {};
      appliedKeywords.value = {};
    }
    if (
      previous &&
      values[0] === previous[0] &&
      values[1] === previous[1] &&
      values[3] === previous[3] &&
      props.initialDomain === domain.value
    )
      return;
    if (
      values[2] !== previous?.[2] &&
      props.initialDomain &&
      domain.value !== props.initialDomain
    ) {
      domain.value = props.initialDomain;
      return;
    }
    if (
      !props.finance &&
      ["balance", "operating_expenses"].includes(domain.value)
    ) {
      domain.value = "fba_inventory";
      return;
    }
    emit("domainChange", domain.value);
    page.value = 1;
    load();
  },
  { immediate: true }
);
</script>
<template>
  <SectionCard
    :title="
      mode === 'products'
        ? '商品与库存'
        : domain === 'operating_expenses'
          ? '实际经营费用'
          : domain === 'balance'
            ? '账户余额'
            : '商品链接、库存与财务明细'
    "
    :subtitle="mode === 'products' ? '查看商品链接、当前库存和变动记录。' : undefined"
  >
    <template #extra
      ><SourceRefresh
        v-if="monitored !== false"
        :shop-id="shopId"
        :source="
          hasPeriod
            ? (domain as
                | 'operating_expenses'
                | 'inventory_history'
                | 'listing_history')
            : domain === 'listing_catalog'
              ? 'listing_catalog'
              : 'details'
        "
        :first="selectedPeriod?.from"
        :last="selectedPeriod?.to"
        :caption="
          domain === 'fba_inventory' || domain === 'local_inventory'
            ? '同步库存'
            : domain === 'balance'
              ? '同步余额'
              : undefined
        "
        @completed="load"
    /></template>
    <div class="sl-stack">
      <SegmentedControl
        v-if="mode !== 'finance'"
        v-model="domain"
        :options="choices"
        aria-label="经营明细类别"
      />
      <p v-if="domain === 'local_inventory'" class="sl-muted">
        仅包含当前Listing
        SKU可关联到本店的专属本地库存；公共库存和未建立Listing的SKU不分摊到店铺。
      </p>
      <p v-if="domain === 'listing_catalog'" class="sl-muted">
        展示本站当前未删除的商品链接，包含父体；来源上架日期不等于已核验的首次创建日期。
      </p>
      <p v-if="domain === 'inventory_history'" class="sl-muted">
        按来源日期展示各库存池当天最后一次观察到的数量。未确认整店采集完整，不代表完整日终库存；缺少记录的日期留空。
      </p>
      <p v-if="domain === 'listing_history'" class="sl-muted">
        这里是本系统留存的提交、修改和查询记录。执行成功不等于首次创建成功；来源时间未提供时区，暂不与站点日合并计数。
      </p>
      <form
        v-if="searchFields[domain]"
        class="sl-actions"
        role="search"
        aria-label="搜索当前明细"
        @submit.prevent="searchDetails"
      >
        <el-input
          v-model="keyword"
          class="sl-detail-search"
          :placeholder="searchFields[domain]"
          :aria-label="`按${searchFields[domain]}搜索`"
          :maxlength="120"
          clearable
          @clear="searchDetails"
        />
        <el-button class="studio-ghost" native-type="submit" :loading="loading"
          >搜索</el-button
        >
      </form>
      <p v-if="domain === 'operating_expenses'" class="sl-muted">
        展示来源已记录费用，保留原币和正负号。成本合计与其分项不可再相加；充值和审批金额不计为实际费用。
      </p>
      <div v-if="hasPeriod" class="sl-actions">
        <div class="sl-history-dates">
          <el-date-picker
            v-model="dates"
            type="daterange"
            value-format="YYYY-MM-DD"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            aria-label="历史记录日期范围"
            @change="reloadFirstPage"
          />
        </div>
        <span class="sl-muted">每次可查 1–366 天，更早期间可换日期查看。</span>
      </div>
      <NoticeBar
        v-if="error"
        tone="danger"
        title="明细暂不可用"
        :description="error"
      >
        <template #actions>
          <el-button class="studio-ghost" @click="load">重试</el-button>
        </template>
      </NoticeBar>
      <div v-if="data?.snapshot" class="sl-actions sl-muted">
        <StatusBadge :tone="tone(data.snapshot.quality)">{{
          label(data.snapshot.quality)
        }}</StatusBadge
        ><span>来源：{{ sourceNames[data.snapshot.source] || "业务数据源" }}</span
        ><span v-if="data.snapshot.source_as_of">数据截至 {{ dateText(data.snapshot.source_as_of) }}</span
        ><span v-if="data.snapshot.synced_at"
          >{{ hasPeriod ? "本期间最早成功同步" : "最近同步" }}
          {{ dateText(data.snapshot.synced_at) }}</span
        ><span v-if="data.snapshot.period_from"
          >查询期间 {{ data.snapshot.period_from }} 至
          {{ data.snapshot.period_to }}</span
        >
      </div>
      <p v-if="data?.snapshot?.error_code" class="sl-muted">
        {{ label(data.snapshot.error_code) }}
      </p>
      <NoticeBar
        v-if="hasPeriod && historySummary?.missing_days?.length"
        title="所选期间部分日期暂无有效同步记录"
        :description="`${historySummary.missing_days.length} 天暂无有效的同步记录。可在上方同步所选期间，已有数据会保留。`"
      />
      <details v-if="hasPeriod && historySummary?.coverage_periods?.length">
        <summary>查看各段记录的同步时间</summary>
        <p
          v-for="part in historySummary.coverage_periods"
          :key="part.from"
          class="sl-muted"
        >
          {{ part.from }} 至 {{ part.to }} ·
          {{
            part.status === "OBSERVED"
              ? "已读取来源记录，覆盖范围未知"
              : part.status === "ERROR"
                ? "最近读取失败，保留上次记录"
                : "来源暂无记录，未按零处理"
          }}
          · 上次取得记录 {{ dateText(part.synced_at) }}
        </p>
      </details>
      <InventoryHistoryChart
        v-if="domain === 'inventory_history' && data?.trend?.length"
        :points="data.trend"
      />
      <div v-loading="loading" class="sl-table-region" :inert="loading">
        <table
          v-if="data?.items.length || (domain === 'operating_expenses' && expenseSummary?.amounts?.length)"
          class="sl-data-table"
        >
          <thead>
            <tr>
              <th v-for="[key, title] in columns" :key="key">{{ title }}</th>
              <th v-if="domain === 'listing_catalog'">商品页面</th>
              <th
                v-for="(title, key) in domain === 'operating_expenses'
                  ? feeLabels
                  : {}"
                :key="key"
              >
                {{ title }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in data?.items || []" :key="String(row.id)">
              <td v-for="[key] in columns" :key="key">
                {{ cell(row[key], key) }}
              </td>
              <td v-if="domain === 'listing_catalog'">
                <a
                  v-if="row.product_url"
                  :href="String(row.product_url)"
                  target="_blank"
                  rel="noopener noreferrer"
                  >查看商品</a
                >
                <span v-else>—</span>
              </td>
              <td
                v-for="(_, key) in domain === 'operating_expenses'
                  ? feeLabels
                  : {}"
                :key="key"
                class="number"
              >
                {{ cell(components(row)[key]) }}
              </td>
            </tr>
          </tbody>
          <tfoot
            v-if="
              domain === 'operating_expenses' && expenseSummary?.amounts?.length
            "
          >
            <tr
              v-for="amount in expenseSummary.amounts"
              :key="amount.currency || 'unknown'"
            >
              <td :colspan="columns.length">
                所选期间已记录合计（全部页）·
                {{ amount.currency || "币种未提供" }}
              </td>
              <td v-for="(_, key) in feeLabels" :key="key" class="number">
                {{ cell(amount.components[key]) }}
              </td>
            </tr>
          </tfoot>
        </table>
        <p v-if="loading" class="sl-empty" role="status">正在读取明细…</p>
        <p v-else-if="!error && !data?.items.length" class="sl-empty">
          暂无数据
        </p>
      </div>
      <el-pagination
        v-if="data && data.total > 30"
        v-model:current-page="page"
        :page-size="30"
        :total="data.total"
        layout="prev, pager, next"
        :disabled="loading"
        @current-change="load"
      />
    </div>
  </SectionCard>
</template>
<style scoped>
.sl-detail-search {
  flex: 1 1 14rem;
  min-width: 0;
  max-width: 24rem;
}
.sl-history-dates {
  width: min(380px, 100%);
  min-width: 0;
  flex: 0 1 380px;
}
.sl-history-dates :deep(.el-date-editor) {
  width: 100%;
}
</style>

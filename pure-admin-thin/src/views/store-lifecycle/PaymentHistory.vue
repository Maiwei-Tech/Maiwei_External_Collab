<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import {
  getPaymentHistory,
  getPaymentHistoryDetail,
  getTopupHistory,
  getTopupHistoryDetail,
  refreshApprovalLink,
  type PaymentHistoryList,
  type PaymentHistoryItem,
  type PaymentHistoryRow,
  type Shop
} from "@/api/store-lifecycle";
import PaymentApprovals from "./PaymentApprovals.vue";
import StorePicker from "./StorePicker.vue";
import { approvalStatusLabel, dateShift, dateText, errorText, tone } from "./shared";

const props = defineProps<{
  shopId?: string;
  shop?: Shop;
  refreshKey?: number;
  kind?: "payment" | "topup";
  filterShop?: string;
}>();
const emit = defineEmits<{
  openExpense: [id: string];
  shopChange: [id: string];
}>();
const isTopup = computed(() => props.kind === "topup");
const recordName = computed(() =>
  isTopup.value ? "信用卡额度申请" : "付款申请"
);
const title = computed(() =>
  isTopup.value ? "信用卡充值历史" : "付款历史"
);
const selectedShop = ref(props.shopId || props.filterShop || "");
const dates = ref(defaultHistoryDates());
const status = ref("");
const keyword = ref("");
const appliedFilters = ref(readFilters());
const page = ref(1);
const data = ref<PaymentHistoryList>();
const ownHistory = computed(() => data.value?.scope === "own_verified");
const scopeText = computed(() => {
  if (data.value?.scope === "own_or_managed_history")
    return "本人申请及负责店铺的旧付款";
  return ownHistory.value ? "本人申请" : "获授权店铺";
});
const lastRead = computed(() =>
  Math.max(0, ...(data.value?.sync_state || []).map(flow => flow.last_success_ms || 0))
);
const delayedSync = computed(() =>
  (data.value?.sync_state || []).filter(
    item => item.error_code || item.retry_count || item.pending_count
  )
);
const loading = ref(false);
const error = ref("");
const selected = ref<PaymentHistoryItem>();
const rows = ref<PaymentHistoryRow[]>([]);
const detailBusy = ref(false);
const detailError = ref("");
const refreshing = ref("");
let request = 0;
let detailRequest = 0;
const states = [
  "APPROVED",
  "PENDING",
  "REJECTED",
  "CANCELED",
  "DELETED",
  "UNKNOWN"
];
function defaultHistoryDates(): string[] {
  const today = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit"
  }).format();
  return [dateShift(today, -13), today];
}
function timeText(value: number | null) {
  return value === null
    ? "发起时间未记录"
    : dateText(new Date(value).toISOString());
}
function amountText(value: string | null) {
  if (value === null) return "—";
  const [whole, fraction = ""] = value.split(".");
  return `${whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",")}.${fraction.replace(/0+$/, "").padEnd(2, "0")}`;
}
function flowName(code: string) {
  if (isTopup.value) return "信用卡额度申请";
  return code === "00000000-0000-4000-8000-16acb6f3af53"
    ? "付款申请（运营专用）"
    : code === "00000000-0000-4000-8000-d6904a3f8a16"
      ? "付款申请（旧流程）"
      : "付款申请";
}
function sourceName(value: string) {
  return value === "飞书历史付款申请"
    ? "付款申请（旧流程）"
    : value === "飞书历史付款申请-运营专用"
      ? "付款申请（运营专用）"
      : value;
}
function readFilters() {
  return {
    first: dates.value?.[0],
    last: dates.value?.[1],
    status: status.value || undefined,
    q: keyword.value.trim()
  };
}
async function load(reset = false) {
  if (reset) page.value = 1;
  const sequence = ++request;
  loading.value = true;
  error.value = "";
  const filters = appliedFilters.value;
  try {
    const result = await (isTopup.value ? getTopupHistory : getPaymentHistory)({
      shop: selectedShop.value || undefined,
      ...filters,
      page: page.value,
      size: 20
    });
    if (sequence === request) {
      data.value = result;
    }
  } catch (e) {
    if (sequence === request) {
      data.value = undefined;
      error.value = errorText(e);
    }
  } finally {
    if (sequence === request) loading.value = false;
  }
}
function applyFilters() {
  appliedFilters.value = readFilters();
  load(true);
}
function clearFilters() {
  dates.value = [];
  status.value = "";
  keyword.value = "";
  applyFilters();
}
async function show(item: PaymentHistoryItem) {
  const sequence = ++detailRequest;
  selected.value = item;
  rows.value = [];
  detailError.value = "";
  detailBusy.value = true;
  try {
    const result = await (
      isTopup.value ? getTopupHistoryDetail : getPaymentHistoryDetail
    )(item.instance_code, selectedShop.value || undefined);
    if (sequence === detailRequest) rows.value = result.rows;
  } catch (e) {
    if (sequence === detailRequest) detailError.value = errorText(e);
  } finally {
    if (sequence === detailRequest) detailBusy.value = false;
  }
}
function close() {
  ++detailRequest;
  selected.value = undefined;
  rows.value = [];
}
async function refreshStatus(line: PaymentHistoryRow) {
  if (!line.can_refresh || !line.shop_id || !line.link_id || refreshing.value)
    return;
  refreshing.value = line.link_id;
  const item = selected.value;
  const sequence = detailRequest;
  try {
    await refreshApprovalLink(line.shop_id, line.link_id);
    await load();
    if (item && sequence === detailRequest) await show(item);
  } catch (e) {
    if (sequence === detailRequest) detailError.value = errorText(e);
  } finally {
    refreshing.value = "";
  }
}
watch(
  () => props.shopId,
  () => {
    close();
    if (selectedShop.value !== (props.shopId || props.filterShop || "")) {
      selectedShop.value = props.shopId || props.filterShop || "";
    } else {
      load(true);
    }
  },
  { immediate: true }
);
watch(
  () => props.refreshKey,
  () => load(true)
);
watch(
  () => props.shop?.capabilities.finance,
  () => {
    close();
    data.value = undefined;
    load(true);
  }
);
watch(
  () => props.kind,
  () => {
    close();
    data.value = undefined;
    dates.value = defaultHistoryDates();
    status.value = "";
    keyword.value = "";
    applyFilters();
  }
);
watch(
  () => props.filterShop,
  value => {
    if (!props.shopId && selectedShop.value !== (value || ""))
      selectedShop.value = value || "";
  }
);
watch(selectedShop, () => {
  emit("shopChange", selectedShop.value);
  close();
  load(true);
});
onBeforeUnmount(() => {
  ++request;
  ++detailRequest;
});
</script>
<template>
  <SectionCard
    :title="title"
    :subtitle="
      isTopup
        ? '查看历次申请的新增月度额度和审批进度。'
        : '查看历次付款申请金额和审批进度。'
    "
    flush
  >
    <template #extra>
      <slot name="actions" />
      <PaymentApprovals
        v-if="
          !isTopup && shop?.capabilities?.finance && shop.capabilities.manage
        "
        :shop="shop"
        actions-only
        @changed="load(true)"
      />
    </template>
    <div class="sl-toolbar">
      <StorePicker v-if="!shopId" v-model="selectedShop" />
      <div class="sl-payment-history-dates">
        <el-date-picker
          v-model="dates"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="开始日期（可选）"
          end-placeholder="结束日期（可选）"
          :aria-label="`${title}日期范围`"
          clearable
        />
      </div>
      <el-select
        v-model="status"
        clearable
        placeholder="全部审批状态"
        :aria-label="`${recordName}审批状态`"
      >
        <el-option
          v-for="state in states"
          :key="state"
          :value="state"
          :label="approvalStatusLabel(state)"
        />
      </el-select>
      <el-input
        v-model="keyword"
        clearable
        placeholder="店铺 / 审批编号 / 用途"
        :aria-label="`搜索${title}`"
        @keyup.enter="applyFilters"
      />
      <el-button class="studio-ghost" :disabled="loading" @click="applyFilters"
        >查询</el-button
      >
      <el-button
        class="studio-ghost"
        :disabled="loading"
        @click="clearFilters"
        >清空筛选</el-button
      >
    </div>
    <NoticeBar
      v-if="error"
      :title="`${title}读取失败`"
      :description="error"
      tone="danger"
    >
      <template #actions
        ><el-button class="studio-ghost" @click="load()"
          >重试</el-button
        ></template
      >
    </NoticeBar>
    <div v-if="data" class="sl-payment-history-meta sl-muted">
      <span>查看范围：{{ scopeText }}</span>
      <span v-if="!data.history_ready && data.items.length">当前显示门户已关联记录</span>
      <span v-if="lastRead">飞书最近读取 {{ timeText(lastRead) }}</span>
      <details v-if="data.coverage?.length">
        <summary>飞书历史归档</summary>
        <p v-for="part in data.coverage" :key="part.approval_code">
          {{ flowName(part.approval_code) }} · 归档截至 {{ timeText(part.cutoff_ms) }}
        </p>
        <p>{{ data.coverage_note }}</p>
      </details>
    </div>
    <NoticeBar
      v-for="sync in delayedSync"
      :key="sync.approval_code"
      :title="`${flowName(sync.approval_code)}更新尚未完成`"
      :tone="sync.error_code || sync.retry_count ? 'warning' : 'info'"
      :description="`${sync.error_code || sync.retry_count ? '部分审批读取失败，后台会重试。' : '后台正在补齐新发现的审批。'}当前保留上次成功记录，审批进度可能有延迟。${sync.last_success_ms ? `最近成功读取：${timeText(sync.last_success_ms)}` : '暂未取得增量更新结果。'}`"
    />
    <div v-loading="loading" :inert="loading">
      <details v-if="data?.totals.length" class="sl-list-row">
        <summary>查看申请金额汇总（按币种、状态分别统计）</summary>
        <p v-for="(total, index) in data.totals" :key="index">
          {{ approvalStatusLabel(total.status)
          }}{{
            total.reverted === true
              ? " · 已撤销"
              : total.reverted === null
                ? " · 撤销状态未提供"
                : ""
          }}
          · {{ total.row_count }} 条明细 · {{ amountText(total.amount) }}
          {{ total.currency || "币种待核" }}
        </p>
      </details>
      <div v-if="data?.items.length" class="sl-table-region">
        <table class="sl-data-table">
          <thead>
            <tr>
              <th scope="col">审批单</th>
              <th scope="col">店铺与用途</th>
              <th scope="col" class="number">{{ isTopup ? "申请额度" : "申请金额" }}</th>
              <th scope="col">审批状态</th>
              <th scope="col">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in data.items" :key="item.instance_code">
              <td>
                <strong>{{ item.serial || recordName }}</strong>
                <div class="sl-muted">{{ timeText(item.started_ms) }}</div>
                <div class="sl-muted">{{ sourceName(item.source) }}</div>
              </td>
              <td>
                <div v-if="item.rows[0]">
                  {{ item.rows[0].shop_name }}<template v-if="!isTopup && item.rows[0].group_name"> · {{ item.rows[0].group_name }}</template> · {{ item.rows[0].purpose }}
                </div>
                <div v-if="item.rows.length > 1" class="sl-muted">另有 {{ item.rows.length - 1 }} 条明细</div>
              </td>
              <td class="number">
                <div v-if="item.rows[0]">
                  {{ amountText(item.rows[0].amount) }} {{ item.rows[0].currency || "" }}
                  <span v-if="item.rows.length > 1" class="sl-muted"> · 首条明细</span>
                  <span v-if="!item.rows[0].included" class="sl-muted"> · 未计入汇总</span>
                </div>
              </td>
              <td>
                <StatusBadge :tone="tone(item.status)">{{ approvalStatusLabel(item.status) }}</StatusBadge>
                <div v-if="item.reverted === true" class="sl-muted">已撤销</div>
              </td>
              <td><button class="sl-row-action" @click="show(item)">查看明细</button></td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else-if="loading" class="sl-empty" role="status">正在读取{{ title }}…</p>
      <EmptyState
        v-else-if="!error && data"
        size="compact"
        :title="data.history_ready ? '暂无数据' : '历史资料暂不可用'"
      />
      <el-pagination
        v-if="data && data.total > 20"
        v-model:current-page="page"
        :total="data.total"
        :page-size="20"
        layout="prev, pager, next, total"
        @current-change="load()"
      />
    </div>
  </SectionCard>
  <el-drawer
    :model-value="!!selected"
    :title="`${recordName}明细`"
    class="studio-drawer"
    size="min(720px, calc(100vw - 24px))"
    append-to-body
    @close="close"
  >
    <div class="store-lifecycle sl-stack">
      <p v-if="detailBusy" role="status">
        正在读取本次授权范围的{{ recordName }}明细…
      </p>
      <NoticeBar
        v-else-if="detailError"
        title="明细读取失败"
        :description="detailError"
        tone="warning"
      />
      <article
        v-for="(line, index) in rows"
        :key="`${line.shop_id}-${line.row_number}`"
        class="sl-list-row"
      >
        <strong
          >{{ line.shop_name
          }}<template v-if="!isTopup">
            · {{ line.group_name || "小组未记录" }}</template
          ></strong
        >
        <p>{{ line.purpose }}</p>
        <p>
          {{ isTopup ? "申请新增月度额度" : "申请金额" }}
          {{ amountText(line.amount) }}
          {{ line.currency || "币种待核" }}
        </p>
        <p>
          {{ approvalStatusLabel(line.status) }} ·
          {{
            line.reverted === true
              ? "已撤销"
              : line.reverted === false
                ? "未撤销"
                : "撤销状态未提供"
          }}
        </p>
        <p class="sl-muted">
          发起 {{ timeText(line.started_ms) }} · 同步
          {{ dateText(line.synced_at) }}
        </p>
        <p v-if="!line.included" class="sl-muted">
          {{ line.exclusion_reason }}
        </p>
        <p v-if="line.sync_warning" class="sl-muted">{{ line.sync_warning }}</p>
        <el-button
          v-if="isTopup && line.expense_id"
          class="studio-ghost"
          @click="
            emit('openExpense', line.expense_id);
            close();
          "
          >查看门户申请办理</el-button
        >
        <el-button
          v-if="
            line.can_refresh &&
            line.shop_id &&
            line.link_id &&
            !rows.slice(0, index).some(row => row.link_id === line.link_id)
          "
          class="studio-ghost"
          :loading="refreshing === line.link_id"
          :disabled="!!refreshing"
          @click="refreshStatus(line)"
          >同步审批状态</el-button
        >
      </article>
    </div>
  </el-drawer>
</template>
<style scoped>
.sl-payment-history-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: start;
  gap: 8px 16px;
  padding: 0 16px 12px;
}
.sl-payment-history-meta summary {
  cursor: pointer;
}
.sl-payment-history-dates {
  flex: 0 1 340px;
  width: min(340px, 100%);
  min-width: 0;
  max-width: 100%;
}
.sl-payment-history-dates :deep(.el-date-editor) {
  width: 100%;
}
@media (max-width: 760px) {
  .sl-payment-history-dates {
    flex-basis: 100%;
    width: 100%;
  }
}
</style>

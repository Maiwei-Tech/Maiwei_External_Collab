<script setup lang="ts">
import { computed, onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import { useUserStoreHook } from "@/store/modules/user";
import {
  fetchShippingPlanRecords,
  fetchShippingPlanRecord,
  downloadShippingPlanRecord,
  type ShippingPlanRecord,
  type ShippingPlanRecordDetail
} from "@/api/restock-shipping";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";

const props = defineProps<{ active: boolean; disabled?: boolean }>();
const user = useUserStoreHook();
const visible = ref(false);
const rows = ref<ShippingPlanRecord[]>([]);
const detail = ref<ShippingPlanRecordDetail | null>(null);
const expandedId = ref<number | null>(null);
const page = ref(1),
  total = ref(0);
const scope = ref<"mine" | "all">("mine");
const loading = ref(false),
  actionBusy = ref(false);
const error = ref(""),
  detailError = ref(""),
  unavailable = ref("");
const busy = computed(() => loading.value || actionBusy.value);
let generation = 0;
let controller: AbortController | undefined;
const label = (status: ShippingPlanRecord["status"]) =>
  ({
    processing: "制作中 / 未完成",
    prepared: "已预览未生成",
    failed: "制作失败",
    completed: "文件已生成"
  })[status] || status;
const tone = (status: ShippingPlanRecord["status"]) =>
  status === "completed"
    ? "success"
    : status === "failed"
      ? "danger"
      : status === "processing"
        ? "warning"
        : "neutral";
const listText = (values: string[]) =>
  values.filter(Boolean).join("、") || "未记录";
async function failure(cause: unknown) {
  let data = (cause as { response?: { data?: unknown } })?.response?.data;
  if (data instanceof Blob) {
    try {
      data = JSON.parse(await data.text());
    } catch {
      data = null;
    }
  }
  const message = (data as { detail?: unknown })?.detail;
  return typeof message === "string"
    ? message
    : cause instanceof Error
      ? cause.message
      : "记录读取失败，请重试。";
}
function cancel() {
  generation++;
  controller?.abort();
  controller = undefined;
  loading.value = false;
  actionBusy.value = false;
}
function reset() {
  cancel();
  rows.value = [];
  detail.value = null;
  expandedId.value = null;
  total.value = 0;
  page.value = 1;
  scope.value = "mine";
  error.value = "";
  detailError.value = "";
  unavailable.value = "";
}
function close() {
  visible.value = false;
  reset();
}
function start() {
  const version = generation,
    account = user.username;
  controller = new AbortController();
  return {
    signal: controller.signal,
    active: () =>
      visible.value &&
      props.active &&
      version === generation &&
      account === user.username
  };
}
async function load() {
  if (!visible.value || !props.active || busy.value) return;
  const request = start();
  loading.value = true;
  error.value = "";
  unavailable.value = "";
  rows.value = [];
  detail.value = null;
  expandedId.value = null;
  detailError.value = "";
  try {
    const result = await fetchShippingPlanRecords(page.value, request.signal);
    if (!request.active()) return;
    rows.value = result.items;
    total.value = result.total;
    scope.value = result.scope;
    if (!result.ready)
      unavailable.value =
        result.message || "制作记录暂不可用，请联系管理员升级后重试。";
  } catch (cause) {
    const message = await failure(cause);
    if (request.active()) error.value = message;
  } finally {
    if (request.active()) loading.value = false;
  }
}
function open() {
  if (!props.active || props.disabled || visible.value) return;
  reset();
  visible.value = true;
  void load();
}
function changePage(value: number) {
  if (busy.value) return;
  page.value = value;
  void load();
}
async function expand(row: ShippingPlanRecord) {
  if (!visible.value || !props.active || busy.value) return;
  detail.value = null;
  detailError.value = "";
  if (expandedId.value === row.id) {
    expandedId.value = null;
    return;
  }
  expandedId.value = row.id;
  const request = start();
  actionBusy.value = true;
  try {
    const result = await fetchShippingPlanRecord(row.id, request.signal);
    if (request.active()) detail.value = result;
  } catch (cause) {
    const message = await failure(cause);
    if (request.active()) detailError.value = message;
  } finally {
    if (request.active()) actionBusy.value = false;
  }
}
async function download(row: ShippingPlanRecord) {
  if (!visible.value || !props.active || busy.value || !row.can_download)
    return;
  const request = start();
  actionBusy.value = true;
  error.value = "";
  try {
    const { blob, filename } = await downloadShippingPlanRecord(
      row.id,
      request.signal
    );
    if (!request.active()) return;
    const url = URL.createObjectURL(blob),
      link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (cause) {
    const message = await failure(cause);
    if (request.active()) error.value = message;
  } finally {
    if (request.active()) actionBusy.value = false;
  }
}
watch(visible, value => {
  if (!value) reset();
});
watch(
  () => props.active,
  active => {
    if (!active) close();
  },
  { flush: "sync" }
);
watch(() => [user.username, user.roles] as const, close, {
  deep: true,
  flush: "sync"
});
onBeforeUnmount(close);
onDeactivated(close);
</script>

<template>
  <el-button class="studio-ghost" :disabled="disabled" @click="open"
    >制作记录</el-button
  >
  <el-drawer
    v-model="visible"
    title="发货计划制作记录"
    class="studio-drawer"
    append-to-body
    size="min(1120px, calc(100vw - 24px))"
  >
    <section
      class="shipping-records"
      :aria-label="
        scope === 'all' ? '全部发货计划制作记录' : '我的发货计划制作记录'
      "
    >
      <div class="record-tools">
        <span
          >{{ scope === "all" ? "全部制作记录" : "我的制作记录" }} ·
          {{ total }} 笔</span
        >
        <el-button
          class="studio-ghost"
          :disabled="busy"
          :loading="loading"
          @click="load"
          >刷新记录</el-button
        >
      </div>
      <NoticeBar
        tone="info"
        title="记录预览与草稿文件，不代表正式发货"
        description="再次下载保留当次制作内容；执行前仍需重新核对库存与已有计划。"
      />
      <NoticeBar v-if="unavailable" :title="unavailable" />
      <p v-if="error" class="record-error" role="alert">{{ error }}</p>
      <p v-if="loading" role="status">正在读取制作记录…</p>
      <SectionCard flush aria-label="制作记录列表" :aria-busy="loading">
        <div v-for="row in rows" :key="row.id" class="record-row">
          <div class="record-heading">
            <button
              type="button"
              class="record-summary"
              :disabled="busy"
              :aria-expanded="expandedId === row.id"
              :aria-controls="`shipping-record-${row.id}`"
              @click="expand(row)"
            >
              <span class="record-identity"
                ><b>{{ row.created_at }}</b
                ><span
                  >{{ row.creator_name || "制作人未记录" }} ·
                  {{ row.source === "direct" ? "店铺直出" : "产品经营" }}</span
                ></span
              >
              <span
                ><b
                  >{{ row.sku_count }} 个 SKU · {{ row.quantity }} 件 ·
                  {{ row.ticket_count }} 票</b
                ><span
                  >{{ listText(row.shops) }} ·
                  {{ listText(row.channels) }}</span
                ><span>{{ listText(row.warehouses) }}</span></span
              >
              <span class="record-state"
                ><StatusBadge :tone="tone(row.status)">{{
                  label(row.status)
                }}</StatusBadge
                ><span>{{
                  expandedId === row.id ? "收起明细" : "展开明细"
                }}</span></span
              >
            </button>
            <el-button
              v-if="row.can_download"
              class="studio-ghost"
              :disabled="busy"
              :aria-label="`再次下载制作记录 ${row.id}`"
              @click="download(row)"
              >再次下载</el-button
            >
          </div>
          <div
            v-if="expandedId === row.id"
            :id="`shipping-record-${row.id}`"
            class="record-detail"
          >
            <p v-if="actionBusy && !detail" role="status">正在读取制作明细…</p>
            <p v-if="detailError" class="record-error" role="alert">
              {{ detailError }} 请收起后重试。
            </p>
            <template v-if="detail">
              <NoticeBar
                v-if="detail.preview_only"
                title="库存待核草稿"
                description="本次按手填数量制作，库存尚未满足；执行前核对实物和已有计划。"
              />
              <p>
                记录 {{ detail.id }} · 计划日期
                {{ detail.plan_date || "未记录" }} · 运营
                {{ detail.operator || "未记录" }}
              </p>
              <p>
                仓库：{{ listText(detail.warehouses) }} ·
                {{ detail.ticket_count }} 票
              </p>
              <p v-if="detail.error_message" class="record-error">
                {{ detail.error_message }}
              </p>
              <p
                v-if="
                  detail.requested_skus?.length &&
                  !detail.items.some(item => item.sku)
                "
                class="record-warning"
              >
                请求 SKU（未核对）：{{ listText(detail.requested_skus) }}
              </p>
              <p v-if="detail.filename">草稿文件：{{ detail.filename }}</p>
              <el-table
                :data="detail.items"
                class="studio-table"
                max-height="360"
              >
                <el-table-column prop="sku" label="SKU" min-width="150" />
                <el-table-column prop="product_name" label="原商品中文名" min-width="180" />
                <el-table-column label="改前合并品名" min-width="180">
                  <template #default="{ row: item }">{{ item.product_group_previous || "未记录" }}</template>
                </el-table-column>
                <el-table-column label="本次合并品名" min-width="180"
                  ><template #default="{ row: item }">{{
                    item.product_group || item.product_name || "未记录"
                  }}</template></el-table-column
                >
                <el-table-column
                  prop="quantity"
                  label="件数"
                  width="90"
                  align="right"
                />
                <el-table-column prop="shop" label="店铺" min-width="110" />
                <el-table-column
                  prop="warehouse"
                  label="仓库"
                  min-width="140"
                />
                <el-table-column
                  prop="channel"
                  label="运输方式"
                  min-width="100"
                />
              </el-table>
              <details
                v-for="ticket in detail.tickets"
                :key="ticket.ticket"
                class="record-ticket"
              >
                <summary>
                  {{ ticket.ticket }} · {{ ticket.shop }} ·
                  {{ ticket.warehouse }} · {{ ticket.channel }} ·
                  {{ ticket.quantity }} 件
                </summary>
                <p>
                  {{ ticket.sku_count }} 个 SKU ·
                  {{ ticket.group_count }} 个品名：{{ listText(ticket.groups) }}
                </p>
                <p
                  v-if="ticket.dispatch_note"
                  :class="{ 'record-warning': ticket.dispatch_ready === false }"
                >
                  {{ ticket.dispatch_note }}
                </p>
                <el-table
                  :data="ticket.items"
                  class="studio-table"
                  max-height="300"
                >
                  <el-table-column prop="sku" label="SKU" min-width="150" />
                  <el-table-column
                    prop="product_group"
                    label="分票品名"
                    min-width="180"
                  />
                  <el-table-column
                    prop="quantity"
                    label="件数"
                    width="90"
                    align="right"
                  />
                </el-table>
              </details>
              <p v-if="!detail.tickets.length" class="record-note">
                尚未取得分票结果。
              </p>
              <p v-if="detail.status === 'prepared'" class="record-note">
                已完成预览，尚未生成可下载文件。
              </p>
              <p v-if="detail.status === 'processing'" class="record-warning">
                本次制作尚未完成；请刷新记录核对结果。
              </p>
            </template>
          </div>
        </div>
        <EmptyState
          v-if="!loading && !rows.length"
          :title="
            error
              ? '制作记录读取失败'
              : unavailable
                ? '制作记录暂不可用'
                : '还没有制作记录'
          "
          :description="
            error
              ? '请点击刷新记录重试。'
              : unavailable
                ? '恢复后可在此查看记录。'
                : '预览分票后会自动记录本次制作。'
          "
          size="compact"
        />
      </SectionCard>
      <el-pagination
        v-if="total > 20"
        :current-page="page"
        :total="total"
        :page-size="20"
        :disabled="busy"
        layout="prev, pager, next"
        @current-change="changePage"
      />
    </section>
  </el-drawer>
</template>

<style scoped lang="scss">
.shipping-records {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
  font-size: var(--text-base);
  color: var(--ink-body);
}

.record-tools,
.record-heading {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.record-row + .record-row {
  border-top: 1px solid var(--line);
}

.record-heading {
  padding-right: 16px;
}

.record-summary {
  display: grid;
  flex: 1;
  grid-template-columns: minmax(180px, 1fr) minmax(180px, 1fr) auto;
  gap: 12px;
  min-width: 0;
  padding: 16px;
  font: inherit;
  color: var(--ink-body);
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
}

.record-summary:hover,
.record-summary[aria-expanded="true"] {
  background: var(--surface-sunken);
}

.record-summary:disabled {
  cursor: wait;
}

.record-summary > span {
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: flex-start;
  overflow-wrap: anywhere;
}

.record-summary b {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--ink-strong);
}

.record-summary > span > span:not(.portal-status) {
  font-size: var(--text-reading);
}

.record-detail {
  padding: 16px;
  overflow-wrap: anywhere;
  background: var(--surface-sunken);
  border-top: 1px solid var(--line);
}

.record-detail p {
  margin: 0 0 12px;
}

.record-ticket {
  padding-top: 12px;
  margin-top: 12px;
  border-top: 1px solid var(--line);
}

.record-ticket summary {
  font-weight: 600;
  cursor: pointer;
}

.record-ticket p {
  margin-top: 12px;
}

.record-note {
  color: var(--ink-muted);
}

.record-warning {
  color: var(--warning-ink);
}

.record-error {
  margin: 0;
  color: var(--danger-ink);
}

.shipping-records :deep(.el-table) {
  font-size: var(--text-reading);
}

@media (width <= 720px) {
  .record-heading {
    flex-wrap: wrap;
    padding: 0 12px 12px;
  }

  .record-summary {
    flex-basis: 100%;
    grid-template-columns: 1fr;
    padding: 12px 0;
  }

  .record-summary .record-state {
    flex-flow: row wrap;
    align-items: center;
  }

  .record-detail {
    padding: 12px;
  }
}
</style>

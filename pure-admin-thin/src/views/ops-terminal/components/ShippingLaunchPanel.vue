<script setup lang="ts">
import { localProductImage } from "@/utils/imageDisplay";
import { prefetchPublicImages } from "@/utils/publicImageCache";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  fetchShippingLaunchProgress,
  type ShippingLaunchPayload,
  type ShippingLaunchStatus
} from "@/api/ops-terminal";

const props = defineProps<{
  shop: string;
  operator: string;
  team: string;
  search: string;
}>();

const payload = ref<ShippingLaunchPayload | null>(null);
const loading = ref(false);
const loadError = ref("");
const drawerOpen = ref(false);
const status = ref<ShippingLaunchStatus>("all");
const page = ref(1);
let controller: AbortController | null = null;
let sequence = 0;

const statusOptions: Array<{ key: ShippingLaunchStatus; label: string }> = [
  { key: "all", label: "全部" },
  { key: "pending", label: "待开售" },
  { key: "launched", label: "已开售" },
  { key: "unresolved", label: "待关联" }
];

const summaryItems = computed(() => [
  { label: "已发货产品", value: payload.value?.summary.shipmentProducts },
  { label: "已开售", value: payload.value?.summary.launchedProducts },
  { label: "待开售", value: payload.value?.summary.pendingLaunchProducts },
  { label: "待关联", value: payload.value?.summary.unresolvedProducts }
]);

function unwrap<T>(response: any): T {
  return (response?.data ?? response) as T;
}

function formatNumber(value: number | undefined) {
  return value == null ? "—" : Number(value).toLocaleString("zh-CN");
}

function formatDate(value: string | null) {
  if (!value) return "—";
  return value.replace("T", " ").slice(0, 16);
}

function statusLabel(value: ShippingLaunchStatus) {
  return statusOptions.find(item => item.key === value)?.label || value;
}

async function load(options: { quiet?: boolean } = {}) {
  const current = ++sequence;
  controller?.abort();
  controller = new AbortController();
  payload.value = null;
  loadError.value = "";
  loading.value = true;
  try {
    const response = await fetchShippingLaunchProgress(
      {
        shop: props.shop,
        operator: props.operator,
        team: props.team,
        search: props.search || undefined,
        status: status.value,
        page: page.value,
        size: 25
      },
      controller.signal
    );
    if (current !== sequence) return;
    const incoming = unwrap<ShippingLaunchPayload>(response);
    await prefetchPublicImages(incoming.items.map(item => item.imageUrl), controller.signal);
    if (current !== sequence || controller.signal.aborted) return;
    payload.value = incoming;
    loadError.value = "";
  } catch (error: any) {
    if (current !== sequence || error?.name === "AbortError") return;
    loadError.value = error?.response?.data?.detail || "发货与开售数据加载失败";
    if (!options.quiet) ElMessage.error(loadError.value);
  } finally {
    if (current === sequence) loading.value = false;
  }
}

function openDrawer() {
  drawerOpen.value = true;
  if (!payload.value && !loading.value) void load();
}

function chooseStatus(value: ShippingLaunchStatus) {
  if (status.value === value && page.value === 1) return;
  status.value = value;
  page.value = 1;
  void load();
}

function changePage(value: number) {
  page.value = value;
  void load();
}

function refresh() {
  void load();
}

defineExpose({ refresh });

watch(
  () => [props.shop, props.operator, props.team, props.search],
  () => {
    page.value = 1;
    status.value = "all";
    void load({ quiet: true });
  },
  { immediate: true }
);

onBeforeUnmount(() => {
  sequence++;
  controller?.abort();
});
</script>

<template>
  <section class="shipping-launch" aria-label="发货与开售进度">
    <div class="shipping-launch__heading">
      <div>
        <strong>发货与开售</strong>
        <span>发货以流程结束时间为准；开售以精确 Offer 首次 FBA 可售为准</span>
        <span v-if="loadError" class="shipping-launch__error" role="status">
          {{ loadError }}
        </span>
      </div>
      <el-button class="studio-ghost" :loading="loading" @click="openDrawer">
        查看明细
      </el-button>
    </div>
    <dl class="shipping-launch__metrics" :aria-busy="loading">
      <div v-for="item in summaryItems" :key="item.label">
        <dt>{{ item.label }}</dt>
        <dd>{{ formatNumber(item.value) }}</dd>
      </div>
    </dl>
  </section>

  <el-drawer
    v-model="drawerOpen"
    append-to-body
    title="发货与开售明细"
    size="min(920px, 94vw)"
  >
    <div class="shipping-launch-drawer">
      <p class="shipping-launch-drawer__note">
        “已发货”以发货流程结束时间为准，未结束的流程不计入；“已开售”必须出现该店铺、ASIN、Seller
        SKU 的 FBA 可售记录。
      </p>
      <div class="shipping-launch-drawer__filters">
        <button
          v-for="item in statusOptions"
          :key="item.key"
          type="button"
          :class="{ active: status === item.key }"
          @click="chooseStatus(item.key)"
        >
          {{ item.label }}
        </button>
      </div>
      <el-table
        v-loading="loading"
        :data="payload?.items || []"
        :row-key="row => `${row.sid}:${row.localSku}`"
        :empty-text="
          loadError || (loading ? '加载中…' : '当前范围暂无已发货产品')
        "
      >
        <el-table-column label="产品" min-width="250">
          <template #default="{ row }">
            <div class="shipping-product">
              <img v-if="row.imageUrl" :src="localProductImage(row.imageUrl, true)" alt="" />
              <div>
                <strong>{{ row.localSku }}</strong>
                <span>{{ row.name || row.asin || row.identityNote }}</span>
                <small>{{ row.displayShop || row.shop }} · {{ row.operator }}</small>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="发货记录" min-width="190">
          <template #default="{ row }">
            <strong>{{ formatNumber(row.shippedQty) }} 件</strong>
            <div>{{ row.shipmentCount }} 单已结束</div>
            <small>最近发货 {{ formatDate(row.latestShipDate) }}</small>
          </template>
        </el-table-column>
        <el-table-column label="开售状态" min-width="180">
          <template #default="{ row }">
            <el-tag
              :type="
                row.launchStatus === 'launched'
                  ? 'success'
                  : row.launchStatus === 'pending'
                    ? 'warning'
                    : 'info'
              "
              effect="plain"
            >
              {{ statusLabel(row.launchStatus) }}
            </el-tag>
            <div v-if="row.firstAvailableAt">
              首次可售 {{ formatDate(row.firstAvailableAt) }}
            </div>
            <div v-else>{{ row.identityNote || "尚无 FBA 可售记录" }}</div>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination
        v-if="(payload?.pagination.total || 0) > 25"
        v-model:current-page="page"
        :page-size="25"
        :total="payload?.pagination.total || 0"
        layout="prev, pager, next, total"
        background
        @current-change="changePage"
      />
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.shipping-launch {
  display: grid;
  grid-template-columns: minmax(300px, 1.35fr) minmax(420px, 2fr);
  gap: 12px;
  padding: 10px 12px;
  margin-bottom: 10px;
  font-size: var(--ops-reading-size, var(--text-base));

  @include studio.card;
}

.shipping-launch__heading {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;

  > div {
    display: grid;
    gap: 2px;
  }
  strong {
    color: var(--ink-strong);
  }
  span {
    color: var(--ink-muted);
  }
}

.shipping-launch__metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin: 0;
  border-left: 1px solid var(--line);

  > div {
    padding: 2px 12px;
    border-right: 1px solid var(--line);
  }
  dt,
  dd {
    margin: 0;
  }
  dt {
    color: var(--ink-muted);
  }
  dd {
    font-family: var(--font-mono);
    font-size: var(--text-xl);
    font-weight: 700;
    color: var(--ink-strong);
  }
}

.shipping-launch__error {
  align-self: center;
  margin: 0;
  color: var(--warning-ink);
}

.shipping-launch-drawer {
  color: var(--ink-body);
  font-size: var(--text-base);
}

.shipping-launch-drawer__note {
  padding: 9px 12px;
  margin: 0 0 12px;
  background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
  border-radius: var(--radius-control);
}

.shipping-launch-drawer__filters {
  display: flex;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--line);

  button {
    padding: 8px 14px;
    font: inherit;
    color: var(--ink-muted);
    cursor: pointer;
    background: transparent;
    border: 0;
  }
  button.active {
    color: var(--brand-ink);
    box-shadow: inset 0 -3px var(--brand-600);
  }
}

.shipping-product {
  display: flex;
  gap: 10px;
  align-items: center;

  img {
    width: 44px;
    height: 44px;
    object-fit: contain;
    border: 1px solid var(--line);
  }
  > div {
    display: grid;
    min-width: 0;
  }
  span,
  small {
    overflow-wrap: anywhere;
    color: var(--ink-muted);
  }
}

.el-pagination {
  margin-top: 14px;
  justify-content: flex-end;
}

@media (width <= 900px) {
  .shipping-launch {
    grid-template-columns: 1fr;
  }
  .shipping-launch__metrics {
    border-top: 1px solid var(--line);
    border-left: 0;
    padding-top: 8px;
  }
}

@media (width <= 640px) {
  .shipping-launch__metrics {
    grid-template-columns: repeat(2, 1fr);
  }
}
</style>

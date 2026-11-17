<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import { listingRead, type OnlineListing, type Shop } from "@/api/listing-beta";
import type { CatalogState } from "./catalog-context";

const props = defineProps<{
  shops: Shop[];
  active: boolean;
  booting: boolean;
  initial: CatalogState;
  opening: boolean;
}>();
const emit = defineEmits<{
  open: [item: OnlineListing, records: boolean];
  state: [state: CatalogState];
  develop: [];
}>();
const shopId = ref(props.initial.shopId);
const search = ref(props.initial.search);
const appliedSearch = ref(props.initial.search);
const status = ref(props.initial.status);
const page = ref(props.initial.page);
const pageSize = ref(props.initial.pageSize);
const items = ref<OnlineListing[]>([]);
const total = ref<number | null>(null);
const loading = ref(false);
const error = ref("");
const readAt = ref("");
let sequence = 0;
let controller: AbortController | undefined;
const shop = computed(() => props.shops.find(item => item.id === shopId.value));
const state = (): CatalogState => ({
  shopId: shopId.value,
  search: appliedSearch.value,
  status: status.value,
  page: page.value,
  pageSize: pageSize.value
});

async function load() {
  const current = ++sequence;
  controller?.abort();
  controller = new AbortController();
  items.value = [];
  total.value = null;
  error.value = "";
  readAt.value = "";
  if (!props.active || !shop.value) {
    loading.value = false;
    return;
  }
  loading.value = true;
  emit("state", state());
  try {
    const data = await listingRead<{
      items: OnlineListing[];
      total: number;
      page: number;
      pageSize: number;
    }>(
      "/store-listings",
      {
        shopId: shopId.value,
        search: appliedSearch.value,
        status: status.value,
        page: page.value,
        pageSize: pageSize.value
      },
      controller.signal
    );
    if (current !== sequence || !props.active) return;
    if (
      !Array.isArray(data.items) ||
      !Number.isSafeInteger(data.total) ||
      data.total < 0 ||
      data.page !== page.value ||
      data.pageSize !== pageSize.value
    )
      throw new Error("店铺目录响应不完整，请重试。");
    if (data.items.some(item => String(item.shopId) !== String(shopId.value)))
      throw new Error("返回记录与当前店铺不一致，已停止展示。");
    if (data.total && page.value > Math.ceil(data.total / pageSize.value)) {
      page.value = Math.ceil(data.total / pageSize.value);
      await load();
      return;
    }
    items.value = data.items;
    total.value = data.total;
    readAt.value = new Date().toLocaleTimeString("zh-CN", { hour12: false });
  } catch (reason) {
    if (
      current === sequence &&
      (reason as { code?: string }).code !== "ERR_CANCELED"
    )
      error.value =
        (
          reason as {
            response?: { data?: { detail?: string } };
            message?: string;
          }
        ).response?.data?.detail ||
        (reason as Error).message ||
        "读取失败，请重试。";
  } finally {
    if (current === sequence) loading.value = false;
  }
}
function find() {
  appliedSearch.value = search.value.trim();
  page.value = 1;
  void load();
}
function changeShop(value: number) {
  shopId.value = value;
  page.value = 1;
  void load();
}
function changeStatus(value: string) {
  status.value = value;
  page.value = 1;
  void load();
}
function changePage(value: number) {
  page.value = value;
  void load();
}
watch(
  () => [props.active, props.shops] as const,
  () => {
    if (!props.active) {
      sequence++;
      controller?.abort();
      loading.value = false;
      return;
    }
    if (!props.shops.some(item => item.id === shopId.value))
      shopId.value = props.shops[0]?.id;
    void load();
  },
  { immediate: true }
);
onBeforeUnmount(() => {
  sequence++;
  controller?.abort();
});
watch(
  () => props.initial,
  value => {
    if (JSON.stringify(value) === JSON.stringify(state())) return;
    shopId.value = props.shops.some(item => item.id === value.shopId)
      ? value.shopId
      : props.shops[0]?.id;
    search.value = value.search;
    appliedSearch.value = value.search;
    status.value = value.status;
    page.value = value.page;
    pageSize.value = value.pageSize;
    if (props.active) void load();
  }
);
</script>

<template>
  <div class="beta-catalog">
    <SectionCard
      title="店铺 SKU 列表"
      subtitle="原领星同步目录 · 当前账号可见店铺"
      variant="strong"
      flush
    >
      <template #extra
        ><el-button
          class="studio-ghost"
          :disabled="booting || opening"
          @click="emit('develop')"
          >查找内部商品 / 准备上新</el-button
        ></template
      >
      <form class="catalog-toolbar" @submit.prevent="find">
        <el-select
          :model-value="shopId"
          aria-label="目录店铺"
          placeholder="选择店铺"
          filterable
          class="shop-field"
          :disabled="booting || opening"
          @change="changeShop"
          ><el-option
            v-for="s in shops"
            :key="s.id"
            :label="s.shopName"
            :value="s.id"
        /></el-select>
        <el-input
          v-model="search"
          aria-label="搜索店铺 SKU"
          placeholder="Seller SKU / 内部 SKU / ASIN / 名称"
          clearable
          class="search-field"
        />
        <el-button native-type="submit" :loading="loading" :disabled="!shop"
          >查找</el-button
        >
        <el-button :disabled="!shop || loading" @click="load"
          >刷新原目录</el-button
        >
      </form>
      <div class="catalog-summary">
        <SegmentedControl
          :model-value="status"
          :options="[
            { label: '全部状态', value: '' },
            { label: '在售', value: '1' },
            { label: '停售', value: '0' }
          ]"
          aria-label="原目录状态"
          @update:model-value="changeStatus"
        /><span v-if="total !== null">共 {{ total }} 条目录记录</span
        ><span v-if="readAt" class="source-note">本页读取 {{ readAt }}</span>
      </div>
      <div v-if="error" class="catalog-error" role="alert">
        <strong>{{ error }}</strong>
        <p>未将失败当作空目录；可刷新重试。</p>
      </div>
      <EmptyState
        v-else-if="booting || loading"
        title="正在读取店铺目录"
        description="沿用原接口的权限、筛选与分页。"
        size="compact"
      />
      <EmptyState
        v-else-if="!shop"
        title="暂无可见店铺"
        description="店铺范围由原业务权限决定。"
        size="compact"
      />
      <EmptyState
        v-else-if="!items.length"
        title="当前店铺和条件下没有目录记录"
        description="可以调整搜索或目录状态；尚未建立店铺链接的商品从上新入口查找。"
        size="compact"
      />
      <el-table
        v-else
        :data="items"
        class="studio-table"
        empty-text="未查到目录记录"
      >
        <el-table-column label="店铺商品" min-width="280"
          ><template #default="{ row }"
            ><button
              class="catalog-product"
              :disabled="!row.sellerSku || opening"
              @click="emit('open', row, false)"
            >
              <el-image
                v-if="row.smallImageUrl"
                :src="row.smallImageUrl"
                fit="contain"
                loading="lazy"
                class="product-thumb"
                ><template #error
                  ><IconifyIconOffline
                    icon="ri/archive-line" /></template></el-image
              ><span v-else class="product-thumb"
                ><IconifyIconOffline icon="ri/archive-line" /></span
              ><span
                ><strong>{{ row.itemName || row.title || "名称未记录" }}</strong
                ><span class="seller-code">{{
                  row.sellerSku || "Seller SKU 未记录"
                }}</span></span
              >
            </button></template
          ></el-table-column
        >
        <el-table-column label="内部 SKU" min-width="160"
          ><template #default="{ row }"
            ><span>{{ row.localSku || "尚未关联" }}</span
            ><span v-if="!row.localSku" class="row-note"
              >进入后按原接口核对</span
            ></template
          ></el-table-column
        >
        <el-table-column label="ASIN" min-width="140"
          ><template #default="{ row }">{{
            row.asin || "未记录"
          }}</template></el-table-column
        >
        <el-table-column label="原目录状态" width="120"
          ><template #default="{ row }"
            ><StatusBadge
              :tone="String(row.status) === '1' ? 'success' : 'neutral'"
              >{{
                String(row.status) === "1"
                  ? "在售"
                  : String(row.status) === "0"
                    ? "停售"
                    : "未知"
              }}</StatusBadge
            ></template
          ></el-table-column
        >
        <el-table-column label="原目录数量" width="130"
          ><template #default="{ row }">{{
            row.quantity ?? "未记录"
          }}</template></el-table-column
        >
        <el-table-column label="" width="210" fixed="right"
          ><template #default="{ row }"
            ><el-button
              class="studio-ghost"
              :disabled="!row.sellerSku || opening"
              @click="emit('open', row, false)"
              >进入商品</el-button
            ><el-button
              text
              :disabled="!row.sellerSku || opening"
              @click="emit('open', row, true)"
              >提交记录</el-button
            ></template
          ></el-table-column
        >
      </el-table>
      <template #footer
        ><div class="catalog-footer">
          <span class="source-note"
            >原目录状态和数量不是本次刊登结果或 FBA 可售；缺失值保留未知。</span
          ><el-pagination
            v-if="total !== null"
            :current-page="page"
            :page-size="pageSize"
            :total="total"
            layout="prev, pager, next"
            :disabled="loading || opening"
            @current-change="changePage"
          /></div
      ></template>
    </SectionCard>
  </div>
</template>

<style scoped lang="scss">
.beta-catalog {
  min-width: 0;
}
.catalog-toolbar,
.catalog-summary,
.catalog-footer {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  padding: 16px;
}
.catalog-toolbar {
  margin-top: 4px;
}
.catalog-summary {
  padding-top: 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.shop-field {
  width: 240px;
}
.search-field {
  width: 370px;
  max-width: 100%;
}
.source-note,
.row-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.source-note {
  margin-left: auto;
}
.row-note,
.seller-code {
  display: block;
  margin-top: 6px;
}
.catalog-error {
  margin: 8px 16px 20px;
  padding: 16px;
  border-radius: var(--radius-control);
  background: var(--danger-bg);
  color: var(--danger-ink);
}
.catalog-error p {
  margin-top: 8px;
}
.catalog-product {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 0;
  color: var(--ink-body);
  text-align: left;
  background: transparent;
  border: 0;
  cursor: pointer;
}
.catalog-product:disabled {
  cursor: default;
}
.catalog-product strong {
  color: var(--ink-strong);
  font-size: var(--text-base);
  line-height: 1.6;
}
.seller-code {
  font-family: var(--font-mono);
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}
.product-thumb {
  display: flex;
  align-items: center;
  justify-content: center;
  flex: none;
  width: 50px;
  height: 58px;
  color: var(--ink-muted);
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-control);
}
.product-thumb :deep(svg) {
  width: 24px;
  height: 24px;
}
.catalog-footer {
  padding: 0;
  justify-content: space-between;
}
.catalog-footer .source-note {
  margin-left: 0;
}
.catalog-footer :deep(.el-pagination) {
  max-width: 100%;
  overflow-x: auto;
}
@media (max-width: 760px) {
  .shop-field,
  .search-field {
    width: 100%;
  }
  .catalog-summary .source-note {
    margin-left: 0;
  }
}
</style>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { getShop, type DetailDomain, type Shop } from "@/api/store-lifecycle";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import RecordPanel from "./RecordPanel.vue";
import StoreOverview from "./StoreOverview.vue";
import EventDrawer from "./EventDrawer.vue";
import MonitoringAction from "./MonitoringAction.vue";
import ExpensePanel from "./ExpensePanel.vue";
import DetailsPanel from "./DetailsPanel.vue";
import { errorText, label, recordedAccountStatus, tone } from "./shared";
const props = defineProps<{ shopId: string; requestBinding?: boolean }>();
const emit = defineEmits<{
  navigate: [view: string, shop: string];
  back: [];
  bindingHandled: [];
  identityConfirmed: [shopId: string];
}>();
const shop = ref<Shop>();
const erpStatus = computed(() => {
  const authorization = shop.value?.erp_authorization;
  if (authorization?.quality === "OK" && typeof authorization.value === "string") {
    return authorization.value;
  }
  return shop.value?.sync_status === "UNKNOWN" ? undefined : shop.value?.sync_status;
});
const route = useRoute();
const router = useRouter();
const detailTabs = ["overview", "products", "expenses", "benefits", "events"];
const productDomains = [
  "listing_catalog",
  "fba_inventory",
  "local_inventory",
  "inventory_history",
  "listing_history"
];
const detailDomain = computed<DetailDomain>(() =>
  route.query.detail_shop === props.shopId &&
  productDomains.includes(String(route.query.detail_domain))
    ? (String(route.query.detail_domain) as DetailDomain)
    : "listing_catalog"
);
async function openDetails(domain: DetailDomain) {
  if (!productDomains.includes(domain)) return;
  await router.replace({
    query: {
      ...route.query,
      detail_shop: props.shopId,
      detail_tab: "products",
      detail_domain: domain,
      detail_inventory: undefined
    }
  });
}
const tab = computed({
  get: () =>
    route.query.detail_shop === props.shopId &&
    detailTabs.includes(String(route.query.detail_tab))
      ? String(route.query.detail_tab)
      : "overview",
  set: value => {
    void setTab(value);
  }
});
async function setTab(value: string) {
  await router.replace({
    query: {
      ...route.query,
      detail_shop: props.shopId,
      detail_tab: detailTabs.includes(value) ? value : "overview"
    }
  });
}
const expensePanel = ref<InstanceType<typeof ExpensePanel>>();
const eventOpen = ref(false);
const eventAction = ref("BIND_IDENTITY");
function openEvent(action: string) {
  const capabilities = shop.value?.capabilities;
  if (action === "STOP_ITEM") {
    if (
      !capabilities?.manage &&
      !capabilities?.record &&
      !capabilities?.finance
    )
      return;
  } else if (!capabilities?.manage) return;
  eventAction.value = action;
  eventOpen.value = true;
}
async function openBinding() {
  if (!shop.value?.capabilities?.manage) return;
  await nextTick();
  openEvent("BIND_IDENTITY");
}
async function newExpense() {
  await setTab("expenses");
  await nextTick();
  expensePanel.value?.start();
}
const loading = ref(false);
const error = ref("");
let sequence = 0;
onBeforeUnmount(() => {
  ++sequence;
});
async function load() {
  const seq = ++sequence;
  loading.value = true;
  error.value = "";
  try {
    const data = await getShop(props.shopId);
    if (seq !== sequence) return;
    shop.value = data;
    const bound =
      data.sid && data.identity?.seller_id && data.identity?.marketplace_id;
    if (bound) emit("identityConfirmed", data.id);
    if (props.requestBinding) {
      emit("bindingHandled");
      if (!bound) await openBinding();
    }
  } catch (e) {
    if (seq === sequence) {
      shop.value = undefined;
      error.value = errorText(e);
    }
  } finally {
    if (seq === sequence) loading.value = false;
  }
}
watch(
  () => props.shopId,
  () => {
    shop.value = undefined;
    eventOpen.value = false;
    load();
  },
  { immediate: true }
);
watch(
  () => [route.query.detail_inventory, route.query.detail_shop, props.shopId],
  () => {
    if (
      route.query.detail_inventory === "1" &&
      route.query.detail_shop === props.shopId
    )
      void openDetails("fba_inventory");
  },
  { immediate: true }
);
</script>
<template>
  <div class="sl-stack" :aria-busy="loading">
    <div class="sl-actions">
      <el-button class="studio-ghost" @click="emit('back')"
        >返回店铺列表</el-button
      ><el-button class="studio-ghost" :loading="loading" @click="load"
        >刷新详情</el-button
      >
    </div>
    <NoticeBar
      v-if="error"
      tone="danger"
      title="店铺详情不可用"
      :description="error"
    />
    <p v-if="loading && !shop" class="sl-muted" role="status">
      正在读取店铺详情…
    </p>
    <div v-if="shop" v-loading="loading" :inert="loading" class="sl-stack">
      <SectionCard
        :title="shop.name"
        :subtitle="`${shop.marketplace_label || '站点待核'} · ${shop.owner_name || '负责人未分配'}`"
        ><template #extra
          ><MonitoringAction :shop="shop" @refresh="load" /><el-button
            v-if="shop.monitored !== false"
            class="studio-ghost"
            @click="emit('navigate', 'cycle', shop.id)"
            >查看经营周期</el-button
          ><el-button
            v-if="tab !== 'expenses'"
            class="studio-primary"
            @click="newExpense"
            >新建费用申请</el-button
          ></template
        >
        <div class="sl-actions">
          <span
            >内部阶段
            <StatusBadge :tone="tone(shop.stage)">{{
              label(shop.stage)
            }}</StatusBadge></span
          ><span v-if="recordedAccountStatus(shop.account_status)"
            >亚马逊账号
            <StatusBadge :tone="tone(shop.account_status)">{{
              recordedAccountStatus(shop.account_status)
            }}</StatusBadge></span
          ><span
            >ERP授权
            <StatusBadge :tone="tone(erpStatus)">{{
              erpStatus ? label(erpStatus) : "暂无授权数据"
            }}</StatusBadge></span
          >
        </div></SectionCard
      >
      <NoticeBar
        v-if="shop.monitored === false"
        tone="info"
        title="已移出监控"
        description="以下为已保留的档案和历史数据。恢复监控后将继续同步经营数据。"
      />
      <SegmentedControl
        v-model="tab"
        :options="[
          { label: '概览与时间线', value: 'overview' },
          { label: '商品与库存', value: 'products' },
          { label: '费用与审批', value: 'expenses' },
          { label: '新卖家优惠', value: 'benefits' },
          { label: '记录与停用处置', value: 'events' }
        ]"
        aria-label="店铺详情页签"
      />
      <StoreOverview
        v-show="tab === 'overview'"
        :key="shop.id"
        :shop="shop"
        @refresh="load"
        @action="openEvent"
        @tab="setTab"
        @details="openDetails"
        @nurture="emit('navigate', 'nurture', shop.id)"
      />
      <DetailsPanel
        v-if="tab === 'products'"
        :shop-id="shop.id"
        :finance="!!shop.capabilities?.finance"
        :monitored="shop.monitored"
        :initial-domain="detailDomain"
        mode="products"
        @domain-change="openDetails"
      />
      <ExpensePanel
        v-if="tab === 'expenses'"
        ref="expensePanel"
        :shop-id="shop.id"
        :shop="shop"
        embedded
      />
      <RecordPanel
        v-if="tab === 'benefits' || tab === 'events'"
        :shop="shop"
        :mode="tab"
        @changed="load"
      />
      <EventDrawer
        v-model="eventOpen"
        :shop="shop"
        :initial-action="eventAction"
        @saved="load"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, watch } from "vue";
import type { FormInstance, FormRules } from "element-plus";
import { useRoute, useRouter } from "vue-router";
import {
  createShop,
  previewBulkConnect,
  connectExistingStores,
  reconcileStoreIdentities,
  listShops,
  getLifecycleCapabilities,
  getOwnerCandidates,
  getStoreCandidates,
  type ShopList,
  type Shop,
  type IdentityReconciliation
} from "@/api/store-lifecycle";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StoreDetail from "./StoreDetail.vue";
import MonitoringAction from "./MonitoringAction.vue";
import OverviewMobileList from "./OverviewMobileList.vue";
import OperatingCycle from "./OperatingCycle.vue";
import NurturePanel from "./NurturePanel.vue";
import ExpensePanel from "./ExpensePanel.vue";
import StoreApprovalsHub from "./StoreApprovalsHub.vue";
import {
  errorText,
  label,
  numberText,
  recordedAccountStatus,
  schemaUpdatePending,
  sourceText,
  stages,
  todoLabel,
  tone
} from "./shared";
import "./style.scss";
defineOptions({ name: "StoreLifecycle" });
const route = useRoute();
const router = useRouter();
const options = [
  { label: "店铺总览", value: "overview" },
  { label: "经营周期", value: "cycle" },
  { label: "新店养店", value: "nurture" },
  { label: "费用申请", value: "expenses" },
  { label: "店铺审批", value: "approvals" }
];
const view = computed({
  get: () => String(route.query.view || "overview"),
  set: value => router.replace({ query: { ...route.query, view: value } })
});
const shopId = computed(() => String(route.query.shop || ""));
const navView = computed({
  get: () => {
    if (view.value === "detail") return "overview";
    return view.value === "expense-new" ? "expenses" : view.value;
  },
  set: value => {
    view.value = value;
  }
});
const filters = reactive({
  q: String(route.query.q || ""),
  monitoring: route.query.monitoring === "removed" ? "removed" : "active",
  stage: String(route.query.stage || ""),
  marketplace: String(route.query.marketplace || ""),
  owner: String(route.query.owner || ""),
  issue: String(route.query.issue || ""),
  sort: String(route.query.sort || "attention"),
  page: Math.max(1, Number(route.query.page) || 1),
  size: 20
});
const appliedFilters = reactive({ ...filters });
const result = ref<ShopList>();
const loading = ref(false);
const error = ref("");
let sequence = 0;
const owners = ref<{ id: number; name: string }[]>([]);
const canManage = ref(false);
const accessError = ref("");
const loadingAccess = ref(false);
const hasFilters = computed(() =>
  Boolean(
    appliedFilters.q ||
      appliedFilters.marketplace ||
      appliedFilters.stage ||
      appliedFilters.owner ||
      appliedFilters.issue
  )
);
const bulkOpen = ref(false);
const bulkBusy = ref(false);
const bulkSaving = ref(false);
const bulkError = ref("");
const bulkPlan = ref<Awaited<ReturnType<typeof previewBulkConnect>>>();
const selectedStoreIds = ref<number[]>([]);
const bulkSearch = ref("");
const skippedStores = computed(() => {
  const selected = new Set(selectedStoreIds.value);
  return bulkPlan.value?.stores.filter(store => !selected.has(store.id)) ?? [];
});
const visibleCandidates = computed(() => {
  const q = bulkSearch.value.trim().toLowerCase();
  return (
    bulkPlan.value?.stores.filter(s => s.name.toLowerCase().includes(q)) ?? []
  );
});
const receipt = ref<{
  created?: number;
  duplicateApplications?: number;
  identity?: IdentityReconciliation;
}>();
const reconciling = ref(false);
const reconciliationError = ref("");
const bindingTarget = ref("");
const receiptTitle = computed(() => {
  const current = receipt.value;
  if (current?.created !== undefined)
    return current.created
      ? `已接入 ${current.created} 家已有店铺`
      : "当前没有新增接入的店铺";
  return current?.identity?.matched
    ? `已为 ${current.identity.matched} 家已有店铺补齐 SID`
    : current?.identity?.needs_review.length || current?.identity?.deferred
      ? "已检查已有店铺"
      : "当前没有需要补齐 SID 的已有店铺";
});
const receiptDescription = computed(() => {
  const current = receipt.value;
  const match = current?.identity;
  const notes: string[] = [];
  if (match && current?.created !== undefined)
    notes.push(`自动匹配 SID ${match.matched} 家。`);
  if (match?.matched) notes.push("经营数据将在同步后显示。");
  if (match?.needs_review.length)
    notes.push(`${match.needs_review.length} 家需要核对，请查看下方名单。`);
  if (match?.deferred)
    notes.push(`店铺资料暂时不可读取，${match.deferred} 家等待重试。`);
  if (current?.duplicateApplications)
    notes.push(`${current.duplicateApplications} 家与新店申请同名，已跳过。`);
  return notes.join("");
});
async function reconcileExisting() {
  if (reconciling.value || bulkSaving.value || !canManage.value) return;
  reconciling.value = true;
  reconciliationError.value = "";
  try {
    receipt.value = { identity: await reconcileStoreIdentities() };
    await load();
  } catch (e) {
    reconciliationError.value = errorText(e);
  } finally {
    reconciling.value = false;
  }
}
function bindFromReceipt(id: string) {
  bindingTarget.value = id;
  go("detail", id);
}
function openTodo(shop: Shop, todo: NonNullable<Shop["todos"]>[number]) {
  if (todo.type === "NURTURE") return go("nurture", shop.id);
  if (todo.type === "IDENTITY_UNVERIFIED" && canManage.value)
    return bindFromReceipt(shop.id);
  const tab =
    todo.type === "BENEFIT_EXPIRING"
      ? "benefits"
      : ["ACCOUNT_RISK", "STOP_ITEM"].includes(todo.type || "")
        ? "events"
        : "overview";
  router.push({
    query: {
      ...route.query,
      view: "detail",
      shop: shop.id,
      detail_shop: shop.id,
      detail_tab: tab,
      detail_inventory: todo.type === "DATA_REVIEW" ? "1" : undefined
    }
  });
}
function todoAction(todo: NonNullable<Shop["todos"]>[number]) {
  return (
    {
      NURTURE: "去记录",
      IDENTITY_UNVERIFIED: canManage.value ? "核对资料" : "查看资料",
      ACCOUNT_RISK: "核查风险",
      STOP_ITEM: "跟进处置",
      BENEFIT_EXPIRING: "查看优惠",
      DATA_REVIEW: "查看数据"
    }[todo.type || ""] || "查看事项"
  );
}
function filterIssue(issue: string) {
  filters.issue = filters.issue === issue ? "" : issue;
  search();
}
function removeReviewed(id: string) {
  const match = receipt.value?.identity;
  if (match) match.needs_review = match.needs_review.filter(s => s.id !== id);
}
let previewSequence = 0;
let selectionLoaded = false;
async function openBulk() {
  if (bulkSaving.value) return;
  const current = ++previewSequence;
  if (!bulkOpen.value) selectionLoaded = false;
  const previous = selectionLoaded
    ? new Set(selectedStoreIds.value)
    : undefined;
  if (!previous) bulkSearch.value = "";
  bulkOpen.value = true;
  bulkBusy.value = true;
  bulkError.value = "";
  bulkPlan.value = undefined;
  try {
    const plan = await previewBulkConnect();
    if (current === previewSequence) {
      bulkPlan.value = plan;
      selectedStoreIds.value = plan.stores
        .map(s => s.id)
        .filter(id => !previous || previous.has(id));
      selectionLoaded = true;
    }
  } catch (e) {
    if (current === previewSequence) bulkError.value = errorText(e);
  } finally {
    if (current === previewSequence) bulkBusy.value = false;
  }
}
async function confirmBulk() {
  if (
    bulkBusy.value ||
    bulkSaving.value ||
    !bulkPlan.value ||
    !selectedStoreIds.value.length
  )
    return;
  bulkSaving.value = true;
  bulkError.value = "";
  receipt.value = undefined;
  try {
    const connected = await connectExistingStores(bulkPlan.value.preview, [
      ...selectedStoreIds.value
    ]);
    bulkOpen.value = false;
    receipt.value = {
      created: connected.created,
      duplicateApplications: bulkPlan.value.needs_review.length,
      identity:
        connected.matched === undefined
          ? undefined
          : {
              matched: connected.matched,
              needs_review: connected.needs_review ?? [],
              deferred: connected.deferred ?? 0
            }
    };
    reconciliationError.value = "";
    await load();
  } catch (e) {
    bulkPlan.value = undefined;
    bulkError.value = `${errorText(e)} 请重新核对名单，已接入的店铺会自动跳过。`;
    await load();
  } finally {
    bulkSaving.value = false;
  }
}
function findApplication(name: string) {
  bulkOpen.value = false;
  Object.assign(filters, {
    q: name,
    monitoring: "active",
    stage: "",
    marketplace: "",
    owner: "",
    issue: ""
  });
  search();
}
const checkingModule = ref(true);
const moduleError = ref("");
const activeView = computed(() =>
  checkingModule.value || moduleError.value ? "" : view.value
);
const createMode = ref("temporary");
const storeQuery = ref("");
const storeOptions = ref<
  Awaited<ReturnType<typeof getStoreCandidates>>["items"]
>([]);
const createOpen = ref(false);
const creating = ref(false);
const createError = ref("");
const form = reactive({
  name: "",
  region: "",
  reason: "",
  storeId: undefined as number | undefined
});
const createForm = ref<FormInstance>();
const createRules: FormRules = {
  name: [
    {
      required: true,
      whitespace: true,
      message: "请输入店铺名称。",
      trigger: "blur"
    }
  ],
  region: [
    {
      required: true,
      whitespace: true,
      message: "请输入站点，例如 AU。",
      trigger: "blur"
    }
  ],
  reason: [
    {
      required: true,
      whitespace: true,
      message: "请填写建档说明，例如店铺需求审批编号。",
      trigger: "blur"
    }
  ],
  storeId: [
    {
      required: true,
      type: "number",
      message: "请选择要接入的店铺。",
      trigger: "change"
    }
  ]
};
function openCreate() {
  Object.assign(form, { name: "", region: "", reason: "", storeId: undefined });
  createMode.value = "temporary";
  storeQuery.value = "";
  storeOptions.value = [];
  createError.value = "";
  createForm.value?.clearValidate();
  createOpen.value = true;
}
async function load() {
  const seq = ++sequence;
  loading.value = true;
  error.value = "";
  try {
    const data = await listShops({
      ...appliedFilters,
      owner: appliedFilters.owner ? Number(appliedFilters.owner) : undefined
    });
    if (seq === sequence) result.value = data;
  } catch (e) {
    if (seq === sequence) {
      error.value = errorText(e);
      if (schemaUpdatePending(e)) moduleError.value = error.value;
      result.value = undefined;
    }
  } finally {
    if (seq === sequence) loading.value = false;
  }
}
function search() {
  filters.page = 1;
  Object.assign(appliedFilters, filters);
  router.replace({
    query: {
      ...route.query,
      q: filters.q || undefined,
      monitoring: filters.monitoring === "removed" ? "removed" : undefined,
      stage: filters.stage || undefined,
      issue: filters.issue || undefined,
      marketplace: filters.marketplace || undefined,
      owner: filters.owner || undefined,
      sort: filters.sort === "attention" ? undefined : filters.sort,
      page: undefined
    }
  });
  load();
}
function clear() {
  Object.assign(filters, {
    q: "",
    stage: "",
    marketplace: "",
    owner: "",
    issue: "",
    sort: "attention"
  });
  search();
}
function monitoringScope(value: string) {
  filters.monitoring = value;
  if (value === "removed") filters.issue = "";
  result.value = undefined;
  search();
}
function reloadAfterMonitoringChange(changed: boolean) {
  if (changed && result.value?.items.length === 1 && appliedFilters.page > 1) {
    changePage(appliedFilters.page - 1);
  } else {
    load();
  }
}
function go(target: string, id = "", flow?: string) {
  router.push({
    query: {
      ...route.query,
      view: target,
      shop: id || undefined,
      cycle_event:
        id && id !== shopId.value ? undefined : route.query.cycle_event,
      flow: flow || (target === "approvals" && id ? "PAYMENT" : undefined)
    }
  });
}
function changePage(page: number) {
  if (page === appliedFilters.page) return;
  filters.page = page;
  appliedFilters.page = page;
  router.replace({
    query: {
      ...route.query,
      page: page === 1 ? undefined : page
    }
  });
  load();
}
watch(
  () => [
    route.query.q,
    route.query.monitoring,
    route.query.stage,
    route.query.marketplace,
    route.query.owner,
    route.query.issue,
    route.query.sort,
    route.query.page
  ],
  () => {
    const next = {
      q: String(route.query.q || ""),
      monitoring: route.query.monitoring === "removed" ? "removed" : "active",
      stage: String(route.query.stage || ""),
      marketplace: String(route.query.marketplace || ""),
      owner: String(route.query.owner || ""),
      issue: String(route.query.issue || ""),
      sort: String(route.query.sort || "attention"),
      page: Math.max(1, Number(route.query.page) || 1)
    };
    if (Object.entries(next).some(([key, value]) => appliedFilters[key] !== value)) {
      Object.assign(filters, next);
      Object.assign(appliedFilters, next);
      load();
    }
  }
);
async function saveNew() {
  if (creating.value) return;
  createError.value = "";
  if (!(await createForm.value?.validate().catch(() => false))) {
    await nextTick();
    createForm.value?.$el
      .querySelector(".is-error input, .is-error textarea")
      ?.focus();
    return;
  }
  const existing =
    createMode.value === "existing"
      ? storeOptions.value.find(store => store.id === form.storeId)
      : undefined;
  if (createMode.value === "existing" && !existing?.region) {
    createError.value = existing
      ? "这家店铺缺少站点，请先在门户店铺资料中补充。"
      : "请重新选择要接入的店铺。";
    return;
  }
  creating.value = true;
  try {
    const shop = await createShop({
      name: (existing?.name || form.name).trim(),
      region: (existing?.region || form.region).trim().toUpperCase(),
      reason: form.reason.trim(),
      portal_store_id: existing?.id ?? null
    });
    createOpen.value = false;
    await load();
    go("detail", shop.id);
  } catch (e) {
    createError.value = errorText(e);
  } finally {
    creating.value = false;
  }
}
watch(
  () =>
    createOpen.value && canManage.value && createMode.value === "existing"
      ? storeQuery.value
      : null,
  async (query, _, onCleanup) => {
    createError.value = "";
    if (query === null) {
      storeQuery.value = "";
      return;
    }
    let current = true;
    onCleanup(() => {
      current = false;
    });
    try {
      const { items } = await getStoreCandidates(query);
      if (current) storeOptions.value = items;
    } catch (e) {
      if (current) createError.value = errorText(e);
    }
  }
);
async function loadAccess() {
  if (loadingAccess.value) return;
  loadingAccess.value = true;
  try {
    const access = await getLifecycleCapabilities();
    canManage.value = !!access.capabilities.manage;
    accessError.value = "";
    moduleError.value = "";
  } catch (e) {
    canManage.value = false;
    if (schemaUpdatePending(e) || moduleError.value)
      moduleError.value = errorText(e);
    else accessError.value = errorText(e);
  } finally {
    loadingAccess.value = false;
  }
}
async function initialize() {
  checkingModule.value = true;
  await loadAccess();
  checkingModule.value = false;
  if (moduleError.value) return;
  load();
  try {
    owners.value = (await getOwnerCandidates()).items;
  } catch {
    owners.value = [];
  }
}
onMounted(initialize);
</script>
<template>
  <div class="store-lifecycle">
    <PageHeader
      title="店铺全周期管理"
      subtitle="看清店铺表现与待办，跟进链接、库存、发货和经营变化。"
      icon="ri/store-2-line"
    >
      <SegmentedControl
        v-if="activeView"
        v-model="navView"
        :options="options"
        aria-label="店铺管理视图"
      />
    </PageHeader>
    <NoticeBar
      v-if="moduleError"
      tone="warning"
      title="店铺模块暂时不可用"
      :description="moduleError"
    >
      <template #actions
        ><el-button
          class="studio-ghost"
          :loading="checkingModule"
          @click="initialize"
          >重试</el-button
        ></template
      >
    </NoticeBar>
    <p v-else-if="checkingModule" class="sl-muted" role="status">
      正在读取店铺信息…
    </p>
    <div v-show="activeView === 'overview'" class="sl-stack">
      <NoticeBar
        v-if="accessError"
        tone="warning"
        title="店铺管理权限读取失败，批量接入入口暂时隐藏"
        :description="accessError"
        ><template #actions
          ><el-button
            class="studio-ghost"
            :loading="loadingAccess"
            @click="loadAccess"
            >重新读取权限</el-button
          ></template
        ></NoticeBar
      >
      <NoticeBar
        v-if="canManage && receipt"
        :tone="
          receipt.identity?.needs_review.length || receipt.identity?.deferred
            ? 'warning'
            : 'info'
        "
        :title="receiptTitle"
        :description="receiptDescription"
      >
        <template #actions>
          <el-button
            v-if="receipt.duplicateApplications"
            class="studio-ghost"
            @click="openBulk"
            >核对同名申请</el-button
          >
          <el-button
            v-if="hasFilters || filters.monitoring === 'removed'"
            class="studio-ghost"
            @click="
              filters.monitoring = 'active';
              clear();
            "
            >查看全部监控中店铺</el-button
          >
          <el-button class="studio-ghost" @click="receipt = undefined"
            >收起提示</el-button
          >
        </template>
      </NoticeBar>
      <details
        v-if="canManage && receipt?.identity?.needs_review.length"
        class="sl-identity-review"
        :open="receipt.identity.needs_review.length <= 3"
      >
        <summary>
          查看需人工核对的店铺（{{ receipt.identity.needs_review.length }} 家）
        </summary>
        <ul>
          <li
            v-for="item in receipt.identity.needs_review"
            :key="item.id"
            class="sl-list-row sl-actions"
          >
            <strong>{{ item.name }}</strong>
            <span>{{ item.reason }}</span>
            <button
              class="sl-row-action"
              :aria-label="`核对并绑定 ${item.name}`"
              @click="bindFromReceipt(item.id)"
            >
              核对并绑定
            </button>
          </li>
        </ul>
      </details>
      <NoticeBar
        v-if="canManage && reconciliationError"
        tone="danger"
        title="未完成已有店铺的 SID 核对"
        :description="reconciliationError"
      />
      <MetricGrid>
        <MetricCard
          label="当前筛选店铺"
          :value="result?.total ?? '—'"
          :caption="
            filters.monitoring === 'removed'
              ? '已移出 · 保留历史记录'
              : '监控中 · 仅当前授权范围'
          "
        />
        <MetricCard
          v-if="filters.monitoring !== 'removed'"
          label="有待办"
          :value="result?.summary?.needs_attention ?? '—'"
          caption="养店、店铺关联及其他业务待办"
          clickable
          :active="appliedFilters.issue === 'NEEDS_ATTENTION'"
          @click="filterIssue('NEEDS_ATTENTION')"
        />
        <MetricCard
          v-if="filters.monitoring !== 'removed'"
          label="养店中的新店"
          :value="result?.summary?.nurturing ?? '—'"
          caption="仅已确认的新店，含周末任务"
          clickable
          :active="appliedFilters.stage === 'NURTURING'"
          @click="
            filters.stage = filters.stage === 'NURTURING' ? '' : 'NURTURING';
            search();
          "
        />
        <MetricCard
          v-if="filters.monitoring !== 'removed'"
          label="经营数据有缺口"
          :value="result?.summary?.data_review ?? '—'"
          caption="数据缺失、过期、同步或授权异常"
          clickable
          :active="appliedFilters.issue === 'DATA_REVIEW'"
          @click="filterIssue('DATA_REVIEW')"
        />
      </MetricGrid>
      <SectionCard
        title="店铺列表"
        :subtitle="
          filters.monitoring === 'removed'
            ? '这里保留已移出店铺的历史档案。'
            : '点击店名查看概览。上方统计覆盖当前筛选的全部店铺。'
        "
        flush
      >
        <template #extra
          ><el-button
            v-if="canManage"
            class="studio-primary"
            :disabled="reconciling"
            @click="openBulk"
            >批量接入已有店铺</el-button
          ><el-button
            v-if="canManage"
            class="studio-ghost"
            title="重新匹配权限范围内已接入店铺的经营数据编号"
            :loading="reconciling"
            :disabled="bulkSaving"
            @click="reconcileExisting"
            >重新匹配店铺资料</el-button
          ><el-button class="studio-ghost" @click="openCreate"
            >新店建档</el-button
          ><el-button
            :class="canManage ? 'studio-ghost' : 'studio-primary'"
            @click="go('expense-new')"
            >新建费用申请</el-button
          ></template
        >
        <form class="sl-toolbar" @submit.prevent="search">
          <SegmentedControl
            :model-value="filters.monitoring"
            :options="[
              { label: '监控中', value: 'active' },
              { label: '已移出', value: 'removed' }
            ]"
            aria-label="监控范围"
            @update:model-value="monitoringScope"
          />
          <el-input
            v-model="filters.q"
            clearable
            placeholder="店铺名称 / 编码"
            aria-label="搜索店铺"
          />
          <el-select
            v-model="filters.stage"
            clearable
            placeholder="内部阶段"
            aria-label="内部阶段"
            ><el-option
              v-for="stage in stages"
              :key="stage.value"
              v-bind="stage"
          /></el-select>
          <el-input
            v-model="filters.marketplace"
            clearable
            placeholder="站点，如德国或 DE"
            aria-label="筛选站点"
          />
          <el-select
            v-model="filters.owner"
            clearable
            filterable
            placeholder="负责人"
            aria-label="负责人"
            ><el-option
              v-for="owner in owners"
              :key="owner.id"
              :label="owner.name"
              :value="String(owner.id)" /></el-select
          ><el-select
            v-model="filters.issue"
            clearable
            placeholder="事项与提示"
            aria-label="事项与提示"
            ><el-option label="有待办" value="NEEDS_ATTENTION" /><el-option
              label="经营数据有缺口"
              value="DATA_REVIEW" /><el-option
              label="店铺资料待关联"
              value="UNBOUND" /><el-option
              label="账号有风险"
              value="AT_RISK" /><el-option label="停用处置" value="STOPPING"
          /></el-select>
          <el-select
            v-model="filters.sort"
            aria-label="店铺排序"
            @change="search"
          >
            <el-option label="待办优先" value="attention" />
            <el-option label="店铺名称 A → Z" value="name_asc" />
            <el-option label="店铺名称 Z → A" value="name_desc" />
          </el-select>
          <el-button
            native-type="submit"
            class="studio-ghost"
            :loading="loading"
            >查询</el-button
          ><el-button class="studio-ghost" @click="clear">清空</el-button>
        </form>
        <NoticeBar
          v-if="error"
          tone="danger"
          title="未能加载店铺列表"
          :description="error"
          ><template #actions
            ><el-button class="studio-ghost" @click="load"
              >重试</el-button
            ></template
          ></NoticeBar
        >
        <div
          v-else
          v-loading="loading"
          :inert="loading"
          :aria-busy="loading"
          class="sl-table-region"
        >
          <el-table
            v-if="result?.items.length"
            :data="result.items"
            class="studio-table sl-overview-table sl-overview-has-rows"
            row-key="id"
          >
            <el-table-column label="店铺 / 站点" min-width="150" fixed
              ><template #default="{ row }"
                ><button
                  class="sl-row-action sl-shop-entry"
                  @click="go('detail', row.id)"
                >
                  <span class="sl-strong">{{ row.name }}</span>
                  <span class="sl-muted">{{
                    row.marketplace_label || "站点未记录"
                  }}</span>
                </button></template
              ></el-table-column
            >
            <el-table-column label="负责人" min-width="110"
              ><template #default="{ row }">{{
                row.owner_name ||
                (row.owner_user_id ? `用户 ${row.owner_user_id}` : "未分配")
              }}</template></el-table-column
            >
            <el-table-column label="内部阶段" min-width="130"
              ><template #default="{ row }"
                ><StatusBadge :tone="tone(row.stage)">{{
                  label(row.stage)
                }}</StatusBadge></template
              ></el-table-column
            >
            <el-table-column label="状态与授权" min-width="175"
              ><template #default="{ row }"
                ><div v-if="recordedAccountStatus(row.account_status)">
                  亚马逊账号：{{ recordedAccountStatus(row.account_status) }}
                </div>
                <div class="sl-muted">
                  <el-tooltip
                    :content="sourceText(row.erp_authorization)"
                    placement="top"
                    ><span
                      >ERP：{{
                        row.erp_authorization?.value || label(row.sync_status)
                      }}<template
                        v-if="
                          row.erp_authorization &&
                          row.erp_authorization.quality !== 'OK'
                        "
                      >
                        · {{ label(row.erp_authorization.quality) }}</template
                      ></span
                    ></el-tooltip
                  >
                </div></template
              ></el-table-column
            >
            <el-table-column label="链接数" align="right" min-width="110"
              ><template #default="{ row }"
                ><el-tooltip :content="sourceText(row.snapshot?.listing_count)"
                  ><span>{{
                    numberText(row.snapshot?.listing_count?.value)
                  }}</span></el-tooltip
                ></template
              ></el-table-column
            >
            <el-table-column label="FBA可售" align="right" min-width="110"
              ><template #default="{ row }"
                ><el-tooltip :content="sourceText(row.snapshot?.fba_available)"
                  ><span>{{
                    numberText(row.snapshot?.fba_available?.value)
                  }}</span></el-tooltip
                ></template
              ></el-table-column
            >
            <el-table-column label="当前事项" min-width="180"
              ><template #default="{ row }"
                ><span v-if="!row.todos?.length" class="sl-muted">{{
                  filters.monitoring === "removed"
                    ? "历史档案"
                    : "暂无已登记待办"
                }}</span>
                <div
                  v-for="todo in row.todos?.slice(0, 2)"
                  :key="todo.id || todo.type"
                  class="sl-todo-action"
                >
                  <span>{{ todoLabel(todo) }}</span>
                  <button class="sl-row-action" @click="openTodo(row, todo)">
                    {{ todoAction(todo) }}
                  </button>
                </div>
                <button
                  v-if="row.todos?.length > 2"
                  class="sl-row-action"
                  @click="go('detail', row.id)"
                >
                  还有 {{ row.todos.length - 2 }} 项
                </button></template
              ></el-table-column
            >
            <el-table-column
              label="操作"
              :min-width="canManage ? 235 : 190"
              fixed="right"
              ><template #default="{ row }"
                ><button
                  v-if="row.monitored !== false"
                  class="sl-row-action"
                  @click="go('cycle', row.id)"
                >
                  经营周期</button
                ><button
                  class="sl-row-action"
                  @click="
                    go(
                      row.monitored !== false && row.stage === 'NURTURING'
                        ? 'nurture'
                        : 'detail',
                      row.id
                    )
                  "
                >
                  {{
                    row.monitored !== false && row.stage === "NURTURING"
                      ? "养店记录"
                      : "查看详情"
                  }}
                </button>
                <MonitoringAction
                  v-if="canManage"
                  :shop="row"
                  inline
                  @refresh="reloadAfterMonitoringChange" /></template
            ></el-table-column>
          </el-table>
          <p v-else-if="loading" class="sl-empty" role="status">正在加载店铺…</p>
          <EmptyState v-else size="compact" title="暂无数据" />
          <OverviewMobileList
            v-if="result?.items.length"
            :items="result.items"
            :can-manage="canManage"
            @navigate="go"
            @todo="openTodo"
            @refresh="reloadAfterMonitoringChange"
          />
          <p v-if="result?.items.length" class="sl-caption sl-pad">
            链接数为当前目录数量，包含父体；FBA可售单位为件。「—」表示缺少数据，真实零值显示
            0；数据截至时间可在店铺概览查看。
          </p>
        </div>
        <template v-if="result && result.total > appliedFilters.size" #footer
          ><el-pagination
            :current-page="appliedFilters.page"
            :page-size="appliedFilters.size"
            :total="result.total"
            layout="prev, pager, next, total"
            :disabled="loading"
            @update:current-page="changePage"
        /></template>
      </SectionCard>
    </div>
    <el-dialog
      v-if="canManage"
      v-model="bulkOpen"
      title="批量接入已有亚马逊店铺"
      width="min(540px, 94vw)"
      :close-on-click-modal="false"
      :close-on-press-escape="!bulkSaving"
      :show-close="!bulkSaving"
    >
      <div class="sl-bulk-body">
        <p>
          仅显示你有权管理、状态正常且尚未接入的亚马逊店铺。{{
            hasFilters ? "本次接入不受总览筛选条件限制。" : ""
          }}
        </p>
        <p v-if="bulkBusy || bulkSaving" role="status">
          {{ bulkSaving ? "正在接入店铺…" : "正在查询可接入的店铺…" }}
        </p>
        <p v-if="bulkError" class="sl-error" role="alert">{{ bulkError }}</p>
        <template v-if="bulkPlan">
          <p v-if="!bulkPlan.stores.length">
            {{
              bulkPlan.needs_review.length
                ? "本次可直接接入 0 家，请先核对下方同名申请。"
                : "没有待接入的已有店铺。"
            }}
          </p>
          <section v-else>
            <p>默认全选。取消勾选可跳过本次，搜索只筛选显示的店铺。</p>
            <el-input
              v-model="bulkSearch"
              clearable
              placeholder="搜索待接入店铺"
              aria-label="搜索待接入店铺"
            />
            <div class="sl-bulk-selection">
              <strong
                >已选 {{ selectedStoreIds.length }} /
                {{ bulkPlan.stores.length }} 家</strong
              >
              <el-button
                text
                :disabled="bulkSaving"
                @click="selectedStoreIds = bulkPlan.stores.map(s => s.id)"
                >选择全部 {{ bulkPlan.stores.length }} 家</el-button
              >
              <el-button
                text
                :disabled="bulkSaving"
                @click="selectedStoreIds = []"
                >取消全部勾选</el-button
              >
            </div>
            <el-checkbox-group
              v-model="selectedStoreIds"
              class="sl-bulk-names"
              aria-label="待接入名单"
              :disabled="bulkSaving"
            >
              <el-checkbox
                v-for="s in visibleCandidates"
                :key="s.id"
                :value="s.id"
                >{{ s.name }}</el-checkbox
              >
            </el-checkbox-group>
            <p v-if="!visibleCandidates.length">
              没有匹配的店铺。清除搜索可查看全部。
            </p>
          </section>
          <section v-if="bulkPlan.needs_review.length">
            <strong>{{ bulkPlan.needs_review.length }} 家需核对同名申请</strong>
            <p>这些店铺不会在本次接入。点店名查找原申请档案。</p>
            <div class="sl-bulk-review">
              <el-button
                v-for="(name, i) in bulkPlan.needs_review"
                :key="i"
                class="studio-ghost"
                :disabled="bulkSaving"
                @click="findApplication(name)"
                >{{ name }}</el-button
              >
            </div>
          </section>
          <p v-if="bulkPlan.stores.length" class="sl-bulk-note">
            接入后直接显示「经营中」。系统会自动匹配店铺编号（SID）。
            匹配成功并同步后可查看商品链接和库存。已有店铺不生成养店任务。
          </p>
        </template>
      </div>
      <template #footer>
        <div v-if="skippedStores.length" class="sl-bulk-skipped">
          <strong>本次跳过 {{ skippedStores.length }} 家</strong>
          <details v-if="skippedStores.length > 3">
            <summary>查看跳过名单</summary>
            <ul class="sl-bulk-review">
              <li v-for="store in skippedStores" :key="store.id">
                {{ store.name }}
              </li>
            </ul>
          </details>
          <div v-else class="sl-bulk-review">
            <el-button
              v-for="store in skippedStores"
              :key="store.id"
              class="studio-ghost"
              :disabled="bulkSaving"
              @click="selectedStoreIds.push(store.id)"
              >重新选入 {{ store.name }}</el-button
            >
          </div>
        </div>
        <el-button
          class="studio-ghost"
          :disabled="bulkSaving"
          @click="bulkOpen = false"
          >关闭</el-button
        >
        <el-button
          v-if="bulkError"
          class="studio-primary"
          :disabled="bulkSaving"
          @click="openBulk"
          >重新预览</el-button
        >
        <el-button
          v-else-if="bulkPlan?.stores.length"
          class="studio-primary"
          :loading="bulkSaving"
          :disabled="!selectedStoreIds.length"
          @click="confirmBulk"
          >确认接入 {{ selectedStoreIds.length }} 家</el-button
        >
      </template>
    </el-dialog>
    <StoreDetail
      v-if="activeView === 'detail' && shopId"
      :shop-id="shopId"
      :request-binding="bindingTarget === shopId"
      @binding-handled="bindingTarget = ''"
      @identity-confirmed="removeReviewed"
      @navigate="go"
      @back="
        go('overview');
        load();
      "
    />
    <OperatingCycle
      v-if="activeView === 'cycle'"
      :shop-id="shopId"
      @select-shop="id => go('cycle', id)"
    />
    <NurturePanel
      v-if="activeView === 'nurture'"
      :shop-id="shopId"
      @select-shop="id => go('nurture', id)"
    />
    <ExpensePanel
      v-if="activeView === 'expenses' || activeView === 'expense-new'"
      :shop-id="shopId"
      :start-new="view === 'expense-new'"
      :preferred-category="
        route.query.flow === 'EXPENSE' ? 'CREDIT_CARD_TOPUP' : undefined
      "
      @close-new="view = 'expenses'"
    />
    <StoreApprovalsHub
      v-if="activeView === 'approvals'"
      :flow="String(route.query.flow || '')"
      :shop-id="shopId"
      @select="flow => router.replace({ query: { ...route.query, flow } })"
      @topup="go('expense-new', shopId, 'EXPENSE')"
    />
    <el-drawer
      v-if="activeView"
      v-model="createOpen"
      :title="createMode === 'existing' ? '接入已有店铺' : '登记新店申请'"
      class="studio-drawer"
      size="min(540px, calc(100vw - 24px))"
      append-to-body
      :close-on-click-modal="false"
      :close-on-press-escape="!creating"
      :show-close="!creating"
    >
      <div class="store-lifecycle sl-stack">
        <NoticeBar
          :title="
            createMode === 'existing'
              ? '关联门户已有的店铺'
              : '在门户登记新店需求'
          "
          :description="
            createMode === 'existing'
              ? '从你有权限管理的亚马逊店铺中选择一家。接入后可在这里查看经营记录。'
              : '此处只保存档案；需要申请店铺时，可到「店铺审批」发起。关联正式店铺前，档案仅你和授权管理者可见。'
          "
          tone="info"
        />
        <SegmentedControl
          v-if="canManage"
          v-model="createMode"
          :options="[
            { label: '新店申请档案', value: 'temporary' },
            { label: '接入现有店铺', value: 'existing' }
          ]"
          aria-label="建档方式"
        /><el-form
          ref="createForm"
          :model="form"
          :rules="createRules"
          label-position="top"
        >
          <el-form-item
            v-if="canManage && createMode === 'existing'"
            label="已有店铺"
            prop="storeId"
          >
            <el-select
              v-model="form.storeId"
              filterable
              remote
              :remote-method="query => (storeQuery = query)"
              placeholder="搜索尚未建档的授权亚马逊店铺"
              ><el-option
                v-for="store in storeOptions"
                :key="store.id"
                :value="store.id"
                :label="`${store.name} · ${store.marketplace_label || '站点未记录'}`" /></el-select
          ></el-form-item>
          <el-form-item
            v-if="createMode === 'temporary'"
            label="店铺名称"
            prop="name"
            ><el-input
              v-model="form.name"
              placeholder="例如 DEMO-E216-AU"
              maxlength="120" /></el-form-item
          ><el-form-item
            v-if="createMode === 'temporary'"
            label="国家站点"
            prop="region"
            ><el-input
              v-model="form.region"
              placeholder="例如 AU / UK"
              maxlength="20" /></el-form-item
          ><el-form-item label="建档说明" prop="reason"
            ><el-input
              v-model="form.reason"
              type="textarea"
              placeholder="填写店铺需求审批编号，或说明本次建档的原因。"
              maxlength="500"
              show-word-limit /></el-form-item
        ></el-form>
        <p v-if="createError" class="sl-error" role="alert">
          {{ createError }}
        </p>
      </div>
      <template #footer
        ><el-button
          class="studio-ghost"
          :disabled="creating"
          @click="createOpen = false"
          >取消</el-button
        ><el-button
          class="studio-primary"
          :loading="creating"
          @click="saveNew"
          >{{
            createMode === "existing" ? "接入店铺" : "保存新店档案"
          }}</el-button
        ></template
      >
    </el-drawer>
  </div>
</template>

<style scoped>
.sl-identity-review {
  font-size: var(--text-reading);
}
.sl-identity-review summary {
  cursor: pointer;
}
.sl-identity-review ul {
  max-height: 35vh;
  overflow: auto;
  padding: 0;
}
.sl-bulk-body {
  display: grid;
  gap: 12px;
  font-size: var(--text-reading);
  color: var(--ink-body);
}
.sl-bulk-selection {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}
.sl-bulk-skipped {
  margin-bottom: 12px;
  text-align: start;
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}
.sl-bulk-skipped strong {
  margin-inline-end: 8px;
}
.sl-bulk-skipped summary {
  cursor: pointer;
}
.sl-bulk-skipped ul {
  list-style: none;
  padding: 0;
}
.sl-bulk-selection .el-button,
.sl-bulk-names .el-checkbox {
  margin: 0;
}
.sl-bulk-names,
.sl-bulk-review {
  max-height: 30vh;
  overflow: auto;
  overflow-wrap: anywhere;
}
.sl-bulk-names {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 120px), 1fr));
  gap: 4px 12px;
  margin-top: 8px;
  list-style: none;
}
.sl-bulk-review {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.sl-bulk-review .el-button {
  margin: 0;
}
.sl-bulk-note {
  color: var(--ink-muted);
}
</style>

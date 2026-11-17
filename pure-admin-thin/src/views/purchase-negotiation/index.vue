<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import PageHeader from "@/components/portal/PageHeader.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import AllData from "./AllData.vue";
import CollaborationWorkbench from "./CollaborationWorkbench.vue";
import {
  collaborationContext,
  collaborationProgress
} from "@/api/purchase-collaboration";

defineOptions({ name: "PurchaseNegotiation" });
const route = useRoute();
const router = useRouter();
type View = "discover" | "watchlist" | "tasks" | "all";
const supportedViews: View[] = ["discover", "watchlist", "tasks", "all"];
const workflowVersion = ref(0);
const routeReady = computed(() =>
  supportedViews.includes(route.query.view as View)
);
function normalizedQuery() {
  const query = { ...route.query };
  if (!supportedViews.includes(query.view as View)) {
    const legacy = query.view === "analysis" || query.view === "advice";
    query.view = "discover";
    if (legacy && !query.keyword && typeof query.sku === "string")
      query.keyword = query.sku;
    if (legacy && query.group === "all") query.group = "jingpu";
  }
  return query;
}
const canParticipate = ref(false);
const attentionCount = ref<number>();
const watchlistReturn = ref<View>("discover");
const watchlistChanged = ref(false);
const pageView = computed<View>({
  get: () =>
    route.query.view === "all"
      ? "all"
      : route.query.view === "watchlist"
        ? "watchlist"
        : route.query.view === "tasks"
          ? "tasks"
          : "discover",
  set: view => {
    const target = instance(view);
    const filters = target?.filters || current.value?.filters;
    const query = { ...route.query };
    for (const key of ["start", "end", "date_basis", "keyword", "group"])
      if (filters?.[key] != null) query[key] = String(filters[key]);
    void router.replace({ query: { ...query, view } });
  }
});
const initialQuery = Object.fromEntries(
  Object.entries(normalizedQuery()).filter(
    (entry): entry is [string, string] => typeof entry[1] === "string"
  )
);
const visited = ref({
  discover: pageView.value === "discover",
  tasks: pageView.value === "tasks",
  watchlist: pageView.value === "watchlist",
  all: pageView.value === "all"
});
const allQuery = ref<Record<string, string | number>>(initialQuery);
const all = ref<InstanceType<typeof AllData>>();
const collaboration = ref<InstanceType<typeof CollaborationWorkbench>>();
const instance = (view: View) =>
  view === "all" ? all.value : collaboration.value;
const current = computed(() => instance(pageView.value));
const navigationView = computed<View>({
  get: () =>
    pageView.value === "watchlist" ? watchlistReturn.value : pageView.value,
  set: value => (pageView.value = value)
});
const watchlistOpen = computed({
  get: () => pageView.value === "watchlist",
  set: value => {
    if (!value) pageView.value = watchlistReturn.value;
  }
});
const collaborationMode = ref<"discover" | "tasks" | "watchlist">(
  pageView.value === "tasks" ? "tasks" : "discover"
);
const tabs = [
  { label: "量价选品", value: "discover" },
  { label: "我的议价", value: "tasks" },
  { label: "全部数据", value: "all" }
];
function roleChanged(value: boolean) {
  attentionCount.value = undefined;
  canParticipate.value = value;
  if (!value && pageView.value === "watchlist") pageView.value = "tasks";
}
// A direct link to all-data must not hide the user's cross-warehouse worklist.
onMounted(async () => {
  if (pageView.value !== "all") return;
  try {
    const context = await collaborationContext();
    if (collaboration.value) return;
    canParticipate.value = context.can_start;
    if (context.can_start) {
      const progress = await collaborationProgress({ skus: "[]" });
      if (!collaboration.value) attentionCount.value = progress.attention_count;
    }
  } catch {
    // Unknown remains a dash; the worklist performs its own authorized read.
    attentionCount.value = undefined;
  }
});
watch(pageView, (view, previous) => {
  if (view === "watchlist" && previous !== "watchlist")
    watchlistReturn.value = previous;
  if (view === "tasks" || view === "discover") collaborationMode.value = view;
  if (!visited.value[view]) {
    const from = instance(previous);
    const inherited = { ...initialQuery, ...from?.filters };
    if (view === "all") allQuery.value = inherited;
    visited.value[view] = true;
  }
});
function watchlistClosed() {
  if (watchlistChanged.value) void collaboration.value?.refresh();
  watchlistChanged.value = false;
}
// Retired links enter the current workflow without mounting old readers or
// generators. Canonical URLs also keep usage receipts on the actual view.
watch(
  () => route.query.view,
  value => {
    if (!supportedViews.includes(value as View)) {
      // A legacy deep link can arrive while this Vue page is already mounted.
      // Recreate only on this explicit old-link transition so route filters
      // take effect; ordinary tab changes retain ongoing work and selections.
      workflowVersion.value++;
      void router.replace({ query: normalizedQuery() });
    }
  },
  { immediate: true }
);
</script>
<template>
  <div class="negotiation-workspace">
    <PageHeader
      class="negotiation-page-header"
      title="采购议价"
      heading-tag="h1"
      :subtitle="
        pageView === 'discover'
          ? '看采购量与单价变化，选出值得谈的商品'
          : pageView === 'watchlist'
            ? '仅本人可见的关注清单，决定后由本人发起议价'
            : pageView === 'tasks'
              ? '本人发起、沟通、报价与下一次跟进'
              : '完整采购明细、产品与供应商汇总查询'
      "
    >
      <el-button
        v-if="canParticipate"
        class="studio-primary attention-entry"
        aria-haspopup="dialog"
        :aria-expanded="watchlistOpen"
        @click="pageView = 'watchlist'"
        >我的关注待办（{{ attentionCount ?? "—" }}）</el-button
      >
      <SegmentedControl
        v-model="navigationView"
        :options="tabs"
        aria-label="采购议价页面"
      />
      <el-button
        v-if="pageView === 'all'"
        :loading="all?.downloading"
        :disabled="!all?.ready"
        @click="all?.download('all')"
        >下载全部数据（四仓）</el-button
      >
    </PageHeader>
    <CollaborationWorkbench
      v-if="
        routeReady && (visited.discover || visited.tasks || visited.watchlist)
      "
      v-show="
        pageView === 'discover' ||
        pageView === 'tasks' ||
        pageView === 'watchlist'
      "
      ref="collaboration"
      :key="workflowVersion"
      :mode="collaborationMode"
      :active="pageView === 'discover' || pageView === 'tasks'"
      @tasks="pageView = 'tasks'"
      @role="roleChanged"
      @attention-count="attentionCount = $event"
    />
    <el-dialog
      v-model="watchlistOpen"
      title="我的关注待办 · 全部仓库"
      class="studio-dialog negotiation-watchlist-panel"
      width="min(1450px, calc(100vw - 24px))"
      top="8vh"
      append-to-body
      destroy-on-close
      :close-on-click-modal="false"
      @closed="watchlistClosed"
    >
      <CollaborationWorkbench
        v-if="canParticipate"
        mode="watchlist"
        embedded
        :preview-user-id="collaboration?.previewUserId"
        @attention-count="attentionCount = $event"
        @changed="watchlistChanged = true"
        @tasks="pageView = 'tasks'"
      />
    </el-dialog>
    <AllData
      v-if="routeReady && visited.all"
      v-show="pageView === 'all'"
      ref="all"
      :initial-query="allQuery"
      class="motion-settle"
    />
  </div>
</template>
<style scoped>
.negotiation-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  min-width: 0;
  font-variant-numeric: tabular-nums;
}
.negotiation-workspace :deep(.portal-page-header) {
  margin-bottom: 0;
}
.negotiation-page-header {
  position: sticky;
  top: 8px;
  z-index: 10;
  align-self: start;
  background-color: var(--surface-panel);
}
.attention-entry {
  min-height: 36px;
  margin-right: 8px;
}
/* Keep business pagination outside the shell's bottom-right floating controls. */
@media (min-width: 640px) {
  .negotiation-workspace :deep(.list-footer),
  .negotiation-workspace :deep(.pagination) {
    padding-inline-end: 96px;
  }
}
@media (max-width: 640px) {
  .negotiation-workspace {
    padding-bottom: calc(96px + env(safe-area-inset-bottom, 0px));
  }
  .negotiation-page-header :deep(.pph-sub) {
    display: none;
  }
  .negotiation-page-header :deep(.pph-titles) {
    flex: 1 1 auto;
  }
  .negotiation-page-header :deep(.pph-actions) {
    display: contents;
  }
  .attention-entry {
    min-height: 40px;
    margin-right: 0;
  }
  .negotiation-workspace :deep(.pph-actions) {
    flex-wrap: wrap;
    max-width: 100%;
    margin-left: 0;
  }
}
</style>

<style src="./interaction-affordances.css"></style>

<style>
.negotiation-watchlist-panel .el-dialog__body {
  max-height: calc(84dvh - 80px);
  overflow-y: auto;
}
</style>

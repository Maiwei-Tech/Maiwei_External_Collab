<script setup lang="ts">
import {
  computed,
  ref,
  watch,
  onMounted,
  onBeforeUnmount,
  onActivated,
  onDeactivated
} from "vue";
import { useRoute, useRouter } from "vue-router";
import { getToken } from "@/utils/auth";
import { fetchMyTagNames } from "@/api/ops-terminal";
import { weeklyCache } from "./weeklyCache";
import { ElMessage, ElMessageBox } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import WeeklyBatchReview from "./components/WeeklyBatchReview.vue";
import {
  fetchFocusQueue,
  fetchFocusRank,
  saveFocusReview,
  generateFocusWeek,
  type FocusRank,
  type FocusState,
  type FocusQueue,
  type FocusChild,
  type FocusListing
} from "@/api/weekly-focus";

defineOptions({ name: "AmzRestockWorkbench" });
const router = useRouter();
const route = useRoute();
const entryPath = route.path;
const isPreview = entryPath === "/ops-terminal/weekly-preview";
const isCurrentPage = () => route.path === entryPath;
const state = ref<FocusState>("pending");
const grades = ref<string[]>([]);
const search = ref("");
const page = ref(1);
const shop = ref("all");
const operator = ref("all");
const team = ref("all");
const tag = ref("");
const tagOptions = ref<string[]>([]);
const tagError = ref("");
const scopeOptions = ref<FocusQueue["scopeOptions"]>([]);
const teamOptions = computed(() =>
  [...new Set(scopeOptions.value.map(r => r.team).filter(Boolean))].sort()
);
const shopOptions = computed(() =>
  [
    ...new Set(
      scopeOptions.value
        .filter(
          r =>
            (team.value === "all" || r.team === team.value) &&
            (operator.value === "all" || r.operator === operator.value)
        )
        .map(r => r.shop)
        .filter(Boolean)
    )
  ].sort()
);
const operatorOptions = computed(() =>
  [
    ...new Set(
      scopeOptions.value
        .filter(
          r =>
            (team.value === "all" || r.team === team.value) &&
            (shop.value === "all" || r.shop === shop.value)
        )
        .map(r => r.operator)
        .filter(Boolean)
    )
  ].sort()
);
function restoreQuery() {
  const value =
    route.query.state === "blocked"
      ? "pool"
      : String(route.query.state || "pending");
  state.value = ["pending", "review", "tracking", "pool"].includes(value)
    ? (value as FocusState)
    : "pending";
  grades.value = String(route.query.grade || "")
    .split(",")
    .filter(g => g && g !== "all");
  search.value = String(route.query.search || "");
  shop.value = String(route.query.shop || "all");
  operator.value = String(route.query.operator || "all");
  team.value = String(route.query.team || "all");
  tag.value = String(route.query.tag || "");
  const parsed = Number(route.query.page || 1);
  page.value = Number.isSafeInteger(parsed) && parsed > 0 ? parsed : 1;
}
restoreQuery();
const data = ref<FocusQueue | null>(null);
const busy = ref(false);
const error = ref("");
const reviewing = ref(false);
const batchBusy = ref(false);
const generating = ref(false);
const generationNotice = ref("");
const catalogRanks = ref<Record<string, FocusRank>>({});
const rankKey = (row: FocusListing) => `${row.sid}:${row.listingAsin}`;
let request: AbortController | undefined;
let generation = 0;
const cards: { key: FocusState; label: string; caption: string }[] = [
  {
    key: "pending",
    label: "本周重点",
    caption: "每周重点推广5个、重点整改5个 · 跟踪14天"
  },
  {
    key: "review",
    label: "到期复盘",
    caption: "处理周期已到，核对实际执行与成效"
  },
  { key: "tracking", label: "跟踪中", caption: "已处理，继续观察周期表现" },
  { key: "pool", label: "产品沉淀池", caption: "未入选产品 · 保留数据缺失提示" }
];
async function load(force = false) {
  request?.abort();
  request = new AbortController();
  const revision = ++generation;
  busy.value = true;
  error.value = "";
  data.value = null;
  catalogRanks.value = {};
  const token = getToken()?.accessToken || "";
  const params = {
    state: state.value,
    grade: grades.value.slice().sort().join(",") || "all",
    search: search.value,
    shop: shop.value,
    operator: operator.value,
    team: team.value,
    tag: tag.value,
    page: page.value,
    size: 25
  };
  const key = JSON.stringify(params);
  if (force) weeklyCache.clear();
  const cached = weeklyCache.get(token, key);
  if (cached) {
    data.value = cached;
    scopeOptions.value = cached.scopeOptions;
    busy.value = false;
    void loadRanks(cached.items, revision, token, request.signal);
    return;
  }
  try {
    const result = await fetchFocusQueue(params, request.signal);
    if (revision === generation && token === (getToken()?.accessToken || "")) {
      weeklyCache.set(token, key, result);
      data.value = result;
      scopeOptions.value = result.scopeOptions;
      void loadRanks(result.items, revision, token, request.signal);
    }
  } catch (err: any) {
    if (revision === generation && !request.signal.aborted)
      error.value = err?.response?.data?.detail || "周重点读取失败，请重试。";
  } finally {
    if (revision === generation) busy.value = false;
  }
}
async function loadRanks(
  rows: FocusListing[],
  revision: number,
  token: string,
  signal: AbortSignal
) {
  // Visible rows only, serial requests; ranking never blocks the primary queue.
  for (const row of rows.filter(row => !row.metrics.rank)) {
    if (
      signal.aborted ||
      revision !== generation ||
      token !== (getToken()?.accessToken || "")
    )
      return;
    try {
      const result = await fetchFocusRank(row.sid, row.listingAsin, signal);
      if (revision === generation && token === (getToken()?.accessToken || ""))
        catalogRanks.value[rankKey(row)] = result;
    } catch (err: any) {
      if (
        signal.aborted ||
        revision !== generation ||
        token !== (getToken()?.accessToken || "")
      )
        return;
      catalogRanks.value[rankKey(row)] = {
        ranks: [],
        source: "unavailable",
        asOf: "",
        reason: err?.response?.data?.detail || "官方排名读取失败，可刷新重试"
      };
    }
  }
}
function navigate() {
  router.replace({
    path: route.path,
    query: {
      state: state.value,
      shop: shop.value,
      operator: operator.value,
      team: team.value,
      tag: tag.value || undefined,
      grade: grades.value.join(",") || undefined,
      search: search.value || undefined,
      page: String(page.value)
    }
  });
}
function filter() {
  page.value = 1;
  navigate();
}
function scopeChanged(field: "team" | "shop" | "operator") {
  if (field === "team") {
    shop.value = "all";
    operator.value = "all";
  }
  if (field === "shop" && !operatorOptions.value.includes(operator.value))
    operator.value = "all";
  if (field === "operator" && !shopOptions.value.includes(shop.value))
    shop.value = "all";
  filter();
}
function analyze(child: FocusChild) {
  router.push({
    path: "/ops-terminal/product",
    query: {
      sid: child.sid,
      asin: child.asin,
      sellerSku: child.sellerSku,
      localSku: child.localSku,
      shop: child.shop,
      returnPath: route.path,
      returnState: state.value,
      returnGrade: grades.value.join(","),
      returnShop: shop.value,
      returnOperator: operator.value,
      returnTeam: team.value,
      returnTag: tag.value,
      returnSearch: search.value,
      returnPage: String(page.value)
    }
  });
}
function selectState(value: FocusState) {
  state.value = value;
  filter();
}
async function generateWeek() {
  if (generating.value) return;
  generating.value = true;
  const token = getToken()?.accessToken || "";
  try {
    await ElMessageBox.confirm(
      "按本人完整负责范围核验数据，每周重点推广、重点整改各最多5个，每个跟踪14天。不受当前筛选影响；保留已选记录。只记录内部周名单，不执行采购、发货或广告操作。",
      "生成我的本周重点",
      { confirmButtonText: "确认生成", cancelButtonText: "取消" }
    );
    if (!isCurrentPage() || token !== (getToken()?.accessToken || "")) return;
    generationNotice.value =
      "正在核验本人完整范围，首次生成可能较慢，请勿重复提交。";
    const result = await generateFocusWeek();
    weeklyCache.clear();
    if (isCurrentPage() && token === (getToken()?.accessToken || "")) {
      generationNotice.value = result.reused
        ? "已复用本周名单，没有重复分配。"
        : "本周名单已生成，未执行外部业务操作。";
      await load(true);
    }
  } catch (err: any) {
    if (
      err !== "cancel" &&
      err !== "close" &&
      token === (getToken()?.accessToken || "")
    )
      generationNotice.value =
        err?.response?.data?.detail ||
        "生成结果尚未确认；请求可能仍在处理，请稍后刷新核对名单，不要连续提交。";
  } finally {
    generating.value = false;
  }
}
async function review(row: FocusListing) {
  if (!row.canReview || !row.cycle || reviewing.value) return;
  const token = getToken()?.accessToken || "";
  reviewing.value = true;
  try {
    const { value } = await ElMessageBox.prompt(
      "记录本次分析结论、已做动作及后续观察点。这里只保存内部复盘，不执行采购、发货或广告操作。",
      "完成本次复盘",
      {
        inputType: "textarea",
        confirmButtonText: "确认保存",
        cancelButtonText: "取消",
        inputValidator: value =>
          (Boolean(value?.trim()) && value.trim().length <= 2000) ||
          "请填写 1–2000 字复盘说明"
      }
    );
    if (!isCurrentPage() || token !== (getToken()?.accessToken || "")) return;
    await saveFocusReview({
      week: row.cycle.weekStart,
      sid: row.sid,
      listing_asin: row.listingAsin,
      note: value.trim()
    });
    weeklyCache.clear();
    if (isCurrentPage() && token === (getToken()?.accessToken || "")) {
      ElMessage.success("内部复盘已保存");
      await load(true);
    }
  } catch (err: any) {
    if (err !== "cancel" && err !== "close")
      ElMessage.error(
        err?.response?.data?.detail || "保存结果未确认，请刷新核对后重试"
      );
  } finally {
    reviewing.value = false;
  }
}
watch(
  () => route.fullPath,
  () => {
    if (!isCurrentPage()) return;
    restoreQuery();
    void load();
  }
);
onMounted(() => {
  void load();
  const token = getToken()?.accessToken || "";
  void fetchMyTagNames()
    .then(result => {
      if (token === (getToken()?.accessToken || ""))
        tagOptions.value = result.tags;
    })
    .catch(() => {
      if (token === (getToken()?.accessToken || ""))
        tagError.value =
          "个人标签选项读取失败，请重新打开页面；其他筛选仍可使用。";
    });
});
function cancelReads() {
  generation++;
  request?.abort();
  busy.value = false;
}
onDeactivated(cancelReads);
onBeforeUnmount(cancelReads);
onActivated(() => {
  if (isCurrentPage() && !data.value && !busy.value) void load();
});
</script>

<template>
  <div class="weekly-focus" :inert="batchBusy || undefined">
    <PageHeader
      :title="isPreview ? '产品经营 · 周重点预览' : '产品经营'"
      :subtitle="
        isPreview ? '开发验收页' : '每周聚焦头尾 Listing · 两周处理周期'
      "
    >
      <el-button
        class="studio-primary"
        :loading="generating"
        @click="generateWeek"
        >补充我的本周重点</el-button
      >
      <el-button class="studio-ghost" :loading="busy" @click="load(true)"
        >刷新</el-button
      >
    </PageHeader>
    <div class="filters">
      <el-select
        v-model="tag"
        aria-label="我的标签"
        filterable
        clearable
        placeholder="全部个人标签"
        @change="filter"
      >
        <el-option
          v-for="value in tagOptions"
          :key="value"
          :label="value"
          :value="value"
        />
      </el-select>
      <el-select
        v-model="team"
        aria-label="小组"
        filterable
        @change="scopeChanged('team')"
      >
        <el-option label="全部小组" value="all" />
        <el-option
          v-for="value in teamOptions"
          :key="value"
          :label="value"
          :value="value"
        />
      </el-select>
      <el-select
        v-model="shop"
        aria-label="店铺"
        filterable
        @change="scopeChanged('shop')"
      >
        <el-option label="全部可见店铺" value="all" />
        <el-option
          v-for="value in shopOptions"
          :key="value"
          :label="
            data?.noDataShops?.includes(value)
              ? `${value}（暂无当前经营数据）`
              : value
          "
          :value="value"
        />
      </el-select>
      <el-select
        v-model="operator"
        aria-label="运营"
        filterable
        @change="scopeChanged('operator')"
      >
        <el-option label="全部运营" value="all" />
        <el-option
          v-for="value in operatorOptions"
          :key="value"
          :label="value"
          :value="value"
        />
      </el-select>
      <label for="focus-grade">经营等级</label>
      <el-select
        id="focus-grade"
        v-model="grades"
        multiple
        clearable
        filterable
        placeholder="全部等级"
        @change="filter"
      >
        <el-option
          v-for="grade in [
            'S',
            'A',
            'B',
            'C',
            'D',
            '新S',
            '新A',
            '新B',
            '新C',
            '新D',
            'NEW'
          ]"
          :key="grade"
          :value="grade"
          :label="grade"
        />
      </el-select>
      <el-input
        v-model="search"
        aria-label="搜索产品"
        placeholder="ASIN、SKU 或品名"
        clearable
        @keyup.enter="filter"
        @clear="filter"
      />
      <el-button class="studio-ghost" @click="filter">查询</el-button>
    </div>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <p v-if="tagError" role="alert" class="error">{{ tagError }}</p>
    <p v-if="generationNotice" role="status" class="notice">
      {{ generationNotice }}
    </p>
    <p class="notice">
      采购／发货是否已响应按已同步记录判断；同步可能延迟，执行前请核对实际单据，避免重复采购或发货。
    </p>
    <p
      v-if="
        data &&
        data.weeklyStatus.initializedOperators <
          data.weeklyStatus.mappedOperators
      "
      class="notice"
    >
      周名单由系统定时生成；当前已生成
      {{ data.weeklyStatus.initializedOperators }} /
      {{ data.weeklyStatus.mappedOperators }}
      位运营。未生成不代表没有待办，可手动补充本人名单。
    </p>
    <p v-if="data?.weeklyStatus.unmappedOperators" class="notice">
      有
      {{ data.weeklyStatus.unmappedOperators }}
      位运营归属待核实，暂不分配周名额。
    </p>
    <MetricGrid>
      <button
        v-for="card in cards"
        :key="card.key"
        class="state-card"
        :aria-pressed="state === card.key"
        @click="selectState(card.key)"
      >
        <MetricCard
          :label="card.label"
          :value="data?.stateCounts[card.key] ?? '—'"
          :caption="card.caption"
          :tone="state === card.key ? 'brand' : 'default'"
        />
      </button>
    </MetricGrid>
    <WeeklyBatchReview
      :rows="data?.items || []"
      :context="route.fullPath"
      :disabled="busy || reviewing"
      @busy="batchBusy = $event"
      @saved="load(true)"
    />
    <div v-loading="busy" class="queue" :inert="busy || undefined">
      <p v-if="!busy && !error && data?.items.length === 0" class="notice">
        当前筛选下暂无 Listing。
      </p>
      <article
        v-for="row in data?.items || []"
        :key="`${row.sid}:${row.listingAsin}`"
        class="listing-row"
      >
        <div class="summary">
          <div>
            <strong>{{ row.children[0]?.name || row.listingAsin }}</strong>
            <p>
              {{ row.isParent ? "父 ASIN" : "ASIN" }} {{ row.listingAsin }} ·
              {{ row.children[0]?.shop }} · {{ row.operator || "归属待核实" }}
            </p>
          </div>
          <div>
            近 30 天销量<strong>{{ row.metrics.sales30d ?? "—" }} 件</strong>
          </div>
          <div>
            类目排名
            <template v-if="row.metrics.rank"
              ><strong>{{ row.metrics.rank.value }}</strong
              ><small>{{ row.metrics.rank.category }}</small></template
            >
            <template v-else-if="catalogRanks[rankKey(row)]?.ranks.length">
              <p
                v-for="rank in catalogRanks[rankKey(row)].ranks"
                :key="`${rank.kind}:${rank.category}`"
              >
                {{ rank.kind }} {{ rank.category
                }}<strong>{{ rank.value }}</strong>
              </p>
              <small
                >Amazon目录 ·
                {{ catalogRanks[rankKey(row)].asOf.slice(0, 10) }}</small
              >
            </template>
            <template v-else
              ><strong>—</strong
              ><small>{{
                catalogRanks[rankKey(row)]?.reason ||
                "正在补充当前ASIN官方排名…"
              }}</small></template
            >
          </div>
          <div>
            处理截止<strong>{{ row.cycle?.dueOn || "未入选" }}</strong>
            <small v-if="row.cycle"
              >{{ row.cycle.selectedOn }} 入选 ·
              {{
                row.cycle.daysRemaining > 0
                  ? `周期剩余 ${row.cycle.daysRemaining} 天`
                  : "周期已结束"
              }}</small
            >
          </div>
        </div>
        <p v-if="row.dataIncomplete" class="notice">
          数据待核实，不按完整父体数据判断。
        </p>
        <div v-if="row.focusEvidence?.priority" class="focus-reason">
          <strong>{{ row.focusEvidence.priority.action }}</strong>
          <span
            ><el-tag
              :type="
                row.focusEvidence.band === 'top'
                  ? 'success'
                  : row.focusEvidence.band === 'bottom'
                    ? 'warning'
                    : 'info'
              "
              >{{
                row.focusEvidence.band === "top"
                  ? "重点推广"
                  : row.focusEvidence.band === "bottom"
                    ? "重点整改"
                    : "周重点"
              }}</el-tag
            >
            · 机会估算 ¥{{
              row.focusEvidence.priority.opportunityCny.toFixed(2)
            }}</span
          >
          <p v-if="row.focusEvidence.priority.offer">
            建议对象：ASIN {{ row.focusEvidence.priority.offer.asin }} · Seller
            SKU {{ row.focusEvidence.priority.offer.sellerSku }}
          </p>
          <small v-if="row.focusEvidence.priority.sourceAsOf"
            >入选证据日期：{{
              row.focusEvidence.priority.sourceAsOf.slice(0, 10)
            }}
            · 执行前请核对最新状态</small
          >
          <details>
            <summary>查看入选依据与估算口径</summary>
            <p>{{ row.focusEvidence.priority.basis }}</p>
          </details>
        </div>
        <div v-if="row.focusEvidence?.review" class="review-record">
          <strong
            >已记录内部复盘 · {{ row.focusEvidence.review.reviewedOn }}</strong
          >
          <p>{{ row.focusEvidence.review.note }}</p>
          <small>该记录不代表采购、发货或广告已执行。</small>
        </div>
        <el-button
          v-if="row.canReview"
          class="studio-primary"
          :disabled="reviewing"
          @click="review(row)"
          >完成本次复盘</el-button
        >
        <details>
          <summary>查看 {{ row.children.length }} 个子体 / Offer</summary>
          <div
            v-for="child in row.children"
            :key="`${child.sid}:${child.asin}:${child.sellerSku}`"
            class="child"
          >
            <span
              >{{ child.asin }} · {{ child.sellerSku }} ·
              {{ child.grade || "等级未知" }}</span
            >
            <el-button text type="primary" @click="analyze(child)"
              >分析</el-button
            >
          </div>
        </details>
      </article>
      <el-pagination
        v-if="data"
        v-model:current-page="page"
        :page-size="25"
        :total="data.pagination.total"
        layout="prev, pager, next, total"
        @current-change="navigate"
      />
    </div>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.weekly-focus {
  padding: 0 24px 40px;
  --ink-body: var(--ink-strong);
  --ink-muted: var(--ink-strong);
  --ink-faint: var(--ink-strong);
  --el-text-color-regular: var(--ink-strong);
  --el-text-color-secondary: var(--ink-strong);
  --el-font-size-base: var(--el-font-size-medium);
  --el-font-size-small: var(--el-font-size-medium);
  color: var(--ink-strong);
  font-size: var(--el-font-size-medium);
}
.weekly-focus :deep(.pm-label),
.weekly-focus :deep(.pm-caption),
.weekly-focus :deep(.pph-sub),
.weekly-focus :deep(.el-checkbox__label) {
  font-size: var(--el-font-size-medium);
  color: var(--ink-strong);
}
.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 12px;
  padding: 10px 12px;
  margin: 0 0 10px;

  @include studio.card;
}
.filters .el-select,
.filters .el-input {
  flex: 1 1 150px;
  width: auto;
  min-width: 0;
}
.state-card {
  padding: 0;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
  border-radius: var(--radius-card);
}
.state-card :deep(.portal-metric) {
  height: 100%;
}
.state-card:hover :deep(.portal-metric) {
  border-color: color-mix(in srgb, var(--brand-600) 38%, var(--line));
}
.state-card[aria-pressed="true"] :deep(.portal-metric) {
  background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
  border-color: var(--brand-600);
}
.queue {
  margin-top: 10px;
  padding: 4px 16px 16px;
  min-height: 180px;

  @include studio.card-strong;
}
.listing-row {
  padding: 16px 0;
  border-bottom: 1px solid var(--line);
}
.summary {
  display: grid;
  grid-template-columns: minmax(0, 2fr) repeat(3, minmax(0, 1fr));
  gap: 16px;
}
.summary strong {
  display: block;
  color: var(--ink-strong);
}
p,
small {
  color: var(--ink-muted);
}
small {
  font-size: var(--el-font-size-medium);
}
.notice {
  padding: 10px 12px;
  margin: 0 0 10px;
  background: var(--surface-sunken);
  border-radius: var(--radius-control);
}
.error {
  color: var(--danger-ink);
}
.focus-reason,
.review-record {
  margin-top: 12px;
  padding: 12px;
  background: var(--surface-sunken);
  border-radius: var(--radius-control);
}
.focus-reason :deep(.el-tag) {
  --el-tag-font-size: var(--text-sm);
}
.focus-reason :deep(.el-tag--success) {
  --el-tag-text-color: var(--success-ink);
}
.focus-reason :deep(.el-tag--warning) {
  --el-tag-text-color: var(--warning-ink);
}
.focus-reason > span {
  display: block;
  margin-top: 8px;
}
.focus-reason p {
  overflow-wrap: anywhere;
}
.review-record p {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  margin: 8px 0;
}
.child {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 0;
  overflow-wrap: anywhere;
}
summary {
  cursor: pointer;
  padding: 12px 0;
}
@media (max-width: 700px) {
  .summary {
    grid-template-columns: 1fr 1fr;
  }
}
</style>

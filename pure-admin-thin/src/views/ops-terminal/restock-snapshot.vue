<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useUserStoreHook } from "@/store/modules/user";
import { createPublicationCursor } from "./publication-cursor";
import {
  getRestockSnapshotMetrics,
  type RestockSnapshotPage,
  type RestockSnapshotRisk
} from "@/api/restock-snapshot";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import {
  snapshotCount,
  snapshotDate,
  snapshotGeneratedAt,
  snapshotRiskOptions
} from "./restock-snapshot-metrics";

defineOptions({ name: "RestockSnapshot" });
const route = useRoute();
const router = useRouter();
const user = useUserStoreHook();
const publication = createPublicationCursor();
const publicationChanged = ref(false);
const data = ref<RestockSnapshotPage | null>(null);
const loading = ref(false);
const error = ref("");
let requestVersion = 0;
let controller: AbortController | null = null;
const date = computed(() => snapshotDate(route.query.date));
const risk = computed(
  () =>
    snapshotRiskOptions.find(item => item.risk === route.query.risk)?.risk ??
    "pending"
);
const page = computed(() => Math.max(1, Number(route.query.page) || 1));
const filterLabel = computed(
  () => snapshotRiskOptions.find(item => item.risk === risk.value)?.label
);
const unavailableDescription = computed(() => {
  if (data.value?.reason === "permission_denied")
    return "当前账号无备货快照访问权限";
  if (data.value?.reason === "scope_empty")
    return "当前账号没有可见的铺货店铺范围。";
  if (data.value?.reason === "no_snapshot")
    return "该日期没有可用快照；未用其他日期或当前库存代替。";
  return "数据源暂不可用，请重试；未将读取失败当成零或无快照。";
});
const metrics = computed(() =>
  snapshotRiskOptions.map(item => ({
    ...item,
    count: data.value?.available
      ? snapshotCount(data.value.summary?.[item.field])
      : "待核实"
  }))
);

async function load() {
  const version = ++requestVersion;
  controller?.abort();
  data.value = null;
  error.value = "";
  publicationChanged.value = false;
  loading.value = false;
  if (!date.value) {
    error.value = "缺少有效的备货快照日期，请从首页备货摘要重新进入。";
    return;
  }
  if (
    route.query.risk != null &&
    !snapshotRiskOptions.some(item => item.risk === route.query.risk)
  ) {
    error.value = "备货分类无效，请从首页备货摘要重新进入。";
    return;
  }
  controller = new AbortController();
  loading.value = true;
  try {
    const pin = publication.params(JSON.stringify([user.username, date.value]));
    const response: any = await getRestockSnapshotMetrics(
      {
        date: date.value,
        risk: risk.value,
        page: page.value,
        size: 25,
        publication_version: pin.publication_version
      },
      controller.signal
    );
    if (version !== requestVersion) return;
    const result: RestockSnapshotPage = response.data ?? response;
    if (result.available && result.snapshotDate !== date.value) {
      error.value = "返回数据与所选快照日期不一致，请重试。";
      return;
    }
    data.value = result;
    publication.accept(result);
  } catch (cause: any) {
    if (version !== requestVersion) return;
    publicationChanged.value = cause?.response?.status === 409;
    error.value = publicationChanged.value
      ? "备货快照已重新发布，请刷新后从第一页查看。"
      : cause?.response?.status === 403
        ? "当前账号没有访问该备货范围的权限。"
        : "读取备货快照失败，请重试。不会使用最新快照替代所选日期。";
  } finally {
    if (version === requestVersion) loading.value = false;
  }
}

function reloadPublication() {
  publication.reset();
  if (page.value !== 1) selectPage(1);
  else void load();
}

function selectRisk(value: RestockSnapshotRisk) {
  router.replace({
    path: route.path,
    query: { date: date.value, risk: value }
  });
}
function selectPage(value: number) {
  router.replace({
    path: route.path,
    query: { date: date.value, risk: risk.value, page: String(value) }
  });
}
function riskLabel(value: string) {
  return snapshotRiskOptions.find(item => item.risk === value)?.label ?? value;
}
function stockDays(value: number | null) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? `${value.toLocaleString("zh-CN", { maximumFractionDigits: 1 })} 天`
    : "无法估算";
}

watch(
  () => [user.username, route.query.date, route.query.risk, route.query.page],
  load,
  {
    immediate: true
  }
);
onBeforeUnmount(() => {
  requestVersion++;
  controller?.abort();
});
</script>

<template>
  <div class="snapshot-page">
    <PageHeader
      title="铺货备货快照"
      :subtitle="`快照日期 ${date || '待核实'} · 按当前账号权限 · 商品行口径`"
    >
      <el-button
        class="studio-ghost"
        :loading="loading"
        @click="reloadPublication"
        >刷新快照</el-button
      >
      <el-button class="studio-ghost" @click="router.push('/welcome')"
        >返回首页</el-button
      >
      <el-button
        class="studio-ghost"
        @click="router.push('/amz/restock-workbench')"
        >进入经营工作台</el-button
      >
    </PageHeader>
    <NoticeBar tone="info" title="历史快照只读核对">
      FBA 无可售是快照时点库存；现货不足 15 天仅含有货且日均与天数有效的商品。
      预计到货断层读取当时已保存的时间线，不代表实际已断货。
      子项可能交叉，不可相加；待核项不因天数为空而判为断货。
    </NoticeBar>
    <SectionCard v-if="error" title="快照暂不可用">
      <EmptyState size="compact" title="未能读取所选快照" :description="error">
        <el-button
          v-if="date"
          class="studio-ghost"
          @click="publicationChanged ? reloadPublication() : load()"
          >{{ publicationChanged ? "刷新快照" : "重试" }}</el-button
        >
      </EmptyState>
    </SectionCard>
    <SectionCard v-else-if="loading" title="读取备货快照中" aria-live="polite">
      <p class="snapshot-note">正在读取 {{ date }} 的铺货正式快照…</p>
    </SectionCard>
    <SectionCard v-else-if="!data?.available" title="未取得备货数据">
      <EmptyState
        size="compact"
        title="所选快照暂不可用"
        :description="unavailableDescription"
      >
        <el-button class="studio-ghost" @click="load">重试</el-button>
      </EmptyState>
    </SectionCard>
    <template v-else>
      <p v-if="!data.publicationVersion" class="snapshot-note">
        此快照尚未提供发布版本；翻页期间如有重新生成，请刷新后核对。
      </p>
      <p class="snapshot-note">
        {{ snapshotGeneratedAt(data) }} · 建议合计
        {{ snapshotCount(data.summary?.suggestedTotalQty) }} 件（全部快照）
      </p>
      <MetricGrid>
        <MetricCard
          v-for="metric in metrics"
          :key="metric.risk"
          :label="metric.label"
          :value="metric.count"
          unit="行"
          clickable
          :active="risk === metric.risk"
          @click="selectRisk(metric.risk)"
        />
      </MetricGrid>
      <SectionCard
        :title="`${filterLabel} · ${snapshotCount(data.pagination?.total)} 行`"
        subtitle="同一快照日期、同一分类；同店同 ASIN 的不同 Offer 保留为不同商品行。展开查看当时库存、建议与已保存的到货时间线。"
        flush
      >
        <el-table
          :data="data.rows"
          class="studio-table"
          row-key="id"
          empty-text="该日期、该分类下没有商品行"
        >
          <el-table-column type="expand">
            <template #default="{ row }">
              <div class="snapshot-evidence">
                <p>
                  生成时间 {{ row.generatedAt || "未记录" }} · 本地 SKU
                  {{ row.localSku || "未记录" }} · 运营
                  {{ row.operator || "未记录" }}
                </p>
                <p>
                  原系统建议 {{ snapshotCount(row.systemSuggestedTotalQty) }} 件
                  · 当前快照有效建议
                  {{ snapshotCount(row.suggestedTotalQty) }} 件<span
                    v-if="row.opsUpdatedAt"
                  >
                    · 运营更新 {{ row.opsUpdatedAt }}</span
                  >
                </p>
                <p v-if="row.timelineSource !== 'stored_snapshot'">
                  当时未保存到货时间线，不足以复核原预测。
                </p>
                <template v-else>
                  <p>
                    已存时间线：仅现货预计耗尽日
                    {{ row.timeline?.baseline?.stockoutDate || "未记录" }}
                  </p>
                  <p>
                    现有批次连续可售至
                    {{
                      row.timeline?.baseline?.continuousSellThroughDate ||
                      "未记录"
                    }}
                  </p>
                  <p>
                    最早供给日
                    {{ row.timeline?.baseline?.earliestSupplyEta || "未记录" }}
                  </p>
                  <p>
                    断层 {{ stockDays(row.timeline?.baseline?.gapDays) }} · 缺口
                    {{ snapshotCount(row.timeline?.baseline?.gapQty) }} 件
                  </p>
                  <el-table
                    :data="row.timeline?.baselineSupplies || []"
                    class="studio-table"
                    empty-text="当时未记录分批供给"
                  >
                    <el-table-column
                      prop="stage"
                      label="供给阶段"
                      min-width="120"
                    />
                    <el-table-column
                      prop="channel"
                      label="渠道"
                      min-width="100"
                    />
                    <el-table-column label="数量（件）" min-width="110"
                      ><template #default="scope">{{
                        snapshotCount(scope.row.qty)
                      }}</template></el-table-column
                    >
                    <el-table-column label="预计可售日期" min-width="180"
                      ><template #default="scope">{{
                        scope.row.eta || "交期待确认"
                      }}</template></el-table-column
                    >
                  </el-table>
                </template>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="shop" label="店铺" width="110" />
          <el-table-column
            prop="name"
            label="商品"
            min-width="180"
            show-overflow-tooltip
          />
          <el-table-column prop="asin" label="ASIN" width="125" />
          <el-table-column
            prop="sellerSku"
            label="Seller SKU"
            min-width="160"
            show-overflow-tooltip
          />
          <el-table-column label="FBA 可售（件）" width="140"
            ><template #default="{ row }">{{
              snapshotCount(row.fbaAvailable)
            }}</template></el-table-column
          >
          <el-table-column label="采用日均（件）" width="140"
            ><template #default="{ row }">{{
              snapshotCount(row.dailySales)
            }}</template></el-table-column
          >
          <el-table-column label="现货天数" width="120"
            ><template #default="{ row }">{{
              stockDays(row.stockDays)
            }}</template></el-table-column
          >
          <el-table-column label="建议（件）" width="110"
            ><template #default="{ row }">{{
              snapshotCount(row.suggestedTotalQty)
            }}</template></el-table-column
          >
          <el-table-column label="快照分类" min-width="230"
            ><template #default="{ row }">{{
              row.riskFlags?.map(riskLabel).join("、") || "无上述标签"
            }}</template></el-table-column
          >
        </el-table>
        <template #footer>
          <el-pagination
            :current-page="page"
            :page-size="25"
            :total="data.pagination?.total || 0"
            layout="prev, pager, next"
            @current-change="selectPage"
          />
        </template>
      </SectionCard>
    </template>
  </div>
</template>

<style scoped>
.snapshot-page {
  display: grid;
  gap: 16px;
  min-width: 0;
}
.snapshot-note,
.snapshot-evidence {
  margin: 0;
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}
.snapshot-evidence {
  padding: 12px 20px;
}
.snapshot-evidence p {
  margin: 0 0 8px;
}
</style>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import SimilarityCharts from "./SimilarityCharts.vue";
import ReferencePanel from "./ReferencePanel.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import {
  fetchSimilarity,
  fetchSimilarityGroup,
  scanSimilarityImages,
  type SimilarityReport,
  type SimilarityGroup
} from "@/api/company-insights";

const props = defineProps<{
  scope: { business: string; site: string; team: string };
}>();
const report = ref<SimilarityReport | null>(null);
const analysisView = ref("similarity");
const loading = ref(false);
const error = ref("");
const sameSite = ref("same");
const rankMode = ref("shops");
const kind = ref("candidate");
const sid = ref("");
const operator = ref("");
const developerId = ref("");
const focusedName = ref("");
const showRanking = ref(false);
const showEvidence = ref(false);
const showTools = ref(false);
const rankDetails = ref<HTMLDetailsElement>();
const evidenceDetails = ref<HTMLDetailsElement>();
const query = ref("");
const groupPage = ref(1);
const rankPage = ref(1);
const minimum = ref(5);
const selected = ref<SimilarityGroup | null>(null);
const detailPage = ref(1);
const detailLoading = ref(false);
const detailError = ref("");
const scanning = ref(false);
const continuous = ref(false);
const scanMessage = ref("");
let request = 0;
let detailRequest = 0;
let scanGeneration = 0;
const kinds = [
  { label: "不同SKU线索", value: "candidate" },
  { label: "同SKU跨店分销", value: "sku" },
  { label: "同销售ASIN", value: "asin" },
  { label: "同竞品ASIN", value: "competitor" },
  { label: "同图地址", value: "image" },
  { label: "图搜近似", value: "visual" }
];
const count = (v?: number) =>
  v == null ? "—" : new Intl.NumberFormat("zh-CN").format(v);
const percent = (v: number | null | undefined) =>
  v == null ? "—" : `${(v * 100).toFixed(1)}%`;
const ranks = computed(() =>
  (rankMode.value === "shops"
    ? (report.value?.shops ?? [])
    : rankMode.value === "operators"
      ? (report.value?.operators ?? [])
      : (report.value?.developers ?? [])
  ).filter(
    r =>
      r.products >= minimum.value &&
      JSON.stringify(r).toLowerCase().includes(query.value.trim().toLowerCase())
  )
);
const rankRows = computed(() =>
  ranks.value.slice((rankPage.value - 1) * 15, rankPage.value * 15)
);
const params = () => ({
  ...props.scope,
  same_site: sameSite.value === "same",
  sid: sid.value,
  operator: operator.value,
  developer_id: developerId.value,
  kind: kind.value,
  page: groupPage.value
});

async function load() {
  const id = ++request;
  ++detailRequest;
  selected.value = null;
  detailError.value = "";
  loading.value = true;
  error.value = "";
  report.value = null;
  try {
    const result = await fetchSimilarity(params());
    if (id === request) report.value = result;
  } catch {
    if (id === request)
      error.value =
        "雷同分析读取失败，请重试或缩小国家、小组范围。读取失败没有记为零。";
  } finally {
    if (id === request) loading.value = false;
  }
}
async function inspect(group: SimilarityGroup, page = 1) {
  const id = ++detailRequest;
  selected.value = group;
  detailPage.value = page;
  detailLoading.value = true;
  detailError.value = "";
  try {
    const result = await fetchSimilarityGroup({
      ...props.scope,
      same_site: sameSite.value === "same",
      group_id: group.id,
      page
    });
    if (id === detailRequest) selected.value = result;
  } catch {
    if (id === detailRequest) detailError.value = "这条证据暂不可读，请重试。";
  } finally {
    if (id === detailRequest) detailLoading.value = false;
  }
}
function filterStore(value: string) {
  ++detailRequest;
  sid.value = value;
  operator.value = "";
  developerId.value = "";
  focusedName.value = "";
  groupPage.value = 1;
  selected.value = null;
  showEvidence.value = true;
  void load().then(scrollEvidence);
}
function scrollEvidence() {
  void nextTick(() =>
    evidenceDetails.value?.scrollIntoView({ block: "start" })
  );
}
function openEvidence() {
  showEvidence.value = true;
  scrollEvidence();
}
function openRanking() {
  showRanking.value = true;
  void nextTick(() => rankDetails.value?.scrollIntoView({ block: "start" }));
}
async function drillRank(id: string, name: string) {
  ++detailRequest;
  sid.value = rankMode.value === "shops" ? id : "";
  operator.value = rankMode.value === "operators" ? name : "";
  developerId.value = rankMode.value === "developers" ? id : "";
  focusedName.value = name;
  groupPage.value = 1;
  selected.value = null;
  showEvidence.value = true;
  await load();
  scrollEvidence();
}
function clearFocus() {
  sid.value = "";
  operator.value = "";
  developerId.value = "";
  focusedName.value = "";
  groupPage.value = 1;
  selected.value = null;
  void load();
}
async function scan() {
  if (scanning.value) return;
  const generation = ++scanGeneration;
  const scope = { ...props.scope };
  scanning.value = true;
  scanMessage.value =
    "正在读取原图并识别，本批最多3款；关闭页面后不再开始下一批。";
  try {
    do {
      const result = await scanSimilarityImages(scope);
      if (generation !== scanGeneration) return;
      const failed = result.receipts.filter(r => r.status === "failed").length;
      scanMessage.value = result.receipts.length
        ? `本批完成 ${result.receipts.length - failed} 款，失败 ${failed} 款。${
            failed
              ? "失败SKU：" +
                result.receipts
                  .filter(r => r.status === "failed")
                  .map(r => r.sku)
                  .join("、") +
                "；源图或图搜服务需核对，5分钟后可重试。"
              : "识别记录已保存。"
          }`
        : "当前没有可开始的新图片；已有识别有效期1天，失败或执行中的任务暂不重复查询。";
      await load();
      if (
        !continuous.value ||
        !report.value ||
        error.value ||
        failed ||
        !result.receipts.length ||
        generation !== scanGeneration
      )
        break;
    } while (true);
  } catch {
    if (generation === scanGeneration)
      scanMessage.value =
        "本批结果暂未确认，请先刷新识别覆盖数；已完成的记录保留。";
  } finally {
    if (generation === scanGeneration) scanning.value = false;
  }
}
watch(
  () => [
    props.scope.business,
    props.scope.site,
    props.scope.team,
    sameSite.value
  ],
  () => {
    ++scanGeneration;
    ++detailRequest;
    scanning.value = false;
    scanMessage.value = "";
    selected.value = null;
    sid.value = "";
    operator.value = "";
    developerId.value = "";
    focusedName.value = "";
    showRanking.value = false;
    showEvidence.value = false;
    showTools.value = false;
    groupPage.value = 1;
    rankPage.value = 1;
    if (analysisView.value === "similarity") void load();
  },
  { immediate: true }
);
watch(analysisView, () => {
  ++scanGeneration;
  continuous.value = false;
  scanning.value = false;
  if (analysisView.value === "references") {
    ++request;
    report.value = null;
  } else void load();
});
watch([query, minimum, rankMode], () => {
  rankPage.value = 1;
});
watch(kind, () => {
  ++detailRequest;
  groupPage.value = 1;
  selected.value = null;
  void load();
});
onBeforeUnmount(() => {
  ++request;
  ++detailRequest;
  ++scanGeneration;
});
</script>

<template>
  <div class="similarity-workspace">
    <SegmentedControl
      v-model="analysisView"
      :options="[
        { label: '雷同概览', value: 'similarity' },
        { label: '引用与上架对照', value: 'references' }
      ]"
      aria-label="重复开品分析视角"
    />
    <ReferencePanel v-if="analysisView === 'references'" :scope="scope" />
    <div v-else class="similarity-panel">
      <div class="analysis-header">
        <div class="analysis-toolbar">
          <h2>公司内部重复开品</h2>
          <SegmentedControl
            v-model="sameSite"
            :options="[
              { label: '同国家比较', value: 'same' },
              { label: '包含跨国', value: 'all' }
            ]"
            aria-label="雷同比较范围"
          />
          <el-button class="studio-ghost" :loading="loading" @click="load"
            >刷新雷同分析</el-button
          >
        </div>
        <NoticeBar v-if="error" tone="danger" :title="error"
          ><template #actions
            ><el-button @click="load">重试</el-button></template
          ></NoticeBar
        >
        <el-skeleton v-if="loading && !report" :rows="3" animated />
      </div>

      <SimilarityCharts
        v-if="report"
        :report="report"
        v-model:mode="rankMode"
        :minimum="minimum"
        @choose="drillRank"
        @evidence="openEvidence"
        @ranking="openRanking"
      />
      <details
        v-if="report"
        ref="rankDetails"
        class="drilldown"
        :open="showRanking"
        @toggle="showRanking = ($event.target as HTMLDetailsElement).open"
      >
        <summary>展开排行明细 · {{ ranks.length }} 个对象</summary>
        <SectionCard
          v-if="report"
          title="哪里重复最多"
          subtitle="按已发现线索率排序；同时展示款数和分母，少量商品的高比例需要结合样本量看。"
          flush
        >
          <template #extra
            ><SegmentedControl
              v-model="rankMode"
              :options="[
                { label: '店铺', value: 'shops' },
                { label: '店铺运营', value: 'operators' },
                { label: '开品人', value: 'developers' }
              ]"
              aria-label="雷同排行维度"
          /></template>
          <div class="rank-filters">
            <el-input
              v-model="query"
              clearable
              placeholder="搜索店铺、运营或小组"
              aria-label="搜索雷同排行"
            />
            <label
              >至少
              <el-input-number
                v-model="minimum"
                :min="0"
                :max="20000"
                controls-position="right"
                aria-label="最少商品数"
              />
              款</label
            >
            <span
              >{{
                rankMode === "shops"
                  ? "不同SKU雷同线索率"
                  : rankMode === "operators"
                    ? "跨运营不同SKU线索率"
                    : "跨开品人不同SKU线索率"
              }}
              = 线索款数 ÷ 本行去重款数</span
            >
          </div>
          <el-table
            :data="rankRows"
            class="studio-table"
            :row-key="
              (row: { id?: string; name: string }) => row.id ?? row.name
            "
          >
            <el-table-column
              :label="
                rankMode === 'shops'
                  ? '店铺 / 当前运营'
                  : rankMode === 'operators'
                    ? '当前店铺运营'
                    : '源记录开品人'
              "
              min-width="190"
            >
              <template #default="{ row }"
                ><strong>{{ row.name }}</strong>
                <div v-if="rankMode === 'shops'" class="muted">
                  {{ row.operator }} · {{ row.team }} · {{ row.site }}
                </div>
                <div v-else class="muted">
                  {{ row.shops }} 家店铺，SKU跨店去重
                  <div v-if="rankMode === 'developers'">
                    {{
                      row.sourceId
                        ? "源人员编号 " + row.sourceId
                        : "仅登记姓名，身份待核"
                    }}
                  </div>
                </div></template
              >
            </el-table-column>
            <el-table-column label="不同SKU线索率" min-width="230">
              <template #default="{ row }"
                ><div class="rate">
                  <meter
                    :value="row.candidateRate ?? 0"
                    min="0"
                    max="1"
                    :aria-label="`${row.name}线索率`"
                  /><strong>{{ percent(row.candidateRate) }}</strong
                  ><span
                    >{{ count(row.candidateProducts) }} /
                    {{ count(row.products) }} 款</span
                  >
                </div></template
              >
            </el-table-column>
            <el-table-column
              v-if="rankMode === 'shops'"
              label="同SKU共款"
              min-width="130"
              align="right"
              ><template #default="{ row }"
                >{{ percent(row.sharedRate) }}
                <div class="muted">
                  {{ count(row.sharedProducts) }} 款
                </div></template
              ></el-table-column
            >
            <el-table-column
              v-if="rankMode === 'shops'"
              label="图搜覆盖 / 有图"
              min-width="140"
              align="right"
              ><template #default="{ row }"
                >{{ count(row.imageChecked) }} /
                {{ count(row.withImage) }}</template
              ></el-table-column
            >
            <el-table-column
              v-if="rankMode === 'shops'"
              width="110"
              label="证据"
              ><template #default="{ row }"
                ><el-button class="studio-ghost" @click="filterStore(row.id)"
                  >查看SKU</el-button
                ></template
              ></el-table-column
            >
          </el-table>
          <el-pagination
            v-model:current-page="rankPage"
            :total="ranks.length"
            :page-size="15"
            layout="prev,pager,next,total"
          />
        </SectionCard>
      </details>

      <details
        v-if="report"
        ref="evidenceDetails"
        class="drilldown"
        :open="showEvidence"
        @toggle="showEvidence = ($event.target as HTMLDetailsElement).open"
      >
        <summary>
          展开 SKU 与图片证据{{ focusedName ? " · " + focusedName : "" }}
        </summary>
        <SectionCard
          v-if="report"
          title="重复在哪里 · 图片与来源对照"
          subtitle="同一产品可能命中多条证据；证据条数不能相加当产品数。"
        >
          <div class="rank-filters">
            <span v-if="focusedName"
              >当前查看：{{ focusedName }}
              <el-button class="studio-ghost" @click="clearFocus"
                >清除范围</el-button
              ></span
            >
            <el-select v-model="kind" aria-label="线索类型"
              ><el-option
                v-for="o in kinds"
                :key="o.value"
                :label="o.label"
                :value="o.value"
            /></el-select>
            <el-select
              v-model="sid"
              filterable
              clearable
              placeholder="全部可见店铺"
              aria-label="线索店铺"
              @change="filterStore(sid)"
              ><el-option
                v-for="s in report.shops"
                :key="s.id"
                :label="s.name"
                :value="s.id"
            /></el-select>
          </div>
          <EmptyState
            v-if="!report.groups.length"
            size="compact"
            title="当前条件下未发现线索"
            description="可切换线索类型或继续识别图片；未发现线索不代表已经确认没有重复。"
          />
          <article v-for="g in report.groups" :key="g.id" class="evidence-row">
            <div class="evidence-head">
              <StatusBadge :dot="false" tone="neutral">{{
                g.label
              }}</StatusBadge
              ><span class="reference">{{
                g.kind === "image" ? "两款引用同一图片资源" : g.reference
              }}</span
              ><span v-if="g.score != null"
                >图搜得分 {{ g.score.toFixed(3) }}</span
              ><el-button class="studio-ghost" @click="inspect(g)"
                >展开 {{ g.total }} 条证据</el-button
              >
            </div>
            <div class="comparison">
              <div
                v-for="m in g.members"
                :key="`${m.sid}-${m.sku}`"
                class="product"
              >
                <img
                  v-if="m.image"
                  :src="m.image"
                  :alt="m.name"
                  loading="lazy"
                  referrerpolicy="no-referrer"
                />
                <div v-else class="no-image">暂无图</div>
                <div>
                  <strong>{{ m.shop }}</strong
                  ><span class="muted"> · {{ m.operator }}</span>
                  <p>{{ m.name }}</p>
                  <code>{{ m.sku }}</code>
                  <div class="muted">
                    开品人 {{ m.developer }} · 建档
                    {{ m.openedAt?.slice(0, 10) ?? "未记录" }}
                  </div>
                </div>
              </div>
            </div>
          </article>
          <el-pagination
            v-model:current-page="groupPage"
            :total="report.groupTotal"
            :page-size="20"
            layout="prev,pager,next,total"
            @current-change="load"
          />
        </SectionCard>

        <SectionCard
          v-if="selected"
          :title="`${selected.label} · 完整证据`"
          subtitle="开品时间是源系统建档时间，不据此判断谁复制了谁。"
          flush
        >
          <template #extra
            ><el-button
              class="studio-ghost"
              @click="
                selected = null;
                ++detailRequest;
              "
              >收起</el-button
            ></template
          >
          <NoticeBar v-if="detailError" tone="danger" :title="detailError" />
          <el-table
            v-loading="detailLoading"
            :data="detailError ? [] : selected.members"
            class="studio-table"
          >
            <el-table-column label="图片 / 商品" min-width="270"
              ><template #default="{ row }"
                ><div class="product">
                  <img
                    v-if="row.image"
                    :src="row.image"
                    :alt="row.name"
                    loading="lazy"
                    referrerpolicy="no-referrer"
                  />
                  <div>
                    {{ row.name }}
                    <div>
                      <code>{{ row.sku }}</code>
                    </div>
                  </div>
                </div></template
              ></el-table-column
            >
            <el-table-column label="店铺 / 当前运营" min-width="180"
              ><template #default="{ row }"
                >{{ row.shop }}
                <div class="muted">
                  {{ row.operator }} · {{ row.site }}
                </div></template
              ></el-table-column
            >
            <el-table-column label="开品资料" min-width="180"
              ><template #default="{ row }"
                >{{ row.developer }}
                <div class="muted">
                  建档 {{ row.openedAt ?? "未记录" }}
                </div></template
              ></el-table-column
            >
            <el-table-column label="竞品参考" min-width="170"
              ><template #default="{ row }"
                ><div v-for="r in row.competitors" :key="r.join(':')">
                  {{ r[1] }}<span class="muted"> · {{ r[0] }}</span>
                </div>
                <span v-if="!row.competitors.length" class="muted"
                  >未登记</span
                ></template
              ></el-table-column
            >
          </el-table>
          <el-pagination
            v-model:current-page="detailPage"
            :total="selected.total"
            :page-size="50"
            layout="prev,pager,next,total"
            @current-change="inspect(selected!, detailPage)"
          />
        </SectionCard>
      </details>
      <details v-if="report" class="method">
        <summary>统计口径与识别范围</summary>
        <p>{{ report.catalogNote }}</p>
        <p v-for="n in report.notes" :key="n">{{ n }}</p>
      </details>
      <details
        v-if="report"
        class="analysis-tools"
        :open="showTools"
        @toggle="showTools = ($event.target as HTMLDetailsElement).open"
      >
        <summary>图片识别与统计说明</summary>
        <MetricGrid plain>
          <MetricCard
            label="不同SKU雷同线索"
            :value="count(report.summary.candidateProducts)"
            unit="款"
            :caption="`在 ${count(report.summary.products)} 款中发现，每款只计一次`"
          />
          <MetricCard
            label="涉及不同店铺运营"
            :value="count(report.summary.crossOperatorProducts)"
            unit="款"
            caption="按店铺当前登记的运营归组"
          />
          <MetricCard
            label="同SKU跨店分销"
            :value="count(report.summary.sharedProducts)"
            unit="款"
            caption="同款在多店销售，单列展示"
          />
          <MetricCard
            label="图搜识别覆盖"
            :value="count(report.summary.imageChecked)"
            unit="款"
            :caption="`有图 ${count(report.summary.withImage)} 款；有竞品参考 ${count(report.summary.withCompetitor)} 款`"
          />
        </MetricGrid>
        <div class="scan-toolbar">
          <p>图片只在点击后识别，复用现有图搜；尚未识别的图片仍有待检查。</p>
          <el-checkbox v-model="continuous" :disabled="scanning"
            >连续分批，至完成或出现失败</el-checkbox
          >
          <el-button
            class="studio-primary"
            :disabled="!report || loading"
            :loading="scanning"
            @click="scan"
            >识别下一批图片</el-button
          >
          <el-button
            v-if="scanning && continuous"
            class="studio-ghost"
            @click="continuous = false"
            >本批后停止</el-button
          >
        </div>
        <p v-if="scanMessage" class="scan-result" role="status">
          {{ scanMessage }}
        </p>
      </details>
    </div>
  </div>
</template>

<style scoped lang="scss">
.drilldown > summary,
.analysis-tools > summary {
  cursor: pointer;
  color: var(--ink-body);
  font-size: var(--text-base);
  padding: 12px 0;
}
.drilldown {
  scroll-margin-top: 24px;
  border-top: 1px solid var(--line);
}
.analysis-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}
.analysis-toolbar h2 {
  margin: 0 auto 0 0;
  font-size: var(--text-md);
  font-weight: 600;
}
.analysis-tools {
  border-top: 1px solid var(--line);
}
.similarity-workspace,
.similarity-panel {
  display: grid;
  gap: 16px;
  min-width: 0;
}
.scan-toolbar,
.rank-filters,
.evidence-head {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}
.scan-toolbar {
  border-top: 1px solid var(--line);
  padding-top: 14px;
  margin-top: 16px;
}
.scan-toolbar p {
  flex: 1;
  min-width: 200px;
  margin: 0;
}
.scan-toolbar p,
.muted,
.method,
.scan-result,
.rank-filters {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.scan-result {
  margin-bottom: 0;
}
.rank-filters {
  padding: 14px;
}
.rank-filters :deep(.el-input),
.rank-filters :deep(.el-select) {
  width: 230px;
  max-width: 100%;
}
.rank-filters label {
  display: flex;
  align-items: center;
  gap: 8px;
}
.rank-filters :deep(.el-input-number) {
  width: 100px;
}
.rate {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  font-variant-numeric: tabular-nums;
}
.rate meter {
  width: 90px;
  height: 12px;
  accent-color: var(--ink-muted);
}
.rate meter::-webkit-meter-bar {
  background: var(--surface-sunken);
  border: none;
}
.rate meter::-webkit-meter-optimum-value {
  background: var(--ink-muted);
}
.rate meter::-moz-meter-bar {
  background: var(--ink-muted);
}
.rate span {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.evidence-row {
  padding: 20px 0;
  border-top: 1px solid var(--line);
}
.reference {
  flex: 1;
  min-width: 120px;
  overflow-wrap: anywhere;
}
.evidence-head {
  font-size: var(--text-reading);
  margin-bottom: 14px;
}
.comparison {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.product {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  min-width: 0;
  font-size: var(--text-reading);
  line-height: 1.6;
}
.product > div {
  min-width: 0;
  overflow-wrap: anywhere;
}
.product img,
.no-image {
  width: 76px;
  height: 76px;
  flex-shrink: 0;
  object-fit: contain;
  background: var(--surface-sunken);
  border-radius: var(--radius-control);
}
.no-image {
  display: grid;
  place-items: center;
  color: var(--ink-muted);
}
.product p {
  margin: 4px 0;
}
code {
  font-family: var(--font-mono);
  font-size: var(--text-reading);
}
.method {
  padding: 14px;
}
.method summary {
  cursor: pointer;
  color: var(--ink-body);
}
:deep(.el-pagination) {
  padding: 14px;
  justify-content: flex-end;
  flex-wrap: wrap;
}
:deep(.el-table) {
  font-size: var(--text-reading);
}
@media (max-width: 640px) {
  .similarity-panel :deep(.portal-metric-grid.is-plain) {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .comparison {
    grid-template-columns: minmax(0, 1fr);
  }
  .product img {
    width: 64px;
    height: 64px;
  }
  .rank-filters {
    padding: 12px;
  }
  .scan-toolbar :deep(.el-checkbox) {
    height: auto;
    white-space: normal;
  }
}
</style>

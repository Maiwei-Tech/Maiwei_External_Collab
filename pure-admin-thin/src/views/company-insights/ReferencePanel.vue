<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import InsightChart, { type ChartFactory } from "./InsightChart.vue";
import {
  fetchReferenceReport,
  fetchReferencePair,
  type ReferenceReport,
  type ReferencePair
} from "@/api/company-insights";

const props = defineProps<{
  scope: { business: string; site: string; team: string };
}>();
const data = ref<ReferenceReport | null>(null);
const loading = ref(false);
const error = ref("");
const status = ref("all"),
  person = ref(""),
  target = ref(""),
  search = ref("");
const focusedName = ref(""),
  page = ref(1),
  opened = ref(false);
const chosenPerson = ref("");
const details = ref<HTMLDetailsElement>();
const selected = ref<ReferencePair | null>(null),
  linkPage = ref(1),
  pairLoading = ref(false),
  pairError = ref("");
let request = 0,
  pairRequest = 0;
const count = (v: number) => v.toLocaleString("zh-CN");
const asOf = computed(() =>
  data.value
    ? new Date(data.value.asOf).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false
      })
    : ""
);
const top = computed(() => data.value?.people.slice(0, 8) ?? []);
const ring = computed<ChartFactory>(() => {
  const total = data.value?.summary.total ?? 0,
    later = data.value?.summary.later ?? 0;
  return token => ({
    title: {
      text: count(later) + " 组",
      subtext: "引用方后上架",
      left: "center",
      top: "37%",
      itemGap: 8,
      textStyle: {
        color: token("--ink-strong"),
        fontSize: parseFloat(token("--text-2xl")),
        fontWeight: 600
      },
      subtextStyle: {
        color: token("--ink-muted"),
        fontSize: parseFloat(token("--text-base"))
      }
    },
    tooltip: {
      trigger: "item",
      renderMode: "richText",
      formatter: "{b}\n{c} 组（{d}%）"
    },
    series: [
      {
        type: "pie",
        radius: ["66%", "84%"],
        center: ["50%", "48%"],
        label: { show: false },
        emphasis: { scale: false },
        data: [
          {
            name: "不同运营：引用方后上架",
            value: later,
            itemStyle: { color: token("--warning") }
          },
          {
            name: "其他状态（同人、先上架或待核对）",
            value: Math.max(0, total - later),
            itemStyle: { color: token("--surface-inset") }
          }
        ]
      }
    ]
  });
});
const columns = computed<ChartFactory>(() => {
  const rows = top.value;
  return token => ({
    grid: { left: 98, right: 42, top: 12, bottom: 24 },
    tooltip: {
      trigger: "axis",
      renderMode: "richText",
      formatter: (items: unknown) => {
        const row = rows[(items as { dataIndex: number }[])[0]?.dataIndex];
        return row
          ? `${row.name}\n引用方后上架 ${row.count} 组\n点击展开双方商品图`
          : "";
      }
    },
    xAxis: {
      type: "value",
      minInterval: 1,
      axisLabel: { color: token("--ink-muted") },
      splitLine: { lineStyle: { color: token("--line"), type: "dashed" } }
    },
    yAxis: {
      type: "category",
      inverse: true,
      data: rows.map(r => r.name),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: {
        color: token("--ink-body"),
        fontSize: parseFloat(token("--text-reading")),
        width: 84,
        overflow: "truncate"
      }
    },
    series: [
      {
        type: "bar",
        barMaxWidth: 22,
        cursor: "pointer",
        data: rows.map(r => r.count),
        itemStyle: {
          color: token("--ink-muted"),
          borderRadius: [
            0,
            parseFloat(token("--radius-control")),
            parseFloat(token("--radius-control")),
            0
          ]
        },
        emphasis: { itemStyle: { color: token("--brand-600") } },
        label: {
          show: true,
          position: "right",
          color: token("--ink-body"),
          fontSize: parseFloat(token("--text-reading"))
        }
      }
    ]
  });
});
const allLinks = computed(() =>
  selected.value
    ? [
        ...selected.value.target.links.map(row => ({
          ...row,
          side: "被引用方"
        })),
        ...selected.value.source.links.map(row => ({ ...row, side: "引用方" }))
      ]
    : []
);
const sellerLabel = (s: string) =>
  s === "verified"
    ? "店铺身份已对齐"
    : s === "mismatch"
      ? "店铺卖家身份冲突"
      : "店铺身份待核对";
const domains: Record<string, string> = {
  AU: "com.au",
  UK: "co.uk",
  US: "com",
  CA: "ca",
  DE: "de",
  FR: "fr",
  IT: "it",
  ES: "es",
  NL: "nl",
  BE: "com.be",
  PL: "pl",
  SE: "se",
  IE: "ie"
};
const asinUrl = (site: string, asin: string) =>
  domains[site] && /^[A-Z0-9]{10}$/.test(asin)
    ? `https://www.amazon.${domains[site]}/dp/${asin}`
    : undefined;
function title(pair: ReferencePair) {
  return pair.days == null || pair.days === 0
    ? pair.statusLabel
    : `${pair.statusLabel} · ${pair.days > 0 ? "晚" : "早"} ${Math.abs(pair.days)} 天`;
}
function imageFailed(pair: ReferencePair, side: "source" | "target") {
  const item = pair[side].preview;
  if (item.archiveImage && item.image !== item.archiveImage) {
    item.image = item.archiveImage;
    item.imageSource = "商品档案图（链接图暂不可读）";
  } else {
    item.image = "";
    item.imageSource = "图片暂不可读";
  }
}
async function load() {
  const id = ++request;
  ++pairRequest;
  selected.value = null;
  pairError.value = "";
  data.value = null;
  error.value = "";
  loading.value = true;
  try {
    const result = await fetchReferenceReport({
      ...props.scope,
      status: status.value,
      person: person.value,
      target: target.value,
      search: search.value,
      page: page.value
    });
    if (id === request) data.value = result;
  } catch {
    if (id === request)
      error.value =
        "引用对照暂不可读，请重试，或选择国家、小组缩小范围。读取失败没有记为零。";
  } finally {
    if (id === request) loading.value = false;
  }
}
function scrollDetails() {
  void nextTick(() => details.value?.scrollIntoView({ block: "start" }));
}
function choosePerson(id: string) {
  const row = data.value?.people.find(p => p.id === id);
  if (row) void filter("later", id, row.name);
  chosenPerson.value = "";
}
async function filter(value: string, id = "", name = "", peer = "") {
  status.value = value;
  person.value = id;
  target.value = peer;
  focusedName.value = name;
  page.value = 1;
  opened.value = true;
  await load();
  scrollDetails();
}
async function inspect(pair: ReferencePair, pg = 1) {
  const id = ++pairRequest;
  selected.value = pair;
  linkPage.value = pg;
  pairLoading.value = true;
  pairError.value = "";
  try {
    const result = await fetchReferencePair({
      ...props.scope,
      pair_id: pair.id,
      link_page: pg
    });
    if (id === pairRequest) selected.value = result;
  } catch {
    if (id === pairRequest)
      pairError.value =
        "完整链接暂不可读，可能已不在当前权限范围，请刷新核对。";
  } finally {
    if (id === pairRequest) pairLoading.value = false;
  }
  void nextTick(() =>
    document
      .getElementById("reference-full-links")
      ?.scrollIntoView({ block: "start" })
  );
}
watch(
  () => [props.scope.business, props.scope.site, props.scope.team],
  () => {
    status.value = "all";
    person.value = "";
    target.value = "";
    search.value = "";
    focusedName.value = "";
    page.value = 1;
    opened.value = false;
    void load();
  },
  { immediate: true }
);
onBeforeUnmount(() => {
  ++request;
  ++pairRequest;
});
</script>

<template>
  <div class="reference-panel">
    <div class="reference-toolbar">
      <div>
        <strong>竞品引用与上架先后</strong>
        <p v-if="data">
          数据时间 {{ asOf }}（北京时间）·
          {{ count(data.summary.rawHits) }} 次链接匹配，合并为
          {{ count(data.summary.total) }} 组
        </p>
        <p>所选可见店铺 · 包含停售链接，未绑定店铺的商品不计入。</p>
      </div>
      <el-button class="studio-ghost" :loading="loading" @click="load"
        >刷新引用对照</el-button
      >
    </div>
    <NoticeBar v-if="error" tone="danger" :title="error"
      ><template #actions
        ><el-button @click="load">重试</el-button></template
      ></NoticeBar
    >
    <el-skeleton v-if="loading && !data" :rows="4" animated />
    <template v-if="data">
      <div class="reference-charts">
        <SectionCard
          title="上架先后对照"
          :subtitle="`合并 ${count(data.summary.total)} 组，涉及 ${count(data.summary.sourceProducts)} 个来源 SKU`"
        >
          <InsightChart
            v-if="data.summary.total"
            :factory="ring"
            label="引用方后上架组数占比圆环图"
            @choose="i => filter(i === 0 ? 'later' : 'all')"
          />
          <EmptyState
            v-else
            title="本次可见店铺未发现可匹配的引用"
            description="可切换国家或小组；未匹配不代表没有重复开品。"
            size="compact"
          />
          <div class="status-legend">
            <button
              v-for="s in data.statuses"
              :key="s.value"
              :class="{ chosen: status === s.value }"
              @click="filter(s.value)"
            >
              <span>{{ s.label }}</span
              ><strong>{{ count(s.count) }} 组</strong>
            </button>
          </div>
        </SectionCard>
        <SectionCard
          title="不同运营：引用方后上架"
          subtitle="同一人员名下店铺已合并；点击柱子看双方商品图。"
        >
          <InsightChart
            v-if="top.length"
            :factory="columns"
            label="不同运营引用方后上架组数横向柱状图"
            @choose="i => top[i] && filter('later', top[i].id, top[i].name)"
          />
          <EmptyState
            v-else
            title="当前没有可比较的后上架记录"
            description="同一运营、日期或人员待核对的记录已单独归类。"
            size="compact"
          />
          <div class="chart-footer">
            <span>按对照组计数，上架先后只作复核线索。</span
            ><el-select
              v-if="data.people.length"
              v-model="chosenPerson"
              filterable
              clearable
              placeholder="选择运营看对照"
              aria-label="选择运营看引用对照"
              @change="choosePerson"
              ><el-option
                v-for="p in data.people"
                :key="p.id"
                :value="p.id"
                :label="p.name" /></el-select
            ><el-button class="studio-ghost" @click="filter('all')"
              >展开全部对照</el-button
            >
          </div>
        </SectionCard>
      </div>
      <details class="route-breakdown">
        <summary>展开较多对照路径</summary>
        <SectionCard
          title="被引用方 → 引用方"
          subtitle="仅展示双方日期可比、引用方后上架的记录。"
          ><EmptyState
            v-if="!data.paths.length"
            size="compact"
            title="当前没有可比较路径"
          /><button
            v-for="p in data.paths"
            :key="p.target.id + '-' + p.source.id"
            class="route-row"
            @click="
              filter(
                'later',
                p.source.id,
                p.target.name + ' → ' + p.source.name,
                p.target.id
              )
            "
          >
            <strong>{{ p.target.name }}</strong
            ><span>→</span><strong>{{ p.source.name }}</strong
            ><span>{{ p.count }} 组 · 查看</span>
          </button></SectionCard
        >
      </details>
      <details
        ref="details"
        class="reference-details"
        :open="opened"
        @toggle="opened = ($event.target as HTMLDetailsElement).open"
      >
        <summary>
          展开商品图与上架记录{{ focusedName ? " · " + focusedName : "" }}
        </summary>
        <SectionCard
          title="双方商品对照"
          subtitle="左边被引用方，右边引用方；上架先后只作复核线索。"
        >
          <div class="detail-filters">
            <el-select
              v-model="status"
              aria-label="引用对照状态"
              @change="
                page = 1;
                load();
              "
              ><el-option label="全部对照" value="all" /><el-option
                v-for="s in data.statuses"
                :key="s.value"
                :label="s.label + ' · ' + s.count"
                :value="s.value" /></el-select
            ><el-input
              v-model="search"
              clearable
              placeholder="SKU / ASIN / 品名 / 人员 / 店铺"
              aria-label="搜索引用对照"
              @keyup.enter="
                page = 1;
                load();
              "
            /><el-button
              class="studio-ghost"
              @click="
                page = 1;
                load();
              "
              >查询对照</el-button
            ><el-button
              v-if="person || target"
              class="studio-ghost"
              @click="filter(status)"
              >清除人员范围</el-button
            ><span>筛选后 {{ data.total }} 组</span>
          </div>
          <EmptyState
            v-if="!data.pairs.length"
            size="compact"
            title="当前筛选没有对照"
            description="请清除人员或关键词筛选。"
          />
          <div class="pair-grid">
            <article v-for="pair in data.pairs" :key="pair.id" class="pair-row">
              <h3 :class="'tone-' + pair.status">{{ title(pair) }}</h3>
              <div class="pair-sides">
                <section
                  v-for="side in ['target', 'source'] as const"
                  :key="side"
                  class="pair-side"
                >
                  <a
                    v-if="pair[side].preview.image"
                    :href="pair[side].preview.image"
                    target="_blank"
                    rel="noopener noreferrer"
                    ><img
                      :src="pair[side].preview.image"
                      :alt="pair[side].preview.name"
                      loading="lazy"
                      referrerpolicy="no-referrer"
                      @error="imageFailed(pair, side)"
                  /></a>
                  <div v-else class="no-image">暂无可读图片</div>
                  <div class="side-facts">
                    <strong
                      >{{ side === "target" ? "被引用方" : "引用方" }} ·
                      {{ pair[side].person.name }}</strong
                    ><span>{{ pair[side].shops.join(" / ") }}</span
                    ><b>{{ pair[side].listedOn ?? "上架日期待核对" }}</b
                    ><code>{{ pair[side].preview.sku }}</code
                    ><span
                      >{{ pair[side].preview.imageSource }} ·
                      {{ pair[side].linkTotal }} 条链接</span
                    >
                  </div>
                  <p>{{ pair[side].preview.name }}</p>
                </section>
              </div>
              <div class="pair-footer">
                <span
                  >参考 ASIN
                  <a
                    :href="asinUrl(pair.referenceSite, pair.referenceAsin)"
                    target="_blank"
                    rel="noopener noreferrer"
                    >{{ pair.referenceAsin }}</a
                  >
                  ·
                  {{
                    pair.site === pair.referenceSite
                      ? pair.site
                      : pair.site + " → " + pair.referenceSite
                  }}</span
                ><span>{{ sellerLabel(pair.sellerState) }}</span
                ><el-button class="studio-ghost" @click="inspect(pair)"
                  >查看双方完整链接</el-button
                >
              </div>
              <p v-if="pair.reasons.length" class="pair-issues">
                {{ pair.reasons.join("；") }}
              </p>
            </article>
          </div>
          <el-pagination
            v-model:current-page="page"
            :total="data.total"
            :page-size="data.pageSize"
            layout="prev,pager,next,total"
            @current-change="load"
          />
        </SectionCard>
      </details>
      <SectionCard
        v-if="selected"
        id="reference-full-links"
        :title="selected.sourceSku + ' · 双方完整链接'"
        :subtitle="`被引用方 ${selected.target.linkTotal} 条，引用方 ${selected.source.linkTotal} 条；双方各50条／页，保留原始日期与异常说明。`"
        flush
      >
        <template #extra
          ><el-button
            class="studio-ghost"
            @click="
              selected = null;
              ++pairRequest;
            "
            >收起完整链接</el-button
          ></template
        >
        <NoticeBar v-if="pairError" tone="danger" :title="pairError" />
        <el-table
          v-loading="pairLoading"
          :data="pairError ? [] : allLinks"
          class="studio-table"
          ><el-table-column
            prop="side"
            label="关系"
            width="95"
          /><el-table-column
            prop="shop"
            label="店铺"
            min-width="120"
          /><el-table-column
            prop="sku"
            label="SKU"
            min-width="140"
          /><el-table-column
            prop="msku"
            label="MSKU"
            min-width="150"
          /><el-table-column
            prop="asin"
            label="ASIN"
            min-width="130"
          /><el-table-column label="平台上架日" min-width="140"
            ><template #default="{ row }">{{
              row.listedOn ?? "待核对"
            }}</template></el-table-column
          ><el-table-column label="原始日期 / 问题" min-width="200"
            ><template #default="{ row }"
              >{{ row.rawDate || "未记录" }}
              <p v-if="row.dateIssue" class="pair-issues">
                {{ row.dateIssue }}
              </p></template
            ></el-table-column
          ><el-table-column label="店铺身份" min-width="155"
            ><template #default="{ row }">{{
              sellerLabel(row.sellerState)
            }}</template></el-table-column
          ></el-table
        >
        <el-pagination
          v-model:current-page="linkPage"
          :total="
            Math.max(selected.source.linkTotal, selected.target.linkTotal)
          "
          :page-size="50"
          layout="prev,pager,next"
          @current-change="inspect(selected!, linkPage)"
        />
      </SectionCard>
      <details class="reference-notes">
        <summary>展开口径、范围与核验说明</summary>
        <ul>
          <li v-for="note in data.notes" :key="note">{{ note }}</li>
        </ul>
        <p>
          日期缺失或异常
          {{ data.summary.dateAnomalies }} 组；店铺卖家身份尚未对齐
          {{ data.summary.unverifiedSeller }} 组，不能视为已核对Amazon现有跟卖。
        </p>
      </details>
    </template>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;
.reference-panel {
  display: grid;
  gap: 16px;
  min-width: 0;
}
.reference-toolbar,
.chart-footer,
.detail-filters,
.pair-footer {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.reference-toolbar {
  justify-content: space-between;
  font-size: var(--text-base);
}
.reference-toolbar p,
.chart-footer,
.detail-filters,
.pair-footer,
.reference-notes {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.reference-toolbar p {
  margin: 6px 0 0;
}
.reference-charts {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr);
  gap: 16px;
}
.status-legend {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 16px;
}
.status-legend button {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 0;
  background: transparent;
  border: 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-reading);
  color: var(--ink-body);
  cursor: pointer;
  @include studio.row-hover;
}
.status-legend button.chosen {
  color: var(--brand-ink);
}
button:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.chart-footer {
  justify-content: space-between;
  margin-top: 12px;
}
.chart-footer :deep(.el-select) {
  width: 190px;
}
.route-breakdown,
.reference-details,
.reference-notes {
  min-width: 0;
  scroll-margin-top: 24px;
}
summary {
  cursor: pointer;
  padding: 12px 0;
  font-size: var(--text-base);
  color: var(--ink-body);
}
.route-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) auto;
  gap: 16px;
  width: 100%;
  padding: 14px 0;
  border: 0;
  border-bottom: 1px solid var(--line);
  background: transparent;
  text-align: left;
  color: var(--ink-body);
  font-size: var(--text-base);
  cursor: pointer;
  @include studio.row-hover;
}
.route-row span {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.detail-filters {
  margin-bottom: 16px;
}
.detail-filters :deep(.el-input) {
  flex: 1;
  min-width: 200px;
}
.detail-filters :deep(.el-select) {
  width: 230px;
}
.pair-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 24px;
}
.pair-row {
  padding: 20px 0;
  border-top: 1px solid var(--line);
  min-width: 0;
}
.pair-row h3 {
  margin: 0 0 14px;
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--ink-body);
}
.pair-row h3.tone-later,
.pair-row h3.tone-pending {
  color: var(--warning-ink);
}
.pair-row h3.tone-mismatch {
  color: var(--danger-ink);
}
.pair-sides {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.pair-side {
  display: grid;
  grid-template-columns: 80px minmax(0, 1fr);
  gap: 10px;
  align-content: start;
  min-width: 0;
  font-size: var(--text-reading);
  line-height: 1.6;
}
.pair-side img,
.no-image {
  width: 80px;
  height: 90px;
  object-fit: contain;
  background: var(--surface-sunken);
  border-radius: var(--radius-control);
}
.no-image {
  display: grid;
  place-items: center;
  color: var(--ink-muted);
}
.side-facts {
  display: grid;
  align-content: start;
  gap: 4px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.side-facts span {
  color: var(--ink-muted);
}
.side-facts b {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.side-facts strong {
  font-size: var(--text-base);
  font-weight: 600;
}
.pair-side p {
  grid-column: 1/-1;
  margin: 0;
  overflow-wrap: anywhere;
}
.pair-footer {
  margin-top: 14px;
  justify-content: space-between;
}
.pair-issues {
  color: var(--warning-ink);
  font-size: var(--text-reading);
  line-height: 1.6;
  margin: 8px 0 0;
}
code {
  font-family: var(--font-mono);
  font-size: var(--text-reading);
}
a {
  color: var(--ink-body);
  text-decoration: underline;
  text-underline-offset: 2px;
  overflow-wrap: anywhere;
}
:deep(.el-table) {
  font-size: var(--text-reading);
}
:deep(.el-pagination) {
  padding: 14px 0;
  justify-content: flex-end;
  flex-wrap: wrap;
}
@media (max-width: 1100px) {
  .pair-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 960px) {
  .reference-charts {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 640px) {
  .pair-side {
    grid-template-columns: minmax(0, 1fr);
  }
  .side-facts strong {
    font-size: var(--text-reading);
  }
  .route-row {
    gap: 8px;
  }
  .detail-filters :deep(.el-select),
  .chart-footer :deep(.el-select) {
    width: 100%;
  }
}
</style>

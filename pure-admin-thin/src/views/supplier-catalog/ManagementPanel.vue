<script setup lang="ts">
import { businessNumber } from "../../utils/business-number.mjs";
import { onMounted, ref, watch, nextTick } from "vue";
import { ElMessage } from "element-plus";
import { useRoute, useRouter, type LocationQueryRaw } from "vue-router";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import ProductIdentity from "../purchase-negotiation/ProductIdentity.vue";
import { pageConditions, catalogRouteVisible } from "./catalog-state";
import {
  managementReport,
  managementDownload,
  type ManagementReport
} from "@/api/supplier-catalog";
import { saveDownload } from "@/utils/received-download";
const props = defineProps<{ active?: boolean }>();
const emit = defineEmits<{
  network: [sku: string, currency: string];
  snapshot: [value: string];
  metadata: [value: ManagementReport["metadata"]];
}>();
const report = ref<ManagementReport>(),
  loading = ref(false),
  error = ref(""),
  downloading = ref(false),
  coverage = ref(false);
const route = useRoute(),
  router = useRouter();
const page = ref(1),
  code = ref(
    typeof route.query.case_type === "string"
      ? route.query.case_type
      : "develop_backup"
  ),
  keyword = ref(
    typeof route.query.case_keyword === "string" ? route.query.case_keyword : ""
  ),
  category = ref(
    typeof route.query.case_category === "string"
      ? route.query.case_category
      : ""
  );
let serial = 0;
const resultsRegion = ref<HTMLElement>();
const applied = ref<Record<string, string>>({});
const visible = () =>
  props.active !== false && catalogRouteVisible(location.hash);
const n = (v: number | null | undefined) =>
  v == null ? "—" : businessNumber(v);
async function load(next = 1) {
  const previousPage = report.value ? page.value : undefined;
  const token = ++serial;
  loading.value = true;
  error.value = "";
  const params = pageConditions(
    {
      code: code.value,
      keyword: keyword.value,
      category: category.value
    },
    applied.value,
    next
  );
  try {
    const data = await managementReport({ ...params, page: next });
    if (token !== serial || !visible()) return;
    report.value = data;
    page.value = next;
    applied.value = params;
    const query: LocationQueryRaw = {
      ...route.query,
      case_type: params.code,
      case_keyword: params.keyword,
      case_category: params.category
    };
    if (next > 1) query.case_page = String(next);
    else delete query.case_page;
    void router.replace({ query });
    emit("snapshot", data.metadata.generated_at);
    emit("metadata", data.metadata);
    if (previousPage !== undefined && previousPage !== next) {
      await nextTick();
      if (token === serial && props.active !== false)
        resultsRegion.value?.scrollIntoView({ block: "start" });
    }
  } catch (e: any) {
    if (token === serial)
      error.value =
        e?.response?.data?.detail || "选商线索读取失败，请重试；原筛选保留";
  } finally {
    if (token === serial) loading.value = false;
  }
}
async function download() {
  if (!report.value || loading.value || error.value || downloading.value)
    return;
  downloading.value = true;
  try {
    await saveDownload(
      await managementDownload(applied.value),
      "供应商管理准备与关联依据.xlsx"
    );
  } catch {
    ElMessage.error("下载失败，请重试");
  } finally {
    downloading.value = false;
  }
}
function reset() {
  keyword.value = "";
  category.value = "";
  code.value = "";
  void load();
}
watch(
  () => props.active,
  active => {
    if (active && !report.value && !loading.value) void load();
  }
);
onMounted(() => {
  if (props.active !== false)
    void load(
      typeof route.query.case_page === "string" &&
        /^[1-9]\d{0,5}$/.test(route.query.case_page)
        ? Number(route.query.case_page)
        : 1
    );
});
defineExpose({ refresh: () => load(page.value) });
</script>
<template>
  <div class="management">
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    /><el-button v-if="error" class="studio-ghost" @click="load(page)"
      >重新读取线索</el-button
    >
    <SectionCard title="选商与备选核查" flush>
      <template #extra
        ><el-button
          class="studio-ghost"
          :disabled="!report"
          @click="coverage = true"
          >口径与可用数据</el-button
        ><el-button
          class="studio-ghost"
          :disabled="!report || loading || !!error"
          :loading="downloading"
          @click="download"
          >下载全部匹配线索</el-button
        ></template
      >
      <div class="case-toolbar">
        <el-select
          v-model="code"
          class="action"
          aria-label="选商线索类型"
          :empty-values="[null, undefined]"
          @change="load()"
          ><el-option label="全部选商线索" value="" /><el-option
            v-for="(title, value) in report?.actions || {}"
            :key="value"
            :label="`${title}（${n(report?.summary.stats.actions[value])}）`"
            :value="value" /></el-select
        ><el-input
          v-model="keyword"
          class="keyword"
          clearable
          placeholder="SKU、商品或采购参照供应商"
          aria-label="选商线索搜索"
          @keyup.enter="load()"
        /><el-select
          v-model="category"
          class="category"
          filterable
          clearable
          placeholder="产品品类"
          aria-label="选商线索品类"
          @change="load()"
          ><el-option
            v-for="c in report?.categories || []"
            :key="c"
            :label="c"
            :value="c" /></el-select
        ><el-button class="studio-primary" :loading="loading" @click="load()"
          >查询线索</el-button
        ><el-button class="studio-ghost" :disabled="loading" @click="reset"
          >重置</el-button
        >
      </div>
      <div class="scope-line">
        近期窗口
        {{
          report
            ? `${report.summary.window_start} 至 ${report.summary.window_end}`
            : "未读取"
        }}
        · 单一来源
        {{
          loading || error ? "—" : n(report?.summary.stats.recent_single_source)
        }}
        组 · 有报价备选
        {{
          loading || error ? "—" : n(report?.summary.stats.actions.quote_backup)
        }}
        组 · 按SKU与币种分别核查
      </div>
      <div v-loading="loading" :inert="loading || !!error" :aria-busy="loading">
        <div ref="resultsRegion" class="case-list">
          <article
            v-for="row in report?.items || []"
            :key="`${row.code}:${row.sku}:${row.currency}`"
          >
            <ProductIdentity
              :product="row"
              link
              @open="emit('network', row.sku, row.currency)"
            />
            <div>
              <StatusBadge
                :tone="row.priority === '优先核查' ? 'warning' : 'neutral'"
                >{{ row.priority }}</StatusBadge
              >
              <p>
                <strong>{{ row.title }}</strong>
              </p>
              <span class="muted"
                >历史备选 {{ row.history_backup_count }} · 报价备选
                {{ row.quote_backup_count }}</span
              >
            </div>
            <div>
              <strong>{{ row.anchor_supplier || "尚无采购参照供应商" }}</strong>
              <p>
                {{ n(row.recent_amount) }} {{ row.currency }} ·
                {{ row.recent_order_count }} 单
              </p>
              <span class="muted"
                >近期采购主档 {{ row.recent_sources }} 个 · 参照占比
                {{
                  row.anchor_share == null
                    ? "不可判定"
                    : n(row.anchor_share * 100) + "%"
                }}</span
              >
            </div>
            <el-button
              class="studio-primary"
              @click="emit('network', row.sku, row.currency)"
              >查看供货关系</el-button
            >
          </article>
          <el-empty
            v-if="!loading && !report?.items.length"
            description="当前筛选未匹配线索，可重置条件或从顶部查精确SKU"
          />
          <p v-if="loading && !report" role="status" class="scope-line">
            正在读取选商线索…
          </p>
        </div>
      </div>
      <div class="case-pagination">
        <span>{{
          loading || error
            ? "匹配条数待核对"
            : `共 ${n(report?.total)} 条线索，类型可能重叠，不是质量结论`
        }}</span
        ><el-pagination
          :current-page="page"
          :page-size="20"
          :total="report?.total || 0"
          :disabled="loading || !!error"
          :pager-count="5"
          layout="prev,pager,next"
          @current-change="p => load(p)"
        />
      </div>
    </SectionCard>
    <el-dialog
      v-model="coverage"
      class="studio-dialog catalog-coverage"
      title="选商口径与数据覆盖"
      width="min(1050px,96vw)"
      ><template v-if="report"
        ><p>
          快照 {{ report.metadata.generated_at }} · 近期
          {{ report.summary.window_start }} 至 {{ report.summary.window_end }}
        </p>
        <el-table :data="report.summary.coverage" class="studio-table" border
          ><el-table-column
            prop="title"
            label="管理能力"
            min-width="200" /><el-table-column label="有效 / 总数" width="140"
            ><template #default="{ row }"
              >{{ n(row.present) }} / {{ n(row.total) }}</template
            ></el-table-column
          ><el-table-column
            prop="state"
            label="可用程度"
            min-width="120" /><el-table-column
            prop="meaning"
            label="用途及限制"
            min-width="300"
        /></el-table>
        <p v-for="note in report.summary.notes" :key="note">
          {{ note }}
        </p></template
      ><template #footer
        ><el-button class="studio-ghost" @click="coverage = false"
          >关闭，返回线索</el-button
        ></template
      ></el-dialog
    >
  </div>
</template>
<style scoped>
.management {
  min-width: 0;
  font-size: var(--text-reading);
  color: var(--ink-body);
}
.case-toolbar {
  display: flex;
  flex-direction: row;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 14px;
}
.action {
  width: 310px;
  max-width: 100%;
}
.keyword {
  width: 260px;
  max-width: 100%;
}
.category {
  width: 170px;
  max-width: 100%;
}
.scope-line {
  padding: 0 14px 14px;
  color: var(--ink-muted);
  line-height: 1.6;
}
p {
  margin: 8px 0;
  line-height: 1.6;
}
.muted {
  color: var(--ink-muted);
}
.case-pagination {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 16px 96px 20px 14px;
}
.case-list article {
  display: grid;
  grid-template-columns:
    minmax(220px, 1.1fr) minmax(210px, 1fr) minmax(220px, 1fr)
    140px;
  gap: 16px;
  align-items: center;
  padding: 14px;
  border-top: 1px solid var(--line);
}
.case-list {
  scroll-margin-top: 100px;
}
.case-list article:nth-child(even) {
  background: var(--surface-panel);
}
@media (max-width: 1100px) {
  .case-list article {
    grid-template-columns: minmax(200px, 1fr) minmax(200px, 1fr);
  }
  .case-list article > .el-button {
    justify-self: start;
  }
}
@media (max-width: 640px) {
  .case-toolbar > * {
    flex: 1 1 140px;
  }
  .case-toolbar .action,
  .case-toolbar .keyword {
    flex-basis: 100%;
    width: 100%;
  }
  .case-list article {
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
  }
  .case-pagination {
    padding-right: 70px;
  }
}
</style>

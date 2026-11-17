<script setup lang="ts">
import "./clearance-ui.scss";
import { onMounted, onBeforeUnmount, ref } from "vue";
import { useRouter, useRoute } from "vue-router";
import { useMediaQuery } from "@vueuse/core";
import { ElMessage, ElTable } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import ProductIdentity from "./ProductIdentity.vue";
import { http } from "@/utils/http";
import { clearanceError } from "@/api/procurement-clearance";
import { saveDownloadedFile } from "./download-feedback";
const router = useRouter();
const wide = useMediaQuery("(min-width: 900px)");
const route = useRoute();
const month = ref(String(route.query.month || "")),
  q = ref(String(route.query.month_q || "")),
  page = ref(Math.max(1, Number(route.query.month_page) || 1)),
  busy = ref(false),
  downloading = ref(false),
  error = ref("");
const data = ref<any>();
const table = ref<InstanceType<typeof ElTable>>();
let sequence = 0;
const labels: Record<string, string> = {
  APPROVED: "审批通过",
  PENDING: "审批中",
  REJECTED: "已驳回",
  CANCELED: "已撤回",
  DELETED: "已删除",
  REVERTED: "已撤销",
  UNKNOWN: "待核实"
};
const number = (v: number | null | undefined) =>
  v == null ? "待取得新快照" : v.toLocaleString("zh-CN");
const delta = (v: number | null | undefined) =>
  v == null ? "—" : `${v > 0 ? "+" : ""}${v.toLocaleString("zh-CN")}`;
function time(v?: string) {
  return v
    ? new Date(v).toLocaleString("zh-CN", {
        hour12: false,
        timeZone: "Asia/Shanghai"
      })
    : "尚无数据";
}
async function load(reset = false) {
  if (reset) page.value = 1;
  const request = ++sequence;
  busy.value = true;
  try {
    const result = await http.request<any>(
      "get",
      "/api/procurement-clearance/monthly-comparison",
      { params: { month: month.value, q: q.value, page: page.value } }
    );
    if (request !== sequence) return;
    data.value = result;
    month.value = result.month;
    const target = {
      path: route.path,
      query: {
        ...route.query,
        month: month.value || undefined,
        month_q: q.value || undefined,
        month_page: page.value > 1 ? page.value : undefined
      }
    };
    if (router.resolve(target).fullPath !== route.fullPath)
      await router.replace(target);
    error.value = "";
  } catch (e) {
    if (request === sequence) error.value = clearanceError(e);
  } finally {
    if (request === sequence) busy.value = false;
  }
}
async function download() {
  downloading.value = true;
  try {
    const blob = await http.request<Blob>(
      "get",
      "/api/procurement-clearance/monthly-comparison/export",
      { params: { month: month.value, q: q.value }, responseType: "blob" }
    );
    await saveDownloadedFile(
      blob,
      `${month.value || "最近月份"}审批库存对比.xlsx`
    );
  } catch (e) {
    ElMessage.error(clearanceError(e));
  } finally {
    downloading.value = false;
  }
}
onMounted(() => load());
onBeforeUnmount(() => {
  sequence++;
});
function openBatch(id: string) {
  void router.push({
    path: "/procurement-clearance/index",
    query: {
      record: id,
      return_view: "monthly",
      month: month.value,
      month_q: q.value || undefined,
      month_page: page.value
    }
  });
}
</script>
<template>
  <SectionCard
    title="月度审批与库存对比"
    subtitle="按采购审批表单日期归月，比较申请快照与领星最新成功同步的原始库存。"
  >
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div class="monthly-tools">
      <el-select
        v-model="month"
        aria-label="审批月份"
        placeholder="审批月份"
        @change="load(true)"
        ><el-option
          v-for="m in data?.months || []"
          :key="m"
          :value="m"
          :label="m"
      /></el-select>
      <el-input
        v-model="q"
        placeholder="搜索SKU或品名"
        clearable
        @keyup.enter="load(true)"
      />
      <el-button class="studio-primary" :loading="busy" @click="load(true)"
        >查询对比</el-button
      >
      <el-button
        class="studio-ghost"
        :loading="downloading"
        :disabled="!data?.total"
        @click="download"
        >下载当月全部对比</el-button
      >
    </div>
    <template v-if="data">
      <MetricGrid plain class="monthly-metrics">
        <MetricCard
          label="当月商品"
          :value="data.summary.products"
          unit="款"
          caption="同仓SKU重复提交取最后一次"
        />
        <MetricCard
          label="申请时超120天库存"
          :value="data.summary.baselineAged120"
          unit="个"
        />
        <MetricCard
          label="最新原始超120天库存"
          :value="data.summary.observed ? data.summary.currentAged120 : '—'"
          unit="个"
          :caption="`已有新快照 ${data.summary.observed}/${data.summary.products} 款`"
        />
      </MetricGrid>
      <p class="monthly-note">
        实际同步时间：{{ time(data.sync.queriedAt) }}；{{
          data.sync.status === "failed" ? "同步失败，保留上次成功数据。" : ""
        }}库存变化仅作对比，不判断实际弃置或发走完成。月费为估算，不代表实际结算或已实现节省。
      </p>
      <el-alert
        v-if="data.legacyApprovals"
        :title="`有 ${data.legacyApprovals} 份历史审批未采集本次月度基线，不倒造历史。`"
        type="info"
        :closable="false"
      />
      <el-table
        ref="table"
        v-loading="busy"
        :data="data.items"
        class="clearance-data-table studio-table"
        row-key="rowKey"
        empty-text="当前月份暂无已提交的审批基线；提交审批后自动保留，不需要再次上传。"
      >
        <el-table-column type="expand"
          ><template #default="{ row }"
            ><div class="monthly-evidence">
              <p>
                申请快照：{{ time(row.snapshotAt) }}；实际快照：{{
                  time(row.actualAt)
                }}
              </p>
              <p>
                申请方案：{{
                  row.plans.filter(Boolean).join("；") ||
                  "空白方案（允许保留）"
                }}；{{
                  row.cycleComplete
                    ? "本批次所需审批已完整结束"
                    : "本批次所需审批尚未全部结束"
                }}
              </p>
              <p>
                申请总库存：{{ row.totalStock }}；最新原始总库存：{{
                  number(row.currentTotal)
                }}；申请库存金额：{{
                  row.amount == null ? "缺价，未计算" : "¥" + row.amount
                }}
              </p>
              <div
                v-for="s in row.sources"
                :key="s.runId + s.kind"
                class="monthly-source"
              >
                <span
                  >{{ s.date }} · {{ labels[s.status] || s.status }} ·
                  {{ s.code }}</span
                ><el-button class="studio-ghost" @click="openBatch(s.runId)"
                  >查看审批批次</el-button
                >
              </div>
            </div></template
          ></el-table-column
        >
        <el-table-column label="商品 / 仓库" :min-width="wide ? 270 : 240"
          ><template #default="{ row }"
            ><ProductIdentity
              :sku="row.sku"
              :name="row.name"
              :image-url="row.imageUrl"
              ><span>{{ row.warehouse }} · {{ row.group }}</span>
              <el-button
                class="studio-ghost"
                @click="table?.toggleRowExpansion(row)"
                >查看／收起申请依据</el-button
              >
              <el-button
                v-if="!wide"
                class="studio-primary"
                @click="openBatch(row.application.runId)"
                >查看审批批次</el-button
              >
            </ProductIdentity></template
          ></el-table-column
        >
        <el-table-column label="审批状态" min-width="135"
          ><template #default="{ row }"
            ><el-tag
              :type="row.application.status === 'APPROVED' ? 'success' : 'info'"
              >{{
                labels[row.application.status] || row.application.status
              }}</el-tag
            >
            <div v-if="row.sources.length > 1">
              {{ row.sources.length }}次提交，取最后一次
            </div></template
          ></el-table-column
        >
        <el-table-column label="在仓数量" align="right" min-width="155"
          ><template #default="{ row }"
            ><div>申请 {{ number(row.stock) }}</div>
            <strong>实际 {{ number(row.currentStock) }}</strong>
            <div>变化 {{ delta(row.stockChange) }}</div></template
          ></el-table-column
        >
        <el-table-column label="超120天数量" align="right" min-width="155"
          ><template #default="{ row }"
            ><div>申请 {{ number(row.aged120) }}</div>
            <strong>实际 {{ number(row.currentAged120) }}</strong>
            <div>变化 {{ delta(row.agedChange) }}</div></template
          ></el-table-column
        >
        <el-table-column label="超120天月费估算" align="right" min-width="160"
          ><template #default="{ row }"
            ><div>申请 ¥{{ row.monthly }}</div>
            <strong>{{
              row.currentMonthly == null
                ? "待取得新快照"
                : "实际库存 ¥" + row.currentMonthly
            }}</strong></template
          ></el-table-column
        >
        <el-table-column v-if="wide" label="下一步" width="150" fixed="right"
          ><template #default="{ row }"
            ><el-button
              class="studio-primary"
              @click="openBatch(row.application.runId)"
              >查看审批批次</el-button
            ></template
          ></el-table-column
        >
      </el-table>
      <el-pagination
        v-model:current-page="page"
        :total="data.total"
        :page-size="20"
        layout="total, prev, pager, next"
        @current-change="load()"
      />
    </template>
  </SectionCard>
</template>
<style scoped>
.monthly-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 16px;
}
.monthly-tools .el-select {
  width: 180px;
}
.monthly-tools .el-input {
  width: 240px;
}
.monthly-note,
.monthly-evidence {
  font-size: var(--text-reading);
  color: var(--ink-muted);
  line-height: 1.7;
}
.monthly-evidence {
  padding: 16px;
}
.monthly-source {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
  margin: 8px 0;
}
@media (max-width: 640px) {
  .monthly-metrics.is-plain {
    grid-template-columns: minmax(0, 1fr);
  }
  .monthly-metrics :deep(.portal-metric) {
    padding-block: 8px;
  }
  .monthly-tools .el-select,
  .monthly-tools .el-input {
    width: 100%;
  }
}
</style>

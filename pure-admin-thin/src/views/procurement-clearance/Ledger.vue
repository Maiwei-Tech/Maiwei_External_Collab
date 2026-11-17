<script setup lang="ts">
import { saveDownloadedFile } from "./download-feedback";
import "./clearance-ui.scss";
import { onMounted, onBeforeUnmount, ref } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import { http } from "@/utils/http";
import {
  clearanceLedgerBatches,
  clearanceLedger,
  refreshLedgerInventory,
  exportClearanceLedger,
  clearanceError,
  type LedgerBatch,
  type LedgerRow,
  type LedgerLive
} from "@/api/procurement-clearance";
const props = defineProps<{ warehouseOnly?: boolean }>();
const attention = ref("");
const summary = ref<Record<string, number | null>>({});
const checks = [
  { key: "", field: "total", label: "已批准明细" },
  { key: "expired", field: "expired", label: "已到期 · 核对续批" },
  { key: "expiring", field: "expiring", label: "7天内到期" },
  { key: "unset", field: "unset", label: "期限待补" },
  { key: "valid", field: "valid", label: "有效留仓" }
];
function selectCheck(key: string) {
  if (busy.value) return;
  attention.value = key;
  filter();
}
function nextAction(row: LedgerRow) {
  if (row.attention === "expired")
    return "请采购确认续批或处理方案，原审批不能证明当前留仓有效";
  if (row.attention === "expiring")
    return `剩余${row.daysRemaining}天，请提前核对采购后续安排`;
  if (row.attention === "unset")
    return "联系采购补齐期限，暂不能确认有效留仓日期";
  return "按批准期限核对留仓商品和数量";
}
const batches = ref<LedgerBatch[]>([]),
  rows = ref<LedgerRow[]>([]);
const batch = ref(""),
  warehouse = ref(""),
  outcome = ref("");
const page = ref(1),
  batchPage = ref(1),
  total = ref(0),
  batchTotal = ref(0);
const busy = ref(false),
  error = ref("");
const live = ref<Record<string, LedgerLive>>({});
const warehouses = [
  "Shein本地仓",
  "Temu本地仓",
  "演示业务组09",
  "演示业务组08",
  "演示业务组07"
];
const statuses: Record<string, string> = {
  not_submitted: "尚未提交",
  submitted: "已提交，等待读取审批状态",
  PENDING: "审批中",
  APPROVED: "已通过",
  REJECTED: "已驳回",
  CANCELED: "已撤回",
  REVERTED: "已撤销",
  DELETED: "已删除",
  failed: "提交失败",
  unknown: "提交结果待核实",
  uploading: "附件上传中",
  sending: "正在提交"
};
let sequence = 0;
const time = (value?: string) =>
  value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—";
async function loadBatches() {
  busy.value = true;
  error.value = "";
  try {
    const data = await clearanceLedgerBatches(
      batchPage.value,
      props.warehouseOnly
    );
    batches.value = data.items;
    batchTotal.value = data.total;
    batch.value = data.items[0]?.id || "";
    page.value = 1;
    await load();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function load() {
  const current = ++sequence;
  live.value = {};
  rows.value = [];
  total.value = 0;
  if (!batch.value) {
    summary.value = {};
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    const data = await clearanceLedger(batch.value, {
      page: page.value,
      warehouse: warehouse.value,
      approved_only: props.warehouseOnly,
      outcome: outcome.value,
      attention: attention.value
    });
    if (sequence === current) {
      rows.value = data.items;
      total.value = data.total;
      summary.value = data.summary;
    }
  } catch (e) {
    if (sequence === current) error.value = clearanceError(e);
  } finally {
    if (sequence === current) busy.value = false;
  }
}
function filter() {
  page.value = 1;
  void load();
}
async function refresh() {
  busy.value = true;
  error.value = "";
  try {
    await http.request(
      "post",
      `/api/procurement-clearance/ledger/${batch.value}/refresh-approvals`,
      { timeout: 180000 }
    );
    await load();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function refreshStock() {
  const current = sequence;
  busy.value = true;
  error.value = "";
  live.value = {};
  try {
    const result = await refreshLedgerInventory(
      batch.value,
      rows.value.map(r => r.id)
    );
    if (current === sequence) live.value = result;
  } catch (e) {
    if (current === sequence) error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function download(
  selectedWarehouse = warehouse.value,
  allStates = false
) {
  busy.value = true;
  try {
    const blob = await exportClearanceLedger(batch.value, {
      warehouse: selectedWarehouse,
      approved_only: props.warehouseOnly,
      outcome: outcome.value,
      attention: allStates ? "" : attention.value
    });
    await saveDownloadedFile(
      blob,
      `${selectedWarehouse || "全部仓库"}库存处理台账.xlsx`
    );
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
onMounted(loadBatches);
onBeforeUnmount(() => {
  sequence++;
});
</script>

<template>
  <SectionCard
    :title="warehouseOnly ? '仓库留仓核对' : '库存处理共享台账'"
    :subtitle="
      warehouseOnly
        ? '按仓库查看已批准明细、期限风险和采购后续安排。'
        : '采购、运营和仓库引用同一批记录；申请快照与领星最新库存分别展示。'
    "
  >
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-empty
      v-if="warehouseOnly && !busy && !batches.length && !error"
      description="暂无审批通过的留仓批次，审批同步后在此核对；未批准记录不会作为留仓凭证。"
    />
    <div class="ledger-tools">
      <el-select
        v-model="batch"
        aria-label="处理批次"
        placeholder="选择处理批次"
        :disabled="busy"
        @change="filter"
      >
        <el-option
          v-for="item in batches"
          :key="item.id"
          :value="item.id"
          :label="`${item.name} · ${item.owner} · ${item.id.slice(0, 8)}`"
        />
      </el-select>
      <el-select
        v-model="warehouse"
        placeholder="全部五个仓库"
        aria-label="仓库"
        :disabled="busy"
        @change="filter"
      >
        <el-option label="全部五个仓库" value="" /><el-option
          v-for="name in warehouses"
          :key="name"
          :label="name"
          :value="name"
        />
      </el-select>
      <el-select
        v-if="!warehouseOnly"
        v-model="outcome"
        aria-label="处理类型"
        :disabled="busy"
        @change="filter"
      >
        <el-option label="全部处理类型" value="" /><el-option
          label="延长在仓（含待补方案）"
          value="extension"
        /><el-option label="弃置" value="disposal" />
      </el-select>
      <el-button
        class="studio-ghost"
        :disabled="busy || !batch"
        @click="refresh"
        >刷新审批与台账</el-button
      >
      <el-button
        class="studio-primary"
        :disabled="busy || !rows.length"
        @click="refreshStock"
        >刷新本页领星库存</el-button
      >
      <el-button
        class="studio-ghost"
        :disabled="busy || !batch"
        @click="download()"
        >下载当前范围</el-button
      >
    </div>
    <div v-if="warehouseOnly" class="ledger-tools">
      <span class="muted">五仓单独下载（本批次全部已批准留仓明细）</span>
      <el-button
        v-for="name in warehouses"
        :key="name"
        class="studio-ghost"
        :disabled="busy || !batch"
        @click="download(name, true)"
        >{{ name }}</el-button
      >
    </div>
    <MetricGrid v-if="warehouseOnly"
      ><MetricCard
        v-for="check in checks"
        :key="check.key"
        :label="check.label"
        :value="summary[check.field] ?? 0"
        clickable
        :active="attention === check.key"
        @click="selectCheck(check.key)"
    /></MetricGrid>
    <p class="muted">
      {{
        warehouseOnly
          ? "以下数量为当前批次、当前仓库的全部已批准留仓明细；点击指标筛选。到期提醒不等于已续批。"
          : "批次列表分页，每页20批；运营只看分配给自己的明细。"
      }}库存刷新不会改变申请附件。
    </p>
    <el-pagination
      v-model:current-page="batchPage"
      :total="batchTotal"
      :page-size="20"
      layout="total, prev, pager, next"
      :disabled="busy"
      @current-change="loadBatches"
    />
    <el-table
      :data="rows"
      class="clearance-data-table studio-table"
      :inert="busy || undefined"
      empty-text="当前范围暂无可见处理明细"
    >
      <el-table-column type="expand"
        ><template #default="{ row }"
          ><div class="ledger-detail">
            <p>
              库存快照：{{ time(row.snapshotAt) }}；审批最后同步：{{
                time(row.lastSyncedAt)
              }}；审批编号：{{ row.approvalCode || "尚未发起" }}
            </p>
            <p v-if="live[row.id]?.reason">{{ live[row.id].reason }}</p>
            <template v-if="live[row.id]?.status === 'available'">
              <p>
                最新可用量 {{ live[row.id].available }}；平均库龄
                {{ live[row.id].averageAge ?? "暂无单一平均值" }} 天；查询于
                {{ time(live[row.id].queriedAt) }}
              </p>
              <span
                v-for="(qty, name) in live[row.id].ages"
                :key="name"
                class="age-band"
                >{{ name }}：{{ qty }}</span
              >
            </template>
          </div></template
        ></el-table-column
      >
      <el-table-column prop="sku" label="SKU" min-width="150" /><el-table-column
        prop="name"
        label="品名"
        min-width="180"
        show-overflow-tooltip
      />
      <el-table-column
        v-if="warehouseOnly"
        label="仓库核对 / 下一步"
        min-width="260"
        ><template #default="{ row }"
          ><div>
            <IconifyIconOffline
              :icon="
                row.attention === 'valid'
                  ? 'ri/shield-check-line'
                  : 'ri/time-line'
              "
            />
            {{
              row.attention === "expired"
                ? "已到期"
                : row.attention === "expiring"
                  ? "即将到期"
                  : row.attention === "unset"
                    ? "期限待补"
                    : "有效留仓"
            }}
          </div>
          <span class="muted">{{ nextAction(row) }}</span></template
        ></el-table-column
      >
      <el-table-column
        prop="warehouse"
        label="仓库"
        min-width="145"
      /><el-table-column label="运营填写人 / 组别" min-width="165">
        <template #default="{ row }">
          <div>{{ row.assignedNames || "负责人待核对" }}</div>
          <div class="muted">{{ row.group || "组别待核对" }}</div>
        </template>
      </el-table-column>
      <el-table-column
        prop="stock"
        label="申请时在仓"
        width="110"
      /><el-table-column prop="aged120" label="申请时120天以上" width="155" />
      <el-table-column label="最新在仓 / 超120天" width="165"
        ><template #default="{ row }">{{
          live[row.id]?.status === "available"
            ? `${live[row.id].stock} / ${live[row.id].aged120}`
            : "未获取"
        }}</template></el-table-column
      >
      <el-table-column
        prop="plan"
        label="运营方案"
        min-width="160"
        show-overflow-tooltip
      />
      <el-table-column v-if="!warehouseOnly" label="审批状态" min-width="130"
        ><template #default="{ row }">{{
          statuses[row.status] || row.status
        }}</template></el-table-column
      >
      <el-table-column label="延长截止日期" width="145" fixed="right"
        ><template #default="{ row }">{{
          row.deadline || "未设置"
        }}</template></el-table-column
      >
      <el-table-column
        prop="retentionStatus"
        label="延长期限状态"
        width="125"
        fixed="right"
      />
    </el-table>
    <el-pagination
      v-model:current-page="page"
      :total="total"
      :page-size="20"
      layout="total, prev, pager, next"
      :disabled="busy"
      @current-change="load"
    />
  </SectionCard>
</template>
<style scoped>
.ledger-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 16px;
}
.ledger-tools .el-select {
  width: 240px;
  max-width: 100%;
}
.ledger-detail {
  padding: 16px;
}
.age-band {
  display: inline-block;
  margin-right: 16px;
}
.muted {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
</style>

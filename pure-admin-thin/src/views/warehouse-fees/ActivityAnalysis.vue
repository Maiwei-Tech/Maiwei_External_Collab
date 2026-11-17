<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { http } from "@/utils/http";
import { feeDownload } from "@/api/warehouse-fees";
import SectionCard from "@/components/portal/SectionCard.vue";

const props = defineProps<{
  audience?: "manage" | "warehouse" | "operations";
  filters: { month?: string; project?: string; batch_id?: string };
  initial?: Record<string, string | boolean>;
}>();
const emit = defineEmits<{ clear: [] }>();
const drillFields = ref<Record<string, string | boolean>>({});
function clearDrill() {
  drillFields.value = {};
  q.value = "";
  feeType.value = "";
  group.value = "";
  owner.value = "";
  warehouse.value = "";
  emit("clear");
}
type Row = Record<string, any>;
const data = ref<{
  items: Row[];
  groups: Row[];
  issues: Row[];
  checks: Row[];
  total: number;
  warnings: string[];
  note: string;
}>();
const busy = ref(false);
const exporting = ref(false);
const error = ref("");
const q = ref("");
const feeType = ref("");
const group = ref("");
const owner = ref("");
const warehouse = ref("");
const issueOnly = ref(false);
const page = ref(1);
const groupPage = ref(1);
const issuePage = ref(1);
const detail = ref<Row>();
const drawer = ref(false);
let revision = 0;
const types: Record<string, string> = {
  qc: "质检入库",
  unpack: "拆货",
  borrow: "借货",
  storage: "延长在仓",
  abnormal: "来货异常",
  shipping: "发货出库",
  sample: "寄样出库",
  disposal: "弃置出库"
};
const warehouseFees = computed(() => {
  const totals = new Map<
    string,
    { name: string; feeType: string; amount: number; missing: boolean }
  >();
  for (const row of data.value?.groups || []) {
    const value = totals.get(row.feeType) || {
      name: types[row.feeType] || row.feeType,
      feeType: row.feeType,
      amount: 0,
      missing: false
    };
    value.missing ||= row.amount == null;
    value.amount += Number(row.amount || 0);
    totals.set(row.feeType, value);
  }
  return [...totals.values()].sort((a, b) => b.amount - a.amount);
});
const money = (value: unknown) =>
  value == null
    ? "—"
    : Number(value).toLocaleString("zh-CN", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
      });
const params = () => ({
  ...props.filters,
  ...drillFields.value,
  q: q.value,
  fee_type: feeType.value,
  group: group.value,
  owner: owner.value,
  warehouse: warehouse.value,
  prices: true,
  issue_only: issueOnly.value,
  page: page.value
});
const groupRows = computed(
  () =>
    data.value?.groups.slice(
      (groupPage.value - 1) * 20,
      groupPage.value * 20
    ) || []
);
const issueRows = computed(
  () =>
    data.value?.issues.slice(
      (issuePage.value - 1) * 20,
      issuePage.value * 20
    ) || []
);
function message(e: any) {
  return e.response?.data?.detail || e.message || "读取失败，请重试";
}
async function load(reset = false) {
  if (reset) {
    page.value = 1;
    groupPage.value = 1;
    issuePage.value = 1;
  }
  const current = ++revision;
  busy.value = true;
  error.value = "";
  try {
    const result = await http.request<NonNullable<typeof data.value>>(
      "get",
      "/api/warehouse-fees/activities",
      { params: params(), timeout: 120000 }
    );
    if (current === revision) data.value = result;
  } catch (e) {
    if (current === revision) {
      data.value = undefined;
      error.value = message(e);
    }
  } finally {
    if (current === revision) busy.value = false;
  }
}
function locate(row: Row) {
  q.value = row.sku || "";
  feeType.value = row.feeType;
  group.value = row.group === "未提供组别" ? "" : row.group || "";
  owner.value = row.owner || "";
  load(true);
}
function open(row: Row) {
  detail.value = row;
  drawer.value = true;
}
async function download() {
  exporting.value = true;
  try {
    const blob = await feeDownload("activities-export", params());
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "仓库费用作业及采购成本明细.xlsx";
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    error.value = message(e);
  } finally {
    exporting.value = false;
  }
}
watch(
  () => [
    props.initial,
    props.filters.month,
    props.filters.project,
    props.filters.batch_id
  ],
  () => {
    const v = props.initial || {};
    q.value = String(v.q || "");
    feeType.value = String(v.fee_type || "");
    group.value = String(v.group || "");
    owner.value = String(v.owner || "");
    warehouse.value = String(v.warehouse || "");
    drillFields.value = Object.fromEntries(
      Object.entries(v).filter(([key]) =>
        [
          "source_sheet",
          "new_product",
          "grade",
          "product_type",
          "exact_conditions",
          "group_match",
          "sku_exact"
        ].includes(key)
      )
    );
    load(true);
  },
  { immediate: true }
);
</script>

<template>
  <div class="activity-analysis">
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert
      v-for="warning in data?.warnings"
      :key="warning"
      :title="warning"
      type="warning"
      :closable="false"
    />
    <SectionCard
      :title="audience === 'warehouse' ? '仓库作业费用核对' : '作业与采购成本'"
      subtitle="保留原表金额。计费数量、平均单位费用按作业类型比较；这里的明细不再次计入费用总额。"
    >
      <template v-if="audience === 'warehouse'">
        <p class="activity-note">
          先选择仓库和月份，核对延长在仓、来货异常及重复作业依据。以下费用来自当前筛选范围全部作业明细，不是新增费用；未提供仓库的费用不能自动分摊。
        </p>
        <el-table
          :data="warehouseFees"
          class="studio-table"
          empty-text="当前范围暂无作业费用"
        >
          <el-table-column prop="name" label="费用类型" />
          <el-table-column label="作业明细费用（元）" align="right">
            <template #default="{ row }">{{
              row.missing ? "金额不完整，待核对" : money(row.amount)
            }}</template>
          </el-table-column>
          <el-table-column label="核对重点" min-width="260">
            <template #default="{ row }">{{
              row.feeType === "storage"
                ? "核对库龄、延长期限及已确认收费"
                : row.feeType === "abnormal"
                  ? "核对异常原因、处理数量和责任单据"
                  : "核对作业数量、固定单费和重复单号"
            }}</template>
          </el-table-column>
          <el-table-column label="明细" width="110"
            ><template #default="{ row }"
              ><el-button
                link
                @click="
                  feeType = row.feeType;
                  load(true);
                "
                >查看明细</el-button
              ></template
            ></el-table-column
          >
        </el-table>
      </template>
      <p v-if="Object.keys(drillFields).length" class="activity-note">
        来自首页对应明细：{{ drillFields.source_sheet }} /
        {{ drillFields.new_product || "未提供新老品" }} /
        {{ drillFields.grade || "未提供评级" }} /
        {{ warehouse || "未提供仓库" }}。<el-button
          class="studio-ghost"
          @click="clearDrill"
          >清除下钻条件</el-button
        >
      </p>
      <div class="activity-filters">
        <el-input
          v-model="q"
          placeholder="SKU，支持空格或逗号批量搜索"
          aria-label="作业SKU"
          clearable
          @keyup.enter="load(true)"
        />
        <el-select
          v-model="feeType"
          placeholder="费用类型"
          aria-label="作业费用类型"
          clearable
          @change="load(true)"
          ><el-option
            v-for="(label, key) in types"
            :key="key"
            :value="key"
            :label="label"
        /></el-select>
        <el-input
          v-model="group"
          placeholder="历史组别（精确）"
          aria-label="历史组别"
          clearable
          @keyup.enter="load(true)"
        />
        <el-input
          v-model="owner"
          placeholder="负责人（含数据库补充，精确）"
          aria-label="历史负责人"
          clearable
          @keyup.enter="load(true)"
        />
        <el-input
          v-model="warehouse"
          placeholder="仓库（精确）"
          aria-label="作业仓库"
          clearable
          @keyup.enter="load(true)"
        />
      </div>
      <div class="activity-actions">
        <el-checkbox v-model="issueOnly" @change="load(true)"
          >仅看待核对作业</el-checkbox
        >
        <el-button class="studio-primary" :loading="busy" @click="load(true)"
          >查询</el-button
        >
        <el-button class="studio-ghost" :loading="exporting" @click="download"
          >下载筛选明细</el-button
        >
      </div>
      <p v-if="audience !== 'warehouse'" class="activity-note">
        采购价按原采购单＋SKU匹配，多候选不自动选择。费用占比＝本次入库费用÷对应入库数量的采购货值，仅计算人民币正数采购价，不代表完整成本或利润。采购价格自动关联，导出沿用当前筛选。占比达到20%时提醒（核查参考线，非公司费用标准）；建议先核对采购价、数量和工序，再评估包装或作业优化。
      </p>
      <el-table
        v-loading="busy"
        :data="data?.items || []"
        class="studio-table"
        max-height="620"
      >
        <el-table-column fixed prop="sku" label="SKU" width="150" />
        <template v-if="audience === 'warehouse'">
          <el-table-column label="费用 / 数量" width="150" align="right"
            ><template #default="{ row }"
              ><strong>{{ money(row.amount) }} 元</strong>
              <div class="activity-note">数量 {{ money(row.quantity) }}</div>
              <div class="activity-note">
                单费 {{ money(row.unitAmount) }} 元
              </div></template
            ></el-table-column
          >
          <el-table-column label="仓库 / 负责人 / 组别" width="210"
            ><template #default="{ row }"
              >{{ row.warehouse || "仓库未提供" }}
              <div class="activity-note">
                {{ row.owner || "负责人待核对" }} ·
                {{ row.group || "组别待核对" }}
              </div></template
            ></el-table-column
          >
        </template>
        <el-table-column label="费用类型" prop="feeName" width="120" />
        <el-table-column
          v-if="audience !== 'warehouse'"
          prop="group"
          label="历史组别"
          width="120"
        />
        <el-table-column
          v-if="audience !== 'warehouse'"
          prop="owner"
          label="负责人（含补充）"
          width="180"
        /><el-table-column
          v-if="audience !== 'warehouse'"
          prop="ownerBasis"
          label="负责人来源"
          width="210"
        />
        <el-table-column
          v-if="audience !== 'warehouse'"
          prop="warehouse"
          label="仓库"
          width="140"
        />
        <el-table-column
          v-if="audience !== 'warehouse'"
          label="计费数量"
          width="115"
          ><template #default="{ row }">{{
            money(row.quantity)
          }}</template></el-table-column
        >
        <el-table-column
          v-if="audience !== 'warehouse'"
          label="费用（元）"
          width="130"
          ><template #default="{ row }">{{
            money(row.amount)
          }}</template></el-table-column
        >
        <el-table-column
          v-if="audience !== 'warehouse'"
          label="平均单位费用（元）"
          width="170"
          ><template #default="{ row }">{{
            money(row.unitAmount)
          }}</template></el-table-column
        >
        <el-table-column prop="documentNo" label="作业单号" width="160" />
        <el-table-column prop="purchaseOrder" label="采购单号" width="160" />
        <el-table-column prop="businessDate" label="业务时间" width="180" />
        <el-table-column prop="newProduct" label="新老品" width="90" />
        <el-table-column prop="grade" label="评级" width="80" />
        <el-table-column
          prop="purchaseStatus"
          label="采购匹配状态"
          width="200"
        />
        <el-table-column label="采购单价" width="115"
          ><template #default="{ row }">{{
            money(row.purchasePrice)
          }}</template></el-table-column
        >
        <el-table-column prop="currency" label="币种" width="80" />
        <el-table-column label="费用占采购货值（%）" width="190"
          ><template #default="{ row }"
            ><el-tag v-if="row.costRatioHigh" type="warning"
              >{{ money(row.costRatio) }}% · 需核查</el-tag
            ><span v-else>{{ money(row.costRatio) }}</span></template
          ></el-table-column
        >
        <el-table-column label="费用占比提醒与建议" min-width="300"
          ><template #default="{ row }"
            ><span>{{
              row.costRatioAdvice ||
              (row.costRatio == null
                ? "未具备占比计算依据"
                : "未达20%核查参考线")
            }}</span></template
          ></el-table-column
        >
        <el-table-column prop="supplier" label="供应商" width="200" />
        <el-table-column
          prop="activityWarning"
          label="作业待核对提示"
          width="260"
        />
        <el-table-column prop="checkStatus" label="SKU核对状态" width="210" />
        <el-table-column fixed="right" label="依据" width="100"
          ><template #default="{ row }"
            ><el-button class="studio-ghost" @click="open(row)"
              >查看</el-button
            ></template
          ></el-table-column
        >
      </el-table>
      <el-pagination
        v-model:current-page="page"
        :page-size="50"
        :total="data?.total || 0"
        layout="total, prev, pager, next"
        @current-change="load()"
      />
    </SectionCard>
    <SectionCard
      title="组别与负责人费用对比"
      subtitle="按来源作业、新老品、评级和产品类型分开比较。缺少逐行费用时保留空白，不分摊汇总。"
    >
      <el-table :data="groupRows" class="studio-table">
        <el-table-column
          prop="month"
          label="月份"
          width="110"
        /><el-table-column
          prop="project"
          label="项目"
          width="100"
        /><el-table-column prop="warehouse" label="仓库" min-width="130" />
        <el-table-column
          prop="group"
          label="历史组别"
          min-width="120"
        /><el-table-column prop="owner" label="负责人" min-width="140" />
        <el-table-column
          prop="sheet"
          label="作业来源"
          min-width="150"
        /><el-table-column prop="newProduct" label="新老品" /><el-table-column
          prop="grade"
          label="评级"
        /><el-table-column prop="productType" label="产品类型" />
        <el-table-column label="数量"
          ><template #default="{ row }">{{
            money(row.quantity)
          }}</template></el-table-column
        >
        <el-table-column label="费用（元）" min-width="130"
          ><template #default="{ row }">{{
            money(row.amount)
          }}</template></el-table-column
        >
        <el-table-column label="平均单位费用（元）" min-width="170"
          ><template #default="{ row }">{{
            money(row.unitAmount)
          }}</template></el-table-column
        >
        <el-table-column label="操作" width="100"
          ><template #default="{ row }"
            ><el-button class="studio-ghost" @click="locate(row)"
              >查该组</el-button
            ></template
          ></el-table-column
        >
      </el-table>
      <el-pagination
        v-model:current-page="groupPage"
        :page-size="20"
        :total="data?.groups.length || 0"
        layout="total, prev, pager, next"
      />
    </SectionCard>
    <SectionCard
      title="汇总与作业核对"
      subtitle="按费用类型＋SKU核对完整查询范围的原表汇总和业务明细；缺明细、缺逐行费用分别提示。组别及仓库筛选仅作用于作业列表，不改变核算依据。"
    >
      <el-table :data="issueRows" class="studio-table">
        <el-table-column
          prop="month"
          label="月份"
          width="110"
        /><el-table-column prop="project" label="项目" width="100" />
        <el-table-column
          prop="sku"
          label="SKU"
          min-width="140"
        /><el-table-column label="费用类型"
          ><template #default="{ row }">{{
            types[row.feeType]
          }}</template></el-table-column
        >
        <el-table-column label="核算费用（元）" min-width="145"
          ><template #default="{ row }">{{
            money(row.amount)
          }}</template></el-table-column
        >
        <el-table-column label="已提供明细费用（元）" min-width="185"
          ><template #default="{ row }">{{
            money(row.evidenceAmount)
          }}</template></el-table-column
        >
        <el-table-column label="费用差异（元）" min-width="140"
          ><template #default="{ row }">{{
            money(row.amountDifference)
          }}</template></el-table-column
        >
        <el-table-column label="数量差异" min-width="110"
          ><template #default="{ row }">{{
            money(row.quantityDifference)
          }}</template></el-table-column
        >
        <el-table-column
          prop="status"
          label="核对说明"
          min-width="230"
        /><el-table-column label="操作" width="100"
          ><template #default="{ row }"
            ><el-button class="studio-ghost" @click="locate(row)"
              >查该组</el-button
            ></template
          ></el-table-column
        >
      </el-table>
      <el-pagination
        v-model:current-page="issuePage"
        :page-size="20"
        :total="data?.issues.length || 0"
        layout="total, prev, pager, next"
      />
    </SectionCard>
    <el-drawer
      v-model="drawer"
      title="作业依据与原表行"
      size="65%"
      class="studio-drawer"
    >
      <template v-if="detail">
        <p>
          {{ detail.month }} · {{ detail.sheet }} · 原文件第
          {{ detail.sourceRow }} 行 · {{ detail.sku }}
        </p>
        <p>
          费用：{{ money(detail.amount) }} 元；平均单位费用：{{
            money(detail.unitAmount)
          }}
          元；{{ detail.checkStatus }}
        </p>
        <p>
          作业单号：{{ detail.documentNo || "未提供" }}；采购单号：{{
            detail.purchaseOrder || "未提供"
          }}
        </p>
        <p v-if="detail.activityWarning">
          {{ detail.activityWarning }}；同条件平均单位费用范围：{{
            money(detail.peerUnitMin)
          }}～{{ money(detail.peerUnitMax) }} 元。
        </p>
        <p>
          原文件负责人：{{ detail.originalOwner || "空白" }}；展示负责人：{{
            detail.owner || "未找到"
          }}；组别：{{ detail.group || "组别待核对" }}；来源：{{
            detail.ownerBasis
          }}。
        </p>
        <p v-if="detail.priceQueriedAt">
          采购数据查询：{{ detail.priceQueriedAt }}；同步时间：{{
            detail.purchaseSyncedAt || "未提供"
          }}；采购行：{{ detail.purchaseItemId || "未唯一匹配" }}
        </p>
        <p v-if="detail.childrenRaw?.length">
          组合品子件两列保留原值，9月原表子件名称/SKU表头存在倒置，不据此自动分配成品费用：{{
            JSON.stringify(detail.childrenRaw)
          }}
        </p>
        <el-table
          :data="
            detail.values.map((value: unknown, i: number) => ({
              column: i + 1,
              value
            }))
          "
          class="studio-table"
          ><el-table-column
            prop="column"
            label="原列号"
            width="110" /><el-table-column
            prop="value"
            label="原缓存值（空白保留）"
        /></el-table>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.activity-analysis {
  display: grid;
  gap: 16px;
}
.activity-filters {
  display: grid;
  grid-template-columns: 2fr repeat(4, 1fr);
  gap: 12px;
}
.activity-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-block: 12px;
}
.activity-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
@media (max-width: 900px) {
  .activity-filters {
    grid-template-columns: 1fr 1fr;
  }
}
</style>

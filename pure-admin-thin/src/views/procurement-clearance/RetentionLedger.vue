<script setup lang="ts">
import { saveDownloadedFile } from "./download-feedback";
import "./clearance-ui.scss";
import {
  computed,
  onMounted,
  onActivated,
  onDeactivated,
  onUnmounted,
  ref
} from "vue";
import { useRoute, useRouter } from "vue-router";
import { useMediaQuery } from "@vueuse/core";
import { ElMessage, ElMessageBox, ElTable } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import UploadTemplateLink from "./UploadTemplateLink.vue";
import PlanChoice from "./PlanChoice.vue";
import ProductCorrection from "./ProductCorrection.vue";
import ProductIdentity from "./ProductIdentity.vue";
import PurchasePlans from "./PurchasePlans.vue";
const correcting = ref("");
const deleting = ref("");
const emit = defineEmits<{ changed: [] }>();
const wideTable = useMediaQuery("(min-width: 1280px)");
import { planDeadline, readPlanChoice } from "./plan-choice";
import SelectionBar from "@/components/portal/SelectionBar.vue";
import { http } from "@/utils/http";
import { clearanceError } from "@/api/procurement-clearance";
withDefaults(defineProps<{ readOnly?: boolean }>(), { readOnly: false });
const syncTime = (value?: string) => {
  if (!value) return "尚未成功取数";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "时间待核对"
    : date.toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false
      });
};

interface Item {
  imageUrl?: string;
  workState?: string;
  quantityCorrectionActive?: boolean;
  rawQuantities?: { stock?: number; aged120?: number; queriedAt?: string };
  id: string;
  sku: string;
  warehouse: string;
  name: string;
  aged120: number;
  stock: number;
  isChild: boolean;
  parents: string[];
  queriedAt: string;
  planCreator?: string;
  displayCreator?: string;
  group?: string;
  batchCosts?: {
    status: string;
    amount: string | null;
    knownSubtotal?: string;
    asOf: string;
    queriedAt: string;
    stockQuantity?: number;
    eligibleQuantity?: number;
    notes: string[];
    batches: Array<{
      batchNo: string;
      inboundAt: string;
      quantity: number;
      ageDays?: number;
      chargeStart?: string;
      chargeDays?: number;
      amount: string | null;
      segments?: Array<{ month: string; days: number; daysInMonth: number }>;
    }>;
  };
  version: number;
  ages: Record<string, number>;
  plan: {
    text?: string;
    deadline?: string;
    status?: string;
    updatedAt?: string;
  };
  fee: {
    quantity: string;
    rate: string;
    monthlyAmount: string;
    amount: string | null;
    months: number | null;
    status: string;
    startDate: string;
    basis: string;
  };
}
interface ImportRow {
  id: string;
  sku: string;
  warehouse: string;
  text: string;
  deadline: string;
  version: number;
  matched: boolean;
  needsDate: boolean;
  location: string;
}
const base = "/api/procurement-clearance/retention";
const route = useRoute(),
  router = useRouter();
const workState = ref(
  ["new", "changed"].includes(String(route.query.work_state))
    ? String(route.query.work_state)
    : ""
);
const workCounts = ref({ new: 0, changed: 0 });
async function acknowledge(row: Item) {
  try {
    await http.request(
      "post",
      `/api/procurement-clearance/daily-products/${row.id}/acknowledge`,
      { data: { version: row.version, sourceAt: row.queriedAt } }
    );
    ElMessage.success("已核对最新数量，原方案保留");
    await load();
  } catch (e) {
    ElMessage.error(clearanceError(e));
  }
}
const excludedOpen = ref(false),
  excludedBusy = ref(false),
  excludedPage = ref(1);
const excludedData = ref<{ items: Item[]; total: number }>({
  items: [],
  total: 0
});
async function loadExcluded() {
  excludedOpen.value = true;
  excludedBusy.value = true;
  try {
    excludedData.value = await http.request(
      "get",
      "/api/procurement-clearance/excluded-products",
      { params: { page: excludedPage.value } }
    );
  } catch (e) {
    ElMessage.error(clearanceError(e));
  } finally {
    excludedBusy.value = false;
  }
}
async function restore(row: Item) {
  excludedBusy.value = true;
  try {
    await http.request(
      "post",
      `/api/procurement-clearance/daily-products/${row.id}/restore`,
      { data: { version: row.version } }
    );
    ElMessage.success("记录已恢复；按最新库存和原保存方案显示");
    await loadExcluded();
    await load();
  } catch (e) {
    ElMessage.error(clearanceError(e));
  } finally {
    excludedBusy.value = false;
  }
}
const rows = ref<Item[]>([]),
  warehouses = ref<string[]>([]);
const warehouse = ref(""),
  q = ref(""),
  unfilled = ref(false),
  filled = ref(false),
  filledCount = ref(0),
  exceptionsOnly = ref(false),
  exceptionTotal = ref(0),
  page = ref(1);
warehouse.value =
  typeof route.query.warehouse === "string" ? route.query.warehouse : "";
q.value = typeof route.query.q === "string" ? route.query.q : "";
page.value = Math.max(1, Number(route.query.page) || 1);
unfilled.value = route.query.plan_state === "unfilled";
filled.value = route.query.plan_state === "filled";
exceptionsOnly.value = route.query.plan_state === "exceptions";
const total = ref(0),
  missing = ref(0),
  busy = ref(false),
  error = ref("");
const sync = ref<Record<string, string>>({});
const batchSummary = ref<{
  amount: string;
  verified: number;
  pending: number;
  asOf: string[];
}>();
interface PlanDraft {
  text: string;
  version: number;
  original: string;
  saving: boolean;
  error: string;
}
const drafts = ref<Record<string, PlanDraft>>({});
const editing = computed(() =>
  Object.values(drafts.value).some(d => d.saving || d.text !== d.original)
);
function draftFor(row: Item): PlanDraft {
  return (drafts.value[row.id] ||= {
    text: row.plan.text || "",
    original: row.plan.text || "",
    version: row.version,
    saving: false,
    error: ""
  });
}
const saving = ref(false),
  importing = ref(false),
  importRows = ref<ImportRow[]>([]);
const importFile = ref<File | null>(null);
const downloading = ref(false);
async function downloadFees() {
  downloading.value = true;
  try {
    const blob = await http.request<Blob>("get", `${base}/export`, {
      params: {
        warehouse: warehouse.value,
        q: q.value,
        exceptions_only: exceptionsOnly.value,
        exceptions_all: true,
        unfilled: unfilled.value,
        filled: filled.value,
        work_state: workState.value
      },
      responseType: "blob"
    });
    await saveDownloadedFile(
      blob,
      `${warehouse.value || "全部仓库"}_费用清单_${new Date().toLocaleDateString("sv-SE")}.xlsx`
    );
  } catch (e) {
    ElMessage.error(clearanceError(e));
  } finally {
    downloading.value = false;
  }
}
const table = ref<InstanceType<typeof ElTable>>();
const selected = ref<Item[]>([]);
const batchEditing = ref(false),
  batchText = ref(""),
  batchDeadline = ref("");
const skuSearchOpen = ref(false),
  skuDraft = ref("");
function clearSelection() {
  table.value?.clearSelection();
  selected.value = [];
}
function openBatch() {
  batchText.value = "";
  batchDeadline.value = "";
  batchEditing.value = true;
}
function applySkuSearch() {
  const skus = [
    ...new Set(
      skuDraft.value
        .trim()
        .split(/[\s,，;；]+/)
        .filter(Boolean)
    )
  ];
  if (skus.length > 500) return ElMessage.warning("一次最多搜索500个SKU");
  if (skus.join("\n").length > 12000)
    return ElMessage.warning("SKU内容过长，请分批搜索");
  q.value = skus.join(", ");
  skuSearchOpen.value = false;
  void load(true);
}
async function saveBatch() {
  if (!selected.value.length) return;
  saving.value = true;
  try {
    const result = await http.request<{ saved: number }>(
      "post",
      `${base}/batch-plans`,
      {
        data: {
          items: selected.value.map(row => ({
            id: row.id,
            version: row.version,
            text: batchText.value,
            deadline: batchDeadline.value || ""
          }))
        }
      }
    );
    batchEditing.value = false;
    clearSelection();
    ElMessage.success(`已保存${result.saved}条方案及费用预测`);
    await load();
  } catch (e) {
    ElMessage.error(clearanceError(e));
  } finally {
    saving.value = false;
  }
}
const reference = ref(new Date().toLocaleDateString("sv-SE"));
let timer: ReturnType<typeof setInterval> | undefined;
let sequence = 0;
let pollCount = 0;
let active = true;
async function load(reset = false) {
  if (reset) {
    page.value = 1;
    clearSelection();
  }
  const request = ++sequence;
  busy.value = true;
  try {
    const data = await http.request<{
      items: Item[];
      total: number;
      unfilled: number;
      filled: number;
      exceptions: number;
      warehouses: string[];
      sync: Record<string, string>;
      batchSummary: {
        amount: string;
        verified: number;
        pending: number;
        asOf: string[];
      };
      workCounts: { new: number; changed: number };
    }>("get", `${base}/items`, {
      params: {
        warehouse: warehouse.value,
        q: q.value,
        exceptions_only: exceptionsOnly.value,
        exceptions_all: true,
        unfilled: unfilled.value,
        filled: filled.value,
        page: page.value,
        work_state: workState.value
      }
    });
    if (request !== sequence) return;
    for (const row of data.items) {
      const draft = drafts.value[row.id];
      if (!draft || (!draft.saving && draft.text === draft.original)) {
        drafts.value[row.id] = {
          text: row.plan.text || "",
          original: row.plan.text || "",
          version: row.version,
          saving: false,
          error: ""
        };
      }
    }
    rows.value = data.items;
    total.value = data.total;
    missing.value = data.unfilled;
    filledCount.value = data.filled;
    exceptionTotal.value = data.exceptions || 0;
    warehouses.value = data.warehouses;
    sync.value = data.sync;
    batchSummary.value = data.batchSummary;
    workCounts.value = data.workCounts || { new: 0, changed: 0 };
    if (active && (!route.query.view || route.query.view === "ledger")) {
      const target = {
        path: route.path,
        query: {
          ...route.query,
          warehouse: warehouse.value || undefined,
          q: q.value || undefined,
          page: page.value > 1 ? page.value : undefined,
          work_state: workState.value || undefined,
          plan_state: exceptionsOnly.value
            ? "exceptions"
            : filled.value
              ? "filled"
              : unfilled.value
                ? "unfilled"
                : undefined
        }
      };
      if (router.resolve(target).fullPath !== route.fullPath)
        void router.replace(target);
    }
    error.value = "";
  } catch (e) {
    if (request === sequence) error.value = clearanceError(e);
  } finally {
    if (request === sequence) busy.value = false;
  }
}
async function refresh() {
  try {
    await http.request("post", `${base}/refresh`);
    sync.value.status = "running";
    ElMessage.success("正在读取五仓库存，完成后自动更新");
  } catch (e) {
    ElMessage.error(clearanceError(e));
  }
}
async function refreshBatches() {
  try {
    await http.request("post", `${base}/refresh-batches`);
    sync.value.status = "running";
    ElMessage.success("正在读取入库批次并回算超120天费用");
  } catch (e) {
    ElMessage.error(clearanceError(e));
  }
}
async function savePlan(row: Item) {
  const draft = draftFor(row);
  if (draft.saving || draft.text === draft.original) return;
  draft.saving = true;
  draft.error = "";
  try {
    const result = await http.request<Item>("put", `${base}/items/${row.id}`, {
      data: {
        version: draft.version,
        text: draft.text,
        deadline:
          planDeadline(draft.text) ||
          (readPlanChoice(draft.text).kind === "legacy"
            ? row.plan.deadline || ""
            : "")
      }
    });
    Object.assign(row, result);
    draft.text = result.plan.text || "";
    draft.original = draft.text;
    draft.version = result.version;
    ElMessage.success("方案及费用预测已保存");
    await load();
    emit("changed");
  } catch (e) {
    draft.error = clearanceError(e);
  } finally {
    draft.saving = false;
  }
}
async function deleteRow(row: Item) {
  deleting.value = row.id;
  try {
    await ElMessageBox.confirm(
      `删除 ${row.warehouse} 的 ${row.sku} 整条日常记录？删除后不再显示，也不进入后续新流程和日常导出；每日同步不会自动恢复。已有流程、审批及原始库存依据保留。`,
      "删除商品记录",
      {
        type: "warning",
        confirmButtonText: "删除整条",
        cancelButtonText: "取消"
      }
    );
    await http.request(
      "delete",
      `/api/procurement-clearance/daily-products/${row.id}`,
      { data: { version: row.version } }
    );
    delete drafts.value[row.id];
    clearSelection();
    await load();
    emit("changed");
    ElMessage.success("整条日常记录已删除");
  } catch (e) {
    if (e !== "cancel" && e !== "close") ElMessage.error(clearanceError(e));
  } finally {
    deleting.value = "";
  }
}
async function previewImport() {
  if (!importFile.value || !reference.value) return;
  saving.value = true;
  const data = new FormData();
  data.append("file", importFile.value);
  data.append("reference", reference.value);
  try {
    const result = await http.request<{ items: ImportRow[] }>(
      "post",
      `${base}/import-preview`,
      { data }
    );
    importRows.value = result.items;
  } catch (e) {
    ElMessage.error(clearanceError(e));
  } finally {
    saving.value = false;
  }
}
async function applyImport() {
  const items = importRows.value
    .filter(r => r.matched)
    .map(r => ({
      id: r.id,
      version: r.version,
      text: r.text,
      deadline: r.deadline || ""
    }));
  if (!items.length) return;
  saving.value = true;
  try {
    await http.request("post", `${base}/import`, { data: { items } });
    importing.value = false;
    ElMessage.success(`已导入${items.length}条方案`);
    await load();
  } catch (e) {
    ElMessage.error(clearanceError(e));
  } finally {
    saving.value = false;
  }
}
const status = (value?: string) =>
  ({ approved: "已审批", pending: "审批中", draft: "待审批" })[value || ""] ||
  "未填写";
onActivated(() => {
  active = true;
  if (
    !busy.value &&
    !editing.value &&
    !correcting.value &&
    !deleting.value &&
    !importing.value &&
    !batchEditing.value &&
    !selected.value.length &&
    !skuSearchOpen.value
  )
    void load();
});
onMounted(() => {
  void load();
  timer = setInterval(() => {
    pollCount++;
    if (
      active &&
      document.visibilityState === "visible" &&
      !excludedOpen.value &&
      !busy.value &&
      !editing.value &&
      !correcting.value &&
      !deleting.value &&
      !importing.value &&
      !batchEditing.value &&
      !selected.value.length &&
      !skuSearchOpen.value &&
      (sync.value.status === "running" || pollCount % 6 === 0)
    )
      void load();
  }, 5000);
});
onDeactivated(() => {
  active = false;
  sequence++;
  busy.value = false;
});
onUnmounted(() => {
  sequence++;
  if (timer) clearInterval(timer);
});
</script>

<template>
  <ProductCorrection
    :identity="correcting"
    @close="correcting = ''"
    @saved="
      load();
      emit('changed');
    "
  />
  <SectionCard
    class="clearance-work-surface"
    title="每日库存与方案"
    :subtitle="
      readOnly
        ? '库存及费用只读查询；留仓许可请查看批准留仓核对。'
        : '维护日常库存与方案；新流程沿用已保存内容，审批版本保留。'
    "
  >
    <template #extra
      ><div class="daily-plan-actions"><slot name="actions" /></div
    ></template>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert
      v-if="sync.error"
      :title="sync.error"
      type="warning"
      :closable="false"
    />
    <p>
      最近库存取数完成（北京时间）：{{ syncTime(sync.queriedAt) }} ·
      {{
        sync.status === "running"
          ? "库存或批次费用刷新中，以下为上次成功结果"
          : "计划每天03:15同步，也可手动刷新"
      }}
    </p>
    <SelectionBar
      v-if="selected.length && !readOnly"
      :count="selected.length"
      unit="条"
      @clear="clearSelection"
    >
      <el-button class="studio-primary" @click="openBatch"
        >批量填写运营方案</el-button
      >
      <span>可翻页继续勾选；取消选择后恢复搜索</span>
    </SelectionBar>
    <div v-else class="retention-tools">
      <el-select
        v-model="warehouse"
        placeholder="全部仓库"
        clearable
        aria-label="仓库"
        @change="load(true)"
        ><el-option v-for="w in warehouses" :key="w" :label="w" :value="w"
      /></el-select>
      <el-input
        v-model="q"
        placeholder="搜索SKU（支持多个）"
        clearable
        @keyup.enter="load(true)"
      />
      <el-button class="studio-ghost" @click="load(true)">搜索</el-button>
      <el-button
        :class="workState === 'new' ? 'studio-primary' : 'studio-ghost'"
        @click="
          workState = workState === 'new' ? '' : 'new';
          load(true);
        "
        >新进入超120天（{{ workCounts.new }}）</el-button
      >
      <el-button
        :class="workState === 'changed' ? 'studio-primary' : 'studio-ghost'"
        @click="
          workState = workState === 'changed' ? '' : 'changed';
          load(true);
        "
        >填写后数量变化（{{ workCounts.changed }}）</el-button
      >
      <el-button v-if="!readOnly" class="studio-ghost" @click="loadExcluded"
        >已删除记录</el-button
      >
      <el-button
        class="studio-ghost"
        @click="
          skuDraft = q;
          skuSearchOpen = true;
        "
        >批量搜索SKU</el-button
      >
      <el-button
        :class="exceptionsOnly ? 'studio-primary' : 'studio-ghost'"
        :aria-pressed="exceptionsOnly"
        :disabled="busy"
        @click="
          exceptionsOnly = !exceptionsOnly;
          unfilled = false;
          filled = false;
          load(true);
        "
      >
        {{ `只看异常（${exceptionTotal}）` }}
      </el-button>
      <el-button
        :class="filled ? 'studio-primary' : 'studio-ghost'"
        :aria-pressed="filled"
        :disabled="busy"
        @click="
          filled = !filled;
          unfilled = false;
          exceptionsOnly = false;
          load(true);
        "
      >
        {{ `查看已填写（${filledCount}）` }}
      </el-button>
      <el-checkbox
        v-model="unfilled"
        @change="
          exceptionsOnly = false;
          filled = false;
          load(true);
        "
        >只看未填写（{{ missing }}）</el-checkbox
      >
      <el-dropdown
        v-if="!readOnly"
        trigger="click"
        @command="
          command => {
            if (command === 'inventory') refresh();
            else if (command === 'batches') refreshBatches();
            else {
              importing = true;
              importRows = [];
            }
          }
        "
      >
        <el-button class="studio-ghost">库存更新与导入 ▾</el-button>
        <template #dropdown
          ><el-dropdown-menu>
            <el-dropdown-item
              command="inventory"
              :disabled="sync.status === 'running'"
              >刷新领星库存及费用</el-dropdown-item
            >
            <el-dropdown-item
              command="batches"
              :disabled="sync.status === 'running'"
              >刷新批次累计费用</el-dropdown-item
            >
            <el-dropdown-item command="import">导入历史方案</el-dropdown-item>
          </el-dropdown-menu></template
        >
      </el-dropdown>
    </div>
    <p>
      <el-button
        class="studio-primary"
        :loading="downloading"
        @click="downloadFees"
        >下载费用清单（当前筛选）</el-button
      >
      <el-popover trigger="click" width="380">
        <template #reference
          ><el-button class="studio-ghost"
            >费用计算与导出口径</el-button
          ></template
        >
        <p>导出当前筛选的全部页，包含仓库汇总、商品费用和入库批次依据。</p>
        <p>
          成品 ¥0.30/个/月，子体
          ¥0.10/个/月；未填方案也显示当前每月仓储费。延长预算按自然月实际天数折算，含起止日，假设数量不变，不代表实际结算。
        </p>
      </el-popover>
      按当前筛选导出全部页。
    </p>
    <p v-if="batchSummary">
      <strong
        >已填写 {{ filledCount }} 条 · 未填写 {{ missing }} 条 · 异常方案
        {{ exceptionTotal }} 条</strong
      ><br />
      <strong>已核对超120天累计费：¥{{ batchSummary.amount }}</strong> · 已核对
      {{ batchSummary.verified }} 条，待读取/核对 {{ batchSummary.pending }} 条
      · 截至 {{ batchSummary.asOf.join("、") || "尚未计算" }}（当前筛选范围）
    </p>
    <div :inert="busy || undefined">
      <el-table
        ref="table"
        v-loading="busy"
        :data="rows"
        class="clearance-data-table studio-table"
        row-key="id"
        @selection-change="selected = $event"
      >
        <el-table-column
          v-if="!readOnly"
          type="selection"
          reserve-selection
          width="48"
          fixed="left"
        />
        <el-table-column type="expand"
          ><template #default="{ row }"
            ><div class="retention-detail">
              <p>父体：{{ row.parents.join("、") || "无组合父体引用" }}</p>
              <p v-for="(n, age) in row.ages" :key="age">{{ age }}：{{ n }}</p>
              <p>
                每月仓储费：{{ row.aged120 }} × ¥{{ row.fee.rate }} = ¥{{
                  row.fee.monthlyAmount
                }}；延长预算： {{ row.fee.quantity }} × ¥{{ row.fee.rate }} ×
                {{ row.fee.months ?? "待确认" }}个月；开始日期
                {{ row.fee.startDate }}
              </p>
              <p>方案更新时间：{{ row.plan.updatedAt || "尚未填写" }}</p>
              <p v-if="row.workState === 'changed'">
                领星数量在上次填写或核对后发生变化，请核对现有方案；已保存方案没有被自动清空。
              </p>
              <p v-if="row.quantityCorrectionActive">
                当前使用人工数量，保留至关联批次所需审批完整结束。领星原始在仓：{{
                  row.rawQuantities?.stock ?? "待核对"
                }}；原始超120天：{{ row.rawQuantities?.aged120 ?? "待核对" }}。
              </p>
              <template v-if="row.batchCosts">
                <p>
                  累计费截至
                  {{
                    row.batchCosts.asOf
                  }}，按当前剩余良品从库龄第121天回算。批次入库时间为领星最后一次入库时间，按日期计天；不是历史每日库存账单。
                </p>
                <p v-if="row.batchCosts.notes?.length">
                  待核对：{{
                    row.batchCosts.notes.join("；")
                  }}。已识别批次小计：{{
                    row.batchCosts.knownSubtotal == null
                      ? "无法计算"
                      : "¥" + row.batchCosts.knownSubtotal
                  }}，不作为完整金额。
                </p>
                <el-table
                  :data="row.batchCosts.batches"
                  class="clearance-data-table studio-table"
                  max-height="320"
                >
                  <el-table-column
                    prop="batchNo"
                    label="入库批次"
                    min-width="150"
                  />
                  <el-table-column
                    prop="inboundAt"
                    label="入库时间"
                    min-width="155"
                  />
                  <el-table-column
                    prop="quantity"
                    label="剩余良品"
                    width="100"
                    align="right"
                  />
                  <el-table-column
                    prop="ageDays"
                    label="在仓天数"
                    width="95"
                    align="right"
                  />
                  <el-table-column
                    prop="chargeStart"
                    label="计费起始日"
                    width="130"
                  />
                  <el-table-column
                    prop="chargeDays"
                    label="收费天数"
                    width="95"
                    align="right"
                  />
                  <el-table-column label="批次费用" width="110" align="right"
                    ><template #default="{ row: batch }">{{
                      batch.amount == null ? "缺入库时间" : "¥" + batch.amount
                    }}</template></el-table-column
                  >
                  <el-table-column
                    label="各月折算（收费天数/月天数）"
                    min-width="230"
                    ><template #default="{ row: batch }">{{
                      batch.segments
                        ?.map(s => `${s.month}：${s.days}/${s.daysInMonth}`)
                        .join("；") || "未开始收费"
                    }}</template></el-table-column
                  >
                </el-table>
              </template>
            </div></template
          ></el-table-column
        >
        <el-table-column label="商品" min-width="230">
          <template #default="{ row }">
            <ProductIdentity
              :sku="row.sku"
              :name="row.name"
              :image-url="row.imageUrl"
            >
              <div class="owner-group">{{ row.isChild ? "子体" : "成品" }}</div>
              <el-tag v-if="row.workState" type="warning">{{
                row.workState === "new" ? "新进入超120天" : "填写后数量变化"
              }}</el-tag>
              <el-tag v-if="row.quantityCorrectionActive" type="info"
                >人工数量 · 审批结束后到期</el-tag
              >
              <el-button
                v-if="row.workState && !readOnly"
                class="studio-ghost"
                :disabled="editing || busy"
                @click="acknowledge(row)"
                >已核对，保留原方案</el-button
              >
            </ProductIdentity>
            <PurchasePlans
              :context="{ identity: row.id }"
              :label="`查看${row.sku}采购计划`"
            />
            <el-button
              v-if="!readOnly && !wideTable"
              class="studio-ghost product-edit-action"
              @click="correcting = row.id"
              >编辑商品信息</el-button
            >
            <el-button
              v-if="!readOnly && !wideTable"
              class="studio-danger product-edit-action"
              :disabled="!!deleting"
              @click="deleteRow(row)"
              >删除</el-button
            >
          </template>
        </el-table-column>
        <el-table-column label="负责人 / 组别" min-width="150">
          <template #default="{ row }">
            <div>
              {{ row.displayCreator || row.planCreator || "负责人待核对" }}
            </div>
            <div class="owner-group">{{ row.group || "组别待核对" }}</div>
          </template>
        </el-table-column>
        <el-table-column label="填写运营方案" min-width="360">
          <template #default="{ row }">
            <span v-if="readOnly">{{
              row.plan.text || "未填写（默认延长）"
            }}</span>
            <div v-else class="daily-plan-cell">
              <PlanChoice
                v-model="draftFor(row).text"
                :saved-value="draftFor(row).original"
                :disabled="draftFor(row).saving"
                :label="`${row.sku} 运营方案`"
                :product-context="{ identity: row.id }"
                @transferred="
                  delete drafts[row.id];
                  load();
                "
              />
              <template v-if="draftFor(row).text !== draftFor(row).original">
                <div class="daily-plan-actions">
                  <el-button
                    class="studio-primary"
                    :loading="draftFor(row).saving"
                    @click="savePlan(row)"
                    >保存方案</el-button
                  >
                  <el-button
                    class="studio-ghost"
                    :disabled="draftFor(row).saving"
                    @click="delete drafts[row.id]"
                    >取消修改</el-button
                  >
                </div>
              </template>
              <el-alert
                v-if="draftFor(row).error"
                :title="draftFor(row).error"
                type="error"
                :closable="false"
              />
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="warehouse" label="仓库" min-width="125" />
        <el-table-column
          prop="aged120"
          label="超120天数量"
          width="120"
          align="right"
        />
        <el-table-column label="延长截止日期" width="130"
          ><template #default="{ row }">{{
            row.plan.deadline || "未指定（可留空）"
          }}</template></el-table-column
        >
        <el-table-column label="每月仓储费" width="125" align="right">
          <template #default="{ row }"
            >¥{{ row.fee.monthlyAmount }}/月</template
          >
        </el-table-column>
        <el-table-column label="超120天累计费" width="145" align="right">
          <template #default="{ row }">{{
            row.batchCosts?.status === "calculated"
              ? "¥" + row.batchCosts.amount
              : row.batchCosts?.status === "needs_review"
                ? "待核对批次数量/日期"
                : row.batchCosts?.status === "error"
                  ? "批次读取失败"
                  : "待读取批次"
          }}</template>
        </el-table-column>
        <el-table-column label="延长预算" width="120" align="right"
          ><template #default="{ row }">{{
            row.fee.status === "disposal"
              ? "弃置不计费"
              : row.fee.status === "exception"
                ? "异常不作预测"
                : row.fee.status === "expired"
                  ? "期限已过"
                  : row.fee.amount === null
                    ? "未指定发走月份"
                    : "¥" + row.fee.amount
          }}</template></el-table-column
        >
        <el-table-column label="方案状态" width="95"
          ><template #default="{ row }">{{
            row.plan.text?.trim() ? status(row.plan.status) : "未填写"
          }}</template></el-table-column
        >
        <el-table-column
          v-if="!readOnly && wideTable"
          label="操作"
          fixed="right"
          width="156"
          class-name="clearance-row-actions"
          ><template #default="{ row }"
            ><el-button class="studio-ghost" @click="correcting = row.id"
              >编辑商品信息</el-button
            ><el-button
              class="studio-danger"
              :disabled="!!deleting"
              @click="deleteRow(row)"
              >删除</el-button
            ></template
          ></el-table-column
        >
      </el-table>
      <el-pagination
        v-model:current-page="page"
        :page-size="20"
        :total="total"
        layout="total, prev, pager, next"
        @current-change="load()"
      />
    </div>
    <el-dialog
      v-model="excludedOpen"
      class="clearance-dialog"
      title="已删除日常记录"
      width="min(960px,94vw)"
    >
      <p>
        原始库存与已有流程保留。恢复后重新进入日常列表和后续新流程；当前已无超120天库存的商品不会出现在超120天列表中。
      </p>
      <el-table
        v-loading="excludedBusy"
        :data="excludedData.items"
        class="clearance-data-table studio-table"
        empty-text="暂无已删除记录"
      >
        <el-table-column label="商品" min-width="250"
          ><template #default="{ row }"
            ><ProductIdentity
              :sku="row.sku"
              :name="row.name"
              :image-url="row.imageUrl" /></template
        ></el-table-column>
        <el-table-column prop="warehouse" label="仓库" min-width="140" />
        <el-table-column
          prop="stock"
          label="保留的在仓记录"
          width="110"
          align="right"
        />
        <el-table-column label="操作" width="140"
          ><template #default="{ row }"
            ><el-button
              class="studio-primary"
              :disabled="excludedBusy"
              @click="restore(row)"
              >恢复日常记录</el-button
            ></template
          ></el-table-column
        >
      </el-table>
      <el-pagination
        v-model:current-page="excludedPage"
        :total="excludedData.total"
        :page-size="20"
        layout="total, prev, pager, next"
        @current-change="loadExcluded"
      />
    </el-dialog>
  </SectionCard>
  <el-dialog
    v-model="skuSearchOpen"
    class="clearance-dialog"
    title="批量搜索SKU"
    width="min(560px, 92vw)"
  >
    <p>
      每行一个SKU，也支持空格、逗号或分号分隔，最多500个。多个SKU精确匹配，单个SKU支持模糊搜索。
    </p>
    <el-input
      v-model="skuDraft"
      aria-label="批量SKU"
      type="textarea"
      :rows="6"
      maxlength="12000"
      placeholder="粘贴SKU列表"
    />
    <template #footer>
      <el-button class="studio-ghost" @click="skuSearchOpen = false"
        >取消</el-button
      >
      <el-button class="studio-primary" @click="applySkuSearch"
        >搜索这些SKU</el-button
      >
    </template>
  </el-dialog>
  <el-dialog
    v-model="batchEditing"
    class="clearance-dialog"
    title="批量填写运营方案"
    width="min(680px, 92vw)"
    :close-on-click-modal="!saving"
    :show-close="!saving"
  >
    <p>
      将统一覆盖已选{{
        selected.length
      }}条商品的运营方案和延长截止日期。修改后成为待审批版本，保留原审批历史。
    </p>
    <el-table
      :data="selected"
      max-height="220"
      class="clearance-data-table studio-table"
    >
      <el-table-column prop="warehouse" label="仓库" />
      <el-table-column prop="sku" label="SKU" />
      <el-table-column label="原方案"
        ><template #default="{ row }">{{
          row.plan.text || "未填写"
        }}</template></el-table-column
      >
    </el-table>
    <el-form label-position="top" :disabled="saving">
      <el-form-item label="统一运营方案">
        <PlanChoice v-model="batchText" label="统一处理方案" />
      </el-form-item>
      <el-form-item
        v-if="readPlanChoice(batchText).kind === 'legacy'"
        label="统一延长截止日期（非弃置用于费用预测）"
      >
        <el-date-picker
          v-model="batchDeadline"
          type="date"
          value-format="YYYY-MM-DD"
        />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button
        class="studio-ghost"
        :disabled="saving"
        @click="batchEditing = false"
        >取消</el-button
      >
      <el-button
        class="studio-primary"
        :loading="saving"
        :disabled="!selected.length"
        @click="saveBatch"
        >确认保存{{ selected.length }}条方案</el-button
      >
    </template>
  </el-dialog>
  <el-dialog
    v-model="importing"
    class="clearance-dialog"
    title="导入历史运营方案"
    width="85%"
  >
    <UploadTemplateLink kind="history-plans" name="历史运营方案导入模板" />
    <p>
      按工作表仓库及SKU精确匹配；先刷新领星库存。月份类方案建议月底，缺少填写日期的“本周/今天”不自动推断。
    </p>
    <input
      type="file"
      accept=".xlsx"
      aria-label="历史方案文件"
      @change="
        importFile = ($event.target as HTMLInputElement).files?.[0] || null
      "
    />
    <el-date-picker
      v-model="reference"
      type="date"
      value-format="YYYY-MM-DD"
      placeholder="原文件参考日期"
    />
    <el-button class="studio-primary" :loading="saving" @click="previewImport"
      >预览匹配与建议日期</el-button
    >
    <el-table
      :data="importRows"
      max-height="440"
      class="clearance-data-table studio-table"
      ><el-table-column prop="warehouse" label="仓库" /><el-table-column
        prop="sku"
        label="SKU" /><el-table-column
        prop="text"
        label="原方案" /><el-table-column label="匹配"
        ><template #default="{ row }">{{
          row.matched ? "可导入" : "实时超龄库存未匹配，不导入"
        }}</template></el-table-column
      ><el-table-column label="建议截止日期（可修改）" min-width="200"
        ><template #default="{ row }"
          ><el-date-picker
            v-model="row.deadline"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="需人工确认" /></template></el-table-column
    ></el-table>
    <template #footer
      ><el-button class="studio-ghost" @click="importing = false"
        >取消</el-button
      ><el-button
        class="studio-primary"
        :loading="saving"
        :disabled="!importRows.some(r => r.matched)"
        @click="applyImport"
        >确认导入匹配方案</el-button
      ></template
    >
  </el-dialog>
</template>

<style scoped>
.daily-plan-cell {
  display: grid;
  gap: 8px;
}
.product-edit-action {
  margin-top: 8px;
}
.daily-plan-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.daily-plan-actions .el-button + .el-button {
  margin-left: 0;
}
.owner-group {
  color: var(--ink-muted);
}
.retention-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-block: 16px;
}
.retention-tools :deep(.el-select),
.retention-tools :deep(.el-input) {
  width: 210px;
}
p {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  margin-block: 12px;
}
.retention-detail {
  padding: 16px;
}
@media (max-width: 640px) {
  .retention-tools :deep(.el-select),
  .retention-tools :deep(.el-input) {
    width: 100%;
  }
  .retention-tools .el-button + .el-button {
    margin-left: 0;
  }
}
</style>

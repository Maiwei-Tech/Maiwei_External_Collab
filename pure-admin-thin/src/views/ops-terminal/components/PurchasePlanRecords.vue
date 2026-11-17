<script setup lang="ts">
import { onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import { useUserStoreHook } from "@/store/modules/user";
import { fetchPurchasePlanRecords, reconcilePurchasePlanRecord, retryPurchasePlanRecord, type PurchasePlanRecord } from "@/api/purchase-plan-records";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";

const props = defineProps<{ active: boolean }>();
const emit = defineEmits<{ updated: []; "busy-change": [value: boolean] }>();
const user = useUserStoreHook();
const rows = ref<PurchasePlanRecord[]>([]), page = ref(1), total = ref(0);
const scope = ref<"all" | "mine">("mine");
const busy = ref(false), error = ref("");
let generation = 0, timer: ReturnType<typeof setTimeout> | undefined;
let controller: AbortController | undefined;
let lastCheckedId = "";
const pending = (row: PurchasePlanRecord) => row.can_reconcile !== false && (["checking", "running", "unknown"].includes(row.status)
  || (row.status === "prepared" && row.result.rejected_before_create === true));
const label = (row: PurchasePlanRecord) => row.result.rejected_before_create && row.status === "prepared" ? "提交失败" :
  ({ prepared: "未提交", checking: "提交前核查中", running: "提交中", unknown: "提交超时，待核查",
    failed: row.result.retry_action_id ? "提交失败，已重提" : row.can_retry ? "提交失败，可重提" : "提交失败", success: "已创建" }[row.status] || row.status);
const tone = (row: PurchasePlanRecord) => row.status === "success" ? "success" : row.status === "failed" ? "danger" : pending(row) ? "warning" : "neutral";
const resultSummary = (row: PurchasePlanRecord) => row.result.ppg_sn || row.result.note || ({
  prepared: "仅保存预览，尚未发起创建",
  checking: "正在核查采购信息，尚未向领星发起创建",
  running: "正在向领星提交，等待创建结果",
  unknown: "创建结果待核，请核查原操作",
  failed: "本次未取得成功回执，请查看记录",
  success: "已创建，批次号待核实"
}[row.status] || "状态待核实");
const message = (cause: unknown) => {
  const detail = (cause as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === "string" ? detail : cause instanceof Error ? cause.message : "提交记录读取失败，请刷新重试。";
};
function stop() { generation++; controller?.abort(); controller = undefined; clearTimeout(timer); timer = undefined; lastCheckedId = ""; }
function schedule() {
  clearTimeout(timer);
  if (props.active && rows.value.some(pending)) timer = setTimeout(() => { void load(true); }, 10_000);
}
async function load(check = false) {
  if (!props.active || busy.value) return;
  const version = generation, account = user.username;
  const active = () => props.active && version === generation && account === user.username;
  controller = new AbortController();
  busy.value = true;
  error.value = "";
  try {
    const data = await fetchPurchasePlanRecords(page.value, controller.signal);
    if (!active()) return;
    rows.value = data.items; total.value = data.total; scope.value = data.scope === "all" ? "all" : "mine";
    if (check) {
      const waiting = rows.value.filter(pending);
      const next = waiting.length ? waiting[(waiting.findIndex(row => row.id === lastCheckedId) + 1) % waiting.length] : undefined;
      if (next) {
        const row = next;
        lastCheckedId = row.id;
        const result = await reconcilePurchasePlanRecord(row.id, controller.signal);
        if (!active()) return;
        Object.assign(row, result);
        row.can_retry = row.payload.plan_batch === true && result.status === "failed" && result.result.retry_allowed === true && !result.result.retry_action_id;
        row.can_reconcile = ["prepared", "checking", "running", "unknown"].includes(result.status);
      }
      emit("updated");
    }
  } catch (cause) { if (active()) error.value = message(cause); }
  finally { if (active()) { busy.value = false; schedule(); } }
}
async function checkRow(row: PurchasePlanRecord) {
  if (!props.active || busy.value || !row.can_reconcile) return;
  const version = generation, account = user.username;
  busy.value = true; error.value = "";
  lastCheckedId = row.id;
  try {
    const result = await reconcilePurchasePlanRecord(row.id);
    if (version !== generation || account !== user.username) return;
    Object.assign(row, result);
    row.can_retry = row.payload.plan_batch === true && result.status === "failed" && result.result.retry_allowed === true && !result.result.retry_action_id;
    row.can_reconcile = ["prepared", "checking", "running", "unknown"].includes(result.status);
    emit("updated");
  } catch (cause) { if (version === generation && account === user.username) error.value = message(cause); }
  finally { if (version === generation && account === user.username) { busy.value = false; schedule(); } }
}
async function retry(row: PurchasePlanRecord) {
  if (!props.active || busy.value || !row.can_retry) return;
  const version = generation, account = user.username;
  busy.value = true; emit("busy-change", true); error.value = "";
  try {
    const result = await retryPurchasePlanRecord(row.id);
    if (version !== generation || account !== user.username) return;
    if (result.status === "unknown") error.value = result.result.note || "重提结果待核查，请查看新记录。";
    emit("updated");
  } catch (cause) { if (version === generation && account === user.username) error.value = message(cause); }
  finally {
    if (version === generation && account === user.username) {
      const note = error.value;
      busy.value = false; emit("busy-change", false); page.value = 1;
      await load();
      if (note) error.value = note;
    }
  }
}
function changePage(value: number) { page.value = value; lastCheckedId = ""; void load(true); }
watch(() => [props.active, user.username] as const, () => {
  stop(); busy.value = false; rows.value = []; total.value = 0; scope.value = "mine"; error.value = "";
  if (props.active) { page.value = 1; void load(true); }
}, { immediate: true });
onBeforeUnmount(stop); onDeactivated(stop);
defineExpose({ load });
</script>

<template>
  <section class="purchase-records" :aria-label="scope === 'all' ? '全部采购提交记录' : '我的采购提交记录'">
    <div class="record-tools"><span>{{ scope === 'all' ? '全部提交记录' : '我的提交记录' }} · {{ total }} 笔</span><el-button class="studio-ghost" :loading="busy" @click="load(true)">刷新并核查</el-button></div>
    <p class="record-note">提交处理中满2分钟后，在此页自动核查；确认未创建可按原清单重提，原记录保留。</p>
    <p v-if="error" class="record-error" role="alert">{{ error }}</p>
    <el-table :data="rows" row-key="id" class="studio-table" :aria-busy="busy" max-height="100%">
      <el-table-column type="expand"><template #default="{ row }">
        <div class="record-detail"><p>操作编号：{{ row.id }}</p><p v-if="row.result.note">{{ row.result.note }}</p>
          <p v-if="row.payload.request?.remark">批次备注：{{ row.payload.request.remark }}</p>
          <p v-if="row.result.retry_action_id">已关联重提记录：{{ row.result.retry_action_id }}</p>
          <el-table :data="row.rows" class="studio-table" max-height="360">
            <el-table-column prop="sku" label="SKU" min-width="160" />
            <el-table-column v-if="row.source === 'catalog'" label="采购员（提交时）" min-width="180"><template #default="{ row: item }">{{ item.purchaser || '历史未记录' }}</template></el-table-column>
            <el-table-column label="店铺" min-width="140"><template #default="{ row: item }">{{ item.shop_name || '店铺名称未读取' }}</template></el-table-column>
            <el-table-column label="仓库" min-width="140"><template #default="{ row: item }">{{ item.warehouse_name || '仓库名称未读取' }}</template></el-table-column>
            <el-table-column prop="quantity" label="采购量（件）" width="125" align="right" />
            <el-table-column prop="remark" label="产品备注" min-width="180" show-overflow-tooltip />
          </el-table>
        </div>
      </template></el-table-column>
      <el-table-column prop="created_at" label="记录时间" min-width="180" />
      <el-table-column v-if="scope === 'all'" prop="owner_name" label="提交人" min-width="120" />
      <el-table-column label="商品 / 件数" min-width="160"><template #default="{ row }">{{ row.sku_count }} 个SKU · {{ row.quantity }} 件</template></el-table-column>
      <el-table-column label="状态" min-width="170"><template #default="{ row }"><StatusBadge :tone="tone(row)">{{ label(row) }}</StatusBadge></template></el-table-column>
      <el-table-column label="领星批次 / 结果" min-width="220"><template #default="{ row }">{{ resultSummary(row) }}</template></el-table-column>
      <el-table-column label="批次备注" min-width="240"><template #default="{ row }"><span class="record-batch-remark">{{ row.payload.request?.remark?.trim() || '—' }}</span></template></el-table-column>
      <el-table-column label="操作" width="175"><template #default="{ row }"><el-button v-if="row.can_retry" class="studio-ghost" :disabled="busy" @click="retry(row)">按原清单重提</el-button><el-button v-else-if="row.can_reconcile" class="studio-ghost" :disabled="busy" @click="checkRow(row)">核查原结果</el-button><span v-else>{{ row.result.retry_action_id ? '已重提' : '—' }}</span></template></el-table-column>
      <template #empty><EmptyState title="还没有采购提交记录" size="compact" /></template>
    </el-table>
    <el-pagination v-if="total > 20" :current-page="page" :total="total" :page-size="20" :disabled="busy" layout="prev, pager, next" @current-change="changePage" />
  </section>
</template>

<style scoped>
.purchase-records { display: flex; flex: 1; flex-direction: column; gap: 12px; min-height: 0; overflow: auto; font-size: var(--text-reading); }
.record-tools { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.record-note { margin: 0; color: var(--ink-muted); }
.record-error { margin: 0; color: var(--danger-ink); }
.record-detail { padding: 16px; color: var(--ink-body); overflow-wrap: anywhere; }
.record-detail p { margin: 0 0 12px; }
.record-batch-remark { white-space: pre-wrap; overflow-wrap: anywhere; }
.purchase-records :deep(.el-table__empty-text) { width: 100%; line-height: normal; }
</style>

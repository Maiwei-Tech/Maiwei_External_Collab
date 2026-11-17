<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { http } from "@/utils/http";
import type { TrackTask } from "@/api/restock-tracking";
import type { PurchaseAction } from "@/api/purchase-actions";

const props = defineProps<{ task: TrackTask }>();
const emit = defineEmits<{ close: []; updated: [] }>();
const base = `/api/puhuo-supply/tasks/${props.task.id}/purchase`;
const busy = ref(false);
const error = ref("");
const action = ref<PurchaseAction | null>(null);
interface PurchaseEvidence {
  stage: string | null;
  plans: { plan_sn: string; qty: number; status: string }[];
  orders: {
    order_sn: string;
    purchased: number;
    pending: number;
    entered: number;
    status: string;
  }[];
  updatedAt: string | null;
}
const purchase = ref<PurchaseEvidence | null>(null);
const hasPurchase = computed(() =>
  Boolean(
    purchase.value?.stage ||
      purchase.value?.plans.length ||
      purchase.value?.orders.length
  )
);
const purchaseNote = computed(() => {
  switch (purchase.value?.stage) {
    case "采购进度待同步":
      return "原采购计划已完成，等待对应采购单据同步；不代表货已到，不要重复创建采购计划。";
    case "已到货":
      return "已匹配的采购记录显示货已到，请核对下方入库数量；这些记录按本地SKU匹配，可能供多个店铺共用。";
    case "采购在途":
      return "已有采购单，继续跟进采购到货，不要重复创建采购计划。";
    case "采购结果待核":
      return "原采购提交结果需要核实，请查看办理结果，不要重新创建采购计划。";
    default:
      return "已有采购记录，请跟进下方原单据；无需返回补货建议重新确认，也不能重复创建采购计划。";
  }
});
const options = ref<{
  quantity: number;
  store: string;
  sku: string;
  warehouses: { wid: number; name: string }[];
  default_wid: number | null;
}>();
const wid = ref<number>();
const expectDate = ref("");
const remark = ref("");
const checked = ref(false);
const needsReadback = ref(false);
const planSn = ref("");

async function run(operation: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await operation();
  } catch (e: any) {
    error.value =
      typeof e?.response?.data?.detail === "string"
        ? e.response.data.detail
        : `请求未完成。请点“${hasPurchase.value ? "刷新采购记录与办理结果" : "读取门户提交记录"}”核对；若已点击提交，不要重新建单。`;
  } finally {
    busy.value = false;
  }
}
async function readResult() {
  const data = await http.request<{
    action: PurchaseAction | null;
    purchase: PurchaseEvidence;
  }>("get", base);
  action.value = data.action;
  purchase.value = data.purchase;
  options.value = undefined;
  needsReadback.value = false;
  checked.value = false;
  if (!action.value && !hasPurchase.value) await form();
}
async function form() {
  if (hasPurchase.value) return;
  options.value = await http.request("get", `${base}/options`, {
    timeout: 60000
  });
  wid.value = options.value?.default_wid ?? undefined;
  action.value = null;
  checked.value = false;
}
onMounted(() => run(readResult));
function preview() {
  if (hasPurchase.value) return;
  void run(async () => {
    action.value = await http.request("post", `${base}/preview`, {
      data: {
        version: props.task.version,
        wid: wid.value,
        expect_date: expectDate.value || null,
        remark: remark.value
      },
      timeout: 120000
    });
    checked.value = false;
  });
}
function execute() {
  if (
    !action.value ||
    !checked.value ||
    needsReadback.value ||
    action.value.status !== "prepared" ||
    hasPurchase.value
  )
    return;
  void run(async () => {
    needsReadback.value = true;
    checked.value = false;
    action.value = await http.request(
      "post",
      `${base}/${action.value!.id}/execute`,
      { timeout: 120000 }
    );
    needsReadback.value = false;
    emit("updated");
  });
}
function verify() {
  if (!action.value) return;
  void run(async () => {
    action.value = await http.request(
      "post",
      `${base}/${action.value!.id}/verify`,
      {
        data: { planSn: planSn.value.trim() },
        timeout: 90000
      }
    );
    needsReadback.value = false;
    checked.value = false;
    emit("updated");
  });
}
</script>

<template>
  <el-dialog
    :model-value="true"
    :title="hasPurchase || action ? '采购记录与办理结果' : '创建领星采购计划'"
    width="min(640px, calc(100vw - 24px))"
    :close-on-click-modal="false"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @close="emit('close')"
  >
    <p>
      {{ task.store }} · {{ task.productName || task.asin }} ·
      {{ task.localSku }}
    </p>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <section v-if="hasPurchase" aria-label="已有采购记录">
      <el-alert
        :title="purchase?.stage || '已有采购记录'"
        :description="purchaseNote"
        type="info"
        :closable="false"
        show-icon
      />
      <p v-if="purchase?.plans.length || purchase?.orders.length">
        按本地SKU匹配，可能供多个店铺共用，不代表全部数量都属于本店。
      </p>
      <el-table
        v-if="purchase?.plans.length"
        :data="purchase.plans"
        aria-label="已有采购计划"
      >
        <el-table-column prop="plan_sn" label="采购计划号" min-width="150" />
        <el-table-column prop="qty" label="数量（件）" width="100" />
        <el-table-column prop="status" label="单据状态" min-width="120" />
      </el-table>
      <el-table
        v-if="purchase?.orders.length"
        :data="purchase.orders"
        aria-label="已有采购单"
      >
        <el-table-column prop="order_sn" label="采购单号" min-width="150" />
        <el-table-column prop="purchased" label="采购量" width="85" />
        <el-table-column prop="pending" label="待到货" width="85" />
        <el-table-column prop="entered" label="已入库" width="85" />
        <el-table-column prop="status" label="单据状态" min-width="110" />
      </el-table>
      <p v-else-if="purchase?.plans.length">
        {{
          purchase?.stage === "采购进度待同步"
            ? "尚未同步到对应采购单，请采购负责人核对原计划的转单记录；不要重新创建采购计划。"
            : "尚未匹配到对应采购单，请采购负责人跟进原计划。"
        }}
      </p>
    </section>
    <template v-if="action">
      <el-descriptions :column="1" border>
        <el-descriptions-item label="采购店铺">{{
          action.payload.shop
        }}</el-descriptions-item>
        <el-descriptions-item label="采购数量"
          >{{
            action.payload.request?.data[0]?.quantity_plan
          }}
          件（已记录的新采购量）</el-descriptions-item
        >
        <el-descriptions-item label="入库仓库">{{
          action.payload.warehouse?.name
        }}</el-descriptions-item>
        <el-descriptions-item label="操作编号">{{
          action.id
        }}</el-descriptions-item>
      </el-descriptions>
      <el-alert
        v-if="needsReadback"
        title="尚未收到提交结果，请先读取门户提交记录；读取前不能再次提交。"
        type="warning"
        :closable="false"
      />
      <template
        v-if="action.status === 'prepared' && !needsReadback && !hasPurchase"
      >
        <p>
          点击“确认创建领星采购计划”后，才会在领星创建采购计划；这还不是采购下单。数量不含从本地仓发的部分，需要改量请返回任务重新记录决定。
        </p>
        <el-checkbox v-model="checked" :disabled="busy"
          >已核对店铺、数量和仓库，确认创建采购计划</el-checkbox
        >
      </template>
      <el-alert
        v-else-if="!needsReadback && action.status !== 'prepared'"
        :type="action.status === 'success' ? 'success' : 'warning'"
        :closable="false"
        :title="
          action.status === 'success' ? '采购计划已创建' : '采购提交结果待核实'
        "
        :description="
          (hasPurchase && action.status === 'success'
            ? purchaseNote
            : action.result.note) ||
          (action.status === 'success'
            ? '领星采购计划已创建，后续仍需采购下单。'
            : '请点“到领星核实原提交”，只核实并恢复记录，不会重新建单。')
        "
      />
      <el-form
        v-if="action.status === 'unknown' || action.status === 'running'"
        label-position="top"
      >
        <el-form-item label="领星采购计划号（旧操作必填，新操作可选）">
          <el-input
            v-model="planSn"
            :disabled="busy"
            placeholder="例如 PP123；先到领星核对该店铺、SKU和数量"
          />
        </el-form-item>
      </el-form>
      <p v-if="action.result.plan_sns?.length">
        采购计划号：{{
          action.result.plan_sns.join("、")
        }}。后续采购进度由已有同步自动更新。
      </p>
    </template>
    <el-form v-else-if="options" label-position="top" @submit.prevent="preview">
      <p>
        新采购 {{ options.quantity }} 件，采购店铺为
        {{ options.store }}。数量取已记录的运营决定。
      </p>
      <el-form-item label="入库仓库" required
        ><el-select v-model="wid" :disabled="busy" placeholder="请选择仓库"
          ><el-option
            v-for="w in options.warehouses"
            :key="w.wid"
            :label="w.name"
            :value="w.wid" /></el-select
      ></el-form-item>
      <el-form-item label="期望到货日期（选填）"
        ><el-date-picker
          v-model="expectDate"
          :disabled="busy"
          value-format="YYYY-MM-DD"
      /></el-form-item>
      <el-form-item label="采购备注（选填）"
        ><el-input
          v-model="remark"
          type="textarea"
          maxlength="400"
          :disabled="busy"
      /></el-form-item>
    </el-form>
    <p v-else-if="busy">正在读取采购信息…</p>
    <template #footer>
      <el-button :disabled="busy" @click="emit('close')">关闭</el-button>
      <el-button :disabled="busy" @click="run(readResult)">{{
        hasPurchase ? "刷新采购记录与办理结果" : "读取门户提交记录"
      }}</el-button>
      <el-button
        v-if="action?.status === 'prepared' && !needsReadback && !hasPurchase"
        :disabled="busy"
        @click="run(form)"
        >返回修改仓库和备注</el-button
      >
      <el-button
        v-if="action?.status === 'prepared' && !needsReadback && !hasPurchase"
        type="primary"
        :disabled="!checked || busy"
        :loading="busy"
        @click="execute"
        >确认创建领星采购计划</el-button
      >
      <el-button
        v-else-if="action?.status === 'unknown' || action?.status === 'running'"
        type="primary"
        :loading="busy"
        @click="verify"
        >到领星核实原提交</el-button
      >
      <el-button
        v-else-if="!action && !hasPurchase"
        type="primary"
        :disabled="!wid || !options"
        :loading="busy"
        @click="preview"
        >预览采购计划</el-button
      >
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { http } from "@/utils/http";
import { todayInShanghai } from "./decision";
import { shippingError, planStatus } from "./copy";
const props = defineProps<{
  ticketId: number;
  code: string;
  planDate?: string | null;
}>();
const emit = defineEmits<{ close: []; updated: [] }>();
interface Action {
  status: string;
  version: number;
  requestId: string;
  preview: {
    applicant: string;
    store: string;
    country: string;
    lane: string;
    quantity: number;
    ship_date: string;
    battery: string;
    transport_preference?: string;
    transport_preference_label?: string;
    note: string;
    requirements: string;
    file_name: string;
    department_id: string;
    department_name?: string;
    approval_name?: string;
    user_note?: string;
  };
  result: {
    instance_code?: string;
    ledgerStatus?: string;
    ledgerError?: string;
    note?: string;
  };
}
const action = ref<Action | null>(null);
const busy = ref(false);
const error = ref("");
const loaded = ref(false);
const checked = ref(false);
const shipDate = ref(props.planDate || todayInShanghai());
const battery = ref("");
const transportPreference = ref("");
const note = ref("");
const requirements = ref("");
const base = `/api/puhuo-supply/shipments/${props.ticketId}/submission`;
async function run(fn: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await fn();
  } catch (e: any) {
    error.value =
      typeof e?.response?.data?.detail === "string"
        ? shippingError(e.response.data.detail)
        : "请求未完成，请查询本次审批提交结果，不要重复提交。";
  } finally {
    busy.value = false;
  }
}
async function read() {
  const response = await http.request<{ action: Action | null }>("get", base);
  action.value = response.action;
  if (action.value?.status === "prepared") {
    shipDate.value = action.value.preview.ship_date;
    battery.value = action.value.preview.battery;
    transportPreference.value = action.value.preview.transport_preference || "";
    note.value = action.value.preview.user_note || "";
    requirements.value = action.value.preview.requirements;
    checked.value = false;
  }
  loaded.value = true;
}
function preview() {
  void run(async () => {
    action.value = await http.request("post", `${base}/preview`, {
      data: {
        ship_date: shipDate.value,
        battery: battery.value,
        transport_preference: transportPreference.value,
        note: note.value,
        requirements: requirements.value
      }
    });
    checked.value = false;
  });
}
function execute() {
  if (!action.value || !checked.value) return;
  void run(async () => {
    const version = action.value!.version;
    action.value = { ...action.value!, status: "submitting" };
    action.value = await http.request("post", `${base}/execute`, {
      data: { version, confirmed: true }
    });
    checked.value = false;
    emit("updated");
  });
}
function recover() {
  void run(async () => {
    await read();
    if (action.value && action.value.status !== "prepared")
      action.value = await http.request("post", `${base}/recover`);
    emit("updated");
  });
}
onMounted(() => void run(read));
</script>
<template>
  <el-dialog
    :model-value="true"
    :title="
      action && action.status !== 'prepared'
        ? '发货审批提交结果'
        : '发起发货审批'
    "
    width="min(680px, calc(100vw - 24px))"
    append-to-body
    :close-on-click-modal="false"
    :before-close="
      done => {
        if (!busy) done();
      }
    "
    @closed="emit('close')"
  >
    <div class="dispatch">
      <p>发货计划：{{ code }}</p>
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <div v-if="loaded && !action" :inert="busy">
        <p>
          先核对整份计划的商品。预览不会上传文件或发起审批；正式提交会以当前登录人员作为发起人。
        </p>
        <el-form label-position="top">
          <el-form-item label="计划发货日期"
            ><el-date-picker
              v-model="shipDate"
              :disabled="!!planDate"
              type="date"
              value-format="YYYY-MM-DD"
          /></el-form-item>
          <p v-if="ticketId < 0">
            发货日期须与这份计划Excel中的日期一致。需要改期时，请先取消未提交审批的计划，再重新生成。
          </p>
          <el-form-item label="计划中是否有带电商品（必选）"
            ><el-radio-group v-model="battery"
              ><el-radio value="是">是</el-radio
              ><el-radio value="否">否</el-radio></el-radio-group
            ></el-form-item
          >
          <el-form-item label="运输要求（必选）">
            <el-select
              v-model="transportPreference"
              placeholder="请选择运输要求"
            >
              <el-option label="性价比优先" value="cost" />
              <el-option label="速度优先" value="speed" />
              <el-option label="稳定专线" value="stable" />
              <el-option label="急补专线" value="urgent" />
            </el-select>
          </el-form-item>
          <el-form-item label="ERP备注（选填）"
            ><el-input v-model="note" maxlength="500"
          /></el-form-item>
          <el-form-item label="补充发货要求（选填）"
            ><el-input v-model="requirements" type="textarea" maxlength="500"
          /></el-form-item>
        </el-form>
        <el-button
          class="studio-primary"
          :disabled="!shipDate || !battery || !transportPreference"
          @click="preview"
          >预览审批内容</el-button
        >
      </div>
      <div v-if="action" :inert="busy">
        <p v-if="action.result.note">{{ action.result.note }}</p>
        <el-descriptions :column="1" border>
          <el-descriptions-item label="审批流程">{{
            action.preview.approval_name || "发货审批"
          }}</el-descriptions-item>
          <el-descriptions-item label="发起部门">{{
            action.preview.department_name || action.preview.department_id
          }}</el-descriptions-item>
          <el-descriptions-item label="发起人">{{
            action.preview.applicant
          }}</el-descriptions-item>
          <el-descriptions-item label="店铺及数量"
            >{{ action.preview.store }} ·
            {{ action.preview.quantity }}件</el-descriptions-item
          >
          <el-descriptions-item label="国家 / 渠道"
            >{{ action.preview.country }} /
            {{
              { AIR: "空派", TRUCK: "卡航", SEA: "海派" }[
                action.preview.lane
              ] || action.preview.lane
            }}</el-descriptions-item
          >
          <el-descriptions-item label="计划发货日期 / 是否有带电商品"
            >{{ action.preview.ship_date }} /
            {{ action.preview.battery }}</el-descriptions-item
          >
          <el-descriptions-item label="运输要求">{{
            action.preview.transport_preference_label ||
            (action.status === "prepared"
              ? "未选择，请返回修改"
              : "提交记录未提供，请核对原审批")
          }}</el-descriptions-item>
          <el-descriptions-item label="附件">{{
            action.preview.file_name
          }}</el-descriptions-item>
          <el-descriptions-item label="ERP备注（选填）">{{
            action.preview.note || "未填写"
          }}</el-descriptions-item>
          <el-descriptions-item label="补充发货要求（选填）">{{
            action.preview.requirements || "未填写"
          }}</el-descriptions-item>
        </el-descriptions>
        <template v-if="action.status === 'prepared'">
          <el-checkbox v-model="checked"
            >我已核对发起人、整份计划的商品、附件和发货要求，且本计划未在其他入口提交过审批</el-checkbox
          >
          <el-button
            class="studio-primary"
            :disabled="!checked || !action.preview.transport_preference"
            @click="execute"
            >确认发起飞书审批</el-button
          >
          <el-button class="studio-ghost" @click="action = null"
            >返回修改</el-button
          >
        </template>
        <template v-else>
          <p v-if="action.status === 'succeeded'">
            审批已提交（不代表审批通过）。审批实例编号：{{
              action.result.instance_code
            }}<br />门户计划记录：{{ planStatus(action.result.ledgerStatus) }}
          </p>
          <p v-else>
            尚未确认本次审批是否提交成功。请点“查询审批结果并更新计划状态”，不要再次创建审批。
          </p>
          <p v-if="action.result.ledgerError">
            门户计划状态更新未完成：{{
              shippingError(action.result.ledgerError)
            }}
          </p>
        </template>
      </div>
      <el-button class="studio-ghost" :loading="busy" @click="recover"
        >查询审批结果并更新计划状态</el-button
      >
      <p>
        此按钮查询本计划的提交记录；若已提交，会核对原审批并更新门户计划状态，不会创建第二张审批。
      </p>
    </div>
  </el-dialog>
</template>
<style scoped>
.dispatch {
  font-size: var(--text-reading);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.dispatch p {
  margin: 12px 0;
}
.dispatch :deep(.el-checkbox) {
  height: auto;
  margin: 16px 0;
  white-space: normal;
}
.dispatch :deep(.el-checkbox__label) {
  white-space: normal;
}
.dispatch :deep(.el-date-editor) {
  max-width: 100%;
}
</style>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { isAxiosError } from "axios";
import {
  getPortalApprovalSchema,
  getPortalPaymentEntry,
  previewPortalPayment,
  getShop,
  sendPortalApproval,
  getPortalApprovalReceipt,
  type PortalFormFlow,
  type PortalApprovalField,
  type PortalApprovalSchema,
  type PortalApprovalReceipt
} from "@/api/store-lifecycle";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import ApprovalFormFields from "./ApprovalFormFields.vue";
import {
  collectValues,
  initialValues,
  type FormValues
} from "./approval-form-values";
import { errorText } from "./shared";
const props = defineProps<{
  flow: PortalFormFlow;
  name: string;
  shopId?: string;
}>();
const emit = defineEmits<{ close: []; submitted: [code: string] }>();
const schema = ref<PortalApprovalSchema>();
const values = reactive<FormValues>({});
const nodeApprovers = reactive<FormValues>({});
const verifiedNodes = ref<PortalApprovalSchema["approver_nodes"]>([]);
const checking = ref(false);
const approverFields = computed<PortalApprovalField[]>(() =>
  (verifiedNodes.value || []).map(node => ({
    id: node.id,
    name: node.name || "选择审批人",
    type: "contact",
    required: node.required,
    multiple: node.multiple
  }))
);
const department = ref("");
const shopName = ref("");
const stage = ref<"edit" | "approvers" | "review" | "recover" | "done">("edit");
const error = ref("");
const reading = ref(false),
  sending = ref(false);
const loadingOptions = ref(false);
let paymentSetup: Promise<void> | undefined;
const receipt = ref<PortalApprovalReceipt>();
const canRefillOriginal = ref(false);
const id = ref("");
let frozen: { payload: object; files: File[] } | undefined;
let editRevision = 0;
const departmentName = computed(
  () => schema.value?.departments.find(x => x.id === department.value)?.name
);
const storageKey = () =>
  `store-approval:${schema.value.actor.id}:${props.flow}`;
function track(keep: boolean) {
  try {
    if (keep) sessionStorage.setItem(storageKey(), id.value);
    else sessionStorage.removeItem(storageKey());
  } catch {
    /* server enforces idempotency */
  }
}
async function load() {
  reading.value = true;
  error.value = "";
  try {
    schema.value =
      props.flow === "PAYMENT"
        ? await getPortalPaymentEntry()
        : await getPortalApprovalSchema(props.flow);
    if (props.shopId && ["SHOP_DISABLE", "PAYMENT"].includes(props.flow)) {
      getShop(props.shopId)
        .then(shop => {
          shopName.value = shop.name;
        })
        .catch(() => {});
    }
    if (schema.value.departments.length === 1)
      department.value = schema.value.departments[0].id;
    Object.assign(
      values,
      initialValues(schema.value.fields, schema.value, props.shopId)
    );
    let previous = "";
    try {
      previous = sessionStorage.getItem(storageKey()) || "";
    } catch {
      /* empty tab storage */
    }
    if (previous) {
      id.value = previous;
      stage.value = "recover";
      await recover();
    }
  } catch (e) {
    error.value = errorText(e);
  } finally {
    reading.value = false;
  }
}
onMounted(load);
function ensurePaymentSetup() {
  if (props.flow !== "PAYMENT" || schema.value?.definition_hash) return;
  if (paymentSetup) return paymentSetup;
  loadingOptions.value = true;
  paymentSetup = getPortalApprovalSchema("PAYMENT")
    .then(result => {
      schema.value = result;
      if (result.departments.length === 1)
        department.value = result.departments[0].id;
    })
    .finally(() => {
      paymentSetup = undefined;
      loadingOptions.value = false;
    });
  return paymentSetup;
}
async function openOptions() {
  if (props.flow !== "PAYMENT" || schema.value?.definition_hash) return;
  error.value = "";
  try {
    await ensurePaymentSetup();
  } catch (e) {
    error.value = `${errorText(e)} 已填写的内容已保留，请重新打开付款方式重试。`;
  }
}
watch(
  [values, department],
  () => {
    ++editRevision;
    verifiedNodes.value = [];
    frozen = undefined;
    Object.keys(nodeApprovers).forEach(key => delete nodeApprovers[key]);
  },
  { deep: true, flush: "sync" }
);
async function review() {
  error.value = "";
  if (!schema.value?.enabled || checking.value) return;
  checking.value = true;
  try {
    await ensurePaymentSetup();
    if (!schema.value?.enabled) return;
    if (!department.value) throw Error("请选择本次申请的所属部门。");
    const files: File[] = [];
    const data = collectValues(schema.value.fields, values, files);
    if (
      files.length > 20 ||
      files.reduce((sum, f) => sum + f.size, 0) > 30 * 1024 * 1024
    )
      throw Error("每单最多 20 份附件，文件总计不能超过 30 MB。");
    if (!id.value) id.value = crypto.randomUUID();
    const payload = {
      client_request_id: id.value,
      department_id: department.value,
      definition_hash: schema.value.definition_hash,
      values: data,
      confirmed: true
    };
    if (props.flow === "PAYMENT" && stage.value === "edit") {
      const snapshotRevision = editRevision;
      const preview = await previewPortalPayment({
        ...payload,
        confirmed: false
      });
      if (snapshotRevision !== editRevision) {
        stage.value = "edit";
        throw Error("申请内容已修改，请重新核对申请。");
      }
      verifiedNodes.value = preview.approver_nodes;
      if (verifiedNodes.value?.length) {
        stage.value = "approvers";
        return;
      }
    }
    const selectedNodes: Record<string, number[]> = {};
    for (const node of verifiedNodes.value || []) {
      const selected = nodeApprovers[node.id];
      const people = (
        Array.isArray(selected) ? selected : selected ? [selected] : []
      ).map(Number);
      if (node.required && !people.length)
        throw Error(`请选择${node.name || "审批人"}。`);
      if (!node.multiple && people.length > 1)
        throw Error(`${node.name || "此节点"}只能选择一位审批人。`);
      if (people.length) selectedNodes[node.id] = people;
    }
    frozen = {
      payload: {
        ...payload,
        node_approvers: selectedNodes
      },
      files
    };
    stage.value = "review";
  } catch (e) {
    error.value = isAxiosError(e)
      ? errorText(e)
      : e instanceof Error
        ? e.message
        : "请核对申请字段。";
  } finally {
    checking.value = false;
  }
}
function accept(result: PortalApprovalReceipt) {
  canRefillOriginal.value = false;
  receipt.value = result;
  if (result.status === "SUBMITTED" && result.instance_code) {
    stage.value = "done";
    track(false);
    frozen = undefined;
    emit("submitted", result.instance_code);
  } else {
    stage.value = "recover";
    track(true);
  }
}
async function send() {
  if (sending.value || !frozen) return;
  sending.value = true;
  error.value = "";
  track(true);
  try {
    accept(await sendPortalApproval(props.flow, frozen.payload, frozen.files));
  } catch (e) {
    if (
      isAxiosError(e) &&
      e.response?.headers?.["x-approval-attempt"] === "not-created"
    ) {
      track(false);
      id.value = "";
      receipt.value = undefined;
      canRefillOriginal.value = false;
      stage.value = "edit";
      frozen = undefined;
    } else {
      stage.value = "recover";
    }
    error.value = errorText(e);
  } finally {
    sending.value = false;
  }
}
async function recover() {
  if (sending.value || !id.value) return;
  sending.value = true;
  error.value = "";
  canRefillOriginal.value = false;
  try {
    accept(await getPortalApprovalReceipt(id.value));
  } catch (e) {
    canRefillOriginal.value =
      !frozen && isAxiosError(e) && e.response?.status === 404;
    error.value = errorText(e);
  } finally {
    sending.value = false;
  }
}
function refillOriginal() {
  if (!canRefillOriginal.value || sending.value || !id.value) return;
  // The first POST may still arrive after this 404. Reuse its idempotency key.
  error.value = "";
  receipt.value = undefined;
  canRefillOriginal.value = false;
  stage.value = "edit";
}
</script>
<template>
  <el-drawer
    :model-value="true"
    :title="`${name} · ${stage === 'review' ? '核对申请' : stage === 'approvers' ? '选择审批人' : stage === 'edit' ? '填写申请' : '提交结果'}`"
    class="studio-drawer"
    size="min(660px, calc(100vw - 24px))"
    append-to-body
    :close-on-click-modal="!sending"
    :close-on-press-escape="!sending"
    :show-close="!sending"
    @close="emit('close')"
  >
    <div class="store-lifecycle sl-stack">
      <p v-if="reading" role="status">正在打开申请…</p>
      <NoticeBar
        v-if="error"
        title="申请提示"
        :description="error"
        tone="warning"
      >
        <template v-if="!schema && !reading" #actions
          ><el-button class="studio-ghost" @click="load"
            >重新读取</el-button
          ></template
        >
      </NoticeBar>
      <NoticeBar
        v-if="stage === 'done'"
        title="已发起飞书审批"
        description="可在审批中心查看本次申请的内容和进度。"
        tone="info"
      />
      <NoticeBar
        v-else-if="stage === 'recover'"
        title="正在核实原提交"
        :description="
          (canRefillOriginal
            ? '暂未查到原请求。你可以重新填写，系统会沿用原请求编号核对。'
            : receipt?.message) ||
          '这次提交已保留原请求编号。点击「核实原提交」查看结果。'
        "
        tone="warning"
      />
      <NoticeBar
        v-else-if="schema && !schema.enabled"
        title="门户提交尚未启用"
        :description="
          schema.reason ||
          '如需发起，请到「店铺审批」选择对应流程，点击「在飞书填写」。'
        "
        tone="warning"
      />
      <el-form
        v-else-if="schema"
        label-position="top"
        :disabled="sending || checking"
      >
        <p v-if="stage === 'review'" class="sl-muted">
          请核对以下内容和附件。确认后将以你的身份发起飞书审批。
        </p>
        <el-form-item label="申请人"
          ><span>{{ schema.actor.name }}</span></el-form-item
        >
        <el-form-item label="申请人所属部门" required>
          <span
            v-if="flow === 'PAYMENT' && !schema.definition_hash"
            class="sl-muted"
            >按申请人所属部门带入</span
          >
          <span
            v-else-if="stage !== 'edit' || schema.departments.length === 1"
            >{{ departmentName }}</span
          >
          <el-select v-else v-model="department" placeholder="选择本次发起部门">
            <el-option
              v-for="d in schema.departments"
              :key="d.id"
              :value="d.id"
              :label="d.name"
            />
          </el-select>
        </el-form-item>
        <ApprovalFormFields
          :fields="schema.fields"
          :values="values"
          :schema="schema"
          :shop-id="shopId"
          :shop-name="shopName"
          :readonly="stage !== 'edit'"
          :loading-options="loadingOptions"
          @change="(key, value) => (values[key] = value)"
          @open-options="openOptions"
        />
        <template v-if="approverFields.length">
          <p class="sl-muted">
            当前审批流程需要你选择审批人。可多选的节点需所选人员全部同意。
          </p>
          <ApprovalFormFields
            :fields="approverFields"
            :values="nodeApprovers"
            :schema="schema"
            :readonly="stage === 'review'"
            @change="(key, value) => (nodeApprovers[key] = value)"
          />
        </template>
      </el-form>
    </div>
    <template #footer>
      <div class="sl-actions">
        <el-button
          class="studio-ghost"
          :disabled="sending"
          @click="emit('close')"
          >关闭</el-button
        >
        <el-button
          v-if="stage === 'edit'"
          class="studio-primary"
          :disabled="!schema?.enabled || reading"
          :loading="checking"
          @click="review"
          >核对申请</el-button
        >
        <template v-if="stage === 'approvers'">
          <el-button class="studio-ghost" @click="stage = 'edit'"
            >返回修改</el-button
          >
          <el-button class="studio-primary" :loading="checking" @click="review"
            >核对申请</el-button
          >
        </template>
        <template v-if="stage === 'review'">
          <el-button
            class="studio-ghost"
            :disabled="sending"
            @click="stage = 'edit'"
            >返回修改</el-button
          >
          <el-button class="studio-primary" :loading="sending" @click="send"
            >确认并发起审批</el-button
          >
        </template>
        <template v-if="stage === 'recover'">
          <el-button
            v-if="frozen"
            class="studio-ghost"
            :disabled="sending"
            @click="send"
            >按原内容重试</el-button
          >
          <el-button
            v-else-if="canRefillOriginal"
            class="studio-ghost"
            :disabled="sending"
            @click="refillOriginal"
            >沿用原编号重新填写</el-button
          >
          <el-button class="studio-primary" :loading="sending" @click="recover"
            >核实原提交</el-button
          >
        </template>
      </div>
    </template>
  </el-drawer>
</template>

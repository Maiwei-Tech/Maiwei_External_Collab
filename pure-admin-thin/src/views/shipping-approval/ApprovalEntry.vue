<script setup lang="ts">
import { ref } from "vue";
import { ElMessage } from "element-plus";
import {
  approvalRequestId,
  createApprovalBatch,
  type ShippingApprovalSource
} from "@/api/shipping-approval";
import ApprovalPanel from "./ApprovalPanel.vue";
import ApprovalRecords from "./ApprovalRecords.vue";

const props = withDefaults(defineProps<{
  source: ShippingApprovalSource;
  getInput: () => object;
  disabled?: boolean;
  active?: boolean;
}>(), { active: true });
const visible = ref(false);
const creating = ref(false);
const busy = ref(false);
const batchId = ref("");
// Keep a request key on an uncertain HTTP response; changing the input starts a new draft.
let requestKey = "",
  inputKey = "";
async function open() {
  if (creating.value || props.disabled) return;
  creating.value = true;
  try {
    const input = props.getInput();
    const key = JSON.stringify(input);
    if (key !== inputKey || !requestKey) {
      requestKey = approvalRequestId();
      inputKey = key;
    }
    const batch = await createApprovalBatch(props.source, input, requestKey);
    batchId.value = batch.id;
    visible.value = true;
  } catch (e: any) {
    ElMessage.error(
      e?.response?.data?.detail || e.message || "生成审批批次失败"
    );
  } finally {
    creating.value = false;
  }
}
</script>
<template>
  <el-button
    class="studio-ghost"
    :loading="creating"
    :disabled="disabled"
    @click="open"
    >发起飞书审批</el-button
  >
  <ApprovalRecords
    v-if="source === 'restock' || source === 'stock_check'"
    :source="source"
    :active="active"
    :disabled="creating || busy"
    :created-only="source === 'stock_check'"
    button-label="查看审批记录"
  />
  <el-button
    v-else
    class="studio-ghost"
    :disabled="creating"
    @click="
      batchId = '';
      visible = true;
    "
    >查看审批记录</el-button
  >
  <el-drawer
    v-model="visible"
    title="发货计划 · 飞书审批"
    class="studio-drawer"
    size="min(100%, 1000px)"
    append-to-body
    destroy-on-close
    :close-on-click-modal="!busy"
    :close-on-press-escape="!busy"
    :show-close="!busy"
  >
    <ApprovalPanel
      v-if="visible"
      :batch-id="batchId"
      :current-batch-only="source === 'stock_check'"
      @busy="busy = $event"
    />
  </el-drawer>
</template>

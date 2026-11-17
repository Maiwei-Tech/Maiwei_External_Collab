<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  forwardReference,
  type Staff,
  type TaskDetail
} from "@/api/supply-chain";
import { errorMessage } from "./logic";
import { referenceText } from "./reference-copy";

const props = defineProps<{
  task: TaskDetail;
  staff: Staff[];
  readOnly: boolean;
}>();
const forwarding = ref(false);
const copying = ref(false);
const busy = ref(false);
const recipients = ref<number[]>([]);
const note = ref("");
const failure = ref("");
const copyText = ref("");
let generation = 0;
onBeforeUnmount(() => {
  generation++;
});
watch(
  () => [props.task.id, props.task.version],
  () => {
    generation++;
    forwarding.value = copying.value = busy.value = false;
    recipients.value = [];
    note.value = failure.value = "";
  }
);
function openForward() {
  failure.value = "";
  forwarding.value = true;
}
function openCopy() {
  copyText.value = referenceText(props.task);
  copying.value = true;
}
async function copy() {
  try {
    await navigator.clipboard.writeText(copyText.value);
    ElMessage.success("参考资料已复制");
  } catch {
    ElMessage.info("浏览器未允许自动复制，请在资料框内全选复制");
  }
}
async function send() {
  if (
    busy.value ||
    !recipients.value.length ||
    props.readOnly ||
    !props.task.can_forward_reference
  )
    return;
  const token = generation;
  busy.value = true;
  failure.value = "";
  try {
    const result = await forwardReference(props.task.id, {
      version: props.task.version,
      recipient_ids: [...recipients.value],
      note: note.value.trim()
    });
    if (token !== generation) return;
    forwarding.value = false;
    ElMessage.success(
      result.forwarded
        ? `已转发给 ${result.forwarded} 人，并发送站内提醒`
        : "所选采购已收到这版资料，无需重复转发"
    );
  } catch (error) {
    if (token === generation) failure.value = errorMessage(error);
  } finally {
    if (token === generation) busy.value = false;
  }
}
</script>

<template>
  <div
    v-if="task.status === 'approved' && task.workflow_version !== 3"
    class="sc-actions sc-reference-actions"
  >
    <el-button
      v-if="task.can_forward_reference && !readOnly"
      @click="openForward"
      >转发给采购</el-button
    >
    <el-button @click="openCopy">复制参考资料</el-button>
    <span v-if="task.is_reference" class="sc-muted"
      >收到的参考 · 可查看和复制</span
    >
  </div>
  <el-dialog
    v-model="forwarding"
    title="转发已通过 SKU 给采购"
    width="min(560px, 94vw)"
    append-to-body
    class="sc-artwork-dialog"
    :close-on-click-modal="!busy"
    :show-close="!busy"
    :close-on-press-escape="!busy"
  >
    <p>{{ task.sku }} · {{ task.product_name }}</p>
    <p class="sc-muted">
      采购将收到站内提醒，可查看需求、已选供应商方案及相关图片，并复制参考资料。原任务归属、审核和绩效保持不变。
    </p>
    <el-form label-position="top" :disabled="busy">
      <el-form-item label="接收采购">
        <el-select
          v-model="recipients"
          multiple
          filterable
          placeholder="选择采购，可多选"
          aria-label="接收采购"
        >
          <el-option
            v-for="person in staff"
            :key="person.id"
            :value="person.id"
            :label="person.name"
          />
        </el-select>
      </el-form-item>
      <el-form-item label="参考说明（选填）"
        ><el-input v-model="note" type="textarea" :rows="3" maxlength="1000"
      /></el-form-item>
    </el-form>
    <el-alert v-if="failure" :title="failure" type="error" :closable="false" />
    <template #footer
      ><el-button :disabled="busy" @click="forwarding = false">取消</el-button>
      <el-button
        type="primary"
        :loading="busy"
        :disabled="!recipients.length"
        @click="send"
        >确认转发</el-button
      ></template
    >
  </el-dialog>
  <el-dialog
    v-model="copying"
    title="复制参考资料"
    width="min(720px, 94vw)"
    append-to-body
    class="sc-artwork-dialog"
  >
    <el-input
      :model-value="copyText"
      type="textarea"
      :rows="16"
      readonly
      aria-label="可复制的参考资料"
    />
    <template #footer
      ><el-button @click="copying = false">关闭</el-button
      ><el-button type="primary" @click="copy">复制全部</el-button></template
    >
  </el-dialog>
</template>

<style scoped>
.sc-reference-actions {
  margin-block: 16px;
  font-size: var(--text-reading);
}
</style>

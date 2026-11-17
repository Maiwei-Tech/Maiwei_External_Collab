<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import { Download } from "@element-plus/icons-vue";
import { getRegistrationExport } from "@/api/supply-chain";
import { BlobSlot, errorMessage, RequestGate } from "./logic";

const props = defineProps<{
  taskId: number;
  disabled: boolean;
  previewUserId?: number;
}>();
const loading = ref(false);
const error = ref("");
const gate = new RequestGate();
const fileUrl = new BlobSlot();
let releaseTimer: ReturnType<typeof setTimeout> | undefined;

function clear() {
  gate.cancel();
  clearTimeout(releaseTimer);
  fileUrl.clear();
  loading.value = false;
  error.value = "";
}
async function download() {
  if (loading.value || props.disabled) return;
  const request = gate.begin();
  const taskId = props.taskId;
  loading.value = true;
  error.value = "";
  try {
    const file = await getRegistrationExport(
      taskId,
      request.signal,
      props.previewUserId
    );
    if (!request.current() || taskId !== props.taskId) return;
    clearTimeout(releaseTimer);
    const link = document.createElement("a");
    link.href = fileUrl.replace(file.blob);
    link.download = file.filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    releaseTimer = setTimeout(() => fileUrl.clear(), 1000);
  } catch (cause) {
    if (request.current())
      error.value =
        cause instanceof Error && cause.name === "Error"
          ? cause.message
          : errorMessage(cause);
  } finally {
    if (request.current()) loading.value = false;
  }
}
watch(() => [props.taskId, props.previewUserId], clear);
onBeforeUnmount(clear);
</script>

<template>
  <span>
    <el-button
      :icon="Download"
      :loading="loading"
      :disabled="disabled"
      @click="download"
    >
      下载最终录入资料 Excel
    </el-button>
    <span v-if="error" role="alert" class="sc-export-error">{{ error }}</span>
  </span>
</template>

<style scoped>
.sc-export-error {
  display: block;
  margin-top: 8px;
  color: var(--danger);
  font-size: var(--text-base);
  overflow-wrap: anywhere;
}
</style>

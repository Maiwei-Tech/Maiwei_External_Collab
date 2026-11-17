<script setup lang="ts">
import { onBeforeUnmount, ref } from "vue";
import { Download } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { getProductTemplate } from "@/api/supply-chain";
import { errorMessage, BlobSlot, RequestGate } from "./logic";

const props = withDefaults(
  defineProps<{
    mode?: "sourcing" | "direct";
    businessLine?: "jingpu" | "puhuo";
  }>(),
  { mode: "sourcing" }
);
const loading = ref(false);
const gate = new RequestGate();
const fileUrl = new BlobSlot();
async function download() {
  if (loading.value) return;
  const request = gate.begin();
  loading.value = true;
  try {
    const blob = await getProductTemplate(
      request.signal,
      props.mode,
      props.businessLine
    );
    if (!request.current()) return;
    const link = document.createElement("a");
    link.href = fileUrl.replace(blob);
    link.download =
      props.mode === "direct"
        ? `${props.businessLine === "jingpu" ? "精铺" : "铺货"}产品表-原模板.xlsx`
        : "铺货产品表-ERP模板-v2.xlsx";
    document.body.appendChild(link);
    link.click();
    link.remove();
  } catch (error) {
    if (request.current()) ElMessage.error(errorMessage(error));
  } finally {
    if (request.current()) loading.value = false;
  }
}
onBeforeUnmount(() => {
  gate.cancel();
  fileUrl.clear();
});
</script>

<template>
  <el-button
    class="studio-ghost"
    :icon="Download"
    :loading="loading"
    @click="download"
  >
    {{
      mode === "direct"
        ? businessLine === "jingpu"
          ? "下载精铺模板"
          : "下载铺货模板"
        : "下载铺货产品表模板"
    }}
  </el-button>
</template>

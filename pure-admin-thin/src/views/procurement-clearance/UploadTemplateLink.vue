<script setup lang="ts">
import { saveDownloadedFile } from "./download-feedback";
import { ref } from "vue";
import { ElMessage } from "element-plus";
import { http } from "@/utils/http";
import { clearanceError } from "@/api/procurement-clearance";
const props = defineProps<{ kind: string; name: string }>();
const loading = ref(false);
async function download() {
  loading.value = true;
  try {
    const blob = await http.request<Blob>(
      "get",
      `/api/procurement-clearance/upload-templates/${props.kind}`,
      { responseType: "blob" }
    );
    await saveDownloadedFile(blob, props.name + ".xlsx");
  } catch (e) {
    ElMessage.error(clearanceError(e));
  } finally {
    loading.value = false;
  }
}
</script>
<template>
  <el-button
    class="studio-ghost"
    :loading="loading"
    @click.stop.prevent="download"
    >下载{{ name }}</el-button
  >
</template>

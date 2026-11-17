<script setup lang="ts">
import { ref } from "vue";
import type { UploadFile } from "element-plus";
import {
  uploadRecordAttachment,
  downloadAttachment,
  type Attachment
} from "@/api/store-lifecycle";
import { errorText } from "./shared";
const props = defineProps<{
  objectType: string;
  objectId: string;
  version: number;
  disabled?: boolean;
  readOnly?: boolean;
}>();
const emit = defineEmits<{ busy: [value: boolean] }>();
const model = defineModel<string[]>({ default: () => [] });
const files = ref<Attachment[]>([]);
const error = ref("");
const busy = ref(false);
async function upload(file: UploadFile) {
  if (!file.raw || busy.value) return;
  error.value = "";
  busy.value = true;
  emit("busy", true);
  try {
    const result = await uploadRecordAttachment(
      props.objectType,
      props.objectId,
      props.version,
      file.raw
    );
    files.value.push(result);
    model.value = [...model.value, result.id];
  } catch (e) {
    error.value = errorText(e);
  } finally {
    busy.value = false;
    emit("busy", false);
  }
}
async function download(id: string, name?: string) {
  error.value = "";
  try {
    const data = await downloadAttachment(id);
    const url = URL.createObjectURL(data);
    const a = document.createElement("a");
    a.href = url;
    const extensions: Record<string, string> = {
      "application/pdf": ".pdf",
      "image/png": ".png",
      "image/jpeg": ".jpg",
      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
        ".xlsx"
    };
    a.download = name || `凭证${extensions[data.type] || ""}`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    error.value = errorText(e);
  }
}
</script>
<template>
  <div class="sl-stack">
    <el-upload
      v-if="!readOnly"
      :auto-upload="false"
      :show-file-list="false"
      accept=".pdf,.jpg,.jpeg,.png,.xlsx"
      :disabled="disabled || busy"
      :on-change="upload"
      ><el-button class="studio-ghost" :loading="busy" :disabled="disabled"
        >上传依据凭证</el-button
      ></el-upload
    ><span v-if="!readOnly" class="sl-muted"
      >PDF、图片或XLSX，单份不超过10MB；凭证保留在授权对象下。</span
    >
    <div v-for="(id, index) in model" :key="id" class="sl-actions">
      <button
        class="sl-row-action"
        @click="download(id, files.find(x => x.id === id)?.name)"
      >
        {{
          files.find(x => x.id === id)?.name || `下载凭证 ${index + 1}`
        }}</button
      ><el-button
        v-if="!disabled && !readOnly"
        class="studio-ghost"
        :disabled="busy"
        @click="model = model.filter(x => x !== id)"
        >取消本次引用</el-button
      >
    </div>
    <p v-if="error" class="sl-error" role="alert">{{ error }}</p>
  </div>
</template>

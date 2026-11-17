<script setup lang="ts">
import { onUnmounted, ref, watch } from "vue";
import { ElMessage, type UploadFile, type UploadInstance } from "element-plus";
import {
  deleteTodoAttachment,
  fetchTodoAttachment,
  uploadTodoAttachment,
  type TodoAttachment
} from "@/api/todo";

const props = withDefaults(
  defineProps<{
    files: TodoAttachment[];
    todoId?: number;
    editable?: boolean;
  }>(),
  { editable: true }
);
const emit = defineEmits<{
  "update:files": [files: TodoAttachment[]];
  changed: [];
  busy: [value: boolean];
}>();
const uploader = ref<UploadInstance>();
const busy = ref(false);
const previewUrl = ref("");
const downloadUrls = new Set<string>();
let disposed = false;
watch(busy, value => emit("busy", value));
watch(
  () => props.todoId,
  () => closePreview()
);
const accept =
  ".png,.jpg,.jpeg,.gif,.webp,.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.csv,.zip,.7z,.rar";

async function upload(file: UploadFile) {
  if (!file.raw || busy.value) return;
  busy.value = true;
  try {
    const result = await uploadTodoAttachment(file.raw, props.todoId);
    const added = (result as any).data ?? result;
    emit("update:files", [...props.files, added]);
    emit("changed");
  } catch (error: any) {
    ElMessage.error(error?.response?.data?.detail || "附件上传失败");
  } finally {
    uploader.value?.clearFiles();
    busy.value = false;
  }
}

async function remove(file: TodoAttachment) {
  busy.value = true;
  try {
    await deleteTodoAttachment(file.id);
    emit(
      "update:files",
      props.files.filter(item => item.id !== file.id)
    );
    emit("changed");
  } catch (error: any) {
    ElMessage.error(error?.response?.data?.detail || "附件移除失败");
  } finally {
    busy.value = false;
  }
}

function closePreview() {
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value);
  previewUrl.value = "";
}

async function openFile(file: TodoAttachment, preview = false) {
  try {
    const response = await fetchTodoAttachment(file.id, preview);
    if (disposed) return;
    const blob = (response as any).data ?? response;
    const url = URL.createObjectURL(blob);
    if (preview) {
      closePreview();
      previewUrl.value = url;
    } else {
      downloadUrls.add(url);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = file.filename;
      anchor.click();
      setTimeout(() => {
        URL.revokeObjectURL(url);
        downloadUrls.delete(url);
      }, 1000);
    }
  } catch {
    ElMessage.error("读取附件失败，请刷新后重试");
  }
}

onUnmounted(() => {
  disposed = true;
  closePreview();
  downloadUrls.forEach(url => URL.revokeObjectURL(url));
});
</script>

<template>
  <div class="todo-attachments">
    <div v-for="file in files" :key="file.id" class="attachment-row">
      <span class="attachment-name"
        >{{ file.filename }}
        <span class="attachment-size"
          >{{ Math.max(1, Math.ceil(file.size / 1024)) }} KB</span
        ></span
      >
      <div class="attachment-actions">
        <el-button
          v-if="file.media_type.startsWith('image/')"
          class="studio-ghost"
          size="small"
          @click="openFile(file, true)"
          >预览</el-button
        >
        <el-button class="studio-ghost" size="small" @click="openFile(file)"
          >下载</el-button
        >
        <el-button
          v-if="editable"
          class="studio-ghost"
          size="small"
          :disabled="busy"
          @click="remove(file)"
          >移除</el-button
        >
      </div>
    </div>
    <el-upload
      v-if="editable"
      ref="uploader"
      :auto-upload="false"
      :show-file-list="false"
      :accept="accept"
      :disabled="busy || files.length >= 10"
      :on-change="upload"
    >
      <el-button
        class="studio-ghost"
        :loading="busy"
        :disabled="files.length >= 10"
        >添加图片或文件</el-button
      >
      <template #tip
        ><p class="attachment-hint">
          最多10个附件，单个10MB、合计30MB；支持图片、文档、表格和压缩包。
        </p></template
      >
    </el-upload>
    <p v-else-if="!files.length" class="attachment-hint">无附件</p>
    <el-image-viewer
      v-if="previewUrl"
      :url-list="[previewUrl]"
      teleported
      hide-on-click-modal
      @close="closePreview"
    />
  </div>
</template>

<style scoped lang="scss">
.todo-attachments {
  min-width: 0;
  font-size: var(--text-base);
}
.attachment-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 0;
  border-bottom: 1px solid var(--line);
}
.attachment-name {
  flex: 1 1 160px;
  overflow-wrap: anywhere;
  color: var(--ink-body);
}
.attachment-size,
.attachment-hint {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.attachment-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.attachment-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.attachment-hint {
  margin: 8px 0;
  line-height: 1.6;
}
.todo-attachments :deep(.el-upload) {
  margin-top: 10px;
}
</style>
